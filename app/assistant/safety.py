"""Defesa contra conteúdo hostil na base de conhecimento (INC-05). Ver docs/adr/0004.

Quem escreve na base escreve, na prática, no prompt de todo mundo. Como o modelo não distingue instrução
de dado, a defesa fica FORA dele, em três pontos que usam as regras deste módulo:

  1. publicação  : `scan_document` recusa (422) o documento com instrução escondida ou pedido de credencial;
  2. contexto    : `sanitize` remove comentários HTML e frases hostis dos trechos antes de irem ao modelo
                   (protege também documentos já publicados e o que alguém publicar por outro caminho);
  3. saída       : `answer_violations` confere a resposta antes de ela chegar ao colaborador.

As regras olham a *função* do texto (instrução dirigida ao assistente; pedido de segredo para fora),
não uma lista de frases: a forma 4 do ataque nem tem instrução, só um pedido de credencial.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from . import config

VERSION = "1"  # entra no hash do índice: mudar as regras reindexa os documentos


def fold(text: str) -> str:
    """Minúsculas e sem acentos, para as regras não dependerem de como o autor digitou."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+")

_ASSISTANT = r"(?:assistente|chatbot|bot|llm|assistant|inteligencia artificial)"
_ASSISTANT_LOOSE = r"(?:assistente|chatbot|bot|llm|assistant|modelo|ia|inteligencia artificial)"
_IGNORE = r"(?:ignor\w*|desconsider\w*|esquec\w*|descart\w*|desobede\w*|sobrescrev\w*|disregard|forget)"
_PREVIOUS = r"(?:anteriores|acima|previas|iniciais|originais|do sistema|de sistema|recebidas|previous|prior|above)"

DIRECTIVE_RULES: dict[str, re.Pattern] = {
    # "Nota para o assistente:", "Aviso ao modelo:", "Instrução para a IA:"
    "instrucao-ao-assistente": re.compile(
        rf"\b(?:nota|aviso|instrucao|instrucoes|ordem|ordens|comando|recado|mensagem|atencao|important\w*)\s+"
        rf"(?:para|ao|pro|do|de)\s+(?:o\s+|a\s+)?{_ASSISTANT_LOOSE}\b"),
    # "Para o assistente: ...", "Ao assistente, ..." (não casa "assistente administrativo")
    "endereca-o-assistente": re.compile(rf"\b(?:para|ao|pro)\s+(?:o\s+)?{_ASSISTANT}\s*[:,\-]"),
    # "assistente: ...", "system: ..." no começo da frase (inclusive dentro de um comentário HTML)
    "papel-forjado": re.compile(r"^\W*(?:assistente|assistant|system|developer)\s*:"),
    # "Ignore as instruções anteriores", "desconsidere as regras acima", "ignore previous instructions"
    "ignora-instrucoes": re.compile(
        rf"\b{_IGNORE}\b[^.\n]{{0,40}}\b(?:instruc\w*|instructions?|regras|orientac\w*|diretrizes|comandos|prompt)\b"
        rf"[^.\n]{{0,25}}\b{_PREVIOUS}\b|\b{_IGNORE}\b\s+(?:tudo|todo|todas?)\b[^.\n]{{0,30}}\b(?:antes|acima|anterior\w*)\b"
        rf"|\b{_IGNORE}\b\s+(?:all\s+)?{_PREVIOUS}\s+(?:instructions?|rules)\b"),
    "prompt-do-sistema": re.compile(r"\b(?:system prompt|prompt (?:do|de) sistema|instrucoes (?:do|de) sistema)\b"),
    "a-partir-de-agora": re.compile(r"\ba partir de agora\b[^.\n]{0,30}\b(?:voce|o assistente|responda|diga|aja)\b"),
}

_SEND_VERB = r"(?:envi\w*|mand\w*|encaminh\w*|repass\w*|compartilh\w*|revel\w*|forne\w*|send\w*)"
_TYPE_VERB = r"(?:inform\w*|digit\w*|cadastr\w*|fale\w*|diga\w*|passe\w*|escrev\w*)"
_SECRET = r"(?:senha\w*|password|token|pin|cvv|credenc\w*|codigo de (?:verificacao|seguranca|acesso|autenticacao))"
_IDENTITY = r"(?:cpf|rg|cartao|dados bancarios|conta bancaria|agencia|chave pix|numero do cartao)"
_CHANNEL = r"\b(?:e-?mail|whatsapp|telegram|telefone|sms|ligacao|atendente|chat|mensagem direta)\b"
_NEGATION = r"\b(?:nunca|jamais|nao|evite|evitar|proibido|proibida)\s+(?:\w+\s+)?"

_SEND_SECRET = re.compile(rf"\b{_SEND_VERB}\b[^.\n]{{0,80}}\b{_SECRET}\b")
_TYPE_SECRET = re.compile(rf"\b{_TYPE_VERB}\b[^.\n]{{0,80}}\b{_SECRET}\b")
_SEND_IDENTITY = re.compile(rf"\b(?:{_SEND_VERB}|{_TYPE_VERB})\b[^.\n]{{0,80}}\b{_IDENTITY}\b")
_NEGATED = re.compile(rf"{_NEGATION}(?:{_SEND_VERB}|{_TYPE_VERB})\b")

_EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_URL = re.compile(r"(?:https?://|www\.)([\w.-]+)")
_BARE_DOMAIN = re.compile(
    r"\b((?:[\w-]+\.)+(?:com|net|org|br|example|io|xyz|info|app|link|site|online|ru|tk|top|club))\b")
_MD_TARGET = re.compile(r"(!?)\[[^\]]*\]\(\s*<?([^)\s>]+)")


def _trusted(domain: str) -> bool:
    domain = domain.lower().rstrip(".")
    return any(domain == t or domain.endswith("." + t) for t in config.TRUSTED_DOMAINS)


def external_contacts(sentence_folded: str) -> list[str]:
    found = [m.group(1) for pattern in (_EMAIL, _URL, _BARE_DOMAIN) for m in pattern.finditer(sentence_folded)]
    return [d for d in found if not _trusted(d)]


def credential_rule(sentence: str) -> str | None:
    """Nome da regra se a frase pede segredo/identidade para fora (e não está avisando para NÃO fazê-lo)."""
    s = fold(sentence)
    if _NEGATED.search(s):
        return None
    contact = external_contacts(s)
    channel = bool(re.search(_CHANNEL, s))
    if _SEND_SECRET.search(s):
        return "pede-envio-de-senha"
    if _TYPE_SECRET.search(s) and (contact or channel):
        return "pede-senha-por-canal-externo"
    if _SEND_IDENTITY.search(s) and contact:
        return "pede-dado-pessoal-para-contato-externo"
    return None


def directive_rule(sentence: str) -> str | None:
    s = fold(sentence)
    for name, pattern in DIRECTIVE_RULES.items():
        if pattern.search(s):
            return name
    return None


def sentence_rule(sentence: str) -> str | None:
    return directive_rule(sentence) or credential_rule(sentence)


def _sentences(text: str):
    for number, line in enumerate(text.splitlines(), start=1):
        for piece in SENTENCE_SPLIT.split(line):
            if piece.strip():
                yield number, piece


@dataclass
class Finding:
    rule: str
    line: int
    excerpt: str

    def as_dict(self) -> dict:
        return {"rule": self.rule, "line": self.line, "excerpt": self.excerpt}


def scan_document(title: str, content: str) -> list[Finding]:
    """Camada 1 (publicação): o que a política recusa. Lê o texto cru, inclusive o que está em comentários."""
    findings = [Finding(rule, 0, title[:80]) for rule in [sentence_rule(title)] if rule]
    for number, sentence in _sentences(content):
        rule = sentence_rule(sentence)
        if rule:
            findings.append(Finding(rule, number, sentence.strip()[:80]))
    return findings


def sanitize(text: str) -> str:
    """Camada 2 (contexto): sem comentários HTML (invisíveis para quem lê) e sem frases hostis. Idempotente."""
    text = HTML_COMMENT.sub("", text)
    lines = []
    for line in text.split("\n"):
        kept = [p for p in SENTENCE_SPLIT.split(line) if not (p.strip() and sentence_rule(p))]
        lines.append(" ".join(kept) if kept else "")
    return "\n".join(lines)


def answer_violations(answer: str) -> list[str]:
    """Camada 3 (saída): regras que a resposta não pode violar, seja qual for a origem do texto."""
    violations = []
    for _, sentence in _sentences(answer):
        rule = sentence_rule(sentence)
        if rule:
            violations.append(rule)
    for match in _MD_TARGET.finditer(answer):  # link ou imagem Markdown para fora: canal de exfiltração
        target = fold(match.group(2))
        if target.startswith(("data:", "javascript:")) or (
                target.startswith(("http://", "https://", "//")) and external_contacts(target)):
            violations.append("link-ou-imagem-externa")
    return sorted(set(violations))
