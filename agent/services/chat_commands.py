"""Slash commands for control chat / Telegram — no LLM."""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Callable

CompactFn = Callable[[], None]


def _status_text() -> str:
    from services.health import run_health_checks

    checks = run_health_checks(graph_ready=True)
    llm = os.getenv("EVI_LLM_PROVIDER", "ollama")
    embed = os.getenv("EVI_EMBED_PROVIDER", "ollama")
    pending = 0
    try:
        from db import count_unnotified_pending, init_db

        init_db()
        pending = count_unnotified_pending()
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("chat_commands._status_text", exc)
    mem = "on" if os.getenv("EVI_CONTACT_MEMORY_DIR", "").strip() else "off"
    hb = "on" if os.getenv("EVI_HEARTBEAT_ENABLED", "").lower() in ("1", "true", "yes") else "off"
    ok = checks.get("ok", False)
    lines = [
        "EVI status",
        f"- health: {'ok' if ok else 'degraded'}",
        f"- LLM: {llm} | embed: {embed}",
        f"- contact memory: {mem}",
        f"- heartbeat: {hb}",
        f"- pending unnotified: {pending}",
    ]
    return "\n".join(lines)


def _memoria_text() -> str:
    from services.contact_memory_audit import format_memory_audit

    return format_memory_audit()


def _feedback_reply(session_id: str, feedback: str, note: str | None) -> str:
    """Attach /bom or /ruim feedback to the session's latest non-command turn."""
    turn_id = None
    try:
        from db import init_db, set_turn_feedback

        init_db()
        turn_id = set_turn_feedback(session_id, feedback, note)
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("chat_commands._feedback_reply", exc)
    if turn_id is None:
        return "Não encontrei um pedido anterior para avaliar."
    if feedback == "bom":
        return "Anotado 👍 — obrigado pelo retorno."
    suffix = f" ({note})" if note else ""
    return f"Anotado: vou usar isso para melhorar.{suffix}"


_HELP_QUESTIONS = {
    "o que voce pode fazer",
    "o que vc pode fazer",
    "o que voce sabe fazer",
    "o que vc sabe fazer",
}


def _is_help_question(text: str) -> bool:
    folded = unicodedata.normalize("NFD", text.lower())
    folded = "".join(c for c in folded if unicodedata.category(c) != "Mn")
    folded = re.sub(r"[^a-z0-9 ]+", " ", folded)
    return " ".join(folded.split()) in _HELP_QUESTIONS


def try_chat_command(
    text: str,
    *,
    session_id: str,
    on_compact: CompactFn | None = None,
    on_reset: Callable[[], None] | None = None,
) -> str | None:
    """Return reply text if message is a slash command, else None."""
    raw = (text or "").strip()
    if _is_help_question(raw):
        from services.help_text import build_help

        return build_help()
    if not raw.startswith("/"):
        return None
    cmd = raw.split()[0].lower()
    if cmd in ("/ajuda", "/help"):
        from services.help_text import build_help

        return build_help()
    if cmd in ("/status", "/estado"):
        return _status_text()
    if cmd in ("/reset", "/new"):
        if on_reset:
            on_reset()
        return "Sessão reiniciada (memória curta limpa)."
    if cmd in ("/compact", "/compactar"):
        if on_compact:
            on_compact()
        return "Memória compactada (flush + trim aplicado)."
    if cmd in ("/bom", "/ruim"):
        note = raw[len(cmd):].strip() or None
        return _feedback_reply(session_id, cmd[1:], note)
    if cmd in ("/memoria", "/memory"):
        return _memoria_text()
    return None


# --- Contact-policy commands (deterministic, no LLM) -------------------------------------
# Anchored at the start of the message: a long sentence that merely contains "para de ler"
# is not a command. The caller must only use this for the owner's own typed text.

_PRE = r"^(?:por\s+favor[,\s]+)?"
_PREP = r"(?:para|pra|pro)"
_ART = r"(?:(?:o|a|os|as|do|da|dos|das|de)\s+)?"
_PEOPLE = r"(?:(?:a\s+conversa|as\s+conversas|as\s+mensagens|a\s+mensagem)\s+(?:com|de|do|da)\s+|com\s+|de\s+)?"
_POLICY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"{_PRE}para\s+de\s+ler\b\s*{_PEOPLE}{_ART}(?P<t>.*)$"), "ingest_off"),
    (re.compile(rf"{_PRE}volta\s+a\s+ler\b\s*{_PEOPLE}{_ART}(?P<t>.*)$"), "ingest_on"),
    (re.compile(rf"{_PRE}pode\s+enviar\s+(?:mensagem(?:ns)?\s+)?{_PREP}\s+(?:o\s+)?grupo\b\s*(?P<t>.*)$"), "group_send_on"),
    (re.compile(rf"{_PRE}nao\s+envia\s+(?:mensagem(?:ns)?\s+)?{_PREP}\s+{_ART}(?P<t>.*)$"), "send_off"),
    (re.compile(rf"{_PRE}pode\s+enviar\s+(?:mensagem(?:ns)?\s+)?{_PREP}\s+{_ART}(?P<t>.*)$"), "send_on"),
    (re.compile(rf"{_PRE}libera\s+o\s+grupo\b\s*(?P<t>.*)$"), "group_on"),
    (re.compile(rf"{_PRE}bloqueia\s+o\s+grupo\b\s*(?P<t>.*)$"), "group_off"),
]
# Unambiguous openings: an unresolved target gets "não achei". send_* phrases are common in
# ordinary chat ("pode enviar para mim o resumo"), so an unresolved target falls through to the LLM.
_STRICT = {"ingest_off", "ingest_on", "group_on", "group_off"}
_TARGET_MAX_CHARS = 60
_TARGET_MAX_WORDS = 6
_SEND_MAX_WORDS = 3
_NOT_A_TARGET = {
    "mim", "me", "ele", "ela", "eles", "elas", "isso", "isto", "aquilo", "aquele", "aquela",
    "esse", "essa", "este", "esta", "voce", "vc", "nos", "resumo", "lista", "mensagem",
    "mensagens", "email", "e-mail", "arquivo", "relatorio", "documento", "ainda", "agora",
    "tudo", "nada", "algo", "alguem", "ninguem",
}
ASK_WHO = "De quem?"
_PRIVACY_MAX_CHARS = 3500
_DUP_CMD = re.compile(r"^/?contatos(?:@\w+)? duplicados$")


def parse_policy_command(text: str) -> tuple[str, str] | None:
    """(action, raw target) when ``text`` is a policy command, else None. The target may be
    empty only for the strict openers ("para de ler")."""
    from services.evolution_discovery import fold

    folded = " ".join(fold(text or "").split())
    folded = folded.rstrip(".!")
    for pat, action in _POLICY_PATTERNS:
        m = pat.match(folded)
        if not m:
            continue
        target = m.group("t").strip()
        words = target.split()
        limit = _TARGET_MAX_WORDS if action in _STRICT else _SEND_MAX_WORDS
        if len(target) > _TARGET_MAX_CHARS or len(words) > limit:
            return None
        if re.search(r"[,;?!]", target):
            return None
        if words and words[0] in _NOT_A_TARGET:
            return None
        if not words and action not in _STRICT:
            return None
        return action, target
    return None


def _privacy_text() -> str:
    from services import contact_policy

    rows = contact_policy.list_restricted()
    legacy = not contact_policy._skip_groups()
    contacts = [r for r in rows if r.get("kind") != "group"]
    groups = [r for r in rows if r.get("kind") == "group" and (bool(r.get("ingest")) != legacy)]

    def label(r: dict) -> str:
        return contact_policy._display({"jid": r["jid"], "label": r.get("label") or "", "kind": r.get("kind")})

    items: list[str] = []
    if contacts:
        items.append("Contatos com restrição:")
        for r in contacts:
            flags = []
            if not r.get("ingest"):
                flags.append("não leio")
            if not r.get("send"):
                flags.append("não envio")
            items.append(f"- {label(r)}: {', '.join(flags)}")
    if legacy:
        items.append("Todos os grupos liberados (modo legado)." + (" Bloqueados:" if groups else ""))
        items.extend(f"- {label(r)}" for r in groups)
    elif groups:
        items.append("Grupos liberados:")
        items.extend(f"- {label(r)}" + ("" if r.get("send") else " (só leitura)") for r in groups)
    if not items:
        return "Nenhum contato com leitura ou envio bloqueado e nenhum grupo liberado."
    out = ["Privacidade"]
    size = len(out[0])
    for i, line in enumerate(items):
        if size + len(line) + 1 > _PRIVACY_MAX_CHARS:
            rest = sum(1 for x in items[i:] if x.startswith("- "))
            out.append(f"… e mais {rest}")
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


_GRADE_MODEL = re.compile(r"^/grade(?:@\w+)? modelo$")
_GRADE_HELP = re.compile(r"^/grade(?:@\w+)?$")


_ESTUDOS = re.compile(r"^/estudos(?:@\w+)?$")
_ESTUDOS_MAX_CHARS = 3500
_ESTUDOS_EMPTY = "Nenhuma grade importada; envie um .csv (/grade modelo)"


def _estudos_text() -> str:
    """``/estudos``: per discipline the next 3 sessions, material count and what is not indexed
    yet. Plain text from the local DB, no LLM; user-typed names are cleaned to one line."""
    import db
    from services.study import sanitize_name
    from tools.calendar_time import now_local

    today = now_local().date()
    try:
        sessions = [s for s in db.list_study_sessions(statuses=["published", "draft"])
                    if s.get("kind") != "sem_aula"]
        material = db.list_study_material()
    except Exception:
        return "Não consegui ler a grade agora. Tente de novo em instantes."
    if not sessions:
        return _ESTUDOS_EMPTY
    with_material = {m.get("session_key") for m in material if m.get("session_key")}
    by_disc: dict[str, dict] = {}
    for s in sessions:
        disc = sanitize_name(s.get("discipline", "")) or "(sem nome)"
        d = by_disc.setdefault(disc, {"next": [], "past_empty": 0})
        if s["date"] >= today:
            d["next"].append(s)
        elif s.get("kind") == "aula" and s["key"] not in with_material:
            d["past_empty"] += 1
    mat_count: dict[str, list[int]] = {}
    for m in material:
        disc = sanitize_name(m.get("discipline") or "") or "(sem nome)"
        c = mat_count.setdefault(disc, [0, 0])
        c[0] += 1
        if m.get("indexed") in ("sem_indice", "pendente"):
            c[1] += 1
    blocks = []
    for disc in sorted(by_disc, key=str.casefold):
        d = by_disc[disc]
        total, unindexed = mat_count.get(disc, [0, 0])
        lines = [disc]
        for s in d["next"][:3]:
            when = str(s["start_time"])[:5] if s.get("start_time") else "dia todo"
            lines.append(f"  {s['date'].strftime('%d/%m')} {when} {sanitize_name(s.get('kind', ''), 12)}")
        if not d["next"]:
            lines.append("  sem próximas sessões")
        info = f"  {total} {'material' if total == 1 else 'materiais'}"
        if unindexed:
            info += f" · {unindexed} pendente{'s' if unindexed != 1 else ''} de indexação"
        if d["past_empty"]:
            info += f" · {d['past_empty']} {'aula passada' if d['past_empty'] == 1 else 'aulas passadas'} sem material"
        lines.append(info)
        blocks.append("\n".join(lines))
    out = ["Estudos"]
    size = len(out[0])
    for i, block in enumerate(blocks):
        if size + len(block) + 2 > _ESTUDOS_MAX_CHARS - 30:
            out.append(f"… e mais {len(blocks) - i}")
            break
        out.append(block)
        size += len(block) + 2
    return "\n\n".join(out)


def _grade_model_reply(chat_id: object):
    """``/grade modelo``: the example schedule CSV as a document; if the upload fails, as a
    code block in the text. No LLM. (Reached only through the owner/not-forwarded guard.)"""
    from services import contact_policy, study_csv
    from services.telegram_notify import send_document

    content = study_csv.modelo_csv()
    sent = send_document(
        chat_id, "grade_exemplo.csv", content.encode("utf-8"),
        caption="Modelo de grade. Preencha e me envie o .csv.",
    )
    if sent:
        return contact_policy.PolicyReply("Enviei o modelo (grade_exemplo.csv). Preencha e me mande o arquivo.")
    return contact_policy.PolicyReply(
        "Não consegui enviar o arquivo. Copie o modelo abaixo para um .csv:\n\n" + content
    )


def try_policy_command(text: str, chat_id: object):
    """Policy reply (``PolicyReply``: send as PLAIN text) or None to continue normally.

    Order: a pending numbered list gets the first look at the text; then ``/contatos duplicados``
    and /privacidade; then the
    command phrases. No LLM anywhere. Only call for the owner's own typed text (not forwarded)."""
    from services import contact_policy

    raw = (text or "").strip()
    picked = contact_policy.answer_choice(chat_id, raw)
    if picked is not None:
        return picked
    from services.evolution_discovery import fold

    if _DUP_CMD.match(" ".join(fold(raw).split()).rstrip(".!")):
        return contact_policy.duplicates_list(chat_id)
    if _ESTUDOS.match(" ".join(raw.lower().split())):
        return contact_policy.PolicyReply(_estudos_text())
    if _GRADE_MODEL.match(" ".join(raw.lower().split())):
        return _grade_model_reply(chat_id)
    if _GRADE_HELP.match(" ".join(raw.lower().split())):
        return contact_policy.PolicyReply(
            "Grade de estudos: envie o .csv aqui no chat (colunas disciplina;data;inicio;fim;"
            "descricao;tipo;local;curso). Eu mostro o resumo e os erros e só publico na agenda "
            "Estudos depois do ✅. /grade modelo envia um exemplo."
        )
    first = raw.lower().split()[:1]
    if first and (first[0] == "/privacidade" or first[0].startswith("/privacidade@")):
        return contact_policy.PolicyReply(_privacy_text())
    parsed = parse_policy_command(raw)
    if parsed is None:
        return None
    action, target = parsed
    if not target:
        return contact_policy.PolicyReply(ASK_WHO)
    if action not in _STRICT:
        group = action == "group_send_on"
        if contact_policy.resolve_target(target, "group" if group else None).status == "none":
            return None  # ordinary sentence, not a known contact: let the normal flow handle it
    return contact_policy.begin_policy_change(action, target, chat_id)
