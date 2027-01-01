"""Pre-compile readiness policy, word-count estimation, and Word layout requirements."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.engine.compiler_paths import (
    assert_manual_citations_sha,
    resolve_compile_page_layout,
)
from essay_writer.engine.gates import (
    GateReport,
    blocked_cover_field_keys,
    count_manuscript_words,
)
from essay_writer.engine.sequence_eval import (
    SequenceEvaluation,
    SequenceSnapshot,
    evaluate_snapshot,
    load_sequence_snapshot,
)
from essay_writer.store.sequence_codecs import version_archived_readonly_message
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import module_code

_DIRECT_COVER_FIELDS: Final[dict[str, str]] = {
    "programme": "programme",
    "program": "programme",
    "module title": "module_title",
    "module code": "module_code",
    "module": "module_code",
    "title": "title",
    "assignment title": "title",
    "essay title": "title",
}

_REGISTRATION_COVER_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "registration number",
        "student number",
        "student id",
        "student no",
        "candidate number",
    }
)


class CompileError(Exception):
    """Structured precondition or rendering failure during Phase 5 compilation."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details) if details is not None else {}


@dataclass(frozen=True)
class CompileReadiness:
    """Verified pre-approval or pre-compile snapshot produced by ``verify_ready_for_compile``."""

    evaluation: SequenceEvaluation
    manuscript: ManuscriptIR
    verdict: ReviewVerdict
    gate_report: GateReport
    word_count_acknowledged: bool


def estimate_rendered_word_count(
    manuscript: ManuscriptIR,
    evidence: EvidenceCatalog | None,
    *,
    referencing_style: str = "harvard_ctr",
    exclude_in_text_citations: bool = False,
) -> int:
    """Compute the deterministic rendered body word count for ``manuscript`` under ``referencing_style``."""
    return count_manuscript_words(
        manuscript,
        evidence=evidence,
        referencing_style=referencing_style,
        exclude_in_text_citations=exclude_in_text_citations,
    )


def _apply_cover_field_values(requirements: dict[str, Any], cover: CoverSpec) -> None:
    if not cover.field_values:
        return
    blocked_keys = (
        {k.casefold() for k in blocked_cover_field_keys(cover)}
        if cover.anonymous_marking
        else set()
    )
    labels: list[str] = []
    title_page_fields: dict[str, str] = {}
    tp_spec: dict[str, Any] = {}
    for raw_key, raw_val in cover.field_values:
        key_clean = raw_key.strip().rstrip(":").strip()
        val_clean = raw_val.strip()
        if not key_clean or not val_clean or key_clean.casefold() in blocked_keys:
            continue
        norm_k = " ".join(key_clean.casefold().replace("_", " ").replace("-", " ").split())
        direct_target = _DIRECT_COVER_FIELDS.get(norm_k)
        if direct_target is not None:
            requirements[direct_target] = val_clean
            continue
        if norm_k in _REGISTRATION_COVER_FIELDS:
            if cover.registration_required or not cover.anonymous_marking:
                tp_spec["registration"] = True
                requirements["registration_number"] = val_clean
            continue
        display = (
            val_clean
            if val_clean.casefold().startswith(f"{key_clean.casefold()}:")
            else f"{key_clean}: {val_clean}"
        )
        labels.append(key_clean)
        title_page_fields[key_clean] = display
    if labels:
        tp_spec["labels"] = labels
        requirements["title_page_fields"] = title_page_fields
    if tp_spec:
        requirements["title_page"] = tp_spec


def build_word_requirements(
    essay_id: str,
    manuscript: ManuscriptIR,
    contract: AssignmentContract | None,
) -> dict[str, Any]:
    """Assemble Word rendering requirements from manuscript and contract metadata."""
    prefix = module_code(essay_id)
    requirements: dict[str, Any] = {
        "module_code": prefix,
        "title": manuscript.title or prefix,
        "document_title": manuscript.title or prefix,
        "referencing_style": contract.referencing_style if contract is not None else "harvard_ctr",
    }
    if contract is not None:
        requirements["question"] = contract.question
        requirements["word_band"] = contract.word_band.to_dict()
        requirements["exclude_in_text_citations"] = contract.word_band.exclude_in_text_citations
        requirements["page_layout"] = resolve_compile_page_layout(essay_id, contract)
        _apply_cover_field_values(requirements, contract.cover_spec)
    return requirements


def _verify_reopen_flags(
    snapshot: SequenceSnapshot,
    manuscript: ManuscriptIR,
    *,
    require_student_approval: bool,
) -> None:
    if snapshot.contract_reopen_required or (
        snapshot.contract is not None
        and snapshot.claim_graph is not None
        and not snapshot.plan_approved
    ):
        raise CompileError(
            "plan-approval-required",
            (
                "Your assignment summary or argument plan changed and must be approved before compiling."
                if require_student_approval
                else "Your assignment summary or argument plan changed and needs approval before approving the draft."
            ),
            details={"ir_sha256": manuscript.ir_sha256},
        )
    if snapshot.drafting_reopen_required:
        raise CompileError(
            "unreviewed-manuscript",
            (
                "Drafting was reopened for this version. Finish revising and re-run independent review before compiling."
                if require_student_approval
                else "Drafting was reopened for this version. Finish revising and run independent review before approving."
            ),
            details={"ir_sha256": manuscript.ir_sha256},
        )


def _sha_mismatch(
    expected_sha: str | None,
    manuscript_sha: str,
    live_sha: str,
    *,
    has_live_artifact: bool,
) -> bool:
    if expected_sha is not None and expected_sha.strip() and expected_sha.strip() != live_sha:
        return True
    return bool(has_live_artifact and manuscript_sha and manuscript_sha != live_sha)


def _verify_sha_bindings(
    snapshot: SequenceSnapshot,
    manuscript: ManuscriptIR,
    *,
    require_student_approval: bool,
    expected_ir_sha256: str | None,
    expected_contract_sha256: str | None,
    expected_evidence_sha256: str | None,
    expected_manual_citations_sha256: str | None,
) -> None:
    if expected_ir_sha256 is not None:
        cleaned = expected_ir_sha256.strip()
        if not cleaned or cleaned != manuscript.ir_sha256:
            raise CompileError(
                "unreviewed-manuscript",
                "Your draft changed since this approval preview was created. "
                "Run independent review on the latest draft before approving it for Word export.",
                details={"ir_sha256": manuscript.ir_sha256},
            )

    _verify_reopen_flags(
        snapshot,
        manuscript,
        require_student_approval=require_student_approval,
    )

    contract = snapshot.contract
    live_contract_sha = contract.content_sha256() if contract is not None else ""
    if _sha_mismatch(
        expected_contract_sha256,
        manuscript.contract_sha256,
        live_contract_sha,
        has_live_artifact=contract is not None,
    ):
        raise CompileError(
            "unreviewed-manuscript",
            (
                "Your assignment summary changed after this draft was reviewed. "
                "Approve the updated plan and re-run independent review before compiling."
                if require_student_approval
                else "Your assignment summary changed after this draft was reviewed. "
                "Approve the updated plan and re-run independent review before approving for Word export."
            ),
            details={"ir_sha256": manuscript.ir_sha256},
        )

    evidence = snapshot.evidence
    live_evidence_sha = evidence.catalog_sha256 if evidence is not None else ""
    if _sha_mismatch(
        expected_evidence_sha256,
        manuscript.evidence_sha256,
        live_evidence_sha,
        has_live_artifact=evidence is not None,
    ):
        raise CompileError(
            "unreviewed-manuscript",
            (
                "Your verified source list changed after this draft was reviewed. "
                "Re-run independent review on the latest draft before compiling."
                if require_student_approval
                else "Your verified source list changed after this draft was reviewed. "
                "Re-run independent review on the latest draft before approving for Word export."
            ),
            details={"ir_sha256": manuscript.ir_sha256},
        )

    assert_manual_citations_sha(
        expected_manual_citations_sha256,
        snapshot.manual_citations,
        ir_sha256=manuscript.ir_sha256,
        error_cls=CompileError,
    )


def _evaluate_and_check_gates(
    snapshot: SequenceSnapshot,
    manuscript: ManuscriptIR,
    *,
    require_student_approval: bool,
) -> tuple[SequenceEvaluation, GateReport]:
    evaluation = evaluate_snapshot(snapshot)
    if (
        evaluation.manuscript is None
        or evaluation.gate_report is None
        or evaluation.manuscript.ir_sha256 != manuscript.ir_sha256
    ):
        raise CompileError(
            "unreviewed-manuscript",
            "This draft changed during verification. Run independent review on the latest draft and try again.",
            details={"ir_sha256": manuscript.ir_sha256},
        )
    gate_report = evaluation.gate_report
    if not gate_report.passed:
        first_msg = (
            gate_report.blockers[0].message if gate_report.blockers else "Gate check failed."
        )
        verb = "compile" if require_student_approval else "approve draft"
        raise CompileError(
            "gate-blockers",
            f"Cannot {verb} while {len(gate_report.blockers)} required check(s) still fail: "
            f"{first_msg}",
            details={"blocker_codes": [b.code for b in gate_report.blockers]},
        )
    return evaluation, gate_report


def verify_ready_for_compile(
    store: SequenceStore,
    *,
    require_student_approval: bool = True,
    expected_ir_sha256: str | None = None,
    expected_contract_sha256: str | None = None,
    expected_evidence_sha256: str | None = None,
    expected_manual_citations_sha256: str | None = None,
    word_count_acknowledged: bool | None = None,
) -> CompileReadiness:
    """Verify archive lock, manuscript/SHA bindings, plan approval, verdict, live gates, and approval."""
    snapshot = load_sequence_snapshot(
        store,
        word_count_acknowledged=word_count_acknowledged,
    )
    if snapshot.version_archived:
        raise CompileError(
            "version-archived-readonly",
            version_archived_readonly_message(store.essay_id, snapshot.version_archived_reason),
        )

    manuscript = snapshot.manuscript
    if manuscript is None:
        raise CompileError(
            "missing-manuscript",
            "No saved draft exists yet. Draft and save your sections before compiling."
            if require_student_approval
            else "No saved draft exists yet. Draft and review your sections before approving for Word export.",
        )

    _verify_sha_bindings(
        snapshot,
        manuscript,
        require_student_approval=require_student_approval,
        expected_ir_sha256=expected_ir_sha256,
        expected_contract_sha256=expected_contract_sha256,
        expected_evidence_sha256=expected_evidence_sha256,
        expected_manual_citations_sha256=expected_manual_citations_sha256,
    )

    verdict = snapshot.passing_verdict
    if verdict is None or not snapshot.review_passed:
        raise CompileError(
            "unreviewed-manuscript",
            (
                "This draft has changed or has not passed independent review yet. "
                "Run independent review on the current draft before compiling."
                if require_student_approval
                else "This draft has changed or has not passed independent review yet. "
                "Run independent review before approving it for Word export."
            ),
            details={"ir_sha256": manuscript.ir_sha256},
        )

    evaluation, gate_report = _evaluate_and_check_gates(
        snapshot,
        manuscript,
        require_student_approval=require_student_approval,
    )

    if require_student_approval and not snapshot.draft_approved_for_compile:
        raise CompileError(
            "student-approval-required",
            "Independent review passed, but you have not approved this draft for final Word export yet. "
            "Read the reviewed draft and confirm approval before compiling.",
            details={"ir_sha256": manuscript.ir_sha256},
        )

    return CompileReadiness(
        evaluation=evaluation,
        manuscript=manuscript,
        verdict=verdict,
        gate_report=gate_report,
        word_count_acknowledged=evaluation.word_count_acknowledged,
    )
