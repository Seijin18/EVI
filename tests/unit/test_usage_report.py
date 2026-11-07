"""SCN-USE-05: weekly usage report (pure KPIs + DB-backed endpoint)."""

import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import usage_report as ur  # noqa: E402

from zoneinfo import ZoneInfo  # noqa: E402

TZ = ZoneInfo("America/Sao_Paulo")
MON = datetime(2026, 9, 28, tzinfo=TZ)  # local ISO 2026-W40


def mk(i, day=0, signals=None, test=False, feedback=None, lat=1000, llm=2, tools=None, ch="api"):
    return {
        "id": i,
        "ts": MON + timedelta(days=day, hours=10, minutes=i),
        "session_id": "s",
        "channel": ch,
        "user_text": f"pergunta {i}",
        "is_test": test,
        "signals": signals or {},
        "feedback": feedback,
        "latency_ms": lat,
        "llm_calls": llm,
        "tools": tools or [],
    }


def seeded_week():
    turns = [mk(i, day=i % 3, ch="telegram" if i < 4 else "api", lat=100 * (i + 1)) for i in range(10)]
    turns[2]["signals"] = {"correction": True}
    turns[7]["signals"] = {"correction": True}
    turns += [mk(100 + i, test=True, signals={"tool_failed": True}) for i in range(5)]
    return turns


def test_scn_use_05_exact_numbers():
    turns = seeded_week()
    k = ur.compute_kpis(turns)
    assert k["turns"] == 10
    assert k["success_rate"] == 0.8
    assert k["active_days"] == 3
    assert k["by_channel"] == {"telegram": 4, "api": 6}
    assert k["failure_total"] == 0  # test turns excluded
    rev = ur.review_candidates(turns)
    assert sorted(i["turn"]["id"] for i in rev) == [2, 7]
    assert all(i["flags"] == ["correction"] for i in rev)


def test_percentiles_and_llm_calls():
    k = ur.compute_kpis(seeded_week())
    assert k["latency_p50"] == 500.0
    assert k["latency_p95"] == 1000.0
    assert k["llm_calls_per_turn"] == 2.0
    assert ur.percentile([], 50) is None


def test_failures_by_tool_reason_and_review_priority():
    turns = [
        mk(1, signals={"rephrase": True}),
        mk(2, signals={"correction": True}),
        mk(3, signals={"tool_failed": True}, tools=[{"name": "calendar", "ok": False, "reason": "auth"}]),
        mk(4, feedback="ruim"),
        mk(5),
    ]
    k = ur.compute_kpis(turns)
    assert k["failures"] == {"calendar / auth": 1}
    assert [i["turn"]["id"] for i in ur.review_candidates(turns)] == [4, 3, 2, 1]
    assert len(ur.review_candidates([mk(i, signals={"rephrase": True}) for i in range(9)])) == 5


def test_deltas_vs_previous_and_baseline():
    cur = ur.compute_kpis(seeded_week())
    prev = dict(cur, success_rate=0.9, turns=8.0)
    base = dict(cur, success_rate=0.5, turns=5.0)
    rows = {r[0]: r for r in ur._kpi_rows(cur, prev, base)}
    assert rows["Taxa de sucesso"][2] == "-10 pp"
    assert rows["Taxa de sucesso"][3] == "+30 pp"
    assert rows["Turnos"][2] == "+2"
    assert ur._delta(None, 1.0) == "—"


def test_baseline_window_and_weeks():
    first = datetime(2026, 9, 2, 9, tzinfo=timezone.utc)  # Wednesday
    now = datetime(2026, 10, 10, tzinfo=timezone.utc)
    start, end = ur.baseline_window(first, now)
    assert start == datetime(2026, 9, 7, tzinfo=TZ) and end - start == timedelta(days=14)
    assert ur.baseline_window(first, datetime(2026, 9, 20, tzinfo=timezone.utc)) is None
    assert ur.baseline_window(None, now) is None
    assert ur.parse_week("2026-W40") == MON
    with pytest.raises(ValueError):
        ur.parse_week("garbage")


def test_default_week_rule():
    sun = datetime(2026, 10, 4, 20, tzinfo=TZ)
    assert ur.default_week_start(sun) == MON  # Sunday 20h: week that is ending
    assert ur.default_week_start(datetime(2026, 10, 7, 12, tzinfo=TZ)) == MON  # Wed -> previous week W40
    assert ur.default_week_start(datetime(2026, 10, 5, 8, tzinfo=TZ)) == MON  # Monday -> previous week
    assert ur.default_week_start(datetime(2026, 10, 10, 23, tzinfo=TZ)) == MON  # Saturday -> previous week
    assert ur.default_week_start(datetime(2026, 10, 11, 20, tzinfo=TZ)) == MON + timedelta(days=7)


def test_local_sunday_night_turn_belongs_to_sunday_week():
    # local Sunday 23:30 == Monday 02:30 UTC
    t = mk(1)
    t["ts"] = datetime(2026, 10, 4, 23, 30, tzinfo=TZ)
    assert t["ts"].astimezone(timezone.utc).weekday() == 0
    end = ur._monday_midnight(MON.date() + timedelta(days=7))
    assert MON <= t["ts"] < end
    assert ur.compute_kpis([t])["active_days"] == 1
    assert ur.week_label(MON) == "2026-W40"


def test_probe_failure_days():
    d1, d2 = datetime(2026, 9, 28).date(), datetime(2026, 9, 29).date()
    probes = [
        {"day": d1, "check_name": "gmail", "ok": False},
        {"day": d1, "check_name": "gmail", "ok": False},
        {"day": d2, "check_name": "gmail", "ok": False},
        {"day": d2, "check_name": "calendar", "ok": True},
    ]
    assert ur.probe_failure_days(probes) == {"gmail": 2}


def test_telegram_has_no_user_text_and_max_10_lines():
    turns = seeded_week()
    r = {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7),
        "kpis": ur.compute_kpis(turns), "prev_kpis": None, "base_kpis": None,
        "baseline_range": None, "commitments": {"confirmed": 1, "dismissed": 2, "pending": 3},
        "probes": {"gmail": 2}, "review": ur.review_candidates(turns),
    }
    tg = ur.render_telegram(r)
    assert len(tg.splitlines()) <= 10
    assert "pergunta" not in tg and "2, 7" in tg
    md = ur.render_markdown(r)
    assert "pergunta 2" in md and "em formação" in md
    r["kpis"] = r["commitments"] = r["probes"] = r["review"] = None
    assert ur.UNAVAILABLE in ur.render_markdown(r)


needs_db = pytest.mark.ephemeral_db


@needs_db
def test_endpoint_end_to_end(tmp_path, monkeypatch):
    import db
    from fastapi.testclient import TestClient

    db.reset_db_init_for_tests()
    db.init_db()
    monkeypatch.setenv("EVI_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("EVI_API_KEY", raising=False)
    sent = []
    import services.telegram_notify as tn

    monkeypatch.setattr(tn, "send_telegram_message", lambda text, chat_id=None: sent.append(text) or True)

    week = "2020-W10"  # far past: isolated from real data
    monkeypatch.setattr(ur, "prune_turn_log", lambda days=180: 0)  # 2020 rows would be pruned
    start = ur.parse_week(week)
    sid = f"usr-{uuid.uuid4().hex[:8]}"
    ids = []
    for i in range(10):
        ids.append(db.insert_turn(session_id=f"{sid}-{i}", channel="api", user_text=f"consulta unica {i} {sid}",
                                  latency_ms=100 * (i + 1), llm_calls=2))
    for i in range(5):
        ids.append(db.insert_turn(session_id=f"evi-test-{sid}-{i}", channel="api", user_text="teste", is_test=True))
    with db._conn() as conn:
        with conn.cursor() as cur:  # only the rows this test inserted (cleaned up by conftest)
            cur.execute("UPDATE turn_log SET ts = %s WHERE id = ANY(%s)",
                        (start + timedelta(days=1, hours=10), ids))
        conn.commit()
    ids = ids[:10]
    for tid in ids[:2]:
        db.update_turn_signals(tid, {"correction": True})

    import main

    resp = TestClient(main.app).post(f"/jobs/usage-report?week={week}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # signals are recomputed by the job (no real corrections in the data) -> rerun-safe check on shape
    assert body["week"] == week and body["kpis"]["turns"] == 10
    md = Path(body["path"]).read_text(encoding="utf-8")
    assert Path(body["path"]).parent == tmp_path / "reports"
    assert "Turnos para revisar" in md
    assert len(sent) == 1 and len(sent[0].splitlines()) <= 10 and "consulta unica" not in sent[0]
    assert body["local_report"] == body["path"]
    assert TestClient(main.app).post("/jobs/usage-report?week=bad").status_code == 400
    assert TestClient(main.app).post("/jobs/usage-signals").json()["ok"] is True


def test_baseline_is_persisted_and_never_recomputed(tmp_path, monkeypatch):
    import db

    monkeypatch.setenv("EVI_WORKSPACE", str(tmp_path))
    first = datetime(2026, 9, 2, 9, tzinfo=TZ)
    calls = {"n": 0}

    def fake_list(since, until, include_test=False):
        calls["n"] += 1
        return seeded_week()

    monkeypatch.setattr(db, "list_turns", fake_list)
    monkeypatch.setattr(db, "list_probes", lambda *a: [])
    monkeypatch.setattr(ur, "run_usage_signals", lambda **k: {})
    monkeypatch.setattr(ur, "prune_turn_log", lambda d=180: 0)
    monkeypatch.setattr(ur, "_first_real_turn_ts", lambda: first)
    monkeypatch.setattr(ur, "_fetch_commitments", lambda s, e: {"confirmed": 0, "dismissed": 0, "pending": 0})
    now = datetime(2026, 10, 10, tzinfo=TZ)
    r1 = ur.build_report(MON, now)
    stored = ur._load_baseline()
    assert stored and stored["start_week"] == "2026-W37" and stored["end_week"] == "2026-W38"
    assert (tmp_path / "reports" / "baseline.json").exists()
    assert r1["base_kpis"]["turns"] == 5.0 and r1["baseline_range"] == "2026-09-07 a 2026-09-20"
    # first turn "moves" (prune drift) and data changes: stored baseline wins
    monkeypatch.setattr(ur, "_first_real_turn_ts", lambda: datetime(2026, 12, 1, tzinfo=TZ))
    monkeypatch.setattr(db, "list_turns", lambda *a, **k: [])
    r2 = ur.build_report(MON, now)
    assert r2["base_kpis"] == r1["base_kpis"] and r2["baseline_range"] == r1["baseline_range"]


def test_baseline_in_formation_writes_nothing(tmp_path, monkeypatch):
    import db

    monkeypatch.setenv("EVI_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(db, "list_turns", lambda *a, **k: [])
    monkeypatch.setattr(db, "list_probes", lambda *a: [])
    monkeypatch.setattr(ur, "run_usage_signals", lambda **k: {})
    monkeypatch.setattr(ur, "prune_turn_log", lambda d=180: 0)
    monkeypatch.setattr(ur, "_first_real_turn_ts", lambda: datetime(2026, 10, 1, tzinfo=TZ))
    monkeypatch.setattr(ur, "_fetch_commitments", lambda s, e: {"confirmed": 0, "dismissed": 0, "pending": 0})
    r = ur.build_report(MON, datetime(2026, 10, 10, tzinfo=TZ))
    assert r["base_kpis"] is None and not (tmp_path / "reports" / "baseline.json").exists()


def test_markdown_write_failure_still_sends_summary(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(ur, "build_report", lambda ws, now=None: {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7), "kpis": None, "review": None,
        "prev_kpis": None, "base_kpis": None, "baseline_range": None, "commitments": None, "probes": None,
    })
    blocker = tmp_path / "ws"
    blocker.write_text("not a dir")  # reports/ cannot be created under a file
    monkeypatch.setenv("EVI_WORKSPACE", str(blocker))
    monkeypatch.setattr("services.telegram_notify.send_telegram_message", lambda t, chat_id=None: sent.append(t) or True)
    out = ur.generate_report(week="2026-W40")
    assert out["ok"] is True and out["path"] is None and out["local_report"] == "relatório local indisponível"
    assert len(sent) == 1 and out["telegram_sent"] is True


def test_report_lists_new_payload_shapes_without_values():
    base = {
        "label": "2026-W41", "start": datetime(2026, 10, 5, tzinfo=timezone.utc),
        "end": datetime(2026, 10, 12, tzinfo=timezone.utc), "kpis": None, "review": None,
        "prev_kpis": None, "base_kpis": None, "commitments": None, "probes": None,
    }
    md = ur.render_markdown({**base, "shapes": [{"file": "abc123.json", "event": "messages.upsert"}]})
    assert "## Formatos novos do Evolution" in md and "abc123.json" in md
    assert ur.UNAVAILABLE in ur.render_markdown({**base, "shapes": None}).split("Formatos novos")[1]


def test_reminders_section_renders_counts_only_and_telegram_cap():
    turns = seeded_week()
    r = {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7),
        "kpis": ur.compute_kpis(turns), "prev_kpis": None, "base_kpis": None,
        "baseline_range": None, "commitments": {"confirmed": 1, "dismissed": 2, "pending": 3},
        "probes": {"gmail": 2}, "review": ur.review_candidates(turns),
        "reminders": {"created": 12, "fired": 10, "late": 0, "p95_drift_s": 240},
    }
    md = ur.render_markdown(r)
    assert "## Lembretes" in md and "disparados: 10" in md and "atrasados (>5 min): 0" in md and "240 s" in md
    tg = ur.render_telegram(r)
    assert "Lembretes: 12 criados / 10 disp. / 0 atras." in tg and len(tg.splitlines()) <= 10
    r["reminders"] = {"created": 0, "fired": 0, "late": 0, "p95_drift_s": None}
    assert "Lembretes" not in ur.render_telegram(r)
    r["reminders"] = None
    assert ur.UNAVAILABLE in ur.render_markdown(r).split("## Lembretes")[1].split("##")[0]
    assert "Lembretes" not in ur.render_telegram(r)


@needs_db
def test_scn_rem_06_weekly_report_reminders(tmp_path, monkeypatch):
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    monkeypatch.setenv("EVI_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(ur, "prune_turn_log", lambda days=180: 0)
    start = ur.parse_week("2020-W20")
    end = start + timedelta(days=7)
    ids = []
    try:
        for i in range(10):
            due = start + timedelta(days=1, hours=i)
            rid = db.create_reminder(f"segredo {i}", due, None, "chat-rem06", "test")
            ids.append(rid)
            drift = 240 if i == 4 else 2 + i
            with db._conn() as conn:  # finish_fired only acts on a claimed ('firing') row
                with conn.cursor() as cur:
                    cur.execute("UPDATE reminders SET status = 'firing' WHERE id = %s", (rid,))
                conn.commit()
            db.finish_fired(rid, due + timedelta(seconds=drift), drift)
        with db._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE reminders SET created_at = %s WHERE id = ANY(%s)", (start + timedelta(hours=1), ids))
            conn.commit()
        rep = ur.build_report(start, start + timedelta(days=8))
        assert rep["reminders"] == {"created": 10, "fired": 10, "late": 0, "p95_drift_s": 240}
        md = ur.render_markdown(rep)
        assert "disparados: 10" in md and "atrasados (>5 min): 0" in md and "240 s" in md
        assert "segredo" not in md and "segredo" not in ur.render_telegram(rep)
    finally:
        with db._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM reminder_fires WHERE reminder_id = ANY(%s)", (ids,))
                cur.execute("DELETE FROM reminders WHERE id = ANY(%s)", (ids,))
            conn.commit()


def test_action_rates_section_renders_and_telegram_line():
    turns = seeded_week()
    r = {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7),
        "kpis": ur.compute_kpis(turns), "prev_kpis": None, "base_kpis": None,
        "baseline_range": None, "commitments": None, "probes": None, "review": [],
        "action_rates": {
            "reply_debt": {"shown": 10, "acted": 4},
            "promise": {"shown": 0, "acted": 0},
            "dated": {"shown": 3, "acted": 3},
        },
    }
    md = ur.render_markdown(r)
    assert "## WhatsApp: ação por tipo" in md
    assert "| dívida de resposta | 10 | 4 | 40% |" in md
    assert "| promessa | 0 | 0 | — |" in md
    tg = ur.render_telegram(r)
    assert "Ação: dívidas 4/10 · promessas 0/0 · datados 3/3" in tg and len(tg.splitlines()) <= 10
    r["action_rates"] = {k: {"shown": 0, "acted": 0} for k in ("reply_debt", "promise", "dated")}
    assert "Ação:" not in ur.render_telegram(r)
    r["action_rates"] = None
    assert ur.UNAVAILABLE in ur.render_markdown(r).split("ação por tipo")[1].split("##")[0]
    assert "Ação:" not in ur.render_telegram(r)


def _search_turns():
    def call(reason, ms, ok=True):
        return {"name": "search_whatsapp_conversation", "ok": ok, "reason": reason, "ms": ms}

    other = {"name": "other_tool", "ok": True, "reason": "hit", "ms": 9999}
    return [
        mk(1, tools=[call("hit", 100), other]),
        mk(2, tools=[call("hit", 200)]),
        mk(3, tools=[call("no_history", 300, ok=False)]),
        mk(4, tools=[call("policy_blocked", 400, ok=False)]),
        mk(5, tools=[call("bad_term", 500, ok=False)]),
        mk(6, test=True, tools=[call("hit", 99999)]),
    ]


def _search_report(search):
    return {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7),
        "kpis": ur.compute_kpis(seeded_week()), "prev_kpis": None, "base_kpis": None,
        "baseline_range": None, "commitments": None, "probes": None, "review": [],
        "search": search,
    }


def test_search_stats_aggregation_and_p95():
    st = ur.search_stats(_search_turns())
    assert st["uses"] == 5  # other tools and test turns excluded
    assert st["reasons"] == {"hit": 2, "no_match": 0, "no_history": 1, "policy_blocked": 1, "outros": 1}
    assert st["p95_ms"] == 500
    md = ur.render_markdown(_search_report(st))
    sec = md.split("## Busca na conversa")[1].split("##")[0]
    assert "usos: 5" in sec and "hit: 2 (40%)" in sec and "no_history: 1 (20%)" in sec
    assert "policy_blocked: 1 (20%)" in sec and "p95: 500 ms" in sec
    tg = ur.render_telegram(_search_report(st))
    assert "Busca: 5 usos · hit 40% · sem histórico 20% · bloqueadas 1 · p95 500 ms" in tg
    assert len(tg.splitlines()) <= 10


def test_search_stats_does_not_change_failure_kpis():
    turns = _search_turns()
    k = ur.compute_kpis(turns)
    assert k["failure_total"] == 3  # existing behaviour: every ok=false tool counts


def test_search_section_without_use():
    st = ur.search_stats([mk(1), mk(2, test=True)])
    assert st["uses"] == 0 and st["p95_ms"] is None
    assert "sem uso no período" in ur.render_markdown(_search_report(st)).split("## Busca na conversa")[1]
    assert "Busca:" not in ur.render_telegram(_search_report(st))
    assert ur.UNAVAILABLE in ur.render_markdown(_search_report(None)).split("## Busca na conversa")[1].split("##")[0]


def test_search_output_has_no_term_or_contact_text():
    turns = _search_turns()
    for t in turns:
        t["tools"][0]["args"] = {"term": "SEGREDOTERMO", "contact": "FULANODETAL"}
        t["tools"][0]["term"] = "SEGREDOTERMO"
    r = _search_report(ur.search_stats(turns))
    out = ur.render_markdown(r) + ur.render_telegram(r)
    assert "SEGREDOTERMO" not in out and "FULANODETAL" not in out


@needs_db
def test_scn_debt_08_action_rate_for_reply_debts(tmp_path, monkeypatch):
    import db

    db.reset_db_init_for_tests()
    db.init_db()
    monkeypatch.setenv("EVI_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(ur, "prune_turn_log", lambda days=180: 0)
    start = ur.parse_week("2020-W22")
    jids = [f"debt08-{i}@s.whatsapp.net" for i in range(10)]
    try:
        for i, jid in enumerate(jids):
            t_in = start + timedelta(days=1, hours=i)
            db.record_inbound(jid, t_in, "segredo", f"m{i}")
            if i < 4:
                db.record_outbound(jid, t_in + timedelta(hours=6))
        rep = ur.build_report(start, start + timedelta(days=8))
        assert rep["action_rates"]["reply_debt"] == {"shown": 10, "acted": 4}
        md = ur.render_markdown(rep)
        assert "| dívida de resposta | 10 | 4 | 40% |" in md
        assert "segredo" not in md
    finally:
        with db._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM wa_conversation_state WHERE jid = ANY(%s)", (jids,))
            conn.commit()


def test_scn_voice_06_voice_turns_kpi_and_telegram_line():
    turns = [mk(i, day=i % 3) for i in range(6)]
    for t in turns[:4]:
        t["input_kind"] = "voice"
    turns[1]["signals"] = {"correction": True}
    k = ur.compute_kpis(turns)
    assert k["voice_turns"] == 4 and k["voice_success_rate"] == 0.75
    r = {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7),
        "kpis": k, "prev_kpis": None, "base_kpis": None, "baseline_range": None,
        "commitments": {"confirmed": 1, "dismissed": 2, "pending": 3},
        "probes": {"gmail": 2}, "review": ur.review_candidates(turns),
    }
    md = ur.render_markdown(r)
    assert "| Turnos por voz | 4 |" in md and "| Sucesso dos turnos por voz | 75% |" in md
    tg = ur.render_telegram(r)
    assert "Voz: 4 turnos · sucesso 75%" in tg and len(tg.splitlines()) <= 10


def test_no_voice_turns_no_telegram_line():
    k = ur.compute_kpis([mk(1), mk(2)])
    assert k["voice_turns"] == 0 and k["voice_success_rate"] is None
    r = {
        "label": "2026-W40", "start": MON, "end": MON + timedelta(days=7),
        "kpis": k, "prev_kpis": None, "base_kpis": None, "baseline_range": None,
        "commitments": None, "probes": None, "review": [],
    }
    assert "Voz:" not in ur.render_telegram(r)


def test_scheduled_turns_are_cost_only_not_user_activity():
    user = [mk(i, day=0, ch="telegram") for i in range(2)]
    for t in user:
        t["tokens_in"], t["tokens_out"] = 100, 10
    sched = [mk(50 + i, day=3, ch="scheduled") for i in range(3)]
    for t in sched:
        t["tokens_in"], t["tokens_out"] = 1000, 100
    base = ur.compute_kpis(user)
    k = ur.compute_kpis(user + sched)
    assert k["turns"] == 2 and k["active_days"] == 1 and k["by_channel"] == {"telegram": 2}
    assert k["success_rate"] == base["success_rate"] and k["latency_p50"] == base["latency_p50"]
    assert k["tokens"] == 2 * 110 + 3 * 1100 and k["cost_brl"] > base["cost_brl"]
    assert ur.compute_kpis(sched)["turns"] == 0


def test_scn_prec_09_reaction_feedback_is_reviewed_like_ruim_command():
    # a 👎 reaction writes turn_log.feedback='ruim', the same column /ruim uses
    turns = [mk(1, feedback="ruim"), mk(2, feedback="bom"), mk(3)]
    rev = ur.review_candidates(turns)
    assert [i["turn"]["id"] for i in rev] == [1]
    assert rev[0]["flags"] == ["ruim"]


def _val_turns():
    def v(*kinds, rewritten=False):
        return [{"kind": k, "rewritten": rewritten} for k in kinds]

    j = lambda a, b, c, d: {"groundedness": a, "correctness": b, "completeness": c, "clarity": d, "model": "m"}  # noqa: E731
    return [
        mk(1, feedback="ruim"),
        mk(2, feedback="bom"),
        mk(3),
        mk(4),
        mk(5),
    ], [
        v("action_without_tool"),
        v("unsourced_date", "unsourced_number", rewritten=True),
        [],
        [],
        None,
    ], [j(5, 5, 5, 5), j(3, 5, 4, 5), None, None, None]


def _val_data():
    turns, vals, judges = _val_turns()
    for t, va, ju in zip(turns, vals, judges):
        t["validation"], t["judge"] = va, ju
    turns.append({**mk(9, test=True), "validation": [{"kind": "unsourced_date"}], "judge": None})
    return turns


def _val_report(vs):
    r = _search_report(None)
    r["validation"] = vs
    return r


def test_validation_stats_aggregation():
    st = ur.validation_stats(_val_data())
    assert st["checked"] == 4  # NULL and test turns are not checked
    assert st["flagged"] == 2 and st["rewritten"] == 1
    assert st["kinds"] == {"action_without_tool": 1, "unsourced_date": 1, "unsourced_number": 1}
    assert st["flagged_bad"] == 1 and st["flagged_good"] == 1
    assert st["judged"] == 2 and st["judged_low"] == 1
    assert st["judge_means"]["groundedness"] == 4 and st["judge_means"]["clarity"] == 5
    sec = ur.render_markdown(_val_report(st)).split("## Validação das respostas")[1].split("##")[0]
    assert "turnos checados: 4" in sec and "com flag: 2 (50%)" in sec and "reescritos: 1" in sec
    assert "action_without_tool: 1 (25%)" in sec and "👎 1" in sec and "👍 1" in sec
    assert "2 julgados" in sec and "1 (50%)" in sec
    assert "não são taxa de alucinação" in sec


def test_validation_section_order_and_no_data():
    md = ur.render_markdown(_val_report(ur.validation_stats([mk(1), mk(2, test=True)])))
    assert md.index("## Busca na conversa") < md.index("## Validação das respostas") < md.index("## Turnos para revisar")
    assert "sem turnos checados no período" in md.split("## Validação das respostas")[1].split("##")[0]
    assert ur.UNAVAILABLE in ur.render_markdown(_val_report(None)).split("## Validação das respostas")[1].split("##")[0]


def test_validation_null_is_not_checked():
    t = mk(1)
    t["validation"] = None
    assert ur.validation_stats([t])["checked"] == 0
    t["validation"] = []
    assert ur.validation_stats([t])["checked"] == 1


def test_validation_output_has_no_sensitive_text():
    turns = _val_data()
    for t in turns:
        t["user_text"] = "SEGREDOUSER"
        t["reply"] = "SEGREDORESP"
        t["validation"] = [{**x, "value": "VALOR123", "text": "SEGREDOVAL"} for x in t["validation"] or []] or t["validation"]
    r = _val_report(ur.validation_stats(turns))
    out = ur.render_markdown(r) + ur.render_telegram(r)
    for s in ("SEGREDOUSER", "SEGREDORESP", "VALOR123", "SEGREDOVAL"):
        assert s not in out


def test_validation_telegram_line_conditional():
    with_data = ur.render_telegram(_val_report(ur.validation_stats(_val_data())))
    assert "Validação: 4 checados · flag 50% · reescritos 1" in with_data
    assert len(with_data.splitlines()) <= 10
    assert "Validação:" not in ur.render_telegram(_val_report(ur.validation_stats([mk(1)])))
