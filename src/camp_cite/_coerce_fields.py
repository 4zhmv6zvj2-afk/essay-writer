"""Declarative bidirectional field descriptors and projection helpers for ``SourceCard``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from camp_cite._coerce_ctr import normalize_container_title
from camp_cite._coerce_dates import (
    partial_date_accessed,
    partial_date_to_dict,
    partial_date_year_and_published,
)
from camp_cite._coerce_provenance import normalize_source_origin, strip_placeholder_text
from camp_cite._coerce_scalars import (
    CARD_TYPE_TO_CSL,
    MAX_EXTRA_KEYS,
    MAX_FREE_TEXT_LEN,
    MAX_PROVENANCE_KEYS,
    clean_bib_text,
    clean_scalar,
    is_truthy_flag,
    normalize_descriptors,
    normalize_handle,
    normalize_jurisdiction,
    normalize_source_type,
    sanitize_text_field,
    strip_control_and_bidi,
)
from camp_cite.model import FieldProvenance, SourceCard, SourceType, TitleCasing

_LEGACY_EXTRA_KEYS: Final[frozenset[str]] = frozenset(
    {
        "legacy_author",
        "legacy_organisation",
        "legacy_editor",
        "legacy_translator",
        "legacy_year",
        "legacy_published_date",
        "legacy_locator",
    }
)


@dataclass(frozen=True)
class FieldDescriptor:
    """Single bidirectional specification for one ``SourceCard`` attribute."""

    attr: str
    output_key: str
    input_keys: tuple[str, ...]
    decode: Callable[[Mapping[str, Any]], Any]
    encode: Callable[[Any], Any]


def _encode_stripped_text(value: object) -> str:
    return str(value).strip()


def _text_spec(
    attr: str,
    *,
    output_key: str | None = None,
    aliases: tuple[str, ...] | None = None,
    max_len: int = MAX_FREE_TEXT_LEN,
    post: Callable[[str], str] | None = None,
    select_raw_first: bool = False,
) -> FieldDescriptor:
    out_key = output_key or attr
    keys = aliases if aliases is not None else (out_key,)

    def _decode(source: Mapping[str, Any]) -> str:
        if select_raw_first:
            raw = ""
            for key in keys:
                if candidate := clean_scalar(source.get(key)):
                    raw = candidate
                    break
            val = clean_bib_text(raw, max_len=max_len)
            return post(val) if post is not None else val
        for key in keys:
            val = clean_bib_text(clean_scalar(source.get(key)), max_len=max_len)
            if post is not None:
                val = post(val)
            if val:
                return val
        return ""

    return FieldDescriptor(
        attr=attr,
        output_key=out_key,
        input_keys=keys,
        decode=_decode,
        encode=_encode_stripped_text,
    )


def _raw_id_spec(attr: str, *, max_len: int) -> FieldDescriptor:
    def _decode(source: Mapping[str, Any]) -> str:
        return strip_placeholder_text(clean_scalar(source.get(attr)).strip(" "))[:max_len]

    def _encode(value: object) -> str:
        raw = str(value).strip()
        return strip_control_and_bidi(raw) if raw else ""

    return FieldDescriptor(
        attr=attr,
        output_key=attr,
        input_keys=(attr,),
        decode=_decode,
        encode=_encode,
    )


def _optional_sanitized_spec(attr: str, *, max_len: int) -> FieldDescriptor:
    def _decode(source: Mapping[str, Any]) -> str | None:
        return clean_bib_text(clean_scalar(source.get(attr)), max_len=max_len) or None

    def _encode(value: object) -> str:
        if not isinstance(value, str) or not value:
            return ""
        return sanitize_text_field(value, max_len=max_len)

    return FieldDescriptor(
        attr=attr,
        output_key=attr,
        input_keys=(attr,),
        decode=_decode,
        encode=_encode,
    )


def _flag_spec(
    attr: str,
    *,
    aliases: tuple[str, ...] | None = None,
    strict_bool: bool = False,
) -> FieldDescriptor:
    keys = aliases if aliases is not None else (attr,)

    def _decode(source: Mapping[str, Any]) -> bool:
        raw: object = None
        for key in keys:
            candidate = source.get(key)
            if candidate is not None:
                raw = candidate
                break
        if strict_bool:
            return raw is True
        return is_truthy_flag(raw)

    def _encode(value: object) -> bool | None:
        return True if value else None

    return FieldDescriptor(
        attr=attr,
        output_key=attr,
        input_keys=keys,
        decode=_decode,
        encode=_encode,
    )


def _normalized_text_spec(
    attr: str,
    normalizer: Callable[[str], str],
) -> FieldDescriptor:
    def _decode(source: Mapping[str, Any]) -> str:
        return normalizer(strip_placeholder_text(clean_scalar(source.get(attr))))

    return FieldDescriptor(
        attr=attr,
        output_key=attr,
        input_keys=(attr,),
        decode=_decode,
        encode=_encode_stripped_text,
    )


def _encode_descriptors(value: object) -> list[str] | None:
    if isinstance(value, tuple) and value:
        return [str(item) for item in value]
    return None


def _encode_source_origin(value: object) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


SOURCE_CARD_FIELD_SPECS: Final[tuple[FieldDescriptor, ...]] = (
    _text_spec("language", max_len=40),
    _flag_spec("is_dynamic_web", strict_bool=True),
    _text_spec("original_title"),
    _text_spec("short_title", max_len=240),
    _text_spec(
        "container_title",
        output_key="container",
        aliases=("container", "container_title", "journal", "book_title"),
        post=normalize_container_title,
    ),
    _text_spec("container_title_short", max_len=240),
    _text_spec("container_title_short_scheme", max_len=80),
    _text_spec("collection_title"),
    _text_spec("volume_title"),
    _text_spec("volume", max_len=80),
    _text_spec("issue", max_len=80),
    _text_spec("supplement", max_len=80),
    _text_spec("pages", max_len=80),
    _text_spec("article_number", max_len=80),
    _text_spec("edition", max_len=80),
    _text_spec("publisher", max_len=300),
    _text_spec(
        "publisher_place",
        output_key="place",
        aliases=("publisher_place", "place"),
        max_len=240,
        select_raw_first=True,
    ),
    _text_spec("institution", max_len=300),
    _text_spec("genre", max_len=120),
    _text_spec(
        "report_number",
        output_key="number",
        aliases=("report_number", "number"),
        max_len=240,
        select_raw_first=True,
    ),
    _text_spec("version", max_len=120),
    _text_spec("archive", max_len=240),
    _text_spec("archive_id", max_len=120),
    _text_spec("conference_name", max_len=300),
    _text_spec("conference_location", max_len=240),
    _normalized_text_spec("handle", normalize_handle),
    FieldDescriptor(
        attr="descriptors",
        output_key="descriptors",
        input_keys=("descriptors",),
        decode=lambda src: normalize_descriptors(src.get("descriptors")),
        encode=_encode_descriptors,
    ),
    _text_spec("translated_title"),
    _text_spec("part_label", max_len=160),
    _normalized_text_spec("jurisdiction", normalize_jurisdiction),
    _text_spec("legal_citation", max_len=300),
    _text_spec("court", max_len=240),
    _text_spec("ctr_section", aliases=("ctr_section", "ctrSection"), max_len=40),
    _text_spec("original_language", aliases=("original_language", "originalLanguage"), max_len=80),
    _text_spec("reprint_note", aliases=("reprint_note", "reprintNote"), max_len=240),
    _text_spec("medium", max_len=120),
    _text_spec("recipient", max_len=240),
    _text_spec("description"),
    _flag_spec("in_text_only", aliases=("in_text_only", "inTextOnly")),
    _raw_id_spec("doi", max_len=240),
    _raw_id_spec("url", max_len=500),
    _text_spec("isbn", max_len=80),
    _text_spec("issn", max_len=80),
    _text_spec("pmid", max_len=80),
    _text_spec("pmcid", max_len=80),
    _text_spec("arxiv_id", max_len=80),
    _flag_spec("retracted"),
    _optional_sanitized_spec("retraction_doi", max_len=240),
    FieldDescriptor(
        attr="source_origin",
        output_key="source_origin",
        input_keys=("source_origin",),
        decode=lambda src: normalize_source_origin(src.get("source_origin")),
        encode=_encode_source_origin,
    ),
)


def decode_descriptor_fields(source: Mapping[str, Any]) -> dict[str, Any]:
    """Decode all descriptor-managed ``SourceCard`` attributes from a mapping."""
    return {spec.attr: spec.decode(source) for spec in SOURCE_CARD_FIELD_SPECS}


def encode_descriptor_fields(card: SourceCard, out: dict[str, Any]) -> None:
    """Serialize all descriptor-managed ``SourceCard`` attributes onto an output mapping."""
    for spec in SOURCE_CARD_FIELD_SPECS:
        encoded = spec.encode(getattr(card, spec.attr))
        if encoded:
            out[spec.output_key] = encoded


def resolve_source_id(source: Mapping[str, Any], *, explicit_id: str | None) -> str:
    """Resolve ``source_id`` from an explicit override or canonical/alias keys."""
    if explicit_id:
        return explicit_id
    for key in ("source_id", "id", "short_id"):
        if ident := clean_scalar(source.get(key)):
            return ident
    return ""


def resolve_source_type_fields(source: Mapping[str, Any]) -> tuple[SourceType, str]:
    """Resolve ``(source_type, raw_source_type)`` from explicit, canonical, and CSL type fields."""
    raw_explicit = clean_scalar(source.get("raw_source_type"))
    raw_type = clean_scalar(source.get("type"))
    raw_source_type_field = clean_scalar(source.get("source_type"))
    source_type = normalize_source_type(raw_source_type_field or raw_type)
    if raw_explicit:
        return source_type, raw_explicit.casefold()
    if raw_source_type_field:
        folded = raw_source_type_field.casefold()
        return source_type, (folded if folded != source_type.value else "")
    if raw_type:
        return source_type, raw_type.casefold()
    return source_type, ""


def apply_source_type_fields(card: SourceCard, out: dict[str, Any]) -> None:
    """Serialize ``source_type``, ``raw_source_type``, and CSL ``type`` onto an output mapping."""
    stype = normalize_source_type(card.source_type)
    raw_type = card.raw_source_type.strip()
    if stype != SourceType.OTHER:
        out["source_type"] = stype.value
    if raw_type:
        out["raw_source_type"] = raw_type
        out["type"] = raw_type
    elif mapped_type := CARD_TYPE_TO_CSL.get(stype, ""):
        out["type"] = mapped_type


def extract_title_fields(source: Mapping[str, Any]) -> tuple[str, str, TitleCasing]:
    """Extract ``(title, subtitle, title_casing)`` from a source mapping."""
    raw_title = clean_bib_text(clean_scalar(source.get("raw_title")))
    title = raw_title or clean_bib_text(clean_scalar(source.get("title")))
    subtitle = clean_bib_text(clean_scalar(source.get("subtitle")))
    raw_casing = clean_scalar(source.get("title_casing"))
    title_casing: TitleCasing = "raw"
    if raw_casing == "sentence":
        title_casing = "sentence"
    elif raw_casing == "title":
        title_casing = "title"
    return title, subtitle, title_casing


def apply_title_fields(card: SourceCard, out: dict[str, Any]) -> None:
    """Serialize ``title``, ``raw_title``, ``subtitle``, and non-default ``title_casing``."""
    title = card.title.strip()
    subtitle = card.subtitle.strip()
    if title and subtitle:
        sep = " " if title[-1] in ":?!" else ": "
        out["title"] = f"{title}{sep}{subtitle}"
        out["raw_title"] = title
        out["subtitle"] = subtitle
    else:
        if title:
            out["title"] = title
        if subtitle:
            out["subtitle"] = subtitle
    if card.title_casing != "raw":
        out["title_casing"] = card.title_casing


def apply_date_fields(card: SourceCard, out: dict[str, Any]) -> None:
    """Serialize published, accessed, original, and conference dates onto an output mapping."""
    legacy_year = card.extra.get("legacy_year")
    legacy_pub_date = card.extra.get("legacy_published_date")
    year_str, pub_date = partial_date_year_and_published(card.published_date)
    if legacy_year is not None:
        if legacy_year:
            out["year"] = legacy_year
    elif year_str:
        out["year"] = year_str
    if legacy_pub_date is not None:
        if legacy_pub_date:
            out["published_date"] = legacy_pub_date
    elif pub_date:
        out["published_date"] = pub_date
    if card.published_date is not None:
        out["published_date_struct"] = partial_date_to_dict(card.published_date)

    if accessed := partial_date_accessed(card.accessed_date):
        out["accessed"] = accessed
    if card.accessed_date is not None:
        out["accessed_date_struct"] = partial_date_to_dict(card.accessed_date)
    if card.original_date is not None:
        out["original_date"] = partial_date_to_dict(card.original_date)
    if card.conference_date is not None:
        out["conference_date"] = partial_date_to_dict(card.conference_date)


def extract_field_provenance(source: Mapping[str, Any]) -> dict[str, FieldProvenance | str]:
    """Extract a bounded, sanitized ``field_provenance`` mapping."""
    raw_prov = source.get("field_provenance")
    prov_map: dict[str, FieldProvenance | str] = {}
    if not isinstance(raw_prov, Mapping):
        return prov_map
    for k, v in raw_prov.items():
        if len(prov_map) >= MAX_PROVENANCE_KEYS:
            break
        key_str = sanitize_text_field(str(k), max_len=80)
        if not key_str:
            continue
        prov_map[key_str] = (
            v if isinstance(v, FieldProvenance) else sanitize_text_field(str(v), max_len=120)
        )
    return prov_map


def extract_user_extra(source: Mapping[str, Any]) -> dict[str, str]:
    """Extract bounded non-legacy ``extra`` entries from a source mapping."""
    extra: dict[str, str] = {}
    raw_extra = source.get("extra")
    if not isinstance(raw_extra, Mapping):
        return extra
    accepted = 0
    for k, v in raw_extra.items():
        key_str = sanitize_text_field(str(k), max_len=80)
        if not key_str or key_str.startswith("legacy_"):
            continue
        if accepted >= MAX_EXTRA_KEYS:
            break
        extra[key_str] = sanitize_text_field(str(v), max_len=MAX_FREE_TEXT_LEN)
        accepted += 1
    return extra


def apply_provenance_and_extra(card: SourceCard, out: dict[str, Any]) -> None:
    """Serialize ``field_provenance``, ``legacy_locator``, and non-legacy ``extra``."""
    if card.field_provenance:
        out["field_provenance"] = {str(k): str(v) for k, v in card.field_provenance.items()}
    if legacy_locator := card.extra.get("legacy_locator"):
        out["locator"] = legacy_locator
    if card.extra:
        non_legacy_extra = {k: v for k, v in card.extra.items() if k not in _LEGACY_EXTRA_KEYS}
        if non_legacy_extra:
            out["extra"] = non_legacy_extra
