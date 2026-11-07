import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from services.evolution_parser import parse_evolution_message_list  # noqa: E402
from services.whatsapp_backfill import backfill_contact_messages  # noqa: E402

FIX = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "evolution"



@pytest.fixture(autouse=True)
def _policy_allows_directs(monkeypatch):
    """No policy DB in unit tests: direct contacts in, groups out."""
    monkeypatch.setattr(
        "services.contact_policy.ingest_allowed", lambda jid: not jid.endswith("@g.us")
    )
    monkeypatch.setattr("services.contact_policy.prefetch", lambda: None)

def test_parse_find_messages_fixture():
    raw = json.loads((FIX / "find_messages.json").read_text(encoding="utf-8"))
    msgs = parse_evolution_message_list(raw, remote_jid="5516992657231@s.whatsapp.net")
    assert len(msgs) == 2
    assert msgs[0].id == "hist001"
    assert "reunião" in msgs[0].text.lower()
    assert msgs[1].from_me is True


def test_parse_find_messages_dedupes_stored_twice():
    raw = json.loads((FIX / "find_messages.json").read_text(encoding="utf-8"))
    records = raw["messages"]["records"]
    doubled = [*records, *(dict(r, id=f"dup-{i}") for i, r in enumerate(records))]
    msgs = parse_evolution_message_list(doubled, remote_jid="5516992657231@s.whatsapp.net")
    assert [m.id for m in msgs] == [r["key"]["id"] for r in records]


def test_backfill_appends_timeline():
    raw = json.loads((FIX / "find_messages.json").read_text(encoding="utf-8"))
    recent_ts = int(datetime.now(timezone.utc).timestamp()) - 3600

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["EVI_CONTACT_MEMORY_DIR"] = tmp
        os.environ["EVI_BACKFILL_INCLUDE_FROM_ME"] = "true"
        jid = "5516992657231@s.whatsapp.net"

        records = raw["messages"]["records"]
        records[0]["messageTimestamp"] = recent_ts
        records[1]["messageTimestamp"] = recent_ts + 60

        class FakeClient:
            def find_messages(self, _jid, *, limit=None):
                return raw

        with patch("services.whatsapp_backfill.EvolutionClient", FakeClient):
            result = backfill_contact_messages(jid, label="Leozao", days=30)

        assert result.fetched == 2
        assert result.appended == 2
        timeline = (
            Path(tmp) / "contacts" / jid / "timeline.jsonl"
        ).read_text(encoding="utf-8")
        assert "hist001" in timeline
        assert "[Leozao]" in timeline
        assert "[eu]" in timeline


def test_backfill_dedupes():
    raw = json.loads((FIX / "find_messages.json").read_text(encoding="utf-8"))
    recent_ts = int(datetime.now(timezone.utc).timestamp()) - 3600

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["EVI_CONTACT_MEMORY_DIR"] = tmp
        jid = "5516992657231@s.whatsapp.net"
        records = raw["messages"]["records"]
        records[0]["messageTimestamp"] = recent_ts
        records[1]["messageTimestamp"] = recent_ts + 60

        class FakeClient:
            def find_messages(self, _jid, *, limit=None):
                return raw

        with patch("services.whatsapp_backfill.EvolutionClient", FakeClient):
            first = backfill_contact_messages(jid, label="Leozao", days=30)
            second = backfill_contact_messages(jid, label="Leozao", days=30)

        assert first.appended == 2
        assert second.appended == 0
        assert second.skipped_dup == 2


def test_backfill_from_evolution_log():
    import os
    import json
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["EVI_CONTACT_MEMORY_DIR"] = tmp
        log = Path(tmp) / "evolution_webhook.jsonl"
        jid = "5511959875299@s.whatsapp.net"
        log.write_text(
            json.dumps(
                {
                    "step": "ingest",
                    "source_id": "3A25B1377B627E15985C",
                    "sender": jid,
                    "from_me": False,
                    "raw_preview": "Vamos marcar um vôlei para segunda feira",
                    "message_ts": (
                        datetime.now(timezone.utc) - timedelta(days=1)
                    ).isoformat(),
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        from services.whatsapp_backfill import backfill_from_evolution_log

        result = backfill_from_evolution_log(
            jid, label="PNFagundes", days=7, log_path=log
        )
        assert result.appended == 1
        timeline = (
            Path(tmp) / "contacts" / jid / "timeline.jsonl"
        ).read_text(encoding="utf-8")
        assert "vôlei" in timeline


if __name__ == "__main__":
    test_parse_find_messages_fixture()
    test_backfill_appends_timeline()
    test_backfill_dedupes()
    print("ok")


def test_backfill_blocked_contact_writes_nothing_and_explains(monkeypatch, tmp_path):
    """SCN-POL-02: reading stopped for this contact; no error, no timeline."""
    from services.whatsapp_backfill import backfill_contact_full

    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path))
    jid = "5516992657231@s.whatsapp.net"
    monkeypatch.setattr("services.contact_policy.ingest_allowed", lambda j: False)

    class Boom:
        def find_messages(self, *a, **k):
            raise AssertionError("Evolution must not be queried for a blocked contact")

    with patch("services.whatsapp_backfill.EvolutionClient", Boom):
        for fn in (backfill_contact_messages, backfill_contact_full):
            r = fn(jid, label="Leo", days=7)
            assert r.appended == 0 and r.fetched == 0 and not r.error
            assert "Leitura bloqueada para este contato" in r.summary("Leo", 7)
    assert not (tmp_path / "contacts" / jid).exists()
