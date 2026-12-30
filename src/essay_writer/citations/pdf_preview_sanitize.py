"""Sanitization and front-page line classification helpers for bounded PDF citation previews."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Final

from camp_cite import strip_placeholder_text
from camp_cite.names import KNOWN_ORGANISATIONS, fold_name, is_organisation_name

PREVIEW_MAX_PAGES: Final[int] = 3
MAX_TITLE_CHARS: Final[int] = 300
MAX_AUTHOR_CHARS: Final[int] = 150
MAX_META_CHARS: Final[int] = 200
MAX_SHORT_CHARS: Final[int] = 64
MAX_YEAR_CHARS: Final[int] = 32

_LINE_SEPARATORS: Final[frozenset[str]] = frozenset({"\t", "\n", "\r", "\u2028", "\u2029"})
_YEAR_PAT: Final[str] = r"1[6-9]\d{2}|20\d{2}"

REPORT_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:working\s+paper|technical\s+report|research\s+report|policy\s+brief|report\s+(?:no\.?|#))\b",
    re.IGNORECASE,
)
EDITION_CORE: Final[str] = (
    r"(?:(?:\d{1,2}(?:st|nd|rd|th)|second|third|fourth|fifth|sixth|seventh|eighth|"
    r"ninth|tenth|eleventh|twelfth)\s+(?:rev(?:ised)?\.?\s+)?(?:ed\.|edn\.?|edition)"
    r"|(?:rev(?:ised)?(?:\s+and\s+(?:expanded|updated|enlarged))?\.?|updated|new)"
    r"\s+(?:ed\.|edn\.?|edition))"
)
EDITION_STANDALONE_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?:edition\s*:\s*)?(?P<ed>{EDITION_CORE})"
    rf"(?:(?:\s*,\s*|\s+)(?:{_YEAR_PAT}))?(?:\s*\([A-Za-z.\s]{{1,20}}\))?\.?$",
    re.IGNORECASE,
)
IN_CHAPTER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[;|•·]\s*+)In:?\s++(?P<editors>[A-Z][^\n()]{1,140}?)\s*+"
    r"\(\s*+(?:[Ee]ds?\.?|EDS?\.?)\s*+\)\s*+,?\s++(?P<book>[A-Z\"'“‘][^\n]{2,180})"
)
_ARXIV_OR_PMID_START_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:arxiv\s*:|pmid\s*[:#]?|pubmed\s+id\s*[:#]?|edited\s+by\b|ed\.\s+by\b)",
    re.IGNORECASE,
)
_BYLINE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){1,3}$"
)

_NON_NAME_WORDS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "abstract article coastal commentary conclusion copyright department editorial",
            "elsevier institute introduction journal keywords paper policy press proceedings",
            "references report research review routledge science springer studies summary",
            "transit university urban wiley",
        )
    ).split()
)
PROSE_VERBS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "analyzed analysed are because compares conducted could describes discusses during",
            "evaluates examines experiment found had has have however investigates is may might",
            "ordered presents provides reported reviewed should showed study survey that trial",
            "was were whereas which will would",
        )
    ).split()
)
_DOC_TITLE_WORDS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "analysis annual assessment brief briefing chapter compendium edition evaluation",
            "framework guide guidelines handbook journal manual monograph outlook overview paper",
            "part policy proceedings projections report review section strategy study summary",
            "toolkit volume",
        )
    ).split()
)
_BYLINE_ORG_CUES: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "academy academies administration agency alliance assembly association authority",
            "bank board bureau cabinet center centre coalition collaborative collective college",
            "commission committee commonwealth confederation congress consortium corporation",
            "council court department directorate embassy federation forum foundation government",
            "hospital inspectorate institute institution intergovernmental library ministry",
            "municipality museum network observatory office ombudsman organisation organization",
            "panel parliament partnership police program programme regulator secretariat senate",
            "service services society standards syndicate taskforce treasury tribunal trust",
            "union university",
        )
    ).split()
)
_IMPRINT_TAIL_WORDS: Final[frozenset[str]] = frozenset(
    {"imprint", "press", "publications", "publishers", "publishing"}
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


def is_verso_header_or_chapter_line(line: str) -> bool:
    """True when a front-page line is an identifier stamp, edition line, or chapter header."""
    if _ARXIV_OR_PMID_START_RE.match(line) is not None:
        return True
    if IN_CHAPTER_RE.match(line) is not None:
        return True
    return EDITION_STANDALONE_RE.fullmatch(line) is not None


def looks_like_person_line(line: str) -> bool:
    """True when a standalone byline line matches a 2-to-4-word personal name."""
    if not _BYLINE_LINE_RE.fullmatch(line):
        return False
    return not any(tok.casefold() in _NON_NAME_WORDS for tok in line.split())


def _has_strong_byline_org_cue(tokens: list[str], lowered: list[str], cleaned: str) -> bool:
    if fold_name(cleaned).casefold() in KNOWN_ORGANISATIONS:
        return True
    if len(tokens) == 1:
        return is_organisation_name(cleaned)
    first_bare = tokens[0].strip(".,;:()[]{}\"'")
    if len(first_bare) >= 2 and first_bare.isupper() and first_bare.isascii():
        return is_organisation_name(cleaned)
    if any(word in _BYLINE_ORG_CUES for word in lowered):
        return is_organisation_name(cleaned)
    return False


def looks_like_org_byline(line: str) -> bool:
    """True when a standalone PDF front-page line names a corporate author rather than prose or a title."""
    cleaned = line.strip()
    if not cleaned or len(cleaned) > 100 or any(ch in cleaned for ch in ":;?!()"):
        return False
    if REPORT_CUE_RE.match(cleaned) is not None or is_verso_header_or_chapter_line(cleaned):
        return False
    tokens = cleaned.split()
    if len(tokens) > 12:
        return False
    lowered = [tok.strip(".,'\"&").casefold() for tok in tokens]
    if any(word in PROSE_VERBS or word in _DOC_TITLE_WORDS for word in lowered):
        return False
    if lowered[-1] in _IMPRINT_TAIL_WORDS:
        return False
    if lowered[0] == "the" and not is_organisation_name(" ".join(tokens[1:])):
        return False
    if cleaned.endswith(".") and len(tokens) > 1:
        return False
    return _has_strong_byline_org_cue(tokens, lowered, cleaned)


def extract_byline_candidate(line: str) -> str:
    """Return a sanitized person or corporate-author byline candidate, or empty string."""
    candidate = line[3:].strip() if line.startswith(("By ", "by ")) else line
    if looks_like_person_line(candidate) or looks_like_org_byline(candidate):
        return candidate
    return ""


_PDF_PROVENANCE_KEYS: Final[tuple[str, ...]] = (
    "title",
    "authors",
    "year",
    "doi",
    "isbn",
    "arxiv_id",
    "pmid",
    "container_title",
    "volume",
    "issue",
    "pages",
    "article_number",
    "publisher",
    "publisher_place",
    "edition",
    "editors",
)


def guess_source_type(
    meta: Mapping[str, Any],
    article_page: str,
    *,
    is_book_chapter: bool = False,
) -> str:
    """Classify local PDF preview metadata into a canonical Camp Cite source_type."""
    if is_book_chapter:
        return "book_chapter"
    has_journal_cues = bool(meta["volume"] or meta["article_number"] or meta["container_title"])
    has_book_cues = bool(
        meta["isbn"]
        and (meta["publisher"] or meta["edition"] or meta["publisher_place"] or meta["editors"])
    )
    doi = str(meta.get("doi") or "")
    arxiv_id = str(meta.get("arxiv_id") or "")
    if has_journal_cues:
        return "journal_article"
    if has_book_cues:
        return "book"
    if arxiv_id and (not doi or doi.startswith("10.48550/")):
        return "preprint"
    if doi:
        return "journal_article"
    head_lines = article_page.splitlines()[:10]
    if any(REPORT_CUE_RE.match(line.strip()) for line in head_lines):
        return "report"
    return "other"


def apply_verso_metadata(
    meta: dict[str, Any],
    verso: Mapping[str, Any],
    article_page: str,
) -> None:
    """Populate verso fields, source_type, field_provenance, and needs_metadata in place."""
    for key in ("isbn", "arxiv_id", "pmid", "publisher", "publisher_place", "edition", "editors"):
        meta[key] = verso[key]
    if verso["is_book_chapter"]:
        if verso["container_title"]:
            meta["container_title"] = verso["container_title"]
        if verso["pages"] and not meta["pages"]:
            meta["pages"] = verso["pages"]
    meta["source_type"] = guess_source_type(
        meta, article_page, is_book_chapter=bool(verso["is_book_chapter"])
    )
    provenance = {key: "pdf" for key in _PDF_PROVENANCE_KEYS if meta[key]}
    if meta["source_type"] != "other":
        provenance["source_type"] = "pdf"
    meta["field_provenance"] = provenance
    meta["needs_metadata"] = not (
        meta["title"] and (meta["authors"] or meta["editors"]) and meta["year"]
    )
