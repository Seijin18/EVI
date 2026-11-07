"""SCN-CID-04: contact identity migration (plan is pure; apply is one transaction)."""

from datetime import datetime, timedelta, timezone

import pytest

import db

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
P_A = "5511987654321@s.whatsapp.net"  # with the ninth digit
P_B = "551187654321@s.whatsapp.net"  # same person, old 8-digit variant
GROUP = "120363000000000001@g.us"
LID = "99887766@lid"
NEWS = "120363111@newsletter"


def row(jid, **kw):
    base = {
        "jid": jid, "whatsapp_label": None, "display_name": None, "aliases": [], "phone": None,
        "notes": None, "name_source": None, "created_at": T0, "kind": None, "phone_e164": None,
        "name_norm": None, "dup_of": None,
    }
    base.update(kw)
    return base


def settle(rows, targets):
    """Apply a plan to in-memory rows (what a second run would read)."""
    out = []
    for r in rows:
        r = dict(r)
        r.update(targets.get(r["jid"], {}))
        out.append(r)
    return out


def test_classifies_kinds_and_phone_only_for_person():
    rows = [row(P_A), row(GROUP), row(LID), row(NEWS)]
    targets, rep = db.plan_contact_identity(rows)
    assert targets[P_A]["kind"] == "person" and targets[P_A]["phone_e164"]
    assert targets[GROUP]["kind"] == "group" and targets[GROUP]["phone_e164"] is None
    assert targets[LID]["kind"] == "lid" and targets[LID]["phone_e164"] is None
    assert targets[NEWS]["kind"] == "other" and targets[NEWS]["phone_e164"] is None
    assert rep["kinds"] == {"person": 1, "group": 1, "lid": 1, "other": 1}


def test_user_named_row_is_canonical_for_a_shared_number():
    rows = [
        row(P_A, display_name="Auto", name_source="agenda", created_at=T0),
        row(P_B, display_name="Maria", name_source="user", created_at=T0 + timedelta(days=5)),
    ]
    targets, rep = db.plan_contact_identity(rows)
    assert targets[P_B]["phone_e164"] and targets[P_B]["dup_of"] is None
    assert targets[P_A]["phone_e164"] is None and targets[P_A]["dup_of"] == P_B
    assert len(rep["dup_pairs"]) == 1
    flat = repr(rep)
    assert "Maria" not in flat and "Auto" not in flat and "4321" in flat


def test_oldest_wins_when_nobody_has_a_name():
    rows = [row(P_A, created_at=T0 + timedelta(days=1)), row(P_B, created_at=T0)]
    targets, _ = db.plan_contact_identity(rows)
    assert targets[P_B]["dup_of"] is None and targets[P_A]["dup_of"] == P_B


def test_group_is_cleaned_keeping_label_and_name_in_notes():
    g = row(GROUP, phone="5511999990000", display_name="Ligia", name_source="user",
            whatsapp_label="Familia", notes="obs")
    targets, rep = db.plan_contact_identity([g])
    t = targets[GROUP]
    assert t["phone"] is None and t["display_name"] is None and t["name_source"] is None
    assert "Ligia" in t["notes"] and t["notes"].startswith("obs")
    assert "whatsapp_label" not in t  # label untouched
    assert rep["groups_phone_cleared"] == 1 and rep["groups_name_cleared"] == 1


def test_second_run_changes_nothing():
    rows = [
        row(GROUP, phone="1", display_name="Ligia", name_source="user", whatsapp_label="Fam"),
        row(P_A, display_name="Auto", name_source="agenda"),
        row(P_B, display_name="Maria", name_source="user", created_at=T0 + timedelta(days=1)),
        row(LID), row(NEWS),
    ]
    targets, rep = db.plan_contact_identity(rows)
    assert rep["changed"] > 0
    again, rep2 = db.plan_contact_identity(settle(rows, targets))
    assert again == {} and rep2["changed"] == 0


def test_person_user_name_is_untouched():
    r = row(P_A, display_name="Maria", name_source="user", whatsapp_label="x")
    targets, _ = db.plan_contact_identity([r])
    t = targets[P_A]
    assert t["display_name"] == "Maria" and t["name_source"] == "user"


# --- db access mocked ---------------------------------------------------------


class FakeCur:
    def __init__(self, conn):
        self.c = conn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.c.log.append(sql)
        if sql.lstrip().upper().startswith("UPDATE WHATSAPP_CONTACTS SET KIND"):
            self.c.updates += 1
            if self.c.fail_at and self.c.updates == self.c.fail_at:
                raise RuntimeError("boom")

    def fetchall(self):
        return self.c.rows


class FakeConn:
    def __init__(self, rows, fail_at=0):
        self.rows, self.fail_at, self.updates = rows, fail_at, 0
        self.log, self.commits, self.rollbacks = [], 0, 0

    def cursor(self, **kw):
        return FakeCur(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


def patch_conn(monkeypatch, conn):
    from contextlib import contextmanager

    @contextmanager
    def _c():
        yield conn

    monkeypatch.setattr(db, "_conn", _c)


def sample_rows():
    return [row(GROUP, phone="1", display_name="Ligia", name_source="user"), row(P_A), row(LID)]


def test_dry_run_writes_nothing(monkeypatch):
    conn = FakeConn(sample_rows())
    patch_conn(monkeypatch, conn)
    rep = db.migrate_contact_identity()
    assert rep["changed"] == 3 and rep["applied"] is False
    assert conn.commits == 0 and conn.updates == 0
    assert not any("CREATE TABLE" in s for s in conn.log)


def test_apply_creates_safety_table_and_commits_once(monkeypatch):
    conn = FakeConn(sample_rows())
    patch_conn(monkeypatch, conn)
    rep = db.migrate_contact_identity(apply=True)
    assert rep["applied"] is True and conn.commits == 1 and conn.updates == 3
    creates = [s for s in conn.log if "whatsapp_contacts_pre_identity_" in s]
    assert len(creates) == 1 and "IF NOT EXISTS" not in creates[0]
    assert rep["backup_table"].startswith("whatsapp_contacts_pre_identity_")
    txt = db.format_contact_identity_report(rep)
    assert f"DROP TABLE {rep['backup_table']}" in txt


def test_apply_locks_table_before_reading_and_dry_run_does_not(monkeypatch):
    conn = FakeConn(sample_rows())
    patch_conn(monkeypatch, conn)
    db.migrate_contact_identity(apply=True)
    lock = next(i for i, s in enumerate(conn.log) if s.startswith("LOCK TABLE whatsapp_contacts"))
    sel = next(i for i, s in enumerate(conn.log) if s.startswith("SELECT"))
    assert "SHARE ROW EXCLUSIVE" in conn.log[lock] and lock < sel
    conn2 = FakeConn(sample_rows())
    patch_conn(monkeypatch, conn2)
    db.migrate_contact_identity()
    assert not any("LOCK TABLE" in s for s in conn2.log)


def test_group_name_norm_only_from_label_and_orphan_name_source_cleared():
    g = row(GROUP, whatsapp_label="Familia", aliases=["Fulano"], name_source="user")
    t = db.plan_contact_identity([g])[0][GROUP]
    assert t["name_norm"] == "familia" and t["name_source"] is None


def test_blank_display_name_does_not_win_canonical():
    rows = [row(P_A, display_name="   ", created_at=T0),
            row(P_B, display_name="Zé", created_at=T0 + timedelta(days=1))]
    t, _ = db.plan_contact_identity(rows)
    assert t[P_B]["dup_of"] is None and t[P_A]["dup_of"] == P_B


def test_failure_midway_rolls_back_without_commit(monkeypatch):
    conn = FakeConn(sample_rows(), fail_at=2)
    patch_conn(monkeypatch, conn)
    with pytest.raises(RuntimeError):
        db.migrate_contact_identity(apply=True)
    assert conn.commits == 0 and conn.rollbacks >= 1


def test_report_text_has_no_names():
    rows = [row(P_A, display_name="Segredo", name_source="agenda"),
            row(P_B, display_name="Maria", name_source="user", created_at=T0 + timedelta(days=1))]
    _, rep = db.plan_contact_identity(rows)
    txt = db.format_contact_identity_report(rep)
    assert "Segredo" not in txt and "Maria" not in txt and "4321" in txt


# --- real (ephemeral) Postgres ------------------------------------------------


@pytest.fixture
def pg():
    db.reset_db_init_for_tests()
    db.init_db()


def _seed(cur, jid, **kw):
    cols = {"jid": jid, **kw}
    cur.execute(
        f"INSERT INTO whatsapp_contacts ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(cols.values()),
    )


def _get(jid):
    with db._conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT kind, phone_e164, dup_of, phone, display_name, name_source, whatsapp_label, notes "
            "FROM whatsapp_contacts WHERE jid = %s", (jid,))
        return cur.fetchone()


@pytest.mark.ephemeral_db
def test_pg_scn_cid_04_group_cleaned_twice_and_duplicates_resolved(pg):
    with db._conn() as conn:
        with conn.cursor() as cur:
            _seed(cur, GROUP, phone="5511999990000", display_name="Ligia", name_source="user",
                  whatsapp_label="Familia")
            _seed(cur, P_A, display_name="Auto", name_source="agenda")
            _seed(cur, P_B, display_name="Maria", name_source="user")
            _seed(cur, LID)
            _seed(cur, NEWS)
        conn.commit()
    try:
        db.migrate_contact_identity(apply=True)
        kind, e164, dup, phone, dn, ns, label, notes = _get(GROUP)
        assert (kind, e164, phone, dn, ns, label) == ("group", None, None, None, None, "Familia")
        assert "Ligia" in notes
        assert _get(P_B)[1] and _get(P_B)[2] is None
        assert _get(P_A)[1] is None and _get(P_A)[2] == P_B
        assert _get(LID)[0] == "lid" and _get(LID)[1] is None
        assert _get(NEWS)[0] == "other" and _get(NEWS)[1] is None
        second = db.migrate_contact_identity(apply=True)
        assert second["changed"] == 0
    finally:
        _drop_backups()


def _drop_backups():
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE tablename LIKE 'whatsapp_contacts_pre_identity_%'")
            for (t,) in cur.fetchall():
                cur.execute(f"DROP TABLE {t}")
        conn.commit()


@pytest.mark.ephemeral_db
def test_pg_ownership_swap_and_second_run_is_clean(pg):
    with db._conn() as conn:
        with conn.cursor() as cur:
            _seed(cur, P_A, display_name="Auto", name_source="agenda", kind="person",
                  phone_e164="5511987654321", aliases='["apelidoA"]', notes="nota A")
            _seed(cur, P_B, display_name="Maria", name_source="user", kind="person", dup_of=P_A)
        conn.commit()
    try:
        rep = db.migrate_contact_identity(apply=True)
        assert rep["applied"] and rep["backup_table"]
        assert _get(P_B)[1] == "5511987654321" and _get(P_B)[2] is None
        a = _get(P_A)
        assert a[1] is None and a[2] == P_B and a[4] == "Auto" and a[7] == "nota A"
        with db._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT aliases FROM whatsapp_contacts WHERE jid = %s", (P_A,))
            assert cur.fetchone()[0] == ["apelidoA"]
        assert db.migrate_contact_identity(apply=True)["changed"] == 0
    finally:
        _drop_backups()
