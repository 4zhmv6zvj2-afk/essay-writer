"""Thin MCP transport adapters for the app-only Draft tab companion tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.engine.ui_access import UiActionError
from essay_writer.engine.ui_draft import (
    edit_draft_sentence,
    load_draft_state,
)
from essay_writer.engine.ui_draft_free_edit import save_draft_section_free_edit
from essay_writer.mcp.camp_cite_autofetch import (
    preflight_camp_cite_cli_for_essay_id,
    run_with_camp_cite_autofetch,
)
from essay_writer.mcp.common import error_result, make_result
from essay_writer.mcp.tool_ui_common import (
    invalid_essay_id_result,
    parse_optional_essay_id_arg,
    ui_action_error_result,
)


def _draft_state_result(
    tool: str,
    action: str,
    state: Any,
    *,
    extra_data: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    data = dict(state.payload_dict)
    data["draft_version"] = state.payload.ir_sha256
    if extra_data:
        data.update(extra_data)
    return make_result(
        tool=tool,
        action=action,
        ok=True,
        summary=state.summary,
        essay_id=state.active_essay_id,
        phase=state.phase or None,
        data=data,
    )


def handle_ui_draft_state(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only read-only ``essay_ui_draft_state`` requests."""
    raw_essay_id, err = parse_optional_essay_id_arg(
        args, tool="essay_ui_draft_state", action="load"
    )
    if err is not None:
        return err

    raw_section_id: str | None = None
    if "section_id" in args and args["section_id"] is not None:
        val = args["section_id"]
        if not isinstance(val, str):
            return error_result(
                "essay_ui_draft_state",
                "load",
                "invalid-input",
                "Section ID must be plain text.",
                next_step="Refresh the Draft tab and try again.",
            )
        raw_section_id = val

    raw_flagged = args.get("flagged_only", False)
    if not isinstance(raw_flagged, bool):
        return error_result(
            "essay_ui_draft_state",
            "load",
            "invalid-input",
            "The flagged filter must be true or false.",
            next_step="Refresh the Draft tab and try again.",
        )

    raw_query = args.get("query", "")
    if raw_query is None:
        raw_query = ""
    if not isinstance(raw_query, str):
        return error_result(
            "essay_ui_draft_state",
            "load",
            "invalid-input",
            "Search text must be plain text.",
            next_step="Clear the search box and try again.",
        )

    def _load() -> types.CallToolResult:
        try:
            state = load_draft_state(
                essay_id=raw_essay_id,
                section_id=raw_section_id,
                flagged_only=raw_flagged,
                query=raw_query,
            )
        except UiActionError as exc:
            return ui_action_error_result("essay_ui_draft_state", "load", exc)
        except ValueError:
            return invalid_essay_id_result("essay_ui_draft_state", "load")
        return _draft_state_result("essay_ui_draft_state", "load", state)

    return run_with_camp_cite_autofetch(
        "essay_ui_draft_state",
        "load",
        _load,
        essay_id=raw_essay_id,
    )


def _resolve_expected_sha(args: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Validate ``expected_ir_sha256`` / ``expected_version`` aliases strictly.

    Returns ``(expected_sha, error_message)``.
    """
    present: list[str] = []
    for key in ("expected_ir_sha256", "expected_version"):
        if key not in args:
            continue
        raw = args[key]
        if not isinstance(raw, str) or not raw.strip():
            return None, "The draft version token was missing or invalid."
        present.append(raw.strip().lower())
    if not present:
        return None, "The draft version token is required."
    if len(present) == 2 and present[0] != present[1]:
        return None, "Conflicting draft version tokens were provided."
    return present[0], None


def handle_ui_draft_edit_sentence(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_draft_edit_sentence`` requests."""
    essay_id = args.get("essay_id")
    section_id = args.get("section_id")
    sentence_id = args.get("sentence_id")
    text = args.get("text")

    if not isinstance(essay_id, str) or not essay_id.strip():
        return invalid_essay_id_result("essay_ui_draft_edit_sentence", "edit_sentence")
    if not isinstance(section_id, str) or not isinstance(sentence_id, str):
        return error_result(
            "essay_ui_draft_edit_sentence",
            "edit_sentence",
            "invalid-input",
            "Choose a valid section and sentence to edit.",
            next_step="Refresh the Draft tab and select a sentence again.",
        )
    expected_sha, sha_error = _resolve_expected_sha(args)
    if sha_error is not None or expected_sha is None:
        return error_result(
            "essay_ui_draft_edit_sentence",
            "edit_sentence",
            "invalid-input",
            sha_error or "The draft version token is required.",
            next_step="Refresh the Draft tab and try saving again.",
        )
    if not isinstance(text, str):
        return error_result(
            "essay_ui_draft_edit_sentence",
            "edit_sentence",
            "invalid-input",
            "Sentence text must be plain text.",
            next_step="Refresh the Draft tab and try saving again.",
        )

    def _edit() -> types.CallToolResult:
        preflight_camp_cite_cli_for_essay_id(essay_id)
        try:
            state = edit_draft_sentence(
                essay_id=essay_id,
                section_id=section_id,
                sentence_id=sentence_id,
                expected_ir_sha256=expected_sha,
                text=text,
            )
        except UiActionError as exc:
            return ui_action_error_result("essay_ui_draft_edit_sentence", "edit_sentence", exc)
        return _draft_state_result("essay_ui_draft_edit_sentence", "edit_sentence", state)

    return run_with_camp_cite_autofetch(
        "essay_ui_draft_edit_sentence",
        "edit_sentence",
        _edit,
        essay_id=essay_id,
    )


def handle_ui_draft_save_section(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_draft_save_section`` requests."""
    essay_id = args.get("essay_id")
    section_id = args.get("section_id")
    expected_ir_sha256 = args.get("expected_ir_sha256")
    markdown = args.get("markdown")

    if not isinstance(essay_id, str) or not essay_id.strip():
        return invalid_essay_id_result("essay_ui_draft_save_section", "save_section")
    if not isinstance(section_id, str) or not section_id.strip():
        return error_result(
            "essay_ui_draft_save_section",
            "save_section",
            "invalid-input",
            "Choose a valid section to edit.",
            next_step="Refresh the Draft tab and select a section again.",
        )
    if not isinstance(expected_ir_sha256, str) or not expected_ir_sha256.strip():
        return error_result(
            "essay_ui_draft_save_section",
            "save_section",
            "invalid-input",
            "The draft version token was missing or invalid.",
            next_step="Refresh the Draft tab and try saving again.",
        )
    if not isinstance(markdown, str):
        return error_result(
            "essay_ui_draft_save_section",
            "save_section",
            "invalid-input",
            "Section prose must be plain text.",
            next_step="Enter the updated section prose and try saving again.",
        )

    def _save() -> types.CallToolResult:
        preflight_camp_cite_cli_for_essay_id(essay_id)
        try:
            state = save_draft_section_free_edit(
                essay_id=essay_id,
                section_id=section_id,
                expected_ir_sha256=expected_ir_sha256.strip().lower(),
                markdown=markdown,
            )
        except UiActionError as exc:
            return ui_action_error_result("essay_ui_draft_save_section", "save_section", exc)
        return _draft_state_result(
            "essay_ui_draft_save_section",
            "save_section",
            state,
            extra_data={"gate_warnings": list(state.gate_warnings)},
        )

    return run_with_camp_cite_autofetch(
        "essay_ui_draft_save_section",
        "save_section",
        _save,
        essay_id=essay_id,
    )
