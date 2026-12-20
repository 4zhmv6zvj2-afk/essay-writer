"""Persisted UI and popup language preference for Hong Kong and Chinese-speaking students.

Supports English (``en``), Hong Kong Traditional Chinese (``zh-HK``), Hong Kong
Cantonese (``yue``), and Simplified Chinese (``zh-CN``) for chat guidance and
native MCP Form Elicitation popups while compiled Word essays remain academic English.
"""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor
from essay_writer.workspace.setup_store import (
    canonical_record_path,
    ensure_setup_dir,
    setup_lock,
)

UiLanguage = Literal["en", "zh-HK", "yue", "zh-CN"]

DEFAULT_UI_LANGUAGE: Final[UiLanguage] = "en"
SUPPORTED_UI_LANGUAGES: Final[tuple[UiLanguage, ...]] = ("en", "zh-HK", "yue", "zh-CN")
ENV_UI_LANGUAGE: Final[str] = "ESSAY_WRITER_UI_LANGUAGE"
MAX_SETUP_JSON_BYTES: Final[int] = 256 * 1024
_MAX_RAW_LANGUAGE_LEN: Final[int] = 256

_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[ \t_\-]+")

_EN_ALIASES: Final[frozenset[str]] = frozenset(
    {"en", "en-gb", "en-us", "english", "英文", "英語", "英语"}
)
_ZH_HK_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "zh-hk",
        "zh-hant",
        "zh-tw",
        "traditional",
        "traditional-chinese",
        "繁體",
        "繁体",
        "繁體中文",
        "繁体中文",
        "中文",
    }
)
_YUE_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "yue",
        "yue-hk",
        "cantonese",
        "粵語",
        "粤语",
        "廣東話",
        "广东话",
        "香港廣東話",
    }
)
_ZH_CN_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "zh-cn",
        "zh-hans",
        "simplified",
        "simplified-chinese",
        "簡體",
        "简体",
        "簡體中文",
        "简体中文",
        "普通话",
        "普通話",
    }
)


def _unsupported_error() -> ValueError:
    supported = ", ".join(SUPPORTED_UI_LANGUAGES)
    return ValueError(f"Unsupported UI language. Choose one of: {supported}.")


def normalize_ui_language(raw: object, *, strict: bool = False) -> UiLanguage:
    """Normalize a raw language code or human alias into a canonical ``UiLanguage``.

    When ``strict=False``, missing, blank, non-string, or unrecognized values fall back
    quietly to ``"en"``. When ``strict=True``, anything outside the recognized aliases
    raises ``ValueError`` naming the supported codes.
    """
    if not isinstance(raw, str):
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE
    if "\x00" in raw or "\n" in raw or "\r" in raw or len(raw) > _MAX_RAW_LANGUAGE_LEN:
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE

    normalized = unicodedata.normalize("NFKC", raw).strip().casefold()
    if not normalized:
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE
    key = _SEP_RE.sub("-", normalized)

    if key in _EN_ALIASES:
        return "en"
    if key in _ZH_HK_ALIASES:
        return "zh-HK"
    if key in _YUE_ALIASES:
        return "yue"
    if key in _ZH_CN_ALIASES:
        return "zh-CN"

    if strict:
        raise _unsupported_error()
    return DEFAULT_UI_LANGUAGE


def _read_regular_json_dict(path: Path) -> dict[str, Any]:
    """Read a regular non-symlink JSON object from ``path`` via ``O_NOFOLLOW`` with a 256 KiB cap."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("Setup record must be a regular file.")
        if st.st_size > MAX_SETUP_JSON_BYTES:
            raise ValueError("Existing setup file exceeds the maximum supported size.")
        chunks: list[bytes] = []
        total = 0
        limit = MAX_SETUP_JSON_BYTES + 1
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
        if total > MAX_SETUP_JSON_BYTES:
            raise ValueError("Existing setup file exceeds the maximum supported size.")
    finally:
        os.close(fd)
    raw_text = b"".join(chunks).decode("utf-8")
    try:
        loaded = json.loads(raw_text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Existing setup file could not be read as valid JSON.") from exc
    if not isinstance(loaded, dict):
        raise ValueError("Existing setup file must contain a JSON object.")
    return loaded


def _refuse_symlink_record(record_path: Path) -> None:
    abs_path = Path(os.path.abspath(record_path))
    if abs_path.is_symlink() or has_symlink_ancestor(abs_path):
        raise OSError("Setup record path cannot be or sit inside a symbolic link.")


def load_ui_language() -> UiLanguage:
    """Resolve the active UI language from environment override, then saved setup, else ``en``."""
    env_raw = os.environ.get(ENV_UI_LANGUAGE)
    if env_raw is not None and env_raw.strip():
        try:
            return normalize_ui_language(env_raw, strict=True)
        except ValueError:
            pass

    record_path = canonical_record_path()
    try:
        _refuse_symlink_record(record_path)
        data = _read_regular_json_dict(record_path)
    except FileNotFoundError:
        return DEFAULT_UI_LANGUAGE
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return DEFAULT_UI_LANGUAGE
    return normalize_ui_language(data.get("ui_language"), strict=False)


def save_ui_language(raw: str) -> UiLanguage:
    """Validate and atomically persist ``ui_language`` inside ``setup.json``, preserving other keys."""
    lang = normalize_ui_language(raw, strict=True)
    record_path = canonical_record_path()
    refuse_repo_write(record_path)
    _refuse_symlink_record(record_path)

    with setup_lock(record_path):
        ensure_setup_dir(record_path.parent)
        _refuse_symlink_record(record_path)
        try:
            data = _read_regular_json_dict(record_path)
        except FileNotFoundError:
            data = {}
        data["ui_language"] = lang
        replace_text(record_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return lang
