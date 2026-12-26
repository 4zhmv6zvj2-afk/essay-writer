"""Shared low-level formatting helpers for APA 7th Edition (one-way DAG leaf module).

Imports only stdlib, ``camp_cite.model``, ``camp_cite.coerce``, ``camp_cite.casing``,
``camp_cite.identifiers``, ``camp_cite.names``, ``camp_cite.pages``, and ``_authors``
so both ``_extended.py`` and ``_format.py`` can depend on it with zero cycles or mutual pairs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from camp_cite.casing import format_title
from camp_cite.coerce import (
    normalize_source_type,
    sanitize_text_field,
)
from camp_cite.identifiers import canonical_url, normalize_arxiv_id
from camp_cite.model import (
    PartialDate,
    SourceCard,
    SourceType,
    TextRun,
)
from camp_cite.pages import clean_issue_value, page_prefix
from camp_cite.styles._field_common import (
    ARTICLE_PREFIX_RE as _ARTICLE_PREFIX,
)
from camp_cite.styles._field_common import (
    EN_DASH as EN_DASH,
)
from camp_cite.styles._field_common import (
    HAS_RANGE_DASH_RE as _HAS_RANGE_DASH,
)
from camp_cite.styles._field_common import (
    MONTH_NAMES as MONTH_NAMES,
)
from camp_cite.styles._field_common import (
    PAGE_LABEL_PREFIX_RE as _PAGE_LABEL_PREFIX,
)
from camp_cite.styles._field_common import (
    VOLUME_PREFIX_RE as _VOLUME_PREFIX,
)
from camp_cite.styles._field_common import (
    append_translated_title_common,
    base_year_label_common,
    effective_bib_date_obj_common,
    extract_legal_sort_year,
    extract_raw_sort_year,
    format_accessed_date_common,
    format_edition_value,
    format_version_value,
    normalize_page_ranges,
)
from camp_cite.styles._field_common import (
    same_entity as same_entity,
)
from camp_cite.styles._field_common import (
    text_contains_year as text_contains_year,
)
from camp_cite.styles._shared_helpers import (
    EMBEDDED_YEAR_RE as EMBEDDED_YEAR_RE,
)
from camp_cite.styles._shared_helpers import (
    clean_genre_key as clean_genre_key,
)
from camp_cite.styles._shared_helpers import (
    collect_bracket_labels,
)
from camp_cite.styles._shared_helpers import (
    extract_embedded_year as extract_embedded_year,
)
from camp_cite.styles._shared_helpers import (
    is_ai_chat_software as is_ai_chat_software,
)
from camp_cite.styles._shared_helpers import (
    is_general_ai_tool as is_general_ai_tool,
)
from camp_cite.styles._style_common import (
    BaseRunBuilder,
)
from camp_cite.styles._style_common import (
    combined_title as _combined_title,
)
from camp_cite.styles._style_common import (
    container_provenance as container_provenance,
)
from camp_cite.styles._style_common import (
    display_doi as _display_doi,
)
from camp_cite.styles._style_common import (
    expand_numeric_page_range as expand_numeric_page_range,
)
from camp_cite.styles._style_common import (
    is_unpublished_conference as _is_unpublished_conference,
)
from camp_cite.styles._style_common import (
    merge_runs as merge_runs,
)
from camp_cite.styles._style_common import (
    ordinal_suffix as ordinal_suffix,
)
from camp_cite.styles._style_common import (
    strip_stray_trailing_period as strip_stray_trailing_period,
)
from camp_cite.styles._style_common import (
    title_provenance as title_provenance,
)
from camp_cite.styles.apa7._authors import (
    clean_str,
    format_natural_contributors_list,
    format_reference_authors,
    group_display_name,
    primary_creators,
)

_NUMERIC_YEAR: Final[re.Pattern[str]] = re.compile(r"^(?:ca\.\s+)?\d{1,4}(?:\u2013\d{1,4})?$")
_SUPPL_PREFIX: Final[re.Pattern[str]] = re.compile(r"^suppl(?:ement)?\.?\s*+", re.IGNORECASE)
_CLOSING_DOUBLE_QUOTES: Final[str] = '"\u201d'
_SEASON_WORDS_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(spring|summer|fall|autumn|winter)\b", re.IGNORECASE
)
_SEASON_SORT_MONTH: Final[dict[str, int]] = {
    "spring": 3,
    "summer": 6,
    "fall": 9,
    "autumn": 9,
    "winter": 12,
}
_BLOG_TYPE_ALIASES: Final[frozenset[str]] = frozenset(
    {"post-weblog", "blog", "blog_post", "weblog"}
)
_MANUSCRIPT_TYPE_ALIASES: Final[frozenset[str]] = frozenset({"manuscript"})

_FULL_DATE_TYPES: Final[frozenset[SourceType]] = frozenset(
    {
        SourceType.WEBPAGE,
        SourceType.NEWS_ARTICLE,
        SourceType.SOCIAL_MEDIA,
        SourceType.AUDIOVISUAL,
    }
)


def is_blog_post(card: SourceCard) -> bool:
    """True when ``card`` represents a blog post (``post-weblog`` / ``blog``)."""
    raw = clean_str(card.source_type).casefold()
    if raw in _BLOG_TYPE_ALIASES:
        return True
    return clean_str(card.raw_source_type).casefold() in _BLOG_TYPE_ALIASES


def is_manuscript(card: SourceCard) -> bool:
    """True when ``card`` represents an unpublished manuscript (``manuscript``)."""
    raw = clean_str(card.source_type).casefold()
    if raw in _MANUSCRIPT_TYPE_ALIASES:
        return True
    return clean_str(card.raw_source_type).casefold() in _MANUSCRIPT_TYPE_ALIASES


def is_unpublished_conference(card: SourceCard) -> bool:
    """True when a ``conference_paper`` card has no published proceedings container."""
    return _is_unpublished_conference(card, clean_fn=clean_str)


class RunBuilder(BaseRunBuilder):
    """Incremental styled-run accumulator with APA 7th double-punctuation guards."""

    def ensure_period(self) -> None:
        if not self._runs or self.ends_with_terminal_punct():
            return
        last = self._runs[-1]
        stripped = last.text.rstrip()
        if stripped and stripped[-1] in _CLOSING_DOUBLE_QUOTES:
            trail_ws = last.text[len(stripped) :]
            # APA 7th (§6.7 / CSL punctuation-in-quote): place period inside closing double quote.
            self._runs[-1] = TextRun(
                text=f"{stripped[:-1]}.{stripped[-1]}{trail_ws}",
                italic=last.italic,
                bold=last.bold,
                superscript=last.superscript,
                small_caps=last.small_caps,
            )
            return
        self.append(".")

    def finish_title_with_date(self, date_display: str, *, has_creators: bool) -> None:
        self.ensure_period()
        if not has_creators:
            self.append(f" ({date_display}).")


def format_edition_apa(value: str) -> str:
    """Format an edition string in APA 7th style (e.g. ``2nd ed.``, never ``2nd edn.``)."""
    return format_edition_value(value, suffix="ed.", clean_fn=clean_str)


def normalize_dashes_apa(value: str) -> str:
    """Normalize hyphens/dashes in numeric or Roman spans to en-dashes without expanding."""
    return normalize_page_ranges(value, dash=EN_DASH, expand=False)


def format_pages_apa(value: str) -> str:
    """Normalize bibliographic page ranges to APA 7th expanded en-dash ranges without ``p.``/``pp.``."""
    text = _PAGE_LABEL_PREFIX.sub("", clean_str(value)).strip()
    if not text:
        return ""
    return normalize_page_ranges(text, dash=EN_DASH, expand=True)


def format_version_apa(value: str, *, allow_verbatim_non_numeric: bool = True) -> str:
    """Format a version string for APA 7th: prepend ``Version `` for numeric/semver tokens."""
    return format_version_value(
        value,
        prefix_word="Version",
        strip_upper_v=False,
        allow_verbatim_non_numeric=allow_verbatim_non_numeric,
        clean_fn=clean_str,
    )


def date_sort_group(date: PartialDate | None) -> int:
    """APA 7th ``date-sort-group`` (``apa.csl``): 0 = n.d., 1 = dated, 2 = in press / forthcoming."""
    if date is None or date.status == "no_date":
        return 0
    if date.status in {"in_press", "forthcoming"}:
        return 2
    if date.year is not None or clean_str(date.raw):
        return 1
    return 0


def base_year_label(date: PartialDate | None, missing_year: str = "n.d.") -> str:
    """Return base year/status text without disambiguation suffix."""
    return base_year_label_common(date, missing_year, range_dash=EN_DASH, clean_fn=clean_str)


def attach_year_suffix(base: str, suffix: str) -> str:
    """Attach APA 7th disambiguation letter: ``2020a`` / ``731a`` vs ``n.d.-a`` / ``in press-a``."""
    if not suffix:
        return base
    if _NUMERIC_YEAR.fullmatch(base):
        return f"{base}{suffix}"
    return f"{base}-{suffix}"


def format_original_date_apa(date: PartialDate) -> str:
    prefix = "ca. " if date.circa else ""
    if date.end_year is not None and date.end_year != date.year:
        return f"{prefix}{date.year}{EN_DASH}{date.end_year}"
    return f"{prefix}{date.year}"


def format_season_apa(raw: str) -> str:
    cleaned = " ".join(clean_str(raw).split())
    if not cleaned:
        return ""
    titled = _SEASON_WORDS_RE.sub(lambda m: m.group(1).capitalize(), cleaned)
    if not _HAS_RANGE_DASH.search(titled):
        return titled
    return EN_DASH.join(part.strip() for part in _HAS_RANGE_DASH.split(titled))


def season_sort_month(raw: str) -> int:
    m = _SEASON_WORDS_RE.search(clean_str(raw))
    if m is None:
        return 0
    return _SEASON_SORT_MONTH.get(m.group(1).casefold(), 0)


def effective_bib_date_obj(card: SourceCard) -> PartialDate | None:
    """Choose the best date object for rendering (falling back to ``conference_date``)."""
    return effective_bib_date_obj_common(card, clean_fn=clean_str)


def uses_full_date_apa(card: SourceCard) -> bool:
    """True when APA 7th renders Month/Day/range in the bibliography date slot."""
    stype = normalize_source_type(card.source_type)
    if stype in _FULL_DATE_TYPES:
        return True
    if is_unpublished_conference(card):
        return True
    if is_ai_chat_software(card):
        return True
    return False


def _fmt_month_day(month: int, day: int | None) -> str:
    month_name = MONTH_NAMES[month - 1]
    if day is not None and 1 <= day <= 31:
        return f"{month_name} {day}"
    return month_name


def format_bib_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Format the parenthesized date content for an APA 7th reference entry."""
    date = effective_bib_date_obj(card)
    base = attach_year_suffix(base_year_label(date, missing_year), year_suffix)
    if not (
        uses_full_date_apa(card)
        and date is not None
        and date.year is not None
        and date.status in {"published", "advance_online"}
    ):
        return base
    same_year = date.end_year is None or date.end_year == date.year
    if date.month is not None and 1 <= date.month <= 12:
        start_md = _fmt_month_day(date.month, date.day)
        if not same_year and date.end_year is not None:
            prefix = "ca. " if date.circa else ""
            start_full = f"{prefix}{date.year}, {start_md}"
            end_yr = attach_year_suffix(str(date.end_year), year_suffix)
            if date.end_month is not None and 1 <= date.end_month <= 12:
                return (
                    f"{start_full}{EN_DASH}{end_yr}, {_fmt_month_day(date.end_month, date.end_day)}"
                )
            return f"{start_full}{EN_DASH}{end_yr}"
        has_end_month = (
            same_year
            and date.end_month is not None
            and 1 <= date.end_month <= 12
            and date.end_month != date.month
        )
        if has_end_month and date.end_month is not None:
            end_md = (
                _fmt_month_day(date.end_month, date.end_day)
                if (date.day is not None and 1 <= date.day <= 31)
                else MONTH_NAMES[date.end_month - 1]
            )
            return f"{base}, {start_md}{EN_DASH}{end_md}"
        if (
            date.day is not None
            and 1 <= date.day <= 31
            and same_year
            and date.end_day is not None
            and 1 <= date.end_day <= 31
            and date.end_day != date.day
        ):
            return f"{base}, {MONTH_NAMES[date.month - 1]} {date.day}{EN_DASH}{date.end_day}"
        return f"{base}, {start_md}"
    season = format_season_apa(date.season or "")
    return f"{base}, {season}" if season else base


def format_accessed_date_us(date: PartialDate | None) -> str:
    """Format an accessed/retrieval date in US APA 7th form (e.g. ``May 14, 2020``)."""
    return format_accessed_date_common(date, us_style=True, clean_fn=clean_str)


def date_sort_key(card: SourceCard, missing_year: str = "n.d.") -> tuple[int, int, int, int, str]:
    """APA 7th date sort key: n.d. (0) < chronological dated (1) < in press / forthcoming (2)."""
    date = effective_bib_date_obj(card)
    group = date_sort_group(date)
    if group == 0 or date is None:
        legal_year = extract_legal_sort_year(card, clean_fn=clean_str)
        return (1, legal_year, 0, 0, "") if legal_year is not None else (0, 0, 0, 0, "")
    if group == 2:
        return (2, 999_999, 0, 0, base_year_label(date, missing_year).casefold())
    year_val = (
        date.year if date.year is not None else (extract_raw_sort_year(clean_str(date.raw)) or 0)
    )
    if uses_full_date_apa(card):
        month_val = (
            date.month
            if date.month is not None
            else (season_sort_month(date.season) if date.season else 0)
        )
        day_val = date.day if date.day is not None else 0
    else:
        month_val = 0
        day_val = 0
    return (1, year_val, month_val, day_val, "")


def combined_title(card: SourceCard) -> str:
    return _combined_title(card, clean_fn=clean_str)


def format_work_title_sentence(card: SourceCard) -> str:
    """Format work title in APA 7th sentence case, preserving ``parsed_reference`` provenance."""
    raw = combined_title(card)
    if not raw:
        return ""
    return format_title(
        raw,
        target_casing="sentence",
        current_casing=card.title_casing,
        provenance=title_provenance(card),
    )


def format_container_title(card: SourceCard, *, target_casing: str) -> str:
    """Format container/journal/book title cleanly while protecting ``parsed_reference``."""
    raw = strip_stray_trailing_period(sanitize_text_field(clean_str(card.container_title)))
    if not raw:
        return ""
    if target_casing == "title":
        return format_title(
            raw,
            target_casing="title",
            current_casing="raw",
            provenance=container_provenance(card),
        )
    return format_title(
        raw,
        target_casing="sentence",
        current_casing="raw",
        provenance=container_provenance(card),
    )


def display_doi(raw_doi: str) -> str:
    """Validate DOI via ``canonical_doi`` while preserving original suffix casing for display."""
    return _display_doi(raw_doi, clean_fn=clean_str)


def format_doi_or_url_apa(card: SourceCard) -> str:
    """Format APA 7th DOI or URL element (NO trailing period, NO ``Available at:``).

    Prints ``Retrieved <Month Day, Year>, from <URL>`` ONLY when ``card.is_dynamic_web``
    is ``True`` and ``card.accessed_date`` is present.
    """
    doi = display_doi(card.doi)
    if doi:
        return f"https://doi.org/{doi}"

    url = canonical_url(card.url)
    if url:
        if card.is_dynamic_web:
            accessed = format_accessed_date_us(card.accessed_date)
            if accessed:
                return f"Retrieved {accessed}, from {url}"
        return url

    if normalize_source_type(card.source_type) == SourceType.PREPRINT:
        arxiv = normalize_arxiv_id(card.arxiv_id)
        if arxiv:
            return f"https://arxiv.org/abs/{arxiv}"
    return ""


def append_doi_or_url_apa(builder: RunBuilder, card: SourceCard) -> None:
    """Append APA 7th DOI or URL element without a trailing period."""
    doi_or_url = format_doi_or_url_apa(card)
    if doi_or_url:
        builder.space_if_needed()
        builder.append(doi_or_url)


def append_standard_author_and_date(
    builder: RunBuilder,
    card: SourceCard,
    *,
    date_display: str,
    style: Mapping[str, Any],
) -> bool:
    """Emit standard APA creators + (Date). Returns True if creators were present."""
    creators, role_label = primary_creators(card)
    if not creators:
        return False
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
    return True


def sole_org_author_name(card: SourceCard) -> str:
    """Return the sole author name ONLY for an organisation or literal-only corporate author."""
    creators, _role = primary_creators(card)
    if len(creators) != 1:
        return ""
    sole = creators[0]
    if sole.is_organisation:
        return group_display_name(sole)
    if (
        clean_str(sole.literal)
        and not clean_str(sole.family)
        and not clean_str(sole.given)
        and not sole.is_mononym
        and not sole.static_ordering
    ):
        return clean_str(sole.literal)
    return ""


def parent_organisation_name(card: SourceCard) -> str:
    """Return the parent organisation of a sole group author for the APA 7th publisher slot."""
    creators, _role = primary_creators(card)
    if len(creators) != 1:
        return ""
    sole = creators[0]
    if not sole.is_organisation:
        return ""
    parent = clean_str(sole.parent_organisation)
    if not parent or same_entity(group_display_name(sole), parent):
        return ""
    return parent


def format_article_number_apa(value: str) -> str:
    cleaned = _ARTICLE_PREFIX.sub("", clean_str(value)).strip()
    if not cleaned:
        return ""
    return f"Article {cleaned}"


def format_book_volume_apa(raw_volume: str) -> str:
    """Format book/chapter/report volume as ``Vol. 2`` or ``Vols. 1–2``."""
    vol = _VOLUME_PREFIX.sub("", clean_str(raw_volume)).strip()
    if not vol:
        return ""
    normalized = normalize_dashes_apa(vol)
    is_plural = (
        EN_DASH in normalized
        or "," in normalized
        or "&" in normalized
        or bool(re.search(r"\band\b", normalized, re.IGNORECASE))
    )
    return f"Vols. {normalized}" if is_plural else f"Vol. {normalized}"


def format_sentence_volume_title(card: SourceCard) -> str:
    vol_title = clean_str(card.volume_title)
    if not vol_title:
        return ""
    cased = format_title(
        vol_title,
        target_casing="sentence",
        current_casing=card.title_casing,
        provenance=card.field_provenance.get("volume_title") or title_provenance(card),
    )
    return strip_stray_trailing_period(cased)


def append_translated_title(builder: RunBuilder, card: SourceCard) -> None:
    """Append user-supplied roman ``[Translated Title]`` immediately after title (APA §9.38)."""
    append_translated_title_common(builder, card, sanitize=True, clean_fn=clean_str)


def append_stacked_brackets(
    builder: RunBuilder,
    card: SourceCard,
    *,
    default_genre: str = "",
) -> None:
    """Append deduplicated stacked bracketed descriptors + genre (``[Image attached] [Post]``)."""
    for label in collect_bracket_labels(
        card.descriptors, card.genre, default_label=default_genre, clean_fn=clean_str
    ):
        builder.space_if_needed()
        builder.append(f"[{label}]")


def append_publisher(
    builder: RunBuilder,
    card: SourceCard,
    publisher_name: str,
    *,
    include_parent_org: bool = True,
) -> None:
    sole_org = sole_org_author_name(card)
    parent_org = parent_organisation_name(card)
    pub = sanitize_text_field(clean_str(publisher_name), max_len=300)
    if pub and same_entity(sole_org, pub):
        pub = ""
    parts: list[str] = []
    if include_parent_org and parent_org:
        parts.append(parent_org)
    if pub and not same_entity(parent_org, pub):
        parts.append(pub)
    if not parts:
        return
    builder.space_if_needed()
    builder.append("; ".join(parts))
    builder.ensure_period()


def append_journal_source(builder: RunBuilder, card: SourceCard) -> None:
    journal = format_container_title(card, target_casing="title")
    vol = _VOLUME_PREFIX.sub("", clean_str(card.volume)).strip()
    issue = clean_issue_value(clean_str(card.issue))
    suppl = clean_str(card.supplement)
    article_num = format_article_number_apa(card.article_number)
    pages = format_pages_apa(card.pages)

    has_serial_any = False

    def _serial_sep() -> None:
        if has_serial_any:
            builder.append(", ")
        else:
            builder.space_if_needed()

    if journal:
        builder.space_if_needed()
        builder.append(journal, italic=True)
        has_serial_any = True

    if vol or issue or suppl:
        _serial_sep()
        if vol:
            builder.append(vol, italic=True)
        paren_parts: list[str] = []
        if issue:
            paren_parts.append(issue)
        if suppl:
            cleaned_suppl = _SUPPL_PREFIX.sub("", suppl).strip()
            paren_parts.append(f"Suppl. {cleaned_suppl}" if cleaned_suppl else suppl)
        if paren_parts:
            builder.append(f"({', '.join(paren_parts)})")
        has_serial_any = True

    locator_piece = article_num or pages
    if locator_piece:
        _serial_sep()
        builder.append(locator_piece)
        has_serial_any = True

    if has_serial_any:
        builder.ensure_period()

    if (
        card.published_date is not None
        and card.published_date.status == "advance_online"
        and not (vol or issue or pages or article_num)
    ):
        builder.space_if_needed()
        builder.append("Advance online publication.")


def append_book_chapter_source(builder: RunBuilder, card: SourceCard) -> None:
    book_title = strip_stray_trailing_period(format_container_title(card, target_casing="sentence"))
    editors_str = format_natural_contributors_list(card.editors)
    ed_label = "Ed." if len(card.editors) == 1 else "Eds."
    vol_title = format_sentence_volume_title(card)

    if book_title or editors_str:
        builder.space_if_needed()
        builder.append("In ")
        if editors_str:
            if book_title:
                builder.append(f"{editors_str} ({ed_label}), ")
            else:
                builder.append(f"{editors_str} ({ed_label})")
        if book_title:
            if vol_title:
                vol_lbl = format_book_volume_apa(card.volume)
                vol_seg = f"{vol_lbl}. {vol_title}" if vol_lbl else vol_title
                sep = " " if book_title[-1] in ":?!" else ": "
                builder.append(f"{book_title}{sep}{vol_seg}", italic=True)
            else:
                builder.append(book_title, italic=True)
        id_parts: list[str] = []
        ed = format_edition_apa(card.edition)
        if ed:
            id_parts.append(ed)
        if not vol_title:
            vol_lbl = format_book_volume_apa(card.volume)
            if vol_lbl:
                id_parts.append(vol_lbl)
        article_num = format_article_number_apa(card.article_number)
        if article_num:
            id_parts.append(article_num)
        pages = format_pages_apa(card.pages)
        if pages:
            p_lbl = page_prefix(pages.replace(EN_DASH, "-"), single="p.", plural="pp.")
            id_parts.append(f"{p_lbl} {pages}")
        if id_parts:
            builder.append(f" ({', '.join(id_parts)})")
        builder.ensure_period()
