"""Limit Evolution webhook volume to new, relevant messages only.

Freshness is "never seen + younger than N days", not a short age cutoff: since
2026-12-03 Evolution delivers webhooks 15-45 h late, in order and in batches, and a
2 h cutoff dropped ~98% of them. A message id is processed at most once (the seen-id
store); `EVI_WHATSAPP_MAX_AGE_DAYS` (default 7) only bounds replays of history.
Answering is a separate decision: `is_too_late_to_reply` keeps a late control
command from getting an out-of-context reply (see `docs/evolution.md`).
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Tuple, TypedDict

from services import contact_policy
from services.message_sources import IncomingMessage


class DroppedMessage(TypedDict):
    source_id: str
    message_ts: str
    sender: str
    from_me: bool
    is_group: bool
    raw_preview: str
    reason: str

_MAX_SEEN_IDS = 5000

# 7 days: matches the reply-debt window (spec messaging-whatsapp) and
# EVI_LOG_MAX_AGE_DAYS; covered 99.8% of the delayed deliveries measured in
# 2026-12 (p99 43 h). Older ones are history replays, not news.
_DEFAULT_MAX_AGE_DAYS = 7.0
# A control command older than this is not answered (it is still claimed).
_DEFAULT_REPLY_MAX_AGE_HOURS = 3.0

# The webhook is a sync FastAPI route (thread pool): two concurrent deliveries of
# the same id must not both pass the load/check/save of the seen-id file.
_seen_lock = threading.Lock()


class SeenIds:
    """Insertion-ordered set of message ids (dict keys preserve order)."""

    __slots__ = ("_ids",)

    def __init__(self, ids: "Iterable[str] | None" = None):
        self._ids: Dict[str, None] = {}
        for i in ids or ():
            self._ids[i] = None

    def __contains__(self, msg_id: object) -> bool:
        return msg_id in self._ids

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, msg_id: str) -> None:
        """Add or refresh an id, moving it to the newest position."""
        self._ids.pop(msg_id, None)
        self._ids[msg_id] = None

    def update(self, ids: "Iterable[str]") -> None:
        for i in ids:
            self.add(i)

    def newest(self, limit: int) -> list[str]:
        """The `limit` most recently added ids, oldest first."""
        return list(self._ids)[-limit:]


def _parse_ts(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        if ts.isdigit():
            return datetime.utcfromtimestamp(int(ts)).replace(tzinfo=timezone.utc)
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, OSError):
        return None


def _positive_float_env(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default
    return value if value > 0 else default


def max_age_days() -> float:
    """Window for never-seen messages (`EVI_WHATSAPP_MAX_AGE_DAYS`, default 7)."""
    return _positive_float_env("EVI_WHATSAPP_MAX_AGE_DAYS", _DEFAULT_MAX_AGE_DAYS)


def reply_max_age_hours() -> float:
    """Oldest message EVI still answers (`EVI_WHATSAPP_REPLY_MAX_AGE_HOURS`, default 3)."""
    return _positive_float_env(
        "EVI_WHATSAPP_REPLY_MAX_AGE_HOURS", _DEFAULT_REPLY_MAX_AGE_HOURS
    )


def is_too_late_to_reply(ts: str, *, now: datetime | None = None) -> bool:
    """True when the message is older than the reply window.

    A message without a parseable timestamp is not "late" (unknown age keeps the
    previous behaviour of answering).
    """
    parsed = _parse_ts(ts)
    if parsed is None:
        return False
    now = now or datetime.now(timezone.utc)
    return now - parsed > timedelta(hours=reply_max_age_hours())


def _process_after_cutoff() -> datetime | None:
    raw = os.getenv("EVI_WHATSAPP_PROCESS_AFTER", "").strip()
    if not raw:
        return None
    try:
        return _parse_ts(raw)
    except Exception:
        return None


def _load_seen_ids(path: Path) -> "SeenIds":
    """Insertion-ordered id set. On-disk format is an unchanged JSON array."""
    if not path.exists():
        return SeenIds()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return SeenIds(str(x) for x in data[-_MAX_SEEN_IDS:])
    except (json.JSONDecodeError, OSError):
        pass
    return SeenIds()


def _save_seen_ids(path: Path, seen: "SeenIds") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Trim from the front: a `set` has no order, so the old
    # `list(seen)[-_MAX_SEEN_IDS:]` could evict a just-seen id and keep an
    # ancient one, letting a duplicate back through.
    path.write_text(json.dumps(seen.newest(_MAX_SEEN_IDS)), encoding="utf-8")


def seen_ids_path(log_dir: Path | None = None) -> Path:
    return (log_dir or Path("/tmp/evi-logs")) / "evolution_seen_ids.json"


def claim_message_id(msg_id: str, *, log_dir: Path | None = None) -> bool:
    """Return True if id is new (claim it); False if duplicate and dedupe is on."""
    dedupe = os.getenv("EVI_WHATSAPP_DEDUPE_IDS", "true").lower() in (
        "1",
        "true",
        "yes",
    )
    if not dedupe or not msg_id:
        return True
    path = seen_ids_path(log_dir)
    with _seen_lock:
        seen = _load_seen_ids(path)
        if msg_id in seen:
            return False
        seen.add(msg_id)
        _save_seen_ids(path, seen)
    return True


def filter_for_processing(
    messages: List[IncomingMessage],
    *,
    log_dir: Path | None = None,
) -> Tuple[List[IncomingMessage], Dict[str, int], List[DroppedMessage]]:
    """Keep never-seen incoming messages younger than `max_age_days()`.

    Idempotent by message id: a kept id is stored and dropped as `seen` on any
    redelivery. `stats["kept_late"]` counts kept messages already past the reply
    window (they update state and pending items; nothing answers them).
    """
    with _seen_lock:
        return _filter_locked(messages, log_dir=log_dir)


def _filter_locked(
    messages: List[IncomingMessage],
    *,
    log_dir: Path | None,
) -> Tuple[List[IncomingMessage], Dict[str, int], List[DroppedMessage]]:
    max_per = int(os.getenv("EVI_WHATSAPP_MAX_PER_WEBHOOK", "10"))
    incoming_only = os.getenv("EVI_WHATSAPP_INCOMING_ONLY", "true").lower() in (
        "1",
        "true",
        "yes",
    )
    dedupe = os.getenv("EVI_WHATSAPP_DEDUPE_IDS", "true").lower() in (
        "1",
        "true",
        "yes",
    )
    require_ts = os.getenv("EVI_WHATSAPP_REQUIRE_TS", "true").lower() in (
        "1",
        "true",
        "yes",
    )

    stats = {
        "received": len(messages),
        "skipped_from_me": 0,
        "skipped_group": 0,
        "skipped_old": 0,
        "skipped_seen": 0,
        "skipped_no_ts": 0,
        "skipped_watermark": 0,
        "kept": 0,
        "kept_late": 0,
    }
    dropped: List[DroppedMessage] = []
    if not messages:
        return [], stats, dropped

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days())
    watermark = _process_after_cutoff()
    seen_path = seen_ids_path(log_dir)
    seen = _load_seen_ids(seen_path) if dedupe else SeenIds()

    def _drop(msg: IncomingMessage, reason: str) -> None:
        dropped.append(
            {
                "source_id": msg.id,
                "message_ts": msg.ts or "",
                "sender": msg.sender,
                "from_me": msg.from_me,
                "is_group": msg.is_group,
                "raw_preview": msg.text[:80],
                "reason": reason,
            }
        )

    evi_prefix = os.getenv("EVI_WHATSAPP_REPLY_PREFIX", "[EVI] ").strip()

    candidates: List[IncomingMessage] = []
    for msg in messages:
        if evi_prefix and msg.text.strip().startswith(evi_prefix):
            stats["skipped_from_me"] += 1
            _drop(msg, "evi_echo")
            continue
        if incoming_only and msg.from_me:
            stats["skipped_from_me"] += 1
            _drop(msg, "from_me")
            continue
        if msg.is_group and not contact_policy.ingest_allowed(msg.sender):
            stats["skipped_group"] += 1
            _drop(msg, "group")
            continue
        parsed = _parse_ts(msg.ts)
        if require_ts and not parsed:
            stats["skipped_no_ts"] += 1
            _drop(msg, "no_ts")
            continue
        if watermark and parsed and parsed < watermark:
            stats["skipped_watermark"] += 1
            _drop(msg, "watermark")
            continue
        if parsed and parsed < cutoff:
            stats["skipped_old"] += 1
            _drop(msg, "old")
            continue
        if dedupe and msg.id in seen:
            stats["skipped_seen"] += 1
            _drop(msg, "seen")
            continue
        candidates.append(msg)

    candidates.sort(
        key=lambda m: _parse_ts(m.ts) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    kept = candidates[:max_per]
    stats["kept"] = len(kept)
    stats["kept_late"] = sum(1 for m in kept if is_too_late_to_reply(m.ts, now=now))
    for msg in candidates[max_per:]:
        _drop(msg, "max_per_webhook")

    if dedupe:
        seen.update(m.id for m in kept if m.id)
        _save_seen_ids(seen_path, seen)

    return kept, stats, dropped
