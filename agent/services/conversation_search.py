"""Busca de um termo na timeline local de UM contato (módulo puro, sem I/O nem LLM).

A timeline (``contact_filesystem``) guarda ``{ts, source_id, text_preview}``; a direção
está no prefixo do ``text_preview``: ``[eu] …`` (usuário), ``[<rótulo>] …`` (contato),
``[grupo] …`` (participante de grupo, nunca buscado). A busca roda só no corpo, depois
do prefixo, com fold de acento/caixa. ``format_result`` envolve todo texto de mensagem
(inclusive o do próprio usuário, que aqui é dado recuperado) e o rótulo do contato em
``wrap_external``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo

from services.evolution_discovery import fold
from services.untrusted import wrap_external

MIN_TERM_CHARS = 2
DAYS_MIN, DAYS_MAX = 1, 365
LIMIT_MIN, LIMIT_MAX = 1, 20
HIT_CHARS = 240
CONTEXT_CHARS = 120
MAX_REPLY_CHARS = 3000

SPEAKER_ME = "eu"
KIND_ME, KIND_CONTACT, KIND_GROUP = "me", "contact", "group"

_PREFIX_RE = re.compile(r"^\[([^\]\n]{1,80})\]\s?")


def split_speaker(text_preview: str | None) -> tuple[str, str, str]:
    """``(speaker, body, kind)``. kind: ``me`` | ``contact`` | ``group``.

    Sem prefixo (linhas antigas): speaker vazio, corpo inteiro, kind ``contact``.
    Linhas ``[grupo] …`` têm kind ``group`` e devem ser ignoradas pela busca.
    """
    text = text_preview or ""
    m = _PREFIX_RE.match(text)
    if not m:
        return "", text.strip(), KIND_CONTACT
    label, body = m.group(1).strip(), text[m.end():].strip()
    key = label.casefold()
    if key == SPEAKER_ME:
        return label, body, KIND_ME
    if key == "grupo":
        return label, body, KIND_GROUP
    return label, body, KIND_CONTACT


@dataclass(frozen=True)
class Message:
    ts: datetime
    speaker: str
    body: str
    from_me: bool


@dataclass(frozen=True)
class Hit:
    message: Message
    before: Message | None = None
    after: Message | None = None


@dataclass
class SearchResult:
    term: str
    days: int
    limit: int
    hits: list[Hit] = field(default_factory=list)
    total_matches: int = 0
    scanned: int = 0
    error: str = ""


def _parse_ts(value) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _clamp(value, lo: int, hi: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def search_entries(
    entries: list[dict],
    term: str,
    *,
    days: int = 30,
    limit: int = 10,
    now: datetime | None = None,
) -> SearchResult:
    """Procura ``term`` no corpo das mensagens da janela; mais recentes primeiro.

    Todas as palavras do termo precisam aparecer na mesma mensagem (qualquer ordem,
    substring sem fronteira de palavra). O contexto (mensagem anterior/seguinte na
    mesma timeline) pode vir de fora da janela e não repete mensagens já mostradas.
    """
    days = _clamp(days, DAYS_MIN, DAYS_MAX, 30)
    limit = _clamp(limit, LIMIT_MIN, LIMIT_MAX, 10)
    words = [w for w in fold(term).split() if w]
    result = SearchResult(term=(term or "").strip(), days=days, limit=limit)
    if sum(len(w) for w in words) < MIN_TERM_CHARS:
        result.error = (
            f"O termo de busca precisa ter pelo menos {MIN_TERM_CHARS} caracteres."
        )
        return result

    msgs: list[Message] = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        ts = _parse_ts(e.get("ts"))
        if ts is None:
            continue
        speaker, body, kind = split_speaker(e.get("text_preview"))
        if kind == KIND_GROUP:
            continue
        msgs.append(Message(ts, speaker, body, kind == KIND_ME))
    msgs.sort(key=lambda m: m.ts)

    cutoff = (now or datetime.now(UTC)).timestamp() - days * 86400
    in_window = [i for i, m in enumerate(msgs) if m.ts.timestamp() >= cutoff]
    result.scanned = len(in_window)
    matched = []
    for i in in_window:
        folded = fold(msgs[i].body)
        if all(w in folded for w in words):
            matched.append(i)
    result.total_matches = len(matched)

    chosen = sorted(matched, reverse=True)[:limit]
    shown = set(chosen)
    for i in chosen:
        before = msgs[i - 1] if i > 0 and (i - 1) not in shown else None
        after = msgs[i + 1] if i + 1 < len(msgs) and (i + 1) not in shown else None
        if before is not None:
            shown.add(i - 1)
        if after is not None:
            shown.add(i + 1)
        result.hits.append(Hit(msgs[i], before, after))
    return result


def _snippet(body: str, term: str, size: int) -> str:
    body = " ".join(body.split())
    if len(body) <= size:
        return body
    folded = fold(body)
    pos = -1
    for w in fold(term).split():
        pos = folded.find(w)
        if pos >= 0:
            break
    if pos < 0:
        pos = 0
    center = int(pos * len(body) / max(len(folded), 1))
    start = max(0, min(center - size // 2, len(body) - size))
    out = body[start : start + size].strip()
    return ("…" if start > 0 else "") + out + ("…" if start + size < len(body) else "")


def _local_tz(tz) -> tzinfo | None:
    if isinstance(tz, tzinfo):
        return tz
    from zoneinfo import ZoneInfo

    if tz is None:
        from tools.calendar_time import evi_timezone

        tz = evi_timezone()
    try:
        return ZoneInfo(str(tz))
    except Exception:
        return UTC


def _line(msg: Message, term: str, size: int, tz: tzinfo, prefix: str = "") -> str:
    when = msg.ts.astimezone(tz).strftime("%d/%m %H:%M")
    who = "você" if msg.from_me else wrap_external(msg.speaker or "contato", "whatsapp", 80)
    text = wrap_external(_snippet(msg.body, term, size), "whatsapp", size + 40)
    return f"{prefix}{when} {who}: {text}"


def format_result(result: SearchResult, *, tz=None, max_chars: int = MAX_REPLY_CHARS) -> str:
    """Texto para o LLM: cabeçalho, acertos com contexto e rodapé "mostrando N de M"."""
    if result.error:
        return result.error
    term = result.term.replace("«", "").replace("»", "")
    if not result.hits:
        return (
            f"Nada encontrado para «{term}» nos últimos {result.days} dias "
            f"entre {result.scanned} mensagens (busco no texto guardado; "
            "mensagens longas estão cortadas)."
        )
    zone = _local_tz(tz)
    header = (
        f"{result.total_matches} resultado(s) para «{term}» "
        f"(últimos {result.days} dias, {result.scanned} mensagens lidas)"
    )
    blocks: list[str] = []
    for hit in result.hits:
        lines = []
        if hit.before:
            lines.append(_line(hit.before, term, CONTEXT_CHARS, zone, "  antes: "))
        lines.append(_line(hit.message, term, HIT_CHARS, zone, "• "))
        if hit.after:
            lines.append(_line(hit.after, term, CONTEXT_CHARS, zone, "  depois: "))
        blocks.append("\n".join(lines))

    def footer(n: int) -> str:
        if n >= result.total_matches:
            return ""
        return f"mostrando {n} de {result.total_matches} — refine o termo ou reduza days"

    kept = len(blocks)
    while True:
        text = "\n".join([header, *blocks[:kept]])
        tail = footer(kept)
        full = f"{text}\n{tail}" if tail else text
        if len(full) <= max_chars or kept <= 1:
            return full
        kept -= 1
