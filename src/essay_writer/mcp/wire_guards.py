"""Wire-boundary argument guards shared by vNext MCP servers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.mcp.common import make_result, optional_str


def reject_wire_db_path(
    tool_name: str,
    arguments: Mapping[str, Any] | None,
) -> types.CallToolResult | None:
    """Refuse any caller-supplied ``db_path`` argument over the MCP wire boundary."""
    if not isinstance(arguments, Mapping) or "db_path" not in arguments:
        return None
    action = str(arguments.get("action") or "")
    return make_result(
        tool=tool_name,
        action=action or "unknown",
        ok=False,
        error_code="invalid-input",
        summary="Custom database paths are not allowed.",
        essay_id=optional_str(arguments, "essay_id"),
    )
