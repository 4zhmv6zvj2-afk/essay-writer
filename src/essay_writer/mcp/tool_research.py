"""Handler and evidence/claim-graph helpers for the ``essay_research`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from mcp import types

from essay_writer.domain.claim_audit import extract_source_disagreements
from essay_writer.domain.ir import (
    ClaimGraph,
    ClaimNode,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    lint_claim_graph,
)
from essay_writer.domain.stylometry import recommended_writing_sheet_points
from essay_writer.engine.evidence_verify import (
    check_downloaded_pdfs,
    inspect_downloaded_source,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import WorkflowGateError, compute_phase
from essay_writer.mcp.common import (
    coerce_bool,
    legacy_next_step,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    run_legacy_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.search import essay_dig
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


def _default_contract_question(seq_id: str, args: Mapping[str, Any]) -> str | None:
    ro_store = store_for(seq_id, args, read_only=True)
    contract = ro_store.load_contract() if ro_store.exists() else None
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return None


def handle_research(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_dig_fn: Callable[..., Mapping[str, Any]] = essay_dig,
    essay_download_leftovers_fn: Callable[..., Mapping[str, Any]] = essay_download_leftovers,
    essay_research_summary_fn: Callable[..., Mapping[str, Any]] = essay_research_summary,
    essay_research_full_fn: Callable[..., Mapping[str, Any]] = essay_research_full,
) -> types.CallToolResult:
    """Handle all ``essay_research`` actions."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_research", action, seq_id, args)
    if refused is not None:
        return refused
    if action in {
        "search",
        "download_remaining",
        "summarize",
        "critical_review",
        "save_evidence",
        "save_claim_graph",
        "approve_plan",
    }:
        archived_refused = version_archived_refusal("essay_research", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused

    if action == "search":
        query = require_str(args, "query", "a search query")
        smaller = args.get("smallerQuestions")
        smaller_arg = smaller if isinstance(smaller, list) else None
        ro_store = store_for(seq_id, args, read_only=True)
        saved_contract = ro_store.load_contract() if ro_store.exists() else None
        contract_question = (
            saved_contract.question.strip()
            if saved_contract is not None and saved_contract.question.strip()
            else None
        )
        effective_question = optional_str(args, "question") or contract_question or query
        caller_target_words = _optional_positive_int(args, "target_words")
        caller_gather_floor = _optional_positive_int(args, "gather_floor")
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
        res = run_legacy_action(
            lambda step, fp: essay_dig_fn(
                essay_id=seq_id,
                query=query,
                step=step,
                previewFingerprint=fp,
                smallerQuestions=smaller_arg,
                question=effective_question,
                vnext_sequence=True,
                target_words=effective_target_words,
                gather_floor=effective_gather_floor,
            ),
            requested_step=optional_str(args, "step"),
            preview_fingerprint=optional_str(args, "previewFingerprint"),
            auto_save=True,
        )
        ok = res.get("ok") is True
        return make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=legacy_summary(
                res, f"Ran source search for {seq_id}.", "Could not run the source search."
            ),
            next_step=legacy_next_step(
                res, "Check your search query and internet connection, then try searching again."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "download_remaining":
        raw_candidates = args.get("candidate_papers")
        extra_candidates = (
            [item for item in raw_candidates if isinstance(item, Mapping)]
            if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
            else None
        )
        res = run_legacy_action(
            lambda step, _fp: essay_download_leftovers_fn(
                essay_id=seq_id,
                step=step,
                vnext_sequence=True,
                extra_candidates=extra_candidates,
            ),
            requested_step=optional_str(args, "step"),
            auto_save=True,
        )
        ok = res.get("ok") is True
        return make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=legacy_summary(
                res,
                "Checked remaining papers to download.",
                "Could not download remaining papers.",
            ),
            next_step=legacy_next_step(
                res, "Run check_pdfs to see which papers still need library PDFs."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "summarize":
        topic = optional_str(args, "topic") or _default_contract_question(seq_id, args)
        sources_arg = args.get("sources") if isinstance(args.get("sources"), list) else None
        claims_arg = args.get("claims") if isinstance(args.get("claims"), list) else None
        res = run_legacy_action(
            lambda step, fp: essay_research_summary_fn(
                essay_id=seq_id,
                topic=topic,
                step=step,
                sources=sources_arg,
                claims=claims_arg,
                previewFingerprint=fp,
            ),
            requested_step=optional_str(args, "step"),
            preview_fingerprint=optional_str(args, "previewFingerprint"),
            auto_save=True,
        )
        ok = res.get("ok") is True
        return make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=legacy_summary(
                res, "Saved your source summary.", "Could not summarize sources."
            ),
            next_step=legacy_next_step(
                res, "Make sure verified sources are saved first, then try summarizing again."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "critical_review":
        topic = optional_str(args, "topic") or _default_contract_question(seq_id, args)
        sources_arg = args.get("sources") if isinstance(args.get("sources"), list) else None
        claims_arg = args.get("claims") if isinstance(args.get("claims"), list) else None
        reviews_arg = args.get("reviews") if isinstance(args.get("reviews"), list) else None
        res = run_legacy_action(
            lambda step, fp: essay_research_full_fn(
                essay_id=seq_id,
                topic=topic,
                step=step,
                sources=sources_arg,
                claims=claims_arg,
                reviews=reviews_arg,
                previewFingerprint=fp,
            ),
            requested_step=optional_str(args, "step"),
            preview_fingerprint=optional_str(args, "previewFingerprint"),
            auto_save=True,
        )
        ok = res.get("ok") is True
        return make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=legacy_summary(
                res, "Saved your critical review notes.", "Could not build critical reviews."
            ),
            next_step=legacy_next_step(
                res, "Check your opened sources and try building the critical review again."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "check_pdfs":
        ro_store = store_for(seq_id, args, read_only=True)
        contract = ro_store.load_contract() if ro_store.exists() else None
        raw_candidates = args.get("candidate_papers") or ()
        candidates = (
            [item for item in raw_candidates if isinstance(item, Mapping)]
            if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
            else []
        )
        pdf_status = check_downloaded_pdfs(
            seq_id,
            contract=contract,
            candidate_papers=candidates,
            base_dir=None,
        )
        phase = compute_phase(ro_store).value if ro_store.exists() else None
        return make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=str(pdf_status["summary"]),
            essay_id=seq_id,
            phase=phase,
            data=pdf_status,
        )

    if action == "open_source":
        locator = require_str(args, "locator", "a downloaded file path inside the essay folder")
        raw_offset = args.get("offset", 0)
        if isinstance(raw_offset, bool) or not isinstance(raw_offset, int) or raw_offset < 0:
            raise ValueError("offset must be a non-negative integer.")
        raw_max_chars = args.get("max_chars", 12000)
        if (
            isinstance(raw_max_chars, bool)
            or not isinstance(raw_max_chars, int)
            or raw_max_chars <= 0
        ):
            raise ValueError("max_chars must be a positive integer.")
        opened = inspect_downloaded_source(
            seq_id,
            locator,
            base_dir=None,
            offset=raw_offset,
            max_chars=raw_max_chars,
        )
        ro_store = SequenceStore.open_readonly(seq_id)
        phase = compute_phase(ro_store).value if ro_store.exists() else None
        pages = opened["printed_pages"]
        page_info = (
            f" ({len(pages)} printed page(s): {', '.join(pages[:6])}"
            + ("..." if len(pages) > 6 else "")
            + ")"
            if pages
            else ""
        )
        trunc_note = (
            " (showing a slice; pass a higher offset to read further)"
            if opened["truncated"]
            else ""
        )
        summary = (
            f"Opened {opened['locator']}{page_info} — {opened['total_chars']} character(s) "
            f"of readable text{trunc_note}."
        )
        return make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=phase,
            data=opened,
        )

    if action == "save_evidence":
        catalog = _build_evidence_from_args(args)
        store = store_for(seq_id, args)
        verified = verify_and_open_evidence(
            seq_id,
            catalog,
            base_dir=None,
        )
        digest = store.save_evidence(verified.catalog, actor="assistant")
        phase = compute_phase(store).value
        return make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=f"Saved {len(verified.catalog.records)} verified source(s) for {seq_id}.",
            essay_id=seq_id,
            phase=phase,
            data={
                "source_count": len(verified.catalog.records),
                "catalog_sha256": digest,
                "evidence": verified.catalog.to_dict(),
            },
        )

    if action == "save_claim_graph":
        graph = _build_claim_graph_from_args(args)
        warnings = lint_claim_graph(graph)
        store = store_for(seq_id, args)
        store.save_claim_graph(graph, actor="assistant")
        disagreements = extract_source_disagreements(store.load_evidence(), graph)
        phase = compute_phase(store).value
        if warnings:
            summary = (
                f"Saved your argument plan ({len(graph.nodes)} claims), with {len(warnings)} "
                "structure tip(s) to make sections less repetitive. "
                "Review the brief and argument plan with the student and approve the plan before drafting."
            )
        else:
            summary = (
                f"Saved your argument plan ({len(graph.nodes)} claims) for {seq_id}. "
                "Review the brief and argument plan with the student and approve the plan before drafting."
            )
        return make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=phase,
            data={
                "claim_graph": graph.to_dict(),
                "lint_warnings": [w.to_dict() for w in warnings],
                "source_disagreements": disagreements,
                "plan_approved": False,
            },
        )

    if action == "approve_plan":
        store = store_for(seq_id, args)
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
        stage_preview = (
            coerce_bool(args.get("stage_preview"), default=False)
            or optional_str(args, "step") == "preview"
            or supports_elicitation(client_capabilities)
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
            pending = stage_pending_action(
                store,
                action="approve_plan",
                summary=f"Approve brief and argument plan for {seq_id}",
                diff_preview="\n".join(preview_lines),
                payload={"kind": "approve_plan", "plan_sha256": current_plan_sha},
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return make_result(
                tool="essay_research",
                action=action,
                ok=True,
                summary=(
                    f"Brief and argument plan for {seq_id} are ready for your approval. "
                    "Confirm to lock the plan and unlock drafting, or discard to revise first."
                ),
                essay_id=seq_id,
                phase=compute_phase(store).value,
                data={
                    "staged": True,
                    "tx_id": pending.tx_id,
                    "confirmation": prompt,
                    "source_disagreements": disagreements,
                },
            )

        plan_sha = store.approve_plan(actor="student")
        phase = compute_phase(store).value
        points = recommended_writing_sheet_points(contract.word_band.target_words)
        return make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=(
                f"Approved your brief and section argument plan for {seq_id}. "
                f"Next, jot {points} quick rough points on your Micro Writing Sheet (or explicitly skip it) before drafting."
            ),
            essay_id=seq_id,
            phase=phase,
            data={
                "staged": False,
                "plan_approved": True,
                "plan_approved_sha256": plan_sha,
                "recommended_sheet_points": points,
                "source_disagreements": disagreements,
            },
        )

    if action == "lint_claim_graph":
        ro_store = store_for(seq_id, args, read_only=True)
        evidence = ro_store.load_evidence() if ro_store.exists() else None
        if "claim_graph" in args or "nodes" in args:
            graph = _build_claim_graph_from_args(args)
        else:
            loaded = ro_store.load_claim_graph() if ro_store.exists() else None
            if loaded is None:
                raise ValueError("No argument plan is saved yet. Save your section plan first.")
            graph = loaded
        warnings = lint_claim_graph(graph)
        disagreements = extract_source_disagreements(evidence, graph)
        if warnings:
            summary = f"Found {len(warnings)} structure suggestion(s) to vary your sections."
        else:
            summary = "Your argument plan looks well balanced with no repetitive templates."
        if disagreements:
            summary += f" Highlighted {len(disagreements)} source disagreement point(s) to review before approving the plan."
        return make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            data={
                "lint_warnings": [w.to_dict() for w in warnings],
                "source_disagreements": disagreements,
            },
        )

    return make_result(
        tool="essay_research",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            "Choose a research action: search, download_remaining, check_pdfs, open_source, "
            "summarize, critical_review, save_evidence, save_claim_graph, approve_plan, or lint_claim_graph."
        ),
        essay_id=seq_id,
    )
