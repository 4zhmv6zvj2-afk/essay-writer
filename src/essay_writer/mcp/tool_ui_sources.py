"""Thin MCP transport adapters for the app-only Sources & Citations companion tools."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types

from essay_writer.engine.ui_access import UiActionError, has_forbidden_single_line_chars
from essay_writer.engine.ui_sources import load_sources_view_state
from essay_writer.engine.ui_sources_casing import (
    set_source_manual_citation,
    set_source_title_casing,
)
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


def handle_ui_source_set_title_casing(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_source_set_title_casing`` requests."""
    tool = "essay_ui_source_set_title_casing"
    action = "set_title_casing"
    essay_id = args.get("essay_id")
    source_id = args.get("source_id")
    title_casing = args.get("title_casing")
    if (
        not isinstance(essay_id, str)
        or not essay_id.strip()
        or has_forbidden_single_line_chars(essay_id)
    ):
        return invalid_essay_id_result(tool, action)
    if not isinstance(source_id, str) or not source_id.strip():
        return error_result(
            tool,
            action,
            "invalid-input",
            "Use a valid source ID such as S1.",
            next_step="Refresh the Sources tab and select a valid source.",
        )
    if not isinstance(title_casing, str) or not title_casing.strip():
        return error_result(
            tool,
            action,
            "invalid-input",
            "Choose 'raw', 'sentence', or 'title' for title casing.",
            next_step="Select a supported title casing mode and try again.",
        )

    try:
        updated_id = set_source_title_casing(
            essay_id=essay_id,
            source_id=source_id,
            title_casing=title_casing,
        )
    except UiActionError as exc:
        return ui_action_error_result(tool, action, exc)

    clean_sid = source_id.strip()
    clean_casing = title_casing.strip()

    def _refresh() -> types.CallToolResult:
        preflight_camp_cite_cli_for_essay_id(updated_id)
        try:
            state = load_sources_view_state(essay_id=updated_id)
        except UiActionError as exc:
            return ui_action_error_result(tool, action, exc)
        return make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=state.summary,
            essay_id=state.active_essay_id,
            phase=state.phase or None,
            data=state.payload_dict,
        )

    refreshed = run_with_camp_cite_autofetch(
        tool,
        action,
        _refresh,
        essay_id=updated_id,
    )
    sc = refreshed.structured_content
    if refreshed.is_error and isinstance(sc, Mapping):
        if sc.get("error_code") == "camp-cite-cli-unavailable":
            raw_data = sc.get("data")
            extra_data = dict(raw_data) if isinstance(raw_data, Mapping) else {}
            extra_data.update(
                {
                    "saved": True,
                    "source_id": clean_sid,
                    "title_casing": clean_casing,
                }
            )
            raw_next = sc.get("next_step")
            return error_result(
                tool,
                action,
                "camp-cite-cli-unavailable",
                (
                    f"Saved title casing for {clean_sid} as '{clean_casing}', but references "
                    "could not be re-rendered yet because the verified citation engine "
                    "(camp-cite-cli) is not available on this computer right now."
                ),
                next_step=raw_next if isinstance(raw_next, str) else None,
                essay_id=updated_id,
                data=extra_data,
            )
    return refreshed


def handle_ui_source_set_manual_citation(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_source_set_manual_citation`` requests."""
    tool = "essay_ui_source_set_manual_citation"
    action = "set_manual_citation"
    essay_id = args.get("essay_id")
    source_id = args.get("source_id")
    if (
        not isinstance(essay_id, str)
        or not essay_id.strip()
        or has_forbidden_single_line_chars(essay_id)
    ):
        return invalid_essay_id_result(tool, action)
    if not isinstance(source_id, str) or not source_id.strip():
        return error_result(
            tool,
            action,
            "invalid-input",
            "Use a valid source ID such as S1.",
            next_step="Refresh the Sources tab and select a valid source.",
        )

    in_text = args.get("in_text", "")
    reference_text = args.get("reference_text", "")
    clear = args.get("clear", False)
    clean_eid = essay_id.strip()

    def _run() -> types.CallToolResult:
        preflight_camp_cite_cli_for_essay_id(clean_eid)
        try:
            updated_id = set_source_manual_citation(
                essay_id=essay_id,
                source_id=source_id,
                in_text=in_text,
                reference_text=reference_text,
                clear=clear,
            )
            state = load_sources_view_state(essay_id=updated_id)
        except UiActionError as exc:
            return ui_action_error_result(tool, action, exc)
        return make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=state.summary,
            essay_id=state.active_essay_id,
            phase=state.phase or None,
            data=state.payload_dict,
        )

    return run_with_camp_cite_autofetch(
        tool,
        action,
        _run,
        essay_id=clean_eid,
    )


def dispatch_ui_sources_tool(
    name: str,
    args: Mapping[str, Any],
) -> types.CallToolResult | None:
    """Dispatch app-only Sources & Citations tools, returning ``None`` for other tool names."""
    if name == "essay_ui_sources_state":
        return handle_ui_sources_state(args)
    if name == "essay_ui_source_set_title_casing":
        return handle_ui_source_set_title_casing(args)
    if name == "essay_ui_source_set_manual_citation":
        return handle_ui_source_set_manual_citation(args)
    return None
