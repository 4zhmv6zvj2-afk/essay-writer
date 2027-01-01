"""Sanitization helpers and canonical delimiter patterns for ``writing-sheet.docx``."""

from __future__ import annotations

import re
from typing import Final

from essay_writer.domain.text_norm import ZERO_WIDTH_RE as ZERO_WIDTH_RE
from essay_writer.domain.text_norm import strip_control_and_bidi, strip_invisible_format_chars
from essay_writer.student_voice import prose_for_surface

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
_COMBINED_MARKER_RE: Final[re.Pattern[str]] = re.compile(
    "|".join(p.pattern for p in WRITING_SHEET_MARKER_PATTERNS),
    re.IGNORECASE,
)
_DRAFT_LABEL_RE: Final[re.Pattern[str]] = re.compile(DRAFT_LABEL_PATTERN, re.IGNORECASE)

_BANNED_TERMS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:gptzero|zerogpt|turnitin|grammarly|humanizer|quillbot|copyleaks|originality\.ai|pangram|ai-score)\b"
    r"|detector\s*%",
    re.IGNORECASE,
)
_DETECTOR_PERCENT_RE: Final[re.Pattern[str]] = re.compile(r"detector\s*%", re.IGNORECASE)
_DETECTOR_WORD_RE: Final[re.Pattern[str]] = re.compile(r"detector", re.IGNORECASE)
_ORIGINALITY_AI_RE: Final[re.Pattern[str]] = re.compile(r"\boriginality\.ai\b", re.IGNORECASE)
_ORIGINALITY_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\boriginality\b", re.IGNORECASE)
_SPACE_BEFORE_PUNCT: Final[re.Pattern[str]] = re.compile(r" +([.,;:])")
_MAX_SANITIZE_PASSES: Final[int] = 4


def strip_writing_sheet_markers(text: str) -> str:
    """Strip invisible format chars and writing-sheet delimiter markers in linear time."""
    cleaned = strip_invisible_format_chars(text)
    for _ in range(_MAX_SANITIZE_PASSES):
        updated = " ".join(_COMBINED_MARKER_RE.sub(" ", cleaned).split())
        if updated == cleaned:
            return cleaned
        cleaned = updated
    if _COMBINED_MARKER_RE.search(cleaned) is not None:
        if "[" in cleaned or "]" in cleaned:
            cleaned = cleaned.replace("[", " ").replace("]", " ")
        if _DRAFT_LABEL_RE.search(cleaned) is not None:
            cleaned = re.sub(r"draft", " ", cleaned, flags=re.IGNORECASE)
        cleaned = " ".join(_COMBINED_MARKER_RE.sub(" ", cleaned).split())
    return cleaned.strip()


def clean_writing_sheet_text(value: object) -> str:
    """Clean caller-supplied text for the student-facing Word writing sheet."""
    if not isinstance(value, str):
        return ""
    cleaned = strip_invisible_format_chars(strip_control_and_bidi(prose_for_surface(value, "word")))
    for _ in range(_MAX_SANITIZE_PASSES):
        updated = _BANNED_TERMS.sub(" ", cleaned)
        updated = strip_writing_sheet_markers(updated)
        updated = _SPACE_BEFORE_PUNCT.sub(r"\1", updated)
        updated = " ".join(updated.split()).strip()
        if updated == cleaned:
            break
        cleaned = updated
    else:
        cleaned = strip_writing_sheet_markers(cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        if _DETECTOR_PERCENT_RE.search(cleaned) is not None:
            cleaned = _DETECTOR_WORD_RE.sub(" ", cleaned)
        if _ORIGINALITY_AI_RE.search(cleaned) is not None:
            cleaned = _ORIGINALITY_WORD_RE.sub(" ", cleaned)
        cleaned = _BANNED_TERMS.sub(" ", cleaned)
        cleaned = strip_writing_sheet_markers(cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        if _DETECTOR_PERCENT_RE.search(cleaned) is not None:
            cleaned = _DETECTOR_WORD_RE.sub(" ", cleaned)
        if _ORIGINALITY_AI_RE.search(cleaned) is not None:
            cleaned = _ORIGINALITY_WORD_RE.sub(" ", cleaned)
        cleaned = _BANNED_TERMS.sub(" ", cleaned)
        cleaned = _SPACE_BEFORE_PUNCT.sub(r"\1", cleaned)
        cleaned = " ".join(cleaned.split()).strip()
    if any(pattern.search(cleaned) for pattern in WRITING_SHEET_MARKER_PATTERNS):
        raise ValueError("Writing sheet text contains disallowed control markers.")
    if _BANNED_TERMS.search(cleaned) is not None:
        raise ValueError("Writing sheet text contains disallowed detector terminology.")
    return cleaned


def clean_writing_sheet_multiline(value: object, *, max_chars: int = 4_000) -> str:
    """Clean a multiline guide paragraph for Word while preserving paragraph breaks."""
    if not isinstance(value, str):
        return ""
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [
        cleaned
        for raw_line in normalized.split("\n")
        if (cleaned := clean_writing_sheet_text(raw_line))
    ]
    return "\n".join(paragraphs)[:max_chars].rstrip()
