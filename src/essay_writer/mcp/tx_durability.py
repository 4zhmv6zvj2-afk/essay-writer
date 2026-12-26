"""Shared durability, claim-sweeping, plan-binding, and corrupt-restore helpers for MCP transactions."""

from __future__ import annotations

import errno
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from essay_writer.diagnostics.pack_backup import restore_sequence_backup, verify_sequence_backup
from essay_writer.domain.ir import PendingAction
from essay_writer.engine.fsm import WorkflowGateError
from essay_writer.mcp.archive_guard import check_corrupt_restore_target
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import atomic_replace
from essay_writer.workspace.paths import path_has_symlink_from, sequence_dir, workspace_root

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


def _remove_empty_dir(pending_dir: Path) -> None:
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
        if entry.is_symlink() or not entry.is_file():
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
    _remove_empty_dir(pending_dir)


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
        _remove_empty_dir(pending_dir)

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
    if isinstance(exc, RuntimeError) or (type(exc).__module__ or "").startswith("sqlite3"):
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
        return store.is_plan_approved()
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


def require_plan_approved_for_sheet(store: SequenceStore, action_verb: str) -> str:
    """Require an approved current plan before writing-sheet import or skip and return its SHA."""
    plan_sha = store.current_plan_sha256() if store.exists() else None
    if not plan_sha or not store.is_plan_approved():
        raise WorkflowGateError(
            "plan-approval-required",
            f"Approve your essay plan first before {action_verb}.",
            next_step=(
                "Review and approve your assignment summary and section argument plan, "
                f"then try {action_verb} again."
            ),
        )
    return plan_sha


def verify_writing_sheet_skip_plan(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    tx_id: str | None = None,
) -> None:
    """Verify plan approval and ``plan_sha256`` binding before confirming ``writing_sheet_skip``."""
    raw_plan_sha = payload.get("plan_sha256")
    expected_plan_sha = raw_plan_sha.strip() if isinstance(raw_plan_sha, str) else ""
    current_plan_sha = store.current_plan_sha256() if store.exists() else None
    if (
        not store.exists()
        or not store.is_plan_approved()
        or not expected_plan_sha
        or current_plan_sha is None
        or current_plan_sha != expected_plan_sha
    ):
        if tx_id and store.exists() and not store.is_version_archived():
            store.discard_pending_tx(tx_id)
        raise WorkflowGateError(
            "plan-approval-required",
            "Your assignment summary or argument plan is unapproved or changed after this writing-sheet preview was created. Review and approve the plan, then skip the writing sheet again.",
            next_step="Review and approve your assignment summary and section argument plan, then try skipping the writing sheet again.",
        )


def maybe_recover_corrupt_restore(
    seq_id: str,
    action: str,
    args: Mapping[str, Any],
    db_override: Path | None,
    archived_refused: Any,
    make_result_fn: Callable[..., Any],
) -> Any:
    """Recover a genuinely corrupt unarchived ``sequence.db`` during backup restore, else fail closed."""
    sc = getattr(archived_refused, "structured_content", None)
    if not (isinstance(sc, Mapping) and sc.get("error_code") == "storage-error"):
        return archived_refused
    corrupt_ok, archive_code = check_corrupt_restore_target(seq_id, db_override)
    if archive_code == "version-archived-readonly":
        return make_result_fn(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="version-archived-readonly",
            essay_id=seq_id,
            phase="COMPLETE",
            summary=(
                f"Version {seq_id} is finished and archived so your approved Word file "
                "stays protected. Start a new version to make changes."
            ),
            next_step="Upload your edited Word file or start a new version to make changes.",
            data={"read_only": True, "version_archived": True},
        )
    if not corrupt_ok:
        return archived_refused
    raw_snap = args.get("snapshot")
    if not isinstance(raw_snap, str) or not raw_snap.strip():
        raise ValueError("Please provide the backup snapshot name to restore.")
    snapshot_id = raw_snap.strip()
    verified = verify_sequence_backup(seq_id, snapshot_id, db_path=db_override)
    restored = restore_sequence_backup(
        seq_id,
        snapshot_id,
        db_path=db_override,
        expected_sha256=verified["sequence_db_sha256"],
    )
    return make_result_fn(
        tool="essay_system",
        action=action,
        ok=True,
        summary=(
            f"Restored backup {restored['snapshot_id']} to recover the damaged essay "
            f"database for {seq_id}."
        ),
        essay_id=seq_id,
        data={"staged": False, "recovered_corrupt_db": True, "result": restored},
    )
