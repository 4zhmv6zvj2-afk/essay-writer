"""Core types, constants, typed HTTP errors, and host port protocols for decision_model.

Leaf module: imports Python stdlib only and zero sibling modules.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, Protocol, runtime_checkable

DecisionKind = Literal["noul", "choice", "score"]
CheckMode = Literal["noul", "choice", "binary", "score"]
HttpErrorKind = Literal[
    "auth_failed",
    "forbidden_policy",
    "rate_limited",
    "overloaded",
    "http_client_error",
    "http_server_error",
    "payload_too_large",
    "timeout",
    "network_error",
    "invalid_response",
    "oauth_failed",
]

VALID_PROVIDER_PREFERENCES: Final[tuple[str, ...]] = (
    "auto",
    "google_cloud",
    "gemini",
    "typesafe",
    "openrouter",
    "local",
)

PROVIDER_ALIASES: Final[dict[str, str]] = {
    "google-cloud": "google_cloud",
    "google_ai_studio": "gemini",
    "google-ai-studio": "gemini",
    "type-safe": "typesafe",
    "type_safe": "typesafe",
    "free": "local",
    "free_only": "local",
    "free-only": "local",
    "off": "local",
    "disabled": "local",
    "none": "local",
}

DEFAULT_PROVIDER_MODELS: Final[dict[str, tuple[str, ...]]] = {
    "google_ai_studio": ("gemini-decision-2",),
    "google_cloud": ("gemini-decision-2",),
    "typesafe": ("jev-1.16.0",),
    "openrouter": (
        "perplexity/pplx-decider-v1.3:free",
        "liquid/d1.3-ultra",
        "microsoft/microsoft-decision-1.1",
    ),
}
DEFAULT_GOOGLE_MODEL: Final[str] = DEFAULT_PROVIDER_MODELS["google_ai_studio"][0]
DEFAULT_TYPESAFE_MODEL: Final[str] = DEFAULT_PROVIDER_MODELS["typesafe"][0]
DEFAULT_OPENROUTER_MODEL: Final[str] = DEFAULT_PROVIDER_MODELS["openrouter"][0]
DEFAULT_SENTINEL_PROMPT_VERSION: Final[str] = "sentinel_v2"
DEFAULT_DEADLINE_SECONDS: Final[float] = 10.0
OPENROUTER_MAX_ESTIMATED_TOKENS: Final[int] = 24_000
MAX_RESPONSE_BYTES: Final[int] = 512 * 1024
MAX_ADC_FILE_BYTES: Final[int] = 64 * 1024
MAX_POST_BODY_BYTES: Final[int] = 128 * 1024
MAX_MULTIMODAL_POST_BODY_BYTES: Final[int] = 6 * 1024 * 1024
MAX_MULTIMODAL_RAW_BYTES: Final[int] = 4 * 1024 * 1024
MAX_MULTIMODAL_PART_BYTES: Final[int] = (12 * 1024 * 1024) // 10
MAX_MULTIMODAL_PAGES: Final[int] = 3
MAX_MODEL_PLACEHOLDER: Final[str] = "m" * 80
MAX_SOLO_429_RETRY_DELAY_SECONDS: Final[float] = 1.5
MAX_RETRY_AFTER_SECONDS: Final[float] = 60.0

PNG_MAGIC: Final[bytes] = b"\x89PNG\r\n\x1a\n"
PDF_MAGIC: Final[bytes] = b"%PDF-"

GEMINI_PROVIDERS: Final[frozenset[str]] = frozenset({"google_cloud", "google_ai_studio"})
NOUL_CRITERIA_PROVIDERS: Final[frozenset[str]] = frozenset({"typesafe"})
ALLOWED_DIAG_PROVIDERS: Final[frozenset[str]] = frozenset(
    {"google_cloud", "google_ai_studio", "typesafe", "openrouter"}
)
BURST_FAILURE_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"auth_failed", "rate_limited", "overloaded", "timeout", "network_error", "oauth_failed"}
)
ALLOWED_DIAG_OUTCOMES: Final[frozenset[str]] = frozenset(
    {
        "ok",
        "auth_failed",
        "http_error",
        "rate_limited",
        "overloaded",
        "timeout",
        "network_error",
        "invalid_response",
        "oauth_failed",
        "fallback_local",
        "payload_too_large",
    }
)

OAUTH_TOKEN_URL: Final[str] = "https://oauth2.googleapis.com/token"  # noqa: S105 - public OAuth URL
OAUTH_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"oauth2.googleapis.com"})
AIPLATFORM_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"aiplatform.googleapis.com"})
AISTUDIO_URL: Final[str] = "https://generativelanguage.googleapis.com/v1beta/decisions"
AISTUDIO_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"generativelanguage.googleapis.com"})
TYPESAFE_URL: Final[str] = "https://api.typesafe.ai/v1/systemone"
TYPESAFE_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"api.typesafe.ai"})
OPENROUTER_URL: Final[str] = "https://openrouter.ai/api/v1/decisions"
OPENROUTER_MODELS_URL: Final[str] = (
    "https://openrouter.ai/api/v1/models?endpoints=/api/v1/decisions"
)
OPENROUTER_KEY_URL: Final[str] = "https://openrouter.ai/api/v1/key"
OPENROUTER_CREDITS_URL: Final[str] = "https://openrouter.ai/api/v1/credits"
DEFAULT_OPENROUTER_CATALOG_TTL_SECONDS: Final[float] = 3600.0
DEFAULT_OPENROUTER_CREDITS_TTL_SECONDS: Final[float] = 300.0
MAX_OPENROUTER_CATALOG_BYTES: Final[int] = 1024 * 1024
OPENROUTER_ALLOWED_HOSTS: Final[frozenset[str]] = frozenset({"openrouter.ai"})

PROJECT_RE: Final[re.Pattern[str]] = re.compile(r"^(?:[a-z][a-z0-9-]{4,28}[a-z0-9]|[0-9]{1,20})$")
MODEL_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9._:/-]{2,80}$")
QUESTION_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def normalize_provider_preference(raw: object) -> str | None:
    """Normalize a decision provider preference or alias to a canonical value, or None."""
    if not isinstance(raw, str):
        return None
    folded = raw.strip().casefold()
    if not folded:
        return None
    mapped = PROVIDER_ALIASES.get(folded, folded)
    if mapped in VALID_PROVIDER_PREFERENCES:
        return mapped
    return None


def is_valid_gcp_project_id(value: object) -> bool:
    """True when ``value`` matches a valid Google Cloud project ID or numeric project number."""
    return isinstance(value, str) and bool(value) and PROJECT_RE.fullmatch(value) is not None


def valid_header_secret(raw: object) -> str | None:
    """Return a stripped ASCII header-safe secret string, or None."""
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if not val:
        return None
    if any(ord(ch) < 32 or ord(ch) >= 127 or ch.isspace() for ch in val):
        return None
    return val


def valid_model_name(raw: object) -> str | None:
    """Return a validated model identifier string, or None."""
    if not isinstance(raw, str):
        return None
    val = raw.strip()
    if not val or MODEL_NAME_RE.fullmatch(val) is None:
        return None
    lowered = val.casefold()
    if ".." in val or "?" in val or "#" in val or "http://" in lowered or "https://" in lowered:
        return None
    if any(ch.isspace() for ch in val):
        return None
    return val


def salted_credential_fingerprint(
    provider: str,
    parts: Sequence[object],
    *,
    salt: bytes,
    tenant: str = "default",
) -> str:
    """Return a tenant-scoped HMAC-SHA256 digest of a provider's active credential inputs."""
    payload = [tenant, provider, *parts]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hmac.new(salt, encoded, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class DecisionQuestion:
    """Single Decisions API question specification."""

    question_id: str
    kind: DecisionKind
    instructions: str
    criteria: Mapping[str, str] | Sequence[str] | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.question_id, str)
            or QUESTION_ID_RE.fullmatch(self.question_id) is None
        ):
            raise ValueError("question_id must match ^[A-Za-z0-9_-]{1,64}$")
        if self.kind not in {"noul", "choice", "score"}:
            raise ValueError(f"Unsupported decision question kind: {self.kind!r}")
        if not isinstance(self.instructions, str) or not self.instructions.strip():
            raise ValueError("instructions must be a non-empty string")


@dataclass(frozen=True)
class DecisionAnswer:
    """Validated answer for one Decisions API question."""

    question_id: str
    kind: DecisionKind
    probability: float | None = None
    choice: str | None = None
    probabilities: dict[str, float] | None = None
    score: float | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class CheckSpec:
    """Versioned generic check specification for portable callers."""

    spec_id: str
    mode: CheckMode
    instructions: str
    labels: tuple[str, ...] = ()
    criteria: Mapping[str, str] | Sequence[str] | None = None
    thresholds: Mapping[str, float] = field(default_factory=dict)
    prompt_version: str = "v1"
    model_hint: str | None = None
    sentinel_version: str = DEFAULT_SENTINEL_PROMPT_VERSION
    sentinel_threshold: float = 0.75
    reducer_version: str = "v1"
    schema_version: int = 2

    def __post_init__(self) -> None:
        if not isinstance(self.spec_id, str) or QUESTION_ID_RE.fullmatch(self.spec_id) is None:
            raise ValueError("spec_id must match ^[A-Za-z0-9_-]{1,64}$")
        if self.mode not in {"noul", "choice", "binary", "score"}:
            raise ValueError(f"Unsupported check mode: {self.mode!r}")
        if not isinstance(self.instructions, str) or not self.instructions.strip():
            raise ValueError("instructions must be a non-empty string")
        if isinstance(self.sentinel_threshold, bool) or not isinstance(
            self.sentinel_threshold, (int, float)
        ):
            raise ValueError("sentinel_threshold must be a finite number in [0.0, 1.0]")
        try:
            thresh = float(self.sentinel_threshold)
        except (OverflowError, ValueError) as exc:
            raise ValueError("sentinel_threshold must be a finite number in [0.0, 1.0]") from exc
        if not math.isfinite(thresh) or not (0.0 <= thresh <= 1.0):
            raise ValueError("sentinel_threshold must be a finite number in [0.0, 1.0]")

    def to_question(self, question_id: str | None = None) -> DecisionQuestion:
        """Convert this check specification to a wire ``DecisionQuestion``."""
        qid = question_id if question_id is not None else self.spec_id
        kind: DecisionKind = "noul" if self.mode == "binary" else self.mode
        criteria = self.criteria
        if criteria is None and kind == "choice" and self.labels:
            criteria = {label: label for label in self.labels}
        return DecisionQuestion(
            question_id=qid,
            kind=kind,
            instructions=self.instructions,
            criteria=criteria,
        )

    def cache_fingerprint(self) -> str:
        """Return a canonical SHA-256 digest covering spec identity, criteria, and versions."""
        criteria_obj: object
        if isinstance(self.criteria, Mapping):
            criteria_obj = {str(k): str(v) for k, v in sorted(self.criteria.items())}
        elif isinstance(self.criteria, Sequence) and not isinstance(self.criteria, (str, bytes)):
            criteria_obj = [str(item) for item in self.criteria]
        else:
            criteria_obj = None
        payload = {
            "spec_id": self.spec_id,
            "mode": self.mode,
            "instructions": self.instructions,
            "labels": list(self.labels),
            "criteria": criteria_obj,
            "thresholds": {str(k): float(v) for k, v in sorted(self.thresholds.items())},
            "prompt_version": self.prompt_version,
            "sentinel_version": self.sentinel_version,
            "sentinel_threshold": float(self.sentinel_threshold),
            "reducer_version": self.reducer_version,
            "schema_version": self.schema_version,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CheckResult:
    """Generic result returned by ``DecisionRuntime.evaluate_check``."""

    spec_id: str
    label: str | None
    probability: float | None = None
    probabilities: Mapping[str, float] | None = None
    score: float | None = None
    confidence: float | None = None
    provider: str = ""
    model: str = ""
    reducer_version: str = "v1"
    sentinel_flagged: bool | None = None
    from_cache: bool = False


@dataclass(frozen=True)
class FallbackHint:
    """Compact, secret-free hint emitted when a provider fails over or falls back locally."""

    provider: str
    reason: str
    backup_used: str | None
    fallback_to_local: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "reason": self.reason,
            "backup_used": self.backup_used,
            "fallback_to_local": self.fallback_to_local,
        }


@dataclass(frozen=True)
class HttpErrorOutcome:
    """Typed HTTP/transport outcome preserving legacy diagnostic outcome mapping."""

    kind: HttpErrorKind
    legacy_outcome: str
    status: int | None = None
    retry_after_seconds: float | None = None
    is_credential_auth_failure: bool = False


def parse_retry_after(headers: Mapping[str, str] | None) -> float | None:
    """Parse a numeric ``Retry-After`` delay in seconds, bounded to ``MAX_RETRY_AFTER_SECONDS``."""
    if not headers:
        return None
    raw: str | None = None
    for key, val in headers.items():
        if isinstance(key, str) and key.casefold() == "retry-after" and isinstance(val, str):
            raw = val.strip()
            break
    if not raw:
        return None
    try:
        delay = float(raw)
    except ValueError:
        return None
    if not math.isfinite(delay) or delay < 0.0:
        return None
    return min(delay, MAX_RETRY_AFTER_SECONDS)


_AUTH_ERROR_PHRASES: Final[tuple[str, ...]] = (
    "invalid api key",
    "api key not valid",
    "invalid_api_key",
    "authentication_error",
)


def _message_signals_invalid_api_key(value: object) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.casefold()
    return any(phrase in lowered for phrase in _AUTH_ERROR_PHRASES)


def _body_signals_authentication_error(body: bytes | None) -> bool:
    if not body:
        return False
    sample = body[:16384].decode("utf-8", errors="ignore")
    if not sample.strip():
        return False
    try:
        payload = json.loads(sample)
    except json.JSONDecodeError:
        return False
    if not isinstance(payload, dict):
        return False
    detail = payload.get("detail")
    if isinstance(detail, dict):
        if detail.get("error_type") == "authentication_error":
            return True
        if _message_signals_invalid_api_key(detail.get("message")):
            return True
    if payload.get("error_type") == "authentication_error":
        return True
    err = payload.get("error")
    if isinstance(err, dict):
        if (
            err.get("status") == "UNAUTHENTICATED"
            or err.get("error_type") == "authentication_error"
            or _message_signals_invalid_api_key(err.get("message"))
        ):
            return True
        details = err.get("details")
        if isinstance(details, list):
            for item in details:
                if isinstance(item, dict) and item.get("reason") in {
                    "API_KEY_INVALID",
                    "CREDENTIALS_MISSING",
                }:
                    return True
    return False


def classify_http_status_detailed(
    status: int,
    *,
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    strict_403_auth: bool = True,
) -> HttpErrorOutcome:
    """Classify an HTTP status code into a typed ``HttpErrorOutcome``."""
    if status == 401:
        return HttpErrorOutcome(
            kind="auth_failed",
            legacy_outcome="auth_failed",
            status=status,
            is_credential_auth_failure=True,
        )
    if status == 403:
        if not strict_403_auth or _body_signals_authentication_error(body):
            return HttpErrorOutcome(
                kind="auth_failed",
                legacy_outcome="auth_failed",
                status=status,
                is_credential_auth_failure=True,
            )
        return HttpErrorOutcome(
            kind="forbidden_policy",
            legacy_outcome="http_error",
            status=status,
            is_credential_auth_failure=False,
        )
    if status == 413:
        return HttpErrorOutcome(
            kind="payload_too_large",
            legacy_outcome="http_error",
            status=status,
        )
    if status == 429:
        return HttpErrorOutcome(
            kind="rate_limited",
            legacy_outcome="rate_limited",
            status=status,
            retry_after_seconds=parse_retry_after(headers),
        )
    if status == 529:
        return HttpErrorOutcome(
            kind="overloaded",
            legacy_outcome="overloaded",
            status=status,
            retry_after_seconds=parse_retry_after(headers),
        )
    if 500 <= status <= 599:
        return HttpErrorOutcome(
            kind="http_server_error",
            legacy_outcome="http_error",
            status=status,
        )
    return HttpErrorOutcome(
        kind="http_client_error",
        legacy_outcome="http_error",
        status=status,
    )


# ---------------------------------------------------------------------------
# Host port 1: Transport
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TransportRequest:
    """Single outbound HTTP request executed via the host ``Transport`` port."""

    url: str
    method: str = "POST"
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""
    allowed_hosts: frozenset[str] = frozenset()
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS
    max_request_bytes: int = MAX_POST_BODY_BYTES
    max_response_bytes: int = MAX_RESPONSE_BYTES
    allow_redirects: bool = False


@dataclass(frozen=True)
class TransportResponse:
    """Response returned by a ``Transport`` implementation."""

    status: int
    headers: Mapping[str, str]
    body: bytes


class TransportError(Exception):
    """Typed transport error raised by ``Transport.send``."""

    def __init__(
        self,
        kind: Literal["timeout", "network_error", "http_error", "refused", "too_large"],
        message: str = "",
        *,
        status: int | None = None,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> None:
        super().__init__(message or kind)
        self.kind = kind
        self.status = status
        self.headers = dict(headers) if headers else {}
        self.body = body


@runtime_checkable
class Transport(Protocol):
    """Port handling ALL outbound HTTP, including OAuth token refresh."""

    def send(self, request: TransportRequest) -> TransportResponse: ...


# ---------------------------------------------------------------------------
# Host port 2: CredentialBroker
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AdcAuthorizedUser:
    """Validated local Google Cloud ``authorized_user`` ADC credentials."""

    client_id: str
    client_secret: str
    refresh_token: str
    source_id: str
    mtime_ns: int


@runtime_checkable
class CredentialBroker(Protocol):
    """Port supplying provider preferences, keys, OAuth/ADC material, and tenant-scoped fingerprints."""

    def provider_preference(self) -> str: ...
    def model_override(self) -> str | None: ...
    def raw_model_override(self) -> str | None: ...
    def api_key(self, provider: str) -> str | None: ...
    def gcp_project_id(self) -> str | None: ...
    def adc_state(self) -> AdcAuthorizedUser | None: ...
    def credential_fingerprint(self, provider: str, *, tenant: str = "default") -> str: ...
    def tenant_id(self) -> str: ...


class StaticCredentialBroker:
    """Standalone in-memory broker that never reads ``os.environ`` or personal ADC files."""

    def __init__(
        self,
        *,
        api_keys: Mapping[str, str] | None = None,
        provider_preference: str = "auto",
        model_override: str | None = None,
        gcp_project_id: str | None = None,
        adc: AdcAuthorizedUser | None = None,
        tenant: str = "default",
        fingerprint_salt: bytes | None = None,
    ) -> None:
        self._api_keys: dict[str, str] = {}
        if api_keys:
            for k, v in api_keys.items():
                norm = normalize_provider_preference(k) or k.strip().casefold()
                if norm == "gemini":
                    norm = "google_ai_studio"
                cleaned = valid_header_secret(v)
                if cleaned is not None:
                    self._api_keys[norm] = cleaned
        self._provider_pref = provider_preference
        self._raw_model_override = model_override
        self._gcp_project = gcp_project_id if is_valid_gcp_project_id(gcp_project_id) else None
        self._adc = adc
        self._tenant = tenant.strip() if isinstance(tenant, str) and tenant.strip() else "default"
        if fingerprint_salt is not None:
            if not isinstance(fingerprint_salt, (bytes, bytearray)) or len(fingerprint_salt) < 16:
                raise ValueError("fingerprint_salt must be at least 16 bytes")
            self._salt = bytes(fingerprint_salt)
            self._has_stable_salt = True
        else:
            self._salt = os.urandom(32)
            self._has_stable_salt = False

    @property
    def has_stable_salt(self) -> bool:
        """True when an explicit stable ``fingerprint_salt`` (>= 16 bytes) was supplied."""
        return self._has_stable_salt

    def provider_preference(self) -> str:
        raw = self._provider_pref
        if isinstance(raw, str) and raw.strip():
            return normalize_provider_preference(raw) or "invalid"
        return "auto"

    def raw_model_override(self) -> str | None:
        if isinstance(self._raw_model_override, str) and self._raw_model_override.strip():
            return self._raw_model_override.strip()
        return None

    def model_override(self) -> str | None:
        raw = self.raw_model_override()
        if raw is None:
            return None
        return valid_model_name(raw)

    def api_key(self, provider: str) -> str | None:
        key_name = "google_ai_studio" if provider == "gemini" else provider
        return self._api_keys.get(key_name)

    def gcp_project_id(self) -> str | None:
        return self._gcp_project

    def adc_state(self) -> AdcAuthorizedUser | None:
        return self._adc

    def tenant_id(self) -> str:
        return self._tenant

    def credential_fingerprint(self, provider: str, *, tenant: str = "default") -> str:
        effective_tenant = tenant or self._tenant
        if provider == "google_ai_studio":
            parts: list[object] = [self.api_key("google_ai_studio") or ""]
        elif provider == "typesafe":
            parts = [self.api_key("typesafe") or ""]
        elif provider == "openrouter":
            parts = [self.api_key("openrouter") or ""]
        elif provider == "google_cloud":
            adc = self._adc
            parts = [
                self._gcp_project or "",
                adc.source_id if adc is not None else "",
                adc.mtime_ns if adc is not None else None,
                [adc.client_id, adc.client_secret, adc.refresh_token] if adc is not None else None,
            ]
        else:
            parts = []
        return salted_credential_fingerprint(
            provider,
            parts,
            salt=self._salt,
            tenant=effective_tenant,
        )


# ---------------------------------------------------------------------------
# Host port 3: Clock / Sleeper
# ---------------------------------------------------------------------------


@runtime_checkable
class Clock(Protocol):
    """Port for monotonic and wall-clock timestamps."""

    def monotonic(self) -> float: ...
    def wall_time(self) -> float: ...


@runtime_checkable
class Sleeper(Protocol):
    """Port for bounded sleep/backoff delays."""

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """Default Clock/Sleeper delegating dynamically to stdlib ``time``."""

    def monotonic(self) -> float:
        return time.monotonic()

    def wall_time(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


# ---------------------------------------------------------------------------
# Host port 4: CacheStore
# ---------------------------------------------------------------------------


@runtime_checkable
class CacheStore(Protocol):
    """Port for bounded, float-free, tenant-scoped qualitative decision caches."""

    def get(
        self,
        namespace: str,
        key: str,
        *,
        tenant: str = "default",
    ) -> dict[str, Any] | None: ...

    def put_many(
        self,
        items: Sequence[tuple[str, str, Mapping[str, Any]]],
        *,
        tenant: str = "default",
    ) -> None: ...

    def clear(self) -> None: ...


# ---------------------------------------------------------------------------
# Host port 5: TextScrubber (mandatory) & DiagnosticSink (optional)
# ---------------------------------------------------------------------------


@runtime_checkable
class TextScrubber(Protocol):
    """Mandatory scrubber run before any event, cache write, or log."""

    def scrub(self, text: str) -> str: ...


@dataclass(frozen=True)
class DiagnosticEvent:
    """Versioned, secret-free diagnostic record for optional host observability."""

    tool: str
    outcome: str
    provider: str | None = None
    status: int | None = None
    question_count: int | None = None
    item_count: int | None = None
    provider_count: int | None = None
    elapsed_ms: int | None = None
    reason: str = ""
    schema_version: int = 1


@runtime_checkable
class DiagnosticSink(Protocol):
    """Optional host sink for versioned, pre-scrubbed diagnostic events."""

    def emit(self, event: DiagnosticEvent) -> None: ...


IsLiveFn = Callable[[], bool]
