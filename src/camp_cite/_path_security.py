"""Shared symlink-chain and OS ancestor-link guards for ``camp_cite``."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path, PureWindowsPath
from typing import Final

__all__ = [
    "MAC_SYSTEM_ROOT_SYMLINK_NAMES",
    "first_disallowed_symlink",
    "is_allowed_os_ancestor_link",
]

MAC_SYSTEM_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
_WIN32_ALLOWED_HOME_JUNCTION_NAMES: Final[frozenset[str]] = frozenset(
    {"documents", "desktop", "downloads", "appdata"}
)
_ONEDRIVE_ENV_VARS: Final[tuple[str, ...]] = ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")


def _win32_norm(raw: str) -> str:
    return os.path.normcase(os.path.normpath(raw.replace("/", "\\")))


def is_allowed_os_ancestor_link(
    path: Path,
    *,
    sys_platform: str | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Return True only for OS-managed ancestor links (macOS root or Windows profile/Known-Folder)."""
    plat = sys.platform if sys_platform is None else sys_platform
    active_env = os.environ if env is None else env
    if plat != "win32":
        return (
            path.is_absolute()
            and path.parent == path.parent.parent
            and path.name in MAC_SYSTEM_ROOT_SYMLINK_NAMES
        )
    win_p = PureWindowsPath(str(path).replace("/", "\\"))
    if not win_p.is_absolute():
        return False
    p_norm = _win32_norm(str(win_p))
    for env_key in _ONEDRIVE_ENV_VARS:
        configured = active_env.get(env_key, "").strip()
        if configured and p_norm == _win32_norm(configured):
            return True
    try:
        win_home = PureWindowsPath(str(Path.home()).replace("/", "\\"))
    except (OSError, RuntimeError):
        return False
    home_norm = _win32_norm(str(win_home))
    if p_norm == home_norm:
        return True
    if win_p.name.casefold() == "users" and win_p.parent == win_p.parent.parent:
        sys_drive = active_env.get("SystemDrive", "").strip()
        allowed_users = {_win32_norm(str(win_home.parent))}
        if sys_drive:
            allowed_users.add(_win32_norm(f"{sys_drive}\\Users"))
        return p_norm in allowed_users
    if _win32_norm(str(win_p.parent)) == home_norm:
        folded = win_p.name.casefold()
        return (
            folded in _WIN32_ALLOWED_HOME_JUNCTION_NAMES
            or folded == "onedrive"
            or folded.startswith("onedrive - ")
        )
    return False


def first_disallowed_symlink(
    target: Path,
    *,
    is_link_fn: Callable[[Path], bool],
    sys_platform: str | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[Path, bool] | None:
    """Return ``(bad_path, is_leaf)`` for the first disallowed symlink/junction, or None."""
    if is_link_fn(target):
        return target, True
    starts = (target.parent, Path.cwd()) if not target.is_absolute() else (target.parent,)
    for start in starts:
        current = start
        while True:
            if is_link_fn(current) and not is_allowed_os_ancestor_link(
                current, sys_platform=sys_platform, env=env
            ):
                return current, False
            if current.parent == current:
                break
            current = current.parent
    return None
