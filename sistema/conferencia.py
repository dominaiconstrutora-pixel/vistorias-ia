"""Conferência automática do laudo: regras simples, sem IA e sem custo.

Só avisa o revisor; nunca muda o texto. Procura:
  1. anotação do vistoriador que não aparece no texto;
  2. o mesmo equipamento descrito em mais de uma posição do ambiente;
  3. contradição entre os aspectos gerais (Hauseful) e as descrições.
"""
import re, unicodedata

# equipamentos que costumam ser únicos no ambiente
UNICOS = {
    "ar-condicionado": r"ar[- ]condicionado",
    "vaso sanitário": r"vaso sanitario",
    "chuveiro": r"chuveiro",
    "lavatório": r"lavatorio",
    "coifa": r"coifa",
    "fogão": r"fogao",
    "interfone": r"interfone",
    "quadro de distribuição": r"quadro de distribuicao",
}
# menção a outra coisa: "controle do ar-condicionado", "selagem do vaso sanitário", "junto ao chuveiro"
MENCAO = r"\b(?:d[eoa]s?|para|n[oa]|ao|e)\s+(?:o |a )?$"
APARELHO = r"\b(?:aparelhos?|unidades?|maquinas?) de $"

AVARIA_ELETRICA = r"sem funcionamento|nao funciona|fiacao (?:eletrica )?(?:aparente|exposta)|fios? (?:solto|exposto)s?|sem espelho"
ESTOFADO = r"almofada|sofa|tecido|cortina|colchao"   # "fio solto" de costura não é elétrico
MOVEIS = r"\b(?:cama|sofa|colchao|poltrona|cadeiras?|mesa (?:de centro|de jantar|redonda|em|com))\b"
VAZIAS = {"para", "com", "sem", "uma", "uns", "nao", "dos", "das", "que", "por", "ambiente", "foto", "fotos"}


def _norm(s):
    s = unicodedata.normalize("NFD", s.lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _sem_marcas(s):
    """tira os trechos [CONFERIR: ...], que são dúvida e não afirmação"""
    return re.sub(r"\[conferir:[^\]]*\]", " ", s)


def _nota_usada(nota, texto):
    """a anotação aparece no texto? números precisam vir junto da mesma palavra ("17 spots")"""
    for num, palavra in re.findall(r"\b(\d{1,3}) ([a-z]{3,})", nota):
        if not re.search(rf"\b0*{int(num)} (?:[a-z]+ ){{0,3}}{palavra[:5]}", texto):
            return False
    palavras = [p for p in re.findall(r"[a-z]{3,}", nota) if p not in VAZIAS]
    if not palavras:
        return True
    achadas = sum(1 for p in palavras if re.search(rf"\b{p[:5]}", texto))
    return achadas * 2 >= len(palavras)


def _anotacoes(amb, textos):
    tudo, avisos = " ".join(textos.values()), []
    for nota in amb.get("notas", []):
        if "possui avaria?" in nota:      # pergunta padrão da Hauseful, não é anotação livre
            continue
        pos, _, conteudo = nota.partition(":")
        if conteudo.strip() and not _nota_usada(_norm(conteudo), tudo):
            avisos.append(f"{amb['nome']}: a anotação do vistoriador \"{conteudo.strip()}\" não foi encontrada no texto.")
    return avisos


def _repetidos(amb, textos):
    avisos = []
    for item, rx in UNICOS.items():
        onde = []
        for pos, t in textos.items():
            for m in re.finditer(rx, t):
                antes = t[:m.start()]
                if re.search(APARELHO, antes) or not re.search(MENCAO, antes):
                    onde.append(pos); break
        if len(onde) > 1:
            avisos.append(f"{amb['nome']}: {item} aparece em mais de uma posição ({', '.join(onde)}). Confirme se é o mesmo.")
    return avisos


def _contradicoes(cab, ambientes):
    gerais = [_norm(l) for l in cab.get("aspectos_gerais", [])]
    def informado(rotulo, valor):
        return any(re.match(rf"{rotulo}\s*:\s*{valor}\b", l) for l in gerais)
    def onde(rx, posicoes=None, ignorar=None):
        return [f"{nome} ({pos})" for nome, textos in ambientes for pos, t in textos.items()
                if (posicoes is None or posicoes(pos))
                and any(re.search(rx, f) and not (ignorar and re.search(ignorar, f)) for f in re.split(r"[.;]", t))]
    casos = [
        ("instalações elétricas \"conforme\"", informado("instalacoes eletricas", "conforme"),
         onde(AVARIA_ELETRICA, ignorar=ESTOFADO), "há problema elétrico descrito"),
        ("pintura das paredes \"nova\"", informado("pintura paredes", "nova"),
         onde(r"pintura antiga em latex", lambda p: p != "Teto"), "o texto diz pintura antiga"),
        ("pintura dos tetos \"nova\"", informado("pintura tetos", "nova"),
         onde(r"pintura antiga em latex", lambda p: p == "Teto"), "o texto diz pintura antiga"),
        ("imóvel \"não mobiliado\"", _norm(cab.get("mobiliado", "")).startswith("nao"),
         onde(MOVEIS), "há móveis descritos"),
    ]
    return [f"Aspectos gerais: {rotulo}, mas {motivo} em {', '.join(locais)}."
            for rotulo, vale, locais, motivo in casos if vale and locais]


def conferir(cab, ambientes):
    """ambientes: [{"nome", "notas", "posicoes": [{"posicao", "texto"}]}]. Retorna a lista de avisos."""
    avisos, normais = [], []
    for amb in ambientes:
        textos = {p["posicao"]: _sem_marcas(_norm(p["texto"])) for p in amb["posicoes"]}
        normais.append((amb["nome"], textos))
        avisos += _anotacoes(amb, textos) + _repetidos(amb, textos)
    return _contradicoes(cab, normais) + avisos
