"""Central transaction & confirmation middleware backed by ``sequence.db``.

Replaces scattered per-tool ``.drafts/`` files with one durable ``pending_tx`` layer
featuring zero time-based expiry (invalidated only when ``base_ir_sha256`` changes)
and dual-era MCP ``2025-11-25`` + ``2026-07-28`` capability-gated Form Elicitation
with clean structured fallback.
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
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.paths import workspace_root

SUPPORTED_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = ("2026-07-28", "2025-11-25")
ROLL_FORWARD_STAGED_ACTIONS: Final[frozenset[str]] = frozenset(
    {"roll_forward", "reopen_module_roll_forward"}
)
_ROLL_FORWARD_PENDING_DIRNAME: Final[str] = ".pending-rollforward"
_TX_ID_RE: Final[re.Pattern[str]] = re.compile(r"^tx-[0-9a-f]{16}$")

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


def _extract_capabilities_mapping(
    client_capabilities: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    if client_capabilities is None:
        return None
    if not isinstance(client_capabilities, Mapping):
        return None
    # Support 2026-07-28 per-request `_meta.capabilities` as well as 2025-11-25 top-level caps.
    meta = client_capabilities.get("_meta")
    if isinstance(meta, Mapping) and isinstance(meta.get("capabilities"), Mapping):
        return meta["capabilities"]
    nested = client_capabilities.get("capabilities")
    if isinstance(nested, Mapping):
        return nested
    return client_capabilities


def supports_elicitation(client_capabilities: Mapping[str, Any] | None) -> bool:
    """Return True when the host declares Form-mode MCP elicitation (2025-11-25 / 2026-07-28)."""
    caps = _extract_capabilities_mapping(client_capabilities)
    if caps is None:
        return False
    raw = caps.get("elicitation")
    if raw is None or raw is False:
        return False
    if raw is True:
        return True
    if not isinstance(raw, Mapping):
        return False

    # Empty `{}` declares default form-mode elicitation per MCP 2025-11-25 compatibility rules.
    if len(raw) == 0:
        return True

    if "form" in raw:
        form_cap = raw["form"]
        return form_cap is not None and form_cap is not False

    # If only `url` mode is advertised (without `form`), Form-mode elicitation is unavailable.
    if "url" in raw:
        return False

    return True


@dataclass(frozen=True)
class _CheckpointPopupCopy:
    header: str
    decision_title: str
    decision_description: str
    enum_names: tuple[str, str]
    note_description: str


_CHECKPOINT_POPUP_COPY: Final[dict[str, _CheckpointPopupCopy]] = {
    "approve_plan": _CheckpointPopupCopy(
        header="Checkpoint 1 — Approve Essay Plan",
        decision_title="Plan approval",
        decision_description=(
            "Approve this essay plan to unlock drafting, or decline to make changes first."
        ),
        enum_names=("Approve plan and start drafting", "Not yet — request changes"),
        note_description="Optional feedback or requested changes to the plan.",
    ),
    "writing_sheet_skip": _CheckpointPopupCopy(
        header="Checkpoint 3 — Micro Writing Sheet",
        decision_title="Writing style sheet",
        decision_description=(
            "Skip the short Micro Writing Sheet and start drafting now, or cancel to fill one out first."
        ),
        enum_names=("Skip writing sheet and start drafting", "Cancel — fill writing sheet first"),
        note_description="Optional reason or voice preference.",
    ),
    "approve_draft": _CheckpointPopupCopy(
        header="Checkpoint 4 — Final Draft Approval",
        decision_title="Final draft approval",
        decision_description=(
            "Approve this reviewed draft to create your final Word file, or decline to request revisions."
        ),
        enum_names=("Approve final draft for Word export", "Not yet — request revisions"),
        note_description="Optional revision note if you want changes first.",
    ),
}


def _roll_forward_pending_dir() -> Path:
    return workspace_root() / _ROLL_FORWARD_PENDING_DIRNAME


def _path_has_symlink_from(path: Path, root: Path) -> bool:
    if root.is_symlink() or path.is_symlink():
        return True
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    if ".." in rel.parts:
        return True
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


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
    if action not in ROLL_FORWARD_STAGED_ACTIONS:
        raise ValueError(f"Unsupported roll-forward staged action: {action!r}")
    if not isinstance(payload, Mapping):
        raise TypeError(f"payload must be a mapping, got {type(payload).__name__}")
    tx_id = _deterministic_tx_id(
        parent_id,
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
    pending_dir = _roll_forward_pending_dir()
    target = pending_dir / f"{tx_id}.json"
    if _path_has_symlink_from(pending_dir, ws_root) or _path_has_symlink_from(target, ws_root):
        raise OSError("Roll-forward preview folder cannot be or sit inside a symlink.")
    refuse_repo_write(target)
    replace_text(
        target,
        json.dumps(pending.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        mkdir=True,
    )
    return pending


def load_roll_forward_action(tx_id: str) -> PendingAction | None:
    """Load a staged non-mutating roll-forward preview by ``tx_id``, or return None."""
    if not isinstance(tx_id, str):
        return None
    cleaned = tx_id.strip()
    if not _TX_ID_RE.fullmatch(cleaned):
        return None
    ws_root = workspace_root()
    pending_dir = _roll_forward_pending_dir()
    target = pending_dir / f"{cleaned}.json"
    if _path_has_symlink_from(pending_dir, ws_root) or _path_has_symlink_from(target, ws_root):
        raise OSError("Roll-forward preview folder cannot be or sit inside a symlink.")
    if not target.is_file():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        pending = PendingAction.from_dict(raw)
    except (OSError, ValueError, TypeError):
        return None
    if pending.tx_id != cleaned or pending.action not in ROLL_FORWARD_STAGED_ACTIONS:
        return None
    return pending


def delete_roll_forward_action(tx_id: str) -> bool:
    """Remove a staged roll-forward preview cleanly without touching any essay folder."""
    if not isinstance(tx_id, str):
        return False
    cleaned = tx_id.strip()
    if not _TX_ID_RE.fullmatch(cleaned):
        return False
    ws_root = workspace_root()
    pending_dir = _roll_forward_pending_dir()
    target = pending_dir / f"{cleaned}.json"
    if _path_has_symlink_from(pending_dir, ws_root) or _path_has_symlink_from(target, ws_root):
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


def build_elicitation_request(pending: PendingAction) -> dict[str, Any]:
    """Build an MCP ``elicitation/create`` Form-mode request with structured chat fallback."""
    if not isinstance(pending, PendingAction):
        raise TypeError(f"pending must be PendingAction, got {type(pending).__name__}")

    preview_excerpt = pending.diff_preview.strip()
    if len(preview_excerpt) > 600:
        preview_excerpt = preview_excerpt[:597].rstrip() + "..."

    if pending.action == "roll_forward":
        parent_num = pending.payload.get("parent_num") or 1
        child_num = pending.payload.get("child_num") or 2
        from_docx = bool(pending.payload.get("from_docx"))
        parent_archived = bool(pending.payload.get("parent_archived", True))
        if from_docx and parent_archived:
            lead = (
                f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
                f"I'll start Version {child_num} from your edited Word file — choose Stage 4 to check "
                "and review your edits, or type Stage 1 (brief), Stage 2 (sources and plan), or "
                "Stage 3 (drafting) in Other stage."
            )
        elif from_docx:
            lead = (
                f"Version {parent_num} stays untouched. I'll start Version {child_num} from your "
                "edited Word file — choose Stage 4 to check and review your edits, or type Stage 1 "
                "(brief), Stage 2 (sources and plan), or Stage 3 (drafting) in Other stage."
            )
        elif parent_archived:
            lead = (
                f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
                f"I'll start Version {child_num} from your saved essay — choose Stage 4 to check and "
                "revise your draft, or type Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 "
                "(drafting) in Other stage."
            )
        else:
            lead = (
                f"Version {parent_num} stays untouched. I'll start Version {child_num} from your "
                "saved essay — choose Stage 4 to check and revise your draft, or type Stage 1 "
                "(brief), Stage 2 (sources and plan), or Stage 3 (drafting) in Other stage."
            )
        header = f"Start Version {child_num}"
        message = (
            f"{header}\n\n{lead}\n\n{preview_excerpt}" if preview_excerpt else f"{header}\n\n{lead}"
        )
        return {
            "method": "elicitation/create",
            "params": {
                "mode": "form",
                "message": message,
                "requestedSchema": {
                    "type": "object",
                    "properties": {
                        "decision": {
                            "type": "string",
                            "title": "Starting stage",
                            "description": (
                                "Choose Stage 4 (Verify and revise) to check and review your edits, "
                                f"or cancel to keep Version {parent_num} as it is."
                            ),
                            "enum": ["confirm", "discard"],
                            "enumNames": [
                                "Stage 4 — Verify and revise (Recommended)",
                                f"Cancel — keep Version {parent_num} as it is",
                            ],
                        },
                        "other_stage": {
                            "type": "string",
                            "title": "Other stage (optional)",
                            "description": (
                                "Optional: leave blank for Stage 4, or type Stage 1 (brief), "
                                "Stage 2 (sources and plan), or Stage 3 (drafting). "
                                "Stage 5 (final Word export) is not allowed until edits are checked."
                            ),
                        },
                    },
                    "required": ["decision"],
                },
            },
            "fallback": {
                "tx_id": pending.tx_id,
                "action": pending.action,
                "summary": pending.summary,
                "diff_preview": pending.diff_preview,
                "base_ir_sha256": pending.base_ir_sha256,
                "created_at": pending.created_at,
            },
        }

    if pending.action == "reopen_module_roll_forward":
        module = str(pending.payload.get("module") or "this module")
        parent_num = pending.payload.get("parent_num") or 1
        child_num = pending.payload.get("child_num") or 2
        header = f"Reopen Archived Module — {module}"
        message = (
            f"{header}\n\n{pending.summary}\n\n{preview_excerpt}"
            if preview_excerpt
            else f"{header}\n\n{pending.summary}"
        )
        return {
            "method": "elicitation/create",
            "params": {
                "mode": "form",
                "message": message,
                "requestedSchema": {
                    "type": "object",
                    "properties": {
                        "decision": {
                            "type": "string",
                            "title": "Reopen archived module",
                            "description": (
                                f"Reopen {module} and start Version {child_num} while keeping "
                                f"Version {parent_num} permanently archived, or cancel to leave both untouched."
                            ),
                            "enum": ["confirm", "discard"],
                            "enumNames": [
                                f"Reopen {module} and start Version {child_num} (Recommended)",
                                f"Cancel — keep {module} and Version {parent_num} archived",
                            ],
                        },
                        "other_stage": {
                            "type": "string",
                            "title": "Other stage (optional)",
                            "description": (
                                "Optional: leave blank for the selected stage (default Stage 4), "
                                "or type Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 (drafting)."
                            ),
                        },
                    },
                    "required": ["decision"],
                },
            },
            "fallback": {
                "tx_id": pending.tx_id,
                "action": pending.action,
                "summary": pending.summary,
                "diff_preview": pending.diff_preview,
                "base_ir_sha256": pending.base_ir_sha256,
                "created_at": pending.created_at,
            },
        }

    copy = _CHECKPOINT_POPUP_COPY.get(pending.action)
    if copy is not None:
        message = (
            f"{copy.header}\n\n{pending.summary}\n\n{preview_excerpt}"
            if preview_excerpt
            else f"{copy.header}\n\n{pending.summary}"
        )
        decision_title = copy.decision_title
        decision_description = copy.decision_description
        enum_names = list(copy.enum_names)
        note_description = copy.note_description
    else:
        message = (
            f"{pending.summary}\n\n{preview_excerpt}"
            if preview_excerpt
            else f"Confirm this update: {pending.summary}"
        )
        decision_title = "Decision"
        decision_description = "Choose whether to save this change or discard the preview."
        enum_names = ["Confirm and save", "Discard preview"]
        note_description = "Optional note or brief edit instruction."

    return {
        "method": "elicitation/create",
        "params": {
            "mode": "form",
            "message": message,
            "requestedSchema": {
                "type": "object",
                "properties": {
                    "decision": {
                        "type": "string",
                        "title": decision_title,
                        "description": decision_description,
                        "enum": ["confirm", "discard"],
                        "enumNames": enum_names,
                    },
                    "note": {
                        "type": "string",
                        "title": "Optional note",
                        "description": note_description,
                    },
                },
                "required": ["decision"],
            },
        },
        "fallback": {
            "tx_id": pending.tx_id,
            "action": pending.action,
            "summary": pending.summary,
            "diff_preview": pending.diff_preview,
            "base_ir_sha256": pending.base_ir_sha256,
            "created_at": pending.created_at,
        },
    }


def build_confirmation_prompt(
    pending: PendingAction,
    client_capabilities: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return an elicitation payload when supported, or a clean chat fallback otherwise."""
    request = build_elicitation_request(pending)
    if supports_elicitation(client_capabilities):
        return {
            "mode": "elicitation",
            "elicitation": {
                "method": request["method"],
                "params": request["params"],
            },
            "pending": request["fallback"],
        }
    return {
        "mode": "chat_fallback",
        "pending": request["fallback"],
        "message": (f"Preview ready: {pending.summary}. Confirm to save or discard to cancel."),
    }


@dataclass(frozen=True)
class ElicitationOutcome:
    """Result of attempting live MCP Form Elicitation for a staged ``PendingAction``."""

    attempted: bool
    decision: ConfirmDecision | None
    note: str = ""
    other_stage: str = ""
    fallback_reason: str | None = None


async def attempt_form_elicitation(
    pending: PendingAction,
    *,
    session: Any | None,
    client_capabilities: Mapping[str, Any] | None = None,
    related_request_id: Any | None = None,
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

    request = build_elicitation_request(pending)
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
