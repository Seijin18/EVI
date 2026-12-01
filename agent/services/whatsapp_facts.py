"""GET /whatsapp/pending — reply debts as facts built by code (evi-whatsapp-isolation).

For local tools whose model must never read third-party text (the day orchestrator):
no preview, no pushName, no LLM. ``contato`` is only a name the USER saved
(``display_name``); anything else becomes ``None`` and is counted in ``sem_nome``.
``ref`` is an opaque HMAC of the canonical JID, resolvable only against the current
reply debts (``resolve_ref``).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

PENDING_LIMIT = 50
_PROCESS_KEY = secrets.token_bytes(32)


def _ref_key() -> bytes:
    from auth import api_key_expected

    api_key = (api_key_expected() or "").encode("utf-8")
    if not api_key:
        return _PROCESS_KEY
    return hmac.new(api_key, b"evi-whatsapp-ref-v1", hashlib.sha256).digest()


def make_ref(jid: str) -> str:
    digest = hmac.new(_ref_key(), (jid or "").encode("utf-8"), hashlib.sha256).hexdigest()
    return "c" + digest[:10]


def saved_name(jid: str) -> str | None:
    """The user's own name for the contact (sanitized), or None. Never the pushName."""
    from services.contact_knowledge import sanitize_contact_name

    try:
        import db

        row = db.get_whatsapp_contact(jid) or {}
    except Exception as exc:  # noqa: BLE001
        from services.soft_fail import soft_fail

        soft_fail("whatsapp_facts.saved_name", exc)
        return None
    display = (row.get("display_name") or "").strip()
    return sanitize_contact_name(display) if display else None


def _debts() -> list[dict]:
    from services.reply_debts import list_debts

    return list_debts(limit=PENDING_LIMIT)


def pending_facts() -> dict[str, Any]:
    items = []
    for d in _debts():
        items.append(
            {
                "ref": make_ref(d["jid"]),
                "contato": saved_name(d["jid"]),
                "ha_horas": max(0, int(d.get("age_h") or 0)),
            }
        )
    return {
        "items": items,
        "total": len(items),
        "sem_nome": sum(1 for i in items if i["contato"] is None),
    }


def resolve_ref(ref: str) -> str | None:
    """Canonical JID of a current reply debt with this ``ref``, else None."""
    ref = (ref or "").strip().lower()
    if not ref:
        return None
    for d in _debts():
        if hmac.compare_digest(make_ref(d["jid"]), ref):
            return d["jid"]
    return None
