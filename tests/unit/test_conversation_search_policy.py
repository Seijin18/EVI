"""SCN-CSR-08: a contact whose reading is off gets an explanation, no quote, no file open."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import contact_filesystem as cf  # noqa: E402
from services import contact_policy  # noqa: E402

LIGIA = "5511982677623@s.whatsapp.net"


LID = "99887766@lid"


def _rows(monkeypatch, rows):
    """Policy rows by JID; a value of ``"down"`` makes the lookup fail (DB unavailable)."""
    def _row(jid):
        v = rows.get(jid)
        if v == "down":
            raise RuntimeError("db down")
        return v

    monkeypatch.setattr(contact_policy, "_row", _row)
    monkeypatch.setattr(contact_policy, "_canon", lambda j: j)


def _off():
    return {"ingest": False, "send": False}


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path))
    d = tmp_path / "contacts" / LIGIA
    d.mkdir(parents=True)
    ts = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    (d / "timeline.jsonl").write_text(
        json.dumps({"ts": ts, "source_id": "s1", "text_preview": "[Ligia Matsuda] o Marcelo chegou"}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("services.contact_identity.canonical_jid", lambda j: j)
    monkeypatch.setattr("services.contact_registry.search_db_contacts", lambda *a, **k: [])
    monkeypatch.setattr(cf, "collect_known_contacts", lambda **k: [{"jid": LIGIA, "label": "Ligia Matsuda"}])
    reads: list = []
    real_raw = cf.read_timeline_since_raw
    monkeypatch.setattr(cf, "read_timeline_since_raw", lambda *a, **k: reads.append(a) or real_raw(*a, **k))
    opened: list = []
    real_read_text = Path.read_text
    monkeypatch.setattr(
        Path, "read_text",
        lambda self, *a, **k: (opened.append(str(self)) if "timeline" in str(self) else None)
        or real_read_text(self, *a, **k),
    )
    outcomes: list = []
    monkeypatch.setattr(
        "services.turn_log.record_tool_outcome", lambda t, ok, reason="": outcomes.append((ok, reason))
    )
    return type("W", (), {"reads": reads, "opened": opened, "outcomes": outcomes})


def _search():
    from tools.contact_tool import search_whatsapp_conversation

    return search_whatsapp_conversation.invoke({"contact": "Lígia", "term": "marcelo"})


def test_reading_off_explains_and_quotes_nothing(world, monkeypatch):
    _rows(monkeypatch, {LIGIA: _off()})
    out = _search()
    assert "volta a ler" in out and "parar de ler" in out
    assert "Marcelo chegou" not in out
    assert world.reads == [] and world.opened == []
    assert world.outcomes == [(True, "policy_blocked")]


def test_policy_unavailable_refuses_without_claiming_the_user_blocked(world, monkeypatch):
    _rows(monkeypatch, {LIGIA: "down"})
    out = _search()
    assert "Não consegui verificar" in out
    assert "parar de ler" not in out and "Marcelo chegou" not in out
    assert world.reads == [] and world.opened == []
    assert world.outcomes == [(True, "policy_blocked")]


def test_read_state_distinguishes_blocked_from_unavailable(monkeypatch):
    _rows(monkeypatch, {LIGIA: _off(), "5511900000009@s.whatsapp.net": "down"})
    assert contact_policy.read_state(LIGIA) == "blocked"
    assert contact_policy.read_state("5511900000009@s.whatsapp.net") == "unavailable"
    _rows(monkeypatch, {LIGIA: {"ingest": True, "send": True}})
    assert contact_policy.read_state(LIGIA) == "allowed"


def test_policy_saved_under_lid_still_blocks_after_canonical_mapping(world, monkeypatch):
    # contact resolves to the @lid; its alias maps to the phone JID where the timeline lives
    _rows(monkeypatch, {LID: _off()})
    monkeypatch.setattr(cf, "collect_known_contacts", lambda **k: [{"jid": LID, "label": "Ligia Matsuda"}])
    monkeypatch.setattr("services.contact_identity.canonical_jid", lambda j: LIGIA if j == LID else j)
    out = _search()
    assert "parar de ler" in out and "Marcelo chegou" not in out
    assert world.reads == [] and world.opened == []


def test_reading_on_still_searches(world, monkeypatch):
    _rows(monkeypatch, {LIGIA: {"ingest": True, "send": True}})
    out = _search()
    assert "Marcelo chegou" in out
    assert len(world.reads) == 1
    assert world.outcomes == [(True, "hit")]


def test_local_only_scan_opens_no_timeline_before_policy(monkeypatch, tmp_path):
    """Real (unmocked) contact scan with a temp memory dir: no timeline.jsonl is read."""
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path))
    d = tmp_path / "contacts" / LIGIA
    d.mkdir(parents=True)
    (d / "profile.md").write_text("- **jid**: %s\n- **label**: Ligia Matsuda\n" % LIGIA, encoding="utf-8")
    (d / "timeline.jsonl").write_text('{"ts":"x","text_preview":"segredo"}\n', encoding="utf-8")
    monkeypatch.setattr("services.contact_registry.search_db_contacts", lambda *a, **k: [])
    monkeypatch.setattr("services.contact_registry.db_contacts_map", lambda: {})
    monkeypatch.setattr("db.init_db", lambda *a, **k: None)
    monkeypatch.setattr("db.list_whatsapp_contact_sources", lambda **k: [])
    opened: list = []
    real_read_text, real_open = Path.read_text, Path.open
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (opened.append(str(self)), real_read_text(self, *a, **k))[1])
    monkeypatch.setattr(Path, "open", lambda self, *a, **k: (opened.append(str(self)), real_open(self, *a, **k))[1])
    found, err = cf.resolve_contact_for_query("Lígia", local_only=True)
    assert err == "" and found[0] == LIGIA
    assert not [o for o in opened if "timeline" in o]
