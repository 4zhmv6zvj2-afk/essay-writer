"""Cite Them Right Harvard citation and reference-list parsers.

All regexes use bounded windows or possessive quantifiers (strictly O(n), zero ReDoS).
DOI/URL classification strictly delegates to ``camp_cite.identifiers`` / ``urlsplit``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from camp_cite._legal_detect import parse_neutral_case_ref, parse_statute_chapter_ref
from camp_cite.model import (
    Contributor,
    ParseCandidate,
    PartialDate,
    SourceCard,
    SourceType,
)
from camp_cite.names import KNOWN_ORGANISATIONS, is_organisation_name
from camp_cite.styles._parse_common import (
    _DAY_MONTH_UK_RE,
    _MONTH_MAP,
    _REF_DATE_PAREN_RE,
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
    split_reference_sentences,
    strip_doi_and_urls_common,
    tag_parsed_provenance,
)

_ACCESSED_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Accessed\s*+:\s*+([^()]{1,60})\s*+\)\.?",
    re.IGNORECASE,
)
_AVAILABLE_AT_RE: Final[re.Pattern[str]] = re.compile(
    r"\bAvailable\s++at\s*+:\s*+([^\n]{1,320})$",
    re.IGNORECASE,
)
_PREPRINT_TAG_RE: Final[re.Pattern[str]] = re.compile(r"\s*+\[\s*+Preprint\s*+\]", re.IGNORECASE)
_CHAPTER_IN_RE: Final[re.Pattern[str]] = re.compile(
    r"^in\s++([^()]{2,140})\(\s*+eds?\.?\s*+\)\s++(.+)$",
    re.IGNORECASE,
)
_TRAILING_PAGES_RE: Final[re.Pattern[str]] = re.compile(
    rf",?\s++pp?\.\s*+({PAGE_SPAN_PATTERN})\s*+\.?$",
    re.IGNORECASE,
)
_TRAILING_ARTICLE_RE: Final[re.Pattern[str]] = re.compile(
    r",?\s++article\s++([A-Za-z0-9.-]{1,32})\s*+\.?$",
    re.IGNORECASE,
)
_TRAILING_VOL_ISSUE_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+(?:Vol\.\s*+)?(\d{1,5})\s*+\(\s*+([^()]{1,24})\s*+\)\s*+$",
    re.IGNORECASE,
)
_TRAILING_VOL_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+(?:Vol\.\s*+)?(\d{1,5})\s*+$",
    re.IGNORECASE,
)
_TRAILING_ISSUE_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*+\(\s*+([^()]{1,24})\s*+\)\s*+$",
)
_EDITION_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,3}(?:st|nd|rd|th)|revised|rev\.)\s++(?:edn\.?|ed\.?|edition)\.?$",
    re.IGNORECASE,
)
_TRANSLATED_BY_RE: Final[re.Pattern[str]] = re.compile(
    r"^Translated\s++by\s++(.+)$",
    re.IGNORECASE,
)
_THESIS_GENRE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Unpublished\s++)?(?:PhD|DPhil|Doctoral|Master'?s|MA|MSc|MPhil|Undergraduate)\s++(?:thesis|dissertation)\.?$",
    re.IGNORECASE,
)
_REPORT_NUM_RE: Final[re.Pattern[str]] = re.compile(
    r"^(Report|Policy\s++Paper|Working\s++Paper|Technical\s++Report|Briefing\s++Paper|Research\s++Report|Discussion\s++Paper)\s++(?:No\.?\s*+)?([A-Za-z0-9./-]{1,32})$",
    re.IGNORECASE,
)
_PLACE_PUBLISHER_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Z][A-Za-z.\s,'-]{1,45})\s*+:\s++([A-Za-z0-9][^:]{1,90})$",
)
_NEWS_CUES: Final[tuple[str, ...]] = (
    "guardian",
    "times",
    "economist",
    "telegraph",
    "post",
    "news",
    "bbc",
    "reuters",
    "herald",
    "observer",
)


@dataclass(frozen=True, slots=True)
class _HarvardBody:
    pub_date: PartialDate
    source_type: SourceType = SourceType.OTHER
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
    archive: str = ""
    translators: tuple[Contributor, ...] = ()
    authors: tuple[Contributor, ...] = ()
    editors: tuple[Contributor, ...] = ()


def parse_citations(text: str) -> tuple[ParseCandidate, ...]:
    """Parse UK Cite Them Right Harvard parenthetical and narrative in-text citations."""
    return parse_author_date_citations(text, style_id="harvard_ctr")


def _extract_single_quoted_title(text: str) -> tuple[str, str] | None:
    """Linear-time parser for Harvard single-quoted titles (allowing plural possessives like ``Teachers' ``)."""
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
        if text[i - 1] in "?!" and text[j].isupper():
            title_val = text[1:i].strip()
            if title_val:
                return (title_val, text[j:].strip())
    return None


def _split_place_publisher(segment: str) -> tuple[str, str]:
    m = _PLACE_PUBLISHER_RE.fullmatch(segment.strip())
    if m is None:
        return ("", segment.strip())
    place = m.group(1).strip()
    pub = m.group(2).strip()
    if place.casefold() in {"available at", "accessed", "doi", "http", "https"}:
        return ("", segment.strip())
    return (place, pub)


def _strip_harvard_tails(
    after_date: str,
) -> tuple[str, PartialDate | None, str, str, str, bool]:
    accessed_date: PartialDate | None = None
    acc_m = _ACCESSED_RE.search(after_date)
    if acc_m is not None:
        accessed_date = parse_accessed_date(acc_m.group(1))
        after_date = (after_date[: acc_m.start()] + " " + after_date[acc_m.end() :]).strip()

    doi = ""
    url = ""
    arxiv_id = ""
    avail_m = _AVAILABLE_AT_RE.search(after_date)
    if avail_m is not None:
        locator_str = avail_m.group(1).strip().rstrip(".")
        doi, url, arxiv_id = extract_doi_or_url(locator_str)
        after_date = after_date[: avail_m.start()].strip(" .")
    else:
        after_date, doi, url, arxiv_id, _notes = strip_doi_and_urls_common(after_date)

    is_preprint_tag = _PREPRINT_TAG_RE.search(after_date) is not None
    if is_preprint_tag:
        after_date = _PREPRINT_TAG_RE.sub("", after_date).strip()

    return (after_date, accessed_date, doi, url, arxiv_id, is_preprint_tag)


def _parse_harvard_author_slot(
    author_slot: str,
) -> tuple[tuple[Contributor, ...], tuple[Contributor, ...], bool, bool, list[str]]:
    if not author_slot:
        return ((), (), False, False, [])
    contribs, is_ed, has_et_al, a_warns = parse_reference_author_slot(author_slot)
    warnings = list(a_warns)
    if is_ed:
        return ((), contribs, is_ed, has_et_al, warnings)
    return (contribs, (), is_ed, has_et_al, warnings)


def _parse_harvard_chapter_body(
    title: str,
    chap_m: re.Match[str],
    *,
    authors: tuple[Contributor, ...],
    pub_date: PartialDate,
) -> _HarvardBody:
    editors = parse_natural_editors(chap_m.group(1))
    chap_body = chap_m.group(2).strip()
    pages = ""
    p_m = _TRAILING_PAGES_RE.search(chap_body)
    if p_m is not None:
        pages = p_m.group(1).strip()
        chap_body = chap_body[: p_m.start()].strip(" .,")

    container_title = ""
    volume = ""
    edition = ""
    publisher = ""
    publisher_place = ""
    translators: tuple[Contributor, ...] = ()

    sents = split_reference_sentences(chap_body)
    if sents:
        book_head = sents[0]
        v_m = _TRAILING_VOL_ONLY_RE.search(book_head)
        if v_m is not None:
            volume = v_m.group(1)
            book_head = book_head[: v_m.start()].strip(" ,")
        container_title = book_head
        for seg in sents[1:]:
            ed_m = _EDITION_RE.fullmatch(seg)
            tr_m = _TRANSLATED_BY_RE.fullmatch(seg)
            if ed_m is not None:
                edition = ed_m.group(1)
            elif tr_m is not None:
                translators = tuple(
                    replace(c, role="translator") for c in parse_natural_editors(tr_m.group(1))
                )
            else:
                pl, pb = _split_place_publisher(seg)
                if pl:
                    publisher_place = pl
                    publisher = pb
                elif pb and not publisher:
                    publisher = pb

    return _HarvardBody(
        pub_date=pub_date,
        source_type=SourceType.BOOK_CHAPTER,
        title=title,
        container_title=container_title,
        volume=volume,
        pages=pages,
        edition=edition,
        publisher=publisher,
        publisher_place=publisher_place,
        translators=translators,
        authors=authors,
        editors=editors,
    )


def _strip_harvard_volume_issue(text: str) -> tuple[str, str, str]:
    vi_m = _TRAILING_VOL_ISSUE_RE.search(text)
    if vi_m is not None:
        return (text[: vi_m.start()].strip(" .,"), vi_m.group(1).strip(), vi_m.group(2).strip())
    v_m = _TRAILING_VOL_ONLY_RE.search(text)
    if v_m is not None:
        return (text[: v_m.start()].strip(" .,"), v_m.group(1).strip(), "")
    i_m = _TRAILING_ISSUE_ONLY_RE.search(text)
    if i_m is not None:
        return (text[: i_m.start()].strip(" .,"), "", i_m.group(1).strip())
    return (text, "", "")


def _strip_harvard_trailing_day_month(text: str, pub_date: PartialDate) -> tuple[str, PartialDate]:
    if "," in text:
        left_c, right_c = text.rsplit(",", 1)
        candidate = right_c.strip()
        remaining = left_c.strip(" .,")
    else:
        candidate = text.strip()
        remaining = ""
    dm_m = _DAY_MONTH_UK_RE.fullmatch(candidate)
    if dm_m is None:
        return (text, pub_date)
    dy = int(dm_m.group(1))
    mo = _MONTH_MAP.get(dm_m.group(2).casefold())
    if mo is not None and 1 <= dy <= 31:
        return (remaining, replace(pub_date, month=mo, day=dy))
    return (text, pub_date)


def _classify_harvard_quoted_type(
    container_title: str,
    *,
    pub_date: PartialDate,
    is_preprint_tag: bool,
    volume: str,
    issue: str,
    article_number: str,
    doi: str,
    url: str,
    arxiv_id: str,
) -> tuple[SourceType, str, str]:
    if is_preprint_tag or is_preprint_url_or_repo(url, container_title) or arxiv_id:
        return (SourceType.PREPRINT, "", container_title or ("arXiv" if arxiv_id else ""))
    if volume or issue or article_number or doi:
        return (SourceType.JOURNAL_ARTICLE, container_title, "")
    if pub_date.month is not None or (
        container_title and any(cue in container_title.casefold() for cue in _NEWS_CUES)
    ):
        return (SourceType.NEWS_ARTICLE, container_title, "")
    if container_title:
        return (SourceType.JOURNAL_ARTICLE, container_title, "")
    if url:
        return (SourceType.WEBPAGE, container_title, "")
    return (SourceType.OTHER, container_title, "")


def _parse_harvard_quoted_work(
    quoted_title: tuple[str, str],
    *,
    authors: tuple[Contributor, ...],
    editors: tuple[Contributor, ...],
    pub_date: PartialDate,
    is_preprint_tag: bool,
    doi: str,
    url: str,
    arxiv_id: str,
) -> _HarvardBody:
    title = quoted_title[0]
    rest = quoted_title[1].strip(" .,")
    chap_m = _CHAPTER_IN_RE.match(rest) if rest else None
    if chap_m is not None:
        return _parse_harvard_chapter_body(title, chap_m, authors=authors, pub_date=pub_date)

    working_rest = rest
    pages = ""
    p_m = _TRAILING_PAGES_RE.search(working_rest)
    if p_m is not None:
        pages = p_m.group(1).strip()
        working_rest = working_rest[: p_m.start()].strip(" .,")

    article_number = ""
    art_m = _TRAILING_ARTICLE_RE.search(working_rest)
    if art_m is not None:
        article_number = art_m.group(1).strip()
        working_rest = working_rest[: art_m.start()].strip(" .,")

    working_rest, volume, issue = _strip_harvard_volume_issue(working_rest)
    working_rest, pub_date = _strip_harvard_trailing_day_month(working_rest, pub_date)
    container_title = working_rest.strip(" .,")

    if (
        not container_title
        and len(authors) == 1
        and authors[0].is_organisation
        and (pub_date.month is not None or volume or issue or pages)
    ):
        container_title = authors[0].literal or authors[0].family
        authors = ()

    source_type, container_title, archive = _classify_harvard_quoted_type(
        container_title,
        pub_date=pub_date,
        is_preprint_tag=is_preprint_tag,
        volume=volume,
        issue=issue,
        article_number=article_number,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    )
    return _HarvardBody(
        pub_date=pub_date,
        source_type=source_type,
        title=title,
        container_title=container_title,
        volume=volume,
        issue=issue,
        pages=pages,
        article_number=article_number,
        archive=archive,
        authors=authors,
        editors=editors,
    )


def _is_harvard_anon_title_first(
    author_slot: str,
    sents: list[str],
    *,
    is_ed: bool,
    has_et_al: bool,
) -> bool:
    first_seg = sents[0].strip()
    first_is_pub_meta = (
        _EDITION_RE.fullmatch(first_seg) is not None
        or _TRANSLATED_BY_RE.fullmatch(first_seg) is not None
        or (len(sents) == 1 and bool(_split_place_publisher(first_seg)[0]))
    )
    return (
        bool(author_slot)
        and not is_ed
        and not has_et_al
        and "," not in author_slot
        and author_slot.casefold() not in KNOWN_ORGANISATIONS
        and (
            not is_organisation_name(author_slot)
            or author_slot.casefold().startswith(("the ", "a ", "an "))
        )
        and first_is_pub_meta
    )


def _classify_harvard_standalone_type(
    source_type: SourceType,
    *,
    is_preprint_tag: bool,
    url: str,
    doi: str,
    arxiv_id: str,
    publisher: str,
    publisher_place: str,
    edition: str,
    report_number: str,
    accessed_date: PartialDate | None,
) -> tuple[SourceType, str, str, str]:
    if source_type != SourceType.OTHER:
        return (source_type, publisher, "", "")
    if is_preprint_tag or is_preprint_url_or_repo(url, publisher) or arxiv_id:
        return (SourceType.PREPRINT, "", publisher, "")
    if url and not doi and not publisher_place and not edition and not report_number:
        return (SourceType.WEBPAGE, "", "", publisher)
    if publisher_place or publisher or edition:
        return (SourceType.BOOK, publisher, "", "")
    if accessed_date is not None:
        return (SourceType.WEBPAGE, publisher, "", "")
    return (SourceType.BOOK, publisher, "", "")


def _parse_harvard_standalone_work(
    after_date: str,
    *,
    author_slot: str,
    authors: tuple[Contributor, ...],
    editors: tuple[Contributor, ...],
    pub_date: PartialDate,
    is_ed: bool,
    has_et_al: bool,
    is_preprint_tag: bool,
    doi: str,
    url: str,
    arxiv_id: str,
    accessed_date: PartialDate | None,
) -> _HarvardBody | None:
    sents = split_reference_sentences(after_date)
    if not sents:
        return None

    if _is_harvard_anon_title_first(author_slot, sents, is_ed=is_ed, has_et_al=has_et_al):
        authors = ()
        editors = ()
        title = author_slot
        meta_sents = sents
    else:
        title = sents[0].strip()
        meta_sents = sents[1:]

    source_type: SourceType = SourceType.OTHER
    edition = ""
    publisher = ""
    publisher_place = ""
    institution = ""
    genre = ""
    report_number = ""
    translators: tuple[Contributor, ...] = ()

    for seg in meta_sents:
        seg_clean = seg.strip()
        if not seg_clean:
            continue
        ed_m = _EDITION_RE.fullmatch(seg_clean)
        if ed_m is not None:
            edition = ed_m.group(1)
            continue
        tr_m = _TRANSLATED_BY_RE.fullmatch(seg_clean)
        if tr_m is not None:
            translators = tuple(
                replace(c, role="translator") for c in parse_natural_editors(tr_m.group(1))
            )
            continue
        if _THESIS_GENRE_RE.fullmatch(seg_clean) is not None:
            genre = seg_clean.rstrip(".")
            source_type = SourceType.THESIS
            continue
        rep_m = _REPORT_NUM_RE.fullmatch(seg_clean)
        if rep_m is not None:
            genre = rep_m.group(1).strip()
            report_number = rep_m.group(2).strip()
            source_type = SourceType.REPORT
            continue
        pl, pb = _split_place_publisher(seg_clean)
        if pl:
            publisher_place = pl
            publisher = pb
            continue
        if source_type == SourceType.THESIS and not institution:
            institution = seg_clean
        elif not publisher:
            publisher = seg_clean

    source_type, publisher, archive, container_title = _classify_harvard_standalone_type(
        source_type,
        is_preprint_tag=is_preprint_tag,
        url=url,
        doi=doi,
        arxiv_id=arxiv_id,
        publisher=publisher,
        publisher_place=publisher_place,
        edition=edition,
        report_number=report_number,
        accessed_date=accessed_date,
    )
    return _HarvardBody(
        pub_date=pub_date,
        source_type=source_type,
        title=title,
        container_title=container_title,
        edition=edition,
        publisher=publisher,
        publisher_place=publisher_place,
        institution=institution,
        genre=genre,
        report_number=report_number,
        archive=archive,
        translators=translators,
        authors=authors,
        editors=editors,
    )


def _parse_single_harvard_reference(raw_line: str, index: int) -> ParseCandidate:
    line = " ".join(raw_line.strip().split())
    if not line or len(line) < 10 or has_placeholder_brackets(line):
        return make_unparsed_reference(raw_line)

    legal_core, legal_acc, legal_doi, legal_url, legal_ax, _is_pre = _strip_harvard_tails(line)
    legal_cand = parse_statute_chapter_ref(
        legal_core,
        index,
        raw_text=raw_line.strip(),
        accessed_date=legal_acc,
        doi=legal_doi,
        url=legal_url,
        arxiv_id=legal_ax,
    ) or parse_neutral_case_ref(
        legal_core,
        index,
        require_quoted=True,
        raw_text=raw_line.strip(),
        accessed_date=legal_acc,
        doi=legal_doi,
        url=legal_url,
        arxiv_id=legal_ax,
    )
    if legal_cand is not None and legal_cand.card is not None:
        return replace(legal_cand, card=tag_parsed_provenance(legal_cand.card))

    date_m = _REF_DATE_PAREN_RE.search(line)
    if date_m is None:
        return make_unparsed_reference(raw_line)

    author_slot = line[: date_m.start()].strip(" .")
    after_date = line[date_m.end() :].lstrip(". ").strip()
    if not after_date:
        return make_unparsed_reference(raw_line)

    pub_date, year_suffix, year_norm = parse_date_paren_content(
        date_m.group(1),
        date_m.group(2) or "",
    )
    after_date, accessed_date, doi, url, arxiv_id, is_preprint_tag = _strip_harvard_tails(
        after_date
    )
    authors, editors, is_ed, has_et_al, warnings = _parse_harvard_author_slot(author_slot)

    quoted_title = _extract_single_quoted_title(after_date)
    if quoted_title is not None:
        body: _HarvardBody | None = _parse_harvard_quoted_work(
            quoted_title,
            authors=authors,
            editors=editors,
            pub_date=pub_date,
            is_preprint_tag=is_preprint_tag,
            doi=doi,
            url=url,
            arxiv_id=arxiv_id,
        )
    else:
        body = _parse_harvard_standalone_work(
            after_date,
            author_slot=author_slot,
            authors=authors,
            editors=editors,
            pub_date=pub_date,
            is_ed=is_ed,
            has_et_al=has_et_al,
            is_preprint_tag=is_preprint_tag,
            doi=doi,
            url=url,
            arxiv_id=arxiv_id,
            accessed_date=accessed_date,
        )
    if body is None:
        return make_unparsed_reference(raw_line)

    if not body.title or (
        not body.authors
        and not body.editors
        and not body.container_title
        and not (body.publisher or body.publisher_place)
    ):
        return make_unparsed_reference(raw_line)

    card = SourceCard(
        source_id=f"R{index + 1}",
        source_type=body.source_type,
        authors=body.authors,
        editors=body.editors,
        translators=body.translators,
        has_et_al=has_et_al,
        published_date=body.pub_date,
        accessed_date=accessed_date,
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
        archive=body.archive,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    )
    card = tag_parsed_provenance(card)
    conf: Literal["high", "medium", "low"] = (
        "medium" if (warnings or body.source_type == SourceType.OTHER) else "high"
    )
    raw_stripped = raw_line.strip()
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
    """Parse UK Cite Them Right Harvard reference entries into ``ParseCandidate`` records."""
    lines = normalize_reference_lines(text_or_lines)
    return tuple(_parse_single_harvard_reference(line, idx) for idx, line in enumerate(lines))
