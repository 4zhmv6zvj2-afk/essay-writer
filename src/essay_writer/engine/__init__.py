"""Deterministic workflow, reviewer, gate, and compiler engine for essay-writer vNext."""

from __future__ import annotations

from essay_writer.engine.compiler import (
    CompileError,
    CompileResult,
    compile_deliverables,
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
from essay_writer.engine.reviewer import (
    ReviewContext,
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)

__all__ = [
    "PHASE_ORDER",
    "CommitSectionResult",
    "CompileError",
    "CompileResult",
    "GateReport",
    "HostSliceExecutor",
    "LoadedEvidenceTexts",
    "Phase",
    "ResumeSnapshot",
    "ReviewContext",
    "SectionExecutor",
    "SectionSlice",
    "VerifiedEvidenceBundle",
    "WorkflowGateError",
    "apply_micro_writing_sheet",
    "blocked_cover_field_keys",
    "build_review_verdict",
    "check_downloaded_pdfs",
    "commit_section",
    "compile_deliverables",
    "compute_phase",
    "count_manuscript_words",
    "inspect_for_review",
    "load_verified_source_texts",
    "next_section_slice",
    "record_review_verdict",
    "require_drafting_stops",
    "resume_status",
    "run_unified_gates",
    "skip_micro_writing_sheet",
    "verify_and_open_evidence",
]
