"""SCN-DB-01 — Postgres persistence, exercised against a real database.

`agent/db.py` had no tests: the migrations, the ON CONFLICT dedupe and the
status transitions were only ever verified by running the product. These skip
without `DATABASE_URL`, and CI provides an ephemeral Postgres service.
"""

import datetime as dt
import sys
import uuid
from pathlib import Path

import pytest

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

# Every test here writes rows: run only against an ephemeral Postgres (see conftest.py).
pytestmark = pytest.mark.ephemeral_db


@pytest.fixture(scope="module", autouse=True)
def _schema():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    yield


def _uid() -> str:
    return uuid.uuid4().hex[:12]


# --- migrations -------------------------------------------------------------


def test_init_db_is_idempotent():
    """It runs on every startup; a second call must not raise."""
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.init_db()


def test_removed_dev_bridge_tables_are_not_recreated():
    """The dev bridge was removed; init_db must not bring its tables back."""
    import db

    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.tables "
                "WHERE table_name IN ('dev_jobs','dev_bridge_state') "
                "AND table_schema = current_schema()"
            )
            # Pre-existing installs may still carry them; a fresh CI database
            # must not, which is what this asserts.
            assert cur.fetchone()[0] == 0


# --- messages ---------------------------------------------------------------


def test_messages_round_trip_in_order():
    import db

    sid = f"test-{_uid()}"
    db.save_message(sid, "user", "primeira")
    db.save_message(sid, "assistant", "segunda")
    rows = db.load_recent_messages(sid, limit=10)
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[0]["content"] == "primeira", "oldest first after the reverse()"


def test_messages_are_scoped_to_the_session():
    import db

    a, b = f"test-{_uid()}", f"test-{_uid()}"
    db.save_message(a, "user", "de A")
    db.save_message(b, "user", "de B")
    assert [r["content"] for r in db.load_recent_messages(a)] == ["de A"]


def test_load_recent_respects_limit():
    import db

    sid = f"test-{_uid()}"
    for i in range(5):
        db.save_message(sid, "user", f"m{i}")
    assert len(db.load_recent_messages(sid, limit=2)) == 2


# --- pending commitments ----------------------------------------------------


def _insert(**kw):
    import db

    params = dict(
        source="test",
        source_id=f"src-{_uid()}",
        ctype="event",
        title="Reunião",
        event_date="2026-09-01",
        priority="normal",
    )
    params.update(kw)
    return db.insert_pending_commitment(**params), params["source_id"]


def test_insert_returns_the_new_id():
    rid, _ = _insert()
    assert isinstance(rid, int) and rid > 0


def test_duplicate_source_id_is_ignored():
    """ON CONFLICT DO NOTHING is what stops a replayed webhook double-queueing."""
    import db

    rid, source_id = _insert()
    again = db.insert_pending_commitment(
        source="test", source_id=source_id, ctype="event", title="Duplicada"
    )
    assert again is None


def test_same_source_id_under_a_different_source_is_allowed():
    import db

    _, source_id = _insert()
    other = db.insert_pending_commitment(
        source="outra-origem", source_id=source_id, ctype="event", title="X"
    )
    assert other is not None


def test_confirm_sets_status_and_audit_columns():
    import db

    rid, _ = _insert()
    assert db.update_commitment_status(rid, "scheduled", confirmed_via="chat") is True
    row = next(r for r in db.list_scheduled_today(limit=200) if r["id"] == rid)
    assert row["status"] == "scheduled"
    assert row["confirmed_via"] == "chat"
    assert row["confirmed_at"] is not None


def test_status_update_only_applies_to_pending():
    """Guards against a double confirm silently rewriting an audited row."""
    import db

    rid, _ = _insert()
    assert db.update_commitment_status(rid, "scheduled", confirmed_via="chat") is True
    assert db.update_commitment_status(rid, "dismissed") is False


def test_past_commitments_are_hidden_by_default():
    import db

    rid, _ = _insert(event_date="2020-01-01")
    ids = [r["id"] for r in db.list_pending_commitments(limit=500)]
    assert rid not in ids
    ids_all = [r["id"] for r in db.list_pending_commitments(limit=500, include_past=True)]
    assert rid in ids_all


# --- needs_eval queue (evi-promise-context) ---------------------------------


def _needs_eval(next_eval_at=None, **kw):
    now = dt.datetime.now(dt.timezone.utc)
    return _insert(
        ctype="promise",
        event_date=None,
        due_date="2099-01-01",
        status="needs_eval",
        next_eval_at=next_eval_at or now - dt.timedelta(minutes=1),
        msg_ts=now - dt.timedelta(minutes=31),
        **kw,
    )


def test_needs_eval_columns_exist_and_migration_idempotent():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.init_db()
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'pending_commitments'"
        )
        cols = {r[0] for r in cur.fetchall()}
    assert {"next_eval_at", "eval_attempts", "msg_ts"} <= cols


def test_scn_debt_12_needs_eval_is_never_listed():
    import db

    rid, _ = _needs_eval()
    assert rid not in [r["id"] for r in db.list_pending_commitments(limit=500)]
    assert rid not in [r["id"] for r in db.list_pending_commitments(limit=500, include_past=True)]
    before = db.count_unnotified_pending()
    _needs_eval()
    assert db.count_unnotified_pending() == before


def test_list_promises_to_evaluate_only_due_needs_eval():
    import db

    now = dt.datetime.now(dt.timezone.utc)
    due, _ = _needs_eval()
    later, _ = _needs_eval(next_eval_at=now + dt.timedelta(hours=1))
    plain, _ = _insert()
    ids = [r["id"] for r in db.list_promises_to_evaluate(now, 500)]
    assert due in ids and later not in ids and plain not in ids


def test_finish_promise_evaluation_sets_status_title_due_once():
    import db

    rid, _ = _needs_eval()
    assert db.finish_promise_evaluation(rid, "pending", title="Mandar a proposta", due_date="2099-02-02")
    row = next(r for r in db.list_pending_commitments(limit=500, include_past=True) if r["id"] == rid)
    assert row["title"] == "Mandar a proposta" and row["due_date"] == "2099-02-02"
    assert db.finish_promise_evaluation(rid, "dismissed") is False  # no longer needs_eval


def test_finish_without_title_keeps_existing_values():
    import db

    rid, _ = _needs_eval()
    assert db.finish_promise_evaluation(rid, "pending")
    row = next(r for r in db.list_pending_commitments(limit=500, include_past=True) if r["id"] == rid)
    assert row["title"] == "Reunião" and row["due_date"] == "2099-01-01"


def test_bump_promise_eval_reschedules_and_counts_attempts():
    import db

    now = dt.datetime.now(dt.timezone.utc)
    rid, _ = _needs_eval()
    assert db.bump_promise_eval(rid, now + dt.timedelta(minutes=30))
    assert rid not in [r["id"] for r in db.list_promises_to_evaluate(now, 500)]
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT eval_attempts FROM pending_commitments WHERE id = %s", (rid,))
        assert cur.fetchone()[0] == 1


def _promise(**kw):
    return _insert(source="whatsapp_from_me", ctype="promise", event_date=None,
                   source_chat="5511@s.whatsapp.net", **kw)


def test_sweep_helpers_select_mark_and_guard():
    import db

    now = dt.datetime.now(dt.timezone.utc)
    ok, _ = _promise()
    swept, _ = _promise()
    other_src, _ = _insert(ctype="promise", event_date=None, source_chat="x@s.whatsapp.net")
    old, _ = _promise()
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE pending_commitments SET created_at = NOW() - interval '20 days' WHERE id = %s", (old,))
        conn.commit()
    assert db.mark_promise_swept(swept, now - dt.timedelta(hours=2))
    ids = [r["id"] for r in db.list_promises_to_sweep(now, 500)]
    assert ok in ids and swept not in ids and other_src not in ids and old not in ids
    later = now + dt.timedelta(hours=21)
    assert swept in [r["id"] for r in db.list_promises_to_sweep(later, 500)]
    assert db.mark_promise_done_by_sweep(ok) is True
    assert db.mark_promise_done_by_sweep(ok) is False  # guarded by status='pending'
    assert ok not in [r["id"] for r in db.list_promises_to_sweep(now, 500)]


def test_reeval_helpers_guarded_by_pending():
    import db

    rid, _ = _promise()
    assert rid in [r["id"] for r in db.list_pending_promises(5000)]
    assert db.update_pending_promise(rid, "Novo título", "2099-03-03")
    row = next(r for r in db.list_pending_promises(5000) if r["id"] == rid)
    assert row["title"] == "Novo título" and row["due_date"] == "2099-03-03"
    assert db.finish_pending_promise(rid, "dismissed", "auto-eval")
    assert db.finish_pending_promise(rid, "done", "auto-eval") is False
    assert db.update_pending_promise(rid, "x", None) is False


def test_scn_debt_12_expired_row_with_past_due_is_listed_after_clear_due():
    import db

    rid, _ = _needs_eval(raw_text="te mando amanhã")
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE pending_commitments SET due_date = '2020-01-01' WHERE id = %s", (rid,))
        conn.commit()
    assert db.finish_promise_evaluation(rid, "pending", clear_due=True)
    row = next(r for r in db.list_pending_commitments(limit=500) if r["id"] == rid)
    assert row["due_date"] is None and row["raw_text"] == "te mando amanhã"


def test_release_needs_eval_makes_rows_pending_and_clears_past_due():
    import db

    past, _ = _needs_eval()
    future, _ = _needs_eval()
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE pending_commitments SET due_date = '2020-01-01' WHERE id = %s", (past,))
        conn.commit()
    assert db.release_needs_eval() >= 2
    ids = {r["id"]: r for r in db.list_pending_commitments(limit=500)}
    assert past in ids and ids[past]["due_date"] is None
    assert future in ids and ids[future]["due_date"] == "2099-01-01"


def test_chat_listings_hide_needs_eval_and_auto_eval_dismissed():
    import db

    chat = f"{_uid()}@s.whatsapp.net"
    hidden, _ = _needs_eval(source_chat=chat)
    rejected, _ = _needs_eval(source_chat=chat)
    shown, _ = _insert(source_chat=chat)
    assert db.finish_promise_evaluation(rejected, "dismissed", confirmed_via="auto-eval")
    assert [r["id"] for r in db.list_commitments_for_chat(chat)] == [shown]
    assert [r["id"] for r in db.list_commitments_for_chat_since(chat)] == [shown]
    assert hidden not in [r["id"] for r in db.list_commitments_for_chat(chat)]


def test_action_rates_exclude_needs_eval_and_llm_rejected_promises():
    import db

    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    base = db.action_rates_by_type(since, until, 1.0)["promise"]["shown"]
    rid, _ = _needs_eval(source="whatsapp_from_me")
    assert db.action_rates_by_type(since, until, 1.0)["promise"]["shown"] == base  # needs_eval
    db.finish_promise_evaluation(rid, "dismissed", confirmed_via="auto-eval")
    out = db.action_rates_by_type(since, until, 1.0)["promise"]
    assert out["shown"] == base  # LLM rejection: not shown, not acted


def test_urgent_sorts_before_normal():
    import db

    normal, _ = _insert(priority="normal", title="normal", event_date="2026-12-31")
    urgent, _ = _insert(priority="urgent", title="urgente", event_date="2026-12-31")
    order = [r["id"] for r in db.list_pending_commitments(limit=500)]
    assert order.index(urgent) < order.index(normal)


def test_raw_text_is_truncated_not_rejected():
    rid, _ = _insert(raw_text="x" * 5000)
    assert rid is not None


# --- contacts ---------------------------------------------------------------


def test_upsert_merges_aliases_without_duplicating():
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    db.upsert_whatsapp_contact(jid, display_name="Pedro", aliases=["PN"])
    db.upsert_whatsapp_contact(jid, aliases=["pn", "Pedrão"])
    row = db.get_whatsapp_contact(jid)
    assert row["display_name"] == "Pedro", "an omitted field must not be wiped"
    lowered = [a.lower() for a in row["aliases"]]
    assert lowered.count("pn") == 1, "alias merge is case-insensitive"
    assert "pedrão" in lowered


def test_name_source_is_recorded_and_defaults_to_user():
    """SCN-NAME-02: who set a name is stored; an unlabeled display_name is the user's."""
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    db.upsert_whatsapp_contact(jid, whatsapp_label="PN")
    assert db.get_whatsapp_contact(jid)["name_source"] is None
    db.upsert_whatsapp_contact(jid, display_name="Ana", name_source="agenda")
    assert db.get_whatsapp_contact(jid)["name_source"] == "agenda"
    db.upsert_whatsapp_contact(jid, aliases=["x"])
    assert db.get_whatsapp_contact(jid)["name_source"] == "agenda", "unrelated writes keep it"
    db.upsert_whatsapp_contact(jid, display_name="Ana Maria")
    assert db.get_whatsapp_contact(jid)["name_source"] == "user"


def test_backfill_marks_existing_names_as_user_and_is_idempotent():
    import db

    named, bare = f"{_uid()}@s.whatsapp.net", f"{_uid()}@s.whatsapp.net"
    db.upsert_whatsapp_contact(named, display_name="Antigo")
    db.upsert_whatsapp_contact(bare, whatsapp_label="PN")
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE whatsapp_contacts SET name_source = NULL WHERE jid = %s", (named,))
        conn.commit()
    assert db.backfill_name_source() >= 1
    assert db.get_whatsapp_contact(named)["name_source"] == "user"
    assert db.get_whatsapp_contact(bare)["name_source"] is None
    assert db.backfill_name_source() == 0


def test_upsert_guard_refuses_to_overwrite_a_user_name_under_the_lock():
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    db.upsert_whatsapp_contact(jid, display_name="Do Usuário")  # source -> user
    ok = db.upsert_whatsapp_contact(
        jid, display_name="Agenda", name_source="agenda",
        only_if_name_source_in=(None, "agenda", "vcard"),
    )
    assert ok is False
    assert db.get_whatsapp_contact(jid)["display_name"] == "Do Usuário"
    other = f"{_uid()}@s.whatsapp.net"
    assert db.upsert_whatsapp_contact(
        other, display_name="Agenda", name_source="agenda",
        only_if_name_source_in=(None, "agenda", "vcard"),
    ) is True


def test_upsert_ignores_an_empty_jid():
    import db

    db.upsert_whatsapp_contact("")  # must not raise


def test_get_unknown_contact_returns_none():
    import db

    assert db.get_whatsapp_contact(f"{_uid()}@s.whatsapp.net") is None


# --- tool snapshots ---------------------------------------------------------


def test_tool_snapshots_round_trip_newest_first():
    import db

    sid = f"snap-{_uid()}"
    db.save_tool_snapshot(sid, "summarize_inbox", {"n": 1})
    db.save_tool_snapshot(sid, "summarize_inbox", {"n": 2})
    rows = db.load_tool_snapshots(sid, limit=5)
    assert rows[0]["payload"]["n"] == 2
    assert isinstance(rows[0]["created_at"], str), "must be JSON-serialisable"


# --- turn_log / probe_log (SCN-USE-01) ---------------------------------------


def _window():
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    return now - timedelta(minutes=5), now + timedelta(minutes=5)


@pytest.mark.ephemeral_db
def test_turn_log_migration_idempotent_and_insert_list():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.reset_db_init_for_tests()
    db.init_db()
    sid = f"test-{_uid()}"
    tools = [{"name": "calendar", "ok": True, "reason": None, "ms": 12}]
    tid = db.insert_turn(
        session_id=sid, channel="api", user_text="oi", reply_text="x" * 3000,
        tools=tools, latency_ms=5, llm_calls=2,
    )
    since, until = _window()
    rows = [r for r in db.list_turns(since, until) if r["session_id"] == sid]
    assert [r["id"] for r in rows] == [tid]
    assert rows[0]["tools"] == tools
    assert len(rows[0]["reply_text"]) == 2000
    assert rows[0]["signals"] == {}


@pytest.mark.ephemeral_db
def test_turn_log_excludes_test_by_default():
    import db

    sid = f"test-{_uid()}"
    db.insert_turn(session_id=sid, channel="api", user_text="t", is_test=True)
    since, until = _window()
    assert not [r for r in db.list_turns(since, until) if r["session_id"] == sid]
    assert [r for r in db.list_turns(since, until, include_test=True) if r["session_id"] == sid]


@pytest.mark.ephemeral_db
def test_feedback_targets_latest_non_command_turn():
    import db

    sid = f"test-{_uid()}"
    first = db.insert_turn(session_id=sid, channel="telegram", user_text="agenda?")
    second = db.insert_turn(session_id=sid, channel="telegram", user_text="e amanhã?")
    db.insert_turn(session_id=sid, channel="telegram", user_text="/ruim")
    assert db.set_turn_feedback(sid, "ruim", "errou") == second
    assert db.get_turn(second)["feedback"] == "ruim"
    assert db.get_turn(second)["feedback_note"] == "errou"
    assert db.get_turn(first)["feedback"] is None
    assert db.set_turn_feedback(f"none-{_uid()}", "bom") is None


@pytest.mark.ephemeral_db
def test_session_turns_around_and_signals():
    import db

    sid = f"test-{_uid()}"
    a = db.insert_turn(session_id=sid, channel="api", user_text="a")
    b = db.insert_turn(session_id=sid, channel="api", user_text="b")
    c = db.insert_turn(session_id=sid, channel="api", user_text="c")
    around = db.get_session_turns_around(b)
    assert around["prev"]["id"] == a and around["next"]["id"] == c
    assert db.get_session_turns_around(a)["prev"] is None
    assert db.get_session_turns_around(c)["next"] is None
    db.update_turn_signals(b, {"repeat": True})
    assert db.get_turn(b)["signals"] == {"repeat": True}
    assert db.get_turn(-1) is None


@pytest.mark.ephemeral_db
def test_probe_log_notified_flag():
    import datetime as dt

    import db

    day = dt.date(2099, 1, 1)
    chk = f"chk-{_uid()}"
    db.insert_probe(day, chk, False, "timeout", 900)
    assert not db.probe_already_notified(day, chk)
    db.mark_probe_notified(day, chk)
    assert db.probe_already_notified(day, chk)
    assert not db.probe_already_notified(dt.date(2099, 1, 2), chk)
    rows = [r for r in db.list_probes(day, day) if r["check_name"] == chk]
    assert rows and rows[0]["ok"] is False and rows[0]["reason"] == "timeout"


def test_record_source_keeps_first_down_since_and_ok_clears():
    import db

    src = f"src-{_uid()}"
    t1 = dt.datetime(2030, 1, 1, 10, 0, tzinfo=dt.timezone.utc)
    t2 = dt.datetime(2030, 1, 2, 10, 0, tzinfo=dt.timezone.utc)
    t3 = dt.datetime(2030, 1, 3, 10, 0, tzinfo=dt.timezone.utc)

    def row():
        return next((r for r in db.list_sources_down() if r["source"] == src), None)

    db.record_source(src, True, now=t1)
    assert row() is None
    db.record_source(src, False, "disconnected", now=t2)
    assert row()["down_since"] == t2 and row()["reason"] == "disconnected"
    db.record_source(src, False, "upstream_error", now=t3)
    assert row()["down_since"] == t2 and row()["reason"] == "upstream_error"
    db.record_source(src, True, now=t3)
    assert row() is None
    db.record_source(src, False, "disconnected", now=t3)
    assert row()["down_since"] == t3  # new outage restarts the clock


def test_record_source_first_fail_sets_down_since():
    import db

    src = f"src-{_uid()}"
    db.record_source(src, False, "oauth")
    r = next(r for r in db.list_sources_down() if r["source"] == src)
    assert r["down_since"] is not None and r["ok"] is False


def test_clear_source_down_only_touches_a_down_row():
    import db

    src = f"src-{_uid()}"
    assert db.clear_source_down(src) is False  # no row: nothing created
    db.record_source(src, False, "http_error")
    assert db.clear_source_down(src) is True
    assert not any(r["source"] == src for r in db.list_sources_down())
    assert db.clear_source_down(src) is False  # already ok


# --- briefing_log (evi-morning-briefing) ---------------------------------------


@pytest.fixture
def briefing_days():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    days = [dt.date(2001, 1, 1), dt.date(2001, 1, 2), dt.date(2001, 1, 3)]

    def _clean():
        with db._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM briefing_log WHERE day = ANY(%s)", (days,))
            conn.commit()

    _clean()
    yield days
    _clean()


@pytest.mark.ephemeral_db
def test_briefing_migration_idempotent(briefing_days):
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.reset_db_init_for_tests()
    db.init_db()
    assert db.get_briefing(briefing_days[0], "morning") is None


@pytest.mark.ephemeral_db
def test_briefing_unique_and_failed_send_can_retry(briefing_days):
    import db

    day = briefing_days[0]
    assert not db.briefing_sent_today(day, "morning")
    id1 = db.record_briefing(day, "morning", False, {"agenda": {"count": 0, "error": "boom"}})
    assert not db.briefing_sent_today(day, "morning")  # ok=false does not block a retry
    id2 = db.record_briefing(day, "morning", True, {"agenda": {"count": 3, "error": None}})
    assert id2 == id1  # UPSERT, not a second row
    assert db.briefing_sent_today(day, "morning")
    row = db.get_briefing(day, "morning")
    assert row["ok"] is True and row["sections"]["agenda"]["count"] == 3
    # force resend overwrites too
    db.record_briefing(day, "morning", True, {"agenda": {"count": 5, "error": None}})
    assert db.get_briefing(day, "morning")["sections"]["agenda"]["count"] == 5
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM briefing_log WHERE day = %s AND kind = 'morning'", (day,))
            assert cur.fetchone()[0] == 1


@pytest.mark.ephemeral_db
def test_briefing_sent_today_scoped_by_day_and_kind(briefing_days):
    import db

    d1, d2, _ = briefing_days
    db.record_briefing(d1, "morning", True, {})
    assert db.briefing_sent_today(d1, "morning")
    assert not db.briefing_sent_today(d1, "evening")
    assert not db.briefing_sent_today(d2, "morning")


@pytest.mark.ephemeral_db
def test_briefing_feedback_last_tap_wins_scn_ux_09(briefing_days):
    import db

    day = briefing_days[0]
    assert db.set_briefing_feedback(day, "morning", "down") is False  # no such row yet
    db.record_briefing(day, "morning", True, {})
    assert db.get_briefing(day, "morning")["feedback"] is None
    assert db.set_briefing_feedback(day, "morning", "down") is True
    assert db.set_briefing_feedback(day, "morning", "up") is True
    assert db.get_briefing(day, "morning")["feedback"] == "up"
    assert db.set_briefing_feedback(day, "morning", "meh") is False  # only up/down
    assert db.get_briefing(day, "morning")["feedback"] == "up"
    assert db.get_briefing(day, "evening") is None  # other kind untouched


@pytest.mark.ephemeral_db
def test_mark_briefing_replied_first_mark_only(briefing_days):
    import db

    day = briefing_days[2]
    assert db.mark_briefing_replied(day, "morning") is False  # no row
    db.record_briefing(day, "morning", True, {})
    assert db.get_briefing(day, "morning")["replied_at"] is None
    assert db.mark_briefing_replied(day, "morning") is True
    first = db.get_briefing(day, "morning")["replied_at"]
    assert first is not None
    assert db.mark_briefing_replied(day, "morning") is False
    assert db.get_briefing(day, "morning")["replied_at"] == first


@pytest.mark.ephemeral_db
def test_claim_briefing_atomic_and_stale_reclaim(briefing_days):
    import db

    day = briefing_days[0]
    first = db.claim_briefing(day, "morning")
    assert first is not None
    assert db.claim_briefing(day, "morning") is None  # in progress
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE briefing_log SET sent_at = now() - interval '11 minutes' "
                        "WHERE day = %s AND kind = 'morning'", (day,))
        conn.commit()
    assert db.claim_briefing(day, "morning") == first  # stale -> reclaimable
    db.record_briefing(day, "morning", True, {})
    assert db.claim_briefing(day, "morning") is None  # already sent
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE briefing_log SET sent_at = now() - interval '1 hour' "
                        "WHERE day = %s AND kind = 'morning'", (day,))
        conn.commit()
    assert db.claim_briefing(day, "morning") is None  # ok rows are never reclaimed


@pytest.mark.ephemeral_db
def test_failed_attempt_does_not_downgrade_ok_or_clear_replied(briefing_days):
    import db

    day = briefing_days[1]
    db.record_briefing(day, "morning", True, {})
    assert db.mark_briefing_replied(day, "morning") is True
    db.record_briefing(day, "morning", False, {"x": 1})
    row = db.get_briefing(day, "morning")
    assert row["ok"] is True and row["replied_at"] is not None
    db.record_briefing(day, "morning", True, {})  # successful resend resets
    assert db.get_briefing(day, "morning")["replied_at"] is None


@pytest.mark.ephemeral_db
def test_mark_briefing_replied_window(briefing_days):
    import db

    d1, d2, d3 = briefing_days
    db.record_briefing(d1, "evening", True, {})
    db.record_briefing(d2, "morning", True, {})
    db.record_briefing(d3, "morning", False, {})
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE briefing_log SET sent_at = now() - interval '4 hours' "
                        "WHERE day = %s", (d2,))
        conn.commit()
    assert db.mark_briefing_replied_window(hours=3) == ["evening"]
    assert db.mark_briefing_replied_window(hours=3) == []


@pytest.mark.ephemeral_db
def test_failed_send_releases_claim_for_immediate_retry(briefing_days):
    import db

    day = briefing_days[2]
    assert db.claim_briefing(day, "evening") is not None
    db.record_briefing(day, "evening", False, {})
    assert db.claim_briefing(day, "evening") is not None


# --- reminders (evi-reminders) ---------------------------------------------


@pytest.fixture
def rem_ids():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    ids: list = []
    yield ids
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM reminder_fires WHERE reminder_id = ANY(%s)", (ids,))
            cur.execute("DELETE FROM reminders WHERE id = ANY(%s)", (ids,))
        conn.commit()


def _mk(ids, due, repeat=None, text="x"):
    import db

    rid = db.create_reminder(text, due, repeat, f"chat-{_uid()}", "agent")
    ids.append(rid)
    return rid


def _t(minutes):
    from datetime import datetime, timedelta, timezone

    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


@pytest.mark.ephemeral_db
def test_reminders_migration_twice_and_create_get_list(rem_ids):
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.reset_db_init_for_tests()
    db.init_db()
    rid = _mk(rem_ids, _t(60), repeat="daily", text="beber agua")
    row = db.get_reminder(rid)
    assert row["status"] == "pending" and row["repeat"] == "daily"
    assert row["due_at"].tzinfo is not None
    assert db.get_reminder(-1) is None
    assert rid in [r["id"] for r in db.list_reminders(chat_id=row["chat_id"])]
    assert db.list_reminders(chat_id=row["chat_id"], statuses=("sent",)) == []


@pytest.mark.ephemeral_db
def test_scn_rem_02_concurrent_claims_are_disjoint(rem_ids):
    """SCN-REM-02: two ticks claiming at once never get the same reminder id."""
    import threading

    import db

    ids = [_mk(rem_ids, _t(-10 + i * 0.01)) for i in range(30)]
    barrier = threading.Barrier(2)
    results: list = [None, None]

    def tick(i):
        barrier.wait()
        results[i] = {r["id"] for r in db.claim_due(_t(1), limit=30) if r["id"] in ids}

    threads = [threading.Thread(target=tick, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results[0].isdisjoint(results[1])
    assert results[0] | results[1] == set(ids)
    assert all(db.get_reminder(i)["status"] == "firing" for i in ids)


@pytest.mark.ephemeral_db
def test_claim_due_only_due_pending_ordered(rem_ids):
    import db

    late = _mk(rem_ids, _t(-30))
    soon = _mk(rem_ids, _t(-5))
    future = _mk(rem_ids, _t(60))
    got = [r["id"] for r in db.claim_due(_t(0), limit=1000) if r["id"] in rem_ids]
    assert got == [late, soon]
    assert db.get_reminder(future)["status"] == "pending"
    assert db.get_reminder(late)["claimed_at"] is not None
    assert [r for r in db.claim_due(_t(0)) if r["id"] in rem_ids] == []


@pytest.mark.ephemeral_db
def test_finish_fired_one_off_vs_recurring(rem_ids):
    import db

    one = _mk(rem_ids, _t(-1))
    rec = _mk(rem_ids, _t(-1), repeat="daily")
    db.claim_due(_t(0), limit=1000)
    fired = _t(0)
    db.finish_fired(one, fired, 42)
    row = db.get_reminder(one)
    assert row["status"] == "sent" and row["drift_s"] == 42 and row["fired_at"] is not None
    nxt = _t(24 * 60)
    db.finish_fired(rec, fired, 7, next_due_at=nxt)
    row = db.get_reminder(rec)
    assert row["status"] == "pending" and row["due_at"] == nxt and row["drift_s"] == 7
    assert row["fired_at"] is not None


@pytest.mark.ephemeral_db
def test_release_and_requeue_stuck(rem_ids):
    import db

    a = _mk(rem_ids, _t(-1))
    b = _mk(rem_ids, _t(-1))
    db.claim_due(_t(0), limit=1000)
    db.release_reminder(a)
    assert db.get_reminder(a)["status"] == "pending"
    assert db.requeue_stuck(older_than_minutes=5) >= 0
    assert db.get_reminder(b)["status"] == "firing"  # fresh claim not requeued
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE reminders SET claimed_at = now() - interval '10 minutes' "
                        "WHERE id = %s", (b,))
        conn.commit()
    assert db.requeue_stuck(older_than_minutes=5) >= 1
    assert db.get_reminder(b)["status"] == "pending"


@pytest.mark.ephemeral_db
def test_snooze_complete_cancel(rem_ids):
    import db

    r = _mk(rem_ids, _t(-1))
    db.claim_due(_t(0), limit=1000)
    assert db.snooze_reminder(r, _t(10)) is False  # firing: not snoozable
    db.finish_fired(r, _t(0), 1)
    until = _t(15)
    assert db.snooze_reminder(r, until) is True
    row = db.get_reminder(r)
    assert row["status"] == "pending" and row["snooze_until"] == until
    assert db.cancel_reminder(r) is True
    assert db.get_reminder(r)["status"] == "cancelled"
    assert db.cancel_reminder(r) is False
    assert db.snooze_reminder(r, _t(5)) is False
    assert db.complete_reminder(r) is None

    one = _mk(rem_ids, _t(60))
    assert db.complete_reminder(one) == {"recurring": False, "next_due_at": None}
    assert db.get_reminder(one)["status"] == "done"


@pytest.mark.ephemeral_db
def test_complete_recurring_only_acknowledges(rem_ids):
    import db

    due = _t(60)
    rec = _mk(rem_ids, due, repeat="weekly")
    res = db.complete_reminder(rec)
    assert res["recurring"] is True and res["next_due_at"] == due
    row = db.get_reminder(rec)
    assert row["status"] == "pending" and row["due_at"] == due
    assert db.cancel_reminder(rec) is True  # only cancel stops the series
    assert db.get_reminder(rec)["status"] == "cancelled"


@pytest.mark.ephemeral_db
def test_snooze_recurring_keeps_series_and_claims_on_snooze_time(rem_ids):
    """daily 08:00 + 'adia 1h': fires at the snooze time, due_at (series) untouched."""
    import db

    rec = _mk(rem_ids, _t(-1), repeat="daily")
    db.claim_due(_t(0), limit=1000)
    tomorrow = _t(24 * 60)
    db.finish_fired(rec, _t(0), 1, next_due_at=tomorrow)
    snooze = _t(30)
    assert db.snooze_reminder(rec, snooze) is True
    row = db.get_reminder(rec)
    assert row["due_at"] == tomorrow and row["snooze_until"] == snooze
    assert [r for r in db.claim_due(_t(10), limit=1000) if r["id"] == rec] == []
    got = [r for r in db.claim_due(_t(31), limit=1000) if r["id"] == rec]
    assert len(got) == 1 and got[0]["snooze_until"] == snooze
    db.finish_fired(rec, _t(31), 5, next_due_at=got[0]["due_at"])
    row = db.get_reminder(rec)
    assert row["status"] == "pending" and row["snooze_until"] is None and row["due_at"] == tomorrow


@pytest.mark.ephemeral_db
def test_finish_fired_requires_firing_and_chat_filter(rem_ids):
    import db

    r = _mk(rem_ids, _t(60))  # pending, never claimed
    assert db.finish_fired(r, _t(0), 1) is False
    assert db.get_reminder(r)["status"] == "pending"
    chat = db.get_reminder(r)["chat_id"]
    assert db.snooze_reminder(r, _t(5), chat_id="other") is False
    assert db.cancel_reminder(r, chat_id="other") is False
    assert db.complete_reminder(r, chat_id="other") is None
    assert db.snooze_reminder(r, _t(5), chat_id=chat) is True
    assert db.complete_reminder(r, chat_id=chat)["recurring"] is False


@pytest.mark.ephemeral_db
def test_fail_reminder(rem_ids):
    import db

    r = _mk(rem_ids, _t(-1))
    db.claim_due(_t(0), limit=1000)
    db.fail_reminder(r)
    assert db.get_reminder(r)["status"] == "failed"
    assert [x for x in db.claim_due(_t(5), limit=1000) if x["id"] == r] == []


@pytest.mark.ephemeral_db
def test_reminder_stats(rem_ids):
    import db

    ids = [_mk(rem_ids, _t(-1)) for _ in range(4)]
    db.claim_due(_t(0), limit=1000)
    for rid, d in zip(ids, (1, 2, 400, 3)):
        db.finish_fired(rid, _t(0), d)
    since, until = _window()
    st = db.reminder_stats(since, until)
    assert st["created"] >= 4 and st["fired"] >= 4 and st["late"] >= 1
    assert {1, 2, 400, 3} <= set(st["drifts"]) and st["p95_drift_s"] >= 3


@pytest.mark.ephemeral_db
def test_reminder_stats_counts_every_recurring_fire(rem_ids):
    """A recurring row is overwritten on each fire; reminder_fires keeps each occurrence."""
    import db

    rec = _mk(rem_ids, _t(-1), repeat="daily")
    since, until = _window()
    before = db.reminder_stats(since, until)
    for d, nxt in ((10, 60), (500, 120), (2, 180)):
        db.claim_due(_t(0), limit=1000)
        db.finish_fired(rec, _t(0), d, next_due_at=_t(-1) if nxt != 180 else _t(nxt))
    st = db.reminder_stats(since, until)
    assert st["fired"] - before["fired"] == 3
    assert st["late"] - before["late"] == 1
    assert {10, 500, 2} <= set(st["drifts"])
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM reminder_fires WHERE reminder_id = ANY(%s)", (rem_ids,))
        conn.commit()


@pytest.mark.ephemeral_db
def test_create_reminder_stores_monthly_anchor_day(rem_ids):
    import db
    from datetime import datetime
    from zoneinfo import ZoneInfo

    due = datetime(2026, 1, 31, 23, 30, tzinfo=ZoneInfo("America/Sao_Paulo"))  # Feb 1 in UTC
    m = _mk(rem_ids, due, repeat="monthly")
    d = _mk(rem_ids, due, repeat="daily")
    assert db.get_reminder(m)["anchor_day"] == 31
    assert db.get_reminder(d)["anchor_day"] is None


# --- wa_conversation_state (evi-reply-debts) ----------------------------------


@pytest.mark.ephemeral_db
def test_wa_conversation_state_forward_only_and_idempotent():
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    t1 = dt.datetime(2026, 6, 3, 10, 0, tzinfo=dt.timezone.utc)
    t2 = t1 + dt.timedelta(hours=1)
    db.record_inbound(jid, t2, "x" * 300, "m2")
    db.record_inbound(jid, t2, "x" * 300, "m2")  # redelivery
    db.record_inbound(jid, t1, "velha", "m1")  # older: ignored
    st = db.get_state(jid)
    assert st["last_in_id"] == "m2" and st["last_in_at"] == t2
    assert len(st["last_in_preview"]) == 160
    assert st["last_out_at"] is None

    db.record_outbound(jid, t2)
    db.record_outbound(jid, t1)  # older: ignored
    assert db.get_state(jid)["last_out_at"] == t2
    db.acknowledge(jid, t2)
    assert db.get_state(jid)["acknowledged_at"] == t2
    assert any(r["jid"] == jid for r in db.list_states())
    assert db.get_state("nope@s.whatsapp.net") is None


@pytest.mark.ephemeral_db
def test_record_outbound_preview_latest_wins_and_truncates():
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    t1 = dt.datetime(2026, 6, 3, 10, 0, tzinfo=dt.timezone.utc)
    t2 = t1 + dt.timedelta(hours=1)
    db.record_outbound(jid, t2, "nova  \n  mensagem")
    db.record_outbound(jid, t1, "velha")  # older: must not overwrite the preview
    st = db.get_state(jid)
    assert st["last_out_preview"] == "nova mensagem" and st["last_out_at"] == t2
    db.record_outbound(jid, t2 + dt.timedelta(hours=1), "x" * 300)
    assert len(db.get_state(jid)["last_out_preview"]) == 80
    db.record_outbound(jid, t2 + dt.timedelta(hours=2))  # no text: keeps previous
    assert len(db.get_state(jid)["last_out_preview"]) == 80


@pytest.mark.ephemeral_db
def test_list_debt_candidates_returns_out_preview():
    import db

    now = dt.datetime(2026, 6, 10, 12, 0, tzinfo=dt.timezone.utc)
    jid = f"{_uid()}@s.whatsapp.net"
    db.record_outbound(jid, now - dt.timedelta(hours=30), "Vou esperar essa terminar")
    db.record_inbound(jid, now - dt.timedelta(hours=6), "Boa", "m1")
    rows = db.list_debt_candidates(now, dt.timedelta(hours=4), dt.timedelta(days=7))
    assert [r["last_out_preview"] for r in rows if r["jid"] == jid] == ["Vou esperar essa terminar"]


@pytest.mark.ephemeral_db
def test_set_debt_verdict_is_valid_only_for_the_judged_inbound():
    import db

    now = dt.datetime(2026, 6, 10, 12, 0, tzinfo=dt.timezone.utc)
    jid = f"{_uid()}@s.whatsapp.net"
    db.record_inbound(jid, now - dt.timedelta(hours=6), "Boa", "m1")
    assert db.set_debt_verdict(jid, "m1", False) is True
    row = next(r for r in db.list_debt_candidates(now, dt.timedelta(hours=4), dt.timedelta(days=7)) if r["jid"] == jid)
    assert row["last_in_id"] == "m1" and row["judge_in_id"] == "m1" and row["judge_needs_reply"] is False
    assert db.set_debt_verdict(jid, "stale", True) is False  # not the latest inbound: nothing written
    db.record_inbound(jid, now - dt.timedelta(hours=5), "Boa 2", "m2")  # newer message invalidates
    row = next(r for r in db.list_debt_candidates(now, dt.timedelta(hours=4), dt.timedelta(days=7)) if r["jid"] == jid)
    assert row["last_in_id"] == "m2" and row["judge_in_id"] != row["last_in_id"]
    assert db.set_debt_verdict("nobody@s.whatsapp.net", "m1", True) is False


@pytest.mark.ephemeral_db
def test_wa_conversation_state_outbound_first_then_inbound():
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    t = dt.datetime(2026, 6, 3, 10, 0, tzinfo=dt.timezone.utc)
    db.record_outbound(jid, t)
    db.record_inbound(jid, t + dt.timedelta(minutes=1), "oi", "m1")
    st = db.get_state(jid)
    assert st["last_out_at"] == t and st["last_in_id"] == "m1"



@pytest.mark.ephemeral_db
def test_list_debt_candidates_window_and_state_rules():
    import db

    now = dt.datetime(2026, 6, 10, 12, 0, tzinfo=dt.timezone.utc)
    h = lambda n: now - dt.timedelta(hours=n)  # noqa: E731
    u = _uid()
    cases = {
        "old": h(30), "mid": h(6), "fresh": h(1), "ancient": h(24 * 9),
        "replied": h(8), "acked": h(8),
    }
    jids = {k: f"{k}{u}@s.whatsapp.net" for k in cases}
    for k, ts in cases.items():
        db.record_inbound(jids[k], ts, k, f"m-{k}")
    db.record_outbound(jids["replied"], h(7))
    db.acknowledge(jids["acked"], h(7))
    rows = db.list_debt_candidates(now, dt.timedelta(hours=4), dt.timedelta(days=7))
    got = [r["jid"] for r in rows if r["jid"].endswith(f"{u}@s.whatsapp.net")]
    assert got == [jids["old"], jids["mid"]]
    # a newer inbound after the ack/reply revives the debt
    db.record_inbound(jids["acked"], h(5), "de novo", "m2")
    rows = db.list_debt_candidates(now, dt.timedelta(hours=4), dt.timedelta(days=7))
    assert jids["acked"] in [r["jid"] for r in rows]


# --- awaiting_reply (evi-awaiting-their-reply) --------------------------------


@pytest.mark.ephemeral_db
def test_list_awaiting_candidates_window_and_state_rules():
    import db

    now = dt.datetime(2026, 6, 10, 12, 0, tzinfo=dt.timezone.utc)
    d = lambda n: now - dt.timedelta(days=n)  # noqa: E731
    u = _uid()
    jids = {k: f"{k}{u}@s.whatsapp.net" for k in ("old", "mid", "fresh", "ancient", "replied", "inonly")}
    db.record_outbound(jids["old"], d(20))
    db.record_outbound(jids["mid"], d(4))
    db.record_outbound(jids["fresh"], d(1))
    db.record_outbound(jids["ancient"], d(40))
    db.record_outbound(jids["replied"], d(5))
    db.record_inbound(jids["replied"], d(2), "oi", "m1")  # they answered after
    db.record_inbound(jids["inonly"], d(5), "oi", "m2")  # user never spoke
    rows = db.list_awaiting_candidates(now, dt.timedelta(days=3), dt.timedelta(days=30))
    got = [r["jid"] for r in rows if r["jid"].endswith(f"{u}@s.whatsapp.net")]
    assert got == [jids["old"], jids["mid"]]  # oldest first
    # their older inbound does not hide it
    db.record_inbound(jids["mid"], d(6), "antes", "m3")
    rows = db.list_awaiting_candidates(now, dt.timedelta(days=3), dt.timedelta(days=30))
    assert jids["mid"] in [r["jid"] for r in rows]


@pytest.mark.ephemeral_db
def test_awaiting_dismissal_is_per_outbound_message_and_idempotent():
    import db

    jid = f"{_uid()}@s.whatsapp.net"
    t1 = dt.datetime(2026, 6, 3, 10, 0, 0, 123456, tzinfo=dt.timezone.utc)
    assert not db.is_awaiting_dismissed(jid, t1)
    db.dismiss_awaiting(jid, t1)
    db.dismiss_awaiting(jid, t1)  # second tap: no error, still one row
    assert db.is_awaiting_dismissed(jid, t1)
    assert not db.is_awaiting_dismissed(jid, t1 + dt.timedelta(hours=1))  # newer message reopens


# --- scheduled tasks (evi-scheduled-tasks) ---------------------------------------


@pytest.fixture
def sched_ids():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    ids: list = []
    yield ids
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM scheduled_tasks WHERE id = ANY(%s)", (ids,))
        conn.commit()


@pytest.mark.ephemeral_db
def test_scheduled_tasks_crud_due_and_caps(sched_ids):
    import db

    db.reset_db_init_for_tests()
    db.init_db()  # migration twice is harmless
    before = db.count_active_scheduled_tasks()
    a = db.create_scheduled_task("a", "pergunta a", _t(-5), "weekly")
    b = db.create_scheduled_task("b", "pergunta b", _t(600), None)
    sched_ids.extend([a, b])
    row = db.get_scheduled_task(a)
    assert row["active"] and row["repeat"] == "weekly" and row["runs_today"] == 0
    assert row["next_at"].tzinfo is not None and db.get_scheduled_task(-1) is None
    assert db.count_active_scheduled_tasks() == before + 2
    due = [r["id"] for r in db.due_scheduled_tasks(_t(0))]
    assert a in due and b not in due
    assert db.set_scheduled_task_active(b, False) and not db.get_scheduled_task(b)["active"]
    assert db.count_active_scheduled_tasks() == before + 1
    assert b not in [r["id"] for r in db.list_scheduled_tasks(active_only=True)]
    assert db.set_scheduled_task_active(b, True, _t(900))
    assert db.delete_scheduled_task(b) and db.get_scheduled_task(b) is None


@pytest.mark.ephemeral_db
def test_claim_scheduled_task_is_compare_and_swap(sched_ids):
    import datetime as _dt

    import db

    day = _dt.date(2031, 5, 5)
    t = _t(-1)
    tid = db.create_scheduled_task("c", "p", t, "daily")
    sched_ids.append(tid)
    base = db.scheduled_runs_on(day)
    nxt = _t(60 * 24)
    got = db.claim_scheduled_task(tid, t, nxt, True, day)
    assert got and got["next_at"] == nxt and got["runs_today"] == 1 and got["runs_day"] == day
    # a second tick with the stale next_at loses the race
    assert db.claim_scheduled_task(tid, t, nxt, True, day) is None
    assert db.scheduled_runs_on(day) == base + 1
    got = db.claim_scheduled_task(tid, nxt, _t(60 * 48), True, day)
    assert got["runs_today"] == 2
    # a capped (uncounted) claim advances without bumping the counter
    got = db.claim_scheduled_task(tid, got["next_at"], _t(60 * 72), True, day, count_run=False)
    assert got["runs_today"] == 2
    # a one-shot claim deactivates the row; new day resets the counter
    one = db.create_scheduled_task("d", "p", _t(-1), None)
    sched_ids.append(one)
    r = db.get_scheduled_task(one)
    got = db.claim_scheduled_task(one, r["next_at"], r["next_at"], False, day)
    assert got["active"] is False
    assert db.due_scheduled_tasks(_t(0)) == [x for x in db.due_scheduled_tasks(_t(0)) if x["id"] != one]
    db.finish_scheduled_task(one, "ok", _t(0))
    r = db.get_scheduled_task(one)
    assert r["last_status"] == "ok" and r["last_run_at"] is not None
    nxt_day = _dt.date(2031, 5, 6)
    got = db.claim_scheduled_task(tid, got_next(tid), _t(60 * 96), True, nxt_day)
    assert got["runs_today"] == 1 and got["runs_day"] == nxt_day


def got_next(tid):
    import db

    return db.get_scheduled_task(tid)["next_at"]


@pytest.mark.ephemeral_db
def test_scheduled_create_cap_is_atomic_and_soft_delete_keeps_run_count(sched_ids):
    import datetime as _dt
    import threading

    import db

    base = db.count_active_scheduled_tasks()
    cap = base + 1
    out: list = []
    ts = [
        threading.Thread(
            target=lambda: out.append(db.create_scheduled_task("t", "p", _t(60), None, max_active=cap))
        )
        for _ in range(6)
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    made = [i for i in out if i is not None]
    sched_ids.extend(made)
    assert len(made) == 1 and out.count(None) == 5  # only one slot, no race overshoot
    assert db.count_active_scheduled_tasks() == cap
    # soft delete: leaves lists and the active count, keeps today's run counter
    day = _dt.date(2032, 1, 1)
    row = db.get_scheduled_task(made[0])
    db.claim_scheduled_task(made[0], row["next_at"], row["next_at"], True, day)
    assert db.scheduled_runs_on(day) == 1
    assert db.delete_scheduled_task(made[0]) and not db.delete_scheduled_task(made[0])
    assert db.get_scheduled_task(made[0]) is None
    assert made[0] not in [r["id"] for r in db.list_scheduled_tasks()]
    assert db.count_active_scheduled_tasks() == base
    assert db.scheduled_runs_on(day) == 1
    # resume cap
    a = db.create_scheduled_task("a", "p", _t(60), None)
    sched_ids.append(a)
    db.set_scheduled_task_active(a, False)
    assert db.set_scheduled_task_active(a, True, max_active=db.count_active_scheduled_tasks()) is False
    assert db.set_scheduled_task_active(a, True, max_active=db.count_active_scheduled_tasks() + 1) is True


@pytest.mark.ephemeral_db
def test_reaction_feedback_targets_turn_by_telegram_message():
    import db

    sid = f"test-{_uid()}"
    a = db.insert_turn(session_id=sid, channel="telegram", user_text="agenda?")
    b = db.insert_turn(session_id=sid, channel="telegram", user_text="e amanhã?")
    assert db.set_turn_tg_message_id(sid, "agenda?", 4321) == a
    assert db.set_turn_tg_message_id(sid, "agenda?", 4322) is None  # already linked
    assert db.set_turn_feedback(sid, "ruim", "nota") == b
    assert db.set_turn_feedback_by_message(sid, 4321, "ruim") == a
    assert db.set_turn_feedback_by_message(sid, 4321, "bom") == a  # last wins
    assert db.get_turn(a)["feedback"] == "bom" and db.get_turn(a)["feedback_note"] is None
    assert db.get_turn(b)["feedback"] == "ruim" and db.get_turn(b)["feedback_note"] == "nota"
    assert db.set_turn_feedback_by_message(sid, 9999, "bom") is None
    assert db.set_turn_feedback_by_message(f"other-{_uid()}", 4321, "bom") is None


@pytest.mark.ephemeral_db
def test_contact_policy_roundtrip_and_only_if_missing():
    import db

    jid = f"{_uid()}@g.us"
    assert db.get_contact_policy(jid) is None
    assert db.upsert_contact_policy(jid, "group", True, False, updated_by="env-seed", only_if_missing=True)
    assert not db.upsert_contact_policy(jid, "group", False, False, only_if_missing=True)
    assert db.get_contact_policy(jid)["ingest"] is True
    assert db.upsert_contact_policy(jid, "group", False, False, label="G", updated_by="me")
    row = db.get_contact_policy(jid)
    assert row["ingest"] is False and row["label"] == "G" and row["updated_by"] == "me"
    assert jid in [r["jid"] for r in db.list_contact_policies()]


@pytest.mark.ephemeral_db
def test_purge_contact_rows_single_transaction_keeps_policy():
    import db
    from datetime import datetime, timezone

    db.reset_db_init_for_tests()
    db.init_db()
    jid = f"{_uid()}@s.whatsapp.net"
    lid = f"{_uid()}@lid"
    other = f"{_uid()}@s.whatsapp.net"
    now = datetime.now(timezone.utc)
    for j in (jid, lid, other):
        db.record_inbound(j, now, "oi", "m1")
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO awaiting_dismissed (jid, out_at) VALUES (%s, %s)", (jid, now))
        cur.execute(
            "INSERT INTO pending_commitments (source_id, type, title, source_chat) VALUES (%s, 'task', 't', %s)",
            (_uid(), lid),
        )
        conn.commit()
    db.upsert_contact_policy(jid, "direct", False, True, updated_by="test")
    counts = db.purge_contact_rows([jid, lid])
    assert counts == {"wa_conversation_state": 2, "pending_commitments": 1, "awaiting_dismissed": 1}
    assert db.get_state(other) is not None
    pol = db.get_contact_policy(jid)
    assert pol is not None and pol["purged_at"] is not None and pol["ingest"] is False
    db.delete_contact_policy(jid)


@pytest.mark.ephemeral_db
def test_purge_contact_rows_rolls_back_when_a_later_delete_fails(monkeypatch):
    import db
    from datetime import datetime, timezone

    db.reset_db_init_for_tests()
    db.init_db()
    jid = f"{_uid()}@s.whatsapp.net"
    other = f"{_uid()}@s.whatsapp.net"
    now = datetime.now(timezone.utc)
    for j in (jid, other):
        db.record_inbound(j, now, "oi", "m1")
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO awaiting_dismissed (jid, out_at) VALUES (%s, %s)", (other, now))
        cur.execute(
            "INSERT INTO pending_commitments (source_id, type, title, source_chat) VALUES (%s, 'task', 't', %s)",
            (_uid(), other),
        )
        conn.commit()
    real_conn = db._conn

    class _Cur:
        def __init__(self, cur):
            self._c = cur

        def execute(self, sql, *a):
            if "awaiting_dismissed" in sql:
                raise RuntimeError("boom")
            return self._c.execute(sql, *a)

        def __getattr__(self, n):
            return getattr(self._c, n)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return self._c.__exit__(*a)

    class _Conn:
        """Wraps the ``_conn()`` context manager; hands out a connection whose cursors fail."""

        def __init__(self, cm):
            self._cm = cm

        def __enter__(self):
            self._real = self._cm.__enter__()
            return self

        def __exit__(self, *a):
            return self._cm.__exit__(*a)

        def cursor(self, *a, **k):
            return _Cur(self._real.cursor(*a, **k))

        def commit(self):
            self._real.commit()

    monkeypatch.setattr(db, "_conn", lambda: _Conn(real_conn()))
    with pytest.raises(RuntimeError):
        db.purge_contact_rows([jid])
    monkeypatch.setattr(db, "_conn", real_conn)
    assert db.get_state(jid) is not None, "first DELETE rolled back"
    assert db.get_state(other) is not None
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pending_commitments WHERE source_chat = %s", (other,))
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT count(*) FROM awaiting_dismissed WHERE jid = %s", (other,))
        assert cur.fetchone()[0] == 1


# --- contact identity columns (SCN-CID-03) ----------------------------------


def _ddd_jid(variant: str = "9") -> tuple[str, str]:
    """(jid, canonical e164) for a unique BR mobile; variant '' drops the ninth digit."""
    tail = f"{uuid.uuid4().int % 10**7:07d}"
    local8 = "8" + tail
    e164 = f"5511{'9' + local8}"
    jid = f"5511{('9' if variant else '') + local8}@s.whatsapp.net"
    return jid, e164


def test_contact_identity_migration_columns_and_idempotent():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.reset_db_init_for_tests()
    db.init_db()
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'whatsapp_contacts' AND table_schema = current_schema()"
        )
        cols = {r[0] for r in cur.fetchall()}
    assert {"kind", "phone_e164", "name_norm", "dup_of"} <= cols


def test_upsert_fills_kind_phone_and_accent_insensitive_name_norm():
    import db

    jid, e164 = _ddd_jid()
    db.upsert_whatsapp_contact(jid, display_name="Lígia Çá", aliases=["Ligi"])
    row = db.get_whatsapp_contact(jid)
    assert row["kind"] == "person" and row["phone_e164"] == e164 and row["dup_of"] is None
    assert row["name_norm"] == "ligia ca|ligi"
    assert row["display_name"] == "Lígia Çá" and row["name_source"] == "user"


def test_group_never_gets_phone_e164():
    import db

    jid = f"{uuid.uuid4().int % 10**18}@g.us"
    db.upsert_whatsapp_contact(jid, display_name="Grupo", phone="5511959875299")
    row = db.get_whatsapp_contact(jid)
    assert row["kind"] == "group" and row["phone_e164"] is None and row["dup_of"] is None


def test_ninth_digit_variant_becomes_dup_of_without_error():
    import db

    first, _ = _ddd_jid("9")
    local8 = first.split("@")[0][5:]
    second = f"5511{local8}@s.whatsapp.net"
    db.upsert_whatsapp_contact(first, whatsapp_label="A")
    db.upsert_whatsapp_contact(second, whatsapp_label="B", display_name="Do Usuário")
    row = db.get_whatsapp_contact(second)
    assert row["phone_e164"] is None and row["dup_of"] == first
    assert row["display_name"] == "Do Usuário"
    # updating the duplicate again keeps the rule and never raises
    db.upsert_whatsapp_contact(second, aliases=["x"])
    assert db.get_whatsapp_contact(second)["dup_of"] == first
    assert db.get_whatsapp_contact(first)["dup_of"] is None


def test_bulk_touch_marks_duplicates_in_batch_and_against_db():
    import db

    existing, _ = _ddd_jid("9")
    db.upsert_whatsapp_contact(existing)
    ex_local8 = existing.split("@")[0][5:]
    dup_db = f"5511{ex_local8}@s.whatsapp.net"
    a, _ = _ddd_jid("9")
    a_local8 = a.split("@")[0][5:]
    b = f"5511{a_local8}@s.whatsapp.net"
    db.bulk_touch_whatsapp_labels([(dup_db, "Dup"), (a, "A"), (b, "B")])
    assert db.get_whatsapp_contact(dup_db)["dup_of"] == existing
    assert db.get_whatsapp_contact(a)["phone_e164"] is not None
    assert db.get_whatsapp_contact(b)["dup_of"] == a
    assert db.get_whatsapp_contact(b)["phone_e164"] is None


def test_partial_unique_index_blocks_two_persons_with_same_e164():
    import db
    import psycopg2.errors

    e164 = f"5511{9}{uuid.uuid4().int % 10**8:08d}"
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO whatsapp_contacts (jid, aliases, kind, phone_e164) "
            "VALUES (%s, '[]'::jsonb, 'person', %s)",
            (f"{e164}@s.whatsapp.net", e164),
        )
        with pytest.raises(psycopg2.errors.UniqueViolation):
            cur.execute(
                "INSERT INTO whatsapp_contacts (jid, aliases, kind, phone_e164) "
                "VALUES (%s, '[]'::jsonb, 'person', %s)",
                (f"x{e164}@s.whatsapp.net", e164),
            )
        conn.rollback()
        cur.execute("DELETE FROM whatsapp_contacts WHERE jid = %s", (f"{e164}@s.whatsapp.net",))
        conn.commit()


def test_bulk_label_fill_refreshes_name_norm():
    import db

    jid, _ = _ddd_jid()
    db.upsert_whatsapp_contact(jid)  # row without any name
    assert not db.get_whatsapp_contact(jid)["name_norm"]
    db.bulk_touch_whatsapp_labels([(jid, "Lígia")])
    assert "ligia" in db.get_whatsapp_contact(jid)["name_norm"]


def test_bulk_retries_once_on_unique_violation(monkeypatch):
    import db
    import psycopg2.errors
    import psycopg2.extras

    real = psycopg2.extras.execute_values
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise psycopg2.errors.UniqueViolation("race")
        return real(*a, **kw)

    monkeypatch.setattr(psycopg2.extras, "execute_values", flaky)
    jid, _ = _ddd_jid()
    db.bulk_touch_whatsapp_labels([(jid, "Retry")])
    assert calls["n"] == 2
    assert db.get_whatsapp_contact(jid)["whatsapp_label"] == "Retry"


def test_upsert_concurrent_number_taken_becomes_dup_of(monkeypatch):
    """The holder check misses (race); the unique index fires and the retry marks dup_of."""
    import db

    first, _ = _ddd_jid("9")
    db.upsert_whatsapp_contact(first)
    second = f"5511{first.split('@')[0][5:]}@s.whatsapp.net"
    real = db._phone_holder
    calls = {"n": 0}

    def blind_first(cur, jid, e164):
        calls["n"] += 1
        return None if calls["n"] == 1 else real(cur, jid, e164)

    monkeypatch.setattr(db, "_phone_holder", blind_first)
    db.upsert_whatsapp_contact(second, whatsapp_label="B")
    row = db.get_whatsapp_contact(second)
    assert row["phone_e164"] is None and row["dup_of"] == first


def test_turn_log_validation_judge_columns_idempotent_and_stored():
    import json

    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.reset_db_init_for_tests()
    db.init_db()
    sid = f"test-{uuid.uuid4().hex[:8]}"
    tid = db.insert_turn(
        session_id=sid, channel="api", user_text="oi", validation=[{"kind": "unsourced_date"}]
    )
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT validation, judge FROM turn_log WHERE id = %s", (tid,))
        validation, judge = cur.fetchone()
    assert validation == [{"kind": "unsourced_date"}] and judge is None
    assert "reply" not in json.dumps(validation)


# --- study calendar (evi-study-calendar, SCN-STUDY-02) -------------------------


def _cleanup_study(keys=(), shas=(), pend=()):
    import db

    with db._conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM study_sessions WHERE key = ANY(%s)", (list(keys),))
        cur.execute("DELETE FROM study_material WHERE sha256 = ANY(%s)", (list(shas),))
        cur.execute("DELETE FROM study_pending WHERE id = ANY(%s)", (list(pend),))
        conn.commit()


def test_study_migration_is_idempotent_and_creates_tables():
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    db.reset_db_init_for_tests()
    db.init_db()
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() "
            "AND table_name IN ('study_sessions','study_material','study_pending')"
        )
        assert {r[0] for r in cur.fetchall()} == {"study_sessions", "study_material", "study_pending"}


def test_study_session_crud_keeps_event_and_status_on_upsert():
    import db

    key = "t" + _uid()
    try:
        db.upsert_study_session(key, dt.date(2026, 11, 3), "19:00", "21:00", "Metodologia", "aula",
                                "Revisão", "Sala 1", "h1")
        s = db.get_study_session(key)
        assert s["status"] == "draft" and s["start_time"] == dt.time(19, 0)
        assert db.set_study_session_event(key, "ev1", "cal1")
        assert db.set_study_session_status(key, "published")
        db.upsert_study_session(key, dt.date(2026, 11, 3), "19:00", "20:00", "Metodologia", "aula",
                                "Revisão", "Sala 1", "h2")
        s = db.get_study_session(key)
        assert (s["end_time"], s["row_hash"]) == (dt.time(20, 0), "h2")
        assert (s["status"], s["event_id"], s["calendar_id"]) == ("published", "ev1", "cal1")
        assert [x["key"] for x in db.list_study_sessions(statuses=["published"],
                                                         date_from=dt.date(2026, 11, 3),
                                                         date_to=dt.date(2026, 11, 3))
                if x["key"] == key] == [key]
        assert not [x for x in db.list_study_sessions(statuses=["removed"]) if x["key"] == key]
        assert db.delete_study_session(key) and db.get_study_session(key) is None
        assert not db.delete_study_session(key)
    finally:
        _cleanup_study(keys=[key])


def test_study_session_rejects_bad_status():
    import db

    key = "t" + _uid()
    try:
        with pytest.raises(ValueError):
            db.set_study_session_status(key, "bogus")
        with pytest.raises(ValueError):
            db.upsert_study_session(key, dt.date(2026, 11, 3), None, None, "X", "aula", status="bogus")
    finally:
        _cleanup_study(keys=[key])


def test_study_material_sha256_is_unique():
    import db

    sha = _uid() * 5
    try:
        first = db.add_study_material(sha, "/watched_folders/estudos/a.pdf", "aula", "Metodologia",
                                      size_bytes=10, source="telegram")
        assert first is not None
        assert db.add_study_material(sha, "/watched_folders/estudos/b.pdf", "leitura") is None
        rows = [m for m in db.list_study_material(discipline="Metodologia") if m["sha256"] == sha]
        assert len(rows) == 1 and rows[0]["indexed"] == "pendente"
        assert db.set_study_material_indexed(first, "indexado")
        assert db.get_study_material_by_sha(sha)["indexed"] == "indexado"
        with pytest.raises(ValueError):
            db.set_study_material_indexed(first, "x")
    finally:
        _cleanup_study(shas=[sha])


def test_study_material_kind_check_rejects_unknown():
    import db
    import psycopg2

    with pytest.raises(psycopg2.errors.CheckViolation):
        db.add_study_material(_uid() * 5, "/p", "video")


def _pending(chat="42", ttl=3600):
    import db

    pid = "t" + _uid()
    db.create_study_pending(pid, "study_publish", {"keys": ["a", "b"]}, chat, ttl)
    return pid


def test_study_pending_is_single_use():
    import db

    pid = _pending()
    try:
        got = db.consume_study_pending(pid, "42")
        assert got == {"kind": "study_publish", "payload": {"keys": ["a", "b"]}}
        assert db.consume_study_pending(pid, "42") is None
    finally:
        _cleanup_study(pend=[pid])


def test_study_pending_accept_filters_by_kind_and_step_without_burning_it():
    import db

    pub = _pending()
    pick = "t" + _uid()
    db.create_study_pending(pick, "study_material", {"step": "pick", "options": []}, "42", 3600)
    try:
        assert db.consume_study_pending(pub, "42", ["study_material:pick"]) is None
        assert db.consume_study_pending(pick, "42", ["study_material:confirm"]) is None
        assert db.consume_study_pending(pick, "42", ["study_publish:"]) is None
        got = db.consume_study_pending(pub, "42", ["study_publish:", "study_remove:"])
        assert got and got["kind"] == "study_publish"  # still valid after the wrong tries
        assert db.consume_study_pending(pick, "42", ["study_material:pick"])["kind"] == "study_material"
        assert db.consume_study_pending(pick, "42", ["study_material:pick"]) is None
    finally:
        _cleanup_study(pend=[pub, pick])


def test_study_pending_wrong_chat_fails_and_does_not_burn_it():
    import db

    pid = _pending()
    try:
        assert db.consume_study_pending(pid, "999") is None
        assert db.consume_study_pending(pid, "42") is not None
    finally:
        _cleanup_study(pend=[pid])


def test_study_pending_expired_fails_and_is_purged():
    import db

    pid = _pending(ttl=-5)
    try:
        assert db.consume_study_pending(pid, "42") is None
        assert db.purge_expired_study_pending() >= 1
        with db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM study_pending WHERE id = %s", (pid,))
            assert cur.fetchone()[0] == 0
    finally:
        _cleanup_study(pend=[pid])


def test_study_pending_concurrent_consume_has_one_winner():
    import threading

    import db

    pid = _pending()
    results = []
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        results.append(db.consume_study_pending(pid, "42"))

    try:
        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len([r for r in results if r is not None]) == 1
    finally:
        _cleanup_study(pend=[pid])
