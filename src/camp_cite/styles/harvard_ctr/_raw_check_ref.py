"""Problem 2 reference-list lint rules for UK Cite Them Right Harvard."""

from __future__ import annotations

import re
from typing import Final

from camp_cite._audit_helpers import is_colon_branded_publisher_imprint
from camp_cite.coerce import strip_control_and_bidi
from camp_cite.model import CheckIssue
from camp_cite.styles._audit_common import (
    ACCESSED_RE,
    AUTHOR_AMP_RE,
    AVAILABLE_AT_RE,
    BARE_DOI_RE,
    REF_DATE_PAREN_RE,
    RETRIEVED_FROM_RE,
    UNSW_VOL_LABEL_RE,
    has_forbidden_ref_author_conj,
    issue,
)
from camp_cite.styles._parse_common import (
    looks_like_legal_reference_line,
    parse_reference_author_slot,
    strip_trailing_bracket_qual,
)
from camp_cite.styles.base import ParsedReferenceInfo

__all__ = ["check_ctr_reference_entry", "is_ctr_roman_case_line"]

_CASE_V_HEAD_RE: Final[re.Pattern[str]] = re.compile(r"\bv\.?\s++[A-Z]")
_BARE_HTTP_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s<>()\"']{4,260}", re.IGNORECASE
)
_URL_TRAILING_PERIOD_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s()]{4,220}\.(?:\s*+$)", re.IGNORECASE
)
_ENDS_WITH_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>()\"']+$", re.IGNORECASE)
_PUBLISHER_CITY_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z][A-Za-z.\s,'-]{1,36})\s*+:\s++([A-Z0-9][A-Za-z0-9&'.\s-]{1,60})$",
)
_ARTICLE_NUMBER_PHRASE_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+article\s++(?:number|no\.?)\s++[A-Za-z0-9]", re.IGNORECASE
)
_HYPHEN_PAGE_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"\bpp\.\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+-\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)",
    re.IGNORECASE,
)
_NON_CITY_LABELS: Final[frozenset[str]] = frozenset(
    {"available at", "accessed", "doi", "in", "note", "series"}
)
_AFTER_DATE_PATTERN_RULES: Final[tuple[tuple[re.Pattern[str], str, str, str], ...]] = (
    (
        UNSW_VOL_LABEL_RE,
        "ref-vol-label-in-harvard",
        "{loc} uses 'vol.' label before volume number (UNSW Harvard style).",
        "Format volume and issue as 'volume(issue)' in Harvard (Cite Them Right, UK).",
    ),
    (
        _ARTICLE_NUMBER_PHRASE_RE,
        "ref-article-number-phrase-harvard",
        "{loc} writes 'article number' instead of 'article'.",
        "Use ', article <number>' instead of ', article number <number>' in Cite Them Right (13th ed.).",
    ),
    (
        _HYPHEN_PAGE_RANGE_RE,
        "ref-hyphen-page-range-harvard",
        "{loc} uses an ASCII hyphen in a page range.",
        "Use an en-dash ('\u2013') in page ranges in Cite Them Right (13th ed.), e.g. 'pp. 10\u201320'.",
    ),
)
_RAW_PATTERN_RULES: Final[tuple[tuple[re.Pattern[str], str, str, str], ...]] = (
    (
        BARE_DOI_RE,
        "ref-bare-doi-in-harvard",
        "{loc} uses legacy 'doi:' prefix instead of 'https://doi.org/'.",
        "Use 'Available at: https://doi.org/...' (without a trailing full stop) in Cite Them Right (13th ed.).",
    ),
    (
        _URL_TRAILING_PERIOD_RE,
        "ref-url-trailing-period-harvard",
        "{loc} ends a DOI or URL with a trailing full stop.",
        "Remove the trailing full stop after a DOI or URL in Cite Them Right (13th ed.).",
    ),
)


def is_ctr_roman_case_line(text: str) -> bool:
    """True when a reference line represents a single-quoted roman UK CTR case entry."""
    if not text.startswith(("'", "\u2018")):
        return False
    return looks_like_legal_reference_line(text) or bool(_CASE_V_HEAD_RE.search(text[:220]))


def _check_publisher_city(ref: ParsedReferenceInfo) -> CheckIssue | None:
    after_work = ref.after_date.lstrip(". ")
    after_work = AVAILABLE_AT_RE.split(after_work, maxsplit=1)[0]
    after_work = ACCESSED_RE.sub("", after_work)
    after_work = re.sub(r"https?://\S+", "", after_work)
    after_work = re.sub(r",\s*+pp?\.\s*+[^\n]{1,60}$", "", after_work, flags=re.IGNORECASE).strip(
        " ."
    )
    segments = [seg.strip() for seg in after_work.split(".") if seg.strip()]
    if len(segments) < 2:
        return None
    pub_seg = segments[-1]
    if pub_seg.startswith(("'", "\u2018")) or re.search(
        r"(?:\(\d|\bvol\.|\bet\s++al\.|\bdoi\b)", pub_seg, re.IGNORECASE
    ):
        return None
    city_m = _PUBLISHER_CITY_SEGMENT_RE.match(pub_seg)
    if city_m is None:
        return None
    city_name = city_m.group(1)
    if city_name.strip().casefold() in _NON_CITY_LABELS or is_colon_branded_publisher_imprint(
        city_name, city_m.group(2)
    ):
        return None
    return issue(
        "ref-publisher-city-in-harvard",
        f"{ref.location} includes a publisher city ('{strip_control_and_bidi(city_name).strip()}:').",
        ref.location,
        "Omit publisher city/place of publication in Cite Them Right (13th ed.).",
    )


def _check_non_legal_reference(ref: ParsedReferenceInfo) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    loc = ref.location
    if ref.has_unparen_year and not ref.has_paren_year:
        issues.append(
            issue(
                "ref-unparenthesized-year-in-harvard",
                f"{loc} uses an unparenthesized publication year.",
                loc,
                "Enclose the publication year in parentheses in Harvard (Cite Them Right, UK), e.g. 'Smith, A. (2023)'.",
            )
        )
    if ref.has_paren_year:
        date_pos_m = REF_DATE_PAREN_RE.search(
            ref.raw, max(0, len(ref.author_slot))
        ) or REF_DATE_PAREN_RE.search(ref.raw)
        if date_pos_m is not None and ref.raw[date_pos_m.end() :].startswith("."):
            author_trimmed = ref.author_slot.rstrip()
            has_personal_author = bool(
                not author_trimmed.startswith(("'", "\u2018"))
                and "," in author_trimmed
                and parse_reference_author_slot(strip_trailing_bracket_qual(author_trimmed))[0]
            )
            if author_trimmed.endswith(".") or has_personal_author:
                issues.append(
                    issue(
                        "ref-period-after-year-in-harvard",
                        f"{loc} places a period after '({strip_control_and_bidi(ref.year_raw)})' (APA style).",
                        loc,
                        "Remove the period after '(Year)' in Harvard (Cite Them Right, UK).",
                    )
                )
    for pattern, code, msg, fix in _AFTER_DATE_PATTERN_RULES:
        if pattern.search(ref.after_date):
            issues.append(issue(code, msg.format(loc=loc), loc, fix))
    city_issue = _check_publisher_city(ref)
    if city_issue is not None:
        issues.append(city_issue)
    return issues


def check_ctr_reference_entry(ref: ParsedReferenceInfo) -> tuple[CheckIssue, ...]:
    """Run UK Cite Them Right Harvard reference-list formatting lint rules."""
    loc = ref.location
    is_legal = looks_like_legal_reference_line(ref.raw) or is_ctr_roman_case_line(ref.raw)
    issues = [] if is_legal else _check_non_legal_reference(ref)
    for pattern, code, msg, fix in _RAW_PATTERN_RULES:
        if pattern.search(ref.raw):
            issues.append(issue(code, msg.format(loc=loc), loc, fix))
    if (
        _BARE_HTTP_URL_RE.search(ref.raw) is not None
        and AVAILABLE_AT_RE.search(ref.raw) is None
        and RETRIEVED_FROM_RE.search(ref.raw) is None
    ):
        issues.append(
            issue(
                "ref-bare-url-without-available-at-harvard",
                f"{loc} includes a bare URL/DOI link without 'Available at:'.",
                loc,
                "Prefix URLs and DOIs with 'Available at:' in Harvard (Cite Them Right, UK).",
            )
        )
    if ref.year_raw.strip().casefold().startswith("n.d"):
        issues.append(
            issue(
                "ref-nodate-format-harvard",
                f"{loc} uses '(n.d.)' instead of '(no date)'.",
                loc,
                "Use '(no date)' in Harvard (Cite Them Right, UK).",
            )
        )
    if has_forbidden_ref_author_conj(ref, AUTHOR_AMP_RE):
        issues.append(
            issue(
                "ref-ampersand-in-harvard",
                f"{loc} uses '&' between authors.",
                loc,
                "Use 'and' instead of '&' in Harvard (Cite Them Right, UK).",
            )
        )
    if RETRIEVED_FROM_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-retrieved-from-in-harvard",
                f"{loc} uses APA-style 'Retrieved ... from'.",
                loc,
                "Use 'Available at: URL (Accessed: Day Month Year).' in Harvard (Cite Them Right, UK).",
            )
        )
    if ref.raw and ref.raw[-1] not in ".?!" and _ENDS_WITH_URL_RE.search(ref.raw) is None:
        issues.append(
            issue(
                "ref-missing-terminal-period-harvard",
                f"{loc} is missing a closing full stop.",
                loc,
                "End each Harvard (Cite Them Right, UK) reference entry with a full stop.",
                severity="warning",
            )
        )
    return tuple(issues)
