"""Per-call sequence snapshot, phase derivation, and gate evaluation.

Strictly per-call with zero cross-call caching so edits to ``sequence.db`` or on-disk
source PDFs are always observed immediately. Zero MCP transport or server imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
    PendingAction,
    ReviewVerdict,
    RevisionTicket,
    StylometricProfile,
)
from essay_writer.engine.evidence_verify import (
    LoadedEvidenceTexts,
    evidence_files_fingerprint,
    load_verified_source_texts,
)
from essay_writer.engine.fsm_models import (
    Phase,
    UiStage,
    drafted_section_ids,
    planned_section_ids,
)
from essay_writer.engine.gates import GateReport, run_unified_gates
from essay_writer.store.sequence_codecs import VersionArchiveReason
from essay_writer.store.sequence_db import SequenceStore, WritingSheetStatus
from essay_writer.workspace.paths import essay_id_error, is_archived
from essay_writer.workspace.vnext_projects import parse_sequence_id
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile


def version_archived_status_label(
    *,
    version_archived: bool,
    version_archived_reason: str | None,
    module_archived: bool = False,
) -> str:
    """Return the canonical status label for an essay version or archived module."""
    if module_archived:
        return "Completed (archived)"
    if version_archived:
        return (
            "Saved version" if version_archived_reason == "superseded" else "Completed (archived)"
        )
    return "Current"


def version_archived_readonly_message(
    essay_id: str | None,
    version_archived_reason: str | None,
) -> str:
    """Return an honest plain-English read-only message for compiled vs superseded versions."""
    if version_archived_reason == "superseded":
        if essay_id:
            return (
                f"Version {essay_id} is a read-only saved version because a newer version was "
                "started. Switch to the current version or start a new version to make changes."
            )
        return "This saved essay version is read-only because a newer version was started."
    if essay_id:
        return (
            f"Version {essay_id} is finished and archived so your approved Word file stays "
            "protected. Start a new version to make changes."
        )
    return "This completed essay version is archived and read-only."


def is_valid_passing_verdict(
    verdict: ReviewVerdict | None,
    *,
    ir_sha256: str | None,
) -> bool:
    """Return whether ``verdict`` is a passing reviewer-seat seal matching ``ir_sha256``."""
    return (
        verdict is not None
        and verdict.passed
        and verdict.reviewer_seat == "reviewer"
        and (ir_sha256 is None or verdict.ir_sha256 == ir_sha256)
    )


@dataclass(frozen=True)
class SequenceSnapshot:
    """Immutable single-connection snapshot of persisted ``sequence.db`` workflow state."""

    essay_id: str
    db_path: Path
    contract: AssignmentContract | None
    evidence: EvidenceCatalog | None
    claim_graph: ClaimGraph | None
    profile: StylometricProfile | None
    manuscript: ManuscriptIR | None
    word_count_acknowledged: bool
    profile_loaded: bool = True
    use_default_stylometry_profile: bool = True
    version_archived: bool = False
    version_archived_reason: VersionArchiveReason | None = None
    contract_reopen_required: bool = False
    drafting_reopen_required: bool = False
    plan_approved: bool = False
    passing_verdict: ReviewVerdict | None = None
    latest_verdict: ReviewVerdict | None = None
    draft_approved_for_compile: bool = False
    compiled: bool = False
    compiled_deliverables: Mapping[str, str] = MappingProxyType({})
    writing_sheet_status: WritingSheetStatus = "pending"
    pending_actions: tuple[PendingAction, ...] = ()
    open_revision_tickets: tuple[RevisionTicket, ...] = ()
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] = MappingProxyType({})

    @property
    def is_compiled_archived(self) -> bool:
        return self.version_archived and self.version_archived_reason != "superseded"

    @property
    def latest_ir_sha256(self) -> str | None:
        return self.manuscript.ir_sha256 if self.manuscript is not None else None

    @property
    def planned_section_ids(self) -> tuple[str, ...]:
        return planned_section_ids(self.claim_graph)

    @property
    def drafted_section_ids(self) -> tuple[str, ...]:
        return drafted_section_ids(self.manuscript)

    @property
    def remaining_section_ids(self) -> tuple[str, ...]:
        drafted = set(self.drafted_section_ids)
        return tuple(sid for sid in self.planned_section_ids if sid not in drafted)

    @property
    def all_sections_drafted(self) -> bool:
        planned = self.planned_section_ids
        drafted = set(self.drafted_section_ids)
        return (not any(sid not in drafted for sid in planned)) if planned else bool(drafted)

    @property
    def review_passed(self) -> bool:
        return is_valid_passing_verdict(self.passing_verdict, ir_sha256=self.latest_ir_sha256)

    @property
    def current_verdict(self) -> ReviewVerdict | None:
        if self.passing_verdict is not None:
            return self.passing_verdict
        if (
            self.latest_verdict is not None
            and self.latest_ir_sha256 is not None
            and self.latest_verdict.ir_sha256 == self.latest_ir_sha256
        ):
            return self.latest_verdict
        return None


@dataclass(frozen=True)
class SequenceEvaluation:
    """Immutable per-call snapshot of a sequence's persisted inputs and live gate report."""

    snapshot: SequenceSnapshot
    loaded_evidence: LoadedEvidenceTexts | None
    gate_report: GateReport | None
    evidence_files_fingerprint: tuple[tuple[str, str, int, int], ...] = ()

    @property
    def essay_id(self) -> str:
        return self.snapshot.essay_id

    @property
    def db_path(self) -> Path:
        return self.snapshot.db_path

    @property
    def contract(self) -> AssignmentContract | None:
        return self.snapshot.contract

    @property
    def evidence(self) -> EvidenceCatalog | None:
        return self.snapshot.evidence

    @property
    def claim_graph(self) -> ClaimGraph | None:
        return self.snapshot.claim_graph

    @property
    def profile(self) -> StylometricProfile | None:
        return self.snapshot.profile

    @property
    def manuscript(self) -> ManuscriptIR | None:
        return self.snapshot.manuscript

    @property
    def word_count_acknowledged(self) -> bool:
        return self.snapshot.word_count_acknowledged

    @property
    def use_default_stylometry_profile(self) -> bool:
        return self.snapshot.use_default_stylometry_profile

    @property
    def phase(self) -> Phase:
        return derive_phase(self.snapshot, gate_report=self.gate_report, require_gates=True)

    def phase_after_draft_approval(self) -> Phase:
        """Return the derived phase immediately after recording student compile approval."""
        return derive_phase(
            replace(self.snapshot, draft_approved_for_compile=True),
            gate_report=self.gate_report,
            require_gates=True,
        )


def _load_manuscript_flags(
    store: SequenceStore,
    manuscript: ManuscriptIR | None,
    *,
    word_count_acknowledged: bool | None,
    skip_archived_gate_queries: bool,
    compiled_archived: bool,
) -> tuple[bool, ReviewVerdict | None, bool, bool, Mapping[str, str]]:
    explicit_wc_ack = word_count_acknowledged if isinstance(word_count_acknowledged, bool) else None
    if manuscript is None:
        return bool(explicit_wc_ack), None, False, False, MappingProxyType({})
    ir_sha = manuscript.ir_sha256
    if skip_archived_gate_queries:
        effective_wc_ack = bool(explicit_wc_ack)
        passing_verdict = None
        draft_approved = False
    else:
        effective_wc_ack = (
            explicit_wc_ack
            if explicit_wc_ack is not None
            else store.is_word_count_acknowledged(ir_sha)
        )
        passing_verdict = store.load_passing_verdict_for(ir_sha)
        draft_approved = store.is_draft_approved_for_compile(ir_sha)
    compiled = store.is_compiled_for(ir_sha)
    compiled_deliverables: Mapping[str, str] = (
        MappingProxyType(store.load_compiled_deliverables(ir_sha))
        if (compiled or compiled_archived)
        else MappingProxyType({})
    )
    return effective_wc_ack, passing_verdict, draft_approved, compiled, compiled_deliverables


def load_sequence_snapshot(
    store: SequenceStore,
    *,
    word_count_acknowledged: bool | None = None,
    use_default_stylometry_profile: bool = True,
    include_profile: bool = True,
    include_resume_extras: bool = False,
) -> SequenceSnapshot:
    """Load all persisted workflow records and lifecycle flags in one SQLite snapshot."""
    with store.read_snapshot():
        arch_info = store.version_archived_info()
        version_archived = bool(arch_info["archived"])
        version_archived_reason: VersionArchiveReason | None = arch_info["reason"]
        compiled_archived = version_archived and version_archived_reason != "superseded"
        skip_archived_gate_queries = (
            compiled_archived and not include_resume_extras and not include_profile
        )
        contract = store.load_contract()
        contract_reopen_required = (
            False if skip_archived_gate_queries else store.is_contract_reopen_required()
        )
        evidence = store.load_evidence()
        manual_citations = store.load_manual_citations()
        claim_graph = store.load_claim_graph()
        plan_approved = store.is_plan_approved()
        drafting_reopen_required = (
            False if skip_archived_gate_queries else store.is_drafting_reopen_required()
        )
        db_profile = store.load_profile() if include_profile else None
        manuscript = store.load_latest_manuscript()
        latest_verdict = None if skip_archived_gate_queries else store.load_latest_review_verdict()
        (
            effective_wc_ack,
            passing_verdict,
            draft_approved,
            compiled,
            compiled_deliverables,
        ) = _load_manuscript_flags(
            store,
            manuscript,
            word_count_acknowledged=word_count_acknowledged,
            skip_archived_gate_queries=skip_archived_gate_queries,
            compiled_archived=compiled_archived,
        )
        if include_resume_extras:
            writing_sheet_status: WritingSheetStatus = store.get_writing_sheet_status()
            pending_actions: tuple[PendingAction, ...] = tuple(store.list_pending_tx())
            open_tickets: tuple[RevisionTicket, ...] = (
                tuple(t for t in latest_verdict.revision_tickets if t.status == "open")
                if latest_verdict is not None
                else ()
            )
        else:
            writing_sheet_status = "pending"
            pending_actions = ()
            open_tickets = ()

    profile = (db_profile or load_saved_stylometric_profile()) if include_profile else None
    return SequenceSnapshot(
        essay_id=store.essay_id,
        db_path=store.db_path,
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        profile=profile,
        manuscript=manuscript,
        word_count_acknowledged=effective_wc_ack,
        profile_loaded=include_profile,
        use_default_stylometry_profile=use_default_stylometry_profile,
        version_archived=version_archived,
        version_archived_reason=version_archived_reason,
        contract_reopen_required=contract_reopen_required,
        drafting_reopen_required=drafting_reopen_required,
        plan_approved=plan_approved,
        passing_verdict=passing_verdict,
        latest_verdict=latest_verdict,
        draft_approved_for_compile=draft_approved,
        compiled=compiled,
        compiled_deliverables=compiled_deliverables,
        writing_sheet_status=writing_sheet_status,
        pending_actions=pending_actions,
        open_revision_tickets=open_tickets,
        manual_citations=MappingProxyType(manual_citations),
    )


def derive_phase(
    snapshot: SequenceSnapshot,
    *,
    gate_report: GateReport | None = None,
    require_gates: bool = False,
) -> Phase:
    """Derive the deterministic 5-phase state from a snapshot and optional gate report.

    When ``gate_report`` is ``None`` and ``require_gates`` is ``False`` (fast DB-only mode
    for Companion UI polling), skips PDF verification and unified gate execution while still
    enforcing every DB-verifiable invariant (prose presence, reviewer-sealed passing verdict,
    student approval, and compile/archive flags).
    """
    if snapshot.is_compiled_archived:
        return Phase.COMPLETE
    if snapshot.contract is None or snapshot.contract_reopen_required:
        return Phase.INGEST_CONTRACT
    if snapshot.evidence is None or snapshot.claim_graph is None or not snapshot.plan_approved:
        return Phase.EVIDENCE_GRAPH
    if snapshot.drafting_reopen_required or snapshot.manuscript is None:
        return Phase.MICRO_SHEET_AND_DRAFTING
    if not snapshot.all_sections_drafted:
        return Phase.MICRO_SHEET_AND_DRAFTING
    if require_gates and gate_report is None:
        return Phase.VERIFY_AND_REVISE
    if gate_report is not None and not gate_report.passed:
        return Phase.VERIFY_AND_REVISE
    if not snapshot.review_passed or not snapshot.draft_approved_for_compile:
        return Phase.VERIFY_AND_REVISE
    return Phase.COMPLETE if snapshot.compiled else Phase.COMPILE


def derive_draft_status(
    snapshot: SequenceSnapshot,
    *,
    gate_report: GateReport | None = None,
    current_phase: Phase | None = None,
) -> str:
    """Derive the canonical student-facing draft lifecycle status from a snapshot."""
    if snapshot.is_compiled_archived:
        return "compiled"
    if not snapshot.drafted_section_ids:
        return "no_draft"
    if snapshot.remaining_section_ids:
        return "draft_in_progress"
    if gate_report is not None and not gate_report.passed:
        return "draft_awaiting_review"
    review_ok = snapshot.review_passed
    approved = snapshot.draft_approved_for_compile
    compiled_complete = snapshot.compiled and (
        current_phase is None or current_phase is Phase.COMPLETE
    )
    if compiled_complete and review_ok and approved:
        return "compiled"
    if review_ok and approved:
        return "approved_for_compile"
    if review_ok:
        return "draft_awaiting_student_approval"
    return "draft_awaiting_review"


def is_sequence_module_archived(essay_id: str) -> bool:
    """Return whether the module owning ``essay_id`` carries an archived marker."""
    parsed = parse_sequence_id(essay_id)
    if parsed is not None:
        module = parsed[0]
    elif essay_id_error(essay_id) is None:
        module = essay_id
    else:
        return False
    return is_archived(module)


def derive_ui_stage(
    snapshot: SequenceSnapshot,
    current_phase: Phase,
    *,
    module_archived: bool = False,
) -> UiStage:
    """Derive the 7-value DB-canonical UI stage from a sequence snapshot and phase."""
    if module_archived or snapshot.version_archived or current_phase is Phase.COMPLETE:
        return "archived"
    if current_phase is Phase.INGEST_CONTRACT:
        return "brief"
    if current_phase is Phase.EVIDENCE_GRAPH:
        if snapshot.plan_approved:
            return "notes"
        if snapshot.claim_graph is not None or bool(snapshot.pending_actions):
            return "plan"
        return "research"
    if current_phase is Phase.MICRO_SHEET_AND_DRAFTING:
        if bool(snapshot.drafted_section_ids) or snapshot.writing_sheet_status in (
            "imported",
            "skipped",
        ):
            return "drafting"
        return "notes"
    return "editing"


def evaluate_snapshot(snapshot: SequenceSnapshot) -> SequenceEvaluation:
    """Open verified source texts and run unified gates once for an already-loaded snapshot."""
    if snapshot.manuscript is None:
        return SequenceEvaluation(
            snapshot=snapshot,
            loaded_evidence=None,
            gate_report=None,
            evidence_files_fingerprint=(),
        )
    if not snapshot.profile_loaded:
        raise ValueError("evaluate_snapshot requires a snapshot loaded with include_profile=True")
    files_fp = evidence_files_fingerprint(
        snapshot.essay_id,
        snapshot.evidence,
        base_dir=snapshot.db_path.parent,
    )
    loaded_evidence = load_verified_source_texts(
        snapshot.essay_id,
        snapshot.evidence,
        base_dir=snapshot.db_path.parent,
    )
    gate_report = run_unified_gates(
        snapshot.manuscript,
        contract=snapshot.contract,
        evidence=snapshot.evidence,
        claim_graph=snapshot.claim_graph,
        profile=snapshot.profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded_evidence.edge_stripped_texts_by_source_id,
        page_maps_by_source_id=loaded_evidence.page_maps_by_source_id,
        disk_blockers=loaded_evidence.disk_blockers,
        word_count_acknowledged=snapshot.word_count_acknowledged,
        use_default_stylometry_profile=snapshot.use_default_stylometry_profile,
        manual_citations=snapshot.manual_citations,
    )
    return SequenceEvaluation(
        snapshot=snapshot,
        loaded_evidence=loaded_evidence,
        gate_report=gate_report,
        evidence_files_fingerprint=files_fp,
    )


def evaluate_sequence(
    store: SequenceStore,
    *,
    word_count_acknowledged: bool | None = None,
    use_default_stylometry_profile: bool = True,
    include_resume_extras: bool = False,
) -> SequenceEvaluation:
    """Load persisted sequence state once, open verified source texts, and run unified gates."""
    snapshot = load_sequence_snapshot(
        store,
        word_count_acknowledged=word_count_acknowledged,
        use_default_stylometry_profile=use_default_stylometry_profile,
        include_resume_extras=include_resume_extras,
    )
    return evaluate_snapshot(snapshot)
