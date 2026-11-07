"""Cold per-contact filesystem memory (Etapa 5a)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_JID_SAFE = re.compile(r"[^a-zA-Z0-9@._-]+")
_PROFILE_TEMPLATE = """# Contact memory

- **jid**: {jid}
- **label**: {label}
- **created**: {created}

Stable facts and preferences go here (manual or future LLM enrichment).
"""


def memory_enabled() -> bool:
    return bool(os.getenv("EVI_CONTACT_MEMORY_DIR", "").strip())


def memory_root() -> Path:
    raw = os.getenv("EVI_CONTACT_MEMORY_DIR", "").strip()
    if not raw:
        raise RuntimeError("EVI_CONTACT_MEMORY_DIR not set")
    return Path(raw)


def sanitize_jid(jid: str) -> str:
    cleaned = _JID_SAFE.sub("_", (jid or "unknown").strip())
    return cleaned[:120] or "unknown"


def contact_dir(jid: str) -> Path:
    """Directory of the contact; an ``@lid`` with a known alias resolves to the phone's."""
    from services.contact_identity import canonical_jid

    return memory_root() / "contacts" / sanitize_jid(canonical_jid(jid))


class NotADirectContact(ValueError):
    """ensure_contact refused a group / Channel / broadcast jid (SCN-MEM-15)."""


def is_direct_jid(jid: str) -> bool:
    """False for groups and one-way channels: they never get a contact directory."""
    from services.reply_debts import is_one_way_jid

    j = jid or ""
    return not ("@g.us" in j or is_one_way_jid(j))


def ensure_contact(jid: str, *, label: str = "") -> Path:
    """Create the contact dir. Raises NotADirectContact for groups/channels/broadcasts."""
    if not is_direct_jid(jid):
        raise NotADirectContact(jid)
    from services.contact_identity import canonical_jid

    jid = canonical_jid(jid)
    root = contact_dir(jid)
    root.mkdir(parents=True, exist_ok=True)
    (root / "summaries").mkdir(exist_ok=True)
    profile = root / "profile.md"
    if not profile.exists():
        profile.write_text(
            _PROFILE_TEMPLATE.format(
                jid=jid,
                label=label or jid,
                created=datetime.now(timezone.utc).isoformat(),
            ),
            encoding="utf-8",
        )
    timeline = root / "timeline.jsonl"
    if not timeline.exists():
        timeline.touch()
    try:
        from services.contact_registry import touch_contact

        touch_contact(jid, whatsapp_label=label or "")
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_filesystem.ensure_contact", exc)
    return root


def append_timeline(
    jid: str,
    *,
    source_id: str,
    text_preview: str,
    commitment_id: int | None = None,
    label: str = "",
    ts: str | None = None,
    backfill: bool = False,
) -> bool:
    if not memory_enabled() or not jid or not is_direct_jid(jid):
        return False
    ensure_contact(jid, label=label)
    entry: dict[str, Any] = {
        "ts": ts or datetime.now(timezone.utc).isoformat(),
        "source_id": source_id,
        "text_preview": (text_preview or "")[:500],
    }
    if commitment_id is not None:
        entry["commitment_id"] = commitment_id
    if backfill:
        entry["backfill"] = True
    path = contact_dir(jid) / "timeline.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return True


def timeline_source_ids(jid: str) -> set[str]:
    if not memory_enabled() or not jid:
        return set()
    path = contact_dir(jid) / "timeline.jsonl"
    if not path.is_file():
        return set()
    ids: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        sid = row.get("source_id")
        if sid:
            ids.add(str(sid))
    return ids


def ingest_commitment(
    *,
    jid: str,
    source_id: str,
    title: str,
    raw_text: str,
    commitment_id: int,
    label: str = "",
) -> bool:
    """Write timeline entry after a commitment is queued."""
    preview = f"{title}: {(raw_text or '')[:200]}".strip()
    return append_timeline(
        jid,
        source_id=source_id,
        text_preview=preview,
        commitment_id=commitment_id,
        label=label,
    )


def list_contact_dirs() -> list[Path]:
    if not memory_enabled():
        return []
    base = memory_root() / "contacts"
    if not base.is_dir():
        return []
    # ``*.merged-<ts>`` are @lid dirs set aside by contact-identity-migrate.
    return sorted(p for p in base.iterdir() if p.is_dir() and ".merged-" not in p.name)


def reading_blocked(jid: str) -> bool:
    """True when the contact policy stops reading this contact (ingest=False).

    Stored history stays on disk but never reaches an LLM until the policy is lifted."""
    from services import contact_policy

    return bool(jid) and not contact_policy.ingest_allowed(jid)


def read_timeline_tail(jid: str, limit: int = 5) -> list[dict[str, Any]]:
    """Last N timeline entries for LLM extract context (empty for a blocked contact)."""
    if reading_blocked(jid):
        return []
    return read_timeline_tail_raw(jid, limit)


def read_timeline_tail_raw(jid: str, limit: int = 5) -> list[dict[str, Any]]:
    """Policy-blind variant for internal maintenance (merge, purge); never feed an LLM."""
    if not memory_enabled() or not jid:
        return []
    path = contact_dir(jid) / "timeline.jsonl"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    entries: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def read_timeline_since(jid: str, *, days: int = 30, limit: int = 100) -> list[dict[str, Any]]:
    """Timeline entries from the last N days (newest last; empty for a blocked contact)."""
    if reading_blocked(jid):
        return []
    return read_timeline_since_raw(jid, days=days, limit=limit)


def read_timeline_since_raw(jid: str, *, days: int = 30, limit: int = 100) -> list[dict[str, Any]]:
    """Policy-blind variant for internal maintenance; never feed an LLM."""
    if not memory_enabled() or not jid or days < 1:
        return []
    from datetime import datetime, timedelta, timezone

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    path = contact_dir(jid) / "timeline.jsonl"
    if not path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts_raw = row.get("ts") or ""
        try:
            ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if ts >= cutoff:
            entries.append(row)
    return entries[-limit:]


def read_summaries_since(jid: str, *, days: int = 30) -> list[tuple[str, str]]:
    """Daily summary files (date, content) within the last N days."""
    if not memory_enabled() or not jid or days < 1 or reading_blocked(jid):
        return []
    from datetime import date, datetime, timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(os.getenv("EVI_TIMEZONE", "America/Sao_Paulo"))
    today = datetime.now(tz).date()
    cutoff = today - timedelta(days=days)
    summaries_dir = contact_dir(jid) / "summaries"
    if not summaries_dir.is_dir():
        return []
    out: list[tuple[str, str]] = []
    for path in sorted(summaries_dir.glob("*.md")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day >= cutoff:
            out.append((path.stem, path.read_text(encoding="utf-8").strip()[:3000]))
    return out


def append_profile_section(jid: str, *, heading: str, body: str, label: str = "") -> bool:
    """Replace or append a markdown section under heading in profile.md."""
    if not memory_enabled() or not jid or not body.strip() or not is_direct_jid(jid):
        return False
    ensure_contact(jid, label=label)
    profile = contact_dir(jid) / "profile.md"
    existing = profile.read_text(encoding="utf-8") if profile.is_file() else ""
    marker = f"## {heading}"
    block = f"{marker}\n\n{body.strip()}\n"
    if marker in existing:
        before, _, after = existing.partition(marker)
        after_body = after.split("\n## ", 1)
        tail = f"\n## {after_body[1]}" if len(after_body) > 1 and after_body[1] else ""
        existing = before.rstrip() + "\n\n" + block + tail
    else:
        existing = (existing.rstrip() + "\n\n" + block) if existing.strip() else block
    profile.write_text(existing.strip() + "\n", encoding="utf-8")
    return True


def update_contact_label(jid: str, label: str) -> bool:
    """Update the label field in profile.md."""
    if not memory_enabled() or not jid or not label.strip() or not is_direct_jid(jid):
        return False
    ensure_contact(jid, label=label)
    profile = contact_dir(jid) / "profile.md"
    if not profile.is_file():
        return False
    lines = profile.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    replaced = False
    for line in lines:
        if line.strip().lower().startswith("- **label**:"):
            out.append(f"- **label**: {label.strip()}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.insert(3, f"- **label**: {label.strip()}")
    profile.write_text("\n".join(out).strip() + "\n", encoding="utf-8")
    return True


def read_profile_excerpt(jid: str, max_chars: int = 800) -> str:
    if not memory_enabled() or not jid or reading_blocked(jid):
        return ""
    profile = contact_dir(jid) / "profile.md"
    if not profile.is_file():
        return ""
    return profile.read_text(encoding="utf-8").strip()[:max_chars]


_SYNTHESIS_HEADING = re.compile(r"^##\s*Síntese\s*\((\d{4}-\d{2}-\d{2})")


def last_synthesis_date(jid: str) -> str:
    """Date of the newest `## Síntese (YYYY-MM-DD, …)` heading, or "".

    Callers compare this to a timeline timestamp as an ISO date. Comparing
    against the raw heading text is always true (`'2' > '#'`), which is what
    made the heartbeat flag every contact.
    """
    if not memory_enabled() or not jid:
        return ""
    profile = contact_dir(jid) / "profile.md"
    if not profile.is_file():
        return ""
    newest = ""
    try:
        for line in profile.read_text(encoding="utf-8").splitlines():
            m = _SYNTHESIS_HEADING.match(line.strip())
            if m and m.group(1) > newest:
                newest = m.group(1)
    except OSError:
        return ""
    return newest


def _digits_only(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def phone_to_jid(phone: str) -> str:
    """Build a WhatsApp JID from a phone number (digits only + @s.whatsapp.net)."""
    digits = _digits_only(phone)
    if len(digits) < 8:
        return ""
    return f"{digits}@s.whatsapp.net"


def _parse_profile(path: Path) -> tuple[str, str]:
    """Return (jid, label) from profile.md; fall back to directory name."""
    jid = path.parent.name
    label = ""
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("- **jid**:"):
                jid = stripped.split(":", 1)[1].strip()
            elif stripped.lower().startswith("- **label**:"):
                label = stripped.split(":", 1)[1].strip()
    return jid, label or jid


def _fold(text: str) -> str:
    from services.evolution_discovery import fold

    return fold(text)


def _name_matches(label: str, query: str) -> bool:
    from services.evolution_discovery import name_query_matches

    return name_query_matches(label, query)


def _jid_matches_digits(jid: str, query_digits: str) -> bool:
    if not query_digits or len(query_digits) < 8:
        return False
    jid_digits = _digits_only(jid.split("@", 1)[0])
    return query_digits in jid_digits or jid_digits.endswith(query_digits)


def collect_known_contacts(*, local_only: bool = False) -> list[dict[str, Any]]:
    """Merge DB, filesystem, Postgres commitments and Evolution contacts.

    ``local_only`` skips the Evolution fetch (and its label write-back): read-only."""
    by_jid: dict[str, dict[str, Any]] = {}

    try:
        from services.contact_registry import db_contacts_map, merge_db_fields

        for jid, row in db_contacts_map().items():
            by_jid[jid] = merge_db_fields(
                {
                    "jid": jid,
                    "label": row.get("display_name") or row.get("whatsapp_label") or jid,
                    "timeline_entries": 0,
                    "has_profile": False,
                    "commitment_count": 0,
                },
                row,
            )
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_filesystem.collect_known_contacts.registry_rows", exc)

    if memory_enabled():
        for path in list_contact_dirs():
            profile = path / "profile.md"
            jid, label = _parse_profile(profile)
            timeline = path / "timeline.jsonl"
            entries = 0
            if timeline.is_file() and not local_only:
                entries = sum(1 for ln in timeline.read_text(encoding="utf-8").splitlines() if ln.strip())
            existing = by_jid.get(jid)
            if existing:
                existing["timeline_entries"] = entries
                existing["has_profile"] = profile.is_file()
                if label and not existing.get("display_name"):
                    existing["label"] = label
            else:
                by_jid[jid] = {
                    "jid": jid,
                    "label": label,
                    "timeline_entries": entries,
                    "has_profile": profile.is_file(),
                }

    try:
        from db import init_db, list_whatsapp_contact_sources

        init_db()
        for row in list_whatsapp_contact_sources(limit=100):
            jid = (row.get("source_chat") or "").strip()
            if not jid:
                continue
            label = (row.get("source_label") or "").strip()
            existing = by_jid.get(jid)
            if existing:
                if label and not existing.get("whatsapp_label"):
                    existing["whatsapp_label"] = label
                if label and (not existing.get("label") or existing["label"] == jid):
                    if not existing.get("display_name"):
                        existing["label"] = label
                existing["commitment_count"] = row.get("commitment_count", 0)
            else:
                by_jid[jid] = {
                    "jid": jid,
                    "label": label or jid,
                    "whatsapp_label": label,
                    "timeline_entries": 0,
                    "has_profile": False,
                    "commitment_count": row.get("commitment_count", 0),
                }
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_filesystem.collect_known_contacts.commitment_sources", exc)

    try:
        if local_only:
            return sorted(by_jid.values(), key=lambda c: (c.get("label") or c["jid"]).casefold())
        from db import bulk_touch_whatsapp_labels, init_db
        from services.contact_registry import db_contacts_map, merge_db_fields
        from services.evolution_discovery import fetch_evolution_contacts

        evolution = fetch_evolution_contacts()
        init_db()
        bulk_touch_whatsapp_labels([(c["jid"], c.get("label") or "") for c in evolution])
        db_rows = db_contacts_map()
        for c in evolution:
            jid = c["jid"]
            label = c.get("label") or jid
            row = db_rows.get(jid)
            existing = by_jid.get(jid)
            if existing:
                merged = merge_db_fields(existing, row)
                by_jid[jid] = merged
                if label and not merged.get("whatsapp_label"):
                    merged["whatsapp_label"] = label
                merged["from_evolution"] = True
            else:
                base = {
                    "jid": jid,
                    "label": label,
                    "whatsapp_label": label,
                    "timeline_entries": 0,
                    "has_profile": False,
                    "commitment_count": 0,
                    "from_evolution": True,
                }
                by_jid[jid] = merge_db_fields(base, row)
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_filesystem.collect_known_contacts.merge", exc)

    return sorted(by_jid.values(), key=lambda c: (c.get("label") or c["jid"]).casefold())


def narrow_matches(matches: list[dict[str, Any]], q: str) -> list[dict[str, Any]]:
    """Pessoa vence grupo; entre pessoas, o único nome exato vence os parciais."""
    if len(matches) > 1:
        direct = [c for c in matches if not (c.get("jid") or "").endswith("@g.us")]
        if direct:
            matches = direct
        if len(matches) > 1:
            exact = [c for c in matches if _fold(c.get("label") or "") == _fold(q)]
            if len(exact) == 1:
                matches = exact
    return matches


def resolve_contact_for_query(
    query: str, *, local_only: bool = False
) -> tuple[tuple[str, str], str] | tuple[None, str]:
    """Resolve (jid, label) from name, phone or known contact. Never requires raw JID from user.

    ``local_only``: SQL/filesystem only — no Evolution, no ``ensure_contact``, and a typed
    number that belongs to no known contact is "not found" (nothing is created)."""
    q = (query or "").strip()
    if not q:
        return None, "Informe o nome ou telefone do contato."
    matches = search_contacts(q, limit=5, local_only=local_only)
    matches = narrow_matches(matches, q)
    if len(matches) > 1:
        names = ", ".join(c.get("label") or "?" for c in matches)
        return None, f"Vários contatos correspondem a «{q}»: {names}. Seja mais específico."
    if len(matches) == 1:
        c = matches[0]
        return (c["jid"], c.get("label") or q), ""
    if local_only:
        return None, f"Nenhum contato conhecido para «{q}»."
    try:
        from services.evolution_discovery import search_evolution_contacts

        evo = search_evolution_contacts(q, limit=1)
        if len(evo) == 1:
            c = evo[0]
            ensure_contact(c["jid"], label=c.get("label") or q)
            return (c["jid"], c.get("label") or q), ""
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_filesystem.resolve_contact_for_query", exc)
    jid = phone_to_jid(q)
    if jid:
        return (jid, q), ""
    return None, (
        f"Nenhum contato encontrado para «{q}». "
        "Use list_whatsapp_contacts ou informe o telefone com DDD."
    )


def search_contacts(
    query: str, *, limit: int = 5, kinds: list[str] | None = None, local_only: bool = False
) -> list[dict[str, Any]]:
    """Find contacts by display name, alias, WhatsApp profile name or phone.

    First the single SQL search (``contact_registry.search_db_contacts``: whole-name match,
    then person before group). When SQL already holds a whole-name match (or the query is a
    number with a hit) that is the answer. Otherwise the old scan of
    ``collect_known_contacts`` (filesystem directories, commitment sources, Evolution) also
    runs and is merged in (dedupe by JID, whole-name match first), so an exact "Ana" that
    only lives outside the DB is not hidden by "Ana Paula" in the DB.

    ``local_only``: never reaches Evolution (no fetch, no label write-back, no fallback)."""
    q = (query or "").strip()
    if not q:
        return []
    db_hits: list[dict[str, Any]] = []
    try:
        from services.contact_registry import has_exact_name, search_db_contacts, search_query_terms

        db_hits = search_db_contacts(q, limit=limit, kinds=kinds)
        _tokens, phones, partial = search_query_terms(q)
        if db_hits and (
            any(has_exact_name(c, q) for c in db_hits) or ((phones or partial) and not _tokens)
        ):
            return db_hits
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_filesystem.search_contacts", exc)
    scan = _scan_known_contacts(q, limit, local_only=local_only)
    if kinds:
        from services.phone_identity import jid_kind

        scan = [c for c in scan if jid_kind(c.get("jid")) in kinds]
    if db_hits:
        seen = {c.get("jid") for c in db_hits}
        merged = db_hits + [c for c in scan if c.get("jid") not in seen]
        try:
            from services.contact_registry import has_exact_name

            merged.sort(key=lambda c: not has_exact_name(c, q))  # stable: exact first
        except Exception:
            pass
        return merged[:limit]
    if scan or kinds or local_only:
        return scan
    return _evolution_fallback(q, limit)


def _scan_known_contacts(q: str, limit: int, *, local_only: bool = False) -> list[dict[str, Any]]:
    contacts = collect_known_contacts(local_only=True) if local_only else collect_known_contacts()
    digits = _digits_only(q)
    jid_guess = phone_to_jid(q) if digits else ""

    scored: list[tuple[int, dict[str, Any]]] = []
    for c in contacts:
        label = c.get("label") or ""
        jid = c.get("jid") or ""
        score = 0
        if _fold(label) == _fold(q):
            score = 100
        elif _name_matches(label, q):
            score = 80
        elif jid_guess and jid == jid_guess:
            score = 90
        elif digits and _jid_matches_digits(jid, digits):
            score = 70
        if not score:
            for alias in c.get("aliases") or []:
                if _name_matches(alias, q):
                    score = max(score, 88)
                    break
            whatsapp_label = c.get("whatsapp_label") or ""
            if whatsapp_label and _name_matches(whatsapp_label, q):
                score = max(score, 75)
        if score:
            scored.append((score, c))

    # Mesmo score: chat direto antes de grupo (quem procura "Lígia" quer a pessoa).
    scored.sort(
        key=lambda x: (
            -x[0],
            (x[1].get("jid") or "").endswith("@g.us"),
            (x[1].get("label") or "").casefold(),
        )
    )
    seen_jids: set[str] = set()
    out: list[dict[str, Any]] = []
    for _, c in scored:
        jid = c.get("jid") or ""
        if jid in seen_jids:
            continue
        seen_jids.add(jid)
        out.append(c)
        if len(out) >= limit:
            break
    return out


def _evolution_fallback(q: str, limit: int) -> list[dict[str, Any]]:
    try:
        from services.evolution_discovery import search_evolution_contacts

        evo = search_evolution_contacts(q, limit=limit)
        return [
            {
                **c,
                "timeline_entries": 0,
                "commitment_count": 0,
                "from_evolution": True,
            }
            for c in evo
        ]
    except Exception:
        return []
