"""Explicit 5-phase state machine and fresh section-slice engine for essay-writer vNext.

Phase transitions are deterministically derived solely from persisted ``sequence.db``
state — never from chat history — so multi-day pauses and sudden laptop shutdowns
resume cleanly in any fresh conversation.

Zero MCP transport or server imports.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final, Protocol, runtime_checkable

from essay_writer.domain.claim_audit import find_unanchored_citations, short_citation_for_record
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
    ManuscriptIR,
    PendingAction,
    RevisionActor,
    RevisionDiff,
    RevisionTicket,
    SectionIR,
    StudentSeedNote,
    StylometricProfile,
    VisualBlock,
    content_sha256,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.domain.source_relevance import extract_best_passage, sanitize_evidence_text
from essay_writer.domain.stylometry import (
    blend_profiles,
    compute_stylometric_profile,
    recommended_writing_sheet_points,
    standard_profile,
)
from essay_writer.domain.stylometry_cleaning import contains_cjk, scrub_excerpt
from essay_writer.engine.evidence_verify import (
    evidence_files_fingerprint,
    load_verified_source_texts,
)
from essay_writer.engine.gates import GateReport
from essay_writer.engine.sequence_eval import SequenceEvaluation, evaluate_sequence
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import SequenceStore, WritingSheetStatus
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile


class WorkflowGateError(ValueError):
    """Structured student-stop refusal raised when a required confirmation stop is pending."""

    def __init__(self, code: str, message: str, *, next_step: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step


class Phase(StrEnum):
    """Canonical workflow states for essay-writer vNext."""

    INGEST_CONTRACT = "INGEST_CONTRACT"
    EVIDENCE_GRAPH = "EVIDENCE_GRAPH"
    MICRO_SHEET_AND_DRAFTING = "MICRO_SHEET_AND_DRAFTING"
    VERIFY_AND_REVISE = "VERIFY_AND_REVISE"
    COMPILE = "COMPILE"
    COMPLETE = "COMPLETE"


PHASE_ORDER: Final[tuple[Phase, ...]] = (
    Phase.INGEST_CONTRACT,
    Phase.EVIDENCE_GRAPH,
    Phase.MICRO_SHEET_AND_DRAFTING,
    Phase.VERIFY_AND_REVISE,
    Phase.COMPILE,
    Phase.COMPLETE,
)

STUDENT_NOTE_INSTRUCTIONS: Final[str] = (
    "Preserve the student's argument order, concrete examples, and @S# citation anchors. "
    "For bullet notes: expand into plain, grammatical sentences within the student's register. "
    "For rough or broken sentences: apply minimal grammar repair only without inflating vocabulary. "
    "For complete readable sentences: keep intact unless factual or citation repair is required. "
    "For notes written in Chinese, Cantonese, or mixed Chinglish: express the student's exact point "
    "in plain, natural academic English within the student's voice register while preserving "
    "argument order, concrete examples, and @S# anchors."
)

_SECTION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:sec|section)[-_ ]+", re.IGNORECASE)
_SLUG_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_]+")
_POSITIONAL_SEC_RE: Final[re.Pattern[str]] = re.compile(r"^sec[-_]?(\d+)$", re.IGNORECASE)
_SLICE_ITEM_MAX_CHARS: Final[int] = 400
_SLICE_TOTAL_EVIDENCE_CHARS: Final[int] = 1_600


def _resolve_profile(store: SequenceStore) -> StylometricProfile | None:
    """Load the sequence profile, falling back to the student's saved global voice profile."""
    profile = store.load_profile()
    if profile is not None:
        return profile
    return load_saved_stylometric_profile()


def _canonicalize_seed_notes(
    notes: tuple[StudentSeedNote, ...],
    *,
    claim_graph: ClaimGraph | None,
    contract: AssignmentContract | None,
) -> tuple[StudentSeedNote, ...]:
    """Map heading/slug/positional seed section_ids onto planned ClaimGraph section_ids."""
    planned_ids = _planned_section_ids(claim_graph)
    if not planned_ids:
        return notes
    planned_set = set(planned_ids)
    headings = {
        sid: _resolve_section_heading(
            sid,
            existing_section=None,
            planned_ids=planned_ids,
            contract=contract,
        )[0]
        for sid in planned_ids
    }
    resolved: list[StudentSeedNote] = []
    for note in notes:
        raw_sid = note.section_id.strip()
        if raw_sid in planned_set or raw_sid.casefold() in {"general", "unassigned"}:
            resolved.append(note)
            continue
        matched_sid: str | None = None
        for sid in planned_ids:
            heading = headings[sid]
            if heading and (
                raw_sid.casefold() == heading.casefold()
                or _normalize_slug(raw_sid) == _normalize_slug(heading)
            ):
                matched_sid = sid
                break
        if matched_sid is None:
            pos_m = _POSITIONAL_SEC_RE.fullmatch(raw_sid)
            if pos_m is not None:
                pos = int(pos_m.group(1))
                if 1 <= pos <= len(planned_ids):
                    matched_sid = planned_ids[pos - 1]
        if matched_sid is not None:
            resolved.append(
                StudentSeedNote(
                    note_id=note.note_id,
                    section_id=matched_sid,
                    kind=note.kind,
                    raw_text=note.raw_text,
                    citation_ids=note.citation_ids,
                )
            )
        else:
            resolved.append(note)
    return tuple(resolved)


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _planned_section_ids(claim_graph: ClaimGraph | None) -> tuple[str, ...]:
    if claim_graph is None:
        return ()
    return tuple(dict.fromkeys(node.section_id for node in claim_graph.nodes))


def _section_has_prose(section: SectionIR) -> bool:
    return any(unit.text.strip() for para in section.paragraphs for unit in para)


def _drafted_section_ids(manuscript: ManuscriptIR | None) -> tuple[str, ...]:
    if manuscript is None:
        return ()
    return tuple(sec.section_id for sec in manuscript.sections if _section_has_prose(sec))


def _section_markdown(section: SectionIR) -> str:
    blocks: list[str] = []
    for para in section.paragraphs:
        joined = " ".join(unit.text.strip() for unit in para if unit.text.strip())
        if joined:
            blocks.append(joined)
    return "\n\n".join(blocks)


def _normalize_slug(text: str) -> str:
    cleaned = _SECTION_PREFIX_RE.sub("", text.strip())
    cleaned = _SLUG_SEP_RE.sub(" ", cleaned)
    return " ".join(cleaned.split()).casefold()


def _humanize_section_id(section_id: str) -> str:
    cleaned = _SECTION_PREFIX_RE.sub("", section_id.strip())
    words = _SLUG_SEP_RE.sub(" ", cleaned).strip()
    return words.title() if words else section_id.strip()


def _resolve_section_heading(
    section_id: str,
    *,
    existing_section: SectionIR | None,
    planned_ids: Sequence[str],
    contract: AssignmentContract | None,
) -> tuple[str, bool]:
    if existing_section is not None:
        return existing_section.heading, existing_section.heading_locked_by_outline

    if contract is not None and contract.required_headings:
        target_slug = _normalize_slug(section_id)
        for req in contract.required_headings:
            if _normalize_slug(req) == target_slug:
                return req, False
        if section_id in planned_ids:
            idx = list(planned_ids).index(section_id)
            if idx < len(contract.required_headings):
                return contract.required_headings[idx], False

    return _humanize_section_id(section_id), False


def _seed_note_matches_section(
    note: StudentSeedNote,
    section_id: str,
    heading: str,
) -> bool:
    if note.section_id == section_id:
        return True
    note_folded = note.section_id.strip().casefold()
    if note_folded in {"general", "unassigned"}:
        return True
    if heading.strip():
        if note_folded == heading.strip().casefold():
            return True
        if _normalize_slug(note.section_id) == _normalize_slug(heading):
            return True
    return False


def _allocate_target_words(
    section_id: str,
    *,
    claim_graph: ClaimGraph | None,
    contract: AssignmentContract | None,
) -> int:
    total_target = contract.word_band.target_words if contract is not None else 1000
    if claim_graph is None or not claim_graph.nodes:
        return max(50, total_target)
    total_claims = len(claim_graph.nodes)
    sec_claims = sum(1 for node in claim_graph.nodes if node.section_id == section_id)
    if sec_claims == 0:
        sec_count = max(1, len(_planned_section_ids(claim_graph)))
        return max(50, round(total_target / sec_count))
    return max(50, round(total_target * (sec_claims / total_claims)))


def _build_voice_targets(profile: StylometricProfile | None) -> Mapping[str, Any]:
    active = profile if profile is not None else standard_profile()
    low_len = max(6, round(active.sentence_len_mean - max(active.sentence_len_std, 3.0)))
    high_len = max(low_len + 4, round(active.sentence_len_mean + max(active.sentence_len_std, 4.0)))
    guidance = (
        f"Match the student's {active.mode} register: vary sentence length naturally around "
        f"{low_len}-{high_len} words (mean ~{active.sentence_len_mean:.1f}, "
        f"std ~{active.sentence_len_std:.1f}), keep nominalizations near "
        f"{active.nominalization_rate:.1f}% or lower, avoid repetitive discourse crutches "
        "(Furthermore/Moreover/pivotal/delve/not-X-but-Y), and keep citations in @S# markers only."
    )
    return MappingProxyType(
        {
            "mode": active.mode,
            "sentence_len_mean": active.sentence_len_mean,
            "sentence_len_std": active.sentence_len_std,
            "clause_depth_mean": active.clause_depth_mean,
            "nominalization_rate": active.nominalization_rate,
            "discourse_marker_rate": active.discourse_marker_rate,
            "passive_voice_ratio": active.passive_voice_ratio,
            "integral_citation_ratio": active.integral_citation_ratio,
            "long_word_rate": active.long_word_rate,
            "scrubbed_excerpts": active.scrubbed_excerpts,
            "guidance": guidance,
        }
    )


def _open_revision_tickets(store: SequenceStore) -> tuple[RevisionTicket, ...]:
    verdict = store.load_latest_review_verdict()
    if verdict is None:
        return ()
    return tuple(ticket for ticket in verdict.revision_tickets if ticket.status == "open")


@dataclass(frozen=True)
class ResumeSnapshot:
    """Crash- and multi-day-safe progress snapshot reconstructed from ``sequence.db``."""

    sequence_id: str
    current_phase: Phase
    completed_phases: tuple[Phase, ...]
    drafted_section_ids: tuple[str, ...]
    remaining_section_ids: tuple[str, ...]
    pending_actions: tuple[PendingAction, ...]
    open_revision_tickets: tuple[RevisionTicket, ...]
    latest_ir_sha256: str | None
    review_passed_for_current_ir: bool
    recommended_sheet_points: int | None
    next_action_summary: str
    plan_approved: bool = False
    writing_sheet_status: WritingSheetStatus = "pending"
    draft_approved_for_compile: bool = False
    draft_status: str = "no_draft"
    compiled_deliverables: Mapping[str, str] = MappingProxyType({})
    version_archived: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence_id": self.sequence_id,
            "current_phase": self.current_phase.value,
            "completed_phases": [phase.value for phase in self.completed_phases],
            "drafted_section_ids": list(self.drafted_section_ids),
            "remaining_section_ids": list(self.remaining_section_ids),
            "pending_actions": [action.to_dict() for action in self.pending_actions],
            "open_revision_tickets": [ticket.to_dict() for ticket in self.open_revision_tickets],
            "latest_ir_sha256": self.latest_ir_sha256,
            "review_passed_for_current_ir": self.review_passed_for_current_ir,
            "recommended_sheet_points": self.recommended_sheet_points,
            "next_action_summary": self.next_action_summary,
            "plan_approved": self.plan_approved,
            "writing_sheet_status": self.writing_sheet_status,
            "draft_approved_for_compile": self.draft_approved_for_compile,
            "draft_status": self.draft_status,
            "compiled_deliverables": dict(self.compiled_deliverables),
            "version_archived": self.version_archived,
        }


@dataclass(frozen=True)
class SectionSlice:
    """Minimal fresh-context payload for drafting or revising a single section."""

    section_id: str
    heading: str
    heading_locked: bool
    target_words: int
    claims: tuple[ClaimNode, ...]
    evidence: tuple[EvidenceRecord, ...]
    student_notes: tuple[StudentSeedNote, ...]
    student_note_instructions: str
    voice_targets: Mapping[str, Any]
    existing_section_markdown: str | None = None
    open_tickets: tuple[RevisionTicket, ...] = ()
    anchored_evidence: tuple[Mapping[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        voice_dict = dict(self.voice_targets)
        excerpts = voice_dict.get("scrubbed_excerpts")
        if isinstance(excerpts, tuple):
            voice_dict["scrubbed_excerpts"] = list(excerpts)
        anchored_list: list[dict[str, Any]] = []
        for entry in self.anchored_evidence:
            unwrapped: dict[str, Any] = {}
            for k, v in entry.items():
                unwrapped[k] = list(v) if isinstance(v, tuple) else v
            anchored_list.append(unwrapped)
        claims_list: list[dict[str, Any]] = []
        for claim in self.claims:
            c_dict = claim.to_dict()
            c_dict["claim_text"] = sanitize_evidence_text(claim.claim_text, max_chars=1_000)
            c_dict["student_note"] = (
                sanitize_evidence_text(claim.student_note, max_chars=1_000)
                if claim.student_note
                else None
            )
            c_dict["evidence_refs"] = [
                {
                    "source_id": sanitize_evidence_text(ref.source_id, max_chars=40),
                    "page": sanitize_evidence_text(ref.page, max_chars=40) if ref.page else None,
                    "quote_or_fact": sanitize_evidence_text(
                        ref.quote_or_fact, max_chars=_SLICE_ITEM_MAX_CHARS
                    ),
                }
                for ref in claim.evidence_refs
            ]
            claims_list.append(c_dict)
        return {
            "section_id": self.section_id,
            "heading": self.heading,
            "heading_locked": self.heading_locked,
            "target_words": self.target_words,
            "claims": claims_list,
            "evidence": [rec.to_dict() for rec in self.evidence],
            "anchored_evidence": anchored_list,
            "student_notes": [note.to_dict() for note in self.student_notes],
            "student_note_instructions": self.student_note_instructions,
            "voice_targets": voice_dict,
            "existing_section_markdown": self.existing_section_markdown,
            "open_tickets": [ticket.to_dict() for ticket in self.open_tickets],
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
        }


@dataclass(frozen=True)
class CommitSectionResult:
    """Outcome of committing one drafted or revised section into ``sequence.db``."""

    manuscript: ManuscriptIR
    gate_report: GateReport
    phase: Phase
    polish_highlights: tuple[GateFinding, ...]
    draft_status: str = "draft_awaiting_student_approval"
    student_approved: bool = False
    actor: RevisionActor = "assistant"
    unanchored_citation_notes: tuple[Mapping[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        unanchored_list: list[dict[str, Any]] = []
        for entry in self.unanchored_citation_notes:
            unwrapped: dict[str, Any] = {}
            for k, v in entry.items():
                unwrapped[k] = list(v) if isinstance(v, tuple) else v
            unanchored_list.append(unwrapped)
        return {
            "manuscript": self.manuscript.to_dict(),
            "gate_report": self.gate_report.to_dict(),
            "phase": self.phase.value,
            "polish_highlights": [finding.to_dict() for finding in self.polish_highlights],
            "draft_status": self.draft_status,
            "student_approved": self.student_approved,
            "actor": self.actor,
            "unanchored_citation_notes": unanchored_list,
        }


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

        if section_slice.claims:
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

        if section_slice.anchored_evidence or section_slice.evidence:
            lines.append("")
            lines.append("--- BEGIN UNTRUSTED SOURCE EVIDENCE ---")
            lines.append(UNTRUSTED_FENCE)

        if section_slice.anchored_evidence:
            lines.append("")
            lines.append(
                "Page-anchored evidence for planned claims (attach to real page while drafting):"
            )
            for item in section_slice.anchored_evidence:
                raw_planned_page = item.get("planned_page")
                safe_planned_page = (
                    sanitize_evidence_text(raw_planned_page, max_chars=40)
                    if raw_planned_page
                    else ""
                )
                raw_printed = item.get("printed_pages") or ()
                safe_printed = [
                    p
                    for p in (
                        sanitize_evidence_text(page_tok, max_chars=40)
                        for page_tok in raw_printed[:4]
                    )
                    if p
                ]
                page_txt = (
                    f"p. {safe_planned_page}"
                    if safe_planned_page
                    else (f"pp. {', '.join(safe_printed)}" if safe_printed else "opened source")
                )
                safe_claim_id = sanitize_evidence_text(item.get("claim_id"), max_chars=80)
                safe_source_id = sanitize_evidence_text(item.get("source_id"), max_chars=40)
                safe_short_cite = sanitize_evidence_text(item.get("short_citation"), max_chars=120)
                safe_guidance = sanitize_evidence_text(
                    item.get("anchor_guidance"), max_chars=_SLICE_ITEM_MAX_CHARS
                )
                lines.append(
                    f"- {safe_claim_id} -> @{safe_source_id} ({safe_short_cite}, {page_txt}): "
                    f"{safe_guidance}"
                )
                if item.get("quote_or_fact"):
                    bounded_fact = sanitize_evidence_text(
                        item["quote_or_fact"], max_chars=_SLICE_ITEM_MAX_CHARS
                    )
                    if bounded_fact:
                        lines.append(f"  Planned fact: {bounded_fact}")
                if item.get("opened_excerpt"):
                    bounded_excerpt = sanitize_evidence_text(
                        item["opened_excerpt"], max_chars=_SLICE_ITEM_MAX_CHARS
                    )
                    if bounded_excerpt:
                        lines.append(f"  Opened excerpt: {bounded_excerpt}")

        if section_slice.evidence:
            lines.append("")
            lines.append("Verified evidence for this section only:")
            for rec in section_slice.evidence:
                safe_authors = [
                    a
                    for a in (
                        sanitize_evidence_text(author, max_chars=120) for author in rec.authors
                    )
                    if a
                ]
                authors = "; ".join(safe_authors) if safe_authors else "Unknown author"
                safe_pages = [
                    p
                    for p in (
                        sanitize_evidence_text(page_tok, max_chars=40)
                        for page_tok in rec.printed_pages
                    )
                    if p
                ]
                pages = ", ".join(safe_pages) if safe_pages else "unnumbered"
                safe_sid = sanitize_evidence_text(rec.source_id, max_chars=40)
                safe_year = sanitize_evidence_text(rec.year, max_chars=24) or "n.d."
                safe_title = sanitize_evidence_text(rec.title, max_chars=300)
                lines.append(f"- @{safe_sid}: {authors} ({safe_year}) {safe_title} [pp. {pages}]")
                for quote in rec.quotes:
                    bounded_q = sanitize_evidence_text(quote, max_chars=_SLICE_ITEM_MAX_CHARS)
                    if bounded_q:
                        lines.append(f'  Quote: "{bounded_q}"')
                for finding in rec.key_findings:
                    bounded_f = sanitize_evidence_text(finding, max_chars=_SLICE_ITEM_MAX_CHARS)
                    if bounded_f:
                        lines.append(f"  Finding: {bounded_f}")

        if section_slice.anchored_evidence or section_slice.evidence:
            lines.append("--- END UNTRUSTED SOURCE EVIDENCE ---")

        if section_slice.student_notes:
            lines.append("")
            lines.append("Student Writing Sheet notes:")
            lines.append(section_slice.student_note_instructions)
            for note in section_slice.student_notes:
                cites = (
                    f" ({', '.join('@' + c for c in note.citation_ids)})"
                    if note.citation_ids
                    else ""
                )
                lines.append(f"- [{note.kind}] {note.raw_text}{cites}")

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

        lines.append("")
        lines.append("Writing craft & visuals:")
        lines.append(
            "- Say the assignment question or scope once in the introduction; avoid restating it in body sections."
        )
        lines.append(
            "- Pair any cited figure or statistic with its scope or limit once, right where it is introduced."
        )
        lines.append(
            "- Give each cited paper its own concrete finding or method rather than stacking generic claims."
        )
        lines.append(
            "- End paragraphs and sections on earned results or synthesis, not hollow meta-signposting."
        )
        lines.append(
            "- Add a table or native Word chart (`visuals`) only when it clarifies a real cited comparison "
            "(choose `column` for discrete categories, `bar` for long labels, or `line` for ordered trends)."
        )

        return "\n".join(lines)


def compute_phase(
    store: SequenceStore,
    *,
    word_count_acknowledged: bool | None = None,
    evaluation: SequenceEvaluation | None = None,
) -> Phase:
    """Deterministically derive the current 5-phase FSM state from ``sequence.db`` facts only."""
    if store.is_version_archived():
        return Phase.COMPLETE

    contract = store.load_contract()
    if contract is None or store.is_contract_reopen_required():
        return Phase.INGEST_CONTRACT

    evidence = store.load_evidence()
    claim_graph = store.load_claim_graph()
    if evidence is None or claim_graph is None:
        return Phase.EVIDENCE_GRAPH
    if not store.is_plan_approved():
        return Phase.EVIDENCE_GRAPH

    if store.is_drafting_reopen_required():
        return Phase.MICRO_SHEET_AND_DRAFTING

    manuscript = store.load_latest_manuscript()
    if manuscript is None:
        return Phase.MICRO_SHEET_AND_DRAFTING

    planned_ids = _planned_section_ids(claim_graph)
    drafted_set = set(_drafted_section_ids(manuscript))
    if planned_ids:
        if any(sid not in drafted_set for sid in planned_ids):
            return Phase.MICRO_SHEET_AND_DRAFTING
    elif not drafted_set:
        return Phase.MICRO_SHEET_AND_DRAFTING

    expected_wc_ack = (
        store.is_word_count_acknowledged(manuscript.ir_sha256)
        if word_count_acknowledged is None
        else word_count_acknowledged
    )
    live_profile = _resolve_profile(store)
    gate_report: GateReport | None = None
    if (
        evaluation is not None
        and evaluation.essay_id == store.essay_id
        and evaluation.db_path == store.db_path
        and evaluation.gate_report is not None
        and evaluation.use_default_stylometry_profile is True
        and evaluation.word_count_acknowledged == expected_wc_ack
        and evaluation.manuscript is not None
        and evaluation.manuscript.ir_sha256 == manuscript.ir_sha256
        and evaluation.contract is not None
        and evaluation.contract.content_sha256() == contract.content_sha256()
        and evaluation.evidence is not None
        and evaluation.evidence.catalog_sha256 == evidence.catalog_sha256
        and evaluation.claim_graph == claim_graph
        and evaluation.profile == live_profile
        and evaluation.evidence_files_fingerprint
        == evidence_files_fingerprint(store.essay_id, evidence, base_dir=store.db_path.parent)
    ):
        gate_report = evaluation.gate_report
    else:
        fresh_eval = evaluate_sequence(
            store,
            word_count_acknowledged=expected_wc_ack,
        )
        gate_report = fresh_eval.gate_report
    if gate_report is None or not gate_report.passed:
        return Phase.VERIFY_AND_REVISE

    passing_verdict = store.load_passing_verdict_for(manuscript.ir_sha256)
    if (
        passing_verdict is None
        or not passing_verdict.passed
        or passing_verdict.reviewer_seat != "reviewer"
    ):
        return Phase.VERIFY_AND_REVISE

    if not store.is_draft_approved_for_compile(manuscript.ir_sha256):
        return Phase.VERIFY_AND_REVISE

    if store.is_compiled_for(manuscript.ir_sha256):
        return Phase.COMPLETE

    return Phase.COMPILE


def _build_next_action_summary(
    *,
    current_phase: Phase,
    drafted_ids: Sequence[str],
    remaining_ids: Sequence[str],
    pending_actions: Sequence[PendingAction],
    open_tickets: Sequence[RevisionTicket],
    recommended_points: int | None,
    has_evidence: bool,
    has_claim_graph: bool,
    plan_approved: bool,
    writing_sheet_status: WritingSheetStatus,
    review_passed: bool,
    draft_approved_for_compile: bool,
    gate_blockers_count: int,
    version_archived: bool = False,
) -> str:
    prefix = ""
    if pending_actions:
        first = pending_actions[0]
        count = len(pending_actions)
        noun = "preview" if count == 1 else "previews"
        prefix = (
            f"You have {count} unconfirmed {noun} waiting ({first.summary}). "
            "Confirm, tweak, or discard before continuing. "
        )

    if current_phase is Phase.INGEST_CONTRACT:
        return prefix + "Add your assignment brief and marking criteria to set the essay contract."

    if current_phase is Phase.EVIDENCE_GRAPH:
        if has_evidence and has_claim_graph and not plan_approved:
            return (
                prefix
                + "Review your assignment summary and section argument plan, then approve the plan to begin drafting."
            )
        return prefix + "Gather your opened sources and build the section argument plan."

    if current_phase is Phase.MICRO_SHEET_AND_DRAFTING:
        if writing_sheet_status == "pending":
            pts = recommended_points if recommended_points is not None else 3
            return (
                prefix
                + f"Jot {pts} quick rough points on your Micro Writing Sheet to anchor your voice "
                "(or explicitly skip it) before drafting the first section."
            )
        next_sec = remaining_ids[0] if remaining_ids else "the next section"
        total = len(drafted_ids) + len(remaining_ids)
        return (
            prefix
            + f"Draft the next remaining section ({next_sec}); {len(drafted_ids)} of {total} draft sections saved."
        )

    if current_phase is Phase.VERIFY_AND_REVISE:
        if gate_blockers_count > 0:
            noun = "issue" if gate_blockers_count == 1 else "issues"
            return (
                prefix
                + f"Fix {gate_blockers_count} required draft {noun} before running independent review."
            )
        if review_passed and not draft_approved_for_compile:
            return (
                prefix
                + "Independent review passed. Read the draft and approve it to create your final Word documents."
            )
        if open_tickets:
            noun = "note" if len(open_tickets) == 1 else "notes"
            return (
                prefix
                + f"Review {len(open_tickets)} open revision {noun}, then run independent review."
            )
        return prefix + "All draft sections are saved and checks pass. Run independent review next."

    if current_phase is Phase.COMPLETE:
        if version_archived:
            return (
                prefix
                + "This version is finished, compiled, and archived (read-only) so your approved "
                "Word file stays protected. Upload your edited Word file or start a new version "
                "to make changes."
            )
        return prefix + "Your final Word essay is compiled and ready to review and submit."

    return (
        prefix
        + "Independent review passed and you approved the draft. Compile the final Word documents when ready."
    )


def _derive_draft_status(
    *,
    drafted_ids: Sequence[str],
    remaining_ids: Sequence[str],
    review_passed: bool,
    draft_approved_for_compile: bool,
    compiled: bool = False,
    version_archived: bool = False,
) -> str:
    if version_archived:
        return "compiled"
    if not drafted_ids:
        return "no_draft"
    if remaining_ids:
        return "draft_in_progress"
    if compiled and review_passed and draft_approved_for_compile:
        return "compiled"
    if review_passed and draft_approved_for_compile:
        return "approved_for_compile"
    if review_passed:
        return "draft_awaiting_student_approval"
    return "draft_awaiting_review"


def resume_status(
    store: SequenceStore,
    *,
    word_count_acknowledged: bool | None = None,
) -> ResumeSnapshot:
    """Reconstruct complete workflow progress and surviving pending actions from ``sequence.db``."""
    contract = store.load_contract()
    evidence = store.load_evidence()
    claim_graph = store.load_claim_graph()
    manuscript = store.load_latest_manuscript()
    pending_actions = tuple(store.list_pending_tx())
    open_tickets = _open_revision_tickets(store)

    planned_ids = _planned_section_ids(claim_graph)
    drafted_ids = _drafted_section_ids(manuscript)
    drafted_set = set(drafted_ids)
    remaining_ids = tuple(sid for sid in planned_ids if sid not in drafted_set)

    plan_approved = store.is_plan_approved()
    writing_sheet_status = store.get_writing_sheet_status()

    latest_ir = manuscript.ir_sha256 if manuscript is not None else None
    passing_verdict = store.load_passing_verdict_for(latest_ir) if latest_ir is not None else None
    review_passed = (
        passing_verdict is not None
        and passing_verdict.passed
        and passing_verdict.reviewer_seat == "reviewer"
    )
    draft_approved = (
        store.is_draft_approved_for_compile(latest_ir) if latest_ir is not None else False
    )
    version_archived = store.is_version_archived()
    compiled = store.is_compiled_for(latest_ir) if latest_ir is not None else False
    compiled_deliverables = (
        MappingProxyType(store.load_compiled_deliverables(latest_ir))
        if (compiled or version_archived) and latest_ir is not None
        else MappingProxyType({})
    )

    evaluation: SequenceEvaluation | None = None
    gate_blockers_count = 0
    if (
        manuscript is not None
        and contract is not None
        and evidence is not None
        and not remaining_ids
    ):
        evaluation = evaluate_sequence(
            store,
            word_count_acknowledged=word_count_acknowledged,
        )
        if evaluation.gate_report is not None:
            gate_blockers_count = len(evaluation.gate_report.blockers)

    current_phase = compute_phase(
        store,
        word_count_acknowledged=word_count_acknowledged,
        evaluation=evaluation,
    )
    phase_idx = PHASE_ORDER.index(current_phase)
    completed_phases = PHASE_ORDER[:phase_idx]

    recommended_points = (
        recommended_writing_sheet_points(contract.word_band.target_words)
        if contract is not None
        else None
    )
    draft_status = _derive_draft_status(
        drafted_ids=drafted_ids,
        remaining_ids=remaining_ids,
        review_passed=review_passed,
        draft_approved_for_compile=draft_approved,
        compiled=compiled and current_phase is Phase.COMPLETE,
        version_archived=version_archived,
    )
    summary = _build_next_action_summary(
        current_phase=current_phase,
        drafted_ids=drafted_ids,
        remaining_ids=remaining_ids,
        pending_actions=pending_actions,
        open_tickets=open_tickets,
        recommended_points=recommended_points,
        has_evidence=evidence is not None,
        has_claim_graph=claim_graph is not None,
        plan_approved=plan_approved,
        writing_sheet_status=writing_sheet_status,
        review_passed=review_passed,
        draft_approved_for_compile=draft_approved,
        gate_blockers_count=gate_blockers_count,
        version_archived=version_archived,
    )

    return ResumeSnapshot(
        sequence_id=store.essay_id,
        current_phase=current_phase,
        completed_phases=completed_phases,
        drafted_section_ids=drafted_ids,
        remaining_section_ids=remaining_ids,
        pending_actions=pending_actions,
        open_revision_tickets=open_tickets,
        latest_ir_sha256=latest_ir,
        review_passed_for_current_ir=review_passed,
        recommended_sheet_points=recommended_points,
        next_action_summary=summary,
        plan_approved=plan_approved,
        writing_sheet_status=writing_sheet_status,
        draft_approved_for_compile=draft_approved,
        draft_status=draft_status,
        compiled_deliverables=compiled_deliverables,
        version_archived=version_archived,
    )


def _require_drafting_stops(
    store: SequenceStore,
    contract: AssignmentContract,
) -> None:
    """Enforce Stop 1 (plan approval) and Stop 3 (Micro Writing Sheet or explicit skip)."""
    if not store.is_plan_approved():
        raise WorkflowGateError(
            "plan-approval-required",
            "Your assignment summary and section argument plan need your approval before drafting begins.",
            next_step="Review the assignment summary and section argument plan, then approve the plan to unlock drafting.",
        )

    if store.get_writing_sheet_status() == "pending":
        pts = recommended_writing_sheet_points(contract.word_band.target_words)
        raise WorkflowGateError(
            "writing-sheet-required",
            (
                f"Before drafting starts, present the quick {pts}-point Micro Writing Sheet "
                "so the essay stays in the student's natural voice, or record an explicit skip."
            ),
            next_step=(
                f"Offer the {pts}-point Micro Writing Sheet and import the student's notes, "
                "or record an explicit student skip before starting the first section."
            ),
        )


def require_drafting_stops(
    store: SequenceStore,
    *,
    contract: AssignmentContract | None = None,
    claim_graph: ClaimGraph | None = None,
) -> None:
    """Enforce Stop 1 (plan approval) and Stop 3 (Micro Writing Sheet or explicit skip).

    Raises ``WorkflowGateError`` with ``plan-approval-required`` if the contract or claim
    graph is missing or unapproved, and ``writing-sheet-required`` while the Micro Writing
    Sheet decision is still pending.
    """
    active_contract = contract if contract is not None else store.load_contract()
    active_graph = claim_graph if claim_graph is not None else store.load_claim_graph()
    if active_contract is None and active_graph is None:
        raise WorkflowGateError(
            "plan-approval-required",
            "Save both your assignment summary and section argument plan before starting to draft.",
            next_step="Save the assignment brief summary and section argument plan, then approve the plan.",
        )
    if active_contract is None:
        raise WorkflowGateError(
            "plan-approval-required",
            "Save your assignment summary and approve the plan before starting to draft.",
            next_step="Save the assignment brief summary and approve the plan before starting to draft.",
        )
    if active_graph is None:
        raise WorkflowGateError(
            "plan-approval-required",
            "Save your section argument plan and approve the plan before starting to draft.",
            next_step="Save the section argument plan and approve it before starting to draft.",
        )
    _require_drafting_stops(store, active_contract)


def next_section_slice(
    store: SequenceStore,
    section_id: str | None = None,
) -> SectionSlice:
    """Build a minimal single-section context slice for fresh drafting or revision."""
    contract = store.load_contract()
    evidence_catalog = store.load_evidence()
    claim_graph = store.load_claim_graph()
    manuscript = store.load_latest_manuscript()
    profile = _resolve_profile(store)
    open_tickets_all = _open_revision_tickets(store)

    require_drafting_stops(store, contract=contract, claim_graph=claim_graph)

    planned_ids = _planned_section_ids(claim_graph)
    drafted_set = set(_drafted_section_ids(manuscript))
    sections_by_id = {sec.section_id: sec for sec in manuscript.sections} if manuscript else {}

    target_section_id: str
    if section_id is not None:
        cleaned = section_id.strip()
        if not cleaned:
            raise ValueError("section_id must be a non-empty string when provided.")
        if cleaned not in planned_ids and cleaned not in sections_by_id:
            raise ValueError(
                f"Section {cleaned!r} was not found in the saved ClaimGraph or ManuscriptIR."
            )
        target_section_id = cleaned
    else:
        if not planned_ids:
            raise ValueError("Cannot select the next section before a ClaimGraph is saved.")
        remaining = [sid for sid in planned_ids if sid not in drafted_set]
        if remaining:
            target_section_id = remaining[0]
        elif open_tickets_all:
            target_section_id = open_tickets_all[0].section_id
        else:
            raise ValueError(
                "All planned sections are already drafted; pass section_id to revise a section."
            )

    existing_sec = sections_by_id.get(target_section_id)
    heading, heading_locked = _resolve_section_heading(
        target_section_id,
        existing_section=existing_sec,
        planned_ids=planned_ids,
        contract=contract,
    )
    target_words = _allocate_target_words(
        target_section_id,
        claim_graph=claim_graph,
        contract=contract,
    )

    claims = (
        tuple(node for node in claim_graph.nodes if node.section_id == target_section_id)
        if claim_graph is not None
        else ()
    )
    student_notes = (
        tuple(
            note
            for note in manuscript.seed_notes
            if _seed_note_matches_section(note, target_section_id, heading)
        )
        if manuscript is not None
        else ()
    )

    referenced_sids: list[str] = []
    seen_sids: set[str] = set()
    for claim in claims:
        for ref in claim.evidence_refs:
            if ref.source_id not in seen_sids:
                seen_sids.add(ref.source_id)
                referenced_sids.append(ref.source_id)
    for note in student_notes:
        for cid in note.citation_ids:
            if cid not in seen_sids:
                seen_sids.add(cid)
                referenced_sids.append(cid)

    raw_section_evidence: tuple[EvidenceRecord, ...] = ()
    if evidence_catalog is not None and referenced_sids:
        matched: list[EvidenceRecord] = []
        for sid in referenced_sids:
            rec = evidence_catalog.get(sid)
            if rec is not None:
                matched.append(rec)
        raw_section_evidence = tuple(matched)

    needs_any_opened_text = False
    for claim in claims:
        for ref in claim.evidence_refs:
            rec = evidence_catalog.get(ref.source_id) if evidence_catalog is not None else None
            has_qof = bool(isinstance(ref.quote_or_fact, str) and ref.quote_or_fact.strip())
            has_rec_notes = bool(
                rec is not None
                and (any(f.strip() for f in rec.key_findings) or any(q.strip() for q in rec.quotes))
            )
            has_page = bool(isinstance(ref.page, str) and ref.page.strip())
            if (not has_qof and not has_rec_notes) or (has_page and not has_qof):
                needs_any_opened_text = True
                break
        if needs_any_opened_text:
            break

    opened_texts_by_id: Mapping[str, str] = {}
    if needs_any_opened_text and raw_section_evidence:
        try:
            loaded_sec = load_verified_source_texts(
                store.essay_id,
                EvidenceCatalog(records=raw_section_evidence),
                base_dir=store.db_path.parent,
                read_only=True,
            )
            opened_texts_by_id = loaded_sec.texts_by_source_id
        except (OSError, RuntimeError, ValueError):
            opened_texts_by_id = {}

    remaining_budget = _SLICE_TOTAL_EVIDENCE_CHARS

    def _take_bounded(raw_text: object) -> str:
        nonlocal remaining_budget
        if remaining_budget <= 0 or not isinstance(raw_text, str) or not raw_text.strip():
            return ""
        cap = min(_SLICE_ITEM_MAX_CHARS, remaining_budget)
        clipped = sanitize_evidence_text(raw_text, max_chars=cap)
        if not clipped:
            return ""
        remaining_budget = max(0, remaining_budget - len(clipped))
        return clipped

    # Pass 1: bound claim-level planned facts and best-effort opened excerpts first.
    anchored_drafts: list[tuple[ClaimNode, Any, EvidenceRecord | None, str, str]] = []
    for claim in claims:
        for ref in claim.evidence_refs:
            rec = evidence_catalog.get(ref.source_id) if evidence_catalog is not None else None
            bounded_qof = _take_bounded(ref.quote_or_fact)
            has_rec_notes = bool(
                rec is not None
                and (any(f.strip() for f in rec.key_findings) or any(q.strip() for q in rec.quotes))
            )
            has_page = bool(isinstance(ref.page, str) and ref.page.strip())
            needs_excerpt = (not bounded_qof and not has_rec_notes) or (
                has_page and not bounded_qof
            )
            bounded_excerpt = ""
            if needs_excerpt and remaining_budget > 0:
                src_text = opened_texts_by_id.get(ref.source_id)
                if isinstance(src_text, str) and src_text.strip():
                    passage = extract_best_passage(
                        src_text,
                        claim.claim_text,
                        page=ref.page,
                        max_chars=min(_SLICE_ITEM_MAX_CHARS, remaining_budget),
                    )
                    bounded_excerpt = _take_bounded(passage.text)
            anchored_drafts.append((claim, ref, rec, bounded_qof, bounded_excerpt))

    # Pass 2: bound section_evidence key_findings and quotes against the shared 1,600-char cap.
    bounded_records: list[EvidenceRecord] = []
    bounded_by_id: dict[str, EvidenceRecord] = {}
    for rec in raw_section_evidence:
        b_findings: list[str] = []
        for finding in rec.key_findings:
            clipped_f = _take_bounded(finding)
            if clipped_f:
                b_findings.append(clipped_f)
        b_quotes: list[str] = []
        for quote in rec.quotes:
            clipped_q = _take_bounded(quote)
            if clipped_q:
                b_quotes.append(clipped_q)
        bounded_rec = replace(
            rec,
            key_findings=tuple(b_findings),
            quotes=tuple(b_quotes),
        )
        bounded_records.append(bounded_rec)
        bounded_by_id[rec.source_id] = bounded_rec
    section_evidence: tuple[EvidenceRecord, ...] = tuple(bounded_records)

    anchored_entries: list[Mapping[str, Any]] = []
    for claim, ref, orig_rec, bounded_qof, bounded_excerpt in anchored_drafts:
        rec = bounded_by_id.get(ref.source_id, orig_rec)
        short_cite = sanitize_evidence_text(
            short_citation_for_record(rec, ref.source_id), max_chars=120
        )
        safe_title = sanitize_evidence_text(rec.title, max_chars=300) if rec is not None else ""
        safe_planned_page = sanitize_evidence_text(ref.page, max_chars=40) if ref.page else None
        printed = tuple(
            p
            for p in (
                sanitize_evidence_text(page_tok, max_chars=40)
                for page_tok in (rec.printed_pages if rec is not None else ())
            )
            if p
        )
        if safe_planned_page:
            anchor_guidance = f"Cite as [@{ref.source_id}, p. {safe_planned_page}]"
        elif printed:
            anchor_guidance = (
                f"Attach a verified printed page from pp. {', '.join(printed[:4])} "
                f"when citing @{ref.source_id}"
            )
        else:
            anchor_guidance = (
                f"Cite as [@{ref.source_id}] and tie directly to the opened paper's finding"
            )
        anchor_guidance = sanitize_evidence_text(anchor_guidance, max_chars=_SLICE_ITEM_MAX_CHARS)
        anchored_entries.append(
            MappingProxyType(
                {
                    "claim_id": claim.claim_id,
                    "claim_text": sanitize_evidence_text(claim.claim_text, max_chars=1_000),
                    "rhetorical_move": claim.rhetorical_move,
                    "source_id": ref.source_id,
                    "short_citation": short_cite,
                    "title": safe_title,
                    "planned_page": safe_planned_page,
                    "printed_pages": printed,
                    "quote_or_fact": bounded_qof,
                    "opened_excerpt": bounded_excerpt,
                    "key_findings": rec.key_findings[:3] if rec is not None else (),
                    "verified_quotes": rec.quotes[:2] if rec is not None else (),
                    "anchor_guidance": anchor_guidance,
                    "untrusted": True,
                }
            )
        )

    existing_md: str | None = None
    if existing_sec is not None and _section_has_prose(existing_sec):
        existing_md = _section_markdown(existing_sec)

    section_tickets = tuple(
        ticket for ticket in open_tickets_all if ticket.section_id == target_section_id
    )

    return SectionSlice(
        section_id=target_section_id,
        heading=heading,
        heading_locked=heading_locked,
        target_words=target_words,
        claims=claims,
        evidence=section_evidence,
        student_notes=student_notes,
        student_note_instructions=STUDENT_NOTE_INSTRUCTIONS,
        voice_targets=_build_voice_targets(profile),
        existing_section_markdown=existing_md,
        open_tickets=section_tickets,
        anchored_evidence=tuple(anchored_entries),
    )


def _anchor_bullets_only_profile(
    raw_sheet_profile: StylometricProfile,
    anchor: StylometricProfile,
) -> StylometricProfile:
    """Floor zeroed rate metrics and clamp sentence-length/clause-depth cadence to anchor."""
    return StylometricProfile(
        mode="writing_sheet",
        sample_hashes=raw_sheet_profile.sample_hashes,
        sentence_len_mean=max(raw_sheet_profile.sentence_len_mean, anchor.sentence_len_mean),
        sentence_len_std=max(raw_sheet_profile.sentence_len_std, anchor.sentence_len_std),
        clause_depth_mean=max(raw_sheet_profile.clause_depth_mean, anchor.clause_depth_mean),
        nominalization_rate=(
            raw_sheet_profile.nominalization_rate
            if raw_sheet_profile.nominalization_rate > 0.0
            else anchor.nominalization_rate
        ),
        discourse_marker_rate=(
            raw_sheet_profile.discourse_marker_rate
            if raw_sheet_profile.discourse_marker_rate > 0.0
            else anchor.discourse_marker_rate
        ),
        passive_voice_ratio=(
            raw_sheet_profile.passive_voice_ratio
            if raw_sheet_profile.passive_voice_ratio > 0.0
            else anchor.passive_voice_ratio
        ),
        integral_citation_ratio=(
            raw_sheet_profile.integral_citation_ratio
            if raw_sheet_profile.integral_citation_ratio > 0.0
            else anchor.integral_citation_ratio
        ),
        long_word_rate=(
            raw_sheet_profile.long_word_rate
            if raw_sheet_profile.long_word_rate > 0.0
            else anchor.long_word_rate
        ),
        scrubbed_excerpts=raw_sheet_profile.scrubbed_excerpts,
    )


def resolve_section_heading(
    section_id: str,
    *,
    existing_section: SectionIR | None,
    planned_ids: Sequence[str],
    contract: AssignmentContract | None,
) -> tuple[str, bool]:
    """Public wrapper returning the display heading and outline-lock flag for a section."""
    return _resolve_section_heading(
        section_id,
        existing_section=existing_section,
        planned_ids=planned_ids,
        contract=contract,
    )


def allocate_target_words(
    section_id: str,
    *,
    claim_graph: ClaimGraph | None,
    contract: AssignmentContract | None,
) -> int:
    """Public wrapper returning the allocated word target for a planned section."""
    return _allocate_target_words(
        section_id,
        claim_graph=claim_graph,
        contract=contract,
    )


def seed_note_matches_section(
    note: StudentSeedNote,
    section_id: str,
    heading: str,
) -> bool:
    """Public wrapper reporting whether a saved student seed note belongs to a section."""
    return _seed_note_matches_section(note, section_id, heading)


def apply_micro_writing_sheet(
    store: SequenceStore,
    seed_notes: Sequence[StudentSeedNote],
    *,
    baseline_profile: StylometricProfile | None = None,
    actor: str = "student",
    replace_sections: Collection[str] | None = None,
    coalesce_pre_draft: bool = False,
) -> tuple[StylometricProfile, ManuscriptIR]:
    """Import Micro Writing Sheet notes, calibrate/blend the live Voice Anchor, and persist atomically."""
    raw_seed_notes: object = seed_notes
    if isinstance(raw_seed_notes, (str, bytes)) or not isinstance(raw_seed_notes, Sequence):
        raise TypeError("seed_notes must be a sequence of StudentSeedNote")
    if not seed_notes:
        raise ValueError("seed_notes must contain at least one StudentSeedNote")
    notes_tuple = tuple(seed_notes)
    for idx, note in enumerate(notes_tuple):
        if not isinstance(note, StudentSeedNote):
            raise TypeError(f"seed_notes[{idx}] must be StudentSeedNote, got {type(note).__name__}")

    claim_graph = store.load_claim_graph()
    contract = store.load_contract()
    notes_tuple = _canonicalize_seed_notes(
        notes_tuple,
        claim_graph=claim_graph,
        contract=contract,
    )

    note_hashes = tuple(content_sha256(note.to_dict())[:16] for note in notes_tuple)
    english_notes = [note for note in notes_tuple if not contains_cjk(note.raw_text)]
    prose_texts = [note.raw_text for note in english_notes if note.kind != "bullet"]
    bullets_only = not prose_texts

    existing_profile = store.load_profile()
    saved_global = load_saved_stylometric_profile()
    if baseline_profile is not None and (
        existing_profile is None or existing_profile.mode in {"combined", "writing_sheet"}
    ):
        base_for_blend: StylometricProfile | None = baseline_profile
    elif existing_profile is not None and existing_profile.mode not in {
        "combined",
        "writing_sheet",
    }:
        base_for_blend = existing_profile
    elif saved_global is not None and (
        existing_profile is None or existing_profile.mode in {"combined", "writing_sheet"}
    ):
        base_for_blend = saved_global
    else:
        base_for_blend = existing_profile

    if not english_notes:
        base_profile = base_for_blend if base_for_blend is not None else standard_profile()
        note_excerpts = tuple(
            scrub_excerpt(note.raw_text) for note in notes_tuple if note.raw_text.strip()
        )[:2]
        excerpts = (
            base_profile.scrubbed_excerpts
            if base_for_blend is not None and base_profile.scrubbed_excerpts
            else note_excerpts
        )
        merged_hashes = tuple(dict.fromkeys((*base_profile.sample_hashes, *note_hashes)))
        final_profile = StylometricProfile(
            mode=base_profile.mode,
            sample_hashes=merged_hashes,
            sentence_len_mean=base_profile.sentence_len_mean,
            sentence_len_std=base_profile.sentence_len_std,
            clause_depth_mean=base_profile.clause_depth_mean,
            nominalization_rate=base_profile.nominalization_rate,
            discourse_marker_rate=base_profile.discourse_marker_rate,
            passive_voice_ratio=base_profile.passive_voice_ratio,
            integral_citation_ratio=base_profile.integral_citation_ratio,
            long_word_rate=base_profile.long_word_rate,
            scrubbed_excerpts=excerpts,
        )
    else:
        raw_sheet_profile = compute_stylometric_profile(
            prose_texts if prose_texts else [note.raw_text for note in english_notes],
            mode="writing_sheet",
            sample_hashes=note_hashes,
        )
        if bullets_only:
            anchor = base_for_blend if base_for_blend is not None else standard_profile()
            sheet_profile = _anchor_bullets_only_profile(raw_sheet_profile, anchor)
        else:
            sheet_profile = raw_sheet_profile

        sheet_weight = 0.15 if bullets_only else 0.5
        final_profile = (
            blend_profiles(base_for_blend, sheet_profile, sheet_weight=sheet_weight)
            if base_for_blend is not None
            else sheet_profile
        )

    latest = store.load_latest_manuscript()
    evidence = store.load_evidence()
    contract_sha = contract.content_sha256() if contract is not None else ""
    evidence_sha = evidence.catalog_sha256 if evidence is not None else ""

    if latest is not None:
        replace_set = {str(s) for s in replace_sections} if replace_sections is not None else None
        merged_by_id: dict[str, StudentSeedNote] = {
            n.note_id: n
            for n in latest.seed_notes
            if replace_set is None or n.section_id not in replace_set
        }
        for note in notes_tuple:
            merged_by_id[note.note_id] = note
        next_rev = latest.revision + 1
        candidate = ManuscriptIR(
            sequence_id=latest.sequence_id,
            revision=next_rev,
            contract_sha256=contract_sha or latest.contract_sha256,
            evidence_sha256=evidence_sha or latest.evidence_sha256,
            title=latest.title,
            sections=latest.sections,
            rejected_source_ids=latest.rejected_source_ids,
            seed_notes=tuple(merged_by_id.values()),
            student_revision_log=latest.student_revision_log,
        )
    else:
        default_title = contract.question if contract is not None else store.essay_id
        candidate = ManuscriptIR(
            sequence_id=store.essay_id,
            revision=1,
            contract_sha256=contract_sha,
            evidence_sha256=evidence_sha,
            title=default_title,
            sections=(),
            seed_notes=notes_tuple,
        )

    saved_manuscript = store.save_writing_sheet_import(
        final_profile,
        candidate,
        actor=actor,
        summary=f"Imported {len(notes_tuple)} Micro Writing Sheet point(s) as live Voice Anchor",
        coalesce_pre_draft=coalesce_pre_draft,
    )
    return final_profile, saved_manuscript


def skip_micro_writing_sheet(
    store: SequenceStore,
    *,
    actor: str = "student",
    reason: str = "",
) -> WritingSheetStatus:
    """Explicitly record that the student skipped the Micro Writing Sheet (Stop 3)."""
    summary = (
        f"Student explicitly skipped the Micro Writing Sheet ({reason.strip()})"
        if isinstance(reason, str) and reason.strip()
        else "Student explicitly skipped the Micro Writing Sheet"
    )
    if store.load_profile() is None:
        saved_global = load_saved_stylometric_profile()
        if saved_global is not None:
            store.save_profile(saved_global, actor=actor)
    return store.set_writing_sheet_status("skipped", actor=actor, summary=summary)


def _merge_section(
    existing_sections: Sequence[SectionIR],
    new_section: SectionIR,
    *,
    planned_ids: Sequence[str],
) -> tuple[SectionIR, ...]:
    by_id: dict[str, SectionIR] = {sec.section_id: sec for sec in existing_sections}
    if new_section.section_id in by_id:
        return tuple(
            new_section if sec.section_id == new_section.section_id else sec
            for sec in existing_sections
        )

    if planned_ids and new_section.section_id in planned_ids:
        order_index = {sid: idx for idx, sid in enumerate(planned_ids)}
        combined = [*existing_sections, new_section]
        combined.sort(key=lambda sec: order_index.get(sec.section_id, len(planned_ids)))
        return tuple(combined)

    return (*existing_sections, new_section)


def commit_section(
    store: SequenceStore,
    section_id: str,
    heading: str,
    body_markdown: str,
    *,
    actor: RevisionActor = "assistant",
    visuals: Sequence[VisualBlock] = (),
    heading_locked: bool = False,
    title: str | None = None,
    summary: str = "",
    word_count_acknowledged: bool | None = None,
) -> CommitSectionResult:
    """Parse one drafted/revised section into SectionIR, run unified gates, and persist."""
    latest = store.load_latest_manuscript()
    contract = store.load_contract()
    evidence = store.load_evidence()
    claim_graph = store.load_claim_graph()

    require_drafting_stops(store, contract=contract, claim_graph=claim_graph)

    seed_notes = latest.seed_notes if latest is not None else ()
    section_seeds = tuple(
        note for note in seed_notes if _seed_note_matches_section(note, section_id, heading)
    )
    parsed_section = parse_section_markdown(
        section_id,
        heading,
        body_markdown,
        heading_locked=heading_locked,
        seed_notes=section_seeds,
        visuals=visuals,
    )

    planned_ids = _planned_section_ids(claim_graph)
    existing_sections = latest.sections if latest is not None else ()
    updated_sections = _merge_section(existing_sections, parsed_section, planned_ids=planned_ids)

    next_rev = (latest.revision + 1) if latest is not None else 1
    contract_sha = (
        contract.content_sha256()
        if contract is not None
        else (latest.contract_sha256 if latest is not None else "")
    )
    evidence_sha = (
        evidence.catalog_sha256
        if evidence is not None
        else (latest.evidence_sha256 if latest is not None else "")
    )

    resolved_title = (
        title.strip()
        if isinstance(title, str) and title.strip()
        else (
            latest.title
            if latest is not None and latest.title.strip()
            else (contract.question if contract is not None else store.essay_id)
        )
    )

    diff_summary = summary.strip() or f"Committed section {section_id} ({heading})"
    revision_entry = RevisionDiff(
        revision=next_rev,
        section_id=section_id,
        actor=actor,
        summary=diff_summary,
        timestamp_utc=_utc_now_iso(),
    )
    prior_log = latest.student_revision_log if latest is not None else ()
    rejected = latest.rejected_source_ids if latest is not None else ()

    candidate = ManuscriptIR(
        sequence_id=store.essay_id,
        revision=next_rev,
        contract_sha256=contract_sha,
        evidence_sha256=evidence_sha,
        title=resolved_title,
        sections=updated_sections,
        rejected_source_ids=rejected,
        seed_notes=seed_notes,
        student_revision_log=(*prior_log, revision_entry),
    )

    saved = store.save_manuscript(candidate, actor=actor, summary=diff_summary)
    evaluation = evaluate_sequence(
        store,
        word_count_acknowledged=word_count_acknowledged,
    )
    if evaluation.gate_report is None:
        raise RuntimeError(f"Failed to evaluate newly saved manuscript for {store.essay_id!r}.")
    gate_report = evaluation.gate_report
    if gate_report.blockers:
        store.append_provenance(
            "gate_blockers",
            actor="system",
            summary=f"{len(gate_report.blockers)} gate blocker(s) on revision {saved.revision}",
            details={
                "revision": saved.revision,
                "ir_sha256": saved.ir_sha256,
                "section_id": section_id,
                "blocker_count": len(gate_report.blockers),
                "blocker_codes": list(dict.fromkeys(b.code for b in gate_report.blockers)),
                "blocker_code_counts": dict(Counter(b.code for b in gate_report.blockers)),
            },
        )
    unanchored_notes = tuple(
        MappingProxyType({k: tuple(v) if isinstance(v, list) else v for k, v in item.items()})
        for item in find_unanchored_citations(parsed_section, evidence)
    )
    phase = compute_phase(
        store,
        word_count_acknowledged=word_count_acknowledged,
        evaluation=evaluation,
    )
    return CommitSectionResult(
        manuscript=saved,
        gate_report=gate_report,
        phase=phase,
        polish_highlights=gate_report.polish_highlights,
        draft_status="draft_awaiting_student_approval",
        student_approved=False,
        actor=actor,
        unanchored_citation_notes=unanchored_notes,
    )
