"""Self-contained APA 7th Edition audit, sorting, missing-field, and style-detection rules."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite._audit_helpers import split_after_title_sentence
from camp_cite.coerce import normalize_source_type, strip_control_and_bidi
from camp_cite.identifiers import is_doi_url
from camp_cite.model import CheckIssue, SourceCard
from camp_cite.names import fold_sort_text, is_organisation_name
from camp_cite.styles._parse_common import (
    base_year_key,
    count_listed_authors,
    looks_like_legal_in_text_title,
    looks_like_legal_reference_line,
    parse_reference_author_slot,
    strip_sort_prefix,
    strip_trailing_bracket_qual,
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

_AUTHOR_AND_RE: Final[re.Pattern[str]] = re.compile(r"\band\b")
_AUTHOR_AMP_RE: Final[re.Pattern[str]] = re.compile(r"&")
_AVAILABLE_AT_RE: Final[re.Pattern[str]] = re.compile(r"\bAvailable\s++at\s*+:", re.IGNORECASE)
_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Accessed\s*+:[^()]{1,60}\)",
    re.IGNORECASE,
)
_RETRIEVED_FROM_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++[^.\n]{0,40}\bfrom\s++https?://",
    re.IGNORECASE,
)
_BARE_DOI_RE: Final[re.Pattern[str]] = re.compile(r"(?<!/)doi:\s*+10\.", re.IGNORECASE)
_URL_TRAILING_PERIOD_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s()]{4,180}\.(?:\s*+$|\s*+\(Accessed)",
    re.IGNORECASE,
)
_PUBLISHER_CITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\.\s++)([A-Z][A-Za-z.\s-]{1,28}(?:,\s*+[A-Z]{2})?)\s*+:\s++([A-Z][A-Za-z0-9&'\s-]{1,48})\.",
)
_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s*+[a-z])?|forthcoming(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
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
_UNSW_VOL_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+vol\.\s*+\d{1,5}\b",
    re.IGNORECASE,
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
    cleaned_slot = strip_trailing_bracket_qual(author_slot).strip()
    is_handle_or_quoted = cleaned_slot.startswith(
        ("@", "'", "\u2018")
    ) or cleaned_slot.casefold().startswith(("u/", "r/"))
    contribs, _is_ed, _has_et_al, _warns = (
        ((), False, False, ()) if is_handle_or_quoted else parse_reference_author_slot(cleaned_slot)
    )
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
    safe_raw = strip_control_and_bidi(cit.raw)
    is_org = is_organisation_name(cit.author_text) or (
        bool(cit.lead_key) and cit.lead_key in context.org_ref_keys
    )
    listed_count = 1 if is_org else count_listed_authors(cit.author_text)
    has_amp = _AUTHOR_AMP_RE.search(cit.author_text) is not None
    has_and = _AUTHOR_AND_RE.search(cit.author_text) is not None
    is_legal_t = looks_like_legal_in_text_title(cit.author_text)

    if not cit.is_collapsed_continuation:
        if cit.form == "parenthetical" and has_and and not is_org and not is_legal_t:
            issues.append(
                CheckIssue(
                    code="intext-and-in-apa-parenthetical",
                    severity="error",
                    message=f"Parenthetical citation {safe_raw} uses 'and' instead of '&'.",
                    location=cit.location,
                    suggestion="Use '&' inside APA 7th parenthetical citations.",
                )
            )
        if cit.form == "narrative" and has_amp and not is_org:
            issues.append(
                CheckIssue(
                    code="intext-ampersand-in-apa-narrative",
                    severity="error",
                    message=f"Narrative citation {safe_raw} uses '&' instead of 'and'.",
                    location=cit.location,
                    suggestion="Spell out 'and' in APA 7th narrative citations.",
                )
            )
        cit_collision_key = (cit.lead_key, base_year_key(cit.year_norm))
        if listed_count >= 3 and cit_collision_key not in context.colliding_lead_years:
            issues.append(
                CheckIssue(
                    code="intext-et-al-cutoff-apa",
                    severity="error",
                    message=f"Citation {safe_raw} lists {listed_count} authors in text.",
                    location=cit.location,
                    suggestion="APA 7th uses 'FirstAuthor et al.' from 3 or more authors on the first citation.",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "cited in":
            issues.append(
                CheckIssue(
                    code="intext-secondary-connector-apa",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'cited in' instead of 'as cited in'.",
                    location=cit.location,
                    suggestion="Use 'as cited in' for secondary sources in APA 7th Edition.",
                )
            )
    if cit.etal_italic is True:
        issues.append(
            CheckIssue(
                code="intext-etal-italic-apa",
                severity="warning",
                message=f"Citation {safe_raw} italicises 'et al.'.",
                location=cit.location,
                suggestion="Set 'et al.' in roman (non-italic) type in APA 7th Edition.",
            )
        )
    if cit.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            CheckIssue(
                code="intext-nodate-format-apa",
                severity="error",
                message=f"Citation {safe_raw} uses 'no date' instead of 'n.d.'.",
                location=cit.location,
                suggestion="Use 'n.d.' in APA 7th Edition.",
            )
        )
    return tuple(issues)


def is_apa_reference_italic_exempt(ref: ParsedReferenceInfo) -> bool:
    """APA 7th legal statutes and cases are roman-only in the reference list."""
    return looks_like_legal_reference_line(ref.raw)


def check_apa_reference_entry(ref: ParsedReferenceInfo) -> tuple[CheckIssue, ...]:
    """Run APA 7th Edition reference-list formatting lint rules."""
    issues: list[CheckIssue] = []
    is_legal = looks_like_legal_reference_line(ref.raw)
    if not is_legal:
        if ref.has_unparen_year and not ref.has_paren_year:
            issues.append(
                CheckIssue(
                    code="ref-unparenthesized-year-in-apa",
                    severity="error",
                    message=f"{ref.location} uses an unparenthesized publication year.",
                    location=ref.location,
                    suggestion="Enclose the publication year in parentheses followed by a period in APA 7th, e.g. 'Smith, A. (2023).'.",
                )
            )
        if ref.has_paren_year:
            date_pos_m = _REF_DATE_PAREN_RE.search(
                ref.raw, max(0, len(ref.author_slot))
            ) or _REF_DATE_PAREN_RE.search(ref.raw)
            if date_pos_m is not None and not ref.raw[date_pos_m.end() :].startswith("."):
                issues.append(
                    CheckIssue(
                        code="ref-missing-period-after-year-apa",
                        severity="error",
                        message=f"{ref.location} is missing a period after '({strip_control_and_bidi(ref.year_raw)})'.",
                        location=ref.location,
                        suggestion="Place a period after the publication year in APA 7th references, e.g. '(2023).'.",
                    )
                )
        if _SINGLE_QUOTED_TITLE_AFTER_DATE_RE.match(ref.after_date.lstrip(". ")):
            issues.append(
                CheckIssue(
                    code="ref-single-quoted-title-in-apa",
                    severity="error",
                    message=f"{ref.location} encloses the article/chapter title in single quotation marks (Harvard style).",
                    location=ref.location,
                    suggestion="Remove single quotation marks around titles in APA 7th Edition.",
                )
            )
        if _UNSW_VOL_LABEL_RE.search(ref.after_date):
            issues.append(
                CheckIssue(
                    code="ref-vol-label-in-apa",
                    severity="error",
                    message=f"{ref.location} uses 'vol.' label before volume number (UNSW Harvard style).",
                    location=ref.location,
                    suggestion="Format journal volume and issue without 'vol.' or 'no.' in APA 7th, e.g. '12(3)'.",
                )
            )
        if _APA_JOURNAL_PP_RE.search(ref.after_date):
            issues.append(
                CheckIssue(
                    code="ref-journal-page-prefix-in-apa",
                    severity="error",
                    message=f"{ref.location} uses 'p.'/'pp.' before journal page numbers (Harvard style).",
                    location=ref.location,
                    suggestion="Omit 'p.'/'pp.' before journal article page ranges in APA 7th Edition.",
                )
            )
    if _AVAILABLE_AT_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-available-at-in-apa",
                severity="error",
                message=f"{ref.location} includes 'Available at:' (Harvard style).",
                location=ref.location,
                suggestion="Remove 'Available at:' and provide the direct https://doi.org/... or URL.",
            )
        )
    if _ACCESSED_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-accessed-in-apa",
                severity="error",
                message=f"{ref.location} includes '(Accessed: ...)' (forbidden on static pages in APA 7th).",
                location=ref.location,
                suggestion="Remove '(Accessed: ...)'; APA 7th only uses 'Retrieved Month Day, Year, from ...' for dynamic pages.",
            )
        )
    if _BARE_DOI_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-bare-doi-in-apa",
                severity="error",
                message=f"{ref.location} uses a bare 'doi:' label instead of an https://doi.org/ link.",
                location=ref.location,
                suggestion="Format DOIs as full 'https://doi.org/...' URLs in APA 7th.",
            )
        )
    if _URL_TRAILING_PERIOD_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-url-trailing-period-apa",
                severity="error",
                message=f"{ref.location} ends a DOI or URL with a trailing period.",
                location=ref.location,
                suggestion="Remove the trailing period after a DOI or URL in APA 7th Edition.",
            )
        )
    if ref.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            CheckIssue(
                code="ref-nodate-format-apa",
                severity="error",
                message=f"{ref.location} uses '(no date)' instead of '(n.d.)'.",
                location=ref.location,
                suggestion="Use '(n.d.).' in APA 7th Edition.",
            )
        )
    if (
        _AUTHOR_AND_RE.search(ref.author_slot)
        and "," in ref.author_slot
        and not is_organisation_name(ref.author_slot)
    ):
        issues.append(
            CheckIssue(
                code="ref-and-in-apa",
                severity="error",
                message=f"{ref.location} joins authors with 'and' instead of '&'.",
                location=ref.location,
                suggestion="Use '&' before the final author in APA 7th references.",
            )
        )
    # Check publisher city in publisher segment (after the title sentence, excluding URLs/Available at)
    date_m = _REF_DATE_PAREN_RE.search(ref.raw)
    if date_m is not None:
        after_date = ref.raw[date_m.end() :].lstrip(". ")
        post_title = split_after_title_sentence(after_date)
        if post_title:
            post_title_no_url = re.sub(r"https?://\S+", "", post_title)
            post_title_no_url = _AVAILABLE_AT_RE.sub("", post_title_no_url)
            post_title_no_url = _ACCESSED_RE.sub("", post_title_no_url).lstrip()
            city_m = _PUBLISHER_CITY_RE.search(post_title_no_url)
            if city_m is not None and city_m.group(1).strip().casefold() not in {
                "available at",
                "accessed",
                "doi",
                "in",
            }:
                issues.append(
                    CheckIssue(
                        code="ref-publisher-city-in-apa",
                        severity="error",
                        message=f"{ref.location} includes a publisher city ('{strip_control_and_bidi(city_m.group(1)).strip()}:').",
                        location=ref.location,
                        suggestion="Omit publisher location/city in APA 7th Edition.",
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
            CheckIssue(
                code="ref-missing-terminal-period-apa",
                severity="warning",
                message=f"{ref.location} is missing a closing period.",
                location=ref.location,
                suggestion="End each APA 7th reference entry (without a trailing DOI/URL) with a period.",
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
    has_body_signal = any(
        (
            signals.cit_amp,
            signals.cit_and,
            signals.cit_as_cited_in,
            signals.cit_cited_in,
            signals.cit_no_date,
            signals.cit_nd,
            signals.cit_no_comma,
            signals.cit_with_comma,
        )
    )

    ref_strong = 0
    ref_soft = 0
    for line in signals.parsed_ref_lines:
        raw = line.raw
        if not raw:
            continue
        author_slot_is_org = is_organisation_name(line.author_slot)
        if line.has_paren_date and (
            _RETRIEVED_FROM_RE.search(raw) is not None
            or line.paren_date_token.casefold().startswith("n.d")
            or (
                "," in line.author_slot
                and _AUTHOR_AMP_RE.search(line.author_slot) is not None
                and not author_slot_is_org
            )
            or (
                _AVAILABLE_AT_RE.search(raw) is None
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
        has_body_signal=has_body_signal,
        exclusive_body=False,
        ref_strong=ref_strong,
        ref_soft=ref_soft,
    )
