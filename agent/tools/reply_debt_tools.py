"""Tools to list and dismiss WhatsApp reply debts (evi-reply-debts).

Both work regardless of EVI_REPLY_DEBTS_ENABLED: listing is read-only and
dismissing only writes an acknowledgement, so neither is gated by the flag.

Numbers: ``list_reply_debts`` numbers its own lines and stores them in a
``reply_debt_list`` snapshot. A number the user then gives ("dispensa 2") is resolved
against whichever numbered thing the user saw LAST — that list or today's briefing —
so «1» never means the briefing's item 1 right after a fresh list was shown.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from langchain_core.tools import tool
from services.soft_fail import soft_fail
from services.write_guard import guarded_write

LIST_SNAPSHOT = "reply_debt_list"
LIST_TTL = timedelta(hours=12)  # an older list no longer answers for "dispensa 2"
ALL_LIMIT = 200
_NAMES_SHOWN = 8


def _fmt_age(hours: float) -> str:
    if hours < 48:
        return f"{max(1, int(hours))} h"
    return f"{int(hours // 24)} d"


def _debt_names(jids: list[str]) -> list[str]:
    """Nomes legíveis (nunca JID cru) das conversas, na ordem de ``jids``."""
    from services.reply_debts import list_debts
    from services.untrusted import plain_external
    from services.ux_format import who_label

    try:
        by_jid = {d["jid"]: d.get("name") or "" for d in list_debts()}
    except Exception:  # noqa: BLE001 - the ack must not fail because the name lookup did
        by_jid = {}
    return [plain_external(who_label(by_jid.get(j) or j), 40) for j in jids]


def _ack_text(names: list[str], n: int) -> str:
    """Confirmação com os NOMES de quem foi dispensado (sempre: é o que o usuário
    confere); acima de 8, os 8 primeiros e quantos mais."""
    if n == 1:
        return f"Ok, {names[0]} não aparece mais como pendente de resposta."
    shown = names[:_NAMES_SHOWN]
    rest = n - len(shown)
    listed = ", ".join(shown[:-1]) + f" e {shown[-1]}" if not rest else ", ".join(shown) + f" e mais {rest}"
    return f"Ok, {listed} não aparecem mais como pendentes de resposta."


def _session_id() -> str | None:
    from services.turn_log import current_session_id

    sid = current_session_id()
    if sid:
        return sid
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    return f"telegram-{chat_id}" if chat_id else None


def _save_list(jids: list[str]) -> None:
    sid = _session_id()
    if not sid:
        return
    try:
        import db

        db.save_tool_snapshot(sid, LIST_SNAPSHOT, {"jids": list(jids)})
    except Exception as exc:  # noqa: BLE001 - listing must not fail because the snapshot did
        soft_fail("reply_debt_tools.save_list", exc)


def _last_list() -> list[str] | None:
    """The jids of the last ``list_reply_debts`` shown, when it is newer than any
    briefing of the session and at most LIST_TTL old; else None (numbers = briefing)."""
    sid = _session_id()
    if not sid:
        return None
    try:
        import db

        for row in db.load_tool_snapshots(sid, limit=50):
            name = row.get("tool_name")
            if name == "morning_briefing":
                return None
            if name != LIST_SNAPSHOT:
                continue
            created = datetime.fromisoformat(str(row.get("created_at")))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - created > LIST_TTL:
                return None
            return [str(j) for j in (row.get("payload") or {}).get("jids") or []]
    except Exception as exc:  # noqa: BLE001 - fall back to the briefing numbering
        soft_fail("reply_debt_tools.last_list", exc)
    return None


def _resolve_numbers(numbers: list[int]) -> tuple[list[str], list[str]]:
    """Numbers -> jids, from the last numbered list the user saw (see module doc)."""
    listed = _last_list()
    if listed is None:
        from services.briefing import resolve_briefing_items

        return resolve_briefing_items(list(numbers), kind="reply_debt")
    jids: list[str] = []
    errors: list[str] = []
    for n in numbers:
        n = int(n)
        if not 1 <= n <= len(listed):
            errors.append(f"item {n} não existe na última lista (ela vai de 1 a {len(listed)})")
        elif listed[n - 1] not in jids:
            jids.append(listed[n - 1])
    return jids, errors


@tool
def list_reply_debts() -> str:
    """List WhatsApp conversations where someone is waiting for the user's reply.
    Use for «quem está esperando resposta?», «o que eu não respondi?».
    The lines come numbered; show them with these same numbers (the user may answer
    «dispensa 2», which `dismiss_reply_debt` resolves against this list).
    """
    from services.reply_debts import list_debts
    from services.untrusted import wrap_external

    debts = list_debts()
    if not debts:
        return "Ninguém esperando sua resposta."
    _save_list([d["jid"] for d in debts])
    lines = [
        f"{i}. {d['name']} — há {_fmt_age(d['age_h'])}: {wrap_external(d['preview'], source='whatsapp')}"
        for i, d in enumerate(debts, 1)
    ]
    return "\n".join(lines)


def acknowledge_debts(jids: list[str]) -> list[str]:
    """Acknowledge the conversations and return their readable names (same code for the
    ``dismiss_reply_debt`` tool and the briefing's ✅ button)."""
    import db
    from tools.calendar_time import now_local

    names = _debt_names(jids) if jids else []
    if jids:
        db.init_db()
        now = now_local()
        for jid in jids:
            db.acknowledge(jid, now)
    return names


def _resolve_name(q: str) -> tuple[str | None, str, str]:
    """(jid, label, error) for a name, alias, phone digits or full JID."""
    from services.contact_filesystem import resolve_contact_for_query

    q = q.strip()
    if "@" in q:
        return q, q.split("@", 1)[0], ""
    resolved, err = resolve_contact_for_query(q)
    if not resolved:
        return None, "", err
    return resolved[0], resolved[1], ""


@tool
@guarded_write
def dismiss_reply_debt(
    jid_or_name: str = "",
    briefing_items: list[int] | None = None,
    names: list[str] | None = None,
    all_pending: bool = False,
) -> str:
    """Mark conversations as answered/ignored so they stop appearing as reply debts
    (until a new inbound message arrives). Use for «respondido», «ignora <contato>»,
    «dispensa todos».
    jid_or_name: one contact (name, alias, last phone digits or full JID).
    names: several contacts at once («ignora Ana e Bruno»).
    briefing_items: numbers the user refers to ('respondido 1', 'dispensa 2 e 3'), from the
    briefing OR from the list `list_reply_debts` just showed — the tool knows which one the
    user saw last. Never guess numbers; never turn «todos» into numbers.
    all_pending: true when the user asks to dismiss ALL pending replies («dispensa todos»,
    «pode dispensar todas»).
    Tell the user exactly the names this tool returns as dismissed, and any error it returns.
    """
    if all_pending:
        from services.reply_debts import list_debts

        pending = [d["jid"] for d in list_debts(limit=ALL_LIMIT)]
        if not pending:
            return "Ninguém esperando sua resposta; nada para dispensar."
        return _ack_text(acknowledge_debts(pending), len(pending))

    jids: list[str] = []
    errors: list[str] = []
    labels: dict[str, str] = {}
    if briefing_items:
        found, errs = _resolve_numbers(list(briefing_items))
        jids += [j for j in found if j not in jids]
        errors += errs
    for q in [*(names or []), jid_or_name]:
        if not (q or "").strip():
            continue
        jid, label, err = _resolve_name(q)
        if not jid:
            errors.append(err)
        elif jid not in jids:
            jids.append(jid)
            labels[jid] = label
    if not jids and not errors:
        return "Informe o contato (nome, telefone ou JID), os números ou peça para dispensar todos."
    if not jids:
        return "\n".join(errors)
    acked = acknowledge_debts(jids)
    # a contact the user named keeps the resolver's label (it may not be listed as a debt)
    shown = [labels.get(j) or n for j, n in zip(jids, acked)]
    return "\n".join([_ack_text(shown, len(jids))] + errors)
