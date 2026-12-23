"""Pure, zero-I/O view model for the section-by-section Draft tab."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_ui.activity_text import strip_control_and_bidi

DRAFT_VIEW_SCHEMA_VERSION: Final[int] = 1
DraftNoteSourceKind = Literal["reviewer", "decision_model"]
DraftNoteSeverity = Literal["blocker", "advisory"]
DraftReviewState = Literal["unreviewed", "flagged", "clear"]
DraftFilterMode = Literal["section", "flagged", "search"]

_VALID_NOTE_KINDS: Final[frozenset[str]] = frozenset({"reviewer", "decision_model"})
_VALID_SEVERITIES: Final[frozenset[str]] = frozenset({"blocker", "advisory"})
_VALID_REVIEW_STATES: Final[frozenset[str]] = frozenset({"unreviewed", "flagged", "clear"})
_VALID_FILTER_MODES: Final[frozenset[str]] = frozenset({"section", "flagged", "search"})
_UI_LANGUAGE_CANONICAL: Final[dict[str, str]] = {
    "en": "en",
    "zh-hk": "zh-HK",
    "yue": "zh-HK",
    "zh-cn": "zh-CN",
}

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


def _normalize_ui_language(raw: object) -> str:
    if not isinstance(raw, str) or len(raw) > 256:
        return "en"
    cleaned = strip_control_and_bidi(raw).strip().lower()
    return _UI_LANGUAGE_CANONICAL.get(cleaned, "en")


def _clean_text(raw: object, *, max_chars: int) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = " ".join(strip_control_and_bidi(raw).split()).strip()
    if len(cleaned) > max_chars:
        return f"{cleaned[: max_chars - 1].rstrip()}…"
    return cleaned


def _clean_optional_text(raw: object, *, max_chars: int) -> str | None:
    cleaned = _clean_text(raw, max_chars=max_chars)
    return cleaned or None


def _clean_non_neg_int(raw: object, *, default: int = 0) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return default
    return raw if raw >= 0 else default


def _clean_pos_int(raw: object, *, default: int = 1) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return default
    return raw if raw >= 1 else default


def _clean_optional_pos_int(raw: object, *, max_value: int = MAX_PDF_PAGE_NUMBER) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    if raw < 1 or raw > max_value:
        return None
    return raw


def _clean_enum(raw: object, valid: frozenset[str], default: str) -> str:
    if isinstance(raw, str):
        cleaned = strip_control_and_bidi(raw).strip().lower()
        if cleaned in valid:
            return cleaned
    return default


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
        return {
            "section_id": self.section_id,
            "index": self.index,
            "heading": self.heading,
            "heading_subtitle": self.heading_subtitle,
            "word_count": self.word_count,
            "note_count": self.note_count,
            "drafted": self.drafted,
        }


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
        return {
            "source_id": self.source_id,
            "formatted": self.formatted,
            "page": self.page,
            "title": self.title,
            "summary": self.summary,
            "excerpt": self.excerpt,
            "pdf_page_index": self.pdf_page_index,
            "pdf_total_pages": self.pdf_total_pages,
        }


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
        return {
            "source_kind": self.source_kind,
            "severity": self.severity,
            "label": self.label,
            "detail": self.detail,
            "source_says": self.source_says,
            "suggested_fix": self.suggested_fix,
            "source_id": self.source_id,
        }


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

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "section_index": self.section_index,
            "section_heading": self.section_heading,
            "sentence_id": self.sentence_id,
            "paragraph_index": self.paragraph_index,
            "sentence_index": self.sentence_index,
            "prose_text": self.prose_text,
            "display_text": self.display_text,
            "citation_summary": self.citation_summary,
            "citations": [c.to_dict() for c in self.citations],
            "origin": self.origin,
            "notes": [n.to_dict() for n in self.notes],
        }


@dataclass(frozen=True)
class DraftParagraphView:
    section_id: str
    section_index: int
    section_heading: str
    paragraph_index: int
    sentences: tuple[DraftSentenceView, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "section_index": self.section_index,
            "section_heading": self.section_heading,
            "paragraph_index": self.paragraph_index,
            "sentences": [s.to_dict() for s in self.sentences],
        }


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
        return {
            "schema_version": self.schema_version,
            "active_essay_id": self.active_essay_id,
            "essay_title": self.essay_title,
            "essay_title_subtitle": self.essay_title_subtitle,
            "referencing_style": self.referencing_style,
            "phase": self.phase,
            "ui_language": self.ui_language,
            "read_only": self.read_only,
            "ir_sha256": self.ir_sha256,
            "total_word_count": self.total_word_count,
            "selected_section_id": self.selected_section_id,
            "selected_section_word_count": self.selected_section_word_count,
            "review_state": self.review_state,
            "draft_approved_for_compile": self.draft_approved_for_compile,
            "total_note_count": self.total_note_count,
            "reviewer_note_count": self.reviewer_note_count,
            "decision_note_count": self.decision_note_count,
            "filter_mode": self.filter_mode,
            "query": self.query,
            "truncated": self.truncated,
            "sections": [s.to_dict() for s in self.sections],
            "paragraphs": [p.to_dict() for p in self.paragraphs],
            "advisories": list(self.advisories),
        }


def _coerce_section_summary(item: object) -> DraftSectionSummary | None:
    if isinstance(item, DraftSectionSummary):
        sec_id = _clean_text(item.section_id, max_chars=MAX_ID_CHARS)
        if not sec_id:
            return None
        heading = _clean_text(item.heading, max_chars=MAX_HEADING_CHARS) or sec_id
        subtitle = _clean_text(item.heading_subtitle, max_chars=MAX_HEADING_CHARS)
        if subtitle == heading:
            subtitle = ""
        return DraftSectionSummary(
            section_id=sec_id,
            index=_clean_pos_int(item.index),
            heading=heading,
            heading_subtitle=subtitle,
            word_count=_clean_non_neg_int(item.word_count),
            note_count=_clean_non_neg_int(item.note_count),
            drafted=bool(item.drafted),
        )
    if not isinstance(item, Mapping):
        return None
    sec_id = _clean_text(item.get("section_id"), max_chars=MAX_ID_CHARS)
    if not sec_id:
        return None
    heading = _clean_text(item.get("heading"), max_chars=MAX_HEADING_CHARS) or sec_id
    subtitle = _clean_text(item.get("heading_subtitle"), max_chars=MAX_HEADING_CHARS)
    if subtitle == heading:
        subtitle = ""
    return DraftSectionSummary(
        section_id=sec_id,
        index=_clean_pos_int(item.get("index")),
        heading=heading,
        heading_subtitle=subtitle,
        word_count=_clean_non_neg_int(item.get("word_count")),
        note_count=_clean_non_neg_int(item.get("note_count")),
        drafted=bool(item.get("drafted")),
    )


def _coerce_citation_ref(item: object) -> DraftCitationRef | None:
    raw_sid: object
    raw_fmt: object
    raw_page: object
    raw_title: object
    raw_summary: object
    raw_excerpt: object
    raw_pdf_page_index: object
    raw_pdf_total_pages: object
    if isinstance(item, DraftCitationRef):
        raw_sid = item.source_id
        raw_fmt = item.formatted
        raw_page = item.page
        raw_title = item.title
        raw_summary = item.summary
        raw_excerpt = item.excerpt
        raw_pdf_page_index = item.pdf_page_index
        raw_pdf_total_pages = item.pdf_total_pages
    elif isinstance(item, Mapping):
        raw_sid = item.get("source_id")
        raw_fmt = item.get("formatted")
        raw_page = item.get("page")
        raw_title = item.get("title")
        raw_summary = item.get("summary")
        raw_excerpt = item.get("excerpt")
        raw_pdf_page_index = item.get("pdf_page_index")
        raw_pdf_total_pages = item.get("pdf_total_pages")
    else:
        return None
    sid = _clean_text(raw_sid, max_chars=MAX_SOURCE_ID_CHARS)
    if not sid:
        return None
    formatted = _clean_text(raw_fmt, max_chars=MAX_CITATION_CHARS) or sid
    pdf_page_index = _clean_optional_pos_int(raw_pdf_page_index)
    pdf_total_pages = _clean_optional_pos_int(raw_pdf_total_pages)
    if (
        pdf_page_index is not None
        and pdf_total_pages is not None
        and pdf_page_index > pdf_total_pages
    ):
        pdf_page_index = None
        pdf_total_pages = None
    return DraftCitationRef(
        source_id=sid,
        formatted=formatted,
        page=_clean_optional_text(raw_page, max_chars=MAX_PAGE_CHARS),
        title=_clean_text(raw_title, max_chars=MAX_TITLE_CHARS),
        summary=_clean_text(raw_summary, max_chars=MAX_SUMMARY_CHARS),
        excerpt=_clean_text(raw_excerpt, max_chars=MAX_EXCERPT_CHARS),
        pdf_page_index=pdf_page_index,
        pdf_total_pages=pdf_total_pages,
    )


def _coerce_note(item: object) -> DraftSentenceNote | None:
    if isinstance(item, DraftSentenceNote):
        raw_kind: object = item.source_kind
        raw_sev: object = item.severity
        raw_label: object = item.label
        raw_detail: object = item.detail
        raw_source_says: object = item.source_says
        raw_fix: object = item.suggested_fix
        raw_sid: object = item.source_id
    elif isinstance(item, Mapping):
        raw_kind = item.get("source_kind")
        raw_sev = item.get("severity")
        raw_label = item.get("label")
        raw_detail = item.get("detail")
        raw_source_says = item.get("source_says")
        raw_fix = item.get("suggested_fix")
        raw_sid = item.get("source_id")
    else:
        return None
    kind = _clean_enum(raw_kind, _VALID_NOTE_KINDS, "reviewer")
    severity = _clean_enum(raw_sev, _VALID_SEVERITIES, "advisory")
    label = _clean_text(raw_label, max_chars=MAX_HEADING_CHARS)
    detail = _clean_text(raw_detail, max_chars=MAX_NOTE_TEXT_CHARS)
    source_says = _clean_text(raw_source_says, max_chars=MAX_NOTE_TEXT_CHARS)
    suggested_fix = _clean_text(raw_fix, max_chars=MAX_NOTE_TEXT_CHARS)
    if not (label or detail or source_says or suggested_fix):
        return None
    return DraftSentenceNote(
        source_kind="decision_model" if kind == "decision_model" else "reviewer",
        severity="blocker" if severity == "blocker" else "advisory",
        label=label,
        detail=detail,
        source_says=source_says,
        suggested_fix=suggested_fix,
        source_id=_clean_optional_text(raw_sid, max_chars=MAX_SOURCE_ID_CHARS),
    )


def _coerce_sentence(item: object) -> DraftSentenceView | None:
    if isinstance(item, DraftSentenceView):
        raw_sec_id: object = item.section_id
        raw_sec_idx: object = item.section_index
        raw_sec_head: object = item.section_heading
        raw_sent_id: object = item.sentence_id
        raw_para_idx: object = item.paragraph_index
        raw_sent_idx: object = item.sentence_index
        raw_prose: object = item.prose_text
        raw_display: object = item.display_text
        raw_cite_sum: object = item.citation_summary
        raw_cites: Sequence[object] = item.citations
        raw_origin: object = item.origin
        raw_notes: Sequence[object] = item.notes
    elif isinstance(item, Mapping):
        raw_sec_id = item.get("section_id")
        raw_sec_idx = item.get("section_index", 1)
        raw_sec_head = item.get("section_heading", "")
        raw_sent_id = item.get("sentence_id")
        raw_para_idx = item.get("paragraph_index", 1)
        raw_sent_idx = item.get("sentence_index", 1)
        raw_prose = item.get("prose_text", "")
        raw_display = item.get("display_text", "")
        raw_cite_sum = item.get("citation_summary", "")
        c_obj = item.get("citations", ())
        raw_cites = (
            c_obj if isinstance(c_obj, Sequence) and not isinstance(c_obj, (str, bytes)) else ()
        )
        raw_origin = item.get("origin", "")
        n_obj = item.get("notes", ())
        raw_notes = (
            n_obj if isinstance(n_obj, Sequence) and not isinstance(n_obj, (str, bytes)) else ()
        )
    else:
        return None

    sec_id = _clean_text(raw_sec_id, max_chars=MAX_ID_CHARS)
    sent_id = _clean_text(raw_sent_id, max_chars=MAX_ID_CHARS)
    if not sec_id or not sent_id:
        return None

    citations: list[DraftCitationRef] = []
    for raw_c in raw_cites:
        coerced_c = _coerce_citation_ref(raw_c)
        if coerced_c is None:
            continue
        citations.append(coerced_c)
        if len(citations) >= MAX_CITATIONS_PER_SENTENCE:
            break

    notes: list[DraftSentenceNote] = []
    for raw_n in raw_notes:
        coerced_n = _coerce_note(raw_n)
        if coerced_n is None:
            continue
        notes.append(coerced_n)
        if len(notes) >= MAX_NOTES_PER_SENTENCE:
            break

    prose_text = _clean_text(raw_prose, max_chars=MAX_PROSE_CHARS)
    display_text = _clean_text(raw_display, max_chars=MAX_PROSE_CHARS) or prose_text
    return DraftSentenceView(
        section_id=sec_id,
        section_index=_clean_pos_int(raw_sec_idx),
        section_heading=_clean_text(raw_sec_head, max_chars=MAX_HEADING_CHARS) or sec_id,
        sentence_id=sent_id,
        paragraph_index=_clean_pos_int(raw_para_idx),
        sentence_index=_clean_pos_int(raw_sent_idx),
        prose_text=prose_text,
        display_text=display_text,
        citation_summary=_clean_text(raw_cite_sum, max_chars=MAX_CITATION_CHARS * 2),
        citations=tuple(citations),
        origin=_clean_text(raw_origin, max_chars=32),
        notes=tuple(notes),
    )


def _coerce_paragraph(item: object) -> DraftParagraphView | None:
    if isinstance(item, DraftParagraphView):
        raw_sec_id: object = item.section_id
        raw_sec_idx: object = item.section_index
        raw_sec_head: object = item.section_heading
        raw_para_idx: object = item.paragraph_index
        raw_sents: Sequence[object] = item.sentences
    elif isinstance(item, Mapping):
        raw_sec_id = item.get("section_id")
        raw_sec_idx = item.get("section_index", 1)
        raw_sec_head = item.get("section_heading", "")
        raw_para_idx = item.get("paragraph_index", 1)
        s_obj = item.get("sentences", ())
        raw_sents = (
            s_obj if isinstance(s_obj, Sequence) and not isinstance(s_obj, (str, bytes)) else ()
        )
    else:
        return None
    sec_id = _clean_text(raw_sec_id, max_chars=MAX_ID_CHARS)
    if not sec_id:
        return None
    sentences = [s for raw_s in raw_sents if (s := _coerce_sentence(raw_s)) is not None]
    if not sentences:
        return None
    return DraftParagraphView(
        section_id=sec_id,
        section_index=_clean_pos_int(raw_sec_idx),
        section_heading=_clean_text(raw_sec_head, max_chars=MAX_HEADING_CHARS) or sec_id,
        paragraph_index=_clean_pos_int(raw_para_idx),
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
    clean_title = _clean_text(essay_title, max_chars=MAX_TITLE_CHARS)
    clean_sub = _clean_text(essay_title_subtitle, max_chars=MAX_TITLE_CHARS)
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
        cleaned_adv = _clean_text(raw_adv, max_chars=MAX_ADVISORY_CHARS)
        if cleaned_adv:
            clean_advisories.append(cleaned_adv)
        if len(clean_advisories) >= MAX_ADVISORIES:
            break

    r_state = _clean_enum(review_state, _VALID_REVIEW_STATES, "unreviewed")
    f_mode = _clean_enum(filter_mode, _VALID_FILTER_MODES, "section")

    return DraftViewPayload(
        schema_version=DRAFT_VIEW_SCHEMA_VERSION,
        active_essay_id=_clean_optional_text(active_essay_id, max_chars=MAX_ID_CHARS),
        essay_title=clean_title,
        essay_title_subtitle=clean_sub,
        referencing_style=_clean_text(referencing_style, max_chars=64),
        phase=_clean_text(phase, max_chars=64),
        ui_language=_normalize_ui_language(ui_language),
        read_only=bool(read_only),
        ir_sha256=_clean_text(ir_sha256, max_chars=64),
        total_word_count=_clean_non_neg_int(total_word_count),
        selected_section_id=_clean_optional_text(selected_section_id, max_chars=MAX_ID_CHARS),
        selected_section_word_count=_clean_non_neg_int(selected_section_word_count),
        review_state=(
            "flagged" if r_state == "flagged" else "clear" if r_state == "clear" else "unreviewed"
        ),
        draft_approved_for_compile=bool(draft_approved_for_compile),
        total_note_count=_clean_non_neg_int(total_note_count),
        reviewer_note_count=_clean_non_neg_int(reviewer_note_count),
        decision_note_count=_clean_non_neg_int(decision_note_count),
        filter_mode=(
            "flagged" if f_mode == "flagged" else "search" if f_mode == "search" else "section"
        ),
        query=_clean_text(query, max_chars=MAX_QUERY_CHARS),
        truncated=bool(truncated),
        sections=tuple(clean_sections),
        paragraphs=tuple(clean_paragraphs),
        advisories=tuple(clean_advisories),
    )
