"""Shared on-demand Lean cluster rendering helpers across author-date style bridges."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from camp_cite.model import CitationCluster, DocumentCitationPlan, RenderedCitation
from camp_cite.styles._style_common import validate_citation_form
from camp_cite.styles.harvard_ctr._lean_decode import (
    LeanOnDemandCache,
    cluster_signature,
    decode_rendered_citation,
    lookup_lean_cluster,
)
from camp_cite.styles.harvard_ctr._lean_fields import LeanWireBoundsError, validate_wire_bounds
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError
from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text

__all__ = ["MAX_ONDEMAND_CLI_CALLS", "render_style_cluster_lean"]

MAX_ONDEMAND_CLI_CALLS: Final[int] = 64


def _disambiguation_anchors(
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
            "id": f"__anchor_{clean_sid}",
            "mode": "parenthetical",
            "items": [{"recordId": clean_sid}],
        }
        for sid in plan.bibliography_order
        if sid in plan.year_suffixes and (clean_sid := clean_field_text(sid)) not in seen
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


def render_style_cluster_lean(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
    *,
    wire_style: str,
    style_label: str,
    encode_cluster_fn: Callable[..., dict[str, Any]],
    run_cli_fn: Callable[[Mapping[str, Any]], dict[str, Any]],
) -> RenderedCitation:
    """Render one cluster from cache or via one bounded on-demand ``camp-cite-cli`` call."""
    validate_citation_form(cluster.form)
    if not cluster.items:
        return RenderedCitation(inline_runs=())
    missing_id = next(
        (it.source_id for it in cluster.items if it.source_id not in plan.cards), None
    )
    if missing_id is not None:
        raise ValueError(f"{clean_field_text(missing_id)} is not in the list.")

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
    wire_cluster = encode_cluster_fn(
        cluster,
        cluster_id=custom_id,
        secondary_records=extra_sec,
        next_secondary_idx=next_sec,
        existing_ids=existing_ids,
    )
    request: dict[str, Any] = {
        "schemaVersion": 1,
        "style": wire_style,
        "records": records + extra_sec,
        "clusters": base_clusters + _disambiguation_anchors(plan, base_clusters) + [wire_cluster],
    }
    validate_wire_bounds(request)
    reply = run_cli_fn(request)
    raw_clusters = reply.get("renderedClusters")
    if isinstance(raw_clusters, Sequence) and not isinstance(raw_clusters, (str, bytes)):
        for entry in raw_clusters:
            if isinstance(entry, Mapping) and entry.get("id") == custom_id:
                rendered = decode_rendered_citation(entry)
                if isinstance(ondemand_cache, LeanOnDemandCache):
                    ondemand_cache.put(cluster_signature(cluster), rendered)
                return rendered
    raise LeanKernelUnavailableError(
        f"camp-cite-cli did not return the requested {style_label} rendered cluster.",
        code="execution_failed",
    )
