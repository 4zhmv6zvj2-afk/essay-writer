"""Self-contained APA 7th Edition audit, sorting, missing-field, and style-detection rules."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite._audit_helpers import split_after_title_sentence
from camp_cite.coerce import normalize_source_type, strip_control_and_bidi
from camp_cite.identifiers import is_doi_url
from camp_cite.model import CheckIssue, SourceCard
from camp_cite.names import fold_sort_text, is_organisation_name
from camp_cite.styles._audit_common import (
    ACCESSED_RE,
    AUTHOR_AMP_RE,
    AUTHOR_AND_RE,
    AVAILABLE_AT_RE,
    BARE_DOI_RE,
    REF_DATE_PAREN_RE,
    RETRIEVED_FROM_RE,
    UNSW_VOL_LABEL_RE,
    check_parenthetical_amp_narrative_and,
    has_any_body_signal,
    has_forbidden_ref_author_conj,
    inspect_in_text_citation,
    issue,
    parse_sort_author_slot,
)
from camp_cite.styles._parse_common import (
    base_year_key,
    looks_like_legal_reference_line,
    strip_sort_prefix,
)
from camp_cite.styles.apa7._authors import format_initials, strip_leading_article
from camp_cite.styles.apa7._format import RESERVED_SOURCE_TYPES, is_supported_source_type
from camp_cite.styles.base import (
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)

_URL_TRAILING_PERIOD_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s()]{4,180}\.(?:\s*+$|\s*+\(Accessed)",
    re.IGNORECASE,
)
_PUBLISHER_CITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\.\s++)([A-Z][A-Za-z.\s-]{1,28}(?:,\s*+[A-Z]{2})?)\s*+:\s++([A-Z][A-Za-z0-9&'\s-]{1,48})\.",
)
_APA_REF_DATE_DOT_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+(?:1[5-9]\d{2}|20\d{2}|n\.d\.|in\s++press)[a-z]?(?:,\s*+[^()]{1,35})?\s*+\)\.\s++",
    re.IGNORECASE,
)
_URL_SCAN_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>()\"']{4,260}")
_ENDS_WITH_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![^\s<>()\"'])https?://[^\s<>()\"']++$",
    re.IGNORECASE,
)
_ENDS_WITH_ORIG_WORK_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Original\s++work\s++published\s++[^()]{1,40}\)$",
    re.IGNORECASE,
)
_SINGLE_QUOTED_TITLE_AFTER_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^['\u2018][^'\u2018\u2019]{2,260}['\u2019](?:\s*+,|\.?$)"
)
_APA_JOURNAL_PP_RE: Final[re.Pattern[str]] = re.compile(
    r"\b\d{1,5}(?:\(\d{1,4}[A-Za-z]?\))?,\s*+pp?\.\s*+\d{1,6}"
)


def _apa_fold_sort(text: str) -> str:
    return fold_sort_text(strip_sort_prefix(text)).replace("'", "").replace("\u2019", "")


def check_apa_missing_fields(
    card: SourceCard,
    missing: tuple[str, ...],
    checklist: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Add APA 7th fallback-template guidance when a reserved/unsupported type is used."""
    stype = normalize_source_type(card.source_type)
    if stype in RESERVED_SOURCE_TYPES or not is_supported_source_type(stype):
        note = (
            f"{card.source_id}: Source type '{stype.value}' used the general APA 7th "
            "fallback template — verify formatting against the APA 7th manual."
        )
        return missing, (*checklist, note)
    return missing, checklist


def apa_reference_sort_author_key(author_slot: str) -> tuple[Any, ...]:
    """Compute an APA 7th alphabetical author sort key for a raw reference author slot."""
    cleaned_slot, contribs, _has_et_al = parse_sort_author_slot(author_slot)
    if contribs:
        return tuple(
            (strip_leading_article(_apa_fold_sort(c.literal or c.family)), "")
            if c.is_organisation
            else (_apa_fold_sort(c.family), fold_sort_text(format_initials(c.given)))
            for c in contribs
        )
    return ((strip_leading_article(_apa_fold_sort(cleaned_slot)), ""),)


def apa_reference_sort_key(ref: ParsedReferenceInfo) -> tuple[Any, ...]:
    """APA 7th reference-list order: n.d. (0) < dated year (1, yr) < in press (2)."""
    if ref.date_status == "no_date":
        date_key: tuple[int, int, str] = (0, 0, ref.year_norm)
    elif ref.date_status == "in_press":
        date_key = (2, 0, ref.year_norm)
    else:
        date_key = (1, ref.date_year_int or 0, ref.year_norm)
    title_sort = strip_leading_article(fold_sort_text(ref.after_date))
    return (apa_reference_sort_author_key(ref.author_slot), date_key, title_sort)


def check_apa_in_text_citation(
    cit: ExtractedCitationInfo,
    *,
    context: InTextCheckContext,
) -> tuple[CheckIssue, ...]:
    """Run APA 7th Edition in-text citation lint rules."""
    issues: list[CheckIssue] = []
    safe_raw, is_org, listed_count, has_amp, has_and = inspect_in_text_citation(cit, context)

    if not cit.is_collapsed_continuation:
        issues.extend(
            check_parenthetical_amp_narrative_and(
                cit,
                safe_raw=safe_raw,
                is_org=is_org,
                has_amp=has_amp,
                has_and=has_and,
                style_name="APA 7th",
                and_code="intext-and-in-apa-parenthetical",
                amp_code="intext-ampersand-in-apa-narrative",
            )
        )
        cit_collision_key = (cit.lead_key, base_year_key(cit.year_norm))
        if listed_count >= 3 and cit_collision_key not in context.colliding_lead_years:
            issues.append(
                issue(
                    "intext-et-al-cutoff-apa",
                    f"Citation {safe_raw} lists {listed_count} authors in text.",
                    cit.location,
                    "APA 7th uses 'FirstAuthor et al.' from 3 or more authors on the first citation.",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "cited in":
            issues.append(
                issue(
                    "intext-secondary-connector-apa",
                    f"Citation {safe_raw} uses 'cited in' instead of 'as cited in'.",
                    cit.location,
                    "Use 'as cited in' for secondary sources in APA 7th Edition.",
                )
            )
    if cit.etal_italic is True:
        issues.append(
            issue(
                "intext-etal-italic-apa",
                f"Citation {safe_raw} italicises 'et al.'.",
                cit.location,
                "Set 'et al.' in roman (non-italic) type in APA 7th Edition.",
                severity="warning",
            )
        )
    if cit.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            issue(
                "intext-nodate-format-apa",
                f"Citation {safe_raw} uses 'no date' instead of 'n.d.'.",
                cit.location,
                "Use 'n.d.' in APA 7th Edition.",
            )
        )
    return tuple(issues)


def is_apa_reference_italic_exempt(ref: ParsedReferenceInfo) -> bool:
    """APA 7th legal statutes and cases are roman-only in the reference list."""
    return looks_like_legal_reference_line(ref.raw)


def check_apa_reference_entry(ref: ParsedReferenceInfo) -> tuple[CheckIssue, ...]:
    """Run APA 7th Edition reference-list formatting lint rules."""
    issues: list[CheckIssue] = []
    loc = ref.location
    is_legal = looks_like_legal_reference_line(ref.raw)

    if not is_legal:
        if ref.has_unparen_year and not ref.has_paren_year:
            issues.append(
                issue(
                    "ref-unparenthesized-year-in-apa",
                    f"{loc} uses an unparenthesized publication year.",
                    loc,
                    "Enclose the publication year in parentheses followed by a period in APA 7th, e.g. 'Smith, A. (2023).'.",
                )
            )

        if ref.has_paren_year:
            date_pos_m = REF_DATE_PAREN_RE.search(
                ref.raw, max(0, len(ref.author_slot))
            ) or REF_DATE_PAREN_RE.search(ref.raw)
            if date_pos_m is not None and not ref.raw[date_pos_m.end() :].startswith("."):
                issues.append(
                    issue(
                        "ref-missing-period-after-year-apa",
                        f"{loc} is missing a period after '({strip_control_and_bidi(ref.year_raw)})'.",
                        loc,
                        "Place a period after the publication year in APA 7th references, e.g. '(2023).'.",
                    )
                )

        if _SINGLE_QUOTED_TITLE_AFTER_DATE_RE.match(ref.after_date.lstrip(". ")):
            issues.append(
                issue(
                    "ref-single-quoted-title-in-apa",
                    f"{loc} encloses the article/chapter title in single quotation marks (Harvard style).",
                    loc,
                    "Remove single quotation marks around titles in APA 7th Edition.",
                )
            )

        if UNSW_VOL_LABEL_RE.search(ref.after_date):
            issues.append(
                issue(
                    "ref-vol-label-in-apa",
                    f"{loc} uses 'vol.' label before volume number (UNSW Harvard style).",
                    loc,
                    "Format journal volume and issue without 'vol.' or 'no.' in APA 7th, e.g. '12(3)'.",
                )
            )

        if _APA_JOURNAL_PP_RE.search(ref.after_date):
            issues.append(
                issue(
                    "ref-journal-page-prefix-in-apa",
                    f"{loc} uses 'p.'/'pp.' before journal page numbers (Harvard style).",
                    loc,
                    "Omit 'p.'/'pp.' before journal article page ranges in APA 7th Edition.",
                )
            )

    if AVAILABLE_AT_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-available-at-in-apa",
                f"{loc} includes 'Available at:' (Harvard style).",
                loc,
                "Remove 'Available at:' and provide the direct https://doi.org/... or URL.",
            )
        )

    if ACCESSED_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-accessed-in-apa",
                f"{loc} includes '(Accessed: ...)' (forbidden on static pages in APA 7th).",
                loc,
                "Remove '(Accessed: ...)'; APA 7th only uses 'Retrieved Month Day, Year, from ...' for dynamic pages.",
            )
        )

    if BARE_DOI_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-bare-doi-in-apa",
                f"{loc} uses a bare 'doi:' label instead of an https://doi.org/ link.",
                loc,
                "Format DOIs as full 'https://doi.org/...' URLs in APA 7th.",
            )
        )

    if _URL_TRAILING_PERIOD_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-url-trailing-period-apa",
                f"{loc} ends a DOI or URL with a trailing period.",
                loc,
                "Remove the trailing period after a DOI or URL in APA 7th Edition.",
            )
        )

    if ref.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            issue(
                "ref-nodate-format-apa",
                f"{loc} uses '(no date)' instead of '(n.d.)'.",
                loc,
                "Use '(n.d.).' in APA 7th Edition.",
            )
        )

    if has_forbidden_ref_author_conj(ref, AUTHOR_AND_RE):
        issues.append(
            issue(
                "ref-and-in-apa",
                f"{loc} joins authors with 'and' instead of '&'.",
                loc,
                "Use '&' before the final author in APA 7th references.",
            )
        )

    date_m = REF_DATE_PAREN_RE.search(ref.raw)
    if date_m is not None:
        after_date = ref.raw[date_m.end() :].lstrip(". ")
        post_title = split_after_title_sentence(after_date)
        if post_title:
            post_title_no_url = re.sub(r"https?://\S+", "", post_title)
            post_title_no_url = AVAILABLE_AT_RE.sub("", post_title_no_url)
            post_title_no_url = ACCESSED_RE.sub("", post_title_no_url).lstrip()
            city_m = _PUBLISHER_CITY_RE.search(post_title_no_url)
            if city_m is not None and city_m.group(1).strip().casefold() not in {
                "available at",
                "accessed",
                "doi",
                "in",
            }:
                issues.append(
                    issue(
                        "ref-publisher-city-in-apa",
                        f"{loc} includes a publisher city ('{strip_control_and_bidi(city_m.group(1)).strip()}:').",
                        loc,
                        "Omit publisher location/city in APA 7th Edition.",
                    )
                )

    if (
        not is_legal
        and ref.raw
        and ref.raw[-1] not in ".?!"
        and _ENDS_WITH_URL_RE.search(ref.raw) is None
        and _ENDS_WITH_ORIG_WORK_RE.search(ref.raw) is None
    ):
        issues.append(
            issue(
                "ref-missing-terminal-period-apa",
                f"{loc} is missing a closing period.",
                loc,
                "End each APA 7th reference entry (without a trailing DOI/URL) with a period.",
                severity="warning",
            )
        )

    return tuple(issues)


def score_apa_style_detection(signals: StyleDetectionSignals) -> StyleDetectionScore:
    """Score APA 7th compatibility and evidence across body and reference signals."""
    body_compatible = (
        signals.cit_and == 0
        and signals.cit_cited_in == 0
        and signals.cit_no_date == 0
        and signals.cit_no_comma == 0
    )
    body_score = (
        signals.cit_amp * 2
        + signals.cit_as_cited_in * 3
        + signals.cit_nd * 2
        + signals.cit_with_comma
    )
    ref_strong = 0
    ref_soft = 0
    for line in signals.parsed_ref_lines:
        raw = line.raw
        if not raw:
            continue
        author_slot_is_org = is_organisation_name(line.author_slot)
        if line.has_paren_date and (
            RETRIEVED_FROM_RE.search(raw) is not None
            or line.paren_date_token.casefold().startswith("n.d")
            or (
                "," in line.author_slot
                and AUTHOR_AMP_RE.search(line.author_slot) is not None
                and not author_slot_is_org
            )
            or (
                AVAILABLE_AT_RE.search(raw) is None
                and any(is_doi_url(tok) for tok in _URL_SCAN_RE.findall(raw))
            )
        ):
            ref_strong += 1
        if (
            line.has_paren_date
            and not line.is_legal_reporter
            and _APA_REF_DATE_DOT_RE.search(raw) is not None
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
