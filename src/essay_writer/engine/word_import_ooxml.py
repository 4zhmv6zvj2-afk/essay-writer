"""Focused OOXML-delegated and pure text helpers for ``essay_writer.engine.word_import``.

Keeps ``word_import.py`` free of direct ``zipfile``, ``lxml``, or ``python-docx`` imports
by routing XML/archive traversal through ``word.docx_primitives`` alongside small pure
text helpers for zero-width stripping, author boundary scanning, and narrative prefixes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from essay_writer.citations.camp_cite_adapter import (
    normalize_year_key,
)
from essay_writer.citations.writer_markers import parse_secondary_citation_clause
from essay_writer.engine.word_import_lookup import (
    PAGE_TAIL_PAT,
    CitationLookup,
)
from essay_writer.word.docx_primitives import (
    extract_docx_note_paragraphs_from_bytes,
    iter_body_blocks,
    iter_table_row_paragraphs,
    paragraph_page_break_flags,
)

ZERO_WIDTH_RE: Final[re.Pattern[str]] = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_AUTHOR_DELIM_RE: Final[re.Pattern[str]] = re.compile(
    r"[\u2013\u2014\u2015(\[{\u201c\"/，。、؛،]|(?<!\w)['\u2018]"
)
SECONDARY_PHRASE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:as\s+)?(?:cited|quoted)\s+in\b", re.IGNORECASE
)
_SECONDARY_CLAUSE_NORM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:[,;]\s*+|\s++)(?:as\s++cited|as\s++quoted|quoted)\s++in\s++", re.IGNORECASE
)
_TRAILING_LOC_ONLY_RE: Final[re.Pattern[str]] = re.compile(rf"{PAGE_TAIL_PAT}\s*+$", re.IGNORECASE)
_INLINE_COVER_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"\([^()\n]{1,120}(?:1[6-9]|20)\d{2}[a-z]?[^()\n]{0,40}\)"
)


@dataclass(frozen=True)
class ParagraphSlot:
    """Minimal ``_p`` adapter so ``render.paragraph_segments`` can inspect any OOXML paragraph."""

    _p: Any


def strip_zero_width(text: str) -> str:
    """Strip zero-width formatting code points that break citation matching."""
    return ZERO_WIDTH_RE.sub("", text)


def is_author_lead_char(ch: str) -> bool:
    """True for uppercase letters in cased scripts and any letter in caseless scripts (CJK/Arabic/etc.)."""
    return ch.isupper() or (ch.isalpha() and not ch.islower())


def has_author_letter(text: str) -> bool:
    """True when ``text`` contains at least one cased uppercase or caseless-script letter."""
    return any(is_author_lead_char(ch) for ch in text)


def normalize_secondary_clause(text: str) -> str:
    """Normalize secondary citation connectors (quoted in, as cited in, etc.) to ``, cited in ``."""
    return _SECONDARY_CLAUSE_NORM_RE.sub(", cited in ", text)


def author_candidate_starts(stripped_right: str) -> list[int]:
    """Return sorted trailing candidate start indices including starts after dashes or openers."""
    starts: set[int] = {m.start() for m in re.finditer(r"\S+", stripped_right)}
    limit = len(stripped_right)
    for match in _AUTHOR_DELIM_RE.finditer(stripped_right):
        pos = match.end()
        if pos < limit and not stripped_right[pos].isspace():
            starts.add(pos)
    return sorted(starts)[-14:]


def preserve_narrative_field_author(vis_clean: str, formatted_marker: str) -> str:
    """Keep a narrative author prefix when a single Word CITATION field also carries a page."""
    if not vis_clean.endswith(")"):
        return f"[{formatted_marker}]"
    paren_idx = vis_clean.find("(")
    if paren_idx <= 0:
        return f"[{formatted_marker}]"
    author_prefix = vis_clean[:paren_idx].rstrip()
    if not author_prefix or "[" in author_prefix or "]" in author_prefix:
        return f"[{formatted_marker}]"
    return f"{author_prefix} [{formatted_marker}]"


def cover_table_row_is_explicit(
    stripped: str,
    *,
    match_single: Callable[[str], bool],
) -> bool:
    """True when a pipe-delimited cover table row pairs recognized cover labels with values."""
    if "|" not in stripped:
        return False
    cells = [cell.strip() for cell in stripped.split("|")]
    if len(cells) < 2 or len(cells) % 2 != 0:
        return False
    for idx in range(0, len(cells), 2):
        label = cells[idx].rstrip(":").strip()
        if not label or not match_single(f"{label}: {cells[idx + 1]}"):
            return False
    return True


def looks_like_cover_block_texts(
    texts: Sequence[str],
    *,
    is_explicit: Callable[[str], bool],
    is_module_code: Callable[[str], bool],
) -> bool:
    """Two-pass cover-block check permitting dotted/multi-sentence titles when cover metadata follows."""
    explicit_count = 0
    other_lines: list[str] = []
    for raw in texts:
        text = raw.strip()
        if not text:
            continue
        if is_explicit(text) or is_module_code(text):
            explicit_count += 1
        else:
            other_lines.append(text)
    if explicit_count == 0:
        return False
    total_other_words = 0
    for text in other_lines:
        words = text.split()
        total_other_words += len(words)
        if (
            len(words) > 60
            or total_other_words > 80
            or text.count(". ") > 2
            or "@S" in text
            or _INLINE_COVER_CITE_RE.search(text) is not None
        ):
            return False
    return True


def narrative_citation_field_edited(
    clean_visible: str,
    expected_ids: set[str],
    expected_years: set[str],
    expected_count: int,
    *,
    match_author_year: Callable[[str, str], frozenset[str]],
    parse_author_years: Callable[[str], tuple[str, list[tuple[str, str]]] | None],
    parse_narrative_years: Callable[[str], list[tuple[str, str]] | None],
) -> bool:
    """Return True when a narrative Word CITATION field's visible author/year disagrees with instrText."""
    if "(" not in clean_visible or not clean_visible.endswith(")"):
        return True
    open_idx = clean_visible.rfind("(")
    author_head = clean_visible[:open_idx].strip()
    inner = clean_visible[open_idx + 1 : -1].strip()
    if not author_head or not inner:
        return True
    narr_years = parse_narrative_years(inner)
    if narr_years is not None:
        if len(narr_years) != expected_count:
            return True
        matched_ids: set[str] = set()
        for year_part, _pg in narr_years:
            if expected_years and normalize_year_key(year_part) not in expected_years:
                return True
            hits = match_author_year(author_head, year_part)
            if not hits:
                return True
            matched_ids.update(hits)
        return bool(expected_ids - matched_ids)
    parsed_inner = parse_author_years(inner)
    if parsed_inner is not None:
        inner_author, year_pages = parsed_inner
        if len(year_pages) != expected_count:
            return True
        matched_ids = set()
        for year_part, _pg in year_pages:
            if expected_years and normalize_year_key(year_part) not in expected_years:
                return True
            both = match_author_year(author_head, year_part) & match_author_year(
                inner_author, year_part
            )
            if not both:
                return True
            matched_ids.update(both)
        return bool(expected_ids - matched_ids)
    return True


def secondary_citation_field_edited(
    clean_visible: str,
    expected_count: int,
    expected_pages: list[str],
    expected_years: set[str],
    *,
    scan_pages: Callable[[str], list[str]],
    match_author_year: Callable[[str, str], frozenset[str]],
    parse_author_years: Callable[[str], tuple[str, list[tuple[str, str]]] | None],
) -> bool:
    """Return True when a secondary Word CITATION field was visibly edited away from instrText."""
    if not (clean_visible.startswith("(") and clean_visible.endswith(")")) or expected_count != 1:
        return True
    sec_chk = parse_secondary_citation_clause(
        normalize_secondary_clause(clean_visible[1:-1]), include_locator=True
    )
    if sec_chk is None:
        return True
    sec_tail = sec_chk[3].strip()
    if scan_pages(sec_tail) != expected_pages:
        return True
    parsed_sec = parse_author_years(sec_tail)
    if parsed_sec is None or len(parsed_sec[1]) != 1:
        return True
    sec_author, [(sec_year, _)] = parsed_sec
    if expected_years and normalize_year_key(sec_year) not in expected_years:
        return True
    return not match_author_year(sec_author, sec_year)


def expected_field_years(lookup: CitationLookup, expected_ids: set[str]) -> set[str]:
    """Collect normalized publication year keys for the expected CITATION source IDs."""
    years: set[str] = set()
    for sid in expected_ids:
        years.update(lookup.years_by_id.get(sid, ()))
    for row in lookup.marker_sources:
        if str(row.get("id") or "") in expected_ids:
            if yr_raw := str(row.get("year") or "").strip():
                years.add(normalize_year_key(yr_raw))
    return years


def parenthetical_citation_field_edited(
    clean_visible: str,
    lookup: CitationLookup,
    expected_ids: set[str],
    expected_years: set[str],
    expected_count: int,
    *,
    bare_year_re: re.Pattern[str],
    match_author_year: Callable[[str, str], frozenset[str]],
    parse_author_years: Callable[[str], tuple[str, list[tuple[str, str]]] | None],
) -> bool:
    """Return True when a parenthetical Word CITATION field's visible parts disagree with instrText."""
    parts = [p.strip() for p in clean_visible[1:-1].split(";") if p.strip()]
    if not parts:
        return True
    visible_item_count = 0
    matched_ids: set[str] = set()
    last_author: str | None = None
    has_unauthored_bare = False
    for part in parts:
        parsed = parse_author_years(part)
        if parsed is not None:
            author_part, year_pages = parsed
            last_author = author_part
            visible_item_count += len(year_pages)
            for year_part, _pg in year_pages:
                if expected_years and normalize_year_key(year_part) not in expected_years:
                    return True
                hits = match_author_year(author_part, year_part)
                if not hits:
                    return True
                matched_ids.update(hits)
            continue
        bare = bare_year_re.fullmatch(part)
        if bare is not None:
            yr = bare.group("year")
            visible_item_count += 1
            if expected_years and normalize_year_key(yr) not in expected_years:
                return True
            if last_author is not None:
                hits = match_author_year(last_author, yr)
                if not hits:
                    return True
                matched_ids.update(hits)
            else:
                has_unauthored_bare = True
            continue
        loc_m = _TRAILING_LOC_ONLY_RE.search(part)
        cand_title = part[: loc_m.start()].strip() if loc_m is not None else part
        title_hits = lookup.matching_title_only_ids(cand_title, expected_ids)
        if title_hits:
            visible_item_count += 1
            matched_ids.update(title_hits)
            last_author = None
            continue
        return True
    if visible_item_count != expected_count:
        return True
    return not has_unauthored_bare and bool(expected_ids - matched_ids)


def extract_body_and_table_entries[T](
    document: Any,
    *,
    extract_para: Callable[[Any, bool], tuple[T | None, int]],
    make_row_item: Callable[[str, int], T],
    make_page_break: Callable[[], T] | None = None,
) -> tuple[list[T], int]:
    """Extract body paragraphs and table rows in document order."""
    extracted: list[T] = []
    total_field_relinked = 0

    for kind, node in iter_body_blocks(document):
        if kind == "p":
            item, field_relinked = extract_para(ParagraphSlot(node), True)
            if item is not None:
                is_pb = getattr(item, "is_page_break", False)
                break_before, break_after = (
                    paragraph_page_break_flags(node)
                    if (make_page_break is not None and not is_pb)
                    else (False, False)
                )
                if break_before and make_page_break is not None:
                    extracted.append(make_page_break())
                extracted.append(item)
                total_field_relinked += field_relinked
                if break_after and make_page_break is not None:
                    extracted.append(make_page_break())
            continue

        for row_cells in iter_table_row_paragraphs(node):
            cell_texts: list[str] = []
            row_relinked = 0
            for cell_ps in row_cells:
                para_texts: list[str] = []
                for p_el in cell_ps:
                    cell_item, cell_relinked = extract_para(ParagraphSlot(p_el), False)
                    if cell_item is None:
                        continue
                    cell_text = getattr(cell_item, "text", "").strip()
                    if cell_text:
                        para_texts.append(cell_text)
                        row_relinked += cell_relinked
                if para_texts:
                    cell_texts.append(" ".join(para_texts))
            if cell_texts:
                extracted.append(make_row_item(" | ".join(cell_texts), row_relinked))
                total_field_relinked += row_relinked

    return extracted, total_field_relinked


def extract_note_entries[T](
    raw_bytes: bytes,
    *,
    extract_para: Callable[[Any, bool], tuple[T | None, int]],
) -> tuple[list[T], int]:
    """Extract non-separator footnote and endnote paragraphs using the caller's paragraph extractor."""
    items: list[T] = []
    total_relinked = 0
    for p_el in extract_docx_note_paragraphs_from_bytes(raw_bytes):
        item, relinked = extract_para(ParagraphSlot(p_el), False)
        if item is None:
            continue
        if getattr(item, "text", "").strip():
            items.append(item)
            total_relinked += relinked
    return items, total_relinked
