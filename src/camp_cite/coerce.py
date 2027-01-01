"""Single canonical coercion and normalization layer for Camp Cite SourceCards.

Leaf facade inside ``camp_cite`` delegating date coercion, contributor coercion,
scalar sanitization, and declarative bidirectional field descriptors to focused
sibling modules while preserving backward-compatible public exports.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from camp_cite._coerce_contributors import (
    apply_org_abbreviation,
    coerce_role_group,
    contributor_from_mapping,
    contributor_from_string,
    contributor_to_dict,
    contributors_from_raw,
    dedupe_contributors,
    write_author_group,
    write_role_group,
)
from camp_cite._coerce_ctr import normalize_container_title
from camp_cite._coerce_dates import (
    coerce_accessed_date,
    coerce_partial_date,
    coerce_published_date,
    parse_partial_date,
    partial_date_to_dict,
)
from camp_cite._coerce_fields import (
    apply_date_fields,
    apply_provenance_and_extra,
    apply_source_type_fields,
    apply_title_fields,
    decode_descriptor_fields,
    encode_descriptor_fields,
    extract_field_provenance,
    extract_title_fields,
    extract_user_extra,
    resolve_source_id,
    resolve_source_type_fields,
)
from camp_cite._coerce_provenance import extract_legacy_extra
from camp_cite._coerce_scalars import (
    CARD_TYPE_TO_CSL,
    FORBIDDEN_CONTROL_RANGE,
    JURISDICTION_ALIASES,
    MAX_CONTRIBUTOR_COUNT,
    MAX_DATE_FIELD_LEN,
    MAX_DESCRIPTOR_COUNT,
    MAX_DESCRIPTOR_LEN,
    MAX_EXTRA_KEYS,
    MAX_FREE_TEXT_LEN,
    MAX_HANDLE_LEN,
    MAX_PROVENANCE_KEYS,
    SOURCE_TYPE_ALIASES,
    clean_bib_text,
    clean_scalar,
    normalize_descriptors,
    normalize_handle,
    normalize_jurisdiction,
    normalize_source_type,
    sanitize_text_field,
    strip_control_and_bidi,
)
from camp_cite.model import SourceCard

__all__ = [
    "CARD_TYPE_TO_CSL",
    "FORBIDDEN_CONTROL_RANGE",
    "JURISDICTION_ALIASES",
    "MAX_CONTRIBUTOR_COUNT",
    "MAX_DATE_FIELD_LEN",
    "MAX_DESCRIPTOR_COUNT",
    "MAX_DESCRIPTOR_LEN",
    "MAX_EXTRA_KEYS",
    "MAX_FREE_TEXT_LEN",
    "MAX_HANDLE_LEN",
    "MAX_PROVENANCE_KEYS",
    "SOURCE_TYPE_ALIASES",
    "clean_scalar",
    "coerce_partial_date",
    "contributor_from_mapping",
    "contributor_from_string",
    "contributor_to_dict",
    "contributors_from_raw",
    "dedupe_contributors",
    "mapping_to_source_card",
    "normalize_container_title",
    "normalize_descriptors",
    "normalize_handle",
    "normalize_jurisdiction",
    "normalize_source_type",
    "parse_partial_date",
    "partial_date_to_dict",
    "sanitize_text_field",
    "source_card_to_mapping",
    "strip_control_and_bidi",
]


def source_card_to_mapping(card: SourceCard) -> dict[str, Any]:
    """Project a ``SourceCard`` into a Harvard-compatible, lossless mapping dict."""
    out: dict[str, Any] = {"source_id": card.source_id}
    write_author_group(out, card)
    write_role_group(out, card, "legacy_editor", "editor", "editors", card.editors)
    write_role_group(out, card, "legacy_translator", "translator", "translators", card.translators)
    if card.other_contributors:
        other_dicts = [
            entry
            for contrib in card.other_contributors
            if (entry := contributor_to_dict(contrib, include_role=True))
        ]
        if other_dicts:
            out["other_contributors"] = other_dicts
    apply_date_fields(card, out)
    apply_title_fields(card, out)
    encode_descriptor_fields(card, out)
    apply_provenance_and_extra(card, out)
    apply_source_type_fields(card, out)
    return out


def mapping_to_source_card(
    source: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> SourceCard:
    """Convert any Camp Cite, Harvard, or Essay Writer mapping dict into a rich ``SourceCard``."""
    sid = resolve_source_id(source, explicit_id=source_id)
    is_org = source.get("organisation") is True or source.get("organization") is True
    raw_authors = source.get("authors")
    has_structured_authors = isinstance(raw_authors, (list, tuple)) and bool(raw_authors)
    authors, has_et_al, authors_deduped = coerce_role_group(
        raw_authors, source.get("author"), is_org=is_org, role="author"
    )
    org_abbr = clean_scalar(source.get("organisation_abbreviation")) or clean_scalar(
        source.get("organization_abbreviation")
    )
    if org_abbr:
        authors = apply_org_abbreviation(authors, org_abbr)
    editors, _, editors_deduped = coerce_role_group(
        source.get("editors"), source.get("editor"), is_org=False, role="editor"
    )
    translators, _, translators_deduped = coerce_role_group(
        source.get("translators"), source.get("translator"), is_org=False, role="translator"
    )
    other_contributors, _, _ = coerce_role_group(
        source.get("other_contributors"), None, is_org=False, role="contributor"
    )

    source_type, raw_source_type = resolve_source_type_fields(source)
    title, subtitle, title_casing = extract_title_fields(source)
    extra = extract_user_extra(source)
    extract_legacy_extra(
        source,
        has_structured_authors=has_structured_authors,
        authors_deduped=authors_deduped,
        is_org=is_org,
        editors_deduped=editors_deduped,
        translators_deduped=translators_deduped,
        extra=extra,
        clean_scalar_fn=clean_scalar,
        clean_bib_fn=clean_bib_text,
        max_free_len=MAX_FREE_TEXT_LEN,
        max_date_len=MAX_DATE_FIELD_LEN,
    )

    return SourceCard(
        source_id=sid,
        source_type=source_type,
        raw_source_type=raw_source_type,
        authors=authors,
        editors=editors,
        translators=translators,
        other_contributors=other_contributors,
        has_et_al=has_et_al,
        published_date=coerce_published_date(source),
        accessed_date=coerce_accessed_date(source),
        original_date=coerce_partial_date(source.get("original_date")),
        conference_date=coerce_partial_date(source.get("conference_date")),
        title=title,
        subtitle=subtitle,
        title_casing=title_casing,
        field_provenance=extract_field_provenance(source),
        extra=extra,
        **decode_descriptor_fields(source),
    )
