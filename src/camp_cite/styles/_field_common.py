"""Shared field normalization, date, version, edition, and locator helpers across styles."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final

from camp_cite.coerce import normalize_source_type, sanitize_text_field
from camp_cite.model import PartialDate, SourceCard, SourceType
from camp_cite.styles._shared_helpers import clean_str as _clean_str
from camp_cite.styles._style_common import (
    expand_numeric_page_range,
    is_unpublished_conference,
    ordinal_suffix,
)

EN_DASH: Final[str] = "\u2013"

MONTH_NAMES: Final[tuple[str, ...]] = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+[-\u2010\u2011\u2012\u2013\u2014]{1,2}\s*+([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)(?![A-Za-z0-9])",
    re.ASCII,
)
VOLUME_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:volumes?|vols?)(?:\.\s*+|\s++)", re.IGNORECASE
)
ARTICLE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^article\s*+(?:no\.?|number)?\s*+[:.]?\s*+", re.IGNORECASE
)
ONGOING_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(present|ongoing)$",
    re.IGNORECASE,
)

_ORDINAL_EDITION_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,4})(st|nd|rd|th)(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE | re.ASCII,
)
_ORDINAL_EDITION_LONG_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d+)(st|nd|rd|th)(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE,
)
_NUMERIC_EDITION_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,4})(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE | re.ASCII,
)
_NUMERIC_EDITION_UNICODE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,4})(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE,
)
_FIRST_EDITION_TOKENS: Final[frozenset[str]] = frozenset(
    {"1st", "first", "1st ed", "1st edn", "first edition"}
)
_LOWER_V_SEMVER_RE: Final[re.Pattern[str]] = re.compile(
    r"^v(\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?)$",
    re.ASCII,
)
_ANY_V_SEMVER_RE: Final[re.Pattern[str]] = re.compile(
    r"^[Vv](\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?)$",
    re.ASCII,
)
_UPPER_V_OR_NUMERIC_VERSION_RE: Final[re.Pattern[str]] = re.compile(
    r"^V?\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?$",
    re.ASCII,
)
_NUMERIC_VERSION_RE: Final[re.Pattern[str]] = re.compile(
    r"^\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?$",
    re.ASCII,
)
_LEADING_VERSION_WORD_RE: Final[re.Pattern[str]] = re.compile(r"^versions?\b", re.IGNORECASE)


def format_edition_value(
    value: str,
    *,
    suffix: str,
    omit_first: bool = False,
    strip_trailing_dot: bool = False,
    allow_long_ordinal: bool = False,
    allow_unicode_numeric: bool = False,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Format an ordinal/numeric edition string with style-specific suffix and 1st-edition policy."""
    text = clean_fn(value)
    if not text:
        return ""
    ord_re = _ORDINAL_EDITION_LONG_RE if allow_long_ordinal else _ORDINAL_EDITION_RE
    ordinal = ord_re.fullmatch(text)
    if ordinal is not None:
        num = int(ordinal.group(1))
        if omit_first and num == 1:
            return ""
        return f"{ordinal.group(1)}{ordinal.group(2).lower()} {suffix}"
    num_re = _NUMERIC_EDITION_UNICODE_RE if allow_unicode_numeric else _NUMERIC_EDITION_RE
    numeric = num_re.fullmatch(text)
    if numeric is not None:
        num = int(numeric.group(1))
        if omit_first and num <= 1:
            return ""
        if num >= 1:
            return f"{num}{ordinal_suffix(num)} {suffix}"
    if omit_first and text.casefold().rstrip(".") in _FIRST_EDITION_TOKENS:
        return ""
    return text.rstrip(".") if strip_trailing_dot else text


def format_version_value(
    value: object,
    *,
    prefix_word: str,
    strip_upper_v: bool = False,
    allow_verbatim_non_numeric: bool = True,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Format a software/dataset version label (``Version 2.0`` / ``version 2.0``)."""
    cleaned = sanitize_text_field(clean_fn(value), max_len=120)
    if not cleaned:
        return ""
    if _LEADING_VERSION_WORD_RE.match(cleaned):
        first = cleaned[0].upper() if prefix_word[0].isupper() else cleaned[0].lower()
        return first + cleaned[1:]
    v_pattern = _ANY_V_SEMVER_RE if strip_upper_v else _LOWER_V_SEMVER_RE
    v_match = v_pattern.fullmatch(cleaned)
    if v_match is not None:
        return f"{prefix_word} {v_match.group(1)}"
    num_pattern = _NUMERIC_VERSION_RE if strip_upper_v else _UPPER_V_OR_NUMERIC_VERSION_RE
    if num_pattern.fullmatch(cleaned):
        return f"{prefix_word} {cleaned}"
    return cleaned if allow_verbatim_non_numeric else f"{prefix_word} {cleaned}"


def normalize_page_ranges(value: str, *, dash: str, expand: bool) -> str:
    """Normalize hyphens/dashes in numeric or Roman spans, optionally expanding elided Arabic ends."""
    if not expand:
        return PAGE_RANGE_SEP_RE.sub(rf"\1{dash}\2", value)

    def _replace_range(match: re.Match[str]) -> str:
        start, end = match.group(1), match.group(2)
        return f"{start}{dash}{expand_numeric_page_range(start, end)}"

    return PAGE_RANGE_SEP_RE.sub(_replace_range, value)


def effective_bib_date_obj_common(
    card: SourceCard,
    *,
    require_conf_year_or_no_pub_year: bool = False,
    clean_fn: Callable[[object], str] = _clean_str,
) -> PartialDate | None:
    """Choose the best date object for rendering (falling back to ``conference_date``)."""
    date = card.published_date
    if (
        normalize_source_type(card.source_type) == SourceType.CONFERENCE_PAPER
        and card.conference_date is not None
    ):
        if date is None:
            return card.conference_date
        if (
            is_unpublished_conference(card, clean_fn=clean_fn)
            and date.month is None
            and card.conference_date.month is not None
            and (
                not require_conf_year_or_no_pub_year
                or card.conference_date.year is not None
                or date.year is None
            )
        ):
            return card.conference_date
    return date


def format_day_month_span(
    month: int | None,
    day: int | None,
    end_month: int | None,
    end_day: int | None,
    *,
    dash: str,
) -> str:
    """Format ``Day Month``, ``Day-Day Month``, or ``Day Month-Day Month`` using ``dash``."""
    if month is None or not (1 <= month <= 12):
        return ""
    month_name = MONTH_NAMES[month - 1]
    has_end_month = end_month is not None and 1 <= end_month <= 12 and end_month != month
    if day is not None and 1 <= day <= 31:
        if has_end_month and end_month is not None:
            end_m = MONTH_NAMES[end_month - 1]
            if end_day is not None and 1 <= end_day <= 31:
                return f"{day} {month_name}{dash}{end_day} {end_m}"
            return f"{day} {month_name}{dash}{end_m}"
        if end_day is not None and 1 <= end_day <= 31 and end_day != day:
            return f"{day}{dash}{end_day} {month_name}"
        return f"{day} {month_name}"
    if has_end_month and end_month is not None:
        return f"{month_name}{dash}{MONTH_NAMES[end_month - 1]}"
    return month_name
