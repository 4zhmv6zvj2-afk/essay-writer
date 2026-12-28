"""Lean 4 execution bridge for opt-in ``Apa7Plugin(backend="lean")``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    RenderedCitation,
    SourceCard,
)
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form
from camp_cite.styles.apa7._lean_decode import (
    apa_lean_diagnostics_to_missing_fields,
    decode_apa_lean_plan,
)
from camp_cite.styles.apa7._lean_wire import (
    encode_apa_cluster_for_lean,
    encode_apa_document_for_lean,
)
from camp_cite.styles.harvard_ctr._lean_decode import (
    LeanOnDemandCache,
    cluster_signature,
    decode_rendered_citation,
    lookup_lean_cluster,
)
from camp_cite.styles.harvard_ctr._lean_fields import LeanWireBoundsError, validate_wire_bounds
from camp_cite.styles.harvard_ctr._lean_locator import (
    LeanKernelUnavailableError,
    run_camp_cite_cli_json,
)
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text

__all__ = [
    "MAX_ONDEMAND_CLI_CALLS",
    "check_missing_fields_apa_lean",
    "plan_document_apa_lean",
    "render_cluster_apa_lean",
]

MAX_ONDEMAND_CLI_CALLS: Final[int] = 64


def plan_document_apa_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    style_id: str = "apa7",
) -> DocumentCitationPlan:
    """Encode, invoke ``camp-cite-cli`` with ``style='apa7'``, and decode a plan."""
    card_map, _cited_ids = collect_cited_cards(cards, clusters)
    encoded = encode_apa_document_for_lean(cards, clusters)
    reply = run_camp_cite_cli_json(encoded.document)
    return decode_apa_lean_plan(reply, encoded, card_map, style_id=style_id)


def _apa_disambiguation_anchors(
    plan: DocumentCitationPlan,
    base_clusters: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    if not plan.year_suffixes:
        return []
    seen = {
        str(item["recordId"])
        for cl in base_clusters
        if isinstance(cl, Mapping)
        for item in cl.get("items", ())
        if isinstance(item, Mapping) and isinstance(item.get("recordId"), str)
    }
    return [
        {
            "id": f"__anchor_{clean_field_text(sid)}",
            "mode": "parenthetical",
            "items": [{"recordId": clean_field_text(sid)}],
        }
        for sid in plan.bibliography_order
        if sid in plan.year_suffixes and sid not in seen
    ]


def _reserve_ondemand_context(
    plan: DocumentCitationPlan,
) -> tuple[Mapping[str, Any], LeanOnDemandCache | None]:
    base_doc = plan.extra.get("_lean_wire_doc")
    if not isinstance(base_doc, Mapping):
        raise LeanKernelUnavailableError(
            "Cannot render cluster with Lean backend from a non-Lean DocumentCitationPlan.",
            code="invalid_plan",
        )
    cache = plan.extra.get("_lean_ondemand_cache")
    if isinstance(cache, LeanOnDemandCache):
        if not cache.try_reserve_call(MAX_ONDEMAND_CLI_CALLS):
            raise LeanWireBoundsError(
                f"Per-plan on-demand camp-cite-cli call limit ({MAX_ONDEMAND_CLI_CALLS}) exceeded.",
                code="ONDEMAND_LIMIT_EXCEEDED",
            )
        return base_doc, cache
    return base_doc, None


def render_cluster_apa_lean(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
) -> RenderedCitation:
    """Render one APA cluster from cache or via one bounded on-demand ``style='apa7'`` call."""
    validate_citation_form(cluster.form)
    if not cluster.items:
        return RenderedCitation(inline_runs=())
    missing_id = next(
        (it.source_id for it in cluster.items if it.source_id not in plan.cards), None
    )
    if missing_id is not None:
        raise ValueError(f"{missing_id} is not in the list.")

    cached = lookup_lean_cluster(cluster, plan)
    if cached is not None:
        return cached

    base_doc, ondemand_cache = _reserve_ondemand_context(plan)

    records = list(base_doc.get("records", ()))
    raw_base = plan.extra.get("_lean_base_clusters")
    base_clusters = (
        list(raw_base) if isinstance(raw_base, Sequence) else list(base_doc.get("clusters", ()))
    )
    existing_ids = {
        str(rec["id"])
        for rec in records
        if isinstance(rec, Mapping) and isinstance(rec.get("id"), str)
    }
    next_sec = [int(plan.extra.get("_lean_secondary_counter", 0))]
    extra_sec: list[dict[str, Any]] = []
    custom_id = "__ondemand_cluster"
    wire_cluster = encode_apa_cluster_for_lean(
        cluster,
        cluster_id=custom_id,
        secondary_records=extra_sec,
        next_secondary_idx=next_sec,
        existing_ids=existing_ids,
    )
    request: dict[str, Any] = {
        "schemaVersion": 1,
        "style": "apa7",
        "records": records + extra_sec,
        "clusters": base_clusters
        + _apa_disambiguation_anchors(plan, base_clusters)
        + [wire_cluster],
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
        "camp-cite-cli did not return the requested APA 7th rendered cluster.",
        code="execution_failed",
    )


def check_missing_fields_apa_lean(
    card: SourceCard,
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Run APA 7th Lean kernel diagnostics for one card."""
    plan = plan_document_apa_lean((card,), ())
    raw_diags = plan.extra.get("lean_diagnostics", ())
    diags: tuple[CheckIssue, ...] = tuple(raw_diags) if isinstance(raw_diags, Sequence) else ()
    return apa_lean_diagnostics_to_missing_fields(
        card,
        diags,
        was_bare_offline=was_bare_offline,
        ignore_explicit_no_date=ignore_explicit_no_date,
    )
