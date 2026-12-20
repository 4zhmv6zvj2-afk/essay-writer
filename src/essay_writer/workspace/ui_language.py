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
from essay_writer.workspace.paths import has_symlink_ancestor, load_saved_setup
from essay_writer.workspace.setup_store import (
    canonical_record_path,
    ensure_setup_dir,
    setup_lock,
)

UiLanguage = Literal["en", "zh-HK", "yue", "zh-CN"]

DEFAULT_UI_LANGUAGE: Final[UiLanguage] = "en"
SUPPORTED_UI_LANGUAGES: Final[tuple[UiLanguage, ...]] = ("en", "zh-HK", "yue", "zh-CN")
ENV_UI_LANGUAGE: Final[str] = "ESSAY_WRITER_UI_LANGUAGE"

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
    if "\x00" in raw or "\n" in raw or "\r" in raw:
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
    """Read a regular non-symlink JSON object from ``path`` via ``O_NOFOLLOW``."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Setup record must be a regular file.")
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            raw_text = handle.read()
    finally:
        if fd >= 0:
            os.close(fd)
    try:
        loaded = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError("Existing setup file could not be read as valid JSON.") from exc
    if not isinstance(loaded, dict):
        raise ValueError("Existing setup file must contain a JSON object.")
    return loaded


def _refuse_symlink_record(record_path: Path) -> None:
    if record_path.is_symlink() or has_symlink_ancestor(record_path):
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
    if record_path.is_symlink() or has_symlink_ancestor(record_path):
        return DEFAULT_UI_LANGUAGE

    try:
        saved = load_saved_setup()
    except (OSError, UnicodeDecodeError, ValueError):
        return DEFAULT_UI_LANGUAGE

    if isinstance(saved, dict):
        return normalize_ui_language(saved.get("ui_language"), strict=False)

    if record_path.is_file():
        try:
            data = _read_regular_json_dict(record_path)
        except (OSError, UnicodeDecodeError, ValueError):
            return DEFAULT_UI_LANGUAGE
        return normalize_ui_language(data.get("ui_language"), strict=False)

    return DEFAULT_UI_LANGUAGE


def save_ui_language(raw: str) -> UiLanguage:
    """Validate and atomically persist ``ui_language`` inside ``setup.json``, preserving other keys."""
    lang = normalize_ui_language(raw, strict=True)
    record_path = canonical_record_path()
    refuse_repo_write(record_path)
    _refuse_symlink_record(record_path)

    with setup_lock(record_path):
        ensure_setup_dir(record_path.parent)
        _refuse_symlink_record(record_path)
        data: dict[str, Any] = {}
        if record_path.exists() or record_path.is_symlink():
            if not record_path.is_file():
                raise OSError("Setup record must be a regular file.")
            data = _read_regular_json_dict(record_path)
        data["ui_language"] = lang
        replace_text(record_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return lang
