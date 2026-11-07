"""Shared Telegram update → chat → reply logic (webhook and polling)."""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any, Callable, Dict

from llm import extract_llm_text
from services.direct_handlers import direct_handlers_enabled
from services.telegram_audit import log_telegram_turn
from services.telegram_format import format_for_telegram
from services.commitment_review.handler import try_direct_review
from services.telegram_notify import send_telegram_message
from services.direct_email import try_direct_email
from services.direct_task import try_direct_task
from services.telegram_schedule import try_direct_schedule

ChatInvoke = Callable[[str, str], Dict[str, Any]]

_log = logging.getLogger(__name__)
_warned_open = False


def _chat_allowed(chat_id: Any) -> bool:
    """Only the owner's chat (TELEGRAM_CHAT_ID + optional TELEGRAM_ALLOWED_CHAT_IDS)."""
    global _warned_open
    owner = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not owner:
        if not _warned_open:
            _warned_open = True
            _log.warning("TELEGRAM_CHAT_ID not set; rejecting all Telegram chats (fail-closed)")
        return False
    allowed = {owner}
    allowed.update(
        p.strip() for p in os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",") if p.strip()
    )
    return str(chat_id).strip() in allowed


def _persist_turn(session_id: str, user_text: str, assistant_text: str) -> None:
    try:
        from db import init_db, save_message

        init_db()
        save_message(session_id, "user", user_text)
        save_message(session_id, "assistant", assistant_text)
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("telegram_handler._persist_turn", exc)


def _link_turn_message(session_id: str, user_text: str, message_id: int) -> None:
    """Remember which Telegram message carried this turn's reply (reactions -> feedback)."""
    try:
        import db

        db.set_turn_tg_message_id(session_id, user_text, message_id)
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.link_turn_message", exc)


def _reply_direct(
    *,
    session_id: str,
    chat_id: Any,
    text: str,
    ai_content: str,
    tools: list,
    extra: Dict[str, Any] | None = None,
    reply_prefix: str = "",
    link_turn: bool = False,
    persist: bool = True,
) -> Dict[str, Any]:
    from services.send_result import EMPTY_TEXT, send_outcome

    # Resposta direta com duas renderizações (``UserText``): o usuário recebe o texto limpo,
    # a memória da sessão guarda a versão marcada (conteúdo de terceiros delimitado).
    model_content = getattr(ai_content, "model", None)
    ai_content = format_for_telegram(extract_llm_text(ai_content))
    outgoing = f"{reply_prefix}{ai_content}" if ai_content else ""
    result = send_telegram_message(outgoing, chat_id=chat_id) if outgoing else False
    sent, reason = send_outcome(result)
    if not ai_content:
        reason = EMPTY_TEXT
    mid = getattr(result, "message_id", None)
    if link_turn and sent and mid:
        _link_turn_message(session_id, text, mid)
    # ``main.chat`` já grava o par user/assistant (``persisted``): gravar de novo duplicava o histórico.
    if persist:
        _persist_turn(session_id, text, model_content if (model_content and ai_content) else ai_content)
    log_telegram_turn(
        session_id,
        text,
        ai_content,
        tools,
        telegram_sent=sent,
    )
    out: Dict[str, Any] = {
        "ok": True,
        "response": outgoing,
        "session_id": session_id,
        "telegram_sent": sent,
    }
    if reason:
        # Why the reply was dropped — telegram_sent alone said nothing.
        out["send_error"] = reason
    if extra:
        out.update(extra)
    return out


_ECHO_MAX_CHARS = 200


def _voice_attachment(message: Dict[str, Any]) -> tuple[Dict[str, Any], str] | None:
    voice = message.get("voice")
    if isinstance(voice, dict):
        return voice, voice.get("mime_type") or "audio/ogg"
    audio = message.get("audio")
    if isinstance(audio, dict):
        return audio, audio.get("mime_type") or "audio/mpeg"
    return None


def _voice_turn(
    message: Dict[str, Any],
    attachment: tuple[Dict[str, Any], str],
    invoke_chat: ChatInvoke,
) -> Dict[str, Any]:
    """Voice note -> transcription -> chat(); every outcome produces a visible reply."""
    import os

    from services import transcribe as tr

    chat_id = (message.get("chat") or {}).get("id", "telegram")
    session_id = f"telegram-{chat_id}"

    def fail(msg: str, detail: str = "") -> Dict[str, Any]:
        return _reply_direct(
            session_id=session_id,
            chat_id=chat_id,
            text="[voice]",
            ai_content=msg,
            tools=[{"type": "error", "detail": detail[:500]}] if detail else [],
            extra={"voice": True, "voice_error": detail or msg},
        )

    try:
        if not tr.voice_enabled():
            return fail(tr.MSG_DISABLED)
        meta, mime = attachment
        duration = meta.get("duration")
        if isinstance(duration, (int, float)) and duration > tr.max_seconds():
            return fail(tr.user_message(tr.TranscriptionResult(False, "", tr.REASON_TOO_LONG)))
        size = meta.get("file_size")
        if isinstance(size, (int, float)) and size > tr.MAX_BYTES:
            return fail(tr.user_message(tr.TranscriptionResult(False, "", tr.REASON_TOO_BIG)))

        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        from services.telegram_poller import _scrub, download_file, get_file_path

        try:
            audio = download_file(token, get_file_path(token, str(meta.get("file_id", ""))), tr.MAX_BYTES)
        except Exception as exc:
            return fail(tr.MSG_FAILED, _scrub(exc, token))

        result = tr.transcribe(
            audio, mime, duration_s=float(duration) if isinstance(duration, (int, float)) else None
        )
        if not result.ok:
            return fail(tr.user_message(result), result.reason)

        text = result.text
        echo = text if len(text) <= _ECHO_MAX_CHARS else text[:_ECHO_MAX_CHARS].rstrip() + "…"
        prefix = f"🎙️ Entendi: {echo}\n\n"
        try:
            reply = invoke_chat(text, session_id, input_kind="voice")  # type: ignore[call-arg]
        except Exception as exc:
            detail = str(exc)
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content="Não consegui processar sua mensagem agora. " f"Detalhe: {detail[:180]}",
                tools=[{"type": "error", "detail": detail[:500]}],
                extra={"error": True, "voice": True},
                reply_prefix=prefix,
            )
        tools = reply.get("tools") or reply.get("output_messages") or []
        return _reply_direct(
            session_id=session_id,
            chat_id=chat_id,
            text=text,
            ai_content=reply.get("response") or "",
            tools=tools if isinstance(tools, list) else [],
            extra={"llm": True, "voice": True},
            reply_prefix=prefix,
            persist=not reply.get("persisted"),
        )
    except Exception as exc:
        logging.getLogger(__name__).exception("voice turn failed")
        return fail(tr.MSG_FAILED, type(exc).__name__)


# --------------------------------------------------- briefing buttons (evi-briefing-buttons)

_CB_ERROR = "Não consegui; responda 'respondido N'."
_CB_OLD = "Esse briefing é antigo — use o de hoje."
_CB_DONE = "Já estava feito."
_CB_RESOLVED = "Já estava resolvido."
_CB_REMINDED = "🔔 Vou te lembrar amanhã às 9h."
_CB_REMINDED_ALREADY = "Já estava agendado."
_BUTTON_LOCK = threading.Lock()
_REMIND_REPLY = re.compile(r"^\s*lembra\s+(\d{1,3})\s*[.!]?\s*$", re.IGNORECASE)
_CB_KINDS = {"reply_debt": ("ok", "no"), "commitment": ("ok", "no"), "name_prompt": ("no",), "awaiting": ("no",)}
_IGNORE_AWAITING = re.compile(r"^\s*ignora\s+(\d{1,3})\s*[.!]?\s*$", re.IGNORECASE)
_CB_AWAITING_IGNORED = "Ok, não pergunto mais sobre essa mensagem."


def handle_briefing_callback(cq: Dict[str, Any]) -> Dict[str, Any]:
    """Run a briefing button tap deterministically (never the LLM).

    Chat and sender must be on the allowlist; the day in the button must be today's
    briefing (and the tapped message that very briefing); a malformed tap changes nothing.
    """
    import time

    from services import briefing
    from services import telegram_notify as tn

    started = time.monotonic()
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    from_id = (cq.get("from") or {}).get("id")
    if chat_id is None or from_id is None or not (_chat_allowed(chat_id) and _chat_allowed(from_id)):
        _log.info("telegram callback from disallowed chat/sender ignored")
        return {"ok": True, "skipped": "chat not allowed"}

    cq_id = str(cq.get("id") or "")
    message_id = msg.get("message_id")
    parsed = briefing.parse_callback_data(cq.get("data"))

    def reply(text: str, outcome: str, *, markup: Any = None, action: str = "?") -> Dict[str, Any]:
        tn.answer_callback(cq_id, text)
        if markup is not None and message_id is not None:
            tn.edit_reply_markup(chat_id, message_id, markup)
        if outcome == "done":
            _record_button_turn(chat_id, action, text, started)
        return {"ok": True, "callback": outcome, "answer": text}

    if parsed is None:
        return reply(_CB_ERROR, "invalid")
    day8, bkind, n, action = parsed
    session_id = f"telegram-{chat_id}"
    try:
        with _BUTTON_LOCK:  # resolve → act → save is one unit: `done` is read-modify-write
            payload = briefing.today_snapshot(session_id, bkind)
            stored_mid = None if payload is None else payload.get("message_id")
            if (  # fail closed: the tapped message must be exactly the stored briefing
                payload is None
                or str(payload.get("day") or "").replace("-", "") != day8
                or stored_mid is None
                or message_id is None
                or stored_mid != message_id
            ):
                return reply(_CB_OLD, "stale")
            return _run_briefing_action(payload, session_id, n, action, reply)
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.briefing_callback", exc)
        return reply(_CB_ERROR, "error")


_POL_ERROR = "Não consegui processar; nada mudou."


def handle_policy_callback(cq: Dict[str, Any]) -> Dict[str, Any]:
    """✅/✖ on a contact-policy confirmation (``p1:y|n:<id>``). Never the LLM.

    Chat AND sender must be on the allowlist (fail closed if either is missing); the
    pending id is single-use and expires, so a replay changes nothing."""
    from services import contact_policy
    from services import telegram_notify as tn

    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    from_id = (cq.get("from") or {}).get("id")
    if chat_id is None or from_id is None or not (_chat_allowed(chat_id) and _chat_allowed(from_id)):
        _log.info("telegram policy callback from disallowed chat/sender ignored")
        return {"ok": True, "skipped": "chat not allowed"}
    cq_id = str(cq.get("id") or "")
    message_id = msg.get("message_id")
    parts = str(cq.get("data") or "").split(":")
    if len(parts) != 3 or parts[1] not in ("y", "n") or not parts[2]:
        tn.answer_callback(cq_id, _POL_ERROR)
        return {"ok": True, "callback": "invalid", "answer": _POL_ERROR}
    try:
        res = contact_policy.apply_confirmation(parts[2], parts[1] == "y", chat_id)
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.policy_callback", exc)
        tn.answer_callback(cq_id, _POL_ERROR)
        return {"ok": True, "callback": "error", "answer": _POL_ERROR}
    shown = {"applied": "✅ " + res.text, "cancelled": "✖ " + res.text, "partial": "⚠️ " + res.text}.get(res.status, res.text)
    tn.answer_callback(cq_id, shown)
    if message_id is not None:
        if res.status in ("applied", "cancelled", "expired", "partial", "refused"):
            tn.edit_message_text(chat_id, message_id, shown)
        else:
            tn.edit_reply_markup(chat_id, message_id, None)
    if res.status == "applied" and res.pending is not None and res.pending.action == "ingest_off":
        # Offer to erase what is already stored: a NEW single-use confirmation, plain text.
        try:
            follow = contact_policy.purge_confirmation(res.pending)
            if follow is not None:
                tn.send_telegram_message(follow.text, chat_id=chat_id, reply_markup=follow.keyboard)
        except Exception as exc:
            from services.soft_fail import soft_fail

            soft_fail("telegram_handler.policy_purge_offer", exc)
    return {"ok": True, "callback": res.status, "answer": shown}


def handle_study_callback(cq: Dict[str, Any]) -> Dict[str, Any]:
    """✅/✖ on a study publish/remove question (``s1:y|n:<id>``). Never the LLM.

    Chat AND sender must be on the allowlist (fail closed if either is missing); the
    pending id is single-use, so a second tap changes nothing."""
    from services import study
    from services import telegram_notify as tn

    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    from_id = (cq.get("from") or {}).get("id")
    if chat_id is None or from_id is None or not (_chat_allowed(chat_id) and _chat_allowed(from_id)):
        _log.info("telegram study callback from disallowed chat/sender ignored")
        return {"ok": True, "skipped": "chat not allowed"}
    cq_id = str(cq.get("id") or "")
    message_id = msg.get("message_id")
    acked: list[bool] = []

    def ack(text: str) -> None:  # before the slow Google calls: Telegram answers expire fast
        tn.answer_callback(cq_id, text)
        acked.append(True)

    try:
        reply = study.handle_callback_reply(str(cq.get("data") or ""), chat_id, ack=ack)
        answer = reply.text
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.study_callback", exc)
        tn.answer_callback(cq_id, "Não consegui concluir agora. Tente de novo.")
        return {"ok": True, "callback": "error"}
    if not acked:
        tn.answer_callback(cq_id, answer[:190])
    if reply.keyboard:  # a pick: the new confirmation comes as its own message
        if message_id is not None:
            tn.edit_message_text(chat_id, message_id, "Opção escolhida.")
        send_telegram_message(answer, chat_id=chat_id, reply_markup=reply.keyboard)
    elif message_id is not None:
        tn.edit_message_text(chat_id, message_id, answer)
    return {"ok": True, "callback": "study", "answer": answer}


def _study_csv_turn(message: Dict[str, Any], doc: Dict[str, Any]) -> Dict[str, Any]:
    """Owner's ``.csv`` (not forwarded) -> import report with ✅/✖ buttons. No LLM; replies
    are PLAIN text (names come from the file)."""
    from services import study, study_csv

    chat_id = (message.get("chat") or {}).get("id")
    from_id = (message.get("from") or {}).get("id")
    forwarded = any(
        message.get(k) for k in ("forward_origin", "forward_from", "forward_from_chat", "forward_date")
    )
    if forwarded or from_id is None or not _chat_allowed(from_id):
        return {"ok": True, "skipped": "not owner"}

    def send(replies: list) -> Dict[str, Any]:
        sent = False
        for r in replies:
            sent = bool(send_telegram_message(r.text, chat_id=chat_id, reply_markup=r.keyboard)) or sent
        return {"ok": True, "study_import": True, "telegram_sent": sent,
                "response": "\n\n".join(r.text for r in replies)}

    size = doc.get("file_size")
    if isinstance(size, (int, float)) and size > study_csv.MAX_BYTES:
        return send([study.Reply("Arquivo grande demais (máximo 1 MB). Não criei nada.")])
    try:
        import os

        from services.telegram_poller import _scrub, download_file, get_file_path

        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        try:
            raw = download_file(token, get_file_path(token, str(doc.get("file_id", ""))),
                                study_csv.MAX_BYTES)
        except Exception as exc:
            _log.warning("study csv download failed: %s", _scrub(exc, token))
            return send([study.Reply("Não consegui baixar o arquivo. Tente enviar de novo.")])
        return send(study.import_csv(raw, chat_id))
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.study_csv", exc)
        return send([study.Reply("Não consegui importar a grade agora. Nada foi publicado.")])


def _study_material_turn(message: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """Owner's document/photo (not forwarded, chat AND sender allowed) -> proposal to store it
    as study material, confirmed with buttons. No LLM; nothing is written before the ✅."""
    from services import study

    chat_id = (message.get("chat") or {}).get("id")
    from_id = (message.get("from") or {}).get("id")
    forwarded = any(
        message.get(k) for k in ("forward_origin", "forward_from", "forward_from_chat", "forward_date")
    )
    if forwarded or chat_id is None or from_id is None or not (
            _chat_allowed(chat_id) and _chat_allowed(from_id)):
        return {"ok": True, "skipped": "not owner"}
    info = {**info, "caption": message.get("caption") or ""}
    refused = study.material_admission(chat_id, message.get("media_group_id"))
    if refused is not None:  # throttled before any download; "" = already warned (album)
        sent = bool(refused) and bool(send_telegram_message(refused, chat_id=chat_id))
        return {"ok": True, "study_material": False, "throttled": True, "telegram_sent": sent}
    try:
        replies = study.receive_material(info, chat_id)
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.study_material", exc)
        replies = [study.Reply("Não consegui processar o arquivo agora. Nada foi guardado.")]
    sent = False
    for r in replies:
        sent = bool(send_telegram_message(r.text, chat_id=chat_id, reply_markup=r.keyboard)) or sent
    return {"ok": True, "study_material": True, "telegram_sent": sent,
            "response": "\n\n".join(r.text for r in replies)}


def _study_file_info(message: Dict[str, Any]) -> Dict[str, Any] | None:
    """document or photo (largest size) -> {file_id, name, size}. media_group_id is ignored on
    purpose: every file of an album is handled alone (one confirmation per file)."""
    doc = message.get("document")
    if isinstance(doc, dict) and doc.get("file_id"):
        return {"file_id": doc["file_id"], "name": doc.get("file_name") or "arquivo",
                "size": doc.get("file_size")}
    photos = message.get("photo")
    if isinstance(photos, list) and photos:
        good = [p for p in photos if isinstance(p, dict) and p.get("file_id")]
        if good:
            best = max(good, key=lambda p: (p.get("width") or 0) * (p.get("height") or 0))
            return {"file_id": best["file_id"], "name": "foto.jpg", "size": best.get("file_size")}
    return None


_REACTION_FEEDBACK = {"👍": "up", "👎": "down"}


def handle_briefing_reaction(reaction: Dict[str, Any]) -> Dict[str, Any]:
    """A 👍/👎 reaction on a briefing message is briefing feedback (last one wins); on a chat
    reply it is feedback (bom/ruim) on the turn that produced it.

    Silent by design: no reply; other emojis, removed reactions, unknown messages and
    foreign chats change nothing. Never raises.
    """
    try:
        import db
        from datetime import date as _date

        chat_id = (reaction.get("chat") or {}).get("id")
        if chat_id is None or not _chat_allowed(chat_id):
            return {"ok": True, "skipped": "chat not allowed"}
        user_id = (reaction.get("user") or {}).get("id")
        if user_id is None or not _chat_allowed(user_id):  # anonymous (actor_chat) reactions are ignored
            return {"ok": True, "skipped": "user not allowed"}
        emojis = [r.get("emoji") for r in reaction.get("new_reaction") or [] if r.get("type") == "emoji"]
        feedback = _REACTION_FEEDBACK.get(emojis[-1]) if emojis else None
        message_id = reaction.get("message_id")
        if feedback is None or message_id is None:
            return {"ok": True, "skipped": "not a thumb"}
        for row in db.load_tool_snapshots(f"telegram-{chat_id}", limit=50):
            payload = row.get("payload") or {}
            if row.get("tool_name") != "morning_briefing" or payload.get("message_id") != message_id:
                continue
            bkind = str(payload.get("kind") or "")
            if bkind not in ("morning", "evening"):
                break
            db.set_briefing_feedback(_date.fromisoformat(str(payload["day"])), bkind, feedback)
            return {"ok": True, "reaction": feedback}
        # Not a briefing: a thumb on a chat reply is feedback on the turn that produced it.
        turn_fb = "bom" if feedback == "up" else "ruim"
        if db.set_turn_feedback_by_message(f"telegram-{chat_id}", int(message_id), turn_fb):
            return {"ok": True, "reaction": feedback, "turn_feedback": turn_fb}
        return {"ok": True, "skipped": "not a briefing"}
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.briefing_reaction", exc)
        return {"ok": True, "skipped": "error"}


def _run_briefing_action(payload: Dict[str, Any], session_id: str, n: int, action: str, reply) -> Dict[str, Any]:
    import db
    from datetime import date as _date

    from services import briefing

    day_iso = str(payload["day"])
    day = _date.fromisoformat(day_iso)
    bkind = str(payload.get("kind") or "morning")
    refs = payload.get("refs") or {}
    actionable = briefing.actionable_from_refs(refs)
    done = {int(x) for x in payload.get("done") or []}
    row = db.get_briefing(day, bkind) or {}
    feedback = row.get("feedback")

    def keyboard() -> dict:
        return briefing.build_keyboard(
            day_iso, bkind, actionable, done, feedback,
            remind=payload.get("rm") or {}, reminded=payload.get("rm_done") or [],
        )

    if action in ("up", "dn"):
        feedback = "up" if action == "up" else "down"
        db.set_briefing_feedback(day, bkind, feedback)  # last tap wins
        db.mark_briefing_replied(day, bkind)
        return reply("Obrigado!", "done", markup=keyboard(), action=action)

    if action == "rm":
        outcome, text = _tomorrow_reminder(payload, session_id, n)
        if outcome == "done":
            payload = _store_reminded(payload, session_id, n)
        return reply(
            text, outcome, markup=keyboard() if outcome in ("done", "already") else None, action=action
        )

    kind, _, ref_id = str(refs.get(str(n)) or "").partition(":")
    if n not in actionable or action not in _CB_KINDS.get(kind, ()) or not ref_id:
        return reply(_CB_ERROR, "invalid")
    if n in done:
        return reply(_CB_DONE, "already", markup=keyboard())

    text = _CB_ERROR
    if kind == "reply_debt":
        from tools.reply_debt_tools import acknowledge_debts

        acknowledge_debts([ref_id])
        text = "Ok, marcado como respondido."
    elif kind == "name_prompt":
        from services.contact_names import ignore_name_prompt

        ignore_name_prompt(ref_id)
        text = "Ok, não pergunto mais sobre essa conversa."
    elif kind == "awaiting":
        if not _dismiss_awaiting(payload, ref_id, n):
            return reply(_CB_ERROR, "invalid")
        text = _CB_AWAITING_IGNORED
    elif kind == "commitment":
        text = _commitment_action(db, int(ref_id), action)
        if text is None:
            return reply(_CB_ERROR, "error")
        if text == _CB_RESOLVED:  # no longer pending: nothing was done, nothing to record
            return reply(text, "already")
    done.add(n)
    new_payload = dict(payload)
    new_payload["done"] = sorted(done)
    db.save_tool_snapshot(session_id, "morning_briefing", new_payload)
    db.mark_briefing_replied(day, bkind)
    return reply(text, "done", markup=keyboard(), action=action)


def _tomorrow_reminder(payload: Dict[str, Any], session_id: str, n: int) -> tuple[str, str]:
    """"🔔 lembrar amanhã 9h" on item ``n`` of tonight's preview: creates the reminder (same
    code as ``create_reminder``) with the item's title. Returns ``(outcome, answer)`` with
    outcome done | already | invalid | error. Does not store ``rm_done`` (see _store_reminded)."""
    from datetime import date as _date, datetime as _dt, time as _t, timedelta
    from zoneinfo import ZoneInfo

    from services.untrusted import strip_markers
    from tools.calendar_time import evi_timezone
    from tools.reminder_tools import create_reminder_now

    wrapped = (payload.get("rm") or {}).get(str(n))
    # evening preview items, or the Monday briefing's "awaiting" items ("cobrar <pessoa>")
    awaiting = str((payload.get("refs") or {}).get(str(n)) or "").startswith("awaiting:")
    if not (payload.get("kind") == "evening" or awaiting) or not wrapped:
        return "invalid", _CB_ERROR
    title = " ".join(strip_markers(str(wrapped)).split())
    if not title:
        return "invalid", _CB_ERROR
    if n in {int(x) for x in payload.get("rm_done") or []}:
        return "already", _CB_REMINDED_ALREADY
    due = _dt.combine(
        _date.fromisoformat(str(payload["day"])) + timedelta(days=1), _t(9, 0),
        tzinfo=ZoneInfo(evi_timezone()),
    )
    created, message = create_reminder_now(title, due, created_from="telegram")
    if not created:
        return "error", message[:190]
    return "done", _CB_REMINDED


def _store_reminded(payload: Dict[str, Any], session_id: str, n: int) -> Dict[str, Any]:
    """Records item ``n`` in the snapshot's ``rm_done`` (idempotency) and counts the reply."""
    import db
    from datetime import date as _date

    new_payload = dict(payload)
    new_payload["rm_done"] = sorted({int(x) for x in payload.get("rm_done") or []} | {n})
    db.save_tool_snapshot(session_id, "morning_briefing", new_payload)
    db.mark_briefing_replied(_date.fromisoformat(str(payload["day"])), str(payload.get("kind") or "evening"))
    return new_payload


def try_reminder_reply(text: str, session_id: str) -> str | None:
    """Deterministic "lembra N" against tonight's evening preview (no LLM). Claims the
    message only when item N of today's evening snapshot offers a reminder."""
    m = _REMIND_REPLY.match(text or "")
    if not m:
        return None
    from services import briefing

    n = int(m.group(1))
    with _BUTTON_LOCK:  # read → create → store `rm_done` is one unit, like the buttons
        payload = None
        for bkind in ("evening", "morning"):  # morning: only the "awaiting" items carry `rm`
            cand = briefing.today_snapshot(session_id, bkind)
            if cand and str(n) in (cand.get("rm") or {}):
                payload = cand
                break
        if not payload:
            return None
        outcome, answer = _tomorrow_reminder(payload, session_id, n)
        if outcome == "done":
            _store_reminded(payload, session_id, n)
        return answer if outcome in ("done", "already", "error") else None


def _dismiss_awaiting(payload: Dict[str, Any], jid: str, n: int) -> bool:
    """Dismisses the "awaiting" item ``n`` (that exact outbound message). False = unknown out_at."""
    from datetime import datetime as _dt, timezone

    from services import awaiting_reply

    raw = (payload.get("aw") or {}).get(str(n))
    try:
        out_at = _dt.fromisoformat(str(raw))
    except ValueError:
        return False
    if out_at.tzinfo is None:
        out_at = out_at.replace(tzinfo=timezone.utc)
    awaiting_reply.dismiss(jid, out_at)
    return True


def try_awaiting_ignore_reply(text: str, session_id: str) -> str | None:
    """Deterministic "ignora N" on an "awaiting" item of today's morning briefing (no LLM).
    Claims the message only when item N is one; never contacts the person."""
    m = _IGNORE_AWAITING.match(text or "")
    if not m:
        return None
    import db
    from datetime import date as _date

    from services import briefing

    n = int(m.group(1))
    with _BUTTON_LOCK:
        payload = briefing.today_snapshot(session_id, "morning")
        if not payload:
            return None
        kind, _, jid = str((payload.get("refs") or {}).get(str(n)) or "").partition(":")
        if kind != "awaiting" or not jid:
            return None
        done = {int(x) for x in payload.get("done") or []}
        if n in done:
            return _CB_DONE
        if not _dismiss_awaiting(payload, jid, n):
            return None
        new_payload = dict(payload)
        new_payload["done"] = sorted(done | {n})
        db.save_tool_snapshot(session_id, "morning_briefing", new_payload)
        db.mark_briefing_replied(_date.fromisoformat(str(payload["day"])), "morning")
        return _CB_AWAITING_IGNORED


def _commitment_action(db, cid: int, action: str) -> str | None:
    """✅ confirms (calendar/tasks; a promise is marked done), ✖ dismisses. None = failed."""
    from tools.commitment_tools import confirm_commitment_ids, dismiss_commitment_ids

    db.init_db()
    pending = {r["id"]: r for r in db.list_pending_commitments(limit=100, include_past=True)}
    row = pending.get(cid)
    if row is None:
        return _CB_RESOLVED
    if action == "no":
        dismiss_commitment_ids([cid])
        return "Ok, dispensado."
    if row.get("type") == "promise":
        # confirm_commitments has no meaning for a promise: ✅ = "fiz", closes it.
        return "Ok, promessa concluída." if db.finish_pending_promise(cid, "done", "telegram_button") else None
    confirm_commitment_ids([cid], "telegram_button")
    still = any(r["id"] == cid for r in db.list_pending_commitments(limit=100, include_past=True))
    return None if still else "Ok, confirmado."


def _record_button_turn(chat_id: Any, action: str, answer: str, started: float) -> None:
    """One turn_log row per handled tap (no third-party text: only the action word)."""
    import time

    try:
        from services.turn_log import TurnCollector, record_turn

        session_id = f"telegram-{chat_id}"
        collector = TurnCollector("telegram", session_id=session_id, input_kind="button")
        record_turn(
            collector,
            session_id=session_id,
            channel="telegram",
            user_text=f"[botão {action}]",
            reply_text=answer,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except Exception as exc:
        from services.soft_fail import soft_fail

        soft_fail("telegram_handler.button_turn", exc)



def process_telegram_update(
    update: Dict[str, Any],
    invoke_chat: ChatInvoke,
    *,
    reset_session: Callable[[str], None] | None = None,
    compact_session: Callable[[str], None] | None = None,
) -> Dict[str, Any]:
    """Process one Telegram update dict; invoke_chat(message, session_id) -> {response: ...}."""
    if update.get("callback_query"):
        cq_data = str((update["callback_query"] or {}).get("data") or "")
        if cq_data.startswith("p1:"):
            return handle_policy_callback(update["callback_query"])
        if cq_data.startswith("s1:"):
            return handle_study_callback(update["callback_query"])
        return handle_briefing_callback(update["callback_query"])
    if update.get("message_reaction"):
        return handle_briefing_reaction(update["message_reaction"])
    message = update.get("message") or {}
    sender = (message.get("chat") or {}).get("id", "telegram")
    if not _chat_allowed(sender):
        _log.info("telegram update from disallowed chat %s ignored", sender)
        return {"ok": True, "skipped": "chat not allowed"}
    if "text" not in message:
        attachment = _voice_attachment(message)
        if attachment:
            return _voice_turn(message, attachment, invoke_chat)
        doc = message.get("document")
        if isinstance(doc, dict):
            from services import study

            if study.is_csv_document(doc):
                return _study_csv_turn(message, doc)
        info = _study_file_info(message)
        if info:
            return _study_material_turn(message, info)
        return {"ok": True, "skipped": "no text"}

    text = message["text"]
    chat_id = (message.get("chat") or {}).get("id", "telegram")
    session_id = f"telegram-{chat_id}"
    forwarded = any(
        message.get(k) for k in ("forward_origin", "forward_from", "forward_from_chat", "forward_date")
    )

    from services.chat_commands import try_chat_command

    cmd_reply = try_chat_command(
        text,
        session_id=session_id,
        on_reset=(lambda: reset_session(session_id)) if reset_session else None,
        on_compact=(lambda: compact_session(session_id)) if compact_session else None,
    )
    if cmd_reply:
        return _reply_direct(
            session_id=session_id,
            chat_id=chat_id,
            text=text,
            ai_content=cmd_reply,
            tools=[{"type": "direct", "tool": "chat_command"}],
            extra={"chat_command": True},
        )

    from_id = (message.get("from") or {}).get("id")
    if not forwarded and from_id is not None and _chat_allowed(from_id):
        # Contact-policy commands: only the owner's own typed text, never forwarded content
        # (chat AND sender allowlisted, same guard as the p1: callback).
        try:
            from services.chat_commands import try_policy_command

            pol = try_policy_command(text, chat_id)
        except Exception as exc:
            from services.soft_fail import soft_fail
            soft_fail("telegram_handler.policy_command", exc)
            pol = None
        if pol is not None:
            # PLAIN text on purpose (third-party names): no parse_mode, no format_for_telegram.
            result = send_telegram_message(pol.text, chat_id=chat_id, reply_markup=pol.keyboard)
            log_telegram_turn(  # audit without third-party names: the user's command only
                session_id,
                text,
                "[política]",
                [{"type": "policy_command", "tool": "policy_command"}],
                telegram_sent=bool(result),
            )
            return {
                "ok": True,
                "response": pol.text,
                "session_id": session_id,
                "telegram_sent": bool(result),
                "policy_command": True,
            }

    if not forwarded:
        # "nomeia N <nome>" / "ignora N" on the Monday briefing's unnamed-conversation items.
        try:
            from services.contact_names import try_name_reply

            named = try_name_reply(text, session_id)
        except Exception as exc:
            from services.soft_fail import soft_fail
            soft_fail("telegram_handler.name_reply", exc)
            named = None
        if named:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=named,
                tools=[{"type": "direct", "tool": "contact_name_reply"}],
                extra={"name_reply": True},
            )

    if not forwarded:
        # "ignora N" on the Monday briefing's "waiting for their reply" items.
        try:
            ignored = try_awaiting_ignore_reply(text, session_id)
        except Exception as exc:
            from services.soft_fail import soft_fail
            soft_fail("telegram_handler.awaiting_reply", exc)
            ignored = None
        if ignored:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=ignored,
                tools=[{"type": "direct", "tool": "awaiting_ignore"}],
                extra={"awaiting_ignore": True},
            )

    if not forwarded:
        # "lembra N" on tonight's preview: reminder for tomorrow 09:00 with the item's title.
        try:
            reminded = try_reminder_reply(text, session_id)
        except Exception as exc:
            from services.soft_fail import soft_fail
            soft_fail("telegram_handler.reminder_reply", exc)
            reminded = None
        if reminded:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=reminded,
                tools=[{"type": "direct", "tool": "briefing_reminder"}],
                extra={"briefing_reminder": True},
            )

    if direct_handlers_enabled():
        reviewed = try_direct_review(text, confirmed_via="telegram")
        if reviewed:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=reviewed,
                tools=[{"type": "direct", "tool": "commitment_review"}],
                extra={"review_direct": True},
            )

        direct = try_direct_schedule(text)
        if direct:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=direct,
                tools=[{"type": "direct", "tool": "schedule_event"}],
                extra={"scheduled_direct": True},
            )

        tasked = try_direct_task(text)
        if tasked:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=tasked,
                tools=[{"type": "direct", "tool": "create_task"}],
                extra={"task_direct": True},
            )

        emailed = try_direct_email(text)
        if emailed:
            return _reply_direct(
                session_id=session_id,
                chat_id=chat_id,
                text=text,
                ai_content=emailed,
                tools=[{"type": "direct", "tool": "summarize_inbox"}],
                extra={"email_direct": True},
            )

    try:
        result = (
            invoke_chat(text, session_id, forwarded=True)  # type: ignore[call-arg]
            if forwarded
            else invoke_chat(text, session_id)
        )
    except Exception as exc:
        detail = str(exc)
        ai_content = (
            "Não consegui processar sua mensagem agora. "
            f"Detalhe: {detail[:180]}"
        )
        return _reply_direct(
            session_id=session_id,
            chat_id=chat_id,
            text=text,
            ai_content=ai_content,
            tools=[{"type": "error", "detail": detail[:500]}],
            extra={"error": True},
        )

    try:
        from services.profile_updater import extract_profile_facts, merge_profile

        merge_profile(str(chat_id), extract_profile_facts(text))
    except Exception as exc:
        from services.soft_fail import soft_fail
        soft_fail("telegram_handler.process_telegram_update", exc)

    tools = result.get("tools") or []
    output_messages = result.get("output_messages") or []
    audit_payload = tools if tools else output_messages
    return _reply_direct(
        session_id=session_id,
        chat_id=chat_id,
        text=text,
        ai_content=result.get("response") or "",
        tools=audit_payload if isinstance(audit_payload, list) else [],
        extra={"llm": True},
        link_turn=True,
        persist=not result.get("persisted"),
    )
