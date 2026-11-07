import os
import sys
import threading
import time
from pathlib import Path

import pytest
from unittest.mock import patch

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from services.chat_commands import try_chat_command  # noqa: E402
from services.session_lane import session_lane  # noqa: E402


def test_chat_command_status():
    out = try_chat_command("/status", session_id="test")
    assert out and "EVI status" in out


def test_session_lane_serializes():
    """Two turns on one session_id must never be inside the lane at once.

    The barrier belongs outside the lane — releasing both threads at the same
    instant so they genuinely contend. Putting it inside means the first holder
    waits for a thread the lock is keeping out, and the test only finishes when
    the barrier times out.
    """
    order: list[int] = []
    inside = 0
    overlapped = False
    guard = threading.Lock()
    start = threading.Barrier(2, timeout=5)

    def worker(n: int) -> None:
        nonlocal inside, overlapped
        start.wait()
        with session_lane("same"):
            with guard:
                inside += 1
                if inside > 1:
                    overlapped = True
            order.append(n)
            time.sleep(0.05)  # widen the window an unserialized lane would expose
            with guard:
                inside -= 1

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
        assert not t.is_alive()

    assert not overlapped, "two threads were inside the same lane at once"
    assert sorted(order) == [1, 2]


def test_session_lane_does_not_serialize_across_sessions():
    """Different session_ids must run concurrently — that is the whole point."""
    both_inside = threading.Barrier(2, timeout=5)
    errors: list[BaseException] = []

    def worker(session_id: str) -> None:
        try:
            with session_lane(session_id):
                # Only clears if the other session is inside its lane too.
                both_inside.wait()
        except BaseException as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=(sid,))
        for sid in ("lane-a", "lane-b")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
        assert not t.is_alive()

    assert not errors, f"sessions blocked each other: {errors}"


def test_feedback_commands_call_set_turn_feedback(monkeypatch):
    import db

    calls = []
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(
        db, "set_turn_feedback", lambda sid, fb, note=None: calls.append((sid, fb, note)) or 7
    )
    out = try_chat_command("/ruim marcou o dia errado", session_id="s1")
    assert out and "marcou o dia errado" in out and "\n" not in out
    out = try_chat_command("/bom", session_id="s1")
    assert out and "Anotado" in out
    assert calls == [("s1", "ruim", "marcou o dia errado"), ("s1", "bom", None)]


def test_feedback_without_turn_or_db_is_soft(monkeypatch):
    import db

    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(db, "set_turn_feedback", lambda *a, **k: None)
    assert try_chat_command("/bom", session_id="s1") == "Não encontrei um pedido anterior para avaliar."

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(db, "set_turn_feedback", boom)
    assert try_chat_command("/ruim x", session_id="s1") == "Não encontrei um pedido anterior para avaliar."


PG_URL = os.getenv("DATABASE_URL", "")


@pytest.mark.ephemeral_db
def test_feedback_scn_use_03_real_db(monkeypatch):
    """SCN-USE-03: /ruim <motivo> marks the latest non-command turn."""
    import db

    monkeypatch.setattr(db, "DATABASE_URL", PG_URL)
    db.init_db()
    sid = f"test-feedback-{time.time_ns()}"
    db.insert_turn(session_id=sid, channel="telegram", user_text="Crie uma reunião amanhã", is_test=True)
    db.insert_turn(session_id=sid, channel="telegram", user_text="/status", is_test=True)
    out = try_chat_command("/ruim marcou o dia errado", session_id=sid)
    assert out and "marcou o dia errado" in out
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT user_text, feedback, feedback_note FROM turn_log WHERE session_id=%s ORDER BY id",
            (sid,),
        )
        rows = cur.fetchall()
    assert rows[0] == ("Crie uma reunião amanhã", "ruim", "marcou o dia errado")
    assert rows[1][1] is None
    assert try_chat_command("/bom", session_id="nunca-existiu-xyz") == "Não encontrei um pedido anterior para avaliar."


_HELP_FLAGS = (
    "EVI_BRIEFING_ENABLED",
    "EVI_REMINDERS_ENABLED",
    "EVI_REPLY_DEBTS_ENABLED",
    "EVI_VOICE_ENABLED",
)


@pytest.fixture
def no_llm(monkeypatch):
    import llm

    def _boom(*a, **k):
        raise AssertionError("LLM must not be built for /ajuda")

    monkeypatch.setattr(llm, "build_llm", _boom)
    for f in _HELP_FLAGS:
        monkeypatch.delenv(f, raising=False)


@pytest.mark.parametrize(
    "text",
    [
        "/ajuda",
        "/help",
        "/AJUDA",
        "O que você pode fazer?",
        "o que voce pode fazer",
        "  O QUE VC PODE FAZER?!  ",
        "o que você sabe fazer?",
    ],
)
def test_help_variants_no_llm(no_llm, text):
    out = try_chat_command(text, session_id="t")
    assert out and "Marca reunião amanhã às 10h com a Ana" in out
    assert "/bom e /ruim" in out
    assert len(out.splitlines()) <= 12


def test_help_unrelated_question_not_intercepted(no_llm):
    assert try_chat_command("o que você pode fazer por mim hoje?", session_id="t") is None


def test_help_flags_off_hides_optional_items(no_llm):
    out = try_chat_command("/ajuda", session_id="t")
    for frag in ("esperando minha resposta", "Me lembra", "Confirma 2", "áudio"):
        assert frag not in out


def test_help_flags_on_shows_optional_items(no_llm, monkeypatch):
    for f in _HELP_FLAGS:
        monkeypatch.setenv(f, "true")
    out = try_chat_command("/help", session_id="t")
    for frag in ("esperando minha resposta", "Me lembra às 18h", "Confirma 2", "Pode mandar áudio"):
        assert frag in out
    assert len(out.splitlines()) <= 12


def test_grade_modelo_sends_document_without_llm():
    from services import contact_policy, study_csv
    from services.chat_commands import try_chat_command, try_policy_command

    assert try_chat_command("/grade modelo", session_id="t") is None  # handled in the owner-only path
    with patch("services.telegram_notify.send_document", return_value=True) as send:
        out = try_policy_command("/grade modelo", 7)
    assert isinstance(out, contact_policy.PolicyReply)
    assert send.call_args.args[0] == 7 and send.call_args.args[1] == "grade_exemplo.csv"
    assert send.call_args.args[2].decode() == study_csv.modelo_csv()
    assert "Enviei o modelo" in out.text


def test_grade_modelo_falls_back_to_text_when_upload_fails():
    from services import study_csv
    from services.chat_commands import try_policy_command

    with patch("services.telegram_notify.send_document", return_value=False):
        out = try_policy_command("/grade@evi_bot modelo", 7)
    assert study_csv.modelo_csv() in out.text and "Não consegui enviar" in out.text


def test_grade_modelo_not_matched_in_other_text():
    from services.chat_commands import try_policy_command

    with patch("services.telegram_notify.send_document") as send:
        try_policy_command("a grade modelo está pronta", 7)
        try_policy_command("/grade", 7)
    send.assert_not_called()


# ---------------------------------------------------------------- /estudos and /ajuda


def _fake_study(monkeypatch, sessions, material):
    import db
    from datetime import date as _d, datetime as _dt

    monkeypatch.setattr("tools.calendar_time.now_local", lambda: _dt(2026, 11, 7, 8, 0))
    monkeypatch.setattr(db, "list_study_sessions", lambda **k: sessions)
    monkeypatch.setattr(db, "list_study_material", lambda **k: material)
    return _d


def _s(key, disc, day, kind="aula", start="19:00"):
    from datetime import date, time

    h, m = map(int, start.split(":"))
    return {"key": key, "discipline": disc, "date": date(2026, 11, day), "start_time": time(h, m),
            "kind": kind, "status": "published"}


def test_estudos_lists_next_three_per_discipline_without_llm(monkeypatch):
    from services.chat_commands import try_policy_command

    sessions = [_s("p0", "Metodologia", 3)] + [_s(f"m{i}", "Metodologia", 8 + i) for i in range(5)]
    sessions.append(_s("c1", "Cálculo", 9, kind="prova", start="10:00"))
    material = [{"session_key": "m0", "discipline": "Metodologia", "indexed": "indexado"},
                {"session_key": "m1", "discipline": "Metodologia", "indexed": "sem_indice"},
                {"session_key": "m2", "discipline": "Metodologia", "indexed": "pendente"}]
    _fake_study(monkeypatch, sessions, material)
    out = try_policy_command("/estudos", 7).text
    assert "Metodologia" in out and "Cálculo" in out
    assert "08/11 19:00 aula" in out and "10/11 19:00 aula" in out
    assert "11/11" not in out  # only the next 3
    assert "09/11 10:00 prova" in out
    assert "3 materiais · 2 pendentes de indexação" in out
    assert "1 aula passada sem material" in out
    assert "<" not in out


def test_estudos_without_data(monkeypatch):
    from services.chat_commands import try_policy_command

    _fake_study(monkeypatch, [], [])
    out = try_policy_command("/estudos", 7).text
    assert out == "Nenhuma grade importada; envie um .csv (/grade modelo)"


def test_estudos_truncates_to_3500(monkeypatch):
    from services.chat_commands import try_policy_command

    sessions = [_s(f"k{i}", f"Disciplina número {i:03d} " + "x" * 40, 9) for i in range(200)]
    _fake_study(monkeypatch, sessions, [])
    out = try_policy_command("/estudos@evi_bot", 7).text
    assert len(out) <= 3500 and "… e mais" in out


def test_estudos_not_matched_in_other_text(monkeypatch):
    from services.chat_commands import try_policy_command

    out = try_policy_command("/estudos de hoje", 7)
    assert out is None or "Estudos\n" not in out.text


def test_ajuda_mentions_estudos():
    from services.help_text import build_help

    assert "/estudos" in build_help()
