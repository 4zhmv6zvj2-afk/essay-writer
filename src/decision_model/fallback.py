"""Secret-free fallback hint formatting and per-pass tracking."""

from __future__ import annotations

import threading
from typing import Any, Final

from decision_model.types import ALLOWED_DIAG_OUTCOMES, ALLOWED_DIAG_PROVIDERS

_FALLBACK_OUTCOME_PRIORITY: Final[dict[str, int]] = {
    "auth_failed": 0,
    "oauth_failed": 0,
    "rate_limited": 1,
    "free_quota_exhausted": 1,
    "overloaded": 1,
}


def plain_decision_failure_reason(provider: str, outcome: str) -> str:
    """Return a compact, secret-free, path-free, error-code-free plain-English failure reason."""
    if outcome == "auth_failed":
        if provider == "google_cloud":
            return "Google Cloud sign-in or project access was rejected and needs to be refreshed."
        return "The saved API key was rejected or expired."
    if outcome == "oauth_failed":
        return "Google Cloud sign-in expired and needs to be refreshed."
    if outcome == "free_quota_exhausted":
        if provider == "openrouter":
            return "OpenRouter's free request limit was reached."
        return "The service's free request limit was reached."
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
        reason = plain_decision_failure_reason(chosen_provider, chosen_outcome)
        if (
            chosen_outcome == "free_quota_exhausted"
            and chosen_provider == "openrouter"
            and fell_back_to_local
            and backup_used is None
        ):
            reason = (
                "OpenRouter's free request limit was reached, "
                "so Essay Writer used the built-in checker instead."
            )
        return {
            "provider": chosen_provider,
            "reason": reason,
            "backup_used": backup_used,
            "fallback_to_local": fell_back_to_local,
        }
