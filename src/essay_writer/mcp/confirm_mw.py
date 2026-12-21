"""Central transaction & confirmation middleware backed by ``sequence.db``.

Replaces scattered per-tool ``.drafts/`` files with one durable ``pending_tx`` layer
featuring zero time-based expiry (invalidated only when ``base_ir_sha256`` changes)
and dual-era MCP ``2025-11-25`` + ``2026-07-28`` capability-gated Form Elicitation
with clean structured fallback.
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

from mcp import types

from essay_writer.domain.ir import PendingAction, content_sha256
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
from essay_writer.workspace.ui_language import (
    UiLanguage,
    load_ui_language,
    normalize_ui_language,
)

MIN_PROTOCOL_VERSION: Final[str] = "2025-11-25"
SUPPORTED_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = ("2026-07-28", "2025-11-25")
MRTR_CONFIRM_INPUT_KEY: Final[str] = "confirm"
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


def _safe_payload_str(payload: Mapping[str, Any], key: str, *, max_chars: int = 80) -> str:
    raw = payload.get(key)
    return sanitize_popup_line(raw, max_chars=max_chars) if isinstance(raw, str) else ""


def _localized_pending_display(pending: PendingAction, lang: UiLanguage) -> tuple[str, str]:
    """Localize English-staged popup bodies when displaying in a non-English UI language."""
    summary = pending.summary
    preview = pending.diff_preview.strip()
    if lang == "en":
        return summary, preview

    payload = pending.payload if isinstance(pending.payload, Mapping) else {}
    if pending.action == "approve_plan":
        reloc = relocalize_approve_plan_body(lang=lang, summary=summary, diff_preview=preview)
        if reloc is not None:
            return reloc

    if pending.action == "approve_draft":
        reloc = relocalize_approve_draft_body(lang=lang, summary=summary, diff_preview=preview)
        if reloc is not None:
            return reloc

    if pending.action == "writing_sheet_skip":
        is_english_staged = summary.startswith(
            "Skip the Micro Writing Sheet"
        ) or preview.startswith("You can skip the short Micro Writing Sheet")
        if is_english_staged:
            reason = _safe_payload_str(payload, "reason", max_chars=180)
            loc_summary, loc_lines = writing_sheet_skip_popup_body(lang=lang, reason=reason)
            return loc_summary, "\n".join(loc_lines)

    if pending.action in ("delete_project", "delete_module"):
        is_english_staged = summary.startswith("Delete ") or preview.startswith("Will delete ")
        if is_english_staged:
            module = _safe_payload_str(payload, "module", max_chars=80)
            loc_summary, loc_preview = delete_popup_body(
                lang=lang,
                module=module,
                version=payload.get("version"),
                is_module=(pending.action == "delete_module"),
                scope_preview=preview,
            )
            return loc_summary, loc_preview

    if pending.action == "restore_backup":
        is_english_staged = (
            summary.startswith("Restore ")
            or preview.startswith("Restore verified backup snapshot")
            or preview.startswith("Restore the verified backup")
        )
        if is_english_staged:
            essay_id = _safe_payload_str(payload, "essay_id", max_chars=80)
            loc_summary, loc_preview = restore_backup_popup_body(
                lang=lang,
                essay_id=essay_id,
                created_at=payload.get("created_at"),
            )
            return loc_summary, loc_preview

    if pending.action == "roll_forward":
        is_english_staged = preview.startswith("Parent version:") or summary.startswith(
            ("Version ", "Your finished essay")
        )
        if is_english_staged:
            parent_num = _safe_positive_int(payload.get("parent_num"), 1)
            child_num = _safe_positive_int(payload.get("child_num"), 2)
            fresh_start = payload.get("fresh_start") is True
            parent_archived = bool(payload.get("parent_archived", True))
            raw_target = payload.get("target_stage")
            target_stage = (
                1
                if (
                    isinstance(raw_target, int)
                    and not isinstance(raw_target, bool)
                    and raw_target == 1
                )
                else 2
            )
            loc_summary, loc_lines = roll_forward_popup_body(
                lang=lang,
                parent_id=_safe_payload_str(payload, "parent_id", max_chars=80),
                parent_num=parent_num,
                child_id=_safe_payload_str(payload, "child_id", max_chars=80),
                child_num=child_num,
                target_stage=target_stage if fresh_start else 4,
                fresh_start=fresh_start,
                parent_archived=parent_archived,
                edited_docx_name=_safe_payload_str(payload, "edited_docx_name", max_chars=80),
            )
            return (
                loc_summary if summary.startswith(("Version ", "Your finished essay")) else summary,
                "\n".join(loc_lines) if preview.startswith("Parent version:") else preview,
            )

    if pending.action == "reopen_module_roll_forward":
        is_english_staged = "is archived. Confirm to reopen" in summary or preview.startswith(
            "Module "
        )
        if is_english_staged:
            module = _safe_payload_str(payload, "module", max_chars=80) or default_module_label(
                lang
            )
            parent_num = _safe_positive_int(payload.get("parent_num"), 1)
            child_num = _safe_positive_int(payload.get("child_num"), 2)
            fresh_start = payload.get("fresh_start") is True
            raw_stage = payload.get("target_stage")
            allowed_stages = (1, 2) if fresh_start else (1, 2, 3, 4)
            default_stage = 2 if fresh_start else 4
            stage_num = (
                raw_stage
                if (
                    isinstance(raw_stage, int)
                    and not isinstance(raw_stage, bool)
                    and raw_stage in allowed_stages
                )
                else default_stage
            )
            loc_summary, _, loc_lines = reopen_module_popup_body(
                lang=lang,
                module=module,
                parent_id=_safe_payload_str(payload, "parent_id", max_chars=80),
                parent_num=parent_num,
                child_id=_safe_payload_str(payload, "child_id", max_chars=80),
                child_num=child_num,
                target_stage=stage_num,
                fresh_start=fresh_start,
                edited_docx_name=_safe_payload_str(payload, "edited_docx_name", max_chars=80),
            )
            return loc_summary, "\n".join(loc_lines)

    safe_summary = sanitize_popup_line(summary, max_chars=400)
    safe_preview = "\n".join(
        cleaned
        for raw_ln in preview.splitlines()[:64]
        if (cleaned := sanitize_popup_line(raw_ln, max_chars=400))
    )
    return safe_summary, safe_preview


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

    if pending.action == "roll_forward":
        parent_num = _safe_positive_int(pending.payload.get("parent_num"), 1)
        child_num = _safe_positive_int(pending.payload.get("child_num"), 2)
        from_docx = bool(pending.payload.get("from_docx"))
        fresh_start = pending.payload.get("fresh_start") is True
        parent_archived = bool(pending.payload.get("parent_archived", True))
        raw_target = pending.payload.get("target_stage")
        target_stage = (
            1
            if (
                isinstance(raw_target, int) and not isinstance(raw_target, bool) and raw_target == 1
            )
            else 2
        )
        rf_copy = roll_forward_popup_copy(
            lang=lang,
            parent_num=parent_num,
            child_num=child_num,
            from_docx=from_docx,
            fresh_start=fresh_start,
            parent_archived=parent_archived,
            target_stage=target_stage,
        )
        message = (
            f"{rf_copy.header}\n\n{rf_copy.lead}\n\n{preview_excerpt}"
            if preview_excerpt
            else f"{rf_copy.header}\n\n{rf_copy.lead}"
        )
        raw_params: dict[str, Any] = {
            "mode": "form",
            "message": message,
            "requestedSchema": {
                "type": "object",
                "properties": {
                    "decision": _titled_decision_schema(
                        title=rf_copy.decision_title,
                        description=rf_copy.decision_description,
                        confirm_title=rf_copy.confirm_title,
                        discard_title=rf_copy.discard_title,
                    ),
                    "other_stage": {
                        "type": "string",
                        "title": rf_copy.other_stage_title,
                        "description": rf_copy.other_stage_description,
                    },
                },
                "required": ["decision"],
            },
        }
    elif pending.action == "reopen_module_roll_forward":
        module = _safe_payload_str(pending.payload, "module", max_chars=80) or default_module_label(
            lang
        )
        parent_num = _safe_positive_int(pending.payload.get("parent_num"), 1)
        child_num = _safe_positive_int(pending.payload.get("child_num"), 2)
        fresh_start = pending.payload.get("fresh_start") is True
        reopen_copy = reopen_module_popup_copy(
            lang=lang,
            module=module,
            parent_num=parent_num,
            child_num=child_num,
            fresh_start=fresh_start,
        )
        message = (
            f"{reopen_copy.header}\n\n{display_summary}\n\n{preview_excerpt}"
            if preview_excerpt
            else f"{reopen_copy.header}\n\n{display_summary}"
        )
        raw_params = {
            "mode": "form",
            "message": message,
            "requestedSchema": {
                "type": "object",
                "properties": {
                    "decision": _titled_decision_schema(
                        title=reopen_copy.decision_title,
                        description=reopen_copy.decision_description,
                        confirm_title=reopen_copy.confirm_title,
                        discard_title=reopen_copy.discard_title,
                    ),
                    "other_stage": {
                        "type": "string",
                        "title": reopen_copy.other_stage_title,
                        "description": reopen_copy.other_stage_description,
                    },
                },
                "required": ["decision"],
            },
        }
    else:
        copy = checkpoint_popup_copy(pending.action, lang)
        if copy is not None:
            message = (
                f"{copy.header}\n\n{display_summary}\n\n{preview_excerpt}"
                if preview_excerpt
                else f"{copy.header}\n\n{display_summary}"
            )
            selected = copy
        else:
            message = (
                f"{display_summary}\n\n{preview_excerpt}"
                if preview_excerpt
                else generic_empty_message(display_summary, lang)
            )
            selected = generic_popup_copy(lang)

        confirm_title, discard_title = selected.option_titles
        raw_params = {
            "mode": "form",
            "message": message,
            "requestedSchema": {
                "type": "object",
                "properties": {
                    "decision": _titled_decision_schema(
                        title=selected.decision_title,
                        description=selected.decision_description,
                        confirm_title=confirm_title,
                        discard_title=discard_title,
                    ),
                    "note": {
                        "type": "string",
                        "title": selected.note_title,
                        "description": selected.note_description,
                    },
                },
                "required": ["decision"],
            },
        }

    decision_prop = raw_params["requestedSchema"]["properties"]["decision"]
    _validate_decision_schema(decision_prop)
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
            "diff_preview": fallback_preview if lang != "en" else pending.diff_preview,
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
    decision: ConfirmDecision | None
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

    if raw_action in {"decline", "cancel"}:
        return ElicitationOutcome(attempted=True, decision="discard")
    if raw_action == "accept":
        content = raw_content if isinstance(raw_content, Mapping) else {}
        decision_val = str(content.get("decision") or "").strip().casefold()
        note_val = str(content.get("note") or "").strip()
        other_stage_val = str(content.get("other_stage") or "").strip()
        if decision_val == "confirm":
            return ElicitationOutcome(
                attempted=True,
                decision="confirm",
                note=note_val,
                other_stage=other_stage_val,
            )
        if decision_val == "discard":
            return ElicitationOutcome(
                attempted=True,
                decision="discard",
                note=note_val,
                other_stage=other_stage_val,
            )
        return ElicitationOutcome(
            attempted=True,
            decision=None,
            note=note_val,
            other_stage=other_stage_val,
            fallback_reason="missing_decision",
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
