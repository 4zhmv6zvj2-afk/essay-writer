"""Phase 4 Visual Lane PDF rendering, cache lookup, envelope fitting, and evaluation."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache
from essay_writer.decisions import claim_audit_candidates as _candidates
from essay_writer.decisions import claim_audit_models as _models
from essay_writer.decisions import claim_audit_multimodal as _multimodal
from essay_writer.decisions.audit_cache import MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION
from essay_writer.decisions.claim_audit_models import (
    GroundingCandidate,
    GroundingRunContext,
    GroundingState,
    VisualLanePlan,
)
from essay_writer.workspace.known_paths import research_file

_MAX_MULTIMODAL_PAGE_ATTACHMENT_BYTES: Final[int] = 1_200_000
MULTIMODAL_CLAIM_DIAG_TOOL: Final[str] = "decision_multimodal_audit"


def _render_visual_page_attachment(
    ctx: GroundingRunContext,
    pdf_path: Path,
    pdf_page_idx: int,
    *,
    max_bytes: int,
) -> tuple[str, bytes] | None:
    cite_essay_id: str | None = None
    try:
        if research_file(ctx.essay_id, str(pdf_path)) is not None:
            cite_essay_id = ctx.essay_id
    except ValueError:
        cite_essay_id = None
    return ctx.extract_visual_attachment(
        pdf_path,
        pdf_page_idx,
        essay_id=cite_essay_id,
        max_bytes=max_bytes,
    )


def _render_visual_pages(
    ctx: GroundingRunContext,
    pages: Sequence[tuple[str, int]],
    verified_pdf_paths: Mapping[str, Path],
) -> tuple[
    list[tuple[str, int]],
    list[tuple[str, bytes]],
    dict[tuple[str, int], str],
    list[tuple[str, int]],
]:
    prepared_pages: list[tuple[str, int]] = []
    attachment_parts: list[tuple[str, bytes]] = []
    prepared_page_hashes: dict[tuple[str, int], str] = {}
    failed_pages: list[tuple[str, int]] = []
    remaining_raw = decision_client.MAX_MULTIMODAL_RAW_BYTES
    for sid, pdf_page_idx in pages:
        pdf_path = verified_pdf_paths.get(sid)
        if pdf_path is None or remaining_raw <= 0:
            failed_pages.append((sid, pdf_page_idx))
            continue
        attachment = _render_visual_page_attachment(
            ctx,
            pdf_path,
            pdf_page_idx,
            max_bytes=min(_MAX_MULTIMODAL_PAGE_ATTACHMENT_BYTES, remaining_raw),
        )
        if attachment is None or len(attachment[1]) > remaining_raw:
            failed_pages.append((sid, pdf_page_idx))
            continue
        remaining_raw -= len(attachment[1])
        prepared_pages.append((sid, pdf_page_idx))
        attachment_parts.append(attachment)
        prepared_page_hashes[(sid, pdf_page_idx)] = audit_cache.rendered_attachment_sha256(
            attachment[0], attachment[1]
        )
    return prepared_pages, attachment_parts, prepared_page_hashes, failed_pages


def _lookup_cached_visual_claims(
    ctx: GroundingRunContext,
    state: GroundingState,
    plan: VisualLanePlan,
) -> tuple[
    dict[str, str],
    list[GroundingCandidate],
    list[tuple[GroundingCandidate, str, str]],
]:
    mm_claim_keys: dict[str, str] = {}
    mm_missed_candidates: list[GroundingCandidate] = []
    mm_cached_hits: list[tuple[GroundingCandidate, str, str]] = []
    for cand in plan.visual_candidates:
        sent_id = cand.unit.sentence_id
        ck = _candidates.compute_multimodal_claim_cache_key(ctx, plan, cand)
        mm_claim_keys[sent_id] = ck
        hit_pm = _models.lookup_single_claim_hit(
            ctx,
            state,
            sent_id=sent_id,
            cache_key=ck,
            audit_kind="claim_multimodal",
            mark_visual=True,
        )
        if hit_pm is not None:
            mm_cached_hits.append((cand, hit_pm[0], hit_pm[1]))
        else:
            mm_missed_candidates.append(cand)
    return mm_claim_keys, mm_missed_candidates, mm_cached_hits


def _surface_cached_visual_sentinel_warnings(
    ctx: GroundingRunContext,
    state: GroundingState,
    plan: VisualLanePlan,
    mm_cached_hits: Sequence[tuple[GroundingCandidate, str, str]],
) -> None:
    if (
        not mm_cached_hits
        or ctx.verified_pdf_paths is None
        or not audit_cache.has_any_flagged_sentinel_in_snapshot(
            ctx.disk_snapshot,
            ctx.resolved_dir,
            audit_kind="claim_multimodal",
            provider_preference=ctx.provider_pref,
            expected_primary_provider=ctx.expected_mm_primary,
        )
    ):
        return

    mm_hits_by_pm_sid: dict[tuple[str, str, str], list[GroundingCandidate]] = {}
    for cand_hit, h_prov, h_model in mm_cached_hits:
        cand_sids = {
            v.source_id
            for v in cand_hit.visual_refs
            if (v.source_id, v.pdf_page_idx) in plan.selected_page_set
        } | {ta.source_id for ta in cand_hit.text_anchors}
        if len(cand_sids) == 1:
            mm_hits_by_pm_sid.setdefault((h_prov, h_model, next(iter(cand_sids))), []).append(
                cand_hit
            )

    for (h_prov, h_model, only_sid), group_cands in mm_hits_by_pm_sid.items():
        sid_pages = [p for p in plan.selected_pages if p[0] == only_sid]
        if not sid_pages:
            continue
        rendered_sid_pages, _atts, sid_page_hashes, _failed = _render_visual_pages(
            ctx, sid_pages, ctx.verified_pdf_paths
        )
        if not sid_page_hashes:
            continue
        for cand_subset in [group_cands, *[[c] for c in group_cands]]:
            sub_hashes: dict[str, str] = {}
            _multimodal.build_multimodal_claim_envelope(
                rendered_sid_pages,
                cand_subset,
                ctx.evidence,
                plan.page_tokens_by_pair,
                source_texts_by_id=ctx.source_texts_by_id,
                page_maps_by_source_id=ctx.page_maps_by_source_id,
                page_visual_metrics=ctx.page_visual_metrics,
                sentence_limit=ctx.multimodal_shrink_budgets[0][0],
                sibling_page_limit=ctx.multimodal_shrink_budgets[0][1],
                prepared_page_hashes=sid_page_hashes,
                slot_free_hashes_out=sub_hashes,
            )
            if _models.record_cached_sentinel_warning_if_flagged(
                ctx,
                state,
                resolved_provider=h_prov,
                resolved_model=h_model,
                source_id=only_sid,
                slot_free_hashes=sub_hashes,
                audit_kind="claim_multimodal",
            ):
                break


def _lookup_cached_failed_visual_pages(
    ctx: GroundingRunContext,
    state: GroundingState,
    selected_pages: Sequence[tuple[str, int]],
) -> tuple[dict[tuple[str, int], str], set[tuple[str, int]]]:
    failed_page_keys: dict[tuple[str, int], str] = {}
    known_failed_pages: set[tuple[str, int]] = set()
    for sid, pdf_page_idx in selected_pages:
        rec = ctx.evidence.get(sid)
        fp_key = _multimodal.build_failed_page_cache_key(
            prompt_version=MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
            provider_preference=ctx.provider_pref,
            model_override=ctx.model_override,
            source_id=sid,
            pdf_page_idx=pdf_page_idx,
            file_sha256=rec.file_sha256 if rec is not None else "",
            file_fingerprints=audit_cache.normalize_fingerprints(
                ctx.cited_file_fingerprints, {sid}
            ),
        )
        failed_page_keys[(sid, pdf_page_idx)] = fp_key
        cached_failed = audit_cache.lookup_failed_page_from_snapshot(
            ctx.disk_snapshot,
            ctx.resolved_dir,
            fp_key,
            provider_preference=ctx.provider_pref,
            expected_primary_provider=ctx.expected_mm_primary,
        )
        if cached_failed is not None:
            state.render_failed_pages.extend(cached_failed)
            known_failed_pages.add((sid, pdf_page_idx))
    return failed_page_keys, known_failed_pages


def _fit_multimodal_claim_envelope(
    ctx: GroundingRunContext,
    plan: VisualLanePlan,
    prepared_pages: Sequence[tuple[str, int]],
    visual_active: Sequence[GroundingCandidate],
    *,
    attachment_parts: Sequence[tuple[str, bytes]],
    prepared_page_hashes: Mapping[tuple[str, int], str],
) -> (
    tuple[
        str,
        list[decision_client.DecisionQuestion],
        dict[str, str],
        bool,
        dict[str, str],
    ]
    | None
):
    last_mm_q_count = len(visual_active) * 2 + 1
    for mm_b_idx, (sent_lim, sib_lim) in enumerate(ctx.multimodal_shrink_budgets):
        cand_hashes_mm: dict[str, str] = {}
        cand_text, cand_questions, cand_slots, _refs = _multimodal.build_multimodal_claim_envelope(
            prepared_pages,
            visual_active,
            ctx.evidence,
            plan.page_tokens_by_pair,
            source_texts_by_id=ctx.source_texts_by_id,
            page_maps_by_source_id=ctx.page_maps_by_source_id,
            page_visual_metrics=ctx.page_visual_metrics,
            sentence_limit=sent_lim,
            sibling_page_limit=sib_lim,
            prepared_page_hashes=prepared_page_hashes,
            slot_free_hashes_out=cand_hashes_mm,
        )
        last_mm_q_count = len(cand_questions)
        if (
            decision_client.build_multimodal_decision_request_body(
                decision_client.MAX_MODEL_PLACEHOLDER,
                cand_text,
                attachment_parts,
                cand_questions,
            )
            is not None
        ):
            return (
                cand_text,
                cand_questions,
                cand_slots,
                mm_b_idx == 0,
                cand_hashes_mm,
            )
    decision_client.emit_decision_diagnostic(
        diag_tool=MULTIMODAL_CLAIM_DIAG_TOOL,
        outcome="payload_too_large",
        question_count=last_mm_q_count,
        item_count=len(visual_active),
    )
    return None


def _record_newly_failed_visual_pages(
    ctx: GroundingRunContext,
    state: GroundingState,
    newly_failed_pages: Sequence[tuple[str, int]],
    *,
    failed_page_keys: Mapping[tuple[str, int], str],
    mm_provider_for_failed_pages: tuple[str, str] | None,
) -> None:
    if not newly_failed_pages:
        return
    resolved_provider_model = mm_provider_for_failed_pages
    if resolved_provider_model is None:
        fallback_mm_prov = (
            ctx.provider_pref
            if ctx.provider_pref in {"google_cloud", "gemini"}
            else (
                ctx.expected_mm_primary
                if ctx.expected_mm_primary in {"google_cloud", "gemini"}
                else None
            )
        )
        if fallback_mm_prov is not None:
            resolved_provider_model = (
                fallback_mm_prov,
                ctx.model_override or decision_client.DEFAULT_GOOGLE_MODEL,
            )
    if resolved_provider_model is None:
        return
    fp_prov, fp_model = resolved_provider_model
    for sid, pdf_page_idx in newly_failed_pages:
        state.pending_cache_writes.append(
            (
                "claim_multimodal",
                failed_page_keys[(sid, pdf_page_idx)],
                {
                    "audit_kind": "claim_multimodal",
                    "resolved_provider": fp_prov,
                    "resolved_model": fp_model,
                    "prompt_version": MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
                    "render_failed_pages": [f"{sid}:{pdf_page_idx}"],
                },
            )
        )


def _evaluate_prepared_visual_pages(
    ctx: GroundingRunContext,
    state: GroundingState,
    plan: VisualLanePlan,
    mm_missed_candidates: Sequence[GroundingCandidate],
    *,
    prepared_pages: Sequence[tuple[str, int]],
    attachment_parts: Sequence[tuple[str, bytes]],
    prepared_page_hashes: Mapping[tuple[str, int], str],
    mm_claim_keys: Mapping[str, str],
    mm_solo_429_retry_delay: float,
) -> tuple[str, str] | None:
    prepared_set = set(prepared_pages)
    visual_active = [
        cand
        for cand in mm_missed_candidates
        if any((vref.source_id, vref.pdf_page_idx) in prepared_set for vref in cand.visual_refs)
    ]
    if not visual_active:
        return None
    for cand in visual_active:
        state.visual_sentence_ids.add(cand.unit.sentence_id)
    fitted = _fit_multimodal_claim_envelope(
        ctx,
        plan,
        prepared_pages,
        visual_active,
        attachment_parts=attachment_parts,
        prepared_page_hashes=prepared_page_hashes,
    )
    if fitted is None:
        for cand in visual_active:
            state.statuses[cand.unit.sentence_id] = "skipped_provider_error"
        return None
    fitted_text, fitted_questions, fitted_slots, mm_is_full_budget, mm_slot_free_hashes = fitted
    remaining_mm_wall = ctx.wall_deadline_at - time.monotonic()
    if remaining_mm_wall <= 0.0:
        for sent_id in fitted_slots.values():
            state.statuses[sent_id] = "skipped_provider_error"
        return None
    mm_skipped: dict[str, str] = {}
    mm_failed_provs: set[str] = set()
    visual_tracker = decision_client.DecisionFallbackTracker()
    evaluated_mm = decision_client.evaluate_multimodal_decisions_with_meta(
        fitted_text,
        attachment_parts,
        fitted_questions,
        deadline_seconds=min(20.0, remaining_mm_wall),
        opt_in_gate="audit",
        diag_tool=MULTIMODAL_CLAIM_DIAG_TOOL,
        is_live=ctx.live_check,
        transport=ctx.transport,
        outcomes_out=ctx.outcomes_out,
        allow_partial=True,
        skipped_out=mm_skipped,
        exclude_providers=state.active_excluded,
        failed_providers_out=mm_failed_provs,
        fallback_tracker=visual_tracker,
        solo_429_retry_delay_seconds=mm_solo_429_retry_delay,
    )
    _models.record_lane_fallback(
        state,
        state.visual_fallback_tracker,
        visual_tracker,
        failed_providers=mm_failed_provs,
        failed_out=ctx.failed_providers_out,
    )
    return _models.record_claim_batch_verdicts(
        state,
        evaluated_mm,
        audit_kind="claim_multimodal",
        prompt_version=MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
        providers_used_out=state.visual_providers_used,
        slot_entries=[
            (cid, sent_id, mm_claim_keys[sent_id]) for cid, sent_id in fitted_slots.items()
        ],
        skipped=mm_skipped,
        is_full_budget=mm_is_full_budget,
        slot_free_hashes=mm_slot_free_hashes,
        include_patchwrite=False,
    )


def run_visual_lane(
    ctx: GroundingRunContext,
    state: GroundingState,
    *,
    chosen_priority_order: Sequence[GroundingCandidate],
    chosen: Sequence[GroundingCandidate],
    mm_solo_429_retry_delay: float,
) -> None:
    if ctx.verified_pdf_paths is None or ctx.page_visual_metrics is None:
        return
    plan = _candidates.select_visual_pages_and_candidates(chosen_priority_order, chosen)
    if plan is None:
        return

    mm_claim_keys, mm_missed_candidates, mm_cached_hits = _lookup_cached_visual_claims(
        ctx, state, plan
    )
    _surface_cached_visual_sentinel_warnings(ctx, state, plan, mm_cached_hits)
    failed_page_keys, known_failed_pages = _lookup_cached_failed_visual_pages(
        ctx, state, plan.selected_pages
    )
    if not mm_missed_candidates:
        return

    needed_page_set = {
        (vref.source_id, vref.pdf_page_idx)
        for cand in mm_missed_candidates
        for vref in cand.visual_refs
        if (vref.source_id, vref.pdf_page_idx) in plan.selected_page_set
        and (vref.source_id, vref.pdf_page_idx) not in known_failed_pages
    }
    prepared_pages, attachment_parts, prepared_page_hashes, newly_failed_pages = (
        _render_visual_pages(
            ctx,
            [p for p in plan.selected_pages if p in needed_page_set],
            ctx.verified_pdf_paths,
        )
    )
    for sid, pdf_page_idx in newly_failed_pages:
        state.render_failed_pages.append(f"{sid}:{pdf_page_idx}")
    mm_provider_for_failed_pages = (
        _evaluate_prepared_visual_pages(
            ctx,
            state,
            plan,
            mm_missed_candidates,
            prepared_pages=prepared_pages,
            attachment_parts=attachment_parts,
            prepared_page_hashes=prepared_page_hashes,
            mm_claim_keys=mm_claim_keys,
            mm_solo_429_retry_delay=mm_solo_429_retry_delay,
        )
        if prepared_pages and attachment_parts
        else None
    )
    _record_newly_failed_visual_pages(
        ctx,
        state,
        newly_failed_pages,
        failed_page_keys=failed_page_keys,
        mm_provider_for_failed_pages=mm_provider_for_failed_pages,
    )
