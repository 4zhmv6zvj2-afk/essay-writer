"""Thin read-only MCP transport adapter for the app-only Sources & Citations state tool."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.engine.ui_sources import load_sources_view_state
from essay_writer.mcp.common import make_result, optional_str


def handle_ui_sources_state(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle ``essay_ui_sources_state`` read-only view-state requests."""
    raw_arg = args.get("essay_id")
    if raw_arg is not None and not isinstance(raw_arg, str):
        return make_result(
            tool="essay_ui_sources_state",
            action="state",
            ok=False,
            error_code="invalid-input",
            summary="Use a valid essay ID such as URB7010-1.",
            next_step="Choose a valid essay project ID such as URB7010-1 and try again.",
            essay_id=None,
        )
    raw_essay_id = optional_str(args, "essay_id")
    try:
        state = load_sources_view_state(essay_id=raw_essay_id)
    except ValueError as exc:
        return make_result(
            tool="essay_ui_sources_state",
            action="state",
            ok=False,
            error_code="invalid-input",
            summary=str(exc),
            next_step="Choose a valid essay project ID such as URB7010-1 and try again.",
            essay_id=None,
        )
    return make_result(
        tool="essay_ui_sources_state",
        action="state",
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=state.payload_dict,
    )
