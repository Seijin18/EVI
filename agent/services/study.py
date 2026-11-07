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

_CTRL = re.compile(  # control + line separators + bidi/zero-width (spoofing) characters
    "[\x00-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]+"
)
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
    # (old stored session, new row): same discipline+date+kind, other start -> update in place
    moved: list[tuple[dict, study_csv.StudyRow]] = field(default_factory=list)
    cancel: list[dict] = field(default_factory=list)  # stored aulas a sem_aula row cancels
    suppressed: list[study_csv.StudyRow] = field(default_factory=list)  # aula rows under sem_aula

    @property
    def has_effect(self) -> bool:
        return bool(self.create or self.update or self.remove or self.moved or self.cancel)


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


def _day_disc(discipline: str, day: Any) -> tuple[str, Any]:
    return study_csv.fold(study_csv.normalize_discipline(discipline)), day


def _sem_index(rows) -> dict:
    """(discipline, day) -> starts a sem_aula covers; "" (no time) = the whole day."""
    out: dict = {}
    for r in rows:
        if r.kind == "sem_aula":
            out.setdefault(_day_disc(r.discipline, r.date), set()).add(r.start or "")
    return out


def _covered(sem: dict, discipline: str, day: Any, start: str) -> bool:
    starts = sem.get(_day_disc(discipline, day))
    return bool(starts) and ("" in starts or start in starts)


def plan_import(rows: list[study_csv.StudyRow], existing_sessions: list[dict],
                complete: bool = True) -> ImportPlan:
    """Diff the sheet against stored sessions by ``key`` and ``row_hash``.

    - not stored (or stored as ``removed``) -> create
    - stored with another hash -> update; same hash -> unchanged
    - stored (not ``removed``) but absent from the sheet -> remove (only listed)
    - exactly one vanished + exactly one new row with the same discipline, date and kind ->
      ``moved`` (update the old event in place; not asked about); ambiguous -> create + remove
    - an aula under a ``sem_aula`` of the same discipline+date is suppressed (never created,
      never recreated after being cancelled); the stored one goes to ``cancel`` (asked)
    ``complete=False`` (the parse had row errors): nothing is inferred from absence.
    Re-importing the same sheet yields no effect.
    """
    plan = ImportPlan()
    # a sheet speaks only for the disciplines it contains: sessions of other disciplines
    # (another sheet, another course) are neither removed, cancelled nor moved by it
    scope = {_day_disc(r.discipline, None)[0] for r in rows}
    stored = {s["key"]: s for s in existing_sessions
              if not scope or _day_disc(s.get("discipline", ""), None)[0] in scope}
    sem = _sem_index(rows)
    seen: set[str] = set()
    for row in rows:
        if row.key in seen:
            continue
        seen.add(row.key)
        if row.kind == "aula" and _covered(sem, row.discipline, row.date, row.start):
            plan.suppressed.append(row)
            continue
        cur = stored.get(row.key)
        if cur is None or cur.get("status") == "removed":
            plan.create.append(row)
        elif cur.get("row_hash") != hash_of_row(row):
            plan.update.append(row)
        else:
            plan.unchanged.append(row)
    for k, s in stored.items():
        if s.get("status") == "removed":
            continue
        if s.get("kind") == "aula" and _covered(
                sem, s.get("discipline", ""), s.get("date"), _hhmm(s.get("start_time"))):
            plan.cancel.append(s)
        elif complete and k not in seen:
            plan.remove.append(s)
    if complete:
        def grp(disc, day, kind):
            return (*_day_disc(disc, day), kind)

        gone: dict = {}
        for s in plan.remove:
            gone.setdefault(grp(s.get("discipline", ""), s.get("date"), s.get("kind")), []).append(s)
        new: dict = {}
        for r in plan.create:
            if r.kind != "sem_aula" and stored.get(r.key) is None:
                new.setdefault(grp(r.discipline, r.date, r.kind), []).append(r)
        for g, olds in gone.items():
            if len(olds) == 1 and len(new.get(g, [])) == 1:
                plan.moved.append((olds[0], new[g][0]))
        plan.remove = [s for s in plan.remove if all(s is not o for o, _ in plan.moved)]
        plan.create = [r for r in plan.create if all(r is not n for _, n in plan.moved)]
    plan.clashes = _find_clashes(
        [(r.date, r.discipline, r.start, r.end, r.kind)
         for r in plan.create + plan.update + plan.unchanged + [n for _, n in plan.moved]]
    )
    return plan


def report_text(plan: ImportPlan, errors: list[str] | None = None,
                warnings: list[str] | None = None) -> str:
    """Short pt-BR summary: counts, clashes, errors. Only discipline/date/time/kind appear."""
    lines = [
        f"📚 Grade lida: {len(plan.create)} novas, {len(plan.update)} alteradas, "
        f"{len(plan.unchanged)} sem mudança."
    ]
    rows = plan.create + plan.update + plan.unchanged + [n for _, n in plan.moved]
    by_disc: dict[str, list] = {}
    for r in rows:
        by_disc.setdefault(sanitize_name(r.discipline), []).append(r.date)
    for name, days in list(by_disc.items())[:5]:
        lines.append(f"• {name}: {len(days)} encontro(s), {min(days):%d/%m} a {max(days):%d/%m}")
    lines.append(
        f"⚠️ {len(plan.remove)} sumiram da planilha (só apago se você confirmar)."
        if plan.remove else "Nada será apagado da agenda."
    )
    if plan.moved:
        lines.append(f"{len(plan.moved)} com horário alterado (atualizo o evento no lugar).")
    if plan.cancel:
        lines.append(f"{len(plan.cancel)} aulas serão canceladas por sem_aula (pergunto antes).")
    if plan.suppressed:
        lines.append(f"{len(plan.suppressed)} linhas de aula suprimidas por sem_aula:")
        for r in plan.suppressed[:MAX_LIST_SHOWN]:
            lines.append(f"- {sanitize_name(r.discipline)} {r.date.strftime('%d/%m')} {r.start}".rstrip())
        if len(plan.suppressed) > MAX_LIST_SHOWN:
            lines.append(f"- … e mais {len(plan.suppressed) - MAX_LIST_SHOWN}")
    if plan.clashes:
        lines.append(f"Choques de horário (dentro da grade): {len(plan.clashes)}")
        for c in plan.clashes[:5]:
            lines.append(
                f"- {c.day.strftime('%d/%m')}: {sanitize_name(c.a)} {c.a_start} x "
                f"{sanitize_name(c.b)} {c.b_start}"
            )
        if len(plan.clashes) > 5:
            lines.append(f"- … e mais {len(plan.clashes) - 5}")
    if plan.remove:
        lines.append("Sumiram da planilha:")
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


def consume_pending(pending_id: str, chat_id: str, db_mod=None, accept=None) -> dict | None:
    """Single use: returns ``{"kind", "payload"}`` once, else None. ``accept``: ``"kind:step"``
    specs; a pending outside them is left untouched (see ``db.consume_study_pending``)."""
    if db_mod is None:
        import db as db_mod
    if accept is None:
        return db_mod.consume_study_pending(pending_id, chat_id)
    return db_mod.consume_study_pending(pending_id, chat_id, accept)


# --- Telegram flow: import -> report -> publish -> reminders (task 1.4) ----------------
# No LLM. Everything shown to the user is sanitized plain text; pending payloads carry
# only session keys, never CSV text.

import json  # noqa: E402
import os  # noqa: E402
from datetime import timedelta  # noqa: E402

MAX_ERRORS_SHOWN = 10
MAX_LIST_SHOWN = 10
REMINDER_OFFSETS = ((7, "7d", "em 7 dias"), (1, "1d", "amanhã"))
REMINDER_HOUR = 9
_NO_CAL = (
    "Não publiquei nada: defina EVI_STUDY_CALENDAR_ID com o ID da agenda Estudos "
    "(Google Calendar → agenda → Integrar agenda → ID, …@group.calendar.google.com) "
    "e reinicie. A grade segue salva como rascunho: reenvie o .csv depois."
)
_GONE = (
    "Botão inválido: essa confirmação expirou, já foi usada ou não aceita esse botão. "
    "Se precisar, reenvie o .csv."
)
_KIND_LABEL = {"aula": "", "prova": "Prova", "entrega": "Entrega", "seminario": "Seminário"}


@dataclass
class Reply:
    text: str
    keyboard: dict | None = None


def study_calendar_id() -> str:
    return os.getenv("EVI_STUDY_CALENDAR_ID", "").strip()


def is_csv_document(doc: dict) -> bool:
    name = str(doc.get("file_name") or "").lower()
    return name.endswith(".csv") or str(doc.get("mime_type") or "").lower() == "text/csv"


def _db(db_mod=None):
    if db_mod is not None:
        return db_mod
    import db as real

    return real


def _keyboard(pending_id: str, yes: str, no: str) -> dict:
    return {"inline_keyboard": [[
        {"text": yes, "callback_data": callback_data("y", pending_id)},
        {"text": no, "callback_data": callback_data("n", pending_id)},
    ]]}


def _session_line(s: dict) -> str:
    d = s.get("date")
    ds = d.strftime("%d/%m") if hasattr(d, "strftime") else sanitize_name(d, 10)
    return " ".join(
        x for x in (sanitize_name(s.get("discipline", "")), ds, _hhmm(s.get("start_time"))) if x
    )


def _tz():
    from services.reminders import _tz as tz

    return tz()


def import_csv(raw: bytes, chat_id, db_mod=None) -> list[Reply]:
    """CSV bytes -> drafts saved + report (+ publish buttons) (+ a separate removal question).

    Valid rows become ``draft`` sessions; nothing reaches Google. Sessions missing from the
    sheet are only offered for removal when the parse had NO row errors (a row that failed
    would otherwise look like one that vanished). Older unanswered publish/remove questions
    of this chat are invalidated: the newest import is the only one that can act."""
    db = _db(db_mod)
    if raw is None or len(raw) > study_csv.MAX_BYTES:
        return [Reply("Arquivo grande demais (máximo 1 MB). Não criei nada.")]
    res = study_csv.parse(raw)
    if not res.rows:
        why = "; ".join(sanitize_name(e, 100) for e in res.errors[:3])
        return [Reply("Não encontrei nenhuma aula válida no .csv. " + (why + ". " if why else "")
                      + "Use /grade modelo para ver o formato. Não criei nada.")]
    existing = db.list_study_sessions()
    plan = plan_import(res.rows, existing, complete=not res.errors)
    stored = {s["key"]: s for s in existing}
    db.invalidate_study_pending(str(chat_id), ("study_publish", "study_remove"))
    for r in plan.create + plan.update + [n for _, n in plan.moved]:
        db.upsert_study_session(
            r.key, r.date, r.start, r.end, r.discipline, r.kind,
            description=r.description, location=r.location, row_hash=hash_of_row(r),
            status="draft",
        )
    moved_from: dict[str, str] = {}
    for old, new in plan.moved:
        # ONE transaction: the new key takes the event, the old row becomes removed with no
        # event id (never two rows with the same event); the old row is deleted on publish
        db.transfer_study_event(old["key"], new.key)
        db.set_study_session_status(old["key"], "removed")
        moved_from[new.key] = old["key"]
    remade = ensure_reminders(db, [x for x in existing if x.get("status") == "published"],
                              str(chat_id))
    keys = [r.key for r in plan.create + plan.update + [n for _, n in plan.moved]]
    keys += [r.key for r in plan.unchanged if (stored.get(r.key) or {}).get("status") == "draft"]

    text = report_text(plan, None, res.warnings)
    if remade:
        text += f"\n{remade} lembrete(s) que faltavam foram refeitos."
    if res.errors:
        text += f"\nErros: {len(res.errors)} (essas linhas ficam de fora)"
        text += "".join(f"\n- {sanitize_name(e, 100)}" for e in res.errors[:MAX_ERRORS_SHOWN])
        if len(res.errors) > MAX_ERRORS_SHOWN:
            text += f"\n- … e mais {len(res.errors) - MAX_ERRORS_SHOWN}"
        text += "\nNão ofereço remover nada enquanto o arquivo tem erros."
    replies: list[Reply] = []
    if keys:
        p = new_pending("study_publish", {"keys": keys, "moved_from": moved_from},
                        str(chat_id), TTL_PUBLISH)
        store_pending(p, db)
        text += (f"\n\nCriar/atualizar {len(keys)} evento(s) na agenda Estudos? "
                 "(publicar nunca apaga nada)")
        replies.append(Reply(text, _keyboard(p.id, "✅ Publicar", "✖ Cancelar")))
    else:
        replies.append(Reply(text + "\n\nNada a publicar."))
    if plan.remove or plan.cancel:
        rp = new_pending(
            "study_remove",
            {"keys": [s["key"] for s in plan.remove], "cancel": [s["key"] for s in plan.cancel]},
            str(chat_id), TTL_REMOVE)
        store_pending(rp, db)
        items = [("Sem aula: ", s) for s in plan.cancel] + [("", s) for s in plan.remove]
        lines = [f"⚠️ ATENÇÃO — apagar da agenda Estudos: {len(items)} encontro(s) "
                 "que não estão mais no .csv (ou foram marcados como sem aula)."]
        lines += [f"- {pre}{_session_line(s)}" for pre, s in items[:MAX_LIST_SHOWN]]
        if len(items) > MAX_LIST_SHOWN:
            lines.append(f"- … e mais {len(items) - MAX_LIST_SHOWN}")
        lines.append("\nApagar esses eventos do Google Calendar?")
        replies.append(Reply("\n".join(lines), _keyboard(rp.id, "🗑 Apagar da agenda", "↩ Manter")))
    return replies


# -- Google calls (only for events this flow created: ids come from study_sessions) -----


def _gcal_call(integration, op: str, payload: dict, action: str) -> tuple[dict | None, str, bool]:
    """(data, "", False) on success; (None, short reason, uncertain) otherwise. Never raises.

    ``uncertain`` is True when a failure does not prove the call had no effect (timeout,
    transport error, unparsable reply, 5xx): for ``schedule_event`` the event MAY exist."""
    from services.tool_result import parse_windmill_result
    from tools.calendar_tool import _gcal_resource
    from tools.calendar_time import evi_timezone

    full = {"gcal": _gcal_resource(), "timezone": evi_timezone(), **payload}
    try:
        raw = integration.post(op, full, timeout=180, wait_result=True)
    except Exception as exc:  # noqa: BLE001
        return None, sanitize_name(str(exc), 80) or "erro de comunicação", True
    raw = raw or ""
    if "script não implantado" in raw:
        return None, f"script não implantado ({op}): rode scripts/wmill-sync.sh", False
    try:  # update_event/delete_event answer status=updated|deleted, unknown to the shared classifier
        blob = json.loads(raw)
    except (TypeError, ValueError):
        blob = None
    if (isinstance(blob, dict) and blob.get("status") in ("updated", "deleted")
            and blob.get("ok") is not False):
        return blob, "", False
    out = parse_windmill_result(raw, action=action, resource_env="WINDMILL_GCAL_RESOURCE")
    if not out.ok:
        definitive = (
            (isinstance(blob, dict) and blob.get("status") == "error"
             and not str(blob.get("http_status") or "").startswith("5"))
            or bool(re.search(r"Windmill request failed: .*\b4\d\d\b", raw.split("\n", 1)[0]))
        )
        return None, sanitize_name(out.message, 80), not definitive
    return out.data or {}, "", False


def _event_times(s: dict) -> tuple[str, str]:
    d = s["date"]
    start = _hhmm(s.get("start_time"))
    end = _hhmm(s.get("end_time"))
    if not end:
        h, m = int(start[:2]), int(start[3:5])
        end = f"{min(h + 1, 23):02d}:{m:02d}"
    return f"{d.isoformat()}T{start}:00", f"{d.isoformat()}T{end}:00"


def _event_fields(s: dict) -> dict:
    label = _KIND_LABEL.get(s.get("kind") or "", "")
    disc = sanitize_name(s.get("discipline", ""))
    start, end = _event_times(s)
    desc = sanitize_name(s.get("description", ""), 200)
    if s.get("location"):
        desc += f"\nLocal: {sanitize_name(s['location'], 80)}"
    return {
        "title": f"{label}: {disc}" if label else disc,
        "start_time": start, "end_time": end,
        "description": (desc + f"\n[evi-study:{s['key']}]").strip(),
    }


def _publish_reminders(db, s: dict, chat_id: str, now: datetime) -> int:
    """7 d and 1 d before at 09:00 (past ones skipped); once per (session, tag)."""
    if s.get("kind") not in ("prova", "entrega"):
        return 0
    made = 0
    label = "Prova" if s["kind"] == "prova" else "Entrega"
    disc = sanitize_name(s.get("discipline", ""), 40)
    for days, tag, when in REMINDER_OFFSETS:
        due = datetime.combine(s["date"] - timedelta(days=days), time(REMINDER_HOUR), _tz())
        if due <= now:
            continue
        text = f"{label} de {disc} {when} ({s['date'].strftime('%d/%m')})"
        if db.create_study_reminder(s["key"], tag, text, due, chat_id) is not None:
            made += 1
    return made


MAX_PER_TAP = 40
_MAIN_CAL = (
    "Não mexi na agenda: EVI_STUDY_CALENDAR_ID aponta para a agenda principal "
    "(primary ou WINDMILL_CALENDAR_ID). Crie uma agenda Estudos separada e use o ID dela."
)


_NOT_GROUP = (
    "Não mexi na agenda: EVI_STUDY_CALENDAR_ID precisa ser o ID de uma agenda secundária "
    "(termina em @group.calendar.google.com), não um e-mail nem a agenda principal."
)


def _calendar_problem(require: bool) -> str:
    """"" when the study calendar is usable; else the refusal text. The main calendar
    (``primary`` or the day-to-day ``WINDMILL_CALENDAR_ID``) is never a study calendar."""
    cal = study_calendar_id()
    if not cal:
        return _NO_CAL if require else ""
    main = {"primary", (os.getenv("WINDMILL_CALENDAR_ID", "primary").strip() or "primary").casefold()}
    if cal.casefold() in main:
        return _MAIN_CAL
    if not cal.casefold().endswith("@group.calendar.google.com"):
        return _NOT_GROUP
    return ""


def _cancel_class(db, integration, s: dict, cal: str) -> str:
    """Delete this flow's event for ``s`` (if it has an own ``event_id``) and only then mark it
    removed and cancel its reminders. "" on success, else the failure reason (nothing changed)."""
    if s.get("event_id"):
        _, err, _ = _gcal_call(
            integration, "delete_event",
            {"calendar_id": s.get("calendar_id") or cal, "event_id": s["event_id"]},
            "remover evento",
        )
        if err:
            return err
    db.set_study_session_status(s["key"], "removed")  # also clears event_id/calendar_id
    db.cancel_study_reminders(s["key"])
    return ""


def _drop_moved_twin(db, new_key: str, old_key: str) -> None:
    """After the in-place update of a moved class: the old row (known by KEY, from the publish
    payload) goes away with its reminders, only if it is ``removed`` and holds no event."""
    old = db.get_study_session(old_key)
    if old and old.get("status") == "removed" and not old.get("event_id") and old_key != new_key:
        db.cancel_study_reminders(old_key)
        db.delete_study_session(old_key)


def ensure_reminders(db, published: list[dict], chat_id: str, now: datetime | None = None) -> int:
    """Idempotent: create the reminders that are missing for published provas/entregas
    (``create_study_reminder`` claims a marker per session+tag). Never raises."""
    now = now or datetime.now(_tz())
    made = 0
    for s in published:
        if s.get("kind") in ("prova", "entrega"):
            try:
                made += _publish_reminders(db, s, chat_id, now)
            except Exception as exc:  # noqa: BLE001
                from services.soft_fail import soft_fail

                soft_fail("study.ensure_reminders", exc)
    return made


def publish(payload: dict, chat_id, db_mod=None, integration=None, now: datetime | None = None,
            ack=None) -> str:
    """✅ on a ``study_publish``: Google calls and reminders. One honest line of result.

    Never deletes anything (cancellations go through the ``study_remove`` question). At most
    ``MAX_PER_TAP`` items per tap; the rest stay ``draft`` (re-send the .csv to continue).
    LIMIT: there is no ``list_events`` to dedupe by the ``[evi-study:<key>]`` marker, so when a
    ``schedule_event`` fails in a way that does not prove nothing was created (timeout, 5xx,
    DB error right after), the item stays ``draft`` with no ``event_id`` and the message asks
    the user to check the Estudos calendar before re-sending."""
    problem = _calendar_problem(require=True)
    if problem:
        return problem
    cal = study_calendar_id()
    db = _db(db_mod)
    if integration is None:
        from integrations.factory import get_integration

        integration = get_integration()
    now = now or datetime.now(_tz())
    drafts = []
    for key in payload.get("keys") or []:
        s = db.get_study_session(str(key))
        if s and s.get("status") == "draft":  # published/removed: a re-tap never recreates it
            drafts.append(s)
    if ack:
        ack("Publicando…")
    created = updated = local = reminders = 0
    failed: list[str] = []
    maybe: list[str] = []
    rem_failed = 0
    for n, s in enumerate(drafts):
        if n >= MAX_PER_TAP:
            break
        kind = s.get("kind")
        name = sanitize_name(s.get("discipline", ""), 30)
        try:
            has_time = bool(_hhmm(s.get("start_time")))
            if kind == "sem_aula" or not (has_time or s.get("event_id")):
                # sem_aula row / item without a time: recorded locally, no Google call
                db.set_study_session_status(s["key"], "published")
                local += 1
            elif s.get("event_id"):
                _, err, _u = _gcal_call(
                    integration, "update_event",
                    {"calendar_id": s.get("calendar_id") or cal, "event_id": s["event_id"],
                     **_event_fields(s)}, f"atualizar '{name}'")
                if err:
                    failed.append(err)
                    continue
                db.set_study_session_status(s["key"], "published")
                old_key = (payload.get("moved_from") or {}).get(s["key"])
                if old_key:
                    _drop_moved_twin(db, s["key"], str(old_key))
                updated += 1
            else:
                data, err, uncertain = _gcal_call(
                    integration, "schedule_event", {"calendar_id": cal, **_event_fields(s)},
                    f"agendar '{name}'")
                if err or not (data or {}).get("event_id"):
                    if uncertain or not err:
                        maybe.append(name)
                    else:
                        failed.append(err)
                    continue
                try:
                    db.set_study_session_event(s["key"], str(data["event_id"]), cal)
                except Exception:  # noqa: BLE001 — created in Google, id not saved
                    maybe.append(name)
                    continue
                db.set_study_session_status(s["key"], "published")
                created += 1
        except Exception as exc:  # noqa: BLE001 — one bad item must not stop the rest
            failed.append(sanitize_name(str(exc), 80))
            continue
        try:  # published already: a reminder problem is not a publish failure
            reminders += _publish_reminders(db, s, str(chat_id), now)
        except Exception:  # noqa: BLE001
            rem_failed += 1
    parts = [f"{created} criada(s)", f"{updated} atualizada(s)"]
    if local:
        parts.append(f"{local} só registrada(s) (sem Google)")
    parts.append(f"{reminders} lembrete(s)")
    msg = "Publicado: " + ", ".join(parts) + "."
    if failed:
        reasons = "; ".join(dict.fromkeys(failed))[:200]
        msg += f" {len(failed)} falharam: {reasons}. Seguem como rascunho: reenvie o .csv para tentar de novo."
    if maybe:
        msg += (f" {len(maybe)} podem ter sido criadas no Google sem eu confirmar "
                f"({'; '.join(maybe[:3])}): verifique a agenda Estudos antes de reenviar o .csv.")
    if rem_failed:
        msg += (f" Publicada(s), mas os lembretes de {rem_failed} falharam — reenvie o .csv "
                "para refazê-los.")
    rest = max(0, len(drafts) - MAX_PER_TAP)
    bad = len(failed) + len(maybe)
    if rest or bad:
        msg += (f" Publiquei {created + updated + local} de {len(drafts)}, falharam {bad}, "
                f"restam {rest}; reenvie o .csv para continuar.")
    return msg


def remove(payload: dict, db_mod=None, integration=None, ack=None) -> str:
    """✅ on a ``study_remove``: delete only events with an own ``event_id``; mark removed only
    when the delete worked. ``cancel`` keys (aulas under a sem_aula) are re-checked first."""
    problem = _calendar_problem(require=False)
    if problem:
        return problem
    db = _db(db_mod)
    cal = study_calendar_id()
    if integration is None:
        from integrations.factory import get_integration

        integration = get_integration()
    if ack:
        ack("Removendo…")
    cancel = {str(k) for k in payload.get("cancel") or []}
    done = failed_n = skipped = 0
    reasons: list[str] = []
    for key in [*(payload.get("keys") or []), *sorted(cancel)]:
        key = str(key)
        s = db.get_study_session(key)
        if not s or s.get("status") == "removed":
            continue
        if key in cancel:
            sem = {}
            for o in db.list_study_sessions(date_from=s["date"], date_to=s["date"]):
                if o.get("kind") == "sem_aula" and o.get("status") != "removed":
                    sem.setdefault(_day_disc(o.get("discipline", ""), o.get("date")), set()).add(
                        _hhmm(o.get("start_time")))
            if not _covered(sem, s.get("discipline", ""), s.get("date"), _hhmm(s.get("start_time"))):
                skipped += 1  # the sem_aula is gone from the schedule: keep the class
                continue
        if s.get("event_id") and not (s.get("calendar_id") or cal):
            err = "EVI_STUDY_CALENDAR_ID não definido"
        else:
            err = _cancel_class(db, integration, s, cal)
        if err:
            failed_n += 1
            reasons.append(err)
        else:
            done += 1
    msg = f"Removido(s): {done}."
    if skipped:
        msg += f" {skipped} mantido(s): a grade mudou."
    if failed_n:
        msg += f" {failed_n} falharam: {'; '.join(dict.fromkeys(reasons))[:200]}. Seguem como estão (reenvie o .csv para perguntar de novo)."
    return msg


def handle_callback(data: str, chat_id, db_mod=None, integration=None, ack=None,
                    fetch=None, root=None) -> str:
    """Text-only wrapper of ``handle_callback_reply``."""
    return handle_callback_reply(data, chat_id, db_mod, integration, ack, fetch, root).text


_PICK = re.compile(r"p[0-4]")


def handle_callback_reply(data: str, chat_id, db_mod=None, integration=None, ack=None,
                          fetch=None, root=None) -> Reply:
    """``s1:y|n|p<i>:<id>`` -> Reply. The id is consumed atomically (single use).
    ``ack(text)`` is called (once) just before slow work starts, so the tap gets an answer.
    ``p<i>`` (pick option i of a material question) answers with a NEW confirmation."""
    parts = str(data or "").split(":")
    if (len(parts) != 3 or parts[0] != "s1" or not parts[2]
            or not (parts[1] in ("y", "n") or _PICK.fullmatch(parts[1]))):
        return Reply("Botão inválido.")
    action = parts[1]
    # which kind/step each button may consume: a wrong button must not burn the pending
    if action == "y":
        accept = ["study_publish:", "study_remove:", "study_material:confirm"]
    elif action == "n":
        accept = ["study_publish:", "study_remove:", "study_material:confirm", "study_material:pick"]
    else:
        accept = ["study_material:pick"]
    got = consume_pending(parts[2], str(chat_id), _db(db_mod), accept)
    if got is None:
        return Reply(_GONE)
    payload = got.get("payload") or {}
    if isinstance(payload, str):
        payload = json.loads(payload)
    kind = got.get("kind")
    if kind == "study_material":
        if action == "n":
            return Reply("Ok, não guardei o arquivo.")
        if action == "y":
            return Reply(save_material(payload, db_mod, fetch, root, ack=ack))
        return pick_material(payload, int(action[1:]), chat_id, db_mod)
    if kind not in ("study_publish", "study_remove"):
        return Reply("Esse tipo de confirmação ainda não é tratado.")
    if action == "n":
        return Reply("Ok, nada publicado (rascunho mantido)." if kind == "study_publish"
                     else "Ok, mantido.")
    if kind == "study_publish":
        return Reply(publish(payload, chat_id, db_mod, integration, ack=ack))
    return Reply(remove(payload, db_mod, integration, ack=ack))


# --- Telegram flow: study material (task 2.1) ------------------------------------------
# No LLM. File name and caption come from third parties: sanitized in every text and in
# the path; the file CONTENT is never opened or interpreted here (bytes -> hash -> disk).

import unicodedata  # noqa: E402

MATERIAL_MAX_BYTES = 20 * 1024 * 1024  # Bot API getFile limit
MATERIAL_EXTS = {
    "pdf": "leitura", "docx": "aula", "pptx": "aula", "txt": "leitura", "md": "leitura",
    "png": "anotacao", "jpg": "anotacao", "jpeg": "anotacao", "webp": "anotacao",
}
MATERIAL_KINDS = ("aula", "leitura", "plano", "enunciado", "anotacao")
MAX_OPTIONS = 5
FILENAME_MAX = 120
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?!\d)")
_KIND_WORDS = (  # most specific first
    ("plano", ("plano de ensino", "plano", "ementa")),
    ("enunciado", ("enunciado", "prova", "lista de exercicios")),
    ("anotacao", ("anotacao", "anotacoes", "caderno", "foto do quadro")),
    ("leitura", ("leitura", "artigo", "texto", "capitulo")),
    ("aula", ("aula", "slides", "slide")),
)
_FILLER = {"hoje", "ontem", "de", "da", "do", "das", "dos", "para", "aula", "leitura", "plano",
           "enunciado", "anotacao", "anotacoes", "ensino", "prova", "slides", "slide", "artigo",
           "texto", "caderno", "ementa", "capitulo", "lista", "exercicios", "quadro", "foto"}
_NO_MATERIAL = (
    "Não tenho nenhuma disciplina na grade ainda. Envie o .csv da grade (/grade modelo mostra "
    "o formato) e reenvie o arquivo. Não guardei nada."
)


def material_root() -> str:
    return os.getenv("EVI_STUDY_DIR", "/watched_folders/estudos").strip() or "/watched_folders/estudos"


def _fold(text: str) -> str:
    """Lower-case, accent-free, one line (for matching only)."""
    t = unicodedata.normalize("NFKD", sanitize_name(text, 300))
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _fold(text)).strip("-")[:60] or "sem-disciplina"


def file_ext(name: str) -> str:
    """Lower-case extension of the last path component (control/bidi stripped), '' if none."""
    base = re.split(r"[\\/]", _CTRL.sub("", str(name or "")))[-1].strip()
    return base.rsplit(".", 1)[1].lower() if "." in base.strip(".") else ""


def sanitize_filename(name: str, ext: str) -> str:
    """Only ``[A-Za-z0-9._-]``, no path part, no dots in the stem, <= FILENAME_MAX."""
    base = re.split(r"[\\/]", _CTRL.sub("", str(name or "")))[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    stem = unicodedata.normalize("NFKD", stem)
    stem = "".join(c for c in stem if not unicodedata.combining(c))
    stem = _UNSAFE.sub("_", stem).replace(".", "_").strip("_-") or "arquivo"
    return stem[: FILENAME_MAX - len(ext) - 1] + "." + ext


def classify_kind(caption: str, ext: str) -> str:
    c = " " + _fold(caption) + " "
    for kind, words in _KIND_WORDS:
        if any(f" {w} " in c or f" {w}." in c for w in words):
            return kind
    return MATERIAL_EXTS.get(ext, "leitura")


def _parse_date(token_match, today: date) -> date | None:
    d, m, y = token_match.groups()
    year = today.year if not y else (int(y) + 2000 if len(y) == 2 else int(y))
    try:
        return date(year, int(m), int(d))
    except ValueError:
        return None


def parse_caption(caption: str, today: date) -> tuple[date | None, list[str]]:
    """-> (explicit date or None, discipline tokens). Pure, no LLM."""
    c = _fold(caption)
    when = None
    m = _DATE_RE.search(c)
    if m:
        when = _parse_date(m, today)
        c = c[: m.start()] + " " + c[m.end():]
    if re.search(r"\bhoje\b", c):
        when = today
    elif re.search(r"\bontem\b", c):
        when = today - timedelta(days=1)
    toks = [t for t in re.findall(r"[a-z0-9]+", c) if len(t) >= 3 and t not in _FILLER]
    return when, toks


def match_disciplines(tokens: list[str], disciplines: list[str]) -> list[str]:
    """Disciplines whose name (accent/case-insensitive) starts a word that a token prefixes."""
    out = []
    for disc in disciplines:
        words = re.findall(r"[a-z0-9]+", _fold(disc))
        if any(w.startswith(t) for t in tokens for w in words):
            out.append(disc)
    return out


def _iso(d) -> str:
    return d.isoformat() if hasattr(d, "isoformat") else str(d)


def _fmt_date(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%d/%m")
    except ValueError:
        return sanitize_name(iso, 10)


def _candidates(db, caption: str, today: date) -> tuple[list[dict], str, str]:
    """-> (candidates, state, unknown). A candidate is {session_key, discipline, date}.
    state: ``ok`` (classes found), ``ask`` (none: ask the discipline), ``unknown`` (the
    caption names a discipline that is not in the grade: ``unknown`` has the words)."""
    sessions = [s for s in db.list_study_sessions()
                if s.get("status") != "removed" and s.get("kind") != "sem_aula"]
    discs = sorted({s["discipline"] for s in sessions})
    when, tokens = parse_caption(caption, today)
    matched = match_disciplines(tokens, discs) if tokens else []
    target = when or today
    if tokens and discs and not matched:  # never silently pick a different discipline
        return ([{"session_key": None, "discipline": d, "date": target.isoformat()}
                 for d in discs], "unknown", sanitize_name(" ".join(tokens), 40))
    pool = [s for s in sessions if not matched or s["discipline"] in matched]
    on_day = [s for s in pool if _iso(s["date"]) == target.isoformat()]
    cands = [{"session_key": s["key"], "discipline": s["discipline"], "date": _iso(s["date"])}
             for s in on_day]
    if matched and when and not cands:  # discipline + date typed by the owner, no class that day
        cands = [{"session_key": None, "discipline": d, "date": target.isoformat()} for d in matched]
    if not cands:  # nothing today: ask which discipline (today's date)
        cands = [{"session_key": None, "discipline": d, "date": target.isoformat()}
                 for d in (matched or discs)]
        return cands, "ask", ""
    return cands, "ok", ""


def _material_label(p: dict) -> str:
    return f"«{sanitize_name(p['name'], 60)}» ({p['kind']}, {p['size'] // 1024} KB)"


def _confirm_reply(payload: dict, chat_id, db) -> Reply:
    pend = new_pending("study_material", {**payload, "step": "confirm"}, str(chat_id), TTL_MATERIAL)
    store_pending(pend, db)
    text = (f"Guardar {_material_label(payload)} em {sanitize_name(payload['discipline'], 60)} "
            f"{_fmt_date(payload['date'])}?")
    return Reply(text, _keyboard(pend.id, "✅ Guardar", "✖ Não guardar"))


def pick_material(payload: dict, index: int, chat_id, db_mod=None) -> Reply:
    opts = payload.get("options") or []
    if payload.get("step") != "pick" or index >= len(opts):
        return Reply("Botão inválido.")
    base = {k: v for k, v in payload.items() if k not in ("options", "step")}
    return _confirm_reply({**base, **opts[index]}, chat_id, _db(db_mod))


def _default_fetch(file_id: str, max_bytes: int) -> bytes:
    from services.telegram_poller import download_file, get_file_path

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    return download_file(token, get_file_path(token, str(file_id)), max_bytes)


ALBUM_MAX = 3
RATE_MAX = 5
RATE_WINDOW = 60.0
_rate_hits: dict[str, list[float]] = {}
_album_seen: dict[tuple[str, str], list] = {}  # (chat, group) -> [accepted, warned, last_seen]


def reset_material_limits() -> None:
    _rate_hits.clear()
    _album_seen.clear()


def material_admission(chat_id, media_group_id=None, now: float | None = None) -> str | None:
    """Download throttle, in memory: at most RATE_MAX receptions per minute per chat (sliding
    window) and ALBUM_MAX files per ``media_group_id``. Returns None to proceed, else the
    message to send (``""`` = stay silent, the album warning was already given)."""
    import time as _time

    t = _time.monotonic() if now is None else now
    chat = str(chat_id)
    for k in [k for k, v in _album_seen.items() if t - v[2] > 3600]:
        del _album_seen[k]
    if media_group_id:
        key = (chat, str(media_group_id))
        alb = _album_seen.setdefault(key, [0, False, t])
        alb[2] = t
        if alb[0] >= ALBUM_MAX:
            if alb[1]:
                return ""
            alb[1] = True
            return f"Limite de {ALBUM_MAX} por álbum; reenvie os demais. Não baixei os outros."
    hits = [h for h in _rate_hits.get(chat, []) if t - h < RATE_WINDOW]
    if len(hits) >= RATE_MAX:
        _rate_hits[chat] = hits
        return (f"Muitos arquivos em pouco tempo (máximo {RATE_MAX} por minuto). "
                "Reenvie este daqui a pouco. Não baixei nada.")
    hits.append(t)
    _rate_hits[chat] = hits
    if media_group_id:
        _album_seen[(chat, str(media_group_id))][0] += 1
    return None


def receive_material(info: dict, chat_id, db_mod=None, fetch=None,
                     now: datetime | None = None) -> list[Reply]:
    """``info``: file_id, name, size (may be None), caption. Download -> sha256 -> association
    proposal. Nothing reaches the study folder here: only a ✅ does (``save_material``)."""
    from services.soft_fail import soft_fail

    db = _db(db_mod)
    fetch = fetch or _default_fetch
    name = str(info.get("name") or "")
    shown = sanitize_name(name, 60) or "arquivo"
    ext = file_ext(name)
    if ext not in MATERIAL_EXTS:
        return [Reply(f"Não guardo «{shown}»: tipo não suportado. Aceito: "
                      + ", ".join(sorted(MATERIAL_EXTS)) + ". Não baixei nada.")]
    size = info.get("size")
    if isinstance(size, (int, float)) and size > MATERIAL_MAX_BYTES:
        return [Reply(f"«{shown}» passa de 20 MB (limite do Telegram para bots). Copie o arquivo "
                      "direto para a pasta watched_folders/estudos. Não guardei nada.")]
    try:
        raw = fetch(str(info.get("file_id", "")), MATERIAL_MAX_BYTES)
    except Exception as exc:
        soft_fail("study.receive_material.download", exc)
        return [Reply("Não consegui baixar o arquivo. Tente enviar de novo.")]
    if not raw or len(raw) > MATERIAL_MAX_BYTES:
        return [Reply("Arquivo vazio ou grande demais (máximo 20 MB). Não guardei nada.")]
    sha = hashlib.sha256(raw).hexdigest()
    today = (now or datetime.now(_tz())).date()
    caption = str(info.get("caption") or "")
    try:
        dup = db.get_study_material_by_sha(sha)
        cands, state, unknown = ([], "", "") if dup else _candidates(db, caption, today)
    except Exception as exc:
        soft_fail("study.receive_material.db", exc)
        return [Reply("Não consegui consultar a grade agora. Não guardei nada; tente de novo.")]
    if dup:
        where = sanitize_name(dup.get("discipline") or "", 60)
        return [Reply(f"Já tenho este arquivo{' (' + where + ')' if where else ''}. Não dupliquei.")]
    if not cands:
        return [Reply(_NO_MATERIAL)]
    kind = classify_kind(caption, ext)
    base = {"file_id": str(info.get("file_id", "")), "sha": sha, "name": sanitize_filename(name, ext),
            "kind": kind, "size": len(raw)}
    try:
        if len(cands) == 1 and state == "ok":
            return [_confirm_reply({**base, **cands[0]}, chat_id, db)]
        opts = cands[:MAX_OPTIONS]
        pend = new_pending("study_material", {**base, "step": "pick", "options": opts},
                           str(chat_id), TTL_MATERIAL)
        store_pending(pend, db)
    except Exception as exc:
        soft_fail("study.receive_material.pending", exc)
        return [Reply("Não consegui registrar a confirmação agora. Não guardei nada.")]
    rows = [[{"text": f"{sanitize_name(o['discipline'], 30)} {_fmt_date(o['date'])}",
              "callback_data": callback_data(f"p{i}", pend.id)}] for i, o in enumerate(opts)]
    rows.append([{"text": "✖ Não guardar", "callback_data": callback_data("n", pend.id)}])
    label = _material_label({**base, "kind": kind})
    more = " Para outra data, reenvie com a legenda 'disciplina dd/mm'."
    if state == "unknown":
        text = f"Não reconheci a disciplina «{unknown}». Em qual disciplina guardo {label}?"
    elif state == "ask":
        text = f"Não achei aula para associar. Em qual disciplina guardo {label}?" + more
    else:
        text = f"Em qual aula guardo {label}?"
    return [Reply(text, {"inline_keyboard": rows})]


class _Duplicate(Exception):
    pass


def store_file(raw: bytes, sha: str, discipline: str, day: str, name: str,
               root: str | None = None, register=None) -> str:
    """Write ``raw`` as ``<root>/<discipline-slug>/<day>/<name>`` (0640, dirs 0750) through
    directory descriptors (``dir_fd`` + ``O_NOFOLLOW``): a component swapped for a symlink
    between steps cannot redirect the write out of the root. Name collision -> ``-<sha8>``.

    ``register(path)`` runs once the file is on disk; if it raises, the file and the
    directories created BY THIS CALL (only if empty) are removed and the error re-raised.
    Any failure leaves nothing behind."""
    root = os.path.realpath(root or material_root())  # a symlinked root is resolved up front
    os.makedirs(root, mode=0o750, exist_ok=True)
    date.fromisoformat(day)  # never a free-form path part
    parts = (slugify(discipline), day)
    fds: list[int] = []
    made: list[tuple[int, str]] = []  # (parent fd, name) of directories created now
    written: tuple[int, str] | None = None
    dflags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    try:
        cur = os.open(root, dflags)
        fds.append(cur)
        for part in parts:
            try:
                os.mkdir(part, 0o750, dir_fd=cur)
                new = True
            except FileExistsError:
                new = False
            nxt = os.open(part, dflags, dir_fd=cur)  # symlink -> ELOOP/ENOTDIR
            fds.append(nxt)
            if new:
                os.fchmod(nxt, 0o750)
                made.append((cur, part))
            cur = nxt
        stem, ext = name.rsplit(".", 1)
        fname = name
        wflags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(fname, wflags, 0o640, dir_fd=cur)
        except FileExistsError:
            fname = f"{stem}-{sha[:8]}.{ext}"
            fd = os.open(fname, wflags, 0o640, dir_fd=cur)
        written = (cur, fname)
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), 0o640)  # explicit: independent of the process umask
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        path = os.path.join(root, *parts, fname)
        if register is not None:
            register(path)
        return path
    except BaseException:
        if written:
            try:
                os.unlink(written[1], dir_fd=written[0])
            except OSError:
                pass
        for parent, part in reversed(made):  # bottom-up, only what this call created
            try:
                os.rmdir(part, dir_fd=parent)
            except OSError:
                pass
        raise
    finally:
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass


def save_material(payload: dict, db_mod=None, fetch=None, root: str | None = None,
                  ack=None) -> str:
    """✅: ack, re-download by file_id, verify the hash, write, register. Nothing stays
    half-done; every swallowed failure goes to ``soft_fail``."""
    from services.soft_fail import soft_fail

    db = _db(db_mod)
    fetch = fetch or _default_fetch
    if payload.get("step") != "confirm" or payload.get("kind") not in MATERIAL_KINDS:
        return "Confirmação inválida. Não guardei nada."
    if ack is not None:
        try:
            ack("Gravando…")  # before the re-download: Telegram answers expire fast
        except Exception as exc:
            soft_fail("study.save_material.ack", exc)
    try:
        raw = fetch(str(payload.get("file_id", "")), MATERIAL_MAX_BYTES)
    except Exception as exc:
        soft_fail("study.save_material.download", exc)
        return "Não consegui baixar o arquivo de novo. Reenvie-o. Não guardei nada."
    if hashlib.sha256(raw).hexdigest() != payload.get("sha"):
        return "O arquivo baixado não confere com o que foi enviado. Reenvie-o. Não guardei nada."
    stage = ["disco"]
    registered: dict = {}

    def register(path: str) -> None:
        stage[0] = "banco"
        mid = db.add_study_material(payload["sha"], path, payload["kind"], payload["discipline"],
                                    payload.get("session_key"), len(raw), "telegram", "pendente")
        if mid is None:
            raise _Duplicate()
        registered.update(id=mid, path=path)

    try:
        store_file(raw, payload["sha"], payload["discipline"], payload["date"],
                   payload["name"], root, register)
    except _Duplicate:
        return "Esse arquivo já estava guardado. Não dupliquei."
    except Exception as exc:
        soft_fail(f"study.save_material.{stage[0]}", exc)
        if stage[0] == "banco":
            return "Não consegui registrar o arquivo. Nada ficou salvo."
        return "Não consegui gravar o arquivo em disco. Não guardei nada."
    schedule_index({"id": registered.get("id"), "path": registered.get("path"),
                    "discipline": payload["discipline"], "kind": payload["kind"],
                    "sha256": payload["sha"], "session_key": payload.get("session_key")}, db)
    return (f"Guardado: {_material_label(payload)} em {sanitize_name(payload['discipline'], 60)} "
            f"{_fmt_date(payload['date'])}.")


# ---------------------------------------------------------------------------
# Indexing of stored material into the RAG (university_notes)
# ---------------------------------------------------------------------------
import logging  # noqa: E402
import threading  # noqa: E402

_log = logging.getLogger(__name__)
_INDEX_LOCK = threading.Lock()  # at most one indexing at a time (embeddings are the slow part)
REINDEX_BATCH = 5
# At most this many chunks (~200k chars) are indexed per file; the rest is dropped. Why:
# embedding cost on the local Ollama (GTX 1060 3 GB) and, if the embedding provider is a
# cloud one, how much third-party-file text leaves the machine.
INDEX_MAX_CHUNKS = 400


def _material_date(path: str) -> str:
    """The class day is the parent directory (``<root>/<slug>/<YYYY-MM-DD>/<file>``)."""
    day = os.path.basename(os.path.dirname(str(path or "")))
    try:
        date.fromisoformat(day)
        return day
    except ValueError:
        return ""


def _index(row: dict) -> tuple[str, str]:
    """-> (status, reason). Never raises."""
    from langchain_core.documents import Document
    from services import study_extract
    from services.soft_fail import soft_fail

    path = row.get("path") or ""
    res = study_extract.extract_text(path, file_ext(path))
    if res.error or not res.text.strip():
        return "sem_indice", res.error or "sem_texto"
    try:
        from tools import rag_tool

        meta = {"discipline": sanitize_name(row.get("discipline") or ""),
                "session_date": _material_date(path), "kind": row.get("kind") or "",
                "source": sanitize_name(os.path.basename(path)),
                "material_id": row.get("id"), "sha256": row.get("sha256") or ""}
        docs = []
        for page, text in (res.parts or [(None, res.text)]):
            for chunk in rag_tool.split_text(text):
                docs.append(Document(page_content=chunk, metadata={**meta, "page": page}))
        if not docs:
            return "sem_indice", "sem_texto"
        capped = len(docs) > INDEX_MAX_CHUNKS
        rag_tool.index_chunks(docs[:INDEX_MAX_CHUNKS], replace={"material_id": row.get("id")})
        return "indexado", "texto_truncado_para_indice" if (capped or res.truncated) else ""
    except Exception as exc:  # embeddings / Qdrant down: the file stays stored, reindexable
        soft_fail("study.index_material", exc)
        return "sem_indice", "embedding_indisponivel"


def index_material(row: dict, db_mod=None) -> str:
    """Extract, chunk and index one ``study_material`` row; records and returns the status
    (``indexado`` | ``sem_indice``). Idempotent: points of the same ``material_id`` are
    replaced. Runs one at a time; call it from a worker thread, never from the poller."""
    from services.soft_fail import soft_fail

    with _INDEX_LOCK:
        status, reason = _index(row)
    if reason:
        _log.info("study.index_material id=%s status=%s reason=%s", row.get("id"), status, reason)
    try:
        if row.get("id") is not None:
            _db(db_mod).set_study_material_indexed(row["id"], status)
    except Exception as exc:
        soft_fail("study.index_material.status", exc)
    return status


def schedule_index(row: dict, db_mod=None) -> threading.Thread | None:
    """Fire-and-forget indexing in a daemon thread (the reply to the user is not delayed)."""
    from services.soft_fail import soft_fail

    def run() -> None:
        try:
            index_material(row, db_mod)
        except Exception as exc:
            soft_fail("study.schedule_index", exc)

    try:
        t = threading.Thread(target=run, name="study-index", daemon=True)
        t.start()
        return t
    except Exception as exc:
        soft_fail("study.schedule_index.start", exc)
        return None


def reindex_pending(limit: int = REINDEX_BATCH, db_mod=None) -> dict:
    """Retry materials still ``pendente`` or ``sem_indice`` (e.g. after Ollama was down), at
    most ``limit`` per call so a scheduler can call it periodically. Not wired to any
    scheduler yet. Returns ``{"tried": n, "indexado": n}``."""
    db = _db(db_mod)
    rows = (db.list_study_material(indexed="pendente")
            + db.list_study_material(indexed="sem_indice"))[:max(0, limit)]
    done = sum(1 for r in rows if index_material(r, db) == "indexado")
    return {"tried": len(rows), "indexado": done}
