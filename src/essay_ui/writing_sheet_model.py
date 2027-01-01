"""Pure, zero-I/O view model for the in-app Writing Sheet tab."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_enum,
    clean_id,
    clean_int,
    dataclass_to_dict,
    normalize_ui_language,
)
from essay_ui.activity_text import BIDI_CONTROL_CHARS, sanitize_student_text

WRITING_SHEET_VIEW_SCHEMA_VERSION: Final[int] = 1
WritingSheetStatus = Literal["pending", "imported", "skipped"]

_VALID_STATUSES: Final[frozenset[str]] = frozenset({"pending", "imported", "skipped"})

MAX_EXCERPT_CHARS: Final[int] = 500
MAX_SUMMARY_CHARS: Final[int] = 400
MAX_GOAL_CHARS: Final[int] = 4_000
MAX_GUIDE_PARAGRAPH_CHARS: Final[int] = 4_000
MAX_HEADING_CHARS: Final[int] = 600
MAX_TITLE_CHARS: Final[int] = 600
MAX_CITATION_CHARS: Final[int] = 120
MAX_PAGE_CHARS: Final[int] = 40
MAX_SECTION_ID_CHARS: Final[int] = 128
MAX_SOURCE_ID_CHARS: Final[int] = 40
MAX_SOURCES_PER_POINT: Final[int] = 8
MAX_NOTE_TEXT_CHARS: Final[int] = 8_000
MAX_EMPTY_REASON_CHARS: Final[int] = 300

_WORD_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]|[A-Za-z0-9]+(?:['\u2019\-][A-Za-z0-9]+)*"
)


def _sanitize_multiline_note(raw: object, *, max_chars: int = MAX_NOTE_TEXT_CHARS) -> str:
    """Strip C0/C1/bidi controls while preserving line breaks inside student notes."""
    if not isinstance(raw, str):
        return ""
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    kept = "".join(
        ch
        for ch in normalized
        if ch in ("\n", "\t")
        or (
            ord(ch) > 0x1F
            and ord(ch) != 0x7F
            and not (0x80 <= ord(ch) <= 0x9F)
            and ch not in BIDI_CONTROL_CHARS
        )
    )
    lines = [line.rstrip() for line in kept.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    result = "\n".join(lines)
    if len(result) > max_chars:
        return result[:max_chars]
    return result


def count_note_words(text: str) -> int:
    """Count words deterministically for English/Latin tokens and CJK characters."""
    if not text:
        return 0
    return len(_WORD_TOKEN_RE.findall(text))


def recommended_point_count(target_words: int | None) -> int | None:
    """Return the guided Writing Sheet point count (2-6) for target_words."""
    if isinstance(target_words, bool) or not isinstance(target_words, int) or target_words <= 0:
        return None
    if target_words <= 1500:
        return 2
    if target_words <= 3500:
        return 3
    if target_words <= 5500:
        return 4
    if target_words <= 7500:
        return 5
    return 6


def _clean_single_line(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    return sanitize_student_text(raw, max_chars=max_chars)


def _sanitize_guide_paragraph(raw: object, *, max_chars: int = MAX_GUIDE_PARAGRAPH_CHARS) -> str:
    if not isinstance(raw, str):
        return ""
    bounded = raw[: max(max_chars * 4, 16_384)].replace("\r\n", "\n").replace("\r", "\n")
    paragraphs: list[str] = []
    previous_blank = False
    for raw_line in bounded.split("\n"):
        cleaned = sanitize_student_text(raw_line, max_chars=max_chars)
        if not cleaned:
            if paragraphs and not previous_blank:
                paragraphs.append("")
                previous_blank = True
            continue
        paragraphs.append(cleaned)
        previous_blank = False
    while paragraphs and not paragraphs[-1]:
        paragraphs.pop()
    result = "\n".join(paragraphs)
    if len(result) > max_chars:
        return result[:max_chars].rstrip()
    return result


def _clean_optional_page(raw: object) -> str | None:
    return clean_id(raw, max_chars=MAX_PAGE_CHARS).rstrip() or None


def _coerce_status(raw: object) -> WritingSheetStatus:
    cleaned = clean_enum(raw, _VALID_STATUSES, "pending")
    if cleaned == "imported":
        return "imported"
    if cleaned == "skipped":
        return "skipped"
    return "pending"


@dataclass(frozen=True)
class WritingSheetSourceRef:
    source_id: str
    short_citation: str
    title: str
    page: str | None
    excerpt: str
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class WritingSheetPoint:
    section_id: str
    heading: str
    target_words: int
    goal: str
    sources: tuple[WritingSheetSourceRef, ...]
    note_text: str
    word_count: int
    heading_subtitle: str = ""
    guide_paragraph: str = ""
    guide_is_fallback: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "heading": self.heading,
            "heading_subtitle": self.heading_subtitle,
            "target_words": self.target_words,
            "goal": self.goal,
            "guide_paragraph": self.guide_paragraph,
            "guide_is_fallback": self.guide_is_fallback,
            "sources": [src.to_dict() for src in self.sources],
            "note_text": self.note_text,
            "word_count": self.word_count,
        }


@dataclass(frozen=True)
class WritingSheetViewPayload:
    schema_version: int
    ui_language: str
    active_essay_id: str | None
    essay_title: str
    phase: str
    read_only: bool
    plan_approved: bool
    can_edit: bool
    writing_sheet_status: WritingSheetStatus
    recommended_points: int | None
    target_words: int | None
    has_draft: bool
    saved_note_count: int
    total_note_words: int
    points: tuple[WritingSheetPoint, ...]
    empty_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


def _coerce_source_ref(item: object) -> WritingSheetSourceRef | None:
    m = as_mapping(item)
    if m is None:
        return None
    sid = clean_id(m.get("source_id"), max_chars=MAX_SOURCE_ID_CHARS)
    if not sid:
        return None
    return WritingSheetSourceRef(
        source_id=sid,
        short_citation=_clean_single_line(m.get("short_citation"), max_chars=MAX_CITATION_CHARS)
        or sid,
        title=_clean_single_line(m.get("title"), max_chars=MAX_TITLE_CHARS),
        page=_clean_optional_page(m.get("page")),
        excerpt=_clean_single_line(m.get("excerpt"), max_chars=MAX_EXCERPT_CHARS),
        summary=_clean_single_line(m.get("summary"), max_chars=MAX_SUMMARY_CHARS),
    )


def _coerce_point(item: object) -> WritingSheetPoint | None:
    m = as_mapping(item)
    if m is None:
        return None
    sec_id = clean_id(m.get("section_id"), max_chars=MAX_SECTION_ID_CHARS)
    if not sec_id:
        return None
    heading = _clean_single_line(m.get("heading"), max_chars=MAX_HEADING_CHARS) or sec_id
    heading_subtitle = _clean_single_line(m.get("heading_subtitle"), max_chars=MAX_HEADING_CHARS)
    if heading_subtitle == heading:
        heading_subtitle = ""
    raw_target = m.get("target_words", 0)
    target_val = (
        int(raw_target)
        if not isinstance(raw_target, bool)
        and isinstance(raw_target, (int, float))
        and raw_target > 0
        else 0
    )
    goal = _clean_single_line(m.get("goal"), max_chars=MAX_GOAL_CHARS)
    guide_paragraph = _sanitize_guide_paragraph(
        m.get("guide_paragraph"), max_chars=MAX_GUIDE_PARAGRAPH_CHARS
    )
    guide_is_fallback = bool(m.get("guide_is_fallback", False)) if guide_paragraph else False
    sources_out: list[WritingSheetSourceRef] = []
    seen_sids: set[str] = set()
    for raw_src in as_seq(m.get("sources")):
        coerced = _coerce_source_ref(raw_src)
        if coerced is None or coerced.source_id in seen_sids:
            continue
        seen_sids.add(coerced.source_id)
        sources_out.append(coerced)
        if len(sources_out) >= MAX_SOURCES_PER_POINT:
            break
    note_text = _sanitize_multiline_note(m.get("note_text"), max_chars=MAX_NOTE_TEXT_CHARS)
    return WritingSheetPoint(
        section_id=sec_id,
        heading=heading,
        heading_subtitle=heading_subtitle,
        target_words=target_val,
        goal=goal,
        sources=tuple(sources_out),
        note_text=note_text,
        word_count=count_note_words(note_text),
        guide_paragraph=guide_paragraph,
        guide_is_fallback=guide_is_fallback,
    )


def build_writing_sheet_view(
    *,
    ui_language: str = "en",
    active_essay_id: str | None = None,
    essay_title: str = "",
    phase: str = "",
    read_only: bool = False,
    plan_approved: bool = False,
    writing_sheet_status: WritingSheetStatus | str = "pending",
    recommended_points: int | None = None,
    target_words: int | None = None,
    has_draft: bool = False,
    saved_note_count: int = 0,
    points: Sequence[WritingSheetPoint | Mapping[str, Any]] = (),
    empty_reason: str | None = None,
) -> WritingSheetViewPayload:
    """Build a sanitized, bounded Writing Sheet view payload."""
    clean_lang = normalize_ui_language(ui_language)
    clean_essay_id = clean_id(active_essay_id, max_chars=MAX_SECTION_ID_CHARS) or None
    clean_title = _clean_single_line(essay_title, max_chars=MAX_TITLE_CHARS)
    clean_phase = clean_id(phase, max_chars=64)
    is_read_only = bool(read_only)
    is_approved = bool(plan_approved)
    can_edit = bool(is_approved and not is_read_only)
    status = _coerce_status(writing_sheet_status)
    clean_target = clean_int(target_words, min_value=1)
    clean_recommended = clean_int(recommended_points, min_value=2, max_value=6)
    if clean_recommended is None:
        clean_recommended = recommended_point_count(clean_target)

    coerced_points: list[WritingSheetPoint] = []
    if is_approved or points:
        seen_sections: set[str] = set()
        for raw_pt in points:
            pt = _coerce_point(raw_pt)
            if pt is None or pt.section_id in seen_sections:
                continue
            seen_sections.add(pt.section_id)
            coerced_points.append(pt)

    total_note_words = sum(pt.word_count for pt in coerced_points)
    parsed_saved = clean_int(saved_note_count, min_value=0)
    clean_saved_count = (
        parsed_saved
        if parsed_saved is not None
        else sum(1 for pt in coerced_points if pt.note_text.strip())
    )

    clean_empty_reason = (
        _clean_single_line(empty_reason, max_chars=MAX_EMPTY_REASON_CHARS) or None
        if isinstance(empty_reason, str)
        else None
    )
    if clean_empty_reason is None and not coerced_points:
        if clean_essay_id is None:
            clean_empty_reason = "No essay projects found yet."
        elif not is_approved:
            clean_empty_reason = (
                "Approve your essay plan first to unlock your guided writing sheet."
            )

    return WritingSheetViewPayload(
        schema_version=WRITING_SHEET_VIEW_SCHEMA_VERSION,
        ui_language=clean_lang,
        active_essay_id=clean_essay_id,
        essay_title=clean_title,
        phase=clean_phase,
        read_only=is_read_only,
        plan_approved=is_approved,
        can_edit=can_edit,
        writing_sheet_status=status,
        recommended_points=clean_recommended,
        target_words=clean_target,
        has_draft=bool(has_draft),
        saved_note_count=clean_saved_count,
        total_note_words=total_note_words,
        points=tuple(coerced_points),
        empty_reason=clean_empty_reason,
    )
