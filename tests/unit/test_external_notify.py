"""SCN-NOTIFY-01..04 — POST /notify: a local tool asks the EVI to notify the user."""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from services import external_notify  # noqa: E402
from services.send_result import HTTP_4XX, NOT_CONFIGURED, TRANSPORT, SendResult  # noqa: E402


@pytest.fixture
def sent(monkeypatch):
    """Capture what would go to Telegram; succeed with message_id 42 by default."""
    calls: list[dict] = []
    state = {"result": SendResult.ok(message_id=42)}

    def fake_send(text, chat_id=None, *, parse_mode=None, reply_markup=None):
        calls.append({"text": text, "parse_mode": parse_mode, "reply_markup": reply_markup})
        return state["result"]

    monkeypatch.setattr(external_notify, "send_telegram_message", fake_send)
    calls_state = type("Sent", (), {})()
    calls_state.calls = calls
    calls_state.set_result = lambda r: state.__setitem__("result", r)
    return calls_state


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("EVI_API_KEY", "")
    monkeypatch.setenv("EVI_REQUIRE_API_KEY", "false")
    monkeypatch.setenv("EVI_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("EVI_NOTIFY_RATE_PER_HOUR", raising=False)
    main.app_state.graph = MagicMock()
    external_notify.reset_for_tests()
    yield TestClient(main.app)
    external_notify.reset_for_tests()


def _log_lines(tmp_path):
    path = tmp_path / "notify.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


# --- SCN-NOTIFY-01 ----------------------------------------------------------


def test_notification_reaches_telegram_with_source_header(client, sent):
    r = client.post("/notify", json={"text": "  Tarefa #2 esperando você  ", "source": "orquestrador"})
    assert r.status_code == 200
    assert r.json() == {"delivered": True, "message_id": 42}
    assert sent.calls == [
        {"text": "🔔 orquestrador\nTarefa #2 esperando você", "parse_mode": None, "reply_markup": None}
    ]


def test_source_defaults_to_externo(client, sent):
    assert client.post("/notify", json={"text": "oi"}).status_code == 200
    assert sent.calls[0]["text"].startswith("🔔 externo\n")


def test_no_llm_and_no_session_memory(client, sent, monkeypatch):
    from services.session_memory import get_session_memory

    before = list(get_session_memory("default").get_messages())
    client.post("/notify", json={"text": "oi", "source": "orquestrador"})
    main.app_state.graph.invoke.assert_not_called()
    assert get_session_memory("default").get_messages() == before


# --- SCN-NOTIFY-02 ----------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"text": ""},
        {"text": "   \n "},
        {"text": "x" * 1001},
        {"text": "oi", "source": "Orq Uestrador!"},
        {"text": "oi", "source": ""},
        {"text": "oi", "source": "-comeca-com-hifen"},
        {"text": "oi", "source": "a" * 33},
        {"source": "orquestrador"},
    ],
)
def test_invalid_input_is_422_and_nothing_is_sent(client, sent, body):
    assert client.post("/notify", json=body).status_code == 422
    assert sent.calls == []


def test_text_at_the_limit_is_accepted(client, sent):
    assert client.post("/notify", json={"text": "x" * 1000}).status_code == 200


# --- delivery failures ------------------------------------------------------


def test_unconfigured_telegram_is_503(client, sent):
    sent.set_result(SendResult.fail(NOT_CONFIGURED, detail="missing TELEGRAM_BOT_TOKEN"))
    r = client.post("/notify", json={"text": "oi"})
    assert r.status_code == 503
    assert r.json() == {"delivered": False, "message_id": None, "reason": NOT_CONFIGURED}


@pytest.mark.parametrize("reason", [TRANSPORT, HTTP_4XX])
def test_telegram_failure_is_502(client, sent, reason):
    sent.set_result(SendResult.fail(reason))
    r = client.post("/notify", json={"text": "oi"})
    assert r.status_code == 502
    assert r.json()["delivered"] is False and r.json()["reason"] == reason


# --- SCN-NOTIFY-03 ----------------------------------------------------------


def test_rate_limit_per_source(client, sent, monkeypatch):
    monkeypatch.setenv("EVI_NOTIFY_RATE_PER_HOUR", "2")
    codes = [client.post("/notify", json={"text": f"m{i}", "source": "orquestrador"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]
    assert len(sent.calls) == 2, "the third one must not reach Telegram"
    assert client.post("/notify", json={"text": "outra", "source": "monitor"}).status_code == 200


def test_rejected_requests_do_not_count_and_failed_sends_do(monkeypatch, sent):
    monkeypatch.setenv("EVI_NOTIFY_RATE_PER_HOUR", "2")
    external_notify.reset_for_tests()
    sent.set_result(SendResult.fail(TRANSPORT))
    assert external_notify.notify_user("s", "a", now=0).status == 502
    sent.set_result(SendResult.ok())
    assert external_notify.notify_user("s", "b", now=1).status == 200
    assert external_notify.notify_user("s", "c", now=2).status == 429
    assert external_notify.notify_user("s", "d", now=3).status == 429
    assert len(sent.calls) == 2


def test_window_slides_after_an_hour(monkeypatch, sent):
    monkeypatch.setenv("EVI_NOTIFY_RATE_PER_HOUR", "1")
    external_notify.reset_for_tests()
    assert external_notify.notify_user("s", "a", now=0).status == 200
    assert external_notify.notify_user("s", "b", now=3599).status == 429
    assert external_notify.notify_user("s", "c", now=3600).status == 200


@pytest.mark.parametrize("raw", ["", "abc", "0", "-5"])
def test_bad_rate_setting_falls_back_to_default(monkeypatch, raw):
    monkeypatch.setenv("EVI_NOTIFY_RATE_PER_HOUR", raw)
    assert external_notify.rate_per_hour() == external_notify.DEFAULT_RATE_PER_HOUR


# --- SCN-NOTIFY-04 ----------------------------------------------------------


def test_log_lines_have_no_text(client, sent, monkeypatch, tmp_path):
    monkeypatch.setenv("EVI_NOTIFY_RATE_PER_HOUR", "1")
    client.post("/notify", json={"text": "segredo do cliente", "source": "orquestrador"})
    client.post("/notify", json={"text": "segredo do cliente", "source": "orquestrador"})
    lines = _log_lines(tmp_path)
    assert [(entry["delivered"], entry["reason"], entry["status"]) for entry in lines] == [
        (True, "", 200),
        (False, "rate_limited", 429),
    ]
    assert all(entry["source"] == "orquestrador" and entry["chars"] == 18 for entry in lines)
    assert "segredo" not in (tmp_path / "notify.jsonl").read_text(encoding="utf-8")


def test_invalid_input_is_not_logged(client, sent, tmp_path):
    client.post("/notify", json={"text": ""})
    assert _log_lines(tmp_path) == []


def test_unwritable_log_dir_does_not_break_delivery(client, sent, monkeypatch, tmp_path):
    blocker = tmp_path / "arquivo"
    blocker.write_text("x")
    monkeypatch.setenv("EVI_LOG_DIR", str(blocker / "sub"))
    assert client.post("/notify", json={"text": "oi"}).status_code == 200
