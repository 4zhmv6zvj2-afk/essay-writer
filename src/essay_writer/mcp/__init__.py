"""Thin MCP transport and central confirmation middleware for essay-writer vNext."""

from __future__ import annotations

from essay_writer.mcp.confirm_mw import (
    SUPPORTED_PROTOCOL_VERSIONS,
    ConfirmResolution,
    ConfirmStatus,
    ElicitationOutcome,
    attempt_form_elicitation,
    build_confirmation_prompt,
    build_elicitation_request,
    resolve_pending_action,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_NAMES,
    REVIEWER_TOOL_SPECS,
    WRITER_TOOL_NAMES,
    WRITER_TOOL_SPECS,
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
    run_vnext_reviewer_stdio,
    run_vnext_writer_stdio,
    sanitize_student_text,
    vnext_instructions,
    vnext_reviewer_instructions,
)

__all__ = [
    "REVIEWER_TOOL_NAMES",
    "REVIEWER_TOOL_SPECS",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "WRITER_TOOL_NAMES",
    "WRITER_TOOL_SPECS",
    "ConfirmResolution",
    "ConfirmStatus",
    "ElicitationOutcome",
    "attempt_form_elicitation",
    "build_confirmation_prompt",
    "build_elicitation_request",
    "build_vnext_reviewer_server",
    "build_vnext_writer_server",
    "dispatch_reviewer_tool",
    "dispatch_writer_tool",
    "dispatch_writer_tool_async",
    "resolve_pending_action",
    "run_vnext_reviewer_stdio",
    "run_vnext_writer_stdio",
    "sanitize_student_text",
    "stage_pending_action",
    "supports_elicitation",
    "vnext_instructions",
    "vnext_reviewer_instructions",
]
