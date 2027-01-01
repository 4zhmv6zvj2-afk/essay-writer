"""Output-directory validation and deterministic compile helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from essay_writer.brief.assignment_gate import layout_for
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    format_reference_for_style,
    get_essay_style,
)
from essay_writer.citations.manual_citations import plan_document_with_manual_partition
from essay_writer.domain.ai_declaration import build_ai_use_declaration
from essay_writer.domain.ir import (
    AssignmentContract,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.domain.manual_citation_codec import manual_citations_digest
from essay_writer.student_voice import scrub_local_paths_preserving_urls
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.lexical_guards import validate_lexical_path_text
from essay_writer.workspace.paths import has_symlink_ancestor, relative, workspace_root


def resolve_confined_output_dir(
    output_dir: Path | None,
    default_dir: Path,
    *,
    allowed_root: Path,
    error_cls: Callable[..., Exception],
    forbidden_root: Path | None = None,
    outside_message: str,
    traversal_message: str,
    symlink_message: str,
    details: dict[str, Any] | None = None,
) -> Path:
    """Validate an optional caller-supplied output directory lexically, then confine it."""
    if output_dir is None:
        refuse_repo_write(default_dir)
        return default_dir
    raw_out = str(output_dir)
    if raw_out.startswith("~"):
        raise error_cls("invalid-output-dir", outside_message, details=details)
    try:
        dest_dir = validate_lexical_path_text(
            raw_out,
            label="output directory",
            reject_traversal=True,
            reject_backslash_root=True,
            reject_tilde=True,
        )
    except ValueError as exc:
        msg = traversal_message if "traversal" in str(exc) else str(exc)
        raise error_cls("invalid-output-dir", msg, details=details) from exc
    refuse_repo_write(dest_dir)
    if has_symlink_ancestor(dest_dir):
        raise error_cls("invalid-output-dir", symlink_message, details=details)
    try:
        dest_resolved = dest_dir.resolve()
        root_resolved = allowed_root.resolve()
        forbid_resolved = forbidden_root.resolve() if forbidden_root is not None else None
    except OSError as exc:
        raise error_cls("invalid-output-dir", outside_message, details=details) from exc
    if not dest_resolved.is_relative_to(root_resolved) or (
        forbid_resolved is not None and dest_resolved.is_relative_to(forbid_resolved)
    ):
        raise error_cls("invalid-output-dir", outside_message, details=details)
    return dest_dir


def format_evidence_map_references(
    records: Sequence[EvidenceRecord],
    referencing_style: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> dict[str, str]:
    """Format bibliography reference lines for the private local evidence map."""
    formatted: dict[str, str] = {}
    if not records:
        return formatted
    try:
        plugin = get_essay_style(referencing_style)
        cards = [evidence_record_to_source_card(rec) for rec in records]
        partitioned = plan_document_with_manual_partition(
            plugin,
            cards,
            (),
            style_id=referencing_style,
            manual_citations=manual_citations,
        )
        if partitioned.lean_plan is not None:
            for bib_entry in plugin.render_bibliography(partitioned.lean_plan):
                if bib_entry.text.strip():
                    formatted[bib_entry.source_id] = bib_entry.text.strip()
        for sid, m_entry in partitioned.active_manual_by_id.items():
            formatted[sid] = scrub_local_paths_preserving_urls(m_entry.reference_text)
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    for rec in records:
        if rec.source_id in formatted:
            continue
        try:
            text, _runs = format_reference_for_style(
                rec.to_dict(), referencing_style=referencing_style
            )
            formatted[rec.source_id] = text.strip() or rec.title
        except (ValueError, TypeError, KeyError, AttributeError):
            formatted[rec.source_id] = rec.title
    return formatted


def assert_manual_citations_sha(
    expected_sha: str | None,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
    *,
    ir_sha256: str,
    error_cls: Callable[..., Exception],
) -> None:
    """Refuse compile/approval when the manual-citations sidecar changed since preview."""
    if expected_sha is None:
        return
    live_sha = manual_citations_digest(manual_citations)
    if expected_sha.strip() != live_sha:
        raise error_cls(
            "unreviewed-manuscript",
            "Your manual citations changed after this draft was reviewed. "
            "Re-run independent review on the latest draft before approving or compiling.",
            details={"ir_sha256": ir_sha256},
        )


def portable_deliverable_ref(path: Path, db_parent: Path) -> str:
    """Return a portable relative or basename reference for a compiled deliverable path."""
    try:
        if path.parent.resolve() == db_parent.resolve():
            return path.name
    except OSError:
        pass
    try:
        if path.resolve().is_relative_to(workspace_root().resolve()):
            return relative(path)
    except OSError:
        pass
    return path.name


def build_compiled_ai_declaration_payload(
    *,
    essay_id: str,
    manuscript: ManuscriptIR,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    verdict: ReviewVerdict,
    gate_report: Any,
    provenance_events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build the post-compile AI-use declaration including any manual unverified citations."""
    manual_exported = sum(
        1 for a in gate_report.advisories if a.code == "citation-manual-unverified"
    )
    return build_ai_use_declaration(
        essay_id=essay_id,
        question=contract.question if contract is not None else manuscript.title,
        genre=contract.genre if contract is not None else "essay",
        body_words=gate_report.word_count,
        verified_source_count=len(evidence.active_records()) if evidence is not None else 0,
        cited_source_count=len(gate_report.cited_ids),
        student_seed_count=len(manuscript.seed_notes),
        provenance_events=provenance_events,
        review_passed=bool(verdict.passed),
        student_approved=True,
        unverified_citations_exported=manual_exported,
    )


def attach_manual_citations_requirement(
    requirements: dict[str, Any],
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
) -> dict[str, Any]:
    if manual_citations:
        requirements["manual_citations"] = manual_citations
    return requirements


def resolve_compile_page_layout(
    essay_id: str,
    contract: AssignmentContract | None,
) -> dict[str, Any]:
    """Merge persisted brief ``layout_for(essay_id)`` with contract cover-spec justification."""
    try:
        merged = dict(layout_for(essay_id))
    except (OSError, ValueError):
        merged = {}
    if contract is not None:
        if contract.cover_spec.layout_justified:
            merged["justify"] = True
        elif "justify" not in merged:
            merged["justify"] = False
    return merged


def build_ui_compiled_ai_declaration(
    seq_id: str,
    *,
    is_compiled: bool,
    contract: AssignmentContract | None,
    manuscript: ManuscriptIR | None,
    evidence: EvidenceCatalog | None,
    verdict: ReviewVerdict | None,
    provenance_events: Sequence[Mapping[str, Any]],
    draft_approved: bool,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
    referencing_style: str,
    citation_meta_by_id: Mapping[str, Mapping[str, Any]] | None,
    count_words_fn: Callable[..., int],
    count_cited_fn: Callable[[ManuscriptIR], int],
    count_manual_fn: Callable[[ManuscriptIR, Mapping[str, Mapping[str, Any]]], int],
    scrub_fn: Callable[..., str],
) -> dict[str, Any] | None:
    if not is_compiled or manuscript is None:
        return None
    exclude_cites = contract.word_band.exclude_in_text_citations if contract is not None else False
    body_words = count_words_fn(
        manuscript,
        evidence=evidence,
        referencing_style=referencing_style,
        exclude_in_text_citations=exclude_cites,
        manual_citations=manual_citations,
    )
    raw_question = (
        contract.question
        if contract is not None and contract.question.strip()
        else manuscript.title
    )
    review_passed = bool(
        verdict is not None and verdict.passed and verdict.ir_sha256 == manuscript.ir_sha256
    )
    manual_exported = count_manual_fn(manuscript, citation_meta_by_id or {})
    decl = build_ai_use_declaration(
        essay_id=seq_id,
        question=scrub_fn(raw_question),
        genre=contract.genre if contract is not None else "essay",
        body_words=body_words,
        verified_source_count=len(evidence.active_records()) if evidence is not None else 0,
        cited_source_count=count_cited_fn(manuscript),
        student_seed_count=len(manuscript.seed_notes),
        provenance_events=provenance_events,
        review_passed=review_passed,
        student_approved=bool(draft_approved or is_compiled),
        unverified_citations_exported=manual_exported,
    )
    decl["essay_id"] = scrub_fn(str(decl.get("essay_id", "")))
    decl["question"] = scrub_fn(str(decl.get("question", "")))
    decl["statement"] = scrub_fn(str(decl.get("statement", "")), allow_multiline_ws=True)
    return decl
