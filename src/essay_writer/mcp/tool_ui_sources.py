"""Thin read-only MCP transport adapter for the app-only Sources & Citations state tool."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.engine.ui_sources import load_sources_view_state
from essay_writer.mcp.camp_cite_autofetch import run_with_camp_cite_autofetch
from essay_writer.mcp.common import make_result
from essay_writer.mcp.tool_ui_common import (
    invalid_essay_id_result,
    parse_optional_essay_id_arg,
)


def handle_ui_sources_state(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle ``essay_ui_sources_state`` read-only view-state requests."""
    raw_essay_id, err = parse_optional_essay_id_arg(
        args, tool="essay_ui_sources_state", action="state"
    )
    if err is not None:
        return err

    def _load() -> types.CallToolResult:
        try:
            state = load_sources_view_state(essay_id=raw_essay_id)
        except ValueError:
            return invalid_essay_id_result("essay_ui_sources_state", "state")
        return make_result(
            tool="essay_ui_sources_state",
            action="state",
            ok=True,
            summary=state.summary,
            essay_id=state.active_essay_id,
            phase=state.phase or None,
            data=state.payload_dict,
        )

    return run_with_camp_cite_autofetch(
        "essay_ui_sources_state",
        "state",
        _load,
        essay_id=raw_essay_id,
    )
