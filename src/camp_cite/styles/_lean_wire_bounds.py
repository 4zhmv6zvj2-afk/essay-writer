"""Style-blind Lean 4 wire text sanitization, BCE detection, and payload bounds."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Final

from camp_cite.coerce import FORBIDDEN_CONTROL_RANGE, strip_control_and_bidi
from camp_cite.model import PartialDate

__all__ = [
    "LeanWireBoundsError",
    "WIRE_MAX_BYTES",
    "WIRE_MAX_DEPTH",
    "WIRE_MAX_ELEMENTS",
    "WIRE_MAX_STRING_LEN",
    "WIRE_MAX_TITLE_CHARS",
    "WIRE_MAX_TOTAL_CLUSTER_ITEMS",
    "clean_field_text",
    "is_bce_date",
    "sanitize_clean_text",
    "validate_wire_bounds",
]

WIRE_MAX_BYTES: Final[int] = 1_048_576
WIRE_MAX_DEPTH: Final[int] = 32
WIRE_MAX_ELEMENTS: Final[int] = 1_024
WIRE_MAX_STRING_LEN: Final[int] = 16_384
WIRE_MAX_TITLE_CHARS: Final[int] = 4_096
WIRE_MAX_TOTAL_CLUSTER_ITEMS: Final[int] = 4_096

_FORBIDDEN_CLEAN_TEXT_RE: Final[re.Pattern[str]] = re.compile(
    rf"[\x00-\x1f{FORBIDDEN_CONTROL_RANGE}]"
)
_BCE_ERA_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:BCE|BC)\b", re.IGNORECASE)


class LeanWireBoundsError(ValueError):
    """Raised before invoking ``camp-cite-cli`` when a request exceeds wire bounds."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def sanitize_clean_text(text: str) -> str:
    """Normalize text to NFC and strip C0, DEL/C1, and BiDi control characters."""
    if not text:
        return ""
    return _FORBIDDEN_CLEAN_TEXT_RE.sub("", unicodedata.normalize("NFC", text))


def clean_field_text(text: str) -> str:
    """Collapse internal whitespace runs after NFC normalization and control stripping."""
    if not text:
        return ""
    collapsed = " ".join(strip_control_and_bidi(text).split())
    return sanitize_clean_text(collapsed).strip()


def is_bce_date(date: PartialDate | None, raw_year: str = "") -> bool:
    """True when a PartialDate or raw year string represents a BCE/BC or non-positive year."""
    if date is not None:
        if date.year is not None and date.year <= 0:
            return True
        if date.raw and _BCE_ERA_RE.search(date.raw) is not None:
            return True
    return bool(raw_year and _BCE_ERA_RE.search(raw_year) is not None)


def _walk_wire_bounds(value: object, depth: int) -> None:
    if depth > WIRE_MAX_DEPTH:
        raise LeanWireBoundsError(
            f"Wire payload nesting depth exceeds limit ({WIRE_MAX_DEPTH}).",
            code="DEPTH_EXCEEDED",
        )
    if isinstance(value, str):
        if len(value) > WIRE_MAX_STRING_LEN:
            raise LeanWireBoundsError(
                f"Wire string length {len(value)} exceeds limit ({WIRE_MAX_STRING_LEN}).",
                code="STRING_TOO_LONG",
            )
        return
    if isinstance(value, list):
        if len(value) > WIRE_MAX_ELEMENTS:
            raise LeanWireBoundsError(
                f"Wire array length {len(value)} exceeds limit ({WIRE_MAX_ELEMENTS}).",
                code="COLLECTION_TOO_LARGE",
            )
        for elem in value:
            _walk_wire_bounds(elem, depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > WIRE_MAX_ELEMENTS:
            raise LeanWireBoundsError(
                f"Wire object size {len(value)} exceeds limit ({WIRE_MAX_ELEMENTS}).",
                code="COLLECTION_TOO_LARGE",
            )
        for k, v in value.items():
            if isinstance(k, str) and len(k) > WIRE_MAX_STRING_LEN:
                raise LeanWireBoundsError(
                    f"Wire key length {len(k)} exceeds limit ({WIRE_MAX_STRING_LEN}).",
                    code="STRING_TOO_LONG",
                )
            _walk_wire_bounds(v, depth + 1)


def _check_title_char_count(title_val: object, key: str) -> None:
    if isinstance(title_val, str):
        count = len(title_val)
    elif isinstance(title_val, list):
        count = sum(
            len(tok["text"])
            for tok in title_val
            if isinstance(tok, Mapping) and isinstance(tok.get("text"), str)
        )
    else:
        return
    if count > WIRE_MAX_TITLE_CHARS:
        raise LeanWireBoundsError(
            f"Record {key} length {count} exceeds limit ({WIRE_MAX_TITLE_CHARS}).",
            code="STRING_TOO_LONG",
        )


def _validate_document_semantic_bounds(document: Mapping[str, Any]) -> None:
    records = document.get("records")
    if isinstance(records, list):
        for rec in records:
            if not isinstance(rec, Mapping):
                continue
            for title_key in ("title", "originalTitle", "shortTitle"):
                _check_title_char_count(rec.get(title_key), title_key)
    clusters = document.get("clusters")
    if isinstance(clusters, list):
        total_items = sum(
            len(cl["items"])
            for cl in clusters
            if isinstance(cl, Mapping) and isinstance(cl.get("items"), list)
        )
        if total_items > WIRE_MAX_TOTAL_CLUSTER_ITEMS:
            raise LeanWireBoundsError(
                f"Total cluster item count {total_items} exceeds limit ({WIRE_MAX_TOTAL_CLUSTER_ITEMS}).",
                code="COLLECTION_TOO_LARGE",
            )


def validate_wire_bounds(document: Mapping[str, Any]) -> bytes:
    """Validate Lean wire bounds and return UTF-8 JSON bytes."""
    _walk_wire_bounds(document, 1)
    _validate_document_semantic_bounds(document)
    encoded = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > WIRE_MAX_BYTES:
        raise LeanWireBoundsError(
            f"Wire payload size {len(encoded)} bytes exceeds limit ({WIRE_MAX_BYTES}).",
            code="INPUT_TOO_LARGE",
        )
    return encoded
