"""Self-contained UK Cite Them Right Harvard audit, sorting, missing-field, and style-detection rules."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite._audit_helpers import is_colon_branded_publisher_imprint
from camp_cite.coerce import normalize_source_type, strip_control_and_bidi
from camp_cite.model import CheckIssue, SourceCard, SourceType
from camp_cite.names import fold_sort_text, is_organisation_name, is_surname_particle
from camp_cite.styles._parse_common import (
    count_listed_authors,
    looks_like_legal_reference_line,
    parse_reference_author_slot,
    strip_sort_prefix,
    strip_trailing_bracket_qual,
)
from camp_cite.styles.base import (
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_ctr._authors import given_initials, is_ctr_film_or_tv_title_led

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
_HARVARD_REF_DATE_NO_DOT_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+(?:1[5-9]\d{2}|20\d{2}|no\s++date|in\s++press)[a-z]?\s*+\)\s++(?!\.)",
    re.IGNORECASE,
)
_SINGLE_QUOTED_REF_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"\)\s++['\u2018][^'\u2018\u2019]{2,200}['\u2019]",
)
_CTR_SOCIAL_AFTER_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\d{4}[a-z]?\)\s++['\u2018]",
)
_CTR_SOCIAL_PLATFORM_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2019]\s++\[[^\]\n]{1,60}\]",
)
_CASE_V_HEAD_RE: Final[re.Pattern[str]] = re.compile(r"\bv\.?\s++[A-Z]")
_REF_DATE_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:-[a-z]|\s*+[a-z])?|no\s++date(?:\s++[a-z])?|in\s++press(?:-[a-z]|\s*+[a-z])?|forthcoming(?:\s++[a-z])?)(?:,\s*+[^()]{1,40})?\s*+\)",
    re.IGNORECASE,
)
_BARE_HTTP_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s<>()\"']{4,260}",
    re.IGNORECASE,
)
_UNSW_VOL_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+vol\.\s*+\d{1,5}\b",
    re.IGNORECASE,
)
_BARE_DOI_RE: Final[re.Pattern[str]] = re.compile(r"(?<!/)doi:\s*+10\.", re.IGNORECASE)
_URL_TRAILING_PERIOD_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s()]{4,220}\.(?:\s*+$)",
    re.IGNORECASE,
)
_ENDS_WITH_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s<>()\"']+$",
    re.IGNORECASE,
)
_PUBLISHER_CITY_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z][A-Za-z.\s,'-]{1,36})\s*+:\s++([A-Z0-9][A-Za-z0-9&'.\s-]{1,60})$",
)
_ARTICLE_NUMBER_PHRASE_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+article\s++(?:number|no\.?)\s++[A-Za-z0-9]",
    re.IGNORECASE,
)
_HYPHEN_PAGE_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"\bpp\.\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+-\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)",
    re.IGNORECASE,
)
_HYPHEN_LOCATOR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:pp?|paras?|chs?|chapters?|ss?|secs?|sections?|figs?|tables?|lines?)\.?\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+-\s*+(?:[A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)",
    re.IGNORECASE,
)
_CTR_DATASET_ROMAN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\d{4}[a-z]?\)\s++['\u2018][^'\u2018\u2019]{2,260}['\u2019](?:\s*+\([^)]{1,40}\))?\.\s++(?:Available\s++at:|[A-Z])",
    re.IGNORECASE,
)
_CTR_AI_ROMAN_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\d{4}[a-z]?\)\s++(?:AI-generated\s++|[^.\n]{1,80}\bresponse\s++to\s++)",
    re.IGNORECASE,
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
    if any(tok in bracket_low for tok in ("preprint", "thesis", "dissertation")):
        return False
    return True


def _is_ctr_roman_case_line(text: str) -> bool:
    if not text.startswith(("'", "\u2018")):
        return False
    return looks_like_legal_reference_line(text) or bool(_CASE_V_HEAD_RE.search(text[:220]))


def _demote_particles(family: str) -> tuple[str, str]:
    """Demote lowercase surname particles (e.g. ``van der Berg`` -> ``berg``, ``De Vries`` stays ``de vries``)."""
    words = family.split()
    if len(words) <= 1:
        return (fold_sort_text(family), "")
    idx = 0
    while idx < len(words) - 1 and is_surname_particle(words[idx]):
        idx += 1
    if idx == 0:
        return (fold_sort_text(family), "")
    return (
        fold_sort_text(" ".join(words[idx:])),
        fold_sort_text(" ".join(words[:idx])),
    )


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


def check_ctr_missing_fields(
    card: SourceCard,
    missing: tuple[str, ...],
    checklist: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Add UK Cite Them Right (13th ed.) required-field checks (accessed dates; no publisher_place)."""
    m_list = list(missing)
    c_list = list(checklist)
    label = card.source_id
    stype = normalize_source_type(card.source_type)
    is_adv_online = (
        card.published_date is not None
        and card.published_date.status in {"in_press", "advance_online"}
    ) or card.genre.strip().casefold() in {"in press", "pre-proof", "preproof", "advance online"}
    needs_accessed = card.accessed_date is None and (
        (bool(card.url.strip()) and not card.doi.strip())
        or (is_adv_online and bool(card.doi.strip()))
    )

    if needs_accessed and "accessed_date" not in m_list:
        if stype == SourceType.WEBPAGE:
            desc = "webpage"
        elif stype == SourceType.SOCIAL_MEDIA:
            desc = "online social media post"
        elif stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
            desc = "online legal source"
        elif is_adv_online and card.doi.strip():
            desc = "advance online (in press / pre-proof) source"
        else:
            desc = "online source"
        m_list.append("accessed_date")
        c_list.append(
            f"{label}: Missing accessed date for {desc} (Cite Them Right (13th ed.) includes '(Accessed: Day Month Year)')."
        )

    return tuple(m_list), tuple(c_list)


def ctr_reference_sort_author_key(author_slot: str) -> tuple[Any, ...]:
    """Compute a CTR alphabetical author sort key: ``((lead_main, lead_particle, lead_initials), count, rest)``."""
    cleaned_slot = strip_trailing_bracket_qual(author_slot).strip()
    is_handle_or_quoted = cleaned_slot.startswith(
        ("@", "'", "\u2018")
    ) or cleaned_slot.casefold().startswith(("u/", "r/"))
    contribs, _is_ed, has_et_al, _warns = (
        ((), False, False, ()) if is_handle_or_quoted else parse_reference_author_slot(cleaned_slot)
    )
    if contribs:
        tuples: list[tuple[str, str, str]] = []
        for c in contribs:
            if c.is_organisation:
                tuples.append((fold_sort_text(strip_sort_prefix(c.literal or c.family)), "", ""))
            else:
                main, particle = _demote_particles(strip_sort_prefix(c.family))
                tuples.append((main, particle, fold_sort_text(given_initials(c.given))))
        count = 4 if (has_et_al and len(tuples) < 4) else len(tuples)
        return (tuples[0], count, tuple(tuples[1:]))
    return ((fold_sort_text(strip_sort_prefix(cleaned_slot)), "", ""), 1, ())


def ctr_reference_sort_key(ref: ParsedReferenceInfo) -> tuple[Any, ...]:
    """CTR reference-list order: dated year (0, yr) < undated (1)."""
    if ref.date_status == "dated" and ref.date_year_int is not None:
        date_key: tuple[int, int, str] = (0, ref.date_year_int, ref.year_norm)
    else:
        date_key = (1, 0, ref.year_norm)
    return (
        ctr_reference_sort_author_key(ref.author_slot),
        date_key,
        fold_sort_text(ref.after_date),
    )


def check_ctr_in_text_citation(
    cit: ExtractedCitationInfo,
    *,
    context: InTextCheckContext,
) -> tuple[CheckIssue, ...]:
    """Run UK Cite Them Right Harvard in-text citation lint rules."""
    issues: list[CheckIssue] = []
    safe_raw = strip_control_and_bidi(cit.raw)
    is_org = is_organisation_name(cit.author_text) or (
        bool(cit.lead_key) and cit.lead_key in context.org_ref_keys
    )
    listed_count = 1 if is_org else count_listed_authors(cit.author_text)
    has_amp = _AUTHOR_AMP_RE.search(cit.author_text) is not None

    if not cit.is_collapsed_continuation:
        if has_amp and not is_org:
            issues.append(
                CheckIssue(
                    code="intext-ampersand-in-harvard",
                    severity="error",
                    message=f"Citation {safe_raw} uses '&' instead of 'and'.",
                    location=cit.location,
                    suggestion="Use 'and' between authors in Harvard (Cite Them Right, UK).",
                )
            )
        if listed_count >= 4:
            issues.append(
                CheckIssue(
                    code="intext-et-al-cutoff-harvard",
                    severity="error",
                    message=f"Citation {safe_raw} lists {listed_count} authors in text.",
                    location=cit.location,
                    suggestion="Harvard (Cite Them Right, UK) shortens 4 or more authors to 'FirstAuthor et al.'.",
                )
            )
        elif (
            not is_org
            and re.search(r"\bet\s++al\.?", cit.author_text, re.IGNORECASE) is not None
            and (ref_count := context.ref_author_counts.get((cit.lead_key, cit.year_norm), 0))
            and 1 < ref_count < 4
        ):
            issues.append(
                CheckIssue(
                    code="intext-et-al-cutoff-harvard",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'et al.' for a {ref_count}-author work.",
                    location=cit.location,
                    suggestion="Harvard (Cite Them Right, UK) lists all authors for works with up to 3 authors; use 'et al.' only for 4 or more.",
                )
            )
        if cit.etal_italic is False:
            issues.append(
                CheckIssue(
                    code="intext-etal-not-italic-harvard",
                    severity="warning",
                    message=f"Citation {safe_raw} does not italicise 'et al.'.",
                    location=cit.location,
                    suggestion="Italicise 'et al.' in Cite Them Right (13th ed.).",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "as cited in":
            issues.append(
                CheckIssue(
                    code="intext-secondary-connector-harvard",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'as cited in'.",
                    location=cit.location,
                    suggestion="Use 'cited in' (without 'as') in Harvard (Cite Them Right, UK).",
                )
            )
    if cit.year_raw.strip().casefold().startswith("n.d"):
        issues.append(
            CheckIssue(
                code="intext-nodate-format-harvard",
                severity="error",
                message=f"Citation {safe_raw} uses 'n.d.' instead of 'no date'.",
                location=cit.location,
                suggestion="Use 'no date' in Harvard (Cite Them Right, UK).",
            )
        )
    if cit.locator_raw and _HYPHEN_LOCATOR_RANGE_RE.search(cit.locator_raw):
        issues.append(
            CheckIssue(
                code="intext-hyphen-page-range-harvard",
                severity="error",
                message=f"Citation {safe_raw} uses an ASCII hyphen in a locator range.",
                location=cit.location,
                suggestion="Use an en-dash ('\u2013') in locator ranges in Cite Them Right (13th ed.), e.g. 'pp. 10\u201320'.",
            )
        )
    return tuple(issues)


def is_ctr_reference_italic_exempt(ref: ParsedReferenceInfo) -> bool:
    """CTR social media posts, roman cases, datasets (G17.3), and AI responses (G33.1/G33.3) are roman-only."""
    return (
        _is_ctr_social_ref_line(ref.raw)
        or _is_ctr_roman_case_line(ref.raw)
        or _CTR_DATASET_ROMAN_RE.search(ref.raw) is not None
        or _CTR_AI_ROMAN_RE.search(ref.raw) is not None
    )


def check_ctr_reference_entry(ref: ParsedReferenceInfo) -> tuple[CheckIssue, ...]:
    """Run UK Cite Them Right Harvard reference-list formatting lint rules."""
    issues: list[CheckIssue] = []
    is_legal = looks_like_legal_reference_line(ref.raw) or _is_ctr_roman_case_line(ref.raw)
    if not is_legal:
        if ref.has_unparen_year and not ref.has_paren_year:
            issues.append(
                CheckIssue(
                    code="ref-unparenthesized-year-in-harvard",
                    severity="error",
                    message=f"{ref.location} uses an unparenthesized publication year.",
                    location=ref.location,
                    suggestion="Enclose the publication year in parentheses in Harvard (Cite Them Right, UK), e.g. 'Smith, A. (2023)'.",
                )
            )
        if ref.has_paren_year:
            date_pos_m = _REF_DATE_PAREN_RE.search(
                ref.raw, max(0, len(ref.author_slot))
            ) or _REF_DATE_PAREN_RE.search(ref.raw)
            if date_pos_m is not None and ref.raw[date_pos_m.end() :].startswith("."):
                author_trimmed = ref.author_slot.rstrip()
                has_personal_author = bool(
                    not author_trimmed.startswith(("'", "\u2018"))
                    and "," in author_trimmed
                    and parse_reference_author_slot(strip_trailing_bracket_qual(author_trimmed))[0]
                )
                if author_trimmed.endswith(".") or has_personal_author:
                    issues.append(
                        CheckIssue(
                            code="ref-period-after-year-in-harvard",
                            severity="error",
                            message=f"{ref.location} places a period after '({strip_control_and_bidi(ref.year_raw)})' (APA style).",
                            location=ref.location,
                            suggestion="Remove the period after '(Year)' in Harvard (Cite Them Right, UK).",
                        )
                    )
        if _UNSW_VOL_LABEL_RE.search(ref.after_date):
            issues.append(
                CheckIssue(
                    code="ref-vol-label-in-harvard",
                    severity="error",
                    message=f"{ref.location} uses 'vol.' label before volume number (UNSW Harvard style).",
                    location=ref.location,
                    suggestion="Format volume and issue as 'volume(issue)' in Harvard (Cite Them Right, UK).",
                )
            )
        if _ARTICLE_NUMBER_PHRASE_RE.search(ref.after_date):
            issues.append(
                CheckIssue(
                    code="ref-article-number-phrase-harvard",
                    severity="error",
                    message=f"{ref.location} writes 'article number' instead of 'article'.",
                    location=ref.location,
                    suggestion="Use ', article <number>' instead of ', article number <number>' in Cite Them Right (13th ed.).",
                )
            )
        if _HYPHEN_PAGE_RANGE_RE.search(ref.after_date):
            issues.append(
                CheckIssue(
                    code="ref-hyphen-page-range-harvard",
                    severity="error",
                    message=f"{ref.location} uses an ASCII hyphen in a page range.",
                    location=ref.location,
                    suggestion="Use an en-dash ('\u2013') in page ranges in Cite Them Right (13th ed.), e.g. 'pp. 10\u201320'.",
                )
            )
        # Check publisher city in the final publisher segment (after title, before pp./Available at)
        after_work = ref.after_date.lstrip(". ")
        after_work = _AVAILABLE_AT_RE.split(after_work, maxsplit=1)[0]
        after_work = _ACCESSED_RE.sub("", after_work)
        after_work = re.sub(r"https?://\S+", "", after_work)
        after_work = re.sub(
            r",\s*+pp?\.\s*+[^\n]{1,60}$", "", after_work, flags=re.IGNORECASE
        ).strip(" .")
        segments = [seg.strip() for seg in after_work.split(".") if seg.strip()]
        if len(segments) >= 2:
            pub_seg = segments[-1]
            if not pub_seg.startswith(("'", "\u2018")) and not re.search(
                r"(?:\(\d|\bvol\.|\bet\s++al\.|\bdoi\b)", pub_seg, re.IGNORECASE
            ):
                city_m = _PUBLISHER_CITY_SEGMENT_RE.match(pub_seg)
                if (
                    city_m is not None
                    and city_m.group(1).strip().casefold()
                    not in {
                        "available at",
                        "accessed",
                        "doi",
                        "in",
                        "note",
                        "series",
                    }
                    and not is_colon_branded_publisher_imprint(city_m.group(1), city_m.group(2))
                ):
                    issues.append(
                        CheckIssue(
                            code="ref-publisher-city-in-harvard",
                            severity="error",
                            message=f"{ref.location} includes a publisher city ('{strip_control_and_bidi(city_m.group(1)).strip()}:').",
                            location=ref.location,
                            suggestion="Omit publisher city/place of publication in Cite Them Right (13th ed.).",
                        )
                    )
    if _BARE_DOI_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-bare-doi-in-harvard",
                severity="error",
                message=f"{ref.location} uses legacy 'doi:' prefix instead of 'https://doi.org/'.",
                location=ref.location,
                suggestion="Use 'Available at: https://doi.org/...' (without a trailing full stop) in Cite Them Right (13th ed.).",
            )
        )
    if _URL_TRAILING_PERIOD_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-url-trailing-period-harvard",
                severity="error",
                message=f"{ref.location} ends a DOI or URL with a trailing full stop.",
                location=ref.location,
                suggestion="Remove the trailing full stop after a DOI or URL in Cite Them Right (13th ed.).",
            )
        )
    if (
        _BARE_HTTP_URL_RE.search(ref.raw) is not None
        and _AVAILABLE_AT_RE.search(ref.raw) is None
        and _RETRIEVED_FROM_RE.search(ref.raw) is None
    ):
        issues.append(
            CheckIssue(
                code="ref-bare-url-without-available-at-harvard",
                severity="error",
                message=f"{ref.location} includes a bare URL/DOI link without 'Available at:'.",
                location=ref.location,
                suggestion="Prefix URLs and DOIs with 'Available at:' in Harvard (Cite Them Right, UK).",
            )
        )
    if ref.year_raw.strip().casefold().startswith("n.d"):
        issues.append(
            CheckIssue(
                code="ref-nodate-format-harvard",
                severity="error",
                message=f"{ref.location} uses '(n.d.)' instead of '(no date)'.",
                location=ref.location,
                suggestion="Use '(no date)' in Harvard (Cite Them Right, UK).",
            )
        )
    if (
        _AUTHOR_AMP_RE.search(ref.author_slot)
        and "," in ref.author_slot
        and not is_organisation_name(ref.author_slot)
    ):
        issues.append(
            CheckIssue(
                code="ref-ampersand-in-harvard",
                severity="error",
                message=f"{ref.location} uses '&' between authors.",
                location=ref.location,
                suggestion="Use 'and' instead of '&' in Harvard (Cite Them Right, UK).",
            )
        )
    if _RETRIEVED_FROM_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-retrieved-from-in-harvard",
                severity="error",
                message=f"{ref.location} uses APA-style 'Retrieved ... from'.",
                location=ref.location,
                suggestion="Use 'Available at: URL (Accessed: Day Month Year).' in Harvard (Cite Them Right, UK).",
            )
        )
    if ref.raw and ref.raw[-1] not in ".?!" and _ENDS_WITH_URL_RE.search(ref.raw) is None:
        issues.append(
            CheckIssue(
                code="ref-missing-terminal-period-harvard",
                severity="warning",
                message=f"{ref.location} is missing a closing full stop.",
                location=ref.location,
                suggestion="End each Harvard (Cite Them Right, UK) reference entry with a full stop.",
            )
        )
    return tuple(issues)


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
        if (
            _AVAILABLE_AT_RE.search(raw) is not None
            or _ACCESSED_RE.search(raw) is not None
            or (line.has_paren_date and _SINGLE_QUOTED_REF_TITLE_RE.search(raw) is not None)
            or (line.has_paren_date and line.paren_date_token.casefold().startswith("no date"))
            or (
                line.has_paren_date
                and "," in line.author_slot
                and _AUTHOR_AND_RE.search(line.author_slot) is not None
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
        has_body_signal=has_body_signal,
        exclusive_body=False,
        ref_strong=ref_strong,
        ref_soft=ref_soft,
    )
