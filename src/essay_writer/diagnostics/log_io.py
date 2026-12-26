"""Hardened private rotating log storage, symlink-safe reads, and terminal control stripping.

Owns locked ``0o600`` private append-with-rotation (single-file and paired log
groups), paired live+rotated reads, and locked wipe. Sits strictly below
``diagnostics/redaction.py``, ``incident.py``, ``operator_event.py``, and
``debug_log.py``.
"""

from __future__ import annotations

import json
import os
import re
import stat
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from essay_writer.workspace.durable import (
    atomic_replace,
    file_lock,
    harden_private_fd,
    is_link,
    refuse_repo_write,
)
from essay_writer.workspace.paths import refuse_absolute_symlink_chain

PRIVATE_MODE = 0o600
DEFAULT_MAX_LINES = 200
DEFAULT_MAX_BYTES = 256 * 1024

_ANSI_RE = re.compile(
    r"\x1b(?:\][^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])"
    r"|\x9d[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|\x9b[0-?]*[ -/]*[@-~]"
)
_MAX_ANSI_STRIP_PASSES: Final[int] = 8
_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, list[Any]] = {}


@dataclass(frozen=True)
class LogTarget:
    """One live private log file and its single rotated sibling."""

    live: Path
    rotated: Path


def strip_ansi_escapes(text: str) -> str:
    """Remove ANSI CSI, OSC, 8-bit C1 CSI/OSC, and 2-char ESC sequences (bounded fixed-point)."""
    cleaned = text
    for _ in range(_MAX_ANSI_STRIP_PASSES):
        updated = _ANSI_RE.sub("", cleaned)
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned.replace("\x1b", "").replace("\x9b", "").replace("\x9d", "")


def strip_terminal_controls(text: str) -> str:
    """Remove ANSI CSI/OSC/ESC sequences and replace non-printable control chars with spaces."""
    cleaned = strip_ansi_escapes(text)
    return "".join(ch if ch.isprintable() else " " for ch in cleaned)


def _guard_read_path(path: Path) -> None:
    """Refuse symlink/junction leaf or ancestor paths before opening for read."""
    if is_link(path):
        raise OSError(f"refusing symlink log file: {path.name}")
    refuse_absolute_symlink_chain(path)
    if not path.is_absolute():
        refuse_absolute_symlink_chain(Path.cwd())


def _guard_write_path(path: Path) -> None:
    """Refuse repo-checkout targets and symlink/junction leaf or ancestor paths."""
    refuse_repo_write(path)
    _guard_read_path(path)


@contextmanager
def _thread_lock(key: str) -> Iterator[None]:
    with _THREAD_LOCKS_GUARD:
        entry = _THREAD_LOCKS.get(key)
        if entry is None:
            entry = [threading.RLock(), 0]
            _THREAD_LOCKS[key] = entry
        entry[1] += 1
        lock: threading.RLock = entry[0]
    try:
        with lock:
            yield
    finally:
        with _THREAD_LOCKS_GUARD:
            entry[1] -= 1
            if entry[1] == 0:
                _THREAD_LOCKS.pop(key, None)


@contextmanager
def log_lock(lock_path: Path, *, mode: int = PRIVATE_MODE) -> Iterator[None]:
    """Thread-reentrant and cross-process exclusive lock for a private log group."""
    target = Path(lock_path)
    _guard_write_path(target)
    key = os.path.normcase(os.path.abspath(str(target.expanduser())))
    with _thread_lock(key), file_lock(target, file_mode=mode):
        yield


def read_bytes_nofollow(path: Path) -> bytes:
    """Read a regular file without following symlinks or blocking on special files."""
    target = Path(path)
    _guard_read_path(target)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(target, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"not a regular file: {target.name}")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd >= 0:
            os.close(fd)


def read_json_lines_nofollow(path: Path) -> list[dict[str, object]]:
    """Read newline-delimited JSON objects from a regular non-symlink file."""
    text = read_bytes_nofollow(path).decode("utf-8")
    rows: list[dict[str, object]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def append_private_bytes(path: Path, data: bytes, *, mode: int = PRIVATE_MODE) -> None:
    """Append ``data`` to a regular private file with O_NOFOLLOW, O_CLOEXEC, S_ISREG, and ACL/0600."""
    target = Path(path)
    _guard_write_path(target)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(target, flags, mode)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"not a regular file: {target.name}")
        harden_private_fd(fd, mode)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write")
            view = view[written:]
    finally:
        os.close(fd)


def over_cap(
    existing: bytes,
    *,
    max_lines: int = DEFAULT_MAX_LINES,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> bool:
    """Return True when ``existing`` meets or exceeds the line or byte rotation cap."""
    if not existing:
        return False
    if len(existing) >= max_bytes:
        return True
    return len(existing.splitlines()) >= max_lines


def append_rotating_logs(
    lock_path: Path,
    targets: Sequence[LogTarget],
    build_payloads: Callable[[Mapping[Path, bytes | None]], Mapping[Path, bytes] | None],
    *,
    max_lines: int = DEFAULT_MAX_LINES,
    max_bytes: int = DEFAULT_MAX_BYTES,
    mode: int = PRIVATE_MODE,
    skip_before_rotate: Callable[[Mapping[Path, bytes | None]], bool] | None = None,
    ensure_leading_newline: bool = False,
) -> bool:
    """Atomically guard, rotate on cap, and append to one or more paired private log files."""
    if not targets:
        return False
    for target in targets:
        _guard_write_path(target.live)
        _guard_write_path(target.rotated)
    with log_lock(lock_path, mode=mode):
        for target in targets:
            _guard_write_path(target.live)
            _guard_write_path(target.rotated)
            target.live.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[Path, bytes | None] = {}
        for target in targets:
            if not is_link(target.live) and not target.live.exists():
                existing[target.live] = None
            else:
                existing[target.live] = read_bytes_nofollow(target.live)
        if skip_before_rotate is not None and skip_before_rotate(existing):
            return False
        if any(
            blob is not None and over_cap(blob, max_lines=max_lines, max_bytes=max_bytes)
            for blob in existing.values()
        ):
            for target in targets:
                if existing[target.live] is None:
                    continue
                atomic_replace(target.live, target.rotated)
                try:
                    os.chmod(target.rotated, mode)
                except OSError:
                    pass
                existing[target.live] = None
        writes = build_payloads(existing)
        if not writes:
            return False
        for target in targets:
            payload = writes.get(target.live)
            if not payload:
                continue
            current = existing.get(target.live)
            if ensure_leading_newline and current and not current.endswith(b"\n"):
                payload = b"\n" + payload
            append_private_bytes(target.live, payload, mode=mode)
        return True


def read_log_pair(target: LogTarget) -> list[tuple[str, bytes]]:
    """Read live and rotated regular log files, skipping symlinks and unreadable files."""
    found: list[tuple[str, bytes]] = []
    for path in (target.live, target.rotated):
        if is_link(path):
            continue
        try:
            if path.is_file():
                found.append((path.name, read_bytes_nofollow(path)))
        except OSError:
            continue
    return found


def locked_read_log_pair(
    lock_path: Path,
    target: LogTarget,
    *,
    mode: int = PRIVATE_MODE,
) -> list[tuple[str, bytes]]:
    """Read live and rotated log files under ``lock_path`` without creating missing files."""
    if not any(not is_link(p) and p.exists() for p in (target.live, target.rotated)):
        return []
    with log_lock(lock_path, mode=mode):
        return read_log_pair(target)


def read_tail_json_lines(
    target: LogTarget,
    *,
    limit: int,
) -> list[dict[str, object]] | None:
    """Read up to ``limit`` recent JSON-line objects across rotated + live files.

    Returns ``[]`` when the live file is absent (even if a rotated sibling exists),
    without creating any files or locks. Returns ``None`` when the live file or a
    needed rotated sibling is a symlink, non-regular file, or unreadable.
    """
    live = target.live
    if not is_link(live) and not live.exists():
        return []
    if is_link(live) or not live.is_file():
        return None
    try:
        rows = read_json_lines_nofollow(live)
    except (OSError, UnicodeError):
        return None
    if limit <= 0:
        return []
    if len(rows) < limit:
        rotated = target.rotated
        if is_link(rotated):
            return None
        if rotated.exists():
            if not rotated.is_file():
                return None
            try:
                older = read_json_lines_nofollow(rotated)
            except (OSError, UnicodeError):
                return None
            need = limit - len(rows)
            rows = older[-need:] + rows
        return rows
    return rows[-limit:]


def locked_wipe_files(
    lock_path: Path,
    paths: Sequence[Path],
    *,
    mode: int = PRIVATE_MODE,
) -> list[Path]:
    """Remove regular non-symlink log files under ``lock_path``. Missing files stay missing."""
    candidates = [Path(p) for p in paths]
    if not any(not is_link(p) and p.is_file() for p in candidates):
        return []
    removed: list[Path] = []
    with log_lock(lock_path, mode=mode):
        for path in candidates:
            refuse_repo_write(path)
            if is_link(path):
                continue
            try:
                refuse_absolute_symlink_chain(path)
                if not path.is_absolute():
                    refuse_absolute_symlink_chain(Path.cwd())
                if path.is_file():
                    path.unlink(missing_ok=True)
                    removed.append(path)
            except OSError:
                continue
    return removed
