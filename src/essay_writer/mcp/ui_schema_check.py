"""Runtime JSON Schema checks for app-only ``essay_ui_*`` MCP tools."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from essay_writer.mcp.tool_ui_common import INVALID_ESSAY_ID_MSG

_MAX_LISTED_UNKNOWN_KEYS = 10


def format_unexpected_keys(unknown: Sequence[str]) -> str:
    """Format sorted unexpected key names with a fixed display cap."""
    shown = ", ".join(unknown[:_MAX_LISTED_UNKNOWN_KEYS])
    extra = len(unknown) - _MAX_LISTED_UNKNOWN_KEYS
    return f"{shown} (+{extra} more)" if extra > 0 else shown


def _matches_json_type(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "array":
        return isinstance(value, (list, tuple))
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "null":
        return value is None
    return True


def _validate_str_constraints(value: str, schema: Mapping[str, Any], label: str) -> str | None:
    min_len = schema.get("minLength")
    if isinstance(min_len, int) and len(value) < min_len:
        return INVALID_ESSAY_ID_MSG if label == "essay_id" else f"Parameter '{label}' is too short."
    max_len = schema.get("maxLength")
    if isinstance(max_len, int) and len(value) > max_len:
        return INVALID_ESSAY_ID_MSG if label == "essay_id" else f"Parameter '{label}' is too long."
    pattern = schema.get("pattern")
    if isinstance(pattern, str) and re.fullmatch(pattern, value) is None:
        return (
            INVALID_ESSAY_ID_MSG
            if label == "essay_id"
            else f"Parameter '{label}' has an invalid format."
        )
    return None


def _validate_scalar_schema(value: Any, schema: Mapping[str, Any], label: str) -> str | None:
    expected_type = schema.get("type")
    type_ok = True
    if isinstance(expected_type, str):
        type_ok = _matches_json_type(value, expected_type)
    elif isinstance(expected_type, list):
        type_ok = any(isinstance(t, str) and _matches_json_type(value, t) for t in expected_type)
    if not type_ok:
        return (
            INVALID_ESSAY_ID_MSG
            if label == "essay_id"
            else f"Parameter '{label}' has an invalid type."
        )
    enum_vals = schema.get("enum")
    if isinstance(enum_vals, list) and value not in enum_vals:
        return f"Parameter '{label}' must be one of the allowed values."
    if isinstance(value, str):
        return _validate_str_constraints(value, schema, label)
    return None


def _validate_ui_mapping(
    value: Mapping[str, Any],
    schema: Mapping[str, Any],
    label: str,
    ignore_keys: frozenset[str],
) -> str | None:
    props = schema.get("properties")
    props_map = props if isinstance(props, Mapping) else {}
    required = schema.get("required")
    required_set = set(required) if isinstance(required, list) else set()
    for req_key in sorted(required_set):
        if req_key not in value:
            return f"Missing required parameter '{req_key}'."
    if schema.get("additionalProperties") is False:
        unknown = sorted(str(k) for k in value if k not in props_map and k not in ignore_keys)
        if unknown:
            return f"Unexpected parameter(s): {format_unexpected_keys(unknown)}."
    for key, item_val in value.items():
        if key in ignore_keys or key not in props_map:
            continue
        sub_schema = props_map[key]
        if isinstance(sub_schema, Mapping):
            child_label = f"{label}.{key}" if label else str(key)
            child_err = validate_ui_schema_node(item_val, sub_schema, child_label)
            if child_err is not None:
                return child_err
    return None


def _validate_ui_array(
    value: Sequence[Any],
    schema: Mapping[str, Any],
    label: str,
) -> str | None:
    max_items = schema.get("maxItems")
    if isinstance(max_items, int) and len(value) > max_items:
        return f"Parameter '{label}' has too many items."
    item_schema = schema.get("items")
    if isinstance(item_schema, Mapping):
        for idx, entry in enumerate(value):
            child_err = validate_ui_schema_node(entry, item_schema, f"{label}[{idx}]")
            if child_err is not None:
                return child_err
    return None


def validate_ui_schema_node(
    value: Any,
    schema: Mapping[str, Any],
    label: str,
    *,
    ignore_keys: frozenset[str] = frozenset(),
) -> str | None:
    """Validate an ``essay_ui_*`` argument value against its JSON Schema node."""
    err = _validate_scalar_schema(value, schema, label)
    if err is not None:
        return err
    if isinstance(value, Mapping):
        return _validate_ui_mapping(value, schema, label, ignore_keys)
    if isinstance(value, (list, tuple)):
        return _validate_ui_array(value, schema, label)
    return None
