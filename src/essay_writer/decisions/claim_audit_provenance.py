"""Quarantined provenance recording helper for Phase 4 claim grounding runs."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from decision_model.runtime import DecisionFallbackTracker
from essay_writer.decisions import audit_cache, provenance_store
from essay_writer.domain.claim_audit import CLAIM_VERDICT_LABELS, SemanticAuditStatus
from essay_writer.domain.ir import ManuscriptIR
from essay_writer.domain.manuscript_codec import extract_citation_anchors


def record_grounding_provenance(
    *,
    essay_id: str,
    manuscript: ManuscriptIR,
    cache_dir: Path | None,
    resolved_dir: Path,
    is_archived: bool,
    statuses: Mapping[str, SemanticAuditStatus],
    visual_sentence_ids: Collection[str],
    untrusted_source_warnings: Collection[str],
    quarantined_sentence_ids: Collection[str],
    visual_providers_used: Sequence[Mapping[str, str]],
    text_providers_used: Sequence[Mapping[str, str]],
    visual_fallback_tracker: DecisionFallbackTracker,
    text_fallback_tracker: DecisionFallbackTracker,
) -> None:
    """Persist run provenance while quarantining tainted sentences and untrusted sources."""
    if cache_dir is None or is_archived or audit_cache.is_archived_dir(resolved_dir, essay_id):
        return
    visual_hops = provenance_store.fallback_hops_from_tracker(visual_fallback_tracker)
    text_hops = provenance_store.fallback_hops_from_tracker(text_fallback_tracker)
    has_visual = bool(visual_providers_used or visual_hops)
    has_text = bool(text_providers_used or text_hops)
    untrusted = set(untrusted_source_warnings)
    quarantined = set(quarantined_sentence_ids)
    verdicts_by_source: dict[str, dict[str, int]] = {}
    claim_check_items: list[dict[str, Any]] = []
    for section in manuscript.sections:
        for para in section.paragraphs:
            for unit in para:
                if unit.sentence_id in quarantined:
                    continue
                label = statuses.get(unit.sentence_id)
                if label not in CLAIM_VERDICT_LABELS:
                    continue
                cited_sids = {
                    anchor.source_id
                    for anchor in (
                        *unit.locked_citations,
                        *extract_citation_anchors(unit.text),
                    )
                    if anchor.source_id
                }
                if cited_sids & untrusted:
                    continue
                for sid in cited_sids:
                    bucket = verdicts_by_source.setdefault(sid, {})
                    bucket[label] = bucket.get(label, 0) + 1
                if cited_sids and len(claim_check_items) < provenance_store.MAX_DRAFT_CLAIM_CHECKS:
                    claim_check_items.append(
                        {
                            "section_id": section.section_id,
                            "sentence_id": unit.sentence_id,
                            "source_ids": sorted(cited_sids)[
                                : provenance_store.MAX_CHECK_SOURCES_PER_CLAIM
                            ],
                            "verdict": label,
                            "lane": (
                                "visual" if unit.sentence_id in visual_sentence_ids else "text"
                            ),
                        }
                    )
    draft_verdicts_payload: dict[str, Any] | None = (
        {"ir_sha256": manuscript.ir_sha256, "by_source": verdicts_by_source}
        if verdicts_by_source and manuscript.ir_sha256
        else None
    )
    draft_claim_checks_payload: dict[str, Any] | None = (
        {"ir_sha256": manuscript.ir_sha256, "items": claim_check_items}
        if claim_check_items and manuscript.ir_sha256
        else None
    )
    clear_sha = (
        manuscript.ir_sha256
        if (
            (untrusted or quarantined)
            and manuscript.ir_sha256
            and (draft_verdicts_payload is None or draft_claim_checks_payload is None)
        )
        else ""
    )
    if has_visual:
        provenance_store.record_decision_provenance_run(
            resolved_dir,
            stage="claim_audit_visual",
            providers_used=visual_providers_used,
            fallback_hops=visual_hops,
            draft_source_verdicts=(None if has_text else draft_verdicts_payload),
            draft_claim_checks=(None if has_text else draft_claim_checks_payload),
            clear_ir_sha256=("" if has_text else clear_sha),
            is_archived=False,
            essay_id=essay_id,
        )
    if has_text:
        provenance_store.record_decision_provenance_run(
            resolved_dir,
            stage="claim_audit_text",
            providers_used=text_providers_used,
            fallback_hops=text_hops,
            draft_source_verdicts=draft_verdicts_payload,
            draft_claim_checks=draft_claim_checks_payload,
            clear_ir_sha256=clear_sha,
            is_archived=False,
            essay_id=essay_id,
        )
    elif not has_visual and (
        draft_verdicts_payload is not None or draft_claim_checks_payload is not None or clear_sha
    ):
        provenance_store.record_decision_source_verdicts(
            resolved_dir,
            ir_sha256=manuscript.ir_sha256,
            verdicts_by_source=verdicts_by_source,
            draft_claim_checks=draft_claim_checks_payload,
            clear_ir_sha256=clear_sha,
            is_archived=False,
            essay_id=essay_id,
        )
