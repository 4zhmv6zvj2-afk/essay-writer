"""Normalization, sanitization, and filename/text fallback helpers for ``add_pdf``."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from essay_writer.domain.ir import (
    DEFAULT_TITLE_CASING,
    EvidenceRecord,
    TitleCasing,
    normalize_title_casing,
)
from essay_writer.research.sources import canonical_doi, parse_calendar_year, valid_doi

MAX_TITLE_CHARS: Final[int] = 300
MAX_AUTHOR_CHARS: Final[int] = 150
MAX_META_CHARS: Final[int] = 200
MAX_SHORT_META_CHARS: Final[int] = 64
MAX_YEAR_CHARS: Final[int] = 32

_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"\b(19\d{2}|20\d{2})\b")
_DOI_IN_TEXT_RE: Final[re.Pattern[str]] = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)]+)")
_PAGE_NUMBER_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:p{1,2}\.?\s*)?(?:\d{1,5}|[ivxlcdm]{1,8})(?:\s+of\s+\d{1,5})?$",
    re.IGNORECASE,
)
_BOILERPLATE_TITLE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:please\s+cite|to\s+cite|doi\s*:|https?://|www\.|abstract\b|keywords\b|"
    r"open\s+access\b|research\s+article\b|original\s+article\b|review\s+article\b|"
    r"downloaded\b|received\b|accepted\b|published\b|copyright\b|©)",
    re.IGNORECASE,
)
_GENERIC_FILENAME_STEMS: Final[frozenset[str]] = frozenset(
    {
        "article",
        "doc",
        "document",
        "download",
        "draft",
        "file",
        "notes",
        "paper",
        "pdf",
        "reading",
        "scan",
        "source",
        "untitled",
    }
)

EXTRA_TEXT_FIELDS: Final[tuple[tuple[str, int], ...]] = (
    ("volume", MAX_SHORT_META_CHARS),
    ("issue", MAX_SHORT_META_CHARS),
    ("pages", MAX_SHORT_META_CHARS),
    ("article_number", MAX_SHORT_META_CHARS),
    ("edition", MAX_SHORT_META_CHARS),
    ("place", MAX_META_CHARS),
    ("institution", MAX_META_CHARS),
    ("report_number", MAX_SHORT_META_CHARS),
    ("conference_name", MAX_META_CHARS),
    ("conference_location", MAX_META_CHARS),
    ("conference_date", MAX_SHORT_META_CHARS),
    ("archive", MAX_META_CHARS),
    ("archive_id", MAX_SHORT_META_CHARS),
    ("version", MAX_SHORT_META_CHARS),
    ("url", MAX_TITLE_CHARS),
    ("accessed", MAX_YEAR_CHARS),
    ("published_date", MAX_YEAR_CHARS),
    ("subtitle", MAX_TITLE_CHARS),
)
EXTRA_LIST_FIELDS: Final[tuple[str, ...]] = ("editors", "translators")
CONFIRMED_MCP_EXTRA_KEYS: Final[frozenset[str]] = frozenset(
    {"title_casing", *(k for k, _ in EXTRA_TEXT_FIELDS), *EXTRA_LIST_FIELDS}
)


@dataclass(frozen=True, slots=True)
class ConfirmedPdfFields:
    authors: tuple[str, ...] = ()
    year: str = ""
    title: str | None = None
    doi: str | None = None
    source_type: str | None = None
    publisher: str | None = None
    container_title: str | None = None
    title_casing: TitleCasing = DEFAULT_TITLE_CASING
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    article_number: str = ""
    edition: str | None = None
    place: str | None = None
    institution: str = ""
    report_number: str = ""
    conference_name: str = ""
    conference_location: str = ""
    conference_date: str = ""
    archive: str = ""
    archive_id: str = ""
    version: str = ""
    url: str | None = None
    accessed: str | None = None
    published_date: str = ""
    subtitle: str = ""
    editors: tuple[str, ...] = ()
    translators: tuple[str, ...] = ()


def sanitize_metadata_text(value: str, *, max_chars: int = MAX_META_CHARS) -> str:
    """Strip C0/C1/DEL control chars and Unicode Cf format/BiDi chars, normalize spaces, and cap length."""
    cleaned_chars: list[str] = []
    for ch in value:
        code = ord(ch)
        if code <= 0x1F or 0x7F <= code <= 0x9F:
            if ch in ("\t", "\n", "\r"):
                cleaned_chars.append(" ")
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):
            continue
        cleaned_chars.append(ch)
    collapsed = " ".join("".join(cleaned_chars).split()).strip()
    return collapsed[:max_chars].rstrip() if len(collapsed) > max_chars else collapsed


def normalize_authors_arg(
    author: str | Sequence[str] | None, *, field_name: str = "author"
) -> tuple[str, ...]:
    raw_val: object = author
    if raw_val is None:
        return ()
    if isinstance(raw_val, str):
        raw = sanitize_metadata_text(raw_val, max_chars=MAX_AUTHOR_CHARS * 4)
        if not raw:
            return ()
        if ";" in raw:
            return tuple(
                cleaned
                for piece in raw.split(";")
                if (cleaned := sanitize_metadata_text(piece, max_chars=MAX_AUTHOR_CHARS))
            )
        single = sanitize_metadata_text(raw, max_chars=MAX_AUTHOR_CHARS)
        return (single,) if single else ()
    if isinstance(raw_val, Sequence) and not isinstance(raw_val, (bytes, bytearray)):
        out: list[str] = []
        for item in raw_val:
            if not isinstance(item, str):
                raise ValueError(f"{field_name} entries must be strings.")
            cleaned = sanitize_metadata_text(item, max_chars=MAX_AUTHOR_CHARS)
            if cleaned:
                out.append(cleaned)
        return tuple(out)
    raise ValueError(f"{field_name} must be a string or list of strings.")


def normalize_year_arg(year: str | int | None) -> str:
    if year is None:
        return ""
    if isinstance(year, bool):
        raise ValueError("year cannot be a boolean; provide a 4-digit publication year.")
    if isinstance(year, int):
        if not (1000 <= year <= 2100):
            raise ValueError(f"year must be a 4-digit year (1000-2100), got {year}.")
        return str(year)
    if isinstance(year, str):
        cleaned = sanitize_metadata_text(year, max_chars=MAX_YEAR_CHARS)
        if not cleaned:
            return ""
        return parse_calendar_year(cleaned) or cleaned
    raise ValueError("year must be a 4-digit year string or integer.")


def normalize_optional_text(
    value: object,
    field_name: str,
    *,
    max_chars: int = MAX_META_CHARS,
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = sanitize_metadata_text(value, max_chars=max_chars)
    return cleaned or None


def normalize_confirmed_pdf_fields(
    *,
    author: str | Sequence[str] | None = None,
    year: str | int | None = None,
    title: str | None = None,
    doi: str | None = None,
    source_type: str | None = None,
    publisher: str | None = None,
    container_title: str | None = None,
    extra_fields: Mapping[str, Any] | None = None,
) -> ConfirmedPdfFields:
    """Validate and sanitize confirmed bibliographic fields for ``add_pdf``."""
    extras = dict(extra_fields) if extra_fields is not None else {}
    unknown = sorted(k for k in extras if k not in CONFIRMED_MCP_EXTRA_KEYS)
    if unknown:
        raise ValueError(f"Unexpected confirmed PDF field(s): {', '.join(unknown)}.")
    raw_doi = normalize_optional_text(doi, "doi", max_chars=MAX_META_CHARS)
    raw_casing = extras.get("title_casing")
    if raw_casing is not None and not isinstance(raw_casing, str):
        raise ValueError("title_casing must be 'raw', 'sentence', or 'title'.")
    casing = normalize_title_casing(raw_casing)
    norm_text: dict[str, str | None] = {
        key: normalize_optional_text(extras.get(key), key, max_chars=limit)
        for key, limit in EXTRA_TEXT_FIELDS
    }
    return ConfirmedPdfFields(
        authors=normalize_authors_arg(author, field_name="author"),
        year=normalize_year_arg(year),
        title=normalize_optional_text(title, "title", max_chars=MAX_TITLE_CHARS),
        doi=canonical_doi(raw_doi) or raw_doi,
        source_type=normalize_optional_text(
            source_type, "source_type", max_chars=MAX_SHORT_META_CHARS
        ),
        publisher=normalize_optional_text(publisher, "publisher", max_chars=MAX_META_CHARS),
        container_title=normalize_optional_text(
            container_title, "container_title", max_chars=MAX_META_CHARS
        ),
        title_casing=casing,
        volume=norm_text["volume"],
        issue=norm_text["issue"],
        pages=norm_text["pages"],
        article_number=norm_text["article_number"] or "",
        edition=norm_text["edition"],
        place=norm_text["place"],
        institution=norm_text["institution"] or "",
        report_number=norm_text["report_number"] or "",
        conference_name=norm_text["conference_name"] or "",
        conference_location=norm_text["conference_location"] or "",
        conference_date=norm_text["conference_date"] or "",
        archive=norm_text["archive"] or "",
        archive_id=norm_text["archive_id"] or "",
        version=norm_text["version"] or "",
        url=norm_text["url"],
        accessed=norm_text["accessed"],
        published_date=norm_text["published_date"] or "",
        subtitle=norm_text["subtitle"] or "",
        editors=normalize_authors_arg(extras.get("editors"), field_name="editors"),
        translators=normalize_authors_arg(extras.get("translators"), field_name="translators"),
    )


def extract_extra_pdf_fields(args: Mapping[str, Any]) -> dict[str, Any]:
    """Pull optional confirmed bibliographic fields from an MCP ``add_pdf`` argument map."""
    return {key: args[key] for key in CONFIRMED_MCP_EXTRA_KEYS if key in args}


def build_pdf_evidence_record(
    *,
    confirmed: ConfirmedPdfFields,
    resolved_title: str,
    resolved_authors: tuple[str, ...],
    resolved_year: str,
    resolved_doi: str | None,
    canonical_locator: str,
    printed_pages: tuple[str, ...],
    file_sha256: str,
    extracted_article_number: str,
) -> EvidenceRecord:
    return EvidenceRecord(
        source_id="S1",
        title=resolved_title,
        authors=resolved_authors,
        year=resolved_year,
        doi=resolved_doi,
        locator=canonical_locator,
        printed_pages=printed_pages,
        file_sha256=file_sha256,
        journal=confirmed.container_title,
        volume=confirmed.volume,
        issue=confirmed.issue,
        pages=confirmed.pages,
        publisher=confirmed.publisher,
        place=confirmed.place,
        edition=confirmed.edition,
        url=confirmed.url,
        accessed=confirmed.accessed,
        source_type=confirmed.source_type,
        editors=confirmed.editors,
        translators=confirmed.translators,
        published_date=confirmed.published_date,
        article_number=confirmed.article_number or extracted_article_number,
        subtitle=confirmed.subtitle,
        institution=confirmed.institution,
        report_number=confirmed.report_number,
        version=confirmed.version,
        archive=confirmed.archive,
        archive_id=confirmed.archive_id,
        conference_name=confirmed.conference_name,
        conference_location=confirmed.conference_location,
        conference_date=confirmed.conference_date,
        title_casing=confirmed.title_casing,
    )


def extract_doi_from_text(text: str) -> str | None:
    head = text[:3000]
    for match in _DOI_IN_TEXT_RE.finditer(head):
        candidate = match.group(1).rstrip(".,;:)")
        validated = valid_doi(candidate)
        if validated:
            return validated
    return None


def extract_title_from_text(text: str) -> str:
    for raw_line in text.splitlines()[:30]:
        line = " ".join(raw_line.split()).strip()
        if len(line) < 4 or len(line) > 220:
            continue
        if _PAGE_NUMBER_LINE_RE.fullmatch(line):
            continue
        if _BOILERPLATE_TITLE_LINE_RE.match(line):
            continue
        if sum(1 for ch in line if ch.isalpha()) < 4:
            continue
        return line
    return ""


def humanize_filename_title(stem: str) -> str:
    cleaned = " ".join(re.sub(r"[-_]+", " ", stem).strip().split())
    return cleaned.title() if cleaned else "Untitled PDF Source"


def extract_author_from_filename(stem: str) -> tuple[str, ...]:
    tokens = [tok for tok in re.split(r"[-_\s]+", stem) if tok]
    if not tokens:
        return ()
    first = tokens[0]
    if not first.isalpha() or len(first) < 2 or first.casefold() in _GENERIC_FILENAME_STEMS:
        return ()
    if len(tokens) >= 2 and _YEAR_RE.fullmatch(tokens[1]):
        return (first.capitalize(),)
    return ()


def extract_year_from_filename(stem: str) -> str:
    match = _YEAR_RE.search(stem)
    return match.group(1) if match is not None else ""
