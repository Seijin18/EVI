"""Policy text commands in Telegram (SCN-POL-04/05): deterministic, no LLM, plain-text replies."""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import contact_policy  # noqa: E402
from services.chat_commands import parse_policy_command, try_chat_command  # noqa: E402
from services.telegram_handler import process_telegram_update  # noqa: E402

CHAT = 933619568


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(CHAT))
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", "")
    contact_policy.reset_pending()
    yield
    contact_policy.reset_pending()


def _no_llm(*a, **k):
    raise AssertionError("LLM must not be called for policy commands")


def _update(text, **extra):
    msg = {"text": text, "chat": {"id": CHAT, "type": "private"}, "from": {"id": CHAT}}
    msg.update(extra)
    return {"message": {k: v for k, v in msg.items() if v is not None}}


def _contacts(rows):
    return patch("services.contact_filesystem.search_contacts", lambda q, limit=10, **kw: rows)


def _ok_llm(m, s):
    return {"response": "ok", "tools": [], "persisted": True}


def _run(text, llm=_no_llm, **extra):
    with (
        patch("services.telegram_handler.log_telegram_turn"),
        patch("services.telegram_handler._persist_turn"),
        patch("services.telegram_handler.send_telegram_message", return_value=True) as send,
        patch("services.contact_policy._groups_by_name", return_value=[]),
    ):
        out = process_telegram_update(_update(text, **extra), llm)
    return out, send


@pytest.mark.parametrize(
    "text,action,target",
    [
        ("para de ler Bruno", "ingest_off", "bruno"),
        ("Para de ler a conversa com o Bruno", "ingest_off", "bruno"),
        ("volta a ler o Bruno", "ingest_on", "bruno"),
        ("não envia para Ana", "send_off", "ana"),
        ("não envia mensagem para Ana", "send_off", "ana"),
        ("pode enviar para a Ana", "send_on", "ana"),
        ("pode enviar pra o Bruno", "send_on", "bruno"),
        ("não envia para o grupo Família", "send_off", "grupo familia"),
        ("pode enviar para +55 12 99999-0000", "send_on", "+55 12 99999-0000"),
        ("por favor, para de ler Bruno", "ingest_off", "bruno"),
        ("pode enviar pro grupo Família", "group_send_on", "familia"),
        ("libera o grupo Família", "group_on", "familia"),
        ("bloqueia o grupo Família", "group_off", "familia"),
        ("pode enviar para o grupo Família", "group_send_on", "familia"),
        ("para de ler", "ingest_off", ""),
    ],
)
def test_parse(text, action, target):
    assert parse_policy_command(text) == (action, target)


@pytest.mark.parametrize(
    "text",
    [
        "ele pediu para de ler a mensagem do Bruno",
        "quero que você pare, para de ler tudo isso e me responda, por favor, agora mesmo ok",
        "para de ler isso, Bruno, e depois me avisa",
        "oi",
        "pode enviar a lista de compras pro Bruno",
        "pode enviar para mim o resumo",
        "não envia a mensagem ainda",
        "não envia para ele?",
        "para de ler isso",
    ],
)
def test_no_false_positive(text):
    assert parse_policy_command(text) is None


def test_single_match_confirms_with_keyboard_plain_text():
    rows = [{"jid": "5511999990001@s.whatsapp.net", "label": "Bruno *[x](tg://user?id=1)*"}]
    with _contacts(rows):
        out, send = _run("para de ler Bruno")
    assert out["policy_command"] is True
    args, kw = send.call_args
    assert "parse_mode" not in kw and kw["reply_markup"]["inline_keyboard"][0][0]["callback_data"].startswith("p1:y:")
    assert "*[x](tg://user?id=1)*" in args[0]  # untouched: not converted to a link/markdown


def test_two_anas_list_then_choice_then_confirmation():
    rows = [
        {"jid": "5511999990001@s.whatsapp.net", "label": "Ana Silva"},
        {"jid": "5511999990002@s.whatsapp.net", "label": "Ana Costa"},
    ]
    with _contacts(rows):
        out, send = _run("para de ler Ana")
        text = send.call_args.args[0]
        assert "1." in text and "2." in text and send.call_args.kwargs["reply_markup"] is None
        out, send = _run("2")
    assert "Ana Costa" in send.call_args.args[0]
    assert send.call_args.kwargs["reply_markup"]["inline_keyboard"]


def test_privacidade_lists_restricted_and_groups_without_llm():
    rows = [
        {"jid": "5511999990001@s.whatsapp.net", "kind": "contact", "label": "Bruno", "ingest": False, "send": True},
        {"jid": "5511999990002@s.whatsapp.net", "kind": "contact", "label": "Ana", "ingest": True, "send": False},
        {"jid": "120363000000@g.us", "kind": "group", "label": "Família", "ingest": True, "send": False},
    ]
    with patch("services.contact_policy.list_restricted", return_value=rows):
        out, send = _run("/privacidade")
    text = send.call_args.args[0]
    assert "Bruno" in text and "Ana" in text and "Família" in text
    assert "não leio" in text and "não envio" in text and "Grupos liberados" in text


@pytest.mark.parametrize("fwd", [
    {"forward_from": {"id": 5}},
    {"forward_from_chat": {"id": -5}},
    {"forward_origin": {"type": "user"}},
    {"forward_date": 1700000000},
])
def test_forwarded_does_not_trigger(fwd):
    with (
        patch("services.chat_commands.try_policy_command") as tp,
        patch("services.contact_policy.begin_policy_change") as bp,
        patch("services.contact_policy.answer_choice") as ac,
        patch("services.telegram_handler.send_telegram_message", return_value=True),
        patch("services.telegram_handler._persist_turn"),
        patch("services.telegram_handler.log_telegram_turn"),
    ):
        out = process_telegram_update(
            _update("para de ler Bruno", **fwd), lambda m, s: {"response": "ok", "tools": [], "persisted": True}
        )
    tp.assert_not_called(); bp.assert_not_called(); ac.assert_not_called()
    assert "policy_command" not in out


def test_not_forwarded_calls_policy():
    with (
        patch("services.chat_commands.try_policy_command", return_value=None) as tp,
        patch("services.telegram_handler.send_telegram_message", return_value=True),
        patch("services.telegram_handler._persist_turn"),
        patch("services.telegram_handler.log_telegram_turn"),
    ):
        process_telegram_update(_update("para de ler Bruno"), lambda m, s: {"response": "ok", "tools": [], "persisted": True})
    tp.assert_called_once()


def test_sender_must_be_allowed_and_present():
    with patch("services.chat_commands.try_policy_command") as tp, (
        patch("services.telegram_handler.send_telegram_message", return_value=True)
    ), patch("services.telegram_handler._persist_turn"), patch("services.telegram_handler.log_telegram_turn"):
        for frm in (None, {"id": 999}):
            upd = _update("para de ler Bruno")
            if frm is None:
                del upd["message"]["from"]
            else:
                upd["message"]["from"] = frm
            process_telegram_update(upd, lambda m, s: {"response": "ok", "tools": [], "persisted": True})
    tp.assert_not_called()


def test_audit_logged_without_names_and_not_persisted():
    rows = [{"jid": "5511999990001@s.whatsapp.net", "label": "Bruno Secreto"}]
    with _contacts(rows), patch("services.telegram_handler._persist_turn") as persist, patch(
        "services.telegram_handler.log_telegram_turn"
    ) as audit, patch("services.contact_policy._groups_by_name", return_value=[]), patch(
        "services.telegram_handler.send_telegram_message", return_value=True
    ):
        process_telegram_update(_update("para de ler Bruno"), _no_llm)
    persist.assert_not_called()
    args, kw = audit.call_args
    assert args[1] == "para de ler Bruno" and args[2] == "[política]" and args[3][0]["type"] == "policy_command"


def test_unresolved_send_phrase_falls_through_but_strict_says_not_found():
    with _contacts([]):
        out, send = _run("pode enviar para Fulano", llm=_ok_llm)
        assert "policy_command" not in out
        out, send = _run("para de ler Fulano")
    assert "Não achei" in send.call_args.args[0]


def test_sentence_containing_contact_name_does_not_match():
    rows = [{"jid": "5511999990001@s.whatsapp.net", "label": "Ana"}]
    with _contacts(rows):
        out, send = _run("para de ler o resumo da Ana", llm=_ok_llm)
    assert "policy_command" not in out or "Ana" not in send.call_args.args[0] or "Não achei" in send.call_args.args[0]


def test_out_of_range_choice_drops_list():
    rows = [
        {"jid": "5511999990001@s.whatsapp.net", "label": "Ana Silva"},
        {"jid": "5511999990002@s.whatsapp.net", "label": "Ana Costa"},
    ]
    with _contacts(rows):
        _run("para de ler Ana")
        out, send = _run("7", llm=_ok_llm)
    assert "policy_command" not in out
    assert contact_policy.answer_choice(CHAT, "1") is None


def test_privacidade_bot_suffix_and_size_cap():
    rows = [
        {"jid": f"55119999{i:05d}@s.whatsapp.net", "kind": "contact", "label": f"Contato número {i} com nome comprido", "ingest": False, "send": True}
        for i in range(80)
    ]
    with patch("services.contact_policy.list_restricted", return_value=rows):
        out, send = _run("/privacidade@evi_bot")
    text = send.call_args.args[0]
    assert len(text) < 4096 and "… e mais" in text


def test_privacidade_legacy_mode(monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "false")
    rows = [{"jid": "120363000000@g.us", "kind": "group", "label": "Chato", "ingest": False, "send": False}]
    with patch("services.contact_policy.list_restricted", return_value=rows):
        out, send = _run("/privacidade")
    text = send.call_args.args[0]
    assert "Todos os grupos liberados (modo legado)" in text and "Chato" in text


def test_empty_target_asks_who():
    out, send = _run("para de ler")
    assert send.call_args.args[0] == "De quem?"


def test_ajuda_lists_policy_commands():
    out = try_chat_command("/ajuda", session_id="t")
    for frag in ("para de ler", "volta a ler", "não envia para", "pode enviar para", "libera o grupo", "/privacidade"):
        assert frag in out
