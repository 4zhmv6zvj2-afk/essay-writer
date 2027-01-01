"""Pure zero-I/O citation formatting and exact-hash note attachment for Draft projections."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Final, Protocol

from essay_ui import DraftCitationRef, DraftSentenceNote
from essay_writer.citations.writer_markers import MarkerItem, MarkerSpan, parse_markers
from essay_writer.domain.claim_audit import short_citation_for_record
from essay_writer.domain.ir import (
    CitationAnchor,
    EvidenceRecord,
    ManuscriptIR,
    ReviewVerdict,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    strip_citation_markers,
)
from essay_writer.domain.review_enforcement import actionable_claim_support_notes
from essay_writer.domain.text_norm import (
    BIDI_AND_CONTROL_TRANS,
    strip_invisible_format_chars,
)
from essay_writer.engine.ui_draft_markers import render_span_text, resolve_citation_pdf_page

MAX_EXCERPT_CHARS: Final[int] = 500
_SPACE_BEFORE_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"\s+([,.;:!?。，；：！？])")
_DECISION_LABELS: Final[dict[str, tuple[str, str]]] = {
    "contradicted": ("Conflicts with source", "blocker"),
    "not_addressed": ("Not covered in source", "blocker"),
    "overclaims": ("Goes beyond source", "advisory"),
    "uncertain": ("Needs a closer look", "advisory"),
}


class TextScrubber(Protocol):
    """Pure text scrubber matching ``scrub_opt``'s signature."""

    def __call__(self, text: str, *, allow_multiline_ws: bool = True) -> str: ...


def default_scrub_text(text: str, *, allow_multiline_ws: bool = True) -> str:
    """Strip C0/C1 controls, Unicode ``Cf``, BiDi overrides, and line separators."""
    if not text:
        return ""
    cleaned = strip_invisible_format_chars(text.translate(BIDI_AND_CONTROL_TRANS))
    cleaned = cleaned.replace("\u2028", " ").replace("\u2029", " ")
    if not allow_multiline_ws:
        cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return cleaned


@dataclass(frozen=True)
class CitationRenderContext:
    """Shared pure context for rendering sentence prose, citations, and PDF page links."""

    plugin: Any
    plan: Any
    records_by_id: Mapping[str, EvidenceRecord]
    use_localized: bool = False
    pdf_page_maps_by_id: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    pdf_total_pages_by_id: Mapping[str, int] = field(default_factory=dict)
    scrub_text: TextScrubber = default_scrub_text

    def render_span(self, span: MarkerSpan, pos_index: int) -> str:
        return render_span_text(
            span,
            pos_index=pos_index,
            plugin=self.plugin,
            plan=self.plan,
            records_by_id=self.records_by_id,
        )


def record_excerpt(
    rec: EvidenceRecord | None,
    *,
    truncate_first: bool = False,
    scrub_text: TextScrubber = default_scrub_text,
) -> str:
    """Return a bounded scrubbed excerpt from a source's primary quote or finding."""
    if rec is None:
        return ""
    candidates = rec.quotes or rec.key_findings
    raw = candidates[0].strip() if candidates else ""
    if truncate_first:
        if len(raw) > MAX_EXCERPT_CHARS:
            raw = f"{raw[: MAX_EXCERPT_CHARS - 1].rstrip()}…"
        return scrub_text(raw)
    excerpt = scrub_text(raw)
    if len(excerpt) > MAX_EXCERPT_CHARS:
        return f"{excerpt[: MAX_EXCERPT_CHARS - 1].rstrip()}…"
    return excerpt


def collect_manuscript_spans(manuscript: ManuscriptIR) -> list[MarkerSpan]:
    """Collect every inline citation marker span across all manuscript sections."""
    return [
        span
        for sec in manuscript.sections
        for para in sec.paragraphs
        for sent in para
        for span in parse_markers(sent.text).spans
    ]


def clean_prose_text(
    raw_text: str,
    *,
    render_narrative: Callable[[MarkerSpan], str] | None = None,
) -> str:
    """Strip parenthetical citation markers while optionally keeping narrative citations."""
    if render_narrative is not None and "@S" in raw_text:
        scan = parse_markers(raw_text)
        if scan.spans:
            pieces: list[str] = []
            cursor = 0
            for span in scan.spans:
                if span.start > cursor:
                    pieces.append(raw_text[cursor : span.start])
                pieces.append(render_narrative(span) if span.form == "narrative" else " ")
                cursor = span.end
            if cursor < len(raw_text):
                pieces.append(raw_text[cursor:])
            collapsed = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", "".join(pieces))
            return " ".join(collapsed.split()).strip()
    stripped = strip_citation_markers(raw_text)
    return " ".join(_SPACE_BEFORE_PUNCT_RE.sub(r"\1", stripped).split()).strip()


def _render_sentence_display(
    raw_text: str, ctx: CitationRenderContext, span_offset: int
) -> tuple[str, list[str], int]:
    scan = parse_markers(raw_text)
    if not scan.spans:
        return " ".join(raw_text.split()).strip(), [], span_offset
    pieces: list[str] = []
    rendered_by_span: list[str] = []
    cursor = 0
    for span in scan.spans:
        if span.start > cursor:
            pieces.append(raw_text[cursor : span.start])
        rendered = ctx.render_span(span, span_offset)
        span_offset += 1
        rendered_by_span.append(rendered)
        pieces.append(rendered)
        cursor = span.end
    if cursor < len(raw_text):
        pieces.append(raw_text[cursor:])
    display_text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", " ".join("".join(pieces).split()).strip())
    return display_text, rendered_by_span, span_offset


def _build_citation_ref(
    anchor: CitationAnchor, ctx: CitationRenderContext, span_offset: int
) -> tuple[DraftCitationRef, str, int]:
    rec = ctx.records_by_id.get(anchor.source_id)
    item = MarkerItem(
        anchor.source_id,
        anchor.page or "",
        primary_author=anchor.primary_author or "",
        primary_year=anchor.primary_year or "",
    )
    item_span = MarkerSpan(
        0, 0, "parenthetical", (item,), anchor.raw_marker or f"[@{anchor.source_id}]"
    )
    formatted = ctx.render_span(item_span, span_offset)
    title = ""
    summary = ""
    if rec is not None:
        raw_title = (
            rec.translated_title
            if ctx.use_localized and rec.translated_title.strip()
            else rec.title
        )
        title = ctx.scrub_text(raw_title)
        summary = (
            ctx.scrub_text(rec.summary_localized.strip())
            if ctx.use_localized and rec.summary_localized.strip()
            else ""
        )
    pdf_page_index, pdf_total_pages = resolve_citation_pdf_page(
        anchor.source_id,
        anchor.page,
        pdf_page_maps_by_id=ctx.pdf_page_maps_by_id,
        pdf_total_pages_by_id=ctx.pdf_total_pages_by_id,
        strip_forbidden_fn=partial(default_scrub_text, allow_multiline_ws=False),
    )
    ref = DraftCitationRef(
        source_id=anchor.source_id,
        formatted=ctx.scrub_text(formatted),
        page=ctx.scrub_text(anchor.page) if anchor.page else None,
        title=title,
        summary=summary,
        excerpt=record_excerpt(rec, truncate_first=False, scrub_text=ctx.scrub_text),
        pdf_page_index=pdf_page_index,
        pdf_total_pages=pdf_total_pages,
    )
    return ref, formatted, span_offset + 1


def format_sentence_citations(
    sent: SentenceUnit,
    ctx: CitationRenderContext,
    span_offset: int,
) -> tuple[str, str, tuple[DraftCitationRef, ...], int]:
    """Return ``(display_text, citation_summary, citations, next_span_offset)``."""
    raw_text = sent.text
    display_text, rendered_by_span, span_offset = _render_sentence_display(
        raw_text, ctx, span_offset
    )
    anchors: Sequence[CitationAnchor] = (
        sent.locked_citations if sent.locked_citations else extract_citation_anchors(raw_text)
    )
    citations: list[DraftCitationRef] = []
    formatted_seen: list[str] = []
    seen_summary: set[str] = set()
    for anchor in anchors:
        ref, formatted, span_offset = _build_citation_ref(anchor, ctx, span_offset)
        citations.append(ref)
        if formatted and formatted not in seen_summary:
            seen_summary.add(formatted)
            formatted_seen.append(formatted)
    if not formatted_seen and rendered_by_span:
        for rendered in rendered_by_span:
            if rendered and rendered not in seen_summary:
                seen_summary.add(rendered)
                formatted_seen.append(rendered)
    cleaned_display = ctx.scrub_text(display_text, allow_multiline_ws=False)
    return cleaned_display, "; ".join(formatted_seen), tuple(citations), span_offset


@dataclass(frozen=True)
class _SentenceIndex:
    actual_sents_by_sec: Mapping[str, set[str]]
    sent_texts_by_sec: Mapping[str, list[tuple[str, str]]]
    first_drafted_target: tuple[str, str] | None

    @classmethod
    def from_manuscript(cls, manuscript: ManuscriptIR) -> _SentenceIndex:
        actual_by_sec: dict[str, set[str]] = {}
        texts_by_sec: dict[str, list[tuple[str, str]]] = {}
        first_target: tuple[str, str] | None = None
        for sec in manuscript.sections:
            entries = [(s.sentence_id, s.text) for p in sec.paragraphs for s in p]
            if entries:
                actual_by_sec[sec.section_id] = {sid for sid, _ in entries}
                texts_by_sec[sec.section_id] = entries
                if first_target is None:
                    first_target = (sec.section_id, entries[0][0])
        return cls(actual_by_sec, texts_by_sec, first_target)

    def resolve(
        self, sec_id: str, sent_id: str | None, excerpt: str = ""
    ) -> tuple[str, str] | None:
        if sent_id and sent_id in self.actual_sents_by_sec.get(sec_id, ()):
            return (sec_id, sent_id)
        sec_entries = self.sent_texts_by_sec.get(sec_id, [])
        if sec_entries:
            if excerpt.strip():
                needle = excerpt.strip().casefold()
                for candidate_id, candidate_text in sec_entries:
                    if needle in candidate_text.casefold():
                        return (sec_id, candidate_id)
            return (sec_id, sec_entries[0][0])
        return self.first_drafted_target


def _collect_reviewer_notes(
    index: _SentenceIndex,
    verdict: ReviewVerdict,
    notes_by_key: dict[tuple[str, str], list[DraftSentenceNote]],
    scrub_text: TextScrubber,
) -> int:
    count = 0
    for cs_note in actionable_claim_support_notes(verdict.claim_support_notes):
        target = index.resolve(cs_note.section_id, cs_note.sentence_id, cs_note.essay_claim)
        if target is None:
            continue
        notes_by_key.setdefault(target, []).append(
            DraftSentenceNote(
                source_kind="reviewer",
                severity="blocker" if cs_note.severity == "blocker" else "advisory",
                label="Claim support note",
                detail=scrub_text(cs_note.essay_claim),
                source_says=scrub_text(cs_note.source_says),
                suggested_fix=scrub_text(cs_note.suggested_fix),
                source_id=cs_note.source_id,
            )
        )
        count += 1
    for ticket in verdict.revision_tickets:
        if ticket.status != "open":
            continue
        target = index.resolve(ticket.section_id, ticket.sentence_id, ticket.excerpt)
        if target is None:
            continue
        notes_by_key.setdefault(target, []).append(
            DraftSentenceNote(
                source_kind="reviewer",
                severity="blocker",
                label="Revision needed",
                detail=scrub_text(ticket.reason),
                source_says="",
                suggested_fix=scrub_text(ticket.suggested_action),
                source_id=None,
            )
        )
        count += 1
    return count


def _first_source_id(raw_sids: object) -> str | None:
    if not isinstance(raw_sids, (list, tuple)):
        return None
    return next((s.strip() for s in raw_sids if isinstance(s, str) and s.strip()), None)


def _collect_decision_notes(
    index: _SentenceIndex,
    decision_details: Mapping[str, Any],
    records_by_id: Mapping[str, EvidenceRecord],
    notes_by_key: dict[tuple[str, str], list[DraftSentenceNote]],
    scrub_text: TextScrubber,
) -> int:
    raw_draft = decision_details.get("draft_items")
    if not isinstance(raw_draft, (list, tuple)):
        return 0
    count = 0
    for entry in raw_draft:
        if not isinstance(entry, Mapping):
            continue
        v_label = str(entry.get("verdict", "")).strip().lower()
        if not v_label or v_label == "supported":
            continue
        sec_id = str(entry.get("section_id", "")).strip()
        sent_id = str(entry.get("sentence_id", "")).strip()
        if not sec_id or not sent_id:
            continue
        target = index.resolve(sec_id, sent_id)
        if target is None:
            continue
        label, sev_str = _DECISION_LABELS.get(v_label, ("Needs a closer look", "advisory"))
        first_sid = _first_source_id(entry.get("source_ids"))
        rec = records_by_id.get(first_sid) if first_sid else None
        detail = (
            f"Checked against {short_citation_for_record(rec, first_sid)}." if first_sid else ""
        )
        notes_by_key.setdefault(target, []).append(
            DraftSentenceNote(
                source_kind="decision_model",
                severity="blocker" if sev_str == "blocker" else "advisory",
                label=label,
                detail=scrub_text(detail),
                source_says=record_excerpt(rec, truncate_first=True, scrub_text=scrub_text),
                suggested_fix="",
                source_id=first_sid,
            )
        )
        count += 1
    return count


def attach_exact_hash_notes(
    manuscript: ManuscriptIR,
    verdict: ReviewVerdict | None,
    decision_details: Mapping[str, Any] | None,
    records_by_id: Mapping[str, EvidenceRecord],
    *,
    scrub_text: TextScrubber = default_scrub_text,
) -> tuple[dict[tuple[str, str], list[DraftSentenceNote]], int, int]:
    """Attach Reviewer and Decision Model notes strictly matching ``manuscript.ir_sha256``."""
    notes_by_key: dict[tuple[str, str], list[DraftSentenceNote]] = {}
    index = _SentenceIndex.from_manuscript(manuscript)
    reviewer_count = 0
    if verdict is not None and verdict.ir_sha256 == manuscript.ir_sha256:
        reviewer_count = _collect_reviewer_notes(index, verdict, notes_by_key, scrub_text)
    decision_count = 0
    if isinstance(decision_details, Mapping):
        decision_count = _collect_decision_notes(
            index, decision_details, records_by_id, notes_by_key, scrub_text
        )
    return notes_by_key, reviewer_count, decision_count
