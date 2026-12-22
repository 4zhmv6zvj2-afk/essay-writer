"""Thin MCP transport adapter for the app-only human-confirmed archived essay Trash tool."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from essay_writer.engine.ui_delete_archived import ArchivedTrashError, trash_archived_essay
from essay_writer.mcp.common import make_result

_HEX64_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_INVALID_ESSAY_ID_MSG = "Use a valid essay ID such as URB7010-1."
_INVALID_ESSAY_ID_NEXT = "Refresh the Companion UI and select a saved archived essay version."


def handle_ui_delete_archived(args: Mapping[str, Any]) -> types.CallToolResult:
    """Handle app-only ``essay_ui_delete_archived`` requests."""
    raw_essay_id = args.get("essay_id")
    if not isinstance(raw_essay_id, str) or not raw_essay_id.strip() or len(raw_essay_id) > 128:
        return make_result(
            tool="essay_ui_delete_archived",
            action="trash",
            ok=False,
            error_code="invalid-input",
            summary=_INVALID_ESSAY_ID_MSG,
            next_step=_INVALID_ESSAY_ID_NEXT,
            essay_id=None,
        )

    raw_sha = args.get("expected_state_sha256")
    if not isinstance(raw_sha, str) or _HEX64_RE.fullmatch(raw_sha.strip()) is None:
        return make_result(
            tool="essay_ui_delete_archived",
            action="trash",
            ok=False,
            error_code="invalid-input",
            summary="The confirmation fingerprint was missing or invalid.",
            next_step="Refresh the Companion UI and try again.",
            essay_id=raw_essay_id.strip(),
        )

    try:
        outcome = trash_archived_essay(
            essay_id=raw_essay_id.strip(),
            expected_state_sha256=raw_sha.strip().lower(),
        )
    except ArchivedTrashError as exc:
        return make_result(
            tool="essay_ui_delete_archived",
            action="trash",
            ok=False,
            error_code=exc.code,
            summary=exc.message,
            next_step=exc.next_step or None,
            essay_id=exc.essay_id or raw_essay_id.strip(),
            data=exc.data,
        )

    return make_result(
        tool="essay_ui_delete_archived",
        action="trash",
        ok=True,
        summary=str(outcome["summary"]),
        next_step=str(outcome.get("next_step") or "") or None,
        essay_id=str(outcome["essay_id"]),
        data={
            "trashed": bool(outcome["trashed"]),
            "canceled": bool(outcome["canceled"]),
            "scope": str(outcome["scope"]),
            "module": str(outcome["module"]),
            "essay_id": str(outcome["essay_id"]),
        },
    )
