"""Shared pure formatting and planning helpers across ``camp_cite.styles`` packages.

Keeps style-specific citation rules (punctuation-in-quote, hyphen vs en-dash,
``et al.`` expansion, ``clean_str`` policy, and author rendering) inside each
style package by accepting callables where styles diverge.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, Literal

from camp_cite.coerce import normalize_source_type, strip_control_and_bidi
from camp_cite.identifiers import canonical_doi
from camp_cite.model import (
    Contributor,
    DocumentCitationPlan,
    FieldProvenance,
    ReferenceEntry,
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._shared_helpers import _clean_str

_CLOSING_QUOTES: Final[str] = "\"'\u201d\u2019"
_DOI_STRIP_URL: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://)?(?:dx\.)?doi\.org(?::(?:80|443))?/",
    re.IGNORECASE,
)
_DOI_STRIP_LABEL: Final[re.Pattern[str]] = re.compile(r"^doi:\s*+", re.IGNORECASE)
_TITLE_ABBREV_END: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s(\[\"'“‘])(?:(?:[A-Za-z]\.){2,}|Ph\.D\.|et\s++al\.|etc\.|Inc\.|Ltd\.|Corp\.|Jr\.|Sr\.)$",
    re.IGNORECASE,
)


def merge_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    """Coalesce adjacent runs sharing style flags in strictly O(n) time, stripping control/bidi chars."""
    merged: list[TextRun] = []
    cur_style: tuple[bool, bool, bool, bool] | None = None
    buf: list[str] = []

    def _flush() -> None:
        if cur_style is not None and buf:
            merged.append(
                TextRun(
                    text="".join(buf),
                    italic=cur_style[0],
                    bold=cur_style[1],
                    superscript=cur_style[2],
                    small_caps=cur_style[3],
                )
            )
            buf.clear()

    for run in runs:
        clean_t = strip_control_and_bidi(run.text)
        if not clean_t:
            continue
        style = (run.italic, run.bold, run.superscript, run.small_caps)
        if style == cur_style:
            buf.append(clean_t)
        else:
            _flush()
            cur_style = style
            buf.append(clean_t)
    _flush()
    return tuple(merged)


class BaseRunBuilder:
    """Shared styled-run accumulator base; subclasses add style-specific punctuation helpers."""

    def __init__(self) -> None:
        self._runs: list[TextRun] = []

    def append(self, text: str, *, italic: bool = False) -> None:
        cleaned = strip_control_and_bidi(text)
        if cleaned:
            self._runs.append(TextRun(text=cleaned, italic=italic))

    def append_runs(self, runs: tuple[TextRun, ...]) -> None:
        for run in runs:
            cleaned = strip_control_and_bidi(run.text)
            if cleaned:
                self._runs.append(
                    TextRun(
                        text=cleaned,
                        italic=run.italic,
                        bold=run.bold,
                        superscript=run.superscript,
                        small_caps=run.small_caps,
                    )
                )

    @property
    def text(self) -> str:
        return "".join(r.text for r in self._runs)

    def ends_with_terminal_punct(self) -> bool:
        t = self.text.rstrip()
        if not t:
            return False
        if t[-1] in ".?!":
            return True
        if len(t) >= 2 and t[-1] in _CLOSING_QUOTES and t[-2] in ".?!":
            return True
        return False

    def build(self) -> StyledText:
        return StyledText(merge_runs(self._runs))


def ordinal_suffix(number: int) -> str:
    if 11 <= (number % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def expand_numeric_page_range(start: str, end: str) -> str:
    """Expand abbreviated Arabic page ranges (e.g. ``90-9`` -> ``90-99``)."""
    if not (start.isascii() and start.isdigit() and end.isascii() and end.isdigit()):
        return end
    if len(end) < len(start):
        candidate = start[: len(start) - len(end)] + end
        if candidate > start:
            return candidate
    return end


def strip_stray_trailing_period(text: str) -> str:
    """Strip a stray sentence period from an input title while preserving abbreviations and ellipses."""
    s = text.strip()
    if not s or not s.endswith(".") or s.endswith(".."):
        return s
    if _TITLE_ABBREV_END.search(s):
        return s
    return s[:-1].rstrip()


def title_provenance(card: SourceCard) -> FieldProvenance | str | None:
    return card.field_provenance.get("title")


def container_provenance(card: SourceCard) -> FieldProvenance | str | None:
    return card.field_provenance.get("container_title")


def combined_title(
    card: SourceCard,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    title = strip_stray_trailing_period(clean_fn(card.title))
    subtitle = strip_stray_trailing_period(clean_fn(card.subtitle))
    if title and subtitle and not fold_sort_text(title).endswith(fold_sort_text(subtitle)):
        sep = " " if title[-1] in ":?!" else ": "
        return f"{title}{sep}{subtitle}"
    return title


def is_unpublished_conference(
    card: SourceCard,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> bool:
    """True when a ``conference_paper`` card has no published proceedings container."""
    return normalize_source_type(card.source_type) == SourceType.CONFERENCE_PAPER and not clean_fn(
        card.container_title
    )


def display_doi(
    raw_doi: str,
    *,
    clean_fn: Callable[[object], str] = _clean_str,
) -> str:
    """Validate DOI via ``canonical_doi`` while preserving original suffix casing for display."""
    if not canonical_doi(raw_doi):
        return ""
    cleaned = clean_fn(raw_doi)
    while cleaned:
        updated = _DOI_STRIP_LABEL.sub("", _DOI_STRIP_URL.sub("", cleaned)).strip().rstrip(".")
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def year_suffix_letter(index: int) -> str:
    if 0 <= index < 26:
        return chr(ord("a") + index)
    raise ValueError("Too many works share this author and year.")


def validate_citation_form(raw: object) -> Literal["parenthetical", "narrative"]:
    """Validate and normalize an in-text citation form."""
    value = raw or "parenthetical"
    if value == "parenthetical":
        return "parenthetical"
    if value == "narrative":
        return "narrative"
    raise ValueError("The citation form is not parenthetical or narrative.")


def sole_group_org_key(
    card: SourceCard,
    *,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    verified_group_abbreviation_fn: Callable[[Contributor], str],
    group_in_text_name_fn: Callable[[Contributor], str],
) -> tuple[str, str, str] | None:
    """Return ``(org_key, full_name, abbreviation)`` for a sole group author with a verified abbreviation."""
    creators, _role = primary_creators_fn(card)
    if len(creators) != 1 or card.has_et_al:
        return None
    sole = creators[0]
    abbr = verified_group_abbreviation_fn(sole)
    if not abbr:
        return None
    full_name = group_in_text_name_fn(sole)
    if not full_name:
        return None
    return (fold_sort_text(full_name), full_name, abbr)


def compute_lead_initial_disambiguation(
    cards: Sequence[SourceCard],
    *,
    lead_author_fn: Callable[[SourceCard], tuple[str, str] | None],
) -> frozenset[str]:
    """Identify source IDs whose lead authors share a surname with different initials."""
    by_surname: dict[str, dict[str, list[str]]] = {}
    for card in cards:
        info = lead_author_fn(card)
        if info is None:
            continue
        sur, inits = info
        by_surname.setdefault(sur, {}).setdefault(inits, []).append(card.source_id)

    flagged: set[str] = set()
    for initials_map in by_surname.values():
        if len(initials_map) >= 2:
            for sids in initials_map.values():
                flagged.update(sids)
    return frozenset(flagged)


def render_bibliography_entries(
    plan: DocumentCitationPlan,
    *,
    style: Mapping[str, Any],
    format_reference_styled_fn: Callable[..., StyledText],
    format_in_text_date_fn: Callable[..., str],
) -> tuple[ReferenceEntry, ...]:
    """Render ordered bibliography entries for ``plan`` using style-specific formatters."""
    missing_year = str(style.get("missing_year", "n.d."))
    entries: list[ReferenceEntry] = []
    for sid in plan.bibliography_order:
        card = plan.cards.get(sid)
        if card is None:
            continue
        year_suffix = plan.year_suffixes.get(sid, "")
        styled = format_reference_styled_fn(card, year_suffix=year_suffix, style=style)
        year_display = format_in_text_date_fn(
            card,
            year_suffix=year_suffix,
            missing_year=missing_year,
        )
        entries.append(
            ReferenceEntry(
                source_id=sid,
                text=styled.text,
                runs=styled.runs,
                year_display=year_display,
            )
        )
    return tuple(entries)
