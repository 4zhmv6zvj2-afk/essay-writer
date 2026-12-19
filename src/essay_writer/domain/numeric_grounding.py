"""Public numeric sign, scale, range, and running-header page-scope grounding helpers.

Extracted from ``source_relevance.py`` so numeric normalization stays linear O(N),
typed, and self-contained without growing ``source_relevance.py``.
"""

from __future__ import annotations

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Final

HYPHEN_LINEWRAP_EXT_RE: Final[re.Pattern[str]] = re.compile(
    r"([A-Za-z])[-\u2010\u2011]\r?\n[ \t]*+([a-z])"
)
_NUM_CORE = r"(?:\d++(?:[,\u00a0\u2009\u202f]\d{3})*+(?:\.\d++)?|\.\d++)"
_SCALE_CORE = r"(k|thousand|m|mn|million|b|bn|billion|t|tn|trillion)"

PERCENT_RANGE_FACT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9.,])([-+\u2212])?({_NUM_CORE})\s*+[\u2013\u2014-]\s*+"
    rf"([-+\u2212])?({_NUM_CORE})\s*+(?:%|percent\b|per\s++cent\b)",
    re.IGNORECASE,
)
PERCENT_FACT_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9.,])([-+\u2212])?({_NUM_CORE})\s*+(?:%|percent\b|per\s++cent\b)",
    re.IGNORECASE,
)
SAMPLE_SIZE_FACT_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9_])[nN]\s*+=\s*+({_NUM_CORE})(?![A-Za-z0-9%])"
)
CURRENCY_PREFIX_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9])([-+\u2212])?(US\$|AU\$|HK\$|\$|£|€|USD|GBP|EUR|AUD|HKD)"
    rf"\s*+({_NUM_CORE})(?:\s*+{_SCALE_CORE})?(?![A-Za-z0-9%])",
    re.IGNORECASE,
)
CURRENCY_SUFFIX_EXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9.,$£€])([-+\u2212])?({_NUM_CORE})(?:\s*+{_SCALE_CORE})?"
    rf"\s*+(USD|GBP|EUR|AUD|HKD)\b",
    re.IGNORECASE,
)
_THIN_THOUSANDS_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=\d)[\u00a0\u2009\u202f](?=\d{3}(?!\d))"
)
_RUNNING_HDR_LEAD_FOLIO_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*([1-9]\d{0,4})(?:\s{2,}|\t|\s*[|\u00b7\u2022\u2014\u2013]\s*)(\S[^\n]{0,120})\s*$"
)
_RUNNING_HDR_TRAIL_FOLIO_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(\S[^\n]{0,120}?)(?:\s{2,}|\t|\s*[|\u00b7\u2022\u2014\u2013]\s*)([1-9]\d{0,4})\s*$"
)
_RUNNING_HDR_SINGLE_LEAD_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*([1-9]\d{0,4}) ([A-Z](?:\.|[A-Za-z'\u2019\-]+)(?: [A-Za-z'\u2019.\-]+){0,4})\s*$"
)
_RUNNING_HDR_SINGLE_TRAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*([A-Z](?:\.|[A-Za-z'\u2019\-]+)(?: [A-Za-z'\u2019.\-]+){0,4}) ([1-9]\d{0,4})\s*$"
)
_SPACE_THOUSANDS_TRANS: Final[dict[int, int | None]] = str.maketrans("", "", ",\u00a0\u2009\u202f")
CURRENCY_CANONICAL: Final[dict[str, str]] = {
    "$": "$",
    "us$": "$",
    "usd": "$",
    "£": "£",
    "gbp": "£",
    "€": "€",
    "eur": "€",
    "au$": "AUD ",
    "aud": "AUD ",
    "hk$": "HKD ",
    "hkd": "HKD ",
}
_SCALE_CANONICAL: Final[dict[str, str]] = {
    "k": "k",
    "thousand": "k",
    "m": "m",
    "mn": "m",
    "million": "m",
    "b": "bn",
    "bn": "bn",
    "billion": "bn",
    "t": "tn",
    "tn": "tn",
    "trillion": "tn",
}


def canonical_scale(raw_scale: str | None) -> str:
    """Normalize shorthand or word magnitude suffixes to canonical short tokens."""
    if not raw_scale:
        return ""
    return _SCALE_CANONICAL.get(raw_scale.casefold(), "")


def round_half_up_signed_int(raw_num: str, sign: str = "") -> str | None:
    """Round magnitude half-up to integer while preserving negative sign (no ``-0``)."""
    cleaned = raw_num.translate(_SPACE_THOUSANDS_TRANS).strip()
    if not cleaned:
        return None
    if cleaned.startswith("."):
        cleaned = "0" + cleaned
    int_part = cleaned.split(".", 1)[0].lstrip("+-")
    if len(int_part) > 18:
        return None
    try:
        mag = int(Decimal(cleaned).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        return None
    if sign in ("-", "\u2212") and mag != 0:
        return f"-{mag}"
    return str(mag)


def running_header_page_token(line: str) -> str | None:
    """Extract a folio from running headers such as ``14   M. Kerr`` or ``Title   15``."""
    stripped = line.strip()
    if not stripped or len(stripped) > 140 or "%" in stripped:
        return None
    lead = _RUNNING_HDR_LEAD_FOLIO_RE.match(stripped)
    if lead is not None:
        rest = lead.group(2)
        if any(ch.isalpha() for ch in rest) and not rest.endswith((".", "!", "?")):
            return lead.group(1)
    trail = _RUNNING_HDR_TRAIL_FOLIO_RE.match(stripped)
    if trail is not None:
        head = trail.group(1)
        if any(ch.isalpha() for ch in head) and not head.endswith((".", "!", "?")):
            return trail.group(2)
    single_lead = _RUNNING_HDR_SINGLE_LEAD_RE.match(stripped)
    if single_lead is not None and not single_lead.group(2).endswith((".", "!", "?")):
        return single_lead.group(1)
    single_trail = _RUNNING_HDR_SINGLE_TRAIL_RE.match(stripped)
    if single_trail is not None and not single_trail.group(1).endswith((".", "!", "?")):
        return single_trail.group(2)
    return None


def extract_numeric_facts_v2(
    text: str,
    *,
    clean_text_fn: object = None,
    bidi_trans: dict[int, int | None] | None = None,
) -> tuple[str, ...]:
    """Extract signed, scaled, half-up-rounded numeric facts in linear O(N) time."""
    if not isinstance(text, str) or not text:
        return ()
    dehyphenated = HYPHEN_LINEWRAP_EXT_RE.sub(r"\1\2", text)
    dehyphenated = _THIN_THOUSANDS_RE.sub("", dehyphenated)
    cleaned = clean_text_fn(dehyphenated) if callable(clean_text_fn) else dehyphenated
    cleaned = unicodedata.normalize("NFC", cleaned)
    if bidi_trans:
        cleaned = cleaned.translate(bidi_trans)

    hits: list[tuple[int, str]] = []
    range_spans: list[tuple[int, int]] = []
    for m in PERCENT_RANGE_FACT_RE.finditer(cleaned):
        range_spans.append((m.start(), m.end()))
        lo = round_half_up_signed_int(m.group(2), m.group(1) or "")
        hi = round_half_up_signed_int(m.group(4), m.group(3) or "")
        if lo is not None:
            hits.append((m.start(), f"{lo}%"))
        if hi is not None:
            hits.append((m.start(4), f"{hi}%"))

    for m in PERCENT_FACT_EXT_RE.finditer(cleaned):
        if any(rs <= m.start() < re_end for rs, re_end in range_spans):
            continue
        val = round_half_up_signed_int(m.group(2), m.group(1) or "")
        if val is not None:
            hits.append((m.start(), f"{val}%"))

    for m in SAMPLE_SIZE_FACT_EXT_RE.finditer(cleaned):
        val = round_half_up_signed_int(m.group(1))
        if val is not None:
            hits.append((m.start(), f"n={val}"))

    for m in CURRENCY_PREFIX_EXT_RE.finditer(cleaned):
        sign = m.group(1) or ""
        unit = CURRENCY_CANONICAL.get(m.group(2).casefold())
        val = round_half_up_signed_int(m.group(3))
        scale = canonical_scale(m.group(4))
        if unit is not None and val is not None:
            neg = "-" if sign in ("-", "\u2212") and val != "0" else ""
            hits.append((m.start(), f"{neg}{unit}{val}{scale}"))

    for m in CURRENCY_SUFFIX_EXT_RE.finditer(cleaned):
        sign = m.group(1) or ""
        val = round_half_up_signed_int(m.group(2))
        scale = canonical_scale(m.group(3))
        unit = CURRENCY_CANONICAL.get(m.group(4).casefold())
        if unit is not None and val is not None:
            neg = "-" if sign in ("-", "\u2212") and val != "0" else ""
            hits.append((m.start(), f"{neg}{unit}{val}{scale}"))

    if not hits:
        return ()
    hits.sort(key=lambda item: item[0])
    return tuple(dict.fromkeys(label for _pos, label in hits))
