"""Self-contained Australian Harvard (UNSW) audit, sorting, missing-field, and style-detection rules."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite._legal_detect import is_statute_chapter_ref
from camp_cite.coerce import normalize_source_type, strip_control_and_bidi
from camp_cite.model import CheckIssue, SourceCard, SourceType
from camp_cite.names import fold_sort_text, is_organisation_name
from camp_cite.styles._parse_common import (
    count_listed_authors,
    looks_like_legal_in_text_title,
    looks_like_legal_reference_line,
    parse_reference_author_slot,
    strip_sort_prefix,
    strip_trailing_bracket_qual,
)
from camp_cite.styles.base import (
    ExtractedCitationInfo,
    InTextCheckContext,
    ParsedReferenceInfo,
    ReferenceAuthorYearSplit,
    StyleDetectionScore,
    StyleDetectionSignals,
)
from camp_cite.styles.harvard_au._authors import (
    format_initials_stacked,
    is_unsw_title_led_av,
    strip_leading_article,
)
from camp_cite.styles.harvard_au._extended import _resolve_au_jurisdiction_label
from camp_cite.styles.harvard_au._parse import split_unsw_author_year

_AUTHOR_AND_RE: Final[re.Pattern[str]] = re.compile(r"\band\b")
_AUTHOR_AMP_RE: Final[re.Pattern[str]] = re.compile(r"&")
_AVAILABLE_AT_RE: Final[re.Pattern[str]] = re.compile(r"\bAvailable\s++at\s*+:", re.IGNORECASE)
_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Accessed\s*+:[^()]{1,60}\)",
    re.IGNORECASE,
)
_UNSW_AI_RETRIEVED_END_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++[^.\n]{1,40},\s*+from\s++https?://[^\s<>\"']{4,300}$",
    re.IGNORECASE,
)
_UNSW_AI_BARE_URL_END_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:Large\s++language\s++model|Generative\s++AI[^\]]{0,40})\][^\n]{0,200},\s*+https?://[^\s<>\"']{4,300}$",
    re.IGNORECASE,
)
_UNSW_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+(?:accessed|viewed)\s++(?:\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_UNSW_ANGLE_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"<(https?://[^\s<>\"']{4,300})>",
    re.IGNORECASE,
)
_UNSW_VOL_NO_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+vol\.\s*+\d{1,5}(?:,\s*+no\.\s*+[A-Za-z0-9/-]{1,20})?",
    re.IGNORECASE,
)
_UNSW_DOI_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+doi:\s*+10\.\d{4,9}/",
    re.IGNORECASE,
)
_UNSW_ITALIC_EXEMPT_THESIS_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2018][^'\u2018\u2019]{2,260}['\u2019],\s*+(?:unpublished\s++)?(?:phd|dphil|doctoral|master'?s|masters|honours|ma|msc|mphil|undergraduate)\s++(?:thesis|dissertation)\b",
    re.IGNORECASE,
)
_UNSW_ITALIC_EXEMPT_CONF_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2019],\s*+(?:paper\s++presented\s++at\b|conference\s++paper(?=[,.]|$))",
    re.IGNORECASE,
)
_UNSW_PROCEEDINGS_IN_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2019],\s*+in\s++",
    re.IGNORECASE,
)
_UNSW_ITALIC_EXEMPT_SOCIAL_RE: Final[re.Pattern[str]] = re.compile(
    r"['\u2018][^'\u2018\u2019]{2,260}['\u2019],\s*+(?:(?i:social\s++media)|[A-Za-z0-9/ .-]{1,40})\s++(?-i:post|tweet|status\s++update|reel|video)(?=[,.\s]|$)",
)
_UNSW_FILM_AFTER_DATE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:motion\s++picture|feature\s++film|film|movie|documentary)(?=[,.]|$)",
    re.IGNORECASE,
)
_AU_LEGAL_CASE_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?!['\u2018])[^\n]{2,160}?\bv\.?\s++[^,\n]{2,120}?\s++(?:\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++|\[(?:1[5-9]\d{2}|20\d{2})\]\s++)(?:CLR|HCA|FCA|FCAFC|ALR|FCR|FLR|NSWLR|NSWCA|NSWSC|VR|VSCA|VSC|Qd\s++R|QCA|QSC|SASR|SASC|WAR|WASCA|Tas\s++R|ACTLR|NTLR|FamCA|FedCFamC1F|FedCFamC2F|FedCFamC1A|AATA)\b"
)
_AU_LEGAL_STATUTE_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Z][^\n]{2,160}\b(?:Act|Ordinance|Regulations?|Bill)\b[^\n]{0,40}\s++\((?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\)\.?$",
    re.IGNORECASE,
)
_AU_JURIS_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"^\(\s*+(?:Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\s*+\)$",
    re.IGNORECASE,
)
_CASE_V_RE: Final[re.Pattern[str]] = re.compile(r"\bv\.?\s++[A-Z]")
_CTR_VOL_ISSUE_RE: Final[re.Pattern[str]] = re.compile(
    r",\s++\d{1,3}\(\d{1,4}[A-Za-z]?\)(?=[,.]|\s|$)"
)


def is_unsw_title_led_without_author(card: SourceCard) -> bool:
    """True when UNSW Harvard treats an audiovisual card as title-led without authors."""
    return normalize_source_type(
        card.source_type
    ) == SourceType.AUDIOVISUAL and is_unsw_title_led_av(card)


def is_unsw_legal_citation_optional(card: SourceCard) -> bool:
    """True when an Australian statute card already has title + Australian jurisdiction."""
    return (
        normalize_source_type(card.source_type) == SourceType.LEGISLATION
        and bool(card.title.strip())
        and _resolve_au_jurisdiction_label(card.jurisdiction)[1]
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


def check_unsw_missing_fields(
    card: SourceCard,
    missing: tuple[str, ...],
    checklist: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Add UNSW Harvard required-field checks (publisher place for books/chapters & accessed date for URLs)."""
    m_list = list(missing)
    c_list = list(checklist)
    label = card.source_id
    stype = normalize_source_type(card.source_type)

    if stype == SourceType.BOOK and not card.publisher_place.strip():
        _insert_before_publisher(
            m_list,
            c_list,
            label=label,
            note=f"{label}: Missing city/place of publication (required for books in Harvard (Australian / UNSW)).",
        )
    elif stype == SourceType.BOOK_CHAPTER and not card.publisher_place.strip():
        _insert_before_publisher(
            m_list,
            c_list,
            label=label,
            note=f"{label}: Missing city/place of publication (required in Harvard (Australian / UNSW)).",
        )

    if (
        card.url.strip()
        and not card.doi.strip()
        and card.accessed_date is None
        and "accessed_date" not in m_list
    ):
        m_list.append("accessed_date")
        c_list.append(
            f"{label}: Missing accessed date for online source (Harvard (Australian / UNSW) includes ', accessed Day Month Year, <URL>.')."
        )

    return tuple(m_list), tuple(c_list)


def split_unsw_reference_author_year(raw: str) -> ReferenceAuthorYearSplit | None:
    """Split a UNSW reference on its unparenthesized ``Year, `` date slot, if present."""
    unsw_split = split_unsw_author_year(raw)
    if unsw_split is None:
        return None
    author_slot, year_raw, after_date = unsw_split
    return ReferenceAuthorYearSplit(
        author_slot=author_slot,
        year_raw=year_raw,
        after_date=after_date,
        has_paren_year=False,
        has_unparen_year=True,
        is_title_led_film=_UNSW_FILM_AFTER_DATE_RE.match(after_date) is not None,
    )


def unsw_reference_sort_author_key(author_slot: str) -> tuple[Any, ...]:
    """Compute a UNSW Harvard alphabetical author sort key for a raw reference author slot."""
    cleaned_slot = strip_trailing_bracket_qual(author_slot).strip()
    is_handle_or_quoted = cleaned_slot.startswith(
        ("@", "'", "\u2018")
    ) or cleaned_slot.casefold().startswith(("u/", "r/"))
    contribs, _is_ed, _has_et_al, _warns = (
        ((), False, False, ()) if is_handle_or_quoted else parse_reference_author_slot(cleaned_slot)
    )
    if contribs:
        return tuple(
            (strip_leading_article(fold_sort_text(strip_sort_prefix(c.literal or c.family))), "")
            if c.is_organisation
            else (
                fold_sort_text(strip_sort_prefix(c.family)),
                fold_sort_text(format_initials_stacked(c.given)),
            )
            for c in contribs
        )
    return ((strip_leading_article(fold_sort_text(strip_sort_prefix(cleaned_slot))), ""),)


def unsw_reference_sort_key(ref: ParsedReferenceInfo) -> tuple[Any, ...]:
    """UNSW Harvard reference-list order: dated (0, yr) < undated (1, 0) < in press / forthcoming (1, 1)."""
    if ref.date_status == "dated" and ref.date_year_int is not None:
        date_key: tuple[int, int, str] = (0, ref.date_year_int, ref.year_norm)
    elif ref.date_status == "in_press":
        date_key = (1, 1, ref.year_norm)
    else:
        date_key = (1, 0, ref.year_norm)
    title_sort = strip_leading_article(fold_sort_text(ref.after_date).lstrip("'\u2018"))
    return (unsw_reference_sort_author_key(ref.author_slot), date_key, title_sort)


def check_unsw_in_text_citation(
    cit: ExtractedCitationInfo,
    *,
    context: InTextCheckContext,
) -> tuple[CheckIssue, ...]:
    """Run Australian Harvard (UNSW) in-text citation lint rules."""
    issues: list[CheckIssue] = []
    safe_raw = strip_control_and_bidi(cit.raw)
    is_org = is_organisation_name(cit.author_text) or (
        bool(cit.lead_key) and cit.lead_key in context.org_ref_keys
    )
    listed_count = 1 if is_org else count_listed_authors(cit.author_text)
    has_amp = _AUTHOR_AMP_RE.search(cit.author_text) is not None
    has_and = _AUTHOR_AND_RE.search(cit.author_text) is not None
    is_title_led_film = bool(cit.lead_key) and cit.lead_key in context.title_led_film_keys
    is_legal_t = looks_like_legal_in_text_title(cit.author_text)

    if not cit.is_collapsed_continuation:
        if cit.form == "parenthetical" and cit.has_author_year_comma and not is_title_led_film:
            issues.append(
                CheckIssue(
                    code="intext-comma-in-harvard-au",
                    severity="error",
                    message=f"Citation {safe_raw} places a comma between author and year.",
                    location=cit.location,
                    suggestion="Omit the comma between author and year in Harvard (Australian / UNSW), e.g. '(Smith 2020)'.",
                )
            )
        if (
            cit.form == "parenthetical"
            and has_and
            and not is_org
            and not is_title_led_film
            and not is_legal_t
        ):
            issues.append(
                CheckIssue(
                    code="intext-and-in-harvard-au-parenthetical",
                    severity="error",
                    message=f"Parenthetical citation {safe_raw} uses 'and' instead of '&'.",
                    location=cit.location,
                    suggestion="Use '&' inside Harvard (Australian / UNSW) parenthetical citations.",
                )
            )
        if cit.form == "narrative" and has_amp and not is_org:
            issues.append(
                CheckIssue(
                    code="intext-ampersand-in-harvard-au-narrative",
                    severity="error",
                    message=f"Narrative citation {safe_raw} uses '&' instead of 'and'.",
                    location=cit.location,
                    suggestion="Spell out 'and' in Harvard (Australian / UNSW) narrative citations.",
                )
            )
        if listed_count >= 4:
            issues.append(
                CheckIssue(
                    code="intext-et-al-cutoff-harvard-au",
                    severity="error",
                    message=f"Citation {safe_raw} lists {listed_count} authors in text.",
                    location=cit.location,
                    suggestion="Harvard (Australian / UNSW) shortens 4 or more authors to roman 'FirstAuthor et al.'.",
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
                    code="intext-et-al-cutoff-harvard-au",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'et al.' for a {ref_count}-author work.",
                    location=cit.location,
                    suggestion="Harvard (Australian / UNSW) lists all authors for works with up to 3 authors; use roman 'et al.' only for 4 or more.",
                )
            )
        if cit.is_secondary and cit.secondary_connector == "as cited in":
            issues.append(
                CheckIssue(
                    code="intext-secondary-connector-harvard-au",
                    severity="error",
                    message=f"Citation {safe_raw} uses 'as cited in'.",
                    location=cit.location,
                    suggestion="Use 'cited in' (without 'as') in Harvard (Australian / UNSW).",
                )
            )
    if cit.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            CheckIssue(
                code="intext-nodate-format-harvard-au",
                severity="error",
                message=f"Citation {safe_raw} uses 'no date' instead of 'n.d.'.",
                location=cit.location,
                suggestion="Use roman 'n.d.' in Harvard (Australian / UNSW).",
            )
        )
    return tuple(issues)


def is_unsw_reference_italic_exempt(ref: ParsedReferenceInfo) -> bool:
    """UNSW theses, unpublished conference papers, and social media posts are roman-only."""
    return (
        _UNSW_ITALIC_EXEMPT_THESIS_RE.search(ref.raw) is not None
        or (
            _UNSW_ITALIC_EXEMPT_CONF_RE.search(ref.raw) is not None
            and _UNSW_PROCEEDINGS_IN_RE.search(ref.raw) is None
        )
        or _UNSW_ITALIC_EXEMPT_SOCIAL_RE.search(ref.raw) is not None
    )


def check_unsw_reference_entry(ref: ParsedReferenceInfo) -> tuple[CheckIssue, ...]:
    """Single-owner Australian Harvard (UNSW) reference-list formatting lint rules."""
    issues: list[CheckIssue] = []
    is_legal_reporter = looks_like_legal_reference_line(ref.raw) or bool(
        _CASE_V_RE.search(ref.author_slot)
    )
    if ref.has_paren_year and not ref.has_unparen_year and not is_legal_reporter:
        issues.append(
            CheckIssue(
                code="ref-parenthesized-year-harvard-au",
                severity="error",
                message=f"{ref.location} encloses the publication year in parentheses.",
                location=ref.location,
                suggestion="Use an unparenthesized year followed by a comma in Harvard (Australian / UNSW), e.g. 'Smith, A 2020,'.",
            )
        )
    if ref.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            CheckIssue(
                code="ref-nodate-format-harvard-au",
                severity="error",
                message=f"{ref.location} uses 'no date' instead of 'n.d.'.",
                location=ref.location,
                suggestion="Use roman 'n.d.' in Harvard (Australian / UNSW).",
            )
        )
    if (
        _AUTHOR_AND_RE.search(ref.author_slot)
        and "," in ref.author_slot
        and not is_organisation_name(ref.author_slot)
    ):
        issues.append(
            CheckIssue(
                code="ref-and-in-harvard-au",
                severity="error",
                message=f"{ref.location} joins authors with 'and' instead of '&'.",
                location=ref.location,
                suggestion="Use '&' before the final author in Harvard (Australian / UNSW) references.",
            )
        )
    if not is_legal_reporter and _CTR_VOL_ISSUE_RE.search(ref.after_date):
        issues.append(
            CheckIssue(
                code="ref-vol-format-harvard-au",
                severity="error",
                message=f"{ref.location} uses 'volume(issue)' format instead of 'vol. X, no. Y'.",
                location=ref.location,
                suggestion="Format journal volume and issue as 'vol. X, no. Y' in Harvard (Australian / UNSW).",
            )
        )
    if _AVAILABLE_AT_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-available-at-in-harvard-au",
                severity="error",
                message=f"{ref.location} includes 'Available at:' (UK CTR style).",
                location=ref.location,
                suggestion="Use ', accessed Day Month Year, <URL>.' or ', DOI:10.xxxx.' in Harvard (Australian / UNSW).",
            )
        )
    if _ACCESSED_RE.search(ref.raw):
        issues.append(
            CheckIssue(
                code="ref-paren-accessed-in-harvard-au",
                severity="error",
                message=f"{ref.location} uses parenthesized '(Accessed: ...)' (UK CTR style).",
                location=ref.location,
                suggestion="Use unparenthesized ', accessed Day Month Year, <URL>.' in Harvard (Australian / UNSW).",
            )
        )
    if (
        ref.raw
        and ref.raw[-1] not in ".?!"
        and _UNSW_AI_RETRIEVED_END_RE.search(ref.raw) is None
        and _UNSW_AI_BARE_URL_END_RE.search(ref.raw) is None
    ):
        issues.append(
            CheckIssue(
                code="ref-missing-terminal-period-harvard-au",
                severity="warning",
                message=f"{ref.location} is missing a closing full stop.",
                location=ref.location,
                suggestion="End each Harvard (Australian / UNSW) reference entry with a full stop.",
            )
        )
    return tuple(issues)


def score_unsw_style_detection(signals: StyleDetectionSignals) -> StyleDetectionScore:
    """Score Australian Harvard (UNSW) compatibility and evidence across body and references."""
    cit_au_legal = (
        sum(1 for tail in signals.jurisdiction_tails if _AU_JURIS_PAREN_RE.fullmatch(tail))
        + signals.cit_no_comma_case_count
    )
    body_compatible = (
        signals.cit_and == 0
        and signals.cit_as_cited_in == 0
        and signals.cit_no_date == 0
        and signals.cit_with_comma == 0
    )
    body_score = (
        signals.cit_amp * 2
        + signals.cit_cited_in * 2
        + signals.cit_nd * 2
        + signals.cit_no_comma * 3
        + cit_au_legal * 3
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
            cit_au_legal,
        )
    )

    ref_strong = 0
    ref_soft = 0
    for line in signals.parsed_ref_lines:
        raw = line.raw
        if not raw:
            continue
        is_au_case_ref = _AU_LEGAL_CASE_REF_RE.search(raw) is not None
        is_au_statute_ref = _AU_LEGAL_STATUTE_REF_RE.search(raw) is not None
        has_unsw_unparen = (
            not line.is_legal_reporter
            and not is_statute_chapter_ref(raw)
            and not line.has_paren_date
            and split_unsw_author_year(raw) is not None
        )
        if has_unsw_unparen or (
            not line.has_paren_date
            and (
                _UNSW_ACCESSED_RE.search(raw) is not None
                or _UNSW_ANGLE_URL_RE.search(raw) is not None
                or _UNSW_VOL_NO_RE.search(raw) is not None
                or (_AVAILABLE_AT_RE.search(raw) is None and _UNSW_DOI_RE.search(raw) is not None)
            )
        ):
            ref_strong += 1
        if has_unsw_unparen or is_au_case_ref or is_au_statute_ref:
            ref_soft += 1

    return StyleDetectionScore(
        body_compatible=body_compatible,
        body_score=body_score,
        has_body_signal=has_body_signal,
        exclusive_body=(cit_au_legal > 0),
        ref_strong=ref_strong,
        ref_soft=ref_soft,
    )
