"""Pure draft staging, visual partitioning, and citation cluster collection for Word rendering."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from camp_cite import CitationCluster, SourceCard
from essay_writer.citations.camp_cite_adapter import (
    marker_span_to_cluster,
    source_mapping_to_card,
)
from essay_writer.citations.writer_markers import MarkerScan, parse_markers
from essay_writer.research.sources import is_retracted_source
from essay_writer.student_voice import prose_for_surface
from essay_writer.word.docx_primitives import heading_parts
from essay_writer.word.markdown_runs import ParagraphKind, classify_paragraph_block
from essay_writer.word.render_validate import clean_text as _clean_text
from essay_writer.word.render_validate import is_seq as _is_seq


@dataclass(frozen=True)
class StagedParagraph:
    surface_text: str
    kind: ParagraphKind
    heading_level: int
    surface_scan: MarkerScan


@dataclass(frozen=True)
class StagedSection:
    heading_level: int
    heading_surface: str
    heading_surface_scan: MarkerScan
    paragraphs: tuple[StagedParagraph, ...]
    section_id: str
    visual_scans: tuple[MarkerScan, ...]


def single_visual_text_chunks(visual: Mapping[str, Any]) -> list[str]:
    chunks: list[str] = []
    label = visual.get("label")
    if isinstance(label, str) and label.strip():
        chunks.append(label)
    raw_headers = visual.get("headers")
    if _is_seq(raw_headers):
        chunks.extend(cell for cell in raw_headers if isinstance(cell, str))
    raw_rows = visual.get("rows")
    if _is_seq(raw_rows):
        for row in raw_rows:
            if _is_seq(row):
                chunks.extend(cell for cell in row if isinstance(cell, str))
    for field in ("caption", "source_note"):
        val = visual.get(field)
        if isinstance(val, str) and val.strip():
            chunks.append(val)
    return chunks


def visual_text_chunks(visuals: Sequence[Mapping[str, Any]]) -> list[str]:
    chunks: list[str] = []
    for visual in visuals:
        raw_visual: object = visual
        if not isinstance(raw_visual, Mapping):
            continue
        chunks.extend(single_visual_text_chunks(visual))
    return chunks


def partition_visuals_by_section(
    sections: Sequence[Mapping[str, Any]],
    visuals: Sequence[Mapping[str, Any]],
) -> tuple[dict[int, list[Mapping[str, Any]]], list[Mapping[str, Any]]]:
    sec_index_by_id: dict[str, int] = {}
    for idx, sec in enumerate(sections):
        raw_sid = sec.get("section_id")
        if isinstance(raw_sid, str) and raw_sid.strip() and raw_sid.strip() not in sec_index_by_id:
            sec_index_by_id[raw_sid.strip()] = idx
    by_section: dict[int, list[Mapping[str, Any]]] = {}
    trailing: list[Mapping[str, Any]] = []
    for visual in visuals:
        raw_target = visual.get("section_id")
        if isinstance(raw_target, str) and raw_target.strip() in sec_index_by_id:
            by_section.setdefault(sec_index_by_id[raw_target.strip()], []).append(visual)
        else:
            trailing.append(visual)
    return by_section, trailing


def _scan_item_counts(scan: MarkerScan) -> Counter[tuple[str, str, str | None, str | None]]:
    return Counter(
        (item.source_id, item.page, item.primary_author, item.primary_year)
        for span in scan.spans
        for item in span.items
    )


class MarkerScanCollector:
    """Validate scanned citation markers against indexed sources and track cited IDs."""

    def __init__(
        self,
        *,
        by_lookup: Mapping[str, dict[str, Any]],
        dups: set[str],
        initial_error: str | None,
    ) -> None:
        self._by_lookup = by_lookup
        self._dups = dups
        self.render_error: str | None = initial_error
        self.cited_ids: list[str] = []
        self._seen_cited: set[str] = set()

    def collect_scan(self, scan: MarkerScan) -> None:
        if scan.broken and self.render_error is None:
            self.render_error = f"Unreadable citation marker: {scan.broken[0]}"
        for span in scan.spans:
            for item in span.items:
                if item.source_id in self._dups:
                    if self.render_error is None:
                        self.render_error = f"{item.source_id}: duplicate source id."
                    continue
                src = self._by_lookup.get(item.source_id)
                if src is None:
                    if self.render_error is None:
                        self.render_error = f"{item.source_id}: that source is not on the list."
                    continue
                if is_retracted_source(src):
                    if self.render_error is None:
                        self.render_error = (
                            f"{item.source_id}: that source has been retracted and cannot be cited."
                        )
                    continue
                canon = _clean_text(src.get("source_id"))
                if not canon:
                    if self.render_error is None:
                        self.render_error = f"{item.source_id}: missing source id."
                    continue
                if canon not in self._seen_cited:
                    self._seen_cited.add(canon)
                    self.cited_ids.append(canon)

    def collect_post_surface_scan(self, raw_scan: MarkerScan, post_scan: MarkerScan) -> None:
        self.collect_scan(post_scan)
        raw_counts = _scan_item_counts(raw_scan)
        post_counts = _scan_item_counts(post_scan)
        if any(count > raw_counts.get(key, 0) for key, count in post_counts.items()):
            if self.render_error is None:
                self.render_error = "A citation marker appeared only after text sanitization."

    def scan_visual_chunks(self, vis_list: Sequence[Mapping[str, Any]]) -> list[MarkerScan]:
        scans: list[MarkerScan] = []
        for chunk in visual_text_chunks(vis_list):
            raw_chunk_scan = parse_markers(chunk)
            self.collect_scan(raw_chunk_scan)
            cleaned_chunk = prose_for_surface(chunk, "word")
            if cleaned_chunk != chunk:
                surf_chunk_scan = parse_markers(cleaned_chunk)
                self.collect_post_surface_scan(raw_chunk_scan, surf_chunk_scan)
                scans.append(surf_chunk_scan)
            else:
                scans.append(raw_chunk_scan)
        return scans


def _stage_section_paragraphs(
    raw_paragraphs: Sequence[str],
    collector: MarkerScanCollector,
) -> tuple[StagedParagraph, ...]:
    para_specs: list[StagedParagraph] = []
    for raw_para in raw_paragraphs:
        raw_scan = parse_markers(raw_para)
        collector.collect_scan(raw_scan)
        if not raw_para.strip():
            para_specs.append(StagedParagraph("", "empty", 0, MarkerScan("", (), ())))
            continue
        cleaned_para = prose_for_surface(raw_para, "word")
        if not cleaned_para.strip():
            para_specs.append(StagedParagraph("", "empty", 0, MarkerScan("", (), ())))
            continue
        kind, surface_text, p_level = classify_paragraph_block(cleaned_para)
        surf_scan = raw_scan if surface_text == raw_para else parse_markers(surface_text)
        if surf_scan is not raw_scan:
            collector.collect_post_surface_scan(raw_scan, surf_scan)
        para_specs.append(StagedParagraph(surface_text, kind, p_level, surf_scan))
    return tuple(para_specs)


def stage_render_sections(
    sections: Sequence[Mapping[str, Any]],
    visuals_by_sec_idx: Mapping[int, Sequence[Mapping[str, Any]]],
    collector: MarkerScanCollector,
) -> list[StagedSection]:
    staged: list[StagedSection] = []
    for sec_idx, sec in enumerate(sections):
        sec_id = _clean_text(sec.get("section_id"))
        heading = str(sec["heading"])
        heading_scan = parse_markers(heading)
        collector.collect_scan(heading_scan)
        if heading.strip():
            h_level, h_text = heading_parts(heading)
            heading_surface = prose_for_surface(h_text, "word")
            heading_surface_scan = (
                heading_scan if heading_surface == heading else parse_markers(heading_surface)
            )
            if heading_surface_scan is not heading_scan:
                collector.collect_post_surface_scan(heading_scan, heading_surface_scan)
        else:
            h_level = 1
            heading_surface = ""
            heading_surface_scan = MarkerScan("", (), ())

        para_specs = _stage_section_paragraphs(sec["paragraphs"], collector)
        sec_visual_scans = tuple(collector.scan_visual_chunks(visuals_by_sec_idx.get(sec_idx, ())))
        staged.append(
            StagedSection(
                heading_level=h_level,
                heading_surface=heading_surface,
                heading_surface_scan=heading_surface_scan,
                paragraphs=para_specs,
                section_id=sec_id,
                visual_scans=sec_visual_scans,
            )
        )
    return staged


def build_source_cards(
    prepared_sources: Sequence[Mapping[str, Any]],
) -> tuple[list[SourceCard], set[str]]:
    cards: list[SourceCard] = []
    seen_card_ids: set[str] = set()
    for row in prepared_sources:
        sid = _clean_text(row.get("source_id"))
        if not sid or sid in seen_card_ids:
            continue
        seen_card_ids.add(sid)
        cards.append(source_mapping_to_card(row, source_id=sid))
    return cards, seen_card_ids


def collect_document_clusters(
    staged_sections: Sequence[StagedSection],
    trailing_visual_scans: Sequence[MarkerScan],
    *,
    id_map: Mapping[str, str],
    by_lookup: Mapping[str, dict[str, Any]],
    dups: set[str],
    seen_card_ids: set[str],
) -> tuple[list[CitationCluster], dict[tuple[int, int], str]]:
    clusters: list[CitationCluster] = []
    span_occurrence_ids: dict[tuple[int, int], str] = {}
    occ_counter = 0

    def _register(scan: MarkerScan) -> None:
        nonlocal occ_counter
        for span in scan.spans:
            if any(
                item.source_id in dups
                or item.source_id not in by_lookup
                or _clean_text(by_lookup[item.source_id].get("source_id")) not in seen_card_ids
                for item in span.items
            ):
                continue
            occ_id = f"occ-{occ_counter}"
            span_occurrence_ids[(id(span), span.start)] = occ_id
            clusters.append(
                marker_span_to_cluster(
                    span,
                    occurrence_id=occ_id,
                    position_index=occ_counter,
                    id_map=id_map,
                )
            )
            occ_counter += 1

    for staged in staged_sections:
        _register(staged.heading_surface_scan)
        for para in staged.paragraphs:
            if para.kind != "empty":
                _register(para.surface_scan)
        for v_scan in staged.visual_scans:
            _register(v_scan)
    for v_scan in trailing_visual_scans:
        _register(v_scan)
    return clusters, span_occurrence_ids
