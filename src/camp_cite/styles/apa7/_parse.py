"""APA 7th Edition citation and reference-list parsers.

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
from camp_cite.styles._parse_common import (
    _REF_DATE_PAREN_RE,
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
# Linear-time APA 7th Reference Patterns
# ---------------------------------------------------------------------------

_ORIGINAL_WORK_RE: Final[re.Pattern[str]] = re.compile(
    r"\(\s*+Original\s++work\s++published\s++(?:(ca\.)\s++)?(\d{4})\s*+\)\.?$",
    re.IGNORECASE,
)
_RETRIEVED_FROM_RE: Final[re.Pattern[str]] = re.compile(
    r"\bRetrieved\s++([A-Za-z]{3,10}\.?\s++\d{1,2},\s*+\d{4}|\d{1,2}\s++[A-Za-z]{3,10}\.?\s++\d{4}|[A-Za-z]{3,10}\.?\s++\d{4}|\d{4}-\d{2}-\d{2}),\s*+from\s++(https?://[^\s<>()\"']{4,300})\.?$",
    re.IGNORECASE,
)
_ADVANCE_ONLINE_RE: Final[re.Pattern[str]] = re.compile(
    r"\bAdvance\s++online\s++publication\.?",
    re.IGNORECASE,
)
_THESIS_BRACKET_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*+\[([^\[\]]{4,120})\]\s*+$",
)
_PUB_NO_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*+\(\s*+Publication\s++No\.\s*+([^()]{1,40})\s*+\)\s*+$",
    re.IGNORECASE,
)
_TRAILING_PAREN_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*+\(([^()]{2,120})\)\s*+$",
)
_REPORT_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"^(Report|Technical\s++Report|Working\s++Paper|Policy\s++Paper|Policy\s++Brief|Brief|Publication|Issue)\s++(?:No\.\s*+)?([A-Za-z0-9./-]{1,32})$",
    re.IGNORECASE,
)
_EDITION_APA_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,3}(?:st|nd|rd|th)|revised|rev\.)\s++(?:ed\.?|edn\.?|edition)$",
    re.IGNORECASE,
)
_VOL_APA_RE: Final[re.Pattern[str]] = re.compile(r"^Vol\.\s*+([A-Za-z0-9-]{1,16})$", re.IGNORECASE)
_PAGES_APA_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"^pp?\.\s*+([A-Za-z]?\d{1,5}(?:\s*+[-\u2013\u2014]\s*+[A-Za-z]?\d{1,5})?)$",
    re.IGNORECASE,
)
_CHAPTER_IN_APA_RE: Final[re.Pattern[str]] = re.compile(
    r"^In\s++(?:([^()]{2,140})\(\s*+Eds?\.?\s*+\),\s*+)?(.+)$",
)
_JOURNAL_FULL_RE: Final[re.Pattern[str]] = re.compile(
    r"^([^,]{2,140}),\s*+(\d{1,5})(?:\(\s*+([^()]{1,24})\s*+\))?(?:,\s*+(?:Article\s++([A-Za-z0-9.-]{1,32})|([A-Za-z]?\d{1,5}(?:\s*+[-\u2013\u2014]\s*+[A-Za-z]?\d{1,5})?)))?$",
    re.IGNORECASE,
)
_NEWS_PAGES_RE: Final[re.Pattern[str]] = re.compile(
    r"^([^,]{2,120}),\s*+([A-Za-z]?\d{1,5}(?:\s*+[-\u2013\u2014]\s*+[A-Za-z]?\d{1,5})?)$",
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
    "tribune",
    "chronicle",
    "independent",
    "magazine",
)


def parse_citations(text: str) -> tuple[ParseCandidate, ...]:
    """Parse APA 7th Edition parenthetical and narrative in-text citations."""
    return parse_author_date_citations(text, style_id="apa7")


def _parse_single_apa_reference(raw_line: str, index: int) -> ParseCandidate:
    line = " ".join(raw_line.strip().split())
    if not line or len(line) < 10 or has_placeholder_brackets(line):
        return make_unparsed_reference(raw_line)

    date_m = _REF_DATE_PAREN_RE.search(line)
    if date_m is None:
        return make_unparsed_reference(raw_line)

    author_slot = line[: date_m.start()].strip()
    after_date = line[date_m.end() :].lstrip(". ").strip()
    if not after_date:
        return make_unparsed_reference(raw_line)

    pub_date, year_suffix, year_norm = parse_date_paren_content(
        date_m.group(1),
        date_m.group(2) or "",
    )

    warnings: list[str] = []
    original_date: PartialDate | None = None
    orig_m = _ORIGINAL_WORK_RE.search(after_date)
    if orig_m is not None:
        original_date = PartialDate(
            year=int(orig_m.group(2)),
            circa=bool(orig_m.group(1)),
            status="published",
        )
        after_date = after_date[: orig_m.start()].strip()

    accessed_date: PartialDate | None = None
    is_dynamic_web = False
    doi = ""
    url = ""
    arxiv_id = ""

    ret_m = _RETRIEVED_FROM_RE.search(after_date)
    if ret_m is not None:
        accessed_date = parse_accessed_date(ret_m.group(1))
        is_dynamic_web = True
        d_r, u_r, ax_r = extract_doi_or_url(ret_m.group(2))
        doi = d_r
        url = u_r
        arxiv_id = ax_r
        after_date = after_date[: ret_m.start()].strip(" .")
    else:
        after_date, doi, url, arxiv_id, _notes = strip_doi_and_urls_common(after_date)

    if _ADVANCE_ONLINE_RE.search(after_date):
        pub_date = replace(pub_date, status="advance_online")
        after_date = _ADVANCE_ONLINE_RE.sub("", after_date).strip(" .")

    authors: tuple[Contributor, ...] = ()
    editors: tuple[Contributor, ...] = ()
    has_et_al = False
    if author_slot:
        contribs, is_ed, has_et_al, a_warns = parse_reference_author_slot(author_slot)
        warnings.extend(a_warns)
        if is_ed:
            editors = contribs
        else:
            authors = contribs

    sents = split_reference_sentences(after_date)
    if not sents:
        return make_unparsed_reference(raw_line)

    title_seg = sents[0].strip()
    rest_sents = [s.strip() for s in sents[1:] if s.strip()]

    source_type: SourceType = SourceType.OTHER
    title = title_seg
    container_title = ""
    volume = ""
    issue = ""
    pages = ""
    article_number = ""
    edition = ""
    publisher = ""
    institution = ""
    genre = ""
    report_number = ""
    archive = ""
    translators: tuple[Contributor, ...] = ()

    # 1. Check thesis bracket on title: [Unpublished doctoral dissertation] or [Doctoral dissertation, Univ]
    br_m = _THESIS_BRACKET_RE.search(title)
    if br_m is not None:
        br_inner = br_m.group(1).strip()
        low_br = br_inner.casefold()
        if "dissertation" in low_br or "thesis" in low_br:
            source_type = SourceType.THESIS
            title = title[: br_m.start()].strip()
            if "," in br_inner:
                g_part, inst_part = br_inner.split(",", 1)
                genre = g_part.strip()
                institution = inst_part.strip()
            else:
                genre = br_inner
            pub_no_m = _PUB_NO_PAREN_RE.search(title)
            if pub_no_m is not None:
                report_number = pub_no_m.group(1).strip()
                title = title[: pub_no_m.start()].strip()
            if rest_sents:
                if institution:
                    archive = rest_sents[0]
                else:
                    institution = rest_sents[0]
        elif low_br == "preprint":
            source_type = SourceType.PREPRINT
            title = title[: br_m.start()].strip()

    # 2. Check trailing parenthetical on title (report number, edition, volume, translators)
    if source_type != SourceType.THESIS:
        tp_m = _TRAILING_PAREN_RE.search(title)
        if tp_m is not None:
            inner_p = tp_m.group(1).strip()
            rep_m = _REPORT_ID_RE.fullmatch(inner_p)
            if rep_m is not None:
                genre = rep_m.group(1).strip()
                report_number = rep_m.group(2).strip()
                source_type = SourceType.REPORT
                title = title[: tp_m.start()].strip()
            else:
                # Could be "(2nd ed.)", "(T. Trans, Trans.; 2nd ed., Vol. 2)", etc.
                matched_meta = False
                for grp in inner_p.split(";"):
                    g = grp.strip()
                    if g.endswith(", Trans."):
                        tr_raw = g[: -len(", Trans.")].strip()
                        translators = tuple(
                            replace(c, role="translator") for c in parse_natural_editors(tr_raw)
                        )
                        matched_meta = True
                        continue
                    for piece in [p.strip() for p in g.split(",") if p.strip()]:
                        ed_m = _EDITION_APA_RE.fullmatch(piece)
                        vol_m = _VOL_APA_RE.fullmatch(piece)
                        if ed_m is not None:
                            edition = ed_m.group(1)
                            matched_meta = True
                        elif vol_m is not None:
                            volume = vol_m.group(1)
                            matched_meta = True
                if matched_meta:
                    title = title[: tp_m.start()].strip()

    # 3. Inspect remaining sentences for container / publisher / archive
    if source_type != SourceType.THESIS:
        first_rest = rest_sents[0] if rest_sents else ""
        tail_after_first = rest_sents[1:] if len(rest_sents) > 1 else []

        chap_m = _CHAPTER_IN_APA_RE.match(first_rest) if first_rest else None
        if chap_m is not None and (chap_m.group(1) or "(" in chap_m.group(2)):
            source_type = SourceType.BOOK_CHAPTER
            if chap_m.group(1):
                editors = parse_natural_editors(chap_m.group(1))
            book_chunk = chap_m.group(2).strip()
            bp_m = _TRAILING_PAREN_RE.search(book_chunk)
            if bp_m is not None:
                book_chunk = book_chunk[: bp_m.start()].strip()
                for part in [p.strip() for p in bp_m.group(1).split(",") if p.strip()]:
                    ed_m = _EDITION_APA_RE.fullmatch(part)
                    vol_m = _VOL_APA_RE.fullmatch(part)
                    pg_m = _PAGES_APA_TOKEN_RE.fullmatch(part)
                    if ed_m is not None:
                        edition = ed_m.group(1)
                    elif vol_m is not None:
                        volume = vol_m.group(1)
                    elif pg_m is not None:
                        pages = pg_m.group(1).replace("\u2013", "-").strip()
            container_title = book_chunk
            if tail_after_first:
                publisher = tail_after_first[0]

        elif first_rest and (j_m := _JOURNAL_FULL_RE.fullmatch(first_rest)) is not None:
            source_type = SourceType.JOURNAL_ARTICLE
            container_title = j_m.group(1).strip()
            volume = j_m.group(2).strip()
            issue = (j_m.group(3) or "").strip()
            article_number = (j_m.group(4) or "").strip()
            raw_pg = (j_m.group(5) or "").strip()
            pages = raw_pg.replace("\u2013", "-") if raw_pg else ""

        elif pub_date.status == "advance_online" and first_rest:
            source_type = SourceType.JOURNAL_ARTICLE
            container_title = first_rest

        elif source_type == SourceType.REPORT:
            if first_rest:
                publisher = first_rest

        elif (
            source_type == SourceType.PREPRINT
            or is_preprint_url_or_repo(url, first_rest)
            or arxiv_id
        ):
            source_type = SourceType.PREPRINT
            archive = first_rest or ("arXiv" if arxiv_id else "")

        elif pub_date.month is not None and first_rest:
            np_m = _NEWS_PAGES_RE.fullmatch(first_rest)
            if np_m is not None:
                source_type = SourceType.NEWS_ARTICLE
                container_title = np_m.group(1).strip()
                pages = np_m.group(2).replace("\u2013", "-").strip()
            elif any(cue in first_rest.casefold() for cue in _NEWS_CUES):
                source_type = SourceType.NEWS_ARTICLE
                container_title = first_rest
            elif url and not doi:
                source_type = SourceType.WEBPAGE
                container_title = first_rest
            else:
                source_type = SourceType.NEWS_ARTICLE
                container_title = first_rest

        elif url and not doi and not edition and not report_number:
            source_type = SourceType.WEBPAGE
            if first_rest:
                container_title = first_rest

        elif first_rest:
            source_type = SourceType.BOOK
            publisher = first_rest

        elif doi:
            source_type = SourceType.BOOK if edition else SourceType.JOURNAL_ARTICLE

        else:
            source_type = SourceType.BOOK

    if not title or (not authors and not editors):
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
        original_date=original_date,
        is_dynamic_web=is_dynamic_web,
        title=title,
        container_title=container_title,
        volume=volume,
        issue=issue,
        pages=pages,
        article_number=article_number,
        edition=edition,
        publisher=publisher,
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
    """Parse APA 7th Edition reference entries into ``ParseCandidate`` records."""
    lines = normalize_reference_lines(text_or_lines)
    return tuple(_parse_single_apa_reference(line, idx) for idx, line in enumerate(lines))
