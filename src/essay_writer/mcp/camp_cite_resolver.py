"""Helpers converting registry lookup mappings into provenance-tagged Camp Cite cards."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Final

from camp_cite import FieldProvenance, SourceCard
from essay_writer.citations.camp_cite_adapter import source_mapping_to_card

DOI_ORG_PROVENANCE: Final[str] = "doi_org"


def tag_resolved_provenance(card: SourceCard, prov_tag: FieldProvenance | str) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    for key, present in (
        ("authors", bool(card.authors)),
        ("editors", bool(card.editors)),
        ("translators", bool(card.translators)),
        ("other_contributors", bool(card.other_contributors)),
        ("published_date", card.published_date is not None),
        ("title", bool(card.title.strip())),
        ("subtitle", bool(card.subtitle.strip())),
        ("short_title", bool(card.short_title.strip())),
        ("translated_title", bool(card.translated_title.strip())),
        ("container_title", bool(card.container_title.strip())),
        ("container_title_short", bool(card.container_title_short.strip())),
        ("volume", bool(card.volume.strip())),
        ("issue", bool(card.issue.strip())),
        ("pages", bool(card.pages.strip())),
        ("article_number", bool(card.article_number.strip())),
        ("edition", bool(card.edition.strip())),
        ("publisher", bool(card.publisher.strip())),
        ("publisher_place", bool(card.publisher_place.strip())),
        ("institution", bool(card.institution.strip())),
        ("handle", bool(card.handle.strip())),
        ("part_label", bool(card.part_label.strip())),
        ("jurisdiction", bool(card.jurisdiction.strip())),
        ("legal_citation", bool(card.legal_citation.strip())),
        ("court", bool(card.court.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
    ):
        if present and key not in prov:
            prov[key] = prov_tag
    origin = card.source_origin
    if not origin:
        tag_low = str(prov_tag).strip().casefold()
        if tag_low == "crossref":
            origin = "crossref"
        elif tag_low == "openalex":
            origin = "openalex"
    return replace(card, field_provenance=prov, source_origin=origin)


def record_to_resolved_card(
    record: Mapping[str, Any], prov_tag: FieldProvenance | str
) -> SourceCard:
    card = source_mapping_to_card(record, source_id="resolved")
    has_date = any(
        isinstance(record.get(k), (str, int))
        and not isinstance(record.get(k), bool)
        and str(record.get(k)).strip()
        for k in ("published_date", "year", "date")
    )
    if not has_date:
        card = replace(card, published_date=None)
    return tag_resolved_provenance(card, prov_tag)


def resolve_doi_card(
    doi: str,
    *,
    consume_budget: Callable[[], bool],
    crossref_lookup: Callable[[str], Mapping[str, Any] | None],
    doi_org_lookup: Callable[[str], Mapping[str, Any] | None],
) -> SourceCard | None:
    if not consume_budget():
        return None
    record = crossref_lookup(doi)
    source_tag: FieldProvenance | str = FieldProvenance.CROSSREF
    if record is None:
        if not consume_budget():
            return None
        record = doi_org_lookup(doi)
        source_tag = DOI_ORG_PROVENANCE
    if not isinstance(record, Mapping) or not record:
        return None
    return record_to_resolved_card(record, source_tag)
