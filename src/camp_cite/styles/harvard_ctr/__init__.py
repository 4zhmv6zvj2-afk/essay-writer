"""UK Cite Them Right Harvard referencing style plugin for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any, Literal

from camp_cite.model import (
    BibliographyLayout,
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    ParseCandidate,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
    SourceType,
    StyleCapabilities,
    StyleMetadata,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.pages import format_locator
from camp_cite.styles.base import (
    BaseStylePlugin,
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_ctr._audit import (
    check_ctr_in_text_citation,
    check_ctr_missing_fields,
    check_ctr_reference_entry,
    ctr_reference_sort_author_key,
    ctr_reference_sort_key,
    is_ctr_reference_italic_exempt,
    is_ctr_title_led_without_author,
    score_ctr_style_detection,
)
from camp_cite.styles.harvard_ctr._authors import (
    PARTICLES,
    accepted_author_variants,
    author_identity_key,
    cite_author_slots,
    cite_name,
    clean_str,
    clean_text,
    format_cite_slots,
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
from camp_cite.styles.harvard_ctr._common import (
    extract_embedded_year,
    merge_runs,
    resolve_mapping_source_type,
)
from camp_cite.styles.harvard_ctr._extended import ctr_in_text_name_and_year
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
_ONGOING_YEAR_RE = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(present|ongoing)$",
    re.IGNORECASE,
)


def validate_citation_form(raw: object) -> Literal["parenthetical", "narrative"]:
    """Validate and normalize a Harvard citation form."""
    value = raw or "parenthetical"
    if value == "parenthetical":
        return "parenthetical"
    if value == "narrative":
        return "narrative"
    raise ValueError("The citation form is not parenthetical or narrative.")


def _base_year(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    yr = clean_text(source.get("year"))
    if yr:
        ongoing = _ONGOING_YEAR_RE.fullmatch(yr)
        if ongoing is not None:
            prefix = "ca. " if yr.casefold().startswith("ca.") else ""
            return f"{prefix}{int(ongoing.group(1))}\u2013{ongoing.group(2).lower()}"
        return yr
    raw_pub = clean_text(source.get("published_date")) or clean_text(source.get("date"))
    if raw_pub:
        ongoing_pub = _ONGOING_YEAR_RE.fullmatch(raw_pub)
        if ongoing_pub is not None:
            prefix = "ca. " if raw_pub.casefold().startswith("ca.") else ""
            return f"{prefix}{int(ongoing_pub.group(1))}\u2013{ongoing_pub.group(2).lower()}"
    stype = resolve_mapping_source_type(source)
    if stype in {SourceType.CASE_LAW, SourceType.LEGISLATION}:
        embedded = extract_embedded_year(
            clean_str(source.get("legal_citation"))
        ) or extract_embedded_year(clean_str(source.get("title")))
        if embedded:
            return embedded
    conf_date = source.get("conference_date")
    if isinstance(conf_date, Mapping) and isinstance(conf_date.get("year"), int):
        return str(conf_date["year"])
    if isinstance(conf_date, str):
        m = _YEAR_NUMBER.search(conf_date)
        if m is not None:
            return m.group(1)
    return str(style["missing_year"])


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


def _compute_harvard_disambiguation(
    ordered_pairs: Sequence[tuple[str, Mapping[str, Any]]],
    style: Mapping[str, Any],
) -> tuple[dict[str, str], frozenset[str], dict[str, str]]:
    """Compute Cite Them Right in-text initial, name-expansion, and year-suffix disambiguation.

    Follows ``harvard-cite-them-right.csl`` (``disambiguate-add-givenname="true"``,
    ``disambiguate-add-names="true"``, ``disambiguate-add-year-suffix="true"``) so distinct
    same-year works never emit identical colliding in-text citations.
    """
    et_al_from = int(style.get("et_al_from", 4))
    base_names: dict[str, str] = {}
    base_years: dict[str, str] = {}
    slots_by_id: dict[str, tuple[tuple[str, str], ...]] = {}
    et_al_by_id: dict[str, bool] = {}
    shown_by_id: dict[str, int] = {}
    initial_shown_by_id: dict[str, int] = {}
    init_pos_by_id: dict[str, set[int]] = {}
    ident_by_id: dict[str, str] = {}

    for sid, source in ordered_pairs:
        base_names[sid] = cite_name(source, style)
        base_years[sid] = _base_year(source, style)
        slots, has_et_al = cite_author_slots(source, style)
        slots_by_id[sid] = slots
        et_al_by_id[sid] = has_et_al
        init_shown = 1 if (slots and (has_et_al or len(slots) >= et_al_from)) else len(slots)
        shown_by_id[sid] = init_shown
        initial_shown_by_id[sid] = init_shown
        init_pos_by_id[sid] = set()
        ident_by_id[sid] = author_identity_key(source)

    def _rendered_name(sid: str) -> str:
        slots = slots_by_id[sid]
        if not slots or (not init_pos_by_id[sid] and shown_by_id[sid] == initial_shown_by_id[sid]):
            return base_names[sid]
        return format_cite_slots(
            slots,
            shown_count=shown_by_id[sid],
            initial_positions=init_pos_by_id[sid],
            has_et_al=et_al_by_id[sid],
            style=style,
        )

    def _apply_initial_disambiguation(group: Sequence[str]) -> bool:
        """Add initials at any visible author slot where surnames collide with distinct initials."""
        changed = False
        max_shown = max((shown_by_id[sid] for sid in group), default=0)
        for pos in range(max_shown):
            inits_seen = {
                fold_sort_text(slots_by_id[sid][pos][1])
                for sid in group
                if pos < shown_by_id[sid] and pos < len(slots_by_id[sid])
            }
            if len(inits_seen) >= 2 and any(inits_seen):
                for sid in group:
                    if (
                        pos < shown_by_id[sid]
                        and pos < len(slots_by_id[sid])
                        and slots_by_id[sid][pos][1]
                        and pos not in init_pos_by_id[sid]
                    ):
                        init_pos_by_id[sid].add(pos)
                        changed = True
        return changed

    # Resolve colliding (rendered_name, base_year) groups via initials (disambiguate-add-givenname).
    # Per docs/referencing-harvard.md, 4+ authors always keep "First et al." and disambiguate
    # residual collisions via year suffixes (2022a / 2022b) below.
    ordered_ids = [sid for sid, _src in ordered_pairs]
    buckets: dict[tuple[str, str], list[str]] = {}
    for sid in ordered_ids:
        buckets.setdefault((fold_sort_text(_rendered_name(sid)), base_years[sid]), []).append(sid)
    for group in buckets.values():
        if len(group) < 2:
            continue
        if len({ident_by_id[sid] for sid in group}) < 2:
            continue
        _apply_initial_disambiguation(group)

    # Final pass: assign a/b/... suffixes to any still-colliding (rendered_name, base_year) groups.
    final_buckets: dict[tuple[str, str], list[str]] = {}
    cite_overrides: dict[str, str] = {}
    initial_ids: set[str] = set()
    for sid in ordered_ids:
        rendered = _rendered_name(sid)
        if rendered != base_names[sid]:
            cite_overrides[sid] = rendered
        if init_pos_by_id[sid]:
            initial_ids.add(sid)
        final_buckets.setdefault((fold_sort_text(rendered), base_years[sid]), []).append(sid)

    letters: dict[str, str] = {}
    for sids in final_buckets.values():
        if len(sids) < 2:
            continue
        for idx, sid in enumerate(sids):
            letters[sid] = _letter(idx)

    return cite_overrides, frozenset(initial_ids), letters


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
                supports_convert=True,
                supports_secondary_citations=True,
                supports_disambiguation_letters=True,
                supports_group_abbreviations=False,
                supports_original_date=False,
                supports_elided_authors=False,
                in_text_et_al_from=int(self._style.get("et_al_from", 4)),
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
        ordered_pairs = sorted(
            chosen_pairs,
            key=lambda pair: (
                reference_sort_key(pair[1], self._style),
                year_sort_key(_base_year(pair[1], self._style)),
                fold_sort_text(clean_text(pair[1].get("title")) or ""),
                pair[0],
            ),
        )
        cite_overrides, initial_ids, letters = _compute_harvard_disambiguation(
            ordered_pairs, self._style
        )
        return DocumentCitationPlan(
            style_id=self._metadata.style_id,
            cards=card_map,
            bibliography_order=tuple(sid for sid, _src in ordered_pairs),
            year_suffixes=letters,
            author_initial_disambiguation=initial_ids,
            extra={
                "mappings": mapping_by_id,
                "cite_name_overrides": MappingProxyType(cite_overrides),
            },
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
            author_initial_disambiguation=plan.author_initial_disambiguation,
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
        cached_overrides = plan.extra.get("cite_name_overrides")
        cite_overrides = cached_overrides if isinstance(cached_overrides, Mapping) else {}
        rendered_rows: list[
            tuple[
                int,
                str,
                tuple[TextRun, ...],
                str,
                str,
                str,
                str,
                str,
                str,
                str | None,
                str | None,
            ]
        ] = []
        for idx, item in enumerate(cluster.items):
            card = plan.cards.get(item.source_id)
            if card is None:
                raise ValueError(f"{item.source_id} is not in the list.")
            raw_mapping = mapping_by_id.get(item.source_id)
            mapping = (
                raw_mapping if isinstance(raw_mapping, Mapping) else source_card_to_mapping(card)
            )
            override_name = cite_overrides.get(item.source_id)
            c_name = (
                override_name
                if isinstance(override_name, str) and override_name
                else cite_name(mapping, self._style)
            )
            s_name = sort_name(mapping)
            raw_year = with_year_letter(
                _base_year(mapping, self._style),
                plan.year_suffixes.get(item.source_id, ""),
            )
            name_runs, year = ctr_in_text_name_and_year(
                mapping,
                base_name=c_name,
                year=raw_year,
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
                    name_runs,
                    s_name,
                    year,
                    raw_year,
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
                    year_sort_key(row[10] or row[5]),
                    fold_sort_text(row[9] or row[3]),
                    fold_sort_text(row[1]),
                    row[0],
                )
            )

        def _append_suffix_run(out: list[TextRun], suffix: str) -> None:
            if not suffix:
                return
            sep_s = "" if suffix[0] in ",;:" else ", "
            out.append(TextRun(f"{sep_s}{suffix}"))

        def _inside_runs(
            name_runs: tuple[TextRun, ...],
            year: str,
            loc: str,
            prefix: str,
            suffix: str,
            prim_author: str | None,
            prim_year: str | None,
            *,
            suppress_author: bool,
        ) -> list[TextRun]:
            out: list[TextRun] = []
            if prefix:
                out.append(TextRun(f"{prefix} "))
            if prim_author:
                if prim_year:
                    out.append(TextRun(f"{prim_author}, {prim_year}, cited in "))
                else:
                    out.append(TextRun(f"{prim_author}, cited in "))
            if suppress_author and not prim_author:
                core = f"{year}, {loc}" if (year and loc) else (year or loc)
                if core:
                    out.append(TextRun(core))
            else:
                if name_runs:
                    out.extend(name_runs)
                    if year:
                        out.append(TextRun(f", {year}"))
                elif year:
                    out.append(TextRun(year))
                if loc:
                    if out and not out[-1].text.endswith(" "):
                        out.append(TextRun(f", {loc}"))
                    else:
                        out.append(TextRun(loc))
            _append_suffix_run(out, suffix)
            return out

        final_runs: list[TextRun] = []
        if len(rendered_rows) == 1:
            (
                _idx,
                _name,
                name_runs,
                _sname,
                year,
                _sort_year,
                loc,
                prefix,
                suffix,
                prim_author,
                prim_year,
            ) = rendered_rows[0]
            if form == "narrative" and not cluster.suppress_author and prim_author:
                final_runs.append(TextRun(f"{prim_author} ("))
                if prefix:
                    final_runs.append(TextRun(f"{prefix} "))
                if prim_year:
                    final_runs.append(TextRun(f"{prim_year}, cited in "))
                else:
                    final_runs.append(TextRun("cited in "))
                if name_runs:
                    final_runs.extend(name_runs)
                    if year:
                        final_runs.append(TextRun(f", {year}"))
                elif year:
                    final_runs.append(TextRun(year))
                if loc:
                    final_runs.append(TextRun(f", {loc}"))
                _append_suffix_run(final_runs, suffix)
                final_runs.append(TextRun(")"))
            elif form == "narrative" and not cluster.suppress_author and name_runs:
                final_runs.extend(name_runs)
                inner_parts: list[str] = []
                if prefix:
                    inner_parts.append(prefix)
                core_piece = f"{year}, {loc}" if (year and loc) else (year or loc)
                if core_piece:
                    inner_parts.append(core_piece)
                inner_text = " ".join(inner_parts)
                if suffix:
                    if inner_text:
                        sep_s = "" if suffix[0] in ",;:" else ", "
                        inner_text = f"{inner_text}{sep_s}{suffix}"
                    else:
                        inner_text = suffix
                if inner_text:
                    final_runs.append(TextRun(f" ({inner_text})"))
            else:
                final_runs.append(TextRun("("))
                final_runs.extend(
                    _inside_runs(
                        name_runs,
                        year,
                        loc,
                        prefix,
                        suffix,
                        prim_author,
                        prim_year,
                        suppress_author=cluster.suppress_author,
                    )
                )
                final_runs.append(TextRun(")"))
        else:
            sep_str = str(self._style["citation_separator"])
            final_runs.append(TextRun("("))
            for r_idx, row in enumerate(rendered_rows):
                if r_idx > 0:
                    final_runs.append(TextRun(sep_str))
                final_runs.extend(
                    _inside_runs(
                        row[2],
                        row[4],
                        row[6],
                        row[7],
                        row[8],
                        row[9],
                        row[10],
                        suppress_author=cluster.suppress_author,
                    )
                )
            final_runs.append(TextRun(")"))

        runs = merge_runs(italicize_et_al_runs(final_runs))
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

    def _is_title_led_without_author(self, card: SourceCard) -> bool:
        return is_ctr_title_led_without_author(card)

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        missing, notes = super().check_missing_fields(
            card,
            was_bare_offline=was_bare_offline,
            ignore_explicit_no_date=ignore_explicit_no_date,
        )
        return check_ctr_missing_fields(card, missing, notes)

    def reference_sort_author_key(self, author_slot: str) -> tuple[Any, ...]:
        return ctr_reference_sort_author_key(author_slot)

    def reference_sort_key(self, ref: ParsedReferenceInfo) -> tuple[Any, ...]:
        return ctr_reference_sort_key(ref)

    def check_in_text_citation(
        self,
        citation: ExtractedCitationInfo,
        *,
        context: InTextCheckContext,
    ) -> tuple[CheckIssue, ...]:
        return check_ctr_in_text_citation(citation, context=context)

    def is_reference_italic_exempt(self, ref: ParsedReferenceInfo) -> bool:
        return is_ctr_reference_italic_exempt(ref)

    def check_reference_entry(
        self,
        ref: ParsedReferenceInfo,
        *,
        from_docx: bool = False,
    ) -> tuple[CheckIssue, ...]:
        del from_docx
        return check_ctr_reference_entry(ref)

    def score_style_detection(self, signals: StyleDetectionSignals) -> StyleDetectionScore:
        return score_ctr_style_detection(signals)

    def parse_citations(self, text: str) -> tuple[ParseCandidate, ...]:
        return _parse_harvard_citations(text)

    def parse_references(self, text: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
        return _parse_harvard_references(text)
