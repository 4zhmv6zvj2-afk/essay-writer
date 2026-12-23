"""Pure-stdlib date, DOI, URL, quote-span, and provenance parsing helpers."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import replace
from typing import Final
from urllib.parse import urlsplit

from camp_cite.identifiers import (
    canonical_doi,
    canonical_url,
    is_doi_url,
    normalize_arxiv_id,
    strip_trailing_url_punct,
)
from camp_cite.model import FieldProvenance, PartialDate, SourceCard, SourceType

_YEAR_CORE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)((?:(?:ca\.\s++)?(?:1[5-9]\d{2}|20\d{2})/)?(?:1[5-9]\d{2}|20\d{2})[a-z]?)(?!\d)"
    r"|\b(n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s++[a-z])?|forthcoming(?:\s++[a-z])?)(?![A-Za-z0-9])",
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
_MONTH_DAY_US_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z]{3,10})\.?\s++(\d{1,2})(?:,\s*+(\d{4}))?$"
)
_DAY_MONTH_UK_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,2})\s++([A-Za-z]{3,10})\.?(?:\s++(\d{4}))?$"
)
_MONTH_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]{3,10})\.?\s++(\d{4})$")
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ANGLE_URL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"<(https?://[^\s<>\"']{4,300})>", re.IGNORECASE
)
_URL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>\"']{4,300}", re.IGNORECASE)
_DOI_PREFIX_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"\bdoi:\s*+(10\.\d{4,9}/[^\s<>\"']{1,200})", re.IGNORECASE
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
    "arxiv.org www.arxiv.org biorxiv.org www.biorxiv.org medrxiv.org www.medrxiv.org "
    "psyarxiv.com osf.io ssrn.com papers.ssrn.com".split()
)
_PREPRINT_REPOS: Final[frozenset[str]] = frozenset(
    {"arxiv", "biorxiv", "medrxiv", "psyarxiv", "ssrn", "osf preprints", "chemrxiv", "socarxiv"}
)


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


def strip_doi_and_urls_common(text: str) -> tuple[str, str, str, str, list[str]]:
    """Extract any DOI, URL, or arXiv ID token from ``text``, returning ``(remaining, doi, url, arxiv_id, notes)``.

    Cleanly strips angle-bracketed ``<URL>`` wrappers before bare URLs so no stray ``< >`` remain.
    """
    doi = ""
    url = ""
    arxiv_id = ""
    notes: list[str] = []
    working = text

    for pat, group_idx in ((_ANGLE_URL_TOKEN_RE, 1), (_URL_TOKEN_RE, 0)):
        if doi and url:
            break
        for m_tok in list(pat.finditer(working)):
            cand = strip_trailing_url_punct(m_tok.group(group_idx))
            rm_tok = m_tok.group(0) if group_idx else cand
            d, u, ax = extract_doi_or_url(cand)
            if d and not doi:
                doi, working = d, working.replace(rm_tok, " ", 1)
            elif u and not url:
                url, working = u, working.replace(rm_tok, " ", 1)
                arxiv_id = arxiv_id or ax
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
