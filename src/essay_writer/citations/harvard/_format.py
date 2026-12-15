"""Reference-line formatting, document data types, and bibliographic field normalization."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from essay_writer.citations.harvard._authors import (
    clean_str,
    clean_text,
    format_harvard_author,
    format_natural_initials_list,
    is_anonymous_periodical,
    structured_author_text,
)
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.research.sources import canonical_doi, split_trailing_editor_paren

_ROMAN_LOWER = (
    r"(?:m{1,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
    r"|(?:cm|cd|dc{0,3}|c{1,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
    r"|(?:xc|xl|lx{0,3}|x{1,3})(?:ix|iv|v?i{0,3})"
    r"|(?:ix|iv|vi{0,3}|i{1,3}))"
)
_ROMAN_UPPER = _ROMAN_LOWER.upper()
ROMAN_PAGE_PATTERN = rf"(?:{_ROMAN_LOWER}|{_ROMAN_UPPER})"
_PAGE_RANGE = re.compile(
    rf"^(?:[A-Za-z]?\d+\s*[-–—]\s*[A-Za-z]?\d+|{ROMAN_PAGE_PATTERN}\s*[-–—]\s*{ROMAN_PAGE_PATTERN})$"
)
_ARTICLE_ID = re.compile(r"^(?:[A-Za-z]\d{2,8}|\d{5,8})$")
_ORDINAL_EDITION = re.compile(
    r"^(\d+)(st|nd|rd|th)(?:\s*(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE,
)
_NUMERIC_EDITION = re.compile(
    r"^(\d{1,4})(?:\s*(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE,
)
_CHAPTER_CONTAINER = re.compile(
    r"^(in\s++[^\s()][^()]*+\(\s*+eds?\.?\s*+\)\s++)(.+)$",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ET_AL_RUN = re.compile(r"\bet\s+al\.")
_JOURNAL_TYPES = frozenset({"article-journal", "journal-article", "journal"})
_NEWS_WEB_TYPES = frozenset(
    {
        "article-newspaper",
        "newspaper",
        "article-magazine",
        "magazine",
        "webpage",
        "website",
        "post-weblog",
        "post",
        "blog",
    }
)
_CHAPTER_TYPES = frozenset({"chapter", "book-chapter", "incollection"})
_PREPRINT_TYPES = frozenset({"preprint", "manuscript"})
_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


class TextRun(NamedTuple):
    """One plain or italic text run in a formatted Harvard reference line."""

    text: str
    italic: bool = False


@dataclass(frozen=True)
class StyledLine:
    """A formatted Harvard reference line paired with its exact italic/roman runs."""

    text: str
    runs: tuple[TextRun, ...]


@dataclass(frozen=True)
class ReferenceEntry:
    """One sorted, disambiguated reference-list entry produced by HarvardCatalog."""

    source_id: str
    year_display: str
    text: str
    runs: tuple[TextRun, ...]


@dataclass(frozen=True)
class ReferenceParagraph:
    """One paragraph in the References section with its plain text and styled runs."""

    text: str
    runs: tuple[TextRun, ...] = ()


@dataclass(frozen=True)
class ReferenceDocument:
    """In-memory representation of a document's body citations and reference paragraphs."""

    body_paragraphs: tuple[str, ...] = ()
    reference_paragraphs: tuple[ReferenceParagraph, ...] = ()
    field_keys: frozenset[str] = frozenset()
    marker_keys: frozenset[str] = frozenset()

    @classmethod
    def from_entries(
        cls,
        entries: Sequence[ReferenceEntry | StyledLine],
        *,
        body_paragraphs: Sequence[str] = (),
        field_keys: Sequence[str] = (),
        marker_keys: Sequence[str] = (),
    ) -> ReferenceDocument:
        """Build an in-memory ReferenceDocument directly from rendered entries or styled lines."""
        bodies = tuple(p for p in body_paragraphs if isinstance(p, str) and p.strip())
        markers: set[str] = {
            k.strip().casefold() for k in marker_keys if isinstance(k, str) and k.strip()
        }
        for para in bodies:
            for short_id in marker_ids(para):
                markers.add(short_id.casefold())
        fields: set[str] = set()
        for raw in field_keys:
            if not isinstance(raw, str) or not raw.strip():
                continue
            cleaned = raw.strip()
            fields.add(cleaned.casefold())
            doi = canonical_doi(cleaned).rstrip(".,;)")
            if doi:
                fields.add(doi)
                fields.add(f"doi:{doi}")
        ref_paras = tuple(
            ReferenceParagraph(text=entry.text, runs=entry.runs)
            for entry in entries
            if entry.text.strip()
        )
        return cls(
            body_paragraphs=bodies,
            reference_paragraphs=ref_paras,
            field_keys=frozenset(fields),
            marker_keys=frozenset(markers),
        )


def page_value_kind(value: str) -> str:
    """Classify a page field: ``range``, ``article``, or ``page``.

    A hyphenated span is a page range. A value that cannot be a lone
    printed page line is an article id. A 1-4 digit value is a page.
    """
    text = value.strip()
    if _PAGE_RANGE.fullmatch(text):
        return "range"
    if _ARTICLE_ID.fullmatch(text):
        return "article"
    return "page"


def page_label(value: object) -> str | None:
    """A stored page value without a p. or pp. label of its own."""
    text = clean_text(value)
    if text is None:
        return None
    return re.sub(r"^pp?\.\s*", "", text, flags=re.IGNORECASE) or None


def page_prefix(value: str) -> str:
    """One page takes p.; a range or a list of pages takes pp."""
    if _PAGE_RANGE.fullmatch(value) or "," in value:
        return "pp."
    return "p."


def article_label(value: object) -> str | None:
    """An article number without a label of its own."""
    text = clean_text(value)
    if text is None:
        return None
    stripped = re.sub(
        r"^article\s*(?:number|no\.?)?\s*[:.]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    return stripped or text


def _ordinal_suffix(number: int) -> str:
    if 11 <= (number % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def edition_label(value: object) -> str | None:
    """A bare ordinal or numeric edition reads as the referencing guide's 2nd edn."""
    text = clean_text(value)
    if text is None:
        return None
    ordinal = _ORDINAL_EDITION.fullmatch(text)
    if ordinal is not None:
        return f"{ordinal.group(1)}{ordinal.group(2).lower()} edn."
    numeric = _NUMERIC_EDITION.fullmatch(text)
    if numeric is not None:
        num = int(numeric.group(1))
        if num >= 1:
            return f"{num}{_ordinal_suffix(num)} edn."
    return text


def volume_label(value: object) -> str | None:
    """A stored volume without a vol. label of its own."""
    text = clean_text(value)
    if text is None:
        return None
    stripped = re.sub(r"^vol(?:ume)?\.?\s*", "", text, flags=re.IGNORECASE).strip()
    return stripped or text


def issue_label(value: object) -> str | None:
    """A stored issue without its own parentheses or no. label."""
    text = clean_text(value)
    if text is None:
        return None
    stripped = re.sub(r"^(?:no\.?|issue)\s*", "", text, flags=re.IGNORECASE).strip()
    if stripped.startswith("(") and stripped.endswith(")"):
        stripped = stripped[1:-1].strip()
    return stripped or text


def doi_label(value: object) -> str | None:
    """A stored DOI without a resolver address or a doi: label of its own."""
    text = clean_text(value)
    if text is None:
        return None
    raw = text
    while raw:
        updated = (
            re.sub(
                r"^(?:https?://(?:dx\.)?doi\.org/|doi\.org/|doi:\s*)",
                "",
                raw,
                flags=re.IGNORECASE,
            )
            .strip()
            .rstrip(".")
        )
        if updated == raw:
            break
        raw = updated
    return raw or text


def split_chapter_container(container: str) -> tuple[str, str]:
    """Split an inline ``in Editor (ed.) Book title`` container into ``(prefix, title)``."""
    match = _CHAPTER_CONTAINER.fullmatch(container.strip())
    if match is None:
        return ("", container)
    return (match.group(1), match.group(2).strip())


def _has_journal_cue(container: str) -> bool:
    folded = container.casefold()
    if "wall street journal" in folded:
        return False
    return any(
        cue in folded
        for cue in ("journal", "proceedings of", "transactions of", "annals of", "quarterly")
    )


def needs_accessed_date(
    source: Mapping[str, Any],
    *,
    container: str | None,
    volume: str | None,
    issue: str | None,
    article_number: str | None,
    doi: str | None,
    url: str | None,
) -> bool:
    """True when Cite Them Right Harvard prints ``(Accessed: ...)`` for this online source."""
    if not url or doi:
        return False
    if not container:
        return True
    src_type = clean_str(source.get("type")).casefold()
    if src_type in _JOURNAL_TYPES:
        return False
    if src_type in _NEWS_WEB_TYPES:
        return True
    if volume or issue or article_number:
        return False
    _prefix, title_part = split_chapter_container(container)
    if _has_journal_cue(title_part):
        return False
    return bool(clean_text(source.get("accessed")))


def italicize_et_al_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    """Split roman runs containing ``et al.`` so ``et al.`` renders in italics."""
    out: list[TextRun] = []
    for run in runs:
        if not run.text:
            continue
        if run.italic or "et " not in run.text:
            out.append(run)
            continue
        pos = 0
        for match in _ET_AL_RUN.finditer(run.text):
            if match.start() > pos:
                out.append(TextRun(run.text[pos : match.start()], False))
            out.append(TextRun(match.group(0), True))
            pos = match.end()
        if pos < len(run.text):
            out.append(TextRun(run.text[pos:], False))
    return tuple(out)


def _editor_prefix(source: Mapping[str, Any], style: Mapping[str, Any] | None) -> str:
    raw = source.get("editor") if source.get("editor") is not None else source.get("editors")
    if raw is None or raw == "":
        return ""
    if isinstance(raw, str):
        text = re.sub(r"^in\s+", "", raw.strip(), flags=re.IGNORECASE).strip()
        if not text:
            return ""
        core, ed_suffix = split_trailing_editor_paren(text)
        if ed_suffix:
            formatted, _count = format_natural_initials_list(core, style)
            return f"in {formatted or core}{ed_suffix} "
        formatted, count = format_natural_initials_list(text, style)
        if not formatted:
            return ""
        label = "(eds)" if count > 1 else "(ed.)"
        return f"in {formatted} {label} "
    if isinstance(raw, (list, tuple)):
        formatted, count = format_natural_initials_list(raw, style)
        if not formatted:
            return ""
        label = "(eds)" if count > 1 else "(ed.)"
        return f"in {formatted} {label} "
    return ""


def _translator_note(source: Mapping[str, Any], style: Mapping[str, Any] | None) -> str:
    raw = (
        source.get("translator")
        if source.get("translator") is not None
        else source.get("translators")
    )
    if raw is None or raw == "":
        return ""
    if isinstance(raw, str):
        text = re.sub(r"^translated\s+by\s+", "", raw.strip(), flags=re.IGNORECASE).strip()
        if not text:
            return ""
        formatted, _count = format_natural_initials_list(text, style)
        return f"Translated by {formatted}" if formatted else ""
    if isinstance(raw, (list, tuple)):
        formatted, _count = format_natural_initials_list(raw, style)
        return f"Translated by {formatted}" if formatted else ""
    return ""


def _published_day_month(source: Mapping[str, Any], year: str | None) -> str:
    raw = clean_text(source.get("published_date")) or clean_text(source.get("date"))
    if not raw:
        return ""
    if year and raw == year:
        return ""
    iso = _ISO_DATE.fullmatch(raw)
    if iso is not None:
        iso_year, month_s, day_s = iso.group(1), iso.group(2), iso.group(3)
        month_num = int(month_s)
        day_num = int(day_s)
        if 1 <= month_num <= 12 and 1 <= day_num <= 31:
            day_month = f"{day_num} {_MONTH_NAMES[month_num - 1]}"
            if year and year.startswith(iso_year):
                return day_month
            return f"{day_month} {iso_year}"
    if year:
        base_year = year[:4] if len(year) >= 4 and year[:4].isdigit() else year
        if raw.endswith(f" {base_year}"):
            trimmed = raw[: -(len(base_year) + 1)].rstrip(", ")
            if trimmed:
                return trimmed
    return raw


def _ends_terminal(parts: Sequence[tuple[str, bool]]) -> bool:
    for piece, _italic in reversed(parts):
        stripped = piece.rstrip()
        if stripped:
            return stripped[-1] in ".!?"
    return False


def _join_sentences(items: Sequence[str]) -> str:
    out = ""
    for raw in items:
        piece = raw.strip()
        if not piece:
            continue
        if not out:
            out = piece
        elif out[-1] in ".!?":
            out += " " + piece
        else:
            out += ". " + piece
    return out


def _locator(doi: str | None, url: str | None, accessed: str | None, *, web: bool) -> str:
    if doi:
        return f"Available at: doi:{doi}"
    if url:
        line = f"Available at: {url}"
        if web and accessed:
            line += f" (Accessed: {accessed})"
        return line
    if web and accessed:
        return f"(Accessed: {accessed})"
    return ""


def _finish(parts: list[tuple[str, bool]]) -> StyledLine:
    text = "".join(piece for piece, _italic in parts).rstrip()
    if text and text[-1] not in ".!?":
        parts.append((".", False))
    raw_runs = tuple(TextRun(piece, italic) for piece, italic in parts if piece)
    runs = italicize_et_al_runs(raw_runs)
    plain = "".join(run.text for run in runs).strip()
    return StyledLine(text=plain, runs=runs)


def format_reference_styled(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
    year_override: str | None = None,
    style: Mapping[str, Any] | None = None,
) -> StyledLine:
    """Build a styled Harvard reference line (text + italic runs) in a single pass."""
    author = structured_author_text(source, style)
    if not author:
        raw_author = clean_text(source.get("author"))
        if raw_author:
            if "\n" in raw_author or "\r" in raw_author:
                raw_author = re.sub(r"\s+", " ", raw_author).strip()
            author = format_harvard_author(
                raw_author,
                organisation=source.get("organisation") is True,
            )
    year = (
        year_override
        if year_override is not None
        else (clean_text(source.get("year")) or missing_year)
    )
    title = clean_text(source.get("title"))
    if title and ("\n" in title or "\r" in title):
        title = re.sub(r"\s+", " ", title).strip()
    container = clean_text(source.get("container"))
    volume = volume_label(source.get("volume"))
    issue = issue_label(source.get("issue"))
    raw_pages = page_label(source.get("pages"))
    article_number = article_label(source.get("article_number"))
    pages: str | None = raw_pages
    if raw_pages and page_value_kind(raw_pages) == "article":
        if not article_number:
            article_number = raw_pages
        pages = None
    edition = edition_label(source.get("edition"))
    place = clean_text(source.get("place"))
    publisher = clean_text(source.get("publisher"))
    url = clean_text(source.get("url"))
    doi = doi_label(source.get("doi"))
    accessed = clean_text(source.get("accessed"))
    src_type = clean_str(source.get("type")).casefold()
    genre = clean_text(source.get("genre"))
    number = clean_text(source.get("number"))
    translator = _translator_note(source, style)
    is_preprint = src_type in _PREPRINT_TYPES or (
        genre is not None and genre.casefold() == "preprint"
    )
    pub_date = _published_day_month(source, year)

    parts: list[tuple[str, bool]] = []

    def gap() -> None:
        if parts and not parts[-1][0].endswith(" "):
            parts.append((" ", False))

    if is_anonymous_periodical(source) and container:
        parts.append((container, True))
        if year:
            parts.append((f" ({year})", False))
        if title:
            gap()
            parts.append((f"'{title}'", False))
        if is_preprint:
            parts.append((" [Preprint]", False))
        detail = ""
        if pub_date and not volume and not issue:
            detail += f", {pub_date}"
        if volume and issue:
            detail += f", {volume}({issue})"
        elif volume:
            detail += f", {volume}"
        elif issue:
            detail += f", ({issue})"
        if article_number:
            detail += f", article {article_number}"
        if pages:
            detail += f", {page_prefix(pages)} {pages}"
        if detail:
            parts.append((detail, False))
        web = needs_accessed_date(
            source,
            container=container,
            volume=volume,
            issue=issue,
            article_number=article_number,
            doi=doi,
            url=url,
        )
        locator = _locator(doi, url, accessed, web=web)
        if locator:
            sep = " " if _ends_terminal(parts) else ". "
            parts.append((f"{sep}{locator}", False))
        elif not _ends_terminal(parts):
            parts.append((".", False))
        return _finish(parts)

    if author and year:
        parts.append((f"{author} ({year})", False))
    elif author:
        parts.append((author, False))
    elif year and not title:
        parts.append((f"({year})", False))

    if container:
        if title:
            gap()
            if not author and year:
                parts.append((f"'{title}' ({year}),", False))
            else:
                parts.append((f"'{title}',", False))
        chapter_prefix = _editor_prefix(source, style)
        italic_container = container
        if not chapter_prefix:
            chapter_prefix, italic_container = split_chapter_container(container)
        is_chapter = (src_type in _CHAPTER_TYPES) or bool(chapter_prefix)
        is_news = (not is_chapter) and (src_type in _NEWS_WEB_TYPES)
        is_journal = (not is_chapter) and (
            src_type in _JOURNAL_TYPES
            or bool(volume or issue or article_number)
            or (bool(doi) and not place)
            or _has_journal_cue(italic_container)
        )
        gap()
        if chapter_prefix:
            parts.append((chapter_prefix, False))
        parts.append((italic_container, True))
        if is_preprint:
            parts.append((" [Preprint]", False))
        book_extras: list[str] = []
        if is_chapter or (not is_journal and not is_news and not (volume or issue)):
            if edition:
                book_extras.append(edition)
            if translator:
                book_extras.append(translator)
            if place and publisher:
                book_extras.append(f"{place}: {publisher}")
            elif place:
                book_extras.append(place)
            elif publisher:
                book_extras.append(publisher)
        detail = ""
        if pub_date and not is_chapter and not volume and not issue:
            detail += f", {pub_date}"
        if volume and issue:
            detail += f", {volume}({issue})"
        elif volume:
            detail += f", Vol. {volume}" if is_chapter else f", {volume}"
        elif issue:
            detail += f", ({issue})"
        if book_extras:
            joined_book_extras = _join_sentences(book_extras)
            if joined_book_extras:
                extra_sep = (
                    " "
                    if (detail and detail[-1] in ".!?") or (not detail and _ends_terminal(parts))
                    else ". "
                )
                detail += extra_sep + joined_book_extras
        if article_number:
            detail += f", article {article_number}"
        if pages:
            detail += f", {page_prefix(pages)} {pages}"
        if detail:
            parts.append((detail, False))
        web = needs_accessed_date(
            source,
            container=container,
            volume=volume,
            issue=issue,
            article_number=article_number,
            doi=doi,
            url=url,
        )
        locator = _locator(doi, url, accessed, web=web)
        if locator:
            sep = " " if _ends_terminal(parts) else ". "
            parts.append((f"{sep}{locator}", False))
        elif not _ends_terminal(parts):
            parts.append((".", False))
        return _finish(parts)

    if title:
        gap()
        parts.append((title, True))
        if not author and year:
            parts.append((f" ({year})", False))
        if is_preprint:
            parts.append((" [Preprint]", False))
    extras: list[str] = []
    if edition:
        extras.append(edition)
    if translator:
        extras.append(translator)
    if genre and genre.casefold() != "preprint":
        extras.append(f"{genre} {number}" if number else genre)
    elif number:
        extras.append(number)
    if place and publisher:
        extras.append(f"{place}: {publisher}")
    elif place:
        extras.append(place)
    elif publisher:
        extras.append(publisher)
    web = needs_accessed_date(
        source,
        container=None,
        volume=volume,
        issue=issue,
        article_number=article_number,
        doi=doi,
        url=url,
    )
    locator = _locator(doi, url, accessed, web=web)
    if parts or extras:
        joined_extras = _join_sentences(extras)
        if joined_extras:
            sep = (" " if _ends_terminal(parts) else ". ") if parts else ""
            tail = sep + joined_extras
            if locator:
                loc_sep = " " if tail[-1] in ".!?" else ". "
                tail += loc_sep + locator
            parts.append((tail, False))
        elif locator:
            loc_sep = (" " if _ends_terminal(parts) else ". ") if parts else ""
            parts.append((loc_sep + locator, False))
        elif not _ends_terminal(parts):
            parts.append((".", False))
    elif locator:
        parts.append((locator, False))
    if not parts:
        parts.append((clean_text(source.get("locator")) or "Untitled download", False))
    return _finish(parts)


def format_reference(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
) -> StyledLine:
    """Format one source mapping into a styled Harvard reference line."""
    return format_reference_styled(source, missing_year=missing_year)
