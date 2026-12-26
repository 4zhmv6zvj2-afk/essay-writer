"""Paragraph extraction and cover/reference stripping for edited Word import."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from essay_writer.brief.cover_spec import cover_residue_line
from essay_writer.citations.writer_markers import (
    is_reference_line,
    parse_secondary_citation_clause,
)
from essay_writer.domain.ir import AssignmentContract, ManuscriptIR
from essay_writer.domain.manuscript_codec import NON_PAGE_LOCATOR_PAT
from essay_writer.engine.word_import_lookup import (
    HYPHEN_TRANS,
    PAGE_LIST_CORE,
    CitationLookup,
)
from essay_writer.engine.word_import_ooxml import (
    citation_field_visible_edited,
    cover_table_row_is_explicit,
    extract_body_and_table_entries,
    looks_like_cover_block_texts,
    preserve_narrative_field_author,
)
from essay_writer.engine.word_import_relink import (
    BARE_YEAR_PAGE_RE,
    CITE_PREFIX_RE,
    PAGE_RANGE_SEP_RE,
    format_marker_item,
    parse_author_years_part,
    parse_narrative_year_body,
)
from essay_writer.word.citation_fields import (
    SECONDARY_PHRASE_RE,
    format_secondary_citation_item,
    normalize_secondary_clause,
)
from essay_writer.word.docx_primitives import (
    COVER_WORD_COUNT_RE,
    docx_style_names,
    is_page_break_paragraph,
    is_references_heading,
    normalize_heading_key,
    paragraph_style_name,
    paragraph_text,
    strip_control_and_bidi,
)
from essay_writer.word.render import paragraph_segments, sanitize_citation_page

_OPENING_BODY_HEADINGS: Final[frozenset[str]] = frozenset(
    {
        "introduction",
        "executive summary",
        "abstract",
        "overview",
        "background",
    }
)
_COVER_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:module(?:\s+code|\s+title|\s+name)?|programme|program|course|tutor|lecturer|"
    r"instructor|student(?:\s+name|\s+number|\s+id|\s+no)?|registration(?:\s+number|\s+no)?|"
    r"candidate(?:\s+number)?|date|submission\s+date|due\s+date|word\s+count|counted\s+words|"
    r"assessment|assignment(?:\s+title)?|essay\s+title|title|name)\s*:",
    re.IGNORECASE,
)
_MODULE_CODE_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,8}\d{2,6}[A-Z]{0,4}\b")
_VIS_PAGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?i)(?:,\s*+({NON_PAGE_LOCATOR_PAT})|\bpp?\.?\s*+({PAGE_LIST_CORE})|:\s*+({PAGE_LIST_CORE})(?!:))"
)


@dataclass(frozen=True)
class ExtractedParagraph:
    text: str
    is_heading_style: bool
    is_page_break: bool
    field_relinked: int


def _norm_field_page_key(raw_page: str) -> str:
    return PAGE_RANGE_SEP_RE.sub("-", raw_page.translate(HYPHEN_TRANS))


def _citation_field_visible_edited(
    items: Sequence[tuple[str, str]],
    vis_clean: str,
    lookup: CitationLookup,
) -> bool:
    """Return True when a student visibly edited a Word CITATION field away from its hidden instrText."""
    return citation_field_visible_edited(
        items,
        vis_clean,
        lookup,
        vis_page_re=_VIS_PAGE_RE,
        norm_page_key=_norm_field_page_key,
        cite_prefix_re=CITE_PREFIX_RE,
        bare_year_re=BARE_YEAR_PAGE_RE,
        parse_author_years=parse_author_years_part,
        parse_narrative_years=parse_narrative_year_body,
    )


def extract_single_paragraph(
    para: Any,
    lookup: CitationLookup,
    style_names: Mapping[str, str],
    *,
    allow_heading_and_break: bool,
) -> tuple[ExtractedParagraph | None, int]:
    if allow_heading_and_break and is_page_break_paragraph(para._p):
        return (
            ExtractedParagraph(
                text="",
                is_heading_style=False,
                is_page_break=True,
                field_relinked=0,
            ),
            0,
        )

    is_heading_style = (
        paragraph_style_name(para, style_names).casefold().startswith("heading")
        if allow_heading_and_break
        else False
    )

    rebuilt: list[str] = []
    field_relinked = 0
    segments = paragraph_segments(para)
    if segments:
        for kind, payload in segments:
            if kind == "text":
                rebuilt.append(strip_control_and_bidi(str(payload)))
                continue
            items, visible = payload
            vis_clean = strip_control_and_bidi(str(visible)).strip()
            if not vis_clean:
                continue
            if items and all(
                sid in lookup.active_ids and sanitize_citation_page(pg) is not None
                for sid, pg in items
            ):
                if _citation_field_visible_edited(items, vis_clean, lookup):
                    rebuilt.append(vis_clean)
                    continue
                if (
                    vis_clean.startswith("(")
                    and vis_clean.endswith(")")
                    and SECONDARY_PHRASE_RE.search(vis_clean) is not None
                ):
                    if len(items) == 1:
                        secondary = parse_secondary_citation_clause(
                            normalize_secondary_clause(vis_clean[1:-1]), include_locator=True
                        )
                        if secondary is not None:
                            primary_author, primary_year, primary_locator, _ = secondary
                            rebuilt.append(
                                "["
                                + format_secondary_citation_item(
                                    primary_author,
                                    primary_year,
                                    primary_locator,
                                    format_marker_item(items[0][0], items[0][1]),
                                )
                                + "]"
                            )
                            field_relinked += 1
                            continue
                    elif any(
                        parse_secondary_citation_clause(normalize_secondary_clause(seg.strip()))
                        is not None
                        for seg in vis_clean[1:-1].split(";")
                    ):
                        rebuilt.append(vis_clean)
                        continue
                if len(items) == 1 and not vis_clean.startswith("("):
                    if not str(items[0][1]).strip():
                        rebuilt.append(f"@{items[0][0]}")
                    else:
                        rebuilt.append(
                            preserve_narrative_field_author(
                                vis_clean, format_marker_item(items[0][0], items[0][1])
                            )
                        )
                else:
                    formatted = [format_marker_item(sid, pg) for sid, pg in items]
                    rebuilt.append("[" + "; ".join(formatted) + "]")
                field_relinked += len(items)
            else:
                rebuilt.append(strip_control_and_bidi(str(visible)))
        text = "".join(rebuilt).strip()
    else:
        text = paragraph_text(para).strip()

    if not text:
        return None, 0
    return (
        ExtractedParagraph(
            text=text,
            is_heading_style=is_heading_style,
            is_page_break=False,
            field_relinked=field_relinked,
        ),
        field_relinked,
    )


def extract_paragraphs(
    document: Any,
    lookup: CitationLookup,
) -> tuple[list[ExtractedParagraph], int]:
    style_names = docx_style_names(document)
    return extract_body_and_table_entries(
        document,
        extract_para=lambda para, allow: extract_single_paragraph(
            para, lookup, style_names, allow_heading_and_break=allow
        ),
        make_row_item=lambda row_text, relinked: ExtractedParagraph(
            text=row_text,
            is_heading_style=False,
            is_page_break=False,
            field_relinked=relinked,
        ),
        make_page_break=lambda: ExtractedParagraph(
            text="",
            is_heading_style=False,
            is_page_break=True,
            field_relinked=0,
        ),
    )


def _is_explicit_cover_line(
    text: str,
    *,
    cover_values_norm: frozenset[str],
    cover_labels_norm: frozenset[str],
) -> bool:
    stripped = text.strip()
    if not stripped:
        return True

    def _match_single(line: str) -> bool:
        if COVER_WORD_COUNT_RE.match(line) or cover_residue_line(line):
            return True
        if _COVER_LABEL_RE.match(line):
            return True
        if ":" in line:
            label_part = " ".join(line.split(":", 1)[0].strip().casefold().split())
            if label_part in cover_labels_norm:
                return True
        return " ".join(line.split()).casefold() in cover_values_norm

    if _match_single(stripped):
        return True
    return cover_table_row_is_explicit(stripped, match_single=_match_single)


def _looks_like_cover_block(
    lines: Sequence[ExtractedParagraph],
    *,
    cover_values_norm: frozenset[str],
    cover_labels_norm: frozenset[str],
) -> bool:
    return looks_like_cover_block_texts(
        [item.text for item in lines],
        is_explicit=lambda t: _is_explicit_cover_line(
            t,
            cover_values_norm=cover_values_norm,
            cover_labels_norm=cover_labels_norm,
        ),
        is_module_code=lambda t: bool(_MODULE_CODE_LINE_RE.match(t) and len(t.split()) <= 12),
    )


def strip_cover_and_references(
    paragraphs: Sequence[ExtractedParagraph],
    *,
    contract: AssignmentContract | None,
    parent_manuscript: ManuscriptIR | None,
) -> tuple[list[ExtractedParagraph], str, int, int]:
    known_body_headings: set[str] = set()
    if contract is not None:
        for req in contract.required_headings:
            key = normalize_heading_key(req)
            if key:
                known_body_headings.add(key)
    if parent_manuscript is not None:
        for sec in parent_manuscript.sections:
            key = normalize_heading_key(sec.heading)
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

    body_start = 0
    cover_title_candidate = ""
    stripped_cover = 0

    def _pick_cover_title(cover_items: Sequence[ExtractedParagraph]) -> str:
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
        norm_h = normalize_heading_key(item.text)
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
        if _looks_like_cover_block(
            cover_slice,
            cover_values_norm=frozen_cover_values,
            cover_labels_norm=frozen_cover_labels,
        ):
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

    body_paragraphs: list[ExtractedParagraph] = []
    stripped_refs = 0
    in_references = False
    leading_plain_zone = body_start == 0 and first_heading_idx is None

    for item in paragraphs[body_start:]:
        if item.is_page_break or not item.text.strip():
            continue
        text = item.text.strip()

        if in_references:
            if item.is_heading_style and not is_references_heading(text):
                in_references = False
            else:
                stripped_refs += 1
                continue

        if is_references_heading(text):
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

    if not in_references:
        while len(body_paragraphs) > 1:
            tail = body_paragraphs[-1]
            if tail.is_heading_style:
                break
            if is_reference_line(tail.text):
                body_paragraphs.pop()
                stripped_refs += 1
                continue
            break

    return body_paragraphs, cover_title_candidate, stripped_cover, stripped_refs
