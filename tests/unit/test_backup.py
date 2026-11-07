"""scripts/evi-backup: SCN-BKP-01 (backup cifrado + manifesto), SCN-BKP-02 (retencao/recusas)."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "evi-backup"
_loader = importlib.machinery.SourceFileLoader("evi_backup", str(SCRIPT))
_spec = importlib.util.spec_from_loader("evi_backup", _loader)
eb = importlib.util.module_from_spec(_spec)
_loader.exec_module(eb)

NOW = datetime(2026, 11, 7, 3, 30, 0)
PLAIN_MARKER = b"PLAINTEXT-MARKER-XYZ"  # texto puro que nunca pode aparecer no disco
GB = 1024**3


class FakeRunner:
    """Grava bytes 'cifrados' no -o do gpg e registra os comandos."""

    def __init__(self, fail_on=None, tar_rc=0, tar_err="", rsync_rc=0, agent_running=True, hang_on=None):
        self.pipelines, self.outputs, self.runs = [], [], []
        self.fail_on, self.tar_rc, self.tar_err, self.rsync_rc = fail_on, tar_rc, tar_err, rsync_rc
        self.agent_running, self.hang_on = agent_running, hang_on

    def pipeline(self, cmds, cwd=None, timeout=1800):
        self.pipelines.append(cmds)
        out = Path(cmds[-1][cmds[-1].index("-o") + 1])
        if self.hang_on and self.hang_on in out.name:
            raise eb.BackupError("timeout de 1s em docker")
        if self.fail_on and self.fail_on in out.name:
            return [1] + [0] * (len(cmds) - 1), "boom"
        out.write_bytes(b"-----BEGIN PGP MESSAGE-----\x00" + os.urandom(16))
        rcs, err = [0] * len(cmds), ""
        if "tar" in cmds[0]:
            rcs[0] = self.tar_rc
            err = self.tar_err or "contact_memory/\ncontact_memory/a.json\ncontact_memory/b.json\n"
        return rcs, err

    def output(self, cmd, timeout=60):
        self.outputs.append(cmd)
        if "ps" in cmd and "agent-api" in cmd:
            return 0, ("abc123\n" if self.agent_running else "")
        return 0, "42\n"

    def run(self, cmd, timeout=1800):
        self.runs.append(cmd)
        if cmd[0] == "rsync" and self.rsync_rc == 0:
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)
        elif cmd[0] == "rsync":
            Path(cmd[-1]).mkdir(parents=True, exist_ok=True)  # rsync parcial deixa lixo
        return self.rsync_rc


def mkio(tmp_path, runner=None, free=100 * GB, now=NOW):
    root = tmp_path / "repo"
    root.mkdir(exist_ok=True)
    return eb.IO(runner=runner or FakeRunner(), now=lambda: now, free_bytes=lambda p: free, root=root)


def mkcfg(tmp_path, recipient="ABCD1234", extra=None):
    return {"recipient": recipient, "dir": tmp_path / "daily", "extra": extra,
            "agent_db": "evidb", "state_file": tmp_path / "state" / "evi" / "backup.json"}


def mode(p):
    return stat.S_IMODE(p.stat().st_mode)


def make_old(base, names):
    for n in names:
        (base / n).mkdir(parents=True)
        (base / n / "x.gpg").write_bytes(b"x")


# ------------------------------------------------------------------ SCN-BKP-01

def test_backup_creates_dated_encrypted_dir_with_manifest(tmp_path):
    io, cfg = mkio(tmp_path), mkcfg(tmp_path)
    assert eb.run_backup(cfg, io) == 0
    final = cfg["dir"] / "20261107-033000"
    assert final.is_dir() and mode(final) == 0o700
    assert not list(cfg["dir"].glob("*.partial"))
    names = {p.name for p in final.iterdir()}
    assert {"evidb.dump.gpg", "windmill.dump.gpg", "globals.sql.gpg", "contact_memory.tar.gpg",
            "workspace.tar.gpg", "env.gpg", "MANIFEST.json"} <= names
    for p in final.iterdir():
        assert mode(p) == 0o600
        assert PLAIN_MARKER not in p.read_bytes()
        if p.suffix == ".gpg":
            assert p.read_bytes().startswith(b"-----BEGIN PGP MESSAGE-----")
    man = json.loads((final / "MANIFEST.json").read_text())
    assert man["format_version"] == 1 and man["recipient"] == "ABCD1234"
    by = {f["name"]: f for f in man["files"]}
    assert set(by) == {n for n in names if n.endswith(".gpg")}
    for n, f in by.items():
        assert f["sha256"] == eb.sha256_file(final / n) and f["bytes"] == (final / n).stat().st_size
    for key in ("counts_before", "counts_after"):
        assert man[key]["messages"] == 42 and man[key]["Message"] == 42
        assert set(man[key]) == set(eb.AGENT_TABLES + eb.EVOLUTION_TABLES)
    assert "counts_before" in man["counts_semantics"] and "counts_after" in man["counts_semantics"]
    assert by["contact_memory.tar.gpg"]["tar_entries"] == 3 and "tar_entries" not in by["evidb.dump.gpg"]


def test_backup_pipelines_encrypt_with_recipient_and_never_write_plain(tmp_path):
    r = FakeRunner()
    eb.run_backup(mkcfg(tmp_path), mkio(tmp_path, r))
    assert len(r.pipelines) == 6
    tars = [c[0] for c in r.pipelines if "tar" in c[0]]
    assert len(tars) == 2 and all("agent-api" in c and "--ignore-failed-read" not in c for c in tars)
    for cmds in r.pipelines:
        gpg = cmds[-1]
        assert gpg[0] == "gpg" and "--encrypt" in gpg and gpg[gpg.index("--recipient") + 1] == "ABCD1234"
    flat = [" ".join(c) for p in r.pipelines for c in p]
    assert any("pg_dump -Fc" in c and "evidb" in c for c in flat)
    assert any("pg_dump -Fc" in c and "windmill" in c for c in flat)
    assert any("pg_dumpall --globals-only" in c for c in flat)
    assert any("psql" in " ".join(c) and 'count(*)' in " ".join(c) for c in r.outputs)


def test_state_file_written_with_safe_modes(tmp_path):
    cfg = mkcfg(tmp_path)
    eb.run_backup(cfg, mkio(tmp_path))
    sf = cfg["state_file"]
    assert mode(sf) == 0o600 and mode(sf.parent) == 0o700
    st = json.loads(sf.read_text())
    assert st["last_ok"] == "2026-11-07T03:30:00" and st["last_error"] is None
    assert st["last_dir"].endswith("20261107-033000") and st["last_size"] > 0
    assert st["verify_ok"] is None and st["verify_at"] is None


@pytest.mark.parametrize("rc", [1, 2])
def test_tar_nonzero_rc_fails_backup(tmp_path, rc):
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path, FakeRunner(tar_rc=rc))) != 0
    assert not list(cfg["dir"].iterdir())
    assert "falha" in json.loads(cfg["state_file"].read_text())["last_error"]


def test_tar_stderr_cannot_open_fails_even_with_rc_0(tmp_path):
    cfg = mkcfg(tmp_path)
    r = FakeRunner(tar_err="tar: contact_memory/x: Cannot open: Permission denied\n")
    assert eb.run_backup(cfg, mkio(tmp_path, r)) != 0
    assert not list(cfg["dir"].iterdir())
    assert "ilegivel" in json.loads(cfg["state_file"].read_text())["last_error"]


def test_agent_api_down_fails_clearly_without_host_fallback(tmp_path, capsys):
    cfg = mkcfg(tmp_path)
    r = FakeRunner(agent_running=False)
    assert eb.run_backup(cfg, mkio(tmp_path, r)) != 0
    assert "agent-api" in capsys.readouterr().err
    assert not any("tar" in c[0] and c[0] == "tar" for c in r.pipelines)
    assert not list(cfg["dir"].iterdir())


def test_host_tar_flag_uses_host_tar_and_fails_on_unreadable(tmp_path):
    cfg = {**mkcfg(tmp_path), "host_tar": True}
    r = FakeRunner(tar_rc=2)
    assert eb.run_backup(cfg, mkio(tmp_path, r)) != 0
    assert r.pipelines[-1][0][0] == "tar" and "--ignore-failed-read" not in r.pipelines[-1][0]


def test_counts_before_and_after_dumps(tmp_path):
    r = FakeRunner()
    eb.run_backup(mkcfg(tmp_path), mkio(tmp_path, r))
    n = len(eb.AGENT_TABLES + eb.EVOLUTION_TABLES)
    # ps do agent-api esta no meio: n consultas antes, 1 ps, n depois
    assert len(r.outputs) == 2 * n + 1


def test_timeout_in_pipeline_fails_with_last_error(tmp_path):
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path, FakeRunner(hang_on="windmill"))) != 0
    assert not list(cfg["dir"].iterdir())
    assert "timeout" in json.loads(cfg["state_file"].read_text())["last_error"]


def test_real_runner_timeout_kills_every_stage():
    t0 = __import__("time").monotonic()
    with pytest.raises(eb.BackupError, match="timeout"):
        eb.Runner().pipeline([["sleep", "30"], ["cat"]], timeout=0.5)
    assert __import__("time").monotonic() - t0 < 10


def test_real_runner_missing_last_stage_leaves_no_orphan(tmp_path):
    marker = f"orphan-{os.getpid()}"
    with pytest.raises(OSError):
        eb.Runner().pipeline([["sh", "-c", f"sleep 30 # {marker}"], ["/nonexistent/gpg-binary"]], timeout=5)
    ps = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True)
    assert ps.stdout.split() in ([], [str(os.getpid())])


def test_real_pipeline_rejects_failing_first_stage_end_to_end():
    rcs, _ = eb.Runner().pipeline([["false"], ["cat"]])
    assert rcs == [1, 0]
    assert any(rcs)  # build_files rejeita qualquer rc != 0


def test_lock_blocks_second_run_without_touching_state(tmp_path, capsys):
    cfg = mkcfg(tmp_path)
    fd = eb.acquire_lock(cfg["state_file"])
    assert fd is not None
    try:
        assert eb.acquire_lock(cfg["state_file"]) is None
        io = mkio(tmp_path)
        assert eb.run_backup(cfg, io) == 4
        assert "outro backup em andamento" in capsys.readouterr().err
        assert not cfg["state_file"].exists() and not io.runner.pipelines
    finally:
        os.close(fd)
    assert eb.run_backup(cfg, mkio(tmp_path)) == 0  # lock liberado


def test_state_write_failure_is_warning_not_traceback(tmp_path, capsys, monkeypatch):
    cfg = mkcfg(tmp_path)
    monkeypatch.setattr(eb.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    assert eb.run_backup(cfg, mkio(tmp_path)) == 0
    assert "nao foi possivel gravar o estado" in capsys.readouterr().err
    assert not list(cfg["state_file"].parent.glob(".backup.*"))


def test_invalid_database_name_refused(tmp_path):
    cfg = {**mkcfg(tmp_path), "agent_db": "evidb; rm -rf /"}
    io = mkio(tmp_path)
    assert eb.run_backup(cfg, io) != 0
    assert not io.runner.pipelines and not io.runner.outputs


def test_custom_agent_db_used_for_dump_and_counts(tmp_path):
    cfg = {**mkcfg(tmp_path), "agent_db": "mydb"}
    r = FakeRunner()
    assert eb.run_backup(cfg, mkio(tmp_path, r)) == 0
    assert (cfg["dir"] / "20261107-033000" / "mydb.dump.gpg").exists()
    assert all("-d mydb" in c[-1] for c in r.outputs if "psql" in c[-1])


def test_failure_removes_partial_and_keeps_previous_last_ok(tmp_path):
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path)) == 0
    later = datetime(2026, 11, 8, 3, 30, 0)
    rc = eb.run_backup(cfg, mkio(tmp_path, FakeRunner(fail_on="windmill"), now=later))
    assert rc != 0
    assert not list(cfg["dir"].glob("*.partial")) and not (cfg["dir"] / "20261108-033000").exists()
    st = json.loads(cfg["state_file"].read_text())
    assert st["last_ok"] == "2026-11-07T03:30:00" and "windmill" in st["last_error"]
    assert (cfg["dir"] / "20261107-033000").is_dir()


def test_dry_run_writes_nothing(tmp_path, capsys):
    io = mkio(tmp_path)
    env = {"EVI_BACKUP_GPG_RECIPIENT": "ABCD1234", "EVI_BACKUP_DIR": str(tmp_path / "daily"),
           "XDG_STATE_HOME": str(tmp_path / "state")}
    assert eb.main(["--dry-run"], io=io, environ=env) == 0
    out = capsys.readouterr().out
    assert "dry-run" in out and "ABCD1234" in out and "evidb" in out
    assert not (tmp_path / "daily").exists() and not (tmp_path / "state").exists()
    assert not io.runner.pipelines and not io.runner.outputs and not io.runner.runs


def test_verify_flag_is_explicitly_unimplemented(tmp_path, capsys):
    assert eb.main(["--verify"], io=mkio(tmp_path), environ={}) != 0
    assert "nao implementado" in capsys.readouterr().err


def test_env_loader_reads_only_allowed_keys_and_never_prints(tmp_path, capsys):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".env").write_text("EVI_BACKUP_GPG_RECIPIENT=KEY1\nOPENAI_API_KEY=sk-secret\nPOSTGRES_DB=\"mydb\"\n")
    cfg = eb.load_config({"EVI_BACKUP_DIR": "/x"}, root)
    assert cfg == {"EVI_BACKUP_DIR": "/x", "EVI_BACKUP_GPG_RECIPIENT": "KEY1", "POSTGRES_DB": "mydb"}
    assert "sk-secret" not in capsys.readouterr().out


# ------------------------------------------------------------------ SCN-BKP-02

def test_refuses_without_recipient(tmp_path):
    cfg = mkcfg(tmp_path, recipient="")
    io = mkio(tmp_path)
    assert eb.run_backup(cfg, io) != 0
    assert not io.runner.pipelines
    assert "GPG_RECIPIENT" in json.loads(cfg["state_file"].read_text())["last_error"]


def test_low_disk_with_9_dailies_deletes_nothing_and_records_error(tmp_path):
    cfg = mkcfg(tmp_path)
    names = [f"202611{d:02d}-033000" for d in range(1, 10)]
    make_old(cfg["dir"], names)
    io = mkio(tmp_path, free=1 * GB)
    assert eb.run_backup(cfg, io) != 0
    assert sorted(p.name for p in cfg["dir"].iterdir()) == names
    assert not io.runner.pipelines
    assert "espaco" in json.loads(cfg["state_file"].read_text())["last_error"]


def test_retention_7_daily_plus_4_weekly():
    # 12 semanas, 1 backup por dia nos ultimos 84 dias
    from datetime import timedelta
    names = [(NOW - timedelta(days=i)).strftime(eb.NAME_FMT) for i in range(84)]
    keep, doomed = eb.retention_split(names)
    assert keep[:7] == names[:7]
    older = keep[7:]
    assert len(older) == 4
    weeks = {datetime.strptime(n, eb.NAME_FMT).isocalendar()[:2] for n in older}
    assert len(weeks) == 4
    # cada semanal e o mais recente da sua semana entre os nao-diarios
    for n in older:
        wk = datetime.strptime(n, eb.NAME_FMT).isocalendar()[:2]
        cands = [m for m in names[7:] if datetime.strptime(m, eb.NAME_FMT).isocalendar()[:2] == wk]
        assert n == cands[0]
    assert set(keep) | set(doomed) == set(names) and not set(keep) & set(doomed)


def test_retention_ignores_foreign_names_and_keeps_only_valid(tmp_path):
    base = tmp_path / "daily"
    valid = [f"202610{d:02d}-033000" for d in range(1, 21)]
    foreign = ["notes", "20261001-0330", "20261001-033000.partial", "20261001-033000.bak"]
    make_old(base, valid + foreign)
    (base / "stray.txt").write_text("x")
    eb.apply_retention(base)
    left = {p.name for p in base.iterdir()}
    assert set(foreign) | {"stray.txt"} <= left
    assert set(valid[-7:]) <= left


def test_retention_never_deletes_sole_backup():
    assert eb.retention_split(["20261107-033000"]) == (["20261107-033000"], [])


def test_retention_runs_only_after_success(tmp_path):
    cfg = mkcfg(tmp_path)
    names = [f"202610{d:02d}-033000" for d in range(1, 21)]
    make_old(cfg["dir"], names)
    assert eb.run_backup(cfg, mkio(tmp_path, FakeRunner(fail_on="evidb"))) != 0
    assert sorted(p.name for p in cfg["dir"].iterdir()) == names
    assert eb.run_backup(cfg, mkio(tmp_path)) == 0
    assert len(list(cfg["dir"].iterdir())) < len(names) + 1


def test_stale_partials_cleaned(tmp_path):
    cfg = mkcfg(tmp_path)
    make_old(cfg["dir"], ["20261105-033000.partial", "20261107-020000.partial"])
    assert eb.run_backup(cfg, mkio(tmp_path)) == 0
    assert not (cfg["dir"] / "20261105-033000.partial").exists()
    assert (cfg["dir"] / "20261107-020000.partial").exists()  # < 24 h


def test_extra_dir_missing_sets_extra_ok_false_exit_0_and_is_not_created(tmp_path):
    extra = tmp_path / "nomount" / "backups"
    cfg = mkcfg(tmp_path, extra=extra)
    r = FakeRunner()
    assert eb.run_backup(cfg, mkio(tmp_path, r)) == 0
    st = json.loads(cfg["state_file"].read_text())
    assert st["extra_ok"] is False and st["last_error"] is None and st["last_ok"]
    assert not r.runs and not extra.exists() and not extra.parent.exists()


def test_extra_dir_parent_exists_but_dir_missing_is_not_created(tmp_path):
    (tmp_path / "usb").mkdir()
    cfg = mkcfg(tmp_path, extra=tmp_path / "usb" / "evi")
    assert eb.run_backup(cfg, mkio(tmp_path)) == 0
    assert json.loads(cfg["state_file"].read_text())["extra_ok"] is False
    assert not (tmp_path / "usb" / "evi").exists()


def test_extra_dir_present_rsyncs_to_partial_then_renames_and_applies_retention(tmp_path):
    extra = tmp_path / "usb" / "evi"
    make_old(extra, [f"202610{d:02d}-033000" for d in range(1, 21)])
    (extra / "keepme").mkdir()
    cfg = mkcfg(tmp_path, extra=extra)
    r = FakeRunner()
    assert eb.run_backup(cfg, mkio(tmp_path, r)) == 0
    cmd = r.runs[0]
    assert cmd[:3] == ["rsync", "-a", "--delete-after"] and cmd[-1].endswith("20261107-033000.partial/")
    assert (extra / "20261107-033000").is_dir() and not (extra / "20261107-033000.partial").exists()
    assert json.loads(cfg["state_file"].read_text())["extra_ok"] is True
    assert (extra / "keepme").is_dir() and len(list(extra.iterdir())) < 22


def test_rsync_failure_leaves_no_valid_named_dir_and_local_ok(tmp_path):
    extra = tmp_path / "usb" / "evi"
    extra.mkdir(parents=True)
    cfg = mkcfg(tmp_path, extra=extra)
    assert eb.run_backup(cfg, mkio(tmp_path, FakeRunner(rsync_rc=23))) == 0
    assert json.loads(cfg["state_file"].read_text())["extra_ok"] is False
    assert list(extra.iterdir()) == []
    assert (cfg["dir"] / "20261107-033000").is_dir()


# ------------------------------------------------------------------ pipeline real com GPG efemero

@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg ausente")
def test_real_gpg_pipeline_only_ephemeral_private_key_decrypts(tmp_path):
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    other = tmp_path / "gnupg2"
    other.mkdir(mode=0o700)
    env = {**os.environ, "GNUPGHOME": str(home)}
    gen = subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-gen-key", "evi-test@example.invalid",
                          "default", "default", "never"], env=env, capture_output=True)
    if gen.returncode != 0:
        pytest.skip("nao foi possivel gerar chave efemera")
    out = tmp_path / "fake.dump.gpg"
    old_home = os.environ.get("GNUPGHOME")
    os.environ["GNUPGHOME"] = str(home)
    try:
        rcs, _ = eb.Runner().pipeline([["printf", "%s", PLAIN_MARKER.decode()],
                                       eb._gpg("evi-test@example.invalid", out)])
    finally:
        if old_home is None:
            os.environ.pop("GNUPGHOME")
        else:
            os.environ["GNUPGHOME"] = old_home
    assert rcs == [0, 0] and out.exists()
    assert PLAIN_MARKER not in out.read_bytes()
    ok = subprocess.run(["gpg", "--batch", "--decrypt", str(out)], env=env, capture_output=True)
    subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"], capture_output=True)
    assert ok.returncode == 0 and ok.stdout == PLAIN_MARKER
    no = subprocess.run(["gpg", "--batch", "--decrypt", str(out)], env={**os.environ, "GNUPGHOME": str(other)},
                        capture_output=True)
    subprocess.run(["gpgconf", "--homedir", str(other), "--kill", "all"], capture_output=True)
    assert no.returncode != 0 and PLAIN_MARKER not in no.stdout


class SubstRunner(eb.Runner):
    """Runner real (gpg real) em que so o 1o estagio (docker/tar/cat) e trocado por um dump falso."""

    def __init__(self, first):
        self.first = first

    def pipeline(self, cmds, cwd=None, timeout=1800):
        return super().pipeline([self.first, *cmds[1:]], cwd=cwd, timeout=timeout)

    def output(self, cmd, timeout=60):
        return 0, "7\n"


def _ephemeral_gpg(tmp_path, monkeypatch):
    home = tmp_path / "gnupg-e2e"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("GNUPGHOME", str(home))
    (tmp_path / "repo").mkdir(exist_ok=True)
    gen = subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-gen-key", "e2e@example.invalid",
                          "default", "default", "never"], capture_output=True)
    if gen.returncode != 0:
        pytest.skip("nao foi possivel gerar chave efemera")
    return home


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg ausente")
def test_end_to_end_no_plaintext_on_disk_with_real_gpg(tmp_path, monkeypatch):
    home = _ephemeral_gpg(tmp_path, monkeypatch)
    try:
        io = eb.IO(runner=SubstRunner(["printf", "%s", PLAIN_MARKER.decode()]), now=lambda: NOW,
                   free_bytes=lambda p: 100 * GB, root=tmp_path / "repo")
        cfg = mkcfg(tmp_path, recipient="e2e@example.invalid")
        assert eb.run_backup(cfg, io) == 0
        files = [p for p in tmp_path.rglob("*") if p.is_file() and "gnupg-e2e" not in p.parts]
        assert files
        for p in files:
            assert PLAIN_MARKER not in p.read_bytes(), p
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"], capture_output=True)


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg ausente")
def test_end_to_end_failing_first_stage_rejected_with_real_pipeline(tmp_path, monkeypatch):
    home = _ephemeral_gpg(tmp_path, monkeypatch)
    try:
        io = eb.IO(runner=SubstRunner(["false"]), now=lambda: NOW, free_bytes=lambda p: 100 * GB,
                   root=tmp_path / "repo")
        cfg = mkcfg(tmp_path, recipient="e2e@example.invalid")
        assert eb.run_backup(cfg, io) != 0
        assert not list(cfg["dir"].iterdir())
        assert json.loads(cfg["state_file"].read_text())["last_ok"] is None
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"], capture_output=True)
