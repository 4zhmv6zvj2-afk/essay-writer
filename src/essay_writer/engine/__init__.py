"""Deterministic workflow, reviewer, gate, and compiler engine for essay-writer vNext."""

from __future__ import annotations

from essay_writer.engine.compiler import (
    CompileError,
    CompileResult,
    compile_deliverables,
)
from essay_writer.engine.fsm import (
    PHASE_ORDER,
    CommitSectionResult,
    HostSliceExecutor,
    Phase,
    ResumeSnapshot,
    SectionExecutor,
    SectionSlice,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    resume_status,
)
from essay_writer.engine.gates import (
    GateReport,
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
    "Phase",
    "ResumeSnapshot",
    "ReviewContext",
    "SectionExecutor",
    "SectionSlice",
    "apply_micro_writing_sheet",
    "build_review_verdict",
    "commit_section",
    "compile_deliverables",
    "compute_phase",
    "count_manuscript_words",
    "inspect_for_review",
    "next_section_slice",
    "record_review_verdict",
    "resume_status",
    "run_unified_gates",
]
