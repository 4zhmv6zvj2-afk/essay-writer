"""Shared low-level formatting helpers for Australian Harvard (UNSW) — one-way DAG leaf module.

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
    Locator,
    PartialDate,
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.pages import page_prefix
from camp_cite.styles.harvard_au._authors import (
    clean_str,
    group_display_name,
    primary_creators,
)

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

_NUMERIC_YEAR: Final[re.Pattern[str]] = re.compile(r"^(?:ca\.\s++)?\d{1,4}(?:-\d{1,4})?$")
_RAW_FOUR_DIGIT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{4})(?!\d)", re.ASCII)
_RAW_SHORT_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(\d{1,3})(?!\d)", re.ASCII)
_EMBEDDED_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2})(?!\d)")
_PAGE_LABEL_PREFIX: Final[re.Pattern[str]] = re.compile(r"^pp?\.\s*+", re.IGNORECASE)
_PAGE_RANGE_SEP: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9])([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+([A-Za-z]?\d++|[ivxlcdmIVXLCDM]++)(?![A-Za-z0-9])",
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
_VOLUME_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"^(?:volumes?|vols?)(?:\.\s*+|\s++)", re.IGNORECASE
)
_ISSUE_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"^(?:issues?|nos?|numbers?)(?:\.\s*+|\s++)", re.IGNORECASE
)
_ARTICLE_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"^article\s*+(?:no\.?|number)?\s*+[:.]?\s*+", re.IGNORECASE
)
_DOI_STRIP_URL: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://)?(?:dx\.)?doi\.org(?::(?:80|443))?/",
    re.IGNORECASE,
)
_DOI_STRIP_LABEL: Final[re.Pattern[str]] = re.compile(r"^doi:\s*+", re.IGNORECASE)
_CLOSING_QUOTES: Final[str] = "\"'\u201d\u2019"
_TITLE_ABBREV_END: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s(\[\"'“‘])(?:(?:[A-Za-z]\.){2,}|Ph\.D\.|et\s++al\.|etc\.|Inc\.|Ltd\.|Corp\.|Jr\.|Sr\.)$",
    re.IGNORECASE,
)
_ONGOING_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(present|ongoing)$",
    re.IGNORECASE,
)
_LOWER_V_SEMVER_RE: Final[re.Pattern[str]] = re.compile(
    r"^v(\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?)$",
    re.ASCII,
)
_UPPER_V_OR_NUMERIC_VERSION_RE: Final[re.Pattern[str]] = re.compile(
    r"^V?\d{1,4}(?:\.\d{1,4}){0,4}(?:-(?:alpha|beta|rc|dev|pre)(?:[.\-]\d{1,4})?)?$",
    re.ASCII,
)
_LEADING_VERSION_WORD_RE: Final[re.Pattern[str]] = re.compile(r"^versions?\b", re.IGNORECASE)
_CHAT_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\bchat\b", re.IGNORECASE)
_AI_WORD_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:ai|llm|generative)\b", re.IGNORECASE)
_STATUTE_LOCATOR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)(?=\s))\s*+(.+)$",
    re.IGNORECASE,
)
_TIMESTAMP_RANGE_SEP: Final[re.Pattern[str]] = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+(\d{1,2}:\d{2}(?::\d{2})?)"
)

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
    """Coalesce adjacent runs sharing style flags in strictly O(n) time, stripping control/bidi chars."""
    merged: list[TextRun] = []
    cur_style: tuple[bool, bool, bool, bool] | None = None
    buf: list[str] = []

    def _flush() -> None:
        if cur_style is not None and buf:
            merged.append(
                TextRun(
                    text="".join(buf),
                    italic=cur_style[0],
                    bold=cur_style[1],
                    superscript=cur_style[2],
                    small_caps=cur_style[3],
                )
            )
            buf.clear()

    for run in runs:
        clean_t = strip_control_and_bidi(run.text)
        if not clean_t:
            continue
        style = (run.italic, run.bold, run.superscript, run.small_caps)
        if style == cur_style:
            buf.append(clean_t)
        else:
            _flush()
            cur_style = style
            buf.append(clean_t)
    _flush()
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
        if self._runs and not self.ends_with_terminal_punct():
            while self._runs and self._runs[-1].text.rstrip().endswith(","):
                last = self._runs[-1]
                trimmed = last.text.rstrip().rstrip(",").rstrip()
                if trimmed:
                    self._runs[-1] = TextRun(
                        text=trimmed,
                        italic=last.italic,
                        bold=last.bold,
                        superscript=last.superscript,
                        small_caps=last.small_caps,
                    )
                    break
                self._runs.pop()
            if self._runs and not self.ends_with_terminal_punct():
                self.append(".")

    def comma_if_needed(self) -> None:
        t = self.text.rstrip()
        if not t:
            return
        if t.endswith(","):
            if not self.text.endswith(" "):
                self.append(" ")
        else:
            self.append(", ")

    def space_if_needed(self) -> None:
        if self._runs and not self.text.endswith(" "):
            self.append(" ")

    def build(self) -> StyledText:
        return StyledText(merge_runs(self._runs))


def ordinal_suffix(number: int) -> str:
    if 11 <= (number % 100) <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


def format_edition_unsw(value: str) -> str:
    """Format an edition string in UNSW Harvard style (``2nd edn``, no period; omit 1st)."""
    text = clean_str(value)
    if not text:
        return ""
    ordinal = _ORDINAL_EDITION.fullmatch(text)
    if ordinal is not None:
        num = int(ordinal.group(1))
        if num == 1:
            return ""
        return f"{num}{ordinal.group(2).lower()} edn"
    numeric = _NUMERIC_EDITION.fullmatch(text)
    if numeric is not None:
        num = int(numeric.group(1))
        if num <= 1:
            return ""
        return f"{num}{ordinal_suffix(num)} edn"
    low = text.casefold().rstrip(".")
    if low in {"1st", "first", "1st ed", "1st edn", "first edition"}:
        return ""
    return text.rstrip(".")


def normalize_hyphens_unsw(value: str) -> str:
    """Normalize hyphens/en-dashes in numeric or Roman spans to ASCII hyphens (UNSW guide)."""
    return _PAGE_RANGE_SEP.sub(r"\1-\2", value)


def format_pages_unsw(value: str) -> str:
    """Format pages with UNSW ``p.`` / ``pp.`` prefix and ASCII hyphen ranges (``pp. 253-265``)."""
    text = _PAGE_LABEL_PREFIX.sub("", clean_str(value)).strip()
    if not text:
        return ""
    norm = normalize_hyphens_unsw(text)
    prefix = page_prefix(norm, single="p.", plural="pp.")
    return f"{prefix} {norm}"


def format_locator_unsw(locator: Locator | None) -> str:
    """Format an in-text locator per UNSW Harvard (hyphen ranges, ``p.``/``pp.``, ``s.``/``ss.``)."""
    if locator is None:
        return ""
    val = clean_str(locator.value)
    end = clean_str(locator.end_value) if locator.end_value is not None else ""
    raw = clean_str(locator.raw)

    if locator.kind == "page":
        if end:
            return f"pp. {val}-{end}" if val else ""
        if not val:
            return ""
        norm = normalize_hyphens_unsw(_PAGE_LABEL_PREFIX.sub("", val).strip())
        is_plural = ("," in norm) or ("-" in norm)
        return f"{'pp.' if is_plural else 'p.'} {norm}"

    if locator.kind == "page_range":
        if end:
            return f"pp. {val}-{end}" if val else ""
        if raw:
            body = normalize_hyphens_unsw(_PAGE_LABEL_PREFIX.sub("", raw).strip())
            return f"pp. {body}" if body else ""
        return f"pp. {normalize_hyphens_unsw(val)}" if val else ""

    if locator.kind == "timestamp":
        if end:
            return f"{val}-{end}"
        return _TIMESTAMP_RANGE_SEP.sub(r"\1-\2", val)

    if locator.kind == "other":
        return raw or val

    if locator.kind == "statute_section":
        raw_match = _STATUTE_LOCATOR_PREFIX_RE.match(raw) if raw else None
        if raw_match is not None:
            prefix_lbl = raw_match.group(1)
            body_raw = raw_match.group(2).strip()
            body = f"{val}-{end}" if end else normalize_hyphens_unsw(body_raw)
            return f"{prefix_lbl} {body}".strip() if body else ""
        val_match = _STATUTE_LOCATOR_PREFIX_RE.match(val) if val else None
        if val_match is not None:
            prefix_lbl = val_match.group(1)
            body_raw = val_match.group(2).strip()
            body = f"{body_raw}-{end}" if end else normalize_hyphens_unsw(body_raw)
            return f"{prefix_lbl} {body}".strip() if body else ""
        is_plural = bool(end) or ("," in val) or bool(_HAS_RANGE_DASH.search(val))
        label = "ss." if is_plural else "s."
        body = f"{val}-{end}" if end else normalize_hyphens_unsw(val)
        return f"{label} {body}".strip() if body else ""

    labels: dict[str, tuple[str, str]] = {
        "paragraph": ("para.", "paras."),
        "chapter": ("ch.", "chs."),
        "section": ("sec.", "secs."),
        "table": ("table", "tables"),
        "figure": ("fig.", "figs."),
        "line": ("l.", "ll."),
    }
    single_lbl, plural_lbl = labels.get(locator.kind, ("", ""))
    is_plural = bool(end) or ("," in val) or bool(_HAS_RANGE_DASH.search(val))
    label = plural_lbl if is_plural else single_lbl
    body = f"{val}-{end}" if end else normalize_hyphens_unsw(val)
    if not body:
        return ""
    return f"{label} {body}".strip()


def format_version_unsw(value: str) -> str:
    """Format a version string in UNSW lowercase form (``version 4.3.1``)."""
    cleaned = sanitize_text_field(clean_str(value), max_len=120)
    if not cleaned:
        return ""
    if _LEADING_VERSION_WORD_RE.match(cleaned):
        return cleaned[0].lower() + cleaned[1:]
    low_v = _LOWER_V_SEMVER_RE.fullmatch(cleaned)
    if low_v is not None:
        return f"version {low_v.group(1)}"
    if _UPPER_V_OR_NUMERIC_VERSION_RE.fullmatch(cleaned):
        return f"version {cleaned}"
    return cleaned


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
            return f"{prefix}{date.year}-{date.end_year}"
        ongoing = _ONGOING_YEAR_RANGE_RE.fullmatch(clean_str(date.raw))
        if ongoing is not None:
            return f"{prefix}{date.year}-{ongoing.group(2).lower()}"
        return f"{prefix}{date.year}"
    raw = clean_str(date.raw)
    ongoing = _ONGOING_YEAR_RANGE_RE.fullmatch(raw)
    if ongoing is not None:
        prefix = "ca. " if date.circa or raw.casefold().startswith("ca.") else ""
        return f"{prefix}{int(ongoing.group(1))}-{ongoing.group(2).lower()}"
    return raw or missing_year


def attach_year_suffix(base: str, suffix: str) -> str:
    """Attach UNSW disambiguation letter directly with no space or hyphen: ``2020a``, ``n.d.a``."""
    if not suffix:
        return base
    if _NUMERIC_YEAR.fullmatch(base) or base == "n.d.":
        return f"{base}{suffix}"
    return f"{base} {suffix}"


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
            and (card.conference_date.year is not None or date.year is None)
        ):
            return card.conference_date
    return date


def format_day_month_au(date: PartialDate | None) -> str:
    """Format ``Day Month`` or ``Day-Day Month`` (UNSW news, social media, conference, AV dates)."""
    if date is None or date.month is None or not (1 <= date.month <= 12):
        return ""
    month_name = MONTH_NAMES[date.month - 1]
    if date.day is not None and 1 <= date.day <= 31:
        if (
            date.end_month is not None
            and 1 <= date.end_month <= 12
            and date.end_month != date.month
        ):
            end_m = MONTH_NAMES[date.end_month - 1]
            if date.end_day is not None and 1 <= date.end_day <= 31:
                return f"{date.day} {month_name}-{date.end_day} {end_m}"
            return f"{date.day} {month_name}-{end_m}"
        if date.end_day is not None and 1 <= date.end_day <= 31 and date.end_day != date.day:
            return f"{date.day}-{date.end_day} {month_name}"
        return f"{date.day} {month_name}"
    if date.end_month is not None and 1 <= date.end_month <= 12 and date.end_month != date.month:
        return f"{month_name}-{MONTH_NAMES[date.end_month - 1]}"
    return month_name


def format_accessed_date_au(date: PartialDate | None) -> str:
    """Format an accessed date in Australian/UNSW form (``15 April 2016``)."""
    if date is None:
        return ""
    if date.year is not None:
        if date.month is not None and 1 <= date.month <= 12:
            month_name = MONTH_NAMES[date.month - 1]
            if date.day is not None and 1 <= date.day <= 31:
                return f"{date.day} {month_name} {date.year}"
            return f"{month_name} {date.year}"
        return str(date.year)
    return clean_str(date.raw)


def format_accessed_date_us(date: PartialDate | None) -> str:
    """Format a retrieval date in US form for the UNSW Feb 2025 AI template (``February 27, 2025``)."""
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


def extract_embedded_year(text: str) -> str:
    """Return the first 4-digit publication year (1500-2099) embedded in ``text``."""
    m = _EMBEDDED_YEAR_RE.search(text)
    return m.group(1) if m is not None else ""


def text_contains_year(text: str, year_str: str) -> bool:
    """True when ``year_str``'s 4-digit core already appears in ``text``."""
    yr = extract_embedded_year(year_str)
    if not yr or not text:
        return False
    return re.search(rf"(?<!\d){re.escape(yr)}(?!\d)", text) is not None


def date_sort_key(card: SourceCard, missing_year: str = "n.d.") -> tuple[int, int, str]:
    """UNSW Harvard date sort key: chronological dated (0, year) < undated/in press (1)."""
    date = effective_bib_date_obj(card)
    if date is None or date.status == "no_date":
        stype = normalize_source_type(card.source_type)
        if stype in {SourceType.CASE_LAW, SourceType.LEGISLATION}:
            embedded = extract_embedded_year(
                clean_str(card.legal_citation)
            ) or extract_embedded_year(clean_str(card.title))
            if embedded:
                return (0, int(embedded), "")
        return (1, 0, missing_year.casefold())
    if date.status in {"in_press", "forthcoming"}:
        return (1, 1, base_year_label(date, missing_year).casefold())
    if date.year is not None:
        return (0, date.year, "")
    raw_date = clean_str(date.raw)
    raw_m = _RAW_FOUR_DIGIT_YEAR_RE.search(raw_date) or _RAW_SHORT_YEAR_RE.search(raw_date)
    if raw_m is not None:
        return (0, int(raw_m.group(1)), "")
    return (1, 0, raw_date.casefold())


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


def _apply_unsw_colon_casing(formatted: str, raw: str) -> str:
    """Keep UNSW minimal sentence case after colons (e.g. ``The Rocks: life in early Sydney``).

    ``camp_cite.casing.to_sentence_case`` follows APA 7th by capitalizing the first word
    after a colon. UNSW minimal case keeps the word after ``: `` lowercase when it was
    lowercase in the input (or when the input was Title Case and the word is not an acronym).
    """
    if ":" not in formatted:
        return formatted
    parts_fmt = formatted.split(": ")
    parts_raw = raw.split(": ")
    if len(parts_fmt) <= 1:
        return formatted
    out = [parts_fmt[0]]
    for idx in range(1, len(parts_fmt)):
        seg = parts_fmt[idx]
        raw_seg = parts_raw[idx] if idx < len(parts_raw) else ""
        if seg and raw_seg and raw_seg[0].islower() and seg[0].isupper():
            seg = seg[0].lower() + seg[1:]
        out.append(seg)
    return ": ".join(out)


def format_work_title_sentence(card: SourceCard) -> str:
    """Format work title in UNSW minimal (sentence) case, preserving ``parsed_reference`` provenance."""
    raw = combined_title(card)
    if not raw:
        return ""
    cased = format_title(
        raw,
        target_casing="sentence",
        current_casing=card.title_casing,
        provenance=title_provenance(card),
    )
    if (
        title_provenance(card) == FieldProvenance.PARSED_REFERENCE
        or title_provenance(card) == "parsed_reference"
        or card.title_casing == "sentence"
    ):
        return cased
    return _apply_unsw_colon_casing(cased, raw)


def format_container_title(card: SourceCard, *, target_casing: str) -> str:
    """Format container/journal/newspaper/book title while protecting ``parsed_reference``."""
    raw = strip_stray_trailing_period(clean_str(card.container_title))
    if not raw:
        return ""
    if target_casing == "title":
        return format_title(
            raw,
            target_casing="title",
            current_casing="raw",
            provenance=container_provenance(card),
        )
    prov = container_provenance(card)
    cased = format_title(
        raw,
        target_casing="sentence",
        current_casing="raw",
        provenance=prov,
    )
    if prov == FieldProvenance.PARSED_REFERENCE or prov == "parsed_reference":
        return cased
    return _apply_unsw_colon_casing(cased, raw)


def display_doi(raw_doi: str) -> str:
    """Validate DOI via ``canonical_doi`` while preserving original suffix casing."""
    if not canonical_doi(raw_doi):
        return ""
    cleaned = clean_str(raw_doi)
    while cleaned:
        updated = _DOI_STRIP_LABEL.sub("", _DOI_STRIP_URL.sub("", cleaned)).strip().rstrip(".")
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def _encode_angle_brackets_in_url(url: str) -> str:
    """Percent-encode any literal ``<`` or ``>`` inside a URL before wrapping in ``<URL>``."""
    return url.replace("<", "%3C").replace(">", "%3E")


def append_unsw_online_tail(builder: RunBuilder, card: SourceCard) -> None:
    """Append UNSW online tail: ``, DOI:10.xxxx`` or ``, accessed Day Month Year, <URL>``."""
    doi = display_doi(card.doi)
    url = canonical_url(card.url)
    accessed = format_accessed_date_au(card.accessed_date)

    if doi:
        if card.is_dynamic_web and accessed:
            builder.comma_if_needed()
            builder.append(f"accessed {accessed}")
        builder.comma_if_needed()
        builder.append(f"DOI:{doi}")
        return

    if url:
        safe_url = _encode_angle_brackets_in_url(url)
        if accessed:
            builder.comma_if_needed()
            builder.append(f"accessed {accessed}")
        builder.comma_if_needed()
        builder.append(f"<{safe_url}>")
        return

    if normalize_source_type(card.source_type) == SourceType.PREPRINT:
        arxiv = normalize_arxiv_id(card.arxiv_id)
        if arxiv:
            if accessed:
                builder.comma_if_needed()
                builder.append(f"accessed {accessed}")
            builder.comma_if_needed()
            builder.append(f"<https://arxiv.org/abs/{arxiv}>")


def append_translated_title(builder: RunBuilder, card: SourceCard) -> None:
    """Append user-supplied roman ``[Translated Title]`` immediately after title."""
    trans = strip_stray_trailing_period(clean_str(card.translated_title))
    if trans:
        builder.append(f" [{trans}]")


def same_entity(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return fold_sort_text(a.rstrip(".")) == fold_sort_text(b.rstrip("."))


def sole_org_author_name(card: SourceCard) -> str:
    creators, _role = primary_creators(card)
    if len(creators) != 1:
        return ""
    sole = creators[0]
    if sole.is_organisation:
        return group_display_name(sole)
    return ""


def clean_volume_num(raw: str) -> str:
    return _VOLUME_PREFIX.sub("", clean_str(raw)).strip()


def clean_issue_num(raw: str) -> str:
    return _ISSUE_PREFIX.sub("", clean_str(raw)).strip()


def clean_article_num(raw: str) -> str:
    return _ARTICLE_PREFIX.sub("", clean_str(raw)).strip()
