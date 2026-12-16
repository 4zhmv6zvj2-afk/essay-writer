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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from essay_writer.domain.ai_declaration import build_ai_use_declaration
from essay_writer.domain.ir import (
    SCHEMA_VERSION,
    AssignmentContract,
    EvidenceCatalog,
    GateFinding,
    ManuscriptIR,
    ReviewVerdict,
    RevisionDiff,
    RevisionTicket,
    RubricRow,
)
from essay_writer.domain.manuscript_codec import manuscript_to_pack
from essay_writer.engine.gates import GateReport, blocked_cover_field_keys
from essay_writer.engine.sequence_eval import SequenceEvaluation, evaluate_sequence
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.docx_primitives import (
    add_heading,
    drop_stale_styles_with_effects,
    extract_docx_body,
    new_docx,
    open_docx_safe,
    paragraph,
    style_document,
)
from essay_writer.word.render import count_rendered_words, render_word
from essay_writer.word.track_changes import TrackChangesSection, write_track_changes_docx
from essay_writer.workspace.durable import refuse_repo_write, replace_bytes, replace_text
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    essay_dir,
    essay_id_error,
    module_code,
    relative,
    sequence_number,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.vnext_projects import canonical_version_number


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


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
        return payload


def _pack_to_render_draft(
    manuscript: ManuscriptIR,
    *,
    referencing_style: str | None = None,
) -> dict[str, Any]:
    pack = manuscript_to_pack(manuscript, referencing_style=referencing_style)
    sections_out: list[dict[str, Any]] = []
    for sec in pack["sections"]:
        body = str(sec.get("body") or "")
        paras = [block.strip() for block in body.split("\n\n") if block.strip()]
        sec_entry: dict[str, Any] = {
            "heading": str(sec.get("heading") or ""),
            "paragraphs": paras,
        }
        sec_id = str(sec.get("section_id") or "").strip()
        if sec_id:
            sec_entry["section_id"] = sec_id
        sections_out.append(sec_entry)

    draft: dict[str, Any] = {
        "title": str(pack.get("title") or manuscript.sequence_id),
        "sections": sections_out,
    }
    if pack.get("referencing_style"):
        draft["referencing_style"] = pack["referencing_style"]
    if pack.get("tables"):
        draft["tables"] = pack["tables"]
    if pack.get("figures"):
        draft["figures"] = pack["figures"]
    return draft


def _evidence_to_word_sources(evidence: EvidenceCatalog | None) -> list[dict[str, Any]]:
    if evidence is None:
        return []
    rows: list[dict[str, Any]] = []
    for rec in evidence.records:
        author_text = "; ".join(rec.authors) if rec.authors else ""
        entry: dict[str, Any] = {
            "short_id": rec.source_id,
            "id": rec.source_id,
            "source_id": rec.source_id,
            "title": rec.title,
            "author": author_text,
            "authors": list(rec.authors),
            "year": rec.year,
        }
        if rec.editors:
            entry["editors"] = list(rec.editors)
        if rec.translators:
            entry["translators"] = list(rec.translators)
        if rec.published_date:
            entry["published_date"] = rec.published_date
        if rec.journal:
            entry["journal"] = rec.journal
            entry["container"] = rec.journal
        if rec.container_title_short:
            entry["container_title_short"] = rec.container_title_short
        if rec.subtitle:
            entry["subtitle"] = rec.subtitle
        if rec.volume:
            entry["volume"] = rec.volume
        if rec.issue:
            entry["issue"] = rec.issue
        if rec.pages:
            entry["pages"] = rec.pages
        if rec.article_number:
            entry["article_number"] = rec.article_number
        if rec.publisher:
            entry["publisher"] = rec.publisher
        if rec.place:
            entry["place"] = rec.place
        if rec.institution:
            entry["institution"] = rec.institution
        if rec.edition:
            entry["edition"] = rec.edition
        if rec.genre:
            entry["genre"] = rec.genre
        if rec.report_number:
            entry["report_number"] = rec.report_number
            entry["number"] = rec.report_number
        if rec.organisation_abbreviation:
            entry["organisation_abbreviation"] = rec.organisation_abbreviation
        if rec.is_dynamic_web:
            entry["is_dynamic_web"] = True
        if rec.url:
            entry["url"] = rec.url
        if rec.accessed:
            entry["accessed"] = rec.accessed
        if rec.source_type:
            entry["source_type"] = rec.source_type
            entry["type"] = rec.source_type
        if rec.doi:
            entry["doi"] = rec.doi
        if rec.isbn:
            entry["isbn"] = rec.isbn
        if rec.issn:
            entry["issn"] = rec.issn
        if rec.pmid:
            entry["pmid"] = rec.pmid
        if rec.arxiv_id:
            entry["arxiv_id"] = rec.arxiv_id
        if rec.version:
            entry["version"] = rec.version
        if rec.archive:
            entry["archive"] = rec.archive
        if rec.original_date:
            entry["original_date"] = rec.original_date
        if rec.original_title:
            entry["original_title"] = rec.original_title
        if rec.short_title:
            entry["short_title"] = rec.short_title
        if rec.handle:
            entry["handle"] = rec.handle
        if rec.descriptors:
            entry["descriptors"] = list(rec.descriptors)
        if rec.translated_title:
            entry["translated_title"] = rec.translated_title
        if rec.part_label:
            entry["part_label"] = rec.part_label
        if rec.jurisdiction:
            entry["jurisdiction"] = rec.jurisdiction
        if rec.legal_citation:
            entry["legal_citation"] = rec.legal_citation
        if rec.court:
            entry["court"] = rec.court
        if rec.archive_id:
            entry["archive_id"] = rec.archive_id
        if rec.conference_name:
            entry["conference_name"] = rec.conference_name
        if rec.conference_location:
            entry["conference_location"] = rec.conference_location
        if rec.conference_date:
            entry["conference_date"] = rec.conference_date
        if rec.other_contributors:
            entry["other_contributors"] = [
                {"name": name, "role": role} for name, role in rec.other_contributors
            ]
        if rec.locator:
            entry["locator"] = rec.locator
        if rec.printed_pages:
            entry["printed_pages"] = list(rec.printed_pages)
        if rec.retracted:
            entry["retracted"] = True
        rows.append(entry)
    return rows


def estimate_rendered_word_count(
    manuscript: ManuscriptIR,
    evidence: EvidenceCatalog | None,
    *,
    referencing_style: str = "harvard_ctr",
    exclude_in_text_citations: bool = False,
) -> int:
    """Compute the deterministic rendered body word count for ``manuscript`` under ``referencing_style``."""
    draft_record = _pack_to_render_draft(manuscript, referencing_style=referencing_style)
    word_sources = _evidence_to_word_sources(evidence)
    return count_rendered_words(
        draft_record,
        word_sources,
        {
            "referencing_style": referencing_style,
            "exclude_in_text_citations": exclude_in_text_citations,
        },
    )


def _build_word_requirements(
    essay_id: str,
    manuscript: ManuscriptIR,
    contract: AssignmentContract | None,
) -> dict[str, Any]:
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
        requirements["page_layout"] = {
            "justify": contract.cover_spec.layout_justified,
        }
        cover = contract.cover_spec
        if cover.field_values:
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
                if not key_clean or not val_clean:
                    continue
                if key_clean.casefold() in blocked_keys:
                    continue
                norm_k = " ".join(key_clean.casefold().replace("_", " ").replace("-", " ").split())
                if norm_k in {"programme", "program"}:
                    requirements["programme"] = val_clean
                    continue
                if norm_k == "module title":
                    requirements["module_title"] = val_clean
                    continue
                if norm_k in {"module code", "module"}:
                    requirements["module_code"] = val_clean
                    continue
                if norm_k in {"title", "assignment title", "essay title"}:
                    requirements["title"] = val_clean
                    continue
                if norm_k in {
                    "registration number",
                    "student number",
                    "student id",
                    "student no",
                    "candidate number",
                }:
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
    return requirements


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
    rubric_rows: Sequence[RubricRow] = (
        verdict.rubric_rows
        if verdict.rubric_rows
        else (contract.rubric_criteria if contract is not None else ())
    )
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


def _build_provenance_payload(
    *,
    sequence_id: str,
    manuscript: ManuscriptIR,
    docx_sha256: str,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    verdict: ReviewVerdict,
    gate_report: GateReport,
    provenance_events: Sequence[dict[str, Any]],
    compiled_at: str,
) -> dict[str, Any]:
    opened_sources = (
        [
            {
                "source_id": rec.source_id,
                "title": rec.title,
                "authors": list(rec.authors),
                "year": rec.year,
                "doi": rec.doi,
                "locator": rec.locator,
                "printed_pages": list(rec.printed_pages),
            }
            for rec in evidence.records
        ]
        if evidence is not None
        else []
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "sequence_id": sequence_id,
        "ir_sha256": manuscript.ir_sha256,
        "docx_sha256": docx_sha256,
        "contract_sha256": (
            contract.content_sha256() if contract is not None else manuscript.contract_sha256
        ),
        "evidence_sha256": (
            evidence.catalog_sha256 if evidence is not None else manuscript.evidence_sha256
        ),
        "word_count": gate_report.word_count,
        "cited_source_ids": list(gate_report.cited_ids),
        "opened_sources": opened_sources,
        "writing_sheet_seed_count": len(manuscript.seed_notes),
        "student_approved_ir_sha256": manuscript.ir_sha256,
        "revision_log": [diff.to_dict() for diff in manuscript.student_revision_log],
        "review_seal": verdict.to_dict(),
        "compiled_at": compiled_at,
        "provenance_events": [
            event for event in provenance_events if event.get("event_type") != "gate_blockers"
        ],
    }


@dataclass(frozen=True)
class CompileReadiness:
    """Verified pre-approval or pre-compile snapshot produced by ``verify_ready_for_compile``."""

    evaluation: SequenceEvaluation
    manuscript: ManuscriptIR
    verdict: ReviewVerdict
    gate_report: GateReport
    word_count_acknowledged: bool


def verify_ready_for_compile(
    store: SequenceStore,
    *,
    require_student_approval: bool = True,
    expected_ir_sha256: str | None = None,
    expected_contract_sha256: str | None = None,
    expected_evidence_sha256: str | None = None,
    word_count_acknowledged: bool | None = None,
) -> CompileReadiness:
    """Verify archive lock, manuscript/SHA bindings, plan approval, verdict, live gates, and approval."""
    if store.is_version_archived():
        raise CompileError(
            "version-archived-readonly",
            f"Version {store.essay_id} is finished and archived so your approved Word file stays protected. "
            "Start a new version to make changes.",
        )

    manuscript = store.load_latest_manuscript()
    if manuscript is None:
        raise CompileError(
            "missing-manuscript",
            "No saved draft exists yet. Draft and save your sections before compiling."
            if require_student_approval
            else "No saved draft exists yet. Draft and review your sections before approving for Word export.",
        )

    if expected_ir_sha256 is not None:
        cleaned = expected_ir_sha256.strip()
        if not cleaned or cleaned != manuscript.ir_sha256:
            raise CompileError(
                "unreviewed-manuscript",
                "Your draft changed since this approval preview was created. "
                "Run independent review on the latest draft before approving it for Word export.",
                details={"ir_sha256": manuscript.ir_sha256},
            )

    contract = store.load_contract()
    evidence = store.load_evidence()
    claim_graph = store.load_claim_graph()

    if store.is_contract_reopen_required() or (
        contract is not None and claim_graph is not None and not store.is_plan_approved()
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
    if store.is_drafting_reopen_required():
        raise CompileError(
            "unreviewed-manuscript",
            (
                "Drafting was reopened for this version. Finish revising and re-run independent review before compiling."
                if require_student_approval
                else "Drafting was reopened for this version. Finish revising and run independent review before approving."
            ),
            details={"ir_sha256": manuscript.ir_sha256},
        )

    live_contract_sha = contract.content_sha256() if contract is not None else ""
    if (
        expected_contract_sha256 is not None
        and expected_contract_sha256.strip()
        and expected_contract_sha256.strip() != live_contract_sha
    ) or (
        contract is not None
        and manuscript.contract_sha256
        and manuscript.contract_sha256 != live_contract_sha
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

    live_evidence_sha = evidence.catalog_sha256 if evidence is not None else ""
    if (
        expected_evidence_sha256 is not None
        and expected_evidence_sha256.strip()
        and expected_evidence_sha256.strip() != live_evidence_sha
    ) or (
        evidence is not None
        and manuscript.evidence_sha256
        and manuscript.evidence_sha256 != live_evidence_sha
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

    verdict = store.load_passing_verdict_for(manuscript.ir_sha256)
    if (
        verdict is None
        or not verdict.passed
        or verdict.reviewer_seat != "reviewer"
        or verdict.ir_sha256 != manuscript.ir_sha256
    ):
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

    evaluation = evaluate_sequence(
        store,
        word_count_acknowledged=word_count_acknowledged,
    )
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

    if require_student_approval and not store.is_draft_approved_for_compile(manuscript.ir_sha256):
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
    dest_dir = Path(output_dir) if output_dir is not None else expected_work_dir
    refuse_repo_write(dest_dir)
    if output_dir is not None:
        raw_out = str(output_dir)
        if "\x00" in raw_out or "\n" in raw_out or "\r" in raw_out or raw_out.startswith("~"):
            raise CompileError(
                "invalid-output-dir",
                "Compiled deliverables can only be written inside the active essay folder.",
            )
        if ".." in dest_dir.parts:
            raise CompileError(
                "invalid-output-dir",
                "Compiled deliverables cannot use parent-directory traversal.",
            )
        cur = dest_dir
        while True:
            is_os_root_link = cur.parent == cur.parent.parent and cur.name in {"var", "tmp", "etc"}
            if cur.is_symlink() and not is_os_root_link:
                raise CompileError(
                    "invalid-output-dir",
                    "Compiled deliverables cannot be written through a symbolic link.",
                )
            if cur.parent == cur:
                break
            cur = cur.parent
        try:
            dest_resolved = dest_dir.resolve()
            work_resolved = expected_work_dir.resolve()
        except OSError as exc:
            raise CompileError(
                "invalid-output-dir",
                "Compiled deliverables can only be written inside the active essay folder.",
            ) from exc
        if not dest_resolved.is_relative_to(work_resolved):
            raise CompileError(
                "invalid-output-dir",
                "Compiled deliverables can only be written inside the active essay folder.",
            )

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

    for path in (docx_path, findings_path, comments_path, provenance_path):
        refuse_repo_write(path)

    active_style = contract.referencing_style if contract is not None else "harvard_ctr"
    draft_record = _pack_to_render_draft(manuscript, referencing_style=active_style)
    word_sources = _evidence_to_word_sources(evidence)
    requirements = _build_word_requirements(essay_id, manuscript, contract)

    try:
        final_docx_bytes = render_word(draft_record, word_sources, requirements)
    except Exception as exc:
        raise CompileError(
            "word-render-failed",
            f"Failed to compile the Word document: {exc}",
        ) from exc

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

    compiled_at = _utc_now_iso()
    dest_dir.mkdir(parents=True, exist_ok=True)
    replace_bytes(docx_path, final_docx_bytes)
    replace_bytes(findings_path, findings_bytes)
    replace_bytes(comments_path, comments_bytes)

    track_changes_path: Path | None = None
    track_changes_sha256: str | None = None
    curr_version = sequence_number(essay_id) or sequence_number(active_store.essay_id)
    if curr_version is not None and curr_version >= 2:
        prev_version = curr_version - 1
        versions_dir = essay_dir(prefix) / "versions"
        if (
            versions_dir.is_dir()
            and not _has_symlink_ancestor(versions_dir)
            and not versions_dir.is_symlink()
        ):
            try:
                prev_snap = _load_version_snapshot_readonly(versions_dir, prefix, prev_version)
            except (CompileError, OSError, ValueError):
                prev_snap = None
            if prev_snap is not None and prev_snap.has_content:
                curr_snap = _VersionSnapshot(
                    version=curr_version,
                    docx_sections=_sections_from_docx_source(final_docx_bytes),
                    manuscript_sections=_sections_from_manuscript(manuscript),
                    title=manuscript.title or prefix,
                )
                from_secs, to_secs = _select_comparable_sections(prev_snap, curr_snap)
                if from_secs or to_secs:
                    candidate_tc = (
                        dest_dir / f"{prefix}-track-changes-v{prev_version}-to-v{curr_version}.docx"
                    )
                    refuse_repo_write(candidate_tc)
                    tc_stats = write_track_changes_docx(
                        candidate_tc,
                        module=prefix,
                        from_version=prev_version,
                        to_version=curr_version,
                        from_sections=from_secs,
                        to_sections=to_secs,
                        title=manuscript.title or prefix,
                    )
                    track_changes_path = tc_stats.output_path
                    track_changes_sha256 = tc_stats.sha256

    def _portable_deliverable_ref(path: Path) -> str:
        try:
            if path.parent.resolve() == active_store.db_path.parent.resolve():
                return path.name
        except OSError:
            pass
        try:
            if path.resolve().is_relative_to(workspace_root().resolve()):
                return relative(path)
        except OSError:
            pass
        return path.name

    recorded_deliverables: dict[str, str] = {
        "docx_path": _portable_deliverable_ref(docx_path),
        "findings_path": _portable_deliverable_ref(findings_path),
        "comments_path": _portable_deliverable_ref(comments_path),
        "provenance_path": _portable_deliverable_ref(provenance_path),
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
        recorded_deliverables["track_changes_path"] = _portable_deliverable_ref(track_changes_path)
        recorded_hashes[track_changes_path.name] = track_changes_sha256
        archive_details["track_changes_sha256"] = track_changes_sha256
        archive_details["track_changes_file"] = track_changes_path.name

    active_store.record_compiled(
        manuscript.ir_sha256,
        deliverables=recorded_deliverables,
        deliverable_hashes=recorded_hashes,
    )
    active_store.mark_version_archived(
        manuscript.ir_sha256,
        actor="system",
        compiled_provenance=(
            f"Compiled final deliverables for {prefix}",
            archive_details,
        ),
    )

    provenance_events = active_store.list_provenance()
    provenance_payload = _build_provenance_payload(
        sequence_id=active_store.essay_id,
        manuscript=manuscript,
        docx_sha256=docx_sha256,
        contract=contract,
        evidence=evidence,
        verdict=verdict,
        gate_report=gate_report,
        provenance_events=provenance_events,
        compiled_at=compiled_at,
    )
    provenance_text = json.dumps(provenance_payload, indent=2, ensure_ascii=False) + "\n"
    replace_text(provenance_path, provenance_text)

    # Chat-only University AI-Use Declaration (NEVER written into <module>-final.docx).
    ai_use_declaration = build_ai_use_declaration(
        essay_id=active_store.essay_id,
        question=contract.question if contract is not None else manuscript.title,
        genre=contract.genre if contract is not None else "essay",
        body_words=gate_report.word_count,
        verified_source_count=len(evidence.active_records()) if evidence is not None else 0,
        cited_source_count=len(gate_report.cited_ids),
        student_seed_count=len(manuscript.seed_notes),
        provenance_events=provenance_events,
        review_passed=bool(verdict.passed),
        student_approved=True,
    )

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
    )


_OS_ROOT_SYMLINK_NAMES = frozenset({"var", "tmp", "etc"})


@dataclass(frozen=True)
class _VersionSnapshot:
    version: int
    docx_sections: tuple[TrackChangesSection, ...]
    manuscript_sections: tuple[TrackChangesSection, ...]
    title: str | None = None

    @property
    def has_content(self) -> bool:
        return bool(self.docx_sections or self.manuscript_sections)


def _has_symlink_ancestor(path: Path) -> bool:
    cur = Path(path)
    while True:
        is_os_root_link = cur.parent == cur.parent.parent and cur.name in _OS_ROOT_SYMLINK_NAMES
        if cur.is_symlink() and not is_os_root_link:
            return True
        if cur.parent == cur:
            break
        cur = cur.parent
    return False


def _sections_from_manuscript(manuscript: ManuscriptIR) -> tuple[TrackChangesSection, ...]:
    pack = manuscript_to_pack(manuscript)
    out: list[TrackChangesSection] = []
    for sec in pack["sections"]:
        heading = str(sec.get("heading") or "").strip()
        body = str(sec.get("body") or "")
        paras = tuple(block.strip() for block in body.split("\n\n") if block.strip())
        if heading or paras:
            out.append(TrackChangesSection(heading=heading, paragraphs=paras))
    return tuple(out)


def _sections_from_docx_source(source: Path | bytes) -> tuple[TrackChangesSection, ...]:
    try:
        document = open_docx_safe(source)
        extracted = extract_docx_body(document)
    except (OSError, ValueError):
        return ()
    out: list[TrackChangesSection] = []
    for sec in extracted.sections:
        heading = str(sec.get("heading") or "").strip()
        body = str(sec.get("body") or "")
        paras = tuple(line.strip() for line in body.splitlines() if line.strip())
        if heading or paras:
            out.append(TrackChangesSection(heading=heading, paragraphs=paras))
    return tuple(out)


def _select_comparable_sections(
    from_snap: _VersionSnapshot,
    to_snap: _VersionSnapshot,
) -> tuple[tuple[TrackChangesSection, ...], tuple[TrackChangesSection, ...]]:
    """Prefer matching formats on both sides so rendered Harvard citations never diff against @S#."""
    if from_snap.docx_sections and to_snap.docx_sections:
        return from_snap.docx_sections, to_snap.docx_sections
    if from_snap.manuscript_sections and to_snap.manuscript_sections:
        return from_snap.manuscript_sections, to_snap.manuscript_sections
    return (
        from_snap.docx_sections or from_snap.manuscript_sections,
        to_snap.docx_sections or to_snap.manuscript_sections,
    )


def _parse_version_arg(raw: object) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return canonical_version_number(str(raw)) if raw >= 1 else None
    if isinstance(raw, str):
        return canonical_version_number(raw)
    return None


def _load_version_snapshot_readonly(
    versions_dir: Path,
    mod: str,
    ver_num: int,
) -> _VersionSnapshot | None:
    ver_dir = versions_dir / str(ver_num)
    if ver_dir.is_symlink():
        raise CompileError(
            "symlink-refused",
            f"Version {ver_num} of {mod} cannot be read through a symbolic link.",
        )
    if not ver_dir.is_dir():
        return None
    try:
        if not ver_dir.resolve().is_relative_to(versions_dir.resolve()):
            raise CompileError(
                "invalid-version",
                f"Version {ver_num} path escapes the module versions folder.",
            )
    except OSError as exc:
        raise CompileError(
            "invalid-version",
            f"Version {ver_num} of {mod} could not be accessed safely.",
        ) from exc

    db_file = ver_dir / SEQUENCE_DB_NAME
    if db_file.is_symlink():
        raise CompileError(
            "symlink-refused",
            f"Version {ver_num} record cannot be read through a symbolic link.",
        )
    ms_sections: tuple[TrackChangesSection, ...] = ()
    title: str | None = None
    if db_file.is_file():
        ro_store = SequenceStore.open_readonly(f"{mod}-{ver_num}", db_path=db_file)
        manuscript = ro_store.load_latest_manuscript()
        if manuscript is not None:
            ms_sections = _sections_from_manuscript(manuscript)
            if manuscript.title:
                title = manuscript.title

    docx_file = ver_dir / f"{mod}-final.docx"
    if docx_file.is_symlink():
        raise CompileError(
            "symlink-refused",
            f"Version {ver_num} Word file cannot be read through a symbolic link.",
        )
    docx_sections: tuple[TrackChangesSection, ...] = ()
    if docx_file.is_file():
        docx_sections = _sections_from_docx_source(docx_file)

    return _VersionSnapshot(
        version=ver_num,
        docx_sections=docx_sections,
        manuscript_sections=ms_sections,
        title=title,
    )


def _available_saved_versions(versions_dir: Path, mod: str) -> list[int]:
    if not versions_dir.is_dir() or versions_dir.is_symlink():
        return []
    found: list[int] = []
    try:
        children = sorted(versions_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for child in children:
        if child.is_symlink() or not child.is_dir():
            continue
        ver_num = canonical_version_number(child.name)
        if ver_num is None or child.name != str(ver_num):
            continue
        try:
            snap = _load_version_snapshot_readonly(versions_dir, mod, ver_num)
        except (CompileError, OSError, ValueError):
            continue
        if snap is not None and snap.has_content:
            found.append(ver_num)
    return sorted(found)


def _format_available_versions_sentence(mod: str, versions: Sequence[int]) -> str:
    if not versions:
        return f"No saved versions with a draft or compiled Word file exist yet for {mod}."
    listed = ", ".join(f"Version {num}" for num in versions)
    return f"Available saved versions for {mod}: {listed}."


def generate_version_track_changes(
    app_root: Path | str | None,
    essay_id_or_module: str,
    from_version: int | str,
    to_version: int | str,
    *,
    output_dir: Path | None = None,
    copy_to_documents: bool = False,
    documents_dir: Path | None = None,
) -> dict[str, Any]:
    """Generate a read-only Word Track Changes comparison between any two saved versions.

    Reads both versions strictly read-only (never mutating or unarchiving any version folder)
    and writes ``<module>-track-changes-v<from>-to-v<to>.docx`` under ``<module>/comparisons/``
    (or a validated ``output_dir`` inside ``<module>`` outside ``versions/``).
    """
    if not isinstance(essay_id_or_module, str) or not essay_id_or_module.strip():
        raise CompileError("invalid-input", "Please provide an essay ID or module code.")
    try:
        mod = module_code(essay_id_or_module.strip())
    except ValueError as exc:
        raise CompileError(
            "invalid-input", "Please provide a valid essay ID or module code."
        ) from exc
    if essay_id_error(mod) is not None:
        raise CompileError("invalid-input", f"{essay_id_or_module!r} is not a valid module code.")

    if app_root is None:
        essays_root = workspace_root() / SETUP_DIRNAME
    else:
        root_path = Path(app_root)
        if (root_path / SETUP_DIRNAME).is_dir():
            essays_root = root_path / SETUP_DIRNAME
        elif root_path.name == SETUP_DIRNAME:
            essays_root = root_path
        else:
            essays_root = root_path / SETUP_DIRNAME

    module_dir = essays_root / mod
    versions_dir = module_dir / "versions"
    if _has_symlink_ancestor(module_dir) or _has_symlink_ancestor(versions_dir):
        raise CompileError(
            "symlink-refused",
            "Version comparisons cannot use symbolic link folders.",
            details={"module": mod},
        )

    available = _available_saved_versions(versions_dir, mod)
    avail_sentence = _format_available_versions_sentence(mod, available)

    from_num = _parse_version_arg(from_version)
    to_num = _parse_version_arg(to_version)
    if from_num is None or to_num is None:
        raise CompileError(
            "invalid-version",
            f"Choose two valid positive version numbers to compare (for example, Version 1 and Version 2). {avail_sentence}",
            details={"module": mod, "available_versions": available},
        )
    if from_num == to_num:
        raise CompileError(
            "same-version",
            f"Choose two different versions to compare (both were Version {from_num}). {avail_sentence}",
            details={"module": mod, "available_versions": available},
        )

    from_snap = _load_version_snapshot_readonly(versions_dir, mod, from_num)
    if from_snap is None or not from_snap.has_content:
        raise CompileError(
            "missing-version",
            f"Version {from_num} of {mod} does not exist or has no saved draft yet. {avail_sentence}",
            details={
                "module": mod,
                "missing_version": from_num,
                "available_versions": available,
            },
        )
    to_snap = _load_version_snapshot_readonly(versions_dir, mod, to_num)
    if to_snap is None or not to_snap.has_content:
        raise CompileError(
            "missing-version",
            f"Version {to_num} of {mod} does not exist or has no saved draft yet. {avail_sentence}",
            details={
                "module": mod,
                "missing_version": to_num,
                "available_versions": available,
            },
        )

    default_comp_dir = module_dir / "comparisons"
    dest_dir = Path(output_dir) if output_dir is not None else default_comp_dir
    refuse_repo_write(dest_dir)
    if output_dir is not None:
        raw_out = str(output_dir)
        if "\x00" in raw_out or "\n" in raw_out or "\r" in raw_out or raw_out.startswith("~"):
            raise CompileError(
                "invalid-output-dir",
                "Comparison files can only be written inside the module folder (outside archived versions).",
                details={"module": mod, "available_versions": available},
            )
        if ".." in dest_dir.parts:
            raise CompileError(
                "invalid-output-dir",
                "Comparison files cannot use parent-directory traversal.",
                details={"module": mod, "available_versions": available},
            )
        if _has_symlink_ancestor(dest_dir):
            raise CompileError(
                "invalid-output-dir",
                "Comparison files cannot be written through a symbolic link.",
                details={"module": mod, "available_versions": available},
            )
        try:
            dest_resolved = dest_dir.resolve()
            mod_resolved = module_dir.resolve()
            vers_resolved = versions_dir.resolve()
        except OSError as exc:
            raise CompileError(
                "invalid-output-dir",
                "Comparison files can only be written inside the module folder (outside archived versions).",
                details={"module": mod, "available_versions": available},
            ) from exc
        if not dest_resolved.is_relative_to(mod_resolved) or dest_resolved.is_relative_to(
            vers_resolved
        ):
            raise CompileError(
                "invalid-output-dir",
                "Comparison files can only be written inside the module folder (never inside archived versions).",
                details={"module": mod, "available_versions": available},
            )
    elif _has_symlink_ancestor(dest_dir):
        raise CompileError(
            "symlink-refused",
            "Comparison files cannot be written through a symbolic link.",
            details={"module": mod, "available_versions": available},
        )

    out_path = dest_dir / f"{mod}-track-changes-v{from_num}-to-v{to_num}.docx"
    refuse_repo_write(out_path)
    if out_path.is_symlink():
        raise CompileError(
            "symlink-refused",
            "Comparison files cannot overwrite a symbolic link.",
            details={"module": mod, "available_versions": available},
        )

    from_secs, to_secs = _select_comparable_sections(from_snap, to_snap)
    stats = write_track_changes_docx(
        out_path,
        module=mod,
        from_version=from_num,
        to_version=to_num,
        from_sections=from_secs,
        to_sections=to_secs,
        title=to_snap.title or from_snap.title or mod,
    )

    copied_docs: list[dict[str, Any]] = []
    if copy_to_documents:
        copied_docs.append(
            copy_deliverable_to_mac(
                stats.output_path,
                mac_dir=documents_dir,
                confine_to_handoff_root=True,
            )
        )

    return {
        "ok": True,
        "module": mod,
        "from_version": from_num,
        "to_version": to_num,
        "from_sequence_id": f"{mod}-{from_num}",
        "to_sequence_id": f"{mod}-{to_num}",
        "track_changes_path": str(stats.output_path),
        "track_changes_sha256": stats.sha256,
        "filename": stats.output_path.name,
        "insertions": stats.insertions,
        "deletions": stats.deletions,
        "unchanged_words": stats.unchanged_words,
        "changed_paragraphs": stats.changed_paragraphs,
        "sections_compared": stats.sections_compared,
        "available_versions": available,
        "copied_to_documents": copied_docs,
    }
