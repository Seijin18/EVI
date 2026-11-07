"""SCN-CID-01/02: phone normalization (BR ninth digit, DDI, validation) and JID kinds."""
import pytest

from services.phone_identity import jid_kind, normalize_phone, variants


@pytest.mark.parametrize(
    "raw",
    ["(12) 99230-0986", "+55 12 992300986", "5512992300986", "012 99230-0986", "0055 12 99230 0986"],
)
def test_scn_cid_01_same_person(raw):
    info = normalize_phone(raw)
    assert info.valid and info.e164 == "5512992300986"


def test_scn_cid_02_old_mobile_gets_ninth_digit_and_short_invalid():
    info = normalize_phone("551298230098")
    assert info.valid and info.e164 == "5512998230098"
    assert not normalize_phone("123").valid


@pytest.mark.parametrize(
    "raw,e164",
    [
        ("+1 415 555 0100", "14155550100"),
        ("551232300986", "551232300986"),  # landline kept
        ("(12) 3230-0986", "551232300986"),
        ("1298230098", "5512998230098"),
    ],
)
def test_valid_cases(raw, e164):
    info = normalize_phone(raw)
    assert info.valid and info.e164 == e164


@pytest.mark.parametrize(
    "raw",
    ["", None, "   ", "abc", "123", "+55 00 992300986", "5500992300986", "+999 1234567890",
     "12345678901234567", "55129923009", "5512192300986"],
)
def test_invalid_never_raises(raw):
    info = normalize_phone(raw)
    assert not info.valid and info.e164 == "" and info.reason


def test_noise_with_letters_is_stripped_to_digits():
    assert normalize_phone("tel: +55 (12) 99230-0986 ok").e164 == "5512992300986"


def test_variants_symmetric():
    with9 = "5512992300986@s.whatsapp.net"
    without = "551292300986@s.whatsapp.net"
    assert variants("5512992300986") == [with9, without]
    assert variants("551292300986") == [without, with9]
    assert variants("551232300986") == ["551232300986@s.whatsapp.net"]
    assert variants("14155550100") == ["14155550100@s.whatsapp.net"]
    assert variants("") == []


@pytest.mark.parametrize(
    "jid,kind",
    [
        ("5512992300986@s.whatsapp.net", "person"),
        (" 5512@S.WhatsApp.net ", "person"),
        ("120363@g.us", "group"),
        ("123@lid", "lid"),
        ("x@newsletter", "other"),
        ("status@broadcast", "other"),
        ("", "other"),
        (None, "other"),
    ],
)
def test_jid_kind(jid, kind):
    assert jid_kind(jid) == kind
