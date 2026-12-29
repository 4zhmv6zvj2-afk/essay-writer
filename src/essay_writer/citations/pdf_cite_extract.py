"""Bounded in-memory PDF citation metadata preview extractor (zero disk sidecars)."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from camp_cite import normalize_source_type, strip_placeholder_text
from essay_writer.citations.pdf_extract import extract_pdf_pages
from essay_writer.citations.pdf_grounding_helpers import has_pdf_encrypt_name
from essay_writer.citations.pdf_io import PdfReadError, read_regular_pdf
from essay_writer.citations.pdf_metadata import (
    article_number_in,
    compound_author,
    is_publisher_cover_sheet,
    publication_year,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import resolvers, safe_url
from essay_writer.research.sources import canonical_doi, parse_calendar_year, valid_doi
from essay_writer.workspace.paths import (
    MAX_UPLOAD_FILE_BYTES,
    validate_upload_source_path,
)

PREVIEW_MAX_PAGES: Final[int] = 3
MAX_TITLE_CHARS: Final[int] = 300
MAX_AUTHOR_CHARS: Final[int] = 150
MAX_META_CHARS: Final[int] = 200
MAX_SHORT_CHARS: Final[int] = 64
MAX_YEAR_CHARS: Final[int] = 32
_MAX_SCAN_CHARS: Final[int] = 12_000
_MAX_SCAN_LINES: Final[int] = 60

DOI_IN_TEXT_RE: Final[re.Pattern[str]] = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)]{1,200})")
PAGE_NUMBER_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:p{1,2}\.?\s*)?(?:\d{1,5}|[ivxlcdm]{1,8})(?:\s+of\s+\d{1,5})?$",
    re.IGNORECASE,
)
BOILERPLATE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:please\s+cite|to\s+cite|doi\s*:|https?://|www\.|abstract\b|keywords\b|"
    r"open\s+access\b|research\s+article\b|original\s+article\b|review\s+article\b|"
    r"downloaded\b|received\b|accepted\b|published\b|copyright\b|©)",
    re.IGNORECASE,
)
_PREVIEW_EXTRA_BOILERPLATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:article\s+(?:number|no\.?|id)\b|issn\b|isbn\b|introduction\b)",
    re.IGNORECASE,
)
_HEADER_META_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:vol(?:ume)?\.?\s*\d|issue\s*\d|pp?\.\s*\d|\d{1,4}\(\d{1,4}\))",
    re.IGNORECASE,
)
_TO_CITE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:please\s+cite(?:\s+this\s+article)?\s+as|to\s+cite\s+this\s+article)\s*:\s*([^\n]{1,300})",
    re.IGNORECASE,
)
_CITATION_AUTHORS_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z][A-Za-z'’\-]+,\s*[A-Z][A-Za-z.\s]{0,30}(?:(?:,|;|and|&)\s+[A-Z][A-Za-z'’\-]+,\s*[A-Z][A-Za-z.\s]{0,30}){0,8})\s*\("
)
_BYLINE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){1,3}$"
)
_JOURNAL_VOL_ISSUE_PAGES_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<journal>[A-Z][^,\n;]{2,120}?),\s*"
    r"(?:vol(?:ume)?\.?\s*)?(?P<vol>\d{1,4})"
    r"(?:\s*\((?P<issue>\d{1,4})\)|\s*,\s*(?:no\.?|issue)\s*(?P<issue2>\d{1,4}))?"
    r"(?:\s*,\s*(?:pp?\.\s*)?(?P<pages>\d{1,5}\s*[-–]\s*\d{1,5}))?",
    re.IGNORECASE,
)
_REPORT_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:working\s+paper|technical\s+report|research\s+report|policy\s+brief|report\s+(?:no\.?|#))\b",
    re.IGNORECASE,
)
_NON_NAME_WORDS: Final[frozenset[str]] = frozenset(
    {
        "abstract",
        "introduction",
        "summary",
        "conclusion",
        "references",
        "keywords",
        "copyright",
        "journal",
        "proceedings",
        "university",
        "department",
        "institute",
        "review",
        "policy",
        "press",
        "studies",
        "science",
        "research",
        "article",
        "report",
        "paper",
        "transit",
        "urban",
        "coastal",
        "editorial",
        "commentary",
        "elsevier",
        "springer",
        "wiley",
        "routledge",
    }
)
_LINE_SEPARATORS: Final[frozenset[str]] = frozenset({"\t", "\n", "\r", "\u2028", "\u2029"})
_STR_FIELD_LIMITS: Final[dict[str, int]] = {
    "title": MAX_TITLE_CHARS,
    "subtitle": MAX_TITLE_CHARS,
    "container_title": MAX_META_CHARS,
    "publisher": MAX_META_CHARS,
    "publisher_place": MAX_META_CHARS,
    "volume": MAX_SHORT_CHARS,
    "issue": MAX_SHORT_CHARS,
    "pages": MAX_SHORT_CHARS,
    "article_number": MAX_SHORT_CHARS,
    "edition": MAX_SHORT_CHARS,
    "published_date": MAX_YEAR_CHARS,
    "url": MAX_TITLE_CHARS,
    "source_type": MAX_SHORT_CHARS,
}
_CROSSREF_FIELD_MAP: Final[tuple[tuple[str, str], ...]] = (
    ("title", "title"),
    ("subtitle", "subtitle"),
    ("container", "container_title"),
    ("volume", "volume"),
    ("issue", "issue"),
    ("pages", "pages"),
    ("article_number", "article_number"),
    ("publisher", "publisher"),
    ("place", "publisher_place"),
    ("edition", "edition"),
    ("published_date", "published_date"),
    ("url", "url"),
)


def sanitize_preview_text(value: str, *, max_chars: int = MAX_META_CHARS) -> str:
    """NFC-normalize text, strip C0/C1/DEL/Cf/BiDi/line-separators, collapse spaces, and cap length."""
    normalized = unicodedata.normalize("NFC", value)
    cleaned: list[str] = []
    for ch in normalized:
        if ch in _LINE_SEPARATORS:
            cleaned.append(" ")
            continue
        code = ord(ch)
        if code <= 0x1F or 0x7F <= code <= 0x9F:
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        cleaned.append(ch)
    collapsed = " ".join("".join(cleaned).split()).strip()
    bounded = collapsed[:max_chars].rstrip() if len(collapsed) > max_chars else collapsed
    return strip_placeholder_text(bounded)


def _validate_preview_pdf_path(raw_path: object) -> Path:
    if not isinstance(raw_path, str):
        raise ValueError("Please provide a local PDF file path (file_path).")
    if "\x00" in raw_path or "\n" in raw_path or "\r" in raw_path:
        raise ValueError("That file path is not valid.")
    stripped = raw_path.strip()
    if not stripped:
        raise ValueError("Please provide a local PDF file path (file_path).")
    normalized = stripped.replace("\\", "/")
    if normalized.startswith("//"):
        raise ValueError("Cannot read files from network or device paths.")
    if any(part == ".." for part in normalized.split("/")):
        raise ValueError("Parent directory traversal ('..') is not allowed in file paths.")
    candidate = Path(stripped).expanduser()
    validated = validate_upload_source_path(candidate, max_bytes=MAX_UPLOAD_FILE_BYTES)
    if validated.suffix.casefold() != ".pdf":
        raise ValueError("Only PDF (.pdf) files can be previewed.")
    return validated


def _read_preview_pdf_bytes(target: Path) -> bytes:
    try:
        read = read_regular_pdf(
            target,
            max_bytes=MAX_UPLOAD_FILE_BYTES,
            require_nonempty=True,
            require_pdf_magic=True,
            compute_sha256=False,
            return_bytes=True,
        )
    except PdfReadError as exc:
        if exc.reason == "symlink":
            raise
        if exc.reason == "not-regular":
            raise ValueError("The selected path does not point to a regular PDF file.") from exc
        if exc.reason == "empty":
            raise ValueError("That PDF file is empty.") from exc
        if exc.reason == "too-large":
            limit_mb = MAX_UPLOAD_FILE_BYTES // (1024 * 1024)
            raise ValueError(f"That PDF file is too large (maximum {limit_mb} MB).") from exc
        if exc.reason == "invalid-magic":
            raise ValueError(
                "That file is not a valid PDF document (missing %PDF- header)."
            ) from exc
        raise
    if not read.data:
        raise ValueError("That PDF file is empty.")
    return read.data


def _is_preview_boilerplate(line: str) -> bool:
    return bool(BOILERPLATE_LINE_RE.match(line) or _PREVIEW_EXTRA_BOILERPLATE_RE.match(line))


def _extract_doi(text: str) -> str:
    for match in DOI_IN_TEXT_RE.finditer(text[:_MAX_SCAN_CHARS]):
        candidate = match.group(1).rstrip(".,;:)]>")
        if valid_doi(candidate):
            return canonical_doi(candidate)
    return ""


def extract_title_from_text(
    page_text: str,
    *,
    max_lines: int = _MAX_SCAN_LINES,
    max_chars: int = MAX_TITLE_CHARS,
    skip_header_cues: bool = True,
) -> str:
    """Return the first plausible title line from extracted PDF text."""
    for raw_line in page_text.splitlines()[:max_lines]:
        line = sanitize_preview_text(raw_line, max_chars=max_chars)
        if len(line) < 4 or PAGE_NUMBER_LINE_RE.fullmatch(line):
            continue
        if BOILERPLATE_LINE_RE.match(line):
            continue
        if skip_header_cues and (
            _PREVIEW_EXTRA_BOILERPLATE_RE.match(line) or _HEADER_META_CUE_RE.search(line)
        ):
            continue
        if sum(1 for ch in line if ch.isalpha()) < 4:
            continue
        return line
    return ""


def _looks_like_person_line(line: str) -> bool:
    if not _BYLINE_LINE_RE.fullmatch(line):
        return False
    return not any(tok.casefold() in _NON_NAME_WORDS for tok in line.split())


def _extract_authors(joined_text: str, article_page: str, title: str) -> list[str]:
    compound = compound_author(joined_text[:_MAX_SCAN_CHARS])
    if compound:
        cleaned = sanitize_preview_text(compound, max_chars=MAX_AUTHOR_CHARS)
        return [cleaned] if cleaned else []
    cite_match = _TO_CITE_RE.search(joined_text[:_MAX_SCAN_CHARS])
    if cite_match is not None:
        auth_match = _CITATION_AUTHORS_RE.match(cite_match.group(1).strip())
        if auth_match is not None:
            parts = re.split(r"\s*(?:;|,\s*(?:and|&)|and|&)\s*", auth_match.group(1))
            found = [
                cleaned
                for part in parts
                if (cleaned := sanitize_preview_text(part, max_chars=MAX_AUTHOR_CHARS))
            ]
            if found:
                return found[:20]
    seen_title = not title
    for raw_line in article_page.splitlines()[:25]:
        line = sanitize_preview_text(raw_line, max_chars=MAX_AUTHOR_CHARS)
        if not line:
            continue
        if not seen_title:
            seen_title = line == title
            continue
        if _is_preview_boilerplate(line) or _HEADER_META_CUE_RE.search(line):
            continue
        if _looks_like_person_line(line):
            return [line]
        break
    return []


def _extract_container_fields(text: str) -> dict[str, str]:
    for raw_line in text.splitlines()[:_MAX_SCAN_LINES]:
        line = sanitize_preview_text(raw_line, max_chars=MAX_META_CHARS)
        if not line or _is_preview_boilerplate(line):
            continue
        match = _JOURNAL_VOL_ISSUE_PAGES_RE.match(line)
        if match is None:
            continue
        journal = sanitize_preview_text(match.group("journal"), max_chars=MAX_META_CHARS)
        if any(tok in journal.casefold() for tok in ("http", "doi", "copyright")):
            continue
        out = {
            "container_title": journal,
            "volume": sanitize_preview_text(match.group("vol"), max_chars=MAX_SHORT_CHARS),
        }
        issue = match.group("issue") or match.group("issue2") or ""
        if issue:
            out["issue"] = sanitize_preview_text(issue, max_chars=MAX_SHORT_CHARS)
        if match.group("pages"):
            out["pages"] = sanitize_preview_text(match.group("pages"), max_chars=MAX_SHORT_CHARS)
        return out
    return {}


def _guess_source_type(meta: Mapping[str, Any], article_page: str) -> str:
    if meta["doi"] or meta["container_title"] or meta["volume"] or meta["article_number"]:
        return "journal_article"
    head_lines = article_page.splitlines()[:10]
    if any(_REPORT_CUE_RE.match(line.strip()) for line in head_lines):
        return "report"
    return "other"


def extract_metadata_from_pages(pages: Sequence[str]) -> dict[str, Any]:
    """Extract sanitized bibliographic preview fields from at most 3 page strings."""
    bounded = list(pages[:PREVIEW_MAX_PAGES])
    first_page = bounded[0] if bounded else ""
    cover_sheet = len(bounded) >= 2 and is_publisher_cover_sheet(first_page)
    article_page = bounded[1] if cover_sheet else first_page
    joined_text = "\n".join(page for page in bounded if page.strip())
    is_scanned = not joined_text.strip()

    meta: dict[str, Any] = {
        "title": "",
        "sanitized_title": "",
        "authors": [],
        "year": "",
        "doi": "",
        "container_title": "",
        "volume": "",
        "issue": "",
        "pages": "",
        "article_number": "",
        "publisher": "",
        "publisher_place": "",
        "edition": "",
        "subtitle": "",
        "editors": [],
        "translators": [],
        "url": "",
        "published_date": "",
        "source_type": "other",
        "preview_pages_read": len(bounded),
        "is_scanned": is_scanned,
        "needs_metadata": True,
        "used_online_lookup": False,
        "field_provenance": {},
        "warnings": [],
        "untrusted": True,
        "untrusted_notice": UNTRUSTED_FENCE,
    }
    if is_scanned:
        meta["warnings"] = [
            "No selectable text was found in the first pages; enter the source details manually."
        ]
        return meta

    title = extract_title_from_text(article_page) or (
        extract_title_from_text(first_page) if cover_sheet else ""
    )
    year = publication_year(first_page) or (publication_year(article_page) if cover_sheet else "")
    doi = _extract_doi(joined_text)
    art_num = article_number_in(joined_text[:_MAX_SCAN_CHARS]) or ""
    authors = _extract_authors(joined_text, article_page, title)
    container = _extract_container_fields(article_page) or (
        _extract_container_fields(first_page) if cover_sheet else {}
    )

    meta["title"] = title
    meta["sanitized_title"] = title
    meta["authors"] = authors
    meta["year"] = sanitize_preview_text(year or "", max_chars=MAX_YEAR_CHARS)
    meta["doi"] = doi
    meta["article_number"] = sanitize_preview_text(art_num, max_chars=MAX_SHORT_CHARS)
    meta.update(container)
    meta["source_type"] = _guess_source_type(meta, article_page)

    provenance: dict[str, str] = {}
    for key in (
        "title",
        "authors",
        "year",
        "doi",
        "container_title",
        "volume",
        "issue",
        "pages",
        "article_number",
    ):
        if meta[key]:
            provenance[key] = "pdf"
    if meta["source_type"] != "other":
        provenance["source_type"] = "pdf"
    meta["field_provenance"] = provenance
    meta["needs_metadata"] = not (meta["title"] and meta["authors"] and meta["year"])
    return meta


def _apply_crossref_record(meta: dict[str, Any], record: Mapping[str, Any]) -> None:
    provenance = meta["field_provenance"]
    for src_key, dst_key in _CROSSREF_FIELD_MAP:
        raw_val = record.get(src_key)
        if not isinstance(raw_val, str) or not raw_val.strip():
            continue
        cleaned = sanitize_preview_text(raw_val, max_chars=_STR_FIELD_LIMITS[dst_key])
        if cleaned:
            meta[dst_key] = cleaned
            provenance[dst_key] = "crossref"
    if meta["title"]:
        meta["sanitized_title"] = meta["title"]
    if parsed_year := parse_calendar_year(str(record.get("published_date") or "")):
        meta["year"] = parsed_year
        provenance["year"] = "crossref"
    for people_key in ("authors", "editors", "translators"):
        raw_people = record.get(people_key)
        if isinstance(raw_people, list):
            cleaned_people = [
                cleaned
                for item in raw_people[:100]
                if isinstance(item, str)
                and (cleaned := sanitize_preview_text(item, max_chars=MAX_AUTHOR_CHARS))
            ]
            if cleaned_people:
                meta[people_key] = cleaned_people
                provenance[people_key] = "crossref"
    raw_type = record.get("source_type")
    if isinstance(raw_type, str) and raw_type.strip():
        meta["source_type"] = normalize_source_type(raw_type).value
        provenance["source_type"] = "crossref"
    if record.get("retracted") in (True, "true"):
        meta["retracted"] = True
        notice = sanitize_preview_text(
            str(record.get("retraction_doi") or ""), max_chars=MAX_META_CHARS
        )
        if notice:
            meta["retraction_doi"] = notice
        meta["warnings"] = [
            *meta["warnings"],
            "This source is flagged as retracted in Crossref and should not be cited.",
        ]


def _enrich_via_doi(meta: dict[str, Any]) -> None:
    doi = canonical_doi(str(meta.get("doi") or ""))
    if not doi or safe_url.resolver_mode() not in {"live", "fixture"}:
        return
    cr_record = resolvers.crossref_doi_lookup(doi)
    if isinstance(cr_record, Mapping) and cr_record:
        meta["used_online_lookup"] = True
        _apply_crossref_record(meta, cr_record)
        meta["needs_metadata"] = not (meta["title"] and meta["authors"] and meta["year"])
        return
    doi_record = resolvers.doi_org_lookup(doi)
    if isinstance(doi_record, Mapping):
        raw_url = doi_record.get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            clean_url = sanitize_preview_text(raw_url, max_chars=MAX_TITLE_CHARS)
            if clean_url:
                meta["used_online_lookup"] = True
                meta["url"] = clean_url
                meta["field_provenance"]["url"] = "doi_org"


def extract_pdf_citation_preview(
    file_path: str,
    *,
    allow_online_lookup: bool = False,
) -> dict[str, Any]:
    """Validate, read once in memory, and extract bounded citation metadata from a local PDF."""
    target = _validate_preview_pdf_path(file_path)
    pdf_bytes = _read_preview_pdf_bytes(target)
    pages = extract_pdf_pages(pdf_bytes, max_pages=PREVIEW_MAX_PAGES)
    if has_pdf_encrypt_name(pdf_bytes) and not any(page.strip() for page in pages):
        raise ValueError("This PDF is password-protected and cannot be read automatically.")
    meta = extract_metadata_from_pages(pages)
    if allow_online_lookup:
        _enrich_via_doi(meta)
    return meta
