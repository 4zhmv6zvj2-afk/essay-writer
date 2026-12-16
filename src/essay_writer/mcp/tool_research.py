"""Handler and evidence/claim-graph helpers for the ``essay_research`` MCP tool."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from mcp import types

from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.domain.claim_audit import extract_source_disagreements
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    lint_claim_graph,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    audit_claim_graph_evidence,
    normalized_title_key,
    score_candidate_relevance,
    tokenize_academic_terms,
)
from essay_writer.domain.study_quality import assess_study_quality
from essay_writer.domain.stylometry import recommended_writing_sheet_points
from essay_writer.engine.evidence_verify import (
    build_source_provenance_badge,
    check_downloaded_pdfs,
    inspect_downloaded_source,
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import WorkflowGateError, compute_phase
from essay_writer.mcp.common import (
    coerce_bool,
    default_next_step_for_code,
    legacy_next_step,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    run_two_step_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research.download_state import load_download_state
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.min_sources import cap_for_words
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.resolvers import (
    check_two_registry_existence,
    openalex_snowball,
)
from essay_writer.research.search import essay_dig
from essay_writer.research.search_state import load_search_card
from essay_writer.research.sources import canonical_doi, valid_doi
from essay_writer.store.sequence_db import SequenceStore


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
                    rhetorical_move=item["rhetorical_move"],  # type: ignore[arg-type]
                    evidence_refs=refs,
                    student_note=(
                        str(item["student_note"])
                        if isinstance(item.get("student_note"), str)
                        else None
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


def _accepted_extra_kwargs(
    fn: Callable[..., Any],
    candidate_kwargs: Mapping[str, Any],
) -> dict[str, Any]:
    """Filter ``candidate_kwargs`` to only keyword arguments accepted by ``fn``."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if accepts_var_kw:
        return dict(candidate_kwargs)
    return {key: val for key, val in candidate_kwargs.items() if key in params}


def _resolve_snowball_seeds(
    args: Mapping[str, Any],
    evidence: EvidenceCatalog | None,
) -> tuple[list[str], list[dict[str, Any]]]:
    raw_seed_dois = args.get("seed_dois")
    if isinstance(raw_seed_dois, Sequence) and not isinstance(raw_seed_dois, (str, bytes)):
        cleaned_direct: list[str] = []
        seen_direct: set[str] = set()
        for item in raw_seed_dois:
            cleaned = valid_doi(item)
            if not cleaned or cleaned in seen_direct:
                continue
            seen_direct.add(cleaned)
            cleaned_direct.append(cleaned)
            if len(cleaned_direct) >= 3:
                break
        if cleaned_direct or len(raw_seed_dois) > 0:
            return cleaned_direct, []

    if evidence is None or not evidence.records:
        return [], []

    raw_source_ids = args.get("source_ids")
    wanted_ids: set[str] | None = None
    if isinstance(raw_source_ids, Sequence) and not isinstance(raw_source_ids, (str, bytes)):
        normalized_ids = {
            item.strip().lstrip("@").casefold()
            for item in raw_source_ids
            if isinstance(item, str) and item.strip().lstrip("@")
        }
        if normalized_ids:
            wanted_ids = normalized_ids

    matching_records = [
        rec
        for rec in evidence.records
        if wanted_ids is None or rec.source_id.strip().casefold() in wanted_ids
    ]

    resolved_dois: list[str] = []
    seen_dois: set[str] = set()
    for rec in matching_records:
        cleaned = valid_doi(rec.doi)
        if not cleaned or cleaned in seen_dois:
            continue
        seen_dois.add(cleaned)
        resolved_dois.append(cleaned)
        if len(resolved_dois) >= 3:
            break

    resolved_titles: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    remaining_slots = 3 - len(resolved_dois)
    if remaining_slots > 0:
        for rec in matching_records:
            if valid_doi(rec.doi):
                continue
            raw_title = rec.title.strip() if isinstance(rec.title, str) else ""
            title_key = normalized_title_key(raw_title)
            if not raw_title or not title_key or title_key in seen_titles:
                continue
            seen_titles.add(title_key)
            entry: dict[str, Any] = {"title": raw_title}
            year_str = rec.year.strip() if isinstance(rec.year, str) else ""
            if year_str:
                entry["year"] = year_str
            resolved_titles.append(entry)
            if len(resolved_titles) >= remaining_slots:
                break

    return resolved_dois, resolved_titles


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
    essay_dig_fn: Callable[..., Mapping[str, Any]]
    essay_download_leftovers_fn: Callable[..., Mapping[str, Any]]
    essay_research_summary_fn: Callable[..., Mapping[str, Any]]
    essay_research_full_fn: Callable[..., Mapping[str, Any]]
    openalex_snowball_fn: Callable[..., Mapping[str, Any]] | None
    check_two_registry_existence_fn: Callable[..., Mapping[str, Any]] | None


_ARCHIVED_GUARDED_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "search",
        "download_remaining",
        "summarize",
        "critical_review",
        "save_evidence",
        "prune_evidence",
        "save_claim_graph",
        "approve_plan",
    }
)


def _normalized_title_lookup_key(title: object) -> str:
    if not isinstance(title, str) or not title.strip():
        return ""
    tokens = tokenize_academic_terms(title)
    if tokens:
        return " ".join(tokens)
    return " ".join(title.casefold().split())


def _extract_primary_topic_text(raw: object) -> str:
    if isinstance(raw, str):
        return raw.strip()[:120]
    if isinstance(raw, Mapping):
        display = raw.get("display_name")
        if isinstance(display, str):
            return display.strip()[:120]
    return ""


def _build_search_card_metadata_index(
    seq_id: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Best-effort index of cited_by_count, abstract, and primary_topic by DOI and title."""
    by_doi: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    try:
        card = load_search_card(seq_id)
    except Exception:  # noqa: BLE001 - search card enrichment is strictly best-effort
        return by_doi, by_title
    if not isinstance(card, Mapping):
        return by_doi, by_title

    def _merge_entry(target: dict[str, dict[str, Any]], key: str, hit: Mapping[str, Any]) -> None:
        if not key:
            return
        slot = target.setdefault(key, {})
        raw_cited = hit.get("cited_by_count")
        if (
            isinstance(raw_cited, int)
            and not isinstance(raw_cited, bool)
            and raw_cited >= 0
            and "cited_by_count" not in slot
        ):
            slot["cited_by_count"] = raw_cited
        raw_abs = hit.get("abstract") or hit.get("abstract_snippet")
        if isinstance(raw_abs, str) and raw_abs.strip() and not slot.get("abstract"):
            slot["abstract"] = raw_abs.strip()
        topic = _extract_primary_topic_text(hit.get("primary_topic"))
        if topic and not slot.get("primary_topic"):
            slot["primary_topic"] = topic

    for bucket_name in (
        "openalex",
        "crossref",
        "consensus",
        "papers",
        "results",
        "unpaywall",
        "pdf_files",
        "abstract_files",
        "candidate_summary",
    ):
        bucket = card.get(bucket_name)
        items: Sequence[Any] = ()
        if isinstance(bucket, Mapping):
            raw_items = bucket.get("hits") or bucket.get("items") or bucket.get("results") or ()
            if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes)):
                items = raw_items
        elif isinstance(bucket, Sequence) and not isinstance(bucket, (str, bytes)):
            items = bucket
        for hit in items:
            if not isinstance(hit, Mapping):
                continue
            doi_key = canonical_doi(hit.get("doi"))
            if doi_key:
                _merge_entry(by_doi, doi_key, hit)
            title_key = _normalized_title_lookup_key(hit.get("title"))
            if title_key:
                _merge_entry(by_title, title_key, hit)
    return by_doi, by_title


def _rubric_criteria_texts(contract: AssignmentContract | None) -> tuple[str, ...]:
    if contract is None or not contract.rubric_criteria:
        return ()
    items: list[str] = []
    for row in contract.rubric_criteria:
        criterion = row.criterion.strip()
        desc = row.top_band_description.strip()
        if criterion and desc:
            items.append(f"{criterion}: {desc}")
        elif criterion:
            items.append(criterion)
        elif desc:
            items.append(desc)
    return tuple(items)


def _action_search(ctx: _ResearchContext) -> types.CallToolResult:
    query = require_str(ctx.args, "query", "a search query")
    smaller = ctx.args.get("smallerQuestions")
    smaller_arg = smaller if isinstance(smaller, list) else None
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    saved_contract = ro_store.load_contract() if ro_store.exists() else None
    contract_question = (
        saved_contract.question.strip()
        if saved_contract is not None and saved_contract.question.strip()
        else None
    )
    effective_question = optional_str(ctx.args, "question") or contract_question or query
    caller_target_words = _optional_positive_int(ctx.args, "target_words")
    caller_gather_floor = _optional_positive_int(ctx.args, "gather_floor")
    effective_target_words = (
        caller_target_words
        if caller_target_words is not None
        else (saved_contract.word_band.target_words if saved_contract is not None else None)
    )
    if caller_gather_floor is not None:
        effective_gather_floor: int | None = caller_gather_floor
    elif caller_target_words is not None:
        effective_gather_floor = None
    elif saved_contract is not None:
        effective_gather_floor = saved_contract.gather_floor
    else:
        effective_gather_floor = None
    word_cap = cap_for_words(effective_target_words)
    max_downloads = (
        max(word_cap, effective_gather_floor or 12)
        if word_cap is not None
        else effective_gather_floor
    )
    relevance_context = RelevanceContext(
        question=effective_question,
        sub_questions=tuple(
            item.strip() for item in (smaller_arg or ()) if isinstance(item, str) and item.strip()
        ),
        rubric_criteria=_rubric_criteria_texts(saved_contract),
        max_downloads=max_downloads,
    )
    backfill_abstracts = coerce_bool(ctx.args.get("backfill_abstracts"), default=True)
    dig_extra = _accepted_extra_kwargs(
        ctx.essay_dig_fn,
        {"backfill_abstracts": backfill_abstracts},
    )
    res = run_two_step_action(
        lambda step, fp: ctx.essay_dig_fn(
            essay_id=ctx.seq_id,
            query=query,
            step=step,
            previewFingerprint=fp,
            smallerQuestions=smaller_arg,
            question=effective_question,
            target_words=effective_target_words,
            gather_floor=effective_gather_floor,
            relevance_context=relevance_context,
            **dig_extra,
        ),
        requested_step=optional_str(ctx.args, "step"),
        preview_fingerprint=optional_str(ctx.args, "previewFingerprint"),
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
    saved_contract = ro_store.load_contract() if ro_store.exists() else None
    saved_graph = ro_store.load_claim_graph() if ro_store.exists() else None
    section_claims: tuple[str, ...] = ()
    if saved_graph is not None:
        section_claims = tuple(
            text.strip()
            for text in (
                saved_graph.thesis_or_purpose,
                *(node.claim_text for node in saved_graph.nodes),
            )
            if isinstance(text, str) and text.strip()
        )
    if saved_contract is not None:
        relevance_context: RelevanceContext | None = RelevanceContext(
            question=saved_contract.question,
            rubric_criteria=_rubric_criteria_texts(saved_contract),
            max_downloads=cap_for_words(saved_contract.word_band.target_words),
            section_claims=section_claims,
        )
    elif saved_graph is not None and section_claims:
        relevance_context = RelevanceContext(
            question=saved_graph.thesis_or_purpose,
            section_claims=section_claims[1:],
        )
    else:
        relevance_context = None
    res = run_two_step_action(
        lambda step, _fp: ctx.essay_download_leftovers_fn(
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
        lambda step, fp: ctx.essay_research_summary_fn(
            essay_id=ctx.seq_id,
            topic=topic,
            step=step,
            sources=sources_arg,
            claims=claims_arg,
            previewFingerprint=fp,
        ),
        requested_step=optional_str(ctx.args, "step"),
        preview_fingerprint=optional_str(ctx.args, "previewFingerprint"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(res, "Saved your source summary.", "Could not summarize sources."),
        next_step=legacy_next_step(
            res, "Make sure verified sources are saved first, then try summarizing again."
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
        lambda step, fp: ctx.essay_research_full_fn(
            essay_id=ctx.seq_id,
            topic=topic,
            step=step,
            sources=sources_arg,
            claims=claims_arg,
            reviews=reviews_arg,
            previewFingerprint=fp,
        ),
        requested_step=optional_str(ctx.args, "step"),
        preview_fingerprint=optional_str(ctx.args, "previewFingerprint"),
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
    contract = ro_store.load_contract() if ro_store.exists() else None
    raw_candidates = ctx.args.get("candidate_papers") or ()
    candidates = (
        [item for item in raw_candidates if isinstance(item, Mapping)]
        if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
        else []
    )
    pdf_status = check_downloaded_pdfs(
        ctx.seq_id,
        contract=contract,
        candidate_papers=candidates,
        base_dir=None,
    )
    phase = compute_phase(ro_store).value if ro_store.exists() else None
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=str(pdf_status["summary"]),
        essay_id=ctx.seq_id,
        phase=phase,
        data=pdf_status,
    )


def _action_open_source(ctx: _ResearchContext) -> types.CallToolResult:
    locator = require_str(ctx.args, "locator", "a downloaded file path inside the essay folder")
    raw_offset = ctx.args.get("offset", 0)
    if isinstance(raw_offset, bool) or not isinstance(raw_offset, int) or raw_offset < 0:
        raise ValueError("offset must be a non-negative integer.")
    raw_max_chars = ctx.args.get("max_chars", 12000)
    if isinstance(raw_max_chars, bool) or not isinstance(raw_max_chars, int) or raw_max_chars <= 0:
        raise ValueError("max_chars must be a positive integer.")
    opened = inspect_downloaded_source(
        ctx.seq_id,
        locator,
        base_dir=None,
        offset=raw_offset,
        max_chars=raw_max_chars,
    )
    ro_store = SequenceStore.open_readonly(ctx.seq_id)
    phase = compute_phase(ro_store).value if ro_store.exists() else None
    matched_title = ""
    matched_year: str | None = None
    if ro_store.exists():
        saved_evidence = ro_store.load_evidence()
        if saved_evidence is not None:
            opened_loc = str(opened["locator"]).strip().replace("\\", "/")
            for rec in saved_evidence.records:
                if rec.locator.strip().replace("\\", "/") == opened_loc:
                    matched_title = rec.title
                    matched_year = rec.year
                    break
    study_quality = assess_study_quality(
        title=matched_title,
        text=str(opened.get("text") or ""),
        year=matched_year,
    )
    opened_data = dict(opened)
    opened_data["study_quality"] = study_quality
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
        phase=phase,
        data=opened_data,
    )


def _action_snowball(ctx: _ResearchContext) -> types.CallToolResult:
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    store_exists = ro_store.exists()
    phase = compute_phase(ro_store).value if store_exists else None
    max_prior = _optional_non_negative_int(ctx.args, "max_prior", default=8, maximum=20)
    max_later = _optional_non_negative_int(ctx.args, "max_later", default=8, maximum=20)

    saved_contract = ro_store.load_contract() if store_exists else None
    saved_graph = ro_store.load_claim_graph() if store_exists else None
    saved_evidence = ro_store.load_evidence() if store_exists else None
    try:
        download_state = load_download_state(ctx.seq_id)
    except Exception:  # noqa: BLE001 - download-state exclusion is strictly best-effort
        download_state = None

    resolved_dois, resolved_titles = _resolve_snowball_seeds(ctx.args, saved_evidence)
    if not resolved_dois and not resolved_titles:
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
            phase=phase,
            data={
                "mode": "idle",
                "seed_dois": [],
                "seeds": [],
                "prior_classics": [],
                "later_responses": [],
                "requests_made": 0,
                "errors": [],
                "untrusted": True,
                "untrusted_notice": UNTRUSTED_FENCE,
            },
        )

    section_claims: tuple[str, ...] = ()
    if saved_graph is not None:
        section_claims = tuple(
            text.strip()
            for text in (
                saved_graph.thesis_or_purpose,
                *(node.claim_text for node in saved_graph.nodes),
            )
            if isinstance(text, str) and text.strip()
        )
    relevance_context: RelevanceContext | None = None
    if saved_contract is not None:
        relevance_context = RelevanceContext(
            question=saved_contract.question,
            rubric_criteria=_rubric_criteria_texts(saved_contract),
            skip_off_topic=False,
            section_claims=section_claims,
        )

    exclude_dois: set[str] = set()
    exclude_titles: set[str] = set()
    if saved_evidence is not None:
        for rec in saved_evidence.records:
            doi_key = canonical_doi(rec.doi)
            if doi_key:
                exclude_dois.add(doi_key)
            if isinstance(rec.title, str) and rec.title.strip():
                exclude_titles.add(rec.title.strip())
    if isinstance(download_state, Mapping):
        for paper in download_state.get("papers") or ():
            if not isinstance(paper, Mapping):
                continue
            doi_key = canonical_doi(paper.get("doi"))
            if doi_key:
                exclude_dois.add(doi_key)
            paper_title = paper.get("title")
            if isinstance(paper_title, str) and paper_title.strip():
                exclude_titles.add(paper_title.strip())

    snowball_caller = ctx.openalex_snowball_fn or openalex_snowball
    extra_kwargs = _accepted_extra_kwargs(
        snowball_caller,
        {
            "seed_titles": resolved_titles or None,
            "relevance_context": relevance_context,
            "exclude_dois": exclude_dois,
            "exclude_titles": exclude_titles,
        },
    )
    snowball_res = dict(
        snowball_caller(
            resolved_dois,
            max_prior=max_prior,
            max_later=max_later,
            **extra_kwargs,
        )
    )
    snowball_res["untrusted"] = True
    snowball_res["untrusted_notice"] = UNTRUSTED_FENCE

    prior_count = len(snowball_res.get("prior_classics") or [])
    later_count = len(snowball_res.get("later_responses") or [])
    mode = str(snowball_res.get("mode") or "live")
    if mode in {"fixture", "off"}:
        summary = (
            "Citation snowballing is offline in fixture/off mode "
            "(0 earlier classics, 0 newer responses)."
        )
    elif resolved_titles:
        total_seeds = len(resolved_dois) + len(resolved_titles)
        summary = (
            f"Citation snowballing from {total_seeds} seed source(s) found "
            f"{prior_count} earlier classic(s) and {later_count} newer response(s)."
        )
    else:
        summary = (
            f"Citation snowballing from {len(resolved_dois)} seed DOI(s) found "
            f"{prior_count} earlier classic(s) and {later_count} newer response(s)."
        )
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=phase,
        data=snowball_res,
    )


def _action_save_evidence(ctx: _ResearchContext) -> types.CallToolResult:
    catalog = _build_evidence_from_args(ctx.args)
    store = store_for(ctx.seq_id, ctx.args)
    verified = verify_and_open_evidence(
        ctx.seq_id,
        catalog,
        base_dir=None,
    )
    meta_by_doi, meta_by_title = _build_search_card_metadata_index(ctx.seq_id)
    saved_contract = store.load_contract()
    relevance_ctx = (
        RelevanceContext(
            question=saved_contract.question,
            rubric_criteria=_rubric_criteria_texts(saved_contract),
        )
        if saved_contract is not None
        else None
    )
    registry_checker = ctx.check_two_registry_existence_fn or check_two_registry_existence
    updated_records: list[EvidenceRecord] = []
    study_quality_by_id: dict[str, dict[str, Any]] = {}
    provenance_badges_by_id: dict[str, dict[str, Any]] = {}
    source_relevance_by_id: dict[str, dict[str, Any]] = {}
    registry_retracted_ids: list[str] = []
    for rec in verified.catalog.records:
        try:
            registry_check: Mapping[str, Any] | None = registry_checker(
                doi=rec.doi,
                title=rec.title,
                year=rec.year,
            )
        except Exception:  # noqa: BLE001 - registry checks must never block valid opened PDFs
            registry_check = None
        final_rec = rec
        if (
            isinstance(registry_check, Mapping)
            and registry_check.get("retracted_by_registry") is True
        ):
            if not final_rec.retracted:
                final_rec = replace(final_rec, retracted=True)
            registry_retracted_ids.append(final_rec.source_id)
        updated_records.append(final_rec)
        provenance_badges_by_id[final_rec.source_id] = build_source_provenance_badge(
            final_rec,
            registry_check,
        )
        doi_key = canonical_doi(final_rec.doi)
        title_key = _normalized_title_lookup_key(final_rec.title)
        meta: Mapping[str, Any] = (
            (meta_by_doi.get(doi_key) if doi_key else None)
            or (meta_by_title.get(title_key) if title_key else None)
            or {}
        )
        raw_cited = meta.get("cited_by_count")
        cited_by_count = (
            raw_cited
            if isinstance(raw_cited, int) and not isinstance(raw_cited, bool) and raw_cited >= 0
            else None
        )
        notes_text = "\n".join([*final_rec.key_findings, *final_rec.quotes]).strip()
        opened_text = str(verified.texts_by_source_id.get(final_rec.source_id) or "")
        combined_text = f"{notes_text}\n{opened_text}".strip() if notes_text else opened_text
        study_quality_by_id[final_rec.source_id] = assess_study_quality(
            title=final_rec.title,
            text=combined_text,
            year=final_rec.year,
            cited_by_count=cited_by_count,
        )
        if relevance_ctx is not None:
            meta_abstract = str(meta.get("abstract") or "").strip()
            meta_topic = str(meta.get("primary_topic") or "").strip()
            cand_abstract = (
                f"{meta_abstract}\n{notes_text}".strip()
                if meta_abstract and notes_text
                else (meta_abstract or notes_text)
            )
            cand_topic = meta_topic or " ".join(
                d.strip() for d in final_rec.descriptors if isinstance(d, str) and d.strip()
            )
            cand_title = final_rec.title.strip()
            if final_rec.subtitle.strip():
                cand_title = (
                    f"{cand_title}: {final_rec.subtitle.strip()}"
                    if cand_title
                    else final_rec.subtitle.strip()
                )
            verdict = score_candidate_relevance(
                {
                    "title": cand_title,
                    "abstract": cand_abstract,
                    "primary_topic": cand_topic,
                    "journal": final_rec.journal or "",
                },
                relevance_ctx,
            )
            source_relevance_by_id[final_rec.source_id] = {
                "band": verdict.band,
                "matched_terms": list(verdict.matched_terms),
                "title_only": verdict.title_only,
                "reason": verdict.reason,
            }
    saved_catalog = EvidenceCatalog(records=tuple(updated_records))
    digest = store.save_evidence(saved_catalog, actor="assistant")
    phase = compute_phase(store).value
    summary = f"Saved {len(saved_catalog.records)} verified source(s) for {ctx.seq_id}."
    if registry_retracted_ids:
        flagged = ", ".join(registry_retracted_ids)
        summary += (
            f" Warning: {flagged} flagged as retracted in public registries and cannot be cited."
        )
    data: dict[str, Any] = {
        "source_count": len(saved_catalog.records),
        "catalog_sha256": digest,
        "evidence": saved_catalog.to_dict(),
        "study_quality_by_id": study_quality_by_id,
        "provenance_badges_by_id": provenance_badges_by_id,
    }
    if relevance_ctx is not None:
        data["source_relevance_by_id"] = source_relevance_by_id
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=phase,
        data=data,
    )


def _action_prune_evidence(ctx: _ResearchContext) -> types.CallToolResult:
    raw_drop = ctx.args.get("drop_source_ids")
    requested_ids: list[str] = []
    seen_req: set[str] = set()
    valid_list = False
    if (
        isinstance(raw_drop, Sequence)
        and not isinstance(raw_drop, (str, bytes))
        and len(raw_drop) > 0
    ):
        valid_list = True
        for item in raw_drop:
            if not isinstance(item, str):
                valid_list = False
                break
            cleaned = item.strip().lstrip("@")
            if not cleaned:
                valid_list = False
                break
            if cleaned not in seen_req:
                seen_req.add(cleaned)
                requested_ids.append(cleaned)
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    current_phase = compute_phase(ro_store).value if ro_store.exists() else None
    if not valid_list or not requested_ids:
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=False,
            error_code="invalid-input",
            summary="Provide a non-empty list of source IDs to remove (for example, ['S3']).",
            next_step="Choose one or more unused source IDs from your saved source list and try again.",
            essay_id=ctx.seq_id,
            phase=current_phase,
        )

    store = store_for(ctx.seq_id, ctx.args)
    catalog = store.load_evidence() if store.exists() else None
    if catalog is None:
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=False,
            error_code="not-found",
            summary=f"No saved source list exists for {ctx.seq_id} yet.",
            next_step="Save your verified sources first before removing unused ones.",
            essay_id=ctx.seq_id,
            phase=current_phase,
        )

    cited_ids: set[str] = set()
    graph = store.load_claim_graph()
    if graph is not None:
        for node in graph.nodes:
            for ref in node.evidence_refs:
                cited_ids.add(ref.source_id)

    manuscript = store.load_latest_manuscript()
    if manuscript is not None:
        for section in manuscript.sections:
            for anchor in extract_citation_anchors(section.heading):
                cited_ids.add(anchor.source_id)
            for para in section.paragraphs:
                for unit in para:
                    for anchor in unit.locked_citations:
                        cited_ids.add(anchor.source_id)
                    for anchor in extract_citation_anchors(unit.text):
                        cited_ids.add(anchor.source_id)
            for visual in section.visuals:
                for anchor in visual.label_citations:
                    cited_ids.add(anchor.source_id)
                for anchor in extract_citation_anchors(visual.label):
                    cited_ids.add(anchor.source_id)
                for extra_text in (
                    visual.caption,
                    visual.source_note,
                    visual.x_label,
                    visual.y_label,
                ):
                    if extra_text:
                        for anchor in extract_citation_anchors(extra_text):
                            cited_ids.add(anchor.source_id)
                for header in visual.headers:
                    for anchor in extract_citation_anchors(header):
                        cited_ids.add(anchor.source_id)
                for row in visual.rows:
                    for cell in row:
                        for anchor in extract_citation_anchors(cell):
                            cited_ids.add(anchor.source_id)

    in_use = [sid for sid in requested_ids if sid in cited_ids]
    if in_use:
        diagnostics_incident.note(
            "evidence-source-in-use",
            severity="info",
            disposition="refuse",
            tool="essay_research",
            step="prune-evidence",
        )
        listed = ", ".join(in_use)
        return make_result(
            tool="essay_research",
            action=ctx.action,
            ok=False,
            error_code="evidence-source-in-use",
            summary=(
                f"Could not remove {listed} because it is still cited in your argument plan "
                "or saved draft. Your saved source list was not changed."
            ),
            next_step=default_next_step_for_code("evidence-source-in-use"),
            essay_id=ctx.seq_id,
            phase=compute_phase(store).value,
            data={"in_use_source_ids": in_use},
        )

    existing_ids = {rec.source_id for rec in catalog.records}
    dropped_source_ids = [sid for sid in requested_ids if sid in existing_ids]
    unknown_source_ids = [sid for sid in requested_ids if sid not in existing_ids]

    if dropped_source_ids:
        drop_set = set(dropped_source_ids)
        kept = tuple(rec for rec in catalog.records if rec.source_id not in drop_set)
        updated_catalog = EvidenceCatalog(records=kept)
        digest = store.save_evidence(
            updated_catalog,
            actor="assistant",
            summary=f"Pruned {len(dropped_source_ids)} unused source(s) from saved sources",
        )
        re_review_required = manuscript is not None
        remaining_ids = list(updated_catalog.source_ids())
        remaining_count = len(updated_catalog.records)
        summary = (
            f"Removed {len(dropped_source_ids)} unused source(s) ({', '.join(dropped_source_ids)}) "
            f"from {ctx.seq_id}; {remaining_count} source(s) remain."
        )
        if re_review_required:
            summary += " Run independent review again before exporting the final Word draft."
    else:
        digest = catalog.catalog_sha256
        re_review_required = False
        remaining_ids = list(catalog.source_ids())
        remaining_count = len(catalog.records)
        summary = (
            f"None of the requested source IDs ({', '.join(unknown_source_ids)}) were in "
            f"{ctx.seq_id}'s saved source list; {remaining_count} source(s) remain unchanged."
        )

    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(store).value,
        data={
            "dropped_source_ids": dropped_source_ids,
            "unknown_source_ids": unknown_source_ids,
            "remaining_source_count": remaining_count,
            "remaining_source_ids": remaining_ids,
            "catalog_sha256": digest,
            "re_review_required": re_review_required,
        },
    )


def _load_plan_source_texts_best_effort(
    seq_id: str,
    graph: ClaimGraph,
    evidence: EvidenceCatalog | None,
) -> Mapping[str, str] | None:
    if evidence is None or not evidence.records:
        return None
    has_explicit_quote = any(
        ('"' in ref.quote_or_fact or "\u201c" in ref.quote_or_fact)
        for node in graph.nodes
        for ref in node.evidence_refs
        if ref.quote_or_fact
    )
    if not has_explicit_quote:
        return None
    try:
        loaded = load_verified_source_texts(seq_id, evidence)
    except (OSError, RuntimeError, ValueError):
        return None
    return loaded.texts_by_source_id


def _action_save_claim_graph(ctx: _ResearchContext) -> types.CallToolResult:
    graph = _build_claim_graph_from_args(ctx.args)
    warnings = lint_claim_graph(graph)
    store = store_for(ctx.seq_id, ctx.args)
    store.save_claim_graph(graph, actor="assistant")
    evidence = store.load_evidence()
    contract = store.load_contract()
    source_texts = _load_plan_source_texts_best_effort(ctx.seq_id, graph, evidence)
    plan_warnings = audit_claim_graph_evidence(
        graph,
        evidence,
        contract,
        source_texts_by_id=source_texts,
    )
    all_warnings = [*warnings, *plan_warnings]
    disagreements = extract_source_disagreements(evidence, graph)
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
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "claim_graph": graph.to_dict(),
            "lint_warnings": [w.to_dict() for w in all_warnings],
            "source_disagreements": disagreements,
            "plan_approved": False,
        },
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

    evidence = store.load_evidence()
    disagreements = extract_source_disagreements(evidence, loaded_graph)
    source_texts = _load_plan_source_texts_best_effort(ctx.seq_id, loaded_graph, evidence)
    plan_evidence_warnings = audit_claim_graph_evidence(
        loaded_graph,
        evidence,
        contract,
        source_texts_by_id=source_texts,
    )
    plan_evidence_warning_dicts = [w.to_dict() for w in plan_evidence_warnings]
    stage_preview = (
        coerce_bool(ctx.args.get("stage_preview"), default=False)
        or optional_str(ctx.args, "step") == "preview"
        or supports_elicitation(ctx.client_capabilities)
    )
    if stage_preview:
        current_plan_sha = store.current_plan_sha256()
        preview_lines = [
            f"Question: {contract.question}",
            f"Word band: {contract.word_band.min_words}-{contract.word_band.max_words} words (target {contract.word_band.target_words})",
            f"Thesis / purpose: {loaded_graph.thesis_or_purpose}",
            f"Planned claims: {len(loaded_graph.nodes)}",
        ]
        if disagreements:
            preview_lines.append("Where opened papers disagree:")
            for item in disagreements[:2]:
                line = str(item.get("summary") or "").strip()
                if line:
                    if len(line) > 190:
                        line = line[:187].rstrip() + "..."
                    preview_lines.append(f"- {line}")
        if plan_evidence_warnings:
            preview_lines.append("Plan evidence checks to review:")
            for warning in plan_evidence_warnings[:3]:
                line = " ".join(warning.message.split())
                if line:
                    if len(line) > 190:
                        line = line[:187].rstrip() + "..."
                    preview_lines.append(f"- {line}")
        pending = stage_pending_action(
            store,
            action="approve_plan",
            summary=f"Approve brief and argument plan for {ctx.seq_id}",
            diff_preview="\n".join(preview_lines),
            payload={"kind": "approve_plan", "plan_sha256": current_plan_sha},
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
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
            data={
                "staged": True,
                "tx_id": pending.tx_id,
                "confirmation": prompt,
                "source_disagreements": disagreements,
                "plan_evidence_warnings": plan_evidence_warning_dicts,
            },
        )

    plan_sha = store.approve_plan(actor="student")
    phase = compute_phase(store).value
    points = recommended_writing_sheet_points(contract.word_band.target_words)
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=(
            f"Approved your brief and section argument plan for {ctx.seq_id}. "
            f"Next, jot {points} quick rough points on your Micro Writing Sheet (or explicitly skip it) before drafting."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "staged": False,
            "plan_approved": True,
            "plan_approved_sha256": plan_sha,
            "recommended_sheet_points": points,
            "source_disagreements": disagreements,
            "plan_evidence_warnings": plan_evidence_warning_dicts,
        },
    )


def _action_lint_claim_graph(ctx: _ResearchContext) -> types.CallToolResult:
    ro_store = store_for(ctx.seq_id, ctx.args, read_only=True)
    evidence = ro_store.load_evidence() if ro_store.exists() else None
    contract = ro_store.load_contract() if ro_store.exists() else None
    if "claim_graph" in ctx.args or "nodes" in ctx.args:
        graph = _build_claim_graph_from_args(ctx.args)
    else:
        loaded = ro_store.load_claim_graph() if ro_store.exists() else None
        if loaded is None:
            raise ValueError("No argument plan is saved yet. Save your section plan first.")
        graph = loaded
    warnings = lint_claim_graph(graph)
    source_texts = _load_plan_source_texts_best_effort(ctx.seq_id, graph, evidence)
    plan_warnings = audit_claim_graph_evidence(
        graph,
        evidence,
        contract,
        source_texts_by_id=source_texts,
    )
    all_warnings = [*warnings, *plan_warnings]
    disagreements = extract_source_disagreements(evidence, graph)
    if all_warnings:
        summary = f"Found {len(all_warnings)} plan suggestion(s) to review before drafting."
    else:
        summary = "Your argument plan looks well balanced with no repetitive templates."
    if disagreements:
        summary += f" Highlighted {len(disagreements)} source disagreement point(s) to review before approving the plan."
    return make_result(
        tool="essay_research",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        data={
            "lint_warnings": [w.to_dict() for w in all_warnings],
            "source_disagreements": disagreements,
        },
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
    "prune_evidence": _action_prune_evidence,
    "save_claim_graph": _action_save_claim_graph,
    "approve_plan": _action_approve_plan,
    "lint_claim_graph": _action_lint_claim_graph,
}


def handle_research(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_dig_fn: Callable[..., Mapping[str, Any]] = essay_dig,
    essay_download_leftovers_fn: Callable[..., Mapping[str, Any]] = essay_download_leftovers,
    essay_research_summary_fn: Callable[..., Mapping[str, Any]] = essay_research_summary,
    essay_research_full_fn: Callable[..., Mapping[str, Any]] = essay_research_full,
    openalex_snowball_fn: Callable[..., Mapping[str, Any]] | None = None,
    check_two_registry_existence_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> types.CallToolResult:
    """Handle all ``essay_research`` actions."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_research", action, seq_id, args)
    if refused is not None:
        return refused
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
                "snowball, summarize, critical_review, save_evidence, prune_evidence, "
                "save_claim_graph, approve_plan, or lint_claim_graph."
            ),
            essay_id=seq_id,
        )
    ctx = _ResearchContext(
        action=action,
        seq_id=seq_id,
        args=args,
        client_capabilities=client_capabilities,
        essay_dig_fn=essay_dig_fn,
        essay_download_leftovers_fn=essay_download_leftovers_fn,
        essay_research_summary_fn=essay_research_summary_fn,
        essay_research_full_fn=essay_research_full_fn,
        openalex_snowball_fn=openalex_snowball_fn,
        check_two_registry_existence_fn=check_two_registry_existence_fn,
    )
    return handler(ctx)
