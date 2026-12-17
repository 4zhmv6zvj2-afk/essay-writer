"""Independent reviewer engine for essay-writer vNext.

Inspection opens ``sequence.db`` via ``SequenceStore.open_readonly``
(SQLite ``?mode=ro`` + ``PRAGMA query_only = ON``), blocking manuscript
mutation during inspection, while ``record_review_verdict`` writes only sealed
verdicts and provenance events. Verdicts are cryptographically sealed to
``manuscript.ir_sha256`` and hard gate blockers can never be rubber-stamped.

Zero MCP transport or server imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from essay_writer.domain.claim_audit import (
    attach_rubric_coverage_signals,
    attach_semantic_audit_flags,
    contains_numeric_grade_prediction,
    extract_claim_audit_items,
    format_claim_support_note,
    merge_priority_audit_sentence_ids,
    order_priority_rubric_criteria,
    priority_audit_sentence_ids,
    short_citation_for_record,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimSupportNote,
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    ReviewVerdict,
    RevisionTicket,
    RubricRow,
    StylometricProfile,
)
from essay_writer.domain.source_relevance import sanitize_evidence_text
from essay_writer.engine.evidence_verify import (
    load_verified_pdf_page_index_maps,
    load_verified_source_page_maps,
)
from essay_writer.engine.gates import GateReport
from essay_writer.engine.sequence_eval import evaluate_sequence
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import decision_client, safe_url
from essay_writer.research.decision_audit import (
    audit_draft_claims,
    audit_draft_claims_multimodal,
    audit_rubric_coverage,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import is_archived

_BURST_SHORT_CIRCUIT_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"rate_limited", "timeout", "network_error", "oauth_failed"}
)
_CLAIM_VERDICT_SEVERITY: Final[dict[str, int]] = {
    "supported": 0,
    "extrapolatory": 1,
    "contradicted": 2,
}


def _merge_semantic_claim_flags(
    text_flags: Mapping[str, str] | None,
    multimodal_flags: Mapping[str, str] | None,
) -> dict[str, str] | None:
    """Merge text and multimodal semantic flags deterministically (contradicted > extrapolatory > supported)."""
    if not text_flags and not multimodal_flags:
        return None
    merged: dict[str, str] = {}
    for source_map in (text_flags, multimodal_flags):
        if not source_map:
            continue
        for sid, label in source_map.items():
            rank = _CLAIM_VERDICT_SEVERITY.get(label)
            if rank is None:
                continue
            existing = merged.get(sid)
            if existing is None or rank > _CLAIM_VERDICT_SEVERITY[existing]:
                merged[sid] = label
    return merged or None


class RubricNumericScoreError(ValueError):
    """Structured refusal raised when reviewer feedback contains numeric marks or predicted grades."""

    code: str = "rubric-numeric-score-forbidden"

    def __init__(
        self,
        message: str,
        *,
        next_step: str = "",
        offending_field: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.next_step = next_step or (
            "Rewrite the examiner feedback in plain qualitative language tied to the rubric "
            "criteria without marks out of 100 or predicted grades, then record the verdict again."
        )
        self.offending_field = offending_field


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _build_planned_claims_by_section(
    claim_graph: ClaimGraph | None,
) -> Mapping[str, tuple[Mapping[str, Any], ...]]:
    if claim_graph is None or not claim_graph.nodes:
        return MappingProxyType({})
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for node in claim_graph.nodes:
        sec_key = sanitize_evidence_text(node.section_id, max_chars=80) or "unassigned"
        sec_claims = grouped.setdefault(sec_key, [])
        if len(sec_claims) >= 20:
            continue
        refs = tuple(
            MappingProxyType(
                {
                    "source_id": sanitize_evidence_text(ref.source_id, max_chars=40),
                    "page": sanitize_evidence_text(ref.page, max_chars=40) if ref.page else None,
                    "quote_or_fact": sanitize_evidence_text(ref.quote_or_fact, max_chars=200),
                }
            )
            for ref in node.evidence_refs[:6]
        )
        sec_claims.append(
            MappingProxyType(
                {
                    "claim_id": sanitize_evidence_text(node.claim_id, max_chars=80),
                    "rhetorical_move": node.rhetorical_move,
                    "claim_text": sanitize_evidence_text(node.claim_text, max_chars=300),
                    "student_note": (
                        sanitize_evidence_text(node.student_note, max_chars=200)
                        if node.student_note
                        else None
                    ),
                    "evidence_refs": refs,
                    "untrusted": True,
                }
            )
        )
    return MappingProxyType({sec_id: tuple(items) for sec_id, items in grouped.items()})


@dataclass(frozen=True)
class ReviewContext:
    """Immutable read-only snapshot inspected by the independent reviewer seat."""

    essay_id: str
    manuscript: ManuscriptIR
    contract: AssignmentContract | None
    evidence: EvidenceCatalog | None
    profile: StylometricProfile | None
    gate_report: GateReport
    prior_verdict: ReviewVerdict | None = None
    claim_audit_items: tuple[Mapping[str, Any], ...] = ()
    rubric_audit_checklist: tuple[Mapping[str, Any], ...] = ()
    priority_audit_sentence_ids: tuple[str, ...] = ()
    priority_rubric_criteria: tuple[str, ...] = ()
    planned_claims_by_section: Mapping[str, tuple[Mapping[str, Any], ...]] = MappingProxyType({})

    def to_dict(self) -> dict[str, Any]:
        planned_out: dict[str, list[dict[str, Any]]] = {}
        for sec_id, items in self.planned_claims_by_section.items():
            serialized_claims: list[dict[str, Any]] = []
            for item in items:
                entry = dict(item)
                raw_refs = entry.get("evidence_refs")
                if isinstance(raw_refs, Sequence) and not isinstance(raw_refs, (str, bytes)):
                    entry["evidence_refs"] = [dict(r) for r in raw_refs if isinstance(r, Mapping)]
                serialized_claims.append(entry)
            planned_out[sec_id] = serialized_claims
        return {
            "essay_id": self.essay_id,
            "manuscript": self.manuscript.to_dict(),
            "contract": self.contract.to_dict() if self.contract is not None else None,
            "evidence": self.evidence.to_dict() if self.evidence is not None else None,
            "profile": self.profile.to_dict() if self.profile is not None else None,
            "gate_report": self.gate_report.to_dict(),
            "prior_verdict": self.prior_verdict.to_dict()
            if self.prior_verdict is not None
            else None,
            "claim_audit_items": [dict(item) for item in self.claim_audit_items],
            "priority_audit_sentence_ids": list(self.priority_audit_sentence_ids),
            "priority_rubric_criteria": list(self.priority_rubric_criteria),
            "planned_claims_by_section": planned_out,
            "rubric_audit_checklist": [dict(item) for item in self.rubric_audit_checklist],
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
        }


def inspect_for_review(
    essay_id: str,
    *,
    db_path: Path | None = None,
    word_count_acknowledged: bool | None = None,
    include_semantic_audit: bool = False,
) -> ReviewContext:
    """Inspect a sequence via strict read-only SQLite access and run unified gates."""
    ro_store = SequenceStore.open_readonly(essay_id, db_path=db_path)
    evaluation = evaluate_sequence(
        ro_store,
        word_count_acknowledged=word_count_acknowledged,
        use_default_stylometry_profile=True,
    )
    if (
        evaluation.manuscript is None
        or evaluation.gate_report is None
        or evaluation.loaded_evidence is None
    ):
        raise ValueError(f"No saved manuscript found for review in sequence {essay_id!r}.")

    manuscript = evaluation.manuscript
    contract = evaluation.contract
    evidence = evaluation.evidence
    claim_graph = evaluation.claim_graph
    profile = evaluation.profile
    gate_report = evaluation.gate_report
    prior_verdict = ro_store.load_latest_review_verdict()

    raw_claim_items = extract_claim_audit_items(
        manuscript,
        evidence,
        evaluation.loaded_evidence.texts_by_source_id,
    )
    semantic_flags: dict[str, str] | None = None
    multimodal_flags: dict[str, str] | None = None
    claim_outcomes: list[str] = []
    multimodal_outcomes: list[str] = []
    claim_provider_failed = False
    semantic_live = (
        include_semantic_audit
        and decision_client.decision_audit_opted_in()
        and safe_url.resolver_mode() == "live"
    )
    cited_sids: set[str] = set()
    seq_archived = False
    if semantic_live:
        seq_archived = is_archived(ro_store.essay_id, folder=ro_store.db_path.parent)
    if semantic_live and evidence is not None and evidence.records:
        cited_sids = {
            str(c.get("source_id"))
            for item in raw_claim_items
            for c in item.get("citations", ())
            if isinstance(c, Mapping) and isinstance(c.get("source_id"), str)
        }
        try:
            page_maps = load_verified_source_page_maps(
                ro_store.essay_id,
                evidence,
                base_dir=ro_store.db_path.parent,
                only_source_ids=cited_sids,
            )
            semantic_flags = audit_draft_claims(
                ro_store.essay_id,
                manuscript,
                contract=contract,
                evidence=evidence,
                source_texts_by_id=evaluation.loaded_evidence.texts_by_source_id,
                page_maps_by_source_id=page_maps,
                audit_items=raw_claim_items,
                cited_file_fingerprints=evaluation.evidence_files_fingerprint,
                cache_dir=ro_store.db_path.parent,
                outcomes_out=claim_outcomes,
            )
            if semantic_flags is None and any(
                o in _BURST_SHORT_CIRCUIT_OUTCOMES for o in claim_outcomes
            ):
                claim_provider_failed = True
        except Exception:  # noqa: BLE001 - optional semantic audit must never block review inspect
            semantic_flags = None

        if not claim_provider_failed and cited_sids and decision_client.has_gemini_audit_provider():
            try:
                verified_pdf_paths, page_index_maps = load_verified_pdf_page_index_maps(
                    ro_store.essay_id,
                    evidence,
                    base_dir=ro_store.db_path.parent,
                    only_source_ids=cited_sids,
                )
                if verified_pdf_paths and page_index_maps:
                    multimodal_flags = audit_draft_claims_multimodal(
                        ro_store.essay_id,
                        manuscript,
                        contract=contract,
                        evidence=evidence,
                        audit_items=raw_claim_items,
                        verified_pdf_paths=verified_pdf_paths,
                        page_index_maps=page_index_maps,
                        cited_file_fingerprints=evaluation.evidence_files_fingerprint,
                        cache_dir=ro_store.db_path.parent,
                        is_archived=seq_archived,
                        outcomes_out=multimodal_outcomes,
                    )
                    if multimodal_flags is None and any(
                        o in _BURST_SHORT_CIRCUIT_OUTCOMES for o in multimodal_outcomes
                    ):
                        claim_provider_failed = True
            except Exception:  # noqa: BLE001 - optional semantic audit must never block review inspect
                multimodal_flags = None

    merged_semantic_flags = _merge_semantic_claim_flags(semantic_flags, multimodal_flags)

    rubric_coverage: dict[int, str] = {}
    rubric_priority_indices: list[int] = []
    if (
        semantic_live
        and not claim_provider_failed
        and contract is not None
        and contract.rubric_criteria
    ):
        try:
            rubric_coverage = audit_rubric_coverage(
                manuscript,
                contract,
                work_dir=ro_store.db_path.parent,
                is_archived=seq_archived,
                priority_indices_out=rubric_priority_indices,
            )
        except Exception:  # noqa: BLE001 - optional semantic audit must never block review inspect
            rubric_coverage = {}
            rubric_priority_indices = []

    annotated_claim_items = attach_semantic_audit_flags(raw_claim_items, merged_semantic_flags)
    claim_items = tuple(MappingProxyType(item) for item in annotated_claim_items)
    priority_ids = tuple(
        merge_priority_audit_sentence_ids(annotated_claim_items, merged_semantic_flags)
        if merged_semantic_flags
        else priority_audit_sentence_ids(raw_claim_items)
    )
    planned_claims = _build_planned_claims_by_section(claim_graph)
    base_rubric_checklist = tuple(
        MappingProxyType(
            {
                "criterion": row.criterion,
                "weight_percent": row.weight_percent,
                "top_band_description": row.top_band_description,
                "guidance": (
                    "Give qualitative feedback on what is strong, what is weak, and what to fix "
                    "first against this criterion. Never output a mark out of 100 or predicted grade."
                ),
            }
        )
        for row in (contract.rubric_criteria if contract is not None else ())
    )
    rubric_checklist = (
        attach_rubric_coverage_signals(base_rubric_checklist, rubric_coverage)
        if rubric_coverage
        else base_rubric_checklist
    )
    priority_rubric = (
        order_priority_rubric_criteria(
            contract.rubric_criteria,
            rubric_coverage,
            rubric_priority_indices,
        )
        if (contract is not None and rubric_coverage)
        else ()
    )

    return ReviewContext(
        essay_id=ro_store.essay_id,
        manuscript=manuscript,
        contract=contract,
        evidence=evidence,
        profile=profile,
        gate_report=gate_report,
        prior_verdict=prior_verdict,
        claim_audit_items=claim_items,
        rubric_audit_checklist=rubric_checklist,
        priority_audit_sentence_ids=priority_ids,
        priority_rubric_criteria=priority_rubric,
        planned_claims_by_section=planned_claims,
    )


def build_review_verdict(
    context: ReviewContext,
    *,
    passed: bool,
    rubric_rows: Sequence[RubricRow] = (),
    extra_craft_findings: Sequence[GateFinding] = (),
    revision_tickets: Sequence[RevisionTicket] = (),
    claim_support_notes: Sequence[ClaimSupportNote] = (),
    examiner_summary: str = "",
    created_at: str = "",
) -> ReviewVerdict:
    """Build a tamper-evident ReviewVerdict sealed to ``context.manuscript.ir_sha256``.

    Hard gate blockers and blocker claim-source contradictions always force ``passed=False``
    so failing drafts can never be rubber-stamped. Numeric marks or predicted grades are
    refused with ``RubricNumericScoreError``.
    """
    if not isinstance(context, ReviewContext):
        raise TypeError(f"context must be ReviewContext, got {type(context).__name__}")
    if not isinstance(passed, bool):
        raise TypeError(f"passed must be bool, got {type(passed).__name__}")
    if not isinstance(examiner_summary, str):
        raise TypeError(f"examiner_summary must be str, got {type(examiner_summary).__name__}")

    notes_tuple = tuple(claim_support_notes)
    for idx, note in enumerate(notes_tuple):
        if not isinstance(note, ClaimSupportNote):
            raise TypeError(
                f"claim_support_notes[{idx}] must be ClaimSupportNote, got {type(note).__name__}"
            )

    # Anti-score guard: refuse numeric marks out of 100 or grade predictions before sealing.
    cleaned_summary = examiner_summary.strip()
    if cleaned_summary and contains_numeric_grade_prediction(cleaned_summary):
        raise RubricNumericScoreError(
            "Examiner feedback must stay qualitative and cannot include marks out of 100, "
            "numeric scores, or predicted grades.",
            offending_field="examiner_summary",
        )
    for idx, row in enumerate(rubric_rows):
        if contains_numeric_grade_prediction(row.top_band_description) or (
            contains_numeric_grade_prediction(row.criterion)
        ):
            raise RubricNumericScoreError(
                f"Rubric feedback for '{row.criterion}' must stay qualitative and cannot include "
                "marks out of 100, numeric scores, or predicted grades.",
                offending_field=f"rubric_rows[{idx}]",
            )
    for idx, note in enumerate(notes_tuple):
        if (
            contains_numeric_grade_prediction(note.essay_claim)
            or contains_numeric_grade_prediction(note.source_says)
            or contains_numeric_grade_prediction(note.suggested_fix)
        ):
            raise RubricNumericScoreError(
                "Claim support feedback must stay focused on what the opened paper says and "
                "cannot include marks out of 100 or predicted grades.",
                offending_field=f"claim_support_notes[{idx}]",
            )

    has_gate_blockers = len(context.gate_report.blockers) > 0
    blocker_claim_notes = [n for n in notes_tuple if n.severity == "blocker"]
    effective_passed = bool(passed) and not has_gate_blockers and not blocker_claim_notes

    merged_findings: list[GateFinding] = []
    seen_keys: set[tuple[str, str | None, str | None, str]] = set()

    def _add_finding(finding: GateFinding) -> None:
        key = (finding.code, finding.section_id, finding.sentence_id, finding.message)
        if key not in seen_keys:
            seen_keys.add(key)
            merged_findings.append(finding)

    # Surface hard gate blockers, then blocker claim-source contradictions,
    # then Gate 3/4 voice & stylometry advisories, then reviewer-supplied craft findings.
    for finding in context.gate_report.blockers:
        _add_finding(finding)
    for note in blocker_claim_notes:
        rec = context.evidence.get(note.source_id) if context.evidence is not None else None
        short_cite = short_citation_for_record(rec, note.source_id)
        _add_finding(
            GateFinding(
                code="claim-source-mismatch",
                severity="blocker",
                gate_group="citation",
                section_id=note.section_id,
                sentence_id=note.sentence_id,
                message=format_claim_support_note(note, short_citation=short_cite),
                excerpt=note.essay_claim[:180],
                remediation=(
                    note.suggested_fix.strip()
                    or "Change the sentence so it matches the opened paper, or cite a different paper."
                ),
            )
        )
    for finding in context.gate_report.advisories:
        if finding.gate_group in {"preservation", "stylometry"}:
            _add_finding(finding)
    for finding in extra_craft_findings:
        _add_finding(finding)

    timestamp = (
        created_at.strip() if isinstance(created_at, str) and created_at.strip() else _utc_now_iso()
    )

    return ReviewVerdict(
        ir_sha256=context.manuscript.ir_sha256,
        passed=effective_passed,
        rubric_rows=tuple(rubric_rows),
        craft_findings=tuple(merged_findings),
        revision_tickets=tuple(revision_tickets),
        reviewer_seat="reviewer",
        created_at=timestamp,
        claim_support_notes=notes_tuple,
        examiner_summary=cleaned_summary,
    )


def record_review_verdict(
    essay_id: str,
    verdict: ReviewVerdict,
    *,
    db_path: Path | None = None,
) -> ReviewVerdict:
    """Persist ONLY a sealed reviewer verdict + provenance event without touching manuscripts."""
    if not isinstance(verdict, ReviewVerdict):
        raise TypeError(f"verdict must be ReviewVerdict, got {type(verdict).__name__}")
    if verdict.reviewer_seat != "reviewer":
        raise ValueError(f"reviewer_seat must be 'reviewer', got {verdict.reviewer_seat!r}")

    store = SequenceStore(essay_id, db_path=db_path)
    latest = store.load_latest_manuscript()
    if latest is None:
        raise ValueError(f"Cannot record review verdict: no manuscript exists for {essay_id!r}.")
    if verdict.ir_sha256 != latest.ir_sha256:
        raise ValueError(
            "Cannot record review verdict: verdict ir_sha256 does not match the latest manuscript."
        )

    sealed = (
        verdict
        if verdict.created_at
        else ReviewVerdict(
            ir_sha256=verdict.ir_sha256,
            passed=verdict.passed,
            rubric_rows=verdict.rubric_rows,
            craft_findings=verdict.craft_findings,
            revision_tickets=verdict.revision_tickets,
            reviewer_seat="reviewer",
            created_at=_utc_now_iso(),
            claim_support_notes=verdict.claim_support_notes,
            examiner_summary=verdict.examiner_summary,
        )
    )
    store.save_review_verdict(sealed, actor="reviewer")
    return sealed
