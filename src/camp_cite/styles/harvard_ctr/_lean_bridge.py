"""Backend routing, single-call Lean execution, and shadow comparison for HarvardCtrPlugin."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, Literal

from camp_cite.model import (
    CheckIssue,
    CitationCluster,
    DocumentCitationPlan,
    ReferenceEntry,
    RenderedCitation,
    SourceCard,
)
from camp_cite.styles._style_common import collect_cited_cards, validate_citation_form
from camp_cite.styles.harvard_ctr._lean_decode import (
    LeanOnDemandCache,
    cluster_signature,
    decode_lean_plan,
    decode_rendered_citation,
    lean_diagnostics_to_missing_fields,
    lookup_lean_cluster,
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
    "CtrBackend",
    "ENV_CTR_BACKEND",
    "MAX_ONDEMAND_CLI_CALLS",
    "attach_shadow_comparison",
    "check_missing_fields_lean",
    "plan_document_lean",
    "render_cluster_lean",
    "resolve_ctr_backend",
]

CtrBackend = Literal["python", "lean", "shadow"]
ENV_CTR_BACKEND: Final[str] = "CAMP_CITE_CTR_BACKEND"
MAX_ONDEMAND_CLI_CALLS: Final[int] = 64
_VALID_BACKENDS: Final[frozenset[str]] = frozenset({"python", "lean", "shadow"})


def resolve_ctr_backend(
    explicit: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> CtrBackend:
    """Resolve and validate ``python|lean|shadow`` backend, failing closed on unknown values."""
    if explicit is not None:
        raw = explicit.strip().lower()
    else:
        active_env = os.environ if env is None else env
        raw = active_env.get(ENV_CTR_BACKEND, "").strip().lower() or "lean"
    if raw not in _VALID_BACKENDS:
        raise ValueError(
            f"Unknown {ENV_CTR_BACKEND} value {raw!r}; expected 'python', 'lean', or 'shadow'."
        )
    return raw  # type: ignore[return-value]


def plan_document_lean(
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster] = (),
    *,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
    style_id: str = "harvard_ctr",
) -> DocumentCitationPlan:
    """Encode, invoke ``camp-cite-cli`` once, and decode a ``DocumentCitationPlan``."""
    card_map, _cited_ids = collect_cited_cards(cards, clusters)
    encoded = encode_document_for_lean(
        cards,
        clusters,
        list_all_authors_in_refs=list_all_authors_in_refs,
        strict_accessed_date=strict_accessed_date,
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
        if sid in plan.year_suffixes and sid not in seen_in_base:
            clean_sid = clean_field_text(sid)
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
            raise ValueError(f"{item.source_id} is not in the list.")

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


def check_missing_fields_lean(
    card: SourceCard,
    *,
    was_bare_offline: bool = False,
    ignore_explicit_no_date: bool = False,
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Run Lean kernel diagnostics for one card and return ``(missing_fields, notes)``."""
    plan = plan_document_lean(
        (card,),
        (),
        list_all_authors_in_refs=list_all_authors_in_refs,
        strict_accessed_date=strict_accessed_date,
    )
    raw_diags = plan.extra.get("lean_diagnostics", ())
    diags: tuple[CheckIssue, ...] = tuple(raw_diags) if isinstance(raw_diags, Sequence) else ()
    return lean_diagnostics_to_missing_fields(
        card,
        diags,
        was_bare_offline=was_bare_offline,
        ignore_explicit_no_date=ignore_explicit_no_date,
    )


def attach_shadow_comparison(
    py_plan: DocumentCitationPlan,
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster],
    *,
    render_py_bib: Callable[[DocumentCitationPlan], tuple[ReferenceEntry, ...]],
    render_py_cluster: Callable[[CitationCluster, DocumentCitationPlan], RenderedCitation],
    render_lean_bib: Callable[[DocumentCitationPlan], tuple[ReferenceEntry, ...]],
    list_all_authors_in_refs: bool = True,
    strict_accessed_date: bool = False,
) -> DocumentCitationPlan:
    """Run Lean alongside an authoritative Python plan and record comparison summary in ``extra``."""
    try:
        lean_plan = plan_document_lean(
            cards,
            clusters,
            list_all_authors_in_refs=list_all_authors_in_refs,
            strict_accessed_date=strict_accessed_date,
            style_id=py_plan.style_id,
        )
        py_bib = {e.source_id: e.text for e in render_py_bib(py_plan)}
        lean_bib = {e.source_id: e.text for e in render_lean_bib(lean_plan)}
        bib_diffs = [
            {"source_id": sid, "python": py_bib.get(sid, ""), "lean": lean_bib.get(sid, "")}
            for sid in sorted(set(py_bib) | set(lean_bib))
            if py_bib.get(sid, "") != lean_bib.get(sid, "")
        ]
        cluster_diffs = []
        for cl in clusters:
            py_txt = render_py_cluster(cl, py_plan).inline_text
            lean_hit = lookup_lean_cluster(cl, lean_plan)
            lean_txt = lean_hit.inline_text if lean_hit is not None else ""
            if py_txt != lean_txt:
                cluster_diffs.append(
                    {"occurrence_id": cl.occurrence_id, "python": py_txt, "lean": lean_txt}
                )
        raw_diags = lean_plan.extra.get("lean_diagnostics", ())
        diag_codes = [d.code for d in raw_diags if isinstance(d, CheckIssue)]
        summary: dict[str, Any] = {
            "ok": True,
            "verdict": lean_plan.extra.get("lean_verdict", "ready"),
            "bibliography_order_match": py_plan.bibliography_order == lean_plan.bibliography_order,
            "year_suffixes_match": dict(py_plan.year_suffixes) == dict(lean_plan.year_suffixes),
            "bibliography_diffs": bib_diffs,
            "cluster_diffs": cluster_diffs,
            "diagnostic_codes": diag_codes,
        }
    except (LeanKernelUnavailableError, LeanWireBoundsError, ValueError) as exc:
        summary = {
            "ok": False,
            "error_code": getattr(exc, "code", "shadow_error"),
            "error": str(exc),
        }

    merged_extra = dict(py_plan.extra)
    merged_extra["lean_shadow"] = summary
    return DocumentCitationPlan(
        style_id=py_plan.style_id,
        cards=py_plan.cards,
        bibliography_order=py_plan.bibliography_order,
        year_suffixes=py_plan.year_suffixes,
        author_initial_disambiguation=py_plan.author_initial_disambiguation,
        appearance_numbers=py_plan.appearance_numbers,
        group_first_mention=py_plan.group_first_mention,
        cluster_note_state=py_plan.cluster_note_state,
        extra=merged_extra,
    )
