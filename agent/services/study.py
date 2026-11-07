"""Study calendar: re-import diff, report and persisted confirmations (evi-study-calendar).

Pure logic plus thin wrappers over ``db`` (injectable for tests). No LLM, no network.

RULE (enforced by task 1.4, where Google is touched): the service may only update or
delete, in Google Calendar, events that IT created, i.e. sessions that carry an
``event_id`` in ``study_sessions``. A session without ``event_id`` is never patched or
deleted remotely, whatever the CSV says.

``plan_import`` NEVER decides a removal: ``plan.remove`` only lists sessions that vanished
from the sheet; deleting them needs an explicit confirmation (``study_pending`` kind
``study_remove``). Callers that import a CSV with row errors must not treat the rows that
failed as "gone": a line skipped because of an error would show up in ``remove``.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from services import study_csv

_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")
_CLASH_KINDS = ("aula", "prova")
NAME_MAX = 60

TTL_PUBLISH = 24 * 3600
TTL_REMOVE = 24 * 3600
TTL_MATERIAL = 30 * 24 * 3600


def sanitize_name(name: str, limit: int = NAME_MAX) -> str:
    """One line, no control characters, at most ``limit`` chars."""
    return " ".join(_CTRL.sub(" ", str(name or "")).split())[:limit]


def row_hash(end: str, kind: str, description: str, location: str) -> str:
    """Hash of what the user sees of a class besides its identity (key = discipline+date+start)."""
    base = "\x1f".join((end or "", kind or "", description or "", location or ""))
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def hash_of_row(row: study_csv.StudyRow) -> str:
    return row_hash(row.end, row.kind, row.description, row.location)


@dataclass(frozen=True)
class Clash:
    day: date
    a: str  # discipline names (raw; sanitized only when reported)
    a_start: str
    b: str
    b_start: str


@dataclass
class ImportPlan:
    create: list[study_csv.StudyRow] = field(default_factory=list)
    update: list[study_csv.StudyRow] = field(default_factory=list)
    remove: list[dict] = field(default_factory=list)  # existing sessions, listed only
    unchanged: list[study_csv.StudyRow] = field(default_factory=list)
    clashes: list[Clash] = field(default_factory=list)

    @property
    def has_effect(self) -> bool:
        return bool(self.create or self.update or self.remove)


def _hhmm(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (time, datetime)):
        return f"{value.hour:02d}:{value.minute:02d}"
    return str(value)[:5]


def _find_clashes(items: list[tuple[date, str, str, str, str]]) -> list[Clash]:
    """items: (day, discipline, start, end, kind). Overlap of aula/prova with a time."""
    timed = sorted(
        (i for i in items if i[4] in _CLASH_KINDS and i[2] and i[3]),
        key=lambda i: (i[0], i[2], i[3], i[1]),
    )
    out: list[Clash] = []
    for n, a in enumerate(timed):
        for b in timed[n + 1:]:
            if b[0] != a[0]:
                break
            if b[2] < a[3] and a[2] < b[3]:  # "HH:MM" compares lexicographically
                out.append(Clash(a[0], a[1], a[2], b[1], b[2]))
    return out


def plan_import(rows: list[study_csv.StudyRow], existing_sessions: list[dict]) -> ImportPlan:
    """Diff the sheet against stored sessions by ``key`` and ``row_hash``.

    - not stored (or stored as ``removed``) -> create
    - stored with another hash -> update; same hash -> unchanged
    - stored (not ``removed``) but absent from the sheet -> remove (only listed)
    Re-importing the same sheet yields no effect.
    """
    plan = ImportPlan()
    stored = {s["key"]: s for s in existing_sessions}
    seen: set[str] = set()
    for row in rows:
        if row.key in seen:
            continue
        seen.add(row.key)
        cur = stored.get(row.key)
        if cur is None or cur.get("status") == "removed":
            plan.create.append(row)
        elif cur.get("row_hash") != hash_of_row(row):
            plan.update.append(row)
        else:
            plan.unchanged.append(row)
    plan.remove = [
        s for k, s in stored.items() if k not in seen and s.get("status") != "removed"
    ]
    plan.clashes = _find_clashes(
        [(r.date, r.discipline, r.start, r.end, r.kind)
         for r in plan.create + plan.update + plan.unchanged]
    )
    return plan


def report_text(plan: ImportPlan, errors: list[str] | None = None,
                warnings: list[str] | None = None) -> str:
    """Short pt-BR summary: counts, clashes, errors. Only discipline/date/time/kind appear."""
    lines = [
        f"Grade: {len(plan.create)} novas, {len(plan.update)} alteradas, "
        f"{len(plan.remove)} a remover (perguntar), {len(plan.unchanged)} sem mudança."
    ]
    if plan.clashes:
        lines.append(f"Choques de horário: {len(plan.clashes)}")
        for c in plan.clashes[:5]:
            lines.append(
                f"- {c.day.strftime('%d/%m')}: {sanitize_name(c.a)} {c.a_start} x "
                f"{sanitize_name(c.b)} {c.b_start}"
            )
        if len(plan.clashes) > 5:
            lines.append(f"- … e mais {len(plan.clashes) - 5}")
    if plan.remove:
        lines.append("Sumiram da planilha (só removo se você confirmar):")
        for s in plan.remove[:5]:
            d = s.get("date")
            ds = d.strftime("%d/%m") if hasattr(d, "strftime") else sanitize_name(d, 10)
            lines.append(
                f"- {sanitize_name(s.get('discipline', ''))} {ds} {_hhmm(s.get('start_time'))}"
                f" ({sanitize_name(s.get('kind', ''), 12)})".replace("  ", " ")
            )
        if len(plan.remove) > 5:
            lines.append(f"- … e mais {len(plan.remove) - 5}")
    if errors:
        lines.append(f"Erros: {len(errors)}")
        lines += [f"- {sanitize_name(e, 100)}" for e in errors[:5]]
        if len(errors) > 5:
            lines.append(f"- … e mais {len(errors) - 5}")
    if warnings:
        lines.append(f"Avisos: {len(warnings)}")
        lines += [f"- {sanitize_name(w, 100)}" for w in warnings[:3]]
    return "\n".join(lines)


# --- persisted confirmations (callback_data ``s1:y|n:<id>``) ---------------------------


@dataclass
class Pending:
    id: str
    kind: str
    payload: dict
    chat_id: str
    ttl: int


def new_pending(kind: str, payload: dict, chat_id: str, ttl: int) -> Pending:
    """``token_urlsafe(8)`` -> 11 chars; ``s1:y:<id>`` stays far below 64 bytes."""
    return Pending(secrets.token_urlsafe(8), kind, payload, str(chat_id), ttl)


def callback_data(action: str, pending_id: str) -> str:
    return f"s1:{action}:{pending_id}"


def store_pending(p: Pending, db_mod=None) -> str:
    if db_mod is None:
        import db as db_mod
    db_mod.create_study_pending(p.id, p.kind, p.payload, p.chat_id, p.ttl)
    return p.id


def consume_pending(pending_id: str, chat_id: str, db_mod=None) -> dict | None:
    """Single use: returns ``{"kind", "payload"}`` once, else None."""
    if db_mod is None:
        import db as db_mod
    return db_mod.consume_study_pending(pending_id, chat_id)
