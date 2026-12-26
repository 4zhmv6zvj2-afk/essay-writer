"""Reference-list, date, locator, and title formatting for Australian Harvard (UNSW)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from camp_cite.coerce import normalize_source_type
from camp_cite.identifiers import normalize_arxiv_id
from camp_cite.model import (
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles.harvard_au._authors import (
    clean_str,
    format_natural_contributors_list,
    strip_leading_article,
)
from camp_cite.styles.harvard_au._common import (
    RunBuilder,
    append_publisher_place,
    append_unsw_author_year,
    append_unsw_online_tail,
    append_unsw_title_and_year,
    attach_year_suffix,
    base_year_label,
    clean_article_num,
    clean_issue_num,
    clean_volume_num,
    combined_title,
    date_sort_key,
    effective_bib_date_obj,
    finish_unsw_entry,
    format_accessed_date_au,
    format_container_title,
    format_day_month_au,
    format_edition_unsw,
    format_locator_unsw,
    format_pages_unsw,
    format_work_title_sentence,
    is_ai_chat_software,
    merge_runs,
    same_entity,
    sole_org_author_name,
    strip_stray_trailing_period,
)
from camp_cite.styles.harvard_au._extended import (
    format_extended_reference_unsw,
    format_legal_in_text_date,
    is_legal_source,
    is_unsw_film,
    is_unsw_tv_episode,
)

CORE_SUPPORTED_SOURCE_TYPES: frozenset[SourceType] = frozenset(SourceType)

_REPORT_LABELED_PREFIX = re.compile(
    r"^(?:cat\.?\s*+no\.?|report|technical|working|policy|discussion|briefing|research|publication|brief|issue|no\.?|number|paper|series|abs|aihw)\b",
    re.IGNORECASE,
)

_ITALIC_STANDALONE_TYPES: frozenset[SourceType] = frozenset(
    {
        SourceType.BOOK,
        SourceType.REPORT,
        SourceType.WEBPAGE,
        SourceType.SOFTWARE,
        SourceType.AUDIOVISUAL,
        SourceType.DATASET,
        SourceType.STANDARD,
    }
)


def is_supported_source_type(raw_type: SourceType | str) -> bool:
    """True when UNSW Harvard ships a template for ``raw_type`` (all 17 canonical types)."""
    return normalize_source_type(raw_type) in CORE_SUPPORTED_SOURCE_TYPES


def format_in_text_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Format the date portion of a UNSW Harvard in-text citation."""
    if is_legal_source(card):
        return format_legal_in_text_date(card, year_suffix=year_suffix, missing_year=missing_year)
    date_obj = effective_bib_date_obj(card)
    return attach_year_suffix(base_year_label(date_obj, missing_year), year_suffix)


def is_italic_title_in_text(card: SourceCard) -> bool:
    """True when an authorless/title-led work italicizes its title in UNSW in-text citations."""
    stype = normalize_source_type(card.source_type)
    if is_unsw_tv_episode(card) or is_ai_chat_software(card):
        return False
    if stype in _ITALIC_STANDALONE_TYPES:
        return True
    if stype in {
        SourceType.JOURNAL_ARTICLE,
        SourceType.BOOK_CHAPTER,
        SourceType.NEWS_ARTICLE,
        SourceType.THESIS,
        SourceType.PREPRINT,
        SourceType.SOCIAL_MEDIA,
        SourceType.CONFERENCE_PAPER,
    }:
        return False
    return not bool(clean_str(card.container_title))


def format_anonymous_in_text_title(card: SourceCard) -> tuple[tuple[TextRun, ...], bool, bool]:
    """Return ``(title_runs, is_quoted, use_comma_before_year)`` for title-led UNSW citations."""
    short = clean_str(card.short_title) or combined_title(card)
    if not short:
        return ((TextRun("Untitled"),), False, False)
    if is_italic_title_in_text(card):
        return ((TextRun(short, italic=True),), False, is_unsw_film(card))
    return ((TextRun(short, italic=False),), True, False)


def title_sort_key(card: SourceCard) -> str:
    """UNSW Harvard title sort key ignoring leading ``a``/``an``/``the``."""
    if is_legal_source(card):
        return strip_leading_article(
            fold_sort_text(clean_str(card.title) or clean_str(card.legal_citation))
        )
    return strip_leading_article(fold_sort_text(format_work_title_sentence(card)))


def _format_report_number_unsw(card: SourceCard) -> str:
    raw = strip_stray_trailing_period(clean_str(card.report_number))
    if not raw:
        return ""
    if _REPORT_LABELED_PREFIX.match(raw):
        return raw
    genre = clean_str(card.genre)
    return f"{genre} {raw}" if genre else f"Report No. {raw}"


def format_reference_styled(
    card: SourceCard,
    *,
    year_suffix: str = "",
    style: Mapping[str, Any],
) -> StyledText:
    """Format one ``SourceCard`` into an Australian Harvard (UNSW) ``StyledText`` reference entry."""
    extended = format_extended_reference_unsw(card, year_suffix=year_suffix, style=style)
    if extended is not None:
        return extended

    missing_year = str(style.get("missing_year", "n.d."))
    date_obj = effective_bib_date_obj(card)
    year_display = attach_year_suffix(base_year_label(date_obj, missing_year), year_suffix)
    stype = normalize_source_type(card.source_type)
    builder = RunBuilder()

    has_creators = append_unsw_author_year(builder, card, year_display=year_display)
    title = format_work_title_sentence(card)

    if stype == SourceType.JOURNAL_ARTICLE:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, quoted=True
        )
        builder.add_comma(format_container_title(card, target_casing="title"), italic=True)
        if vol := clean_volume_num(card.volume):
            builder.add_comma(f"vol. {vol}")
        if iss := clean_issue_num(card.issue):
            builder.add_comma(f"no. {iss}")
        builder.add_comma(clean_str(card.supplement))
        pages = format_pages_unsw(card.pages)
        art = clean_article_num(card.article_number)
        if pages:
            builder.add_comma(pages)
        elif art:
            builder.add_comma(f"art. {art}")
        return finish_unsw_entry(builder, card)

    if stype == SourceType.BOOK:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, italic=True
        )
        builder.add_comma(format_edition_unsw(card.edition))
        if vol := clean_volume_num(card.volume):
            builder.add_comma(f"vol. {vol}")
        if card.authors and card.editors:
            if ed_names := format_natural_contributors_list(card.editors):
                ed_lbl = "ed." if len(card.editors) == 1 else "eds"
                builder.add_comma(f"{ed_lbl} {ed_names}")
        if card.translators and (tr_names := format_natural_contributors_list(card.translators)):
            builder.add_comma(f"trans. {tr_names}")
        append_publisher_place(builder, card.publisher, card.publisher_place)
        return finish_unsw_entry(builder, card)

    if stype == SourceType.BOOK_CHAPTER:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, quoted=True
        )
        book_title = format_container_title(card, target_casing="sentence")
        if card.editors or book_title:
            builder.comma_if_needed()
            if card.editors and (ed_names := format_natural_contributors_list(card.editors)):
                ed_lbl = "ed." if len(card.editors) == 1 else "eds"
                builder.append(f"in {ed_names} ({ed_lbl}), ")
            else:
                builder.append("in ")
            if book_title:
                builder.append(book_title, italic=True)
        builder.add_comma(format_edition_unsw(card.edition))
        if vol := clean_volume_num(card.volume):
            builder.add_comma(f"vol. {vol}")
        if card.translators and (tr_names := format_natural_contributors_list(card.translators)):
            builder.add_comma(f"trans. {tr_names}")
        append_publisher_place(builder, card.publisher, card.publisher_place)
        builder.add_comma(format_pages_unsw(card.pages))
        return finish_unsw_entry(builder, card)

    if stype == SourceType.REPORT:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, italic=True
        )
        builder.add_comma(_format_report_number_unsw(card))
        append_publisher_place(
            builder, clean_str(card.publisher) or clean_str(card.institution), card.publisher_place
        )
        return finish_unsw_entry(builder, card)

    if stype == SourceType.THESIS:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, quoted=True
        )
        builder.add_comma(clean_str(card.genre) or "PhD thesis")
        append_publisher_place(
            builder, clean_str(card.institution) or clean_str(card.publisher), card.publisher_place
        )
        archive = strip_stray_trailing_period(clean_str(card.archive))
        accessed = format_accessed_date_au(card.accessed_date)
        if archive and not clean_str(card.doi) and not clean_str(card.url):
            builder.add_comma(f"accessed {accessed} from {archive}" if accessed else archive)
        else:
            append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.WEBPAGE:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, italic=True
        )
        site = strip_stray_trailing_period(
            clean_str(card.container_title) or clean_str(card.publisher)
        )
        if site and not same_entity(sole_org_author_name(card), site):
            builder.add_comma(site)
        return finish_unsw_entry(builder, card)

    if stype == SourceType.NEWS_ARTICLE:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, quoted=True
        )
        builder.add_comma(format_container_title(card, target_casing="title"), italic=True)
        builder.add_comma(format_day_month_au(card.published_date))
        builder.add_comma(format_pages_unsw(card.pages))
        return finish_unsw_entry(builder, card)

    if stype == SourceType.PREPRINT:
        append_unsw_title_and_year(
            builder, card, title, year_display, has_creators=has_creators, quoted=True
        )
        repo = strip_stray_trailing_period(
            clean_str(card.archive)
            or clean_str(card.container_title)
            or clean_str(card.publisher)
            or clean_str(card.institution)
            or ("arXiv" if normalize_arxiv_id(card.arxiv_id) else "")
        )
        builder.add_comma(repo, italic=True)
        builder.add_comma("preprint")
        return finish_unsw_entry(builder, card)

    container = format_container_title(card, target_casing="title")
    append_unsw_title_and_year(
        builder,
        card,
        title,
        year_display,
        has_creators=has_creators,
        italic=not bool(container),
        quoted=bool(container),
    )
    builder.add_comma(container, italic=True)
    append_publisher_place(
        builder, clean_str(card.publisher) or clean_str(card.institution), card.publisher_place
    )
    builder.add_comma(format_pages_unsw(card.pages))
    return finish_unsw_entry(builder, card)


__all__ = [
    "CORE_SUPPORTED_SOURCE_TYPES",
    "date_sort_key",
    "format_anonymous_in_text_title",
    "format_in_text_date",
    "format_locator_unsw",
    "format_reference_styled",
    "is_supported_source_type",
    "merge_runs",
    "normalize_source_type",
    "title_sort_key",
]
