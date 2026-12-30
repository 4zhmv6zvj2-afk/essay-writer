"""Helpers and opt-in MetadataResolver bridging Essay Writer's free registries to Camp Cite."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Final

from camp_cite import FieldProvenance, SourceCard, SourceType
from essay_writer.citations.camp_cite_adapter import source_mapping_to_card
from essay_writer.research import resolvers, safe_url

MAX_ONLINE_LOOKUPS: Final[int] = 30
_MAX_QUERY_TITLE_CHARS: Final[int] = 300
_MAX_QUERY_AUTHOR_CHARS: Final[int] = 120

DATACITE_PROVENANCE: Final[str] = "datacite"
OPENLIBRARY_PROVENANCE: Final[str] = "openlibrary"
ARXIV_PROVENANCE: Final[str] = "arxiv"
PUBMED_PROVENANCE: Final[str] = "pubmed"
DOI_ORG_PROVENANCE: Final[str] = "doi_org"


def tag_resolved_provenance(card: SourceCard, prov_tag: FieldProvenance | str) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    for key, present in (
        ("source_type", card.source_type != SourceType.OTHER),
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
        ("version", bool(card.version.strip())),
        ("archive", bool(card.archive.strip())),
        ("handle", bool(card.handle.strip())),
        ("part_label", bool(card.part_label.strip())),
        ("jurisdiction", bool(card.jurisdiction.strip())),
        ("legal_citation", bool(card.legal_citation.strip())),
        ("court", bool(card.court.strip())),
        ("doi", bool(card.doi.strip())),
        ("url", bool(card.url.strip())),
        ("isbn", bool(card.isbn.strip())),
        ("issn", bool(card.issn.strip())),
        ("pmid", bool(card.pmid.strip())),
        ("pmcid", bool(card.pmcid.strip())),
        ("arxiv_id", bool(card.arxiv_id.strip())),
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
    datacite_lookup: Callable[[str], Mapping[str, Any] | None] | None = None,
) -> SourceCard | None:
    if not consume_budget():
        return None
    record = crossref_lookup(doi)
    source_tag: FieldProvenance | str = FieldProvenance.CROSSREF
    if record is None and datacite_lookup is not None:
        if not consume_budget():
            return None
        record = datacite_lookup(doi)
        source_tag = DATACITE_PROVENANCE
    if record is None:
        if not consume_budget():
            return None
        record = doi_org_lookup(doi)
        source_tag = DOI_ORG_PROVENANCE
    if not isinstance(record, Mapping) or not record:
        return None
    return record_to_resolved_card(record, source_tag)


def resolve_identifier_card(
    kind: str,
    value: str,
    *,
    consume_budget: Callable[[], bool],
    openlibrary_lookup: Callable[[str], Mapping[str, Any] | None],
    arxiv_lookup: Callable[[str], Mapping[str, Any] | None],
    pubmed_lookup: Callable[[str], Mapping[str, Any] | None],
) -> SourceCard | None:
    cleaned = value.strip()
    norm_kind = kind.strip().casefold()
    if not cleaned:
        return None
    dispatch: dict[str, tuple[Callable[[str], Mapping[str, Any] | None], str]] = {
        "isbn": (openlibrary_lookup, OPENLIBRARY_PROVENANCE),
        "arxiv": (arxiv_lookup, ARXIV_PROVENANCE),
        "arxiv_id": (arxiv_lookup, ARXIV_PROVENANCE),
        "pmid": (pubmed_lookup, PUBMED_PROVENANCE),
        "pubmed": (pubmed_lookup, PUBMED_PROVENANCE),
    }
    entry = dispatch.get(norm_kind)
    if entry is None or not consume_budget():
        return None
    lookup_fn, prov_tag = entry
    record = lookup_fn(cleaned)
    if not isinstance(record, Mapping) or not record:
        return None
    return record_to_resolved_card(record, prov_tag)


class EssayWriterMetadataResolver:
    """Opt-in MetadataResolver backed by Essay Writer's free public registries.

    Sends ONLY bibliographic identifiers or short title/author/year metadata —
    never student prose — and enforces a strict per-call outbound lookup cap.
    """

    def __init__(self, *, max_lookups: int = MAX_ONLINE_LOOKUPS) -> None:
        self._max_lookups = max(0, int(max_lookups))
        self.lookups_used = 0
        self.budget_exhausted = False

    def _consume_budget(self) -> bool:
        if self.lookups_used >= self._max_lookups:
            self.budget_exhausted = True
            return False
        self.lookups_used += 1
        return True

    def resolve_doi(self, doi: str) -> SourceCard | None:
        cleaned = doi.strip()
        mode = safe_url.resolver_mode()
        if not cleaned or mode not in {"live", "fixture"}:
            return None
        return resolve_doi_card(
            cleaned,
            consume_budget=self._consume_budget,
            crossref_lookup=resolvers.crossref_doi_lookup,
            doi_org_lookup=resolvers.doi_org_lookup,
            datacite_lookup=resolvers.datacite_doi_lookup if mode == "live" else None,
        )

    def resolve_identifier(self, kind: str, value: str) -> SourceCard | None:
        cleaned = value.strip()
        if not cleaned or safe_url.resolver_mode() != "live":
            return None
        return resolve_identifier_card(
            kind,
            cleaned,
            consume_budget=self._consume_budget,
            openlibrary_lookup=resolvers.openlibrary_isbn_lookup,
            arxiv_lookup=resolvers.arxiv_lookup,
            pubmed_lookup=resolvers.pubmed_lookup,
        )

    def resolve_query(
        self,
        *,
        title: str = "",
        author: str = "",
        year: int | None = None,
    ) -> tuple[SourceCard, ...]:
        clean_title = " ".join(title.strip().split())[:_MAX_QUERY_TITLE_CHARS]
        clean_author = " ".join(author.strip().split())[:_MAX_QUERY_AUTHOR_CHARS]
        if not clean_title or safe_url.resolver_mode() not in {"live", "fixture"}:
            return ()
        if not self._consume_budget():
            return ()
        record = resolvers.crossref_lookup(
            clean_title,
            year=year,
            author=clean_author or None,
        )
        source_tag = FieldProvenance.CROSSREF
        if record is None:
            if not self._consume_budget():
                return ()
            record = resolvers.openalex_lookup(
                clean_title,
                year=year,
                author=clean_author or None,
            )
            source_tag = FieldProvenance.OPENALEX
        if not isinstance(record, Mapping) or not record:
            return ()
        return (record_to_resolved_card(record, source_tag),)
