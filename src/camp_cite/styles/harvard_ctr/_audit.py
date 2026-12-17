"""Self-contained UK Cite Them Right Harvard audit, sorting, missing-field, and style-detection rules."""

from __future__ import annotations

import re
from typing import Any, Final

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


def _insert_before_publisher(
    m_list: list[str],
    c_list: list[str],
    *,
    label: str,
    note: str,
) -> None:
    if "publisher" in m_list:
        m_list.insert(m_list.index("publisher"), "publisher_place")
    else:
        m_list.append("publisher_place")
    pub_note = f"{label}: Missing publisher name."
    if pub_note in c_list:
        c_list.insert(c_list.index(pub_note), note)
    else:
        c_list.append(note)


def check_ctr_missing_fields(
    card: SourceCard,
    missing: tuple[str, ...],
    checklist: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Add UK Cite Them Right Harvard required-field checks (publisher place & accessed dates)."""
    m_list = list(missing)
    c_list = list(checklist)
    label = card.source_id
    stype = normalize_source_type(card.source_type)
    needs_accessed = bool(card.url.strip()) and not card.doi.strip() and card.accessed_date is None

    if stype == SourceType.BOOK and not card.publisher_place.strip():
        _insert_before_publisher(
            m_list,
            c_list,
            label=label,
            note=f"{label}: Missing city/place of publication (required for books in Harvard (Cite Them Right, UK)).",
        )
    elif stype == SourceType.BOOK_CHAPTER and not card.publisher_place.strip():
        _insert_before_publisher(
            m_list,
            c_list,
            label=label,
            note=f"{label}: Missing city/place of publication (required in Harvard (Cite Them Right, UK)).",
        )
    elif stype == SourceType.WEBPAGE and needs_accessed:
        m_list.append("accessed_date")
        c_list.append(
            f"{label}: Missing accessed date for webpage (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
        )
    elif stype == SourceType.SOCIAL_MEDIA and needs_accessed:
        m_list.append("accessed_date")
        c_list.append(
            f"{label}: Missing accessed date for online social media post (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
        )
    elif stype in {SourceType.LEGISLATION, SourceType.CASE_LAW} and needs_accessed:
        m_list.append("accessed_date")
        c_list.append(
            f"{label}: Missing accessed date for online legal source (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
        )
    elif (
        stype
        in {
            SourceType.SOFTWARE,
            SourceType.AUDIOVISUAL,
            SourceType.DATASET,
            SourceType.STANDARD,
            SourceType.CONFERENCE_PAPER,
        }
        and needs_accessed
    ):
        m_list.append("accessed_date")
        c_list.append(
            f"{label}: Missing accessed date for online source (Harvard (Cite Them Right, UK) includes '(Accessed: Day Month Year)')."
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
    return tuple(issues)


def is_ctr_reference_italic_exempt(ref: ParsedReferenceInfo) -> bool:
    """CTR single-quoted social media posts and roman case lines do not require italics."""
    return _is_ctr_social_ref_line(ref.raw) or _is_ctr_roman_case_line(ref.raw)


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
    if ref.raw and ref.raw[-1] not in ".?!":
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
