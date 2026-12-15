"""Reference-line formatting, document data types, and bibliographic field normalization."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from essay_writer.citations.harvard._authors import (
    clean_text,
    format_harvard_author,
    structured_author_text,
)
from essay_writer.citations.writer_markers import marker_ids
from essay_writer.research.sources import canonical_doi

_PAGE_RANGE = re.compile(r"^[A-Za-z]?\d+\s*[-–—]\s*[A-Za-z]?\d+$")
_ARTICLE_ID = re.compile(r"^(?:[A-Za-z]\d{2,8}|\d{5,8})$")
_ORDINAL_EDITION = re.compile(
    r"^(\d+)(st|nd|rd|th)(?:\s*(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE,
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


def edition_label(value: object) -> str | None:
    """A bare ordinal edition reads as the referencing guide's 2nd edn."""
    text = clean_text(value)
    if text is None:
        return None
    ordinal = _ORDINAL_EDITION.fullmatch(text)
    if ordinal is None:
        return text
    return f"{ordinal.group(1)}{ordinal.group(2).lower()} edn."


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
    runs = tuple(TextRun(piece, italic) for piece, italic in parts if piece)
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
    pages = page_label(source.get("pages"))
    if pages and page_value_kind(pages) == "article":
        pages = None
    article_number = article_label(source.get("article_number"))
    edition = edition_label(source.get("edition"))
    place = clean_text(source.get("place"))
    publisher = clean_text(source.get("publisher"))
    url = clean_text(source.get("url"))
    doi = doi_label(source.get("doi"))
    accessed = clean_text(source.get("accessed"))

    parts: list[tuple[str, bool]] = []
    if author and year:
        parts.append((f"{author} ({year})", False))
    elif author:
        parts.append((author, False))
    elif year and not title:
        parts.append((f"({year})", False))

    def gap() -> None:
        if parts and not parts[-1][0].endswith(" "):
            parts.append((" ", False))

    if container:
        if title:
            gap()
            if not author and year:
                parts.append((f"'{title}' ({year}),", False))
            else:
                parts.append((f"'{title}',", False))
        gap()
        parts.append((container, True))
        book_extras: list[str] = []
        if not (volume or issue):
            if edition:
                book_extras.append(edition)
            if place and publisher:
                book_extras.append(f"{place}: {publisher}")
            elif place:
                book_extras.append(place)
            elif publisher:
                book_extras.append(publisher)
        detail = ""
        if volume and issue:
            detail += f", {volume}({issue})"
        elif volume:
            detail += f", {volume}"
        elif issue:
            detail += f", ({issue})"
        if book_extras:
            detail += ". " + ". ".join(book_extras)
        if article_number:
            detail += f", article {article_number}"
        if pages:
            detail += f", {page_prefix(pages)} {pages}"
        if detail:
            parts.append((detail, False))
        locator = _locator(doi, url, accessed, web=False)
        parts.append((f". {locator}" if locator else ".", False))
        return _finish(parts)

    if title:
        gap()
        parts.append((title, True))
        if not author and year:
            parts.append((f" ({year})", False))
    extras: list[str] = []
    if edition:
        extras.append(edition)
    if place and publisher:
        extras.append(f"{place}: {publisher}")
    elif place:
        extras.append(place)
    elif publisher:
        extras.append(publisher)
    web = bool(url) and not container
    locator = _locator(doi, url, accessed, web=web)
    if parts or extras:
        cleaned_extras = [text.rstrip().rstrip(".") for text in extras if text.rstrip().rstrip(".")]
        tail = ". " + ". ".join(cleaned_extras) if cleaned_extras else "."
        if locator:
            tail += (". " if cleaned_extras else " ") + locator
        parts.append((tail, False))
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
