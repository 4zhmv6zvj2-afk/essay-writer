"""Strict JSON wire encoder from Camp Cite models to the APA 7th Lean 4 kernel contract."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from camp_cite.coerce import contributors_from_raw
from camp_cite.model import CheckIssue, CitationCluster, SecondaryRef, SourceCard
from camp_cite.styles._lean_wire_common import (
    EncodedWireDocument,
    clean_field_text,
    encode_wire_cluster,
    encode_wire_document,
    maybe_warn_secondary_bce_date,
    probe_sort_key,
    promote_bare_family_mononym,
    safe_secondary_date,
)
from camp_cite.styles.apa7._author_text import format_initials
from camp_cite.styles.apa7._lean_fields import (
    encode_apa_contributor,
    encode_apa_date_status,
    encode_apa_locator,
)
from camp_cite.styles.apa7._lean_records import encode_apa_record_for_lean
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = ["encode_apa_cluster_for_lean", "encode_apa_document_for_lean"]


def _build_apa_secondary_record(
    sec_id: str,
    secondary: SecondaryRef,
    diagnostics: list[CheckIssue] | None = None,
    *,
    host_source_id: str = "",
) -> dict[str, Any]:
    raw_author = clean_field_text(secondary.author)
    contribs, has_et_al = contributors_from_raw(None, raw_author, is_org=False, role="author")
    creators = [
        enc
        for contrib in contribs
        if (enc := encode_apa_contributor(promote_bare_family_mononym(contrib))) is not None
    ]
    parsed_date = safe_secondary_date(secondary.year)
    encoded_date = encode_apa_date_status(SourceCard(source_id=sec_id, published_date=parsed_date))
    maybe_warn_secondary_bce_date(
        diagnostics,
        encoded_date,
        parsed_date,
        secondary.year,
        host_source_id,
    )
    title_tokens = tokenize_title_for_lean(secondary.title) if secondary.title.strip() else []
    rec: dict[str, Any] = {
        "id": sec_id,
        "section": "10.2",
        "date": encoded_date,
        "title": title_tokens,
        "secondaryOnly": True,
    }
    if creators:
        rec["creators"] = creators
    if has_et_al:
        rec["hasEtAl"] = True
    return rec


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
    return encode_wire_cluster(
        cluster,
        cluster_id=cluster_id,
        secondary_records=secondary_records,
        next_secondary_idx=next_secondary_idx,
        existing_ids=existing_ids,
        build_secondary_record=_build_apa_secondary_record,
        encode_locator=encode_apa_locator,
        diagnostics=diagnostics,
    )


def _apa_probe_sort_key(card: SourceCard) -> tuple[Any, ...]:
    return probe_sort_key(card, initials_fn=format_initials)


def encode_apa_document_for_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
) -> EncodedWireDocument:
    """Encode Core ``SourceCard``s and ``CitationCluster``s into an APA 7th Lean wire document."""
    return encode_wire_document(
        cards,
        clusters,
        encode_record=encode_apa_record_for_lean,
        encode_cluster=encode_apa_cluster_for_lean,
        probe_sort_key_fn=_apa_probe_sort_key,
        style_wire_id="apa7",
        skip_in_text_only_probes=True,
    )
