import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

_agent = Path(__file__).resolve().parents[2] / "agent"
sys.path.insert(0, str(_agent))

from services.contact_registry import (  # noqa: E402
    assign_contact_name,
    format_contact_names,
    search_db_contacts,
)
from services.contact_filesystem import search_contacts  # noqa: E402


def test_assign_and_search_by_display_name():
    jid = "5511959875299@s.whatsapp.net"
    store: dict = {}

    def fake_upsert(j, **kwargs):
        row = store.get(j, {"jid": j, "aliases": []})
        for key, val in kwargs.items():
            if val is None:
                continue
            if key == "aliases" and val:
                seen = {a.casefold() for a in row.get("aliases", [])}
                for alias in val:
                    if alias.casefold() not in seen:
                        row.setdefault("aliases", []).append(alias)
                        seen.add(alias.casefold())
            else:
                row[key] = val
        store[j] = row

    def fake_get(j):
        return store.get(j)

    def fake_search(tokens, phones, kinds=None, limit=10, *, phone_partial=""):
        from services.evolution_discovery import fold

        out = []
        for row in store.values():
            norm = fold(" ".join([row.get("display_name") or "", *row.get("aliases", []),
                                  row.get("whatsapp_label") or ""]))
            if tokens and all(t in norm for t in tokens):
                out.append(row)
        return out[:limit]

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["EVI_CONTACT_MEMORY_DIR"] = tmp
        with patch("db.init_db"), patch("db.upsert_whatsapp_contact", side_effect=fake_upsert), patch(
            "db.get_whatsapp_contact", side_effect=fake_get
        ), patch("db.search_whatsapp_contacts", side_effect=fake_search):
            assign_contact_name(
                jid,
                display_name="Pedro Unna",
                aliases=["Pedro"],
                whatsapp_label="PNFagundes",
            )
            hits = search_db_contacts("Pedro Unna")
            assert len(hits) == 1
            assert hits[0]["jid"] == jid
            assert hits[0]["label"] == "Pedro Unna"

            by_alias = search_db_contacts("pedro")
            assert len(by_alias) == 1

            by_whatsapp = search_db_contacts("PNFagundes")
            assert len(by_whatsapp) == 1


def test_format_contact_names():
    row = {
        "display_name": "Pedro Unna",
        "whatsapp_label": "PNFagundes",
    }
    assert "Pedro Unna" in format_contact_names(row)
    assert "PNFagundes" in format_contact_names(row)


def test_set_whatsapp_contact_name_tool():
    from tools.contact_tool import set_whatsapp_contact_name  # noqa: E402

    jid = "5511959875299@s.whatsapp.net"
    store: dict = {}

    def fake_upsert(j, **kwargs):
        row = store.get(j, {"jid": j, "aliases": []})
        for key, val in kwargs.items():
            if val is None:
                continue
            if key == "aliases" and val:
                row.setdefault("aliases", []).extend(val)
            else:
                row[key] = val
        store[j] = row

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["EVI_CONTACT_MEMORY_DIR"] = tmp
        from services.contact_filesystem import ingest_commitment  # noqa: E402

        ingest_commitment(
            jid=jid,
            source_id="w-alias",
            title="Vôlei",
            raw_text="test",
            commitment_id=1,
            label="PNFagundes",
        )
        with patch("db.init_db"), patch("db.upsert_whatsapp_contact", side_effect=fake_upsert), patch(
            "db.get_whatsapp_contact", side_effect=lambda j: store.get(j)
        ), patch("db.list_whatsapp_contacts_db", side_effect=lambda limit=500: list(store.values())):
            out = set_whatsapp_contact_name.invoke(
                {
                    "name_or_phone": "PNFagundes",
                    "display_name": "Pedro Unna",
                    "also_known_as": "Pedro",
                }
            )
            assert "Pedro Unna" in out
            assert "salvo no banco" in out.lower() or "Contato salvo" in out

            found = search_contacts("Pedro Unna")
            assert len(found) >= 1
            assert found[0]["jid"] == jid


if __name__ == "__main__":
    test_assign_and_search_by_display_name()
    test_format_contact_names()
    test_set_whatsapp_contact_name_tool()
    print("ok")


def test_assign_contact_name_records_user_source():
    """SCN-NAME-02: names set through chat are marked as the user's."""
    with patch("db.init_db"), patch("db.upsert_whatsapp_contact") as up, patch(
        "db.get_whatsapp_contact", return_value={"jid": "j", "display_name": "X"}
    ), patch("services.contact_registry.update_contact_label"):
        from services.contact_registry import assign_contact_name

        assign_contact_name("j@s.whatsapp.net", display_name="X")
    assert up.call_args.kwargs["name_source"] == "user"


def test_paired_lid_inherits_the_phone_name():
    """SCN-NAME-04."""
    from services.contact_registry import effective_label

    lid = {"jid": "123@lid", "display_name": None, "whatsapp_label": "~"}
    phone = {"jid": "5511948260209@s.whatsapp.net", "display_name": "Hollmann"}
    with patch("services.contact_identity.canonical_jid", return_value=phone["jid"]), patch(
        "db.get_whatsapp_contact", return_value=phone
    ):
        assert effective_label(lid, "x") == "Hollmann"


def test_lid_own_display_name_wins_and_failures_fall_back():
    from services.contact_registry import effective_label

    own = {"jid": "123@lid", "display_name": "Meu", "whatsapp_label": "~"}
    assert effective_label(own) == "Meu"
    unpaired = {"jid": "123@lid", "display_name": None, "whatsapp_label": "Push"}
    with patch("services.contact_identity.canonical_jid", side_effect=RuntimeError("db")):
        assert effective_label(unpaired) == "Push"
    with patch("services.contact_identity.canonical_jid", return_value="123@lid"):
        assert effective_label(unpaired) == "Push"


def test_paired_lid_keeps_own_pushname_when_phone_label_is_a_number():
    from services.contact_registry import effective_label

    lid = {"jid": "123@lid", "display_name": None, "whatsapp_label": "Ana"}
    phone = {"jid": "5511948260209@s.whatsapp.net", "display_name": None,
             "whatsapp_label": "+55 11 94826-0209"}
    with patch("services.contact_identity.canonical_jid", return_value=phone["jid"]), patch(
        "db.get_whatsapp_contact", return_value=phone
    ):
        assert effective_label(lid, "x") == "Ana"


def test_contact_identity_kind_phone_and_name_norm():
    """SCN-CID-03: kind by suffix, E.164 only for person JIDs, accent-blind name_norm."""
    import db

    kind, e164, norm = db._contact_identity("5511959875299@s.whatsapp.net", "Lígia", ["Liginha"], "PN")
    assert (kind, e164) == ("person", "5511959875299")
    assert norm == "ligia|liginha|pn"
    # old BR mobile without the ninth digit normalizes to the same number
    assert db._contact_identity("551196987529@s.whatsapp.net", None, None, None)[1] == "5511996987529"
    assert db._contact_identity("120363@g.us", "Grupo", None, None)[:2] == ("group", None)
    assert db._contact_identity("99887766@lid", None, None, None)[:2] == ("lid", None)
    assert db._contact_identity("x@newsletter", None, None, None)[:2] == ("other", None)


def test_contact_identity_jid_number_is_always_international():
    """The JID user part is a full number: no +55 for short ones, ':device' stripped."""
    import db

    def e(jid):
        return db._contact_identity(jid, None, None, None)[1]

    assert e("4791234567@s.whatsapp.net") == "4791234567"
    assert e("14155552671@s.whatsapp.net") == "14155552671"
    assert e("5512992300986@s.whatsapp.net") == "5512992300986"
    assert e("551292300986@s.whatsapp.net") == "5512992300986"
    assert e("551292300986:3@s.whatsapp.net") == "5512992300986"
    assert e("447911123456:5@s.whatsapp.net") == "447911123456"
    assert e("123@s.whatsapp.net") is None
