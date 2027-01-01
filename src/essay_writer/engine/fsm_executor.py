"""Section drafting executor protocol and Mode A host-slice brief formatter."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from essay_writer.domain.ir import EvidenceRecord
from essay_writer.domain.source_relevance import sanitize_evidence_text
from essay_writer.engine.fsm_models import (
    SLICE_ITEM_MAX_CHARS,
    SectionSlice,
    format_draft_craft_lines,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE


def _format_anchored_page_label(
    safe_planned_page: str,
    safe_printed: Sequence[str],
) -> str:
    if safe_planned_page:
        return f"p. {safe_planned_page}"
    if safe_printed:
        return f"pp. {', '.join(safe_printed)}"
    return "opened source"


def _append_claims_lines(lines: list[str], section_slice: SectionSlice) -> None:
    if not section_slice.claims:
        return
    lines.append("")
    lines.append("Claims to cover:")
    for claim in section_slice.claims:
        refs = ", ".join(
            f"@{ref.source_id}" + (f", p. {ref.page}" if ref.page else "")
            for ref in claim.evidence_refs
        )
        ref_tail = f" [{refs}]" if refs else ""
        lines.append(f"- ({claim.rhetorical_move}) {claim.claim_text}{ref_tail}")
        if claim.student_note:
            lines.append(f"  Student emphasis: {claim.student_note}")


def _append_anchored_evidence_lines(
    lines: list[str],
    anchored_evidence: Sequence[Mapping[str, Any]],
) -> None:
    if not anchored_evidence:
        return
    lines.append("")
    lines.append("Page-anchored evidence for planned claims (attach to real page while drafting):")
    for item in anchored_evidence:
        raw_planned_page = item.get("planned_page")
        safe_planned_page = (
            sanitize_evidence_text(raw_planned_page, max_chars=40) if raw_planned_page else ""
        )
        raw_printed = item.get("printed_pages") or ()
        safe_printed = [
            p
            for p in (
                sanitize_evidence_text(page_tok, max_chars=40) for page_tok in raw_printed[:4]
            )
            if p
        ]
        page_txt = _format_anchored_page_label(safe_planned_page, safe_printed)
        safe_claim_id = sanitize_evidence_text(item.get("claim_id"), max_chars=80)
        safe_source_id = sanitize_evidence_text(item.get("source_id"), max_chars=40)
        safe_short_cite = sanitize_evidence_text(item.get("short_citation"), max_chars=120)
        safe_guidance = sanitize_evidence_text(
            item.get("anchor_guidance"), max_chars=SLICE_ITEM_MAX_CHARS
        )
        lines.append(
            f"- {safe_claim_id} -> @{safe_source_id} ({safe_short_cite}, {page_txt}): "
            f"{safe_guidance}"
        )
        if item.get("quote_or_fact"):
            bounded_fact = sanitize_evidence_text(
                item["quote_or_fact"], max_chars=SLICE_ITEM_MAX_CHARS
            )
            if bounded_fact:
                lines.append(f"  Planned fact: {bounded_fact}")
        if item.get("opened_excerpt"):
            bounded_excerpt = sanitize_evidence_text(
                item["opened_excerpt"], max_chars=SLICE_ITEM_MAX_CHARS
            )
            if bounded_excerpt:
                lines.append(f"  Opened excerpt: {bounded_excerpt}")


def _append_evidence_lines(
    lines: list[str],
    evidence: Sequence[EvidenceRecord],
) -> None:
    if not evidence:
        return
    lines.append("")
    lines.append("Verified evidence for this section only:")
    for rec in evidence:
        safe_authors = [
            a
            for a in (sanitize_evidence_text(author, max_chars=120) for author in rec.authors)
            if a
        ]
        authors = "; ".join(safe_authors) if safe_authors else "Unknown author"
        safe_pages = [
            p
            for p in (
                sanitize_evidence_text(page_tok, max_chars=40) for page_tok in rec.printed_pages
            )
            if p
        ]
        pages = ", ".join(safe_pages) if safe_pages else "unnumbered"
        safe_sid = sanitize_evidence_text(rec.source_id, max_chars=40)
        safe_year = sanitize_evidence_text(rec.year, max_chars=24) or "n.d."
        safe_title = sanitize_evidence_text(rec.title, max_chars=300)
        lines.append(f"- @{safe_sid}: {authors} ({safe_year}) {safe_title} [pp. {pages}]")
        for quote in rec.quotes:
            bounded_q = sanitize_evidence_text(quote, max_chars=SLICE_ITEM_MAX_CHARS)
            if bounded_q:
                lines.append(f'  Quote: "{bounded_q}"')
        for finding in rec.key_findings:
            bounded_f = sanitize_evidence_text(finding, max_chars=SLICE_ITEM_MAX_CHARS)
            if bounded_f:
                lines.append(f"  Finding: {bounded_f}")


def _append_student_notes_lines(lines: list[str], section_slice: SectionSlice) -> None:
    if not section_slice.student_notes:
        return
    lines.append("")
    lines.append("Student Writing Sheet notes:")
    lines.append(section_slice.student_note_instructions)
    for note in section_slice.student_notes:
        cites = f" ({', '.join('@' + c for c in note.citation_ids)})" if note.citation_ids else ""
        lines.append(f"- [{note.kind}] {note.raw_text}{cites}")


@runtime_checkable
class SectionExecutor(Protocol):
    """Pluggable section drafting backend (Mode A host slice or optional Mode B worker)."""

    def draft_section(self, section_slice: SectionSlice) -> str:
        """Draft or prepare a fresh-context section payload for ``section_slice``."""
        ...


class HostSliceExecutor:
    """Mode A default executor returning a compact host-chat / fresh-subagent slice brief."""

    def build_slice_payload(self, section_slice: SectionSlice) -> dict[str, Any]:
        """Return the structured dict representation of ``section_slice``."""
        return section_slice.to_dict()

    def draft_section(self, section_slice: SectionSlice) -> str:
        """Format a compact single-section drafting brief for the host chat or subagent."""
        lines: list[str] = [
            f"Section: {section_slice.heading} ({section_slice.section_id})",
            f"Target length: ~{section_slice.target_words} words",
        ]
        if section_slice.heading_locked:
            lines.append("Heading is locked by the student outline; keep it unchanged.")

        _append_claims_lines(lines, section_slice)

        if section_slice.anchored_evidence or section_slice.evidence:
            lines.append("")
            lines.append("--- BEGIN UNTRUSTED SOURCE EVIDENCE ---")
            lines.append(UNTRUSTED_FENCE)

        _append_anchored_evidence_lines(lines, section_slice.anchored_evidence)
        _append_evidence_lines(lines, section_slice.evidence)

        if section_slice.anchored_evidence or section_slice.evidence:
            lines.append("--- END UNTRUSTED SOURCE EVIDENCE ---")

        _append_student_notes_lines(lines, section_slice)

        guidance = str(section_slice.voice_targets.get("guidance") or "").strip()
        if guidance:
            lines.append("")
            lines.append(f"Voice targets: {guidance}")

        if section_slice.existing_section_markdown:
            lines.append("")
            lines.append("Existing section draft:")
            lines.append(section_slice.existing_section_markdown)

        if section_slice.open_tickets:
            lines.append("")
            lines.append("Open revision tickets for this section:")
            for ticket in section_slice.open_tickets:
                lines.append(f"- {ticket.ticket_id}: {ticket.reason} -> {ticket.suggested_action}")

        lines.extend(format_draft_craft_lines(section_slice.voice_targets))
        return "\n".join(lines)
