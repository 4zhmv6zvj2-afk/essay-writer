"""Low-level symlink-safe filesystem helpers for ``decision_model.cache``."""

from __future__ import annotations

import os
import stat
import sys
import time
from pathlib import Path
from typing import Final

_REPLACE_BACKOFF_SECONDS: Final[tuple[float, ...]] = (0.02, 0.04, 0.08, 0.12, 0.16)
_RETRYABLE_REPLACE_WINERRORS: Final[frozenset[int]] = frozenset({5, 32, 33})


def atomic_replace(src: Path, dst: Path) -> None:
    """Atomically replace ``dst`` with ``src``, retrying transient Windows sharing violations."""
    attempt = 0
    while True:
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            is_retryable_win = sys.platform == "win32" and (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) in _RETRYABLE_REPLACE_WINERRORS
            )
            if not is_retryable_win or attempt >= len(_REPLACE_BACKOFF_SECONDS):
                raise
            time.sleep(_REPLACE_BACKOFF_SECONDS[attempt])
            attempt += 1


def is_link(path: Path) -> bool:
    """Return True when ``path`` is a POSIX symlink or a Windows NTFS junction."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction()) if callable(is_junction) else False


def is_safe_regular_dir(directory: Path) -> bool:
    """Return True when ``directory`` is an existing regular non-symlink directory."""
    if is_link(directory):
        return False
    try:
        st = directory.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def open_dir_fd_nofollow(directory: Path) -> int | None:
    """Open ``directory`` with ``O_DIRECTORY | O_NOFOLLOW`` when supported by the OS."""
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        return None
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    try:
        return os.open(directory, flags)
    except OSError:
        return None


def open_lock_regular_fd(lock_path: Path) -> int:
    """Open or create a regular lock file descriptor without following symlinks."""
    has_nofollow = bool(getattr(os, "O_NOFOLLOW", 0))
    lstat_st: os.stat_result | None = None
    flags = (
        os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    if has_nofollow:
        fd = os.open(lock_path, flags | os.O_CREAT, 0o600)
    else:
        try:
            lstat_st = lock_path.lstat()
        except FileNotFoundError:
            try:
                fd = os.open(lock_path, flags | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                lstat_st = lock_path.lstat()
                if stat.S_ISLNK(lstat_st.st_mode) or not stat.S_ISREG(lstat_st.st_mode):
                    raise OSError("Cache lock path is not a regular file") from None
                fd = os.open(lock_path, flags)
        else:
            if stat.S_ISLNK(lstat_st.st_mode) or not stat.S_ISREG(lstat_st.st_mode):
                raise OSError("Cache lock path is not a regular file")
            fd = os.open(lock_path, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise OSError("Cache lock path is not a regular file")
        if lstat_st is not None and not os.path.samestat(lstat_st, fst):
            raise OSError("Cache lock path changed during open")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_regular_file_bytes(
    *,
    filename: str,
    full_path: Path,
    dir_fd: int | None,
    max_bytes: int,
) -> bytes | None:
    """Read a bounded regular file without blocking on FIFOs or following symlinks."""
    fd: int | None = None
    lstat_st: os.stat_result | None = None
    nonblock = getattr(os, "O_NONBLOCK", 0)
    try:
        if dir_fd is not None:
            try:
                lstat_st = os.lstat(filename, dir_fd=dir_fd)
            except OSError:
                return None
            if stat.S_ISLNK(lstat_st.st_mode) or not stat.S_ISREG(lstat_st.st_mode):
                return None
            try:
                fd = os.open(
                    filename,
                    os.O_RDONLY
                    | os.O_NOFOLLOW
                    | nonblock
                    | getattr(os, "O_CLOEXEC", 0)
                    | getattr(os, "O_BINARY", 0)
                    | getattr(os, "O_NOINHERIT", 0),
                    dir_fd=dir_fd,
                )
            except OSError:
                return None
        else:
            if is_link(full_path):
                return None
            try:
                lstat_st = full_path.lstat()
            except OSError:
                return None
            if stat.S_ISLNK(lstat_st.st_mode) or not stat.S_ISREG(lstat_st.st_mode):
                return None
            flags = (
                os.O_RDONLY
                | getattr(os, "O_NOFOLLOW", 0)
                | nonblock
                | getattr(os, "O_BINARY", 0)
                | getattr(os, "O_NOINHERIT", 0)
            )
            try:
                fd = os.open(full_path, flags)
            except OSError:
                return None
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode) or fst.st_size <= 0 or fst.st_size > max_bytes:
            return None
        if lstat_st is not None and not os.path.samestat(lstat_st, fst):
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)
