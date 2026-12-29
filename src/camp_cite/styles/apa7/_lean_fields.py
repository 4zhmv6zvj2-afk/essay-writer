"""Field-level encoders (URLs, DOIs, contributors, dates, locators) for APA 7th Lean wire payloads."""

from __future__ import annotations

import calendar
import re
from typing import Any, Final
from urllib.parse import urlsplit

from camp_cite.identifiers import canonical_url
from camp_cite.model import Contributor, Locator, PartialDate, SourceCard
from camp_cite.names import normalize_surname_case
from camp_cite.pages import is_roman_numeral, page_label
from camp_cite.styles._field_common import (
    EN_DASH,
    MONTH_NAMES,
    effective_bib_date_obj_common,
    normalize_page_ranges,
)
from camp_cite.styles._style_common import (
    display_doi,
    expand_numeric_page_range,
)
from camp_cite.styles.apa7._author_text import clean_str, format_initials
from camp_cite.styles.harvard_ctr._lean_fields import is_bce_date
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text

__all__ = [
    "encode_apa_contributor",
    "encode_apa_date_status",
    "encode_apa_locator",
    "encode_apa_page_string",
    "encode_apa_partial_date",
    "is_bce_date",
    "normalize_apa_doi_for_lean",
    "normalize_apa_url_for_lean",
]

_KNOWN_LEAN_ROLES: Final[frozenset[str]] = frozenset(
    {"author", "editor", "translator", "compiler", "illustrator", "narrator"}
)
_MONTH_MAP: Final[dict[str, int]] = {
    **{m.casefold(): i for i, m in enumerate(MONTH_NAMES, start=1)},
    **{m[:3].casefold(): i for i, m in enumerate(MONTH_NAMES, start=1)},
    "sept": 9,
}
_APA_CUSTOM_LOCATOR_LABELS: Final[dict[str, tuple[str, str]]] = {
    "chapter": ("Chapter", "Chapters"),
    "section": ("Section", "Sections"),
    "table": ("Table", "Tables"),
    "figure": ("Figure", "Figures"),
    "line": ("line", "lines"),
}
_STATUTE_PREFIXED_RE: Final[re.Pattern[str]] = re.compile(
    r"^(§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)\s)\s*+(.+)$",
    re.IGNORECASE,
)
_DOI_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:doi:\s*+|(?:https?://)?(?:(?:dx|www)\.)?doi\.org(?::(?:80|443))?/)",
    re.IGNORECASE,
)
_VALID_DOI_BODY_RE: Final[re.Pattern[str]] = re.compile(r"^10\.\d{4,9}/\S+$")
_RANGE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"\s*+[-\u2010\u2011\u2013\u2014]\s*+")
_CIRCA_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:ca?\.?|circa)\s++", re.IGNORECASE)
_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_ISO_YM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{1,2})$")
_YEAR_RANGE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})\s*+[-\u2013\u2014]\s*+(\d{4})$")
_US_MDY_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]+)\s++(\d{1,2}),?\s++(\d{4})$")
_UK_DMY_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{1,2})\s++([A-Za-z]+),?\s++(\d{4})$")
_MY_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]+)\s++(\d{4})$")
_YEAR_MD_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4}),?\s++([A-Za-z]+)\s++(\d{1,2})\s*+[-\u2013\u2014]\s*+(?:([A-Za-z]+)\s++)?(\d{1,2})$"
)
_SEASON_YEAR_RE: Final[re.Pattern[str]] = re.compile(
    r"^(Spring|Summer|Fall|Autumn|Winter)(?:\s*+[-\u2013\u2014]\s*+(Spring|Summer|Fall|Autumn|Winter))?,?\s++(\d{4})$",
    re.IGNORECASE,
)
_YEAR_SEASON_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d{4}),?\s++(Spring|Summer|Fall|Autumn|Winter)(?:\s*+[-\u2013\u2014]\s*+(Spring|Summer|Fall|Autumn|Winter))?$",
    re.IGNORECASE,
)
_TIMESTAMP_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?)\s*+[-\u2010\u2011\u2012\u2013\u2014]\s*+(\d{1,2}:\d{2}(?::\d{2})?)"
)


def normalize_apa_doi_for_lean(raw: str) -> str | None:
    """Canonicalize any valid DOI form to ``https://doi.org/10....`` without trailing dot."""
    cleaned = sanitize_clean_text(raw).strip()
    if not cleaned:
        return None
    body = display_doi(cleaned)
    if not body:
        return None
    while updated := _DOI_PREFIX_RE.sub("", body).strip().rstrip("."):
        if updated == body:
            break
        body = updated
    if _VALID_DOI_BODY_RE.fullmatch(body) is None:
        return None
    candidate = sanitize_clean_text(f"https://doi.org/{body}").rstrip(".").strip()
    if not candidate or any(ch.isspace() for ch in candidate):
        return None
    parsed = urlsplit(candidate)
    if "@" in parsed.netloc:
        return None
    return candidate


def normalize_apa_url_for_lean(raw: str) -> str | None:
    """Normalize an HTTP(S) URL for Lean wire validation, rejecting userinfo and trailing dots."""
    cleaned = sanitize_clean_text(raw).strip()
    if not cleaned:
        return None
    norm = sanitize_clean_text(canonical_url(cleaned)).rstrip(".").strip()
    if not norm or any(ch.isspace() for ch in norm):
        return None
    parsed = urlsplit(norm)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or "@" in parsed.netloc:
        return None
    return norm


def _encode_role(role: str) -> str | dict[str, str]:
    raw = clean_field_text(role)
    key = raw.casefold()
    if not key or key in _KNOWN_LEAN_ROLES:
        return key or "author"
    return {"custom": raw}


def _resolve_apa_person_surname(contributor: Contributor) -> str:
    family = normalize_surname_case(clean_field_text(contributor.family))
    ndp = clean_field_text(contributor.non_dropping_particle)
    if ndp and family and not family.casefold().startswith(ndp.casefold() + " "):
        return f"{ndp} {family}"
    return family or ndp or clean_field_text(contributor.literal)


def _is_literal_org(contributor: Contributor) -> bool:
    return (
        bool(contributor.literal.strip())
        and not contributor.family.strip()
        and not contributor.given.strip()
        and not contributor.is_mononym
        and not contributor.static_ordering
    )


def _encode_apa_org(contributor: Contributor) -> dict[str, Any] | None:
    name = clean_field_text(contributor.literal or contributor.family)
    if not name:
        return None
    org: dict[str, Any] = {"kind": "organisation", "name": name}
    if short := clean_field_text(contributor.organisation_abbreviation or ""):
        org["shortName"] = short
    if parent := clean_field_text(contributor.parent_organisation or ""):
        org["parentName"] = parent
    return org


def _encode_apa_special_person(contributor: Contributor, role: str) -> dict[str, Any] | None:
    if contributor.is_mononym:
        mononym = clean_field_text(contributor.literal or contributor.family)
        if not mononym:
            return None
        out: dict[str, Any] = {
            "kind": "person",
            "surname": mononym,
            "initials": "",
            "role": _encode_role(role),
            "isMononym": True,
        }
    else:
        literal = clean_field_text(contributor.literal)
        static_surname = literal or clean_field_text(contributor.family)
        static_initials = "" if literal else clean_field_text(contributor.given)
        if not static_surname and not static_initials:
            return None
        out = {
            "kind": "person",
            "surname": static_surname or static_initials,
            "initials": "" if not static_surname else static_initials,
            "role": _encode_role(role),
            "isStaticOrder": True,
        }
    if suf := clean_field_text(contributor.suffix):
        out["suffix"] = suf
    return out


def encode_apa_contributor(
    contributor: Contributor,
    *,
    role_override: str | None = None,
) -> dict[str, Any] | None:
    """Encode one Core ``Contributor`` into an APA 7th Lean wire ``Contributor`` dict."""
    if contributor.is_organisation or _is_literal_org(contributor):
        return _encode_apa_org(contributor)
    role = role_override if role_override is not None else (contributor.role or "author")
    if contributor.is_mononym or contributor.static_ordering:
        return _encode_apa_special_person(contributor, role)
    surname = _resolve_apa_person_surname(contributor)
    if not surname:
        return None
    person: dict[str, Any] = {
        "kind": "person",
        "surname": surname,
        "initials": sanitize_clean_text(format_initials(contributor.given)),
        "role": _encode_role(role),
    }
    if dp := clean_field_text(contributor.dropping_particle):
        person["particle"] = dp
    if suf := clean_field_text(contributor.suffix):
        person["suffix"] = suf
    return person


def _parse_raw_date_dict(raw: str) -> dict[str, Any] | None:
    text = clean_field_text(raw)
    if not text or len(text) > 120:
        return None
    circa = False
    if m_circa := _CIRCA_PREFIX_RE.match(text):
        circa = True
        text = text[m_circa.end() :].strip()
    parsed = _parse_raw_date_body(text)
    if parsed is None:
        return None
    if circa:
        parsed["circa"] = True
    return parsed


def _format_season_match(first: str, second: str | None) -> str:
    if second:
        return f"{first.capitalize()}{EN_DASH}{second.capitalize()}"
    return first.capitalize()


def _parse_numeric_date_body(text: str) -> dict[str, Any] | None:
    if m := _YEAR_RANGE_RE.fullmatch(text):
        return {"year": int(m.group(1)), "endYear": int(m.group(2))}
    if m := _ISO_YMD_RE.fullmatch(text):
        return {"year": int(m.group(1)), "month": int(m.group(2)), "day": int(m.group(3))}
    if m := _ISO_YM_RE.fullmatch(text):
        return {"year": int(m.group(1)), "month": int(m.group(2))}
    if text.isascii() and text.isdigit() and 1 <= len(text) <= 4:
        return {"year": int(text)}
    return None


def _parse_raw_date_body(text: str) -> dict[str, Any] | None:
    if (numeric := _parse_numeric_date_body(text)) is not None:
        return numeric
    if m := _YEAR_MD_RANGE_RE.fullmatch(text):
        month = _MONTH_MAP.get(m.group(2).casefold())
        if month is None:
            return None
        out: dict[str, Any] = {"year": int(m.group(1)), "month": month, "day": int(m.group(3))}
        if m.group(4) and (end_m := _MONTH_MAP.get(m.group(4).casefold())) is not None:
            out["endMonth"] = end_m
        out["endDay"] = int(m.group(5))
        return out
    for pattern, y_idx, m_idx, d_idx in (
        (_US_MDY_RE, 3, 1, 2),
        (_UK_DMY_RE, 3, 2, 1),
        (_MY_RE, 2, 1, 0),
    ):
        if m := pattern.fullmatch(text):
            if (month := _MONTH_MAP.get(m.group(m_idx).casefold())) is None:
                continue
            res: dict[str, Any] = {"year": int(m.group(y_idx)), "month": month}
            if d_idx:
                res["day"] = int(m.group(d_idx))
            return res
    if m := _SEASON_YEAR_RE.fullmatch(text):
        return {"year": int(m.group(3)), "season": _format_season_match(m.group(1), m.group(2))}
    if m := _YEAR_SEASON_RE.fullmatch(text):
        return {"year": int(m.group(1)), "season": _format_season_match(m.group(2), m.group(3))}
    return None


def _valid_day(year: int, month: int, day: int) -> bool:
    if not (1 <= month <= 12):
        return False
    return 1 <= day <= calendar.monthrange(year, month)[1]


def _apply_end_date_bounds(out: dict[str, Any], raw_dict: dict[str, Any], year: int) -> None:
    end_year = raw_dict.get("endYear")
    if isinstance(end_year, int) and year <= end_year <= 9999:
        out["endYear"] = end_year
    eff_end_year = out.get("endYear", year)
    end_month = raw_dict.get("endMonth")
    if (
        "month" in out
        and isinstance(end_month, int)
        and 1 <= end_month <= 12
        and (eff_end_year != year or end_month >= out["month"])
    ):
        out["endMonth"] = end_month
    eff_end_month = out.get("endMonth", out.get("month"))
    end_day = raw_dict.get("endDay")
    if (
        "day" in out
        and isinstance(eff_end_month, int)
        and isinstance(end_day, int)
        and _valid_day(eff_end_year, eff_end_month, end_day)
        and (eff_end_year != year or eff_end_month != out["month"] or end_day >= out["day"])
    ):
        out["endDay"] = end_day


def _clamp_partial_date(raw_dict: dict[str, Any]) -> dict[str, Any] | None:
    year = int(raw_dict["year"])
    if not (1 <= year <= 9999):
        return None
    out: dict[str, Any] = {"year": year}
    month, day = raw_dict.get("month"), raw_dict.get("day")
    if isinstance(month, int) and 1 <= month <= 12:
        out["month"] = month
        if isinstance(day, int) and _valid_day(year, month, day):
            out["day"] = day
    _apply_end_date_bounds(out, raw_dict, year)
    if season := clean_field_text(str(raw_dict.get("season", "") or "")):
        out["season"] = season
    if raw_dict.get("circa"):
        out["circa"] = True
    return out


def encode_apa_partial_date(date: PartialDate | None) -> dict[str, Any] | None:
    """Encode a Core ``PartialDate`` (including ranges, seasons, and ``circa``) for Lean."""
    if date is None:
        return None
    if date.year is None:
        parsed = _parse_raw_date_dict(date.raw)
        if parsed is None:
            return None
        if date.circa:
            parsed["circa"] = True
        return _clamp_partial_date(parsed)
    merged: dict[str, Any] = {
        "year": date.year,
        "month": date.month,
        "day": date.day,
        "endYear": date.end_year,
        "endMonth": date.end_month,
        "endDay": date.end_day,
        "season": date.season,
        "circa": date.circa,
    }
    if date.month is None and date.raw.strip():
        parsed = _parse_raw_date_dict(date.raw) or _parse_raw_date_dict(f"{date.raw} {date.year}")
        if parsed is not None and parsed.get("year") == date.year:
            for key in ("month", "day", "endYear", "endMonth", "endDay", "season"):
                if merged.get(key) is None and parsed.get(key) is not None:
                    merged[key] = parsed[key]
    return _clamp_partial_date(merged)


def encode_apa_date_status(card: SourceCard) -> dict[str, Any]:
    """Encode publication date (with ``conference_date`` fallback) as Lean ``DateStatus``."""
    date = effective_bib_date_obj_common(card, clean_fn=clean_str)
    if date is None:
        return {"status": "no_date"}
    if date.status in {"no_date", "in_press", "forthcoming"}:
        return {"status": date.status}
    encoded = encode_apa_partial_date(date)
    if date.status == "advance_online":
        return {"status": "advance_online", "date": encoded} if encoded else {"status": "in_press"}
    return {"status": "published", "date": encoded} if encoded else {"status": "no_date"}


def _safe_ascii_int(token: str, *, max_digits: int = 18) -> int | None:
    if not (token.isascii() and token.isdigit() and 1 <= len(token) <= max_digits):
        return None
    return int(token)


def _encode_expanded_span(start: str, end: str) -> dict[str, Any]:
    if start.isascii() and start.isdigit() and end.isascii() and end.isdigit():
        expanded = expand_numeric_page_range(start, end)
        s_num = _safe_ascii_int(start)
        f_num = _safe_ascii_int(expanded)
        if s_num is not None and f_num is not None and 1 <= s_num <= f_num:
            return {"kind": "numericRange", "start": s_num, "finish": f_num}
        if s_num is not None and len(end) <= 18:
            return {"kind": "custom", "text": f"pp. {start}{EN_DASH}{expanded}"}
        return {"kind": "alphaRange", "start": start, "finish": expanded}
    if is_roman_numeral(start) and is_roman_numeral(end):
        return {"kind": "roman", "value": f"{start}{EN_DASH}{end}"}
    return {"kind": "alphaRange", "start": start, "finish": end}


def encode_apa_page_string(raw_pages: str) -> dict[str, Any] | None:
    """Encode a page or page-range string with APA range expansion for Lean."""
    cleaned = clean_field_text(page_label(raw_pages) or "")
    if not cleaned:
        return None
    if "," in cleaned:
        parts = [
            f"{p[0]}{EN_DASH}{expand_numeric_page_range(p[0], p[1])}"
            if len(p := _RANGE_SPLIT_RE.split(tok, maxsplit=1)) == 2 and p[0] and p[1]
            else tok
            for raw_tok in cleaned.split(",")
            if (tok := raw_tok.strip())
        ]
        return {"kind": "list", "pages": parts} if parts else None
    span = _RANGE_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(span) == 2 and span[0] and span[1]:
        return _encode_expanded_span(span[0], span[1])
    single_num = _safe_ascii_int(cleaned)
    if single_num is not None and single_num >= 1:
        return {"kind": "single", "page": single_num}
    if is_roman_numeral(cleaned):
        return {"kind": "roman", "value": cleaned}
    return {"kind": "custom", "text": f"p. {cleaned}"}


def _is_plural_locator(val: str, end: str) -> bool:
    return bool(end) or "," in val or "-" in val or EN_DASH in val


def _encode_apa_paragraph_locator(val: str, end: str) -> dict[str, Any]:
    start_num = _safe_ascii_int(val)
    end_num = _safe_ascii_int(end) if end else None
    valid_end = not end or (end_num is not None and start_num is not None and end_num >= start_num)
    if start_num is not None and start_num >= 1 and valid_end:
        out: dict[str, Any] = {"kind": "para", "start": start_num}
        if end_num is not None:
            out["finish"] = end_num
        return out
    body = f"{val}{EN_DASH}{end}" if end else normalize_page_ranges(val, dash=EN_DASH, expand=False)
    lbl = "paras." if _is_plural_locator(val, end) else "para."
    return {"kind": "custom", "text": f"{lbl} {body}"}


def _encode_apa_statute_locator(val: str, end: str, raw: str) -> dict[str, Any]:
    for source_text in (raw, val):
        match = _STATUTE_PREFIXED_RE.match(source_text) if source_text else None
        if match is not None:
            prefix_lbl = match.group(1).strip()
            body = normalize_page_ranges(match.group(2).strip(), dash=EN_DASH, expand=False)
            if end and EN_DASH not in body:
                body = f"{body}{EN_DASH}{end}"
            return {"kind": "statute", "pinpoint": f"{prefix_lbl} {body}"}
    body = f"{val}{EN_DASH}{end}" if end else normalize_page_ranges(val, dash=EN_DASH, expand=False)
    lbl = "\u00a7\u00a7" if _is_plural_locator(val, end) else "\u00a7"
    return {"kind": "statute", "pinpoint": f"{lbl} {body}"}


def encode_apa_locator(locator: Locator | None) -> dict[str, Any] | None:
    """Encode a Core ``Locator`` into an APA 7th Lean wire ``Locator`` dict."""
    if locator is None:
        return None
    val = clean_field_text(locator.value)
    end = clean_field_text(locator.end_value or "")
    raw = clean_field_text(locator.raw)
    if not val and not raw:
        return None
    if locator.kind in {"page", "page_range"}:
        return _encode_expanded_span(val, end) if end else encode_apa_page_string(val or raw)
    if locator.kind == "paragraph":
        return _encode_apa_paragraph_locator(val, end)
    if locator.kind == "timestamp":
        ts = f"{val}{EN_DASH}{end}" if end else _TIMESTAMP_RANGE_RE.sub(rf"\1{EN_DASH}\2", val)
        return {"kind": "timestamp", "value": ts}
    if locator.kind == "other":
        return {"kind": "custom", "text": raw or val}
    if locator.kind == "statute_section":
        return _encode_apa_statute_locator(val, end, raw)
    single_lbl, plural_lbl = _APA_CUSTOM_LOCATOR_LABELS.get(locator.kind, ("", ""))
    body = f"{val}{EN_DASH}{end}" if end else normalize_page_ranges(val, dash=EN_DASH, expand=False)
    lbl = plural_lbl if _is_plural_locator(val, end) else single_lbl
    return {"kind": "custom", "text": f"{lbl} {body}".strip() if lbl else body}
