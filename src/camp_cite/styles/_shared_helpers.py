"""Shared legal and formatting helpers across ``camp_cite.styles`` packages."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Final, Protocol

from camp_cite.coerce import sanitize_text_field
from camp_cite.model import PartialDate, SourceCard

CJK_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff]")
US_REPORTS_RE: Final[re.Pattern[str]] = re.compile(r"\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b")
_EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")
_JURISDICTION_TOKENS: Final[dict[str, tuple[str, ...]]] = {
    "UK": ("c. ", "ukpga", "uksi", "united kingdom", "(uk)"),
    "HK": ("cap.", "ordinance", "hong kong", "(hk)"),
    "CN": ("people's republic of china", "china", "prc", "order no."),
    "AU": ("(cth)", "australia", "(nsw)", "(vic)", "(qld)"),
    "US": ("u.s.c.", "stat.", "pub. l.", "united states", "u.s."),
    "EU": ("(eu)", "(ec)", "(eec)", "european union", "oj "),
}


class _RunAppender(Protocol):
    def append(self, text: str, *, italic: bool = False) -> None: ...


def _extract_embedded_year(text: str) -> str:
    if not text:
        return ""
    match = _EMBEDDED_YEAR_RE.search(text)
    return match.group(1) if match is not None else ""


def _default_base_year_label(date: PartialDate | None, missing_year: str = "n.d.") -> str:
    if date is None or date.status == "no_date":
        return missing_year
    if date.status == "in_press":
        return "in press"
    if date.status == "forthcoming":
        return "forthcoming"
    if date.year is not None:
        return str(date.year)
    return date.raw.strip() or missing_year


def _default_attach_year_suffix(base: str, suffix: str) -> str:
    if not suffix:
        return base
    return f"{base}{suffix}" if base.isdigit() else f"{base}-{suffix}"


def jurisdiction_is_obvious(jurisdiction: str, combined_legal_text: str) -> bool:
    if not jurisdiction:
        return True
    low = combined_legal_text.casefold()
    code = jurisdiction.upper()
    if jurisdiction.casefold() in low:
        return True
    if code == "CN" and CJK_RE.search(combined_legal_text):
        return True
    tokens = _JURISDICTION_TOKENS.get(code)
    return tokens is not None and any(tok in low for tok in tokens)


def court_is_encoded_in_citation(
    court: str,
    legal_citation: str,
    *,
    encoded_tokens: Sequence[str],
) -> bool:
    if not court:
        return True
    if not legal_citation:
        return False
    cit_low = legal_citation.casefold()
    if court.casefold() in cit_low:
        return True
    if US_REPORTS_RE.search(legal_citation) is not None:
        return True
    return any(tok in cit_low for tok in encoded_tokens)


def legal_citation_contains_year(legal_cit: str, year_str: str) -> bool:
    """True when ``legal_cit`` encodes the decision year (not a bare reporter page number)."""
    yr = _extract_embedded_year(year_str)
    if not yr or not legal_cit:
        return False
    esc = re.escape(yr)
    return (
        re.search(
            rf"(?:[\[\(（\u3010]\s*+{esc}\s*+[\]\)）\u3011]|:{esc}:|^{esc}\s++[A-Za-z])",
            legal_cit,
        )
        is not None
    )


def append_case_law_court_year_paren(
    builder: _RunAppender,
    card: SourceCard,
    *,
    case_name: str,
    legal_cit: str,
    year_suffix: str,
    court_encoded_tokens: Sequence[str],
    base_year_label_fn: Callable[[PartialDate | None, str], str] | None = None,
    attach_year_suffix_fn: Callable[[str, str], str] | None = None,
) -> None:
    base_fn = _default_base_year_label if base_year_label_fn is None else base_year_label_fn
    suffix_fn = (
        _default_attach_year_suffix if attach_year_suffix_fn is None else attach_year_suffix_fn
    )
    year_str = ""
    if card.published_date is not None and card.published_date.status != "no_date":
        year_str = suffix_fn(base_fn(card.published_date, ""), year_suffix)
    else:
        embedded = _extract_embedded_year(legal_cit) or _extract_embedded_year(case_name)
        if embedded:
            if year_suffix:
                year_str = suffix_fn(embedded, year_suffix)
        elif not legal_cit or year_suffix:
            year_str = suffix_fn("n.d.", year_suffix)

    if year_str and not year_suffix and legal_citation_contains_year(legal_cit, year_str):
        year_str = ""

    court = sanitize_text_field(card.court.strip(), max_len=240)
    show_court = bool(court) and not court_is_encoded_in_citation(
        court, legal_cit, encoded_tokens=court_encoded_tokens
    )
    paren_parts = [part for part in (court if show_court else "", year_str) if part]
    if paren_parts:
        builder.append(f" ({' '.join(paren_parts)})")
