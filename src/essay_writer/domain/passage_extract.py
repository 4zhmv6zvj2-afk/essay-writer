"""Pure, zero-I/O passage extraction, numeric fact extraction, and claim grounding assessment."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from essay_writer.domain.manuscript_codec import (
    is_non_page_locator,
    strip_citation_markers,
)
from essay_writer.domain.numeric_grounding import (
    extract_numeric_facts_v2,
    extract_passage_raw_nums,
    select_best_weighted_span,
    unwrap_line_hyphens,
)
from essay_writer.domain.page_map_lookup import lookup_page_map_text
from essay_writer.domain.relevance_lexicon import (
    ACADEMIC_BOILERPLATE_TERMS,
    ESSAY_TASK_VERBS,
)
from essay_writer.domain.relevance_models import (
    BOILERPLATE_WEIGHT,
    SENTENCE_BREAK_RE,
    ClaimGroundingResult,
    MatchMode,
    PassageExtract,
    SupportSignal,
    adjacent_bigrams,
    clamp_text,
    tokenize_academic_terms,
)
from essay_writer.domain.source_identity import BIDI_AND_CONTROL_TRANS
from essay_writer.domain.source_page_extract import (
    EXPLICIT_PAGE_HEADER_RE,
    extract_full_page_text_raw,
    standalone_page_token,
)


def _split_into_segments(text: str, max_chars: int) -> list[str]:
    """Split dehyphenated text into clean line/sentence segments in linear time."""
    segments: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if standalone_page_token(stripped) is not None:
            continue
        m_hdr = EXPLICIT_PAGE_HEADER_RE.match(stripped)
        if m_hdr is not None:
            rest = m_hdr.group(2).strip()
            if not rest:
                continue
            stripped = rest
        if len(stripped) > max_chars:
            parts = [p.strip() for p in SENTENCE_BREAK_RE.split(stripped) if p.strip()]
            segments.extend(parts or [stripped])
        else:
            segments.append(stripped)
    return segments


def extract_best_passage(
    source_text: str,
    query_text: str,
    *,
    page: str | None = None,
    max_chars: int = 600,
    max_page_chars: int = 12_000,
) -> PassageExtract:
    """Extract the best matching passage window from a cited page or full source text.

    Matches ``[p. ...]``, ``--- Page N ---``, ``[Page N]``, and standalone page markers
    up to ``max_page_chars``, rejoins hyphenated PDF line-wraps (``-\\n`` before lowercase
    letters), and selects the highest-overlap multi-line/sentence window up to ``max_chars``
    in strictly linear O(N) time.
    """
    if max_chars <= 0:
        return PassageExtract(
            text="", page=None, page_matched=False, matched_terms=(), truncated=True
        )
    if not isinstance(source_text, str) or not source_text.strip():
        return PassageExtract(
            text="", page=None, page_matched=False, matched_terms=(), truncated=False
        )

    page_limit = max(max_chars, max_page_chars)
    matched_page: str | None = None
    page_matched = False
    page_clipped = False
    scope_text = source_text

    if isinstance(page, str) and page.strip():
        extracted_page, matched_tok, clipped, _explicit = extract_full_page_text_raw(
            source_text,
            page,
            max_page_chars=page_limit,
        )
        if extracted_page is not None:
            scope_text = extracted_page
            matched_page = matched_tok
            page_matched = True
            page_clipped = clipped

    dehyphenated = unwrap_line_hyphens(scope_text)
    segments = _split_into_segments(dehyphenated, max_chars)
    if not segments:
        fallback = " ".join(dehyphenated.split())
        clamped = clamp_text(fallback, max_chars)
        return PassageExtract(
            text=clamped,
            page=matched_page,
            page_matched=page_matched,
            matched_terms=(),
            truncated=page_clipped or len(fallback) > max_chars,
        )

    raw_q_tokens = tokenize_academic_terms(query_text)
    q_tokens = [tok for tok in raw_q_tokens if tok not in ESSAY_TASK_VERBS] or raw_q_tokens
    q_facts_ordered = extract_key_numeric_facts(query_text)
    q_facts = frozenset(q_facts_ordered)
    q_raw_nums = extract_passage_raw_nums(strip_citation_markers(query_text))
    if not q_tokens and not q_facts and not q_raw_nums:
        joined_leading = " ".join(segments)
        clamped = clamp_text(joined_leading, max_chars)
        return PassageExtract(
            text=clamped,
            page=matched_page,
            page_matched=page_matched,
            matched_terms=(),
            truncated=page_clipped or len(joined_leading) > max_chars,
        )

    q_weights: dict[str, float] = {}
    for tok in q_tokens:
        if tok not in q_weights:
            q_weights[tok] = BOILERPLATE_WEIGHT if tok in ACADEMIC_BOILERPLATE_TERMS else 1.0
    for fact in q_facts_ordered:
        q_weights[f"\0f:{fact}"] = 2.5
    for num in sorted(q_raw_nums):
        q_weights[f"\0r:{num}"] = 1.5
    q_bigrams = adjacent_bigrams(q_tokens)

    scan_nums = len(segments) > 1
    seg_matched_terms: list[frozenset[str]] = []
    seg_matched_bigrams: list[frozenset[tuple[str, str]]] = []
    for seg in segments:
        s_toks = tokenize_academic_terms(seg)
        hits = {tok for tok in s_toks if tok in q_weights}
        if scan_nums or not hits:
            if q_raw_nums:
                hits.update(
                    f"\0r:{n}"
                    for n in extract_passage_raw_nums(strip_citation_markers(seg))
                    if n in q_raw_nums
                )
            if q_facts and (scan_nums or not hits):
                hits.update(f"\0f:{f}" for f in extract_key_numeric_facts(seg) if f in q_facts)
        seg_matched_terms.append(frozenset(hits))
        if q_bigrams and len(s_toks) >= 2:
            seg_matched_bigrams.append(frozenset(adjacent_bigrams(s_toks) & q_bigrams))
        else:
            seg_matched_bigrams.append(frozenset())

    best_score, best_span, best_terms = select_best_weighted_span(
        segments, seg_matched_terms, seg_matched_bigrams, q_weights, max_chars
    )

    if best_score <= 0.0:
        joined = " ".join(segments)
        clamped = clamp_text(joined, max_chars)
        return PassageExtract(
            text=clamped,
            page=matched_page,
            page_matched=page_matched,
            matched_terms=(),
            truncated=page_clipped or len(joined) > max_chars,
        )

    start_i, end_i = best_span
    window_text = " ".join(segments[start_i : end_i + 1]).strip()
    clamped = clamp_text(window_text, max_chars)
    was_truncated = (
        page_clipped or len(window_text) > max_chars or start_i > 0 or end_i < len(segments) - 1
    )
    return PassageExtract(
        text=clamped,
        page=matched_page,
        page_matched=page_matched,
        matched_terms=best_terms,
        truncated=was_truncated,
    )


def extract_key_numeric_facts(text: str) -> tuple[str, ...]:
    """Extract normalized signed, scaled, half-up-rounded numeric facts in linear O(N) time.

    Ignores citation years (1900-2099), page numbers (``p. 12``, ``pp. 12-14``),
    and legal locators (``s. 12``, ``para. 4``, ``Art. 8``).
    """
    return extract_numeric_facts_v2(
        text,
        clean_text_fn=strip_citation_markers,
        bidi_trans=BIDI_AND_CONTROL_TRANS,
    )


def _num_fallback_supported(
    source_text: str,
    resolved_nums: frozenset[str],
    unique_q: Sequence[str],
    slice_substantive_count: int,
) -> bool:
    unique_substantive = frozenset(t for t in unique_q if t not in ACADEMIC_BOILERPLATE_TERMS)
    if not unique_substantive:
        return False
    for seg in SENTENCE_BREAK_RE.split(unwrap_line_hyphens(source_text)):
        if seg.strip() and any(num in resolved_nums for num in extract_key_numeric_facts(seg)):
            seg_sub = len(unique_substantive.intersection(tokenize_academic_terms(seg)))
            if seg_sub > slice_substantive_count or seg_sub == len(unique_substantive):
                return True
    return False


def assess_claim_grounding(
    sentence_text: str,
    source_text: str | None,
    *,
    page: str | None = None,
    page_map: Mapping[str, str] | None = None,
    secondary_primary_author: str | None = None,
    peer_source_texts: Sequence[tuple[str, str | None]] = (),
    max_excerpt_chars: int = 600,
    include_excerpt: bool = True,
    source_id: str | None = None,
    source_numeric_cache: dict[str, frozenset[str]] | None = None,
    source_token_cache: dict[str, frozenset[str]] | None = None,
) -> ClaimGroundingResult:
    """Assess qualitative claim-to-source grounding and extract a bounded evidence excerpt."""
    if max_excerpt_chars <= 0:
        raise ValueError("max_excerpt_chars must be positive")
    if not isinstance(source_text, str) or not source_text.strip():
        return ClaimGroundingResult(
            excerpt="",
            match_mode="none",
            support_signal="unassessable_no_text",
        )

    def _cached_full_tokens(sid: str | None, text: str) -> frozenset[str]:
        if source_token_cache is not None and sid:
            cached = source_token_cache.get(sid)
            if cached is not None:
                return cached
        tokens = frozenset(tokenize_academic_terms(unwrap_line_hyphens(text)))
        if source_token_cache is not None and sid:
            source_token_cache[sid] = tokens
        return tokens

    def _cached_full_nums(sid: str | None, text: str) -> frozenset[str]:
        if source_numeric_cache is not None and sid:
            cached = source_numeric_cache.get(sid)
            if cached is not None:
                return cached
        nums = frozenset(extract_key_numeric_facts(text))
        if source_numeric_cache is not None and sid:
            source_numeric_cache[sid] = nums
        return nums

    clean_sentence = strip_citation_markers(sentence_text)
    clean_secondary = (
        secondary_primary_author.strip()
        if isinstance(secondary_primary_author, str) and secondary_primary_author.strip()
        else None
    )
    query_text = (
        f"{clean_secondary} {clean_sentence}".strip() if clean_secondary else clean_sentence
    )

    page_text: str | None = None
    page_boundary_explicit = False
    if isinstance(page, str) and page.strip() and not is_non_page_locator(page):
        mapped_page = lookup_page_map_text(page_map, page)
        if mapped_page is not None:
            page_text = unwrap_line_hyphens(mapped_page)
            page_boundary_explicit = True
        else:
            extracted_page, _tok, _clipped, page_boundary_explicit = extract_full_page_text_raw(
                source_text, page, max_page_chars=12_000
            )
            if extracted_page is not None:
                page_text = unwrap_line_hyphens(extracted_page)

    match_mode: MatchMode
    excerpt = ""
    if page_text is not None:
        if include_excerpt:
            collapsed_page = " ".join(page_text.split()).strip()
            if len(collapsed_page) <= max_excerpt_chars:
                excerpt = collapsed_page
            else:
                excerpt = extract_best_passage(
                    page_text, query_text, page=None, max_chars=max_excerpt_chars
                ).text
        match_mode = "page"
        scope_tokens: frozenset[str] = frozenset(tokenize_academic_terms(page_text))
        use_full_source_for_nums = clean_secondary is not None
    else:
        scope_tokens = _cached_full_tokens(source_id, source_text)
        if include_excerpt:
            passage = extract_best_passage(
                source_text, query_text, page=None, max_chars=max_excerpt_chars
            )
            excerpt = passage.text
            match_mode = "keyword" if passage.matched_terms else "leading"
        else:
            raw_qt = tokenize_academic_terms(query_text)
            q_terms = [t for t in raw_qt if t not in ESSAY_TASK_VERBS] or raw_qt
            match_mode = "keyword" if any(t in scope_tokens for t in q_terms) else "leading"
        use_full_source_for_nums = True

    raw_sent_tokens = tokenize_academic_terms(clean_sentence)
    filtered_sent = [t for t in raw_sent_tokens if t not in ESSAY_TASK_VERBS] or raw_sent_tokens
    unique_q = tuple(dict.fromkeys(filtered_sent))
    overlap_terms = tuple(tok for tok in unique_q if tok in scope_tokens)
    substantive_overlap = tuple(
        tok for tok in overlap_terms if tok not in ACADEMIC_BOILERPLATE_TERMS
    )

    sent_nums = extract_key_numeric_facts(clean_sentence)
    numeric_mismatches: tuple[str, ...] = ()
    peer_nums: set[str] | None = None

    def _filter_missing(primary: frozenset[str]) -> list[str]:
        nonlocal peer_nums
        missing = [num for num in sent_nums if num not in primary]
        if missing and peer_source_texts:
            if peer_nums is None:
                peer_nums = set()
                for peer_sid, peer_text in peer_source_texts:
                    if isinstance(peer_text, str) and peer_text.strip():
                        peer_nums.update(_cached_full_nums(peer_sid or None, peer_text))
            missing = [num for num in missing if num not in peer_nums]
        return missing

    if sent_nums:
        primary_nums = (
            _cached_full_nums(source_id, source_text)
            if use_full_source_for_nums or page_text is None
            else frozenset(extract_key_numeric_facts(page_text))
        )
        numeric_mismatches = tuple(_filter_missing(primary_nums))

    if (
        page_text is not None
        and not page_boundary_explicit
        and ((bool(unique_q) and not overlap_terms) or bool(numeric_mismatches))
    ):
        full_tokens = _cached_full_tokens(source_id, source_text)
        full_overlap = tuple(tok for tok in unique_q if tok in full_tokens)
        full_substantive = tuple(
            tok for tok in full_overlap if tok not in ACADEMIC_BOILERPLATE_TERMS
        )
        full_missing = (
            list(numeric_mismatches)
            if not sent_nums or use_full_source_for_nums
            else _filter_missing(_cached_full_nums(source_id, source_text))
        )

        num_fallback_ok = bool(numeric_mismatches) and (
            len(full_missing) < len(numeric_mismatches)
            and _num_fallback_supported(
                source_text,
                frozenset(numeric_mismatches) - frozenset(full_missing),
                unique_q,
                len(substantive_overlap),
            )
        )
        overlap_resolved = bool(unique_q) and not overlap_terms and bool(full_overlap)
        if num_fallback_ok or overlap_resolved:
            scope_tokens = full_tokens
            overlap_terms = full_overlap
            substantive_overlap = full_substantive
            if not numeric_mismatches or num_fallback_ok:
                numeric_mismatches = tuple(full_missing)
            if include_excerpt:
                passage = extract_best_passage(
                    source_text,
                    query_text,
                    page=None,
                    max_chars=max_excerpt_chars,
                )
                excerpt = passage.text
                match_mode = "keyword" if passage.matched_terms else "leading"
            elif full_overlap:
                match_mode = "keyword"
            else:
                raw_qt = tokenize_academic_terms(query_text)
                q_terms = [t for t in raw_qt if t not in ESSAY_TASK_VERBS] or raw_qt
                match_mode = "keyword" if any(t in full_tokens for t in q_terms) else "leading"

    support_signal: SupportSignal
    if numeric_mismatches:
        support_signal = "number_mismatch"
    elif not unique_q:
        support_signal = "grounded" if sent_nums else "excerpt_unlocated"
    elif not scope_tokens:
        support_signal = "excerpt_unlocated"
    elif not overlap_terms:
        support_signal = "no_overlap" if len(unique_q) >= 2 else "excerpt_unlocated"
    elif len(substantive_overlap) >= 2:
        support_signal = "grounded"
    elif len(substantive_overlap) == 1 and (len(unique_q) <= 2 or bool(sent_nums)):
        support_signal = "grounded"
    else:
        support_signal = "weak_overlap"

    return ClaimGroundingResult(
        excerpt=excerpt,
        match_mode=match_mode,
        support_signal=support_signal,
        overlap_terms=overlap_terms,
        numeric_mismatches=numeric_mismatches,
    )
