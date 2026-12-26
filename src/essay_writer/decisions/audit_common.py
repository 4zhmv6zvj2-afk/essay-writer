"""Shared gate, sentinel, fallback, page-resolution, and shrink-fitting helpers for decisions."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import audit_cache
from essay_writer.diagnostics import operator_event
from essay_writer.domain.source_relevance import extract_best_passage, extract_full_page_text
from essay_writer.research import safe_url


def resolve_live_check(is_live: Callable[[], bool] | None) -> Callable[[], bool]:
    """Return ``is_live`` when supplied, otherwise check ``safe_url.resolver_mode() == 'live'``."""
    return is_live or (lambda: safe_url.resolver_mode() == "live")


def resolve_audit_gate(
    is_live: Callable[[], bool] | None,
) -> tuple[Callable[[], bool], str | None, str | None]:
    """Resolve live-check callback plus expected text and multimodal primary providers."""
    live_check = resolve_live_check(is_live)
    expected_primary = (
        decision_client.primary_configured_provider()
        if (decision_client.decision_audit_opted_in() and live_check())
        else None
    )
    expected_mm_primary = (
        decision_client.primary_configured_provider(gemini_only=True)
        if expected_primary is not None
        else None
    )
    return live_check, expected_primary, expected_mm_primary


def merge_fallback_tracker(
    target: decision_client.DecisionFallbackTracker,
    source: decision_client.DecisionFallbackTracker,
) -> None:
    """Copy recorded failures, successes, and local-fallback flag from ``source`` into ``target``."""
    snap = source.snapshot()
    for item in snap["failures"]:
        target.record_failure(item["provider"], item["outcome"])
    for prov in snap["success_providers"]:
        target.record_success(prov)
    if snap["fell_back_to_local"]:
        target.record_local_fallback()


def publish_fallback_hint(
    tracker: decision_client.DecisionFallbackTracker,
    fallback_out: dict[str, Any] | None,
) -> None:
    """Populate caller-provided ``fallback_out`` when ``tracker`` produced a fallback hint."""
    if fallback_out is not None and (hint := tracker.build_hint()) is not None:
        fallback_out.update(hint)


def evaluate_and_report_sentinel(
    answers: Mapping[str, decision_client.DecisionAnswer],
    *,
    diag_tool: str,
    sentinel_out: dict[str, bool] | None = None,
) -> bool | None:
    """Evaluate the prompt-injection sentinel answer, update ``sentinel_out``, and emit diagnostics."""
    sentinel_flag = decision_client.evaluate_sentinel_answer(
        answers.get(decision_client.SENTINEL_QUESTION_ID)
    )
    if sentinel_flag is True:
        if sentinel_out is not None:
            sentinel_out[decision_client.SENTINEL_QUESTION_ID] = True
        if operator_event.events_enabled():
            operator_event.emit(
                {
                    "tool": diag_tool,
                    "phase": "read",
                    "ok": True,
                    "reason": "sentinel=prompt_injection",
                }
            )
    elif sentinel_flag is False and sentinel_out is not None:
        sentinel_out.setdefault(decision_client.SENTINEL_QUESTION_ID, False)
    return sentinel_flag


def resolve_page_texts_and_fallback(
    source_id: str,
    tokens: Sequence[str],
    *,
    query_text: str,
    raw_page: str | None,
    source_texts_by_id: Mapping[str, str] | None,
    page_maps_by_source_id: Mapping[str, Mapping[str, str]] | None,
    page_text_cache: dict[tuple[str, str], str] | None = None,
    cache_key_prefix: str | None = None,
    max_page_chars: int = 8000,
    max_excerpt_chars: int = 2400,
) -> tuple[list[str], dict[str, str], str]:
    """Resolve cited page texts from page maps or full text, falling back to best passage."""
    page_map = page_maps_by_source_id.get(source_id) if page_maps_by_source_id else None
    full_text = (source_texts_by_id.get(source_id) or "") if source_texts_by_id else ""
    prefix = source_id if cache_key_prefix is None else cache_key_prefix
    matched_tokens: list[str] = []
    page_texts: dict[str, str] = {}
    for tok in tokens:
        key = (prefix, tok)
        cached = page_text_cache.get(key) if page_text_cache is not None else None
        if cached is None:
            cached = audit_cache.lookup_page_map_text(page_map, tok)
            if cached is None and full_text:
                cached = extract_full_page_text(full_text, tok, max_page_chars=max_page_chars)
            if cached and page_text_cache is not None:
                page_text_cache[key] = cached
        if cached:
            matched_tokens.append(tok)
            page_texts[tok] = cached
    fallback_passage = (
        extract_best_passage(
            full_text,
            query_text,
            page=raw_page,
            max_chars=max_excerpt_chars,
        ).text
        if not matched_tokens and full_text
        else ""
    )
    return matched_tokens, page_texts, fallback_passage


def fit_shrinking_decision_payload[BudgetT, PayloadT](
    budgets: Sequence[BudgetT],
    item_count: int,
    *,
    serialize: Callable[
        [int, BudgetT], tuple[str, list[decision_client.DecisionQuestion], PayloadT]
    ],
    enforce_openrouter_token_cap: bool,
) -> tuple[str, list[decision_client.DecisionQuestion], PayloadT] | None:
    """Fit a text decision request by shrinking char budgets, then dropping trailing items."""

    def _fits(input_text: str, questions: Sequence[decision_client.DecisionQuestion]) -> bool:
        return (
            decision_client.build_decision_request_body(
                decision_client.MAX_MODEL_PLACEHOLDER,
                input_text,
                questions,
                input_field="state",
                enforce_openrouter_token_cap=enforce_openrouter_token_cap,
            )
            is not None
        )

    for budget in budgets:
        input_text, questions, extra = serialize(item_count, budget)
        if _fits(input_text, questions):
            return input_text, questions, extra
    if item_count > 1:
        min_budget = budgets[-1]
        for keep_count in range(item_count - 1, 0, -1):
            input_text, questions, extra = serialize(keep_count, min_budget)
            if _fits(input_text, questions):
                return input_text, questions, extra
    return None
