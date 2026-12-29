"""Lean 4 execution bridge for ``HarvardCtrPlugin``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite.coerce import mapping_to_source_card
from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    RenderedCitation,
    SourceCard,
)
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form
from camp_cite.styles.harvard_ctr._author_text import clean_text
from camp_cite.styles.harvard_ctr._common import StyledLine
from camp_cite.styles.harvard_ctr._lean_decode import (
    LeanOnDemandCache,
    cluster_signature,
    decode_lean_plan,
    decode_rendered_citation,
    lean_diagnostics_to_missing_fields,
    lookup_lean_cluster,
    render_lean_bibliography,
)
from camp_cite.styles.harvard_ctr._lean_locator import (
    LeanKernelUnavailableError,
    run_camp_cite_cli_json,
)
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text
from camp_cite.styles.harvard_ctr._lean_wire import (
    LeanWireBoundsError,
    encode_cluster_for_lean,
    encode_document_for_lean,
    validate_wire_bounds,
)

__all__ = [
    "MAX_ONDEMAND_CLI_CALLS",
    "check_missing_fields_lean",
    "format_reference_lean",
    "plan_document_lean",
    "render_cluster_lean",
]

MAX_ONDEMAND_CLI_CALLS: Final[int] = 64


def plan_document_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
    force_accessed_with_doi: bool = False,
    style_id: str = "harvard_ctr",
) -> DocumentCitationPlan:
    """Encode, invoke ``camp-cite-cli`` once, and decode a ``DocumentCitationPlan``."""
    card_map, _cited_ids = collect_cited_cards(cards, clusters)
    encoded = encode_document_for_lean(
        cards,
        clusters,
        list_all_authors_in_refs=list_all_authors_in_refs,
        strict_accessed_date=strict_accessed_date,
        force_accessed_with_doi=force_accessed_with_doi,
    )
    reply = run_camp_cite_cli_json(encoded.document)
    return decode_lean_plan(reply, encoded, card_map, style_id=style_id)


def _disambiguation_anchor_clusters(
    plan: DocumentCitationPlan,
    base_clusters: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if not plan.year_suffixes:
        return []
    seen_in_base = {
        str(item["recordId"])
        for cl in base_clusters
        if isinstance(cl, Mapping)
        for item in cl.get("items", ())
        if isinstance(item, Mapping) and isinstance(item.get("recordId"), str)
    }
    anchors: list[dict[str, Any]] = []
    for sid in plan.bibliography_order:
        if sid in plan.year_suffixes:
            clean_sid = clean_field_text(sid)
            if clean_sid not in seen_in_base:
                anchors.append(
                    {
                        "id": f"__anchor_{clean_sid}",
                        "mode": "parenthetical",
                        "items": [{"recordId": clean_sid}],
                    }
                )
    return anchors


def render_cluster_lean(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
) -> RenderedCitation:
    """Render one cluster via O(1) plan cache, falling back to one bounded CLI call if unseen."""
    validate_citation_form(cluster.form)
    if not cluster.items:
        return RenderedCitation(inline_runs=())
    for item in cluster.items:
        if item.source_id not in plan.cards:
            raise ValueError(f"{clean_field_text(item.source_id)} is not in the list.")

    cached = lookup_lean_cluster(cluster, plan)
    if cached is not None:
        return cached

    base_doc = plan.extra.get("_lean_wire_doc")
    if not isinstance(base_doc, Mapping):
        raise LeanKernelUnavailableError(
            "Cannot render cluster with Lean backend from a non-Lean DocumentCitationPlan.",
            code="invalid_plan",
        )
    ondemand_cache = plan.extra.get("_lean_ondemand_cache")
    if isinstance(ondemand_cache, LeanOnDemandCache):
        if not ondemand_cache.try_reserve_call(MAX_ONDEMAND_CLI_CALLS):
            raise LeanWireBoundsError(
                f"Per-plan on-demand camp-cite-cli call limit ({MAX_ONDEMAND_CLI_CALLS}) exceeded.",
                code="ONDEMAND_LIMIT_EXCEEDED",
            )
    records = list(base_doc.get("records", ()))
    raw_base_clusters = plan.extra.get("_lean_base_clusters")
    base_clusters = (
        list(raw_base_clusters)
        if isinstance(raw_base_clusters, Sequence)
        else list(base_doc.get("clusters", ()))
    )
    existing_ids = {
        str(rec["id"])
        for rec in records
        if isinstance(rec, Mapping) and isinstance(rec.get("id"), str)
    }
    sec_counter = int(plan.extra.get("_lean_secondary_counter", 0))
    next_sec = [sec_counter]
    extra_sec: list[dict[str, Any]] = []
    custom_id = "__ondemand_cluster"
    wire_cluster = encode_cluster_for_lean(
        cluster,
        cluster_id=custom_id,
        secondary_records=extra_sec,
        next_secondary_idx=next_sec,
        existing_ids=existing_ids,
    )
    anchor_clusters = _disambiguation_anchor_clusters(plan, base_clusters)
    request: dict[str, Any] = {
        "schemaVersion": 1,
        "records": records + extra_sec,
        "clusters": base_clusters + anchor_clusters + [wire_cluster],
        "listAllAuthorsInRefs": bool(base_doc.get("listAllAuthorsInRefs", True)),
        "strictAccessedDate": bool(base_doc.get("strictAccessedDate", False)),
        "forceAccessedWithDoi": bool(base_doc.get("forceAccessedWithDoi", False)),
    }
    validate_wire_bounds(request)
    reply = run_camp_cite_cli_json(request)
    raw_clusters = reply.get("renderedClusters")
    if isinstance(raw_clusters, Sequence) and not isinstance(raw_clusters, (str, bytes)):
        for entry in raw_clusters:
            if isinstance(entry, Mapping) and entry.get("id") == custom_id:
                rendered = decode_rendered_citation(entry)
                if isinstance(ondemand_cache, LeanOnDemandCache):
                    ondemand_cache.put(cluster_signature(cluster), rendered)
                return rendered
    raise LeanKernelUnavailableError(
        "camp-cite-cli did not return the requested rendered cluster.",
        code="execution_failed",
    )


def format_reference_lean(
    source: Mapping[str, Any],
    *,
    missing_year: str | None = None,
    strict: bool = False,
) -> StyledLine | None:
    """Format one source mapping via ``camp-cite-cli`` into a ``StyledLine``."""
    if missing_year not in (None, "no date"):
        raise ValueError(
            f"Custom missing_year ({missing_year!r}) is unsupported; "
            "Lean CTR 13th always uses 'no date'."
        )
    raw_id = (
        clean_text(source.get("source_id"))
        or clean_text(source.get("id"))
        or clean_text(source.get("short_id"))
        or "ref"
    )
    card = mapping_to_source_card(source, source_id=raw_id)
    plan = plan_document_lean((card,), ())
    entries = render_lean_bibliography(plan)
    if entries:
        return StyledLine(text=entries[0].text, runs=entries[0].runs)
    if not strict:
        return None
    raw_diags = plan.extra.get("lean_diagnostics", ())
    codes = ", ".join(d.code for d in raw_diags if isinstance(d, CheckIssue) and d.code)
    detail = f" ({codes})" if codes else ""
    raise ValueError(
        f"Lean camp-cite-cli did not render reference {raw_id!r} "
        f"(verdict={plan.extra.get('lean_verdict')!r}{detail})."
    )


def check_missing_fields_lean(
    card: SourceCard,
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
    force_accessed_with_doi: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Run Lean kernel diagnostics for one card and return ``(missing_fields, notes)``."""
    plan = plan_document_lean(
        (card,),
        (),
        list_all_authors_in_refs=list_all_authors_in_refs,
        strict_accessed_date=strict_accessed_date,
        force_accessed_with_doi=force_accessed_with_doi,
    )
    raw_diags = plan.extra.get("lean_diagnostics", ())
    diags: tuple[CheckIssue, ...] = tuple(raw_diags) if isinstance(raw_diags, Sequence) else ()
    return lean_diagnostics_to_missing_fields(
        card,
        diags,
        was_bare_offline=was_bare_offline,
        ignore_explicit_no_date=ignore_explicit_no_date,
    )
