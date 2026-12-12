"""Clear Mac quarantine and provenance on a Documents deliverable.

Called from the handoff copy before that copy is treated as delivered.
When the mark is not on the file, or this system has no xattr support,
the file is left unchanged.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

QUARANTINE_ATTRS = ("com.apple.quarantine", "com.apple.provenance")


def clear_mac_quarantine(path: Path) -> dict[str, object]:
    """Drop quarantine and provenance on one file. Absent marks are a no-op."""
    target = Path(path)
    if target.is_symlink() or not target.is_file():
        return {"ok": True, "cleared": [], "absent": list(QUARANTINE_ATTRS), "noop": True}
    cleared: list[str] = []
    absent: list[str] = []
    remover = getattr(os, "removexattr", None)
    if remover is None:
        return {
            "ok": True,
            "cleared": [],
            "absent": list(QUARANTINE_ATTRS),
            "noop": True,
        }
    for name in QUARANTINE_ATTRS:
        try:
            remover(target, name, follow_symlinks=False)
        except TypeError:
            try:
                remover(target, name)
            except OSError:
                absent.append(name)
                continue
        except OSError:
            absent.append(name)
            continue
        cleared.append(name)
    return {"ok": True, "cleared": cleared, "absent": absent, "noop": not cleared}


def copy_mac_quarantine(source: Path, target: Path) -> None:
    """Preserve macOS quarantine and provenance marks across non-generated copies."""
    src = Path(source)
    dst = Path(target)
    if src.is_symlink() or dst.is_symlink() or not src.is_file() or not dst.is_file():
        return
    getter = getattr(os, "getxattr", None)
    setter = getattr(os, "setxattr", None)
    if getter is None or setter is None:
        return
    for name in QUARANTINE_ATTRS:
        try:
            value = getter(src, name, follow_symlinks=False)
        except TypeError:
            try:
                value = getter(src, name)
            except OSError:
                continue
        except OSError:
            continue
        try:
            setter(dst, name, value, follow_symlinks=False)
        except TypeError:
            with contextlib.suppress(OSError):
                setter(dst, name, value)
        except OSError:
            continue
