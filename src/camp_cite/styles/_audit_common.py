"""Shared audit regexes, author-sort helpers, and citation/reference lint helpers."""

from __future__ import annotations

import re
from typing import Final, Literal

from camp_cite.coerce import strip_control_and_bidi
from camp_cite.model import CheckIssue, Contributor
from camp_cite.names import is_organisation_name
from camp_cite.styles._parse_common import (
    count_listed_authors,
    looks_like_legal_in_text_title,
    parse_reference_author_slot,
    strip_trailing_bracket_qual,
)
from camp_cite.styles.base import (
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionSignals,
)

AUTHOR_AND_RE: Final[re.Pattern[str]] = re.compile(r"\band\b")
AUTHOR_AMP_RE: Final[re.Pattern[str]] = re.compile(r"&")
AVAILABLE_AT_RE: Final[re.Pattern[str]] = re.compile(r"\bAvailable\s++at\s*+:", re.IGNORECASE)
ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Accessed\s*+:[^()]{1,60}\)",
    re.IGNORECASE,
)
RETRIEVED_FROM_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++[^.\n]{0,40}\bfrom\s++https?://",
    re.IGNORECASE,
)
REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s*+[a-z])?|forthcoming(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
BARE_DOI_RE: Final[re.Pattern[str]] = re.compile(r"(?<!/)doi:\s*+10\.", re.IGNORECASE)
UNSW_VOL_LABEL_RE: Final[re.Pattern[str]] = re.compile(r",\s*+vol\.\s*+\d{1,5}\b", re.IGNORECASE)
ET_AL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.?", re.IGNORECASE)
_CASE_V_RE: Final[re.Pattern[str]] = re.compile(r"\bv\.?\s++[A-Z]")


def issue(
    code: str,
    message: str,
    location: str,
    suggestion: str,
    *,
    severity: Literal["error", "warning", "info"] = "error",
) -> CheckIssue:
    """Build a ``CheckIssue`` concisely."""
    return CheckIssue(
        code=code,
        severity=severity,
        message=message,
        location=location,
        suggestion=suggestion,
    )


def parse_sort_author_slot(author_slot: str) -> tuple[str, tuple[Contributor, ...], bool]:
    """Strip trailing qualifiers and parse a reference author slot for sorting."""
    cleaned_slot = strip_trailing_bracket_qual(author_slot).strip()
    is_handle_or_quoted = cleaned_slot.startswith(
        ("@", "'", "\u2018")
    ) or cleaned_slot.casefold().startswith(("u/", "r/"))
    if is_handle_or_quoted:
        return (cleaned_slot, (), False)
    contribs, _is_ed, has_et_al, _warns = parse_reference_author_slot(cleaned_slot)
    return (cleaned_slot, contribs, has_et_al)


def has_any_body_signal(signals: StyleDetectionSignals, extra: int = 0) -> bool:
    """True when any in-text citation style signal was observed in the body."""
    return any(
        (
            signals.cit_amp,
            signals.cit_and,
            signals.cit_as_cited_in,
            signals.cit_cited_in,
            signals.cit_no_date,
            signals.cit_nd,
            signals.cit_no_comma,
            signals.cit_with_comma,
            extra,
        )
    )


def inspect_in_text_citation(
    cit: ExtractedCitationInfo,
    context: InTextCheckContext,
) -> tuple[str, bool, int, bool, bool]:
    """Return ``(safe_raw, is_org, listed_count, has_amp, has_and)`` for one citation."""
    safe_raw = strip_control_and_bidi(cit.raw)
    is_org = is_organisation_name(cit.author_text) or (
        bool(cit.lead_key) and cit.lead_key in context.org_ref_keys
    )
    listed_count = 1 if is_org else count_listed_authors(cit.author_text)
    has_amp = AUTHOR_AMP_RE.search(cit.author_text) is not None
    has_and = AUTHOR_AND_RE.search(cit.author_text) is not None
    return (safe_raw, is_org, listed_count, has_amp, has_and)


def check_parenthetical_amp_narrative_and(
    cit: ExtractedCitationInfo,
    *,
    safe_raw: str,
    is_org: bool,
    has_amp: bool,
    has_and: bool,
    style_name: str,
    and_code: str,
    amp_code: str,
    skip_parenthetical_and: bool = False,
) -> list[CheckIssue]:
    """Check ``&`` inside parentheticals and ``and`` in narratives (APA 7th and UNSW Harvard)."""
    issues: list[CheckIssue] = []
    if (
        cit.form == "parenthetical"
        and has_and
        and not is_org
        and not skip_parenthetical_and
        and not looks_like_legal_in_text_title(cit.author_text)
    ):
        issues.append(
            issue(
                and_code,
                f"Parenthetical citation {safe_raw} uses 'and' instead of '&'.",
                cit.location,
                f"Use '&' inside {style_name} parenthetical citations.",
            )
        )
    if cit.form == "narrative" and has_amp and not is_org:
        issues.append(
            issue(
                amp_code,
                f"Narrative citation {safe_raw} uses '&' instead of 'and'.",
                cit.location,
                f"Spell out 'and' in {style_name} narrative citations.",
            )
        )
    return issues


def check_four_author_et_al_cutoff(
    cit: ExtractedCitationInfo,
    *,
    safe_raw: str,
    is_org: bool,
    listed_count: int,
    context: InTextCheckContext,
    code: str,
    style_name: str,
    roman_et_al: bool,
) -> list[CheckIssue]:
    """Check 4-author ``et al.`` cutoff (both too many listed and premature ``et al.``)."""
    et_al_desc = "roman 'FirstAuthor et al.'" if roman_et_al else "'FirstAuthor et al.'"
    et_al_short = "roman 'et al.'" if roman_et_al else "'et al.'"
    if listed_count >= 4:
        return [
            issue(
                code,
                f"Citation {safe_raw} lists {listed_count} authors in text.",
                cit.location,
                f"{style_name} shortens 4 or more authors to {et_al_desc}.",
            )
        ]
    if (
        not is_org
        and ET_AL_TOKEN_RE.search(cit.author_text) is not None
        and (ref_count := context.ref_author_counts.get((cit.lead_key, cit.year_norm), 0))
        and 1 < ref_count < 4
    ):
        return [
            issue(
                code,
                f"Citation {safe_raw} uses 'et al.' for a {ref_count}-author work.",
                cit.location,
                f"{style_name} lists all authors for works with up to 3 authors; use {et_al_short} only for 4 or more.",
            )
        ]
    return []


def has_forbidden_ref_author_conj(ref: ParsedReferenceInfo, pattern: re.Pattern[str]) -> bool:
    """True when a personal reference author slot contains a forbidden conjunction."""
    return (
        pattern.search(ref.author_slot) is not None
        and "," in ref.author_slot
        and not is_organisation_name(ref.author_slot)
    )


def check_missing_author_year_comma(
    cit: ExtractedCitationInfo,
    *,
    safe_raw: str,
    code: str,
    style_name: str,
) -> list[CheckIssue]:
    """Flag parenthetical author-year citations omitting the required comma (non-legal only)."""
    if (
        cit.form != "parenthetical"
        or not cit.year_raw
        or cit.has_author_year_comma
        or looks_like_legal_in_text_title(cit.author_text)
        or _CASE_V_RE.search(cit.author_text) is not None
    ):
        return []
    return [
        issue(
            code,
            f"Citation {safe_raw} omits the comma between author and year.",
            cit.location,
            f"Place a comma between author and year in {style_name}, e.g. '(Smith, 2020)'.",
        )
    ]
