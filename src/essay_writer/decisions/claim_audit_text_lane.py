"""Phase 4 Text Lane profile resolution, claim prep, cache lookup, and micro-batch execution."""

from __future__ import annotations

import concurrent.futures
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Final, Literal

from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache, audit_common
from essay_writer.decisions import claim_audit_models as _models
from essay_writer.decisions import claim_audit_text_batch as _text_batch
from essay_writer.decisions.audit_cache import CLAIM_AUDIT_PROMPT_VERSION
from essay_writer.decisions.claim_audit_models import (
    GroundingCandidate,
    GroundingRunContext,
    GroundingState,
    TextLaneBatchProfile,
)
from essay_writer.domain.ir import EvidenceCatalog
from essay_writer.domain.manuscript_codec import strip_citation_markers

GOOGLE_CLOUD_SOLO_MAX_CLAIMS_PER_BATCH: Final[int] = 12
GOOGLE_CLOUD_SOLO_PASSAGE_CHARS: Final[int] = _text_batch.MAX_TEXT_MICROBATCH_PASSAGE_CHARS
GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS: Final[float] = 1.0
TEXT_MICROBATCH_DEADLINE_SECONDS: Final[float] = 8.0


def resolve_text_lane_batch_profile(
    active_providers: Sequence[str],
    *,
    enforce_or_cap: bool,
) -> TextLaneBatchProfile:
    """Select Phase 4 Text Lane batching/concurrency dynamically from active providers."""
    if not active_providers:
        return TextLaneBatchProfile(mode="none")
    primary = active_providers[0]
    if primary == "google_cloud":
        if len(active_providers) > 1:
            return TextLaneBatchProfile(mode="google_cloud_with_backup")
        return TextLaneBatchProfile(
            mode="google_cloud_solo",
            max_claims_per_batch=GOOGLE_CLOUD_SOLO_MAX_CLAIMS_PER_BATCH,
            max_passage_chars_per_batch=GOOGLE_CLOUD_SOLO_PASSAGE_CHARS,
            solo_429_retry_delay_seconds=GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS,
        )
    mode: Literal["google_ai_studio", "typesafe", "openrouter"] = (
        "typesafe"
        if primary == "typesafe"
        else ("openrouter" if primary == "openrouter" else "google_ai_studio")
    )
    return TextLaneBatchProfile(mode=mode, max_workers=1 if enforce_or_cap else 2)


def prepare_text_claim(
    cand: GroundingCandidate,
    *,
    evidence: EvidenceCatalog,
    source_texts_by_id: Mapping[str, str] | None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]],
    provider_preference: str,
    model_override: str,
    page_text_cache: dict[tuple[str, str], str],
    claim_shrink_budgets: Sequence[tuple[int, int]] = _text_batch.CLAIM_SHRINK_BUDGETS,
) -> _text_batch.PreparedTextClaim | None:
    prose_only = strip_citation_markers(cand.unit.text)
    refs: list[_text_batch.PreparedTextRef] = []
    source_ids: list[str] = []
    seen_sids: set[str] = set()
    ref_index_by_key: dict[tuple[str, tuple[str, ...], str], int] = {}

    for t_anchor in cand.text_anchors:
        source_id = t_anchor.source_id
        if evidence.get(source_id) is None:
            continue
        matched_tokens, ref_page_texts, fallback_passage = (
            audit_common.resolve_page_texts_and_fallback(
                source_id,
                t_anchor.selected_tokens,
                query_text=prose_only,
                raw_page=t_anchor.raw_page,
                source_texts_by_id=source_texts_by_id,
                page_maps_by_source_id=page_maps_by_source_id,
                page_text_cache=page_text_cache,
            )
        )
        added = _models.append_or_merge_text_ref(
            refs,
            ref_index_by_key,
            source_id=source_id,
            matched_tokens=matched_tokens,
            page_texts=ref_page_texts,
            fallback_passage=fallback_passage,
            is_secondary=t_anchor.is_secondary,
        )
        if added and source_id not in seen_sids:
            seen_sids.add(source_id)
            source_ids.append(source_id)

    if not refs or not source_ids:
        return None

    local_sid_to_slot = {sid: f"src{idx:02d}" for idx, sid in enumerate(source_ids, start=1)}
    cache_key, preceding_sentence = _models.build_slotted_claim_cache_key(
        cand,
        audit_kind="claim",
        prompt_version=CLAIM_AUDIT_PROMPT_VERSION,
        local_sid_to_slot=local_sid_to_slot,
        refs=refs,
        evidence=evidence,
        cited_file_fingerprints=cited_file_fingerprints,
        provider_preference=provider_preference,
        model_override=model_override,
        sentence_limit=claim_shrink_budgets[0][0],
        page_limit=claim_shrink_budgets[0][1],
    )
    return _text_batch.PreparedTextClaim(
        cand=cand,
        refs=tuple(refs),
        source_ids=tuple(source_ids),
        preceding_sentence=preceding_sentence,
        cache_key=cache_key,
    )


def _partition_text_lane_candidates(
    chosen: Sequence[GroundingCandidate],
    state: GroundingState,
    *,
    enable_text_lane: bool,
) -> list[GroundingCandidate]:
    text_active: list[GroundingCandidate] = []
    for cand in chosen:
        if cand.unit.sentence_id in state.visual_sentence_ids:
            continue
        if enable_text_lane and cand.text_anchors:
            text_active.append(cand)
            state.text_sentence_ids.add(cand.unit.sentence_id)
        else:
            state.statuses[cand.unit.sentence_id] = "skipped_no_source_text"
    return text_active


def _lookup_cached_text_claims(
    ctx: GroundingRunContext,
    state: GroundingState,
    text_active: Sequence[GroundingCandidate],
) -> tuple[
    list[_text_batch.PreparedTextClaim], list[tuple[_text_batch.PreparedTextClaim, str, str]]
]:
    page_text_cache: dict[tuple[str, str], str] = {}
    missed_claims: list[_text_batch.PreparedTextClaim] = []
    text_cached_hits: list[tuple[_text_batch.PreparedTextClaim, str, str]] = []
    for cand in text_active:
        prepared = prepare_text_claim(
            cand,
            evidence=ctx.evidence,
            source_texts_by_id=ctx.source_texts_by_id,
            page_maps_by_source_id=ctx.page_maps_by_source_id,
            cited_file_fingerprints=ctx.cited_file_fingerprints,
            provider_preference=ctx.provider_pref,
            model_override=ctx.model_override,
            page_text_cache=page_text_cache,
            claim_shrink_budgets=ctx.claim_shrink_budgets,
        )
        if prepared is None:
            state.statuses[cand.unit.sentence_id] = "skipped_no_source_text"
            continue
        hit_pm = _models.lookup_single_claim_hit(
            ctx,
            state,
            sent_id=cand.unit.sentence_id,
            cache_key=prepared.cache_key,
            audit_kind="claim",
        )
        if hit_pm is not None:
            text_cached_hits.append((prepared, hit_pm[0], hit_pm[1]))
        else:
            missed_claims.append(prepared)
    return missed_claims, text_cached_hits


def _surface_cached_text_sentinel_warnings(
    ctx: GroundingRunContext,
    state: GroundingState,
    text_cached_hits: Sequence[tuple[_text_batch.PreparedTextClaim, str, str]],
    *,
    batch_profile: TextLaneBatchProfile,
) -> None:
    if not text_cached_hits or not audit_cache.has_any_flagged_sentinel_in_snapshot(
        ctx.disk_snapshot,
        ctx.resolved_dir,
        audit_kind="claim",
        provider_preference=ctx.provider_pref,
        expected_primary_provider=ctx.expected_primary,
    ):
        return

    hits_by_pm: dict[tuple[str, str], list[_text_batch.PreparedTextClaim]] = {}
    for prep_hit, h_prov, h_model in text_cached_hits:
        hits_by_pm.setdefault((h_prov, h_model), []).append(prep_hit)

    for (h_prov, h_model), pm_items in hits_by_pm.items():
        candidate_groups: list[tuple[str, list[_text_batch.PreparedTextClaim]]] = []
        for p_batch in ctx.pack_text_microbatches(
            pm_items,
            max_claims_per_batch=batch_profile.max_claims_per_batch,
            max_passage_chars_per_batch=batch_profile.max_passage_chars_per_batch,
            max_batches=_text_batch.MAX_TEXT_MICROBATCHES,
        ):
            b_sids = {sid for it in p_batch for sid in it.source_ids}
            if len(b_sids) == 1:
                candidate_groups.append((next(iter(b_sids)), p_batch))
        by_single_sid: dict[str, list[_text_batch.PreparedTextClaim]] = {}
        for it in pm_items:
            if len(it.source_ids) == 1:
                sid0 = it.source_ids[0]
                by_single_sid.setdefault(sid0, []).append(it)
                candidate_groups.append((sid0, [it]))
        for sid0, sid_items in by_single_sid.items():
            if len(sid_items) > 1:
                candidate_groups.append((sid0, sid_items))
        for sid0, grp in candidate_groups:
            if sid0 in state.untrusted_source_warnings:
                continue
            grp_hashes: dict[str, str] = {}
            _text_batch.build_text_batch_envelope(
                grp,
                ctx.evidence,
                sentence_limit=ctx.claim_shrink_budgets[0][0],
                page_limit=ctx.claim_shrink_budgets[0][1],
                slot_free_hashes_out=grp_hashes,
            )
            _models.record_cached_sentinel_warning_if_flagged(
                ctx,
                state,
                resolved_provider=h_prov,
                resolved_model=h_model,
                source_id=sid0,
                slot_free_hashes=grp_hashes,
                audit_kind="claim",
            )


def _execute_text_microbatches(
    ctx: GroundingRunContext,
    state: GroundingState,
    ready_batches: Sequence[_text_batch.ReadyTextBatch],
    *,
    batch_profile: TextLaneBatchProfile,
) -> list[_text_batch.TextBatchOutcome]:
    state_lock = threading.Lock()
    all_failed_provs: set[str] = set()

    def _run_text_batch(ready_batch: _text_batch.ReadyTextBatch) -> _text_batch.TextBatchOutcome:
        remaining_wall = ctx.wall_deadline_at - time.monotonic()
        if remaining_wall <= 0.0:
            return _text_batch.TextBatchOutcome(batch=ready_batch, evaluated=None, skipped={})
        with state_lock:
            excluded_snapshot = frozenset(state.active_excluded)
        active_for_batch = decision_client.active_decision_providers(
            exclude_providers=excluded_snapshot
        )
        if not active_for_batch:
            with state_lock:
                state.text_fallback_tracker.record_local_fallback()
                state.fallback_tracker.record_local_fallback()
            return _text_batch.TextBatchOutcome(batch=ready_batch, evaluated=None, skipped={})

        batch_deadline = min(TEXT_MICROBATCH_DEADLINE_SECONDS, remaining_wall)
        batch_skipped: dict[str, str] = {}
        batch_failed_provs: set[str] = set()
        batch_outcomes: list[str] = []
        batch_tracker = decision_client.DecisionFallbackTracker()
        batch_retry_delay = (
            batch_profile.solo_429_retry_delay_seconds
            if active_for_batch == ("google_cloud",)
            else 0.0
        )
        evaluated = decision_client.evaluate_decisions_with_meta(
            ready_batch.input_text,
            ready_batch.questions,
            deadline_seconds=batch_deadline,
            opt_in_gate="audit",
            diag_tool=_text_batch.CLAIM_DIAG_TOOL,
            is_live=ctx.live_check,
            transport=ctx.transport,
            outcomes_out=batch_outcomes,
            allow_partial=True,
            skipped_out=batch_skipped,
            exclude_providers=excluded_snapshot,
            failed_providers_out=batch_failed_provs,
            fallback_tracker=batch_tracker,
            solo_429_retry_delay_seconds=batch_retry_delay,
        )
        with state_lock:
            _models.record_lane_fallback(
                state,
                state.text_fallback_tracker,
                batch_tracker,
                failed_providers=batch_failed_provs,
                failed_out=all_failed_provs,
            )
            if batch_outcomes and ctx.outcomes_out is not None:
                ctx.outcomes_out.extend(batch_outcomes)
        return _text_batch.TextBatchOutcome(
            batch=ready_batch,
            evaluated=evaluated,
            skipped=batch_skipped,
        )

    batch_outcomes_list: list[_text_batch.TextBatchOutcome] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=batch_profile.max_workers) as pool:
        futures = [pool.submit(_run_text_batch, rb) for rb in ready_batches]
        for fut in futures:
            batch_outcomes_list.append(fut.result())

    if all_failed_provs and ctx.failed_providers_out is not None:
        ctx.failed_providers_out.update(all_failed_provs)
    return batch_outcomes_list


def run_text_lane(
    ctx: GroundingRunContext,
    state: GroundingState,
    *,
    chosen: Sequence[GroundingCandidate],
    enable_text_lane: bool,
) -> None:
    text_active = _partition_text_lane_candidates(chosen, state, enable_text_lane=enable_text_lane)
    if not enable_text_lane or not text_active:
        return

    missed_claims, text_cached_hits = _lookup_cached_text_claims(ctx, state, text_active)
    text_active_providers = decision_client.active_decision_providers(
        exclude_providers=state.active_excluded
    )
    enforce_or_cap = decision_client.should_enforce_openrouter_token_cap(
        exclude_providers=state.active_excluded
    )
    batch_profile = resolve_text_lane_batch_profile(
        text_active_providers,
        enforce_or_cap=enforce_or_cap,
    )
    _surface_cached_text_sentinel_warnings(
        ctx, state, text_cached_hits, batch_profile=batch_profile
    )
    if not missed_claims:
        return
    if not text_active_providers:
        excluded_tracker = decision_client.DecisionFallbackTracker()
        decision_client.record_session_excluded_fallback(
            excluded_tracker,
            exclude_providers=state.active_excluded,
            failed_providers_out=ctx.failed_providers_out,
        )
        _models.record_lane_fallback(state, state.text_fallback_tracker, excluded_tracker)
        for item in missed_claims:
            state.statuses[item.cand.unit.sentence_id] = "skipped_provider_error"
        return

    packed_batches = ctx.pack_text_microbatches(
        missed_claims,
        max_claims_per_batch=batch_profile.max_claims_per_batch,
        max_passage_chars_per_batch=batch_profile.max_passage_chars_per_batch,
        max_batches=_text_batch.MAX_TEXT_MICROBATCHES,
    )
    ready_batches = _text_batch.fit_or_split_text_batches(
        packed_batches,
        ctx.evidence,
        enforce_or_cap=enforce_or_cap,
        statuses=state.statuses,
        shrink_budgets=ctx.claim_shrink_budgets,
    )
    if not ready_batches:
        return

    for outcome in _execute_text_microbatches(
        ctx, state, ready_batches, batch_profile=batch_profile
    ):
        _models.record_claim_batch_verdicts(
            state,
            outcome.evaluated,
            audit_kind="claim",
            prompt_version=CLAIM_AUDIT_PROMPT_VERSION,
            providers_used_out=state.text_providers_used,
            slot_entries=[
                (cid, item.cand.unit.sentence_id, item.cache_key)
                for cid, item in outcome.batch.slot_to_item.items()
            ],
            skipped=outcome.skipped,
            is_full_budget=outcome.batch.is_full_budget,
            slot_free_hashes=outcome.batch.source_slot_free_hashes,
            include_patchwrite=True,
        )
