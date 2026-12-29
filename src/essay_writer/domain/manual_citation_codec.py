"""Pure, zero-I/O normalization, validation, and digesting for manual citations."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from essay_writer.domain.ir_primitives import (
    SOURCE_ID_RE,
    content_sha256,
    normalize_referencing_style,
)
from essay_writer.domain.text_norm import (
    BIDI_AND_CONTROL_TRANS,
    strip_control_and_bidi,
    strip_invisible_format_chars,
)

MANUAL_CITATIONS_META_KEY: Final[str] = "manual_citations"
REVIEW_MANUAL_CITATIONS_DIGEST_KEY: Final[str] = "review_verdict_manual_citations_sha256"
DRAFT_APPROVED_MANUAL_DIGEST_KEY: Final[str] = "draft_approved_manual_citations_sha256"
MANUAL_CITATIONS_INVALIDATED_SENTINEL: Final[str] = "__invalidated__"

MAX_MANUAL_IN_TEXT_CHARS: Final[int] = 200
MAX_MANUAL_REFERENCE_CHARS: Final[int] = 2_000
MAX_MANUAL_ENTRIES_TOTAL: Final[int] = 500

_FORBIDDEN_MARKER_ID_RE: Final[re.Pattern[str]] = re.compile(r"@S\d+", re.IGNORECASE)
_FORBIDDEN_RAW_XML_RE: Final[re.Pattern[str]] = re.compile(r"<w:", re.IGNORECASE)


def _strip_manual_unsafe_chars(text: str) -> str:
    cleaned = strip_invisible_format_chars(text)
    cleaned = cleaned.translate(BIDI_AND_CONTROL_TRANS)
    return strip_control_and_bidi(cleaned)


def _check_forbidden_syntax(value: str, label: str) -> None:
    if (
        _FORBIDDEN_MARKER_ID_RE.search(value) is not None
        or "[@" in value
        or "[" in value
        or "]" in value
    ):
        raise ValueError(f"{label} cannot contain citation marker syntax (@S#, [, or ]).")
    if _FORBIDDEN_RAW_XML_RE.search(value) is not None:
        raise ValueError(f"{label} cannot contain raw Word XML tags.")


def normalize_manual_citation(
    in_text: object,
    reference_text: object,
    *,
    clear: bool = False,
) -> tuple[str, str] | None:
    """Validate and sanitize a manual citation pair, returning ``None`` when clearing."""
    if not isinstance(clear, bool):
        raise ValueError("clear must be true or false.")
    if clear:
        return None
    if in_text is None:
        raw_in = ""
    elif isinstance(in_text, str):
        raw_in = in_text
    else:
        raise ValueError("In-text citation must be plain text.")
    if reference_text is None:
        raw_ref = ""
    elif isinstance(reference_text, str):
        raw_ref = reference_text
    else:
        raise ValueError("Reference list entry must be plain text.")

    clean_in = " ".join(_strip_manual_unsafe_chars(raw_in).split()).strip()
    clean_ref = (
        _strip_manual_unsafe_chars(raw_ref).replace("\r\n", "\n").replace("\r", "\n").strip()
    )

    if not clean_in and not clean_ref:
        return None
    if not clean_in or not clean_ref:
        raise ValueError(
            "Fill in both the in-text citation and reference list entry, or leave both blank to clear."
        )

    if len(clean_in) > MAX_MANUAL_IN_TEXT_CHARS:
        raise ValueError(
            f"Keep the in-text citation at {MAX_MANUAL_IN_TEXT_CHARS} characters or fewer."
        )
    if len(clean_ref) > MAX_MANUAL_REFERENCE_CHARS:
        raise ValueError(
            f"Keep the reference list entry at {MAX_MANUAL_REFERENCE_CHARS:,} characters or fewer."
        )

    _check_forbidden_syntax(clean_in, "In-text citation")
    _check_forbidden_syntax(clean_ref, "Reference list entry")
    return clean_in, clean_ref


def normalize_manual_citations_map(
    raw: object,
) -> dict[str, dict[str, dict[str, str]]]:
    """Normalize a stored ``manual_citations`` mapping into deterministic sorted dicts."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, dict[str, dict[str, str]]] = {}
    total = 0
    for raw_sid in sorted(k for k in raw if isinstance(k, str)):
        sid = raw_sid.strip()
        if not SOURCE_ID_RE.fullmatch(sid):
            continue
        styles_raw = raw.get(raw_sid)
        if not isinstance(styles_raw, Mapping):
            continue
        clean_styles: dict[str, dict[str, str]] = {}
        for raw_style in sorted(k for k in styles_raw if isinstance(k, str)):
            if total >= MAX_MANUAL_ENTRIES_TOTAL:
                break
            try:
                canon_style = normalize_referencing_style(raw_style)
            except (TypeError, ValueError):
                continue
            entry_raw = styles_raw.get(raw_style)
            if not isinstance(entry_raw, Mapping):
                continue
            try:
                pair = normalize_manual_citation(
                    entry_raw.get("in_text"),
                    entry_raw.get("reference_text"),
                )
            except ValueError:
                continue
            if pair is None:
                continue
            clean_styles[canon_style] = {
                "in_text": pair[0],
                "reference_text": pair[1],
            }
            total += 1
        if clean_styles:
            out[sid] = dict(sorted(clean_styles.items()))
    return dict(sorted(out.items()))


def manual_citations_digest(
    manual_map: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
) -> str:
    """Return ``''`` when empty (pre-Phase-B compatible), else canonical SHA-256 hex digest."""
    if not manual_map:
        return ""
    normalized = normalize_manual_citations_map(manual_map)
    return content_sha256(normalized) if normalized else ""
