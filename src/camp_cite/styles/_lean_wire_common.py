"""Style-blind Lean 4 wire protocol plumbing shared across citation style encoders."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from camp_cite.coerce import parse_partial_date
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SourceCard,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._author_common import probe_creator_sort_key
from camp_cite.styles._lean_wire_bounds import (
    WIRE_MAX_BYTES,
    WIRE_MAX_DEPTH,
    WIRE_MAX_ELEMENTS,
    WIRE_MAX_STRING_LEN,
    WIRE_MAX_TITLE_CHARS,
    WIRE_MAX_TOTAL_CLUSTER_ITEMS,
    LeanWireBoundsError,
    clean_field_text,
    is_bce_date,
    sanitize_clean_text,
    validate_wire_bounds,
)
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form

__all__ = [
    "EncodedWireDocument",
    "LeanWireBoundsError",
    "WIRE_MAX_BYTES",
    "WIRE_MAX_DEPTH",
    "WIRE_MAX_ELEMENTS",
    "WIRE_MAX_STRING_LEN",
    "WIRE_MAX_TITLE_CHARS",
    "WIRE_MAX_TOTAL_CLUSTER_ITEMS",
    "allocate_secondary_id",
    "append_probe_clusters",
    "build_wire_record_id_map",
    "clean_field_text",
    "encode_wire_cluster",
    "encode_wire_document",
    "is_bce_date",
    "maybe_warn_secondary_bce_date",
    "normalize_affix_prefix",
    "normalize_affix_suffix",
    "ordered_probe_ids",
    "probe_sort_key",
    "promote_bare_family_mononym",
    "safe_secondary_date",
    "sanitize_clean_text",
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
    record_id_map: Mapping[str, str] = field(default_factory=dict)
    sections_by_id: Mapping[str, str] = field(default_factory=dict)


def safe_secondary_date(raw_year: str) -> PartialDate | None:
    """Parse a bounded secondary-source year string into ``PartialDate`` or ``None``."""
    cleaned = clean_field_text(raw_year)
    if not cleaned or len(cleaned) > 120:
        return None
    try:
        return parse_partial_date(cleaned, "")
    except ValueError:
        return None


def promote_bare_family_mononym(contrib: Contributor) -> Contributor:
    """Promote a personal contributor with only a family name to mononym form."""
    if (
        not contrib.is_organisation
        and not contrib.is_mononym
        and not contrib.given.strip()
        and not contrib.static_ordering
    ):
        return Contributor(
            family=contrib.family,
            non_dropping_particle=contrib.non_dropping_particle,
            dropping_particle=contrib.dropping_particle,
            suffix=contrib.suffix,
            literal=contrib.literal,
            is_mononym=True,
            role=contrib.role,
        )
    return contrib


def maybe_warn_secondary_bce_date(
    diagnostics: list[CheckIssue] | None,
    encoded_date: Mapping[str, Any],
    parsed_date: PartialDate | None,
    raw_year: str,
    host_source_id: str,
) -> None:
    """Append an ``UNSUPPORTED_BCE_DATE`` warning when a secondary BCE year maps to ``no_date``."""
    if (
        diagnostics is not None
        and encoded_date.get("status") == "no_date"
        and is_bce_date(parsed_date, raw_year)
    ):
        diagnostics.append(
            CheckIssue(
                code="UNSUPPORTED_BCE_DATE",
                severity="warning",
                message=(
                    f"Secondary citation primary year '{clean_field_text(raw_year)}' "
                    "uses a BCE/BC era date that camp-cite-cli represents as 'no date'."
                ),
                source_id=clean_field_text(host_source_id),
            )
        )


def normalize_affix_prefix(raw: str) -> str:
    """Normalize a citation item prefix with a single trailing space when non-empty."""
    cleaned = clean_field_text(raw)
    return f"{cleaned} " if cleaned else ""


def normalize_affix_suffix(raw: str) -> str:
    """Normalize a citation item suffix, prefixing ``', '`` unless already punctuated."""
    cleaned = clean_field_text(raw)
    if not cleaned:
        return ""
    return cleaned if cleaned[0] in ",;:" else f", {cleaned}"


def allocate_secondary_id(existing_ids: set[str], next_secondary_idx: list[int]) -> str:
    """Allocate the next unused ``__sec_<n>`` synthetic record ID and reserve it."""
    while f"__sec_{next_secondary_idx[0]}" in existing_ids:
        next_secondary_idx[0] += 1
    sec_id = f"__sec_{next_secondary_idx[0]}"
    next_secondary_idx[0] += 1
    existing_ids.add(sec_id)
    return sec_id


def _encode_wire_cluster_item(
    item: CitationItem,
    *,
    suppress_author: bool,
    suppress_date: bool,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
    build_secondary_record: Callable[..., dict[str, Any]],
    encode_locator: Callable[[Locator | None], dict[str, Any] | None],
    include_primary_locator: bool,
    diagnostics: list[CheckIssue] | None,
) -> dict[str, Any]:
    if item.secondary_of is not None:
        sec_id = allocate_secondary_id(existing_ids, next_secondary_idx)
        secondary_records.append(
            build_secondary_record(
                sec_id,
                item.secondary_of,
                diagnostics,
                host_source_id=item.source_id,
            )
        )
        wire_item: dict[str, Any] = {
            "recordId": sec_id,
            "secondaryOf": clean_field_text(item.source_id),
        }
        if (
            include_primary_locator
            and (prim_loc := encode_locator(item.secondary_of.locator)) is not None
        ):
            wire_item["primaryLocator"] = prim_loc
    else:
        wire_item = {"recordId": clean_field_text(item.source_id)}
    if prefix := normalize_affix_prefix(item.prefix):
        wire_item["prefixText"] = prefix
    if suffix := normalize_affix_suffix(item.suffix):
        wire_item["suffixText"] = suffix
    if (loc := encode_locator(item.locator)) is not None:
        wire_item["locator"] = loc
    if suppress_author:
        wire_item["suppressAuthor"] = True
    if suppress_date:
        wire_item["suppressDate"] = True
    return wire_item


def encode_wire_cluster(
    cluster: CitationCluster,
    *,
    cluster_id: str,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
    build_secondary_record: Callable[..., dict[str, Any]],
    encode_locator: Callable[[Locator | None], dict[str, Any] | None],
    include_primary_locator: bool = False,
    diagnostics: list[CheckIssue] | None = None,
) -> dict[str, Any]:
    """Encode one Core ``CitationCluster`` into a Lean wire cluster envelope."""
    mode = validate_citation_form(cluster.form)
    items = [
        _encode_wire_cluster_item(
            item,
            suppress_author=cluster.suppress_author,
            suppress_date=cluster.suppress_date,
            secondary_records=secondary_records,
            next_secondary_idx=next_secondary_idx,
            existing_ids=existing_ids,
            build_secondary_record=build_secondary_record,
            encode_locator=encode_locator,
            include_primary_locator=include_primary_locator,
            diagnostics=diagnostics,
        )
        for item in cluster.items
    ]
    return {"id": cluster_id, "mode": mode, "items": items}


def probe_sort_key(
    card: SourceCard,
    *,
    initials_fn: Callable[[str], str],
) -> tuple[tuple[tuple[str, str], ...], int, str, str]:
    """Return a deterministic probe sort key aligned with Lean creator sorting."""
    creators = card.authors or card.editors
    if creators:
        creator_key = tuple(
            probe_creator_sort_key(c, initials_fn=initials_fn, fold_fn=fold_sort_text)
            for c in creators
        )
    else:
        creator_key = ((fold_sort_text(card.title), ""),)
    yr = (
        card.published_date.year
        if (card.published_date is not None and card.published_date.year is not None)
        else 10**9
    )
    return (creator_key, yr, fold_sort_text(card.title), card.source_id)


def ordered_probe_ids(
    cited_ids: Sequence[str],
    clusters: Sequence[CitationCluster],
    card_map: Mapping[str, SourceCard],
    *,
    sort_key_fn: Callable[[SourceCard], tuple[Any, ...]],
) -> list[str]:
    """Order probe source IDs by first citation appearance, then deterministic sort key."""
    if not clusters:
        return sorted(cited_ids, key=lambda sid: sort_key_fn(card_map[sid]))
    seen: set[str] = set()
    ordered: list[str] = []
    for cl in sorted(clusters, key=lambda c: c.position_index):
        for item in cl.items:
            if item.source_id in card_map and item.source_id not in seen:
                seen.add(item.source_id)
                ordered.append(item.source_id)
    rest = sorted(
        (sid for sid in cited_ids if sid not in seen),
        key=lambda sid: sort_key_fn(card_map[sid]),
    )
    return ordered + rest


def build_wire_record_id_map(cited_ids: Sequence[str]) -> dict[str, str]:
    """Map each sanitized wire record ID back to its unique raw ``SourceCard.source_id``."""
    record_id_map: dict[str, str] = {}
    for sid in cited_ids:
        clean_sid = clean_field_text(sid)
        existing = record_id_map.get(clean_sid)
        if existing is not None and existing != sid:
            raise ValueError(
                f"Source IDs collide after sanitization on wire record ID {clean_sid!r}."
            )
        record_id_map[clean_sid] = sid
    return record_id_map


def append_probe_clusters(
    wire_clusters: list[dict[str, Any]],
    probe_ids: Sequence[str],
    used_cluster_ids: set[str],
    probe_map: dict[str, tuple[str, str]],
) -> None:
    """Append sanitized parenthetical and narrative probe clusters without ID collisions."""
    if len(wire_clusters) + 2 * len(probe_ids) > WIRE_MAX_ELEMENTS:
        return
    for sid in probe_ids:
        clean_sid = clean_field_text(sid)
        p_id, n_id = f"__probe_p_{clean_sid}", f"__probe_n_{clean_sid}"
        suffix = 1
        while p_id in used_cluster_ids or n_id in used_cluster_ids:
            p_id = f"__probe_p_{clean_sid}__{suffix}"
            n_id = f"__probe_n_{clean_sid}__{suffix}"
            suffix += 1
        used_cluster_ids.update((p_id, n_id))
        wire_clusters.append(
            {"id": p_id, "mode": "parenthetical", "items": [{"recordId": clean_sid}]}
        )
        wire_clusters.append({"id": n_id, "mode": "narrative", "items": [{"recordId": clean_sid}]})
        probe_map[p_id] = (sid, "parenthetical")
        probe_map[n_id] = (sid, "narrative")


def encode_wire_document(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster],
    *,
    encode_record: Callable[[SourceCard, list[CheckIssue]], dict[str, Any]],
    encode_cluster: Callable[..., dict[str, Any]],
    probe_sort_key_fn: Callable[[SourceCard], tuple[Any, ...]],
    style_wire_id: str | None = None,
    skip_in_text_only_probes: bool = False,
    extra_document_fields: Mapping[str, Any] | None = None,
) -> EncodedWireDocument:
    """Encode Core cards and clusters into a bounded style-neutral Lean wire document."""
    card_map, cited_ids = collect_cited_cards(cards, clusters)
    record_id_map = build_wire_record_id_map(cited_ids)
    diagnostics: list[CheckIssue] = []
    wire_records = [encode_record(card_map[sid], diagnostics) for sid in cited_ids]
    sections_by_id = {
        record_id_map.get(str(rec["id"]), str(rec["id"])): str(rec.get("section") or "")
        for rec in wire_records
        if isinstance(rec.get("id"), str) and str(rec["id"]) in record_id_map
    }
    existing_ids: set[str] = {str(r["id"]) for r in wire_records}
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
            encode_cluster(
                cluster,
                cluster_id=cid,
                secondary_records=secondary_records,
                next_secondary_idx=next_secondary_idx,
                existing_ids=existing_ids,
                diagnostics=diagnostics,
            )
        )
        cluster_ids.append((cid, cluster))

    probe_map: dict[str, tuple[str, str]] = {}
    probe_ids = ordered_probe_ids(cited_ids, clusters, card_map, sort_key_fn=probe_sort_key_fn)
    if skip_in_text_only_probes:
        probe_ids = [sid for sid in probe_ids if not card_map[sid].in_text_only]
    append_probe_clusters(wire_clusters, probe_ids, used_cluster_ids, probe_map)

    wire_records.extend(secondary_records)
    document: dict[str, Any] = {"schemaVersion": 1}
    if style_wire_id is not None:
        document["style"] = style_wire_id
    document["records"] = wire_records
    document["clusters"] = wire_clusters
    if extra_document_fields:
        document.update(extra_document_fields)
    validate_wire_bounds(document)
    return EncodedWireDocument(
        document=document,
        diagnostics=tuple(diagnostics),
        cited_ids=tuple(cited_ids),
        cluster_ids=tuple(cluster_ids),
        probe_cluster_map=probe_map,
        secondary_counter=next_secondary_idx[0],
        record_id_map=record_id_map,
        sections_by_id=sections_by_id,
    )
