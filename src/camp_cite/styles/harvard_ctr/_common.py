"""Shared low-level helpers for UK Cite Them Right Harvard (one-way DAG leaf module)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from camp_cite.model import TextRun
from camp_cite.styles._field_common import EN_DASH as EN_DASH
from camp_cite.styles._field_common import MONTH_NAMES as MONTH_NAMES
from camp_cite.styles._field_common import ONGOING_YEAR_RANGE_RE as _ONGOING_YEAR_RANGE_RE
from camp_cite.styles._field_common import (
    format_day_month_span,
    format_edition_value,
    format_version_value,
)
from camp_cite.styles._shared_helpers import extract_embedded_year as extract_embedded_year
from camp_cite.styles._style_common import expand_numeric_page_range as expand_numeric_page_range
from camp_cite.styles._style_common import merge_runs as merge_runs
from camp_cite.styles.harvard_ctr._author_text import clean_str, clean_text

_CHAPTER_CONTAINER: Final[re.Pattern[str]] = re.compile(
    r"^(in\s++[^\s()][^()]*+\(\s*+eds?\.?\s*+\)\s++)(.+)$",
    re.IGNORECASE,
)
_ISO_DATE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_DATE_RANGE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(?:(\d{2})-)?(\d{2})$"
)
_ET_AL_RUN: Final[re.Pattern[str]] = re.compile(r"\bet\s++al\.")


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
    if not raw or (year and raw == year):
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
        iso_year, month_num, day_num = iso.group(1), int(iso.group(2)), int(iso.group(3))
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


def format_version_ctr(value: object) -> str:
    """Format a software/dataset version label for CTR (``Version 29`` or verbatim)."""
    return format_version_value(
        value,
        prefix_word="Version",
        strip_upper_v=True,
        clean_fn=clean_str,
    )
