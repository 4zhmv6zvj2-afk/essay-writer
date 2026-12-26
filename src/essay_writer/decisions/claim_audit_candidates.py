"""Sentence eligibility, candidate prioritization, visual page selection, and multimodal key prep."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from essay_writer.decisions import audit_cache
from essay_writer.decisions import claim_audit_models as _models
from essay_writer.decisions import claim_audit_multimodal as _multimodal
from essay_writer.decisions import claim_audit_text_batch as _text_batch
from essay_writer.decisions.audit_cache import (
    MAX_RANGE_PAGES,
    MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
)
from essay_writer.decisions.claim_audit_models import (
    EligibleSentence,
    GroundingCandidate,
    GroundingRunContext,
    GroundingTextAnchor,
    GroundingVisualRef,
    VisualLanePlan,
)
from essay_writer.decisions.plan_audit import (
    PlanContradictionCarryForward,
    normalize_carry_forward_pages,
)
from essay_writer.domain.claim_audit import (
    SemanticAuditStatus,
    expand_bounded_page_tokens,
    is_standalone_quote_sentence,
    select_ranked_page_tokens,
)
from essay_writer.domain.ir import EvidenceCatalog, ManuscriptIR
from essay_writer.domain.manuscript_codec import extract_citation_anchors, strip_citation_markers
from essay_writer.domain.source_relevance import extract_full_page_text

MAX_CLAIM_AUDIT_SENTENCES: Final[int] = 60
MAX_EXPANDED_RANGE_CANDIDATES: Final[int] = 50
LOW_TEXT_PAGE_CHAR_THRESHOLD: Final[int] = 150
VISUAL_IMAGE_AREA_RATIO_THRESHOLD: Final[float] = 0.25
MAX_MULTIMODAL_AUDIT_PAGES: Final[int] = 3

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


def priority_sentence_set(audit_items: Sequence[Mapping[str, Any]] | None) -> set[str]:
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


def collect_eligible_sentences(manuscript: ManuscriptIR) -> list[EligibleSentence]:
    eligible_entries: list[EligibleSentence] = []
    order_idx = 0
    for section in manuscript.sections:
        prev_unit_text: str | None = None
        for para in section.paragraphs:
            for unit in para:
                anchors = unit.locked_citations or extract_citation_anchors(unit.text)
                if anchors and not is_standalone_quote_sentence(unit.text, unit.origin):
                    eligible_entries.append(
                        EligibleSentence(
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
    visual_refs_out: list[GroundingVisualRef],
) -> None:
    for tok in selected_tokens:
        entry = _multimodal.lookup_page_visual_entry(metrics_map, tok)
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
            GroundingVisualRef(
                source_id=source_id,
                token=tok,
                pdf_page_idx=pdf_page_idx,
                is_secondary=is_secondary,
            )
        )


def _priority_tier_for_candidate(
    entry: EligibleSentence,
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


def build_grounding_candidates(
    eligible_entries: Sequence[EligibleSentence],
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
) -> list[GroundingCandidate]:
    auditable_candidates: list[GroundingCandidate] = []
    for entry in eligible_entries:
        prose_only = strip_citation_markers(entry.unit.text)
        has_visual_cue = _VISUAL_CUE_RE.search(prose_only) is not None
        text_anchors: list[GroundingTextAnchor] = []
        visual_refs: list[GroundingVisualRef] = []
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
                    GroundingTextAnchor(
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
            GroundingCandidate(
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


def prioritize_and_cap_candidates(
    auditable_candidates: Sequence[GroundingCandidate],
    statuses: dict[str, SemanticAuditStatus],
) -> tuple[list[GroundingCandidate], list[GroundingCandidate]]:
    prioritized_all = sorted(
        auditable_candidates,
        key=lambda c: (c.priority_tier, c.order_idx),
    )
    chosen_priority_order = prioritized_all[:MAX_CLAIM_AUDIT_SENTENCES]
    for dropped in prioritized_all[MAX_CLAIM_AUDIT_SENTENCES:]:
        statuses[dropped.unit.sentence_id] = "skipped_cap"
    chosen = sorted(chosen_priority_order, key=lambda c: c.order_idx)
    return chosen_priority_order, chosen


def select_visual_pages_and_candidates(
    chosen_priority_order: Sequence[GroundingCandidate],
    chosen: Sequence[GroundingCandidate],
) -> VisualLanePlan | None:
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
    return VisualLanePlan(
        selected_pages=tuple(sorted(selected_page_set)),
        selected_page_set=selected_page_set,
        page_tokens_by_pair=page_tokens_by_pair,
        visual_candidates=visual_candidates,
    )


def compute_multimodal_claim_cache_key(
    ctx: GroundingRunContext,
    plan: VisualLanePlan,
    cand: GroundingCandidate,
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
        _models.append_or_merge_text_ref(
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

    cache_key, _preceding = _models.build_slotted_claim_cache_key(
        cand,
        audit_kind="claim_multimodal",
        prompt_version=MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
        local_sid_to_slot=local_sid_to_slot,
        refs=sibling_refs,
        evidence=ctx.evidence,
        cited_file_fingerprints=ctx.cited_file_fingerprints,
        provider_preference=ctx.provider_pref,
        model_override=ctx.model_override,
        sentence_limit=ctx.multimodal_shrink_budgets[0][0],
        page_limit=ctx.multimodal_shrink_budgets[0][1],
        sorted_rendered_page_sha256s=rendered_page_hashes,
    )
    return cache_key
