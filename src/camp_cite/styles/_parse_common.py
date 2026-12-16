"""Shared linear-time citation and reference parsing helpers for author-date style plugins.

All regular expressions in this module use bounded windows or possessive quantifiers
to guarantee strictly linear O(n) matching with zero catastrophic backtracking.
DOI and host checks exclusively use ``camp_cite.identifiers`` and ``urlsplit().hostname``.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from camp_cite.coerce import MAX_CONTRIBUTOR_COUNT
from camp_cite.identifiers import (
    canonical_doi,
    canonical_url,
    is_doi_url,
    normalize_arxiv_id,
    strip_trailing_url_punct,
)
from camp_cite.model import (
    CitationCluster,
    CitationItem,
    Contributor,
    FieldProvenance,
    Locator,
    ParseCandidate,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
)
from camp_cite.names import (
    AUTHOR_PARTICLES,
    ET_AL_TAIL,
    GENERATIONAL_SUFFIXES,
    KNOWN_ORGANISATIONS,
    fold_sort_text,
    is_organisation_name,
    split_natural_person_parts,
)
from camp_cite.pages import ROMAN_PAGE_PATTERN, parse_locator

# ---------------------------------------------------------------------------
# Strictly linear-time regexes (bounded windows & possessive quantifiers)
# ---------------------------------------------------------------------------

PAGE_SPAN_PATTERN: Final[str] = (
    rf"(?:[A-Za-z]?\d{{1,5}}(?:\s*+[-\u2013\u2014]\s*+[A-Za-z]?\d{{1,5}})?"
    rf"|{ROMAN_PAGE_PATTERN}(?:\s*+[-\u2013\u2014]\s*+{ROMAN_PAGE_PATTERN})?)"
)

_PAREN_WINDOW_RE: Final[re.Pattern[str]] = re.compile(r"\(([^()]{3,240})\)")
_YEAR_CORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)((?:(?:ca\.\s++)?(?:1[5-9]\d{2}|20\d{2})/)?(?:1[5-9]\d{2}|20\d{2})[a-z]?)(?!\d)"
    r"|\b(n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_NARRATIVE_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?P<abbr>[A-Z][A-Z0-9&.\-]{1,15}),\s*+)?"
    r"(?P<year>(?:(?:(?i:ca\.)\s++)?(?:1[5-9]\d{2}|20\d{2})/)?(?:1[5-9]\d{2}|20\d{2})[a-z]?|(?i:n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s*+[a-z])?|forthcoming(?:\s++[a-z])?))"
    r"(?![A-Za-z0-9])",
)
_SECONDARY_CONNECTOR_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(as\s++)?cited\s++in\b",
    re.IGNORECASE,
)
_CITATION_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(see\s++also|see|e\.g\.,?|cf\.|compare|for\s++example,?|also|quoted\s++in)\s++",
    re.IGNORECASE,
)
_ET_AL_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.?", re.IGNORECASE)
_TRAILING_ET_AL_RE: Final[re.Pattern[str]] = re.compile(r"\bet[ \t\u00a0]++al\.$", re.IGNORECASE)
_STATUTE_LOCATOR_VAL: Final[str] = rf"(?:[A-Za-z]?\d[A-Za-z0-9.]{{0,18}}|{ROMAN_PAGE_PATTERN})"
_LOCATOR_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    rf"^(?:pp?\.\s*+{PAGE_SPAN_PATTERN}"
    r"|(?:paras?\.?|paragraphs?)\s*+\d{1,5}(?:\s*+[-\u2013\u2014]\s*+\d{1,5})?"
    r"|(?:chs?\.?|chapters?)\s*+\d{1,4}(?:\s*+[-\u2013\u2014]\s*+\d{1,4})?"
    r"|(?:secs?\.?|sections?)\s*+[\d.]{1,12}(?:\s*+[-\u2013\u2014]\s*+[\d.]{1,12})?"
    rf"|(?:§{{1,2}}|ss?\.|arts?\.|articles?|cls?\.|clauses?|schs?\.|schedules?)\s*+{_STATUTE_LOCATOR_VAL}(?:\s*+[-\u2013\u2014]\s*+{_STATUTE_LOCATOR_VAL})?"
    r"|(?:Table|Tables|Figure|Figures|Fig\.?|Figs\.?)\s++[A-Za-z0-9.]{1,12}(?:\s*+[-\u2013\u2014]\s*+[A-Za-z0-9.]{1,12})?"
    r"|(?:lines?|ll?\.)\s*+\d{1,5}(?:\s*+[-\u2013\u2014]\s*+\d{1,5})?"
    r"|\d{1,2}:\d{2}(?::\d{2})?(?:\s*+[-\u2013\u2014]\s*+\d{1,2}:\d{2}(?::\d{2})?)?)$",
    re.IGNORECASE,
)
_WORD_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z\u00C0-\u024F'\u2019-]{2,40}")
_INITIALS_ONLY_RE: Final[re.Pattern[str]] = re.compile(r"^(?:[A-Z]\.?\s*+){1,4}$")
_LEADING_INITIALS_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:[A-Z]\.(?:[-\u2010\u2011][A-Z]\.)?\s++)+(?=[A-Za-z\u00C0-\u024F])"
    r"|(?:[A-Z](?:[-\u2010\u2011][A-Z])?\s++)+(?=[A-Z\u00C0-\u024F][a-z\u00C0-\u024F]))"
)
_CASE_NO_QUAL_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+No\.?\s++\d{1,3}\s*+\)", re.IGNORECASE
)
_JURIS_TAIL_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"^\(\s*+(?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT|UK|HK|US|EU|CN)\s*+\)",
    re.IGNORECASE,
)
_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?)"
    r"(?:,\s*+([^()]{1,40}))?\s*+\)",
    re.IGNORECASE,
)
_YEAR_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})([a-z]?)$")
_ORIG_YEAR_PAIR_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s++)?(?:1[5-9]\d{2}|20\d{2})/((?:1[5-9]\d{2}|20\d{2}))([a-z]?)$"
)
_STATUS_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"[-\s]([a-z])$")
_ND_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:n\.d\.(?:[-\s]?([a-z]))?|n\.d|no date(?:[-\s]([a-z]))?)$"
)
_INITIALS_OR_STACKED_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[A-Z]\.?(?:[-\u2010\u2011][A-Z]\.?)?\s*+){1,5}$"
)
_LEGAL_INSTRUMENT_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "Act",
        "Law",
        "Code",
        "Regulation",
        "Regulations",
        "Ordinance",
        "Bill",
        "Directive",
        "Treaty",
        "Charter",
        "Convention",
        "Statute",
        "Constitution",
    }
)
_MONTH_DAY_US_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z]{3,10})\.?\s++(\d{1,2})(?:,\s*+(\d{4}))?$",
)
_DAY_MONTH_UK_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,2})\s++([A-Za-z]{3,10})\.?(?:\s++(\d{4}))?$",
)
_MONTH_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]{3,10})\.?\s++(\d{4})$")
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ANGLE_URL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"<(https?://[^\s<>\"']{4,300})>",
    re.IGNORECASE,
)
_URL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>\"']{4,300}", re.IGNORECASE)
_DOI_PREFIX_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"\bdoi:\s*+(10\.\d{4,9}/[^\s<>\"']{1,200})",
    re.IGNORECASE,
)
_TRAILING_ED_ROLE_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*+\(\s*+eds?\.?\s*+\)\s*+\.?$",
    re.IGNORECASE,
)
_ELLIPSIS_SPLIT_RE: Final[re.Pattern[str]] = re.compile(
    r",?\s*+(?:\.\.\.|\.\s++\.\s++\.|\u2026)\s*+(?:&\s*+)?"
)
_AUTHOR_JOIN_RE: Final[re.Pattern[str]] = re.compile(r",?\s++(?:&|and)\s++")
_PLACEHOLDER_BRACKET_RE: Final[re.Pattern[str]] = re.compile(
    r"\[missing[^\]]{0,60}\]", re.IGNORECASE
)
_TRAILING_ORG_ABBR_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:@[^\s\]]{1,60}|[ur]/[A-Za-z0-9_-]{1,60}|[A-Z][A-Z0-9&.-]{1,15}|[^\]\n]{1,120})\]$"
)

_MONTH_MAP: Final[dict[str, int]] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_ARXIV_HOSTS: Final[frozenset[str]] = frozenset({"arxiv.org", "www.arxiv.org"})
_PREPRINT_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "arxiv.org",
        "www.arxiv.org",
        "biorxiv.org",
        "www.biorxiv.org",
        "medrxiv.org",
        "www.medrxiv.org",
        "psyarxiv.com",
        "osf.io",
        "ssrn.com",
        "papers.ssrn.com",
    }
)
_PREPRINT_REPOS: Final[frozenset[str]] = frozenset(
    {"arxiv", "biorxiv", "medrxiv", "psyarxiv", "ssrn", "osf preprints", "chemrxiv", "socarxiv"}
)

_NON_AUTHOR_FIRST_WORDS: Final[frozenset[str]] = frozenset(
    {
        "in",
        "since",
        "from",
        "around",
        "about",
        "during",
        "between",
        "circa",
        "ca",
        "born",
        "died",
        "founded",
        "est",
        "aged",
        "until",
        "before",
        "after",
        "by",
        "for",
        "of",
        "on",
        "at",
        "to",
        "over",
        "under",
        "near",
        "through",
        "figure",
        "fig",
        "table",
        "section",
        "chapter",
        "appendix",
        "appendices",
        "annex",
        "phase",
        "stage",
        "step",
        "version",
        "page",
        "pp",
        "gdp",
        "budget",
        "survey",
        "report",
        "act",
        "policy",
        "strategy",
        "model",
        "framework",
        "theory",
        "hypothesis",
        "example",
        "data",
        "evidence",
        "research",
        "study",
        "review",
        "results",
        "result",
        "conclusion",
        "conclusions",
        "introduction",
        "discussion",
        "methods",
        "methodology",
        "abstract",
        "summary",
        "analysis",
        "findings",
        "finding",
        "overview",
        "background",
        "context",
        "plan",
        "draft",
        "chart",
        "graph",
        "box",
        "note",
        "part",
        "unit",
        "term",
        "level",
        "band",
        "group",
        "sample",
        "period",
        "decade",
        "century",
        "year",
        "years",
        "the",
        "this",
        "that",
        "these",
        "those",
        "a",
        "an",
        "and",
        "or",
        "but",
        "as",
        "if",
        "when",
        "while",
        "where",
        "with",
        "without",
        "winter",
        "summer",
        "spring",
        "autumn",
        "fall",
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
    }
)

_NARRATIVE_LEADIN_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "however",
        "moreover",
        "furthermore",
        "therefore",
        "additionally",
        "finally",
        "similarly",
        "indeed",
        "instead",
        "nevertheless",
        "nonetheless",
        "consequently",
        "specifically",
        "notably",
        "importantly",
        "interestingly",
        "alternatively",
        "meanwhile",
        "overall",
        "first",
        "second",
        "third",
        "both",
        "although",
        "while",
        "whereas",
        "because",
        "since",
        "when",
        "where",
        "after",
        "before",
        "unlike",
        "like",
        "according",
        "as",
        "in",
        "on",
        "for",
        "see",
        "also",
        "even",
        "only",
        "still",
        "thus",
        "hence",
        "yet",
        "but",
        "and",
        "or",
    }
)

_ORG_CONNECTOR_WORDS: Final[frozenset[str]] = frozenset(
    {"of", "for", "the", "on", "in", "at", "to", "by", "from", "and", "&"}
)

_STRONG_ORG_EXT_WORDS: Final[frozenset[str]] = frozenset(
    {
        "academy",
        "administration",
        "agency",
        "assembly",
        "association",
        "authority",
        "bank",
        "board",
        "bureau",
        "cabinet",
        "campaign",
        "center",
        "centers",
        "centre",
        "centres",
        "chamber",
        "church",
        "college",
        "commission",
        "committee",
        "confederation",
        "congress",
        "council",
        "court",
        "department",
        "directorate",
        "executive",
        "faculty",
        "federation",
        "foundation",
        "fund",
        "government",
        "health",
        "house",
        "institute",
        "institution",
        "league",
        "library",
        "ministry",
        "museum",
        "office",
        "organisation",
        "organization",
        "panel",
        "parliament",
        "program",
        "programme",
        "royal",
        "school",
        "secretary",
        "senate",
        "service",
        "society",
        "state",
        "states",
        "statistics",
        "survey",
        "treasury",
        "trust",
        "union",
        "university",
    }
)

_PROSE_CLAUSE_MARKERS: Final[tuple[str, ...]] = (
    " was ",
    " were ",
    " is ",
    " are ",
    " rose ",
    " fell ",
    " had ",
    " have ",
    " has ",
    " changed ",
    " alone",
    " percent",
    "%",
    "=",
    "<",
    ">",
)

_ABBREV_ENDINGS: Final[tuple[str, ...]] = (
    "ed.",
    "eds.",
    "vol.",
    "vols.",
    "no.",
    "nos.",
    "p.",
    "pp.",
    "trans.",
    "al.",
    "dr.",
    "mr.",
    "mrs.",
    "ms.",
    "prof.",
    "st.",
    "u.s.",
    "u.k.",
    "n.d.",
    "jr.",
    "sr.",
    "inc.",
    "ltd.",
    "co.",
    "dept.",
    "univ.",
    "rev.",
    "suppl.",
    "pt.",
    "ch.",
    "sec.",
)


# ---------------------------------------------------------------------------
# Quoted-Span Scanner (O(n), skips "..." and “...”)
# ---------------------------------------------------------------------------


def find_double_quoted_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Return non-overlapping ``(start, end)`` spans enclosed in ``"..."`` or ``“...”``.

    Strictly linear O(n) scan; resets at newlines so an unclosed quote never swallows
    subsequent paragraphs.
    """
    spans: list[tuple[int, int]] = []
    n = len(text)
    curly_open: int | None = None
    straight_open: int | None = None

    for idx, ch in enumerate(text):
        if ch == "\n":
            curly_open = None
            straight_open = None
            continue
        if ch == "\u201c":  # “
            if curly_open is None:
                curly_open = idx
            continue
        if ch == "\u201d":  # ”
            if curly_open is not None:
                spans.append((curly_open, idx + 1))
                curly_open = None
            continue
        if ch == '"':
            if straight_open is None:
                prev_ch = text[idx - 1] if idx > 0 else ""
                next_ch = text[idx + 1] if idx + 1 < n else ""
                can_open = (idx == 0 or prev_ch in " \t([{\u2013\u2014:,;") and bool(
                    next_ch and not next_ch.isspace() and next_ch != ")"
                )
                if can_open:
                    straight_open = idx
            else:
                spans.append((straight_open, idx + 1))
                straight_open = None

    spans.sort()
    return tuple(spans)


def is_strictly_inside_quotes(
    start: int,
    end: int,
    quote_spans: Sequence[tuple[int, int]],
) -> bool:
    """True when ``(start, end)`` falls strictly inside any double-quoted span (O(log Q))."""
    if not quote_spans:
        return False
    idx = bisect_right(quote_spans, (start, -1))
    if idx == 0:
        return False
    q_start, q_end = quote_spans[idx - 1]
    return q_start < start and end <= q_end


# ---------------------------------------------------------------------------
# Date, Provenance, and Identifier Helpers
# ---------------------------------------------------------------------------


def normalize_year_token(raw: str) -> tuple[str, str, int | None, str]:
    """Return ``(year_norm, status, year_int, year_suffix)`` from a raw year/status token."""
    low = " ".join(raw.strip().casefold().split())
    if low.startswith(("n.d", "no date")):
        m_nd = _ND_SUFFIX_RE.fullmatch(low)
        if m_nd is not None:
            suf = m_nd.group(1) or m_nd.group(2) or ""
        else:
            m_suf = _STATUS_SUFFIX_RE.search(low)
            suf = m_suf.group(1) if m_suf else ""
        return (f"nd{suf}", "no_date", None, suf)
    if low.startswith("in press"):
        m_suf = _STATUS_SUFFIX_RE.search(low)
        suf = m_suf.group(1) if m_suf else ""
        return (f"inpress{suf}", "in_press", None, suf)
    if low.startswith("forthcoming"):
        m_suf = _STATUS_SUFFIX_RE.search(low)
        suf = m_suf.group(1) if m_suf else ""
        return (f"forthcoming{suf}", "forthcoming", None, suf)
    m_orig = _ORIG_YEAR_PAIR_RE.fullmatch(low)
    if m_orig is not None:
        yr_str, suf = m_orig.group(1), m_orig.group(2)
        return (f"{yr_str}{suf}", "dated", int(yr_str), suf)
    m_yr = _YEAR_SUFFIX_RE.fullmatch(low)
    if m_yr is not None:
        yr_str, suf = m_yr.group(1), m_yr.group(2)
        return (f"{yr_str}{suf}", "dated", int(yr_str), suf)
    return (low, "dated", None, "")


def parse_date_paren_content(
    year_token: str,
    extra_part: str = "",
) -> tuple[PartialDate, str, str]:
    """Parse date inside ``(...)`` into ``(PartialDate, year_suffix, year_norm)``."""
    year_norm, status, year_int, year_suffix = normalize_year_token(year_token)
    if status == "no_date":
        return (PartialDate(status="no_date", raw=year_token.strip()), year_suffix, year_norm)
    if status == "in_press":
        return (PartialDate(status="in_press", raw="in press"), year_suffix, year_norm)
    if status == "forthcoming":
        return (PartialDate(status="forthcoming", raw="forthcoming"), year_suffix, year_norm)

    month: int | None = None
    day: int | None = None
    season: str | None = None
    extra = extra_part.strip(" .,")
    if extra:
        m_us = _MONTH_DAY_US_RE.fullmatch(extra)
        m_uk = _DAY_MONTH_UK_RE.fullmatch(extra)
        if m_us is not None:
            month = _MONTH_MAP.get(m_us.group(1).casefold())
            day_val = int(m_us.group(2))
            if 1 <= day_val <= 31:
                day = day_val
        elif m_uk is not None:
            day_val = int(m_uk.group(1))
            month = _MONTH_MAP.get(m_uk.group(2).casefold())
            if 1 <= day_val <= 31:
                day = day_val
        else:
            m_only = _MONTH_MAP.get(extra.rstrip(".").casefold())
            if m_only is not None:
                month = m_only
            elif extra.casefold() in {"spring", "summer", "autumn", "fall", "winter"}:
                season = extra

    return (
        PartialDate(
            year=year_int,
            month=month,
            day=day,
            season=season,
            status="published",
        ),
        year_suffix,
        year_norm,
    )


def parse_accessed_date(raw: str) -> PartialDate | None:
    """Parse UK (``14 May 2024``), US (``May 14, 2024``), or ISO accessed date."""
    cleaned = " ".join(raw.strip(" .,)").split())
    if not cleaned:
        return None
    m_iso = _ISO_DATE_RE.fullmatch(cleaned)
    if m_iso is not None:
        mo, dy = int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            return PartialDate(year=int(m_iso.group(1)), month=mo, day=dy, status="published")
    m_uk = _DAY_MONTH_UK_RE.fullmatch(cleaned)
    if m_uk is not None and m_uk.group(3):
        dy = int(m_uk.group(1))
        mo = _MONTH_MAP.get(m_uk.group(2).casefold()) or 0
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            return PartialDate(year=int(m_uk.group(3)), month=mo, day=dy, status="published")
    m_us = _MONTH_DAY_US_RE.fullmatch(cleaned)
    if m_us is not None and m_us.group(3):
        mo = _MONTH_MAP.get(m_us.group(1).casefold()) or 0
        dy = int(m_us.group(2))
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            return PartialDate(year=int(m_us.group(3)), month=mo, day=dy, status="published")
    m_my = _MONTH_YEAR_RE.fullmatch(cleaned)
    if m_my is not None:
        mo = _MONTH_MAP.get(m_my.group(1).casefold()) or 0
        if 1 <= mo <= 12:
            return PartialDate(year=int(m_my.group(2)), month=mo, status="published")
    return PartialDate(raw=cleaned, status="published")


def url_hostname(url: str) -> str:
    """Return lowercased hostname via ``urlsplit``, or empty string on invalid URL."""
    try:
        return (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def extract_doi_or_url(raw_token: str) -> tuple[str, str, str]:
    """Classify a candidate locator string into ``(doi, url, arxiv_id)``.

    Uses strict ``is_doi_url`` / ``canonical_doi`` / ``canonical_url`` / ``urlsplit``
    host checks — NEVER substring checks on ``doi.org/``.
    """
    cleaned = strip_trailing_url_punct(raw_token)
    if not cleaned:
        return ("", "", "")

    if is_doi_url(cleaned):
        # Preserve original suffix casing after strict canonical validation.
        if canonical_doi(cleaned):
            parsed = urlsplit(cleaned if "://" in cleaned else f"https://{cleaned}")
            doi_display = strip_trailing_url_punct(parsed.path.lstrip("/"))
            if canonical_doi(doi_display):
                return (doi_display, "", "")
        return ("", "", "")

    m_doi = _DOI_PREFIX_TOKEN_RE.search(cleaned)
    if m_doi is not None:
        cand = strip_trailing_url_punct(m_doi.group(1))
        if canonical_doi(cand):
            return (cand, "", "")

    if cleaned.casefold().startswith("10."):
        cand = strip_trailing_url_punct(cleaned)
        if canonical_doi(cand):
            return (cand, "", "")

    norm_url = canonical_url(cleaned)
    if norm_url:
        host = url_hostname(norm_url)
        arxiv_id = normalize_arxiv_id(norm_url) if host in _ARXIV_HOSTS else ""
        return ("", norm_url, arxiv_id)

    return ("", "", "")


def is_preprint_url_or_repo(url: str, repo_name: str) -> bool:
    """True when URL hostname or repository name identifies a known preprint server."""
    if url and url_hostname(url) in _PREPRINT_HOSTS:
        return True
    return repo_name.strip().casefold() in _PREPRINT_REPOS


def tag_parsed_provenance(card: SourceCard) -> SourceCard:
    """Tag every populated bibliographic field on ``card`` with ``FieldProvenance.PARSED_REFERENCE``."""
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    checks: tuple[tuple[str, bool], ...] = (
        ("source_type", card.source_type != SourceType.OTHER),
        ("authors", bool(card.authors)),
        ("editors", bool(card.editors)),
        ("translators", bool(card.translators)),
        ("published_date", card.published_date is not None),
        ("accessed_date", card.accessed_date is not None),
        ("original_date", card.original_date is not None),
        ("title", bool(card.title.strip())),
        ("subtitle", bool(card.subtitle.strip())),
        ("container_title", bool(card.container_title.strip())),
        ("volume", bool(card.volume.strip())),
        ("issue", bool(card.issue.strip())),
        ("pages", bool(card.pages.strip())),
        ("article_number", bool(card.article_number.strip())),
        ("edition", bool(card.edition.strip())),
        ("publisher", bool(card.publisher.strip())),
        ("publisher_place", bool(card.publisher_place.strip())),
        ("institution", bool(card.institution.strip())),
        ("genre", bool(card.genre.strip())),
        ("report_number", bool(card.report_number.strip())),
        ("archive", bool(card.archive.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
        ("arxiv_id", bool(card.arxiv_id.strip())),
    )
    for key, present in checks:
        if present:
            prov[key] = FieldProvenance.PARSED_REFERENCE
    return replace(card, field_provenance=prov)


# ---------------------------------------------------------------------------
# Reference Sentence Splitting & Author / Editor Parsers
# ---------------------------------------------------------------------------


def split_reference_sentences(text: str) -> list[str]:
    """Split a reference body into sentences without breaking on bibliographic abbreviations."""
    s = text.strip()
    if not s:
        return []
    out: list[str] = []
    start = 0
    n = len(s)
    paren_depth = 0
    bracket_depth = 0
    i = 0
    while i < n:
        ch = s[i]
        if ch == "(":
            paren_depth += 1
        elif ch == ")" and paren_depth > 0:
            paren_depth -= 1
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]" and bracket_depth > 0:
            bracket_depth -= 1
        elif (
            paren_depth == 0
            and bracket_depth == 0
            and ch in ".!?"
            and (i + 1 == n or s[i + 1].isspace())
        ):
            is_abbrev = False
            if ch == ".":
                win_start = max(start, i - 24)
                tail_win = s[win_start : i + 1]
                low_win = tail_win.casefold()
                last_word = low_win.rsplit(None, 1)[-1] if low_win else ""
                if last_word in _ABBREV_ENDINGS or any(
                    low_win.endswith(f" {abbr}") for abbr in _ABBREV_ENDINGS
                ):
                    is_abbrev = True
                # Single capital initial like "A." or "J." before surname/next initial
                elif (
                    len(tail_win) >= 2
                    and tail_win[-2].isalpha()
                    and tail_win[-2].isupper()
                    and (i - start == 1 or s[i - 2] in " .-(")
                ):
                    is_abbrev = True
                # Numbered abbreviation like "No." or "Vol."
                elif last_word.endswith(("vol.", "no.", "ed.", "eds.", "pp.", "p.")):
                    is_abbrev = True
            if not is_abbrev:
                segment = s[start : i + 1].strip()
                clean_seg = segment.rstrip(".") if ch == "." else segment
                if clean_seg:
                    out.append(clean_seg)
                j = i + 1
                while j < n and s[j].isspace():
                    j += 1
                start = j
                i = j
                continue
        i += 1
    tail = s[start:].strip().rstrip(".")
    if tail:
        out.append(tail)
    return out


def _split_given_and_dropping_particle(token: str) -> tuple[str, str]:
    """Split trailing lowercase dropping particle(s) off a given-name/initials token (e.g. ``C de``)."""
    t = token.strip()
    if not t:
        return ("", "")
    words = t.split()
    cut = len(words)
    while cut > 1 and words[cut - 1].islower() and words[cut - 1] in AUTHOR_PARTICLES:
        cut -= 1
    if cut < len(words):
        return (" ".join(words[:cut]), " ".join(words[cut:]))
    return (t, "")


def _looks_like_initials_only(token: str) -> bool:
    given_core, _dp = _split_given_and_dropping_particle(token)
    if not given_core:
        return False
    return _INITIALS_OR_STACKED_RE.fullmatch(given_core) is not None


def _looks_like_initials_or_given(token: str) -> bool:
    given_core, _dp = _split_given_and_dropping_particle(token)
    if not given_core:
        return False
    # Dotted or undotted initials: A. / A.B. / A. B. / J.-P. / JA / C (with optional dropping particle)
    if _INITIALS_OR_STACKED_RE.fullmatch(given_core):
        return True
    # Natural given name(s) without trailing punctuation (1-3 words)
    words = given_core.split()
    if 1 <= len(words) <= 3 and all(w[0].isupper() for w in words if w):
        return True
    return False


def _strip_particles_for_key(folded: str) -> str:
    parts = folded.split()
    idx = 0
    while idx < len(parts) - 1 and parts[idx] in AUTHOR_PARTICLES:
        idx += 1
    return " ".join(parts[idx:]) if parts else folded


def strip_possessive_suffix(text: str) -> tuple[str, str]:
    """Split a trailing English possessive suffix (``'s``, ``’s``, ``s'``, ``s’``) from ``text``."""
    if len(text) >= 3 and text[-2:] in {"'s", "\u2019s", "'S", "\u2019S"} and text[-3].isalpha():
        return (text[:-2], text[-2:])
    if len(text) >= 2 and text[-1] in {"'", "\u2019"} and text[-2].lower() == "s":
        return (text[:-1], text[-1:])
    return (text, "")


def lead_author_key(author_text: str) -> str:
    """Compute a folded surname or organisation key for citation-to-reference matching."""
    cleaned = _ET_AL_RE.sub("", author_text).strip(" ,.;:")
    if not cleaned:
        return ""
    cleaned = _TRAILING_ORG_ABBR_RE.sub("", cleaned).strip(" ,.;:")
    if len(cleaned) >= 2 and (
        (cleaned[0] in ("'", "\u2018") and cleaned[-1] in ("'", "\u2019"))
        or (cleaned[0] in ('"', "\u201c") and cleaned[-1] in ('"', "\u201d"))
    ):
        cleaned = cleaned[1:-1].strip(" ,.;:")
    if re.fullmatch(r"(?:@[A-Za-z0-9_.-]{1,60}|[ur]/[A-Za-z0-9_-]{1,60})", cleaned):
        return cleaned.casefold()
    cleaned, _poss = strip_possessive_suffix(cleaned)
    first = _AUTHOR_JOIN_RE.split(cleaned, maxsplit=1)[0].strip(" ,.;:")
    first, _poss2 = strip_possessive_suffix(first)
    if "," in first:
        first = first.split(",", 1)[0].strip()
    if not is_organisation_name(first):
        first = _LEADING_INITIALS_RE.sub("", first).strip()
    return _strip_particles_for_key(fold_sort_text(first))


def org_acronym(author_text: str) -> str:
    """Compute an uppercase-initial acronym for an organisation name."""
    if "," in author_text:
        return ""
    words = [w for w in author_text.split() if w and w[0].isupper()]
    if len(words) < 2:
        return ""
    return "".join(w[0].lower() for w in words if w.casefold() not in {"of", "the", "and", "for"})


def parse_reference_author_slot(
    author_slot: str,
) -> tuple[tuple[Contributor, ...], bool, bool, tuple[str, ...]]:
    """Parse an inverted reference author slot into ``(contributors, is_editors, has_et_al, warnings)``."""
    raw = " ".join(author_slot.strip().split())
    if not raw:
        return ((), False, False, ())

    warnings: list[str] = []
    is_editors = False
    ed_m = _TRAILING_ED_ROLE_RE.search(raw)
    if ed_m is not None:
        is_editors = True
        raw = raw[: ed_m.start()].strip()

    has_et_al = False
    if ET_AL_TAIL.search(raw):
        has_et_al = True
        raw = ET_AL_TAIL.sub("", raw).strip(" ,")

    # Strip trailing period only if it does not belong to an initial (e.g. "A.") or suffix ("Jr.")
    if raw.endswith(".") and not re.search(r"(?:^|[\s.])(?:[A-Z]|Jr|Sr|al)\.$", raw):
        raw = raw[:-1].strip()

    if not raw:
        return ((), is_editors, has_et_al, tuple(warnings))

    role = "editor" if is_editors else "author"

    # APA 21+ author ellipsis ("A, B., ..., & Z, Y." or "A, B., . . . Z, Y.")
    if "..." in raw or "\u2026" in raw or ". . ." in raw:
        has_et_al = True
        warnings.append("elided-author-list")
        pieces = [p.strip(" ,") for p in _ELLIPSIS_SPLIT_RE.split(raw) if p.strip(" ,")]
        all_contribs: list[Contributor] = []
        for piece in pieces:
            sub, _ed, _et, _w = parse_reference_author_slot(piece)
            all_contribs.extend(replace(c, role=role) for c in sub)
            if len(all_contribs) >= MAX_CONTRIBUTOR_COUNT:
                break
        return (tuple(all_contribs[:MAX_CONTRIBUTOR_COUNT]), is_editors, True, tuple(warnings))

    # Organisation check: no comma OR recognised organisation
    if "," not in raw:
        if is_organisation_name(raw) or len(raw.split()) >= 2 or raw.isupper():
            return (
                (Contributor(family=raw, literal=raw, is_organisation=True, role=role),),
                is_editors,
                has_et_al,
                tuple(warnings),
            )
        return (
            (Contributor(family=raw, literal=raw, is_mononym=True, role=role),),
            is_editors,
            has_et_al,
            tuple(warnings),
        )

    # Check if the whole string is a parent-child organisation (e.g. "World Health Organization, Regional Office")
    first_chunk, second_chunk = (part.strip() for part in raw.split(",", 1))
    second_is_other_author = bool(
        re.match(r"^(?:&|and)\s++", second_chunk)
        or (_AUTHOR_JOIN_RE.search(second_chunk) is not None and "," in second_chunk)
    )
    if (
        is_organisation_name(first_chunk)
        and not second_is_other_author
        and not _looks_like_initials_only(second_chunk)
    ):
        return (
            (Contributor(family=raw, literal=raw, is_organisation=True, role=role),),
            is_editors,
            has_et_al,
            tuple(warnings),
        )

    # Split on top-level author conjunctions (", & ", " & ", ", and ", " and ")
    # Only split when what follows looks like a surname followed by a comma.
    groups = _split_inverted_author_list(raw)
    contributors: list[Contributor] = []
    for fam, given, dropping_particle, suffix in groups:
        if len(contributors) >= MAX_CONTRIBUTOR_COUNT:
            break
        if fam:
            contributors.append(
                Contributor(
                    family=fam,
                    given=given,
                    dropping_particle=dropping_particle,
                    suffix=suffix,
                    role=role,
                )
            )
    return (tuple(contributors[:MAX_CONTRIBUTOR_COUNT]), is_editors, has_et_al, tuple(warnings))


def _split_inverted_author_list(raw: str) -> list[tuple[str, str, str, str]]:
    """Split ``Smith, A., Jones, B., & Lee, C.`` or ``Gaulle, C de`` into ``(family, given, dropping_particle, suffix)``."""
    # Normalize ", & " / " & " / ", and " / " and " into ", " before pairing comma-separated fields
    normalized = re.sub(r",?\s++(?:&|and)\s++", ", ", raw)
    tokens = [tok.strip() for tok in normalized.split(",") if tok.strip()]
    out: list[tuple[str, str, str, str]] = []
    idx = 0
    n = len(tokens)
    while idx < n:
        fam = tokens[idx]
        if idx + 1 < n and _looks_like_initials_or_given(tokens[idx + 1]):
            given, dropping_particle = _split_given_and_dropping_particle(tokens[idx + 1])
            suffix = ""
            idx += 2
            if idx < n and tokens[idx].rstrip(".") in {
                s.rstrip(".") for s in GENERATIONAL_SUFFIXES
            }:
                suffix = tokens[idx]
                idx += 1
            out.append((fam, given, dropping_particle, suffix))
        else:
            # Handle trailing generational suffix attached to previous author
            if out and fam.rstrip(".") in {s.rstrip(".") for s in GENERATIONAL_SUFFIXES}:
                prev_f, prev_g, prev_dp, _prev_s = out[-1]
                out[-1] = (prev_f, prev_g, prev_dp, fam)
            else:
                out.append((fam, "", "", ""))
            idx += 1
    return out


def parse_natural_editors(raw: str) -> tuple[Contributor, ...]:
    """Parse chapter editors in natural (``C. Brown & D. Patel``) or inverted (``Brown, C. and Patel, D.``) order."""
    cleaned = raw.strip(" ,.")
    if not cleaned:
        return ()

    # If inverted ("Brown, C." or "Brown, C. and Patel, D."), reuse inverted author parser
    if "," in cleaned:
        parts_comma = [p.strip() for p in cleaned.split(",") if p.strip()]
        if len(parts_comma) >= 2 and _looks_like_initials_or_given(
            parts_comma[1].split(" and ")[0].split(" & ")[0].strip()
        ):
            contribs, _ed, _et, _w = parse_reference_author_slot(cleaned)
            return tuple(replace(c, role="editor") for c in contribs[:MAX_CONTRIBUTOR_COUNT])

    # Natural order: "C. Brown & D. Patel" or "A. Smith, B. Jones, & C. Lee"
    segments = [
        p.strip(" ,") for p in re.split(r",?\s++(?:&|and)\s++|,\s++", cleaned) if p.strip(" ,")
    ]
    editors: list[Contributor] = []
    for seg in segments:
        if len(editors) >= MAX_CONTRIBUTOR_COUNT:
            break
        split = split_natural_person_parts(seg)
        if split is not None:
            family, given, suffix = split
            editors.append(Contributor(family=family, given=given, suffix=suffix, role="editor"))
        elif seg:
            editors.append(Contributor(family=seg, literal=seg, role="editor"))
    return tuple(editors)


# ---------------------------------------------------------------------------
# Citation Parser (Parenthetical & Narrative, Quote-Aware, Linear-Time)
# ---------------------------------------------------------------------------


def is_plausible_author_phrase(author_text: str) -> bool:
    """Guard against ordinary prose parentheticals triggering citation extraction."""
    cleaned = author_text.strip(" ,.;:")
    if not cleaned or len(cleaned) > 110:
        return False
    # Allow social-media handles (@handle, u/handle, r/subreddit) regardless of casing
    if re.fullmatch(r"(?:@[A-Za-z0-9_.-]{1,60}|[ur]/[A-Za-z0-9_-]{1,60})", cleaned):
        return True
    # Allow APA anonymous quoted title or CTR single-quoted case name
    if (
        (cleaned.startswith('"') and cleaned.endswith(('"', '",')))
        or (cleaned.startswith("\u201c") and cleaned.endswith(("\u201d", "\u201d,")))
        or (cleaned.startswith(("'", "\u2018")) and cleaned.endswith(("'", "\u2019")))
    ):
        return True
    low_padded = f" {cleaned.casefold()} "
    if any(marker in low_padded for marker in _PROSE_CLAUSE_MARKERS):
        return False
    words = _WORD_TOKEN_RE.findall(cleaned)
    if not words or len(words) > 12:
        return False
    first_low = words[0].casefold()
    if first_low in _NON_AUTHOR_FIRST_WORDS:
        is_legal_title = (
            len(words) >= 2
            and words[0][0].isupper()
            and any(w in _LEGAL_INSTRUMENT_KEYWORDS for w in words)
        )
        if not is_legal_title:
            return False
    if not any(w[0].isupper() for w in words):
        return False
    digit_check = cleaned
    if re.search(r"\bv\.?\s++", cleaned, re.IGNORECASE):
        digit_check = _CASE_NO_QUAL_RE.sub("", cleaned)
    if re.search(r"(?<![A-Za-z0-9])\d", digit_check):
        return False
    return True


def iter_balanced_paren_spans(
    text: str,
    *,
    min_inner: int = 3,
    max_inner: int = 240,
) -> list[tuple[int, int, str]]:
    """Linear-time scanner for top-level parenthesized spans allowing one level of nested parens.

    Matches citations such as ``(Privacy Act 1988 (Cth), s. 13)`` and
    ``(Mabo v Queensland (No 2) 1992)`` while rejecting unclosed or multiline spans.
    """
    spans: list[tuple[int, int, str]] = []
    n = len(text)
    idx = 0
    while idx < n:
        if text[idx] != "(":
            idx += 1
            continue
        depth = 1
        pos = idx + 1
        limit = min(n, idx + max_inner + 2)
        valid = True
        while pos < limit and depth > 0:
            ch = text[pos]
            if ch == "\n":
                valid = False
                break
            if ch == "(":
                depth += 1
                if depth > 2:
                    valid = False
                    break
            elif ch == ")":
                depth -= 1
            pos += 1
        if valid and depth == 0:
            inner = text[idx + 1 : pos - 1]
            if len(inner) >= min_inner:
                spans.append((idx, pos, inner))
            idx = pos
        else:
            idx += 1
    return spans


def count_listed_authors(author_text: str) -> int:
    """Count distinct authors explicitly named in an in-text citation fragment."""
    cleaned = author_text.strip(" ,.;:")
    if not cleaned or _ET_AL_RE.search(cleaned):
        return 1
    if is_organisation_name(cleaned):
        return 1
    normalized = _AUTHOR_JOIN_RE.sub(", ", cleaned)
    parts = [p.strip() for p in normalized.split(",") if p.strip()]
    real_authors = [p for p in parts if not _INITIALS_ONLY_RE.fullmatch(p)]
    return max(1, len(real_authors))


def _is_strong_narrative_org(candidate: str, expected_abbr: str = "") -> bool:
    """True when a connector-extended narrative phrase genuinely names an organisation."""
    if expected_abbr and org_acronym(candidate) == expected_abbr.casefold():
        return True
    if not is_organisation_name(candidate):
        return False
    folded = fold_sort_text(candidate)
    if folded in KNOWN_ORGANISATIONS:
        return True
    words = [w.strip(".,;:'\"()[]{}").casefold() for w in candidate.split() if w.strip(".,;:'\"")]
    if len(words) >= 4:
        return True
    return any(w in _STRONG_ORG_EXT_WORDS for w in words)


def _find_last_sentence_cut(scan_prefix: str) -> int:
    """Find last sentence/clause cut in ``scan_prefix`` without splitting ``v.`` or balanced ``(Name)``."""
    paren_balance = 0
    for idx in range(len(scan_prefix) - 1, -1, -1):
        ch = scan_prefix[idx]
        if ch == ")":
            paren_balance += 1
            continue
        if ch == "(":
            if paren_balance > 0:
                paren_balance -= 1
                continue
            return idx
        if ch in "?!;:\n":
            return idx
        if ch == ".":
            # Do not split narrative case names at 'v.' (e.g. "Brown v. Board of Education (1954)")
            if (
                idx >= 1
                and scan_prefix[idx - 1] in ("v", "V")
                and (idx == 1 or scan_prefix[idx - 2].isspace())
            ):
                continue
            return idx
    return -1


_NARRATIVE_HANDLE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:@[A-Za-z0-9_.-]{1,60}|[ur]/[A-Za-z0-9_-]{1,60})$"
)


def extract_narrative_author_span(
    text: str,
    paren_start: int,
    *,
    expected_abbr: str = "",
) -> tuple[int, str, str] | None:
    """Find ``(author_start, base_author_text, possessive_suffix)`` preceding ``(`` at ``paren_start``."""
    ws_start = paren_start
    while ws_start > 0 and text[ws_start - 1] in " \t\u00a0":
        ws_start -= 1
    if ws_start == 0:
        return None

    win_start = max(0, ws_start - 110)
    preceding = text[win_start:ws_start]

    # Cut at the most recent sentence boundary, keeping 'et al.', 'v.', and balanced '(Name)' intact
    et_m = _TRAILING_ET_AL_RE.search(preceding)
    scan_prefix = preceding[: et_m.start()] if et_m is not None else preceding
    cut_rel = _find_last_sentence_cut(scan_prefix)

    seg_start = win_start + cut_rel + 1 if cut_rel >= 0 else win_start
    seg = text[seg_start:ws_start]
    if not seg.strip():
        return None

    # Tokenize with exact offsets in `text` (\S+ splits on ASCII space, tab, and \u00a0)
    tok_spans: list[tuple[int, int, str]] = [
        (seg_start + m.start(), seg_start + m.end(), m.group(0)) for m in re.finditer(r"\S+", seg)
    ]
    if not tok_spans:
        return None

    last_tok = tok_spans[-1][2]
    if last_tok.isdigit() or last_tok.endswith((",", ";", ":")):
        return None
    if (
        len(tok_spans) >= 2
        and len(last_tok) == 1
        and tok_spans[-2][2].casefold() in _NON_AUTHOR_FIRST_WORDS
    ):
        return None

    # Walk backwards collecting valid author tokens (strictly bounded O(1) per paren)
    collected_indices: list[int] = []
    seen_conj_or_et_al = False
    seen_v_connector = False
    in_single_quote = last_tok.endswith(("'", "\u2019")) and not last_tok.endswith(
        ("'s", "\u2019s")
    )
    idx = len(tok_spans) - 1
    max_tokens = 12
    while idx >= 0 and len(collected_indices) < max_tokens:
        tok = tok_spans[idx][2]
        has_trailing_comma = tok.endswith((",", ";", ":"))
        bare = tok.strip(",;:")
        if idx == len(tok_spans) - 1:
            bare_check, _ = strip_possessive_suffix(bare)
        else:
            bare_check = bare
        unquoted_head = bare_check.lstrip("'\u2018")
        opens_single_quote = bare_check.startswith(("'", "\u2018")) and len(unquoted_head) > 0
        low = unquoted_head.rstrip("'\u2019").casefold()

        if (
            not collected_indices
            and not has_trailing_comma
            and _NARRATIVE_HANDLE_RE.fullmatch(bare_check) is not None
        ):
            collected_indices.append(idx)
            break

        if low in {"al.", "al"} and idx > 0 and tok_spans[idx - 1][2].casefold() == "et":
            collected_indices.append(idx)
            collected_indices.append(idx - 1)
            seen_conj_or_et_al = True
            idx -= 2
            continue
        if low in {"&", "and"} and not has_trailing_comma and collected_indices:
            collected_indices.append(idx)
            seen_conj_or_et_al = True
            idx -= 1
            continue
        if low in {"v", "v."} and not has_trailing_comma and collected_indices:
            collected_indices.append(idx)
            seen_v_connector = True
            idx -= 1
            continue
        if low in AUTHOR_PARTICLES and not has_trailing_comma and collected_indices:
            collected_indices.append(idx)
            idx -= 1
            continue
        if (
            bare_check.startswith("(")
            and bare_check.endswith(")")
            and len(bare_check) >= 3
            and bare_check[1].isupper()
            and collected_indices
        ):
            collected_indices.append(idx)
            idx -= 1
            continue
        is_single_upper_initial = len(unquoted_head) == 1 and unquoted_head.isupper()
        if unquoted_head and unquoted_head[0].isupper():
            if has_trailing_comma:
                # Two narrative authors are never comma-separated without 'and'/'&' or 'et al.'
                if (
                    not seen_conj_or_et_al
                    or low in _NARRATIVE_LEADIN_STOPWORDS
                    or low in _NON_AUTHOR_FIRST_WORDS
                ):
                    break
                collected_indices.append(idx)
                idx -= 1
                continue
            if (
                not opens_single_quote
                and not (is_single_upper_initial and collected_indices)
                and (low in _NARRATIVE_LEADIN_STOPWORDS or low in _NON_AUTHOR_FIRST_WORDS)
            ):
                break
            collected_indices.append(idx)
            idx -= 1
            if opens_single_quote:
                break
            continue

        # Bounded lookback for lowercase connector words inside multi-word organisations or case names
        # (e.g. "Office for National Statistics", "Brown v. Board of Education")
        if (
            low in _ORG_CONNECTOR_WORDS
            and tok == tok.lower()
            and not has_trailing_comma
            and collected_indices
        ):
            tentative: list[int] = list(collected_indices)
            t_idx = idx
            found_v_or_quote = seen_v_connector or in_single_quote
            while t_idx >= 0 and len(tentative) < max_tokens:
                t_tok = tok_spans[t_idx][2]
                t_comma = t_tok.endswith((",", ";", ":"))
                t_bare = t_tok.strip(",;:")
                t_unq = t_bare.lstrip("'\u2018")
                t_opens_q = t_bare.startswith(("'", "\u2018")) and len(t_unq) > 0
                t_low = t_unq.rstrip("'\u2019").casefold()
                if t_low in _ORG_CONNECTOR_WORDS and t_tok == t_tok.lower() and not t_comma:
                    tentative.append(t_idx)
                    t_idx -= 1
                    continue
                if t_low in {"v", "v."} and not t_comma:
                    found_v_or_quote = True
                    tentative.append(t_idx)
                    t_idx -= 1
                    continue
                if t_unq and t_unq[0].isupper() and not t_comma:
                    if not t_opens_q and (
                        t_low in _NARRATIVE_LEADIN_STOPWORDS or t_low in _NON_AUTHOR_FIRST_WORDS
                    ):
                        break
                    tentative.append(t_idx)
                    t_idx -= 1
                    if t_opens_q:
                        found_v_or_quote = True
                        break
                    continue
                break
            tentative_asc = list(reversed(tentative))
            while (
                tentative_asc
                and tok_spans[tentative_asc[0]][2].strip(",;:").casefold() in _ORG_CONNECTOR_WORDS
            ):
                tentative_asc.pop(0)
            if len(tentative_asc) > len(collected_indices):
                t_start = tok_spans[tentative_asc[0]][0]
                t_end = tok_spans[tentative_asc[-1]][1]
                t_cand, _ = strip_possessive_suffix(text[t_start:t_end].strip(" ,;:"))
                if found_v_or_quote or _is_strong_narrative_org(
                    t_cand, expected_abbr=expected_abbr
                ):
                    collected_indices = list(reversed(tentative_asc))
                    idx = tentative_asc[0] - 1
                    if text[t_start] in ("'", "\u2018"):
                        break
                    continue
        break

    if not collected_indices:
        return None
    collected_indices.reverse()
    while collected_indices and tok_spans[collected_indices[0]][2].strip(",;:").casefold() in (
        {"&", "and"} | _NARRATIVE_LEADIN_STOPWORDS
    ):
        collected_indices.pop(0)
    if not collected_indices:
        return None

    first_start = tok_spans[collected_indices[0]][0]
    last_end = tok_spans[collected_indices[-1]][1]
    raw_author = text[first_start:last_end].strip(" ,;:")
    base_author, poss_suffix = strip_possessive_suffix(raw_author)
    if not base_author or not is_plausible_author_phrase(base_author):
        return None
    return (first_start, base_author, poss_suffix)


def _extract_narrative_author_span(text: str, paren_start: int) -> tuple[int, str] | None:
    """Backward-compatible wrapper returning ``(author_start, base_author_text)``."""
    found = extract_narrative_author_span(text, paren_start)
    if found is None:
        return None
    return (found[0], found[1])


def _parse_single_parenthetical_segment(
    raw_seg: str,
    *,
    style_id: str = "",
) -> tuple[list[tuple[CitationItem, dict[str, Any]]], list[str]]:
    """Parse one semicolon-delimited parenthetical item into 1+ ``(CitationItem, meta)`` pairs.

    Expands collapsed same-author years like ``Smith, 2020, 2021`` or ``Smith 1981, 1984``
    into multiple items. Returns ``([], [])`` when the segment is not a valid citation item.
    """
    seg = raw_seg.strip()
    if not seg:
        return ([], [])

    prefix = ""
    pref_m = _CITATION_PREFIX_RE.match(seg)
    working = seg
    if pref_m is not None:
        prefix = pref_m.group(1).strip()
        working = seg[pref_m.end() :].strip()

    secondary_ref: SecondaryRef | None = None
    sec_conn = ""
    sec_m = _SECONDARY_CONNECTOR_RE.search(working)
    if sec_m is not None:
        before_sec = working[: sec_m.start()].strip(" ,")
        after_sec = working[sec_m.end() :].strip(" ,")
        sec_conn = " ".join(sec_m.group(0).split()).casefold()
        prim_yr_m = _YEAR_CORE_RE.search(before_sec)
        prim_locator: Locator | None = None
        if prim_yr_m is not None:
            prim_year = (prim_yr_m.group(1) or prim_yr_m.group(2) or "").strip()
            prim_author = before_sec[: prim_yr_m.start()].strip(" ,")
            prim_tail = before_sec[prim_yr_m.end() :].strip(" ,")
            if prim_tail and _LOCATOR_TAIL_RE.fullmatch(prim_tail):
                prim_locator = parse_locator(prim_tail)
        else:
            prim_author = before_sec
            prim_year = ""
        if not prim_author:
            return ([], [])
        secondary_ref = SecondaryRef(author=prim_author, year=prim_year, locator=prim_locator)
        working = after_sec

    yr_m = _YEAR_CORE_RE.search(working)
    if yr_m is None:
        return ([], [])

    first_year_raw = (yr_m.group(1) or yr_m.group(2) or "").strip()
    before_yr_raw = working[: yr_m.start()].rstrip()
    has_author_year_comma = before_yr_raw.endswith(",")
    author_text = before_yr_raw.strip(" ,")
    if not author_text or not is_plausible_author_phrase(author_text):
        return ([], [])

    after_first_yr = working[yr_m.end() :].strip()
    juris_tail = ""
    j_m = _JURIS_TAIL_PAREN_RE.match(after_first_yr)
    if j_m is not None:
        juris_tail = j_m.group(0).strip()
        after_first_yr = after_first_yr[j_m.end() :].strip()

    warnings: list[str] = []

    # Check for same-author collapsed years (", 2021, 2022") vs locator (", p. 12")
    extra_years: list[str] = []
    locator: Locator | None = None
    locator_raw = ""
    suffix = ""

    if after_first_yr.startswith(","):
        tail_parts = [p.strip() for p in after_first_yr[1:].split(",") if p.strip()]
        idx = 0
        while idx < len(tail_parts):
            part = tail_parts[idx]
            full_yr = _YEAR_CORE_RE.fullmatch(part)
            if full_yr is not None and secondary_ref is None and not locator_raw:
                extra_years.append(part)
                idx += 1
                continue
            if _LOCATOR_TAIL_RE.fullmatch(part):
                locator_raw = part
                locator = parse_locator(part)
                idx += 1
                continue
            # Unrecognized trailing text inside a citation item (could be a locator or suffix)
            rest = ", ".join(tail_parts[idx:])
            if _LOCATOR_TAIL_RE.fullmatch(rest):
                locator_raw = rest
                locator = parse_locator(rest)
            else:
                suffix = rest
            break
    elif after_first_yr:
        suffix = after_first_yr

    has_et_al = _ET_AL_RE.search(author_text) is not None
    has_amp = "&" in author_text
    has_and = re.search(r"\band\b", author_text) is not None
    listed = count_listed_authors(author_text)

    if style_id == "harvard_ctr" and has_amp and not is_organisation_name(author_text):
        warnings.append("ampersand-in-harvard")
    if style_id == "apa7" and has_and and not is_organisation_name(author_text):
        warnings.append("and-in-apa-parenthetical")
    if style_id == "harvard_au" and has_and and not is_organisation_name(author_text):
        warnings.append("and-in-harvard-au-parenthetical")

    years = [first_year_raw, *extra_years]
    results: list[tuple[CitationItem, dict[str, Any]]] = []
    for y_idx, yr_raw in enumerate(years):
        y_norm, _st, _yi, y_suf = normalize_year_token(yr_raw)
        item = CitationItem(
            source_id=f"item-{y_idx}",
            locator=locator if y_idx == len(years) - 1 else None,
            prefix=prefix if y_idx == 0 else "",
            suffix=suffix if y_idx == len(years) - 1 else "",
            secondary_of=secondary_ref if y_idx == 0 else None,
        )
        meta: dict[str, Any] = {
            "raw_item": raw_seg.strip(),
            "author_text": author_text,
            "lead_key": lead_author_key(author_text),
            "year_raw": yr_raw,
            "year_norm": y_norm,
            "year_suffix": y_suf,
            "has_et_al": has_et_al,
            "listed_authors": listed,
            "has_amp": has_amp,
            "has_and": has_and,
            "has_author_year_comma": has_author_year_comma,
            "jurisdiction_tail": juris_tail,
            "secondary_connector": sec_conn,
            "locator_raw": locator_raw if y_idx == len(years) - 1 else "",
        }
        results.append((item, meta))
    return (results, warnings)


def parse_author_date_citations(
    text: str,
    *,
    style_id: str = "",
) -> tuple[ParseCandidate, ...]:
    """Parse parenthetical and narrative author-date citations with exact ``(start, end)`` spans.

    Strictly skips any citation span occurring inside double quotation marks (``"..."`` / ``“...”``).
    Uses 1-level balanced parenthesis scanning so nested legal parens parse cleanly.
    """
    if not text:
        return ()

    quote_spans = find_double_quoted_spans(text)
    candidates: list[ParseCandidate] = []
    occ_idx = 0

    for p_start, p_end, raw_inner in iter_balanced_paren_spans(text, min_inner=3, max_inner=240):
        if is_strictly_inside_quotes(p_start, p_end, quote_spans):
            continue

        inner = raw_inner.strip()
        if not inner:
            continue

        # 1. Narrative secondary citation: Freud (1900, as cited in Smith, 2020) or Gibbs (1981, p. 39, cited in Bowden & Marton 1998, p. 35)
        sec_m = _SECONDARY_CONNECTOR_RE.search(inner)
        if sec_m is not None:
            before_sec = inner[: sec_m.start()].strip(" ,")
            narr_sec_year = ""
            narr_sec_loc: Locator | None = None
            is_narr_sec = False
            if not before_sec:
                is_narr_sec = True
            elif _YEAR_CORE_RE.fullmatch(before_sec):
                is_narr_sec = True
                narr_sec_year = before_sec
            else:
                bm = _YEAR_CORE_RE.match(before_sec)
                if bm is not None:
                    b_tail = before_sec[bm.end() :].strip(" ,")
                    if b_tail and _LOCATOR_TAIL_RE.fullmatch(b_tail):
                        is_narr_sec = True
                        narr_sec_year = (bm.group(1) or bm.group(2) or "").strip()
                        narr_sec_loc = parse_locator(b_tail)
            if is_narr_sec:
                narr_author = extract_narrative_author_span(text, p_start)
                if narr_author is not None:
                    a_start, a_text, poss_suffix = narr_author
                    if not is_strictly_inside_quotes(a_start, p_end, quote_spans):
                        after_sec = inner[sec_m.end() :].strip(" ,")
                        sec_conn = " ".join(sec_m.group(0).split()).casefold()
                        parsed_sec, seg_warns = _parse_single_parenthetical_segment(
                            after_sec,
                            style_id=style_id,
                        )
                        if len(parsed_sec) == 1:
                            sec_item, sec_meta = parsed_sec[0]
                            sec_item = replace(
                                sec_item,
                                secondary_of=SecondaryRef(
                                    author=a_text, year=narr_sec_year, locator=narr_sec_loc
                                ),
                            )
                            sec_meta["secondary_connector"] = sec_conn
                            sec_meta["possessive_suffix"] = poss_suffix
                            cluster = CitationCluster(
                                occurrence_id=f"cit-{occ_idx}",
                                form="narrative",
                                items=(sec_item,),
                                position_index=occ_idx,
                            )
                            occ_idx += 1
                            conf: Literal["high", "medium", "low"] = (
                                "medium" if seg_warns else "high"
                            )
                            candidates.append(
                                ParseCandidate(
                                    raw_text=text[a_start:p_end],
                                    kind="citation",
                                    confidence=conf,
                                    start=a_start,
                                    end=p_end,
                                    cluster=cluster,
                                    warnings=tuple(seg_warns),
                                    extra={
                                        "parsed_items": (sec_meta,),
                                        "partial_cluster": False,
                                        "total_segments": 1,
                                        "possessive_suffix": poss_suffix,
                                    },
                                )
                            )
                            continue

        # 2. Narrative citation: Author (2020) / Author (2020, p. 12) / WHO (WHO, 2020)
        narr_m = _NARRATIVE_TAIL_RE.match(inner)
        if narr_m is not None and sec_m is None and ";" not in inner:
            abbr = (narr_m.group("abbr") or "").strip()
            narr_author = extract_narrative_author_span(text, p_start, expected_abbr=abbr)
            if narr_author is not None:
                a_start, a_text, poss_suffix = narr_author
                # An org abbreviation inside parens (e.g. "World Health Organization (WHO, 2020)")
                # is only a narrative first-mention if the preceding phrase is an organisation;
                # otherwise "(WHO, 2020)" is an ordinary parenthetical citation.
                if abbr and not (
                    is_organisation_name(a_text) or org_acronym(a_text) == abbr.casefold()
                ):
                    narr_author = None
            if narr_author is not None:
                a_start, a_text, poss_suffix = narr_author
                if is_strictly_inside_quotes(a_start, p_end, quote_spans):
                    continue
                year_raw = narr_m.group("year").strip()
                rest = inner[narr_m.end() :].strip()
                locator: Locator | None = None
                locator_raw = ""
                suffix = ""
                if rest.startswith(","):
                    tail = rest[1:].strip()
                    if _LOCATOR_TAIL_RE.fullmatch(tail):
                        locator_raw = tail
                        locator = parse_locator(tail)
                    else:
                        # Could be narrative collapsed years like "Smith (2020, 2021)" — skip multi-year narrative rewrite
                        if _YEAR_CORE_RE.fullmatch(tail):
                            suffix = ""
                        else:
                            suffix = tail
                elif rest:
                    # Extra non-locator prose in parens like "Smith (2020 report)" -> not a clean citation
                    continue

                if rest.startswith(",") and _YEAR_CORE_RE.fullmatch(rest[1:].strip()):
                    # Leave rare multi-year narrative intact rather than mis-rewriting
                    continue

                y_norm, _st, _yi, y_suf = normalize_year_token(year_raw)
                has_et_al = _ET_AL_RE.search(a_text) is not None
                has_amp = "&" in a_text
                has_and = re.search(r"\band\b", a_text) is not None
                warns: list[str] = []
                if has_amp and not is_organisation_name(a_text):
                    warns.append("ampersand-in-narrative")
                item = CitationItem(
                    source_id="item-0",
                    locator=locator,
                    suffix=suffix,
                )
                meta = {
                    "raw_item": text[a_start:p_end],
                    "author_text": a_text,
                    "lead_key": lead_author_key(a_text),
                    "year_raw": year_raw,
                    "year_norm": y_norm,
                    "year_suffix": y_suf,
                    "has_et_al": has_et_al,
                    "listed_authors": count_listed_authors(a_text),
                    "has_amp": has_amp,
                    "has_and": has_and,
                    "secondary_connector": "",
                    "locator_raw": locator_raw,
                    "org_abbreviation": abbr,
                    "possessive_suffix": poss_suffix,
                }
                cluster = CitationCluster(
                    occurrence_id=f"cit-{occ_idx}",
                    form="narrative",
                    items=(item,),
                    position_index=occ_idx,
                )
                occ_idx += 1
                conf = "medium" if warns else "high"
                candidates.append(
                    ParseCandidate(
                        raw_text=text[a_start:p_end],
                        kind="citation",
                        confidence=conf,
                        start=a_start,
                        end=p_end,
                        cluster=cluster,
                        warnings=tuple(warns),
                        extra={
                            "parsed_items": (meta,),
                            "partial_cluster": False,
                            "total_segments": 1,
                            "possessive_suffix": poss_suffix,
                        },
                    )
                )
                continue

        # 3. Parenthetical citation cluster: (Author, 2020) or (Author, 2020; Other, 2021)
        raw_segments = [s.strip() for s in inner.split(";") if s.strip()]
        if not raw_segments:
            continue
        parsed_items_all: list[CitationItem] = []
        parsed_metas_all: list[dict[str, Any]] = []
        all_warns: list[str] = []
        unparsed_segments = 0

        for seg in raw_segments:
            seg_items, seg_warns = _parse_single_parenthetical_segment(seg, style_id=style_id)
            if not seg_items:
                unparsed_segments += 1
                continue
            for item, meta in seg_items:
                item = replace(item, source_id=f"item-{len(parsed_items_all)}")
                parsed_items_all.append(item)
                parsed_metas_all.append(meta)
            all_warns.extend(seg_warns)

        if not parsed_items_all:
            continue

        partial = unparsed_segments > 0
        if partial:
            all_warns.append("partial-cluster-unresolved")
            conf = "low"
        elif all_warns:
            conf = "medium"
        else:
            conf = "high"

        cluster = CitationCluster(
            occurrence_id=f"cit-{occ_idx}",
            form="parenthetical",
            items=tuple(parsed_items_all),
            position_index=occ_idx,
        )
        occ_idx += 1
        candidates.append(
            ParseCandidate(
                raw_text=text[p_start:p_end],
                kind="citation",
                confidence=conf,
                start=p_start,
                end=p_end,
                cluster=cluster,
                warnings=tuple(dict.fromkeys(all_warns)),
                extra={
                    "parsed_items": tuple(parsed_metas_all),
                    "partial_cluster": partial,
                    "total_segments": len(raw_segments),
                },
            )
        )

    return tuple(candidates)


def normalize_reference_lines(text_or_lines: str | Sequence[str]) -> list[str]:
    """Normalize either a multiline string or sequence of strings into non-empty reference lines."""
    if isinstance(text_or_lines, str):
        return [line.strip() for line in text_or_lines.splitlines() if line.strip()]
    return [str(line).strip() for line in text_or_lines if str(line).strip()]


def make_unparsed_reference(raw: str, reason: str = "unparsed-reference") -> ParseCandidate:
    """Build a low-confidence unparsed reference candidate so convert() preserves it verbatim."""
    return ParseCandidate(
        raw_text=raw,
        kind="reference",
        confidence="low",
        start=0,
        end=len(raw),
        card=None,
        warnings=(reason,),
        extra={"year_suffix": "", "year_norm": ""},
    )


def has_placeholder_brackets(text: str) -> bool:
    """True when ``text`` contains ``[missing ...]`` placeholder brackets."""
    return _PLACEHOLDER_BRACKET_RE.search(text) is not None


def strip_doi_and_urls_common(text: str) -> tuple[str, str, str, str, list[str]]:
    """Extract any DOI, URL, or arXiv ID token from ``text``, returning ``(remaining, doi, url, arxiv_id, notes)``.

    Cleanly strips angle-bracketed ``<URL>`` wrappers before bare URLs so no stray ``< >`` remain.
    """
    doi = ""
    url = ""
    arxiv_id = ""
    notes: list[str] = []
    working = text

    for m_ang in list(_ANGLE_URL_TOKEN_RE.finditer(working)):
        full_tok = m_ang.group(0)
        inner_url = strip_trailing_url_punct(m_ang.group(1))
        d, u, ax = extract_doi_or_url(inner_url)
        if d and not doi:
            doi = d
            working = working.replace(full_tok, " ", 1)
        elif u and not url:
            url = u
            if ax and not arxiv_id:
                arxiv_id = ax
            working = working.replace(full_tok, " ", 1)
        if doi and url:
            break

    if not (doi and url):
        for m_url in list(_URL_TOKEN_RE.finditer(working)):
            tok = strip_trailing_url_punct(m_url.group(0))
            d, u, ax = extract_doi_or_url(tok)
            if d and not doi:
                doi = d
                working = working.replace(tok, " ", 1)
            elif u and not url:
                url = u
                if ax and not arxiv_id:
                    arxiv_id = ax
                working = working.replace(tok, " ", 1)
            if doi and url:
                break

    if not doi:
        m_doi = _DOI_PREFIX_TOKEN_RE.search(working)
        if m_doi is not None:
            d, _u, _ax = extract_doi_or_url(m_doi.group(0))
            if d:
                doi = d
                end_idx = m_doi.start(1) + len(d)
                working = (working[: m_doi.start()] + " " + working[end_idx:]).strip()

    working = " ".join(working.split()).strip(" .;,")
    return (working, doi, url, arxiv_id, notes)


_LEGAL_INTEXT_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:Act|Ordinance|Regulations?|Directive|Statute|Constitution)\b|\bv\.?\s++[A-Z])",
    re.IGNORECASE,
)
_LEGAL_REFERENCE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bU\.S\.C\.|\b\d{1,4}\s++U\.S\.\s++\d{1,5}\b|\bc\.\s*+\d{1,4}\b|\bCap\.\s*+\d{1,5}\b"
    r"|\b(?:UKSC|UKHL|EWCA|EWHC|UKUT|UKPC|HKCFA|HKCFAR|HKCA|HKCFI|HCA|FCA|CLR|FCAFC|FCR|NSWLR|VR|ALR|FLR|SASR|WAR|QCA|NSWCA|VSCA|FamCA|FedCFamC1F|FedCFamC2F|FedCFamC1A)\b"
    r"|\bECLI:EU:[CT]:|\bCase\s++[CT]-\d{1,5}/\d{2,4}\b|\bOrder\s++No\.\s*+\d{1,5}\b"
    r"|（(?:1[89]\d{2}|20\d{2})）[^.\n]{1,40}号"
    r"|\b(?:Act|Ordinance|Regulations?)\s++(?:1[6-9]\d{2}|20\d{2})\b"
    r"|\bRegulation\s++\(EU\)\s++\d{4}/\d{1,5}\b"
    r"|^[A-Z][A-Za-z0-9\s().'-]{1,60}\s++v\.?\s++[A-Z][A-Za-z0-9\s().'-]{1,60},)",
)


def base_year_key(year_norm: str) -> str:
    """Strip a disambiguation suffix (``2020a`` -> ``2020``, ``nda`` -> ``nd``) for grouping."""
    if not year_norm:
        return ""
    if len(year_norm) == 5 and year_norm[:4].isdigit() and year_norm[4].isalpha():
        return year_norm[:4]
    if year_norm.startswith("nd") and len(year_norm) == 3:
        return "nd"
    if year_norm.startswith("inpress") and len(year_norm) == 8:
        return "inpress"
    if year_norm.startswith("forthcoming") and len(year_norm) == 12:
        return "forthcoming"
    return year_norm


def strip_trailing_bracket_qual(text: str) -> str:
    """Strip a trailing ``[...]`` qualifier (e.g. ``[@NASA]``, ``[Shoplifters]``) in O(1) time."""
    s = text.rstrip()
    if not s.endswith("]"):
        return s
    open_idx = s.rfind("[", max(0, len(s) - 122), len(s) - 1)
    if open_idx <= 0:
        return s
    return s[:open_idx].rstrip()


def strip_sort_prefix(text: str) -> str:
    """Strip outer quotes and leading social handle sigils (``@``, ``u/``, ``r/``) for A-Z sort."""
    s = strip_trailing_bracket_qual(text).strip()
    s = s.lstrip("'\"\u2018\u201c").rstrip("'\"\u2019\u201d")
    if s.startswith("@"):
        return s[1:]
    if s.casefold().startswith(("u/", "r/")):
        return s[2:]
    return s


def looks_like_legal_in_text_title(author_text: str) -> bool:
    """True when an in-text citation author/title phrase looks like legislation or a legal case."""
    return _LEGAL_INTEXT_TITLE_RE.search(author_text) is not None


def looks_like_legal_reference_line(raw: str) -> bool:
    """True when a raw reference-list line carries standard legal statute/case reporter markers."""
    return _LEGAL_REFERENCE_LINE_RE.search(raw) is not None
