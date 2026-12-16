"""Reference-list, date, locator, and title formatting for APA 7th Edition."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from camp_cite.casing import format_title
from camp_cite.coerce import normalize_source_type
from camp_cite.identifiers import canonical_url, normalize_arxiv_id
from camp_cite.model import (
    Locator,
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles.apa7._authors import (
    apa_sort_text,
    clean_str,
    format_natural_contributors_list,
    format_reference_authors,
    primary_creators,
    single_author_sort_key,
    strip_leading_article,
)
from camp_cite.styles.apa7._common import (
    EN_DASH as _EN_DASH,
)
from camp_cite.styles.apa7._common import (
    RunBuilder as _RunBuilder,
)
from camp_cite.styles.apa7._common import (
    append_book_chapter_source as _append_book_chapter_source,
)
from camp_cite.styles.apa7._common import (
    append_journal_source as _append_journal_source,
)
from camp_cite.styles.apa7._common import (
    append_publisher as _append_publisher,
)
from camp_cite.styles.apa7._common import (
    append_stacked_brackets,
    attach_year_suffix,
    base_year_label,
    date_sort_group,
    date_sort_key,
    effective_bib_date_obj,
    expand_numeric_page_range,
    format_accessed_date_us,
    format_bib_date,
    format_book_volume_apa,
    format_container_title,
    format_doi_or_url_apa,
    format_edition_apa,
    format_original_date_apa,
    format_pages_apa,
    format_sentence_volume_title,
    format_work_title_sentence,
    is_blog_post,
    is_manuscript,
    merge_runs,
    normalize_dashes_apa,
    parent_organisation_name,
    same_entity,
    sole_org_author_name,
    strip_stray_trailing_period,
    title_provenance,
)
from camp_cite.styles.apa7._common import (
    display_doi as _display_doi,
)
from camp_cite.styles.apa7._extended import (
    format_extended_reference_apa,
    format_legal_in_text_date,
    is_av_episode,
    is_legal_source,
)

_HAS_RANGE_DASH = re.compile(r"[-\u2010\u2011\u2012\u2013\u2014]")
_VOLUME_PREFIX = re.compile(r"^(?:volumes?|vols?)(?:\.\s*+|\s++)", re.IGNORECASE)
_REPORT_FULL_PREFIX = re.compile(
    r"^(?:report|technical|working|policy|publication|brief|issue)\b",
    re.IGNORECASE,
)
_REPORT_NO_PREFIX = re.compile(r"^(?:no\.?|number)\s*+", re.IGNORECASE)
_PUB_NO_PREFIX = re.compile(r"^(?:publication\s++)?(?:no\.?|number)\s*+", re.IGNORECASE)
_LEADING_INT_RE = re.compile(r"^(\d{1,12})(?!\d)", re.ASCII)
_STATUTE_LOCATOR_PREFIX_RE = re.compile(
    r"^(§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)(?=\s))\s*+(.+)$",
    re.IGNORECASE,
)
_TIMESTAMP_RANGE_SEP = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+(\d{1,2}:\d{2}(?::\d{2})?)"
)

CORE_SUPPORTED_SOURCE_TYPES: frozenset[SourceType] = frozenset(SourceType)

# Retained as empty frozenset for backwards API compatibility (all 17 types are now first-class).
RESERVED_SOURCE_TYPES: frozenset[SourceType] = frozenset()

_STANDALONE_TITLE_TYPES: frozenset[SourceType] = frozenset(
    {
        SourceType.BOOK,
        SourceType.REPORT,
        SourceType.THESIS,
        SourceType.WEBPAGE,
        SourceType.PREPRINT,
        SourceType.SOFTWARE,
        SourceType.SOCIAL_MEDIA,
        SourceType.DATASET,
        SourceType.STANDARD,
    }
)


def is_supported_source_type(raw_type: SourceType | str) -> bool:
    """True when APA 7th ships a verified template (or general ``other`` fallback)."""
    return normalize_source_type(raw_type) in CORE_SUPPORTED_SOURCE_TYPES


def format_locator_apa(locator: Locator | None) -> str:
    """Format an in-text locator per APA 7th (en-dashes in ranges, preserves statute prefixes)."""
    if locator is None:
        return ""
    val = clean_str(locator.value)
    end = clean_str(locator.end_value) if locator.end_value is not None else ""
    raw = clean_str(locator.raw)

    if locator.kind == "page":
        if end:
            return f"pp. {val}{_EN_DASH}{expand_numeric_page_range(val, end)}" if val else ""
        if not val:
            return ""
        formatted_val = format_pages_apa(val)
        is_plural = ("," in formatted_val) or (_EN_DASH in formatted_val)
        return f"{'pp.' if is_plural else 'p.'} {formatted_val}"

    if locator.kind == "page_range":
        if end:
            return f"pp. {val}{_EN_DASH}{expand_numeric_page_range(val, end)}" if val else ""
        if raw:
            body = format_pages_apa(raw)
            return f"pp. {body}" if body else ""
        return f"pp. {format_pages_apa(val)}" if val else ""

    if locator.kind == "timestamp":
        if end:
            return f"{val}{_EN_DASH}{end}"
        return _TIMESTAMP_RANGE_SEP.sub(rf"\1{_EN_DASH}\2", val)

    if locator.kind == "other":
        return raw or val

    if locator.kind == "statute_section":
        raw_match = _STATUTE_LOCATOR_PREFIX_RE.match(raw) if raw else None
        if raw_match is not None:
            prefix_lbl = raw_match.group(1)
            body_raw = raw_match.group(2).strip()
            body = f"{val}{_EN_DASH}{end}" if end else normalize_dashes_apa(body_raw)
            return f"{prefix_lbl} {body}".strip() if body else ""
        val_match = _STATUTE_LOCATOR_PREFIX_RE.match(val) if val else None
        if val_match is not None:
            prefix_lbl = val_match.group(1)
            body_raw = val_match.group(2).strip()
            body = f"{body_raw}{_EN_DASH}{end}" if end else normalize_dashes_apa(body_raw)
            return f"{prefix_lbl} {body}".strip() if body else ""
        is_plural = bool(end) or ("," in val) or bool(_HAS_RANGE_DASH.search(val))
        label = "\u00a7\u00a7" if is_plural else "\u00a7"
        body = f"{val}{_EN_DASH}{end}" if end else normalize_dashes_apa(val)
        return f"{label} {body}".strip() if body else ""

    labels: dict[str, tuple[str, str]] = {
        "paragraph": ("para.", "paras."),
        "chapter": ("Chapter", "Chapters"),
        "section": ("Section", "Sections"),
        "table": ("Table", "Tables"),
        "figure": ("Figure", "Figures"),
        "line": ("line", "lines"),
    }
    single_lbl, plural_lbl = labels.get(locator.kind, ("", ""))
    is_plural = bool(end) or ("," in val) or bool(_HAS_RANGE_DASH.search(val))
    label = plural_lbl if is_plural else single_lbl
    body = f"{val}{_EN_DASH}{end}" if end else normalize_dashes_apa(val)
    if not body:
        return ""
    return f"{label} {body}".strip()


def format_in_text_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Format the date portion of an APA 7th in-text citation (supports ``original_date`` & legal)."""
    if is_legal_source(card):
        return format_legal_in_text_date(card, year_suffix=year_suffix, missing_year=missing_year)
    date_obj = effective_bib_date_obj(card)
    current = attach_year_suffix(base_year_label(date_obj, missing_year), year_suffix)
    if card.original_date is not None and card.original_date.year is not None:
        return f"{format_original_date_apa(card.original_date)}/{current}"
    return current


def is_standalone_work(card: SourceCard) -> bool:
    """True when the work's title is italicized in APA 7th."""
    if is_blog_post(card):
        return False
    stype = normalize_source_type(card.source_type)
    if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
        return False
    if stype in _STANDALONE_TITLE_TYPES:
        return True
    if stype in {SourceType.JOURNAL_ARTICLE, SourceType.BOOK_CHAPTER, SourceType.NEWS_ARTICLE}:
        return False
    if stype == SourceType.AUDIOVISUAL:
        return not is_av_episode(card)
    return not bool(clean_str(card.container_title))


def format_anonymous_in_text_title(card: SourceCard) -> tuple[tuple[TextRun, ...], bool]:
    """Return ``(title_runs, is_quoted)`` for a no-author work in APA 7th in-text citations.

    Per APA 7th 8.14 and ``apa.csl``:
    - Uses Title Case (unless ``parsed_reference`` provenance protects the title).
    - Standalone works (books, reports, theses, webpages, preprints) are italicized.
    - Container works (articles, book chapters, news articles) use ``"Double Quotes"``.
    """
    short = clean_str(card.short_title)
    if not short:
        raw = clean_str(card.title)
        if ":" in raw:
            before_colon = raw.split(":", 1)[0].strip()
            raw = before_colon or raw
        words = raw.split()
        short = " ".join(words[:4]) if len(words) > 5 else raw

    if not short:
        return ((TextRun("Untitled"),), False)

    cased = format_title(
        short,
        target_casing="title",
        current_casing="raw",
        provenance=title_provenance(card),
    )
    cased = cased.rstrip(".")
    if is_standalone_work(card):
        return ((TextRun(cased, italic=True),), False)
    return ((TextRun(cased, italic=False),), True)


def title_sort_key(card: SourceCard) -> str:
    """APA 7th title sort key ignoring leading ``a``/``an``/``the`` and apostrophes."""
    if is_legal_source(card):
        return strip_leading_article(
            apa_sort_text(clean_str(card.title) or clean_str(card.legal_citation))
        )
    return strip_leading_article(apa_sort_text(format_work_title_sentence(card)))


def volume_sort_key(raw_volume: str) -> tuple[int, int, str]:
    """Numeric-aware sort key for APA bibliography volume tie-breaking (``2`` before ``10``)."""
    cleaned = _VOLUME_PREFIX.sub("", clean_str(raw_volume)).strip()
    if not cleaned:
        return (0, 0, "")
    m = _LEADING_INT_RE.match(cleaned)
    if m is not None:
        return (1, int(m.group(1)), fold_sort_text(cleaned))
    return (2, 0, fold_sort_text(cleaned))


def _append_translators_paren(builder: _RunBuilder, card: SourceCard) -> None:
    if card.translators:
        tr_names = format_natural_contributors_list(card.translators)
        if tr_names:
            builder.append(f" ({tr_names}, Trans.)")


def _append_genre_bracket(
    builder: _RunBuilder,
    card: SourceCard,
    *,
    default_genre: str = "",
) -> None:
    append_stacked_brackets(builder, card, default_genre=default_genre)


def _format_report_identifier(card: SourceCard) -> str:
    groups: list[str] = []
    if card.translators:
        tr_names = format_natural_contributors_list(card.translators)
        if tr_names:
            groups.append(f"{tr_names}, Trans.")

    report_num = clean_str(card.report_number)
    genre = clean_str(card.genre)
    if report_num:
        if _REPORT_FULL_PREFIX.match(report_num):
            groups.append(report_num)
        else:
            num_clean = _REPORT_NO_PREFIX.sub("", report_num).strip() or report_num
            if genre:
                genre_tc = format_title(genre, target_casing="title", current_casing="raw")
                groups.append(f"{genre_tc} No. {num_clean}")
            else:
                groups.append(f"Report No. {num_clean}")

    mono_parts: list[str] = []
    ed = format_edition_apa(card.edition)
    if ed:
        mono_parts.append(ed)
    vol_lbl = format_book_volume_apa(card.volume) if not clean_str(card.volume_title) else ""
    if vol_lbl:
        mono_parts.append(vol_lbl)
    series = strip_stray_trailing_period(clean_str(card.collection_title))
    if series:
        mono_parts.append(series)
    if mono_parts:
        groups.append(", ".join(mono_parts))

    return "; ".join(groups)


def _append_book_identifier(
    builder: _RunBuilder, card: SourceCard, *, include_editors: bool
) -> None:
    """Append parenthetical identifier after a book title: ``(T. Trans, Trans.; 2nd ed., Vol. 2)``."""
    groups: list[str] = []
    contrib_parts: list[str] = []
    same_ed_tr = (
        include_editors
        and bool(card.editors)
        and bool(card.translators)
        and [single_author_sort_key(c) for c in card.editors]
        == [single_author_sort_key(c) for c in card.translators]
    )
    if same_ed_tr:
        names = format_natural_contributors_list(card.editors)
        lbl = "Ed. & Trans." if len(card.editors) == 1 else "Eds. & Trans."
        if names:
            contrib_parts.append(f"{names}, {lbl}")
    else:
        if include_editors and card.editors:
            ed_names = format_natural_contributors_list(card.editors)
            ed_lbl = "Ed." if len(card.editors) == 1 else "Eds."
            if ed_names:
                contrib_parts.append(f"{ed_names}, {ed_lbl}")
        if card.translators:
            tr_names = format_natural_contributors_list(card.translators)
            if tr_names:
                contrib_parts.append(f"{tr_names}, Trans.")
    if contrib_parts:
        groups.append("; ".join(contrib_parts))

    mono_parts: list[str] = []
    ed = format_edition_apa(card.edition)
    if ed:
        mono_parts.append(ed)
    if not clean_str(card.volume_title):
        vol_lbl = format_book_volume_apa(card.volume)
        if vol_lbl:
            mono_parts.append(vol_lbl)
    if mono_parts:
        groups.append(", ".join(mono_parts))

    if groups:
        builder.append(f" ({'; '.join(groups)})")


def _append_book_title_and_id(
    builder: _RunBuilder,
    card: SourceCard,
    *,
    title: str,
    include_editors: bool,
) -> None:
    vol_title = format_sentence_volume_title(card)
    if vol_title:
        vol_lbl = format_book_volume_apa(card.volume)
        vol_seg = f"{vol_lbl}. {vol_title}" if vol_lbl else vol_title
        sep = " " if title[-1] in ":?!" else ": "
        builder.append(f"{title}{sep}{vol_seg}", italic=True)
    else:
        builder.append(title, italic=True)
    _append_book_identifier(builder, card, include_editors=include_editors)
    _append_genre_bracket(builder, card)


def _thesis_pub_context(card: SourceCard) -> tuple[str, bool, str]:
    archive = clean_str(card.archive)
    has_published_source = bool(archive or _display_doi(card.doi) or canonical_url(card.url))
    institution = clean_str(card.institution) or clean_str(card.publisher)
    return (archive, has_published_source, institution)


def _append_thesis_title_and_meta(
    builder: _RunBuilder,
    card: SourceCard,
    *,
    title: str,
    has_published_source: bool,
    institution: str,
) -> None:
    genre = clean_str(card.genre)
    if genre:
        genre = genre[0].upper() + genre[1:]
    builder.append(title, italic=True)
    pub_no = clean_str(card.report_number)
    if pub_no:
        pub_no_clean = _PUB_NO_PREFIX.sub("", pub_no).strip() or pub_no
        builder.append(f" (Publication No. {pub_no_clean})")
    bracket_parts: list[str] = []
    if genre:
        bracket_parts.append(genre)
    if has_published_source and institution:
        bracket_parts.append(institution)
    if bracket_parts:
        builder.append(f" [{', '.join(bracket_parts)}]")


def _append_author_and_date(
    builder: _RunBuilder,
    card: SourceCard,
    *,
    date_display: str,
    style: Mapping[str, Any],
) -> bool:
    """Append Author + (Date). Returns True when the title substituted into author position."""
    creators, role_label = primary_creators(card)
    if creators:
        author_text = format_reference_authors(
            creators,
            max_authors=int(style.get("max_reference_authors", 20)),
            use_first=int(style.get("reference_ellipsis_use_first", 19)),
            ellipsis=str(style.get("reference_ellipsis", ", ... ")),
            has_et_al=card.has_et_al,
        )
        if role_label:
            builder.append(f"{author_text} ({role_label}).")
        else:
            builder.append(author_text)
            builder.ensure_period()
        builder.append(f" ({date_display}).")
        return False

    # Anonymous / no-author work: title moves before (Date). (apa.csl author-title-substitute)
    stype = normalize_source_type(card.source_type)
    title = format_work_title_sentence(card)
    if title:
        if stype == SourceType.BOOK:
            _append_book_title_and_id(builder, card, title=title, include_editors=False)
        elif stype == SourceType.THESIS:
            _arch, has_pub, inst = _thesis_pub_context(card)
            _append_thesis_title_and_meta(
                builder,
                card,
                title=title,
                has_published_source=has_pub,
                institution=inst,
            )
        elif stype == SourceType.REPORT:
            builder.append(title, italic=True)
            ident = _format_report_identifier(card)
            if ident:
                builder.append(f" ({ident})")
            if not clean_str(card.report_number):
                _append_genre_bracket(builder, card)
        elif stype in {SourceType.JOURNAL_ARTICLE, SourceType.BOOK_CHAPTER}:
            builder.append(title, italic=False)
            _append_translators_paren(builder, card)
            _append_genre_bracket(builder, card)
        elif stype == SourceType.PREPRINT:
            builder.append(title, italic=True)
            _append_genre_bracket(
                builder,
                card,
                default_genre="Unpublished manuscript" if is_manuscript(card) else "",
            )
        else:
            builder.append(title, italic=is_standalone_work(card))
            _append_genre_bracket(builder, card)
        builder.ensure_period()
        builder.append(f" ({date_display}).")
        return True

    builder.append(f"({date_display}).")
    return False


def _append_original_work_history(builder: _RunBuilder, card: SourceCard) -> None:
    if card.original_date is not None and card.original_date.year is not None:
        builder.space_if_needed()
        orig_date = format_original_date_apa(card.original_date)
        orig_title = strip_stray_trailing_period(clean_str(card.original_title))
        if orig_title:
            builder.append("(Original work published as ")
            builder.append(orig_title, italic=is_standalone_work(card))
            builder.append(f", {orig_date})")
        else:
            builder.append(f"(Original work published {orig_date})")


def format_reference_styled(
    card: SourceCard,
    *,
    year_suffix: str = "",
    style: Mapping[str, Any],
) -> StyledText:
    """Format one ``SourceCard`` into an APA 7th Edition ``StyledText`` bibliography entry."""
    # Dispatch all 8 extended templates FIRST (before _append_author_and_date / fallbacks).
    extended = format_extended_reference_apa(card, year_suffix=year_suffix, style=style)
    if extended is not None:
        if (
            not is_legal_source(card)
            and card.original_date is not None
            and card.original_date.year is not None
        ):
            ext_builder = _RunBuilder()
            ext_builder.append_runs(extended.runs)
            _append_original_work_history(ext_builder, card)
            return ext_builder.build()
        return extended

    missing_year = str(style.get("missing_year", "n.d."))
    date_display = format_bib_date(card, year_suffix=year_suffix, missing_year=missing_year)
    stype = normalize_source_type(card.source_type)
    builder = _RunBuilder()

    title_used_as_author = _append_author_and_date(
        builder, card, date_display=date_display, style=style
    )
    title = format_work_title_sentence(card)

    if stype == SourceType.JOURNAL_ARTICLE:
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(title, italic=False)
            _append_translators_paren(builder, card)
            _append_genre_bracket(builder, card)
            builder.ensure_period()
        _append_journal_source(builder, card)

    elif stype == SourceType.BOOK:
        if title and not title_used_as_author:
            builder.space_if_needed()
            _append_book_title_and_id(
                builder,
                card,
                title=title,
                include_editors=bool(card.authors),
            )
            builder.ensure_period()
        # APA 7th omits publisher_place (city/state) completely!
        _append_publisher(builder, card, card.publisher)

    elif stype == SourceType.BOOK_CHAPTER:
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(title, italic=False)
            _append_translators_paren(builder, card)
            _append_genre_bracket(builder, card)
            builder.ensure_period()
        _append_book_chapter_source(builder, card)
        _append_publisher(builder, card, card.publisher)

    elif stype == SourceType.REPORT:
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(title, italic=True)
            ident = _format_report_identifier(card)
            if ident:
                builder.append(f" ({ident})")
            if not clean_str(card.report_number):
                _append_genre_bracket(builder, card)
            builder.ensure_period()
        _append_publisher(builder, card, card.publisher or card.institution)

    elif stype == SourceType.THESIS:
        archive, has_published_source, institution = _thesis_pub_context(card)
        if title and not title_used_as_author:
            builder.space_if_needed()
            _append_thesis_title_and_meta(
                builder,
                card,
                title=title,
                has_published_source=has_published_source,
                institution=institution,
            )
            builder.ensure_period()
        if has_published_source:
            if archive:
                builder.space_if_needed()
                builder.append(archive)
                builder.ensure_period()
        else:
            _append_publisher(builder, card, institution)

    elif stype == SourceType.WEBPAGE:
        if is_blog_post(card):
            if title and not title_used_as_author:
                builder.space_if_needed()
                builder.append(title, italic=False)
                _append_genre_bracket(builder, card)
                builder.ensure_period()
            blog_name = format_container_title(
                card, target_casing="title"
            ) or strip_stray_trailing_period(clean_str(card.publisher))
            if blog_name and not same_entity(sole_org_author_name(card), blog_name):
                builder.space_if_needed()
                builder.append(blog_name, italic=True)
                builder.ensure_period()
            parent_org = parent_organisation_name(card)
            if parent_org and not same_entity(parent_org, blog_name):
                builder.space_if_needed()
                builder.append(parent_org)
                builder.ensure_period()
        else:
            if title and not title_used_as_author:
                builder.space_if_needed()
                builder.append(title, italic=True)
                _append_genre_bracket(builder, card)
                builder.ensure_period()
            site_name = clean_str(card.container_title) or clean_str(card.publisher)
            _append_publisher(builder, card, site_name)

    elif stype == SourceType.NEWS_ARTICLE:
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(title, italic=False)
            _append_genre_bracket(builder, card)
            builder.ensure_period()
        if (
            clean_str(card.volume)
            or clean_str(card.issue)
            or clean_str(card.supplement)
            or clean_str(card.article_number)
        ):
            _append_journal_source(builder, card)
        else:
            paper = format_container_title(card, target_casing="title")
            pages = format_pages_apa(card.pages)
            if paper:
                builder.space_if_needed()
                builder.append(paper, italic=True)
                if pages:
                    builder.append(f", {pages}")
                builder.ensure_period()
            elif pages:
                builder.space_if_needed()
                builder.append(pages)
                builder.ensure_period()

    elif stype == SourceType.PREPRINT:
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(title, italic=True)
            _append_genre_bracket(
                builder,
                card,
                default_genre="Unpublished manuscript" if is_manuscript(card) else "",
            )
            builder.ensure_period()
        repo = (
            clean_str(card.archive)
            or clean_str(card.container_title)
            or clean_str(card.publisher)
            or clean_str(card.institution)
            or ("arXiv" if normalize_arxiv_id(card.arxiv_id) else "")
        )
        _append_publisher(builder, card, repo)

    else:
        # Clean general 'other' fallback
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(title, italic=is_standalone_work(card))
            if not clean_str(card.container_title):
                _append_book_identifier(builder, card, include_editors=bool(card.authors))
            else:
                _append_translators_paren(builder, card)
            _append_genre_bracket(builder, card)
            builder.ensure_period()
        if clean_str(card.container_title):
            if card.editors:
                _append_book_chapter_source(builder, card)
                _append_publisher(builder, card, card.publisher or card.institution)
            else:
                _append_journal_source(builder, card)
        else:
            _append_publisher(builder, card, card.publisher or card.institution)

    doi_or_url = format_doi_or_url_apa(card)
    if doi_or_url:
        builder.space_if_needed()
        # NEVER add a trailing period after a DOI or URL in APA 7th (apa.csl lines 2240-2246)
        builder.append(doi_or_url)

    _append_original_work_history(builder, card)
    return builder.build()


__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "RESERVED_SOURCE_TYPES",
    "attach_year_suffix",
    "base_year_label",
    "date_sort_group",
    "date_sort_key",
    "format_accessed_date_us",
    "format_anonymous_in_text_title",
    "format_bib_date",
    "format_container_title",
    "format_doi_or_url_apa",
    "format_edition_apa",
    "format_in_text_date",
    "format_locator_apa",
    "format_pages_apa",
    "format_reference_styled",
    "format_work_title_sentence",
    "is_blog_post",
    "is_manuscript",
    "is_standalone_work",
    "is_supported_source_type",
    "merge_runs",
    "normalize_source_type",
    "title_sort_key",
    "volume_sort_key",
]
