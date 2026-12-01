"""POST /notify — a local tool asks the EVI to tell the user something on Telegram.

No LLM, no chat turn, no session memory: the text goes straight to the user's chat
under a ``🔔 <source>`` header. Each source gets a sliding 60-minute budget
(``EVI_NOTIFY_RATE_PER_HOUR``, default 20) so a runaway caller cannot flood the
phone. Every attempt leaves one line in ``notify.jsonl`` without the text.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from services import send_result
from services.telegram_notify import send_telegram_message

MAX_TEXT = 1000
DEFAULT_SOURCE = "externo"
DEFAULT_RATE_PER_HOUR = 20
WINDOW_S = 3600.0
SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

RATE_LIMITED = "rate_limited"

_lock = threading.Lock()
_sent: dict[str, deque[float]] = {}


@dataclass(frozen=True)
class NotifyOutcome:
    delivered: bool
    status: int
    reason: str = ""
    message_id: int | None = None


def valid_source(source: str) -> bool:
    return bool(SOURCE_RE.match(source or ""))


def clean_text(text: str) -> str:
    """Trimmed text, or "" when it is empty or over MAX_TEXT (the caller answers 422)."""
    cleaned = (text or "").strip()
    return cleaned if 0 < len(cleaned) <= MAX_TEXT else ""


def rate_per_hour() -> int:
    try:
        value = int(os.getenv("EVI_NOTIFY_RATE_PER_HOUR", str(DEFAULT_RATE_PER_HOUR)))
    except ValueError:
        return DEFAULT_RATE_PER_HOUR
    return value if value > 0 else DEFAULT_RATE_PER_HOUR


def format_message(source: str, text: str) -> str:
    return f"🔔 {source}\n{text}"


def _take_slot(source: str, now: float) -> bool:
    """Reserve one attempt for ``source`` in the current window; False when full."""
    limit = rate_per_hour()
    with _lock:
        stamps = _sent.setdefault(source, deque())
        while stamps and now - stamps[0] >= WINDOW_S:
            stamps.popleft()
        if len(stamps) >= limit:
            return False
        stamps.append(now)
        return True


def take_slot(source: str, now: float | None = None) -> bool:
    """Public form of the per-source window, shared with /whatsapp/deliver."""
    return _take_slot(source, time.monotonic() if now is None else now)


def _status_for(result: send_result.SendResult) -> int:
    if result:
        return 200
    if result.reason == send_result.NOT_CONFIGURED:
        return 503
    return 502


def _log(source: str, chars: int, outcome: NotifyOutcome) -> None:
    path = Path(os.getenv("EVI_LOG_DIR", "/logs")) / "notify.jsonl"
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "chars": chars,
        "delivered": outcome.delivered,
        "reason": outcome.reason,
        "status": outcome.status,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        from services.soft_fail import soft_fail

        soft_fail("external_notify.log", OSError(f"cannot write {path}"))


def notify_user(source: str, text: str, *, now: float | None = None) -> NotifyOutcome:
    """Send an already-validated notification (see ``valid_source``/``clean_text``)."""
    if not _take_slot(source, time.monotonic() if now is None else now):
        outcome = NotifyOutcome(delivered=False, status=429, reason=RATE_LIMITED)
    else:
        result = send_telegram_message(format_message(source, text))
        outcome = NotifyOutcome(
            delivered=bool(result),
            status=_status_for(result),
            reason="" if result else result.reason,
            message_id=getattr(result, "message_id", None),
        )
    _log(source, len(text), outcome)
    return outcome


def reset_for_tests() -> None:
    with _lock:
        _sent.clear()
