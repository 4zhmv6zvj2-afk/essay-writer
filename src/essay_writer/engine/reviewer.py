"""Independent read-only reviewer engine for essay-writer vNext.

Inspection opens ``sequence.db`` strictly via ``SequenceStore.open_readonly``
(SQLite ``?mode=ro`` + ``PRAGMA query_only = ON``), making manuscript mutation
physically impossible during review. Verdicts are cryptographically sealed to
``manuscript.ir_sha256`` and hard gate blockers can never be rubber-stamped.

Zero MCP transport or server imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from essay_writer.domain.ir import (
    AssignmentContract,
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    ReviewVerdict,
    RevisionTicket,
    RubricRow,
    StylometricProfile,
)
from essay_writer.engine.evidence_verify import load_verified_source_texts
from essay_writer.engine.gates import GateReport, run_unified_gates
from essay_writer.store.sequence_db import SequenceStore


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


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

    def to_dict(self) -> dict[str, Any]:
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
        }


def inspect_for_review(
    essay_id: str,
    *,
    db_path: Path | None = None,
    word_count_acknowledged: bool | None = None,
) -> ReviewContext:
    """Inspect a sequence via strict read-only SQLite access and run unified gates."""
    ro_store = SequenceStore.open_readonly(essay_id, db_path=db_path)
    manuscript = ro_store.load_latest_manuscript()
    if manuscript is None:
        raise ValueError(f"No saved manuscript found for review in sequence {essay_id!r}.")

    contract = ro_store.load_contract()
    evidence = ro_store.load_evidence()
    profile = ro_store.load_profile()
    prior_verdict = ro_store.load_latest_review_verdict()

    effective_wc_ack = (
        ro_store.is_word_count_acknowledged(manuscript.ir_sha256)
        if word_count_acknowledged is None
        else word_count_acknowledged
    )
    loaded_evidence = load_verified_source_texts(
        ro_store.essay_id,
        evidence,
        base_dir=ro_store.db_path.parent,
    )
    gate_report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        profile=profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
        disk_blockers=loaded_evidence.disk_blockers,
        word_count_acknowledged=effective_wc_ack,
        use_default_stylometry_profile=True,
    )

    return ReviewContext(
        essay_id=ro_store.essay_id,
        manuscript=manuscript,
        contract=contract,
        evidence=evidence,
        profile=profile,
        gate_report=gate_report,
        prior_verdict=prior_verdict,
    )


def build_review_verdict(
    context: ReviewContext,
    *,
    passed: bool,
    rubric_rows: Sequence[RubricRow] = (),
    extra_craft_findings: Sequence[GateFinding] = (),
    revision_tickets: Sequence[RevisionTicket] = (),
    created_at: str = "",
) -> ReviewVerdict:
    """Build a tamper-evident ReviewVerdict sealed to ``context.manuscript.ir_sha256``.

    Hard gate blockers always force ``passed=False`` so failing drafts can never
    be rubber-stamped.
    """
    if not isinstance(context, ReviewContext):
        raise TypeError(f"context must be ReviewContext, got {type(context).__name__}")
    if not isinstance(passed, bool):
        raise TypeError(f"passed must be bool, got {type(passed).__name__}")

    has_blockers = len(context.gate_report.blockers) > 0
    effective_passed = bool(passed) and not has_blockers

    merged_findings: list[GateFinding] = []
    seen_keys: set[tuple[str, str | None, str | None, str]] = set()

    def _add_finding(finding: GateFinding) -> None:
        key = (finding.code, finding.section_id, finding.sentence_id, finding.message)
        if key not in seen_keys:
            seen_keys.add(key)
            merged_findings.append(finding)

    # Surface any hard blockers first, then Gate 3/4 voice & stylometry advisories,
    # then reviewer-supplied craft findings.
    for finding in context.gate_report.blockers:
        _add_finding(finding)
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
        )
    )
    store.save_review_verdict(sealed, actor="reviewer")
    return sealed
