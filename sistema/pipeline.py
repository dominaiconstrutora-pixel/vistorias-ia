"""Gera a vistoria em Word a partir do PDF + .zip exportados da Hauseful.

uso:
  python pipeline.py <vistoria.pdf> <fotos.zip> <saida.docx> [--modelo "Particular"] [--simular] [--economico]

--simular   não chama o Claude (testa o fluxo e o Word, sem custo)
--economico fotos a 1024 px em vez de 1280 px (≈35% mais barato, menos detalhe)
--imediato  sem lote: pronto em ~5 min, preço cheio (o padrão é lote, 50% mais barato)
Precisa de ANTHROPIC_API_KEY no ambiente (ou login com `ant auth login`).
"""
import argparse, json, os, re, sys, tempfile, zipfile
from concurrent.futures import ThreadPoolExecutor

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import conferencia, hauseful, descrever, gerar_word

PASTA_MODELOS = os.path.join(AQUI, "..", "modelos")
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]
PRECO_ENTRADA, PRECO_SAIDA = 4.00, 20.00   # US$ por milhão de tokens (Claude Opus 5.5)


def modelos_disponiveis():
    return sorted(f[len("modelo - "):-5] for f in os.listdir(PASTA_MODELOS)
                  if f.startswith("modelo - ") and f.endswith(".docx"))


def _condicoes(linhas):
    out = []
    for l in linhas:
        if ":" in l:
            k, v = l.split(":", 1)
            l = f"{k.strip().capitalize()}: {v.strip().lower()}"
        else:
            l = l[0].upper() + l[1:]
        out.append(l.rstrip(".;") + ";")
    if out:
        out[-1] = out[-1][:-1] + "."
    return out


def montar_dados(cab, ambientes_desc):
    end = cab.get("endereco", "")
    cidade = re.search(r",\s*([A-Za-zÀ-ÿ ]+)/([A-Z]{2})", end)
    cidade = f"{cidade.group(1).strip()}/{cidade.group(2)}" if cidade else "Sorocaba/SP"
    dia, mes, ano = cab.get("data", (1, 1, 2026))
    return {
        "tipo_vistoria": cab.get("tipo_vistoria", "Entrada"),
        "cabecalho": {
            "codigo": cab.get("codigo", ""), "finalidade": "Residencial",
            "tipo": "Apartamento" if re.search(r"\bApto\b|Apartamento", end, re.I) else "Casa",
            "administradora": cab.get("administradora", ""), "locador": "", "locatario": "",
            "endereco": end, "tecnico": "", "link_fotos": "", "area": cab.get("area", ""),
            "mobiliado": cab.get("mobiliado", ""), "energia": cab.get("energia", ""), "agua": cab.get("agua", ""),
            "chaves_simples": "", "chaves_tetra": "",
        },
        "cidade_data": f"{cidade}, {dia} de {MESES[mes - 1]} de {ano}.",
        "ambientes": ambientes_desc,
        "condicoes_gerais": _condicoes(cab.get("aspectos_gerais", [])),
        "assinaturas": {},
    }


def gerar_vistoria(pdf, zip_fotos, saida_docx, modelo="Particular", simular=False, economico=False,
                   progresso=print, paralelo=3, lote=True, modelo_ia="claude-opus-5-5"):
    lado = 1024 if economico else 1280
    PRECO_ENTRADA, PRECO_SAIDA = descrever.PRECOS[modelo_ia]
    # confere o modelo antes de gastar com a IA
    caminho_modelo = os.path.join(PASTA_MODELOS, f"modelo - {modelo}.docx")
    if not zipfile.is_zipfile(caminho_modelo):
        raise RuntimeError(f"O modelo Word '{modelo}' não abre neste servidor. Nada foi enviado à IA nem cobrado.")
    progresso("Lendo o PDF da Hauseful…")
    cab, ambientes = hauseful.ler_pdf(pdf)
    if not ambientes:
        raise hauseful.PdfInvalido("Nenhum ambiente foi encontrado neste PDF. Confira se é o relatório de vistoria "
                                   "exportado da Hauseful. Nada foi cobrado.")
    progresso(f"{len(ambientes)} ambientes encontrados. Associando as fotos originais…")
    with tempfile.TemporaryDirectory() as tmp:
        fotos = hauseful.ler_zip(zip_fotos, tmp) if zip_fotos else []
        ok, total, minima = hauseful.associar(ambientes, fotos)
        progresso(f"Fotos: {ok} de {total} associadas às originais (semelhança mínima {minima:.2f}).")
        tokens_img = descrever.tokens_estimados(ambientes, lado)
        fator = 0.5 if (lote and not simular) else 1.0
        progresso(f"Estimativa: ~{tokens_img/1e6:.2f} milhão de tokens de imagem ≈ US$ {tokens_img/1e6*PRECO_ENTRADA*fator:.2f} só de entrada"
                  + (" (modo lote, 50% de desconto)." if fator < 1 else "."))
        # pintura informada na Hauseful (início do relatório e aspectos gerais), para a IA não deduzir pela foto
        ctx = "; ".join(cab.get("pintura", []) + [l for l in cab.get("aspectos_gerais", []) if "pintura" in l.lower()])
        tipo = cab.get("tipo_vistoria", "Entrada")

        if simular:
            fn = descrever.simular_ambiente; cliente = None
        else:
            import anthropic
            cliente = anthropic.Anthropic(max_retries=4)
            fn = descrever.descrever_ambiente

        if cliente and lote:
            resultados = descrever.descrever_lote(cliente, ambientes, tipo, lado, ctx, progresso, modelo=modelo_ia)
        else:
            resultados = [None] * len(ambientes)
            def tarefa(i):
                a = ambientes[i]
                resultados[i] = fn(cliente, a, tipo, lado, ctx, modelo=modelo_ia) if cliente else fn(a)
                progresso(f"✔ {a['nome']} descrito.")
            with ThreadPoolExecutor(max_workers=paralelo) as ex:
                list(ex.map(tarefa, range(len(ambientes))))

    amb_desc, conferir, uso = [], [], {"entrada": 0, "saida": 0}
    for a, (posicoes, obs, u) in zip(ambientes, resultados):
        amb_desc.append({"nome": a["nome"].upper(), "posicoes": posicoes})
        conferir += [f"{a['nome']}: {o}" for o in obs]
        uso["entrada"] += u["entrada"]; uso["saida"] += u["saida"]

    # conferência por código, sem IA e sem custo (na simulação não há texto para conferir)
    alertas = [] if simular else conferencia.conferir(cab, [
        {"nome": a["nome"], "notas": a["notas"], "posicoes": d["posicoes"]} for a, d in zip(ambientes, amb_desc)])

    dados = montar_dados(cab, amb_desc)
    progresso(f"Gerando o Word no modelo {modelo}…")
    gerar_word.gerar(caminho_modelo, dados, saida_docx)
    with open(os.path.splitext(saida_docx)[0] + ".json", "w", encoding="utf-8") as f:
        custo = (uso["entrada"] / 1e6 * PRECO_ENTRADA + uso["saida"] / 1e6 * PRECO_SAIDA) * fator
        json.dump({"dados": dados, "conferir": conferir, "conferencia_automatica": alertas, "uso_tokens": uso, "modo": "lote" if fator < 1 else "imediato", "modelo_ia": modelo_ia,
                   "custo_usd": round(custo, 2)}, f, ensure_ascii=False, indent=1)
    progresso(f"Pronto: {saida_docx}")
    return {"saida": saida_docx, "conferir": conferir, "conferencia_automatica": alertas, "uso": uso, "custo_usd": round(custo, 2),
            "codigo": cab.get("codigo", ""), "ambientes": len(ambientes)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf"); ap.add_argument("zip"); ap.add_argument("saida")
    ap.add_argument("--modelo", default="Particular")
    ap.add_argument("--simular", action="store_true")
    ap.add_argument("--economico", action="store_true")
    ap.add_argument("--imediato", action="store_true", help="sem lote: pronto em minutos, preço cheio")
    ap.add_argument("--sonnet", action="store_true", help="Claude Sonnet 5.5 (metade do preço do Opus)")
    a = ap.parse_args()
    r = gerar_vistoria(a.pdf, a.zip, a.saida, a.modelo, a.simular, a.economico, lote=not a.imediato,
                       modelo_ia="claude-sonnet-5-5" if a.sonnet else "claude-opus-5-5")
    print(json.dumps(r, ensure_ascii=False, indent=1))
