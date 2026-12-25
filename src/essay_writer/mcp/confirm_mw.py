"""Central transaction & confirmation middleware backed by ``sequence.db``.

Replaces scattered per-tool ``.drafts/`` files with one durable ``pending_tx`` layer
featuring zero time-based expiry (invalidated only when ``base_ir_sha256`` changes),
plus durable workspace-scoped previews for roll-forward and whole-module deletes.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.domain.ir import PendingAction, content_sha256
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import atomic_replace, is_link, refuse_repo_write, replace_text
from essay_writer.workspace.paths import (
    essay_id_error,
    kb1_module_dir,
    kb1_root,
    path_has_symlink_from,
    sequence_dir,
    sequence_number,
    sequence_numbers,
    uploads_dir,
    workspace_root,
)

ROLL_FORWARD_STAGED_ACTIONS: Final[frozenset[str]] = frozenset(
    {"roll_forward", "reopen_module_roll_forward"}
)
MODULE_DELETE_STAGED_ACTIONS: Final[frozenset[str]] = frozenset({"delete_module"})
_ROLL_FORWARD_PENDING_DIRNAME: Final[str] = ".pending-rollforward"
_MODULE_DELETE_PENDING_DIRNAME: Final[str] = ".pending-module-delete"
_DELETE_PREVIEW_DIRNAME: Final[str] = ".pending-delete"
_TX_ID_RE: Final[re.Pattern[str]] = re.compile(r"^tx-[0-9a-f]{16}$")
_PREVIEW_FP_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{32}$")


def is_valid_tx_id(tx_id: Any) -> bool:
    """Return True when ``tx_id`` matches the strict ``tx-<16 hex>`` transaction format."""
    return isinstance(tx_id, str) and _TX_ID_RE.fullmatch(tx_id.strip()) is not None


ConfirmDecision = Literal["confirm", "discard"]
ConfirmStatus = Literal["confirmed", "discarded", "stale", "missing"]


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _current_ir_sha256(store: SequenceStore) -> str:
    latest = store.load_latest_manuscript()
    return latest.ir_sha256 if latest is not None else ""


def _deterministic_tx_id(
    sequence_id: str,
    *,
    action: str,
    summary: str,
    diff_preview: str,
    base_ir_sha256: str,
    payload: Mapping[str, Any],
) -> str:
    digest = content_sha256(
        {
            "sequence_id": sequence_id,
            "action": action,
            "summary": summary,
            "diff_preview": diff_preview,
            "base_ir_sha256": base_ir_sha256,
            "payload": payload,
        }
    )
    return f"tx-{digest[:16]}"


@dataclass(frozen=True)
class ConfirmResolution[T]:
    """Structured outcome of resolving a pending confirmation transaction."""

    status: ConfirmStatus
    tx_id: str
    message: str
    action: PendingAction | None = None
    result: T | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "tx_id": self.tx_id,
            "message": self.message,
            "action": self.action.to_dict() if self.action is not None else None,
            "result": self.result,
        }


def stage_pending_action(
    store: SequenceStore,
    *,
    action: str,
    summary: str,
    diff_preview: str,
    payload: dict[str, Any],
    created_at: str | None = None,
) -> PendingAction:
    """Bind a mutating preview to the current ``ManuscriptIR`` and persist it durably.

    Never attaches a time-based expiry so multi-day pauses and sudden shutdowns keep
    the preview ready until confirmed, discarded, or superseded by a newer IR revision.
    """
    if not isinstance(payload, Mapping):
        raise TypeError(f"payload must be a mapping, got {type(payload).__name__}")
    base_ir = _current_ir_sha256(store)
    tx_id = _deterministic_tx_id(
        store.essay_id,
        action=action,
        summary=summary,
        diff_preview=diff_preview,
        base_ir_sha256=base_ir,
        payload=payload,
    )
    timestamp = (
        created_at.strip() if isinstance(created_at, str) and created_at.strip() else _utc_now_iso()
    )
    pending = PendingAction(
        tx_id=tx_id,
        action=action,
        summary=summary,
        diff_preview=diff_preview,
        base_ir_sha256=base_ir,
        payload=dict(payload),
        created_at=timestamp,
    )
    store.save_pending_tx(pending)
    return pending


def _was_invalidated_by_ir_change(
    store: SequenceStore,
    tx_id: str,
    current_ir: str,
) -> bool:
    """Detect a tx previously saved for an older IR and auto-pruned when a new IR landed."""
    saved_base_ir: str | None = None
    already_resolved = False
    for event in store.list_provenance():
        details = event.get("details")
        if not isinstance(details, Mapping) or details.get("tx_id") != tx_id:
            continue
        ev_type = event.get("event_type")
        if ev_type == "pending_tx_saved":
            raw_base = details.get("base_ir_sha256")
            saved_base_ir = str(raw_base) if isinstance(raw_base, str) else ""
            already_resolved = False
        elif ev_type in {"pending_tx_consumed", "pending_tx_discarded", "pending_tx_stale"}:
            already_resolved = True
    return saved_base_ir is not None and not already_resolved and saved_base_ir != current_ir


def resolve_pending_action[T](
    store: SequenceStore,
    tx_id: str,
    *,
    decision: ConfirmDecision,
    on_confirm: Callable[[dict[str, Any]], T],
) -> ConfirmResolution[T]:
    """Resolve a staged ``PendingAction`` with strict ``base_ir_sha256`` freshness checks."""
    if decision not in ("confirm", "discard"):
        raise ValueError(f"decision must be 'confirm' or 'discard', got {decision!r}")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return ConfirmResolution(
            status="missing",
            tx_id=str(tx_id),
            message="No preview ID was supplied. Create a fresh preview before confirming.",
        )

    cleaned_tx_id = tx_id.strip()
    current_ir = _current_ir_sha256(store)
    pending = store.load_pending_tx(cleaned_tx_id)

    if pending is None:
        if _was_invalidated_by_ir_change(store, cleaned_tx_id, current_ir):
            store.append_provenance(
                "pending_tx_stale",
                actor="system",
                summary=f"Refused stale preview {cleaned_tx_id} after manuscript revision changed",
                details={"tx_id": cleaned_tx_id, "current_ir_sha256": current_ir},
            )
            return ConfirmResolution(
                status="stale",
                tx_id=cleaned_tx_id,
                message=(
                    "Your draft changed since this preview was created, so the old preview was "
                    "cleared. Generate a fresh preview before saving."
                ),
            )
        return ConfirmResolution(
            status="missing",
            tx_id=cleaned_tx_id,
            message="That preview is no longer waiting. Generate a fresh preview to continue.",
        )

    if pending.base_ir_sha256 != current_ir:
        store.discard_pending_tx(cleaned_tx_id)
        store.append_provenance(
            "pending_tx_stale",
            actor="system",
            summary=f"Discarded stale preview {cleaned_tx_id} ({pending.action})",
            details={
                "tx_id": cleaned_tx_id,
                "action": pending.action,
                "base_ir_sha256": pending.base_ir_sha256,
                "current_ir_sha256": current_ir,
            },
        )
        return ConfirmResolution(
            status="stale",
            tx_id=cleaned_tx_id,
            action=pending,
            message=(
                "Your draft changed since this preview was created, so the old preview was "
                "discarded. Generate a fresh preview before saving."
            ),
        )

    if decision == "discard":
        store.discard_pending_tx(cleaned_tx_id)
        return ConfirmResolution(
            status="discarded",
            tx_id=cleaned_tx_id,
            action=pending,
            message=f"Discarded the preview ({pending.summary}). Nothing was changed.",
        )

    unwrapped_payload = pending.to_dict()["payload"]
    result = on_confirm(unwrapped_payload)
    if not store.db_path.parent.exists() or not store.db_path.exists():
        return ConfirmResolution(
            status="confirmed",
            tx_id=pending.tx_id,
            action=pending,
            result=result,
            message=f"Confirmed: {pending.summary}.",
        )
    consumed = store.consume_pending_tx(cleaned_tx_id)
    resolved_action = consumed if consumed is not None else pending
    store.append_provenance(
        "pending_tx_applied",
        actor="student",
        summary=f"Applied confirmed action {resolved_action.tx_id} ({resolved_action.action})",
        details={"tx_id": resolved_action.tx_id, "action": resolved_action.action},
    )
    return ConfirmResolution(
        status="confirmed",
        tx_id=resolved_action.tx_id,
        action=resolved_action,
        result=result,
        message=f"Saved: {resolved_action.summary}.",
    )


def _workspace_pending_dir(dirname: str) -> Path:
    return workspace_root() / dirname


def _stage_workspace_action(
    *,
    dirname: str,
    allowed_actions: frozenset[str],
    scope_id: str,
    action: str,
    summary: str,
    diff_preview: str,
    base_ir_sha256: str,
    payload: dict[str, Any],
    label: str,
    created_at: str | None = None,
) -> PendingAction:
    if action not in allowed_actions:
        raise ValueError(f"Unsupported {label} staged action: {action!r}")
    if not isinstance(payload, Mapping):
        raise TypeError(f"payload must be a mapping, got {type(payload).__name__}")
    tx_id = _deterministic_tx_id(
        scope_id,
        action=action,
        summary=summary,
        diff_preview=diff_preview,
        base_ir_sha256=base_ir_sha256,
        payload=payload,
    )
    timestamp = (
        created_at.strip() if isinstance(created_at, str) and created_at.strip() else _utc_now_iso()
    )
    pending = PendingAction(
        tx_id=tx_id,
        action=action,
        summary=summary,
        diff_preview=diff_preview,
        base_ir_sha256=base_ir_sha256,
        payload=dict(payload),
        created_at=timestamp,
    )
    ws_root = workspace_root()
    pending_dir = _workspace_pending_dir(dirname)
    target = pending_dir / f"{tx_id}.json"
    if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
        raise OSError(f"{label} preview folder cannot be or sit inside a symlink.")
    refuse_repo_write(target)
    replace_text(
        target,
        json.dumps(pending.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        mkdir=True,
    )
    return pending


def _load_workspace_action(
    tx_id: str,
    *,
    dirname: str,
    allowed_actions: frozenset[str],
    label: str,
) -> PendingAction | None:
    raw_tx_id: object = tx_id
    if not isinstance(raw_tx_id, str):
        return None
    cleaned = raw_tx_id.strip()
    if not _TX_ID_RE.fullmatch(cleaned):
        return None
    ws_root = workspace_root()
    pending_dir = _workspace_pending_dir(dirname)
    target = pending_dir / f"{cleaned}.json"
    if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
        raise OSError(f"{label} preview folder cannot be or sit inside a symlink.")
    if not target.is_file():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        pending = PendingAction.from_dict(raw)
    except (OSError, ValueError, TypeError):
        return None
    if pending.tx_id != cleaned or pending.action not in allowed_actions:
        return None
    return pending


def _delete_workspace_action(tx_id: str, *, dirname: str) -> bool:
    raw_tx_id: object = tx_id
    if not isinstance(raw_tx_id, str):
        return False
    cleaned = raw_tx_id.strip()
    if not _TX_ID_RE.fullmatch(cleaned):
        return False
    ws_root = workspace_root()
    pending_dir = _workspace_pending_dir(dirname)
    target = pending_dir / f"{cleaned}.json"
    if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
        return False
    if not target.is_file():
        return False
    target.unlink(missing_ok=True)
    try:
        if pending_dir.is_dir() and not any(pending_dir.iterdir()):
            pending_dir.rmdir()
    except OSError:
        pass
    return True


def stage_roll_forward_action(
    *,
    parent_id: str,
    action: str,
    summary: str,
    diff_preview: str,
    base_ir_sha256: str,
    payload: dict[str, Any],
    created_at: str | None = None,
) -> PendingAction:
    """Stage a durable roll-forward or module-reopen preview without touching ``versions/N/``.

    Stored outside ``Essay-writer/<module>/`` so frozen archived versions and module archive
    markers remain byte-for-byte untouched throughout preview, cancel, and refusal flows.
    """
    return _stage_workspace_action(
        dirname=_ROLL_FORWARD_PENDING_DIRNAME,
        allowed_actions=ROLL_FORWARD_STAGED_ACTIONS,
        scope_id=parent_id,
        action=action,
        summary=summary,
        diff_preview=diff_preview,
        base_ir_sha256=base_ir_sha256,
        payload=payload,
        label="Roll-forward",
        created_at=created_at,
    )


def load_roll_forward_action(tx_id: str) -> PendingAction | None:
    """Load a staged non-mutating roll-forward preview by ``tx_id``, or return None."""
    return _load_workspace_action(
        tx_id,
        dirname=_ROLL_FORWARD_PENDING_DIRNAME,
        allowed_actions=ROLL_FORWARD_STAGED_ACTIONS,
        label="Roll-forward",
    )


def delete_roll_forward_action(tx_id: str) -> bool:
    """Remove a staged roll-forward preview cleanly without touching any essay folder."""
    return _delete_workspace_action(tx_id, dirname=_ROLL_FORWARD_PENDING_DIRNAME)


def cleanup_delete_preview_ledger(fp: Any) -> bool:
    """Safely remove a workspace ``.pending-delete/<fp>.json`` ledger if confined and not symlinked."""
    if not isinstance(fp, str):
        return False
    cleaned = fp.strip().casefold()
    if not _PREVIEW_FP_RE.fullmatch(cleaned):
        return False
    ws_root = workspace_root()
    pending_dir = ws_root / _DELETE_PREVIEW_DIRNAME
    target = pending_dir / f"{cleaned}.json"
    if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
        return False
    if not target.is_file():
        return False
    target.unlink(missing_ok=True)
    try:
        if pending_dir.is_dir() and not any(pending_dir.iterdir()):
            pending_dir.rmdir()
    except OSError:
        pass
    return True


_MODULE_DELETE_CLAIM_LOCK = threading.Lock()


def _sha256_file_bytes(path: Path) -> str:
    if is_link(path):
        raise OSError(f"Refusing to hash symbolic link: {path}")
    lstat_st = path.lstat()
    if stat.S_ISLNK(lstat_st.st_mode):
        raise OSError(f"Refusing to hash symbolic link: {path}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags)
    try:
        fst = os.fstat(fd)
        if not os.path.samestat(lstat_st, fst):
            raise OSError(f"Refusing to hash replaced file: {path}")
        if not stat.S_ISREG(fst.st_mode):
            raise OSError(f"Refusing to hash non-regular file: {path}")
        handle = os.fdopen(fd, "rb")
        fd = -1
        digest = hashlib.sha256()
        with handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest()
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _tree_digest_entries(root: Path, base_root: Path) -> list[dict[str, Any]]:
    """Hash relative paths, sizes, sha256 digests, and symlink markers without following symlinks."""
    if not root.exists() and not root.is_symlink():
        return []
    if path_has_symlink_from(root, base_root) or root.is_symlink():
        target = os.readlink(root) if root.is_symlink() else "ancestor"
        return [{"path": ".", "symlink": True, "target": target}]

    def _raise_walk_error(exc: OSError) -> None:
        raise exc

    entries: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_raise_walk_error):
        dir_p = Path(dirpath)
        dirnames.sort()
        filenames.sort()
        for dname in list(dirnames):
            full_d = dir_p / dname
            rel_d = full_d.relative_to(root).as_posix()
            if full_d.is_symlink():
                entries.append({"path": rel_d, "symlink": True, "target": os.readlink(full_d)})
        for fname in filenames:
            full_f = dir_p / fname
            rel_f = full_f.relative_to(root).as_posix()
            if full_f.is_symlink():
                entries.append({"path": rel_f, "symlink": True, "target": os.readlink(full_f)})
            else:
                st = full_f.stat()
                entries.append(
                    {
                        "path": rel_f,
                        "symlink": False,
                        "size": st.st_size,
                        "sha256": _sha256_file_bytes(full_f),
                    }
                )
    entries.sort(key=lambda item: str(item["path"]))
    return entries


def _local_files_digest_entries(local_files: Sequence[str] | None) -> list[dict[str, Any]]:
    if not local_files:
        return []
    entries: list[dict[str, Any]] = []
    for raw in sorted(set(str(p) for p in local_files)):
        path = Path(raw)
        if path.is_symlink():
            entries.append({"path": raw, "symlink": True, "target": os.readlink(path)})
        elif path.is_file():
            st = path.stat()
            entries.append(
                {
                    "path": raw,
                    "exists": True,
                    "symlink": False,
                    "size": st.st_size,
                    "sha256": _sha256_file_bytes(path),
                }
            )
        else:
            entries.append({"path": raw, "exists": path.exists(), "symlink": False})
    return entries


def module_delete_snapshot_sha256(
    module: str,
    *,
    local_files: Sequence[str] | None = None,
) -> str:
    """Compute a fail-closed snapshot hash covering sequence DBs, uploads, KB1, and local files."""
    clean_module = module.strip()
    if sequence_number(clean_module) is not None or essay_id_error(clean_module) is not None:
        raise ValueError(f"Invalid module code for delete snapshot: {module!r}")
    ws_root = workspace_root()
    kb_root = kb1_root()
    seq_entries: list[dict[str, Any]] = []
    for num in sequence_numbers(clean_module):
        seq_id = f"{clean_module}-{num}"
        seq_folder = sequence_dir(clean_module, num)
        ro = SequenceStore.open_readonly(seq_id)
        if ro.exists():
            if ro.db_path.is_symlink() or path_has_symlink_from(ro.db_path, ws_root):
                raise OSError(f"Refusing to snapshot symlinked database for {seq_id}.")
            ms = ro.load_latest_manuscript()
            ir_sha = ms.ir_sha256 if ms is not None else ""
            wal_path = ro.db_path.with_name(f"{ro.db_path.name}-wal")
            if wal_path.is_symlink() or path_has_symlink_from(wal_path, ws_root):
                raise OSError(f"Refusing to snapshot symlinked WAL file for {seq_id}.")
            wal_sha = _sha256_file_bytes(wal_path) if wal_path.is_file() else ""
            seq_entries.append(
                {
                    "essay_id": seq_id,
                    "db_exists": True,
                    "ir_sha256": ir_sha,
                    "db_sha256": _sha256_file_bytes(ro.db_path),
                    "wal_sha256": wal_sha,
                }
            )
        else:
            seq_entries.append(
                {
                    "essay_id": seq_id,
                    "db_exists": False,
                    "entries": _tree_digest_entries(seq_folder, ws_root),
                }
            )
    return content_sha256(
        {
            "module": clean_module,
            "sequences": seq_entries,
            "uploads": _tree_digest_entries(uploads_dir(clean_module), ws_root),
            "kb1": _tree_digest_entries(kb1_module_dir(clean_module), kb_root),
            "local_files": _local_files_digest_entries(local_files),
        }
    )


def stage_module_delete_action(
    *,
    module: str,
    summary: str,
    diff_preview: str,
    base_ir_sha256: str,
    payload: dict[str, Any],
    created_at: str | None = None,
) -> PendingAction:
    """Stage a durable whole-module delete preview outside ``Essay-writer/<module>/``."""
    clean_module = module.strip() if isinstance(module, str) else ""
    if sequence_number(clean_module) is not None or essay_id_error(clean_module) is not None:
        raise ValueError(f"Invalid module code for delete preview: {module!r}")
    return _stage_workspace_action(
        dirname=_MODULE_DELETE_PENDING_DIRNAME,
        allowed_actions=MODULE_DELETE_STAGED_ACTIONS,
        scope_id=clean_module,
        action="delete_module",
        summary=summary,
        diff_preview=diff_preview,
        base_ir_sha256=base_ir_sha256,
        payload=payload,
        label="Module delete",
        created_at=created_at,
    )


def load_module_delete_action(tx_id: str) -> PendingAction | None:
    """Load a staged whole-module delete preview by ``tx_id``, or return None."""
    return _load_workspace_action(
        tx_id,
        dirname=_MODULE_DELETE_PENDING_DIRNAME,
        allowed_actions=MODULE_DELETE_STAGED_ACTIONS,
        label="Module delete",
    )


def delete_module_delete_action(tx_id: str) -> bool:
    """Remove a staged whole-module delete preview cleanly without touching any module folder."""
    return _delete_workspace_action(tx_id, dirname=_MODULE_DELETE_PENDING_DIRNAME)


def resolve_module_delete_action[T](
    tx_id: str,
    *,
    expected_module: str,
    current_snapshot_sha256: str,
    decision: ConfirmDecision,
    on_confirm: Callable[[dict[str, Any]], T],
) -> ConfirmResolution[T]:
    """Resolve a staged whole-module delete preview with strict module and snapshot checks."""
    if decision not in ("confirm", "discard"):
        raise ValueError(f"decision must be 'confirm' or 'discard', got {decision!r}")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return ConfirmResolution(
            status="missing",
            tx_id=str(tx_id),
            message="No preview ID was supplied. Preview the delete request again to continue.",
        )

    cleaned_tx_id = tx_id.strip()
    pending = load_module_delete_action(cleaned_tx_id)
    if pending is None or str(pending.payload.get("module") or "") != expected_module:
        return ConfirmResolution(
            status="missing",
            tx_id=cleaned_tx_id,
            message="That preview is no longer waiting. Preview the delete request again to continue.",
        )

    preview_fp = pending.payload.get("internal_preview_fp")
    if decision == "discard":
        delete_module_delete_action(cleaned_tx_id)
        cleanup_delete_preview_ledger(preview_fp)
        return ConfirmResolution(
            status="discarded",
            tx_id=cleaned_tx_id,
            action=pending,
            message=f"Cancelled: kept {expected_module} as it is. Nothing was changed.",
        )

    if pending.base_ir_sha256 != current_snapshot_sha256:
        delete_module_delete_action(cleaned_tx_id)
        cleanup_delete_preview_ledger(preview_fp)
        return ConfirmResolution(
            status="stale",
            tx_id=cleaned_tx_id,
            action=pending,
            message=(
                f"{expected_module} changed since this delete preview was created, so the old "
                "preview was cleared. Preview the delete request again to continue."
            ),
        )

    ws_root = workspace_root()
    pending_dir = _workspace_pending_dir(_MODULE_DELETE_PENDING_DIRNAME)
    target = pending_dir / f"{cleaned_tx_id}.json"
    claim_path = pending_dir / f".claimed-{cleaned_tx_id}-{os.getpid()}-{secrets.token_hex(4)}.json"
    if path_has_symlink_from(pending_dir, ws_root) or path_has_symlink_from(target, ws_root):
        raise OSError("Module delete preview folder cannot be or sit inside a symlink.")
    with _MODULE_DELETE_CLAIM_LOCK:
        if not target.is_file():
            return ConfirmResolution(
                status="missing",
                tx_id=cleaned_tx_id,
                message="That preview is no longer waiting. Preview the delete request again to continue.",
            )
        try:
            atomic_replace(target, claim_path)
        except FileNotFoundError:
            return ConfirmResolution(
                status="missing",
                tx_id=cleaned_tx_id,
                message="That preview is no longer waiting. Preview the delete request again to continue.",
            )

    unwrapped_payload = pending.to_dict()["payload"]
    try:
        result = on_confirm(unwrapped_payload)
    finally:
        claim_path.unlink(missing_ok=True)
        cleanup_delete_preview_ledger(preview_fp)
        try:
            if pending_dir.is_dir() and not any(pending_dir.iterdir()):
                pending_dir.rmdir()
        except OSError:
            pass
    return ConfirmResolution(
        status="confirmed",
        tx_id=pending.tx_id,
        action=pending,
        result=result,
        message=f"Deleted {expected_module}.",
    )


def resolve_roll_forward_action[T](
    tx_id: str,
    *,
    expected_parent_id: str,
    current_ir_sha256: str,
    decision: ConfirmDecision,
    on_confirm: Callable[[dict[str, Any]], T],
) -> ConfirmResolution[T]:
    """Resolve a non-mutating staged roll-forward/reopen preview with zero writes to ``versions/N``."""
    if decision not in ("confirm", "discard"):
        raise ValueError(f"decision must be 'confirm' or 'discard', got {decision!r}")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return ConfirmResolution(
            status="missing",
            tx_id=str(tx_id),
            message="No preview ID was supplied. Start the new version request again to continue.",
        )

    cleaned_tx_id = tx_id.strip()
    pending = load_roll_forward_action(cleaned_tx_id)
    if pending is None or str(pending.payload.get("parent_id") or "") != expected_parent_id:
        return ConfirmResolution(
            status="missing",
            tx_id=cleaned_tx_id,
            message="That preview is no longer waiting. Start the new version request again to continue.",
        )

    if pending.base_ir_sha256 != current_ir_sha256:
        delete_roll_forward_action(cleaned_tx_id)
        return ConfirmResolution(
            status="stale",
            tx_id=cleaned_tx_id,
            action=pending,
            message=(
                "Your essay changed since this preview was created, so the old preview was "
                "cleared. Start the new version request again to continue."
            ),
        )

    if decision == "discard":
        delete_roll_forward_action(cleaned_tx_id)
        return ConfirmResolution(
            status="discarded",
            tx_id=cleaned_tx_id,
            action=pending,
            message=f"Cancelled: kept {expected_parent_id} as it is. Nothing was changed.",
        )

    unwrapped_payload = pending.to_dict()["payload"]
    try:
        result = on_confirm(unwrapped_payload)
    finally:
        delete_roll_forward_action(cleaned_tx_id)
    return ConfirmResolution(
        status="confirmed",
        tx_id=pending.tx_id,
        action=pending,
        result=result,
        message=f"Confirmed: {pending.summary}.",
    )
