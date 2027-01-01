"""Cohesive date parsing, coercion, and serialization for Camp Cite ``PartialDate``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from camp_cite._coerce_scalars import (
    MAX_DATE_FIELD_LEN,
    clean_bib_text,
    clean_scalar,
    sanitize_text_field,
)
from camp_cite.model import DateStatus, PartialDate

_MONTH_NAMES: Final[tuple[str, ...]] = (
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

_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_YM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})$")
_ISO_YMD_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(?:(\d{2})-)?(\d{2})$"
)
_ISO_YM_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4})-(\d{2})\s*+[/\u2013\u2014]\s*+(?:(\d{4})-)?(\d{2})$"
)
_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(\d{1,4})$",
    re.IGNORECASE,
)
_ONGOING_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ca\.\s*+)?(\d{1,4})\s*+[/\-\u2013\u2014]\s*+(present|ongoing)$",
    re.IGNORECASE,
)
_CIRCA_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"^ca\.\s*+(\d{1,4})\b", re.IGNORECASE)
_YEAR_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})\b")

_DATE_STATUS_ALIASES: Final[dict[str, DateStatus]] = {
    "no date": "no_date",
    "n.d.": "no_date",
    "n.d": "no_date",
    "nd": "no_date",
    "in press": "in_press",
    "forthcoming": "forthcoming",
    "advance online": "advance_online",
}
_VALID_DATE_STATUSES: Final[dict[str, DateStatus]] = {
    "published": "published",
    "in_press": "in_press",
    "forthcoming": "forthcoming",
    "advance_online": "advance_online",
    "no_date": "no_date",
}
_INT_DATE_FIELDS: Final[tuple[str, ...]] = (
    "year",
    "month",
    "day",
    "end_year",
    "end_month",
    "end_day",
)


def _is_valid_month_day(month: int, day: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= 31


def _parse_iso_range(target: str) -> PartialDate | None:
    ymd_range = _ISO_YMD_RANGE_RE.fullmatch(target)
    if ymd_range is not None:
        y1, m1, d1 = int(ymd_range.group(1)), int(ymd_range.group(2)), int(ymd_range.group(3))
        y2 = int(ymd_range.group(4)) if ymd_range.group(4) is not None else y1
        m2 = int(ymd_range.group(5)) if ymd_range.group(5) is not None else m1
        d2 = int(ymd_range.group(6))
        if _is_valid_month_day(m1, d1) and _is_valid_month_day(m2, d2):
            return PartialDate(
                year=y1,
                month=m1,
                day=d1,
                end_year=y2,
                end_month=m2,
                end_day=d2,
                status="published",
                raw=target,
            )
    ym_range = _ISO_YM_RANGE_RE.fullmatch(target)
    if ym_range is not None:
        y1, m1 = int(ym_range.group(1)), int(ym_range.group(2))
        y2 = int(ym_range.group(3)) if ym_range.group(3) is not None else y1
        m2 = int(ym_range.group(4))
        if 1 <= m1 <= 12 and 1 <= m2 <= 12:
            return PartialDate(
                year=y1,
                month=m1,
                end_year=y2,
                end_month=m2,
                status="published",
                raw=target,
            )
    return None


def _parse_iso_single(pub: str) -> PartialDate | None:
    ymd = _ISO_YMD_RE.fullmatch(pub)
    if ymd is not None:
        month, day = int(ymd.group(2)), int(ymd.group(3))
        if _is_valid_month_day(month, day):
            return PartialDate(
                year=int(ymd.group(1)),
                month=month,
                day=day,
                status="published",
                raw=pub,
            )
    ym = _ISO_YM_RE.fullmatch(pub)
    if ym is not None:
        month = int(ym.group(2))
        if 1 <= month <= 12:
            return PartialDate(year=int(ym.group(1)), month=month, status="published", raw=pub)
    return None


def _parse_year_range_or_circa(primary: str, target: str) -> PartialDate | None:
    yr_range = _YEAR_RANGE_RE.fullmatch(primary)
    if yr_range is not None:
        y1_s, y2_s = yr_range.group(1), yr_range.group(2)
        y1, y2 = int(y1_s), int(y2_s)
        if y2 >= y1 and (len(y1_s) < 4 or len(y2_s) == 4):
            return PartialDate(
                year=y1,
                end_year=y2,
                circa=primary.casefold().startswith("ca."),
                status="published",
                raw=primary,
            )
    ongoing = _ONGOING_YEAR_RANGE_RE.fullmatch(primary)
    if ongoing is not None:
        y1 = int(ongoing.group(1))
        tail = ongoing.group(2).lower()
        is_circa = primary.casefold().startswith("ca.")
        prefix = "ca. " if is_circa else ""
        return PartialDate(
            year=y1,
            circa=is_circa,
            status="published",
            raw=f"{prefix}{y1}\u2013{tail}",
        )
    circa_m = _CIRCA_YEAR_RE.match(primary)
    if circa_m is not None:
        return PartialDate(
            year=int(circa_m.group(1)),
            circa=True,
            status="published",
            raw=target,
        )
    return None


def parse_partial_date(raw_year: str, raw_pub: str) -> PartialDate | None:
    """Parse ISO dates, date ranges, circa years, and date statuses into ``PartialDate``."""
    pub = clean_bib_text(raw_pub, max_len=MAX_DATE_FIELD_LEN)
    yr = clean_bib_text(raw_year, max_len=MAX_DATE_FIELD_LEN)
    if not pub and not yr:
        return None
    target = pub or yr
    if (parsed := _parse_iso_range(target)) is not None:
        return parsed
    if (parsed := _parse_iso_single(pub)) is not None:
        return parsed
    primary = yr or pub
    if (parsed := _parse_year_range_or_circa(primary, target)) is not None:
        return parsed
    if (status := _DATE_STATUS_ALIASES.get(primary.casefold())) is not None:
        return PartialDate(status=status, raw=primary)
    if (year_match := _YEAR_PREFIX_RE.match(primary)) is not None:
        return PartialDate(year=int(year_match.group(1)), status="published", raw=target)
    return PartialDate(status="published", raw=target)


def _optional_int_field(mapping: Mapping[str, Any], key: str) -> int | None:
    value = mapping.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def coerce_partial_date(raw_val: object) -> PartialDate | None:
    """Coerce a ``PartialDate``, dict, or string into a ``PartialDate`` (or ``None``)."""
    if raw_val is None:
        return None
    if isinstance(raw_val, PartialDate):
        return raw_val
    if isinstance(raw_val, Mapping):
        raw_status = clean_scalar(raw_val.get("status"))
        status_val = _VALID_DATE_STATUSES.get(raw_status, "published")
        return PartialDate(
            year=_optional_int_field(raw_val, "year"),
            month=_optional_int_field(raw_val, "month"),
            day=_optional_int_field(raw_val, "day"),
            end_year=_optional_int_field(raw_val, "end_year"),
            end_month=_optional_int_field(raw_val, "end_month"),
            end_day=_optional_int_field(raw_val, "end_day"),
            season=sanitize_text_field(
                clean_scalar(raw_val.get("season")), max_len=MAX_DATE_FIELD_LEN
            )
            or None,
            status=status_val,
            circa=raw_val.get("circa") is True,
            raw=sanitize_text_field(clean_scalar(raw_val.get("raw")), max_len=MAX_DATE_FIELD_LEN),
        )
    text = clean_scalar(raw_val)
    return parse_partial_date("", text) if text else None


def partial_date_to_dict(date: PartialDate) -> dict[str, Any]:
    """Serialize a ``PartialDate`` losslessly into a plain dict."""
    out: dict[str, Any] = {}
    for attr in _INT_DATE_FIELDS:
        if (val := getattr(date, attr)) is not None:
            out[attr] = val
    if date.season is not None:
        out["season"] = date.season
    if date.status != "published":
        out["status"] = date.status
    if date.circa:
        out["circa"] = True
    if date.raw:
        out["raw"] = date.raw
    return out


def partial_date_year_and_published(date: PartialDate | None) -> tuple[str, str]:
    """Project a ``PartialDate`` into legacy ``(year, published_date)`` display strings."""
    if date is None or date.status == "no_date":
        return ("", "")
    if date.status == "in_press":
        return ("in press", "")
    if date.status == "forthcoming":
        return ("forthcoming", "")
    stripped_raw = date.raw.strip()
    ongoing_raw = _ONGOING_YEAR_RANGE_RE.fullmatch(stripped_raw) if stripped_raw else None
    if ongoing_raw is not None:
        prefix = "ca. " if date.circa else ""
        return (f"{prefix}{int(ongoing_raw.group(1))}\u2013{ongoing_raw.group(2).lower()}", "")
    year_str = str(date.year) if date.year is not None else stripped_raw
    if date.year is not None and date.month is not None and date.day is not None:
        if _is_valid_month_day(date.month, date.day):
            return (year_str, f"{date.year:04d}-{date.month:02d}-{date.day:02d}")
    if stripped_raw and stripped_raw != year_str:
        return (year_str, stripped_raw)
    return (year_str, "")


def partial_date_accessed(date: PartialDate | None) -> str:
    """Project an accessed ``PartialDate`` into a human-readable accessed string."""
    if date is None:
        return ""
    if date.raw.strip():
        return date.raw.strip()
    if date.year is not None and date.month is not None and date.day is not None:
        if _is_valid_month_day(date.month, date.day):
            return f"{date.day} {_MONTH_NAMES[date.month - 1]} {date.year}"
    if date.year is not None and date.month is not None and 1 <= date.month <= 12:
        return f"{_MONTH_NAMES[date.month - 1]} {date.year}"
    if date.year is not None:
        return str(date.year)
    return ""


def coerce_published_date(source: Mapping[str, Any]) -> PartialDate | None:
    """Extract and coerce ``published_date`` from structured or legacy mapping keys."""
    if isinstance(source.get("published_date_struct"), (PartialDate, Mapping)):
        return coerce_partial_date(source.get("published_date_struct"))
    raw_pub_obj = source.get("published_date") or source.get("date")
    raw_year = clean_scalar(source.get("year"))
    if isinstance(raw_pub_obj, (PartialDate, Mapping)):
        return coerce_partial_date(raw_pub_obj)
    raw_pub_str = clean_scalar(raw_pub_obj)
    return parse_partial_date(raw_year, raw_pub_str) if (raw_year or raw_pub_str) else None


def coerce_accessed_date(source: Mapping[str, Any]) -> PartialDate | None:
    """Extract and coerce ``accessed_date`` from structured or legacy mapping keys."""
    if isinstance(source.get("accessed_date_struct"), (PartialDate, Mapping)):
        return coerce_partial_date(source.get("accessed_date_struct"))
    if isinstance(source.get("accessed_date"), (PartialDate, Mapping)):
        return coerce_partial_date(source.get("accessed_date"))
    accessed_raw = clean_bib_text(
        clean_scalar(source.get("accessed")) or clean_scalar(source.get("accessed_date")),
        max_len=MAX_DATE_FIELD_LEN,
    )
    if not accessed_raw:
        return None
    iso_acc = _ISO_YMD_RE.fullmatch(accessed_raw)
    if iso_acc is not None:
        month, day = int(iso_acc.group(2)), int(iso_acc.group(3))
        if _is_valid_month_day(month, day):
            return PartialDate(year=int(iso_acc.group(1)), month=month, day=day, raw=accessed_raw)
    return PartialDate(raw=accessed_raw)
