"""Descreve cada ambiente a partir das fotos, no padrão de escrita da Dominai, usando o Claude.

Uma chamada por ambiente (ou mais, se o ambiente tiver mais de ~90 fotos).
Exemplos reais da base (vistorias.jsonl) do mesmo tipo de ambiente entram como referência de estilo.
"""
import base64, gc, io, json, os, re, unicodedata
from PIL import Image, ImageOps
import anthropic

MODELO = "claude-opus-5-5"   # padrão; cada vistoria passa o seu modelo (nada compartilhado entre usuários)
PRECOS = {"claude-opus-5-5": (4.00, 20.00), "claude-sonnet-5-5": (2.00, 10.00)}   # US$/milhão (entrada, saída)
ESFORCO = "medium"   # raciocínio: low | medium | high
MAX_FOTOS_CHAMADA = 90
BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vistorias.jsonl")

SISTEMA = """Você é vistoriador técnico da Dominai Engenharia (Sorocaba/SP) e redige laudos de vistoria de locação (entrada e saída).
Você recebe as fotos de UM ambiente, já separadas por posição (Paredes, Piso, Parede da frente, Parede direita, Parede esquerda, Parede de trás, Teto; "Geral" são fotos de visão geral, só para contexto).
Escreva o texto de cada posição exatamente no estilo da Dominai, como nos exemplos reais que vierem na mensagem.

Regras de redação:
- Fórmula: elemento + material + cor/acabamento + estado. Ex.: "Porta em madeira lisa com pintura esmaltada na cor branca, sem avarias; batente e guarnição no mesmo acabamento, sem avarias; fechadura cromada com maçaneta tipo alavanca, funcionando."
- Quantidades com dois dígitos: "01 ponto de tomada simples", "02 ralos".
- Estados usados pela Dominai: "sem avarias", "funcionando", "com desgastes de uso", "com manchas", "com sujidades", "com riscos", "com lascas", "trincado(a)", "com fissura", "com falhas de rejunte", "com oxidação", "solto(a)", "ausente". Seja objetivo; não use adjetivos vagos.
- Paredes: pintura (tipo, cor, estado), revestimentos, espelhos elétricos em geral. Piso: piso, rodapé, soleira, ralos. Parede X: o que está naquela parede (esquadrias, portas, pontos elétricos, louças, metais, armários). Teto: laje/forro, pintura, iluminação.
- Cada posição vira um parágrafo corrido, frases curtas separadas por ponto ou ponto e vírgula.

Como ler as fotos:
- Um dedo apontando indica avaria que o vistoriador quis registrar: identifique e descreva (trinca, lasca, mancha, falha de rejunte etc.).
- Instrumentos visíveis são testes: testador de tomada aceso = ponto de tomada funcionando; termômetro/água saindo no chuveiro = funcionando com AQ/AF; descarga acionada = funcionando; lâmpada acesa = funcionando.
- Olhe com atenção os detalhes de cada foto em alta resolução: trincas finas, lascas, manchas, oxidação, itens faltando (assento sanitário, puxador, espelho de tomada, lâmpada).
- Descreva só o que se vê. Nunca invente item ou marca.
- Tamanho: igual aos exemplos da Dominai. Frases diretas, sem explicar o raciocínio.
- Cada item fica em UMA posição só: o que está numa parede específica (porta, janela, tomada, louça) vai na parede dele, nunca em "Paredes".
- "funcionando" só quando o teste aparece na foto; sem teste visível, escreva só o estado (ex.: "sem avarias"), sem marcar conferência.
- Material padrão da Dominai pode ser assumido sem conferir: pintura em látex acrílico, espelhos em termoplástico, teto em laje (salvo forro evidente).
- Pintura nova ou antiga: siga o que foi informado para o imóvel ("não nova" = "pintura antiga"). Sem informação, escreva só "pintura", sem idade; nunca deduza a idade pela aparência. Se a foto contradiz claramente o informado, use [CONFERIR].
- Anotações do vistoriador são fatos medidos no local: use todas no texto, inclusive as quantidades.
- [CONFERIR: motivo] só para dúvida que muda o laudo (avaria que não dá para confirmar, item que parece faltar). No máximo 4 por ambiente. Escreva-o no ponto exato do texto e repita em "observacoes_revisor" com posição e número da foto. Sujidade, desgaste comum ou teste não fotografado não são motivo de conferência.
- Não cite números de foto no texto final, só dentro de [CONFERIR].

Responda somente no formato JSON pedido: uma entrada por posição recebida (exceto "Geral"), na ordem recebida."""

ARQ_REGRAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "REGRAS DA DOMINAI.txt")


def ler_regras(caminho=ARQ_REGRAS):
    """lê REGRAS DA DOMINAI.txt: ([regras de redação], [(de, para)])"""
    redacao, trocas, secao = [], [], None
    if not os.path.exists(caminho):
        return redacao, trocas
    for linha in open(caminho, encoding="utf-8"):
        l = linha.strip()
        if not l or l.startswith("#"):
            continue
        if l.startswith("[") and l.endswith("]"):
            secao = _sem_acento(l[1:-1])
        elif secao == "redacao":
            redacao.append(l.lstrip("-• ").strip())
        elif secao == "trocas" and "=>" in l:
            de, para = (x.strip() for x in l.split("=>", 1))
            if de:
                trocas.append((de, para))
    return redacao, trocas


def aplicar_trocas(texto, trocas):
    for de, para in trocas:
        # mantém a maiúscula de início de frase
        texto = re.sub(r"(?<!\w)" + re.escape(de) + r"(?!\w)",
                       lambda m: para[:1].upper() + para[1:] if m.group(0)[:1].isupper() else para,
                       texto, flags=re.IGNORECASE)
    return re.sub(r"  +", " ", texto).strip()


ESQUEMA = {
    "type": "object",
    "properties": {
        "posicoes": {"type": "array", "items": {
            "type": "object",
            "properties": {"posicao": {"type": "string"}, "texto": {"type": "string"}},
            "required": ["posicao", "texto"], "additionalProperties": False}},
        "observacoes_revisor": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["posicoes", "observacoes_revisor"], "additionalProperties": False,
}


def _sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


# nomes diferentes para o mesmo tipo de ambiente (sem acento); vale o primeiro grupo que casar
GRUPOS = [
    ("banheiro", r"banheiro|banho|lavabo|wc"),
    ("sacada", r"sacada|varanda|varnada"),
    ("closet", r"closet"),
    ("hall", r"hall|corredor|circulacao"),
    ("cozinha", r"cozinha|copa"),
    ("area de servico", r"area de servico|lavanderia"),
    ("area de lazer", r"area (de )?(lazer|gourmet|churrasqueira|piscina)|churrasqueira"),
    ("dormitorio", r"dormitorio|suite|quarto"),
    ("deposito", r"deposito|despensa"),
    ("garagem", r"garagem|estacionamento"),
    ("sala", r"sala|living"),
]


def _nome_limpo(nome):
    """'Dormitório 02' -> 'dormitorio'"""
    return re.sub(r"[\s\d]+", " ", _sem_acento(nome)).strip()


def _grupo(nome):
    limpo = _nome_limpo(nome)
    return next((g for g, rx in GRUPOS if re.match(rf"(?:{rx})\b", limpo)), limpo)


_BASE = None
def exemplos(tipo_ambiente, n=2, nome=""):
    """textos reais da base para o mesmo tipo de ambiente, de tamanho típico (nem curtos nem os mais longos)

    Prefere ambientes com o mesmo nome; se houver poucos, usa todos do mesmo grupo. Traz no máximo
    um por laudo e já aplica as trocas de vocabulário, para a IA não copiar o termo antigo.
    """
    global _BASE
    if _BASE is None:
        _BASE = []
        if os.path.exists(BASE):
            for i, l in enumerate(open(BASE, encoding="utf-8")):
                v = json.loads(l)
                for a in v["ambientes"]:
                    _BASE.append((i, _sem_acento(a.get("ambiente_base") or a["ambiente"]), a))
    def tamanho(a):
        return sum(len(p["texto"]) for p in a["posicoes"])
    grupo = _grupo(tipo_ambiente)
    cand = [(i, a) for i, base, a in _BASE if _grupo(base) == grupo and tamanho(a)]
    for alvo in (nome, tipo_ambiente):
        iguais = [(i, a) for i, a in cand if _nome_limpo(a.get("ambiente_base") or a["ambiente"]) == _nome_limpo(alvo)]
        if len(iguais) >= 10:
            cand = iguais
            break
    completos = [(i, a) for i, a in cand if len(a["posicoes"]) >= 5]
    cand = completos if len(completos) >= n else cand
    if not cand:
        return ""
    # alvo: um pouco acima do laudo mediano (percentil 65)
    alvo = sorted(tamanho(a) for _, a in cand)[int((len(cand) - 1) * 0.65)]
    cand.sort(key=lambda x: abs(tamanho(x[1]) - alvo))
    escolhidos, laudos = [], set()
    for i, a in cand:
        if i not in laudos:
            escolhidos.append(a); laudos.add(i)
        if len(escolhidos) == n:
            break
    _, trocas = ler_regras()
    blocos = []
    for a in escolhidos:
        linhas = [f"{a['ambiente']}:"] + [f"  {p['posicao'].capitalize()}: {aplicar_trocas(p['texto'], trocas)}" for p in a["posicoes"]]
        blocos.append("\n".join(linhas))
    return "\n\n".join(blocos)


def _img_b64(foto, lado_max):
    caminho = foto.get("original")
    img = Image.open(caminho) if caminho else foto["miniatura"]
    img = ImageOps.exif_transpose(img).convert("RGB")
    img.thumbnail((lado_max, lado_max))
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode()


def _partes(amb):
    """divide as posições em grupos de até MAX_FOTOS_CHAMADA fotos (Geral vai em todos)"""
    geral = amb["posicoes"].get("Geral", [])[:4]
    limite = MAX_FOTOS_CHAMADA - len(geral)
    grupos, atual, n = [], [], 0
    for pos, fotos in amb["posicoes"].items():
        if pos == "Geral":
            continue
        for i in range(0, len(fotos), limite):
            pedaco = fotos[i:i + limite]
            if n + len(pedaco) > limite and atual:
                grupos.append(atual); atual, n = [], 0
            atual.append((pos, pedaco, i)); n += len(pedaco)
    if atual:
        grupos.append(atual)
    return geral, grupos


def tokens_estimados(ambientes, lado_max=1280):
    """estimativa de tokens de entrada só das imagens (largura*altura/750)"""
    total = 0
    for a in ambientes:
        for fotos in a["posicoes"].values():
            for f in fotos:
                if f.get("original"):
                    with Image.open(f["original"]) as im:
                        w, h = im.size
                else:
                    w, h = f["miniatura"].size
                k = min(1.0, lado_max / max(w, h))
                total += int(w * k * h * k / 750)
    return total


def _conteudos(amb, tipo_vistoria, lado_max, contexto):
    """uma lista de blocos (texto + fotos) para cada chamada do ambiente"""
    geral, grupos = _partes(amb)
    todas = [p for p in amb["posicoes"] if p != "Geral"]
    saida = []
    for grupo in grupos:
        conteudo = [{"type": "text", "text":
                     f"Vistoria de {tipo_vistoria}. Ambiente: {amb['nome']} (tipo {amb['tipo']}).\n"
                     + (f"Informado pelo vistoriador para o imóvel: {contexto}\n" if contexto else "")
                     + f"Posições deste ambiente: {', '.join(todas)}."
                     + (f" Nesta parte você recebe só: {', '.join(dict.fromkeys(p for p, _, _ in grupo))}; as outras são descritas em outra parte, não as comente.\n" if len(grupos) > 1 else "\n")
                     + (("Anotações do vistoriador no app:\n" + "\n".join(amb["notas"]) + "\n") if amb["notas"] else "")
                     + "\nExemplos reais da Dominai para este tipo de ambiente (siga o estilo, não copie o conteúdo):\n"
                     + (exemplos(amb["tipo"], nome=amb["nome"]) or "(sem exemplos)")}]
        for k, f in enumerate(geral, 1):
            conteudo += [{"type": "text", "text": f"Geral — foto {k}"},
                         {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _img_b64(f, lado_max)}}]
        nomes = []
        for pos, fotos, ini in grupo:
            nomes.append(pos)
            for k, f in enumerate(fotos, ini + 1):
                conteudo += [{"type": "text", "text": f"{pos} — foto {k}"},
                             {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _img_b64(f, lado_max)}}]
        conteudo.append({"type": "text", "text": "Posições a descrever, nesta ordem: " + "; ".join(dict.fromkeys(nomes))})
        saida.append(conteudo)
    return saida


def sistema_completo():
    """instruções fixas + regras de padronização do arquivo REGRAS DA DOMINAI.txt"""
    redacao, _ = ler_regras()
    if not redacao:
        return SISTEMA
    return (SISTEMA + "\n\nRegras de padronização da Dominai (obrigatórias; valem acima dos exemplos e das regras anteriores):\n"
            + "\n".join(f"- {r}" for r in redacao))


def _params(conteudo, modelo=MODELO):
    """parâmetros comuns ao modo imediato e ao lote"""
    return dict(
        model=modelo,
        max_tokens=32000,
        output_config={"effort": ESFORCO, "format": {"type": "json_schema", "schema": ESQUEMA}},
        system=[{"type": "text", "text": sistema_completo(), "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": conteudo}],
    )


def _juntar(amb, respostas):
    """junta as respostas (uma por parte) no formato do Word"""
    textos, obs, uso = {}, [], {"entrada": 0, "saida": 0}
    _, trocas = ler_regras()
    for resp in respostas:
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"O modelo recusou o ambiente {amb['nome']}.")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError(f"Resposta cortada no ambiente {amb['nome']} (max_tokens).")
        dados = json.loads(next(b.text for b in resp.content if b.type == "text"))
        for p in dados["posicoes"]:
            textos[p["posicao"]] = (textos.get(p["posicao"], "") + " " + p["texto"]).strip()
        obs += dados["observacoes_revisor"]
        uso["entrada"] += resp.usage.input_tokens + (resp.usage.cache_read_input_tokens or 0) + (resp.usage.cache_creation_input_tokens or 0)
        uso["saida"] += resp.usage.output_tokens
    ordem = [p for p in amb["posicoes"] if p != "Geral"]
    return [{"posicao": p, "texto": aplicar_trocas(textos.get(p, "[CONFERIR: posição não descrita]"), trocas)} for p in ordem], obs, uso


def descrever_ambiente(cliente, amb, tipo_vistoria, lado_max=1280, contexto="", modelo=MODELO):
    """modo imediato (preço cheio): uma chamada por parte, com fallback em caso de recusa"""
    respostas = []
    for conteudo in _conteudos(amb, tipo_vistoria, lado_max, contexto):
        with cliente.beta.messages.stream(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **_params(conteudo, modelo)
        ) as stream:
            respostas.append(stream.get_final_message())
    return _juntar(amb, respostas)


LIMITE_LOTE_BYTES = 20 * 1024 * 1024   # lotes pequenos para economizar memória (a API aceita até 256 MB)


def descrever_lote(cliente, ambientes, tipo_vistoria, lado_max=1280, contexto="", progresso=print, intervalo=30, modelo=MODELO):
    """modo lote (Batch API, 50% mais barato): envia tudo de uma vez e espera o resultado"""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    # monta e envia aos poucos: cada lote vai embora assim que passa de LIMITE_LOTE_BYTES,
    # para nunca ter todas as fotos na memória ao mesmo tempo (a nuvem gratuita tem pouca RAM)
    pedidos, ids, atual, tam = [], [], [], 0   # pedidos: (custom_id, indice_ambiente)

    def enviar():
        nonlocal atual, tam
        if atual:
            b = cliente.messages.batches.create(requests=[
                Request(custom_id=cid, params=MessageCreateParamsNonStreaming(**params)) for cid, params in atual])
            ids.append(b.id)
            atual, tam = [], 0
            gc.collect()

    for i, amb in enumerate(ambientes):
        for k, conteudo in enumerate(_conteudos(amb, tipo_vistoria, lado_max, contexto)):
            params = _params(conteudo, modelo)
            t = sum(len(b.get("source", {}).get("data", "")) for b in conteudo) + 20000
            if atual and tam + t > LIMITE_LOTE_BYTES:
                enviar()
            cid = f"a{i:02d}-p{k}"
            atual.append((cid, params)); tam += t
            pedidos.append((cid, i))
    enviar()
    progresso(f"Enviado em lote ({len(pedidos)} pedidos, {len(ids)} lote(s): {', '.join(ids)}). "
              "Normalmente fica pronto em minutos; pode levar até 24 h.")

    import time
    inicio = time.time()
    pendentes = set(ids)
    while pendentes:
        time.sleep(intervalo)
        for bid in list(pendentes):
            b = cliente.messages.batches.retrieve(bid)
            if b.processing_status == "ended":
                pendentes.discard(bid)
        progresso(f"Aguardando o lote… {int((time.time() - inicio) / 60)} min"
                  + ("" if pendentes else " — concluído."))

    por_id, erros = {}, []
    for bid in ids:
        for r in cliente.messages.batches.results(bid):
            if r.result.type == "succeeded":
                por_id[r.custom_id] = r.result.message
            else:
                detalhe = getattr(getattr(getattr(r.result, "error", None), "error", None), "message", "")
                erros.append(f"{r.custom_id}: {r.result.type} {detalhe}".strip())
    if erros:
        raise RuntimeError("Pedidos do lote com erro: " + "; ".join(erros))

    saida = []
    for i, amb in enumerate(ambientes):
        respostas = [por_id[cid] for cid, j in pedidos if j == i]
        saida.append(_juntar(amb, respostas))
    return saida


def simular_ambiente(amb, *_, **__):
    """sem chamar a API: só para testar o fluxo e o Word"""
    pos = [{"posicao": p, "texto": f"[SIMULAÇÃO] {len(f)} fotos ({sum(1 for x in f if x.get('original'))} originais)."}
           for p, f in amb["posicoes"].items() if p != "Geral"]
    return pos, [], {"entrada": 0, "saida": 0}
