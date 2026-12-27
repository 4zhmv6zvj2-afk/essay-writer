"""Shared zero-I/O coercion, normalization, and serialization helpers for view models."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from typing import Any, Final

from essay_ui.activity_text import strip_control_and_bidi

_UI_LANGUAGE_CANONICAL: Final[dict[str, str]] = {
    "en": "en",
    "zh-hk": "zh-HK",
    "yue": "zh-HK",
    "zh-cn": "zh-CN",
}


def as_mapping(value: object) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    mapped = to_dict() if callable(to_dict) else None
    return mapped if isinstance(mapped, Mapping) else None


def as_seq(value: object) -> Sequence[Any]:
    return () if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) else value


def raw_str(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def clean_str(value: object, default: str = "") -> str:
    return strip_control_and_bidi(value) if isinstance(value, str) else default


_VALID_ARCHIVE_REASONS: Final[frozenset[str]] = frozenset({"compiled", "superseded"})
_HEX_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-f]{8,}\Z")


def short_hex_sha(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if _HEX_PREFIX_RE.match(cleaned):
        return cleaned[:8]
    return ""


def clean_archive_reason(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = strip_control_and_bidi(value).strip().lower()
    return cleaned if cleaned in _VALID_ARCHIVE_REASONS else None


def clean_opt_str(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = strip_control_and_bidi(value).strip()
    return stripped or None


def clean_str_tuple(value: object) -> tuple[str, ...]:
    out: list[str] = []
    for item in as_seq(value):
        if isinstance(item, str):
            text = strip_control_and_bidi(item).strip()
            if text:
                out.append(text)
    return tuple(out)


def clean_text(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = " ".join(strip_control_and_bidi(raw).split()).strip()
    return f"{cleaned[: max_chars - 1].rstrip()}…" if len(cleaned) > max_chars else cleaned


def clean_optional_text(raw: object, *, max_chars: int) -> str | None:
    return clean_text(raw, max_chars=max_chars) or None


def clean_id(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    return strip_control_and_bidi(raw).strip()[:max_chars]


def clean_int(
    raw: object,
    *,
    min_value: int = 0,
    max_value: int | None = None,
    strict_type: bool = False,
) -> int | None:
    if strict_type:
        if type(raw) is not int:
            return None
    elif isinstance(raw, bool) or not isinstance(raw, int):
        return None
    if raw < min_value or (max_value is not None and raw > max_value):
        return None
    return raw


def clean_enum(raw: object, valid: frozenset[str], default: str) -> str:
    if isinstance(raw, str):
        cleaned = strip_control_and_bidi(raw).strip().lower()
        if cleaned in valid:
            return cleaned
    return default


def normalize_ui_language(raw: object) -> str:
    if not isinstance(raw, str) or len(raw) > 256:
        return "en"
    cleaned = strip_control_and_bidi(raw).strip().lower()
    return _UI_LANGUAGE_CANONICAL.get(cleaned, "en")


def has_float_value(value: object, *, max_depth: int = 32) -> bool:
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        cur, depth = stack.pop()
        if isinstance(cur, float):
            return True
        if isinstance(cur, Mapping):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            for k, v in cur.items():
                stack.append((k, next_depth))
                stack.append((v, next_depth))
        elif isinstance(cur, (list, tuple, set, frozenset)):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            for item in cur:
                stack.append((item, next_depth))
        elif is_dataclass(cur) and not isinstance(cur, type):
            if depth >= max_depth:
                return True
            next_depth = depth + 1
            for f in fields(cur):
                stack.append((getattr(cur, f.name), next_depth))
    return False


def _serialize_value(val: Any) -> Any:
    if isinstance(val, tuple):
        return [_serialize_value(x) for x in val]
    to_dict = getattr(val, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    if is_dataclass(val) and not isinstance(val, type):
        return dataclass_to_dict(val)
    if isinstance(val, Mapping):
        return dict(val)
    return val


def dataclass_to_dict(obj: Any) -> dict[str, Any]:
    return {f.name: _serialize_value(getattr(obj, f.name)) for f in fields(obj)}
