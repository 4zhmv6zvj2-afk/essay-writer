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
import unicodedata
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from lxml import etree

from camp_cite import CitationCluster, CitationItem, SourceType, normalize_source_type
from essay_writer.brief.cover_spec import cover_residue_line
from essay_writer.citations.camp_cite_adapter import (
    evidence_record_to_source_card,
    get_essay_style,
    normalize_essay_style,
)
from essay_writer.citations.textutil import fold_name, is_reference_heading
from essay_writer.citations.writer_markers import (
    is_reference_line,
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
from essay_writer.domain.manuscript_codec import (
    NON_PAGE_LOCATOR_PAT,
    STRICT_ROMAN_PAT,
    is_non_page_locator,
    parse_section_markdown,
)
from essay_writer.research.sources import (
    ET_AL_TAIL,
    is_organisation_name,
    is_surname_particle,
    split_natural_person,
    surname,
)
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
_HYPHEN_TRANS: Final[dict[int, str | None]] = str.maketrans(
    {
        "\u00a0": " ",
        "\u00ad": None,
        "\u200b": None,
        "\u200c": None,
        "\u200d": None,
        "\ufeff": None,
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
    }
)
_TRANSLIT_TRANS: Final[dict[int, str]] = str.maketrans(
    {
        "ß": "ss",
        "ø": "o",
        "Ø": "O",
        "ł": "l",
        "Ł": "L",
        "đ": "d",
        "Đ": "D",
        "æ": "ae",
        "Æ": "AE",
        "œ": "oe",
        "Œ": "OE",
        "þ": "th",
        "Þ": "TH",
        "ð": "d",
        "Ð": "D",
    }
)
_PAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:pp?\.?\s*)", re.IGNORECASE)
_PAGE_RANGE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"\s*[-–—]\s*")
_YEAR_CORE_PAT: Final[str] = (
    r"(?:1[6-9]|20)\d{2}[a-z]?|n\.d\.(?:-?[a-z])?|no\s+date(?:\s+[a-z])?|"
    r"in\s+press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?"
)
_PAGE_SPAN_CORE: Final[str] = (
    rf"(?:\d{{1,6}}(?:\s*+[-–—]\s*+\d{{1,6}})?|{STRICT_ROMAN_PAT}(?:\s*+[-–—]\s*+{STRICT_ROMAN_PAT})?)"
)
_PAGE_TAIL_PAT: Final[str] = (
    rf"(?:(?:,\s*+(?P<page_label>pp?\.?)\s*+(?P<page>{_PAGE_SPAN_CORE})"
    rf"|:\s*+(?P<colon_page>\d{{1,6}}(?:\s*+[-–—]\s*+\d{{1,6}})?)"
    rf"|,\s*+(?P<non_page>{NON_PAGE_LOCATOR_PAT})))"
)
_CITE_ITEM_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:,\s*+|\s++)(?P<year>{_YEAR_CORE_PAT}){_PAGE_TAIL_PAT}?\s*+$",
    re.IGNORECASE,
)
_TAIL_YEAR_PAGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:,\s*+|\s++and\s++|\s*+&\s*+|\s++)"
    rf"(?P<year>{_YEAR_CORE_PAT})"
    rf"{_PAGE_TAIL_PAT}?"
    rf"\s*+$",
    re.IGNORECASE,
)
_BARE_YEAR_PAGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<year>{_YEAR_CORE_PAT})"
    rf"{_PAGE_TAIL_PAT}?\s*+$",
    re.IGNORECASE,
)
_NARRATIVE_SECONDARY_INNER_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<primary_year>{_YEAR_CORE_PAT})"
    rf"(?:,\s*+(?P<primary_loc>pp?\.?\s*+{_PAGE_SPAN_CORE}|{NON_PAGE_LOCATOR_PAT}))?"
    rf"\s*[,;]\s*(?:as\s+)?(?:cited|quoted)\s+in\s+(?P<sec_tail>.+)$",
    re.IGNORECASE,
)
_SINGLE_CITE_PREFIX: Final[str] = (
    r"(?:see(?:\s+also|\s+especially|\s+notably)?|but\s+see|compare|cf\.?|e\.g\.?|i\.e\.?|"
    r"for\s+example|for\s+instance|such\s+as|including|notably|especially|citing|"
    r"quoted\s+in|cited\s+in|adapted\s+from|based\s+on|following|"
    r"as\s+(?:noted|argued|discussed|shown|reported)\s+in|as\s+in)"
)
_CITE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?P<prefix>(?:{_SINGLE_CITE_PREFIX}(?:,\s*|\s+))+)",
    re.IGNORECASE,
)
_ET_AL_NORM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)\b(?:et\.?\s+al\.?|and\s+others)\b\.?", re.IGNORECASE
)
_TRAILING_ED_QUAL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?>(?:\s*\(\s*(?:eds?|comp|trans)\.?\s*\)|\s*,?\s*\b(?:eds?|comp|trans)\.?\s*)+)$",
    re.IGNORECASE,
)
_TRAILING_ORG_ACRONYM_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*\(([A-Z][A-Z0-9&.\-]{1,15})\)\s*$"
)
_TRAILING_ORG_BRACKET_ACRONYM_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*\[([A-Z][A-Z0-9&.\-]{1,15})\]\s*$"
)
_ND_YEAR_NORM_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:n\.d\.|n\.d)(?:-?([a-z]))?|no\s+date(?:\s+([a-z]))?)$",
    re.IGNORECASE,
)
_STATUS_YEAR_NORM_RE: Final[re.Pattern[str]] = re.compile(
    r"^(in\s+press|forthcoming)(?:(?:-|\s+)([a-z]))?$",
    re.IGNORECASE,
)
_DOTTED_ACRONYM_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:[A-Z]\.){2,}")
_GEN_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"(?:,\s*|\s+)(?:Jr\.?|Sr\.?|II|III|IV)\s*$")
_INLINE_GEN_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:,\s*|\s+)(?:Jr\.?|Sr\.?|II|III|IV)(?=\s*(?:&|\band\b)|$)"
)
_BARE_GEN_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:Jr\.?|Sr\.?|II|III|IV)$")
_AND_SEP_RE: Final[re.Pattern[str]] = re.compile(r"\s*(?:&|\band\b)\s*", re.IGNORECASE)
_OXFORD_COMMA_AND_RE: Final[re.Pattern[str]] = re.compile(r",\s+and\s+")
_ORG_CONNECTORS: Final[frozenset[str]] = frozenset(
    {
        "of",
        "the",
        "for",
        "and",
        "&",
        "in",
        "on",
        "to",
        "at",
        "by",
        "with",
        "de",
        "del",
        "la",
        "le",
        "les",
        "des",
        "du",
    }
)
_INSTITUTION_CONNECTORS: Final[frozenset[str]] = frozenset(
    {"of", "the", "for", "and", "&", "in", "on", "to", "at", "by", "with"}
)
_OUTSIDE_CITED_IN_RE: Final[re.Pattern[str]] = re.compile(
    rf"\(\s*(?P<primary_year>{_YEAR_CORE_PAT})\s*\)\s*,?\s*(?:as\s+)?(?:cited|quoted)\s+in\s+"
    rf"(?P<sec_author>[^()\n]{{2,140}}?)\s*\(\s*(?P<sec_year>{_YEAR_CORE_PAT})"
    rf"(?:,\s*+pp?\.?\s*+(?P<sec_page>{_PAGE_SPAN_CORE})"
    rf"|:\s*+(?P<sec_colon_page>\d{{1,6}}(?:\s*+[-–—]\s*+\d{{1,6}})?)"
    rf"|,\s*+(?P<sec_non_page>{NON_PAGE_LOCATOR_PAT}))?\s*\)",
    re.IGNORECASE,
)
_ORG_SPELLING_PAIRS: Final[tuple[tuple[str, str], ...]] = (
    ("organisation", "organization"),
    ("centre", "center"),
    ("programme", "program"),
    ("labour", "labor"),
    ("defence", "defense"),
    ("co-operation", "cooperation"),
)
_NON_CLAUSE_BREAK_ABBRS: Final[frozenset[str]] = frozenset(
    {
        "dr",
        "prof",
        "mr",
        "mrs",
        "ms",
        "rev",
        "st",
        "jr",
        "sr",
        "ed",
        "eds",
        "al",
        "eg",
        "ie",
        "cf",
        "v",
        "vs",
        "co",
        "corp",
        "inc",
        "ltd",
        "llc",
        "llp",
        "plc",
        "gmbh",
        "dept",
        "univ",
        "assoc",
        "inst",
    }
)
_NARRATIVE_PARTICIPLE_ADVERB_EXCLUSIONS: Final[frozenset[str]] = frozenset(
    (
        "building drawing citing quoting relying extending adapting expanding applying "
        "evaluating critiquing reviewing summarizing summarising echoing challenging "
        "supporting refuting confirming contrasting comparing revisiting "
        "importantly crucially significantly historically empirically theoretically "
        "interestingly surprisingly remarkably specifically particularly essentially "
        "fundamentally originally initially previously meanwhile overall alternatively "
        "generally typically traditionally famously seminally"
    ).split()
)
_NARRATIVE_PREP_AFTER_PARTICIPLE: Final[frozenset[str]] = frozenset(
    {
        "on",
        "upon",
        "from",
        "off",
        "into",
        "onto",
        "with",
        "without",
        "through",
        "across",
        "against",
        "toward",
        "towards",
        "around",
        "about",
        "over",
        "under",
        "between",
        "beyond",
    }
)
_PROSE_LEAD_STOPWORDS: Final[frozenset[str]] = frozenset(
    (
        "a an the and or nor but yet so as at by for from in into of on onto per through "
        "to until upon with within without since during after before while when where "
        "although though because despite whereas however moreover furthermore indeed notably "
        "especially similarly likewise conversely earlier later recently following according "
        "see cf e.g. i.e. both each every many most some such this that these those"
    ).split()
)
_STRUCTURAL_LABEL_WORDS: Final[frozenset[str]] = frozenset(
    (
        "table figure fig figs chart graph diagram map box panel plate scheme exhibit "
        "appendix annex section sec chapter ch part clause article schedule item row column "
        "col line page pp slide phase stage step tier level model case trial cohort wave "
        "group series dataset version edition scenario corridor zone site ward route "
        "quarter q1 q2 q3 q4 fy h1 h2 year month week day budget census forecast baseline "
        "target round cycle term survey index report study note example"
    ).split()
)
_DATE_MODIFIER_WORDS: Final[frozenset[str]] = frozenset(
    (
        "jan january feb february mar march apr april may jun june jul july aug august "
        "sep sept september oct october nov november dec december spring summer autumn "
        "fall winter early mid late pre post since from until before after during around "
        "circa c in on at by to of the a an and or for as no"
    ).split()
)
_LEGAL_INSTRUMENT_NOUNS: Final[frozenset[str]] = frozenset(
    {
        "act",
        "bill",
        "statute",
        "regulation",
        "directive",
        "treaty",
        "agreement",
        "protocol",
        "convention",
        "charter",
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


def _fold_diacritics(text: str) -> str:
    cleaned = strip_control_and_bidi(text)
    cleaned = fold_name(cleaned).translate(_HYPHEN_TRANS).translate(_TRANSLIT_TRANS)
    decomposed = unicodedata.normalize("NFKD", cleaned)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _normalize_author_key(text: str) -> str:
    folded = _fold_diacritics(text)
    folded = folded.replace("\u2018", "'").replace("\u2019", "'")
    folded = _TRAILING_ED_QUAL_RE.sub("", folded)
    folded = _TRAILING_ORG_ACRONYM_RE.sub("", folded)
    folded = _TRAILING_ORG_BRACKET_ACRONYM_RE.sub("", folded)
    if not _is_corporate_author(folded):
        folded = _INLINE_GEN_SUFFIX_RE.sub("", folded)
    folded = _DOTTED_ACRONYM_RE.sub(lambda m: m.group(0).replace(".", ""), folded)
    folded = _ET_AL_NORM_RE.sub(" et al", folded)
    folded = _AND_SEP_RE.sub(" and ", folded)
    folded = _OXFORD_COMMA_AND_RE.sub(" and ", folded)
    folded = re.sub(r"\s*,\s*", ", ", folded)
    folded = " ".join(folded.split()).strip(" ,.;:'\"")
    return folded.casefold()


def _normalize_year_key(year: str) -> str:
    cleaned = " ".join(year.strip().split()).casefold()
    nd_match = _ND_YEAR_NORM_RE.fullmatch(cleaned)
    if nd_match is not None:
        suffix = nd_match.group(1) or nd_match.group(2)
        return f"n.d.-{suffix}" if suffix else "n.d."
    st_match = _STATUS_YEAR_NORM_RE.fullmatch(cleaned)
    if st_match is not None:
        base = " ".join(st_match.group(1).split())
        suffix = st_match.group(2)
        return f"{base}-{suffix}" if suffix else base
    return cleaned


def _extract_tail_locator(match: re.Match[str]) -> str:
    return (
        match.group("page") or match.group("colon_page") or match.group("non_page") or ""
    ).strip()


def _format_marker_item(source_id: str, raw_page: str) -> str:
    safe_page = sanitize_citation_page(raw_page)
    if safe_page is None:
        raise ValueError(f"Invalid citation page locator: {raw_page!r}")
    if not safe_page:
        return f"@{source_id}"
    if is_non_page_locator(safe_page):
        normalized_loc = _PAGE_RANGE_SEP_RE.sub("-", safe_page)
        return f"@{source_id}, {normalized_loc}"
    page = _PAGE_PREFIX_RE.sub("", safe_page).strip()
    if not page:
        return f"@{source_id}"
    if _PAGE_RANGE_SEP_RE.search(page):
        normalized_range = _PAGE_RANGE_SEP_RE.sub("-", page)
        if normalized_range.replace("-", "").isalpha():
            normalized_range = normalized_range.lower()
        return f"@{source_id}, pp. {normalized_range}"
    if page.isalpha():
        page = page.lower()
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


def _is_corporate_author(raw_author: str) -> bool:
    cleaned = _TRAILING_ED_QUAL_RE.sub("", ET_AL_TAIL.sub("", raw_author.strip())).strip()
    if not cleaned:
        return False
    if is_organisation_name(cleaned):
        return True
    if "," in cleaned:
        return False
    if _TRAILING_ORG_ACRONYM_RE.search(cleaned):
        return True
    words = cleaned.split()
    if len(words) == 1:
        letters = [ch for ch in words[0] if ch.isalpha()]
        return len(letters) >= 2 and all(ch.isupper() for ch in letters)
    if words[0].casefold() == "the":
        return True
    if any(w.casefold() in _INSTITUTION_CONNECTORS for w in words[1:-1]):
        return True
    return split_natural_person(cleaned) is None


def _org_acronyms(org_name: str) -> set[str]:
    out: set[str] = set()
    explicit = _TRAILING_ORG_ACRONYM_RE.search(org_name)
    if explicit is not None:
        out.add(explicit.group(1))
    base = _TRAILING_ORG_ACRONYM_RE.sub("", org_name).strip()
    words = [w.strip(".,()[]'\"") for w in base.split() if w.strip(".,()[]'\"")]
    if not words:
        return out
    content = [w for w in words if w.casefold() not in _ORG_CONNECTORS]
    if len(content) >= 2:
        whole_parts = [
            w if (len(w) >= 2 and w.isupper() and w.isalpha()) else w[0].upper()
            for w in content
            if w[0].isalpha()
        ]
        if len("".join(whole_parts)) >= 2:
            out.add("".join(whole_parts))
        split_parts: list[str] = []
        for w in content:
            subs = [s for s in re.split(r"[-/]", w) if s and s[0].isalpha()]
            if len(subs) > 1 and all(s[0].isupper() for s in subs):
                split_parts.extend(s[0].upper() for s in subs)
            elif w[0].isalpha():
                split_parts.append(
                    w if (len(w) >= 2 and w.isupper() and w.isalpha()) else w[0].upper()
                )
        if len("".join(split_parts)) >= 2:
            out.add("".join(split_parts))
    if (
        len(words) == 3
        and words[1].casefold() in {"of", "for"}
        and all(w[0].isalpha() for w in words)
    ):
        out.add(f"{words[0][0].upper()}{words[1][0].lower()}{words[2][0].upper()}")
    return out


def _org_spelling_variants(org_name: str) -> set[str]:
    variants = {org_name}
    if org_name.casefold().startswith("the "):
        variants.add(org_name[4:].strip())
    for uk, us in _ORG_SPELLING_PAIRS:
        current = list(variants)
        for item in current:
            low = item.casefold()
            if uk in low:
                variants.add(re.sub(re.escape(uk), us, item, flags=re.IGNORECASE))
            if us in low:
                variants.add(re.sub(re.escape(us), uk, item, flags=re.IGNORECASE))
    return variants


def _split_person_entry(raw_author: str) -> tuple[str, str]:
    cleaned = _TRAILING_ED_QUAL_RE.sub("", ET_AL_TAIL.sub("", raw_author.strip())).strip()
    cleaned = _GEN_SUFFIX_RE.sub("", cleaned).strip()
    if not cleaned:
        return "", ""
    if "," in cleaned:
        family, given = cleaned.split(",", 1)
        family = _GEN_SUFFIX_RE.sub("", family.strip()).strip()
        given = _GEN_SUFFIX_RE.sub("", given.strip()).strip()
        if ";" in given or _AND_SEP_RE.search(given):
            return family, ""
        return family, given
    person = split_natural_person(cleaned)
    if person is not None:
        return person
    extracted = surname(cleaned)
    return (extracted or cleaned), ""


def _given_initial_forms(given: str) -> tuple[list[str], list[str]]:
    """Return (dotted_forms, bare_forms) for given names/initials."""
    if not given:
        return [], []
    tokens = [t for t in _fold_diacritics(given).split() if t]
    if not tokens:
        return [], []
    dotted_all: list[str] = []
    bare_all: list[str] = []
    hyph_dotted: list[str] = []
    for tok in tokens:
        if "-" in tok:
            subs = [s for s in tok.split("-") if s and any(c.isalpha() for c in s)]
            if len(subs) > 1:
                sub_dots = [f"{next(c for c in s if c.isalpha()).upper()}." for s in subs]
                sub_bare = [next(c for c in s if c.isalpha()).upper() for s in subs]
                hyph_dotted.append("-".join(sub_dots))
                dotted_all.extend(sub_dots)
                bare_all.extend(sub_bare)
                continue
        if 2 <= len(tok) <= 4 and tok.isalpha() and tok.isupper():
            for ch in tok:
                dotted_all.append(f"{ch}.")
                bare_all.append(ch)
                hyph_dotted.append(f"{ch}.")
            continue
        for piece in tok.split("."):
            ch = next((c for c in piece if c.isalpha()), "")
            if ch:
                dotted_all.append(f"{ch.upper()}.")
                bare_all.append(ch.upper())
                hyph_dotted.append(f"{ch.upper()}.")
    if not dotted_all:
        return [], []
    dot_forms = [" ".join(dotted_all), "".join(dotted_all)]
    if hyph_dotted:
        dot_forms.append(" ".join(hyph_dotted))
    if len(dotted_all) > 1:
        dot_forms.append(dotted_all[0])
    bare_forms = ["".join(bare_all), " ".join(bare_all)]
    if len(bare_all) > 1:
        bare_forms.append(bare_all[0])
    return list(dict.fromkeys(dot_forms)), list(dict.fromkeys(bare_forms))


def _single_author_forms(raw_author: str) -> tuple[str, list[str]]:
    """Return (primary_surface, all_surface_forms) for one author entry."""
    cleaned = _TRAILING_ED_QUAL_RE.sub("", ET_AL_TAIL.sub("", raw_author.strip())).strip()
    if not cleaned:
        return "", []
    if _is_corporate_author(cleaned):
        forms: list[str] = []
        base = _TRAILING_ORG_ACRONYM_RE.sub("", cleaned).strip()
        for cand in (cleaned, base):
            if cand:
                for sp in _org_spelling_variants(cand):
                    forms.append(sp)
                    for acr in _org_acronyms(sp):
                        forms.append(acr)
        return base or cleaned, list(dict.fromkeys(forms))

    family, given = _split_person_entry(cleaned)
    if not family:
        return "", []
    forms = [family]
    if given:
        dot_inits, bare_inits = _given_initial_forms(given)
        forms.append(f"{given} {family}")
        forms.append(f"{family}, {given}")
        for init in dot_inits:
            forms.append(f"{init} {family}")
            forms.append(f"{family}, {init}")
        for init in bare_inits:
            forms.append(f"{init} {family}")
            forms.append(f"{family}, {init}")
    return family, list(dict.fromkeys(forms))


def _author_surname_from_entry(raw_author: str) -> str:
    primary, _ = _single_author_forms(raw_author)
    return primary


def _author_variants_for_record(rec: EvidenceRecord, rendered_author: str) -> set[str]:
    variants: set[str] = set()
    if rendered_author.strip():
        variants.add(rendered_author.strip())

    per_author_forms: list[tuple[str, list[str]]] = []
    for raw in rec.authors:
        primary, forms = _single_author_forms(raw)
        if primary:
            per_author_forms.append((primary, forms))

    surnames = [p for p, _ in per_author_forms]
    if len(per_author_forms) == 1:
        variants.update(per_author_forms[0][1])
        if ET_AL_TAIL.search(rec.authors[0]):
            for form in per_author_forms[0][1]:
                variants.add(f"{form} et al.")
    elif len(per_author_forms) == 2:
        f1_list = per_author_forms[0][1]
        f2_list = per_author_forms[1][1]
        for f1 in f1_list:
            for f2 in f2_list:
                variants.add(f"{f1} and {f2}")
                variants.add(f"{f1} & {f2}")
    elif len(per_author_forms) >= 3:
        for lead_form in per_author_forms[0][1]:
            variants.add(f"{lead_form} et al.")
            variants.add(f"{lead_form} et al")
        full_and = ", ".join(surnames[:-1]) + f" and {surnames[-1]}"
        full_amp = ", ".join(surnames[:-1]) + f" & {surnames[-1]}"
        variants.add(full_and)
        variants.add(full_amp)

    org_abbr = rec.organisation_abbreviation.strip()
    if org_abbr:
        variants.add(org_abbr)
        if len(per_author_forms) == 1 and per_author_forms[0][0]:
            variants.add(f"{per_author_forms[0][0]} [{org_abbr}]")

    if rec.handle.strip():
        raw_h = rec.handle.strip()
        variants.add(raw_h)
        if not raw_h.startswith(("@", "u/", "r/")):
            variants.add(f"@{raw_h}")

    if rec.short_title.strip():
        variants.add(rec.short_title.strip())
    if rec.title.strip():
        t_clean = rec.title.strip()
        variants.add(t_clean)
        title_tail = _CITE_ITEM_TAIL_RE.search(t_clean)
        if title_tail is not None:
            head_t = t_clean[: title_tail.start()].strip()
            if head_t:
                variants.add(head_t)

    if not rec.authors and rec.other_contributors:
        other_forms: list[tuple[str, list[str]]] = []
        for c_name, c_role in rec.other_contributors:
            if (
                c_role.strip().casefold().replace("-", "_").replace(" ", "_")
                == "executive_producer"
            ):
                continue
            primary, forms = _single_author_forms(c_name)
            if primary:
                other_forms.append((primary, forms))
        if len(other_forms) == 1:
            variants.update(other_forms[0][1])
        elif len(other_forms) == 2:
            for f1 in other_forms[0][1]:
                for f2 in other_forms[1][1]:
                    variants.add(f"{f1} and {f2}")
                    variants.add(f"{f1} & {f2}")
        elif len(other_forms) >= 3:
            for lead_form in other_forms[0][1]:
                variants.add(f"{lead_form} et al.")
                variants.add(f"{lead_form} et al")

    return {v for v in variants if v.strip()}


@dataclass(frozen=True)
class _CitationLookup:
    by_author_year: dict[tuple[str, str], tuple[str, ...]]
    known_norm_authors: tuple[str, ...]
    active_ids: frozenset[str]
    marker_sources: tuple[dict[str, Any], ...]
    referencing_style: str = "harvard_ctr"
    years_by_id: Mapping[str, frozenset[str]] = ()  # type: ignore[assignment]
    by_title_only: Mapping[str, tuple[str, ...]] = ()  # type: ignore[assignment]

    def resolve(self, author_text: str, year_text: str) -> str | None:
        norm_a = _normalize_author_key(author_text)
        norm_y = _normalize_year_key(year_text)
        if not norm_a or not norm_y:
            return None
        matches = self.by_author_year.get((norm_a, norm_y))
        if matches is None or len(matches) != 1:
            return None
        return matches[0]

    def resolve_title_only(self, title_text: str) -> str | None:
        norm_t = _normalize_author_key(title_text)
        if not norm_t or not isinstance(self.by_title_only, Mapping):
            return None
        matches = self.by_title_only.get(norm_t)
        if matches is None or len(matches) != 1:
            return None
        return matches[0]


def _build_citation_lookup(
    evidence: EvidenceCatalog,
    *,
    referencing_style: str = "harvard_ctr",
) -> _CitationLookup:
    canon_style = normalize_essay_style(referencing_style)
    plugin = get_essay_style(canon_style)
    active = evidence.active_records()
    source_rows = _evidence_to_harvard_sources(active)
    cards = [evidence_record_to_source_card(rec) for rec in active]
    plan = plugin.plan_document(cards) if cards else None

    buckets: dict[tuple[str, str], list[str]] = {}
    title_only_buckets: dict[str, list[str]] = {}
    all_authors: set[str] = set()
    years_by_id_mut: dict[str, set[str]] = {}

    def _register_title_only(surface: str, sid: str) -> None:
        norm_t = _normalize_author_key(surface)
        if not norm_t:
            return
        all_authors.add(norm_t)
        bucket = title_only_buckets.setdefault(norm_t, [])
        if sid not in bucket:
            bucket.append(sid)

    def _register(author_surface: str, year_val: str, sid: str) -> None:
        if _BARE_GEN_SUFFIX_RE.fullmatch(author_surface.strip()):
            return
        norm_a = _normalize_author_key(author_surface)
        norm_y = _normalize_year_key(year_val)
        if not norm_a or not norm_y:
            return
        all_authors.add(norm_a)
        years_by_id_mut.setdefault(sid, set()).add(norm_y)
        bucket = buckets.setdefault((norm_a, norm_y), [])
        if sid not in bucket:
            bucket.append(sid)

    for rec in active:
        rendered_authors: list[str] = []
        rendered_year = rec.year.strip()
        if plan is not None:
            for form_name in ("parenthetical", "narrative"):
                for occ_id in ("first", "subsequent"):
                    cluster = CitationCluster(
                        occurrence_id=occ_id,
                        form=form_name,  # type: ignore[arg-type]
                        items=(CitationItem(source_id=rec.source_id),),
                        position_index=0 if occ_id == "first" else 1,
                    )
                    try:
                        rendered = plugin.render_cluster(cluster, plan).inline_text.strip()
                    except ValueError:
                        continue
                    if rendered.startswith("(") and rendered.endswith(")"):
                        inner = rendered[1:-1].strip()
                        tail = _CITE_ITEM_TAIL_RE.search(inner)
                        if tail is not None:
                            cand_rendered = inner[: tail.start()].strip()
                            if cand_rendered and not _BARE_GEN_SUFFIX_RE.fullmatch(cand_rendered):
                                rendered_authors.append(cand_rendered)
                            rendered_year = tail.group("year").strip()
                        elif inner:
                            _register_title_only(inner, rec.source_id)
                    elif "(" in rendered and rendered.endswith(")"):
                        paren_pos = rendered.rfind("(")
                        cand_narr = rendered[:paren_pos].strip()
                        if cand_narr and not _BARE_GEN_SUFFIX_RE.fullmatch(cand_narr):
                            rendered_authors.append(cand_narr)
                        if normalize_source_type(rec.source_type or "") == SourceType.LEGISLATION:
                            _register_title_only(rendered, rec.source_id)
                    elif rendered:
                        if normalize_source_type(rec.source_type or "") == SourceType.LEGISLATION:
                            _register_title_only(rendered, rec.source_id)

        primary_rendered = rendered_authors[0] if rendered_authors else ""
        variants = _author_variants_for_record(rec, primary_rendered)
        variants.update(rendered_authors)
        base_year = rec.year.strip() or ("no date" if canon_style == "harvard_ctr" else "n.d.")
        embedded_title_year = ""
        if rec.title.strip():
            title_tail = _CITE_ITEM_TAIL_RE.search(rec.title.strip())
            if title_tail is not None:
                embedded_title_year = title_tail.group("year").strip()
        for variant in variants:
            if base_year:
                _register(variant, base_year, rec.source_id)
            if rendered_year and _normalize_year_key(rendered_year) != _normalize_year_key(
                base_year
            ):
                _register(variant, rendered_year, rec.source_id)
            if embedded_title_year and _normalize_year_key(
                embedded_title_year
            ) != _normalize_year_key(base_year):
                _register(variant, embedded_title_year, rec.source_id)

        # Register consolidated/yearless legal titles (e.g. Personal Data (Privacy) Ordinance, GDPR)
        if normalize_source_type(rec.source_type or "") == SourceType.LEGISLATION:
            for legal_surface in (rec.short_title.strip(), rec.title.strip()):
                if legal_surface:
                    _register_title_only(legal_surface, rec.source_id)

    sorted_authors = tuple(sorted(all_authors, key=len, reverse=True))
    return _CitationLookup(
        by_author_year={k: tuple(v) for k, v in buckets.items()},
        known_norm_authors=sorted_authors,
        active_ids=frozenset(rec.source_id for rec in active),
        marker_sources=tuple(source_rows),
        referencing_style=canon_style,
        years_by_id={sid: frozenset(yrs) for sid, yrs in years_by_id_mut.items()},
        by_title_only={k: tuple(v) for k, v in title_only_buckets.items()},
    )


_VIS_PAGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?i)(?:\bpp?\.?\s*+({_PAGE_SPAN_CORE})|,\s*+({NON_PAGE_LOCATOR_PAT}))"
)


def _norm_field_page_key(raw_page: str) -> str:
    return _PAGE_RANGE_SEP_RE.sub("-", raw_page.translate(_HYPHEN_TRANS))


def _citation_field_visible_edited(
    items: Sequence[tuple[str, str]],
    vis_clean: str,
    lookup: _CitationLookup,
) -> bool:
    """Return True when a student visibly edited a Word CITATION field away from its hidden instrText."""
    expected_pages = sorted(
        _norm_field_page_key(p) for _, raw_pg in items if (p := sanitize_citation_page(raw_pg))
    )
    page_scan_surface = vis_clean
    if (
        len(items) == 1
        and vis_clean.startswith("(")
        and vis_clean.endswith(")")
        and "cited" in vis_clean.casefold()
    ):
        sec_chk = parse_secondary_citation_clause(vis_clean[1:-1], include_locator=True)
        if sec_chk is not None:
            page_scan_surface = sec_chk[3]
    visible_pages = sorted(
        _norm_field_page_key(p)
        for g_page, g_non_page in _VIS_PAGE_RE.findall(page_scan_surface)
        if (p := sanitize_citation_page(g_page or g_non_page))
    )
    if expected_pages != visible_pages:
        return True

    if (
        vis_clean.startswith("(")
        and vis_clean.endswith(")")
        and "cited" not in vis_clean.casefold()
    ):
        parts = [p.strip() for p in vis_clean[1:-1].split(";") if p.strip()]
        expected_ids = {sid for sid, _ in items}
        expected_years: set[str] = set()
        for sid in expected_ids:
            expected_years.update(lookup.years_by_id.get(sid, ()))
        for row in lookup.marker_sources:
            if str(row.get("id") or "") in expected_ids:
                yr_raw = str(row.get("year") or "").strip()
                if yr_raw:
                    expected_years.add(_normalize_year_key(yr_raw))
        visible_item_count = 0
        for part in parts:
            parsed = _parse_author_years_part(part)
            if parsed is not None:
                author_part, year_pages = parsed
                visible_item_count += len(year_pages)
                for year_part, _pg in year_pages:
                    if expected_years and _normalize_year_key(year_part) not in expected_years:
                        return True
                    resolved = lookup.resolve(author_part, year_part)
                    if resolved is not None and resolved not in expected_ids:
                        return True
                continue
            bare = _BARE_YEAR_PAGE_RE.fullmatch(part)
            if bare is not None:
                visible_item_count += 1
                if expected_years and _normalize_year_key(bare.group("year")) not in expected_years:
                    return True
                continue
            visible_item_count += 1
        if visible_item_count != len(items):
            return True
    return False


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
                        and "cited" in vis_clean.casefold()
                    ):
                        if len(items) == 1:
                            secondary = parse_secondary_citation_clause(
                                vis_clean[1:-1], include_locator=True
                            )
                            if secondary is not None:
                                primary_author, primary_year, primary_locator, _ = secondary
                                prim_tail = f", {primary_locator}" if primary_locator else ""
                                rebuilt.append(
                                    f"[{primary_author}, {primary_year}{prim_tail}, cited in "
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
    has_explicit = False
    for item in lines:
        text = item.text.strip()
        if not text:
            continue
        if _is_explicit_cover_line(
            text,
            cover_values_norm=cover_values_norm,
            cover_labels_norm=cover_labels_norm,
        ):
            has_explicit = True
            continue
        if _MODULE_CODE_LINE_RE.match(text) and len(text.split()) <= 12:
            has_explicit = True
            continue
        # A title line on a cover page is short and does not contain prose sentences or citations.
        if (
            len(text.split()) <= 25
            and ". " not in text
            and "@S" not in text
            and _CITE_ITEM_TAIL_RE.search(text) is None
            and (has_explicit or not text.endswith("."))
        ):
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

    # If the student deleted the References heading, strip trailing compiled reference entries
    # (APA or Harvard) so reference lines never leak into body prose.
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


def _iter_paren_spans(text: str, *, max_inner: int = 400) -> list[tuple[int, int, str]]:
    """Linear-time scan of top-level parenthetical spans (supports 1-level nested parens)."""
    spans: list[tuple[int, int, str]] = []
    n = len(text)
    idx = 0
    while idx < n:
        if text[idx] != "(":
            idx += 1
            continue
        depth = 1
        pos = idx + 1
        valid = True
        while pos < n and depth > 0:
            ch = text[pos]
            if ch == "\n" or (pos - idx) > max_inner + 2:
                valid = False
                break
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            pos += 1
        if valid and depth == 0:
            inner = text[idx + 1 : pos - 1]
            if len(inner) >= 2:
                spans.append((idx, pos, inner))
            idx = pos
        else:
            idx += 1
    return spans


def _clause_floor_before(text: str, p_start: int) -> int:
    """Find start of the current clause before ``p_start`` without breaking on abbreviations/initials."""
    clause_floor = 0
    for sep in _SENTENCE_SPLIT_CHAR_RE.finditer(text, 0, p_start):
        dot_idx = sep.start()
        if text[dot_idx] == ".":
            before = text[max(0, dot_idx - 16) : dot_idx]
            low_before = before.casefold()
            if low_before.endswith(("et al", "et. al")):
                continue
            word_match = re.search(r"([A-Za-z]+)$", before)
            if word_match is not None:
                tok = word_match.group(1)
                if tok.casefold() in _NON_CLAUSE_BREAK_ABBRS:
                    continue
                if len(tok) == 1 and tok.isupper():
                    continue
        clause_floor = sep.end()
    return clause_floor


def _strip_possessive_suffix(phrase: str) -> tuple[str, bool]:
    stripped = phrase.strip()
    if stripped.endswith(("'s", "\u2019s")):
        return stripped[:-2].rstrip(), True
    if len(stripped) >= 2 and stripped.endswith(("'", "\u2019")) and stripped[-2].lower() == "s":
        return stripped[:-1].rstrip(), True
    return stripped, False


def _is_non_citation_author_label(author_part: str, lookup: _CitationLookup) -> bool:
    """True when ``author_part`` is a structural/date/legal label rather than an author."""
    cleaned = _CITE_PREFIX_RE.sub("", author_part.strip()).strip()
    norm = _normalize_author_key(cleaned)
    if not norm:
        return True
    if any(norm == known for known in lookup.known_norm_authors):
        return False
    tokens = [t.strip(".,;:()'\"\u2018\u2019") for t in _fold_diacritics(cleaned).split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return True
    folded = [t.casefold() for t in tokens]
    if all(t in _DATE_MODIFIER_WORDS or t in _STRUCTURAL_LABEL_WORDS for t in folded):
        return True
    has_num_or_code = any(
        t.isdigit()
        or re.fullmatch(r"[a-z]?\d+[a-z]?(?:\.\d+)*", t, re.IGNORECASE) is not None
        or re.fullmatch(r"\d+(?:st|nd|rd|th)", t, re.IGNORECASE) is not None
        or re.fullmatch(r"(?:q[1-4]|h[12]|fy)\d*", t, re.IGNORECASE) is not None
        for t in folded
    )
    if has_num_or_code and any(
        t in _STRUCTURAL_LABEL_WORDS or t in _DATE_MODIFIER_WORDS for t in folded
    ):
        return True
    if has_num_or_code and all(
        t.isdigit() or t in _STRUCTURAL_LABEL_WORDS or t in _DATE_MODIFIER_WORDS or len(t) == 1
        for t in folded
    ):
        return True
    if (
        len(folded) >= 2
        and folded[0] in _STRUCTURAL_LABEL_WORDS
        and (len(folded[1]) == 1 or folded[1] in {"i", "ii", "iii", "iv", "v", "vi"})
    ):
        return True
    if folded[-1] in _LEGAL_INSTRUMENT_NOUNS:
        return True
    return False


def _has_plausible_unrecognized_citation(surface: str, lookup: _CitationLookup) -> bool:
    hits = parse_markers(surface).author_year_hits(lookup.marker_sources)
    if not hits:
        return False
    for hit in hits:
        s = hit.strip()
        if s.startswith("(") and s.endswith(")"):
            parts = [p.strip() for p in s[1:-1].split(";") if p.strip()]
            for part in parts:
                if "cited in" in part.casefold() or "quoted in" in part.casefold():
                    return True
                tail = _CITE_ITEM_TAIL_RE.search(part)
                if tail is None:
                    continue
                author_part = part[: tail.start()].strip()
                if not _is_non_citation_author_label(author_part, lookup):
                    return True
        else:
            paren_idx = s.rfind("(")
            author_part = s[:paren_idx].strip() if paren_idx > 0 else s
            author_clean, _ = _strip_possessive_suffix(author_part)
            if not _is_non_citation_author_label(author_clean, lookup):
                return True
    return False


def _parse_author_years_part(candidate: str) -> tuple[str, list[tuple[str, str]]] | None:
    """Peel one or more ``year[, p. N]`` items from the tail of a citation part."""
    working = candidate.strip()
    items_rev: list[tuple[str, str]] = []
    while working:
        m = _TAIL_YEAR_PAGE_RE.search(working)
        if m is None:
            break
        prefix_rem = working[: m.start()].strip()
        if not prefix_rem:
            break
        items_rev.append((m.group("year").strip(), _extract_tail_locator(m)))
        working = prefix_rem
    if not items_rev:
        return None
    items_rev.reverse()
    return working, items_rev


def _parse_narrative_year_body(inner: str) -> list[tuple[str, str]] | None:
    """Parse ``2022``, ``2022, p. 14``, ``2020, 2022``, ``2020; 2022`` inside narrative parens."""
    cleaned = inner.strip()
    if not cleaned:
        return None
    segments = [seg.strip() for seg in cleaned.split(";") if seg.strip()]
    if not segments:
        return None
    results: list[tuple[str, str]] = []
    for seg in segments:
        bare = _BARE_YEAR_PAGE_RE.fullmatch(seg)
        if bare is not None:
            results.append((bare.group("year").strip(), _extract_tail_locator(bare)))
            continue
        peeled = _parse_author_years_part(seg)
        if peeled is None:
            return None
        first_part, tail_items = peeled
        first_bare = _BARE_YEAR_PAGE_RE.fullmatch(first_part)
        if first_bare is None:
            return None
        results.append((first_bare.group("year").strip(), _extract_tail_locator(first_bare)))
        results.extend(tail_items)
    return results if results else None


def _resolve_author_maybe_the(lookup: _CitationLookup, author: str, year: str) -> str | None:
    sid = lookup.resolve(author, year)
    if sid is None and author.casefold().startswith("the "):
        sid = lookup.resolve(author[4:].strip(), year)
    return sid


def _is_initial_like_token(tok: str) -> bool:
    cleaned = tok.strip(".,;:")
    return bool(cleaned) and len(cleaned) <= 3 and all(ch.isupper() or ch == "." for ch in cleaned)


def _match_narrative_primary_author(
    clause_before: str, primary_year: str
) -> tuple[int, str] | None:
    """Find the primary author phrase immediately before ``(Year, cited in ...)``."""
    stripped_right = clause_before.rstrip()
    if not stripped_right:
        return None
    token_starts = [m.start() for m in re.finditer(r"\S+", stripped_right)]
    if not token_starts:
        return None
    for pos in token_starts[-8:]:
        raw_phrase = stripped_right[pos:].strip()
        if not raw_phrase:
            continue
        words = raw_phrase.split()
        first_clean = words[0].strip(".,;:'\"\u2018\u2019").casefold()
        if first_clean in _NARRATIVE_PARTICIPLE_ADVERB_EXCLUSIONS:
            continue
        if (
            len(words) >= 2
            and first_clean.endswith("ing")
            and words[1].strip(".,;:").casefold() in _NARRATIVE_PREP_AFTER_PARTICIPLE
        ):
            continue
        if words[0].endswith(",") and len(words) >= 2:
            phrase_low = raw_phrase.casefold()
            has_conj = " and " in phrase_low or " & " in phrase_low or "et al" in phrase_low
            second_clean = words[1].strip(".,;:")
            if (
                not has_conj
                and not _is_initial_like_token(words[1])
                and _BARE_GEN_SUFFIX_RE.fullmatch(second_clean) is None
            ):
                continue
        if first_clean in _PROSE_LEAD_STOPWORDS and not _is_corporate_author(raw_phrase):
            continue
        if (
            not raw_phrase[0].isupper()
            and not raw_phrase.startswith(("'", "\u2018", "@", "u/", "r/"))
            and not is_surname_particle(words[0])
        ):
            continue
        cand, _ = _strip_possessive_suffix(raw_phrase)
        if not cand:
            continue
        if parse_secondary_citation_clause(f"{cand}, {primary_year}, cited in @S1") is not None:
            return pos, cand
    return None


def _relink_narrative_secondary_citations(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int, list[str]]:
    quote_spans = _quote_spans(text)
    marker_spans = _bracket_marker_spans(text)
    replacements: list[tuple[int, int, str]] = []
    unrecognized: list[str] = []

    for p_start, p_end, raw_inner in _iter_paren_spans(text):
        if _overlaps_any(quote_spans, p_start, p_end) or _overlaps_any(
            marker_spans, p_start, p_end
        ):
            continue
        inner = raw_inner.strip()
        sec_match = _NARRATIVE_SECONDARY_INNER_RE.match(inner)
        if sec_match is None:
            continue

        clause_floor = _clause_floor_before(text, p_start)
        clause_before = text[clause_floor:p_start]
        primary_year = sec_match.group("primary_year").strip()
        matched_primary = _match_narrative_primary_author(clause_before, primary_year)
        if matched_primary is None:
            continue

        rel_start, primary_author = matched_primary
        abs_start = clause_floor + rel_start
        if _overlaps_any(quote_spans, abs_start, p_end) or _overlaps_any(
            marker_spans, abs_start, p_end
        ):
            continue

        sec_tail = sec_match.group("sec_tail").strip()
        tail_match = _CITE_ITEM_TAIL_RE.search(sec_tail)
        if tail_match is None:
            unrecognized.append(f"{primary_author} ({inner})")
            continue
        sec_author = sec_tail[: tail_match.start()].strip()
        sec_year = tail_match.group("year").strip()
        sec_page = _extract_tail_locator(tail_match)
        if not sec_author or not any(ch.isupper() for ch in sec_author):
            unrecognized.append(f"{primary_author} ({inner})")
            continue

        sid = _resolve_author_maybe_the(lookup, sec_author, sec_year)
        if sid is None:
            unrecognized.append(f"{primary_author} ({inner})")
            continue

        primary_loc = (sec_match.group("primary_loc") or "").strip()
        prim_tail = f", {primary_loc}" if primary_loc else ""
        marker = (
            f"[{primary_author}, {primary_year}{prim_tail}, cited in "
            f"{_format_marker_item(sid, sec_page)}]"
        )
        replacements.append((abs_start, p_end, marker))

    # Also handle "PrimaryAuthor (PrimaryYear), cited in SecondaryAuthor (SecondaryYear[, p. N])".
    for out_m in _OUTSIDE_CITED_IN_RE.finditer(text):
        m_start, m_end = out_m.span()
        if _overlaps_any(quote_spans, m_start, m_end) or _overlaps_any(
            marker_spans, m_start, m_end
        ):
            continue
        clause_floor = _clause_floor_before(text, m_start)
        clause_before = text[clause_floor:m_start]
        primary_year = out_m.group("primary_year").strip()
        matched_primary = _match_narrative_primary_author(clause_before, primary_year)
        if matched_primary is None:
            continue
        rel_start, primary_author = matched_primary
        abs_start = clause_floor + rel_start
        if _overlaps_any(quote_spans, abs_start, m_end) or _overlaps_any(
            marker_spans, abs_start, m_end
        ):
            continue
        sec_author = out_m.group("sec_author").strip()
        sec_year = out_m.group("sec_year").strip()
        sec_page = (
            out_m.group("sec_page")
            or out_m.group("sec_colon_page")
            or out_m.group("sec_non_page")
            or ""
        ).strip()
        sid = _resolve_author_maybe_the(lookup, sec_author, sec_year)
        if sid is None:
            unrecognized.append(text[abs_start:m_end])
            continue
        marker = (
            f"[{primary_author}, {primary_year}, cited in {_format_marker_item(sid, sec_page)}]"
        )
        replacements.append((abs_start, m_end, marker))

    if not replacements:
        return text, 0, unrecognized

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
    return out, len(filtered), unrecognized


def _merge_semicolon_secondary_parts(raw_parts: list[str]) -> list[str]:
    merged: list[str] = []
    for part in raw_parts:
        if (
            merged
            and re.match(r"^(?:as\s+)?(?:cited|quoted)\s+in\s+", part, re.IGNORECASE) is not None
        ):
            merged[-1] = f"{merged[-1]}, {part}"
        else:
            merged.append(part)
    return merged


def _relink_parenthetical_citations(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int, list[str]]:
    quote_spans = _quote_spans(text)
    marker_spans = _bracket_marker_spans(text)
    relinked = 0
    unrecognized: list[str] = []

    replacements: list[tuple[int, int, str]] = []
    for start, end, raw_inner in _iter_paren_spans(text):
        if _overlaps_any(quote_spans, start, end) or _overlaps_any(marker_spans, start, end):
            continue
        inner = raw_inner.strip()
        if not inner:
            continue
        raw_parts = _merge_semicolon_secondary_parts(
            [part.strip() for part in inner.split(";") if part.strip()]
        )
        if not raw_parts:
            continue

        resolved_markers: list[str] = []
        unresolved_parts: list[str] = []
        saw_any_citation = False
        last_author_part: str | None = None

        for part in raw_parts:
            pref_match = _CITE_PREFIX_RE.match(part)
            prefix_text = pref_match.group("prefix") if pref_match is not None else ""
            candidate = part[len(prefix_text) :].strip() if prefix_text else part
            sec_candidate = re.sub(
                r",\s*(?:as\s+cited|as\s+quoted|quoted)\s+in\s+",
                ", cited in ",
                candidate,
                flags=re.IGNORECASE,
            )
            secondary = parse_secondary_citation_clause(sec_candidate, include_locator=True)
            if secondary is not None:
                primary_author, primary_year, primary_locator, sec_tail = secondary
                sec_match = _CITE_ITEM_TAIL_RE.search(sec_tail)
                if sec_match is not None:
                    sec_author = sec_tail[: sec_match.start()].strip()
                    sec_year = sec_match.group("year").strip()
                    sec_page = _extract_tail_locator(sec_match)
                    if sec_author and (
                        any(ch.isupper() for ch in sec_author)
                        or sec_author.startswith(("@", "u/", "r/"))
                    ):
                        saw_any_citation = True
                        last_author_part = None
                        sid = _resolve_author_maybe_the(lookup, sec_author, sec_year)
                        if sid is not None:
                            prim_tail = f", {primary_locator}" if primary_locator else ""
                            resolved_markers.append(
                                f"{primary_author}, {primary_year}{prim_tail}, cited in "
                                f"{_format_marker_item(sid, sec_page)}"
                            )
                            continue
                        unresolved_parts.append(part)
                        continue

            bare_year = _BARE_YEAR_PAGE_RE.fullmatch(candidate)
            if bare_year is not None and last_author_part is not None and not prefix_text:
                saw_any_citation = True
                yr = bare_year.group("year").strip()
                pg = _extract_tail_locator(bare_year)
                sid = _resolve_author_maybe_the(lookup, last_author_part, yr)
                if sid is not None:
                    resolved_markers.append(_format_marker_item(sid, pg))
                else:
                    unresolved_parts.append(f"{last_author_part}, {candidate}")
                continue

            parsed = _parse_author_years_part(candidate)
            if parsed is None:
                # Try yearless consolidated statute e.g. (Personal Data (Privacy) Ordinance, s. 18)
                loc_m = re.search(rf"{_PAGE_TAIL_PAT}\s*+$", candidate, re.IGNORECASE)
                if loc_m is not None:
                    cand_title = candidate[: loc_m.start()].strip()
                    cand_loc = _extract_tail_locator(loc_m)
                else:
                    cand_title = candidate
                    cand_loc = ""
                title_sid = lookup.resolve_title_only(cand_title) if cand_title else None
                if title_sid is not None:
                    saw_any_citation = True
                    last_author_part = None
                    resolved_markers.append(_format_marker_item(title_sid, cand_loc))
                    continue
                last_author_part = None
                unresolved_parts.append(part)
                continue
            author_part, year_pages = parsed
            if not author_part or not (
                any(ch.isupper() for ch in author_part) or author_part.startswith(("@", "u/", "r/"))
            ):
                last_author_part = None
                unresolved_parts.append(part)
                continue

            part_resolved: list[str] = []
            part_unresolved: list[str] = []
            for yr, pg in year_pages:
                sid = _resolve_author_maybe_the(lookup, author_part, yr)
                if sid is not None:
                    part_resolved.append(_format_marker_item(sid, pg))
                else:
                    if pg and is_non_page_locator(pg):
                        page_sfx = f", {pg}"
                    elif pg and _PAGE_RANGE_SEP_RE.search(pg) is None:
                        page_sfx = f", p. {pg}"
                    elif pg:
                        page_sfx = f", pp. {pg}"
                    else:
                        page_sfx = ""
                    part_unresolved.append(f"{yr}{page_sfx}")

            if part_resolved:
                saw_any_citation = True
                last_author_part = author_part
                resolved_markers.extend(part_resolved)
                if part_unresolved:
                    unresolved_parts.append(f"{author_part}, {', '.join(part_unresolved)}")
            else:
                last_author_part = None
                if not _is_non_citation_author_label(author_part, lookup):
                    saw_any_citation = True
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
            if _has_plausible_unrecognized_citation(kept, lookup):
                unrecognized.append(kept)
        else:
            full_surface = text[start:end]
            if _has_plausible_unrecognized_citation(full_surface, lookup):
                unrecognized.append(full_surface)

    if not replacements:
        return text, relinked, unrecognized

    out = text
    for start, end, repl in reversed(replacements):
        out = out[:start] + repl + out[end:]
    return out, relinked, unrecognized


def _match_preceding_author(
    clause_before: str,
    years: Sequence[str],
    lookup: _CitationLookup,
) -> tuple[int, tuple[str, ...], bool] | None:
    """Find the longest trailing author phrase in ``clause_before`` resolving all ``years``."""
    stripped_right = clause_before.rstrip()
    if not stripped_right or not years:
        return None

    token_starts = [m.start() for m in re.finditer(r"\S+", stripped_right)]
    if not token_starts:
        return None
    candidate_starts = token_starts[-14:]

    for pos in candidate_starts:
        phrase = stripped_right[pos:].strip()
        if not phrase:
            continue
        first_tok = phrase.split()[0]
        if (
            not phrase[0].isupper()
            and not phrase.startswith(("'", "\u2018", "@", "u/", "r/"))
            and not is_surname_particle(first_tok)
        ):
            continue
        clean_phrase, is_possessive = _strip_possessive_suffix(phrase)
        if not clean_phrase:
            continue
        resolved_ids: list[str] = []
        for yr in years:
            sid = lookup.resolve(clean_phrase, yr)
            if sid is None:
                resolved_ids = []
                break
            resolved_ids.append(sid)
        if resolved_ids:
            return pos, tuple(resolved_ids), is_possessive
    return None


def _relink_narrative_citations(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int]:
    quote_spans = _quote_spans(text)
    marker_spans = _bracket_marker_spans(text)
    replacements: list[tuple[int, int, str]] = []
    relinked_count = 0

    for p_start, p_end, inner in _iter_paren_spans(text, max_inner=120):
        if _overlaps_any(quote_spans, p_start, p_end) or _overlaps_any(
            marker_spans, p_start, p_end
        ):
            continue
        year_pages = _parse_narrative_year_body(inner)
        if year_pages is None:
            continue

        clause_floor = _clause_floor_before(text, p_start)
        clause_before = text[clause_floor:p_start]
        matched = _match_preceding_author(clause_before, [yr for yr, _ in year_pages], lookup)
        if matched is None:
            continue

        rel_author_start, sids, is_possessive = matched
        abs_author_start = clause_floor + rel_author_start
        if _overlaps_any(quote_spans, abs_author_start, p_end) or _overlaps_any(
            marker_spans, abs_author_start, p_end
        ):
            continue

        if len(year_pages) == 1 and not year_pages[0][1] and not is_possessive:
            replacements.append((abs_author_start, p_end, f"@{sids[0]}"))
        else:
            formatted = [
                _format_marker_item(sid, pg) for sid, (_, pg) in zip(sids, year_pages, strict=True)
            ]
            # Drop trailing "[ABBR]" from prose before replacing "(2023, p. 5)" -> "[@S11, p. 5]"
            author_slice = text[abs_author_start:p_start]
            bracket_abbr = _TRAILING_ORG_BRACKET_ACRONYM_RE.search(author_slice.rstrip())
            replace_start = (
                abs_author_start + bracket_abbr.start() + 1
                if bracket_abbr is not None and not is_possessive
                else p_start
            )
            replacements.append((replace_start, p_end, "[" + "; ".join(formatted) + "]"))
        relinked_count += len(sids)

    if not replacements:
        return text, 0

    replacements.sort(key=lambda item: item[0])
    filtered: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, repl in replacements:
        if start < last_end:
            continue
        filtered.append((start, end, repl))
        last_end = end

    if len(filtered) != len(replacements):
        # Recompute relinked count if any overlap was dropped.
        relinked_count = sum(max(1, repl.count("@S")) for _, _, repl in filtered)

    out = text
    for start, end, repl in reversed(filtered):
        out = out[:start] + repl + out[end:]
    return out, relinked_count


def _relink_narrative_group_first_mentions(
    text: str,
    lookup: _CitationLookup,
) -> tuple[str, int]:
    """Re-link first-mention narrative group citations like ``World Health Organization (WHO, 2023)`` or ``Australian Bureau of Statistics (ABS 2005)``."""
    quote_spans = _quote_spans(text)
    marker_spans = _bracket_marker_spans(text)
    replacements: list[tuple[int, int, str]] = []

    for p_start, p_end, raw_inner in _iter_paren_spans(text, max_inner=120):
        if _overlaps_any(quote_spans, p_start, p_end) or _overlaps_any(
            marker_spans, p_start, p_end
        ):
            continue
        inner = raw_inner.strip()
        if ";" in inner or "cited" in inner.casefold():
            continue
        parsed = _parse_author_years_part(inner)
        if parsed is None:
            continue
        abbr_part, year_pages = parsed
        if len(year_pages) != 1 or not abbr_part:
            continue
        yr, pg = year_pages[0]
        abbr_sid = _resolve_author_maybe_the(lookup, abbr_part, yr)
        if abbr_sid is None:
            continue

        clause_floor = _clause_floor_before(text, p_start)
        clause_before = text[clause_floor:p_start]
        matched = _match_preceding_author(clause_before, [yr], lookup)
        if matched is None:
            continue
        rel_start, sids, is_possessive = matched
        if len(sids) != 1 or sids[0] != abbr_sid:
            continue
        abs_start = clause_floor + rel_start
        if _overlaps_any(quote_spans, abs_start, p_end) or _overlaps_any(
            marker_spans, abs_start, p_end
        ):
            continue
        if not pg and not is_possessive:
            replacements.append((abs_start, p_end, f"@{abbr_sid}"))
        else:
            replacements.append((p_start, p_end, f"[{_format_marker_item(abbr_sid, pg)}]"))

    if not replacements:
        return text, 0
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
    step0, relinked_narr_sec, unrec_sec = _relink_narrative_secondary_citations(text, lookup)
    step0b, relinked_group_first = _relink_narrative_group_first_mentions(step0, lookup)
    step1, relinked_paren, unrecognized = _relink_parenthetical_citations(step0b, lookup)
    step2, relinked_narr = _relink_narrative_citations(step1, lookup)

    for hit in unrec_sec:
        if hit not in unrecognized:
            unrecognized.append(hit)

    # Record any remaining author-year citations outside direct quotes so Gate 1 matches our report.
    quote_spans = _quote_spans(step2)
    masked_quotes = list(step2)
    for left, right in quote_spans:
        for idx in range(left, right):
            masked_quotes[idx] = " "
    remaining_hits = parse_markers("".join(masked_quotes)).author_year_hits(lookup.marker_sources)
    for hit in remaining_hits:
        if hit not in unrecognized and _has_plausible_unrecognized_citation(hit, lookup):
            unrecognized.append(hit)

    return (
        step2,
        relinked_narr_sec + relinked_group_first + relinked_paren + relinked_narr,
        unrecognized,
    )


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
    referencing_style: str | None = None,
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

    active_style = normalize_essay_style(
        referencing_style
        if referencing_style is not None
        else (contract.referencing_style if contract is not None else None)
    )
    lookup = _build_citation_lookup(evidence, referencing_style=active_style)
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
