"""OpenRouter rate-limit header parsing, free-tier hop pacing, and probe formatting."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Final

from decision_model.openrouter_catalog import (
    OpenRouterDiscoveryCache,
    is_free_openrouter_model,
    parse_openrouter_key_free_daily_requests,
)
from decision_model.providers import (
    build_request_body,
    models_for_provider,
    post_decision_json,
)
from decision_model.types import (
    OPENROUTER_ALLOWED_HOSTS,
    OPENROUTER_URL,
    Clock,
    CredentialBroker,
    DecisionAnswer,
    DecisionQuestion,
    HttpErrorOutcome,
    Sleeper,
    Transport,
)

MAX_OPENROUTER_FREE_RATE_LIMIT_HOPS: Final[int] = 2
OPENROUTER_FREE_429_HOP_DELAY_SECONDS: Final[float] = 0.5
MAX_OPENROUTER_FREE_429_HOP_DELAY_SECONDS: Final[float] = 1.5
MIN_OPENROUTER_FREE_HOP_REMAINING_SECONDS: Final[float] = 1.0
DEFAULT_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS: Final[float] = 60.0
MAX_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS: Final[float] = 86_400.0

_OPENROUTER_MODEL_RETIRED_MARKERS: Final[tuple[str, ...]] = (
    "not found",
    "retired",
    "deprecated",
    "does not exist",
    "unavailable",
    "no longer available",
    "unknown model",
    "invalid model",
)


def _header_ci(headers: Mapping[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    target = name.casefold()
    for key, val in headers.items():
        if isinstance(key, str) and key.casefold() == target and isinstance(val, str):
            stripped = val.strip()
            return stripped if stripped else None
    return None


def parse_rate_limit_remaining(headers: Mapping[str, str] | None) -> int | None:
    """Parse ``X-RateLimit-Remaining`` as a non-negative ASCII integer, or ``None``."""
    raw = _header_ci(headers, "X-RateLimit-Remaining")
    if raw is None or len(raw) > 32 or not raw.isascii() or not raw.isdigit():
        return None
    return int(raw)


def parse_rate_limit_reset_seconds(
    headers: Mapping[str, str] | None,
    *,
    wall_time: float,
) -> float | None:
    """Parse ``X-RateLimit-Reset`` into positive remaining seconds capped at 24h."""
    raw = _header_ci(headers, "X-RateLimit-Reset")
    if raw is None or len(raw) > 32 or not raw.isascii():
        return None
    if "_" in raw or any(ch.isspace() for ch in raw):
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value <= 0.0:
        return None
    if value >= 1e11:
        delta = (value / 1000.0) - wall_time
    elif value >= 1e9:
        delta = value - wall_time
    else:
        delta = value
    if not math.isfinite(delta) or delta <= 0.0:
        return None
    return min(delta, MAX_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS)


def is_openrouter_rate_limit_exhausted(
    outcome: HttpErrorOutcome,
    headers: Mapping[str, str] | None,
) -> bool:
    """True when an HTTP 429 reports ``X-RateLimit-Remaining: 0``."""
    return outcome.kind == "rate_limited" and parse_rate_limit_remaining(headers) == 0


def should_try_next_openrouter_model(
    status: int | None,
    outcome: HttpErrorOutcome,
    error_body: bytes | None,
) -> bool:
    """True when OpenRouter should fall through from the failed model to the next candidate."""
    if outcome.is_credential_auth_failure or outcome.kind == "timeout":
        return False
    if status in {404, 422} or outcome.kind in {"rate_limited", "overloaded"}:
        return True
    if status in {400, 410} and error_body:
        lowered = error_body[:4096].decode("utf-8", errors="ignore").casefold()
        return "model" in lowered and any(m in lowered for m in _OPENROUTER_MODEL_RETIRED_MARKERS)
    return False


def format_openrouter_probe_message(label: str, raw_body: bytes | None) -> str:
    """Format a live, non-stale plain-English OpenRouter key-probe success message."""
    remaining = (
        parse_openrouter_key_free_daily_requests(raw_body)
        if isinstance(raw_body, (bytes, bytearray)) and raw_body
        else None
    )
    if remaining is None:
        return f"{label} worked."
    if remaining == 0:
        return f"{label} worked, though your free request limit is currently reached."
    if remaining == 1:
        return f"{label} worked. 1 free request left today."
    return f"{label} worked. {remaining} free requests left today."


def call_openrouter_provider(
    *,
    discovery: OpenRouterDiscoveryCache,
    credentials: CredentialBroker,
    transport: Transport,
    clock: Clock,
    sleeper: Sleeper,
    remaining_budget: Callable[[float], float],
    finish_payload: Callable[..., tuple[dict[str, DecisionAnswer], str] | None],
    on_payload_too_large: Callable[[], None],
    dynamic_models: bool,
    check_credits: bool,
    free_only: bool | Callable[[], bool],
    strict_403_auth: bool,
    tenant: str,
    input_text: str,
    questions: Sequence[DecisionQuestion],
    model_override: str | None,
    deadline_at: float,
    max_post_bytes: int,
    openrouter_max_tokens: int,
    retry_after_out: list[float] | None,
    credential_fp: str | None = None,
) -> tuple[dict[str, DecisionAnswer], str] | None:
    """Execute one OpenRouter Decisions call with free-pool latching and bounded 429 hops."""
    api_key = credentials.api_key("openrouter")
    if api_key is None:
        return None
    cred_fp = (
        credential_fp
        if credential_fp is not None
        else credentials.credential_fingerprint("openrouter", tenant=tenant)
    )
    initial_candidates = models_for_provider("openrouter", model_override)
    if not initial_candidates:
        return None
    catalog = discovery.peek_decision_models()
    if model_override is None and dynamic_models and catalog is None:
        rem_cat = remaining_budget(deadline_at)
        if rem_cat > 0.0:
            catalog = discovery.get_decision_models(
                transport,
                deadline_seconds=min(3.0, rem_cat * 0.35),
            )
    if model_override is not None:
        warm_free = frozenset(catalog[0]) if catalog is not None else frozenset()
        warm_paid = frozenset(catalog[1]) if catalog is not None else frozenset()
        queue: list[tuple[str, bool]] = [
            (m, m in warm_free or (m not in warm_paid and is_free_openrouter_model(m)))
            for m in initial_candidates
        ]
    elif catalog is not None:
        queue = [(m, True) for m in catalog[0]] + [(m, False) for m in catalog[1]]
    else:
        queue = [(m, is_free_openrouter_model(m)) for m in initial_candidates]
    if not queue:
        return None

    tried_models: set[str] = set()
    last_status: int | None = None
    last_outcome: HttpErrorOutcome | None = None
    last_model = queue[0][0]
    credits_checked = False
    credits_usable: bool | None = None
    free_pool_exhausted = discovery.is_free_pool_exhausted(tenant, cred_fp)
    free_rate_limit_hits = 0
    last_free_retry_after: float | None = None
    saw_free_quota_exhausted = False
    skipped_free_due_to_exhaustion = False

    def _allow_paid_openrouter_call() -> bool:
        nonlocal credits_checked, credits_usable
        if free_only() if callable(free_only) else free_only:
            return False
        if discovery.is_payment_required(tenant, cred_fp):
            return False
        if not check_credits:
            return True
        if not credits_checked:
            credits_checked = True
            rem = remaining_budget(deadline_at)
            if rem <= 0.0:
                credits_usable = None
            else:
                credits_usable = discovery.has_usable_credits(
                    transport,
                    tenant=tenant,
                    credential_fp=cred_fp,
                    api_key=api_key,
                    deadline_seconds=min(3.0, rem * 0.35),
                )
        return credits_usable is not False

    for model, is_free in queue:
        if model in tried_models:
            continue
        if is_free:
            if free_pool_exhausted:
                skipped_free_due_to_exhaustion = True
                last_model = model
                continue
            if free_rate_limit_hits >= MAX_OPENROUTER_FREE_RATE_LIMIT_HOPS:
                continue
            if free_rate_limit_hits > 0:
                hop_delay = min(
                    max(OPENROUTER_FREE_429_HOP_DELAY_SECONDS, last_free_retry_after or 0.0),
                    MAX_OPENROUTER_FREE_429_HOP_DELAY_SECONDS,
                )
                if (
                    remaining_budget(deadline_at)
                    > hop_delay + MIN_OPENROUTER_FREE_HOP_REMAINING_SECONDS
                ):
                    sleeper.sleep(hop_delay)
                else:
                    continue
        elif not _allow_paid_openrouter_call():
            if model_override is not None:
                return None
            continue
        tried_models.add(model)
        last_model = model
        body = build_request_body(
            model,
            input_text,
            questions,
            input_field="state",
            provider="openrouter",
            max_post_bytes=max_post_bytes,
            max_estimated_tokens=openrouter_max_tokens,
        )
        if body is None:
            on_payload_too_large()
            return None
        remaining = remaining_budget(deadline_at)
        if remaining <= 0.0:
            return finish_payload(None, None, "timeout", model, is_auth_failure=False)
        err_bodies: list[bytes] = []
        err_headers: list[Mapping[str, str]] = []
        payload, status, outcome_obj = post_decision_json(
            transport,
            OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            body=body,
            allowed_hosts=OPENROUTER_ALLOWED_HOSTS,
            deadline_seconds=remaining,
            max_post_bytes=max_post_bytes,
            strict_403_auth=strict_403_auth,
            error_body_out=err_bodies,
            error_headers_out=err_headers,
        )
        last_status = status
        last_outcome = outcome_obj
        if payload is not None:
            return finish_payload(
                payload,
                status,
                outcome_obj.legacy_outcome,
                model,
                is_auth_failure=outcome_obj.is_credential_auth_failure,
            )
        if status == 402:
            discovery.mark_payment_required(tenant, cred_fp)
            break
        resp_headers = err_headers[0] if err_headers else None
        if is_free and outcome_obj.kind in {"rate_limited", "overloaded"}:
            if is_openrouter_rate_limit_exhausted(outcome_obj, resp_headers):
                reset_s = parse_rate_limit_reset_seconds(resp_headers, wall_time=clock.wall_time())
                ttl = (
                    reset_s
                    if reset_s is not None
                    else DEFAULT_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS
                )
                discovery.mark_free_pool_exhausted(tenant, cred_fp, ttl_seconds=ttl)
                free_pool_exhausted = True
                saw_free_quota_exhausted = True
                continue
            free_rate_limit_hits += 1
            last_free_retry_after = outcome_obj.retry_after_seconds
        if not should_try_next_openrouter_model(
            status,
            outcome_obj,
            err_bodies[0] if err_bodies else None,
        ):
            break
        if remaining_budget(deadline_at) <= 0.0:
            break

    if last_outcome is None:
        if skipped_free_due_to_exhaustion:
            return finish_payload(
                None, 429, "free_quota_exhausted", last_model, is_auth_failure=False
            )
        return None
    if (
        retry_after_out is not None
        and last_outcome.retry_after_seconds is not None
        and not saw_free_quota_exhausted
    ):
        retry_after_out.append(last_outcome.retry_after_seconds)
    final_outcome = (
        "free_quota_exhausted"
        if saw_free_quota_exhausted and last_outcome.kind == "rate_limited"
        else last_outcome.legacy_outcome
    )
    return finish_payload(
        None,
        last_status,
        final_outcome,
        last_model,
        is_auth_failure=last_outcome.is_credential_auth_failure,
    )


__all__ = [
    "DEFAULT_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS",
    "MAX_OPENROUTER_FREE_429_HOP_DELAY_SECONDS",
    "MAX_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS",
    "MAX_OPENROUTER_FREE_RATE_LIMIT_HOPS",
    "MIN_OPENROUTER_FREE_HOP_REMAINING_SECONDS",
    "OPENROUTER_FREE_429_HOP_DELAY_SECONDS",
    "call_openrouter_provider",
    "format_openrouter_probe_message",
    "is_openrouter_rate_limit_exhausted",
    "parse_rate_limit_remaining",
    "parse_rate_limit_reset_seconds",
    "should_try_next_openrouter_model",
]
