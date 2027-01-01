"""Handler and writing-sheet helpers for the ``essay_draft`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from mcp import types

from essay_writer.domain.stylometry import recommended_writing_sheet_points
from essay_writer.engine.fsm import (
    HostSliceExecutor,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    require_drafting_stops,
    skip_micro_writing_sheet,
)
from essay_writer.engine.fsm_models import format_commit_status_note
from essay_writer.engine.sequence_eval import evaluate_sequence
from essay_writer.mcp.action_helpers import (
    dispatch_tool_action,
    staged_preview_result,
    wants_stage_preview,
)
from essay_writer.mcp.common import (
    coerce_bool,
    make_result,
    optional_str,
    parse_visuals,
    require_str,
    store_for,
)
from essay_writer.mcp.confirm_mw import stage_pending_action
from essay_writer.mcp.draft_checks import (
    resolve_draft_confirmation_action,
    run_trim_check_action,
)
from essay_writer.mcp.draft_writing_sheet import (
    has_inline_writing_sheet_args,
    parse_seed_notes_from_args,
    require_plan_approved_for_sheet,
    resolve_writing_sheet_create_sections,
    stage_writing_sheet_import,
    stage_writing_sheet_skip,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet import (
    create_writing_sheet_docx,
    read_writing_sheet_docx,
)
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile


@dataclass(frozen=True, slots=True)
class _DraftContext:
    action: str
    seq_id: str
    args: Mapping[str, Any]
    store: SequenceStore
    client_capabilities: Mapping[str, Any] | None


_ARCHIVED_GUARDED_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "writing_sheet_create",
        "writing_sheet_import",
        "writing_sheet_skip",
        "next_section",
        "commit_section",
        "confirm_action",
        "discard_action",
        "acknowledge_word_count",
    }
)

_READONLY_ACTIONS: Final[frozenset[str]] = frozenset({"gates", "trim_check"})


def _action_writing_sheet_create(ctx: _DraftContext) -> types.CallToolResult:
    contract = ctx.store.load_contract() if ctx.store.exists() else None
    word_target = ctx.args.get("word_target")
    if word_target is None and contract is not None:
        word_target = contract.word_band.target_words
    rec_points = (
        recommended_writing_sheet_points(int(word_target))
        if isinstance(word_target, int) and not isinstance(word_target, bool) and word_target > 0
        else None
    )
    title_arg = optional_str(ctx.args, "title") or (
        contract.question if contract is not None else ctx.seq_id
    )
    sections_arg = resolve_writing_sheet_create_sections(ctx.store, ctx.args.get("sections"))
    wt_arg = word_target if isinstance(word_target, (int, str)) else None
    voice_hint = optional_str(ctx.args, "voice_hint")
    copy_to_documents = coerce_bool(ctx.args.get("copy_to_documents"), default=True)
    created = create_writing_sheet_docx(
        ctx.seq_id,
        title=title_arg,
        sections=sections_arg,
        word_target=wt_arg,
        voice_hint=voice_hint,
        dest_dir=None,
        copy_to_documents=copy_to_documents,
    )
    point_note = (
        f" Aim for about {rec_points} short writing notes." if rec_points is not None else ""
    )
    summary = (
        f"Created your 1-page Micro Writing Sheet ({created['filename']}).{point_note} "
        "Open it in Microsoft Word, write a few short notes in your own words under each heading, save it, "
        "and let me know when you are ready to import it."
    )
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store).value if ctx.store.exists() else None,
        data={"result": created, "recommended_points": rec_points},
    )


def _action_writing_sheet_skip(ctx: _DraftContext) -> types.CallToolResult:
    plan_sha = require_plan_approved_for_sheet(ctx.store, "skipping the writing sheet")
    reason = optional_str(ctx.args, "reason") or ""
    phase = compute_phase(ctx.store).value if ctx.store.exists() else "MICRO_SHEET_AND_DRAFTING"
    if wants_stage_preview(
        ctx.args,
        client_capabilities=ctx.client_capabilities,
        include_elicitation=True,
    ):
        return stage_writing_sheet_skip(
            ctx.store,
            tool="essay_draft",
            action=ctx.action,
            seq_id=ctx.seq_id,
            plan_sha256=plan_sha,
            reason=reason,
            phase=phase,
            client_capabilities=ctx.client_capabilities,
        )
    status = skip_micro_writing_sheet(ctx.store, actor="student", reason=reason)
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            "Skipped the Micro Writing Sheet for now and unlocked section drafting. "
            "Plain academic style checks stay active automatically."
        ),
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store).value if ctx.store.exists() else "MICRO_SHEET_AND_DRAFTING",
        data={"writing_sheet_status": status},
    )


def _action_writing_sheet_import(ctx: _DraftContext) -> types.CallToolResult:
    require_plan_approved_for_sheet(ctx.store, "importing writing-sheet notes")

    inline_supplied = has_inline_writing_sheet_args(ctx.args)
    notes = parse_seed_notes_from_args(ctx.args, store=ctx.store)
    extracted_meta: dict[str, Any] | None = None
    if not notes and not inline_supplied:
        source_path = optional_str(ctx.args, "source_path")
        chosen_path, extracted, notes = read_writing_sheet_docx(
            ctx.seq_id,
            source_path=source_path,
            base_dir=None,
        )
        extracted_meta = {
            "source_file": chosen_path.name,
            "title": extracted.get("title"),
            "total_words": extracted.get("total_words", 0),
            "section_count": len(extracted.get("sections", ())),
        }

    if not notes:
        raise ValueError(
            "No student notes were found to import. Add at least one short writing note or sentence."
        )

    if inline_supplied:
        return stage_writing_sheet_import(
            ctx.store,
            seq_id=ctx.seq_id,
            notes=notes,
            client_capabilities=ctx.client_capabilities,
        )

    profile, saved_ms = apply_micro_writing_sheet(
        ctx.store,
        notes,
        baseline_profile=load_saved_stylometric_profile(),
        actor="student",
    )
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            f"Imported {len(notes)} writing-sheet point(s) as your live voice anchor. "
            "We will keep your wording natural and match this tone across the rest of the essay."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "imported_count": len(notes),
            "writing_sheet_status": ctx.store.get_writing_sheet_status(),
            "stylometric_profile": profile.to_dict(),
            "manuscript_revision": saved_ms.revision,
            "ir_sha256": saved_ms.ir_sha256,
            "writing_sheet": extracted_meta,
        },
    )


def _action_next_section(ctx: _DraftContext) -> types.CallToolResult:
    section_id = optional_str(ctx.args, "section_id")
    sec_slice = next_section_slice(ctx.store, section_id=section_id)
    brief_text = HostSliceExecutor().draft_section(sec_slice)
    slice_dict = sec_slice.to_dict()
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            f"Ready to draft section '{sec_slice.heading}' "
            f"(about {sec_slice.target_words} words, {len(sec_slice.claims)} claim(s), "
            f"{len(sec_slice.evidence)} verified source(s))."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "section_slice": slice_dict,
            "anchored_evidence": slice_dict["anchored_evidence"],
            "slice_brief": brief_text,
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
        },
    )


def _action_commit_section(ctx: _DraftContext) -> types.CallToolResult:
    section_id = require_str(ctx.args, "section_id", "a section ID")
    heading = require_str(ctx.args, "heading", "a section heading")
    body_markdown = require_str(ctx.args, "body_markdown", "the section draft text")
    actor = optional_str(ctx.args, "actor") or "assistant"
    heading_locked = coerce_bool(ctx.args.get("heading_locked"), default=False)
    visuals = parse_visuals(ctx.args.get("visuals"))
    title = optional_str(ctx.args, "title")
    diff_summary = optional_str(ctx.args, "summary") or f"Update section '{heading}'"
    wc_ack = ctx.args.get("word_count_acknowledged")
    wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None

    if wants_stage_preview(ctx.args):
        require_drafting_stops(ctx.store)
        payload: dict[str, Any] = {
            "kind": "commit_section",
            "section_id": section_id,
            "heading": heading,
            "body_markdown": body_markdown,
            "actor": actor,
            "visuals": [v.to_dict() for v in visuals],
            "heading_locked": heading_locked,
            "title": title,
            "summary": diff_summary,
            "word_count_acknowledged": wc_ack_opt,
        }
        pending = stage_pending_action(
            ctx.store,
            action="commit_section",
            summary=diff_summary,
            diff_preview=body_markdown[:500],
            payload=payload,
        )
        return staged_preview_result(
            pending,
            tool="essay_draft",
            action=ctx.action,
            summary=f"Preview saved for '{heading}'. Confirm to apply it or discard to cancel.",
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
            client_capabilities=ctx.client_capabilities,
        )

    commit_res = commit_section(
        ctx.store,
        section_id,
        heading,
        body_markdown,
        actor=actor,  # type: ignore[arg-type]
        visuals=visuals,
        heading_locked=heading_locked,
        title=title,
        summary=diff_summary,
        word_count_acknowledged=wc_ack_opt,
    )
    status_note = format_commit_status_note(
        len(commit_res.gate_report.blockers), commit_res.polish_highlights
    )
    summary = (
        f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
        f"{status_note}"
    )
    commit_dict = commit_res.to_dict()
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=commit_res.phase.value,
        data={
            "staged": False,
            "revision": commit_res.manuscript.revision,
            "ir_sha256": commit_res.manuscript.ir_sha256,
            "draft_status": commit_res.draft_status,
            "student_approved": commit_res.student_approved,
            "actor": commit_res.actor,
            "gate_report": commit_dict["gate_report"],
            "polish_highlights": commit_dict["polish_highlights"],
            "unanchored_citation_notes": commit_dict["unanchored_citation_notes"],
        },
    )


def _action_acknowledge_word_count(ctx: _DraftContext) -> types.CallToolResult:
    acked_sha = ctx.store.acknowledge_word_count(actor="student")
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            "Noted that you accept the current word count for this draft. "
            "This choice stays saved even if you close the app and return later."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={"word_count_acknowledged": True, "ir_sha256": acked_sha},
    )


def _action_gates(ctx: _DraftContext) -> types.CallToolResult:
    wc_ack = ctx.args.get("word_count_acknowledged")
    explicit_wc_ack = wc_ack if isinstance(wc_ack, bool) else None
    evaluation = evaluate_sequence(
        ctx.store,
        word_count_acknowledged=explicit_wc_ack,
    )
    if evaluation.manuscript is None or evaluation.gate_report is None:
        raise ValueError("No draft has been saved yet. Draft at least one section first.")
    report = evaluation.gate_report
    if report.passed:
        summary = (
            f"All required checks passed ({report.word_count} body words, "
            f"{len(report.cited_ids)} cited source(s), "
            f"{len(report.polish_highlights)} polish suggestion(s))."
        )
    else:
        first_msg = report.blockers[0].message if report.blockers else "Check failed."
        summary = f"{len(report.blockers)} required check(s) still need fixing: {first_msg}"
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=evaluation.phase.value,
        data={"gate_report": report.to_dict()},
    )


def _action_trim_check(ctx: _DraftContext) -> types.CallToolResult:
    return run_trim_check_action(ctx.store, action=ctx.action, seq_id=ctx.seq_id, args=ctx.args)


_ACTION_HANDLERS: Final[dict[str, Callable[[_DraftContext], types.CallToolResult]]] = {
    "writing_sheet_create": _action_writing_sheet_create,
    "writing_sheet_skip": _action_writing_sheet_skip,
    "writing_sheet_import": _action_writing_sheet_import,
    "next_section": _action_next_section,
    "commit_section": _action_commit_section,
    "acknowledge_word_count": _action_acknowledge_word_count,
    "gates": _action_gates,
    "trim_check": _action_trim_check,
}


def handle_draft(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> types.CallToolResult:
    """Handle all ``essay_draft`` actions."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    if action in {"confirm_action", "discard_action"}:
        return resolve_draft_confirmation_action(
            action=action,
            seq_id=seq_id,
            args=args,
            client_capabilities=client_capabilities,
            essay_project_delete_fn=essay_project_delete_fn,
        )
    return dispatch_tool_action(
        "essay_draft",
        args,
        _ACTION_HANDLERS,
        lambda act, eid: _DraftContext(
            action=act,
            seq_id=eid or "",
            args=args,
            store=store_for(eid or "", args, read_only=(act in _READONLY_ACTIONS)),
            client_capabilities=client_capabilities,
        ),
        unknown_action_summary=(
            "Choose a drafting action: writing_sheet_create, writing_sheet_import, "
            "writing_sheet_skip, next_section, commit_section, confirm_action, "
            "discard_action, acknowledge_word_count, gates, or trim_check."
        ),
        require_essay_id=True,
        archived_actions=_ARCHIVED_GUARDED_ACTIONS,
    )
