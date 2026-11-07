"""SCN-REL-01: watchdog alerts once after the 2nd failure, once on recovery.
SCN-REL-03: WhatsApp (Evolution connectionState) alerts once, reconnection once.
SCN-BKP-05: backup.json stale (>36 h) / failed verify / unreadable alerts once, recovery once."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "evi-watchdog"
TOKEN = "SECRET-TOKEN-123"
WA_KEY = "SECRET-EVO-KEY-456"


class Fake:
    def __init__(self):
        self.mode = "ok"
        self.sent = []
        self.wa_state = "open"
        self.wa_requests = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.startswith("/instance/connectionState/"):
                    fake.wa_requests.append((self.path, self.headers.get("apikey")))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps({"instance": {"instanceName": "evi", "state": fake.wa_state}}).encode())
                    return
                if fake.mode == "hang":
                    time.sleep(3)
                    return
                if fake.mode == "500":
                    self.send_response(500)
                    self.end_headers()
                    return
                body = json.dumps({"status": fake.mode}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                fake.sent.append((self.path, self.rfile.read(n).decode()))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


@pytest.fixture
def env(tmp_path):
    f = Fake()
    e = {
        **os.environ,
        "EVI_WATCHDOG_URL": f.url + "/health",
        "EVI_WATCHDOG_TIMEOUT": "1",
        "TELEGRAM_API_BASE": f.url,
        "TELEGRAM_BOT_TOKEN": TOKEN,
        "TELEGRAM_CHAT_ID": "1",
        "XDG_STATE_HOME": str(tmp_path),
        # isolate from the real repo .env; WhatsApp check off unless a test enables it
        "EVI_WATCHDOG_ENV_FILE": str(tmp_path / "no.env"),
        "EVI_SOURCE_ALERTS_ENABLED": "false",
    }
    for k in ("EVOLUTION_API_KEY", "EVOLUTION_INSTANCE_NAME"):
        e.pop(k, None)
    yield f, e
    f.srv.shutdown()


def run(e, *args):
    p = subprocess.run([sys.executable, str(SCRIPT), *args], env=e, capture_output=True, text=True, timeout=30, check=False)
    assert TOKEN not in p.stdout + p.stderr and WA_KEY not in p.stdout + p.stderr
    return p


def test_fail_fail_fail_ok_alerts_once_then_recovers(env):
    f, e = env
    f.mode = "500"
    run(e)
    assert f.sent == []
    run(e)
    assert len(f.sent) == 1 and f"/bot{TOKEN}/sendMessage" == f.sent[0][0]
    assert "fora+do+ar" in f.sent[0][1] and "HTTP+500" in f.sent[0][1]
    run(e)
    assert len(f.sent) == 1
    f.mode = "ok"
    run(e)
    assert len(f.sent) == 2 and "voltou" in f.sent[1][1]
    run(e)
    assert len(f.sent) == 2


@pytest.mark.parametrize("mode", ["down", "hang"])
def test_down_and_timeout_count_as_failure(env, mode):
    f, e = env
    f.mode = mode
    run(e)
    run(e)
    assert len(f.sent) == 1


def test_degraded_never_alerts(env):
    f, e = env
    f.mode = "degraded"
    for _ in range(4):
        assert "ok" in run(e).stdout
    assert f.sent == []


def test_dry_run_sends_nothing_and_keeps_state(env, tmp_path):
    f, e = env
    f.mode = "down"
    for _ in range(3):
        out = run(e, "--dry-run").stdout
        assert "fail 1" in out
    assert f.sent == [] and not (tmp_path / "evi-watchdog").exists()
    run(e)
    out = run(e, "--dry-run").stdout
    assert "would alert" in out and f.sent == []


def test_dry_run_reports_recovery(env):
    f, e = env
    f.mode = "down"
    run(e)
    run(e)
    f.mode = "ok"
    assert "would send recovery" in run(e, "--dry-run").stdout
    assert len(f.sent) == 1


def test_unreachable_server_counts_as_failure(env):
    f, e = env
    e["EVI_WATCHDOG_URL"] = "http://127.0.0.1:1/health"
    run(e)
    assert run(e).returncode == 0
    assert len(f.sent) == 1 and "sem+conex" in f.sent[0][1]


@pytest.fixture
def wa_env(env):
    f, e = env
    e["EVI_SOURCE_ALERTS_ENABLED"] = "true"
    e["EVOLUTION_API_KEY"] = WA_KEY
    e["EVI_WATCHDOG_EVOLUTION_URL"] = f.url
    return f, e


def test_whatsapp_close_close_close_open_alerts_once_then_reconnects(wa_env):
    f, e = wa_env
    f.wa_state = "close"
    run(e)
    assert f.sent == []
    run(e)
    assert len(f.sent) == 1 and "WhatsApp+desconectado" in f.sent[0][1] and "instância+evi" in f.sent[0][1].replace("%C3%A2ncia", "ância")
    run(e)
    assert len(f.sent) == 1
    f.wa_state = "open"
    run(e)
    assert len(f.sent) == 2 and "WhatsApp+reconectado" in f.sent[1][1]
    run(e)
    assert len(f.sent) == 2
    assert not any("EVI" in m[1] and "fora" in m[1] for m in f.sent)  # agent healthy: no agent alert
    assert f.wa_requests[0] == ("/instance/connectionState/evi", WA_KEY)


def test_whatsapp_unreachable_counts_as_failure(wa_env):
    f, e = wa_env
    e["EVI_WATCHDOG_EVOLUTION_URL"] = "http://127.0.0.1:1"
    run(e)
    run(e)
    assert len(f.sent) == 1 and "WhatsApp+desconectado" in f.sent[0][1]


def test_whatsapp_and_agent_alerts_are_independent(wa_env):
    f, e = wa_env
    f.mode = "500"
    f.wa_state = "close"
    run(e)
    run(e)
    assert len(f.sent) == 2


def test_whatsapp_missing_key_skips_check(wa_env):
    f, e = wa_env
    del e["EVOLUTION_API_KEY"]
    f.wa_state = "close"
    for _ in range(3):
        run(e)
    assert f.sent == [] and f.wa_requests == []


def test_whatsapp_flag_false_skips_check(wa_env):
    f, e = wa_env
    e["EVI_SOURCE_ALERTS_ENABLED"] = "false"
    f.wa_state = "close"
    for _ in range(3):
        run(e)
    assert f.sent == [] and f.wa_requests == []


def test_whatsapp_dry_run_sends_nothing_and_writes_nothing(wa_env, tmp_path):
    f, e = wa_env
    f.wa_state = "close"
    for _ in range(3):
        run(e, "--dry-run")
    assert f.sent == [] and not (tmp_path / "evi-watchdog").exists()


def test_old_state_file_without_wa_keys_still_loads(wa_env, tmp_path):
    f, e = wa_env
    d = tmp_path / "evi-watchdog"
    d.mkdir()
    (d / "state").write_text("failures=0\nalerted=0\nsince=0\n")
    f.wa_state = "close"
    run(e)
    run(e)
    assert len(f.sent) == 1


def test_env_reader_only_reads_allowed_keys(tmp_path, monkeypatch):
    envf = tmp_path / ".env"
    envf.write_text("EVOLUTION_API_KEY='abc'\nOPENROUTER_API_KEY=nope\nEVOLUTION_INSTANCE_NAME=inst\n")
    monkeypatch.setenv("EVI_WATCHDOG_ENV_FILE", str(envf))
    for k in ("EVOLUTION_API_KEY", "OPENROUTER_API_KEY", "EVOLUTION_INSTANCE_NAME"):
        monkeypatch.delenv(k, raising=False)
    loader = importlib.machinery.SourceFileLoader("evi_watchdog", str(SCRIPT))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("evi_watchdog", loader))
    loader.exec_module(mod)
    assert mod.env_value("EVOLUTION_API_KEY") == "abc"
    assert mod.env_value("EVOLUTION_INSTANCE_NAME") == "inst"
    assert mod.env_value("OPENROUTER_API_KEY") == ""


# --- SCN-BKP-05: backup state ---------------------------------------------------------------

def _backup_file(tmp_path):
    d = tmp_path / "evi"
    d.mkdir(exist_ok=True)
    return d / "backup.json"


def _write_backup(tmp_path, age_h=1.0, **extra):
    ts = (datetime.now(timezone.utc) - timedelta(hours=age_h)).isoformat(timespec="seconds")
    data = {"last_ok": ts, "last_error": None, "verify_ok": None, **extra}
    _backup_file(tmp_path).write_text(json.dumps(data))


def _bk(f):
    return [m for m in f.sent if "ackup" in m[1]]


def test_backup_40h_alerts_once_then_recovers(env, tmp_path):
    f, e = env
    _write_backup(tmp_path, age_h=40)
    run(e)
    run(e)
    assert len(_bk(f)) == 1 and "40+h" in f.sent[0][1]
    _write_backup(tmp_path, age_h=0.1)
    run(e)
    assert len(f.sent) == 2 and "normalizado" in f.sent[1][1]
    run(e)
    assert len(f.sent) == 2


def test_backup_verify_failed_alerts_then_recovers(env, tmp_path):
    f, e = env
    _write_backup(tmp_path, verify_ok=False)
    run(e)
    run(e)
    assert len(f.sent) == 1 and "verifica" in f.sent[0][1]
    _write_backup(tmp_path, verify_ok=True)
    run(e)
    assert len(f.sent) == 2 and "normalizado" in f.sent[1][1]


def test_backup_absent_is_silent(env):
    f, e = env
    for _ in range(3):
        run(e)
    assert f.sent == []


def test_backup_without_last_ok_alerts_once(env, tmp_path):
    f, e = env
    _backup_file(tmp_path).write_text(json.dumps({"last_ok": None, "last_error": "boom"}))
    run(e)
    run(e)
    assert len(f.sent) == 1 and "nunca" in f.sent[0][1] and "boom" not in f.sent[0][1]


@pytest.mark.parametrize("raw", ["{not json", "[1, 2]", '{"last_ok": "ontem"}'])
def test_backup_unreadable_alerts_once(env, tmp_path, raw):
    f, e = env
    _backup_file(tmp_path).write_text(raw)
    r = run(e)
    run(e)
    assert r.returncode == 0 and len(f.sent) == 1 and "ileg" in f.sent[0][1]


def test_backup_age_limit_36h(env, tmp_path):
    f, e = env
    _write_backup(tmp_path, age_h=35 + 59 / 60)
    run(e)
    assert f.sent == []
    _write_backup(tmp_path, age_h=36 + 1 / 60)
    run(e)
    assert len(f.sent) == 1


def test_backup_dry_run_sends_nothing(env, tmp_path):
    f, e = env
    _write_backup(tmp_path, age_h=40)
    assert "backup alert" in run(e, "--dry-run").stdout
    assert f.sent == [] and not (tmp_path / "evi-watchdog").exists()
    run(e)
    assert len(f.sent) == 1


def test_backup_step_is_pure_and_does_not_repeat():
    mod = importlib.machinery.SourceFileLoader("evi_watchdog_mod", str(SCRIPT))
    spec = importlib.util.spec_from_loader(mod.name, mod)
    w = importlib.util.module_from_spec(spec)
    mod.exec_module(w)
    now = datetime(2026, 1, 3, tzinfo=timezone.utc)
    stale = json.dumps({"last_ok": "2026-01-01T00:00:00+00:00"})
    fresh = json.dumps({"last_ok": "2026-01-02T23:00:00+00:00", "verify_ok": True})
    a, act, txt = w.backup_step(stale, now, 0)
    assert (a, act) == (1, "alert") and txt
    assert w.backup_step(stale, now, 1) == (1, "none", "")
    assert w.backup_step(fresh, now, 1)[:2] == (0, "recovered")
    assert w.backup_step(fresh, now, 0) == (0, "none", "")
    assert w.backup_step(None, now, 1) == (1, "none", "")


def _load_wd():
    ld = importlib.machinery.SourceFileLoader("evi_watchdog_mod2", str(SCRIPT))
    spec = importlib.util.spec_from_loader(ld.name, ld)
    w = importlib.util.module_from_spec(spec)
    ld.exec_module(w)
    return w


def test_backup_step_exploding_does_not_break_other_checks(tmp_path, monkeypatch):
    w = _load_wd()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("EVI_WATCHDOG_ENV_FILE", str(tmp_path / "no.env"))
    monkeypatch.setenv("EVI_SOURCE_ALERTS_ENABLED", "false")
    monkeypatch.setenv("EVI_WATCHDOG_URL", "http://127.0.0.1:1/health")
    monkeypatch.setattr(w, "whatsapp_step", lambda s, n, d: ({"wa_failures": 5}, 0))
    monkeypatch.setattr(w, "send_telegram", lambda t: True)

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(w, "run_backup_step", boom)
    assert w.main([]) == 0
    st = w.load_state(tmp_path / "evi-watchdog" / "state")
    assert st["wa_failures"] == 5 and st["failures"] == 1 and st["backup_alerted"] == 0
    assert w.main([]) == 0
    st = w.load_state(tmp_path / "evi-watchdog" / "state")
    assert st["failures"] == 2 and st["alerted"] == 1


@pytest.mark.parametrize("payload", [b"\xff\xfe\x00", b"[" * 100000, b"x" * 1_100_000], ids=["bad-bytes", "deep", "huge"])
def test_backup_pathological_file_alerts_once(env, tmp_path, payload):
    f, e = env
    _backup_file(tmp_path).write_bytes(payload)
    r = run(e)
    run(e)
    assert r.returncode == 0 and len(f.sent) == 1 and "ileg" in f.sent[0][1]


def test_backup_directory_in_place_of_file_alerts_once(env, tmp_path):
    f, e = env
    _backup_file(tmp_path).mkdir()
    run(e)
    run(e)
    assert len(f.sent) == 1 and "ileg" in f.sent[0][1]


def test_backup_naive_last_ok_is_local_time(env, tmp_path):
    f, e = env
    # evi-backup writes naive LOCAL time; run the watchdog in a far-from-UTC zone
    e["TZ"] = "America/Sao_Paulo"
    local = datetime.now(timezone(timedelta(hours=-3)))
    for age, expect in ((33.5, 0), (36.5, 1)):
        ts = (local - timedelta(hours=age)).replace(tzinfo=None).isoformat(timespec="seconds")
        _backup_file(tmp_path).write_text(json.dumps({"last_ok": ts, "verify_ok": True}))
        (tmp_path / "evi-watchdog" / "state").unlink(missing_ok=True)
        f.sent.clear()
        run(e)
        assert len(f.sent) == expect, age


def test_backup_last_ok_in_future_alerts_once(env, tmp_path):
    f, e = env
    _write_backup(tmp_path, age_h=-5)
    run(e)
    run(e)
    assert len(f.sent) == 1 and "inconsistente" in f.sent[0][1]


def test_backup_failed_verify_persists_until_next_ok_verify(env, tmp_path):
    f, e = env
    _write_backup(tmp_path, age_h=1, verify_ok=False)
    run(e)
    _write_backup(tmp_path, age_h=0.1, verify_ok=False)  # new backup, still unverified
    run(e)
    assert len(f.sent) == 1 and "pr%C3%B3xima" in f.sent[0][1]
    _write_backup(tmp_path, age_h=0.1, verify_ok=True)
    run(e)
    assert len(f.sent) == 2 and "normalizado" in f.sent[1][1]
