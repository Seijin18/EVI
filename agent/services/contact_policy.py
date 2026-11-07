"""Per-contact ingest/send policy (evi-contact-policy, SCN-POL-01/02).

No row in ``contact_policy`` means the default for the kind: a direct contact is
ingested and not send-blocked; a group (``@g.us``) is neither. ``send=True`` only
means "not blocked" — sending to third parties stays forbidden elsewhere; this is
an extra layer, not an authorization. JIDs are canonical (``@lid`` -> phone), so
both forms share one policy. The WhatsApp control chat is never restricted.

DB failure: the last known row for the JID is used even when expired (the cache
keeps expired entries only as that fallback). A JID never seen while the DB is
down fails CLOSED (False) for ingest and send, direct or group — except the
control chat, which is always allowed. Policy rows are looked up under both the
raw JID and its canonical form and the most restrictive wins (a row saved under
an ``@lid`` before its alias was learned keeps blocking).
The ``EVI_WHATSAPP_GROUP_WHITELIST`` seed runs lazily (first lookup, set_policy or
list_restricted; idempotent INSERT ... ON CONFLICT DO NOTHING, never overwrites);
a failed seed is soft-failed and retried at most once per 60 s.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict, List

from services.soft_fail import soft_fail

_TTL_S = 60.0
_MAX_CACHE = 2000
_GROUP = "@g.us"
_lock = threading.Lock()
_cache: Dict[str, tuple[float, Dict[str, Any] | None]] = {}
_gen = 0  # bumped by set_policy; a read started before a bump must not populate the cache
_seeded = False
_next_seed_try = 0.0
_BREAKER_S = 5.0  # after a DB error, no new DB attempt for this long
_db_down_until = 0.0
_prefetch_exp = 0.0  # while fresh, a JID absent from the cache means "no row"


def reset_cache() -> None:
    """Drop the cache and re-arm the env seed and breaker (tests)."""
    global _seeded, _gen, _next_seed_try, _db_down_until, _prefetch_exp
    with _lock:
        _cache.clear()
        _db_down_until = 0.0
        _prefetch_exp = 0.0
        _seeded = False
        _next_seed_try = 0.0
        _gen += 1


def _kind(jid: str) -> str:
    return "group" if (jid or "").endswith(_GROUP) else "direct"


def _canon(jid: str) -> str:
    from services.contact_identity import canonical_jid

    return canonical_jid(jid or "")


def _is_control(jid: str) -> bool:
    from services.whatsapp_control import parse_control_jids

    return jid in parse_control_jids()


def _skip_groups() -> bool:
    return os.getenv("EVI_WHATSAPP_SKIP_GROUPS", "true").lower() in ("1", "true", "yes")


def default_ingest(kind: str) -> bool:
    """Ingest verdict for a JID of this kind with no policy row."""
    return kind == "direct" or not _skip_groups()


_default_ingest = default_ingest  # internal alias


def _default_send(kind: str) -> bool:
    return kind == "direct"


def seed_from_env() -> int:
    """Insert a group row (ingest=True, send=False) per whitelisted JID if absent."""
    import db

    raw = os.getenv("EVI_WHATSAPP_GROUP_WHITELIST", "").strip()
    n = 0
    for part in raw.split(","):
        jid = part.strip()
        if jid.endswith(_GROUP) and db.upsert_contact_policy(
            jid, "group", True, False, updated_by="env-seed", only_if_missing=True
        ):
            n += 1
    return n


def _ensure_seeded() -> None:
    global _seeded, _next_seed_try
    with _lock:
        now = time.monotonic()
        if _seeded or now < _next_seed_try:
            return
        try:
            import db

            db.init_db()
            seed_from_env()
            _seeded = True
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_policy.seed", exc)
            _next_seed_try = now + _TTL_S


def _store(jid: str, row: Dict[str, Any] | None, now: float) -> None:
    """Caller holds _lock."""
    if len(_cache) >= _MAX_CACHE:
        for k in [k for k, (exp, _) in _cache.items() if exp <= now]:
            del _cache[k]
    _cache[jid] = (now + _TTL_S, row)


def _trip_breaker() -> None:
    global _db_down_until
    with _lock:
        _db_down_until = time.monotonic() + _BREAKER_S


def prefetch() -> None:
    """Load every policy row with ONE query into the cache (never raises).

    While that snapshot is fresh a JID without a row resolves to "no row" without
    touching the DB. Discarded if set_policy ran meanwhile (generation counter)."""
    global _prefetch_exp
    now = time.monotonic()
    with _lock:
        gen = _gen
        if now < _db_down_until:
            return
    _ensure_seeded()
    try:
        import db

        db.init_db()
        rows = db.list_contact_policies()
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.prefetch", exc)
        _trip_breaker()
        return
    with _lock:
        if _gen != gen:
            return
        _cache.clear()
        for r in rows[:_MAX_CACHE]:
            _cache[r["jid"]] = (now + _TTL_S, r)
        # A truncated snapshot is never "complete": absent JIDs must still hit the DB.
        _prefetch_exp = now + _TTL_S if len(rows) <= _MAX_CACHE else 0.0


def _row(jid: str) -> Dict[str, Any] | None:
    """Row for a JID: fresh cache, else DB, else the last known (expired) value.

    Raises only when the DB fails and this JID was never seen."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(jid)
        gen = _gen
        if hit and hit[0] > now:
            return hit[1]
        if not hit and now < _prefetch_exp:
            return None
        down = now < _db_down_until
    if down:
        if hit:
            return hit[1]
        raise RuntimeError("contact_policy: DB unavailable (circuit breaker open)")
    _ensure_seeded()
    try:
        import db

        db.init_db()
        row = db.get_contact_policy(jid)
    except Exception:
        _trip_breaker()
        if hit:
            return hit[1]
        raise
    with _lock:
        if _gen == gen:
            _store(jid, row, now)
    return row


def _verdict(jid: str, field: str, ctx: str) -> bool:
    """Most restrictive of the rows under raw and canonical JID; default if none."""
    try:
        j = _canon(jid)
        if _is_control(j) or _is_control(jid):
            return True
        kind = _kind(j)
        rows = [r for r in (_row(k) for k in dict.fromkeys((j, jid))) if r is not None]
    except Exception as exc:  # noqa: BLE001
        soft_fail(f"contact_policy.{ctx}", exc)
        try:
            return _is_control(jid)
        except Exception:  # noqa: BLE001
            return False
    if rows:
        return all(bool(r[field]) for r in rows)
    return _default_ingest(kind) if field == "ingest" else _default_send(kind)


def ingest_allowed(jid: str) -> bool:
    return _verdict(jid, "ingest", "ingest_allowed")


def send_allowed(jid: str) -> bool:
    return _verdict(jid, "send", "send_allowed")


def set_policy(
    jid: str,
    *,
    ingest: bool | None = None,
    send: bool | None = None,
    by: str,
    label: str | None = None,
) -> Dict[str, Any]:
    """Partial merge: only non-None fields change; the rest keeps row or effective default."""
    global _gen
    import db

    _ensure_seeded()
    j = _canon(jid)
    kind = _kind(j)
    db.init_db()
    row = db.get_contact_policy(j)
    cur_ingest = row["ingest"] if row else _default_ingest(kind)
    cur_send = row["send"] if row else _default_send(kind)
    new_ingest = cur_ingest if ingest is None else bool(ingest)
    new_send = cur_send if send is None else bool(send)
    db.upsert_contact_policy(j, kind, new_ingest, new_send, label=label, updated_by=by)
    new = {
        "jid": j,
        "kind": kind,
        "ingest": new_ingest,
        "send": new_send,
        "label": label if label is not None else (row or {}).get("label"),
        "updated_by": by,
    }
    with _lock:
        _gen += 1
        _store(j, new, time.monotonic())
    return {"jid": j, "kind": kind, "ingest": new_ingest, "send": new_send}


def list_restricted() -> List[Dict[str, Any]]:
    """Contacts with ingest or send blocked, plus groups with ingest enabled."""
    import db

    _ensure_seeded()
    db.init_db()
    out = []
    for r in db.list_contact_policies():
        if r["kind"] == "group":
            keep = bool(r["ingest"])
        else:
            keep = not r["ingest"] or not r["send"]
        if keep:
            out.append(r)
    return out


def merge_alias(lid: str, phone_jid: str) -> None:
    """A learned alias lid -> phone: fold a policy row saved under the lid into the phone's.

    The most restrictive wins (ingest/send False if either row has it False; no phone row
    counts as the direct default, i.e. allowed); the lid row is removed. Idempotent and
    never raises."""
    global _gen, _prefetch_exp
    try:
        import db

        db.init_db()
        row = db.get_contact_policy(lid)
        if row is None:
            return
        prow = db.get_contact_policy(phone_jid)
        ingest = bool(row["ingest"]) and (bool(prow["ingest"]) if prow else True)
        send = bool(row["send"]) and (bool(prow["send"]) if prow else True)
        label = (prow or {}).get("label") or row.get("label")
        db.upsert_contact_policy(phone_jid, "direct", ingest, send, label=label, updated_by="alias-merge")
        db.delete_contact_policy(lid)
        with _lock:
            _gen += 1
            _cache.pop(lid, None)
            _prefetch_exp = 0.0
            _store(
                phone_jid,
                {"jid": phone_jid, "kind": "direct", "ingest": ingest, "send": send,
                 "label": label, "updated_by": "alias-merge"},
                time.monotonic(),
            )
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.merge_alias", exc)
