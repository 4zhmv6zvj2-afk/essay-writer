"""Reference-list, date, locator, and title formatting for APA 7th Edition."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from camp_cite.casing import format_title
from camp_cite.identifiers import canonical_doi, canonical_url, normalize_arxiv_id
from camp_cite.model import (
    FieldProvenance,
    Locator,
    PartialDate,
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.pages import page_prefix
from camp_cite.styles.apa7._authors import (
    apa_sort_text,
    clean_str,
    format_natural_contributors_list,
    format_reference_authors,
    group_display_name,
    primary_creators,
    single_author_sort_key,
    strip_leading_article,
)

_EN_DASH = "\u2013"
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

_NUMERIC_YEAR = re.compile(r"^(?:ca\.\s+)?\d{1,4}(?:\u2013\d{1,4})?$")
_RAW_FOUR_DIGIT_YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)", re.ASCII)
_RAW_SHORT_YEAR_RE = re.compile(r"(?<!\d)(\d{1,3})(?!\d)", re.ASCII)
_PAGE_LABEL_PREFIX = re.compile(r"^pp?\.\s*+", re.IGNORECASE)
_PAGE_RANGE_SEP = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)(?![A-Za-z0-9])",
    re.ASCII,
)
_HAS_RANGE_DASH = re.compile(r"[-\u2010\u2011\u2012\u2013\u2014]")
_ORDINAL_EDITION = re.compile(
    r"^(\d{1,4})(st|nd|rd|th)(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE | re.ASCII,
)
_NUMERIC_EDITION = re.compile(
    r"^(\d{1,4})(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE | re.ASCII,
)
_ARTICLE_PREFIX = re.compile(r"^article\s*+(?:no\.?|number)?\s*+[:.]?\s*+", re.IGNORECASE)
_VOLUME_PREFIX = re.compile(r"^(?:volumes?|vols?)(?:\.\s*+|\s++)", re.IGNORECASE)
_SUPPL_PREFIX = re.compile(r"^suppl(?:ement)?\.?\s*+", re.IGNORECASE)
_DOI_STRIP_URL = re.compile(
    r"^(?:https?://)?(?:dx\.)?doi\.org(?::(?:80|443))?/",
    re.IGNORECASE,
)
_DOI_STRIP_LABEL = re.compile(r"^doi:\s*+", re.IGNORECASE)
_REPORT_FULL_PREFIX = re.compile(
    r"^(?:report|technical|working|policy|publication|brief|issue)\b",
    re.IGNORECASE,
)
_REPORT_NO_PREFIX = re.compile(r"^(?:no\.?|number)\s*+", re.IGNORECASE)
_PUB_NO_PREFIX = re.compile(r"^(?:publication\s++)?(?:no\.?|number)\s*+", re.IGNORECASE)
_CLOSING_QUOTES = "\"'\u201d\u2019"
_TITLE_ABBREV_END = re.compile(
    r"(?:^|[\s(\[\"'“‘])(?:(?:[A-Za-z]\.){2,}|Ph\.D\.|et\s++al\.|etc\.|Inc\.|Ltd\.|Corp\.|Jr\.|Sr\.)$",
    re.IGNORECASE,
)
_SEASON_WORDS_RE = re.compile(r"\b(spring|summer|fall|autumn|winter)\b", re.IGNORECASE)
_SEASON_SORT_MONTH: dict[str, int] = {
    "spring": 3,
    "summer": 6,
    "fall": 9,
    "autumn": 9,
    "winter": 12,
}
_BLOG_TYPE_ALIASES: frozenset[str] = frozenset({"post-weblog", "blog", "blog_post", "weblog"})
_MANUSCRIPT_TYPE_ALIASES: frozenset[str] = frozenset({"manuscript"})
_LEADING_INT_RE = re.compile(r"^(\d{1,12})(?!\d)", re.ASCII)

CORE_SUPPORTED_SOURCE_TYPES: frozenset[SourceType] = frozenset(
    {
        SourceType.JOURNAL_ARTICLE,
        SourceType.BOOK,
        SourceType.BOOK_CHAPTER,
        SourceType.REPORT,
        SourceType.THESIS,
        SourceType.WEBPAGE,
        SourceType.NEWS_ARTICLE,
        SourceType.PREPRINT,
        SourceType.OTHER,
    }
)

RESERVED_SOURCE_TYPES: frozenset[SourceType] = frozenset(
    {
        SourceType.CONFERENCE_PAPER,
        SourceType.DATASET,
        SourceType.SOFTWARE,
        SourceType.LEGISLATION,
        SourceType.CASE_LAW,
        SourceType.STANDARD,
        SourceType.AUDIOVISUAL,
    }
)

_TYPE_ALIASES: dict[str, SourceType] = {
    "journal_article": SourceType.JOURNAL_ARTICLE,
    "article-journal": SourceType.JOURNAL_ARTICLE,
    "journal-article": SourceType.JOURNAL_ARTICLE,
    "journal": SourceType.JOURNAL_ARTICLE,
    "book": SourceType.BOOK,
    "classic": SourceType.BOOK,
    "book_chapter": SourceType.BOOK_CHAPTER,
    "chapter": SourceType.BOOK_CHAPTER,
    "book-chapter": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "report": SourceType.REPORT,
    "thesis": SourceType.THESIS,
    "dissertation": SourceType.THESIS,
    "webpage": SourceType.WEBPAGE,
    "website": SourceType.WEBPAGE,
    "post-weblog": SourceType.WEBPAGE,
    "blog": SourceType.WEBPAGE,
    "news_article": SourceType.NEWS_ARTICLE,
    "article-newspaper": SourceType.NEWS_ARTICLE,
    "newspaper": SourceType.NEWS_ARTICLE,
    "article-magazine": SourceType.NEWS_ARTICLE,
    "magazine": SourceType.NEWS_ARTICLE,
    "preprint": SourceType.PREPRINT,
    "manuscript": SourceType.PREPRINT,
    "other": SourceType.OTHER,
    "": SourceType.OTHER,
    "conference_paper": SourceType.CONFERENCE_PAPER,
    "paper-conference": SourceType.CONFERENCE_PAPER,
    "dataset": SourceType.DATASET,
    "software": SourceType.SOFTWARE,
    "legislation": SourceType.LEGISLATION,
    "case_law": SourceType.CASE_LAW,
    "legal_case": SourceType.CASE_LAW,
    "standard": SourceType.STANDARD,
    "audiovisual": SourceType.AUDIOVISUAL,
}

_FULL_DATE_TYPES: frozenset[SourceType] = frozenset(
    {
        SourceType.WEBPAGE,
        SourceType.NEWS_ARTICLE,
    }
)

_STANDALONE_TITLE_TYPES: frozenset[SourceType] = frozenset(
    {
        SourceType.BOOK,
        SourceType.REPORT,
        SourceType.THESIS,
        SourceType.WEBPAGE,
        SourceType.PREPRINT,
    }
)


def normalize_source_type(raw_type: SourceType | str) -> SourceType:
    """Resolve canonical or CSL alias source types to ``SourceType``."""
    if isinstance(raw_type, SourceType):
        return raw_type
    key = clean_str(raw_type).casefold()
    return _TYPE_ALIASES.get(key, SourceType.OTHER)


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


def is_supported_source_type(raw_type: SourceType | str) -> bool:
    """True when APA 7th ships a CSL-verified template (or general ``other`` fallback)."""
    return normalize_source_type(raw_type) in CORE_SUPPORTED_SOURCE_TYPES


def merge_runs(runs: list[TextRun]) -> tuple[TextRun, ...]:
    """Coalesce adjacent runs sharing style flags and drop empty runs."""
    merged: list[TextRun] = []
    for run in runs:
        if not run.text:
            continue
        if merged and (
            merged[-1].italic == run.italic
            and merged[-1].bold == run.bold
            and merged[-1].superscript == run.superscript
            and merged[-1].small_caps == run.small_caps
        ):
            merged[-1] = TextRun(
                text=merged[-1].text + run.text,
                italic=run.italic,
                bold=run.bold,
                superscript=run.superscript,
                small_caps=run.small_caps,
            )
        else:
            merged.append(run)
    return tuple(merged)


class _RunBuilder:
    """Incremental styled-run accumulator with double-punctuation guards."""

    def __init__(self) -> None:
        self._runs: list[TextRun] = []

    def append(self, text: str, *, italic: bool = False) -> None:
        if text:
            self._runs.append(TextRun(text=text, italic=italic))

    def append_runs(self, runs: tuple[TextRun, ...]) -> None:
        for run in runs:
            if run.text:
                self._runs.append(run)

    @property
    def text(self) -> str:
        return "".join(r.text for r in self._runs)

    def ends_with_terminal_punct(self) -> bool:
        t = self.text.rstrip()
        if not t:
            return False
        if t[-1] in ".?!":
            return True
        if len(t) >= 2 and t[-1] in _CLOSING_QUOTES and t[-2] in ".?!":
            return True
        return False

    def ensure_period(self) -> None:
        if self._runs and not self.ends_with_terminal_punct():
            self.append(".")

    def space_if_needed(self) -> None:
        if self._runs and not self.text.endswith(" "):
            self.append(" ")

    def build(self) -> StyledText:
        return StyledText(merge_runs(self._runs))


def _ordinal_suffix(number: int) -> str:
    if 11 <= (number % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def format_edition_apa(value: str) -> str:
    """Format an edition string in APA 7th style (e.g. ``2nd ed.``, never ``2nd edn.``)."""
    text = clean_str(value)
    if not text:
        return ""
    ordinal = _ORDINAL_EDITION.fullmatch(text)
    if ordinal is not None:
        return f"{ordinal.group(1)}{ordinal.group(2).lower()} ed."
    numeric = _NUMERIC_EDITION.fullmatch(text)
    if numeric is not None:
        num = int(numeric.group(1))
        if num >= 1:
            return f"{num}{_ordinal_suffix(num)} ed."
    return text


def _expand_numeric_page_range(start: str, end: str) -> str:
    """Expand abbreviated Arabic page ranges per CSL ``page-range-format="expanded"``."""
    if not (start.isascii() and start.isdigit() and end.isascii() and end.isdigit()):
        return end
    if len(end) < len(start):
        candidate = start[: len(start) - len(end)] + end
        if candidate > start:
            return candidate
    return end


def _normalize_dashes_apa(value: str) -> str:
    """Normalize hyphens/dashes in numeric or Roman spans to en-dashes without expanding."""
    return _PAGE_RANGE_SEP.sub(rf"\1{_EN_DASH}\2", value)


def format_pages_apa(value: str) -> str:
    """Normalize bibliographic page ranges to APA 7th expanded en-dash ranges without ``p.``/``pp.``."""
    text = _PAGE_LABEL_PREFIX.sub("", clean_str(value)).strip()
    if not text:
        return ""

    def _replace_range(match: re.Match[str]) -> str:
        start, end = match.group(1), match.group(2)
        return f"{start}{_EN_DASH}{_expand_numeric_page_range(start, end)}"

    return _PAGE_RANGE_SEP.sub(_replace_range, text)


def format_locator_apa(locator: Locator | None) -> str:
    """Format an in-text locator per APA 7th (en-dashes in ranges, capitalized Chapter/Section/Table/Figure)."""
    if locator is None:
        return ""
    val = clean_str(locator.value)
    end = clean_str(locator.end_value) if locator.end_value is not None else ""
    raw = clean_str(locator.raw)

    if locator.kind == "page":
        if end:
            return f"pp. {val}{_EN_DASH}{_expand_numeric_page_range(val, end)}" if val else ""
        if not val:
            return ""
        formatted_val = format_pages_apa(val)
        is_plural = ("," in formatted_val) or (_EN_DASH in formatted_val)
        return f"{'pp.' if is_plural else 'p.'} {formatted_val}"

    if locator.kind == "page_range":
        if end:
            return f"pp. {val}{_EN_DASH}{_expand_numeric_page_range(val, end)}" if val else ""
        if raw:
            body = format_pages_apa(raw)
            return f"pp. {body}" if body else ""
        return f"pp. {format_pages_apa(val)}" if val else ""

    if locator.kind == "timestamp":
        if end:
            return f"{val}{_EN_DASH}{end}"
        return val

    if locator.kind == "other":
        return raw or val

    labels: dict[str, tuple[str, str]] = {
        "paragraph": ("para.", "paras."),
        "chapter": ("Chapter", "Chapters"),
        "section": ("Section", "Sections"),
        "table": ("Table", "Tables"),
        "figure": ("Figure", "Figures"),
        "line": ("line", "lines"),
        "statute_section": ("\u00a7", "\u00a7\u00a7"),
    }
    single_lbl, plural_lbl = labels.get(locator.kind, ("", ""))
    is_plural = bool(end) or ("," in val) or bool(_HAS_RANGE_DASH.search(val))
    label = plural_lbl if is_plural else single_lbl
    body = f"{val}{_EN_DASH}{end}" if end else _normalize_dashes_apa(val)
    if not body:
        return ""
    return f"{label} {body}".strip()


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
    if date is None or date.status == "no_date":
        return missing_year
    if date.status == "in_press":
        return "in press"
    if date.status == "forthcoming":
        return "forthcoming"
    if date.year is not None:
        prefix = "ca. " if date.circa else ""
        if date.end_year is not None and date.end_year != date.year:
            return f"{prefix}{date.year}{_EN_DASH}{date.end_year}"
        return f"{prefix}{date.year}"
    raw = clean_str(date.raw)
    return raw or missing_year


def attach_year_suffix(base: str, suffix: str) -> str:
    """Attach APA 7th disambiguation letter: ``2020a`` / ``731a`` vs ``n.d.-a`` / ``in press-a``."""
    if not suffix:
        return base
    if _NUMERIC_YEAR.fullmatch(base):
        return f"{base}{suffix}"
    return f"{base}-{suffix}"


def _format_original_date_apa(date: PartialDate) -> str:
    prefix = "ca. " if date.circa else ""
    if date.end_year is not None and date.end_year != date.year:
        return f"{prefix}{date.year}{_EN_DASH}{date.end_year}"
    return f"{prefix}{date.year}"


def format_in_text_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Format the date portion of an APA 7th in-text citation (supports ``original_date``)."""
    current = attach_year_suffix(base_year_label(card.published_date, missing_year), year_suffix)
    if card.original_date is not None and card.original_date.year is not None:
        return f"{_format_original_date_apa(card.original_date)}/{current}"
    return current


def _format_season_apa(raw: str) -> str:
    cleaned = " ".join(clean_str(raw).split())
    if not cleaned:
        return ""
    titled = _SEASON_WORDS_RE.sub(lambda m: m.group(1).capitalize(), cleaned)
    if not _HAS_RANGE_DASH.search(titled):
        return titled
    return _EN_DASH.join(part.strip() for part in _HAS_RANGE_DASH.split(titled))


def _season_sort_month(raw: str) -> int:
    m = _SEASON_WORDS_RE.search(clean_str(raw))
    if m is None:
        return 0
    return _SEASON_SORT_MONTH.get(m.group(1).casefold(), 0)


def format_bib_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Format the parenthesized date content for an APA 7th reference entry."""
    date = card.published_date
    base = attach_year_suffix(base_year_label(date, missing_year), year_suffix)
    stype = normalize_source_type(card.source_type)
    if (
        stype in _FULL_DATE_TYPES
        and date is not None
        and date.year is not None
        and date.status in {"published", "advance_online"}
    ):
        same_year = date.end_year is None or date.end_year == date.year
        if date.month is not None and 1 <= date.month <= 12:
            month_name = _MONTH_NAMES[date.month - 1]
            has_end_month = (
                same_year
                and date.end_month is not None
                and 1 <= date.end_month <= 12
                and date.end_month != date.month
            )
            end_month_name = (
                _MONTH_NAMES[date.end_month - 1]
                if has_end_month and date.end_month is not None
                else ""
            )
            if date.day is not None and 1 <= date.day <= 31:
                if has_end_month:
                    if date.end_day is not None and 1 <= date.end_day <= 31:
                        return f"{base}, {month_name} {date.day}{_EN_DASH}{end_month_name} {date.end_day}"
                    return f"{base}, {month_name} {date.day}{_EN_DASH}{end_month_name}"
                if (
                    same_year
                    and date.end_day is not None
                    and 1 <= date.end_day <= 31
                    and date.end_day != date.day
                ):
                    return f"{base}, {month_name} {date.day}{_EN_DASH}{date.end_day}"
                return f"{base}, {month_name} {date.day}"
            if has_end_month:
                return f"{base}, {month_name}{_EN_DASH}{end_month_name}"
            return f"{base}, {month_name}"
        season = _format_season_apa(date.season or "")
        if season:
            return f"{base}, {season}"
    return base


def format_accessed_date_us(date: PartialDate | None) -> str:
    """Format an accessed/retrieval date in US APA 7th form (e.g. ``May 14, 2020``)."""
    if date is None:
        return ""
    if date.year is not None:
        if date.month is not None and 1 <= date.month <= 12:
            month_name = _MONTH_NAMES[date.month - 1]
            if date.day is not None and 1 <= date.day <= 31:
                return f"{month_name} {date.day}, {date.year}"
            return f"{month_name} {date.year}"
        return str(date.year)
    return clean_str(date.raw)


def date_sort_key(card: SourceCard, missing_year: str = "n.d.") -> tuple[int, int, int, int, str]:
    """APA 7th date sort key: n.d. (0) < chronological dated (1) < in press / forthcoming (2)."""
    date = card.published_date
    group = date_sort_group(date)
    if group == 0 or date is None:
        return (0, 0, 0, 0, "")
    if group == 2:
        return (2, 999_999, 0, 0, base_year_label(date, missing_year).casefold())
    if date.year is not None:
        year_val = date.year
    else:
        raw_date = clean_str(date.raw)
        raw_m = _RAW_FOUR_DIGIT_YEAR_RE.search(raw_date) or _RAW_SHORT_YEAR_RE.search(raw_date)
        year_val = int(raw_m.group(1)) if raw_m is not None else 0
    stype = normalize_source_type(card.source_type)
    if stype in _FULL_DATE_TYPES:
        if date.month is not None:
            month_val = date.month
        elif date.season:
            month_val = _season_sort_month(date.season)
        else:
            month_val = 0
        day_val = date.day if date.day is not None else 0
    else:
        month_val = 0
        day_val = 0
    return (1, year_val, month_val, day_val, "")


def _strip_stray_trailing_period(text: str) -> str:
    """Strip a stray sentence period from an input title while preserving abbreviations and ellipses."""
    s = text.strip()
    if not s or not s.endswith(".") or s.endswith(".."):
        return s
    if _TITLE_ABBREV_END.search(s):
        return s
    return s[:-1].rstrip()


def _combined_title(card: SourceCard) -> str:
    title = _strip_stray_trailing_period(clean_str(card.title))
    subtitle = _strip_stray_trailing_period(clean_str(card.subtitle))
    if title and subtitle and not fold_sort_text(title).endswith(fold_sort_text(subtitle)):
        sep = " " if title[-1] in ":?!" else ": "
        return f"{title}{sep}{subtitle}"
    return title


def _title_provenance(card: SourceCard) -> FieldProvenance | str | None:
    return card.field_provenance.get("title")


def _container_provenance(card: SourceCard) -> FieldProvenance | str | None:
    return card.field_provenance.get("container_title")


def format_work_title_sentence(card: SourceCard) -> str:
    """Format work title in APA 7th sentence case, preserving ``parsed_reference`` provenance."""
    raw = _combined_title(card)
    if not raw:
        return ""
    return format_title(
        raw,
        target_casing="sentence",
        current_casing=card.title_casing,
        provenance=_title_provenance(card),
    )


def format_container_title(card: SourceCard, *, target_casing: str) -> str:
    """Format container/journal/book title cleanly while protecting ``parsed_reference``."""
    raw = _strip_stray_trailing_period(clean_str(card.container_title))
    if not raw:
        return ""
    if target_casing == "title":
        return format_title(
            raw,
            target_casing="title",
            current_casing="raw",
            provenance=_container_provenance(card),
        )
    return format_title(
        raw,
        target_casing="sentence",
        current_casing="raw",
        provenance=_container_provenance(card),
    )


def is_standalone_work(card: SourceCard) -> bool:
    """True when the work's title is italicized in APA 7th (books, reports, theses, webpages, preprints)."""
    if is_blog_post(card):
        return False
    stype = normalize_source_type(card.source_type)
    if stype in _STANDALONE_TITLE_TYPES:
        return True
    if stype in {SourceType.JOURNAL_ARTICLE, SourceType.BOOK_CHAPTER, SourceType.NEWS_ARTICLE}:
        return False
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
        provenance=_title_provenance(card),
    )
    cased = cased.rstrip(".")
    if is_standalone_work(card):
        return ((TextRun(cased, italic=True),), False)
    return ((TextRun(cased, italic=False),), True)


def title_sort_key(card: SourceCard) -> str:
    """APA 7th title sort key ignoring leading ``a``/``an``/``the`` and apostrophes."""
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


def _display_doi(raw_doi: str) -> str:
    """Validate DOI via ``canonical_doi`` while preserving original suffix casing for display."""
    if not canonical_doi(raw_doi):
        return ""
    cleaned = clean_str(raw_doi)
    while cleaned:
        updated = _DOI_STRIP_LABEL.sub("", _DOI_STRIP_URL.sub("", cleaned)).strip().rstrip(".")
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def format_doi_or_url_apa(card: SourceCard) -> str:
    """Format APA 7th DOI or URL element (NO trailing period, NO ``Available at:``).

    Prints ``Retrieved <Month Day, Year>, from <URL>`` ONLY when ``card.is_dynamic_web``
    is ``True`` and ``card.accessed_date`` is present.
    """
    doi = _display_doi(card.doi)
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


def _same_entity(author_text: str, publisher_or_site: str) -> bool:
    """True when publisher/site name duplicates the sole author name (APA 7th 9.29 & 9.33)."""
    if not author_text or not publisher_or_site:
        return False
    return fold_sort_text(author_text.rstrip(".")) == fold_sort_text(publisher_or_site.rstrip("."))


def _sole_org_author_name(card: SourceCard) -> str:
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


def _parent_organisation_name(card: SourceCard) -> str:
    """Return the parent organisation of a sole group author for the APA 7th publisher slot."""
    creators, _role = primary_creators(card)
    if len(creators) != 1:
        return ""
    sole = creators[0]
    if not sole.is_organisation:
        return ""
    parent = clean_str(sole.parent_organisation)
    if not parent or _same_entity(group_display_name(sole), parent):
        return ""
    return parent


def _format_article_number_apa(value: str) -> str:
    cleaned = _ARTICLE_PREFIX.sub("", clean_str(value)).strip()
    if not cleaned:
        return ""
    return f"Article {cleaned}"


def _format_book_volume_apa(raw_volume: str) -> str:
    """Format book/chapter/report volume as ``Vol. 2`` or ``Vols. 1–2``."""
    vol = _VOLUME_PREFIX.sub("", clean_str(raw_volume)).strip()
    if not vol:
        return ""
    normalized = _normalize_dashes_apa(vol)
    is_plural = (
        _EN_DASH in normalized
        or "," in normalized
        or "&" in normalized
        or bool(re.search(r"\band\b", normalized, re.IGNORECASE))
    )
    return f"Vols. {normalized}" if is_plural else f"Vol. {normalized}"


def _format_sentence_volume_title(card: SourceCard) -> str:
    vol_title = clean_str(card.volume_title)
    if not vol_title:
        return ""
    cased = format_title(
        vol_title,
        target_casing="sentence",
        current_casing=card.title_casing,
        provenance=card.field_provenance.get("volume_title") or _title_provenance(card),
    )
    return _strip_stray_trailing_period(cased)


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
    genre = clean_str(card.genre) or clean_str(default_genre)
    if not genre:
        return
    genre = genre[0].upper() + genre[1:]
    builder.append(f" [{genre}]")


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
    vol_lbl = _format_book_volume_apa(card.volume) if not clean_str(card.volume_title) else ""
    if vol_lbl:
        mono_parts.append(vol_lbl)
    series = _strip_stray_trailing_period(clean_str(card.collection_title))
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
        vol_lbl = _format_book_volume_apa(card.volume)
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
    vol_title = _format_sentence_volume_title(card)
    if vol_title:
        vol_lbl = _format_book_volume_apa(card.volume)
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
    title = (
        clean_str(card.title)
        if stype in RESERVED_SOURCE_TYPES
        else format_work_title_sentence(card)
    )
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
        elif stype in RESERVED_SOURCE_TYPES:
            builder.append(title, italic=False)
        else:
            builder.append(title, italic=is_standalone_work(card))
            _append_genre_bracket(builder, card)
        builder.ensure_period()
        builder.append(f" ({date_display}).")
        return True

    builder.append(f"({date_display}).")
    return False


def _append_journal_source(builder: _RunBuilder, card: SourceCard) -> None:
    journal = format_container_title(card, target_casing="title")
    vol = _VOLUME_PREFIX.sub("", clean_str(card.volume)).strip()
    issue = clean_str(card.issue)
    suppl = clean_str(card.supplement)
    article_num = _format_article_number_apa(card.article_number)
    pages = format_pages_apa(card.pages)

    has_serial_any = False
    if journal:
        builder.space_if_needed()
        builder.append(journal, italic=True)
        has_serial_any = True

    if vol or issue or suppl:
        if has_serial_any:
            builder.append(", ")
        else:
            builder.space_if_needed()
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

    if article_num:
        if has_serial_any:
            builder.append(f", {article_num}")
        else:
            builder.space_if_needed()
            builder.append(article_num)
        has_serial_any = True
    elif pages:
        if has_serial_any:
            builder.append(f", {pages}")
        else:
            builder.space_if_needed()
            builder.append(pages)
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


def _append_book_chapter_source(builder: _RunBuilder, card: SourceCard) -> None:
    book_title = _strip_stray_trailing_period(
        format_container_title(card, target_casing="sentence")
    )
    editors_str = format_natural_contributors_list(card.editors)
    ed_label = "Ed." if len(card.editors) == 1 else "Eds."
    vol_title = _format_sentence_volume_title(card)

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
                vol_lbl = _format_book_volume_apa(card.volume)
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
            vol_lbl = _format_book_volume_apa(card.volume)
            if vol_lbl:
                id_parts.append(vol_lbl)
        pages = format_pages_apa(card.pages)
        if pages:
            p_lbl = page_prefix(pages.replace(_EN_DASH, "-"), single="p.", plural="pp.")
            id_parts.append(f"{p_lbl} {pages}")
        if id_parts:
            builder.append(f" ({', '.join(id_parts)})")
        builder.ensure_period()


def _append_publisher(builder: _RunBuilder, card: SourceCard, publisher_name: str) -> None:
    sole_org = _sole_org_author_name(card)
    parent_org = _parent_organisation_name(card)
    pub = clean_str(publisher_name)
    if pub and _same_entity(sole_org, pub):
        pub = ""
    parts: list[str] = []
    if parent_org:
        parts.append(parent_org)
    if pub and not _same_entity(parent_org, pub):
        parts.append(pub)
    if not parts:
        return
    builder.space_if_needed()
    builder.append("; ".join(parts))
    builder.ensure_period()


def _append_original_work_history(builder: _RunBuilder, card: SourceCard) -> None:
    if card.original_date is not None and card.original_date.year is not None:
        builder.space_if_needed()
        orig_date = _format_original_date_apa(card.original_date)
        orig_title = _strip_stray_trailing_period(clean_str(card.original_title))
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
            ) or _strip_stray_trailing_period(clean_str(card.publisher))
            if blog_name and not _same_entity(_sole_org_author_name(card), blog_name):
                builder.space_if_needed()
                builder.append(blog_name, italic=True)
                builder.ensure_period()
            parent_org = _parent_organisation_name(card)
            if parent_org and not _same_entity(parent_org, blog_name):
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

    elif stype in RESERVED_SOURCE_TYPES:
        # Safe non-inventing fallback for untemplated reserved types (flagged in plan.extra)
        if title and not title_used_as_author:
            builder.space_if_needed()
            builder.append(clean_str(card.title), italic=False)
            builder.ensure_period()
        _append_publisher(builder, card, card.publisher or card.institution or card.container_title)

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
