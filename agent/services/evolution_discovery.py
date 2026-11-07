"""Discover WhatsApp contacts and recent messages via Evolution API."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from messaging.evolution import EvolutionClient
from services.evolution_parser import _extract_message_records, parse_evolution_message_list


def _as_list(raw: Any) -> list[Any]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("contacts", "chats", "data", "records"):
            inner = raw.get(key)
            if isinstance(inner, list):
                return inner
            if isinstance(inner, dict):
                for sub in ("records", "contacts", "chats"):
                    rows = inner.get(sub)
                    if isinstance(rows, list):
                        return rows
        if raw.get("id") or raw.get("remoteJid") or raw.get("key"):
            return [raw]
    return []


def _contact_jid(row: dict[str, Any]) -> str:
    for key in ("remoteJid", "id", "jid"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    key_obj = row.get("key")
    if isinstance(key_obj, dict):
        rj = key_obj.get("remoteJid") or key_obj.get("id")
        if isinstance(rj, str):
            return rj.strip()
    return ""


def _contact_label(row: dict[str, Any]) -> str:
    for key in ("pushName", "name", "verifiedName", "notify"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _chat_jid(row: dict[str, Any]) -> str:
    for key in ("remoteJid", "id", "jid"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return _contact_jid(row)


def _chat_label(row: dict[str, Any]) -> str:
    for key in ("name", "pushName", "chatName"):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return _contact_label(row)


def fold(text: str) -> str:
    """Casefold + strip accents, so "Lígia" and "ligia" are the same name."""
    import unicodedata

    decomposed = unicodedata.normalize("NFKD", (text or "").casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).strip()


def _query_tokens(query: str) -> list[str]:
    return [t for t in re.split(r"\s+", fold(query)) if len(t) >= 2]


def name_query_matches(label: str, query: str) -> bool:
    if not label or not query:
        return False
    label_cf = fold(label)
    q_cf = fold(query)
    if label_cf == q_cf:
        return True
    if len(label_cf) >= 3 and label_cf in q_cf:
        return True
    if len(q_cf) >= 3 and q_cf in label_cf:
        return True
    tokens = _query_tokens(query)
    if len(tokens) >= 2:
        return all(token in label_cf for token in tokens)
    if len(tokens) == 1 and len(tokens[0]) >= 3:
        return tokens[0] in label_cf
    return False


def fetch_evolution_contacts(*, limit: int | None = None) -> list[dict[str, Any]]:
    if os.getenv("EVI_EVOLUTION_DISCOVER_CONTACTS", "true").lower() not in (
        "1",
        "true",
        "yes",
    ):
        return []
    raw = EvolutionClient().find_contacts(limit=limit)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in _as_list(raw):
        if not isinstance(row, dict):
            continue
        jid = _contact_jid(row)
        if not jid or jid in seen or jid.endswith("@lid"):
            continue
        seen.add(jid)
        label = _contact_label(row) or jid.split("@", 1)[0]
        out.append(
            {
                "jid": jid,
                "label": label,
                "source": "evolution",
            }
        )
    return out


def search_evolution_contacts(query: str, *, limit: int = 10) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    scored: list[tuple[int, dict[str, Any]]] = []
    for c in fetch_evolution_contacts():
        label = c.get("label") or ""
        if label.casefold() == q.casefold():
            scored.append((100, c))
        elif name_query_matches(label, q):
            scored.append((80, c))
    scored.sort(key=lambda x: (-x[0], (x[1].get("label") or "").casefold()))
    return [c for _, c in scored[:limit]]


def fetch_evolution_chats(*, limit: int | None = None) -> list[dict[str, Any]]:
    raw = EvolutionClient().find_chats(limit=limit)
    out: list[dict[str, Any]] = []
    for row in _as_list(raw):
        if not isinstance(row, dict):
            continue
        jid = _chat_jid(row)
        if not jid:
            continue
        out.append({"jid": jid, "label": _chat_label(row) or jid})
    return out


# --- Display names for chats -------------------------------------------------
# Evolution labels many chats with a bare number or JID ("5511…@s.whatsapp.net"),
# and 'LID' chats ("…@lid") hide the phone number. Resolve a readable name:
# address-book name (whatsapp_contacts.display_name) > WhatsApp profile name >
# formatted phone number. Never the raw JID.

_NOISE_JID_SUFFIXES = ("@newsletter", "status@broadcast")


def pretty_phone(jid_or_number: str) -> str:
    """'5511955550209@s.whatsapp.net' -> '+55 11 95555-0209' ('' if not a phone)."""
    digits = re.sub(r"\D", "", (jid_or_number or "").split("@", 1)[0])
    if len(digits) < 8:
        return ""
    if digits.startswith("55") and len(digits) in (12, 13):
        ddd, rest = digits[2:4], digits[4:]
        return f"+55 {ddd} {rest[:-4]}-{rest[-4:]}"
    return f"+{digits}"


def _looks_like_id(label: str) -> bool:
    base = (label or "").split("@", 1)[0]
    return not base.strip() or re.fullmatch(r"[\d\s+\-().]+", base.strip()) is not None


def _alt_phone_jid(records: list[Any], jid: str = "") -> str:
    """Phone JID of a LID chat, from key.remoteJidAlt of a message of that chat
    (when ``jid`` is given, the record's key.remoteJid must match it)."""
    for rec in records:
        key = rec.get("key") if isinstance(rec, dict) else None
        if jid and isinstance(key, dict) and key.get("remoteJid") not in (None, "", jid):
            continue
        alt = (key or {}).get("remoteJidAlt") if isinstance(key, dict) else ""
        if isinstance(alt, str) and alt.endswith("@s.whatsapp.net"):
            return alt
    return ""


def _registry_map() -> dict[str, dict[str, Any]]:
    try:
        from services.contact_registry import db_contacts_map

        return db_contacts_map()
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("evolution_discovery.registry_map", exc)
        return {}


def resolve_chat_label(
    jid: str,
    raw_label: str,
    registry: dict[str, dict[str, Any]],
    alt_jid: str = "",
) -> tuple[str, str]:
    """(display label, formatted phone) for a chat; the label is never a raw JID."""
    is_group = "@g.us" in jid
    phone_jid = "" if is_group else (jid if jid.endswith("@s.whatsapp.net") else alt_jid)
    if not phone_jid and jid.endswith("@lid"):
        from services.contact_identity import canonical_jid

        paired = canonical_jid(jid)
        phone_jid = paired if paired.endswith("@s.whatsapp.net") else ""
    # A name set on either row counts (the user may have named the @lid once paired):
    # display_name (lid first, then phone), then the phone's pushName, then the lid's.
    rows = [r for r in (registry.get(jid), registry.get(phone_jid)) if r]
    name = ""
    for r in rows:
        name = (r.get("display_name") or "").strip()
        if name:
            break
    if not name:
        labels = [(r.get("whatsapp_label") or "").strip() for r in reversed(rows)]
        name = next((lb for lb in labels if lb and not _looks_like_id(lb)), "") or next(
            (lb for lb in labels if lb), ""
        )
    if _looks_like_id(name):
        name = ""
    if not name and not _looks_like_id(raw_label):
        name = raw_label.strip()
    phone = pretty_phone(phone_jid)
    if not name:
        name = phone or ("Grupo sem nome" if is_group else "Contato sem nome")
    return name, ("" if name == phone else phone)


def _parse_msg_ts(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        if ts.isdigit():
            return datetime.fromtimestamp(int(ts), tz=timezone.utc)
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, OSError):
        return None


def _group_whitelist() -> set[str]:
    """Groups the contact policy lets in (ingest=True rows); empty if the policy is unreadable."""
    from services import contact_policy
    from services.soft_fail import soft_fail

    try:
        return {r["jid"] for r in contact_policy.list_restricted() if r["kind"] == "group"}
    except Exception as exc:  # noqa: BLE001
        soft_fail("evolution_discovery.group_policy", exc)
        return set()


def groups_enabled() -> bool:
    """True when some group chat can be listed (policy row with ingest, or groups not skipped)."""
    from services import contact_policy

    return contact_policy.default_ingest("group") or bool(_group_whitelist())


def _recent_rows_for_chat(
    client: Any,
    chat: dict[str, Any],
    registry: dict[str, dict[str, Any]],
    cutoff: datetime,
    per_chat: int,
) -> list[dict[str, Any]]:
    jid = chat["jid"]
    is_group = "@g.us" in jid
    raw = client.find_messages(jid, limit=per_chat)
    if raw is None:
        return []
    rows: list[dict[str, Any]] = []
    alt = _alt_phone_jid(_extract_message_records(raw), jid) if jid.endswith("@lid") else ""
    chat_label, chat_phone = resolve_chat_label(jid, chat.get("label") or "", registry, alt)
    for msg in parse_evolution_message_list(raw, remote_jid=jid):
        ts_dt = _parse_msg_ts(msg.ts)
        if ts_dt and ts_dt < cutoff:
            continue
        who = chat_label
        if is_group:
            part = (msg.participant or "").strip()
            prow = registry.get(part) if part.endswith("@s.whatsapp.net") else None
            who = (
                (prow or {}).get("display_name")
                or msg.label
                or pretty_phone(part)
                or "Alguém"
            )
        if msg.from_me:
            preview = f"[eu] {msg.text[:300]}"
        elif msg.is_group and who:
            preview = f"[{who}] {msg.text[:300]}"
        else:
            preview = msg.text[:300]
        rows.append(
            {
                "ts": msg.ts,
                "ts_dt": ts_dt,
                "chat_jid": jid,
                "chat_label": chat_label,
                "chat_phone": chat_phone,
                "participant": msg.participant,
                "sender_label": who,
                "from_me": msg.from_me,
                "text": msg.text,
                "preview": preview,
                "message_id": msg.id,
            }
        )
    return rows


def fetch_recent_whatsapp_messages(
    *,
    days: int = 1,
    limit: int = 40,
    groups_only: bool = False,
    budget_sec: float | None = None,
    status: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Recent messages across direct chats (+ whitelisted groups) from Evolution cache.

    Per-chat requests run concurrently (``EVI_WHATSAPP_FETCH_WORKERS``) within a total
    budget (``EVI_WHATSAPP_FETCH_BUDGET_SEC``); requests still pending when it runs out
    are dropped and ``status["incomplete"]`` is set. ``groups_only`` skips direct chats.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor, wait

    days = max(1, min(int(days), 30))
    limit = max(1, min(int(limit), 100))
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    client = EvolutionClient()
    per_chat = int(os.getenv("EVI_WHATSAPP_RECENT_MSG_PER_CHAT", "15"))
    from services import contact_policy

    contact_policy.prefetch()
    include_channels = os.getenv("EVI_WHATSAPP_INCLUDE_CHANNELS", "false").lower() in (
        "1",
        "true",
        "yes",
    )
    if budget_sec is None:
        budget_sec = float(os.getenv("EVI_WHATSAPP_FETCH_BUDGET_SEC", "8"))
    workers = max(1, int(os.getenv("EVI_WHATSAPP_FETCH_WORKERS", "6")))
    deadline = time.monotonic() + budget_sec
    registry = _registry_map()

    pool = ThreadPoolExecutor(max_workers=workers + 1)
    incomplete = False
    rows: list[dict[str, Any]] = []
    try:
        chats_f = pool.submit(fetch_evolution_chats)
        done, _ = wait([chats_f], timeout=max(0.0, deadline - time.monotonic()))
        if not done:
            incomplete = True
            chats: list[dict[str, Any]] = []
        else:
            chats = chats_f.result()
        futs = []
        for chat in chats:
            jid = chat["jid"]
            is_group = "@g.us" in jid
            if not contact_policy.ingest_allowed(jid):
                continue
            if groups_only and not is_group:
                continue
            if not include_channels and jid.endswith(_NOISE_JID_SUFFIXES):
                continue  # news channels / status updates are not conversations
            futs.append(pool.submit(_recent_rows_for_chat, client, chat, registry, cutoff, per_chat))
        done, pending = wait(futs, timeout=max(0.0, deadline - time.monotonic()))
        if pending:
            incomplete = True
        for f in futs:
            if f in done:
                try:
                    rows.extend(f.result())
                except Exception as exc:
                    from services.soft_fail import soft_fail

                    soft_fail("evolution_discovery.recent_chat", exc)
                    incomplete = True
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if status is not None and incomplete:
        status["incomplete"] = True

    rows.sort(
        key=lambda r: r.get("ts_dt") or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    return rows[:limit]
