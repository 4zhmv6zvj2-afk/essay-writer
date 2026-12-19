"""Unified Arabic/Roman page and non-page Locator parsing, formatting, and validation."""

from __future__ import annotations

import re
from typing import Literal

from camp_cite.model import Locator, LocatorKind

_ROMAN_LOWER = (
    r"(?:m{1,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
    r"|(?:cm|cd|dc{0,3}|c{1,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
    r"|(?:xc|xl|lx{0,3}|x{1,3})(?:ix|iv|v?i{0,3})"
    r"|(?:ix|iv|vi{0,3}|i{1,3}))"
)
_ROMAN_UPPER = _ROMAN_LOWER.upper()
ROMAN_PAGE_PATTERN = rf"(?:{_ROMAN_LOWER}|{_ROMAN_UPPER})"

_ROMAN_FULL = re.compile(rf"^{ROMAN_PAGE_PATTERN}$")
_PAGE_RANGE = re.compile(
    rf"^(?:[A-Za-z]?\d+\s*[-–—]{{1,2}}\s*[A-Za-z]?\d+|{ROMAN_PAGE_PATTERN}\s*[-–—]{{1,2}}\s*{ROMAN_PAGE_PATTERN})$"
)
_ARTICLE_ID = re.compile(r"^(?:[A-Za-z]\d{2,8}|\d{5,8})$")
_PAGE_LABEL = re.compile(r"^pp?\.\s*", re.IGNORECASE)
_RANGE_SEP = re.compile(r"\s*+[-–—]{1,2}\s*+")
_DOUBLE_HYPHEN_SEP = re.compile(r"--+")
_ISSUE_PREFIX_RE = re.compile(r"^(?:issues?|nos?|numbers?)(?:\.\s*+|\s++)", re.IGNORECASE)
_TIMESTAMP = re.compile(r"^(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*[-–—]\s*(\d{1,2}:\d{2}(?::\d{2})?))?$")
_NON_PAGE_LOCATOR = re.compile(
    r"^(?:chs?\.|chapters?|paras?\.|paragraphs?|¶{1,2}|figs?\.|figures?|secs?\.|sections?|§{1,2}|"
    r"tabs?\.|tables?|ss?\.|ll?\.|lines?|pts?\.|parts?|slides?|vols?\.|volumes?|"
    r"nos?\.|arts?\.|articles?|cls?\.|clauses?|schs?\.|schedules?|apps?\.|appendices?|"
    r"fns?\.|n\.)\s+\S",
    re.IGNORECASE,
)

_LABELED_PREFIXES: tuple[tuple[re.Pattern[str], LocatorKind], ...] = (
    (re.compile(r"^(?:paras?\.|paragraphs?|¶{1,2})\s+(.+)$", re.IGNORECASE), "paragraph"),
    (re.compile(r"^(?:chs?\.|chapters?)\s+(.+)$", re.IGNORECASE), "chapter"),
    (re.compile(r"^(?:secs?\.|sections?)\s+(.+)$", re.IGNORECASE), "section"),
    (re.compile(r"^(?:figs?\.|figures?)\s+(.+)$", re.IGNORECASE), "figure"),
    (re.compile(r"^(?:tabs?\.|tables?)\s+(.+)$", re.IGNORECASE), "table"),
    (re.compile(r"^(?:ll?\.|lines?)\s+(.+)$", re.IGNORECASE), "line"),
    (
        re.compile(
            r"^(?:(?:§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.)\s*+|(?:articles?|clauses?|schedules?)\s++)(.+)$",
            re.IGNORECASE,
        ),
        "statute_section",
    ),
)

_DEFAULT_LABELS: dict[LocatorKind, tuple[str, str]] = {
    "page": ("p.", "pp."),
    "page_range": ("p.", "pp."),
    "paragraph": ("para.", "paras."),
    "chapter": ("ch.", "chs."),
    "section": ("sec.", "secs."),
    "figure": ("fig.", "figs."),
    "table": ("tab.", "tabs."),
    "line": ("l.", "ll."),
    "statute_section": ("s.", "ss."),
}
_STATUTE_ALT_PREFIX = re.compile(
    r"^(?:(?:§{1,2}|arts?\.|cls?\.|schs?\.)\s*+|(?:articles?|clauses?|schedules?)\s++)\S",
    re.IGNORECASE,
)
_STATUTE_VALUE_PREFIX = re.compile(
    r"^(§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)(?=\s))\s*+(.+)$",
    re.IGNORECASE,
)

_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _clean_text(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text or None


def is_roman_numeral(value: str) -> bool:
    """True when ``value`` is a valid strict uppercase or lowercase Roman numeral."""
    return _ROMAN_FULL.fullmatch(value.strip()) is not None


def roman_to_int(value: str) -> int | None:
    """Convert a strict Roman numeral to its integer value, or ``None`` if invalid."""
    cleaned = value.strip()
    if not is_roman_numeral(cleaned):
        return None
    upper = cleaned.upper()
    total = 0
    prev = 0
    for ch in reversed(upper):
        val = _ROMAN_VALUES[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total


def page_value_kind(value: str) -> Literal["range", "article", "page"]:
    """Classify a page field: ``range``, ``article``, or ``page``.

    A hyphenated span is a page range. A value that cannot be a lone
    printed page line is an article id. A 1-4 digit value is a page.
    """
    text = value.strip()
    if _PAGE_RANGE.fullmatch(text):
        return "range"
    if _ARTICLE_ID.fullmatch(text):
        return "article"
    return "page"


def clean_issue_value(raw: str) -> str:
    """Strip optional ``no.``/``issue`` labels and wrapping parentheses from an issue value."""
    stripped = _ISSUE_PREFIX_RE.sub("", raw.strip()).strip()
    while stripped.startswith("(") and stripped.endswith(")") and len(stripped) >= 2:
        inner = stripped[1:-1].strip()
        if not inner:
            return ""
        stripped = inner
    return stripped


def page_label(value: object) -> str | None:
    """A stored page value without a p. or pp. label of its own."""
    text = _clean_text(value)
    if text is None:
        return None
    stripped = _PAGE_LABEL.sub("", text)
    if not stripped:
        return None
    if "--" in stripped and _PAGE_RANGE.fullmatch(stripped):
        return _DOUBLE_HYPHEN_SEP.sub("-", stripped)
    return stripped


def page_prefix(value: str, *, single: str = "p.", plural: str = "pp.") -> str:
    """One page takes p.; a range or a list of pages takes pp."""
    if _PAGE_RANGE.fullmatch(value) or "," in value:
        return plural
    return single


def _split_simple_range(value: str) -> tuple[str, str | None]:
    if "," in value:
        return (value, None)
    parts = _RANGE_SEP.split(value, maxsplit=1)
    if len(parts) == 2 and parts[0] and parts[1]:
        return (parts[0], parts[1])
    return (value, None)


def parse_locator(raw: object) -> Locator | None:
    """Parse raw locator text into a structured ``Locator``, or ``None`` when blank."""
    text = _clean_text(raw)
    if text is None:
        return None

    ts_match = _TIMESTAMP.fullmatch(text)
    if ts_match is not None:
        return Locator(
            kind="timestamp",
            value=ts_match.group(1),
            end_value=ts_match.group(2),
            raw=text,
        )

    for pattern, kind in _LABELED_PREFIXES:
        match = pattern.fullmatch(text)
        if match is not None:
            body = match.group(1).strip()
            start_val, end_val = _split_simple_range(body)
            return Locator(kind=kind, value=start_val, end_value=end_val, raw=text)

    if _NON_PAGE_LOCATOR.match(text):
        return Locator(kind="other", value=text, end_value=None, raw=text)

    stripped = _PAGE_LABEL.sub("", text).strip()
    if not stripped:
        return None
    if re.search(r"[-–—,]", stripped):
        start_val, end_val = _split_simple_range(stripped)
        return Locator(kind="page_range", value=start_val, end_value=end_val, raw=text)
    return Locator(kind="page", value=stripped, end_value=None, raw=text)


def format_locator(
    locator: Locator | str | None,
    *,
    page_single: str = "p.",
    page_range: str = "pp.",
) -> str:
    """Format a ``Locator`` (or raw locator string) for citation display."""
    if locator is None:
        return ""
    if isinstance(locator, str):
        parsed = parse_locator(locator)
        if parsed is None:
            return ""
        locator = parsed

    if locator.kind == "page":
        val = locator.value.strip()
        if not val:
            return ""
        return f"{page_single} {val}"

    if locator.kind == "page_range":
        if locator.raw:
            body = _PAGE_LABEL.sub("", locator.raw.strip()).strip()
            if body:
                return f"{page_range} {body}"
        if locator.end_value:
            return f"{page_range} {locator.value}-{locator.end_value}"
        return f"{page_range} {locator.value}" if locator.value else ""

    if locator.kind == "timestamp":
        if locator.end_value:
            return f"{locator.value}-{locator.end_value}"
        return locator.value

    if locator.kind == "other":
        return locator.raw.strip() or locator.value.strip()

    if locator.kind == "statute_section":
        if locator.raw and _STATUTE_ALT_PREFIX.match(locator.raw.strip()):
            return locator.raw.strip()
        if not locator.raw and locator.value:
            val_m = _STATUTE_VALUE_PREFIX.match(locator.value.strip())
            if val_m is not None:
                prefix_lbl = val_m.group(1)
                body_raw = val_m.group(2).strip()
                body = f"{body_raw}-{locator.end_value}" if locator.end_value else body_raw
                return f"{prefix_lbl} {body}".strip() if body else ""

    single_lbl, plural_lbl = _DEFAULT_LABELS.get(locator.kind, ("", ""))
    is_plural = bool(locator.end_value) or ("," in locator.value)
    label = plural_lbl if is_plural else single_lbl
    body = f"{locator.value}-{locator.end_value}" if locator.end_value else locator.value
    if not body:
        return ""
    return f"{label} {body}".strip()


def _valid_timestamp_part(part: str) -> bool:
    fields = part.split(":")
    if len(fields) not in (2, 3):
        return False
    if not all(f.isdigit() for f in fields):
        return False
    nums = [int(f) for f in fields]
    if len(nums) == 2:
        minutes, seconds = nums
        return 0 <= minutes <= 59 and 0 <= seconds <= 59
    hours, minutes, seconds = nums
    return hours >= 0 and 0 <= minutes <= 59 and 0 <= seconds <= 59


def _ordered_value(token: str) -> tuple[str, int] | None:
    cleaned = token.strip()
    if cleaned.isdigit():
        return ("arabic", int(cleaned))
    r_val = roman_to_int(cleaned)
    if r_val is not None:
        return ("roman", r_val)
    return None


def validate_locator(locator: Locator) -> tuple[str, ...]:
    """Return validation error messages for a ``Locator`` (empty tuple when valid)."""
    errors: list[str] = []
    if not locator.value.strip():
        errors.append("Locator value must not be empty.")
        return tuple(errors)

    if locator.kind == "timestamp":
        if not _valid_timestamp_part(locator.value.strip()):
            errors.append(f"Invalid timestamp: {locator.value!r}")
        if locator.end_value and not _valid_timestamp_part(locator.end_value.strip()):
            errors.append(f"Invalid end timestamp: {locator.end_value!r}")
        return tuple(errors)

    if locator.end_value is not None:
        start_ord = _ordered_value(locator.value)
        end_ord = _ordered_value(locator.end_value)
        if start_ord is not None and end_ord is not None:
            if start_ord[0] != end_ord[0]:
                errors.append(
                    f"Mixed numeral systems in locator range: {locator.value!r}-{locator.end_value!r}"
                )
            elif start_ord[1] > end_ord[1]:
                errors.append(
                    f"Reversed locator range: {locator.value!r} exceeds {locator.end_value!r}"
                )
    return tuple(errors)
