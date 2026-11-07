"""SCN-POL-01/02 — contact_policy defaults, seed, cache and failure modes (DB mocked)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import contact_policy as cp  # noqa: E402

PHONE = "5511999990000@s.whatsapp.net"
LID = "123456@lid"
GROUP = "120363000000000001@g.us"
GROUP2 = "120363000000000002@g.us"


class FakeDB:
    def __init__(self):
        self.rows = {}
        self.gets = 0
        self.fail = False

    def init_db(self):
        pass

    def get_contact_policy(self, jid):
        if self.fail:
            raise RuntimeError("db down")
        self.gets += 1
        return self.rows.get(jid)

    def upsert_contact_policy(self, jid, kind, ingest, send, *, label=None, updated_by=None, only_if_missing=False):
        if only_if_missing and jid in self.rows:
            return False
        self.rows[jid] = {"jid": jid, "kind": kind, "ingest": ingest, "send": send, "label": label, "updated_by": updated_by}
        return True

    def list_contact_policies(self):
        return list(self.rows.values())


@pytest.fixture
def fdb(monkeypatch):
    f = FakeDB()
    monkeypatch.setitem(sys.modules, "db", f)
    for k in ("EVI_WHATSAPP_GROUP_WHITELIST", "EVI_WHATSAPP_SKIP_GROUPS", "EVI_WHATSAPP_CONTROL_JIDS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("services.contact_identity.canonical_jid", lambda j: {LID: PHONE}.get(j, j))
    cp.reset_cache()
    yield f
    cp.reset_cache()


def test_defaults_by_kind(fdb):
    assert cp.ingest_allowed(PHONE) and cp.send_allowed(PHONE)
    assert not cp.ingest_allowed(GROUP) and not cp.send_allowed(GROUP)


def test_skip_groups_false_frees_ingest_only(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "false")
    assert cp.ingest_allowed(GROUP)
    assert not cp.send_allowed(GROUP)


def test_seed_idempotent_and_does_not_overwrite(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_GROUP_WHITELIST", f"{GROUP}, {GROUP2},{PHONE}")
    fdb.rows[GROUP2] = {"jid": GROUP2, "kind": "group", "ingest": False, "send": False}
    assert cp.seed_from_env() == 1
    assert cp.seed_from_env() == 0
    assert fdb.rows[GROUP] == {
        "jid": GROUP, "kind": "group", "ingest": True, "send": False, "label": None, "updated_by": "env-seed",
    }
    assert fdb.rows[GROUP2]["ingest"] is False
    assert PHONE not in fdb.rows


def test_lazy_seed_on_first_lookup(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_GROUP_WHITELIST", GROUP)
    assert cp.ingest_allowed(GROUP)
    assert not cp.send_allowed(GROUP)


def test_set_policy_partial_merge(fdb):
    r = cp.set_policy(PHONE, ingest=False, by="test")
    assert r["ingest"] is False and r["send"] is True  # send kept from default
    r = cp.set_policy(PHONE, send=False, by="test", label="Fulano")
    assert r["ingest"] is False and r["send"] is False
    assert fdb.rows[PHONE]["label"] == "Fulano" and fdb.rows[PHONE]["kind"] == "direct"
    g = cp.set_policy(GROUP, ingest=True, by="test")
    assert g["kind"] == "group" and g["send"] is False


def test_lid_and_phone_share_policy(fdb):
    cp.set_policy(LID, ingest=False, by="test")
    assert PHONE in fdb.rows and LID not in fdb.rows
    assert not cp.ingest_allowed(PHONE) and not cp.ingest_allowed(LID)


def test_cache_60s_and_invalidation(fdb, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(cp.time, "monotonic", lambda: t[0])
    assert cp.ingest_allowed(PHONE)
    cp.ingest_allowed(PHONE)
    assert fdb.gets == 1
    t[0] += 61
    cp.ingest_allowed(PHONE)
    assert fdb.gets == 2
    cp.set_policy(PHONE, ingest=False, by="t")  # invalidates
    assert not cp.ingest_allowed(PHONE)


def test_control_chat_never_restricted(fdb, monkeypatch):
    ctrl = "5511888880000@s.whatsapp.net"
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", ctrl)
    fdb.rows[ctrl] = {"jid": ctrl, "kind": "direct", "ingest": False, "send": False}
    assert cp.ingest_allowed(ctrl) and cp.send_allowed(ctrl)


def test_db_failure_never_seen_fails_closed(fdb):
    fdb.fail = True
    for j in (PHONE, GROUP, LID):
        assert not cp.ingest_allowed(j) and not cp.send_allowed(j)


def test_db_failure_uses_last_known_row_after_expiry(fdb, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(cp.time, "monotonic", lambda: t[0])
    fdb.rows[PHONE] = {"jid": PHONE, "kind": "direct", "ingest": False, "send": True}
    fdb.rows["5511666660000@s.whatsapp.net"] = {"jid": "5511666660000@s.whatsapp.net", "kind": "direct", "ingest": True, "send": True}
    assert not cp.ingest_allowed(PHONE)
    assert cp.ingest_allowed("5511666660000@s.whatsapp.net")
    t[0] += 500
    fdb.fail = True
    assert not cp.ingest_allowed(PHONE)  # restrictive row survives
    assert cp.ingest_allowed("5511666660000@s.whatsapp.net")  # permissive known row too


def test_canonical_jid_failing_returns_raw(fdb, monkeypatch):
    # canonical_jid swallows its own errors and returns the raw jid
    monkeypatch.setattr("services.contact_identity.canonical_jid", lambda j: j)
    fdb.rows[LID] = {"jid": LID, "kind": "direct", "ingest": False, "send": True}
    assert not cp.ingest_allowed(LID)


def test_orphan_lid_row_still_blocks_after_alias_learned(fdb, monkeypatch):
    fdb.rows[LID] = {"jid": LID, "kind": "direct", "ingest": False, "send": False}
    assert not cp.ingest_allowed(LID) and not cp.send_allowed(LID)
    monkeypatch.setattr("services.contact_identity.canonical_jid", lambda j: {LID: PHONE}.get(j, j))
    cp.reset_cache()
    assert not cp.ingest_allowed(LID) and not cp.send_allowed(LID)


def test_row_beats_skip_groups_false(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "false")
    fdb.rows[GROUP] = {"jid": GROUP, "kind": "group", "ingest": False, "send": False}
    assert not cp.ingest_allowed(GROUP)


def test_set_policy_uses_effective_default(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "false")
    r = cp.set_policy(GROUP2, send=False, by="t")
    assert r["ingest"] is True and cp.ingest_allowed(GROUP2)


def test_race_read_started_before_set_policy_does_not_overwrite(fdb):
    orig = fdb.get_contact_policy

    fired = []

    def slow_get(jid):
        row = orig(jid)  # stale (None)
        if jid == PHONE and not fired:
            fired.append(1)
            cp.set_policy(PHONE, ingest=False, by="t")  # lands during the read
        return row

    fdb.get_contact_policy = slow_get
    cp.ingest_allowed(PHONE)
    fdb.get_contact_policy = orig
    assert not cp.ingest_allowed(PHONE)


def test_seed_runs_once_and_failure_does_not_break_lookup(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_GROUP_WHITELIST", GROUP)
    calls = []
    real = cp.seed_from_env

    def seed():
        calls.append(1)
        return real()

    monkeypatch.setattr(cp, "seed_from_env", seed)
    cp.ingest_allowed(PHONE)
    cp.ingest_allowed(GROUP)
    cp.list_restricted()
    assert len(calls) == 1


def test_seed_failure_is_soft_and_retried_after_60s(fdb, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(cp.time, "monotonic", lambda: t[0])
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("seed down")

    monkeypatch.setattr(cp, "seed_from_env", boom)
    assert cp.ingest_allowed(PHONE)
    cp.ingest_allowed("5511555550000@s.whatsapp.net")
    assert len(calls) == 1
    t[0] += 61
    cp.ingest_allowed("5511444440000@s.whatsapp.net")
    assert len(calls) == 2


def test_set_policy_first_on_whitelisted_group_keeps_ingest(fdb, monkeypatch):
    monkeypatch.setenv("EVI_WHATSAPP_GROUP_WHITELIST", GROUP)
    r = cp.set_policy(GROUP, label="Fam", by="t")
    assert r["ingest"] is True and r["send"] is False


def test_cache_bounded(fdb, monkeypatch):
    monkeypatch.setattr(cp, "_MAX_CACHE", 5)
    t = [1000.0]
    monkeypatch.setattr(cp.time, "monotonic", lambda: t[0])
    for i in range(5):
        cp.ingest_allowed(f"55110000000{i}@s.whatsapp.net")
    t[0] += 100
    cp.ingest_allowed("559@s.whatsapp.net")
    assert len(cp._cache) == 1


def test_db_failure_control_still_allowed(fdb, monkeypatch):
    ctrl = "5511888880000@s.whatsapp.net"
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", ctrl)
    fdb.fail = True
    assert cp.ingest_allowed(ctrl) and cp.send_allowed(ctrl)


def test_list_restricted(fdb):
    cp.set_policy(PHONE, ingest=False, by="t")
    cp.set_policy("5511777770000@s.whatsapp.net", by="t")  # all default: not restricted
    cp.set_policy(GROUP, ingest=True, by="t")
    cp.set_policy(GROUP2, by="t")  # group default blocked: not listed
    assert {r["jid"] for r in cp.list_restricted()} == {PHONE, GROUP}
