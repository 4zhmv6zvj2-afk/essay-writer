"""Self-contained Australian Harvard (UNSW) audit, sorting, missing-field, and style-detection rules."""

from __future__ import annotations

import re
from typing import Any, Final

from camp_cite._legal_detect import is_statute_chapter_ref
from camp_cite.coerce import normalize_source_type
from camp_cite.model import CheckIssue, SourceCard, SourceType
from camp_cite.names import fold_sort_text
from camp_cite.styles._audit_common import (
    ACCESSED_RE,
    AUTHOR_AND_RE,
    AVAILABLE_AT_RE,
    check_four_author_et_al_cutoff,
    check_parenthetical_amp_narrative_and,
    has_any_body_signal,
    has_forbidden_ref_author_conj,
    inspect_in_text_citation,
    issue,
    parse_sort_author_slot,
)
from camp_cite.styles._parse_common import (
    looks_like_legal_reference_line,
    strip_sort_prefix,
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
    cleaned_slot, contribs, _has_et_al = parse_sort_author_slot(author_slot)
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
    safe_raw, is_org, listed_count, has_amp, has_and = inspect_in_text_citation(cit, context)
    is_title_led_film = bool(cit.lead_key) and cit.lead_key in context.title_led_film_keys

    if not cit.is_collapsed_continuation:
        if cit.form == "parenthetical" and cit.has_author_year_comma and not is_title_led_film:
            issues.append(
                issue(
                    "intext-comma-in-harvard-au",
                    f"Citation {safe_raw} places a comma between author and year.",
                    cit.location,
                    "Omit the comma between author and year in Harvard (Australian / UNSW), e.g. '(Smith 2020)'.",
                )
            )
        issues.extend(
            check_parenthetical_amp_narrative_and(
                cit,
                safe_raw=safe_raw,
                is_org=is_org,
                has_amp=has_amp,
                has_and=has_and,
                style_name="Harvard (Australian / UNSW)",
                and_code="intext-and-in-harvard-au-parenthetical",
                amp_code="intext-ampersand-in-harvard-au-narrative",
                skip_parenthetical_and=is_title_led_film,
            )
        )
        issues.extend(
            check_four_author_et_al_cutoff(
                cit,
                safe_raw=safe_raw,
                is_org=is_org,
                listed_count=listed_count,
                context=context,
                code="intext-et-al-cutoff-harvard-au",
                style_name="Harvard (Australian / UNSW)",
                roman_et_al=True,
            )
        )
        if cit.is_secondary and cit.secondary_connector == "as cited in":
            issues.append(
                issue(
                    "intext-secondary-connector-harvard-au",
                    f"Citation {safe_raw} uses 'as cited in'.",
                    cit.location,
                    "Use 'cited in' (without 'as') in Harvard (Australian / UNSW).",
                )
            )
    if cit.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            issue(
                "intext-nodate-format-harvard-au",
                f"Citation {safe_raw} uses 'no date' instead of 'n.d.'.",
                cit.location,
                "Use roman 'n.d.' in Harvard (Australian / UNSW).",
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
    loc = ref.location
    is_legal_reporter = looks_like_legal_reference_line(ref.raw) or bool(
        _CASE_V_RE.search(ref.author_slot)
    )
    if ref.has_paren_year and not ref.has_unparen_year and not is_legal_reporter:
        issues.append(
            issue(
                "ref-parenthesized-year-harvard-au",
                f"{loc} encloses the publication year in parentheses.",
                loc,
                "Use an unparenthesized year followed by a comma in Harvard (Australian / UNSW), e.g. 'Smith, A 2020,'.",
            )
        )
    if ref.year_raw.strip().casefold().startswith("no date"):
        issues.append(
            issue(
                "ref-nodate-format-harvard-au",
                f"{loc} uses 'no date' instead of 'n.d.'.",
                loc,
                "Use roman 'n.d.' in Harvard (Australian / UNSW).",
            )
        )
    if has_forbidden_ref_author_conj(ref, AUTHOR_AND_RE):
        issues.append(
            issue(
                "ref-and-in-harvard-au",
                f"{loc} joins authors with 'and' instead of '&'.",
                loc,
                "Use '&' before the final author in Harvard (Australian / UNSW) references.",
            )
        )
    if not is_legal_reporter and _CTR_VOL_ISSUE_RE.search(ref.after_date):
        issues.append(
            issue(
                "ref-vol-format-harvard-au",
                f"{loc} uses 'volume(issue)' format instead of 'vol. X, no. Y'.",
                loc,
                "Format journal volume and issue as 'vol. X, no. Y' in Harvard (Australian / UNSW).",
            )
        )
    if AVAILABLE_AT_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-available-at-in-harvard-au",
                f"{loc} includes 'Available at:' (UK CTR style).",
                loc,
                "Use ', accessed Day Month Year, <URL>.' or ', DOI:10.xxxx.' in Harvard (Australian / UNSW).",
            )
        )
    if ACCESSED_RE.search(ref.raw):
        issues.append(
            issue(
                "ref-paren-accessed-in-harvard-au",
                f"{loc} uses parenthesized '(Accessed: ...)' (UK CTR style).",
                loc,
                "Use unparenthesized ', accessed Day Month Year, <URL>.' in Harvard (Australian / UNSW).",
            )
        )
    if (
        ref.raw
        and ref.raw[-1] not in ".?!"
        and _UNSW_AI_RETRIEVED_END_RE.search(ref.raw) is None
        and _UNSW_AI_BARE_URL_END_RE.search(ref.raw) is None
    ):
        issues.append(
            issue(
                "ref-missing-terminal-period-harvard-au",
                f"{loc} is missing a closing full stop.",
                loc,
                "End each Harvard (Australian / UNSW) reference entry with a full stop.",
                severity="warning",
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
                or (AVAILABLE_AT_RE.search(raw) is None and _UNSW_DOI_RE.search(raw) is not None)
            )
        ):
            ref_strong += 1
        if has_unsw_unparen or is_au_case_ref or is_au_statute_ref:
            ref_soft += 1

    return StyleDetectionScore(
        body_compatible=body_compatible,
        body_score=body_score,
        has_body_signal=has_any_body_signal(signals, extra=cit_au_legal),
        exclusive_body=(cit_au_legal > 0),
        ref_strong=ref_strong,
        ref_soft=ref_soft,
    )
