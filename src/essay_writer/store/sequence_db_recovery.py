"""SQLite validation, hot-journal recovery, sidecar cleanup, and consistent snapshots.

Callers pass the ``sqlite3`` module from ``store.sequence_db`` so ``store/sequence_db.py``
remains the sole owner of ``sqlite3`` imports in the package.
"""

from __future__ import annotations

import errno
import json
import stat
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

from essay_writer.domain.ir import ManuscriptIR
from essay_writer.store.sequence_db_schema import (
    ALLOWED_INDEXES as ALLOWED_INDEXES,
)
from essay_writer.store.sequence_db_schema import (
    ALLOWED_TABLES as ALLOWED_TABLES,
)
from essay_writer.store.sequence_db_schema import (
    SQLITE_USER_OBJECTS_SQL as SQLITE_USER_OBJECTS_SQL,
)
from essay_writer.store.sequence_db_schema import (
    is_allowed_internal_index,
    is_valid_table_ddl,
)
from essay_writer.store.sequence_db_schema import (
    validate_sqlite_schema as validate_sqlite_schema,
)
from essay_writer.workspace.durable import (
    is_allowed_os_link,
    is_link,
    refuse_repo_write,
    replace_bytes,
)

SEQUENCE_DB_NAME: Final[str] = "sequence.db"
SQLITE_HEADER_MAGIC: Final[bytes] = b"SQLite format 3\x00"
SQLITE_MIN_BYTES: Final[int] = 100
SQLITE_SIDECAR_SUFFIXES: Final[tuple[str, ...]] = ("-journal", "-wal", "-shm")
_READONLY_SIDECAR_RACE_ATTEMPTS: Final[int] = 5


class _SidecarVanishedError(FileNotFoundError):
    pass


def is_sqlite_database_bytes(data: bytes | bytearray) -> bool:
    """Return True when ``data`` carries a valid SQLite 3 database file header."""
    return len(data) >= SQLITE_MIN_BYTES and bytes(data[:16]) == SQLITE_HEADER_MAGIC


def is_wal_mode_sqlite_bytes(data: bytes | bytearray) -> bool:
    """Return True when SQLite header format bytes 18-19 declare WAL mode."""
    return len(data) >= 20 and (data[18] == 2 or data[19] == 2)


def refuse_symlinks_on_db_path(target: Path) -> None:
    """Reject symlinks and junctions on ``target`` itself or anywhere in its parent chain."""
    if is_link(target):
        raise OSError(f"{target.name} cannot be a symlink.")
    starts = (target.parent, Path.cwd()) if not target.is_absolute() else (target.parent,)
    for start in starts:
        current = start
        while True:
            if is_link(current) and not is_allowed_os_link(current):
                raise OSError(f"{target.name} cannot live under a symlink ({current.name}).")
            if current.parent == current:
                break
            current = current.parent


def validate_db_path(target: Path, *, write: bool) -> None:
    raw_text = str(target)
    if "\x00" in raw_text or "\n" in raw_text or "\r" in raw_text:
        raise ValueError("Database path contains invalid characters.")
    if raw_text.startswith("~"):
        raise ValueError("Database path cannot use a relative tilde prefix.")
    if ".." in target.parts:
        raise ValueError("Database path cannot contain parent-directory traversal.")
    refuse_symlinks_on_db_path(target)
    if write:
        refuse_repo_write(target)
    if target.exists():
        st = target.lstat()
        if stat.S_ISLNK(st.st_mode):
            raise OSError(f"{target.name} cannot be a symlink.")
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{target.name} must be a regular file.")


def readonly_sqlite_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def validate_sqlite_integrity(conn: Any, *, db_error_cls: type[Exception]) -> None:
    """Run ``PRAGMA quick_check`` and raise on any page or B-tree corruption."""
    rows = conn.execute("PRAGMA quick_check").fetchall()
    if rows != [("ok",)]:
        raise db_error_cls(f"SQLite integrity check failed: {rows[:3]!r}")


def validate_sqlite_bytes(
    raw: bytes,
    *,
    sqlite_mod: Any,
    configure_readonly: Callable[[Any], None],
    allow_droppable: bool = False,
) -> None:
    """Validate SQLite bytes: header, non-WAL mode, schema allowlist, and ``PRAGMA quick_check``."""
    if not is_sqlite_database_bytes(raw):
        raise ValueError("SQLite database bytes do not have a valid SQLite header.")
    if is_wal_mode_sqlite_bytes(raw):
        raise ValueError("SQLite database bytes use WAL mode instead of DELETE journal mode.")
    if len(raw) < 512:
        raise ValueError("SQLite database bytes are truncated.")
    with tempfile.TemporaryDirectory(prefix=".seq-validate-") as tmp_dir:
        tmp_db = Path(tmp_dir) / "validate.db"
        replace_bytes(tmp_db, raw)
        conn = sqlite_mod.connect(
            readonly_sqlite_uri(tmp_db), uri=True, timeout=5.0, isolation_level=None
        )
        try:
            configure_readonly(conn)
            validate_sqlite_schema(
                conn, db_error_cls=sqlite_mod.DatabaseError, allow_droppable=allow_droppable
            )
            validate_sqlite_integrity(conn, db_error_cls=sqlite_mod.DatabaseError)
        finally:
            conn.close()


def sidecar_paths(db_path: Path) -> tuple[Path, ...]:
    return tuple(db_path.with_name(f"{db_path.name}{suffix}") for suffix in SQLITE_SIDECAR_SUFFIXES)


def _sidecar_present(sidecar: Path) -> bool:
    try:
        return sidecar.exists() or is_link(sidecar)
    except FileNotFoundError:
        return False


def has_sqlite_sidecars(db_path: Path) -> bool:
    return any(_sidecar_present(sidecar) for sidecar in sidecar_paths(db_path))


def refuse_symlink_sidecars(db_path: Path) -> None:
    for sidecar in sidecar_paths(db_path):
        try:
            if is_link(sidecar):
                raise OSError(f"{sidecar.name} cannot be a symlink.")
            st = sidecar.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode):
            raise OSError(f"{sidecar.name} cannot be a symlink.")
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{sidecar.name} must be a regular file.")


def unlink_sqlite_sidecars(db_path: Path) -> None:
    """Refuse symlink sidecars and remove any stale ``-journal``, ``-wal``, or ``-shm`` files."""
    refuse_symlink_sidecars(db_path)
    for sidecar in sidecar_paths(db_path):
        sidecar.unlink(missing_ok=True)


def _cleanup_lingering_sidecars(db_path: Path) -> None:
    refuse_symlink_sidecars(db_path)
    journal_path, wal_path, shm_path = sidecar_paths(db_path)
    for sidecar, zero_only in ((journal_path, True), (wal_path, True), (shm_path, False)):
        if not zero_only and _sidecar_present(wal_path):
            continue
        try:
            if is_link(sidecar):
                raise OSError(f"{sidecar.name} cannot be a symlink.")
            st = sidecar.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(st.st_mode) and (not zero_only or st.st_size == 0):
            sidecar.unlink(missing_ok=True)


def recover_hot_journal(
    db_path: Path,
    *,
    sqlite_mod: Any,
    configure_write: Callable[[Any], None],
) -> None:
    """Replay any hot rollback journal or WAL sidecar under DELETE mode so zero sidecars linger."""
    if not db_path.is_file() or not has_sqlite_sidecars(db_path):
        return
    refuse_symlink_sidecars(db_path)
    delete_mode = False
    conn = sqlite_mod.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        configure_write(conn)
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
        mode_row = conn.execute("PRAGMA journal_mode").fetchone()
        delete_mode = mode_row is not None and str(mode_row[0]).casefold() == "delete"
    finally:
        conn.close()
    if delete_mode and has_sqlite_sidecars(db_path):
        _cleanup_lingering_sidecars(db_path)


def _copy_db_and_sidecars_to_temp(db_path: Path, tmp_dir: Path) -> Path:
    refuse_symlink_sidecars(db_path)
    present = {s for s in sidecar_paths(db_path) if _sidecar_present(s)}
    tmp_db = tmp_dir / db_path.name
    replace_bytes(tmp_db, db_path.read_bytes())
    for sidecar in sidecar_paths(db_path):
        reading = False
        try:
            if is_link(sidecar):
                raise OSError(f"{sidecar.name} cannot be a symlink.")
            if not sidecar.is_file():
                raise FileNotFoundError(errno.ENOENT, sidecar.name, str(sidecar))
            reading = True
            data = sidecar.read_bytes()
        except FileNotFoundError as exc:
            if reading or sidecar in present:
                raise _SidecarVanishedError(errno.ENOENT, sidecar.name, str(sidecar)) from exc
            continue
        replace_bytes(tmp_dir / sidecar.name, data)
    return tmp_db


def _connect_readonly_validated(
    db_path: Path, *, sqlite_mod: Any, configure_readonly: Callable[[Any], None]
) -> Any:
    conn = sqlite_mod.connect(
        readonly_sqlite_uri(db_path), uri=True, timeout=5.0, isolation_level=None
    )
    try:
        configure_readonly(conn)
        validate_sqlite_schema(conn, db_error_cls=sqlite_mod.DatabaseError)
    except BaseException:
        conn.close()
        raise
    return conn


def _is_transient_sidecar_race(
    exc: BaseException, sqlite_mod: Any, present_sidecars: Sequence[Path]
) -> bool:
    return isinstance(exc, _SidecarVanishedError) or (
        isinstance(exc, (sqlite_mod.OperationalError, sqlite_mod.DatabaseError))
        and any(not s.exists() for s in present_sidecars)
    )


@contextmanager
def open_readonly_recovered_connection(
    db_path: Path,
    *,
    sqlite_mod: Any,
    configure_readonly: Callable[[Any], None],
    configure_write: Callable[[Any], None],
) -> Iterator[Any]:
    """Open ``db_path`` read-only, recovering a hot journal in a temp copy without mutating disk."""
    conn: Any = None
    tmp_ctx: tempfile.TemporaryDirectory[str] | None = None
    for attempt in range(_READONLY_SIDECAR_RACE_ATTEMPTS):
        is_last = attempt + 1 >= _READONLY_SIDECAR_RACE_ATTEMPTS
        if not has_sqlite_sidecars(db_path):
            conn = _connect_readonly_validated(
                db_path, sqlite_mod=sqlite_mod, configure_readonly=configure_readonly
            )
            break
        present_sidecars = tuple(s for s in sidecar_paths(db_path) if _sidecar_present(s))
        tmp_ctx = tempfile.TemporaryDirectory(prefix=".seq-ro-")
        try:
            tmp_db = _copy_db_and_sidecars_to_temp(db_path, Path(tmp_ctx.name))
            if not has_sqlite_sidecars(tmp_db) and not is_last:
                raise _SidecarVanishedError(errno.ENOENT, db_path.name, str(db_path))
            recover_hot_journal(tmp_db, sqlite_mod=sqlite_mod, configure_write=configure_write)
            conn = _connect_readonly_validated(
                tmp_db, sqlite_mod=sqlite_mod, configure_readonly=configure_readonly
            )
            break
        except BaseException as exc:
            tmp_ctx.cleanup()
            tmp_ctx = None
            if is_last or not _is_transient_sidecar_race(exc, sqlite_mod, present_sidecars):
                raise

    try:
        yield conn
    finally:
        try:
            conn.close()
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()


def read_meta_value_readonly_safe(
    db_path: Path,
    key: str,
    *,
    sqlite_mod: Any,
    configure_readonly: Callable[[Any], None],
    configure_write: Callable[[Any], None],
) -> str | None:
    """Read one ``meta`` key without mutating ``db_path``, recovering a hot journal in temp if needed."""
    if not db_path.is_file():
        return None
    with open_readonly_recovered_connection(
        db_path,
        sqlite_mod=sqlite_mod,
        configure_readonly=configure_readonly,
        configure_write=configure_write,
    ) as conn:
        has_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if has_meta is None:
            return None
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row is not None else None


def snapshot_consistent_db_bytes(
    db_path: Path,
    *,
    read_only: bool,
    sqlite_mod: Any,
    configure_readonly: Callable[[Any], None],
    configure_write: Callable[[Any], None],
) -> bytes | None:
    """Return consistent DELETE-mode committed SQLite bytes via online backup, or ``None`` if corrupt."""
    if not db_path.is_file():
        return None
    refuse_symlink_sidecars(db_path)
    try:
        with db_path.open("rb") as fh:
            if not is_sqlite_database_bytes(fh.read(SQLITE_MIN_BYTES)):
                return None
    except OSError:
        return None

    attempts = _READONLY_SIDECAR_RACE_ATTEMPTS if read_only else 1
    for attempt in range(attempts):
        is_last = attempt + 1 >= attempts
        present_sidecars = (
            tuple(s for s in sidecar_paths(db_path) if _sidecar_present(s)) if read_only else ()
        )
        try:
            with tempfile.TemporaryDirectory(prefix=".seq-snap-") as tmp_dir:
                tmp_root = Path(tmp_dir)
                src_path = db_path
                if has_sqlite_sidecars(db_path):
                    if read_only:
                        src_path = _copy_db_and_sidecars_to_temp(db_path, tmp_root)
                        if not has_sqlite_sidecars(src_path) and not is_last:
                            raise _SidecarVanishedError(errno.ENOENT, db_path.name, str(db_path))
                    recover_hot_journal(
                        src_path, sqlite_mod=sqlite_mod, configure_write=configure_write
                    )
                dst_path = tmp_root / "snapshot.db"
                src_conn: Any = None
                dst_conn: Any = None
                try:
                    src_conn = _connect_readonly_validated(
                        src_path, sqlite_mod=sqlite_mod, configure_readonly=configure_readonly
                    )
                    validate_sqlite_integrity(src_conn, db_error_cls=sqlite_mod.DatabaseError)
                    dst_conn = sqlite_mod.connect(str(dst_path), timeout=5.0, isolation_level=None)
                    configure_write(dst_conn)
                    src_conn.backup(dst_conn)
                    dst_conn.execute("PRAGMA journal_mode = DELETE")
                finally:
                    for conn in (dst_conn, src_conn):
                        if conn is not None:
                            conn.close()
                try:
                    raw = dst_path.read_bytes()
                except OSError:
                    return None
                if is_sqlite_database_bytes(raw) and not is_wal_mode_sqlite_bytes(raw):
                    return raw
                return None
        except _SidecarVanishedError:
            if is_last:
                raise
        except sqlite_mod.Error as exc:
            is_race = read_only and not is_last
            if not (is_race and _is_transient_sidecar_race(exc, sqlite_mod, present_sidecars)):
                return None
    return None


def sanitize_imported_db_conn(
    db_path: Path,
    target_essay_id: str,
    *,
    remapped: bool,
    forged_meta_keys: Sequence[str],
    sqlite_mod: Any,
    configure_write: Callable[[Any], None],
) -> None:
    """Drop triggers/views and clear forged verdicts, approvals, and pending_tx from imported DB."""
    if is_link(db_path) or not db_path.is_file():
        return
    conn = sqlite_mod.connect(str(db_path), timeout=5.0, isolation_level=None)
    try:
        configure_write(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            rows = conn.execute(SQLITE_USER_OBJECTS_SQL).fetchall()
            existing_tables: set[str] = set()
            for obj_type, obj_name, obj_tbl, obj_sql in rows:
                kind = str(obj_type or "").casefold()
                name = str(obj_name or "")
                tbl_name = str(obj_tbl or "")
                escaped = name.replace('"', '""')
                if kind == "trigger":
                    conn.execute(f'DROP TRIGGER IF EXISTS "{escaped}"')
                elif kind == "view":
                    conn.execute(f'DROP VIEW IF EXISTS "{escaped}"')
                elif kind == "table":
                    allowed_name = name == "sqlite_sequence" or name in ALLOWED_TABLES
                    if not allowed_name or not is_valid_table_ddl(obj_sql):
                        raise ValueError(
                            f"Imported sequence.db contains unexpected table {name!r}."
                        )
                    if name in ALLOWED_TABLES:
                        existing_tables.add(name)
                elif kind == "index":
                    if name not in ALLOWED_INDEXES and not is_allowed_internal_index(
                        name, tbl_name, obj_sql
                    ):
                        conn.execute(f'DROP INDEX IF EXISTS "{escaped}"')
                else:
                    raise ValueError(f"Imported sequence.db contains unexpected object {kind!r}.")

            if "review_verdicts" in existing_tables:
                conn.execute("DELETE FROM review_verdicts")
            if "pending_tx" in existing_tables:
                conn.execute("DELETE FROM pending_tx")
            if "meta" in existing_tables:
                conn.executemany(
                    "DELETE FROM meta WHERE key = ?",
                    [(k,) for k in forged_meta_keys],
                )
                conn.execute(r"DELETE FROM meta WHERE key LIKE 'plan\_approved\_%' ESCAPE '\'")
                if remapped:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta (key, value) VALUES ('sequence_id', ?)",
                        (target_essay_id,),
                    )
            if remapped and "manuscript_revisions" in existing_tables:
                ms_rows = conn.execute(
                    "SELECT revision, payload_json FROM manuscript_revisions ORDER BY revision ASC"
                ).fetchall()
                for rev_num, payload_text in ms_rows:
                    try:
                        parsed = json.loads(payload_text)
                        if not isinstance(parsed, dict):
                            continue
                        ms = ManuscriptIR.from_dict(parsed)
                    except (TypeError, KeyError, ValueError) as exc:
                        raise ValueError(
                            "Imported sequence.db contains malformed manuscript data."
                        ) from exc
                    rewritten = ManuscriptIR(
                        sequence_id=target_essay_id,
                        revision=ms.revision,
                        contract_sha256=ms.contract_sha256,
                        evidence_sha256=ms.evidence_sha256,
                        title=ms.title,
                        sections=ms.sections,
                        rejected_source_ids=ms.rejected_source_ids,
                        seed_notes=ms.seed_notes,
                        student_revision_log=ms.student_revision_log,
                    )
                    conn.execute(
                        "UPDATE manuscript_revisions SET ir_sha256 = ?, payload_json = ? "
                        "WHERE revision = ?",
                        (rewritten.ir_sha256, rewritten.canonical_json(), rev_num),
                    )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    except sqlite_mod.Error as exc:
        raise ValueError("Imported sequence.db is invalid or damaged.") from exc
    finally:
        conn.close()
