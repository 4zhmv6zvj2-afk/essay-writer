"""System, device, drive-root, and UNC path refusal helpers."""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Final

from essay_writer.workspace.path_case import (
    is_relative_to_folded,
    paths_equal_folded,
    relative_parts_folded,
)

SENSITIVE_DIAGNOSTIC_AND_STATE_FILES: Final[frozenset[str]] = frozenset(
    {
        "debug.log",
        "debug.log.1",
        "incident.jsonl",
        "incident.jsonl.1",
        "ml-events.jsonl",
        "ml-events.jsonl.1",
        "debug.zip",
        "support.zip",
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
        "setup.json",
        "setup.secrets.json",
        "mac-deliverables.json",
        "download-run.json",
        "state.json",
        "archived.json",
        "sequence.db",
    }
)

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


def is_unc_or_non_drive_device_path(raw: str) -> bool:
    """True for Windows UNC paths (including ``\\\\?\\UNC\\``) or non-drive device prefixes."""
    stripped, is_device_unc = strip_win_device_prefix(raw)
    if is_device_unc:
        return True
    has_device_prefix = stripped != raw
    if has_device_prefix:
        is_drive_path = (
            len(stripped) >= 3
            and stripped[0].isascii()
            and stripped[0].isalpha()
            and stripped[1:3] in {":\\", ":/"}
        )
        return not is_drive_path
    return stripped.replace("\\", "/").startswith("//") or raw.replace("\\", "/").startswith("//")


def has_private_user_ancestor(resolved: Path, shared_root: Path) -> bool:
    """True when an existing non-symlink directory strictly under ``shared_root`` is owner-only (0700)."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return False
    uid = geteuid()
    candidate = resolved
    while not paths_equal_folded(candidate, shared_root) and is_relative_to_folded(
        candidate, shared_root
    ):
        try:
            st = os.lstat(candidate)
        except OSError:
            candidate = candidate.parent
            continue
        if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and (st.st_mode & 0o077) == 0:
            return True
        candidate = candidate.parent
    return False


def is_world_writable_dir(path: Path) -> bool:
    """True on POSIX when an existing directory has the world-write bit set (``0o002``)."""
    if os.name == "nt" or sys.platform == "win32":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and (st.st_mode & 0o002) != 0


def collect_shared_temp_roots(
    *,
    tempdir: Path | None = None,
    platform: str | None = None,
) -> tuple[Path, list[Path]]:
    """Return ``(resolved_tempdir, shared_temp_roots)`` using case-folded deduplication."""
    active_platform = sys.platform if platform is None else platform
    base_temp = Path(tempfile.gettempdir()) if tempdir is None else tempdir
    try:
        resolved_tempdir = base_temp.resolve()
    except OSError:
        resolved_tempdir = base_temp
    raw_temp_roots: list[Path] = [
        Path("/", "tmp"),
        Path("/", "private", "tmp"),
        Path("/", "var", "tmp"),
        Path("/", "private", "var", "tmp"),
    ]
    if active_platform == "win32":
        sys_root = Path((os.environ.get("SystemRoot") or "").strip() or "C:\\Windows")
        sys_drive = (os.environ.get("SystemDrive") or "").strip() or "C:"
        raw_temp_roots.extend((sys_root / "Temp", Path(f"{sys_drive}\\Temp")))
    shared_temp_roots: list[Path] = []
    for raw_root in raw_temp_roots:
        try:
            resolved_root = raw_root.resolve()
        except OSError:
            resolved_root = raw_root
        if not any(paths_equal_folded(resolved_root, existing) for existing in shared_temp_roots):
            shared_temp_roots.append(resolved_root)
    if active_platform != "win32":
        try:
            if (
                not any(
                    paths_equal_folded(resolved_tempdir, existing) for existing in shared_temp_roots
                )
                and resolved_tempdir.is_dir()
                and (resolved_tempdir.stat().st_mode & 0o002) != 0
            ):
                shared_temp_roots.append(resolved_tempdir)
        except OSError:
            pass
    return resolved_tempdir, shared_temp_roots


def is_in_shared_temp_dir(
    resolved: Path,
    *,
    tempdir: Path | None = None,
    platform: str | None = None,
) -> bool:
    """True when ``resolved`` is a shared temp root or lies under one without a 0700 user ancestor."""
    active_platform = sys.platform if platform is None else platform
    resolved_tempdir, shared_temp_roots = collect_shared_temp_roots(
        tempdir=tempdir, platform=active_platform
    )
    if paths_equal_folded(resolved, resolved_tempdir) or any(
        paths_equal_folded(resolved, root) for root in shared_temp_roots
    ):
        return True
    if active_platform == "win32":
        try:
            home_resolved = Path.home().resolve()
        except (OSError, RuntimeError):
            home_resolved = None
        if home_resolved is None or not is_relative_to_folded(resolved_tempdir, home_resolved):
            if is_relative_to_folded(resolved, resolved_tempdir):
                return True
    for root in shared_temp_roots:
        if is_relative_to_folded(resolved, root) and not has_private_user_ancestor(resolved, root):
            return True
    return False


def check_system_or_unc_candidate(candidate: Path) -> None:
    raw_text = str(candidate)
    if is_unc_or_non_drive_device_path(raw_text):
        stripped, is_device_unc = strip_win_device_prefix(raw_text)
        if is_device_unc or stripped.replace("\\", "/").startswith("//"):
            raise ValueError("Cannot upload files from network UNC paths.")
        raise ValueError("Cannot upload files from Windows device paths.")
    stripped, _is_device_unc = strip_win_device_prefix(raw_text)
    stripped_norm = stripped.replace("\\", "/")
    is_drive_path = (
        len(stripped) >= 3
        and stripped[0].isascii()
        and stripped[0].isalpha()
        and stripped[1:3] in {":\\", ":/"}
    )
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


def _dedup_resolved_roots(raw_roots: tuple[Path, ...]) -> list[Path]:
    deduped: list[Path] = []
    for raw in raw_roots:
        try:
            resolved = raw.resolve()
        except OSError:
            resolved = raw
        if not any(paths_equal_folded(resolved, existing) for existing in deduped):
            deduped.append(resolved)
    return deduped


def refuse_cross_essay_upload_source(
    resolved: Path,
    *,
    ws_resolved: Path,
    kb1_root_path: Path,
    setup_dirname: str,
    effective_mod_folded: str | None,
    active_seq: int | None,
) -> None:
    """Reject upload source paths inside another essay's Essay-writer/, uploads/, or KB1/ tree."""
    setup_folded = setup_dirname.casefold()
    active_ver_folded = str(active_seq).casefold() if active_seq is not None else None
    ws_kb1 = ws_resolved / "KB1"
    checks: list[tuple[Path, str, bool, bool]] = [
        (ws_resolved / setup_dirname, "another essay project", True, False),
        (ws_resolved / "uploads", "another module's uploads folder", False, False),
    ]
    for root in _dedup_resolved_roots((kb1_root_path / setup_dirname, ws_kb1 / setup_dirname)):
        checks.append((root, "another essay project", True, False))
    for root in _dedup_resolved_roots((kb1_root_path, ws_kb1)):
        checks.append((root, "another essay project", True, True))
    for raw_root, label, check_versions, skip_setup_dir in checks:
        try:
            root_resolved = raw_root.resolve()
        except OSError:
            root_resolved = raw_root
        rel = relative_parts_folded(resolved, root_resolved)
        if not rel:
            continue
        if skip_setup_dir and rel[0] == setup_folded:
            continue
        if effective_mod_folded and rel[0] != effective_mod_folded:
            raise ValueError(f"Files from {label} cannot be uploaded here.")
        if (
            check_versions
            and active_ver_folded is not None
            and len(rel) >= 3
            and rel[1] == "versions"
            and rel[2] != active_ver_folded
        ):
            raise ValueError("Files from another essay version cannot be uploaded here.")
