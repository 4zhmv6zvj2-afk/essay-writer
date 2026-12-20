"""Pure, zero-I/O view model for the in-app Writing Sheet tab."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_ui.activity_text import sanitize_student_text, strip_control_and_bidi

WRITING_SHEET_VIEW_SCHEMA_VERSION: Final[int] = 1
WritingSheetStatus = Literal["pending", "imported", "skipped"]

_VALID_STATUSES: Final[frozenset[str]] = frozenset({"pending", "imported", "skipped"})
_UI_LANGUAGE_CANONICAL: Final[dict[str, str]] = {
    "en": "en",
    "zh-hk": "zh-HK",
    "yue": "zh-HK",
    "zh-cn": "zh-CN",
}
_BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)

MAX_EXCERPT_CHARS: Final[int] = 500
MAX_SUMMARY_CHARS: Final[int] = 400
MAX_GOAL_CHARS: Final[int] = 280
MAX_HEADING_CHARS: Final[int] = 160
MAX_TITLE_CHARS: Final[int] = 200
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


def _normalize_ui_language(raw: object) -> str:
    if not isinstance(raw, str) or len(raw) > 256:
        return "en"
    cleaned = strip_control_and_bidi(raw).strip().lower()
    return _UI_LANGUAGE_CANONICAL.get(cleaned, "en")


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
            and ch not in _BIDI_CONTROL_CHARS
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


def _clean_optional_page(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = strip_control_and_bidi(raw).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_PAGE_CHARS:
        cleaned = cleaned[:MAX_PAGE_CHARS].rstrip()
    return cleaned or None


def _clean_id(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = strip_control_and_bidi(raw).strip()
    return cleaned[:max_chars]


def _coerce_status(raw: object) -> WritingSheetStatus:
    if isinstance(raw, str):
        cleaned = strip_control_and_bidi(raw).strip().lower()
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
        return {
            "source_id": self.source_id,
            "short_citation": self.short_citation,
            "title": self.title,
            "page": self.page,
            "excerpt": self.excerpt,
            "summary": self.summary,
        }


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "heading": self.heading,
            "heading_subtitle": self.heading_subtitle,
            "target_words": self.target_words,
            "goal": self.goal,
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
        return {
            "schema_version": self.schema_version,
            "ui_language": self.ui_language,
            "active_essay_id": self.active_essay_id,
            "essay_title": self.essay_title,
            "phase": self.phase,
            "read_only": self.read_only,
            "plan_approved": self.plan_approved,
            "can_edit": self.can_edit,
            "writing_sheet_status": self.writing_sheet_status,
            "recommended_points": self.recommended_points,
            "target_words": self.target_words,
            "has_draft": self.has_draft,
            "saved_note_count": self.saved_note_count,
            "total_note_words": self.total_note_words,
            "points": [pt.to_dict() for pt in self.points],
            "empty_reason": self.empty_reason,
        }


def _coerce_source_ref(item: object) -> WritingSheetSourceRef | None:
    if isinstance(item, WritingSheetSourceRef):
        sid = _clean_id(item.source_id, max_chars=MAX_SOURCE_ID_CHARS)
        if not sid:
            return None
        return WritingSheetSourceRef(
            source_id=sid,
            short_citation=_clean_single_line(item.short_citation, max_chars=MAX_CITATION_CHARS)
            or sid,
            title=_clean_single_line(item.title, max_chars=MAX_TITLE_CHARS),
            page=_clean_optional_page(item.page),
            excerpt=_clean_single_line(item.excerpt, max_chars=MAX_EXCERPT_CHARS),
            summary=_clean_single_line(item.summary, max_chars=MAX_SUMMARY_CHARS),
        )
    if not isinstance(item, Mapping):
        return None
    sid = _clean_id(item.get("source_id"), max_chars=MAX_SOURCE_ID_CHARS)
    if not sid:
        return None
    return WritingSheetSourceRef(
        source_id=sid,
        short_citation=_clean_single_line(item.get("short_citation"), max_chars=MAX_CITATION_CHARS)
        or sid,
        title=_clean_single_line(item.get("title"), max_chars=MAX_TITLE_CHARS),
        page=_clean_optional_page(item.get("page")),
        excerpt=_clean_single_line(item.get("excerpt"), max_chars=MAX_EXCERPT_CHARS),
        summary=_clean_single_line(item.get("summary"), max_chars=MAX_SUMMARY_CHARS),
    )


def _coerce_point(item: object) -> WritingSheetPoint | None:
    if isinstance(item, WritingSheetPoint):
        raw_section_id: object = item.section_id
        raw_heading: object = item.heading
        raw_heading_subtitle: object = item.heading_subtitle
        raw_target: object = item.target_words
        raw_goal: object = item.goal
        raw_sources: Sequence[object] = item.sources
        raw_note: object = item.note_text
    elif isinstance(item, Mapping):
        raw_section_id = item.get("section_id")
        raw_heading = item.get("heading")
        raw_heading_subtitle = item.get("heading_subtitle", "")
        raw_target = item.get("target_words", 0)
        raw_goal = item.get("goal", "")
        raw_sources_obj = item.get("sources", ())
        raw_sources = (
            raw_sources_obj
            if isinstance(raw_sources_obj, Sequence)
            and not isinstance(raw_sources_obj, (str, bytes))
            else ()
        )
        raw_note = item.get("note_text", "")
    else:
        return None

    sec_id = _clean_id(raw_section_id, max_chars=MAX_SECTION_ID_CHARS)
    if not sec_id:
        return None
    heading = _clean_single_line(raw_heading, max_chars=MAX_HEADING_CHARS) or sec_id
    heading_subtitle = _clean_single_line(raw_heading_subtitle, max_chars=MAX_HEADING_CHARS)
    if heading_subtitle == heading:
        heading_subtitle = ""
    target_val = (
        int(raw_target)
        if not isinstance(raw_target, bool)
        and isinstance(raw_target, (int, float))
        and raw_target > 0
        else 0
    )
    goal = _clean_single_line(raw_goal, max_chars=MAX_GOAL_CHARS)
    sources_out: list[WritingSheetSourceRef] = []
    seen_sids: set[str] = set()
    for raw_src in raw_sources:
        coerced = _coerce_source_ref(raw_src)
        if coerced is None or coerced.source_id in seen_sids:
            continue
        seen_sids.add(coerced.source_id)
        sources_out.append(coerced)
        if len(sources_out) >= MAX_SOURCES_PER_POINT:
            break
    note_text = _sanitize_multiline_note(raw_note, max_chars=MAX_NOTE_TEXT_CHARS)
    return WritingSheetPoint(
        section_id=sec_id,
        heading=heading,
        heading_subtitle=heading_subtitle,
        target_words=target_val,
        goal=goal,
        sources=tuple(sources_out),
        note_text=note_text,
        word_count=count_note_words(note_text),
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
    clean_lang = _normalize_ui_language(ui_language)
    clean_essay_id = (
        _clean_id(active_essay_id, max_chars=MAX_SECTION_ID_CHARS) or None
        if isinstance(active_essay_id, str)
        else None
    )
    clean_title = _clean_single_line(essay_title, max_chars=MAX_TITLE_CHARS)
    clean_phase = _clean_id(phase, max_chars=64)
    is_read_only = bool(read_only)
    is_approved = bool(plan_approved)
    can_edit = bool(is_approved and not is_read_only)
    status = _coerce_status(writing_sheet_status)
    clean_target = (
        int(target_words)
        if not isinstance(target_words, bool) and isinstance(target_words, int) and target_words > 0
        else None
    )
    if (
        isinstance(recommended_points, bool)
        or not isinstance(recommended_points, int)
        or recommended_points < 2
        or recommended_points > 6
    ):
        clean_recommended = recommended_point_count(clean_target)
    else:
        clean_recommended = recommended_points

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
    clean_saved_count = (
        int(saved_note_count)
        if not isinstance(saved_note_count, bool)
        and isinstance(saved_note_count, int)
        and saved_note_count >= 0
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
        writing_sheet_status=status if status in _VALID_STATUSES else "pending",
        recommended_points=clean_recommended,
        target_words=clean_target,
        has_draft=bool(has_draft),
        saved_note_count=clean_saved_count,
        total_note_words=total_note_words,
        points=tuple(coerced_points),
        empty_reason=clean_empty_reason,
    )
