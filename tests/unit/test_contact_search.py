"""SCN-CID-05/06: the single contact search (SQL, person before group) and its callers."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

import db
from services import contact_filesystem as cf
from services import contact_policy as cp
from services import contact_registry as reg
from services.evolution_discovery import fold

LIGIA = "5511982677623@s.whatsapp.net"
LIGIA_GROUPS = ["120363405716875572@g.us", "5511982677623-1596329027@g.us", "120363000000000009@g.us"]


def _put(jid, label=None, display=None, aliases=None, dup_of=None):
    db.upsert_whatsapp_contact(
        jid, whatsapp_label=label, display_name=display, aliases=aliases or None, name_source="user" if display else None
    )
    if dup_of:
        with db._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE whatsapp_contacts SET dup_of = %s WHERE jid = %s", (dup_of, jid))
            conn.commit()


@pytest.fixture
def ligia_rows():
    db.init_db()
    _put(LIGIA, label="Ligia Matsuda")
    for g in LIGIA_GROUPS:
        _put(g, label="Ligia Matsuda")


@pytest.mark.ephemeral_db
@pytest.mark.parametrize("typed", ["Lígia", "ligia", "LÍGIA"])
def test_scn_cid_05_person_wins_over_three_groups_sql(ligia_rows, typed):
    hits = cf.search_contacts(typed, limit=10)
    assert hits[0]["jid"] == LIGIA
    assert {h["jid"] for h in hits} >= {LIGIA, *LIGIA_GROUPS}
    found, err = cf.resolve_contact_for_query(typed)
    assert err == "" and found[0] == LIGIA


@pytest.mark.ephemeral_db
def test_policy_resolves_the_person_without_asking(ligia_rows):
    res = cp.resolve_target("Lígia")
    assert res.status == "one" and res.candidates[0]["jid"] == LIGIA
    grp = cp.resolve_target("Lígia", "group")
    assert grp.status == "many" and {c["jid"] for c in grp.candidates} == set(LIGIA_GROUPS)


@pytest.mark.ephemeral_db
def test_scn_cid_06_two_felipes_are_both_listed():
    db.init_db()
    _put("5511900000001@s.whatsapp.net", label="Felipe")
    _put("5511900000003@s.whatsapp.net", label="Felipe")
    found, err = cf.resolve_contact_for_query("Felipe")
    assert found is None and "Vários contatos" in err
    assert len(cf.search_contacts("Felipe", limit=5)) == 2


@pytest.mark.ephemeral_db
def test_phone_with_and_without_ninth_digit_finds_the_same_person():
    db.init_db()
    _put("5511987654321@s.whatsapp.net", label="Zeca")
    for typed in ("11 98765-4321", "+55 11 8765-4321", "5511987654321", "4321"):
        hits = reg.search_db_contacts(typed)
        assert [h["jid"] for h in hits] == ["5511987654321@s.whatsapp.net"], typed


@pytest.mark.ephemeral_db
def test_dup_row_hidden_while_canonical_exists_but_found_by_exact_phone():
    db.init_db()
    canon, dup = "5511987654321@s.whatsapp.net", "551187654321@s.whatsapp.net"
    _put(canon, label="Zeca Dup")
    _put(dup, label="Zeca Dup", dup_of=canon)
    assert [h["jid"] for h in reg.search_db_contacts("Zeca Dup")] == [canon]
    with db._conn() as conn:
        with conn.cursor() as cur:  # the exact-number path still reaches the dup row
            cur.execute("UPDATE whatsapp_contacts SET phone_e164 = NULL WHERE jid = %s", (dup,))
        conn.commit()
    rows = db.search_whatsapp_contacts([], ["551187654321@s.whatsapp.net"], None, 10)
    assert dup in {r["jid"] for r in rows}


@pytest.mark.ephemeral_db
def test_groups_only_with_group_hint_or_when_no_person_matches():
    db.init_db()
    _put("5511911112222@s.whatsapp.net", label="Ana Silva")
    _put("120363777@g.us", label="Time Futebol")
    assert [h["jid"] for h in reg.search_db_contacts("Futebol", kinds=["person", "lid", "other"])] == []
    assert [h["jid"] for h in reg.search_db_contacts("Futebol")] == ["120363777@g.us"]
    assert [h["jid"] for h in reg.search_db_contacts("Ana", kinds=["group"])] == []


@pytest.mark.ephemeral_db
def test_like_wildcards_in_the_query_are_literal():
    db.init_db()
    _put("5511911113333@s.whatsapp.net", label="Pedro Alves")
    assert reg.search_db_contacts("pe%ro") == []
    assert reg.search_db_contacts("pe_ro") == []


@pytest.mark.ephemeral_db
def test_search_performance_1600_rows():
    db.init_db()
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_contacts (jid, aliases, kind, phone_e164, name_norm, whatsapp_label)
                SELECT '5511' || lpad(i::text, 9, '0') || '@s.whatsapp.net', '[]'::jsonb, 'person',
                       '5511' || lpad(i::text, 9, '0'), 'contato sintetico numero ' || i, 'Contato Sintetico Numero ' || i
                FROM generate_series(1, 1600) i
                """
            )
        conn.commit()
    t0 = time.perf_counter()
    hits = reg.search_db_contacts("contato sintetico 77")
    elapsed_ms = (time.perf_counter() - t0) * 1000
    print(f"search 1600 rows: {elapsed_ms:.1f} ms")
    assert hits and elapsed_ms < 1000  # target is 100 ms; the ceiling only guards CI noise


# --- mocks (no database) -------------------------------------------------------------


def test_search_db_contacts_builds_folded_tokens_and_phone_variants():
    with patch("db.init_db"), patch("db.search_whatsapp_contacts", return_value=[]) as q:
        reg.search_db_contacts("Lígia Matsuda", limit=7, kinds=["person"])
        reg.search_db_contacts("+55 11 8765-4321")
    (tokens, phones, kinds, limit), kw = q.call_args_list[0]
    assert tokens == ["ligia", "matsuda"] and phones == [] and kinds == ["person"] and limit == 28  # 4x: post-filter headroom
    (tokens, phones, _k, _l), kw = q.call_args_list[1]
    assert tokens == [] and set(phones) == {"5511987654321@s.whatsapp.net", "551187654321@s.whatsapp.net"}


def test_search_contacts_sql_exact_skips_the_scan_and_otherwise_merges_it():
    row = {"jid": LIGIA, "label": "Ligia Matsuda", "display_name": "Ligia Matsuda"}
    with patch("services.contact_registry.search_db_contacts", return_value=[row]), patch.object(
        cf, "collect_known_contacts"
    ) as scan:
        assert cf.search_contacts("Ligia Matsuda") == [row]
    scan.assert_not_called()
    only_fs = [{"jid": "5511900000099@s.whatsapp.net", "label": "Só Filesystem"}]
    with patch("services.contact_registry.search_db_contacts", return_value=[]), patch.object(
        cf, "collect_known_contacts", return_value=only_fs
    ):
        assert cf.search_contacts("Filesystem")[0]["jid"] == only_fs[0]["jid"]


def test_exact_name_only_in_fallback_beats_partial_in_db():
    paula = {"jid": "5511900000001@s.whatsapp.net", "label": "Ana Paula", "display_name": "Ana Paula"}
    ana = {"jid": "5511900000002@s.whatsapp.net", "label": "Ana"}
    with patch("services.contact_registry.search_db_contacts", return_value=[paula]), patch.object(
        cf, "collect_known_contacts", return_value=[ana]
    ):
        found, err = cf.resolve_contact_for_query("Ana")
    assert err == "" and found[0] == ana["jid"]


def test_tokens_across_different_names_do_not_match():
    row = {"jid": LIGIA, "display_name": "Pedro", "whatsapp_label": "João Silva", "aliases": []}
    ok = {"jid": "5511900000007@s.whatsapp.net", "display_name": "Pedro Silva", "aliases": []}
    with patch("db.init_db"), patch("db.search_whatsapp_contacts", return_value=[row, ok]):
        hits = reg.search_db_contacts("Pedro Silva")
    assert [h["jid"] for h in hits] == [ok["jid"]]


def test_query_of_digits_also_searches_names():
    tokens, phones, partial = reg.search_query_terms("2024")
    assert tokens == ["2024"] and partial == "2024"


def test_non_person_jids_are_refused():
    from tools.contact_tool import set_whatsapp_contact_name

    for jid in ("120363@newsletter", "status@broadcast"):
        with patch("tools.contact_tool.resolve_contact_for_query", return_value=((jid, "X"), "")), patch(
            "tools.contact_tool.assign_contact_name"
        ) as assign:
            out = set_whatsapp_contact_name.invoke({"name_or_phone": "x", "display_name": "Y"})
        assert "Não salvei" in out and "só para pessoas" in out
        assign.assert_not_called()
    with patch("db.init_db"), patch("db.upsert_whatsapp_contact") as up:
        with pytest.raises(ValueError):
            reg.assign_contact_name("status@broadcast", display_name="X")
    up.assert_not_called()


@pytest.mark.ephemeral_db
def test_whole_name_match_ranks_first_even_with_a_small_limit():
    db.init_db()
    a = "5511933330001@s.whatsapp.net"
    _put(a, label="Ana Souza", display="Ana")
    for i, n in enumerate(["Luana", "Juliana", "Mariana", "Daiana", "Ariana"]):
        _put(f"551193333001{i}@s.whatsapp.net", label=n)
    assert reg.search_db_contacts("Ana", limit=5)[0]["jid"] == a
    found, err = cf.resolve_contact_for_query("Ana")
    assert err == "" and found[0] == a


@pytest.mark.ephemeral_db
def test_unmigrated_rows_with_null_kind_and_name_norm_do_not_break_or_reorder():
    db.init_db()
    person, group = "5511944440001@s.whatsapp.net", "120363444@g.us"
    _put(person, label="Bia Teste")
    _put(group, label="Bia Teste")
    with db._conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE whatsapp_contacts SET kind = NULL, name_norm = 'bia teste' WHERE jid = ANY(%s)",
                        ([person, group],))
            cur.execute("INSERT INTO whatsapp_contacts (jid, aliases, whatsapp_label) VALUES "
                        "('5511944440002@s.whatsapp.net', '[]'::jsonb, 'Bia Nula') ON CONFLICT DO NOTHING")
            cur.execute("UPDATE whatsapp_contacts SET kind = NULL, name_norm = NULL "
                        "WHERE jid = '5511944440002@s.whatsapp.net'")
        conn.commit()
    assert [h["jid"] for h in reg.search_db_contacts("Bia Teste")] == [person, group]
    assert reg.search_db_contacts("Bia Nula") == []  # no name_norm yet: SQL misses it
    with patch.object(cf, "collect_known_contacts", return_value=[
        {"jid": "5511944440002@s.whatsapp.net", "label": "Bia Nula"}
    ]):
        assert cf.search_contacts("Bia Nula")[0]["jid"] == "5511944440002@s.whatsapp.net"


@pytest.mark.ephemeral_db
def test_partial_digits_match_only_the_end_of_a_person_number():
    db.init_db()
    end, middle, lid = "5511900004821@s.whatsapp.net", "5511948211234@s.whatsapp.net", "48215550000@lid"
    for j in (end, middle, lid):
        _put(j, label="Pessoa " + ("A" if j == end else "B" if j == middle else "C"))
    assert [h["jid"] for h in reg.search_db_contacts("4821")] == [end]
    assert [h["jid"] for h in reg.search_db_contacts("final 4821")] == []  # not digits-only: name search


@pytest.mark.ephemeral_db
def test_digits_only_query_also_finds_a_group_by_name():
    db.init_db()
    _put("120363555@g.us", label="Formatura 2024")
    assert [h["jid"] for h in reg.search_db_contacts("2024")] == ["120363555@g.us"]
    res = cp.resolve_target("Formatura", "group")
    assert any(c["jid"] == "120363555@g.us" for c in res.candidates)


def test_resolve_target_goes_through_the_single_search(monkeypatch):
    monkeypatch.setattr(cp, "_canon", lambda j: j)
    rows = [
        {"jid": LIGIA, "label": "Ligia Matsuda"},
        {"jid": LIGIA_GROUPS[0], "label": "Ligia Matsuda"},
    ]
    with patch("services.contact_registry.search_db_contacts", return_value=rows) as spy, patch.object(
        cp, "_groups_by_name", return_value=[]
    ):
        res = cp.resolve_target("Lígia")
    spy.assert_called_once()
    assert res.status == "one" and res.candidates[0]["jid"] == LIGIA


def test_set_whatsapp_contact_name_refuses_a_group():
    from tools.contact_tool import set_whatsapp_contact_name

    with patch("tools.contact_tool.resolve_contact_for_query", return_value=((LIGIA_GROUPS[0], "Familia"), "")), patch(
        "tools.contact_tool.assign_contact_name"
    ) as assign:
        out = set_whatsapp_contact_name.invoke({"name_or_phone": "Familia", "display_name": "Fam"})
    assert "grupo" in out and "só para pessoas" in out
    assign.assert_not_called()


def test_assign_contact_name_refuses_a_group_without_writing():
    with patch("db.init_db"), patch("db.upsert_whatsapp_contact") as up:
        with pytest.raises(ValueError, match="grupo"):
            reg.assign_contact_name(LIGIA_GROUPS[0], display_name="X")
    up.assert_not_called()


def test_fold_is_what_callers_pass():
    assert fold("Lígia") == "ligia"
