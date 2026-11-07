"""Deterministic check of a chat reply against the turn's tool results
(evi-answer-validation).

Two families of flags, both stored as *kinds only* (never the reply text or the
flagged value):

- `action_without_tool`: the reply claims a finished action in the first person
  past tense while no write tool ran in the turn (or all failed).
- `unsourced_date` / `unsourced_number`: a date, time or number (>= 3 digits) in
  the reply that appears in no tool result, in the user's message or in the
  today/calendar anchor.

Tool results are reduced to a *fingerprint* (`fingerprint`) held only in memory
by the turn collector. `EVI_ANSWER_VALIDATION`: `shadow` (default) | `rewrite` | `off`.
A failure here never changes or delays the reply.
"""

from __future__ import annotations

import os
import re
from datetime import timedelta
from typing import Any, Iterable, NamedTuple

from services.soft_fail import soft_fail

ACTION_WITHOUT_TOOL = "action_without_tool"
UNSOURCED_DATE = "unsourced_date"
UNSOURCED_NUMBER = "unsourced_number"

MODES = ("shadow", "rewrite", "off")
# Tool output is truncated before fingerprinting (bounded work, bounded memory).
MAX_OUTPUT_CHARS = 20000
# Turns that never get checked: tests and scheduled (not user-facing) runs.
SKIPPED_CHANNELS = frozenset({"scheduled"})


class Flag(NamedTuple):
    kind: str


_ISO_INSTANT = re.compile(
    r"(?<!\d)(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})(?![\d:])"
)
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_BR_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?![\d/])")
_TIME_COLON = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?(?!\d)")
_TIME_H = re.compile(r"(?<![\w])([01]?\d|2[0-3])h([0-5]\d)?(?![\w])", re.IGNORECASE)
# Phone-like digit groups ("(11) 98765-4321", "+55 11 98765 4321"): kept as one joined number.
_PHONE = re.compile(r"(?<![\d\w])\+?\(?\d{2,4}\)?[\s.-]?\d{3,5}[\s.-]?\d{3,5}(?![\d\w])")
_THOUSANDS = re.compile(r"(?<=\d)[.,](?=\d{3}(?!\d))")
_NUMBER = re.compile(r"(?<!\d)\d{3,}(?!\d)")
# Bounded (no unbounded lookahead): linear on adversarial input.
_ID = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9][A-Za-z0-9_-]{5,63}(?![A-Za-z0-9_-])")

_DATE_WORDS = re.compile(r"\b(dia|em|para|at[eé]|no dia|pro|prazo|vence|data)\b", re.IGNORECASE)
_WEEKDAY_PAREN = re.compile(
    r"(segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo)(-feira)?\s*\(\s*$", re.IGNORECASE
)

_STEM = r"(?:criad|agendad|salv|anotad|cancelad|apagad|enviad|movid|adiad|conclu[ií]d)"
_FIRST_PERSON = re.compile(
    r"\b(criei|agendei|enviei|mandei|apaguei|marquei|movi|adiei|salvei|anotei|cancelei|conclu[í])(?!\w)",
    re.IGNORECASE,
)
_PASSIVE = re.compile(r"\b(?:foi|ficou)\s+(" + _STEM + r")[oa]s?\b", re.IGNORECASE)
_OPENING = re.compile(
    r"^\W*(?:(?:pronto|feito|ok|certo)\W+)?(?:evento|lembrete|tarefa|nota|e-?mail|compromisso|reuni[aã]o)s?\s+("
    + _STEM
    + r")[oa]s?\b",
    re.IGNORECASE,
)
# Negation, uncertainty or condition right before the claim ("não criei", "sei lá se agendei").
_NOT_A_CLAIM = re.compile(
    r"\b(n[ãa]o|nunca|jamais|se|talvez|ser[aá] que|caso|quando|sei l[aá] se|sei se)\s+(?:\w+\s+){0,2}$",
    re.IGNORECASE,
)
_SENTENCES = re.compile(r"(?<=[.!?\n])\s+")
# First-person "enviei"/"mandei": no send tool exists, so claiming it is always a miss. The
# passive ("foi enviado") often just describes data that was read, so it is not in this set.
_ALWAYS_UNPROVEN = frozenset({"enviei", "mandei"})


def _empty() -> dict[str, set[str]]:
    return {"dates": set(), "times": set(), "numbers": set(), "ids": set()}


def _date_key(month: int, day: int) -> str | None:
    if 1 <= month <= 12 and 1 <= day <= 31:
        return f"{month:02d}-{day:02d}"
    return None


def _evi_tz():
    from zoneinfo import ZoneInfo

    from tools.calendar_time import evi_timezone

    return ZoneInfo(evi_timezone())


def fingerprint(text: str, *, strict_dates: bool = False) -> dict[str, set[str]]:
    """Dates (as MM-DD; the year goes to numbers), times (HH:MM), numbers (>= 3 digits,
    phones joined) and ids (6+ alphanumerics with a digit) found in `text`.

    `strict_dates` (used for the reply being checked): a d/m without year only counts
    as a date with date context or when unambiguous (day > 12); tool output and user
    text are read leniently. Values only, no context."""
    fp = _empty()
    if not text:
        return fp
    s = str(text)[:MAX_OUTPUT_CHARS]

    def take_instant(m):
        y, mo, d, hh, mi = (int(m.group(i)) for i in range(1, 6))
        try:
            from datetime import datetime, timedelta, timezone

            off = m.group(6)
            if off == "Z":
                tz = timezone.utc
            else:
                sign = 1 if off[0] == "+" else -1
                digits = off[1:].replace(":", "")
                tz = timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
            local = datetime(y, mo, d, hh, mi, tzinfo=tz).astimezone(_evi_tz())
            fp["dates"].add(f"{local.month:02d}-{local.day:02d}")
            fp["times"].add(f"{local.hour:02d}:{local.minute:02d}")
            fp["numbers"].add(str(local.year))
        except Exception:
            pass
        return m.group(0)  # the plain ISO date/time pass below still records the written values

    _ISO_INSTANT.sub(take_instant, s)

    def take_iso(m):
        key = _date_key(int(m.group(2)), int(m.group(3)))
        if key:
            fp["dates"].add(key)
            fp["numbers"].add(m.group(1))
        return " "

    s = _ISO_DATE.sub(take_iso, s)

    def take_br(m):
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
        key = _date_key(month, day)
        if not key:
            return m.group(0)
        if strict_dates and year is None:
            if (day, month) == (24, 7):
                return m.group(0)
            if day <= 12:
                lo = max(0, m.start() - 200)
                before = m.string[lo : m.start()]
                sent_start = max((before.rfind(c) for c in ".!?\n"), default=-1) + 1
                sent_end = min((i for i in (m.string.find(c, m.end()) for c in ".!?\n") if i >= 0), default=len(m.string))
                sentence = before[sent_start:] + m.group(0) + m.string[m.end() : sent_end]
                if not (_DATE_WORDS.search(sentence) or _WEEKDAY_PAREN.search(before)):
                    return m.group(0)
        fp["dates"].add(key)
        if year and len(year) == 4:
            fp["numbers"].add(year)
        return " "

    s = _BR_DATE.sub(take_br, s)

    def take_time(m):
        fp["times"].add(f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}")
        return " "

    s = _TIME_COLON.sub(take_time, s)
    s = _TIME_H.sub(take_time, s)

    def take_phone(m):
        digits = re.sub(r"\D", "", m.group(0))
        if 8 <= len(digits) <= 15:
            fp["numbers"].add(digits)
            return " "
        return m.group(0)

    s = _PHONE.sub(take_phone, s)
    for m in _ID.finditer(s):
        if any(c.isdigit() for c in m.group(0)):
            fp["ids"].add(m.group(0).lower())
    s = _THOUSANDS.sub("", s)
    for m in _NUMBER.finditer(s):
        fp["numbers"].add(m.group(0))
    return fp


def merge(into: dict[str, set[str]], other: dict[str, set[str]]) -> None:
    for k, v in other.items():
        into.setdefault(k, set()).update(v)


def today_anchor(now=None, days: int = 14) -> dict[str, set[str]]:
    """Dates from `days` ago to `days` ahead of today (the prompt's calendar table plus
    yesterday / last week), and the years they fall in."""
    if now is None:
        from tools.calendar_time import now_local

        now = now_local()
    anchor = _empty()
    for i in range(-days, days + 1):
        d = now + timedelta(days=i)
        anchor["dates"].add(f"{d.month:02d}-{d.day:02d}")
        anchor["numbers"].add(str(d.year))
    return anchor


# Fixed, deterministic corrective message (never quotes the original reply).
CORRECTIVE_MESSAGE = (
    "Não consegui confirmar que fiz isso (nenhuma ação foi registrada). Quer que eu tente de novo?"
)


def _sim_override() -> str | None:
    """evi-sim only (EVI_SIM=1): a scenario may set the mode through `<workspace>/.sim-validation-mode`
    (the workspace is wiped between scenarios, so the override never leaks)."""
    if os.getenv("EVI_SIM", "").strip() != "1":
        return None
    try:
        root = os.getenv("EVI_WORKSPACE") or ""
        if not root.startswith("/tmp/evi-sim-"):  # same guard as the runner: never a real workspace
            return None
        with open(os.path.join(root, ".sim-validation-mode"), encoding="utf-8") as fh:
            return fh.read().strip().lower() or None
    except OSError:
        return None


def mode() -> str:
    """`off` | `shadow` (default) | `rewrite`. Only turn `rewrite` on after the shadow measurement
    window shows a low false-positive rate for recalled earlier turns ("você agendou?" ->
    "agendei ontem") and descriptive passives ("foi cancelada pelo organizador")."""
    value = (_sim_override() or os.getenv("EVI_ANSWER_VALIDATION") or "shadow").strip().lower()
    return value if value in MODES else "shadow"


def _claims_action(reply: str) -> list[str]:
    """Verbs/stems of completed-action claims (first person or passive), skipping
    questions, negations, conditions and expressed uncertainty."""
    found = []
    for sentence in _SENTENCES.split(reply):
        sentence = sentence.strip()
        if not sentence or sentence.endswith("?"):
            continue
        for pat in (_FIRST_PERSON, _PASSIVE, _OPENING):
            for m in pat.finditer(sentence):
                if _NOT_A_CLAIM.search(sentence[max(0, m.start() - 40) : m.start()]):
                    continue
                found.append(m.group(1).lower())
    return found


def claims_first_person(reply: str) -> bool:
    """True when the reply makes a first-person or short-opening ("Evento criado.") action claim.
    The passive voice alone ("foi enviado") may only describe data that was read: it flags but
    never qualifies for a rewrite."""
    for sentence in _SENTENCES.split(reply or ""):
        sentence = sentence.strip()
        if not sentence or sentence.endswith("?"):
            continue
        for pat in (_FIRST_PERSON, _OPENING):
            for m in pat.finditer(sentence):
                if not _NOT_A_CLAIM.search(sentence[max(0, m.start() - 40) : m.start()]):
                    return True
    return False


def _no_write_succeeded(collector: Any) -> bool:
    """No write tool ran in the turn, or every one failed (`ok is False`). A deletion that was
    only staged (preview awaiting "sim") is not a done action. Partial success -> False."""
    from services.write_guard import WRITE_TOOLS

    staged = {"delete_emails", "delete_emails_by_query"} if getattr(collector, "pending_preview", None) else set()
    writes = [t for t in collector.tools() if t["name"] in WRITE_TOOLS and t["name"] not in staged]
    return all(t["ok"] is False for t in writes)


def check(
    reply: str,
    user_message: str,
    evidence: dict[str, Iterable[str]] | None,
    write_ok: bool,
    today_anchor: dict[str, Iterable[str]] | None = None,
) -> list[Flag]:
    """Flags for `reply` (kinds only, deduplicated, stable order)."""
    flags: list[str] = []
    reply = reply or ""
    verbs = _claims_action(reply)
    if verbs and (not write_ok or any(v in _ALWAYS_UNPROVEN for v in verbs)):
        flags.append(ACTION_WITHOUT_TOOL)

    sources = _empty()
    for src in (evidence or {}, today_anchor or {}, fingerprint(user_message or "")):
        for k, v in src.items():
            sources.setdefault(k, set()).update(v)
    got = fingerprint(reply, strict_dates=True)
    if (got["dates"] | got["times"]) - (sources["dates"] | sources["times"]):
        flags.append(UNSOURCED_DATE)
    known = sources["numbers"]
    # A number is sourced when its digits sit inside a source number, or a source phone
    # inside it (country code on one side only).
    if any(n not in known and not any(n in k or (len(k) >= 8 and k in n) for k in known) for n in got["numbers"]):
        flags.append(UNSOURCED_NUMBER)
    return [Flag(k) for k in flags]


def validate_turn(
    reply: str | None,
    user_message: str,
    collector: Any,
    *,
    channel: str | None,
    is_test: bool,
) -> list[dict[str, str]] | None:
    """Run the check for a finished turn. Returns `[{kind}]` (empty = clean) or None
    when it did not run (off, test, scheduled, no reply, internal failure).
    Never raises."""
    try:
        if mode() == "off" or is_test or channel in SKIPPED_CHANNELS or not reply or collector is None:
            return None
        flags = check(reply, user_message, collector.evidence(), collector.write_ok(), today_anchor())
        return [{"kind": f.kind} for f in flags]
    except Exception as exc:
        soft_fail("answer_validation.validate_turn", exc)
        return None


def apply_validation(
    reply: str | None,
    user_message: str,
    collector: Any,
    *,
    channel: str | None,
    is_test: bool,
) -> tuple[str | None, list[dict[str, Any]] | None]:
    """`validate_turn` plus the `rewrite` mode: returns `(reply_to_use, validation)`.

    Only `action_without_tool` rewrites (to `CORRECTIVE_MESSAGE`), only in `rewrite` mode and
    never when a write tool succeeded in the turn; `unsourced_*` only mark. The stored record
    gets `rewritten: true` on the action flag. Any failure keeps the original reply. Never raises.

    Rewrite needs a first-person/short-opening claim (passive only flags) and no write tool that
    succeeded (none called, or all failed; a partial success only flags). Callers must pass the
    model's text, before any code-built addition (e.g. the delete preview), and append that
    addition to whatever comes back. Turn `rewrite` on only after the shadow window shows a low
    false-positive rate (recalled earlier turns, descriptive passives)."""
    validation = validate_turn(reply, user_message, collector, channel=channel, is_test=is_test)
    try:
        if (
            validation
            and mode() == "rewrite"
            and any(v.get("kind") == ACTION_WITHOUT_TOOL for v in validation)
            and claims_first_person(reply or "")
            and _no_write_succeeded(collector)
        ):
            validation = [
                {**v, "rewritten": True} if v.get("kind") == ACTION_WITHOUT_TOOL else v for v in validation
            ]
            return CORRECTIVE_MESSAGE, validation
    except Exception as exc:
        soft_fail("answer_validation.apply_validation", exc)
    return reply, validation
