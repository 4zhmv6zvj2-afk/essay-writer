"""Portable Decision AI runtime with deadline budgeting, auth circuit-breaker, and caching."""

from __future__ import annotations

import math
import threading
import urllib.parse
from collections.abc import Collection, Sequence
from typing import Any, Final

from decision_model.cache import (
    HardenedFileCacheStore,
    build_composite_cache_key,
    sha256_canonical,
)
from decision_model.openrouter_catalog import (
    OpenRouterDiscoveryCache,
    is_free_openrouter_model,
)
from decision_model.providers import (
    GoogleOAuthTokenCache,
    build_multimodal_request_body,
    build_request_body,
    configured_providers,
    model_for_provider,
    models_for_provider,
    parse_decision_response,
    post_decision_json,
    validate_multimodal_image_parts,
)
from decision_model.scrubber import ChainedTextScrubber, DefaultTextScrubber
from decision_model.sentinel import (
    DEFAULT_SENTINEL_PROMPT_VERSION,
    DEFAULT_SENTINEL_THRESHOLD,
    SENTINEL_QUESTION_ID,
    SentinelConfig,
    evaluate_sentinel_answer,
    make_sentinel_question,
)
from decision_model.transport import SafeStdlibTransport
from decision_model.types import (
    AIPLATFORM_ALLOWED_HOSTS,
    AISTUDIO_ALLOWED_HOSTS,
    AISTUDIO_URL,
    ALLOWED_DIAG_OUTCOMES,
    ALLOWED_DIAG_PROVIDERS,
    BURST_FAILURE_OUTCOMES,
    DEFAULT_DEADLINE_SECONDS,
    GEMINI_PROVIDERS,
    MAX_MULTIMODAL_POST_BODY_BYTES,
    MAX_POST_BODY_BYTES,
    MAX_SOLO_429_RETRY_DELAY_SECONDS,
    OPENROUTER_ALLOWED_HOSTS,
    OPENROUTER_MAX_ESTIMATED_TOKENS,
    OPENROUTER_URL,
    TYPESAFE_ALLOWED_HOSTS,
    TYPESAFE_URL,
    CacheStore,
    CheckResult,
    CheckSpec,
    Clock,
    CredentialBroker,
    DecisionAnswer,
    DecisionQuestion,
    DiagnosticEvent,
    DiagnosticSink,
    HttpErrorOutcome,
    IsLiveFn,
    Sleeper,
    StaticCredentialBroker,
    SystemClock,
    TextScrubber,
    Transport,
    normalize_provider_preference,
    valid_model_name,
)

_MIN_SOLO_429_RETRY_REMAINING_SECONDS: Final[float] = 1.0
_MIN_FAIR_ATTEMPT_SECONDS: Final[float] = 1.5
_FALLBACK_OUTCOME_PRIORITY: Final[dict[str, int]] = {
    "auth_failed": 0,
    "oauth_failed": 0,
    "rate_limited": 1,
    "overloaded": 1,
}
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


def _should_try_next_openrouter_model(
    status: int | None,
    outcome: HttpErrorOutcome,
    error_body: bytes | None,
) -> bool:
    if outcome.is_credential_auth_failure or outcome.kind == "timeout":
        return False
    if status == 404 or outcome.kind in {"rate_limited", "overloaded"}:
        return True
    if status in {400, 410, 422} and error_body:
        lowered = error_body[:4096].decode("utf-8", errors="ignore").casefold()
        if "model" in lowered and any(m in lowered for m in _OPENROUTER_MODEL_RETIRED_MARKERS):
            return True
    return False


def plain_decision_failure_reason(provider: str, outcome: str) -> str:
    """Return a compact, secret-free, path-free, error-code-free plain-English failure reason."""
    if outcome == "auth_failed":
        if provider == "google_cloud":
            return "Google Cloud sign-in or project access was rejected and needs to be refreshed."
        return "The saved API key was rejected or expired."
    if outcome == "oauth_failed":
        return "Google Cloud sign-in expired and needs to be refreshed."
    if outcome == "rate_limited":
        return "The service is temporarily busy right now."
    if outcome == "overloaded":
        return "The service is temporarily overloaded right now."
    if outcome == "timeout":
        return "The service took too long to respond."
    if outcome == "network_error":
        return "The service could not be reached right now."
    if outcome == "invalid_response":
        return "The service returned an unexpected reply."
    if outcome == "payload_too_large":
        return "This request was too large for the optional service."
    return "The service returned a temporary error."


class DecisionFallbackTracker:
    """Thread-safe per-pass tracker emitting at most one compact, secret-free fallback hint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: list[tuple[str, str]] = []
        self._seen_failures: set[tuple[str, str]] = set()
        self._success_providers: list[str] = []
        self._fell_back_to_local = False

    def record_failure(self, provider: str, outcome: str) -> None:
        if provider not in ALLOWED_DIAG_PROVIDERS or outcome not in ALLOWED_DIAG_OUTCOMES:
            return
        if outcome in {"ok", "fallback_local"}:
            return
        item = (provider, outcome)
        with self._lock:
            if item not in self._seen_failures:
                self._seen_failures.add(item)
                self._failures.append(item)

    def record_success(self, provider: str) -> None:
        if provider not in ALLOWED_DIAG_PROVIDERS:
            return
        with self._lock:
            if provider not in self._success_providers:
                self._success_providers.append(provider)

    def record_local_fallback(self) -> None:
        with self._lock:
            self._fell_back_to_local = True

    def snapshot(self) -> dict[str, Any]:
        """Return a defensive, float-free, secret-free snapshot of recorded fallback state."""
        with self._lock:
            failures = list(self._failures)
            successes = list(self._success_providers)
            fell_back_to_local = self._fell_back_to_local
        return {
            "failures": [{"provider": p, "outcome": o} for p, o in failures],
            "success_providers": list(successes),
            "fell_back_to_local": fell_back_to_local,
        }

    def build_hint(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._failures:
                return None
            failures = list(self._failures)
            successes = list(self._success_providers)
            fell_back_to_local = self._fell_back_to_local

        best_idx = 0
        best_priority = _FALLBACK_OUTCOME_PRIORITY.get(failures[0][1], 2)
        for idx, (_prov, outc) in enumerate(failures[1:], start=1):
            prio = _FALLBACK_OUTCOME_PRIORITY.get(outc, 2)
            if prio < best_priority:
                best_priority = prio
                best_idx = idx
        chosen_provider, chosen_outcome = failures[best_idx]
        backup_used = next((p for p in successes if p != chosen_provider), None)
        if not fell_back_to_local and backup_used is None:
            return None
        return {
            "provider": chosen_provider,
            "reason": plain_decision_failure_reason(chosen_provider, chosen_outcome),
            "backup_used": backup_used,
            "fallback_to_local": fell_back_to_local,
        }


class DecisionRuntime:
    """Stateful portable Decisions API runtime wired with the 5 hardened host ports."""

    def __init__(
        self,
        *,
        credentials: CredentialBroker | None = None,
        transport: Transport | None = None,
        clock: Clock | None = None,
        sleeper: Sleeper | None = None,
        cache: CacheStore | None = None,
        scrubber: TextScrubber | None = None,
        diagnostics: DiagnosticSink | None = None,
        strict_403_auth: bool = True,
        openrouter_dynamic_models: bool = False,
        openrouter_check_credits: bool = False,
        default_diag_tool: str = "decision_rerank",
        allowed_diag_tools: frozenset[str] = frozenset(
            {
                "decision_rerank",
                "decision_plan_audit",
                "decision_claim_audit",
                "decision_multimodal_audit",
                "decision_check",
            }
        ),
    ) -> None:
        self._credentials: CredentialBroker = credentials or StaticCredentialBroker()
        if (
            isinstance(cache, HardenedFileCacheStore)
            and isinstance(self._credentials, StaticCredentialBroker)
            and not self._credentials.has_stable_salt
        ):
            raise ValueError(
                "HardenedFileCacheStore requires a stable fingerprint_salt (>= 16 bytes) "
                "on StaticCredentialBroker so cache entries survive process restarts."
            )
        self._scrubber: TextScrubber = (
            ChainedTextScrubber(scrubber) if scrubber is not None else DefaultTextScrubber()
        )
        self._transport: Transport = transport or SafeStdlibTransport(scrubber=self._scrubber)
        sys_clock = SystemClock()
        self._clock: Clock = clock or sys_clock
        self._sleeper: Sleeper = sleeper or sys_clock
        self._cache = cache
        self._diagnostics = diagnostics
        self._strict_403_auth = strict_403_auth
        self._openrouter_dynamic_models = bool(openrouter_dynamic_models)
        self._openrouter_check_credits = bool(openrouter_check_credits)
        self._default_diag_tool = default_diag_tool
        self._allowed_diag_tools = allowed_diag_tools
        self._token_cache = GoogleOAuthTokenCache(clock=self._clock)
        self._openrouter_discovery = OpenRouterDiscoveryCache(clock=self._clock)
        self._state_lock = threading.Lock()
        # Keyed by (tenant, provider) -> credential fingerprint at failure time
        self._auth_failed_exclusions: dict[tuple[str, str], str] = {}
        # Keyed by (tenant, provider) -> (last_outcome, credential fingerprint)
        self._last_provider_outcomes: dict[tuple[str, str], tuple[str, str]] = {}

    @property
    def credentials(self) -> CredentialBroker:
        return self._credentials

    @property
    def transport(self) -> Transport:
        return self._transport

    @property
    def scrubber(self) -> TextScrubber:
        return self._scrubber

    @property
    def cache(self) -> CacheStore | None:
        return self._cache

    def clear_state(self) -> None:
        """Clear OAuth token cache, OpenRouter discovery cache, session auth exclusions, and last provider outcomes."""
        self._token_cache.clear()
        self._openrouter_discovery.clear()
        with self._state_lock:
            self._auth_failed_exclusions.clear()
            self._last_provider_outcomes.clear()

    def _tenant(self, tenant: str | None = None) -> str:
        if isinstance(tenant, str) and tenant.strip():
            return tenant.strip()
        return self._credentials.tenant_id() or "default"

    def _elapsed_ms(self, started: float) -> int:
        return max(0, int((self._clock.monotonic() - started) * 1000.0))

    def mark_session_auth_failed(self, provider: str, *, tenant: str | None = None) -> None:
        if provider not in ALLOWED_DIAG_PROVIDERS:
            return
        eff_tenant = self._tenant(tenant)
        fp = self._credentials.credential_fingerprint(provider, tenant=eff_tenant)
        with self._state_lock:
            self._auth_failed_exclusions[(eff_tenant, provider)] = fp

    def is_session_auth_excluded(self, provider: str, *, tenant: str | None = None) -> bool:
        if provider not in ALLOWED_DIAG_PROVIDERS:
            return False
        eff_tenant = self._tenant(tenant)
        key = (eff_tenant, provider)
        with self._state_lock:
            fp = self._auth_failed_exclusions.get(key)
        if fp is None:
            return False
        cur_fp = self._credentials.credential_fingerprint(provider, tenant=eff_tenant)
        if cur_fp == fp:
            return True
        with self._state_lock:
            if self._auth_failed_exclusions.get(key) == fp:
                self._auth_failed_exclusions.pop(key, None)
        return False

    def record_provider_outcome(
        self,
        provider: str,
        outcome: str,
        *,
        is_auth_failure: bool | None = None,
        tenant: str | None = None,
    ) -> None:
        if (
            provider not in ALLOWED_DIAG_PROVIDERS
            or outcome not in ALLOWED_DIAG_OUTCOMES
            or outcome == "fallback_local"
        ):
            return
        eff_tenant = self._tenant(tenant)
        fp = self._credentials.credential_fingerprint(provider, tenant=eff_tenant)
        trip_auth = (outcome == "auth_failed") if is_auth_failure is None else is_auth_failure
        with self._state_lock:
            self._last_provider_outcomes[(eff_tenant, provider)] = (outcome, fp)
            if trip_auth:
                self._auth_failed_exclusions[(eff_tenant, provider)] = fp

    def last_outcomes(self, *, tenant: str | None = None) -> dict[str, str]:
        """Return secret-free ``{provider: outcome}`` for active credentials of ``tenant``."""
        eff_tenant = self._tenant(tenant)
        with self._state_lock:
            if not self._last_provider_outcomes:
                return {}
            snapshot = [
                (prov, val)
                for (t_id, prov), val in self._last_provider_outcomes.items()
                if t_id == eff_tenant
            ]
        out: dict[str, str] = {}
        stale: list[tuple[tuple[str, str], str]] = []
        for provider, (outcome, fp) in snapshot:
            if self._credentials.credential_fingerprint(provider, tenant=eff_tenant) == fp:
                out[provider] = outcome
            else:
                stale.append(((eff_tenant, provider), fp))
        if stale:
            with self._state_lock:
                for key, fp in stale:
                    existing = self._last_provider_outcomes.get(key)
                    if existing is not None and existing[1] == fp:
                        self._last_provider_outcomes.pop(key, None)
        return out

    def session_excluded_providers(self, *, tenant: str | None = None) -> tuple[str, ...]:
        """Return sorted tuple of providers currently excluded due to auth failure for ``tenant``."""
        eff_tenant = self._tenant(tenant)
        with self._state_lock:
            candidates = [
                prov for (t_id, prov) in self._auth_failed_exclusions if t_id == eff_tenant
            ]
        return tuple(
            sorted(p for p in candidates if self.is_session_auth_excluded(p, tenant=eff_tenant))
        )

    def emit_diagnostic(
        self,
        *,
        outcome: str,
        diag_tool: str | None = None,
        provider: str | None = None,
        status: int | None = None,
        question_count: int | None = None,
        item_count: int | None = None,
        provider_count: int | None = None,
        elapsed_ms: int | None = None,
    ) -> None:
        if self._diagnostics is None or outcome not in ALLOWED_DIAG_OUTCOMES:
            return
        tool_name = (
            diag_tool
            if diag_tool is not None and diag_tool in self._allowed_diag_tools
            else self._default_diag_tool
        )
        parts: list[str] = []
        if provider in ALLOWED_DIAG_PROVIDERS:
            parts.append(f"provider={provider}")
        parts.append(f"outcome={outcome}")
        if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
            parts.append(f"status={status}")
        if (
            isinstance(provider_count, int)
            and not isinstance(provider_count, bool)
            and provider_count >= 0
        ):
            parts.append(f"providers={provider_count}")
        if (
            isinstance(question_count, int)
            and not isinstance(question_count, bool)
            and question_count >= 0
        ):
            parts.append(f"questions={question_count}")
        if isinstance(item_count, int) and not isinstance(item_count, bool) and item_count >= 0:
            parts.append(f"papers={item_count}")
        if isinstance(elapsed_ms, int) and not isinstance(elapsed_ms, bool) and elapsed_ms >= 0:
            parts.append(f"elapsed_ms={elapsed_ms}")
        reason = self._scrubber.scrub(" ".join(parts))
        self._diagnostics.emit(
            DiagnosticEvent(
                tool=tool_name,
                outcome=outcome,
                provider=provider if provider in ALLOWED_DIAG_PROVIDERS else None,
                status=status if isinstance(status, int) and 100 <= status <= 599 else None,
                question_count=question_count,
                item_count=item_count,
                provider_count=provider_count,
                elapsed_ms=elapsed_ms,
                reason=reason,
            )
        )

    def resolve_model_override(self, explicit_model: str | None) -> tuple[str | None, bool]:
        if explicit_model is not None:
            valid = valid_model_name(explicit_model)
            return valid, valid is not None
        raw_model = self._credentials.raw_model_override()
        if raw_model is None or not raw_model.strip():
            return None, True
        valid = valid_model_name(raw_model)
        return valid, valid is not None

    def configured_providers(self) -> tuple[str, ...]:
        return configured_providers(self._credentials)

    def eligible_providers_for_model(
        self,
        providers: Sequence[str],
        model_override: str | None,
        *,
        exclude_providers: Collection[str] = (),
        respect_session_exclusions: bool = True,
        tenant: str | None = None,
    ) -> tuple[str, ...]:
        excluded = frozenset(exclude_providers)
        return tuple(
            p
            for p in providers
            if p not in excluded
            and model_for_provider(p, model_override) is not None
            and (
                not respect_session_exclusions
                or not self.is_session_auth_excluded(p, tenant=tenant)
            )
        )

    def active_providers(
        self,
        *,
        model: str | None = None,
        exclude_providers: Collection[str] = (),
        gemini_only: bool = False,
        tenant: str | None = None,
    ) -> tuple[str, ...]:
        model_override, model_ok = self.resolve_model_override(model)
        if not model_ok:
            return ()
        configured = self.configured_providers()
        if gemini_only:
            configured = tuple(p for p in configured if p in GEMINI_PROVIDERS)
        return self.eligible_providers_for_model(
            configured,
            model_override,
            exclude_providers=exclude_providers,
            respect_session_exclusions=True,
            tenant=tenant,
        )

    def primary_configured_provider(
        self,
        *,
        exclude_providers: Collection[str] = (),
        gemini_only: bool = False,
    ) -> str | None:
        model_override, model_ok = self.resolve_model_override(None)
        if not model_ok:
            return None
        configured = self.configured_providers()
        if gemini_only:
            configured = tuple(p for p in configured if p in GEMINI_PROVIDERS)
        eligible = self.eligible_providers_for_model(
            configured,
            model_override,
            exclude_providers=exclude_providers,
            respect_session_exclusions=False,
        )
        if not eligible:
            return None
        return normalize_provider_preference(eligible[0]) or eligible[0]

    def partition_session_excluded_providers(
        self,
        configured: Sequence[str],
        *,
        fallback_tracker: DecisionFallbackTracker | None = None,
        failed_providers_out: set[str] | None = None,
        tenant: str | None = None,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        active: list[str] = []
        excluded: list[str] = []
        outcomes_snapshot: dict[str, str] | None = None
        for provider in configured:
            if self.is_session_auth_excluded(provider, tenant=tenant):
                excluded.append(provider)
                if failed_providers_out is not None:
                    failed_providers_out.add(provider)
                if fallback_tracker is not None:
                    if outcomes_snapshot is None:
                        outcomes_snapshot = self.last_outcomes(tenant=tenant)
                    prev = outcomes_snapshot.get(provider)
                    recorded = prev if prev in {"auth_failed", "oauth_failed"} else "auth_failed"
                    fallback_tracker.record_failure(provider, recorded)
            else:
                active.append(provider)
        return tuple(active), tuple(excluded)

    def record_session_excluded_fallback(
        self,
        fallback_tracker: DecisionFallbackTracker,
        *,
        exclude_providers: Collection[str] = (),
        failed_providers_out: set[str] | None = None,
        tenant: str | None = None,
    ) -> None:
        model_override, model_ok = self.resolve_model_override(None)
        if not model_ok:
            return
        configured = self.eligible_providers_for_model(
            self.configured_providers(),
            model_override,
            exclude_providers=exclude_providers,
            respect_session_exclusions=False,
            tenant=tenant,
        )
        self.partition_session_excluded_providers(
            configured,
            fallback_tracker=fallback_tracker,
            failed_providers_out=failed_providers_out,
            tenant=tenant,
        )
        fallback_tracker.record_local_fallback()

    def remaining_budget(self, deadline_at: float) -> float:
        return max(0.0, deadline_at - self._clock.monotonic())

    def provider_attempt_deadline(
        self,
        deadline_at: float,
        *,
        provider_index: int = 0,
        provider_count: int = 1,
        is_last: bool | None = None,
    ) -> float:
        """Bound a non-final provider attempt fairly across remaining providers."""
        last = is_last if is_last is not None else (provider_index >= provider_count - 1)
        if last:
            return deadline_at
        remaining_providers = max(1, provider_count - provider_index)
        if is_last is False and remaining_providers <= 1:
            remaining_providers = 2
        if remaining_providers <= 1:
            return deadline_at
        now = self._clock.monotonic()
        remaining = max(0.0, deadline_at - now)
        if remaining <= 0.0:
            return deadline_at
        cap_seconds = min(
            remaining,
            max(_MIN_FAIR_ATTEMPT_SECONDS, remaining / remaining_providers),
        )
        return min(deadline_at, now + cap_seconds)

    def call_provider_with_model(
        self,
        provider: str,
        *,
        input_text: str,
        questions: Sequence[DecisionQuestion],
        model_override: str | None,
        deadline_at: float,
        transport: Transport | None = None,
        item_count: int | None = None,
        diag_tool: str | None = None,
        outcomes_out: list[str] | None = None,
        image_parts: Sequence[tuple[str, bytes]] | None = None,
        allow_partial: bool = False,
        skipped_out: dict[str, str] | None = None,
        max_post_bytes: int = MAX_POST_BODY_BYTES,
        max_multimodal_post_bytes: int = MAX_MULTIMODAL_POST_BODY_BYTES,
        openrouter_max_tokens: int = OPENROUTER_MAX_ESTIMATED_TOKENS,
        tenant: str | None = None,
        retry_after_out: list[float] | None = None,
    ) -> tuple[dict[str, DecisionAnswer], str] | None:
        started = self._clock.monotonic()
        eff_transport = transport or self._transport
        eff_tenant = self._tenant(tenant)
        q_count = len(questions)
        is_multimodal = image_parts is not None
        if is_multimodal and provider not in GEMINI_PROVIDERS:
            return None
        post_cap = max_multimodal_post_bytes if is_multimodal else max_post_bytes

        def _record_outcome(outcome_name: str, *, is_auth_failure: bool | None = None) -> None:
            if outcomes_out is not None:
                outcomes_out.append(outcome_name)
            self.record_provider_outcome(
                provider,
                outcome_name,
                is_auth_failure=is_auth_failure,
                tenant=eff_tenant,
            )

        def _finish_payload(
            payload: dict[str, Any] | None,
            status: int | None,
            outcome: str,
            model_used: str,
            *,
            is_auth_failure: bool | None = None,
        ) -> tuple[dict[str, DecisionAnswer], str] | None:
            if payload is None:
                _record_outcome(outcome, is_auth_failure=is_auth_failure)
                self.emit_diagnostic(
                    diag_tool=diag_tool,
                    provider=provider,
                    outcome=outcome,
                    status=status,
                    question_count=q_count,
                    item_count=item_count,
                    elapsed_ms=self._elapsed_ms(started),
                )
                return None
            parsed = parse_decision_response(
                payload,
                questions,
                allow_partial=allow_partial,
                skipped_out=skipped_out,
            )
            if parsed is None:
                _record_outcome("invalid_response", is_auth_failure=False)
                self.emit_diagnostic(
                    diag_tool=diag_tool,
                    provider=provider,
                    outcome="invalid_response",
                    status=status,
                    question_count=q_count,
                    item_count=item_count,
                    elapsed_ms=self._elapsed_ms(started),
                )
                return None
            _record_outcome("ok", is_auth_failure=False)
            self.emit_diagnostic(
                diag_tool=diag_tool,
                provider=provider,
                outcome="ok",
                status=status,
                question_count=q_count,
                item_count=item_count,
                elapsed_ms=self._elapsed_ms(started),
            )
            return parsed, model_used

        def _payload_too_large() -> None:
            _record_outcome("payload_too_large", is_auth_failure=False)
            self.emit_diagnostic(
                diag_tool=diag_tool,
                provider=provider,
                outcome="payload_too_large",
                question_count=q_count,
                item_count=item_count,
                elapsed_ms=self._elapsed_ms(started),
            )

        def _oauth_failed() -> None:
            _record_outcome("oauth_failed", is_auth_failure=False)
            self.emit_diagnostic(
                diag_tool=diag_tool,
                provider=provider,
                outcome="oauth_failed",
                question_count=q_count,
                item_count=item_count,
                elapsed_ms=self._elapsed_ms(started),
            )

        if provider == "google_cloud":
            project = self._credentials.gcp_project_id()
            adc = self._credentials.adc_state()
            if project is None or adc is None:
                return None
            model = model_for_provider(provider, model_override)
            if model is None:
                return None
            body = (
                build_multimodal_request_body(
                    model,
                    input_text,
                    image_parts,
                    questions,
                    provider=provider,
                    max_post_bytes=max_multimodal_post_bytes,
                )
                if image_parts is not None
                else build_request_body(
                    model,
                    input_text,
                    questions,
                    input_field="input",
                    provider=provider,
                    max_post_bytes=max_post_bytes,
                )
            )
            if body is None:
                _payload_too_large()
                return None
            quoted_project = urllib.parse.quote(project, safe="")
            url = f"https://aiplatform.googleapis.com/v1beta1/projects/{quoted_project}/locations/global/decisions"
            remaining = self.remaining_budget(deadline_at)
            if remaining <= 0.0:
                return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
            token_info = self._token_cache.get_access_token(
                adc=adc,
                project=project,
                tenant=eff_tenant,
                transport=eff_transport,
                force_refresh=False,
                deadline_seconds=remaining,
                on_auth_failed=lambda: self.mark_session_auth_failed(
                    "google_cloud", tenant=eff_tenant
                ),
            )
            if token_info is None:
                _oauth_failed()
                return None
            token, cache_key, from_cache = token_info
            remaining = self.remaining_budget(deadline_at)
            if remaining <= 0.0:
                return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
            payload, status, outcome_obj = post_decision_json(
                eff_transport,
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "x-goog-user-project": project,
                    "Content-Type": "application/json",
                },
                body=body,
                allowed_hosts=AIPLATFORM_ALLOWED_HOSTS,
                deadline_seconds=remaining,
                max_post_bytes=post_cap,
                strict_403_auth=self._strict_403_auth,
            )
            if status == 401:
                self._token_cache.invalidate(cache_key, token=token)
                if not from_cache:
                    _record_outcome("auth_failed", is_auth_failure=True)
                    self.emit_diagnostic(
                        diag_tool=diag_tool,
                        provider=provider,
                        outcome="auth_failed",
                        status=401,
                        question_count=q_count,
                        item_count=item_count,
                        elapsed_ms=self._elapsed_ms(started),
                    )
                    return None
                remaining = self.remaining_budget(deadline_at)
                if remaining <= 0.0:
                    return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
                refreshed = self._token_cache.get_access_token(
                    adc=adc,
                    project=project,
                    tenant=eff_tenant,
                    transport=eff_transport,
                    force_refresh=True,
                    stale_token=token,
                    deadline_seconds=remaining,
                    on_auth_failed=lambda: self.mark_session_auth_failed(
                        "google_cloud", tenant=eff_tenant
                    ),
                )
                if refreshed is None:
                    _oauth_failed()
                    return None
                token2, cache_key2, _from_cache2 = refreshed
                remaining = self.remaining_budget(deadline_at)
                if remaining <= 0.0:
                    return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
                payload, status, outcome_obj = post_decision_json(
                    eff_transport,
                    url,
                    headers={
                        "Authorization": f"Bearer {token2}",
                        "x-goog-user-project": project,
                        "Content-Type": "application/json",
                    },
                    body=body,
                    allowed_hosts=AIPLATFORM_ALLOWED_HOSTS,
                    deadline_seconds=remaining,
                    max_post_bytes=post_cap,
                    strict_403_auth=self._strict_403_auth,
                )
                if status == 401:
                    self._token_cache.invalidate(cache_key2, token=token2)
                    _record_outcome("auth_failed", is_auth_failure=True)
                    self.emit_diagnostic(
                        diag_tool=diag_tool,
                        provider=provider,
                        outcome="auth_failed",
                        status=401,
                        question_count=q_count,
                        item_count=item_count,
                        elapsed_ms=self._elapsed_ms(started),
                    )
                    return None
            if retry_after_out is not None and outcome_obj.retry_after_seconds is not None:
                retry_after_out.append(outcome_obj.retry_after_seconds)
            return _finish_payload(
                payload,
                status,
                outcome_obj.legacy_outcome,
                model,
                is_auth_failure=outcome_obj.is_credential_auth_failure,
            )

        if provider == "google_ai_studio":
            api_key = self._credentials.api_key("google_ai_studio")
            if api_key is None:
                return None
            model = model_for_provider(provider, model_override)
            if model is None:
                return None
            body = (
                build_multimodal_request_body(
                    model,
                    input_text,
                    image_parts,
                    questions,
                    provider=provider,
                    max_post_bytes=max_multimodal_post_bytes,
                )
                if image_parts is not None
                else build_request_body(
                    model,
                    input_text,
                    questions,
                    input_field="input",
                    provider=provider,
                    max_post_bytes=max_post_bytes,
                )
            )
            if body is None:
                _payload_too_large()
                return None
            remaining = self.remaining_budget(deadline_at)
            if remaining <= 0.0:
                return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
            payload, status, outcome_obj = post_decision_json(
                eff_transport,
                AISTUDIO_URL,
                headers={
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                },
                body=body,
                allowed_hosts=AISTUDIO_ALLOWED_HOSTS,
                deadline_seconds=remaining,
                max_post_bytes=post_cap,
                strict_403_auth=self._strict_403_auth,
            )
            if retry_after_out is not None and outcome_obj.retry_after_seconds is not None:
                retry_after_out.append(outcome_obj.retry_after_seconds)
            return _finish_payload(
                payload,
                status,
                outcome_obj.legacy_outcome,
                model,
                is_auth_failure=outcome_obj.is_credential_auth_failure,
            )

        if provider == "typesafe":
            # Text Lane only — multimodal requests are rejected above.
            api_key = self._credentials.api_key("typesafe")
            if api_key is None:
                return None
            model = model_for_provider(provider, model_override)
            if model is None:
                return None
            body = build_request_body(
                model,
                input_text,
                questions,
                input_field="state",
                provider="typesafe",
                max_post_bytes=max_post_bytes,
            )
            if body is None:
                _payload_too_large()
                return None
            remaining = self.remaining_budget(deadline_at)
            if remaining <= 0.0:
                return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
            payload, status, outcome_obj = post_decision_json(
                eff_transport,
                TYPESAFE_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                body=body,
                allowed_hosts=TYPESAFE_ALLOWED_HOSTS,
                deadline_seconds=remaining,
                max_post_bytes=max_post_bytes,
                strict_403_auth=self._strict_403_auth,
            )
            if retry_after_out is not None and outcome_obj.retry_after_seconds is not None:
                retry_after_out.append(outcome_obj.retry_after_seconds)
            return _finish_payload(
                payload,
                status,
                outcome_obj.legacy_outcome,
                model,
                is_auth_failure=outcome_obj.is_credential_auth_failure,
            )

        if provider == "openrouter":
            api_key = self._credentials.api_key("openrouter")
            if api_key is None:
                return None
            cred_fp = self._credentials.credential_fingerprint("openrouter", tenant=eff_tenant)
            initial_candidates = models_for_provider(provider, model_override)
            if not initial_candidates:
                return None
            warm_catalog = self._openrouter_discovery.peek_decision_models()
            warm_free = frozenset(warm_catalog[0]) if warm_catalog is not None else frozenset()
            if model_override is not None:
                queue: list[tuple[str, bool]] = [
                    (m, is_free_openrouter_model(m) or m in warm_free) for m in initial_candidates
                ]
            else:
                primary_model = (
                    warm_catalog[0][0]
                    if warm_catalog is not None and warm_catalog[0]
                    else initial_candidates[0]
                )
                queue = [(primary_model, True)]

            tried_models: set[str] = set()
            fallback_expanded = model_override is not None
            last_status: int | None = None
            last_outcome: HttpErrorOutcome | None = None
            last_model = queue[0][0]
            credits_checked = False
            credits_usable: bool | None = None
            q_idx = 0

            def _allow_paid_openrouter_call() -> bool:
                nonlocal credits_checked, credits_usable
                if self._openrouter_discovery.is_payment_required(eff_tenant, cred_fp):
                    return False
                if not self._openrouter_check_credits:
                    return True
                if not credits_checked:
                    credits_checked = True
                    rem = self.remaining_budget(deadline_at)
                    if rem <= 0.0:
                        credits_usable = None
                    else:
                        credits_usable = self._openrouter_discovery.has_usable_credits(
                            eff_transport,
                            tenant=eff_tenant,
                            credential_fp=cred_fp,
                            api_key=api_key,
                            deadline_seconds=min(3.0, rem * 0.35),
                        )
                return credits_usable is not False

            while q_idx < len(queue):
                model, is_free = queue[q_idx]
                q_idx += 1
                if model in tried_models:
                    continue
                if not is_free and not _allow_paid_openrouter_call():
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
                    _payload_too_large()
                    return None
                remaining = self.remaining_budget(deadline_at)
                if remaining <= 0.0:
                    return _finish_payload(None, None, "timeout", model, is_auth_failure=False)
                err_bodies: list[bytes] = []
                payload, status, outcome_obj = post_decision_json(
                    eff_transport,
                    OPENROUTER_URL,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    body=body,
                    allowed_hosts=OPENROUTER_ALLOWED_HOSTS,
                    deadline_seconds=remaining,
                    max_post_bytes=max_post_bytes,
                    strict_403_auth=self._strict_403_auth,
                    error_body_out=err_bodies,
                )
                last_status = status
                last_outcome = outcome_obj
                if payload is not None:
                    return _finish_payload(
                        payload,
                        status,
                        outcome_obj.legacy_outcome,
                        model,
                        is_auth_failure=outcome_obj.is_credential_auth_failure,
                    )
                if status == 402:
                    self._openrouter_discovery.mark_payment_required(eff_tenant, cred_fp)
                    break
                if not _should_try_next_openrouter_model(
                    status,
                    outcome_obj,
                    err_bodies[0] if err_bodies else None,
                ):
                    break
                if self.remaining_budget(deadline_at) <= 0.0:
                    break
                if not fallback_expanded:
                    fallback_expanded = True
                    catalog: tuple[tuple[str, ...], tuple[str, ...]] | None = None
                    if self._openrouter_dynamic_models:
                        rem_cat = self.remaining_budget(deadline_at)
                        if rem_cat > 0.0:
                            catalog = self._openrouter_discovery.get_decision_models(
                                eff_transport,
                                deadline_seconds=min(3.0, rem_cat * 0.35),
                            )
                    else:
                        catalog = self._openrouter_discovery.peek_decision_models()
                    if catalog is not None:
                        disc_free, disc_paid = catalog
                        for m in disc_free:
                            if m not in tried_models:
                                queue.append((m, True))
                        for m in disc_paid:
                            if m not in tried_models:
                                queue.append((m, False))
                    else:
                        for m in initial_candidates:
                            if m not in tried_models:
                                queue.append((m, is_free_openrouter_model(m)))
            if last_outcome is None:
                return None
            if retry_after_out is not None and last_outcome.retry_after_seconds is not None:
                retry_after_out.append(last_outcome.retry_after_seconds)
            return _finish_payload(
                None,
                last_status,
                last_outcome.legacy_outcome,
                last_model,
                is_auth_failure=last_outcome.is_credential_auth_failure,
            )

        return None

    def _evaluate_provider_loop(
        self,
        providers: Sequence[str],
        *,
        input_text: str,
        questions: Sequence[DecisionQuestion],
        model_override: str | None,
        deadline_seconds: float,
        transport: Transport | None,
        diag_tool: str | None,
        outcomes_out: list[str] | None,
        allow_partial: bool,
        skipped_out: dict[str, str] | None,
        failed_providers_out: set[str] | None,
        fallback_tracker: DecisionFallbackTracker | None,
        solo_429_retry_delay_seconds: float,
        image_parts: Sequence[tuple[str, bytes]] | None = None,
        max_post_bytes: int = MAX_POST_BODY_BYTES,
        max_multimodal_post_bytes: int = MAX_MULTIMODAL_POST_BODY_BYTES,
        openrouter_max_tokens: int = OPENROUTER_MAX_ESTIMATED_TOKENS,
        tenant: str | None = None,
    ) -> tuple[dict[str, DecisionAnswer], str, str] | None:
        started = self._clock.monotonic()
        deadline_at = started + float(deadline_seconds)
        last_skipped: dict[str, str] = {}
        is_solo_provider = len(providers) == 1

        for idx, provider in enumerate(providers):
            if self.remaining_budget(deadline_at) <= 0.0:
                break
            attempt_deadline = self.provider_attempt_deadline(
                deadline_at,
                provider_index=idx,
                provider_count=len(providers),
            )
            provider_outcomes: list[str] = []
            provider_skipped: dict[str, str] = {}
            retry_after_hints: list[float] = []
            result = self.call_provider_with_model(
                provider,
                input_text=input_text,
                questions=questions,
                model_override=model_override,
                deadline_at=attempt_deadline,
                transport=transport,
                diag_tool=diag_tool,
                outcomes_out=provider_outcomes,
                image_parts=image_parts,
                allow_partial=allow_partial,
                skipped_out=provider_skipped,
                max_post_bytes=max_post_bytes,
                max_multimodal_post_bytes=max_multimodal_post_bytes,
                openrouter_max_tokens=openrouter_max_tokens,
                tenant=tenant,
                retry_after_out=retry_after_hints,
            )
            if (
                result is None
                and is_solo_provider
                and provider_outcomes
                and provider_outcomes[-1] in {"rate_limited", "overloaded"}
                and not isinstance(solo_429_retry_delay_seconds, bool)
                and isinstance(solo_429_retry_delay_seconds, (int, float))
                and math.isfinite(solo_429_retry_delay_seconds)
                and solo_429_retry_delay_seconds > 0.0
            ):
                base_delay = float(solo_429_retry_delay_seconds)
                if retry_after_hints:
                    hint = retry_after_hints[-1]
                    delay = min(max(base_delay, hint), MAX_SOLO_429_RETRY_DELAY_SECONDS)
                else:
                    delay = min(base_delay, MAX_SOLO_429_RETRY_DELAY_SECONDS)
                remaining = self.remaining_budget(attempt_deadline)
                if remaining > delay + _MIN_SOLO_429_RETRY_REMAINING_SECONDS:
                    self._sleeper.sleep(delay)
                    if self.remaining_budget(attempt_deadline) > 0.0:
                        retry_outcomes: list[str] = []
                        retry_skipped: dict[str, str] = {}
                        retry_result = self.call_provider_with_model(
                            provider,
                            input_text=input_text,
                            questions=questions,
                            model_override=model_override,
                            deadline_at=attempt_deadline,
                            transport=transport,
                            diag_tool=diag_tool,
                            outcomes_out=retry_outcomes,
                            image_parts=image_parts,
                            allow_partial=allow_partial,
                            skipped_out=retry_skipped,
                            max_post_bytes=max_post_bytes,
                            max_multimodal_post_bytes=max_multimodal_post_bytes,
                            openrouter_max_tokens=openrouter_max_tokens,
                            tenant=tenant,
                        )
                        provider_outcomes.extend(retry_outcomes)
                        if retry_result is not None:
                            result = retry_result
                            provider_skipped = retry_skipped
            if outcomes_out is not None:
                outcomes_out.extend(provider_outcomes)
            if provider_skipped:
                last_skipped = provider_skipped
            if result is not None:
                if fallback_tracker is not None:
                    fallback_tracker.record_success(provider)
                if skipped_out is not None:
                    skipped_out.clear()
                    skipped_out.update(provider_skipped)
                answers, model_used = result
                return answers, provider, model_used
            if fallback_tracker is not None:
                for outc in provider_outcomes:
                    if outc != "ok":
                        fallback_tracker.record_failure(provider, outc)
            if failed_providers_out is not None and any(
                o in BURST_FAILURE_OUTCOMES for o in provider_outcomes
            ):
                failed_providers_out.add(provider)
        if skipped_out is not None and last_skipped:
            skipped_out.clear()
            skipped_out.update(last_skipped)
        if fallback_tracker is not None:
            fallback_tracker.record_local_fallback()
        self.emit_diagnostic(
            diag_tool=diag_tool,
            outcome="fallback_local",
            question_count=len(questions),
            provider_count=len(providers),
            elapsed_ms=self._elapsed_ms(started),
        )
        return None

    def evaluate_decisions_with_meta(
        self,
        input_text: str,
        questions: Sequence[DecisionQuestion],
        *,
        model: str | None = None,
        deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
        is_live: IsLiveFn | None = None,
        transport: Transport | None = None,
        diag_tool: str | None = None,
        outcomes_out: list[str] | None = None,
        allow_partial: bool = False,
        skipped_out: dict[str, str] | None = None,
        exclude_providers: Collection[str] = (),
        failed_providers_out: set[str] | None = None,
        fallback_tracker: DecisionFallbackTracker | None = None,
        solo_429_retry_delay_seconds: float = 0.0,
        max_post_bytes: int = MAX_POST_BODY_BYTES,
        openrouter_max_tokens: int = OPENROUTER_MAX_ESTIMATED_TOKENS,
        tenant: str | None = None,
    ) -> tuple[dict[str, DecisionAnswer], str, str] | None:
        if is_live is not None and not is_live():
            return None
        if not isinstance(input_text, str) or not input_text.strip() or not questions:
            return None
        seen_qids: set[str] = set()
        for q in questions:
            if not isinstance(q, DecisionQuestion) or q.question_id in seen_qids:
                return None
            seen_qids.add(q.question_id)
        model_override, model_ok = self.resolve_model_override(model)
        if not model_ok:
            return None
        if (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds)
            or deadline_seconds <= 0.0
        ):
            return None
        configured = self.eligible_providers_for_model(
            self.configured_providers(),
            model_override,
            exclude_providers=exclude_providers,
            respect_session_exclusions=False,
            tenant=tenant,
        )
        if not configured:
            return None
        providers, session_excluded = self.partition_session_excluded_providers(
            configured,
            fallback_tracker=fallback_tracker,
            failed_providers_out=failed_providers_out,
            tenant=tenant,
        )
        if not providers:
            if session_excluded and fallback_tracker is not None:
                fallback_tracker.record_local_fallback()
            return None
        return self._evaluate_provider_loop(
            providers,
            input_text=input_text,
            questions=questions,
            model_override=model_override,
            deadline_seconds=float(deadline_seconds),
            transport=transport,
            diag_tool=diag_tool,
            outcomes_out=outcomes_out,
            allow_partial=allow_partial,
            skipped_out=skipped_out,
            failed_providers_out=failed_providers_out,
            fallback_tracker=fallback_tracker,
            solo_429_retry_delay_seconds=solo_429_retry_delay_seconds,
            max_post_bytes=max_post_bytes,
            openrouter_max_tokens=openrouter_max_tokens,
            tenant=tenant,
        )

    def evaluate_multimodal_decisions_with_meta(
        self,
        input_text: str,
        image_parts: Sequence[tuple[str, bytes]],
        questions: Sequence[DecisionQuestion],
        *,
        model: str | None = None,
        diag_tool: str = "decision_multimodal_audit",
        deadline_seconds: float = 20.0,
        is_live: IsLiveFn | None = None,
        transport: Transport | None = None,
        outcomes_out: list[str] | None = None,
        allow_partial: bool = False,
        skipped_out: dict[str, str] | None = None,
        exclude_providers: Collection[str] = (),
        failed_providers_out: set[str] | None = None,
        fallback_tracker: DecisionFallbackTracker | None = None,
        solo_429_retry_delay_seconds: float = 0.0,
        max_multimodal_post_bytes: int = MAX_MULTIMODAL_POST_BODY_BYTES,
        tenant: str | None = None,
    ) -> tuple[dict[str, DecisionAnswer], str, str] | None:
        if is_live is not None and not is_live():
            return None
        if not isinstance(input_text, str) or not input_text.strip() or not questions:
            return None
        validated_images = validate_multimodal_image_parts(image_parts)
        if validated_images is None:
            return None
        seen_qids: set[str] = set()
        for q in questions:
            if not isinstance(q, DecisionQuestion) or q.question_id in seen_qids:
                return None
            seen_qids.add(q.question_id)
        model_override, model_ok = self.resolve_model_override(model)
        if not model_ok:
            return None
        if (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds)
            or deadline_seconds <= 0.0
        ):
            return None
        configured = self.eligible_providers_for_model(
            tuple(p for p in self.configured_providers() if p in GEMINI_PROVIDERS),
            model_override,
            exclude_providers=exclude_providers,
            respect_session_exclusions=False,
            tenant=tenant,
        )
        if not configured:
            return None
        providers, session_excluded = self.partition_session_excluded_providers(
            configured,
            fallback_tracker=fallback_tracker,
            failed_providers_out=failed_providers_out,
            tenant=tenant,
        )
        if not providers:
            if session_excluded and fallback_tracker is not None:
                fallback_tracker.record_local_fallback()
            return None
        return self._evaluate_provider_loop(
            providers,
            input_text=input_text,
            questions=questions,
            model_override=model_override,
            deadline_seconds=float(deadline_seconds),
            transport=transport,
            diag_tool=diag_tool,
            outcomes_out=outcomes_out,
            allow_partial=allow_partial,
            skipped_out=skipped_out,
            failed_providers_out=failed_providers_out,
            fallback_tracker=fallback_tracker,
            solo_429_retry_delay_seconds=solo_429_retry_delay_seconds,
            image_parts=validated_images,
            max_multimodal_post_bytes=max_multimodal_post_bytes,
            tenant=tenant,
        )

    def evaluate_decisions(
        self,
        input_text: str,
        questions: Sequence[DecisionQuestion],
        *,
        model: str | None = None,
        deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
        is_live: IsLiveFn | None = None,
        transport: Transport | None = None,
        diag_tool: str | None = None,
        tenant: str | None = None,
    ) -> dict[str, DecisionAnswer] | None:
        res = self.evaluate_decisions_with_meta(
            input_text,
            questions,
            model=model,
            deadline_seconds=deadline_seconds,
            is_live=is_live,
            transport=transport,
            diag_tool=diag_tool,
            tenant=tenant,
        )
        return res[0] if res is not None else None

    def evaluate_check(
        self,
        spec: CheckSpec,
        input_text: str,
        *,
        include_sentinel: bool = False,
        sentinel_config: SentinelConfig | None = None,
        use_cache: bool = True,
        deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
        tenant: str | None = None,
    ) -> CheckResult | None:
        """Evaluate a generic ``CheckSpec`` with optional sentinel and qualitative caching."""
        eff_tenant = self._tenant(tenant)
        if not isinstance(input_text, str) or not input_text.strip():
            return None
        question = spec.to_question()
        questions: list[DecisionQuestion] = [question]
        eff_sentinel_cfg = sentinel_config or SentinelConfig(
            threshold=spec.sentinel_threshold,
            prompt_version=spec.sentinel_version,
        )
        if include_sentinel:
            questions.append(make_sentinel_question(eff_sentinel_cfg))

        model_override, model_ok = self.resolve_model_override(spec.model_hint)
        if not model_ok:
            return None
        active = self.active_providers(model=spec.model_hint, tenant=eff_tenant)
        primary_provider = active[0] if active else ""
        primary_model = model_for_provider(primary_provider, model_override) or ""
        primary_cred_fp = (
            self._credentials.credential_fingerprint(primary_provider, tenant=eff_tenant)
            if primary_provider
            else ""
        )
        payload_digest = sha256_canonical({"input_text": input_text})
        sentinel_digest = eff_sentinel_cfg.cache_fingerprint() if include_sentinel else ""
        cache_key = build_composite_cache_key(
            spec_id=spec.spec_id,
            spec_version=f"{spec.schema_version}:{spec.prompt_version}",
            criteria_digest=spec.cache_fingerprint(),
            prompt_version=spec.prompt_version,
            reducer_version=spec.reducer_version,
            provider=primary_provider,
            model=primary_model,
            credential_fp=primary_cred_fp,
            tenant=eff_tenant,
            payload_digest=payload_digest,
            include_sentinel=include_sentinel,
            sentinel_digest=sentinel_digest,
        )
        if use_cache and self._cache is not None and primary_provider:
            cached = self._cache.get(spec.spec_id, cache_key, tenant=eff_tenant)
            if isinstance(cached, dict):
                raw_label = cached.get("label")
                raw_flag = cached.get("sentinel_flagged")
                if not include_sentinel or type(raw_flag) is bool:
                    return CheckResult(
                        spec_id=spec.spec_id,
                        label=raw_label if isinstance(raw_label, str) else None,
                        provider=str(cached.get("provider", primary_provider)),
                        model=str(cached.get("model", primary_model)),
                        reducer_version=str(cached.get("reducer_version", spec.reducer_version)),
                        sentinel_flagged=raw_flag if type(raw_flag) is bool else None,
                        from_cache=True,
                    )

        res = self.evaluate_decisions_with_meta(
            input_text,
            questions,
            model=spec.model_hint,
            deadline_seconds=deadline_seconds,
            diag_tool="decision_check",
            tenant=eff_tenant,
        )
        if res is None:
            return None
        answers, provider_used, model_used = res
        ans = answers.get(question.question_id)
        if ans is None:
            return None
        sentinel_flagged: bool | None = None
        if include_sentinel:
            sentinel_flagged = evaluate_sentinel_answer(
                answers.get(eff_sentinel_cfg.question_id),
                threshold=eff_sentinel_cfg.threshold,
            )

        label: str | None = None
        if ans.kind == "choice":
            label = ans.choice
        elif ans.kind == "noul" and ans.probability is not None:
            thresh = float(spec.thresholds.get("yes", 0.5))
            label = "yes" if ans.probability >= thresh else "no"
        elif ans.kind == "score" and ans.score is not None:
            label = str(round(ans.score))

        if use_cache and self._cache is not None:
            cache_entry: dict[str, Any] = {
                "spec_id": spec.spec_id,
                "label": label,
                "provider": provider_used,
                "model": model_used,
                "reducer_version": spec.reducer_version,
                "schema_version": spec.schema_version,
            }
            if type(sentinel_flagged) is bool:
                cache_entry["sentinel_flagged"] = sentinel_flagged
            used_fp = self._credentials.credential_fingerprint(provider_used, tenant=eff_tenant)
            write_key = build_composite_cache_key(
                spec_id=spec.spec_id,
                spec_version=f"{spec.schema_version}:{spec.prompt_version}",
                criteria_digest=spec.cache_fingerprint(),
                prompt_version=spec.prompt_version,
                reducer_version=spec.reducer_version,
                provider=provider_used,
                model=model_used,
                credential_fp=used_fp,
                tenant=eff_tenant,
                payload_digest=payload_digest,
                include_sentinel=include_sentinel,
                sentinel_digest=sentinel_digest,
            )
            self._cache.put_many([(spec.spec_id, write_key, cache_entry)], tenant=eff_tenant)

        return CheckResult(
            spec_id=spec.spec_id,
            label=label,
            probability=ans.probability,
            probabilities=dict(ans.probabilities) if ans.probabilities is not None else None,
            score=ans.score,
            confidence=ans.confidence,
            provider=provider_used,
            model=model_used,
            reducer_version=spec.reducer_version,
            sentinel_flagged=sentinel_flagged,
            from_cache=False,
        )

    def resolve_health_state(
        self,
        *,
        opted_in: bool,
        adc_present: bool,
    ) -> tuple[str, str, bool, bool, bool, bool, bool, bool]:
        """Zero-network, zero-subprocess, zero-secret health summary tuple."""
        pref = self._credentials.provider_preference()
        model_override, model_ok = self.resolve_model_override(None)
        project_present = self._credentials.gcp_project_id() is not None
        adc_auth = self._credentials.adc_state() is not None
        gemini_present = self._credentials.api_key("google_ai_studio") is not None
        typesafe_present = self._credentials.api_key("typesafe") is not None
        openrouter_present = self._credentials.api_key("openrouter") is not None
        google_model_ok = model_for_provider("google_ai_studio", model_override) is not None
        typesafe_model_ok = model_for_provider("typesafe", model_override) is not None

        mode = "local_only"
        if opted_in and model_ok and pref not in {"local", "invalid"}:
            if pref == "auto":
                if google_model_ok and gemini_present:
                    mode = "gemini_api_key"
                elif typesafe_model_ok and typesafe_present:
                    mode = "typesafe"
                elif openrouter_present:
                    mode = "openrouter"
                elif google_model_ok and project_present and adc_auth:
                    mode = "google_cloud"
            elif pref == "google_cloud":
                if google_model_ok and project_present and adc_auth:
                    mode = "google_cloud"
            elif pref == "gemini":
                if google_model_ok and gemini_present:
                    mode = "gemini_api_key"
            elif pref == "typesafe":
                if typesafe_model_ok and typesafe_present:
                    mode = "typesafe"
            elif pref == "openrouter":
                if openrouter_present:
                    mode = "openrouter"
        return (
            pref,
            mode,
            project_present,
            adc_present,
            adc_auth,
            gemini_present,
            typesafe_present,
            openrouter_present,
        )


__all__ = [
    "DEFAULT_SENTINEL_PROMPT_VERSION",
    "DEFAULT_SENTINEL_THRESHOLD",
    "SENTINEL_QUESTION_ID",
    "DecisionFallbackTracker",
    "DecisionRuntime",
    "plain_decision_failure_reason",
]
