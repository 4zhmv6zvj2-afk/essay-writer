"""Open a gathered source or PDF for reading and citation checks.

A .pdf is opened, including a file larger than 2MB. Author, year, and page
are checked against that text. The publication year is the year on that
file's own cite line. A page with no extractable text is recorded
in pdf-read-gaps.json and is not quoted. A gap file from the read chop is
used when it is already there. Sequence-scoped PDF reads share one
extracted-text/ sidecar cache keyed on (source, mtime_ns, size, gaps).

The surname comes from the article's own author line when a download cover
or a please-cite token inverts a compound surname. A reference page is a
number the file prints. The PDF viewer index is not a page. An article
number stays in the article-number slot.
"""

from __future__ import annotations

import ctypes
import hashlib
import itertools
import json
import os
import re
import stat
import struct
import threading
import unicodedata
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from essay_writer.brief.vision import is_image_suffix, saved_photo_words
from essay_writer.citations.camp_cite_adapter import normalize_author, page_value_kind
from essay_writer.citations.pdf_grounding_helpers import (
    PDF_TYPOGRAPHIC_NORMALIZE_MAP,
    extract_two_column_page_text,
    has_pdf_encrypt_name,
    is_bare_roman_front_matter,
    repeated_edge_skeletons_for_pages,
    select_edge_line_indices,
)
from essay_writer.citations.textutil import decode_stored_text
from essay_writer.diagnostics.incident import note
from essay_writer.domain.manuscript_codec import format_roman_page, parse_roman_page
from essay_writer.research.sources import AUTHOR_PARTICLES
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    file_lock,
    refuse_repo_write,
    replace_bytes,
    replace_text,
)
from essay_writer.workspace.fingerprint import file_stat_stamp
from essay_writer.workspace.known_paths import allow_research_path, research_file
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    TEXT_SUFFIXES,
    module_code,
    refuse_absolute_symlink_chain,
    relative,
    sequence_number,
    uploads_dir,
    work_dir,
    workspace_root,
)

PART_LIMIT = 20_000_000
GAPS_NAME = "pdf-read-gaps.json"
MAX_CHOP_PARTS = 64
MAX_STREAM_BYTES = 4 * 1024 * 1024
MAX_DOC_STREAM_BYTES = 16 * 1024 * 1024
MAX_DOC_TEXT_CHARS = 4_000_000
MAX_PDF_PAGES = 512
MAX_PDF_OBJECTS = 50_000
MAX_PDF_STREAMS = 5_000
MAX_BLANK_PAGE_GAPS = 64
MAX_TOTAL_GAPS = 256
MAX_GAPS_FILE_BYTES = 2 * 1024 * 1024
MAX_PAGE_IMAGE_PDF_BYTES = 100 * 1024 * 1024
MAX_PAGE_IMAGE_SIDE = 5000
MAX_PAGE_IMAGE_PIXELS = 20_000_000
_MULTIMODAL_RENDER_DPIS: tuple[int, ...] = (140, 110)
_MAX_VISUAL_PAGE_OBJECTS = 4096
_MAX_VISUAL_TRAVERSAL_OBJECTS = 16_384
_MAX_VISUAL_FORM_DEPTH = 4
_FORBIDDEN_SLICE_PDF_TOKENS_RE = re.compile(
    rb"/(?:Metadata|PieceInfo|AA|JavaScript|JS|OpenAction|Launch|RichMedia|"
    rb"Filespec|EF|EmbeddedFiles|AcroForm|XFA|Annots|ObjStm)(?![A-Za-z0-9_])"
)
_PDF_WS = frozenset(b" \t\r\n\f\x00")
_PDF_DELIM = frozenset(b"()<>[]{}/%")
_PDF_WS_OR_DELIM = _PDF_WS | _PDF_DELIM
_PDF_TOP_SCAN_RE = re.compile(
    rb"(?<![^ \t\r\n\f\x00()<>[\]{}/%])\d+[ \t\r\n\f\x00]+\d+[ \t\r\n\f\x00]+obj"
    rb"(?=[ \t\r\n\f\x00()<>[\]{}/%])|[(\[<%]"
)
_PDF_STREAM_START_RE = re.compile(rb"[ \t\r\n\f\x00]*stream(?:\r\n|\n)")
_PDF_ENDSTREAM_AFTER_BODY_RE = re.compile(rb"(?:\r\n|\n|\r)?endstream(?![A-Za-z0-9_])")
_PDF_COMMENT_END_RE = re.compile(rb"[\r\n]")
MAX_PDF_CACHE_BYTES = MAX_DOC_TEXT_CHARS * 4 + 65_536

# PDFium is not thread-safe; serialize all pypdfium2 calls process-wide.
PDFIUM_LOCK = threading.Lock()

_YEAR = r"1[6-9]\d{2}|20\d{2}"
_WORD = r"[A-Z][A-Za-z'’\-]{1,60}"
_NAME = rf"{_WORD}(?:[ \t]++{_WORD}){{0,6}}"
_NAMES = rf"{_NAME}(?:[ \t]++(?:and|&)[ \t]++{_NAME}){{0,4}}"
_INITIALS = r"[A-Z](?:\.[ \t]*+[A-Z]){0,5}\.?"
_PLEASE = re.compile(
    r"please\s+cite(?:\s+this\s+article)?\s+as:\s*",
    re.IGNORECASE,
)
_TO_CITE_ARTICLE = re.compile(r"\bto\s+cite\s+this\s+article\s*:\s*", re.IGNORECASE)
_COVER_BOILERPLATE_START = re.compile(
    r"(?i)^(?:view\s+the\s+article\s+online|this\s+content\s+was\s+downloaded|"
    r"content\s+from\s+this\s+work|downloaded\b|accessed\b|terms\b|https?://|doi\s*:)"
)
_PUBLISHER_COVER_STRONG_CUE = re.compile(
    r"(?i)(?:"
    r"\bto\s+cite\s+this\s+article\s*:|"
    r"\byour\s+use\s+of\s+the\s+jstor\s+archive\b|"
    r"\bjstor\s+is\s+a\s+not-for-profit\b|"
    r"\bview\s+the\s+article\s+online\s+for\s+updates\s+and\s+enhancements\b|"
    r"\bthis\s+content\s+was\s+downloaded\s+from\b|"
    r"\bjstor\s+download\s+cover\b|"
    r"\bstable\s+url\s*:\s*https?://(?:www\.)?jstor\.org/|"
    r"\biopscience\.iop\.org\b"
    r")"
)
_PUBLISHER_COVER_SOFT_CUE = re.compile(
    r"(?i)(?:\bjstor\.org\b|\biopscience\b|\bcontent\s+from\s+this\s+work\s+may\s+be\s+used\b)"
)
_PLEASE_CITE = re.compile(
    r"please\s+cite(?:\s+this\s+article)?\s+as:\s*([^\n]+)",
    re.IGNORECASE,
)
_PLEASE_AUTHOR = re.compile(r"^([A-Z][A-Za-z'’\-]+),\s*([A-Z](?:\s*\.?\s*[A-Z])*\.?)")
_SURNAME_FIRST = re.compile(
    r"^([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+)+),\s+([A-Z](?:\.[A-Z])*\.?|[A-Z][A-Za-z.\-]+(?:\s+[A-Z][A-Za-z.\-]+)*)\.?$"
)
_BYLINE = re.compile(r"^([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){1,6})$")
_YEAR_BYLINE = re.compile(rf"^{_NAME}$")
_CITE = re.compile(
    rf"(?<![A-Za-z'’\-])(?P<who>{_NAMES})"
    rf"(?:,[ \t]*+(?P<initials>{_INITIALS}))?"
    rf"[ \t]*+\((?P<year>{_YEAR})[a-z]?(?P<close>\))?"
    rf"(?P<after>[ \t]*+[A-Za-z][A-Za-z'’\-]*)?"
)
_PAREN_YEAR = re.compile(rf"\(({_YEAR})[a-z]?\)?")
_AND = re.compile(r"\s+and\s+|\s*&\s*", re.IGNORECASE)
_DOWNLOAD = re.compile(
    r"(?i)\b(?:downloaded|download|retrieved|last\s+accessed|accessed(?:\s+(?:on|via|at|from|:)|\s+\d))\b"
)
_ACCESS_WORD = re.compile(
    r"(?i)^[-•·* \t]*+(?:downloaded|download|retrieved|last[ \t]+accessed|accessed|viewed)\b"
)
_MONTH_PAT = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_EDITORIAL_NON_PUB = re.compile(r"(?i)\b(?:received|submitted|revised|accepted)\b")
_PUB_DATE_VALUE = re.compile(
    rf"^(?:"
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?[ \t]+)?{_MONTH_PAT}\.?[ \t]+(?:\d{{1,2}}(?:st|nd|rd|th)?,?[ \t]+)?(?P<y1>{_YEAR})\b|"
    rf"(?P<y2>{_YEAR})[-/.]\d{{1,2}}[-/.]\d{{1,2}}\b|"
    rf"\d{{1,2}}[-/.]\d{{1,2}}[-/.](?P<y3>{_YEAR})\b|"
    rf"(?P<y4>{_YEAR})[ \t]+{_MONTH_PAT}\.?(?:[ \t]+\d{{1,2}})?\b|"
    rf"(?P<y5>{_YEAR})(?=[ \t]*(?:[.;,)\]]|$))"
    rf")",
    re.IGNORECASE,
)
_PUB_DATE_CUE = re.compile(
    r"^[-•·* \t]*+"
    r"(?:first[ \t]+published(?:[ \t]+online|[ \t]+in[ \t]+print)?|"
    r"published(?:[ \t]+online|[ \t]+in[ \t]+print|[ \t]+ahead[ \t]+of[ \t]+print)?|"
    r"online[ \t]+first|"
    r"available[ \t]+online|"
    r"version[ \t]+of[ \t]+record(?:[ \t]+online)?|"
    r"date[ \t]+of[ \t]+publication|"
    r"publication[ \t]+date|"
    r"published[ \t]+date|"
    r"date[ \t]+published|"
    r"online[ \t]+publication(?:[ \t]+date)?|"
    r"issue[ \t]+publication(?:[ \t]+date)?|"
    r"epub(?:[ \t]+ahead[ \t]+of[ \t]+print)?)"
    r"(?:[ \t]*[:\-–])?[ \t]*(?:(?:on|since)[ \t]+)?",
    re.IGNORECASE,
)
_PUB_IN_MONTH = re.compile(rf"^in[ \t]+(?={_MONTH_PAT}\b)", re.IGNORECASE)
_VOLUME_YEAR = re.compile(rf"(?<!\d)\d{{1,4}}\s*\((?P<year>{_YEAR})[a-z]?\)")
_VOLUME_BAD_PREFIX = re.compile(
    r"(?i)\b(?:table|figure|fig|section|chapter|part|grant|award|act|bill|law|case|eq|equation|page|pp?|study|experiment|phase|stage|trial|cohort|group|model)\.?$"
)
_JOURNAL_BIBLIO_HINT = re.compile(
    r"(?i)(?:\b(?:vol(?:ume)?|issue|no|pp?|article|journal|proceedings|transactions|review|annals|quarterly|bulletin|issn|doi)\b|(?<!\d)\d++[ \t]*+[–-][ \t]*+\d++|:[ \t]*+\d++)"
)
_PAREN_YEAR_VOL = re.compile(
    rf"\((?P<year>{_YEAR})[a-z]?\)\s*+(?:,\s*+)?(?:vol(?:ume)?\.?\s*+)?\d{{1,4}}(?:\s*+\(\d{{1,4}}\))?\s*+(?::|,)\s*+(?:\d++(?:[ \t]*+[–-][ \t]*+\d++)?|[A-Za-z]?\d{{3,8}})\b",
    re.IGNORECASE,
)
_VOL_ISSUE_CUE = re.compile(
    rf"(?i)\b(?:vol(?:ume)?\.?\s*+\d{{1,4}}|issue\s*+\d{{1,4}}|\d{{1,4}}\s*+\((?!{_YEAR}\b)\d{{1,3}}\))"
)
_MONTH_YEAR_IN_HEADER = re.compile(
    rf"\b{_MONTH_PAT}\.?\s*+(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s*+)?(?P<year>{_YEAR})\b",
    re.IGNORECASE,
)
_YEAR_IN_VOL_HEADER = re.compile(
    rf"(?<![-\u2013\u2014/\d])(?P<year>{_YEAR})(?=\s*(?:[,;:.]|\bpp?\.|\barticle\b|\)|$))(?!\s*[-\u2013\u2014/]\s*\d)",
    re.IGNORECASE,
)
_YEAR_RANGE_PRE = re.compile(r"(?i)(?:[-\u2013\u2014/]|\b(?:from|between|to|through|until))\s*$")
_YEAR_RANGE_POST = re.compile(r"(?i)^\s*(?:[-\u2013\u2014/]|\b(?:to|through|until)\b)\s*\d{4}\b")
_PUB_FINAL_CUE = re.compile(
    r"(?i)^[-•·* \t]*+(?:version[ \t]+of[ \t]+record|issue[ \t]+publication|published[ \t]+in[ \t]+print|date[ \t]+of[ \t]+publication|publication[ \t]+date|published[ \t]+date|date[ \t]+published|published[ \t]*:)"
)
_YEAR_SEMI_VOL = re.compile(
    rf"\b(?P<year>{_YEAR})\s*+;\s*+\d{{1,4}}(?:\s*+\(\d{{1,4}}\))?\s*+:\s*+(?:\d++(?:[ \t]*+[–-][ \t]*+\d++)?|[A-Za-z]?\d{{4,8}})\b"
)
_YEAR_COMMA_VOL_ISSUE = re.compile(
    rf"\b(?P<year>{_YEAR})\s*+,\s*+\d{{1,4}}\s*+(?:\(\d{{1,4}}\)\s*+(?:,|:)|:\s*+)\s*+(?:\d++(?:[ \t]*+[–-][ \t]*+\d++)?|[A-Za-z]?\d{{4,8}})\b"
)
_PAGES_PAREN_YEAR = re.compile(
    rf"(?:\bpp?\.\s*+\d++(?:[ \t]*+[–-][ \t]*+\d++)?|\b\d{{1,4}}\s*+,\s*+\d++[ \t]*+[–-][ \t]*+\d++)\s*+\((?P<year>{_YEAR})\)",
    re.IGNORECASE,
)
_MONTH_YEAR_PAGES = re.compile(
    rf"(?:^|,\s*|\|\s*){_MONTH_PAT}\.?\s*+(?P<year>{_YEAR})\s*+,\s*+(?:\bpp?\.\s*+\d++|\barticle\b)",
    re.IGNORECASE,
)
_JOURNAL_HEADER_TAIL_EXCLUDE = re.compile(
    r"^\s*+(?:,\s*+)?\d{1,4}(?:\s*+\(\d{1,4}\))?\s*+[:;,]\s*+(?:\d|[A-Za-z]\d)"
)
_BYLINE_NON_PERSON_HINT = re.compile(
    r"(?i)(?:\b(?:journal|review|quarterly|proceedings|annals|transactions|bulletin|magazine|vol\.?|pp?\.|issn|doi)\b|(?<!\d)\d++[ \t]*+:[ \t]*+\d++)"
)
_LOWER_WORD = re.compile(r"\b[a-z][a-z'’\-]{3,}\b")
_LOWER_TOKEN = re.compile(r"\b[a-z][a-z'’\-]*\b")
_BODY_SECTION_HEADING = re.compile(
    r"^(?:\d+\.?\s+)?(?:abstract|summary|introduction|background|keywords|references|acknowledg(?:e)?ments)\s*:?$",
    re.IGNORECASE,
)
_COPYRIGHT_MARKER = re.compile(
    rf"(?:\bcopyright\s*(?:©|\(c\))|©|\bcopyright\s+(?=(?:{_YEAR}\b|by\b|the\s+author)))",
    re.IGNORECASE,
)
_STANDALONE_YEAR = re.compile(rf"(?<![\w/\-\u2013\u2014.])(?P<year>{_YEAR})(?![\w/\-\u2013\u2014])")
_PROSE_PREFIX_STOP = AUTHOR_PARTICLES | frozenset({"and", "et", "al"})
_CITE_LEAD_INS = frozenset(
    {
        "see",
        "cf",
        "compare",
        "following",
        "after",
        "before",
        "like",
        "unlike",
        "per",
        "for",
        "as",
        "in",
        "on",
        "by",
        "with",
        "from",
        "according",
        "although",
        "whereas",
        "while",
        "however",
        "moreover",
        "furthermore",
        "also",
    }
)
_NON_BYLINE_LABELS = frozenset(
    {
        "abstract",
        "summary",
        "introduction",
        "background",
        "keywords",
        "contents",
        "references",
        "acknowledgements",
        "acknowledgments",
        "appendix",
        "article",
        "original paper",
        "research article",
        "review article",
        "short communication",
        "editorial",
        "commentary",
        "open access",
    }
)
_BYLINE_SPLIT = re.compile(r"\s*(?:,|;|·|•|\band\b|&)\s*", re.IGNORECASE)
_AFFIL_TAIL_CHARS = "0123456789*†‡§¶"
_AFFIL_TAIL = re.compile(r"[\d*†‡§¶]++$")
_ARTICLE = re.compile(
    r"\b(?:article\s*(?:number|no\.?|id)|art\.?\s*(?:number|no\.?|id)|e-?locator)\s*[:.#]?\s*([A-Za-z]?\d{3,8})\b(?![-/]\d)",
    re.IGNORECASE,
)
_ARTICLE_SHORT = re.compile(
    r"\barticle\s*[:.#]?\s*([A-Za-z]\d{4,8}|\d{5,8})\b(?![-/]\d)",
    re.IGNORECASE,
)
_ELOCATOR = re.compile(r"(?<![A-Za-z0-9./_-])(e\d{5,8})(?![A-Za-z0-9/_-]|\.\d)")
_ELOCATOR_HEADER = re.compile(
    rf"(?:\b\d{{1,4}}\s*\(\d{{1,4}}\)|(?<!\d)(?:{_YEAR})\s*;\s*\d{{1,4}}(?:\s*\(\d{{1,4}}\))?)\s*[:;,]\s*([eE]\d{{4,8}})\b(?![-/]\d|\.\d)"
)
_HEADER_ARTICLE_NUM = re.compile(
    rf"(?:\b\d{{1,4}}\s*\((?:{_YEAR}|\d{{1,4}})\)|(?<!\d)(?:{_YEAR})\s*;\s*\d{{1,4}}(?:\s*\(\d{{1,4}}\))?)\s*(?:,\s*|:\s*|\s+)(\d{{5,8}})\b(?![-/]\d|\.\d)"
)
_VOL_COLON_ARTICLE_NUM = re.compile(
    r"(?<![:\w.\-/])\b\d{1,4}[ \t]*:[ \t]*(\d{5,8})\b(?![-/:\d]|\.\d)"
)
_REFERENCES_HEADING = re.compile(
    r"^(?:\d+\.?\s+)?(?:references|reference\s+list|list\s+of\s+references|bibliography|works\s+cited)\s*:?$",
    re.IGNORECASE,
)
_NON_ARTICLE_TRAP = re.compile(
    r"(?i)\b(?:issn|eissn|isbn|grant|award|project|contract|funding|fellowship|orcid|pmid|pmcid|arxiv|doi|https?://|model|code|room|protocol|postcode|zip|tel|fax|phone)\b"
)
_PAGE_PREFIX_TRAP = re.compile(r"(?i)\b(?:pp?|pages?)\.?\s*$")
_RATIO_PREFIX_TRAP = re.compile(
    r"(?i)\b(?:scale|ratio|odds|dilution|rate|incidence|prevalence|population|cohort|group|study|sample|trial|table|figure|fig|section|part|chapter)\b"
)
_RATIO_SUFFIX_TRAP = re.compile(
    r"(?i)^\s*(?:scale|ratio|odds|dilution|rate|incidence|population|participants|patients|subjects|cases|people|residents|students|samples|km|cm|mm|mg|ml|m)\b"
)
_NARRATIVE_PAGE = re.compile(
    # A joint label ("Smith and Jones") or an et al. label names every
    # author the page check has to look at, not only the last one.
    r"\b([A-Z][A-Za-z'’\-]{1,60}(?:[ \t]++[A-Z][A-Za-z'’\-]{1,60}){0,5}"
    r"(?:[ \t]++(?:and|&)[ \t]++[A-Z][A-Za-z'’\-]{1,60}(?:[ \t]++[A-Z][A-Za-z'’\-]{1,60}){0,3})?"
    r"(?:[ \t]++et[ \t]++al\.?)?)\s++\(\s*+\d{4}[a-z]?,\s*+pp?\.\s*+"
    r"([0-9]+(?:\s*+[–-]\s*+[0-9]+)?|[ivxlc]{1,9}(?:\s*+[–-]\s*+[ivxlc]{1,9})?)\)"
)
_YEAR_TOKEN = re.compile(r"^(?:1[6-9]\d{2}|20\d{2})$")
_BRACKET_WITH_YEAR = re.compile(r"\(((?:[^()\n\d]++|\d(?!\d{3}))*+\d{4}[^()\n]*+)\)")
_PAGE_ITEM = re.compile(
    r"\s*([^,;()\n]+),\s*(\d{4}[a-z]?),\s*pp?\.\s*"
    r"(\d+(?:\s*[–-]\s*\d+)?|[ivxlc]{1,9}(?:\s*[–-]\s*[ivxlc]{1,9})?)\s*"
)
_ET_AL_LABEL = re.compile(r"\s+et\s+al\.?", re.IGNORECASE)
_UNQUOTED = " A page with no extractable text is recorded in pdf-read-gaps.json and is not quoted."


def _fold_author_case(value: str) -> str:
    """Casefold an author token cleanly, removing combining dots from Turkish İ (U+0130)."""
    return value.casefold().replace("i\u0307", "i")


def _normalize_source_authors(source: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of source with ALL-CAPS personal author surnames normalized."""
    org = source.get("organisation") is True
    updated = dict(source)
    author = updated.get("author")
    if isinstance(author, str) and author.strip():
        updated["author"] = normalize_author(author.strip(), organisation=org)
    records = updated.get("authors")
    if isinstance(records, (list, tuple)) and records:
        normalized_records: list[Any] = []
        for record in records:
            if isinstance(record, str):
                normalized_records.append(normalize_author(record.strip(), organisation=org))
            elif isinstance(record, Mapping):
                copied = dict(record)
                if not copied.get("organisation"):
                    family = copied.get("family")
                    given = copied.get("given")
                    if (
                        isinstance(family, str)
                        and family.strip()
                        and isinstance(given, str)
                        and given.strip()
                    ):
                        copied["family"] = normalize_author(family.strip(), surname_only=True)
                normalized_records.append(copied)
            else:
                normalized_records.append(record)
        updated["authors"] = normalized_records
    return updated


@dataclass(frozen=True)
class OpenedPaper:
    text: str
    printed_pages: tuple[str, ...]
    article_number: str | None
    author: str | None
    unquoted: bool
    gaps_name: str = GAPS_NAME
    year: str | None = None
    body_text: str = ""


_EDGE_DIGITS_RE = re.compile(r"\d+")
_EDGE_DASHES_TRANS = str.maketrans("\u2010\u2011\u2012\u2013\u2014\u2212", "------")
_MAX_EDGE_HEADER_CHARS = 200


def _edge_line_skeleton(line: str) -> str:
    cleaned = " ".join(line.translate(_EDGE_DASHES_TRANS).split()).casefold()
    if not cleaned:
        return ""
    return _EDGE_DIGITS_RE.sub("#", cleaned)


def _is_standalone_edge_folio(line: str, printed_set: frozenset[str]) -> bool:
    token = " ".join(line.split()).strip(" -\u2013\u2014[]()|")
    if not token or len(token) > 12:
        return False
    if printed_set:
        return token in printed_set or token.casefold() in printed_set
    return (token.isascii() and token.isdigit()) or parse_roman_page(token) is not None


def _strip_repeated_edge_headers_per_page(
    page_texts: Sequence[str],
    *,
    printed_pages: Sequence[str] = (),
) -> list[str]:
    """Return 1:1 per-page texts with repeated page-edge headers/footers and edge folios stripped."""
    if len(page_texts) < 2:
        return list(page_texts)

    printed_set = frozenset(p.strip() for p in printed_pages if isinstance(p, str) and p.strip())
    page_lines: list[list[str]] = [page.splitlines() for page in page_texts]
    edge_sets: list[set[int]] = []
    folio_pages: set[int] = set()

    for page_idx, lines in enumerate(page_lines):
        edges = select_edge_line_indices(lines)
        edge_sets.append(edges)
        for idx in edges:
            raw = lines[idx].strip()
            if not raw or len(raw) > _MAX_EDGE_HEADER_CHARS:
                continue
            if _is_standalone_edge_folio(raw, printed_set):
                folio_pages.add(page_idx)

    repeated_skeletons, strip_folios = repeated_edge_skeletons_for_pages(
        page_lines,
        edge_sets,
        skeleton_fn=_edge_line_skeleton,
        folio_pages=folio_pages,
        printed_set=printed_set,
        max_edge_chars=_MAX_EDGE_HEADER_CHARS,
    )
    if not repeated_skeletons and not strip_folios:
        return list(page_texts)

    cleaned_pages: list[str] = []
    for lines, edges in zip(page_lines, edge_sets, strict=True):
        kept: list[str] = []
        for idx, ln in enumerate(lines):
            if idx in edges:
                raw = ln.strip()
                if raw and len(raw) <= _MAX_EDGE_HEADER_CHARS:
                    if strip_folios and _is_standalone_edge_folio(raw, printed_set):
                        continue
                    skel = _edge_line_skeleton(raw)
                    if skel in repeated_skeletons:
                        continue
            kept.append(ln)
        cleaned_pages.append("\n".join(kept))
    return cleaned_pages


def strip_repeated_edge_headers(
    page_texts: Sequence[str],
    *,
    printed_pages: Sequence[str] = (),
) -> str:
    """Strip repeated page-edge running headers/footers and edge folios across >= 3 pages.

    Inspects ONLY the top 2 and bottom 2 non-empty lines of each page (never interior body lines).
    An edge line is stripped ONLY when its digit-skeleton repeats on >= 3 distinct pages, or when
    it is a standalone verified printed folio on an edge line and at least 3 pages carry edge folios.
    """
    cleaned_pages = _strip_repeated_edge_headers_per_page(
        page_texts,
        printed_pages=printed_pages,
    )
    return "\n".join(page for page in cleaned_pages if page.strip())


def pdf_magic(body: bytes) -> bool:
    """True when the bytes are a PDF, allowing a short BOM or whitespace prefix."""
    if not body:
        return False
    window = body[:1024].lstrip(b"\xef\xbb\xbf \t\r\n\x0c\x00")
    return window.startswith(b"%PDF-")


def readable_pdf(data: bytes) -> bool:
    """A part is readable when it is a PDF and the file ending is present."""
    if not data or not pdf_magic(data):
        return False
    tail = data[-2048:]
    return b"%%EOF" in tail


def _concatenated(
    data: bytes, *, max_parts: int = MAX_CHOP_PARTS
) -> tuple[list[tuple[int, bytes]], bool]:
    parts: list[tuple[int, bytes]] = []
    start = 0
    search_from = 0
    size = len(data)
    overflowed = False
    while start < size:
        if len(parts) >= max_parts:
            if data[start:].strip():
                overflowed = True
            break
        eof = data.find(b"%%EOF", search_from)
        if eof < 0:
            remainder = data[start:]
            if remainder.strip():
                parts.append((start, remainder))
            break
        end = eof + len(b"%%EOF")
        while end < size and data[end : end + 1] in (b"\n", b"\r", b" ", b"\t", b"\x0c"):
            end += 1
        if end < size:
            after_bom = end + 3 if data.startswith(b"\xef\xbb\xbf", end) else end
            if not data.startswith(b"%PDF-", after_bom):
                search_from = end
                continue
        chunk = data[start:end]
        if chunk.strip():
            parts.append((start, chunk))
        start = end
        search_from = end
    return (parts or [(0, data)]), overflowed


def _load_gaps(path: Path) -> list[dict[str, Any]]:
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return []
    try:
        if path.stat().st_size > MAX_GAPS_FILE_BYTES:
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    gaps = data.get("gaps") if isinstance(data, dict) else None
    if not isinstance(gaps, list):
        return []
    return [item for item in gaps if isinstance(item, dict)]


def load_gaps(folder: Path) -> list[dict[str, Any]]:
    """Gaps already recorded beside a PDF. The citation pass reads this list."""
    return _load_gaps(Path(folder) / GAPS_NAME)


def clear_read_gaps(folder: Path, source_name: str) -> bool:
    """Remove stale non-mask gap entries for ``source_name`` from pdf-read-gaps.json.

    Active byte-mask entries and entries for other PDFs stay untouched, and
    the file is not rewritten when nothing changes.
    """
    target_dir = Path(folder)
    path = target_dir / GAPS_NAME
    if target_dir.is_symlink() or not path.is_file() or path.is_symlink():
        return False
    refuse_repo_write(path)
    with file_lock(path.with_name(f".{GAPS_NAME}.lock")):
        if not path.is_file() or path.is_symlink():
            return False
        existing = _load_gaps(path)
        remaining = [
            item
            for item in existing
            if item.get("source") != source_name or _is_byte_mask_gap(item)
        ]
        if len(remaining) == len(existing):
            return False
        payload = {
            "bytes_leave_machine": False,
            "gaps": remaining,
        }
        replace_text(
            path,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            mkdir=False,
        )
    return True


def record_read_gaps(folder: Path, gaps: list[dict[str, Any]]) -> Path | None:
    """Append missing parts. The later citation pass reads this file."""
    if not gaps:
        return None
    target_dir = Path(folder)
    path = target_dir / GAPS_NAME
    if target_dir.is_symlink() or path.is_symlink():
        raise OSError(f"{path.name} cannot be a symlink.")
    refuse_repo_write(path)
    with file_lock(path.with_name(f".{GAPS_NAME}.lock")):
        target_dir.mkdir(parents=True, exist_ok=True)
        merged: list[dict[str, Any]] = []
        seen: set[tuple[object, ...]] = set()
        for item in [*_load_gaps(path), *gaps]:
            if not isinstance(item, dict):
                continue
            key = _gap_key(item)
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= MAX_TOTAL_GAPS:
                break
        payload = {
            "bytes_leave_machine": False,
            "gaps": merged,
        }
        replace_text(
            path,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            mkdir=True,
        )
    return path


def chop_pdf(path: Path, *, limit: int = PART_LIMIT) -> dict[str, Any]:
    """Split one on-disk PDF into readable parts of at most `limit` bytes.

    A concatenated PDF becomes one file per readable document that fits.
    A single document larger than the limit stays on disk as itself. The
    span past the limit is a gap, not a broken slice. A truncated body is
    only a gap. PDF bytes are not sent off this machine.
    """
    target = Path(path)
    try:
        if target.is_symlink():
            raise OSError(f"{target.name} cannot be a symlink.")
        if target.stat().st_size > MAX_PAGE_IMAGE_PDF_BYTES:
            raise OSError(f"{target.name} exceeds the maximum readable PDF size.")
        data = target.read_bytes()
    except OSError as exc:
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": str(exc),
            "bytes_on_machine": False,
        }
        return {
            "ok": False,
            "bytes_leave_machine": False,
            "parts": [],
            "gaps": [gap],
            "gaps_path": None,
        }
    pieces, overflowed = _concatenated(data, max_parts=MAX_CHOP_PARTS)
    parts: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    single_fit = (
        not overflowed
        and len(pieces) == 1
        and pieces[0] == (0, data)
        and len(data) <= limit
        and readable_pdf(data)
    )
    if single_fit:
        return {
            "ok": True,
            "bytes_leave_machine": False,
            "parts": [{"name": target.name, "path": str(target), "readable": True}],
            "gaps": [],
            "gaps_path": None,
        }
    folder = target.parent / f"{target.stem}-read-parts"
    if folder.is_symlink():
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": f"{folder.name} cannot be a symlink.",
            "bytes_on_machine": target.is_file(),
        }
        return {
            "ok": False,
            "bytes_leave_machine": False,
            "parts": [],
            "gaps": [gap],
            "gaps_path": None,
        }
    index = 0
    for offset, piece in pieces[:MAX_CHOP_PARTS]:
        index += 1
        if readable_pdf(piece) and len(piece) <= limit:
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / f"part-{index}.pdf"
            if dest.is_symlink():
                gaps.append(
                    {
                        "source": target.name,
                        "part": index,
                        "reason": "unreadable",
                        "bytes_on_machine": target.is_file(),
                        "offset": offset,
                        "length": len(piece),
                    }
                )
                continue
            replace_bytes(dest, piece)
            parts.append({"name": dest.name, "path": str(dest), "readable": True})
            continue
        if readable_pdf(piece) and len(piece) > limit:
            gaps.append(
                {
                    "source": target.name,
                    "part": index,
                    "reason": "read past 20MB is not a separate readable PDF",
                    "bytes_on_machine": True,
                    "offset": offset + limit,
                    "length": len(piece) - limit,
                }
            )
            continue
        gaps.append(
            {
                "source": target.name,
                "part": index,
                "reason": "unreadable",
                "bytes_on_machine": target.is_file(),
                "offset": offset,
                "length": len(piece),
            }
        )
    if overflowed:
        overflow_offset = pieces[-1][0] + len(pieces[-1][1]) if pieces else 0
        gaps.append(
            {
                "source": target.name,
                "part": len(pieces) + 1,
                "reason": f"too many PDF parts (over {MAX_CHOP_PARTS})",
                "bytes_on_machine": target.is_file(),
                "offset": overflow_offset,
                "length": max(0, len(data) - overflow_offset),
            }
        )
    gaps_path = record_read_gaps(target.parent, gaps)
    return {
        "ok": True,
        "bytes_leave_machine": False,
        "parts": parts,
        "gaps": gaps,
        "gaps_path": None if gaps_path is None else str(gaps_path),
    }


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _keys(who: str) -> set[str]:
    keys: set[str] = set()
    for part in _AND.split(who.strip()):
        tokens = [token.strip(".,") for token in part.split() if token.strip(".,")]
        if tokens:
            keys.add(tokens[-1].casefold())
    return keys


def _please_body(flat: str) -> str | None:
    """The please-cite citation, stopping before the next sentence."""
    match = _PLEASE.search(flat)
    if match is None:
        return None
    rest = flat[match.end() : match.end() + 220]
    cut = re.search(r"(?<![A-Z])\.\s+", rest)
    if cut:
        rest = rest[: cut.start()]
    return rest


def _year_in(body: str) -> str | None:
    """A parenthetical year. A cut-off PDF string may omit the closing paren."""
    for match in _PAREN_YEAR.finditer(body):
        if match.group(0).endswith(")"):
            return match.group(1)
        if not body[match.end() :].strip():
            return match.group(1)
    return None


def _download_cite(flat: str, start: int) -> bool:
    """True when this year sits in a download or retrieval clause."""
    window = flat[max(0, start - 80) : start]
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if cut >= 0:
        window = window[cut + 2 :]
    return _DOWNLOAD.search(window) is not None


def _has_prose_prefix(prefix: str) -> bool:
    if not prefix.strip():
        return False
    return any(token not in _PROSE_PREFIX_STOP for token in _LOWER_TOKEN.findall(prefix))


def _header_cites(first_page: str) -> list[tuple[set[str], str, bool]]:
    """Author+year header cite lines. Body-text citations are excluded."""
    found: list[tuple[set[str], str, bool]] = []
    prev_line = ""
    for raw_line in first_page.splitlines():
        line = _flat(raw_line)
        if not line:
            prev_line = ""
            continue
        if _BODY_SECTION_HEADING.match(line):
            break
        prev_unfinished = bool(
            prev_line
            and _LOWER_WORD.search(prev_line)
            and not prev_line.endswith((".", "!", "?", ":"))
        )
        for match in _CITE.finditer(line):
            after = (match.group("after") or "").strip()
            tail = line[match.end() :]
            if match.group("close") is None and (after or tail.strip()):
                continue
            if after and after[0].islower():
                continue
            if not after and (
                re.match(r"^\s*[,;:]\s*[a-z]", tail)
                or tail.lstrip().startswith((";", ")"))
                or _JOURNAL_HEADER_TAIL_EXCLUDE.match(tail) is not None
            ):
                continue
            if _download_cite(line, match.start()):
                continue
            prefix = line[: match.start()].strip()
            if _has_prose_prefix(prefix):
                continue
            if not prefix and prev_unfinished:
                continue
            who = match.group("who").strip()
            who_words = who.split()
            if len(who_words) >= 2 and who_words[0].casefold() in _CITE_LEAD_INS:
                continue
            has_initials = match.group("initials") is not None
            found.append((_keys(who), match.group("year"), has_initials))
        prev_line = line
    return found


def _copyright_year(first_page: str) -> str | None:
    """Publication year printed on a standard publisher or author copyright line."""
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    years: list[str] = []
    for index, raw_line in enumerate(lines):
        for match in _COPYRIGHT_MARKER.finditer(raw_line):
            if _download_cite(raw_line, match.start()):
                continue
            tail = raw_line[match.end() :]
            cut = _DOWNLOAD.search(tail)
            if cut:
                tail = tail[: cut.start()]
            clause = re.split(r"\.\s+(?=[A-Z])", tail, maxsplit=1)[0][:160]
            found = [m.group("year") for m in _STANDALONE_YEAR.finditer(clause)]
            if not found:
                found = [m.group("year") for m in _STANDALONE_YEAR.finditer(tail[:160])]
            if not found and index + 1 < len(lines):
                nxt = lines[index + 1]
                if len(nxt) <= 120 and _DOWNLOAD.search(nxt) is None:
                    found = [m.group("year") for m in _STANDALONE_YEAR.finditer(nxt)]
            years.extend(found)
    unique = list(dict.fromkeys(years))
    if len(unique) == 1:
        return unique[0]
    return None


def _strip_access_clauses(raw_line: str) -> list[str]:
    """Split a line into clauses and discard download/access/retrieval clauses."""
    kept: list[str] = []
    for part in re.split(r"[;|•·]|\s+/\s+|(?<=\S)\.\s+(?=[A-Z])", raw_line):
        clause = part.strip()
        if not clause or _ACCESS_WORD.match(clause):
            continue
        cut = _DOWNLOAD.search(clause)
        if cut:
            clause = clause[: cut.start()].strip()
        if clause:
            kept.append(clause)
    return kept


def _is_year_range(seg: str, start: int, end: int) -> bool:
    pre = seg[max(0, start - 20) : start]
    post = seg[end : end + 20]
    return bool(_YEAR_RANGE_PRE.search(pre) or _YEAR_RANGE_POST.match(post))


def _published_date_year(first_page: str) -> str | None:
    """Publication year printed on an explicit publisher publication-date line."""
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    final_years: list[str] = []
    online_years: list[str] = []
    in_body = False
    for index, raw_line in enumerate(lines):
        if _BODY_SECTION_HEADING.match(raw_line):
            in_body = True
            continue
        clauses = _strip_access_clauses(raw_line)
        for clause_idx, clause in enumerate(clauses):
            cue = _PUB_DATE_CUE.match(clause)
            if cue is None:
                continue
            rest = clause[cue.end() :].strip()
            if not rest and clause_idx == len(clauses) - 1 and index + 1 < len(lines):
                nxt_clauses = _strip_access_clauses(lines[index + 1])
                if nxt_clauses:
                    rest = nxt_clauses[0]
            if not rest:
                continue
            in_month = _PUB_IN_MONTH.match(rest)
            if in_month is not None:
                if in_body:
                    continue
                rest = rest[in_month.end() :].strip()
            val = _PUB_DATE_VALUE.match(rest)
            if val is None:
                continue
            if in_body and rest[val.end() :].strip(" .;,)[]"):
                continue
            year = (
                val.group("y1")
                or val.group("y2")
                or val.group("y3")
                or val.group("y4")
                or val.group("y5")
            )
            if year:
                if _PUB_FINAL_CUE.match(clause):
                    final_years.append(year)
                else:
                    online_years.append(year)
    unique_final = list(dict.fromkeys(final_years))
    if len(unique_final) == 1:
        return unique_final[0]
    unique_online = list(dict.fromkeys(online_years))
    if len(unique_online) == 1:
        return unique_online[0]
    return None


def _header_journal_year(first_page: str) -> str | None:
    """Publication year printed in a journal header/citation line, ignoring downloads and traps."""
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    front: list[str] = []
    for line in lines:
        if _BODY_SECTION_HEADING.match(line):
            break
        front.append(line)
    tail_candidates = lines[-2:] if len(front) < len(lines) else []
    years: list[str] = []
    for line, is_tail in [*((ln, False) for ln in front), *((ln, True) for ln in tail_candidates)]:
        clean_clauses = [
            seg for seg in _strip_access_clauses(line) if not _EDITORIAL_NON_PUB.search(seg)
        ]
        if not clean_clauses:
            continue
        joined = "; ".join(clean_clauses)
        if _COPYRIGHT_MARKER.search(joined):
            continue
        for seg in (*clean_clauses, joined) if len(clean_clauses) > 1 else (joined,):
            seg_years: list[str] = []
            for m in _PAREN_YEAR_VOL.finditer(seg):
                seg_years.append(m.group("year"))
            for m in _YEAR_SEMI_VOL.finditer(seg):
                seg_years.append(m.group("year"))
            for m in _YEAR_COMMA_VOL_ISSUE.finditer(seg):
                seg_years.append(m.group("year"))
            for m in _PAGES_PAREN_YEAR.finditer(seg):
                seg_years.append(m.group("year"))
            if not is_tail:
                for m in _MONTH_YEAR_PAGES.finditer(seg):
                    seg_years.append(m.group("year"))
                for m in _VOLUME_YEAR.finditer(seg):
                    before_tokens = seg[: m.start()].split()
                    prev = before_tokens[-1] if before_tokens else ""
                    if _VOLUME_BAD_PREFIX.match(prev):
                        continue
                    if not _LOWER_WORD.search(seg) or _JOURNAL_BIBLIO_HINT.search(seg):
                        seg_years.append(m.group("year"))
                if _VOL_ISSUE_CUE.search(seg):
                    month_hits = [m.group("year") for m in _MONTH_YEAR_IN_HEADER.finditer(seg)]
                    if month_hits:
                        seg_years.extend(month_hits)
                    else:
                        for m in _YEAR_IN_VOL_HEADER.finditer(seg):
                            local_pre = seg[max(0, m.start() - 24) : m.start()]
                            if _NON_ARTICLE_TRAP.search(local_pre) or _is_year_range(
                                seg, m.start("year"), m.end("year")
                            ):
                                continue
                            seg_years.append(m.group("year"))
            years.extend(seg_years)
    unique = list(dict.fromkeys(years))
    if len(unique) == 1:
        return unique[0]
    return None


def _one_year(cites: list[tuple[set[str], str, bool]], surnames: set[str]) -> str | None:
    if not surnames:
        return None
    years = list(dict.fromkeys(year for keys, year, _explicit in cites if keys & surnames))
    if len(years) == 1:
        return years[0]
    return None


def _byline_keys(text: str) -> set[str]:
    keys: set[str] = set()
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip().strip(".")
        if not line or _PLEASE.search(line):
            continue
        if _BODY_SECTION_HEADING.match(line):
            break
        if line.casefold() in _NON_BYLINE_LABELS or _BYLINE_NON_PERSON_HINT.search(line):
            continue
        surname_first = _SURNAME_FIRST.match(line)
        if surname_first is not None:
            keys.add(surname_first.group(1).split()[-1].casefold())
            continue
        single = line.rstrip(_AFFIL_TAIL_CHARS).strip()
        if (
            single
            and single.casefold() not in _NON_BYLINE_LABELS
            and _YEAR_BYLINE.match(single) is not None
        ):
            keys.add(single.split()[-1].casefold())
            continue
        parts = [part.strip() for part in _BYLINE_SPLIT.split(line) if part.strip()]
        if len(parts) >= 2:
            cleaned = [part.rstrip(_AFFIL_TAIL_CHARS).strip() for part in parts]
            if all(part and _YEAR_BYLINE.match(part) is not None for part in cleaned):
                for part in cleaned:
                    if part.casefold() not in _NON_BYLINE_LABELS:
                        keys.add(part.split()[-1].casefold())
    return keys


def _please_surnames(body: str) -> set[str]:
    match = _PLEASE_AUTHOR.match(body.strip())
    if match is None:
        return set()
    return {match.group(1).casefold()}


def _is_publisher_cover_sheet(page_text: str) -> bool:
    """True when a page is a publisher/repository download cover sheet (e.g. JSTOR, IOP)."""
    if not isinstance(page_text, str) or not page_text.strip():
        return False
    has_body_section = any(
        _BODY_SECTION_HEADING.match(ln.strip()) for ln in page_text.splitlines() if ln.strip()
    )
    if has_body_section:
        return False
    return (
        _PUBLISHER_COVER_STRONG_CUE.search(page_text) is not None
        or _PUBLISHER_COVER_SOFT_CUE.search(page_text) is not None
    )


def _to_cite_year(first_page: str) -> str | None:
    """Publication year printed on a publisher 'To cite this article:' line."""
    lines = [ln.strip() for ln in first_page.splitlines() if ln.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    for index, line in enumerate(lines):
        match = _TO_CITE_ARTICLE.search(line)
        if match is None:
            continue
        rest = line[match.end() :].strip()
        if (
            index + 1 < len(lines)
            and not _COVER_BOILERPLATE_START.match(lines[index + 1])
            and not _BODY_SECTION_HEADING.match(lines[index + 1])
        ):
            rest = f"{rest} {lines[index + 1]}".strip()
        rest = rest[:240]
        cut = _DOWNLOAD.search(rest)
        if cut:
            rest = rest[: cut.start()]
        paren = _year_in(rest)
        if paren:
            return paren
        years = [
            ym.group("year")
            for ym in _STANDALONE_YEAR.finditer(rest)
            if not _is_year_range(rest, ym.start("year"), ym.end("year"))
            and not _NON_ARTICLE_TRAP.search(rest[max(0, ym.start("year") - 24) : ym.start("year")])
        ]
        unique = list(dict.fromkeys(years))
        if len(unique) == 1:
            return unique[0]
    return None


def publication_year(first_page: str) -> str | None:
    """Year on this file's own cite or copyright line.

    A please-cite line supplies the year when it prints one. Otherwise a
    standard publisher or author copyright line, the article author's own
    author+year header cite on the first page, or the year printed beside
    the volume in the page title or header supplies it. A download date, a
    file timestamp, and a year that belongs only to a cited work are left
    off. No year is invented when the page prints none.
    """
    if not isinstance(first_page, str) or not first_page.strip():
        return None
    flat = _flat(first_page)
    body = _please_body(flat)
    if body is not None:
        year = _year_in(body)
        if year:
            return year
        return _one_year(_header_cites(first_page), _please_surnames(body))
    to_cite_year = _to_cite_year(first_page)
    if to_cite_year:
        return to_cite_year
    copyright_year = _copyright_year(first_page)
    if copyright_year:
        return copyright_year
    published_year = _published_date_year(first_page)
    if published_year:
        return published_year
    cites = _header_cites(first_page)
    bylines = _byline_keys(first_page)
    if bylines:
        matched = [item for item in cites if item[0] & bylines]
        if matched:
            cites = matched
        else:
            cites = [item for item in cites if item[2]]
    years = list(dict.fromkeys(year for _names, year, _explicit in cites))
    if len(years) == 1:
        return years[0]
    if len(years) > 1:
        return _one_year(cites, bylines)
    return _header_journal_year(first_page)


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


def _unescape(raw: bytes) -> str:
    inner = raw[1:-1]
    text = bytearray()
    index = 0
    while index < len(inner):
        byte = inner[index]
        if byte == 0x5C and index + 1 < len(inner):
            nxt = inner[index + 1]
            mapping = {ord("n"): ord("\n"), ord("r"): ord("\r"), ord("t"): ord("\t")}
            text.append(mapping.get(nxt, nxt))
            index += 2
            continue
        text.append(byte)
        index += 1
    return text.decode("latin-1", errors="ignore")


_OBJ_HEADER = re.compile(rb"(\d{1,9})\s+0\s+obj\b")


def _objects(data: bytes) -> dict[int, bytes]:
    found: dict[int, bytes] = {}
    pos = 0
    size = len(data)
    while pos < size and len(found) < MAX_PDF_OBJECTS:
        match = _OBJ_HEADER.search(data, pos)
        if match is None:
            break
        body_start = match.end()
        end_pos = data.find(b"endobj", body_start)
        if end_pos == -1:
            break
        found[int(match.group(1))] = data[body_start:end_pos]
        pos = end_pos + len(b"endobj")
    return found


def _streams(body: bytes, *, budget: list[int] | None = None) -> list[bytes]:
    chunks: list[bytes] = []
    pos = 0
    size = len(body)
    while pos < size and len(chunks) < MAX_PDF_STREAMS:
        remaining = budget[0] if budget is not None else MAX_DOC_STREAM_BYTES
        if remaining <= 0:
            break
        start_kw = body.find(b"stream", pos)
        if start_kw == -1:
            break
        after = start_kw + len(b"stream")
        if after < size and body[after : after + 2] == b"\r\n":
            raw_start = after + 2
        elif after < size and body[after : after + 1] in (b"\n", b"\r"):
            raw_start = after + 1
        else:
            pos = after
            continue
        end_pos = body.find(b"endstream", raw_start)
        if end_pos == -1:
            break
        raw = body[raw_start:end_pos].rstrip(b"\r\n")
        header = body[max(0, start_kw - 200) : start_kw]
        if b"FlateDecode" in header:
            cap = min(MAX_STREAM_BYTES, remaining)
            try:
                decompressor = zlib.decompressobj()
                raw = decompressor.decompress(raw, cap)
            except zlib.error:
                raw = raw[:cap]
            if budget is not None:
                budget[0] = max(0, budget[0] - len(raw))
        chunks.append(raw)
        pos = end_pos + len(b"endstream")
    return chunks


def _paren_text(blob: bytes) -> str:
    pieces: list[str] = []
    idx = 0
    size = len(blob)
    while idx < size:
        open_pos = blob.find(b"(", idx)
        if open_pos == -1:
            break
        cursor = open_pos + 1
        closed = False
        while cursor < size:
            byte = blob[cursor]
            if byte == 0x5C:  # backslash escape
                cursor += 2
                continue
            if byte == 0x29:  # ')'
                piece = _unescape(blob[open_pos : cursor + 1])
                if piece.strip():
                    pieces.append(piece)
                idx = cursor + 1
                closed = True
                break
            cursor += 1
        if not closed:
            break
    return "\n".join(pieces)


_LIGATURE_AND_CONTROL_TABLE = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\ufb05": "st",
        "\ufb06": "st",
        "\u00a0": " ",
        **PDF_TYPOGRAPHIC_NORMALIZE_MAP,
        "\x02": None,
        "\u00ad": None,
        "\ufeff": None,
        "\ufffe": None,
    }
)
_SPACING_DIACRITIC = re.compile(
    r"(?P<mark>[\u0060\u00a8\u00b4\u00b8\u02c6\u02c7\u02da\u02dc])(?P<base>[A-Za-z])"
)
_SPACING_TO_COMBINING = {
    "\u0060": "\u0300",
    "\u00a8": "\u0308",
    "\u00b4": "\u0301",
    "\u00b8": "\u0327",
    "\u02c6": "\u0302",
    "\u02c7": "\u030c",
    "\u02da": "\u030a",
    "\u02dc": "\u0303",
}


def _combine_spacing_diacritic(match: re.Match[str]) -> str:
    combining = _SPACING_TO_COMBINING[match.group("mark")]
    composed = unicodedata.normalize("NFC", match.group("base") + combining)
    return composed if len(composed) == 1 else match.group(0)


def _normalize_page_text(text: str) -> str:
    """Normalize extracted PDF page text without corrupting punctuation or quote checks."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = cleaned.translate(_LIGATURE_AND_CONTROL_TABLE)
    if any(mark in cleaned for mark in _SPACING_TO_COMBINING):
        cleaned = _SPACING_DIACRITIC.sub(_combine_spacing_diacritic, cleaned)
    return unicodedata.normalize("NFC", cleaned)


def _stacked_text_object_lines(page: Any, textpage: Any) -> list[str] | None:
    """Recover line breaks when separate text objects overprint on the same baseline."""
    objs = list(
        itertools.islice(
            page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT], textpage=textpage),
            257,
        )
    )
    if len(objs) < 2 or len(objs) > 256:
        return None
    bounds = [obj.get_bounds() for obj in objs]
    stacked = False
    for prev, curr in zip(bounds, bounds[1:], strict=False):
        same_baseline = abs(curr[1] - prev[1]) < 3.0 and abs(curr[3] - prev[3]) < 3.0
        restarts_left = curr[0] < prev[2] - 1.0 and curr[0] <= prev[0] + 4.0
        if same_baseline and restarts_left:
            stacked = True
            break
    if not stacked:
        return None
    lines: list[str] = []
    for obj in objs:
        try:
            piece = obj.extract().strip()
        except pdfium.PdfiumError:
            continue
        if piece:
            lines.append(piece)
    return lines or None


def _extract_page_text_pypdfium2(
    page: Any, textpage: Any, *, max_chars: int = MAX_DOC_TEXT_CHARS
) -> str:
    char_count = textpage.count_chars()
    if char_count <= 0:
        return ""
    if char_count > max_chars:
        return textpage.get_text_range(0, max_chars)
    raw = textpage.get_text_bounded()
    if not raw and char_count > 0:
        raw = textpage.get_text_range()
    if raw and "\n" not in raw and "\r" not in raw:
        stacked_lines = _stacked_text_object_lines(page, textpage)
        if stacked_lines is not None:
            return "\n".join(stacked_lines)
    elif raw:
        two_col = extract_two_column_page_text(page, textpage, pdfium)
        if two_col is not None:
            return two_col
    return raw


def _extract_pages_pypdfium2(data: bytes) -> list[str] | None:
    """Extract per-page text via pypdfium2, respecting page and character caps.

    Returns ``None`` when pypdfium2 cannot open ``data`` (e.g. minimal synthetic
    PDFs without an xref table), or ``[""]`` when a password-locked PDF cannot
    be decrypted so raw ciphertext is never passed to the fallback stream parser.
    """
    if not data or not pdf_magic(data):
        return None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            if "password" in str(exc).casefold():
                return [""]
            return None
        pages: list[str] = []
        total_chars = 0
        try:
            page_count = min(len(doc), MAX_PDF_PAGES)
            for index in range(page_count):
                if total_chars >= MAX_DOC_TEXT_CHARS:
                    pages.append("")
                    continue
                try:
                    page = doc[index]
                except pdfium.PdfiumError:
                    pages.append("")
                    continue
                remaining_chars = MAX_DOC_TEXT_CHARS - total_chars
                try:
                    textpage = page.get_textpage()
                    try:
                        raw = _extract_page_text_pypdfium2(
                            page, textpage, max_chars=remaining_chars
                        )
                    finally:
                        textpage.close()
                except pdfium.PdfiumError:
                    raw = ""
                finally:
                    page.close()
                page_text = _normalize_page_text(raw)
                if len(page_text) > remaining_chars:
                    page_text = page_text[:remaining_chars]
                total_chars += len(page_text)
                pages.append(page_text)
        except pdfium.PdfiumError:
            return None
        finally:
            doc.close()
        return pages


def _looks_like_text_fallback(data: bytes, fallback_pages: list[str]) -> bool:
    """True when fallback text came from unencrypted text streams, not binary noise."""
    if not any(page.strip() for page in fallback_pages):
        return False
    if has_pdf_encrypt_name(data):
        return False
    joined = "\n".join(fallback_pages)
    visible = [ch for ch in joined if not ch.isspace()]
    if not visible:
        return False
    printable = sum(1 for ch in visible if ch.isprintable())
    if printable / len(visible) < 0.9:
        return False
    return b"BT" in data and (b"Tj" in data or b"TJ" in data)


def _page_texts_fallback(data: bytes) -> list[str]:
    objects = _objects(data)
    budget = [MAX_DOC_STREAM_BYTES]
    content_text_cache: dict[int, str] = {}
    matched_pages: list[tuple[int, bytes]] = []
    for number, body in objects.items():
        if re.search(rb"/Type\s*/Page(?!s)\b", body):
            matched_pages.append((number, body))
    if matched_pages:
        matched_pages.sort(key=lambda pair: pair[0])
        matched_pages = matched_pages[:MAX_PDF_PAGES]
        pages: list[str] = []
        total_chars = 0
        for _number, body in matched_pages:
            if total_chars >= MAX_DOC_TEXT_CHARS:
                pages.append("")
                continue
            contents = re.findall(rb"/Contents\s+(\d+)\s+0\s+R", body)
            page_chunks: list[str] = []
            page_chars = 0
            for content_id in contents:
                cid = int(content_id)
                cached = content_text_cache.get(cid)
                if cached is None:
                    content = objects.get(cid)
                    if content is None:
                        continue
                    streams = _streams(content, budget=budget)
                    blob = b"\n".join(streams) if streams else content
                    cached = _paren_text(blob)
                    content_text_cache[cid] = cached
                if cached:
                    page_chunks.append(cached)
                    page_chars += len(cached)
                    if page_chars + total_chars >= MAX_DOC_TEXT_CHARS:
                        break
            if not page_chunks and not contents:
                streams = _streams(body, budget=budget)
                blobs = streams or [body]
                for blob in blobs:
                    chunk = _paren_text(blob)
                    if chunk:
                        page_chunks.append(chunk)
            page_text = _normalize_page_text("\n".join(page_chunks))
            remaining_chars = MAX_DOC_TEXT_CHARS - total_chars
            if len(page_text) > remaining_chars:
                page_text = page_text[:remaining_chars]
            total_chars += len(page_text)
            pages.append(page_text)
        return pages
    streams = _streams(data, budget=budget)
    blob = b"\n".join(streams) if streams else data
    return [_normalize_page_text(_paren_text(blob))[:MAX_DOC_TEXT_CHARS]]


def extract_pdf_pages(data: bytes) -> list[str]:
    """Extract normalized per-page text from PDF bytes with bounded fallback."""
    if not data or not pdf_magic(data):
        return [""]
    pages = _extract_pages_pypdfium2(data)
    if pages is not None:
        if any(page.strip() for page in pages):
            return pages
        if has_pdf_encrypt_name(data):
            return [""]
        fallback = _page_texts_fallback(data)
        if _looks_like_text_fallback(data, fallback):
            return fallback
        return pages or [""]
    if has_pdf_encrypt_name(data):
        return [""]
    fallback = _page_texts_fallback(data)
    if _looks_like_text_fallback(data, fallback):
        return fallback
    return [""] * max(1, len(fallback))


def _mask_gaps(data: bytes, gaps: list[dict[str, Any]]) -> bytes:
    if not gaps:
        return data
    masked = bytearray(data)
    for gap in gaps:
        offset = gap.get("offset")
        length = gap.get("length")
        if not isinstance(offset, int) or not isinstance(length, int) or length <= 0:
            continue
        end = min(len(masked), offset + length)
        if offset < 0 or offset >= end:
            continue
        masked[offset:end] = b" " * (end - offset)
    return bytes(masked)


_MAX_EDGE_LINE_CHARS = 512
_PAGE_OF = re.compile(r"^\s*+page\s++([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$", re.IGNORECASE)
_BARE_PAGE_OF = re.compile(r"^\s*+([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$", re.IGNORECASE)
_EDGE_PAGE_OF = re.compile(
    r"(?:^|\s{2,}+|\t|\s*+[|·•—–-]\s*+)(?:page\s++)?([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$",
    re.IGNORECASE,
)
_EDGE_LEADING_PAGE_OF = re.compile(
    r"^\s*+(?:page\s++)?([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})(?:\s{2,}+|\t|\s*+[|·•—–-]\s*+)\S",
    re.IGNORECASE,
)
_EDGE_EXPLICIT_PAGE_OF = re.compile(
    r"\bpage\s++([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$",
    re.IGNORECASE,
)
_EDGE_INLINE_EXPLICIT_PAGE_OF = re.compile(
    r"\bpage[ \t]*+([1-9]\d{0,3})[ \t]*+of[ \t]*+([1-9]\d{0,3})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ALL_N_OF_M = re.compile(
    r"(?<!\d)(?P<page>[1-9]\d{0,3})[ \t]++of[ \t]++(?P<total>[1-9]\d{0,3})(?!\d)",
    re.IGNORECASE,
)
_EDGE_INSTITUTIONAL_PAGE = re.compile(
    r"^page[ \t]++(?P<folio>[1-9]\d{0,3}|[ivxlc]{1,9})(?=$|[ \t]|[|·•—–])(?P<rest>.*)$",
    re.IGNORECASE,
)
_PAGE_HEADER_STRONG_DELIM = re.compile(r"^(?:[ \t]{2,}+|\t|[ \t]*+[|·•—–][ \t]*+)")
_PAGE_HEADER_REPORT_ID = re.compile(r"^[A-Z]{2,12}(?:-[A-Z0-9]{1,16}){1,4}$")
_PAGE_HEADER_ABBREV_DOT = re.compile(
    r"(?:\b(?:[A-Z]|al|Inc|Ltd|Co|Dept|Corp|Gov|No|Vol|Ed|Rev)\.$)"
)
_PAGE_HEADER_MINOR_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "of",
        "on",
        "or",
        "per",
        "the",
        "to",
        "with",
    }
)
_PAGE_RANGE_CUE = re.compile(r"(?<!\d)([1-9]\d{0,4})[ \t]*+[–—-][ \t]*+([1-9]\d{0,4})(?!\d)")
_EDGE_RUNNING_PAGE_OF = re.compile(
    r"^(?P<prefix>[^\n]{1,480}?)\s++([1-9]\d{0,3})\s++of\s++([1-9]\d{0,3})\s*+$",
    re.IGNORECASE,
)
_STANDALONE_SLASH_PAGE_OF = re.compile(
    r"^[ \t]*+(?:page[ \t]++)?([1-9]\d{0,3})[ \t]*+/[ \t]*+([1-9]\d{0,3})[ \t]*+$",
    re.IGNORECASE,
)
_EDGE_SLASH_PAGE_OF = re.compile(r"(?<![\w/])([1-9]\d{0,3})[ \t]*+/[ \t]*+([1-9]\d{0,3})[ \t]*+$")
_EDGE_LEADING_SLASH_PAGE_OF = re.compile(
    r"^[ \t]*+(?:page[ \t]++)?([1-9]\d{0,3})[ \t]*+/[ \t]*+([1-9]\d{0,3})"
    r"(?:[ \t]{2,}+|\t|[ \t]*+[|·•—–-][ \t]*+)\S",
    re.IGNORECASE,
)
_PUBLISHER_BANNER_CUE = re.compile(
    r"(?:doi\.org|\bdoi\b|\b10\.\d{4,9}/|https?://|\||\bpage\b)",
    re.IGNORECASE,
)
_EDGE_ACM_LEADING = re.compile(r"^([1-9]\d{0,3}):([1-9]\d{0,3})[ \t]++[A-Z]")
_ACM_FOLIO_TOKEN = re.compile(r"([1-9]\d{0,3}):([1-9]\d{0,3})")
_MARGIN_LINE_NUM = re.compile(r"^\d{1,4}\t+\S")
_EDGE_PAGE_LABEL = re.compile(
    r"^(?:page\s+|p\.\s*|[-–—]\s*)([1-9]\d{0,3}|[ivxlc]{1,9})(?:\s*[-–—])?$",
    re.IGNORECASE,
)
_EDGE_BRACKET_FOLIO = re.compile(r"^\[\s*+([1-9]\d{0,3})\s*+\]$")
_EDGE_LEADING_DELIM = re.compile(r"^([1-9]\d{0,3})(?:\s{2,}+|\t|\s*+[|·•—–]\s*+)\S")
_EDGE_TRAILING_DELIM = re.compile(
    r"(?P<before>\S[^\n]{0,200}?)(?P<delim>\s{2,}+|\t|\s*+[|·•—–]\s*+)(?P<num>[1-9]\d{0,3})$"
)
_EDGE_LEADING_SPACE = re.compile(r"^([1-9]\d{0,3}) ([A-Z](?:\.|[A-Za-z'’\-]+))")
_EDGE_TRAILING_SPACE = re.compile(
    r"(?<![A-Za-z'’.\-])(?P<prev>[A-Za-z][A-Za-z'’.\-]{0,80})\s++(?P<num>[1-9]\d{0,3})$"
)
_TRAILING_DIGIT_PREV = re.compile(r"^(?:\d{1,4}|\(\d{4}\)|\d{1,4}\(\d{1,3}\))$")
_TABLE_ROW_HEAD_STOP = frozenset({"table", "figure", "fig", "chart", "box", "exhibit"})
_MONTH_WORDS = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    }
)
_NON_FOLIO_BEFORE = _MONTH_WORDS | frozenset(
    {
        "vol",
        "volume",
        "no",
        "nr",
        "issue",
        "table",
        "fig",
        "figure",
        "section",
        "chapter",
        "part",
        "paper",
        "article",
        "study",
        "case",
        "model",
        "group",
        "stage",
        "step",
        "phase",
        "level",
        "type",
        "tier",
        "grade",
        "item",
        "test",
        "run",
        "version",
        "v",
        "eq",
        "equation",
        "appendix",
        "note",
        "box",
        "panel",
        "exhibit",
        "chart",
        "map",
        "graph",
        "copyright",
        "©",
        "issn",
        "isbn",
        "doi",
        "pp",
        "p",
    }
)
_NON_FOLIO_AFTER = _MONTH_WORDS | frozenset(
    {
        "introduction",
        "abstract",
        "background",
        "methods",
        "methodology",
        "results",
        "discussion",
        "conclusion",
        "conclusions",
        "references",
        "acknowledgements",
        "acknowledgments",
        "appendix",
        "summary",
        "overview",
        "table",
        "figure",
        "fig",
        "section",
        "chapter",
        "part",
    }
)


_ACM_NON_FOLIO_BEFORE = _MONTH_WORDS | frozenset(
    {
        "at",
        "time",
        "utc",
        "gmt",
        "am",
        "pm",
        "ratio",
        "scale",
        "odds",
        "clock",
        "chapter",
        "section",
        "doi",
        "issn",
        "isbn",
        "copyright",
        "©",
    }
)


def _valid_page_of(page_str: str, total_str: str) -> str | None:
    page_num = int(page_str)
    total_num = int(total_str)
    if 1 <= page_num <= total_num and total_num >= 2:
        return str(page_num)
    return None


def _valid_slash_page_of(
    page_str: str,
    total_str: str,
    *,
    total_pages: int | None,
    expected_page: int | None = None,
) -> str | None:
    """Validate 'N / M' or 'N/M' strictly against the PDF's exact page count."""
    if total_pages is None or total_pages < 2:
        return None
    page_num = int(page_str)
    total_num = int(total_str)
    if total_num != total_pages or not (1 <= page_num <= total_num):
        return None
    if expected_page is not None and page_num != expected_page:
        return None
    return str(page_num)


def _valid_acm_folio(
    article_str: str,
    page_str: str,
    *,
    total_pages: int | None,
) -> str | None:
    """Validate an ACM '<article>:<page>' folio, rejecting year:page cites and out-of-range pages."""
    if _YEAR_TOKEN.fullmatch(article_str):
        return None
    page_num = int(page_str)
    if page_num < 1:
        return None
    if total_pages is not None and page_num > total_pages:
        return None
    return str(page_num)


_SLASH_CONTEXT_BLOCK = frozenset(
    {
        "ratio",
        "scale",
        "odds",
        "published",
        "accepted",
        "received",
        "revised",
        "updated",
        "dated",
        "submitted",
    }
)
_SLASH_NON_FOLIO_BEFORE = _NON_FOLIO_BEFORE | _SLASH_CONTEXT_BLOCK
_SLASH_SEGMENT_SEP = re.compile(r"[|—–•·;\t]")


def _slash_prefix_allowed(prefix: str) -> bool:
    stripped = prefix.strip()
    if not stripped:
        return True
    trailing_segment = _SLASH_SEGMENT_SEP.split(stripped)[-1].strip()
    if not trailing_segment:
        return True
    tokens = trailing_segment.split()
    prev = tokens[-1].rstrip(".,:;)").casefold()
    if not prev or prev in {"page", "p"}:
        return True
    if prev in _SLASH_NON_FOLIO_BEFORE or prev.endswith(("©", "(c)")):
        return False
    recent = [tok.rstrip(".,:;)").casefold() for tok in tokens[-3:]]
    return not any(tok in _SLASH_CONTEXT_BLOCK for tok in recent)


def _extract_inline_page_of(
    prefix: str,
    *,
    total_pages: int | None,
    page_idx: int | None = None,
) -> str | None:
    """Return N from an explicit 'Page N of M' cue inside a merged or squeezed edge header."""
    if total_pages is None or total_pages < 2:
        return None
    hits: list[int] = []
    for match in _EDGE_INLINE_EXPLICIT_PAGE_OF.finditer(prefix):
        page_num = int(match.group(1))
        total_num = int(match.group(2))
        if total_num != total_pages or not (1 <= page_num <= total_num):
            continue
        before = prefix[: match.start()].rstrip()
        if match.group(0)[0] == "p" and before:
            prev_tok = before.split()[-1].rstrip(",.;:")
            if prev_tok and prev_tok[0].islower() and prev_tok.casefold() != "al":
                continue
        hits.append(page_num)
    if not hits:
        return None
    if page_idx is not None and (page_idx + 1) in hits:
        return str(page_idx + 1)
    return str(hits[0])


def _extract_multi_page_of(
    line: str,
    *,
    total_pages: int | None,
    page_idx: int | None = None,
) -> str | None:
    """When an edge line has multiple 'N of M' spans, prefer the one with M == total_pages."""
    if total_pages is None or total_pages < 2:
        return None
    matches = list(_ALL_N_OF_M.finditer(line))
    if len(matches) < 2:
        return None
    exact_hits: list[int] = []
    for match in matches:
        page_num = int(match.group("page"))
        total_num = int(match.group("total"))
        if total_num != total_pages or not (1 <= page_num <= total_num):
            continue
        before = line[: match.start()]
        before_stripped = before.rstrip()
        is_explicit_page = False
        if before_stripped:
            prev_tok_raw = before_stripped.split()[-1]
            prev = prev_tok_raw.rstrip(",.;:)")
            prev_clean = prev.casefold()
            if prev_clean == "page":
                is_explicit_page = True
                before_page = before_stripped[: len(before_stripped) - len(prev_tok_raw)].rstrip()
                if prev_tok_raw[0] == "p" and before_page:
                    prior = before_page.split()[-1].rstrip(",.;:")
                    if prior and prior[0].islower() and prior.casefold() != "al":
                        continue
            elif not (
                before.endswith(("  ", "\t"))
                or before_stripped[-1] in "|·•—–-"
                or (
                    prev
                    and prev_clean not in _NON_FOLIO_BEFORE
                    and not prev_clean.endswith(("©", "(c)"))
                    and (prev[-1].isdigit() or prev[0].isupper() or prev_clean == "al")
                )
            ):
                continue
        after = line[match.end() :].lstrip()
        if after and after[0].islower() and not is_explicit_page:
            continue
        exact_hits.append(page_num)
    if not exact_hits:
        return None
    if page_idx is not None and (page_idx + 1) in exact_hits:
        return str(page_idx + 1)
    return str(exact_hits[0])


def _extract_institutional_page_header(line: str) -> tuple[str, bool] | None:
    """Extract folio from leading edge 'Page <N> ...' or 'Page <roman> ...' headers.

    Returns ``(folio, is_strong)`` where ``is_strong`` is True for standalone labels,
    delimiter-separated headers, report-code headers (e.g. ``GAO-24-106185``), or
    title-case running heads, and False for weaker candidates requiring sequential
    confirmation across pages. Ordinary prose sentences are rejected.
    """
    if len(line) > _MAX_EDGE_LINE_CHARS:
        return None
    match = _EDGE_INSTITUTIONAL_PAGE.match(line)
    if match is None:
        return None
    folio = match.group("folio")
    if not folio.isdigit():
        if not folio.islower() or parse_roman_page(folio) is None:
            return None
    rest = match.group("rest")
    rest_stripped = rest.strip()
    if not rest_stripped:
        return folio, True
    if re.match(r"^of\b", rest_stripped, re.IGNORECASE):
        return None
    has_strong_delim = _PAGE_HEADER_STRONG_DELIM.match(rest) is not None
    tail = rest_stripped.lstrip("|·•—–").strip()
    if not tail:
        return folio, True
    if tail[0] in ",:;":
        return None
    words = tail.split()
    first_word = words[0]
    if not first_word or first_word[0].islower():
        return None
    if tail.endswith((".", "!", "?")) and _PAGE_HEADER_ABBREV_DOT.search(tail) is None:
        return None
    first_clean = first_word.strip("()[].,")
    is_report_id = bool(
        _PAGE_HEADER_REPORT_ID.fullmatch(first_clean)
        or (
            first_clean.isupper()
            and len(first_clean) >= 2
            and any(ch.isalpha() for ch in first_clean)
        )
    )
    if has_strong_delim or is_report_id:
        return folio, True
    content_words = [
        cleaned
        for word in words
        if (cleaned := word.strip("()[].,;:"))
        and cleaned.casefold() not in _PAGE_HEADER_MINOR_WORDS
    ]
    if content_words and all(w[0].isupper() or w[0].isdigit() for w in content_words):
        return folio, True
    return folio, False


def _page_range_starts_with(text: str, start_num: int) -> bool:
    """True when ``text`` contains a bibliographic page-range cue starting at ``start_num``."""
    if start_num < 1 or not text:
        return False
    for match in _PAGE_RANGE_CUE.finditer(text[:4096]):
        lo = int(match.group(1))
        hi = int(match.group(2))
        if lo == start_num and lo < hi and (hi - lo) <= 2000:
            return True
    return False


def _extract_page_of(
    line: str,
    *,
    is_edge: bool,
    total_pages: int | None = None,
    page_idx: int | None = None,
) -> str | None:
    """Return N from a valid 'N of M', 'Page N of M', or exact-total 'N / M' folio indicator."""
    explicit_standalone = _PAGE_OF.match(line)
    if explicit_standalone is not None:
        return _valid_page_of(explicit_standalone.group(1), explicit_standalone.group(2))
    if len(line) > _MAX_EDGE_LINE_CHARS:
        if is_edge:
            prefix = line[:_MAX_EDGE_LINE_CHARS]
            inline_hit = _extract_inline_page_of(
                prefix,
                total_pages=total_pages,
                page_idx=page_idx,
            )
            if inline_hit is not None:
                return inline_hit
            return _extract_multi_page_of(
                prefix,
                total_pages=total_pages,
                page_idx=page_idx,
            )
        return None
    if not is_edge:
        if total_pages is not None and total_pages >= 2 and page_idx is not None:
            expected_page = page_idx + 1
            standalone_slash = _STANDALONE_SLASH_PAGE_OF.match(line)
            if standalone_slash is not None:
                return _valid_slash_page_of(
                    standalone_slash.group(1),
                    standalone_slash.group(2),
                    total_pages=total_pages,
                    expected_page=expected_page,
                )
            if _PUBLISHER_BANNER_CUE.search(line):
                banner_slash = _EDGE_SLASH_PAGE_OF.search(line)
                if banner_slash is not None and _slash_prefix_allowed(line[: banner_slash.start()]):
                    return _valid_slash_page_of(
                        banner_slash.group(1),
                        banner_slash.group(2),
                        total_pages=total_pages,
                        expected_page=expected_page,
                    )
        return None
    bare = _BARE_PAGE_OF.match(line)
    if bare is not None:
        return _valid_page_of(bare.group(1), bare.group(2))
    multi_exact = _extract_multi_page_of(line, total_pages=total_pages, page_idx=page_idx)
    if multi_exact is not None:
        return multi_exact
    edge_tail = _EDGE_PAGE_OF.search(line)
    if edge_tail is not None:
        return _valid_page_of(edge_tail.group(1), edge_tail.group(2))
    edge_lead = _EDGE_LEADING_PAGE_OF.match(line)
    if edge_lead is not None:
        return _valid_page_of(edge_lead.group(1), edge_lead.group(2))
    explicit_tail = _EDGE_EXPLICIT_PAGE_OF.search(line)
    if explicit_tail is not None:
        return _valid_page_of(explicit_tail.group(1), explicit_tail.group(2))
    running = _EDGE_RUNNING_PAGE_OF.match(line)
    if running is not None:
        candidate = _valid_page_of(running.group(2), running.group(3))
        if candidate is not None:
            prefix_tokens = running.group("prefix").split()
            prev = prefix_tokens[-1].rstrip(",.;:)") if prefix_tokens else ""
            prev_clean = prev.casefold()
            if (
                prev
                and prev_clean not in _NON_FOLIO_BEFORE
                and not prev_clean.endswith(("©", "(c)"))
            ):
                if prev[-1].isdigit() or prev[0].isupper() or prev_clean == "al":
                    return candidate
    inline_explicit = _extract_inline_page_of(
        line,
        total_pages=total_pages,
        page_idx=page_idx,
    )
    if inline_explicit is not None:
        return inline_explicit
    if total_pages is not None and total_pages >= 2:
        standalone_slash = _STANDALONE_SLASH_PAGE_OF.match(line)
        if standalone_slash is not None:
            return _valid_slash_page_of(
                standalone_slash.group(1),
                standalone_slash.group(2),
                total_pages=total_pages,
            )
        lead_slash = _EDGE_LEADING_SLASH_PAGE_OF.match(line)
        if lead_slash is not None:
            return _valid_slash_page_of(
                lead_slash.group(1),
                lead_slash.group(2),
                total_pages=total_pages,
            )
        tail_slash = _EDGE_SLASH_PAGE_OF.search(line)
        if tail_slash is not None and _slash_prefix_allowed(line[: tail_slash.start()]):
            return _valid_slash_page_of(
                tail_slash.group(1),
                tail_slash.group(2),
                total_pages=total_pages,
            )
    return None


def _extract_acm_edge_folio(line: str, *, total_pages: int | None = None) -> str | None:
    """Return page N from an ACM edge running head ('1:2 Author' or 'Running Title 111:3')."""
    if len(line) > _MAX_EDGE_LINE_CHARS:
        return None
    lead_acm = _EDGE_ACM_LEADING.match(line)
    if lead_acm is not None:
        return _valid_acm_folio(lead_acm.group(1), lead_acm.group(2), total_pages=total_pages)
    stripped = line.rstrip(" \t")
    parts = stripped.rsplit(None, 1)
    if len(parts) == 2:
        before, tail = parts[0].strip(), parts[1]
        trail_acm = _ACM_FOLIO_TOKEN.fullmatch(tail)
        if trail_acm is not None and before and _DOWNLOAD.search(before) is None:
            prev_tokens = before.split()
            prev = prev_tokens[-1].rstrip(".,:;)") if prev_tokens else ""
            prev_clean = prev.casefold()
            if (
                prev
                and prev_clean not in _ACM_NON_FOLIO_BEFORE
                and not prev_clean.endswith(("©", "(c)"))
            ):
                return _valid_acm_folio(
                    trail_acm.group(1),
                    trail_acm.group(2),
                    total_pages=total_pages,
                )
    return None


_SENTENCE_CASE_NON_FOLIO_BEFORE = frozenset(
    {
        "of",
        "in",
        "to",
        "for",
        "by",
        "on",
        "at",
        "from",
        "with",
        "and",
        "or",
        "as",
        "per",
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "be",
        "has",
        "have",
        "had",
        "not",
        "no",
        "than",
        "about",
        "over",
        "under",
        "between",
    }
)
_N_OF_M_TAIL = re.compile(r"(?i)\b\d+\s+of\s+\d+\s*$")


def _extract_trailing_after_digit_folio(line: str) -> str | None:
    """Extract a soft trailing folio after a digit token on a running header (e.g. 'Issue 3 116')."""
    words = line.split()
    if len(words) < 3:
        return None
    last = words[-1]
    if not re.fullmatch(r"[1-9]\d{0,3}", last):
        return None
    if not _TRAILING_DIGIT_PREV.fullmatch(words[-2]):
        return None
    first = words[0]
    if not first or not first[0].isupper():
        return None
    if first.rstrip(".:").casefold() in _TABLE_ROW_HEAD_STOP:
        return None
    prefix_words = words[:-1]
    alpha_words = sum(1 for w in prefix_words if any(ch.isalpha() for ch in w))
    num_tokens = sum(1 for w in prefix_words if any(ch.isdigit() for ch in w))
    if alpha_words < 2 or alpha_words < num_tokens:
        return None
    return last


def _edge_folio_tokens(
    line: str,
    *,
    total_pages: int | None = None,
    soft_out: set[str] | None = None,
) -> list[str]:
    """Extract folio candidates from a page's top/bottom header or footer edge line."""
    if len(line) > _MAX_EDGE_LINE_CHARS:
        return []
    tokens: list[str] = []
    page_of = _extract_page_of(line, is_edge=True, total_pages=total_pages)
    if page_of is not None:
        tokens.append(page_of)
        return tokens
    acm_page = _extract_acm_edge_folio(line, total_pages=total_pages)
    if acm_page is not None:
        tokens.append(acm_page)
        return tokens
    labeled = _EDGE_PAGE_LABEL.fullmatch(line)
    if labeled is not None:
        label_tok = labeled.group(1)
        if label_tok.isdigit() or (label_tok.islower() and parse_roman_page(label_tok) is not None):
            tokens.append(label_tok)
            return tokens
    bracketed = _EDGE_BRACKET_FOLIO.fullmatch(line)
    if bracketed is not None:
        bracket_tok = bracketed.group(1)
        tokens.append(bracket_tok)
        if soft_out is not None:
            soft_out.add(bracket_tok)
        return tokens
    inst = _extract_institutional_page_header(line)
    if inst is not None:
        folio_tok, is_strong = inst
        tokens.append(folio_tok)
        if not is_strong and soft_out is not None:
            soft_out.add(folio_tok)
        return tokens
    lead_delim = _EDGE_LEADING_DELIM.match(line)
    if lead_delim is not None:
        tokens.append(lead_delim.group(1))
    else:
        lead_space = _EDGE_LEADING_SPACE.match(line)
        if lead_space is not None and lead_space.group(2).casefold() not in _NON_FOLIO_AFTER:
            tokens.append(lead_space.group(1))
    trail_delim = _EDGE_TRAILING_DELIM.fullmatch(line)
    if trail_delim is not None:
        before_tokens = trail_delim.group("before").split()
        prev_word = before_tokens[-1].rstrip(".,:;").casefold() if before_tokens else ""
        if prev_word not in _NON_FOLIO_BEFORE and not prev_word.endswith(("©", "(c)")):
            num_tok = trail_delim.group("num")
            tokens.append(num_tok)
            if (
                len(before_tokens) == 1
                and not trail_delim.group("delim").strip()
                and soft_out is not None
            ):
                soft_out.add(num_tok)
    else:
        trail_space = _EDGE_TRAILING_SPACE.search(line)
        if trail_space is not None:
            prev = trail_space.group("prev")
            prev_clean = prev.rstrip(".").casefold()
            is_upper_or_al = prev[0].isupper() or prev.casefold() == "al."
            is_single_word_prefix = len(line.split()) == 2
            is_sentence_case_head = (
                not is_upper_or_al
                and bool(line)
                and line[0].isupper()
                and len(line.split()) >= 3
                and not prev.endswith((":", "=", ";", ","))
                and prev_clean not in _SENTENCE_CASE_NON_FOLIO_BEFORE
                and _N_OF_M_TAIL.search(line) is None
            )
            if (is_upper_or_al or is_sentence_case_head) and prev_clean not in _NON_FOLIO_BEFORE:
                num_tok = trail_space.group("num")
                tokens.append(num_tok)
                if (is_sentence_case_head or is_single_word_prefix) and soft_out is not None:
                    soft_out.add(num_tok)
        else:
            after_digit = _extract_trailing_after_digit_folio(line)
            if after_digit is not None:
                tokens.append(after_digit)
                if soft_out is not None:
                    soft_out.add(after_digit)
    return tokens


_BARE_FOLIO_TOKEN = re.compile(r"[1-9]\d{0,3}")
_MIN_MARGIN_LINE_NUMBERS = 3
_MIN_WATERMARK_PAGES = 3
_WATERMARK_RATIO_NUMERATOR = 2
_WATERMARK_RATIO_DENOMINATOR = 5
_MIN_SPINE_PAGES = 3


@dataclass(frozen=True)
class _PageLineLayout:
    lines: list[str]
    margin_indices: set[int]
    has_margin_line_numbers: bool
    edge_indices: set[int]
    page_of_edge_indices: set[int]


@dataclass(frozen=True)
class _RawPageFolios:
    structured: list[str] | None
    edge_hits: list[str]
    body_hits: list[str]
    soft_tokens: set[str]


def _page_line_layout(text: str) -> _PageLineLayout:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    margin_indices = {idx for idx, line in enumerate(lines) if _MARGIN_LINE_NUM.match(line)}
    has_margin_line_numbers = len(margin_indices) >= _MIN_MARGIN_LINE_NUMBERS
    edge_indices = {0, 1, len(lines) - 2, len(lines) - 1} if lines else set()
    page_of_edge_indices = (
        {0, 1, 2, len(lines) - 3, len(lines) - 2, len(lines) - 1} if lines else set()
    )
    if has_margin_line_numbers:
        non_margin = [idx for idx in range(len(lines)) if idx not in margin_indices]
        if non_margin:
            edge_indices.update(non_margin[:2])
            edge_indices.update(non_margin[-2:])
            page_of_edge_indices.update(non_margin[:3])
            page_of_edge_indices.update(non_margin[-3:])
    return _PageLineLayout(
        lines=lines,
        margin_indices=margin_indices,
        has_margin_line_numbers=has_margin_line_numbers,
        edge_indices=edge_indices,
        page_of_edge_indices=page_of_edge_indices,
    )


def _matches_exact_total_page_of(token: str, hit: str, total_pages: int) -> bool:
    window = token[:_MAX_EDGE_LINE_CHARS]
    hit_int = int(hit)
    return any(
        int(m.group("page")) == hit_int and int(m.group("total")) == total_pages
        for m in _ALL_N_OF_M.finditer(window)
    ) or any(
        int(m.group(1)) == hit_int and int(m.group(2)) == total_pages
        for m in _EDGE_INLINE_EXPLICIT_PAGE_OF.finditer(window)
    )


def _extract_page_of_folio_hits(
    layout: _PageLineLayout,
    *,
    total_pages: int,
    page_idx: int,
) -> list[str]:
    page_of_hits: list[str] = []
    exact_total_hits: list[str] = []
    seen: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        hit = _extract_page_of(
            token,
            is_edge=line_idx in layout.page_of_edge_indices,
            total_pages=total_pages,
            page_idx=page_idx,
        )
        if hit is not None and hit not in seen:
            seen.add(hit)
            page_of_hits.append(hit)
            if total_pages >= 2 and _matches_exact_total_page_of(token, hit, total_pages):
                exact_total_hits.append(hit)
    if len(page_of_hits) > 1 and exact_total_hits:
        return exact_total_hits
    return page_of_hits


def _extract_acm_edge_folio_hits(layout: _PageLineLayout, *, total_pages: int) -> list[str]:
    hits: list[str] = []
    seen: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        if line_idx not in layout.edge_indices:
            continue
        acm_hit = _extract_acm_edge_folio(token, total_pages=total_pages)
        if acm_hit is not None and acm_hit not in seen:
            seen.add(acm_hit)
            hits.append(acm_hit)
    return hits


def _extract_institutional_edge_folio_hits(
    layout: _PageLineLayout,
) -> tuple[list[str], set[str]] | None:
    hits: list[str] = []
    soft: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        if line_idx not in layout.edge_indices:
            continue
        inst_hit = _extract_institutional_page_header(token)
        if inst_hit is None:
            continue
        folio_tok, is_strong = inst_hit
        if folio_tok not in hits:
            hits.append(folio_tok)
            if not is_strong:
                soft.add(folio_tok)
    if hits and any(tok not in soft for tok in hits):
        return hits, soft
    return None


def _extract_fallback_folio_hits(
    layout: _PageLineLayout,
    *,
    total_pages: int,
) -> tuple[list[str], list[str], set[str]]:
    edge_hits: list[str] = []
    body_hits: list[str] = []
    soft_hits: set[str] = set()
    seen: set[str] = set()
    for line_idx, token in enumerate(layout.lines):
        if layout.has_margin_line_numbers and line_idx in layout.margin_indices:
            continue
        is_edge = line_idx in layout.edge_indices
        extracted: list[str] = []
        if _BARE_FOLIO_TOKEN.fullmatch(token):
            extracted.append(token)
        elif is_edge and is_bare_roman_front_matter(token):
            extracted.append(token)
            soft_hits.add(token)
        elif is_edge:
            extracted.extend(_edge_folio_tokens(token, total_pages=total_pages, soft_out=soft_hits))
        for item in extracted:
            if item not in seen:
                seen.add(item)
                if is_edge:
                    edge_hits.append(item)
                else:
                    body_hits.append(item)
    return edge_hits, body_hits, soft_hits


def _extract_raw_page_folios(
    text: str,
    *,
    page_idx: int,
    total_pages: int,
) -> _RawPageFolios:
    layout = _page_line_layout(text)
    page_of_hits = _extract_page_of_folio_hits(
        layout,
        total_pages=total_pages,
        page_idx=page_idx,
    )
    if page_of_hits:
        return _RawPageFolios(
            structured=page_of_hits, edge_hits=[], body_hits=[], soft_tokens=set()
        )
    acm_hits = _extract_acm_edge_folio_hits(layout, total_pages=total_pages)
    if acm_hits:
        return _RawPageFolios(structured=acm_hits, edge_hits=[], body_hits=[], soft_tokens=set())
    inst_result = _extract_institutional_edge_folio_hits(layout)
    if inst_result is not None:
        inst_hits, inst_soft = inst_result
        return _RawPageFolios(
            structured=inst_hits,
            edge_hits=[],
            body_hits=[],
            soft_tokens=inst_soft,
        )
    edge_hits, body_hits, soft_hits = _extract_fallback_folio_hits(
        layout,
        total_pages=total_pages,
    )
    return _RawPageFolios(
        structured=None,
        edge_hits=edge_hits,
        body_hits=body_hits,
        soft_tokens=soft_hits,
    )


def _has_non_year_edge_folio(edge_hits: Sequence[str], soft_tokens: set[str]) -> bool:
    return any(tok not in soft_tokens and not _YEAR_TOKEN.fullmatch(tok) for tok in edge_hits)


def _constant_watermark_tokens(raw_pages: Sequence[_RawPageFolios]) -> set[str]:
    total_pages = len(raw_pages)
    if total_pages < _MIN_WATERMARK_PAGES:
        return set()
    watermark_counts: dict[str, int] = {}
    for raw in raw_pages:
        if raw.structured is not None:
            continue
        active = (
            raw.edge_hits
            if _has_non_year_edge_folio(raw.edge_hits, raw.soft_tokens)
            else [*raw.edge_hits, *raw.body_hits]
        )
        for tok in {t for t in active if t.isdigit()}:
            watermark_counts[tok] = watermark_counts.get(tok, 0) + 1
    return {
        tok
        for tok, count in watermark_counts.items()
        if count >= _MIN_WATERMARK_PAGES
        and count * _WATERMARK_RATIO_DENOMINATOR >= total_pages * _WATERMARK_RATIO_NUMERATOR
    }


def _resolve_page_candidates(
    raw_pages: Sequence[_RawPageFolios],
    watermarks: set[str],
) -> tuple[list[list[str]], list[bool], list[set[str]]]:
    page_candidates: list[list[str]] = []
    page_is_structured: list[bool] = []
    page_soft_tokens: list[set[str]] = []
    for raw in raw_pages:
        if raw.structured is not None:
            page_candidates.append(raw.structured)
            page_is_structured.append(True)
            page_soft_tokens.append(raw.soft_tokens)
            continue
        edge = [tok for tok in raw.edge_hits if tok not in watermarks]
        body = [tok for tok in raw.body_hits if tok not in watermarks]
        soft = {tok for tok in raw.soft_tokens if tok not in watermarks}
        candidates = list(edge) if _has_non_year_edge_folio(edge, soft) else [*edge, *body]
        page_candidates.append(candidates)
        page_is_structured.append(False)
        page_soft_tokens.append(soft)
    return page_candidates, page_is_structured, page_soft_tokens


def _split_numeric_and_roman_folios(
    tokens_by_page: Sequence[Sequence[str]],
) -> tuple[list[set[int]], list[set[int]]]:
    arabic_by_page = [{int(tok) for tok in toks if tok.isdigit()} for toks in tokens_by_page]
    roman_by_page = [
        {val for tok in toks if not tok.isdigit() and (val := parse_roman_page(tok)) is not None}
        for toks in tokens_by_page
    ]
    return arabic_by_page, roman_by_page


def _has_structured_doc_folios(
    page_is_structured: Sequence[bool],
    page_nums: Sequence[set[int]],
    page_roman_nums: Sequence[set[int]],
) -> bool:
    total_pages = len(page_is_structured)
    if total_pages < 2:
        return False
    structured_indices = [i for i, is_s in enumerate(page_is_structured) if is_s]
    if len(structured_indices) >= 2:
        return True
    if len(structured_indices) != 1:
        return False
    s_idx = structured_indices[0]
    return any(
        (s_idx > 0 and (v - 1) in page_nums[s_idx - 1])
        or (s_idx + 1 < total_pages and (v + 1) in page_nums[s_idx + 1])
        for v in page_nums[s_idx]
    ) or any(
        (s_idx > 0 and (v - 1) in page_roman_nums[s_idx - 1])
        or (s_idx + 1 < total_pages and (v + 1) in page_roman_nums[s_idx + 1])
        for v in page_roman_nums[s_idx]
    )


def _propagate_connected_folios(
    nums_by_page: Sequence[set[int]],
    page_is_structured: Sequence[bool],
    *,
    has_structured_doc: bool,
) -> list[set[int]]:
    total_pages = len(nums_by_page)
    connected: list[set[int]] = [
        set(nums) if is_struct else set()
        for nums, is_struct in zip(nums_by_page, page_is_structured, strict=False)
    ]
    if not has_structured_doc:
        return connected
    for p_idx in range(total_pages):
        if page_is_structured[p_idx]:
            continue
        for val in nums_by_page[p_idx]:
            if p_idx > 0 and (val - 1) in connected[p_idx - 1]:
                connected[p_idx].add(val)
            elif p_idx > 1 and not connected[p_idx - 1] and (val - 2) in connected[p_idx - 2]:
                connected[p_idx].add(val)
    for p_idx in range(total_pages - 1, -1, -1):
        if page_is_structured[p_idx]:
            continue
        for val in nums_by_page[p_idx]:
            if p_idx + 1 < total_pages and (val + 1) in connected[p_idx + 1]:
                connected[p_idx].add(val)
            elif (
                p_idx + 2 < total_pages
                and not connected[p_idx + 1]
                and (val + 2) in connected[p_idx + 2]
            ):
                connected[p_idx].add(val)
    return connected


def _is_sequential_folio(nums_by_page: Sequence[set[int]], page_idx: int, value: int) -> bool:
    total_pages = len(nums_by_page)
    if page_idx > 0 and (value - 1) in nums_by_page[page_idx - 1]:
        return True
    if page_idx + 1 < total_pages and (value + 1) in nums_by_page[page_idx + 1]:
        return True
    if (
        page_idx > 1
        and not nums_by_page[page_idx - 1]
        and (value - 2) in nums_by_page[page_idx - 2]
    ):
        return True
    return (
        page_idx + 2 < total_pages
        and not nums_by_page[page_idx + 1]
        and (value + 2) in nums_by_page[page_idx + 2]
    )


def _verify_page_folios(
    page_candidates: Sequence[Sequence[str]],
    page_is_structured: Sequence[bool],
    page_soft_tokens: Sequence[set[str]],
    *,
    article_number: str | None,
) -> list[list[str]]:
    page_nums, page_roman_nums = _split_numeric_and_roman_folios(page_candidates)
    has_structured_doc = _has_structured_doc_folios(
        page_is_structured,
        page_nums,
        page_roman_nums,
    )
    connected_nums = _propagate_connected_folios(
        page_nums,
        page_is_structured,
        has_structured_doc=has_structured_doc,
    )
    connected_roman_nums = _propagate_connected_folios(
        page_roman_nums,
        page_is_structured,
        has_structured_doc=has_structured_doc,
    )
    verified_by_page: list[list[str]] = []
    for page_idx, candidates in enumerate(page_candidates):
        unstructured_under_structured_doc = has_structured_doc and not page_is_structured[page_idx]
        soft_tokens = page_soft_tokens[page_idx]
        kept: list[str] = []
        for token in candidates:
            if token.isdigit():
                if article_number and token == article_number:
                    continue
                val = int(token)
                if unstructured_under_structured_doc and val not in connected_nums[page_idx]:
                    continue
                if token in soft_tokens and not _is_sequential_folio(page_nums, page_idx, val):
                    continue
                if _YEAR_TOKEN.fullmatch(token) and not _is_sequential_folio(
                    page_nums, page_idx, val
                ):
                    continue
                kept.append(token)
            else:
                rval = parse_roman_page(token)
                if rval is None:
                    continue
                if unstructured_under_structured_doc and rval not in connected_roman_nums[page_idx]:
                    continue
                if token in soft_tokens and not _is_sequential_folio(
                    page_roman_nums, page_idx, rval
                ):
                    continue
                kept.append(token)
        verified_by_page.append(kept)
    return verified_by_page


def _filter_dominant_arabic_spine_outliers(
    verified_by_page: list[list[str]],
    page_is_structured: Sequence[bool],
) -> None:
    total_pages = len(verified_by_page)
    if total_pages < _MIN_SPINE_PAGES:
        return
    offset_pages: dict[int, set[int]] = {}
    arabic_page_count = 0
    for page_idx, tokens in enumerate(verified_by_page):
        arabic_vals = [int(tok) for tok in tokens if tok.isdigit()]
        if not arabic_vals:
            continue
        arabic_page_count += 1
        for val in arabic_vals:
            offset_pages.setdefault(val - page_idx, set()).add(page_idx)
    if arabic_page_count < _MIN_SPINE_PAGES or not offset_pages:
        return
    ranked = sorted(offset_pages.items(), key=lambda pair: len(pair[1]), reverse=True)
    best_offset, spine_pages = ranked[0]
    is_unique_best = len(ranked) == 1 or len(spine_pages) > len(ranked[1][1])
    if (
        not is_unique_best
        or len(spine_pages) < _MIN_SPINE_PAGES
        or len(spine_pages) * 2 < arabic_page_count
    ):
        return
    lo_idx = max(0, min(spine_pages) - 1)
    hi_idx = min(total_pages - 1, max(spine_pages) + 1)
    for page_idx in range(lo_idx, hi_idx + 1):
        if page_is_structured[page_idx]:
            continue
        expected = page_idx + best_offset
        verified_by_page[page_idx] = [
            tok for tok in verified_by_page[page_idx] if not tok.isdigit() or int(tok) == expected
        ]


def _backfill_unnumbered_opening_page(
    page_texts: Sequence[str],
    verified_by_page: list[list[str]],
    arabic_by_page: list[set[int]],
    roman_by_page: Sequence[set[int]],
    page_is_structured: Sequence[bool],
    article_number: str | None,
) -> None:
    total_pages = len(page_texts)
    if total_pages < 2:
        return
    has_cover_sheet = _is_publisher_cover_sheet(page_texts[0])
    target_idx = 1 if has_cover_sheet else 0
    anchor_idx = target_idx + 1
    if total_pages <= anchor_idx:
        return
    if (
        not page_texts[target_idx].strip()
        or page_is_structured[target_idx]
        or roman_by_page[target_idx]
        or (has_cover_sheet and arabic_by_page[target_idx])
        or len(arabic_by_page[anchor_idx]) != 1
    ):
        return
    anchor_val = next(iter(arabic_by_page[anchor_idx]))
    prev_val = anchor_val - 1
    range_pages = page_texts[:anchor_idx]
    if (
        anchor_val < 2
        or prev_val in arabic_by_page[target_idx]
        or any(_page_range_starts_with(text, anchor_val) for text in range_pages)
        or (article_number is not None and str(prev_val) == article_number)
    ):
        return
    next_idx = anchor_idx + 1
    sequence_confirmed = (
        (page_is_structured[anchor_idx] and anchor_val == 2)
        or (next_idx < total_pages and (anchor_val + 1) in arabic_by_page[next_idx])
        or any(_page_range_starts_with(text, prev_val) for text in range_pages)
    )
    if sequence_confirmed:
        verified_by_page[target_idx].insert(0, str(prev_val))
        arabic_by_page[target_idx].add(prev_val)


def _backfill_single_page_interior_gaps(
    page_texts: Sequence[str],
    verified_by_page: list[list[str]],
    arabic_by_page: list[set[int]],
    roman_by_page: Sequence[set[int]],
    page_is_structured: Sequence[bool],
    article_number: str | None,
) -> None:
    total_pages = len(page_texts)
    if total_pages < 3:
        return
    snapshot_arabic = [set(nums) for nums in arabic_by_page]
    for page_idx in range(1, total_pages - 1):
        if (
            not page_texts[page_idx].strip()
            or page_is_structured[page_idx]
            or roman_by_page[page_idx]
        ):
            continue
        prev_nums = snapshot_arabic[page_idx - 1]
        next_nums = snapshot_arabic[page_idx + 1]
        curr_nums = snapshot_arabic[page_idx]
        bridge_vals = [
            v + 1 for v in sorted(prev_nums) if (v + 2) in next_nums and (v + 1) not in curr_nums
        ]
        if len(bridge_vals) == 1:
            fill = str(bridge_vals[0])
            if article_number is None or fill != article_number:
                verified_by_page[page_idx].append(fill)
                arabic_by_page[page_idx].add(bridge_vals[0])


def _printed_numbers_by_page(page_texts: list[str], article_number: str | None) -> list[list[str]]:
    total_pages = len(page_texts)
    raw_pages = [
        _extract_raw_page_folios(text, page_idx=page_idx, total_pages=total_pages)
        for page_idx, text in enumerate(page_texts)
    ]
    constant_watermarks = _constant_watermark_tokens(raw_pages)
    page_candidates, page_is_structured, page_soft_tokens = _resolve_page_candidates(
        raw_pages,
        constant_watermarks,
    )
    verified_by_page = _verify_page_folios(
        page_candidates,
        page_is_structured,
        page_soft_tokens,
        article_number=article_number,
    )
    _filter_dominant_arabic_spine_outliers(verified_by_page, page_is_structured)
    arabic_by_page, roman_by_page = _split_numeric_and_roman_folios(verified_by_page)
    _backfill_unnumbered_opening_page(
        page_texts,
        verified_by_page,
        arabic_by_page,
        roman_by_page,
        page_is_structured,
        article_number,
    )
    _backfill_single_page_interior_gaps(
        page_texts,
        verified_by_page,
        arabic_by_page,
        roman_by_page,
        page_is_structured,
        article_number,
    )
    return verified_by_page


def _printed_numbers(page_texts: list[str], article_number: str | None) -> tuple[str, ...]:
    found: list[str] = []
    for tokens in _printed_numbers_by_page(page_texts, article_number):
        found.extend(tokens)
    return tuple(found)


def _initials(tokens: list[str]) -> str:
    rendered: list[str] = []
    for token in tokens:
        chunks = [piece for piece in token.split("-") if piece]
        if len(chunks) > 1:
            rendered.append(".-".join(chunk[0] for chunk in chunks) + ".")
        elif token:
            rendered.append(token[0] + ".")
    return "".join(rendered)


def _please_author(text: str) -> tuple[str, list[str]] | None:
    match = _PLEASE_CITE.search(text)
    if not match:
        return None
    head = _PLEASE_AUTHOR.match(match.group(1).strip())
    if not head:
        return None
    return head.group(1), re.findall(r"[A-Z]", head.group(2))


def _article_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip().strip(".")
        if not line or _PLEASE_CITE.search(line):
            continue
        lines.append(line)
    return lines


def _surname_and_given(text: str) -> tuple[str | None, list[str]]:
    """Surname as the article author line prints it, not the please-cite token."""
    lines = _article_lines(text)
    for line in lines:
        match = _SURNAME_FIRST.match(line)
        if not match:
            continue
        surname = match.group(1).strip()
        if len(surname.split()) < 2:
            continue
        given = [piece for piece in match.group(2).replace(".", " ").split() if piece]
        words = [piece for piece in given if len(piece) > 1]
        return surname, words or given
    bylines = [line for line in lines if _BYLINE.match(line)]
    for line in bylines:
        tokens = line.split()
        if len(tokens) < 3:
            continue
        for size in range(len(tokens) - 1, 1, -1):
            surname = " ".join(tokens[-size:])
            if surname in lines and surname != line:
                return surname, tokens[:-size]
    return None, []


def compound_author(text: str) -> str | None:
    """Harvard author when a please-cite token inverts the author-line surname.

    Fosso Wamba on the author line stays Fosso Wamba. It does not become
    Wamba, S.F. A Western two-initial name is left as printed when the
    author line does not state a longer surname.
    """
    please = _please_author(text)
    if please is None:
        return None
    inverted_surname, inverted_initials = please
    surname, given = _surname_and_given(text)
    if not surname or not given:
        return None
    words = surname.split()
    if len(words) < 2 or words[-1].casefold() != inverted_surname.casefold():
        return None
    given_initials = [token[0].upper() for token in given]
    if inverted_initials[: len(given_initials)] != given_initials:
        return None
    extra = inverted_initials[len(given_initials) :]
    head = words[:-1]
    if [word[0].upper() for word in head] != extra:
        return None
    return f"{normalize_author(surname, surname_only=True)}, {_initials(given)}"


def _before_references(text: str) -> str:
    lines = text.splitlines()
    for idx, raw in enumerate(lines):
        if _REFERENCES_HEADING.match(raw.strip()):
            return "\n".join(lines[:idx])
    return text


def _local_article_prefix(text: str, pos: int) -> str:
    last_sep = max(
        text.rfind("\n", 0, pos),
        text.rfind(";", 0, pos),
        text.rfind("|", 0, pos),
        text.rfind(",", 0, pos),
    )
    start = max(last_sep + 1, pos - 64)
    return text[start:pos]


def _front_matter_text(text: str) -> str:
    lines = text.splitlines()
    for idx, raw in enumerate(lines):
        if _BODY_SECTION_HEADING.match(raw.strip()):
            return "\n".join(lines[:idx])
    return "\n".join(lines[:16]) if len(lines) > 16 else text


def article_number_in(text: str) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    body = _before_references(text)
    front = _front_matter_text(body)
    for pattern, scope, reject_pages, reject_ratios in (
        (_ARTICLE, body, False, False),
        (_ARTICLE_SHORT, body, False, False),
        (_ELOCATOR_HEADER, body, False, False),
        (_ELOCATOR, body, False, False),
        (_HEADER_ARTICLE_NUM, front, True, True),
        (_VOL_COLON_ARTICLE_NUM, front, True, True),
    ):
        for match in pattern.finditer(scope):
            prefix = _local_article_prefix(scope, match.start(1))
            if _NON_ARTICLE_TRAP.search(prefix):
                continue
            if reject_pages and _PAGE_PREFIX_TRAP.search(prefix):
                continue
            if reject_ratios:
                line_start = scope.rfind("\n", 0, match.start(1)) + 1
                line_prefix = scope[line_start : match.start(1)]
                line_end = scope.find("\n", match.end(1))
                line_suffix = scope[match.end(1) : (len(scope) if line_end < 0 else line_end)]
                if _RATIO_PREFIX_TRAP.search(line_prefix) or _RATIO_SUFFIX_TRAP.match(line_suffix):
                    continue
                if pattern is _VOL_COLON_ARTICLE_NUM:
                    before_colon = scope[line_start : match.start(1)].rstrip(" :\t")
                    vol_tok = before_colon.split()[-1] if before_colon.split() else ""
                    pre_vol = before_colon[: max(0, len(before_colon) - len(vol_tok))].strip()
                    if not re.search(r"\b[A-Z][A-Za-z.\-]{1,}\b", pre_vol):
                        continue
            return match.group(1)
    return None


def _gap_key(gap: dict[str, Any]) -> tuple[object, ...]:
    return (gap.get("source"), gap.get("part"), gap.get("reason"))


def _is_byte_mask_gap(gap: dict[str, Any]) -> bool:
    offset = gap.get("offset")
    length = gap.get("length")
    return isinstance(offset, int) and isinstance(length, int) and offset >= 0 and length > 0


def _can_record_gaps(folder: Path, essay_id: str | None) -> bool:
    if folder.is_symlink():
        return False
    if not essay_id:
        return True
    try:
        resolved = folder.resolve()
    except OSError:
        return False
    for allowed_root in (uploads_dir(essay_id), work_dir(essay_id)):
        try:
            if resolved.is_relative_to(allowed_root.resolve()):
                return True
        except OSError:
            continue
    return False


def _record_blank_pages(
    path: Path,
    page_texts: list[str],
    existing: list[dict[str, Any]],
    *,
    essay_id: str | None = None,
) -> list[dict[str, Any]]:
    has_blank = not page_texts or any(not text.strip() for text in page_texts)
    if not has_blank:
        has_stale = any(not _is_byte_mask_gap(gap) for gap in existing)
        if has_stale and _can_record_gaps(path.parent, essay_id):
            try:
                clear_read_gaps(path.parent, path.name)
            except (OSError, RepoSaveRefused):
                note(
                    "pdf-gap-unwritten",
                    severity="warn",
                    disposition="fallback",
                    tool="cite",
                    step="read",
                )
        return []
    known = {_gap_key(gap) for gap in existing}
    fresh: list[dict[str, Any]] = []
    overflow_count = 0
    for index, text in enumerate(page_texts, start=1):
        if text.strip():
            continue
        gap = {
            "source": path.name,
            "part": index,
            "reason": "no extractable text",
            "bytes_on_machine": True,
            "quoted": False,
        }
        if _gap_key(gap) in known:
            continue
        if len(fresh) < MAX_BLANK_PAGE_GAPS:
            fresh.append(gap)
        else:
            overflow_count += 1
    if overflow_count:
        overflow_gap: dict[str, Any] = {
            "source": path.name,
            "part": "overflow",
            "reason": "too many blank pages",
            "omitted": overflow_count,
            "bytes_on_machine": True,
            "quoted": False,
        }
        if _gap_key(overflow_gap) not in known:
            fresh.append(overflow_gap)
    if fresh and _can_record_gaps(path.parent, essay_id):
        try:
            record_read_gaps(path.parent, fresh)
        except (OSError, RepoSaveRefused):
            note(
                "pdf-gap-unwritten",
                severity="warn",
                disposition="fallback",
                tool="cite",
                step="read",
            )
    return fresh


_PAGE_MARKER = re.compile(r"^--- Page (\d+) ---$")


@dataclass(frozen=True)
class _LoadedPdfPages:
    page_texts: list[str]
    source_gaps: list[dict[str, Any]]
    fresh_blank_gaps: list[dict[str, Any]]
    cache_path: Path | None


def _pdf_gaps_sig(pdf_path: Path) -> list[int]:
    gaps_path = pdf_path.parent / GAPS_NAME
    try:
        if gaps_path.is_file() and not gaps_path.is_symlink():
            mtime_ns, size = file_stat_stamp(gaps_path)
            return [mtime_ns, size]
    except OSError:
        pass
    return [0, 0]


def _format_pdf_pages(page_texts: list[str]) -> str:
    chunks: list[str] = []
    for index, page in enumerate(page_texts, start=1):
        if page.strip():
            chunks.append(f"--- Page {index} ---\n{page}")
    return "\n\n".join(chunks)


def _slice_cached_pdf_pages(text: str, page_lengths: list[int]) -> list[str] | None:
    """Deterministically slice cached PDF text using exact recorded per-page lengths."""
    if not page_lengths or len(page_lengths) > MAX_PDF_PAGES:
        return None
    pos = 0
    emitted = 0
    total_len = len(text)
    pages: list[str] = []
    for index, length in enumerate(page_lengths, start=1):
        if isinstance(length, bool) or not isinstance(length, int) or length < 0:
            return None
        if length > MAX_DOC_TEXT_CHARS:
            return None
        if length == 0:
            pages.append("")
            continue
        if emitted > 0:
            if text[pos : pos + 2] != "\n\n":
                return None
            pos += 2
        header = f"--- Page {index} ---\n"
        if not text.startswith(header, pos):
            return None
        pos += len(header)
        if pos + length > total_len:
            return None
        pages.append(text[pos : pos + length])
        pos += length
        emitted += 1
    if pos != total_len:
        return None
    return pages


def _parse_cached_pdf_pages(text: str, *, page_count: int | None = None) -> list[str]:
    """Recover per-page text list (preserving blank-page indices) from a cached sidecar."""
    capped_count = min(page_count, MAX_PDF_PAGES) if page_count and page_count > 0 else 0
    if not text:
        return [""] * capped_count if capped_count > 0 else []
    by_page: dict[int, str] = {}
    current_page: int | None = None
    current_lines: list[str] = []
    for line in text.split("\n"):
        match = _PAGE_MARKER.fullmatch(line)
        if match is not None:
            digits = match.group(1)
            if len(digits) <= 6:
                page_num = int(digits)
                if 1 <= page_num <= MAX_PDF_PAGES:
                    if current_page is not None:
                        if current_lines and current_lines[-1] == "":
                            current_lines.pop()
                        by_page[current_page] = "\n".join(current_lines)
                        current_lines = []
                    current_page = page_num
                    continue
        if current_page is not None:
            current_lines.append(line)
    if current_page is not None:
        by_page[current_page] = "\n".join(current_lines)
    if not by_page:
        return [text]
    total = min(MAX_PDF_PAGES, max(capped_count, max(by_page)))
    return [by_page.get(index, "") for index in range(1, total + 1)]


def _pdf_cache_paths(essay_id: str, target: Path) -> tuple[Path, Path]:
    folder = work_dir(essay_id) / "extracted-text"
    stem = target.stem
    try:
        is_top_upload = target.parent.resolve() == uploads_dir(essay_id).resolve()
    except OSError:
        is_top_upload = False
    if not is_top_upload:
        digest = hashlib.sha256(relative(target).encode("utf-8")).hexdigest()[:8]
        stem = f"{stem}-{digest}"
    return folder / f"{stem}.txt", folder / f".{stem}.meta.json"


def _load_pdf_pages(
    target: Path,
    essay_id: str | None,
    *,
    write_cache: bool,
    record_gaps: bool = True,
) -> _LoadedPdfPages:
    source_gaps = [gap for gap in load_gaps(target.parent) if gap.get("source") == target.name]
    can_cache = (
        write_cache
        and bool(essay_id)
        and target.suffix.lower() == ".pdf"
        and not target.is_symlink()
        and target.is_file()
    )
    stamp: tuple[int, int] | None = None
    cache_path: Path | None = None
    meta_path: Path | None = None
    if can_cache and essay_id is not None:
        try:
            stamp = file_stat_stamp(target)
        except OSError:
            can_cache = False
    if can_cache and stamp is not None and essay_id is not None:
        cache_path, meta_path = _pdf_cache_paths(essay_id, target)
        if cache_path.parent.is_symlink():
            can_cache = False
            cache_path = None
            meta_path = None
    if can_cache and stamp is not None and cache_path is not None and meta_path is not None:
        expected_key = {
            "source": relative(target),
            "mtime_ns": stamp[0],
            "size": stamp[1],
            "gaps": _pdf_gaps_sig(target),
        }
        if (
            cache_path.is_file()
            and not cache_path.is_symlink()
            and meta_path.is_file()
            and not meta_path.is_symlink()
        ):
            try:
                with file_lock(meta_path.with_name(f"{meta_path.name}.lock")):
                    if (
                        cache_path.is_file()
                        and not cache_path.is_symlink()
                        and meta_path.is_file()
                        and not meta_path.is_symlink()
                        and meta_path.stat().st_size <= MAX_GAPS_FILE_BYTES
                        and cache_path.stat().st_size <= MAX_PDF_CACHE_BYTES
                    ):
                        stored = json.loads(meta_path.read_text(encoding="utf-8"))
                        page_count = stored.get("page_count") if isinstance(stored, dict) else None
                        if (
                            isinstance(stored, dict)
                            and all(stored.get(key) == value for key, value in expected_key.items())
                            and isinstance(page_count, int)
                            and not isinstance(page_count, bool)
                            and 1 <= page_count <= MAX_PDF_PAGES
                        ):
                            cached_text = cache_path.read_text(encoding="utf-8")
                            raw_lengths = stored.get("page_lengths")
                            page_texts: list[str] | None = None
                            if raw_lengths is not None:
                                if (
                                    isinstance(raw_lengths, list)
                                    and len(raw_lengths) == page_count
                                    and all(
                                        isinstance(item, int)
                                        and not isinstance(item, bool)
                                        and 0 <= item <= MAX_DOC_TEXT_CHARS
                                        for item in raw_lengths
                                    )
                                    and sum(raw_lengths) <= MAX_DOC_TEXT_CHARS
                                ):
                                    page_texts = _slice_cached_pdf_pages(cached_text, raw_lengths)
                            else:
                                page_texts = _parse_cached_pdf_pages(
                                    cached_text, page_count=page_count
                                )
                            if page_texts:
                                return _LoadedPdfPages(
                                    page_texts=page_texts,
                                    source_gaps=source_gaps,
                                    fresh_blank_gaps=[],
                                    cache_path=cache_path,
                                )
            except (OSError, json.JSONDecodeError):
                pass

    file_size = stamp[1] if stamp is not None else target.stat().st_size
    if file_size > MAX_PAGE_IMAGE_PDF_BYTES:
        raise OSError(f"{target.name} exceeds the maximum readable PDF size.")
    data = target.read_bytes()
    page_texts = extract_pdf_pages(_mask_gaps(data, source_gaps))
    fresh = (
        _record_blank_pages(target, page_texts, source_gaps, essay_id=essay_id)
        if record_gaps
        else []
    )
    written_cache: Path | None = None
    if (
        can_cache
        and stamp is not None
        and cache_path is not None
        and meta_path is not None
        and not cache_path.parent.is_symlink()
        and not cache_path.is_symlink()
        and not meta_path.is_symlink()
    ):
        formatted = _format_pdf_pages(page_texts)
        lock_path = meta_path.with_name(f"{meta_path.name}.lock")
        if not formatted.strip():
            if cache_path.exists() or meta_path.exists():
                try:
                    with file_lock(lock_path):
                        cache_path.unlink(missing_ok=True)
                        meta_path.unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            meta_payload = {
                "source": relative(target),
                "mtime_ns": stamp[0],
                "size": stamp[1],
                "gaps": _pdf_gaps_sig(target),
                "page_count": len(page_texts),
                "page_lengths": [len(page) if page.strip() else 0 for page in page_texts],
            }
            try:
                with file_lock(lock_path):
                    if (
                        not cache_path.parent.is_symlink()
                        and not cache_path.is_symlink()
                        and not meta_path.is_symlink()
                    ):
                        replace_text(cache_path, formatted, mkdir=True)
                        replace_text(
                            meta_path,
                            json.dumps(meta_payload, sort_keys=True) + "\n",
                            mkdir=True,
                        )
                        written_cache = cache_path
            except OSError:
                written_cache = None
    return _LoadedPdfPages(
        page_texts=page_texts,
        source_gaps=source_gaps,
        fresh_blank_gaps=fresh,
        cache_path=written_cache,
    )


def cached_pdf_text_path(essay_id: str, pdf_path: Path | str) -> Path | None:
    """Return the cached page-numbered UTF-8 text path for a gathered PDF.

    Writes under ``work_dir(essay_id) / "extracted-text" / f"{pdf_path.stem}.txt"``
    (never inside ``uploads/``) and keys freshness by ``(source, mtime_ns, size, gaps)``
    so unchanged PDFs are never re-parsed and stale caches refresh automatically.
    """
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    allowed = research_file(essay_id, str(pdf_path))
    if allowed is None or allowed.is_symlink() or not allowed.is_file():
        return None
    if allowed.suffix.lower() != ".pdf":
        return None
    try:
        loaded = _load_pdf_pages(allowed, essay_id, write_cache=True)
    except OSError:
        return None
    return loaded.cache_path


def open_for_citation(
    path: Path,
    essay_id: str | None = None,
    *,
    write_cache: bool = True,
) -> OpenedPaper:
    """Read one PDF for citation. Size is not a reason to refuse the file."""
    target = Path(path)
    try:
        refuse_absolute_symlink_chain(target)
        if not target.is_absolute():
            refuse_absolute_symlink_chain(workspace_root() if essay_id else Path.cwd())
    except OSError:
        return OpenedPaper("", (), None, None, True)
    if target.is_symlink():
        return OpenedPaper("", (), None, None, True)
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return OpenedPaper("", (), None, None, True)
        target = allowed
    effective_write_cache = bool(write_cache and essay_id and sequence_number(essay_id) is not None)
    try:
        loaded = _load_pdf_pages(
            target,
            essay_id,
            write_cache=effective_write_cache,
            record_gaps=write_cache,
        )
    except OSError as exc:
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": str(exc),
            "bytes_on_machine": False,
            "quoted": False,
        }
        if write_cache and _can_record_gaps(target.parent, essay_id):
            try:
                record_read_gaps(target.parent, [gap])
            except (OSError, RepoSaveRefused):
                note(
                    "pdf-gap-unwritten",
                    severity="warn",
                    disposition="fallback",
                    tool="cite",
                    step="read",
                )
        return OpenedPaper("", (), None, None, True)
    page_texts = loaded.page_texts
    text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(text)
    has_blank = not page_texts or any(not page.strip() for page in page_texts)
    source_gaps = loaded.source_gaps
    if not has_blank:
        source_gaps = [gap for gap in source_gaps if _is_byte_mask_gap(gap)]
    unquoted = bool(has_blank or loaded.fresh_blank_gaps or source_gaps)
    first_page = page_texts[0] if page_texts else ""
    year = publication_year(first_page)
    if year is None and len(page_texts) >= 2 and _is_publisher_cover_sheet(first_page):
        year = publication_year(page_texts[1])
    printed = _printed_numbers(page_texts, number)
    stripped_body = strip_repeated_edge_headers(page_texts, printed_pages=printed)
    body_text = stripped_body if stripped_body != text else ""
    return OpenedPaper(
        text,
        printed,
        number,
        compound_author(text),
        unquoted,
        year=year,
        body_text=body_text,
    )


def extract_printed_page_map(
    path: Path,
    *,
    essay_id: str | None = None,
) -> dict[str, str]:
    """Return a read-only ``printed_page_token -> cleaned_page_text`` map for a PDF, or ``{}``."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf":
        return {}
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return {}
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf":
            return {}
    try:
        loaded = _load_pdf_pages(
            target,
            essay_id,
            write_cache=False,
            record_gaps=False,
        )
    except OSError:
        return {}
    page_texts = loaded.page_texts
    if not page_texts:
        return {}
    joined_text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(joined_text)
    by_page = _printed_numbers_by_page(page_texts, number)
    printed = tuple(tok for toks in by_page for tok in toks)
    cleaned_pages = _strip_repeated_edge_headers_per_page(page_texts, printed_pages=printed)
    page_map: dict[str, str] = {}
    for page_idx, tokens in enumerate(by_page):
        page_body = cleaned_pages[page_idx].strip() or page_texts[page_idx].strip()
        if not page_body:
            continue
        for token in tokens:
            key = token.strip()
            if not key:
                continue
            existing = page_map.get(key)
            if existing is None:
                page_map[key] = page_body
            elif page_body not in existing:
                page_map[key] = f"{existing}\n{page_body}"
    return page_map


def extract_printed_page_index_map(
    path: Path,
    *,
    essay_id: str | None = None,
) -> dict[str, tuple[int, int]]:
    """Return a read-only ``printed_page_token -> (0-based_pdf_page_index, stripped_char_count)`` map."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
        return {}
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return {}
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
            return {}
    try:
        loaded = _load_pdf_pages(
            target,
            essay_id,
            write_cache=False,
            record_gaps=False,
        )
    except OSError:
        return {}
    page_texts = loaded.page_texts
    if not page_texts:
        return {}
    joined_text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(joined_text)
    by_page = _printed_numbers_by_page(page_texts, number)
    printed = tuple(tok for toks in by_page for tok in toks)
    cleaned_pages = _strip_repeated_edge_headers_per_page(page_texts, printed_pages=printed)
    index_map: dict[str, tuple[int, int]] = {}
    for page_idx, tokens in enumerate(by_page):
        char_count = len(cleaned_pages[page_idx].strip())
        for token in tokens:
            key = token.strip()
            if key and key not in index_map:
                index_map[key] = (page_idx, char_count)
    return index_map


def _read_confined_pdf_bytes(path: Path, *, essay_id: str | None = None) -> bytes | None:
    """Safely read a regular non-symlink PDF under MAX_PAGE_IMAGE_PDF_BYTES with optional essay confinement."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf":
        return None
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return None
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf":
            return None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > MAX_PAGE_IMAGE_PDF_BYTES:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PAGE_IMAGE_PDF_BYTES:
                return None
            chunks.append(chunk)
        data = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if pdf_magic(data) else None


def _inspect_pdf_pages_visual_objects(
    data: bytes,
    page_indices: Sequence[int],
) -> dict[int, tuple[float, bool]]:
    """Inspect pypdfium2 page objects for ``page_indices`` -> ``(max_image_area_ratio, has_visual_object)``."""
    results: dict[int, tuple[float, bool]] = {}
    if not page_indices:
        return results
    visual_filter_set = frozenset(
        {
            pdfium.raw.FPDF_PAGEOBJ_IMAGE,
            pdfium.raw.FPDF_PAGEOBJ_PATH,
            pdfium.raw.FPDF_PAGEOBJ_SHADING,
        }
    )
    doc = None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
            page_count = min(len(doc), MAX_PDF_PAGES)
            for page_idx in sorted(set(page_indices)):
                if page_idx < 0 or page_idx >= page_count:
                    continue
                pdf_page = doc[page_idx]
                try:
                    pt_w, pt_h = pdf_page.get_size()
                    page_area = float(pt_w) * float(pt_h)
                    if page_area <= 0.0:
                        results[page_idx] = (0.0, False)
                        continue
                    max_img_ratio = 0.0
                    has_visual = False
                    thin_path_count = 0
                    min_l = float("inf")
                    min_b = float("inf")
                    max_r = float("-inf")
                    max_t = float("-inf")
                    visited = 0
                    inspected = 0
                    for obj in itertools.islice(
                        pdf_page.get_objects(filter=None, max_depth=_MAX_VISUAL_FORM_DEPTH),
                        _MAX_VISUAL_TRAVERSAL_OBJECTS + 1,
                    ):
                        visited += 1
                        if visited > _MAX_VISUAL_TRAVERSAL_OBJECTS:
                            break
                        if obj.type not in visual_filter_set:
                            continue
                        inspected += 1
                        if inspected > _MAX_VISUAL_PAGE_OBJECTS:
                            has_visual = True
                            break
                        try:
                            left, bottom, right, top = obj.get_bounds()
                        except pdfium.PdfiumError:
                            continue
                        obj_w = max(0.0, float(right) - float(left))
                        obj_h = max(0.0, float(top) - float(bottom))
                        obj_area = obj_w * obj_h
                        if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
                            if obj_area > 0.0:
                                ratio = min(1.0, max(0.0, obj_area / page_area))
                                if ratio > max_img_ratio:
                                    max_img_ratio = ratio
                                has_visual = True
                        else:
                            if obj_w >= 18.0 and obj_h >= 18.0:
                                has_visual = True
                            elif obj_w >= 12.0 or obj_h >= 12.0:
                                thin_path_count += 1
                                if float(left) < min_l:
                                    min_l = float(left)
                                if float(bottom) < min_b:
                                    min_b = float(bottom)
                                if float(right) > max_r:
                                    max_r = float(right)
                                if float(top) > max_t:
                                    max_t = float(top)
                                if (
                                    thin_path_count >= 4
                                    and (max_r - min_l) >= 36.0
                                    and (max_t - min_b) >= 18.0
                                ):
                                    has_visual = True
                    results[page_idx] = (min(1.0, max(0.0, max_img_ratio)), has_visual)
                finally:
                    pdf_page.close()
        except Exception:
            return results
        finally:
            if doc is not None:
                doc.close()
    return results


def extract_printed_page_visual_metrics(
    path: Path,
    *,
    essay_id: str | None = None,
) -> dict[str, tuple[int, int, float, bool]]:
    """Return ``printed_page_token -> (pdf_page_index, body_char_count, max_image_area_ratio, has_visual_object)``."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
        return {}
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return {}
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
            return {}
    try:
        loaded = _load_pdf_pages(
            target,
            essay_id,
            write_cache=False,
            record_gaps=False,
        )
    except OSError:
        return {}
    page_texts = loaded.page_texts
    if not page_texts:
        return {}
    joined_text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(joined_text)
    by_page = _printed_numbers_by_page(page_texts, number)
    printed = tuple(tok for toks in by_page for tok in toks)
    cleaned_pages = _strip_repeated_edge_headers_per_page(page_texts, printed_pages=printed)

    mapped_indices = [
        page_idx for page_idx, tokens in enumerate(by_page) if any(t.strip() for t in tokens)
    ]
    pdf_data = _read_confined_pdf_bytes(target, essay_id=essay_id)
    visual_by_idx = (
        _inspect_pdf_pages_visual_objects(pdf_data, mapped_indices) if pdf_data is not None else {}
    )

    metrics_map: dict[str, tuple[int, int, float, bool]] = {}
    for page_idx, tokens in enumerate(by_page):
        body_chars = len(cleaned_pages[page_idx].strip())
        max_img_ratio, has_visual = visual_by_idx.get(page_idx, (0.0, False))
        for token in tokens:
            key = token.strip()
            if key and key not in metrics_map:
                metrics_map[key] = (page_idx, body_chars, max_img_ratio, has_visual)
    return metrics_map


class _ByteLimitExceeded(Exception):
    """Raised by ``_BoundedBytesWriter`` as soon as a write would exceed ``max_bytes``."""


class _BoundedBytesWriter:
    """In-memory byte writer that aborts early without retaining memory past ``max_bytes``."""

    def __init__(self, *, max_bytes: int) -> None:
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self.max_bytes = max_bytes
        self.total_bytes = 0
        self.exceeded = False
        self._buf = bytearray()

    def abort(self) -> None:
        self.exceeded = True
        self._buf.clear()

    def write(self, data: bytes | bytearray | memoryview) -> int:
        size = len(data)
        self.total_bytes += size
        if self.exceeded or self.total_bytes > self.max_bytes:
            self.abort()
            raise _ByteLimitExceeded(f"PDF slice exceeded {self.max_bytes} bytes")
        self._buf.extend(data)
        return size

    def getvalue(self) -> bytes:
        return b"" if self.exceeded else bytes(self._buf)


def _save_pdf_bounded(dst_doc: Any, *, max_bytes: int) -> bytes | None:
    """Serialize ``dst_doc`` with early abort in PDFium as soon as ``max_bytes`` is exceeded."""
    writer = _BoundedBytesWriter(max_bytes=max_bytes)
    cb_type = dict(pdfium.raw.FPDF_FILEWRITE._fields_)["WriteBlock"]

    def _write_block(_self: Any, p_data: Any, size: int) -> int:
        chunk_len = int(size)
        if chunk_len < 0:
            writer.abort()
            return 0
        if chunk_len == 0:
            return 1
        if not p_data:
            writer.abort()
            return 0
        if writer.exceeded or writer.total_bytes + chunk_len > writer.max_bytes:
            writer.abort()
            return 0
        try:
            writer.write(ctypes.string_at(p_data, chunk_len))
        except _ByteLimitExceeded:
            return 0
        return 1

    file_write = pdfium.raw.FPDF_FILEWRITE()
    file_write.version = 1
    file_write.WriteBlock = cb_type(_write_block)
    ok = pdfium.raw.FPDF_SaveAsCopy(dst_doc.raw, ctypes.byref(file_write), 0)
    if not ok or writer.exceeded:
        return None
    return writer.getvalue()


def _skip_pdf_ws_and_comments(data: bytes, pos: int) -> int:
    n = len(data)
    while pos < n:
        b = data[pos]
        if b in _PDF_WS:
            pos += 1
        elif b == 37:  # '%'
            m = _PDF_COMMENT_END_RE.search(data, pos + 1)
            pos = m.end() if m is not None else n
        else:
            break
    return pos


def _is_stream_keyword_at(data: bytes, pos: int) -> bool:
    if not data.startswith(b"stream", pos):
        return False
    after = pos + 6
    if after >= len(data):
        return True
    b = data[after]
    return not ((65 <= b <= 90) or (97 <= b <= 122) or (48 <= b <= 57) or b == 95)


def _skip_pdf_literal_string(data: bytes, pos: int) -> int:
    """Skip a balanced PDF literal string starting at '('; return end index or -1 if malformed."""
    n = len(data)
    if pos >= n or data[pos] != 40:  # '('
        return -1
    depth = 1
    pos += 1
    while pos < n and depth > 0:
        b = data[pos]
        if b == 92:  # '\\'
            pos += 2
            continue
        if b == 40:  # '('
            depth += 1
        elif b == 41:  # ')'
            depth -= 1
        pos += 1
    return pos if depth == 0 else -1


def _skip_pdf_array(data: bytes, pos: int) -> int:
    """Skip a balanced PDF array starting at '['; return end index or -1 if malformed."""
    n = len(data)
    if pos >= n or data[pos] != 91:  # '['
        return -1
    depth = 1
    pos += 1
    while pos < n and depth > 0:
        b = data[pos]
        if b == 37:  # '%'
            pos = _skip_pdf_ws_and_comments(data, pos)
            continue
        if b == 40:  # '('
            end = _skip_pdf_literal_string(data, pos)
            if end < 0:
                return -1
            pos = end
            continue
        if b == 60:  # '<'
            if data[pos : pos + 2] == b"<<":
                pos += 2
                continue
            gt = data.find(b">", pos + 1)
            if gt < 0:
                return -1
            pos = gt + 1
            continue
        if b == 91:  # '['
            depth += 1
        elif b == 93:  # ']'
            depth -= 1
        pos += 1
    return pos if depth == 0 else -1


def _skip_pdf_nested_dict(data: bytes, pos: int) -> int:
    """Skip a balanced nested PDF dictionary starting at '<<'; return end index or -1."""
    n = len(data)
    if data[pos : pos + 2] != b"<<":
        return -1
    depth = 1
    pos += 2
    while pos < n and depth > 0:
        b = data[pos]
        if b == 37:  # '%'
            pos = _skip_pdf_ws_and_comments(data, pos)
            continue
        if b == 40:  # '('
            end = _skip_pdf_literal_string(data, pos)
            if end < 0:
                return -1
            pos = end
            continue
        if b == 60:  # '<'
            if data[pos : pos + 2] == b"<<":
                depth += 1
                pos += 2
                continue
            gt = data.find(b">", pos + 1)
            if gt < 0:
                return -1
            pos = gt + 1
            continue
        if b == 62:  # '>'
            if data[pos : pos + 2] == b">>":
                depth -= 1
                pos += 2
                continue
            return -1
        pos += 1
    return pos if depth == 0 else -1


def _skip_pdf_value(data: bytes, pos: int) -> int:
    """Skip one PDF dictionary value (including indirect ref 'N M R'); return end or -1."""
    n = len(data)
    pos = _skip_pdf_ws_and_comments(data, pos)
    if pos >= n or data[pos : pos + 2] == b">>":
        return -1
    b = data[pos]
    if b == 40:  # '('
        return _skip_pdf_literal_string(data, pos)
    if b == 91:  # '['
        return _skip_pdf_array(data, pos)
    if b == 60:  # '<'
        if data[pos : pos + 2] == b"<<":
            return _skip_pdf_nested_dict(data, pos)
        gt = data.find(b">", pos + 1)
        return gt + 1 if gt >= 0 else -1
    if b == 47:  # '/' Name
        end = pos + 1
        while end < n and data[end] not in _PDF_WS_OR_DELIM:
            end += 1
        return end
    if b in _PDF_DELIM:
        return -1
    t1_end = pos
    while t1_end < n and data[t1_end] not in _PDF_WS_OR_DELIM:
        t1_end += 1
    if data[pos:t1_end].isdigit():
        p2 = _skip_pdf_ws_and_comments(data, t1_end)
        t2_end = p2
        while t2_end < n and data[t2_end] not in _PDF_WS_OR_DELIM:
            t2_end += 1
        if t2_end > p2 and data[p2:t2_end].isdigit():
            p3 = _skip_pdf_ws_and_comments(data, t2_end)
            t3_end = p3
            while t3_end < n and data[t3_end] not in _PDF_WS_OR_DELIM:
                t3_end += 1
            if data[p3:t3_end] == b"R":
                return t3_end
    return t1_end


def _parse_pdf_dict_and_length(data: bytes, pos: int) -> tuple[int, int | None] | None:
    """Parse a balanced top-level PDF dictionary as (key, value) pairs and extract /Length."""
    n = len(data)
    if data[pos : pos + 2] != b"<<":
        return None
    pos += 2
    length_value: int | None = None
    length_invalid = False
    while pos < n:
        pos = _skip_pdf_ws_and_comments(data, pos)
        if pos >= n:
            return None
        if data[pos : pos + 2] == b">>":
            return pos + 2, (None if length_invalid else length_value)
        if data[pos] != 47:  # unexpected token in key position -> fail closed on /Length
            length_invalid = True
            end = _skip_pdf_value(data, pos)
            if end < 0:
                return None
            pos = end
            continue
        name_end = pos + 1
        while name_end < n and data[name_end] not in _PDF_WS_OR_DELIM:
            name_end += 1
        key_name = data[pos:name_end]
        if b"#" in key_name:
            length_invalid = True
        pos = name_end

        if key_name == b"/Length":
            d_start = pos
            while d_start < n and data[d_start] in _PDF_WS:
                d_start += 1
            val_pos = d_start
            while val_pos < n and 48 <= data[val_pos] <= 57:
                val_pos += 1
            after_val_ws = val_pos
            while after_val_ws < n and data[after_val_ws] in _PDF_WS:
                after_val_ws += 1
            if (
                length_value is None
                and d_start > pos
                and 1 <= (val_pos - d_start) <= 18
                and after_val_ws < n
                and (data[after_val_ws] == 47 or data[after_val_ws : after_val_ws + 2] == b">>")
            ):
                length_value = int(data[d_start:val_pos])
                pos = after_val_ws
                continue
            length_invalid = True

        val_end = _skip_pdf_value(data, pos)
        if val_end < 0:
            check_close = _skip_pdf_ws_and_comments(data, pos)
            if data[check_close : check_close + 2] == b">>":
                return check_close + 2, None
            return None
        pos = val_end
    return None


def _strip_verified_pdf_stream_bodies(pdf_bytes: bytes) -> bytes:
    """Strip only length-verified PDF stream bodies so dictionary/structure tokens stay intact.

    A ``stream\\r?\\n...endstream`` body is skipped only when its immediately preceding
    indirect-object dictionary specifies a single explicit non-negative literal integer
    ``/Length <N>`` (not an indirect ``N 0 R`` reference) and ``stream_body_start + N``
    lands directly on optional ``\\r\\n``/``\\n``/``\\r`` + ``endstream``. Missing, indirect,
    negative, ambiguous, malformed, or out-of-bounds lengths keep bytes intact (fail closed).
    """
    n = len(pdf_bytes)
    out: list[bytes] = []
    cursor = 0
    pos = 0
    while pos < n:
        match = _PDF_TOP_SCAN_RE.search(pdf_bytes, pos)
        if match is None:
            break
        start = match.start()
        token = match.group(0)
        if token == b"%":
            pos = _skip_pdf_ws_and_comments(pdf_bytes, start)
            continue
        if token == b"(":
            end = _skip_pdf_literal_string(pdf_bytes, start)
            if end < 0:
                break
            pos = end
            continue
        if token == b"[":
            end = _skip_pdf_array(pdf_bytes, start)
            if end < 0:
                break
            pos = end
            continue
        if token == b"<":
            if pdf_bytes[start : start + 2] == b"<<":
                parsed = _parse_pdf_dict_and_length(pdf_bytes, start)
                if parsed is None:
                    break
                dict_end = parsed[0]
                after_dict = _skip_pdf_ws_and_comments(pdf_bytes, dict_end)
                if _is_stream_keyword_at(pdf_bytes, after_dict):
                    break
                pos = dict_end
                continue
            gt = pdf_bytes.find(b">", start + 1)
            if gt < 0:
                break
            pos = gt + 1
            continue

        obj_body_pos = _skip_pdf_ws_and_comments(pdf_bytes, match.end())
        if pdf_bytes[obj_body_pos : obj_body_pos + 2] != b"<<":
            pos = obj_body_pos
            continue
        parsed = _parse_pdf_dict_and_length(pdf_bytes, obj_body_pos)
        if parsed is None:
            break
        dict_end, length = parsed
        stream_match = _PDF_STREAM_START_RE.match(pdf_bytes, dict_end)
        if stream_match is None:
            after_dict = _skip_pdf_ws_and_comments(pdf_bytes, dict_end)
            if _is_stream_keyword_at(pdf_bytes, after_dict):
                break
            pos = dict_end
            continue
        stream_body_start = stream_match.end()
        if length is None:
            break
        end_pos = stream_body_start + length
        if end_pos > n:
            break
        end_match = _PDF_ENDSTREAM_AFTER_BODY_RE.match(pdf_bytes, end_pos)
        if end_match is None:
            break
        out.append(pdf_bytes[cursor:stream_body_start])
        cursor = end_pos
        pos = end_match.end()

    if not out:
        return pdf_bytes
    out.append(pdf_bytes[cursor:])
    return b"".join(out)


def slice_pdf_page_bytes(
    path: Path,
    page_index: int,
    *,
    essay_id: str | None = None,
    max_pdf_bytes: int = 1_200_000,
) -> bytes | None:
    """Slice one annotation-free PDF page in memory into a metadata-stripped single-page PDF."""
    if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
        return None
    if isinstance(max_pdf_bytes, bool) or not isinstance(max_pdf_bytes, int) or max_pdf_bytes <= 0:
        return None
    data = _read_confined_pdf_bytes(path, essay_id=essay_id)
    if data is None:
        return None

    src_doc = None
    dst_doc = None
    with PDFIUM_LOCK:
        try:
            src_doc = pdfium.PdfDocument(data)
            page_count = min(len(src_doc), MAX_PDF_PAGES)
            if page_index >= page_count:
                return None
            if src_doc.get_formtype() != pdfium.raw.FORMTYPE_NONE:
                return None
            if src_doc.count_attachments() > 0:
                return None
            src_page = src_doc[page_index]
            try:
                annot_count = int(pdfium.raw.FPDFPage_GetAnnotCount(src_page.raw))
                if annot_count != 0:
                    return None
            finally:
                src_page.close()

            dst_doc = pdfium.PdfDocument.new()
            dst_doc.import_pages(src_doc, pages=[page_index])
            if len(dst_doc) != 1:
                return None
            dst_page = dst_doc[0]
            try:
                if int(pdfium.raw.FPDFPage_GetAnnotCount(dst_page.raw)) != 0:
                    return None
            finally:
                dst_page.close()

            sliced = _save_pdf_bounded(dst_doc, max_bytes=max_pdf_bytes)
        except Exception:
            return None
        finally:
            if dst_doc is not None:
                dst_doc.close()
            if src_doc is not None:
                src_doc.close()

    if sliced is None or not sliced.startswith(b"%PDF-") or len(sliced) > max_pdf_bytes:
        return None
    if _FORBIDDEN_SLICE_PDF_TOKENS_RE.search(_strip_verified_pdf_stream_bodies(sliced)) is not None:
        return None
    return sliced


def _sub_filter_scanlines(rows: Sequence[bytes], row_bytes: int, bpp: int) -> bytearray:
    """Apply PNG Sub filter (filter byte 1) per scanline using stdlib-only bytewise subtraction."""
    scanlines = bytearray()
    n_sub = row_bytes - bpp
    if n_sub <= 0:
        for row in rows:
            scanlines.append(1)
            scanlines.extend(row[:row_bytes])
        return scanlines

    hi_mask = int.from_bytes(b"\x80" * n_sub, "big")
    lo_mask = int.from_bytes(b"\x7f" * n_sub, "big")
    for row in rows:
        scanlines.append(1)
        scanlines.extend(row[:bpp])
        a_int = int.from_bytes(row[bpp:row_bytes], "big")
        b_int = int.from_bytes(row[:n_sub], "big")
        diff = ((a_int & lo_mask) | hi_mask) - (b_int & lo_mask)
        scanlines.extend((diff ^ ((a_int ^ b_int ^ hi_mask) & hi_mask)).to_bytes(n_sub, "big"))
    return scanlines


def _encode_png_bitmap(width: int, height: int, raw: bytes, stride: int, mode: str) -> bytes:
    """Encode a rendered PDF bitmap to metadata-stripped PNG bytes using Sub filter and Python stdlib only."""
    if mode == "RGB":
        color_type = 2
        bpp = 3
        row_bytes = width * 3
        rows = [raw[row * stride : row * stride + row_bytes] for row in range(height)]
    elif mode == "RGBA":
        color_type = 6
        bpp = 4
        row_bytes = width * 4
        rows = [raw[row * stride : row * stride + row_bytes] for row in range(height)]
    elif mode == "RGBX":
        color_type = 2
        bpp = 3
        row_bytes = width * 3
        rows = []
        src_len = width * 4
        for row in range(height):
            offset = row * stride
            line = raw[offset : offset + src_len]
            rgb = bytearray(row_bytes)
            rgb[0::3] = line[0::4]
            rgb[1::3] = line[1::4]
            rgb[2::3] = line[2::4]
            rows.append(bytes(rgb))
    elif mode == "L":
        color_type = 0
        bpp = 1
        row_bytes = width
        rows = [raw[row * stride : row * stride + row_bytes] for row in range(height)]
    else:
        raise ValueError(f"Unsupported rendered bitmap mode: {mode}")

    scanlines = _sub_filter_scanlines(rows, row_bytes, bpp)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(scanlines), level=6)
    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def render_pdf_page_png_bytes(
    path: Path,
    page_index: int,
    *,
    essay_id: str | None = None,
    max_png_bytes: int = 1_200_000,
) -> bytes | None:
    """Render one PDF page strictly in memory to metadata-stripped RGB Sub-filtered PNG bytes (>= 110 DPI)."""
    if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
        return None
    if isinstance(max_png_bytes, bool) or not isinstance(max_png_bytes, int) or max_png_bytes <= 0:
        return None
    data = _read_confined_pdf_bytes(path, essay_id=essay_id)
    if data is None:
        return None

    doc = None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
            page_count = min(len(doc), MAX_PDF_PAGES)
            if page_index >= page_count:
                return None
            pdf_page = doc[page_index]
            try:
                pt_w, pt_h = pdf_page.get_size()
                if pt_w <= 0 or pt_h <= 0:
                    return None
                for dpi in _MULTIMODAL_RENDER_DPIS:
                    scale = dpi / 72.0
                    est_w = pt_w * scale
                    est_h = pt_h * scale
                    if est_w > MAX_PAGE_IMAGE_SIDE or est_h > MAX_PAGE_IMAGE_SIDE:
                        scale *= min(MAX_PAGE_IMAGE_SIDE / est_w, MAX_PAGE_IMAGE_SIDE / est_h)
                        est_w = pt_w * scale
                        est_h = pt_h * scale
                    if est_w * est_h > MAX_PAGE_IMAGE_PIXELS:
                        scale *= (MAX_PAGE_IMAGE_PIXELS / (est_w * est_h)) ** 0.5
                    bitmap = pdf_page.render(
                        scale=scale,
                        rev_byteorder=True,
                        grayscale=False,
                        draw_annots=False,
                        may_draw_forms=False,
                    )
                    try:
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                        stride = int(bitmap.stride)
                        mode = str(bitmap.mode)
                        raw = bytes(bitmap.buffer)
                    finally:
                        bitmap.close()
                    if width <= 0 or height <= 0:
                        return None
                    png_bytes = _encode_png_bitmap(width, height, raw, stride, mode)
                    if len(png_bytes) <= max_png_bytes:
                        return png_bytes
            finally:
                pdf_page.close()
        except Exception:
            return None
        finally:
            if doc is not None:
                doc.close()
    return None


def extract_pdf_page_visual_attachment(
    path: Path,
    page_index: int,
    *,
    essay_id: str | None = None,
    max_bytes: int = 1_200_000,
) -> tuple[str, bytes] | None:
    """Return ``("application/pdf", slice_bytes)`` or fallback ``("image/png", png_bytes)`` in memory.

    Prefers a metadata-stripped, annotation-free single-page PDF slice and falls back cleanly
    to an in-memory ``>= 110`` DPI RGB Sub-filtered PNG when annotations/forms are present or
    slicing exceeds ``max_bytes``.
    """
    sliced = slice_pdf_page_bytes(
        path,
        page_index,
        essay_id=essay_id,
        max_pdf_bytes=max_bytes,
    )
    if sliced is not None:
        return ("application/pdf", sliced)
    png_bytes = render_pdf_page_png_bytes(
        path,
        page_index,
        essay_id=essay_id,
        max_png_bytes=max_bytes,
    )
    if png_bytes is not None:
        return ("image/png", png_bytes)
    return None


def read_gathered_text(path: Any, essay_id: str | None = None) -> str:
    """Text of a gathered file. A PDF is opened, including one larger than 2MB."""
    if essay_id:
        allowed = research_file(essay_id, str(path))
        if allowed is None:
            raise ValueError("Do not invent a student folder path.")
        path = allowed
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".pdf":
        return open_for_citation(target, essay_id).text
    if suffix == ".docx":
        from essay_writer.word.docx_primitives import (
            MAX_DOCX_TABLE_CELLS,
            MAX_DOCX_TEXT_CHARS,
            iter_body_blocks,
            open_docx_safe,
            paragraph_text,
            tc_text,
        )

        document = open_docx_safe(target)
        chunks: list[str] = []
        total_chars = 0
        for kind, block in iter_body_blocks(document):
            if kind == "p":
                text = paragraph_text(block)
                chunks.append(text)
                total_chars += len(text) + 1
                if total_chars >= MAX_DOCX_TEXT_CHARS:
                    return "\n".join(chunks)[:MAX_DOCX_TEXT_CHARS]
            elif kind == "tbl":
                seen_cells: set[Any] = set()
                emitted_cells = 0
                for tr in getattr(block, "tr_lst", ()):
                    row_cells: list[str] = []
                    for tc in getattr(tr, "tc_lst", ()):
                        if tc in seen_cells:
                            continue
                        seen_cells.add(tc)
                        emitted_cells += 1
                        if emitted_cells > MAX_DOCX_TABLE_CELLS:
                            break
                        raw_cell = tc_text(tc)
                        cell_clean = " ".join(
                            part.strip() for part in raw_cell.splitlines() if part.strip()
                        )
                        row_cells.append(cell_clean)
                    if row_cells and any(row_cells):
                        line = " | ".join(row_cells)
                        chunks.append(line)
                        total_chars += len(line) + 1
                        if total_chars >= MAX_DOCX_TEXT_CHARS:
                            return "\n".join(chunks)[:MAX_DOCX_TEXT_CHARS]
                    if emitted_cells >= MAX_DOCX_TABLE_CELLS:
                        break
        return "\n".join(chunks)

    if is_image_suffix(suffix):
        return saved_photo_words(target)
    if suffix in TEXT_SUFFIXES:
        from essay_writer.word.docx_primitives import MAX_DOCX_FILE_BYTES

        try:
            if target.is_symlink():
                raise ValueError(f"{target.name} cannot be a symlink.")
            if target.stat().st_size > MAX_DOCX_FILE_BYTES:
                raise ValueError(f"{target.name} exceeds the maximum readable file size.")
            return decode_stored_text(target.read_bytes())
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"{target.name} is not UTF-8. Re-save it as UTF-8 and run this check again."
            ) from exc
    raise ValueError(
        f"cannot verify citations against {suffix or 'that file'}; bring a text or Word original"
    )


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


def printed_pages_by_id(
    short_id: str,
    sources: Sequence[Mapping[str, Any]],
    essay_id: str | None = None,
    *,
    opened_pages: Mapping[str, Sequence[object]] | None = None,
) -> tuple[str, ...] | None:
    """Printed pages for ``short_id``, checking explicit opened pages then the opened file."""
    key = short_id.strip() if isinstance(short_id, str) else ""
    if not key:
        return None
    if opened_pages is not None and key in opened_pages:
        return tuple(str(page).strip() for page in opened_pages[key] if str(page).strip())
    source = source_by_short_id(key, sources)
    if source is None:
        return None
    opened = printed_pages_for(dict(source), essay_id)
    if opened is not None:
        return opened
    stored = source.get("printed_pages")
    if isinstance(stored, (list, tuple)):
        return tuple(str(page).strip() for page in stored if str(page).strip())
    return ()


def page_printed_for_id(
    short_id: str,
    page: str,
    sources: Sequence[Mapping[str, Any]],
    essay_id: str | None = None,
    *,
    opened_pages: Mapping[str, Sequence[object]] | None = None,
) -> bool:
    """True when ``page`` is printed in the opened file for ``short_id``."""
    if not isinstance(page, str) or not page.strip():
        return False
    token = re.sub(r"\s+", "", page)
    source = source_by_short_id(short_id, sources)
    printed = printed_pages_by_id(short_id, sources, essay_id, opened_pages=opened_pages)
    if printed is None:
        return False
    if printed and page_span_printed(token, printed):
        return True
    if not printed and source is not None and lookup_page_covers(dict(source), token):
        return True
    return False


_MAX_PRINTED_SPAN_PAGES = 500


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
    claim_surname = _fold_author_case(claimed.split(",", 1)[0].strip())
    full = corrected.split(",", 1)[0].strip()
    words = full.split()
    if len(words) < 2:
        return False
    return claim_surname == _fold_author_case(words[-1])


def author_kept(claimed: str, opened: OpenedPaper) -> str | None:
    """Corrected author when the claim is the author line or the inverted token."""
    if not opened.author:
        return None
    if _fold_author_case(claimed) == _fold_author_case(opened.author) or _is_inverted_claim(
        claimed, opened.author
    ):
        return opened.author
    return None


def _pages_marked_lookup(source: dict[str, Any], value: str) -> bool:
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
    if page_value_kind(text) != "article" or not _pages_marked_lookup(source, text):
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
        return _normalize_source_authors(promote_lookup_article_page(source))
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
            _fold_author_case(claimed.strip()) == _fold_author_case(corrected)
            or _is_inverted_claim(claimed, corrected)
        )
    ):
        updated["author"] = corrected
    pages = updated.get("pages")
    page_text = str(pages).strip() if pages is not None and not isinstance(pages, bool) else ""
    if page_text:
        kind = page_value_kind(page_text)
        looked_up = _pages_marked_lookup(updated, page_text)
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
    return _normalize_source_authors(promote_lookup_article_page(updated))


def _label_names(label: str) -> list[str]:
    """Family names a cite label names, with `et al.` taken off."""
    text = _ET_AL_LABEL.sub("", label)
    return [part.strip() for part in re.split(r"\s+and\s+|\s*&\s*", text) if part.strip()]


def _matches_author(label: str, source: dict[str, Any]) -> bool:
    author = source.get("author")
    if not isinstance(author, str) or not author.strip():
        return False
    surname = _fold_author_case(author.split(",", 1)[0].strip())
    return any(_fold_author_case(name) == surname for name in _label_names(label))


# A short lead-in before the name in a bracket. It is not part of the label.
_LEAD_IN = re.compile(
    r"^(?:see\s+(?:also\s+)?|cf\.?\s+|e\.g\.,?\s+|i\.e\.,?\s+|compare\s+|also\s+)",
    re.IGNORECASE,
)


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
        for bracket in _BRACKET_WITH_YEAR.finditer(body):
            for part in bracket.group(1).split(";"):
                item = _PAGE_ITEM.fullmatch(part)
                if item is not None:
                    found.append((item.group(1), item.group(3)))
        found.extend((match.group(1), match.group(2)) for match in _NARRATIVE_PAGE.finditer(body))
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
