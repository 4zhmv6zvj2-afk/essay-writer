"""Per-call sequence evaluation orchestrating persisted state, verified sources, and unified gates.

Strictly per-call with zero cross-call caching so edits to ``sequence.db`` or on-disk
source PDFs are always observed immediately. Zero MCP transport or server imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    ManuscriptIR,
    StylometricProfile,
)
from essay_writer.engine.evidence_verify import (
    LoadedEvidenceTexts,
    evidence_files_fingerprint,
    load_verified_source_texts,
)
from essay_writer.engine.gates import GateReport, run_unified_gates
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile


@dataclass(frozen=True)
class SequenceEvaluation:
    """Immutable per-call snapshot of a sequence's persisted inputs and live gate report."""

    essay_id: str
    db_path: Path
    contract: AssignmentContract | None
    evidence: EvidenceCatalog | None
    claim_graph: ClaimGraph | None
    profile: StylometricProfile | None
    manuscript: ManuscriptIR | None
    loaded_evidence: LoadedEvidenceTexts | None
    gate_report: GateReport | None
    word_count_acknowledged: bool
    use_default_stylometry_profile: bool = True
    evidence_files_fingerprint: tuple[tuple[str, str, int, int], ...] = ()


def evaluate_sequence(
    store: SequenceStore,
    *,
    word_count_acknowledged: bool | None = None,
    use_default_stylometry_profile: bool = True,
) -> SequenceEvaluation:
    """Load persisted sequence state, open verified source texts, and run unified gates once.

    Strictly per-call with zero cross-call caching. When no manuscript is saved yet,
    skips PDF opening and gate execution and returns ``loaded_evidence=None`` and
    ``gate_report=None``.
    """
    with store.read_snapshot():
        contract = store.load_contract()
        evidence = store.load_evidence()
        claim_graph = store.load_claim_graph()
        profile = store.load_profile() or load_saved_stylometric_profile()
        manuscript = store.load_latest_manuscript()
        if manuscript is None:
            return SequenceEvaluation(
                essay_id=store.essay_id,
                db_path=store.db_path,
                contract=contract,
                evidence=evidence,
                claim_graph=claim_graph,
                profile=profile,
                manuscript=None,
                loaded_evidence=None,
                gate_report=None,
                word_count_acknowledged=(
                    word_count_acknowledged if isinstance(word_count_acknowledged, bool) else False
                ),
                use_default_stylometry_profile=use_default_stylometry_profile,
                evidence_files_fingerprint=(),
            )
        effective_wc_ack = (
            word_count_acknowledged
            if isinstance(word_count_acknowledged, bool)
            else store.is_word_count_acknowledged(manuscript.ir_sha256)
        )
    files_fp = evidence_files_fingerprint(
        store.essay_id,
        evidence,
        base_dir=store.db_path.parent,
    )
    loaded_evidence = load_verified_source_texts(
        store.essay_id,
        evidence,
        base_dir=store.db_path.parent,
    )
    gate_report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        profile=profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded_evidence.edge_stripped_texts_by_source_id,
        disk_blockers=loaded_evidence.disk_blockers,
        word_count_acknowledged=effective_wc_ack,
        use_default_stylometry_profile=use_default_stylometry_profile,
    )
    return SequenceEvaluation(
        essay_id=store.essay_id,
        db_path=store.db_path,
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        profile=profile,
        manuscript=manuscript,
        loaded_evidence=loaded_evidence,
        gate_report=gate_report,
        word_count_acknowledged=effective_wc_ack,
        use_default_stylometry_profile=use_default_stylometry_profile,
        evidence_files_fingerprint=files_fp,
    )
