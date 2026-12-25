"""Sanitization helpers and canonical delimiter patterns for ``writing-sheet.docx``."""

from __future__ import annotations

import re
from typing import Final

from essay_writer.student_voice import prose_for_surface
from essay_writer.word.docx_primitives import strip_control_and_bidi

ZERO_WIDTH_RE: Final[re.Pattern[str]] = re.compile(r"[\u200b\u200c\u200d\ufeff]")
INSTRUCTIONS_START_PATTERN: Final[str] = r"\[instructions\]"
INSTRUCTIONS_END_PATTERN: Final[str] = r"\[end\s*instructions\]"
GUIDE_START_PATTERN: Final[str] = r"\[section\s*guide\]"
GUIDE_END_PATTERN: Final[str] = r"\[end\s*section\s*guide\]"
DRAFT_LABEL_PATTERN: Final[str] = r"your\s*draft\s*[:：\ufe55]"
DRAFT_PLACEHOLDER_PATTERN: Final[str] = (
    r"\[type\s+or\s+click\s+dictate\s+here\s+to\s+write\s+this\s+section\.?\]"
)

WRITING_SHEET_MARKER_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(INSTRUCTIONS_START_PATTERN, re.IGNORECASE),
    re.compile(INSTRUCTIONS_END_PATTERN, re.IGNORECASE),
    re.compile(GUIDE_START_PATTERN, re.IGNORECASE),
    re.compile(GUIDE_END_PATTERN, re.IGNORECASE),
    re.compile(DRAFT_LABEL_PATTERN, re.IGNORECASE),
    re.compile(DRAFT_PLACEHOLDER_PATTERN, re.IGNORECASE),
)

_BANNED_TERMS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:gptzero|zerogpt|turnitin|grammarly|humanizer|quillbot|copyleaks|originality\.ai|pangram|ai-score)\b"
    r"|detector\s*%",
    re.IGNORECASE,
)
_SPACE_BEFORE_PUNCT: Final[re.Pattern[str]] = re.compile(r" +([.,;:])")


def strip_writing_sheet_markers(text: str) -> str:
    """Iteratively strip zero-width chars and writing-sheet delimiter markers to fixed point."""
    cleaned = ZERO_WIDTH_RE.sub("", text)
    while True:
        updated = cleaned
        for pattern in WRITING_SHEET_MARKER_PATTERNS:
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
    while True:
        updated = _BANNED_TERMS.sub("", cleaned)
        updated = strip_writing_sheet_markers(updated)
        updated = _SPACE_BEFORE_PUNCT.sub(r"\1", updated)
        updated = " ".join(updated.split()).strip()
        if updated == cleaned:
            break
        cleaned = updated
    if any(pattern.search(cleaned) for pattern in WRITING_SHEET_MARKER_PATTERNS):
        raise ValueError("Writing sheet text contains disallowed control markers.")
    return cleaned
