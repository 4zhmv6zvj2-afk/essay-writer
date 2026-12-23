"""Clean 8-tool vNext MCP surface (7 Writer + 1 isolated reviewer: read-only manuscript inspection; verdict-only writes).

Designed for dual-era MCP ``2025-11-25`` + ``2026-07-28`` using stateless per-request
handlers, valid JSON Schema ``outputSchema`` on every tool, dual ``structuredContent``
+ plain-English student ``content`` replies, and zero unneeded server-initiated
host-sampling or roots primitives.

This module is the thin dispatcher, elicitation coordinator, stdio server builder,
and backwards-compatible re-export facade over the per-tool modules in
``essay_writer.mcp``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, Literal

import anyio
import mcp.server.stdio as mcp_stdio
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.server import HandlerResult, ServerRequestContext
from mcp.server.runner import CallNext
from mcp.shared.exceptions import MCPError

from essay_ui import UI_SOURCES_MIME, UI_SOURCES_URI, load_sources_html
from essay_writer import __version__
from essay_writer.domain.ir import PendingAction
from essay_writer.domain.progress import ProgressReporter
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.fsm import resume_status
from essay_writer.engine.research_ops import ResearchProviders
from essay_writer.install.setup import essay_setup
from essay_writer.install.update import apply_update, check_update
from essay_writer.mcp.common import (
    format_student_error,
    make_result,
    optional_str,
    sanitize_student_text,
    store_for,
)
from essay_writer.mcp.confirm_mw import (
    MIN_PROTOCOL_VERSION,
    MODULE_DELETE_STAGED_ACTIONS,
    MRTR_CONFIRM_INPUT_KEY,
    ROLL_FORWARD_STAGED_ACTIONS,
    SUPPORTED_PROTOCOL_VERSIONS,
    attempt_form_elicitation,
    build_mrtr_input_required,
    is_valid_tx_id,
    load_module_delete_action,
    load_roll_forward_action,
    parse_elicitation_response,
    supports_elicitation,
)
from essay_writer.mcp.progress import (
    build_request_progress_reporter,
    run_sync_with_progress,
)
from essay_writer.mcp.schemas import (
    ALL_WRITER_TOOL_NAMES,
    ALL_WRITER_TOOL_SPECS,
    REVIEWER_TOOL_NAMES,
    REVIEWER_TOOL_SPECS,
    VNEXT_INSTRUCTIONS_PATH,
    WRITER_APP_TOOL_NAMES,
    WRITER_APP_TOOL_SPECS,
    WRITER_TOOL_NAMES,
    WRITER_TOOL_SPECS,
    vnext_instructions,
    vnext_reviewer_instructions,
)
from essay_writer.mcp.tool_camp_cite import handle_camp_cite
from essay_writer.mcp.tool_compile import handle_compile
from essay_writer.mcp.tool_draft import handle_draft
from essay_writer.mcp.tool_intake import handle_intake
from essay_writer.mcp.tool_project import handle_project
from essay_writer.mcp.tool_research import handle_research
from essay_writer.mcp.tool_review import handle_review
from essay_writer.mcp.tool_system import handle_system
from essay_writer.mcp.tool_ui_delete_archived import handle_ui_delete_archived
from essay_writer.mcp.tool_ui_draft import (
    handle_ui_draft_edit_sentence,
    handle_ui_draft_save_section,
    handle_ui_draft_state,
)
from essay_writer.mcp.tool_ui_sources import handle_ui_sources_state
from essay_writer.mcp.tool_ui_writing_sheet import handle_ui_writing_sheet
from essay_writer.mcp.transactions import StagedTxKind, resolve_staged_tx
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.resolvers import (
    check_two_registry_existence,
    openalex_snowball,
)
from essay_writer.research.search import essay_dig
from essay_writer.workspace.paths import sequence_number
from essay_writer.workspace.sequence_handoff import essay_handoff
from essay_writer.workspace.vnext_projects import (
    normalize_version_target,
)
from essay_writer.workspace.vnext_projects import (
    vnext_project_delete as essay_project_delete,
)
from essay_writer.workspace.vnext_projects import (
    vnext_upload_unassigned as upload_unassigned_file,
)
from essay_writer.workspace.voice_profile import essay_voice_profile

__all__ = [
    "ALL_WRITER_TOOL_NAMES",
    "ALL_WRITER_TOOL_SPECS",
    "REVIEWER_TOOL_NAMES",
    "REVIEWER_TOOL_SPECS",
    "VNEXT_INSTRUCTIONS_PATH",
    "WRITER_APP_TOOL_NAMES",
    "WRITER_APP_TOOL_SPECS",
    "WRITER_TOOL_NAMES",
    "WRITER_TOOL_SPECS",
    "build_vnext_reviewer_server",
    "build_vnext_writer_server",
    "dispatch_reviewer_tool",
    "dispatch_writer_tool",
    "dispatch_writer_tool_async",
    "run_vnext_reviewer_stdio",
    "run_vnext_writer_stdio",
    "sanitize_student_text",
    "vnext_instructions",
    "vnext_reviewer_instructions",
]


# ---------------------------------------------------------------------------
# Stateless Dispatchers & Low-Level MCP Server Builders
# ---------------------------------------------------------------------------


def dispatch_writer_tool(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    protocol_version: str | None = None,
) -> types.CallToolResult:
    """Stateless dispatcher for the 7 writer tools (never exposes ``essay_review``)."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    action = str(args.get("action") or "")
    essay_id = optional_str(args, "essay_id")

    if name == "essay_review":
        return make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="reviewer-seat-required",
            summary=(
                "Independent review runs only on the separate reviewer connection so the draft "
                "cannot be changed during review."
            ),
            essay_id=essay_id,
        )

    try:
        if name == "essay_project":
            return handle_project(
                args,
                client_capabilities=client_capabilities,
                resume_status_fn=resume_status,
                essay_project_delete_fn=essay_project_delete,
                essay_handoff_fn=essay_handoff,
            )
        if name == "essay_intake":
            return handle_intake(
                args,
                client_capabilities=client_capabilities,
                essay_voice_profile_fn=essay_voice_profile,
                upload_unassigned_fn=upload_unassigned_file,
            )
        if name == "essay_research":
            return handle_research(
                args,
                client_capabilities=client_capabilities,
                providers=ResearchProviders(
                    essay_dig=essay_dig,
                    essay_download_leftovers=essay_download_leftovers,
                    essay_research_summary=essay_research_summary,
                    essay_research_full=essay_research_full,
                    openalex_snowball=openalex_snowball,
                    check_two_registry_existence=check_two_registry_existence,
                ),
            )
        if name == "essay_draft":
            return handle_draft(
                args,
                client_capabilities=client_capabilities,
                essay_project_delete_fn=essay_project_delete,
            )
        if name == "essay_compile":
            return handle_compile(
                args,
                client_capabilities=client_capabilities,
                compile_deliverables_fn=compile_deliverables,
            )
        if name == "essay_system":
            return handle_system(
                args,
                client_capabilities=client_capabilities,
                protocol_version=protocol_version,
                essay_setup_fn=essay_setup,
                check_update_fn=check_update,
                apply_update_fn=apply_update,
            )
        if name == "camp_cite":
            return handle_camp_cite(args)
        if name == "essay_ui_sources_state":
            return handle_ui_sources_state(args)
        if name == "essay_ui_writing_sheet":
            return handle_ui_writing_sheet(args, client_capabilities=client_capabilities)
        if name == "essay_ui_draft_state":
            return handle_ui_draft_state(args)
        if name == "essay_ui_draft_edit_sentence":
            return handle_ui_draft_edit_sentence(args)
        if name == "essay_ui_draft_save_section":
            return handle_ui_draft_save_section(args)
        if name == "essay_ui_delete_archived":
            return handle_ui_delete_archived(args)
        return make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="unknown-tool",
            summary="That tool is not available on the writer connection.",
            essay_id=essay_id,
        )
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )


_MRTR_ALLOWED_STAGED_ACTIONS: Final[dict[tuple[str, str], frozenset[str]]] = {
    ("essay_draft", "commit_section"): frozenset({"commit_section"}),
    ("essay_draft", "writing_sheet_skip"): frozenset({"writing_sheet_skip"}),
    ("essay_ui_writing_sheet", "skip"): frozenset({"writing_sheet_skip"}),
    ("essay_research", "approve_plan"): frozenset({"approve_plan"}),
    ("essay_compile", "approve_draft"): frozenset({"approve_draft"}),
    ("essay_system", "backups"): frozenset({"restore_backup"}),
    ("essay_project", "delete"): frozenset({"delete_project", "delete_module"}),
    ("essay_project", "create"): ROLL_FORWARD_STAGED_ACTIONS,
    ("essay_project", "clone"): ROLL_FORWARD_STAGED_ACTIONS,
    ("essay_intake", "upload_file"): ROLL_FORWARD_STAGED_ACTIONS,
}


def _uses_mrtr_elicitation(protocol_version: str | None) -> bool:
    return isinstance(protocol_version, str) and types.version.is_version_at_least(
        protocol_version, "2026-07-28"
    )


def _load_staged_pending(
    result: types.CallToolResult,
    *,
    arguments: Mapping[str, Any] | None,
) -> tuple[PendingAction | None, StagedTxKind | None, types.CallToolResult | None]:
    """Load the staged ``PendingAction`` referenced by a tool result, or an error result."""
    if result.is_error or not isinstance(result.structured_content, Mapping):
        return None, None, None
    structured = dict(result.structured_content)
    data = structured.get("data")
    if not isinstance(data, Mapping) or data.get("staged") is not True:
        return None, None, None
    tx_id = data.get("tx_id")
    essay_id = structured.get("essay_id")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return None, None, None
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None, None, None

    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    tool_name = str(structured.get("tool") or "essay_draft")
    action_name = str(structured.get("action") or "confirm_action")

    raw_conf_meta = data.get("confirmation")
    raw_pending_meta = raw_conf_meta.get("pending") if isinstance(raw_conf_meta, Mapping) else None
    staged_action = (
        str(raw_pending_meta.get("action") or "") if isinstance(raw_pending_meta, Mapping) else ""
    )

    if staged_action in MODULE_DELETE_STAGED_ACTIONS:
        try:
            md_pending = load_module_delete_action(tx_id)
        except Exception as exc:
            code, message, next_step = format_student_error(exc)
            return (
                None,
                None,
                make_result(
                    tool=tool_name,
                    action=action_name,
                    ok=False,
                    error_code=code,
                    summary=message,
                    next_step=next_step,
                    essay_id=essay_id,
                ),
            )
        if md_pending is not None and str(md_pending.payload.get("module") or "") == essay_id:
            return md_pending, "module_delete", None
        return None, None, None

    if staged_action in ROLL_FORWARD_STAGED_ACTIONS:
        try:
            rf_pending = load_roll_forward_action(tx_id)
        except Exception as exc:
            code, message, next_step = format_student_error(exc)
            return (
                None,
                None,
                make_result(
                    tool=tool_name,
                    action=action_name,
                    ok=False,
                    error_code=code,
                    summary=message,
                    next_step=next_step,
                    essay_id=essay_id,
                ),
            )
        if rf_pending is not None and str(rf_pending.payload.get("parent_id") or "") == essay_id:
            return rf_pending, "roll_forward", None

    try:
        store = store_for(essay_id, args)
        pending = store.load_pending_tx(tx_id)
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return (
            None,
            None,
            make_result(
                tool=tool_name,
                action=action_name,
                ok=False,
                error_code=code,
                summary=message,
                next_step=next_step,
                essay_id=essay_id,
            ),
        )
    return pending, "pending_tx", None


def _resolve_mrtr_resumption(
    *,
    tool_name: str,
    arguments: Mapping[str, Any] | None,
    request_state: str | None,
    input_responses: Mapping[str, Any],
) -> types.CallToolResult:
    """Resume a ``2026-07-28`` MRTR ``InputRequiredResult`` without re-staging."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    action_name = str(args.get("action") or "")
    essay_id = optional_str(args, "essay_id")

    allowed_actions = _MRTR_ALLOWED_STAGED_ACTIONS.get((tool_name, action_name))
    if allowed_actions is None:
        return make_result(
            tool=tool_name,
            action=action_name or "unknown",
            ok=False,
            error_code="tx-missing",
            summary="That confirmation cannot be resumed for this action. Start a fresh preview to continue.",
            essay_id=essay_id,
        )

    cleaned_tx_id = request_state.strip() if isinstance(request_state, str) else ""
    if not cleaned_tx_id or not is_valid_tx_id(cleaned_tx_id):
        return make_result(
            tool=tool_name,
            action=action_name,
            ok=False,
            error_code="tx-missing",
            summary="That preview is no longer waiting. Generate a fresh preview to continue.",
            essay_id=essay_id,
        )

    tx_kind: Literal["pending_tx", "roll_forward", "module_delete"]
    pending: PendingAction | None = None
    db_exists = False
    try:
        delete_module = (
            optional_str(args, "module")
            if (tool_name, action_name) == ("essay_project", "delete")
            else None
        )
        delete_version = (
            optional_str(args, "version")
            if (tool_name, action_name) == ("essay_project", "delete")
            else None
        )
        is_whole_module_delete = (
            (tool_name, action_name) == ("essay_project", "delete")
            and delete_version is None
            and (essay_id is None or sequence_number(essay_id) is None)
        )
        if essay_id is None and delete_module and delete_version:
            essay_id = normalize_version_target(delete_module, delete_version)

        if is_whole_module_delete:
            tx_kind = "module_delete"
            md_pending = load_module_delete_action(cleaned_tx_id)
            if md_pending is not None:
                if md_pending.action not in allowed_actions:
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview does not match this action. Preview the delete request again to continue.",
                        essay_id=essay_id or delete_module,
                    )
                md_module = str(md_pending.payload.get("module") or "")
                if essay_id is not None and essay_id != md_module:
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview belongs to a different module. Preview the delete request again to continue.",
                        essay_id=essay_id,
                    )
                if delete_module is not None and delete_module != md_module:
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview belongs to a different module. Preview the delete request again to continue.",
                        essay_id=delete_module,
                    )
                pending = md_pending
                essay_id = md_module
            elif essay_id is None and delete_module:
                essay_id = delete_module
        elif allowed_actions == ROLL_FORWARD_STAGED_ACTIONS:
            tx_kind = "roll_forward"
            rf_pending = load_roll_forward_action(cleaned_tx_id)
            if rf_pending is not None:
                if rf_pending.action not in allowed_actions:
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview does not match this action. Start a fresh preview to continue.",
                        essay_id=essay_id,
                    )
                rf_parent_id = str(rf_pending.payload.get("parent_id") or "")
                rf_module = str(rf_pending.payload.get("module") or "")
                caller_module = optional_str(args, "module")
                caller_parent = optional_str(args, "parent")
                if essay_id is not None and essay_id != rf_parent_id:
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview belongs to a different essay. Start a fresh preview to continue.",
                        essay_id=essay_id,
                    )
                if caller_module is not None and (
                    not rf_module or caller_module.casefold() != rf_module.casefold()
                ):
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview belongs to a different module. Start a fresh preview to continue.",
                        essay_id=essay_id,
                    )
                if caller_parent is not None:
                    norm_parent = (
                        normalize_version_target(rf_module, caller_parent)
                        if rf_module
                        else caller_parent
                    )
                    if norm_parent != rf_parent_id and caller_parent != rf_parent_id:
                        return make_result(
                            tool=tool_name,
                            action=action_name,
                            ok=False,
                            error_code="tx-missing",
                            summary="That preview belongs to a different version. Start a fresh preview to continue.",
                            essay_id=essay_id,
                        )
                pending = rf_pending
                if essay_id is None and rf_parent_id:
                    essay_id = rf_parent_id
        else:
            tx_kind = "pending_tx"
            if not essay_id:
                return make_result(
                    tool=tool_name,
                    action=action_name,
                    ok=False,
                    error_code="tx-missing",
                    summary="No essay ID was supplied for this confirmation. Start a fresh preview to continue.",
                )
            ro = store_for(essay_id, args, read_only=True)
            db_exists = ro.exists()
            if db_exists:
                pending = ro.load_pending_tx(cleaned_tx_id)
                if pending is not None and pending.action not in allowed_actions:
                    return make_result(
                        tool=tool_name,
                        action=action_name,
                        ok=False,
                        error_code="tx-missing",
                        summary="That preview does not match this action. Generate a fresh preview to continue.",
                        essay_id=essay_id,
                    )
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=tool_name,
            action=action_name,
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )

    outcome = parse_elicitation_response(input_responses.get(MRTR_CONFIRM_INPUT_KEY))
    if outcome.decision is None:
        if pending is not None:
            conf: dict[str, Any] = {
                "mode": "chat_fallback",
                "pending": {
                    "tx_id": pending.tx_id,
                    "action": pending.action,
                    "summary": pending.summary,
                    "diff_preview": pending.diff_preview,
                    "base_ir_sha256": pending.base_ir_sha256,
                    "created_at": pending.created_at,
                },
            }
            if outcome.fallback_reason:
                conf["fallback_reason"] = outcome.fallback_reason
            return make_result(
                tool=tool_name,
                action=action_name,
                ok=True,
                summary=f"Preview ready: {pending.summary}. Confirm to save or discard to cancel.",
                essay_id=essay_id,
                data={"staged": True, "tx_id": cleaned_tx_id, "confirmation": conf},
            )
        if tx_kind == "pending_tx" and db_exists and essay_id:
            return resolve_staged_tx(
                tool=tool_name,
                action=action_name,
                essay_id=essay_id,
                tx_id=cleaned_tx_id,
                decision="discard",
                args=args,
                tx_kind="pending_tx",
                elicitation_resolved=True,
                essay_project_delete_fn=essay_project_delete,
            )
        return make_result(
            tool=tool_name,
            action=action_name,
            ok=False,
            error_code="tx-missing",
            summary="That preview is no longer waiting. Generate a fresh preview to continue.",
            essay_id=essay_id,
        )

    if not essay_id:
        return make_result(
            tool=tool_name,
            action=action_name,
            ok=False,
            error_code="tx-missing",
            summary="That preview is no longer waiting. Generate a fresh preview to continue.",
        )

    return resolve_staged_tx(
        tool=tool_name,
        action=action_name,
        essay_id=essay_id,
        tx_id=cleaned_tx_id,
        decision=outcome.decision,
        args=args,
        tx_kind=tx_kind,
        note=outcome.note,
        override_stage=outcome.other_stage or None,
        elicitation_resolved=True,
        essay_project_delete_fn=essay_project_delete,
    )


async def _maybe_resolve_with_elicitation(
    result: types.CallToolResult,
    *,
    arguments: Mapping[str, Any] | None,
    client_capabilities: Mapping[str, Any] | None,
    session: Any | None,
    related_request_id: Any | None,
    progress_reporter: ProgressReporter | None = None,
) -> types.CallToolResult:
    """Invoke live MCP Form Elicitation for staged previews when supported, with durable fallback."""
    pending, tx_kind, err_result = await run_sync_with_progress(
        progress_reporter,
        _load_staged_pending,
        result,
        arguments=arguments,
    )
    if err_result is not None:
        return err_result
    if pending is None or not isinstance(result.structured_content, Mapping):
        return result

    structured = dict(result.structured_content)
    data = structured.get("data")
    if not isinstance(data, Mapping):
        return result
    tx_id = str(data.get("tx_id") or "")
    essay_id = str(structured.get("essay_id") or "")
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    tool_name = str(structured.get("tool") or "essay_draft")
    action_name = str(structured.get("action") or "confirm_action")

    outcome = await attempt_form_elicitation(
        pending,
        session=session,
        client_capabilities=client_capabilities,
        related_request_id=related_request_id,
    )

    if outcome.decision is None:
        updated_data = dict(data)
        raw_conf = updated_data.get("confirmation")
        if isinstance(raw_conf, Mapping):
            conf = dict(raw_conf)
            conf["mode"] = "chat_fallback"
            if outcome.fallback_reason:
                conf["fallback_reason"] = outcome.fallback_reason
            updated_data["confirmation"] = conf
        return make_result(
            tool=tool_name,
            action=action_name,
            ok=True,
            summary=str(structured.get("summary") or f"Preview ready: {pending.summary}."),
            essay_id=essay_id,
            phase=structured.get("phase") if isinstance(structured.get("phase"), str) else None,
            data=updated_data,
        )

    return await run_sync_with_progress(
        progress_reporter,
        resolve_staged_tx,
        tool=tool_name,
        action=action_name,
        essay_id=essay_id,
        tx_id=tx_id,
        decision=outcome.decision,
        args=args,
        tx_kind=tx_kind or "pending_tx",
        note=outcome.note,
        override_stage=outcome.other_stage or None,
        elicitation_resolved=True,
        staged_data=data,
        essay_project_delete_fn=essay_project_delete,
    )


async def dispatch_writer_tool_async(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    protocol_version: str | None = None,
    session: Any | None = None,
    related_request_id: Any | None = None,
    progress_reporter: ProgressReporter | None = None,
) -> types.CallToolResult:
    """Async writer dispatcher supporting live MCP Form Elicitation with durable fallback."""
    result = await run_sync_with_progress(
        progress_reporter,
        dispatch_writer_tool,
        name,
        arguments,
        client_capabilities=client_capabilities,
        protocol_version=protocol_version,
    )
    return await _maybe_resolve_with_elicitation(
        result,
        arguments=arguments,
        client_capabilities=client_capabilities,
        session=session,
        related_request_id=related_request_id,
        progress_reporter=progress_reporter,
    )


def dispatch_reviewer_tool(
    name: str,
    arguments: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Stateless dispatcher for the isolated reviewer seat (read-only manuscript inspection; verdict-only writes; ONLY ``essay_review``)."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    action = str(args.get("action") or "")
    essay_id = optional_str(args, "essay_id")

    if name != "essay_review":
        return make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="writer-seat-only",
            summary=(
                "The independent reviewer seat only inspects drafts and records review verdicts. "
                "Switch back to the writer seat for editing or compiling."
            ),
            essay_id=essay_id,
        )

    try:
        return handle_review(args)
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )


def _reject_wire_db_path(
    tool_name: str,
    arguments: Mapping[str, Any] | None,
) -> types.CallToolResult | None:
    """Refuse any caller-supplied ``db_path`` argument over the MCP wire boundary."""
    if not isinstance(arguments, Mapping) or "db_path" not in arguments:
        return None
    action = str(arguments.get("action") or "")
    essay_id = optional_str(arguments, "essay_id")
    return make_result(
        tool=tool_name,
        action=action or "unknown",
        ok=False,
        error_code="invalid-input",
        summary="Custom database paths are not allowed.",
        essay_id=essay_id,
    )


def _caps_to_dict(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if hasattr(raw, "model_dump"):
        dumped = raw.model_dump(by_alias=True, exclude_none=True)
        return dict(dumped) if isinstance(dumped, Mapping) else {}
    if isinstance(raw, Mapping):
        return dict(raw)
    return {}


def _extract_protocol_version(ctx: Any) -> str | None:
    raw = getattr(ctx, "protocol_version", None)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    session = getattr(ctx, "session", None)
    session_raw = getattr(session, "protocol_version", None)
    if isinstance(session_raw, str) and session_raw.strip():
        return session_raw.strip()
    return None


def _extract_request_capabilities(ctx: Any) -> Mapping[str, Any] | None:
    session = getattr(ctx, "session", None)
    # Prefer ServerSession.client_capabilities (2026-07-28+) over legacy client_params.capabilities.
    caps = getattr(session, "client_capabilities", None)
    if caps is None:
        client_params = getattr(session, "client_params", None)
        caps = getattr(client_params, "capabilities", None)
    merged_caps: dict[str, Any] = {}
    has_caps = False
    if caps is not None and (isinstance(caps, Mapping) or hasattr(caps, "model_dump")):
        merged_caps.update(_caps_to_dict(caps))
        has_caps = True

    meta = getattr(ctx, "meta", None)
    if isinstance(meta, Mapping):
        meta_caps = meta.get(types.CLIENT_CAPABILITIES_META_KEY)
        if meta_caps is not None and (
            isinstance(meta_caps, Mapping) or hasattr(meta_caps, "model_dump")
        ):
            merged_caps.update(_caps_to_dict(meta_caps))
            has_caps = True
    return merged_caps if has_caps else None


async def _enforce_min_protocol_version(
    ctx: ServerRequestContext[Any, Any],
    call_next: CallNext,
) -> HandlerResult:
    if ctx.method == "initialize" and isinstance(ctx.params, Mapping):
        ver = ctx.params.get("protocolVersion")
        if isinstance(ver, str) and not types.version.is_version_at_least(
            ver, MIN_PROTOCOL_VERSION
        ):
            raise MCPError(
                types.UNSUPPORTED_PROTOCOL_VERSION,
                (
                    f"Unsupported MCP protocol version {ver!r}. "
                    f"Minimum supported version is {MIN_PROTOCOL_VERSION}."
                ),
                data=types.UnsupportedProtocolVersionErrorData(
                    supported=list(SUPPORTED_PROTOCOL_VERSIONS),
                    requested=ver,
                ).model_dump(mode="json"),
            )
    return await call_next(ctx)


def build_vnext_writer_server() -> Server[Any]:
    """Build the stateless 7-tool vNext MCP writer server."""

    async def _on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(ALL_WRITER_TOOL_SPECS))

    async def _on_list_resources(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListResourcesResult:
        return types.ListResourcesResult(
            resources=[
                types.Resource(
                    uri=UI_SOURCES_URI,
                    name="Essay Writer",
                    title="Essay Writer",
                    description=(
                        "Companion view for essay progress, citations & sources, writing sheet, and draft review."
                    ),
                    mime_type=UI_SOURCES_MIME,
                    _meta={"ui": {"prefersBorder": False}},
                )
            ]
        )

    async def _on_read_resource(
        _ctx: Any, params: types.ReadResourceRequestParams
    ) -> types.ReadResourceResult:
        if str(params.uri) != UI_SOURCES_URI:
            raise MCPError(-32002, "Resource not found.")
        try:
            html = load_sources_html()
        except (ValueError, OSError):
            raise MCPError(
                types.INTERNAL_ERROR,
                "Essay Writer UI resource is unavailable.",
            ) from None
        return types.ReadResourceResult(
            contents=[
                types.TextResourceContents(
                    uri=UI_SOURCES_URI,
                    mime_type=UI_SOURCES_MIME,
                    text=html,
                    _meta={"ui": {"prefersBorder": False}},
                )
            ]
        )

    async def _on_call_tool(
        ctx: Any, params: types.CallToolRequestParams
    ) -> types.CallToolResult | types.InputRequiredResult:
        if params.name == "essay_review":
            raise MCPError(
                types.INVALID_PARAMS,
                (
                    "Independent review runs only on the separate reviewer connection so the draft "
                    "cannot be changed during review. Call essay_review on the reviewer connection instead."
                ),
            )
        if params.name not in ALL_WRITER_TOOL_NAMES:
            raise MCPError(
                types.INVALID_PARAMS,
                (
                    "That tool is not available on the writer connection. Use one of the available "
                    "writer tools: essay_project, essay_intake, essay_research, essay_draft, "
                    "essay_compile, essay_system, or camp_cite."
                ),
            )
        refused = _reject_wire_db_path(params.name, params.arguments)
        if refused is not None:
            return refused
        caps = _extract_request_capabilities(ctx)
        protocol_version = _extract_protocol_version(ctx)
        session = getattr(ctx, "session", None)
        request_id = getattr(ctx, "request_id", None)
        progress_reporter = build_request_progress_reporter(ctx)
        if _uses_mrtr_elicitation(protocol_version):
            if params.input_responses is not None:
                return await run_sync_with_progress(
                    progress_reporter,
                    _resolve_mrtr_resumption,
                    tool_name=params.name,
                    arguments=params.arguments,
                    request_state=params.request_state,
                    input_responses=params.input_responses,
                )
            result = await run_sync_with_progress(
                progress_reporter,
                dispatch_writer_tool,
                params.name,
                params.arguments,
                client_capabilities=caps,
                protocol_version=protocol_version,
            )
            if supports_elicitation(caps):
                pending, _tx_kind, err_result = await run_sync_with_progress(
                    progress_reporter,
                    _load_staged_pending,
                    result,
                    arguments=params.arguments,
                )
                if err_result is not None:
                    return err_result
                if pending is not None:
                    return build_mrtr_input_required(pending)
            return result
        return await dispatch_writer_tool_async(
            params.name,
            params.arguments,
            client_capabilities=caps,
            protocol_version=protocol_version,
            session=session,
            related_request_id=request_id,
            progress_reporter=progress_reporter,
        )

    server = Server(
        name="essay-writer",
        version=__version__,
        title="Essay Writer",
        instructions=vnext_instructions(),
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
        on_list_resources=_on_list_resources,
        on_read_resource=_on_read_resource,
    )
    server.middleware.append(_enforce_min_protocol_version)
    return server


def build_vnext_reviewer_server() -> Server[Any]:
    """Build the stateless 1-tool vNext MCP server for the isolated reviewer seat (read-only manuscript inspection; verdict-only writes)."""

    async def _on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(REVIEWER_TOOL_SPECS))

    async def _on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name in ALL_WRITER_TOOL_NAMES:
            raise MCPError(
                types.INVALID_PARAMS,
                (
                    "The independent reviewer connection only runs essay_review to inspect drafts "
                    "and record review verdicts. Switch back to the writer connection to edit, "
                    "research, or compile the essay."
                ),
            )
        if params.name not in REVIEWER_TOOL_NAMES:
            raise MCPError(
                types.INVALID_PARAMS,
                (
                    "That tool is not available on the reviewer connection. Use essay_review on "
                    "the reviewer connection, or switch back to the writer connection for drafting "
                    "and project tools."
                ),
            )
        refused = _reject_wire_db_path(params.name, params.arguments)
        if refused is not None:
            return refused
        progress_reporter = build_request_progress_reporter(ctx)
        return await run_sync_with_progress(
            progress_reporter,
            dispatch_reviewer_tool,
            params.name,
            params.arguments,
        )

    server = Server(
        name="essay-reviewer",
        version=__version__,
        title="Essay Reviewer",
        instructions=vnext_reviewer_instructions(),
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )
    server.middleware.append(_enforce_min_protocol_version)
    return server


async def _serve_stdio(server: Server[Any]) -> None:
    async with mcp_stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def run_vnext_writer_stdio() -> None:
    """Run the 7-tool vNext writer server over stdio."""
    anyio.run(_serve_stdio, build_vnext_writer_server())


def run_vnext_reviewer_stdio() -> None:
    """Run the 1-tool vNext server for the isolated reviewer seat (read-only manuscript inspection; verdict-only writes) over stdio."""
    anyio.run(_serve_stdio, build_vnext_reviewer_server())
