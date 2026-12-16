"""Handler for the ``essay_compile`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer.domain.claim_audit import (
    build_examiner_briefing,
    format_claim_support_notes_payload,
    format_two_line_verification_note,
)
from essay_writer.engine.compiler import (
    CompileError,
    compile_deliverables,
    generate_version_track_changes,
)
from essay_writer.engine.evidence_verify import load_verified_source_texts
from essay_writer.engine.fsm import compute_phase
from essay_writer.engine.gates import run_unified_gates
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.mcp.common import (
    coerce_bool,
    legacy_readonly_refusal,
    make_result,
    optional_str,
    require_str,
    sanitize_preview_line,
    store_for,
    summarize_manuscript_visuals,
    validate_draft_ready_for_approval,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.workspace.paths import workspace_root


@dataclass(frozen=True, slots=True)
class _CompileContext:
    action: str
    seq_id: str
    args: Mapping[str, Any]
    client_capabilities: Mapping[str, Any] | None
    compile_deliverables_fn: Callable[..., Any]


_ARCHIVED_GUARDED_ACTIONS: Final[frozenset[str]] = frozenset({"approve_draft", "compile"})


def _action_preview(ctx: _CompileContext) -> types.CallToolResult:
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    if not ro_store.exists():
        return make_result(
            tool="essay_compile",
            action=ctx.action,
            ok=False,
            error_code="missing-sequence",
            summary=f"No saved essay record exists yet for {ctx.seq_id}. Start drafting first.",
            essay_id=ctx.seq_id,
            phase="INGEST_CONTRACT",
        )
    manuscript = ro_store.load_latest_manuscript()
    contract = ro_store.load_contract()
    evidence = ro_store.load_evidence()
    claim_graph = ro_store.load_claim_graph()
    profile = ro_store.load_profile()
    effective_wc_ack = (
        ro_store.is_word_count_acknowledged(manuscript.ir_sha256)
        if manuscript is not None
        else False
    )
    phase = compute_phase(ro_store, word_count_acknowledged=effective_wc_ack).value
    if manuscript is None:
        return make_result(
            tool="essay_compile",
            action=ctx.action,
            ok=True,
            summary="No drafted sections exist yet. Finish drafting before compiling to Word.",
            essay_id=ctx.seq_id,
            phase=phase,
            data={
                "ready": False,
                "review_passed": False,
                "student_approved": False,
                "draft_status": "no_draft",
                "blockers": [],
            },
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
        claim_graph=claim_graph,
        profile=profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded_evidence.edge_stripped_texts_by_source_id,
        disk_blockers=loaded_evidence.disk_blockers,
        word_count_acknowledged=effective_wc_ack,
    )
    verdict = ro_store.load_passing_verdict_for(manuscript.ir_sha256)
    review_passed = (
        verdict is not None
        and verdict.passed
        and verdict.reviewer_seat == "reviewer"
        and verdict.ir_sha256 == manuscript.ir_sha256
    )
    current_verdict = verdict
    if current_verdict is None:
        latest_verdict = ro_store.load_latest_review_verdict()
        if latest_verdict is not None and latest_verdict.ir_sha256 == manuscript.ir_sha256:
            current_verdict = latest_verdict
    two_line_check = format_two_line_verification_note(gate_report, current_verdict, evidence)
    formatted_claim_notes = (
        format_claim_support_notes_payload(current_verdict.claim_support_notes, evidence)
        if current_verdict is not None
        else []
    )
    examiner_briefing = build_examiner_briefing(contract, current_verdict)
    visual_summary, visual_lines = summarize_manuscript_visuals(manuscript)
    rubric_feedback = (
        [row.to_dict() for row in current_verdict.rubric_rows]
        if current_verdict is not None
        else []
    )
    student_approved = ro_store.is_draft_approved_for_compile(manuscript.ir_sha256)
    version_archived = ro_store.is_version_archived()
    compiled = version_archived or ro_store.is_compiled_for(manuscript.ir_sha256)
    compiled_deliverables = (
        ro_store.load_compiled_deliverables(manuscript.ir_sha256) if compiled else {}
    )
    ready = not version_archived and gate_report.passed and review_passed and student_approved
    if version_archived:
        draft_status = "compiled"
        summary = (
            f"Version {ctx.seq_id} ({gate_report.word_count} words) is finished and archived "
            "(read-only) so your approved Word file stays protected. Start a new version "
            "to make changes."
        )
    elif ready and compiled:
        draft_status = "compiled"
        summary = (
            f"Your final Word essay ({gate_report.word_count} words) is already compiled "
            "and ready to review and submit."
        )
    elif ready:
        draft_status = "approved_for_compile"
        summary = (
            f"Your essay ({gate_report.word_count} words) passed all required checks, "
            "independent review, and your approval. Ready to compile the final Word files."
        )
    elif not gate_report.passed:
        draft_status = "draft_awaiting_review"
        summary = (
            f"Not ready to compile yet: {len(gate_report.blockers)} required check(s) "
            "must be fixed first."
        )
    elif not review_passed:
        draft_status = "draft_awaiting_review"
        summary = (
            "All automated checks passed, but independent review has not sealed the current "
            "draft yet. Run independent review before compiling."
        )
    else:
        draft_status = "draft_awaiting_student_approval"
        summary = (
            f"Independent review passed ({gate_report.word_count} words). "
            "Read the draft and approve it before creating your final Word files."
        )
    return make_result(
        tool="essay_compile",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "ready": ready,
            "compiled": compiled,
            "version_archived": version_archived,
            "compiled_deliverables": compiled_deliverables,
            "review_passed": review_passed,
            "student_approved": student_approved,
            "draft_approved_for_compile": student_approved,
            "draft_status": draft_status,
            "ir_sha256": manuscript.ir_sha256,
            "word_count": gate_report.word_count,
            "blockers": [b.to_dict() for b in gate_report.blockers],
            "advisories": [a.to_dict() for a in gate_report.advisories],
            "two_line_check": two_line_check,
            "claim_support_notes": formatted_claim_notes,
            "examiner_briefing": examiner_briefing,
            "rubric_feedback": rubric_feedback,
            "visual_summary": visual_summary,
            "visual_preview_lines": visual_lines,
        },
    )


def _action_approve_draft(ctx: _CompileContext) -> types.CallToolResult:
    store = store_for(ctx.seq_id, ctx.args)
    manuscript, gate_report, effective_wc_ack = validate_draft_ready_for_approval(
        store,
        word_count_acknowledged=None,
    )
    verdict = store.load_passing_verdict_for(manuscript.ir_sha256)
    contract = store.load_contract()
    evidence = store.load_evidence()
    two_line_check = format_two_line_verification_note(gate_report, verdict, evidence)
    formatted_claim_notes = (
        format_claim_support_notes_payload(verdict.claim_support_notes, evidence)
        if verdict is not None
        else []
    )
    examiner_briefing = build_examiner_briefing(contract, verdict)
    visual_summary, visual_lines = summarize_manuscript_visuals(manuscript)

    stage_preview = (
        coerce_bool(ctx.args.get("stage_preview"), default=False)
        or optional_str(ctx.args, "step") == "preview"
        or supports_elicitation(ctx.client_capabilities)
    )
    if stage_preview:
        safe_title = sanitize_preview_line(manuscript.title, max_chars=80) or ctx.seq_id
        preview_lines = [
            f"Title: {safe_title}",
            f"Body words: {gate_report.word_count}",
            f"Sections: {len(manuscript.sections)}",
            f"Cited verified sources: {len(gate_report.cited_ids)}",
        ]
        if visual_lines:
            preview_lines.extend(visual_lines)
        if examiner_briefing:
            clipped = sanitize_preview_line(examiner_briefing, max_chars=360)
            if clipped:
                preview_lines.append(f"Examiner briefing: {clipped}")
        pending = stage_pending_action(
            store,
            action="approve_draft",
            summary=f"Approve reviewed draft of {ctx.seq_id} for final Word export",
            diff_preview="\n".join(preview_lines),
            payload={
                "kind": "approve_draft",
                "ir_sha256": manuscript.ir_sha256,
                "contract_sha256": contract.content_sha256() if contract is not None else "",
                "evidence_sha256": evidence.catalog_sha256 if evidence is not None else "",
            },
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
        return make_result(
            tool="essay_compile",
            action=ctx.action,
            ok=True,
            summary=(
                f"Your reviewed draft for {ctx.seq_id} ({gate_report.word_count} words) is ready for final approval. "
                "Confirm to unlock final Word compilation, or discard to make edits first."
            ),
            essay_id=ctx.seq_id,
            phase=compute_phase(store, word_count_acknowledged=effective_wc_ack).value,
            data={
                "staged": True,
                "tx_id": pending.tx_id,
                "confirmation": prompt,
                "two_line_check": two_line_check,
                "claim_support_notes": formatted_claim_notes,
                "examiner_briefing": examiner_briefing,
                "visual_summary": visual_summary,
            },
        )

    approved_sha = store.approve_draft_for_compile(manuscript.ir_sha256, actor="student")
    phase = compute_phase(store, word_count_acknowledged=effective_wc_ack).value
    return make_result(
        tool="essay_compile",
        action=ctx.action,
        ok=True,
        summary=(
            f"Approved your reviewed draft for {ctx.seq_id} ({gate_report.word_count} words). "
            "Ready to compile your final Word files."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "staged": False,
            "ready": True,
            "student_approved": True,
            "draft_approved_for_compile": True,
            "ir_sha256": approved_sha,
            "two_line_check": two_line_check,
            "claim_support_notes": formatted_claim_notes,
            "examiner_briefing": examiner_briefing,
            "visual_summary": visual_summary,
        },
    )


def _action_compile(ctx: _CompileContext) -> types.CallToolResult:
    store = store_for(ctx.seq_id, ctx.args)
    output_dir_raw = optional_str(ctx.args, "output_dir")
    output_dir = Path(output_dir_raw) if output_dir_raw is not None else None
    result = ctx.compile_deliverables_fn(
        ctx.seq_id,
        store=store,
        output_dir=output_dir,
        word_count_acknowledged=None,
    )
    declaration = getattr(result, "ai_use_declaration", None)
    track_changes_path = getattr(result, "track_changes_path", None)
    track_changes_sha256 = getattr(result, "track_changes_sha256", None)
    copied_docs: list[dict[str, Any]] = []
    if coerce_bool(ctx.args.get("copy_to_documents"), default=False):
        mac_dir_raw = optional_str(ctx.args, "documents_dir")
        mac_dir = Path(mac_dir_raw) if mac_dir_raw is not None else None
        deliverables_to_copy: list[Path] = [
            result.docx_path,
            result.findings_path,
            result.comments_path,
        ]
        if isinstance(track_changes_path, Path):
            deliverables_to_copy.append(track_changes_path)
        for deliverable in deliverables_to_copy:
            copied_docs.append(
                copy_deliverable_to_mac(
                    deliverable,
                    mac_dir=mac_dir,
                    confine_to_handoff_root=True,
                )
            )
        if any(item.get("ok") is not True for item in copied_docs):
            return make_result(
                tool="essay_compile",
                action=ctx.action,
                ok=False,
                error_code="invalid-input",
                summary="Could not copy compiled deliverables to that Documents folder.",
                essay_id=ctx.seq_id,
                phase=compute_phase(store).value,
                data={
                    "deliverables": result.to_dict(),
                    "track_changes_path": (
                        str(track_changes_path) if track_changes_path is not None else None
                    ),
                    "track_changes_sha256": track_changes_sha256,
                    "ai_use_declaration": declaration,
                    "copied_to_documents": copied_docs,
                    "version_archived": store.is_version_archived(),
                },
            )

    summary = (
        f"Compiled your final Word files for {ctx.seq_id}: "
        f"{result.docx_path.name}, {result.findings_path.name}, "
        f"{result.comments_path.name}, and {result.provenance_path.name}."
    )
    if isinstance(track_changes_path, Path):
        summary += (
            f" Also generated a separate Word Track Changes comparison ({track_changes_path.name}) "
            f"while keeping {result.docx_path.name} clean for submission."
        )
    if copied_docs:
        summary += " Also copied the Word deliverables to your Documents folder."
    if isinstance(declaration, Mapping):
        raw_stmt = declaration.get("statement")
        if isinstance(raw_stmt, str) and raw_stmt.strip():
            summary += (
                "\n\nUniversity AI-Use Declaration (chat only — not added to your Word file):\n"
                f"{raw_stmt.strip()}"
            )
    return make_result(
        tool="essay_compile",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(store).value,
        data={
            "deliverables": result.to_dict(),
            "track_changes_path": (
                str(track_changes_path) if track_changes_path is not None else None
            ),
            "track_changes_sha256": track_changes_sha256,
            "ai_use_declaration": declaration,
            "copied_to_documents": copied_docs,
            "version_archived": store.is_version_archived(),
        },
    )


def _action_track_changes(ctx: _CompileContext) -> types.CallToolResult:
    output_dir_raw = optional_str(ctx.args, "output_dir")
    output_dir = Path(output_dir_raw) if output_dir_raw is not None else None
    copy_to_docs = coerce_bool(ctx.args.get("copy_to_documents"), default=False)
    mac_dir_raw = optional_str(ctx.args, "documents_dir")
    mac_dir = Path(mac_dir_raw) if mac_dir_raw is not None else None
    try:
        comparison = generate_version_track_changes(
            workspace_root(),
            ctx.seq_id,
            ctx.args.get("from_version"),  # type: ignore[arg-type]
            ctx.args.get("to_version"),  # type: ignore[arg-type]
            output_dir=output_dir,
            copy_to_documents=copy_to_docs,
            documents_dir=mac_dir,
        )
    except CompileError as exc:
        return make_result(
            tool="essay_compile",
            action=ctx.action,
            ok=False,
            error_code=exc.code,
            summary=exc.message,
            next_step="Choose two different saved versions from the available list and try again.",
            essay_id=ctx.seq_id,
            data=exc.details,
        )

    copied_docs = list(comparison.get("copied_to_documents") or [])
    if copied_docs and any(item.get("ok") is not True for item in copied_docs):
        return make_result(
            tool="essay_compile",
            action=ctx.action,
            ok=False,
            error_code="invalid-input",
            summary="Could not copy the Track Changes comparison file to that Documents folder.",
            essay_id=ctx.seq_id,
            data=comparison,
        )

    filename = comparison["filename"]
    from_v = comparison["from_version"]
    to_v = comparison["to_version"]
    ins_count = comparison["insertions"]
    del_count = comparison["deletions"]
    mod = comparison["module"]
    summary = (
        f"Created Word Track Changes comparison {filename} "
        f"(Version {from_v} -> Version {to_v}: {ins_count} word insertion(s), "
        f"{del_count} word deletion(s)). Open it in Microsoft Word with All Markup enabled "
        f"to review revisions; submit your clean {mod}-final.docx file."
    )
    if copied_docs:
        summary += " Also copied the comparison file to your Documents folder."
    return make_result(
        tool="essay_compile",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        data=comparison,
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_CompileContext], types.CallToolResult]]] = {
    "preview": _action_preview,
    "approve_draft": _action_approve_draft,
    "compile": _action_compile,
    "track_changes": _action_track_changes,
}


def handle_compile(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    compile_deliverables_fn: Callable[..., Any] = compile_deliverables,
) -> types.CallToolResult:
    """Handle all ``essay_compile`` actions."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_compile", action, seq_id, args)
    if refused is not None:
        return refused
    if action in _ARCHIVED_GUARDED_ACTIONS:
        archived_refused = version_archived_refusal("essay_compile", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused

    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_compile",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary="Choose a compile action: preview, approve_draft, compile, or track_changes.",
            essay_id=seq_id,
        )
    ctx = _CompileContext(
        action=action,
        seq_id=seq_id,
        args=args,
        client_capabilities=client_capabilities,
        compile_deliverables_fn=compile_deliverables_fn,
    )
    return handler(ctx)
