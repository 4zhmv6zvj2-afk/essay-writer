"""100% deterministic Phase 5 artifact compiler for essay-writer vNext.

Compiles a reviewer-sealed ``ManuscriptIR`` into:
1. ``<module>-final.docx`` — hardened Harvard-formatted Word deliverable via ``word/word.py``.
2. ``<module>-findings.docx`` — structured rubric, gate, and stylometric audit summary.
3. ``<module>-comments.docx`` — student revision log and editorial revision tickets.
4. ``<module>-provenance.json`` — verifiable authorship timeline and cryptographic seals.

Zero LLM calls, zero ``.docx`` reverse-engineering, zero MCP transport imports.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.decisions.provenance_summary import summarize_decision_audit_provenance
from essay_writer.domain.ir import (
    AssignmentContract,
    GateFinding,
    ManuscriptIR,
    ReviewVerdict,
    RevisionDiff,
    RevisionTicket,
    RubricRow,
)
from essay_writer.domain.progress import report_progress
from essay_writer.engine.compiler_evidence import (
    build_provenance_payload,
    render_private_evidence_map_html,
)
from essay_writer.engine.compiler_evidence import (
    resolve_verified_relative_pdf_path as resolve_verified_relative_pdf_path,
)
from essay_writer.engine.compiler_paths import (
    attach_manual_citations_requirement,
    build_compiled_ai_declaration_payload,
    portable_deliverable_ref,
    resolve_confined_output_dir,
)
from essay_writer.engine.compiler_readiness import (
    CompileError as CompileError,
)
from essay_writer.engine.compiler_readiness import (
    CompileReadiness as CompileReadiness,
)
from essay_writer.engine.compiler_readiness import (
    build_word_requirements as _build_word_requirements,
)
from essay_writer.engine.compiler_readiness import (
    estimate_rendered_word_count as estimate_rendered_word_count,
)
from essay_writer.engine.compiler_readiness import (
    verify_ready_for_compile as verify_ready_for_compile,
)
from essay_writer.engine.compiler_versions import (
    generate_version_track_changes as generate_version_track_changes,
)
from essay_writer.engine.compiler_versions import maybe_write_compiled_track_changes
from essay_writer.engine.gates import (
    GateReport,
    evidence_to_word_sources,
    pack_to_render_draft,
)
from essay_writer.store.sequence_codecs import utc_now_iso
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.docx_primitives import (
    add_heading,
    drop_stale_styles_with_effects,
    new_docx,
    paragraph,
    style_document,
)
from essay_writer.word.render import render_word
from essay_writer.workspace.durable import refuse_repo_write, replace_bytes, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor, module_code, work_dir


@dataclass(frozen=True)
class CompileResult:
    """Paths and SHA-256 digests produced by deterministic Phase 5 compilation."""

    docx_path: Path
    docx_sha256: str
    findings_path: Path
    comments_path: Path
    provenance_path: Path
    ir_sha256: str
    ai_use_declaration: dict[str, Any] | None = None
    track_changes_path: Path | None = None
    track_changes_sha256: str | None = None
    evidence_map_path: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "docx_path": str(self.docx_path),
            "docx_sha256": self.docx_sha256,
            "findings_path": str(self.findings_path),
            "comments_path": str(self.comments_path),
            "provenance_path": str(self.provenance_path),
            "ir_sha256": self.ir_sha256,
        }
        if self.ai_use_declaration is not None:
            payload["ai_use_declaration"] = dict(self.ai_use_declaration)
        if self.track_changes_path is not None:
            payload["track_changes_path"] = str(self.track_changes_path)
        if self.track_changes_sha256 is not None:
            payload["track_changes_sha256"] = self.track_changes_sha256
        if self.evidence_map_path is not None:
            payload["evidence_map_path"] = str(self.evidence_map_path)
        return payload


def _serialize_docx(document: Any) -> bytes:
    drop_stale_styles_with_effects(document)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _render_findings_docx(
    *,
    prefix: str,
    sequence_id: str,
    manuscript: ManuscriptIR,
    verdict: ReviewVerdict,
    gate_report: GateReport,
    contract: AssignmentContract | None,
) -> bytes:
    document = new_docx()
    style_document(document)
    document.core_properties.title = f"{prefix} Independent Review Findings"

    add_heading(document, f"{prefix} — Independent Review Findings", level=1, size=16)
    outcome_label = "Passed" if verdict.passed else "Needs revision"
    paragraph(
        document,
        f"Sequence: {sequence_id} | Outcome: {outcome_label} | "
        f"Body words: {gate_report.word_count} | Cited sources: {len(gate_report.cited_ids)}",
    )
    paragraph(
        document,
        f"Sealed revision: {manuscript.revision} (IR SHA-256: {manuscript.ir_sha256[:16]})",
    )

    add_heading(document, "Rubric Evaluation", level=2, size=14)
    fallback_rows: Sequence[RubricRow] = contract.rubric_criteria if contract is not None else ()
    rubric_rows: Sequence[RubricRow] = verdict.rubric_rows or fallback_rows
    if rubric_rows:
        for row in rubric_rows:
            desc = f": {row.top_band_description}" if row.top_band_description else ""
            paragraph(document, f"{row.criterion} ({row.weight_percent:.0f}%){desc}")
    else:
        paragraph(document, "No individual rubric rows were recorded for this sequence.")

    add_heading(document, "Unified Gate Summary", level=2, size=14)
    cited_display = ", ".join(gate_report.cited_ids) if gate_report.cited_ids else "none"
    paragraph(
        document,
        f"Required checks passed: {'Yes' if gate_report.passed else 'No'} "
        f"(Blockers: {len(gate_report.blockers)}, Advisories: {len(gate_report.advisories)}). "
        f"Cited markers: {cited_display}.",
    )

    add_heading(document, "Stylometric & Craft Findings", level=2, size=14)
    combined_findings: list[GateFinding] = []
    seen: set[tuple[str, str | None, str | None, str]] = set()
    for item in (*verdict.craft_findings, *gate_report.advisories):
        key = (item.code, item.section_id, item.sentence_id, item.message)
        if key not in seen:
            seen.add(key)
            combined_findings.append(item)

    if combined_findings:
        for finding in combined_findings:
            loc = f" [{finding.section_id}]" if finding.section_id else ""
            tail = f" Suggestion: {finding.remediation}" if finding.remediation else ""
            paragraph(
                document,
                f"[{finding.gate_group}/{finding.severity}]{loc} {finding.message}{tail}",
            )
    else:
        paragraph(document, "No stylometric or craft findings flagged.")

    return _serialize_docx(document)


def _render_comments_docx(
    *,
    prefix: str,
    sequence_id: str,
    revision_log: Sequence[RevisionDiff],
    revision_tickets: Sequence[RevisionTicket],
) -> bytes:
    document = new_docx()
    style_document(document)
    document.core_properties.title = f"{prefix} Revision and Editorial Notes"

    add_heading(document, f"{prefix} — Revision & Editorial Notes", level=1, size=16)
    paragraph(document, f"Sequence: {sequence_id}")

    add_heading(document, "Revision History", level=2, size=14)
    if revision_log:
        for diff in revision_log:
            paragraph(
                document,
                f"Rev {diff.revision} ({diff.actor}, {diff.timestamp_utc}) "
                f"[{diff.section_id}]: {diff.summary}",
            )
    else:
        paragraph(document, "No revision log entries recorded.")

    add_heading(document, "Review Revision Tickets", level=2, size=14)
    if revision_tickets:
        for ticket in revision_tickets:
            response = f" | Response: {ticket.student_response}" if ticket.student_response else ""
            paragraph(
                document,
                f"{ticket.ticket_id} [{ticket.section_id}] ({ticket.status}): "
                f"{ticket.reason} -> {ticket.suggested_action}{response}",
            )
    else:
        paragraph(document, "No revision tickets recorded.")

    return _serialize_docx(document)


def _build_deliverable_seal_records(
    *,
    db_parent: Path,
    manuscript: ManuscriptIR,
    docx_path: Path,
    docx_sha256: str,
    findings_path: Path,
    findings_sha256: str,
    comments_path: Path,
    comments_sha256: str,
    provenance_path: Path,
    track_changes_path: Path | None,
    track_changes_sha256: str | None,
) -> tuple[dict[str, str], dict[str, str], dict[str, Any]]:
    recorded_deliverables: dict[str, str] = {
        "docx_path": portable_deliverable_ref(docx_path, db_parent),
        "findings_path": portable_deliverable_ref(findings_path, db_parent),
        "comments_path": portable_deliverable_ref(comments_path, db_parent),
        "provenance_path": portable_deliverable_ref(provenance_path, db_parent),
    }
    recorded_hashes: dict[str, str] = {
        docx_path.name: docx_sha256,
        findings_path.name: findings_sha256,
        comments_path.name: comments_sha256,
    }
    archive_details: dict[str, Any] = {
        "ir_sha256": manuscript.ir_sha256,
        "docx_sha256": docx_sha256,
        "findings_sha256": findings_sha256,
        "comments_sha256": comments_sha256,
        "docx_file": docx_path.name,
        "findings_file": findings_path.name,
        "comments_file": comments_path.name,
        "provenance_file": provenance_path.name,
    }
    if track_changes_path is not None and track_changes_sha256 is not None:
        recorded_deliverables["track_changes_path"] = portable_deliverable_ref(
            track_changes_path, db_parent
        )
        recorded_hashes[track_changes_path.name] = track_changes_sha256
        archive_details["track_changes_sha256"] = track_changes_sha256
        archive_details["track_changes_file"] = track_changes_path.name
    return recorded_deliverables, recorded_hashes, archive_details


def compile_deliverables(
    essay_id: str,
    *,
    store: SequenceStore | None = None,
    output_dir: Path | None = None,
    word_count_acknowledged: bool | None = None,
) -> CompileResult:
    """Deterministically compile final Word deliverables and verifiable provenance.

    Refuses with ``CompileError`` unless a saved ``ManuscriptIR`` exists, a passing
    independent ``ReviewVerdict`` is sealed to ``manuscript.ir_sha256``, and all
    unified gate blockers pass.
    """
    active_store = store if store is not None else SequenceStore(essay_id)
    expected_work_dir = work_dir(essay_id)
    dest_dir = resolve_confined_output_dir(
        output_dir,
        expected_work_dir,
        allowed_root=expected_work_dir,
        error_cls=CompileError,
        outside_message="Compiled deliverables can only be written inside the active essay folder.",
        traversal_message="Compiled deliverables cannot use parent-directory traversal.",
        symlink_message="Compiled deliverables cannot be written through a symbolic link.",
    )

    report_progress(1, 4, "Checking draft readiness")
    readiness = verify_ready_for_compile(
        active_store,
        require_student_approval=True,
        word_count_acknowledged=word_count_acknowledged,
    )
    manuscript = readiness.manuscript
    verdict = readiness.verdict
    gate_report = readiness.gate_report
    contract = readiness.evaluation.contract
    evidence = readiness.evaluation.evidence

    prefix = module_code(essay_id)
    docx_path = dest_dir / f"{prefix}-final.docx"
    findings_path = dest_dir / f"{prefix}-findings.docx"
    comments_path = dest_dir / f"{prefix}-comments.docx"
    provenance_path = dest_dir / f"{prefix}-provenance.json"
    evidence_map_path = dest_dir / f"{prefix}-evidence-map.html"

    for path in (docx_path, findings_path, comments_path, provenance_path, evidence_map_path):
        refuse_repo_write(path)
    if has_symlink_ancestor(evidence_map_path):
        raise CompileError(
            "symlink-refused",
            "Private evidence map cannot be written through a symbolic link.",
        )

    active_style = contract.referencing_style if contract is not None else "harvard_ctr"
    manual_citations = readiness.evaluation.snapshot.manual_citations
    draft_record = pack_to_render_draft(manuscript, referencing_style=active_style)
    word_sources = evidence_to_word_sources(evidence)
    requirements = attach_manual_citations_requirement(
        _build_word_requirements(essay_id, manuscript, contract),
        manual_citations,
    )

    report_progress(2, 4, "Building Word essay")
    try:
        final_docx_bytes = render_word(draft_record, word_sources, requirements)
    except Exception as exc:
        raise CompileError(
            "word-render-failed",
            f"Failed to compile the Word document: {exc}",
        ) from exc

    report_progress(3, 4, "Building review notes and evidence map")
    docx_sha256 = hashlib.sha256(final_docx_bytes).hexdigest()
    findings_bytes = _render_findings_docx(
        prefix=prefix,
        sequence_id=active_store.essay_id,
        manuscript=manuscript,
        verdict=verdict,
        gate_report=gate_report,
        contract=contract,
    )
    findings_sha256 = hashlib.sha256(findings_bytes).hexdigest()
    comments_bytes = _render_comments_docx(
        prefix=prefix,
        sequence_id=active_store.essay_id,
        revision_log=manuscript.student_revision_log,
        revision_tickets=verdict.revision_tickets,
    )
    comments_sha256 = hashlib.sha256(comments_bytes).hexdigest()

    compiled_at = utc_now_iso()
    dest_dir.mkdir(parents=True, exist_ok=True)
    replace_bytes(docx_path, final_docx_bytes)
    replace_bytes(findings_path, findings_bytes)
    replace_bytes(comments_path, comments_bytes)

    track_changes_path, track_changes_sha256 = maybe_write_compiled_track_changes(
        essay_id=essay_id,
        store_essay_id=active_store.essay_id,
        prefix=prefix,
        dest_dir=dest_dir,
        manuscript=manuscript,
        final_docx_bytes=final_docx_bytes,
    )

    recorded_deliverables, recorded_hashes, archive_details = _build_deliverable_seal_records(
        db_parent=active_store.db_path.parent,
        manuscript=manuscript,
        docx_path=docx_path,
        docx_sha256=docx_sha256,
        findings_path=findings_path,
        findings_sha256=findings_sha256,
        comments_path=comments_path,
        comments_sha256=comments_sha256,
        provenance_path=provenance_path,
        track_changes_path=track_changes_path,
        track_changes_sha256=track_changes_sha256,
    )

    evidence_map_html = render_private_evidence_map_html(
        essay_id=active_store.essay_id,
        seq_dir=active_store.db_path.parent,
        dest_dir=dest_dir,
        manuscript=manuscript,
        contract=contract,
        evidence=evidence,
        gate_report=gate_report,
        referencing_style=active_style,
        compiled_at=compiled_at,
        manual_citations=manual_citations,
    )
    refuse_repo_write(evidence_map_path)
    if has_symlink_ancestor(evidence_map_path):
        raise CompileError(
            "symlink-refused",
            "Private evidence map cannot be written through a symbolic link.",
        )
    replace_text(evidence_map_path, evidence_map_html)

    decision_ai_audit = summarize_decision_audit_provenance(active_store.db_path.parent)

    def _write_provenance(events: list[dict[str, Any]]) -> None:
        provenance_payload = build_provenance_payload(
            sequence_id=active_store.essay_id,
            manuscript=manuscript,
            docx_sha256=docx_sha256,
            contract=contract,
            evidence=evidence,
            verdict=verdict,
            gate_report=gate_report,
            provenance_events=events,
            compiled_at=compiled_at,
            decision_ai_audit=decision_ai_audit,
        )
        provenance_text = json.dumps(provenance_payload, indent=2, ensure_ascii=False) + "\n"
        refuse_repo_write(provenance_path)
        replace_text(provenance_path, provenance_text)

    provenance_events = active_store.seal_compiled_and_archive(
        manuscript.ir_sha256,
        deliverables=recorded_deliverables,
        deliverable_hashes=recorded_hashes,
        actor="system",
        compiled_provenance=(
            f"Compiled final deliverables for {prefix}",
            archive_details,
        ),
        before_commit=_write_provenance,
    )

    ai_use_declaration = build_compiled_ai_declaration_payload(
        essay_id=active_store.essay_id,
        manuscript=manuscript,
        contract=contract,
        evidence=evidence,
        verdict=verdict,
        gate_report=gate_report,
        provenance_events=provenance_events,
    )

    report_progress(4, 4, "Finishing essay export")
    return CompileResult(
        docx_path=docx_path,
        docx_sha256=docx_sha256,
        findings_path=findings_path,
        comments_path=comments_path,
        provenance_path=provenance_path,
        ir_sha256=manuscript.ir_sha256,
        ai_use_declaration=ai_use_declaration,
        track_changes_path=track_changes_path,
        track_changes_sha256=track_changes_sha256,
        evidence_map_path=evidence_map_path,
    )
