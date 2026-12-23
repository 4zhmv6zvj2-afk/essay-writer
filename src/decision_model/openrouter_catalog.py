"""Lazy OpenRouter Decisions API model discovery and credit gating (stdlib-only)."""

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
    if isinstance(value, str) and (not value or any(ch.isspace() for ch in value) or "_" in value):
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
    return prompt + completion


def is_free_openrouter_model(
    model_id: str,
    pricing: Mapping[str, Any] | None = None,
) -> bool:
    """True when ``pricing`` proves exact zero cost, or (without pricing) ``:free`` suffix.

    Explicit non-empty ``pricing`` always takes precedence over the ``:free`` suffix so a model
    carrying nonzero, negative (``-1`` dynamic router), subnormal (``1e-400``), or malformed
    pricing is never treated as free.
    """
    raw_pricing: object = pricing
    if raw_pricing is not None:
        if not isinstance(raw_pricing, Mapping):
            return False
        if raw_pricing:
            return (
                "prompt" in raw_pricing
                and "completion" in raw_pricing
                and all(v is None or _is_exact_zero_price(v) for v in raw_pricing.values())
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
    paid.sort(
        key=lambda entry: (entry[0] is None, entry[0] if entry[0] is not None else zero, entry[1])
    )
    free_capped = tuple(free[:max_models])
    paid_budget = max(0, max_models - len(free_capped))
    paid_capped = tuple(mid for _, _, mid in paid[:paid_budget])
    return (free_capped, paid_capped)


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

    def clear(self) -> None:
        """Clear cached catalog, cached credit probes, and session 402 latches."""
        with self._lock:
            self._catalog = None
            self._credits_cache.clear()
            self._payment_required.clear()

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
    "parse_openrouter_key_has_credits",
]
