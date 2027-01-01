"""Strict JSON wire encoder from Camp Cite models to the UNSW Harvard Lean 4 contract."""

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
from camp_cite.styles.harvard_au._lean_fields import (
    encode_harvard_au_contributor,
    encode_harvard_au_date_status,
    encode_harvard_au_locator,
)
from camp_cite.styles.harvard_au._lean_records import encode_harvard_au_record_for_lean
from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

__all__ = ["encode_harvard_au_cluster_for_lean", "encode_harvard_au_document_for_lean"]


def _build_secondary_record(
    sec_id: str,
    secondary: SecondaryRef,
    diagnostics: list[CheckIssue] | None = None,
    *,
    host_source_id: str = "",
) -> dict[str, Any]:
    contribs, has_et_al = contributors_from_raw(
        None, clean_field_text(secondary.author), is_org=False, role="author"
    )
    creators = [
        enc
        for contrib in contribs
        if (enc := encode_harvard_au_contributor(promote_bare_family_mononym(contrib))) is not None
    ]
    parsed_date = safe_secondary_date(secondary.year)
    encoded_date = encode_harvard_au_date_status(
        SourceCard(source_id=sec_id, published_date=parsed_date)
    )
    maybe_warn_secondary_bce_date(
        diagnostics,
        encoded_date,
        parsed_date,
        secondary.year,
        host_source_id,
    )
    rec: dict[str, Any] = {
        "id": sec_id,
        "section": "unsw_book",
        "date": encoded_date,
        "title": tokenize_title_for_lean(secondary.title) if secondary.title.strip() else [],
        "secondaryOnly": True,
    }
    if creators:
        rec["creators"] = creators
    if has_et_al:
        rec["hasEtAl"] = True
    return rec


def encode_harvard_au_cluster_for_lean(
    cluster: CitationCluster,
    *,
    cluster_id: str,
    secondary_records: list[dict[str, Any]],
    next_secondary_idx: list[int],
    existing_ids: set[str],
    diagnostics: list[CheckIssue] | None = None,
) -> dict[str, Any]:
    """Encode one Core ``CitationCluster`` into a UNSW Harvard Lean wire cluster."""
    return encode_wire_cluster(
        cluster,
        cluster_id=cluster_id,
        secondary_records=secondary_records,
        next_secondary_idx=next_secondary_idx,
        existing_ids=existing_ids,
        build_secondary_record=_build_secondary_record,
        encode_locator=encode_harvard_au_locator,
        include_primary_locator=True,
        diagnostics=diagnostics,
    )


def _probe_sort_key(card: SourceCard) -> tuple[Any, ...]:
    return probe_sort_key(card, initials_fn=format_initials)


def encode_harvard_au_document_for_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
) -> EncodedWireDocument:
    """Encode Core ``SourceCard``s and ``CitationCluster``s into a ``harvard_au`` wire request."""
    return encode_wire_document(
        cards,
        clusters,
        encode_record=encode_harvard_au_record_for_lean,
        encode_cluster=encode_harvard_au_cluster_for_lean,
        probe_sort_key_fn=_probe_sort_key,
        style_wire_id="harvard_au",
        skip_in_text_only_probes=True,
    )
