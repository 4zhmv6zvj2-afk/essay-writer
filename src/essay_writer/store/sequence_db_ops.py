"""SQLite transaction helpers for pruning, provenance queries, and compile/archive sealing.

Callers pass an active ``sqlite3.Connection`` from ``store.sequence_db`` so
``store/sequence_db.py`` remains the sole owner of ``sqlite3`` imports.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Final

from essay_writer.domain.ir import canonical_json
from essay_writer.store.sequence_codecs import (
    COMPILED_DELIVERABLES_META_KEY,
    COMPILED_IR_META_KEY,
    DRAFT_APPROVED_META_KEY,
    IR_BOUND_PENDING_ACTIONS,
    VERSION_ARCHIVED_AT_META_KEY,
    VERSION_ARCHIVED_IR_META_KEY,
    VERSION_ARCHIVED_META_KEY,
)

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


def write_archive_meta_and_prune(conn: Any, target_sha: str, *, now: str) -> list[str]:
    """Set archive meta keys and prune all ``pending_tx`` rows inside an open tx."""
    set_meta_tx(conn, VERSION_ARCHIVED_META_KEY, "1")
    set_meta_tx(conn, VERSION_ARCHIVED_AT_META_KEY, now)
    set_meta_tx(conn, VERSION_ARCHIVED_IR_META_KEY, target_sha)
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
