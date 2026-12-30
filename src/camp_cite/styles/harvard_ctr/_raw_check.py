"""Problem 2 raw-text checking, sorting re-exports, and style-detection hooks for UK CTR Harvard."""

from __future__ import annotations

import re
from typing import Final

from camp_cite.coerce import normalize_source_type
from camp_cite.model import CheckIssue, SourceCard, SourceType
from camp_cite.names import is_organisation_name
from camp_cite.styles._audit_common import (
    ACCESSED_RE,
    AUTHOR_AND_RE,
    AVAILABLE_AT_RE,
    check_four_author_et_al_cutoff,
    check_missing_author_year_comma,
    has_any_body_signal,
    inspect_in_text_citation,
    issue,
)
from camp_cite.styles.base import (
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_ctr._audit_sort import (
    ctr_reference_sort_author_key as ctr_reference_sort_author_key,
)
from camp_cite.styles.harvard_ctr._audit_sort import (
    ctr_reference_sort_key as ctr_reference_sort_key,
)
from camp_cite.styles.harvard_ctr._author_text import is_ctr_film_or_tv_title_led
from camp_cite.styles.harvard_ctr._raw_check_ref import (
    check_ctr_reference_entry as check_ctr_reference_entry,
)
from camp_cite.styles.harvard_ctr._raw_check_ref import is_ctr_roman_case_line

__all__ = [
    "check_ctr_in_text_citation",
    "check_ctr_reference_entry",
    "ctr_reference_sort_author_key",
    "ctr_reference_sort_key",
    "is_ctr_reference_italic_exempt",
    "is_ctr_title_led_without_author",
    "score_ctr_style_detection",
]

_HARVARD_REF_DATE_NO_DOT_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+(?:1[5-9]\d{2}|20\d{2}|no\s++date|in\s++press)[a-z]?\s*+\)\s++(?!\.)",
    re.IGNORECASE,
)
_SINGLE_QUOTED_REF_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"\)\s++['\u2018][^'\u2018\u2019]{2,200}['\u2019]",
)
_CTR_SOCIAL_AFTER_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"\(\d{4}[a-z]?\)\s++['\u2018]")
_CTR_SOCIAL_PLATFORM_TAIL_RE: Final[re.Pattern[str]] = re.compile(r"['\u2019]\s++\[[^\]\n]{1,60}\]")
_HYPHEN_LOCATOR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:pp?|paras?|chs?|chapters?|ss?|secs?|sections?|figs?|tables?|lines?)\.?\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+-\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)",
    re.IGNORECASE,
)
_CTR_DATASET_ROMAN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\d{4}[a-z]?\)\s++['\u2018][^'\u2018\u2019]{2,260}['\u2019](?:\s*+\([^)]{1,40}\))?\.\s++(?:Available\s++at:|[A-Z])",
    re.IGNORECASE,
)
_CTR_AI_ROMAN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\d{4}[a-z]?\)\s++(?:AI-generated\s++|[^.\n]{1,80}\bresponse\s++to\s++)", re.IGNORECASE
)


def _is_ctr_social_ref_line(text: str) -> bool:
    m = _CTR_SOCIAL_AFTER_YEAR_RE.search(text)
    if m is None:
        return False
    rest = text[m.end() - 1 :]
    avail_idx = rest.casefold().find("available at:")
    window = rest[:avail_idx] if avail_idx > 0 else rest
    tail_m = _CTR_SOCIAL_PLATFORM_TAIL_RE.search(window)
    if tail_m is None:
        return False
    bracket_low = tail_m.group(0).casefold()
    return not any(tok in bracket_low for tok in ("preprint", "thesis", "dissertation"))


def is_ctr_title_led_without_author(card: SourceCard) -> bool:
    """True when Cite Them Right treats an audiovisual card as title-led without authors."""
    stype = normalize_source_type(card.source_type)
    if stype != SourceType.AUDIOVISUAL:
        return False
    return is_ctr_film_or_tv_title_led(
        {
            "source_type": stype.value,
            "raw_source_type": card.raw_source_type,
            "genre": card.genre,
            "container": card.container_title,
            "part_label": card.part_label,
            "other_contributors": [{"role": c.role} for c in card.other_contributors],
        }
    )


def check_ctr_in_text_citation(
    cit: ExtractedCitationInfo,
    *,
    context: InTextCheckContext,
) -> tuple[CheckIssue, ...]:
    """Run UK Cite Them Right Harvard in-text citation lint rules."""
    issues: list[CheckIssue] = []
    safe_raw, is_org, listed_count, has_amp, _has_and = inspect_in_text_citation(cit, context)
    if not cit.is_collapsed_continuation:
        issues.extend(
            check_missing_author_year_comma(
                cit,
                safe_raw=safe_raw,
                code="intext-missing-comma-in-harvard",
                style_name="Harvard (Cite Them Right, UK)",
            )
        )
        if has_amp and not is_org:
            issues.append(
                issue(
                    "intext-ampersand-in-harvard",
                    f"Citation {safe_raw} uses '&' instead of 'and'.",
                    cit.location,
                    "Use 'and' between authors in Harvard (Cite Them Right, UK).",
                )
            )
        issues.extend(
            check_four_author_et_al_cutoff(
                cit,
                safe_raw=safe_raw,
                is_org=is_org,
                listed_count=listed_count,
                context=context,
                code="intext-et-al-cutoff-harvard",
                style_name="Harvard (Cite Them Right, UK)",
                roman_et_al=False,
            )
        )
        if cit.etal_italic is False:
            issues.append(
                issue(
                    "intext-etal-not-italic-harvard",
                    f"Citation {safe_raw} does not italicise 'et al.'.",
                    cit.location,
                    "Italicise 'et al.' in Cite Them Right (13th ed.).",
                    severity="warning",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "as cited in":
            issues.append(
                issue(
                    "intext-secondary-connector-harvard",
                    f"Citation {safe_raw} uses 'as cited in'.",
                    cit.location,
                    "Use 'cited in' (without 'as') in Harvard (Cite Them Right, UK).",
                )
            )
    if cit.year_raw.strip().casefold().startswith("n.d"):
        issues.append(
            issue(
                "intext-nodate-format-harvard",
                f"Citation {safe_raw} uses 'n.d.' instead of 'no date'.",
                cit.location,
                "Use 'no date' in Harvard (Cite Them Right, UK).",
            )
        )
    if cit.locator_raw and _HYPHEN_LOCATOR_RANGE_RE.search(cit.locator_raw):
        issues.append(
            issue(
                "intext-hyphen-page-range-harvard",
                f"Citation {safe_raw} uses an ASCII hyphen in a locator range.",
                cit.location,
                "Use an en-dash ('\u2013') in locator ranges in Cite Them Right (13th ed.), e.g. 'pp. 10\u201320'.",
            )
        )
    return tuple(issues)


def is_ctr_reference_italic_exempt(ref: ParsedReferenceInfo) -> bool:
    """CTR social media posts, roman cases, datasets (G17.3), and AI responses (G33.1/G33.3) are roman-only."""
    return (
        _is_ctr_social_ref_line(ref.raw)
        or is_ctr_roman_case_line(ref.raw)
        or _CTR_DATASET_ROMAN_RE.search(ref.raw) is not None
        or _CTR_AI_ROMAN_RE.search(ref.raw) is not None
    )


def score_ctr_style_detection(signals: StyleDetectionSignals) -> StyleDetectionScore:
    """Score UK Cite Them Right Harvard compatibility and evidence across body and references."""
    body_compatible = (
        signals.cit_amp == 0
        and signals.cit_as_cited_in == 0
        and signals.cit_nd == 0
        and signals.cit_no_comma == 0
    )
    body_score = (
        signals.cit_and * 3
        + signals.cit_cited_in * 2
        + signals.cit_no_date * 3
        + signals.cit_with_comma
    )
    ref_strong = 0
    ref_soft = 0
    for line in signals.parsed_ref_lines:
        raw = line.raw
        if not raw:
            continue
        author_slot_is_org = is_organisation_name(line.author_slot)
        if (
            AVAILABLE_AT_RE.search(raw) is not None
            or ACCESSED_RE.search(raw) is not None
            or (line.has_paren_date and _SINGLE_QUOTED_REF_TITLE_RE.search(raw) is not None)
            or (line.has_paren_date and line.paren_date_token.casefold().startswith("no date"))
            or (
                line.has_paren_date
                and "," in line.author_slot
                and AUTHOR_AND_RE.search(line.author_slot) is not None
                and not author_slot_is_org
            )
        ):
            ref_strong += 1
        if (
            line.has_paren_date
            and not line.is_legal_reporter
            and _HARVARD_REF_DATE_NO_DOT_RE.search(raw) is not None
        ):
            ref_soft += 1
    return StyleDetectionScore(
        body_compatible=body_compatible,
        body_score=body_score,
        has_body_signal=has_any_body_signal(signals),
        exclusive_body=False,
        ref_strong=ref_strong,
        ref_soft=ref_soft,
    )
