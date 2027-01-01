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
    DocumentLayout,
    FieldProvenance,
    HeadingAlignment,
    PaperSize,
    SourceCard,
    SourceType,
    TableStyle,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._shared_helpers import clean_str as _clean_str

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


_DEFAULT_DOCUMENT_LAYOUT: Final[DocumentLayout] = DocumentLayout()


def _heading_alignment(raw: object, fallback: HeadingAlignment) -> HeadingAlignment:
    align = raw.strip().casefold() if isinstance(raw, str) else ""
    if align == "center":
        return "center"
    if align == "right":
        return "right"
    if align == "left":
        return "left"
    return fallback


def build_document_layout(
    style: Mapping[str, Any],
    *,
    default: DocumentLayout = _DEFAULT_DOCUMENT_LAYOUT,
) -> DocumentLayout:
    """Build ``DocumentLayout`` from style JSON configuration with typed fallbacks."""
    raw_cfg = style.get("document_layout")
    cfg = raw_cfg if isinstance(raw_cfg, Mapping) else {}
    raw_paper = str(cfg.get("paper_size", default.paper_size)).strip().casefold()
    paper_size: PaperSize = "letter" if raw_paper == "letter" else "a4"
    raw_table = str(cfg.get("table_style", default.table_style)).strip().casefold()
    table_style: TableStyle = "grid" if raw_table == "grid" else "academic_rules"
    raw_font = cfg.get("font_name")
    font_name = (
        raw_font.strip() if isinstance(raw_font, str) and raw_font.strip() else default.font_name
    )

    raw_sizes = cfg.get("heading_sizes_pt")
    if (
        isinstance(raw_sizes, Sequence)
        and not isinstance(raw_sizes, (str, bytes))
        and len(raw_sizes) >= 3
    ):
        heading_sizes_pt = (int(raw_sizes[0]), int(raw_sizes[1]), int(raw_sizes[2]))
    else:
        heading_sizes_pt = default.heading_sizes_pt

    raw_aligns = cfg.get("heading_alignments")
    if (
        isinstance(raw_aligns, Sequence)
        and not isinstance(raw_aligns, (str, bytes))
        and len(raw_aligns) >= 3
    ):
        heading_alignments = (
            _heading_alignment(raw_aligns[0], default.heading_alignments[0]),
            _heading_alignment(raw_aligns[1], default.heading_alignments[1]),
            _heading_alignment(raw_aligns[2], default.heading_alignments[2]),
        )
    else:
        heading_alignments = default.heading_alignments

    raw_italics = cfg.get("heading_italics")
    if (
        isinstance(raw_italics, Sequence)
        and not isinstance(raw_italics, (str, bytes))
        and len(raw_italics) >= 3
    ):
        heading_italics = (bool(raw_italics[0]), bool(raw_italics[1]), bool(raw_italics[2]))
    else:
        heading_italics = default.heading_italics

    return DocumentLayout(
        paper_size=paper_size,
        margin_cm=float(cfg.get("margin_cm", default.margin_cm)),
        line_spacing=float(cfg.get("line_spacing", default.line_spacing)),
        font_name=font_name,
        body_pt=int(cfg.get("body_pt", default.body_pt)),
        heading_sizes_pt=heading_sizes_pt,
        heading_alignments=heading_alignments,
        heading_italics=heading_italics,
        table_style=table_style,
    )
