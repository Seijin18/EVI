"""Canonical contact identity: ``…@lid`` ↔ ``…@s.whatsapp.net`` (evi-contact-knowledge §9).

WhatsApp delivers the same person under two JIDs; Evolution exposes the pair in
``key.remoteJidAlt``. The pair is stored in ``wa_jid_alias`` and every per-contact
path (timeline, reply debts, WhatsApp summary) goes through ``canonical_jid``.
Every function here soft-fails: an unavailable DB means "jid unchanged".
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.soft_fail import soft_fail

_LID = "@lid"
_PHONE = "@s.whatsapp.net"
_TTL_S = 60.0
_FAIL_TTL_S = 5.0  # unreachable DB: no new attempt for this long, for the whole table
_MAX_HOPS = 3
_MERGED_MARK = ".merged-"
# The whole wa_jid_alias table, loaded with ONE query per TTL (never one connection per JID).
_map_cache: tuple[float, dict[str, str]] | None = None
_map_lock = threading.Lock()


def invalidate() -> None:
    """Forget the cached alias table (after a merge or a recorded alias)."""
    global _map_cache
    with _map_lock:
        _map_cache = None


def reset_cache_for_tests() -> None:
    invalidate()


def _alias_map() -> dict[str, str]:
    """JID -> canonical JID for every known alias; ``{}`` (raw JIDs) while the DB is failing."""
    global _map_cache
    now = time.monotonic()
    hit = _map_cache
    if hit and hit[0] > now:
        return hit[1]
    with _map_lock:
        hit = _map_cache
        if hit and hit[0] > time.monotonic():
            return hit[1]
        try:
            import db

            db.init_db()
            amap = {a["lid"]: a["phone_jid"] for a in db.list_jid_aliases()}
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_identity.alias_map", exc)
            _map_cache = (time.monotonic() + _FAIL_TTL_S, {})
            return {}
        _map_cache = (time.monotonic() + _TTL_S, amap)
        return amap


def canonical_jid(jid: str) -> str:
    """Phone JID when the alias of a ``@lid`` is known, else ``jid`` itself. A person JID
    discarded by ``merge_contacts`` also resolves (to the JID that was kept). Follows up to
    three hops; a cycle returns the input JID."""
    j = jid or ""
    if not j.endswith((_LID, _PHONE)) or not os.getenv("DATABASE_URL"):
        return j
    amap = _alias_map()
    cur, seen = j, {j}
    for _ in range(_MAX_HOPS):
        nxt = amap.get(cur)
        if not nxt or nxt == cur:
            return cur
        if nxt in seen:
            return j
        seen.add(nxt)
        cur = nxt
    return cur


def record_alias(lid: str, phone_jid: str) -> bool:
    """Persist one pair; True when it was written. Only lid -> phone pairs are accepted.
    The phone side is first resolved through the alias table, so a pair that names a JID
    already merged into another is recorded against the one that was kept."""
    if not (lid or "").endswith(_LID) or not (phone_jid or "").endswith(_PHONE):
        return False
    if not os.getenv("DATABASE_URL"):
        return False
    phone_jid = canonical_jid(phone_jid)
    if _alias_map().get(lid) == phone_jid:
        return False
    try:
        import db

        db.init_db()
        db.upsert_jid_alias(lid, phone_jid)
        # State recorded under the lid before the alias was known joins the phone's.
        db.merge_conversation_state(lid, phone_jid)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_identity.record_alias", exc)
        return False
    invalidate()
    from services import contact_policy

    contact_policy.merge_alias(lid, phone_jid)  # a policy saved under the lid follows the phone
    return True


def record_alias_from_message(raw: Any) -> bool:
    """Record the pair carried by one raw Evolution message record (``key.remoteJid`` +
    ``key.remoteJidAlt``). Also accepts a ``data``-wrapped payload."""
    try:
        rec = raw
        if isinstance(rec, dict) and isinstance(rec.get("data"), dict) and "key" not in rec:
            rec = rec["data"]
        key = rec.get("key") if isinstance(rec, dict) else None
        if not isinstance(key, dict):
            return False
        main_jid = str(key.get("remoteJid") or rec.get("remoteJid") or "")
        alt = str(key.get("remoteJidAlt") or "")
        return record_alias(main_jid, alt)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_identity.record_alias_from_message", exc)
        return False


# --- migration: merge @lid contact dirs into the phone's ---------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _ts_key(row: dict[str, Any]) -> tuple[int, float, str]:
    raw = str(row.get("ts") or "")
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (0, dt.timestamp(), raw)
    except ValueError:
        return (1, 0.0, raw)


def merge_timelines(
    target: list[dict[str, Any]], extra: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """Union by ``source_id`` (or (ts, text_preview) when absent), ordered by ts.
    Returns (merged, number of rows taken from ``extra``)."""
    seen_ids = {str(r["source_id"]) for r in target if r.get("source_id")}
    seen_pairs = {(r.get("ts"), r.get("text_preview")) for r in target}
    merged = list(target)
    added = 0
    for r in extra:
        sid = r.get("source_id")
        pair = (r.get("ts"), r.get("text_preview"))
        if (sid and str(sid) in seen_ids) or pair in seen_pairs:
            continue
        if sid:
            seen_ids.add(str(sid))
        seen_pairs.add(pair)
        merged.append(r)
        added += 1
    merged.sort(key=_ts_key)  # stable
    return merged, added


def _merge_dir(
    lid_dir: Path, phone_dir: Path, phone_jid: str, stamp: str, heading: str = "Perfil anterior (@lid)"
) -> dict[str, int]:
    from services.contact_filesystem import _PROFILE_TEMPLATE

    phone_dir.mkdir(parents=True, exist_ok=True)
    (phone_dir / "summaries").mkdir(exist_ok=True)

    # timeline
    merged, added = merge_timelines(
        _read_jsonl(phone_dir / "timeline.jsonl"), _read_jsonl(lid_dir / "timeline.jsonl")
    )
    tl = phone_dir / "timeline.jsonl"
    if tl.is_file() and tl.stat().st_size:
        shutil.copy2(tl, phone_dir / f"timeline.jsonl.pre-merge-{stamp}")
    tmp = phone_dir / f"timeline.jsonl.tmp-{os.getpid()}"
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in merged), encoding="utf-8"
    )
    os.replace(tmp, tl)

    # summaries/ and history.md: copied only when absent
    copied = 0
    lsum = lid_dir / "summaries"
    if lsum.is_dir():
        for f in lsum.iterdir():
            dest = phone_dir / "summaries" / f.name
            if f.is_file() and not dest.exists():
                shutil.copy2(f, dest)
                copied += 1
    if (lid_dir / "history.md").is_file() and not (phone_dir / "history.md").exists():
        shutil.copy2(lid_dir / "history.md", phone_dir / "history.md")
        copied += 1

    # profile: the phone's stays; the lid's goes to history.md as a section
    lid_profile = lid_dir / "profile.md"
    if not (phone_dir / "profile.md").exists():
        (phone_dir / "profile.md").write_text(
            _PROFILE_TEMPLATE.format(jid=phone_jid, label=phone_jid, created=stamp),
            encoding="utf-8",
        )
    profile_moved = 0
    if lid_profile.is_file():
        body = lid_profile.read_text(encoding="utf-8").strip()
        if body:
            hist = phone_dir / "history.md"
            block = f"## {heading}\n\n" + body + "\n"
            cur = hist.read_text(encoding="utf-8") if hist.exists() else ""
            if block not in cur:
                prev = cur.rstrip() + "\n\n" if cur.strip() else ""
                hist.write_text(prev + block, encoding="utf-8")
                profile_moved = 1
    return {"timeline_added": added, "files_copied": copied, "profiles_to_history": profile_moved}


def migrate_lid_dirs(*, apply: bool = False) -> dict[str, int]:
    """Merge every ``@lid`` contact dir whose alias is known into the phone's dir.

    Dry-run by default; run ``--apply`` when idle (no live ingestion). The phone
    timeline is backed up to ``timeline.jsonl.pre-merge-<ts>`` and replaced atomically.
    The lid dir is renamed ``<dir>.merged-<ts>``, never deleted;
    ``wa_conversation_state`` rows are folded lid -> phone. Returns counts only.
    """
    from services.contact_filesystem import (
        list_contact_dirs,
        memory_enabled,
        memory_root,
        sanitize_jid,
    )

    counts = {
        "lid_dirs": 0, "mergeable": 0, "merged": 0, "timeline_added": 0,
        "files_copied": 0, "profiles_to_history": 0, "state_rows_merged": 0,
    }
    if not memory_enabled():
        return counts
    aliases: dict[str, str] = {}
    try:
        import db

        db.init_db()
        aliases = {a["lid"]: a["phone_jid"] for a in db.list_jid_aliases()}
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_identity.migrate_aliases", exc)
    by_dir = {sanitize_jid(lid): (lid, phone) for lid, phone in aliases.items()}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    root = memory_root() / "contacts"
    for path in list_contact_dirs():
        if _MERGED_MARK in path.name or not path.name.endswith(_LID):
            continue
        counts["lid_dirs"] += 1
        hit = by_dir.get(path.name)
        if not hit:
            continue
        lid, phone = hit
        counts["mergeable"] += 1
        if not apply:
            continue
        res = _merge_dir(path, root / sanitize_jid(phone), phone, stamp)
        for k, v in res.items():
            counts[k] += v
        path.rename(path.with_name(f"{path.name}{_MERGED_MARK}{stamp}"))
        counts["merged"] += 1
    if apply:
        for lid, phone in aliases.items():
            try:
                if db.merge_conversation_state(lid, phone):
                    counts["state_rows_merged"] += 1
            except Exception as exc:  # noqa: BLE001
                soft_fail("contact_identity.migrate_state", exc)
    else:
        for lid in aliases:
            try:
                if db.get_state(lid):
                    counts["state_rows_merged"] += 1  # would merge
            except Exception as exc:  # noqa: BLE001
                soft_fail("contact_identity.migrate_state_dry", exc)
    return counts


def format_migration(counts: dict[str, int], *, apply: bool) -> str:
    mode = "APPLIED" if apply else "dry-run (use --apply)"
    body = ", ".join(f"{k}={v}" for k, v in counts.items())
    return f"contact-identity-migrate {mode}: {body}"


# --- merge of two duplicate person contacts (SCN-CID-07) ----------------------


@dataclass
class MergeResult:
    status: str  # "merged" | "partial" | "aborted" | "changed" | "refused"
    counts: dict[str, int] = field(default_factory=dict)
    timeline_added: int = 0
    dir_failures: int = 0  # directories that could not be moved (their data is left in place)
    memory_off: bool = False  # contact memory disabled: timeline/profile were not touched


def _has_symlink(root: Path) -> bool:
    for base, dirs, files in os.walk(root, followlinks=False):
        if any(os.path.islink(os.path.join(base, n)) for n in (*dirs, *files)):
            return True
    return False


def _dir_paths(drop_jid: str, keep_jid: str) -> tuple[Path, Path, Path]:
    from services.contact_filesystem import memory_root, sanitize_jid

    root = (memory_root() / "contacts").resolve()
    return root, root / sanitize_jid(drop_jid), root / sanitize_jid(keep_jid)


def _fold_dir(drop_jid: str, keep_jid: str, stamp: str) -> int:
    """Copy drop's timeline/profile/summaries into keep's dir (idempotent: the timeline is a
    union by source_id/ts, summaries/history are only added when absent). Only inside
    memory_root()/contacts, real directories, no symlink anywhere. Returns timeline rows
    added; raises on any refusal or I/O error. drop's dir is left in place."""
    root, src, dst = _dir_paths(drop_jid, keep_jid)
    if src.is_symlink():
        raise ValueError("source dir is a symlink")
    if not src.is_dir():
        return 0  # nothing stored for the duplicate
    if src.resolve().parent != root or dst.parent.resolve() != root:
        raise ValueError("dir outside the contacts root")
    if os.path.lexists(dst) and (dst.is_symlink() or not dst.is_dir()):
        raise ValueError("target dir is not a real directory")
    if _has_symlink(src) or (dst.is_dir() and _has_symlink(dst)):
        raise ValueError("symlink inside a contact dir")
    res = _merge_dir(src, dst, keep_jid, stamp, heading="Perfil do contato duplicado")
    return res["timeline_added"]


def _set_aside_dir(drop_jid: str, keep_jid: str, stamp: str) -> None:
    """Rename drop's dir to ``<dir>.merged-<ts>`` (a transient backup: purge removes it)."""
    _, src, _ = _dir_paths(drop_jid, keep_jid)
    if src.is_dir() and not src.is_symlink():
        src.rename(src.with_name(f"{src.name}{_MERGED_MARK}{stamp}"))


def _trace_merge(keep: str, drop: str, result: MergeResult) -> None:
    """Text-free ``merge_contacts`` event in the webhook trace: counts and JID hashes only."""
    from services.contact_policy import hash_jid
    from services.log_retention import append_jsonl

    log_path = Path(os.getenv("EVI_LOG_DIR", "/tmp/evi-logs")) / "evolution_webhook.jsonl"
    append_jsonl(log_path, {
        "ts": datetime.now(timezone.utc).isoformat(),
        "step": "merge_contacts",
        "keep_hash": hash_jid(keep)[:16],
        "drop_hash": hash_jid(drop)[:16],
        "status": result.status,
        "counts": result.counts,
        "timeline_added": result.timeline_added,
        "dir_failures": result.dir_failures,
    })


def merge_contacts(keep_jid: str, drop_jid: str) -> MergeResult:
    """Fold the duplicate ``drop_jid`` into ``keep_jid`` (confirmed by the user's tap).

    Refused (nothing touched): empty/equal JIDs, a group, or the control chat (also through an
    alias). ``changed`` when the pair is no longer a duplicate. Order, so that a failure is
    recoverable: (1) the directory step that can fail, folding drop's timeline/profile into
    keep's (idempotent); on failure ``aborted`` and the database is untouched; (2) ONE SQL
    transaction (db.merge_contact_rows) that also makes ``canonical_jid(drop)`` return keep;
    (3) a second idempotent fold (catches messages that landed in between) and the rename of
    drop's dir to ``.merged-<ts>``; a failure there is a light ``partial`` (the data is already
    in keep). Raises on a DB error (rolled back, nothing changed in the database)."""
    import db
    from services import contact_policy
    from services.contact_filesystem import memory_enabled
    from services.phone_identity import jid_kind

    if not keep_jid or not drop_jid or keep_jid == drop_jid:
        return MergeResult("refused")
    if "group" in (jid_kind(keep_jid), jid_kind(drop_jid)):
        return MergeResult("refused")
    if contact_policy._is_control_family([keep_jid, drop_jid]):
        return MergeResult("refused")
    db.init_db()
    row = db.get_whatsapp_contact(drop_jid)
    if not row or row.get("dup_of") != keep_jid:
        return MergeResult("changed")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    mem = memory_enabled()
    added = 0
    if mem:
        try:
            added = _fold_dir(drop_jid, keep_jid, stamp)
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_identity.merge_dir", exc)
            return MergeResult("aborted", dir_failures=1)
    out = db.merge_contact_rows(keep_jid, drop_jid)
    if out.get("status") != "merged":
        return MergeResult("changed")
    invalidate()
    contact_policy.invalidate()
    failures = 0
    if mem:
        try:
            added = max(added, _fold_dir(drop_jid, keep_jid, stamp))
            _set_aside_dir(drop_jid, keep_jid, stamp)
        except Exception as exc:  # noqa: BLE001
            soft_fail("contact_identity.merge_dir_after", exc)
            failures = 1
    result = MergeResult(
        "partial" if failures or not mem else "merged",
        dict(out.get("moved") or {}), added, failures, not mem,
    )
    try:
        _trace_merge(keep_jid, drop_jid, result)
    except Exception as exc:  # noqa: BLE001
        soft_fail("contact_identity.merge_trace", exc)
    return result
