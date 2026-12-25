"""Copy-exclusion rules and symlink-safe regular-file reads for roll-forward."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Final

from essay_writer.install.mac_handoff import MAC_DELIVERABLES_NAME
from essay_writer.research.download_state import STATE_NAME as DOWNLOAD_RUN_NAME
from essay_writer.store.sequence_db import (
    DRAFT_JSON_NAME,
    SEQUENCE_DB_NAME,
    SOURCES_NAME,
)
from essay_writer.workspace.durable import is_link
from essay_writer.workspace.paths import STAGE_POINTER_REL, STATE_FILENAME

EXCLUDED_COPY_DIRS: Final[frozenset[str]] = frozenset({".drafts", "backups"})
EXCLUDED_COPY_ALL_DEPTH_FILES: Final[frozenset[str]] = frozenset(
    {
        SEQUENCE_DB_NAME,
        f"{SEQUENCE_DB_NAME}-journal",
        f"{SEQUENCE_DB_NAME}-wal",
        f"{SEQUENCE_DB_NAME}-shm",
        "debug.log",
        "debug.log.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
        MAC_DELIVERABLES_NAME.casefold(),
        DOWNLOAD_RUN_NAME.casefold(),
    }
)
EXCLUDED_COPY_ROOT_FILES: Final[frozenset[str]] = frozenset(
    {
        "writing-sheet.docx",
        "imported-edits.docx",
        STATE_FILENAME,
        DRAFT_JSON_NAME,
        SOURCES_NAME,
        Path(STAGE_POINTER_REL).name,
    }
)
EXCLUDED_DELIVERABLE_SUFFIXES: Final[tuple[str, ...]] = (
    "-final.docx",
    "-findings.docx",
    "-comments.docx",
    "-provenance.json",
    "-evidence-map.html",
)


def should_exclude_file(name: str, rel_dir: Path, *, fresh_start: bool = False) -> bool:
    lowered = name.casefold()
    if lowered.endswith((".lock", ".tmp")) or lowered.startswith(".tmp-"):
        return True
    if lowered in EXCLUDED_COPY_ALL_DEPTH_FILES:
        return True
    if rel_dir == Path("."):
        if lowered in EXCLUDED_COPY_ROOT_FILES:
            return True
        if any(lowered.endswith(suffix) for suffix in EXCLUDED_DELIVERABLE_SUFFIXES):
            return True
        if fresh_start:
            if lowered == "first-draft.md":
                return True
            if "-track-changes-" in lowered and lowered.endswith(".docx"):
                return True
    if (rel_dir / name).as_posix().casefold() == STAGE_POINTER_REL.casefold():
        return True
    return False


def read_regular_file_nofollow(
    path: Path, *, is_link_fn: Callable[[Path], bool] = is_link
) -> bytes | None:
    """Read a regular file without following symlinks, returning ``None`` on errors or non-regular files."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = -1
    try:
        if is_link_fn(path):
            return None
        lstat_res = path.lstat()
        if stat.S_ISLNK(lstat_res.st_mode) or not stat.S_ISREG(lstat_res.st_mode):
            return None
        fd = os.open(path, flags)
        fstat_res = os.fstat(fd)
        if not stat.S_ISREG(fstat_res.st_mode) or not os.path.samestat(lstat_res, fstat_res):
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read()
    except OSError:
        return None
    finally:
        if fd >= 0:
            os.close(fd)
