"""Pure FSM phase enum, section/seed/budget/voice helpers, and result models."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final, Literal

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    EvidenceRecord,
    GateFinding,
    ManuscriptIR,
    PendingAction,
    RevisionActor,
    RevisionTicket,
    SectionIR,
    StudentSeedNote,
    StylometricProfile,
)
from essay_writer.domain.source_relevance import sanitize_evidence_text
from essay_writer.domain.stylometry import standard_profile
from essay_writer.engine.gates import GateReport
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_codecs import VersionArchiveReason
from essay_writer.store.sequence_db import WritingSheetStatus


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

UiStage = Literal["brief", "research", "plan", "notes", "drafting", "editing", "archived"]

UI_STAGES: Final[tuple[UiStage, ...]] = (
    "brief",
    "research",
    "plan",
    "notes",
    "drafting",
    "editing",
    "archived",
)

SLICE_ITEM_MAX_CHARS: Final[int] = 400
_SECTION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:sec|section)[-_ ]+", re.IGNORECASE)
_SLUG_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_]+")
_POSITIONAL_SEC_RE: Final[re.Pattern[str]] = re.compile(r"^sec[-_]?(\d+)$", re.IGNORECASE)


def _unwrap_entry_mappings(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{k: list(v) if isinstance(v, tuple) else v for k, v in e.items()} for e in entries]


def planned_section_ids(claim_graph: ClaimGraph | None) -> tuple[str, ...]:
    """Return distinct section IDs in ClaimGraph order."""
    if claim_graph is None:
        return ()
    return tuple(dict.fromkeys(node.section_id for node in claim_graph.nodes))


def section_has_prose(section: SectionIR) -> bool:
    """Report whether a manuscript section contains any non-whitespace prose."""
    return any(unit.text.strip() for para in section.paragraphs for unit in para)


def drafted_section_ids(manuscript: ManuscriptIR | None) -> tuple[str, ...]:
    """Return section IDs in ``manuscript`` that contain non-whitespace prose."""
    if manuscript is None:
        return ()
    return tuple(sec.section_id for sec in manuscript.sections if section_has_prose(sec))


def normalize_slug(text: str) -> str:
    """Normalize a section identifier or heading for slug comparison."""
    cleaned = _SLUG_SEP_RE.sub(" ", _SECTION_PREFIX_RE.sub("", text.strip()))
    return " ".join(cleaned.split()).casefold()


def _match_required_heading_index(
    section: SectionIR,
    req_entries: Sequence[tuple[str, str]],
    *,
    by_heading_only: bool,
) -> int | None:
    heading_exact = " ".join(section.heading.split()).casefold()
    heading_slug = normalize_slug(section.heading)
    for idx, (req_exact, req_slug) in enumerate(req_entries):
        if (heading_exact and heading_exact == req_exact) or (
            heading_slug and heading_slug == req_slug
        ):
            return idx
    if by_heading_only:
        return None
    sid_slug = normalize_slug(section.section_id)
    if sid_slug:
        for idx, (_req_exact, req_slug) in enumerate(req_entries):
            if sid_slug == req_slug:
                return idx
    return None


def merge_section_ordered(
    existing_sections: Sequence[SectionIR],
    new_section: SectionIR,
    *,
    required_headings: Sequence[str] = (),
    planned_ids: Sequence[str] = (),
) -> tuple[SectionIR, ...]:
    """Insert or replace ``new_section`` sorted by required headings, planned IDs, then insertion order."""
    if any(sec.section_id == new_section.section_id for sec in existing_sections):
        combined = [
            new_section if sec.section_id == new_section.section_id else sec
            for sec in existing_sections
        ]
    else:
        combined = [*existing_sections, new_section]

    req_entries = [
        (" ".join(req.split()).casefold(), normalize_slug(req))
        for req in required_headings
        if req.strip()
    ]
    planned_index = {sid: idx for idx, sid in enumerate(planned_ids)}

    assigned: dict[int, tuple[int, int, int]] = {}
    if req_entries:
        used_req_indices: set[int] = set()
        for orig_idx, sec in enumerate(combined):
            req_idx = _match_required_heading_index(sec, req_entries, by_heading_only=True)
            if req_idx is not None:
                assigned[orig_idx] = (0, req_idx, orig_idx)
                used_req_indices.add(req_idx)
        for orig_idx, sec in enumerate(combined):
            if orig_idx in assigned:
                continue
            req_idx = _match_required_heading_index(sec, req_entries, by_heading_only=False)
            if req_idx is not None and req_idx not in used_req_indices:
                assigned[orig_idx] = (0, req_idx, orig_idx)
                used_req_indices.add(req_idx)

    def _sort_key(item: tuple[int, SectionIR]) -> tuple[int, int, int]:
        orig_idx, sec = item
        if orig_idx in assigned:
            return assigned[orig_idx]
        if sec.section_id in planned_index:
            return (1, planned_index[sec.section_id], orig_idx)
        return (2, orig_idx, orig_idx)

    return tuple(sec for _orig_idx, sec in sorted(enumerate(combined), key=_sort_key))


def humanize_section_id(section_id: str) -> str:
    """Convert a section identifier into a readable fallback heading."""
    words = _SLUG_SEP_RE.sub(" ", _SECTION_PREFIX_RE.sub("", section_id.strip())).strip()
    return words.title() if words else section_id.strip()


def resolve_section_heading(
    section_id: str,
    *,
    existing_section: SectionIR | None,
    planned_ids: Sequence[str],
    contract: AssignmentContract | None,
) -> tuple[str, bool]:
    """Return the display heading and outline-lock flag for a section."""
    if existing_section is not None:
        return existing_section.heading, existing_section.heading_locked_by_outline
    if contract is not None and contract.required_headings:
        target_slug = normalize_slug(section_id)
        for req in contract.required_headings:
            if normalize_slug(req) == target_slug:
                return req, False
        if section_id in planned_ids:
            idx = list(planned_ids).index(section_id)
            if idx < len(contract.required_headings):
                return contract.required_headings[idx], False
    return humanize_section_id(section_id), False


def canonicalize_seed_notes(
    notes: tuple[StudentSeedNote, ...],
    *,
    claim_graph: ClaimGraph | None,
    contract: AssignmentContract | None,
) -> tuple[StudentSeedNote, ...]:
    """Map heading/slug/positional seed section_ids onto planned ClaimGraph section_ids."""
    planned_ids = planned_section_ids(claim_graph)
    if not planned_ids:
        return notes
    planned_set = set(planned_ids)
    headings = {
        sid: resolve_section_heading(
            sid, existing_section=None, planned_ids=planned_ids, contract=contract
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
        raw_folded = raw_sid.casefold()
        raw_slug = normalize_slug(raw_sid)
        for sid in planned_ids:
            heading = headings[sid]
            if heading and (
                raw_folded == heading.casefold() or raw_slug == normalize_slug(heading)
            ):
                matched_sid = sid
                break
        if matched_sid is None and (pos_m := _POSITIONAL_SEC_RE.fullmatch(raw_sid)) is not None:
            pos = int(pos_m.group(1))
            if 1 <= pos <= len(planned_ids):
                matched_sid = planned_ids[pos - 1]
        resolved.append(replace(note, section_id=matched_sid) if matched_sid is not None else note)
    return tuple(resolved)


def seed_note_matches_section(note: StudentSeedNote, section_id: str, heading: str) -> bool:
    """Report whether a saved student seed note belongs to a section."""
    if note.section_id == section_id:
        return True
    note_folded = note.section_id.strip().casefold()
    if note_folded in {"general", "unassigned"}:
        return True
    stripped_heading = heading.strip()
    if stripped_heading and (
        note_folded == stripped_heading.casefold()
        or normalize_slug(note.section_id) == normalize_slug(stripped_heading)
    ):
        return True
    return False


def allocate_target_words(
    section_id: str,
    *,
    claim_graph: ClaimGraph | None,
    contract: AssignmentContract | None,
) -> int:
    """Return the allocated word target for a planned section."""
    total_target = contract.word_band.target_words if contract is not None else 1000
    if claim_graph is None or not claim_graph.nodes:
        return max(50, total_target)
    sec_claims = sum(1 for node in claim_graph.nodes if node.section_id == section_id)
    if sec_claims == 0:
        return max(50, round(total_target / max(1, len(planned_section_ids(claim_graph)))))
    return max(50, round(total_target * (sec_claims / len(claim_graph.nodes))))


_DRAFT_CRAFT_BULLETS: Final[tuple[str, ...]] = (
    "- Say the assignment question or scope once in the introduction; avoid restating it in body sections.",
    "- Pair any cited figure or statistic with its scope or limit once, right where it is introduced.",
    "- Give each cited paper its own concrete finding or method rather than stacking generic claims.",
    "- End paragraphs and sections on earned results or synthesis, not hollow meta-signposting.",
    "- Add a table or native Word chart (`visuals`) only when it clarifies a real cited comparison "
    "(choose `column` for discrete categories, `bar` for long labels, or `line` for ordered trends).",
    "- In assistant-drafted prose (never alter student-authored sentences), lead sections and complex "
    "concepts with a plain-English takeaway or concrete problem before formal theory, methods, or "
    "technical detail in a sharp university register (never textbook exposition or chatty run-ups), "
    "and vary paragraph openings and shapes naturally.",
    "- In assistant-drafted prose, use concrete actors as subjects and plain verbs for actions "
    "instead of stacked abstract nouns; briefly gloss specialist terms or acronyms on first use.",
    "- In assistant-drafted prose, avoid tangled multi-clause walls while deliberately mixing short "
    "punchy sentences with fuller analytical ones so rhythm stays varied and natural without losing "
    "rubric depth or evidence limits.",
)


def build_voice_targets(
    profile: StylometricProfile | None,
    *,
    ceiling: Sequence[str] = (),
) -> Mapping[str, Any]:
    """Build the immutable voice-target payload and drafting guidance for a section slice."""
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
    ceiling_rules = tuple(r.strip() for r in ceiling if isinstance(r, str) and r.strip())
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
            "ceiling_rules": ceiling_rules,
            "guidance": guidance,
        }
    )


def format_draft_craft_lines(voice_targets: Mapping[str, Any]) -> tuple[str, ...]:
    """Format optional active voice ceiling rules plus drafting craft and visual bullets."""
    lines: list[str] = []
    raw_rules = voice_targets.get("ceiling_rules")
    if isinstance(raw_rules, Sequence) and not isinstance(raw_rules, (str, bytes)):
        rules = [r.strip() for r in raw_rules if isinstance(r, str) and r.strip()]
        if rules:
            lines.append("")
            lines.append("Voice ceiling rules:")
            lines.extend(f"- {rule}" for rule in rules)
    lines.append("")
    lines.append("Writing craft & visuals:")
    lines.extend(_DRAFT_CRAFT_BULLETS)
    return tuple(lines)


def format_commit_status_note(
    blockers_n: int,
    polish_highlights: Sequence[GateFinding],
) -> str:
    """Format the one-line check status note for ``essay_draft(commit_section)``."""
    if blockers_n > 0:
        return f"{blockers_n} required check(s) need fixing before independent review."
    if polish_highlights:
        top_tip = " ".join(polish_highlights[0].remediation.split()).rstrip(".")
        suffix = f" (top: {top_tip})." if top_tip else "."
        return (
            f"All required checks passed, with {len(polish_highlights)} "
            f"optional polish suggestion(s){suffix}"
        )
    return "All required checks passed cleanly."


def format_archived_next_action(
    prefix: str,
    version_archived_reason: VersionArchiveReason | None,
) -> str:
    """Format the plain-English next-action summary for a read-only archived version."""
    if version_archived_reason == "superseded":
        return (
            prefix + "This saved version is read-only because a newer version was started. "
            "Switch to the current version or start a new version to make changes."
        )
    return (
        prefix + "This version is finished, compiled, and archived (read-only) so your approved "
        "Word file stays protected. Upload your edited Word file or start a new version "
        "to make changes."
    )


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
    version_archived_reason: VersionArchiveReason | None = None
    ui_stage: UiStage = "brief"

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
            "version_archived_reason": self.version_archived_reason,
            "ui_stage": self.ui_stage,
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
        for key in ("scrubbed_excerpts", "ceiling_rules"):
            val = voice_dict.get(key)
            if isinstance(val, tuple):
                voice_dict[key] = list(val)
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
                        ref.quote_or_fact, max_chars=SLICE_ITEM_MAX_CHARS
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
            "anchored_evidence": _unwrap_entry_mappings(self.anchored_evidence),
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
        return {
            "manuscript": self.manuscript.to_dict(),
            "gate_report": self.gate_report.to_dict(),
            "phase": self.phase.value,
            "polish_highlights": [finding.to_dict() for finding in self.polish_highlights],
            "draft_status": self.draft_status,
            "student_approved": self.student_approved,
            "actor": self.actor,
            "unanchored_citation_notes": _unwrap_entry_mappings(self.unanchored_citation_notes),
        }
