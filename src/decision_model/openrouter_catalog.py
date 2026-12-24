"""Upfront OpenRouter Decisions API model discovery and credit gating (stdlib-only)."""

from __future__ import annotations

import json
import math
import threading
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from decision_model.types import (
    DEFAULT_OPENROUTER_CATALOG_TTL_SECONDS,
    DEFAULT_OPENROUTER_CREDITS_TTL_SECONDS,
    MAX_OPENROUTER_CATALOG_BYTES,
    MAX_RESPONSE_BYTES,
    OPENROUTER_ALLOWED_HOSTS,
    OPENROUTER_CREDITS_URL,
    OPENROUTER_KEY_URL,
    OPENROUTER_MODELS_URL,
    Clock,
    SystemClock,
    Transport,
    TransportError,
    TransportRequest,
    valid_model_name,
)


def _finite_number(value: object, *, allow_str: bool = False) -> float | None:
    """Return ``float(value)`` for finite non-bool numbers (optionally numeric strings)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            num = float(value)
        except (OverflowError, ValueError):
            return None
        return num if math.isfinite(num) else None
    if allow_str and isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            num = float(raw)
        except (OverflowError, ValueError):
            return None
        return num if math.isfinite(num) else None
    return None


def _parse_json_dict(raw_body: bytes, *, max_bytes: int) -> dict[str, Any] | None:
    if not isinstance(raw_body, (bytes, bytearray)) or len(raw_body) > max_bytes:
        return None
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _parse_nonneg_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    if isinstance(value, str):
        v = value
        if not v or len(v) > 64 or not v.isascii() or "_" in v or any(c.isspace() for c in v):
            return None
    try:
        dec = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    return dec if dec.is_finite() and dec >= 0 else None


def _is_exact_zero_price(value: object) -> bool:
    dec = _parse_nonneg_decimal(value)
    return dec is not None and dec == 0


def _paid_model_cost(pricing: object) -> Decimal | None:
    if not isinstance(pricing, Mapping):
        return None
    prompt = _parse_nonneg_decimal(pricing.get("prompt"))
    completion = _parse_nonneg_decimal(pricing.get("completion"))
    if prompt is None or completion is None:
        return None
    if any(v is not None and _parse_nonneg_decimal(v) is None for v in pricing.values()):
        return None
    try:
        total = prompt + completion
    except ArithmeticError:
        return None
    return total if total > 0 else None


def is_free_openrouter_model(model_id: str, pricing: Mapping[str, Any] | None = None) -> bool:
    """True when ``pricing`` proves exact zero cost, or (without pricing) ``:free`` suffix."""
    raw: object = pricing
    if raw is not None:
        if not isinstance(raw, Mapping):
            return False
        if raw:
            zero = _is_exact_zero_price
            extra = (v for k, v in raw.items() if k not in {"prompt", "completion"})
            return (
                zero(raw.get("prompt"))
                and zero(raw.get("completion"))
                and all(v is None or zero(v) for v in extra)
            )
    return isinstance(model_id, str) and model_id.endswith(":free")


def parse_openrouter_decision_models(
    raw_body: bytes,
    *,
    max_models: int = 16,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Parse ``GET /api/v1/models?endpoints=/api/v1/decisions`` into ``(free, paid)`` tuples."""
    if max_models <= 0:
        return ((), ())
    payload = _parse_json_dict(raw_body, max_bytes=MAX_OPENROUTER_CATALOG_BYTES)
    if payload is None:
        return ((), ())
    data = payload.get("data")
    if not isinstance(data, list):
        return ((), ())

    seen: set[str] = set()
    free: list[str] = []
    paid: list[tuple[Decimal | None, int, str]] = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            continue
        mid = valid_model_name(item.get("id"))
        if (
            mid is None
            or "/" not in mid
            or any(not seg for seg in mid.split(":", 1)[0].split("/"))
            or mid in seen
        ):
            continue
        seen.add(mid)
        pricing = item.get("pricing") if "pricing" in item else None
        if is_free_openrouter_model(mid, pricing):
            free.append(mid)
        else:
            paid.append((_paid_model_cost(pricing), idx, mid))

    zero = Decimal(0)
    paid.sort(key=lambda e: (e[0] is None, zero if e[0] is None else e[0], e[1]))
    free_capped = tuple(free[:max_models])
    paid_budget = max(0, max_models - len(free_capped))
    paid_capped = tuple(mid for _, _, mid in paid[:paid_budget])
    return (free_capped, paid_capped)


def parse_openrouter_key_free_daily_requests(raw_body: bytes) -> int | None:
    """Parse ``data.free_model_daily_requests`` from ``GET /api/v1/key`` as a non-negative int."""
    payload = _parse_json_dict(raw_body, max_bytes=MAX_RESPONSE_BYTES)
    if payload is None:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    val = data.get("free_model_daily_requests")
    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
        return val
    return None


def parse_openrouter_key_has_credits(raw_body: bytes) -> bool | None:
    """Parse ``GET /api/v1/key`` and return whether the key has usable paid credits."""
    payload = _parse_json_dict(raw_body, max_bytes=MAX_RESPONSE_BYTES)
    if payload is None:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    is_free_tier = data.get("is_free_tier")
    if is_free_tier is True:
        return False
    raw_limit_remaining = data.get("limit_remaining")
    if raw_limit_remaining is not None:
        limit_remaining = _finite_number(raw_limit_remaining, allow_str=False)
        if limit_remaining is None:
            return None
        if limit_remaining <= 0.0:
            return False
    if is_free_tier is False:
        return True
    return None


def parse_openrouter_credits_has_balance(raw_body: bytes) -> bool | None:
    """Parse ``GET /api/v1/credits`` and return whether ``total_credits - total_usage > 0``."""
    payload = _parse_json_dict(raw_body, max_bytes=MAX_RESPONSE_BYTES)
    if payload is None:
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    total_credits = _finite_number(data.get("total_credits"), allow_str=False)
    total_usage = _finite_number(data.get("total_usage"), allow_str=False)
    if total_credits is None or total_usage is None:
        return None
    balance = total_credits - total_usage
    if not math.isfinite(balance):
        return None
    return balance > 0.0


def _get_openrouter_json(
    transport: Transport,
    url: str,
    *,
    headers: Mapping[str, str],
    deadline_seconds: float,
    max_response_bytes: int,
) -> tuple[int, bytes] | None:
    if (
        isinstance(deadline_seconds, bool)
        or not isinstance(deadline_seconds, (int, float))
        or not math.isfinite(deadline_seconds)
        or deadline_seconds <= 0.0
    ):
        return None
    req = TransportRequest(
        url=url,
        method="GET",
        headers=dict(headers),
        body=b"",
        allowed_hosts=OPENROUTER_ALLOWED_HOSTS,
        deadline_seconds=float(deadline_seconds),
        max_response_bytes=max_response_bytes,
        allow_redirects=False,
    )
    try:
        resp = transport.send(req)
    except (TransportError, TimeoutError, OSError, ValueError):
        return None
    if len(resp.body) > max_response_bytes:
        return None
    return int(resp.status), resp.body


class OpenRouterDiscoveryCache:
    """Thread-safe TTL cache for OpenRouter Decisions API models, credits, and 402 latch."""

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        catalog_ttl_seconds: float = DEFAULT_OPENROUTER_CATALOG_TTL_SECONDS,
        credits_ttl_seconds: float = DEFAULT_OPENROUTER_CREDITS_TTL_SECONDS,
    ) -> None:
        self._lock = threading.Lock()
        self._clock: Clock = clock or SystemClock()
        self._catalog_ttl_seconds = float(catalog_ttl_seconds)
        self._credits_ttl_seconds = float(credits_ttl_seconds)
        self._catalog: tuple[tuple[str, ...], tuple[str, ...], float] | None = None
        # Keyed by (tenant, credential_fp) -> (has_credits, expires_monotonic)
        self._credits_cache: dict[tuple[str, str], tuple[bool | None, float]] = {}
        # Keyed by (tenant, credential_fp)
        self._payment_required: set[tuple[str, str]] = set()
        # Keyed by (tenant, credential_fp) -> expires_monotonic
        self._free_pool_exhausted_until: dict[tuple[str, str], float] = {}

    def clear(self) -> None:
        """Clear cached catalog, credit probes, 402 latches, and free-pool rate-limit latches."""
        with self._lock:
            self._catalog = None
            self._credits_cache.clear()
            self._payment_required.clear()
            self._free_pool_exhausted_until.clear()

    def peek_decision_models(self) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        """Return warm unexpired ``(free_models, paid_models)`` without network I/O."""
        now = self._clock.monotonic()
        with self._lock:
            cached = self._catalog
            if cached is None:
                return None
            free_models, paid_models, expires_at = cached
            if expires_at > now:
                return (free_models, paid_models)
            self._catalog = None
            return None

    def get_decision_models(
        self,
        transport: Transport,
        *,
        deadline_seconds: float,
    ) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
        """Fetch and cache public Decisions API models with no ``Authorization`` header."""
        warm = self.peek_decision_models()
        if warm is not None:
            return warm
        if (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds)
            or deadline_seconds <= 0.0
        ):
            return None
        timeout = min(3.0, float(deadline_seconds))
        fetched = _get_openrouter_json(
            transport,
            OPENROUTER_MODELS_URL,
            headers={"Accept": "application/json"},
            deadline_seconds=timeout,
            max_response_bytes=MAX_OPENROUTER_CATALOG_BYTES,
        )
        if fetched is None:
            return None
        status, body = fetched
        if status < 200 or status >= 300:
            return None
        parsed = parse_openrouter_decision_models(body)
        if not parsed[0] and not parsed[1]:
            return None
        with self._lock:
            self._catalog = (
                parsed[0],
                parsed[1],
                self._clock.monotonic() + self._catalog_ttl_seconds,
            )
        return parsed

    def mark_payment_required(self, tenant: str, credential_fp: str) -> None:
        """Latch HTTP 402 Payment Required for ``(tenant, credential_fp)``."""
        key = (tenant or "default", credential_fp)
        with self._lock:
            self._payment_required.add(key)

    def is_payment_required(self, tenant: str, credential_fp: str) -> bool:
        """True when ``(tenant, credential_fp)`` has hit HTTP 402 in this session."""
        key = (tenant or "default", credential_fp)
        with self._lock:
            return key in self._payment_required

    def mark_free_pool_exhausted(
        self,
        tenant: str,
        credential_fp: str,
        *,
        ttl_seconds: float,
    ) -> None:
        """Latch account-wide free-pool exhaustion for ``(tenant, credential_fp)``."""
        if (
            isinstance(ttl_seconds, bool)
            or not isinstance(ttl_seconds, (int, float))
            or not math.isfinite(ttl_seconds)
            or ttl_seconds <= 0.0
        ):
            return
        key = (tenant or "default", credential_fp)
        with self._lock:
            self._free_pool_exhausted_until[key] = self._clock.monotonic() + float(ttl_seconds)

    def is_free_pool_exhausted(self, tenant: str, credential_fp: str) -> bool:
        """True while ``(tenant, credential_fp)`` has an unexpired free-pool exhaustion latch."""
        key = (tenant or "default", credential_fp)
        now = self._clock.monotonic()
        with self._lock:
            expires_at = self._free_pool_exhausted_until.get(key)
            if expires_at is None:
                return False
            if expires_at > now:
                return True
            self._free_pool_exhausted_until.pop(key, None)
            return False

    def _store_credits(self, key: tuple[str, str], value: bool | None) -> bool | None:
        with self._lock:
            self._credits_cache[key] = (
                value,
                self._clock.monotonic() + self._credits_ttl_seconds,
            )
        return value

    def has_usable_credits(
        self,
        transport: Transport,
        *,
        tenant: str,
        credential_fp: str,
        api_key: str,
        deadline_seconds: float,
    ) -> bool | None:
        """Probe ``GET /api/v1/key`` (and optionally ``GET /api/v1/credits``) with caching."""
        key = (tenant or "default", credential_fp)
        now = self._clock.monotonic()
        with self._lock:
            if key in self._payment_required:
                return False
            cached = self._credits_cache.get(key)
            if cached is not None:
                cached_val, expires_at = cached
                if expires_at > now:
                    return cached_val
                self._credits_cache.pop(key, None)

        if (
            isinstance(deadline_seconds, bool)
            or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds)
            or deadline_seconds <= 0.0
        ):
            return None

        probe_deadline_at = now + min(3.0, float(deadline_seconds))
        auth_headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }

        key_has_credits: bool | None = None
        rem_key = probe_deadline_at - self._clock.monotonic()
        if rem_key > 0.0:
            key_fetched = _get_openrouter_json(
                transport,
                OPENROUTER_KEY_URL,
                headers=auth_headers,
                deadline_seconds=rem_key,
                max_response_bytes=MAX_RESPONSE_BYTES,
            )
            if key_fetched is not None:
                k_status, k_body = key_fetched
                if 200 <= k_status < 300:
                    key_has_credits = parse_openrouter_key_has_credits(k_body)
        if key_has_credits is False:
            return self._store_credits(key, False)

        result: bool | None = key_has_credits
        rem_credits = probe_deadline_at - self._clock.monotonic()
        if rem_credits > 0.0:
            credits_fetched = _get_openrouter_json(
                transport,
                OPENROUTER_CREDITS_URL,
                headers=auth_headers,
                deadline_seconds=rem_credits,
                max_response_bytes=MAX_RESPONSE_BYTES,
            )
            if credits_fetched is not None:
                c_status, c_body = credits_fetched
                if 200 <= c_status < 300:
                    credits_has_balance = parse_openrouter_credits_has_balance(c_body)
                    if credits_has_balance is False:
                        return self._store_credits(key, False)
                    if credits_has_balance is True:
                        result = True

        return self._store_credits(key, result)


__all__ = [
    "OpenRouterDiscoveryCache",
    "is_free_openrouter_model",
    "parse_openrouter_credits_has_balance",
    "parse_openrouter_decision_models",
    "parse_openrouter_key_free_daily_requests",
    "parse_openrouter_key_has_credits",
]
