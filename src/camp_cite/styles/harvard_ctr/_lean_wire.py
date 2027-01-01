"""Strict JSON wire encoder from Camp Cite models to the Lean CTR 13th kernel contract."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Final

from camp_cite.coerce import contributors_from_raw, parse_partial_date
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    Locator,
    SecondaryRef,
    SourceCard,
)
from camp_cite.styles._field_common import EN_DASH
from camp_cite.styles._lean_wire_common import (
    WIRE_MAX_BYTES,
    WIRE_MAX_DEPTH,
    WIRE_MAX_ELEMENTS,
    WIRE_MAX_STRING_LEN,
    EncodedWireDocument,
    LeanWireBoundsError,
    append_probe_clusters,
    build_wire_record_id_map,
    clean_field_text,
    encode_wire_cluster,
    encode_wire_document,
    maybe_warn_secondary_bce_date,
    probe_sort_key,
    sanitize_clean_text,
    validate_wire_bounds,
)
from camp_cite.styles.harvard_ctr._author_text import given_initials
from camp_cite.styles.harvard_ctr._lean_fields import (
    encode_contributor_for_lean,
    encode_date_status_for_lean,
    encode_page_span,
    encode_page_string_for_lean,
    normalize_url_for_lean,
)
from camp_cite.styles.harvard_ctr._lean_records import encode_record_for_lean
from camp_cite.styles.harvard_ctr._lean_sections import resolve_ctr_section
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
    maybe_warn_secondary_bce_date(
        diagnostics,
        encoded_date,
        parsed_date,
        secondary.year,
        host_source_id,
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
    return encode_wire_cluster(
        cluster,
        cluster_id=cluster_id,
        secondary_records=secondary_records,
        next_secondary_idx=next_secondary_idx,
        existing_ids=existing_ids,
        build_secondary_record=_build_secondary_primary_record,
        encode_locator=encode_locator_for_lean,
        diagnostics=diagnostics,
    )


def _probe_sort_key(
    card: SourceCard,
) -> tuple[tuple[tuple[str, str], ...], int, str, str]:
    return probe_sort_key(card, initials_fn=given_initials)


def encode_document_for_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
    force_accessed_with_doi: bool = False,
) -> EncodedWireDocument:
    """Encode Core ``SourceCard``s and ``CitationCluster``s into a bounded Lean wire document."""
    return encode_wire_document(
        cards,
        clusters,
        encode_record=lambda card, diags: encode_record_for_lean(
            card,
            diags,
            force_accessed_with_doi=force_accessed_with_doi,
        ),
        encode_cluster=encode_cluster_for_lean,
        probe_sort_key_fn=_probe_sort_key,
        extra_document_fields={
            "listAllAuthorsInRefs": bool(list_all_authors_in_refs),
            "strictAccessedDate": bool(strict_accessed_date),
            "forceAccessedWithDoi": bool(force_accessed_with_doi),
        },
    )
