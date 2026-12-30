"""Copyright/verso-page metadata extraction for bounded 3-page PDF previews."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Final

from camp_cite.identifiers import normalize_arxiv_id, normalize_isbn, normalize_pmid
from camp_cite.names import is_organisation_name, split_natural_person_parts
from essay_writer.citations.pdf_preview_sanitize import (
    EDITION_CORE,
    EDITION_STANDALONE_RE,
    IN_CHAPTER_RE,
    MAX_AUTHOR_CHARS,
    MAX_META_CHARS,
    MAX_SHORT_CHARS,
    MAX_YEAR_CHARS,
    PREVIEW_MAX_PAGES,
    PROSE_VERBS,
    apply_verso_metadata,
    guess_source_type,
    sanitize_preview_text,
)

__all__ = [
    "apply_verso_metadata",
    "extract_verso_metadata",
    "guess_source_type",
]

_MAX_VERSO_CHARS: Final[int] = 12_000
_MAX_VERSO_LINES: Final[int] = 80
_YEAR_PAT: Final[str] = r"1[6-9]\d{2}|20\d{2}"

_BODY_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:\d+\.?\s+)?(?:abstract|introduction|background|methods|methodology|results|"
    r"discussion|conclusion|references|bibliography|acknowledg(?:e)?ments)\s*:?$",
    re.IGNORECASE,
)
_REF_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:\d+\.?\s+)?(?:references|bibliography|works\s+cited)\s*:?$",
    re.IGNORECASE,
)
_VERSO_PAGE_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\bcopyright\b|©|\(c\)|\bisbn\b|\bpublished\s+by\b|\bfirst\s+published\b|"
    r"\bcatalog(?:u)?ing-in-publication\b|\ball\s+rights\s+reserved\b|\bimprint\s+of\b)",
    re.IGNORECASE,
)
_ISBN_LABELED_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[;|•·(,]\s*+)e?isbn(?:[-\s]?(?:10|13))?(?:\s*+\([A-Za-z.\s]{1,20}\))?"
    r"\s*+[:#]?\s*+([0-9][0-9\-\s\u2010\u2011\u2013]{8,20}[0-9Xx])(?=$|[\s,;.)\]|•·])",
    re.IGNORECASE,
)
_ARXIV_LABELED_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:arxiv\s*+:\s*+|https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/)([A-Za-z0-9.\-/]{5,40})",
    re.IGNORECASE,
)
_PMID_LABELED_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:pmid|pubmed\s++id)\s*+[:#]?\s*+(\d{1,12})\b"
    r"|\bhttps?://(?:www\.)?pubmed\.ncbi\.nlm\.nih\.gov/(\d{1,12})/?",
    re.IGNORECASE,
)
_EDITION_IN_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:^|[(\[,;|•·]\s*)(?P<ed>{EDITION_CORE})(?=$|[\s,.;)\]|•·])",
    re.IGNORECASE,
)
_PUBLISHED_BY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:first\s+)?published(?P<mid>[^\n]{0,80})\bby\s+(?P<pub>[^\n]{2,120})$",
    re.IGNORECASE,
)
_PUBLISHED_IN_PLACE_RE: Final[re.Pattern[str]] = re.compile(
    r"\bin\s+(?:the\s+)?(?P<place>[A-Z][A-Za-z'’.\-\s]{1,40}?)(?=\s+(?:1[6-9]\d{2}|20\d{2})\b|\s*$)"
)
_LABEL_PUBLISHER_RE: Final[re.Pattern[str]] = re.compile(
    r"^publisher\s*:\s*(?P<pub>[^\n]{2,120})$", re.IGNORECASE
)
_LABEL_PLACE_RE: Final[re.Pattern[str]] = re.compile(
    r"^place(?:\s+of\s+publication)?\s*:\s*(?P<place>[^\n]{2,80})$", re.IGNORECASE
)
_COPYRIGHT_PUB_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:^|[;|•·]\s*+)(?:copyright\s*+(?:©|\(c\))?|©|\(c\))\s*+"
    rf"(?:(?P<y1>{_YEAR_PAT})(?:\s*+[-–]\s*+(?:{_YEAR_PAT}))?\s*+)?"
    rf"(?:by\s++)?(?P<holder>[^\n]{{2,120}})",
    re.IGNORECASE,
)
_TRAILING_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:,\s*|\s+)c?\[?(?P<year>{_YEAR_PAT})\]?\.?$"
)
_STANDALONE_YEAR_RE: Final[re.Pattern[str]] = re.compile(rf"\b(?P<year>{_YEAR_PAT})\b")
_EXACT_YEAR_LINE_RE: Final[re.Pattern[str]] = re.compile(rf"^(?P<year>{_YEAR_PAT})$")
_CHAPTER_PAREN_PAGES_RE: Final[re.Pattern[str]] = re.compile(
    r"\s*\(\s*(?:(?P<ed>[^()]{3,30}),\s*)?(?:pp?\.\s*(?P<pages>\d{1,5}(?:\s*[-–]\s*\d{1,5})?))\s*\)"
    r"(?P<tail>.*)$",
    re.IGNORECASE,
)
_CHAPTER_COMMA_PAGES_RE: Final[re.Pattern[str]] = re.compile(
    r",\s*pp?\.\s*(?P<pages>\d{1,5}(?:\s*[-–]\s*\d{1,5})?)(?P<tail>.*)$",
    re.IGNORECASE,
)
_EDITED_BY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:Edited\s+by|Ed\.\s+by)\s+(?P<editors>[A-Z][^\n]{2,140})$"
)
_PUB_TAIL_CUT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\.\s+All\s+rights\s+reserved\b|,\s+an\s+imprint\s+of\b|,\s+a\s+division\s+of\b|"
    r"\.\s+Published\b|\.\s+Licensed\b|\.\s+Printed\b|\.\s+ISBN\b)",
    re.IGNORECASE,
)
_PLACE_SEG_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Z][A-Za-z'’.\-]+(?:\s+(?:[A-Z][A-Za-z'’.\-]+|of|de|la|del|sur|and)){0,3}"
    r"(?:,\s*[A-Z]{2,3})?$"
)

_PUBLISHER_STEMS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "academic addison-wesley ashgate blackwell bloomsbury books brill cengage chapman",
            "copernicus crc edition editions éditions elgar elsevier emerald francis group",
            "gruyter guilford hachette harpercollins house imprint inc kluwer littlefield llc",
            "llp ltd macmillan mcgraw-hill mdpi nature norton o'reilly palgrave pearson penguin",
            "pergamon pluto polity press publications publishers publishing routledge rowman",
            "sage scribe springer taylor thieme verlag verso wiley",
        )
    ).split()
)
_NON_PUBLISHER_HOLDERS: Final[frozenset[str]] = frozenset(
    {
        "all rights reserved",
        "author",
        "author(s)",
        "authors",
        "contributors",
        "creative commons",
        "editor",
        "editors",
        "open access",
        "the author",
        "the author(s)",
        "the authors",
        "the contributors",
        "the editors",
    }
)
_NON_PLACE_WORDS: Final[frozenset[str]] = frozenset(
    " ".join(
        (
            "abstract accepted accordance acknowledgements acknowledgments appendix arxiv",
            "association author authors available background box case cataloging cataloguing",
            "caution chapter chart citation classification collaboration conclusion conjunction",
            "contact copyright correspondence cover dewey disclaimer discussion doi edition editor",
            "editors email english example fall figure findings funding graph group implications",
            "index introduction isbn issn issue jacket keywords lc library licence license",
            "limitations map methods model note objective online order originality part permission",
            "permissions phase plate please pmid print printed published purpose received",
            "references reprinted response results section series source spring stage step study",
            "subject subjects subtitle summary summer table title to trial typeset url volume",
            "warning winter",
        )
    ).split()
)
_EDITION_PREV_STOP: Final[frozenset[str]] = frozenset(
    "a an any during each every for from her his in its of our some that the their this to with".split()
)
_EDITOR_PROSE_STOP: Final[frozenset[str]] = frozenset(
    "are clarity during for from hand into is length manuscript proofs style the to using was were with".split()
)


def _prepare_pages(pages: Sequence[str]) -> list[tuple[list[str], bool]]:
    prepared: list[tuple[list[str], bool]] = []
    for raw_page in pages[:PREVIEW_MAX_PAGES]:
        bounded = raw_page[:_MAX_VERSO_CHARS]
        lines = [
            clean
            for raw_line in bounded.splitlines()[:_MAX_VERSO_LINES]
            if (clean := sanitize_preview_text(raw_line, max_chars=240))
        ]
        prepared.append((lines, any(_VERSO_PAGE_CUE_RE.search(line) for line in lines)))
    return prepared


def _looks_like_publisher_name(candidate: str) -> bool:
    if not candidate or len(candidate) > 100:
        return False
    lowered = candidate.casefold()
    if lowered in _NON_PUBLISHER_HOLDERS:
        return False
    if any(tok in lowered for tok in ("http://", "https://", "www.", "@", "doi:")):
        return False
    words = [w for tok in candidate.split() if (w := tok.strip(".,;:()[]{}\"'").casefold())]
    if not words or len(words) > 10 or any(w in PROSE_VERBS for w in words):
        return False
    if any(w in _PUBLISHER_STEMS for w in words):
        return True
    return is_organisation_name(candidate) and split_natural_person_parts(candidate) is None


def _clean_publisher_candidate(raw: str, *, require_pub_cue: bool) -> tuple[str, str]:
    trimmed = _PUB_TAIL_CUT_RE.split(raw, maxsplit=1)[0].strip(" ;,.")
    year = ""
    if (year_match := _TRAILING_YEAR_RE.search(trimmed)) is not None:
        year = year_match.group("year")
        trimmed = trimmed[: year_match.start()].strip(" ;,.")
    cleaned = sanitize_preview_text(trimmed, max_chars=MAX_META_CHARS)
    if not cleaned or len(cleaned) > 100 or cleaned.casefold() in _NON_PUBLISHER_HOLDERS:
        return "", ""
    words = [tok.strip(".,'\"()").casefold() for tok in cleaned.split()]
    if len(words) > 10 or any(w in PROSE_VERBS for w in words):
        return "", ""
    if require_pub_cue and not _looks_like_publisher_name(cleaned):
        return "", ""
    return cleaned, year


def _clean_place_candidate(raw: str) -> str:
    if not raw or len(raw) > 80 or any(ch.isdigit() for ch in raw):
        return ""
    segments = [seg.strip() for seg in raw.split(";") if seg.strip()]
    if not segments or len(segments) > 3:
        return ""
    cleaned_segments: list[str] = []
    for seg in segments:
        if _PLACE_SEG_RE.fullmatch(seg) is None:
            return ""
        if any(tok.strip(",.").casefold() in _NON_PLACE_WORDS for tok in seg.split()):
            return ""
        cleaned_segments.append(sanitize_preview_text(seg, max_chars=80))
    return "; ".join(cleaned_segments)


def _extract_isbn(prepared: list[tuple[list[str], bool]]) -> str:
    isbn13 = ""
    isbn10 = ""
    for lines, _is_verso in prepared:
        for line in lines:
            if _REF_HEADING_RE.match(line):
                break
            for match in _ISBN_LABELED_RE.finditer(line):
                if match.start() > 0 and len(line) > 140:
                    continue
                valid = normalize_isbn(match.group(1))
                if len(valid) == 13 and not isbn13:
                    isbn13 = valid
                elif len(valid) == 10 and not isbn10:
                    isbn10 = valid
    return isbn13 or isbn10


def _extract_arxiv_and_pmid(prepared: list[tuple[list[str], bool]]) -> tuple[str, str]:
    arxiv_id = ""
    pmid = ""
    for lines, _is_verso in prepared:
        for line in lines:
            if _REF_HEADING_RE.match(line):
                break
            if not arxiv_id and (m_arxiv := _ARXIV_LABELED_RE.search(line)) is not None:
                arxiv_id = normalize_arxiv_id(m_arxiv.group(1).rstrip(".,;:)]>"))
            if not pmid and (m_pmid := _PMID_LABELED_RE.search(line)) is not None:
                pmid = normalize_pmid(m_pmid.group(1) or m_pmid.group(2) or "")
            if arxiv_id and pmid:
                return arxiv_id, pmid
    return arxiv_id, pmid


def _is_valid_edition_candidate(ed_text: str, before: str, after: str) -> bool:
    if ed_text.casefold().startswith(("1st", "first")) or after.lstrip().casefold().startswith(
        "of "
    ):
        return False
    prev_words = [w.strip(".,;:()").casefold() for w in before.split()]
    return not (prev_words and prev_words[-1] in _EDITION_PREV_STOP)


def _extract_edition(prepared: list[tuple[list[str], bool]]) -> str:
    for lines, is_verso in prepared:
        in_body = False
        for line in lines:
            if _BODY_HEADING_RE.match(line):
                in_body = True
                continue
            if in_body and not is_verso:
                continue
            if (standalone := EDITION_STANDALONE_RE.fullmatch(line)) is not None:
                ed = sanitize_preview_text(standalone.group("ed"), max_chars=MAX_SHORT_CHARS)
                if ed and _is_valid_edition_candidate(ed, "", ""):
                    return ed
            if len(line) > 100 or (match := _EDITION_IN_CLAUSE_RE.search(line)) is None:
                continue
            ed = sanitize_preview_text(match.group("ed"), max_chars=MAX_SHORT_CHARS)
            if ed and _is_valid_edition_candidate(ed, line[: match.start()], line[match.end() :]):
                return ed
    return ""


def _parse_published_by_line(line: str) -> tuple[str, str, str]:
    match = _PUBLISHED_BY_RE.match(line)
    if match is None:
        return "", "", ""
    pub, year = _clean_publisher_candidate(match.group("pub"), require_pub_cue=False)
    if not pub:
        return "", "", ""
    mid = match.group("mid")
    place = ""
    if (place_match := _PUBLISHED_IN_PLACE_RE.search(mid)) is not None:
        place = _clean_place_candidate(place_match.group("place").strip())
    if not year and (y_match := _STANDALONE_YEAR_RE.search(mid)) is not None:
        year = y_match.group("year")
    return pub, place, year


def _parse_imprint_colon_line(line: str) -> tuple[str, str, str]:
    if len(line) > 140 or line.count(":") != 1:
        return "", "", ""
    left, right = (part.strip() for part in line.split(":", 1))
    place = _clean_place_candidate(left)
    if not place:
        return "", "", ""
    pub, year = _clean_publisher_candidate(right, require_pub_cue=True)
    return (pub, place, year) if pub else ("", "", "")


def _parse_copyright_line(line: str) -> tuple[str, str]:
    match = _COPYRIGHT_PUB_RE.search(line)
    if match is None:
        return "", ""
    pub, tail_year = _clean_publisher_candidate(match.group("holder"), require_pub_cue=True)
    return pub, (match.group("y1") or tail_year)


def _extract_cover_standalone_year(prepared: list[tuple[list[str], bool]]) -> str:
    years: list[str] = []
    for lines, _is_verso in prepared[:2]:
        for line in lines[:15]:
            if _BODY_HEADING_RE.match(line):
                break
            if (match := _EXACT_YEAR_LINE_RE.fullmatch(line)) is not None:
                years.append(match.group("year"))
    unique = list(dict.fromkeys(years))
    return unique[0] if len(unique) == 1 else ""


def _extract_explicit_publisher_line(line: str) -> tuple[str, str, str]:
    if (lbl_pub := _LABEL_PUBLISHER_RE.match(line)) is not None:
        pub, year = _clean_publisher_candidate(lbl_pub.group("pub"), require_pub_cue=False)
        return pub, "", year
    return _parse_published_by_line(line)


def _extract_publisher_and_place(
    prepared: list[tuple[list[str], bool]],
) -> tuple[str, str, str]:
    t1_pub, t1_place, t1_year = "", "", ""
    t2_pub, t2_place, t2_year = "", "", ""
    t3_pub, t3_year = "", ""
    for lines, is_verso in prepared:
        in_body = False
        for line in lines:
            if _BODY_HEADING_RE.match(line):
                in_body = True
                continue
            if in_body and not is_verso:
                continue
            if not t1_pub:
                pub, place, year = _extract_explicit_publisher_line(line)
                if pub:
                    t1_pub, t1_year = pub, year
                    if place and not t1_place:
                        t1_place = place
            if not t1_place and (lbl_place := _LABEL_PLACE_RE.match(line)) is not None:
                t1_place = _clean_place_candidate(lbl_place.group("place"))
            if not t2_pub:
                t2_pub, t2_place, t2_year = _parse_imprint_colon_line(line)
            if not t3_pub:
                t3_pub, t3_year = _parse_copyright_line(line)
    year = t1_year or t2_year or t3_year or _extract_cover_standalone_year(prepared)
    return (t1_pub or t2_pub or t3_pub), (t2_place or t1_place), year


def _split_editor_names(raw: str) -> list[str]:
    text = sanitize_preview_text(raw, max_chars=MAX_META_CHARS).strip(" ,.;:")
    if not text:
        return []
    chunks = re.split(r"\s*(?:;|,\s*(?:and|&)|(?:\s+and\s+|\s*&\s*))\s*", text)
    editors: list[str] = []
    for chunk in chunks:
        cleaned = sanitize_preview_text(chunk.strip(" ,.;:"), max_chars=MAX_AUTHOR_CHARS)
        words = cleaned.split()
        if not cleaned or not cleaned[0].isupper() or len(words) > 6:
            continue
        if any(w.strip(".,").casefold() in _EDITOR_PROSE_STOP for w in words):
            continue
        editors.append(cleaned)
    return editors[:20]


def _parse_chapter_line(line: str) -> tuple[list[str], str, str, str]:
    chap = IN_CHAPTER_RE.search(line)
    if chap is None:
        return [], "", "", ""
    parsed_eds = _split_editor_names(chap.group("editors"))
    book_raw = chap.group("book").strip()
    pages = ""
    edition = ""
    if (pg_match := _CHAPTER_PAREN_PAGES_RE.search(book_raw)) is not None:
        pages = sanitize_preview_text(pg_match.group("pages"), max_chars=MAX_SHORT_CHARS)
        if pg_match.group("ed"):
            ed_cand = sanitize_preview_text(pg_match.group("ed"), max_chars=MAX_SHORT_CHARS)
            if EDITION_STANDALONE_RE.fullmatch(ed_cand):
                edition = ed_cand
        book_raw = book_raw[: pg_match.start()].strip()
    elif (cm_match := _CHAPTER_COMMA_PAGES_RE.search(book_raw)) is not None:
        pages = sanitize_preview_text(cm_match.group("pages"), max_chars=MAX_SHORT_CHARS)
        book_raw = book_raw[: cm_match.start()].strip()
    book_title = sanitize_preview_text(book_raw.rstrip(".,;:"), max_chars=MAX_META_CHARS)
    if not parsed_eds or len(book_title) < 3:
        return [], "", "", ""
    return parsed_eds, book_title, pages, edition


def _extract_chapter_and_editors(
    prepared: list[tuple[list[str], bool]],
) -> tuple[list[str], str, str, str, bool]:
    editors: list[str] = []
    container_title = ""
    pages = ""
    edition = ""
    is_book_chapter = False
    for lines, is_verso in prepared:
        in_body = False
        for line in lines:
            if _BODY_HEADING_RE.match(line):
                in_body = True
                continue
            if in_body and not is_verso:
                continue
            if not is_book_chapter:
                eds, book_title, ch_pages, ch_ed = _parse_chapter_line(line)
                if eds:
                    editors, container_title, pages, edition = eds, book_title, ch_pages, ch_ed
                    is_book_chapter = True
                    continue
            if not editors and (ed_by := _EDITED_BY_RE.match(line)) is not None:
                if parsed := _split_editor_names(ed_by.group("editors")):
                    editors = parsed
    return editors, container_title, pages, edition, is_book_chapter


def extract_verso_metadata(pages: Sequence[str]) -> dict[str, Any]:
    """Extract validated copyright/verso metadata from at most the first 3 PDF page strings."""
    prepared = _prepare_pages(pages)
    isbn = _extract_isbn(prepared)
    arxiv_id, pmid = _extract_arxiv_and_pmid(prepared)
    edition = _extract_edition(prepared)
    publisher, publisher_place, verso_year = _extract_publisher_and_place(prepared)
    editors, container_title, chapter_pages, chapter_ed, is_book_chapter = (
        _extract_chapter_and_editors(prepared)
    )
    return {
        "isbn": isbn,
        "arxiv_id": arxiv_id,
        "pmid": pmid,
        "publisher": publisher,
        "publisher_place": publisher_place,
        "edition": edition or chapter_ed,
        "editors": editors,
        "container_title": container_title,
        "pages": chapter_pages,
        "year": sanitize_preview_text(verso_year, max_chars=MAX_YEAR_CHARS),
        "is_book_chapter": is_book_chapter,
    }
