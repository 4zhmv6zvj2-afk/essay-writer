"""Thin MCP transport adapter for the ``essay_research`` tool.

All Phase 2 business logic (relevance context assembly, verified evidence
persistence, unused-evidence pruning, claim-graph auditing, and citation
snowballing) lives in ``essay_writer.engine.research_ops`` behind the single
typed ``ResearchProviders`` port.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from mcp import types

from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.domain.ir import (
    ClaimGraph,
    ClaimNode,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
)
from essay_writer.domain.stylometry import recommended_writing_sheet_points
from essay_writer.engine.add_pdf import add_verified_pdf_source
from essay_writer.engine.fsm import WorkflowGateError, compute_phase
from essay_writer.engine.research_ops import (
    ResearchProviders,
    audit_claim_graph,
    build_relevance_context,
    check_sequence_pdfs,
    default_research_providers,
    open_sequence_source,
    prune_unused_evidence,
    resolve_search_parameters,
    run_snowball_for_sequence,
    save_verified_evidence,
)
from essay_writer.engine.ui_sources import build_sources_entrypoint_summary
from essay_writer.mcp.common import (
    coerce_bool,
    default_next_step_for_code,
    legacy_next_step,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    run_two_step_action,
    sanitize_preview_line,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import stage_pending_action
from essay_writer.mcp.elicitation import (
    build_confirmation_prompt,
    supports_elicitation,
)
from essay_writer.mcp.popup_copy import approve_plan_popup_body
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import ArchivedSequenceError
from essay_writer.workspace.paths import module_code
from essay_writer.workspace.ui_language import load_ui_language


def _normalize_evidence_record_dict(item: Mapping[str, Any]) -> dict[str, Any]:
    rec = dict(item)
    if "year" in rec:
        raw_year = rec["year"]
        if isinstance(raw_year, bool):
            raise ValueError(
                "Evidence record 'year' cannot be a boolean; provide a 4-digit year such as '2023'."
            )
        if isinstance(raw_year, int):
            if not (1000 <= raw_year <= 2100):
                raise ValueError(
                    f"Evidence record 'year' must be a valid 4-digit publication year (1000-2100), got {raw_year}."
                )
            rec["year"] = str(raw_year)
    if "key_findings" not in rec and "findings" in rec:
        rec["key_findings"] = rec["findings"]
    for loc_key in ("summary_localized", "translated_title"):
        if loc_key in rec and rec[loc_key] is None:
            rec[loc_key] = ""
    return rec


def _build_evidence_from_args(args: Mapping[str, Any]) -> EvidenceCatalog:
    raw_ev = args.get("evidence")
    if isinstance(raw_ev, Mapping):
        normalized_ev = dict(raw_ev)
        raw_nested_records = normalized_ev.get("records")
        if isinstance(raw_nested_records, Sequence) and not isinstance(
            raw_nested_records, (str, bytes)
        ):
            normalized_ev["records"] = [
                _normalize_evidence_record_dict(item) if isinstance(item, Mapping) else item
                for item in raw_nested_records
            ]
        return EvidenceCatalog.from_dict(normalized_ev)
    raw_records = args.get("records")
    if not isinstance(raw_records, Sequence) or isinstance(raw_records, (str, bytes)):
        raise ValueError("Please provide a list of verified source records.")
    records = tuple(
        EvidenceRecord.from_dict(_normalize_evidence_record_dict(item))
        for item in raw_records
        if isinstance(item, Mapping)
    )
    if not records:
        raise ValueError("At least one verified source record is required.")
    return EvidenceCatalog(records=records)


def _build_claim_graph_from_args(args: Mapping[str, Any]) -> ClaimGraph:
    raw_graph = args.get("claim_graph")
    if isinstance(raw_graph, Mapping):
        return ClaimGraph.from_dict(raw_graph)
    thesis = require_str(args, "thesis_or_purpose", "the essay thesis or main purpose")
    raw_nodes = args.get("nodes")
    if not isinstance(raw_nodes, Sequence) or isinstance(raw_nodes, (str, bytes)):
        raise ValueError("Please provide section claim nodes for the argument plan.")
    nodes: list[ClaimNode] = []
    for item in raw_nodes:
        if not isinstance(item, Mapping):
            continue
        if "evidence_refs" in item and isinstance(item["evidence_refs"], Sequence):
            refs = tuple(
                EvidenceSpanRef.from_dict(r) if isinstance(r, Mapping) else EvidenceSpanRef(str(r))
                for r in item["evidence_refs"]
            )
            nodes.append(
                ClaimNode(
                    claim_id=str(item["claim_id"]),
                    section_id=str(item["section_id"]),
                    claim_text=str(item["claim_text"]),
                    rhetorical_move=item["rhetorical_move"],
                    evidence_refs=refs,
                    student_note=(
                        str(item["student_note"])
                        if isinstance(item.get("student_note"), str)
                        else None
                    ),
                    claim_text_localized=(
                        str(item["claim_text_localized"])
                        if isinstance(item.get("claim_text_localized"), str)
                        else ""
                    ),
                    heading_localized=(
                        str(item["heading_localized"])
                        if isinstance(item.get("heading_localized"), str)
                        else ""
                    ),
                )
            )
        else:
            nodes.append(ClaimNode.from_dict(item))
    if not nodes:
        raise ValueError("The argument plan needs at least one section claim.")
    return ClaimGraph(thesis_or_purpose=thesis, nodes=tuple(nodes))


def _optional_positive_int(args: Mapping[str, Any], key: str) -> int | None:
    if key not in args or args.get(key) is None:
        return None
    val = args.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise ValueError(f"{key} must be a positive integer.")
    return val


def _optional_non_negative_int(
    args: Mapping[str, Any],
    key: str,
    *,
    default: int,
    maximum: int,
) -> int:
    if key not in args or args.get(key) is None:
        return default
    val = args.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val < 0:
        raise ValueError(f"{key} must be a non-negative integer.")
    return min(val, maximum)


def _default_contract_question(seq_id: str, args: Mapping[str, Any]) -> str | None:
    ro_store = store_for(seq_id, args, read_only=True)
    contract = ro_store.load_contract() if ro_store.exists() else None
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return None


@dataclass(frozen=True, slots=True)
class _ResearchContext:
    action: str
    seq_id: str
    args: Mapping[str, Any]
    client_capabilities: Mapping[str, Any] | None
    providers: ResearchProviders


_ARCHIVED_GUARDED_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "search",
        "download_remaining",
        "summarize",
        "critical_review",
        "save_evidence",
        "add_pdf",
        "prune_evidence",
        "save_claim_graph",
        "approve_plan",
    }
)


def _action_search(ctx: _ResearchContext) -> types.CallToolResult:
    query = require_str(ctx.args, "query", "a search query")
    smaller = ctx.args.get("smallerQuestions")
    smaller_arg = smaller if isinstance(smaller, list) else None
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    params = resolve_search_parameters(
        ro_store,
        query=query,
        question=optional_str(ctx.args, "question"),
        sub_questions=smaller_arg,
        target_words=_optional_positive_int(ctx.args, "target_words"),
        gather_floor=_optional_positive_int(ctx.args, "gather_floor"),
    )
    backfill_abstracts = coerce_bool(ctx.args.get("backfill_abstracts"), default=True)
    res = run_two_step_action(
        lambda step, fp: ctx.providers.essay_dig(
            essay_id=ctx.seq_id,
            query=query,
            step=step,
            previewFingerprint=fp,
            smallerQuestions=smaller_arg,
            question=params.question,
            target_words=params.target_words,
            gather_floor=params.gather_floor,
            relevance_context=params.relevance_context,
            backfill_abstracts=backfill_abstracts,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    data: dict[str, Any] = {"result": res}
    if "candidate_summary" in res:
        data["candidate_summary"] = res["candidate_summary"]
        data["untrusted"] = True
        data["untrusted_notice"] = UNTRUSTED_FENCE
    if "uncovered_terms" in res:
        data["uncovered_terms"] = res["uncovered_terms"]
    if isinstance(res.get("decision_fallback"), Mapping):
        data["decision_fallback"] = dict(res["decision_fallback"])
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(
            res, f"Ran source search for {ctx.seq_id}.", "Could not run the source search."
        ),
        next_step=legacy_next_step(
            res, "Check your search query and internet connection, then try searching again."
        ),
        essay_id=ctx.seq_id,
        data=data,
    )


def _action_download_remaining(ctx: _ResearchContext) -> types.CallToolResult:
    raw_candidates = ctx.args.get("candidate_papers")
    extra_candidates = (
        [item for item in raw_candidates if isinstance(item, Mapping)]
        if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
        else None
    )
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    relevance_context = build_relevance_context(
        ro_store,
        include_section_claims=True,
        fallback_to_claim_graph=True,
        include_max_downloads=True,
    )
    res = run_two_step_action(
        lambda step, _fp: ctx.providers.essay_download_leftovers(
            essay_id=ctx.seq_id,
            step=step,
            extra_candidates=extra_candidates,
            relevance_context=relevance_context,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(
            res,
            "Checked remaining papers to download.",
            "Could not download remaining papers.",
        ),
        next_step=legacy_next_step(
            res, "Run check_pdfs to see which papers still need library PDFs."
        ),
        essay_id=ctx.seq_id,
        data={"result": res},
    )


def _action_summarize(ctx: _ResearchContext) -> types.CallToolResult:
    topic = optional_str(ctx.args, "topic") or _default_contract_question(ctx.seq_id, ctx.args)
    sources_arg = ctx.args.get("sources") if isinstance(ctx.args.get("sources"), list) else None
    claims_arg = ctx.args.get("claims") if isinstance(ctx.args.get("claims"), list) else None
    res = run_two_step_action(
        lambda step, fp: ctx.providers.essay_research_summary(
            essay_id=ctx.seq_id,
            topic=topic,
            step=step,
            sources=sources_arg,
            claims=claims_arg,
            previewFingerprint=fp,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(res, "Saved your source summary.", "Could not summarise sources."),
        next_step=legacy_next_step(
            res, "Make sure verified sources are saved first, then try summarising again."
        ),
        essay_id=ctx.seq_id,
        data={"result": res},
    )


def _action_critical_review(ctx: _ResearchContext) -> types.CallToolResult:
    topic = optional_str(ctx.args, "topic") or _default_contract_question(ctx.seq_id, ctx.args)
    sources_arg = ctx.args.get("sources") if isinstance(ctx.args.get("sources"), list) else None
    claims_arg = ctx.args.get("claims") if isinstance(ctx.args.get("claims"), list) else None
    reviews_arg = ctx.args.get("reviews") if isinstance(ctx.args.get("reviews"), list) else None
    res = run_two_step_action(
        lambda step, fp: ctx.providers.essay_research_full(
            essay_id=ctx.seq_id,
            topic=topic,
            step=step,
            sources=sources_arg,
            claims=claims_arg,
            reviews=reviews_arg,
            previewFingerprint=fp,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(
            res, "Saved your critical review notes.", "Could not build critical reviews."
        ),
        next_step=legacy_next_step(
            res, "Check your opened sources and try building the critical review again."
        ),
        essay_id=ctx.seq_id,
        data={"result": res},
    )


def _action_check_pdfs(ctx: _ResearchContext) -> types.CallToolResult:
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    raw_candidates = ctx.args.get("candidate_papers") or ()
    candidates = (
        [item for item in raw_candidates if isinstance(item, Mapping)]
        if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
        else []
    )
    checked = check_sequence_pdfs(ro_store, candidate_papers=candidates)
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=str(checked.status["summary"]),
        essay_id=ctx.seq_id,
        phase=checked.phase,
        data=checked.status,
    )


def _action_open_source(ctx: _ResearchContext) -> types.CallToolResult:
    locator = require_str(
        ctx.args, "locator", "a downloaded file path, saved source ID (e.g. S1), or DOI"
    )
    raw_offset = ctx.args.get("offset", 0)
    if isinstance(raw_offset, bool) or not isinstance(raw_offset, int) or raw_offset < 0:
        raise ValueError("offset must be a non-negative integer.")
    raw_max_chars = ctx.args.get("max_chars", 12000)
    if isinstance(raw_max_chars, bool) or not isinstance(raw_max_chars, int) or raw_max_chars <= 0:
        raise ValueError("max_chars must be a positive integer.")
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    opened_res = open_sequence_source(
        ro_store,
        locator,
        offset=raw_offset,
        max_chars=raw_max_chars,
    )
    opened = opened_res.data
    pages = opened["printed_pages"]
    page_info = (
        f" ({len(pages)} printed page(s): {', '.join(pages[:6])}"
        + ("..." if len(pages) > 6 else "")
        + ")"
        if pages
        else ""
    )
    trunc_note = (
        " (showing a slice; pass a higher offset to read further)" if opened["truncated"] else ""
    )
    summary = (
        f"Opened {opened['locator']}{page_info} — {opened['total_chars']} character(s) "
        f"of readable text{trunc_note}."
    )
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=opened_res.phase,
        data=opened,
    )


def _action_snowball(ctx: _ResearchContext) -> types.CallToolResult:
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    max_prior = _optional_non_negative_int(ctx.args, "max_prior", default=8, maximum=20)
    max_later = _optional_non_negative_int(ctx.args, "max_later", default=8, maximum=20)
    raw_seed_dois = ctx.args.get("seed_dois")
    seed_dois_arg = (
        raw_seed_dois
        if isinstance(raw_seed_dois, Sequence) and not isinstance(raw_seed_dois, (str, bytes))
        else None
    )
    raw_source_ids = ctx.args.get("source_ids")
    source_ids_arg = (
        raw_source_ids
        if isinstance(raw_source_ids, Sequence) and not isinstance(raw_source_ids, (str, bytes))
        else None
    )
    sb = run_snowball_for_sequence(
        ro_store,
        seed_dois=seed_dois_arg,
        source_ids=source_ids_arg,
        max_prior=max_prior,
        max_later=max_later,
        providers=ctx.providers,
    )
    if sb.idle:
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=True,
            summary=(
                "No valid DOIs were available to snowball from yet. "
                "Pass one to three seed DOIs directly, or save verified sources with DOIs first."
            ),
            next_step=(
                "Pass seed_dois (for example, ['10.1000/example']) or save verified sources "
                "that include DOIs, then run snowball again."
            ),
            essay_id=ctx.seq_id,
            phase=sb.phase,
            data=sb.data,
        )

    prior_count = len(sb.data.get("prior_classics") or [])
    later_count = len(sb.data.get("later_responses") or [])
    mode = str(sb.data.get("mode") or "live")
    if mode in {"fixture", "off"}:
        summary = (
            "Citation snowballing is offline in fixture/off mode "
            "(0 earlier classics, 0 newer responses)."
        )
    elif sb.seed_titles:
        total_seeds = len(sb.seed_dois) + len(sb.seed_titles)
        summary = (
            f"Citation snowballing from {total_seeds} seed source(s) found "
            f"{prior_count} earlier classic(s) and {later_count} newer response(s)."
        )
    else:
        summary = (
            f"Citation snowballing from {len(sb.seed_dois)} seed DOI(s) found "
            f"{prior_count} earlier classic(s) and {later_count} newer response(s)."
        )
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=sb.phase,
        data=sb.data,
    )


def _action_save_evidence(ctx: _ResearchContext) -> types.CallToolResult:
    catalog = _build_evidence_from_args(ctx.args)
    store = store_for(ctx.seq_id, ctx.args)
    saved = save_verified_evidence(store, catalog, providers=ctx.providers)
    summary = f"Saved {len(saved.catalog.records)} verified source(s) for {ctx.seq_id}."
    if saved.registry_retracted_ids:
        flagged = ", ".join(saved.registry_retracted_ids)
        summary += (
            f" Warning: {flagged} flagged as retracted in public registries and cannot be cited."
        )
    data: dict[str, Any] = {
        "source_count": len(saved.catalog.records),
        "catalog_sha256": saved.catalog_sha256,
        "evidence": saved.catalog.to_dict(),
        "study_quality_by_id": saved.study_quality_by_id,
        "provenance_badges_by_id": saved.provenance_badges_by_id,
    }
    if saved.source_relevance_by_id is not None:
        data["source_relevance_by_id"] = saved.source_relevance_by_id
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=saved.phase,
        data=data,
    )


def _action_add_pdf(ctx: _ResearchContext) -> types.CallToolResult:
    raw_author = ctx.args.get("author")
    if raw_author is not None and not isinstance(raw_author, (str, list, tuple)):
        raise ValueError("author must be a string or list of author strings.")
    raw_year = ctx.args.get("year")
    if raw_year is not None and (
        isinstance(raw_year, bool) or not isinstance(raw_year, (str, int))
    ):
        raise ValueError("year must be a 4-digit year string or integer.")
    store = store_for(ctx.seq_id, ctx.args)
    try:
        added = add_verified_pdf_source(
            store,
            source_path=optional_str(ctx.args, "source_path"),
            locator=optional_str(ctx.args, "locator"),
            author=raw_author,
            year=raw_year,
            title=optional_str(ctx.args, "title"),
            doi=optional_str(ctx.args, "doi"),
            source_type=optional_str(ctx.args, "source_type"),
            publisher=optional_str(ctx.args, "publisher"),
            container_title=optional_str(ctx.args, "container_title"),
            providers=ctx.providers,
        )
    except ArchivedSequenceError as exc:
        code = exc.code or "version-archived-readonly"
        if code == "module-archived":
            try:
                mod = module_code(ctx.seq_id)
                next_step = f"Unarchive {mod} first, or reopen it to start a new version."
            except ValueError:
                next_step = default_next_step_for_code(code)
        else:
            next_step = default_next_step_for_code(code)
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=False,
            error_code=code,
            summary=str(exc),
            next_step=next_step,
            essay_id=ctx.seq_id,
        )

    if added.duplicate:
        summary = (
            f"Source @{added.source_id} ({added.locator}) is already saved for {ctx.seq_id}; "
            "no duplicate was added."
        )
    else:
        summary = f"Added and verified @{added.source_id} ({added.locator}) for {ctx.seq_id}."
    if added.retracted:
        summary += " Warning: this source is flagged as retracted in public registries and cannot be cited."
    if added.needs_metadata:
        summary += (
            " Author or publication year could not be confirmed automatically; "
            "please verify the bibliographic details."
        )
    if added.seal_invalidated:
        summary += (
            " Your previous review sign-off was cleared so the updated source list "
            "can be checked before export."
        )
    payload_data = added.to_dict()
    payload_data["untrusted"] = True
    payload_data["untrusted_notice"] = UNTRUSTED_FENCE
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=added.phase,
        data=payload_data,
    )


def _action_prune_evidence(ctx: _ResearchContext) -> types.CallToolResult:
    store = store_for(ctx.seq_id, ctx.args)
    pruned = prune_unused_evidence(store, ctx.args.get("drop_source_ids"))
    if not pruned.ok:
        if pruned.error_code == "evidence-source-in-use":
            diagnostics_incident.note(
                "evidence-source-in-use",
                severity="info",
                disposition="refuse",
                tool="essay_research",
                step="prune-evidence",
            )
            return make_result(
                tool="essay_research",
                action=ctx.action,
                ok=False,
                error_code="evidence-source-in-use",
                summary=pruned.summary,
                next_step=default_next_step_for_code("evidence-source-in-use"),
                essay_id=ctx.seq_id,
                phase=pruned.phase,
                data={"in_use_source_ids": list(pruned.in_use_source_ids)},
            )
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=False,
            error_code=pruned.error_code,
            summary=pruned.summary,
            next_step=pruned.next_step,
            essay_id=ctx.seq_id,
            phase=pruned.phase,
        )

    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=pruned.summary,
        essay_id=ctx.seq_id,
        phase=pruned.phase,
        data={
            "dropped_source_ids": list(pruned.dropped_source_ids),
            "unknown_source_ids": list(pruned.unknown_source_ids),
            "remaining_source_count": pruned.remaining_source_count,
            "remaining_source_ids": list(pruned.remaining_source_ids),
            "catalog_sha256": pruned.catalog_sha256,
            "re_review_required": pruned.re_review_required,
        },
    )


def _action_save_claim_graph(ctx: _ResearchContext) -> types.CallToolResult:
    graph = _build_claim_graph_from_args(ctx.args)
    store = store_for(ctx.seq_id, ctx.args)
    store.save_claim_graph(graph, actor="assistant")
    audit = audit_claim_graph(store, graph)
    all_warnings = audit.all_warnings
    phase = compute_phase(store).value
    if all_warnings:
        summary = (
            f"Saved your argument plan ({len(graph.nodes)} claims), with {len(all_warnings)} "
            "plan tip(s) to check before drafting. "
            "Review the brief and argument plan with the student and approve the plan before drafting."
        )
    else:
        summary = (
            f"Saved your argument plan ({len(graph.nodes)} claims) for {ctx.seq_id}. "
            "Review the brief and argument plan with the student and approve the plan before drafting."
        )
    save_graph_data: dict[str, Any] = {
        "claim_graph": graph.to_dict(),
        "lint_warnings": [w.to_dict() for w in all_warnings],
        "semantic_plan_warnings": [w.to_dict() for w in audit.semantic_plan_warnings],
        "untrusted_source_warnings": list(audit.untrusted_source_warnings),
        "source_disagreements": audit.source_disagreements,
        "plan_approved": False,
    }
    if audit.decision_fallback is not None:
        save_graph_data["decision_fallback"] = dict(audit.decision_fallback)
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=phase,
        data=save_graph_data,
    )


def _action_approve_plan(ctx: _ResearchContext) -> types.CallToolResult:
    store = store_for(ctx.seq_id, ctx.args)
    contract = store.load_contract()
    loaded_graph = store.load_claim_graph()
    if contract is None and loaded_graph is None:
        raise WorkflowGateError(
            "plan-approval-required",
            "Save both your assignment summary and section argument plan before approving the plan.",
            next_step="Save the assignment brief summary and section argument plan first, then approve.",
        )
    if contract is None:
        raise WorkflowGateError(
            "plan-approval-required",
            "Save your assignment summary before approving the plan.",
            next_step="Save the assignment brief summary first, then approve.",
        )
    if loaded_graph is None:
        raise WorkflowGateError(
            "plan-approval-required",
            "Save your section argument plan before approving the plan.",
            next_step="Save the section argument plan first, then approve.",
        )

    audit = audit_claim_graph(store, loaded_graph, contract=contract)
    disagreements = audit.source_disagreements
    plan_evidence_warnings = audit.evidence_warnings
    plan_evidence_warning_dicts = [w.to_dict() for w in plan_evidence_warnings]
    semantic_plan_warning_dicts = [w.to_dict() for w in audit.semantic_plan_warnings]
    untrusted_source_warning_list = list(audit.untrusted_source_warnings)
    stage_preview = (
        coerce_bool(ctx.args.get("stage_preview"), default=False)
        or optional_str(ctx.args, "step") == "preview"
        or supports_elicitation(ctx.client_capabilities)
    )
    if stage_preview:
        current_plan_sha = store.current_plan_sha256()
        lang = load_ui_language()
        safe_question = sanitize_preview_line(contract.question, max_chars=180)
        safe_thesis = sanitize_preview_line(loaded_graph.thesis_or_purpose, max_chars=180)
        disagreement_lines: list[str] = []
        for item in disagreements[:2]:
            line = sanitize_preview_line(str(item.get("summary") or ""), max_chars=140)
            if line:
                disagreement_lines.append(line)
        warning_lines: list[str] = []
        for warning in plan_evidence_warnings[:3]:
            line = sanitize_preview_line(warning.message, max_chars=140)
            if line:
                warning_lines.append(line)
        popup_summary, preview_lines = approve_plan_popup_body(
            lang=lang,
            essay_id=ctx.seq_id,
            question=safe_question,
            min_words=contract.word_band.min_words,
            max_words=contract.word_band.max_words,
            target_words=contract.word_band.target_words,
            thesis_or_purpose=safe_thesis,
            claim_count=len(loaded_graph.nodes),
            disagreement_lines=disagreement_lines,
            warning_lines=warning_lines,
        )
        pending = stage_pending_action(
            store,
            action="approve_plan",
            summary=popup_summary,
            diff_preview="\n".join(preview_lines),
            payload={"kind": "approve_plan", "plan_sha256": current_plan_sha},
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities, ui_language=lang)
        staged_data: dict[str, Any] = {
            "staged": True,
            "tx_id": pending.tx_id,
            "confirmation": prompt,
            "source_disagreements": disagreements,
            "plan_evidence_warnings": plan_evidence_warning_dicts,
            "semantic_plan_warnings": semantic_plan_warning_dicts,
            "untrusted_source_warnings": untrusted_source_warning_list,
        }
        if audit.decision_fallback is not None:
            staged_data["decision_fallback"] = dict(audit.decision_fallback)
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=True,
            summary=(
                f"Brief and argument plan for {ctx.seq_id} are ready for your approval. "
                "Confirm to lock the plan and unlock drafting, or discard to revise first."
            ),
            essay_id=ctx.seq_id,
            phase=compute_phase(store).value,
            data=staged_data,
        )

    plan_sha = store.approve_plan(actor="student")
    phase = compute_phase(store).value
    points = recommended_writing_sheet_points(contract.word_band.target_words)
    approved_data: dict[str, Any] = {
        "staged": False,
        "plan_approved": True,
        "plan_approved_sha256": plan_sha,
        "recommended_sheet_points": points,
        "source_disagreements": disagreements,
        "plan_evidence_warnings": plan_evidence_warning_dicts,
        "semantic_plan_warnings": semantic_plan_warning_dicts,
        "untrusted_source_warnings": untrusted_source_warning_list,
    }
    if audit.decision_fallback is not None:
        approved_data["decision_fallback"] = dict(audit.decision_fallback)
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=(
            f"Approved your brief and section argument plan for {ctx.seq_id}. "
            f"Next, add {points} short writing notes on your Micro Writing Sheet (or explicitly skip it) before drafting."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data=approved_data,
    )


def _action_lint_claim_graph(ctx: _ResearchContext) -> types.CallToolResult:
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    explicit_graph = (
        _build_claim_graph_from_args(ctx.args)
        if ("claim_graph" in ctx.args or "nodes" in ctx.args)
        else None
    )
    audit = audit_claim_graph(ro_store, explicit_graph)
    all_warnings = audit.all_warnings
    disagreements = audit.source_disagreements
    if all_warnings:
        summary = f"Found {len(all_warnings)} plan suggestion(s) to review before drafting."
    else:
        summary = "Your argument plan looks well balanced with no repetitive templates."
    if disagreements:
        summary += f" Highlighted {len(disagreements)} source disagreement point(s) to review before approving the plan."
    lint_data: dict[str, Any] = {
        "lint_warnings": [w.to_dict() for w in all_warnings],
        "semantic_plan_warnings": [w.to_dict() for w in audit.semantic_plan_warnings],
        "untrusted_source_warnings": list(audit.untrusted_source_warnings),
        "source_disagreements": disagreements,
    }
    if audit.decision_fallback is not None:
        lint_data["decision_fallback"] = dict(audit.decision_fallback)
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        data=lint_data,
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_ResearchContext], types.CallToolResult]]] = {
    "search": _action_search,
    "download_remaining": _action_download_remaining,
    "summarize": _action_summarize,
    "critical_review": _action_critical_review,
    "check_pdfs": _action_check_pdfs,
    "open_source": _action_open_source,
    "snowball": _action_snowball,
    "save_evidence": _action_save_evidence,
    "add_pdf": _action_add_pdf,
    "prune_evidence": _action_prune_evidence,
    "save_claim_graph": _action_save_claim_graph,
    "approve_plan": _action_approve_plan,
    "lint_claim_graph": _action_lint_claim_graph,
}


def handle_research(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    providers: ResearchProviders | None = None,
) -> types.CallToolResult:
    """Handle all ``essay_research`` actions."""
    if not args:
        info = build_sources_entrypoint_summary()
        active_id = info["active_essay_id"]
        phase = info["phase"] or None
        source_count = info["source_count"]
        project_count = info["project_count"]
        if active_id is None:
            summary = "Opened Essay Writer. No essay projects found yet."
        else:
            summary = (
                f"Opened Essay Writer for {active_id} "
                f"({source_count} source(s) across {project_count} project(s))."
            )
        return make_result(
            tool="essay_research",
            action="open_sources",
            ok=True,
            summary=summary,
            essay_id=active_id,
            phase=phase,
            data={
                "entrypoint": info["entrypoint"],
                "active_essay_id": active_id,
                "source_count": source_count,
                "project_count": project_count,
            },
        )
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    if action in _ARCHIVED_GUARDED_ACTIONS:
        archived_refused = version_archived_refusal("essay_research", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused

    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_research",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary=(
                "Choose a research action: search, download_remaining, check_pdfs, open_source, "
                "snowball, summarize, critical_review, save_evidence, add_pdf, prune_evidence, "
                "save_claim_graph, approve_plan, or lint_claim_graph."
            ),
            essay_id=seq_id,
        )
    ctx = _ResearchContext(
        action=action,
        seq_id=seq_id,
        args=args,
        client_capabilities=client_capabilities,
        providers=providers or default_research_providers(),
    )
    return handler(ctx)
