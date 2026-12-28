"""Strict JSON wire encoder from Camp Cite models to the Lean CTR 13th kernel contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from camp_cite.coerce import contributors_from_raw, normalize_source_type, parse_partial_date
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    SecondaryRef,
    SourceCard,
    SourceType,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form
from camp_cite.styles.harvard_ctr._common import (
    article_label,
    edition_label,
    format_day_month_from_date_obj,
    format_version_ctr,
    issue_label,
    volume_label,
)
from camp_cite.styles.harvard_ctr._lean_fields import (
    WIRE_MAX_BYTES,
    WIRE_MAX_DEPTH,
    WIRE_MAX_ELEMENTS,
    WIRE_MAX_STRING_LEN,
    LeanWireBoundsError,
    encode_contributor_for_lean,
    encode_date_status_for_lean,
    encode_locator_for_lean,
    encode_page_string_for_lean,
    encode_partial_date_for_lean,
    join_initials_first_names,
    normalize_url_for_lean,
    resolve_record_creators_and_editors,
    validate_wire_bounds,
)
from camp_cite.styles.harvard_ctr._lean_sections import (
    clean_field_text,
    resolve_ctr_section,
    sanitize_clean_text,
    tokenize_title_for_lean,
)

__all__ = [
    "EncodedWireDocument",
    "LeanWireBoundsError",
    "WIRE_MAX_BYTES",
    "WIRE_MAX_DEPTH",
    "WIRE_MAX_ELEMENTS",
    "WIRE_MAX_STRING_LEN",
    "encode_cluster_for_lean",
    "encode_contributor_for_lean",
    "encode_document_for_lean",
    "encode_locator_for_lean",
    "normalize_url_for_lean",
    "resolve_ctr_section",
    "sanitize_clean_text",
    "tokenize_title_for_lean",
    "validate_wire_bounds",
]


@dataclass(frozen=True)
class EncodedWireDocument:
    """Encoded Lean wire request paired with pre-wire diagnostics and cluster lookup keys."""

    document: dict[str, Any]
    diagnostics: tuple[CheckIssue, ...]
    cited_ids: tuple[str, ...]
    cluster_ids: tuple[tuple[str, CitationCluster], ...]
    probe_cluster_map: Mapping[str, tuple[str, str]]
    secondary_counter: int


def _resolve_container_and_media(
    card: SourceCard,
    stype: SourceType,
) -> tuple[str, str, str]:
    container = clean_field_text(card.container_title)
    if not container and stype == SourceType.CONFERENCE_PAPER:
        container = clean_field_text(card.conference_name)
    elif not container and stype == SourceType.PREPRINT:
        container = clean_field_text(card.archive)
    medium = clean_field_text(card.medium)
    format_tag = clean_field_text(card.descriptors[0]) if card.descriptors else ""
    if not format_tag and stype in {
        SourceType.PREPRINT,
        SourceType.SOCIAL_MEDIA,
        SourceType.SOFTWARE,
    }:
        format_tag = clean_field_text(card.genre)
    if not medium and stype == SourceType.SOCIAL_MEDIA:
        medium = container or format_tag
        if medium == container:
            container = ""
    return container, format_tag, medium


def _resolve_role_texts(card: SourceCard) -> tuple[str, str, str]:
    translators = list(card.translators) + [
        c for c in card.other_contributors if c.role.strip().casefold() == "translator"
    ]
    translator_text = join_initials_first_names(translators) or clean_field_text(
        card.extra.get("legacy_translator", "")
    )
    narrator_text = join_initials_first_names(
        [c for c in card.other_contributors if c.role.strip().casefold() == "narrator"]
    )
    illustrator_text = join_initials_first_names(
        [c for c in card.other_contributors if c.role.strip().casefold() == "illustrator"]
    )
    return translator_text, narrator_text, illustrator_text


def _populate_record_locator_and_event(record: dict[str, Any], card: SourceCard) -> None:
    if card.conference_date is not None:
        ev = clean_field_text(
            format_day_month_from_date_obj(
                {
                    "year": card.conference_date.year,
                    "month": card.conference_date.month,
                    "day": card.conference_date.day,
                    "end_month": card.conference_date.end_month,
                    "end_day": card.conference_date.end_day,
                    "raw": card.conference_date.raw,
                },
                str(card.conference_date.year or ""),
            )
        )
        if ev:
            record["eventDate"] = ev
    if card.article_number.strip():
        art_num = clean_field_text(article_label(card.article_number) or card.article_number)
        if art_num:
            record["locator"] = {"kind": "articleNumber", "number": art_num}
    elif card.pages.strip():
        rec_loc = encode_page_string_for_lean(card.pages)
        if rec_loc is not None:
            record["locator"] = rec_loc
    if card.in_text_only:
        record["inTextOnly"] = True


def _populate_record_metadata(
    record: dict[str, Any],
    card: SourceCard,
    section: str,
    stype: SourceType,
) -> None:
    container, format_tag, medium = _resolve_container_and_media(card, stype)
    translator_text, narrator_text, illustrator_text = _resolve_role_texts(card)
    edition = ""
    if section in {"G23.2", "G23.3"} and card.version.strip():
        edition = clean_field_text(format_version_ctr(card.version))
    elif card.edition.strip():
        edition = clean_field_text(edition_label(card.edition) or card.edition)

    publisher = clean_field_text(
        (card.institution or card.publisher)
        if stype == SourceType.THESIS
        else (card.publisher or card.institution)
    )
    identifier = clean_field_text(
        card.legal_citation
        if stype in {SourceType.LEGISLATION, SourceType.CASE_LAW}
        else (card.report_number or card.archive_id)
    )
    jurisdiction = clean_field_text(card.jurisdiction)
    if section == "G10.5" and jurisdiction.upper() == "UK":
        jurisdiction = ""
    description = clean_field_text(card.description) or (
        clean_field_text(card.genre) if stype == SourceType.THESIS else ""
    )

    optional_str_fields = (
        ("translatedTitle", clean_field_text(card.translated_title)),
        ("containerTitle", container),
        ("edition", edition),
        ("volume", clean_field_text(volume_label(card.volume) or "")),
        ("issue", clean_field_text(issue_label(card.issue) or "")),
        ("series", clean_field_text(card.collection_title)),
        ("identifier", identifier),
        ("publisher", publisher),
        ("translator", translator_text),
        ("originalLanguage", clean_field_text(card.original_language)),
        ("narrator", narrator_text),
        ("illustrator", illustrator_text),
        ("reprintNote", clean_field_text(card.reprint_note)),
        ("formatTag", format_tag),
        ("medium", medium),
        ("recipient", clean_field_text(card.recipient)),
        ("jurisdiction", jurisdiction),
        ("description", description),
        ("venue", clean_field_text(card.conference_location)),
        ("collectionName", clean_field_text(card.archive)),
    )
    for key, val in optional_str_fields:
        if val:
            record[key] = val
    _populate_record_locator_and_event(record, card)


def _populate_record_urls_and_dates(
    record: dict[str, Any],
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> None:
    if card.doi.strip():
        norm_doi = normalize_url_for_lean(card.doi, is_doi=True)
        if norm_doi is not None:
            record["doi"] = norm_doi
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_DOI",
                    severity="warning",
                    message=f"Source '{card.source_id}' has an invalid DOI that was omitted from the wire payload.",
                    source_id=card.source_id,
                )
            )
    if card.url.strip():
        norm_url = normalize_url_for_lean(card.url, is_doi=False)
        if norm_url is not None:
            record["url"] = norm_url
        else:
            diagnostics.append(
                CheckIssue(
                    code="INVALID_URL",
                    severity="warning",
                    message=f"Source '{card.source_id}' has an invalid URL that was omitted from the wire payload.",
                    source_id=card.source_id,
                )
            )
    acc = encode_partial_date_for_lean(card.accessed_date)
    if acc is not None:
        record["accessedDate"] = acc


def _encode_record(
    card: SourceCard,
    diagnostics: list[CheckIssue],
) -> dict[str, Any]:
    section = resolve_ctr_section(card)
    stype = normalize_source_type(card.source_type)

    if card.has_et_al and len(card.authors) < 4:
        diagnostics.append(
            CheckIssue(
                code="PARTIAL_AUTHOR_LIST_ET_AL",
                severity="error",
                message=(
                    f"Source '{card.source_id}' is marked has_et_al=True with only "
                    f"{len(card.authors)} known author(s); supply all authors (4+) "
                    "before citing in Cite Them Right (13th ed.)."
                ),
                source_id=card.source_id,
                suggestion="Provide the full list of authors rather than an elided 'et al.' list.",
            )
        )

    creators, editors = resolve_record_creators_and_editors(card, section)
    record: dict[str, Any] = {
        "id": clean_field_text(card.source_id),
        "section": section,
        "date": encode_date_status_for_lean(card),
        "title": tokenize_title_for_lean(card.title, card.subtitle, card.title_casing),
    }
    if creators:
        record["creators"] = creators
    if editors:
        record["editors"] = editors
    _populate_record_metadata(record, card, section, stype)
    _populate_record_urls_and_dates(record, card, diagnostics)
    return record


def _build_secondary_primary_record(
    sec_id: str,
    secondary: SecondaryRef,
) -> dict[str, Any]:
    raw_author = clean_field_text(secondary.author)
    contribs, _has_et_al = contributors_from_raw(None, raw_author, is_org=False, role="author")
    creators = [enc for c in contribs if (enc := encode_contributor_for_lean(c)) is not None]
    parsed_date = parse_partial_date(secondary.year, "") if secondary.year.strip() else None
    dummy_card = SourceCard(source_id=sec_id, published_date=parsed_date)
    if secondary.title.strip():
        title_tokens = tokenize_title_for_lean(secondary.title)
    elif creators:
        # Lean G01.diagnose flags empty title even on inTextOnly records; creators take precedence in-text.
        title_tokens = [{"kind": "plainWord", "text": "Primary"}]
    else:
        title_tokens = []
    rec: dict[str, Any] = {
        "id": sec_id,
        "section": "G1.1",
        "date": encode_date_status_for_lean(dummy_card),
        "title": title_tokens,
        "inTextOnly": True,
    }
    if creators:
        rec["creators"] = creators
    return rec


def _normalize_prefix(raw: str) -> str:
    cleaned = clean_field_text(raw)
    return f"{cleaned} " if cleaned else ""


def _normalize_suffix(raw: str) -> str:
    cleaned = clean_field_text(raw)
    if not cleaned:
        return ""
    return cleaned if cleaned[0] in ",;:" else f", {cleaned}"


def encode_cluster_for_lean(
    cluster: CitationCluster,
    *,
    cluster_id: str,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
) -> dict[str, Any]:
    """Encode one Core ``CitationCluster`` into a Lean wire cluster, inverting ``SecondaryRef``."""
    mode = validate_citation_form(cluster.form)
    items = [
        _encode_cluster_item(
            item,
            suppress_author=cluster.suppress_author,
            secondary_records=secondary_records,
            next_secondary_idx=next_secondary_idx,
            existing_ids=existing_ids,
        )
        for item in cluster.items
    ]
    return {"id": cluster_id, "mode": mode, "items": items}


def _encode_cluster_item(
    item: CitationItem,
    *,
    suppress_author: bool,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
) -> dict[str, Any]:
    if item.secondary_of is not None:
        while f"__sec_{next_secondary_idx[0]}" in existing_ids:
            next_secondary_idx[0] += 1
        sec_id = f"__sec_{next_secondary_idx[0]}"
        next_secondary_idx[0] += 1
        existing_ids.add(sec_id)
        secondary_records.append(_build_secondary_primary_record(sec_id, item.secondary_of))
        wire_item: dict[str, Any] = {
            "recordId": sec_id,
            "secondaryOf": clean_field_text(item.source_id),
        }
    else:
        wire_item = {"recordId": clean_field_text(item.source_id)}
    prefix = _normalize_prefix(item.prefix)
    if prefix:
        wire_item["prefixText"] = prefix
    suffix = _normalize_suffix(item.suffix)
    if suffix:
        wire_item["suffixText"] = suffix
    loc = encode_locator_for_lean(item.locator)
    if loc is not None:
        wire_item["locator"] = loc
    if suppress_author:
        wire_item["suppressAuthor"] = True
    return wire_item


def _probe_sort_key(card: SourceCard) -> tuple[str, int, str, str]:
    if card.authors:
        lead_key = fold_sort_text(card.authors[0].literal or card.authors[0].family)
    elif card.editors:
        lead_key = fold_sort_text(card.editors[0].literal or card.editors[0].family)
    else:
        lead_key = fold_sort_text(card.title)
    yr = (
        card.published_date.year
        if (card.published_date is not None and card.published_date.year is not None)
        else 10**9
    )
    return (lead_key, yr, fold_sort_text(card.title), card.source_id)


def encode_document_for_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
) -> EncodedWireDocument:
    """Encode Core ``SourceCard``s and ``CitationCluster``s into a bounded Lean wire document."""
    card_map, cited_ids = collect_cited_cards(cards, clusters)
    diagnostics: list[CheckIssue] = []
    wire_records = [_encode_record(card_map[sid], diagnostics) for sid in cited_ids]
    existing_ids: set[str] = {r["id"] for r in wire_records}
    secondary_records: list[dict[str, Any]] = []
    next_secondary_idx = [0]

    wire_clusters: list[dict[str, Any]] = []
    cluster_ids: list[tuple[str, CitationCluster]] = []
    used_cluster_ids: set[str] = set()
    for idx, cluster in enumerate(sorted(clusters, key=lambda c: c.position_index)):
        base_cid = clean_field_text(cluster.occurrence_id) or f"__cl_{idx}"
        cid = f"{base_cid}__{idx}" if base_cid in used_cluster_ids else base_cid
        used_cluster_ids.add(cid)
        wire_clusters.append(
            encode_cluster_for_lean(
                cluster,
                cluster_id=cid,
                secondary_records=secondary_records,
                next_secondary_idx=next_secondary_idx,
                existing_ids=existing_ids,
            )
        )
        cluster_ids.append((cid, cluster))

    probe_map: dict[str, tuple[str, str]] = {}
    probe_ids = (
        cited_ids if clusters else sorted(cited_ids, key=lambda s: _probe_sort_key(card_map[s]))
    )
    if len(wire_clusters) + 2 * len(probe_ids) <= WIRE_MAX_ELEMENTS:
        for sid in probe_ids:
            p_id, n_id = f"__probe_p_{sid}", f"__probe_n_{sid}"
            if p_id in used_cluster_ids or n_id in used_cluster_ids:
                continue
            used_cluster_ids.update((p_id, n_id))
            clean_sid = clean_field_text(sid)
            wire_clusters.append(
                {"id": p_id, "mode": "parenthetical", "items": [{"recordId": clean_sid}]}
            )
            wire_clusters.append(
                {"id": n_id, "mode": "narrative", "items": [{"recordId": clean_sid}]}
            )
            probe_map[p_id] = (sid, "parenthetical")
            probe_map[n_id] = (sid, "narrative")

    wire_records.extend(secondary_records)
    document: dict[str, Any] = {
        "schemaVersion": 1,
        "records": wire_records,
        "clusters": wire_clusters,
        "listAllAuthorsInRefs": bool(list_all_authors_in_refs),
        "strictAccessedDate": bool(strict_accessed_date),
    }
    validate_wire_bounds(document)
    return EncodedWireDocument(
        document=document,
        diagnostics=tuple(diagnostics),
        cited_ids=tuple(cited_ids),
        cluster_ids=tuple(cluster_ids),
        probe_cluster_map=probe_map,
        secondary_counter=next_secondary_idx[0],
    )
