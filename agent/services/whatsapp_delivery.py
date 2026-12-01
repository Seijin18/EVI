"""POST /whatsapp/deliver — the EVI reads, the USER receives (evi-whatsapp-isolation).

A local tool whose model must not read third-party text asks for a WhatsApp
conversation (or the period summary). The content goes only to the user's Telegram
chat; the caller gets a receipt with counts. Every refusal (unknown, ambiguous,
group, blocked, policy down) happens before anything is read.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

MODES = ("mensagens", "resumo")
DAYS_MIN, DAYS_MAX = 1, 14
MAX_MESSAGES = 300
TEXT_LIMIT = 3500
RATE_SOURCE = "whatsapp-entrega"


@dataclass(frozen=True)
class Delivery:
    status: int
    delivered: bool = False
    mensagens: int | None = None
    como: str | None = None
    reason: str = ""

    def body(self) -> dict:
        out: dict = {"delivered": self.delivered}
        if self.delivered:
            out["mensagens"] = self.mensagens
            out["como"] = self.como
        if self.reason:
            out["reason"] = self.reason
        return out


def _refuse(status: int, reason: str) -> Delivery:
    return Delivery(status=status, reason=reason)


def _resolve(ref: str | None, contato: str | None) -> tuple[tuple[str, ...], Delivery | None]:
    """((raw jid, canonical jid), None) or ((), refusal)."""
    from services.contact_identity import canonical_jid

    if ref:
        from services.whatsapp_facts import resolve_ref

        jid = resolve_ref(ref)
        if not jid:
            return (), _refuse(404, "ref_desconhecida")
        return (jid, jid), None
    from services.contact_filesystem import narrow_matches, search_contacts

    q = (contato or "").strip()
    matches = narrow_matches(search_contacts(q, limit=5, local_only=True), q)
    if not matches:
        return (), _refuse(404, "contato_desconhecido")
    if len(matches) > 1:
        return (), Delivery(status=409, reason=f"ambiguo:{len(matches)}")
    raw = matches[0]["jid"]
    from services.phone_identity import jid_kind

    jid = canonical_jid(raw)
    if jid_kind(raw) not in ("person", "lid") or jid_kind(jid) not in ("person", "lid"):
        return (), _refuse(422, "grupo")
    return (raw, jid), None


def _policy_refusal(*jids: str) -> Delivery | None:
    from tools.contact_tool import _reading_state

    state = _reading_state(*jids)
    if state == "blocked":
        return _refuse(403, "leitura_bloqueada")
    if state == "unavailable":
        return _refuse(503, "politica_indisponivel")
    return None


def _label(jid: str) -> str:
    from services.contact_knowledge import sanitize_contact_name
    from services.contact_registry import effective_label

    try:
        import db

        return sanitize_contact_name(effective_label(db.get_whatsapp_contact(jid), fallback="contato"))
    except Exception:  # noqa: BLE001
        return "contato"


def format_conversation(entries: list[dict], label: str, days: int) -> tuple[str, int]:
    """(text, message count): oldest first, ``dd/mm HH:MM quem: texto``."""
    from services.conversation_search import KIND_GROUP, KIND_ME, _local_tz, _parse_ts, split_speaker

    zone = _local_tz(None)
    rows: list[tuple[datetime, str]] = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        ts = _parse_ts(e.get("ts"))
        if ts is None:
            continue
        speaker, body, kind = split_speaker(e.get("text_preview"))
        if kind == KIND_GROUP or not body:
            continue
        who = "você" if kind == KIND_ME else (speaker or label)
        rows.append((ts, f"{ts.astimezone(zone).strftime('%d/%m %H:%M')} {who}: {body}"))
    rows.sort(key=lambda r: r[0])
    rows = rows[-MAX_MESSAGES:]
    period = "último dia" if days <= 1 else f"últimos {days} dias"
    header = f"📨 WhatsApp — {label} ({period})"
    if not rows:
        return f"{header}\nNenhuma mensagem guardada no período.", 0
    return "\n".join([header, *(line for _, line in rows)]), len(rows)


def _send(text: str, filename: str) -> tuple[bool, str, str]:
    """(ok, como, reason). Plain text up to TEXT_LIMIT, else a .txt document."""
    import os

    from services.telegram_notify import send_telegram_message, send_document
    from services.untrusted import strip_markers

    if len(text) <= TEXT_LIMIT:
        result = send_telegram_message(text)
        return bool(result), "texto", "" if result else result.reason
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    first = text.split("\n", 1)[0]
    result = send_document(chat, filename, strip_markers(text).encode("utf-8"), caption=first)
    return bool(result), "arquivo", "" if result else result.reason


def _status_for(reason: str) -> int:
    from services import send_result

    return 503 if reason == send_result.NOT_CONFIGURED else 502


def deliver(*, modo: str, dias: int = 1, ref: str | None = None, contato: str | None = None,
            now: float | None = None) -> Delivery:
    """Already-validated input (the route answers 422 for shape errors)."""
    from services.external_notify import take_slot

    if modo == "mensagens":
        jids, refusal = _resolve(ref, contato)
        if refusal:
            return refusal
        jid = jids[1]
        refusal = _policy_refusal(*jids)
        if refusal:
            return refusal
    if not take_slot(RATE_SOURCE, time.monotonic() if now is None else now):
        return _refuse(429, "rate_limited")
    if modo == "resumo":
        from services.untrusted import strip_markers
        from services.whatsapp_activity import summarize_whatsapp

        period = "último dia" if dias <= 1 else f"últimos {dias} dias"
        text = f"📨 WhatsApp — resumo ({period})\n" + strip_markers(summarize_whatsapp(days=dias))
        ok, como, reason = _send(text, "whatsapp-resumo.txt")
        count = None
    else:
        from services.contact_filesystem import read_timeline_since
        from services.whatsapp_facts import make_ref

        entries = read_timeline_since(jid, days=dias, limit=MAX_MESSAGES * 2)
        text, count = format_conversation(entries, _label(jid), dias)
        ok, como, reason = _send(text, f"whatsapp-{make_ref(jid)}.txt")
    if not ok:
        return Delivery(status=_status_for(reason), reason=reason)
    return Delivery(status=200, delivered=True, mensagens=count, como=como)
