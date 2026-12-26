"""Fail-closed archive state probing shared by MCP guards and transaction execution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from essay_writer.store.sequence_db import SequenceStore, sequence_db_path
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    essay_dir,
    essay_id_error,
    is_link,
    module_code,
    refuse_absolute_symlink_chain,
    sequence_number,
    sequence_numbers,
)


def _checked_sequence_numbers(mod: str) -> list[int]:
    mod_dir = essay_dir(mod)
    refuse_absolute_symlink_chain(mod_dir)
    versions_dir = mod_dir / "versions"
    if is_link(versions_dir):
        raise OSError("Refusing symlinked versions directory.")
    return sequence_numbers(mod)


def is_archive_probe_error(exc: BaseException) -> bool:
    """Return True for exceptions raised by fail-closed archive probing."""
    if isinstance(exc, (ValueError, OSError)):
        return True
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    return exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower()


def _has_version_archive_marker(db_path: Path) -> bool:
    if db_path.parent.parent.name != "versions":
        return False
    marker = db_path.parent / ARCHIVED_NAME
    return is_link(marker) or marker.exists()


def _is_sqlite_error(exc: BaseException) -> bool:
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    return exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower()


def probe_version_archived(
    target_id: str,
    *,
    db_override: Path | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Return ``(archived_seq_id, info)`` for ``target_id``, failing closed on read errors.

    Returns ``(None, {})`` when ``sequence.db`` does not exist yet on a clean path.
    Raises ``ValueError``, ``OSError``, or SQLite errors when an existing or symlinked
    database/parent cannot be safely inspected.
    """
    ro = SequenceStore.open_readonly(target_id, db_path=db_override)
    if _has_version_archive_marker(ro.db_path):
        refuse_absolute_symlink_chain(ro.db_path.parent)
        return target_id, {"archived": True, "archived_at": None, "ir_sha256": None}
    if ro.exists() and ro.is_version_archived():
        resolved_id = (ro.get_meta("sequence_id") or target_id) if db_override else target_id
        return resolved_id, ro.version_archived_info()
    return None, {}


def check_corrupt_restore_target(
    seq_id: str,
    db_override: Path | None = None,
) -> tuple[bool, str | None]:
    """Return ``(can_recover_corrupt_db, archive_error_code)`` for backup restore.

    Fails closed on symlinks, bare module IDs, readable archived databases, and any
    on-disk ``archived.json`` marker in either the version directory or module root.
    """
    cleaned = seq_id.strip() if isinstance(seq_id, str) else ""
    if not cleaned or sequence_number(cleaned) is None:
        return False, None
    try:
        target_db = db_override if db_override is not None else sequence_db_path(cleaned)
        refuse_absolute_symlink_chain(target_db)
        if is_link(target_db):
            return False, None
        mod = module_code(cleaned)
        mod_marker = essay_dir(mod) / ARCHIVED_NAME
        ver_marker = target_db.parent / ARCHIVED_NAME
        if is_link(mod_marker) or mod_marker.exists() or is_link(ver_marker) or ver_marker.exists():
            return False, "version-archived-readonly"
    except (OSError, ValueError):
        return False, None

    if not target_db.is_file():
        return False, None

    try:
        found_id, _info = probe_version_archived(cleaned, db_override=db_override)
    except Exception as exc:
        if _is_sqlite_error(exc):
            return True, None
        return False, None
    if found_id is not None:
        return False, "version-archived-readonly"
    return False, None


def find_archived_version(
    essay_id: str | None,
    db_path: Path | None,
    *,
    check_essay_id: bool = True,
    check_module_versions: str | None = None,
) -> tuple[str | None, dict[str, Any], tuple[str | None, BaseException] | None]:
    """Probe explicit ``db_path``, sequence ID, and module versions; fail closed on read errors."""
    if db_path is not None:
        fallback_id = (
            essay_id.strip()
            if isinstance(essay_id, str) and essay_id.strip()
            else (db_path.parent.name or "archived-version")
        )
        try:
            found_id, info = probe_version_archived(fallback_id, db_override=db_path)
            if found_id is not None:
                return found_id, info, None
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            return None, {}, (fallback_id, exc)

    modules_to_probe: list[str] = []
    if check_essay_id and isinstance(essay_id, str) and essay_id.strip():
        seq_id = essay_id.strip()
        try:
            found_id, info = probe_version_archived(seq_id)
            if found_id is not None:
                return found_id, info, None
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            return None, {}, (seq_id, exc)
        canonical_mod = seq_id.upper()
        if sequence_number(seq_id) is None and essay_id_error(canonical_mod) is None:
            modules_to_probe.append(canonical_mod)

    if (
        isinstance(check_module_versions, str)
        and check_module_versions.strip()
        and essay_id_error(check_module_versions.strip()) is None
    ):
        mod = check_module_versions.strip()
        if mod not in modules_to_probe:
            modules_to_probe.append(mod)

    for mod in modules_to_probe:
        try:
            nums = _checked_sequence_numbers(mod)
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            return None, {}, (mod, exc)
        for num in nums:
            cand_id = f"{mod}-{num}"
            try:
                found_id, info = probe_version_archived(cand_id)
                if found_id is not None:
                    return found_id, info, None
            except Exception as exc:
                if not is_archive_probe_error(exc):
                    raise
                return None, {}, (cand_id, exc)

    return None, {}, None


def find_archived_delete_target(module: str, norm_ver: str | None) -> str | None:
    """Return the first archived sequence ID matching a delete target, failing closed on errors."""
    candidates = (
        (norm_ver,)
        if norm_ver
        else (
            tuple(f"{module}-{num}" for num in _checked_sequence_numbers(module))
            if essay_id_error(module) is None
            else ()
        )
    )
    for cand_id in candidates:
        archived_id, _info = probe_version_archived(cand_id)
        if archived_id is not None:
            return archived_id
    return None
