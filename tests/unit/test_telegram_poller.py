"""SCN-TG-06 — the polling path, which is how this deployment actually runs.

`TELEGRAM_MODE=polling` is the production configuration here, and the module had
no tests at all. The behaviours that matter are the ones that keep the loop alive
and the offset advancing, because a regression there silently stops the bot.
"""

import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from services import telegram_poller as tp  # noqa: E402


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(tp.time, "sleep", lambda _s: None)
    monkeypatch.setattr(tp, "_last_reachable_mark", None)
    cleared = []
    monkeypatch.setattr("db.clear_source_down", lambda s: cleared.append(s) or False)
    tp._stop.clear()
    yield cleared
    tp._stop.set()


def _urlopen(monkeypatch, payloads):
    """Feed successive _api_get responses; an Exception instance raises."""
    calls = {"n": 0, "urls": []}

    class _Resp:
        def __init__(self, body):
            self._body = body

        def read(self):
            import json

            return json.dumps(self._body).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=None):
        i = calls["n"]
        calls["n"] += 1
        calls["urls"].append(getattr(req, "full_url", str(req)))
        item = payloads[min(i, len(payloads) - 1)]
        if isinstance(item, Exception):
            raise item
        return _Resp(item)

    monkeypatch.setattr(tp.urllib.request, "urlopen", fake)
    return calls


# --- _api_get ---------------------------------------------------------------


def test_api_get_builds_the_bot_url(monkeypatch):
    calls = _urlopen(monkeypatch, [{"ok": True, "result": []}])
    tp._api_get("TOK", "getUpdates", {"offset": 5})
    url = calls["urls"][0]
    assert "/botTOK/getUpdates" in url
    assert "offset=5" in url


def test_api_get_raises_when_telegram_reports_not_ok(monkeypatch):
    _urlopen(monkeypatch, [{"ok": False, "description": "Unauthorized"}])
    with pytest.raises(RuntimeError, match="Unauthorized"):
        tp._api_get("TOK", "getMe")


def test_api_get_omits_none_params(monkeypatch):
    calls = _urlopen(monkeypatch, [{"ok": True, "result": []}])
    tp._api_get("TOK", "getUpdates", {"offset": 1, "nope": None})
    assert "nope" not in calls["urls"][0]


# --- delete_webhook ---------------------------------------------------------


def test_delete_webhook_swallows_transport_errors(monkeypatch):
    """Called before the loop starts; raising here would kill the thread."""
    _urlopen(monkeypatch, [urllib.error.URLError("boom")])
    assert tp.delete_webhook("TOK") is False


def test_delete_webhook_ok(monkeypatch):
    _urlopen(monkeypatch, [{"ok": True, "result": True}])
    assert tp.delete_webhook("TOK") is True


# --- fetch_updates ----------------------------------------------------------


def test_fetch_updates_returns_result_list(monkeypatch):
    _urlopen(monkeypatch, [{"ok": True, "result": [{"update_id": 1}]}])
    assert tp.fetch_updates("TOK") == [{"update_id": 1}]


def test_fetch_updates_tolerates_missing_result(monkeypatch):
    _urlopen(monkeypatch, [{"ok": True}])
    assert tp.fetch_updates("TOK") == []


# --- the loop ---------------------------------------------------------------


def _run_loop_once(monkeypatch, updates, handler=None):
    """Run _poll_loop for a single iteration then stop it."""
    seen = []

    def _process(update, invoke, **kw):
        seen.append(update)
        tp._stop.set()  # one pass only
        if handler:
            return handler(update)
        return {"session_id": "s", "telegram_sent": True}

    monkeypatch.setattr(tp, "delete_webhook", lambda *a, **k: True)
    monkeypatch.setattr(tp, "fetch_updates", lambda *a, **k: updates)
    monkeypatch.setattr(tp, "process_telegram_update", _process)
    tp._poll_loop("TOK", MagicMock())
    return seen


def test_loop_dispatches_each_update(monkeypatch):
    seen = _run_loop_once(monkeypatch, [{"update_id": 10, "message": {"text": "oi"}}])
    assert seen and seen[0]["update_id"] == 10


def test_loop_survives_a_handler_exception(monkeypatch):
    """One bad update must not take the poller down."""

    def _boom(_update):
        raise ValueError("handler exploded")

    seen = _run_loop_once(monkeypatch, [{"update_id": 1}], handler=_boom)
    assert seen  # it was attempted, and the loop exited normally rather than raising


def test_loop_survives_a_fetch_exception(monkeypatch):
    """The 'Network is unreachable' case seen in production."""
    calls = {"n": 0}

    def _fetch(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("Network is unreachable")
        tp._stop.set()
        return []

    monkeypatch.setattr(tp, "delete_webhook", lambda *a, **k: True)
    monkeypatch.setattr(tp, "fetch_updates", _fetch)
    tp._poll_loop("TOK", MagicMock())
    assert calls["n"] == 2, "loop must retry after a transport failure, not exit"


def test_offset_advances_past_processed_updates(monkeypatch):
    """A stale offset replays updates forever — the classic polling bug."""
    offsets = []

    def _fetch(_token, offset=0, timeout=30):
        offsets.append(offset)
        if len(offsets) >= 2:
            tp._stop.set()
            return []
        return [{"update_id": 41}, {"update_id": 42}]

    monkeypatch.setattr(tp, "delete_webhook", lambda *a, **k: True)
    monkeypatch.setattr(tp, "fetch_updates", _fetch)
    monkeypatch.setattr(
        tp, "process_telegram_update", lambda *a, **k: {"session_id": "s"}
    )
    tp._poll_loop("TOK", MagicMock())
    assert offsets == [0, 43], "offset must be highest update_id + 1"


def test_answered_poll_clears_a_stale_telegram_outage(monkeypatch, _fast):
    """getUpdates answering proves the bot is reachable; a failed probe must not linger."""
    _run_loop_once(monkeypatch, [{"update_id": 1}])
    assert _fast == ["telegram"]


def test_reachable_mark_is_throttled(monkeypatch, _fast):
    clock = iter([1000.0, 1001.0, 1000.0 + tp.REACHABLE_MARK_SEC + 1])
    monkeypatch.setattr(tp.time, "monotonic", lambda: next(clock))
    tp._note_reachable()
    tp._note_reachable()
    tp._note_reachable()
    assert _fast == ["telegram", "telegram"]


def test_reachable_mark_never_raises(monkeypatch):
    def boom(_s):
        raise RuntimeError("db down")

    monkeypatch.setattr("db.clear_source_down", boom)
    failures = []
    monkeypatch.setattr("services.soft_fail.soft_fail", lambda ctx, exc: failures.append(ctx))
    tp._note_reachable()
    assert failures == ["telegram_poller.note_reachable"]


def test_failed_poll_does_not_clear_the_outage(monkeypatch, _fast):
    def _fetch(*a, **k):
        tp._stop.set()
        raise OSError("Network is unreachable")

    monkeypatch.setattr(tp, "delete_webhook", lambda *a, **k: True)
    monkeypatch.setattr(tp, "fetch_updates", _fetch)
    tp._poll_loop("TOK", MagicMock())
    assert _fast == []


def test_loop_deletes_the_webhook_before_polling(monkeypatch):
    """Polling and a registered webhook are mutually exclusive on Telegram."""
    called = []
    monkeypatch.setattr(tp, "delete_webhook", lambda *a, **k: called.append(1) or True)
    monkeypatch.setattr(tp, "fetch_updates", lambda *a, **k: tp._stop.set() or [])
    tp._poll_loop("TOK", MagicMock())
    assert called


# --- start/stop -------------------------------------------------------------


def test_start_poller_needs_a_token(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with patch.object(tp.threading, "Thread") as thread:
        tp.start_poller(MagicMock())
    thread.assert_not_called()


def test_start_poller_spawns_a_daemon_thread(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TOK")
    tp._thread = None
    with patch.object(tp.threading, "Thread") as thread:
        tp.start_poller(MagicMock())
    thread.assert_called_once()
    assert thread.call_args.kwargs.get("daemon") is True


# --- TELEGRAM_API_BASE (SCN-SIM-02) -----------------------------------------


def test_api_base_default_url_is_unchanged(monkeypatch):
    monkeypatch.delenv("TELEGRAM_API_BASE", raising=False)
    calls = _urlopen(monkeypatch, [{"ok": True, "result": []}])
    tp._api_get("TOK", "getUpdates", {"offset": 5})
    assert calls["urls"][0] == "https://api.telegram.org/botTOK/getUpdates?offset=5"


def test_api_base_override_used_by_getupdates_and_send(monkeypatch):
    monkeypatch.setenv("TELEGRAM_API_BASE", "http://fakes:18080/")
    calls = _urlopen(monkeypatch, [{"ok": True, "result": []}])
    tp._api_get("TOK", "getUpdates", {"offset": 5})
    assert calls["urls"][0] == "http://fakes:18080/botTOK/getUpdates?offset=5"

    from services import telegram_notify as tn

    sent = {}

    def fake_post(req, **kw):
        sent["url"] = req.full_url
        return "ok"

    monkeypatch.setattr(tn, "post_with_retry", fake_post)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TOK")
    tn.send_telegram_message("hi", chat_id=1)
    assert sent["url"] == "http://fakes:18080/botTOK/sendMessage"

    monkeypatch.delenv("TELEGRAM_API_BASE")
    tn.send_telegram_message("hi", chat_id=1)
    assert sent["url"] == "https://api.telegram.org/botTOK/sendMessage"


# --- getFile / download (evi-voice-input) ------------------------------------

import io  # noqa: E402


def test_get_file_path_and_error_scrubs_token(monkeypatch):
    monkeypatch.setattr(tp, "_api_get", lambda t, m, p=None: {"result": {"file_path": "voice/x.oga"}})
    assert tp.get_file_path("TOK", "id") == "voice/x.oga"

    def boom(t, m, p=None):
        raise urllib.error.URLError(f"https://api/bot{t}/getFile unreachable")

    monkeypatch.setattr(tp, "_api_get", boom)
    with pytest.raises(RuntimeError) as ei:
        tp.get_file_path("TOK123", "id")
    assert "TOK123" not in str(ei.value)


def test_download_file_streams_and_aborts_past_limit(monkeypatch):
    urls = []

    def fake_open(req, timeout):
        urls.append((req.full_url, timeout))
        return io.BytesIO(b"a" * 200_000)

    monkeypatch.setattr(tp.urllib.request, "urlopen", fake_open)
    assert len(tp.download_file("TOK", "voice/x.oga", 300_000)) == 200_000
    assert urls[0][0].endswith("/file/botTOK/voice/x.oga") and urls[0][1] == 30
    with pytest.raises(RuntimeError) as ei:
        tp.download_file("TOK", "voice/x.oga", 100_000)
    assert "TOK" not in str(ei.value).replace("<token>", "")


def test_download_error_scrubs_token(monkeypatch):
    def fake_open(req, timeout):
        raise urllib.error.URLError(f"fail {req.full_url}")

    monkeypatch.setattr(tp.urllib.request, "urlopen", fake_open)
    with pytest.raises(RuntimeError) as ei:
        tp.download_file("TOK999", "p", 10)
    assert "TOK999" not in str(ei.value)


def test_fetch_updates_asks_for_callback_queries(monkeypatch):
    """Briefing buttons arrive as callback_query: getUpdates must list it explicitly."""
    import json
    import urllib.parse

    calls = _urlopen(monkeypatch, [{"ok": True, "result": []}])
    tp.fetch_updates("TOK", offset=5)
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(calls["urls"][0]).query)
    assert json.loads(qs["allowed_updates"][0]) == ["message", "callback_query", "message_reaction"]
