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

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.domain.ir import (
    SCHEMA_VERSION,
    SOURCE_ID_RE,
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    PendingAction,
    ReviewVerdict,
    StylometricProfile,
    canonical_json,
    content_sha256,
)
from essay_writer.store.sequence_db_recovery import (
    SEQUENCE_DB_NAME,
    has_sqlite_sidecars,
    is_sqlite_database_bytes,
    open_readonly_recovered_connection,
    read_meta_value_readonly_safe,
    recover_hot_journal,
    sanitize_imported_db_conn,
    snapshot_consistent_db_bytes,
    unlink_sqlite_sidecars,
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
from essay_writer.workspace.durable import file_lock, replace_bytes
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    sequence_number,
    work_dir,
    workspace_root,
)

SOURCES_NAME: Final[str] = "sources.json"
DRAFT_JSON_NAME: Final[str] = "draft.json"
WritingSheetStatus = Literal["pending", "imported", "skipped"]
_VALID_WRITING_SHEET_STATUSES: Final[frozenset[str]] = frozenset({"pending", "imported", "skipped"})
_PLAN_APPROVED_META_KEY: Final[str] = "plan_approved_sha256"
_WRITING_SHEET_STATUS_META_KEY: Final[str] = "writing_sheet_status"
_PRE_DRAFT_AUTOSAVE_SHA_KEY: Final[str] = "pre_draft_autosave_ir_sha256"
_DRAFT_APPROVED_META_KEY: Final[str] = "draft_approved_ir_sha256"
_COMPILED_IR_META_KEY: Final[str] = "compiled_ir_sha256"
_COMPILED_DELIVERABLES_META_KEY: Final[str] = "compiled_deliverables_json"
_WORD_COUNT_ACK_META_KEY: Final[str] = "word_count_acknowledged_ir_sha256"
_VERSION_ARCHIVED_META_KEY: Final[str] = "version_archived"
_VERSION_ARCHIVED_AT_META_KEY: Final[str] = "version_archived_at"
_VERSION_ARCHIVED_IR_META_KEY: Final[str] = "version_archived_ir_sha256"
_CONTRACT_REOPEN_REQUIRED_META_KEY: Final[str] = "contract_reopen_required"
_DRAFTING_REOPEN_REQUIRED_META_KEY: Final[str] = "drafting_reopen_required"
_TUTOR_COMMENTS_META_KEY: Final[str] = "tutor_comments"
_MAX_TUTOR_COMMENTS: Final[int] = 200
_MAX_TUTOR_COMMENT_CHARS: Final[int] = 2_000
_MAX_TUTOR_EXCERPT_CHARS: Final[int] = 400
_MAX_TUTOR_AUTHOR_CHARS: Final[int] = 120
_MAX_TUTOR_DATE_CHARS: Final[int] = 64
_MAX_TUTOR_HEADING_CHARS: Final[int] = 200
_SEQUENCE_LOCK_NAME: Final[str] = ".sequence.db.lock"
_PARTIAL_STAGING_DIR_RE: Final[re.Pattern[str]] = re.compile(r"^\.[1-9][0-9]*\.partial\Z")


class ManuscriptHashMismatchError(ValueError):
    """Raised when a conditional manuscript write observes a stale revision hash."""


class ArchivedSequenceError(ValueError):
    """Raised when a write targets an archived, read-only essay version or module."""

    def __init__(self, message: str, *, code: str = "version-archived-readonly") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class AppendEvidenceResult:
    """Outcome of atomically appending or deduplicating an ``EvidenceRecord``."""

    record: EvidenceRecord
    catalog: EvidenceCatalog
    catalog_sha256: str
    duplicate: bool
    seal_invalidated: bool
    ir_sha256: str | None


_SCHEMA_SQL: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS contracts (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        contract_sha256 TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stylometric_profiles (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence_catalogs (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        catalog_sha256 TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS claim_graphs (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        payload_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS manuscript_revisions (
        revision INTEGER PRIMARY KEY,
        ir_sha256 TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS review_verdicts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ir_sha256 TEXT NOT NULL,
        passed INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_review_verdicts_ir_passed
    ON review_verdicts (ir_sha256, passed, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS pending_tx (
        tx_id TEXT PRIMARY KEY,
        action TEXT NOT NULL,
        base_ir_sha256 TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS provenance_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL,
        actor TEXT NOT NULL,
        summary TEXT NOT NULL,
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _empty_gate_blocker_summary() -> dict[str, Any]:
    """Return a fresh zeroed code-only gate blocker summary."""
    return {
        "blocked_commits": 0,
        "total_blockers": 0,
        "by_code": {},
        "latest_revision_codes": [],
    }


def _safe_json_loads(raw: Any) -> Any:
    """Parse JSON text safely, returning ``{}`` if malformed or non-string."""
    if not isinstance(raw, str):
        return {}
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}


def _summarize_gate_blocker_rows(
    raw_details_rows: Sequence[Any],
    *,
    latest_revision: int | None,
) -> dict[str, Any]:
    """Aggregate code-only counts from ``gate_blockers`` provenance ``details_json`` rows.

    ``by_code`` keys are sorted alphabetically for deterministic output across
    direct calls, health reports, and ``sort_keys=True`` support bundles.
    """
    blocked_commits = 0
    total_blockers = 0
    by_code: dict[str, int] = {}
    latest_revision_codes: list[str] = []

    for raw_details in raw_details_rows:
        blocked_commits += 1
        details: Any
        if isinstance(raw_details, Mapping):
            details = raw_details
        elif isinstance(raw_details, str):
            try:
                details = json.loads(raw_details)
            except (json.JSONDecodeError, ValueError):
                continue
        else:
            continue
        if not isinstance(details, Mapping):
            continue

        valid_counts: dict[str, int] = {}
        raw_code_counts = details.get("blocker_code_counts")
        if isinstance(raw_code_counts, Mapping):
            for raw_code, raw_cnt in raw_code_counts.items():
                if (
                    isinstance(raw_code, str)
                    and raw_code.strip()
                    and isinstance(raw_cnt, int)
                    and not isinstance(raw_cnt, bool)
                    and raw_cnt > 0
                ):
                    code = raw_code.strip()
                    valid_counts[code] = valid_counts.get(code, 0) + raw_cnt

        if valid_counts:
            for code, cnt in valid_counts.items():
                by_code[code] = by_code.get(code, 0) + cnt
            total_blockers += sum(valid_counts.values())
        else:
            raw_count = details.get("blocker_count")
            if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count > 0:
                total_blockers += raw_count

        row_rev = details.get("revision")
        if (
            latest_revision is not None
            and isinstance(row_rev, int)
            and not isinstance(row_rev, bool)
            and row_rev == latest_revision
        ):
            codes: list[str] = []
            raw_codes = details.get("blocker_codes")
            if isinstance(raw_codes, list):
                codes = list(
                    dict.fromkeys(
                        item.strip() for item in raw_codes if isinstance(item, str) and item.strip()
                    )
                )
            if not codes and valid_counts:
                codes = list(valid_counts.keys())
            latest_revision_codes = codes

    return {
        "blocked_commits": blocked_commits,
        "total_blockers": total_blockers,
        "by_code": dict(sorted(by_code.items())),
        "latest_revision_codes": latest_revision_codes,
    }


def _normalize_tutor_comments(
    comments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Validate, cap, and normalize tutor comment checklist entries for ``meta`` storage."""
    raw_comments: object = comments
    if isinstance(raw_comments, (str, bytes)) or not isinstance(raw_comments, Sequence):
        raise TypeError("comments must be a sequence of mappings")
    normalized: list[dict[str, Any]] = []
    for raw in comments:
        if len(normalized) >= _MAX_TUTOR_COMMENTS:
            break
        if not isinstance(raw, Mapping):
            raise TypeError(f"Each tutor comment must be a mapping, got {type(raw).__name__}")
        comment_text = (
            str(raw.get("comment_text") or "").strip()[:_MAX_TUTOR_COMMENT_CHARS].rstrip()
        )
        if not comment_text:
            continue
        idx = len(normalized) + 1
        comment_id = str(raw.get("comment_id") or f"tutor-comment-{idx}").strip()[:64]
        if not comment_id:
            comment_id = f"tutor-comment-{idx}"
        author = str(raw.get("author") or "Tutor").strip()[:_MAX_TUTOR_AUTHOR_CHARS] or "Tutor"
        raw_date = raw.get("date")
        date_val = (
            str(raw_date).strip()[:_MAX_TUTOR_DATE_CHARS]
            if isinstance(raw_date, str) and raw_date.strip()
            else None
        )
        quoted_excerpt = (
            str(raw.get("quoted_excerpt") or "").strip()[:_MAX_TUTOR_EXCERPT_CHARS].rstrip()
        )
        section_heading = (
            str(raw.get("section_heading") or "").strip()[:_MAX_TUTOR_HEADING_CHARS].rstrip()
        )
        resolved = bool(raw.get("resolved", False))
        normalized.append(
            {
                "comment_id": comment_id,
                "author": author,
                "date": date_val,
                "comment_text": comment_text,
                "quoted_excerpt": quoted_excerpt,
                "section_heading": section_heading,
                "resolved": resolved,
            }
        )
    return normalized


def _compute_plan_sha256(contract: AssignmentContract, claim_graph: ClaimGraph) -> str:
    return content_sha256(
        {
            "contract_sha256": contract.content_sha256(),
            "claim_graph_sha256": claim_graph.content_sha256(),
        }
    )


def sequence_db_path(essay_id: str) -> Path:
    """Return ``work_dir(essay_id) / 'sequence.db'``."""
    return work_dir(essay_id) / SEQUENCE_DB_NAME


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
    if target_db.is_symlink() or not target_db.is_file():
        return False
    try:
        return SequenceStore.open_readonly(essay_id, db_path=db_path).is_version_archived()
    except (OSError, sqlite3.Error, ValueError):
        return False


_FORGED_IMPORT_META_KEYS: Final[tuple[str, ...]] = (
    _DRAFT_APPROVED_META_KEY,
    _PLAN_APPROVED_META_KEY,
    _WORD_COUNT_ACK_META_KEY,
    "word_count_acknowledged",
    _COMPILED_IR_META_KEY,
    _COMPILED_DELIVERABLES_META_KEY,
    _VERSION_ARCHIVED_META_KEY,
    _VERSION_ARCHIVED_AT_META_KEY,
    _VERSION_ARCHIVED_IR_META_KEY,
    _PRE_DRAFT_AUTOSAVE_SHA_KEY,
)


def is_recorded_compiled_deliverable(seq_folder: Path, filename: str, file_path: Path) -> bool:
    """Return True iff ``sequence.db`` records ``filename`` with an exact matching SHA-256 digest."""
    db_file = seq_folder / SEQUENCE_DB_NAME
    if db_file.is_symlink() or not db_file.is_file():
        return False
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(
            _readonly_sqlite_uri(db_file),
            uri=True,
            timeout=2.0,
            isolation_level=None,
        )
        _configure_readonly_pragmas(conn)
        _validate_sqlite_schema(conn)
        row = conn.execute(
            "SELECT value FROM meta WHERE key = ?",
            (_COMPILED_DELIVERABLES_META_KEY,),
        ).fetchone()
        if row is None or not isinstance(row[0], str):
            return False
        parsed = json.loads(row[0])
        if not isinstance(parsed, dict):
            return False
        recorded_names = {
            Path(str(v)).name
            for k, v in parsed.items()
            if isinstance(k, str)
            and k != "sha256"
            and not k.endswith("_sha256")
            and isinstance(v, str)
            and v.strip()
        }
        if filename not in recorded_names:
            return False
        expected_sha: str | None = None
        raw_hashes = parsed.get("sha256")
        if isinstance(raw_hashes, dict):
            cand = raw_hashes.get(filename)
            if isinstance(cand, str) and cand.strip():
                expected_sha = cand.strip()
        if expected_sha is None:
            for path_key, sha_key in (
                ("docx_path", "docx_sha256"),
                ("findings_path", "findings_sha256"),
                ("comments_path", "comments_sha256"),
                ("provenance_path", "provenance_sha256"),
            ):
                if (
                    isinstance(parsed.get(path_key), str)
                    and Path(str(parsed[path_key])).name == filename
                    and isinstance(parsed.get(sha_key), str)
                    and str(parsed[sha_key]).strip()
                ):
                    expected_sha = str(parsed[sha_key]).strip()
                    break
        if expected_sha is None:
            ev_row = conn.execute(
                "SELECT details_json FROM provenance_events WHERE event_type = 'compiled' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if ev_row is not None and isinstance(ev_row[0], str):
                details = json.loads(ev_row[0])
                if isinstance(details, dict):
                    for file_key, sha_key in (
                        ("docx_file", "docx_sha256"),
                        ("findings_file", "findings_sha256"),
                        ("comments_file", "comments_sha256"),
                        ("provenance_file", "provenance_sha256"),
                    ):
                        if (
                            details.get(file_key) == filename
                            and isinstance(details.get(sha_key), str)
                            and str(details[sha_key]).strip()
                        ):
                            expected_sha = str(details[sha_key]).strip()
                            break
        if not expected_sha:
            return False
        actual_sha = hashlib.sha256(file_path.read_bytes()).hexdigest()
        return actual_sha == expected_sha
    except (OSError, sqlite3.Error, json.JSONDecodeError, ValueError):
        return False
    finally:
        if conn is not None:
            conn.close()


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


class SequenceStore:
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

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        for ddl in _SCHEMA_SQL:
            conn.execute(ddl)
        now = _utc_now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
            ("schema_version", str(SCHEMA_VERSION)),
        )
        conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
            ("sequence_id", self._essay_id),
        )
        conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
            ("created_at", now),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            ("updated_at", now),
        )

    def _insert_provenance(
        self,
        conn: sqlite3.Connection,
        *,
        event_type: str,
        actor: str,
        summary: str,
        details: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> int:
        ts = created_at or _utc_now_iso()
        details_json = canonical_json(dict(details) if details is not None else {})
        cursor = conn.execute(
            """
            INSERT INTO provenance_events (event_type, actor, summary, details_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (event_type, actor, summary, details_json, ts),
        )
        return int(cursor.lastrowid or 0)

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

    @contextmanager
    def _write_tx(self, *, _allow_archived_reset: bool = False) -> Iterator[sqlite3.Connection]:
        self._require_writable()
        _validate_db_path(self._db_path, write=True)
        self._refuse_readonly_target(allow_archived=_allow_archived_reset)
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            conn = sqlite3.connect(str(self._db_path), timeout=5.0, isolation_level=None)
            try:
                _configure_write_pragmas(conn)
                _validate_sqlite_schema(conn)
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if not _allow_archived_reset:
                        has_meta = conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
                        ).fetchone()
                        if has_meta is not None:
                            row = conn.execute(
                                "SELECT value FROM meta WHERE key = ?",
                                (_VERSION_ARCHIVED_META_KEY,),
                            ).fetchone()
                            if row is not None and str(row[0]) == "1":
                                raise PermissionError(
                                    "This completed essay version is archived and read-only."
                                )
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
    def _readonly_snapshot(self) -> Iterator[None]:
        """Reuse one verified read-only SQLite connection across multiple read calls."""
        if not self._read_only:
            raise ValueError("_readonly_snapshot requires a read-only SequenceStore")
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

        _validate_db_path(self._db_path, write=True)
        self._refuse_readonly_target()
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            conn = sqlite3.connect(str(self._db_path), timeout=5.0, isolation_level=None)
            try:
                _configure_write_pragmas(conn)
                _validate_sqlite_schema(conn)
                has_meta = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
                ).fetchone()
                if has_meta is not None:
                    row = conn.execute(
                        "SELECT value FROM meta WHERE key = ?",
                        (_VERSION_ARCHIVED_META_KEY,),
                    ).fetchone()
                    if row is not None and str(row[0]) == "1":
                        raise PermissionError(
                            "This completed essay version is archived and read-only."
                        )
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
        """Atomically restore ``sequence.db`` bytes under the sequence lock with zero sidecars."""
        self._require_writable()
        raw = bytes(data)
        if not is_sqlite_database_bytes(raw):
            raise ValueError("Backup sequence.db bytes do not have a valid SQLite header.")
        _validate_sqlite_bytes_schema(raw)
        _validate_db_path(self._db_path, write=True)
        self._refuse_readonly_target(ignore_corrupt=True)
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            self._refuse_readonly_target(ignore_corrupt=True)
            unlink_sqlite_sidecars(self._db_path)
            try:
                replace_bytes(self._db_path, raw)
            except PermissionError as exc:
                raise OSError(
                    exc.errno,
                    "Cannot restore sequence.db because the essay database is currently open "
                    "in another reader or window. Close any other window using this essay and "
                    "try again.",
                    str(self._db_path),
                ) from exc
            unlink_sqlite_sidecars(self._db_path)

    def _sync_latest_manuscript_binding(
        self,
        conn: sqlite3.Connection,
        *,
        contract_sha256: str | None = None,
        evidence_sha256: str | None = None,
        now: str,
    ) -> ManuscriptIR | None:
        """Persist a new manuscript revision when contract or evidence digest changes after drafting."""
        row = conn.execute(
            """
            SELECT payload_json FROM manuscript_revisions
            ORDER BY revision DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return None
        latest = ManuscriptIR.from_dict(json.loads(row[0]))
        new_contract_sha = (
            contract_sha256 if contract_sha256 is not None else latest.contract_sha256
        )
        new_evidence_sha = (
            evidence_sha256 if evidence_sha256 is not None else latest.evidence_sha256
        )
        if (
            new_contract_sha == latest.contract_sha256
            and new_evidence_sha == latest.evidence_sha256
        ):
            return None
        updated = ManuscriptIR(
            sequence_id=latest.sequence_id,
            revision=latest.revision + 1,
            contract_sha256=new_contract_sha,
            evidence_sha256=new_evidence_sha,
            title=latest.title,
            sections=latest.sections,
            rejected_source_ids=latest.rejected_source_ids,
            seed_notes=latest.seed_notes,
            student_revision_log=latest.student_revision_log,
        )
        conn.execute(
            """
            INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (updated.revision, updated.ir_sha256, updated.canonical_json(), now),
        )
        conn.execute(
            "DELETE FROM pending_tx WHERE base_ir_sha256 != '' AND base_ir_sha256 != ?",
            (updated.ir_sha256,),
        )
        conn.execute(
            "DELETE FROM meta WHERE key = ? AND value != ?",
            (_DRAFT_APPROVED_META_KEY, updated.ir_sha256),
        )
        conn.execute(
            "DELETE FROM meta WHERE key = ? AND value != ?",
            (_COMPILED_IR_META_KEY, updated.ir_sha256),
        )
        conn.execute(
            "DELETE FROM meta WHERE key = ? AND NOT EXISTS "
            "(SELECT 1 FROM meta WHERE key = ? AND value = ?)",
            (_COMPILED_DELIVERABLES_META_KEY, _COMPILED_IR_META_KEY, updated.ir_sha256),
        )
        return updated

    # --- AssignmentContract ---

    def save_contract(
        self,
        contract: AssignmentContract,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> str:
        if not isinstance(contract, AssignmentContract):
            raise TypeError(f"contract must be AssignmentContract, got {type(contract).__name__}")
        digest = contract.content_sha256()
        payload = contract.canonical_json()
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO contracts (id, contract_sha256, payload_json, updated_at)
                VALUES (1, ?, ?, ?)
                """,
                (digest, payload, now),
            )
            conn.execute("DELETE FROM meta WHERE key = ?", (_PLAN_APPROVED_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_CONTRACT_REOPEN_REQUIRED_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_DRAFT_APPROVED_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_WORD_COUNT_ACK_META_KEY,))
            conn.execute("DELETE FROM pending_tx WHERE action = 'approve_draft'")
            self._sync_latest_manuscript_binding(conn, contract_sha256=digest, now=now)
            self._insert_provenance(
                conn,
                event_type="contract_saved",
                actor=actor,
                summary=summary or "Saved assignment contract",
                details={"contract_sha256": digest, "genre": contract.genre},
                created_at=now,
            )
        return digest

    def load_contract(self) -> AssignmentContract | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute("SELECT payload_json FROM contracts WHERE id = 1").fetchone()
            if row is None:
                return None
            return AssignmentContract.from_dict(json.loads(row[0]))

    # --- StylometricProfile ---

    def save_profile(
        self,
        profile: StylometricProfile,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> None:
        if not isinstance(profile, StylometricProfile):
            raise TypeError(f"profile must be StylometricProfile, got {type(profile).__name__}")
        payload = profile.canonical_json()
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stylometric_profiles (id, payload_json, updated_at)
                VALUES (1, ?, ?)
                """,
                (payload, now),
            )
            self._insert_provenance(
                conn,
                event_type="profile_saved",
                actor=actor,
                summary=summary or f"Saved stylometric profile ({profile.mode})",
                details={"mode": profile.mode},
                created_at=now,
            )

    def load_profile(self) -> StylometricProfile | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT payload_json FROM stylometric_profiles WHERE id = 1"
            ).fetchone()
            if row is None:
                return None
            return StylometricProfile.from_dict(json.loads(row[0]))

    # --- EvidenceCatalog ---

    def save_evidence(
        self,
        catalog: EvidenceCatalog,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> str:
        if not isinstance(catalog, EvidenceCatalog):
            raise TypeError(f"catalog must be EvidenceCatalog, got {type(catalog).__name__}")
        digest = catalog.catalog_sha256
        payload = catalog.canonical_json()
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO evidence_catalogs (id, catalog_sha256, payload_json, updated_at)
                VALUES (1, ?, ?, ?)
                """,
                (digest, payload, now),
            )
            conn.execute("DELETE FROM meta WHERE key = ?", (_DRAFT_APPROVED_META_KEY,))
            conn.execute("DELETE FROM pending_tx WHERE action = 'approve_draft'")
            self._sync_latest_manuscript_binding(conn, evidence_sha256=digest, now=now)
            self._insert_provenance(
                conn,
                event_type="evidence_saved",
                actor=actor,
                summary=summary or f"Saved evidence catalog ({len(catalog.records)} sources)",
                details={"catalog_sha256": digest, "source_count": len(catalog.records)},
                created_at=now,
            )
        return digest

    def load_evidence(self) -> EvidenceCatalog | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute("SELECT payload_json FROM evidence_catalogs WHERE id = 1").fetchone()
            if row is None:
                return None
            return EvidenceCatalog.from_dict(json.loads(row[0]))

    def append_evidence_record(
        self,
        record: EvidenceRecord,
        *,
        same_source_fn: Callable[[EvidenceRecord, EvidenceRecord], bool] | None = None,
        mint_id_fn: Callable[[Sequence[EvidenceRecord], EvidenceRecord], str] | None = None,
        actor: str = "assistant",
        summary: str = "",
    ) -> AppendEvidenceResult:
        """Atomically append or deduplicate one ``EvidenceRecord`` without touching ``ClaimGraph`` or Stop 1 approval."""
        if not isinstance(record, EvidenceRecord):
            raise TypeError(f"record must be EvidenceRecord, got {type(record).__name__}")

        def _norm_locator(raw: str) -> str:
            return raw.strip().replace("\\", "/").casefold()

        def _default_mint_id(existing: Sequence[EvidenceRecord]) -> str:
            highest = 0
            for item in existing:
                if item.source_id.startswith("S") and item.source_id[1:].isdigit():
                    highest = max(highest, int(item.source_id[1:]))
            return f"S{highest + 1}"

        now = _utc_now_iso()
        try:
            with self._write_tx() as conn:
                archived_row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?",
                    (_VERSION_ARCHIVED_META_KEY,),
                ).fetchone()
                if archived_row is not None and str(archived_row[0]) == "1":
                    raise ArchivedSequenceError(
                        "This completed essay version is archived and read-only.",
                        code="version-archived-readonly",
                    )
                archive_dirs = [self._db_path.parent]
                if self._db_path.parent.parent.name == "versions":
                    archive_dirs.append(self._db_path.parent.parent.parent)
                for candidate_dir in archive_dirs:
                    marker = candidate_dir / ARCHIVED_NAME
                    if marker.is_symlink() or marker.exists():
                        raise ArchivedSequenceError(
                            "This module is archived and read-only.",
                            code="module-archived",
                        )

                ev_row = conn.execute(
                    "SELECT payload_json FROM evidence_catalogs WHERE id = 1"
                ).fetchone()
                existing_catalog = (
                    EvidenceCatalog.from_dict(json.loads(ev_row[0]))
                    if ev_row is not None
                    else EvidenceCatalog(records=())
                )
                existing_records = existing_catalog.records

                ms_row = conn.execute(
                    "SELECT ir_sha256 FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                prev_ir_sha256: str | None = str(ms_row[0]) if ms_row is not None else None

                match_idx: int | None = None
                if record.file_sha256:
                    for idx, existing in enumerate(existing_records):
                        if existing.file_sha256 and existing.file_sha256 == record.file_sha256:
                            match_idx = idx
                            break
                if match_idx is None and record.locator.strip():
                    target_loc = _norm_locator(record.locator)
                    for idx, existing in enumerate(existing_records):
                        if (
                            existing.locator.strip()
                            and _norm_locator(existing.locator) == target_loc
                        ):
                            match_idx = idx
                            break
                if match_idx is None and same_source_fn is not None:
                    for idx, existing in enumerate(existing_records):
                        if same_source_fn(existing, record):
                            match_idx = idx
                            break

                if match_idx is not None:
                    existing = existing_records[match_idx]
                    same_locator = bool(
                        existing.locator.strip()
                        and record.locator.strip()
                        and _norm_locator(existing.locator) == _norm_locator(record.locator)
                    )
                    same_sha = bool(
                        existing.file_sha256
                        and record.file_sha256
                        and existing.file_sha256 == record.file_sha256
                    )
                    can_update_file_binding = (
                        not existing.file_sha256
                        or not existing.locator.strip()
                        or same_locator
                        or same_sha
                    )
                    sha_covered = (
                        not record.file_sha256
                        or existing.file_sha256 == record.file_sha256
                        or not can_update_file_binding
                    )
                    pages_covered = (
                        not record.printed_pages
                        or bool(existing.printed_pages)
                        or not can_update_file_binding
                    )
                    retracted_covered = (not record.retracted) or existing.retracted
                    if sha_covered and pages_covered and retracted_covered:
                        conn.execute("ROLLBACK")
                        return AppendEvidenceResult(
                            record=existing,
                            catalog=existing_catalog,
                            catalog_sha256=existing_catalog.catalog_sha256,
                            duplicate=True,
                            seal_invalidated=False,
                            ir_sha256=prev_ir_sha256,
                        )
                    if can_update_file_binding:
                        final_record = replace(
                            existing,
                            file_sha256=record.file_sha256 or existing.file_sha256,
                            locator=existing.locator or record.locator,
                            printed_pages=existing.printed_pages or record.printed_pages,
                            retracted=existing.retracted or record.retracted,
                        )
                    else:
                        final_record = replace(
                            existing,
                            retracted=existing.retracted or record.retracted,
                        )
                    merged_records = tuple(
                        final_record if idx == match_idx else item
                        for idx, item in enumerate(existing_records)
                    )
                else:
                    next_id = (
                        mint_id_fn(existing_records, record)
                        if mint_id_fn is not None
                        else _default_mint_id(existing_records)
                    )
                    if not isinstance(next_id, str) or not SOURCE_ID_RE.match(next_id):
                        raise ValueError(
                            f"mint_id_fn must return a valid S# source ID, got {next_id!r}"
                        )
                    existing_ids = {item.source_id for item in existing_records}
                    if next_id in existing_ids:
                        raise ValueError(f"mint_id_fn returned already-used source ID {next_id!r}")
                    final_record = replace(record, source_id=next_id)
                    merged_records = (*existing_records, final_record)

                merged_catalog = EvidenceCatalog(records=merged_records)
                digest = merged_catalog.catalog_sha256

                had_draft_approval = (
                    conn.execute(
                        "SELECT 1 FROM meta WHERE key = ?",
                        (_DRAFT_APPROVED_META_KEY,),
                    ).fetchone()
                    is not None
                )
                had_pending_approve = (
                    conn.execute(
                        "SELECT 1 FROM pending_tx WHERE action = 'approve_draft' LIMIT 1"
                    ).fetchone()
                    is not None
                )
                had_compiled = (
                    conn.execute(
                        "SELECT 1 FROM meta WHERE key = ?",
                        (_COMPILED_IR_META_KEY,),
                    ).fetchone()
                    is not None
                )
                had_passing_verdict = False
                if prev_ir_sha256:
                    verdict_row = conn.execute(
                        """
                        SELECT passed FROM review_verdicts
                        WHERE ir_sha256 = ?
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (prev_ir_sha256,),
                    ).fetchone()
                    had_passing_verdict = verdict_row is not None and int(verdict_row[0]) == 1

                conn.execute(
                    """
                    INSERT OR REPLACE INTO evidence_catalogs (id, catalog_sha256, payload_json, updated_at)
                    VALUES (1, ?, ?, ?)
                    """,
                    (digest, merged_catalog.canonical_json(), now),
                )
                conn.execute("DELETE FROM meta WHERE key = ?", (_DRAFT_APPROVED_META_KEY,))
                conn.execute("DELETE FROM pending_tx WHERE action = 'approve_draft'")
                updated_ms = self._sync_latest_manuscript_binding(
                    conn,
                    evidence_sha256=digest,
                    now=now,
                )
                result_ir_sha256 = (
                    updated_ms.ir_sha256 if updated_ms is not None else prev_ir_sha256
                )
                seal_invalidated = bool(
                    had_draft_approval
                    or had_pending_approve
                    or had_compiled
                    or (updated_ms is not None and had_passing_verdict)
                )
                self._insert_provenance(
                    conn,
                    event_type="evidence_saved",
                    actor=actor,
                    summary=summary
                    or f"Added verified source {final_record.source_id} ({len(merged_catalog.records)} sources)",
                    details={
                        "added_source_id": final_record.source_id,
                        "catalog_sha256": digest,
                        "source_count": len(merged_catalog.records),
                    },
                    created_at=now,
                )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise ArchivedSequenceError(str(exc), code="version-archived-readonly") from exc
            raise
        return AppendEvidenceResult(
            record=final_record,
            catalog=merged_catalog,
            catalog_sha256=digest,
            duplicate=False,
            seal_invalidated=seal_invalidated,
            ir_sha256=result_ir_sha256,
        )

    # --- ClaimGraph ---

    def save_claim_graph(
        self,
        graph: ClaimGraph,
        *,
        actor: str = "system",
        summary: str = "",
    ) -> None:
        if not isinstance(graph, ClaimGraph):
            raise TypeError(f"graph must be ClaimGraph, got {type(graph).__name__}")
        payload = graph.canonical_json()
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO claim_graphs (id, payload_json, updated_at)
                VALUES (1, ?, ?)
                """,
                (payload, now),
            )
            conn.execute("DELETE FROM meta WHERE key = ?", (_PLAN_APPROVED_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_CONTRACT_REOPEN_REQUIRED_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_DRAFT_APPROVED_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_COMPILED_IR_META_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_COMPILED_DELIVERABLES_META_KEY,))
            conn.execute("DELETE FROM pending_tx WHERE action = 'approve_draft'")
            self._insert_provenance(
                conn,
                event_type="claim_graph_saved",
                actor=actor,
                summary=summary or f"Saved claim graph ({len(graph.nodes)} nodes)",
                details={"node_count": len(graph.nodes)},
                created_at=now,
            )

    def load_claim_graph(self) -> ClaimGraph | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute("SELECT payload_json FROM claim_graphs WHERE id = 1").fetchone()
            if row is None:
                return None
            return ClaimGraph.from_dict(json.loads(row[0]))

    # --- ManuscriptIR revisions ---

    def save_manuscript(
        self,
        manuscript: ManuscriptIR,
        *,
        actor: str = "assistant",
        summary: str = "",
    ) -> ManuscriptIR:
        """Atomically persist a manuscript revision, prune stale pending_tx, and log provenance."""
        if not isinstance(manuscript, ManuscriptIR):
            raise TypeError(f"manuscript must be ManuscriptIR, got {type(manuscript).__name__}")
        now = _utc_now_iso()
        with self._write_tx() as conn:
            row = conn.execute("SELECT MAX(revision) FROM manuscript_revisions").fetchone()
            max_rev = int(row[0]) if row is not None and row[0] is not None else None
            if max_rev is None:
                target_rev = manuscript.revision if manuscript.revision >= 1 else 1
            elif manuscript.revision <= max_rev:
                target_rev = max_rev + 1
            else:
                target_rev = manuscript.revision

            if target_rev != manuscript.revision:
                saved = ManuscriptIR(
                    sequence_id=manuscript.sequence_id,
                    revision=target_rev,
                    contract_sha256=manuscript.contract_sha256,
                    evidence_sha256=manuscript.evidence_sha256,
                    title=manuscript.title,
                    sections=manuscript.sections,
                    rejected_source_ids=manuscript.rejected_source_ids,
                    seed_notes=manuscript.seed_notes,
                    student_revision_log=manuscript.student_revision_log,
                )
            else:
                saved = manuscript

            conn.execute(
                """
                INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (saved.revision, saved.ir_sha256, saved.canonical_json(), now),
            )
            conn.execute(
                "DELETE FROM pending_tx WHERE base_ir_sha256 != '' AND base_ir_sha256 != ?",
                (saved.ir_sha256,),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND value != ?",
                (_DRAFT_APPROVED_META_KEY, saved.ir_sha256),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND value != ?",
                (_COMPILED_IR_META_KEY, saved.ir_sha256),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND NOT EXISTS "
                "(SELECT 1 FROM meta WHERE key = ? AND value = ?)",
                (_COMPILED_DELIVERABLES_META_KEY, _COMPILED_IR_META_KEY, saved.ir_sha256),
            )
            conn.execute("DELETE FROM meta WHERE key = ?", (_DRAFTING_REOPEN_REQUIRED_META_KEY,))
            self._insert_provenance(
                conn,
                event_type="manuscript_saved",
                actor=actor,
                summary=summary or f"Saved manuscript revision {saved.revision}",
                details={
                    "revision": saved.revision,
                    "ir_sha256": saved.ir_sha256,
                    "section_count": len(saved.sections),
                },
                created_at=now,
            )
        return saved

    def save_manuscript_if_hash_matches(
        self,
        manuscript: ManuscriptIR,
        *,
        expected_ir_sha256: str,
        actor: str = "student",
        summary: str = "",
    ) -> ManuscriptIR:
        """Atomically persist a manuscript revision only if the latest hash still matches.

        Inside a single write transaction this verifies the version is not archived,
        checks the latest stored ``ir_sha256`` equals ``expected_ir_sha256``, writes
        ``max_rev + 1``, clears stale approval/compile/reopen metadata tied to old
        hashes, and records a ``manuscript_saved`` provenance event.
        """
        if not isinstance(manuscript, ManuscriptIR):
            raise TypeError(f"manuscript must be ManuscriptIR, got {type(manuscript).__name__}")
        expected = expected_ir_sha256.strip().lower() if isinstance(expected_ir_sha256, str) else ""
        if not expected:
            raise ManuscriptHashMismatchError("Expected draft version hash is required.")
        now = _utc_now_iso()
        try:
            with self._write_tx() as conn:
                archived_row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?",
                    (_VERSION_ARCHIVED_META_KEY,),
                ).fetchone()
                if archived_row is not None and str(archived_row[0]) == "1":
                    raise ArchivedSequenceError(
                        "This completed essay version is archived and read-only."
                    )
                archive_dirs = [self._db_path.parent]
                if self._db_path.parent.parent.name == "versions":
                    archive_dirs.append(self._db_path.parent.parent.parent)
                for candidate_dir in archive_dirs:
                    marker = candidate_dir / ARCHIVED_NAME
                    if marker.is_symlink() or marker.exists():
                        raise ArchivedSequenceError("This module is archived and read-only.")

                latest_row = conn.execute(
                    "SELECT revision, ir_sha256 FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if latest_row is None:
                    raise ManuscriptHashMismatchError("No saved draft exists yet.")
                max_rev = int(latest_row[0])
                latest_sha = str(latest_row[1]).strip().lower()
                if latest_sha != expected:
                    raise ManuscriptHashMismatchError(
                        "The draft was updated since you opened it. Refresh and try again."
                    )

                target_rev = max_rev + 1
                saved = ManuscriptIR(
                    sequence_id=manuscript.sequence_id,
                    revision=target_rev,
                    contract_sha256=manuscript.contract_sha256,
                    evidence_sha256=manuscript.evidence_sha256,
                    title=manuscript.title,
                    sections=manuscript.sections,
                    rejected_source_ids=manuscript.rejected_source_ids,
                    seed_notes=manuscript.seed_notes,
                    student_revision_log=manuscript.student_revision_log,
                )
                conn.execute(
                    """
                    INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (saved.revision, saved.ir_sha256, saved.canonical_json(), now),
                )
                conn.execute(
                    "DELETE FROM pending_tx WHERE base_ir_sha256 != '' AND base_ir_sha256 != ?",
                    (saved.ir_sha256,),
                )
                conn.execute(
                    "DELETE FROM meta WHERE key = ? AND value != ?",
                    (_DRAFT_APPROVED_META_KEY, saved.ir_sha256),
                )
                conn.execute(
                    "DELETE FROM meta WHERE key = ? AND value != ?",
                    (_COMPILED_IR_META_KEY, saved.ir_sha256),
                )
                conn.execute(
                    "DELETE FROM meta WHERE key = ? AND NOT EXISTS "
                    "(SELECT 1 FROM meta WHERE key = ? AND value = ?)",
                    (_COMPILED_DELIVERABLES_META_KEY, _COMPILED_IR_META_KEY, saved.ir_sha256),
                )
                conn.execute(
                    "DELETE FROM meta WHERE key = ?", (_DRAFTING_REOPEN_REQUIRED_META_KEY,)
                )
                self._insert_provenance(
                    conn,
                    event_type="manuscript_saved",
                    actor=actor,
                    summary=summary or f"Saved manuscript revision {saved.revision}",
                    details={
                        "revision": saved.revision,
                        "ir_sha256": saved.ir_sha256,
                        "section_count": len(saved.sections),
                    },
                    created_at=now,
                )
        except PermissionError as exc:
            if "archived" in str(exc).lower():
                raise ArchivedSequenceError(str(exc)) from exc
            raise
        return saved

    @staticmethod
    def _trailing_autosave_provenance_id(conn: sqlite3.Connection) -> int | None:
        prov_row = conn.execute(
            "SELECT id, event_type, details_json FROM provenance_events ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if prov_row is None or str(prov_row[1]) != "writing_sheet_imported":
            return None
        try:
            details = json.loads(prov_row[2])
        except (TypeError, ValueError):
            return None
        if isinstance(details, dict) and details.get("autosave") is True:
            return int(prov_row[0])
        return None

    def save_writing_sheet_import(
        self,
        profile: StylometricProfile,
        manuscript: ManuscriptIR,
        *,
        actor: str = "student",
        summary: str = "",
        coalesce_pre_draft: bool = False,
    ) -> ManuscriptIR:
        """Atomically persist calibrated voice profile, Writing Sheet seed notes, and provenance."""
        if not isinstance(profile, StylometricProfile):
            raise TypeError(f"profile must be StylometricProfile, got {type(profile).__name__}")
        if not isinstance(manuscript, ManuscriptIR):
            raise TypeError(f"manuscript must be ManuscriptIR, got {type(manuscript).__name__}")
        now = _utc_now_iso()
        profile_json = profile.canonical_json()
        with self._write_tx() as conn:
            latest_row = conn.execute(
                """
                SELECT revision, payload_json FROM manuscript_revisions
                ORDER BY revision DESC
                LIMIT 1
                """
            ).fetchone()
            latest_ms = (
                ManuscriptIR.from_dict(json.loads(latest_row[1]))
                if latest_row is not None
                else None
            )
            autosave_sha_row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (_PRE_DRAFT_AUTOSAVE_SHA_KEY,),
            ).fetchone()
            autosave_sha = str(autosave_sha_row[0]) if autosave_sha_row is not None else ""
            if (
                coalesce_pre_draft
                and latest_ms is not None
                and latest_ms.sections == ()
                and manuscript.sections == ()
            ):
                status_row = conn.execute(
                    "SELECT value FROM meta WHERE key = ?",
                    (_WRITING_SHEET_STATUS_META_KEY,),
                ).fetchone()
                current_status = str(status_row[0]) if status_row is not None else ""
                if latest_ms.seed_notes == manuscript.seed_notes and current_status == "imported":
                    return latest_ms

            in_place_pre_draft = bool(
                coalesce_pre_draft
                and latest_ms is not None
                and latest_ms.sections == ()
                and manuscript.sections == ()
                and autosave_sha
                and autosave_sha == latest_ms.ir_sha256
            )

            if not coalesce_pre_draft:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO stylometric_profiles (id, payload_json, updated_at)
                    VALUES (1, ?, ?)
                    """,
                    (profile_json, now),
                )
            max_rev = (
                int(latest_row[0]) if latest_row is not None and latest_row[0] is not None else None
            )
            if in_place_pre_draft and latest_ms is not None:
                target_rev = latest_ms.revision
            elif max_rev is None:
                target_rev = manuscript.revision if manuscript.revision >= 1 else 1
            elif manuscript.revision <= max_rev:
                target_rev = max_rev + 1
            else:
                target_rev = manuscript.revision

            if target_rev != manuscript.revision:
                saved = ManuscriptIR(
                    sequence_id=manuscript.sequence_id,
                    revision=target_rev,
                    contract_sha256=manuscript.contract_sha256,
                    evidence_sha256=manuscript.evidence_sha256,
                    title=manuscript.title,
                    sections=manuscript.sections,
                    rejected_source_ids=manuscript.rejected_source_ids,
                    seed_notes=manuscript.seed_notes,
                    student_revision_log=manuscript.student_revision_log,
                )
            else:
                saved = manuscript

            if in_place_pre_draft:
                conn.execute(
                    """
                    UPDATE manuscript_revisions
                    SET ir_sha256 = ?, payload_json = ?, created_at = ?
                    WHERE revision = ?
                    """,
                    (saved.ir_sha256, saved.canonical_json(), now, saved.revision),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (saved.revision, saved.ir_sha256, saved.canonical_json(), now),
                )
            conn.execute(
                "DELETE FROM pending_tx WHERE base_ir_sha256 != '' AND base_ir_sha256 != ?",
                (saved.ir_sha256,),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND value != ?",
                (_DRAFT_APPROVED_META_KEY, saved.ir_sha256),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND value != ?",
                (_COMPILED_IR_META_KEY, saved.ir_sha256),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND NOT EXISTS "
                "(SELECT 1 FROM meta WHERE key = ? AND value = ?)",
                (_COMPILED_DELIVERABLES_META_KEY, _COMPILED_IR_META_KEY, saved.ir_sha256),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_WRITING_SHEET_STATUS_META_KEY, "imported"),
            )
            if coalesce_pre_draft:
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (_PRE_DRAFT_AUTOSAVE_SHA_KEY, saved.ir_sha256),
                )
            else:
                conn.execute("DELETE FROM meta WHERE key = ?", (_PRE_DRAFT_AUTOSAVE_SHA_KEY,))
            conn.execute("DELETE FROM meta WHERE key = ?", (_DRAFTING_REOPEN_REQUIRED_META_KEY,))
            resolved_summary = (
                summary or f"Imported {len(saved.seed_notes)} Micro Writing Sheet note(s)"
            )
            details: dict[str, Any] = {
                "revision": saved.revision,
                "ir_sha256": saved.ir_sha256,
                "seed_note_count": len(saved.seed_notes),
                "profile_mode": profile.mode,
            }
            if coalesce_pre_draft:
                details["autosave"] = True
            updated_provenance = False
            if in_place_pre_draft:
                autosave_prov_id = self._trailing_autosave_provenance_id(conn)
                if autosave_prov_id is not None:
                    conn.execute(
                        """
                        UPDATE provenance_events
                        SET summary = ?, details_json = ?, created_at = ?
                        WHERE id = ?
                        """,
                        (resolved_summary, canonical_json(details), now, autosave_prov_id),
                    )
                    updated_provenance = True
            if not updated_provenance:
                self._insert_provenance(
                    conn,
                    event_type="writing_sheet_imported",
                    actor=actor,
                    summary=resolved_summary,
                    details=details,
                    created_at=now,
                )
        return saved

    def clear_pre_draft_writing_sheet_notes(self, *, actor: str = "student") -> None:
        """Clear saved seed notes on a pre-draft revision and reset status to 'pending'."""
        now = _utc_now_iso()
        with self._write_tx() as conn:
            latest_row = conn.execute(
                """
                SELECT revision, payload_json FROM manuscript_revisions
                ORDER BY revision DESC
                LIMIT 1
                """
            ).fetchone()
            if latest_row is None:
                return
            latest_ms = ManuscriptIR.from_dict(json.loads(latest_row[1]))
            if latest_ms.sections != ():
                return
            status_row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (_WRITING_SHEET_STATUS_META_KEY,),
            ).fetchone()
            current_status = str(status_row[0]) if status_row is not None else ""
            if latest_ms.seed_notes == () and current_status != "imported":
                return
            autosave_sha_row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (_PRE_DRAFT_AUTOSAVE_SHA_KEY,),
            ).fetchone()
            autosave_sha = str(autosave_sha_row[0]) if autosave_sha_row is not None else ""
            in_place_pre_draft = bool(autosave_sha and autosave_sha == latest_ms.ir_sha256)
            target_rev = latest_ms.revision if in_place_pre_draft else latest_ms.revision + 1
            cleared = ManuscriptIR(
                sequence_id=latest_ms.sequence_id,
                revision=target_rev,
                contract_sha256=latest_ms.contract_sha256,
                evidence_sha256=latest_ms.evidence_sha256,
                title=latest_ms.title,
                sections=(),
                rejected_source_ids=latest_ms.rejected_source_ids,
                seed_notes=(),
                student_revision_log=latest_ms.student_revision_log,
            )
            if in_place_pre_draft:
                conn.execute(
                    """
                    UPDATE manuscript_revisions
                    SET ir_sha256 = ?, payload_json = ?, created_at = ?
                    WHERE revision = ?
                    """,
                    (cleared.ir_sha256, cleared.canonical_json(), now, cleared.revision),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (cleared.revision, cleared.ir_sha256, cleared.canonical_json(), now),
                )
            conn.execute(
                "DELETE FROM pending_tx WHERE base_ir_sha256 != '' AND base_ir_sha256 != ?",
                (cleared.ir_sha256,),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND value != ?",
                (_DRAFT_APPROVED_META_KEY, cleared.ir_sha256),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND value != ?",
                (_COMPILED_IR_META_KEY, cleared.ir_sha256),
            )
            conn.execute(
                "DELETE FROM meta WHERE key = ? AND NOT EXISTS "
                "(SELECT 1 FROM meta WHERE key = ? AND value = ?)",
                (_COMPILED_DELIVERABLES_META_KEY, _COMPILED_IR_META_KEY, cleared.ir_sha256),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_WRITING_SHEET_STATUS_META_KEY, "pending"),
            )
            conn.execute("DELETE FROM meta WHERE key = ?", (_PRE_DRAFT_AUTOSAVE_SHA_KEY,))
            details = {
                "revision": cleared.revision,
                "ir_sha256": cleared.ir_sha256,
                "seed_note_count": 0,
                "writing_sheet_status": "pending",
            }
            updated_provenance = False
            if in_place_pre_draft:
                autosave_prov_id = self._trailing_autosave_provenance_id(conn)
                if autosave_prov_id is not None:
                    conn.execute(
                        """
                        UPDATE provenance_events
                        SET event_type = ?, actor = ?, summary = ?, details_json = ?, created_at = ?
                        WHERE id = ?
                        """,
                        (
                            "writing_sheet_status_updated",
                            actor,
                            "Cleared draft Micro Writing Sheet notes",
                            canonical_json(details),
                            now,
                            autosave_prov_id,
                        ),
                    )
                    updated_provenance = True
            if not updated_provenance:
                self._insert_provenance(
                    conn,
                    event_type="writing_sheet_status_updated",
                    actor=actor,
                    summary="Cleared draft Micro Writing Sheet notes",
                    details=details,
                    created_at=now,
                )

    def load_latest_manuscript(self) -> ManuscriptIR | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                """
                SELECT payload_json FROM manuscript_revisions
                ORDER BY revision DESC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            return ManuscriptIR.from_dict(json.loads(row[0]))

    def load_manuscript_revision(self, revision: int) -> ManuscriptIR | None:
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValueError(f"revision must be a non-negative int, got {revision!r}")
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT payload_json FROM manuscript_revisions WHERE revision = ?",
                (revision,),
            ).fetchone()
            if row is None:
                return None
            return ManuscriptIR.from_dict(json.loads(row[0]))

    def list_manuscript_revisions(
        self,
        *,
        tail_limit: int | None = None,
    ) -> list[tuple[int, str, str]]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            if tail_limit is not None:
                if (
                    isinstance(tail_limit, bool)
                    or not isinstance(tail_limit, int)
                    or tail_limit < 0
                ):
                    raise ValueError(f"tail_limit must be a non-negative int, got {tail_limit!r}")
                if tail_limit == 0:
                    return []
                rows = conn.execute(
                    """
                    SELECT revision, ir_sha256, created_at
                    FROM manuscript_revisions
                    ORDER BY revision DESC
                    LIMIT ?
                    """,
                    (tail_limit,),
                ).fetchall()
                rows.reverse()
            else:
                rows = conn.execute(
                    """
                    SELECT revision, ir_sha256, created_at
                    FROM manuscript_revisions
                    ORDER BY revision ASC
                    """
                ).fetchall()
            return [(int(rev), str(sha), str(ts)) for rev, sha, ts in rows]

    # --- ReviewVerdicts ---

    def save_review_verdict(
        self,
        verdict: ReviewVerdict,
        *,
        actor: str = "reviewer",
        summary: str = "",
    ) -> int:
        if not isinstance(verdict, ReviewVerdict):
            raise TypeError(f"verdict must be ReviewVerdict, got {type(verdict).__name__}")
        now = verdict.created_at or _utc_now_iso()
        stored = (
            verdict
            if verdict.created_at
            else ReviewVerdict(
                ir_sha256=verdict.ir_sha256,
                passed=verdict.passed,
                rubric_rows=verdict.rubric_rows,
                craft_findings=verdict.craft_findings,
                revision_tickets=verdict.revision_tickets,
                reviewer_seat=verdict.reviewer_seat,
                created_at=now,
                claim_support_notes=verdict.claim_support_notes,
                examiner_summary=verdict.examiner_summary,
            )
        )
        with self._write_tx() as conn:
            cursor = conn.execute(
                """
                INSERT INTO review_verdicts (ir_sha256, passed, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    stored.ir_sha256,
                    1 if stored.passed else 0,
                    stored.canonical_json(),
                    now,
                ),
            )
            row_id = int(cursor.lastrowid or 0)
            self._insert_provenance(
                conn,
                event_type="review_verdict_saved",
                actor=actor,
                summary=summary
                or f"Recorded review verdict ({'PASS' if stored.passed else 'FAIL'})",
                details={
                    "verdict_id": row_id,
                    "ir_sha256": stored.ir_sha256,
                    "passed": stored.passed,
                    "craft_findings_count": len(stored.craft_findings),
                },
                created_at=now,
            )
        return row_id

    def load_latest_review_verdict(self) -> ReviewVerdict | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                """
                SELECT payload_json FROM review_verdicts
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            return ReviewVerdict.from_dict(json.loads(row[0]))

    def list_review_verdicts(
        self,
        *,
        tail_limit: int | None = None,
    ) -> list[ReviewVerdict]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            if tail_limit is not None:
                if (
                    isinstance(tail_limit, bool)
                    or not isinstance(tail_limit, int)
                    or tail_limit < 0
                ):
                    raise ValueError(f"tail_limit must be a non-negative int, got {tail_limit!r}")
                if tail_limit == 0:
                    return []
                rows = conn.execute(
                    """
                    SELECT payload_json FROM review_verdicts
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (tail_limit,),
                ).fetchall()
                rows.reverse()
            else:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM review_verdicts
                    ORDER BY id ASC
                    """
                ).fetchall()
            return [ReviewVerdict.from_dict(json.loads(row[0])) for row in rows]

    def load_passing_verdict_for(self, ir_sha256: str) -> ReviewVerdict | None:
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            return None
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                """
                SELECT passed, payload_json FROM review_verdicts
                WHERE ir_sha256 = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (ir_sha256,),
            ).fetchone()
            if row is None or int(row[0]) != 1:
                return None
            verdict = ReviewVerdict.from_dict(json.loads(row[1]))
            return verdict if verdict.passed else None

    # --- Time-unlimited PendingAction transactions ---

    def save_pending_tx(self, action: PendingAction) -> None:
        """Persist an unconfirmed PendingAction with no time-based expiry."""
        if not isinstance(action, PendingAction):
            raise TypeError(f"action must be PendingAction, got {type(action).__name__}")
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO pending_tx (tx_id, action, base_ir_sha256, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    action.tx_id,
                    action.action,
                    action.base_ir_sha256,
                    action.canonical_json(),
                    action.created_at,
                ),
            )
            self._insert_provenance(
                conn,
                event_type="pending_tx_saved",
                actor="system",
                summary=f"Saved pending preview {action.tx_id} ({action.action})",
                details={
                    "tx_id": action.tx_id,
                    "action": action.action,
                    "base_ir_sha256": action.base_ir_sha256,
                },
            )

    def load_pending_tx(self, tx_id: str) -> PendingAction | None:
        if not isinstance(tx_id, str) or not tx_id.strip():
            return None
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                "SELECT payload_json FROM pending_tx WHERE tx_id = ?",
                (tx_id,),
            ).fetchone()
            if row is None:
                return None
            return PendingAction.from_dict(json.loads(row[0]))

    def list_pending_tx(self) -> list[PendingAction]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                """
                SELECT payload_json FROM pending_tx
                ORDER BY created_at ASC, tx_id ASC
                """
            ).fetchall()
            return [PendingAction.from_dict(json.loads(row[0])) for row in rows]

    def consume_pending_tx(self, tx_id: str) -> PendingAction | None:
        if not isinstance(tx_id, str) or not tx_id.strip():
            return None
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT payload_json FROM pending_tx WHERE tx_id = ?",
                (tx_id,),
            ).fetchone()
            if row is None:
                return None
            action = PendingAction.from_dict(json.loads(row[0]))
            conn.execute("DELETE FROM pending_tx WHERE tx_id = ?", (tx_id,))
            self._insert_provenance(
                conn,
                event_type="pending_tx_consumed",
                actor="student",
                summary=f"Confirmed pending action {action.tx_id} ({action.action})",
                details={"tx_id": action.tx_id, "action": action.action},
            )
            return action

    def discard_pending_tx(self, tx_id: str) -> bool:
        if not isinstance(tx_id, str) or not tx_id.strip():
            return False
        with self._write_tx() as conn:
            cursor = conn.execute("DELETE FROM pending_tx WHERE tx_id = ?", (tx_id,))
            deleted = cursor.rowcount > 0
            if deleted:
                self._insert_provenance(
                    conn,
                    event_type="pending_tx_discarded",
                    actor="student",
                    summary=f"Discarded pending preview {tx_id}",
                    details={"tx_id": tx_id},
                )
            return deleted

    # --- Provenance timeline ---

    def append_provenance(
        self,
        event_type: str,
        *,
        actor: str = "system",
        summary: str = "",
        details: Mapping[str, Any] | None = None,
    ) -> int:
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValueError("event_type must be a non-empty string")
        with self._write_tx() as conn:
            return self._insert_provenance(
                conn,
                event_type=event_type.strip(),
                actor=actor,
                summary=summary,
                details=details,
            )

    def list_provenance(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        with self._read_conn() as conn:
            if conn is None:
                return []
            if limit is not None:
                if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                    raise ValueError(f"limit must be a non-negative int, got {limit!r}")
                if limit == 0:
                    return []
                rows = conn.execute(
                    """
                    SELECT id, event_type, actor, summary, details_json, created_at
                    FROM provenance_events
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, event_type, actor, summary, details_json, created_at
                    FROM provenance_events
                    ORDER BY id ASC
                    """
                ).fetchall()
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

    def list_provenance_tail(self, limit: int) -> list[dict[str, Any]]:
        """Return the last ``limit`` provenance events in ascending chronological order."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError(f"limit must be a non-negative int, got {limit!r}")
        if limit == 0:
            return []
        with self._read_conn() as conn:
            if conn is None:
                return []
            rows = conn.execute(
                """
                SELECT id, event_type, actor, summary, details_json, created_at
                FROM provenance_events
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            rows.reverse()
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

    def summarize_gate_blockers(self) -> dict[str, Any]:
        """Return a read-only, code-only summary of recorded ``gate_blockers`` provenance events.

        ``by_code`` is sorted alphabetically by blocker code for deterministic ordering.
        Safe on missing/empty databases and malformed ``details_json`` payloads.
        """
        with self._read_conn() as conn:
            if conn is None:
                return _empty_gate_blocker_summary()
            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            if "provenance_events" not in tables:
                return _empty_gate_blocker_summary()
            latest_revision: int | None = None
            if "manuscript_revisions" in tables:
                rev_row = conn.execute("SELECT MAX(revision) FROM manuscript_revisions").fetchone()
                if rev_row is not None and rev_row[0] is not None:
                    latest_revision = int(rev_row[0])
            rows = conn.execute(
                """
                SELECT details_json
                FROM provenance_events
                WHERE event_type = 'gate_blockers'
                ORDER BY id ASC
                """
            ).fetchall()
            return _summarize_gate_blocker_rows(
                [row[0] for row in rows],
                latest_revision=latest_revision,
            )

    # --- Meta helpers & debug snapshot ---

    def get_meta(self, key: str) -> str | None:
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return str(row[0]) if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (key, value),
            )

    def save_tutor_comments(
        self,
        comments: Sequence[Mapping[str, Any]],
        *,
        actor: str = "student",
        summary: str = "",
    ) -> list[dict[str, Any]]:
        """Persist bounded tutor revision comments in ``meta`` and log count-only provenance."""
        normalized = _normalize_tutor_comments(comments)
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_TUTOR_COMMENTS_META_KEY, canonical_json(normalized)),
            )
            self._insert_provenance(
                conn,
                event_type="tutor_comments_imported",
                actor=actor,
                summary=summary or f"Imported {len(normalized)} tutor comment(s)",
                details={"comment_count": len(normalized)},
                created_at=now,
            )
        return normalized

    def load_tutor_comments(self) -> list[dict[str, Any]]:
        """Return persisted tutor revision comments for this version, or ``[]``."""
        raw = self.get_meta(_TUTOR_COMMENTS_META_KEY)
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if not isinstance(parsed, list):
            return []
        return [dict(item) for item in parsed if isinstance(item, dict)]

    def acknowledge_word_count(
        self,
        ir_sha256: str | None = None,
        *,
        actor: str = "student",
    ) -> str:
        """Persist explicit word-count acknowledgement bound to a manuscript ``ir_sha256``.

        Survives sudden shutdowns and multi-day pauses for the acknowledged revision and
        automatically requires re-checking if a newer manuscript revision is saved.
        """
        explicit_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        now = _utc_now_iso()
        with self._write_tx() as conn:
            target_sha = explicit_sha
            if not target_sha:
                row = conn.execute(
                    "SELECT ir_sha256 FROM manuscript_revisions ORDER BY revision DESC LIMIT 1"
                ).fetchone()
                if row is None:
                    raise ValueError(
                        "Cannot acknowledge word count before a manuscript draft is saved."
                    )
                target_sha = str(row[0])
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_WORD_COUNT_ACK_META_KEY, target_sha),
            )
            self._insert_provenance(
                conn,
                event_type="word_count_acknowledged",
                actor=actor,
                summary="Student acknowledged current draft word count",
                details={"ir_sha256": target_sha},
                created_at=now,
            )
        return target_sha

    def is_word_count_acknowledged(self, ir_sha256: str | None = None) -> bool:
        """Return True when the given (or latest) manuscript revision has persisted acknowledgement."""
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        if not target_sha:
            latest = self.load_latest_manuscript()
            if latest is None:
                return False
            target_sha = latest.ir_sha256
        stored = self.get_meta(_WORD_COUNT_ACK_META_KEY)
        return bool(stored and stored == target_sha)

    def current_plan_sha256(self) -> str | None:
        """Return the combined SHA-256 of the saved contract and claim graph, or None."""
        contract = self.load_contract()
        claim_graph = self.load_claim_graph()
        if contract is None or claim_graph is None:
            return None
        return _compute_plan_sha256(contract, claim_graph)

    def approve_plan(
        self,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> str:
        """Bind explicit student Stop 1 approval to the current brief + argument plan."""
        now = _utc_now_iso()
        with self._write_tx() as conn:
            c_row = conn.execute("SELECT payload_json FROM contracts WHERE id = 1").fetchone()
            cg_row = conn.execute("SELECT payload_json FROM claim_graphs WHERE id = 1").fetchone()
            if c_row is None or cg_row is None:
                raise ValueError(
                    "Save both your assignment summary and section argument plan before approving the plan."
                )
            contract = AssignmentContract.from_dict(json.loads(c_row[0]))
            claim_graph = ClaimGraph.from_dict(json.loads(cg_row[0]))
            plan_sha = _compute_plan_sha256(contract, claim_graph)
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_PLAN_APPROVED_META_KEY, plan_sha),
            )
            self._insert_provenance(
                conn,
                event_type="plan_approved",
                actor=actor,
                summary=summary
                or "Student approved the assignment summary and section argument plan",
                details={
                    "plan_approved_sha256": plan_sha,
                    "contract_sha256": contract.content_sha256(),
                    "claim_graph_sha256": claim_graph.content_sha256(),
                },
                created_at=now,
            )
        return plan_sha

    def is_plan_approved(self) -> bool:
        """Return True when the current saved contract and claim graph are explicitly approved."""
        current_sha = self.current_plan_sha256()
        if current_sha is None:
            return False
        stored = self.get_meta(_PLAN_APPROVED_META_KEY)
        return bool(stored and stored == current_sha)

    def get_writing_sheet_status(self) -> WritingSheetStatus:
        """Return persisted Stop 3 Micro Writing Sheet status ('pending', 'imported', or 'skipped')."""
        stored = self.get_meta(_WRITING_SHEET_STATUS_META_KEY)
        if stored == "imported":
            return "imported"
        if stored == "skipped":
            return "skipped"
        latest = self.load_latest_manuscript()
        if latest is not None and latest.seed_notes:
            return "imported"
        return "pending"

    def set_writing_sheet_status(
        self,
        status: WritingSheetStatus,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> WritingSheetStatus:
        """Persist Stop 3 Micro Writing Sheet status with provenance."""
        if status not in _VALID_WRITING_SHEET_STATUSES:
            raise ValueError(
                f"writing_sheet_status must be one of {sorted(_VALID_WRITING_SHEET_STATUSES)}, got {status!r}"
            )
        now = _utc_now_iso()
        event_type = (
            "writing_sheet_skipped" if status == "skipped" else "writing_sheet_status_updated"
        )
        default_summary = (
            "Student explicitly skipped the Micro Writing Sheet"
            if status == "skipped"
            else f"Updated Micro Writing Sheet status to {status}"
        )
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_WRITING_SHEET_STATUS_META_KEY, status),
            )
            if status in {"imported", "skipped"}:
                conn.execute(
                    "DELETE FROM meta WHERE key = ?",
                    (_DRAFTING_REOPEN_REQUIRED_META_KEY,),
                )
            self._insert_provenance(
                conn,
                event_type=event_type,
                actor=actor,
                summary=summary or default_summary,
                details={"writing_sheet_status": status},
                created_at=now,
            )
        return status

    def approve_draft_for_compile(
        self,
        ir_sha256: str | None = None,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> str:
        """Bind explicit student Stop 4 approval to the exact reviewed manuscript ``ir_sha256``."""
        explicit_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        now = _utc_now_iso()
        with self._write_tx() as conn:
            row = conn.execute(
                "SELECT revision, ir_sha256 FROM manuscript_revisions "
                "ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            if row is None:
                raise ValueError(
                    "No saved draft exists yet. Draft and review your sections before approving for Word export."
                )
            latest_rev = int(row[0])
            latest_sha = str(row[1])
            target_sha = explicit_sha or latest_sha
            if target_sha != latest_sha:
                raise ValueError(
                    "Your draft changed since you checked it. Review the latest draft before approving."
                )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_DRAFT_APPROVED_META_KEY, target_sha),
            )
            self._insert_provenance(
                conn,
                event_type="draft_approved_for_compile",
                actor=actor,
                summary=summary or "Student approved the reviewed draft for final Word export",
                details={"ir_sha256": target_sha, "revision": latest_rev},
                created_at=now,
            )
        return target_sha

    def is_draft_approved_for_compile(self, ir_sha256: str | None = None) -> bool:
        """Return True when the given (or latest) manuscript revision has explicit student compile approval."""
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        if not target_sha:
            latest = self.load_latest_manuscript()
            if latest is None:
                return False
            target_sha = latest.ir_sha256
        stored = self.get_meta(_DRAFT_APPROVED_META_KEY)
        return bool(stored and stored == target_sha)

    def record_compiled(
        self,
        ir_sha256: str,
        *,
        deliverables: Mapping[str, str] | None = None,
        deliverable_hashes: Mapping[str, str] | None = None,
    ) -> str:
        """Persist compiled state bound to ``ir_sha256`` (auto-invalidated on later edits)."""
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            raise ValueError("ir_sha256 must be a non-empty string.")
        target_sha = ir_sha256.strip()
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
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_COMPILED_IR_META_KEY, target_sha),
            )
            if deliverables_clean:
                conn.execute(
                    "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (_COMPILED_DELIVERABLES_META_KEY, canonical_json(deliverables_clean)),
                )
            else:
                conn.execute("DELETE FROM meta WHERE key = ?", (_COMPILED_DELIVERABLES_META_KEY,))
        return target_sha

    def is_compiled_for(self, ir_sha256: str | None = None) -> bool:
        """Return True when the given (or latest) manuscript revision has been compiled."""
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        if not target_sha:
            latest = self.load_latest_manuscript()
            if latest is None:
                return False
            target_sha = latest.ir_sha256
        stored = self.get_meta(_COMPILED_IR_META_KEY)
        return bool(stored and stored == target_sha)

    def load_compiled_deliverables(self, ir_sha256: str | None = None) -> dict[str, str]:
        """Return resolved deliverable paths for the compiled revision, or ``{}`` if not compiled."""
        if not self.is_compiled_for(ir_sha256):
            return {}
        raw = self.get_meta(_COMPILED_DELIVERABLES_META_KEY)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        if not isinstance(parsed, dict):
            return {}
        resolved: dict[str, str] = {}
        for k, v in parsed.items():
            if (
                not isinstance(k, str)
                or k == "sha256"
                or k.endswith("_sha256")
                or not isinstance(v, str)
                or not v.strip()
            ):
                continue
            ref = v.strip()
            candidate = Path(ref)
            if candidate.is_absolute():
                resolved[k] = ref
            elif "/" not in ref and "\\" not in ref:
                resolved[k] = str(self._db_path.parent / ref)
            else:
                resolved[k] = str(workspace_root() / ref)
        return resolved

    def load_compiled_deliverable_hashes(self, ir_sha256: str | None = None) -> dict[str, str]:
        """Return recorded SHA-256 hex digests keyed by deliverable filename for the compiled revision."""
        if not self.is_compiled_for(ir_sha256):
            return {}
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        if not target_sha:
            latest = self.load_latest_manuscript()
            target_sha = latest.ir_sha256 if latest is not None else ""
        hashes: dict[str, str] = {}
        with self._read_conn() as conn:
            if conn is None:
                return {}
            row = conn.execute(
                "SELECT value FROM meta WHERE key = ?",
                (_COMPILED_DELIVERABLES_META_KEY,),
            ).fetchone()
            if row is not None and isinstance(row[0], str):
                try:
                    parsed = json.loads(row[0])
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict):
                    raw_hashes = parsed.get("sha256")
                    if isinstance(raw_hashes, dict):
                        for name, digest in raw_hashes.items():
                            if (
                                isinstance(name, str)
                                and name.strip()
                                and isinstance(digest, str)
                                and digest.strip()
                            ):
                                hashes[Path(name.strip()).name] = digest.strip().lower()
                    for path_key, sha_key in (
                        ("docx_path", "docx_sha256"),
                        ("findings_path", "findings_sha256"),
                        ("comments_path", "comments_sha256"),
                        ("track_changes_path", "track_changes_sha256"),
                        ("provenance_path", "provenance_sha256"),
                    ):
                        raw_path = parsed.get(path_key)
                        raw_sha = parsed.get(sha_key)
                        if (
                            isinstance(raw_path, str)
                            and raw_path.strip()
                            and isinstance(raw_sha, str)
                            and raw_sha.strip()
                        ):
                            hashes.setdefault(Path(raw_path.strip()).name, raw_sha.strip().lower())
            ev_row = conn.execute(
                "SELECT details_json FROM provenance_events WHERE event_type = 'compiled' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if ev_row is not None and isinstance(ev_row[0], str):
                try:
                    details = json.loads(ev_row[0])
                except json.JSONDecodeError:
                    details = None
                if isinstance(details, dict):
                    ev_ir = details.get("ir_sha256")
                    if isinstance(ev_ir, str) and bool(target_sha) and ev_ir.strip() == target_sha:
                        for file_key, sha_key in (
                            ("docx_file", "docx_sha256"),
                            ("findings_file", "findings_sha256"),
                            ("comments_file", "comments_sha256"),
                            ("track_changes_file", "track_changes_sha256"),
                            ("provenance_file", "provenance_sha256"),
                        ):
                            raw_name = details.get(file_key)
                            raw_sha = details.get(sha_key)
                            if (
                                isinstance(raw_name, str)
                                and raw_name.strip()
                                and isinstance(raw_sha, str)
                                and raw_sha.strip()
                            ):
                                hashes.setdefault(
                                    Path(raw_name.strip()).name, raw_sha.strip().lower()
                                )
        return hashes

    # --- Per-version completion archiving & roll-forward state ---

    def is_version_archived(self) -> bool:
        """Return True when this specific version has been completed and archived read-only."""
        return self.get_meta(_VERSION_ARCHIVED_META_KEY) == "1"

    def version_archived_info(self) -> dict[str, Any]:
        """Return per-version archive status, UTC timestamp, and sealed IR digest."""
        with self._read_conn() as conn:
            if conn is None:
                return {"archived": False, "archived_at": None, "ir_sha256": None}
            rows = conn.execute(
                "SELECT key, value FROM meta WHERE key IN (?, ?, ?)",
                (
                    _VERSION_ARCHIVED_META_KEY,
                    _VERSION_ARCHIVED_AT_META_KEY,
                    _VERSION_ARCHIVED_IR_META_KEY,
                ),
            ).fetchall()
        found = {str(k): str(v) for k, v in rows}
        archived = found.get(_VERSION_ARCHIVED_META_KEY) == "1"
        return {
            "archived": archived,
            "archived_at": found.get(_VERSION_ARCHIVED_AT_META_KEY) if archived else None,
            "ir_sha256": found.get(_VERSION_ARCHIVED_IR_META_KEY) if archived else None,
        }

    def mark_version_archived(
        self,
        ir_sha256: str,
        *,
        actor: str = "system",
        compiled_provenance: tuple[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Atomically mark this completed version archived (read-only) with provenance."""
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            raise ValueError("ir_sha256 must be a non-empty string.")
        target_sha = ir_sha256.strip()
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_VERSION_ARCHIVED_META_KEY, "1"),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_VERSION_ARCHIVED_AT_META_KEY, now),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_VERSION_ARCHIVED_IR_META_KEY, target_sha),
            )
            conn.execute("DELETE FROM pending_tx")
            self._insert_provenance(
                conn,
                event_type="version_archived",
                actor=actor,
                summary=f"Archived completed version {self._essay_id}",
                details={"ir_sha256": target_sha, "archived_at": now},
                created_at=now,
            )
            if compiled_provenance is not None:
                comp_summary, comp_details = compiled_provenance
                self._insert_provenance(
                    conn,
                    event_type="compiled",
                    actor="system",
                    summary=comp_summary,
                    details=comp_details,
                    created_at=now,
                )
        return {"archived": True, "archived_at": now, "ir_sha256": target_sha}

    def is_contract_reopen_required(self) -> bool:
        """Return True when a Stage 1 roll-forward requires re-confirming the contract."""
        return self.get_meta(_CONTRACT_REOPEN_REQUIRED_META_KEY) == "1"

    def is_drafting_reopen_required(self) -> bool:
        """Return True when a Stage 3 roll-forward requires revisiting drafting/writing sheet."""
        return self.get_meta(_DRAFTING_REOPEN_REQUIRED_META_KEY) == "1"

    def reset_for_roll_forward(
        self,
        child_sequence_id: str,
        *,
        target_stage: int,
        imported_manuscript: ManuscriptIR | None = None,
        parent_id: str,
        imported_docx_sha256: str | None = None,
        tutor_comments: Sequence[Mapping[str, Any]] | None = None,
        fresh_start: bool = False,
    ) -> dict[str, Any]:
        """Atomically reset a cloned child ``sequence.db`` for a roll-forward target stage (1-4)."""
        if not isinstance(child_sequence_id, str) or not child_sequence_id.strip():
            raise ValueError("child_sequence_id must be a non-empty string.")
        if not isinstance(fresh_start, bool):
            raise TypeError(f"fresh_start must be bool, got {type(fresh_start).__name__}")
        if isinstance(target_stage, bool) or target_stage not in (1, 2, 3, 4):
            raise ValueError(f"target_stage must be 1, 2, 3, or 4; got {target_stage!r}")
        if not isinstance(parent_id, str) or not parent_id.strip():
            raise ValueError("parent_id must be a non-empty string.")
        if imported_manuscript is not None and not isinstance(imported_manuscript, ManuscriptIR):
            raise TypeError(
                f"imported_manuscript must be ManuscriptIR or None, got {type(imported_manuscript).__name__}"
            )
        if fresh_start:
            if target_stage not in (1, 2):
                raise ValueError(f"fresh_start requires target_stage 1 or 2; got {target_stage!r}")
            if imported_manuscript is not None:
                raise ValueError("fresh_start cannot be combined with imported_manuscript.")

        child_id = child_sequence_id.strip()
        parent_clean = parent_id.strip()
        if child_id == parent_clean:
            raise ValueError("child_sequence_id must differ from parent_id.")
        protected_ids = [parent_clean]
        if self._essay_id != child_id and self._essay_id not in protected_ids:
            protected_ids.append(self._essay_id)
        for protected_id in protected_ids:
            if sequence_number(protected_id) is None:
                raise ValueError(
                    f"{protected_id!r} is not a canonical version ID (for example MOD101-1)."
                )
            protected_db = sequence_db_path(protected_id)
            try:
                targets_protected_db = self._db_path.resolve() == protected_db.resolve()
                if not targets_protected_db:
                    try:
                        targets_protected_db = os.path.samefile(self._db_path, protected_db)
                    except FileNotFoundError:
                        targets_protected_db = False
            except (OSError, RuntimeError) as exc:
                raise ValueError(
                    "Cannot reset parent sequence.db in place; clone into a new version first."
                ) from exc
            if targets_protected_db:
                raise ValueError(
                    "Cannot reset parent sequence.db in place; clone into a new version first."
                )
        if _PARTIAL_STAGING_DIR_RE.fullmatch(self._db_path.parent.name) is None:
            raise ValueError(
                "Cannot reset parent sequence.db in place; "
                "reset_for_roll_forward requires a .N.partial staging directory."
            )
        from_docx = imported_manuscript is not None
        normalized_comments = (
            _normalize_tutor_comments(tutor_comments) if tutor_comments is not None else []
        )
        now = _utc_now_iso()

        with self._write_tx(_allow_archived_reset=True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("sequence_id", child_id),
            )

            # Always clear completion, archive, approvals, verdicts, word-count acks, stale tutor comments, and pending previews.
            clear_keys = (
                _VERSION_ARCHIVED_META_KEY,
                _VERSION_ARCHIVED_AT_META_KEY,
                _VERSION_ARCHIVED_IR_META_KEY,
                _COMPILED_IR_META_KEY,
                _COMPILED_DELIVERABLES_META_KEY,
                _DRAFT_APPROVED_META_KEY,
                _WORD_COUNT_ACK_META_KEY,
                "word_count_acknowledged",
                _TUTOR_COMMENTS_META_KEY,
            )
            conn.executemany("DELETE FROM meta WHERE key = ?", [(k,) for k in clear_keys])
            conn.execute("DELETE FROM review_verdicts")
            conn.execute("DELETE FROM pending_tx")

            saved_ir_sha: str | None = None
            if fresh_start:
                # Fresh start preserves brief, voice profile, evidence catalog, and append-only provenance.
                if target_stage == 1:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        (_CONTRACT_REOPEN_REQUIRED_META_KEY, "1"),
                    )
                else:
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_CONTRACT_REOPEN_REQUIRED_META_KEY,)
                    )
                conn.executemany(
                    "DELETE FROM meta WHERE key = ?",
                    [
                        (_PLAN_APPROVED_META_KEY,),
                        (_DRAFTING_REOPEN_REQUIRED_META_KEY,),
                        (_WRITING_SHEET_STATUS_META_KEY,),
                    ],
                )
                conn.execute("DELETE FROM claim_graphs")
                conn.execute("DELETE FROM manuscript_revisions")
                self._insert_provenance(
                    conn,
                    event_type="rolled_forward",
                    actor="student",
                    summary=(
                        f"Started {child_id} fresh from {parent_clean} at Stage {target_stage} "
                        "(kept brief, voice, research, and provenance)"
                    ),
                    details={
                        "parent_id": parent_clean,
                        "child_sequence_id": child_id,
                        "target_stage": target_stage,
                        "fresh_start": True,
                        "from_docx": False,
                        "imported_docx_sha256": None,
                        "ir_sha256": None,
                    },
                    created_at=now,
                )
            else:
                # Stage-specific FSM reset rules.
                if target_stage == 1:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        (_CONTRACT_REOPEN_REQUIRED_META_KEY, "1"),
                    )
                    conn.execute("DELETE FROM meta WHERE key = ?", (_PLAN_APPROVED_META_KEY,))
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_DRAFTING_REOPEN_REQUIRED_META_KEY,)
                    )
                elif target_stage == 2:
                    conn.execute("DELETE FROM meta WHERE key = ?", (_PLAN_APPROVED_META_KEY,))
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_CONTRACT_REOPEN_REQUIRED_META_KEY,)
                    )
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_DRAFTING_REOPEN_REQUIRED_META_KEY,)
                    )
                elif target_stage == 3:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        (_DRAFTING_REOPEN_REQUIRED_META_KEY, "1"),
                    )
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_CONTRACT_REOPEN_REQUIRED_META_KEY,)
                    )
                else:  # target_stage == 4
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_CONTRACT_REOPEN_REQUIRED_META_KEY,)
                    )
                    conn.execute(
                        "DELETE FROM meta WHERE key = ?", (_DRAFTING_REOPEN_REQUIRED_META_KEY,)
                    )

                # Determine manuscript to store cleanly at revision 1 for the new version.
                source_ms = imported_manuscript
                if source_ms is None:
                    row = conn.execute(
                        """
                        SELECT payload_json FROM manuscript_revisions
                        ORDER BY revision DESC
                        LIMIT 1
                        """
                    ).fetchone()
                    if row is not None:
                        source_ms = ManuscriptIR.from_dict(json.loads(row[0]))

                conn.execute("DELETE FROM manuscript_revisions")
                if source_ms is not None:
                    fresh_ms = ManuscriptIR(
                        sequence_id=child_id,
                        revision=1,
                        contract_sha256=source_ms.contract_sha256,
                        evidence_sha256=source_ms.evidence_sha256,
                        title=source_ms.title,
                        sections=source_ms.sections,
                        rejected_source_ids=source_ms.rejected_source_ids,
                        seed_notes=source_ms.seed_notes,
                        student_revision_log=source_ms.student_revision_log,
                    )
                    conn.execute(
                        """
                        INSERT INTO manuscript_revisions (revision, ir_sha256, payload_json, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (fresh_ms.revision, fresh_ms.ir_sha256, fresh_ms.canonical_json(), now),
                    )
                    saved_ir_sha = fresh_ms.ir_sha256

                    if target_stage == 4:
                        ws_row = conn.execute(
                            "SELECT value FROM meta WHERE key = ?",
                            (_WRITING_SHEET_STATUS_META_KEY,),
                        ).fetchone()
                        ws_val = str(ws_row[0]) if ws_row is not None else ""
                        if ws_val not in {"imported", "skipped"} and not fresh_ms.seed_notes:
                            conn.execute(
                                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                                (_WRITING_SHEET_STATUS_META_KEY, "skipped"),
                            )

                if normalized_comments:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                        (_TUTOR_COMMENTS_META_KEY, canonical_json(normalized_comments)),
                    )
                    self._insert_provenance(
                        conn,
                        event_type="tutor_comments_imported",
                        actor="student",
                        summary=f"Imported {len(normalized_comments)} tutor comment(s)",
                        details={"comment_count": len(normalized_comments)},
                        created_at=now,
                    )

                actor = "student" if from_docx else "system"
                self._insert_provenance(
                    conn,
                    event_type="rolled_forward",
                    actor=actor,
                    summary=f"Created {child_id} from {parent_clean} at Stage {target_stage}",
                    details={
                        "parent_id": parent_clean,
                        "child_sequence_id": child_id,
                        "target_stage": target_stage,
                        "fresh_start": False,
                        "from_docx": from_docx,
                        "imported_docx_sha256": imported_docx_sha256,
                        "ir_sha256": saved_ir_sha,
                    },
                    created_at=now,
                )

        self._essay_id = child_id
        return {
            "child_sequence_id": child_id,
            "parent_id": parent_clean,
            "target_stage": target_stage,
            "fresh_start": fresh_start,
            "from_docx": from_docx,
            "imported_docx_sha256": imported_docx_sha256,
            "ir_sha256": saved_ir_sha,
        }

    def export_debug_snapshot(self) -> dict[str, Any]:
        """Return a pure JSON-serializable snapshot of all tables (unscrubbed; callers scrub)."""
        with self._read_conn() as conn:
            if conn is None:
                return {
                    "schema_version": SCHEMA_VERSION,
                    "sequence_id": self._essay_id,
                    "exists": False,
                    "meta": {},
                    "contract": None,
                    "stylometric_profile": None,
                    "evidence_catalog": None,
                    "claim_graph": None,
                    "manuscript_revisions": [],
                    "review_verdicts": [],
                    "pending_tx": [],
                    "provenance_events": [],
                    "gate_blocker_summary": _empty_gate_blocker_summary(),
                }

            meta_rows = conn.execute("SELECT key, value FROM meta ORDER BY key ASC").fetchall()
            meta = {str(k): str(v) for k, v in meta_rows}

            contract_row = conn.execute(
                "SELECT contract_sha256, payload_json, updated_at FROM contracts WHERE id = 1"
            ).fetchone()
            contract = (
                {
                    "contract_sha256": str(contract_row[0]),
                    "payload": json.loads(contract_row[1]),
                    "updated_at": str(contract_row[2]),
                }
                if contract_row is not None
                else None
            )

            profile_row = conn.execute(
                "SELECT payload_json, updated_at FROM stylometric_profiles WHERE id = 1"
            ).fetchone()
            stylometric_profile = (
                {
                    "payload": json.loads(profile_row[0]),
                    "updated_at": str(profile_row[1]),
                }
                if profile_row is not None
                else None
            )

            ev_row = conn.execute(
                "SELECT catalog_sha256, payload_json, updated_at FROM evidence_catalogs WHERE id = 1"
            ).fetchone()
            evidence_catalog = (
                {
                    "catalog_sha256": str(ev_row[0]),
                    "payload": json.loads(ev_row[1]),
                    "updated_at": str(ev_row[2]),
                }
                if ev_row is not None
                else None
            )

            cg_row = conn.execute(
                "SELECT payload_json, updated_at FROM claim_graphs WHERE id = 1"
            ).fetchone()
            claim_graph = (
                {
                    "payload": json.loads(cg_row[0]),
                    "updated_at": str(cg_row[1]),
                }
                if cg_row is not None
                else None
            )

            rev_rows = conn.execute(
                """
                SELECT revision, ir_sha256, payload_json, created_at
                FROM manuscript_revisions
                ORDER BY revision ASC
                """
            ).fetchall()
            manuscript_revisions = [
                {
                    "revision": int(rev),
                    "ir_sha256": str(sha),
                    "payload": json.loads(payload),
                    "created_at": str(ts),
                }
                for rev, sha, payload, ts in rev_rows
            ]

            verdict_rows = conn.execute(
                """
                SELECT id, ir_sha256, passed, payload_json, created_at
                FROM review_verdicts
                ORDER BY id ASC
                """
            ).fetchall()
            review_verdicts = [
                {
                    "id": int(vid),
                    "ir_sha256": str(sha),
                    "passed": bool(passed),
                    "payload": json.loads(payload),
                    "created_at": str(ts),
                }
                for vid, sha, passed, payload, ts in verdict_rows
            ]

            tx_rows = conn.execute(
                """
                SELECT tx_id, action, base_ir_sha256, payload_json, created_at
                FROM pending_tx
                ORDER BY created_at ASC, tx_id ASC
                """
            ).fetchall()
            pending_tx = [
                {
                    "tx_id": str(tx_id),
                    "action": str(act),
                    "base_ir_sha256": str(base_sha),
                    "payload": json.loads(payload),
                    "created_at": str(ts),
                }
                for tx_id, act, base_sha, payload, ts in tx_rows
            ]

            prov_rows = conn.execute(
                """
                SELECT id, event_type, actor, summary, details_json, created_at
                FROM provenance_events
                ORDER BY id ASC
                """
            ).fetchall()
            provenance_events = [
                {
                    "id": int(pid),
                    "event_type": str(ev_type),
                    "actor": str(actor),
                    "summary": str(summary),
                    "details": _safe_json_loads(details_json),
                    "created_at": str(ts),
                }
                for pid, ev_type, actor, summary, details_json, ts in prov_rows
            ]
            latest_revision = int(rev_rows[-1][0]) if rev_rows else None
            gate_blocker_summary = _summarize_gate_blocker_rows(
                [
                    details_json
                    for _pid, ev_type, _actor, _summary, details_json, _ts in prov_rows
                    if str(ev_type) == "gate_blockers"
                ],
                latest_revision=latest_revision,
            )

            return {
                "schema_version": SCHEMA_VERSION,
                "sequence_id": self._essay_id,
                "exists": True,
                "meta": meta,
                "contract": contract,
                "stylometric_profile": stylometric_profile,
                "evidence_catalog": evidence_catalog,
                "claim_graph": claim_graph,
                "manuscript_revisions": manuscript_revisions,
                "review_verdicts": review_verdicts,
                "pending_tx": pending_tx,
                "provenance_events": provenance_events,
                "gate_blocker_summary": gate_blocker_summary,
            }
