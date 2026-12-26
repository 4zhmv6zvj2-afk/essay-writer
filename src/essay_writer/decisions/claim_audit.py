"""Phase 4 Text Lane and Visual Lane semantic claim-to-page grounding auditor."""

from __future__ import annotations

import concurrent.futures
import math
import re
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Literal

from essay_writer.citations.pdf_visual import extract_pdf_page_visual_attachment
from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache, audit_common
from essay_writer.decisions import claim_audit_multimodal as _multimodal
from essay_writer.decisions import claim_audit_provenance as _provenance
from essay_writer.decisions import claim_audit_text_batch as _text_batch
from essay_writer.decisions.audit_cache import (
    CLAIM_AUDIT_PROMPT_VERSION,
    MAX_RANGE_PAGES,
    MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
    AuditKind,
    scrub_audit_text,
)
from essay_writer.decisions.plan_audit import (
    PlanContradictionCarryForward,
    normalize_carry_forward_pages,
)
from essay_writer.domain.claim_audit import (
    ClaimVerdictLabel,
    SemanticAuditStatus,
    build_semantic_audit_coverage,
    expand_bounded_page_tokens,
    is_standalone_quote_sentence,
    reduce_claim_advisory_flags,
    reduce_claim_grounding_answer,
    select_ranked_page_tokens,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    EvidenceCatalog,
    ManuscriptIR,
    SentenceUnit,
)
from essay_writer.domain.manuscript_codec import (
    extract_citation_anchors,
    replace_citation_markers_with_slots,
    strip_citation_markers,
)
from essay_writer.domain.source_relevance import extract_full_page_text
from essay_writer.research import safe_url
from essay_writer.workspace.known_paths import research_file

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

MAX_CLAIM_AUDIT_SENTENCES: Final[int] = 60
GOOGLE_CLOUD_SOLO_MAX_CLAIMS_PER_BATCH: Final[int] = 12
GOOGLE_CLOUD_SOLO_PASSAGE_CHARS: Final[int] = _text_batch.MAX_TEXT_MICROBATCH_PASSAGE_CHARS
GOOGLE_CLOUD_SOLO_429_RETRY_DELAY_SECONDS: Final[float] = 1.0
CLAIM_MIN_PASSAGE_CHARS: Final[int] = 400
TEXT_MICROBATCH_DEADLINE_SECONDS: Final[float] = 8.0
CLAIM_GROUNDING_WALL_CLOCK_SECONDS: Final[float] = 25.0
MAX_EXPANDED_RANGE_CANDIDATES: Final[int] = 50
LOW_TEXT_PAGE_CHAR_THRESHOLD: Final[int] = 150
VISUAL_IMAGE_AREA_RATIO_THRESHOLD: Final[float] = 0.25
MAX_MULTIMODAL_AUDIT_PAGES: Final[int] = 3
_MAX_MULTIMODAL_PAGE_ATTACHMENT_BYTES: Final[int] = 1_200_000

MULTIMODAL_CLAIM_DIAG_TOOL: Final[str] = "decision_multimodal_audit"
REVERSAL_PROMOTION_THRESHOLD: Final[float] = 0.70

_VISUAL_CUE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:Figure|Table|Chart|Graph|Panel|Map)\b|\bFig\.(?![A-Za-z])",
    re.IGNORECASE,
)
_NEGATION_CAUSAL_QUANTIFIER_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:not|no|never|none|neither|nor|cannot|can't|won't|didn't|doesn't|isn't|aren't|"
    r"causes?|caused|causing|proves?|proved|proven|increases?|increased|decreases?|decreased|"
    r"reduces?|reduced|eliminates?|eliminated|only|all|every|always)\b",
    re.IGNORECASE,
)
_PRIORITY_SIGNALS: Final[frozenset[str]] = frozenset(
    {"number_mismatch", "no_overlap", "weak_overlap", "excerpt_unlocated"}
)


def _priority_sentence_set(audit_items: Sequence[Mapping[str, Any]] | None) -> set[str]:
    flagged: set[str] = set()
    if not audit_items:
        return flagged
    for item in audit_items:
        sid = item.get("sentence_id")
        if not isinstance(sid, str) or not sid:
            continue
        citations = item.get("citations")
        if not isinstance(citations, Sequence) or isinstance(citations, (str, bytes)):
            continue
        if any(
            isinstance(c, Mapping) and c.get("support_signal") in _PRIORITY_SIGNALS
            for c in citations
        ):
            flagged.add(sid)
    return flagged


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


@dataclass(frozen=True, slots=True)
class _GroundingTextAnchor:
    source_id: str
    raw_page: str | None
    selected_tokens: tuple[str, ...]
    is_secondary: bool = False


@dataclass(frozen=True, slots=True)
class _GroundingVisualRef:
    source_id: str
    token: str
    pdf_page_idx: int
    is_secondary: bool = False


@dataclass(frozen=True, slots=True)
class _GroundingCandidate:
    order_idx: int
    section_id: str
    unit: SentenceUnit
    preceding_text: str | None
    text_anchors: tuple[_GroundingTextAnchor, ...]
    visual_refs: tuple[_GroundingVisualRef, ...]
    priority_tier: int
    anchor_secondary_flags: tuple[tuple[str, str, bool], ...] = ()


def _resolve_ranked_page_tokens(
    source_id: str,
    raw_page: str | None,
    claim_prose: str,
    *,
    source_texts_by_id: Mapping[str, str] | None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None,
) -> tuple[str, ...]:
    tokens = expand_bounded_page_tokens(raw_page, max_pages=MAX_EXPANDED_RANGE_CANDIDATES)
    if len(tokens) <= MAX_RANGE_PAGES:
        return tokens
    page_map = page_maps_by_source_id.get(source_id) if page_maps_by_source_id else None
    full_text = (source_texts_by_id.get(source_id) or "") if source_texts_by_id else ""

    def _lookup(tok: str) -> str | None:
        txt = audit_cache.lookup_page_map_text(page_map, tok)
        if txt is None and full_text:
            txt = extract_full_page_text(full_text, tok, max_page_chars=6000)
        return txt

    return tuple(
        select_ranked_page_tokens(
            tokens,
            claim_text=claim_prose,
            page_text_lookup=_lookup,
            max_pages=MAX_RANGE_PAGES,
        )
    )


def _matches_unresolved_plan_contradiction(
    section_id: str,
    anchors: Sequence[Any],
    carry_forward: PlanContradictionCarryForward | None,
) -> bool:
    if carry_forward is None or carry_forward.is_empty:
        return False
    for anchor in anchors:
        sid = anchor.source_id
        if (section_id, sid) in carry_forward.section_sources:
            return True
        if (sid, "") in carry_forward.source_pages:
            return True
        for norm_page in normalize_carry_forward_pages(anchor.page):
            if (sid, norm_page) in carry_forward.source_pages:
                return True
    return False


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


def _append_or_merge_text_ref(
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


def _build_slotted_claim_cache_key(
    cand: _GroundingCandidate,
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
    preceding_sentence = _scrub_preceding_sentence(cand.preceding_text)
    sorted_passage_hashes = _resolve_source_passage_hashes(
        refs,
        local_sid_to_slot=local_sid_to_slot,
        evidence=evidence,
        cited_file_fingerprints=cited_file_fingerprints,
        max_page_chars=page_limit,
    )
    cache_key = _build_per_claim_cache_key(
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


def _prepare_text_claim(
    cand: _GroundingCandidate,
    *,
    evidence: EvidenceCatalog,
    source_texts_by_id: Mapping[str, str] | None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None,
    cited_file_fingerprints: Sequence[tuple[str, str, int, int]],
    provider_preference: str,
    model_override: str,
    page_text_cache: dict[tuple[str, str], str],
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
        added = _append_or_merge_text_ref(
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
    cache_key, preceding_sentence = _build_slotted_claim_cache_key(
        cand,
        audit_kind="claim",
        prompt_version=CLAIM_AUDIT_PROMPT_VERSION,
        local_sid_to_slot=local_sid_to_slot,
        refs=refs,
        evidence=evidence,
        cited_file_fingerprints=cited_file_fingerprints,
        provider_preference=provider_preference,
        model_override=model_override,
        sentence_limit=CLAIM_SHRINK_BUDGETS[0][0],
        page_limit=CLAIM_SHRINK_BUDGETS[0][1],
    )
    return _text_batch.PreparedTextClaim(
        cand=cand,
        refs=tuple(refs),
        source_ids=tuple(source_ids),
        preceding_sentence=preceding_sentence,
        cache_key=cache_key,
    )


def _compute_multimodal_claim_cache_key(
    ctx: _GroundingRunContext,
    plan: _VisualLanePlan,
    cand: _GroundingCandidate,
) -> str:
    local_sid_to_slot: dict[str, str] = {}

    def _local_slot(sid: str) -> str:
        if (existing := local_sid_to_slot.get(sid)) is not None:
            return existing
        slot = f"src{len(local_sid_to_slot) + 1:02d}"
        local_sid_to_slot[sid] = slot
        return slot

    vis_pairs: list[tuple[str, int]] = []
    vis_pair_flags: dict[tuple[str, int], list[bool]] = {}
    for vref in cand.visual_refs:
        pair = (vref.source_id, vref.pdf_page_idx)
        if pair in plan.selected_page_set:
            if pair not in vis_pair_flags:
                vis_pairs.append(pair)
                vis_pair_flags[pair] = [not vref.is_secondary, vref.is_secondary]
                _local_slot(vref.source_id)
            else:
                flags = vis_pair_flags[pair]
                flags[0] = flags[0] or (not vref.is_secondary)
                flags[1] = flags[1] or vref.is_secondary
    for t_anchor in cand.text_anchors:
        _local_slot(t_anchor.source_id)

    prose_only = strip_citation_markers(cand.unit.text)
    sibling_refs: list[_text_batch.PreparedTextRef] = []
    sib_index_by_key: dict[tuple[str, tuple[str, ...], str], int] = {}
    for t_anchor in cand.text_anchors:
        resolved = _multimodal.resolve_sibling_anchor_texts(
            t_anchor,
            prose_only=prose_only,
            selected_page_set=plan.selected_page_set,
            source_texts_by_id=ctx.source_texts_by_id,
            page_maps_by_source_id=ctx.page_maps_by_source_id,
            page_visual_metrics=ctx.page_visual_metrics,
        )
        if resolved is None:
            continue
        matched_tokens, page_texts, fallback_passage = resolved
        _append_or_merge_text_ref(
            sibling_refs,
            sib_index_by_key,
            source_id=t_anchor.source_id,
            matched_tokens=matched_tokens,
            page_texts=page_texts,
            fallback_passage=fallback_passage,
            is_secondary=t_anchor.is_secondary,
        )

    rendered_page_hashes: list[str] = []
    for sid, pidx in vis_pairs:
        rec = ctx.evidence.get(sid)
        title_s, year_s, authors_s = _text_batch.scrub_source_metadata(rec)
        rendered_page_hashes.append(
            audit_cache.sha256_canonical(
                [
                    local_sid_to_slot[sid],
                    pidx,
                    sorted(plan.page_tokens_by_pair.get((sid, pidx), set())),
                    rec.file_sha256 if rec is not None else "",
                    audit_cache.normalize_fingerprints(ctx.cited_file_fingerprints, {sid}),
                    title_s,
                    year_s,
                    authors_s,
                    vis_pair_flags.get((sid, pidx), [True, False]),
                ]
            )
        )
    rendered_page_hashes.sort()

    cache_key, _preceding = _build_slotted_claim_cache_key(
        cand,
        audit_kind="claim_multimodal",
        prompt_version=MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
        local_sid_to_slot=local_sid_to_slot,
        refs=sibling_refs,
        evidence=ctx.evidence,
        cited_file_fingerprints=ctx.cited_file_fingerprints,
        provider_preference=ctx.provider_pref,
        model_override=ctx.model_override,
        sentence_limit=_MULTIMODAL_SHRINK_BUDGETS[0][0],
        page_limit=_MULTIMODAL_SHRINK_BUDGETS[0][1],
        sorted_rendered_page_sha256s=rendered_page_hashes,
    )
    return cache_key


@dataclass(frozen=True, slots=True)
class _EligibleSentence:
    order_idx: int
    section_id: str
    unit: SentenceUnit
    preceding_text: str | None
    anchors: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class _GroundingRunContext:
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


@dataclass(slots=True)
class _GroundingState:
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


def _record_lane_fallback(
    state: _GroundingState,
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


def _lookup_single_claim_hit(
    ctx: _GroundingRunContext,
    state: _GroundingState,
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


def _render_visual_pages(
    ctx: _GroundingRunContext,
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
            ctx.essay_id,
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


def _record_claim_batch_verdicts(
    state: _GroundingState,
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
            state.statuses[sent_id] = _status_for_missing_answer(cid, skipped)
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
            state.statuses[sent_id] = _status_for_missing_answer(cid, skipped)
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


def _collect_eligible_sentences(manuscript: ManuscriptIR) -> list[_EligibleSentence]:
    eligible_entries: list[_EligibleSentence] = []
    order_idx = 0
    for section in manuscript.sections:
        prev_unit_text: str | None = None
        for para in section.paragraphs:
            for unit in para:
                anchors = unit.locked_citations or extract_citation_anchors(unit.text)
                if anchors and not is_standalone_quote_sentence(unit.text, unit.origin):
                    eligible_entries.append(
                        _EligibleSentence(
                            order_idx=order_idx,
                            section_id=section.section_id,
                            unit=unit,
                            preceding_text=prev_unit_text,
                            anchors=anchors,
                        )
                    )
                    order_idx += 1
                prev_unit_text = unit.text
    return eligible_entries


def _collect_visual_refs_for_anchor(
    *,
    source_id: str,
    selected_tokens: Sequence[str],
    is_secondary: bool,
    has_visual_cue: bool,
    metrics_map: Mapping[str, tuple[int, int, float, bool] | tuple[int, int]] | None,
    seen_visual_refs: set[tuple[str, str, int, bool]],
    visual_refs_out: list[_GroundingVisualRef],
) -> None:
    for tok in selected_tokens:
        entry = _lookup_page_visual_entry(metrics_map, tok)
        if entry is None:
            continue
        pdf_page_idx, body_chars, max_img_ratio, has_visual_obj = entry
        is_visual_trigger = (
            body_chars < LOW_TEXT_PAGE_CHAR_THRESHOLD
            or max_img_ratio > VISUAL_IMAGE_AREA_RATIO_THRESHOLD
            or (has_visual_cue and has_visual_obj)
        )
        if not is_visual_trigger:
            continue
        vref_key = (source_id, tok, pdf_page_idx, is_secondary)
        if vref_key in seen_visual_refs:
            continue
        seen_visual_refs.add(vref_key)
        visual_refs_out.append(
            _GroundingVisualRef(
                source_id=source_id,
                token=tok,
                pdf_page_idx=pdf_page_idx,
                is_secondary=is_secondary,
            )
        )


def _priority_tier_for_candidate(
    entry: _EligibleSentence,
    prose_only: str,
    *,
    unresolved_plan_contradictions: PlanContradictionCarryForward | None,
    det_priority: Collection[str],
) -> int:
    if _matches_unresolved_plan_contradiction(
        entry.section_id, entry.anchors, unresolved_plan_contradictions
    ):
        return 0
    if entry.unit.sentence_id in det_priority:
        return 1
    if _NEGATION_CAUSAL_QUANTIFIER_RE.search(prose_only) is not None:
        return 2
    return 3


def _build_grounding_candidates(
    eligible_entries: Sequence[_EligibleSentence],
    *,
    evidence: EvidenceCatalog,
    source_texts_by_id: Mapping[str, str] | None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None,
    verified_pdf_paths: Mapping[str, Path] | None,
    page_visual_metrics: _multimodal.PageVisualMetrics | None,
    unresolved_plan_contradictions: PlanContradictionCarryForward | None,
    det_priority: Collection[str],
    enable_text_lane: bool,
    gemini_visual_eligible: bool,
    statuses: dict[str, SemanticAuditStatus],
) -> list[_GroundingCandidate]:
    auditable_candidates: list[_GroundingCandidate] = []
    for entry in eligible_entries:
        prose_only = strip_citation_markers(entry.unit.text)
        has_visual_cue = _VISUAL_CUE_RE.search(prose_only) is not None
        text_anchors: list[_GroundingTextAnchor] = []
        visual_refs: list[_GroundingVisualRef] = []
        seen_visual_refs: set[tuple[str, str, int, bool]] = set()
        anchor_sec_flags: list[tuple[str, str, bool]] = []

        for anchor in entry.anchors:
            rec = evidence.get(anchor.source_id)
            if rec is None or rec.retracted:
                continue
            is_sec = bool(getattr(anchor, "is_secondary", False))
            anchor_sec_flags.append((rec.source_id, anchor.page or "", is_sec))
            selected_tokens = _resolve_ranked_page_tokens(
                rec.source_id,
                anchor.page,
                prose_only,
                source_texts_by_id=source_texts_by_id,
                page_maps_by_source_id=page_maps_by_source_id,
            )
            if audit_cache.has_verified_source_text(
                rec.source_id,
                source_texts_by_id,
                page_maps_by_source_id,
            ):
                text_anchors.append(
                    _GroundingTextAnchor(
                        source_id=rec.source_id,
                        raw_page=anchor.page,
                        selected_tokens=selected_tokens,
                        is_secondary=is_sec,
                    )
                )
            if (
                gemini_visual_eligible
                and verified_pdf_paths is not None
                and page_visual_metrics is not None
                and rec.source_id in verified_pdf_paths
                and rec.source_id in page_visual_metrics
            ):
                _collect_visual_refs_for_anchor(
                    source_id=rec.source_id,
                    selected_tokens=selected_tokens,
                    is_secondary=is_sec,
                    has_visual_cue=has_visual_cue,
                    metrics_map=page_visual_metrics.get(rec.source_id),
                    seen_visual_refs=seen_visual_refs,
                    visual_refs_out=visual_refs,
                )

        has_any_text = bool(text_anchors) and enable_text_lane
        has_any_visual = bool(visual_refs) and gemini_visual_eligible
        if not has_any_text and not has_any_visual:
            statuses[entry.unit.sentence_id] = "skipped_no_source_text"
            continue

        tier = _priority_tier_for_candidate(
            entry,
            prose_only,
            unresolved_plan_contradictions=unresolved_plan_contradictions,
            det_priority=det_priority,
        )
        auditable_candidates.append(
            _GroundingCandidate(
                order_idx=entry.order_idx,
                section_id=entry.section_id,
                unit=entry.unit,
                preceding_text=entry.preceding_text,
                text_anchors=tuple(text_anchors),
                visual_refs=tuple(visual_refs),
                priority_tier=tier,
                anchor_secondary_flags=tuple(anchor_sec_flags),
            )
        )
    return auditable_candidates


def _prioritize_and_cap_candidates(
    auditable_candidates: Sequence[_GroundingCandidate],
    statuses: dict[str, SemanticAuditStatus],
) -> tuple[list[_GroundingCandidate], list[_GroundingCandidate]]:
    prioritized_all = sorted(
        auditable_candidates,
        key=lambda c: (c.priority_tier, c.order_idx),
    )
    chosen_priority_order = prioritized_all[:MAX_CLAIM_AUDIT_SENTENCES]
    for dropped in prioritized_all[MAX_CLAIM_AUDIT_SENTENCES:]:
        statuses[dropped.unit.sentence_id] = "skipped_cap"
    chosen = sorted(chosen_priority_order, key=lambda c: c.order_idx)
    return chosen_priority_order, chosen


@dataclass(frozen=True, slots=True)
class _VisualLanePlan:
    selected_pages: tuple[tuple[str, int], ...]
    selected_page_set: set[tuple[str, int]]
    page_tokens_by_pair: dict[tuple[str, int], set[str]]
    visual_candidates: list[_GroundingCandidate]


def _select_visual_pages_and_candidates(
    chosen_priority_order: Sequence[_GroundingCandidate],
    chosen: Sequence[_GroundingCandidate],
) -> _VisualLanePlan | None:
    selected_page_set: set[tuple[str, int]] = set()
    page_tokens_by_pair: dict[tuple[str, int], set[str]] = {}
    for cand in chosen_priority_order:
        for vref in cand.visual_refs:
            pair = (vref.source_id, vref.pdf_page_idx)
            if pair not in selected_page_set:
                if len(selected_page_set) >= MAX_MULTIMODAL_AUDIT_PAGES:
                    continue
                selected_page_set.add(pair)
            page_tokens_by_pair.setdefault(pair, set()).add(vref.token)
    if not selected_page_set:
        return None
    visual_candidates = [
        cand
        for cand in chosen
        if any(
            (vref.source_id, vref.pdf_page_idx) in selected_page_set for vref in cand.visual_refs
        )
    ]
    if not visual_candidates:
        return None
    return _VisualLanePlan(
        selected_pages=tuple(sorted(selected_page_set)),
        selected_page_set=selected_page_set,
        page_tokens_by_pair=page_tokens_by_pair,
        visual_candidates=visual_candidates,
    )


def _render_visual_page_attachment(
    essay_id: str,
    pdf_path: Path,
    pdf_page_idx: int,
    *,
    max_bytes: int,
) -> tuple[str, bytes] | None:
    cite_essay_id: str | None = None
    try:
        if research_file(essay_id, str(pdf_path)) is not None:
            cite_essay_id = essay_id
    except ValueError:
        cite_essay_id = None
    return extract_pdf_page_visual_attachment(
        pdf_path,
        pdf_page_idx,
        essay_id=cite_essay_id,
        max_bytes=max_bytes,
    )


def _record_cached_sentinel_warning_if_flagged(
    ctx: _GroundingRunContext,
    state: _GroundingState,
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
    if _is_cached_sentinel_flagged(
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


def _lookup_cached_visual_claims(
    ctx: _GroundingRunContext,
    state: _GroundingState,
    plan: _VisualLanePlan,
) -> tuple[
    dict[str, str],
    list[_GroundingCandidate],
    list[tuple[_GroundingCandidate, str, str]],
]:
    mm_claim_keys: dict[str, str] = {}
    mm_missed_candidates: list[_GroundingCandidate] = []
    mm_cached_hits: list[tuple[_GroundingCandidate, str, str]] = []
    for cand in plan.visual_candidates:
        sent_id = cand.unit.sentence_id
        ck = _compute_multimodal_claim_cache_key(ctx, plan, cand)
        mm_claim_keys[sent_id] = ck
        hit_pm = _lookup_single_claim_hit(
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
    ctx: _GroundingRunContext,
    state: _GroundingState,
    plan: _VisualLanePlan,
    mm_cached_hits: Sequence[tuple[_GroundingCandidate, str, str]],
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

    mm_hits_by_pm_sid: dict[tuple[str, str, str], list[_GroundingCandidate]] = {}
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
            _build_multimodal_claim_envelope(
                rendered_sid_pages,
                cand_subset,
                ctx.evidence,
                plan.page_tokens_by_pair,
                source_texts_by_id=ctx.source_texts_by_id,
                page_maps_by_source_id=ctx.page_maps_by_source_id,
                page_visual_metrics=ctx.page_visual_metrics,
                sentence_limit=_MULTIMODAL_SHRINK_BUDGETS[0][0],
                sibling_page_limit=_MULTIMODAL_SHRINK_BUDGETS[0][1],
                prepared_page_hashes=sid_page_hashes,
                slot_free_hashes_out=sub_hashes,
            )
            if _record_cached_sentinel_warning_if_flagged(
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
    ctx: _GroundingRunContext,
    state: _GroundingState,
    selected_pages: Sequence[tuple[str, int]],
) -> tuple[dict[tuple[str, int], str], set[tuple[str, int]]]:
    failed_page_keys: dict[tuple[str, int], str] = {}
    known_failed_pages: set[tuple[str, int]] = set()
    for sid, pdf_page_idx in selected_pages:
        rec = ctx.evidence.get(sid)
        fp_key = _build_failed_page_cache_key(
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
    ctx: _GroundingRunContext,
    plan: _VisualLanePlan,
    prepared_pages: Sequence[tuple[str, int]],
    visual_active: Sequence[_GroundingCandidate],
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
    for mm_b_idx, (sent_lim, sib_lim) in enumerate(_MULTIMODAL_SHRINK_BUDGETS):
        cand_hashes_mm: dict[str, str] = {}
        cand_text, cand_questions, cand_slots, _refs = _build_multimodal_claim_envelope(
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


def _record_sentinel_outcome(
    state: _GroundingState,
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
        s_key = _build_sentinel_cache_key(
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


def _record_newly_failed_visual_pages(
    ctx: _GroundingRunContext,
    state: _GroundingState,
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
    ctx: _GroundingRunContext,
    state: _GroundingState,
    plan: _VisualLanePlan,
    mm_missed_candidates: Sequence[_GroundingCandidate],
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
    _record_lane_fallback(
        state,
        state.visual_fallback_tracker,
        visual_tracker,
        failed_providers=mm_failed_provs,
        failed_out=ctx.failed_providers_out,
    )
    return _record_claim_batch_verdicts(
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


def _run_visual_lane(
    ctx: _GroundingRunContext,
    state: _GroundingState,
    *,
    chosen_priority_order: Sequence[_GroundingCandidate],
    chosen: Sequence[_GroundingCandidate],
    mm_solo_429_retry_delay: float,
) -> None:
    if ctx.verified_pdf_paths is None or ctx.page_visual_metrics is None:
        return
    plan = _select_visual_pages_and_candidates(chosen_priority_order, chosen)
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


def _partition_text_lane_candidates(
    chosen: Sequence[_GroundingCandidate],
    state: _GroundingState,
    *,
    enable_text_lane: bool,
) -> list[_GroundingCandidate]:
    text_active: list[_GroundingCandidate] = []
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
    ctx: _GroundingRunContext,
    state: _GroundingState,
    text_active: Sequence[_GroundingCandidate],
) -> tuple[
    list[_text_batch.PreparedTextClaim], list[tuple[_text_batch.PreparedTextClaim, str, str]]
]:
    page_text_cache: dict[tuple[str, str], str] = {}
    missed_claims: list[_text_batch.PreparedTextClaim] = []
    text_cached_hits: list[tuple[_text_batch.PreparedTextClaim, str, str]] = []
    for cand in text_active:
        prepared = _prepare_text_claim(
            cand,
            evidence=ctx.evidence,
            source_texts_by_id=ctx.source_texts_by_id,
            page_maps_by_source_id=ctx.page_maps_by_source_id,
            cited_file_fingerprints=ctx.cited_file_fingerprints,
            provider_preference=ctx.provider_pref,
            model_override=ctx.model_override,
            page_text_cache=page_text_cache,
        )
        if prepared is None:
            state.statuses[cand.unit.sentence_id] = "skipped_no_source_text"
            continue
        hit_pm = _lookup_single_claim_hit(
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
    ctx: _GroundingRunContext,
    state: _GroundingState,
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
        for p_batch in _pack_text_microbatches(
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
            _build_text_batch_envelope(
                grp,
                ctx.evidence,
                sentence_limit=CLAIM_SHRINK_BUDGETS[0][0],
                page_limit=CLAIM_SHRINK_BUDGETS[0][1],
                slot_free_hashes_out=grp_hashes,
            )
            _record_cached_sentinel_warning_if_flagged(
                ctx,
                state,
                resolved_provider=h_prov,
                resolved_model=h_model,
                source_id=sid0,
                slot_free_hashes=grp_hashes,
                audit_kind="claim",
            )


def _execute_text_microbatches(
    ctx: _GroundingRunContext,
    state: _GroundingState,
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
            _record_lane_fallback(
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


def _run_text_lane(
    ctx: _GroundingRunContext,
    state: _GroundingState,
    *,
    chosen: Sequence[_GroundingCandidate],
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
        _record_lane_fallback(state, state.text_fallback_tracker, excluded_tracker)
        for item in missed_claims:
            state.statuses[item.cand.unit.sentence_id] = "skipped_provider_error"
        return

    packed_batches = _pack_text_microbatches(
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
        shrink_budgets=CLAIM_SHRINK_BUDGETS,
    )
    if not ready_batches:
        return

    for outcome in _execute_text_microbatches(
        ctx, state, ready_batches, batch_profile=batch_profile
    ):
        _record_claim_batch_verdicts(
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
    state: _GroundingState,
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
    eligible_entries = _collect_eligible_sentences(manuscript)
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
    auditable_candidates = _build_grounding_candidates(
        eligible_entries,
        evidence=evidence,
        source_texts_by_id=source_texts_by_id,
        page_maps_by_source_id=page_maps_by_source_id,
        verified_pdf_paths=verified_pdf_paths,
        page_visual_metrics=page_visual_metrics,
        unresolved_plan_contradictions=unresolved_plan_contradictions,
        det_priority=_priority_sentence_set(audit_items),
        enable_text_lane=enable_text_lane,
        gemini_visual_eligible=gemini_visual_eligible,
        statuses=statuses,
    )
    if not auditable_candidates:
        return _empty_grounding_result(statuses, eligible_sids)

    chosen_priority_order, chosen = _prioritize_and_cap_candidates(auditable_candidates, statuses)
    provider_pref = decision_client.decision_provider_preference()
    model_override = decision_client.decision_model_override() or ""
    resolved_dir = audit_cache.resolve_cache_dir(essay_id, cache_dir)
    ctx = _GroundingRunContext(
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
    )
    state = _GroundingState(statuses=statuses, active_excluded=active_excluded)

    if gemini_visual_eligible:
        _run_visual_lane(
            ctx,
            state,
            chosen_priority_order=chosen_priority_order,
            chosen=chosen,
            mm_solo_429_retry_delay=mm_solo_429_retry_delay,
        )
    _run_text_lane(ctx, state, chosen=chosen, enable_text_lane=enable_text_lane)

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
