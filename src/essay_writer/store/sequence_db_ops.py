"""SQLite transaction helpers for pruning, provenance queries, and compile/archive sealing.

Callers pass an active ``sqlite3.Connection`` from ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace as _replace_dc
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from essay_writer.domain.ir import ManuscriptIR, canonical_json
from essay_writer.store.sequence_codecs import (
    COMPILED_DELIVERABLES_META_KEY,
    COMPILED_IR_META_KEY,
    DRAFT_APPROVED_MANUAL_DIGEST_KEY,
    DRAFT_APPROVED_META_KEY,
    DRAFTING_REOPEN_REQUIRED_META_KEY,
    IR_BOUND_PENDING_ACTIONS,
    VALID_VERSION_ARCHIVE_REASONS,
    VERSION_ARCHIVED_AT_META_KEY,
    VERSION_ARCHIVED_IR_META_KEY,
    VERSION_ARCHIVED_META_KEY,
    VERSION_ARCHIVED_REASON_META_KEY,
    WRITING_SHEET_STATUS_META_KEY,
    ArchivedSequenceError,
    VersionArchiveReason,
    WritingSheetStatus,
    utc_now_iso,
)
from essay_writer.store.sequence_db_schema import lookup_expected_deliverable_sha256
from essay_writer.workspace.chat_fallback import clear_chat_fallback_markers
from essay_writer.workspace.durable import is_link
from essay_writer.workspace.paths import ARCHIVED_NAME, workspace_root

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

SingletonTable = Literal["contracts", "stylometric_profiles", "evidence_catalogs", "claim_graphs"]
SINGLETON_PAYLOAD_SQL: Final[dict[SingletonTable, str]] = {
    "contracts": "SELECT payload_json FROM contracts WHERE id = 1",
    "stylometric_profiles": "SELECT payload_json FROM stylometric_profiles WHERE id = 1",
    "evidence_catalogs": "SELECT payload_json FROM evidence_catalogs WHERE id = 1",
    "claim_graphs": "SELECT payload_json FROM claim_graphs WHERE id = 1",
}


class StoreSessionBase:
    """Shared typing contract and provenance helper inherited by ``SequenceStore`` mixins."""

    if TYPE_CHECKING:
        _essay_id: str
        _db_path: Path

        def _write_tx(
            self, *, _allow_archived_reset: bool = False
        ) -> AbstractContextManager[Any]: ...

        def _read_conn(self) -> AbstractContextManager[Any | None]: ...

    def _insert_provenance(
        self,
        conn: Any,
        *,
        event_type: str,
        actor: str,
        summary: str,
        details: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> int:
        ts = created_at or utc_now_iso()
        details_json = canonical_json(dict(details) if details is not None else {})
        cursor = conn.execute(
            """
            INSERT INTO provenance_events (event_type, actor, summary, details_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (event_type, actor, summary, details_json, ts),
        )
        return int(cursor.lastrowid or 0)


_IR_ACTION_PLACEHOLDERS: Final[str] = ", ".join("?" for _ in IR_BOUND_PENDING_ACTIONS)
_SELECT_ALL_PENDING_TX_SQL: Final[str] = "SELECT tx_id FROM pending_tx"
_DELETE_ALL_PENDING_TX_SQL: Final[str] = "DELETE FROM pending_tx"
_SELECT_ACTION_PENDING_TX_SQL: Final[str] = "SELECT tx_id FROM pending_tx WHERE action = ?"
_DELETE_ACTION_PENDING_TX_SQL: Final[str] = "DELETE FROM pending_tx WHERE action = ?"
_SELECT_STALE_IR_PENDING_TX_SQL: Final[str] = (
    "SELECT tx_id FROM pending_tx "  # noqa: S608
    "WHERE (base_ir_sha256 != '' AND base_ir_sha256 != ?) "
    f"OR (base_ir_sha256 = '' AND action IN ({_IR_ACTION_PLACEHOLDERS}))"
)
_DELETE_STALE_IR_PENDING_TX_SQL: Final[str] = (
    "DELETE FROM pending_tx "  # noqa: S608
    "WHERE (base_ir_sha256 != '' AND base_ir_sha256 != ?) "
    f"OR (base_ir_sha256 = '' AND action IN ({_IR_ACTION_PLACEHOLDERS}))"
)


def _delete_and_return_tx_ids(
    conn: Any,
    select_sql: str,
    delete_sql: str,
    params: Sequence[Any] = (),
) -> list[str]:
    tx_ids = [
        str(row[0])
        for row in conn.execute(select_sql, params).fetchall()
        if row and isinstance(row[0], str)
    ]
    if tx_ids:
        conn.execute(delete_sql, params)
    return tx_ids


def prune_pending_tx(conn: Any, *, action: str | None = None) -> list[str]:
    """Delete all or action-matched ``pending_tx`` rows and return pruned ``tx_id`` values."""
    if action is None:
        return _delete_and_return_tx_ids(
            conn, _SELECT_ALL_PENDING_TX_SQL, _DELETE_ALL_PENDING_TX_SQL
        )
    return _delete_and_return_tx_ids(
        conn, _SELECT_ACTION_PENDING_TX_SQL, _DELETE_ACTION_PENDING_TX_SQL, (action,)
    )


def prune_stale_ir_state(conn: Any, ir_sha256: str) -> list[str]:
    """Prune stale IR-bound ``pending_tx`` rows and outdated draft-approval/compile meta keys."""
    pruned = _delete_and_return_tx_ids(
        conn,
        _SELECT_STALE_IR_PENDING_TX_SQL,
        _DELETE_STALE_IR_PENDING_TX_SQL,
        (ir_sha256, *IR_BOUND_PENDING_ACTIONS),
    )
    conn.execute(
        "DELETE FROM meta WHERE key = ? AND value != ?",
        (DRAFT_APPROVED_META_KEY, ir_sha256),
    )
    conn.execute(
        "DELETE FROM meta WHERE key = ? AND value != ?",
        (COMPILED_IR_META_KEY, ir_sha256),
    )
    conn.execute(
        "DELETE FROM meta WHERE key = ? AND NOT EXISTS "
        "(SELECT 1 FROM meta WHERE key = ? AND value = ?)",
        (COMPILED_DELIVERABLES_META_KEY, COMPILED_IR_META_KEY, ir_sha256),
    )
    return pruned


def map_provenance_rows(rows: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    """Convert raw ``provenance_events`` query tuples into structured dictionaries."""
    return [
        {
            "id": int(ev_id),
            "event_type": str(ev_type),
            "actor": str(actor),
            "summary": str(summary),
            "details": json.loads(details_json),
            "created_at": str(created_at),
        }
        for ev_id, ev_type, actor, summary, details_json, created_at in rows
    ]


def fetch_all_provenance(conn: Any, *, limit: int | None = None) -> list[dict[str, Any]]:
    """Read ``provenance_events`` rows in ascending chronological order."""
    if limit is not None:
        rows = conn.execute(
            "SELECT id, event_type, actor, summary, details_json, created_at "
            "FROM provenance_events ORDER BY id ASC LIMIT ?",
            (limit,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, event_type, actor, summary, details_json, created_at "
            "FROM provenance_events ORDER BY id ASC"
        ).fetchall()
    return map_provenance_rows(rows)


def expected_compiled_deliverable_sha256(conn: Any, filename: str) -> str | None:
    """Return the recorded SHA-256 hex digest for ``filename`` on an active read connection."""
    compiled_raw = get_meta_tx(conn, COMPILED_IR_META_KEY)
    latest_ms_sha = latest_manuscript_sha_tx(conn)
    compiled_ir = compiled_raw.strip() if compiled_raw is not None else ""
    if not compiled_ir or (latest_ms_sha is not None and compiled_ir != latest_ms_sha.strip()):
        return None
    deliverables_raw = get_meta_tx(conn, COMPILED_DELIVERABLES_META_KEY)
    if deliverables_raw is None:
        return None
    parsed = json.loads(deliverables_raw)
    if not isinstance(parsed, dict):
        return None
    ev_row = conn.execute(
        "SELECT details_json FROM provenance_events WHERE event_type = 'compiled' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    ev_json = ev_row[0] if ev_row is not None and isinstance(ev_row[0], str) else None
    return lookup_expected_deliverable_sha256(
        parsed,
        filename,
        latest_ir_sha256=compiled_ir,
        compiled_event_details_json=ev_json,
    )


def prepare_compiled_deliverables(
    deliverables: Mapping[str, str] | None,
    deliverable_hashes: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Normalize deliverable path and SHA-256 maps for ``compiled_deliverables_json``."""
    deliverables_clean: dict[str, Any] = (
        {
            str(k): str(v)
            for k, v in deliverables.items()
            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        }
        if deliverables is not None
        else {}
    )
    if deliverable_hashes:
        hashes_clean = {
            str(k).strip(): str(v).strip()
            for k, v in deliverable_hashes.items()
            if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        }
        if hashes_clean:
            deliverables_clean["sha256"] = hashes_clean
    return deliverables_clean


def get_meta_tx(conn: Any, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row is not None else None


def set_meta_tx(conn: Any, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def set_meta_if_missing_tx(conn: Any, key: str, value: str) -> None:
    conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (key, value))


def delete_meta_tx(conn: Any, *keys: str) -> None:
    if not keys:
        return
    if len(keys) == 1:
        conn.execute("DELETE FROM meta WHERE key = ?", (keys[0],))
        return
    conn.executemany("DELETE FROM meta WHERE key = ?", [(k,) for k in keys])


def invalidate_review_compile_tx(conn: Any, *, extra_keys: Sequence[str] = ()) -> list[str]:
    delete_meta_tx(
        conn,
        *extra_keys,
        DRAFT_APPROVED_META_KEY,
        DRAFT_APPROVED_MANUAL_DIGEST_KEY,
        COMPILED_IR_META_KEY,
        COMPILED_DELIVERABLES_META_KEY,
    )
    return prune_pending_tx(conn, action="approve_draft")


def latest_manuscript_sha_tx(conn: Any) -> str | None:
    row = conn.execute(
        "SELECT ir_sha256 FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    return str(row[0]) if row is not None else None


def write_compiled_meta(
    conn: Any,
    target_sha: str,
    deliverables_clean: Mapping[str, Any],
) -> None:
    """Persist ``compiled_ir_sha256`` and ``compiled_deliverables_json`` inside an open tx."""
    set_meta_tx(conn, COMPILED_IR_META_KEY, target_sha)
    if deliverables_clean:
        set_meta_tx(conn, COMPILED_DELIVERABLES_META_KEY, canonical_json(dict(deliverables_clean)))
    else:
        delete_meta_tx(conn, COMPILED_DELIVERABLES_META_KEY)


def normalize_archive_reason(raw: str | None) -> VersionArchiveReason:
    """Return canonical archive reason, defaulting legacy missing values to ``compiled``."""
    return "superseded" if raw == "superseded" else "compiled"


def validate_archive_args(ir_sha256: str, reason: str) -> tuple[str, VersionArchiveReason]:
    """Validate archive seal arguments; compiled seals strictly require a non-empty IR hash."""
    if not isinstance(reason, str) or reason not in VALID_VERSION_ARCHIVE_REASONS:
        raise ValueError(
            f"reason must be one of {sorted(VALID_VERSION_ARCHIVE_REASONS)}, got {reason!r}"
        )
    valid_reason: VersionArchiveReason = "superseded" if reason == "superseded" else "compiled"
    if not isinstance(ir_sha256, str):
        raise ValueError("ir_sha256 must be a string.")
    target_sha = ir_sha256.strip()
    if valid_reason == "compiled" and not target_sha:
        raise ValueError("ir_sha256 must be a non-empty string.")
    return target_sha, valid_reason


def build_archive_provenance(
    essay_id: str,
    target_sha: str,
    *,
    now: str,
    reason: VersionArchiveReason,
    superseded_by: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build provenance summary and details for a ``version_archived`` event."""
    if reason == "superseded":
        clean_by = (
            superseded_by.strip()
            if isinstance(superseded_by, str) and superseded_by.strip()
            else None
        )
        summary = (
            f"Archived superseded version {essay_id} (superseded by {clean_by})"
            if clean_by
            else f"Archived superseded version {essay_id}"
        )
        details: dict[str, Any] = {
            "ir_sha256": target_sha,
            "archived_at": now,
            "reason": "superseded",
        }
        if clean_by:
            details["superseded_by"] = clean_by
        return summary, details
    return (
        f"Archived completed version {essay_id}",
        {"ir_sha256": target_sha, "archived_at": now, "reason": "compiled"},
    )


def write_archive_meta_and_prune(
    conn: Any,
    target_sha: str,
    *,
    now: str,
    reason: VersionArchiveReason = "compiled",
) -> list[str]:
    """Set archive meta keys and prune all ``pending_tx`` rows inside an open tx."""
    set_meta_tx(conn, VERSION_ARCHIVED_META_KEY, "1")
    set_meta_tx(conn, VERSION_ARCHIVED_AT_META_KEY, now)
    set_meta_tx(conn, VERSION_ARCHIVED_IR_META_KEY, target_sha)
    set_meta_tx(conn, VERSION_ARCHIVED_REASON_META_KEY, reason)
    return prune_pending_tx(conn)


def collect_pending_tx_ids(conn: Any) -> list[str]:
    """Return all ``tx_id`` strings currently present in ``pending_tx`` if the table exists."""
    has_tbl = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'pending_tx'"
    ).fetchone()
    if has_tbl is None:
        return []
    return [
        str(r[0])
        for r in conn.execute("SELECT tx_id FROM pending_tx").fetchall()
        if r and isinstance(r[0], str)
    ]


def require_instance[T](value: Any, expected: type[T], name: str) -> T:
    if not isinstance(value, expected):
        raise TypeError(f"{name} must be {expected.__name__}, got {type(value).__name__}")
    return value


def require_non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int, got {value!r}")
    return value


def clear_pruned_fallbacks(tx_ids: Sequence[str]) -> None:
    if tx_ids:
        clear_chat_fallback_markers(workspace_root(), tx_ids)


def refuse_archived_in_tx(conn: Any, db_path: Path) -> None:
    if get_meta_tx(conn, VERSION_ARCHIVED_META_KEY) == "1":
        raise ArchivedSequenceError(
            "This completed essay version is archived and read-only.",
            code="version-archived-readonly",
        )
    archive_dirs = [db_path.parent]
    if db_path.parent.parent.name == "versions":
        archive_dirs.append(db_path.parent.parent.parent)
    for candidate_dir in archive_dirs:
        marker = candidate_dir / ARCHIVED_NAME
        if is_link(marker) or marker.exists():
            raise ArchivedSequenceError(
                "This module is archived and read-only.",
                code="module-archived",
            )


def load_singleton_tx[T](
    conn: Any,
    table: SingletonTable,
    from_dict: Callable[[dict[str, Any]], T],
) -> T | None:
    row = conn.execute(SINGLETON_PAYLOAD_SQL[table]).fetchone()
    return from_dict(json.loads(row[0])) if row is not None else None


def latest_manuscript_tx(conn: Any) -> ManuscriptIR | None:
    row = conn.execute(
        "SELECT payload_json FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
    ).fetchone()
    return ManuscriptIR.from_dict(json.loads(row[0])) if row is not None else None


def writing_sheet_status_tx(conn: Any) -> WritingSheetStatus:
    """Return writing-sheet status ('pending', 'imported', or 'skipped') on an active connection."""
    stored = get_meta_tx(conn, WRITING_SHEET_STATUS_META_KEY)
    if stored == "imported":
        return "imported"
    if stored == "skipped":
        return "skipped"
    latest = latest_manuscript_tx(conn)
    if latest is not None and latest.seed_notes:
        return "imported"
    return "pending"


def write_writing_sheet_status_tx(
    conn: Any,
    status: WritingSheetStatus,
    *,
    insert_provenance: Callable[..., int],
    actor: str,
    summary: str,
    details: Mapping[str, Any],
    created_at: str,
) -> None:
    """Persist writing-sheet status, clear reopen flag when resolved, and log provenance."""
    set_meta_tx(conn, WRITING_SHEET_STATUS_META_KEY, status)
    if status in {"imported", "skipped"}:
        delete_meta_tx(conn, DRAFTING_REOPEN_REQUIRED_META_KEY)
    event_type = "writing_sheet_skipped" if status == "skipped" else "writing_sheet_status_updated"
    insert_provenance(
        conn,
        event_type=event_type,
        actor=actor,
        summary=summary,
        details=details,
        created_at=created_at,
    )


def write_manuscript_row_tx(
    conn: Any,
    manuscript: ManuscriptIR,
    now: str,
    *,
    in_place: bool = False,
) -> None:
    if in_place:
        conn.execute(
            "UPDATE manuscript_revisions "
            "SET ir_sha256 = ?, payload_json = ?, created_at = ? WHERE revision = ?",
            (manuscript.ir_sha256, manuscript.canonical_json(), now, manuscript.revision),
        )
    else:
        conn.execute(
            "INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (manuscript.revision, manuscript.ir_sha256, manuscript.canonical_json(), now),
        )


def sync_latest_manuscript_binding(
    conn: Any,
    *,
    contract_sha256: str | None = None,
    evidence_sha256: str | None = None,
    now: str,
    pruned_tx_ids: list[str] | None = None,
) -> ManuscriptIR | None:
    """Persist a new manuscript revision when contract or evidence digest changes after drafting."""
    latest = latest_manuscript_tx(conn)
    if latest is None:
        return None
    new_contract_sha = contract_sha256 if contract_sha256 is not None else latest.contract_sha256
    new_evidence_sha = evidence_sha256 if evidence_sha256 is not None else latest.evidence_sha256
    if new_contract_sha == latest.contract_sha256 and new_evidence_sha == latest.evidence_sha256:
        return None
    updated = _replace_dc(
        latest,
        ir_sha256="",
        revision=latest.revision + 1,
        contract_sha256=new_contract_sha,
        evidence_sha256=new_evidence_sha,
    )
    write_manuscript_row_tx(conn, updated, now)
    pruned = prune_stale_ir_state(conn, updated.ir_sha256)
    if pruned_tx_ids is not None:
        pruned_tx_ids.extend(pruned)
    return updated
