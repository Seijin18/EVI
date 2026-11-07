"""SCN-POL-02 — a blocked contact stops being READ (stored history, replay, learn)."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import contact_policy as cp  # noqa: E402
from services import contact_filesystem as cf  # noqa: E402

PHONE = "5511999990000@s.whatsapp.net"
LID = "123456@lid"


class FakeDB:
    def __init__(self):
        self.rows = {}

    def init_db(self):
        pass

    def get_contact_policy(self, jid):
        return self.rows.get(jid)

    def upsert_contact_policy(self, jid, kind, ingest, send, *, label=None, updated_by=None, only_if_missing=False):
        self.rows[jid] = {"jid": jid, "kind": kind, "ingest": ingest, "send": send, "label": label}
        return True

    def delete_contact_policy(self, jid):
        return self.rows.pop(jid, None) is not None

    def list_contact_policies(self):
        return list(self.rows.values())


@pytest.fixture
def pol(monkeypatch, tmp_path, real_policy):
    f = FakeDB()
    monkeypatch.setitem(sys.modules, "db", f)
    for k in ("EVI_WHATSAPP_GROUP_WHITELIST", "EVI_WHATSAPP_SKIP_GROUPS", "EVI_WHATSAPP_CONTROL_JIDS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path))
    monkeypatch.setattr("services.contact_identity.canonical_jid", lambda j: {LID: PHONE}.get(j, j))
    cp.reset_cache()
    yield f
    cp.reset_cache()


def _seed(jid=PHONE, text="[Ana] oi segredo"):
    cf.ensure_contact(jid, label="Ana")
    cf.append_timeline(jid, source_id="m1", text_preview=text, label="Ana",
                       ts=datetime.now(timezone.utc).isoformat())


def _block(f, jid=PHONE):
    f.rows[jid] = {"jid": jid, "kind": "direct", "ingest": False, "send": True, "label": None}


def test_blocked_contact_timeline_reads_are_empty_and_unblock_restores(pol):
    _seed()
    assert cf.read_timeline_tail(PHONE) and cf.read_timeline_since(PHONE, days=1)
    _block(pol)
    cp.reset_cache()
    assert cf.read_timeline_tail(PHONE) == [] and cf.read_timeline_since(PHONE, days=1) == []
    assert cf.read_timeline_tail_raw(PHONE), "raw variant (merge/purge) still sees it"
    assert cf.read_timeline_since_raw(PHONE, days=1)
    pol.rows.clear()
    cp.reset_cache()
    assert cf.read_timeline_tail(PHONE)


def test_blocked_contact_info_and_learn_send_no_history_to_llm(pol):
    from services import contact_knowledge as ck
    from services.message_timeline import recent_rows

    _seed()
    _block(pol)
    cp.reset_cache()
    assert ck.read_contact_knowledge(PHONE) == ""
    assert recent_rows(1, 10) == []
    with patch("services.llm_structured.run_structured") as llm:
        assert ck.update_contact_knowledge(PHONE)["status"] in ("no-messages", "disabled")
    llm.assert_not_called()


def test_replay_of_blocked_contact_reads_nothing_and_never_calls_llm(pol, tmp_path):
    from services.commitment_replay import replay_commitments_from_evolution_log

    log = tmp_path / "evolution_webhook.jsonl"
    log.write_text(
        json.dumps({"step": "ingest", "sender": PHONE, "source_id": "x1",
                    "raw_preview": "te mando o relatório amanhã cedo",
                    "message_ts": datetime.now(timezone.utc).isoformat()}) + "\n",
        encoding="utf-8",
    )
    _block(pol)
    cp.reset_cache()
    with patch("services.whatsapp_llm_extract.extract_commitment_with_fallback") as ext, patch(
        "services.commitment_replay._queue_commitment"
    ) as q:
        r = replay_commitments_from_evolution_log(jid=PHONE, log_path=log)
        r_all = replay_commitments_from_evolution_log(log_path=log)  # no jid: per-row check
    ext.assert_not_called()
    q.assert_not_called()
    assert r.blocked and r.scanned == 0 and r_all.scanned == 0


def test_learn_tool_skips_replay_when_backfill_blocked(pol):
    from services import contact_learning as cl
    from services.whatsapp_backfill import BackfillResult

    assert BackfillResult(blocked=True).blocked
    with patch.object(cl, "backfill_contact_full", return_value=BackfillResult(blocked=True)), patch(
        "services.commitment_replay.replay_commitments_from_evolution_log"
    ) as rep, patch.object(cl, "update_contact_knowledge", return_value={"status": "no-messages"}), patch.object(
        cl, "resolve_contact_for_query", return_value=((PHONE, "Ana"), "")
    ):
        out = cl.learn_contact(PHONE, fetch_messages=True)
    rep.assert_not_called()
    assert "Leitura bloqueada" in out


def test_policy_saved_under_lid_keeps_blocking_after_alias_learned(pol):
    from services.message_timeline import recent_rows

    _seed()
    _block(pol, LID)  # saved before the alias was known
    cp.reset_cache()
    cp.merge_alias(LID, PHONE)  # what record_alias does once the pair is learned
    assert LID not in pol.rows and pol.rows[PHONE]["ingest"] is False
    assert not cp.ingest_allowed(PHONE)
    assert cf.read_timeline_tail(PHONE) == [] and recent_rows(1, 10) == []


def test_record_alias_triggers_merge(monkeypatch):
    from services import contact_identity as ci

    fake = MagicMock()
    monkeypatch.setitem(sys.modules, "db", fake)
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    ci.reset_cache_for_tests()
    with patch("services.contact_policy.merge_alias") as m:
        assert ci.record_alias(LID, PHONE) is True
    m.assert_called_once_with(LID, PHONE)
    ci.reset_cache_for_tests()
