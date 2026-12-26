"""Fail-closed archive state probing shared by MCP guards and transaction execution."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    essay_dir,
    essay_id_error,
    is_link,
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


def is_sqlite_error(exc: BaseException) -> bool:
    """Return True when ``exc`` originates from SQLite."""
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    return exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower()


def is_archive_probe_error(exc: BaseException) -> bool:
    """Return True for exceptions raised by fail-closed archive probing."""
    return isinstance(exc, (ValueError, OSError)) or is_sqlite_error(exc)


def has_version_archive_marker(db_path: Path) -> bool:
    """Return True when a version folder carries an on-disk ``archived.json`` marker or link."""
    if db_path.parent.parent.name != "versions":
        return False
    marker = db_path.parent / ARCHIVED_NAME
    return is_link(marker) or marker.exists()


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
    if has_version_archive_marker(ro.db_path):
        refuse_absolute_symlink_chain(ro.db_path.parent)
        return target_id, {"archived": True, "archived_at": None, "ir_sha256": None}
    if ro.exists() and ro.is_version_archived():
        resolved_id = (ro.get_meta("sequence_id") or target_id) if db_override else target_id
        return resolved_id, ro.version_archived_info()
    return None, {}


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
