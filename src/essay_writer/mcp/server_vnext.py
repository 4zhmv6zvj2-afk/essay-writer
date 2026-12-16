"""Clean 8-tool vNext MCP surface (7 Writer + 1 isolated reviewer: read-only manuscript inspection; verdict-only writes).

Designed for dual-era MCP ``2025-11-25`` + ``2026-07-28`` using stateless per-request
handlers, valid JSON Schema ``outputSchema`` on every tool, dual ``structuredContent``
+ plain-English student ``content`` replies, and zero deprecated host-sampling or
roots primitives.

This module is the thin dispatcher, elicitation coordinator, stdio server builder,
and backwards-compatible re-export facade over the per-tool modules in
``essay_writer.mcp``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import anyio
import mcp.server.stdio as mcp_stdio
from mcp import types
from mcp.server.lowlevel import Server

from essay_writer import __version__
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.fsm import compute_phase, resume_status
from essay_writer.engine.research_ops import ResearchProviders
from essay_writer.engine.roll_forward import RollForwardStageError, parse_roll_forward_stage
from essay_writer.install.setup import essay_setup
from essay_writer.install.update import apply_update, check_update
from essay_writer.mcp.common import (
    execute_roll_forward_payload,
    format_roll_forward_summary,
    format_student_error,
    make_result,
    optional_str,
    roll_forward_stage_refusal,
    sanitize_student_text,
    store_for,
)
from essay_writer.mcp.confirm_mw import (
    ROLL_FORWARD_STAGED_ACTIONS,
    attempt_form_elicitation,
    delete_roll_forward_action,
    load_roll_forward_action,
    resolve_pending_action,
    resolve_roll_forward_action,
)
from essay_writer.mcp.schemas import (
    REVIEWER_TOOL_NAMES,
    REVIEWER_TOOL_SPECS,
    VNEXT_INSTRUCTIONS_PATH,
    WRITER_TOOL_NAMES,
    WRITER_TOOL_SPECS,
    vnext_instructions,
    vnext_reviewer_instructions,
)
from essay_writer.mcp.tool_camp_cite import handle_camp_cite
from essay_writer.mcp.tool_compile import handle_compile
from essay_writer.mcp.tool_draft import execute_confirmed_payload as _execute_confirmed_payload
from essay_writer.mcp.tool_draft import handle_draft
from essay_writer.mcp.tool_intake import handle_intake
from essay_writer.mcp.tool_project import handle_project
from essay_writer.mcp.tool_research import handle_research
from essay_writer.mcp.tool_review import handle_review
from essay_writer.mcp.tool_system import handle_system
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.resolvers import (
    check_two_registry_existence,
    openalex_snowball,
)
from essay_writer.research.search import essay_dig
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.sequence_handoff import essay_handoff
from essay_writer.workspace.vnext_projects import (
    vnext_project_delete as essay_project_delete,
)
from essay_writer.workspace.vnext_projects import (
    vnext_upload_unassigned as upload_unassigned_file,
)
from essay_writer.workspace.voice_profile import essay_voice_profile

__all__ = [
    "REVIEWER_TOOL_NAMES",
    "REVIEWER_TOOL_SPECS",
    "VNEXT_INSTRUCTIONS_PATH",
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
                essay_setup_fn=essay_setup,
                check_update_fn=check_update,
                apply_update_fn=apply_update,
            )
        if name == "camp_cite":
            return handle_camp_cite(args)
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


async def _maybe_resolve_with_elicitation(
    result: types.CallToolResult,
    *,
    arguments: Mapping[str, Any] | None,
    client_capabilities: Mapping[str, Any] | None,
    session: Any | None,
    related_request_id: Any | None,
) -> types.CallToolResult:
    """Invoke live MCP Form Elicitation for staged previews when supported, with durable fallback."""
    if result.is_error or not isinstance(result.structured_content, Mapping):
        return result
    structured = dict(result.structured_content)
    data = structured.get("data")
    if not isinstance(data, Mapping) or data.get("staged") is not True:
        return result
    tx_id = data.get("tx_id")
    essay_id = structured.get("essay_id")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return result
    if not isinstance(essay_id, str) or not essay_id.strip():
        return result

    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    tool_name = str(structured.get("tool") or "essay_draft")
    action_name = str(structured.get("action") or "confirm_action")

    raw_conf_meta = data.get("confirmation")
    raw_pending_meta = raw_conf_meta.get("pending") if isinstance(raw_conf_meta, Mapping) else None
    staged_action = (
        str(raw_pending_meta.get("action") or "") if isinstance(raw_pending_meta, Mapping) else ""
    )

    rf_pending = None
    if staged_action in ROLL_FORWARD_STAGED_ACTIONS:
        try:
            rf_pending = load_roll_forward_action(tx_id)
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
    if rf_pending is not None and str(rf_pending.payload.get("parent_id") or "") == essay_id:
        outcome = await attempt_form_elicitation(
            rf_pending,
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
                summary=str(structured.get("summary") or f"Preview ready: {rf_pending.summary}."),
                essay_id=essay_id,
                phase=structured.get("phase") if isinstance(structured.get("phase"), str) else None,
                data=updated_data,
            )

        override_stage: int | None = None
        if outcome.decision == "confirm" and outcome.other_stage:
            try:
                override_stage = parse_roll_forward_stage(outcome.other_stage)
            except RollForwardStageError as exc:
                delete_roll_forward_action(tx_id)
                return roll_forward_stage_refusal(tool_name, action_name, essay_id, exc)

        ro_parent = SequenceStore.open_readonly(essay_id)
        parent_ms = ro_parent.load_latest_manuscript() if ro_parent.exists() else None
        current_ir = parent_ms.ir_sha256 if parent_ms is not None else ""

        try:
            rf_resolution = resolve_roll_forward_action(
                tx_id,
                expected_parent_id=essay_id,
                current_ir_sha256=current_ir,
                decision=outcome.decision,
                on_confirm=lambda payload: execute_roll_forward_payload(
                    payload,
                    override_stage=override_stage,
                ),
            )
        except RollForwardStageError as exc:
            delete_roll_forward_action(tx_id)
            return roll_forward_stage_refusal(tool_name, action_name, essay_id, exc)
        except Exception as exc:
            delete_roll_forward_action(tx_id)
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

        ok = rf_resolution.status in {"confirmed", "discarded"}
        res_data_rf: dict[str, Any] = {
            "staged": False,
            "elicitation_resolved": True,
            "decision": outcome.decision,
            "resolution": rf_resolution.to_dict(),
        }
        if outcome.other_stage:
            res_data_rf["other_stage"] = outcome.other_stage
        res_payload = rf_resolution.result if isinstance(rf_resolution.result, Mapping) else {}
        rolled = res_payload.get("roll_forward")
        reopened = bool(res_payload.get("reopened_module", False))
        if rf_resolution.status == "confirmed" and isinstance(rolled, Mapping):
            res_data_rf["roll_forward"] = dict(rolled)
            res_data_rf["result"] = dict(rolled)
            res_data_rf["reopened_module"] = reopened
            return make_result(
                tool=tool_name,
                action=action_name,
                ok=True,
                summary=format_roll_forward_summary(rolled, reopened_module=reopened),
                essay_id=str(rolled["essay_id"]),
                phase=str(rolled["phase"]),
                data=res_data_rf,
            )

        res_data_rf["cancelled"] = rf_resolution.status == "discarded"
        return make_result(
            tool=tool_name,
            action=action_name,
            ok=ok,
            error_code=None if ok else f"tx-{rf_resolution.status}",
            summary=rf_resolution.message,
            essay_id=essay_id,
            phase=compute_phase(ro_parent).value if ro_parent.exists() else None,
            data=res_data_rf,
        )

    store = store_for(essay_id, args)
    pending = store.load_pending_tx(tx_id)
    if pending is None:
        return result

    outcome = await attempt_form_elicitation(
        pending,
        session=session,
        client_capabilities=client_capabilities,
        related_request_id=related_request_id,
    )

    if outcome.decision is None:
        # Clean durable fallback: keep pending_tx in sequence.db and advertise chat_fallback.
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

    def _on_confirm(payload: dict[str, Any]) -> dict[str, Any]:
        effective_payload: Mapping[str, Any] = payload
        if (
            pending.action == "writing_sheet_skip"
            and outcome.note
            and not str(payload.get("reason") or "").strip()
        ):
            effective_payload = {**payload, "reason": outcome.note}
        return _execute_confirmed_payload(
            store,
            effective_payload,
            tx_id=tx_id,
            essay_project_delete_fn=essay_project_delete,
        )

    try:
        resolution = resolve_pending_action(
            store,
            tx_id,
            decision=outcome.decision,
            on_confirm=_on_confirm,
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

    ok = resolution.status in {"confirmed", "discarded"}
    res_data: dict[str, Any] = {
        "staged": False,
        "elicitation_resolved": True,
        "decision": outcome.decision,
        "resolution": resolution.to_dict(),
    }
    if outcome.note:
        res_data["student_note"] = outcome.note
    for passthrough_key in (
        "source_disagreements",
        "plan_evidence_warnings",
        "two_line_check",
        "claim_support_notes",
        "examiner_briefing",
    ):
        if passthrough_key in data:
            res_data[passthrough_key] = data[passthrough_key]
    if isinstance(resolution.result, Mapping):
        for k in (
            "plan_approved",
            "plan_approved_sha256",
            "recommended_sheet_points",
            "writing_sheet_status",
            "ready",
            "student_approved",
            "draft_approved_for_compile",
            "ir_sha256",
        ):
            if k in resolution.result:
                res_data[k] = resolution.result[k]
    elif outcome.decision == "discard":
        if pending.action == "approve_plan":
            res_data["plan_approved"] = store.is_plan_approved()
        elif pending.action == "writing_sheet_skip":
            res_data["writing_sheet_status"] = store.get_writing_sheet_status()
        elif pending.action == "approve_draft":
            latest = store.load_latest_manuscript()
            approved = latest is not None and store.is_draft_approved_for_compile(latest.ir_sha256)
            res_data["student_approved"] = approved
            res_data["draft_approved_for_compile"] = approved
            res_data["ready"] = False

    return make_result(
        tool=tool_name,
        action=action_name,
        ok=ok,
        error_code=None if ok else f"tx-{resolution.status}",
        summary=resolution.message,
        essay_id=essay_id,
        phase=(
            compute_phase(store).value if store.db_path.parent.exists() and store.exists() else None
        ),
        data=res_data,
    )


async def dispatch_writer_tool_async(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    session: Any | None = None,
    related_request_id: Any | None = None,
) -> types.CallToolResult:
    """Async writer dispatcher supporting live MCP Form Elicitation with durable fallback."""
    result = dispatch_writer_tool(
        name,
        arguments,
        client_capabilities=client_capabilities,
    )
    return await _maybe_resolve_with_elicitation(
        result,
        arguments=arguments,
        client_capabilities=client_capabilities,
        session=session,
        related_request_id=related_request_id,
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


def _extract_request_capabilities(ctx: Any) -> Mapping[str, Any] | None:
    session = getattr(ctx, "session", None)
    client_params = getattr(session, "client_params", None)
    caps = getattr(client_params, "capabilities", None)
    session_caps: dict[str, Any] = {}
    if caps is not None:
        if hasattr(caps, "model_dump"):
            dumped = caps.model_dump(by_alias=True, exclude_none=True)
            if isinstance(dumped, Mapping):
                session_caps = dict(dumped)
        elif isinstance(caps, Mapping):
            session_caps = dict(caps)

    meta = getattr(ctx, "meta", None)
    if isinstance(meta, Mapping) and isinstance(meta.get("capabilities"), Mapping):
        merged_meta_caps = dict(session_caps)
        merged_meta_caps.update(meta["capabilities"])
        merged_meta = dict(meta)
        merged_meta["capabilities"] = merged_meta_caps
        return {"_meta": merged_meta}
    return session_caps or None


def build_vnext_writer_server() -> Server[Any]:
    """Build the stateless 7-tool vNext MCP writer server."""

    async def _on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(WRITER_TOOL_SPECS))

    async def _on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        refused = _reject_wire_db_path(params.name, params.arguments)
        if refused is not None:
            return refused
        caps = _extract_request_capabilities(ctx)
        session = getattr(ctx, "session", None)
        request_id = getattr(ctx, "request_id", None)
        return await dispatch_writer_tool_async(
            params.name,
            params.arguments,
            client_capabilities=caps,
            session=session,
            related_request_id=request_id,
        )

    return Server(
        name="essay-writer",
        version=__version__,
        title="Essay Writer",
        instructions=vnext_instructions(),
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )


def build_vnext_reviewer_server() -> Server[Any]:
    """Build the stateless 1-tool vNext MCP server for the isolated reviewer seat (read-only manuscript inspection; verdict-only writes)."""

    async def _on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(REVIEWER_TOOL_SPECS))

    async def _on_call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        refused = _reject_wire_db_path(params.name, params.arguments)
        if refused is not None:
            return refused
        return dispatch_reviewer_tool(params.name, params.arguments)

    return Server(
        name="essay-reviewer",
        version=__version__,
        title="Essay Reviewer",
        instructions=vnext_reviewer_instructions(),
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )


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
