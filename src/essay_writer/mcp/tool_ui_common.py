"""Shared MCP result helpers for app-only Companion UI tool adapters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from essay_writer.engine.ui_access import UiActionError
from essay_writer.mcp.common import make_result

INVALID_ESSAY_ID_MSG: Final[str] = "Use a valid essay ID such as URB7010-1."
INVALID_ESSAY_ID_NEXT: Final[str] = (
    "Choose a valid essay project ID such as URB7010-1 and try again."
)


def invalid_essay_id_result(
    tool: str,
    action: str,
    *,
    next_step: str = INVALID_ESSAY_ID_NEXT,
) -> types.CallToolResult:
    """Return a uniform ``invalid-input`` MCP result for bad or missing essay IDs."""
    return make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code="invalid-input",
        summary=INVALID_ESSAY_ID_MSG,
        next_step=next_step,
        essay_id=None,
    )


def ui_action_error_result(
    tool: str,
    action: str,
    exc: UiActionError,
    *,
    fallback_essay_id: str | None = None,
) -> types.CallToolResult:
    """Translate a ``UiActionError`` (or subclass) into a structured MCP failure result."""
    return make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code=exc.code,
        summary=exc.message,
        next_step=exc.next_step or None,
        essay_id=exc.essay_id or fallback_essay_id,
        phase=exc.phase,
        data=exc.data,
    )


def parse_optional_essay_id_arg(
    args: Mapping[str, Any],
    *,
    tool: str,
    action: str,
) -> tuple[str | None, types.CallToolResult | None]:
    """Validate an optional ``essay_id`` argument, returning ``(raw_id, error_result)``."""
    if "essay_id" not in args or args["essay_id"] is None:
        return None, None
    raw_arg = args["essay_id"]
    if not isinstance(raw_arg, str):
        return None, invalid_essay_id_result(tool, action)
    return raw_arg, None
