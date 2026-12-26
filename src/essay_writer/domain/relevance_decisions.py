"""Pure, zero-I/O neural decision batch selection and verdict blending."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import essay_writer.domain.relevance_scoring as relevance_scoring
from camp_cite.identifiers import canonical_doi
from essay_writer.domain.relevance_models import (
    BAND_RANK,
    BLEND_LEXICAL_WEIGHT,
    BLEND_SEMANTIC_WEIGHT,
    COUNTER_EVIDENCE_THRESHOLD,
    MAX_CITED_BY_TIEBREAK,
    SEMANTIC_FIT_WEIGHT,
    SEMANTIC_SUPPORT_WEIGHT,
    DecisionVerdict,
    QualitativeDecision,
    RelevanceBand,
    RelevanceContext,
    RelevanceVerdict,
    StudyType,
    candidate_url_priority,
    candidate_with_effective_abstract,
    non_negative_int,
    normalized_title_key,
    prepare_context_profile,
)
from essay_writer.domain.source_identity import (
    collect_retracted_candidate_index,
    dedupe_candidate_entries,
    find_matching_dedup_slot,
    is_preprint_doi,
    is_retracted_or_twin_candidate,
    is_retracted_source,
)


def select_decision_batch_indices(
    candidates: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
    *,
    max_items: int = 25,
    prefer_cocitation: bool = False,
) -> list[int]:
    """Select unique, non-retracted, non-off-topic candidate indices up to ``max_items``."""
    if isinstance(max_items, bool) or not isinstance(max_items, int) or max_items <= 0:
        return []
    profile = prepare_context_profile(context)
    retracted_dois, retracted_titles = collect_retracted_candidate_index(
        candidates, normalized_title_key
    )
    eligible: list[tuple[int, Mapping[str, Any], int, float, int]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping) or is_retracted_or_twin_candidate(
            cand, retracted_dois, retracted_titles, normalized_title_key
        ):
            continue
        eval_cand = candidate_with_effective_abstract(cand)
        verdict, lex_score, _cites = relevance_scoring.evaluate_candidate(
            eval_cand, context, profile
        )
        if verdict.band == "off_topic":
            continue
        co_cites = non_negative_int(cand.get("co_citation_count")) if prefer_cocitation else 0
        raw_cites = non_negative_int(cand.get("cited_by_count"))
        eligible.append((idx, cand, co_cites, lex_score, raw_cites))

    eligible.sort(key=lambda item: (-item[2], -round(item[3], 6), -item[4], item[0]))

    selected: list[int] = []
    selected_cands: list[Mapping[str, Any]] = []
    doi_to_slot: dict[str, int] = {}
    title_to_slots: dict[str, list[int]] = {}
    for idx, cand, _co_cites, _lex_score, _raw_cites in eligible:
        doi_key = canonical_doi(cand.get("doi"))
        title_key = normalized_title_key(cand.get("title"))
        if (
            find_matching_dedup_slot(
                cand, doi_key, title_key, doi_to_slot, title_to_slots, selected_cands
            )
            is not None
        ):
            continue
        slot = len(selected_cands)
        selected_cands.append(cand)
        if doi_key:
            doi_to_slot[doi_key] = slot
        if title_key:
            title_to_slots.setdefault(title_key, []).append(slot)
        selected.append(idx)
        if len(selected) >= max_items:
            break
    return selected


def _qualitative_decision_reason(
    band: RelevanceBand,
    study_type: StudyType,
    *,
    title_only: bool,
) -> str:
    type_label = {
        "empirical_study": "empirical study",
        "review_or_meta_analysis": "review or meta-analysis",
        "policy_or_theoretical": "policy or theoretical work",
        "other_or_unclear_type": "other or unclear study type",
    }[study_type]
    scope = "title and topic" if title_only else "title and abstract"
    if band == "strong":
        return f"Strong disciplinary and argument alignment ({type_label}) across {scope}."
    if band == "partial":
        return f"Partial disciplinary and argument alignment ({type_label}) across {scope}."
    return f"Limited disciplinary or argument alignment ({type_label})."


def apply_decision_verdicts[CandidateT: Mapping[str, Any]](
    candidates: Sequence[CandidateT],
    verdicts_by_index: Mapping[int, DecisionVerdict],
    context: RelevanceContext,
    *,
    dedupe_by_doi: bool = False,
    apply_max_downloads: bool = False,
    skip_off_topic: bool | None = None,
    prefer_cocitation: bool = False,
) -> list[tuple[CandidateT, QualitativeDecision]]:
    """Blend neural DecisionVerdicts with lexical relevance into qualitative-only ranked outcomes."""
    profile = prepare_context_profile(context)
    effective_skip = context.skip_off_topic if skip_off_topic is None else skip_off_topic
    retracted_dois, retracted_titles = collect_retracted_candidate_index(
        candidates, normalized_title_key
    )

    doi_verdicts: dict[str, DecisionVerdict] = {}
    title_verdicts: dict[str, list[tuple[str, DecisionVerdict]]] = {}
    for v_idx, raw_dv in verdicts_by_index.items():
        dv_obj: object = raw_dv
        if not isinstance(dv_obj, DecisionVerdict):
            continue
        if isinstance(v_idx, bool) or not isinstance(v_idx, int):
            continue
        if v_idx < 0 or v_idx >= len(candidates):
            continue
        v_cand = candidates[v_idx]
        if not isinstance(v_cand, Mapping):
            continue
        v_doi = canonical_doi(v_cand.get("doi"))
        if v_doi and v_doi not in doi_verdicts:
            doi_verdicts[v_doi] = raw_dv
        v_title = normalized_title_key(v_cand.get("title"))
        if v_title:
            title_verdicts.setdefault(v_title, []).append((v_doi, raw_dv))

    entries: list[tuple[CandidateT, QualitativeDecision, float, int, int, int, int]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping):
            continue
        eval_cand = candidate_with_effective_abstract(cand)
        lex_verdict, lex_score, lex_cites = relevance_scoring.evaluate_candidate(
            eval_cand, context, profile
        )
        co_cites = non_negative_int(cand.get("co_citation_count"))
        raw_cites = min(non_negative_int(cand.get("cited_by_count")), MAX_CITED_BY_TIEBREAK)
        effective_cand: CandidateT = cand

        if is_retracted_or_twin_candidate(
            cand, retracted_dois, retracted_titles, normalized_title_key
        ):
            if not is_retracted_source(cand):
                effective_cand = {**cand, "retracted": True}  # type: ignore[assignment]
            outcome = QualitativeDecision(
                verdict=RelevanceVerdict(
                    band="off_topic",
                    matched_terms=lex_verdict.matched_terms,
                    matched_bigrams=lex_verdict.matched_bigrams,
                    title_only=lex_verdict.title_only,
                    reason="Retracted source excluded.",
                ),
                study_type=None,
                demoted=False,
                check_needed=False,
                decision_applied=False,
            )
            sort_score = 0.0
            capped_cites = 0
        elif lex_verdict.band == "off_topic":
            outcome = QualitativeDecision(
                verdict=lex_verdict,
                study_type=None,
                demoted=False,
                check_needed=False,
                decision_applied=False,
            )
            sort_score = min(1.0, max(0.0, lex_score))
            capped_cites = raw_cites if prefer_cocitation else 0
        else:
            entry_dv = verdicts_by_index.get(idx)
            dv = entry_dv if isinstance(entry_dv, DecisionVerdict) else None
            if dv is None:
                cand_doi = canonical_doi(cand.get("doi"))
                if cand_doi and cand_doi in doi_verdicts:
                    dv = doi_verdicts[cand_doi]
                else:
                    cand_title = normalized_title_key(cand.get("title"))
                    for v_doi, v_dv in title_verdicts.get(cand_title, ()):
                        if (
                            not cand_doi
                            or not v_doi
                            or cand_doi == v_doi
                            or is_preprint_doi(cand_doi) != is_preprint_doi(v_doi)
                        ):
                            dv = v_dv
                            break
            if dv is None:
                outcome = QualitativeDecision(
                    verdict=lex_verdict,
                    study_type=None,
                    demoted=False,
                    check_needed=False,
                    decision_applied=False,
                )
                sort_score = min(1.0, max(0.0, lex_score))
                capped_cites = raw_cites if prefer_cocitation else lex_cites
            else:
                lex_norm = min(1.0, max(0.0, lex_score))
                f = dv.discipline_fit
                s = dv.supports_argument
                sem = (SEMANTIC_FIT_WEIGHT * f) + (SEMANTIC_SUPPORT_WEIGHT * s)
                blended = (BLEND_LEXICAL_WEIGHT * lex_norm) + (BLEND_SEMANTIC_WEIGHT * sem)
                is_low_fit = (f < 0.30) or (s < 0.20)
                is_borderline = (f < 0.50) or (s < 0.45)
                study_type: StudyType = dv.study_type  # type: ignore[assignment]
                if min(f, s) >= 0.55 and sem >= 0.62 and blended >= 0.60:
                    non_borderline_band: RelevanceBand = "strong"
                elif blended >= 0.38:
                    non_borderline_band = "partial"
                else:
                    non_borderline_band = "weak"

                offers_counter = (
                    dv.counter_evidence is not None
                    and dv.counter_evidence >= COUNTER_EVIDENCE_THRESHOLD
                )
                if lex_verdict.title_only:
                    if not is_low_fit and is_borderline and f >= 0.65 and blended >= 0.60:
                        final_band: RelevanceBand = "partial"
                        demoted = BAND_RANK[final_band] < BAND_RANK[lex_verdict.band]
                        check_needed = True
                        reason = (
                            "Title-only record shows strong discipline fit; "
                            "verify full text before citing."
                        )
                    elif is_low_fit or is_borderline:
                        final_band = "weak"
                        demoted = BAND_RANK[final_band] < BAND_RANK[lex_verdict.band]
                        check_needed = True
                        reason = (
                            "Title-only record shows limited discipline or argument support; "
                            "verify full text before citing."
                        )
                    else:
                        final_band = non_borderline_band
                        demoted = BAND_RANK[final_band] < BAND_RANK[lex_verdict.band]
                        check_needed = False
                        reason = _qualitative_decision_reason(
                            final_band, study_type, title_only=True
                        )
                elif is_low_fit:
                    final_band = "off_topic"
                    demoted = True
                    check_needed = False
                    reason = "Demoted: low discipline or argument fit in abstract."
                elif is_borderline:
                    final_band = "weak"
                    demoted = BAND_RANK[final_band] < BAND_RANK[lex_verdict.band]
                    check_needed = False
                    reason = "Limited discipline or argument support."
                else:
                    final_band = non_borderline_band
                    demoted = BAND_RANK[final_band] < BAND_RANK[lex_verdict.band]
                    check_needed = False
                    reason = _qualitative_decision_reason(final_band, study_type, title_only=False)
                outcome = QualitativeDecision(
                    verdict=RelevanceVerdict(
                        band=final_band,
                        matched_terms=lex_verdict.matched_terms,
                        matched_bigrams=lex_verdict.matched_bigrams,
                        title_only=lex_verdict.title_only,
                        reason=reason,
                    ),
                    study_type=study_type,
                    demoted=demoted,
                    check_needed=check_needed,
                    decision_applied=True,
                    offers_counter_evidence=offers_counter,
                )
                sort_score = blended
                capped_cites = raw_cites if (final_band != "off_topic" or prefer_cocitation) else 0

        if effective_skip and outcome.verdict.band == "off_topic":
            continue
        entries.append(
            (
                effective_cand,
                outcome,
                sort_score,
                co_cites,
                capped_cites,
                candidate_url_priority(effective_cand),
                idx,
            )
        )

    if dedupe_by_doi and entries:

        def _merge_decision(
            prev: tuple[CandidateT, QualitativeDecision, float, int, int, int, int],
            curr: tuple[CandidateT, QualitativeDecision, float, int, int, int, int],
            merge_meta: Callable[[CandidateT, CandidateT], CandidateT],
        ) -> tuple[CandidateT, QualitativeDecision, float, int, int, int, int]:
            prev_cand, prev_outcome, prev_score, prev_co, prev_cites, prev_prio, prev_idx = prev
            cand, outcome, sort_score, co_cites, capped_cites, url_prio, _idx = curr
            prev_rank = (
                1 if prev_outcome.decision_applied else 0,
                BAND_RANK[prev_outcome.verdict.band],
                round(prev_score, 6),
                prev_cites,
            )
            curr_rank = (
                1 if outcome.decision_applied else 0,
                BAND_RANK[outcome.verdict.band],
                round(sort_score, 6),
                capped_cites,
            )
            if url_prio > prev_prio or (url_prio == prev_prio and curr_rank > prev_rank):
                winner_cand, winner_prio = merge_meta(cand, prev_cand), url_prio
            else:
                winner_cand, winner_prio = merge_meta(prev_cand, cand), prev_prio
            best_outcome, best_score, best_cites = (
                (outcome, sort_score, capped_cites)
                if curr_rank > prev_rank
                else (prev_outcome, prev_score, prev_cites)
            )
            return (
                winner_cand,
                best_outcome,
                best_score,
                max(prev_co, co_cites),
                best_cites,
                winner_prio,
                prev_idx,
            )

        entries = dedupe_candidate_entries(
            entries,
            get_candidate=lambda item: item[0],
            title_key_fn=normalized_title_key,
            merge_entries=_merge_decision,
        )

    entries.sort(
        key=lambda item: (
            -BAND_RANK[item[1].verdict.band],
            -(item[3] if prefer_cocitation else 0),
            -round(item[2], 6),
            -item[4],
            0 if item[1].decision_applied else 1,
            item[6],
        )
    )

    if apply_max_downloads and context.max_downloads is not None:
        entries = entries[: context.max_downloads]

    return [(item[0], item[1]) for item in entries]


def rank_snowball_candidates(
    candidates: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
) -> list[tuple[dict[str, Any], RelevanceVerdict]]:
    """Rank snowball candidates by band, co-citation count, internal score, and citations.

    Always uses ``skip_off_topic=False`` so seminal co-cited classics remain visible
    alongside qualitative ``RelevanceVerdict`` metadata (zero numeric scores exposed).
    """
    effective_ctx = (
        context
        if (not context.skip_off_topic and context.max_downloads is None)
        else RelevanceContext(
            question=context.question,
            sub_questions=context.sub_questions,
            rubric_criteria=context.rubric_criteria,
            skip_off_topic=False,
            max_downloads=None,
            section_claims=context.section_claims,
        )
    )
    profile = prepare_context_profile(effective_ctx)

    entries: list[tuple[dict[str, Any], RelevanceVerdict, int, float, int, int]] = []
    for idx, cand in enumerate(candidates):
        raw_cand: object = cand
        if not isinstance(raw_cand, Mapping):
            continue
        eval_cand = candidate_with_effective_abstract(cand)
        verdict, score, _band_cites = relevance_scoring.evaluate_candidate(
            eval_cand, effective_ctx, profile
        )
        co_cites = non_negative_int(cand.get("co_citation_count"))
        capped_cites = min(non_negative_int(cand.get("cited_by_count")), MAX_CITED_BY_TIEBREAK)
        entries.append((dict(cand), verdict, co_cites, score, capped_cites, idx))

    entries.sort(
        key=lambda item: (
            -BAND_RANK[item[1].band],
            -item[2],
            -round(item[3], 6),
            -item[4],
            item[5],
        )
    )
    return [(item[0], item[1]) for item in entries]
