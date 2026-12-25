"""Dual-era MCP Elicitation & MRTR protocol builders, capability gating, and response parser.

Owns MCP ``2025-11-25`` + ``2026-07-28`` Form-mode elicitation requests, ``InputRequiredResult``
MRTR envelopes, localized checkpoint display copy resolution, decision-schema validation, and
strict response parsing without touching durable ``pending_tx`` storage.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal

from mcp import types

from essay_writer.domain.ir import PendingAction
from essay_writer.mcp.popup_copy import (
    chat_fallback_message,
    checkpoint_popup_copy,
    default_module_label,
    delete_popup_body,
    generic_empty_message,
    generic_popup_copy,
    relocalize_approve_draft_body,
    relocalize_approve_plan_body,
    reopen_module_popup_body,
    reopen_module_popup_copy,
    restore_backup_popup_body,
    roll_forward_popup_body,
    roll_forward_popup_copy,
    sanitize_popup_line,
    writing_sheet_skip_popup_body,
)
from essay_writer.workspace.ui_language import UiLanguage, load_ui_language, normalize_ui_language

MIN_PROTOCOL_VERSION: Final[str] = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = ("2026-07-28", "2025-11-25")
MRTR_CONFIRM_INPUT_KEY: Final[str] = "confirm"
_ANSI_RE: Final[re.Pattern[str]] = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))"
)


def extract_capabilities_mapping(
    client_capabilities: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Unwrap declared MCP client capabilities across 2025-11-25 and 2026-07-28 envelopes."""
    if not isinstance(client_capabilities, Mapping):
        return None
    meta = client_capabilities.get("_meta")
    if isinstance(meta, Mapping):
        meta_caps = meta.get(types.CLIENT_CAPABILITIES_META_KEY)
        if isinstance(meta_caps, Mapping):
            return meta_caps
    nested = client_capabilities.get("capabilities")
    if isinstance(nested, Mapping):
        return nested
    return client_capabilities


def supports_elicitation(client_capabilities: Mapping[str, Any] | None) -> bool:
    """Return True when the host declares Form-mode MCP elicitation (2025-11-25 / 2026-07-28)."""
    caps = extract_capabilities_mapping(client_capabilities)
    if caps is None:
        return False
    raw = caps.get("elicitation")
    if not isinstance(raw, Mapping):
        return False
    # Empty `{}` declares default form-mode elicitation per MCP 2025-11-25 compatibility rules.
    if len(raw) == 0:
        return True
    if "form" in raw:
        return isinstance(raw["form"], Mapping)
    return False


def _resolve_popup_language(ui_language: str | None) -> UiLanguage:
    if ui_language is None:
        return load_ui_language()
    return normalize_ui_language(ui_language, strict=False)


def _titled_decision_schema(
    *,
    title: str,
    description: str,
    confirm_title: str,
    discard_title: str,
) -> dict[str, Any]:
    return {
        "type": "string",
        "title": title,
        "description": description,
        "oneOf": [
            {"const": "confirm", "title": confirm_title},
            {"const": "discard", "title": discard_title},
        ],
    }


def _validate_decision_schema(decision: Mapping[str, Any]) -> None:
    if decision.get("type") != "string":
        raise ValueError("Elicitation decision schema must have type='string'.")
    if "enum" in decision:
        raise ValueError("Elicitation decision schema must use oneOf, not enum.")
    one_of = decision.get("oneOf")
    if not isinstance(one_of, list) or len(one_of) == 0:
        raise ValueError("Elicitation decision schema must include a non-empty oneOf list.")
    for item in one_of:
        if not isinstance(item, Mapping):
            raise ValueError("Elicitation oneOf entries must be mappings.")
        const_val = item.get("const")
        title_val = item.get("title")
        if not isinstance(const_val, str) or not const_val.strip():
            raise ValueError("Elicitation oneOf entries require a non-empty const string.")
        if not isinstance(title_val, str) or not title_val.strip():
            raise ValueError("Elicitation oneOf entries require a non-empty title string.")


def _safe_positive_int(value: Any, default: int) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return default


def _safe_stage(value: Any, allowed: tuple[int, ...], default: int) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value in allowed:
        return value
    return default


def _safe_payload_str(payload: Mapping[str, Any], key: str, *, max_chars: int = 80) -> str:
    raw = payload.get(key)
    return sanitize_popup_line(raw, max_chars=max_chars) if isinstance(raw, str) else ""


def _rf_common_kwargs(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "parent_id": _safe_payload_str(payload, "parent_id", max_chars=80),
        "parent_num": _safe_positive_int(payload.get("parent_num"), 1),
        "child_id": _safe_payload_str(payload, "child_id", max_chars=80),
        "child_num": _safe_positive_int(payload.get("child_num"), 2),
        "fresh_start": payload.get("fresh_start") is True,
        "edited_docx_name": _safe_payload_str(payload, "edited_docx_name", max_chars=80),
    }


def _sanitize_display_line(text: str, *, max_chars: int = 400) -> str:
    return sanitize_popup_line(_ANSI_RE.sub("", text), max_chars=max_chars)


def _sanitize_display_preview(preview: str, *, max_chars: int = 400) -> str:
    return "\n".join(
        cleaned
        for raw_ln in preview.splitlines()[:64]
        if (cleaned := _sanitize_display_line(raw_ln, max_chars=max_chars))
    )


def _localized_pending_display(pending: PendingAction, lang: UiLanguage) -> tuple[str, str]:
    """Localize English-staged popup bodies when displaying in a non-English UI language."""
    summary = pending.summary
    preview = pending.diff_preview.strip()
    if lang == "en":
        return _sanitize_display_line(summary), _sanitize_display_preview(preview)

    payload = pending.payload if isinstance(pending.payload, Mapping) else {}
    if pending.action == "approve_plan":
        reloc = relocalize_approve_plan_body(lang=lang, summary=summary, diff_preview=preview)
        if reloc is not None:
            return reloc

    if pending.action == "approve_draft":
        reloc = relocalize_approve_draft_body(lang=lang, summary=summary, diff_preview=preview)
        if reloc is not None:
            return reloc

    if pending.action == "writing_sheet_skip" and (
        summary.startswith("Skip the Micro Writing Sheet")
        or preview.startswith("You can skip the short Micro Writing Sheet")
    ):
        reason = _safe_payload_str(payload, "reason", max_chars=180)
        loc_summary, loc_lines = writing_sheet_skip_popup_body(lang=lang, reason=reason)
        return loc_summary, "\n".join(loc_lines)

    if pending.action in ("delete_project", "delete_module") and (
        summary.startswith("Delete ") or preview.startswith("Will delete ")
    ):
        return delete_popup_body(
            lang=lang,
            module=_safe_payload_str(payload, "module", max_chars=80),
            version=payload.get("version"),
            is_module=(pending.action == "delete_module"),
            scope_preview=preview,
        )

    if pending.action == "restore_backup" and (
        summary.startswith("Restore ")
        or preview.startswith("Restore verified backup snapshot")
        or preview.startswith("Restore the verified backup")
    ):
        return restore_backup_popup_body(
            lang=lang,
            essay_id=_safe_payload_str(payload, "essay_id", max_chars=80),
            created_at=payload.get("created_at"),
        )

    if pending.action == "roll_forward" and (
        preview.startswith("Parent version:")
        or summary.startswith(("Version ", "Your finished essay"))
    ):
        common = _rf_common_kwargs(payload)
        target_stage = _safe_stage(payload.get("target_stage"), (1,), 2)
        loc_summary, loc_lines = roll_forward_popup_body(
            lang=lang,
            target_stage=target_stage if common["fresh_start"] else 4,
            parent_archived=bool(payload.get("parent_archived", True)),
            **common,
        )
        return (
            loc_summary
            if summary.startswith(("Version ", "Your finished essay"))
            else _sanitize_display_line(summary),
            "\n".join(loc_lines)
            if preview.startswith("Parent version:")
            else _sanitize_display_preview(preview),
        )

    if pending.action == "reopen_module_roll_forward" and (
        "is archived. Confirm to reopen" in summary or preview.startswith("Module ")
    ):
        common = _rf_common_kwargs(payload)
        allowed_stages: tuple[int, ...] = (1, 2) if common["fresh_start"] else (1, 2, 3, 4)
        default_stage = 2 if common["fresh_start"] else 4
        module = _safe_payload_str(payload, "module", max_chars=80) or default_module_label(lang)
        loc_summary, _, loc_lines = reopen_module_popup_body(
            lang=lang,
            module=module,
            target_stage=_safe_stage(payload.get("target_stage"), allowed_stages, default_stage),
            **common,
        )
        return loc_summary, "\n".join(loc_lines)

    return _sanitize_display_line(summary), _sanitize_display_preview(preview)


def _build_form_raw_params(
    message: str,
    decision: dict[str, Any],
    extra_key: str,
    extra_title: str,
    extra_description: str,
) -> dict[str, Any]:
    return {
        "mode": "form",
        "message": message,
        "requestedSchema": {
            "type": "object",
            "properties": {
                "decision": decision,
                extra_key: {
                    "type": "string",
                    "title": extra_title,
                    "description": extra_description,
                },
            },
            "required": ["decision"],
        },
    }


def build_elicitation_form_params(
    pending: PendingAction,
    *,
    ui_language: str | None = None,
) -> types.ElicitRequestFormParams:
    """Build and validate MCP Form-mode ``ElicitRequestFormParams`` using ``oneOf`` titles."""
    if not isinstance(pending, PendingAction):
        raise TypeError(f"pending must be PendingAction, got {type(pending).__name__}")

    lang = _resolve_popup_language(ui_language)
    display_summary, preview_excerpt = _localized_pending_display(pending, lang)
    if len(preview_excerpt) > 600:
        preview_excerpt = preview_excerpt[:597].rstrip() + "..."

    if pending.action in ("roll_forward", "reopen_module_roll_forward"):
        if pending.action == "roll_forward":
            selected: Any = roll_forward_popup_copy(
                lang=lang,
                parent_num=_safe_positive_int(pending.payload.get("parent_num"), 1),
                child_num=_safe_positive_int(pending.payload.get("child_num"), 2),
                from_docx=bool(pending.payload.get("from_docx")),
                fresh_start=pending.payload.get("fresh_start") is True,
                parent_archived=bool(pending.payload.get("parent_archived", True)),
                target_stage=_safe_stage(pending.payload.get("target_stage"), (1,), 2),
            )
            head = f"{selected.header}\n\n{selected.lead}"
        else:
            module = _safe_payload_str(
                pending.payload, "module", max_chars=80
            ) or default_module_label(lang)
            selected = reopen_module_popup_copy(
                lang=lang,
                module=module,
                parent_num=_safe_positive_int(pending.payload.get("parent_num"), 1),
                child_num=_safe_positive_int(pending.payload.get("child_num"), 2),
                fresh_start=pending.payload.get("fresh_start") is True,
            )
            head = f"{selected.header}\n\n{display_summary}"
        message = f"{head}\n\n{preview_excerpt}" if preview_excerpt else head
        confirm_title, discard_title = selected.confirm_title, selected.discard_title
        extra_key = "other_stage"
        extra_title, extra_desc = selected.other_stage_title, selected.other_stage_description
    else:
        copy = checkpoint_popup_copy(pending.action, lang)
        if copy is not None:
            head = f"{copy.header}\n\n{display_summary}"
            message = f"{head}\n\n{preview_excerpt}" if preview_excerpt else head
            selected = copy
        else:
            message = (
                f"{display_summary}\n\n{preview_excerpt}"
                if preview_excerpt
                else generic_empty_message(display_summary, lang)
            )
            selected = generic_popup_copy(lang)
        confirm_title, discard_title = selected.option_titles
        extra_key = "note"
        extra_title, extra_desc = selected.note_title, selected.note_description

    raw_params = _build_form_raw_params(
        message,
        _titled_decision_schema(
            title=selected.decision_title,
            description=selected.decision_description,
            confirm_title=confirm_title,
            discard_title=discard_title,
        ),
        extra_key,
        extra_title,
        extra_desc,
    )

    _validate_decision_schema(raw_params["requestedSchema"]["properties"]["decision"])
    return types.ElicitRequestFormParams.model_validate(raw_params)


def build_mrtr_input_required(
    pending: PendingAction,
    *,
    ui_language: str | None = None,
) -> types.InputRequiredResult:
    """Build an MCP ``2026-07-28`` MRTR ``InputRequiredResult`` for a staged ``PendingAction``."""
    return types.InputRequiredResult(
        request_state=pending.tx_id,
        input_requests={
            MRTR_CONFIRM_INPUT_KEY: types.ElicitRequest(
                params=build_elicitation_form_params(pending, ui_language=ui_language),
            ),
        },
    )


def build_elicitation_request(
    pending: PendingAction,
    *,
    ui_language: str | None = None,
) -> dict[str, Any]:
    """Build an MCP ``elicitation/create`` Form-mode request with structured chat fallback."""
    lang = _resolve_popup_language(ui_language)
    form_params = build_elicitation_form_params(pending, ui_language=lang)
    fallback_summary, fallback_preview = _localized_pending_display(pending, lang)
    return {
        "method": "elicitation/create",
        "params": form_params.model_dump(by_alias=True, exclude_none=True),
        "fallback": {
            "tx_id": pending.tx_id,
            "action": pending.action,
            "summary": fallback_summary,
            "diff_preview": fallback_preview,
            "base_ir_sha256": pending.base_ir_sha256,
            "created_at": pending.created_at,
        },
    }


def build_confirmation_prompt(
    pending: PendingAction,
    client_capabilities: Mapping[str, Any] | None = None,
    *,
    ui_language: str | None = None,
) -> dict[str, Any]:
    """Return an elicitation payload when supported, or a clean chat fallback otherwise."""
    lang = _resolve_popup_language(ui_language)
    request = build_elicitation_request(pending, ui_language=lang)
    if supports_elicitation(client_capabilities):
        return {
            "mode": "elicitation",
            "elicitation": {
                "method": request["method"],
                "params": request["params"],
            },
            "pending": request["fallback"],
        }
    fallback_summary = str(request["fallback"]["summary"])
    return {
        "mode": "chat_fallback",
        "pending": request["fallback"],
        "message": chat_fallback_message(fallback_summary, lang),
    }


@dataclass(frozen=True)
class ElicitationOutcome:
    """Result of attempting live MCP Form Elicitation for a staged ``PendingAction``."""

    attempted: bool
    decision: Literal["confirm", "discard"] | None
    note: str = ""
    other_stage: str = ""
    fallback_reason: str | None = None


def parse_elicitation_response(response: Any) -> ElicitationOutcome:
    """Parse an MCP ``ElicitResult`` (or mapping) identically across back-channel and MRTR flows."""
    raw_action = getattr(response, "action", None)
    if raw_action is None and isinstance(response, Mapping):
        raw_action = response.get("action")
    raw_content = getattr(response, "content", None)
    if raw_content is None and isinstance(response, Mapping):
        raw_content = response.get("content")

    if not isinstance(raw_action, str):
        return ElicitationOutcome(
            attempted=True, decision=None, fallback_reason="unexpected_response"
        )
    if raw_action in {"decline", "cancel"}:
        return ElicitationOutcome(attempted=True, decision="discard")
    if raw_action == "accept":
        content = raw_content if isinstance(raw_content, Mapping) else {}
        raw_decision = content.get("decision")
        decision_val = raw_decision.strip().casefold() if isinstance(raw_decision, str) else ""
        note_val = str(content.get("note") or "").strip()
        other_stage_val = str(content.get("other_stage") or "").strip()
        decision: Literal["confirm", "discard"] | None = (
            "confirm"
            if decision_val == "confirm"
            else ("discard" if decision_val == "discard" else None)
        )
        return ElicitationOutcome(
            attempted=True,
            decision=decision,
            note=note_val,
            other_stage=other_stage_val,
            fallback_reason=None if decision is not None else "missing_decision",
        )
    return ElicitationOutcome(attempted=True, decision=None, fallback_reason="unexpected_response")


async def attempt_form_elicitation(
    pending: PendingAction,
    *,
    session: Any | None,
    client_capabilities: Mapping[str, Any] | None = None,
    related_request_id: Any | None = None,
    ui_language: str | None = None,
) -> ElicitationOutcome:
    """Invoke ``session.elicit_form`` when supported by the host; return fallback outcome otherwise.

    Never raises on unsupported hosts or transport/protocol failures so the durable
    ``pending_tx`` row in ``sequence.db`` always survives cleanly for chat confirmation.
    """
    if not supports_elicitation(client_capabilities):
        return ElicitationOutcome(attempted=False, decision=None, fallback_reason="unsupported")
    elicit_fn = getattr(session, "elicit_form", None)
    if not callable(elicit_fn):
        return ElicitationOutcome(attempted=False, decision=None, fallback_reason="no_session")

    request = build_elicitation_request(pending, ui_language=ui_language)
    params = request["params"]
    try:
        response = await elicit_fn(
            message=str(params["message"]),
            requested_schema=dict(params["requestedSchema"]),
            related_request_id=related_request_id,
        )
    except Exception:
        return ElicitationOutcome(
            attempted=True, decision=None, fallback_reason="elicitation_error"
        )

    return parse_elicitation_response(response)
