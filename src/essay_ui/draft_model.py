"""Pure, zero-I/O view model for the section-by-section Draft tab."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_enum,
    clean_int,
    clean_optional_text,
    clean_text,
    dataclass_to_dict,
    normalize_ui_language,
)

DRAFT_VIEW_SCHEMA_VERSION: Final[int] = 1
DraftNoteSourceKind = Literal["reviewer", "decision_model"]
DraftNoteSeverity = Literal["blocker", "advisory"]
DraftReviewState = Literal["unreviewed", "flagged", "clear"]
DraftFilterMode = Literal["section", "flagged", "search"]

_VALID_NOTE_KINDS: Final[frozenset[str]] = frozenset({"reviewer", "decision_model"})
_VALID_SEVERITIES: Final[frozenset[str]] = frozenset({"blocker", "advisory"})
_VALID_REVIEW_STATES: Final[frozenset[str]] = frozenset({"unreviewed", "flagged", "clear"})
_VALID_FILTER_MODES: Final[frozenset[str]] = frozenset({"section", "flagged", "search"})
_REVIEW_STATE_MAP: Final[dict[str, DraftReviewState]] = {"flagged": "flagged", "clear": "clear"}
_FILTER_MODE_MAP: Final[dict[str, DraftFilterMode]] = {"flagged": "flagged", "search": "search"}

MAX_ID_CHARS: Final[int] = 128
MAX_SOURCE_ID_CHARS: Final[int] = 40
MAX_TITLE_CHARS: Final[int] = 240
MAX_HEADING_CHARS: Final[int] = 200
MAX_CITATION_CHARS: Final[int] = 200
MAX_PAGE_CHARS: Final[int] = 60
MAX_EXCERPT_CHARS: Final[int] = 600
MAX_SUMMARY_CHARS: Final[int] = 450
MAX_PROSE_CHARS: Final[int] = 4_000
MAX_NOTE_TEXT_CHARS: Final[int] = 600
MAX_QUERY_CHARS: Final[int] = 200
MAX_ADVISORY_CHARS: Final[int] = 300
MAX_ADVISORIES: Final[int] = 8
MAX_CITATIONS_PER_SENTENCE: Final[int] = 16
MAX_NOTES_PER_SENTENCE: Final[int] = 16
MAX_PDF_PAGE_NUMBER: Final[int] = 10_000


def _non_neg_int(raw: object) -> int:
    return clean_int(raw) or 0


def _pos_int(raw: object) -> int:
    return clean_int(raw, min_value=1) or 1


@dataclass(frozen=True)
class DraftSectionSummary:
    section_id: str
    index: int
    heading: str
    heading_subtitle: str
    word_count: int
    note_count: int
    drafted: bool

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DraftCitationRef:
    source_id: str
    formatted: str
    page: str | None
    title: str
    summary: str
    excerpt: str
    pdf_page_index: int | None = None
    pdf_total_pages: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DraftSentenceNote:
    source_kind: DraftNoteSourceKind
    severity: DraftNoteSeverity
    label: str
    detail: str
    source_says: str
    suggested_fix: str
    source_id: str | None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DraftSentenceView:
    section_id: str
    section_index: int
    section_heading: str
    sentence_id: str
    paragraph_index: int
    sentence_index: int
    prose_text: str
    display_text: str
    citation_summary: str
    citations: tuple[DraftCitationRef, ...]
    origin: str
    notes: tuple[DraftSentenceNote, ...]
    raw_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DraftParagraphView:
    section_id: str
    section_index: int
    section_heading: str
    paragraph_index: int
    sentences: tuple[DraftSentenceView, ...]

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class DraftViewPayload:
    schema_version: int
    active_essay_id: str | None
    essay_title: str
    essay_title_subtitle: str
    referencing_style: str
    phase: str
    ui_language: str
    read_only: bool
    ir_sha256: str
    total_word_count: int
    selected_section_id: str | None
    selected_section_word_count: int
    review_state: DraftReviewState
    draft_approved_for_compile: bool
    total_note_count: int
    reviewer_note_count: int
    decision_note_count: int
    filter_mode: DraftFilterMode
    query: str
    truncated: bool
    sections: tuple[DraftSectionSummary, ...]
    paragraphs: tuple[DraftParagraphView, ...]
    advisories: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


def _coerce_section_summary(item: object) -> DraftSectionSummary | None:
    m = as_mapping(item)
    if m is None:
        return None
    sec_id = clean_text(m.get("section_id"), max_chars=MAX_ID_CHARS)
    if not sec_id:
        return None
    heading = clean_text(m.get("heading"), max_chars=MAX_HEADING_CHARS) or sec_id
    subtitle = clean_text(m.get("heading_subtitle"), max_chars=MAX_HEADING_CHARS)
    if subtitle == heading:
        subtitle = ""
    return DraftSectionSummary(
        section_id=sec_id,
        index=_pos_int(m.get("index")),
        heading=heading,
        heading_subtitle=subtitle,
        word_count=_non_neg_int(m.get("word_count")),
        note_count=_non_neg_int(m.get("note_count")),
        drafted=bool(m.get("drafted")),
    )


def _coerce_citation_ref(item: object) -> DraftCitationRef | None:
    m = as_mapping(item)
    if m is None:
        return None
    sid = clean_text(m.get("source_id"), max_chars=MAX_SOURCE_ID_CHARS)
    if not sid:
        return None
    pdf_page_index = clean_int(m.get("pdf_page_index"), min_value=1, max_value=MAX_PDF_PAGE_NUMBER)
    pdf_total_pages = clean_int(
        m.get("pdf_total_pages"), min_value=1, max_value=MAX_PDF_PAGE_NUMBER
    )
    if (
        pdf_page_index is not None
        and pdf_total_pages is not None
        and pdf_page_index > pdf_total_pages
    ):
        pdf_page_index = None
        pdf_total_pages = None
    return DraftCitationRef(
        source_id=sid,
        formatted=clean_text(m.get("formatted"), max_chars=MAX_CITATION_CHARS) or sid,
        page=clean_optional_text(m.get("page"), max_chars=MAX_PAGE_CHARS),
        title=clean_text(m.get("title"), max_chars=MAX_TITLE_CHARS),
        summary=clean_text(m.get("summary"), max_chars=MAX_SUMMARY_CHARS),
        excerpt=clean_text(m.get("excerpt"), max_chars=MAX_EXCERPT_CHARS),
        pdf_page_index=pdf_page_index,
        pdf_total_pages=pdf_total_pages,
    )


def _coerce_note(item: object) -> DraftSentenceNote | None:
    m = as_mapping(item)
    if m is None:
        return None
    kind = clean_enum(m.get("source_kind"), _VALID_NOTE_KINDS, "reviewer")
    severity = clean_enum(m.get("severity"), _VALID_SEVERITIES, "advisory")
    label = clean_text(m.get("label"), max_chars=MAX_HEADING_CHARS)
    detail = clean_text(m.get("detail"), max_chars=MAX_NOTE_TEXT_CHARS)
    source_says = clean_text(m.get("source_says"), max_chars=MAX_NOTE_TEXT_CHARS)
    suggested_fix = clean_text(m.get("suggested_fix"), max_chars=MAX_NOTE_TEXT_CHARS)
    if not (label or detail or source_says or suggested_fix):
        return None
    return DraftSentenceNote(
        source_kind="decision_model" if kind == "decision_model" else "reviewer",
        severity="blocker" if severity == "blocker" else "advisory",
        label=label,
        detail=detail,
        source_says=source_says,
        suggested_fix=suggested_fix,
        source_id=clean_optional_text(m.get("source_id"), max_chars=MAX_SOURCE_ID_CHARS),
    )


def _coerce_sentence(item: object) -> DraftSentenceView | None:
    m = as_mapping(item)
    if m is None:
        return None
    sec_id = clean_text(m.get("section_id"), max_chars=MAX_ID_CHARS)
    sent_id = clean_text(m.get("sentence_id"), max_chars=MAX_ID_CHARS)
    if not sec_id or not sent_id:
        return None

    citations: list[DraftCitationRef] = []
    for raw_c in as_seq(m.get("citations")):
        coerced_c = _coerce_citation_ref(raw_c)
        if coerced_c is not None:
            citations.append(coerced_c)
            if len(citations) >= MAX_CITATIONS_PER_SENTENCE:
                break

    notes: list[DraftSentenceNote] = []
    for raw_n in as_seq(m.get("notes")):
        coerced_n = _coerce_note(raw_n)
        if coerced_n is not None:
            notes.append(coerced_n)
            if len(notes) >= MAX_NOTES_PER_SENTENCE:
                break

    prose_text = clean_text(m.get("prose_text"), max_chars=MAX_PROSE_CHARS)
    return DraftSentenceView(
        section_id=sec_id,
        section_index=_pos_int(m.get("section_index", 1)),
        section_heading=clean_text(m.get("section_heading"), max_chars=MAX_HEADING_CHARS) or sec_id,
        sentence_id=sent_id,
        paragraph_index=_pos_int(m.get("paragraph_index", 1)),
        sentence_index=_pos_int(m.get("sentence_index", 1)),
        prose_text=prose_text,
        display_text=clean_text(m.get("display_text"), max_chars=MAX_PROSE_CHARS) or prose_text,
        citation_summary=clean_text(m.get("citation_summary"), max_chars=MAX_CITATION_CHARS * 2),
        citations=tuple(citations),
        origin=clean_text(m.get("origin"), max_chars=32),
        notes=tuple(notes),
        raw_text=clean_text(m.get("raw_text"), max_chars=MAX_PROSE_CHARS),
    )


def _coerce_paragraph(item: object) -> DraftParagraphView | None:
    m = as_mapping(item)
    if m is None:
        return None
    sec_id = clean_text(m.get("section_id"), max_chars=MAX_ID_CHARS)
    if not sec_id:
        return None
    sentences = [
        s for raw_s in as_seq(m.get("sentences")) if (s := _coerce_sentence(raw_s)) is not None
    ]
    if not sentences:
        return None
    return DraftParagraphView(
        section_id=sec_id,
        section_index=_pos_int(m.get("section_index", 1)),
        section_heading=clean_text(m.get("section_heading"), max_chars=MAX_HEADING_CHARS) or sec_id,
        paragraph_index=_pos_int(m.get("paragraph_index", 1)),
        sentences=tuple(sentences),
    )


def build_draft_view(
    *,
    active_essay_id: str | None = None,
    essay_title: str = "",
    essay_title_subtitle: str = "",
    referencing_style: str = "",
    phase: str = "",
    ui_language: str = "en",
    read_only: bool = False,
    ir_sha256: str = "",
    total_word_count: int = 0,
    selected_section_id: str | None = None,
    selected_section_word_count: int = 0,
    review_state: DraftReviewState | str = "unreviewed",
    draft_approved_for_compile: bool = False,
    total_note_count: int = 0,
    reviewer_note_count: int = 0,
    decision_note_count: int = 0,
    filter_mode: DraftFilterMode | str = "section",
    query: str = "",
    truncated: bool = False,
    sections: Sequence[DraftSectionSummary | Mapping[str, Any]] = (),
    paragraphs: Sequence[DraftParagraphView | Mapping[str, Any]] = (),
    advisories: Sequence[str] = (),
) -> DraftViewPayload:
    """Build a sanitized, bounded Draft tab view payload."""
    clean_title = clean_text(essay_title, max_chars=MAX_TITLE_CHARS)
    clean_sub = clean_text(essay_title_subtitle, max_chars=MAX_TITLE_CHARS)
    if clean_sub == clean_title:
        clean_sub = ""

    clean_sections: list[DraftSectionSummary] = []
    seen_sec_ids: set[str] = set()
    for raw_sec in sections:
        sec = _coerce_section_summary(raw_sec)
        if sec is None or sec.section_id in seen_sec_ids:
            continue
        seen_sec_ids.add(sec.section_id)
        clean_sections.append(sec)

    clean_paragraphs = [p for raw_p in paragraphs if (p := _coerce_paragraph(raw_p)) is not None]

    clean_advisories: list[str] = []
    for raw_adv in advisories:
        cleaned_adv = clean_text(raw_adv, max_chars=MAX_ADVISORY_CHARS)
        if cleaned_adv:
            clean_advisories.append(cleaned_adv)
        if len(clean_advisories) >= MAX_ADVISORIES:
            break

    r_state = clean_enum(review_state, _VALID_REVIEW_STATES, "unreviewed")
    f_mode = clean_enum(filter_mode, _VALID_FILTER_MODES, "section")

    return DraftViewPayload(
        schema_version=DRAFT_VIEW_SCHEMA_VERSION,
        active_essay_id=clean_optional_text(active_essay_id, max_chars=MAX_ID_CHARS),
        essay_title=clean_title,
        essay_title_subtitle=clean_sub,
        referencing_style=clean_text(referencing_style, max_chars=64),
        phase=clean_text(phase, max_chars=64),
        ui_language=normalize_ui_language(ui_language),
        read_only=bool(read_only),
        ir_sha256=clean_text(ir_sha256, max_chars=64),
        total_word_count=_non_neg_int(total_word_count),
        selected_section_id=clean_optional_text(selected_section_id, max_chars=MAX_ID_CHARS),
        selected_section_word_count=_non_neg_int(selected_section_word_count),
        review_state=_REVIEW_STATE_MAP.get(r_state, "unreviewed"),
        draft_approved_for_compile=bool(draft_approved_for_compile),
        total_note_count=_non_neg_int(total_note_count),
        reviewer_note_count=_non_neg_int(reviewer_note_count),
        decision_note_count=_non_neg_int(decision_note_count),
        filter_mode=_FILTER_MODE_MAP.get(f_mode, "section"),
        query=clean_text(query, max_chars=MAX_QUERY_CHARS),
        truncated=bool(truncated),
        sections=tuple(clean_sections),
        paragraphs=tuple(clean_paragraphs),
        advisories=tuple(clean_advisories),
    )
