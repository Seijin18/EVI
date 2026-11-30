"""SCN-VAL-01..03 — deterministic check of a reply against the turn's tool results."""

import json

import pytest
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import answer_validation as av  # noqa: E402
from services.turn_log import TurnCollector  # noqa: E402

NOW = datetime(2026, 11, 7, 10, 0)  # Saturday; anchor covers 07/11..21/11
ANCHOR = av.today_anchor(NOW)


def _collector(*calls):
    """calls: (tool, output, ok) — ok None means the tool reports no outcome."""
    c = TurnCollector()
    for i, (name, output, ok) in enumerate(calls):
        c.on_tool_start({"name": name}, "", run_id=i, name=name)
        if ok is not None:
            c.record_outcome(name, ok)
        c.on_tool_end(output, run_id=i)
    return c


def _kinds(reply, user="", collector=None):
    c = collector or _collector()
    return [f.kind for f in av.check(reply, user, c.evidence(), c.write_ok(), ANCHOR)]


def test_scn_val_01_grounded_schedule_has_no_flag():
    c = _collector(("schedule_event", "Evento criado: 2026-11-08T15:00:00 Reunião", True))
    assert _kinds("Pronto, agendei a reunião para amanhã às 15h (08/11).", collector=c) == []
    assert c.write_ok() is True


def test_scn_val_02_action_without_write_tool_is_flagged_reply_unchanged():
    assert _kinds("Pronto, agendei o dentista para sexta") == ["action_without_tool"]


def test_scn_val_03_unsourced_date_flagged_and_only_kind_stored(monkeypatch):
    # validate_turn anchors on the real clock; pin it so 23/11 stays outside the window.
    monkeypatch.setattr("tools.calendar_time.now_local", lambda: NOW)
    reply = "Seu dentista é em 23/11."
    assert _kinds(reply) == ["unsourced_date"]
    out = av.validate_turn(reply, "quando?", _collector(), channel="api", is_test=False)
    assert out == [{"kind": "unsourced_date"}]
    stored = json.dumps(out)
    assert "23" not in stored and "11" not in stored and "dentista" not in stored


def test_reminder_with_unknown_outcome_counts_as_write():
    c = _collector(("create_reminder", "ok", None))
    assert c.write_ok() is True
    assert _kinds("Anotei o lembrete.", collector=c) == []


def test_failed_write_tool_with_claim_is_flagged():
    c = _collector(("schedule_event", "erro", False))
    assert c.write_ok() is False
    assert _kinds("Agendei sua reunião.", collector=c) == ["action_without_tool"]


def test_mixed_failed_and_ok_write_is_not_ok():
    assert _collector(("schedule_event", "x", True), ("create_task", "y", False)).write_ok() is False


def test_non_write_tool_is_not_a_write():
    assert _collector(("list_calendar_events", "x", True)).write_ok() is False


def test_enviei_is_always_flagged_even_with_write_ok():
    c = _collector(("schedule_event", "ok", True))
    assert "action_without_tool" in _kinds("Enviei o convite.", collector=c)


def test_negated_claim_is_not_flagged():
    assert _kinds("Não criei nada ainda.") == []


def test_today_tomorrow_anchor_and_user_dates_are_not_flagged():
    assert _kinds("Hoje é 07/11 e amanhã 08/11.") == []
    assert _kinds("Fica para 25/12 então.", user="vamos marcar em 25/12 às 9h") == []
    assert _kinds("Às 9h então.", user="marque às 9:00") == []


def test_search_output_counts_as_source():
    c = _collector(("search_whatsapp_conversation", "Maria: nos vemos 23/11 às 18:30, pedido 4521", None))
    assert _kinds("Ela disse 23/11 às 18h30, pedido 4521.", collector=c) == []


def test_unsourced_number_and_short_numbers_ignored():
    assert _kinds("O valor é R$ 1.500,00") == ["unsourced_number"]
    assert _kinds("Você tem 12 tarefas e 7 e-mails.") == []
    c = _collector(("get_x", "total 1500", None))
    assert _kinds("O valor é R$ 1.500,00", collector=c) == []


def test_fingerprint_in_memory_only_and_not_exposed_as_text():
    c = _collector(("search_x", "Segredo: reunião 23/11 15:00 protocolo AB12345 valor 98765", None))
    ev = c.evidence()
    assert ev["dates"] == {"11-23"} and ev["times"] == {"15:00"}
    assert "98765" in ev["numbers"] and "ab12345" in ev["ids"]
    assert "Segredo" not in json.dumps({k: sorted(v) for k, v in ev.items()})
    assert all("Segredo" not in str(v) for v in c.tools())


def test_off_mode_skips(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "off")
    assert av.validate_turn("Agendei.", "", _collector(), channel="api", is_test=False) is None


def test_test_and_scheduled_turns_skipped(monkeypatch):
    monkeypatch.delenv("EVI_ANSWER_VALIDATION", raising=False)
    assert av.validate_turn("Agendei.", "", _collector(), channel="api", is_test=True) is None
    assert av.validate_turn("Agendei.", "", _collector(), channel="scheduled", is_test=False) is None
    assert av.validate_turn("Agendei.", "", _collector(), channel="api", is_test=False) == [
        {"kind": "action_without_tool"}
    ]


def test_rewrite_mode_validate_turn_still_returns_kinds_only(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    assert av.validate_turn("Agendei.", "", _collector(), channel="api", is_test=False) == [
        {"kind": "action_without_tool"}
    ]


def _apply(reply, collector=None, **kw):
    return av.apply_validation(
        reply, "", collector or _collector(), channel=kw.get("channel", "api"), is_test=kw.get("is_test", False)
    )


def test_scn_val_04_rewrite_swaps_action_claim_for_corrective_message(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    out, validation = _apply("Pronto, agendei o dentista para sexta.")
    assert out == av.CORRECTIVE_MESSAGE
    assert "dentista" not in out and "agendei" not in out.lower()
    assert validation == [{"kind": "action_without_tool", "rewritten": True}]


def test_scn_val_04_rewrite_with_only_unsourced_date_is_unchanged(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    reply = "A consulta e dia 23/11 as 15h."
    out, validation = _apply(reply)
    assert out == reply
    assert validation and all(v["kind"].startswith("unsourced_") and "rewritten" not in v for v in validation)


def test_rewrite_never_when_a_write_tool_succeeded(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    c = _collector(("schedule_event", "ok", True))
    out, validation = _apply("Enviei o convite.", c)  # "enviei" is always flagged
    assert out == "Enviei o convite."
    assert validation == [{"kind": "action_without_tool"}]


def test_shadow_and_default_do_not_rewrite(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "shadow")
    assert _apply("Agendei.")[0] == "Agendei."
    monkeypatch.delenv("EVI_ANSWER_VALIDATION", raising=False)
    out, validation = _apply("Agendei.")
    assert out == "Agendei." and validation == [{"kind": "action_without_tool"}]


def test_rewrite_skips_test_scheduled_and_off(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    assert _apply("Agendei.", is_test=True) == ("Agendei.", None)
    assert _apply("Agendei.", channel="scheduled") == ("Agendei.", None)
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "off")
    assert _apply("Agendei.") == ("Agendei.", None)


def test_rewrite_internal_failure_keeps_original_reply(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    with patch.object(av, "check", side_effect=RuntimeError("boom")):
        assert _apply("Agendei.") == ("Agendei.", None)
    c = _collector()
    with patch.object(c, "tools", side_effect=RuntimeError("boom")):
        out, _ = _apply("Agendei.", c)
    assert out == "Agendei."


def test_partial_write_success_only_flags(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    c = _collector(("create_task", "ok", True), ("schedule_event", "falhou", False))
    reply = "Criei a tarefa e agendei a reunião."
    out, validation = _apply(reply, c)
    assert out == reply
    assert validation == [{"kind": "action_without_tool"}]


def test_all_writes_failed_rewrites(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    c = _collector(("schedule_event", "falhou", False))
    assert _apply("Agendei a reunião.", c)[0] == av.CORRECTIVE_MESSAGE


def test_passive_and_enviado_flag_but_never_rewrite(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    for reply in ("O evento foi criado.", "O convite foi enviado ontem."):
        out, validation = _apply(reply)
        assert out == reply
        assert validation == [{"kind": "action_without_tool"}]
    assert _apply("Evento criado com sucesso.")[0] == av.CORRECTIVE_MESSAGE  # short opening may rewrite
    # a descriptive passive is not "always unproven" when a write tool succeeded
    c = _collector(("create_task", "ok", True))
    assert _kinds("Seu email foi enviado.", collector=c) == []
    assert _kinds("Mandei o recado.", collector=c) == ["action_without_tool"]


def test_rewrite_with_staged_delete_keeps_preview_and_shadow_ignores_it(monkeypatch):
    import main
    from services.session_memory import reset_for_tests
    from main import ChatRequest

    class G:
        def invoke(self, st, config=None):
            c = config["callbacks"][0]
            c.on_tool_start({"name": "delete_emails"}, "", run_id=1, name="delete_emails")
            c.on_tool_end("staged", run_id=1)
            c.on_tool_start({"name": "schedule_event"}, "", run_id=2, name="schedule_event")
            c.record_outcome("schedule_event", False)
            c.on_tool_end("erro", run_id=2)
            c.pending_preview = {"count": 1, "subjects": ["Seu pedido foi enviado"]}
            return {"messages": [], "final_answer": "Agendei a reunião."}

    main.app_state.graph = G()
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    reset_for_tests()
    with patch("db.insert_turn") as insert, patch("db.save_message"):
        out = main._chat_impl(ChatRequest(message="x", session_id="s-p"), "s-p", "api")
    assert out["response"].startswith(av.CORRECTIVE_MESSAGE)
    assert "Responda «sim» para confirmar." in out["response"] and "Seu pedido foi enviado" in out["response"]
    assert insert.call_args.kwargs["validation"] == [{"kind": "action_without_tool", "rewritten": True}]

    # shadow: the preview (third-party subjects) is not read, so "foi enviado" in it raises no flag
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "shadow")
    G.invoke = lambda self, st, config=None: (
        setattr(config["callbacks"][0], "pending_preview", {"count": 1, "subjects": ["Seu pedido foi enviado"]})
        or {"messages": [], "final_answer": "Pronto, só falta confirmar."}
    )
    reset_for_tests()
    with patch("db.insert_turn") as insert, patch("db.save_message"):
        main._chat_impl(ChatRequest(message="x", session_id="s-p"), "s-p", "api")
    assert insert.call_args.kwargs["validation"] == []


def _main_run(monkeypatch, reply):
    import main
    from services.session_memory import get_session_memory, reset_for_tests
    from main import ChatRequest

    reset_for_tests()
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    fake = type("G", (), {"invoke": lambda self, st, config=None: {"messages": [], "final_answer": reply}})()
    main.app_state.graph = fake
    with patch("db.insert_turn") as insert, patch("db.save_message") as save:
        out = main._chat_impl(ChatRequest(message="ja marcou?", session_id="s-r"), "s-r", "api")
    return out, insert, save, get_session_memory("s-r")


def test_scn_val_04_rewrite_reaches_reply_turn_log_persistence_and_memory(monkeypatch):
    monkeypatch.setenv("EVI_ANSWER_VALIDATION", "rewrite")
    out, insert, save, memory = _main_run(monkeypatch, "Pronto, agendei o dentista.")
    assert out["response"] == av.CORRECTIVE_MESSAGE
    kw = insert.call_args.kwargs
    assert kw["reply_text"] == av.CORRECTIVE_MESSAGE
    assert kw["validation"] == [{"kind": "action_without_tool", "rewritten": True}]
    assert [c.args[1:] for c in save.call_args_list] == [("user", "ja marcou?"), ("assistant", av.CORRECTIVE_MESSAGE)]
    assert all("agendei" not in str(m.content).lower() for m in memory.get_messages())
    assert memory.get_messages()[-1].content == av.CORRECTIVE_MESSAGE


def test_main_shadow_keeps_reply_everywhere(monkeypatch):
    monkeypatch.delenv("EVI_ANSWER_VALIDATION", raising=False)
    out, insert, save, memory = _main_run(monkeypatch, "Pronto, agendei o dentista.")
    assert out["response"] == "Pronto, agendei o dentista."
    assert insert.call_args.kwargs["validation"] == [{"kind": "action_without_tool"}]
    assert save.call_args_list[-1].args[2] == "Pronto, agendei o dentista."


def test_sim_override_only_under_evi_sim(monkeypatch, tmp_path):
    (tmp_path / ".sim-validation-mode").write_text("rewrite\n")
    monkeypatch.setenv("EVI_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("EVI_ANSWER_VALIDATION", raising=False)
    monkeypatch.delenv("EVI_SIM", raising=False)
    assert av.mode() == "shadow"
    monkeypatch.setenv("EVI_SIM", "1")
    assert av.mode() == "shadow"  # production-looking workspace: file ignored
    assert av._sim_override() is None
    sim_ws = tmp_path / "evi-sim-ws"  # a workspace outside /tmp/evi-sim-* is ignored too
    sim_ws.mkdir()
    (sim_ws / ".sim-validation-mode").write_text("rewrite")
    monkeypatch.setenv("EVI_WORKSPACE", str(sim_ws))
    assert av.mode() == "shadow"
    real_open = open
    monkeypatch.setenv("EVI_WORKSPACE", "/tmp/evi-sim-x")
    monkeypatch.setattr(
        "builtins.open", lambda path, *a, **k: real_open(sim_ws / ".sim-validation-mode", *a, **k)
    )
    assert av.mode() == "rewrite"


def test_internal_failure_returns_none_and_never_raises():
    with patch.object(av, "check", side_effect=RuntimeError("boom")):
        assert av.validate_turn("Agendei.", "", _collector(), channel="api", is_test=False) is None


# --- review round: recall, false positives, ReDoS ------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "O evento foi criado.",
        "Sua tarefa ficou agendada.",
        "Evento criado para amanhã.",
        "Lembrete agendado.",
        "Tarefa criada.",
        "Nota salva.",
        "Pronto, nota salva.",
        "Concluí a tarefa.",
        "Já foi enviado.",
    ],
)
def test_passive_and_opening_claims_are_flagged(reply):
    assert "action_without_tool" in _kinds(reply), reply


@pytest.mark.parametrize(
    "reply",
    [
        "Não foi criado nenhum evento.",
        "Ainda não foi agendado.",
        "Não sei se criei o lembrete.",
        "Sei lá se agendei isso.",
        "Quer que eu agende? O evento foi criado?",
        "Se o evento for criado eu aviso.",
        "Eu não criei nada.",
        "Isso eu já conclui hoje, nada a fazer.",  # no accent: not the claim verb
        "A reunião está agendada para as 10h.",  # descreve a agenda existente (não é ação deste turno)
        "O lembrete está salvo? Sim, está salvo.",
    ],
)
def test_negation_uncertainty_questions_not_flagged(reply):
    assert "action_without_tool" not in _kinds(reply), reply


def test_refused_write_tools_do_not_count_as_done():
    from services import write_guard

    c = TurnCollector(channel="telegram", user_text="")
    from services import turn_log

    tok = turn_log._current.set(c)
    try:
        c.on_tool_start({"name": "create_reminder"}, "", run_id=1, name="create_reminder")
        assert write_guard.check_user_request("create_reminder") == write_guard.NO_USER_REQUEST_MESSAGE
        c.on_tool_end("x", run_id=1)
        c.on_tool_start({"name": "delete_emails"}, "", run_id=2, name="delete_emails")
        write_guard.record_refusal("delete_emails", "needs_confirmation")
        c.on_tool_end("x", run_id=2)
    finally:
        turn_log._current.reset(tok)
    assert c.write_ok() is False
    assert [t["ok"] for t in c.tools()] == [False, False]
    assert "action_without_tool" in _kinds("Criei o lembrete para amanhã às 9h", collector=c)
    assert "action_without_tool" in _kinds("Apaguei os e-mails.", collector=c)


def test_guarded_write_blocked_records_failure():
    from services import turn_log, write_guard

    def create_task():
        return "done"

    wrapped = write_guard.guarded_write(create_task)
    c = TurnCollector(channel="job")
    tok = turn_log._current.set(c)
    try:
        c.on_tool_start({"name": "create_task"}, "", run_id=1, name="create_task")
        assert "bloque" in wrapped().lower() or wrapped() != "done"
        c.on_tool_end("x", run_id=1)
    finally:
        turn_log._current.reset(tok)
    assert c.write_ok() is False
    assert c.tools()[0]["ok"] is False and c.tools()[0]["reason"] == "blocked"


def test_fingerprint_is_linear_on_adversarial_input():
    import time

    for text in ("a-" * 10000, "abc_def-" * 2500, "1" * 20000, "1 2 " * 5000):
        t0 = time.monotonic()
        av.fingerprint(text)
        assert time.monotonic() - t0 < 0.5


def test_year_from_iso_date_is_sourced_number():
    c = _collector(("list_calendar_events", "Reunião 2027-03-04T10:00:00", None))
    assert _kinds("A reunião é em 04/03/2027.", collector=c) == []
    assert _kinds("Estamos em 2026.") == []  # anchor years


def test_phone_digits_match_across_formats():
    c = _collector(("search_contacts", "Maria: (11) 98765-4321", None))
    assert _kinds("O número dela é +5511987654321", collector=c) == []
    assert _kinds("O número dela é 11 98765-4321", collector=c) == []
    assert _kinds("O número dela é 11 91111-2222", collector=c) == ["unsourced_number"]


def test_anchor_reaches_back_14_days():
    assert _kinds("Foi em 24/10.") == []  # 14 days before 07/11
    assert _kinds("Foi em 20/10.") == ["unsourced_date"]


def test_utc_instant_is_also_read_in_evi_timezone(monkeypatch):
    monkeypatch.setenv("EVI_TIMEZONE", "America/Sao_Paulo")
    c = _collector(("list_calendar_events", "start 2026-12-24T01:30:00Z", None))
    # 01:30Z is 22:30 on 23/12 in São Paulo
    assert _kinds("Fica para 23/12 às 22h30.", collector=c) == []


def test_ambiguous_fractions_without_date_context_are_not_dates():
    assert _kinds("Nota 8/10 no restaurante.") == []
    assert _kinds("Atendem 24/7.") == []
    assert _kinds("Placar 3/4 ao final.") == []
    assert _kinds("Marcado para 5/12.") == ["unsourced_date"]  # "para" gives date context
    assert _kinds("Seu dentista (sexta (13/12)) e pronto.") == ["unsourced_date"]  # d>12


def test_main_survives_broken_validation_import(monkeypatch):
    import main
    from services.session_memory import reset_for_tests
    from unittest.mock import patch
    from main import ChatRequest

    reset_for_tests()
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setitem(sys.modules, "services.answer_validation", None)
    fake = type("G", (), {"invoke": lambda self, st, config=None: {"messages": [], "final_answer": "Oi."}})()
    main.app_state.graph = fake
    with patch("db.insert_turn") as insert:
        out = main._chat_impl(ChatRequest(message="oi", session_id="s-1"), "s-1", "api")
    assert out["response"] == "Oi."
    assert insert.call_args.kwargs["validation"] is None
