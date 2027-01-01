"""Pure, zero-I/O lexical candidate relevance evaluation, ranking, deduplication, and summaries."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from camp_cite.identifiers import canonical_doi
from essay_writer.domain.relevance_lexicon import (
    ACADEMIC_BOILERPLATE_TERMS,
    ESSAY_TASK_VERBS,
)
from essay_writer.domain.relevance_models import (
    BAND_RANK,
    MAX_CITED_BY_TIEBREAK,
    MAX_SUMMARY_ABSTRACT_CHARS,
    MAX_SUMMARY_ITEMS,
    TITLE_ONLY_ABSTRACT_THRESHOLD,
    ContextProfile,
    RelevanceBand,
    RelevanceContext,
    RelevanceVerdict,
    adjacent_bigrams,
    candidate_primary_topic,
    candidate_url_priority,
    candidate_venue,
    clamp_text,
    http_url,
    is_placeholder_abstract,
    non_negative_int,
    normalized_title_key,
    prepare_context_profile,
    sanitize_evidence_text,
    tokenize_academic_terms,
)
from essay_writer.domain.source_identity import (
    collect_retracted_candidate_index,
    dedupe_candidate_entries,
    is_retracted_or_twin_candidate,
    is_retracted_source,
    sanitize_remote_text,
)


def evaluate_candidate(
    candidate: Mapping[str, Any],
    context: RelevanceContext,
    profile: ContextProfile | None = None,
) -> tuple[RelevanceVerdict, float, int]:
    """Compute qualitative verdict, internal lexical score, and capped citation tie-break."""
    if profile is None:
        profile = prepare_context_profile(context)
    (
        query_weights,
        q_set,
        sub_set,
        claim_set,
        disabled_boilerplate,
        query_bigrams,
        denom,
    ) = profile

    title_raw = candidate.get("title")
    abstract_raw = candidate.get("abstract")
    abstract_text = abstract_raw if isinstance(abstract_raw, str) else ""
    if abstract_text and is_placeholder_abstract(abstract_text):
        abstract_text = ""
    abstract_tokens = tokenize_academic_terms(abstract_text)
    title_only = len(abstract_tokens) < TITLE_ONLY_ABSTRACT_THRESHOLD

    if not query_weights:
        return (
            RelevanceVerdict(
                band="weak",
                matched_terms=(),
                matched_bigrams=(),
                title_only=title_only,
                reason="No query terms provided.",
            ),
            0.0,
            0,
        )

    topic_str = candidate_primary_topic(candidate)

    title_tokens = tokenize_academic_terms(title_raw if isinstance(title_raw, str) else "")
    topic_tokens = tokenize_academic_terms(topic_str)

    title_set = set(title_tokens)
    abstract_set = set(abstract_tokens)
    topic_set = set(topic_tokens)
    all_cand_terms = title_set | abstract_set | topic_set

    matched_list: list[str] = []
    weighted_sum = 0.0
    core_topic_hits = 0
    non_boilerplate_core_hits = 0

    for term, q_weight in query_weights.items():
        if term not in all_cand_terms:
            continue
        matched_list.append(term)
        if term in q_set or term in sub_set or term in claim_set:
            core_topic_hits += 1
            if term not in ACADEMIC_BOILERPLATE_TERMS or term in disabled_boilerplate:
                non_boilerplate_core_hits += 1
        in_title = term in title_set
        in_topic = term in topic_set
        in_abstract = term in abstract_set
        field_base = 0.65
        if in_title:
            field_base = 1.0
        elif in_topic:
            field_base = 0.75
        extra_fields = (1 if in_title else 0) + (1 if in_topic else 0) + (1 if in_abstract else 0)
        field_mult = min(1.2, field_base + 0.15 * max(0, extra_fields - 1))
        weighted_sum += q_weight * field_mult

    title_bigrams = adjacent_bigrams(title_tokens)
    abstract_bigrams = adjacent_bigrams(abstract_tokens)
    topic_bigrams = adjacent_bigrams(topic_tokens)

    matched_bigrams_list: list[str] = []
    bigram_bonus = 0.0
    for bg in sorted(query_bigrams):
        if bg in title_bigrams:
            matched_bigrams_list.append(f"{bg[0]} {bg[1]}")
            bigram_bonus += 0.18
        elif bg in abstract_bigrams or bg in topic_bigrams:
            matched_bigrams_list.append(f"{bg[0]} {bg[1]}")
            bigram_bonus += 0.10
    bigram_bonus = min(0.35, bigram_bonus)

    if title_only:
        title_topic_size = len(title_set | topic_set)
        effective_denom = max(1.0, min(denom, max(2.0, title_topic_size * 1.15)))
    else:
        effective_denom = denom

    score = (weighted_sum / effective_denom) + bigram_bonus

    has_core_query = bool(q_set or sub_set or claim_set)
    qualifies_topic = (
        (non_boilerplate_core_hits >= 1) if has_core_query else (len(matched_list) >= 1)
    )

    band: RelevanceBand
    if not qualifies_topic or score < 0.06:
        band = "off_topic"
        reason = "No substantive topical overlap with the assignment question."
    elif score >= 0.55 and (len(matched_list) >= 2 or len(query_weights) == 1):
        band = "strong"
        reason = (
            "Strong title/topic alignment with the assignment question."
            if title_only
            else "Strong topical and phrase alignment across title and abstract."
        )
    elif score >= 0.25:
        band = "partial"
        reason = (
            "Partial title/topic alignment with the assignment question."
            if title_only
            else "Partial topical alignment with key question terms."
        )
    else:
        band = "weak"
        reason = "Limited topical overlap with the assignment question."

    raw_cites = non_negative_int(candidate.get("cited_by_count"))
    capped_cites = min(raw_cites, MAX_CITED_BY_TIEBREAK) if band != "off_topic" else 0

    verdict = RelevanceVerdict(
        band=band,
        matched_terms=tuple(matched_list),
        matched_bigrams=tuple(matched_bigrams_list),
        title_only=title_only,
        reason=reason,
    )
    return verdict, score, capped_cites


def _persisted_decision_verdict(
    candidate: Mapping[str, Any],
    lex_verdict: RelevanceVerdict,
) -> RelevanceVerdict:
    if is_retracted_source(candidate):
        return RelevanceVerdict(
            band="off_topic",
            matched_terms=lex_verdict.matched_terms,
            matched_bigrams=lex_verdict.matched_bigrams,
            title_only=lex_verdict.title_only,
            reason="Retracted source excluded.",
        )
    if lex_verdict.band == "off_topic":
        return lex_verdict
    raw_dec = candidate.get("decision")
    if not isinstance(raw_dec, Mapping):
        return lex_verdict
    raw_band = raw_dec.get("band")
    if raw_band not in BAND_RANK:
        return lex_verdict
    band: RelevanceBand = raw_band
    raw_reason = raw_dec.get("reason")
    reason = (
        sanitize_evidence_text(raw_reason, max_chars=240)
        if isinstance(raw_reason, str) and raw_reason.strip()
        else lex_verdict.reason
    )
    return RelevanceVerdict(
        band=band,
        matched_terms=lex_verdict.matched_terms,
        matched_bigrams=lex_verdict.matched_bigrams,
        title_only=lex_verdict.title_only,
        reason=reason,
    )


def _evaluate_candidate_honoring_decision(
    candidate: Mapping[str, Any],
    context: RelevanceContext,
    profile: ContextProfile | None = None,
) -> tuple[RelevanceVerdict, float, int]:
    lex_verdict, score, capped_cites = evaluate_candidate(candidate, context, profile)
    verdict = _persisted_decision_verdict(candidate, lex_verdict)
    if verdict.band == "off_topic":
        capped_cites = 0
    return verdict, score, capped_cites


def score_candidate_relevance(
    candidate: Mapping[str, Any],
    context: RelevanceContext,
) -> RelevanceVerdict:
    """Classify a candidate source into ``strong | partial | weak | off_topic``."""
    verdict, _score, _cites = _evaluate_candidate_honoring_decision(candidate, context)
    return verdict


def _candidate_order_position(
    candidate: Mapping[str, Any],
    order_map: Mapping[str, int] | None,
) -> int:
    if not order_map:
        return 0
    doi_key = canonical_doi(candidate.get("doi"))
    if doi_key:
        pos = order_map.get(f"doi:{doi_key}")
        if pos is not None:
            return pos
    title_key = normalized_title_key(candidate.get("title"))
    if title_key:
        pos = order_map.get(f"title:{title_key}")
        if pos is not None:
            return pos
    return len(order_map)


type _RankedEntry[CandidateT: Mapping[str, Any]] = tuple[
    CandidateT, RelevanceVerdict, int, float, int, int, int
]


def _dedupe_ranked_entries[CandidateT: Mapping[str, Any]](
    entries: Sequence[_RankedEntry[CandidateT]],
) -> list[_RankedEntry[CandidateT]]:
    def _merge(
        prev: _RankedEntry[CandidateT],
        curr: _RankedEntry[CandidateT],
        merge_meta: Callable[[CandidateT, CandidateT], CandidateT],
    ) -> _RankedEntry[CandidateT]:
        prev_cand, prev_verdict, prev_order, prev_score, prev_cites, prev_prio, prev_idx = prev
        cand, verdict, order_pos, score, capped_cites, url_prio, _idx = curr
        prev_rank = (BAND_RANK[prev_verdict.band], -prev_order, round(prev_score, 6), prev_cites)
        curr_rank = (BAND_RANK[verdict.band], -order_pos, round(score, 6), capped_cites)
        if url_prio > prev_prio or (url_prio == prev_prio and curr_rank > prev_rank):
            winner_cand, winner_prio = merge_meta(cand, prev_cand), url_prio
        else:
            winner_cand, winner_prio = merge_meta(prev_cand, cand), prev_prio
        best_v, best_o, best_s, best_c = (
            (verdict, order_pos, score, capped_cites)
            if curr_rank > prev_rank
            else (prev_verdict, prev_order, prev_score, prev_cites)
        )
        return (winner_cand, best_v, best_o, best_s, best_c, winner_prio, prev_idx)

    return dedupe_candidate_entries(
        entries,
        get_candidate=lambda item: item[0],
        title_key_fn=normalized_title_key,
        merge_entries=_merge,
    )


def _rank_and_filter_with_verdicts[CandidateT: Mapping[str, Any]](
    candidates: Sequence[CandidateT],
    context: RelevanceContext,
    *,
    dedupe_by_doi: bool = False,
    apply_max_downloads: bool = True,
    decision_order: Sequence[str] | None = None,
) -> list[tuple[CandidateT, RelevanceVerdict]]:
    profile = prepare_context_profile(context)
    order_map: dict[str, int] | None = None
    if decision_order:
        order_map = {}
        for pos, key in enumerate(decision_order):
            if isinstance(key, str) and key:
                order_map.setdefault(key, pos)

    retracted_dois, retracted_titles = collect_retracted_candidate_index(
        candidates, normalized_title_key
    )
    entries: list[_RankedEntry[CandidateT]] = []
    for idx, cand in enumerate(candidates):
        if not isinstance(cand, Mapping):
            continue
        if is_retracted_or_twin_candidate(
            cand, retracted_dois, retracted_titles, normalized_title_key
        ):
            if context.skip_off_topic:
                continue
            verdict = RelevanceVerdict(band="off_topic", reason="Retracted source excluded.")
            entries.append(
                (cand, verdict, _candidate_order_position(cand, order_map), 0.0, 0, 0, idx)
            )
            continue
        verdict, score, capped_cites = _evaluate_candidate_honoring_decision(cand, context, profile)
        if context.skip_off_topic and verdict.band == "off_topic":
            continue
        order_pos = _candidate_order_position(cand, order_map)
        entries.append(
            (cand, verdict, order_pos, score, capped_cites, candidate_url_priority(cand), idx)
        )

    if dedupe_by_doi and entries:
        entries = _dedupe_ranked_entries(entries)

    entries.sort(
        key=lambda item: (
            -BAND_RANK[item[1].band],
            item[2],
            -round(item[3], 6),
            -item[4],
            item[6],
        )
    )
    if apply_max_downloads and context.max_downloads is not None:
        entries = entries[: context.max_downloads]
    return [(item[0], item[1]) for item in entries]


def rank_and_filter_candidates[CandidateT: Mapping[str, Any]](
    candidates: Sequence[CandidateT],
    context: RelevanceContext,
    *,
    dedupe_by_doi: bool = False,
    decision_order: Sequence[str] | None = None,
) -> list[CandidateT]:
    """Rank candidates ``strong -> partial -> weak``, optionally DOI/title dedupe and cap."""
    ranked = _rank_and_filter_with_verdicts(
        candidates,
        context,
        dedupe_by_doi=dedupe_by_doi,
        apply_max_downloads=True,
        decision_order=decision_order,
    )
    return [cand for cand, _verdict in ranked]


def find_uncovered_terms(
    hits: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
    *,
    max_terms: int = 12,
) -> list[str]:
    """Return question/sub-question content terms appearing in zero non-``off_topic`` hits."""
    limit = max(0, max_terms)
    if limit == 0:
        return []

    target_terms: list[str] = []
    seen_targets: set[str] = set()
    for text in (context.question, *context.sub_questions):
        for term in tokenize_academic_terms(text):
            if term in ESSAY_TASK_VERBS or term in seen_targets:
                continue
            seen_targets.add(term)
            target_terms.append(term)
    if not target_terms:
        return []

    profile = prepare_context_profile(context)
    covered: set[str] = set()
    for hit in hits:
        raw_hit: object = hit
        if not isinstance(raw_hit, Mapping):
            continue
        verdict, _score, _cites = _evaluate_candidate_honoring_decision(hit, context, profile)
        if verdict.band == "off_topic":
            continue
        title = hit.get("title")
        abstract = hit.get("abstract")
        topic = candidate_primary_topic(hit)
        if isinstance(title, str) and title:
            covered.update(tokenize_academic_terms(title))
        if isinstance(abstract, str) and abstract:
            covered.update(tokenize_academic_terms(abstract))
        if topic:
            covered.update(tokenize_academic_terms(topic))

    return [term for term in target_terms if term not in covered][:limit]


def summarize_candidates_for_host(
    hits: Sequence[Mapping[str, Any]],
    context: RelevanceContext,
    *,
    max_items: int = 25,
    max_abstract_chars: int = 250,
    decision_order: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Build a deduped, relevance-ordered compact candidate summary."""
    limit = max(0, min(max_items, MAX_SUMMARY_ITEMS))
    if limit == 0:
        return []
    abstract_limit = max(0, min(max_abstract_chars, MAX_SUMMARY_ABSTRACT_CHARS))
    ranked = _rank_and_filter_with_verdicts(
        hits,
        context,
        dedupe_by_doi=True,
        apply_max_downloads=False,
        decision_order=decision_order,
    )
    out: list[dict[str, Any]] = []
    for hit, verdict in ranked[:limit]:
        raw_year = hit.get("year")
        if isinstance(raw_year, int) and not isinstance(raw_year, bool):
            year_str = str(raw_year)
        elif isinstance(raw_year, str) and raw_year.strip():
            year_str = sanitize_remote_text(raw_year)[:16]
        else:
            year_str = ""

        abstract_clean = sanitize_remote_text(hit.get("abstract"))
        snippet = clamp_text(abstract_clean, abstract_limit)
        has_open_pdf = bool(http_url(hit.get("pdf_url")) or http_url(hit.get("oa_url")))
        out.append(
            {
                "title": sanitize_remote_text(hit.get("title"))[:300],
                "year": year_str,
                "venue": candidate_venue(hit),
                "doi": canonical_doi(hit.get("doi")),
                "cited_by_count": non_negative_int(hit.get("cited_by_count")),
                "primary_topic": candidate_primary_topic(hit),
                "relevance_band": verdict.band,
                "matched_terms": list(verdict.matched_terms[:10]),
                "has_open_pdf": has_open_pdf,
                "abstract_snippet": snippet,
            }
        )
    return out
