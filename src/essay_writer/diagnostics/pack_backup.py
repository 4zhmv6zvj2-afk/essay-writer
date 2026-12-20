"""Single-database ``sequence.db`` backups and shared snapshot helpers.

Stores verified snapshots under ``Essay-writer/<module>/backups/<essay_id>/<snapshot_id>/``
with a SHA-256 ``manifest.json`` and integrity-checked ``sequence.db`` bytes.
``create_sequence_backup``, ``list_sequence_backups``, ``verify_sequence_backup``,
and ``restore_sequence_backup`` serve the live vNext backup/restore path while
refusing symlinks, legacy read-only folders, and archived versions.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
    is_version_archived_readonly,
    sequence_db_path,
    validate_sequence_db_bytes,
)
from essay_writer.workspace.durable import (
    file_lock,
    refuse_repo_write,
)
from essay_writer.workspace.paths import (
    essay_dir,
    has_symlink_ancestor,
    refuse_absolute_symlink_chain,
    work_dir,
)

_SNAPSHOT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def backups_dir(essay_id: str) -> Path:
    """``backups/<essay_id>/`` under the module folder."""
    return essay_dir(essay_id) / "backups" / essay_id


def _read_regular_file_nofollow(path: Path) -> bytes | None:
    if path.is_symlink():
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        handle = os.fdopen(fd, "rb")
        fd = -1
        with handle:
            return handle.read()
    except OSError:
        return None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _unique_id(root: Path, reason: str, stage: str | None) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    label = reason if not stage else f"{reason}-{stage}"
    base = f"{stamp}-{label}"
    candidate = base
    number = 2
    while (root / candidate).exists() or (root / f".{candidate}.tmp").exists():
        candidate = f"{base}-{number}"
        number += 1
    return candidate


def _fsync_path(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        return
    finally:
        os.close(fd)


def _write_tree(dest: Path, files: dict[str, bytes]) -> None:
    refuse_repo_write(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{dest.name}.", dir=dest.parent))
    renamed = False
    try:
        for rel, data in files.items():
            path = temporary / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            _fsync_path(path)
        _fsync_path(temporary)
        os.rename(temporary, dest)
        renamed = True
        _fsync_path(dest.parent)
    finally:
        if not renamed:
            shutil.rmtree(temporary, ignore_errors=True)


def _snapshot_child(root: Path, snapshot_id: str) -> Path | None:
    if not isinstance(snapshot_id, str) or _SNAPSHOT_ID.fullmatch(snapshot_id) is None:
        return None
    if snapshot_id.endswith(".tmp"):
        return None
    try:
        base = root.resolve()
        path = (root / snapshot_id).resolve()
        path.relative_to(base)
    except (OSError, ValueError):
        return None
    if path.parent != base:
        return None
    return path


def _stored_file(path: Path) -> bool:
    """A regular file stored in the snapshot. A link is not the snapshot's bytes."""
    return path.is_file() and not path.is_symlink()


def _read_json_object(path: Path) -> dict[str, Any] | None:
    raw = _read_regular_file_nofollow(path)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


_SEQUENCE_BACKUP_FORMAT = "sequence_db_v1"


def _validate_sequence_backup_db_path(essay_id: str, db_path: Path | None) -> Path | None:
    expected_raw = sequence_db_path(essay_id)
    if has_symlink_ancestor(expected_raw):
        raise OSError("The essay database path cannot use symbolic links.")
    if db_path is None:
        return None
    raw = str(db_path)
    if "\x00" in raw or "\n" in raw or "\r" in raw or raw.startswith("~"):
        raise ValueError("Custom database paths are not allowed.")
    cand = Path(db_path)
    if ".." in cand.parts or cand.name.casefold() != SEQUENCE_DB_NAME:
        raise ValueError("Custom database paths are not allowed.")
    if has_symlink_ancestor(cand):
        raise ValueError("Custom database paths cannot use symbolic links.")
    expected = expected_raw.resolve()
    try:
        resolved = cand.resolve()
    except OSError as exc:
        raise ValueError("Custom database paths are not allowed.") from exc
    if resolved != expected:
        raise ValueError("Backup database path must stay inside the active essay folder.")
    return cand


def _sequence_backups_root(essay_id: str, db_path: Path | None = None) -> Path:
    _validate_sequence_backup_db_path(essay_id, db_path)
    return backups_dir(essay_id)


def create_sequence_backup(
    essay_id: str,
    *,
    db_path: Path | None = None,
    reason: str = "manual",
) -> dict[str, Any]:
    """Create a native single-database backup snapshot of ``sequence.db`` with SHA-256 manifest."""
    validated_db = _validate_sequence_backup_db_path(essay_id, db_path)
    folder = validated_db.parent if validated_db is not None else work_dir(essay_id)
    if is_legacy_readonly_folder(folder):
        raise PermissionError(
            "This folder was created in a previous version of Essay Writer and is read-only."
        )
    if is_version_archived_readonly(essay_id, db_path=validated_db):
        raise PermissionError("This completed essay version is archived and read-only.")
    store = SequenceStore(essay_id, db_path=validated_db)
    raw_db = store.read_db_bytes()
    if raw_db is None:
        raise FileNotFoundError(f"No saved essay database exists yet for {essay_id}.")
    root = _sequence_backups_root(essay_id, db_path=validated_db)
    refuse_absolute_symlink_chain(root)
    refuse_repo_write(root / "snapshot")
    digest = hashlib.sha256(raw_db).hexdigest()
    created = _now()
    with file_lock(root / ".backups.lock"):
        snapshot_id = _unique_id(root, "sequence-db", None)
        manifest: dict[str, Any] = {
            "format": _SEQUENCE_BACKUP_FORMAT,
            "essay_id": essay_id,
            "snapshot_id": snapshot_id,
            "reason": reason,
            "created_at": created,
            "sequence_db": SEQUENCE_DB_NAME,
            "sequence_db_sha256": digest,
            "size_bytes": len(raw_db),
        }
        files: dict[str, bytes] = {
            "manifest.json": (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode(
                "utf-8"
            ),
            SEQUENCE_DB_NAME: raw_db,
        }
        _write_tree(root / snapshot_id, files)
    return {
        "ok": True,
        "format": _SEQUENCE_BACKUP_FORMAT,
        "essay_id": essay_id,
        "snapshot_id": snapshot_id,
        "created_at": created,
        "sequence_db_sha256": digest,
        "size_bytes": len(raw_db),
    }


def list_sequence_backups(
    essay_id: str,
    *,
    db_path: Path | None = None,
) -> list[str]:
    """List backup snapshot IDs containing a valid ``sequence.db`` snapshot for ``essay_id``."""
    root = _sequence_backups_root(essay_id, db_path=db_path)
    if has_symlink_ancestor(root) or not root.is_dir():
        return []
    names: list[str] = []
    for path in sorted(root.iterdir()):
        if (
            not path.is_symlink()
            and path.is_dir()
            and _snapshot_child(root, path.name) is not None
            and _stored_file(path / "manifest.json")
            and _stored_file(path / SEQUENCE_DB_NAME)
        ):
            names.append(path.name)
    return names


def verify_sequence_backup(
    essay_id: str,
    snapshot_id: str,
    *,
    db_path: Path | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Read and integrity-verify a ``sequence.db`` snapshot without mutating the live database."""
    root = _sequence_backups_root(essay_id, db_path=db_path)
    refuse_absolute_symlink_chain(root)
    path = _snapshot_child(root, snapshot_id.strip())
    if path is None or not path.is_dir():
        raise FileNotFoundError(f"Backup snapshot {snapshot_id!r} was not found on disk.")
    manifest = _read_json_object(path / "manifest.json")
    if manifest is None:
        raise ValueError("That backup snapshot is damaged. Nothing was changed.")
    if manifest.get("essay_id") != essay_id or manifest.get("snapshot_id") != snapshot_id.strip():
        raise ValueError("That backup snapshot does not match this essay. Nothing was changed.")
    if manifest.get("sequence_db") != SEQUENCE_DB_NAME:
        raise ValueError("That backup snapshot does not contain a vNext essay database.")
    seq_db_path = path / SEQUENCE_DB_NAME
    if not _stored_file(seq_db_path):
        raise ValueError("That backup snapshot is damaged. Nothing was changed.")
    try:
        seq_db_path.resolve().relative_to(path.resolve())
    except (OSError, ValueError) as exc:
        raise ValueError("That backup snapshot could not be read safely.") from exc
    if seq_db_path.parent.resolve() != path.resolve():
        raise ValueError("That backup snapshot is corrupted. Nothing was changed.")
    raw_db = _read_regular_file_nofollow(seq_db_path)
    if raw_db is None:
        raise ValueError("That backup snapshot could not be read safely.")
    try:
        validate_sequence_db_bytes(raw_db)
    except ValueError as exc:
        raise ValueError("That backup snapshot is corrupted. Nothing was changed.") from exc
    actual_sha = hashlib.sha256(raw_db).hexdigest()
    recorded_sha = manifest.get("sequence_db_sha256")
    if manifest.get("format") == _SEQUENCE_BACKUP_FORMAT:
        if (
            not isinstance(recorded_sha, str)
            or _SHA256_HEX.fullmatch(recorded_sha.strip().casefold()) is None
        ):
            raise ValueError(
                "That backup snapshot is missing a valid SHA-256 checksum. Nothing was changed."
            )
        if actual_sha != recorded_sha.strip().casefold():
            raise ValueError(
                "That backup snapshot failed SHA-256 integrity verification. Nothing was changed."
            )
    elif (
        isinstance(recorded_sha, str)
        and recorded_sha.strip()
        and actual_sha != recorded_sha.strip().casefold()
    ):
        raise ValueError(
            "That backup snapshot failed SHA-256 integrity verification. Nothing was changed."
        )
    if expected_sha256 and actual_sha != expected_sha256:
        raise ValueError(
            "That backup snapshot changed after preview and failed verification. Nothing was changed."
        )
    return {
        "snapshot_id": snapshot_id.strip(),
        "manifest": manifest,
        "sequence_db": raw_db,
        "sequence_db_sha256": actual_sha,
        "size_bytes": len(raw_db),
    }


def restore_sequence_backup(
    essay_id: str,
    snapshot_id: str,
    *,
    db_path: Path | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Verify and atomically restore ``sequence.db`` from a snapshot with zero legacy file writes."""
    validated_db = _validate_sequence_backup_db_path(essay_id, db_path)
    folder = validated_db.parent if validated_db is not None else work_dir(essay_id)
    if is_legacy_readonly_folder(folder):
        raise PermissionError(
            "This folder was created in a previous version of Essay Writer and is read-only."
        )
    if is_version_archived_readonly(essay_id, db_path=validated_db):
        raise PermissionError("This completed essay version is archived and read-only.")
    verified = verify_sequence_backup(
        essay_id,
        snapshot_id,
        db_path=validated_db,
        expected_sha256=expected_sha256,
    )
    store = SequenceStore(essay_id, db_path=validated_db)
    store.restore_db_bytes(verified["sequence_db"])
    return {
        "ok": True,
        "essay_id": essay_id,
        "snapshot_id": verified["snapshot_id"],
        "sequence_db_sha256": verified["sequence_db_sha256"],
        "size_bytes": verified["size_bytes"],
    }
