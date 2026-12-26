"""Phase 4 Text Lane and Visual Lane semantic claim-to-page grounding auditor."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from essay_writer.citations.pdf_visual import extract_pdf_page_visual_attachment
from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache, audit_common
from essay_writer.decisions import claim_audit_candidates as _candidates
from essay_writer.decisions import claim_audit_models as _models
from essay_writer.decisions import claim_audit_multimodal as _multimodal
from essay_writer.decisions import claim_audit_provenance as _provenance
from essay_writer.decisions import claim_audit_text_batch as _text_batch
from essay_writer.decisions import claim_audit_text_lane as _text_lane
from essay_writer.decisions import claim_audit_visual_lane as _visual_lane
from essay_writer.decisions.claim_audit_models import (
    DraftGroundingResult,
    GroundingRunContext,
    GroundingState,
)
from essay_writer.decisions.plan_audit import PlanContradictionCarryForward
from essay_writer.domain.claim_audit import SemanticAuditStatus, build_semantic_audit_coverage
from essay_writer.domain.ir import AssignmentContract, EvidenceCatalog, ManuscriptIR
from essay_writer.research import safe_url

CLAIM_AUDIT_PROMPT_VERSION = audit_cache.CLAIM_AUDIT_PROMPT_VERSION
MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION = audit_cache.MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION

TextLaneBatchProfile = _models.TextLaneBatchProfile
_GroundingCandidate = _models.GroundingCandidate
_GroundingTextAnchor = _models.GroundingTextAnchor
_GroundingVisualRef = _models.GroundingVisualRef

MAX_CLAIM_AUDIT_SENTENCES = _candidates.MAX_CLAIM_AUDIT_SENTENCES
MAX_EXPANDED_RANGE_CANDIDATES = _candidates.MAX_EXPANDED_RANGE_CANDIDATES
LOW_TEXT_PAGE_CHAR_THRESHOLD = _candidates.LOW_TEXT_PAGE_CHAR_THRESHOLD
VISUAL_IMAGE_AREA_RATIO_THRESHOLD = _candidates.VISUAL_IMAGE_AREA_RATIO_THRESHOLD
MAX_MULTIMODAL_AUDIT_PAGES = _candidates.MAX_MULTIMODAL_AUDIT_PAGES

GOOGLE_CLOUD_SOLO_MAX_CLAIMS_PER_BATCH = _text_lane.GOOGLE_CLOUD_SOLO_MAX_CLAIMS_PER_BATCH
GOOGLE_CLOUD_SOLO_PASSAGE_CHARS = _text_lane.GOOGLE_CLOUD_SOLO_PASSAGE_CHARS
GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS = _text_lane.GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS
TEXT_MICROBATCH_DEADLINE_SECONDS = _text_lane.TEXT_MICROBATCH_DEADLINE_SECONDS
resolve_text_lane_batch_profile = _text_lane.resolve_text_lane_batch_profile
_prepare_text_claim = _text_lane.prepare_text_claim

MULTIMODAL_CLAIM_DIAG_TOOL = _visual_lane.MULTIMODAL_CLAIM_DIAG_TOOL

CLAIM_CRITERIA = _text_batch.CLAIM_CRITERIA
CLAIM_REVERSAL_CRITERIA = _text_batch.CLAIM_REVERSAL_CRITERIA
CLAIM_SHRINK_BUDGETS = _text_batch.CLAIM_SHRINK_BUDGETS
_build_text_batch_envelope = _text_batch.build_text_batch_envelope
_pack_text_microbatches = _text_batch.pack_text_microbatches

MULTIMODAL_CLAIM_CRITERIA = _multimodal.MULTIMODAL_CLAIM_CRITERIA
MULTIMODAL_CLAIM_UNTRUSTED_INSTRUCTION = _multimodal.MULTIMODAL_CLAIM_UNTRUSTED_INSTRUCTION
PRECEDING_SENTENCE_MAX_CHARS = _multimodal.PRECEDING_SENTENCE_MAX_CHARS
_MULTIMODAL_SHRINK_BUDGETS = _multimodal.MULTIMODAL_SHRINK_BUDGETS
_build_failed_page_cache_key = _multimodal.build_failed_page_cache_key
_build_multimodal_claim_envelope = _multimodal.build_multimodal_claim_envelope
_build_per_claim_cache_key = _multimodal.build_per_claim_cache_key
_build_sentinel_cache_key = _multimodal.build_sentinel_cache_key
_is_cached_sentinel_flagged = _multimodal.is_cached_sentinel_flagged
_lookup_page_visual_entry = _multimodal.lookup_page_visual_entry
_scrub_preceding_sentence = _multimodal.scrub_preceding_sentence
_status_for_missing_answer = _multimodal.status_for_missing_answer

CLAIM_MIN_PASSAGE_CHARS: Final[int] = 400
CLAIM_GROUNDING_WALL_CLOCK_SECONDS: Final[float] = 25.0
REVERSAL_PROMOTION_THRESHOLD: Final[float] = 0.70


def _resolve_wall_clock_deadline(wall_clock_seconds: float) -> float:
    started = time.monotonic()
    effective_wall_clock = (
        float(wall_clock_seconds)
        if (
            not isinstance(wall_clock_seconds, bool)
            and isinstance(wall_clock_seconds, (int, float))
            and math.isfinite(wall_clock_seconds)
            and wall_clock_seconds > 0.0
        )
        else CLAIM_GROUNDING_WALL_CLOCK_SECONDS
    )
    return started + effective_wall_clock


def _empty_grounding_result(
    statuses: Mapping[str, SemanticAuditStatus],
    eligible_sids: Sequence[str],
) -> DraftGroundingResult:
    return DraftGroundingResult(
        verdicts={},
        statuses=statuses,
        coverage=build_semantic_audit_coverage(statuses, eligible_sentence_ids=eligible_sids),
    )


def _build_grounding_result(
    state: GroundingState,
    eligible_sids: Sequence[str],
) -> DraftGroundingResult:
    fallback_hint = state.fallback_tracker.build_hint()
    return DraftGroundingResult(
        verdicts=state.verdicts,
        statuses=state.statuses,
        coverage=build_semantic_audit_coverage(state.statuses, eligible_sentence_ids=eligible_sids),
        visual_sentence_ids=frozenset(state.visual_sentence_ids),
        text_sentence_ids=frozenset(state.text_sentence_ids),
        render_failed_pages=tuple(sorted(set(state.render_failed_pages))),
        advisory_flags=MappingProxyType(state.advisory_flags),
        untrusted_source_warnings=tuple(sorted(state.untrusted_source_warnings)),
        decision_fallback=MappingProxyType(fallback_hint) if fallback_hint is not None else None,
    )


def audit_draft_grounding(
    essay_id: str,
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None = None,
    evidence: EvidenceCatalog | None = None,
    source_texts_by_id: Mapping[str, str] | None = None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None = None,
    audit_items: Sequence[Mapping[str, Any]] | None = None,
    verified_pdf_paths: Mapping[str, Path] | None = None,
    page_visual_metrics: _multimodal.PageVisualMetrics | None = None,
    unresolved_plan_contradictions: PlanContradictionCarryForward | None = None,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]] = (),
    cache_dir: Path | None = None,
    is_archived: bool = False,
    is_live: Callable[[], bool] | None = None,
    transport: safe_url.Transport | None = None,
    outcomes_out: list[str] | None = None,
    exclude_providers: Collection[str] = (),
    failed_providers_out: set[str] | None = None,
    enable_visual_lane: bool = True,
    enable_text_lane: bool = True,
    wall_clock_seconds: float = CLAIM_GROUNDING_WALL_CLOCK_SECONDS,
) -> DraftGroundingResult:
    """Unified Two-Lane Claim Grounding orchestrator (Visual Lane first, then disjoint Text Lane).

    Resolves Visual Lane PDF slices / RGB Sub-filtered PNGs first so mixed text+visual sentences
    route exclusively to the Visual Lane (with sibling text passages bundled) while remaining
    sentences route to the Text Lane via greedy source-affinity micro-batching (up to 60
    sentences, ``>= 400``-char passage floor, capped concurrency, and bounded wall-clock
    ceiling) backed by a per-claim ``schema_version: 2`` LRU cache.
    """
    wall_deadline_at = _resolve_wall_clock_deadline(wall_clock_seconds)
    eligible_entries = _candidates.collect_eligible_sentences(manuscript)
    if not eligible_entries:
        return _empty_grounding_result({}, ())

    eligible_sids = [entry.unit.sentence_id for entry in eligible_entries]
    statuses: dict[str, SemanticAuditStatus] = {}
    live_check, expected_primary, expected_mm_primary = audit_common.resolve_audit_gate(is_live)
    if expected_primary is None or evidence is None or not evidence.records:
        for sid in eligible_sids:
            statuses[sid] = "skipped_unopted"
        return _empty_grounding_result(statuses, eligible_sids)

    active_excluded = set(exclude_providers)
    initial_active_providers = decision_client.active_decision_providers(
        exclude_providers=active_excluded
    )
    mm_solo_429_retry_delay = (
        GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS
        if initial_active_providers == ("google_cloud",)
        else 0.0
    )
    gemini_visual_eligible = (
        enable_visual_lane
        and bool(verified_pdf_paths)
        and bool(page_visual_metrics)
        and decision_client.has_gemini_audit_provider(exclude_providers=active_excluded)
    )
    auditable_candidates = _candidates.build_grounding_candidates(
        eligible_entries,
        evidence=evidence,
        source_texts_by_id=source_texts_by_id,
        page_maps_by_source_id=page_maps_by_source_id,
        verified_pdf_paths=verified_pdf_paths,
        page_visual_metrics=page_visual_metrics,
        unresolved_plan_contradictions=unresolved_plan_contradictions,
        det_priority=_candidates.priority_sentence_set(audit_items),
        enable_text_lane=enable_text_lane,
        gemini_visual_eligible=gemini_visual_eligible,
        statuses=statuses,
    )
    if not auditable_candidates:
        return _empty_grounding_result(statuses, eligible_sids)

    chosen_priority_order, chosen = _candidates.prioritize_and_cap_candidates(
        auditable_candidates, statuses
    )
    provider_pref = decision_client.decision_provider_preference()
    model_override = decision_client.decision_model_override() or ""
    resolved_dir = audit_cache.resolve_cache_dir(essay_id, cache_dir)
    ctx = GroundingRunContext(
        essay_id=essay_id,
        evidence=evidence,
        source_texts_by_id=source_texts_by_id,
        page_maps_by_source_id=page_maps_by_source_id,
        verified_pdf_paths=verified_pdf_paths,
        page_visual_metrics=page_visual_metrics,
        cited_file_fingerprints=cited_file_fingerprints,
        resolved_dir=resolved_dir,
        disk_snapshot=audit_cache.read_disk_cache(resolved_dir),
        provider_pref=provider_pref,
        model_override=model_override,
        expected_primary=expected_primary,
        expected_mm_primary=expected_mm_primary,
        live_check=live_check,
        transport=transport,
        outcomes_out=outcomes_out,
        failed_providers_out=failed_providers_out,
        wall_deadline_at=wall_deadline_at,
        extract_visual_attachment=extract_pdf_page_visual_attachment,
        pack_text_microbatches=_pack_text_microbatches,
        claim_shrink_budgets=CLAIM_SHRINK_BUDGETS,
        multimodal_shrink_budgets=_MULTIMODAL_SHRINK_BUDGETS,
    )
    state = GroundingState(statuses=statuses, active_excluded=active_excluded)

    if gemini_visual_eligible:
        _visual_lane.run_visual_lane(
            ctx,
            state,
            chosen_priority_order=chosen_priority_order,
            chosen=chosen,
            mm_solo_429_retry_delay=mm_solo_429_retry_delay,
        )
    _text_lane.run_text_lane(ctx, state, chosen=chosen, enable_text_lane=enable_text_lane)

    if state.pending_cache_writes or state.pending_sentinel_writes:
        audit_cache.cache_store_many(
            resolved_dir,
            essay_id,
            state.pending_cache_writes,
            sentinel_items=state.pending_sentinel_writes,
            provider_preference=provider_pref,
            expected_primary_provider=expected_primary,
            expected_multimodal_primary_provider=expected_mm_primary,
            force_memory_only=bool(is_archived),
        )
    _provenance.record_grounding_provenance(
        essay_id=essay_id,
        manuscript=manuscript,
        cache_dir=cache_dir,
        resolved_dir=resolved_dir,
        is_archived=is_archived,
        statuses=state.statuses,
        visual_sentence_ids=state.visual_sentence_ids,
        untrusted_source_warnings=state.untrusted_source_warnings,
        quarantined_sentence_ids=state.quarantined_sentence_ids,
        visual_providers_used=state.visual_providers_used,
        text_providers_used=state.text_providers_used,
        visual_fallback_tracker=state.visual_fallback_tracker,
        text_fallback_tracker=state.text_fallback_tracker,
    )
    return _build_grounding_result(state, eligible_sids)


def audit_draft_claims(
    essay_id: str,
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None = None,
    evidence: EvidenceCatalog | None = None,
    source_texts_by_id: Mapping[str, str] | None = None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None = None,
    audit_items: Sequence[Mapping[str, Any]] | None = None,
    unresolved_plan_contradictions: PlanContradictionCarryForward | None = None,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]] = (),
    cache_dir: Path | None = None,
    is_archived: bool = False,
    is_live: Callable[[], bool] | None = None,
    transport: safe_url.Transport | None = None,
    outcomes_out: list[str] | None = None,
    exclude_providers: Collection[str] = (),
    failed_providers_out: set[str] | None = None,
) -> dict[str, str] | None:
    """Text-lane wrapper over ``audit_draft_grounding`` returning ``{sentence_id: label}`` or ``None``."""
    result = audit_draft_grounding(
        essay_id,
        manuscript,
        contract=contract,
        evidence=evidence,
        source_texts_by_id=source_texts_by_id,
        page_maps_by_source_id=page_maps_by_source_id,
        audit_items=audit_items,
        unresolved_plan_contradictions=unresolved_plan_contradictions,
        cited_file_fingerprints=cited_file_fingerprints,
        cache_dir=cache_dir,
        is_archived=is_archived,
        is_live=is_live,
        transport=transport,
        outcomes_out=outcomes_out,
        exclude_providers=exclude_providers,
        failed_providers_out=failed_providers_out,
        enable_visual_lane=False,
        enable_text_lane=True,
    )
    return dict(result.verdicts) if result.verdicts else None


def audit_draft_claims_multimodal(
    essay_id: str,
    manuscript: ManuscriptIR,
    *,
    contract: AssignmentContract | None = None,
    evidence: EvidenceCatalog | None = None,
    audit_items: Sequence[Mapping[str, Any]] | None = None,
    verified_pdf_paths: Mapping[str, Path] | None = None,
    page_index_maps: _multimodal.PageVisualMetrics | None = None,
    unresolved_plan_contradictions: PlanContradictionCarryForward | None = None,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]] = (),
    cache_dir: Path | None = None,
    is_archived: bool = False,
    is_live: Callable[[], bool] | None = None,
    transport: safe_url.Transport | None = None,
    outcomes_out: list[str] | None = None,
    exclude_providers: Collection[str] = (),
    failed_providers_out: set[str] | None = None,
) -> dict[str, str] | None:
    """Visual-lane wrapper over ``audit_draft_grounding`` returning ``{sentence_id: label}`` or ``None``."""
    result = audit_draft_grounding(
        essay_id,
        manuscript,
        contract=contract,
        evidence=evidence,
        audit_items=audit_items,
        verified_pdf_paths=verified_pdf_paths,
        page_visual_metrics=page_index_maps,
        unresolved_plan_contradictions=unresolved_plan_contradictions,
        cited_file_fingerprints=cited_file_fingerprints,
        cache_dir=cache_dir,
        is_archived=is_archived,
        is_live=is_live,
        transport=transport,
        outcomes_out=outcomes_out,
        exclude_providers=exclude_providers,
        failed_providers_out=failed_providers_out,
        enable_visual_lane=True,
        enable_text_lane=False,
    )
    return dict(result.verdicts) if result.verdicts else None
