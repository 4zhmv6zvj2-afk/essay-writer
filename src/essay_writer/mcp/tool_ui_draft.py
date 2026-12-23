"""Thin MCP transport adapters for the app-only Draft tab companion tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.engine.ui_draft import (
    DraftActionError,
    edit_draft_sentence,
    load_draft_state,
)
from essay_writer.engine.ui_draft_free_edit import save_draft_section_free_edit
from essay_writer.mcp.common import make_result

_INVALID_ESSAY_ID_MSG = "Use a valid essay ID such as URB7010-1."
_INVALID_ESSAY_ID_NEXT = "Choose a valid essay project ID such as URB7010-1 and try again."


def handle_ui_draft_state(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only read-only ``essay_ui_draft_state`` requests."""
    raw_essay_id: str | None = None
    if "essay_id" in args and args["essay_id"] is not None:
        val = args["essay_id"]
        if not isinstance(val, str):
            return make_result(
                tool="essay_ui_draft_state",
                action="load",
                ok=False,
                error_code="invalid-input",
                summary=_INVALID_ESSAY_ID_MSG,
                next_step=_INVALID_ESSAY_ID_NEXT,
                essay_id=None,
            )
        raw_essay_id = val

    raw_section_id: str | None = None
    if "section_id" in args and args["section_id"] is not None:
        val = args["section_id"]
        if not isinstance(val, str):
            return make_result(
                tool="essay_ui_draft_state",
                action="load",
                ok=False,
                error_code="invalid-input",
                summary="Section ID must be plain text.",
                next_step="Refresh the Draft tab and try again.",
                essay_id=None,
            )
        raw_section_id = val

    raw_flagged = args.get("flagged_only", False)
    if not isinstance(raw_flagged, bool):
        return make_result(
            tool="essay_ui_draft_state",
            action="load",
            ok=False,
            error_code="invalid-input",
            summary="The flagged filter must be true or false.",
            next_step="Refresh the Draft tab and try again.",
            essay_id=None,
        )

    raw_query = args.get("query", "")
    if raw_query is None:
        raw_query = ""
    if not isinstance(raw_query, str):
        return make_result(
            tool="essay_ui_draft_state",
            action="load",
            ok=False,
            error_code="invalid-input",
            summary="Search text must be plain text.",
            next_step="Clear the search box and try again.",
            essay_id=None,
        )

    try:
        state = load_draft_state(
            essay_id=raw_essay_id,
            section_id=raw_section_id,
            flagged_only=raw_flagged,
            query=raw_query,
        )
    except DraftActionError as exc:
        return make_result(
            tool="essay_ui_draft_state",
            action="load",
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
            tool="essay_ui_draft_state",
            action="load",
            ok=False,
            error_code="invalid-input",
            summary=_INVALID_ESSAY_ID_MSG,
            next_step=_INVALID_ESSAY_ID_NEXT,
            essay_id=None,
        )

    data = dict(state.payload_dict)
    data["draft_version"] = state.payload.ir_sha256
    return make_result(
        tool="essay_ui_draft_state",
        action="load",
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=data,
    )


def _resolve_expected_sha(args: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Validate ``expected_ir_sha256`` / ``expected_version`` aliases strictly.

    Returns ``(expected_sha, error_message)``.
    """
    has_canonical = "expected_ir_sha256" in args
    has_alias = "expected_version" in args
    if not has_canonical and not has_alias:
        return None, "The draft version token is required."

    canonical_val: str | None = None
    alias_val: str | None = None
    if has_canonical:
        raw = args["expected_ir_sha256"]
        if not isinstance(raw, str) or not raw.strip():
            return None, "The draft version token was missing or invalid."
        canonical_val = raw.strip().lower()
    if has_alias:
        raw = args["expected_version"]
        if not isinstance(raw, str) or not raw.strip():
            return None, "The draft version token was missing or invalid."
        alias_val = raw.strip().lower()

    if canonical_val is not None and alias_val is not None and canonical_val != alias_val:
        return None, "Conflicting draft version tokens were provided."
    return canonical_val if canonical_val is not None else alias_val, None


def handle_ui_draft_edit_sentence(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_draft_edit_sentence`` requests."""
    essay_id = args.get("essay_id")
    section_id = args.get("section_id")
    sentence_id = args.get("sentence_id")
    text = args.get("text")

    if not isinstance(essay_id, str) or not essay_id.strip():
        return make_result(
            tool="essay_ui_draft_edit_sentence",
            action="edit_sentence",
            ok=False,
            error_code="invalid-input",
            summary=_INVALID_ESSAY_ID_MSG,
            next_step=_INVALID_ESSAY_ID_NEXT,
            essay_id=None,
        )
    if not isinstance(section_id, str) or not isinstance(sentence_id, str):
        return make_result(
            tool="essay_ui_draft_edit_sentence",
            action="edit_sentence",
            ok=False,
            error_code="invalid-input",
            summary="Choose a valid section and sentence to edit.",
            next_step="Refresh the Draft tab and select a sentence again.",
            essay_id=None,
        )
    expected_sha, sha_error = _resolve_expected_sha(args)
    if sha_error is not None or expected_sha is None:
        return make_result(
            tool="essay_ui_draft_edit_sentence",
            action="edit_sentence",
            ok=False,
            error_code="invalid-input",
            summary=sha_error or "The draft version token is required.",
            next_step="Refresh the Draft tab and try saving again.",
            essay_id=None,
        )
    if not isinstance(text, str):
        return make_result(
            tool="essay_ui_draft_edit_sentence",
            action="edit_sentence",
            ok=False,
            error_code="invalid-input",
            summary="Sentence text must be plain text.",
            next_step="Refresh the Draft tab and try saving again.",
            essay_id=None,
        )

    try:
        state = edit_draft_sentence(
            essay_id=essay_id,
            section_id=section_id,
            sentence_id=sentence_id,
            expected_ir_sha256=expected_sha,
            text=text,
        )
    except DraftActionError as exc:
        return make_result(
            tool="essay_ui_draft_edit_sentence",
            action="edit_sentence",
            ok=False,
            error_code=exc.code,
            summary=exc.message,
            next_step=exc.next_step,
            essay_id=exc.essay_id,
            phase=exc.phase,
            data=exc.data,
        )

    data = dict(state.payload_dict)
    data["draft_version"] = state.payload.ir_sha256
    return make_result(
        tool="essay_ui_draft_edit_sentence",
        action="edit_sentence",
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=data,
    )


def handle_ui_draft_save_section(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_draft_save_section`` requests."""
    essay_id = args.get("essay_id")
    section_id = args.get("section_id")
    expected_ir_sha256 = args.get("expected_ir_sha256")
    markdown = args.get("markdown")

    if not isinstance(essay_id, str) or not essay_id.strip():
        return make_result(
            tool="essay_ui_draft_save_section",
            action="save_section",
            ok=False,
            error_code="invalid-input",
            summary=_INVALID_ESSAY_ID_MSG,
            next_step=_INVALID_ESSAY_ID_NEXT,
            essay_id=None,
        )
    if not isinstance(section_id, str) or not section_id.strip():
        return make_result(
            tool="essay_ui_draft_save_section",
            action="save_section",
            ok=False,
            error_code="invalid-input",
            summary="Choose a valid section to edit.",
            next_step="Refresh the Draft tab and select a section again.",
            essay_id=None,
        )
    if not isinstance(expected_ir_sha256, str) or not expected_ir_sha256.strip():
        return make_result(
            tool="essay_ui_draft_save_section",
            action="save_section",
            ok=False,
            error_code="invalid-input",
            summary="The draft version token was missing or invalid.",
            next_step="Refresh the Draft tab and try saving again.",
            essay_id=None,
        )
    if not isinstance(markdown, str):
        return make_result(
            tool="essay_ui_draft_save_section",
            action="save_section",
            ok=False,
            error_code="invalid-input",
            summary="Section prose must be plain text.",
            next_step="Enter the updated section prose and try saving again.",
            essay_id=None,
        )

    try:
        state = save_draft_section_free_edit(
            essay_id=essay_id,
            section_id=section_id,
            expected_ir_sha256=expected_ir_sha256.strip().lower(),
            markdown=markdown,
        )
    except DraftActionError as exc:
        return make_result(
            tool="essay_ui_draft_save_section",
            action="save_section",
            ok=False,
            error_code=exc.code,
            summary=exc.message,
            next_step=exc.next_step,
            essay_id=exc.essay_id,
            phase=exc.phase,
            data=exc.data,
        )

    data = dict(state.payload_dict)
    data["draft_version"] = state.payload.ir_sha256
    data["gate_warnings"] = list(state.gate_warnings)
    return make_result(
        tool="essay_ui_draft_save_section",
        action="save_section",
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=data,
    )
