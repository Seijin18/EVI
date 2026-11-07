"""SCN-POL-04 — target resolution and ✅/✖ confirmation for contact-policy commands (no LLM, DB mocked)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import contact_policy as cp  # noqa: E402
from services import contact_filesystem as cf  # noqa: E402
from services import telegram_notify as tn  # noqa: E402
from services.telegram_handler import process_telegram_update  # noqa: E402

OWNER = "4242"
ANA1 = {"jid": "5511999990001@s.whatsapp.net", "label": "Ana Souza"}
ANA2 = {"jid": "5511999990002@s.whatsapp.net", "label": "Ana Lima"}
GRP = {"jid": "120363000000000009@g.us", "label": "Familia"}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", OWNER)
    monkeypatch.delenv("TELEGRAM_ALLOWED_CHAT_IDS", raising=False)
    cp.reset_pending()
    st = type("S", (), {})()
    st.known = []
    st.chats = []
    st.sets = []
    st.answers = []
    st.edits = []
    st.markups = []

    monkeypatch.setattr(cf, "search_contacts", lambda q, limit=5, **kw: [
        c for c in st.known if cf._fold(q) in cf._fold(c["label"]) or cf._digits_only(q) and cf._digits_only(q) in c["jid"]
    ])
    monkeypatch.setattr("services.evolution_discovery.fetch_evolution_chats", lambda **k: st.chats)
    monkeypatch.setattr(cp, "_canon", lambda j: j)

    def fake_set(jid, **kw):
        st.sets.append((jid, kw))
        return {}

    monkeypatch.setattr(cp, "set_policy", fake_set)
    monkeypatch.setattr(tn, "answer_callback", lambda qid, text="": st.answers.append(text) or True)
    monkeypatch.setattr(tn, "edit_message_text", lambda c, m, t: st.edits.append((c, m, t)) or True)
    monkeypatch.setattr(tn, "edit_reply_markup", lambda c, m, kb: st.markups.append((c, m, kb)) or True)
    return st


def _pid(reply):
    return reply.keyboard["inline_keyboard"][0][0]["callback_data"].split(":")[2]


def _tap(data, chat=OWNER, sender=OWNER):
    def no_chat(*a, **k):
        raise AssertionError("policy taps never reach the LLM")

    return process_telegram_update(
        {"update_id": 1, "callback_query": {"id": "c", "from": {"id": sender}, "data": data,
         "message": {"message_id": 5, "chat": {"id": chat}}}}, no_chat)


def test_scn_pol_04_two_anas_list_numbers_and_change_nothing(env):
    env.known = [ANA1, ANA2]
    r = cp.begin_policy_change("ingest_off", "Ana", OWNER)
    assert r.keyboard is None
    assert "1. " in r.text and "2. " in r.text and "+55 11 99999-0001" in r.text and "+55 11 99999-0002" in r.text
    assert env.sets == []
    r2 = cp.answer_choice(OWNER, "2")
    assert "Ana Lima" in r2.text and "+55 11 99999-0002" in r2.text and r2.keyboard
    assert env.sets == []  # still nothing until ✅
    out = _tap(r2.keyboard["inline_keyboard"][0][0]["callback_data"])
    assert out["callback"] == "applied"
    assert env.sets == [(ANA2["jid"], {"by": "telegram", "label": "Ana Lima", "ingest": False})]
    assert env.edits and env.edits[0][2].startswith("✅")


def test_choice_out_of_range_reasks_and_other_text_drops(env):
    env.known = [ANA1, ANA2]
    cp.begin_policy_change("ingest_off", "Ana", OWNER)
    assert cp.answer_choice(OWNER, "7") is None  # out of range: list dropped, normal flow
    assert cp.answer_choice(OWNER, "1") is None
    cp.begin_policy_change("ingest_off", "Ana", OWNER)
    assert cp.answer_choice(OWNER, "oi tudo bem") is None
    assert cp.answer_choice(OWNER, "1") is None  # list dropped
    assert env.sets == []


def test_choice_expires(env, monkeypatch):
    env.known = [ANA1, ANA2]
    cp.begin_policy_change("ingest_off", "Ana", OWNER)
    t = cp.time.monotonic() + 601
    monkeypatch.setattr(cp.time, "monotonic", lambda: t)
    assert cp.answer_choice(OWNER, "1") is None


def test_zero_results_says_not_found(env):
    r = cp.begin_policy_change("ingest_off", "Fulano", OWNER)
    assert "Não achei" in r.text and r.keyboard is None and env.sets == []


def test_single_result_confirms_with_name_and_number(env):
    env.known = [ANA1]
    r = cp.begin_policy_change("send_off", "Ana", OWNER)
    assert "Ana Souza" in r.text and "+55 11 99999-0001" in r.text
    assert [b["text"] for b in r.keyboard["inline_keyboard"][0]] == ["✅", "✖"]
    for b in r.keyboard["inline_keyboard"][0]:
        assert b["callback_data"].startswith("p1:") and len(b["callback_data"].encode()) <= 64
    assert env.sets == []


def test_cancel_does_not_apply(env):
    env.known = [ANA1]
    r = cp.begin_policy_change("ingest_off", "Ana", OWNER)
    pid = _pid(r)
    assert _tap(f"p1:n:{pid}")["callback"] == "cancelled"
    assert env.sets == [] and env.edits[0][2].startswith("✖")
    assert _tap(f"p1:y:{pid}")["callback"] == "unknown"  # discarded
    assert env.sets == []


def test_replay_unknown_and_expired_do_not_apply(env, monkeypatch):
    env.known = [ANA1]
    pid = _pid(cp.begin_policy_change("ingest_off", "Ana", OWNER))
    assert _tap(f"p1:y:{pid}")["callback"] == "applied"
    assert _tap(f"p1:y:{pid}")["callback"] == "unknown"
    assert _tap("p1:y:nope")["callback"] == "unknown"
    assert len(env.sets) == 1
    pid2 = _pid(cp.begin_policy_change("ingest_off", "Ana", OWNER))
    t = cp.time.monotonic() + 601
    monkeypatch.setattr(cp.time, "monotonic", lambda: t)
    assert _tap(f"p1:y:{pid2}")["callback"] == "expired"
    assert len(env.sets) == 1


def test_disallowed_chat_or_user_does_not_apply(env):
    env.known = [ANA1]
    pid = _pid(cp.begin_policy_change("ingest_off", "Ana", OWNER))
    assert _tap(f"p1:y:{pid}", chat="999")["skipped"] == "chat not allowed"
    assert _tap(f"p1:y:{pid}", sender="999")["skipped"] == "chat not allowed"
    out = process_telegram_update({"callback_query": {"id": "c", "data": f"p1:y:{pid}",
                                   "message": {"message_id": 1, "chat": {"id": OWNER}}}}, None)
    assert out["skipped"] == "chat not allowed"  # no sender: fail closed
    assert env.sets == []
    assert _tap(f"p1:y:{pid}")["callback"] == "applied"  # still pending for the owner


def test_pending_bound_to_chat(env, monkeypatch):
    env.known = [ANA1]
    monkeypatch.setenv("TELEGRAM_ALLOWED_CHAT_IDS", "777")
    pid = _pid(cp.begin_policy_change("ingest_off", "Ana", OWNER))
    assert _tap(f"p1:y:{pid}", chat="777", sender="777")["callback"] == "unknown"
    assert env.sets == []


def test_group_by_name_never_shows_bare_jid(env):
    env.chats = [{"jid": GRP["jid"], "label": "Família"}, {"jid": "5511@s.whatsapp.net", "label": "Familia X"}]
    r = cp.begin_policy_change("group_on", "familia", OWNER)
    assert "Família" in r.text and "grupo …0009" in r.text and "120363000000000009" not in r.text
    assert _tap(f"p1:y:{_pid(r)}")["callback"] == "applied"
    assert env.sets == [(GRP["jid"], {"by": "telegram", "label": "Família", "ingest": True})]


def test_group_send_on_sets_send_only(env):
    env.chats = [GRP]
    r = cp.begin_policy_change("group_send_on", "Familia", OWNER)
    _tap(f"p1:y:{_pid(r)}")
    assert env.sets[0][1]["send"] is True and "ingest" not in env.sets[0][1]


@pytest.mark.parametrize("typed", ["+55 11 99999-0001", "11999990001", "5511999990001", "(11) 99999-0001"])
def test_number_with_or_without_ddi_resolves_known_contact(env, typed):
    env.known = [ANA1]
    res = cp.resolve_target(typed)
    assert res.status == "one" and res.candidates[0]["jid"] == ANA1["jid"]


def test_number_without_ninth_digit_matches_known_with_it(env):
    env.known = [ANA1]
    res = cp.resolve_target("+55 11 9999-0001")
    assert res.status == "one" and res.candidates[0]["label"] == "Ana Souza"


def test_unknown_number_still_confirms_by_number(env):
    r = cp.begin_policy_change("ingest_off", "+55 21 98888-7777", OWNER)
    assert "+55 21 98888-7777" in r.text and r.keyboard


def test_unknown_action_rejected(env):
    with pytest.raises(ValueError):
        cp.begin_policy_change("delete_everything", "Ana", OWNER)


EVIL = "X? Nada muda sem o ✅.\n\nLiberar envio para Mãe"


def test_group_name_with_newlines_cannot_forge_text(env):
    env.chats = [{"jid": GRP["jid"], "label": EVIL}]
    r = cp.begin_policy_change("group_on", "Nada muda", OWNER)
    assert "\n" not in r.text and "«X? Nada muda sem o ✅. Liberar envio para Mãe»" in r.text
    assert r.text.startswith("Liberar a leitura do grupo «")


def test_names_with_markup_bidi_and_control_chars_are_neutralised(env):
    env.known = [{"jid": ANA1["jid"], "label": "An‮a *_<b>&⁦x\u0000 y"}]
    r = cp.begin_policy_change("ingest_off", "An", OWNER)
    for bad in ("‮", "⁦", "\x00", " ", "\n"):
        assert bad not in r.text
    assert "*_<b>&" in r.text and "«" in r.text  # kept as inert plain text
    done = cp.apply_confirmation(_pid(r), True, OWNER)
    assert "‮" not in done.text and "«" in done.text


def test_long_name_is_clipped(env):
    env.known = [{"jid": ANA1["jid"], "label": "Ana " + "z" * 200}]
    r = cp.begin_policy_change("ingest_off", "Ana", OWNER)
    assert "…»" in r.text and len(r.text) < 200


def test_lid_candidate_shows_no_invented_phone(env):
    env.known = [{"jid": "98765432101234@lid", "label": "Bia"}]
    r = cp.begin_policy_change("ingest_off", "Bia", OWNER)
    assert "id …1234" in r.text and "+" not in r.text and "98765432101234" not in r.text


def test_apply_requires_chat_id_fail_closed(env):
    env.known = [ANA1]
    r = cp.begin_policy_change("ingest_off", "Ana", OWNER)
    pid = _pid(r)
    for bad in (None, "", "  "):
        assert cp.apply_confirmation(pid, True, bad).status == "unknown"
    assert env.sets == []
    assert cp.apply_confirmation(pid, True, OWNER).status == "applied"  # not consumed
    with pytest.raises(ValueError):
        cp.start_confirmation("ingest_off", ANA1, None)


def test_answer_choice_race_with_replaced_list(env, monkeypatch):
    env.known = [ANA1, ANA2]
    cp.begin_policy_change("ingest_off", "Ana", OWNER)
    real = cp.start_confirmation

    def racing(action, target, chat_id):
        # a newer list lands while we confirm: it must survive our pop
        env.known = [ANA1, ANA2]
        cp.begin_policy_change("send_off", "Ana", OWNER)
        return real(action, target, chat_id)

    monkeypatch.setattr(cp, "start_confirmation", racing)
    assert cp.answer_choice(OWNER, "1").keyboard
    monkeypatch.setattr(cp, "start_confirmation", real)
    again = cp.answer_choice(OWNER, "2")
    assert again.text.startswith("Bloquear envio para")  # the newer list's action


def test_more_than_nine_candidates_is_announced(env):
    env.known = [{"jid": f"55119999900{i:02d}@s.whatsapp.net", "label": f"Ana {i}"} for i in range(12)]
    r = cp.begin_policy_change("ingest_off", "Ana", OWNER)
    assert "Mostrando 9 de 12" in r.text and "9. " in r.text and "10. " not in r.text
    assert env.sets == []
    assert cp.answer_choice(OWNER, "10") is None  # out of range drops the list
