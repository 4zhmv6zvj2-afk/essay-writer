"""Single-owner adapter bridging Essay Writer records and markers to ``camp_cite``."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite import (
    CitationCluster,
    CitationItem,
    SecondaryRef,
    SourceCard,
    StylePlugin,
    TextRun,
    get_style,
    mapping_to_source_card,
    page_value_kind,
    parse_locator,
    resolve_style_alias,
)
from camp_cite.styles.harvard_ctr import (
    clean_str,
    clean_text,
    format_harvard_author,
    line_covers_cite,
    normalize_author,
    sort_name,
)
from camp_cite.styles.harvard_ctr import (
    style_reference_line as _style_harvard_reference_line,
)
from essay_writer.citations.writer_markers import MarkerSpan, marker_ids
from essay_writer.domain.ir import (
    DEFAULT_REFERENCING_STYLE,
    EvidenceRecord,
    ReferencingStyle,
    normalize_referencing_style,
)
from essay_writer.research.sources import short_form

__all__ = [
    "SUPPORTED_ESSAY_STYLE_NAMES",
    "evidence_record_to_source_card",
    "format_harvard_author",
    "format_reference_for_style",
    "get_essay_style",
    "marker_span_to_cluster",
    "normalize_author",
    "normalize_essay_style",
    "page_value_kind",
    "sort_name",
    "source_mapping_to_card",
    "style_display_name",
    "style_saved_reference_line",
    "uncovered_citation_markers",
]

SUPPORTED_ESSAY_STYLE_NAMES: Final[dict[ReferencingStyle, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right, UK)",
    "harvard_au": "Harvard (Australian / UNSW)",
    "apa7": "APA 7th Edition",
}


def normalize_essay_style(style_id: str | None = None) -> ReferencingStyle:
    """Resolve a style ID or alias to a canonical Essay Writer style (``harvard_ctr``, ``harvard_au``, or ``apa7``)."""
    if style_id is None or not str(style_id).strip():
        return DEFAULT_REFERENCING_STYLE
    raw = str(style_id).strip()
    resolved = resolve_style_alias(raw)
    if resolved in SUPPORTED_ESSAY_STYLE_NAMES:
        return resolved  # type: ignore[return-value]
    return normalize_referencing_style(raw)


def style_display_name(style_id: str | None = None) -> str:
    """Return the exact handbook display name for a supported Essay Writer style."""
    canon = normalize_essay_style(style_id)
    return SUPPORTED_ESSAY_STYLE_NAMES[canon]


def get_essay_style(style_id: str | None = None) -> StylePlugin:
    """Return the registered ``camp_cite.StylePlugin`` for ``style_id``."""
    canon = normalize_essay_style(style_id)
    return get_style(canon)


def format_reference_for_style(
    source: Mapping[str, Any],
    *,
    referencing_style: str | None = None,
) -> tuple[str, tuple[tuple[str, bool], ...]]:
    """Format one source mapping as ``(text, ((segment, italic), ...))`` under ``referencing_style``."""
    canon = normalize_essay_style(referencing_style)
    raw_id = source.get("source_id") or source.get("id") or source.get("short_id") or "S1"
    card = source_mapping_to_card(source, source_id=str(raw_id).strip() or "S1")
    plugin = get_essay_style(canon)
    plan = plugin.plan_document([card])
    entries = plugin.render_bibliography(plan)
    if not entries:
        return "", ()
    entry = entries[0]
    runs = tuple((r.text, bool(r.italic)) for r in entry.runs if r.text)
    return entry.text, runs


def style_saved_reference_line(
    line: str,
    sources: Sequence[Mapping[str, Any]] = (),
    *,
    referencing_style: str | None = None,
    exact_lookup: Mapping[str, tuple[TextRun, ...]] | None = None,
) -> tuple[TextRun, ...]:
    """Return styled ``camp_cite.TextRun`` spans for a saved reference line without re-planning."""
    cleaned = line.strip() if isinstance(line, str) else ""
    if not cleaned:
        return ()
    if exact_lookup is not None:
        hit = exact_lookup.get(cleaned)
        if hit is not None:
            return hit
    canon = normalize_essay_style(referencing_style)
    if canon == "harvard_ctr":
        return _style_harvard_reference_line(cleaned, sources).runs
    return (TextRun(cleaned),)


def _canonical_source_id(record: Mapping[str, Any]) -> str:
    for key in ("source_id", "id", "short_id"):
        ident = clean_text(record.get(key))
        if ident:
            return ident
    return ""


def _entry_cite_token(entry: Mapping[str, Any]) -> str:
    for raw in (entry.get("in_text"), short_form(dict(entry))):
        if not isinstance(raw, str) or not raw.strip():
            continue
        inner = raw.strip()
        if inner.startswith("(") and inner.endswith(")"):
            inner = inner[1:-1].strip()
        if inner and re.fullmatch(r"(.+),\s*(\d{4}[a-z]?)", inner, re.IGNORECASE):
            return inner
    return ""


def uncovered_citation_markers(
    sources: Sequence[Mapping[str, Any]],
    lines: Sequence[str],
    body_paragraphs: Sequence[str],
    *,
    stored_references: Mapping[str, str] | None = None,
    referencing_style: str | None = None,
) -> list[str]:
    """Return ``[@S#]`` markers in ``body_paragraphs`` not covered by ``lines`` or ``stored_references``."""
    cleaned_lines = [line.strip() for line in lines if isinstance(line, str) and line.strip()]
    clean_sources = [src for src in sources if isinstance(src, Mapping)]

    pool: dict[str, tuple[str, Mapping[str, Any]]] = {}
    keyed_sources: list[tuple[str, Mapping[str, Any]]] = []
    seen_canon: set[str] = set()
    for index, source in enumerate(clean_sources):
        canon = _canonical_source_id(source)
        internal_key = canon or f"__anon_{index}"
        if canon:
            if canon in seen_canon:
                continue
            seen_canon.add(canon)
        entry = (internal_key, source)
        keyed_sources.append(entry)
        for key in ("source_id", "id", "short_id"):
            alias = clean_text(source.get(key))
            if alias and alias not in pool:
                pool[alias] = entry

    rendered_by_id: dict[str, str] = {}
    if keyed_sources and cleaned_lines:
        plugin = get_essay_style(referencing_style)
        cards = [source_mapping_to_card(src, source_id=cid) for cid, src in keyed_sources]
        plan = plugin.plan_document(cards)
        for bib_entry in plugin.render_bibliography(plan):
            if bib_entry.text:
                rendered_by_id[bib_entry.source_id] = bib_entry.text

    def _is_covered(short_id: str) -> bool:
        found = pool.get(short_id)
        source = found[1] if found is not None else None
        stored_ref = ""
        if stored_references is not None and short_id in stored_references:
            stored_ref = clean_str(stored_references.get(short_id))
        if not stored_ref and source is not None:
            stored_ref = clean_str(source.get("reference"))
        if source is None and not stored_ref:
            return False
        if not cleaned_lines:
            return stored_references is not None and bool(stored_ref)
        if stored_ref and any(line == stored_ref for line in cleaned_lines):
            return True
        if source is not None:
            candidate = _entry_cite_token(source)
            if candidate and any(line_covers_cite(line, candidate) for line in cleaned_lines):
                return True
            generated, _runs = format_reference_for_style(
                source, referencing_style=referencing_style
            )
            if generated and any(line == generated for line in cleaned_lines):
                return True
            if found is not None:
                planned_text = rendered_by_id.get(found[0], "")
                if planned_text and any(line == planned_text for line in cleaned_lines):
                    return True
        return False

    missing: list[str] = []
    seen: set[str] = set()
    for para in body_paragraphs:
        if not isinstance(para, str) or not para.strip():
            continue
        for short_id in marker_ids(para):
            if short_id in seen:
                continue
            seen.add(short_id)
            if _is_covered(short_id):
                continue
            missing.append(f"[@{short_id}]")
    return missing


def source_mapping_to_card(
    source: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> SourceCard:
    """Convert any Essay Writer source mapping dict into a rich ``camp_cite.SourceCard``.

    Delegates directly to Camp Cite's single canonical coercion layer
    (``camp_cite.coerce.mapping_to_source_card``) so all 17 source types and
    every bibliographic field are preserved without invention.
    """
    return mapping_to_source_card(source, source_id=source_id)


def evidence_record_to_source_card(record: EvidenceRecord) -> SourceCard:
    """Convert an ``EvidenceRecord`` cleanly into a universal ``camp_cite.SourceCard``."""
    mapping: dict[str, Any] = {
        "source_id": record.source_id,
        "title": record.title,
        "authors": list(record.authors),
        "year": record.year,
    }
    if record.editors:
        mapping["editors"] = list(record.editors)
    if record.translators:
        mapping["translators"] = list(record.translators)
    if record.other_contributors:
        mapping["other_contributors"] = [
            {"name": name, "role": role} for name, role in record.other_contributors
        ]
    if record.published_date:
        mapping["published_date"] = record.published_date
    if record.journal:
        mapping["container"] = record.journal
    if record.container_title_short:
        mapping["container_title_short"] = record.container_title_short
    if record.subtitle:
        mapping["subtitle"] = record.subtitle
    if record.short_title:
        mapping["short_title"] = record.short_title
    if record.volume:
        mapping["volume"] = record.volume
    if record.issue:
        mapping["issue"] = record.issue
    if record.pages:
        mapping["pages"] = record.pages
    if record.article_number:
        mapping["article_number"] = record.article_number
    if record.edition:
        mapping["edition"] = record.edition
    if record.publisher:
        mapping["publisher"] = record.publisher
    if record.place:
        mapping["place"] = record.place
    if record.institution:
        mapping["institution"] = record.institution
    if record.genre:
        mapping["genre"] = record.genre
    if record.report_number:
        mapping["report_number"] = record.report_number
    if record.organisation_abbreviation:
        mapping["organisation_abbreviation"] = record.organisation_abbreviation
    if record.is_dynamic_web:
        mapping["is_dynamic_web"] = True
    if record.doi:
        mapping["doi"] = record.doi
    if record.url:
        mapping["url"] = record.url
    if record.accessed:
        mapping["accessed"] = record.accessed
    if record.source_type:
        mapping["source_type"] = record.source_type
    if record.isbn:
        mapping["isbn"] = record.isbn
    if record.issn:
        mapping["issn"] = record.issn
    if record.pmid:
        mapping["pmid"] = record.pmid
    if record.arxiv_id:
        mapping["arxiv_id"] = record.arxiv_id
    if record.version:
        mapping["version"] = record.version
    if record.archive:
        mapping["archive"] = record.archive
    if record.archive_id:
        mapping["archive_id"] = record.archive_id
    if record.conference_name:
        mapping["conference_name"] = record.conference_name
    if record.conference_location:
        mapping["conference_location"] = record.conference_location
    if record.conference_date:
        mapping["conference_date"] = record.conference_date
    if record.original_date:
        mapping["original_date"] = record.original_date
    if record.original_title:
        mapping["original_title"] = record.original_title
    if record.handle:
        mapping["handle"] = record.handle
    if record.descriptors:
        mapping["descriptors"] = list(record.descriptors)
    if record.translated_title:
        mapping["translated_title"] = record.translated_title
    if record.part_label:
        mapping["part_label"] = record.part_label
    if record.jurisdiction:
        mapping["jurisdiction"] = record.jurisdiction
    if record.legal_citation:
        mapping["legal_citation"] = record.legal_citation
    if record.court:
        mapping["court"] = record.court
    if record.locator:
        mapping["locator"] = record.locator
    if record.retracted:
        mapping["retracted"] = True
    return source_mapping_to_card(mapping, source_id=record.source_id)


def marker_span_to_cluster(
    span: MarkerSpan,
    *,
    occurrence_id: str,
    position_index: int,
    id_map: Mapping[str, str] | None = None,
    suppress_author: bool = False,
) -> CitationCluster:
    """Convert an Essay Writer ``MarkerSpan`` into a ``camp_cite.CitationCluster``."""
    items: list[CitationItem] = []
    for item in span.items:
        sid = id_map.get(item.source_id, item.source_id) if id_map is not None else item.source_id
        locator = parse_locator(item.page) if item.page else None
        primary_loc = parse_locator(item.primary_locator) if item.primary_locator else None
        secondary = (
            SecondaryRef(
                author=item.primary_author,
                year=item.primary_year or "",
                locator=primary_loc,
            )
            if item.primary_author
            else None
        )
        items.append(
            CitationItem(
                source_id=sid,
                locator=locator,
                secondary_of=secondary,
            )
        )
    return CitationCluster(
        occurrence_id=occurrence_id,
        form=span.form,
        items=tuple(items),
        position_index=position_index,
        suppress_author=suppress_author,
    )
