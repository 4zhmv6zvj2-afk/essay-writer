"""Server-owned chat-fallback marker store for staged MCP transactions.

Tracks which staged ``tx_id`` previews legitimately entered ``chat_fallback``
(either staged on a non-elicitation host, or after live elicitation/MRTR returned
no decision). Caller-supplied tool arguments can never forge this marker.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer.mcp.common import format_student_error, make_result
from essay_writer.mcp.confirm_mw import is_valid_tx_id
from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write, replace_text
from essay_writer.workspace.paths import path_has_symlink_from, workspace_root

_CHAT_FALLBACK_DIRNAME: Final[str] = ".pending-chat-fallback"


def _fallback_paths(tx_id: str) -> tuple[Path, Path, Path]:
    ws_root = workspace_root()
    fallback_dir = ws_root / _CHAT_FALLBACK_DIRNAME
    target = fallback_dir / f"{tx_id}.json"
    return ws_root, fallback_dir, target


def mark_chat_fallback(tx_id: str, *, reason: str = "") -> None:
    """Persist a server-owned marker allowing ``confirm_action`` for ``tx_id``."""
    if not is_valid_tx_id(tx_id):
        return
    cleaned = tx_id.strip()
    ws_root, fallback_dir, target = _fallback_paths(cleaned)
    if path_has_symlink_from(fallback_dir, ws_root) or path_has_symlink_from(target, ws_root):
        raise OSError("Chat fallback folder cannot be or sit inside a symlink.")
    refuse_repo_write(target)
    payload = {"tx_id": cleaned, "reason": str(reason or "").strip()}
    replace_text(
        target,
        json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n",
        mkdir=True,
    )


def is_chat_fallback(tx_id: str) -> bool:
    """Return True iff the server recorded ``tx_id`` as having entered ``chat_fallback``."""
    if not is_valid_tx_id(tx_id):
        return False
    cleaned = tx_id.strip()
    ws_root, fallback_dir, target = _fallback_paths(cleaned)
    if path_has_symlink_from(fallback_dir, ws_root) or path_has_symlink_from(target, ws_root):
        raise OSError("Chat fallback folder cannot be or sit inside a symlink.")
    if not target.is_file():
        return False
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    return isinstance(parsed, Mapping) and parsed.get("tx_id") == cleaned


def clear_chat_fallback(tx_id: str) -> None:
    """Remove the server-owned ``chat_fallback`` marker for ``tx_id`` if present."""
    if not is_valid_tx_id(tx_id):
        return
    cleaned = tx_id.strip()
    ws_root, fallback_dir, target = _fallback_paths(cleaned)
    if path_has_symlink_from(fallback_dir, ws_root) or path_has_symlink_from(target, ws_root):
        return
    try:
        target.unlink(missing_ok=True)
        if fallback_dir.is_dir() and not any(fallback_dir.iterdir()):
            fallback_dir.rmdir()
    except OSError:
        pass


def record_dispatch_chat_fallback(result: types.CallToolResult) -> None:
    """Sync the server-owned ``chat_fallback`` marker for a staged tool result.

    Marks ``tx_id`` when ``confirmation.mode == "chat_fallback"`` and clears any stale
    marker when the same deterministic ``tx_id`` is re-staged with elicitation enabled.
    """
    if result.is_error or not isinstance(result.structured_content, Mapping):
        return
    data = result.structured_content.get("data")
    if not isinstance(data, Mapping) or data.get("staged") is not True:
        return
    tx_id = data.get("tx_id")
    if not isinstance(tx_id, str) or not is_valid_tx_id(tx_id):
        return
    conf = data.get("confirmation")
    if isinstance(conf, Mapping) and conf.get("mode") == "chat_fallback":
        reason = str(conf.get("fallback_reason") or "unsupported")
        mark_chat_fallback(tx_id, reason=reason)
    else:
        clear_chat_fallback(tx_id)


def _fallback_error_result(
    tool: str,
    action: str,
    essay_id: str | None,
    exc: BaseException,
) -> types.CallToolResult:
    code, message, next_step = format_student_error(exc)
    return make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code=code,
        summary=message,
        next_step=next_step,
        essay_id=essay_id,
    )


def safe_mark_chat_fallback(
    tx_id: str,
    *,
    tool: str,
    action: str,
    essay_id: str | None,
    reason: str = "",
) -> types.CallToolResult | None:
    """Call ``mark_chat_fallback``, returning a student-facing refusal on I/O or repo errors."""
    try:
        mark_chat_fallback(tx_id, reason=reason)
    except (OSError, RepoSaveRefused) as exc:
        return _fallback_error_result(tool, action, essay_id, exc)
    return None


def safe_record_dispatch_chat_fallback(
    result: types.CallToolResult,
    *,
    tool: str,
    action: str,
    essay_id: str | None,
) -> types.CallToolResult:
    """Sync dispatch fallback marker; return a refusal result instead of raising on I/O errors."""
    try:
        record_dispatch_chat_fallback(result)
    except (OSError, RepoSaveRefused) as exc:
        return _fallback_error_result(tool, action, essay_id, exc)
    return result


def reject_wire_db_path(
    tool_name: str,
    arguments: Mapping[str, Any] | None,
) -> types.CallToolResult | None:
    """Refuse any caller-supplied ``db_path`` argument over the MCP wire boundary."""
    if not isinstance(arguments, Mapping) or "db_path" not in arguments:
        return None
    raw_eid = arguments.get("essay_id")
    essay_id = raw_eid.strip() if isinstance(raw_eid, str) and raw_eid.strip() else None
    return make_result(
        tool=tool_name,
        action=str(arguments.get("action") or "") or "unknown",
        ok=False,
        error_code="invalid-input",
        summary="Custom database paths are not allowed.",
        essay_id=essay_id,
    )
