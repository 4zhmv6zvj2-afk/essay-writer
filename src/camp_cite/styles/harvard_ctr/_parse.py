"""Cite Them Right Harvard citation and reference-list parsers.

All regexes use bounded windows or possessive quantifiers (strictly O(n), zero ReDoS).
DOI/URL classification strictly delegates to ``camp_cite.identifiers`` / ``urlsplit``.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Final, Literal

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

# ---------------------------------------------------------------------------
# Linear-time Harvard CTR Reference Patterns
# ---------------------------------------------------------------------------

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


def _parse_single_harvard_reference(raw_line: str, index: int) -> ParseCandidate:
    line = " ".join(raw_line.strip().split())
    if not line or len(line) < 10 or has_placeholder_brackets(line):
        return make_unparsed_reference(raw_line)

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

    warnings: list[str] = []
    # Extract (Accessed: ...)
    accessed_date: PartialDate | None = None
    acc_m = _ACCESSED_RE.search(after_date)
    if acc_m is not None:
        accessed_date = parse_accessed_date(acc_m.group(1))
        after_date = (after_date[: acc_m.start()] + " " + after_date[acc_m.end() :]).strip()

    # Extract Available at: <doi or url>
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

    # Detect [Preprint] tag
    is_preprint_tag = _PREPRINT_TAG_RE.search(after_date) is not None
    if is_preprint_tag:
        after_date = _PREPRINT_TAG_RE.sub("", after_date).strip()

    # Parse author slot
    authors: tuple[Contributor, ...] = ()
    editors: tuple[Contributor, ...] = ()
    is_ed = False
    has_et_al = False
    if author_slot:
        contribs, is_ed, has_et_al, a_warns = parse_reference_author_slot(author_slot)
        warnings.extend(a_warns)
        if is_ed:
            editors = contribs
        else:
            authors = contribs

    source_type: SourceType = SourceType.OTHER
    title = ""
    container_title = ""
    volume = ""
    issue = ""
    pages = ""
    article_number = ""
    edition = ""
    publisher = ""
    publisher_place = ""
    institution = ""
    genre = ""
    report_number = ""
    archive = ""
    translators: tuple[Contributor, ...] = ()

    # Case A: Single-quoted title -> article, chapter, news, or preprint in repo
    quoted_title = _extract_single_quoted_title(after_date)
    if quoted_title is not None:
        title = quoted_title[0]
        rest = quoted_title[1].strip(" .,")

        chap_m = _CHAPTER_IN_RE.match(rest) if rest else None
        if chap_m is not None:
            source_type = SourceType.BOOK_CHAPTER
            editors = parse_natural_editors(chap_m.group(1))
            chap_body = chap_m.group(2).strip()
            p_m = _TRAILING_PAGES_RE.search(chap_body)
            if p_m is not None:
                pages = p_m.group(1).strip()
                chap_body = chap_body[: p_m.start()].strip(" .,")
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
                            replace(c, role="translator")
                            for c in parse_natural_editors(tr_m.group(1))
                        )
                    else:
                        pl, pb = _split_place_publisher(seg)
                        if pl:
                            publisher_place = pl
                            publisher = pb
                        elif pb and not publisher:
                            publisher = pb
        else:
            # Strip trailing pages, article number, volume(issue), or day-month
            working_rest = rest
            p_m = _TRAILING_PAGES_RE.search(working_rest)
            if p_m is not None:
                pages = p_m.group(1).strip()
                working_rest = working_rest[: p_m.start()].strip(" .,")

            art_m = _TRAILING_ARTICLE_RE.search(working_rest)
            if art_m is not None:
                article_number = art_m.group(1).strip()
                working_rest = working_rest[: art_m.start()].strip(" .,")

            vi_m = _TRAILING_VOL_ISSUE_RE.search(working_rest)
            if vi_m is not None:
                volume = vi_m.group(1).strip()
                issue = vi_m.group(2).strip()
                working_rest = working_rest[: vi_m.start()].strip(" .,")
            else:
                v_m = _TRAILING_VOL_ONLY_RE.search(working_rest)
                if v_m is not None:
                    volume = v_m.group(1).strip()
                    working_rest = working_rest[: v_m.start()].strip(" .,")
                else:
                    i_m = _TRAILING_ISSUE_ONLY_RE.search(working_rest)
                    if i_m is not None:
                        issue = i_m.group(1).strip()
                        working_rest = working_rest[: i_m.start()].strip(" .,")

            # Check trailing day-month (e.g. "The Guardian, 14 May" or "14 May")
            if "," in working_rest:
                left_c, right_c = working_rest.rsplit(",", 1)
                dm_m = _DAY_MONTH_UK_RE.fullmatch(right_c.strip())
                if dm_m is not None:
                    dy = int(dm_m.group(1))
                    mo = _MONTH_MAP.get(dm_m.group(2).casefold())
                    if mo is not None and 1 <= dy <= 31:
                        pub_date = replace(pub_date, month=mo, day=dy)
                        working_rest = left_c.strip(" .,")
            else:
                dm_m = _DAY_MONTH_UK_RE.fullmatch(working_rest.strip())
                if dm_m is not None:
                    dy = int(dm_m.group(1))
                    mo = _MONTH_MAP.get(dm_m.group(2).casefold())
                    if mo is not None and 1 <= dy <= 31:
                        pub_date = replace(pub_date, month=mo, day=dy)
                        working_rest = ""

            container_title = working_rest.strip(" .,")
            # Anonymous periodical: "The Economist (2023) 'Traffic trends', 14 May, p. 12."
            if (
                not container_title
                and len(authors) == 1
                and authors[0].is_organisation
                and (pub_date.month is not None or volume or issue or pages)
            ):
                container_title = authors[0].literal or authors[0].family
                authors = ()

            if is_preprint_tag or is_preprint_url_or_repo(url, container_title) or arxiv_id:
                source_type = SourceType.PREPRINT
                archive = container_title or ("arXiv" if arxiv_id else "")
                container_title = ""
            elif volume or issue or article_number or doi:
                source_type = SourceType.JOURNAL_ARTICLE
            elif pub_date.month is not None or (
                container_title
                and any(
                    cue in container_title.casefold()
                    for cue in (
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
                )
            ):
                source_type = SourceType.NEWS_ARTICLE
            elif container_title:
                source_type = SourceType.JOURNAL_ARTICLE
            elif url:
                source_type = SourceType.WEBPAGE
            else:
                source_type = SourceType.OTHER
    else:
        # Case B: Standalone title (Book, Report, Thesis, Webpage, Preprint)
        sents = split_reference_sentences(after_date)
        if not sents:
            return make_unparsed_reference(raw_line)

        # Detect anonymous title-first standalone books, e.g.
        # "Essays on ethics (2021). Cambridge: Cambridge University Press."
        first_seg = sents[0].strip()
        first_is_pub_meta = (
            _EDITION_RE.fullmatch(first_seg) is not None
            or _TRANSLATED_BY_RE.fullmatch(first_seg) is not None
            or (len(sents) == 1 and bool(_split_place_publisher(first_seg)[0]))
        )
        is_anon_title_first = (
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
        if is_anon_title_first:
            authors = ()
            editors = ()
            title = author_slot
            meta_sents = sents
        else:
            title = first_seg
            meta_sents = sents[1:]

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
            th_m = _THESIS_GENRE_RE.fullmatch(seg_clean)
            if th_m is not None:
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

        if source_type == SourceType.OTHER:
            if is_preprint_tag or is_preprint_url_or_repo(url, publisher) or arxiv_id:
                source_type = SourceType.PREPRINT
                if publisher and not archive:
                    archive = publisher
                    publisher = ""
            elif url and not doi and not publisher_place and not edition and not report_number:
                source_type = SourceType.WEBPAGE
                if publisher and not container_title:
                    container_title = publisher
                    publisher = ""
            elif publisher_place or publisher or edition:
                source_type = SourceType.BOOK
            elif accessed_date is not None:
                source_type = SourceType.WEBPAGE
            else:
                source_type = SourceType.BOOK

    if not title or (
        not authors and not editors and not container_title and not (publisher or publisher_place)
    ):
        return make_unparsed_reference(raw_line)

    card = SourceCard(
        source_id=f"R{index + 1}",
        source_type=source_type,
        authors=authors,
        editors=editors,
        translators=translators,
        has_et_al=has_et_al,
        published_date=pub_date,
        accessed_date=accessed_date,
        title=title,
        container_title=container_title,
        volume=volume,
        issue=issue,
        pages=pages,
        article_number=article_number,
        edition=edition,
        publisher=publisher,
        publisher_place=publisher_place,
        institution=institution,
        genre=genre,
        report_number=report_number,
        archive=archive,
        doi=doi,
        url=url,
        arxiv_id=arxiv_id,
    )
    card = tag_parsed_provenance(card)
    conf: Literal["high", "medium", "low"] = (
        "medium" if (warnings or source_type == SourceType.OTHER) else "high"
    )
    return ParseCandidate(
        raw_text=raw_line.strip(),
        kind="reference",
        confidence=conf,
        start=0,
        end=len(raw_line.strip()),
        card=card,
        warnings=tuple(warnings),
        extra={"year_suffix": year_suffix, "year_norm": year_norm},
    )


def parse_references(text_or_lines: str | Sequence[str]) -> tuple[ParseCandidate, ...]:
    """Parse UK Cite Them Right Harvard reference entries into ``ParseCandidate`` records."""
    lines = normalize_reference_lines(text_or_lines)
    return tuple(_parse_single_harvard_reference(line, idx) for idx, line in enumerate(lines))
