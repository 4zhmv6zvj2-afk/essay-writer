"""Reference-line formatting and bibliographic field normalization for Cite Them Right Harvard."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from camp_cite.pages import page_label, page_prefix, page_value_kind
from camp_cite.styles.harvard_ctr._authors import (
    clean_genre_key,
    clean_str,
    clean_text,
    is_anonymous_periodical,
)
from camp_cite.styles.harvard_ctr._common import (
    StyledLine,
    article_label,
    doi_label,
    edition_label,
    format_ctr_work_title,
    is_advance_online_ctr,
    issue_label,
    italicize_et_al_runs,
    needs_accessed_date,
    normalize_ctr_pages,
    resolve_author_string,
    split_chapter_container,
    volume_label,
)
from camp_cite.styles.harvard_ctr._common import (
    editor_prefix as _editor_prefix,
)
from camp_cite.styles.harvard_ctr._common import (
    ends_terminal as _ends_terminal,
)
from camp_cite.styles.harvard_ctr._common import (
    finish_styled_line as _finish,
)
from camp_cite.styles.harvard_ctr._common import (
    format_ctr_locator as _locator,
)
from camp_cite.styles.harvard_ctr._common import (
    has_journal_cue as _has_journal_cue,
)
from camp_cite.styles.harvard_ctr._common import (
    join_sentences as _join_sentences,
)
from camp_cite.styles.harvard_ctr._common import (
    published_day_month as _published_day_month,
)
from camp_cite.styles.harvard_ctr._common import (
    translator_note as _translator_note,
)
from camp_cite.styles.harvard_ctr._extended import format_extended_reference_ctr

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


def format_reference_styled(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
    year_override: str | None = None,
    style: Mapping[str, Any] | None = None,
) -> StyledLine:
    """Build a styled Harvard reference line (text + italic runs) in a single pass."""
    # Dispatch all 8 extended CTR 13th ed. templates FIRST (before container early-return!).
    extended = format_extended_reference_ctr(
        source,
        missing_year=missing_year,
        year_override=year_override,
        style=style,
    )
    if extended is not None:
        return extended

    author = resolve_author_string(source, style)
    year = (
        year_override
        if year_override is not None
        else (clean_text(source.get("year")) or missing_year)
    )
    title = clean_text(source.get("title"))
    if title and ("\n" in title or "\r" in title):
        title = re.sub(r"\s++", " ", title).strip()
    if title:
        title = format_ctr_work_title(source, title)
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
    if pages:
        pages = normalize_ctr_pages(pages)
    edition = edition_label(source.get("edition"))
    publisher = clean_text(source.get("publisher")) or clean_text(source.get("institution"))
    url = clean_text(source.get("url"))
    doi = doi_label(source.get("doi"))
    accessed = clean_text(source.get("accessed"))
    src_type = clean_str(source.get("type")).casefold()
    genre = clean_text(source.get("genre"))
    genre_key = clean_genre_key(source.get("genre"))
    number = clean_text(source.get("number"))
    translator = _translator_note(source, style)
    is_preprint = src_type in _PREPRINT_TYPES or genre_key == "preprint"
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
            or bool(doi)
            or _has_journal_cue(italic_container)
        )
        if is_chapter:
            italic_container = format_ctr_work_title(
                source, italic_container, provenance_key="container_title"
            )
        gap()
        if chapter_prefix:
            parts.append((chapter_prefix, False))
        parts.append((italic_container, True))
        if (
            is_journal
            and is_advance_online_ctr(source)
            and not (volume or issue or pages or article_number)
        ):
            adv_lbl = "pre-proof" if genre_key in {"pre-proof", "preproof"} else "in press"
            parts.append((f" ({adv_lbl})", False))
        elif is_preprint:
            parts.append((" [Preprint]", False))
        book_extras: list[str] = []
        if is_chapter or (not is_journal and not is_news and not (volume or issue)):
            if edition:
                book_extras.append(edition)
            if translator:
                book_extras.append(translator)
            if publisher:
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
    if genre and genre_key != "preprint":
        extras.append(f"{genre} {number}" if number else genre)
    elif number:
        extras.append(number)
    if publisher:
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
    anon_title_with_year = bool(title and not author and year)
    if parts or extras:
        joined_extras = _join_sentences(extras)
        if joined_extras:
            if anon_title_with_year:
                sep = " "
            else:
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


__all__ = [
    "StyledLine",
    "article_label",
    "doi_label",
    "edition_label",
    "format_reference",
    "format_reference_styled",
    "issue_label",
    "italicize_et_al_runs",
    "needs_accessed_date",
    "split_chapter_container",
    "volume_label",
]
