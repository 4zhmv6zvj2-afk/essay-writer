"""Standalone Camp Cite generate() pipeline and shared input/output models."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from camp_cite._engine_convert_match import strip_placeholder_entry
from camp_cite._title_casing_advisory import title_casing_advisories
from camp_cite.coerce import (
    dedupe_contributors,
    mapping_to_source_card,
    normalize_source_type,
)
from camp_cite.docx_io import write_references_docx
from camp_cite.identifiers import canonical_doi, canonical_url, is_doi_url
from camp_cite.model import (
    BibliographyLayout,
    CitationCluster,
    CitationItem,
    FieldProvenance,
    MetadataResolver,
    ReferenceEntry,
    SourceCard,
    SourceType,
    TextRun,
)
from camp_cite.registry import get_style
from camp_cite.styles.base import StylePlugin
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text

_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(r"\[missing[^\]]{0,60}\]", re.IGNORECASE)

_NON_REGISTRY_TITLE_TYPES: Final[frozenset[SourceType]] = frozenset(
    {
        SourceType.LEGISLATION,
        SourceType.CASE_LAW,
        SourceType.SOCIAL_MEDIA,
        SourceType.SOFTWARE,
        SourceType.AUDIOVISUAL,
        SourceType.STANDARD,
    }
)

_PROV_SEQ_FIELDS: Final[tuple[str, ...]] = tuple(
    "authors editors translators other_contributors descriptors".split()
)
_PROV_DATE_FIELDS: Final[tuple[str, ...]] = tuple(
    "published_date accessed_date original_date conference_date".split()
)
_PROV_STR_FIELDS: Final[tuple[str, ...]] = tuple(
    (
        "title subtitle original_title short_title translated_title "
        "container_title container_title_short collection_title volume_title "
        "volume issue supplement pages article_number edition "
        "publisher publisher_place institution genre report_number "
        "version archive archive_id conference_name conference_location "
        "handle part_label jurisdiction legal_citation court "
        "doi url isbn issn pmid pmcid arxiv_id"
    ).split()
)
_MERGE_NONSTR_FIELDS: Final[tuple[str, ...]] = tuple(
    "authors editors translators published_date accessed_date original_date".split()
)
_MERGE_STR_FIELDS: Final[tuple[str, ...]] = tuple(
    (
        "title subtitle container_title container_title_short "
        "volume issue pages article_number edition "
        "publisher publisher_place institution genre "
        "report_number version archive arxiv_id doi url"
    ).split()
)


@dataclass(frozen=True)
class GeneratedSourceOutput:
    """Rendered parenthetical, narrative, and bibliography output for one source."""

    source_id: str
    parenthetical: str
    narrative: str
    parenthetical_runs: tuple[TextRun, ...]
    narrative_runs: tuple[TextRun, ...]
    reference: ReferenceEntry
    field_provenance: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    missing_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.field_provenance, MappingProxyType):
            object.__setattr__(
                self, "field_provenance", MappingProxyType(dict(self.field_provenance))
            )


@dataclass(frozen=True)
class GenerateResult:
    """Structured output of ``camp_cite.generate()``."""

    style_id: str
    style_display_name: str
    heading: str
    layout: BibliographyLayout
    entries: tuple[ReferenceEntry, ...] = ()
    citations: tuple[GeneratedSourceOutput, ...] = ()
    before_you_submit: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    output_docx: str = ""
    used_online_lookup: bool = False
    summary: str = ""


@dataclass(frozen=True)
class TextDraftInput:
    """Plain-text draft input for ``camp_cite.check()`` when no ``.docx`` file is used."""

    body: str = ""
    references: str = ""
    title: str = ""


def _clean_str(value: object) -> str:
    return (
        str(value).strip() if isinstance(value, (int, str)) and not isinstance(value, bool) else ""
    )


def _looks_like_doi_string(raw: str) -> bool:
    text = raw.strip()
    return text.casefold().startswith(("10.", "doi:")) or is_doi_url(text)


def _tag_user_provenance(card: SourceCard) -> SourceCard:
    prov: dict[str, FieldProvenance | str] = dict(card.field_provenance)
    for key in _PROV_SEQ_FIELDS:
        if key not in prov and getattr(card, key):
            prov[key] = FieldProvenance.USER_SUPPLIED
    for key in _PROV_DATE_FIELDS:
        if key not in prov and getattr(card, key) is not None:
            prov[key] = FieldProvenance.USER_SUPPLIED
    for key in _PROV_STR_FIELDS:
        if key not in prov and getattr(card, key).strip():
            prov[key] = FieldProvenance.USER_SUPPLIED
    return replace(card, field_provenance=prov)


def _card_from_input(
    raw: SourceCard | Mapping[str, Any] | str, index: int
) -> tuple[SourceCard, bool]:
    """Convert one input into ``(SourceCard, was_bare_lookup_string)``."""
    default_id = f"S{index + 1}"
    if isinstance(raw, SourceCard):
        sid = raw.source_id.strip() or default_id
        authors = dedupe_contributors(raw.authors)
        editors = dedupe_contributors(raw.editors)
        translators = dedupe_contributors(raw.translators)
        other = dedupe_contributors(raw.other_contributors)
        changed = (
            sid != raw.source_id
            or authors is not raw.authors
            or editors is not raw.editors
            or translators is not raw.translators
            or other is not raw.other_contributors
        )
        card = (
            replace(
                raw,
                source_id=sid,
                authors=authors,
                editors=editors,
                translators=translators,
                other_contributors=other,
            )
            if changed
            else raw
        )
        return _tag_user_provenance(card), False

    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError(f"Source entry #{index + 1} cannot be empty.")
        if _looks_like_doi_string(text):
            doi = canonical_doi(text)
            if doi:
                return (
                    SourceCard(
                        source_id=default_id,
                        source_type=SourceType.JOURNAL_ARTICLE,
                        doi=doi,
                        field_provenance={"doi": FieldProvenance.USER_SUPPLIED},
                    ),
                    True,
                )
        if text.casefold().startswith(("http://", "https://")):
            url = canonical_url(text) or text
            return (
                SourceCard(
                    source_id=default_id,
                    source_type=SourceType.WEBPAGE,
                    url=url,
                    field_provenance={"url": FieldProvenance.USER_SUPPLIED},
                ),
                True,
            )
        return (
            SourceCard(
                source_id=default_id,
                source_type=SourceType.OTHER,
                title=text,
                field_provenance={"title": FieldProvenance.USER_SUPPLIED},
            ),
            True,
        )

    if not isinstance(raw, Mapping):
        raise TypeError(f"Unsupported source entry type at index {index}: {type(raw).__name__}")

    sid = _clean_str(raw.get("source_id")) or default_id
    card = mapping_to_source_card(raw, source_id=sid)
    return _tag_user_provenance(card), False


def _merge_resolved_card(
    user_card: SourceCard,
    resolved: SourceCard,
    *,
    allow_source_type_override: bool = False,
) -> SourceCard:
    """Fill only missing fields on ``user_card`` from ``resolved``, tagging provenance."""
    prov: dict[str, FieldProvenance | str] = dict(user_card.field_provenance)
    updates: dict[str, Any] = {}

    if (
        user_card.source_type == SourceType.OTHER or allow_source_type_override
    ) and resolved.source_type != SourceType.OTHER:
        updates["source_type"] = resolved.source_type
        prov["source_type"] = resolved.field_provenance.get("source_type", FieldProvenance.INFERRED)
    for field_name in _MERGE_NONSTR_FIELDS:
        res_val = getattr(resolved, field_name)
        if not getattr(user_card, field_name) and res_val:
            updates[field_name] = res_val
            prov[field_name] = resolved.field_provenance.get(field_name, FieldProvenance.INFERRED)
    for field_name in _MERGE_STR_FIELDS:
        res_val = getattr(resolved, field_name).strip()
        if not getattr(user_card, field_name).strip() and res_val:
            updates[field_name] = res_val
            prov[field_name] = resolved.field_provenance.get(field_name, FieldProvenance.INFERRED)
    if resolved.retracted and not user_card.retracted:
        updates["retracted"] = True
        if resolved.retraction_doi:
            updates["retraction_doi"] = resolved.retraction_doi
    updates["field_provenance"] = prov
    return replace(user_card, **updates)


def _needs_resolution(card: SourceCard) -> bool:
    stype = normalize_source_type(card.source_type)
    # Never send non-registry source titles (legal/social/software/AV/standards) to Crossref/OpenAlex.
    if stype in _NON_REGISTRY_TITLE_TYPES:
        return bool(card.doi.strip()) and not (
            card.authors and card.published_date is not None and card.title.strip()
        )
    return not (card.authors and card.published_date is not None and card.title.strip()) or (
        stype == SourceType.JOURNAL_ARTICLE and not card.container_title.strip()
    )


def _resolve_generate_plugin(
    style_id: str,
    *,
    list_all_authors_in_refs: bool,
    strict_accessed_date: bool,
    force_accessed_with_doi: bool,
) -> StylePlugin:
    plugin = get_style(style_id)
    if plugin.metadata.style_id == "harvard_ctr" and (
        not list_all_authors_in_refs or strict_accessed_date or force_accessed_with_doi
    ):
        return HarvardCtrPlugin(
            list_all_authors_in_refs=list_all_authors_in_refs,
            strict_accessed_date=strict_accessed_date,
            force_accessed_with_doi=force_accessed_with_doi,
        )
    return plugin


def generate(
    sources: Sequence[SourceCard | Mapping[str, Any] | str],
    *,
    style_id: str = "harvard_ctr",
    resolver: MetadataResolver | None = None,
    output_docx: Path | str | None = None,
    overwrite: bool = False,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
    force_accessed_with_doi: bool = False,
) -> GenerateResult:
    """Generate in-text citations and an ordered, styled References list for ``sources``.

    Offline by default: never makes network requests when ``resolver is None``.
    Zero inline ``[missing ...]`` placeholders are emitted; missing target-style
    fields are reported in ``before_you_submit``.
    """
    plugin = _resolve_generate_plugin(
        style_id,
        list_all_authors_in_refs=list_all_authors_in_refs,
        strict_accessed_date=strict_accessed_date,
        force_accessed_with_doi=force_accessed_with_doi,
    )
    meta = plugin.metadata
    if not sources:
        raise ValueError("Please provide at least one source to generate references.")

    cards: list[SourceCard] = []
    bare_offline_ids: set[str] = set()
    used_online = False
    warnings: list[str] = []

    seen_ids: set[str] = set()
    for idx, raw in enumerate(sources):
        card, was_bare = _card_from_input(raw, idx)
        if card.source_id in seen_ids:
            suffix = 2
            while f"{card.source_id}_{suffix}" in seen_ids:
                suffix += 1
            card = replace(card, source_id=f"{card.source_id}_{suffix}")
        seen_ids.add(card.source_id)

        if resolver is not None and _needs_resolution(card):
            used_online = True
            resolved_card: SourceCard | None = None
            stype_card = normalize_source_type(card.source_type)
            if card.doi.strip():
                resolved_card = resolver.resolve_doi(card.doi.strip())
            elif card.title.strip() and stype_card not in _NON_REGISTRY_TITLE_TYPES:
                lead_author = card.authors[0].family if card.authors else ""
                yr = card.published_date.year if card.published_date else None
                matches = resolver.resolve_query(
                    title=card.title.strip(), author=lead_author, year=yr
                )
                if matches:
                    resolved_card = matches[0]
            if resolved_card is not None:
                card = _merge_resolved_card(
                    card, resolved_card, allow_source_type_override=was_bare
                )
            elif was_bare:
                warnings.append(
                    f"{clean_field_text(card.source_id)}: Online lookup found no matching bibliographic record."
                )
        elif was_bare and resolver is None:
            bare_offline_ids.add(card.source_id)

        cards.append(card)

    plan = plugin.plan_document(cards)
    raw_entries = plugin.render_bibliography(plan)
    entries_by_id: dict[str, ReferenceEntry] = {}
    cleaned_entries: list[ReferenceEntry] = []

    for entry in raw_entries:
        entry = strip_placeholder_entry(entry, placeholder_re=_PLACEHOLDER_RE)
        entries_by_id[entry.source_id] = entry
        cleaned_entries.append(entry)

    citations_out: list[GeneratedSourceOutput] = []
    before_you_submit: list[str] = []

    for pos, sid in enumerate(plan.bibliography_order):
        card = plan.cards[sid]
        item = (CitationItem(source_id=sid),)
        rendered_p = plugin.render_cluster(
            CitationCluster(f"gen-p-{pos}", "parenthetical", item, pos * 2), plan
        )
        rendered_n = plugin.render_cluster(
            CitationCluster(f"gen-n-{pos}", "narrative", item, pos * 2 + 1), plan
        )
        missing, checklist_items = plugin.check_missing_fields(
            card, was_bare_offline=sid in bare_offline_ids
        )
        before_you_submit.extend(checklist_items)
        before_you_submit.extend(title_casing_advisories(card, entries_by_id[sid].text))
        if card.retracted:
            warnings.append(f"{clean_field_text(sid)}: Retracted work flagged.")

        prov_strs = {str(k): str(v) for k, v in card.field_provenance.items()}
        citations_out.append(
            GeneratedSourceOutput(
                source_id=sid,
                parenthetical=rendered_p.inline_text,
                narrative=rendered_n.inline_text,
                parenthetical_runs=rendered_p.inline_runs,
                narrative_runs=rendered_n.inline_runs,
                reference=entries_by_id[sid],
                field_provenance=prov_strs,
                missing_fields=missing,
            )
        )

    written_path = ""
    if output_docx is not None:
        saved = write_references_docx(
            cleaned_entries,
            output_docx,
            layout=meta.bibliography_layout,
            style_display_name=meta.display_name,
            heading=meta.default_heading,
            overwrite=overwrite,
        )
        written_path = str(saved)

    checklist_note = (
        f" {len(before_you_submit)} item(s) to check before submitting."
        if before_you_submit
        else " All recommended fields are present."
    )
    summary = (
        f"Generated {len(cleaned_entries)} reference(s) in {meta.display_name}.{checklist_note}"
    )
    return GenerateResult(
        style_id=meta.style_id,
        style_display_name=meta.display_name,
        heading=meta.default_heading,
        layout=meta.bibliography_layout,
        entries=tuple(cleaned_entries),
        citations=tuple(citations_out),
        before_you_submit=tuple(before_you_submit),
        warnings=tuple(warnings),
        output_docx=written_path,
        used_online_lookup=used_online,
        summary=summary,
    )
