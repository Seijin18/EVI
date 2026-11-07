"""SCN-POL-06 — purge of a blocked contact's stored data, only after ✅ (DB mocked)."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

from services import contact_policy as cp  # noqa: E402
from services import telegram_notify as tn  # noqa: E402
from services.telegram_handler import process_telegram_update  # noqa: E402

OWNER = "4242"
PHONE = "5511999990001@s.whatsapp.net"
LID = "777@lid"
CTRL = "5511000000000@s.whatsapp.net"
SECRET = "segredo-da-timeline"


class FakeDB:
    def __init__(self):
        self.purged = []
        self.lids = {PHONE: [LID]}
        self.fail = False
        self.policy_rows = {PHONE: {"jid": PHONE, "ingest": False}}

    def init_db(self):
        pass

    def list_lids_for_phone(self, phone):
        return self.lids.get(phone, [])

    def get_contact_policy(self, jid):
        return self.policy_rows.get(jid)

    def purge_contact_rows(self, jids, stamp_jid=None, stamp_kind="direct"):
        if self.fail:
            raise RuntimeError("db down")
        self.purged.append(list(jids))
        if stamp_jid:
            self.policy_rows.setdefault(stamp_jid, {"jid": stamp_jid})["purged_at"] = datetime.now(timezone.utc)
        return {"wa_conversation_state": 2, "pending_commitments": 1, "awaiting_dismissed": 3}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", OWNER)
    monkeypatch.delenv("TELEGRAM_ALLOWED_CHAT_IDS", raising=False)
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path / "mem"))
    monkeypatch.setenv("EVI_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", CTRL)
    monkeypatch.delenv("NEO4J_URI", raising=False)
    cp.reset_pending()
    st = type("S", (), {})()
    st.db = FakeDB()
    st.root = tmp_path / "mem" / "contacts"
    st.sent = []
    st.edits = []
    st.sets = []
    import db

    for name in ("init_db", "list_lids_for_phone", "purge_contact_rows", "get_contact_policy"):
        monkeypatch.setattr(db, name, getattr(st.db, name))
    monkeypatch.setattr(cp, "_canon", lambda j: PHONE if j == LID else j)
    st.ingest = True

    def fake_set(jid, **kw):
        st.sets.append((jid, kw))
        if "ingest" in kw:
            st.ingest = kw["ingest"]
        return {}

    monkeypatch.setattr(cp, "set_policy", fake_set)
    monkeypatch.setattr(cp, "ingest_allowed", lambda j: st.ingest)
    monkeypatch.setattr(tn, "answer_callback", lambda qid, text="": True)
    monkeypatch.setattr(tn, "edit_message_text", lambda c, m, t: st.edits.append(t) or True)
    monkeypatch.setattr(tn, "edit_reply_markup", lambda c, m, kb: True)
    monkeypatch.setattr(
        tn, "send_telegram_message",
        lambda text, chat_id=None, **k: st.sent.append((text, k.get("reply_markup"), k.get("parse_mode"))) or True,
    )
    for j in (PHONE, LID):
        d = st.root / j
        d.mkdir(parents=True)
        (d / "timeline.jsonl").write_text(json.dumps({"text": SECRET}) + "\n")
        (d / "profile.md").write_text("perfil " + SECRET)
    return st


def _pid(kb):
    return kb["inline_keyboard"][0][0]["callback_data"].split(":")[2]


def _tap(data, chat=OWNER, sender=OWNER):
    def no_chat(*a, **k):
        raise AssertionError("never the LLM")

    return process_telegram_update(
        {"update_id": 1, "callback_query": {"id": "c", "from": {"id": sender}, "data": data,
                                            "message": {"message_id": 9, "chat": {"id": chat}}}},
        no_chat,
    )


def _confirm_ingest_off(chat=OWNER, label="Ana Souza"):
    reply = cp.start_confirmation("ingest_off", {"jid": PHONE, "label": label}, chat)
    return _tap(f"p1:y:{_pid(reply.keyboard)}", chat=chat)


def _purge_pid(env):
    assert env.sent, "purge confirmation not sent"
    return _pid(env.sent[-1][1])


def test_ok_purges_everything_including_aliases_and_trace_has_no_content(env):
    _confirm_ingest_off()
    text, kb, mode = env.sent[-1]
    assert "Apagar o que já guardei" in text and "«Ana Souza»" in text and mode is None
    assert env.db.purged == [], "nothing deleted before the second ✅"
    out = _tap(f"p1:y:{_pid(kb)}")
    assert out["callback"] == "applied"
    assert set(env.db.purged[0]) == {PHONE, LID}
    assert not (env.root / PHONE).exists() and not (env.root / LID).exists()
    assert "Apaguei 8 itens" in env.edits[-1]
    log = (Path(env.root.parent.parent) / "logs" / "evolution_webhook.jsonl").read_text()
    ev = json.loads(log.strip().splitlines()[-1])
    assert ev["step"] == "purge" and ev["dirs_removed"] == 2
    assert ev["counts"] == {"wa_conversation_state": 2, "pending_commitments": 1, "awaiting_dismissed": 3}
    assert SECRET not in log and "Ana" not in log and PHONE not in log


def test_cancel_keeps_everything(env):
    _confirm_ingest_off()
    out = _tap(f"p1:n:{_purge_pid(env)}")
    assert out["callback"] == "cancelled"
    assert env.db.purged == [] and (env.root / PHONE / "timeline.jsonl").exists()
    assert env.sets and env.sets[0][1]["ingest"] is False  # only stopped ingesting


def test_purge_confirmation_only_after_ingest_off_applied(env):
    reply = cp.start_confirmation("ingest_off", {"jid": PHONE, "label": "Ana"}, OWNER)
    assert env.sent == []
    _tap(f"p1:n:{_pid(reply.keyboard)}")  # cancelled
    assert env.sent == []
    other = cp.start_confirmation("send_off", {"jid": PHONE, "label": "Ana"}, OWNER)
    _tap(f"p1:y:{_pid(other.keyboard)}")
    assert env.sent == []
    with pytest.raises(ValueError):
        cp.begin_policy_change("purge", "Ana", OWNER)
    assert cp.purge_confirmation(cp.PendingPolicyChange("x", "send_off", PHONE, "A", "direct", OWNER, 1e18)) is None


def test_single_use_expired_and_wrong_chat(env):
    _confirm_ingest_off()
    pid = _purge_pid(env)
    assert cp.apply_confirmation(pid, True, "999").status == "unknown"
    assert env.db.purged == []
    assert cp.apply_confirmation(pid, True, OWNER).status == "applied"
    assert cp.apply_confirmation(pid, True, OWNER).status == "unknown"
    assert len(env.db.purged) == 1
    _confirm_ingest_off()
    pid2 = _purge_pid(env)
    cp._pending[pid2].expires = 0.0
    assert cp.apply_confirmation(pid2, True, OWNER).status == "expired"
    assert len(env.db.purged) == 1


def test_path_traversal_jid_never_escapes_root(env, tmp_path):
    victim = tmp_path / "mem" / "victim"
    victim.mkdir()
    (victim / "keep").write_text("x")
    for j in ("../victim", "..", "../../mem/victim", "/", ""):
        cp.purge(j or "x")
    assert (victim / "keep").exists() and env.root.exists()
    (env.root.parent / "escape").mkdir()
    (env.root / "link@s.whatsapp.net").symlink_to(env.root.parent / "escape")
    cp.purge("link@s.whatsapp.net")
    assert (env.root.parent / "escape").exists()


def test_control_chat_refused(env):
    (env.root / CTRL).mkdir()
    with pytest.raises(ValueError):
        cp.purge(CTRL)
    assert (env.root / CTRL).exists() and env.db.purged == []
    assert cp.purge_confirmation(cp.PendingPolicyChange("x", "ingest_off", CTRL, "C", "direct", OWNER, 1e18)) is None


def test_group_purge_only_its_own_jid(env):
    g = "120363000000000001@g.us"
    (env.root / g).mkdir()
    cp.purge(g)
    assert env.db.purged == [[g]] and not (env.root / g).exists()
    assert (env.root / PHONE).exists()


def test_db_failure_deletes_nothing(env):
    env.db.fail = True
    _confirm_ingest_off()
    out = _tap(f"p1:y:{_purge_pid(env)}")
    assert out["callback"] == "error"
    assert (env.root / PHONE / "timeline.jsonl").exists()


def test_policy_row_stays_and_graph_note(env, monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "bolt://x")
    res = cp.purge(PHONE)
    assert res.graph_note is True and res.dirs_removed == 2
    assert PHONE in env.db.policy_rows  # purge never touches contact_policy


def test_partial_failure_is_reported_honestly_and_other_dirs_still_tried(env, monkeypatch):
    import shutil

    real = shutil.rmtree

    def flaky(path, *a, **k):
        if str(path).endswith(PHONE):
            raise OSError("busy")
        return real(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", flaky)
    _confirm_ingest_off()
    out = _tap(f"p1:y:{_purge_pid(env)}")
    assert out["callback"] == "partial"
    assert (env.root / PHONE).exists() and not (env.root / LID).exists()
    msg = env.edits[-1]
    assert "NÃO consegui apagar a timeline/perfil" in msg and "Apaguei 8 itens" not in msg
    log = (env.root.parent.parent / "logs" / "evolution_webhook.jsonl").read_text()
    ev = json.loads(log.strip().splitlines()[-1])
    assert ev["dirs_removed"] == 1 and ev["dir_failures"] == 1


def test_memory_disabled_never_claims_timeline_deleted(env, monkeypatch):
    _confirm_ingest_off()
    pid = _purge_pid(env)
    monkeypatch.delenv("EVI_CONTACT_MEMORY_DIR")
    res = cp.apply_confirmation(pid, True, OWNER)
    assert res.status == "partial" and "desligada" in res.text and "Apaguei 8" not in res.text
    assert res.purge.memory_off and env.db.purged  # DB rows were still removed


def test_purge_refused_when_reading_was_re_enabled(env):
    _confirm_ingest_off()
    pid = _purge_pid(env)
    on = cp.start_confirmation("ingest_on", {"jid": PHONE, "label": "Ana Souza"}, OWNER)
    _tap(f"p1:y:{_pid(on.keyboard)}")  # "volta a ler"
    res = cp.apply_confirmation(pid, True, OWNER)
    assert res.status == "refused" and "voltou a ser lido" in res.text
    assert env.db.purged == [] and (env.root / PHONE / "timeline.jsonl").exists()


def test_control_through_alias_refused(env, monkeypatch):
    ctrl_lid = "888@lid"
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", ctrl_lid)
    env.db.lids[PHONE] = [LID, ctrl_lid]
    with pytest.raises(ValueError):
        cp.purge(PHONE)
    assert env.db.purged == [] and (env.root / PHONE).exists()


def test_empty_jid_refused(env):
    with pytest.raises(ValueError):
        cp.purge("")


def test_resolve_parent_guard_blocks_escaping_directory(env, monkeypatch, tmp_path):
    from services import contact_filesystem as cf

    victim = tmp_path / "mem" / "victim"
    victim.mkdir()
    (victim / "keep").write_text("x")
    monkeypatch.setattr(cf, "sanitize_jid", lambda j: "../victim")  # not a symlink, resolves outside
    res = cp.purge(PHONE)
    assert (victim / "keep").exists() and res.dirs_removed == 0


def test_hash_jid_keyed_and_stable(env, monkeypatch):
    monkeypatch.setenv("EVI_API_KEY", "k1")
    a = cp.hash_jid(PHONE)
    assert a == cp.hash_jid(PHONE) and PHONE not in a
    monkeypatch.setenv("EVI_API_KEY", "k2")
    assert cp.hash_jid(PHONE) != a


def test_purge_stamps_policy_and_log_replays_do_not_undo_it(env, monkeypatch, tmp_path):
    from services import commitment_replay as cr
    from services import whatsapp_backfill as bf

    cp.purge(PHONE)
    stamp = env.db.policy_rows[PHONE]["purged_at"]
    assert cp.purged_at(PHONE) == stamp and cp.purged_at(LID) == stamp  # alias shares the stamp
    env.ingest = True  # "volta a ler"
    old = (stamp - timedelta(hours=1)).isoformat()
    new = (stamp + timedelta(hours=1)).isoformat()
    lines = [
        {"step": "ingest", "sender": PHONE, "source_id": "old1", "raw_preview": "mensagem antiga do contato", "ts": old,
         "message_ts": old},
        {"step": "ingest", "sender": PHONE, "source_id": "new1", "raw_preview": "mensagem nova do contato", "ts": new,
         "message_ts": new},
    ]
    log = tmp_path / "evolution_webhook.jsonl"
    log.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    # replay: only the post-purge entry is extracted
    seen = []
    monkeypatch.setattr(
        "services.whatsapp_llm_extract.extract_commitment_with_fallback",
        lambda msg: seen.append(msg.id) or (None, "x"),
    )
    cr.replay_commitments_from_evolution_log(jid=PHONE, days=90, log_path=log)
    assert seen == ["new1"]
    # backfill: only the post-purge entry reaches the timeline
    monkeypatch.setattr(bf, "memory_enabled", lambda: True)
    got = []
    monkeypatch.setattr(bf, "append_timeline", lambda jid, **kw: got.append(kw["source_id"]) or True)
    monkeypatch.setattr(bf, "ensure_contact", lambda *a, **k: None)
    monkeypatch.setattr(bf, "timeline_source_ids", lambda jid: set())
    monkeypatch.setattr(bf, "is_direct_jid", lambda jid: True)
    monkeypatch.setattr(bf, "_blocked_result", lambda jid: None)
    bf.backfill_from_evolution_log(PHONE, days=30, log_path=log)
    assert got == ["new1"]
