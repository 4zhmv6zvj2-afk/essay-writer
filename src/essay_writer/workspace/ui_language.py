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

from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor, is_link
from essay_writer.workspace.setup_store import (
    beside_mirror_record_path,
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
_CTRL_CHAR_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]"
)

_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[ \t_\-]+")
_BAD_SEP_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t_\-]|[ \t_\-]$|[ \t_\-]{2,}")
_POSIX_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\.(?:utf-?8|big5(?:-?hkscs)?|gb(?:k|2312|18030)|ascii|iso-?8859-?\d{1,2}))?"
    r"(?:@(?:euro|latin|valencia|posix|c))?$"
)
_PAREN_REGION_RE: Final[re.Pattern[str]] = re.compile(
    r"\((香港|澳門|澳门|台灣|台湾|中國|中国|中國大陸|中国大陆|內地|内地|新加坡|"
    r"繁體|繁体|簡體|简体|traditional|simplified|"
    r"hk|mo|tw|cn|sg|uk|us|au|gb|ca|nz|ie|in|za|hong kong|taiwan|macau|macao|china|singapore|australia)\)$"
)
_PAREN_SCRIPT_HANT: Final[frozenset[str]] = frozenset({"traditional", "繁體", "繁体"})
_PAREN_SCRIPT_HANS: Final[frozenset[str]] = frozenset({"simplified", "簡體", "简体"})
_HANT_REGIONS: Final[frozenset[str]] = frozenset({"hk", "tw", "mo"})
_HANS_REGIONS: Final[frozenset[str]] = frozenset({"cn", "sg"})
_ZH_REGIONS: Final[frozenset[str]] = _HANT_REGIONS | _HANS_REGIONS
_HANT_PAREN_REGIONS: Final[frozenset[str]] = frozenset(
    {
        "香港",
        "澳門",
        "澳门",
        "台灣",
        "台湾",
        "hk",
        "mo",
        "tw",
        "hong kong",
        "taiwan",
        "macau",
        "macao",
    }
)
_HANS_PAREN_REGIONS: Final[frozenset[str]] = frozenset(
    {
        "中國",
        "中国",
        "中國大陸",
        "中国大陆",
        "內地",
        "内地",
        "新加坡",
        "cn",
        "sg",
        "china",
        "singapore",
    }
)
_EN_REGIONS: Final[frozenset[str]] = frozenset(
    {"au", "hk", "nz", "ca", "gb", "us", "sg", "ie", "uk", "in", "za"}
)
_EN_PAREN_REGIONS: Final[frozenset[str]] = _EN_REGIONS | frozenset(
    {"mo", "tw", "hong kong", "singapore", "australia"}
)

_EN_ALIASES: Final[frozenset[str]] = frozenset({"en", "english", "英文", "英語", "英语"})
_ZH_HK_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "zh",
        "chinese",
        "chinese-traditional",
        "traditional",
        "traditional-chinese",
        "繁體",
        "繁体",
        "繁體中文",
        "繁体中文",
        "正體",
        "正体",
        "正體中文",
        "正体中文",
        "中文",
        "香港中文",
    }
)
_YUE_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "yue",
        "cantonese",
        "hong-kong-cantonese",
        "粵語",
        "粤语",
        "廣東話",
        "广东话",
        "廣府話",
        "广府话",
        "香港廣東話",
        "香港广东话",
        "香港粵語",
        "香港粤语",
    }
)
_ZH_CN_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "chinese-simplified",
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


def _parse_bcp47_subtags(subtags: list[str]) -> UiLanguage | None:
    if not subtags or len(subtags) > 4:
        return None
    primary = subtags[0]
    rest = subtags[1:]

    if primary == "en":
        if not rest:
            return "en"
        if rest[0] == "latn":
            rest = rest[1:]
        if not rest:
            return "en"
        if len(rest) == 1 and rest[0] in _EN_REGIONS:
            return "en"
        return None

    if primary == "yue":
        if not rest:
            return "yue"
        if rest[0] in {"hant", "hans"}:
            rest = rest[1:]
        if not rest:
            return "yue"
        if len(rest) == 1 and rest[0] in _ZH_REGIONS:
            return "yue"
        return None

    if primary == "zh":
        if not rest:
            return "zh-HK"
        if rest[0] == "yue":
            tail = rest[1:]
            if tail and tail[0] in {"hant", "hans"}:
                tail = tail[1:]
            if not tail or (len(tail) == 1 and tail[0] in _ZH_REGIONS):
                return "yue"
            return None
        script: str | None = None
        if rest[0] in {"hant", "hans"}:
            script = rest[0]
            rest = rest[1:]
        region: str | None = None
        if rest:
            if len(rest) != 1 or rest[0] not in _ZH_REGIONS:
                return None
            region = rest[0]
        if script == "hant":
            return "zh-HK"
        if script == "hans":
            return "zh-CN"
        if region in _HANT_REGIONS:
            return "zh-HK"
        if region in _HANS_REGIONS:
            return "zh-CN"
        return None

    return None


def _unsupported_error() -> ValueError:
    supported = ", ".join(SUPPORTED_UI_LANGUAGES)
    return ValueError(f"Unsupported UI language. Choose one of: {supported}.")


def normalize_ui_language(raw: object, *, strict: bool = False) -> UiLanguage:
    """Normalize a raw language code or human alias into a canonical ``UiLanguage``.

    When ``strict=False``, missing, blank, non-string, or unrecognized values fall back
    quietly to ``"en"``. When ``strict=True``, anything outside the recognized aliases
    or structural BCP-47/POSIX locales raises ``ValueError`` naming the supported codes.
    """
    if not isinstance(raw, str):
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE
    if (
        "\x00" in raw
        or "\n" in raw
        or "\r" in raw
        or _CTRL_CHAR_RE.search(raw) is not None
        or len(raw) > _MAX_RAW_LANGUAGE_LEN
    ):
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE

    normalized = unicodedata.normalize("NFKC", raw).strip().casefold()
    if not normalized:
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE

    stripped_posix = _POSIX_SUFFIX_RE.sub("", normalized).strip()
    if not stripped_posix or _BAD_SEP_RE.search(stripped_posix):
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE

    paren_match = _PAREN_REGION_RE.search(stripped_posix)
    paren_region: str | None = None
    if paren_match is not None:
        paren_region = paren_match.group(1)
        stripped = stripped_posix[: paren_match.start()].strip()
    else:
        stripped = stripped_posix

    if not stripped or _BAD_SEP_RE.search(stripped):
        if strict:
            raise _unsupported_error()
        return DEFAULT_UI_LANGUAGE

    key = _SEP_RE.sub("-", stripped)

    if paren_region is not None:
        if key in {"zh", "中文", "chinese"}:
            if paren_region in _HANS_PAREN_REGIONS or paren_region in _PAREN_SCRIPT_HANS:
                return "zh-CN"
            if paren_region in _HANT_PAREN_REGIONS or paren_region in _PAREN_SCRIPT_HANT:
                return "zh-HK"
            if strict:
                raise _unsupported_error()
            return DEFAULT_UI_LANGUAGE
        if key in _EN_ALIASES:
            if paren_region in _EN_PAREN_REGIONS:
                return "en"
            if strict:
                raise _unsupported_error()
            return DEFAULT_UI_LANGUAGE
        if key in _ZH_HK_ALIASES:
            if paren_region not in _HANT_PAREN_REGIONS:
                if strict:
                    raise _unsupported_error()
                return DEFAULT_UI_LANGUAGE
        elif key in _ZH_CN_ALIASES:
            if paren_region not in _HANS_PAREN_REGIONS:
                if strict:
                    raise _unsupported_error()
                return DEFAULT_UI_LANGUAGE
        elif key in _YUE_ALIASES:
            if paren_region not in (_HANT_PAREN_REGIONS | _HANS_PAREN_REGIONS):
                if strict:
                    raise _unsupported_error()
                return DEFAULT_UI_LANGUAGE
        else:
            parsed_key = _parse_bcp47_subtags([tok for tok in _SEP_RE.split(stripped) if tok])
            if (
                (parsed_key == "en" and paren_region in _EN_PAREN_REGIONS)
                or (parsed_key == "zh-HK" and paren_region in _HANT_PAREN_REGIONS)
                or (parsed_key == "zh-CN" and paren_region in _HANS_PAREN_REGIONS)
                or (
                    parsed_key == "yue"
                    and paren_region in (_HANT_PAREN_REGIONS | _HANS_PAREN_REGIONS)
                )
            ):
                return parsed_key
            if strict:
                raise _unsupported_error()
            return DEFAULT_UI_LANGUAGE

    if key in _EN_ALIASES:
        return "en"
    if key in _ZH_HK_ALIASES:
        return "zh-HK"
    if key in _YUE_ALIASES:
        return "yue"
    if key in _ZH_CN_ALIASES:
        return "zh-CN"

    parsed = _parse_bcp47_subtags([tok for tok in _SEP_RE.split(stripped) if tok])
    if parsed is not None:
        return parsed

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
        | getattr(os, "O_BINARY", 0)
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
    if is_link(abs_path) or has_symlink_ancestor(abs_path):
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


def _sync_beside_mirror_ui_language(
    record_path: Path, data: dict[str, Any], lang: UiLanguage
) -> None:
    try:
        app_raw = data.get("app_path") or data.get("app")
        if not isinstance(app_raw, str) or not app_raw.strip() or "\x00" in app_raw:
            return
        app_path = Path(app_raw).expanduser()
        if not app_path.is_absolute():
            return
        if has_symlink_ancestor(app_path.parent / "setup.json"):
            return
        beside_record = beside_mirror_record_path(record_path, data)
        if beside_record is None:
            return
        if has_symlink_ancestor(beside_record) or beside_record.resolve() == record_path.resolve():
            return
        with setup_lock(beside_record):
            if has_symlink_ancestor(beside_record):
                return
            mirror_data = _read_regular_json_dict(beside_record)
            mirror_data["ui_language"] = lang
            replace_text(
                beside_record, json.dumps(mirror_data, indent=2, ensure_ascii=False) + "\n"
            )
    except (
        FileNotFoundError,
        OSError,
        UnicodeDecodeError,
        ValueError,
        RecursionError,
        RuntimeError,
        RepoSaveRefused,
    ):
        return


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
        _sync_beside_mirror_ui_language(record_path, data, lang)
    return lang
