"""Phone identity: one validated E.164 string (digits only) per person, and JID kinds.

Pure functions, no imports from services/db (safe to use anywhere). The Brazilian ninth-digit
rule is applied so that "12 99230-0986", "+55 12 992300986" and "5512992300986" are the same
person. No ``phonenumbers`` dependency: DDDs and country calling codes are fixed lists.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

_DDDS = frozenset(
    {11, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22, 24, 27, 28, 31, 32, 33, 34, 35, 37, 38}
    | set(range(41, 50))
    | {51, 53, 54, 55}
    | set(range(61, 70))
    | {71, 73, 74, 75, 77, 79}
    | set(range(81, 90))
    | set(range(91, 100))
)

# E.164 country calling codes (1-3 digits); the longest prefix wins.
_DDIS = frozenset(
    str(n)
    for n in (
        [1, 7, 20, 27, 30, 31, 32, 33, 34, 36, 39, 40, 41, 43, 44, 45, 46, 47, 48, 49]
        + list(range(51, 59))
        + [55, 60, 61, 62, 63, 64, 65, 66, 81, 82, 84, 86, 90, 91, 92, 93, 94, 95, 98]
        + [211, 212, 213, 216, 218]
        + list(range(220, 259))
        + list(range(260, 270))
        + [290, 291, 297, 298, 299]
        + list(range(350, 360))
        + list(range(370, 390))
        + [420, 421, 423]
        + list(range(500, 510))
        + list(range(590, 600))
        + list(range(670, 693))
        + [850, 852, 853, 855, 856, 880, 886]
        + list(range(960, 978))
        + [992, 993, 994, 995, 996, 998]
    )
)


@dataclass(frozen=True)
class PhoneInfo:
    e164: str  # digits only, no "+"; "" when invalid
    valid: bool
    reason: str = ""


def _bad(reason: str) -> PhoneInfo:
    return PhoneInfo("", False, reason)


def normalize_phone(raw, default_country: str = "55") -> PhoneInfo:
    s = str(raw).strip() if raw is not None else ""
    if not s:
        return _bad("empty")
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits:
        return _bad("no_digits")
    explicit = s.startswith("+")
    if digits.startswith("00"):
        digits, explicit = digits[2:], True
    elif digits.startswith("0") and not explicit:
        digits = digits.lstrip("0")
    if len(digits) < 8:
        return _bad("too_short")
    if not explicit and len(digits) in (10, 11):
        digits = default_country + digits
    if len(digits) > 15:
        return _bad("too_long")
    ddi = next((digits[:n] for n in (1, 2, 3) if digits[:n] in _DDIS), "")
    if not ddi:
        return _bad("unknown_country")
    if len(digits) - len(ddi) < 6:
        return _bad("too_short")
    if ddi != "55":
        return PhoneInfo(digits, True)
    ddd, local = digits[2:4], digits[4:]
    if not ddd.isdigit() or int(ddd) not in _DDDS:
        return _bad("unknown_ddd")
    if len(local) == 8 and local[0] in "6789":
        return PhoneInfo(f"55{ddd}9{local}", True)  # old mobile: add ninth digit
    if len(local) == 8 and local[0] in "2345":
        return PhoneInfo(digits, True)  # landline
    if len(local) == 9 and local[0] == "9":
        return PhoneInfo(digits, True)
    return _bad("bad_br_number")


def variants(e164: str) -> List[str]:
    """Equivalent person JIDs for a number (BR with and without the ninth digit)."""
    d = "".join(ch for ch in str(e164 or "") if ch.isdigit())
    if len(d) < 8:
        return []
    out = [d]
    if d.startswith("55") and len(d) == 13 and d[4] == "9":
        out.append(d[:4] + d[5:])
    elif d.startswith("55") and len(d) == 12 and d[4] in "6789":
        out.append(d[:4] + "9" + d[4:])
    return [f"{v}@s.whatsapp.net" for v in out]


def jid_kind(jid) -> str:
    j = str(jid or "").strip().lower()
    if j.endswith("@s.whatsapp.net"):
        return "person"
    if j.endswith("@g.us"):
        return "group"
    if j.endswith("@lid"):
        return "lid"
    return "other"
