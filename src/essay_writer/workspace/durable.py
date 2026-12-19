"""Durable atomic file persistence, JSON record helpers, and checkout-write guards.

A crash before ``os.replace`` leaves the previous file intact. Every guarded
write refuses paths inside the code checkout before creating parent folders or
temp files. Append-only logs and directory renames stay outside this module.
"""

from __future__ import annotations

import contextlib
import json
import os
import stat
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

# File locks are POSIX-only. Importing the package on Windows must succeed;
# only taking a lock refuses, and the refusal names the platform.
try:
    import fcntl
except ImportError:  # pragma: no cover - exercised by the no-fcntl subprocess test
    fcntl = None  # type: ignore[assignment]

# A new file is readable by the student. mkstemp creates the temp as 0600,
# and that mode is replaced before the rename. An existing file keeps its mode.
NEW_FILE_MODE = 0o644

_PRODUCT_ROOTS = frozenset({"Essay-writer", "uploads", "loose", "KB1"})
_CODE_ROOTS = frozenset({"src", "tests", "docs"})
_UNSET = object()
_LOCKS = threading.local()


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


def _resolved_repo_refused(resolved: Path, root: Path) -> bool:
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


def repo_save_refused(path: Path) -> bool:
    """True when a student save would land in the code checkout.

    Product folders (Essay-writer, uploads, loose, KB1) stay allowed,
    including when the cloud computer keeps them beside the checkout.
    A save under src, tests, docs, or any other checkout file is refused.
    """
    root = repo_root().resolve()
    candidates: list[Path] = []
    for raw in (Path(path), Path(path).expanduser()):
        try:
            candidates.append(raw.resolve())
        except OSError:
            candidates.append(raw)
    return any(_resolved_repo_refused(cand, root) for cand in candidates)


def refuse_repo_write(path: Path) -> None:
    """Backstop for writers that do not return a door reply."""
    if repo_save_refused(path):
        raise RepoSaveRefused("The code checkout is not a student save.")


def require_fcntl(module: Any = _UNSET) -> Any:
    """The POSIX ``fcntl`` module, or a clear unsupported-platform refusal.

    This module imports on every platform. Only a caller that actually takes a
    lock needs fcntl, and only then is the platform named.
    """
    resolved = fcntl if module is _UNSET else module
    if resolved is None:
        raise RuntimeError(
            "Cross-process file locking needs POSIX fcntl, which this platform "
            f"({sys.platform}) does not provide. Run the essay writer on macOS or Linux; "
            "Windows is not supported."
        )
    return resolved


def try_flock_nonblocking(fd: int) -> None:
    """Acquire an exclusive non-blocking POSIX flock on ``fd`` (raises OSError if contended)."""
    module = require_fcntl()
    module.flock(fd, module.LOCK_EX | module.LOCK_NB)


def unlock_fd(fd: int) -> None:
    """Release a POSIX flock on ``fd``."""
    module = require_fcntl()
    module.flock(fd, module.LOCK_UN)


def _held_locks() -> set[str]:
    held = getattr(_LOCKS, "held", None)
    if held is None:
        held = set()
        _LOCKS.held = held
    return held


def _lock_key(path: Path) -> str:
    try:
        return str(path.expanduser().resolve())
    except OSError:
        return os.path.abspath(str(path.expanduser()))


def is_lock_held(lock_path: Path | str) -> bool:
    """True when the current thread already holds ``file_lock`` for ``lock_path``."""
    return _lock_key(Path(lock_path)) in _held_locks()


_OS_ROOT_SYMLINK_NAMES = frozenset({"var", "tmp", "etc"})


def _is_os_root_symlink(path: Path) -> bool:
    return (
        path.is_absolute()
        and path.parent == path.parent.parent
        and path.name in _OS_ROOT_SYMLINK_NAMES
    )


def _refuse_symlink_lock(target: Path) -> None:
    if target.is_symlink():
        raise OSError(f"{target.name} cannot be a symlink.")
    starts = (target.parent, Path.cwd()) if not target.is_absolute() else (target.parent,)
    for start in starts:
        current = start
        while True:
            if current.is_symlink() and not _is_os_root_symlink(current):
                raise OSError(f"{target.name} cannot live under a symlink.")
            if current.parent == current:
                break
            current = current.parent


@contextmanager
def file_lock(
    lock_path: Path | str,
    *,
    allow_host_config: bool = False,
    dir_mode: int | None = None,
    file_mode: int | None = None,
) -> Iterator[None]:
    """Exclusive, thread-reentrant cross-process POSIX lock on ``lock_path``.

    Enforces ``require_fcntl()``, checkout-write refusal before any ``mkdir``,
    symlink rejection on ``lock_path`` and its parent chain plus ``O_NOFOLLOW``,
    and thread-local re-entrancy keyed on the resolved lockfile path.
    """
    target = Path(lock_path)
    _refuse_symlink_lock(target)
    held = _held_locks()
    key = _lock_key(target)
    if key in held:
        yield
        return
    module = require_fcntl()
    if not allow_host_config:
        refuse_repo_write(target)
    if dir_mode is not None:
        target.parent.mkdir(parents=True, exist_ok=True, mode=dir_mode)
        try:
            os.chmod(target.parent, dir_mode)
        except OSError:
            pass
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    open_mode = NEW_FILE_MODE if file_mode is None else file_mode
    fd = os.open(target, flags, open_mode)
    locked = False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{target.name} must be a regular file.")
        if file_mode is not None:
            try:
                os.fchmod(fd, file_mode)
            except (AttributeError, OSError):
                pass
        module.flock(fd, module.LOCK_EX)
        locked = True
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
    finally:
        try:
            if locked:
                module.flock(fd, module.LOCK_UN)
        finally:
            os.close(fd)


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


def replace_secret_bytes(path: Path, data: bytes) -> None:
    """Create or replace a secret file atomically with mode 0600 before any content exists.

    Refuses checkout paths and symlinks. Uses ``tempfile.mkstemp`` (mode 0600)
    in the target directory, tightens with ``fchmod``, fsyncs bytes, and swaps
    into place with ``os.replace``.
    """
    target = Path(path)
    refuse_repo_write(target)
    if target.is_symlink():
        raise OSError("refusing symlink secret path")
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=target.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, 0o600)
        except AttributeError:
            pass
        handle = os.fdopen(fd, "wb")
        fd = -1
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if target.is_symlink():
            raise OSError("refusing symlink secret path")
        os.replace(tmp_path, target)
    except BaseException:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def replace_secret_text(path: Path, text: str) -> None:
    """Create or replace a UTF-8 secret file atomically with mode 0600."""
    replace_secret_bytes(path, text.encode("utf-8"))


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
