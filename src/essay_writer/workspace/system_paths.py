"""System, device, drive-root, and UNC path refusal helpers."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final

WIN_DEVICE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^[\\/]{2,4}[?.][\\/](?P<extra>[\\/]*)")
WIN_DEVICE_UNC_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^[\\/]{2,4}[?.][\\/]+UNC[\\/]+", re.IGNORECASE
)
BLOCKED_POSIX_SYSTEM_ROOT_PARTS: Final[tuple[tuple[str, ...], ...]] = tuple(
    tuple(part.casefold() for part in root.parts)
    for root in (
        PurePosixPath("/etc"),
        PurePosixPath("/private/etc"),
        PurePosixPath("/System"),
        PurePosixPath("/usr"),
        PurePosixPath("/bin"),
        PurePosixPath("/sbin"),
        PurePosixPath("/proc"),
        PurePosixPath("/sys"),
        PurePosixPath("/dev"),
    )
)
BLOCKED_WINDOWS_SYSTEM_ROOT_NAMES: Final[frozenset[str]] = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "system volume information",
        "$recycle.bin",
        "recovery",
    }
)


def is_windows_drive_prefix(raw: str) -> bool:
    return len(raw) >= 2 and raw[0].isascii() and raw[0].isalpha() and raw[1] == ":"


def strip_win_device_prefix(raw: str) -> tuple[str, bool]:
    """Strip Windows ``\\\\?\\`` / ``\\\\.\\`` / ``\\\\?\\UNC\\`` device prefixes for matching."""
    unc_match = WIN_DEVICE_UNC_PREFIX_RE.match(raw)
    if unc_match:
        return "//" + raw[unc_match.end() :], True
    dev_match = WIN_DEVICE_PREFIX_RE.match(raw)
    if dev_match:
        tail = raw[dev_match.end() :]
        if dev_match.group("extra") and not is_windows_drive_prefix(tail):
            return "/" + tail, False
        return tail, False
    return raw, False


def check_system_or_unc_candidate(candidate: Path) -> None:
    raw_text = str(candidate)
    stripped, is_device_unc = strip_win_device_prefix(raw_text)
    has_device_prefix = stripped != raw_text
    raw_norm = raw_text.replace("\\", "/")
    stripped_norm = stripped.replace("\\", "/")
    if is_device_unc or stripped_norm.startswith("//"):
        raise ValueError("Cannot upload files from network UNC paths.")
    is_drive_path = (
        len(stripped) >= 3
        and stripped[0].isascii()
        and stripped[0].isalpha()
        and stripped[1:3] in {":\\", ":/"}
    )
    if has_device_prefix:
        if not is_drive_path:
            raise ValueError("Cannot upload files from Windows device paths.")
    elif raw_norm.startswith("//"):
        raise ValueError("Cannot upload files from network UNC paths.")
    if is_drive_path:
        win_path = PureWindowsPath(stripped.replace("/", "\\"))
        if win_path == win_path.parent:
            raise ValueError("Cannot upload files from a drive root.")
        if (
            len(win_path.parts) >= 2
            and win_path.parts[1].casefold() in BLOCKED_WINDOWS_SYSTEM_ROOT_NAMES
        ):
            raise ValueError("Cannot upload files from operating-system directories.")
    if stripped_norm.startswith("/") and not stripped_norm.startswith("//"):
        posix_folded = tuple(part.casefold() for part in PurePosixPath(stripped_norm).parts)
        for root_parts in BLOCKED_POSIX_SYSTEM_ROOT_PARTS:
            if posix_folded[: len(root_parts)] == root_parts:
                raise ValueError("Cannot upload files from operating-system directories.")
    if not candidate.is_absolute():
        return
    folded_parts = tuple(part.casefold() for part in PurePosixPath(candidate.as_posix()).parts)
    for root_parts in BLOCKED_POSIX_SYSTEM_ROOT_PARTS:
        if folded_parts[: len(root_parts)] == root_parts:
            raise ValueError("Cannot upload files from operating-system directories.")


def refuse_system_source_path(src: Path) -> None:
    """Reject uploads sourced from POSIX or Windows OS directories, drive roots, or UNC paths.

    Checks the raw lexical path first so UNC and OS-system paths are refused before
    any ``resolve()`` or ``lstat()`` call touches the filesystem or network.
    """
    check_system_or_unc_candidate(src)
    try:
        resolved = src.resolve()
    except OSError:
        return
    check_system_or_unc_candidate(resolved)
