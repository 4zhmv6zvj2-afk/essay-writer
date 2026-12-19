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
    ROLL_FORWARD_STAGED_ACTIONS,
    attempt_form_elicitation,
    load_roll_forward_action,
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
from essay_writer.mcp.tool_draft import handle_draft
from essay_writer.mcp.tool_intake import handle_intake
from essay_writer.mcp.tool_project import handle_project
from essay_writer.mcp.tool_research import handle_research
from essay_writer.mcp.tool_review import handle_review
from essay_writer.mcp.tool_system import handle_system
from essay_writer.mcp.transactions import resolve_staged_tx
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.resolvers import (
    check_two_registry_existence,
    openalex_snowball,
)
from essay_writer.research.search import essay_dig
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

    is_roll_forward = False
    pending = None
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
            pending = rf_pending
            is_roll_forward = True

    if pending is None:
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

    return resolve_staged_tx(
        tool=tool_name,
        action=action_name,
        essay_id=essay_id,
        tx_id=tx_id,
        decision=outcome.decision,
        args=args,
        tx_kind="roll_forward" if is_roll_forward else "pending_tx",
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
) -> types.CallToolResult:
    """Async writer dispatcher supporting live MCP Form Elicitation with durable fallback."""
    result = dispatch_writer_tool(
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
        protocol_version = _extract_protocol_version(ctx)
        session = getattr(ctx, "session", None)
        request_id = getattr(ctx, "request_id", None)
        return await dispatch_writer_tool_async(
            params.name,
            params.arguments,
            client_capabilities=caps,
            protocol_version=protocol_version,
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
