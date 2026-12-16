"""UK Cite Them Right Harvard referencing style plugin for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from camp_cite.model import (
    BibliographyLayout,
    CitationCluster,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    StyleCapabilities,
    StyleMetadata,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.pages import format_locator
from camp_cite.styles.base import BaseStylePlugin
from camp_cite.styles.harvard_ctr._authors import (
    PARTICLES,
    accepted_author_variants,
    author_identity_key,
    cite_name,
    clean_str,
    clean_text,
    format_harvard_author,
    format_natural_initials_list,
    given_initials,
    is_anonymous_periodical,
    join_authors,
    lead_surname,
    line_covers_cite,
    line_names_surname,
    normalize_author,
    parse_authors,
    reference_sort_key,
    sort_name,
    structured_author_text,
)
from camp_cite.styles.harvard_ctr._format import (
    StyledLine,
    article_label,
    doi_label,
    edition_label,
    format_reference,
    format_reference_styled,
    issue_label,
    italicize_et_al_runs,
    needs_accessed_date,
    split_chapter_container,
    volume_label,
)
from camp_cite.styles.harvard_ctr._parse import (
    parse_citations as _parse_harvard_citations,
)
from camp_cite.styles.harvard_ctr._parse import (
    parse_references as _parse_harvard_references,
)
from camp_cite.styles.harvard_ctr._runs import (
    mark_span,
    runs_for_saved_line,
    style_reference_line,
)
from camp_cite.styles.harvard_ctr._style import load_style
from camp_cite.styles.harvard_ctr.source_adapter import (
    mapping_to_source_card,
    source_card_to_mapping,
)

__all__ = [
    "PARTICLES",
    "HarvardCtrPlugin",
    "StyledLine",
    "accepted_author_variants",
    "article_label",
    "author_identity_key",
    "cite_name",
    "clean_str",
    "clean_text",
    "compute_year_letters",
    "doi_label",
    "edition_label",
    "format_harvard_author",
    "format_natural_initials_list",
    "format_reference",
    "format_reference_styled",
    "given_initials",
    "is_anonymous_periodical",
    "issue_label",
    "italicize_et_al_runs",
    "join_authors",
    "lead_surname",
    "line_covers_cite",
    "line_names_surname",
    "load_style",
    "mapping_to_source_card",
    "mark_span",
    "needs_accessed_date",
    "normalize_author",
    "parse_authors",
    "reference_sort_key",
    "runs_for_saved_line",
    "sort_name",
    "source_card_to_mapping",
    "split_chapter_container",
    "structured_author_text",
    "style_reference_line",
    "validate_citation_form",
    "volume_label",
    "with_year_letter",
    "year_sort_key",
]

_YEAR_NUMBER = re.compile(r"(\d{4})")


def validate_citation_form(raw: object) -> Literal["parenthetical", "narrative"]:
    """Validate and normalize a Harvard citation form."""
    value = raw or "parenthetical"
    if value == "parenthetical":
        return "parenthetical"
    if value == "narrative":
        return "narrative"
    raise ValueError("The citation form is not parenthetical or narrative.")


def _base_year(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    return clean_text(source.get("year")) or str(style["missing_year"])


def with_year_letter(year: str, letter: str) -> str:
    """Attach a disambiguation letter (``2020a`` or ``no date a``)."""
    if not letter:
        return year
    if re.fullmatch(r"\d{4}", year):
        return f"{year}{letter}"
    return f"{year} {letter}"


def year_sort_key(year: str) -> tuple[int, str]:
    """Chronological sort key placing undated works after dated years."""
    match = _YEAR_NUMBER.match(year)
    if match:
        return (int(match.group(1)), year)
    return (10**9, year.casefold())


def _letter(index: int) -> str:
    if 0 <= index < 26:
        return chr(ord("a") + index)
    raise ValueError("Too many works share this author and year.")


def compute_year_letters(
    sources: Sequence[tuple[str, Mapping[str, Any]]],
    style: Mapping[str, Any],
) -> dict[str, str]:
    """Compute ``a``/``b``/... year suffixes for sources sharing author identity and year."""
    groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for ident, source in sources:
        if not ident:
            continue
        title = fold_sort_text(clean_text(source.get("title")) or "")
        key = (author_identity_key(source), _base_year(source, style))
        groups.setdefault(key, []).append((title, ident))
    letters: dict[str, str] = {}
    for rows in groups.values():
        seen: list[str] = []
        for _title, ident in sorted(rows):
            if ident not in seen:
                seen.append(ident)
        if len(seen) < 2:
            continue
        for index, ident in enumerate(seen):
            letters[ident] = _letter(index)
    return letters


class HarvardCtrPlugin(BaseStylePlugin):
    """Two-pass UK Cite Them Right Harvard referencing plugin."""

    def __init__(self, style: Mapping[str, Any] | None = None) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        self._metadata = StyleMetadata(
            style_id="harvard_ctr",
            display_name="Harvard (Cite Them Right, UK)",
            family="author_date",
            aliases=(
                "harvard",
                "harvard_ctr",
                "cite_them_right",
                "harvard-ctr",
                "cite-them-right",
                "harvard (cite them right, uk)",
                "cite them right harvard",
            ),
            default_heading="References",
            bibliography_layout=BibliographyLayout(
                heading_alignment="left",
                heading_bold=True,
                line_spacing=1.5,
                page_break_before=False,
                hanging_indent_inches=0.5,
                space_after_pt=6.0,
            ),
            capabilities=StyleCapabilities(
                supports_parse=True,
                supports_check=False,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=False,
            ),
            edition=str(self._style.get("edition", "")),
            source=str(self._style.get("source", "")),
        )

    @property
    def metadata(self) -> StyleMetadata:
        return self._metadata

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        card_map: dict[str, SourceCard] = {}
        mapping_by_id: dict[str, dict[str, Any]] = {}
        for card in cards:
            if not card.source_id or card.source_id in card_map:
                continue
            card_map[card.source_id] = card
            mapping_by_id[card.source_id] = source_card_to_mapping(card)

        if clusters:
            cited_ids: list[str] = []
            seen: set[str] = set()
            for cluster in sorted(clusters, key=lambda c: c.position_index):
                for item in cluster.items:
                    if item.source_id not in card_map:
                        raise ValueError(f"{item.source_id} is not in the list.")
                    if item.source_id not in seen:
                        seen.add(item.source_id)
                        cited_ids.append(item.source_id)
        else:
            cited_ids = list(card_map.keys())

        chosen_pairs = [(sid, mapping_by_id[sid]) for sid in cited_ids]
        letters = compute_year_letters(chosen_pairs, self._style)
        ordered_pairs = sorted(
            chosen_pairs,
            key=lambda pair: (
                reference_sort_key(pair[1], self._style),
                year_sort_key(_base_year(pair[1], self._style)),
                fold_sort_text(clean_text(pair[1].get("title")) or ""),
                pair[0],
            ),
        )
        return DocumentCitationPlan(
            style_id=self._metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(sid for sid, _src in ordered_pairs),
            year_suffixes=letters,
            extra={"mappings": mapping_by_id},
        )

    def plan_subset(
        self,
        plan: DocumentCitationPlan,
        source_ids: Sequence[str],
    ) -> DocumentCitationPlan:
        """Build a bibliography sub-plan for ``source_ids`` preserving ``plan.year_suffixes``."""
        cached_mappings = plan.extra.get("mappings")
        mapping_by_id = cached_mappings if isinstance(cached_mappings, Mapping) else {}
        chosen_pairs: list[tuple[str, Mapping[str, Any]]] = []
        seen: set[str] = set()
        for sid in source_ids:
            if not sid or sid in seen:
                continue
            card = plan.cards.get(sid)
            if card is None:
                raise ValueError(f"{sid} is not in the list.")
            seen.add(sid)
            mapping = mapping_by_id.get(sid)
            chosen_pairs.append(
                (sid, mapping if isinstance(mapping, Mapping) else source_card_to_mapping(card))
            )
        ordered_pairs = sorted(
            chosen_pairs,
            key=lambda pair: (
                reference_sort_key(pair[1], self._style),
                year_sort_key(_base_year(pair[1], self._style)),
                fold_sort_text(clean_text(pair[1].get("title")) or ""),
                pair[0],
            ),
        )
        return DocumentCitationPlan(
            style_id=plan.style_id,
            cards=plan.cards,
            bibliography_order=tuple(sid for sid, _src in ordered_pairs),
            year_suffixes=plan.year_suffixes,
            extra=plan.extra,
        )

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        form = validate_citation_form(cluster.form)
        if not cluster.items:
            return RenderedCitation(inline_runs=())

        cached_mappings = plan.extra.get("mappings")
        mapping_by_id = cached_mappings if isinstance(cached_mappings, Mapping) else {}
        rendered_rows: list[tuple[int, str, str, str, str, str, str, str | None, str | None]] = []
        for idx, item in enumerate(cluster.items):
            card = plan.cards.get(item.source_id)
            if card is None:
                raise ValueError(f"{item.source_id} is not in the list.")
            raw_mapping = mapping_by_id.get(item.source_id)
            mapping = (
                raw_mapping if isinstance(raw_mapping, Mapping) else source_card_to_mapping(card)
            )
            c_name = cite_name(mapping, self._style)
            s_name = sort_name(mapping)
            year = with_year_letter(
                _base_year(mapping, self._style),
                plan.year_suffixes.get(item.source_id, ""),
            )
            loc = format_locator(
                item.locator,
                page_single=str(self._style["page_single"]),
                page_range=str(self._style["page_range"]),
            )
            prim_author = item.secondary_of.author.strip() if item.secondary_of else None
            prim_year = item.secondary_of.year.strip() if item.secondary_of else None
            rendered_rows.append(
                (
                    idx,
                    c_name,
                    s_name,
                    year,
                    loc,
                    item.prefix.strip(),
                    item.suffix.strip(),
                    prim_author or None,
                    prim_year or None,
                )
            )

        if len(rendered_rows) > 1:
            rendered_rows.sort(
                key=lambda row: (
                    year_sort_key(row[8] or row[3]),
                    fold_sort_text(row[7] or row[2]),
                    row[0],
                )
            )

        def _append_suffix(base: str, suffix: str) -> str:
            if not suffix:
                return base
            sep_s = "" if suffix[0] in ",;:" else ", "
            return f"{base}{sep_s}{suffix}"

        def _inside_text(
            name: str,
            year: str,
            loc: str,
            prefix: str,
            suffix: str,
            prim_author: str | None,
            prim_year: str | None,
            *,
            suppress_author: bool,
        ) -> str:
            if suppress_author and not prim_author:
                core = f"{year}, {loc}" if loc else year
            else:
                core = f"{name}, {year}" if name else year
                if loc:
                    core = f"{core}, {loc}"
            if prim_author:
                if prim_year:
                    core = f"{prim_author}, {prim_year}, cited in {core}"
                else:
                    core = f"{prim_author}, cited in {core}"
            if prefix:
                core = f"{prefix} {core}"
            return _append_suffix(core, suffix)

        if len(rendered_rows) == 1:
            _idx, name, _sname, year, loc, prefix, suffix, prim_author, prim_year = rendered_rows[0]
            if form == "narrative" and not cluster.suppress_author and prim_author:
                sec_core = f"{name}, {year}" if name else year
                if loc:
                    sec_core = f"{sec_core}, {loc}"
                inner = f"{prim_year}, cited in {sec_core}" if prim_year else f"cited in {sec_core}"
                if prefix:
                    inner = f"{prefix} {inner}"
                inner = _append_suffix(inner, suffix)
                text = f"{prim_author} ({inner})"
            elif form == "narrative" and not cluster.suppress_author and name:
                inner = f"{year}, {loc}" if loc else year
                if prefix:
                    inner = f"{prefix} {inner}"
                inner = _append_suffix(inner, suffix)
                text = f"{name} ({inner})"
            else:
                inside = _inside_text(
                    name,
                    year,
                    loc,
                    prefix,
                    suffix,
                    prim_author,
                    prim_year,
                    suppress_author=cluster.suppress_author,
                )
                text = f"({inside})"
        else:
            insides = [
                _inside_text(
                    row[1],
                    row[3],
                    row[4],
                    row[5],
                    row[6],
                    row[7],
                    row[8],
                    suppress_author=cluster.suppress_author,
                )
                for row in rendered_rows
            ]
            text = "(" + str(self._style["citation_separator"]).join(insides) + ")"

        runs = italicize_et_al_runs((TextRun(text),))
        return RenderedCitation(
            inline_runs=runs,
            note_runs=(),
            placement="inline",
            replaces_sentence_author=False,
        )

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        cached_mappings = plan.extra.get("mappings")
        mapping_by_id = cached_mappings if isinstance(cached_mappings, Mapping) else {}
        entries: list[ReferenceEntry] = []
        for sid in plan.bibliography_order:
            card = plan.cards.get(sid)
            if card is None:
                continue
            raw_mapping = mapping_by_id.get(sid)
            mapping = (
                raw_mapping if isinstance(raw_mapping, Mapping) else source_card_to_mapping(card)
            )
            year_display = with_year_letter(
                _base_year(mapping, self._style),
                plan.year_suffixes.get(sid, ""),
            )
            styled = format_reference_styled(
                mapping,
                year_override=year_display,
                style=self._style,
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

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_harvard_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_harvard_references(text)
