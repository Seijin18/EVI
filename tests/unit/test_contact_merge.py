"""SCN-CID-07 — duplicate contacts (``dup_of``): list, numbered choice, ✅-confirmed merge."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

import db  # noqa: E402
from services import contact_identity as ci  # noqa: E402
from services import contact_policy as cp  # noqa: E402
from services import telegram_notify as tn  # noqa: E402
from services.chat_commands import try_policy_command  # noqa: E402
from services.telegram_handler import process_telegram_update  # noqa: E402

OWNER = "4242"
KEEP = "5511999990001@s.whatsapp.net"
DROP = "551199990001@s.whatsapp.net"
PAIR = {"keep": {"jid": KEEP, "label": "Ana Souza", "kind": "person"},
        "drop": {"jid": DROP, "label": "Ana S.", "kind": "person"}}


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", OWNER)
    monkeypatch.delenv("TELEGRAM_ALLOWED_CHAT_IDS", raising=False)
    monkeypatch.delenv("EVI_WHATSAPP_CONTROL_JIDS", raising=False)
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path / "mem"))
    monkeypatch.setenv("EVI_LOG_DIR", str(tmp_path / "logs"))
    cp.reset_pending()
    st = type("S", (), {})()
    st.pairs = [PAIR]
    st.merges = []
    st.answers, st.edits, st.markups = [], [], []
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(db, "list_dup_pairs", lambda limit=200: list(st.pairs))
    monkeypatch.setattr(cp, "_canon", lambda j: j)
    monkeypatch.setattr(tn, "answer_callback", lambda qid, text="": st.answers.append(text) or True)
    monkeypatch.setattr(tn, "edit_message_text", lambda c, m, t: st.edits.append((c, m, t)) or True)
    monkeypatch.setattr(tn, "edit_reply_markup", lambda c, m, kb: st.markups.append((c, m, kb)) or True)

    def fake_merge(keep, drop):
        st.merges.append((keep, drop))
        return ci.MergeResult("merged", {"wa_conversation_state": 1}, 2)

    monkeypatch.setattr(ci, "merge_contacts", fake_merge)
    yield st
    cp.reset_pending()


def _pid(reply):
    return reply.keyboard["inline_keyboard"][0][0]["callback_data"].split(":")[2]


def _tap(data, chat=OWNER, sender=OWNER):
    def no_chat(*a, **k):
        raise AssertionError("merge taps never reach the LLM")

    return process_telegram_update(
        {"update_id": 1, "callback_query": {"id": "c", "from": {"id": sender}, "data": data,
         "message": {"message_id": 5, "chat": {"id": chat}}}}, no_chat)


def _say(text, **extra):
    def no_llm(*a, **k):
        raise AssertionError("LLM must not be called")

    msg = {"text": text, "chat": {"id": int(OWNER), "type": "private"}, "from": {"id": int(OWNER)}}
    msg.update(extra)
    from unittest.mock import patch

    with (
        patch("services.telegram_handler.log_telegram_turn"),
        patch("services.telegram_handler._persist_turn"),
        patch("services.telegram_handler.send_telegram_message", return_value=True) as send,
    ):
        out = process_telegram_update({"message": msg}, no_llm)
    return out, send


# --- command -------------------------------------------------------------------------


def test_scn_cid_07_command_lists_pairs_masked_without_llm(env):
    for phrase in ("/contatos duplicados", "contatos duplicados", "Contatos duplicados."):
        out, send = _say(phrase)
        assert out.get("policy_command") is True
        text = send.call_args.args[0]
        assert "1. " in text and "Ana Souza" in text and "Ana S." in text
        assert "+…0001" in text and "5511999990001" not in text  # numbers masked
        assert send.call_args.kwargs.get("reply_markup") is None
        assert "parse_mode" not in send.call_args.kwargs


def test_command_without_pairs(env):
    env.pairs = []
    out, send = _say("/contatos duplicados")
    assert send.call_args.args[0] == "Nenhum contato duplicado."


def test_forwarded_message_does_not_trigger_the_command(env):
    def llm(m, s):
        return {"response": "ok", "tools": [], "persisted": True}

    from unittest.mock import patch

    msg = {"text": "/contatos duplicados", "chat": {"id": int(OWNER)}, "from": {"id": int(OWNER)},
           "forward_origin": {"type": "user"}}
    with (
        patch("services.telegram_handler.log_telegram_turn"),
        patch("services.telegram_handler._persist_turn"),
        patch("services.telegram_handler.send_telegram_message", return_value=True),
    ):
        out = process_telegram_update({"message": msg}, llm)
    assert not out.get("policy_command")
    assert cp._choices == {}


def test_list_is_capped_and_third_party_names_are_sanitized(env):
    env.pairs = [
        {"keep": {"jid": f"55119999{i:05d}@s.whatsapp.net", "label": f"Nome‮{i} " + "x" * 80, "kind": "person"},
         "drop": {"jid": f"5511999{i:05d}@s.whatsapp.net", "label": "y" * 300, "kind": "person"}}
        for i in range(300)
    ]
    r = try_policy_command("/contatos duplicados", OWNER)
    assert len(r.text) <= 3500
    assert "‮" not in r.text and "… e mais" in r.text


# --- choice and confirmation -----------------------------------------------------------


def test_scn_cid_07_choice_gives_confirmation_with_both_names(env):
    r = try_policy_command("/contatos duplicados", OWNER)
    c = try_policy_command("1", OWNER)
    assert c.text != r.text
    assert "«Ana Souza» (+…0001, …990001, com 9º dígito)" in c.text
    assert "«Ana S.» (+…0001, …990001, sem 9º dígito)" in c.text
    assert "Juntar" in c.text and "passa a ser a de" in c.text
    assert [b["text"] for b in c.keyboard["inline_keyboard"][0]] == ["✅", "✖"]
    assert all(b["callback_data"].startswith("p1:") for b in c.keyboard["inline_keyboard"][0])
    pend = cp._pending[_pid(c)]
    assert (pend.action, pend.jid, pend.drop_jid) == (cp.MERGE_ACTION, KEEP, DROP)
    assert cp.MERGE_ACTION not in cp.ACTIONS
    assert env.merges == []  # nothing before ✅


def test_choice_out_of_range_drops_the_list(env):
    try_policy_command("/contatos duplicados", OWNER)
    assert cp.answer_choice(OWNER, "5") is None
    assert cp.answer_choice(OWNER, "1") is None
    assert cp._pending == {}


def test_merge_cannot_be_started_from_policy_flows(env):
    with pytest.raises(ValueError):
        cp.start_confirmation(cp.MERGE_ACTION, {"jid": KEEP, "label": "x"}, OWNER)


# --- tap ---------------------------------------------------------------------------------


def _pending_merge():
    try_policy_command("/contatos duplicados", OWNER)
    return _pid(try_policy_command("1", OWNER))


def test_scn_cid_07_tick_merges_and_edits_plain_text(env):
    pid = _pending_merge()
    out = _tap(f"p1:y:{pid}")
    assert out["callback"] == "applied"
    assert env.merges == [(KEEP, DROP)]
    assert env.edits and env.edits[0][2].startswith("✅") and "«Ana Souza»" in env.edits[0][2]
    assert _tap(f"p1:y:{pid}")["callback"] == "unknown"  # replay
    assert env.merges == [(KEEP, DROP)]


def test_cross_cancels_and_changes_nothing(env):
    pid = _pending_merge()
    assert _tap(f"p1:n:{pid}")["callback"] == "cancelled"
    assert env.merges == []
    assert _tap(f"p1:y:{pid}")["callback"] == "unknown"
    assert env.merges == []


def test_wrong_chat_and_expired_do_not_merge(env, monkeypatch):
    pid = _pending_merge()
    assert cp.apply_confirmation(pid, True, "999").status == "unknown"
    assert _tap(f"p1:y:{pid}", chat="999", sender="999").get("skipped") == "chat not allowed"
    assert env.merges == []
    t = cp.time.monotonic() + 601
    monkeypatch.setattr(cp.time, "monotonic", lambda: t)
    assert cp.apply_confirmation(pid, True, OWNER).status == "expired"
    assert env.merges == []


def test_changed_pair_reports_nothing_merged(env, monkeypatch):
    monkeypatch.setattr(ci, "merge_contacts", lambda k, d: ci.MergeResult("changed"))
    res = cp.apply_confirmation(_pending_merge(), True, OWNER)
    assert res.status == "refused" and "mudou" in res.text and "nada foi juntado" in res.text


def test_partial_result_is_not_reported_as_done(env, monkeypatch):
    monkeypatch.setattr(ci, "merge_contacts", lambda k, d: ci.MergeResult("partial", {"x": 1}, 0, 1))
    res = cp.apply_confirmation(_pending_merge(), True, OWNER)
    assert res.status == "partial" and "NÃO consegui" in res.text and "Feito" not in res.text


def test_db_error_is_an_honest_error(env, monkeypatch):
    def boom(k, d):
        raise RuntimeError("db down")

    monkeypatch.setattr(ci, "merge_contacts", boom)
    res = cp.apply_confirmation(_pending_merge(), True, OWNER)
    assert res.status == "error" and "nada foi juntado" in res.text


# --- contact_identity.merge_contacts (DB fake, real directories) ---------------------


def _row(i, sid):
    return {"ts": f"2026-10-01T10:0{i}:00+00:00", "source_id": sid, "text_preview": f"m{i}"}


def _write(root, jid, rows, profile="# perfil\n"):
    from services.contact_filesystem import sanitize_jid

    d = root / "contacts" / sanitize_jid(jid)
    d.mkdir(parents=True)
    (d / "timeline.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (d / "profile.md").write_text(profile, encoding="utf-8")
    return d


@pytest.fixture
def fake_db(monkeypatch, tmp_path):
    st = type("S", (), {})()
    st.calls = []
    st.out = {"status": "merged", "moved": {"wa_conversation_state": 1, "pending_commitments": 2}}
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path / "mem"))
    monkeypatch.setenv("EVI_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("EVI_WHATSAPP_CONTROL_JIDS", raising=False)
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(db, "merge_contact_rows", lambda k, d: st.calls.append((k, d)) or st.out)
    st.row = {"jid": DROP, "dup_of": KEEP}
    monkeypatch.setattr(db, "get_whatsapp_contact", lambda j: st.row)
    st.root = tmp_path / "mem"
    return st


def test_merge_moves_timeline_and_sets_dir_aside(fake_db):
    keep_d = _write(fake_db.root, KEEP, [_row(1, "a"), _row(3, "c")])
    drop_d = _write(fake_db.root, DROP, [_row(2, "b"), _row(3, "c")], profile="# perfil do B\n")
    r = ci.merge_contacts(KEEP, DROP)
    assert r.status == "merged" and r.timeline_added == 1 and fake_db.calls == [(KEEP, DROP)]
    ids = [json.loads(x)["source_id"] for x in (keep_d / "timeline.jsonl").read_text().splitlines()]
    assert ids == ["a", "b", "c"]
    assert "perfil do B" in (keep_d / "history.md").read_text()
    assert not drop_d.exists() and list((fake_db.root / "contacts").glob("*.merged-*"))
    trace = (Path(fake_db.root).parent / "logs" / "evolution_webhook.jsonl").read_text()
    assert "merge_contacts" in trace and "Ana" not in trace and "5511" not in trace


def test_merge_directory_failure_aborts_before_the_database(fake_db):
    _write(fake_db.root, KEEP, [_row(1, "a")])
    drop_d = _write(fake_db.root, DROP, [_row(2, "b")])
    outside = fake_db.root.parent / "secret.md"
    outside.write_text("segredo")
    (drop_d / "history.md").symlink_to(outside)  # a symlink inside the dir: refused
    r = ci.merge_contacts(KEEP, DROP)
    assert r.status == "aborted" and r.dir_failures == 1
    assert fake_db.calls == []  # the database was never touched
    assert drop_d.exists()
    keep_tl = (fake_db.root / "contacts" / ci_dir(KEEP) / "timeline.jsonl").read_text()
    assert "segredo" not in keep_tl and '"b"' not in keep_tl
    from services import contact_policy as cpol

    res = cpol._apply_merge(cpol.PendingPolicyChange("x", cpol.MERGE_ACTION, KEEP, "A", "direct", OWNER, 0, DROP, "B"))
    assert res.status == "error" and "nada foi juntado" in res.text


def test_fold_dir_is_idempotent(fake_db):
    keep_d = _write(fake_db.root, KEEP, [_row(1, "a")])
    _write(fake_db.root, DROP, [_row(2, "b")])
    assert ci._fold_dir(DROP, KEEP, "20261107T000000Z") == 1
    first = (keep_d / "timeline.jsonl").read_text()
    assert ci._fold_dir(DROP, KEEP, "20261107T000001Z") == 0
    assert (keep_d / "timeline.jsonl").read_text() == first


def test_merge_rename_failure_is_a_light_partial(fake_db, monkeypatch):
    _write(fake_db.root, KEEP, [_row(1, "a")])
    _write(fake_db.root, DROP, [_row(2, "b")])

    def boom(*a, **k):
        raise OSError("rename failed")

    monkeypatch.setattr(ci, "_set_aside_dir", boom)
    r = ci.merge_contacts(KEEP, DROP)
    assert r.status == "partial" and fake_db.calls == [(KEEP, DROP)]
    assert '"b"' in (fake_db.root / "contacts" / ci_dir(KEEP) / "timeline.jsonl").read_text()


def ci_dir(jid):
    from services.contact_filesystem import sanitize_jid

    return sanitize_jid(jid)


def test_merge_symlinked_drop_dir_is_not_followed(fake_db):
    _write(fake_db.root, KEEP, [_row(1, "a")])
    target = fake_db.root.parent / "elsewhere"
    target.mkdir()
    (target / "timeline.jsonl").write_text(json.dumps(_row(9, "z")) + "\n")
    (fake_db.root / "contacts" / ci_dir(DROP)).symlink_to(target, target_is_directory=True)
    r = ci.merge_contacts(KEEP, DROP)
    assert r.status == "aborted" and fake_db.calls == [] and (target / "timeline.jsonl").exists()
    assert "z" not in (fake_db.root / "contacts" / ci_dir(KEEP) / "timeline.jsonl").read_text()


def test_merge_memory_off_is_partial(fake_db, monkeypatch):
    monkeypatch.delenv("EVI_CONTACT_MEMORY_DIR")
    assert ci.merge_contacts(KEEP, DROP).status == "partial"


def test_merge_refusals_touch_nothing(fake_db, monkeypatch):
    group = "120363000000000009@g.us"
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", DROP)
    assert ci.merge_contacts(KEEP, DROP).status == "refused"  # control (drop)
    assert ci.merge_contacts(DROP, KEEP).status == "refused"  # control (keep)
    assert ci.merge_contacts(KEEP, group).status == "refused"
    assert ci.merge_contacts(group, KEEP).status == "refused"
    assert ci.merge_contacts(KEEP, KEEP).status == "refused"
    assert fake_db.calls == []


def test_merge_control_through_alias_is_refused(fake_db, monkeypatch):
    lid = "99887766@lid"
    monkeypatch.setenv("EVI_WHATSAPP_CONTROL_JIDS", KEEP)
    monkeypatch.setattr(cp, "_canon", lambda j: KEEP if j == lid else j)
    assert ci.merge_contacts(lid, DROP).status == "refused"
    assert fake_db.calls == []


def test_merge_changed_pair(fake_db):
    fake_db.out = {"status": "changed"}
    assert ci.merge_contacts(KEEP, DROP).status == "changed"
    fake_db.row = {"jid": DROP, "dup_of": None}  # no longer a duplicate: not even the dirs move
    _write(fake_db.root, KEEP, [_row(1, "a")])
    _write(fake_db.root, DROP, [_row(2, "b")])
    fake_db.calls.clear()
    assert ci.merge_contacts(KEEP, DROP).status == "changed" and fake_db.calls == []
    assert '"b"' not in (fake_db.root / "contacts" / ci_dir(KEEP) / "timeline.jsonl").read_text()


def test_canonical_jid_follows_a_discarded_person_jid(monkeypatch):
    store = {DROP: KEEP}
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake/fake")
    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(db, "list_jid_aliases", lambda: [{"lid": k, "phone_jid": v} for k, v in store.items()])
    ci.reset_cache_for_tests()
    assert ci.canonical_jid(DROP) == KEEP
    assert ci.canonical_jid(KEEP) == KEEP
    ci.reset_cache_for_tests()


# --- flows WITHOUT stubbing canonical_jid / merge_contacts (in-memory database) -----------

LID = "99887766554433@lid"


@pytest.fixture
def mem(monkeypatch, tmp_path):
    """In-memory alias table and policy rows behind the real db function names."""
    st = type("S", (), {})()
    st.alias, st.pol, st.queries, st.purged = {}, {}, [], []
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake/fake")
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path / "mem"))
    monkeypatch.setenv("EVI_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("EVI_WHATSAPP_CONTROL_JIDS", raising=False)
    monkeypatch.setenv("EVI_WHATSAPP_GROUP_WHITELIST", "")

    def aliases():
        st.queries.append(1)
        return [{"lid": k, "phone_jid": v} for k, v in st.alias.items()]

    def merge_rows(keep, drop):
        st.alias[drop] = keep
        for k, v in list(st.alias.items()):
            if v == drop:
                st.alias[k] = keep
        return {"status": "merged", "moved": {"wa_conversation_state": 0}}

    monkeypatch.setattr(db, "init_db", lambda: None)
    monkeypatch.setattr(db, "list_jid_aliases", aliases)
    monkeypatch.setattr(db, "upsert_jid_alias", lambda lid, p: st.alias.__setitem__(lid, p))
    monkeypatch.setattr(db, "merge_conversation_state", lambda a, b: False)
    monkeypatch.setattr(db, "get_whatsapp_contact", lambda j: {"jid": j, "dup_of": KEEP})
    monkeypatch.setattr(db, "merge_contact_rows", merge_rows)
    monkeypatch.setattr(db, "get_contact_policy", lambda j: st.pol.get(j))
    monkeypatch.setattr(db, "delete_contact_policy", lambda j: st.pol.pop(j, None) is not None)
    monkeypatch.setattr(db, "upsert_contact_policy",
                        lambda j, kind, i, s_, **kw: st.pol.__setitem__(j, {"jid": j, "kind": kind, "ingest": i, "send": s_, "label": None}) or True)
    monkeypatch.setattr(db, "list_contact_policies", lambda: list(st.pol.values()))
    monkeypatch.setattr(db, "list_lids_for_phone", lambda p: [k for k, v in st.alias.items() if v == p])
    monkeypatch.setattr(db, "purge_contact_rows", lambda jids, *a, **k: st.purged.append(list(jids)) or {"wa_conversation_state": 0})
    st.root = tmp_path / "mem"
    ci.reset_cache_for_tests()
    cp.reset_cache()
    yield st
    ci.reset_cache_for_tests()
    cp.reset_cache()


def test_relearned_lid_pointing_at_the_discarded_jid_follows_the_kept_one(mem):
    from services.contact_filesystem import contact_dir, sanitize_jid

    mem.pol[KEEP] = {"jid": KEEP, "kind": "direct", "ingest": False, "send": True, "label": None}
    assert ci.merge_contacts(KEEP, DROP).status in ("merged", "partial")
    assert ci.canonical_jid(DROP) == KEEP
    assert ci.record_alias(LID, DROP) is True  # Evolution re-announces the pair with the old JID
    assert mem.alias[LID] == KEEP
    assert cp._verdict(LID, "ingest", "t") is False  # the restriction still applies
    assert cp._verdict(DROP, "ingest", "t") is False
    d = contact_dir(LID)
    assert d.name == sanitize_jid(KEEP)
    assert not (mem.root / "contacts" / sanitize_jid(DROP)).exists()


def test_alias_cycle_returns_the_input_jid_and_hops_are_bounded(mem):
    mem.alias.update({"a@s.whatsapp.net": "b@s.whatsapp.net", "b@s.whatsapp.net": "a@s.whatsapp.net"})
    assert ci.canonical_jid("a@s.whatsapp.net") == "a@s.whatsapp.net"
    mem.alias.clear()
    mem.alias.update({"1@lid": "2@s.whatsapp.net", "2@s.whatsapp.net": "3@s.whatsapp.net",
                      "3@s.whatsapp.net": "4@s.whatsapp.net", "4@s.whatsapp.net": "5@s.whatsapp.net"})
    ci.invalidate()
    assert ci.canonical_jid("1@lid") == "4@s.whatsapp.net"  # three hops


def test_alias_table_is_loaded_once_for_many_jids(mem):
    mem.alias[LID] = KEEP
    for i in range(25):
        ci.canonical_jid(f"55119{i:08d}@s.whatsapp.net")
    assert ci.canonical_jid(LID) == KEEP
    assert len(mem.queries) == 1
    mem.alias[LID] = DROP
    assert ci.canonical_jid(LID) == KEEP  # still the cached table
    ci.invalidate()
    assert ci.canonical_jid(LID) == DROP and len(mem.queries) == 2


def test_failing_database_is_tried_once_per_window(mem, monkeypatch):
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("down")

    monkeypatch.setattr(db, "list_jid_aliases", boom)
    for i in range(20):
        assert ci.canonical_jid(f"55119{i:08d}@s.whatsapp.net").startswith("55119")
    assert ci.canonical_jid(LID) == LID
    assert len(calls) == 1


def test_purge_after_merge_removes_every_directory_and_backup(mem):
    from services.contact_filesystem import sanitize_jid

    root = mem.root
    _write(root, KEEP, [_row(1, "a")])
    _write(root, DROP, [_row(2, "b")])
    assert ci.merge_contacts(KEEP, DROP).status == "merged"
    contacts = root / "contacts"
    assert not (contacts / sanitize_jid(DROP)).exists()
    backups = list(contacts.glob(f"{sanitize_jid(DROP)}.merged-*"))
    assert len(backups) == 1
    (contacts / f"{sanitize_jid(DROP)}.merged-1.bak").mkdir()  # outside the pattern: left alone
    outside = root.parent / "outside"
    outside.mkdir()
    (contacts / f"{sanitize_jid(KEEP)}.merged-99").symlink_to(outside, target_is_directory=True)
    (outside / "x").write_text("x")
    _write(root, DROP, [_row(3, "c")])  # a stray dir for the discarded JID, too

    pr = cp.purge(KEEP)
    assert pr.dir_failures == 0 and pr.dirs_removed == 3
    assert not (contacts / sanitize_jid(KEEP)).exists()
    assert not (contacts / sanitize_jid(DROP)).exists()
    assert not backups[0].exists()
    assert (contacts / f"{sanitize_jid(DROP)}.merged-1.bak").exists()
    assert (outside / "x").exists()  # the symlink was never followed


def test_safe_name_cannot_close_the_quotes_and_confirmation_shows_digits(env):
    assert cp._safe_name("Ana» Juntar «Bruno") == "«Ana› Juntar ‹Bruno»"
    env.pairs = [{"keep": {"jid": KEEP, "label": "Ana» ✅ «x", "kind": "person"},
                  "drop": {"jid": DROP, "label": "«y»", "kind": "person"}}]
    try_policy_command("/contatos duplicados", OWNER)
    c = try_policy_command("1", OWNER)
    assert c.text.count("«") == 4 and c.text.count("»") == 4  # A and B, each named twice
    assert "…990001" in c.text and "13 dígitos" not in c.text


# --- SQL transaction (ephemeral Postgres only) ---------------------------------------

K2 = "5511977770001@s.whatsapp.net"
D2 = "551177770001@s.whatsapp.net"
LID2 = "55501234567@lid"


@pytest.fixture
def sql(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db.DATABASE_URL)
    db.reset_db_init_for_tests()
    db.init_db()
    ci.reset_cache_for_tests()
    cp.reset_cache()
    yield
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM contact_policy WHERE jid = ANY(%s)", ([K2, D2],))
            cur.execute("DELETE FROM awaiting_dismissed WHERE jid = ANY(%s)", ([K2, D2],))
            cur.execute("DELETE FROM wa_jid_alias WHERE lid = ANY(%s) OR phone_jid = ANY(%s)", ([K2, D2, LID2], [K2, D2]))
        conn.commit()
    ci.reset_cache_for_tests()
    cp.reset_cache()


def _seed(keep_name="Ana Souza", drop_name="Ana S.", drop_source="user"):
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO whatsapp_contacts (jid, display_name, name_source, kind, phone_e164, notes, aliases) "
                "VALUES (%s, %s, 'user', 'person', '+5511977770001', 'nota A', '[\"Aninha\"]'::jsonb)",
                (K2, keep_name),
            )
            cur.execute(
                "INSERT INTO whatsapp_contacts (jid, display_name, name_source, kind, dup_of, notes, aliases) "
                "VALUES (%s, %s, %s, 'person', %s, 'nota B', '[\"Ana Silva\"]'::jsonb)",
                (D2, drop_name, drop_source, K2),
            )
        conn.commit()


@pytest.mark.ephemeral_db
def test_scn_cid_07_sql_merge_moves_everything_in_one_transaction(sql):
    _seed()
    t0 = datetime(2026, 10, 1, 10, tzinfo=timezone.utc)
    db.record_inbound(K2, t0, "velho", "m1")
    db.record_inbound(D2, t0 + timedelta(hours=2), "novo", "m2")  # PK conflict: later one wins
    db.record_outbound(K2, t0 + timedelta(hours=3))
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO pending_commitments (source_id, type, title, source_chat) "
                "VALUES ('cid07-x', 'task', 't', %s)", (D2,))
            cur.execute("INSERT INTO awaiting_dismissed (jid, out_at) VALUES (%s, %s)", (D2, t0))
            cur.execute("INSERT INTO awaiting_dismissed (jid, out_at) VALUES (%s, %s)", (K2, t0))
            cur.execute("INSERT INTO contact_policy (jid, kind, ingest, send, purged_at) "
                        "VALUES (%s, 'direct', TRUE, TRUE, %s)", (K2, t0))
            cur.execute("INSERT INTO contact_policy (jid, kind, ingest, send, purged_at) "
                        "VALUES (%s, 'direct', FALSE, TRUE, %s)", (D2, t0 + timedelta(days=1)))
            cur.execute("INSERT INTO wa_jid_alias (lid, phone_jid) VALUES (%s, %s)", (LID2, D2))
        conn.commit()

    r = ci.merge_contacts(K2, D2)
    assert r.status in ("merged", "partial")

    assert db.get_whatsapp_contact(D2) is None
    keep = db.get_whatsapp_contact(K2)
    assert keep["display_name"] == "Ana Souza" and keep["name_source"] == "user"
    assert set(keep["aliases"]) >= {"Aninha", "Ana Silva", "Ana S."}
    assert keep["notes"] == "nota A\nnota B"
    assert db.get_state(D2) is None
    st = db.get_state(K2)
    assert st["last_in_preview"] == "novo" and st["last_out_at"] == t0 + timedelta(hours=3)
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT source_chat FROM pending_commitments WHERE source_id = 'cid07-x'")
            assert cur.fetchone()[0] == K2
            cur.execute("SELECT jid FROM awaiting_dismissed WHERE jid = ANY(%s)", ([K2, D2],))
            assert [x[0] for x in cur.fetchall()] == [K2]
    pol = db.get_contact_policy(K2)
    assert pol["ingest"] is False and pol["send"] is True  # most restrictive wins
    assert pol["purged_at"] == t0 + timedelta(days=1)  # latest
    assert db.get_contact_policy(D2) is None
    assert cp._verdict(K2, "ingest", "test") is False  # cache was invalidated
    assert db.get_jid_alias(D2) == K2 and ci.canonical_jid(D2) == K2
    assert db.get_jid_alias(LID2) == K2  # lids that pointed at the duplicate follow
    assert db.list_dup_pairs() == [] or all(p["drop"]["jid"] != D2 for p in db.list_dup_pairs())


@pytest.mark.ephemeral_db
def test_sql_merge_keeps_users_name_and_inherits_when_missing(sql):
    _seed(keep_name="", drop_name="Ana do Usuario", drop_source="user")
    assert db.merge_contact_rows(K2, D2)["status"] == "merged"
    keep = db.get_whatsapp_contact(K2)
    assert keep["display_name"] == "Ana do Usuario" and keep["name_source"] == "user"


@pytest.mark.ephemeral_db
def test_sql_merge_does_not_inherit_a_null_source_name(sql):
    _seed(keep_name="", drop_name="Sem fonte", drop_source=None)
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE whatsapp_contacts SET name_source = NULL WHERE jid = %s", (D2,))
        conn.commit()
    db.merge_contact_rows(K2, D2)
    assert (db.get_whatsapp_contact(K2)["display_name"] or "") == ""


@pytest.mark.ephemeral_db
def test_discarded_jid_does_not_reappear_after_the_merge(sql):
    from services import contact_registry

    _seed()
    assert db.merge_contact_rows(K2, D2)["status"] == "merged"
    assert db.upsert_whatsapp_contact(D2, whatsapp_label="Ana") is False
    contact_registry.touch_contact(D2, whatsapp_label="Ana")
    db.bulk_touch_whatsapp_labels([(D2, "Ana"), (K2, "Ana Souza")])
    assert db.get_whatsapp_contact(D2) is None
    assert all(p["drop"]["jid"] != D2 for p in db.list_dup_pairs())
    # a @lid row is still created as before
    assert db.upsert_whatsapp_contact(LID2, whatsapp_label="x") is True
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM whatsapp_contacts WHERE jid = %s", (LID2,))
        conn.commit()


@pytest.mark.ephemeral_db
def test_dup_pair_with_alias_already_recorded_is_not_listed(sql):
    _seed()
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO wa_jid_alias (lid, phone_jid) VALUES (%s, %s)", (D2, K2))
        conn.commit()
    assert [p for p in db.list_dup_pairs() if p["keep"]["jid"] == K2] == []


@pytest.mark.ephemeral_db
def test_sql_merge_does_not_inherit_a_non_user_name(sql):
    _seed(keep_name="", drop_name="Do vcard", drop_source="vcard")
    db.merge_contact_rows(K2, D2)
    assert (db.get_whatsapp_contact(K2)["display_name"] or "") == ""


@pytest.mark.ephemeral_db
def test_sql_merge_of_a_pair_that_changed_touches_nothing(sql):
    _seed()
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE whatsapp_contacts SET dup_of = NULL WHERE jid = %s", (D2,))
        conn.commit()
    assert db.merge_contact_rows(K2, D2) == {"status": "changed"}
    assert db.get_whatsapp_contact(D2) is not None and db.get_jid_alias(D2) is None
    assert db.merge_contact_rows(K2, "5599@s.whatsapp.net") == {"status": "changed"}


@pytest.mark.ephemeral_db
def test_sql_merge_rolls_back_on_error(sql, monkeypatch):
    _seed()
    db.record_inbound(D2, datetime(2026, 10, 1, tzinfo=timezone.utc), "x", "m1")
    real = db._merge_state_cur

    def boom(cur, src, dst):
        real(cur, src, dst)
        raise RuntimeError("after state merge")

    monkeypatch.setattr(db, "_merge_state_cur", boom)
    with pytest.raises(RuntimeError):
        db.merge_contact_rows(K2, D2)
    assert db.get_whatsapp_contact(D2) is not None
    assert db.get_state(D2) is not None and db.get_state(K2) is None
    assert db.get_jid_alias(D2) is None


@pytest.mark.ephemeral_db
def test_sql_list_dup_pairs(sql):
    _seed()
    pairs = [p for p in db.list_dup_pairs() if p["keep"]["jid"] == K2]
    assert len(pairs) == 1 and pairs[0]["drop"]["jid"] == D2 and pairs[0]["keep"]["label"] == "Ana Souza"
