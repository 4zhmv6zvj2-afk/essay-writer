"""Shared claim-sweeping and transient-recovery helpers for MCP staged transactions."""

from __future__ import annotations

import errno
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

from essay_writer.domain.ir import PendingAction
from essay_writer.mcp.archive_guard import is_sqlite_error
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import atomic_replace
from essay_writer.workspace.paths import (
    is_link,
    path_has_symlink_from,
    sequence_dir,
    workspace_root,
)

_CLAIMED_FILE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\.claimed-tx-[0-9a-f]{16}-([0-9]+)-[0-9a-f]{8}\.json$"
)
_STALE_CLAIM_TTL_SECONDS: Final[float] = 3600.0
_WORKSPACE_CLAIM_LOCK = threading.Lock()


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def remove_empty_dir(pending_dir: Path) -> None:
    """Remove ``pending_dir`` quietly when it exists and is empty."""
    try:
        if pending_dir.is_dir() and not any(pending_dir.iterdir()):
            pending_dir.rmdir()
    except OSError:
        pass


def sweep_stale_claimed_files(pending_dir: Path, ws_root: Path) -> None:
    """Remove dead-PID or expired ``.claimed-*`` files safely without following symlinks."""
    if path_has_symlink_from(pending_dir, ws_root) or not pending_dir.is_dir():
        return
    now = time.time()
    my_pid = os.getpid()
    try:
        entries = list(pending_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if is_link(entry) or not entry.is_file():
            continue
        match = _CLAIMED_FILE_RE.fullmatch(entry.name)
        if match is None:
            continue
        pid = int(match.group(1))
        if pid == my_pid:
            continue
        try:
            age = max(0.0, now - entry.lstat().st_mtime)
        except OSError:
            continue
        if not _is_pid_alive(pid) or age >= _STALE_CLAIM_TTL_SECONDS:
            entry.unlink(missing_ok=True)
    remove_empty_dir(pending_dir)


def make_workspace_claim_hooks(
    dirname: str,
    label: str,
    *,
    after_cleanup: Callable[[PendingAction], object] | None = None,
) -> tuple[Callable[[str, PendingAction], bool], Callable[[str, PendingAction], None]]:
    """Build atomic claim and post-confirm cleanup hooks for workspace-scoped preview ledgers."""
    claimed: list[tuple[Path, Path, Path]] = []

    def _claim(cleaned_tx_id: str, _pending: PendingAction) -> bool:
        ws_root = workspace_root()
        pending_dir = ws_root / dirname
        target = pending_dir / f"{cleaned_tx_id}.json"
        claim_path = (
            pending_dir / f".claimed-{cleaned_tx_id}-{os.getpid()}-{secrets.token_hex(4)}.json"
        )
        if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
            raise OSError(f"{label} preview folder cannot be or sit inside a symlink.")
        with _WORKSPACE_CLAIM_LOCK:
            sweep_stale_claimed_files(pending_dir, ws_root)
            if not target.is_file():
                return False
            try:
                atomic_replace(target, claim_path)
            except FileNotFoundError:
                return False
        claimed.append((ws_root, pending_dir, claim_path))
        return True

    def _cleanup(_cleaned_tx_id: str, pending: PendingAction) -> None:
        ws_root, pending_dir, claim_path = claimed[0]
        claim_path.unlink(missing_ok=True)
        if after_cleanup is not None:
            after_cleanup(pending)
        sweep_stale_claimed_files(pending_dir, ws_root)

    return _claim, _cleanup


def roll_forward_child_exists(pending: PendingAction) -> bool:
    """Return True when the staged roll-forward ``child_num`` already exists on disk."""
    mod = pending.payload.get("module")
    cnum = pending.payload.get("child_num")
    if (
        not isinstance(mod, str)
        or not mod.strip()
        or isinstance(cnum, bool)
        or not isinstance(cnum, int)
        or cnum < 1
    ):
        return False
    try:
        return sequence_dir(mod.strip(), cnum).exists()
    except ValueError:
        return False


def _is_recoverable_confirm_error(exc: Exception) -> bool:
    if isinstance(exc, RuntimeError) or is_sqlite_error(exc):
        return True
    if isinstance(exc, OSError) and not isinstance(exc, (FileNotFoundError, PermissionError)):
        err_text = exc.strerror if isinstance(exc.strerror, str) else str(exc)
        return exc.errno != errno.ELOOP and "symlink" not in err_text.lower()
    return False


def _was_db_action_applied(store: SequenceStore, action: PendingAction) -> bool:
    latest = store.load_latest_manuscript()
    current_ir = latest.ir_sha256 if latest is not None else ""
    if current_ir != action.base_ir_sha256:
        return True
    if action.action == "approve_plan":
        if not store.is_plan_approved():
            return False
        if action.payload.get("skip_writing_sheet") is True:
            return store.get_writing_sheet_status() != "pending"
        return True
    if action.action == "writing_sheet_skip":
        return store.get_writing_sheet_status() == "skipped"
    if action.action == "approve_draft":
        return store.is_draft_approved_for_compile(action.base_ir_sha256 or None)
    return False


def restore_pending_tx_if_recoverable(
    store: SequenceStore,
    claimed_action: list[PendingAction],
    exc: Exception,
) -> None:
    """Re-persist a pre-consumed ``pending_tx`` only when a transient error left state untouched."""
    if not claimed_action or not _is_recoverable_confirm_error(exc):
        return
    if not store.db_path.parent.exists() or not store.db_path.exists():
        return
    try:
        if not store.is_version_archived() and not _was_db_action_applied(store, claimed_action[0]):
            store.save_pending_tx(claimed_action[0])
    except Exception:
        return
