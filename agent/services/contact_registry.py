"""Postgres-backed WhatsApp contact registry with display names and aliases."""

from __future__ import annotations

import re
from typing import Any

from services.contact_filesystem import update_contact_label


_PHONE_LIKE = re.compile(r"^[\d\s+()\-.]*$")


def _digits_only(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _normalize_aliases(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(a).strip() for a in raw if str(a).strip()]
    return []


def _paired_phone_label(jid: str) -> str:
    """Label of the phone JID paired with a ``@lid`` (empty when none/unavailable)."""
    if not jid.endswith("@lid"):
        return ""
    try:
        # Lazy imports: contact_identity pulls db, which imports back into services.
        from services.contact_identity import canonical_jid

        phone = canonical_jid(jid)
        if not phone or phone == jid:
            return ""
        from db import get_whatsapp_contact

        row = get_whatsapp_contact(phone)
        if not row:
            return ""
        display = (row.get("display_name") or "").strip()
        if display:
            return display
        # A bare number as "label" says nothing: don't let it hide the @lid's own pushName.
        label = (row.get("whatsapp_label") or "").strip()
        return "" if _PHONE_LIKE.match(label) else label
    except Exception as exc:  # noqa: BLE001
        from services.soft_fail import soft_fail

        soft_fail("contact_registry.paired_phone_label", exc)
        return ""


def effective_label(row: dict[str, Any] | None, fallback: str = "") -> str:
    if not row:
        return fallback
    display = (row.get("display_name") or "").strip()
    if display:
        return display
    # A paired @lid inherits the phone's name (SCN-NAME-04).
    paired = _paired_phone_label(str(row.get("jid") or ""))
    if paired:
        return paired
    whatsapp = (row.get("whatsapp_label") or "").strip()
    if whatsapp:
        return whatsapp
    return fallback


def searchable_names(row: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for key in ("display_name", "whatsapp_label"):
        val = (row.get(key) or "").strip()
        if val and val not in names:
            names.append(val)
    for alias in _normalize_aliases(row.get("aliases")):
        if alias not in names:
            names.append(alias)
    jid = row.get("jid") or ""
    if jid and jid not in names:
        names.append(jid)
    return names


def touch_contact(jid: str, *, whatsapp_label: str = "", phone: str = "") -> None:
    """Ensure contact exists in DB; set whatsapp_label only when still unknown."""
    if not jid:
        return
    from db import get_whatsapp_contact, init_db, upsert_whatsapp_contact

    init_db()
    existing = get_whatsapp_contact(jid)
    wl = (whatsapp_label or "").strip()
    ph = (phone or "").strip()

    if existing:
        if existing.get("whatsapp_label"):
            wl = ""
        elif wl and (existing.get("display_name") or "").strip().casefold() == wl.casefold():
            wl = ""
        if not wl and not ph:
            return

    upsert_whatsapp_contact(
        jid,
        whatsapp_label=wl or None,
        phone=ph or None,
    )


def sync_evolution_contacts(*, limit: int | None = None) -> int:
    """Upsert Evolution address book into Postgres (whatsapp_label only)."""
    from db import init_db, upsert_whatsapp_contact
    from services.evolution_discovery import fetch_evolution_contacts

    init_db()
    count = 0
    for c in fetch_evolution_contacts(limit=limit):
        jid = c.get("jid") or ""
        if not jid:
            continue
        label = (c.get("label") or "").strip()
        digits = _digits_only(jid.split("@", 1)[0])
        upsert_whatsapp_contact(
            jid,
            whatsapp_label=label or None,
            phone=digits or None,
        )
        count += 1
    return count


def non_person_refusal(jid: str) -> str:
    """Why a JID cannot take a person's name ("" when it can): only person and lid JIDs."""
    from services.phone_identity import jid_kind

    kind = jid_kind(jid)
    if kind == "group":
        return "é um grupo; nomes são só para pessoas"
    if kind == "other":
        return "não é uma conversa de pessoa (canal, status ou outro); nomes são só para pessoas"
    return ""


def assign_contact_name(
    jid: str,
    *,
    display_name: str,
    aliases: list[str] | None = None,
    whatsapp_label: str = "",
    name_source: str = "user",
) -> dict[str, Any]:
    """Set preferred display name and optional aliases for a JID (people only, never a group)."""
    refusal = non_person_refusal(jid)
    if refusal:
        raise ValueError(refusal)
    from db import get_whatsapp_contact, init_db, upsert_whatsapp_contact

    init_db()
    display_name = (display_name or "").strip()
    if not display_name:
        raise ValueError("display_name is required")

    clean_aliases = [a.strip() for a in (aliases or []) if (a or "").strip()]
    wa_label = (whatsapp_label or "").strip()
    upsert_whatsapp_contact(
        jid,
        display_name=display_name,
        aliases=clean_aliases or None,
        whatsapp_label=wa_label or None,
        name_source=name_source,
    )
    try:
        update_contact_label(jid, display_name)
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("contact_registry.assign_contact_name", exc)
    if wa_label:
        upsert_whatsapp_contact(jid, whatsapp_label=wa_label)
    return get_whatsapp_contact(jid) or {"jid": jid, "display_name": display_name}


def db_contacts_map() -> dict[str, dict[str, Any]]:
    """Bulk read of every contact row (used by collect_known_contacts, not by searches)."""
    from db import init_db, list_whatsapp_contacts_db

    init_db()
    return {row["jid"]: row for row in list_whatsapp_contacts_db(limit=20000)}


def merge_db_fields(contact: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return contact
    out = dict(contact)
    out["display_name"] = (row.get("display_name") or "").strip()
    out["whatsapp_label"] = (row.get("whatsapp_label") or "").strip()
    out["aliases"] = _normalize_aliases(row.get("aliases"))
    out["phone"] = (row.get("phone") or "").strip()
    label = effective_label(row, contact.get("label") or contact.get("jid") or "")
    out["label"] = label
    out["in_db"] = True
    return out


_PHONE_QUERY_RE = re.compile(r"^[\d\s+\-().]+$")


def search_query_terms(query: str) -> tuple[list[str], list[str], str]:
    """(folded name tokens, phone variants, partial digits) of a typed query.

    A query made only of digits/phone punctuation is a phone (BR ninth-digit variants plus a
    last-digits match) AND still a name search (a group called "Formatura 2024")."""
    from services.evolution_discovery import fold
    from services.phone_identity import normalize_phone, variants

    q = (query or "").strip()
    tokens = [t for t in fold(q).split() if len(t) >= 2]
    if len(tokens) == 1 and len(tokens[0]) < 3:
        tokens = []
    if _PHONE_QUERY_RE.match(q):
        # Only a single bare number ("2024") doubles as a name; "+55 11 8765-4321" is a phone.
        tokens = tokens if len(tokens) == 1 and tokens[0].isalnum() else []
        info = normalize_phone(q)
        return tokens, (variants(info.e164) if info.valid else []), _digits_only(q)
    return tokens, [], ""


def contact_names_folded(row: dict[str, Any]) -> list[str]:
    """Every name of a contact (display, aliases, WhatsApp label, label), folded."""
    from services.evolution_discovery import fold

    names = [row.get("display_name"), row.get("whatsapp_label"), row.get("label"),
             *_normalize_aliases(row.get("aliases"))]
    out: list[str] = []
    for n in names:
        f = fold(n or "")
        if f and f not in out:
            out.append(f)
    return out


def has_exact_name(row: dict[str, Any], query: str) -> bool:
    from services.evolution_discovery import fold

    q = fold(query)
    return bool(q) and q in contact_names_folded(row)


def _tokens_in_one_name(row: dict[str, Any], tokens: list[str]) -> bool:
    return any(all(t in name for t in tokens) for name in contact_names_folded(row))


def search_db_contacts(
    query: str, *, limit: int = 5, kinds: list[str] | None = None
) -> list[dict[str, Any]]:
    """The single contact search (SQL, ``db.search_whatsapp_contacts``): name, alias,
    WhatsApp label or phone; a whole-name match first, then person before group.

    With 2+ name tokens, all of them must sit inside ONE name of the contact ("Pedro Silva"
    must not match display "Pedro" + label "João Silva"); rows reached by phone are kept."""
    from db import init_db, search_whatsapp_contacts

    tokens, phones, partial = search_query_terms(query)
    if not (tokens or phones or partial):
        return []
    init_db()
    by_name_only = len(tokens) >= 2 and not phones and not partial
    rows = search_whatsapp_contacts(
        tokens, phones, kinds, limit * 4 if by_name_only else limit, phone_partial=partial
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        contact = merge_db_fields({"jid": row.get("jid") or ""}, row)
        if by_name_only and not _tokens_in_one_name(contact, tokens):
            continue
        contact["kind"] = row.get("kind") or ""
        contact["phone_e164"] = row.get("phone_e164") or ""
        contact["dup_of"] = row.get("dup_of") or ""
        out.append(contact)
    return out[:limit]


def format_contact_names(row: dict[str, Any] | None, fallback: str = "") -> str:
    if not row:
        return fallback
    display = (row.get("display_name") or "").strip()
    whatsapp = (row.get("whatsapp_label") or "").strip()
    if display and whatsapp and display.casefold() != whatsapp.casefold():
        return f"{display} (WhatsApp: {whatsapp})"
    return effective_label(row, fallback)
