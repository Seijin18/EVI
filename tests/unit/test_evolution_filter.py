import json
import os
from datetime import datetime, timezone
from unittest.mock import patch

from services.evolution_filter import filter_for_processing
from services.message_sources import IncomingMessage

GROUP_JID = "120363012345678901@g.us"
OTHER_GROUP = "120363099999999999@g.us"


def _recent_ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def _group_msg(jid: str = GROUP_JID, msg_id: str = "g1") -> IncomingMessage:
    return IncomingMessage(
        id=msg_id,
        sender=jid,
        text="Reunião amanhã às 10h",
        ts=_recent_ts(),
        is_group=True,
    )


def _policy(allowed: set[str]):
    """Mock the policy: only the given JIDs may be ingested (SCN-WA-06/07)."""
    return patch(
        "services.contact_policy.ingest_allowed", side_effect=lambda jid: jid in allowed
    )


def _env(**overrides: str):
    base = {
        "EVI_WHATSAPP_SKIP_GROUPS": "true",
        "EVI_WHATSAPP_DEDUPE_IDS": "false",
    }
    base.update(overrides)
    return patch.dict(os.environ, base, clear=False)


def test_skips_groups_by_default(tmp_path):
    """SCN-WA-07: a group with no policy row is dropped as a group."""
    env = {"EVI_WHATSAPP_SKIP_GROUPS": "true", "EVI_WHATSAPP_DEDUPE_IDS": "false"}
    with patch.dict(os.environ, env, clear=True), _policy(set()):
        kept, stats, dropped = filter_for_processing([_group_msg()], log_dir=tmp_path)

    assert kept == []
    assert stats["skipped_group"] == 1
    assert dropped[0]["reason"] == "group"
    assert dropped[0]["message_ts"]


def test_whitelisted_group_passes(tmp_path):
    """SCN-WA-06: a group the policy lets in is retained."""
    with _env(), _policy({GROUP_JID}):
        kept, stats, dropped = filter_for_processing([_group_msg()], log_dir=tmp_path)

    assert len(kept) == 1
    assert dropped == []
    assert kept[0].sender == GROUP_JID
    assert stats["skipped_group"] == 0


def test_non_whitelisted_group_still_skipped(tmp_path):
    with _env(), _policy({GROUP_JID}):
        kept, stats, dropped = filter_for_processing([_group_msg(jid=OTHER_GROUP)], log_dir=tmp_path)

    assert kept == []
    assert stats["skipped_group"] == 1
    assert dropped[0]["reason"] == "group"


def test_group_decision_ignores_env_whitelist(tmp_path):
    """The env whitelist alone no longer decides; the policy does."""
    with _env(EVI_WHATSAPP_GROUP_WHITELIST=GROUP_JID), _policy(set()):
        kept, stats, dropped = filter_for_processing([_group_msg()], log_dir=tmp_path)
    assert kept == [] and dropped[0]["reason"] == "group"


def test_skips_missing_timestamp(tmp_path):
    msg = IncomingMessage(
        id="no-ts-1",
        sender="5511999999999@s.whatsapp.net",
        text="Reunião amanhã às 10h",
        ts="",
        is_group=False,
    )
    with patch.dict(
        os.environ,
        {"EVI_WHATSAPP_REQUIRE_TS": "true", "EVI_WHATSAPP_DEDUPE_IDS": "false"},
        clear=True,
    ):
        kept, stats, dropped = filter_for_processing([msg], log_dir=tmp_path)
    assert kept == []
    assert stats["skipped_no_ts"] == 1
    assert dropped[0]["reason"] == "no_ts"


if __name__ == "__main__":
    from pathlib import Path

    td = Path("/tmp/evi-test-evolution-filter")
    td.mkdir(parents=True, exist_ok=True)
    test_skips_groups_by_default(td)
    test_whitelisted_group_passes(td)
    test_non_whitelisted_group_still_skipped(td)
    print("All evolution_filter unit tests passed")


def test_seen_ids_evicts_oldest_not_arbitrary(tmp_path, monkeypatch):
    """SCN-WA-17 — trimming an unordered set could drop a just-seen id."""
    from services import evolution_filter as ef

    monkeypatch.setattr(ef, "_MAX_SEEN_IDS", 5)
    path = tmp_path / "seen.json"

    seen = ef.SeenIds()
    for i in range(5):
        seen.add(f"old-{i}")
    seen.add("newest")
    ef._save_seen_ids(path, seen)

    stored = json.loads(path.read_text())
    assert len(stored) == 5
    assert "newest" in stored, "the most recent id must survive a trim"
    assert "old-0" not in stored, "the oldest id is the one to drop"
    assert stored == ["old-1", "old-2", "old-3", "old-4", "newest"]


def test_seen_ids_round_trips_existing_json(tmp_path):
    """On-disk format is unchanged, so existing files keep loading."""
    from services import evolution_filter as ef

    path = tmp_path / "seen.json"
    path.write_text(json.dumps(["a", "b", "c"]), encoding="utf-8")
    seen = ef._load_seen_ids(path)
    assert "b" in seen and len(seen) == 3
    assert seen.newest(2) == ["b", "c"]


def test_readding_an_id_refreshes_its_position(tmp_path):
    from services import evolution_filter as ef

    seen = ef.SeenIds(["a", "b", "c"])
    seen.add("a")
    assert seen.newest(3) == ["b", "c", "a"]
    assert len(seen) == 3, "re-adding must not duplicate"


def test_claim_message_id_still_dedupes(tmp_path, monkeypatch):
    from services import evolution_filter as ef

    monkeypatch.setenv("EVI_WHATSAPP_DEDUPE_IDS", "true")
    assert ef.claim_message_id("msg-1", log_dir=tmp_path) is True
    assert ef.claim_message_id("msg-1", log_dir=tmp_path) is False
    assert ef.claim_message_id("msg-2", log_dir=tmp_path) is True


def test_discovery_reads_the_policy_not_the_env(monkeypatch):
    """evolution_discovery lists groups from the contact policy (SCN-WA-06)."""
    from services import evolution_discovery as ed

    monkeypatch.setenv("EVI_WHATSAPP_GROUP_WHITELIST", OTHER_GROUP)
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "true")
    rows = [
        {"jid": GROUP_JID, "kind": "group", "ingest": True, "send": False},
        {"jid": "5511@s.whatsapp.net", "kind": "direct", "ingest": False, "send": True},
    ]
    with patch("services.contact_policy.list_restricted", return_value=rows):
        assert ed._group_whitelist() == {GROUP_JID}
        assert ed.groups_enabled() is True
    with patch("services.contact_policy.list_restricted", return_value=[]):
        assert ed._group_whitelist() == set()
        assert ed.groups_enabled() is False
    with patch("services.contact_policy.list_restricted", side_effect=RuntimeError("db")):
        assert ed._group_whitelist() == set()


def test_skip_groups_false_frees_groups_for_filter_and_discovery(tmp_path, monkeypatch, real_policy):
    """EVI_WHATSAPP_SKIP_GROUPS=false = all groups liberated (real policy, DB stubbed)."""
    import sys

    from services import contact_policy as cp
    from services import evolution_discovery as ed

    class NoRows:
        def init_db(self):
            pass

        def get_contact_policy(self, jid):
            return None

        def upsert_contact_policy(self, *a, **k):
            return False

        def list_contact_policies(self):
            return []

    monkeypatch.setitem(sys.modules, "db", NoRows())
    for k in ("EVI_WHATSAPP_GROUP_WHITELIST", "EVI_WHATSAPP_CONTROL_JIDS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EVI_WHATSAPP_DEDUPE_IDS", "false")
    cp.reset_cache()
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "true")
    assert ed.groups_enabled() is False
    assert filter_for_processing([_group_msg()], log_dir=tmp_path)[0] == []
    cp.reset_cache()
    monkeypatch.setenv("EVI_WHATSAPP_SKIP_GROUPS", "false")
    assert ed.groups_enabled() is True
    assert len(filter_for_processing([_group_msg()], log_dir=tmp_path)[0]) == 1
    cp.reset_cache()


# --- late deliveries: never seen + younger than N days (SCN-WA-LATE-01) -------


def _direct(msg_id: str, hours_ago: float) -> IncomingMessage:
    from datetime import timedelta

    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    return IncomingMessage(
        id=msg_id, sender="5511999999999@s.whatsapp.net", text="x", ts=ts, is_group=False
    )


def _late_env(**extra: str):
    base = {"EVI_WHATSAPP_DEDUPE_IDS": "true", "EVI_WHATSAPP_REQUIRE_TS": "true"}
    base.update(extra)
    return patch.dict(os.environ, base, clear=True)


def test_late_delivery_is_kept_once(tmp_path):
    """SCN-WA-LATE-01: 20 h late is not "old"; the same id again is "seen"."""
    with _late_env():
        kept, stats, _ = filter_for_processing([_direct("late-1", 20)], log_dir=tmp_path)
        assert [m.id for m in kept] == ["late-1"]
        assert stats["skipped_old"] == 0
        assert stats["kept_late"] == 1, "past the reply window: state only, no answer"

        kept2, stats2, dropped2 = filter_for_processing([_direct("late-1", 20)], log_dir=tmp_path)
    assert kept2 == []
    assert stats2["skipped_seen"] == 1 and dropped2[0]["reason"] == "seen"


def test_old_hours_variable_no_longer_cuts(tmp_path):
    """The legacy 2 h cutoff in .env must not drop late messages any more."""
    with _late_env(EVI_WHATSAPP_MAX_AGE_HOURS="2"):
        kept, _, _ = filter_for_processing([_direct("late-2", 30)], log_dir=tmp_path)
    assert len(kept) == 1


def test_older_than_window_is_dropped(tmp_path):
    with _late_env():
        kept, stats, dropped = filter_for_processing([_direct("ancient", 8 * 24)], log_dir=tmp_path)
    assert kept == [] and stats["skipped_old"] == 1 and dropped[0]["reason"] == "old"


def test_window_is_configurable_and_invalid_falls_back(tmp_path):
    from services import evolution_filter as ef

    with _late_env(EVI_WHATSAPP_MAX_AGE_DAYS="1"):
        kept, stats, _ = filter_for_processing([_direct("d2", 30)], log_dir=tmp_path)
        assert kept == [] and stats["skipped_old"] == 1
    for bad in ("0", "-3", "abc", ""):
        with patch.dict(os.environ, {"EVI_WHATSAPP_MAX_AGE_DAYS": bad}, clear=True):
            assert ef.max_age_days() == 7.0


def test_fresh_message_is_not_late(tmp_path):
    with _late_env():
        _, stats, _ = filter_for_processing([_direct("fresh", 0.1)], log_dir=tmp_path)
    assert stats["kept"] == 1 and stats["kept_late"] == 0


def test_is_too_late_to_reply(monkeypatch):
    from datetime import timedelta

    from services import evolution_filter as ef

    now = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
    monkeypatch.delenv("EVI_WHATSAPP_REPLY_MAX_AGE_HOURS", raising=False)
    assert ef.is_too_late_to_reply((now - timedelta(hours=4)).isoformat(), now=now)
    assert not ef.is_too_late_to_reply((now - timedelta(hours=2)).isoformat(), now=now)
    assert not ef.is_too_late_to_reply("", now=now), "unknown age keeps answering"
    epoch = str(int((now - timedelta(hours=20)).timestamp()))
    assert ef.is_too_late_to_reply(epoch, now=now), "epoch seconds are parsed too"
    monkeypatch.setenv("EVI_WHATSAPP_REPLY_MAX_AGE_HOURS", "24")
    assert not ef.is_too_late_to_reply(epoch, now=now)


def test_concurrent_deliveries_keep_an_id_once(tmp_path):
    """Two threads with the same id: exactly one keeps it (idempotency)."""
    import threading

    results: list[int] = []
    with _late_env():
        def run():
            kept, _, _ = filter_for_processing([_direct("race-1", 1)], log_dir=tmp_path)
            results.append(len(kept))

        threads = [threading.Thread(target=run) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert sorted(results) == [0] * 7 + [1]
