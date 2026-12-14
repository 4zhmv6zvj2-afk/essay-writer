"""Thin MCP transport and central confirmation middleware for essay-writer vNext."""

from __future__ import annotations

from essay_writer.mcp.confirm_mw import (
    SUPPORTED_PROTOCOL_VERSIONS,
    ConfirmResolution,
    ConfirmStatus,
    build_confirmation_prompt,
    build_elicitation_request,
    resolve_pending_action,
    stage_pending_action,
    supports_elicitation,
)

__all__ = [
    "SUPPORTED_PROTOCOL_VERSIONS",
    "ConfirmResolution",
    "ConfirmStatus",
    "build_confirmation_prompt",
    "build_elicitation_request",
    "resolve_pending_action",
    "stage_pending_action",
    "supports_elicitation",
]
