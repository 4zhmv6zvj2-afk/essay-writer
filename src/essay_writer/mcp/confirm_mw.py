"""Central transaction & confirmation middleware backed by ``sequence.db``.

Replaces scattered per-tool ``.drafts/`` files with one durable ``pending_tx`` layer
featuring zero time-based expiry (invalidated only when ``base_ir_sha256`` changes),
plus durable workspace-scoped previews for roll-forward and whole-module deletes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.domain.ir import PendingAction, content_sha256
from essay_writer.mcp.tx_durability import (
    make_workspace_claim_hooks,
    remove_empty_dir,
    restore_pending_tx_if_recoverable,
    roll_forward_child_exists,
    sweep_stale_claimed_files,
)
from essay_writer.mcp.tx_snapshots import cleanup_delete_preview_ledger
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.paths import (
    essay_id_error,
    path_has_symlink_from,
    sequence_number,
    workspace_root,
)

ROLL_FORWARD_STAGED_ACTIONS: Final[frozenset[str]] = frozenset(
    {"roll_forward", "reopen_module_roll_forward"}
)
MODULE_DELETE_STAGED_ACTIONS: Final[frozenset[str]] = frozenset({"delete_module"})
_ROLL_FORWARD_PENDING_DIRNAME: Final[str] = ".pending-rollforward"
_MODULE_DELETE_PENDING_DIRNAME: Final[str] = ".pending-module-delete"
_TX_ID_RE: Final[re.Pattern[str]] = re.compile(r"^tx-[0-9a-f]{16}$")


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


@dataclass(frozen=True)
class _PendingTxLifecycle[T]:
    load: Callable[[str], PendingAction | None]
    discard: Callable[[str, PendingAction], object]
    stale: Callable[[str, PendingAction], object]
    missing_id_message: str
    missing_message: str
    stale_message: str
    discard_message: Callable[[PendingAction], str]
    confirm_message: Callable[[PendingAction], str]
    expected_sha256: str
    missing_resolution: Callable[[str], ConfirmResolution[T] | None] | None = None
    matches_scope: Callable[[PendingAction], bool] | None = None
    is_stale: Callable[[PendingAction], bool] | None = None
    discard_before_stale: bool = False
    claim: Callable[[str, PendingAction], bool] | None = None
    on_confirm_error: Callable[[str, PendingAction, Exception], object] | None = None
    cleanup_after_confirm: Callable[[str, PendingAction], object] | None = None
    finalize_confirmed: Callable[[str, PendingAction, T], ConfirmResolution[T]] | None = None


def _resolve_tx_lifecycle[T](
    tx_id: str,
    *,
    decision: ConfirmDecision,
    on_confirm: Callable[[dict[str, Any]], T],
    lifecycle: _PendingTxLifecycle[T],
) -> ConfirmResolution[T]:
    if decision not in ("confirm", "discard"):
        raise ValueError(f"decision must be 'confirm' or 'discard', got {decision!r}")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return ConfirmResolution(
            status="missing",
            tx_id=str(tx_id),
            message=lifecycle.missing_id_message,
        )

    cleaned_tx_id = tx_id.strip()
    pending = lifecycle.load(cleaned_tx_id)
    if pending is None:
        if lifecycle.missing_resolution is not None:
            special = lifecycle.missing_resolution(cleaned_tx_id)
            if special is not None:
                return special
        return ConfirmResolution(
            status="missing",
            tx_id=cleaned_tx_id,
            message=lifecycle.missing_message,
        )
    if lifecycle.matches_scope is not None and not lifecycle.matches_scope(pending):
        return ConfirmResolution(
            status="missing",
            tx_id=cleaned_tx_id,
            message=lifecycle.missing_message,
        )

    def _handle_discard() -> ConfirmResolution[T]:
        lifecycle.discard(cleaned_tx_id, pending)
        return ConfirmResolution(
            status="discarded",
            tx_id=cleaned_tx_id,
            action=pending,
            message=lifecycle.discard_message(pending),
        )

    def _handle_stale() -> ConfirmResolution[T]:
        lifecycle.stale(cleaned_tx_id, pending)
        return ConfirmResolution(
            status="stale",
            tx_id=cleaned_tx_id,
            action=pending,
            message=lifecycle.stale_message,
        )

    def _is_stale_pending() -> bool:
        return pending.base_ir_sha256 != lifecycle.expected_sha256 or (
            lifecycle.is_stale is not None and lifecycle.is_stale(pending)
        )

    if lifecycle.discard_before_stale:
        if decision == "discard":
            return _handle_discard()
        if _is_stale_pending():
            return _handle_stale()
    else:
        if _is_stale_pending():
            return _handle_stale()
        if decision == "discard":
            return _handle_discard()

    if lifecycle.claim is not None and not lifecycle.claim(cleaned_tx_id, pending):
        return ConfirmResolution(
            status="missing",
            tx_id=cleaned_tx_id,
            message=lifecycle.missing_message,
        )

    unwrapped_payload = pending.to_dict()["payload"]
    try:
        result = on_confirm(unwrapped_payload)
    except Exception as exc:
        if lifecycle.on_confirm_error is not None:
            lifecycle.on_confirm_error(cleaned_tx_id, pending, exc)
        raise
    finally:
        if lifecycle.cleanup_after_confirm is not None:
            lifecycle.cleanup_after_confirm(cleaned_tx_id, pending)

    if lifecycle.finalize_confirmed is not None:
        return lifecycle.finalize_confirmed(cleaned_tx_id, pending, result)
    return ConfirmResolution(
        status="confirmed",
        tx_id=pending.tx_id,
        action=pending,
        result=result,
        message=lifecycle.confirm_message(pending),
    )


def resolve_pending_action[T](
    store: SequenceStore,
    tx_id: str,
    *,
    decision: ConfirmDecision,
    on_confirm: Callable[[dict[str, Any]], T],
) -> ConfirmResolution[T]:
    """Resolve a staged ``PendingAction`` with strict ``base_ir_sha256`` freshness checks."""
    current_ir = _current_ir_sha256(store)
    claimed_action: list[PendingAction] = []

    def _missing_if_invalidated(cleaned_tx_id: str) -> ConfirmResolution[T] | None:
        if not _was_invalidated_by_ir_change(store, cleaned_tx_id, current_ir):
            return None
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

    def _record_stale(cleaned_tx_id: str, pending: PendingAction) -> None:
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

    def _claim_db_tx(cleaned_tx_id: str, _pending: PendingAction) -> bool:
        consumed = store.consume_pending_tx(cleaned_tx_id)
        if consumed is None:
            return False
        claimed_action.append(consumed)
        return True

    def _finalize(_cleaned_tx_id: str, pending: PendingAction, result: T) -> ConfirmResolution[T]:
        resolved_action = claimed_action[0] if claimed_action else pending
        if not store.db_path.parent.exists() or not store.db_path.exists():
            return ConfirmResolution(
                status="confirmed",
                tx_id=resolved_action.tx_id,
                action=resolved_action,
                result=result,
                message=f"Confirmed: {resolved_action.summary}.",
            )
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

    return _resolve_tx_lifecycle(
        tx_id,
        decision=decision,
        on_confirm=on_confirm,
        lifecycle=_PendingTxLifecycle(
            load=store.load_pending_tx,
            discard=lambda cleaned_tx_id, _p: store.discard_pending_tx(cleaned_tx_id),
            stale=_record_stale,
            missing_id_message="No preview ID was supplied. Create a fresh preview before confirming.",
            missing_message="That preview is no longer waiting. Generate a fresh preview to continue.",
            stale_message=(
                "Your draft changed since this preview was created, so the old preview was "
                "discarded. Generate a fresh preview before saving."
            ),
            discard_message=lambda pending: (
                f"Discarded the preview ({pending.summary}). Nothing was changed."
            ),
            confirm_message=lambda pending: f"Saved: {pending.summary}.",
            expected_sha256=current_ir,
            missing_resolution=_missing_if_invalidated,
            claim=_claim_db_tx,
            on_confirm_error=lambda _tid, _p, exc: restore_pending_tx_if_recoverable(
                store, claimed_action, exc
            ),
            finalize_confirmed=_finalize,
        ),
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
    sweep_stale_claimed_files(pending_dir, ws_root)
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
    sweep_stale_claimed_files(pending_dir, ws_root)
    if not target.is_file():
        return False
    target.unlink(missing_ok=True)
    remove_empty_dir(pending_dir)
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

    def _discard_with_ledger(cleaned_tx_id: str, pending: PendingAction) -> None:
        delete_module_delete_action(cleaned_tx_id)
        cleanup_delete_preview_ledger(pending.payload.get("internal_preview_fp"))

    claim_fn, cleanup_fn = make_workspace_claim_hooks(
        _MODULE_DELETE_PENDING_DIRNAME,
        "Module delete",
        after_cleanup=lambda p: cleanup_delete_preview_ledger(p.payload.get("internal_preview_fp")),
    )
    return _resolve_tx_lifecycle(
        tx_id,
        decision=decision,
        on_confirm=on_confirm,
        lifecycle=_PendingTxLifecycle(
            load=load_module_delete_action,
            matches_scope=lambda pending: (
                str(pending.payload.get("module") or "") == expected_module
            ),
            discard=_discard_with_ledger,
            stale=_discard_with_ledger,
            missing_id_message="No preview ID was supplied. Preview the delete request again to continue.",
            missing_message="That preview is no longer waiting. Preview the delete request again to continue.",
            stale_message=(
                f"{expected_module} changed since this delete preview was created, so the old "
                "preview was cleared. Preview the delete request again to continue."
            ),
            discard_message=lambda _pending: (
                f"Cancelled: kept {expected_module} as it is. Nothing was changed."
            ),
            confirm_message=lambda _pending: f"Deleted {expected_module}.",
            expected_sha256=current_snapshot_sha256,
            discard_before_stale=True,
            claim=claim_fn,
            cleanup_after_confirm=cleanup_fn,
        ),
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
    claim_fn, cleanup_fn = make_workspace_claim_hooks(
        _ROLL_FORWARD_PENDING_DIRNAME,
        "Roll-forward",
    )
    return _resolve_tx_lifecycle(
        tx_id,
        decision=decision,
        on_confirm=on_confirm,
        lifecycle=_PendingTxLifecycle(
            load=load_roll_forward_action,
            matches_scope=lambda pending: (
                str(pending.payload.get("parent_id") or "") == expected_parent_id
            ),
            is_stale=roll_forward_child_exists,
            discard=lambda cleaned_tx_id, _p: delete_roll_forward_action(cleaned_tx_id),
            stale=lambda cleaned_tx_id, _p: delete_roll_forward_action(cleaned_tx_id),
            missing_id_message="No preview ID was supplied. Start the new version request again to continue.",
            missing_message="That preview is no longer waiting. Start the new version request again to continue.",
            stale_message=(
                "Your essay changed since this preview was created, so the old preview was "
                "cleared. Start the new version request again to continue."
            ),
            discard_message=lambda _pending: (
                f"Cancelled: kept {expected_parent_id} as it is. Nothing was changed."
            ),
            confirm_message=lambda pending: f"Confirmed: {pending.summary}.",
            expected_sha256=current_ir_sha256,
            claim=claim_fn,
            cleanup_after_confirm=cleanup_fn,
        ),
    )
