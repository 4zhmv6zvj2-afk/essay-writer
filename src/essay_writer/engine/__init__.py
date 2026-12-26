"""Deterministic workflow, reviewer, gate, and compiler engine for essay-writer vNext."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from types import ModuleType

    from essay_writer.engine.compiler import (
        CompileError,
        CompileReadiness,
        CompileResult,
        compile_deliverables,
        verify_ready_for_compile,
    )
    from essay_writer.engine.evidence_verify import (
        LoadedEvidenceTexts,
        VerifiedEvidenceBundle,
        check_downloaded_pdfs,
        load_verified_source_texts,
        verify_and_open_evidence,
    )
    from essay_writer.engine.fsm import (
        PHASE_ORDER,
        CommitSectionResult,
        HostSliceExecutor,
        Phase,
        ResumeSnapshot,
        SectionExecutor,
        SectionSlice,
        WorkflowGateError,
        apply_micro_writing_sheet,
        commit_section,
        compute_phase,
        next_section_slice,
        require_drafting_stops,
        resume_status,
        skip_micro_writing_sheet,
    )
    from essay_writer.engine.gates import (
        GateReport,
        blocked_cover_field_keys,
        count_manuscript_words,
        run_unified_gates,
    )
    from essay_writer.engine.research_ops import (
        ClaimGraphAuditResult,
        OpenedSourceResult,
        PdfCheckResult,
        PruneEvidenceResult,
        ResearchProviders,
        SaveEvidenceResult,
        SearchParameters,
        SnowballSequenceResult,
        audit_claim_graph,
        build_relevance_context,
        check_sequence_pdfs,
        default_research_providers,
        open_sequence_source,
        prune_unused_evidence,
        resolve_search_parameters,
        run_snowball_for_sequence,
        save_verified_evidence,
    )
    from essay_writer.engine.reviewer import (
        ReviewContext,
        build_review_verdict,
        inspect_for_review,
        record_review_verdict,
    )
    from essay_writer.engine.roll_forward import (
        ROLL_FORWARD_STAGE_NAMES,
        RollForwardPlan,
        RollForwardStageError,
        execute_roll_forward_payload,
        parse_roll_forward_stage,
        prepare_roll_forward_plan,
        resolve_roll_forward_parent,
        resolve_roll_forward_source_docx,
        roll_forward_sequence,
    )
    from essay_writer.engine.sequence_eval import (
        SequenceEvaluation,
        SequenceSnapshot,
        derive_draft_status,
        derive_phase,
        evaluate_sequence,
        evaluate_snapshot,
        load_sequence_snapshot,
    )

__all__ = [
    "PHASE_ORDER",
    "ROLL_FORWARD_STAGE_NAMES",
    "ClaimGraphAuditResult",
    "CommitSectionResult",
    "CompileError",
    "CompileReadiness",
    "CompileResult",
    "GateReport",
    "HostSliceExecutor",
    "LoadedEvidenceTexts",
    "OpenedSourceResult",
    "PdfCheckResult",
    "Phase",
    "PruneEvidenceResult",
    "ResearchProviders",
    "ResumeSnapshot",
    "ReviewContext",
    "RollForwardPlan",
    "RollForwardStageError",
    "SaveEvidenceResult",
    "SearchParameters",
    "SectionExecutor",
    "SectionSlice",
    "SequenceEvaluation",
    "SequenceSnapshot",
    "SnowballSequenceResult",
    "VerifiedEvidenceBundle",
    "WorkflowGateError",
    "apply_micro_writing_sheet",
    "audit_claim_graph",
    "blocked_cover_field_keys",
    "build_relevance_context",
    "build_review_verdict",
    "check_downloaded_pdfs",
    "check_sequence_pdfs",
    "commit_section",
    "compile_deliverables",
    "compute_phase",
    "count_manuscript_words",
    "default_research_providers",
    "derive_draft_status",
    "derive_phase",
    "evaluate_sequence",
    "evaluate_snapshot",
    "execute_roll_forward_payload",
    "inspect_for_review",
    "load_sequence_snapshot",
    "load_verified_source_texts",
    "next_section_slice",
    "open_sequence_source",
    "parse_roll_forward_stage",
    "prepare_roll_forward_plan",
    "prune_unused_evidence",
    "record_review_verdict",
    "require_drafting_stops",
    "resolve_roll_forward_parent",
    "resolve_roll_forward_source_docx",
    "resolve_search_parameters",
    "resume_status",
    "roll_forward_sequence",
    "run_snowball_for_sequence",
    "run_unified_gates",
    "save_verified_evidence",
    "skip_micro_writing_sheet",
    "verify_and_open_evidence",
    "verify_ready_for_compile",
]

_EXPORT_SUBMODULES: Final[dict[str, str]] = {
    "CompileError": "compiler",
    "CompileReadiness": "compiler",
    "CompileResult": "compiler",
    "compile_deliverables": "compiler",
    "verify_ready_for_compile": "compiler",
    "LoadedEvidenceTexts": "evidence_verify",
    "VerifiedEvidenceBundle": "evidence_verify",
    "check_downloaded_pdfs": "evidence_verify",
    "load_verified_source_texts": "evidence_verify",
    "verify_and_open_evidence": "evidence_verify",
    "PHASE_ORDER": "fsm",
    "CommitSectionResult": "fsm",
    "HostSliceExecutor": "fsm",
    "Phase": "fsm",
    "ResumeSnapshot": "fsm",
    "SectionExecutor": "fsm",
    "SectionSlice": "fsm",
    "WorkflowGateError": "fsm",
    "apply_micro_writing_sheet": "fsm",
    "commit_section": "fsm",
    "compute_phase": "fsm",
    "next_section_slice": "fsm",
    "require_drafting_stops": "fsm",
    "resume_status": "fsm",
    "skip_micro_writing_sheet": "fsm",
    "GateReport": "gates",
    "blocked_cover_field_keys": "gates",
    "count_manuscript_words": "gates",
    "run_unified_gates": "gates",
    "ClaimGraphAuditResult": "research_ops",
    "OpenedSourceResult": "research_ops",
    "PdfCheckResult": "research_ops",
    "PruneEvidenceResult": "research_ops",
    "ResearchProviders": "research_ops",
    "SaveEvidenceResult": "research_ops",
    "SearchParameters": "research_ops",
    "SnowballSequenceResult": "research_ops",
    "audit_claim_graph": "research_ops",
    "build_relevance_context": "research_ops",
    "check_sequence_pdfs": "research_ops",
    "default_research_providers": "research_ops",
    "open_sequence_source": "research_ops",
    "prune_unused_evidence": "research_ops",
    "resolve_search_parameters": "research_ops",
    "run_snowball_for_sequence": "research_ops",
    "save_verified_evidence": "research_ops",
    "ReviewContext": "reviewer",
    "build_review_verdict": "reviewer",
    "inspect_for_review": "reviewer",
    "record_review_verdict": "reviewer",
    "ROLL_FORWARD_STAGE_NAMES": "roll_forward",
    "RollForwardPlan": "roll_forward",
    "RollForwardStageError": "roll_forward",
    "execute_roll_forward_payload": "roll_forward",
    "parse_roll_forward_stage": "roll_forward",
    "prepare_roll_forward_plan": "roll_forward",
    "resolve_roll_forward_parent": "roll_forward",
    "resolve_roll_forward_source_docx": "roll_forward",
    "roll_forward_sequence": "roll_forward",
    "SequenceEvaluation": "sequence_eval",
    "SequenceSnapshot": "sequence_eval",
    "derive_draft_status": "sequence_eval",
    "derive_phase": "sequence_eval",
    "evaluate_sequence": "sequence_eval",
    "evaluate_snapshot": "sequence_eval",
    "load_sequence_snapshot": "sequence_eval",
}


def _load_submodule(submodule: str) -> ModuleType:
    if submodule == "compiler":
        import essay_writer.engine.compiler as compiler_mod

        return compiler_mod
    if submodule == "evidence_verify":
        import essay_writer.engine.evidence_verify as evidence_verify_mod

        return evidence_verify_mod
    if submodule == "fsm":
        import essay_writer.engine.fsm as fsm_mod

        return fsm_mod
    if submodule == "gates":
        import essay_writer.engine.gates as gates_mod

        return gates_mod
    if submodule == "research_ops":
        import essay_writer.engine.research_ops as research_ops_mod

        return research_ops_mod
    if submodule == "reviewer":
        import essay_writer.engine.reviewer as reviewer_mod

        return reviewer_mod
    if submodule == "roll_forward":
        import essay_writer.engine.roll_forward as roll_forward_mod

        return roll_forward_mod
    if submodule == "sequence_eval":
        import essay_writer.engine.sequence_eval as sequence_eval_mod

        return sequence_eval_mod
    raise ValueError(f"Unknown engine submodule: {submodule!r}")


def __getattr__(name: str) -> Any:
    submodule = _EXPORT_SUBMODULES.get(name)
    if submodule is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = _load_submodule(submodule)
    value = getattr(mod, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
