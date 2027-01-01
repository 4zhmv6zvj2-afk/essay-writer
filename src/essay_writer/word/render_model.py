"""Pure render-model preparation and rendered word-count helpers for Word rendering."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from camp_cite import (
    CitationCluster,
    DocumentCitationPlan,
    StylePlugin,
    TextRun,
)
from essay_writer.citations.camp_cite_adapter import (
    get_essay_style,
    marker_span_to_cluster,
    normalize_essay_style,
)
from essay_writer.citations.manual_citations import PartitionedCitationPlan
from essay_writer.citations.textutil import WORD, is_reference_heading
from essay_writer.citations.writer_markers import MarkerScan, MarkerSpan
from essay_writer.research.sources import is_retracted_source
from essay_writer.word.docx_primitives import WORD_TITLE_LIMIT, flat_title
from essay_writer.word.markdown_runs import ParagraphKind, parse_markdown_segments
from essay_writer.word.render_references import (
    extract_manual_citations_opt as _extract_manual_citations_opt,
)
from essay_writer.word.render_references import (
    index_render_sources as _index_render_sources,
)
from essay_writer.word.render_references import (
    plan_render_citations as _plan_render_citations,
)
from essay_writer.word.render_references import (
    render_cluster_scrubbed as _render_cluster_scrubbed,
)
from essay_writer.word.render_references import (
    render_partitioned_bibliography_rows as _render_partitioned_bibliography_rows,
)
from essay_writer.word.render_staging import (
    MarkerScanCollector,
    StagedSection,
    build_source_cards,
    collect_document_clusters,
    stage_render_sections,
)
from essay_writer.word.render_staging import (
    partition_visuals_by_section as partition_visuals_by_section,
)
from essay_writer.word.render_staging import (
    single_visual_text_chunks as single_visual_text_chunks,
)
from essay_writer.word.render_staging import (
    visual_text_chunks as visual_text_chunks,
)
from essay_writer.word.render_validate import clean_text as _clean_text
from essay_writer.word.render_validate import (
    preserve_runs_after_strip,
    strip_redundant_narrative_author,
    validate_draft,
)


def footer_has_page(document: Any) -> bool:
    """True when the first section footer carries a Word PAGE field."""
    xml = document.sections[0].footer._element.xml
    return "PAGE" in xml and "instrText" in xml


def first_essay_paragraph(sections: object) -> str:
    """The paragraph the essay body starts with.

    A short section heading is not that paragraph. A heading longer than
    the Word title limit is the opening paragraph itself.
    """
    if not isinstance(sections, list):
        return ""
    for section in sections:
        if not isinstance(section, dict):
            continue
        heading = flat_title(section.get("heading"))
        if is_reference_heading(heading):
            continue
        if len(heading) > WORD_TITLE_LIMIT:
            return heading
        body = section.get("body")
        if not isinstance(body, str):
            continue
        for line in body.splitlines():
            flat = flat_title(line)
            if flat:
                return flat
    return ""


def cover_without_opening(lines: list[str], sections: object) -> list[str]:
    """Leave the essay's first paragraph out of the cover.

    That paragraph stays in the essay, once. A short cover line that is not
    the same paragraph stays.
    """
    opening = first_essay_paragraph(sections)
    if not opening:
        return list(lines)
    kept: list[str] = []
    dropped = False
    for line in lines:
        if not dropped and flat_title(line) == opening:
            dropped = True
            continue
        kept.append(line)
    return kept


def resolve_exclude_citations(requirements: Mapping[str, Any]) -> bool:
    """Resolve whether in-text citations are excluded from rendered body word counts."""
    excl = requirements.get("exclude_in_text_citations")
    if not isinstance(excl, bool):
        band = requirements.get("word_band")
        excl = band.get("exclude_in_text_citations") if isinstance(band, Mapping) else False
    return excl is True


@dataclass(frozen=True)
class RenderedCitation:
    visible: str
    inline_runs: tuple[TextRun, ...]
    field_items: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class RenderParagraph:
    surface_text: str
    kind: ParagraphKind
    heading_level: int
    surface_scan: MarkerScan


@dataclass(frozen=True)
class RenderSection:
    heading_level: int
    heading_surface: str
    heading_surface_scan: MarkerScan
    paragraphs: tuple[RenderParagraph, ...]
    section_id: str = ""
    word_count: int = 0


@dataclass(frozen=True)
class PreparedRender:
    sources: tuple[dict[str, Any], ...]
    sections: tuple[RenderSection, ...]
    cited_ids: tuple[str, ...]
    referencing_style: str
    plugin: StylePlugin
    plan: DocumentCitationPlan
    partitioned: PartitionedCitationPlan
    id_map: Mapping[str, str]
    span_occurrence_ids: Mapping[tuple[int, int], str]
    word_count: int
    by_lookup: Mapping[str, dict[str, Any]]
    duplicate_keys: frozenset[str]
    render_error: str | None

    def require_renderable(self) -> PreparedRender:
        if self.render_error is not None:
            raise ValueError(self.render_error)
        return self

    def render_span(
        self,
        span: MarkerSpan,
        *,
        preceding_text: str = "",
        occurrence_id: str | None = None,
    ) -> RenderedCitation:
        items: list[tuple[str, str]] = []
        for item in span.items:
            if item.source_id in self.duplicate_keys:
                raise ValueError(f"{item.source_id}: duplicate source id.")
            src = self.by_lookup.get(item.source_id)
            if src is None:
                raise ValueError(f"{item.source_id}: that source is not on the list.")
            if is_retracted_source(src):
                raise ValueError(
                    f"{item.source_id}: that source has been retracted and cannot be cited."
                )
            canon = _clean_text(src.get("source_id"))
            if not canon:
                raise ValueError(f"{item.source_id}: missing source id.")
            items.append((canon, item.page))
        occ = occurrence_id or self.span_occurrence_ids.get((id(span), span.start), "occ-ad-hoc")
        cluster = marker_span_to_cluster(
            span,
            occurrence_id=occ,
            position_index=0,
            id_map=self.id_map,
        )
        rendered = _render_cluster_scrubbed(cluster, self.partitioned)
        raw_visible = rendered.inline_text
        full_org_name = _sole_org_name_for_cluster(cluster, self.plan)
        visible = strip_redundant_narrative_author(
            span, raw_visible, preceding_text, full_org_name=full_org_name
        )
        if visible != raw_visible:
            inline_runs = preserve_runs_after_strip(rendered.inline_runs, raw_visible, visible)
        else:
            inline_runs = rendered.inline_runs or (TextRun(visible),)
        return RenderedCitation(visible=visible, inline_runs=inline_runs, field_items=tuple(items))

    def listed_reference_ids(self) -> tuple[str, ...]:
        omitted = {
            _clean_text(row.get("source_id"))
            for row in self.sources
            if row.get("omit_reference") is True
        }
        return tuple(cid for cid in self.cited_ids if cid not in omitted)

    def render_bibliography_rows(self) -> list[tuple[TextRun, ...]]:
        omitted = {
            _clean_text(row.get("source_id"))
            for row in self.sources
            if row.get("omit_reference") is True
        }
        return _render_partitioned_bibliography_rows(
            self.partitioned, cited_ids=self.cited_ids, omitted_ids=omitted
        )


def _sole_org_name_for_cluster(cluster: CitationCluster, plan: DocumentCitationPlan) -> str:
    if not cluster.items:
        return ""
    shared_name = ""
    for item in cluster.items:
        card = plan.cards.get(item.source_id)
        if card is None or len(card.authors) != 1 or not card.authors[0].is_organisation:
            return ""
        name = (card.authors[0].literal or card.authors[0].family).strip()
        if not name:
            return ""
        if not shared_name:
            shared_name = name
        elif name.casefold() != shared_name.casefold():
            return ""
    return shared_name


def _render_surface_text(
    text: str,
    scan: MarkerScan,
    *,
    partitioned: PartitionedCitationPlan,
    plan: DocumentCitationPlan,
    id_map: Mapping[str, str],
    span_occurrence_ids: Mapping[tuple[int, int], str],
    by_lookup: Mapping[str, dict[str, Any]],
    duplicate_keys: frozenset[str],
    exclude_citations: bool,
) -> str:
    citation_spans = [(span.start, span.end) for span in scan.spans]
    segments = parse_markdown_segments(text, citation_spans=citation_spans)
    parts: list[str] = []
    for seg in segments:
        if seg.span_index is None:
            parts.append(seg.text)
            continue
        span = scan.spans[seg.span_index]
        if exclude_citations:
            parts.append(" ")
            continue
        if any(
            item.source_id in duplicate_keys
            or item.source_id not in by_lookup
            or id_map.get(item.source_id, item.source_id) in partitioned.refused_without_manual_ids
            for item in span.items
        ):
            parts.append(seg.text)
            continue
        occ = span_occurrence_ids.get((id(span), span.start), "occ-wc")
        cluster = marker_span_to_cluster(
            span,
            occurrence_id=occ,
            position_index=0,
            id_map=id_map,
        )
        rendered = _render_cluster_scrubbed(cluster, partitioned)
        full_org_name = _sole_org_name_for_cluster(cluster, plan)
        replacement = strip_redundant_narrative_author(
            span, rendered.inline_text, "".join(parts), full_org_name=full_org_name
        )
        parts.append(replacement)
    return "".join(parts)


def _evaluate_render_sections(
    staged_sections: Sequence[StagedSection],
    *,
    partitioned: PartitionedCitationPlan,
    plan: DocumentCitationPlan,
    id_map: Mapping[str, str],
    span_occurrence_ids: Mapping[tuple[int, int], str],
    by_lookup: Mapping[str, dict[str, Any]],
    frozen_dups: frozenset[str],
    exclude_citations: bool,
) -> tuple[tuple[RenderSection, ...], int]:
    evaluated_sections: list[RenderSection] = []
    total_words = 0
    for staged in staged_sections:
        evaluated_paras: list[RenderParagraph] = []
        sec_words = 0
        for para in staged.paragraphs:
            if para.kind == "empty":
                evaluated_paras.append(
                    RenderParagraph(
                        surface_text="",
                        kind="empty",
                        heading_level=0,
                        surface_scan=para.surface_scan,
                    )
                )
                continue
            rendered = _render_surface_text(
                para.surface_text,
                para.surface_scan,
                partitioned=partitioned,
                plan=plan,
                id_map=id_map,
                span_occurrence_ids=span_occurrence_ids,
                by_lookup=by_lookup,
                duplicate_keys=frozen_dups,
                exclude_citations=exclude_citations,
            )
            if para.kind != "heading":
                para_words = len(WORD.findall(rendered))
                sec_words += para_words
                total_words += para_words
            evaluated_paras.append(
                RenderParagraph(
                    surface_text=para.surface_text,
                    kind=para.kind,
                    heading_level=para.heading_level,
                    surface_scan=para.surface_scan,
                )
            )
        evaluated_sections.append(
            RenderSection(
                heading_level=staged.heading_level,
                heading_surface=staged.heading_surface,
                heading_surface_scan=staged.heading_surface_scan,
                paragraphs=tuple(evaluated_paras),
                section_id=staged.section_id,
                word_count=sec_words,
            )
        )
    return tuple(evaluated_sections), total_words


def prepare_render_draft(
    sections: Sequence[Mapping[str, Any]],
    *,
    sources: Sequence[Mapping[str, Any]],
    visuals: Sequence[Mapping[str, Any]],
    exclude_citations: bool,
    referencing_style: str = "harvard_ctr",
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> PreparedRender:
    """Prepare a pure in-memory render model with planned citations and section word counts."""
    canon_style = normalize_essay_style(referencing_style)
    plugin = get_essay_style(canon_style)
    prepared_sources, by_lookup, dups, source_error = _index_render_sources(sources)
    id_map: dict[str, str] = {
        key: _clean_text(src.get("source_id"))
        for key, src in by_lookup.items()
        if _clean_text(src.get("source_id"))
    }
    collector = MarkerScanCollector(by_lookup=by_lookup, dups=dups, initial_error=source_error)
    visuals_by_sec_idx, trailing_visuals = partition_visuals_by_section(sections, visuals)
    staged_sections = stage_render_sections(sections, visuals_by_sec_idx, collector)
    trailing_visual_scans = collector.scan_visual_chunks(trailing_visuals)
    cards, seen_card_ids = build_source_cards(prepared_sources)
    clusters, span_occurrence_ids = collect_document_clusters(
        staged_sections,
        trailing_visual_scans,
        id_map=id_map,
        by_lookup=by_lookup,
        dups=dups,
        seen_card_ids=seen_card_ids,
    )
    partitioned, plan, render_error = _plan_render_citations(
        plugin,
        cards,
        clusters,
        canon_style=canon_style,
        cited_ids=collector.cited_ids,
        manual_citations=manual_citations,
        render_error=collector.render_error,
    )
    frozen_dups = frozenset(dups)
    evaluated_sections, total_words = _evaluate_render_sections(
        staged_sections,
        partitioned=partitioned,
        plan=plan,
        id_map=id_map,
        span_occurrence_ids=span_occurrence_ids,
        by_lookup=by_lookup,
        frozen_dups=frozen_dups,
        exclude_citations=exclude_citations,
    )
    return PreparedRender(
        sources=prepared_sources,
        sections=evaluated_sections,
        cited_ids=tuple(collector.cited_ids),
        referencing_style=canon_style,
        plugin=plugin,
        plan=plan,
        partitioned=partitioned,
        id_map=id_map,
        span_occurrence_ids=span_occurrence_ids,
        word_count=total_words,
        by_lookup=by_lookup,
        duplicate_keys=frozen_dups,
        render_error=render_error,
    )


def count_rendered_word_breakdown(
    draft: Mapping[str, Any],
    sources: Sequence[Mapping[str, Any]],
    requirements: Mapping[str, Any] | None = None,
) -> tuple[int, dict[str, int]]:
    """Compute rendered body word count and per-section breakdown for ``draft``."""
    req = requirements if isinstance(requirements, Mapping) else {}
    _title, sections, visuals = validate_draft(draft, strict_visuals=False)
    raw_style = req.get("referencing_style") or draft.get("referencing_style") or "harvard_ctr"
    prepared = prepare_render_draft(
        sections,
        sources=sources,
        visuals=visuals,
        exclude_citations=resolve_exclude_citations(req),
        referencing_style=str(raw_style),
        manual_citations=_extract_manual_citations_opt(req),
    )
    return prepared.word_count, {
        sec.section_id: sec.word_count for sec in prepared.sections if sec.section_id
    }
