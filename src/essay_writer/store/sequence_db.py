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
  with URI ``?mode=ro`` plus ``PRAGMA query_only = ON`` so the isolated reviewer
  seat physically cannot mutate the database at the SQLite level.
"""

from __future__ import annotations

import json
import sqlite3
import stat
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.domain.ir import (
    SCHEMA_VERSION,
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
    is_valid_source_id,
)
from essay_writer.domain.manuscript_codec import pack_to_manuscript
from essay_writer.research.saved_sources import read_sources_entries
from essay_writer.word.saved_draft import load_draft_json
from essay_writer.workspace.durable import file_lock, refuse_repo_write, replace_bytes
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import read_folder_state

SEQUENCE_DB_NAME: Final[str] = "sequence.db"
WritingSheetStatus = Literal["pending", "imported", "skipped"]
_VALID_WRITING_SHEET_STATUSES: Final[frozenset[str]] = frozenset({"pending", "imported", "skipped"})
_PLAN_APPROVED_META_KEY: Final[str] = "plan_approved_sha256"
_WRITING_SHEET_STATUS_META_KEY: Final[str] = "writing_sheet_status"
_DRAFT_APPROVED_META_KEY: Final[str] = "draft_approved_ir_sha256"
_SEQUENCE_LOCK_NAME: Final[str] = ".sequence.db.lock"
_SQLITE_HEADER_MAGIC: Final[bytes] = b"SQLite format 3\x00"
_SQLITE_MIN_BYTES: Final[int] = 100
_SYSTEM_ROOT_SYMLINKS: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})


def is_sqlite_database_bytes(data: bytes | bytearray) -> bool:
    """Return True when ``data`` carries a valid SQLite 3 database file header."""
    return len(data) >= _SQLITE_MIN_BYTES and bytes(data[:16]) == _SQLITE_HEADER_MAGIC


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


def _is_macos_system_root_symlink(path: Path) -> bool:
    return path.parent == Path("/") and path.name in _SYSTEM_ROOT_SYMLINKS


def _refuse_symlinks_on_db_path(target: Path) -> None:
    """Reject symlinks on ``target`` itself or anywhere in its parent chain."""
    if target.is_symlink():
        raise OSError(f"{target.name} cannot be a symlink.")
    current = target.parent
    while True:
        if current.is_symlink() and not _is_macos_system_root_symlink(current):
            raise OSError(f"{target.name} cannot live under a symlink ({current.name}).")
        if current.parent == current:
            break
        current = current.parent


def _validate_db_path(target: Path, *, write: bool) -> None:
    _refuse_symlinks_on_db_path(target)
    if write:
        refuse_repo_write(target)
    if target.exists():
        st = target.lstat()
        if stat.S_ISLNK(st.st_mode):
            raise OSError(f"{target.name} cannot be a symlink.")
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{target.name} must be a regular file.")


def _configure_write_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")


def _configure_readonly_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")


def _readonly_sqlite_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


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

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        self._require_writable()
        _validate_db_path(self._db_path, write=True)
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            conn = sqlite3.connect(str(self._db_path), timeout=5.0, isolation_level=None)
            try:
                _configure_write_pragmas(conn)
                conn.execute("BEGIN IMMEDIATE")
                try:
                    self._ensure_schema(conn)
                    yield conn
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
            finally:
                conn.close()

    @contextmanager
    def _read_conn(self) -> Iterator[sqlite3.Connection | None]:
        _validate_db_path(self._db_path, write=False)
        if not self._db_path.is_file():
            yield None
            return
        conn = sqlite3.connect(
            _readonly_sqlite_uri(self._db_path),
            uri=True,
            timeout=5.0,
            isolation_level=None,
        )
        try:
            _configure_readonly_pragmas(conn)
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
            conn = sqlite3.connect(
                _readonly_sqlite_uri(self._db_path),
                uri=True,
                timeout=5.0,
                isolation_level=None,
            )
            try:
                _configure_readonly_pragmas(conn)
                yield conn
            finally:
                conn.close()
            return

        _validate_db_path(self._db_path, write=True)
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            conn = sqlite3.connect(str(self._db_path), timeout=5.0, isolation_level=None)
            try:
                _configure_write_pragmas(conn)
                yield conn
            finally:
                conn.close()

    def initialize(self) -> None:
        """Create ``sequence.db`` and schema if not yet initialized."""
        with self._write_tx():
            pass

    def read_db_bytes(self) -> bytes | None:
        """Return consistent raw bytes of ``sequence.db`` for backup snapshots, or None."""
        _validate_db_path(self._db_path, write=False)
        if not self._db_path.is_file():
            return None
        if self._read_only:
            data = self._db_path.read_bytes()
            return data if is_sqlite_database_bytes(data) else None
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=False)
            if not self._db_path.is_file():
                return None
            data = self._db_path.read_bytes()
            return data if is_sqlite_database_bytes(data) else None

    def restore_db_bytes(self, data: bytes | bytearray) -> None:
        """Atomically restore ``sequence.db`` bytes under the sequence lock."""
        self._require_writable()
        raw = bytes(data)
        if not is_sqlite_database_bytes(raw):
            raise ValueError("Backup sequence.db bytes do not have a valid SQLite header.")
        _validate_db_path(self._db_path, write=True)
        with file_lock(self._lock_path):
            _validate_db_path(self._db_path, write=True)
            replace_bytes(self._db_path, raw)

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

    def save_writing_sheet_import(
        self,
        profile: StylometricProfile,
        manuscript: ManuscriptIR,
        *,
        actor: str = "student",
        summary: str = "",
    ) -> ManuscriptIR:
        """Atomically persist calibrated voice profile, Writing Sheet seed notes, and provenance."""
        if not isinstance(profile, StylometricProfile):
            raise TypeError(f"profile must be StylometricProfile, got {type(profile).__name__}")
        if not isinstance(manuscript, ManuscriptIR):
            raise TypeError(f"manuscript must be ManuscriptIR, got {type(manuscript).__name__}")
        now = _utc_now_iso()
        profile_json = profile.canonical_json()
        with self._write_tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO stylometric_profiles (id, payload_json, updated_at)
                VALUES (1, ?, ?)
                """,
                (profile_json, now),
            )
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
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_WRITING_SHEET_STATUS_META_KEY, "imported"),
            )
            self._insert_provenance(
                conn,
                event_type="writing_sheet_imported",
                actor=actor,
                summary=summary or f"Imported {len(saved.seed_notes)} Micro Writing Sheet note(s)",
                details={
                    "revision": saved.revision,
                    "ir_sha256": saved.ir_sha256,
                    "seed_note_count": len(saved.seed_notes),
                    "profile_mode": profile.mode,
                },
                created_at=now,
            )
        return saved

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

    def list_manuscript_revisions(self) -> list[tuple[int, str, str]]:
        with self._read_conn() as conn:
            if conn is None:
                return []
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

    def load_passing_verdict_for(self, ir_sha256: str) -> ReviewVerdict | None:
        if not isinstance(ir_sha256, str) or not ir_sha256.strip():
            return None
        with self._read_conn() as conn:
            if conn is None:
                return None
            row = conn.execute(
                """
                SELECT payload_json FROM review_verdicts
                WHERE ir_sha256 = ? AND passed = 1
                ORDER BY id DESC
                LIMIT 1
                """,
                (ir_sha256,),
            ).fetchone()
            if row is None:
                return None
            return ReviewVerdict.from_dict(json.loads(row[0]))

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
        target_sha = ir_sha256.strip() if isinstance(ir_sha256, str) and ir_sha256.strip() else ""
        if not target_sha:
            latest = self.load_latest_manuscript()
            if latest is None:
                raise ValueError(
                    "Cannot acknowledge word count before a manuscript draft is saved."
                )
            target_sha = latest.ir_sha256
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("word_count_acknowledged_ir_sha256", target_sha),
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
        stored = self.get_meta("word_count_acknowledged_ir_sha256")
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
        contract = self.load_contract()
        claim_graph = self.load_claim_graph()
        if contract is None or claim_graph is None:
            raise ValueError(
                "Save both your assignment summary and section argument plan before approving the plan."
            )
        plan_sha = _compute_plan_sha256(contract, claim_graph)
        now = _utc_now_iso()
        with self._write_tx() as conn:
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
        latest = self.load_latest_manuscript()
        if latest is None:
            raise ValueError(
                "No saved draft exists yet. Draft and review your sections before approving for Word export."
            )
        target_sha = (
            ir_sha256.strip()
            if isinstance(ir_sha256, str) and ir_sha256.strip()
            else latest.ir_sha256
        )
        if target_sha != latest.ir_sha256:
            raise ValueError(
                "Your draft changed since you checked it. Review the latest draft before approving."
            )
        now = _utc_now_iso()
        with self._write_tx() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (_DRAFT_APPROVED_META_KEY, target_sha),
            )
            self._insert_provenance(
                conn,
                event_type="draft_approved_for_compile",
                actor=actor,
                summary=summary or "Student approved the reviewed draft for final Word export",
                details={"ir_sha256": target_sha, "revision": latest.revision},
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
                    "details": json.loads(details_json),
                    "created_at": str(ts),
                }
                for pid, ev_type, actor, summary, details_json, ts in prov_rows
            ]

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
            }


def _extract_legacy_authors(entry: Mapping[str, Any]) -> tuple[str, ...]:
    authors: list[str] = []
    raw_authors = entry.get("authors")
    if isinstance(raw_authors, Sequence) and not isinstance(raw_authors, (str, bytes)):
        for item in raw_authors:
            if isinstance(item, str) and item.strip():
                authors.append(item.strip())
            elif isinstance(item, Mapping):
                family = str(item.get("family") or "").strip()
                given = str(item.get("given") or "").strip()
                org = str(item.get("organisation") or item.get("organization") or "").strip()
                if family and given:
                    authors.append(f"{family}, {given}")
                elif family:
                    authors.append(family)
                elif org:
                    authors.append(org)
    if not authors:
        raw_author = entry.get("author")
        if isinstance(raw_author, str) and raw_author.strip():
            authors.append(raw_author.strip())
    return tuple(authors)


def _legacy_entries_to_catalog(entries: Sequence[Mapping[str, Any]]) -> EvidenceCatalog | None:
    records: list[EvidenceRecord] = []
    seen_ids: set[str] = set()
    next_auto = 1

    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        raw_sid = entry.get("short_id") or entry.get("source_id") or entry.get("id")
        sid = str(raw_sid).strip() if isinstance(raw_sid, str) else ""
        if not is_valid_source_id(sid):
            while f"S{next_auto}" in seen_ids:
                next_auto += 1
            sid = f"S{next_auto}"
            next_auto += 1
        if sid in seen_ids:
            continue
        seen_ids.add(sid)

        raw_title = entry.get("title")
        locator = str(entry.get("locator") or "").strip()
        title = (
            raw_title.strip()
            if isinstance(raw_title, str) and raw_title.strip()
            else (locator or sid)
        )
        raw_year = entry.get("year")
        year = (
            str(raw_year).strip()
            if isinstance(raw_year, (str, int)) and not isinstance(raw_year, bool)
            else ""
        )
        raw_doi = entry.get("doi")
        doi = raw_doi.strip() if isinstance(raw_doi, str) and raw_doi.strip() else None

        raw_pages = entry.get("printed_pages")
        printed_pages: list[str] = []
        if isinstance(raw_pages, Sequence) and not isinstance(raw_pages, (str, bytes)):
            for p in raw_pages:
                p_text = str(p).strip()
                if p_text:
                    printed_pages.append(p_text)

        retracted = bool(entry.get("retracted", False))
        records.append(
            EvidenceRecord(
                source_id=sid,
                title=title,
                authors=_extract_legacy_authors(entry),
                year=year,
                doi=doi,
                locator=locator,
                printed_pages=tuple(printed_pages),
                retracted=retracted,
            )
        )

    if not records:
        return None
    return EvidenceCatalog(records=tuple(records))


def migrate_legacy_sequence(
    essay_id: str,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Non-destructively import legacy sequence state/draft/sources into ``sequence.db``.

    Safe to call repeatedly (idempotent) and safe when only a subset of legacy files exist.
    """
    store = SequenceStore(essay_id, db_path=db_path)
    if store.exists() and store.get_meta("legacy_migrated_at") is not None:
        return {
            "migrated": False,
            "already_migrated": True,
            "imported_sources": 0,
            "imported_manuscript": False,
            "imported_verdicts": 0,
        }

    folder = store.db_path.parent if db_path is not None else work_dir(essay_id)
    legacy_state = read_folder_state(folder) or {}
    legacy_draft = load_draft_json(folder=folder)
    legacy_sources = read_sources_entries(folder)

    imported_sources = 0
    evidence_sha = ""
    if legacy_sources and store.load_evidence() is None:
        catalog = _legacy_entries_to_catalog(legacy_sources)
        if catalog is not None:
            evidence_sha = store.save_evidence(
                catalog,
                actor="system",
                summary="Imported legacy sources into sequence.db",
            )
            imported_sources = len(catalog.records)
    elif store.exists():
        existing_ev = store.load_evidence()
        if existing_ev is not None:
            evidence_sha = existing_ev.catalog_sha256

    pack_candidate: Mapping[str, Any] | None = None
    saved_pack = legacy_state.get("saved_pack")
    if isinstance(saved_pack, Mapping) and isinstance(saved_pack.get("sections"), Sequence):
        pack_candidate = saved_pack
    elif isinstance(legacy_draft, Mapping) and isinstance(legacy_draft.get("sections"), Sequence):
        pack_candidate = legacy_draft

    imported_manuscript = False
    saved_ir: ManuscriptIR | None = store.load_latest_manuscript() if store.exists() else None
    if pack_candidate is not None and saved_ir is None:
        try:
            ir = pack_to_manuscript(
                essay_id,
                pack_candidate,
                evidence_sha256=evidence_sha,
                revision=1,
            )
            saved_ir = store.save_manuscript(
                ir,
                actor="system",
                summary="Imported legacy draft into sequence.db",
            )
            imported_manuscript = True
        except (TypeError, ValueError):
            saved_ir = None

    imported_verdicts = 0
    eqr = legacy_state.get("eqr")
    if (
        isinstance(eqr, Mapping)
        and saved_ir is not None
        and store.load_latest_review_verdict() is None
    ):
        for stage_key in ("6", "9"):
            entry = eqr.get(stage_key)
            if not isinstance(entry, Mapping):
                continue
            raw_verdict = str(entry.get("verdict") or "").strip().upper()
            if raw_verdict not in {"PASS", "FAIL"}:
                continue
            created = str(entry.get("recorded_at") or entry.get("confirmed_at") or _utc_now_iso())
            rv = ReviewVerdict(
                ir_sha256=saved_ir.ir_sha256,
                passed=(raw_verdict == "PASS"),
                rubric_rows=(),
                craft_findings=(),
                revision_tickets=(),
                reviewer_seat="reviewer",
                created_at=created,
            )
            store.save_review_verdict(
                rv,
                actor="system",
                summary=f"Imported legacy Stage {stage_key} review verdict ({raw_verdict})",
            )
            imported_verdicts += 1

    did_import = bool(imported_sources or imported_manuscript or imported_verdicts)
    if did_import or legacy_state or legacy_draft is not None or legacy_sources:
        store.set_meta("legacy_migrated_at", _utc_now_iso())
        store.append_provenance(
            "legacy_migrated",
            actor="system",
            summary="Completed non-destructive legacy sequence migration",
            details={
                "imported_sources": imported_sources,
                "imported_manuscript": imported_manuscript,
                "imported_verdicts": imported_verdicts,
            },
        )

    return {
        "migrated": did_import,
        "already_migrated": False,
        "imported_sources": imported_sources,
        "imported_manuscript": imported_manuscript,
        "imported_verdicts": imported_verdicts,
    }
