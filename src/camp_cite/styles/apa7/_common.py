"""Shared low-level formatting helpers for APA 7th Edition (one-way DAG leaf module).

Imports only stdlib, ``camp_cite.model``, ``camp_cite.coerce``, ``camp_cite.casing``,
``camp_cite.identifiers``, ``camp_cite.names``, ``camp_cite.pages``, and ``_authors``
so both ``_extended.py`` and ``_format.py`` can depend on it with zero cycles or mutual pairs.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from camp_cite.casing import format_title
from camp_cite.coerce import (
    normalize_source_type,
    sanitize_text_field,
    strip_control_and_bidi,
)
from camp_cite.identifiers import canonical_doi, canonical_url, normalize_arxiv_id
from camp_cite.model import (
    FieldProvenance,
    PartialDate,
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.pages import clean_issue_value, page_prefix
from camp_cite.styles.apa7._authors import (
    clean_str,
    format_natural_contributors_list,
    group_display_name,
    primary_creators,
)

EN_DASH: Final[str] = "\u2013"
MONTH_NAMES: Final[tuple[str, ...]] = (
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

_NUMERIC_YEAR: Final[re.Pattern[str]] = re.compile(r"^(?:ca\.\s+)?\d{1,4}(?:\u2013\d{1,4})?$")
_RAW_FOUR_DIGIT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{4})(?!\d)", re.ASCII)
_RAW_SHORT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{1,3})(?!\d)", re.ASCII)
_EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")
_PAGE_LABEL_PREFIX: Final[re.Pattern[str]] = re.compile(r"^pp?\.\s*+", re.IGNORECASE)
_PAGE_RANGE_SEP: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+[-\u2010\u2011\u2012\u2013\u2014]{1,2}\s*+([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)(?![A-Za-z0-9])",
    re.ASCII,
)
_HAS_RANGE_DASH: Final[re.Pattern[str]] = re.compile(r"[-\u2010\u2011\u2012\u2013\u2014]")
_ORDINAL_EDITION: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,4})(st|nd|rd|th)(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE | re.ASCII,
)
_NUMERIC_EDITION: Final[re.Pattern[str]] = re.compile(
    r"^(\d{1,4})(?:\s*+(?:edn\.?|ed\.?|edition))?$",
    re.IGNORECASE | re.ASCII,
)
_ARTICLE_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"^article\s*+(?:no\.?|number)?\s*+[:.]?\s*+", re.IGNORECASE
)
_VOLUME_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"^(?:volumes?|vols?)(?:\.\s*+|\s++)", re.IGNORECASE
)
_SUPPL_PREFIX: Final[re.Pattern[str]] = re.compile(r"^suppl(?:ement)?\.?\s*+", re.IGNORECASE)
_DOI_STRIP_URL: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://)?(?:dx\.)?doi\.org(?::(?:80|443))?/",
    re.IGNORECASE,
)
_DOI_STRIP_LABEL: Final[re.Pattern[str]] = re.compile(r"^doi:\s*+", re.IGNORECASE)
_CLOSING_QUOTES: Final[str] = "\"'\u201d\u2019"
_CLOSING_DOUBLE_QUOTES: Final[str] = '"\u201d'
_TITLE_ABBREV_END: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s(\[\"'“‘])(?:(?:[A-Za-z]\.){2,}|Ph\.D\.|et\s++al\.|etc\.|Inc\.|Ltd\.|Corp\.|Jr\.|Sr\.)$",
    re.IGNORECASE,
)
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
_LOWER_V_SEMVER_RE: Final[re.Pattern[str]] = re.compile(
    r"^v(\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?)$",
    re.ASCII,
)
_UPPER_V_OR_NUMERIC_VERSION_RE: Final[re.Pattern[str]] = re.compile(
    r"^V?\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?$",
    re.ASCII,
)
_LEADING_VERSION_WORD_RE: Final[re.Pattern[str]] = re.compile(r"^versions?\b", re.IGNORECASE)
_ONGOING_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(present|ongoing)$",
    re.IGNORECASE,
)
_CHAT_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\bchat\b", re.IGNORECASE)
_AI_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:ai|llm|generative)\b", re.IGNORECASE)

_AI_GENRE_HINTS: Final[tuple[str, ...]] = (
    "generative ai",
    "large language model",
    "llm",
    "ai chat",
    "ai model",
    "chatbot",
)
_AI_RAW_TYPE_ALIASES: Final[frozenset[str]] = frozenset({"llm", "generative_ai", "ai"})
_NON_AI_SOFTWARE_GENRES: Final[frozenset[str]] = frozenset(
    {"computer software", "computer program", "mobile app", "software", "app"}
)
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


def clean_genre_key(value: str) -> str:
    """Sanitize a genre/descriptor string before branch comparisons."""
    return sanitize_text_field(clean_str(value), max_len=120).strip("[]").strip().casefold()


def is_ai_chat_software(card: SourceCard) -> bool:
    """True when a ``software`` card explicitly represents a specific generative AI chat."""
    if normalize_source_type(card.source_type) != SourceType.SOFTWARE:
        return False
    candidates = [
        clean_genre_key(card.genre),
        *(clean_genre_key(d) for d in card.descriptors),
        clean_str(card.raw_source_type).casefold().replace("-", " ").replace("_", " "),
    ]
    for text in candidates:
        if text and _CHAT_WORD_RE.search(text) and _AI_WORD_RE.search(text):
            return True
    return False


def is_general_ai_tool(card: SourceCard) -> bool:
    """True when a ``software`` card represents a general generative AI tool / LLM."""
    if normalize_source_type(card.source_type) != SourceType.SOFTWARE:
        return False
    if is_ai_chat_software(card):
        return False
    genre_low = clean_genre_key(card.genre)
    if genre_low:
        if genre_low in _NON_AI_SOFTWARE_GENRES:
            return False
        return any(hint in genre_low for hint in _AI_GENRE_HINTS)
    for desc in card.descriptors:
        d_low = clean_genre_key(desc)
        if any(hint in d_low for hint in _AI_GENRE_HINTS):
            return True
    if not card.descriptors:
        raw_norm = clean_str(card.raw_source_type).casefold().replace("-", "_").replace(" ", "_")
        if raw_norm in _AI_RAW_TYPE_ALIASES:
            return True
    return False


def is_unpublished_conference(card: SourceCard) -> bool:
    """True when a ``conference_paper`` card has no published proceedings container."""
    return normalize_source_type(card.source_type) == SourceType.CONFERENCE_PAPER and not clean_str(
        card.container_title
    )


def merge_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    """Coalesce adjacent runs sharing style flags, strip control/bidi chars, and drop empty runs."""
    merged: list[TextRun] = []
    for run in runs:
        clean_t = strip_control_and_bidi(run.text)
        if not clean_t:
            continue
        if merged and (
            merged[-1].italic == run.italic
            and merged[-1].bold == run.bold
            and merged[-1].superscript == run.superscript
            and merged[-1].small_caps == run.small_caps
        ):
            merged[-1] = TextRun(
                text=merged[-1].text + clean_t,
                italic=run.italic,
                bold=run.bold,
                superscript=run.superscript,
                small_caps=run.small_caps,
            )
        else:
            merged.append(
                TextRun(
                    text=clean_t,
                    italic=run.italic,
                    bold=run.bold,
                    superscript=run.superscript,
                    small_caps=run.small_caps,
                )
            )
    return tuple(merged)


class RunBuilder:
    """Incremental styled-run accumulator with double-punctuation guards."""

    def __init__(self) -> None:
        self._runs: list[TextRun] = []

    def append(self, text: str, *, italic: bool = False) -> None:
        cleaned = strip_control_and_bidi(text)
        if cleaned:
            self._runs.append(TextRun(text=cleaned, italic=italic))

    def append_runs(self, runs: tuple[TextRun, ...]) -> None:
        for run in runs:
            cleaned = strip_control_and_bidi(run.text)
            if cleaned:
                self._runs.append(
                    TextRun(
                        text=cleaned,
                        italic=run.italic,
                        bold=run.bold,
                        superscript=run.superscript,
                        small_caps=run.small_caps,
                    )
                )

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

    def space_if_needed(self) -> None:
        if self._runs and not self.text.endswith(" "):
            self.append(" ")

    def build(self) -> StyledText:
        return StyledText(merge_runs(self._runs))


def ordinal_suffix(number: int) -> str:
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
            return f"{num}{ordinal_suffix(num)} ed."
    return text


def expand_numeric_page_range(start: str, end: str) -> str:
    """Expand abbreviated Arabic page ranges per CSL ``page-range-format="expanded"``."""
    if not (start.isascii() and start.isdigit() and end.isascii() and end.isdigit()):
        return end
    if len(end) < len(start):
        candidate = start[: len(start) - len(end)] + end
        if candidate > start:
            return candidate
    return end


def normalize_dashes_apa(value: str) -> str:
    """Normalize hyphens/dashes in numeric or Roman spans to en-dashes without expanding."""
    return _PAGE_RANGE_SEP.sub(rf"\1{EN_DASH}\2", value)


def format_pages_apa(value: str) -> str:
    """Normalize bibliographic page ranges to APA 7th expanded en-dash ranges without ``p.``/``pp.``."""
    text = _PAGE_LABEL_PREFIX.sub("", clean_str(value)).strip()
    if not text:
        return ""

    def _replace_range(match: re.Match[str]) -> str:
        start, end = match.group(1), match.group(2)
        return f"{start}{EN_DASH}{expand_numeric_page_range(start, end)}"

    return _PAGE_RANGE_SEP.sub(_replace_range, text)


def format_version_apa(value: str, *, allow_verbatim_non_numeric: bool = True) -> str:
    """Format a version string for APA 7th: prepend ``Version `` for numeric/semver tokens."""
    cleaned = sanitize_text_field(clean_str(value), max_len=120)
    if not cleaned:
        return ""
    if _LEADING_VERSION_WORD_RE.match(cleaned):
        return cleaned[0].upper() + cleaned[1:]
    low_v = _LOWER_V_SEMVER_RE.fullmatch(cleaned)
    if low_v is not None:
        return f"Version {low_v.group(1)}"
    if _UPPER_V_OR_NUMERIC_VERSION_RE.fullmatch(cleaned):
        return f"Version {cleaned}"
    return cleaned if allow_verbatim_non_numeric else f"Version {cleaned}"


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
            return f"{prefix}{date.year}{EN_DASH}{date.end_year}"
        ongoing = _ONGOING_YEAR_RANGE_RE.fullmatch(clean_str(date.raw))
        if ongoing is not None:
            return f"{prefix}{date.year}{EN_DASH}{ongoing.group(2).lower()}"
        return f"{prefix}{date.year}"
    raw = clean_str(date.raw)
    ongoing = _ONGOING_YEAR_RANGE_RE.fullmatch(raw)
    if ongoing is not None:
        prefix = "ca. " if date.circa or raw.casefold().startswith("ca.") else ""
        return f"{prefix}{int(ongoing.group(1))}{EN_DASH}{ongoing.group(2).lower()}"
    return raw or missing_year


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
    date = card.published_date
    if (
        normalize_source_type(card.source_type) == SourceType.CONFERENCE_PAPER
        and card.conference_date is not None
    ):
        if date is None:
            return card.conference_date
        if (
            is_unpublished_conference(card)
            and date.month is None
            and card.conference_date.month is not None
        ):
            return card.conference_date
    return date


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


def format_bib_date(
    card: SourceCard,
    *,
    year_suffix: str = "",
    missing_year: str = "n.d.",
) -> str:
    """Format the parenthesized date content for an APA 7th reference entry."""
    date = effective_bib_date_obj(card)
    base = attach_year_suffix(base_year_label(date, missing_year), year_suffix)
    if (
        uses_full_date_apa(card)
        and date is not None
        and date.year is not None
        and date.status in {"published", "advance_online"}
    ):
        same_year = date.end_year is None or date.end_year == date.year
        if (
            not same_year
            and date.end_year is not None
            and date.month is not None
            and 1 <= date.month <= 12
        ):
            prefix = "ca. " if date.circa else ""
            start_md = (
                f"{MONTH_NAMES[date.month - 1]} {date.day}"
                if (date.day is not None and 1 <= date.day <= 31)
                else MONTH_NAMES[date.month - 1]
            )
            start_full = f"{prefix}{date.year}, {start_md}"
            end_yr = attach_year_suffix(str(date.end_year), year_suffix)
            if date.end_month is not None and 1 <= date.end_month <= 12:
                end_md = (
                    f"{MONTH_NAMES[date.end_month - 1]} {date.end_day}"
                    if (date.end_day is not None and 1 <= date.end_day <= 31)
                    else MONTH_NAMES[date.end_month - 1]
                )
                return f"{start_full}{EN_DASH}{end_yr}, {end_md}"
            return f"{start_full}{EN_DASH}{end_yr}"
        if date.month is not None and 1 <= date.month <= 12:
            month_name = MONTH_NAMES[date.month - 1]
            has_end_month = (
                same_year
                and date.end_month is not None
                and 1 <= date.end_month <= 12
                and date.end_month != date.month
            )
            end_month_name = (
                MONTH_NAMES[date.end_month - 1]
                if has_end_month and date.end_month is not None
                else ""
            )
            if date.day is not None and 1 <= date.day <= 31:
                if has_end_month:
                    if date.end_day is not None and 1 <= date.end_day <= 31:
                        return f"{base}, {month_name} {date.day}{EN_DASH}{end_month_name} {date.end_day}"
                    return f"{base}, {month_name} {date.day}{EN_DASH}{end_month_name}"
                if (
                    same_year
                    and date.end_day is not None
                    and 1 <= date.end_day <= 31
                    and date.end_day != date.day
                ):
                    return f"{base}, {month_name} {date.day}{EN_DASH}{date.end_day}"
                return f"{base}, {month_name} {date.day}"
            if has_end_month:
                return f"{base}, {month_name}{EN_DASH}{end_month_name}"
            return f"{base}, {month_name}"
        season = format_season_apa(date.season or "")
        if season:
            return f"{base}, {season}"
    return base


def format_accessed_date_us(date: PartialDate | None) -> str:
    """Format an accessed/retrieval date in US APA 7th form (e.g. ``May 14, 2020``)."""
    if date is None:
        return ""
    if date.year is not None:
        if date.month is not None and 1 <= date.month <= 12:
            month_name = MONTH_NAMES[date.month - 1]
            if date.day is not None and 1 <= date.day <= 31:
                return f"{month_name} {date.day}, {date.year}"
            return f"{month_name} {date.year}"
        return str(date.year)
    return clean_str(date.raw)


def date_sort_key(card: SourceCard, missing_year: str = "n.d.") -> tuple[int, int, int, int, str]:
    """APA 7th date sort key: n.d. (0) < chronological dated (1) < in press / forthcoming (2)."""
    date = effective_bib_date_obj(card)
    group = date_sort_group(date)
    if group == 0 or date is None:
        stype = normalize_source_type(card.source_type)
        if stype in {SourceType.CASE_LAW, SourceType.LEGISLATION}:
            embedded = extract_embedded_year(
                clean_str(card.legal_citation)
            ) or extract_embedded_year(clean_str(card.title))
            if embedded:
                return (1, int(embedded), 0, 0, "")
        return (0, 0, 0, 0, "")
    if group == 2:
        return (2, 999_999, 0, 0, base_year_label(date, missing_year).casefold())
    if date.year is not None:
        year_val = date.year
    else:
        raw_date = clean_str(date.raw)
        raw_m = _RAW_FOUR_DIGIT_YEAR_RE.search(raw_date) or _RAW_SHORT_YEAR_RE.search(raw_date)
        year_val = int(raw_m.group(1)) if raw_m is not None else 0
    if uses_full_date_apa(card):
        if date.month is not None:
            month_val = date.month
        elif date.season:
            month_val = season_sort_month(date.season)
        else:
            month_val = 0
        day_val = date.day if date.day is not None else 0
    else:
        month_val = 0
        day_val = 0
    return (1, year_val, month_val, day_val, "")


def strip_stray_trailing_period(text: str) -> str:
    """Strip a stray sentence period from an input title while preserving abbreviations and ellipses."""
    s = text.strip()
    if not s or not s.endswith(".") or s.endswith(".."):
        return s
    if _TITLE_ABBREV_END.search(s):
        return s
    return s[:-1].rstrip()


def combined_title(card: SourceCard) -> str:
    title = strip_stray_trailing_period(clean_str(card.title))
    subtitle = strip_stray_trailing_period(clean_str(card.subtitle))
    if title and subtitle and not fold_sort_text(title).endswith(fold_sort_text(subtitle)):
        sep = " " if title[-1] in ":?!" else ": "
        return f"{title}{sep}{subtitle}"
    return title


def title_provenance(card: SourceCard) -> FieldProvenance | str | None:
    return card.field_provenance.get("title")


def container_provenance(card: SourceCard) -> FieldProvenance | str | None:
    return card.field_provenance.get("container_title")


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


def same_entity(author_text: str, publisher_or_site: str) -> bool:
    """True when publisher/site name duplicates the sole author name (APA 7th 9.29 & 9.33)."""
    if not author_text or not publisher_or_site:
        return False
    return fold_sort_text(author_text.rstrip(".")) == fold_sort_text(publisher_or_site.rstrip("."))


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
    trans = strip_stray_trailing_period(sanitize_text_field(clean_str(card.translated_title)))
    if trans:
        builder.append(f" [{trans}]")


def append_stacked_brackets(
    builder: RunBuilder,
    card: SourceCard,
    *,
    default_genre: str = "",
) -> None:
    """Append deduplicated stacked bracketed descriptors + genre (``[Image attached] [Post]``)."""
    labels: list[str] = []
    seen: set[str] = set()
    for desc in card.descriptors:
        cleaned = sanitize_text_field(clean_str(desc), max_len=120).strip("[]").strip()
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            labels.append(cleaned)
    genre = sanitize_text_field(clean_str(card.genre), max_len=120).strip("[]").strip()
    if genre and genre.casefold() not in seen:
        seen.add(genre.casefold())
        labels.append(genre)
    if not labels and default_genre:
        labels.append(default_genre.strip("[]").strip())
    for label in labels:
        if not label:
            continue
        formatted = label[0].upper() + label[1:] if label[0].islower() else label
        builder.space_if_needed()
        builder.append(f"[{formatted}]")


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


def text_contains_year(text: str, year_str: str) -> bool:
    """True when the 4-digit year in ``year_str`` already appears in ``text`` (ASCII or full-width)."""
    m = _EMBEDDED_YEAR_RE.search(year_str)
    if m is None or not text:
        return False
    year_digits = m.group(1)
    return re.search(rf"(?<!\d){re.escape(year_digits)}(?!\d)", text) is not None


def extract_embedded_year(text: str) -> str:
    """Return the first 4-digit calendar year embedded in ``text``, or empty string."""
    if not text:
        return ""
    m = _EMBEDDED_YEAR_RE.search(text)
    return m.group(1) if m is not None else ""
