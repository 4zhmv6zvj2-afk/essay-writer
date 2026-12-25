"""Sanitization helpers for student-facing ``writing-sheet.docx`` generation."""

from __future__ import annotations

import re
from typing import Final

from essay_writer.student_voice import prose_for_surface
from essay_writer.word.docx_primitives import strip_control_and_bidi

_BANNED_TERMS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:gptzero|zerogpt|turnitin|grammarly|humanizer|quillbot|copyleaks|originality\.ai|pangram|ai-score)\b"
    r"|detector\s*%",
    re.IGNORECASE,
)
_SPACE_BEFORE_PUNCT: Final[re.Pattern[str]] = re.compile(r" +([.,;:])")
_ZERO_WIDTH_RE: Final[re.Pattern[str]] = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_WRITING_SHEET_MARKER_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\[instructions\]", re.IGNORECASE),
    re.compile(r"\[end\s*instructions\]", re.IGNORECASE),
    re.compile(r"\[section\s*guide\]", re.IGNORECASE),
    re.compile(r"\[end\s*section\s*guide\]", re.IGNORECASE),
    re.compile(r"your\s*draft\s*[:：\ufe55]", re.IGNORECASE),
    re.compile(
        r"\[type\s+or\s+click\s+dictate\s+here\s+to\s+write\s+this\s+section\.?\]",
        re.IGNORECASE,
    ),
)
_MAX_MARKER_STRIP_PASSES: Final[int] = 16


def strip_writing_sheet_markers(text: str) -> str:
    """Iteratively strip zero-width chars and writing-sheet delimiter markers."""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    for _ in range(_MAX_MARKER_STRIP_PASSES):
        updated = cleaned
        for pattern in _WRITING_SHEET_MARKER_PATTERNS:
            updated = pattern.sub(" ", updated)
        updated = " ".join(updated.split())
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned.strip()


def clean_writing_sheet_text(value: object) -> str:
    """Clean caller-supplied text for the student-facing Word writing sheet."""
    if not isinstance(value, str):
        return ""
    cleaned = strip_control_and_bidi(prose_for_surface(value, "word"))
    cleaned = _BANNED_TERMS.sub("", cleaned)
    cleaned = strip_writing_sheet_markers(cleaned)
    cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
    return cleaned.strip()
