"""Deterministic edited Word (``.docx``) importer with Harvard-to-``@S#`` citation re-linking.

Converts a student-edited Word manuscript back into a typed ``ManuscriptIR`` for
roll-forward into a new version without touching the archived parent version:
- Uses ``word.docx_primitives`` and ``word.render.paragraph_segments`` (zero direct
  ``import docx`` calls).
- Strips cover metadata lines and the compiled References / Bibliography list.
- Maps headings back to ``parent_manuscript`` / ``contract.required_headings`` section IDs
  while assigning fresh ``sec-<n>`` IDs to newly added headings.
- Deterministically re-links Word ``CITATION`` fields and typed Harvard citations
  (parenthetical, multi-source semicolon lists, narrative, single/range pages) back to
  exact ``@S#`` markers ONLY when they match a single active ``EvidenceRecord`` unambiguously.
- Leaves ambiguous or unrecognized citations untouched in prose and records them in
  ``unrecognized_citations`` so Stage 4 Gate 1 catches and reports them honestly.
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from lxml import etree

from essay_writer.brief.cover_spec import cover_residue_line
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.citations.textutil import fold_name, is_reference_heading
from essay_writer.citations.writer_markers import (
    parse_markers,
    parse_secondary_citation_clause,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    RevisionDiff,
    SectionIR,
    StudentSeedNote,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.research.sources import is_organisation_name, surname
from essay_writer.word.docx_primitives import (
    COVER_WORD_COUNT_RE,
    MAX_DOCX_MEMBER_BYTES,
    SKIP_REVISION_TAGS,
    docx_style_names,
    is_page_break_paragraph,
    open_docx_safe,
    paragraph_style_name,
    paragraph_text,
    read_docx_bytes_bounded,
    read_zip_member_bounded,
    strip_control_and_bidi,
    validate_docx_archive,
)
from essay_writer.word.render import paragraph_segments, sanitize_citation_page

_REF_HEADING_EXTRA: Final[frozenset[str]] = frozenset(
    {
        "references",
        "reference list",
        "list of references",
        "bibliography",
        "works cited",
    }
)
_OPENING_BODY_HEADINGS: Final[frozenset[str]] = frozenset(
    {
        "introduction",
        "executive summary",
        "abstract",
        "overview",
        "background",
    }
)
_LEADING_HEADING_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:#{1,6}\s+)?(?:\d+(?:\.\d+){0,3}[.)]?\s+)?"
)
_HYPHEN_TRANS: Final[dict[int, str]] = str.maketrans(
    {"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-"}
)
_PAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:pp?\.?\s*)", re.IGNORECASE)
_PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"\s*[-–—]\s*")
_PAREN_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"\(([^()\n]{2,400})\)")
_CITE_ITEM_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)"
    r"(?P<year>(?:1[6-9]|20)\d{2}[a-z]?|n\.d\.|no\s+date)"
    r"(?:,\s*(?P<page_label>pp?\.?)\s*(?P<page>\d+(?:\s*[-–—]\s*\d+)?))?"
    r"\s*$",
    re.IGNORECASE,
)
_NARRATIVE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*(?P<year>(?:1[6-9]|20)\d{2}[a-z]?|n\.d\.|no\s+date)"
    r"(?:,\s*(?P<page_label>pp?\.?)\s*(?P<page>\d+(?:\s*[-–—]\s*\d+)?))?\s*\)",
    re.IGNORECASE,
)
_CITE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<prefix>(?:see|e\.g\.|cf\.|citing|quoted\s+in|cited\s+in),?\s+)",
    re.IGNORECASE,
)
_ET_AL_TAIL_RE: Final[re.Pattern[str]] = re.compile(r"\s+et\.?\s+al\.?$", re.IGNORECASE)
_AND_SEP_RE: Final[re.Pattern[str]] = re.compile(r"\s*(?:&|\band\b)\s*", re.IGNORECASE)
_OXFORD_COMMA_AND_RE: Final[re.Pattern[str]] = re.compile(r",\s+and\s+")
_COVER_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:module(?:\s+code|\s+title|\s+name)?|programme|program|course|tutor|lecturer|"
    r"instructor|student(?:\s+name|\s+number|\s+id|\s+no)?|registration(?:\s+number|\s+no)?|"
    r"candidate(?:\s+number)?|date|submission\s+date|due\s+date|word\s+count|counted\s+words|"
    r"assessment|assignment(?:\s+title)?|essay\s+title|title|name)\s*:",
    re.IGNORECASE,
)
_MODULE_CODE_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,8}\d{2,6}[A-Z]{0,4}\b")
_SENTENCE_SPLIT_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[.?!;:\n]")

MAX_TUTOR_COMMENTS: Final[int] = 200
MAX_TUTOR_COMMENT_CHARS: Final[int] = 2_000
MAX_TUTOR_EXCERPT_CHARS: Final[int] = 400
MAX_TUTOR_AUTHOR_CHARS: Final[int] = 120
MAX_TUTOR_DATE_CHARS: Final[int] = 64
MAX_TUTOR_HEADING_CHARS: Final[int] = 200
MAX_COMMENTS_XML_BYTES: Final[int] = 2 * 1024 * 1024
MAX_STYLES_XML_BYTES: Final[int] = 2 * 1024 * 1024

_W_NS: Final[str] = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W_COMMENT: Final[str] = f"{{{_W_NS}}}comment"
_W_COMMENT_RANGE_START: Final[str] = f"{{{_W_NS}}}commentRangeStart"
_W_COMMENT_RANGE_END: Final[str] = f"{{{_W_NS}}}commentRangeEnd"
_W_COMMENT_REFERENCE: Final[str] = f"{{{_W_NS}}}commentReference"
_W_ID: Final[str] = f"{{{_W_NS}}}id"
_W_AUTHOR: Final[str] = f"{{{_W_NS}}}author"
_W_DATE: Final[str] = f"{{{_W_NS}}}date"
_W_P: Final[str] = f"{{{_W_NS}}}p"
_W_PPR: Final[str] = f"{{{_W_NS}}}pPr"
_W_PSTYLE: Final[str] = f"{{{_W_NS}}}pStyle"
_W_STYLE: Final[str] = f"{{{_W_NS}}}style"
_W_STYLE_ID: Final[str] = f"{{{_W_NS}}}styleId"
_W_NAME: Final[str] = f"{{{_W_NS}}}name"
_W_VAL: Final[str] = f"{{{_W_NS}}}val"
_W_T: Final[str] = f"{{{_W_NS}}}t"
_W_TAB: Final[str] = f"{{{_W_NS}}}tab"
_W_BR: Final[str] = f"{{{_W_NS}}}br"
_W_CR: Final[str] = f"{{{_W_NS}}}cr"
_W_BODY: Final[str] = f"{{{_W_NS}}}body"
_UNSAFE_XML_DECL_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE
)
_SAFE_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)


@dataclass(frozen=True)
class TutorComment:
    """One sanitized Microsoft Word margin comment extracted from ``word/comments.xml``."""

    comment_id: str
    author: str
    date: str | None
    comment_text: str
    quoted_excerpt: str
    section_heading: str
    resolved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "comment_id": self.comment_id,
            "author": self.author,
            "date": self.date,
            "comment_text": self.comment_text,
            "quoted_excerpt": self.quoted_excerpt,
            "section_heading": self.section_heading,
            "resolved": self.resolved,
        }


@dataclass(frozen=True)
class WordImportResult:
    """Result of importing a student-edited ``.docx`` into a fresh ``ManuscriptIR``."""

    manuscript: ManuscriptIR
    docx_sha256: str
    relinked_citations: int
    unrecognized_citations: tuple[str, ...]
    stripped_cover_lines: int
    stripped_reference_lines: int
    tutor_comments: tuple[TutorComment, ...] = ()


@dataclass(frozen=True)
class _ExtractedParagraph:
    text: str
    is_heading_style: bool
    is_page_break: bool
    field_relinked: int


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _normalize_heading_key(text: str) -> str:
    cleaned = _LEADING_HEADING_PREFIX_RE.sub("", text.strip())
    cleaned = cleaned.rstrip(":").strip()
    return " ".join(cleaned.split()).casefold()


def _is_references_heading(text: str) -> bool:
    cleaned = text.strip().strip("#").strip("*").strip().rstrip(":").strip().casefold()
    if not cleaned:
        return False
    return is_reference_heading(cleaned) or cleaned in _REF_HEADING_EXTRA


def _normalize_author_key(text: str) -> str:
    folded = fold_name(text).translate(_HYPHEN_TRANS)
    folded = folded.replace("\u2018", "'").replace("\u2019", "'")
    folded = re.sub(r"\bet\.?\s+al\.?", "et al", folded, flags=re.IGNORECASE)
    folded = _AND_SEP_RE.sub(" and ", folded)
    folded = _OXFORD_COMMA_AND_RE.sub(" and ", folded)
    folded = re.sub(r"\s*,\s*", ", ", folded)
    folded = " ".join(folded.split()).strip(" ,.;:")
    return folded.casefold()


def _normalize_year_key(year: str) -> str:
    cleaned = " ".join(year.strip().split()).casefold()
    if cleaned in {"n.d.", "n.d", "no date"}:
        return "n.d."
    return cleaned


def _format_marker_item(source_id: str, raw_page: str) -> str:
    safe_page = sanitize_citation_page(raw_page)
    if safe_page is None:
        raise ValueError(f"Invalid citation page locator: {raw_page!r}")
    page = _PAGE_PREFIX_RE.sub("", safe_page).strip()
    if not page:
        return f"@{source_id}"
    if _PAGE_RANGE_SEP_RE.search(page):
        normalized_range = _PAGE_RANGE_SEP_RE.sub("-", page)
        return f"@{source_id}, pp. {normalized_range}"
    return f"@{source_id}, p. {page}"


def _quote_spans(text: str) -> list[tuple[int, int]]:
    """Linear-time scan returning character ranges inside straight or curly double quotes."""
    spans: list[tuple[int, int]] = []
    open_pos: int | None = None
    expected_close: str | None = None
    for idx, ch in enumerate(text):
        if open_pos is None:
            if ch == '"':
                open_pos = idx
                expected_close = '"'
            elif ch == "\u201c":
                open_pos = idx
                expected_close = "\u201d"
        elif ch == expected_close:
            spans.append((open_pos, idx + 1))
            open_pos = None
            expected_close = None
    return spans


def _bracket_marker_spans(text: str) -> list[tuple[int, int]]:
    return [(span.start, span.end) for span in parse_markers(text).spans]


def _overlaps_any(spans: Sequence[tuple[int, int]], start: int, end: int) -> bool:
    return any(left < end and start < right for left, right in spans)


def _evidence_to_harvard_sources(records: Sequence[EvidenceRecord]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rec in records:
        rows.append(
            {
                "short_id": rec.source_id,
                "id": rec.source_id,
                "source_id": rec.source_id,
                "title": rec.title,
                "author": "; ".join(rec.authors) if rec.authors else "",
                "year": rec.year,
            }
        )
    return rows


def _author_surname_from_entry(raw_author: str) -> str:
    cleaned = _ET_AL_TAIL_RE.sub("", raw_author.strip()).strip()
    if not cleaned:
        return ""
    if is_organisation_name(cleaned):
        return cleaned
    if "," in cleaned:
        return cleaned.split(",", 1)[0].strip()
    extracted = surname(cleaned)
    return extracted or cleaned


def _author_variants_for_record(rec: EvidenceRecord, rendered_author: str) -> set[str]:
    variants: set[str] = set()
    if rendered_author.strip():
        variants.add(rendered_author.strip())

    surnames: list[str] = []
    for raw in rec.authors:
        sn = _author_surname_from_entry(raw)
        if sn:
            surnames.append(sn)

    if len(surnames) == 1:
        variants.add(surnames[0])
    elif len(surnames) == 2:
        variants.add(f"{surnames[0]} and {surnames[1]}")
        variants.add(f"{surnames[0]} & {surnames[1]}")
    elif len(surnames) >= 3:
        variants.add(f"{surnames[0]} et al.")
        variants.add(f"{surnames[0]} et al")
        full_and = ", ".join(surnames[:-1]) + f" and {surnames[-1]}"
        full_amp = ", ".join(surnames[:-1]) + f" & {surnames[-1]}"
        variants.add(full_and)
        variants.add(full_amp)

    return {v for v in variants if v.strip()}


@dataclass(frozen=True)
class _CitationLookup:
    by_author_year: dict[tuple[str, str], tuple[str, ...]]
    known_norm_authors: tuple[str, ...]
    active_ids: frozenset[str]
    marker_sources: tuple[dict[str, Any], ...]

    def resolve(self, author_text: str, year_text: str) -> str | None:
        norm_a = _normalize_author_key(author_text)
        norm_y = _normalize_year_key(year_text)
        if not norm_a or not norm_y:
            return None
        matches = self.by_author_year.get((norm_a, norm_y))
        if matches is None or len(matches) != 1:
            return None
        return matches[0]


def _build_citation_lookup(evidence: EvidenceCatalog) -> _CitationLookup:
    active = evidence.active_records()
    source_rows = _evidence_to_harvard_sources(active)
    catalog = HarvardCatalog.from_sources(source_rows) if source_rows else None

    buckets: dict[tuple[str, str], list[str]] = {}
    all_authors: set[str] = set()

    def _register(author_surface: str, year_val: str, sid: str) -> None:
        norm_a = _normalize_author_key(author_surface)
        norm_y = _normalize_year_key(year_val)
        if not norm_a or not norm_y:
            return
        all_authors.add(norm_a)
        bucket = buckets.setdefault((norm_a, norm_y), [])
        if sid not in bucket:
            bucket.append(sid)

    for rec in active:
        rendered_author = ""
        rendered_year = rec.year
        if catalog is not None:
            try:
                rendered = catalog.cite({"source_id": rec.source_id, "form": "parenthetical"})
            except ValueError:
                rendered = ""
            if rendered.startswith("(") and rendered.endswith(")"):
                inner = rendered[1:-1].strip()
                tail = _CITE_ITEM_TAIL_RE.search(inner)
                if tail is not None:
                    rendered_author = inner[: tail.start()].strip()
                    rendered_year = tail.group("year").strip()

        variants = _author_variants_for_record(rec, rendered_author)
        base_year = rec.year.strip()
        for variant in variants:
            if base_year:
                _register(variant, base_year, rec.source_id)
            if rendered_year and rendered_year != base_year:
                _register(variant, rendered_year, rec.source_id)

    sorted_authors = tuple(sorted(all_authors, key=len, reverse=True))
    return _CitationLookup(
        by_author_year={k: tuple(v) for k, v in buckets.items()},
        known_norm_authors=sorted_authors,
        active_ids=frozenset(rec.source_id for rec in active),
        marker_sources=tuple(source_rows),
    )


def _extract_paragraphs(
    document: Any,
    lookup: _CitationLookup,
) -> tuple[list[_ExtractedParagraph], int]:
    style_names = docx_style_names(document)
    extracted: list[_ExtractedParagraph] = []
    total_field_relinked = 0

    for para in document.paragraphs:
        if is_page_break_paragraph(para._p):
            extracted.append(
                _ExtractedParagraph(
                    text="",
                    is_heading_style=False,
                    is_page_break=True,
                    field_relinked=0,
                )
            )
            continue

        style_name = paragraph_style_name(para, style_names)
        is_heading_style = style_name.casefold().startswith("heading")

        rebuilt: list[str] = []
        field_relinked = 0
        segments = paragraph_segments(para)
        if segments:
            for kind, payload in segments:
                if kind == "text":
                    rebuilt.append(strip_control_and_bidi(str(payload)))
                    continue
                items, visible = payload
                if items and all(
                    sid in lookup.active_ids and sanitize_citation_page(pg) is not None
                    for sid, pg in items
                ):
                    vis_clean = strip_control_and_bidi(str(visible)).strip()
                    if (
                        vis_clean.startswith("(")
                        and vis_clean.endswith(")")
                        and "cited" in vis_clean.casefold()
                    ):
                        if len(items) == 1:
                            secondary = parse_secondary_citation_clause(vis_clean[1:-1])
                            if secondary is not None:
                                primary_author, primary_year, _ = secondary
                                rebuilt.append(
                                    f"[{primary_author}, {primary_year}, cited in "
                                    f"{_format_marker_item(items[0][0], items[0][1])}]"
                                )
                                field_relinked += 1
                                continue
                        elif any(
                            parse_secondary_citation_clause(seg.strip()) is not None
                            for seg in vis_clean[1:-1].split(";")
                        ):
                            rebuilt.append(vis_clean)
                            continue
                    if (
                        len(items) == 1
                        and not vis_clean.startswith("(")
                        and not str(items[0][1]).strip()
                    ):
                        rebuilt.append(f"@{items[0][0]}")
                    else:
                        formatted = [_format_marker_item(sid, pg) for sid, pg in items]
                        rebuilt.append("[" + "; ".join(formatted) + "]")
                    field_relinked += len(items)
                else:
                    rebuilt.append(strip_control_and_bidi(str(visible)))
            text = "".join(rebuilt).strip()
        else:
            text = paragraph_text(para).strip()

        if not text:
            continue

        total_field_relinked += field_relinked
        extracted.append(
            _ExtractedParagraph(
                text=text,
                is_heading_style=is_heading_style,
                is_page_break=False,
                field_relinked=field_relinked,
            )
        )

    return extracted, total_field_relinked


def _is_explicit_cover_line(
    text: str,
    *,
    cover_values_norm: frozenset[str],
    cover_labels_norm: frozenset[str],
) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if COVER_WORD_COUNT_RE.match(stripped) or cover_residue_line(stripped):
        return True
    if _COVER_LABEL_RE.match(stripped):
        return True
    if ":" in stripped:
        label_part = " ".join(stripped.split(":", 1)[0].strip().casefold().split())
        if label_part in cover_labels_norm:
            return True
    norm = " ".join(stripped.split()).casefold()
    if norm in cover_values_norm:
        return True
    return False


def _looks_like_cover_block(
    lines: Sequence[_ExtractedParagraph],
    *,
    cover_values_norm: frozenset[str],
    cover_labels_norm: frozenset[str],
) -> bool:
    if not lines:
        return False
    for item in lines:
        text = item.text.strip()
        if not text:
            continue
        if _is_explicit_cover_line(
            text,
            cover_values_norm=cover_values_norm,
            cover_labels_norm=cover_labels_norm,
        ):
            continue
        if _MODULE_CODE_LINE_RE.match(text) and len(text.split()) <= 12:
            continue
        # A title line on a cover page is short and does not contain multi-sentence prose.
        if len(text.split()) <= 25 and ". " not in text and "@S" not in text:
            continue
        return False
    return True


def _strip_cover_and_references(
    paragraphs: Sequence[_ExtractedParagraph],
    *,
    contract: AssignmentContract | None,
    parent_manuscript: ManuscriptIR | None,
) -> tuple[list[_ExtractedParagraph], str, int, int]:
    known_body_headings: set[str] = set()
    if contract is not None:
        for req in contract.required_headings:
            key = _normalize_heading_key(req)
            if key:
                known_body_headings.add(key)
    if parent_manuscript is not None:
        for sec in parent_manuscript.sections:
            key = _normalize_heading_key(sec.heading)
            if key:
                known_body_headings.add(key)

    cover_values_norm: set[str] = set()
    cover_labels_norm: set[str] = set()
    if contract is not None:
        for field in contract.cover_spec.required_fields:
            cleaned = " ".join(field.strip().rstrip(":").casefold().split())
            if cleaned:
                cover_labels_norm.add(cleaned)
        for key, val in contract.cover_spec.field_values:
            k_norm = " ".join(key.strip().rstrip(":").casefold().split())
            v_norm = " ".join(val.strip().casefold().split())
            if k_norm:
                cover_labels_norm.add(k_norm)
            if v_norm:
                cover_values_norm.add(v_norm)
                if k_norm:
                    cover_values_norm.add(f"{k_norm}: {v_norm}")
    frozen_cover_values = frozenset(cover_values_norm)
    frozen_cover_labels = frozenset(cover_labels_norm)

    # Step A: Determine cover boundary.
    body_start = 0
    cover_title_candidate = ""
    stripped_cover = 0

    def _pick_cover_title(cover_items: Sequence[_ExtractedParagraph]) -> str:
        for item in cover_items:
            t = item.text.strip()
            if not t:
                continue
            if _is_explicit_cover_line(
                t,
                cover_values_norm=frozen_cover_values,
                cover_labels_norm=frozen_cover_labels,
            ):
                continue
            if _MODULE_CODE_LINE_RE.match(t) and len(t.split()) <= 10:
                continue
            return t
        return ""

    # 1. Explicit page break before the first body heading (within first 25 non-empty lines).
    non_empty_count = 0
    page_break_idx: int | None = None
    first_heading_idx: int | None = None
    for idx, item in enumerate(paragraphs):
        if item.is_page_break:
            if non_empty_count > 0:
                page_break_idx = idx
            break
        if not item.text.strip():
            continue
        norm_h = _normalize_heading_key(item.text)
        is_body_h = (
            item.is_heading_style
            or norm_h in known_body_headings
            or (non_empty_count > 0 and norm_h in _OPENING_BODY_HEADINGS)
        )
        if is_body_h:
            first_heading_idx = idx
            break
        non_empty_count += 1
        if non_empty_count >= 25:
            break

    if page_break_idx is not None:
        cover_slice = [p for p in paragraphs[:page_break_idx] if not p.is_page_break and p.text]
        cover_title_candidate = _pick_cover_title(cover_slice)
        stripped_cover = len(cover_slice)
        body_start = page_break_idx + 1
    elif first_heading_idx is not None and first_heading_idx > 0:
        prefix_slice = [p for p in paragraphs[:first_heading_idx] if not p.is_page_break and p.text]
        if _looks_like_cover_block(
            prefix_slice,
            cover_values_norm=frozen_cover_values,
            cover_labels_norm=frozen_cover_labels,
        ):
            cover_title_candidate = _pick_cover_title(prefix_slice)
            stripped_cover = len(prefix_slice)
            body_start = first_heading_idx

    # Step B: Walk body paragraphs, stripping stray cover residue and References section.
    body_paragraphs: list[_ExtractedParagraph] = []
    stripped_refs = 0
    in_references = False
    leading_plain_zone = body_start == 0 and first_heading_idx is None

    for item in paragraphs[body_start:]:
        if item.is_page_break or not item.text.strip():
            continue
        text = item.text.strip()

        if in_references:
            if item.is_heading_style and not _is_references_heading(text):
                in_references = False
            else:
                stripped_refs += 1
                continue

        if _is_references_heading(text):
            in_references = True
            stripped_refs += 1
            continue

        if leading_plain_zone and _is_explicit_cover_line(
            text,
            cover_values_norm=frozen_cover_values,
            cover_labels_norm=frozen_cover_labels,
        ):
            stripped_cover += 1
            continue
        leading_plain_zone = False

        if COVER_WORD_COUNT_RE.match(text) or cover_residue_line(text):
            stripped_cover += 1
            continue

        body_paragraphs.append(item)

    return body_paragraphs, cover_title_candidate, stripped_cover, stripped_refs


def _relink_parenthetical_citations(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int, list[str]]:
    quote_spans = _quote_spans(text)
    marker_spans = _bracket_marker_spans(text)
    relinked = 0
    unrecognized: list[str] = []

    replacements: list[tuple[int, int, str]] = []
    for match in _PAREN_SPAN_RE.finditer(text):
        start, end = match.span()
        if _overlaps_any(quote_spans, start, end) or _overlaps_any(marker_spans, start, end):
            continue
        inner = match.group(1).strip()
        if not inner:
            continue
        raw_parts = [part.strip() for part in inner.split(";") if part.strip()]
        if not raw_parts:
            continue

        resolved_markers: list[str] = []
        unresolved_parts: list[str] = []
        saw_any_citation = False

        for part in raw_parts:
            pref_match = _CITE_PREFIX_RE.match(part)
            prefix_text = pref_match.group("prefix") if pref_match is not None else ""
            candidate = part[len(prefix_text) :].strip() if prefix_text else part
            secondary = parse_secondary_citation_clause(candidate)
            if secondary is not None:
                primary_author, primary_year, sec_tail = secondary
                sec_match = _CITE_ITEM_TAIL_RE.search(sec_tail)
                if sec_match is not None:
                    sec_author = sec_tail[: sec_match.start()].strip()
                    sec_year = sec_match.group("year").strip()
                    sec_page = (sec_match.group("page") or "").strip()
                    if sec_author and any(ch.isupper() for ch in sec_author):
                        saw_any_citation = True
                        sid = lookup.resolve(sec_author, sec_year)
                        if sid is not None:
                            resolved_markers.append(
                                f"{primary_author}, {primary_year}, cited in "
                                f"{_format_marker_item(sid, sec_page)}"
                            )
                            continue
                        unresolved_parts.append(part)
                        continue
            tail = _CITE_ITEM_TAIL_RE.search(candidate)
            if tail is None:
                unresolved_parts.append(part)
                continue
            author_part = candidate[: tail.start()].strip()
            year_part = tail.group("year").strip()
            page_part = (tail.group("page") or "").strip()
            if not author_part or not any(ch.isupper() for ch in author_part):
                unresolved_parts.append(part)
                continue
            saw_any_citation = True
            sid = lookup.resolve(author_part, year_part) if not prefix_text else None
            if sid is not None:
                resolved_markers.append(_format_marker_item(sid, page_part))
            else:
                # If a prefix like "see " was present, try resolving without prefix; if it resolves,
                # still convert cleanly unless ambiguous, keeping no prose loss.
                if prefix_text:
                    sid_no_pref = lookup.resolve(author_part, year_part)
                    if sid_no_pref is not None:
                        resolved_markers.append(_format_marker_item(sid_no_pref, page_part))
                        continue
                unresolved_parts.append(part)

        if not saw_any_citation:
            continue

        if resolved_markers and not unresolved_parts:
            replacements.append((start, end, "[" + "; ".join(resolved_markers) + "]"))
            relinked += len(resolved_markers)
        elif resolved_markers and unresolved_parts:
            kept = "(" + "; ".join(unresolved_parts) + ")"
            replacements.append((start, end, "[" + "; ".join(resolved_markers) + "] " + kept))
            relinked += len(resolved_markers)
            unrecognized.append(kept)
        else:
            # Verify it is an author-year hit (not a date like "(in 2020)") before recording.
            if parse_markers(match.group(0)).author_year_hits(lookup.marker_sources):
                unrecognized.append(match.group(0))

    if not replacements:
        return text, relinked, unrecognized

    out = text
    for start, end, repl in reversed(replacements):
        out = out[:start] + repl + out[end:]
    return out, relinked, unrecognized


def _match_preceding_author(
    clause_before: str,
    year_text: str,
    lookup: _CitationLookup,
) -> tuple[int, str] | None:
    """Find the longest trailing author phrase in ``clause_before`` that uniquely resolves with ``year_text``."""
    stripped_right = clause_before.rstrip()
    if not stripped_right:
        return None

    # Candidate token start offsets from right to left (bounded to last 10 whitespace-delimited tokens).
    token_starts = [m.start() for m in re.finditer(r"\S+", stripped_right)]
    if not token_starts:
        return None
    candidate_starts = token_starts[-10:]

    best: tuple[int, str] | None = None
    for pos in candidate_starts:
        phrase = stripped_right[pos:].strip()
        if not phrase or not phrase[0].isupper():
            continue
        # Ensure we don't match across possessive suffix like "Smith's" as bare "Smith".
        if phrase.endswith(("'s", "\u2019s", "'", "\u2019")):
            continue
        sid = lookup.resolve(phrase, year_text)
        if sid is not None:
            # Earliest `pos` = longest matching author string (e.g. "Smith and Jones" over "Jones").
            best = (pos, sid)
            break
    return best


def _relink_narrative_citations(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int]:
    quote_spans = _quote_spans(text)
    marker_spans = _bracket_marker_spans(text)
    relinked = 0
    replacements: list[tuple[int, int, str]] = []

    for match in _NARRATIVE_PAREN_RE.finditer(text):
        p_start, p_end = match.span()
        if _overlaps_any(quote_spans, p_start, p_end) or _overlaps_any(
            marker_spans, p_start, p_end
        ):
            continue

        # Scan backward within the current clause (stop at sentence/clause punctuation).
        clause_floor = 0
        for sep in _SENTENCE_SPLIT_CHAR_RE.finditer(text, 0, p_start):
            dot_idx = sep.start()
            # Don't split on "et al." or single initial "."
            if text[dot_idx] == ".":
                before_dot = text[max(0, dot_idx - 6) : dot_idx].casefold()
                if before_dot.endswith("et al") or (
                    dot_idx >= 1
                    and text[dot_idx - 1].isupper()
                    and (dot_idx == 1 or not text[dot_idx - 2].isalpha())
                ):
                    continue
            clause_floor = sep.end()

        clause_before = text[clause_floor:p_start]
        year_part = match.group("year").strip()
        page_part = (match.group("page") or "").strip()

        matched = _match_preceding_author(clause_before, year_part, lookup)
        if matched is None:
            continue

        rel_author_start, sid = matched
        abs_author_start = clause_floor + rel_author_start
        if _overlaps_any(quote_spans, abs_author_start, p_end) or _overlaps_any(
            marker_spans, abs_author_start, p_end
        ):
            continue

        if page_part:
            # Preserve the student's narrative author subject and attach a verified [@S#, p. N] marker.
            marker = "[" + _format_marker_item(sid, page_part) + "]"
            replacements.append((p_start, p_end, marker))
        else:
            # Bare @S# renders back to exact Harvard narrative "Author (Year)".
            replacements.append((abs_author_start, p_end, f"@{sid}"))
        relinked += 1

    if not replacements:
        return text, 0

    # Guard against overlapping replacements if any occurred.
    replacements.sort(key=lambda item: item[0])
    filtered: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, repl in replacements:
        if start < last_end:
            continue
        filtered.append((start, end, repl))
        last_end = end

    out = text
    for start, end, repl in reversed(filtered):
        out = out[:start] + repl + out[end:]
    return out, len(filtered)


def _relink_paragraph_citations(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int, list[str]]:
    step1, relinked_paren, unrecognized = _relink_parenthetical_citations(text, lookup)
    step2, relinked_narr = _relink_narrative_citations(step1, lookup)

    # Record any remaining author-year citations outside direct quotes so Gate 1 matches our report.
    quote_spans = _quote_spans(step2)
    masked_quotes = list(step2)
    for left, right in quote_spans:
        for idx in range(left, right):
            masked_quotes[idx] = " "
    remaining_hits = parse_markers("".join(masked_quotes)).author_year_hits(lookup.marker_sources)
    for hit in remaining_hits:
        if hit not in unrecognized:
            unrecognized.append(hit)

    return step2, relinked_paren + relinked_narr, unrecognized


def _parse_xml_safe(raw: bytes) -> Any | None:
    """Parse bounded OOXML bytes with DTD/entity resolution strictly disabled."""
    if not raw or not raw.strip():
        return None
    if _UNSAFE_XML_DECL_RE.search(raw) is not None:
        return None
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        collect_ids=False,
    )
    try:
        return etree.fromstring(raw, parser=parser)
    except etree.LxmlError:
        return None


def _find_zip_member(archive: zipfile.ZipFile, target_path: str) -> str | None:
    """Locate a ZIP member by exact path first, then case-insensitive normalized path."""
    names = archive.namelist()
    if target_path in names:
        return target_path
    target_folded = target_path.lstrip("/").casefold()
    for name in names:
        if name.lstrip("/").casefold() == target_folded:
            return name
    return None


def _sanitize_single_line(text: str, max_len: int) -> str:
    cleaned = " ".join(strip_control_and_bidi(text).split())
    if len(cleaned) > max_len:
        return cleaned[:max_len].rstrip()
    return cleaned


def _sanitize_comment_body(text: str) -> str:
    cleaned = strip_control_and_bidi(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in cleaned.split("\n")]
    joined = "\n".join(line for line in lines if line).strip()
    if len(joined) > MAX_TUTOR_COMMENT_CHARS:
        return joined[:MAX_TUTOR_COMMENT_CHARS].rstrip()
    return joined


def _sanitize_comment_date(raw: str | None) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = _sanitize_single_line(raw, MAX_TUTOR_DATE_CHARS)
    if not cleaned:
        return None
    if _SAFE_ISO_DATE_RE.fullmatch(cleaned) is None:
        return None
    return cleaned


def _collect_comment_node_text(comment_el: Any) -> str:
    """Extract revision-aware text from one ``<w:comment>`` element."""
    p_nodes = comment_el.findall(_W_P)
    if p_nodes:
        parts = [paragraph_text(p_el).strip() for p_el in p_nodes]
        return _sanitize_comment_body("\n".join(part for part in parts if part))

    chunks: list[str] = []

    def _walk(node: Any) -> None:
        tag = getattr(node, "tag", None)
        if tag in SKIP_REVISION_TAGS:
            return
        if tag == _W_T:
            if node.text:
                chunks.append(node.text)
            return
        if tag == _W_TAB:
            chunks.append(" ")
            return
        if tag in (_W_BR, _W_CR):
            chunks.append("\n")
            return
        for child in node:
            _walk(child)

    _walk(comment_el)
    return _sanitize_comment_body("".join(chunks))


def _parse_styles_map(styles_root: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}
    if styles_root is None:
        return mapping
    for child in styles_root:
        if getattr(child, "tag", None) != _W_STYLE:
            continue
        sid = child.get(_W_STYLE_ID)
        if not sid:
            continue
        name_el = child.find(_W_NAME)
        raw_name = name_el.get(_W_VAL) if name_el is not None else None
        mapping[sid] = str(raw_name or sid)
    return mapping


def _p_element_style_name(p_el: Any, style_names: Mapping[str, str]) -> str:
    p_pr = p_el.find(_W_PPR)
    p_style = p_pr.find(_W_PSTYLE) if p_pr is not None else None
    if p_style is None:
        return "Normal"
    sid = p_style.get(_W_VAL)
    if not sid:
        return "Normal"
    return style_names.get(sid, sid)


def _collect_document_comment_anchors(
    body_el: Any,
    *,
    known_ids: frozenset[str],
    style_names: Mapping[str, str],
    known_headings: frozenset[str] = frozenset(),
) -> tuple[dict[str, str], dict[str, str]]:
    """Map Word comment ``w:id`` values to revision-aware anchored excerpts and section headings."""
    if body_el is None or not known_ids:
        return {}, {}

    excerpt_cap = MAX_TUTOR_EXCERPT_CHARS * 2
    active_ids: list[str] = []
    excerpt_chunks: dict[str, list[str]] = {}
    excerpt_lens: dict[str, int] = {}
    fallback_para: dict[str, str] = {}
    anchor_headings: dict[str, str] = {}

    current_heading = ""
    current_para_el: Any = None
    current_para_text_cache: str | None = None

    def _current_para_visible() -> str:
        nonlocal current_para_text_cache
        if current_para_el is None:
            return ""
        if current_para_text_cache is None:
            current_para_text_cache = paragraph_text(current_para_el).strip()
        return current_para_text_cache

    def _close_ranges_inside_skipped(node: Any) -> None:
        if not active_ids:
            return
        for descendant in node.iter(_W_COMMENT_RANGE_END):
            cid = descendant.get(_W_ID)
            if cid in active_ids:
                active_ids.remove(cid)

    def _append_active(piece: str) -> None:
        if not piece or not active_ids:
            return
        for cid in active_ids:
            cur_len = excerpt_lens.get(cid, 0)
            if cur_len >= excerpt_cap:
                continue
            take = piece[: excerpt_cap - cur_len]
            excerpt_chunks.setdefault(cid, []).append(take)
            excerpt_lens[cid] = cur_len + len(take)

    def _walk(node: Any, *, in_para: bool) -> None:
        nonlocal current_heading, current_para_el, current_para_text_cache
        tag = getattr(node, "tag", None)
        if tag in SKIP_REVISION_TAGS:
            _close_ranges_inside_skipped(node)
            return

        if tag == _W_COMMENT_RANGE_START:
            cid = node.get(_W_ID)
            if cid is not None and cid in known_ids:
                if cid not in active_ids:
                    active_ids.append(cid)
                anchor_headings.setdefault(cid, current_heading)
                if current_para_el is not None:
                    fallback_para.setdefault(cid, _current_para_visible())
            return

        if tag == _W_COMMENT_RANGE_END:
            cid = node.get(_W_ID)
            if cid is not None and cid in active_ids:
                active_ids.remove(cid)
            return

        if tag == _W_COMMENT_REFERENCE:
            cid = node.get(_W_ID)
            if cid is not None and cid in known_ids:
                anchor_headings.setdefault(cid, current_heading)
                if current_para_el is not None:
                    fallback_para.setdefault(cid, _current_para_visible())
            return

        if tag == _W_P and not in_para:
            if active_ids:
                for cid in active_ids:
                    if excerpt_chunks.get(cid) and excerpt_lens.get(cid, 0) < excerpt_cap:
                        excerpt_chunks[cid].append(" ")
                        excerpt_lens[cid] = excerpt_lens.get(cid, 0) + 1
            prev_para = current_para_el
            prev_cache = current_para_text_cache
            current_para_el = node
            current_para_text_cache = None

            style_name = _p_element_style_name(node, style_names)
            is_heading_style = style_name.casefold().startswith("heading")
            if is_heading_style or known_headings:
                p_txt = _current_para_visible()
                if p_txt and not _is_references_heading(p_txt):
                    norm_h = _normalize_heading_key(p_txt)
                    if is_heading_style or (norm_h in known_headings and len(p_txt.split()) <= 20):
                        current_heading = _sanitize_single_line(p_txt, MAX_TUTOR_HEADING_CHARS)

            for child in node:
                _walk(child, in_para=True)

            current_para_el = prev_para
            current_para_text_cache = prev_cache
            return

        if tag == _W_T:
            if node.text:
                _append_active(node.text)
            return

        if tag in (_W_TAB, _W_BR, _W_CR):
            _append_active(" ")
            return

        for child in node:
            _walk(child, in_para=in_para)

    for child in body_el:
        _walk(child, in_para=False)

    excerpts: dict[str, str] = {}
    headings: dict[str, str] = {}
    for cid in known_ids:
        raw_range = "".join(excerpt_chunks.get(cid, ()))
        cleaned = _sanitize_single_line(raw_range, MAX_TUTOR_EXCERPT_CHARS)
        if not cleaned:
            cleaned = _sanitize_single_line(fallback_para.get(cid, ""), MAX_TUTOR_EXCERPT_CHARS)
        excerpts[cid] = cleaned
        headings[cid] = anchor_headings.get(cid, "")
    return excerpts, headings


def _extract_docx_comments_from_bytes(
    raw_bytes: bytes,
    *,
    document: Any | None = None,
    known_headings: frozenset[str] = frozenset(),
) -> tuple[TutorComment, ...]:
    """Extract bounded, sanitized tutor comments from pre-validated ``.docx`` archive bytes."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
            comments_member = _find_zip_member(archive, "word/comments.xml")
            if comments_member is None:
                return ()
            try:
                comments_bytes = read_zip_member_bounded(
                    archive, comments_member, MAX_COMMENTS_XML_BYTES
                )
            except ValueError:
                return ()

            comments_root = _parse_xml_safe(comments_bytes)
            if comments_root is None:
                return ()

            raw_entries: list[tuple[str, str, str | None, str]] = []
            for comment_el in comments_root.iter(_W_COMMENT):
                if len(raw_entries) >= MAX_TUTOR_COMMENTS:
                    break
                comment_text = _collect_comment_node_text(comment_el)
                if not comment_text:
                    continue
                raw_id = str(comment_el.get(_W_ID) or "")
                author = (
                    _sanitize_single_line(
                        str(comment_el.get(_W_AUTHOR) or ""), MAX_TUTOR_AUTHOR_CHARS
                    )
                    or "Tutor"
                )
                date_val = _sanitize_comment_date(comment_el.get(_W_DATE))
                raw_entries.append((raw_id, author, date_val, comment_text))

            if not raw_entries:
                return ()

            known_ids = frozenset(raw_id for raw_id, _, _, _ in raw_entries if raw_id)
            body_el: Any = None
            style_names: dict[str, str] = {}

            if document is not None:
                doc_el = getattr(document, "element", None)
                body_el = getattr(doc_el, "body", None) if doc_el is not None else None
                style_names = docx_style_names(document)
            else:
                styles_member = _find_zip_member(archive, "word/styles.xml")
                if styles_member is not None:
                    try:
                        styles_bytes = read_zip_member_bounded(
                            archive, styles_member, MAX_STYLES_XML_BYTES
                        )
                        style_names = _parse_styles_map(_parse_xml_safe(styles_bytes))
                    except ValueError:
                        style_names = {}
                doc_member = _find_zip_member(archive, "word/document.xml")
                if doc_member is not None:
                    try:
                        doc_bytes = read_zip_member_bounded(
                            archive, doc_member, MAX_DOCX_MEMBER_BYTES
                        )
                        doc_root = _parse_xml_safe(doc_bytes)
                        if doc_root is not None:
                            body_el = doc_root.find(_W_BODY)
                    except ValueError:
                        body_el = None

            excerpts, headings = _collect_document_comment_anchors(
                body_el,
                known_ids=known_ids,
                style_names=style_names,
                known_headings=known_headings,
            )

            extracted: list[TutorComment] = []
            for idx, (raw_id, author, date_val, comment_text) in enumerate(raw_entries, start=1):
                extracted.append(
                    TutorComment(
                        comment_id=f"tutor-comment-{idx}",
                        author=author,
                        date=date_val,
                        comment_text=comment_text,
                        quoted_excerpt=excerpts.get(raw_id, ""),
                        section_heading=headings.get(raw_id, ""),
                        resolved=False,
                    )
                )
            return tuple(extracted)
    except (zipfile.BadZipFile, KeyError, OSError):
        return ()


def extract_docx_comments(docx_path: Path) -> tuple[TutorComment, ...]:
    """Safely extract bounded Microsoft Word margin comments from ``word/comments.xml``."""
    raw_bytes = read_docx_bytes_bounded(Path(docx_path))
    validate_docx_archive(raw_bytes)
    return _extract_docx_comments_from_bytes(raw_bytes)


def _build_section_id_resolver(
    *,
    contract: AssignmentContract | None,
    parent_manuscript: ManuscriptIR | None,
) -> tuple[
    dict[str, tuple[str, bool]],
    dict[str, tuple[StudentSeedNote, ...]],
    set[str],
]:
    by_heading: dict[str, tuple[str, bool]] = {}
    seeds_by_sec_id: dict[str, tuple[StudentSeedNote, ...]] = {}
    used_ids: set[str] = set()

    if parent_manuscript is not None:
        for sec in parent_manuscript.sections:
            used_ids.add(sec.section_id)
            key = _normalize_heading_key(sec.heading)
            if key and key not in by_heading:
                by_heading[key] = (sec.section_id, sec.heading_locked_by_outline)
            sec_seeds = tuple(
                n for n in parent_manuscript.seed_notes if n.section_id == sec.section_id
            )
            if sec_seeds:
                seeds_by_sec_id[sec.section_id] = sec_seeds

    if contract is not None:
        for idx, req in enumerate(contract.required_headings, start=1):
            key = _normalize_heading_key(req)
            if key and key not in by_heading:
                cand_id = f"sec-{idx}"
                while cand_id in used_ids:
                    idx += 1
                    cand_id = f"sec-{idx}"
                used_ids.add(cand_id)
                by_heading[key] = (cand_id, False)

    return by_heading, seeds_by_sec_id, used_ids


def import_edited_word_manuscript(
    docx_path: Path,
    *,
    sequence_id: str,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog,
    parent_manuscript: ManuscriptIR | None,
) -> WordImportResult:
    """Import a student-edited ``.docx`` file into a clean, re-linked ``ManuscriptIR``."""
    if not isinstance(sequence_id, str) or not sequence_id.strip():
        raise ValueError("sequence_id must be a non-empty string.")
    if not isinstance(evidence, EvidenceCatalog):
        raise TypeError(f"evidence must be EvidenceCatalog, got {type(evidence).__name__}")

    target = Path(docx_path)
    if target.suffix.lower() != ".docx":
        raise ValueError("Edited draft must be a Word (.docx) file.")

    raw_bytes = read_docx_bytes_bounded(target)
    docx_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    document = open_docx_safe(raw_bytes)

    lookup = _build_citation_lookup(evidence)
    extracted, field_relinked = _extract_paragraphs(document, lookup)
    body_paragraphs, cover_title, stripped_cover, stripped_refs = _strip_cover_and_references(
        extracted,
        contract=contract,
        parent_manuscript=parent_manuscript,
    )

    if not body_paragraphs:
        raise ValueError(
            "No essay body paragraphs were found in that Word document after removing cover and reference lines."
        )

    by_heading, seeds_by_sec_id, used_ids = _build_section_id_resolver(
        contract=contract,
        parent_manuscript=parent_manuscript,
    )
    known_headings_set = frozenset(by_heading.keys())
    tutor_comments = _extract_docx_comments_from_bytes(
        raw_bytes,
        document=document,
        known_headings=known_headings_set,
    )

    grouped: list[tuple[str, list[str]]] = []
    current_heading = ""
    current_paras: list[str] = []
    relinked_text_total = 0
    unrecognized_all: list[str] = []

    for item in body_paragraphs:
        norm_h = _normalize_heading_key(item.text)
        is_heading = item.is_heading_style or (
            norm_h in known_headings_set and len(item.text.split()) <= 20
        )
        if is_heading:
            if current_heading or current_paras:
                grouped.append((current_heading, current_paras))
            current_heading = item.text.strip()
            current_paras = []
            continue

        relinked_para, relinked_n, unrec = _relink_paragraph_citations(item.text, lookup)
        relinked_text_total += relinked_n
        for hit in unrec:
            if hit not in unrecognized_all:
                unrecognized_all.append(hit)
        current_paras.append(relinked_para)

    if current_heading or current_paras:
        grouped.append((current_heading, current_paras))

    # Drop headings that ended up with zero body paragraphs only if other sections have body prose,
    # and refuse if total body prose across all sections is empty.
    non_empty_groups = [(h, ps) for h, ps in grouped if any(p.strip() for p in ps)]
    if not non_empty_groups:
        raise ValueError(
            "No essay body paragraphs were found in that Word document after removing cover and reference lines."
        )

    assigned_ids: set[str] = set()
    next_sec_counter = 1

    def _allocate_fresh_sec_id() -> str:
        nonlocal next_sec_counter
        while True:
            cand = f"sec-{next_sec_counter}"
            next_sec_counter += 1
            if cand not in assigned_ids and cand not in used_ids:
                assigned_ids.add(cand)
                return cand

    sections_ir: list[SectionIR] = []
    for idx, (heading_text, para_list) in enumerate(non_empty_groups):
        resolved_heading = heading_text
        if not resolved_heading:
            if parent_manuscript is not None and idx < len(parent_manuscript.sections):
                resolved_heading = parent_manuscript.sections[idx].heading
            elif contract is not None and idx < len(contract.required_headings):
                resolved_heading = contract.required_headings[idx]
            else:
                resolved_heading = "Main Body"

        norm_h = _normalize_heading_key(resolved_heading)
        if norm_h in by_heading and by_heading[norm_h][0] not in assigned_ids:
            sec_id, heading_locked = by_heading[norm_h]
            assigned_ids.add(sec_id)
        else:
            sec_id = _allocate_fresh_sec_id()
            heading_locked = False

        sec_seeds = seeds_by_sec_id.get(sec_id, ())
        sections_ir.append(
            parse_section_markdown(
                sec_id,
                resolved_heading,
                "\n\n".join(para_list),
                heading_locked=heading_locked,
                seed_notes=sec_seeds,
            )
        )

    resolved_title = (
        parent_manuscript.title.strip()
        if parent_manuscript is not None and parent_manuscript.title.strip()
        else (
            cover_title.strip()
            if cover_title.strip()
            else (
                contract.question.strip()
                if contract is not None and contract.question.strip()
                else sequence_id.strip()
            )
        )
    )
    contract_sha = (
        contract.content_sha256()
        if contract is not None
        else (parent_manuscript.contract_sha256 if parent_manuscript is not None else "")
    )
    prior_log = parent_manuscript.student_revision_log if parent_manuscript is not None else ()
    import_diff = RevisionDiff(
        revision=1,
        section_id="all",
        actor="student",
        summary=f"Imported edited Word draft ({target.name})",
        timestamp_utc=_utc_now_iso(),
    )

    manuscript = ManuscriptIR(
        sequence_id=sequence_id.strip(),
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=evidence.catalog_sha256,
        title=resolved_title,
        sections=tuple(sections_ir),
        rejected_source_ids=(
            parent_manuscript.rejected_source_ids if parent_manuscript is not None else ()
        ),
        seed_notes=parent_manuscript.seed_notes if parent_manuscript is not None else (),
        student_revision_log=(*prior_log, import_diff),
    )

    return WordImportResult(
        manuscript=manuscript,
        docx_sha256=docx_sha256,
        relinked_citations=field_relinked + relinked_text_total,
        unrecognized_citations=tuple(unrecognized_all),
        stripped_cover_lines=stripped_cover,
        stripped_reference_lines=stripped_refs,
        tutor_comments=tutor_comments,
    )
