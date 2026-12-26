"""Google Cloud ADC file reading and OAuth access-token cache."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import threading
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from decision_model.types import (
    DEFAULT_DEADLINE_SECONDS,
    MAX_ADC_FILE_BYTES,
    OAUTH_ALLOWED_HOSTS,
    OAUTH_TOKEN_URL,
    AdcAuthorizedUser,
    Clock,
    SystemClock,
    Transport,
    TransportError,
    TransportRequest,
    valid_header_secret,
)


class OAuthCacheKey(NamedTuple):
    tenant: str
    source_id: str
    mtime_ns: int
    project: str
    cred_sha256: str


class _CachedAccessToken(NamedTuple):
    token: str
    expires_mono: float


def finite_float(
    value: object, *, lo: float | None = None, hi: float | None = None
) -> float | None:
    """Return ``float(value)`` when finite and inside ``[lo, hi]``, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        num = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    if lo is not None and num < lo:
        return None
    if hi is not None and num > hi:
        return None
    return num


def _adc_credential_digest(adc: AdcAuthorizedUser) -> str:
    encoded = json.dumps(
        [adc.client_id, adc.client_secret, adc.refresh_token],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def read_adc_authorized_user_file(
    adc_path: Path,
    *,
    max_bytes: int = MAX_ADC_FILE_BYTES,
) -> AdcAuthorizedUser | None:
    """Read and validate local gcloud ``authorized_user`` ADC JSON without following symlinks."""
    try:
        st = adc_path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > max_bytes:
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(adc_path, flags)
    except OSError:
        return None
    try:
        fstat = os.fstat(fd)
        if (
            not stat.S_ISREG(fstat.st_mode)
            or not os.path.samestat(st, fstat)
            or fstat.st_size <= 0
            or fstat.st_size > max_bytes
        ):
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("type") != "authorized_user":
        return None
    client_id = payload.get("client_id")
    client_secret = payload.get("client_secret")
    refresh_token = payload.get("refresh_token")
    if not (
        isinstance(client_id, str)
        and client_id.strip()
        and isinstance(client_secret, str)
        and client_secret.strip()
        and isinstance(refresh_token, str)
        and refresh_token.strip()
    ):
        return None
    return AdcAuthorizedUser(
        client_id=client_id.strip(),
        client_secret=client_secret.strip(),
        refresh_token=refresh_token.strip(),
        source_id=str(adc_path),
        mtime_ns=fstat.st_mtime_ns,
    )


class GoogleOAuthTokenCache:
    """Thread-safe Google Cloud OAuth access-token cache routed strictly through ``Transport``."""

    def __init__(self, *, clock: Clock | None = None) -> None:
        self._lock = threading.Lock()
        self._clock: Clock = clock or SystemClock()
        self._cache: dict[OAuthCacheKey, _CachedAccessToken] = {}
        self._refresh_locks: dict[OAuthCacheKey, threading.Lock] = {}

    def _get_refresh_lock(self, cache_key: OAuthCacheKey) -> threading.Lock:
        with self._lock:
            lock = self._refresh_locks.get(cache_key)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[cache_key] = lock
            return lock

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()

    def invalidate(
        self,
        cache_key: OAuthCacheKey,
        *,
        token: str | None = None,
    ) -> None:
        with self._lock:
            if token is None:
                self._cache.pop(cache_key, None)
                return
            cached = self._cache.get(cache_key)
            if cached is not None and cached.token == token:
                self._cache.pop(cache_key, None)

    def get_access_token(
        self,
        *,
        adc: AdcAuthorizedUser,
        project: str,
        tenant: str,
        transport: Transport,
        force_refresh: bool = False,
        stale_token: str | None = None,
        deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
        on_auth_failed: Callable[[], None] | None = None,
    ) -> tuple[str, OAuthCacheKey, bool] | None:
        cache_key = OAuthCacheKey(
            tenant=tenant or "default",
            source_id=adc.source_id,
            mtime_ns=adc.mtime_ns,
            project=project,
            cred_sha256=_adc_credential_digest(adc),
        )
        now = self._clock.monotonic()

        if not force_refresh:
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached is not None and cached.expires_mono > now:
                    return cached.token, cache_key, True
                if cached is not None:
                    self._cache.pop(cache_key, None)

        if not (deadline_seconds > 0.0):
            return None

        finite_deadline = math.isfinite(deadline_seconds)
        deadline_at = now + deadline_seconds if finite_deadline else math.inf
        refresh_lock = self._get_refresh_lock(cache_key)
        if finite_deadline:
            wait_seconds = deadline_at - self._clock.monotonic()
            if not (wait_seconds > 0.0):
                return None
            wait_seconds = min(wait_seconds, threading.TIMEOUT_MAX)
            try:
                acquired = refresh_lock.acquire(timeout=wait_seconds)
            except (OverflowError, ValueError):
                return None
            if not acquired:
                return None
        else:
            refresh_lock.acquire()

        try:
            now_locked = self._clock.monotonic()
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached is not None and cached.expires_mono > now_locked:
                    if not force_refresh or (
                        stale_token is not None and cached.token != stale_token
                    ):
                        return cached.token, cache_key, True
                elif cached is not None:
                    self._cache.pop(cache_key, None)

            remaining = (deadline_at - now_locked) if finite_deadline else deadline_seconds
            if not (remaining > 0.0):
                return None

            form = urllib.parse.urlencode(
                {
                    "client_id": adc.client_id,
                    "client_secret": adc.client_secret,
                    "refresh_token": adc.refresh_token,
                    "grant_type": "refresh_token",
                }
            ).encode("utf-8")

            req = TransportRequest(
                url=OAUTH_TOKEN_URL,
                method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                body=form,
                allowed_hosts=OAUTH_ALLOWED_HOSTS,
                deadline_seconds=remaining,
                max_request_bytes=MAX_ADC_FILE_BYTES,
                max_response_bytes=MAX_ADC_FILE_BYTES,
                allow_redirects=False,
            )
            try:
                resp = transport.send(req)
            except TransportError as exc:
                if exc.status in {400, 401, 403} and on_auth_failed is not None:
                    on_auth_failed()
                return None
            except (OSError, ValueError, RuntimeError):
                return None

            status = int(resp.status)
            if status < 200 or status >= 300:
                if status in {400, 401, 403} and on_auth_failed is not None:
                    on_auth_failed()
                return None
            try:
                token_payload = json.loads(resp.body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
                return None
            if not isinstance(token_payload, dict):
                return None
            access_token = valid_header_secret(token_payload.get("access_token"))
            if access_token is None:
                return None
            raw_expires = token_payload.get("expires_in", 3600)
            if raw_expires is None:
                raw_expires = 3600
            ttl: float | None = None
            expires_num = finite_float(raw_expires)
            if expires_num is not None and expires_num > 60.0:
                ttl = min(expires_num, 7200.0) - 60.0

            with self._lock:
                if ttl is not None and ttl > 0.0:
                    self._cache[cache_key] = _CachedAccessToken(
                        token=access_token,
                        expires_mono=self._clock.monotonic() + ttl,
                    )
                else:
                    self._cache.pop(cache_key, None)
            return access_token, cache_key, False
        finally:
            refresh_lock.release()
