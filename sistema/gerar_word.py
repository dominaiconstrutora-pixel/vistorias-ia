"""Gera o Word da vistoria no modelo da administradora.

uso:
  python -I gerar_word.py <modelo.docx> <dados.json> <saida.docx>
  python -I gerar_word.py --limpar <vistoria_real.docx> <modelo_limpo.docx>   (cria modelo sem dados)

dados.json:
{
  "cabecalho": {"codigo": "V-9999.26", "finalidade": "Residencial", "tipo": "Apartamento",
                "administradora": "...", "locador": "...", "locatario": "...", "endereco": "...",
                "tecnico": "...", "link_fotos": "...", "area": "", "mobiliado": "...",
                "energia": "", "agua": "", "chaves_simples": "02", "chaves_tetra": ""},
  "cidade_data": "Sorocaba/SP, 15 de dezembro de 2026.",
  "ambientes": [{"nome": "SALA", "posicoes": [{"posicao": "Paredes", "texto": "..."}]}],
  "condicoes_gerais": ["A pintura das paredes e tetos é nova;", "..."],
  "assinaturas": {"locador": [{"nome": "...", "documento": "..."}], "locatario": [...]}
}
"""
import sys, re, copy, json
import docx
from docx.table import Table
from docx.text.paragraph import Paragraph

sys.stdout.reconfigure(encoding="utf-8")

INICIO = re.compile(r"descri[cç][aã]o das informa[cç][oõ]es", re.I)
FIM = re.compile(r"^\s*aspectos gerais", re.I)
COND_INI = re.compile(r"^\s*condi[cç][oõ]es gerais observadas", re.I)
COND_FIM = re.compile(r"^\s*observa[cç][aã]o importante", re.I)
DATA = re.compile(r"^\s*[A-Za-zÀ-ÿ ]+/[A-Z]{2},\s*(\d{1,2}\s+de\s+\w+\s+de\s+\d{4}|\[DATA\])", re.I)
ROTULOS = {
    "codigo": r"c[oó]digo", "finalidade": r"finalidade", "tipo": r"tipo do im[oó]vel",
    "administradora": r"administradora", "locador": r"locador(\(a\)|a|es)?", "locatario": r"locat[aá]ri[oa](\(a\)|s)?",
    "endereco": r"endere[cç]o", "tecnico": r"t[eé]cnic[oa]\s*(\(a\))?", "link_fotos": r"link (de todas as |das |de )?fotos",
    "area": r"[aá]rea", "mobiliado": r"mobiliado", "energia": r"energia", "agua": r"[aá]gua",
    "chaves_simples": r"chaves simples", "chaves_tetra": r"chaves tetra",
}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

def body_items(d):
    for el in list(d.element.body.iterchildren()):
        tag = el.tag.split("}")[1]
        if tag == "p":
            yield el, Paragraph(el, d)
        elif tag == "tbl":
            yield el, Table(el, d)

def set_par_text(par, texto, manter_rotulo=None):
    """troca o texto mantendo a formatação do 1º run (e do rótulo em negrito, se houver)"""
    runs = par.runs
    if not runs:
        par.add_run(texto); return
    if manter_rotulo is not None:
        runs[0].text = manter_rotulo
        resto = runs[1:]
        if resto:
            resto[0].text = " " + texto if texto else ""
            for r in resto[1:]: r._r.getparent().remove(r._r)
        else:
            par.add_run(" " + texto)
    else:
        runs[0].text = texto
        for r in runs[1:]: r._r.getparent().remove(r._r)

def preencher_cabecalho(d, cab):
    for t in d.tables[:4]:
        for row in t.rows:
            vistos = set()
            for cell in row.cells:
                if id(cell._tc) in vistos: continue
                vistos.add(id(cell._tc))
                for n_p, p in enumerate(cell.paragraphs):
                    txt = p.text
                    for k, pat in ROTULOS.items():
                        m = re.match(rf"\s*({pat})\s*:?", txt, re.I)
                        if m:
                            rot = m.group(0).rstrip()
                            if not rot.endswith(":"): rot += ":"
                            for h in p._p.findall(W + "hyperlink"):
                                p._p.remove(h)
                            set_par_text(p, cab.get(k, ""), manter_rotulo=rot)
                            for outro in cell.paragraphs[n_p + 1:]:   # valor antigo em outra linha da célula
                                for h in outro._p.findall(W + "hyperlink"): outro._p.remove(h)
                                if outro.text.strip(): set_par_text(outro, "")
                            break

def remover_paragrafos_imagem_soltos(els):
    for el in els:
        el.getparent().remove(el)

RE_COD = re.compile(r"^\s*(V[ICF]?|VC)\s*-?\s*\d{3,6}\.\d{2}\s*$|^\s*\[C[ÓO]DIGO\]\s*$", re.I)
RE_DATA_EXT = re.compile(r"^\s*(\d{1,2}\s+de\s+\w+\s+de\s+\d{4}\.?|\[DATA\]\.?)\s*$", re.I)
def preencher_cabec_rodape(d, cab, data_ext):
    """código, data e endereço que ficam no cabeçalho/rodapé das páginas (inclusive caixas de texto)"""
    cod = cab.get("codigo", "") ; end = cab.get("endereco", "")
    vistos = set()
    for s in d.sections:
        for part in (s.header, s.footer, s.first_page_header, s.first_page_footer, s.even_page_header, s.even_page_footer):
            if part.is_linked_to_previous and part is not s.header and part is not s.footer:
                pass
            el = part._element
            if id(el) in vistos: continue
            vistos.add(id(el))
            for p in el.iter(W + "p"):
                if p.find(".//" + W + "p") is not None:   # só parágrafos "folha"
                    continue
                par = Paragraph(p, part)
                t = par.text
                if not t.strip(): continue
                if RE_COD.match(t):
                    set_par_text(par, cod)
                elif RE_DATA_EXT.match(t):
                    set_par_text(par, data_ext)
                elif re.match(r"^\s*COD\s*:\s*\S", t, re.I):     # rótulo e código no mesmo parágrafo
                    set_par_text(par, cod, manter_rotulo="COD:")
                elif re.match(r"^\s*vistoria de (entrada|sa[ií]da)\s*:", t, re.I):
                    rot = re.match(r"^\s*(vistoria de \w+\s*:)", t, re.I).group(1)
                    set_par_text(par, " - ".join(x for x in (cod, end) if x), manter_rotulo=rot)

def trocar_tipo(d, tipo):
    """troca 'Vistoria de Entrada' por 'Vistoria de Saída' (corpo, cabeçalho, rodapé, caixas de texto)"""
    if not tipo or tipo.lower().startswith("entr"): return
    alvos = []          # só cabeçalho/rodapé: no corpo há "Hall de entrada" e textos próprios de entrada
    for s in d.sections:
        for part in (s.header, s.footer, s.first_page_header, s.first_page_footer):
            alvos.append(part._element)
    for raiz in alvos:
        for t in raiz.iter(W + "t"):
            if t.text and (re.search(r"vistoria\s+de\s+entrada", t.text, re.I) or t.text.strip().upper() == "ENTRADA"):
                t.text = (t.text.replace("ENTRADA", "SAÍDA").replace("Entrada", "Saída")
                          .replace("entrada", "saída"))

def gerar(modelo, dados, saida):
    d = docx.Document(modelo)
    itens = list(body_items(d))
    i_ini = next(i for i, (el, o) in enumerate(itens) if isinstance(o, Paragraph) and INICIO.search(o.text))
    i_fim = next(i for i, (el, o) in enumerate(itens) if i > i_ini and isinstance(o, Paragraph) and FIM.match(o.text))
    miolo = itens[i_ini + 1:i_fim]

    # moldes: título de ambiente e linha "Posição: texto"
    tpl_amb = tpl_lin = None
    for el, o in miolo:
        if not isinstance(o, Paragraph) or not o.text.strip(): continue
        t = o.text.strip()
        if tpl_amb is None and t.upper() == t and t.endswith(":") and len(t) < 60:
            tpl_amb = copy.deepcopy(el)
        elif tpl_lin is None and re.match(r"^[A-Za-zÀ-ÿ ]{3,25}:(\s|$)", t) and o.runs and o.runs[0].bold:
            tpl_lin = copy.deepcopy(el)
        if tpl_amb is not None and tpl_lin is not None: break
    if tpl_amb is None or tpl_lin is None:
        raise SystemExit("modelo sem ambiente/linha de exemplo para copiar a formatação")

    ancora = itens[i_ini][0]
    for el, _ in miolo:
        el.getparent().remove(el)

    pos = ancora
    for amb in dados.get("ambientes", []):
        novo = copy.deepcopy(tpl_amb); pos.addnext(novo); pos = novo
        set_par_text(Paragraph(novo, d), amb["nome"].upper().rstrip(":") + ":")
        for p in amb.get("posicoes", []):
            lin = copy.deepcopy(tpl_lin); pos.addnext(lin); pos = lin
            set_par_text(Paragraph(lin, d), p["texto"].strip(), manter_rotulo=p["posicao"].strip().rstrip(":") + ":")
        # linha em branco entre ambientes
        vazio = copy.deepcopy(tpl_lin); pos.addnext(vazio); pos = vazio
        for r in list(vazio.iter(W + "r")): r.getparent().remove(r)

    preencher_cabecalho(d, dados.get("cabecalho", {}))
    cd = dados.get("cidade_data") or ""
    m = re.search(r"(\d{1,2}\s+de\s+\w+\s+de\s+\d{4}|\[DATA\])", cd)
    preencher_cabec_rodape(d, dados.get("cabecalho", {}), (m.group(1) + ".") if m else "")
    trocar_tipo(d, dados.get("tipo_vistoria", "Entrada"))

    # condições gerais, data e assinaturas (parte final)
    pars = d.paragraphs
    cond = dados.get("condicoes_gerais")
    if cond is not None:
        ic = next((i for i, p in enumerate(pars) if COND_INI.match(p.text)), None)
        if ic is None:
            ic = next((i for i, p in enumerate(pars) if FIM.match(p.text)), None)
        if ic is not None:
            jf = next((j for j in range(ic + 1, len(pars))
                       if COND_FIM.match(pars[j].text) or re.match(r"^\s*(o n[aã]o relato|este termo|notas?\s)", pars[j].text, re.I)
                       or DATA.match(pars[j].text)), None)
            alvo = [p for p in pars[ic + 1:jf] if p.text.strip() and len(p.text) < 220] if jf else []
            if alvo:
                molde = alvo[0]._p; anc = alvo[0]._p.getprevious()
                for p in alvo:
                    p._p.getparent().remove(p._p)
                for linha in cond:
                    n = copy.deepcopy(molde); anc.addnext(n); anc = n
                    set_par_text(Paragraph(n, d), linha)
        pars = d.paragraphs
    if dados.get("cidade_data") is not None:
        for p in pars:
            if DATA.match(p.text):
                set_par_text(p, dados["cidade_data"]); break

    ass = dados.get("assinaturas", {})
    papeis = [("locador", re.compile(r"^\s*locador[^:]{0,12}:", re.I)),
              ("locatario", re.compile(r"^\s*locat[aá]ri[^:]{0,12}:", re.I)),
              ("fiador", re.compile(r"^\s*fiador(a|es|as)?\s*:", re.I)),
              ("testemunha", re.compile(r"^\s*testemunhas?\s*:", re.I))]
    for papel, rx in papeis:
        idx = next((i for i, p in enumerate(pars) if rx.match(p.text)), None)
        if idx is None: continue
        pessoas = ass.get(papel, [])
        # linhas de texto depois da linha de assinatura ("____") até o próximo rótulo/linha
        j = idx + 1; k = 0
        while j < len(pars) and not any(r.match(pars[j].text) for _, r in papeis) and "VISTORIADOR" not in pars[j].text.upper():
            t = pars[j].text.strip()
            if t and "___" not in t:
                bloco = k // 2; campo = k % 2
                val = ""
                if bloco < len(pessoas):
                    val = pessoas[bloco].get("nome" if campo == 0 else "documento", "")
                set_par_text(pars[j], val.upper() if campo == 0 else val)
                k += 1
            j += 1
    d.save(saida)

def limpar(real, saida):
    """cria um modelo sem dados de partes, endereço nem fotos, mantendo 1 ambiente de exemplo"""
    ph = [{"nome": "[NOME]", "documento": "[CPF]"}] * 4
    vazio = {"cabecalho": {"codigo": "[CÓDIGO]", "endereco": "[ENDEREÇO]"}, "cidade_data": "Sorocaba/SP, [DATA].",
             "condicoes_gerais": ["[CONDIÇÕES GERAIS OBSERVADAS]"],
             "ambientes": [{"nome": "AMBIENTE", "posicoes": [{"posicao": "Paredes", "texto": ""}]}],
             "assinaturas": {"locador": ph, "locatario": ph, "fiador": ph, "testemunha": ph}}
    gerar(real, vazio, saida)
    d = docx.Document(saida)
    rx = re.compile(r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}|\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")
    def pars_all(d):
        yield from d.paragraphs
        for t in d.tables:
            for row in t.rows:
                for c in row.cells:
                    yield from c.paragraphs
    for p in pars_all(d):
        for r in p.runs:
            if rx.search(r.text):
                r.text = rx.sub("", r.text)
        for h in p._p.findall(W + "hyperlink"):
            p._p.remove(h)
        if re.match(r"^\s*https?://", p.text):
            set_par_text(p, "")
    # nomes ao lado de testemunhas (linha logo abaixo de "1-____  2-____")
    ps = d.paragraphs
    for i, p in enumerate(ps):
        if re.match(r"^\s*1\s*-\s*_+", p.text) and i + 1 < len(ps) and not ps[i + 1].text.strip().startswith("_"):
            set_par_text(ps[i + 1], "")
    d.save(saida)

if __name__ == "__main__":
    if sys.argv[1] == "--limpar":
        limpar(sys.argv[2], sys.argv[3])
    else:
        gerar(sys.argv[1], json.load(open(sys.argv[2], encoding="utf-8")), sys.argv[3])
    print("ok:", sys.argv[-1])
