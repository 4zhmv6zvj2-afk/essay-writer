"""Durable atomic file persistence, JSON record helpers, and checkout-write guards.

A crash before ``os.replace`` leaves the previous file intact. Every guarded
write refuses paths inside the code checkout before creating parent folders or
temp files. Append-only logs and directory renames stay outside this module.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

# A new file is readable by the student. mkstemp creates the temp as 0600,
# and that mode is replaced before the rename. An existing file keeps its mode.
NEW_FILE_MODE = 0o644

_PRODUCT_ROOTS = frozenset({"Essay-writer", "uploads", "loose", "KB1"})
_CODE_ROOTS = frozenset({"src", "tests", "docs"})


class RepoSaveRefused(Exception):
    """A student save landed in the code checkout."""


def repo_root() -> Path:
    """The code checkout. Not a student save location."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "essay_writer").is_dir():
            return parent
    return here.parents[3]


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return True


def repo_save_refused(path: Path) -> bool:
    """True when a student save would land in the code checkout.

    Product folders (Essay-writer, uploads, loose, KB1) stay allowed,
    including when the cloud computer keeps them beside the checkout.
    A save under src, tests, docs, or any other checkout file is refused.
    """
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        resolved = Path(path)
    root = repo_root().resolve()
    if resolved == root:
        return True
    if not _is_under(resolved, root):
        return False
    try:
        parts = resolved.relative_to(root).parts
    except ValueError:
        return False
    if not parts:
        return True
    if parts[0] in _CODE_ROOTS or parts[0].startswith("."):
        return True
    if parts[0] in _PRODUCT_ROOTS:
        return False
    return True


def refuse_repo_write(path: Path) -> None:
    """Backstop for writers that do not return a door reply."""
    if repo_save_refused(path):
        raise RepoSaveRefused("The code checkout is not a student save.")


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _fsync_dir(directory: Path) -> None:
    """Make the replace durable. A failure here does not remove the new file."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        return
    finally:
        os.close(fd)


def _publish_mode(target: Path) -> int:
    """The mode the published file keeps. A new file is 0644."""
    if target.is_symlink():
        return NEW_FILE_MODE
    try:
        if target.is_file():
            return stat.S_IMODE(target.stat().st_mode)
    except OSError:
        return NEW_FILE_MODE
    return NEW_FILE_MODE


def _publish_bytes(target: Path, data: bytes) -> None:
    if not target.parent.is_dir():
        raise FileNotFoundError(target.parent)
    mode = _publish_mode(target)
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    temporary = Path(name)
    replaced = False
    try:
        _write_all(descriptor, data)
        os.fsync(descriptor)
        os.fchmod(descriptor, mode)
        fd = descriptor
        descriptor = -1
        os.close(fd)
        os.replace(temporary, target)
        replaced = True
        _fsync_dir(target.parent)
    except BaseException:
        if descriptor >= 0:
            os.close(descriptor)
        if not replaced:
            temporary.unlink(missing_ok=True)
        raise


def replace_bytes(path: Path, data: bytes, *, host_config: bool = False) -> None:
    """Publish ``data`` as ``path``. The previous file stays until replace.

    A path inside the code checkout is refused. ``host_config`` is the
    exception for Grok attach files written into the install.
    The published mode is the previous file's mode, or 0644 when the file
    is new. Secret files do not use this function.
    """
    target = Path(path)
    if not host_config:
        refuse_repo_write(target)
    _publish_bytes(target, data)


def replace_text(
    path: Path,
    text: str,
    *,
    mkdir: bool = False,
    host_config: bool = False,
) -> None:
    """Publish UTF-8 text. ``mkdir`` creates the parent when the store is new."""
    target = Path(path)
    if not host_config:
        refuse_repo_write(target)
    if mkdir:
        target.parent.mkdir(parents=True, exist_ok=True)
    _publish_bytes(target, text.encode("utf-8"))


def read_json(
    path: Path | str,
    default: dict[str, Any] | None = None,
    *,
    validate: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any] | None:
    """Read one JSON object, or return default.

    A missing file, an unreadable file, invalid JSON, and a non-object all
    return default. ``validate`` is the store's own structural check: a record
    that fails it is treated as absent.
    """
    target = Path(path)
    if not target.is_file():
        return default
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    if not isinstance(data, dict):
        return default
    if validate is not None and not validate(data):
        return default
    return data


def write_json(
    path: Path | str,
    record: dict[str, Any],
    *,
    mkdir: bool = False,
    guard: bool = True,
) -> None:
    """Write one JSON object atomically.

    ``guard`` refuses a destination in the code checkout before anything is
    written. ``mkdir`` creates the parent folder for callers whose store lives
    in a folder that may not exist yet.
    """
    target = Path(path)
    if guard:
        refuse_repo_write(target)
    if mkdir:
        target.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _publish_bytes(target, payload)
