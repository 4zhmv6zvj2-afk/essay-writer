"""Case-folded path comparison helpers for cross-platform security checks.

macOS APFS (default case-insensitive) and Windows NTFS resolve mixed-case
variants to the same inode or folder. Security refusal and exclusion checks
use these helpers unconditionally so case variants never fail open.
"""

from __future__ import annotations

from pathlib import Path, PurePath


def path_parts_folded(path: Path | PurePath | str) -> tuple[str, ...]:
    """Return path components normalized with ``str.casefold()``."""
    parts = path.parts if isinstance(path, PurePath) else Path(path).parts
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
    p_obj = path if isinstance(path, PurePath) else Path(path)
    p_parts = path_parts_folded(p_obj)
    r_parts = path_parts_folded(root)
    if not r_parts:
        return None if p_obj.anchor else p_parts
    if len(p_parts) < len(r_parts) or p_parts[: len(r_parts)] != r_parts:
        return None
    return p_parts[len(r_parts) :]


def is_relative_to_folded(path: Path | PurePath | str, root: Path | PurePath | str) -> bool:
    """Return True when ``path`` equals or lies beneath ``root`` ignoring case."""
    return relative_parts_folded(path, root) is not None
