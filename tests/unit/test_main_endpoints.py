"""SCN-API-03 — the endpoints outside /chat, especially the Evolution webhook.

The webhook is ~200 lines of routing (control JID vs ingest, echo guard, dedupe,
queueing, notify) and had no direct test. Its failure mode is silent: a message
is dropped and the only trace is a JSONL line.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from services.session_memory import reset_for_tests  # noqa: E402


@pytest.fixture(autouse=True)
def _policy_defaults(monkeypatch):
    """Default policy without a DB: direct contacts in, groups out."""
    monkeypatch.setattr(
        "services.contact_policy.ingest_allowed", lambda jid: not jid.endswith("@g.us")
    )


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("EVI_API_KEY", "")
    monkeypatch.setenv("EVI_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "")
    main.app_state.graph = MagicMock()
    reset_for_tests()
    return TestClient(main.app)


def _upsert(jid: str, text: str, msg_id: str = "m1", from_me: bool = False):
    return {
        "event": "messages.upsert",
        "data": {
            "key": {"remoteJid": jid, "id": msg_id, "fromMe": from_me},
            "message": {"conversation": text},
            "messageTimestamp": 4102444800,  # far future: survives the age filter
            "pushName": "Fulano",
        },
    }


# --- basic surface ----------------------------------------------------------


def test_root_lists_services(client):
    body = client.get("/").json()
    assert body["status"] == "EVI is alive"
    assert "memory-only" in body["services"], "no DATABASE_URL means memory-only"


def test_tools_returns_the_registry(client):
    tools = client.get("/tools").json()["tools"]
    assert "schedule_event" in tools and "confirm_commitments" in tools
    assert "propose_dev_task_tool" not in tools, "dev bridge was removed"


def test_reset_is_scoped_and_reports_whether_it_existed(client):
    from services.session_memory import get_session_memory

    get_session_memory("keep").add("x")
    body = client.post("/reset", json={"session_id": "gone"}).json()
    assert body["session_id"] == "gone" and body["existed"] is False
    assert get_session_memory("keep").get_messages() == ["x"]


def test_note_writes_a_file(client, tmp_path, monkeypatch):
    monkeypatch.setenv("EVI_NOTES_DIR", str(tmp_path / "notes"))
    r = client.post("/note", json={"title": "T", "content": "corpo", "tags": []})
    assert r.status_code == 200 and r.json()["status"] == "saved"


def test_run_task_rejects_an_unknown_tool(client):
    r = client.post("/run-task", json={"task": "nao_existe", "params": {}})
    assert r.status_code == 404


# --- evolution webhook ------------------------------------------------------


def _post_webhook(client, payload):
    with patch("services.contact_filesystem.ingest_commitment"), patch(
        "services.graph_sync.sync_commitment"
    ), patch("services.message_timeline.record_whatsapp_messages"):
        return client.post("/webhooks/evolution", json=payload)


def test_webhook_ingests_a_normal_message(client):
    r = _post_webhook(client, _upsert("5511888@s.whatsapp.net", "reunião dia 12 às 9h"))
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["received"] == 1
    assert body["control"] == [], "not a control JID"


def test_webhook_skips_its_own_echo(client, monkeypatch):
    """Without this the bot answers itself in the control chat, forever."""
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "5511777@s.whatsapp.net")
    r = _post_webhook(client, _upsert("5511777@s.whatsapp.net", "[EVI] já respondi"))
    assert r.json()["control"] == []


def test_webhook_routes_a_control_jid_to_chat(client, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "5511777@s.whatsapp.net")
    with patch(
        "services.whatsapp_control.process_whatsapp_control_message",
        return_value={"ok": True, "response": "pong", "whatsapp_sent": True},
    ) as proc:
        r = _post_webhook(client, _upsert("5511777@s.whatsapp.net", "ping"))
    proc.assert_called_once()
    assert r.json()["control"][0]["response"] == "pong"


_GROUP = "120363000000000000@g.us"


def _group_upsert(participant: str, text: str, from_me: bool, msg_id: str):
    payload = _upsert(_GROUP, text, msg_id=msg_id, from_me=from_me)
    payload["data"]["key"]["participant"] = participant
    return payload


def test_control_group_other_participant_is_not_control(client, monkeypatch):
    """F7: a stranger in the control group never reaches the agent (no write channel)."""
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", _GROUP)
    with patch("services.whatsapp_control.process_whatsapp_control_message") as proc:
        r = _post_webhook(
            client, _group_upsert("5511999@s.whatsapp.net", "apague tudo", False, "g1")
        )
    proc.assert_not_called()
    assert r.json()["control"] == []
    assert r.json()["ingested"] == 0


def test_control_group_from_me_is_control(client, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", _GROUP)
    with patch(
        "services.whatsapp_control.process_whatsapp_control_message",
        return_value={"ok": True, "response": "pong", "whatsapp_sent": True},
    ) as proc:
        r = _post_webhook(client, _group_upsert("", "ping", True, "g2"))
    proc.assert_called_once()
    assert r.json()["control"][0]["response"] == "pong"


def test_webhook_deduplicates_a_replayed_control_message(client, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "5511777@s.whatsapp.net")
    monkeypatch.setenv("EVI_WHATSAPP_DEDUPE_IDS", "true")
    payload = _upsert("5511777@s.whatsapp.net", "ping", msg_id="dup-1")
    with patch(
        "services.whatsapp_control.process_whatsapp_control_message",
        return_value={"ok": True},
    ) as proc:
        _post_webhook(client, payload)
        _post_webhook(client, payload)
    assert proc.call_count == 1, "the same Evolution id must not be handled twice"


def test_late_control_command_is_claimed_not_answered(client, monkeypatch, tmp_path):
    """SCN-WA-LATE-02: a command delivered 20 h late gets no out-of-context reply."""
    import time

    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "5511777@s.whatsapp.net")
    monkeypatch.setenv("EVI_WHATSAPP_DEDUPE_IDS", "true")
    payload = _upsert("5511777@s.whatsapp.net", "ping", msg_id="late-ctl")
    payload["data"]["messageTimestamp"] = int(time.time()) - 20 * 3600
    with patch("services.whatsapp_control.process_whatsapp_control_message") as proc:
        r = _post_webhook(client, payload)
    proc.assert_not_called()
    assert r.json()["control"] == []
    lines = [json.loads(x) for x in (tmp_path / "evolution_webhook.jsonl").read_text().splitlines()]
    stale = [x for x in lines if x.get("hint") == "stale_control"]
    assert len(stale) == 1 and "raw_preview" not in stale[0] and "sender" not in stale[0]
    seen = json.loads((tmp_path / "evolution_seen_ids.json").read_text())
    assert "late-ctl" in seen, "claimed: a redelivery is not handled either"


def test_webhook_drops_group_messages_by_default(client):
    r = _post_webhook(client, _upsert("1203630@g.us", "papo de grupo"))
    assert r.json()["ingested"] == 0
    assert r.json()["filter"]["received"] == 0, "dropped by the policy gate before the filter"


def test_webhook_drops_own_outgoing_messages(client):
    r = _post_webhook(client, _upsert("5511888@s.whatsapp.net", "eu mandei", from_me=True))
    assert r.json()["filter"]["skipped_from_me"] == 1


def test_webhook_tolerates_an_unknown_event(client):
    r = _post_webhook(client, {"event": "connection.update", "data": {}})
    assert r.status_code == 200 and r.json()["ingested"] == 0


# --- ingestion gate (SCN-POL-01/02, SCN-WA-06/07) ---------------------------


_BLOCKED = "5511000@s.whatsapp.net"
_SECRET = "segredo-da-conversa-bloqueada"


def _gate(monkeypatch, allowed: set[str]):
    monkeypatch.setattr("services.contact_policy.ingest_allowed", lambda jid: jid in allowed)


def _post_gate(client, payload):
    with patch("services.reply_debts.track_conversation") as track, patch(
        "services.promises.capture_promises"
    ) as cap, patch("services.whatsapp_processor.WhatsAppProcessor") as proc, patch(
        "services.message_timeline.record_whatsapp_messages"
    ) as tl, patch("services.whatsapp_processor.reply_debts_enabled", return_value=True):
        r = client.post("/webhooks/evolution", json=payload)
    return r, track, cap, proc, tl


@pytest.mark.parametrize("from_me", [False, True])
def test_gate_drops_blocked_contact_both_directions(client, tmp_path, monkeypatch, from_me):
    _gate(monkeypatch, set())
    r, track, cap, proc, tl = _post_gate(client, _upsert(_BLOCKED, _SECRET, from_me=from_me))
    assert r.status_code == 200 and r.json()["ingested"] == 0
    for m in (proc, tl):
        m.assert_not_called()
    for m in (track, cap):  # called with nothing: the conversation never reaches them
        assert all(not c.args[0] for c in m.call_args_list)
    log = (tmp_path / "evolution_webhook.jsonl").read_text()
    assert _SECRET not in log and "raw_preview" not in log
    entry = [json.loads(line) for line in log.splitlines() if '"drop"' in line][0]
    assert entry["reason"] == "policy" and entry["is_group"] is False and entry["sender_hash"]
    import hashlib

    assert len(entry["sender_hash"]) == 12
    assert entry["sender_hash"] != hashlib.sha256(_BLOCKED.encode()).hexdigest()[:12], "keyed, not a bare sha256"
    assert _BLOCKED not in log


def test_gate_lets_allowed_contact_through(client, monkeypatch):
    _gate(monkeypatch, {_BLOCKED})
    r, track, cap, proc, tl = _post_gate(client, _upsert(_BLOCKED, "reunião dia 12 às 9h"))
    assert r.json()["ingested"] == 1
    assert track.call_args.args[0], "allowed message is tracked"


def test_gate_group_without_row_is_dropped_with_policy_reason(client, tmp_path, monkeypatch):
    _gate(monkeypatch, set())
    r, *_ = _post_gate(client, _upsert(_GROUP, _SECRET))
    assert r.json()["ingested"] == 0
    assert '"reason": "policy"' in (tmp_path / "evolution_webhook.jsonl").read_text()


def test_gate_group_allowed_by_policy_is_retained(client, monkeypatch):
    _gate(monkeypatch, {_GROUP})
    r, *_ = _post_gate(client, _upsert(_GROUP, "reunião dia 12 às 9h"))
    assert r.json()["ingested"] == 1


def test_gate_does_not_apply_to_control_chat(client, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "5511777@s.whatsapp.net")
    _gate(monkeypatch, set())
    with patch(
        "services.whatsapp_control.process_whatsapp_control_message",
        return_value={"ok": True, "response": "pong"},
    ) as ctl:
        r, *_ = _post_gate(client, _upsert("5511777@s.whatsapp.net", "ping"))
    ctl.assert_called_once()
    assert r.json()["control"][0]["response"] == "pong"


def test_gate_policy_exception_drops_without_text(client, tmp_path, monkeypatch):
    def boom(jid):
        raise RuntimeError("policy exploded")

    monkeypatch.setattr("services.contact_policy.ingest_allowed", boom)
    r, *_ = _post_gate(client, _upsert(_BLOCKED, _SECRET))
    assert r.status_code == 200 and r.json()["ingested"] == 0
    log = (tmp_path / "evolution_webhook.jsonl").read_text()
    assert '"reason": "policy_error"' in log and _SECRET not in log


def _audio_upsert(jid: str, msg_id: str = "a1"):
    payload = _upsert(jid, "", msg_id=msg_id)
    payload["data"]["message"] = {"audioMessage": {"seconds": 3, "mimetype": "audio/ogg"}}
    return payload


def test_gate_drops_audio_of_blocked_contact(client, tmp_path, monkeypatch):
    _gate(monkeypatch, set())
    r, track, cap, proc, tl = _post_gate(client, _audio_upsert(_BLOCKED))
    assert r.json()["ingested"] == 0
    assert all(not c.args[0] for c in track.call_args_list), "no audio_activity either"
    assert '"reason": "policy"' in (tmp_path / "evolution_webhook.jsonl").read_text()


def test_gate_audio_of_allowed_contact_is_still_activity(client, monkeypatch):
    _gate(monkeypatch, {_BLOCKED})
    r, track, *_ = _post_gate(client, _audio_upsert(_BLOCKED))
    assert any(c.args[0] for c in track.call_args_list)


def test_gate_all_dropped_batch_has_its_own_hint(client, tmp_path, monkeypatch):
    _gate(monkeypatch, set())
    _post_gate(client, _upsert(_BLOCKED, _SECRET))
    log = (tmp_path / "evolution_webhook.jsonl").read_text()
    assert "all_policy_dropped" in log and "all_control_channel" not in log


def test_gate_hint_only_when_every_message_was_policy_dropped(client, tmp_path, monkeypatch):
    _gate(monkeypatch, {_ALLOWED_AUDIO})
    batch = {
        "event": "messages.upsert",
        "data": [
            _upsert(_BLOCKED, _SECRET, msg_id="b1")["data"],
            _audio_upsert(_ALLOWED_AUDIO, "a2")["data"],
        ],
    }
    _post_gate(client, batch)
    log = (tmp_path / "evolution_webhook.jsonl").read_text()
    assert "all_policy_dropped" not in log


_ALLOWED_AUDIO = "5511222@s.whatsapp.net"


class _StubDB:
    """db stand-in so the REAL contact_policy verdict runs (no rows by default)."""

    def __init__(self, fail=False):
        self.fail = fail

    def init_db(self):
        pass

    def get_contact_policy(self, jid):
        if self.fail:
            raise RuntimeError("db down")
        return None

    def list_contact_policies(self):
        if self.fail:
            raise RuntimeError("db down")
        return []

    def upsert_contact_policy(self, *a, **k):
        return False


def _real_policy(monkeypatch, *, fail=False):
    from services import contact_policy as cp

    # undo this module's autouse stub: use the real functions
    monkeypatch.setattr(cp, "ingest_allowed", lambda jid: cp._verdict(jid, "ingest", "ingest_allowed"))
    monkeypatch.setitem(sys.modules, "db", _StubDB(fail))
    monkeypatch.delenv("EVI_WHATSAPP_GROUP_WHITELIST", raising=False)
    monkeypatch.delenv("EVI_WHATSAPP_SKIP_GROUPS", raising=False)
    cp.reset_cache()


def test_real_policy_no_row_direct_passes_group_drops(client, tmp_path, monkeypatch):
    _real_policy(monkeypatch)
    r1, *_ = _post_gate(client, _upsert(_BLOCKED, "reunião dia 12 às 9h"))
    r2, *_ = _post_gate(client, _upsert(_GROUP, "papo", msg_id="g9"))
    assert r1.json()["ingested"] == 1
    assert r2.json()["ingested"] == 0
    assert '"reason": "policy"' in (tmp_path / "evolution_webhook.jsonl").read_text()


def test_real_policy_db_down_fails_closed_but_control_passes(client, tmp_path, monkeypatch):
    _real_policy(monkeypatch, fail=True)
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", "5511777@s.whatsapp.net")
    r, track, *_ = _post_gate(client, _upsert(_BLOCKED, _SECRET))
    assert r.json()["ingested"] == 0
    assert all(not c.args[0] for c in track.call_args_list)
    log = (tmp_path / "evolution_webhook.jsonl").read_text()
    assert '"reason": "policy"' in log and _SECRET not in log
    with patch(
        "services.whatsapp_control.process_whatsapp_control_message",
        return_value={"ok": True, "response": "pong"},
    ) as ctl:
        r2, *_ = _post_gate(client, _upsert("5511777@s.whatsapp.net", "ping", msg_id="c1"))
    ctl.assert_called_once()
    assert r2.json()["control"][0]["response"] == "pong"


def test_webhook_writes_a_jsonl_trace(client, tmp_path):
    _post_webhook(client, _upsert("1203630@g.us", "grupo"))
    log = tmp_path / "evolution_webhook.jsonl"
    assert log.is_file(), "every drop must leave a reason in the log"
    assert "policy" in log.read_text()


# --- job endpoints ----------------------------------------------------------


def test_daily_summary_job(client):
    with patch("services.daily_summary.run_daily_summaries", return_value=3):
        assert client.post("/jobs/daily-summary").json() == {"ok": True, "written": 3}


def test_heartbeat_job(client):
    with patch("services.heartbeat.run_heartbeat", return_value={"ok": True, "ran": False}):
        assert client.post("/jobs/heartbeat").json()["ok"] is True


# --- POST /jobs/briefing (SCN-BRIEF-04) -------------------------------------


def test_briefing_job_requires_api_key(client, monkeypatch):
    monkeypatch.setenv("EVI_API_KEY", "secret")
    monkeypatch.setenv("EVI_BRIEFING_ENABLED", "true")
    with patch("services.briefing.deliver_briefing") as deliver:
        assert client.post("/jobs/briefing?kind=morning").status_code == 401
        assert client.post("/jobs/briefing", headers={"x-api-key": "bad"}).status_code == 401
        deliver.assert_not_called()
        deliver.return_value = {"status": "sent"}
        ok = client.post("/jobs/briefing?kind=morning&wait=true", headers={"x-api-key": "secret"})
    assert ok.status_code == 200


def test_briefing_job_disabled_sends_nothing(client, monkeypatch):
    monkeypatch.delenv("EVI_BRIEFING_ENABLED", raising=False)
    with patch("services.briefing.deliver_briefing") as deliver:
        r = client.post("/jobs/briefing?kind=morning")
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    deliver.assert_not_called()


def test_briefing_job_bad_kind_is_400(client, monkeypatch):
    monkeypatch.setenv("EVI_BRIEFING_ENABLED", "true")
    with patch("services.briefing.deliver_briefing") as deliver:
        assert client.post("/jobs/briefing?kind=noon").status_code == 400
    deliver.assert_not_called()


def test_briefing_job_second_call_same_day_is_already_sent_and_sends_once(client, monkeypatch):
    monkeypatch.setenv("EVI_BRIEFING_ENABLED", "true")
    sent = []

    def fake_deliver(kind="morning", force=False, now=None):
        if sent and not force:
            return {"status": "already_sent", "kind": kind}
        sent.append(kind)
        return {"status": "sent", "kind": kind}

    with patch("services.briefing.deliver_briefing", side_effect=fake_deliver) as deliver:
        first = client.post("/jobs/briefing?kind=morning&wait=true").json()
        second = client.post("/jobs/briefing?kind=morning&wait=true").json()
        forced = client.post("/jobs/briefing?kind=morning&force=true&wait=true").json()
    assert first["status"] == "sent" and second["status"] == "already_sent"
    assert forced["status"] == "sent" and len(sent) == 2
    assert deliver.call_args_list[1].kwargs == {"kind": "morning", "force": False}
    assert deliver.call_args_list[2].kwargs == {"kind": "morning", "force": True}


def test_briefing_job_failure_is_http_200_status_failed(client, monkeypatch):
    monkeypatch.setenv("EVI_BRIEFING_ENABLED", "true")
    with patch("services.briefing.deliver_briefing", side_effect=RuntimeError("boom")):
        r = client.post("/jobs/briefing?kind=evening&wait=true")
    assert r.status_code == 200
    assert r.json()["status"] == "failed" and r.json()["kind"] == "evening"


# --- background execution of /jobs/probe and /jobs/briefing -------------------
# Windmill has ONE worker: these endpoints must return at once instead of holding it.


@pytest.fixture
def bg_clean():
    import threading
    import time

    yield
    deadline = time.time() + 5
    while time.time() < deadline and any(t.name.startswith("job-") for t in threading.enumerate()):
        time.sleep(0.01)


def test_probe_job_returns_immediately_and_runs_in_background(client, bg_clean):
    import threading

    started, release, done = threading.Event(), threading.Event(), threading.Event()

    def slow_probe():
        started.set()
        release.wait(5)
        done.set()
        return {"ok": True}

    with patch("services.probe.run_probe", side_effect=slow_probe):
        r = client.post("/jobs/probe")  # returns while the job is still blocked
        assert r.status_code == 200
        assert r.json()["status"] == "accepted"
        assert started.wait(2) and not done.is_set()
        release.set()
        assert done.wait(2)


def test_probe_job_overlapping_call_is_already_running(client, bg_clean):
    import threading

    started, release = threading.Event(), threading.Event()

    def slow_probe():
        started.set()
        release.wait(5)
        return {"ok": True}

    with patch("services.probe.run_probe", side_effect=slow_probe) as probe:
        assert client.post("/jobs/probe").json()["status"] == "accepted"
        assert started.wait(2)
        assert client.post("/jobs/probe").json()["status"] == "already_running"
        assert client.post("/jobs/probe?wait=true").json()["status"] == "already_running"
        release.set()
    assert probe.call_count == 1


def test_probe_job_wait_true_runs_inline(client):
    with patch("services.probe.run_probe", return_value={"ok": True, "failed": []}) as probe:
        r = client.post("/jobs/probe?wait=true")
    assert r.json() == {"ok": True, "failed": []}
    probe.assert_called_once()


def test_probe_job_exception_in_background_is_soft_failed(client, bg_clean, caplog):
    import threading
    import time

    with caplog.at_level("WARNING", logger="evi.softfail"):
        with patch("services.probe.run_probe", side_effect=RuntimeError("boom")):
            assert client.post("/jobs/probe").json()["status"] == "accepted"
            deadline = time.time() + 3
            while time.time() < deadline and "boom" not in caplog.text:
                time.sleep(0.01)
    assert "background_jobs.probe" in caplog.text and "boom" in caplog.text
    # lock released: a new run is accepted again
    deadline = time.time() + 3
    while time.time() < deadline and any(t.name == "job-probe" for t in threading.enumerate()):
        time.sleep(0.01)
    with patch("services.probe.run_probe", return_value={"ok": True}):
        assert client.post("/jobs/probe").json()["status"] == "accepted"


def test_briefing_job_returns_immediately_and_runs_in_background(client, monkeypatch, bg_clean):
    import threading

    monkeypatch.setenv("EVI_BRIEFING_ENABLED", "true")
    started, release, done = threading.Event(), threading.Event(), threading.Event()

    def slow_deliver(kind="morning", force=False, now=None):
        started.set()
        release.wait(5)
        done.set()
        return {"status": "sent"}

    with patch("services.briefing.deliver_briefing", side_effect=slow_deliver):
        r = client.post("/jobs/briefing?kind=morning")
        assert r.status_code == 200 and r.json()["status"] == "accepted"
        assert started.wait(2) and not done.is_set()
        assert client.post("/jobs/briefing?kind=morning").json()["status"] == "already_running"
        release.set()
        assert done.wait(2)
