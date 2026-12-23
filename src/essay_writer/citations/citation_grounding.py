"""Citation grounding checks tying sources and in-text citations to opened PDFs."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from essay_writer.citations.camp_cite_adapter import page_value_kind
from essay_writer.citations.cite_open import OpenedPaper, open_for_citation
from essay_writer.citations.pdf_metadata import fold_author_case, normalize_source_authors
from essay_writer.domain.manuscript_codec import format_roman_page, parse_roman_page
from essay_writer.workspace.known_paths import allow_research_path
from essay_writer.workspace.paths import ESSAY_ID, SEQUENCE_ID, module_code

NARRATIVE_PAGE_RE = re.compile(
    # A joint label ("Smith and Jones") or an et al. label names every
    # author the page check has to look at, not only the last one.
    r"\b([A-Z][A-Za-z'’\-]{1,60}(?:[ \t]++[A-Z][A-Za-z'’\-]{1,60}){0,5}"
    r"(?:[ \t]++(?:and|&)[ \t]++[A-Z][A-Za-z'’\-]{1,60}(?:[ \t]++[A-Z][A-Za-z'’\-]{1,60}){0,3})?"
    r"(?:[ \t]++et[ \t]++al\.?)?)\s++\(\s*+\d{4}[a-z]?,\s*+pp?\.\s*+"
    r"([0-9]+(?:\s*+[–-]\s*+[0-9]+)?|[ivxlc]{1,9}(?:\s*+[–-]\s*+[ivxlc]{1,9})?)\)"
)
BRACKET_WITH_YEAR_RE = re.compile(r"\(((?:[^()\n\d]++|\d(?!\d{3}))*+\d{4}[^()\n]*+)\)")
_PAGE_ITEM = re.compile(
    r"\A\s*+([^\s,;()\n][^,;()\n]*),\s*+(\d{4}[a-z]?),\s*+pp?\.\s*+"
    r"(\d+(?:\s*+[–-]\s*+\d+)?|[ivxlc]{1,9}(?:\s*+[–-]\s*+[ivxlc]{1,9})?)\s*+\Z"
)
_ET_AL_LABEL = re.compile(r"\s+et\s+al\.?", re.IGNORECASE)
_UNQUOTED = " A page with no extractable text is recorded in pdf-read-gaps.json and is not quoted."
_MAX_PRINTED_SPAN_PAGES = 500
# A short lead-in before the name in a bracket. It is not part of the label.
_LEAD_IN = re.compile(
    r"^(?:see\s+(?:also\s+)?|cf\.?\s+|e\.g\.,?\s+|i\.e\.,?\s+|compare\s+|also\s+)",
    re.IGNORECASE,
)


def citation_year(path: Path, essay_id: str | None = None) -> str | None:
    """Publication year of an opened PDF. File age is not consulted."""
    return open_for_citation(path, essay_id).year


def apply_citation_year(source: dict[str, object], pdf_path: Path | None) -> dict[str, object]:
    """Keep a year only when the opened PDF's own cite line prints it.

    A year taken from the file's modified time is dropped when that cite
    line does not print a year. A cited work's year is not copied onto
    this source. This does not invent a year the page omits.
    """
    updated = dict(source)
    if pdf_path is None:
        return updated
    found = citation_year(pdf_path)
    if found:
        updated["year"] = found
        return updated
    updated.pop("year", None)
    return updated


def _valid_essay_ref(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if ESSAY_ID.fullmatch(text) or SEQUENCE_ID.fullmatch(text):
        return text
    return None


def _essay_from_source(source: dict[str, Any]) -> str | None:
    locator = source.get("locator")
    if not isinstance(locator, str):
        return None
    parts = [
        part for part in locator.strip().replace("\\", "/").split("/") if part not in ("", ".")
    ]
    if len(parts) >= 2 and parts[0] in {"uploads", "Essay-writer", "KB1"} and ".." not in parts:
        try:
            code = module_code(parts[1])
        except ValueError:
            return None
        if ESSAY_ID.fullmatch(code):
            return parts[1]
    return None


def pdf_from_source(source: dict[str, Any], essay_id: str | None = None) -> Path | None:
    essay = _valid_essay_ref(essay_id) if essay_id is not None else _essay_from_source(source)
    if not essay:
        return None
    for key in ("locator", "path"):
        raw = source.get(key)
        if not isinstance(raw, str) or not raw.lower().endswith(".pdf"):
            continue
        cleaned_raw = raw.strip()
        if not cleaned_raw:
            continue
        decision = allow_research_path(essay, cleaned_raw)
        if decision.get("allowed") is not True or decision.get("kind") not in {
            "uploads",
            "workflow",
            "kb1",
        }:
            continue
        path_text = decision.get("path")
        if not isinstance(path_text, str) or not path_text:
            continue
        allowed = Path(path_text)
        if allowed.is_symlink() or not allowed.is_file():
            continue
        return allowed
    return None


def printed_pages_for(
    source: dict[str, Any], essay_id: str | None = None
) -> tuple[str, ...] | None:
    """Printed page numbers, or None when the source is not a PDF."""
    path = pdf_from_source(source, essay_id)
    if path is None:
        return None
    return open_for_citation(path, essay_id or _essay_from_source(source)).printed_pages


def source_by_short_id(
    short_id: str, sources: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """Return the unique source matching ``short_id``, or None if missing or duplicated."""
    if not isinstance(short_id, str) or not short_id.strip():
        return None
    target = short_id.strip()
    matches = [
        source
        for source in sources
        if isinstance(source.get("short_id"), str) and source["short_id"].strip() == target
    ]
    if len(matches) != 1:
        return None
    return matches[0]


def page_span_printed(claimed: str, printed: tuple[str, ...]) -> bool:
    """True when every claimed page is in the printed list.

    A hyphen, en dash, or em dash between two numbers (Arabic or canonical
    lowercase Roman) is that whole span. A comma keeps the named pages only.
    A page the file does not print is not a printed page.
    """
    if not isinstance(claimed, str) or not claimed.strip() or not printed:
        return False
    stripped = re.sub(r"^(?:pp?\.|pages?)\s*", "", claimed.strip(), flags=re.IGNORECASE)
    pieces = [part.strip() for part in stripped.split(",") if part.strip()]
    if not pieces or len(pieces) > _MAX_PRINTED_SPAN_PAGES:
        return False
    have = set(printed)
    checked = 0
    for piece in pieces:
        if piece.isascii() and piece.isdigit():
            checked += 1
            if checked > _MAX_PRINTED_SPAN_PAGES or piece not in have:
                return False
            continue
        arabic_span = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", piece)
        if arabic_span is not None:
            start_s, end_s = arabic_span.group(1), arabic_span.group(2)
            if len(start_s) > 9 or len(end_s) > 9:
                return False
            start = int(start_s)
            end = int(end_s)
            if end < start or end - start + 1 > _MAX_PRINTED_SPAN_PAGES:
                return False
            if checked + (end - start + 1) > _MAX_PRINTED_SPAN_PAGES:
                return False
            for number in range(start, end + 1):
                checked += 1
                if str(number) not in have:
                    return False
            continue
        if parse_roman_page(piece) is not None:
            checked += 1
            if checked > _MAX_PRINTED_SPAN_PAGES or piece not in have:
                return False
            continue
        roman_span = re.fullmatch(r"([ivxlc]{1,9})\s*[-–—]\s*([ivxlc]{1,9})", piece)
        if roman_span is not None:
            r_start = parse_roman_page(roman_span.group(1))
            r_end = parse_roman_page(roman_span.group(2))
            if r_start is None or r_end is None or r_end < r_start:
                return False
            if checked + (r_end - r_start + 1) > _MAX_PRINTED_SPAN_PAGES:
                return False
            for number in range(r_start, r_end + 1):
                checked += 1
                tok = format_roman_page(number)
                if tok is None or tok not in have:
                    return False
            continue
        return False
    return True


def quote_refusal(quote_missing: bool, opened: OpenedPaper | None) -> str | None:
    if not quote_missing:
        return None
    reason = "quote is not an exact span of the gathered text."
    if opened is not None and opened.unquoted:
        reason += _UNQUOTED
    return reason


def _is_inverted_claim(claimed: str, corrected: str) -> bool:
    if "," not in claimed or "," not in corrected:
        return False
    claim_surname = fold_author_case(claimed.split(",", 1)[0].strip())
    full = corrected.split(",", 1)[0].strip()
    words = full.split()
    if len(words) < 2:
        return False
    return claim_surname == fold_author_case(words[-1])


def author_kept(claimed: str, opened: OpenedPaper) -> str | None:
    """Corrected author when the claim is the author line or the inverted token."""
    if not opened.author:
        return None
    if fold_author_case(claimed) == fold_author_case(opened.author) or _is_inverted_claim(
        claimed, opened.author
    ):
        return opened.author
    return None


def pages_marked_lookup(source: dict[str, Any], value: str) -> bool:
    """True when this page value was stored from a matching look-up."""
    provenance = source.get("field_sources")
    if not isinstance(provenance, dict) or provenance.get("pages") != "lookup":
        return False
    current = source.get("pages")
    return isinstance(current, str) and current.strip() == value.strip()


def lookup_page_covers(source: dict[str, Any], claimed: str) -> bool:
    """True when a looked-up page field holds the claimed page.

    A stored page range covers a page inside it. A page the opened file
    prints is checked against the file, not against this look-up.
    """
    provenance = source.get("field_sources")
    if not isinstance(provenance, dict) or provenance.get("pages") != "lookup":
        return False
    stored = source.get("pages")
    if not isinstance(stored, str) or not stored.strip():
        return False
    stored_text = re.sub(r"\s+", "", re.sub(r"^pp?\.\s*", "", stored, flags=re.IGNORECASE))
    claimed_text = re.sub(r"\s+", "", claimed)
    if not stored_text or not claimed_text:
        return False
    if stored_text == claimed_text:
        return True
    span = re.fullmatch(r"(\d+)[-–—](\d+)", stored_text)
    if span is None:
        return False
    lo_s, hi_s = span.group(1), span.group(2)
    if len(lo_s) > 9 or len(hi_s) > 9:
        return False
    lo, hi = int(lo_s), int(hi_s)
    if claimed_text.isdigit():
        if len(claimed_text) > 9:
            return False
        return lo <= int(claimed_text) <= hi
    claimed_span = re.fullmatch(r"(\d+)[-–—](\d+)", claimed_text)
    if claimed_span is None:
        return False
    c_lo_s, c_hi_s = claimed_span.group(1), claimed_span.group(2)
    if len(c_lo_s) > 9 or len(c_hi_s) > 9:
        return False
    c_lo, c_hi = int(c_lo_s), int(c_hi_s)
    return lo <= c_lo <= c_hi <= hi


def promote_lookup_article_page(source: dict[str, Any]) -> dict[str, object]:
    """Move a look-up article id out of the page field.

    Crossref sometimes returns that id in `page` when the work has no range.
    It is an article number, not `pp.`. A page range is left as pages.
    """
    pages = source.get("pages")
    if not isinstance(pages, str):
        return source
    text = pages.strip()
    if page_value_kind(text) != "article" or not pages_marked_lookup(source, text):
        return source
    updated = dict(source)
    updated.pop("pages", None)
    if not updated.get("article_number"):
        updated["article_number"] = text
    return updated


def apply_opened_citation(source: dict[str, Any], essay_id: str | None = None) -> dict[str, object]:
    """Apply the opened PDF to one citation. A missing locator stays blank.

    A look-up page stays when the PDF has no lone printed page lines, and a
    look-up article id is stored as an article number. A page with neither
    of those, and no printed line, stays blank.
    """
    path = pdf_from_source(source, essay_id)
    if path is None:
        return normalize_source_authors(promote_lookup_article_page(source))
    opened = open_for_citation(path, essay_id or _essay_from_source(source))
    updated = dict(source)
    provenance = updated.get("field_sources")
    lookup_author = isinstance(provenance, dict) and provenance.get("author") == "lookup"
    corrected = opened.author
    claimed = updated.get("author")
    # A missing author stays blank. A look-up author is not replaced from the PDF.
    if (
        not lookup_author
        and isinstance(corrected, str)
        and isinstance(claimed, str)
        and (
            fold_author_case(claimed.strip()) == fold_author_case(corrected)
            or _is_inverted_claim(claimed, corrected)
        )
    ):
        updated["author"] = corrected
    pages = updated.get("pages")
    page_text = str(pages).strip() if pages is not None and not isinstance(pages, bool) else ""
    if page_text:
        kind = page_value_kind(page_text)
        looked_up = pages_marked_lookup(updated, page_text)
        printed_set = set(opened.printed_pages)
        is_isolated_article_id = (
            kind == "page"
            and re.fullmatch(r"\d{4}", page_text) is not None
            and {"1", "2"} <= printed_set
            and str(int(page_text) - 1) not in printed_set
            and str(int(page_text) + 1) not in printed_set
        )
        if is_isolated_article_id:
            updated.pop("pages", None)
            if not updated.get("article_number"):
                updated["article_number"] = page_text
        elif looked_up and kind in {"range", "page"}:
            # A matching look-up keeps its page, including a lone page. A
            # page range stays even when the file prints no page lines.
            updated["pages"] = page_text
        elif not (kind == "article" and looked_up) and not page_span_printed(
            page_text, opened.printed_pages
        ):
            updated.pop("pages", None)
    if opened.article_number:
        updated["article_number"] = opened.article_number
    lookup_year = isinstance(provenance, dict) and provenance.get("year") == "lookup"
    if opened.year:
        updated["year"] = opened.year
    elif not lookup_year:
        updated.pop("year", None)
    return normalize_source_authors(promote_lookup_article_page(updated))


def _label_names(label: str) -> list[str]:
    """Family names a cite label names, with `et al.` taken off."""
    text = _ET_AL_LABEL.sub("", label)
    return [part.strip() for part in re.split(r"\s+and\s+|\s*&\s*", text) if part.strip()]


def _matches_author(label: str, source: dict[str, Any]) -> bool:
    author = source.get("author")
    if not isinstance(author, str) or not author.strip():
        return False
    surname = fold_author_case(author.split(",", 1)[0].strip())
    return any(fold_author_case(name) == surname for name in _label_names(label))


def _matches_page_label(label: str, source: dict[str, Any]) -> bool:
    """True when the page label names this author, with a lead-in read off."""
    return _matches_author(_LEAD_IN.sub("", label).strip(), source)


def in_text_page_issues(
    sections: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    essay_id: str | None = None,
) -> list[dict[str, str]]:
    """In-text pages only when that author's opened file prints them."""
    issues: list[dict[str, str]] = []
    pdf_sources = [source for source in sources if pdf_from_source(source, essay_id) is not None]
    if not pdf_sources:
        return issues
    printed_cache: dict[int, tuple[str, ...]] = {}

    def _printed(owner: dict[str, Any]) -> tuple[str, ...]:
        key = id(owner)
        if key not in printed_cache:
            printed_cache[key] = printed_pages_for(owner, essay_id) or ()
        return printed_cache[key]

    for section in sections:
        body = section.get("body")
        if not isinstance(body, str):
            continue
        found: list[tuple[str, str]] = []
        for bracket in BRACKET_WITH_YEAR_RE.finditer(body):
            for part in bracket.group(1).split(";"):
                item = _PAGE_ITEM.fullmatch(part)
                if item is not None:
                    found.append((item.group(1), item.group(3)))
        found.extend((match.group(1), match.group(2)) for match in NARRATIVE_PAGE_RE.finditer(body))
        for label, page in found:
            owners = [source for source in pdf_sources if _matches_page_label(label, source)]
            if not owners:
                continue
            printed_lists = [_printed(owner) for owner in owners]
            token = re.sub(r"\s+", "", page)
            if any(page_span_printed(token, printed) for printed in printed_lists):
                continue
            # A matching look-up supports the page when the opened file
            # prints no page lines of its own. A printed page still wins.
            if any(
                not printed and lookup_page_covers(owner, token)
                for owner, printed in zip(owners, printed_lists, strict=False)
            ):
                continue
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"In-text page {token} is not printed in the opened file. "
                        "Omit the page. Do not cite the PDF viewer index."
                    ),
                }
            )
    return issues
