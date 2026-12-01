"""``api_tools.jsonl``: one line per direct API tool call (evi-whatsapp-isolation, E3).

Covers ``/run-task`` and the ``/whatsapp/*`` routes used by local tools. Only names,
status and timing are recorded — never parameter values, contact names or text.
Not the ``turn_log``: these calls are not chat turns and must not feed chat KPIs.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

_SAFE_EXTRA = ("modo", "como", "mensagens", "reason")


def record(route: str, status: int, ms: int, *, tool: str = "", params: Iterable[str] = (),
           **extra: Any) -> None:
    entry: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "route": route,
        "status": int(status),
        "ms": int(ms),
    }
    if tool:
        entry["tool"] = str(tool)[:80]
    names = sorted({str(p)[:40] for p in params})[:20]
    if names:
        entry["params"] = names
    for key in _SAFE_EXTRA:
        value = extra.get(key)
        if value is not None and value != "":
            entry[key] = value if isinstance(value, (int, bool)) else str(value)[:40]
    path = Path(os.getenv("EVI_LOG_DIR", "/logs")) / "api_tools.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        from services.soft_fail import soft_fail

        soft_fail("api_audit.record", OSError(f"cannot write {path}"))
