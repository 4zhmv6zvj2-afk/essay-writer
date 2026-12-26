"""Staging sanitization and atomic installation for restored ``sequence.db`` backups.

Callers pass the ``sqlite3`` module from ``store.sequence_db`` so ``store/sequence_db.py``
remains the sole owner of ``sqlite3`` imports in the package.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from essay_writer.domain.ir import canonical_json
from essay_writer.store.sequence_codecs import utc_now_iso
from essay_writer.store.sequence_db_recovery import (
    is_sqlite_database_bytes,
    is_wal_mode_sqlite_bytes,
    refuse_symlink_sidecars,
    refuse_symlinks_on_db_path,
    unlink_sqlite_sidecars,
)
from essay_writer.workspace.durable import replace_bytes

_PLAN_APPROVED_PREFIX_SQL: Final[str] = (
    r"DELETE FROM meta WHERE key LIKE 'plan\_approved\_%' ESCAPE '\'"
)
_USER_TABLES_SQL: Final[str] = (
    r"SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite\_%' ESCAPE '\'"
)


def sanitize_restored_db_bytes(
    raw: bytes,
    *,
    forged_meta_keys: Sequence[str],
    sqlite_mod: Any,
    configure_write: Callable[[Any], None],
) -> bytes:
    """Sanitize validated backup bytes in a staging copy before replacing ``sequence.db``.

    Clears ``pending_tx``, ``review_verdicts``, forged approval/archive/writing-sheet meta keys,
    and ``plan_approved_*`` keys when those tables exist, and appends a ``backup_restored``
    provenance event when ``provenance_events`` exists. Student content tables (contract,
    evidence, claim graph, stylometric profile, manuscript revisions, and prior provenance)
    are preserved intact.
    """
    with tempfile.TemporaryDirectory(prefix=".seq-restore-") as tmp_dir:
        staging_db = Path(tmp_dir) / "staging.db"
        replace_bytes(staging_db, raw)
        conn = sqlite_mod.connect(str(staging_db), timeout=5.0, isolation_level=None)
        try:
            configure_write(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing_tables = {str(row[0]) for row in conn.execute(_USER_TABLES_SQL).fetchall()}
                cleared_tables: list[str] = []
                if "pending_tx" in existing_tables:
                    conn.execute("DELETE FROM pending_tx")
                    cleared_tables.append("pending_tx")
                if "review_verdicts" in existing_tables:
                    conn.execute("DELETE FROM review_verdicts")
                    cleared_tables.append("review_verdicts")
                if "meta" in existing_tables:
                    conn.executemany(
                        "DELETE FROM meta WHERE key = ?",
                        [(k,) for k in forged_meta_keys],
                    )
                    conn.execute(_PLAN_APPROVED_PREFIX_SQL)
                    cleared_tables.append("meta")
                if "provenance_events" in existing_tables:
                    details = {
                        "sanitized": True,
                        "cleared_tables": cleared_tables,
                        "cleared_meta_key_count": len(forged_meta_keys)
                        if "meta" in existing_tables
                        else 0,
                    }
                    conn.execute(
                        """
                        INSERT INTO provenance_events
                            (event_type, actor, summary, details_json, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            "backup_restored",
                            "system",
                            (
                                "Restored sequence database backup; cleared prior approvals, "
                                "review verdicts, and pending transactions."
                            ),
                            canonical_json(details),
                            utc_now_iso(),
                        ),
                    )
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

        sanitized = staging_db.read_bytes()
        if not is_sqlite_database_bytes(sanitized) or is_wal_mode_sqlite_bytes(sanitized):
            raise ValueError("Sanitized backup sequence.db bytes failed SQLite header check.")
        return sanitized


def install_restored_db_bytes(
    db_path: Path,
    raw: bytes,
    *,
    forged_meta_keys: Sequence[str],
    sqlite_mod: Any,
    configure_write: Callable[[Any], None],
    replace_bytes_fn: Callable[[Path, bytes], None],
) -> None:
    """Sanitize ``raw`` in staging, atomically replace ``db_path``, then clear stale sidecars."""
    sanitized = sanitize_restored_db_bytes(
        raw,
        forged_meta_keys=forged_meta_keys,
        sqlite_mod=sqlite_mod,
        configure_write=configure_write,
    )
    refuse_symlinks_on_db_path(db_path)
    refuse_symlink_sidecars(db_path)
    try:
        replace_bytes_fn(db_path, sanitized)
    except PermissionError as exc:
        raise OSError(
            exc.errno,
            "Cannot restore sequence.db because the essay database is currently open "
            "in another reader or window. Close any other window using this essay and "
            "try again.",
            str(db_path),
        ) from exc
    unlink_sqlite_sidecars(db_path)
