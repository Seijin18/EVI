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

    def __init__(self, fail_on=None, tar_rc=0, tar_err="", rsync_rc=0, agent_running=True, hang_on=None,
                 estudos=False):
        self.pipelines, self.outputs, self.runs = [], [], []
        self.fail_on, self.tar_rc, self.tar_err, self.rsync_rc = fail_on, tar_rc, tar_err, rsync_rc
        self.agent_running, self.hang_on, self.estudos = agent_running, hang_on, estudos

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
        if "/watched_folders/estudos" in " ".join(cmd):  # checagem de existencia do diretorio de estudos
            return (0 if self.estudos else 1), ""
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
    # no meio: 1 ps do agent-api e 1 checagem do diretorio de estudos
    assert len(r.outputs) == 2 * n + 2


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


def test_main_verify_dispatches_to_verify_with_isolated_state(tmp_path, capsys):
    env = {"XDG_STATE_HOME": str(tmp_path / "st"), "EVI_BACKUP_DIR": str(tmp_path / "none")}
    assert eb.main(["--verify"], io=mkio(tmp_path), environ=env) != 0
    assert "nenhum backup" in capsys.readouterr().err
    assert json.loads((tmp_path / "st" / "evi" / "backup.json").read_text())["verify_ok"] is False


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


# ------------------------------------------------------------------ SCN-BKP-03/04 (--verify)
# GPG real com GNUPGHOME efemero; docker simulado (o estagio docker de um pipeline vira `wc -c`,
# entao a descriptografia real acontece e so o Postgres e falso).

import signal  # noqa: E402
import tarfile  # noqa: E402

HAVE_GPG = shutil.which("gpg") is not None and shutil.which("gpgconf") is not None
needs_gpg = pytest.mark.skipif(not HAVE_GPG, reason="gpg ausente")
ENV_SECRET = b"SECRET_TOKEN=do-not-leak-123\n"
COUNTS = {"messages": 10, "Message": 5, "reminders": 3}


def _gpg(home, *args, inp=None):
    return subprocess.run(["gpg", "--homedir", str(home), "--batch", "--yes", *args], input=inp,
                          capture_output=True, check=True).stdout


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    home = tmp_path_factory.mktemp("gnupg")
    os.chmod(home, 0o700)
    pub = tmp_path_factory.mktemp("gnupg-pub")  # producao: so a chave publica na maquina
    os.chmod(pub, 0o700)
    out = {"home": home, "pub": pub}
    for tag, pw in (("a", ""), ("b", ""), ("p", "pw")):
        uid = f"{tag}@evi.test"
        loop = ("--pinentry-mode", "loopback")
        _gpg(home, *loop, "--passphrase", pw, "--quick-gen-key", uid, "default", "default", "never")
        sec = home / f"{tag}.sec.asc"
        sec.write_bytes(_gpg(home, *loop, "--passphrase", pw, "--armor", "--export-secret-keys", uid))
        _gpg(pub, "--import", inp=_gpg(home, "--export", uid))
        out[tag] = {"uid": uid, "sec": sec}
    yield out
    for h in (home, pub):
        subprocess.run(["gpgconf", "--homedir", str(h), "--kill", "all"], capture_output=True)


def _tar_bytes(tmp_path, files):
    p = tmp_path / "t.tar"
    with tarfile.open(p, "w") as t:
        for name, data in files.items():
            f = tmp_path / "src.bin"
            f.write_bytes(data)
            t.add(f, arcname=name)
    return p.read_bytes()


def make_backup(tmp_path, keys, to="a", name="20261107-033000", counts=None, tar_entries=2, estudos=False):
    home, uid = keys["home"], keys[to]["uid"]
    d = tmp_path / "daily" / name
    d.mkdir(parents=True)
    plain = {"evidb.dump.gpg": b"PGDMP-evidb" + os.urandom(64), "windmill.dump.gpg": b"PGDMP-wm" + os.urandom(64),
             "globals.sql.gpg": b"CREATE ROLE x;\n", "env.gpg": ENV_SECRET,
             "contact_memory.tar.gpg": _tar_bytes(tmp_path, {"contact_memory/a": b"1", "contact_memory/b": b"2"}),
             "workspace.tar.gpg": _tar_bytes(tmp_path, {"x": b"1", "y": b"2"})}
    if estudos:
        plain["estudos.tar.gpg"] = _tar_bytes(tmp_path, {"estudos/a.pdf": b"1", "estudos/b.md": b"2"})
    files = []
    for n, data in plain.items():
        _gpg(home, "--trust-model", "always", "--encrypt", "--recipient", uid, "-o", str(d / n), inp=data)
        f = {"name": n, "bytes": (d / n).stat().st_size, "sha256": eb.sha256_file(d / n)}
        if n.endswith(".tar.gpg"):
            f["tar_entries"] = tar_entries
        files.append(f)
    c = COUNTS if counts is None else counts
    man = {"format_version": 1, "recipient": uid, "databases": ["evidb", "windmill"], "files": files,
           "counts_before": c, "counts_after": {k: (v + 2 if v is not None else None) for k, v in c.items()},
           "counts_semantics": eb.COUNTS_SEMANTICS}
    (d / "MANIFEST.json").write_text(json.dumps(man))
    return d


class SimRunner(eb.Runner):
    """gpg/tar/wc reais; docker simulado e registrado."""

    def __init__(self, counts=None, fail_restore=None, signal_on=None, extra_err=""):
        self.signal_on, self.extra_err = signal_on, extra_err
        self.calls, self.docker, self.homes, self.sunk = [], [], [], {}
        self.counts = dict(COUNTS) if counts is None else counts
        self.fail_restore = fail_restore
        self.removed = []

    def _note(self, cmd):
        self.calls.append(cmd)
        if "--homedir" in cmd:
            self.homes.append(cmd[cmd.index("--homedir") + 1])

    def stream(self, cmds, stdin_file=None, timeout=60):
        for c in cmds:
            self._note(c)
        if self.signal_on and any(self.signal_on in " ".join(c) for c in cmds):
            os.kill(os.getpid(), signal.SIGTERM)
        real = [["wc", "-c"] if c[0] == "docker" else c for c in cmds]
        for c in cmds:
            if c[0] == "docker":
                self.docker.append(c)
        rcs, lines, nbytes, err = super().stream(real, stdin_file, timeout)
        if self.fail_restore and any(self.fail_restore in " ".join(c) for c in cmds if c[0] == "docker"):
            rcs[-1] = 1
            err += self.extra_err
        return rcs, lines, nbytes, err

    def output(self, cmd, timeout=60):
        self._note(cmd)
        if cmd[0] == "docker":
            self.docker.append(cmd)
            if cmd[1] == "run":
                return 0, "cid\n"
            if "psql" in cmd:
                tbl = cmd[-1].split('"')[1]
                v = self.counts.get(tbl)
                return (0, f"{v}\n") if v is not None else (1, "")
        return super().output(cmd, timeout)

    def run(self, cmd, timeout=60):
        self._note(cmd)
        if cmd[0] == "docker":
            self.docker.append(cmd)
            if cmd[1] == "rm":
                self.removed.append(cmd[-1])
            return 0
        return super().run(cmd, timeout)


@pytest.fixture
def genv(keys, monkeypatch, tmp_path):
    monkeypatch.setenv("GNUPGHOME", str(keys["pub"]))  # SO publicas: sem chave privada, como em producao
    run = tmp_path / "xdg-run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))


def vcfg(tmp_path, recipient):
    return {**mkcfg(tmp_path, recipient=recipient), "timeout": 60}


def vstate(cfg):
    return json.loads(cfg["state_file"].read_text())


@needs_gpg
def test_verify_integrity_passes_without_key_and_never_decrypts_or_uses_docker(tmp_path, keys, genv, capsys):
    make_backup(tmp_path, keys)
    r = SimRunner()
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r)) == 0
    st = vstate(cfg)
    assert st["verify_ok"] is True and st["verify_mode"] == "integrity" and st["verify_at"]
    assert st["last_verify_error"] is None
    assert "integrity only" in capsys.readouterr().out
    assert r.docker == []
    flat = [a for c in r.calls for a in c]
    assert not {"--decrypt", "-d", "--import"} & set(flat)
    assert "--list-only" in flat and "--pinentry-mode" in flat
    assert not any("pg_restore" in a for a in flat)


@needs_gpg
def test_verify_does_not_erase_backup_state(tmp_path, keys, genv):
    make_backup(tmp_path, keys)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    eb.write_state(cfg["state_file"], {"last_ok": "2026-11-07T03:30:00", "last_size": 7})
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) == 0
    st = vstate(cfg)
    assert st["last_ok"] == "2026-11-07T03:30:00" and st["last_size"] == 7 and mode(cfg["state_file"]) == 0o600


@needs_gpg
def test_verify_picks_latest_valid_and_ignores_partial(tmp_path, keys, genv):
    make_backup(tmp_path, keys, name="20261106-033000")
    new = make_backup(tmp_path, keys, name="20261107-033000")
    (tmp_path / "daily" / "20261108-033000.partial").mkdir()
    (new / "evidb.dump.gpg").write_bytes(b"corrompido")  # o mais recente valido esta quebrado
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) == 1
    assert "20261107" not in vstate(cfg)["last_verify_error"] or "evidb.dump.gpg" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_scn_bkp_04_truncated_file_fails_sha256_and_records_error(tmp_path, keys, genv, capsys):
    d = make_backup(tmp_path, keys)
    raw = (d / "evidb.dump.gpg").read_bytes()
    (d / "evidb.dump.gpg").write_bytes(raw[: len(raw) // 2])
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    st = vstate(cfg)
    assert st["verify_ok"] is False and "SHA-256" in st["last_verify_error"] and "evidb.dump.gpg" in st["last_verify_error"]
    assert "SHA-256" in capsys.readouterr().err


@needs_gpg
def test_verify_missing_file_fails(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys)
    (d / "windmill.dump.gpg").unlink()
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "ausente" in vstate(cfg)["last_verify_error"] and vstate(cfg)["verify_ok"] is False


@needs_gpg
def test_verify_plaintext_file_in_dir_fails(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys)
    (d / "dump.sql").write_bytes(PLAIN_MARKER)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "dump.sql" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_verify_wrong_recipient_fails(tmp_path, keys, genv):
    make_backup(tmp_path, keys, to="a")
    cfg = vcfg(tmp_path, keys["b"]["uid"])  # esperado: b; arquivos cifrados para a
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "destinatario" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_verify_non_gpg_content_with_matching_sha_fails(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys)
    (d / "env.gpg").write_bytes(ENV_SECRET)  # texto puro com extensao .gpg
    man = json.loads((d / "MANIFEST.json").read_text())
    for f in man["files"]:
        if f["name"] == "env.gpg":
            f["bytes"], f["sha256"] = len(ENV_SECRET), eb.sha256_file(d / "env.gpg")
    (d / "MANIFEST.json").write_text(json.dumps(man))
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "env.gpg" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_scn_bkp_03_restore_with_key_counts_within_range_passes(tmp_path, keys, genv, capsys):
    make_backup(tmp_path, keys)
    r = SimRunner(counts={"messages": 11, "Message": 5, "reminders": 5})  # dentro de [before, after]
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) == 0
    st = vstate(cfg)
    assert st["verify_ok"] is True and st["verify_mode"] == "restore"
    run = next(c for c in r.docker if c[1] == "run")
    for flag in ("--rm", "-d", "--tmpfs", "--memory", "512m", "postgres:15-alpine"):
        assert flag in run
    assert run[run.index("--network") + 1] == "none"
    restored = [c for c in r.docker if "pg_restore" in c]
    assert {c[c.index("-d") + 1] for c in restored} == {"evidb", "windmill"}
    assert any("psql" in c and "-i" in c for c in r.docker)  # globals antes
    assert [c for c in r.docker if c[1] == "rm"][0][-1] == run[run.index("--name") + 1]
    assert ENV_SECRET.decode().strip() not in capsys.readouterr().out


@needs_gpg
@pytest.mark.parametrize("counts", [{"messages": 9, "Message": 5, "reminders": 3},
                                    {"messages": 10, "Message": 5, "reminders": 6}])
def test_scn_bkp_03_counts_outside_range_fail(tmp_path, keys, genv, counts):
    make_backup(tmp_path, keys)
    r = SimRunner(counts=counts)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) != 0
    st = vstate(cfg)
    assert st["verify_ok"] is False and "fora de" in st["last_verify_error"]
    assert r.removed  # container removido mesmo em falha


@needs_gpg
def test_restore_null_manifest_count_is_ignored_with_warning(tmp_path, keys, genv, capsys):
    make_backup(tmp_path, keys, counts={"messages": 10, "turn_log": None})
    r = SimRunner(counts={"messages": 10})
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) == 0
    assert "turn_log" in capsys.readouterr().err


@needs_gpg
def test_restore_tar_entries_mismatch_fails(tmp_path, keys, genv):
    make_backup(tmp_path, keys, tar_entries=3)  # tar real tem 2 entradas
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner()), str(keys["a"]["sec"])) != 0
    assert "entradas" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_restore_decryption_only_works_with_the_right_key(tmp_path, keys, genv):
    make_backup(tmp_path, keys, to="a")
    r = SimRunner()
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["b"]["sec"])) != 0  # chave errada
    assert vstate(cfg)["verify_ok"] is False and "decifrar" in vstate(cfg)["last_verify_error"]
    assert r.removed
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner()), str(keys["a"]["sec"])) == 0


@needs_gpg
def test_restore_failure_in_pg_restore_fails_and_cleans_up(tmp_path, keys, genv):
    make_backup(tmp_path, keys)
    r = SimRunner(fail_restore="pg_restore")
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) != 0
    assert r.removed and vstate(cfg)["verify_mode"] == "restore"


@needs_gpg
def test_verify_key_is_never_persisted_temp_gnupghome_removed(tmp_path, keys, genv):
    make_backup(tmp_path, keys)
    for fail in (None, "pg_restore"):
        r = SimRunner(fail_restore=fail)
        eb.run_verify(vcfg(tmp_path, keys["a"]["uid"]), mkio(tmp_path, r), str(keys["a"]["sec"]))
        homes = {h for h in r.homes}
        assert homes and all(not Path(h).exists() for h in homes)
        assert str(keys["home"]) not in homes and str(keys["pub"]) not in homes
        assert all(Path(h).parent == Path(os.environ["XDG_RUNTIME_DIR"]) for h in homes)
        assert ["gpgconf", "--homedir", next(iter(homes)), "--kill", "all"] in r.calls
    # a chave privada nao foi instalada no chaveiro "da maquina" (so-publico)
    listing = subprocess.run(["gpg", "--homedir", str(keys["pub"]), "--list-secret-keys", "--with-colons"],
                             capture_output=True, text=True).stdout
    assert "sec:" not in listing


@needs_gpg
def test_verify_key_file_missing_fails_without_touching_docker(tmp_path, keys, genv):
    make_backup(tmp_path, keys)
    r = SimRunner()
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(tmp_path / "nao-existe.asc")) != 0
    assert r.docker == [] and vstate(cfg)["verify_ok"] is False


def test_verify_no_backup_fails_and_records(tmp_path):
    cfg = vcfg(tmp_path, "ABCD1234")
    assert eb.run_verify(cfg, mkio(tmp_path, FakeRunner())) != 0
    assert vstate(cfg)["verify_ok"] is False and "nenhum backup" in vstate(cfg)["last_verify_error"]


def test_verify_lock_busy_exits_4_without_state(tmp_path):
    cfg = vcfg(tmp_path, "ABCD1234")
    fd = eb.acquire_lock(cfg["state_file"])
    try:
        assert eb.run_verify(cfg, mkio(tmp_path, FakeRunner())) == 4
    finally:
        os.close(fd)
    assert not cfg["state_file"].exists()


def test_parser_verify_key_requires_verify(capsys):
    with pytest.raises(SystemExit) as e:
        eb.main(["--verify-key", "k.asc"])
    assert e.value.code == 2
    a = eb.build_parser().parse_args(["--verify", "--verify-key", "k.asc"])
    assert a.verify and a.verify_key == "k.asc"


def patch_manifest(d, fn):
    p = d / "MANIFEST.json"
    man = json.loads(p.read_text())
    fn(man)
    p.write_text(json.dumps(man))


@needs_gpg
def test_integrity_with_public_only_keyring_passes_and_rejects_other_key(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys, to="a")
    man = json.loads((d / "MANIFEST.json").read_text())
    io = mkio(tmp_path, SimRunner())
    eb.check_integrity(io, vcfg(tmp_path, keys["a"]["uid"]), d, man)  # sem chave privada: passa
    with pytest.raises(eb.BackupError, match="destinatario"):
        eb.check_integrity(io, vcfg(tmp_path, keys["b"]["uid"]), d, man)


@needs_gpg
@pytest.mark.parametrize("got,ok", [(9, True), (10, True), (11, False)])
def test_counts_accept_deleted_rows_min_max(tmp_path, keys, genv, got, ok):
    d = make_backup(tmp_path, keys, counts={"messages": 10})
    patch_manifest(d, lambda m: m.update(counts_after={"messages": 9}))
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    rc = eb.run_verify(cfg, mkio(tmp_path, SimRunner(counts={"messages": got})), str(keys["a"]["sec"]))
    assert (rc == 0) is ok


def test_counts_semantics_documents_min_max():
    assert "min..max" in eb.COUNTS_SEMANTICS and "deleted" in eb.COUNTS_SEMANTICS


@needs_gpg
@pytest.mark.parametrize("counts", [{}, {"messages": None, "Message": None}])
def test_restore_without_any_compared_table_fails(tmp_path, keys, genv, capsys, counts):
    make_backup(tmp_path, keys, counts=counts)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner()), str(keys["a"]["sec"])) != 0
    st = vstate(cfg)
    assert st["verify_ok"] is False and "nenhuma tabela" in st["last_verify_error"]
    assert "restauracao provada" not in capsys.readouterr().out


@needs_gpg
def test_sigterm_during_restore_cleans_up_and_restores_handlers(tmp_path, keys, genv):
    make_backup(tmp_path, keys)
    before = {s_: signal.getsignal(s_) for s_ in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    r = SimRunner(signal_on="pg_restore")
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) != 0
    assert r.removed and r.homes and all(not Path(h).exists() for h in r.homes)
    assert ["gpgconf", "--homedir", r.homes[0], "--kill", "all"] in r.calls
    assert vstate(cfg)["verify_ok"] is False and "interrompido" in vstate(cfg)["last_verify_error"]
    assert {s_: signal.getsignal(s_) for s_ in before} == before


@needs_gpg
def test_passphrase_protected_key_gives_clear_message(tmp_path, keys, genv):
    make_backup(tmp_path, keys, to="p")
    cfg = vcfg(tmp_path, keys["p"]["uid"])
    r = SimRunner()
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["p"]["sec"])) != 0
    err = vstate(cfg)["last_verify_error"]
    assert "tem senha" in err and "exporte uma copia sem senha" in err
    assert r.removed


@needs_gpg
def test_integrity_requires_configured_recipient_and_ignores_manifest_recipient(tmp_path, keys, genv):
    make_backup(tmp_path, keys)  # manifesto declara a@evi.test
    cfg = vcfg(tmp_path, "")
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "EVI_BACKUP_GPG_RECIPIENT" in vstate(cfg)["last_verify_error"]


@needs_gpg
@pytest.mark.parametrize("recipient", ["@evi.test", "ninguem@evi.test"])
def test_recipient_must_match_exactly_one_public_key(tmp_path, keys, genv, recipient):
    make_backup(tmp_path, keys)
    cfg = vcfg(tmp_path, recipient)
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "exatamente uma" in vstate(cfg)["last_verify_error"]


@needs_gpg
@pytest.mark.parametrize("bad", ["../evil.gpg", "/etc/passwd", "sub/x.gpg", ".."])
def test_manifest_with_path_in_file_name_is_refused(tmp_path, keys, genv, bad):
    d = make_backup(tmp_path, keys)
    patch_manifest(d, lambda m: m["files"].append({"name": bad, "bytes": 1, "sha256": "0"}))
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) != 0
    assert "suspeito" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_manifest_with_sql_in_table_name_is_refused_before_any_docker(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys)
    patch_manifest(d, lambda m: m["counts_before"].update({'x"; drop table y; --': 1}))
    r = SimRunner()
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) != 0
    assert "suspeito" in vstate(cfg)["last_verify_error"] and r.docker == []


@needs_gpg
def test_verify_dir_recorded_in_state(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) == 0
    assert vstate(cfg)["verify_dir"] == str(d)


@needs_gpg
def test_pg_restore_failure_reports_only_object_names_never_data(tmp_path, keys, genv):
    make_backup(tmp_path, keys)
    noise = ("pg_restore: error: Error from TOC entry 99; 0 123 TABLE DATA messages evi\n"
             "pg_restore: error: COPY failed for table \"messages\": ERROR: bad value SECRET-ROW-42\n"
             "DETAIL: Key (body)=(SECRET-ROW-42)\n")
    r = SimRunner(fail_restore="pg_restore", extra_err=noise)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, r), str(keys["a"]["sec"])) != 0
    err = vstate(cfg)["last_verify_error"]
    assert "TABLE DATA messages" in err and "SECRET-ROW" not in err and "rc=" in err


def test_tar_entries_ignore_compose_and_gpg_noise_in_backup_and_counter(tmp_path):
    noise = ("time=2026-11-07T03:30:00Z level=warning msg=orphans\nWARN[0000] x\nWarning: y\ngpg: note\n"
             "tar: Removing leading\ncontact_memory/\ncontact_memory/a.json\ncontact_memory/b.json\n")
    assert eb.count_tar_entries(noise) == 3
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path, FakeRunner(tar_err=noise))) == 0
    man = json.loads((cfg["dir"] / "20261107-033000" / "MANIFEST.json").read_text())
    assert {f["name"]: f.get("tar_entries") for f in man["files"]}["contact_memory.tar.gpg"] == 3


# ------------------------------------------------------------------ SCN-STUDY-08 (estudos no backup)

def _estudos_tars(r):
    return [c[0] for c in r.pipelines if "tar" in c[0] and "estudos" in c[0]]


def test_backup_with_estudos_lists_encrypted_tar_with_entries(tmp_path):
    r = FakeRunner(estudos=True, tar_err="estudos/\nestudos/a.pdf\nestudos/b.md\n")
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path, r)) == 0
    final = cfg["dir"] / "20261107-033000"
    by = {f["name"]: f for f in json.loads((final / "MANIFEST.json").read_text())["files"]}
    f = by["estudos.tar.gpg"]
    assert f["tar_entries"] == 3 and f["sha256"] == eb.sha256_file(final / "estudos.tar.gpg")
    assert mode(final / "estudos.tar.gpg") == 0o600
    assert (final / "estudos.tar.gpg").read_bytes().startswith(b"-----BEGIN PGP MESSAGE-----")
    (tar,) = _estudos_tars(r)
    assert "agent-api" in tar and tar[tar.index("-C") + 1] == "/watched_folders" and tar[-1] == "estudos"


def test_backup_without_estudos_skips_it_and_manifest_does_not_list_it(tmp_path):
    r = FakeRunner(estudos=False)
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path, r)) == 0
    final = cfg["dir"] / "20261107-033000"
    assert not (final / "estudos.tar.gpg").exists() and _estudos_tars(r) == []
    man = json.loads((final / "MANIFEST.json").read_text())
    assert "estudos.tar.gpg" not in {f["name"] for f in man["files"]}


def test_estudos_check_runs_inside_agent_api_container(tmp_path):
    r = FakeRunner()
    eb.run_backup(mkcfg(tmp_path), mkio(tmp_path, r))
    chk = [c for c in r.outputs if "/watched_folders/estudos" in " ".join(c)]
    assert len(chk) == 1 and "agent-api" in chk[0] and chk[0][-2:-1] == ["-c"]
    assert "test -d /watched_folders/estudos" in chk[0][-1] and "ls -A" in chk[0][-1]


def test_estudos_tar_failure_fails_backup_without_promoting(tmp_path):
    r = FakeRunner(estudos=True, fail_on="estudos")
    cfg = mkcfg(tmp_path)
    assert eb.run_backup(cfg, mkio(tmp_path, r)) == 1
    assert not [p for p in cfg["dir"].iterdir()]


def test_estudos_unreadable_file_fails_backup(tmp_path):
    r = FakeRunner(estudos=True, tar_err="tar: estudos/x.pdf: Cannot open: Permission denied\n")
    assert eb.run_backup(mkcfg(tmp_path), mkio(tmp_path, r)) == 1


def test_host_tar_includes_estudos_only_when_dir_has_files(tmp_path):
    r = FakeRunner()
    io = mkio(tmp_path, r)
    eb.run_backup({**mkcfg(tmp_path), "host_tar": True}, io)
    assert _estudos_tars(r) == []
    d = io.root / "watched_folders" / "estudos"
    d.mkdir(parents=True)
    r2 = FakeRunner()
    cfg = {**mkcfg(tmp_path / "b"), "host_tar": True}
    eb.run_backup(cfg, mkio(tmp_path, r2))
    assert _estudos_tars(r2) == []  # diretorio vazio
    (d / "a.md").write_text("x")
    r3 = FakeRunner()
    eb.run_backup({**mkcfg(tmp_path / "c"), "host_tar": True}, mkio(tmp_path, r3))
    (tar,) = _estudos_tars(r3)
    assert tar[0] == "tar" and tar[-1] == "estudos" and tar[tar.index("-C") + 1].endswith("watched_folders")


@needs_gpg
def test_verify_with_estudos_passes_integrity_and_restore(tmp_path, keys, genv):
    make_backup(tmp_path, keys, estudos=True)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) == 0
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner()), str(keys["a"]["sec"])) == 0


@needs_gpg
def test_verify_without_estudos_passes(tmp_path, keys, genv):
    make_backup(tmp_path, keys, estudos=False)
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) == 0
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner()), str(keys["a"]["sec"])) == 0


@needs_gpg
def test_verify_detects_truncated_estudos_file(tmp_path, keys, genv, capsys):
    d = make_backup(tmp_path, keys, estudos=True)
    p = d / "estudos.tar.gpg"
    p.write_bytes(p.read_bytes()[:-8])
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner())) == 1
    assert "estudos.tar.gpg" in capsys.readouterr().err and vstate(cfg)["verify_ok"] is False


@needs_gpg
def test_restore_estudos_tar_entries_mismatch_fails(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys, estudos=True)
    man = json.loads((d / "MANIFEST.json").read_text())
    for f in man["files"]:
        if f["name"] == "estudos.tar.gpg":
            f["tar_entries"] = 9
    (d / "MANIFEST.json").write_text(json.dumps(man))
    cfg = vcfg(tmp_path, keys["a"]["uid"])
    assert eb.run_verify(cfg, mkio(tmp_path, SimRunner()), str(keys["a"]["sec"])) == 1
    assert "estudos.tar.gpg" in vstate(cfg)["last_verify_error"]


@needs_gpg
def test_verify_unknown_extra_file_still_fails_with_estudos(tmp_path, keys, genv):
    d = make_backup(tmp_path, keys, estudos=True)
    (d / "outro.tar.gpg").write_bytes(b"x")
    assert eb.run_verify(vcfg(tmp_path, keys["a"]["uid"]), mkio(tmp_path, SimRunner())) == 1
    (d / "outro.tar.gpg").unlink()
    (d / "notas.txt").write_text("texto puro")
    assert eb.run_verify(vcfg(tmp_path, keys["a"]["uid"]), mkio(tmp_path, SimRunner())) == 1


@needs_gpg
def test_real_gpg_estudos_pipeline_no_plaintext_and_verifies(tmp_path, monkeypatch):
    home = _ephemeral_gpg(tmp_path, monkeypatch)
    try:
        io = eb.IO(runner=SubstRunner(["printf", "%s", PLAIN_MARKER.decode()]), now=lambda: NOW,
                   free_bytes=lambda p: 100 * GB, root=tmp_path / "repo")
        cfg = mkcfg(tmp_path, recipient="e2e@example.invalid")
        assert eb.run_backup(cfg, io) == 0  # SubstRunner.output devolve rc 0: estudos presente
        final = cfg["dir"] / "20261107-033000"
        assert (final / "estudos.tar.gpg").is_file() and mode(final / "estudos.tar.gpg") == 0o600
        assert PLAIN_MARKER not in (final / "estudos.tar.gpg").read_bytes()
        assert "estudos.tar.gpg" in {f["name"] for f in json.loads((final / "MANIFEST.json").read_text())["files"]}
    finally:
        subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"], capture_output=True)
