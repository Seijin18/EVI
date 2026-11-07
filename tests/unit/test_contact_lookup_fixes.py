"""Busca de contato: acento, chat direto antes de grupo, lookup em lote (sem N conexões)."""

from __future__ import annotations

from unittest.mock import patch

from services import contact_filesystem as cf
from services.evolution_discovery import fold, name_query_matches
from services.usage_signals import compute_signals, is_command


def test_fold_strips_accents_and_case():
    assert fold("Lígia") == fold("LIGIA") == "ligia"


def test_name_query_matches_ignores_accents_both_ways():
    assert name_query_matches("Ligia Matsuda", "Lígia")
    assert name_query_matches("Lígia Matsuda", "ligia")
    assert name_query_matches("João Silva", "joao silva")


def _contacts():
    return [
        {"jid": "120363405716875572@g.us", "label": "Ligia Matsuda"},
        {"jid": "5511982677623@s.whatsapp.net", "label": "Ligia Matsuda"},
        {"jid": "5511982677623-1596329027@g.us", "label": "Ligia Matsuda"},
    ]


def test_resolve_prefers_direct_chat_over_groups():
    with patch.object(cf, "collect_known_contacts", return_value=_contacts()):
        found, err = cf.resolve_contact_for_query("Lígia")
    assert err == ""
    assert found[0] == "5511982677623@s.whatsapp.net"


def test_resolve_exact_name_beats_partials():
    contacts = [
        {"jid": "5511900000001@s.whatsapp.net", "label": "Felipe"},
        {"jid": "5511900000002@s.whatsapp.net", "label": "Felipe Baz"},
    ]
    with patch.object(cf, "collect_known_contacts", return_value=contacts):
        found, err = cf.resolve_contact_for_query("felipe")
    assert err == ""
    assert found[0] == "5511900000001@s.whatsapp.net"


def test_resolve_still_asks_when_two_people_share_the_name():
    contacts = [
        {"jid": "5511900000001@s.whatsapp.net", "label": "Felipe"},
        {"jid": "5511900000003@s.whatsapp.net", "label": "Felipe"},
    ]
    with patch.object(cf, "collect_known_contacts", return_value=contacts):
        found, err = cf.resolve_contact_for_query("Felipe")
    assert found is None and "Vários contatos" in err


def test_collect_uses_one_bulk_write_not_one_connection_per_contact(monkeypatch):
    evolution = [{"jid": f"55119000000{i:02d}@s.whatsapp.net", "label": f"C{i}"} for i in range(50)]
    calls = {"bulk": 0, "single": 0}

    def bulk(items):
        calls["bulk"] += 1
        assert len(items) == 50
        return 50

    monkeypatch.setattr("db.bulk_touch_whatsapp_labels", bulk)
    monkeypatch.setattr("db.init_db", lambda: None)
    monkeypatch.setattr(
        "db.get_whatsapp_contact", lambda jid: calls.__setitem__("single", calls["single"] + 1)
    )
    monkeypatch.setattr("services.contact_registry.db_contacts_map", lambda: {})
    monkeypatch.setattr("services.evolution_discovery.fetch_evolution_contacts", lambda **k: evolution)
    monkeypatch.setattr(cf, "memory_enabled", lambda: False)
    monkeypatch.setattr("db.list_whatsapp_contact_sources", lambda limit=100: [])
    out = cf.collect_known_contacts()
    assert calls == {"bulk": 1, "single": 0}
    assert len([c for c in out if c.get("from_evolution")]) == 50


def test_button_taps_are_not_rephrase_signals():
    from datetime import datetime, timedelta, timezone

    t0 = datetime.now(timezone.utc)
    a = {"user_text": "[botão ok]", "reply_text": "ok", "tools": [], "ts": t0}
    b = {"user_text": "[botão ok]", "reply_text": "ok", "tools": [], "ts": t0 + timedelta(seconds=20)}
    assert is_command(a)
    assert compute_signals(a, b) == {}
    assert compute_signals(
        {"user_text": "quais pendências", "reply_text": "x", "tools": [], "ts": t0},
        {"user_text": "quais pendências?", "reply_text": "x", "tools": [], "ts": t0 + timedelta(seconds=20)},
    ).get("rephrase")




# ---- local_only: SQL/filesystem only, never Evolution, never writes ----

def _boom(*_a, **_k):
    raise AssertionError("local_only must not reach Evolution nor write")


def _forbid_evolution_and_writes(monkeypatch):
    from services import evolution_discovery as ed

    monkeypatch.setattr(ed, "fetch_evolution_contacts", _boom)
    monkeypatch.setattr(ed, "search_evolution_contacts", _boom)
    monkeypatch.setattr(cf, "ensure_contact", _boom)
    monkeypatch.setattr(cf, "_evolution_fallback", _boom)
    monkeypatch.setattr("services.contact_registry.search_db_contacts", lambda *a, **k: [])


def test_local_only_search_never_touches_evolution_or_writes(monkeypatch, tmp_path):
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path))
    _forbid_evolution_and_writes(monkeypatch)
    monkeypatch.setattr("db.init_db", lambda *a, **k: None)
    monkeypatch.setattr("db.list_whatsapp_contact_sources", lambda **k: [])
    monkeypatch.setattr("services.contact_registry.db_contacts_map", lambda: {})
    assert cf.search_contacts("Desconhecido", local_only=True) == []
    found, err = cf.resolve_contact_for_query("Desconhecido", local_only=True)
    assert found is None and "Desconhecido" in err
    assert list(tmp_path.iterdir()) == []


def test_local_only_typed_unknown_number_is_not_found(monkeypatch, tmp_path):
    monkeypatch.setenv("EVI_CONTACT_MEMORY_DIR", str(tmp_path))
    _forbid_evolution_and_writes(monkeypatch)
    monkeypatch.setattr(cf, "collect_known_contacts", lambda **k: [])
    found, err = cf.resolve_contact_for_query("+55 11 91234-5678", local_only=True)
    assert found is None and err
    assert list(tmp_path.iterdir()) == []


def test_local_only_resolves_known_contact_and_ambiguity(monkeypatch):
    _forbid_evolution_and_writes(monkeypatch)
    known = [
        {"jid": "5511900000001@s.whatsapp.net", "label": "Ligia Matsuda"},
        {"jid": "5511900000002@s.whatsapp.net", "label": "Felipe A"},
        {"jid": "5511900000003@s.whatsapp.net", "label": "Felipe B"},
    ]
    monkeypatch.setattr(cf, "collect_known_contacts", lambda **k: known)
    found, err = cf.resolve_contact_for_query("Lígia", local_only=True)
    assert err == "" and found[0] == "5511900000001@s.whatsapp.net"
    found, err = cf.resolve_contact_for_query("Felipe", local_only=True)
    assert found is None and "Vários contatos" in err


def test_default_mode_still_asks_collect_without_local_only(monkeypatch):
    calls = []
    monkeypatch.setattr(cf, "collect_known_contacts", lambda **k: calls.append(k) or [])
    monkeypatch.setattr("services.contact_registry.search_db_contacts", lambda *a, **k: [])
    monkeypatch.setattr(cf, "_evolution_fallback", lambda q, n: [])
    cf.search_contacts("Qualquer")
    assert calls == [{}]
