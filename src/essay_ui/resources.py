"""Packaged MCP App resource loader with hardened dev-time override handling."""

from __future__ import annotations

import errno
import os
import stat
import sys
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path, PureWindowsPath
from typing import Final

UI_SOURCES_URI: Final[str] = "ui://essay-writer/sources.html"
UI_SOURCES_MIME: Final[str] = "text/html;profile=mcp-app"
UI_SOURCES_ENV_VAR: Final[str] = "ESSAY_WRITER_UI_SOURCES_HTML"
MAX_UI_HTML_BYTES: Final[int] = 10 * 1024 * 1024 - 1
OS_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})

_ALLOWED_HTML_SUFFIXES: Final[frozenset[str]] = frozenset({".html", ".htm"})
_READ_CHUNK_BYTES: Final[int] = 64 * 1024
_WIN32_ALLOWED_HOME_JUNCTION_NAMES: Final[frozenset[str]] = frozenset(
    {"documents", "desktop", "downloads", "appdata"}
)
_ONEDRIVE_ENV_VARS: Final[tuple[str, ...]] = (
    "OneDrive",
    "OneDriveCommercial",
    "OneDriveConsumer",
)
_WINDOWS_ILLEGAL_CHARS: Final[frozenset[str]] = frozenset('<>:"|?*')
_WINDOWS_RESERVED_STEMS: Final[frozenset[str]] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


def _is_link(path: Path) -> bool:
    """Return True when ``path`` is a POSIX symlink or a Windows NTFS junction."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction()) if callable(is_junction) else False


def _win32_norm_str(raw: str) -> str:
    return os.path.normcase(os.path.normpath(raw.replace("/", "\\")))


def _is_allowed_os_link(path: Path) -> bool:
    """Allow only OS-managed ancestor links (macOS root or Windows profile/Known-Folder)."""
    platform_name: str = sys.platform
    if platform_name != "win32":
        return (
            path.is_absolute()
            and path.parent == path.parent.parent
            and path.name in OS_ROOT_SYMLINK_NAMES
        )
    win_p = PureWindowsPath(str(path).replace("/", "\\"))
    if not win_p.is_absolute():
        return False
    p_norm = _win32_norm_str(str(win_p))
    for env_key in _ONEDRIVE_ENV_VARS:
        configured = os.environ.get(env_key, "").strip()
        if configured and p_norm == _win32_norm_str(configured):
            return True
    try:
        win_home = PureWindowsPath(str(Path.home()).replace("/", "\\"))
    except (OSError, RuntimeError):
        return False
    home_norm = _win32_norm_str(str(win_home))
    if p_norm == home_norm:
        return True
    if win_p.name.casefold() == "users" and win_p.parent == win_p.parent.parent:
        sys_drive = os.environ.get("SystemDrive", "").strip()
        allowed_users_norms = {_win32_norm_str(str(win_home.parent))}
        if sys_drive:
            allowed_users_norms.add(_win32_norm_str(f"{sys_drive}\\Users"))
        if p_norm in allowed_users_norms:
            return True
    if _win32_norm_str(str(win_p.parent)) == home_norm:
        folded = win_p.name.casefold()
        if (
            folded in _WIN32_ALLOWED_HOME_JUNCTION_NAMES
            or folded == "onedrive"
            or folded.startswith("onedrive - ")
        ):
            return True
    return False


def _os_error_reason(exc: OSError) -> str:
    if isinstance(exc.errno, int):
        return os.strerror(exc.errno)
    return "OS error"


def _refuse_symlink_chain(path: Path) -> None:
    leaf = path
    cur = leaf
    platform_name: str = sys.platform
    while True:
        is_ancestor = cur != leaf
        is_posix_root_link = (
            platform_name != "win32"
            and cur.is_absolute()
            and cur.parent == cur.parent.parent
            and cur.name in OS_ROOT_SYMLINK_NAMES
        )
        if _is_link(cur) and not (is_posix_root_link or (is_ancestor and _is_allowed_os_link(cur))):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink")
        if cur.parent == cur:
            break
        cur = cur.parent


def _validate_override_windows_parts(candidate: str, path: Path) -> None:
    if candidate.startswith(("\\\\", "//")):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot use UNC paths")
    # Allow a single Windows drive letter colon at index 1 (e.g. C:\ or C:/); reject all others (ADS).
    has_drive = (
        len(candidate) >= 3
        and candidate[0].isascii()
        and candidate[0].isalpha()
        and candidate[1] == ":"
        and candidate[2] in ("\\", "/")
    )
    tail = candidate[3:] if has_drive else candidate
    if any(ord(ch) <= 0x1F or ch in _WINDOWS_ILLEGAL_CHARS for ch in tail):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} contains forbidden path characters")
    raw_segments = [seg for seg in tail.replace("\\", "/").split("/") if seg]
    for seg in raw_segments:
        if seg.endswith((".", " ")):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} contains an invalid path segment")
        if seg.split(".", 1)[0].rstrip(" ").casefold() in _WINDOWS_RESERVED_STEMS:
            raise ValueError(f"{UI_SOURCES_ENV_VAR} uses a reserved Windows device name")
    # Also check parsed Path non-anchor segments in case platform differs.
    start_idx = 1 if path.anchor else 0
    for seg in path.parts[start_idx:]:
        if any(ord(ch) <= 0x1F or ch in _WINDOWS_ILLEGAL_CHARS for ch in seg):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} contains forbidden path characters")


def resolve_sources_html_override(raw_path: str) -> Path:
    """Validate and return an absolute non-symlink HTML override path."""
    if not isinstance(raw_path, str):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must be a string path")
    if any(ord(ch) <= 0x1F for ch in raw_path):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} contains forbidden control characters")
    candidate = raw_path.strip()
    if not candidate:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot be empty")
    if raw_path != raw_path.rstrip(" "):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} contains an invalid path segment")
    if candidate.endswith(("/", "\\")):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a file, not a directory")
    if "~" in candidate:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must not use '~' expansion")
    path = Path(candidate)
    if not path.is_absolute():
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must be an absolute path")
    if ".." in path.parts:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must not contain '..' path segments")
    _validate_override_windows_parts(candidate, path)
    if path.suffix.lower() not in _ALLOWED_HTML_SUFFIXES:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must end with .html or .htm")
    _refuse_symlink_chain(path)
    return path


def _step_dir_nofollow(parent_fd: int, segment: str, *, allow_os_root_link: bool) -> int:
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(segment, dir_flags, dir_fd=parent_fd)
    except OSError as exc:
        if (
            allow_os_root_link
            and exc.errno in (errno.ELOOP, errno.ENOTDIR)
            and segment in OS_ROOT_SYMLINK_NAMES
        ):
            is_symlink = exc.errno == errno.ELOOP
            if not is_symlink:
                try:
                    st = os.lstat(segment, dir_fd=parent_fd)
                    is_symlink = stat.S_ISLNK(st.st_mode)
                except OSError as stat_exc:
                    raise ValueError(
                        f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(stat_exc)})"
                    ) from stat_exc
            if not is_symlink:
                raise ValueError(
                    f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
                ) from exc
            try:
                target = os.readlink(segment, dir_fd=parent_fd)
            except OSError as read_exc:
                raise ValueError(
                    f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(read_exc)})"
                ) from read_exc
            rel_target = target.lstrip("/")
            parts = [p for p in rel_target.split("/") if p]
            if not parts or any(p in (".", "..") for p in parts):
                raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink") from exc
            cur_fd = os.dup(parent_fd)
            try:
                for sub in parts:
                    next_fd = os.open(sub, dir_flags, dir_fd=cur_fd)
                    os.close(cur_fd)
                    cur_fd = next_fd
                return cur_fd
            except OSError as sub_exc:
                os.close(cur_fd)
                raise ValueError(
                    f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(sub_exc)})"
                ) from sub_exc
        if exc.errno == errno.ELOOP:
            raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink") from exc
        raise ValueError(
            f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
        ) from exc


def _open_override_fd_non_dirfd(path: Path) -> int:
    _refuse_symlink_chain(path)
    if _is_link(path):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink")
    try:
        st = path.lstat()
    except OSError as exc:
        raise ValueError(
            f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
        ) from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a regular file")
    leaf_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(path, leaf_flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink") from exc
        raise ValueError(
            f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
        ) from exc
    try:
        fst = os.fstat(fd)
        _refuse_symlink_chain(path)
        if _is_link(path) or not stat.S_ISREG(fst.st_mode) or not os.path.samestat(st, fst):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a regular file")
    except ValueError:
        os.close(fd)
        raise
    except OSError as exc:
        os.close(fd)
        raise ValueError(
            f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
        ) from exc
    return fd


def _open_override_fd(path: Path) -> int:
    if not hasattr(os, "O_DIRECTORY"):
        return _open_override_fd_non_dirfd(path)
    parts = [p for p in path.parts if p and p != "/"]
    if not parts:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a regular file")
    dir_parts = parts[:-1]
    leaf = parts[-1]
    dir_flags = os.O_RDONLY | os.O_DIRECTORY
    try:
        dfd = os.open("/", dir_flags)
    except OSError as exc:
        raise ValueError(
            f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
        ) from exc

    try:
        for idx, segment in enumerate(dir_parts):
            next_fd = _step_dir_nofollow(dfd, segment, allow_os_root_link=(idx == 0))
            os.close(dfd)
            dfd = next_fd
        leaf_flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        try:
            return os.open(leaf, leaf_flags, dir_fd=dfd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink") from exc
            raise ValueError(
                f"{UI_SOURCES_ENV_VAR} cannot be opened safely ({_os_error_reason(exc)})"
            ) from exc
    finally:
        os.close(dfd)


def _decode_bounded_html(raw: bytes, label: str) -> str:
    if not raw:
        raise ValueError(f"{label} is empty")
    if len(raw) > MAX_UI_HTML_BYTES:
        raise ValueError(f"{label} exceeds the {MAX_UI_HTML_BYTES}-byte limit")
    try:
        return raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} is not valid UTF-8") from exc


def _read_override_html(path: Path) -> str:
    fd = _open_override_fd(path)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a regular file")
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise ValueError(f"{UI_SOURCES_ENV_VAR} must be owned by the current user")
        if st.st_size <= 0:
            raise ValueError(f"{UI_SOURCES_ENV_VAR} is empty")
        if st.st_size > MAX_UI_HTML_BYTES:
            raise ValueError(f"{UI_SOURCES_ENV_VAR} exceeds the {MAX_UI_HTML_BYTES}-byte limit")
        remaining = MAX_UI_HTML_BYTES + 1
        chunks: list[bytes] = []
        while remaining > 0:
            chunk = os.read(fd, min(_READ_CHUNK_BYTES, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError as exc:
        raise ValueError(
            f"{UI_SOURCES_ENV_VAR} could not be read ({_os_error_reason(exc)})"
        ) from exc
    finally:
        os.close(fd)
    return _decode_bounded_html(b"".join(chunks), UI_SOURCES_ENV_VAR)


def load_sources_html(*, env: Mapping[str, str] | None = None) -> str:
    """Return the Sources & Citations MCP App HTML document.

    Reads ``ESSAY_WRITER_UI_SOURCES_HTML`` when set (strictly validated with
    dir-fd no-symlink/no-TOCTOU bounded reads), otherwise returns the packaged
    ``essay_ui/assets/sources.html`` bundle.
    """
    source_env = os.environ if env is None else env
    raw_override = source_env.get(UI_SOURCES_ENV_VAR)
    if raw_override is not None:
        if any(ch in raw_override for ch in ("\x00", "\n", "\r")):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} contains forbidden control characters")
        if raw_override.strip():
            override_path = resolve_sources_html_override(raw_override)
            return _read_override_html(override_path)

    raw = files("essay_ui").joinpath("assets", "sources.html").read_bytes()
    return _decode_bounded_html(raw, "essay_ui/assets/sources.html")
