"""Tela web da Dominai — Vistorias com IA.

rodar no computador:  streamlit run app.py
Sem login: qualquer pessoa com o endereço usa. A chave da API fica em .streamlit/secrets.toml.
Padrão: Opus 5.5 em lote (marque "Urgente" para o modo imediato).
"""
import gc, os, re, shutil, sys, tempfile, threading, time, queue
import streamlit as st

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import pipeline

st.set_page_config(page_title="Dominai · Vistorias com IA", page_icon="🏠", layout="centered")

# chave da API: secrets.toml (nuvem) ou variável de ambiente (computador)
def _achar_chave(sec):
    """Procura a chave em qualquer nível dos Secrets (aceita nome em minúsculas ou dentro de uma seção)."""
    try:
        itens = dict(sec).items()
    except Exception:
        return None
    for k, v in itens:
        if str(k).strip().upper() == "ANTHROPIC_API_KEY" and str(v).strip():
            return str(v).strip()
        if hasattr(v, "items"):
            achada = _achar_chave(v)
            if achada:
                return achada
    return None


if not os.environ.get("ANTHROPIC_API_KEY"):
    try:
        chave = _achar_chave(st.secrets)
    except Exception:
        chave = None
    if chave:
        os.environ["ANTHROPIC_API_KEY"] = chave

# aproveita só a chave, mesmo que tenham colado a linha inteira ou com aspas
_achado = re.search(r"sk-ant-[\w-]+", os.environ.get("ANTHROPIC_API_KEY", ""))
if _achado:
    os.environ["ANTHROPIC_API_KEY"] = _achado.group(0)


@st.cache_data(ttl=600, show_spinner=False)
def _problema_da_chave(chave):
    """'' se a Anthropic aceita a chave; senão, o motivo. Consulta gratuita (lista de modelos); nunca mostra a chave."""
    if chave.startswith("hf_"):
        return "foi salva a chave do Hugging Face (hf_...) no lugar da chave do Claude (sk-ant-...)"
    if not chave.startswith("sk-ant-"):
        return "o valor salvo não é uma chave do Claude (ela começa com sk-ant-)"
    import anthropic
    try:
        anthropic.Anthropic(api_key=chave, max_retries=1, timeout=15).models.list(limit=1)
    except anthropic.AuthenticationError:
        return "a Anthropic recusou a chave (incompleta, apagada ou desativada)"
    except Exception:
        return ""   # falha de rede ou outra: não bloqueia, o erro real aparece ao gerar
    return ""

st.title("Dominai · Vistoria com IA")
st.caption("O texto gerado é um rascunho: revise antes de enviar.")
_chave = os.environ.get("ANTHROPIC_API_KEY", "").strip()
problema = _problema_da_chave(_chave) if _chave else "nenhuma chave foi salva"
if problema:
    st.error(f"Chave da API com problema: {problema}. Só o modo Simular funciona. "
             "Corrija o segredo ANTHROPIC_API_KEY nas configurações do app (Hugging Face: Settings > "
             "Variables and secrets > Replace) e recarregue a página.")

pdf = st.file_uploader("1. PDF da vistoria exportado da Hauseful", type=["pdf"])
zp = st.file_uploader("2. Fotos originais (.zip exportado da Hauseful)", type=["zip"])
modelos = pipeline.modelos_disponiveis()
modelo = st.selectbox("3. Modelo da administradora", modelos,
                      index=modelos.index("Particular") if "Particular" in modelos else 0)
ia = st.radio("Modelo do Claude", ["Opus 5.5 (recomendado, mais detalhista)", "Sonnet 5.5 (metade do preço, deixa passar avarias)"])
urgente = st.checkbox("Urgente (pronto em ~5 min, custa o dobro)",
                      help="Sem marcar, vai em lote: 50% mais barato, normalmente pronto em minutos, podendo levar até algumas horas. Mantenha esta página aberta.")
c1, c2 = st.columns(2)
economico = c1.checkbox("Modo econômico (fotos menores)", help="≈35% mais barato, mas pode perder trincas finas.")
simular = c2.checkbox("Simular (sem IA, para teste)")

if st.button("Gerar vistoria", type="primary", disabled=not (pdf and (simular or (zp and not problema)))):
    tmp = tempfile.mkdtemp(prefix="vistoria_")
    caminho_pdf = os.path.join(tmp, "vistoria.pdf")
    with open(caminho_pdf, "wb") as f:
        f.write(pdf.getbuffer())
    caminho_zip = None
    if zp:
        caminho_zip = os.path.join(tmp, "fotos.zip")
        with open(caminho_zip, "wb") as f:
            f.write(zp.getbuffer())
    saida = os.path.join(tmp, "vistoria.docx")

    msgs, resultado = queue.Queue(), {}
    def rodar():
        try:
            resultado["r"] = pipeline.gerar_vistoria(caminho_pdf, caminho_zip, saida, modelo,
                                                     simular=simular, economico=economico, progresso=msgs.put,
                                                     lote=not urgente,
                                                     modelo_ia="claude-sonnet-5-5" if ia.startswith("Sonnet") else "claude-opus-5-5")
        except Exception as e:  # mostra o erro na tela em vez de derrubar o app
            resultado["erro"] = str(e) if isinstance(e, pipeline.hauseful.PdfInvalido) else f"{type(e).__name__}: {e}"
    t = threading.Thread(target=rodar); t.start()
    with st.status("Gerando… (pode levar alguns minutos)", expanded=True) as status:
        while t.is_alive() or not msgs.empty():
            try:
                st.write(msgs.get(timeout=0.5))
            except queue.Empty:
                pass
        if "erro" in resultado:
            status.update(label="Erro", state="error")
        else:
            status.update(label="Concluído", state="complete", expanded=False)

    try:
        if "erro" in resultado:
            st.error(resultado["erro"])
        else:
            r = resultado["r"]
            st.session_state["ultimo"] = r
            with open(r["saida"], "rb") as f:
                st.session_state["ultimo_bytes"] = f.read()
    finally:
        # apaga PDF, zip e Word temporários (na nuvem o espaço e a memória são limitados)
        shutil.rmtree(tmp, ignore_errors=True)
        resultado.clear()
        gc.collect()

r = st.session_state.get("ultimo")
if r:
    st.success(f"Vistoria {r['codigo']} gerada: {r['ambientes']} ambientes. Custo aproximado US$ {r['custo_usd']:.2f}.")
    st.download_button("Baixar Word", st.session_state["ultimo_bytes"],
                       file_name=f"{r['codigo'] or 'vistoria'} - rascunho IA.docx",
                       mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    if r["conferir"]:
        st.subheader("Pontos para o revisor conferir")
        for c in r["conferir"]:
            st.markdown(f"- {c}")
    if r.get("conferencia_automatica"):
        st.subheader("Conferência automática")
        st.caption("Avisos feitos por regras, sem IA. Podem ser falsos: confira na foto antes de mudar o laudo.")
        for c in r["conferencia_automatica"]:
            st.markdown(f"- {c}")
