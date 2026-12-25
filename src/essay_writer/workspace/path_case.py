"""Case-folded path comparison helpers for cross-platform security checks.

macOS APFS (default case-insensitive) and Windows NTFS resolve mixed-case
variants to the same inode or folder. Security refusal and exclusion checks
use these helpers unconditionally so case variants never fail open.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePath, PureWindowsPath
from typing import Final

# Match Windows extended-length/device prefixes ONLY when followed by an ASCII drive root
# (e.g. \\?\C:\, //?/C:/, \\.\C:\, //./C:/), leaving UNC/pipe/device namespaces distinct.
_WIN_EXTENDED_DRIVE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^[\\/]{2,4}[?.][\\/]+(?=[A-Za-z]:[\\/])"
)
_WIN_DRIVE_PATH_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:[\\/]")


def _raw_normalized_parts(path: Path | PurePath | str) -> tuple[tuple[str, ...], bool]:
    raw = str(path)
    match = _WIN_EXTENDED_DRIVE_PREFIX_RE.match(raw)
    tail = raw[match.end() :] if match else raw
    if _WIN_DRIVE_PATH_RE.match(tail):
        return PureWindowsPath(tail).parts, True
    p_obj = path if isinstance(path, PurePath) else Path(path)
    return p_obj.parts, bool(p_obj.anchor)


def path_parts_folded(path: Path | PurePath | str) -> tuple[str, ...]:
    """Return path components normalized with ``str.casefold()``."""
    parts, _anchored = _raw_normalized_parts(path)
    return tuple(part.casefold() for part in parts)


def paths_equal_folded(first: Path | PurePath | str, second: Path | PurePath | str) -> bool:
    """Return True when two paths have identical case-folded components."""
    return path_parts_folded(first) == path_parts_folded(second)


def relative_parts_folded(
    path: Path | PurePath | str,
    root: Path | PurePath | str,
) -> tuple[str, ...] | None:
    """Return case-folded components of ``path`` relative to ``root``, or ``None``.

    Returns ``()`` when ``path`` and ``root`` have identical case-folded parts.
    An absolute path never matches an empty relative root such as ``Path(".")``.
    """
    raw_p_parts, p_anchored = _raw_normalized_parts(path)
    p_parts = tuple(part.casefold() for part in raw_p_parts)
    r_parts = path_parts_folded(root)
    if not r_parts:
        return None if p_anchored else p_parts
    if len(p_parts) < len(r_parts) or p_parts[: len(r_parts)] != r_parts:
        return None
    return p_parts[len(r_parts) :]


def is_relative_to_folded(path: Path | PurePath | str, root: Path | PurePath | str) -> bool:
    """Return True when ``path`` equals or lies beneath ``root`` ignoring case."""
    return relative_parts_folded(path, root) is not None
