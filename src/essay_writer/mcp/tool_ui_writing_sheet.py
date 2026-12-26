"""Thin MCP transport adapter for the app-only Writing Sheet companion tool."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.engine.ui_access import UiActionError
from essay_writer.engine.ui_writing_sheet import (
    load_writing_sheet_state,
    save_writing_sheet_notes,
    skip_writing_sheet,
    validate_skip_writing_sheet,
)
from essay_writer.mcp.common import error_result, make_result
from essay_writer.mcp.draft_writing_sheet import stage_writing_sheet_skip
from essay_writer.mcp.elicitation import supports_elicitation
from essay_writer.mcp.tool_ui_common import (
    invalid_essay_id_result,
    parse_optional_essay_id_arg,
    ui_action_error_result,
)

_VALID_ACTIONS = frozenset({"load", "save", "autosave", "skip"})


def handle_ui_writing_sheet(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Handle ``essay_ui_writing_sheet`` load, save, autosave, and skip actions."""
    raw_action = args.get("action")
    if not isinstance(raw_action, str) or raw_action not in _VALID_ACTIONS:
        return error_result(
            "essay_ui_writing_sheet",
            str(raw_action or "unknown"),
            "invalid-input",
            "Choose a valid Writing Sheet action: load, save, autosave, or skip.",
            next_step="Refresh the Writing Sheet tab and try again.",
        )
    action = raw_action

    raw_essay_id, err = parse_optional_essay_id_arg(
        args, tool="essay_ui_writing_sheet", action=action
    )
    if err is not None:
        return err

    try:
        if action == "load":
            state = load_writing_sheet_state(essay_id=raw_essay_id)
        elif action in {"save", "autosave"}:
            if not raw_essay_id:
                return invalid_essay_id_result("essay_ui_writing_sheet", action)
            raw_notes = args.get("notes")
            if isinstance(raw_notes, (str, bytes)) or not isinstance(raw_notes, Sequence):
                return error_result(
                    "essay_ui_writing_sheet",
                    action,
                    "invalid-input",
                    "Writing sheet notes must be a list of section notes.",
                    next_step="Try saving your notes again.",
                    essay_id=raw_essay_id,
                )
            state = save_writing_sheet_notes(
                essay_id=raw_essay_id,
                notes=raw_notes,
                autosave=(action == "autosave"),
            )
        else:
            if not raw_essay_id:
                return invalid_essay_id_result("essay_ui_writing_sheet", action)
            raw_reason = args.get("reason", "")
            if raw_reason is None:
                raw_reason = ""
            if not isinstance(raw_reason, str):
                return error_result(
                    "essay_ui_writing_sheet",
                    action,
                    "invalid-input",
                    "Skip reason must be plain text.",
                    next_step="Try skipping again.",
                    essay_id=raw_essay_id,
                )
            if supports_elicitation(client_capabilities):
                cleaned_id, store, phase, clean_reason = validate_skip_writing_sheet(
                    essay_id=raw_essay_id,
                    reason=raw_reason,
                )
                return stage_writing_sheet_skip(
                    store,
                    tool="essay_ui_writing_sheet",
                    action=action,
                    seq_id=cleaned_id,
                    plan_sha256=store.current_plan_sha256(),
                    reason=clean_reason,
                    phase=phase or None,
                    client_capabilities=client_capabilities,
                )
            state = skip_writing_sheet(essay_id=raw_essay_id, reason=raw_reason)
    except UiActionError as exc:
        return ui_action_error_result("essay_ui_writing_sheet", action, exc)
    except ValueError:
        return invalid_essay_id_result("essay_ui_writing_sheet", action)

    return make_result(
        tool="essay_ui_writing_sheet",
        action=action,
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=state.payload_dict,
    )
