"""Field-level encoders (URLs, contributors, dates, locators) for the Lean CTR 13th wire contract."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite._coerce_ctr import join_non_dropping_particle
from camp_cite.coerce import normalize_source_type
from camp_cite.identifiers import normalize_lean_doi, normalize_lean_http_url
from camp_cite.model import Contributor, PartialDate, SourceCard, SourceType
from camp_cite.names import normalize_surname_case
from camp_cite.pages import is_roman_numeral, page_label
from camp_cite.styles._author_common import split_cjk_han_full_name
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
    "WIRE_MAX_TITLE_CHARS",
    "WIRE_MAX_TOTAL_CLUSTER_ITEMS",
    "encode_contributor_for_lean",
    "encode_date_status_for_lean",
    "encode_page_span",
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
WIRE_MAX_TITLE_CHARS: Final[int] = 4_096
WIRE_MAX_TOTAL_CLUSTER_ITEMS: Final[int] = 4_096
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
_RANGE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"\s*+[-\u2010\u2011\u2013\u2014]\s*+")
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


def normalize_url_for_lean(raw: str, *, is_doi: bool = False) -> str | None:
    """Normalize a URL or DOI to a Lean-valid ``http://``/``https://`` string without trailing dot."""
    if is_doi:
        return normalize_lean_doi(raw)
    stripped = raw.strip(" ")
    if stripped.casefold().startswith("doi:") or stripped.startswith("10."):
        return normalize_lean_doi(raw)
    return normalize_lean_http_url(raw)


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
    if ndp and raw_family:
        return join_non_dropping_particle(ndp, raw_family)
    return raw_family or ndp or clean_field_text(contributor.literal)


def _resolve_static_person_name(contributor: Contributor) -> str:
    literal = clean_field_text(contributor.literal)
    if literal:
        return literal
    family = clean_field_text(contributor.family)
    ndp = clean_field_text(contributor.non_dropping_particle)
    full_family = join_non_dropping_particle(ndp, family) if (ndp and family) else family
    return " ".join(p for p in (full_family, clean_field_text(contributor.given)) if p)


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
    if contributor.is_mononym or contributor.static_ordering:
        if contributor.is_mononym:
            fixed_name = clean_field_text(contributor.literal or contributor.family)
        else:
            fixed_name = _resolve_static_person_name(contributor)
        if not fixed_name:
            return None
        fixed_person: dict[str, Any] = {
            "kind": "person",
            "surname": fixed_name,
            "initials": "",
            "role": _encode_role(role),
            ("isMononym" if contributor.is_mononym else "isStaticOrder"): True,
        }
        if suf := clean_field_text(contributor.suffix):
            fixed_person["suffix"] = suf
        return fixed_person
    if (cjk_name := split_cjk_han_full_name(contributor, clean_fn=clean_field_text)) is not None:
        return {
            "kind": "person",
            "surname": cjk_name,
            "initials": "",
            "role": _encode_role(role),
            "isMononym": True,
        }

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
    if contributor.is_mononym or contributor.static_ordering:
        base = (
            clean_field_text(contributor.literal or contributor.family)
            if contributor.is_mononym
            else _resolve_static_person_name(contributor)
        )
        if not base:
            return ""
        suf = clean_field_text(contributor.suffix)
        return f"{base}, {suf}" if suf else base
    if (cjk_name := split_cjk_han_full_name(contributor, clean_fn=clean_field_text)) is not None:
        return cjk_name
    ndp = clean_field_text(contributor.non_dropping_particle)
    dp = clean_field_text(contributor.dropping_particle)
    raw_fam = clean_field_text(contributor.family or contributor.literal)
    family = normalize_surname_case(raw_fam) if contributor.given.strip() else raw_fam
    joined_ndp = join_non_dropping_particle(ndp, family)
    surname = join_non_dropping_particle(dp, joined_ndp) if dp else joined_ndp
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


def encode_page_span(start: str, end: str) -> dict[str, Any]:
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
        return encode_page_span(span[0], span[1])
    if cleaned.isascii() and cleaned.isdigit():
        return {"kind": "single", "page": int(cleaned)}
    if is_roman_numeral(cleaned):
        return {"kind": "roman", "value": cleaned}
    return {"kind": "statute", "pinpoint": f"p. {cleaned}"}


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


def _check_title_char_count(title_val: object, key: str) -> None:
    if isinstance(title_val, str):
        count = len(title_val)
    elif isinstance(title_val, list):
        count = sum(
            len(tok["text"])
            for tok in title_val
            if isinstance(tok, Mapping) and isinstance(tok.get("text"), str)
        )
    else:
        return
    if count > WIRE_MAX_TITLE_CHARS:
        raise LeanWireBoundsError(
            f"Record {key} length {count} exceeds limit ({WIRE_MAX_TITLE_CHARS}).",
            code="STRING_TOO_LONG",
        )


def _validate_document_semantic_bounds(document: Mapping[str, Any]) -> None:
    records = document.get("records")
    if isinstance(records, list):
        for rec in records:
            if not isinstance(rec, Mapping):
                continue
            for title_key in ("title", "originalTitle", "shortTitle"):
                _check_title_char_count(rec.get(title_key), title_key)
    clusters = document.get("clusters")
    if isinstance(clusters, list):
        total_items = sum(
            len(cl["items"])
            for cl in clusters
            if isinstance(cl, Mapping) and isinstance(cl.get("items"), list)
        )
        if total_items > WIRE_MAX_TOTAL_CLUSTER_ITEMS:
            raise LeanWireBoundsError(
                f"Total cluster item count {total_items} exceeds limit ({WIRE_MAX_TOTAL_CLUSTER_ITEMS}).",
                code="COLLECTION_TOO_LARGE",
            )


def validate_wire_bounds(document: Mapping[str, Any]) -> bytes:
    """Validate Lean wire bounds and return UTF-8 JSON bytes."""
    _walk_wire_bounds(document, 1)
    _validate_document_semantic_bounds(document)
    encoded = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > WIRE_MAX_BYTES:
        raise LeanWireBoundsError(
            f"Wire payload size {len(encoded)} bytes exceeds limit ({WIRE_MAX_BYTES}).",
            code="INPUT_TOO_LARGE",
        )
    return encoded
