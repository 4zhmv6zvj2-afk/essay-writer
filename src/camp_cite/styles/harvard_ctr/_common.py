"""Shared low-level helpers for UK Cite Them Right Harvard (one-way DAG leaf module).

Imports only stdlib, ``model``, ``coerce``, ``names``, ``pages``, and ``_authors``
so both ``_extended.py`` and ``_format.py`` depend on it with zero cycles or mutual pairs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from camp_cite.casing import format_title
from camp_cite.coerce import (
    normalize_source_type,
    strip_control_and_bidi,
)
from camp_cite.model import FieldProvenance, Locator, SourceType, TextRun, TitleCasing
from camp_cite.names import split_trailing_editor_paren
from camp_cite.pages import format_locator
from camp_cite.styles._field_common import EN_DASH as EN_DASH
from camp_cite.styles._field_common import MONTH_NAMES as MONTH_NAMES
from camp_cite.styles._field_common import ONGOING_YEAR_RANGE_RE as _ONGOING_YEAR_RANGE_RE
from camp_cite.styles._field_common import (
    format_day_month_span,
    format_edition_value,
    format_version_value,
    normalize_page_ranges,
)
from camp_cite.styles._field_common import text_contains_year as text_contains_year
from camp_cite.styles._shared_helpers import extract_embedded_year as extract_embedded_year
from camp_cite.styles._style_common import expand_numeric_page_range as expand_numeric_page_range
from camp_cite.styles._style_common import merge_runs as merge_runs
from camp_cite.styles.harvard_ctr._authors import (
    clean_genre_key,
    clean_str,
    clean_text,
    format_harvard_author,
    format_natural_initials_list,
    standalone_editor_author_text,
    structured_author_text,
)

_CHAPTER_CONTAINER: Final[re.Pattern[str]] = re.compile(
    r"^(in\s++[^\s()][^()]*+\(\s*+eds?\.?\s*+\)\s++)(.+)$",
    re.IGNORECASE,
)
_ISO_DATE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_DATE_RANGE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(?:(\d{2})-)?(\d{2})$"
)
_ET_AL_RUN: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.")
_ENDS_WITH_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s<>()\"']+$",
    re.IGNORECASE,
)
_ADVANCE_ONLINE_GENRES: Final[frozenset[str]] = frozenset(
    {"in press", "pre-proof", "preproof", "advance online", "advance_online"}
)


@dataclass(frozen=True)
class StyledLine:
    """A formatted Harvard reference line paired with its exact styled runs."""

    text: str
    runs: tuple[TextRun, ...]


def article_label(value: object) -> str | None:
    """An article number without a label of its own."""
    text = clean_text(value)
    if text is None:
        return None
    stripped = re.sub(
        r"^article\s*+(?:number|no\.?)?\s*+[:.]?\s*+",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()
    return stripped or text


def edition_label(value: object) -> str | None:
    """A bare ordinal or numeric edition reads as ``2nd edn.``."""
    text = clean_text(value)
    if text is None:
        return None
    return (
        format_edition_value(
            text,
            suffix="edn.",
            allow_long_ordinal=True,
            allow_unicode_numeric=True,
            clean_fn=clean_str,
        )
        or text
    )


def volume_label(value: object) -> str | None:
    """A stored volume without a vol. label of its own."""
    text = clean_text(value)
    if text is None:
        return None
    stripped = re.sub(r"^vol(?:ume)?\.?\s*+", "", text, flags=re.IGNORECASE).strip()
    return stripped or text


def issue_label(value: object) -> str | None:
    """A stored issue without its own parentheses or no. label."""
    text = clean_text(value)
    if text is None:
        return None
    stripped = re.sub(r"^(?:no\.?|issue)\s*+", "", text, flags=re.IGNORECASE).strip()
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
                r"^(?:https?://(?:dx\.)?doi\.org/|doi\.org/|doi:\s*+)",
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


def split_chapter_container(container: str) -> tuple[str, str]:
    """Split an inline ``in Editor (ed.) Book title`` container into ``(prefix, title)``."""
    match = _CHAPTER_CONTAINER.fullmatch(container.strip())
    if match is None:
        return ("", container)
    return (match.group(1), match.group(2).strip())


def has_journal_cue(container: str) -> bool:
    folded = container.casefold()
    if "wall street journal" in folded:
        return False
    return any(
        cue in folded
        for cue in ("journal", "proceedings of", "transactions of", "annals of", "quarterly")
    )


def is_advance_online_ctr(source: Mapping[str, Any]) -> bool:
    """True when a source is an advance online / pre-proof / in-press article (CTR 13th G2.2)."""
    struct = source.get("published_date_struct")
    if isinstance(struct, Mapping):
        status = clean_str(struct.get("status")).casefold()
        if status in {"in_press", "advance_online"}:
            return True
    year_low = clean_str(source.get("year")).casefold()
    if year_low in {"in press", "pre-proof", "preproof"}:
        return True
    return clean_genre_key(source.get("genre")) in _ADVANCE_ONLINE_GENRES


def needs_accessed_date(
    source: Mapping[str, Any],
    *,
    container: str | None,
    volume: str | None,
    issue: str | None,
    article_number: str | None,
    doi: str | None,
    url: str | None,
) -> bool:
    """True when Cite Them Right (13th ed.) prints ``(Accessed: ...)`` for this online source."""
    if doi:
        # G2.2: advance online (in press / pre-proof) articles include (Accessed: date) even with a DOI.
        return is_advance_online_ctr(source)
    if url:
        return True
    del container, volume, issue, article_number
    return False


def italicize_et_al_runs(runs: Sequence[TextRun]) -> tuple[TextRun, ...]:
    """Split roman runs containing ``et al.`` so ``et al.`` renders in italics."""
    out: list[TextRun] = []
    for run in runs:
        if not run.text:
            continue
        if run.italic or "et " not in run.text:
            out.append(run)
            continue
        pos = 0
        for match in _ET_AL_RUN.finditer(run.text):
            if match.start() > pos:
                out.append(
                    TextRun(
                        run.text[pos : match.start()],
                        italic=False,
                        bold=run.bold,
                        superscript=run.superscript,
                        small_caps=run.small_caps,
                    )
                )
            out.append(
                TextRun(
                    match.group(0),
                    italic=True,
                    bold=run.bold,
                    superscript=run.superscript,
                    small_caps=run.small_caps,
                )
            )
            pos = match.end()
        if pos < len(run.text):
            out.append(
                TextRun(
                    run.text[pos:],
                    italic=False,
                    bold=run.bold,
                    superscript=run.superscript,
                    small_caps=run.small_caps,
                )
            )
    return tuple(out)


def editor_prefix(source: Mapping[str, Any], style: Mapping[str, Any] | None) -> str:
    raw = source.get("editor") if source.get("editor") is not None else source.get("editors")
    if raw is None or raw == "":
        return ""
    if isinstance(raw, str):
        text = re.sub(r"^in\s++", "", raw.strip(), flags=re.IGNORECASE).strip()
        if not text:
            return ""
        core, ed_suffix = split_trailing_editor_paren(text)
        if ed_suffix:
            formatted, _count = format_natural_initials_list(core, style)
            return f"in {formatted or core}{ed_suffix} "
        formatted, count = format_natural_initials_list(text, style)
        if not formatted:
            return ""
        label = "(eds)" if count > 1 else "(ed.)"
        return f"in {formatted} {label} "
    if isinstance(raw, (list, tuple)):
        formatted, count = format_natural_initials_list(raw, style)
        if not formatted:
            return ""
        label = "(eds)" if count > 1 else "(ed.)"
        return f"in {formatted} {label} "
    return ""


def translator_note(source: Mapping[str, Any], style: Mapping[str, Any] | None) -> str:
    raw = (
        source.get("translator")
        if source.get("translator") is not None
        else source.get("translators")
    )
    if raw is None or raw == "":
        return ""
    if isinstance(raw, str):
        text = re.sub(r"^translated\s++by\s++", "", raw.strip(), flags=re.IGNORECASE).strip()
        if not text:
            return ""
        formatted, _count = format_natural_initials_list(text, style)
        return f"Translated by {formatted}" if formatted else ""
    if isinstance(raw, (list, tuple)):
        formatted, _count = format_natural_initials_list(raw, style)
        return f"Translated by {formatted}" if formatted else ""
    return ""


def format_day_month_from_date_obj(date_obj: object, year: str | None) -> str:
    """Format a UK ``Day Month`` or ``Day-Day Month`` string from a PartialDate mapping or ISO str."""
    if isinstance(date_obj, Mapping):
        y = date_obj.get("year")
        m = date_obj.get("month")
        d = date_obj.get("day")
        em = date_obj.get("end_month")
        ed = date_obj.get("end_day")
        span = format_day_month_span(
            m if isinstance(m, int) else None,
            d if isinstance(d, int) else None,
            em if isinstance(em, int) else None,
            ed if isinstance(ed, int) else None,
            dash=EN_DASH,
        )
        if span:
            return span
        raw = clean_text(date_obj.get("raw"))
        if raw and (not year or raw != year):
            return format_day_month_str(raw, year)
        if isinstance(y, int) and year and str(y) != year:
            return str(y)
        return ""
    raw_str = clean_text(date_obj)
    return format_day_month_str(raw_str, year) if raw_str else ""


def format_day_month_str(raw: str, year: str | None) -> str:
    if not raw:
        return ""
    if year and raw == year:
        return ""
    if _ONGOING_YEAR_RANGE_RE.fullmatch(raw.strip()):
        return ""
    iso_range = _ISO_DATE_RANGE.fullmatch(raw)
    if iso_range is not None:
        m1, d1 = int(iso_range.group(2)), int(iso_range.group(3))
        m2 = int(iso_range.group(5)) if iso_range.group(5) is not None else m1
        d2 = int(iso_range.group(6))
        if 1 <= m1 <= 12 and 1 <= d1 <= 31 and 1 <= m2 <= 12 and 1 <= d2 <= 31:
            if m1 == m2:
                return f"{d1}{EN_DASH}{d2} {MONTH_NAMES[m1 - 1]}"
            return f"{d1} {MONTH_NAMES[m1 - 1]}{EN_DASH}{d2} {MONTH_NAMES[m2 - 1]}"
    iso = _ISO_DATE.fullmatch(raw)
    if iso is not None:
        iso_year, month_s, day_s = iso.group(1), iso.group(2), iso.group(3)
        month_num = int(month_s)
        day_num = int(day_s)
        if 1 <= month_num <= 12 and 1 <= day_num <= 31:
            day_month = f"{day_num} {MONTH_NAMES[month_num - 1]}"
            if year and year.startswith(iso_year):
                return day_month
            return f"{day_month} {iso_year}"
    normalized = re.sub(r"(?<=\d)\s*+[-\u2010-\u2014]\s*+(?=\d)", EN_DASH, raw)
    if year:
        base_year = year[:4] if len(year) >= 4 and year[:4].isdigit() else year
        if normalized.endswith(f" {base_year}"):
            trimmed = normalized[: -(len(base_year) + 1)].rstrip(", ")
            if trimmed:
                return trimmed
    return normalized


def published_day_month(source: Mapping[str, Any], year: str | None) -> str:
    raw = clean_text(source.get("published_date")) or clean_text(source.get("date"))
    if raw:
        return format_day_month_str(raw, year)
    struct = source.get("published_date_struct")
    if isinstance(struct, Mapping):
        return format_day_month_from_date_obj(struct, year)
    return ""


def ends_terminal(parts: Sequence[tuple[str, bool]]) -> bool:
    for piece, _italic in reversed(parts):
        stripped = piece.rstrip()
        if stripped:
            return stripped[-1] in ".!?"
    return False


def join_sentences(items: Sequence[str]) -> str:
    out = ""
    for raw in items:
        piece = raw.strip()
        if not piece:
            continue
        if not out:
            out = piece
        elif out[-1] in ".!?":
            out += " " + piece
        else:
            out += ". " + piece
    return out


def format_ctr_locator(doi: str | None, url: str | None, accessed: str | None, *, web: bool) -> str:
    if doi:
        line = f"Available at: https://doi.org/{doi}"
        if web and accessed:
            line += f" (Accessed: {accessed})"
        return line
    if url:
        line = f"Available at: {url}"
        if web and accessed:
            line += f" (Accessed: {accessed})"
        return line
    if web and accessed:
        return f"(Accessed: {accessed})"
    return ""


def finish_styled_line(parts: list[tuple[str, bool]]) -> StyledLine:
    cleaned_parts = [
        (clean_p, italic) for piece, italic in parts if (clean_p := strip_control_and_bidi(piece))
    ]
    text = "".join(piece for piece, _italic in cleaned_parts).rstrip()
    # CTR 13th omits the trailing full stop when an entry ends directly with a DOI or URL.
    if text and text[-1] not in ".!?" and _ENDS_WITH_URL_RE.search(text) is None:
        cleaned_parts.append((".", False))
    raw_runs = tuple(TextRun(piece, italic=italic) for piece, italic in cleaned_parts if piece)
    runs = italicize_et_al_runs(raw_runs)
    plain = "".join(run.text for run in runs).strip()
    return StyledLine(text=plain, runs=runs)


def resolve_author_string(source: Mapping[str, Any], style: Mapping[str, Any] | None) -> str:
    """Resolve formatted author text from structured ``authors``, plain ``author``, or standalone ``editors``."""
    author = structured_author_text(source, style)
    if not author:
        raw_author = clean_text(source.get("author"))
        if raw_author:
            if "\n" in raw_author or "\r" in raw_author:
                raw_author = re.sub(r"\s++", " ", raw_author).strip()
            author = format_harvard_author(
                raw_author,
                organisation=source.get("organisation") is True,
            )
    if not author:
        author = standalone_editor_author_text(source, style)
    return author


def format_version_ctr(value: object) -> str:
    """Format a software/dataset version label for CTR (``Version 29`` or verbatim)."""
    return format_version_value(
        value,
        prefix_word="Version",
        strip_upper_v=True,
        clean_fn=clean_str,
    )


def resolve_mapping_source_type(source: Mapping[str, Any]) -> SourceType:
    raw = clean_str(source.get("source_type")) or clean_str(source.get("type"))
    return normalize_source_type(raw)


def normalize_ctr_pages(raw_pages: str | None) -> str | None:
    """Format CTR 13th page ranges with en-dashes and full unelided end numbers."""
    if not raw_pages:
        return None
    cleaned = raw_pages.strip()
    if not cleaned:
        return None
    return normalize_page_ranges(cleaned, dash=EN_DASH, expand=True)


def format_locator_ctr(
    locator: Locator | str | None,
    *,
    page_single: str = "p.",
    page_range: str = "pp.",
) -> str:
    """Format an in-text locator for CTR 13th (en-dashes and full page ranges)."""
    rendered = format_locator(locator, page_single=page_single, page_range=page_range)
    if not rendered:
        return ""
    if isinstance(locator, Locator) and locator.kind in {"timestamp", "other"}:
        return rendered
    return normalize_ctr_pages(rendered) or rendered


def format_ctr_work_title(
    source: Mapping[str, Any],
    raw_title: str,
    *,
    keep_title_case: bool = False,
    provenance_key: str = "title",
) -> str:
    """Format a CTR 13th reference-list work title in sentence case (protecting proper nouns & provenance)."""
    if not raw_title or keep_title_case:
        return raw_title
    fp = source.get("field_provenance")
    prov: FieldProvenance | str | None = fp.get(provenance_key) if isinstance(fp, Mapping) else None
    raw_casing = clean_str(source.get("title_casing")) if provenance_key == "title" else ""
    cur_casing: TitleCasing = (
        raw_casing if raw_casing in {"raw", "sentence", "title"} else "raw"  # type: ignore[assignment]
    )
    return format_title(
        raw_title,
        target_casing="sentence",
        current_casing=cur_casing,
        provenance=prov,
        capitalize_after_colon=False,
    )
