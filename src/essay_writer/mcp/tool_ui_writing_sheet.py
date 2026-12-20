"""Thin MCP transport adapter for the app-only Writing Sheet companion tool."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.engine.ui_writing_sheet import (
    WritingSheetActionError,
    load_writing_sheet_state,
    save_writing_sheet_notes,
    skip_writing_sheet,
    validate_skip_writing_sheet,
)
from essay_writer.mcp.common import make_result
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    stage_pending_action,
    supports_elicitation,
)

_VALID_ACTIONS = frozenset({"load", "save", "autosave", "skip"})
_INVALID_ESSAY_ID_MSG = "Use a valid essay ID such as URB7010-1."
_INVALID_ESSAY_ID_NEXT = "Choose a valid essay project ID such as URB7010-1 and try again."


def handle_ui_writing_sheet(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Handle ``essay_ui_writing_sheet`` load, save, autosave, and skip actions."""
    raw_action = args.get("action")
    if not isinstance(raw_action, str) or raw_action not in _VALID_ACTIONS:
        return make_result(
            tool="essay_ui_writing_sheet",
            action=str(raw_action or "unknown"),
            ok=False,
            error_code="invalid-input",
            summary="Choose a valid Writing Sheet action: load, save, autosave, or skip.",
            next_step="Refresh the Writing Sheet tab and try again.",
            essay_id=None,
        )
    action = raw_action

    raw_essay_id: str | None = None
    if "essay_id" in args and args["essay_id"] is not None:
        raw_arg = args["essay_id"]
        if not isinstance(raw_arg, str):
            return make_result(
                tool="essay_ui_writing_sheet",
                action=action,
                ok=False,
                error_code="invalid-input",
                summary=_INVALID_ESSAY_ID_MSG,
                next_step=_INVALID_ESSAY_ID_NEXT,
                essay_id=None,
            )
        raw_essay_id = raw_arg

    try:
        if action == "load":
            state = load_writing_sheet_state(essay_id=raw_essay_id)
        elif action in {"save", "autosave"}:
            if not raw_essay_id:
                return make_result(
                    tool="essay_ui_writing_sheet",
                    action=action,
                    ok=False,
                    error_code="invalid-input",
                    summary=_INVALID_ESSAY_ID_MSG,
                    next_step=_INVALID_ESSAY_ID_NEXT,
                    essay_id=None,
                )
            raw_notes = args.get("notes")
            if isinstance(raw_notes, (str, bytes)) or not isinstance(raw_notes, Sequence):
                return make_result(
                    tool="essay_ui_writing_sheet",
                    action=action,
                    ok=False,
                    error_code="invalid-input",
                    summary="Writing sheet notes must be a list of section notes.",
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
                return make_result(
                    tool="essay_ui_writing_sheet",
                    action=action,
                    ok=False,
                    error_code="invalid-input",
                    summary=_INVALID_ESSAY_ID_MSG,
                    next_step=_INVALID_ESSAY_ID_NEXT,
                    essay_id=None,
                )
            raw_reason = args.get("reason", "")
            if raw_reason is None:
                raw_reason = ""
            if not isinstance(raw_reason, str):
                return make_result(
                    tool="essay_ui_writing_sheet",
                    action=action,
                    ok=False,
                    error_code="invalid-input",
                    summary="Skip reason must be plain text.",
                    next_step="Try skipping again.",
                    essay_id=raw_essay_id,
                )
            if supports_elicitation(client_capabilities):
                cleaned_id, store, phase, clean_reason = validate_skip_writing_sheet(
                    essay_id=raw_essay_id,
                    reason=raw_reason,
                )
                preview_lines = [
                    "You can skip the short Micro Writing Sheet and start drafting right away.",
                    "Plain academic style checks stay active automatically even when you skip.",
                ]
                if clean_reason:
                    preview_lines.append(f"Reason: {clean_reason}")
                pending = stage_pending_action(
                    store,
                    action="writing_sheet_skip",
                    summary=f"Skip the Micro Writing Sheet for {cleaned_id} and start drafting",
                    diff_preview="\n".join(preview_lines),
                    payload={"kind": "writing_sheet_skip", "reason": clean_reason},
                )
                prompt = build_confirmation_prompt(pending, client_capabilities)
                return make_result(
                    tool="essay_ui_writing_sheet",
                    action=action,
                    ok=True,
                    summary=(
                        f"Ready to skip the Micro Writing Sheet for {cleaned_id} and unlock drafting. "
                        "Confirm to start drafting now, or cancel to fill out the writing sheet first."
                    ),
                    essay_id=cleaned_id,
                    phase=phase or None,
                    data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
                )
            state = skip_writing_sheet(essay_id=raw_essay_id, reason=raw_reason)
    except WritingSheetActionError as exc:
        return make_result(
            tool="essay_ui_writing_sheet",
            action=action,
            ok=False,
            error_code=exc.code,
            summary=exc.message,
            next_step=exc.next_step,
            essay_id=exc.essay_id,
            phase=exc.phase,
            data=exc.data,
        )
    except ValueError:
        return make_result(
            tool="essay_ui_writing_sheet",
            action=action,
            ok=False,
            error_code="invalid-input",
            summary=_INVALID_ESSAY_ID_MSG,
            next_step=_INVALID_ESSAY_ID_NEXT,
            essay_id=None,
        )

    return make_result(
        tool="essay_ui_writing_sheet",
        action=action,
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=state.payload_dict,
    )
