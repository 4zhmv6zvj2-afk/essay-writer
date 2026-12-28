"""Field-level encoders (URLs, contributors, dates, locators) for the Lean CTR 13th wire contract."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite.coerce import normalize_source_type
from camp_cite.model import Contributor, Locator, PartialDate, SourceCard, SourceType
from camp_cite.names import normalize_surname_case
from camp_cite.pages import is_roman_numeral, page_label
from camp_cite.styles._field_common import EN_DASH, MONTH_NAMES
from camp_cite.styles._style_common import expand_numeric_page_range
from camp_cite.styles.harvard_ctr._author_text import given_initials
from camp_cite.styles.harvard_ctr._common import extract_embedded_year
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text

__all__ = [
    "LeanWireBoundsError",
    "WIRE_MAX_BYTES",
    "WIRE_MAX_DEPTH",
    "WIRE_MAX_ELEMENTS",
    "WIRE_MAX_STRING_LEN",
    "encode_contributor_for_lean",
    "encode_date_status_for_lean",
    "encode_locator_for_lean",
    "encode_page_string_for_lean",
    "encode_partial_date_for_lean",
    "is_bce_date",
    "join_initials_first_names",
    "normalize_url_for_lean",
    "resolve_record_creators_and_editors",
    "validate_wire_bounds",
]

WIRE_MAX_BYTES: Final[int] = 1_048_576
WIRE_MAX_DEPTH: Final[int] = 32
WIRE_MAX_ELEMENTS: Final[int] = 1_024
WIRE_MAX_STRING_LEN: Final[int] = 16_384
_PART_EDITOR_SECTIONS: Final[frozenset[str]] = frozenset(
    {"G1.6", "G1.7b", "G1.10", "G1.14a", "G1.14b", "G8.2"}
)
_OTHER_CONTRIBUTOR_CREATOR_SECTIONS: Final[frozenset[str]] = frozenset(
    {"G21.2", "G22.4", "G22.5", "G22.6", "G22.7"}
)


class LeanWireBoundsError(ValueError):
    """Raised before invoking ``camp-cite-cli`` when a request exceeds wire bounds."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


_KNOWN_LEAN_ROLES: Final[frozenset[str]] = frozenset(
    {"author", "editor", "translator", "compiler", "illustrator", "narrator"}
)
_BARE_DOI_RE: Final[re.Pattern[str]] = re.compile(r"^10\.\d{4,9}/\S+$")
_DOI_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^doi:\s*+", re.IGNORECASE)
_DOI_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:https?://)?(?:dx\.)?doi\.org/(.+)$", re.IGNORECASE
)
_HTTP_SCHEME_RE: Final[re.Pattern[str]] = re.compile(r"^(https?)://(\S+)$", re.IGNORECASE)
_RANGE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"\s*+[-\u2010\u2011\u2013\u2014]\s*+")
_ACT_SCENE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d+)\.(\d+):\s*+(\d+(?:[-\u2013]\d+)?)$"
)
_ISO_YMD_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_UK_DMY_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{1,2})\s++([A-Za-z]+),?\s++(\d{4})$")
_US_MDY_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]+)\s++(\d{1,2}),?\s++(\d{4})$")
_MY_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z]+)\s++(\d{4})$")
_BCE_ERA_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:BCE|BC)\b", re.IGNORECASE)
_MONTH_MAP: Final[dict[str, int]] = {
    **{m.casefold(): i for i, m in enumerate(MONTH_NAMES, start=1)},
    **{m[:3].casefold(): i for i, m in enumerate(MONTH_NAMES, start=1)},
    "sept": 9,
}
_STATUTE_PREFIXED_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)\s)",
    re.IGNORECASE,
)
_VERBATIM_LOCATOR_LABELS: Final[dict[str, tuple[str, str]]] = {
    "chapter": ("ch.", "chs."),
    "section": ("s.", "ss."),
    "figure": ("fig.", "figs."),
    "table": ("table", "tables"),
    "line": ("line", "lines"),
    "statute_section": ("s.", "ss."),
}


def normalize_url_for_lean(raw: str, *, is_doi: bool = False) -> str | None:
    """Normalize a URL or DOI to a Lean-valid ``http://``/``https://`` string without trailing dot."""
    cleaned = sanitize_clean_text(raw).strip()
    if not cleaned:
        return None
    if is_doi:
        cleaned = _DOI_PREFIX_RE.sub("", cleaned).strip()
    elif _DOI_PREFIX_RE.match(cleaned):
        candidate = _DOI_PREFIX_RE.sub("", cleaned).strip().rstrip(".")
        return f"https://doi.org/{candidate}" if _BARE_DOI_RE.fullmatch(candidate) else None
    cleaned = cleaned.rstrip(".").strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    doi_url = _DOI_URL_RE.fullmatch(cleaned)
    if doi_url is not None and is_doi:
        body = doi_url.group(1).rstrip(".")
        return f"https://doi.org/{body}" if body else None
    if _BARE_DOI_RE.fullmatch(cleaned):
        return f"https://doi.org/{cleaned}"
    if is_doi:
        return None
    scheme_m = _HTTP_SCHEME_RE.fullmatch(cleaned)
    if scheme_m is None:
        return None
    host_and_path = scheme_m.group(2).rstrip(".")
    if not host_and_path or host_and_path.startswith("/"):
        return None
    return f"{scheme_m.group(1).lower()}://{host_and_path}"


def _encode_role(role: str) -> str | dict[str, str]:
    cleaned = clean_field_text(role).casefold()
    if not cleaned or cleaned in _KNOWN_LEAN_ROLES:
        return cleaned or "author"
    return {"custom": clean_field_text(role)}


def _resolve_person_surname(contributor: Contributor) -> str:
    raw_family = clean_field_text(contributor.family)
    if contributor.given.strip():
        raw_family = normalize_surname_case(raw_family)
    ndp = clean_field_text(contributor.non_dropping_particle)
    if ndp and raw_family and not raw_family.startswith(ndp + " "):
        return f"{ndp} {raw_family}"
    return raw_family or ndp or clean_field_text(contributor.literal)


def encode_contributor_for_lean(
    contributor: Contributor,
    *,
    role_override: str | None = None,
) -> dict[str, Any] | None:
    """Encode one Core ``Contributor`` into a Lean wire ``Contributor`` dict."""
    if contributor.is_organisation:
        name = clean_field_text(contributor.literal or contributor.family)
        if not name:
            return None
        out: dict[str, Any] = {"kind": "organisation", "name": name}
        short = clean_field_text(contributor.organisation_abbreviation or "")
        if short:
            out["shortName"] = short
        return out

    role = role_override if role_override is not None else (contributor.role or "author")
    if contributor.is_mononym or (contributor.static_ordering and not contributor.given.strip()):
        mononym = clean_field_text(contributor.literal or contributor.family)
        if not mononym:
            return None
        mononym_person: dict[str, Any] = {
            "kind": "person",
            "surname": mononym,
            "initials": "",
            "role": _encode_role(role),
        }
        if suf := clean_field_text(contributor.suffix):
            mononym_person["suffix"] = suf
        return mononym_person

    surname = _resolve_person_surname(contributor)
    if not surname:
        return None
    person: dict[str, Any] = {
        "kind": "person",
        "surname": surname,
        "initials": sanitize_clean_text(given_initials(contributor.given)),
        "role": _encode_role(role),
    }
    dp = clean_field_text(contributor.dropping_particle)
    if dp:
        person["particle"] = dp
    if suf := clean_field_text(contributor.suffix):
        person["suffix"] = suf
    return person


def _format_initials_first_person(contributor: Contributor) -> str:
    if contributor.is_organisation:
        return clean_field_text(contributor.literal or contributor.family)
    ndp = clean_field_text(contributor.non_dropping_particle)
    dp = clean_field_text(contributor.dropping_particle)
    raw_fam = clean_field_text(contributor.family or contributor.literal)
    family = normalize_surname_case(raw_fam) if contributor.given.strip() else raw_fam
    parts = [p for p in (dp, ndp, family) if p and not family.startswith(p + " ")]
    surname = " ".join(parts) if parts else family
    if not surname:
        return ""
    inits = sanitize_clean_text(given_initials(contributor.given))
    base = f"{inits} {surname}" if inits else surname
    if suf := clean_field_text(contributor.suffix):
        return f"{base}, {suf}"
    return base


def join_initials_first_names(contributors: Sequence[Contributor]) -> str:
    """Format contributors as natural CTR initials-first names joined with ``and``."""
    names = [n for c in contributors if (n := _format_initials_first_person(c))]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def _parse_human_date(raw: str) -> tuple[int, int | None, int | None] | None:
    text = clean_field_text(raw)
    if not text:
        return None
    iso = _ISO_YMD_RE.fullmatch(text)
    if iso is not None:
        return int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
    uk = _UK_DMY_RE.fullmatch(text)
    if uk is not None and (m := _MONTH_MAP.get(uk.group(2).casefold())) is not None:
        return int(uk.group(3)), m, int(uk.group(1))
    us = _US_MDY_RE.fullmatch(text)
    if us is not None and (m := _MONTH_MAP.get(us.group(1).casefold())) is not None:
        return int(us.group(3)), m, int(us.group(2))
    my = _MY_RE.fullmatch(text)
    if my is not None and (m := _MONTH_MAP.get(my.group(1).casefold())) is not None:
        return int(my.group(2)), m, None
    if text.isdigit() and len(text) == 4:
        return int(text), None, None
    return None


def is_bce_date(date: PartialDate | None, raw_year: str = "") -> bool:
    """True when a PartialDate or raw year string represents a BCE/BC or non-positive year."""
    if date is not None:
        if date.year is not None and date.year <= 0:
            return True
        if date.raw and _BCE_ERA_RE.search(date.raw) is not None:
            return True
    return bool(raw_year and _BCE_ERA_RE.search(raw_year) is not None)


def _resolve_partial_date_parts(date: PartialDate) -> tuple[int | None, int | None, int | None]:
    year, month, day = date.year, date.month, date.day
    raw = date.raw.strip()
    if year is None and raw:
        parsed = _parse_human_date(raw)
        if parsed is not None:
            return parsed
    elif year is not None and month is None and raw:
        parsed = _parse_human_date(raw) or _parse_human_date(f"{raw} {year}")
        if parsed is not None and parsed[0] == year:
            return year, parsed[1], parsed[2]
    return year, month, day


def encode_partial_date_for_lean(date: PartialDate | None) -> dict[str, Any] | None:
    """Encode a Core ``PartialDate`` into a Lean wire ``PartialDate`` dict, or None."""
    if date is None:
        return None
    year, month, day = _resolve_partial_date_parts(date)
    if year is None or not (1 <= year <= 9999):
        return None
    out: dict[str, Any] = {"year": year}
    if month is not None and 1 <= month <= 12:
        out["month"] = month
        if day is not None and 1 <= day <= 31:
            out["day"] = day
    if date.end_year is not None and year <= date.end_year <= 9999:
        out["endYear"] = date.end_year
    season = clean_field_text(date.season or "")
    if season:
        out["season"] = season
    return out


def encode_date_status_for_lean(card: SourceCard) -> dict[str, Any]:
    """Encode a ``SourceCard`` publication date into a Lean wire ``DateStatus`` dict."""
    date = card.published_date
    stype = normalize_source_type(card.source_type)
    if date is None and stype == SourceType.CONFERENCE_PAPER:
        date = card.conference_date
    if date is None:
        if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}:
            embedded = extract_embedded_year(card.legal_citation) or extract_embedded_year(
                card.title
            )
            if embedded and embedded.isdigit():
                return {"status": "published", "date": {"year": int(embedded)}}
        return {"status": "no_date"}
    if date.status in {"no_date", "in_press", "forthcoming"}:
        return {"status": date.status}
    encoded = encode_partial_date_for_lean(date)
    if date.status == "advance_online":
        return (
            {"status": "advance_online", "date": encoded}
            if encoded is not None
            else {"status": "in_press"}
        )
    return (
        {"status": "published", "date": encoded} if encoded is not None else {"status": "no_date"}
    )


def _encode_page_span(start: str, end: str) -> dict[str, Any]:
    if start.isascii() and start.isdigit() and end.isascii() and end.isdigit():
        expanded = expand_numeric_page_range(start, end)
        return {"kind": "numericRange", "start": int(start), "finish": int(expanded)}
    if is_roman_numeral(start) and is_roman_numeral(end):
        return {"kind": "roman", "value": f"{start}{EN_DASH}{end}"}
    return {"kind": "alphaRange", "start": start, "finish": end}


def encode_page_string_for_lean(raw_pages: str) -> dict[str, Any] | None:
    """Encode a raw page or page-range string into a Lean wire ``Locator`` dict."""
    cleaned = clean_field_text(page_label(raw_pages) or "")
    if not cleaned:
        return None
    if "," in cleaned:
        parts = [p.strip() for p in cleaned.split(",") if p.strip()]
        return {"kind": "list", "pages": parts} if parts else None
    span = _RANGE_SPLIT_RE.split(cleaned, maxsplit=1)
    if len(span) == 2 and span[0] and span[1]:
        return _encode_page_span(span[0], span[1])
    if cleaned.isascii() and cleaned.isdigit():
        return {"kind": "single", "page": int(cleaned)}
    if is_roman_numeral(cleaned):
        return {"kind": "roman", "value": cleaned}
    return {"kind": "statute", "pinpoint": f"p. {cleaned}"}


def _encode_paragraph_locator(val: str, end: str) -> dict[str, Any]:
    if val.isascii() and val.isdigit() and (not end or (end.isascii() and end.isdigit())):
        out: dict[str, Any] = {"kind": "para", "start": int(val)}
        if end:
            out["finish"] = int(end)
        return out
    body = f"{val}{EN_DASH}{end}" if end else val
    lbl = "paras." if (end or "," in val) else "para."
    return {"kind": "statute", "pinpoint": f"{lbl} {body}"}


def _encode_other_locator(val: str, raw: str) -> dict[str, Any]:
    target = raw or val
    asl = _ACT_SCENE_LINE_RE.fullmatch(target)
    if asl is not None:
        return {
            "kind": "actSceneLine",
            "act": asl.group(1),
            "scene": asl.group(2),
            "line": asl.group(3),
        }
    return {"kind": "statute", "pinpoint": target}


def _encode_verbatim_locator(kind: str, val: str, end: str, raw: str) -> dict[str, Any]:
    if kind == "statute_section":
        if raw and _STATUTE_PREFIXED_RE.match(raw):
            return {"kind": "statute", "pinpoint": raw}
        if _STATUTE_PREFIXED_RE.match(val):
            return {"kind": "statute", "pinpoint": f"{val}{EN_DASH}{end}" if end else val}
    single_lbl, plural_lbl = _VERBATIM_LOCATOR_LABELS.get(kind, ("", ""))
    body = f"{val}{EN_DASH}{end}" if end else val
    lbl = plural_lbl if (end or "," in val) else single_lbl
    return {"kind": "statute", "pinpoint": f"{lbl} {body}".strip() if lbl else body}


def encode_locator_for_lean(locator: Locator | None) -> dict[str, Any] | None:
    """Encode a Core ``Locator`` (all 11 kinds) into a Lean wire ``Locator`` dict."""
    if locator is None:
        return None
    val = clean_field_text(locator.value)
    end = clean_field_text(locator.end_value or "")
    raw = clean_field_text(locator.raw)
    if not val and not raw:
        return None
    if locator.kind == "page":
        return _encode_page_span(val, end) if end else encode_page_string_for_lean(val)
    if locator.kind == "page_range":
        return _encode_page_span(val, end) if end else encode_page_string_for_lean(val or raw)
    if locator.kind == "paragraph":
        return _encode_paragraph_locator(val, end)
    if locator.kind == "timestamp":
        return {"kind": "timestamp", "value": f"{val}{EN_DASH}{end}" if end else val}
    if locator.kind == "other":
        return _encode_other_locator(val, raw)
    return _encode_verbatim_locator(locator.kind, val, end, raw)


def _promote_other_contributor_creators(card: SourceCard) -> list[dict[str, Any]]:
    promoted = [
        c
        for c in card.other_contributors
        if c.role.strip().casefold().replace("-", "_").replace(" ", "_") != "executive_producer"
    ]
    chosen = promoted or list(card.other_contributors)
    return [
        enc
        for c in chosen
        if (enc := encode_contributor_for_lean(c, role_override="author")) is not None
    ]


def _encode_film_directors(card: SourceCard) -> list[dict[str, Any]]:
    return [
        enc
        for c in card.other_contributors
        if c.role.strip().casefold() == "director"
        and (enc := encode_contributor_for_lean(c)) is not None
    ]


def resolve_record_creators_and_editors(
    card: SourceCard,
    section: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Resolve Lean ``creators`` and ``editors`` arrays for a card and CTR section."""
    creators = [enc for c in card.authors if (enc := encode_contributor_for_lean(c)) is not None]
    editors = [
        enc
        for e in card.editors
        if (enc := encode_contributor_for_lean(e, role_override="editor")) is not None
    ]
    if (
        not creators
        and editors
        and section not in _PART_EDITOR_SECTIONS
        and not section.startswith("G22")
    ):
        creators = editors
        editors = []
    if not creators and section in _OTHER_CONTRIBUTOR_CREATOR_SECTIONS and card.other_contributors:
        creators = _promote_other_contributor_creators(card)
    if not creators and section.startswith("G26") and card.handle.strip():
        creators = [
            {
                "kind": "person",
                "surname": clean_field_text(card.handle),
                "initials": "",
                "role": "author",
            }
        ]
    if not editors and section.startswith("G22.3"):
        editors = _encode_film_directors(card)
    return creators, editors


def _walk_wire_bounds(value: object, depth: int) -> None:
    if depth > WIRE_MAX_DEPTH:
        raise LeanWireBoundsError(
            f"Wire payload nesting depth exceeds limit ({WIRE_MAX_DEPTH}).",
            code="DEPTH_EXCEEDED",
        )
    if isinstance(value, str):
        if len(value) > WIRE_MAX_STRING_LEN:
            raise LeanWireBoundsError(
                f"Wire string length {len(value)} exceeds limit ({WIRE_MAX_STRING_LEN}).",
                code="STRING_TOO_LONG",
            )
        return
    if isinstance(value, list):
        if len(value) > WIRE_MAX_ELEMENTS:
            raise LeanWireBoundsError(
                f"Wire array length {len(value)} exceeds limit ({WIRE_MAX_ELEMENTS}).",
                code="COLLECTION_TOO_LARGE",
            )
        for elem in value:
            _walk_wire_bounds(elem, depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > WIRE_MAX_ELEMENTS:
            raise LeanWireBoundsError(
                f"Wire object size {len(value)} exceeds limit ({WIRE_MAX_ELEMENTS}).",
                code="COLLECTION_TOO_LARGE",
            )
        for k, v in value.items():
            if isinstance(k, str) and len(k) > WIRE_MAX_STRING_LEN:
                raise LeanWireBoundsError(
                    f"Wire key length {len(k)} exceeds limit ({WIRE_MAX_STRING_LEN}).",
                    code="STRING_TOO_LONG",
                )
            _walk_wire_bounds(v, depth + 1)


def validate_wire_bounds(document: Mapping[str, Any]) -> bytes:
    """Validate Lean wire bounds and return UTF-8 JSON bytes."""
    _walk_wire_bounds(document, 1)
    encoded = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > WIRE_MAX_BYTES:
        raise LeanWireBoundsError(
            f"Wire payload size {len(encoded)} bytes exceeds limit ({WIRE_MAX_BYTES}).",
            code="INPUT_TOO_LARGE",
        )
    return encoded
