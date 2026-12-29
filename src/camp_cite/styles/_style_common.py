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
    BibliographyLayout,
    CitationCluster,
    CitationItem,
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
from camp_cite.styles._shared_helpers import clean_str as _clean_str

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

    def space_if_needed(self) -> None:
        if self._runs and not self.text.endswith(" "):
            self.append(" ")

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


def collect_cited_cards(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster],
    *,
    on_item: Callable[[CitationCluster, CitationItem, SourceCard], None] | None = None,
) -> tuple[dict[str, SourceCard], list[str]]:
    """Index unique ``cards`` by ``source_id`` and return ``(card_map, cited_ids)``."""
    card_map: dict[str, SourceCard] = {}
    for card in cards:
        if not card.source_id or card.source_id in card_map:
            continue
        card_map[card.source_id] = card

    if not clusters:
        return (card_map, list(card_map.keys()))

    cited_ids: list[str] = []
    seen: set[str] = set()
    for cluster in sorted(clusters, key=lambda c: c.position_index):
        for item in cluster.items:
            if item.source_id not in card_map:
                clean_id = " ".join(strip_control_and_bidi(item.source_id).split())
                raise ValueError(f"{clean_id} is not in the list.")
            if item.source_id not in seen:
                seen.add(item.source_id)
                cited_ids.append(item.source_id)
            if on_item is not None:
                on_item(cluster, item, card_map[item.source_id])
    return (card_map, cited_ids)


def assign_year_suffixes(
    ordered_cards: Sequence[SourceCard],
    *,
    collision_key_fn: Callable[[SourceCard], tuple[str, str]],
) -> dict[str, str]:
    """Assign ``a``/``b``/... suffixes in bibliography order when in-text citations collide."""
    groups: dict[tuple[str, str], list[str]] = {}
    for card in ordered_cards:
        groups.setdefault(collision_key_fn(card), []).append(card.source_id)

    suffixes: dict[str, str] = {}
    for sids in groups.values():
        if len(sids) < 2:
            continue
        for idx, sid in enumerate(sids):
            suffixes[sid] = year_suffix_letter(idx)
    return suffixes


def build_bibliography_layout(
    style: Mapping[str, Any],
    *,
    default_heading_centered: bool,
    default_line_spacing: float,
    default_page_break_before: bool,
    default_space_after_pt: float,
) -> tuple[str, BibliographyLayout]:
    """Build ``(default_heading, BibliographyLayout)`` from style JSON configuration."""
    layout_cfg = style.get("bibliography_layout")
    layout = layout_cfg if isinstance(layout_cfg, Mapping) else {}
    heading_alignment: Literal["left", "center", "right"] = (
        "center" if layout.get("heading_centered", default_heading_centered) else "left"
    )
    return (
        str(layout.get("heading", "References")),
        BibliographyLayout(
            heading_alignment=heading_alignment,
            heading_bold=bool(layout.get("heading_bold", True)),
            line_spacing=float(layout.get("line_spacing", default_line_spacing)),
            page_break_before=bool(layout.get("page_break_before", default_page_break_before)),
            hanging_indent_inches=float(layout.get("hanging_indent_inches", 0.5)),
            space_after_pt=float(layout.get("space_after_pt", default_space_after_pt)),
        ),
    )


def compute_card_year_suffixes(
    ordered_cards: Sequence[SourceCard],
    *,
    missing_year: str,
    primary_creators_fn: Callable[[SourceCard], tuple[tuple[Contributor, ...], str]],
    verified_group_abbreviation_fn: Callable[[Contributor], str],
    group_in_text_name_fn: Callable[[Contributor], str],
    render_creators_fn: Callable[[SourceCard, tuple[Contributor, ...]], str],
    is_legal_source_fn: Callable[[SourceCard], bool],
    format_legal_runs_fn: Callable[[SourceCard], tuple[tuple[TextRun, ...], str]],
    format_anonymous_title_fn: Callable[[SourceCard], tuple[tuple[TextRun, ...], bool]],
    format_in_text_date_fn: Callable[..., str],
    separate_sole_org_key: bool = False,
) -> dict[str, str]:
    """Assign ``a``/``b``/... suffixes in bibliography order when rendered in-text citations collide."""

    def _collision_key(card: SourceCard) -> tuple[str, str]:
        org_info = sole_group_org_key(
            card,
            primary_creators_fn=primary_creators_fn,
            verified_group_abbreviation_fn=verified_group_abbreviation_fn,
            group_in_text_name_fn=group_in_text_name_fn,
        )
        if org_info is not None:
            creator_key = f"org:{org_info[0]}"
        else:
            creators, _role = primary_creators_fn(card)
            if (
                separate_sole_org_key
                and len(creators) == 1
                and not card.has_et_al
                and creators[0].is_organisation
            ):
                creator_key = f"org:{fold_sort_text(group_in_text_name_fn(creators[0]))}"
            elif creators:
                creator_key = f"a:{fold_sort_text(render_creators_fn(card, creators))}"
            elif is_legal_source_fn(card):
                _runs, legal_key = format_legal_runs_fn(card)
                creator_key = f"l:{fold_sort_text(legal_key)}"
            else:
                runs, is_quoted = format_anonymous_title_fn(card)
                title_txt = fold_sort_text("".join(r.text for r in runs))
                creator_key = ("q:" if is_quoted else "i:") + title_txt
        date_key = format_in_text_date_fn(card, year_suffix="", missing_year=missing_year)
        return (creator_key, date_key)

    return assign_year_suffixes(ordered_cards, collision_key_fn=_collision_key)
