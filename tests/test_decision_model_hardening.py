"""Regression tests for decision_model cache, ADC/OAuth, JSON, fingerprint, and scrubber hardening."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from decision_model import cache as dm_cache_mod
from decision_model.cache import HardenedFileCacheStore
from decision_model.providers import (
    GoogleOAuthTokenCache,
    post_decision_json,
    read_adc_authorized_user_file,
)
from decision_model.runtime import DecisionRuntime
from decision_model.scrubber import DefaultTextScrubber
from decision_model.types import (
    AdcAuthorizedUser,
    CheckSpec,
    DecisionQuestion,
    TransportRequest,
    TransportResponse,
    _body_signals_authentication_error,
    salted_credential_fingerprint,
)


def _big_int_json(key: str = "x") -> bytes:
    """JSON containing a 5,000-digit integer exceeding Python's str-to-int limit."""
    return f'{{"{key}": {"9" * 5000}}}'.encode("ascii")


def _deep_json(depth: int = 1200) -> bytes:
    """Deeply nested JSON that triggers RecursionError in json.loads."""
    return (b"[" * depth) + b"0" + (b"]" * depth)


class _StubTransport:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    def send(self, request: TransportRequest) -> TransportResponse:
        return self._handler(request)


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self._now = start

    def monotonic(self) -> float:
        return self._now

    def wall_time(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += max(0.0, seconds)


class _MutableCredentialBroker:
    def __init__(
        self,
        *,
        provider: str = "openrouter",
        api_key: str | None = None,
        gcp_project_id: str | None = None,
        adc: AdcAuthorizedUser | None = None,
        tenant: str = "t1",
        salt: bytes = b"0123456789abcdef0123456789abcdef",
    ) -> None:
        self._provider = provider
        self._api_key = api_key
        self._gcp_project_id = gcp_project_id
        self._adc = adc
        self._tenant = tenant
        self._salt = salt

    def rotate_api_key(self, new_key: str) -> None:
        self._api_key = new_key

    def rotate_adc(self, new_adc: AdcAuthorizedUser) -> None:
        self._adc = new_adc

    def provider_preference(self) -> str:
        return self._provider

    def model_override(self) -> str | None:
        return None

    def raw_model_override(self) -> str | None:
        return None

    def api_key(self, provider: str) -> str | None:
        if provider == self._provider:
            return self._api_key
        if provider == "google_ai_studio" and self._provider == "gemini":
            return self._api_key
        return None

    def gcp_project_id(self) -> str | None:
        return self._gcp_project_id

    def adc_state(self) -> AdcAuthorizedUser | None:
        return self._adc

    def tenant_id(self) -> str:
        return self._tenant

    def credential_fingerprint(self, provider: str, *, tenant: str = "default") -> str:
        eff_tenant = tenant or self._tenant
        if provider == "google_cloud":
            adc = self._adc
            parts: list[object] = [
                self._gcp_project_id or "",
                adc.source_id if adc is not None else "",
                adc.mtime_ns if adc is not None else None,
                [adc.client_id, adc.client_secret, adc.refresh_token] if adc is not None else None,
            ]
        else:
            parts = [self.api_key(provider) or ""]
        return salted_credential_fingerprint(provider, parts, salt=self._salt, tenant=eff_tenant)


def test_cache_read_fails_closed_when_dir_fd_open_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")):
        pytest.skip("requires POSIX O_DIRECTORY and O_NOFOLLOW")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(root_dir=cache_dir)
    store.cache_path.write_text(json.dumps({"schema_version": 2, "tenants": {}}), encoding="utf-8")

    monkeypatch.setattr(dm_cache_mod, "_open_dir_fd_nofollow", lambda _d: None)
    real_open = os.open

    def fail_if_path_opened(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if "dir_fd" not in kwargs or kwargs["dir_fd"] is None:
            raise AssertionError(f"Unexpected path-based os.open fallback for {path!r}")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", fail_if_path_opened)
    assert store._read_doc_unlocked() is None


def test_cache_atomic_write_does_not_chmod_final_path_after_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(root_dir=cache_dir)
    chmod_calls: list[Any] = []

    def tracking_chmod(path: Any, mode: int, *args: Any, **kwargs: Any) -> None:
        chmod_calls.append((Path(path), mode))

    monkeypatch.setattr(os, "chmod", tracking_chmod)
    store._atomic_write_unlocked(json.dumps({"schema_version": 2, "tenants": {}}))
    assert chmod_calls == []
    if os.name == "posix":
        assert stat.S_IMODE(store.cache_path.lstat().st_mode) == 0o600


def test_cache_read_uses_nonblock_and_dir_fd_lstat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(root_dir=cache_dir)
    doc = {"schema_version": 2, "tenants": {}}
    store.cache_path.write_text(json.dumps(doc), encoding="utf-8")

    nonblock_flag = getattr(os, "O_NONBLOCK", 0)
    seen_open_flags: list[tuple[int, bool]] = []
    seen_dir_fd_lstat: list[Any] = []
    real_open = os.open
    real_lstat = os.lstat

    def tracking_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if path in {store._filename, store.cache_path}:
            seen_open_flags.append((flags, kwargs.get("dir_fd") is not None))
        return real_open(path, flags, *args, **kwargs)

    def tracking_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if kwargs.get("dir_fd") is not None and path == store._filename:
            seen_dir_fd_lstat.append(kwargs["dir_fd"])
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", tracking_open)
    monkeypatch.setattr(os, "lstat", tracking_lstat)

    assert store._read_doc_unlocked() == doc
    if hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW"):
        assert seen_dir_fd_lstat, "Expected os.lstat(..., dir_fd=dir_fd) before dir_fd open"
        assert seen_open_flags
        for flags, used_dir_fd in seen_open_flags:
            assert used_dir_fd is True
            assert (flags & nonblock_flag) == nonblock_flag

        # Non-regular file on dir_fd lstat must be rejected before open.
        seen_open_flags.clear()

        def fake_fifo_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
            if kwargs.get("dir_fd") is not None and path == store._filename:
                return os.stat_result((stat.S_IFIFO | 0o600, 1, 1, 1, 0, 0, 0, 0, 0, 0))
            return real_lstat(path, *args, **kwargs)

        monkeypatch.setattr(os, "lstat", fake_fifo_lstat)
        assert store._read_doc_unlocked() is None
        assert seen_open_flags == []

    # Fallback non-dir_fd branch also passes O_NONBLOCK.
    seen_open_flags.clear()
    monkeypatch.setattr(os, "lstat", real_lstat)
    monkeypatch.delattr(os, "O_DIRECTORY", raising=False)
    assert store._read_doc_unlocked() == doc
    assert seen_open_flags
    for flags, used_dir_fd in seen_open_flags:
        assert used_dir_fd is False
        assert (flags & nonblock_flag) == nonblock_flag


def test_cross_process_lock_without_nofollow_checks_samestat_and_excl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock_path = tmp_path / ".decision-model-cache.lock"
    real_open = os.open
    open_calls: list[int] = []

    def tracking_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == lock_path:
            open_calls.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    monkeypatch.setattr(os, "open", tracking_open)

    # First creation uses O_CREAT | O_EXCL when O_NOFOLLOW is unavailable.
    with dm_cache_mod._cross_process_lock(lock_path):
        pass
    assert open_calls
    assert (open_calls[0] & os.O_CREAT) == os.O_CREAT
    assert (open_calls[0] & os.O_EXCL) == os.O_EXCL

    # Existing file with samestat mismatch fails BEFORE harden/lock.
    harden_called = False
    lock_called = False

    def fail_harden(_fd: int) -> None:
        nonlocal harden_called
        harden_called = True

    def fail_lock(_fd: int) -> None:
        nonlocal lock_called
        lock_called = True

    monkeypatch.setattr(dm_cache_mod, "_win32_harden_private_fd", fail_harden)
    monkeypatch.setattr(dm_cache_mod, "_win32_lock_ex", fail_lock)
    monkeypatch.setattr(dm_cache_mod, "_fcntl", None)
    monkeypatch.setattr(dm_cache_mod.os.path, "samestat", lambda _a, _b: False)

    with pytest.raises(OSError), dm_cache_mod._cross_process_lock(lock_path):
        pass
    assert harden_called is False
    assert lock_called is False


@pytest.mark.parametrize("payload", [_big_int_json("schema_version"), _deep_json()])
def test_cache_and_providers_and_types_handle_extreme_json(tmp_path: Path, payload: bytes) -> None:
    # 1. cache.py _read_doc_unlocked
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(mode=0o700, exist_ok=True)
    store = HardenedFileCacheStore(root_dir=cache_dir)
    store.cache_path.write_bytes(payload)
    assert store._read_doc_unlocked() is None

    # 2. providers.py read_adc_authorized_user_file
    adc_path = tmp_path / "adc.json"
    adc_path.write_bytes(payload)
    assert read_adc_authorized_user_file(adc_path) is None

    # 3. providers.py GoogleOAuthTokenCache.get_access_token
    adc = AdcAuthorizedUser(
        client_id="cid",
        client_secret="csec",  # noqa: S106 - fake test credential
        refresh_token="rtok",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=1,
    )
    token_cache = GoogleOAuthTokenCache(clock=_FakeClock())
    oauth_transport = _StubTransport(
        lambda _req: TransportResponse(status=200, headers={}, body=payload)
    )
    assert (
        token_cache.get_access_token(
            adc=adc, project="demo-proj-1", tenant="t1", transport=oauth_transport
        )
        is None
    )

    # 4. providers.py post_decision_json
    parsed, status, outcome = post_decision_json(
        oauth_transport,
        "https://api.typesafe.ai/v1/systemone",
        headers={"Content-Type": "application/json"},
        body=b"{}",
        allowed_hosts=frozenset({"api.typesafe.ai"}),
        deadline_seconds=5.0,
    )
    assert parsed is None
    assert status == 200
    assert outcome.kind == "invalid_response"

    # 5. types.py _body_signals_authentication_error
    assert _body_signals_authentication_error(payload) is False


def test_json_loads_recursion_error_handled_across_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def raise_recursion(_s: Any, *_a: Any, **_kw: Any) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(json, "loads", raise_recursion)

    cache_dir = tmp_path / "rcache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(root_dir=cache_dir)
    store.cache_path.write_bytes(b"{}")
    assert store._read_doc_unlocked() is None

    adc_path = tmp_path / "radc.json"
    adc_path.write_bytes(b"{}")
    assert read_adc_authorized_user_file(adc_path) is None

    adc = AdcAuthorizedUser(
        client_id="cid",
        client_secret="csec",  # noqa: S106 - fake test credential
        refresh_token="rtok",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=1,
    )
    token_cache = GoogleOAuthTokenCache(clock=_FakeClock())
    transport = _StubTransport(lambda _req: TransportResponse(status=200, headers={}, body=b"{}"))
    assert (
        token_cache.get_access_token(
            adc=adc, project="demo-proj-1", tenant="t1", transport=transport
        )
        is None
    )
    parsed, status, outcome = post_decision_json(
        transport,
        "https://api.typesafe.ai/v1/systemone",
        headers={"Content-Type": "application/json"},
        body=b"{}",
        allowed_hosts=frozenset({"api.typesafe.ai"}),
        deadline_seconds=5.0,
    )
    assert parsed is None and status == 200 and outcome.kind == "invalid_response"
    assert _body_signals_authentication_error(b"{}") is False


def test_read_adc_flags_and_samestat_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adc_path = tmp_path / "adc.json"
    adc_path.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid",
                "client_secret": "csec",
                "refresh_token": "rtok",
            }
        ),
        encoding="utf-8",
    )
    seen_flags: list[int] = []
    real_open = os.open

    def tracking_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(path) == adc_path:
            seen_flags.append(flags)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", tracking_open)
    adc = read_adc_authorized_user_file(adc_path)
    assert adc is not None
    assert seen_flags
    expected = getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    assert (seen_flags[0] & expected) == expected

    # samestat mismatch must reject the read.
    monkeypatch.setattr(os.path, "samestat", lambda _a, _b: False)
    assert read_adc_authorized_user_file(adc_path) is None


def test_oauth_token_cache_key_binds_adc_credential_material() -> None:
    clock = _FakeClock()
    cache = GoogleOAuthTokenCache(clock=clock)
    issued: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        tok = f"ya29.tok-{len(issued) + 1}"
        issued.append(tok)
        assert req.body
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"access_token": tok, "expires_in": 3600}).encode("utf-8"),
        )

    transport = _StubTransport(handler)
    adc1 = AdcAuthorizedUser(
        client_id="cid-1",
        client_secret="csec-1",  # noqa: S106 - fake test credential
        refresh_token="rtok-1",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=42,
    )
    # Same source_id and mtime_ns, different credential material.
    adc2 = AdcAuthorizedUser(
        client_id="cid-1",
        client_secret="csec-1",  # noqa: S106 - fake test credential
        refresh_token="rtok-2",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=42,
    )

    r1 = cache.get_access_token(adc=adc1, project="demo-proj-1", tenant="t1", transport=transport)
    r2 = cache.get_access_token(adc=adc2, project="demo-proj-1", tenant="t1", transport=transport)
    assert r1 is not None and r2 is not None
    assert r1[0] == "ya29.tok-1" and r1[2] is False
    assert r2[0] == "ya29.tok-2" and r2[2] is False
    assert r1[1] != r2[1]
    assert cache._get_refresh_lock(r1[1]) is not cache._get_refresh_lock(r2[1])


def test_runtime_snapshots_credential_fp_before_call_on_rotation() -> None:
    q = [DecisionQuestion("q1", "noul", "Supported?")]
    broker = _MutableCredentialBroker(provider="typesafe", api_key="ts-key-old")

    def rotate_and_401(_req: TransportRequest) -> TransportResponse:
        # Simulate concurrent credential rotation while HTTP call is in flight.
        broker.rotate_api_key("ts-key-new")
        return TransportResponse(status=401, headers={}, body=b'{"error":"unauthorized"}')

    clock = _FakeClock()
    rt = DecisionRuntime(credentials=broker, transport=_StubTransport(rotate_and_401), clock=clock)
    assert (
        rt.call_provider_with_model(
            "typesafe",
            input_text="passage",
            questions=q,
            model_override=None,
            deadline_at=clock.monotonic() + 10.0,
        )
        is None
    )

    broker_old_fp = salted_credential_fingerprint(
        "typesafe", ["ts-key-old"], salt=broker._salt, tenant="t1"
    )
    broker_new_fp = salted_credential_fingerprint(
        "typesafe", ["ts-key-new"], salt=broker._salt, tenant="t1"
    )
    assert rt._auth_failed_exclusions[("t1", "typesafe")] == broker_old_fp
    assert rt._auth_failed_exclusions[("t1", "typesafe")] != broker_new_fp
    assert rt._last_provider_outcomes[("t1", "typesafe")] == ("auth_failed", broker_old_fp)

    # The NEW rotated key must NOT be excluded or tainted by the old key's 401.
    assert rt.is_session_auth_excluded("typesafe", tenant="t1") is False
    assert rt.last_outcomes(tenant="t1") == {}

    # Explicit credential_fp parameter works on mark_session_auth_failed & record_provider_outcome.
    rt.clear_state()
    broker.rotate_api_key("ts-key-old")
    old_fp = broker.credential_fingerprint("typesafe", tenant="t1")
    broker.rotate_api_key("ts-key-new")
    rt.mark_session_auth_failed("typesafe", tenant="t1", credential_fp=old_fp)
    assert rt._auth_failed_exclusions[("t1", "typesafe")] == old_fp
    assert rt.is_session_auth_excluded("typesafe", tenant="t1") is False

    rt.clear_state()
    rt.record_provider_outcome("typesafe", "rate_limited", tenant="t1", credential_fp=old_fp)
    assert rt._last_provider_outcomes[("t1", "typesafe")] == ("rate_limited", old_fp)
    assert rt.last_outcomes(tenant="t1") == {}
    rt.record_provider_outcome("typesafe", "rate_limited", tenant="t1", credential_fp=old_fp)
    broker.rotate_api_key("ts-key-old")
    assert rt.last_outcomes(tenant="t1") == {"typesafe": "rate_limited"}


def test_runtime_google_cloud_oauth_failure_uses_pre_call_fp() -> None:
    q = [DecisionQuestion("q1", "noul", "Supported?")]
    adc_old = AdcAuthorizedUser(
        client_id="cid",
        client_secret="csec",  # noqa: S106 - fake test credential
        refresh_token="rtok-old",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=1,
    )
    adc_new = AdcAuthorizedUser(
        client_id="cid",
        client_secret="csec",  # noqa: S106 - fake test credential
        refresh_token="rtok-new",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=2,
    )
    broker = _MutableCredentialBroker(
        provider="google_cloud",
        gcp_project_id="demo-proj-1",
        adc=adc_old,
    )

    def rotate_and_fail_oauth(_req: TransportRequest) -> TransportResponse:
        broker.rotate_adc(adc_new)
        return TransportResponse(status=401, headers={}, body=b'{"error":"invalid_grant"}')

    clock = _FakeClock()
    rt = DecisionRuntime(
        credentials=broker, transport=_StubTransport(rotate_and_fail_oauth), clock=clock
    )
    assert (
        rt.call_provider_with_model(
            "google_cloud",
            input_text="passage",
            questions=q,
            model_override=None,
            deadline_at=clock.monotonic() + 10.0,
        )
        is None
    )
    old_adc_fp = salted_credential_fingerprint(
        "google_cloud",
        ["demo-proj-1", "adc.json", 1, ["cid", "csec", "rtok-old"]],
        salt=broker._salt,
        tenant="t1",
    )
    assert rt._auth_failed_exclusions[("t1", "google_cloud")] == old_adc_fp
    assert rt.is_session_auth_excluded("google_cloud", tenant="t1") is False


def test_runtime_evaluate_check_caches_under_pre_call_fp_on_rotation() -> None:
    from decision_model.cache import InMemoryCacheStore

    spec = CheckSpec(spec_id="chk1", mode="noul", instructions="Is it supported?")
    broker = _MutableCredentialBroker(provider="typesafe", api_key="ts-key-old")
    cache = InMemoryCacheStore()
    calls = 0

    def handler(_req: TransportRequest) -> TransportResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            broker.rotate_api_key("ts-key-new")
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"answers": {"chk1": 0.9}}).encode("utf-8"),
        )

    rt = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(handler),
        cache=cache,
    )
    res1 = rt.evaluate_check(spec, "passage")
    assert res1 is not None and res1.from_cache is False and calls == 1

    # Key is now ts-key-new; must NOT hit the cache entry produced under ts-key-old!
    res2 = rt.evaluate_check(spec, "passage")
    assert res2 is not None and res2.from_cache is False and calls == 2

    # Switching back to ts-key-old MUST hit the entry stored under ts-key-old.
    broker.rotate_api_key("ts-key-old")
    res3 = rt.evaluate_check(spec, "passage")
    assert res3 is not None and res3.from_cache is True and calls == 2


def test_evaluate_decisions_with_meta_forwards_credential_fp_out() -> None:
    broker = _MutableCredentialBroker(provider="typesafe", api_key="ts-key-old")
    expected_fp = broker.credential_fingerprint("typesafe", tenant="t1")

    def rotate_and_ok(_req: TransportRequest) -> TransportResponse:
        broker.rotate_api_key("ts-key-new")
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"answers": {"q1": 0.85}}).encode("utf-8"),
        )

    clock = _FakeClock()
    rt = DecisionRuntime(credentials=broker, transport=_StubTransport(rotate_and_ok), clock=clock)
    fp_holder: list[str] = []
    res = rt.evaluate_decisions_with_meta(
        "passage",
        [DecisionQuestion("q1", "noul", "Supported?")],
        credential_fp_out=fp_holder,
    )
    assert res is not None
    assert fp_holder == [expected_fp]
    assert fp_holder[0] != broker.credential_fingerprint("typesafe", tenant="t1")


def test_scrubber_quoted_headers_redacted_prefix_bypass_and_at_passwords() -> None:
    scrubber = DefaultTextScrubber()

    cases = [
        # Quoted Authorization and x-api-key headers
        ('Authorization: "Bearer quoted-auth-secret"', "quoted-auth-secret"),
        ("Authorization: 'Basic cXVvdGVkLXNlY3JldA=='", "cXVvdGVkLXNlY3JldA=="),
        (r"Authorization: \"Bearer escaped-auth-secret\"", "escaped-auth-secret"),
        ('x-api-key: "quoted-x-secret"', "quoted-x-secret"),
        ("x-goog-api-key: 'quoted-goog-secret'", "quoted-goog-secret"),
        (r"x-api-key: \"escaped-x-secret\"", "escaped-x-secret"),
        # [redacted] prefix bypasses
        ("Authorization: [redacted]trailing-auth-secret", "trailing-auth-secret"),
        ("Authorization: [redacted] spaced-auth-secret", "spaced-auth-secret"),
        ('Authorization: [redacted]"secret', "secret"),
        ('Authorization: "Bearer quoted-secret" extra', "quoted-secret"),
        ("x-api-key: [redacted]trailing-x-secret", "trailing-x-secret"),
        ("Bearer [redacted]trailing-bearer-secret", "trailing-bearer-secret"),
        ("Cookie: [redacted]trailing-cookie-secret", "trailing-cookie-secret"),
        ("Cookie: [redacted]; session=real-sid", "real-sid"),
        ('{"api_key": "[redacted]trailing-json-secret"}', "trailing-json-secret"),
        ("GEMINI_API_KEY=[redacted]trailing-env-secret", "trailing-env-secret"),
        ("https://api.example.com?api_key=[redacted]trailing-q-secret", "trailing-q-secret"),
        # @ inside URL password
        ("https://user:p@ss@example.org/path", "p@ss"),
        ("https://user:a@b@c@example.org/x", "a@b@c"),
        ("https://[redacted]secret@example.org/x", "secret"),
        ("https://[redacted]@realpass@example.org/x", "realpass"),
    ]
    for raw, secret in cases:
        cleaned = scrubber.scrub(raw)
        assert secret not in cleaned, f"Secret {secret!r} leaked in {cleaned!r} (from {raw!r})"
        assert "[redacted]" in cleaned

    # Idempotence on already-redacted values
    already_clean = [
        "Authorization: [redacted]",
        '{"err": "Authorization: [redacted]"}',
        '{"err": "Authorization: [redacted]", "ok": true}',
        "x-api-key: [redacted]",
        "Bearer [redacted]",
        "Cookie: [redacted]",
        '{"api_key": "[redacted]"}',
        "GEMINI_API_KEY=[redacted]",
        "https://api.example.com?api_key=[redacted]&page=1",
        "https://[redacted]@example.org/path",
    ]
    for sample in already_clean:
        assert scrubber.scrub(sample) == sample

    # Double-scrub idempotence for quoted Authorization with trailing text and outer JSON quotes.
    assert scrubber.scrub('Authorization: "Bearer quoted-secret" extra') == (
        "Authorization: [redacted]"
    )
    assert scrubber.scrub('{"err": "Authorization: \\"Bearer s\\""}') == (
        '{"err": "Authorization: [redacted]"}'
    )

    # Query string containing an email is NOT mistaken for a credential URL host.
    assert scrubber.scrub("https://example.org?note=ok") == "https://example.org?note=ok"
    query_email = scrubber.scrub("https://example.org?email=alice@example.com")
    assert query_email == "https://example.org?email=[redacted]"
