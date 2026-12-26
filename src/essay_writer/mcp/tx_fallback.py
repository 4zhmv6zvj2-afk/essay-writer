"""Server-owned chat-fallback marker store for staged MCP transactions.

Tracks which staged ``tx_id`` previews legitimately entered ``chat_fallback``
(either staged on a non-elicitation host, or after live elicitation/MRTR returned
no decision). Caller-supplied tool arguments can never forge this marker.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final, Literal

from mcp import types

from essay_writer.mcp.common import format_student_error, make_result, store_for
from essay_writer.mcp.confirm_mw import (
    is_valid_tx_id,
    load_module_delete_action,
    load_roll_forward_action,
)
from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write, replace_text
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    is_archived,
    module_code,
    path_has_symlink_from,
    workspace_root,
)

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


def is_staged_tx_still_live(
    tx_id: str,
    *,
    essay_id: str,
    args: Mapping[str, Any],
    tx_kind: Literal["pending_tx", "roll_forward", "module_delete"],
) -> bool:
    """Return True when ``tx_id`` is still awaiting resolution in its backing store."""
    if not is_valid_tx_id(tx_id):
        return False
    cleaned = tx_id.strip()
    try:
        if tx_kind == "roll_forward":
            return load_roll_forward_action(cleaned) is not None
        if tx_kind == "module_delete":
            return load_module_delete_action(cleaned) is not None
        if is_archived(module_code(essay_id)):
            return False
        ro = store_for(essay_id, args, read_only=True)
        if not ro.exists() or ro.is_version_archived():
            return False
        if ro.db_path.parent.parent.name == "versions":
            ver_marker = ro.db_path.parent / ARCHIVED_NAME
            if ver_marker.is_symlink() or ver_marker.exists():
                return False
        return ro.load_pending_tx(cleaned) is not None
    except Exception:
        return False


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


def clear_chat_fallback_if_resolved(
    tx_id: str,
    *,
    essay_id: str,
    args: Mapping[str, Any],
    tx_kind: Literal["pending_tx", "roll_forward", "module_delete"] | None,
    clear_fn: Callable[[str], None] = clear_chat_fallback,
) -> None:
    """Clear the chat-fallback marker only when ``tx_id`` is no longer live in its store."""
    if tx_kind is None or not is_staged_tx_still_live(
        tx_id, essay_id=essay_id, args=args, tx_kind=tx_kind
    ):
        clear_fn(tx_id)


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
