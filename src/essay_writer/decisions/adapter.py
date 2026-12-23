"""Essay Writer adapter wiring ``decision_model`` to ``safe_url``, ``setup_store``, ``redaction``, and ``operator_event``."""

from __future__ import annotations

import os
import stat
import sys
import time
import urllib.error
import urllib.parse
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, Literal

from decision_model import (
    DEFAULT_DEADLINE_SECONDS,
    DEFAULT_GOOGLE_MODEL,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_PROVIDER_MODELS,
    DEFAULT_SENTINEL_THRESHOLD,
    DEFAULT_TYPESAFE_MODEL,
    OPENROUTER_MAX_ESTIMATED_TOKENS,
    SENTINEL_INSTRUCTIONS,
    SENTINEL_QUESTION_ID,
    TYPESAFE_ALLOWED_HOSTS,
    TYPESAFE_URL,
    VALID_PROVIDER_PREFERENCES,
    AdcAuthorizedUser,
    DecisionAnswer,
    DecisionFallbackTracker,
    DecisionKind,
    DecisionQuestion,
    DecisionRuntime,
    DiagnosticEvent,
    TransportError,
    TransportRequest,
    TransportResponse,
    evaluate_sentinel_answer,
    is_valid_gcp_project_id,
    make_sentinel_question,
    normalize_provider_preference,
    plain_decision_failure_reason,
    salted_credential_fingerprint,
)
from decision_model.providers import (
    build_multimodal_request_body,
    build_request_body,
    estimate_decision_tokens,
    parse_decision_response,
    parse_single_answer,
    read_adc_authorized_user_file,
)
from decision_model.types import (
    BURST_FAILURE_OUTCOMES,
    MAX_ADC_FILE_BYTES,
    MAX_MODEL_PLACEHOLDER,
    MAX_MULTIMODAL_PAGES,
    MAX_MULTIMODAL_PART_BYTES,
    MAX_MULTIMODAL_RAW_BYTES,
    MAX_RESPONSE_BYTES,
    MAX_SOLO_429_RETRY_DELAY_SECONDS,
    OAUTH_ALLOWED_HOSTS,
    OAUTH_TOKEN_URL,
    valid_header_secret,
)
from essay_writer.diagnostics import operator_event, redaction
from essay_writer.research import safe_url
from essay_writer.workspace import setup_store

RERANK_ENV: Final[str] = "ESSAY_WRITER_DECISION_RERANK"
AUDIT_ENV: Final[str] = "ESSAY_WRITER_DECISION_AUDIT"
PROVIDER_ENV: Final[str] = "ESSAY_WRITER_DECISION_PROVIDER"
MODEL_ENV: Final[str] = "ESSAY_WRITER_DECISION_MODEL"
PROJECT_ENV: Final[str] = "GOOGLE_CLOUD_PROJECT"
GEMINI_KEY_ENV: Final[str] = "GEMINI_API_KEY"
TYPESAFE_KEY_ENV: Final[str] = "TYPESAFE_API_KEY"
OPENROUTER_KEY_ENV: Final[str] = "OPENROUTER_API_KEY"
CLOUDSDK_CONFIG_ENV: Final[str] = "CLOUDSDK_CONFIG"

MAX_GOOGLE_BATCH_PAPERS: Final[int] = 25
MAX_OPENROUTER_BATCH_PAPERS: Final[int] = 20
MAX_PAPER_ABSTRACT_CHARS: Final[int] = 1200
MAX_SUB_QUESTIONS: Final[int] = 5
SENTINEL_THRESHOLD: Final[float] = DEFAULT_SENTINEL_THRESHOLD
_BURST_FAILURE_OUTCOMES: Final[frozenset[str]] = BURST_FAILURE_OUTCOMES

_ON: Final[frozenset[str]] = frozenset({"1", "true", "on", "yes"})
_OFF: Final[frozenset[str]] = frozenset({"0", "false", "off", "no"})
_DIAG_TOOL: Final[str] = "decision_rerank"


def _env_or_secret(name: str) -> str | None:
    raw = os.environ.get(name, "").strip()
    if raw:
        return raw
    return setup_store.read_setup_secret(name)


def _adc_credentials_path() -> Path:
    custom = os.environ.get(CLOUDSDK_CONFIG_ENV, "").strip()
    if custom:
        base = Path(custom).expanduser()
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "").strip()
        base = (
            (Path(appdata) / "gcloud")
            if appdata
            else (Path.home() / "AppData" / "Roaming" / "gcloud")
        )
    else:
        base = Path.home() / ".config" / "gcloud"
    return base / "application_default_credentials.json"


def _adc_file_is_present(adc_path: Path) -> bool:
    try:
        st = adc_path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


class EssayWriterTransport:
    """Adapter delegating all outbound HTTP to ``safe_url.open_url``."""

    def __init__(self, *, legacy_transport: safe_url.Transport | None = None) -> None:
        self._legacy_transport = legacy_transport

    def send(self, request: TransportRequest) -> TransportResponse:
        open_kwargs: dict[str, Any] = {
            "method": request.method,
            "data": (request.body or None) if request.method.upper() == "GET" else request.body,
            "headers": dict(request.headers),
            "max_bytes": request.max_response_bytes,
            "allow_redirects": request.allow_redirects,
            "deadline_seconds": request.deadline_seconds,
            "max_attempts": 1,
            "allowed_hosts": request.allowed_hosts,
            "transport": self._legacy_transport,
        }
        if request.max_request_bytes != safe_url.MAX_POST_BODY_BYTES:
            open_kwargs["max_post_bytes"] = request.max_request_bytes
        try:
            with safe_url.open_url(request.url, **open_kwargs) as response:
                status = int(getattr(response, "status", 200) or 200)
                raw_headers = getattr(response, "headers", None)
                headers = dict(raw_headers) if isinstance(raw_headers, Mapping) else {}
                raw_body = response.read()
        except safe_url.GaveUp as exc:
            if exc.status is not None:
                raise TransportError(
                    "http_error",
                    str(exc.reason),
                    status=exc.status,
                    headers=exc.headers,
                ) from exc
            if isinstance(exc.__cause__, TimeoutError) or isinstance(exc.reason, TimeoutError):
                raise TransportError("timeout", safe_url.TIMEOUT_COPY) from exc
            if exc.reason == safe_url.TIMEOUT_COPY:
                raise TransportError("timeout", safe_url.TIMEOUT_COPY) from exc
            raise TransportError("network_error", str(exc.reason)) from exc
        except TimeoutError as exc:
            raise TransportError("timeout", safe_url.TIMEOUT_COPY) from exc
        except urllib.error.HTTPError as exc:
            err_status = int(exc.code or 0) or None
            err_headers = (
                {str(k): str(v) for k, v in exc.headers.items()}
                if exc.headers is not None and hasattr(exc.headers, "items")
                else None
            )
            if err_status is not None:
                raise TransportError(
                    "http_error",
                    str(exc),
                    status=err_status,
                    headers=err_headers,
                ) from exc
            raise TransportError("network_error", str(exc)) from exc
        except (safe_url.Refused, urllib.error.URLError, OSError, ValueError) as exc:
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
                raise TransportError("timeout", safe_url.TIMEOUT_COPY) from exc
            raise TransportError("network_error", str(exc)) from exc
        return TransportResponse(status=status, headers=headers, body=raw_body)


class EssayWriterCredentialBroker:
    """Adapter reading Essay Writer env overrides, ``setup.secrets.json``, and local gcloud ADC."""

    def __init__(self) -> None:
        self._salt: bytes = os.urandom(32)

    def provider_preference(self) -> str:
        raw_env = os.environ.get(PROVIDER_ENV)
        if isinstance(raw_env, str) and raw_env.strip():
            return normalize_provider_preference(raw_env) or "invalid"
        stored = setup_store.read_setup_secret(PROVIDER_ENV)
        if isinstance(stored, str) and stored.strip():
            return normalize_provider_preference(stored) or "invalid"
        return "auto"

    def raw_model_override(self) -> str | None:
        return _env_or_secret(MODEL_ENV)

    def model_override(self) -> str | None:
        override, ok = DEFAULT_RUNTIME.resolve_model_override(None)
        return override if ok else None

    def api_key(self, provider: str) -> str | None:
        if provider in {"google_ai_studio", "gemini"}:
            return valid_header_secret(_env_or_secret(GEMINI_KEY_ENV))
        if provider == "typesafe":
            return valid_header_secret(_env_or_secret(TYPESAFE_KEY_ENV))
        if provider == "openrouter":
            return valid_header_secret(_env_or_secret(OPENROUTER_KEY_ENV))
        return None

    def gcp_project_id(self) -> str | None:
        raw = _env_or_secret(PROJECT_ENV)
        if not raw or not is_valid_gcp_project_id(raw):
            return None
        return raw

    def adc_state(self) -> AdcAuthorizedUser | None:
        return read_adc_authorized_user_file(_adc_credentials_path(), max_bytes=MAX_ADC_FILE_BYTES)

    def tenant_id(self) -> str:
        return "default"

    def credential_fingerprint(self, provider: str, *, tenant: str = "default") -> str:
        effective_tenant = tenant or self.tenant_id()
        if provider == "google_ai_studio":
            parts: list[object] = [self.api_key("google_ai_studio") or ""]
        elif provider == "typesafe":
            parts = [self.api_key("typesafe") or ""]
        elif provider == "openrouter":
            parts = [self.api_key("openrouter") or ""]
        elif provider == "google_cloud":
            adc_path = _adc_credentials_path()
            adc = read_adc_authorized_user_file(adc_path, max_bytes=MAX_ADC_FILE_BYTES)
            loaded = (
                [adc.client_id, adc.client_secret, adc.refresh_token, adc.mtime_ns]
                if adc is not None
                else None
            )
            parts = [
                self.gcp_project_id() or "",
                str(adc_path),
                loaded,
            ]
        else:
            parts = []
        return salted_credential_fingerprint(
            provider,
            parts,
            salt=self._salt,
            tenant=effective_tenant,
        )


class EssayWriterTextScrubber:
    """Adapter forwarding to ``essay_writer.diagnostics.redaction.scrub``."""

    def scrub(self, text: str) -> str:
        return redaction.scrub(text)


class EssayWriterDiagnosticSink:
    """Adapter forwarding decision diagnostics to ``operator_event`` when debug mode is on."""

    def emit(self, event: DiagnosticEvent) -> None:
        if not operator_event.events_enabled():
            return
        record: dict[str, object] = {
            "tool": event.tool,
            "phase": "read",
            "ok": event.outcome == "ok",
            "reason": event.reason,
        }
        if event.outcome != "ok":
            record["error"] = event.outcome
        if (
            isinstance(event.item_count, int)
            and not isinstance(event.item_count, bool)
            and event.item_count >= 0
        ):
            record["sources_n"] = event.item_count
        operator_event.emit(record)


DEFAULT_BROKER: Final[EssayWriterCredentialBroker] = EssayWriterCredentialBroker()
DEFAULT_RUNTIME: Final[DecisionRuntime] = DecisionRuntime(
    credentials=DEFAULT_BROKER,
    transport=EssayWriterTransport(),
    scrubber=EssayWriterTextScrubber(),
    diagnostics=EssayWriterDiagnosticSink(),
    strict_403_auth=True,
    openrouter_dynamic_models=True,
    openrouter_check_credits=True,
)


def _wrap_transport(legacy_transport: safe_url.Transport | None) -> EssayWriterTransport:
    return EssayWriterTransport(legacy_transport=legacy_transport)


def clear_decision_token_cache() -> None:
    """Clear the in-memory Google Cloud OAuth access-token cache and session auth/outcome state."""
    DEFAULT_RUNTIME.clear_state()


def last_decision_outcomes() -> dict[str, str]:
    """Return secret-free ``{provider: outcome}`` for active credentials (zero network/subprocess)."""
    return DEFAULT_RUNTIME.last_outcomes()


def session_excluded_providers() -> tuple[str, ...]:
    """Return sorted tuple of providers currently excluded in this session due to auth failure."""
    return DEFAULT_RUNTIME.session_excluded_providers()


def decision_provider_preference() -> str:
    """Return canonical provider preference (auto, google_cloud, gemini, typesafe, openrouter, local, invalid)."""
    return DEFAULT_BROKER.provider_preference()


def rerank_opted_in() -> bool:
    if decision_provider_preference() in {"local", "invalid"}:
        return False
    raw_env = os.environ.get(RERANK_ENV)
    if isinstance(raw_env, str) and raw_env.strip():
        folded = raw_env.strip().casefold()
        if folded in _OFF:
            return False
        return folded in _ON
    stored = setup_store.read_setup_secret(RERANK_ENV)
    return isinstance(stored, str) and stored.strip().casefold() in _ON


def decision_audit_opted_in() -> bool:
    """True only when ESSAY_WRITER_DECISION_AUDIT is explicitly enabled and provider is valid."""
    if decision_provider_preference() in {"local", "invalid"}:
        return False
    raw_env = os.environ.get(AUDIT_ENV)
    if isinstance(raw_env, str) and raw_env.strip():
        folded = raw_env.strip().casefold()
        if folded in _OFF:
            return False
        return folded in _ON
    stored = setup_store.read_setup_secret(AUDIT_ENV)
    if isinstance(stored, str) and stored.strip():
        folded = stored.strip().casefold()
        if folded in _OFF:
            return False
        return folded in _ON
    return False


def decision_model_override() -> str | None:
    """Return validated ESSAY_WRITER_DECISION_MODEL override if configured, else None."""
    override, ok = DEFAULT_RUNTIME.resolve_model_override(None)
    return override if ok else None


def resolve_model_override(explicit_model: str | None) -> tuple[str | None, bool]:
    """Return (validated_override, ok). When invalid override is explicitly set, ok is False."""
    return DEFAULT_RUNTIME.resolve_model_override(explicit_model)


def configured_providers() -> tuple[str, ...]:
    return DEFAULT_RUNTIME.configured_providers()


def eligible_providers_for_model(
    providers: Sequence[str],
    model_override: str | None,
    *,
    exclude_providers: Collection[str] = (),
    respect_session_exclusions: bool = True,
) -> tuple[str, ...]:
    return DEFAULT_RUNTIME.eligible_providers_for_model(
        providers,
        model_override,
        exclude_providers=exclude_providers,
        respect_session_exclusions=respect_session_exclusions,
    )


def partition_session_excluded_providers(
    configured: Sequence[str],
    *,
    fallback_tracker: DecisionFallbackTracker | None = None,
    failed_providers_out: set[str] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return DEFAULT_RUNTIME.partition_session_excluded_providers(
        configured,
        fallback_tracker=fallback_tracker,
        failed_providers_out=failed_providers_out,
    )


def remaining_budget(deadline_at: float) -> float:
    return DEFAULT_RUNTIME.remaining_budget(deadline_at)


def provider_attempt_deadline(
    deadline_at: float,
    *,
    provider_index: int,
    provider_count: int,
) -> float:
    return DEFAULT_RUNTIME.provider_attempt_deadline(
        deadline_at,
        provider_index=provider_index,
        provider_count=provider_count,
    )


def active_decision_providers(
    *,
    model: str | None = None,
    exclude_providers: Collection[str] = (),
    gemini_only: bool = False,
) -> tuple[str, ...]:
    """Return active eligible providers in priority order, respecting session auth exclusions."""
    return DEFAULT_RUNTIME.active_providers(
        model=model,
        exclude_providers=exclude_providers,
        gemini_only=gemini_only,
    )


def primary_configured_provider(
    *,
    exclude_providers: Collection[str] = (),
    gemini_only: bool = False,
) -> str | None:
    """Return canonical preference name of the highest-priority configured provider, or None."""
    return DEFAULT_RUNTIME.primary_configured_provider(
        exclude_providers=exclude_providers,
        gemini_only=gemini_only,
    )


def has_gemini_audit_provider(*, exclude_providers: Collection[str] = ()) -> bool:
    """True iff audit is opted in and at least one eligible Gemini provider is active."""
    if not decision_audit_opted_in():
        return False
    return bool(active_decision_providers(exclude_providers=exclude_providers, gemini_only=True))


def should_enforce_openrouter_token_cap(*, exclude_providers: Collection[str] = ()) -> bool:
    """True when OpenRouter is an active candidate provider under the current configuration."""
    return "openrouter" in active_decision_providers(exclude_providers=exclude_providers)


def adc_authorized_user_present() -> bool:
    """Zero-network, zero-subprocess check that valid local authorized_user ADC exists."""
    return DEFAULT_BROKER.adc_state() is not None


def adc_oauth_probe_state() -> tuple[Literal["ok", "missing", "invalid"], bytes | None]:
    """Inspect local ADC offline and return refresh form bytes when valid."""
    adc_path = _adc_credentials_path()
    try:
        adc_path.lstat()
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "invalid", None
    adc = read_adc_authorized_user_file(adc_path, max_bytes=MAX_ADC_FILE_BYTES)
    if adc is None:
        return "invalid", None
    form = urllib.parse.urlencode(
        {
            "client_id": adc.client_id,
            "client_secret": adc.client_secret,
            "refresh_token": adc.refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    return "ok", form


def decision_reranker_health() -> dict[str, Any]:
    """Zero-network, zero-subprocess, zero-secret health summary for the decision reranker."""
    opted_in = rerank_opted_in()
    adc_present = _adc_file_is_present(_adc_credentials_path())
    (
        pref,
        mode,
        project_present,
        adc_present_out,
        adc_auth,
        gemini_present,
        typesafe_present,
        openrouter_present,
    ) = DEFAULT_RUNTIME.resolve_health_state(opted_in=opted_in, adc_present=adc_present)
    return {
        "enabled": mode != "local_only",
        "mode": mode,
        "provider_preference": pref,
        "google_cloud_project_present": project_present,
        "adc_present": adc_present_out,
        "adc_authorized_user": adc_auth,
        "gemini_key_present": gemini_present,
        "typesafe_key_present": typesafe_present,
        "openrouter_key_present": openrouter_present,
        "last_outcomes": last_decision_outcomes(),
    }


def decision_audit_health() -> dict[str, object]:
    """Zero-network, zero-subprocess, zero-secret health summary for opt-in semantic audit."""
    opted_in = decision_audit_opted_in()
    adc_present = _adc_file_is_present(_adc_credentials_path())
    pref, mode, *_rest = DEFAULT_RUNTIME.resolve_health_state(
        opted_in=opted_in, adc_present=adc_present
    )
    return {
        "enabled": mode != "local_only",
        "opted_in": opted_in,
        "mode": mode,
        "provider_preference": pref,
        "last_outcomes": last_decision_outcomes(),
    }


def emit_decision_diagnostic(
    *,
    diag_tool: str,
    outcome: str,
    provider: str | None = None,
    status: int | None = None,
    question_count: int | None = None,
    item_count: int | None = None,
    provider_count: int | None = None,
    elapsed_ms: int | None = None,
) -> None:
    """Public wrapper for emitting one secret-free decision diagnostic event."""
    DEFAULT_RUNTIME.emit_diagnostic(
        diag_tool=diag_tool,
        outcome=outcome,
        provider=provider,
        status=status,
        question_count=question_count,
        item_count=item_count,
        provider_count=provider_count,
        elapsed_ms=elapsed_ms,
    )


def build_decision_request_body(
    model: str,
    input_text: str,
    questions: Sequence[DecisionQuestion],
    *,
    input_field: str = "state",
    enforce_openrouter_token_cap: bool = False,
) -> bytes | None:
    """Serialize one Decisions API payload and enforce byte and optional OpenRouter token caps."""
    max_tokens = OPENROUTER_MAX_ESTIMATED_TOKENS if enforce_openrouter_token_cap else None
    return build_request_body(
        model,
        input_text,
        questions,
        input_field=input_field,
        provider="openrouter" if enforce_openrouter_token_cap else None,
        max_post_bytes=safe_url.MAX_POST_BODY_BYTES,
        max_estimated_tokens=max_tokens,
    )


def build_multimodal_decision_request_body(
    model: str,
    input_text: str,
    image_parts: Sequence[tuple[str, bytes]],
    questions: Sequence[DecisionQuestion],
) -> bytes | None:
    """Serialize one Gemini multimodal Decisions API payload under safe_url.MAX_MULTIMODAL_POST_BODY_BYTES."""
    return build_multimodal_request_body(
        model,
        input_text,
        image_parts,
        questions,
        max_post_bytes=safe_url.MAX_MULTIMODAL_POST_BODY_BYTES,
    )


def record_session_excluded_fallback(
    fallback_tracker: DecisionFallbackTracker,
    *,
    exclude_providers: Collection[str] = (),
    failed_providers_out: set[str] | None = None,
) -> None:
    """Record session-auth-excluded providers and local fallback without network calls."""
    DEFAULT_RUNTIME.record_session_excluded_fallback(
        fallback_tracker,
        exclude_providers=exclude_providers,
        failed_providers_out=failed_providers_out,
    )


def call_provider_with_model(
    provider: str,
    *,
    input_text: str,
    questions: Sequence[DecisionQuestion],
    model_override: str | None,
    deadline_at: float,
    transport: safe_url.Transport | None,
    paper_count: int | None = None,
    diag_tool: str = _DIAG_TOOL,
    outcomes_out: list[str] | None = None,
    image_parts: Sequence[tuple[str, bytes]] | None = None,
    allow_partial: bool = False,
    skipped_out: dict[str, str] | None = None,
) -> tuple[dict[str, DecisionAnswer], str] | None:
    return DEFAULT_RUNTIME.call_provider_with_model(
        provider,
        input_text=input_text,
        questions=questions,
        model_override=model_override,
        deadline_at=deadline_at,
        transport=_wrap_transport(transport),
        item_count=paper_count,
        diag_tool=diag_tool,
        outcomes_out=outcomes_out,
        image_parts=image_parts,
        allow_partial=allow_partial,
        skipped_out=skipped_out,
        max_post_bytes=safe_url.MAX_POST_BODY_BYTES,
        max_multimodal_post_bytes=safe_url.MAX_MULTIMODAL_POST_BODY_BYTES,
        openrouter_max_tokens=OPENROUTER_MAX_ESTIMATED_TOKENS,
    )


def evaluate_decisions_with_meta(
    input_text: str,
    questions: Sequence[DecisionQuestion],
    *,
    model: str | None = None,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    is_live: Callable[[], bool] | None = None,
    transport: safe_url.Transport | None = None,
    opt_in_gate: Literal["rerank", "audit"] = "rerank",
    diag_tool: str = _DIAG_TOOL,
    outcomes_out: list[str] | None = None,
    allow_partial: bool = False,
    skipped_out: dict[str, str] | None = None,
    exclude_providers: Collection[str] = (),
    failed_providers_out: set[str] | None = None,
    fallback_tracker: DecisionFallbackTracker | None = None,
    solo_429_retry_delay_seconds: float = 0.0,
) -> tuple[dict[str, DecisionAnswer], str, str] | None:
    """Evaluate structured questions and return ``(answers, provider_name, model_name)`` or ``None``."""
    raw_gate: object = opt_in_gate
    if raw_gate == "audit":
        if not decision_audit_opted_in():
            return None
    elif raw_gate == "rerank":
        if not rerank_opted_in():
            return None
    else:
        return None
    live_check = is_live or (lambda: safe_url.resolver_mode() == "live")
    return DEFAULT_RUNTIME.evaluate_decisions_with_meta(
        input_text,
        questions,
        model=model,
        deadline_seconds=deadline_seconds,
        is_live=live_check,
        transport=_wrap_transport(transport),
        diag_tool=diag_tool,
        outcomes_out=outcomes_out,
        allow_partial=allow_partial,
        skipped_out=skipped_out,
        exclude_providers=exclude_providers,
        failed_providers_out=failed_providers_out,
        fallback_tracker=fallback_tracker,
        solo_429_retry_delay_seconds=solo_429_retry_delay_seconds,
        max_post_bytes=safe_url.MAX_POST_BODY_BYTES,
        openrouter_max_tokens=OPENROUTER_MAX_ESTIMATED_TOKENS,
    )


def evaluate_multimodal_decisions_with_meta(
    input_text: str,
    image_parts: Sequence[tuple[str, bytes]],
    questions: Sequence[DecisionQuestion],
    *,
    model: str | None = None,
    opt_in_gate: Literal["rerank", "audit"] = "audit",
    diag_tool: str = "decision_multimodal_audit",
    deadline_seconds: float = 20.0,
    is_live: Callable[[], bool] | None = None,
    transport: safe_url.Transport | None = None,
    outcomes_out: list[str] | None = None,
    allow_partial: bool = False,
    skipped_out: dict[str, str] | None = None,
    exclude_providers: Collection[str] = (),
    failed_providers_out: set[str] | None = None,
    fallback_tracker: DecisionFallbackTracker | None = None,
    solo_429_retry_delay_seconds: float = 0.0,
) -> tuple[dict[str, DecisionAnswer], str, str] | None:
    """Evaluate Gemini-only multimodal Decisions API questions and return ``(answers, provider, model)``."""
    raw_gate: object = opt_in_gate
    if raw_gate == "audit":
        if not decision_audit_opted_in():
            return None
    elif raw_gate == "rerank":
        if not rerank_opted_in():
            return None
    else:
        return None
    live_check = is_live or (lambda: safe_url.resolver_mode() == "live")
    return DEFAULT_RUNTIME.evaluate_multimodal_decisions_with_meta(
        input_text,
        image_parts,
        questions,
        model=model,
        diag_tool=diag_tool,
        deadline_seconds=deadline_seconds,
        is_live=live_check,
        transport=_wrap_transport(transport),
        outcomes_out=outcomes_out,
        allow_partial=allow_partial,
        skipped_out=skipped_out,
        exclude_providers=exclude_providers,
        failed_providers_out=failed_providers_out,
        fallback_tracker=fallback_tracker,
        solo_429_retry_delay_seconds=solo_429_retry_delay_seconds,
        max_multimodal_post_bytes=safe_url.MAX_MULTIMODAL_POST_BODY_BYTES,
    )


def evaluate_decisions(
    input_text: str,
    questions: Sequence[DecisionQuestion],
    *,
    model: str | None = None,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    is_live: Callable[[], bool] | None = None,
    transport: safe_url.Transport | None = None,
    opt_in_gate: Literal["rerank", "audit"] = "rerank",
    diag_tool: str = _DIAG_TOOL,
) -> dict[str, DecisionAnswer] | None:
    """Evaluate structured ``noul`` / ``choice`` / ``score`` questions via Decisions API."""
    result = evaluate_decisions_with_meta(
        input_text,
        questions,
        model=model,
        deadline_seconds=deadline_seconds,
        is_live=is_live,
        transport=transport,
        opt_in_gate=opt_in_gate,
        diag_tool=diag_tool,
    )
    return result[0] if result is not None else None


# Private-name aliases preserved solely for existing white-box unit tests inside tests/.
_provider_preference = decision_provider_preference
_rerank_opted_in = rerank_opted_in
_configured_providers = configured_providers
_build_request_body = build_request_body
_parse_decision_response = parse_decision_response
_parse_single_answer = parse_single_answer


__all__ = [
    "AUDIT_ENV",
    "CLOUDSDK_CONFIG_ENV",
    "DEFAULT_BROKER",
    "DEFAULT_DEADLINE_SECONDS",
    "DEFAULT_GOOGLE_MODEL",
    "DEFAULT_OPENROUTER_MODEL",
    "DEFAULT_PROVIDER_MODELS",
    "DEFAULT_RUNTIME",
    "DEFAULT_TYPESAFE_MODEL",
    "GEMINI_KEY_ENV",
    "MAX_ADC_FILE_BYTES",
    "MAX_GOOGLE_BATCH_PAPERS",
    "MAX_MODEL_PLACEHOLDER",
    "MAX_MULTIMODAL_PAGES",
    "MAX_MULTIMODAL_PART_BYTES",
    "MAX_MULTIMODAL_RAW_BYTES",
    "MAX_OPENROUTER_BATCH_PAPERS",
    "MAX_PAPER_ABSTRACT_CHARS",
    "MAX_RESPONSE_BYTES",
    "MAX_SOLO_429_RETRY_DELAY_SECONDS",
    "MAX_SUB_QUESTIONS",
    "MODEL_ENV",
    "OAUTH_ALLOWED_HOSTS",
    "OAUTH_TOKEN_URL",
    "OPENROUTER_KEY_ENV",
    "OPENROUTER_MAX_ESTIMATED_TOKENS",
    "PROJECT_ENV",
    "PROVIDER_ENV",
    "RERANK_ENV",
    "SENTINEL_INSTRUCTIONS",
    "SENTINEL_QUESTION_ID",
    "SENTINEL_THRESHOLD",
    "TYPESAFE_ALLOWED_HOSTS",
    "TYPESAFE_KEY_ENV",
    "TYPESAFE_URL",
    "VALID_PROVIDER_PREFERENCES",
    "DecisionAnswer",
    "DecisionFallbackTracker",
    "DecisionKind",
    "DecisionQuestion",
    "active_decision_providers",
    "adc_authorized_user_present",
    "adc_oauth_probe_state",
    "build_decision_request_body",
    "build_multimodal_decision_request_body",
    "build_request_body",
    "call_provider_with_model",
    "clear_decision_token_cache",
    "configured_providers",
    "decision_audit_health",
    "decision_audit_opted_in",
    "decision_model_override",
    "decision_provider_preference",
    "decision_reranker_health",
    "eligible_providers_for_model",
    "emit_decision_diagnostic",
    "estimate_decision_tokens",
    "evaluate_decisions",
    "evaluate_decisions_with_meta",
    "evaluate_multimodal_decisions_with_meta",
    "evaluate_sentinel_answer",
    "has_gemini_audit_provider",
    "is_valid_gcp_project_id",
    "last_decision_outcomes",
    "make_sentinel_question",
    "normalize_provider_preference",
    "parse_decision_response",
    "parse_single_answer",
    "partition_session_excluded_providers",
    "plain_decision_failure_reason",
    "primary_configured_provider",
    "provider_attempt_deadline",
    "record_session_excluded_fallback",
    "remaining_budget",
    "rerank_opted_in",
    "resolve_model_override",
    "session_excluded_providers",
    "should_enforce_openrouter_token_cap",
    "time",
]
