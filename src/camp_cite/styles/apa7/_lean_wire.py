"""Strict JSON wire encoder from Camp Cite models to the APA 7th Lean 4 kernel contract."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from camp_cite.coerce import contributors_from_raw, parse_partial_date
from camp_cite.model import CheckIssue, CitationCluster, CitationItem, SecondaryRef, SourceCard
from camp_cite.names import fold_sort_text
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form
from camp_cite.styles.apa7._authors import format_initials
from camp_cite.styles.apa7._lean_fields import (
    encode_apa_contributor,
    encode_apa_date_status,
    encode_apa_locator,
    is_bce_date,
)
from camp_cite.styles.apa7._lean_records import encode_apa_record_for_lean
from camp_cite.styles.harvard_ctr._lean_fields import WIRE_MAX_ELEMENTS, validate_wire_bounds
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean
from camp_cite.styles.harvard_ctr._lean_wire import EncodedWireDocument

__all__ = ["encode_apa_cluster_for_lean", "encode_apa_document_for_lean"]


def _safe_secondary_date(raw_year: str) -> Any:
    cleaned = clean_field_text(raw_year)
    if not cleaned or len(cleaned) > 120:
        return None
    try:
        return parse_partial_date(cleaned, "")
    except ValueError:
        return None


def _build_apa_secondary_record(
    sec_id: str,
    secondary: SecondaryRef,
    diagnostics: list[CheckIssue] | None = None,
    *,
    host_source_id: str = "",
) -> dict[str, Any]:
    raw_author = clean_field_text(secondary.author)
    contribs, has_et_al = contributors_from_raw(None, raw_author, is_org=False, role="author")
    creators: list[dict[str, Any]] = []
    for contrib in contribs:
        if (
            not contrib.is_organisation
            and not contrib.is_mononym
            and not contrib.given.strip()
            and not contrib.static_ordering
        ):
            enc = encode_apa_contributor(
                type(contrib)(
                    family=contrib.family,
                    non_dropping_particle=contrib.non_dropping_particle,
                    dropping_particle=contrib.dropping_particle,
                    suffix=contrib.suffix,
                    literal=contrib.literal,
                    is_mononym=True,
                    role=contrib.role,
                )
            )
        else:
            enc = encode_apa_contributor(contrib)
        if enc is not None:
            creators.append(enc)
    parsed_date = _safe_secondary_date(secondary.year)
    encoded_date = encode_apa_date_status(SourceCard(source_id=sec_id, published_date=parsed_date))
    if (
        diagnostics is not None
        and encoded_date.get("status") == "no_date"
        and is_bce_date(parsed_date, secondary.year)
    ):
        diagnostics.append(
            CheckIssue(
                code="UNSUPPORTED_BCE_DATE",
                severity="warning",
                message=(
                    f"Secondary citation primary year '{clean_field_text(secondary.year)}' "
                    "uses a BCE/BC era date that camp-cite-cli represents as 'no date'."
                ),
                source_id=host_source_id,
            )
        )
    if secondary.title.strip():
        title_tokens = tokenize_title_for_lean(secondary.title)
    elif creators:
        title_tokens = [{"kind": "plainWord", "text": "Primary"}]
    else:
        title_tokens = []
    # CampCite.APA7 treats inTextOnly=true as personal communication (APA §8.9),
    # so synthesized __sec_N records omit inTextOnly and are filtered out in _decode_apa_bibliography.
    rec: dict[str, Any] = {
        "id": sec_id,
        "section": "10.2",
        "date": encoded_date,
        "title": title_tokens,
    }
    if creators:
        rec["creators"] = creators
    if has_et_al:
        rec["hasEtAl"] = True
    return rec


def _normalize_affix_prefix(raw: str) -> str:
    cleaned = clean_field_text(raw)
    return f"{cleaned} " if cleaned else ""


def _normalize_affix_suffix(raw: str) -> str:
    cleaned = clean_field_text(raw)
    if not cleaned:
        return ""
    return cleaned if cleaned[0] in ",;:" else f", {cleaned}"


def encode_apa_cluster_for_lean(
    cluster: CitationCluster,
    *,
    cluster_id: str,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
    diagnostics: list[CheckIssue] | None = None,
) -> dict[str, Any]:
    """Encode one Core ``CitationCluster`` into an APA 7th Lean wire cluster."""
    mode = validate_citation_form(cluster.form)
    items = [
        _encode_apa_cluster_item(
            item,
            suppress_author=cluster.suppress_author,
            secondary_records=secondary_records,
            next_secondary_idx=next_secondary_idx,
            existing_ids=existing_ids,
            diagnostics=diagnostics,
        )
        for item in cluster.items
    ]
    return {"id": cluster_id, "mode": mode, "items": items}


def _encode_apa_cluster_item(
    item: CitationItem,
    *,
    suppress_author: bool,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
    diagnostics: list[CheckIssue] | None = None,
) -> dict[str, Any]:
    if item.secondary_of is not None:
        while f"__sec_{next_secondary_idx[0]}" in existing_ids:
            next_secondary_idx[0] += 1
        sec_id = f"__sec_{next_secondary_idx[0]}"
        next_secondary_idx[0] += 1
        existing_ids.add(sec_id)
        secondary_records.append(
            _build_apa_secondary_record(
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
    else:
        wire_item = {"recordId": clean_field_text(item.source_id)}
    if prefix := _normalize_affix_prefix(item.prefix):
        wire_item["prefixText"] = prefix
    if suffix := _normalize_affix_suffix(item.suffix):
        wire_item["suffixText"] = suffix
    if (loc := encode_apa_locator(item.locator)) is not None:
        wire_item["locator"] = loc
    if suppress_author:
        wire_item["suppressAuthor"] = True
    return wire_item


def _apa_probe_sort_key(card: SourceCard) -> tuple[Any, ...]:
    creators = card.authors or card.editors
    if creators:
        creator_key = tuple(
            (
                fold_sort_text(c.literal or c.family),
                fold_sort_text(format_initials(c.given)) if not c.is_organisation else "",
            )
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


def _ordered_apa_probe_ids(
    cited_ids: Sequence[str],
    clusters: Sequence[CitationCluster],
    card_map: Mapping[str, SourceCard],
) -> list[str]:
    if not clusters:
        return sorted(cited_ids, key=lambda sid: _apa_probe_sort_key(card_map[sid]))
    seen: set[str] = set()
    ordered: list[str] = []
    for cl in sorted(clusters, key=lambda c: c.position_index):
        for item in cl.items:
            if item.source_id in card_map and item.source_id not in seen:
                seen.add(item.source_id)
                ordered.append(item.source_id)
    rest = sorted(
        (sid for sid in cited_ids if sid not in seen),
        key=lambda sid: _apa_probe_sort_key(card_map[sid]),
    )
    return ordered + rest


def encode_apa_document_for_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
) -> EncodedWireDocument:
    """Encode Core ``SourceCard``s and ``CitationCluster``s into an APA 7th Lean wire document."""
    card_map, cited_ids = collect_cited_cards(cards, clusters)
    diagnostics: list[CheckIssue] = []
    wire_records = [encode_apa_record_for_lean(card_map[sid], diagnostics) for sid in cited_ids]
    existing_ids: set[str] = {str(r["id"]) for r in wire_records}
    secondary_records: list[dict[str, Any]] = []
    next_sec = [0]

    wire_clusters: list[dict[str, Any]] = []
    cluster_ids: list[tuple[str, CitationCluster]] = []
    used_cids: set[str] = set()
    for idx, cluster in enumerate(sorted(clusters, key=lambda c: c.position_index)):
        base_cid = clean_field_text(cluster.occurrence_id) or f"__cl_{idx}"
        cid = f"{base_cid}__{idx}" if base_cid in used_cids else base_cid
        used_cids.add(cid)
        wire_clusters.append(
            encode_apa_cluster_for_lean(
                cluster,
                cluster_id=cid,
                secondary_records=secondary_records,
                next_secondary_idx=next_sec,
                existing_ids=existing_ids,
                diagnostics=diagnostics,
            )
        )
        cluster_ids.append((cid, cluster))

    probe_map: dict[str, tuple[str, str]] = {}
    probe_ids = [
        sid
        for sid in _ordered_apa_probe_ids(cited_ids, clusters, card_map)
        if not card_map[sid].in_text_only
    ]
    if len(wire_clusters) + 2 * len(probe_ids) <= WIRE_MAX_ELEMENTS:
        for sid in probe_ids:
            p_id, n_id = f"__probe_p_{sid}", f"__probe_n_{sid}"
            if p_id in used_cids or n_id in used_cids:
                continue
            used_cids.update((p_id, n_id))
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
        "style": "apa7",
        "records": wire_records,
        "clusters": wire_clusters,
    }
    validate_wire_bounds(document)
    return EncodedWireDocument(
        document=document,
        diagnostics=tuple(diagnostics),
        cited_ids=tuple(cited_ids),
        cluster_ids=tuple(cluster_ids),
        probe_cluster_map=probe_map,
        secondary_counter=next_sec[0],
    )
