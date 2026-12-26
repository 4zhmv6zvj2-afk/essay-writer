"""Shared low-level formatting helpers for Australian Harvard (UNSW) — one-way DAG leaf module.

Imports only stdlib, ``camp_cite.model``, ``camp_cite.coerce``, ``camp_cite.casing``,
``camp_cite.identifiers``, ``camp_cite.names``, ``camp_cite.pages``, and ``_authors``
so both ``_extended.py`` and ``_format.py`` can depend on it with zero cycles or mutual pairs.
"""

from __future__ import annotations

import re
from typing import Final

from camp_cite.casing import format_title
from camp_cite.coerce import normalize_source_type
from camp_cite.identifiers import canonical_url, normalize_arxiv_id
from camp_cite.model import (
    FieldProvenance,
    Locator,
    PartialDate,
    SourceCard,
    SourceType,
    StyledText,
    TextRun,
)
from camp_cite.pages import clean_issue_value, page_prefix
from camp_cite.styles._field_common import (
    ARTICLE_PREFIX_RE as _ARTICLE_PREFIX,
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
    format_day_month_span,
    format_edition_value,
    format_locator_common,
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
    clean_genre_key as clean_genre_key,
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
    combined_title as combined_title,
)
from camp_cite.styles._style_common import (
    container_provenance as container_provenance,
)
from camp_cite.styles._style_common import (
    display_doi as display_doi,
)
from camp_cite.styles._style_common import (
    is_unpublished_conference as is_unpublished_conference,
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
from camp_cite.styles.harvard_au._authors import (
    clean_str,
    format_reference_authors,
    group_display_name,
    primary_creators,
)

_NUMERIC_YEAR: Final[re.Pattern[str]] = re.compile(r"^(?:ca\.\s++)?\d{1,4}(?:-\d{1,4})?$")
_UNSW_LOCATOR_LABELS: Final[dict[str, tuple[str, str]]] = {
    "paragraph": ("para.", "paras."),
    "chapter": ("ch.", "chs."),
    "section": ("sec.", "secs."),
    "table": ("table", "tables"),
    "figure": ("fig.", "figs."),
    "line": ("l.", "ll."),
}


class RunBuilder(BaseRunBuilder):
    """Incremental styled-run accumulator with UNSW double-punctuation guards."""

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

    def add_comma(self, text: str, *, italic: bool = False) -> None:
        if text:
            self.comma_if_needed()
            self.append(text, italic=italic)


def format_edition_unsw(value: str) -> str:
    """Format an edition string in UNSW Harvard style (``2nd edn``, no period; omit 1st)."""
    return format_edition_value(
        value,
        suffix="edn",
        omit_first=True,
        strip_trailing_dot=True,
        clean_fn=clean_str,
    )


def normalize_hyphens_unsw(value: str) -> str:
    """Normalize hyphens/en-dashes in numeric or Roman spans to ASCII hyphens (UNSW guide)."""
    return normalize_page_ranges(value, dash="-", expand=False)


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
    return format_locator_common(
        locator,
        dash="-",
        expand_pages=False,
        default_statute_labels=("s.", "ss."),
        kind_labels=_UNSW_LOCATOR_LABELS,
        strip_page_prefix=False,
        clean_fn=clean_str,
    )


def format_version_unsw(value: str) -> str:
    """Format a version string in UNSW lowercase form (``version 4.3.1``)."""
    return format_version_value(
        value,
        prefix_word="version",
        strip_upper_v=False,
        clean_fn=clean_str,
    )


def base_year_label(date: PartialDate | None, missing_year: str = "n.d.") -> str:
    """Return base year/status text without disambiguation suffix."""
    return base_year_label_common(date, missing_year, range_dash="-", clean_fn=clean_str)


def attach_year_suffix(base: str, suffix: str) -> str:
    """Attach UNSW disambiguation letter directly with no space or hyphen: ``2020a``, ``n.d.a``."""
    if not suffix:
        return base
    if _NUMERIC_YEAR.fullmatch(base) or base == "n.d.":
        return f"{base}{suffix}"
    return f"{base} {suffix}"


def effective_bib_date_obj(card: SourceCard) -> PartialDate | None:
    """Choose the best date object for rendering (falling back to ``conference_date``)."""
    return effective_bib_date_obj_common(
        card,
        require_conf_year_or_no_pub_year=True,
        clean_fn=clean_str,
    )


def format_day_month_au(date: PartialDate | None) -> str:
    """Format ``Day Month`` or ``Day-Day Month`` (UNSW news, social media, conference, AV dates)."""
    if date is None:
        return ""
    return format_day_month_span(date.month, date.day, date.end_month, date.end_day, dash="-")


def format_accessed_date_au(date: PartialDate | None) -> str:
    """Format an accessed date in Australian/UNSW form (``15 April 2016``)."""
    return format_accessed_date_common(date, us_style=False, clean_fn=clean_str)


def format_accessed_date_us(date: PartialDate | None) -> str:
    """Format a retrieval date in US form for the UNSW Feb 2025 AI template (``February 27, 2025``)."""
    return format_accessed_date_common(date, us_style=True, clean_fn=clean_str)


def date_sort_key(card: SourceCard, missing_year: str = "n.d.") -> tuple[int, int, str]:
    """UNSW Harvard date sort key: chronological dated (0, year) < undated/in press (1)."""
    date = effective_bib_date_obj(card)
    if date is None or date.status == "no_date":
        legal_year = extract_legal_sort_year(card, clean_fn=clean_str)
        return (0, legal_year, "") if legal_year is not None else (1, 0, missing_year.casefold())
    if date.status in {"in_press", "forthcoming"}:
        return (1, 1, base_year_label(date, missing_year).casefold())
    if date.year is not None:
        return (0, date.year, "")
    raw_date = clean_str(date.raw)
    raw_year = extract_raw_sort_year(raw_date)
    if raw_year is not None:
        return (0, raw_year, "")
    return (1, 0, raw_date.casefold())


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
    append_translated_title_common(builder, card, sanitize=False, clean_fn=clean_str)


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
    return clean_issue_value(clean_str(raw))


def clean_article_num(raw: str) -> str:
    return _ARTICLE_PREFIX.sub("", clean_str(raw)).strip()


def append_unsw_author_year(
    builder: RunBuilder,
    card: SourceCard,
    *,
    year_display: str,
) -> bool:
    """Append UNSW author + unparenthesized ``Year,`` (returns True if creators were present)."""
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


def append_unsw_title_and_year(
    builder: RunBuilder,
    card: SourceCard,
    title: str,
    year_display: str,
    *,
    has_creators: bool,
    italic: bool = False,
    quoted: bool = False,
) -> None:
    """Append title (+ optional translated title) and fallback year when no creators exist."""
    if title:
        builder.space_if_needed()
        builder.append(f"'{title}'" if quoted else title, italic=italic)
        append_translated_title(builder, card)
    if not has_creators:
        builder.space_if_needed()
        builder.append(year_display)


def append_publisher_place(builder: RunBuilder, publisher: str, place: str) -> None:
    """Append comma-separated publisher and place of publication."""
    builder.add_comma(strip_stray_trailing_period(clean_str(publisher)))
    builder.add_comma(strip_stray_trailing_period(clean_str(place)))


def finish_unsw_entry(builder: RunBuilder, card: SourceCard) -> StyledText:
    """Append UNSW online tail + terminal period and build ``StyledText``."""
    append_unsw_online_tail(builder, card)
    builder.ensure_period()
    return builder.build()
