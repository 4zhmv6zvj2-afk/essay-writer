"""Pure zero-I/O Unicode text-normalization, invisible-format stripping, and transliteration helpers."""

from __future__ import annotations

import re
import unicodedata
from typing import Final

__all__ = [
    "BIDI_AND_CONTROL_TRANS",
    "BIDI_CONTROL_CHARS",
    "LATIN_TRANSLIT_TABLE",
    "LIGATURE_SOFT_HYPHEN_TRANS",
    "ZERO_WIDTH_RE",
    "ZERO_WIDTH_TRANS",
    "strip_control_and_bidi",
    "strip_invisible_format_chars",
    "strip_zero_width",
    "transliterate_unicode",
]

ZERO_WIDTH_TRANS: Final[dict[int, int | None]] = str.maketrans(
    "", "", "\u200b\u200c\u200d\u2060\ufeff"
)
ZERO_WIDTH_RE: Final[re.Pattern[str]] = re.compile(r"[\u200b\u200c\u200d\ufeff]")

BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
BIDI_AND_CONTROL_TRANS: Final[dict[int, int | None]] = {
    **ZERO_WIDTH_TRANS,
    **{code: None for code in range(0x00, 0x20) if code not in (0x09, 0x0A, 0x0D)},
    0x7F: None,
    **{code: None for code in range(0x80, 0xA0)},
    **{ord(ch): None for ch in BIDI_CONTROL_CHARS},
    **{code: None for code in range(0xE0000, 0xE0080)},
}

_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)

LIGATURE_SOFT_HYPHEN_TRANS: Final[dict[int, str | None]] = {
    **{0xFB00 + i: lig for i, lig in enumerate(("ff", "fi", "fl", "ffi", "ffl", "st", "st"))},
    0x00AD: None,
}

LATIN_TRANSLIT_TABLE: Final[dict[int, str]] = str.maketrans(
    {
        **dict(zip("ØøŁłĐđÐðİıĦħŦŧ", "OoLlDdDdIiHhTt", strict=True)),
        **{"Þ": "TH", "þ": "th", "ß": "ss", "Æ": "AE", "æ": "ae", "Œ": "OE", "œ": "oe"},
    }
)


def strip_zero_width(text: str) -> str:
    """Strip zero-width formatting code points (ZWSP, ZWNJ, ZWJ, BOM)."""
    return ZERO_WIDTH_RE.sub("", text)


def strip_invisible_format_chars(text: str) -> str:
    """Strip Unicode ``Cf`` and legacy Mongolian vowel separator characters."""
    if text.isascii():
        return text
    return "".join(ch for ch in text if ch != "\u180e" and unicodedata.category(ch) != "Cf")


def strip_control_and_bidi(text: str) -> str:
    """Strip ASCII control characters (keeping tab/newline/CR) and Unicode BiDi controls."""
    if not isinstance(text, str) or not text:
        return ""
    return _CONTROL_AND_BIDI_RE.sub("", text)


def transliterate_unicode(value: str) -> str:
    """NFC + Latin diacritic/Nordic transliteration while preserving non-Latin scripts (e.g. CJK)."""
    if value.isascii():
        return value.lower()
    nfc = unicodedata.normalize("NFC", value).translate(LATIN_TRANSLIT_TABLE)
    nfkd = unicodedata.normalize("NFKD", nfc)
    stripped = "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped).casefold()
