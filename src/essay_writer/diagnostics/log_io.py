"""Shared symlink-safe log file reading and terminal control-sequence stripping."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

from essay_writer.workspace.paths import is_link

_ANSI_RE = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")


def strip_terminal_controls(text: str) -> str:
    """Remove ANSI CSI/OSC/ESC sequences and replace non-printable control chars with spaces."""
    cleaned = _ANSI_RE.sub("", text)
    return "".join(ch if ch.isprintable() else " " for ch in cleaned)


def read_bytes_nofollow(path: Path) -> bytes:
    """Read a regular file without following symlinks or blocking on special files."""
    if is_link(path):
        raise OSError(f"refusing symlink log file: {path.name}")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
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
