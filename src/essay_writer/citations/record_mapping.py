"""Pure field mapping from ``EvidenceRecord`` to ``camp_cite`` source-card dicts."""

from __future__ import annotations

from typing import Any, Final

from essay_writer.domain.ir import DEFAULT_TITLE_CASING, EvidenceRecord

_SCALAR_FIELDS: Final[tuple[str, ...]] = (
    "published_date",
    "container_title_short",
    "subtitle",
    "short_title",
    "volume",
    "issue",
    "pages",
    "article_number",
    "edition",
    "publisher",
    "place",
    "institution",
    "genre",
    "report_number",
    "organisation_abbreviation",
    "doi",
    "url",
    "accessed",
    "source_type",
    "isbn",
    "issn",
    "pmid",
    "arxiv_id",
    "version",
    "archive",
    "archive_id",
    "conference_name",
    "conference_location",
    "conference_date",
    "original_date",
    "original_title",
    "handle",
    "translated_title",
    "part_label",
    "jurisdiction",
    "legal_citation",
    "court",
    "locator",
    "source_origin",
)

_LIST_FIELDS: Final[tuple[str, ...]] = ("editors", "translators", "descriptors")
_FLAG_FIELDS: Final[tuple[str, ...]] = ("is_dynamic_web", "retracted")


def evidence_record_to_mapping(record: EvidenceRecord) -> dict[str, Any]:
    """Convert an ``EvidenceRecord`` into the mapping accepted by ``mapping_to_source_card``."""
    mapping: dict[str, Any] = {
        "source_id": record.source_id,
        "title": record.title,
        "authors": list(record.authors),
        "year": record.year,
    }
    if record.journal:
        mapping["container"] = record.journal
    for field_name in _LIST_FIELDS:
        val = getattr(record, field_name)
        if val:
            mapping[field_name] = list(val)
    if record.other_contributors:
        mapping["other_contributors"] = [
            {"name": name, "role": role} for name, role in record.other_contributors
        ]
    for field_name in _SCALAR_FIELDS:
        val = getattr(record, field_name)
        if val:
            mapping[field_name] = val
    for field_name in _FLAG_FIELDS:
        if getattr(record, field_name):
            mapping[field_name] = True
    if record.title_casing != DEFAULT_TITLE_CASING:
        mapping["title_casing"] = record.title_casing
    return mapping
