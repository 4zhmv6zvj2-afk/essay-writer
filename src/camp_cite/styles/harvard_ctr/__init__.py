"""UK Cite Them Right Harvard referencing style plugin for Camp Cite."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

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
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._field_common import EN_DASH, normalize_ongoing_year_str
from camp_cite.styles._style_common import (
    collect_cited_cards,
    year_suffix_letter,
)
from camp_cite.styles._style_common import (
    validate_citation_form as validate_citation_form,
)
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
    accepted_author_variants,
    author_identity_key,
    cite_author_slots,
    cite_name,
    clean_str,
    clean_text,
    format_cite_slots,
    format_harvard_author,
    given_initials,
    join_authors,
    lead_surname,
    line_covers_cite,
    normalize_author,
    parse_authors,
    reference_sort_key,
    sort_name,
)
from camp_cite.styles.harvard_ctr._common import (
    extract_embedded_year,
    resolve_mapping_source_type,
)
from camp_cite.styles.harvard_ctr._format import (
    StyledLine,
    edition_label,
    format_reference,
    format_reference_styled,
    italicize_et_al_runs,
    split_chapter_container,
)
from camp_cite.styles.harvard_ctr._lean_bridge import (
    CtrBackend,
    attach_shadow_comparison,
    check_missing_fields_lean,
    plan_document_lean,
    render_cluster_lean,
    resolve_ctr_backend,
)
from camp_cite.styles.harvard_ctr._lean_decode import (
    plan_lean_subset,
    render_lean_bibliography,
)
from camp_cite.styles.harvard_ctr._parse import (
    parse_citations as _parse_harvard_citations,
)
from camp_cite.styles.harvard_ctr._parse import (
    parse_references as _parse_harvard_references,
)
from camp_cite.styles.harvard_ctr._python_cluster import render_python_cluster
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
    "HarvardCtrPlugin",
    "StyledLine",
    "accepted_author_variants",
    "author_identity_key",
    "cite_name",
    "clean_str",
    "clean_text",
    "edition_label",
    "format_harvard_author",
    "format_reference",
    "format_reference_styled",
    "given_initials",
    "italicize_et_al_runs",
    "join_authors",
    "lead_surname",
    "line_covers_cite",
    "load_style",
    "mapping_to_source_card",
    "mark_span",
    "normalize_author",
    "parse_authors",
    "reference_sort_key",
    "runs_for_saved_line",
    "sort_name",
    "source_card_to_mapping",
    "split_chapter_container",
    "style_reference_line",
    "validate_citation_form",
    "with_year_letter",
    "year_sort_key",
]

_YEAR_NUMBER = re.compile(r"(\d{4})")


def _base_year(source: Mapping[str, Any], style: Mapping[str, Any]) -> str:
    yr = clean_text(source.get("year"))
    if yr:
        return normalize_ongoing_year_str(yr, dash=EN_DASH) or yr
    raw_pub = clean_text(source.get("published_date")) or clean_text(source.get("date"))
    if raw_pub:
        ongoing_pub = normalize_ongoing_year_str(raw_pub, dash=EN_DASH)
        if ongoing_pub is not None:
            return ongoing_pub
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


def _compute_harvard_disambiguation(
    ordered_pairs: Sequence[tuple[str, Mapping[str, Any]]],
    style: Mapping[str, Any],
) -> tuple[dict[str, str], frozenset[str], dict[str, str]]:
    """Compute Cite Them Right in-text initial and year-suffix disambiguation."""
    et_al_from = int(style.get("et_al_from", 4))
    base_names: dict[str, str] = {}
    base_years: dict[str, str] = {}
    slots_by_id: dict[str, tuple[tuple[str, str], ...]] = {}
    et_al_by_id: dict[str, bool] = {}
    shown_by_id: dict[str, int] = {}
    init_pos_by_id: dict[str, set[int]] = {}
    ident_by_id: dict[str, str] = {}

    for sid, source in ordered_pairs:
        base_names[sid] = cite_name(source, style)
        base_years[sid] = _base_year(source, style)
        slots, has_et_al = cite_author_slots(source, style)
        slots_by_id[sid] = slots
        et_al_by_id[sid] = has_et_al
        shown_by_id[sid] = 1 if (slots and (has_et_al or len(slots) >= et_al_from)) else len(slots)
        init_pos_by_id[sid] = set()
        ident_by_id[sid] = author_identity_key(source)

    def _rendered_name(sid: str) -> str:
        slots = slots_by_id[sid]
        if not slots or not init_pos_by_id[sid]:
            return base_names[sid]
        return format_cite_slots(
            slots,
            shown_count=shown_by_id[sid],
            initial_positions=init_pos_by_id[sid],
            has_et_al=et_al_by_id[sid],
            style=style,
        )

    ordered_ids = [sid for sid, _src in ordered_pairs]
    buckets: dict[tuple[str, str], list[str]] = {}
    for sid in ordered_ids:
        buckets.setdefault((fold_sort_text(base_names[sid]), base_years[sid]), []).append(sid)
    for group in buckets.values():
        if len(group) < 2 or len({ident_by_id[sid] for sid in group}) < 2:
            continue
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
                    ):
                        init_pos_by_id[sid].add(pos)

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
            letters[sid] = year_suffix_letter(idx)

    return cite_overrides, frozenset(initial_ids), letters


class HarvardCtrPlugin(BaseStylePlugin):
    """Two-pass UK Cite Them Right Harvard referencing plugin."""

    def __init__(
        self,
        style: Mapping[str, Any] | None = None,
        *,
        backend: str | None = None,
        list_all_authors_in_refs: bool = True,
        strict_accessed_date: bool = False,
    ) -> None:
        self._style: dict[str, Any] = dict(style) if style is not None else load_style()
        self._backend_override: CtrBackend | None = (
            resolve_ctr_backend(backend) if backend is not None else None
        )
        self._list_all_authors_in_refs = bool(list_all_authors_in_refs)
        self._strict_accessed_date = bool(strict_accessed_date)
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

    def _sort_key_for_pair(self, pair: tuple[str, Mapping[str, Any]]) -> tuple[Any, ...]:
        return (
            reference_sort_key(pair[1], self._style),
            year_sort_key(_base_year(pair[1], self._style)),
            fold_sort_text(clean_text(pair[1].get("title")) or ""),
            pair[0],
        )

    def _active_backend(self) -> CtrBackend:
        return resolve_ctr_backend(self._backend_override)

    def _plan_document_python(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        card_map, cited_ids = collect_cited_cards(cards, clusters)
        mapping_by_id: dict[str, dict[str, Any]] = {
            sid: source_card_to_mapping(card) for sid, card in card_map.items()
        }
        ordered_pairs = sorted(
            ((sid, mapping_by_id[sid]) for sid in cited_ids),
            key=self._sort_key_for_pair,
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

    def plan_document(
        self,
        cards: Sequence[SourceCard],
        clusters: Sequence[CitationCluster] = (),
    ) -> DocumentCitationPlan:
        backend = self._active_backend()
        if backend == "lean":
            return plan_document_lean(
                cards,
                clusters,
                list_all_authors_in_refs=self._list_all_authors_in_refs,
                strict_accessed_date=self._strict_accessed_date,
                style_id=self._metadata.style_id,
            )
        py_plan = self._plan_document_python(cards, clusters)
        if backend == "shadow":
            return attach_shadow_comparison(
                py_plan,
                cards,
                clusters,
                render_py_bib=self._render_python_bibliography,
                render_py_cluster=self._render_python_cluster,
                render_lean_bib=render_lean_bibliography,
                list_all_authors_in_refs=self._list_all_authors_in_refs,
                strict_accessed_date=self._strict_accessed_date,
            )
        return py_plan

    def plan_subset(
        self,
        plan: DocumentCitationPlan,
        source_ids: Sequence[str],
    ) -> DocumentCitationPlan:
        """Build a bibliography sub-plan for ``source_ids`` preserving ``plan.year_suffixes``."""
        if plan.extra.get("lean_backend") == "lean":
            return plan_lean_subset(plan, source_ids)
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
        ordered_pairs = sorted(chosen_pairs, key=self._sort_key_for_pair)
        return DocumentCitationPlan(
            style_id=plan.style_id,
            cards=plan.cards,
            bibliography_order=tuple(sid for sid, _src in ordered_pairs),
            year_suffixes=plan.year_suffixes,
            author_initial_disambiguation=plan.author_initial_disambiguation,
            extra=plan.extra,
        )

    def _render_python_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        return render_python_cluster(
            cluster,
            plan,
            style=self._style,
            base_year_fn=_base_year,
            with_year_letter_fn=with_year_letter,
            year_sort_key_fn=year_sort_key,
        )

    def render_cluster(
        self,
        cluster: CitationCluster,
        plan: DocumentCitationPlan,
    ) -> RenderedCitation:
        if plan.extra.get("lean_backend") == "lean":
            return render_cluster_lean(cluster, plan)
        return self._render_python_cluster(cluster, plan)

    def _render_python_bibliography(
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

    def render_bibliography(
        self,
        plan: DocumentCitationPlan,
    ) -> tuple[ReferenceEntry, ...]:
        if plan.extra.get("lean_backend") == "lean":
            return render_lean_bibliography(plan)
        return self._render_python_bibliography(plan)

    def _is_title_led_without_author(self, card: SourceCard) -> bool:
        return is_ctr_title_led_without_author(card)

    def check_missing_fields(
        self,
        card: SourceCard,
        *,
        was_bare_offline: bool = False,
        ignore_explicit_no_date: bool = False,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        if self._active_backend() == "lean":
            return check_missing_fields_lean(
                card,
                was_bare_offline=was_bare_offline,
                ignore_explicit_no_date=ignore_explicit_no_date,
                list_all_authors_in_refs=self._list_all_authors_in_refs,
                strict_accessed_date=self._strict_accessed_date,
            )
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
