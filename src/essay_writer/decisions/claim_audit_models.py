"""Shared models, run state, cache-key helpers, and verdict recording for claim grounding."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache, audit_common
from essay_writer.decisions import claim_audit_multimodal as _multimodal
from essay_writer.decisions import claim_audit_text_batch as _text_batch
from essay_writer.decisions.audit_cache import AuditKind, scrub_audit_text
from essay_writer.domain.claim_audit import (
    ClaimVerdictLabel,
    SemanticAuditStatus,
    reduce_claim_advisory_flags,
    reduce_claim_grounding_answer,
)
from essay_writer.domain.ir import EvidenceCatalog, SentenceUnit
from essay_writer.domain.manuscript_codec import replace_citation_markers_with_slots
from essay_writer.research import safe_url


@dataclass(frozen=True, slots=True)
class DraftGroundingResult:
    """Unified Two-Lane Claim Grounding outcome (strictly qualitative labels and integer counts)."""

    verdicts: Mapping[str, ClaimVerdictLabel]
    statuses: Mapping[str, SemanticAuditStatus]
    coverage: Mapping[str, Any]
    visual_sentence_ids: frozenset[str] = frozenset()
    text_sentence_ids: frozenset[str] = frozenset()
    render_failed_pages: tuple[str, ...] = ()
    advisory_flags: Mapping[str, tuple[str, ...]] = MappingProxyType({})
    untrusted_source_warnings: tuple[str, ...] = ()
    decision_fallback: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class TextLaneBatchProfile:
    """Provider-aware Phase 4 Text Lane packing, concurrency, and 429 retry profile."""

    mode: Literal[
        "google_ai_studio",
        "typesafe",
        "openrouter",
        "google_cloud_with_backup",
        "google_cloud_solo",
        "none",
    ]
    max_claims_per_batch: int = _text_batch.MAX_TEXT_MICROBATCH_CLAIMS
    max_passage_chars_per_batch: int = _text_batch.MAX_TEXT_MICROBATCH_PASSAGE_CHARS
    max_workers: int = 1
    solo_429_retry_delay_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class GroundingTextAnchor:
    source_id: str
    raw_page: str | None
    selected_tokens: tuple[str, ...]
    is_secondary: bool = False


@dataclass(frozen=True, slots=True)
class GroundingVisualRef:
    source_id: str
    token: str
    pdf_page_idx: int
    is_secondary: bool = False


@dataclass(frozen=True, slots=True)
class GroundingCandidate:
    order_idx: int
    section_id: str
    unit: SentenceUnit
    preceding_text: str | None
    text_anchors: tuple[GroundingTextAnchor, ...]
    visual_refs: tuple[GroundingVisualRef, ...]
    priority_tier: int
    anchor_secondary_flags: tuple[tuple[str, str, bool], ...] = ()


@dataclass(frozen=True, slots=True)
class EligibleSentence:
    order_idx: int
    section_id: str
    unit: SentenceUnit
    preceding_text: str | None
    anchors: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class GroundingRunContext:
    essay_id: str
    evidence: EvidenceCatalog
    source_texts_by_id: Mapping[str, str] | None
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None
    verified_pdf_paths: Mapping[str, Path] | None
    page_visual_metrics: _multimodal.PageVisualMetrics | None
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]]
    resolved_dir: Path
    disk_snapshot: Any
    provider_pref: str
    model_override: str
    expected_primary: str
    expected_mm_primary: str | None
    live_check: Callable[[], bool]
    transport: safe_url.Transport | None
    outcomes_out: list[str] | None
    failed_providers_out: set[str] | None
    wall_deadline_at: float
    extract_visual_attachment: Callable[..., tuple[str, bytes] | None]
    pack_text_microbatches: Callable[..., list[list[_text_batch.PreparedTextClaim]]] = (
        _text_batch.pack_text_microbatches
    )
    claim_shrink_budgets: Sequence[tuple[int, int]] = _text_batch.CLAIM_SHRINK_BUDGETS
    multimodal_shrink_budgets: Sequence[tuple[int, int]] = _multimodal.MULTIMODAL_SHRINK_BUDGETS


@dataclass(slots=True)
class GroundingState:
    statuses: dict[str, SemanticAuditStatus]
    active_excluded: set[str]
    verdicts: dict[str, ClaimVerdictLabel] = field(default_factory=dict)
    advisory_flags: dict[str, tuple[str, ...]] = field(default_factory=dict)
    visual_sentence_ids: set[str] = field(default_factory=set)
    text_sentence_ids: set[str] = field(default_factory=set)
    render_failed_pages: list[str] = field(default_factory=list)
    untrusted_source_warnings: set[str] = field(default_factory=set)
    quarantined_sentence_ids: set[str] = field(default_factory=set)
    pending_cache_writes: list[tuple[AuditKind, str, dict[str, Any]]] = field(default_factory=list)
    pending_sentinel_writes: list[
        tuple[Literal["claim", "claim_multimodal"], str, dict[str, Any]]
    ] = field(default_factory=list)
    fallback_tracker: decision_client.DecisionFallbackTracker = field(
        default_factory=decision_client.DecisionFallbackTracker
    )
    text_fallback_tracker: decision_client.DecisionFallbackTracker = field(
        default_factory=decision_client.DecisionFallbackTracker
    )
    visual_fallback_tracker: decision_client.DecisionFallbackTracker = field(
        default_factory=decision_client.DecisionFallbackTracker
    )
    text_providers_used: list[dict[str, str]] = field(default_factory=list)
    visual_providers_used: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class VisualLanePlan:
    selected_pages: tuple[tuple[str, int], ...]
    selected_page_set: set[tuple[str, int]]
    page_tokens_by_pair: dict[tuple[str, int], set[str]]
    visual_candidates: list[GroundingCandidate]


def _resolve_source_passage_hashes(
    refs: Sequence[_text_batch.PreparedTextRef],
    *,
    local_sid_to_slot: Mapping[str, str],
    evidence: EvidenceCatalog,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]],
    max_page_chars: int,
) -> list[str]:
    hashes: list[str] = []
    for ref in refs:
        rec = evidence.get(ref.source_id)
        title_scrubbed, year_safe, authors_scrubbed = _text_batch.scrub_source_metadata(rec)
        base: list[object] = [
            local_sid_to_slot.get(ref.source_id, ""),
            title_scrubbed,
            year_safe,
            authors_scrubbed,
            [ref.has_direct_anchor, ref.has_secondary_anchor],
            rec.file_sha256 if rec is not None else "",
            audit_cache.normalize_fingerprints(cited_file_fingerprints, {ref.source_id}),
        ]
        if ref.matched_tokens:
            for tok in ref.matched_tokens:
                clean_page = scrub_audit_text(ref.page_texts.get(tok, ""), max_chars=max_page_chars)
                hashes.append(audit_cache.sha256_canonical([*base, "page", tok, clean_page]))
        elif ref.fallback_passage:
            clean_pass = scrub_audit_text(ref.fallback_passage, max_chars=max_page_chars)
            hashes.append(audit_cache.sha256_canonical([*base, "excerpt", clean_pass]))
        else:
            hashes.append(audit_cache.sha256_canonical([*base, "meta_only"]))
    hashes.sort()
    return hashes


def append_or_merge_text_ref(
    refs: list[_text_batch.PreparedTextRef],
    ref_index_by_key: dict[tuple[str, tuple[str, ...], str], int],
    *,
    source_id: str,
    matched_tokens: Sequence[str],
    page_texts: Mapping[str, str],
    fallback_passage: str,
    is_secondary: bool,
) -> bool:
    tokens_tuple = tuple(matched_tokens)
    ref_key = (source_id, tokens_tuple, "" if tokens_tuple else fallback_passage)
    existing_idx = ref_index_by_key.get(ref_key)
    if existing_idx is not None:
        prev_ref = refs[existing_idx]
        refs[existing_idx] = _text_batch.PreparedTextRef(
            source_id=prev_ref.source_id,
            matched_tokens=prev_ref.matched_tokens,
            page_texts=prev_ref.page_texts,
            fallback_passage=prev_ref.fallback_passage,
            has_direct_anchor=prev_ref.has_direct_anchor or (not is_secondary),
            has_secondary_anchor=prev_ref.has_secondary_anchor or is_secondary,
        )
        return False
    ref_index_by_key[ref_key] = len(refs)
    refs.append(
        _text_batch.PreparedTextRef(
            source_id=source_id,
            matched_tokens=tokens_tuple,
            page_texts=page_texts,
            fallback_passage=fallback_passage,
            has_direct_anchor=not is_secondary,
            has_secondary_anchor=is_secondary,
        )
    )
    return True


def build_slotted_claim_cache_key(
    cand: GroundingCandidate,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    prompt_version: str,
    local_sid_to_slot: Mapping[str, str],
    refs: Sequence[_text_batch.PreparedTextRef],
    evidence: EvidenceCatalog,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]],
    provider_preference: str,
    model_override: str,
    sentence_limit: int,
    page_limit: int,
    sorted_rendered_page_sha256s: Sequence[str] = (),
) -> tuple[str, str]:
    normalized_sentence = _text_batch.scrub_slotted_sentence(
        replace_citation_markers_with_slots(cand.unit.text, local_sid_to_slot, mark_secondary=True),
        max_chars=sentence_limit,
    )
    preceding_sentence = _multimodal.scrub_preceding_sentence(cand.preceding_text)
    sorted_passage_hashes = _resolve_source_passage_hashes(
        refs,
        local_sid_to_slot=local_sid_to_slot,
        evidence=evidence,
        cited_file_fingerprints=cited_file_fingerprints,
        max_page_chars=page_limit,
    )
    cache_key = _multimodal.build_per_claim_cache_key(
        audit_kind=audit_kind,
        prompt_version=prompt_version,
        provider_preference=provider_preference,
        model_override=model_override,
        normalized_sentence_with_slots=normalized_sentence,
        preceding_sentence=preceding_sentence,
        sorted_cited_passage_hashes=sorted_passage_hashes,
        sorted_rendered_page_sha256s=sorted_rendered_page_sha256s,
        unit_origin=cand.unit.origin,
        anchor_secondary_flags=[[sid, page, sec] for sid, page, sec in cand.anchor_secondary_flags],
    )
    return cache_key, preceding_sentence


def record_lane_fallback(
    state: GroundingState,
    lane_tracker: decision_client.DecisionFallbackTracker,
    source: decision_client.DecisionFallbackTracker,
    *,
    failed_providers: Collection[str] = (),
    failed_out: set[str] | None = None,
) -> None:
    audit_common.merge_fallback_tracker(lane_tracker, source)
    audit_common.merge_fallback_tracker(state.fallback_tracker, source)
    if failed_providers:
        state.active_excluded.update(failed_providers)
        if failed_out is not None:
            failed_out.update(failed_providers)


def _record_provider_used(
    items: list[dict[str, str]],
    provider: str,
    model: str,
    prompt_version: str,
) -> None:
    entry = {"provider": provider, "model": model, "prompt_version": prompt_version}
    if entry not in items:
        items.append(entry)


def lookup_single_claim_hit(
    ctx: GroundingRunContext,
    state: GroundingState,
    *,
    sent_id: str,
    cache_key: str,
    audit_kind: Literal["claim", "claim_multimodal"],
    mark_visual: bool = False,
) -> tuple[str, str] | None:
    expected_primary = (
        ctx.expected_mm_primary if audit_kind == "claim_multimodal" else ctx.expected_primary
    )
    cached_hit = audit_cache.lookup_single_claim_from_snapshot(
        ctx.disk_snapshot,
        ctx.resolved_dir,
        cache_key,
        audit_kind=audit_kind,
        provider_preference=ctx.provider_pref,
        expected_primary_provider=expected_primary,
    )
    if cached_hit is None:
        return None
    cached_lbl, cached_adv, cached_prov, cached_model = cached_hit
    state.verdicts[sent_id] = cached_lbl
    state.statuses[sent_id] = cached_lbl
    if cached_adv:
        state.advisory_flags[sent_id] = cached_adv
    if mark_visual:
        state.visual_sentence_ids.add(sent_id)
    return cached_prov, cached_model


def record_cached_sentinel_warning_if_flagged(
    ctx: GroundingRunContext,
    state: GroundingState,
    *,
    resolved_provider: str,
    resolved_model: str,
    source_id: str,
    slot_free_hashes: Mapping[str, str],
    audit_kind: Literal["claim", "claim_multimodal"],
) -> bool:
    h_val = slot_free_hashes.get(source_id)
    if not h_val:
        return False
    if _multimodal.is_cached_sentinel_flagged(
        ctx,
        resolved_provider=resolved_provider,
        resolved_model=resolved_model,
        source_id=source_id,
        slot_free_payload_hash=h_val,
        audit_kind=audit_kind,
    ):
        state.untrusted_source_warnings.add(source_id)
        return True
    return False


def _record_sentinel_outcome(
    state: GroundingState,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    sentinel_answer: decision_client.DecisionAnswer | None,
    slot_free_hashes: Mapping[str, str],
    provider_name: str,
    model_name: str,
) -> bool:
    sentinel_flag = decision_client.evaluate_sentinel_answer(sentinel_answer)
    participating_sids = sorted(slot_free_hashes.keys())
    if sentinel_flag is True:
        state.untrusted_source_warnings.update(participating_sids)
    if len(participating_sids) == 1 and sentinel_flag is not None:
        only_sid = participating_sids[0]
        s_key = _multimodal.build_sentinel_cache_key(
            resolved_provider=provider_name,
            resolved_model=model_name,
            source_id=only_sid,
            slot_free_payload_hash=slot_free_hashes[only_sid],
        )
        state.pending_sentinel_writes.append(
            (
                audit_kind,
                s_key,
                {
                    "flagged": sentinel_flag,
                    "resolved_provider": provider_name,
                    "resolved_model": model_name,
                },
            )
        )
    return sentinel_flag is not False


def record_claim_batch_verdicts(
    state: GroundingState,
    evaluated: tuple[dict[str, decision_client.DecisionAnswer], str, str] | None,
    *,
    audit_kind: Literal["claim", "claim_multimodal"],
    prompt_version: str,
    providers_used_out: list[dict[str, str]],
    slot_entries: Sequence[tuple[str, str, str]],
    skipped: Mapping[str, str],
    is_full_budget: bool,
    slot_free_hashes: Mapping[str, str],
    include_patchwrite: bool,
) -> tuple[str, str] | None:
    if evaluated is None:
        for cid, sent_id, _cache_key in slot_entries:
            state.statuses[sent_id] = _multimodal.status_for_missing_answer(cid, skipped)
        return None
    answers, provider_name, model_name = evaluated
    _record_provider_used(providers_used_out, provider_name, model_name, prompt_version)
    skip_claim_cache = _record_sentinel_outcome(
        state,
        audit_kind=audit_kind,
        sentinel_answer=answers.get(decision_client.SENTINEL_QUESTION_ID),
        slot_free_hashes=slot_free_hashes,
        provider_name=provider_name,
        model_name=model_name,
    )
    for cid, sent_id, cache_key in slot_entries:
        ans_choice = answers.get(cid)
        ans_rev = answers.get(f"{cid}_rev")
        if ans_choice is None or ans_rev is None:
            state.statuses[sent_id] = _multimodal.status_for_missing_answer(cid, skipped)
            continue
        label = reduce_claim_grounding_answer(ans_choice, ans_rev)
        if label is None:
            state.statuses[sent_id] = "skipped_provider_error"
            continue
        adv = reduce_claim_advisory_flags(
            secondary_answer=answers.get(f"{cid}_secondary"),
            patchwrite_answer=answers.get(f"{cid}_patchwrite") if include_patchwrite else None,
        )
        state.verdicts[sent_id] = label
        state.statuses[sent_id] = label
        if adv:
            state.advisory_flags[sent_id] = adv
        if skip_claim_cache:
            state.quarantined_sentence_ids.add(sent_id)
        elif is_full_budget:
            entry: dict[str, Any] = {
                "audit_kind": audit_kind,
                "resolved_provider": provider_name,
                "resolved_model": model_name,
                "prompt_version": prompt_version,
                "verdict": label,
            }
            if adv:
                entry["advisory_flags"] = list(adv)
            state.pending_cache_writes.append((audit_kind, cache_key, entry))
    return provider_name, model_name
