"""UNSW Australian Harvard field encoders reusing shared APA 7th and CTR Lean helpers."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite.model import Locator, SourceCard
from camp_cite.pages import is_roman_numeral, page_label
from camp_cite.styles._field_common import effective_bib_date_obj_common, normalize_page_ranges
from camp_cite.styles.apa7._author_text import clean_str
from camp_cite.styles.apa7._lean_fields import (
    encode_apa_contributor as encode_harvard_au_contributor,
)
from camp_cite.styles.apa7._lean_fields import (
    encode_apa_partial_date as encode_harvard_au_partial_date,
)
from camp_cite.styles.apa7._lean_fields import (
    is_bce_date as is_bce_date,
)
from camp_cite.styles.apa7._lean_fields import (
    normalize_apa_doi_for_lean as normalize_harvard_au_doi_for_lean,
)
from camp_cite.styles.apa7._lean_fields import (
    normalize_apa_url_for_lean as normalize_harvard_au_url_for_lean,
)
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text

__all__ = [
    "encode_harvard_au_contributor",
    "encode_harvard_au_date_status",
    "encode_harvard_au_locator",
    "encode_harvard_au_page_string",
    "encode_harvard_au_partial_date",
    "is_bce_date",
    "normalize_harvard_au_doi_for_lean",
    "normalize_harvard_au_url_for_lean",
]

_RANGE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"\s*+[-\u2010\u2011\u2013\u2014]\s*+")
_TIMESTAMP_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+(\d{1,2}:\d{2}(?::\d{2})?)"
)
_STATUTE_PREFIXED_RE: Final[re.Pattern[str]] = re.compile(
    r"^(§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)\s)\s*+(.+)$",
    re.IGNORECASE,
)
_UNSW_CUSTOM_LOCATOR_LABELS: Final[dict[str, tuple[str, str]]] = {
    "chapter": ("ch.", "chs."),
    "section": ("sec.", "secs."),
    "table": ("table", "tables"),
    "figure": ("fig.", "figs."),
    "line": ("l.", "ll."),
}


def encode_harvard_au_date_status(card: SourceCard) -> dict[str, Any]:
    """Encode publication date keeping published year when ``conference_date`` lacks one."""
    date = effective_bib_date_obj_common(
        card,
        require_conf_year_or_no_pub_year=True,
        clean_fn=clean_str,
    )
    if date is None:
        return {"status": "no_date"}
    if date.status in {"no_date", "in_press", "forthcoming"}:
        return {"status": date.status}
    encoded = encode_harvard_au_partial_date(date)
    if date.status == "advance_online":
        return {"status": "advance_online", "date": encoded} if encoded else {"status": "in_press"}
    return {"status": "published", "date": encoded} if encoded else {"status": "no_date"}


def _safe_ascii_int(token: str, *, max_digits: int = 18) -> int | None:
    if not (token.isascii() and token.isdigit() and 1 <= len(token) <= max_digits):
        return None
    return int(token)


def _encode_au_span(start: str, end: str) -> dict[str, Any]:
    if start.isascii() and start.isdigit() and end.isascii() and end.isdigit():
        s_num = _safe_ascii_int(start)
        f_num = _safe_ascii_int(end)
        if s_num is not None and f_num is not None and 1 <= s_num <= f_num:
            return {"kind": "numericRange", "start": s_num, "finish": f_num}
        return {"kind": "alphaRange", "start": start, "finish": end}
    if is_roman_numeral(start) and is_roman_numeral(end):
        return {"kind": "roman", "value": f"{start}-{end}"}
    return {"kind": "alphaRange", "start": start, "finish": end}


def encode_harvard_au_page_string(raw_pages: str) -> dict[str, Any] | None:
    """Encode a page or page-range string using UNSW ASCII hyphens without range expansion."""
    cleaned = clean_field_text(page_label(raw_pages) or "")
    if not cleaned:
        return None
    if "," in cleaned:
        parts = [
            normalize_page_ranges(tok, dash="-", expand=False)
            for raw_tok in cleaned.split(",")
            if (tok := raw_tok.strip())
        ]
        return {"kind": "list", "pages": parts} if parts else None
    span = _RANGE_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(span) == 2 and span[0] and span[1]:
        return _encode_au_span(span[0], span[1])
    single_num = _safe_ascii_int(cleaned)
    if single_num is not None and single_num >= 1:
        return {"kind": "single", "page": single_num}
    if is_roman_numeral(cleaned):
        return {"kind": "roman", "value": cleaned}
    return {"kind": "custom", "text": f"p. {cleaned}"}


def _is_plural(val: str, end: str) -> bool:
    return bool(end) or "," in val or "-" in val or "\u2013" in val


def _encode_au_paragraph(val: str, end: str) -> dict[str, Any]:
    s_num = _safe_ascii_int(val)
    e_num = _safe_ascii_int(end) if end else None
    valid_end = not end or (e_num is not None and s_num is not None and e_num >= s_num)
    if s_num is not None and s_num >= 1 and valid_end:
        out: dict[str, Any] = {"kind": "para", "start": s_num}
        if e_num is not None:
            out["finish"] = e_num
        return out
    body = f"{val}-{end}" if end else normalize_page_ranges(val, dash="-", expand=False)
    lbl = "paras." if _is_plural(val, end) else "para."
    return {"kind": "custom", "text": f"{lbl} {body}"}


def _encode_au_statute(val: str, end: str, raw: str) -> dict[str, Any]:
    for source_text in (raw, val):
        match = _STATUTE_PREFIXED_RE.match(source_text) if source_text else None
        if match is not None:
            prefix_lbl = match.group(1).strip()
            body = normalize_page_ranges(match.group(2).strip(), dash="-", expand=False)
            if end and "-" not in body:
                body = f"{body}-{end}"
            return {"kind": "statute", "pinpoint": f"{prefix_lbl} {body}"}
    body = f"{val}-{end}" if end else normalize_page_ranges(val, dash="-", expand=False)
    lbl = "ss." if _is_plural(val, end) else "s."
    return {"kind": "statute", "pinpoint": f"{lbl} {body}"}


def encode_harvard_au_locator(locator: Locator | None) -> dict[str, Any] | None:
    """Encode a Core ``Locator`` into a UNSW Harvard Lean wire ``Locator`` dict."""
    if locator is None:
        return None
    val = clean_field_text(locator.value)
    end = clean_field_text(locator.end_value or "")
    raw = clean_field_text(locator.raw)
    if not val and not raw:
        return None
    if locator.kind in {"page", "page_range"}:
        return _encode_au_span(val, end) if end else encode_harvard_au_page_string(val or raw)
    if locator.kind == "paragraph":
        return _encode_au_paragraph(val, end)
    if locator.kind == "timestamp":
        ts = f"{val}-{end}" if end else _TIMESTAMP_RANGE_RE.sub(r"\1-\2", val)
        return {"kind": "timestamp", "value": ts}
    if locator.kind == "other":
        return {"kind": "custom", "text": raw or val}
    if locator.kind == "statute_section":
        return _encode_au_statute(val, end, raw)
    single_lbl, plural_lbl = _UNSW_CUSTOM_LOCATOR_LABELS.get(locator.kind, ("", ""))
    body = f"{val}-{end}" if end else normalize_page_ranges(val, dash="-", expand=False)
    lbl = plural_lbl if _is_plural(val, end) else single_lbl
    return {"kind": "custom", "text": f"{lbl} {body}".strip() if lbl else body}
