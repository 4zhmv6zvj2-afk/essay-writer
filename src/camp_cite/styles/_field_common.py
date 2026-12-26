"""Shared field normalization, date, version, edition, and locator helpers across styles."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Final

from camp_cite.coerce import normalize_source_type, sanitize_text_field
from camp_cite.model import Locator, PartialDate, SourceCard, SourceType
from camp_cite.names import fold_sort_text
from camp_cite.styles._shared_helpers import _RunAppender, extract_embedded_year
from camp_cite.styles._shared_helpers import clean_str as _clean_str
from camp_cite.styles._style_common import (
    expand_numeric_page_range,
    is_unpublished_conference,
    ordinal_suffix,
    strip_stray_trailing_period,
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

EXTENDED_SOURCE_TYPES: Final[frozenset[SourceType]] = frozenset(
    {
        SourceType.SOFTWARE,
        SourceType.SOCIAL_MEDIA,
        SourceType.AUDIOVISUAL,
        SourceType.LEGISLATION,
        SourceType.CASE_LAW,
        SourceType.CONFERENCE_PAPER,
        SourceType.DATASET,
        SourceType.STANDARD,
    }
)

RAW_FOUR_DIGIT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{4})(?!\d)", re.ASCII)
RAW_SHORT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{1,3})(?!\d)", re.ASCII)
PAGE_LABEL_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^pp?\.\s*+", re.IGNORECASE)
PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+[-\u2010\u2011\u2012\u2013\u2014]{1,2}\s*+([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)(?![A-Za-z0-9])",
    re.ASCII,
)
HAS_RANGE_DASH_RE: Final[re.Pattern[str]] = re.compile(r"[-\u2010\u2011\u2012\u2013\u2014]")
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
US_CODE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:U\.S\.C\.|Stat\.|C\.F\.R\.|Pub\.\s*+L\.)", re.IGNORECASE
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
_STATUTE_LOCATOR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)(?=\s))\s*+(.+)$",
    re.IGNORECASE,
)
_TIMESTAMP_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+(\d{1,2}:\d{2}(?::\d{2})?)"
)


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


def format_locator_common(
    locator: Locator | None,
    *,
    dash: str,
    expand_pages: bool,
    default_statute_labels: tuple[str, str],
    kind_labels: Mapping[str, tuple[str, str]],
    strip_page_prefix: bool = True,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Format an in-text locator with style-specific dash, page expansion, and label conventions."""
    if locator is None:
        return ""
    val = clean_fn(locator.value)
    end = clean_fn(locator.end_value) if locator.end_value is not None else ""
    raw = clean_fn(locator.raw)

    def _fmt_pages(text: str) -> str:
        stripped = PAGE_LABEL_PREFIX_RE.sub("", text).strip()
        if not stripped:
            return ""
        return normalize_page_ranges(stripped, dash=dash, expand=expand_pages)

    def _norm_dashes(text: str) -> str:
        return normalize_page_ranges(text, dash=dash, expand=False)

    if locator.kind == "page":
        if end:
            end_out = expand_numeric_page_range(val, end) if expand_pages else end
            return f"pp. {val}{dash}{end_out}" if val else ""
        if not val:
            return ""
        formatted_val = _fmt_pages(val)
        is_plural = ("," in formatted_val) or (dash in formatted_val)
        return f"{'pp.' if is_plural else 'p.'} {formatted_val}"

    if locator.kind == "page_range":
        if end:
            return (
                f"pp. {val}{dash}{expand_numeric_page_range(val, end) if expand_pages else end}"
                if val
                else ""
            )
        if raw:
            body = _fmt_pages(raw)
            return f"pp. {body}" if body else ""
        body = (
            _fmt_pages(val)
            if strip_page_prefix
            else normalize_page_ranges(val, dash=dash, expand=expand_pages)
        )
        return f"pp. {body}" if body else ""

    if locator.kind == "timestamp":
        if end:
            return f"{val}{dash}{end}"
        return _TIMESTAMP_RANGE_SEP_RE.sub(rf"\1{dash}\2", val)

    if locator.kind == "other":
        return raw or val

    if locator.kind == "statute_section":
        for source_text, use_val_start in ((raw, True), (val, False)):
            match = _STATUTE_LOCATOR_PREFIX_RE.match(source_text) if source_text else None
            if match is not None:
                prefix_lbl = match.group(1)
                body_raw = match.group(2).strip()
                start_tok = val if use_val_start else body_raw
                body = f"{start_tok}{dash}{end}" if end else _norm_dashes(body_raw)
                return f"{prefix_lbl} {body}".strip() if body else ""
        is_plural = bool(end) or ("," in val) or bool(HAS_RANGE_DASH_RE.search(val))
        label = default_statute_labels[1] if is_plural else default_statute_labels[0]
        body = f"{val}{dash}{end}" if end else _norm_dashes(val)
        return f"{label} {body}".strip() if body else ""

    single_lbl, plural_lbl = kind_labels.get(locator.kind, ("", ""))
    is_plural = bool(end) or ("," in val) or bool(HAS_RANGE_DASH_RE.search(val))
    label = plural_lbl if is_plural else single_lbl
    body = f"{val}{dash}{end}" if end else _norm_dashes(val)
    if not body:
        return ""
    return f"{label} {body}".strip()


def normalize_ongoing_year_str(raw: str, *, dash: str) -> str | None:
    """Normalize an ongoing year range like ``2020-present`` using ``dash``, or return ``None``."""
    ongoing = ONGOING_YEAR_RANGE_RE.fullmatch(raw)
    if ongoing is None:
        return None
    prefix = "ca. " if raw.casefold().startswith("ca.") else ""
    return f"{prefix}{int(ongoing.group(1))}{dash}{ongoing.group(2).lower()}"


def base_year_label_common(
    date: PartialDate | None,
    missing_year: str = "n.d.",
    *,
    range_dash: str = EN_DASH,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Return base year/status text without disambiguation suffix."""
    if date is None or date.status == "no_date":
        return missing_year
    if date.status == "in_press":
        return "in press"
    if date.status == "forthcoming":
        return "forthcoming"
    if date.year is not None:
        prefix = "ca. " if date.circa else ""
        if date.end_year is not None and date.end_year != date.year:
            return f"{prefix}{date.year}{range_dash}{date.end_year}"
        ongoing = ONGOING_YEAR_RANGE_RE.fullmatch(clean_fn(date.raw))
        if ongoing is not None:
            return f"{prefix}{date.year}{range_dash}{ongoing.group(2).lower()}"
        return f"{prefix}{date.year}"
    raw = clean_fn(date.raw)
    ongoing = ONGOING_YEAR_RANGE_RE.fullmatch(raw)
    if ongoing is not None:
        prefix = "ca. " if date.circa or raw.casefold().startswith("ca.") else ""
        return f"{prefix}{int(ongoing.group(1))}{range_dash}{ongoing.group(2).lower()}"
    return raw or missing_year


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


def format_accessed_date_common(
    date: PartialDate | None,
    *,
    us_style: bool,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Format an accessed/retrieval date in US (``May 14, 2020``) or DMY (``14 May 2020``) form."""
    if date is None:
        return ""
    if date.year is not None:
        if date.month is not None and 1 <= date.month <= 12:
            month_name = MONTH_NAMES[date.month - 1]
            if date.day is not None and 1 <= date.day <= 31:
                if us_style:
                    return f"{month_name} {date.day}, {date.year}"
                return f"{date.day} {month_name} {date.year}"
            return f"{month_name} {date.year}"
        return str(date.year)
    return clean_fn(date.raw)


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


def text_contains_year(text: str, year_str: str) -> bool:
    """True when the 4-digit year in ``year_str`` already appears in ``text``."""
    yr = extract_embedded_year(year_str)
    if not yr or not text:
        return False
    return re.search(rf"(?<!\d){re.escape(yr)}(?!\d)", text) is not None


def same_entity(a: str, b: str) -> bool:
    """True when two organisation/publisher/site names match case- and trailing-period-insensitively."""
    if not a or not b:
        return False
    return fold_sort_text(a.rstrip(".")) == fold_sort_text(b.rstrip("."))


def append_translated_title_common(
    builder: _RunAppender,
    card: SourceCard,
    *,
    sanitize: bool = False,
    clean_fn: Callable[[object], str] = _clean_str,
) -> None:
    """Append user-supplied roman ``[Translated Title]`` immediately after a work title."""
    raw = clean_fn(card.translated_title)
    if sanitize:
        raw = sanitize_text_field(raw)
    trans = strip_stray_trailing_period(raw)
    if trans:
        builder.append(f" [{trans}]")


def extract_legal_sort_year(
    card: SourceCard,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> int | None:
    """Return an embedded 4-digit year for undated legislation/case-law cards, or ``None``."""
    if normalize_source_type(card.source_type) not in {SourceType.CASE_LAW, SourceType.LEGISLATION}:
        return None
    embedded = extract_embedded_year(clean_fn(card.legal_citation)) or extract_embedded_year(
        clean_fn(card.title)
    )
    return int(embedded) if embedded else None


def extract_raw_sort_year(raw_date: str) -> int | None:
    """Return the first 4-digit (or 1-3 digit) year parsed from a free-text ``PartialDate.raw``."""
    match = RAW_FOUR_DIGIT_YEAR_RE.search(raw_date) or RAW_SHORT_YEAR_RE.search(raw_date)
    return int(match.group(1)) if match is not None else None
