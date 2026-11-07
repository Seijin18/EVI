"""Evolution API client — thin shim over messaging.evolution (backward compat)."""

from __future__ import annotations

import hashlib
import logging

from messaging.evolution import EvolutionClient as _EvolutionClient, reply_prefix
from services.send_result import SendResult

logger = logging.getLogger(__name__)

_client = _EvolutionClient()

POLICY_SEND_BLOCKED = "policy_send_blocked"  # SendResult.reason: contact_policy.send is off


def is_evi_bot_message(text: str) -> bool:
    return _client.is_bot_message(text)


def format_evi_whatsapp(text: str) -> str:
    return _client.format_reply(text)


def send_whatsapp_text(jid: str, text: str, *, add_prefix: bool = True) -> SendResult:
    # Control chat is always allowed (contact_policy handles it); any policy
    # failure closes the gate. Nothing reaches Evolution when blocked.
    try:
        from services.contact_policy import send_allowed

        allowed = bool(send_allowed(jid))
    except Exception:  # noqa: BLE001 - fail closed
        allowed = False
    if not allowed:
        tag = hashlib.sha256((jid or "").encode()).hexdigest()[:8]
        logger.warning("whatsapp send blocked reason=%s jid=%s", POLICY_SEND_BLOCKED, tag)
        return SendResult.fail(POLICY_SEND_BLOCKED, detail="contact policy: send off")
    return _client.send_text(jid, text, add_prefix=add_prefix)


def get_whatsapp_media(message_key: dict):
    return _client.get_media_base64(message_key)


__all__ = ["is_evi_bot_message", "format_evi_whatsapp", "send_whatsapp_text", "reply_prefix", "get_whatsapp_media"]
