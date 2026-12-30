"""Sanitized CSL-JSON ``itemData`` coercion into Camp Cite ``SourceCard`` records."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Final

from camp_cite.coerce import (
    MAX_CONTRIBUTOR_COUNT,
    MAX_DATE_FIELD_LEN,
    MAX_FREE_TEXT_LEN,
    normalize_source_type,
    parse_partial_date,
    sanitize_text_field,
    strip_control_and_bidi,
)
from camp_cite.identifiers import (
    canonical_doi,
    canonical_url,
    is_doi_url,
    normalize_arxiv_id,
    normalize_isbn,
    normalize_issn,
    normalize_pmid,
)
from camp_cite.model import Contributor, FieldProvenance, PartialDate, SourceCard, SourceType
from camp_cite.names import is_organisation_name

_MAX_CSL_URL_LEN: Final[int] = 500
_MAX_CSL_NUMBER_VAL: Final[int] = 10_000_000
_DOI_STRICT_RE: Final[re.Pattern[str]] = re.compile(r"\A10\.\d{4,}(?:\.\d+)*+/\S++\Z")
_PMCID_RE: Final[re.Pattern[str]] = re.compile(r"\APMC\d{1,12}\Z", re.IGNORECASE)

_STR_FIELD_SPECS: Final[tuple[tuple[str, tuple[str, ...], int], ...]] = (
    ("title", ("title",), MAX_FREE_TEXT_LEN),
    ("short_title", ("title-short", "shortTitle"), 240),
    ("container_title", ("container-title",), MAX_FREE_TEXT_LEN),
    ("container_title_short", ("container-title-short", "journalAbbreviation"), 240),
    ("collection_title", ("collection-title",), MAX_FREE_TEXT_LEN),
    ("publisher", ("publisher",), 300),
    ("publisher_place", ("publisher-place",), 240),
    ("genre", ("genre",), 120),
    ("archive", ("archive",), 240),
)
_NUM_FIELD_SPECS: Final[tuple[tuple[str, str, int], ...]] = (
    ("volume", "volume", 80),
    ("issue", "issue", 80),
    ("pages", "page", 80),
    ("edition", "edition", 80),
    ("report_number", "number", 240),
    ("version", "version", 120),
)
ENRICH_STR_FIELDS: Final[tuple[str, ...]] = (
    *(attr for attr, _, _ in _STR_FIELD_SPECS),
    *(attr for attr, _, _ in _NUM_FIELD_SPECS),
    "doi",
    "url",
    "isbn",
    "issn",
    "pmid",
    "pmcid",
    "arxiv_id",
)


def _csl_str(value: object, *, max_len: int = MAX_FREE_TEXT_LEN) -> str:
    return sanitize_text_field(value, max_len=max_len) if isinstance(value, str) else ""


def _csl_num_or_str(value: object, *, max_len: int = 80) -> str:
    if isinstance(value, str):
        return sanitize_text_field(value, max_len=max_len)
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_CSL_NUMBER_VAL:
        return str(value)
    return ""


def _has_control_or_format_char(text: str) -> bool:
    if strip_control_and_bidi(text) != text:
        return True
    return any(unicodedata.category(ch) in {"Cc", "Cf"} for ch in text)


def clean_csl_doi(value: object) -> str:
    """Validate and canonicalize a strict ``10.<registrant>/<suffix>`` DOI from untrusted CSL-JSON."""
    if not isinstance(value, str) or _has_control_or_format_char(value):
        return ""
    cand = canonical_doi(value)
    if not cand or _has_control_or_format_char(cand) or _DOI_STRICT_RE.fullmatch(cand) is None:
        return ""
    return cand


def _clean_csl_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    if (
        not stripped
        or len(stripped) > _MAX_CSL_URL_LEN
        or _has_control_or_format_char(stripped)
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in stripped)
    ):
        return ""
    cleaned = canonical_url(stripped)
    return cleaned if cleaned and len(cleaned) <= _MAX_CSL_URL_LEN else ""


def _clean_token_id(
    value: object, normalizer: Callable[[object], str], *, max_len: int = 120
) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = sanitize_text_field(value, max_len=max_len)
    if not cleaned:
        return ""
    return normalizer(cleaned) or normalizer(cleaned.split()[0])


def _clean_csl_pmcid(value: object) -> str:
    cleaned = _csl_str(value, max_len=40)
    return cleaned.upper() if cleaned and _PMCID_RE.fullmatch(cleaned) is not None else ""


def _coerce_csl_contributor(raw: object, *, role: str) -> Contributor | None:
    if not isinstance(raw, Mapping):
        return None
    family = _csl_str(raw.get("family"), max_len=240)
    given = _csl_str(raw.get("given"), max_len=240)
    ndp = _csl_str(raw.get("non-dropping-particle"), max_len=40)
    dp = _csl_str(raw.get("dropping-particle"), max_len=40)
    suffix = _csl_str(raw.get("suffix"), max_len=40)
    literal = _csl_str(raw.get("literal"), max_len=240)
    if not (family or given or literal):
        return None
    if literal and not family and not given:
        is_org = is_organisation_name(literal) or len(literal.split()) >= 2
        return Contributor(
            family=literal,
            literal=literal,
            is_organisation=is_org,
            is_mononym=not is_org,
            role=role,
        )
    if family and not given and is_organisation_name(family):
        return Contributor(
            family=family, literal=literal or family, is_organisation=True, role=role
        )
    return Contributor(
        family=family,
        given=given,
        non_dropping_particle=ndp,
        dropping_particle=dp,
        suffix=suffix,
        literal=literal,
        is_organisation=False,
        role=role,
    )


def _coerce_csl_contributors(raw: object, *, role: str) -> tuple[Contributor, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        c
        for entry in raw[:MAX_CONTRIBUTOR_COUNT]
        if (c := _coerce_csl_contributor(entry, role=role)) is not None
    )


def _parse_int_part(val: object, low: int, high: int) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if low <= val <= high else None
    if isinstance(val, str):
        stripped = val.strip()
        if stripped.isascii() and stripped.isdigit() and len(stripped) <= 4:
            num = int(stripped)
            return num if low <= num <= high else None
    return None


def _parse_date_part_tuple(raw_part: object) -> tuple[int, int | None, int | None] | None:
    if not isinstance(raw_part, list) or not raw_part:
        return None
    year = _parse_int_part(raw_part[0], 1, 9999)
    if year is None:
        return None
    month = _parse_int_part(raw_part[1], 1, 12) if len(raw_part) >= 2 else None
    day = (
        _parse_int_part(raw_part[2], 1, 31) if (month is not None and len(raw_part) >= 3) else None
    )
    return (year, month, day)


def _coerce_csl_date(raw: object) -> PartialDate | None:
    if not isinstance(raw, Mapping):
        return None
    circa_raw = raw.get("circa")
    circa = circa_raw is True or (
        isinstance(circa_raw, int) and not isinstance(circa_raw, bool) and circa_raw == 1
    )
    raw_text = _csl_str(raw.get("raw"), max_len=MAX_DATE_FIELD_LEN)
    literal_text = _csl_str(raw.get("literal"), max_len=MAX_DATE_FIELD_LEN)
    season = _csl_str(raw.get("season"), max_len=40) or None

    date_parts = raw.get("date-parts")
    if isinstance(date_parts, list) and date_parts:
        start = _parse_date_part_tuple(date_parts[0])
        if start is not None:
            end = _parse_date_part_tuple(date_parts[1]) if len(date_parts) >= 2 else None
            return PartialDate(
                year=start[0],
                month=start[1],
                day=start[2],
                end_year=end[0] if end is not None else None,
                end_month=end[1] if end is not None else None,
                end_day=end[2] if end is not None else None,
                season=season,
                status="published",
                circa=circa,
                raw=raw_text or literal_text,
            )

    fallback_text = raw_text or literal_text
    if not fallback_text:
        return None
    parsed = parse_partial_date("", fallback_text)
    if parsed is not None and circa and not parsed.circa:
        return replace(parsed, circa=True)
    return parsed


def _extract_csl_identifiers(
    item_data: Mapping[str, Any], *, archive: str, report_number: str
) -> dict[str, str]:
    doi = clean_csl_doi(item_data.get("DOI")) or clean_csl_doi(item_data.get("doi"))
    url = _clean_csl_url(item_data.get("URL")) or _clean_csl_url(item_data.get("url"))
    if not doi and url and is_doi_url(url):
        doi = clean_csl_doi(url)
    arxiv_id = (
        _clean_token_id(item_data.get("arXiv"), normalize_arxiv_id)
        or _clean_token_id(item_data.get("arxiv"), normalize_arxiv_id)
        or (_clean_token_id(url, normalize_arxiv_id) if url else "")
        or (
            _clean_token_id(report_number, normalize_arxiv_id)
            if archive.casefold() == "arxiv"
            else ""
        )
    )
    return {
        "doi": doi,
        "url": url,
        "isbn": _clean_token_id(item_data.get("ISBN"), normalize_isbn),
        "issn": _clean_token_id(item_data.get("ISSN"), normalize_issn, max_len=80),
        "pmid": _clean_token_id(item_data.get("PMID"), normalize_pmid, max_len=80),
        "pmcid": _clean_csl_pmcid(item_data.get("PMCID")),
        "arxiv_id": arxiv_id,
    }


def csl_item_data_to_card(item_data: Mapping[str, Any], *, fallback_id: str) -> SourceCard | None:
    """Coerce one sanitized CSL-JSON ``itemData`` mapping into a ``SourceCard``, or ``None``."""
    raw_type = _csl_str(item_data.get("type"), max_len=80)
    kwargs: dict[str, Any] = {
        "source_type": normalize_source_type(raw_type) if raw_type else SourceType.OTHER,
        "raw_source_type": raw_type.casefold(),
        "authors": _coerce_csl_contributors(item_data.get("author"), role="author"),
        "editors": _coerce_csl_contributors(item_data.get("editor"), role="editor"),
        "translators": _coerce_csl_contributors(item_data.get("translator"), role="translator"),
        "published_date": _coerce_csl_date(item_data.get("issued")),
        "accessed_date": _coerce_csl_date(item_data.get("accessed")),
    }
    for attr, keys, limit in _STR_FIELD_SPECS:
        kwargs[attr] = next(
            (val for k in keys if (val := _csl_str(item_data.get(k), max_len=limit))),
            "",
        )
    for attr, key, limit in _NUM_FIELD_SPECS:
        kwargs[attr] = _csl_num_or_str(item_data.get(key), max_len=limit)
    kwargs.update(
        _extract_csl_identifiers(
            item_data,
            archive=str(kwargs["archive"]),
            report_number=str(kwargs["report_number"]),
        )
    )
    if not kwargs["title"] and not kwargs["doi"]:
        return None
    item_id = _csl_num_or_str(item_data.get("id"), max_len=120) or fallback_id
    prov: dict[str, FieldProvenance | str] = {
        k: FieldProvenance.PARSED_REFERENCE
        for k in (
            "authors",
            "editors",
            "translators",
            "published_date",
            "accessed_date",
            *ENRICH_STR_FIELDS,
        )
        if kwargs[k]
    }
    return SourceCard(source_id=item_id, field_provenance=prov, **kwargs)
