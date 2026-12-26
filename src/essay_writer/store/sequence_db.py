"""Cloud-sync-safe single-file SQLite sequence store for essay-writer vNext.

Every essay sequence persists its versioned IR, review verdicts, time-unlimited
pending transactions, and provenance timeline inside one ``sequence.db`` file
located in ``work_dir(sequence_id)``.

Cloud-sync safety & durability invariants:
- Uses ``PRAGMA journal_mode = DELETE`` (never write-ahead logging) so zero
  sidecar files linger on disk between calls in iCloud Drive, OneDrive, or Dropbox.
- Uses ``PRAGMA synchronous = FULL``, ``PRAGMA foreign_keys = ON``, and
  ``PRAGMA busy_timeout = 5000``.
- Short-lived per-operation lifecycle: acquires ``durable.file_lock``, enforces
  ``durable.refuse_repo_write`` and symlink rejection on ``sequence.db`` and its
  parent chain, runs one atomic transaction, commits, and closes immediately.
- Strict read-only mode (``read_only=True`` / ``open_readonly``) opens SQLite
  with URI ``?mode=ro`` plus ``PRAGMA query_only = ON`` so read-only inspection
  on the isolated reviewer seat cannot mutate the database at the SQLite level.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import essay_writer.store.sequence_codecs as _codecs
import essay_writer.store.sequence_db_ops as _ops
from essay_writer.domain.ir import SCHEMA_VERSION as SCHEMA_VERSION
from essay_writer.store.sequence_codecs import (
    ArchivedSequenceError as ArchivedSequenceError,
)
from essay_writer.store.sequence_codecs import (
    ManuscriptHashMismatchError as ManuscriptHashMismatchError,
)
from essay_writer.store.sequence_codecs import (
    WritingSheetStatus as WritingSheetStatus,
)
from essay_writer.store.sequence_codecs import (
    sequence_db_path as sequence_db_path,
)
from essay_writer.store.sequence_db_approvals import (
    SequenceApprovalsMixin,
    expected_compiled_deliverable_sha256,
)
from essay_writer.store.sequence_db_artifacts import SequenceArtifactsMixin
from essay_writer.store.sequence_db_lifecycle import SequenceLifecycleMixin
from essay_writer.store.sequence_db_manuscripts import SequenceManuscriptsMixin
from essay_writer.store.sequence_db_recovery import (
    SEQUENCE_DB_NAME as SEQUENCE_DB_NAME,
)
from essay_writer.store.sequence_db_recovery import (
    has_sqlite_sidecars,
    is_sqlite_database_bytes,
    open_readonly_recovered_connection,
    read_meta_value_readonly_safe,
    recover_hot_journal,
    refuse_symlink_sidecars,
    sanitize_imported_db_conn,
    snapshot_consistent_db_bytes,
    validate_sqlite_bytes,
    validate_sqlite_schema,
)
from essay_writer.store.sequence_db_recovery import (
    readonly_sqlite_uri as _readonly_sqlite_uri,
)
from essay_writer.store.sequence_db_recovery import (
    refuse_symlinks_on_db_path as _refuse_symlinks_on_db_path,
)
from essay_writer.store.sequence_db_recovery import (
    validate_db_path as _validate_db_path,
)
from essay_writer.store.sequence_db_restore import install_restored_db_bytes
from essay_writer.store.sequence_db_reviews_tx import SequenceReviewsTxMixin
from essay_writer.store.sequence_db_schema import (
    MAX_DELIVERABLE_BYTES,
    stream_sha256_regular_nofollow,
)
from essay_writer.workspace.durable import file_lock, is_link, replace_bytes

SOURCES_NAME: Final[str] = "sources.json"
DRAFT_JSON_NAME: Final[str] = "draft.json"
_SEQUENCE_LOCK_NAME: Final[str] = ".sequence.db.lock"
_PLAN_APPROVED_META_KEY = _codecs.PLAN_APPROVED_META_KEY
_PRE_DRAFT_AUTOSAVE_SHA_KEY = _codecs.PRE_DRAFT_AUTOSAVE_SHA_KEY
_DRAFT_APPROVED_META_KEY = _codecs.DRAFT_APPROVED_META_KEY
_COMPILED_IR_META_KEY = _codecs.COMPILED_IR_META_KEY
_COMPILED_DELIVERABLES_META_KEY = _codecs.COMPILED_DELIVERABLES_META_KEY
_WORD_COUNT_ACK_META_KEY = _codecs.WORD_COUNT_ACK_META_KEY
_VERSION_ARCHIVED_META_KEY = _codecs.VERSION_ARCHIVED_META_KEY
_VERSION_ARCHIVED_AT_META_KEY = _codecs.VERSION_ARCHIVED_AT_META_KEY
_VERSION_ARCHIVED_IR_META_KEY = _codecs.VERSION_ARCHIVED_IR_META_KEY
_SCHEMA_SQL = _codecs.SCHEMA_SQL
_FORGED_IMPORT_META_KEYS = _codecs.FORGED_IMPORT_META_KEYS
_utc_now_iso = _codecs.utc_now_iso
_empty_gate_blocker_summary = _codecs.empty_gate_blocker_summary
_safe_json_loads = _codecs.safe_json_loads
_summarize_gate_blocker_rows = _codecs.summarize_gate_blocker_rows
_normalize_tutor_comments = _codecs.normalize_tutor_comments
_compute_plan_sha256 = _codecs.compute_plan_sha256


def _disable_sqlite_triggers(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA trusted_schema = OFF")
    if hasattr(conn, "setconfig") and hasattr(sqlite3, "SQLITE_DBCONFIG_ENABLE_TRIGGER"):
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)


def _configure_write_pragmas(conn: sqlite3.Connection) -> None:
    _disable_sqlite_triggers(conn)
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")


def _configure_readonly_pragmas(conn: sqlite3.Connection) -> None:
    _disable_sqlite_triggers(conn)
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")


def _validate_sqlite_schema(conn: sqlite3.Connection) -> None:
    validate_sqlite_schema(conn, db_error_cls=sqlite3.DatabaseError)


def _validate_sqlite_bytes_schema(raw: bytes, *, allow_droppable: bool = False) -> None:
    """Validate serialized SQLite database bytes before restoring."""
    validate_sqlite_bytes(
        raw,
        sqlite_mod=sqlite3,
        configure_readonly=_configure_readonly_pragmas,
        allow_droppable=allow_droppable,
    )


def validate_sequence_db_bytes(raw: bytes, *, allow_droppable: bool = False) -> None:
    """Validate serialized ``sequence.db`` bytes, raising ``ValueError`` on any corruption."""
    try:
        _validate_sqlite_bytes_schema(raw, allow_droppable=allow_droppable)
    except sqlite3.Error as exc:
        raise ValueError(f"SQLite sequence database validation failed: {exc}") from exc


def run_readonly_safe[T](fn: Callable[[], T]) -> T:
    """Run a read-only ``SequenceStore`` operation, translating ``sqlite3.Error`` into ``ValueError``."""
    try:
        return fn()
    except sqlite3.Error as exc:
        raise ValueError(f"Unreadable sequence database: {exc}") from exc


def is_version_archived_readonly(essay_id: str, *, db_path: Path | None = None) -> bool:
    """Return True when ``essay_id`` is a sealed archived vNext version without mutating disk."""
    target_db = db_path if db_path is not None else sequence_db_path(essay_id)
    if is_link(target_db) or not target_db.is_file():
        return False
    try:
        return SequenceStore.open_readonly(essay_id, db_path=db_path).is_version_archived()
    except (OSError, sqlite3.Error, ValueError):
        return False


def is_recorded_compiled_deliverable(seq_folder: Path, filename: str, file_path: Path) -> bool:
    """Return True iff ``sequence.db`` records ``filename`` with an exact matching SHA-256 digest."""
    db_file = seq_folder / SEQUENCE_DB_NAME
    try:
        _validate_db_path(db_file, write=False)
        if not db_file.is_file():
            return False
        with open_readonly_recovered_connection(
            db_file,
            sqlite_mod=sqlite3,
            configure_readonly=_configure_readonly_pragmas,
            configure_write=_configure_write_pragmas,
        ) as conn:
            expected_sha = expected_compiled_deliverable_sha256(conn, filename)
            if not expected_sha:
                return False
        actual_sha = stream_sha256_regular_nofollow(file_path, max_bytes=MAX_DELIVERABLE_BYTES)
        return actual_sha is not None and actual_sha == expected_sha
    except (OSError, sqlite3.Error, json.JSONDecodeError, ValueError):
        return False


def sanitize_imported_sequence_db(
    db_path: Path,
    target_essay_id: str,
    *,
    remapped: bool,
) -> None:
    """Drop triggers/views and clear forged verdicts, approvals, and pending_tx from imported sequence.db."""
    sanitize_imported_db_conn(
        db_path,
        target_essay_id,
        remapped=remapped,
        forged_meta_keys=_FORGED_IMPORT_META_KEYS,
        sqlite_mod=sqlite3,
        configure_write=_configure_write_pragmas,
    )


class SequenceStore(
    SequenceArtifactsMixin,
    SequenceManuscriptsMixin,
    SequenceReviewsTxMixin,
    SequenceApprovalsMixin,
    SequenceLifecycleMixin,
):
    """Transactional single-file SQLite store for one essay sequence."""

    def __init__(
        self,
        essay_id: str,
        *,
        db_path: Path | None = None,
        read_only: bool = False,
    ) -> None:
        if not isinstance(essay_id, str) or not essay_id.strip():
            raise ValueError("essay_id must be a non-empty string")
        self._essay_id = essay_id.strip()
        self._db_path = Path(db_path) if db_path is not None else sequence_db_path(self._essay_id)
        self._read_only = bool(read_only)
        self._pinned_read_conn: sqlite3.Connection | None = None
        self._snapshot_active = False

    @classmethod
    def open_readonly(
        cls,
        essay_id: str,
        *,
        db_path: Path | None = None,
    ) -> SequenceStore:
        """Return a strictly read-only SequenceStore (SQLite ``?mode=ro`` + ``query_only=ON``)."""
        return cls(essay_id, db_path=db_path, read_only=True)

    @property
    def essay_id(self) -> str:
        return self._essay_id

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def read_only(self) -> bool:
        return self._read_only

    @property
    def _lock_path(self) -> Path:
        return self._db_path.with_name(_SEQUENCE_LOCK_NAME)

    def exists(self) -> bool:
        _refuse_symlinks_on_db_path(self._db_path)
        return self._db_path.is_file()

    def _require_writable(self) -> None:
        if self._read_only:
            raise sqlite3.OperationalError(
                "attempt to write a readonly database (SequenceStore opened read_only=True)"
            )
        if self._snapshot_active:
            raise RuntimeError("cannot open a write connection inside read_snapshot()")

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        for ddl in _SCHEMA_SQL:
            conn.execute(ddl)
        now = _utc_now_iso()
        _ops.set_meta_if_missing_tx(conn, "schema_version", str(SCHEMA_VERSION))
        _ops.set_meta_if_missing_tx(conn, "sequence_id", self._essay_id)
        _ops.set_meta_if_missing_tx(conn, "created_at", now)
        _ops.set_meta_tx(conn, "updated_at", now)

    def _is_archived_readonly_safe(self, *, ignore_corrupt: bool = False) -> bool:
        if not self._db_path.is_file():
            return False
        try:
            return (
                read_meta_value_readonly_safe(
                    self._db_path,
                    _VERSION_ARCHIVED_META_KEY,
                    sqlite_mod=sqlite3,
                    configure_readonly=_configure_readonly_pragmas,
                    configure_write=_configure_write_pragmas,
                )
                == "1"
            )
        except sqlite3.DatabaseError:
            if ignore_corrupt:
                return False
            raise

    def _refuse_readonly_target(
        self, *, allow_archived: bool = False, ignore_corrupt: bool = False
    ) -> None:
        if not allow_archived and self._db_path.is_file():
            if self._is_archived_readonly_safe(ignore_corrupt=ignore_corrupt):
                raise PermissionError("This completed essay version is archived and read-only.")

    @staticmethod
    def _refuse_if_archived_conn(conn: sqlite3.Connection) -> None:
        has_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if has_meta is not None and _ops.get_meta_tx(conn, _VERSION_ARCHIVED_META_KEY) == "1":
            raise PermissionError("This completed essay version is archived and read-only.")

    @contextmanager
    def _write_tx(self, *, _allow_archived_reset: bool = False) -> Iterator[sqlite3.Connection]:
        self._require_writable()
        _validate_db_path(self._db_path, write=True)
        self._refuse_readonly_target(allow_archived=_allow_archived_reset)
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            refuse_symlink_sidecars(self._db_path)
            conn = sqlite3.connect(str(self._db_path), timeout=5.0, isolation_level=None)
            try:
                _configure_write_pragmas(conn)
                _validate_sqlite_schema(conn)
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if not _allow_archived_reset:
                        self._refuse_if_archived_conn(conn)
                    self._ensure_schema(conn)
                    yield conn
                    if conn.in_transaction:
                        conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            finally:
                conn.close()

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Reuse one verified read-only SQLite connection across multiple read calls."""
        if self._snapshot_active:
            yield
            return
        with self._read_conn() as conn:
            self._pinned_read_conn = conn
            self._snapshot_active = True
            try:
                yield
            finally:
                self._snapshot_active = False
                self._pinned_read_conn = None

    @contextmanager
    def readonly_snapshot(self) -> Iterator[None]:
        """Reuse one verified read-only SQLite connection, enforcing ``read_only=True``."""
        if not self._read_only:
            raise ValueError("readonly_snapshot requires a read-only SequenceStore")
        with self.read_snapshot():
            yield

    @contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection | None]:
        if self._snapshot_active:
            yield self._pinned_read_conn
            return
        _validate_db_path(self._db_path, write=False)
        if not self._db_path.is_file():
            yield None
            return
        if has_sqlite_sidecars(self._db_path):
            if not self._read_only and not self._is_archived_readonly_safe():
                with file_lock(self._lock_path):
                    _validate_db_path(self._db_path, write=False)
                    recover_hot_journal(
                        self._db_path,
                        sqlite_mod=sqlite3,
                        configure_write=_configure_write_pragmas,
                    )
            else:
                with open_readonly_recovered_connection(
                    self._db_path,
                    sqlite_mod=sqlite3,
                    configure_readonly=_configure_readonly_pragmas,
                    configure_write=_configure_write_pragmas,
                ) as conn:
                    yield conn
                return
        conn = sqlite3.connect(
            _readonly_sqlite_uri(self._db_path),
            uri=True,
            timeout=5.0,
            isolation_level=None,
        )
        try:
            _configure_readonly_pragmas(conn)
            _validate_sqlite_schema(conn)
            yield conn
        finally:
            conn.close()

    @contextmanager
    def open_connection(self) -> Iterator[sqlite3.Connection]:
        """Open a short-lived SQLite connection respecting ``read_only`` mode and closing on exit."""
        if self._read_only:
            _validate_db_path(self._db_path, write=False)
            if not self._db_path.is_file():
                raise FileNotFoundError(self._db_path)
            with open_readonly_recovered_connection(
                self._db_path,
                sqlite_mod=sqlite3,
                configure_readonly=_configure_readonly_pragmas,
                configure_write=_configure_write_pragmas,
            ) as conn:
                yield conn
            return

        if self._snapshot_active:
            raise RuntimeError("cannot open a write connection inside read_snapshot()")
        _validate_db_path(self._db_path, write=True)
        self._refuse_readonly_target()
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            refuse_symlink_sidecars(self._db_path)
            conn = sqlite3.connect(str(self._db_path), timeout=5.0, isolation_level=None)
            try:
                _configure_write_pragmas(conn)
                _validate_sqlite_schema(conn)
                self._refuse_if_archived_conn(conn)
                yield conn
            finally:
                conn.close()

    def initialize(self) -> None:
        """Create ``sequence.db`` and schema if not yet initialized."""
        with self._write_tx():
            pass

    def read_db_bytes(self) -> bytes | None:
        """Return consistent committed bytes of ``sequence.db`` for backup snapshots, or None."""
        _validate_db_path(self._db_path, write=False)
        if not self._db_path.is_file():
            return None
        if self._read_only or self._is_archived_readonly_safe(ignore_corrupt=True):
            return snapshot_consistent_db_bytes(
                self._db_path,
                read_only=True,
                sqlite_mod=sqlite3,
                configure_readonly=_configure_readonly_pragmas,
                configure_write=_configure_write_pragmas,
            )
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=False)
            if not self._db_path.is_file():
                return None
            return snapshot_consistent_db_bytes(
                self._db_path,
                read_only=False,
                sqlite_mod=sqlite3,
                configure_readonly=_configure_readonly_pragmas,
                configure_write=_configure_write_pragmas,
            )

    def restore_db_bytes(self, data: bytes | bytearray) -> None:
        """Atomically restore sanitized ``sequence.db`` bytes under the lock with zero sidecars."""
        self._require_writable()
        raw = bytes(data)
        if not is_sqlite_database_bytes(raw):
            raise ValueError("Backup sequence.db bytes do not have a valid SQLite header.")
        _validate_sqlite_bytes_schema(raw)
        _validate_db_path(self._db_path, write=True)
        self._refuse_readonly_target(ignore_corrupt=True)
        existing_tx_ids: list[str] = []
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            self._refuse_readonly_target(ignore_corrupt=True)
            if self._db_path.is_file():
                try:
                    with open_readonly_recovered_connection(
                        self._db_path,
                        sqlite_mod=sqlite3,
                        configure_readonly=_configure_readonly_pragmas,
                        configure_write=_configure_write_pragmas,
                    ) as conn:
                        existing_tx_ids = _ops.collect_pending_tx_ids(conn)
                except (OSError, sqlite3.Error, ValueError):
                    existing_tx_ids = []
            install_restored_db_bytes(
                self._db_path,
                raw,
                forged_meta_keys=_FORGED_IMPORT_META_KEYS,
                sqlite_mod=sqlite3,
                configure_write=_configure_write_pragmas,
                replace_bytes_fn=replace_bytes,
            )
        _ops.clear_pruned_fallbacks(existing_tx_ids)
