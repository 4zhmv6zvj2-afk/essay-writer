"""Pure path, symlink, and root-confinement helpers for Mac handoff."""

from __future__ import annotations

import contextlib
import os
import stat
from collections.abc import Callable, Iterable
from pathlib import Path

from essay_writer.install.host_env import under
from essay_writer.workspace.lexical_guards import is_private_mode
from essay_writer.workspace.paths import kb1_root, workspace_root

SYSTEM_EXACT_ROOTS = (
    Path("/"),
    Path("/", "tmp"),
    Path("/", "var"),
    Path("/", "var", "tmp"),
    Path("/", "Applications"),
    Path("/", "Library"),
    Path("/", "opt"),
    Path("/", "root"),
    Path("/", "Users"),
    Path("/", "home"),
)
SYSTEM_TREE_ROOTS = (
    Path("/", "etc"),
    Path("/", "private", "etc"),
    Path("/", "System"),
    Path("/", "usr"),
    Path("/", "bin"),
    Path("/", "sbin"),
    Path("/", "dev"),
    Path("/", "proc"),
    Path("/", "sys"),
    Path("/", "boot"),
)


def under_ws_or_kb1(resolved: Path) -> bool:
    """True when ``resolved`` equals or sits inside the active workspace or KB1 root."""
    return any(under(resolved, root) for root in (workspace_root(), kb1_root()))


def resolve_allowed_roots(candidates: Iterable[Path | None]) -> list[Path]:
    """Resolve non-None handoff root candidates, skipping any that fail to resolve."""
    roots: list[Path] = []
    for cand in candidates:
        if cand is not None:
            with contextlib.suppress(OSError):
                roots.append(cand.expanduser().resolve())
    return roots


def read_deliverable_with_privacy(
    path: Path,
    *,
    max_bytes: int,
    chunk_bytes: int,
    open_fn: Callable[..., int] | None = None,
) -> tuple[bytes, bool]:
    """Read a regular deliverable file with O_NOFOLLOW, size cap, and POSIX privacy flag."""
    opener = open_fn or os.open
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = opener(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("deliverable is not a regular file")
        if st.st_size > max_bytes:
            raise OSError("deliverable exceeds size cap")
        is_private = is_private_mode(st.st_mode)
        handle = os.fdopen(fd, "rb")
        fd = -1
        with handle:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = handle.read(chunk_bytes)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise OSError("deliverable exceeds size cap")
                chunks.append(chunk)
            return b"".join(chunks), is_private
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
