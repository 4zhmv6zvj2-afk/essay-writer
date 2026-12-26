"""SQLite schema allowlist, DDL normalization, deliverable path confinement, and bounded hashing."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from essay_writer.workspace.lexical_guards import (
    has_control_chars,
    has_hidden_segment,
    has_parent_traversal,
)
from essay_writer.workspace.paths import validate_windows_safe_segment
from essay_writer.workspace.system_paths import is_windows_drive_prefix

MAX_DELIVERABLE_BYTES: Final[int] = 200 * 1024 * 1024
_HASH_CHUNK_BYTES: Final[int] = 65_536

ALLOWED_TABLES: Final[frozenset[str]] = frozenset(
    {
        "meta",
        "contracts",
        "stylometric_profiles",
        "evidence_catalogs",
        "claim_graphs",
        "manuscript_revisions",
        "review_verdicts",
        "pending_tx",
        "provenance_events",
    }
)
ALLOWED_INDEXES: Final[frozenset[str]] = frozenset({"idx_review_verdicts_ir_passed"})
SQLITE_USER_OBJECTS_SQL: Final[str] = "SELECT type, name, tbl_name, sql FROM sqlite_master"

_SQL_LEX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?P<quoted>'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`(?:``|[^`])*`|\[[^\]]*\])"
    r"|(?P<line>--[^\n]*)"
    r"|(?P<block>/\*.*?\*/)"
    r"|(?P<unclosed>/\*.*)",
    re.DOTALL,
)
_SQL_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
_CREATE_TABLE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^CREATE TABLE(?:[\s\"'`\[])")


def normalize_sqlite_ddl(obj_sql: object) -> str | None:
    """Strip SQL comments in one left-to-right lexical pass; return ``None`` on unclosed ``/*``."""
    unclosed = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal unclosed
        if match.group("quoted") is not None:
            return match.group(0)
        if match.group("unclosed") is not None:
            unclosed = True
        return " "

    text = _SQL_LEX_RE.sub(_replace, str(obj_sql or ""))
    if unclosed:
        return None
    return _SQL_WHITESPACE_RE.sub(" ", text).strip().upper()


def is_valid_table_ddl(obj_sql: object) -> bool:
    """Return True iff normalized DDL starts with ``CREATE TABLE`` and omits ``VIRTUAL TABLE``."""
    normalized = normalize_sqlite_ddl(obj_sql)
    return (
        normalized is not None
        and _CREATE_TABLE_PREFIX_RE.match(normalized) is not None
        and "VIRTUAL TABLE" not in normalized
    )


def is_allowed_internal_index(name: str, tbl_name: str, obj_sql: object) -> bool:
    """Allow only SQLite-managed ``sqlite_autoindex_*`` entries (``sql IS NULL``) on allowed tables."""
    return (
        obj_sql is None
        and name.casefold().startswith("sqlite_autoindex_")
        and tbl_name in ALLOWED_TABLES
    )


def validate_sqlite_schema(
    conn: Any,
    *,
    db_error_cls: type[Exception],
    allow_droppable: bool = False,
) -> None:
    """Refuse any SQLite database containing triggers, views, virtual tables, or foreign objects."""
    rows = conn.execute(SQLITE_USER_OBJECTS_SQL).fetchall()
    for obj_type, obj_name, obj_tbl, obj_sql in rows:
        kind = str(obj_type or "").casefold()
        name = str(obj_name or "")
        tbl_name = str(obj_tbl or "")
        if kind in {"trigger", "view"}:
            if not allow_droppable:
                raise db_error_cls(f"Unexpected SQLite {kind} object detected: {name!r}")
        elif kind == "table":
            allowed_name = name == "sqlite_sequence" or name in ALLOWED_TABLES
            if not allowed_name or not is_valid_table_ddl(obj_sql):
                raise db_error_cls(f"Unexpected SQLite table object detected: {name!r}")
        elif kind == "index":
            if (
                name not in ALLOWED_INDEXES
                and not is_allowed_internal_index(name, tbl_name, obj_sql)
                and not allow_droppable
            ):
                raise db_error_cls(f"Unexpected SQLite index object detected: {name!r}")
        else:
            raise db_error_cls(f"Unexpected SQLite schema object detected: {kind!r}")


def _is_win_drive_abs(ref: str) -> bool:
    return is_windows_drive_prefix(ref) and len(ref) >= 3 and ref[2] in {"/", "\\"}


def _has_disallowed_win_colon(ref: str) -> bool:
    """Reject NTFS alternate data streams (any ':' outside a valid drive prefix 'X:/' or 'X:\\')."""
    if _is_win_drive_abs(ref):
        return ":" in ref[2:]
    return ":" in ref


def _has_safe_rel_segments(rel: Path) -> bool:
    if not rel.parts or has_hidden_segment(rel):
        return False
    try:
        for segment in rel.parts:
            validate_windows_safe_segment(segment)
    except ValueError:
        return False
    return True


def resolve_compiled_deliverable_path(
    ref: str,
    *,
    db_dir: Path,
    ws_root: Path,
) -> str | None:
    """Validate and resolve one recorded deliverable path, rejecting traversal/hidden/escapes."""
    norm = ref.replace("\\", "/")
    if (
        has_control_chars(ref)
        or ref.startswith("~")
        or norm.startswith("//")
        or has_parent_traversal(ref)
        or has_parent_traversal(norm)
    ):
        return None
    if os.name == "nt":
        if _has_disallowed_win_colon(ref):
            return None
        if "\\" in ref and not (Path(ref).is_absolute() and _is_win_drive_abs(ref)):
            return None
    elif "\\" in ref:
        return None
    candidate = Path(ref)
    if candidate.is_absolute():
        try:
            target = candidate.resolve()
        except OSError:
            return None
        for base in (db_dir, ws_root):
            try:
                rel = target.relative_to(base.resolve())
            except (OSError, ValueError):
                continue
            if _has_safe_rel_segments(rel):
                return ref
        return None
    if ref.startswith("/") or has_hidden_segment(candidate):
        return None
    base = db_dir if "/" not in ref else ws_root
    try:
        raw_target = base / ref
        rel = raw_target.resolve().relative_to(base.resolve())
    except (OSError, ValueError):
        return None
    if not _has_safe_rel_segments(rel):
        return None
    return str(raw_target)


def stream_sha256_regular_nofollow(
    file_path: Path,
    *,
    max_bytes: int = MAX_DELIVERABLE_BYTES,
) -> str | None:
    """Stream-hash a regular non-symlink file via a single fd bounded to ``max_bytes``."""
    try:
        lstat_st = file_path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(lstat_st.st_mode) or lstat_st.st_size < 0 or lstat_st.st_size > max_bytes:
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(file_path, flags)
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.EISDIR, errno.ENOENT}:
            return None
        return None
    try:
        st = os.fstat(fd)
        if (
            not os.path.samestat(lstat_st, st)
            or not stat.S_ISREG(st.st_mode)
            or st.st_size < 0
            or st.st_size > max_bytes
        ):
            return None
        hasher = hashlib.sha256()
        total = 0
        while chunk := os.read(fd, _HASH_CHUNK_BYTES):
            total += len(chunk)
            if total > max_bytes:
                return None
            hasher.update(chunk)
        return hasher.hexdigest()
    except OSError:
        return None
    finally:
        os.close(fd)


_DELIVERABLE_PATH_SHA_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("docx_path", "docx_sha256"),
    ("findings_path", "findings_sha256"),
    ("comments_path", "comments_sha256"),
    ("track_changes_path", "track_changes_sha256"),
    ("provenance_path", "provenance_sha256"),
)
_DELIVERABLE_FILE_SHA_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("docx_file", "docx_sha256"),
    ("findings_file", "findings_sha256"),
    ("comments_file", "comments_sha256"),
    ("track_changes_file", "track_changes_sha256"),
    ("provenance_file", "provenance_sha256"),
)


def _record_paired_hashes(
    target: dict[str, str],
    source: Mapping[str, Any],
    pairs: Sequence[tuple[str, str]],
) -> None:
    for path_key, sha_key in pairs:
        raw_path = source.get(path_key)
        raw_sha = source.get(sha_key)
        if (
            isinstance(raw_path, str)
            and raw_path.strip()
            and isinstance(raw_sha, str)
            and raw_sha.strip()
        ):
            target.setdefault(Path(raw_path.strip()).name, raw_sha.strip().lower())


def extract_compiled_deliverable_hashes(
    deliverables_raw: str | None,
    *,
    compiled_event_details_json: str | None,
    target_sha: str,
) -> dict[str, str]:
    """Extract recorded deliverable SHA-256 hex digests keyed by filename."""
    hashes: dict[str, str] = {}
    if deliverables_raw is not None:
        try:
            parsed = json.loads(deliverables_raw)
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
            _record_paired_hashes(hashes, parsed, _DELIVERABLE_PATH_SHA_PAIRS)
    if compiled_event_details_json is not None:
        try:
            details = json.loads(compiled_event_details_json)
        except json.JSONDecodeError:
            details = None
        if isinstance(details, dict):
            ev_ir = details.get("ir_sha256")
            if isinstance(ev_ir, str) and bool(target_sha) and ev_ir.strip() == target_sha:
                _record_paired_hashes(hashes, details, _DELIVERABLE_FILE_SHA_PAIRS)
    return hashes


def lookup_expected_deliverable_sha256(
    parsed_deliverables: dict[str, Any],
    filename: str,
    *,
    latest_ir_sha256: str,
    compiled_event_details_json: str | None,
) -> str | None:
    """Resolve the recorded SHA-256 hex digest for ``filename`` from compiled metadata or provenance."""
    recorded_names = {
        Path(str(v)).name
        for k, v in parsed_deliverables.items()
        if isinstance(k, str)
        and k != "sha256"
        and not k.endswith("_sha256")
        and isinstance(v, str)
        and v.strip()
    }
    if filename not in recorded_names:
        return None
    raw_hashes = parsed_deliverables.get("sha256")
    if isinstance(raw_hashes, dict):
        cand = raw_hashes.get(filename)
        if isinstance(cand, str) and cand.strip():
            return cand.strip().lower()
    for path_key, sha_key in (
        ("docx_path", "docx_sha256"),
        ("findings_path", "findings_sha256"),
        ("comments_path", "comments_sha256"),
        ("provenance_path", "provenance_sha256"),
    ):
        if (
            isinstance(parsed_deliverables.get(path_key), str)
            and Path(str(parsed_deliverables[path_key])).name == filename
            and isinstance(parsed_deliverables.get(sha_key), str)
            and str(parsed_deliverables[sha_key]).strip()
        ):
            return str(parsed_deliverables[sha_key]).strip().lower()
    if isinstance(compiled_event_details_json, str):
        details = json.loads(compiled_event_details_json)
        ev_ir = details.get("ir_sha256") if isinstance(details, dict) else None
        if (
            isinstance(details, dict)
            and isinstance(ev_ir, str)
            and ev_ir.strip() == latest_ir_sha256
        ):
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
                    return str(details[sha_key]).strip().lower()
    return None
