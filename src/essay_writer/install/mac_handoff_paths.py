"""Pure path, symlink, and root-confinement helpers for Mac handoff."""

from __future__ import annotations

import contextlib
from collections.abc import Iterable
from pathlib import Path

from essay_writer.install.host_env import under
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
