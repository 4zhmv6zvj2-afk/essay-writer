"""Thin MCP transport and central confirmation middleware for essay-writer vNext."""

from __future__ import annotations

from typing import Any

_CONFIRM_MW_EXPORTS = frozenset(
    {
        "MODULE_DELETE_STAGED_ACTIONS",
        "ROLL_FORWARD_STAGED_ACTIONS",
        "ConfirmResolution",
        "ConfirmStatus",
        "delete_module_delete_action",
        "delete_roll_forward_action",
        "is_valid_tx_id",
        "load_module_delete_action",
        "load_roll_forward_action",
        "resolve_module_delete_action",
        "resolve_pending_action",
        "resolve_roll_forward_action",
        "stage_module_delete_action",
        "stage_pending_action",
        "stage_roll_forward_action",
    }
)

_ELICITATION_EXPORTS = frozenset(
    {
        "MIN_PROTOCOL_VERSION",
        "MRTR_CONFIRM_INPUT_KEY",
        "SUPPORTED_PROTOCOL_VERSIONS",
        "ElicitationOutcome",
        "attempt_form_elicitation",
        "build_confirmation_prompt",
        "build_elicitation_form_params",
        "build_elicitation_request",
        "build_mrtr_input_required",
        "extract_capabilities_mapping",
        "parse_elicitation_response",
        "supports_elicitation",
    }
)

_SERVER_VNEXT_EXPORTS = frozenset(
    {
        "ALL_WRITER_TOOL_NAMES",
        "ALL_WRITER_TOOL_SPECS",
        "REVIEWER_TOOL_NAMES",
        "REVIEWER_TOOL_SPECS",
        "WRITER_APP_TOOL_NAMES",
        "WRITER_APP_TOOL_SPECS",
        "WRITER_TOOL_NAMES",
        "WRITER_TOOL_SPECS",
        "build_vnext_reviewer_server",
        "build_vnext_writer_server",
        "dispatch_reviewer_tool",
        "dispatch_writer_tool",
        "dispatch_writer_tool_async",
        "run_vnext_reviewer_stdio",
        "run_vnext_writer_stdio",
        "sanitize_student_text",
        "vnext_instructions",
        "vnext_reviewer_instructions",
    }
)

_TRANSACTIONS_EXPORTS = frozenset(
    {
        "StagedTxKind",
        "execute_confirmed_payload",
        "resolve_staged_tx",
    }
)


def __getattr__(name: str) -> Any:
    if name in _CONFIRM_MW_EXPORTS:
        import essay_writer.mcp.confirm_mw as confirm_mw

        return getattr(confirm_mw, name)
    if name in _ELICITATION_EXPORTS:
        import essay_writer.mcp.elicitation as elicitation

        return getattr(elicitation, name)
    if name == "vnext_reviewer_rules":
        from essay_writer.mcp.schemas import vnext_reviewer_rules

        return vnext_reviewer_rules
    if name in _SERVER_VNEXT_EXPORTS:
        import essay_writer.mcp.server_vnext as server_vnext

        return getattr(server_vnext, name)
    if name in _TRANSACTIONS_EXPORTS:
        import essay_writer.mcp.transactions as transactions

        return getattr(transactions, name)
    if name == "module_delete_snapshot_sha256":
        from essay_writer.mcp.tx_snapshots import module_delete_snapshot_sha256

        return module_delete_snapshot_sha256
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ALL_WRITER_TOOL_NAMES",
    "ALL_WRITER_TOOL_SPECS",
    "MIN_PROTOCOL_VERSION",
    "MODULE_DELETE_STAGED_ACTIONS",
    "MRTR_CONFIRM_INPUT_KEY",
    "REVIEWER_TOOL_NAMES",
    "REVIEWER_TOOL_SPECS",
    "ROLL_FORWARD_STAGED_ACTIONS",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "WRITER_APP_TOOL_NAMES",
    "WRITER_APP_TOOL_SPECS",
    "WRITER_TOOL_NAMES",
    "WRITER_TOOL_SPECS",
    "ConfirmResolution",
    "ConfirmStatus",
    "ElicitationOutcome",
    "StagedTxKind",
    "attempt_form_elicitation",
    "build_confirmation_prompt",
    "build_elicitation_form_params",
    "build_elicitation_request",
    "build_mrtr_input_required",
    "build_vnext_reviewer_server",
    "build_vnext_writer_server",
    "delete_module_delete_action",
    "delete_roll_forward_action",
    "dispatch_reviewer_tool",
    "dispatch_writer_tool",
    "dispatch_writer_tool_async",
    "execute_confirmed_payload",
    "extract_capabilities_mapping",
    "is_valid_tx_id",
    "load_module_delete_action",
    "load_roll_forward_action",
    "module_delete_snapshot_sha256",
    "parse_elicitation_response",
    "resolve_module_delete_action",
    "resolve_pending_action",
    "resolve_roll_forward_action",
    "resolve_staged_tx",
    "run_vnext_reviewer_stdio",
    "run_vnext_writer_stdio",
    "sanitize_student_text",
    "stage_module_delete_action",
    "stage_pending_action",
    "stage_roll_forward_action",
    "supports_elicitation",
    "vnext_instructions",
    "vnext_reviewer_instructions",
    "vnext_reviewer_rules",
]
