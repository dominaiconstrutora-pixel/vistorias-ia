"""Lê uma vistoria exportada da Hauseful (PDF + .zip de fotos originais).

O PDF traz a estrutura (ambientes, posições, cabeçalho, fechamento), mas só miniaturas.
O .zip traz as fotos originais, sem a posição. Aqui cada original é associada à sua
miniatura por semelhança visual, e assim cada foto boa ganha ambiente e posição.
"""
import io, os, re, zipfile
import numpy as np
import pymupdf
from PIL import Image, ImageOps

RE_AMB = re.compile(r"^(\d{1,2})\s+([A-Za-zÀ-ÿ ]+)$")
RE_ITEM = re.compile(r"^(\d{1,2})\.1\.(\d{1,2})\s+(.+)$")
RE_ID = re.compile(r"^Identificador:\s*(.+)$")

POSICAO_DOMINAI = {
    "paredes": "Paredes", "piso": "Piso", "teto": "Teto",
    "parede frente": "Parede da frente", "parede da frente": "Parede da frente",
    "parede direita": "Parede direita", "parede esquerda": "Parede esquerda",
    "parede de tras": "Parede de trás", "parede de trás": "Parede de trás", "parede tras": "Parede de trás",
}
ORDEM_POS = ["Geral", "Paredes", "Piso", "Parede da frente", "Parede direita",
             "Parede esquerda", "Parede de trás", "Teto"]


def _assinatura(img):
    """vetor 32x18 em tons de cinza, normalizado (para comparar fotos)"""
    im = ImageOps.exif_transpose(img).convert("L").resize((32, 18))
    a = np.asarray(im, dtype=np.float32).ravel()
    return (a - a.mean()) / (a.std() + 1e-6)


def _pos(nome):
    k = re.sub(r"\s+", " ", nome.strip().lower())
    return POSICAO_DOMINAI.get(k, nome.strip())


class PdfInvalido(Exception):
    """PDF que não dá para ler; a mensagem vai direto para a tela."""


def _abrir_pdf(caminho_pdf):
    try:
        d = pymupdf.open(caminho_pdf)
        paginas = len(d)
    except Exception:
        paginas = 0
    if not paginas:
        raise PdfInvalido("O PDF chegou incompleto ou danificado. Baixe-o de novo da Hauseful, confira se ele abre "
                          "no computador e envie outra vez. Nada foi cobrado.")
    if not any(p.get_text().strip() for p in d):
        raise PdfInvalido("Este PDF só tem imagens, sem texto, e o sistema não consegue ler os ambientes. Isso acontece "
                          "quando ele é salvo com \"Microsoft Print to PDF\". Na Hauseful, gere de novo escolhendo "
                          "\"Salvar como PDF\" no destino da impressão. Nada foi cobrado.")
    return d


def ler_pdf(caminho_pdf):
    d = _abrir_pdf(caminho_pdf)
    texto1 = d[0].get_text()
    cab = _cabecalho(texto1, d)
    eventos = []
    for pi, p in enumerate(d):
        for b in p.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for l in b["lines"]:
                t = "".join(s["text"] for s in l["spans"]).strip()
                y, x = l["bbox"][1], l["bbox"][0]
                for tipo, rx in (("amb", RE_AMB), ("item", RE_ITEM), ("id", RE_ID)):
                    m = rx.match(t)
                    if m:
                        eventos.append((pi, y, x, tipo, m.groups()))
                        break
                else:
                    if t.startswith("Fechamento"):
                        eventos.append((pi, y, x, "fim", ()))
                    elif t:
                        eventos.append((pi, y, x, "txt", (t,)))
        for info in p.get_image_info(xrefs=True):
            x0, y0, x1, y1 = info["bbox"]
            if (x1 - x0) < 60 or (y1 - y0) < 60:
                continue  # ícones e logos
            eventos.append((pi, y0, x0, "img", (info["xref"],)))
    eventos.sort(key=lambda e: (e[0], round(e[1]), e[2]))

    ambientes, amb, pos, campo = [], None, None, None
    for pi, y, x, tipo, val in eventos:
        if tipo == "amb" and val[1].strip() != "Itens":
            amb = {"tipo": val[1].strip(), "nome": val[1].strip(), "posicoes": {}, "notas": [], "_xrefs": set()}
            ambientes.append(amb); pos = None; campo = None
        elif tipo == "id" and amb:
            amb["nome"] = val[0].strip()
        elif tipo == "item" and amb:
            pos = _pos(val[2]); amb["posicoes"].setdefault(pos, []); campo = None
        elif tipo == "fim":
            amb = None
        elif tipo == "txt" and amb:
            t = val[0]
            if t.startswith("Descrição:"):
                campo = "desc"; resto = t[len("Descrição:"):].strip()
                if resto and not re.fullmatch(r"\.+", resto):
                    amb["notas"].append(f"{pos or 'Ambiente'}: {resto}")
            elif t.startswith(("Foto/Vídeo", "Este ambiente possui", "Este item possui")):
                if "possui avaria?" in t:
                    amb["notas"].append(f"{pos or 'Ambiente'} — {t}")
                campo = None
            elif campo == "desc" and not re.fullmatch(r"\.+", t) and not re.match(r"^\d+ - (Imagem|Vídeo)$", t) \
                    and not re.match(r"^\d+ / \d+$|^\d{2}/\d{2}/\d{4}", t):
                amb["notas"].append(f"{pos or 'Ambiente'}: {t}")
        elif tipo == "img" and amb is not None:
            xref = val[0]
            if xref in amb["_xrefs"]:
                continue
            amb["_xrefs"].add(xref)
            pix = pymupdf.Pixmap(d, xref)
            if pix.n - pix.alpha >= 4:
                pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
            img = Image.open(io.BytesIO(pix.tobytes("jpg")))
            amb["posicoes"].setdefault(pos or "Geral", []).append({"miniatura": img})

    for a in ambientes:
        a.pop("_xrefs")
        a["posicoes"] = {k: v for k, v in sorted(a["posicoes"].items(),
                         key=lambda kv: ORDEM_POS.index(kv[0]) if kv[0] in ORDEM_POS else 99) if v}
    cab["aspectos_gerais"] = _aspectos(d)
    return cab, [a for a in ambientes if a["posicoes"]]


def _cabecalho(t, d):
    linhas = [l.strip() for l in t.splitlines() if l.strip()]
    cab = {"tipo_vistoria": "Saída" if re.search(r"Vistoria de Sa[ií]da|Final de Sa[ií]da", t, re.I) else "Entrada"}
    m = re.search(r"\b(V[A-Z]?-\d{3,6}\.\d{2})\s*/\s*([^\n]*)", t)
    if m:
        cab["codigo"] = m.group(1)
        cab["administradora"] = re.split(r"\s+-\s+|\s+PED", m.group(2))[0].strip().title()
    m = re.search(r"Realizado em:\s*(\d{2})/(\d{2})/(\d{4})", t)
    if m:
        cab["data"] = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if "Endereço" in linhas:
        i = linhas.index("Endereço")
        end = re.sub(r",\s*Brazil$", "", linhas[i + 1])
        comp = linhas[i + 2] if i + 2 < len(linhas) and not re.match(r"^(Mob[ií]lia|Enxoval|[ÁA]rea)", linhas[i + 2]) else ""
        cab["endereco"] = end.replace(" - SP", "/SP") + (f" - {comp}" if comp else "")
    m = re.search(r"Mob[ií]lia:\s*(.+)", t);              cab["mobiliado"] = m.group(1).strip() if m else ""
    m = re.search(r"[ÁA]rea total:\s*([\d.,]+)\s*m", t);  cab["area"] = f"{m.group(1)} m²" if m else ""
    t2 = "\n".join(p.get_text() for p in d.pages(0, min(3, len(d))))
    for k, rot in (("agua", "Água"), ("energia", "Energia")):
        m = re.search(rot + r"\s*\n\s*Estado:\s*(.+)", t2)
        cab[k] = m.group(1).strip() if m else ""
    cab["pintura"] = [f"{a}: {b}" for a, b in re.findall(r"^(Pintura de [^:\n]+):\s*(.+)$", t2, re.M)]
    return cab


def _aspectos(d):
    """linhas de "Aspectos Gerais", inclusive quando a lista continua na página seguinte"""
    paginas = [p.get_text() for p in d]
    inicio = next((i for i in range(len(paginas) - 1, -1, -1) if "Aspectos Gerais:" in paginas[i]), None)
    if inicio is None:
        return []
    texto = "\n".join(paginas[inicio:]).split("Aspectos Gerais:", 1)[1]
    linhas = []
    for l in (x.strip() for x in texto.splitlines()):
        if re.match(r"^(Notas Importantes|Pessoas|Assinaturas)\b", l, re.I):
            break
        if l and not re.match(r"^\d", l):   # ignora número de página (86/87)
            linhas.append(l)
    return linhas


def ler_zip(caminho_zip, pasta_destino):
    """extrai só as fotos .jpg/.jpeg/.png do zip (ignora vídeos e outros arquivos)"""
    fotos = []
    with zipfile.ZipFile(caminho_zip) as z:
        for info in z.infolist():
            nome = info.filename
            if info.is_dir() or not nome.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            if ".." in nome or nome.startswith(("/", "\\")):
                continue
            destino = os.path.join(pasta_destino, f"{len(fotos):04d}{os.path.splitext(nome)[1].lower()}")
            with z.open(info) as src, open(destino, "wb") as dst:
                dst.write(src.read())
            fotos.append(destino)
    return fotos


def associar(ambientes, fotos_originais):
    """troca cada miniatura pela original mais parecida. Retorna (associadas, total, mínima)"""
    mini = [(a, pos, f) for a in ambientes for pos, lst in a["posicoes"].items() for f in lst]
    if not mini or not fotos_originais:
        return 0, len(mini), 0.0
    T = np.stack([_assinatura(f["miniatura"]) for _, _, f in mini])
    O = np.stack([_assinatura(Image.open(p)) for p in fotos_originais])
    S = (T @ O.T) / T.shape[1]
    pares, usadas = {}, set()
    for idx in np.argsort(-S, axis=None):
        i, j = divmod(int(idx), S.shape[1])
        if i in pares or j in usadas:
            continue
        if S[i, j] < 0.8:
            break
        pares[i] = j; usadas.add(j)
        if len(pares) == len(mini):
            break
    for i, j in pares.items():
        mini[i][2]["original"] = fotos_originais[j]
    minima = float(min((S[i, j] for i, j in pares.items()), default=0.0))
    return len(pares), len(mini), minima
