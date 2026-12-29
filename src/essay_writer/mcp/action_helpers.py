"""Plain shared dispatch, argument, legacy-wrap, and staged-preview helpers for MCP tools."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from typing import Any

from mcp import types

from essay_writer.domain.ir import PendingAction
from essay_writer.mcp.camp_cite_autofetch import (
    preflight_tool_action_camp_cite,
    run_with_camp_cite_autofetch,
)
from essay_writer.mcp.common import (
    coerce_bool,
    error_result,
    legacy_next_step,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    version_archived_refusal,
)
from essay_writer.mcp.elicitation import build_confirmation_prompt, supports_elicitation


def optional_int(
    args: Mapping[str, Any],
    key: str,
    *,
    minimum: int = 1,
    maximum: int | None = None,
) -> int | None:
    """Extract an optional integer argument with strict bool rejection and bounds."""
    val = args.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, int) or val < minimum:
        kind = "positive" if minimum == 1 else "non-negative" if minimum == 0 else f">= {minimum}"
        raise ValueError(f"{key} must be a {kind} integer.")
    return min(val, maximum) if maximum is not None else val


def legacy_result(
    tool: str,
    action: str,
    result: Mapping[str, Any],
    *,
    ok_summary: str,
    err_summary: str,
    err_next_step: str,
    essay_id: str | None = None,
    error_code_fallback: str | None = None,
    data_key: str = "result",
    extra_data: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Wrap a ``{"ok": bool, ...}`` helper mapping in a standard ``CallToolResult``."""
    ok = result.get("ok") is True
    error_code = (
        None
        if ok or error_code_fallback is None
        else str(result.get("refused") or error_code_fallback)
    )
    data: dict[str, Any] = {data_key: result}
    if extra_data:
        data.update(extra_data)
    return make_result(
        tool=tool,
        action=action,
        ok=ok,
        error_code=error_code,
        summary=legacy_summary(result, ok_summary, err_summary),
        next_step=legacy_next_step(result, err_next_step),
        essay_id=essay_id,
        data=data,
    )


def wants_stage_preview(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    include_elicitation: bool = False,
) -> bool:
    """Return True when a mutating action should stage a confirmation preview."""
    return (
        coerce_bool(args.get("stage_preview"), default=False)
        or optional_str(args, "step") == "preview"
        or (include_elicitation and supports_elicitation(client_capabilities))
    )


def staged_preview_result(
    pending: PendingAction,
    *,
    tool: str,
    action: str,
    summary: str,
    essay_id: str | None,
    client_capabilities: Mapping[str, Any] | None,
    phase: str | None = None,
    ui_language: str | None = None,
    extra_data: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Build a staged preview ``CallToolResult`` with confirmation prompt metadata."""
    prompt = build_confirmation_prompt(pending, client_capabilities, ui_language=ui_language)
    data: dict[str, Any] = {
        "staged": True,
        "tx_id": pending.tx_id,
        "confirmation": prompt,
    }
    if extra_data:
        data.update(extra_data)
    return make_result(
        tool=tool,
        action=action,
        ok=True,
        summary=summary,
        essay_id=essay_id,
        phase=phase,
        data=data,
    )


def dispatch_tool_action[CtxT](
    tool: str,
    args: Mapping[str, Any],
    handlers: Mapping[str, Callable[[CtxT], types.CallToolResult]],
    build_context: Callable[[str, str | None], CtxT],
    *,
    unknown_action_summary: str | Callable[[str], str],
    require_essay_id: bool = False,
    archived_actions: Collection[str] = (),
    action_label: str | None = None,
    unknown_action_essay_id: bool = True,
) -> types.CallToolResult:
    """Validate ``action``, enforce archive guards, and dispatch to the matching handler."""
    action = require_str(args, "action", action_label)
    essay_id = (
        require_str(args, "essay_id", "an essay ID")
        if require_essay_id
        else optional_str(args, "essay_id")
    )
    if action in archived_actions:
        archived_refused = version_archived_refusal(tool, action, essay_id, args)
        if archived_refused is not None:
            return archived_refused
    handler = handlers.get(action)
    if handler is None:
        summary = (
            unknown_action_summary(action)
            if callable(unknown_action_summary)
            else unknown_action_summary
        )
        return error_result(
            tool,
            action,
            "unknown-action",
            summary,
            essay_id=essay_id if unknown_action_essay_id else None,
        )

    def _run() -> types.CallToolResult:
        preflight_tool_action_camp_cite(tool, action, essay_id, args)
        return handler(build_context(action, essay_id))

    return run_with_camp_cite_autofetch(
        tool,
        action,
        _run,
        essay_id=essay_id,
    )
