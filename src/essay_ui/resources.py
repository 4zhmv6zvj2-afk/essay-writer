"""Packaged MCP App resource loader with hardened dev-time override handling."""

from __future__ import annotations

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


def _refuse_symlink_chain(path: Path) -> None:
    cur = path
    while True:
        is_os_root_link = (
            cur.is_absolute()
            and cur.parent == cur.parent.parent
            and cur.name in OS_ROOT_SYMLINK_NAMES
        )
        if cur.is_symlink() and not is_os_root_link:
            raise ValueError(
                f"{UI_SOURCES_ENV_VAR} cannot traverse a symlink ({cur.name or str(cur)})"
            )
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


def _decode_bounded_html(raw: bytes, label: str) -> str:
    if not raw:
        raise ValueError(f"{label} is empty")
    if len(raw) > MAX_UI_HTML_BYTES:
        raise ValueError(f"{label} exceeds the {MAX_UI_HTML_BYTES}-byte limit")
    try:
        return raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label} is not valid UTF-8: {exc}") from exc


def _read_override_html(path: Path) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ValueError(f"{UI_SOURCES_ENV_VAR} cannot be opened safely: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{UI_SOURCES_ENV_VAR} must point to a regular file")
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
        raise ValueError(f"{UI_SOURCES_ENV_VAR} could not be read: {exc}") from exc
    finally:
        os.close(fd)
    return _decode_bounded_html(b"".join(chunks), UI_SOURCES_ENV_VAR)


def load_sources_html(*, env: Mapping[str, str] | None = None) -> str:
    """Return the Sources & Citations MCP App HTML document.

    Reads ``ESSAY_WRITER_UI_SOURCES_HTML`` when set (strictly validated with
    no-symlink/no-TOCTOU bounded reads), otherwise returns the packaged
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
