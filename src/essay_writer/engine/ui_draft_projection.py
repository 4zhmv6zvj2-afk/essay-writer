"""Pure zero-I/O functional core projecting Draft tab view state from in-memory IR."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from essay_ui import (
    DraftFilterMode,
    DraftParagraphView,
    DraftReviewState,
    DraftSectionSummary,
    DraftSentenceNote,
    DraftSentenceView,
    DraftViewPayload,
    build_draft_view,
)
from essay_writer.citations.writer_markers import MarkerSpan
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
    ReviewVerdict,
    SectionIR,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.gate_render_bridge import count_manuscript_word_breakdown
from essay_writer.engine.ui_draft_markers import build_citation_formatter
from essay_writer.engine.ui_draft_notes import (
    CitationRenderContext,
    TextScrubber,
    attach_exact_hash_notes,
    clean_prose_text,
    collect_manuscript_spans,
    default_scrub_text,
    format_sentence_citations,
)

MAX_FILTERED_SENTENCES: Final[int] = 120

PdfPageMapLoader = Callable[
    [set[str]],
    tuple[Mapping[str, Mapping[str, int]], Mapping[str, int]],
]
_SelectedRow = tuple[SectionIR, int, int, SentenceUnit, tuple[DraftSentenceNote, ...]]


@dataclass(frozen=True)
class DraftState:
    """Projected Draft tab state plus concise summary metadata."""

    payload: DraftViewPayload
    payload_dict: dict[str, Any]
    summary: str
    active_essay_id: str | None
    phase: str
    gate_warnings: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class DraftProjectionInput:
    """Pure in-memory inputs for projecting a Draft tab view."""

    essay_id: str
    manuscript: ManuscriptIR | None
    contract: AssignmentContract | None = None
    evidence: EvidenceCatalog | None = None
    claim_graph: ClaimGraph | None = None
    verdict: ReviewVerdict | None = None
    decision_details: Mapping[str, Any] | None = None
    draft_approved: bool = False
    phase: str = ""
    read_only: bool = False
    ui_language: str = "en"
    section_id: str | None = None
    flagged_only: bool = False
    query: str = ""
    advisories: Sequence[str] = ()
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] = field(default_factory=dict)
    load_pdf_page_maps: PdfPageMapLoader | None = None
    scrub_text: TextScrubber | None = None


def build_empty_draft_state(
    *,
    active_essay_id: str | None = None,
    essay_title: str = "",
    essay_title_subtitle: str = "",
    referencing_style: str = "",
    phase: str = "",
    ui_language: str = "en",
    read_only: bool = False,
    advisories: Sequence[str] = (),
    summary: str = "No draft is available yet.",
    scrub_text: TextScrubber | None = None,
) -> DraftState:
    """Build an empty DraftState payload without performing any I/O."""
    scrubber = scrub_text or default_scrub_text
    payload = build_draft_view(
        active_essay_id=active_essay_id,
        essay_title=scrubber(essay_title),
        essay_title_subtitle=scrubber(essay_title_subtitle),
        referencing_style=referencing_style,
        phase=phase,
        ui_language=ui_language,
        read_only=read_only,
        advisories=advisories,
    )
    return DraftState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
    )


def _resolve_titles(
    manuscript: ManuscriptIR | None,
    contract: AssignmentContract | None,
    use_localized: bool,
) -> tuple[str, str]:
    if manuscript is not None and manuscript.title.strip():
        english_title = manuscript.title.strip()
    elif contract is not None and contract.question.strip():
        english_title = contract.question.strip()
    else:
        english_title = ""
    loc_title = (
        contract.title_localized.strip()
        if use_localized and contract is not None and contract.title_localized.strip()
        else ""
    )
    essay_title = loc_title or english_title
    subtitle = english_title if loc_title and loc_title != english_title else ""
    return essay_title, subtitle


def _build_section_summaries(
    manuscript: ManuscriptIR,
    claim_graph: ClaimGraph | None,
    notes_by_key: Mapping[tuple[str, str], Sequence[DraftSentenceNote]],
    section_word_counts: Mapping[str, int],
    *,
    use_localized: bool,
    scrub_text: TextScrubber,
) -> tuple[list[DraftSectionSummary], dict[str, int], dict[str, str]]:
    loc_headings: dict[str, str] = {}
    if use_localized and claim_graph is not None:
        for node in claim_graph.nodes:
            if node.section_id and node.heading_localized.strip():
                loc_headings.setdefault(node.section_id, node.heading_localized.strip())
    note_count_by_sec: dict[str, int] = {}
    for (n_sec_id, _), n_list in notes_by_key.items():
        note_count_by_sec[n_sec_id] = note_count_by_sec.get(n_sec_id, 0) + len(n_list)

    summaries: list[DraftSectionSummary] = []
    sec_index_map: dict[str, int] = {}
    sec_heading_map: dict[str, str] = {}
    for idx, sec in enumerate(manuscript.sections, start=1):
        eng_heading = sec.heading.strip() or sec.section_id
        loc_heading = loc_headings.get(sec.section_id, "")
        display_heading = loc_heading or eng_heading
        heading_subtitle = eng_heading if loc_heading and loc_heading != eng_heading else ""
        cleaned_heading = scrub_text(display_heading) or sec.section_id
        sec_index_map[sec.section_id] = idx
        sec_heading_map[sec.section_id] = cleaned_heading
        summaries.append(
            DraftSectionSummary(
                section_id=sec.section_id,
                index=idx,
                heading=cleaned_heading,
                heading_subtitle=scrub_text(heading_subtitle),
                word_count=section_word_counts.get(sec.section_id, 0),
                note_count=note_count_by_sec.get(sec.section_id, 0),
                drafted=any(bool(p) for p in sec.paragraphs),
            )
        )
    return summaries, sec_index_map, sec_heading_map


def _select_filtered_rows(
    manuscript: ManuscriptIR,
    notes_by_key: Mapping[tuple[str, str], Sequence[DraftSentenceNote]],
    flagged_only: bool,
    clean_query: str,
) -> tuple[list[_SelectedRow], bool]:
    rows: list[_SelectedRow] = []
    q_folded = clean_query.casefold()
    for sec in manuscript.sections:
        for p_idx, para in enumerate(sec.paragraphs, start=1):
            for s_idx, sent in enumerate(para, start=1):
                s_notes = tuple(notes_by_key.get((sec.section_id, sent.sentence_id), ()))
                if flagged_only and not s_notes:
                    continue
                if q_folded:
                    prose_folded = clean_prose_text(sent.text).casefold()
                    if q_folded not in prose_folded and q_folded not in sent.text.casefold():
                        continue
                if len(rows) >= MAX_FILTERED_SENTENCES:
                    return rows, True
                rows.append((sec, p_idx, s_idx, sent, s_notes))
    return rows, False


def _select_draft_rows(
    manuscript: ManuscriptIR,
    notes_by_key: Mapping[tuple[str, str], Sequence[DraftSentenceNote]],
    raw_section_id: str | None,
    flagged_only: bool,
    clean_query: str,
) -> tuple[DraftFilterMode, str, list[_SelectedRow], bool]:
    if clean_query:
        filter_mode: DraftFilterMode = "search"
    elif flagged_only:
        filter_mode = "flagged"
    else:
        filter_mode = "section"

    chosen_sec = (
        next((s for s in manuscript.sections if s.section_id == raw_section_id), None)
        if raw_section_id
        else None
    )
    if chosen_sec is None:
        chosen_sec = next(
            (s for s in manuscript.sections if any(bool(p) for p in s.paragraphs)),
            manuscript.sections[0],
        )

    if filter_mode == "section":
        rows: list[_SelectedRow] = [
            (
                chosen_sec,
                p_idx,
                s_idx,
                sent,
                tuple(notes_by_key.get((chosen_sec.section_id, sent.sentence_id), ())),
            )
            for p_idx, para in enumerate(chosen_sec.paragraphs, start=1)
            for s_idx, sent in enumerate(para, start=1)
        ]
        return filter_mode, chosen_sec.section_id, rows, False

    rows, truncated = _select_filtered_rows(manuscript, notes_by_key, flagged_only, clean_query)
    return filter_mode, chosen_sec.section_id, rows, truncated


def _collect_paged_source_ids(selected_rows: Sequence[_SelectedRow]) -> set[str]:
    paged: set[str] = set()
    for _sec, _p_idx, _s_idx, sent, _s_notes in selected_rows:
        anchors = (
            sent.locked_citations if sent.locked_citations else extract_citation_anchors(sent.text)
        )
        for anchor in anchors:
            if anchor.source_id and anchor.page and anchor.page.strip():
                paged.add(anchor.source_id)
    return paged


def _build_paragraph_views(
    selected_rows: Sequence[_SelectedRow],
    sec_index_map: Mapping[str, int],
    sec_heading_map: Mapping[str, str],
    ctx: CitationRenderContext,
) -> list[DraftParagraphView]:
    paragraphs_out: list[DraftParagraphView] = []
    current_key: tuple[str, int] | None = None
    current_sents: list[DraftSentenceView] = []
    span_offset = 0

    def _flush_para() -> None:
        if current_key is not None and current_sents:
            sec_id_k, p_idx_k = current_key
            paragraphs_out.append(
                DraftParagraphView(
                    section_id=sec_id_k,
                    section_index=sec_index_map.get(sec_id_k, 1),
                    section_heading=sec_heading_map.get(sec_id_k, sec_id_k),
                    paragraph_index=p_idx_k,
                    sentences=tuple(current_sents),
                )
            )

    for sec, p_idx, s_idx, sent, s_notes in selected_rows:
        key = (sec.section_id, p_idx)
        if key != current_key:
            _flush_para()
            current_key = key
            current_sents = []

        def _render_narr(span: MarkerSpan, _pos_index: int = span_offset) -> str:
            return ctx.render_span(span, _pos_index)

        prose_text = clean_prose_text(sent.text, render_narrative=_render_narr)
        display_text, citation_summary, citations, span_offset = format_sentence_citations(
            sent, ctx, span_offset
        )
        current_sents.append(
            DraftSentenceView(
                section_id=sec.section_id,
                section_index=sec_index_map.get(sec.section_id, 1),
                section_heading=sec_heading_map.get(sec.section_id, sec.section_id),
                sentence_id=sent.sentence_id,
                paragraph_index=p_idx,
                sentence_index=s_idx,
                prose_text=ctx.scrub_text(prose_text),
                display_text=ctx.scrub_text(display_text),
                citation_summary=ctx.scrub_text(citation_summary),
                citations=citations,
                origin=sent.origin,
                notes=s_notes,
                raw_text=ctx.scrub_text(sent.text, allow_multiline_ws=False),
            )
        )
    _flush_para()
    return paragraphs_out


def _derive_review_state(
    manuscript: ManuscriptIR, verdict: ReviewVerdict | None, total_note_count: int
) -> DraftReviewState:
    verdict_is_current = verdict is not None and verdict.ir_sha256 == manuscript.ir_sha256
    has_open_tickets = (
        verdict_is_current
        and verdict is not None
        and any(t.status == "open" for t in verdict.revision_tickets)
    )
    if (
        total_note_count > 0
        or (verdict_is_current and verdict is not None and not verdict.passed)
        or has_open_tickets
    ):
        return "flagged"
    if verdict_is_current and verdict is not None and verdict.passed:
        return "clear"
    return "unreviewed"


def project_draft_state(inp: DraftProjectionInput) -> DraftState:
    """Project an in-memory Draft tab state from ``DraftProjectionInput`` with zero I/O."""
    scrubber = inp.scrub_text or default_scrub_text
    use_localized = inp.ui_language.strip().lower() not in {"", "en"}
    referencing_style = (
        inp.contract.referencing_style if inp.contract is not None else "harvard_ctr"
    )
    essay_title, essay_title_subtitle = _resolve_titles(inp.manuscript, inp.contract, use_localized)

    manuscript = inp.manuscript
    if manuscript is None or not manuscript.sections:
        return build_empty_draft_state(
            active_essay_id=inp.essay_id,
            essay_title=essay_title,
            essay_title_subtitle=essay_title_subtitle,
            referencing_style=referencing_style,
            phase=inp.phase,
            ui_language=inp.ui_language,
            read_only=inp.read_only,
            advisories=inp.advisories,
            summary=f"No drafted sections exist yet for {inp.essay_id}.",
            scrub_text=scrubber,
        )

    plugin, plan, records_by_id = build_citation_formatter(
        referencing_style,
        inp.evidence,
        collect_manuscript_spans(manuscript),
        manual_citations=inp.manual_citations,
    )
    notes_by_key, reviewer_note_count, decision_note_count = attach_exact_hash_notes(
        manuscript, inp.verdict, inp.decision_details, records_by_id, scrub_text=scrubber
    )
    total_note_count = reviewer_note_count + decision_note_count

    exclude_cites = (
        inp.contract.word_band.exclude_in_text_citations if inp.contract is not None else False
    )
    total_word_count, section_word_counts = count_manuscript_word_breakdown(
        manuscript,
        evidence=inp.evidence,
        referencing_style=referencing_style,
        exclude_in_text_citations=exclude_cites,
        manual_citations=inp.manual_citations,
    )
    section_summaries, sec_index_map, sec_heading_map = _build_section_summaries(
        manuscript,
        inp.claim_graph,
        notes_by_key,
        section_word_counts,
        use_localized=use_localized,
        scrub_text=scrubber,
    )

    clean_query = (inp.query or "").strip()
    raw_section_id = (inp.section_id or "").strip() or None
    filter_mode, selected_section_id, selected_rows, truncated = _select_draft_rows(
        manuscript, notes_by_key, raw_section_id, inp.flagged_only, clean_query
    )
    paged_source_ids = _collect_paged_source_ids(selected_rows)
    pdf_page_maps_by_id, pdf_total_pages_by_id = (
        inp.load_pdf_page_maps(paged_source_ids)
        if paged_source_ids and inp.load_pdf_page_maps is not None
        else ({}, {})
    )
    render_ctx = CitationRenderContext(
        plugin=plugin,
        plan=plan,
        records_by_id=records_by_id,
        use_localized=use_localized,
        pdf_page_maps_by_id=pdf_page_maps_by_id,
        pdf_total_pages_by_id=pdf_total_pages_by_id,
        scrub_text=scrubber,
    )
    paragraphs_out = _build_paragraph_views(
        selected_rows, sec_index_map, sec_heading_map, render_ctx
    )
    review_state = _derive_review_state(manuscript, inp.verdict, total_note_count)

    payload = build_draft_view(
        active_essay_id=inp.essay_id,
        essay_title=scrubber(essay_title),
        essay_title_subtitle=scrubber(essay_title_subtitle),
        referencing_style=referencing_style,
        phase=inp.phase,
        ui_language=inp.ui_language,
        read_only=inp.read_only,
        ir_sha256=manuscript.ir_sha256,
        total_word_count=total_word_count,
        selected_section_id=selected_section_id,
        selected_section_word_count=section_word_counts.get(selected_section_id, 0),
        review_state=review_state,
        draft_approved_for_compile=inp.draft_approved,
        total_note_count=total_note_count,
        reviewer_note_count=reviewer_note_count,
        decision_note_count=decision_note_count,
        filter_mode=filter_mode,
        query=clean_query,
        truncated=truncated,
        sections=section_summaries,
        paragraphs=paragraphs_out,
        advisories=[scrubber(a) for a in inp.advisories if a and a.strip()],
    )
    summary = (
        f"Loaded draft for {inp.essay_id} ({total_word_count:,} body words, "
        f"{len(section_summaries)} sections, review: {review_state})."
    )
    return DraftState(
        payload=payload,
        payload_dict=payload.to_dict(),
        summary=summary,
        active_essay_id=payload.active_essay_id,
        phase=payload.phase,
    )
