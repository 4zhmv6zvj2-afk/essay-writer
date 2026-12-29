"""Strict JSON wire encoder from Camp Cite models to the Lean CTR 13th kernel contract."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from camp_cite.coerce import contributors_from_raw, parse_partial_date
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    CitationItem,
    Locator,
    SecondaryRef,
    SourceCard,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._field_common import EN_DASH
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form
from camp_cite.styles.harvard_ctr._author_text import given_initials
from camp_cite.styles.harvard_ctr._lean_fields import (
    WIRE_MAX_BYTES,
    WIRE_MAX_DEPTH,
    WIRE_MAX_ELEMENTS,
    WIRE_MAX_STRING_LEN,
    LeanWireBoundsError,
    encode_contributor_for_lean,
    encode_date_status_for_lean,
    encode_page_span,
    encode_page_string_for_lean,
    is_bce_date,
    normalize_url_for_lean,
    validate_wire_bounds,
)
from camp_cite.styles.harvard_ctr._lean_records import encode_record_for_lean
from camp_cite.styles.harvard_ctr._lean_sections import (
    clean_field_text,
    resolve_ctr_section,
    sanitize_clean_text,
)
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = [
    "EncodedWireDocument",
    "LeanWireBoundsError",
    "WIRE_MAX_BYTES",
    "WIRE_MAX_DEPTH",
    "WIRE_MAX_ELEMENTS",
    "WIRE_MAX_STRING_LEN",
    "append_probe_clusters",
    "build_wire_record_id_map",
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
    record_id_map: Mapping[str, str] = field(default_factory=dict)
    sections_by_id: Mapping[str, str] = field(default_factory=dict)


_ACT_SCENE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(\d+)\.(\d+):\s*+(\d+(?:[-\u2013]\d+)?)$"
)
_STATUTE_PREFIXED_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:§{1,2}|ss?\.|arts?\.|cls?\.|schs?\.|(?:articles?|clauses?|schedules?)\s)",
    re.IGNORECASE,
)
_VERBATIM_LOCATOR_LABELS: Final[dict[str, tuple[str, str]]] = {
    "chapter": ("ch.", "chs."),
    "section": ("s.", "ss."),
    "figure": ("fig.", "figs."),
    "table": ("table", "tables"),
    "line": ("line", "lines"),
    "statute_section": ("s.", "ss."),
}


def _encode_paragraph_locator(val: str, end: str) -> dict[str, Any]:
    if val.isascii() and val.isdigit() and (not end or (end.isascii() and end.isdigit())):
        out: dict[str, Any] = {"kind": "para", "start": int(val)}
        if end:
            out["finish"] = int(end)
        return out
    body = f"{val}{EN_DASH}{end}" if end else val
    lbl = "paras." if (end or "," in val) else "para."
    return {"kind": "statute", "pinpoint": f"{lbl} {body}"}


def _encode_other_locator(val: str, raw: str) -> dict[str, Any]:
    target = raw or val
    asl = _ACT_SCENE_LINE_RE.fullmatch(target)
    if asl is not None:
        return {
            "kind": "actSceneLine",
            "act": asl.group(1),
            "scene": asl.group(2),
            "line": asl.group(3),
        }
    return {"kind": "statute", "pinpoint": target}


def _encode_verbatim_locator(kind: str, val: str, end: str, raw: str) -> dict[str, Any]:
    if kind == "statute_section":
        if raw and _STATUTE_PREFIXED_RE.match(raw):
            return {"kind": "statute", "pinpoint": raw}
        if _STATUTE_PREFIXED_RE.match(val):
            return {"kind": "statute", "pinpoint": f"{val}{EN_DASH}{end}" if end else val}
    single_lbl, plural_lbl = _VERBATIM_LOCATOR_LABELS.get(kind, ("", ""))
    body = f"{val}{EN_DASH}{end}" if end else val
    lbl = plural_lbl if (end or "," in val) else single_lbl
    return {"kind": "statute", "pinpoint": f"{lbl} {body}".strip() if lbl else body}


def encode_locator_for_lean(locator: Locator | None) -> dict[str, Any] | None:
    """Encode a Core ``Locator`` (all 11 kinds) into a Lean wire ``Locator`` dict."""
    if locator is None:
        return None
    val = clean_field_text(locator.value)
    end = clean_field_text(locator.end_value or "")
    raw = clean_field_text(locator.raw)
    if not val and not raw:
        return None
    if locator.kind == "page":
        return encode_page_span(val, end) if end else encode_page_string_for_lean(val)
    if locator.kind == "page_range":
        return encode_page_span(val, end) if end else encode_page_string_for_lean(val or raw)
    if locator.kind == "paragraph":
        return _encode_paragraph_locator(val, end)
    if locator.kind == "timestamp":
        return {"kind": "timestamp", "value": f"{val}{EN_DASH}{end}" if end else val}
    if locator.kind == "other":
        return _encode_other_locator(val, raw)
    return _encode_verbatim_locator(locator.kind, val, end, raw)


def _build_secondary_primary_record(
    sec_id: str,
    secondary: SecondaryRef,
    diagnostics: list[CheckIssue] | None = None,
    *,
    host_source_id: str = "",
) -> dict[str, Any]:
    raw_author = clean_field_text(secondary.author)
    contribs, _has_et_al = contributors_from_raw(None, raw_author, is_org=False, role="author")
    creators = [enc for c in contribs if (enc := encode_contributor_for_lean(c)) is not None]
    parsed_date = parse_partial_date(secondary.year, "") if secondary.year.strip() else None
    dummy_card = SourceCard(source_id=sec_id, published_date=parsed_date)
    encoded_date = encode_date_status_for_lean(dummy_card)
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
                source_id=clean_field_text(host_source_id),
            )
        )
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
        "date": encoded_date,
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
    diagnostics: list[CheckIssue] | None = None,
) -> dict[str, Any]:
    """Encode one Core ``CitationCluster`` into a Lean wire cluster, inverting ``SecondaryRef``."""
    mode = validate_citation_form(cluster.form)
    items = [
        _encode_cluster_item(
            item,
            suppress_author=cluster.suppress_author,
            suppress_date=cluster.suppress_date,
            secondary_records=secondary_records,
            next_secondary_idx=next_secondary_idx,
            existing_ids=existing_ids,
            diagnostics=diagnostics,
        )
        for item in cluster.items
    ]
    return {"id": cluster_id, "mode": mode, "items": items}


def _encode_cluster_item(
    item: CitationItem,
    *,
    suppress_author: bool,
    suppress_date: bool = False,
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
            _build_secondary_primary_record(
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
    if suppress_date:
        wire_item["suppressDate"] = True
    return wire_item


def _probe_sort_key(
    card: SourceCard,
) -> tuple[tuple[tuple[str, str], ...], int, str, str]:
    creators = card.authors or card.editors
    if creators:
        creator_key = tuple(
            (
                fold_sort_text(c.literal or c.family),
                fold_sort_text(given_initials(c.given)) if not c.is_organisation else "",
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


def _ordered_probe_ids(
    cited_ids: Sequence[str],
    clusters: Sequence[CitationCluster],
    card_map: Mapping[str, SourceCard],
) -> list[str]:
    if not clusters:
        return sorted(cited_ids, key=lambda s: _probe_sort_key(card_map[s]))
    seen_in_clusters: set[str] = set()
    first_cited: list[str] = []
    for cl in sorted(clusters, key=lambda c: c.position_index):
        for item in cl.items:
            if item.source_id in card_map and item.source_id not in seen_in_clusters:
                seen_in_clusters.add(item.source_id)
                first_cited.append(item.source_id)
    uncited = sorted(
        (sid for sid in cited_ids if sid not in seen_in_clusters),
        key=lambda s: _probe_sort_key(card_map[s]),
    )
    return first_cited + uncited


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


def encode_document_for_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
    force_accessed_with_doi: bool = False,
) -> EncodedWireDocument:
    """Encode Core ``SourceCard``s and ``CitationCluster``s into a bounded Lean wire document."""
    card_map, cited_ids = collect_cited_cards(cards, clusters)
    record_id_map = build_wire_record_id_map(cited_ids)
    diagnostics: list[CheckIssue] = []
    wire_records = [
        encode_record_for_lean(
            card_map[sid],
            diagnostics,
            force_accessed_with_doi=force_accessed_with_doi,
        )
        for sid in cited_ids
    ]
    sections_by_id = {
        record_id_map.get(str(rec["id"]), str(rec["id"])): str(rec.get("section") or "")
        for rec in wire_records
        if isinstance(rec.get("id"), str) and str(rec["id"]) in record_id_map
    }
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
                diagnostics=diagnostics,
            )
        )
        cluster_ids.append((cid, cluster))

    probe_map: dict[str, tuple[str, str]] = {}
    probe_ids = _ordered_probe_ids(cited_ids, clusters, card_map)
    append_probe_clusters(wire_clusters, probe_ids, used_cluster_ids, probe_map)

    wire_records.extend(secondary_records)
    document: dict[str, Any] = {
        "schemaVersion": 1,
        "records": wire_records,
        "clusters": wire_clusters,
        "listAllAuthorsInRefs": bool(list_all_authors_in_refs),
        "strictAccessedDate": bool(strict_accessed_date),
        "forceAccessedWithDoi": bool(force_accessed_with_doi),
    }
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
