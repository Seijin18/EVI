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
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List

from services.phone_identity import jid_kind, normalize_phone, variants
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
    return "group" if jid_kind(jid) == "group" else "direct"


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


def read_state(jid: str) -> str:
    """``allowed`` | ``blocked`` | ``unavailable`` for reading this contact.

    Same rows and defaults as ``ingest_allowed`` (fail closed), but a DB failure with no
    known row is ``unavailable`` instead of being indistinguishable from a user's block."""
    try:
        j = _canon(jid)
        if _is_control(j) or _is_control(jid):
            return "allowed"
        kind = _kind(j)
        rows = [r for r in (_row(k) for k in dict.fromkeys((j, jid))) if r is not None]
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.read_state", exc)
        try:
            return "allowed" if _is_control(jid) else "unavailable"
        except Exception:  # noqa: BLE001
            return "unavailable"
    if rows:
        return "allowed" if all(bool(r["ingest"]) for r in rows) else "blocked"
    return "allowed" if _default_ingest(kind) else "blocked"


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
    """Contacts with ingest or send blocked, plus groups with ingest enabled (in legacy mode
    also the groups explicitly blocked)."""
    import db

    _ensure_seeded()
    db.init_db()
    out = []
    for r in db.list_contact_policies():
        if r["kind"] == "group":
            # Legacy mode (SKIP_GROUPS=false): every group is on, so what matters is the blocked ones.
            keep = bool(r["ingest"]) or not _skip_groups()
        else:
            keep = not r["ingest"] or not r["send"]
        if keep:
            out.append(r)
    return out


def invalidate() -> None:
    """Drop every cached policy row (after a contact merge rewrote rows behind the cache)."""
    global _gen, _prefetch_exp
    with _lock:
        _gen += 1
        _cache.clear()
        _prefetch_exp = 0.0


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


# --- Commands: target resolution and ✅/✖ confirmation (SCN-POL-04) -----------------
# Deterministic, no LLM. A policy only changes after a ✅ tap from the user's chat on
# a pending change created here; ids are single-use and expire.

PURGE_ACTION = "purge"  # not in ACTIONS: only ever created by purge_confirmation()
MERGE_ACTION = "merge_contacts"  # not in ACTIONS: only ever created by start_merge_confirmation()

ACTIONS: Dict[str, Dict[str, Any]] = {
    # action -> field changed, new value, confirmation question, past-tense result
    "ingest_off": {"field": "ingest", "value": False, "ask": "Parar de ler", "done": "parei de ler"},
    "ingest_on": {"field": "ingest", "value": True, "ask": "Voltar a ler", "done": "voltei a ler"},
    "send_off": {"field": "send", "value": False, "ask": "Bloquear envio para", "done": "bloqueei o envio para"},
    "send_on": {"field": "send", "value": True, "ask": "Liberar envio para", "done": "liberei o envio para"},
    "group_on": {"field": "ingest", "value": True, "ask": "Liberar a leitura do grupo", "done": "liberei a leitura do grupo"},
    "group_off": {"field": "ingest", "value": False, "ask": "Bloquear a leitura do grupo", "done": "bloqueei a leitura do grupo"},
    "group_send_on": {"field": "send", "value": True, "ask": "Permitir envio para o grupo", "done": "permiti o envio para o grupo"},
}
_GROUP_ACTIONS = frozenset({"group_on", "group_off", "group_send_on"})
CALLBACK_PREFIX = "p1:"
_PENDING_TTL_S = 600.0
_MAX_PENDING = 200
_NUMBER_RE = re.compile(r"^\+?[\d\s().\-]+$")


@dataclass
class Resolution:
    status: str  # "none" | "one" | "many"
    candidates: List[Dict[str, Any]] = field(default_factory=list)  # {jid, label, kind}
    query: str = ""


@dataclass
class PolicyReply:
    """``text`` embeds third-party names: send/edit it as PLAIN text (never parse_mode)."""

    text: str
    keyboard: Dict[str, Any] | None = None


@dataclass
class PendingPolicyChange:
    id: str
    action: str
    jid: str
    label: str
    kind: str
    chat_id: str
    expires: float
    drop_jid: str = ""  # merge_contacts only: ``jid`` is the contact kept, this one is folded into it
    drop_label: str = ""


@dataclass
class ApplyResult:
    status: str  # "applied" | "partial" | "refused" | "cancelled" | "expired" | "unknown" | "error"
    text: str
    pending: PendingPolicyChange | None = None
    purge: "PurgeResult | None" = None  # set when an accepted ``purge`` ran (status applied|partial)


_pending: Dict[str, PendingPolicyChange] = {}
_choices: Dict[str, tuple[float, str, List[Dict[str, Any]]]] = {}  # chat -> (exp, action, candidates)


def reset_pending() -> None:
    """Drop confirmation and choice state (tests)."""
    with _lock:
        _pending.clear()
        _choices.clear()


def _pretty(jid: str) -> str:
    from services.evolution_discovery import pretty_phone

    return pretty_phone(jid)


_UNSAFE_CHARS = re.compile(
    "[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)


def _safe_name(name: str) -> str:
    """Contact/group names are third-party text: strip control and bidi characters,
    collapse whitespace, clip to ~60 chars and wrap in «» so they cannot pass as part of
    the EVI's own sentence."""
    clean = re.sub(r"\s+", " ", _UNSAFE_CHARS.sub(" ", name or "")).strip()
    clean = clean.replace("«", "‹").replace("»", "›")  # a name can never close the quotes itself
    if len(clean) > 60:
        clean = clean[:59].rstrip() + "…"
    return f"«{clean}»"


def _display(c: Dict[str, Any]) -> str:
    """Name + number. Only a real phone JID shows "+digits" (an ``@lid`` is not a phone);
    a group shows its name and the last digits, never the bare JID."""
    jid, label = c["jid"], (c.get("label") or "").strip()
    digits = re.sub(r"\D", "", jid.split("@", 1)[0])
    tail = f"…{digits[-4:]}" if digits else ""
    if c.get("kind") == "group":
        name = _safe_name(label) if label and label != jid else "grupo sem nome"
        return f"{name} (grupo {tail})"
    if jid.endswith("@s.whatsapp.net"):
        ident = _pretty(jid) or f"id {tail}"
    else:
        ident = f"id {tail}" if tail else "id desconhecido"
    named = label and label != jid and not re.fullmatch(r"[\d\s+\-().]+", label)
    return f"{_safe_name(label)} ({ident})" if named else ident


def _cand(jid: str, label: str) -> Dict[str, Any]:
    j = _canon(jid)
    return {"jid": j, "label": label or j, "kind": _kind(j)}


def _dedupe(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for c in cands:
        out.setdefault(c["jid"], c)
    return list(out.values())


def _groups_by_name(q: str) -> List[Dict[str, Any]]:
    """Evolution fallback for groups not (yet) in the contacts table; the SQL search is
    tried first; it is merged with them for a group hint and used alone as the
    fallback when a person-targeted query finds no person and no group."""
    try:
        from services.evolution_discovery import fetch_evolution_chats, name_query_matches

        return [
            _cand(c["jid"], c.get("label") or "")
            for c in fetch_evolution_chats()
            if (c.get("jid") or "").endswith(_GROUP) and name_query_matches(c.get("label") or "", q)
        ]
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.groups_by_name", exc)
        return []


def _covers(label: str, q: str) -> bool:
    """Whole query must match the name (every token of the query inside the label); a multi-word
    sentence never matches a short contact name contained in it."""
    from services.evolution_discovery import fold

    lab = fold(label)
    return all(t in lab for t in fold(q).split())


def resolve_target(raw: str, kind_hint: str | None = None) -> Resolution:
    """Resolve a typed target (name, number or group name) to 0/1/N candidates, in code.

    ``kind_hint='group'`` looks only at groups (read-only metadata); otherwise people win
    and groups are considered only when no person matches."""
    q = (raw or "").strip()
    if not q:
        return Resolution("none", [], q)
    cands: List[Dict[str, Any]] = []
    if kind_hint != "group" and _NUMBER_RE.match(q):
        info = normalize_phone(q)
        jids = variants(info.e164) if info.valid else []
        if not jids:
            return Resolution("none", [], q)
        try:
            from services.contact_filesystem import search_contacts

            known = {
                c["jid"]: c
                for j in jids
                for c in search_contacts(j.split("@", 1)[0], limit=10)
            }
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_policy.resolve_number", exc)
            known = {}
        hits = [_cand(j, (known[j].get("label") or "")) for j in jids if j in known]
        cands = _dedupe(hits) or [_cand(jids[0], "")]
    else:
        try:
            from services.contact_filesystem import search_contacts

            # Same single SQL search as everywhere (person before group); a group hint
            # restricts it to groups so people with the same name cannot crowd them out.
            if kind_hint == "group":
                found = search_contacts(q, limit=50, kinds=["group"])
            else:
                found = search_contacts(q, limit=10)
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_policy.resolve_name", exc)
            found = []
        found_c = _dedupe([_cand(c["jid"], c.get("label") or "") for c in found if c.get("jid")])
        if len(q.split()) > 1:
            found_c = [c for c in found_c if _covers(c["label"], q)]
        groups = [c for c in found_c if c["kind"] == "group"]
        people = [c for c in found_c if c["kind"] != "group"]
        if kind_hint == "group":
            cands = _dedupe(groups + _groups_by_name(q))  # DB groups + Evolution ones
        else:
            cands = people or _dedupe(groups or _groups_by_name(q))
        if len(q.split()) > 1:
            cands = [c for c in cands if _covers(c["label"], q)]
    if not cands:
        return Resolution("none", [], q)
    return Resolution("one" if len(cands) == 1 else "many", cands, q)


def _prune(now: float) -> None:
    """Caller holds _lock."""
    for k in [k for k, p in _pending.items() if p.expires <= now]:
        del _pending[k]
    for k in [k for k, v in _choices.items() if v[0] <= now]:
        del _choices[k]


def start_confirmation(action: str, target: Dict[str, Any], chat_id: Any) -> PolicyReply:
    """Store a pending change and return the confirmation text + ✅/✖ keyboard."""
    if action not in ACTIONS:
        raise ValueError(f"unknown policy action: {action}")
    if chat_id is None or not str(chat_id).strip():
        raise ValueError("start_confirmation requires a chat_id")
    cand = _cand(target["jid"], target.get("label") or "")
    now = time.monotonic()
    pid = secrets.token_urlsafe(6)
    with _lock:
        _prune(now)
        if len(_pending) >= _MAX_PENDING:
            _pending.pop(next(iter(_pending)))
        _pending[pid] = PendingPolicyChange(
            pid, action, cand["jid"], cand["label"], cand["kind"], str(chat_id), now + _PENDING_TTL_S
        )
    text = f"{ACTIONS[action]['ask']} {_display(cand)}? Nada muda sem o ✅."
    keyboard = {"inline_keyboard": [[
        {"text": "✅", "callback_data": f"{CALLBACK_PREFIX}y:{pid}"},
        {"text": "✖", "callback_data": f"{CALLBACK_PREFIX}n:{pid}"},
    ]]}
    return PolicyReply(text, keyboard)


def begin_policy_change(action: str, raw_target: str, chat_id: Any) -> PolicyReply:
    """Entry point for the text commands: resolve the target and answer.

    0 results -> "não achei"; 1 -> confirmation (name + number, ✅/✖); N -> numbered list
    (the next message "1".."N" is read by ``answer_choice``). Nothing is changed here."""
    if action not in ACTIONS:
        raise ValueError(f"unknown policy action: {action}")
    res = resolve_target(raw_target, "group" if action in _GROUP_ACTIONS else None)
    if res.status == "none":
        return PolicyReply(f"Não achei {_safe_name(res.query)}. Confira o nome ou informe o número com DDD.")
    if res.status == "one":
        return start_confirmation(action, res.candidates[0], chat_id)
    total = len(res.candidates)
    cands = res.candidates[:9]
    with _lock:
        _prune(time.monotonic())
        _choices[str(chat_id)] = (time.monotonic() + _PENDING_TTL_S, action, cands)
    lines = [f"{i}. {_display(c)}" for i, c in enumerate(cands, 1)]
    head = f"Achei mais de um para {_safe_name(res.query)}."
    if total > len(cands):
        head += f" Mostrando {len(cands)} de {total}; refine o nome se não estiver aqui."
    return PolicyReply(f"{head} Responda com o número:\n" + "\n".join(lines))


def answer_choice(chat_id: Any, text: str) -> PolicyReply | None:
    """If a numbered list is pending for this chat and ``text`` is a number in range, go to
    the confirmation; anything else (out-of-range number included) drops the list (None)."""
    key = str(chat_id)
    m = re.fullmatch(r"\s*(\d{1,2})\s*[.!]?\s*", text or "")
    with _lock:  # lookup, range check and pop are one unit (a new list may replace ours)
        entry = _choices.get(key)
        if entry is None or entry[0] <= time.monotonic():
            _choices.pop(key, None)
            return None
        _, action, cands = entry
        if not m:
            del _choices[key]
            return None
        n = int(m.group(1))
        del _choices[key]
        if not 1 <= n <= len(cands):
            return None  # out of range: list dropped, the message follows the normal flow
    if action == MERGE_ACTION:
        return start_merge_confirmation(cands[n - 1], chat_id)
    return start_confirmation(action, cands[n - 1], chat_id)


def apply_confirmation(pid: str, accept: bool, chat_id: Any) -> ApplyResult:
    """Consume a pending change exactly once. Only an accepted, unexpired id from the same
    chat applies ``set_policy(by='telegram')``; ✖ discards; replay/unknown/expired never apply."""
    if chat_id is None or not str(chat_id).strip():  # fail closed, nothing consumed
        return ApplyResult("unknown", "Esse pedido não existe mais.")
    now = time.monotonic()
    with _lock:
        p = _pending.get(pid)
        if p is None:
            return ApplyResult("unknown", "Esse pedido não existe mais.")
        if str(chat_id) != p.chat_id:
            return ApplyResult("unknown", "Esse pedido não existe mais.")
        del _pending[pid]  # atomic consume: a second tap finds nothing
        if p.expires <= now:
            return ApplyResult("expired", "Expirou — peça de novo.", p)
    if not accept:
        return ApplyResult("cancelled", "Cancelado, nada mudou.", p)
    if p.action == MERGE_ACTION:
        return _apply_merge(p)
    if p.action == PURGE_ACTION:
        who = _display(_cand(p.jid, p.label))
        try:
            still_blocked = not any(ingest_allowed(j) for j in dict.fromkeys((p.jid, _canon(p.jid))))
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_policy.purge_recheck", exc)
            still_blocked = False
        if not still_blocked:
            return ApplyResult("refused", f"{who} voltou a ser lido; nada foi apagado.", p)
        try:
            pr = purge(p.jid)
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_policy.purge", exc)
            return ApplyResult("error", "Não consegui apagar agora; nada foi apagado.", p)
        n = sum(pr.counts.values())
        if pr.dir_failures or pr.memory_off:
            why = "a memória de contatos está desligada" if pr.memory_off else (
                f"falhou em {pr.dir_failures} diretório(s)")
            text = (f"Apaguei os registros do banco ({n}) de {who}; NÃO consegui apagar a "
                    f"timeline/perfil: {why}.")
            if pr.dirs_removed:
                text += f" Diretórios removidos: {pr.dirs_removed}."
            status = "partial"
        else:
            text = f"Apaguei {n + pr.dirs_removed} itens de {who} (timeline, perfil, pendências)."
            status = "applied"
        if pr.graph_note:
            text += " O grafo (Neo4j) não foi limpo: limpeza manual pendente."
        return ApplyResult(status, text, p, pr)
    spec = ACTIONS[p.action]
    try:
        set_policy(p.jid, by="telegram", label=p.label or None, **{spec["field"]: spec["value"]})
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.apply_confirmation", exc)
        return ApplyResult("error", "Não consegui salvar agora; nada mudou.", p)
    return ApplyResult("applied", f"Feito: {spec['done']} {_display(_cand(p.jid, p.label))}.", p)


# --- Duplicate contacts: list, numbered choice and ✅ merge (SCN-CID-07) -------------
# ``/contatos duplicados`` lists the ``dup_of`` pairs; a number picks one; the merge only runs
# after a ✅ on a pending ``merge_contacts`` created here (never from text or by the LLM).

_DUP_MAX_CHARS = 3500
_DUP_MAX_CHOICES = 9


def _who(jid: str, label: str) -> str:
    """Name (sanitized) + masked number: only the last four digits are shown."""
    digits = re.sub(r"\D", "", (jid or "").split("@", 1)[0])
    tail = f"…{digits[-4:]}" if digits else "…"
    ident = f"+{tail}" if (jid or "").endswith("@s.whatsapp.net") else f"id {tail}"
    named = (label or "").strip() and label != jid and not re.fullmatch(r"[\d\s+\-().]+", label.strip())
    return f"{_safe_name(label)} ({ident})" if named else ident


def _who_full(jid: str, label: str) -> str:
    """``_who`` plus the last 6 digits and the digit count (with/without the Brazilian 9th digit),
    so two rows sharing one E.164 number can be told apart in the confirmation."""
    digits = re.sub(r"\D", "", (jid or "").split("@", 1)[0])
    if not (jid or "").endswith("@s.whatsapp.net") or not digits:
        return _who(jid, label)
    kind = {12: "sem 9º dígito", 13: "com 9º dígito"}.get(len(digits), f"{len(digits)} dígitos")
    base = _who(jid, label)
    return f"{base[:-1]}, …{digits[-6:]}, {kind})" if base.endswith(")") else f"{base} (…{digits[-6:]}, {kind})"


def duplicates_list(chat_id: Any) -> PolicyReply:
    """Numbered list of duplicate pairs (canonical «A» + duplicate «B»); the next message with a
    number starts the merge confirmation. Nothing is changed here. No LLM."""
    import db

    try:
        db.init_db()
        pairs = db.list_dup_pairs(limit=200)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.duplicates_list", exc)
        return PolicyReply("Não consegui consultar os contatos agora.")
    if not pairs:
        return PolicyReply("Nenhum contato duplicado.")
    cands = []
    for pr in pairs[:_DUP_MAX_CHOICES]:
        k, d = pr["keep"], pr["drop"]
        cands.append({"jid": k["jid"], "label": k["label"], "kind": _kind(k["jid"]),
                      "drop_jid": d["jid"], "drop_label": d["label"]})
    lines = [f"{i}. {_who(c['jid'], c['label'])} e {_who(c['drop_jid'], c['drop_label'])}"
             for i, c in enumerate(cands, 1)]
    head = "Contatos duplicados:"
    out, size, shown = [head], len(head), 0
    for line in lines:
        if size + len(line) + 1 > _DUP_MAX_CHARS - 80:
            break
        out.append(line)
        size += len(line) + 1
        shown += 1
    cands = cands[:shown]
    if shown < len(pairs):
        out.append(f"… e mais {len(pairs) - shown}")
    out.append("Responda com o número para juntar os dois.")
    with _lock:
        _prune(time.monotonic())
        _choices[str(chat_id)] = (time.monotonic() + _PENDING_TTL_S, MERGE_ACTION, cands)
    return PolicyReply("\n".join(out))


def start_merge_confirmation(pair: Dict[str, Any], chat_id: Any) -> PolicyReply:
    """Store a pending ``merge_contacts`` (keep = «A», drop = «B») and return the ✅/✖ question."""
    if chat_id is None or not str(chat_id).strip():
        raise ValueError("start_merge_confirmation requires a chat_id")
    keep, drop = pair["jid"], pair["drop_jid"]
    now = time.monotonic()
    pid = secrets.token_urlsafe(6)
    with _lock:
        _prune(now)
        if len(_pending) >= _MAX_PENDING:
            _pending.pop(next(iter(_pending)))
        _pending[pid] = PendingPolicyChange(
            pid, MERGE_ACTION, keep, pair.get("label") or keep, _kind(keep), str(chat_id),
            now + _PENDING_TTL_S, drop, pair.get("drop_label") or drop,
        )
    a, b = _who_full(keep, pair.get("label") or ""), _who_full(drop, pair.get("drop_label") or "")
    text = (f"Juntar {a} com {b}? A conversa de {b} passa a ser a de {a}: histórico, pendências e "
            "estado. Vale a política mais restritiva e o contato repetido some da lista. "
            "Não dá para desfazer. Nada muda sem o ✅.")
    keyboard = {"inline_keyboard": [[
        {"text": "✅", "callback_data": f"{CALLBACK_PREFIX}y:{pid}"},
        {"text": "✖", "callback_data": f"{CALLBACK_PREFIX}n:{pid}"},
    ]]}
    return PolicyReply(text, keyboard)


def _apply_merge(p: PendingPolicyChange) -> ApplyResult:
    from services import contact_identity

    a, b = _who(p.jid, p.label), _who(p.drop_jid, p.drop_label)
    try:
        r = contact_identity.merge_contacts(p.jid, p.drop_jid)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.merge", exc)
        return ApplyResult("error", "Não consegui juntar agora; nada foi juntado.", p)
    if r.status == "aborted":
        return ApplyResult("error", "Não consegui mover a timeline/perfil; nada foi juntado.", p)
    if r.status in ("changed", "refused"):
        return ApplyResult("refused", "Esse par mudou; nada foi juntado.", p)
    n = sum(r.counts.values())
    if r.status == "partial":
        why = "a memória de contatos está desligada" if r.memory_off else (
            f"falhou em {r.dir_failures} diretório(s); o conteúdo continua onde estava")
        text = f"Juntei {a} e {b} no banco ({n} itens), mas NÃO consegui mover a timeline/perfil: {why}."
        return ApplyResult("partial", text, p)
    text = (f"Feito: juntei {b} em {a} ({n} itens do banco, {r.timeline_added} mensagens da timeline). "
            "Política mais restritiva mantida.")
    return ApplyResult("applied", text, p)


# --- Purge of a blocked contact's stored data (SCN-POL-06) ---------------------------
# Irreversible. Only offered as the follow-up of a CONFIRMED ``ingest_off`` (the Telegram
# callback calls ``purge_confirmation``); never created from text or by the LLM.


@dataclass
class PurgeResult:
    counts: Dict[str, int] = field(default_factory=dict)
    dirs_removed: int = 0
    dir_failures: int = 0  # directories that could not be removed (partial purge)
    memory_off: bool = False  # contact memory disabled: the timeline/profile were not touched
    graph_note: bool = False  # Neo4j is active: that data needs manual cleanup


def purge_confirmation(pending: PendingPolicyChange) -> PolicyReply | None:
    """Follow-up question after an applied ``ingest_off`` (new single-use pending, same chat)."""
    if pending.action != "ingest_off" or pending.kind == "group" or _is_control(pending.jid):
        return None
    now = time.monotonic()
    pid = secrets.token_urlsafe(6)
    with _lock:
        _prune(now)
        if len(_pending) >= _MAX_PENDING:
            _pending.pop(next(iter(_pending)))
        _pending[pid] = PendingPolicyChange(
            pid, PURGE_ACTION, pending.jid, pending.label, pending.kind, pending.chat_id, now + _PENDING_TTL_S
        )
    name = _safe_name(pending.label) if pending.label and pending.label != pending.jid else _display(_cand(pending.jid, ""))
    text = f"Apagar o que já guardei de {name}? (timeline, perfil, pendências) Não dá para desfazer."
    keyboard = {"inline_keyboard": [[
        {"text": "✅", "callback_data": f"{CALLBACK_PREFIX}y:{pid}"},
        {"text": "✖", "callback_data": f"{CALLBACK_PREFIX}n:{pid}"},
    ]]}
    return PolicyReply(text, keyboard)


def _contact_jids(jid: str) -> List[str]:
    """Every JID of the same contact: raw, canonical phone and each ``@lid`` aliased to it.
    A group is only itself."""
    if _kind(jid) == "group":
        return [jid]
    import db

    canon = _canon(jid)
    out = [jid, canon]
    try:
        out += db.list_lids_for_phone(canon)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.purge_aliases", exc)
    return list(dict.fromkeys(j for j in out if j))


def _remove_contact_dirs(jids: List[str]) -> tuple[int, int, bool]:
    """rmtree each JID's directory, and its ``<dir>.merged-<ts>`` leftovers (the transient
    backup a contact merge sets aside; it holds the same personal data, so the purge removes it
    too), only if each is a real directory directly inside memory_root()/contacts (never the
    root itself, never through a symlink, names outside the pattern ignored). A failure on one
    directory does not stop the others. Returns (removed, failures, memory_off)."""
    import shutil

    from services import contact_filesystem as cf

    if not cf.memory_enabled():
        return 0, 0, True
    root = (cf.memory_root() / "contacts").resolve()
    removed = failures = 0
    try:
        entries = [e.name for e in root.iterdir()] if root.is_dir() else []
    except OSError as exc:
        soft_fail("contact_policy.purge_list", exc)
        entries = []
        failures += 1
    for j in jids:
        try:
            name = cf.sanitize_jid(j)
            if name in ("", ".", ".."):
                continue
            pat = re.compile(rf"^{re.escape(name)}(?:\.merged-[0-9A-Za-z]+)?$")
            for entry in [name] + [e for e in entries if e != name and pat.match(e)]:
                d = root / entry
                try:
                    if d.is_symlink() or not d.is_dir():
                        continue
                    if d.resolve().parent != root:
                        continue
                    shutil.rmtree(d)
                    removed += 1
                except Exception as exc:  # noqa: BLE001
                    failures += 1
                    soft_fail("contact_policy.purge_dir", exc)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            soft_fail("contact_policy.purge_dir", exc)
    return removed, failures, False


_HASH_RANDOM = os.urandom(32)


def hash_jid(jid: str) -> str:
    """Keyed hash (hex) of a JID for text-free traces: EVI_API_KEY, else a per-process key."""
    import hashlib
    import hmac

    key = os.getenv("EVI_API_KEY", "")
    return hmac.new(key.encode("utf-8") if key else _HASH_RANDOM, (jid or "").encode("utf-8"), hashlib.sha256).hexdigest()


def _trace_purge(jid: str, counts: Dict[str, int], dirs_removed: int, dir_failures: int = 0) -> None:
    """Text-free ``purge`` event in the webhook trace: counts and a hash of the JID only."""
    from datetime import datetime, timezone
    from pathlib import Path

    from services.log_retention import append_jsonl

    log_path = Path(os.getenv("EVI_LOG_DIR", "/tmp/evi-logs")) / "evolution_webhook.jsonl"
    append_jsonl(log_path, {
        "ts": datetime.now(timezone.utc).isoformat(),
        "step": "purge",
        "jid_hash": hash_jid(jid)[:16],
        "counts": counts,
        "dirs_removed": dirs_removed,
        "dir_failures": dir_failures,
    })


def purged_at(jid: str):
    """Latest ``purged_at`` over the contact's policy rows (raw, canonical, aliases), or None.
    Webhook-log replays skip entries at or before it. Never raises."""
    try:
        import db

        stamps = [r["purged_at"] for r in (db.get_contact_policy(j) for j in _contact_jids(jid))
                  if r and r.get("purged_at")]
        return max(stamps) if stamps else None
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.purged_at", exc)
        return None


def covered_by_purge(row_ts: Any, purged: Any) -> bool:
    """True when a log entry (``row_ts`` ISO text) is at or before ``purged`` (or has no usable
    timestamp while a purge exists). ``purged`` None means never purged."""
    if purged is None:
        return False
    from datetime import datetime, timezone

    try:
        dt = datetime.fromisoformat(str(row_ts or "").replace("Z", "+00:00"))
    except ValueError:
        return True
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt <= purged


def _is_control_family(jids: List[str]) -> bool:
    from services.whatsapp_control import parse_control_jids

    ctrl = set(parse_control_jids())
    ctrl |= {_canon(c) for c in list(ctrl)}
    return any(j in ctrl or _canon(j) in ctrl for j in jids)


def purge(jid: str) -> PurgeResult:
    """Delete what is stored about a contact: its directory (timeline, profile) and its rows in
    wa_conversation_state (judge verdicts included), pending_commitments and awaiting_dismissed,
    for the contact's every JID (aliases). The policy row stays (stamped ``purged_at``). Refuses
    the control chat, also through an alias. DB first: if it fails nothing is deleted. A
    directory failure is reported (``dir_failures``), never hidden. Neo4j is not touched."""
    import db

    if not jid:
        raise ValueError("purge refused: empty jid")
    jids = _contact_jids(jid)
    if _is_control_family(jids + [jid]):
        raise ValueError("purge refused: control chat")
    db.init_db()
    canon = _canon(jid)
    counts = db.purge_contact_rows(jids, canon, _kind(canon))
    dirs_removed, failures, memory_off = _remove_contact_dirs(jids)
    graph = False
    try:
        from services.graph_sync import graph_enabled

        graph = graph_enabled()
    except Exception:  # noqa: BLE001
        pass
    try:
        _trace_purge(canon, counts, dirs_removed, failures)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_policy.purge_trace", exc)
    return PurgeResult(dict(counts), dirs_removed, failures, memory_off, graph)
