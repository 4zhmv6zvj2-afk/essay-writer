"""Australian Harvard (UNSW) citation and reference-list parsers.

All regexes use bounded windows or possessive quantifiers (strictly O(n), zero ReDoS).
DOI/URL classification strictly delegates to ``camp_cite.identifiers`` / ``urlsplit``.
Expands UNSW stacked all-caps initials (e.g. ``Smith, JA`` -> ``given='J A'``) so
converting ``harvard_au`` -> ``apa7`` or ``harvard_ctr`` never loses middle initials.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from camp_cite._legal_detect import parse_statute_chapter_ref
from camp_cite.coerce import MAX_CONTRIBUTOR_COUNT, strip_control_and_bidi
from camp_cite.model import (
    Contributor,
    ParseCandidate,
    PartialDate,
    SourceCard,
    SourceType,
)
from camp_cite.styles._parse_common import (
    _DAY_MONTH_UK_RE,
    _MONTH_MAP,
    PAGE_SPAN_PATTERN,
    extract_doi_or_url,
    has_placeholder_brackets,
    is_preprint_url_or_repo,
    make_unparsed_reference,
    normalize_reference_lines,
    parse_accessed_date,
    parse_author_date_citations,
    parse_date_paren_content,
    parse_natural_editors,
    parse_reference_author_slot,
    strip_doi_and_urls_common,
    tag_parsed_provenance,
)

_UNSW_REF_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=\s)((?:1[5-9]\d{2}|20\d{2})[a-z]?|n\.d\.(?:[-\s]?[a-z])?|in\s++press(?:[-\s][a-z])?|forthcoming(?:[-\s][a-z])?)(?=,\s++)",
    re.IGNORECASE,
)
_UNSW_AI_RETRIEVED_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++([A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2}),\s*+from\s++(https?://[^\s<>\"']{4,300})\.?$",
    re.IGNORECASE,
)
_UNSW_ACCESSED_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:accessed|viewed)\s++(\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2})(?:,\s*+|\s++from\s++)(?:<(https?://[^\s<>\"']{4,300})>|(https?://[^\s<>\"']{4,300})|([^,.<>\n]{2,120}))\.?$",
    re.IGNORECASE,
)
_UNSW_ACCESSED_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:accessed|viewed)\s++(\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_UNSW_ANGLE_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"<(https?://[^\s<>\"']{4,300})>\.?$",
    re.IGNORECASE,
)
_UNSW_DOI_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"\bdoi:\s*+(10\.\d{4,9}/[^\s<>\"']{1,200})\.?$",
    re.IGNORECASE,
)
_CHAPTER_IN_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^in\s++(?:([^()]{2,140})\(\s*+eds?\.?\s*+\),?\s*+)?(.+)$",
    re.IGNORECASE,
)
_VOL_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^vol\.\s*+([A-Za-z0-9\u2013-]{1,20})$",
    re.IGNORECASE,
)
_NO_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^no\.\s*+([A-Za-z0-9\u2013/-]{1,24})$",
    re.IGNORECASE,
)
_PAGES_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    rf"^pp?\.\s*+({PAGE_SPAN_PATTERN})$",
    re.IGNORECASE,
)
_ARTICLE_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:art\.|article)\s++([A-Za-z0-9.-]{1,32})$",
    re.IGNORECASE,
)
_EDITION_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,3}(?:st|nd|rd|th)|revised|rev\.)\s++(?:edn\.?|ed\.?|edition)$",
    re.IGNORECASE,
)
_TRANS_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^trans\.\s++(.{1,240})$",
    re.IGNORECASE,
)
_UNSW_AV_DESCRIPTORS: Final[frozenset[str]] = frozenset(
    {
        "motion picture",
        "film",
        "movie",
        "feature film",
        "documentary",
        "television program",
        "television programme",
        "tv program",
        "tv programme",
        "tv series",
        "online video",
        "video",
        "webinar",
        "podcast",
        "podcast radio programme",
        "podcast radio program",
        "audio podcast",
    }
)
_UNSW_FILM_DESCRIPTORS: Final[frozenset[str]] = frozenset(
    {"motion picture", "film", "movie", "feature film", "documentary"}
)
_UNSW_AU_CASE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?!['\u2018])([^\n]{2,160}?\bv\.?\s++[^\n]{2,120}?)\s++(\((?:1[5-9]\d{2}|20\d{2})\)\s++\d{1,4}\s++[A-Z][A-Za-z0-9\s]{1,40}|\[(?:1[5-9]\d{2}|20\d{2})\]\s++(?:\d{1,4}\s++)?[A-Za-z][A-Za-z0-9]{1,14}\s++\d{1,5})\.?$"
)
_UNSW_AU_LEG_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z][^\n]{2,160}?\b(?:Act|Ordinance|Regulations?|Bill)\b[^\n]{0,40}?)\s++\((Cth|NSW|Vic|Qld|WA|SA|Tas|ACT|NT)\)\.?$",
    re.IGNORECASE,
)
_LEGAL_CONCAT_REJECT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bdoi:\s*+10\.|\bvol\.\s*+\d|\bpp?\.\s*+\d|(?:^|[\s,])['\u2018][^'\u2018\u2019]{1,200}['\u2019])",
    re.IGNORECASE,
)
_EMBEDDED_YEAR_SIMPLE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")
_THESIS_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:unpublished\s++)?(?:phd|dphil|doctoral|master'?s|masters|honours|ma|msc|mphil|undergraduate)\s++(?:thesis|dissertation)$",
    re.IGNORECASE,
)
_REPORT_NUM_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:cat\.?\s*+no\.?|publication\s++no\.?|issue\s++no\.?|(?:report|technical\s++report|working\s++paper|policy\s++paper|discussion\s++paper|briefing\s++paper|research\s++report)(?:\s++no\.?)?)\s*+[A-Za-z0-9./-]{1,40}$",
    re.IGNORECASE,
)
_DAY_RANGE_MONTH_UK_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,2})\s*+[-\u2013\u2014]\s*+(\d{1,2})\s++([A-Za-z]{3,10})\.?$",
)
_CROSS_MONTH_RANGE_UK_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,2})\s++([A-Za-z]{3,10})\.?\s*+[-\u2013\u2014]\s*+(\d{1,2})\s++([A-Za-z]{3,10})\.?$",
)
_TRAILING_BRACKET_GENRE_RE: Final[re.Pattern[str]] = re.compile(r"\[([^\[\]]{2,60})\]$")
_PAREN_VERSION_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"\(version\s++([A-Za-z0-9._-]{1,40})\)$",
    re.IGNORECASE,
)
_SOFTWARE_GENRE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:software|computer\s++program|mobile\s++app|app|large\s++language\s++model|generative\s++ai|llm|ai\s++chat|ai\s++model|chatbot)\b",
    re.IGNORECASE,
)
_VERSION_UNSW_RE: Final[re.Pattern[str]] = re.compile(
    r"^version\s++([A-Za-z0-9._-]{1,40})(?:\s++\[([^\[\]]{2,60})\])?$",
    re.IGNORECASE,
)
_STACKED_INITIALS_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,5}$")
_LEADING_STACKED_NATURAL_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z]{2,5})(?=\s++[A-Z\u00C0-\u024F][a-z\u00C0-\u024F])"
)
_SOCIAL_POST_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z0-9/\s.-]{1,40})\s++(?-i:post|tweet|status\s++update|reel|video)$",
)
_NEWS_CUES: Final[tuple[str, ...]] = (
    "guardian",
    "times",
    "herald",
    "age",
    "australian",
    "economist",
    "telegraph",
    "post",
    "news",
    "abc",
    "bbc",
    "reuters",
    "observer",
    "tribune",
    "chronicle",
    "financial review",
)


def expand_stacked_initials(given: str) -> str:
    """Expand UNSW stacked all-caps initials (e.g. ``JA`` -> ``J A``, ``SR`` -> ``S R``).

    Preserves natural given names (``Grace``) and hyphenated initials (``J-P``) untouched so
    converting ``harvard_au`` -> ``apa7`` or ``harvard_ctr`` never silently drops middle initials.
    """
    cleaned = given.strip()
    if not cleaned:
        return ""
    tokens: list[str] = []
    for word in cleaned.split():
        if _STACKED_INITIALS_TOKEN_RE.fullmatch(word):
            tokens.extend(list(word))
        else:
            tokens.append(word)
    return " ".join(tokens)


def _expand_contributor_initials(contrib: Contributor) -> Contributor:
    if contrib.is_organisation or contrib.is_mononym or contrib.static_ordering:
        return contrib
    if not contrib.given:
        return contrib
    expanded = expand_stacked_initials(contrib.given)
    if expanded != contrib.given:
        return replace(contrib, given=expanded)
    return contrib


def _expand_natural_editor_initials(raw: str) -> str:
    """Expand leading stacked initials on natural-order UNSW editors (``SR Leeder`` -> ``S R Leeder``)."""
    parts = re.split(r"(,?\s++(?:&|and)\s++|,\s++)", raw)
    out: list[str] = []
    for part in parts:
        if not part or re.fullmatch(r",?\s++(?:&|and)\s++|,\s++", part):
            out.append(part)
            continue
        stripped = part.strip()
        m = _LEADING_STACKED_NATURAL_RE.match(stripped)
        if m is not None:
            spaced = " ".join(list(m.group(1)))
            out.append(spaced + stripped[m.end() :])
        else:
            out.append(stripped)
    return "".join(out)


def split_unsw_author_year(line: str) -> tuple[str, str, str] | None:
    """Split a UNSW reference on its unparenthesized ``Year, `` in strictly bounded O(1) time.

    Scans ONLY a bounded prefix (``line[:2000]``) capped before the first quoted title,
    accessed/viewed clause, or URL/DOI token so accessed-date years or years inside
    ``'...'`` titles are never misread as the publication year.
    """
    prefix = line[:2000]
    cap = len(prefix)
    low_prefix = prefix.casefold()
    for barrier in (
        ", '",
        ", \u2018",
        ", accessed ",
        ", viewed ",
        ", retrieved ",
        "<http",
        "http://",
        "https://",
        "doi:",
    ):
        idx = low_prefix.find(barrier)
        if idx != -1 and idx < cap:
            cap = idx
    window = prefix[:cap]
    search_buf = prefix[: min(len(prefix), cap + 2)]
    m = _UNSW_REF_YEAR_RE.search(search_buf)
    if m is None or m.start() < 2 or m.start() >= len(window):
        return None
    author_slot = line[: m.start()].strip(" ,")
    year_token = m.group(1).strip()
    after_date = line[m.end() :].lstrip(" ,").strip()
    if not author_slot or not after_date:
        return None
    return (author_slot, year_token, after_date)


def _extract_single_quoted_title(text: str) -> tuple[str, str] | None:
    """Linear-time parser for single-quoted UNSW titles (allowing possessives like ``Teachers' ``)."""
    if not text or text[0] not in {"'", "\u2018"}:
        return None
    n = len(text)
    limit = min(n, 500)
    for i in range(1, limit):
        if text[i] not in {"'", "\u2019"}:
            continue
        j = i + 1
        while j < n and text[j] == " ":
            j += 1
        if j == n:
            title_val = text[1:i].strip()
            return (title_val, "") if title_val else None
        if text[j] in ",.":
            title_val = text[1:i].strip()
            if title_val:
                return (title_val, text[j + 1 :].strip())
    return None


def _split_top_level_commas(text: str) -> list[str]:
    """Split ``text`` on commas outside ``(...)`` and ``[...]`` in strictly O(n) time."""
    out: list[str] = []
    start = 0
    paren_d = 0
    brack_d = 0
    for idx, ch in enumerate(text):
        if ch == "(":
            paren_d += 1
        elif ch == ")" and paren_d > 0:
            paren_d -= 1
        elif ch == "[":
            brack_d += 1
        elif ch == "]" and brack_d > 0:
            brack_d -= 1
        elif ch == "," and paren_d == 0 and brack_d == 0:
            seg = text[start:idx].strip()
            if seg:
                out.append(seg)
            start = idx + 1
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out


def parse_citations(text: str) -> tuple[ParseCandidate, ...]:
    """Parse Australian Harvard (UNSW) parenthetical and narrative in-text citations."""
    return parse_author_date_citations(text, style_id="harvard_au")


def _strip_unsw_online_tail(
    text: str,
) -> tuple[str, PartialDate | None, str, str, str, str]:
    """Strip UNSW online tails (AI Retrieved, accessed/viewed + <URL>/Database, DOI:, <URL>)."""
    working = text
    accessed_date: PartialDate | None = None
    doi = ""
    url = ""
    arxiv_id = ""
    archive = ""

    ret_m = _UNSW_AI_RETRIEVED_RE.search(working)
    if ret_m is not None:
        accessed_date = parse_accessed_date(ret_m.group(1))
        d_r, u_r, ax_r = extract_doi_or_url(ret_m.group(2))
        doi, url, arxiv_id = d_r, u_r, ax_r
        working = working[: ret_m.start()].strip(" .,")
    else:
        acc_m = _UNSW_ACCESSED_URL_RE.search(working)
        if acc_m is not None:
            accessed_date = parse_accessed_date(acc_m.group(1))
            url_tok = acc_m.group(2) or acc_m.group(3) or ""
            db_tok = (acc_m.group(4) or "").strip()
            if url_tok:
                doi, url, arxiv_id = extract_doi_or_url(url_tok)
            elif db_tok:
                archive = db_tok
            working = working[: acc_m.start()].strip(" .,")
        else:
            ang_m = _UNSW_ANGLE_URL_RE.search(working)
            if ang_m is not None:
                doi, url, arxiv_id = extract_doi_or_url(ang_m.group(1))
                working = working[: ang_m.start()].strip(" .,")
            doi_m = _UNSW_DOI_TAIL_RE.search(working)
            if doi_m is not None:
                d_val, _u, _ax = extract_doi_or_url(doi_m.group(1))
                if d_val:
                    doi = d_val
                    working = working[: doi_m.start()].strip(" .,")
            acc_only = _UNSW_ACCESSED_ONLY_RE.search(working)
            if acc_only is not None:
                if accessed_date is None:
                    accessed_date = parse_accessed_date(acc_only.group(1))
                working = (working[: acc_only.start()] + " " + working[acc_only.end() :]).strip(
                    " .,"
                )
            if not doi and not url:
                working, doi, url, arxiv_id, _notes = strip_doi_and_urls_common(working)

    return (working, accessed_date, doi, url, arxiv_id, archive)


def _parse_unsw_legal_reference(
    line: str,
    index: int,
    *,
    raw_text: str | None = None,
    accessed_date: PartialDate | None = None,
    doi: str = "",
    url: str = "",
    arxiv_id: str = "",
    archive: str = "",
) -> ParseCandidate | None:
    """Parse canonical Australian Harvard case law and legislation references."""
    if _LEGAL_CONCAT_REJECT_RE.search(line) is not None:
        return None

    display_raw = raw_text if raw_text is not None else line
    case_m = _UNSW_AU_CASE_RE.fullmatch(line)
    if case_m is not None:
        case_name = case_m.group(1).strip(" ,.")
        legal_cit = case_m.group(2).strip(" .")
        yr_m = _EMBEDDED_YEAR_SIMPLE_RE.search(legal_cit)
        yr_int = int(yr_m.group(1)) if yr_m is not None else None
        yr_str = str(yr_int) if yr_int is not None else ""
        card = SourceCard(
            source_id=f"R{index + 1}",
            source_type=SourceType.CASE_LAW,
            title=case_name,
            legal_citation=legal_cit,
            published_date=PartialDate(year=yr_int, status="published")
            if yr_int is not None
            else None,
            accessed_date=accessed_date,
            doi=doi,
            url=url,
            arxiv_id=arxiv_id,
            archive=archive,
        )
        card = tag_parsed_provenance(card)
        return ParseCandidate(
            raw_text=display_raw,
            kind="reference",
            confidence="high",
            start=0,
            end=len(display_raw),
            card=card,
            warnings=(),
            extra={"year_suffix": "", "year_norm": yr_str},
        )

    leg_m = _UNSW_AU_LEG_RE.fullmatch(line)
    if leg_m is not None:
        title = leg_m.group(1).strip(" ,.")
        if ". " in title:
            return None
        juris_raw = leg_m.group(2).strip()
        juris = "AU" if juris_raw.casefold() == "cth" else juris_raw
        yr_m = _EMBEDDED_YEAR_SIMPLE_RE.search(title)
        yr_int = int(yr_m.group(1)) if yr_m is not None else None
        yr_str = str(yr_int) if yr_int is not None else ""
        card = SourceCard(
            source_id=f"R{index + 1}",
            source_type=SourceType.LEGISLATION,
            title=title,
            jurisdiction=juris,
            legal_citation=f"({juris_raw})",
            published_date=PartialDate(year=yr_int, status="published")
            if yr_int is not None
            else None,
            accessed_date=accessed_date,
            doi=doi,
            url=url,
            arxiv_id=arxiv_id,
            archive=archive,
        )
        card = tag_parsed_provenance(card)
        return ParseCandidate(
            raw_text=display_raw,
            kind="reference",
            confidence="high",
            start=0,
            end=len(display_raw),
            card=card,
            warnings=(),
            extra={"year_suffix": "", "year_norm": yr_str},
        )
    statute_cand = parse_statute_chapter_ref(
        line,
        index,
        raw_text=display_raw,
        accessed_date=accessed_date,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
        archive=archive,
    )
    if statute_cand is not None and statute_cand.card is not None:
        return replace(statute_cand, card=tag_parsed_provenance(statute_cand.card))
    return None


@dataclass(frozen=True, slots=True)
class _UnswBody:
    pub_date: PartialDate
    source_type: SourceType = SourceType.OTHER
    raw_source_type: str = ""
    is_authorless: bool = False
    title: str = ""
    container_title: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    article_number: str = ""
    edition: str = ""
    publisher: str = ""
    publisher_place: str = ""
    institution: str = ""
    genre: str = ""
    report_number: str = ""
    version: str = ""
    archive: str = ""
    translators: tuple[Contributor, ...] = ()
    authors: tuple[Contributor, ...] = ()
    editors: tuple[Contributor, ...] = ()
    conference_name: str = ""
    conference_location: str = ""


def _classify_unsw_av_raw_type(descriptor_low: str) -> str:
    if descriptor_low in _UNSW_FILM_DESCRIPTORS:
        return "film"
    if "podcast" in descriptor_low:
        return "podcast"
    if "television" in descriptor_low or "tv " in descriptor_low:
        return "tv_programme"
    return "video"


def _assign_publisher_and_place(tail_plain: list[str]) -> tuple[str, str]:
    if len(tail_plain) >= 2:
        return (tail_plain[0], tail_plain[1])
    if len(tail_plain) == 1:
        return (tail_plain[0], "")
    return ("", "")


def _parse_unsw_author_slot(
    author_slot: str,
) -> tuple[tuple[Contributor, ...], tuple[Contributor, ...], bool, bool, str, list[str]]:
    if (
        len(author_slot) >= 3
        and author_slot[0] in {"'", "\u2018"}
        and author_slot[-1] in {"'", "\u2019"}
    ):
        return ((), (), False, True, author_slot[1:-1].strip(), [])
    if not author_slot:
        return ((), (), False, False, "", [])
    contribs, is_ed, has_et_al, a_warns = parse_reference_author_slot(author_slot)
    expanded_contribs = tuple(_expand_contributor_initials(c) for c in contribs)
    if is_ed:
        return ((), expanded_contribs, has_et_al, False, "", list(a_warns))
    return (expanded_contribs, (), has_et_al, False, "", list(a_warns))


def _try_parse_unsw_day_date(seg_clean: str, pub_date: PartialDate) -> PartialDate | None:
    dm_m = _DAY_MONTH_UK_RE.fullmatch(seg_clean)
    if dm_m is not None and not dm_m.group(3):
        dy = int(dm_m.group(1))
        mo = _MONTH_MAP.get(dm_m.group(2).casefold())
        if mo is not None and 1 <= dy <= 31:
            return replace(pub_date, month=mo, day=dy)
    dm_rng = _DAY_RANGE_MONTH_UK_RE.fullmatch(seg_clean)
    if dm_rng is not None:
        dy1, dy2 = int(dm_rng.group(1)), int(dm_rng.group(2))
        mo = _MONTH_MAP.get(dm_rng.group(3).casefold())
        if mo is not None and 1 <= dy1 <= 31 and 1 <= dy2 <= 31:
            return replace(pub_date, month=mo, day=dy1, end_day=dy2)
    dm_xmo = _CROSS_MONTH_RANGE_UK_RE.fullmatch(seg_clean)
    if dm_xmo is not None:
        dy1, dy2 = int(dm_xmo.group(1)), int(dm_xmo.group(3))
        mo1 = _MONTH_MAP.get(dm_xmo.group(2).casefold())
        mo2 = _MONTH_MAP.get(dm_xmo.group(4).casefold())
        if mo1 is not None and mo2 is not None and 1 <= dy1 <= 31 and 1 <= dy2 <= 31:
            return replace(pub_date, month=mo1, day=dy1, end_month=mo2, end_day=dy2)
    return None


def _parse_unsw_chapter_body(
    title: str,
    chap_m: re.Match[str],
    *,
    authors: tuple[Contributor, ...],
    editors: tuple[Contributor, ...],
    pub_date: PartialDate,
    is_authorless: bool,
    archive: str,
) -> _UnswBody:
    if chap_m.group(1):
        ed_raw = _expand_natural_editor_initials(chap_m.group(1).strip())
        editors = tuple(_expand_contributor_initials(c) for c in parse_natural_editors(ed_raw))
    container_title = ""
    pages = ""
    edition = ""
    publisher = ""
    publisher_place = ""
    chap_segs = _split_top_level_commas(chap_m.group(2).strip())
    if chap_segs:
        container_title = chap_segs[0]
        tail_plain: list[str] = []
        for seg in chap_segs[1:]:
            pg_m = _PAGES_UNSW_RE.fullmatch(seg)
            ed_m = _EDITION_UNSW_RE.fullmatch(seg)
            if pg_m is not None:
                pages = pg_m.group(1).replace("\u2013", "-").strip()
            elif ed_m is not None:
                edition = ed_m.group(1)
            else:
                tail_plain.append(seg)
        publisher, publisher_place = _assign_publisher_and_place(tail_plain)

    return _UnswBody(
        pub_date=pub_date,
        source_type=SourceType.BOOK_CHAPTER,
        is_authorless=is_authorless,
        title=title,
        container_title=container_title,
        pages=pages,
        edition=edition,
        publisher=publisher,
        publisher_place=publisher_place,
        archive=archive,
        authors=authors,
        editors=editors,
    )


def _classify_unsw_quoted_work(
    source_type: SourceType,
    plain_segs: list[str],
    *,
    pub_date: PartialDate,
    saw_preprint: bool,
    saw_paper_presented: bool,
    volume: str,
    issue: str,
    article_number: str,
    doi: str,
    url: str,
    arxiv_id: str,
    container_title: str,
    institution: str,
    publisher_place: str,
    conference_location: str,
    archive: str,
) -> tuple[SourceType, str, str, str, str, str]:
    if source_type == SourceType.THESIS:
        if plain_segs:
            institution = plain_segs[0]
        if len(plain_segs) >= 2:
            publisher_place = plain_segs[1]
        return (
            source_type,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if saw_paper_presented:
        if plain_segs:
            institution = plain_segs[0]
        if len(plain_segs) >= 2:
            conference_location = plain_segs[1]
        return (
            SourceType.CONFERENCE_PAPER,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if source_type == SourceType.SOCIAL_MEDIA:
        return (
            source_type,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if (
        saw_preprint
        or is_preprint_url_or_repo(url, plain_segs[0] if plain_segs else "")
        or arxiv_id
    ):
        if plain_segs:
            archive = plain_segs[0]
        elif arxiv_id:
            archive = "arXiv"
        return (
            SourceType.PREPRINT,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if volume or issue or article_number or doi:
        if plain_segs:
            container_title = plain_segs[0]
        return (
            SourceType.JOURNAL_ARTICLE,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if pub_date.month is not None or (
        plain_segs and any(cue in plain_segs[0].casefold() for cue in _NEWS_CUES)
    ):
        if plain_segs:
            container_title = plain_segs[0]
        return (
            SourceType.NEWS_ARTICLE,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if plain_segs:
        return (
            SourceType.JOURNAL_ARTICLE,
            plain_segs[0],
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    if url:
        return (
            SourceType.WEBPAGE,
            container_title,
            institution,
            publisher_place,
            conference_location,
            archive,
        )
    return (
        source_type,
        container_title,
        institution,
        publisher_place,
        conference_location,
        archive,
    )


def _parse_unsw_quoted_work(
    quoted: tuple[str, str],
    *,
    authors: tuple[Contributor, ...],
    editors: tuple[Contributor, ...],
    pub_date: PartialDate,
    is_authorless: bool,
    doi: str,
    url: str,
    arxiv_id: str,
    archive: str,
) -> _UnswBody:
    title = quoted[0]
    rest = quoted[1].strip(" .,")
    chap_m = _CHAPTER_IN_UNSW_RE.match(rest) if rest else None
    if chap_m is not None:
        return _parse_unsw_chapter_body(
            title,
            chap_m,
            authors=authors,
            editors=editors,
            pub_date=pub_date,
            is_authorless=is_authorless,
            archive=archive,
        )

    source_type: SourceType = SourceType.OTHER
    container_title = ""
    volume = ""
    issue = ""
    pages = ""
    article_number = ""
    genre = ""
    conference_name = ""
    plain_segs: list[str] = []
    saw_preprint = False
    saw_paper_presented = False

    for seg in _split_top_level_commas(rest):
        seg_clean = seg.strip()
        if not seg_clean:
            continue
        low_s = seg_clean.casefold()
        if low_s == "preprint":
            saw_preprint = True
            continue
        if low_s.startswith("paper presented at "):
            saw_paper_presented = True
            conference_name = seg_clean[len("paper presented at ") :].strip()
            continue
        if _THESIS_UNSW_RE.fullmatch(seg_clean) is not None:
            source_type = SourceType.THESIS
            genre = seg_clean
            continue
        v_m = _VOL_UNSW_RE.fullmatch(seg_clean)
        if v_m is not None:
            volume = v_m.group(1).strip()
            continue
        n_m = _NO_UNSW_RE.fullmatch(seg_clean)
        if n_m is not None:
            issue = n_m.group(1).strip()
            continue
        pg_m = _PAGES_UNSW_RE.fullmatch(seg_clean)
        if pg_m is not None:
            pages = pg_m.group(1).replace("\u2013", "-").strip()
            continue
        art_m = _ARTICLE_UNSW_RE.fullmatch(seg_clean)
        if art_m is not None:
            article_number = art_m.group(1).strip()
            continue
        updated_date = _try_parse_unsw_day_date(seg_clean, pub_date)
        if updated_date is not None:
            pub_date = updated_date
            continue
        soc_m = _SOCIAL_POST_RE.fullmatch(seg_clean)
        if soc_m is not None and source_type == SourceType.OTHER:
            source_type = SourceType.SOCIAL_MEDIA
            container_title = soc_m.group(1).strip()
            genre = seg_clean
            continue
        plain_segs.append(seg_clean)

    (
        source_type,
        container_title,
        institution,
        publisher_place,
        conference_location,
        archive,
    ) = _classify_unsw_quoted_work(
        source_type,
        plain_segs,
        pub_date=pub_date,
        saw_preprint=saw_preprint,
        saw_paper_presented=saw_paper_presented,
        volume=volume,
        issue=issue,
        article_number=article_number,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
        container_title=container_title,
        institution="",
        publisher_place="",
        conference_location="",
        archive=archive,
    )
    return _UnswBody(
        pub_date=pub_date,
        source_type=source_type,
        is_authorless=is_authorless,
        title=title,
        container_title=container_title,
        volume=volume,
        issue=issue,
        pages=pages,
        article_number=article_number,
        publisher_place=publisher_place,
        institution=institution,
        genre=genre,
        archive=archive,
        authors=authors,
        editors=editors,
        conference_name=conference_name,
        conference_location=conference_location,
    )


def _strip_unsw_title_genre_and_version(title: str) -> tuple[str, str, str, SourceType]:
    genre = ""
    version = ""
    source_type: SourceType = SourceType.OTHER
    if not title.endswith("]"):
        return (title, genre, version, source_type)
    br_off = max(0, len(title) - 64)
    br_m = _TRAILING_BRACKET_GENRE_RE.search(title, br_off)
    if br_m is None or br_m.start() == 0 or not title[br_m.start() - 1].isspace():
        return (title, genre, version, source_type)
    genre = br_m.group(1).strip()
    title = title[: br_m.start()].rstrip()
    if _SOFTWARE_GENRE_RE.search(genre) is not None:
        source_type = SourceType.SOFTWARE
    if title.endswith(")"):
        pv_off = max(0, len(title) - 56)
        pv_m = _PAREN_VERSION_TAIL_RE.search(title, pv_off)
        if pv_m is not None and pv_m.start() > 0 and title[pv_m.start() - 1].isspace():
            version = pv_m.group(1).strip()
            title = title[: pv_m.start()].rstrip()
    return (title, genre, version, source_type)


def _parse_unsw_standalone_body(
    after_date: str,
    *,
    author_slot: str,
    authors: tuple[Contributor, ...],
    editors: tuple[Contributor, ...],
    pub_date: PartialDate,
    is_authorless: bool,
    doi: str,
    url: str,
    archive: str,
) -> _UnswBody | None:
    segs = _split_top_level_commas(after_date)
    if not segs:
        return None

    source_type: SourceType = SourceType.OTHER
    raw_source_type = ""
    genre = ""
    edition = ""
    version = ""
    report_number = ""
    translators: tuple[Contributor, ...] = ()
    first_seg = segs[0].strip()
    first_seg_low = first_seg.casefold()
    first_ed_m = _EDITION_UNSW_RE.fullmatch(first_seg)

    if first_seg_low in _UNSW_AV_DESCRIPTORS:
        source_type = SourceType.AUDIOVISUAL
        is_authorless = True
        title = author_slot
        authors = ()
        editors = ()
        genre = first_seg
        raw_source_type = _classify_unsw_av_raw_type(first_seg_low)
        rest_segs = segs[1:]
    elif first_ed_m is not None:
        is_authorless = True
        title = author_slot
        authors = ()
        editors = ()
        edition = first_ed_m.group(1)
        rest_segs = segs[1:]
    else:
        title, genre, version, source_type = _strip_unsw_title_genre_and_version(first_seg)
        rest_segs = segs[1:]

    tail_plain: list[str] = []
    for seg in rest_segs:
        seg_clean = seg.strip()
        if not seg_clean:
            continue
        seg_low = seg_clean.casefold()
        if seg_low in _UNSW_AV_DESCRIPTORS and source_type == SourceType.OTHER:
            source_type = SourceType.AUDIOVISUAL
            genre = seg_clean
            raw_source_type = _classify_unsw_av_raw_type(seg_low)
            continue
        dm_m = _DAY_MONTH_UK_RE.fullmatch(seg_clean)
        if dm_m is not None and not dm_m.group(3) and source_type == SourceType.AUDIOVISUAL:
            dy = int(dm_m.group(1))
            mo = _MONTH_MAP.get(dm_m.group(2).casefold())
            if mo is not None and 1 <= dy <= 31:
                pub_date = replace(pub_date, month=mo, day=dy)
                continue
        ed_m = _EDITION_UNSW_RE.fullmatch(seg_clean)
        if ed_m is not None:
            edition = ed_m.group(1)
            continue
        tr_m = _TRANS_UNSW_RE.fullmatch(seg_clean)
        if tr_m is not None:
            tr_raw = _expand_natural_editor_initials(tr_m.group(1).strip())
            translators = tuple(
                replace(_expand_contributor_initials(c), role="translator")
                for c in parse_natural_editors(tr_raw)[:MAX_CONTRIBUTOR_COUNT]
            )
            continue
        if _REPORT_NUM_UNSW_RE.fullmatch(seg_clean) is not None:
            report_number = seg_clean
            source_type = SourceType.REPORT
            continue
        ver_m = _VERSION_UNSW_RE.fullmatch(seg_clean)
        if ver_m is not None:
            version = ver_m.group(1).strip()
            if ver_m.group(2):
                genre = ver_m.group(2).strip()
                source_type = SourceType.SOFTWARE
            continue
        if seg_low == "dataset":
            source_type = SourceType.DATASET
            continue
        tail_plain.append(seg_clean)

    container_title = ""
    publisher = ""
    publisher_place = ""
    if source_type == SourceType.OTHER:
        if url and not doi and not edition and not report_number and len(tail_plain) <= 1:
            source_type = SourceType.WEBPAGE
            if tail_plain:
                container_title = tail_plain[0]
        else:
            source_type = SourceType.BOOK
            publisher, publisher_place = _assign_publisher_and_place(tail_plain)
    else:
        publisher, publisher_place = _assign_publisher_and_place(tail_plain)

    return _UnswBody(
        pub_date=pub_date,
        source_type=source_type,
        raw_source_type=raw_source_type,
        is_authorless=is_authorless,
        title=title,
        container_title=container_title,
        edition=edition,
        publisher=publisher,
        publisher_place=publisher_place,
        genre=genre,
        report_number=report_number,
        version=version,
        archive=archive,
        translators=translators,
        authors=authors,
        editors=editors,
    )


def _parse_single_unsw_reference(raw_line: str, index: int) -> ParseCandidate:
    scrubbed_raw = strip_control_and_bidi(raw_line)
    line = " ".join(scrubbed_raw.strip().split())
    if not line or len(line) < 10 or has_placeholder_brackets(line):
        return make_unparsed_reference(scrubbed_raw)

    legal_core, leg_acc, leg_doi, leg_url, leg_ax, leg_arch = _strip_unsw_online_tail(line)
    legal_cand = _parse_unsw_legal_reference(
        legal_core,
        index,
        raw_text=scrubbed_raw.strip(),
        accessed_date=leg_acc,
        doi=leg_doi,
        url=leg_url,
        arxiv_id=leg_ax,
        archive=leg_arch,
    )
    if legal_cand is not None:
        return legal_cand

    split_ay = split_unsw_author_year(line)
    if split_ay is None:
        return make_unparsed_reference(scrubbed_raw)

    author_slot, year_token, after_date = split_ay
    pub_date, year_suffix, year_norm = parse_date_paren_content(year_token, "")
    after_date, accessed_date, doi, url, arxiv_id, archive = _strip_unsw_online_tail(after_date)
    after_date = after_date.rstrip(" .").strip()
    if not after_date:
        return make_unparsed_reference(scrubbed_raw)

    authors, editors, has_et_al, is_authorless, authorless_quoted_title, warnings = (
        _parse_unsw_author_slot(author_slot)
    )
    quoted = (
        (authorless_quoted_title, after_date)
        if authorless_quoted_title
        else _extract_single_quoted_title(after_date)
    )
    if quoted is not None:
        body: _UnswBody | None = _parse_unsw_quoted_work(
            quoted,
            authors=authors,
            editors=editors,
            pub_date=pub_date,
            is_authorless=is_authorless,
            doi=doi,
            url=url,
            arxiv_id=arxiv_id,
            archive=archive,
        )
    else:
        body = _parse_unsw_standalone_body(
            after_date,
            author_slot=author_slot,
            authors=authors,
            editors=editors,
            pub_date=pub_date,
            is_authorless=is_authorless,
            doi=doi,
            url=url,
            archive=archive,
        )
    if body is None:
        return make_unparsed_reference(scrubbed_raw)

    if not body.title or (
        not body.authors
        and not body.editors
        and not body.is_authorless
        and body.source_type != SourceType.AUDIOVISUAL
    ):
        return make_unparsed_reference(scrubbed_raw)

    card = SourceCard(
        source_id=f"R{index + 1}",
        source_type=body.source_type,
        raw_source_type=body.raw_source_type if body.source_type == SourceType.AUDIOVISUAL else "",
        authors=body.authors,
        editors=body.editors,
        translators=body.translators,
        has_et_al=has_et_al,
        published_date=body.pub_date,
        accessed_date=accessed_date,
        is_dynamic_web=False,
        title=body.title,
        container_title=body.container_title,
        volume=body.volume,
        issue=body.issue,
        pages=body.pages,
        article_number=body.article_number,
        edition=body.edition,
        publisher=body.publisher,
        publisher_place=body.publisher_place,
        institution=body.institution,
        genre=body.genre,
        report_number=body.report_number,
        version=body.version,
        archive=body.archive,
        conference_name=body.conference_name,
        conference_location=body.conference_location,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    )
    card = tag_parsed_provenance(card)
    conf: Literal["high", "medium", "low"] = (
        "medium" if (warnings or body.source_type == SourceType.OTHER) else "high"
    )
    raw_stripped = scrubbed_raw.strip()
    return ParseCandidate(
        raw_text=raw_stripped,
        kind="reference",
        confidence=conf,
        start=0,
        end=len(raw_stripped),
        card=card,
        warnings=tuple(warnings),
        extra={"year_suffix": year_suffix, "year_norm": year_norm},
    )


def parse_references(text_or_lines: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
    """Parse Australian Harvard (UNSW) reference entries into ``ParseCandidate`` records."""
    lines = normalize_reference_lines(text_or_lines)
    return tuple(_parse_single_unsw_reference(line, idx) for idx, line in enumerate(lines))


__all__ = [
    "expand_stacked_initials",
    "parse_citations",
    "parse_references",
    "split_unsw_author_year",
]
