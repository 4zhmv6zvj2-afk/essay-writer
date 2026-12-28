"""Typed coercion and serialization helpers for CTR 13th optional SourceCard fields."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, TypedDict

from camp_cite.model import SourceCard


class CtrOptionalFields(TypedDict):
    """Typed kwargs for the seven CTR 13th optional fields on ``SourceCard``."""

    ctr_section: str
    original_language: str
    reprint_note: str
    medium: str
    recipient: str
    description: str
    in_text_only: bool


_CTR_TEXT_SPECS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    ("ctr_section", ("ctr_section", "ctrSection"), 40),
    ("original_language", ("original_language", "originalLanguage"), 80),
    ("reprint_note", ("reprint_note", "reprintNote"), 240),
    ("medium", ("medium",), 120),
    ("recipient", ("recipient",), 240),
    ("description", ("description",), 1000),
)

_EXTENDED_TEXT_ATTRS: tuple[str, ...] = (
    "handle",
    "translated_title",
    "part_label",
    "jurisdiction",
    "legal_citation",
    "court",
    "ctr_section",
    "original_language",
    "reprint_note",
    "medium",
    "recipient",
    "description",
)


def apply_extended_and_ctr_fields(card: SourceCard, out: dict[str, Any]) -> None:
    """Populate extended handbook and CTR 13th optional fields on a serialized mapping."""
    for attr in _EXTENDED_TEXT_ATTRS:
        val = str(getattr(card, attr)).strip()
        if val:
            out[attr] = val
    if card.descriptors:
        out["descriptors"] = list(card.descriptors)
    if card.in_text_only:
        out["in_text_only"] = True


def _first_sanitized(
    source: Mapping[str, Any],
    keys: tuple[str, ...],
    max_len: int,
    *,
    clean_scalar_fn: Callable[[object], str],
    sanitize_fn: Callable[..., str],
) -> str:
    for key in keys:
        val = sanitize_fn(clean_scalar_fn(source.get(key)), max_len=max_len)
        if val:
            return val
    return ""


def extract_ctr_optional_fields(
    source: Mapping[str, Any],
    *,
    clean_scalar_fn: Callable[[object], str],
    sanitize_fn: Callable[..., str],
    is_truthy_fn: Callable[[object], bool],
) -> CtrOptionalFields:
    """Coerce snake_case and camelCase CTR 13th optional fields from a mapping."""
    values: dict[str, str] = {
        field_name: _first_sanitized(
            source,
            aliases,
            max_len,
            clean_scalar_fn=clean_scalar_fn,
            sanitize_fn=sanitize_fn,
        )
        for field_name, aliases, max_len in _CTR_TEXT_SPECS
    }
    in_text_raw = source.get("in_text_only")
    if in_text_raw is None:
        in_text_raw = source.get("inTextOnly")
    return {
        "ctr_section": values["ctr_section"],
        "original_language": values["original_language"],
        "reprint_note": values["reprint_note"],
        "medium": values["medium"],
        "recipient": values["recipient"],
        "description": values["description"],
        "in_text_only": is_truthy_fn(in_text_raw),
    }
