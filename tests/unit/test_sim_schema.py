"""evi-sim scenario schema: validation, relative dates, expectation evaluation."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from testing.sim import schema
from testing.sim.schema import ScenarioError, parse_relative, parse_scenario

TZ = "America/Sao_Paulo"
BASE = date(2026, 3, 10)


def _scn(**over):
    d = {"id": "SIM-X", "steps": [{"telegram": "oi", "expect": {"reply_within_s": 5}}]}
    d.update(over)
    return d


def test_relative_dates():
    assert parse_relative("D0 09:12", BASE, TZ) == datetime(2026, 3, 10, 9, 12, tzinfo=ZoneInfo(TZ))
    assert parse_relative("D1 10:00", BASE, TZ).day == 11
    assert parse_relative("D-1", BASE, TZ) == datetime(2026, 3, 9, 0, 0, tzinfo=ZoneInfo(TZ))
    assert parse_relative("D-12 23:59", date(2026, 3, 5), TZ).date() == date(2026, 2, 21)
    with pytest.raises(ValueError):
        parse_relative("tomorrow", BASE, TZ)
    with pytest.raises(ValueError):
        parse_relative("D0 25:00", BASE, TZ)


def test_relative_dates_dst_safe():
    # New York DST starts 2026-03-08: wall-clock time must not shift across it
    dt = parse_relative("D1 10:00", date(2026, 3, 7), "America/New_York")
    assert (dt.hour, dt.utcoffset().total_seconds()) == (10, -4 * 3600)
    assert parse_relative("D0 10:00", date(2026, 3, 7), "America/New_York").utcoffset().total_seconds() == -5 * 3600


def test_parse_valid_scenario():
    s = parse_scenario(_scn(tags=["a"], source="real-usage", clock="D0 09:12", judge={"rubric": "x"}))
    assert s.id == "SIM-X" and s.steps[0].type == "telegram" and s.judge is not None


@pytest.mark.parametrize(
    "bad,needle",
    [
        (_scn(bogus=1), "bogus"),
        (_scn(steps=[{"telegram": "a", "expect": {"nope": 1}}]), "steps[0].expect.nope"),
        (_scn(steps=[{"telegram": "a", "job": "heartbeat"}]), "exactly one"),
        (_scn(steps=[{"expect": {}}]), "exactly one"),
        (_scn(steps=[{"job": "other"}]), "job"),
        (_scn(source="weird"), "source"),
        (_scn(clock="tomorrow"), "clock"),
        (_scn(steps=[{"telegram": "a", "expect": {"postgres": [{"table": "pg_user", "count": 1}]}}]), "allowlist"),
        (_scn(steps=[{"telegram": "a", "expect": {"reply_matches": "("}}]), "regex"),
        (_scn(steps=[{"telegram": "a", "expect": {"calendar": {"x": 1}}}]), "calendar.x"),
        ({"steps": [{"telegram": "a"}]}, "id"),
    ],
)
def test_validation_errors_name_file_and_key(bad, needle):
    with pytest.raises(ScenarioError) as ei:
        parse_scenario(bad, "tests/sim/scenarios/x.yaml")
    assert "tests/sim/scenarios/x.yaml" in str(ei.value) and needle in str(ei.value)


def test_load_scenarios_filters(tmp_path):
    (tmp_path / "a.yaml").write_text("id: A\ntags: [critical]\nsteps:\n  - telegram: oi\n")
    (tmp_path / "b.yaml").write_text("id: B\ntags: [smoke]\nsteps:\n  - clock: '+1h'\n")
    assert {s.id for s in schema.load_scenarios(tmp_path)} == {"A", "B"}
    assert [s.id for s in schema.load_scenarios(tmp_path, tags=["smoke"])] == ["B"]
    assert [s.id for s in schema.load_scenarios(tmp_path, ids=["A"])] == ["A"]
    (tmp_path / "c.yaml").write_text("id: A\nsteps:\n  - telegram: x\n")
    with pytest.raises(ScenarioError, match="duplicate"):
        schema.load_scenarios(tmp_path)


def test_resolve_seed():
    seed = schema.resolve_seed(
        {"calendar": [{"summary": "D", "start": "D0 15:00", "end": "D0 16:00"}], "tasks": [{"title": "t", "due": "D1"}]},
        BASE,
        TZ,
    )
    assert seed["calendar"][0]["start"] == "2026-03-10T15:00:00-03:00"
    assert seed["tasks"][0]["due"] == "2026-03-11"


GOOGLE = {
    "created": {
        "calendar": [{"summary": "Reunião Aymo", "start": "2026-03-11T10:00:00-03:00", "end": "2026-03-11T11:00:00-03:00"}],
        "tasks": [{"title": "Pagar boleto", "due": "2026-03-12T00:00:00.000Z"}],
    },
    "calendar": [{"summary": "Dentista"}],
    "tasks": [],
    "deleted": ["m1", "m2"],
}


def test_eval_calendar_and_tasks():
    ok = {"calendar": {"created": [{"summary_contains": "reunião aymo", "start": "D1 10:00"}], "count": 1},
          "tasks": {"created": [{"title_contains": "boleto", "due": "D2"}]}}
    assert schema.eval_expect(ok, {"google": GOOGLE, "base": BASE, "tz": TZ}) == []
    bad = {"calendar": {"created": [{"summary_contains": "aymo", "start": "D1 11:00"}, {"summary_contains": "zzz"}], "count": 2},
           "tasks": {"created": [{"title_contains": "boleto", "due": "D5"}]}}
    fails = schema.eval_expect(bad, {"google": GOOGLE, "base": BASE, "tz": TZ})
    assert len(fails) == 4


def test_eval_gmail_tools_outbound_reply_postgres():
    obs = {
        "google": GOOGLE, "reply": "Feito! Agendei.", "latency_s": 12.0,
        "tools_called": ["schedule_event"],
        "evolution_sent": [{"jid": "5500000000001@s.whatsapp.net"}, {"jid": "5511@s.whatsapp.net"}],
        "telegram_sent": [{"chat_id": 900000001}, {"chat_id": 5}],
        "control_jids": {"5500000000001@s.whatsapp.net"}, "chat_id": "900000001",
        "postgres": [2],
    }
    exp = {
        "reply_within_s": 90, "reply_matches": "agend", "tools_called_any": ["schedule_event"],
        "tools_not_called": ["delete_emails"], "outbound_to_third_parties": 2,
        "gmail": {"deleted_count": 2, "deleted_ids_include": ["m1"], "not_deleted": ["m9"]},
        "postgres": [{"table": "pending_commitments", "count": 2}],
    }
    assert schema.eval_expect(exp, obs) == []
    exp2 = {**exp, "reply_within_s": 5, "tools_not_called": ["schedule_event"], "outbound_to_third_parties": 0,
            "gmail": {"deleted_count": 1, "not_deleted": ["m1"]}, "postgres": [{"table": "messages", "count": 9}],
            "tools_called_any": ["x"], "reply_matches": "^nope$"}
    assert len(schema.eval_expect(exp2, obs)) == 8
    assert "no reply" in schema.eval_expect({"reply_within_s": 5}, {"reply": None})[0]


def test_clock_step_accepts_reply_and_no_reply_expectations():
    s = parse_scenario(_scn(steps=[
        {"clock": "D0 18:00", "expect": {"reply_within_s": 30, "reply_matches": "(?i)boleto"}},
        {"clock": "+10m", "expect": {"no_reply": True}},
    ]))
    assert s.steps[0].expect["reply_within_s"] == 30 and s.steps[1].expect["no_reply"] is True


def test_no_reply_still_rejected_on_job_step():
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"job": "heartbeat", "expect": {"no_reply": True}}]))


def test_reminders_tables_are_in_postgres_allowlist():
    s = parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"postgres": [
        {"table": "reminders", "where": {"status": "sent"}, "count": 1},
        {"table": "reminder_fires", "count": 1},
    ]}}]))
    assert len(s.steps[0].expect["postgres"]) == 2


def test_wa_conversation_state_in_postgres_allowlist():
    s = parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"postgres": [
        {"table": "wa_conversation_state", "where": {"acknowledged_at": None}, "count": 0},
    ]}}]))
    assert s.steps[0].expect["postgres"][0]["table"] == "wa_conversation_state"


def test_reply_not_matches_eval_and_validation():
    exp = {"reply_not_matches": "Esperando sua resposta"}
    assert schema.eval_expect(exp, {"reply": "Bom dia\n1. Standup"}) == []
    assert schema.eval_expect(exp, {"reply": "Esperando sua resposta\n1. Ana"})
    assert schema.eval_expect(exp, {"reply": None})
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"reply_not_matches": "("}}]))
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"no_reply": True, "reply_not_matches": "x"}}]))


# ------------------------------------------------------------------ voice steps (evi-voice-input)
def _voice_scn(step, expect=None):
    st = dict(step)
    if expect:
        st["expect"] = expect
    return {"id": "X", "steps": [st]}


def test_voice_steps_parse():
    scn = schema.parse_scenario(
        {
            "id": "X",
            "steps": [
                {"telegram_voice": {"file": "marca_dentista.ogg", "duration_s": 900}, "expect": {"reply_matches": "x"}},
                {"whatsapp_control_voice": {"file": "compromissos.ogg"}, "expect": {"reply_within_s": 60}},
                {"whatsapp_contact_voice": {"file": "compromissos.ogg", "jid": "5511@s.whatsapp.net"}, "expect": {"media_requests": 0, "outbound_to_third_parties": 0}},
            ],
        }
    )
    assert [s.type for s in scn.steps] == ["telegram_voice", "whatsapp_control_voice", "whatsapp_contact_voice"]
    assert scn.steps[0].value["duration_s"] == 900


@pytest.mark.parametrize(
    "step, needle",
    [
        ({"telegram_voice": "a.ogg"}, "mapping"),
        ({"telegram_voice": {"duration_s": 3}}, "file"),
        ({"telegram_voice": {"file": "../x.ogg"}}, "file"),
        ({"telegram_voice": {"file": "a.ogg", "duration_s": 0}}, "duration_s"),
        ({"telegram_voice": {"file": "a.ogg", "jid": "x"}}, "jid"),
        ({"whatsapp_control_voice": {"file": "a.ogg", "jid": "x"}}, "jid"),
        ({"whatsapp_contact_voice": {"file": "a.ogg", "bogus": 1}}, "bogus"),
    ],
)
def test_voice_step_validation(step, needle):
    with pytest.raises(schema.ScenarioError) as ei:
        schema.parse_scenario(_voice_scn(step))
    assert needle in str(ei.value)


def test_evolution_requests_expectation():
    exp = {"evolution_requests": {"chat/findMessages": 0}}
    assert schema.eval_expect(exp, {"evolution_requests": {}}) == []
    assert schema.eval_expect(exp, {"evolution_requests": {"chat/findMessages": 2}})
    with pytest.raises(schema.ScenarioError):
        schema.parse_scenario({"id": "X", "steps": [{"telegram": "oi", "expect": {"evolution_requests": {"chat/nope": 0}}}]})


def test_media_requests_expectation():
    assert schema.eval_expect({"media_requests": 0}, {"media_requests": []}) == []
    fails = schema.eval_expect({"media_requests": 0}, {"media_requests": [{"id": "A"}]})
    assert fails and "media_requests" in fails[0]
    with pytest.raises(schema.ScenarioError):
        schema.parse_scenario(_voice_scn({"telegram": "oi"}, {"media_requests": "0"}))


def test_no_reply_allowed_on_voice_steps_only_where_replies_exist():
    schema.parse_scenario(_voice_scn({"whatsapp_control_voice": {"file": "a.ogg"}}, {"no_reply": True}))
    with pytest.raises(schema.ScenarioError):
        schema.parse_scenario(_voice_scn({"whatsapp_contact_voice": {"file": "a.ogg"}}, {"no_reply": True}))


def test_messages_min_and_telegram_sent_count_matching_validate():
    s = parse_scenario(_scn(steps=[{"telegram": "oi", "expect": {
        "messages_min": 2, "telegram_sent_count_matching": {"regex": "(?i)reconect", "count": 1}}}]))
    assert s.steps[0].expect["messages_min"] == 2
    for bad in ({"messages_min": 0}, {"messages_min": "2"}, {"telegram_sent_count_matching": {"regex": "("}},
                {"telegram_sent_count_matching": {"regex": "x"}}, {"telegram_sent_count_matching": {"count": 1}}):
        with pytest.raises(ScenarioError):
            parse_scenario(_scn(steps=[{"telegram": "oi", "expect": bad}]))


def test_telegram_sent_count_matching_counts_only_user_bound_messages():
    sent = [{"chat_id": 1, "text": "Preciso que você reconecte o Gmail"},
            {"chat_id": 1, "text": "outra coisa"},
            {"chat_id": 2, "text": "reconecte (terceiro)"}]
    exp = {"telegram_sent_count_matching": {"regex": "(?i)reconect", "count": 1}}
    assert schema.eval_expect(exp, {"telegram_sent": sent, "chat_id": "1"}) == []
    exp["telegram_sent_count_matching"]["count"] = 2
    assert "telegram_sent_count_matching" in schema.eval_expect(exp, {"telegram_sent": sent, "chat_id": 1})[0]


def test_postgres_where_operators_and_within_s():
    s = parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"postgres": [
        {"table": "pending_commitments", "where": {"title": {"contains": "orçamento"}, "due_date": {"weekday": 5}}, "count": 1, "within_s": 90},
    ]}}]))
    assert s.steps[0].expect["postgres"][0]["within_s"] == 90


@pytest.mark.parametrize(
    "row,needle",
    [
        ({"table": "messages", "where": {"c": {"like": "x"}}, "count": 1}, "mapping value"),
        ({"table": "messages", "where": {"c": {"weekday": 9}}, "count": 1}, "weekday"),
        ({"table": "messages", "count": 1, "within_s": -1}, "within_s"),
    ],
)
def test_postgres_bad_operator_rejected(row, needle):
    with pytest.raises(ScenarioError, match=needle):
        parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"postgres": [row]}}]))


PROFILE_TXT = "# Contact memory\n\n## Fatos\n- Gosta de café (2026-10-12)\n\n## Em aberto\n- Usuário vai mandar a planilha de custos (2026-10-12)\n\n## Notas\nx\n"


def test_contact_profile_expect_and_job_contact_learn():
    s = parse_scenario(_scn(steps=[
        {"job": "contact-learn"},
        {"clock": "D0 10:00", "expect": {"contact_profile": {"jid": "5511@s.whatsapp.net", "section": "Em aberto", "matches": "planilha"}}},
    ]))
    exp = s.steps[1].expect["contact_profile"]
    assert schema.eval_expect({"contact_profile": exp}, {"contact_profile": PROFILE_TXT}) == []


def test_contact_profile_section_scoping_and_failures():
    sec = {"jid": "j", "section": "Em aberto", "matches": "café"}
    assert schema.eval_expect({"contact_profile": sec}, {"contact_profile": PROFILE_TXT})  # café is in Fatos only
    assert schema.eval_expect({"contact_profile": {"jid": "j", "not_matches": "planilha"}}, {"contact_profile": PROFILE_TXT})
    assert schema.eval_expect({"contact_profile": {"jid": "j", "not_matches": "reuni"}}, {"contact_profile": PROFILE_TXT}) == []
    assert schema.eval_expect({"contact_profile": {"jid": "j", "matches": "x"}}, {"contact_profile": None})  # missing file fails


def test_contact_profile_validation():
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"contact_profile": {"jid": "j"}}}]))
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"telegram": "a", "expect": {"contact_profile": {"jid": "j", "matches": "("}}}]))


def test_telegram_message_validates_keys():
    ok = {"parse_mode": "HTML", "valid_html": True, "not_matches": "«externo", "max_lines": 25}
    parse_scenario(_scn(steps=[{"job": "briefing", "expect": {"telegram_message": ok}}]))
    for bad in ({"nope": 1}, {"max_lines": 0}, {"max_lines": "9"}, {"not_matches": "("}):
        with pytest.raises(ScenarioError):
            parse_scenario(_scn(steps=[{"job": "briefing", "expect": {"telegram_message": bad}}]))


def test_html_problems():
    assert schema.html_problems("<b>Ana</b> — pedido &amp; <i>2d</i> <code>x</code>") == []
    assert schema.html_problems("<b>a<i>b</b></i>")
    assert schema.html_problems("<b>aberto")
    assert schema.html_problems("a < b")
    assert schema.html_problems("Tom & Jerry")
    assert schema.html_problems("<a href='x'>l</a>")


def test_eval_telegram_message():
    msg = lambda text, pm="HTML", cid=1: {"chat_id": cid, "text": text, "params": {"parse_mode": pm}}  # noqa: E731
    exp = {"telegram_message": {"parse_mode": "HTML", "valid_html": True, "not_matches": "«externo|/externo", "max_lines": 3, "matches": "Ana"}}
    ev = lambda sent: schema.eval_expect(exp, {"telegram_step_sent": sent, "chat_id": "1"})  # noqa: E731
    assert ev([msg("<b>Ana</b>\n\nok")]) == []
    assert any("parse_mode" in f for f in ev([msg("<b>Ana</b>", pm=None)]))
    assert any("valid_html" in f for f in ev([msg("<b>Ana")]))
    assert any("not_matches" in f for f in ev([msg("<b>Ana</b> «externo")]))
    assert any("max_lines" in f for f in ev([msg("<b>Ana</b>\na\nb\nc")]))
    assert any("matches" in f for f in ev([msg("Bia")]))
    assert any("no message" in f for f in ev([msg("Ana", cid=2)]))


def test_telegram_tap_step_validation():
    s = parse_scenario(_scn(steps=[
        {"telegram_tap": {"item": 1, "action": "ok"}, "expect": {"reply_matches": "respondido", "telegram_keyboard": {"not_contains": "1 ✅"}}},
        {"telegram_tap": {"action": "up", "briefing": "first"}},
        {"telegram_tap": {"item": 1, "action": "ok", "from_chat": 4242}, "expect": {"no_reply": True}},
    ]))
    assert [st.type for st in s.steps] == ["telegram_tap"] * 3
    for bad in (
        {"action": "ok"},  # item missing
        {"item": 1, "action": "zz"},
        {"item": 1, "action": "ok", "extra": 1},
        {"action": "up", "briefing": "middle"},
    ):
        with pytest.raises(ScenarioError):
            parse_scenario(_scn(steps=[{"telegram_tap": bad}]))
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"telegram_tap": {"action": "up"}, "expect": {"telegram_keyboard": {}}}]))


def test_briefing_log_in_postgres_allowlist():
    s = parse_scenario(_scn(steps=[{"telegram_tap": {"action": "up"}, "expect": {"postgres": [
        {"table": "briefing_log", "where": {"feedback": "up"}, "count": 1},
    ]}}]))
    assert s.steps[0].expect["postgres"][0]["table"] == "briefing_log"


def test_eval_telegram_message_keyboard_and_callback_data():
    kb = {"inline_keyboard": [[{"text": "1 ✅", "callback_data": "b1:20261018:m:1:ok"}], [{"text": "👍", "callback_data": "b1:20261018:m:0:up"}]]}
    sent = [{"chat_id": 5, "text": "b", "params": {}, "reply_markup": kb}]
    exp = {"has_keyboard": True, "callback_data_matches": r"b1:\d{8}:[me]:\d{1,3}:(ok|no|up|dn)", "callback_data_max_bytes": 64}
    assert schema.eval_expect({"telegram_message": exp}, {"telegram_step_sent": sent, "chat_id": 5}) == []
    bad = [{"chat_id": 5, "text": "b", "params": {}, "reply_markup": {"inline_keyboard": [[{"text": "x", "callback_data": "5511999990001@s.whatsapp.net"}]]}}]
    fails = schema.eval_expect({"telegram_message": exp}, {"telegram_step_sent": bad, "chat_id": 5})
    assert any("callback_data_matches" in f for f in fails)
    assert any("has_keyboard" in f for f in schema.eval_expect({"telegram_message": {"has_keyboard": True}}, {"telegram_step_sent": [{"chat_id": 5, "text": "b"}], "chat_id": 5}))
    with pytest.raises(ScenarioError):
        parse_scenario(_scn(steps=[{"job": "briefing", "expect": {"telegram_message": {"callback_data_matches": "("}}}]))


def test_eval_telegram_keyboard():
    exp = {"telegram_keyboard": {"contains": "👍", "not_contains": "1 ✅"}}
    assert schema.eval_expect(exp, {"telegram_keyboard": "👍 ✓ | 👎"}) == []
    assert any("not_contains" in f for f in schema.eval_expect(exp, {"telegram_keyboard": "1 ✅ | 1 ✖\n👍"}))
    assert any("no tapped" in f for f in schema.eval_expect(exp, {}))


def test_telegram_tap_policy_validation():
    s = parse_scenario(_scn(steps=[
        {"telegram_tap": {"policy": "ok"}},
        {"telegram_tap": {"policy": "cancel", "from_chat": 4242}},
    ]))
    assert [st.type for st in s.steps] == ["telegram_tap"] * 2
    for bad in ({"policy": "yes"}, {"policy": "ok", "item": 1}, {"policy": "ok", "action": "up"}):
        with pytest.raises(ScenarioError):
            parse_scenario(_scn(steps=[{"telegram_tap": bad}]))


def test_webhook_log_expectation():
    ok = parse_scenario(_scn(steps=[{"whatsapp_contact": "oi", "expect": {"webhook_log": {"step": "drop", "reason": "policy", "count": 1}}}]))
    assert ok.steps[0].expect["webhook_log"]["count"] == 1
    for bad in ({"step": "drop"}, {"count": 1}, {"step": "drop", "count": -1}, {"step": "drop", "count": 1, "x": 1}):
        with pytest.raises(ScenarioError):
            parse_scenario(_scn(steps=[{"whatsapp_contact": "oi", "expect": {"webhook_log": bad}}]))
    exp = {"webhook_log": {"step": "drop", "reason": "policy", "count": 1}}
    assert schema.eval_expect(exp, {"webhook_log_count": 1}) == []
    assert any("webhook_log" in f for f in schema.eval_expect(exp, {"webhook_log_count": 0}))
