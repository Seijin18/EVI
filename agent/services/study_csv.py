"""Class-schedule CSV parser (pure: stdlib only, no I/O, never raises on bad input).

Columns: disciplina;data;inicio;fim;descricao;tipo;local;curso (``;`` ``,`` or tab, headers
with or without accents). One row per class. Errors are per row and numbered by the line of
the file, so the report can say "linha 7: fim antes do início".
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

MAX_ROWS = 2000
MAX_BYTES = 1_000_000
MAX_DESC = 200
KINDS = ("aula", "prova", "entrega", "seminario", "sem_aula")
COURSES = ("graduacao", "mestrado")
_NEEDS_TIME = ("aula", "prova")
_KNOWN = {"disciplina", "data", "inicio", "fim", "descricao", "tipo", "local", "curso"}
_DELIMS = (";", ",", "\t")
_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


@dataclass(frozen=True)
class StudyRow:
    line: int
    key: str
    discipline: str
    date: date
    start: str  # "HH:MM" or ""
    end: str
    kind: str
    description: str
    location: str
    course: str  # "" when the column is absent


@dataclass
class ParseResult:
    rows: list[StudyRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    delimiter: str = ";"


def fold(text: str) -> str:
    """Lowercase, accent-free, single-spaced (for headers, keys and matching)."""
    d = unicodedata.normalize("NFD", text or "")
    d = "".join(c for c in d if unicodedata.category(c) != "Mn")
    return " ".join(d.casefold().split())


def normalize_discipline(name: str) -> str:
    """Strip + collapse whitespace; accents and case are preserved."""
    return " ".join(_CTRL.sub(" ", name or "").split())


def clean_text(text: str, limit: int = MAX_DESC) -> str:
    """One line, no control characters, at most ``limit`` chars."""
    return " ".join(_CTRL.sub(" ", text or "").split())[:limit]


def session_key(discipline: str, day: date, start: str, kind: str = "aula") -> str:
    """Stable id of a class: sha1(discipline, date, start)[:16]; ignores case and accents.
    A ``sem_aula`` marker has its own key space, so "sem_aula 08:00" and "aula 08:00" of the
    same discipline and day are two rows, not a duplicate."""
    base = f"{fold(normalize_discipline(discipline))}|{day.isoformat()}|{start}"
    if kind == "sem_aula":
        base += "|sem_aula"
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def _parse_date(raw: str) -> date | None:
    raw = raw.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(raw: str) -> str | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", raw.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def _detect(header: str) -> str:
    counts = {d: header.count(d) for d in _DELIMS}
    best = max(_DELIMS, key=lambda d: counts[d])
    return best if counts[best] else ";"


def _decode(raw: bytes | str) -> str:
    if isinstance(raw, str):
        return raw.lstrip("﻿")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse(raw: bytes | str) -> ParseResult:
    out = ParseResult()
    size = len(raw.encode("utf-8")) if isinstance(raw, str) else len(raw)
    if size > MAX_BYTES:
        out.errors.append(f"arquivo grande demais ({size // 1024} KB; máximo {MAX_BYTES // 1000} KB)")
        return out
    text = _decode(raw).replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    first = next((ln for ln in lines if ln.strip()), "")
    if not first:
        out.errors.append("arquivo vazio")
        return out
    out.delimiter = _detect(first)
    # physical line of each record start (quoted fields may span lines; tracked via the reader)
    reader = csv.reader(io.StringIO(text), delimiter=out.delimiter)
    numbered: list[tuple[int, list[str]]] = []
    prev = 0
    try:
        for rec in reader:
            numbered.append((prev + 1, rec))
            prev = reader.line_num
    except csv.Error as exc:
        out.errors.append(f"CSV malformado: {exc}")
        return out
    numbered = [(n, r) for n, r in numbered if any(c.strip() for c in r)]
    header = [fold(c) for c in numbered[0][1]]
    for need in ("disciplina", "data"):
        if need not in header:
            out.errors.append(f"cabeçalho sem a coluna obrigatória '{need}'")
    if out.errors:
        return out
    extra = [c for c in header if c and c not in _KNOWN]
    if extra:
        out.warnings.append("colunas ignoradas: " + ", ".join(extra))
    body = numbered[1:]
    if len(body) > MAX_ROWS:
        out.errors.append(f"linhas demais ({len(body)}; máximo {MAX_ROWS})")
        return out
    col = {name: i for i, name in enumerate(header)}

    def cell(rec: list[str], name: str) -> str:
        i = col.get(name)
        return rec[i].strip() if i is not None and i < len(rec) else ""

    seen: dict[str, int] = {}
    for line, rec in body:
        problems: list[str] = []
        disc = normalize_discipline(cell(rec, "disciplina"))
        if not disc:
            problems.append("disciplina vazia")
        day = _parse_date(cell(rec, "data"))
        if day is None:
            problems.append(f"data inválida '{clean_text(cell(rec, 'data'), 20)}' (use DD/MM/AAAA ou AAAA-MM-DD)")
        kind = fold(cell(rec, "tipo")) or "aula"
        if kind == "sem aula":
            kind = "sem_aula"
        if kind not in KINDS:
            problems.append(f"tipo desconhecido '{clean_text(cell(rec, 'tipo'), 20)}' (use {', '.join(KINDS)})")
        start = end = ""
        for name in ("inicio", "fim"):
            raw_t = cell(rec, name)
            parsed = ""
            if raw_t:
                p = _parse_time(raw_t)
                if p is None:
                    problems.append(f"hora de {'início' if name == 'inicio' else 'fim'} inválida '{clean_text(raw_t, 10)}' (use HH:MM)")
                else:
                    parsed = p
            if name == "inicio":
                start = parsed
            else:
                end = parsed
        if kind in _NEEDS_TIME and not problems:
            if not start or not end:
                problems.append(f"{kind} precisa de início e fim")
        if start and end and end <= start:
            problems.append("fim antes do início" if end < start else "fim igual ao início")
        course = fold(cell(rec, "curso"))
        if course and course not in COURSES:
            problems.append(f"curso desconhecido '{clean_text(cell(rec, 'curso'), 20)}' (use {', '.join(COURSES)})")
        key = ""
        if not problems:
            key = session_key(disc, day, start, kind)  # type: ignore[arg-type]
            if key in seen:
                problems.append(f"duplicada da linha {seen[key]} (mesma disciplina, data e início)")
        if problems:
            out.errors.append(f"linha {line}: " + "; ".join(problems))
            continue
        seen[key] = line
        out.rows.append(
            StudyRow(
                line=line, key=key, discipline=disc, date=day,  # type: ignore[arg-type]
                start=start, end=end, kind=kind,
                description=clean_text(cell(rec, "descricao")),
                location=clean_text(cell(rec, "local"), 100),
                course=course,
            )
        )
    classes = {(r.discipline, r.date) for r in out.rows if r.kind != "sem_aula"}
    for r in out.rows:
        if r.kind == "sem_aula" and (r.discipline, r.date) not in classes:
            out.warnings.append(f"linha {r.line}: sem_aula sem aula correspondente em {r.date.strftime('%d/%m/%Y')}")
    return out


_MODEL_ROWS = (
    "disciplina;data;inicio;fim;descricao;tipo;local;curso",
    "Metodologia;10/03/2026;19:00;21:00;Revisão bibliográfica;aula;Sala 204;mestrado",
    "Metodologia;17/03/2026;19:00;21:00;Projeto de pesquisa;aula;Sala 204;mestrado",
    "Metodologia;24/03/2026;19:00;21:00;Seminário de artigos;aula;Sala 204;mestrado",
    "Metodologia;24/03/2026;;;;sem_aula;;mestrado",
    "Estatística;27/11/2026;08:00;10:00;P1;prova;Bloco B;graduacao",
    "Estatística;04/12/2026;23:59;;Lista 3;entrega;;graduacao",
)


def modelo_csv() -> str:
    """Example schedule (``;`` delimited, ends with a newline)."""
    return "\n".join(_MODEL_ROWS) + "\n"
