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
    format_reference_authors,
    primary_creators,
    strip_leading_article,
)
from camp_cite.styles.harvard_au._common import (
    RunBuilder,
    append_translated_title,
    append_unsw_online_tail,
    attach_year_suffix,
    base_year_label,
    clean_article_num,
    clean_issue_num,
    clean_volume_num,
    combined_title,
    date_sort_key,
    effective_bib_date_obj,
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
    """Return ``(title_runs, is_quoted, use_comma_before_year)`` for title-led UNSW citations.

    - Films: ``(*My Brilliant Career*, 1979)`` -> italic, NOT quoted, WITH comma before year.
    - Podcasts / TV / books / webpages: ``(*Lingua Franca* 2007)`` -> italic, NOT quoted, NO comma.
    - Articles / news / chapters: ``('Article title' 2020)`` -> single-quoted roman, NO comma.
    """
    short = clean_str(card.short_title)
    if not short:
        raw = combined_title(card)
        short = raw
    if not short:
        return ((TextRun("Untitled"),), False, False)

    use_comma = is_unsw_film(card)
    if is_italic_title_in_text(card):
        return ((TextRun(short, italic=True),), False, use_comma)
    return ((TextRun(short, italic=False),), True, False)


def title_sort_key(card: SourceCard) -> str:
    """UNSW Harvard title sort key ignoring leading ``a``/``an``/``the``."""
    if is_legal_source(card):
        return strip_leading_article(
            fold_sort_text(clean_str(card.title) or clean_str(card.legal_citation))
        )
    return strip_leading_article(fold_sort_text(format_work_title_sentence(card)))


def _format_report_number_unsw(card: SourceCard) -> str:
    """Preserve ``report_number`` label verbatim (e.g. ``Cat. no. 1301.0``), prefixing only bare numbers."""
    raw = strip_stray_trailing_period(clean_str(card.report_number))
    if not raw:
        return ""
    if _REPORT_LABELED_PREFIX.match(raw):
        return raw
    genre = clean_str(card.genre)
    if genre:
        return f"{genre} {raw}"
    return f"Report No. {raw}"


def _append_author_and_year(
    builder: RunBuilder,
    card: SourceCard,
    *,
    year_display: str,
) -> bool:
    """Append Author + unparenthesized ``Year,``. Returns True if creators were present."""
    creators, role_label = primary_creators(card)
    if not creators:
        return False
    author_text = format_reference_authors(creators, has_et_al=card.has_et_al)
    if not author_text:
        return False
    if role_label:
        builder.append(f"{author_text} ({role_label}) {year_display},")
    else:
        builder.append(f"{author_text} {year_display},")
    return True


def _append_publisher_place(builder: RunBuilder, publisher: str, place: str) -> None:
    pub = strip_stray_trailing_period(clean_str(publisher))
    pl = strip_stray_trailing_period(clean_str(place))
    if pub:
        builder.comma_if_needed()
        builder.append(pub)
    if pl:
        builder.comma_if_needed()
        builder.append(pl)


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

    has_creators = _append_author_and_year(builder, card, year_display=year_display)
    title = format_work_title_sentence(card)

    if stype == SourceType.JOURNAL_ARTICLE:
        if title:
            builder.space_if_needed()
            builder.append(f"'{title}'")
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        journal = format_container_title(card, target_casing="title")
        if journal:
            builder.comma_if_needed()
            builder.append(journal, italic=True)
        vol = clean_volume_num(card.volume)
        if vol:
            builder.comma_if_needed()
            builder.append(f"vol. {vol}")
        iss = clean_issue_num(card.issue)
        if iss:
            builder.comma_if_needed()
            builder.append(f"no. {iss}")
        suppl = clean_str(card.supplement)
        if suppl:
            builder.comma_if_needed()
            builder.append(suppl)
        pages = format_pages_unsw(card.pages)
        art = clean_article_num(card.article_number)
        if pages:
            builder.comma_if_needed()
            builder.append(pages)
        elif art:
            builder.comma_if_needed()
            builder.append(f"art. {art}")
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.BOOK:
        if title:
            builder.space_if_needed()
            builder.append(title, italic=True)
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        ed = format_edition_unsw(card.edition)
        if ed:
            builder.comma_if_needed()
            builder.append(ed)
        vol = clean_volume_num(card.volume)
        if vol:
            builder.comma_if_needed()
            builder.append(f"vol. {vol}")
        if card.authors and card.editors:
            ed_names = format_natural_contributors_list(card.editors)
            if ed_names:
                ed_lbl = "ed." if len(card.editors) == 1 else "eds"
                builder.comma_if_needed()
                builder.append(f"{ed_lbl} {ed_names}")
        if card.translators:
            tr_names = format_natural_contributors_list(card.translators)
            if tr_names:
                builder.comma_if_needed()
                builder.append(f"trans. {tr_names}")
        _append_publisher_place(builder, card.publisher, card.publisher_place)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.BOOK_CHAPTER:
        if title:
            builder.space_if_needed()
            builder.append(f"'{title}'")
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        book_title = format_container_title(card, target_casing="sentence")
        if card.editors or book_title:
            builder.comma_if_needed()
            if card.editors:
                ed_names = format_natural_contributors_list(card.editors)
                if ed_names:
                    ed_lbl = "ed." if len(card.editors) == 1 else "eds"
                    builder.append(f"in {ed_names} ({ed_lbl}), ")
                else:
                    builder.append("in ")
            else:
                builder.append("in ")
            if book_title:
                builder.append(book_title, italic=True)
        ed = format_edition_unsw(card.edition)
        if ed:
            builder.comma_if_needed()
            builder.append(ed)
        vol = clean_volume_num(card.volume)
        if vol:
            builder.comma_if_needed()
            builder.append(f"vol. {vol}")
        if card.translators:
            tr_names = format_natural_contributors_list(card.translators)
            if tr_names:
                builder.comma_if_needed()
                builder.append(f"trans. {tr_names}")
        _append_publisher_place(builder, card.publisher, card.publisher_place)
        pages = format_pages_unsw(card.pages)
        if pages:
            builder.comma_if_needed()
            builder.append(pages)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.REPORT:
        if title:
            builder.space_if_needed()
            builder.append(title, italic=True)
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        rep_id = _format_report_number_unsw(card)
        if rep_id:
            builder.comma_if_needed()
            builder.append(rep_id)
        pub = clean_str(card.publisher) or clean_str(card.institution)
        _append_publisher_place(builder, pub, card.publisher_place)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.THESIS:
        # Official UNSW Guide (roman only, no mandatory Place):
        # Author, I Year, 'Thesis title', PhD thesis, Institution.
        if title:
            builder.space_if_needed()
            builder.append(f"'{title}'")
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        genre = clean_str(card.genre) or "PhD thesis"
        builder.comma_if_needed()
        builder.append(genre)
        inst = clean_str(card.institution) or clean_str(card.publisher)
        _append_publisher_place(builder, inst, card.publisher_place)
        archive = strip_stray_trailing_period(clean_str(card.archive))
        accessed = format_accessed_date_au(card.accessed_date)
        if archive and not clean_str(card.doi) and not clean_str(card.url):
            builder.comma_if_needed()
            if accessed:
                builder.append(f"accessed {accessed} from {archive}")
            else:
                builder.append(archive)
        else:
            append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.WEBPAGE:
        # Official UNSW Guide (title-led when authorless):
        # Author/Org Year, *Page title*, Site/Publisher, accessed Day Month Year, <URL>.
        if title:
            builder.space_if_needed()
            builder.append(title, italic=True)
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        site = strip_stray_trailing_period(
            clean_str(card.container_title) or clean_str(card.publisher)
        )
        if site and not same_entity(sole_org_author_name(card), site):
            builder.comma_if_needed()
            builder.append(site)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.NEWS_ARTICLE:
        # Official UNSW Guide:
        # Author, I Year, 'Article title', *Newspaper Title*, Day Month, p. 21.
        if title:
            builder.space_if_needed()
            builder.append(f"'{title}'")
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        paper = format_container_title(card, target_casing="title")
        if paper:
            builder.comma_if_needed()
            builder.append(paper, italic=True)
        day_month = format_day_month_au(card.published_date)
        if day_month:
            builder.comma_if_needed()
            builder.append(day_month)
        pages = format_pages_unsw(card.pages)
        if pages:
            builder.comma_if_needed()
            builder.append(pages)
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    if stype == SourceType.PREPRINT:
        # Author, I Year, 'Preprint title', *Repository/Archive*, preprint, DOI:10.xxxx.
        if title:
            builder.space_if_needed()
            builder.append(f"'{title}'")
            append_translated_title(builder, card)
        if not has_creators:
            builder.space_if_needed()
            builder.append(year_display)
        repo = strip_stray_trailing_period(
            clean_str(card.archive)
            or clean_str(card.container_title)
            or clean_str(card.publisher)
            or clean_str(card.institution)
            or ("arXiv" if normalize_arxiv_id(card.arxiv_id) else "")
        )
        if repo:
            builder.comma_if_needed()
            builder.append(repo, italic=True)
        builder.comma_if_needed()
        builder.append("preprint")
        append_unsw_online_tail(builder, card)
        builder.ensure_period()
        return builder.build()

    # General 'other' fallback (AGPS 6th / UNSW comma-separated)
    container = format_container_title(card, target_casing="title")
    if title:
        builder.space_if_needed()
        if container:
            builder.append(f"'{title}'")
        else:
            builder.append(title, italic=True)
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(year_display)
    if container:
        builder.comma_if_needed()
        builder.append(container, italic=True)
    pub = clean_str(card.publisher) or clean_str(card.institution)
    _append_publisher_place(builder, pub, card.publisher_place)
    pages = format_pages_unsw(card.pages)
    if pages:
        builder.comma_if_needed()
        builder.append(pages)
    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()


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
