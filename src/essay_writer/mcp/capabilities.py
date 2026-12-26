"""Monotonic MCP client capability extraction and Form Elicitation detection.

Evaluates all declared capability layers (session, top-level, nested ``capabilities``,
and ``_meta[CLIENT_CAPABILITIES_META_KEY]``) monotonically so wrapper keys or per-request
metadata can never downgrade or shadow a declared Form-mode elicitation capability.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp import types


def _caps_to_dict(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if hasattr(raw, "model_dump"):
        dumped = raw.model_dump(by_alias=True, exclude_none=True)
        return dict(dumped) if isinstance(dumped, Mapping) else {}
    if isinstance(raw, Mapping):
        return dict(raw)
    return {}


def _elicitation_value_supports_form(raw: Any) -> bool:
    if not isinstance(raw, Mapping):
        return False
    # Empty `{}` declares default form-mode elicitation per MCP 2025-11-25 compatibility rules.
    if len(raw) == 0:
        return True
    if "form" in raw:
        return isinstance(raw["form"], Mapping)
    return False


def _merge_elicitation(base: Any, incoming: Any) -> Any:
    """Merge ``elicitation`` capability values monotonically without losing Form mode."""
    base_form = _elicitation_value_supports_form(base)
    inc_form = _elicitation_value_supports_form(incoming)
    if base_form and not inc_form:
        if isinstance(incoming, Mapping) and len(incoming) > 0:
            merged = dict(incoming)
            if isinstance(base, Mapping) and isinstance(base.get("form"), Mapping):
                merged["form"] = dict(base["form"])
            else:
                merged["form"] = {}
            return merged
        return dict(base) if isinstance(base, Mapping) else base
    if base_form and inc_form and isinstance(base, Mapping) and isinstance(incoming, Mapping):
        merged = dict(base)
        merged.update(incoming)
        if isinstance(base.get("form"), Mapping) and isinstance(incoming.get("form"), Mapping):
            merged["form"] = {**base["form"], **incoming["form"]}
        elif isinstance(base.get("form"), Mapping):
            merged["form"] = dict(base["form"])
        return merged
    return dict(incoming) if isinstance(incoming, Mapping) else incoming


def merge_capabilities_monotonic(
    base: Mapping[str, Any] | None,
    override: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Merge capability mappings monotonically so Form Elicitation cannot be downgraded."""
    if not isinstance(base, Mapping) and not isinstance(override, Mapping):
        return None
    merged: dict[str, Any] = dict(base) if isinstance(base, Mapping) else {}
    if not isinstance(override, Mapping):
        return merged
    for key, val in override.items():
        if key == "elicitation" and key in merged:
            merged[key] = _merge_elicitation(merged[key], val)
        else:
            merged[key] = val
    return merged


def _capability_layers(
    client_capabilities: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    """Collect declared capability layers from lowest to highest precedence."""
    base: dict[str, Any] = {}
    nested = client_capabilities.get("capabilities")
    meta = client_capabilities.get("_meta")
    meta_caps = meta.get(types.CLIENT_CAPABILITIES_META_KEY) if isinstance(meta, Mapping) else None

    skip_keys: set[str] = set()
    if isinstance(nested, Mapping):
        skip_keys.add("capabilities")
    if isinstance(meta_caps, Mapping):
        skip_keys.add("_meta")
    for key, val in client_capabilities.items():
        if key not in skip_keys:
            base[key] = val

    layers: list[Mapping[str, Any]] = []
    if base:
        layers.append(base)
    if isinstance(nested, Mapping):
        layers.append(nested)
    if isinstance(meta_caps, Mapping):
        layers.append(meta_caps)
    return layers


def extract_capabilities_mapping(
    client_capabilities: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Unwrap and monotonically merge declared MCP client capabilities across protocol eras."""
    if not isinstance(client_capabilities, Mapping):
        return None
    layers = _capability_layers(client_capabilities)
    if not layers:
        return {}
    merged: dict[str, Any] = {}
    for layer in layers:
        next_merged = merge_capabilities_monotonic(merged, layer)
        if next_merged is not None:
            merged = next_merged
    return merged


def supports_elicitation(client_capabilities: Mapping[str, Any] | None) -> bool:
    """Return True when any declared capability layer enables Form-mode MCP elicitation."""
    if not isinstance(client_capabilities, Mapping):
        return False
    for layer in _capability_layers(client_capabilities):
        if _elicitation_value_supports_form(layer.get("elicitation")):
            return True
    merged = extract_capabilities_mapping(client_capabilities)
    return merged is not None and _elicitation_value_supports_form(merged.get("elicitation"))


def extract_request_capabilities(ctx: Any) -> Mapping[str, Any] | None:
    """Merge session and per-request ``_meta`` capabilities monotonically.

    Prefers ``session.client_capabilities`` (2026-07-28+) over legacy
    ``session.client_params.capabilities``, and never reads legacy ``_meta["capabilities"]``.
    """
    session = getattr(ctx, "session", None)
    caps = getattr(session, "client_capabilities", None)
    if caps is None:
        client_params = getattr(session, "client_params", None)
        caps = getattr(client_params, "capabilities", None)

    merged: dict[str, Any] | None = None
    if caps is not None and (isinstance(caps, Mapping) or hasattr(caps, "model_dump")):
        merged = merge_capabilities_monotonic(merged, _caps_to_dict(caps))

    meta = getattr(ctx, "meta", None)
    if isinstance(meta, Mapping):
        meta_caps = meta.get(types.CLIENT_CAPABILITIES_META_KEY)
        if meta_caps is not None and (
            isinstance(meta_caps, Mapping) or hasattr(meta_caps, "model_dump")
        ):
            merged = merge_capabilities_monotonic(merged, _caps_to_dict(meta_caps))
    return merged


def extract_protocol_version(ctx: Any) -> str | None:
    """Extract negotiated MCP protocol version from request context or session."""
    raw = getattr(ctx, "protocol_version", None)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    session = getattr(ctx, "session", None)
    session_raw = getattr(session, "protocol_version", None)
    if isinstance(session_raw, str) and session_raw.strip():
        return session_raw.strip()
    return None
