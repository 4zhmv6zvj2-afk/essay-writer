"""Packaged MCP App resource loader with hardened dev-time override handling."""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Final

UI_SOURCES_URI: Final[str] = "ui://essay-writer/sources.html"
UI_SOURCES_MIME: Final[str] = "text/html;profile=mcp-app"
UI_SOURCES_ENV_VAR: Final[str] = "ESSAY_WRITER_UI_SOURCES_HTML"
MAX_UI_HTML_BYTES: Final[int] = 10 * 1024 * 1024 - 1
OS_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})

_ALLOWED_HTML_SUFFIXES: Final[frozenset[str]] = frozenset({".html", ".htm"})
_READ_CHUNK_BYTES: Final[int] = 64 * 1024


def _os_error_reason(exc: OSError) -> str:
    if isinstance(exc.errno, int):
        return os.strerror(exc.errno)
    return "OS error"


def _refuse_symlink_chain(path: Path) -> None:
    cur = path
    while True:
        is_os_root_link = (
            cur.is_absolute()
            and cur.parent == cur.parent.parent
            and cur.name in OS_ROOT_SYMLINK_NAMES
        )
        if cur.is_symlink() and not is_os_root_link:
            raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink")
        if cur.parent == cur:
            break
        cur = cur.parent


def resolve_sources_html_override(raw_path: str) -> Path:
    """Validate and return an absolute non-symlink HTML override path."""
    if not isinstance(raw_path, str):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must be a string path")
    if any(ch in raw_path for ch in ("\x00", "\n", "\r")):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} contains forbidden control characters")
    candidate = raw_path.strip()
    if not candidate:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot be empty")
    if candidate.endswith("/"):
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a file, not a directory")
    if "~" in candidate:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must not use '~' expansion")
    path = Path(candidate)
    if not path.is_absolute():
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must be an absolute path")
    if ".." in path.parts:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must not contain '..' path segments")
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


def _open_override_fd(path: Path) -> int:
    parts = [p for p in path.parts if p and p != "/"]
    if not parts:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a regular file")
    dir_parts = parts[:-1]
    leaf = parts[-1]
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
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
