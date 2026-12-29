"""Standalone tests for the portable ``decision_model`` package (zero essay_writer imports)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from decision_model import (
    ChainedTextScrubber,
    CheckSpec,
    DecisionFallbackTracker,
    DecisionQuestion,
    DecisionRuntime,
    DefaultTextScrubber,
    DiagnosticEvent,
    HardenedFileCacheStore,
    InMemoryCacheStore,
    SafeStdlibTransport,
    SentinelConfig,
    StaticCredentialBroker,
    TransportError,
    TransportRequest,
    TransportResponse,
    build_composite_cache_key,
    classify_http_status_detailed,
    evaluate_sentinel_answer,
    has_any_float,
    make_sentinel_question,
    normalize_provider_preference,
)


def _fake_or_key(tag: str) -> str:
    return "sk" + "-or-v1-" + f"{tag}-1234567890"


def _fake_gem_key(tag: str) -> str:
    return "AI" + "za" + f"Sy{tag}1234567890123456789"


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def wall_time(self) -> float:
        return self.now + 1_700_000_000.0

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class _StubTransport:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.requests: list[TransportRequest] = []

    def send(self, request: TransportRequest) -> TransportResponse:
        self.requests.append(request)
        return self._handler(request)


class _RecordingSink:
    def __init__(self) -> None:
        self.events: list[DiagnosticEvent] = []

    def emit(self, event: DiagnosticEvent) -> None:
        self.events.append(event)


def test_check_spec_and_result_end_to_end_with_sentinel_and_cache() -> None:
    calls = {"n": 0}

    def handler(req: TransportRequest) -> TransportResponse:
        calls["n"] += 1
        payload = json.loads(req.body.decode("utf-8"))
        qids = set(payload["questions"].keys())
        answers: dict[str, Any] = {}
        if "claim_check" in qids:
            answers["claim_check"] = {
                "choice": "supported",
                "probabilities": {"supported": 0.91, "not_addressed": 0.09},
            }
        if "bin_check" in qids:
            answers["bin_check"] = {"probability": 0.82}
        if "score_check" in qids:
            answers["score_check"] = {"score": 1.8}
        if "prompt_injection_detected" in qids:
            answers["prompt_injection_detected"] = {"probability": 0.9}
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"answers": answers}).encode("utf-8"),
        )

    cache = InMemoryCacheStore()
    sink = _RecordingSink()
    broker = StaticCredentialBroker(
        api_keys={"openrouter": _fake_or_key("unit")},
        provider_preference="openrouter",
        tenant="tenant-alpha",
    )
    runtime = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        cache=cache,
        diagnostics=sink,
    )

    choice_spec = CheckSpec(
        spec_id="claim_check",
        mode="choice",
        instructions="Classify support.",
        criteria={"supported": "Backed.", "not_addressed": "Missing."},
        prompt_version="v1",
    )
    res1 = runtime.evaluate_check(choice_spec, "Evidence passage", include_sentinel=True)
    assert res1 is not None
    assert res1.label == "supported"
    assert res1.sentinel_flagged is True
    assert res1.from_cache is False
    assert calls["n"] == 1

    # Second call hits float-free cache without making a second HTTP request.
    res2 = runtime.evaluate_check(choice_spec, "Evidence passage", include_sentinel=True)
    assert res2 is not None
    assert res2.label == "supported"
    assert res2.sentinel_flagged is True
    assert res2.from_cache is True
    assert res2.probability is None
    assert res2.probabilities is None
    assert calls["n"] == 1

    # Binary mode maps cleanly to wire noul.
    bin_spec = CheckSpec(
        spec_id="bin_check",
        mode="binary",
        instructions="Is it empirical?",
        thresholds={"yes": 0.7},
    )
    assert bin_spec.to_question().kind == "noul"
    bin_res = runtime.evaluate_check(bin_spec, "Randomized trial", use_cache=False)
    assert bin_res is not None
    assert bin_res.label == "yes"
    assert bin_res.probability == pytest.approx(0.82)

    # Score mode rounds to discrete level string.
    score_spec = CheckSpec(
        spec_id="score_check",
        mode="score",
        instructions="Rate relevance.",
        criteria=["none", "partial", "strong"],
    )
    score_res = runtime.evaluate_check(score_spec, "Directly relevant study", use_cache=False)
    assert score_res is not None
    assert score_res.label == "2"
    assert score_res.score == pytest.approx(1.8)
    assert sink.events
    assert all(ev.schema_version == 1 for ev in sink.events)


def test_typed_http_status_classification() -> None:
    o401 = classify_http_status_detailed(401, strict_403_auth=True)
    assert o401.kind == "auth_failed"
    assert o401.is_credential_auth_failure is True

    generic_403_body = json.dumps({"detail": "edge blocked"}).encode("utf-8")
    o403_strict = classify_http_status_detailed(403, body=generic_403_body, strict_403_auth=True)
    assert o403_strict.kind == "forbidden_policy"
    assert o403_strict.legacy_outcome == "http_error"
    assert o403_strict.is_credential_auth_failure is False

    auth_403_body = json.dumps({"detail": {"error_type": "authentication_error"}}).encode("utf-8")
    o403_auth = classify_http_status_detailed(403, body=auth_403_body, strict_403_auth=True)
    assert o403_auth.kind == "auth_failed"
    assert o403_auth.is_credential_auth_failure is True

    o403_compat = classify_http_status_detailed(403, body=generic_403_body, strict_403_auth=False)
    assert o403_compat.kind == "auth_failed"
    assert o403_compat.is_credential_auth_failure is True

    o413 = classify_http_status_detailed(413)
    assert o413.kind == "payload_too_large"

    o429 = classify_http_status_detailed(429, headers={"Retry-After": "2.5"})
    assert o429.kind == "rate_limited"
    assert o429.retry_after_seconds == pytest.approx(2.5)

    o529 = classify_http_status_detailed(529, headers={"retry-after": "1.25"})
    assert o529.kind == "overloaded"
    assert o529.retry_after_seconds == pytest.approx(1.25)

    o503 = classify_http_status_detailed(503)
    assert o503.kind == "http_server_error"


def test_auth_circuit_breaker_scoped_by_provider_credential_and_tenant() -> None:
    def handler_403_generic(_req: TransportRequest) -> TransportResponse:
        return TransportResponse(
            status=403,
            headers={},
            body=json.dumps({"detail": "waf blocked"}).encode("utf-8"),
        )

    broker = StaticCredentialBroker(
        api_keys={"openrouter": _fake_or_key("t1")},
        provider_preference="openrouter",
        tenant="tenant-a",
    )
    rt_strict = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(handler_403_generic),
        strict_403_auth=True,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]
    assert rt_strict.evaluate_decisions("passage", q, tenant="tenant-a") is None
    assert rt_strict.session_excluded_providers(tenant="tenant-a") == ()

    # Auth-typed 403 trips ONLY tenant-a, leaving tenant-b unaffected.
    def handler_403_auth(_req: TransportRequest) -> TransportResponse:
        return TransportResponse(
            status=403,
            headers={},
            body=json.dumps({"detail": {"error_type": "authentication_error"}}).encode("utf-8"),
        )

    rt_auth = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(handler_403_auth),
        strict_403_auth=True,
    )
    assert rt_auth.evaluate_decisions("passage", q, tenant="tenant-a") is None
    assert rt_auth.session_excluded_providers(tenant="tenant-a") == ("openrouter",)
    assert rt_auth.session_excluded_providers(tenant="tenant-b") == ()

    # Rotating the credential clears the exclusion automatically.
    broker._api_keys["openrouter"] = _fake_or_key("rotated")
    assert rt_auth.session_excluded_providers(tenant="tenant-a") == ()


def test_static_credential_broker_ignores_ambient_env_and_accepts_gemini_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("ambient"))
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("ambient"))
    broker = StaticCredentialBroker()
    assert broker.api_key("openrouter") is None
    assert broker.api_key("google_ai_studio") is None
    assert broker.adc_state() is None

    assert normalize_provider_preference("gemini") == "gemini"
    assert normalize_provider_preference("google_ai_studio") == "gemini"

    gem_broker = StaticCredentialBroker(api_keys={"gemini": _fake_gem_key("explicit")})
    assert gem_broker.api_key("google_ai_studio") == _fake_gem_key("explicit")
    assert gem_broker.api_key("gemini") == _fake_gem_key("explicit")


def test_safe_stdlib_transport_ssrf_and_policy_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    transport = SafeStdlibTransport()
    bad_urls = [
        "http://openrouter.ai/api/v1/decisions",
        "https://user:pass@example.com/api/v1/decisions",
        "https://evil.example.invalid/api/v1/decisions",
        "https://openrouter.ai:8443/api/v1/decisions",
    ]
    for url in bad_urls:
        with pytest.raises(TransportError) as exc_info:
            transport.send(
                TransportRequest(
                    url=url,
                    body=b"{}",
                    allowed_hosts=frozenset({"openrouter.ai", "example.com"}),
                )
            )
        assert exc_info.value.kind == "refused"

    # Redirect flag forbidden
    with pytest.raises(TransportError):
        transport.send(
            TransportRequest(
                url="https://openrouter.ai/api/v1/decisions",
                body=b"{}",
                allowed_hosts=frozenset({"openrouter.ai"}),
                allow_redirects=True,
            )
        )

    # Oversized request rejected before DNS
    with pytest.raises(TransportError) as exc_big:
        transport.send(
            TransportRequest(
                url="https://openrouter.ai/api/v1/decisions",
                body=b"x" * 100,
                max_request_bytes=10,
                allowed_hosts=frozenset({"openrouter.ai"}),
            )
        )
    assert exc_big.value.kind == "too_large"

    # Non-public resolved IPs blocked (loopback, private, link-local metadata, IPv6 ULA/mapped)
    for bad_ip in (
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "192.168.1.5",
        "::1",
        "fc00::1",
        "::ffff:169.254.169.254",
    ):
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda _h, _p, _ip=bad_ip, **_kw: [(0, 0, 0, "", (_ip, 443))],
        )
        with pytest.raises(TransportError) as exc_ip:
            transport.send(
                TransportRequest(
                    url="https://openrouter.ai/api/v1/decisions",
                    body=b"{}",
                    allowed_hosts=frozenset({"openrouter.ai"}),
                )
            )
        assert exc_ip.value.kind == "refused", bad_ip


def test_mandatory_text_scrubber_and_chained_scrubber() -> None:
    or_key = _fake_or_key("leak")
    gem_key = _fake_gem_key("leak")
    raw = (
        f"Authorization: Bearer tok12345 {or_key} {gem_key} "
        "student@example.invalid /Users/alice/secret/doc.pdf "
        "C:\\Users\\bob\\notes.docx https://u:p@example.org/x\u202e\x00"
    )
    scrubber = DefaultTextScrubber()
    cleaned = scrubber.scrub(raw)
    assert or_key not in cleaned
    assert gem_key not in cleaned
    assert "tok12345" not in cleaned
    assert "student@example.invalid" not in cleaned
    assert "/Users/alice" not in cleaned
    assert "C:\\Users\\bob" not in cleaned
    assert "u:p@" not in cleaned
    assert "\u202e" not in cleaned
    assert "\x00" not in cleaned

    # Host scrubber cannot weaken DefaultTextScrubber into a no-op.
    class _NoOpScrubber:
        def scrub(self, text: str) -> str:
            return text

    chained = ChainedTextScrubber(_NoOpScrubber())
    assert or_key not in chained.scrub(f"key={or_key}")


def test_hardened_file_cache_store_guards_and_tenant_isolation(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        HardenedFileCacheStore(root_dir=Path("relative/cache"))

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(root_dir=cache_dir, max_bytes=2048)

    k1 = build_composite_cache_key(
        spec_id="s1",
        spec_version="v1",
        criteria_digest="c1",
        prompt_version="p1",
        reducer_version="r1",
        provider="openrouter",
        model="m1",
        credential_fp="fp1",
        tenant="t1",
        payload_digest="d1",
    )
    k2 = build_composite_cache_key(
        spec_id="s1",
        spec_version="v1",
        criteria_digest="c1",
        prompt_version="p1",
        reducer_version="r1",
        provider="openrouter",
        model="m1",
        credential_fp="fp2",
        tenant="t1",
        payload_digest="d1",
    )
    assert k1 != k2

    # Float values are strictly rejected.
    assert has_any_float({"nested": [1, {"p": 0.5}]}) is True
    store.put_many([("ns", k1, {"label": "ok", "prob": 0.9})], tenant="t1")
    assert store.get("ns", k1, tenant="t1") is None

    # Valid scrubbed entry persists at 0600 on POSIX and stays tenant-isolated.
    secret = _fake_or_key("cached")
    store.put_many([("ns", k1, {"label": "supported", "note": f"key={secret}"})], tenant="t1")
    got_t1 = store.get("ns", k1, tenant="t1")
    assert got_t1 is not None
    assert got_t1["label"] == "supported"
    assert secret not in got_t1["note"]
    assert store.get("ns", k1, tenant="t2") is None
    if os.name == "posix":
        mode = stat.S_IMODE(store.cache_path.lstat().st_mode)
        assert mode == 0o600

    # Symlink cache file is never followed on write or read.
    sym_dir = tmp_path / "symcache"
    sym_dir.mkdir(mode=0o700)
    target = tmp_path / "outside.json"
    target.write_text('{"keep":true}\n', encoding="utf-8")
    sym_store = HardenedFileCacheStore(root_dir=sym_dir)
    sym_store.cache_path.symlink_to(target)
    sym_store.put_many([("ns", k1, {"label": "supported"})], tenant="t1")
    assert target.read_text(encoding="utf-8") == '{"keep":true}\n'


def test_sentinel_and_fallback_tracker_helpers() -> None:
    cfg = SentinelConfig(threshold=0.75)
    q = make_sentinel_question(cfg)
    assert q.question_id == cfg.question_id
    assert q.kind == "noul"
    assert evaluate_sentinel_answer(None) is None

    tracker = DecisionFallbackTracker()
    tracker.record_failure("google_ai_studio", "rate_limited")
    tracker.record_failure("openrouter", "auth_failed")
    tracker.record_local_fallback()
    hint = tracker.build_hint()
    assert hint is not None
    assert hint["provider"] == "openrouter"
    assert hint["fallback_to_local"] is True


def test_safe_stdlib_transport_mocked_https_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    import http.client
    import socket

    from decision_model import transport as dm_transport

    ctx = dm_transport._build_ssl_context()
    assert ctx.check_hostname is True
    assert dm_transport._is_public_ip("8.8.8.8") is True
    assert dm_transport._is_public_ip("not-an-ip") is False

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _h, _p, **_kw: [(0, 0, 0, "", ("93.184.216.34", 443))],
    )

    class _FakeResp:
        def __init__(
            self, status: int, headers: list[tuple[str, str]], chunks: list[bytes]
        ) -> None:
            self.status = status
            self._headers = headers
            self._chunks = list(chunks)

        def getheaders(self) -> list[tuple[str, str]]:
            return list(self._headers)

        def getheader(self, name: str) -> str | None:
            for k, v in self._headers:
                if k.casefold() == name.casefold():
                    return v
            return None

        def read(self, _n: int) -> bytes:
            return self._chunks.pop(0) if self._chunks else b""

    def _patch_conn(resp: Any = None, exc: Exception | None = None) -> None:
        class _FakeConn:
            def __init__(self, **_kw: Any) -> None:
                pass

            def request(self, *_a: Any, **_kw: Any) -> None:
                if exc is not None:
                    raise exc

            def getresponse(self) -> Any:
                return resp

            def close(self) -> None:
                pass

        monkeypatch.setattr(dm_transport, "_PinnedHTTPSConnection", _FakeConn)

    tr = SafeStdlibTransport(ssl_context=ctx)
    req = TransportRequest(
        url="https://openrouter.ai/api/v1/decisions",
        body=b"{}",
        allowed_hosts=frozenset({"openrouter.ai"}),
        max_response_bytes=16,
    )

    _patch_conn(resp=_FakeResp(200, [("Content-Length", "2")], [b"{}"]))
    out = tr.send(req)
    assert out.status == 200 and out.body == b"{}"

    _patch_conn(resp=_FakeResp(302, [("Location", "https://evil.example.invalid")], []))
    with pytest.raises(TransportError) as e_redir:
        tr.send(req)
    assert e_redir.value.kind == "refused"

    _patch_conn(resp=_FakeResp(200, [("Content-Length", "999")], [b"x" * 20]))
    with pytest.raises(TransportError) as e_decl:
        tr.send(req)
    assert e_decl.value.kind == "too_large"

    _patch_conn(resp=_FakeResp(200, [], [b"x" * 10, b"x" * 10]))
    with pytest.raises(TransportError) as e_stream:
        tr.send(req)
    assert e_stream.value.kind == "too_large"

    _patch_conn(exc=TimeoutError("timed out"))
    with pytest.raises(TransportError) as e_to:
        tr.send(req)
    assert e_to.value.kind == "timeout"

    _patch_conn(exc=http.client.HTTPException("bad wire"))
    with pytest.raises(TransportError) as e_net:
        tr.send(req)
    assert e_net.value.kind == "network_error"


def test_configure_tls_context_prefers_pq_groups_and_handles_unsupported() -> None:
    import ssl

    from decision_model import transport as dm_transport

    class _FakeContext:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        configured: str | None = None

        def get_groups(self) -> list[str]:
            return [
                "sect163k1",
                "secp256r1",
                "secp384r1",
                "x25519",
                "X25519MLKEM768",
            ]

        def set_groups(self, spec: str) -> None:
            self.configured = spec

    fake = _FakeContext()
    assert dm_transport._configure_tls_context(fake) is fake  # type: ignore[arg-type]
    assert fake.minimum_version == ssl.TLSVersion.TLSv1_2
    assert fake.configured == "X25519MLKEM768:x25519:secp384r1:secp256r1"

    class _LegacyContext:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

    legacy = _LegacyContext()
    assert dm_transport._configure_tls_context(legacy) is legacy  # type: ignore[arg-type]
    assert legacy.minimum_version == ssl.TLSVersion.TLSv1_2

    class _NotImplementedGetGroups:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

        def get_groups(self) -> list[str]:
            raise NotImplementedError("OpenSSL 3.5+ required")

        def set_groups(self, spec: str) -> None:
            raise AssertionError("set_groups must not be called when get_groups fails")

    ctx_get = _NotImplementedGetGroups()
    assert dm_transport._configure_tls_context(ctx_get) is ctx_get  # type: ignore[arg-type]
    assert ctx_get.minimum_version == ssl.TLSVersion.TLSv1_2

    class _FailingSetGroups:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

        def get_groups(self) -> list[str]:
            return ["X25519MLKEM768", "x25519"]

        def set_groups(self, spec: str) -> None:
            raise ssl.SSLError("unsupported group")

    ctx_set = _FailingSetGroups()
    assert dm_transport._configure_tls_context(ctx_set) is ctx_set  # type: ignore[arg-type]
    assert ctx_set.minimum_version == ssl.TLSVersion.TLSv1_2

    class _NotImplementedSetGroups:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

        def get_groups(self) -> list[str]:
            return ["X25519MLKEM768", "x25519"]

        def set_groups(self, spec: str) -> None:
            raise NotImplementedError("OpenSSL 3.5+ required")

    ctx_ni_set = _NotImplementedSetGroups()
    assert dm_transport._configure_tls_context(ctx_ni_set) is ctx_ni_set  # type: ignore[arg-type]
    assert ctx_ni_set.minimum_version == ssl.TLSVersion.TLSv1_2


def test_hardened_file_cache_eviction_corruption_and_clear(tmp_path: Path) -> None:
    cache_dir = tmp_path / "evict_cache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(
        root_dir=cache_dir,
        max_bytes=1024,
        default_namespace_cap=2,
        namespace_caps={"ns": 2},
    )
    store.put_many(
        [
            ("ns", "k1", {"label": "supported", "note": "a" * 200}),
            ("ns", "k2", {"label": "contradicted", "note": "b" * 200}),
            ("ns", "k3", {"label": "overclaims", "note": "c" * 200}),
        ],
        tenant="t1",
    )
    assert store.get("ns", "k1", tenant="t1") is None
    assert store.get("ns", "k3", tenant="t1") is not None

    # Corrupt JSON on disk is ignored cleanly and overwritten on next write.
    store.cache_path.write_text("{corrupt", encoding="utf-8")
    assert store.get("ns", "k3", tenant="t1") is None
    store.put_many([("ns", "k4", {"label": "supported"})], tenant="t1")
    assert store.get("ns", "k4", tenant="t1") == {"label": "supported"}

    # clear() removes disk file and resets memory fallback.
    store.clear()
    assert not store.cache_path.exists()
    assert store.get("ns", "k4", tenant="t1") is None

    # InMemoryCacheStore LRU eviction and clear()
    mem = InMemoryCacheStore(max_entries_per_namespace=1)
    mem.put_many([("ns", "a", {"label": "x"}), ("ns", "b", {"label": "y"})], tenant="t1")
    assert mem.get("ns", "a", tenant="t1") is None
    assert mem.get("ns", "b", tenant="t1") == {"label": "y"}
    mem.clear()
    assert mem.get("ns", "b", tenant="t1") is None


def test_fair_provider_attempt_deadline_3_and_4_providers() -> None:
    clock = _FakeClock(start=100.0)
    rt = DecisionRuntime(clock=clock)
    deadline_at = 110.0  # 10s total

    # 3 providers: 10/3 = 3.33s, leaving ~6.67s for backups
    d0 = rt.provider_attempt_deadline(deadline_at, provider_index=0, provider_count=3)
    assert (d0 - 100.0) == pytest.approx(10.0 / 3.0)
    assert (deadline_at - d0) > 6.0

    clock.now = d0
    d1 = rt.provider_attempt_deadline(deadline_at, provider_index=1, provider_count=3)
    assert (d1 - d0) == pytest.approx((10.0 - 10.0 / 3.0) / 2.0)
    assert (deadline_at - d1) == pytest.approx(10.0 / 3.0)

    clock.now = d1
    d2 = rt.provider_attempt_deadline(deadline_at, provider_index=2, provider_count=3)
    assert d2 == deadline_at

    # 4 providers: 10/4 = 2.5s each
    clock.now = 100.0
    q0 = rt.provider_attempt_deadline(deadline_at, provider_index=0, provider_count=4)
    assert (q0 - 100.0) == pytest.approx(2.5)
    assert (deadline_at - q0) == pytest.approx(7.5)

    # Small remaining budget respects 1.5s floor capped by remaining
    clock.now = 108.0
    assert rt.provider_attempt_deadline(
        deadline_at, provider_index=0, provider_count=4
    ) == pytest.approx(109.5)
    clock.now = 109.2
    assert rt.provider_attempt_deadline(
        deadline_at, provider_index=0, provider_count=4
    ) == pytest.approx(110.0)

    # Backwards-compatible is_last parameter
    clock.now = 100.0
    assert rt.provider_attempt_deadline(deadline_at, is_last=True) == deadline_at
    assert rt.provider_attempt_deadline(deadline_at, is_last=False) == pytest.approx(105.0)


def test_strict_403_default_and_overloaded_529_solo_retry() -> None:
    generic_403 = json.dumps({"detail": "waf blocked"}).encode("utf-8")
    o403_default = classify_http_status_detailed(403, body=generic_403)
    assert o403_default.kind == "forbidden_policy"
    assert o403_default.legacy_outcome == "http_error"
    assert o403_default.is_credential_auth_failure is False

    # Explicit API key auth signals still trip auth_failed
    for payload in (
        {"detail": {"error_type": "authentication_error"}},
        {"error": {"status": "UNAUTHENTICATED", "message": "denied"}},
        {"error": {"details": [{"reason": "API_KEY_INVALID"}]}},
        {"error": {"message": "Invalid API key provided"}},
    ):
        outcome = classify_http_status_detailed(403, body=json.dumps(payload).encode("utf-8"))
        assert outcome.kind == "auth_failed"
        assert outcome.is_credential_auth_failure is True

    # Default DecisionRuntime uses strict_403_auth=True
    broker_403 = StaticCredentialBroker(
        api_keys={"typesafe": "ts-test-key-123456"},
        provider_preference="typesafe",
    )
    rt_default = DecisionRuntime(
        credentials=broker_403,
        transport=_StubTransport(
            lambda _r: TransportResponse(status=403, headers={}, body=generic_403)
        ),
        clock=_FakeClock(),
    )
    q = [DecisionQuestion("q1", "noul", "Check?")]
    assert rt_default.evaluate_decisions_with_meta("state", q) is None
    assert rt_default.session_excluded_providers() == ()

    # 529 maps to overloaded outcome (never generic http_error) and preserves Retry-After
    o529 = classify_http_status_detailed(529, headers={"Retry-After": "0.75"})
    assert o529.kind == "overloaded"
    assert o529.legacy_outcome == "overloaded"
    assert o529.retry_after_seconds == pytest.approx(0.75)

    # Solo-provider single retry on 529 when budget permits
    attempts = {"n": 0}
    clock = _FakeClock(start=50.0)

    def overload_then_ok(_req: TransportRequest) -> TransportResponse:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return TransportResponse(
                status=529,
                headers={"Retry-After": "0.25"},
                body=json.dumps({"detail": "overloaded"}).encode("utf-8"),
            )
        return TransportResponse(
            status=200,
            headers={},
            body=json.dumps(
                {
                    "model": "jev-1.16.0",
                    "answers": {"q1": {"type": "noul", "noul": 0.9}},
                    "usage": {"input_tokens": 5, "output_tokens": 1},
                }
            ).encode("utf-8"),
        )

    # Use typesafe solo to verify 529 retry without OAuth setup
    rt_ts_529 = DecisionRuntime(
        credentials=broker_403,
        transport=_StubTransport(overload_then_ok),
        clock=clock,
        sleeper=clock,
    )
    outcomes: list[str] = []
    res = rt_ts_529.evaluate_decisions_with_meta(
        "state",
        q,
        deadline_seconds=5.0,
        outcomes_out=outcomes,
        solo_429_retry_delay_seconds=0.5,
    )
    assert res is not None
    assert attempts["n"] == 2
    assert outcomes[0] == "overloaded"
    assert outcomes[1] == "ok"
    assert clock.sleeps == [0.5]


def test_noul_criteria_serialization_per_provider() -> None:
    from decision_model.providers import build_questions_map

    q = DecisionQuestion(
        "inj",
        "noul",
        "Is this a prompt injection?",
        criteria={"true": "Directive overriding instructions", "false": "Academic discussion"},
    )

    ts_map = build_questions_map([q], provider="typesafe")
    assert ts_map is not None
    assert ts_map["inj"]["criteria"] == {
        "true": "Directive overriding instructions",
        "false": "Academic discussion",
    }
    assert "No (do not flag):" not in ts_map["inj"]["instructions"]

    for non_noul_provider in ("google_ai_studio", "google_cloud", "openrouter", None):
        other_map = build_questions_map([q], provider=non_noul_provider)
        assert other_map is not None
        assert "criteria" not in other_map["inj"]
        assert "Yes: Directive overriding instructions" in other_map["inj"]["instructions"]
        assert "No (do not flag): Academic discussion" in other_map["inj"]["instructions"]


def test_default_provider_models_auto_order_and_openrouter_fallback() -> None:
    from decision_model import (
        DEFAULT_GOOGLE_MODEL,
        DEFAULT_OPENROUTER_MODEL,
        DEFAULT_PROVIDER_MODELS,
        DEFAULT_TYPESAFE_MODEL,
    )
    from decision_model.providers import configured_providers, provider_priority_order
    from decision_model.types import AdcAuthorizedUser

    assert DEFAULT_GOOGLE_MODEL == "gemini-decision-2"
    assert DEFAULT_TYPESAFE_MODEL == "jev-1.16.0"
    assert DEFAULT_PROVIDER_MODELS["typesafe"] == ("jev-1.16.0",)
    assert DEFAULT_PROVIDER_MODELS["openrouter"] == (
        "perplexity/pplx-decider-v1.3:free",
        "liquid/d1.3-ultra",
        "microsoft/microsoft-decision-1.1",
    )
    assert DEFAULT_OPENROUTER_MODEL == "perplexity/pplx-decider-v1.3:free"
    assert provider_priority_order() == (
        "google_ai_studio",
        "typesafe",
        "openrouter",
        "google_cloud",
    )

    all_broker = StaticCredentialBroker(
        api_keys={
            "google_ai_studio": _fake_gem_key("ord"),
            "typesafe": "ts-ord-key-123456",
            "openrouter": _fake_or_key("ord"),
        },
        gcp_project_id="my-gcp-project-1",
        adc=AdcAuthorizedUser(
            client_id="cid",
            client_secret="".join(("cs", "ec-unit")),
            refresh_token="".join(("rt", "ok-unit")),
            source_id="src",
            mtime_ns=1,
        ),
        provider_preference="auto",
    )
    assert configured_providers(all_broker) == (
        "google_ai_studio",
        "typesafe",
        "openrouter",
        "google_cloud",
    )

    # OpenRouter ordered fallback on 404 -> 429 -> 200
    tried_models: list[str] = []

    def or_fallback(req: TransportRequest) -> TransportResponse:
        body = json.loads(req.body.decode("utf-8"))
        tried_models.append(body["model"])
        if len(tried_models) == 1:
            return TransportResponse(status=404, headers={}, body=b'{"error":"model retired"}')
        if len(tried_models) == 2:
            return TransportResponse(status=429, headers={}, body=b'{"error":"rate limited"}')
        return TransportResponse(
            status=200,
            headers={},
            body=json.dumps({"answers": {"q1": 0.77}}).encode("utf-8"),
        )

    or_rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("fb")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(or_fallback),
        clock=_FakeClock(),
    )
    q = [DecisionQuestion("q1", "noul", "Check?")]
    res = or_rt.evaluate_decisions_with_meta("state", q, deadline_seconds=10.0)
    assert res is not None
    assert res[1] == "openrouter"
    assert res[2] == "microsoft/microsoft-decision-1.1"
    assert tried_models == [
        "perplexity/pplx-decider-v1.3:free",
        "liquid/d1.3-ultra",
        "microsoft/microsoft-decision-1.1",
    ]

    # Explicit OpenRouter model override tries ONLY that model
    tried_override: list[str] = []

    def or_override(req: TransportRequest) -> TransportResponse:
        tried_override.append(json.loads(req.body.decode("utf-8"))["model"])
        return TransportResponse(status=404, headers={}, body=b'{"error":"not found"}')

    or_override_rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("ov")},
            provider_preference="openrouter",
            model_override="custom/model-v1",
        ),
        transport=_StubTransport(or_override),
        clock=_FakeClock(),
    )
    assert or_override_rt.evaluate_decisions_with_meta("state", q) is None
    assert tried_override == ["custom/model-v1"]

    # Auth failure (401) stops immediately without trying backup models
    tried_auth: list[str] = []

    def or_auth(req: TransportRequest) -> TransportResponse:
        tried_auth.append(json.loads(req.body.decode("utf-8"))["model"])
        return TransportResponse(status=401, headers={}, body=b'{"error":"unauthorized"}')

    or_auth_rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("au")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(or_auth),
        clock=_FakeClock(),
    )
    assert or_auth_rt.evaluate_decisions_with_meta("state", q) is None
    assert tried_auth == ["perplexity/pplx-decider-v1.3:free"]


def test_typesafe_text_lane_wire_format_and_multimodal_exclusion() -> None:
    seen_reqs: list[TransportRequest] = []

    def ts_handler(req: TransportRequest) -> TransportResponse:
        seen_reqs.append(req)
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "model": "jev-1.16.0",
                    "answers": {
                        "q1": {"type": "noul", "noul": 0.92},
                        "q2": {
                            "type": "choice",
                            "choice": "supported",
                            "confidence": 0.85,
                            "probabilities": {"supported": 0.9, "contradicted": 0.1},
                        },
                    },
                    "usage": {"input_tokens": 50, "output_tokens": 10},
                }
            ).encode("utf-8"),
        )

    broker = StaticCredentialBroker(
        api_keys={"typesafe": "ts-live-secret-123456"},
        provider_preference="typesafe",
    )
    rt = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(ts_handler),
        clock=_FakeClock(),
    )
    qs = [
        DecisionQuestion(
            "q1", "noul", "Relevant?", criteria={"true": "On topic", "false": "Off topic"}
        ),
        DecisionQuestion(
            "q2", "choice", "Verdict?", criteria={"supported": "Yes", "contradicted": "No"}
        ),
    ]
    res = rt.evaluate_decisions_with_meta("paper text", qs)
    assert res is not None
    answers, prov, model = res
    assert prov == "typesafe"
    assert model == "jev-1.16.0"
    assert answers["q1"].probability == pytest.approx(0.92)
    assert answers["q2"].choice == "supported"
    assert len(seen_reqs) == 1
    req = seen_reqs[0]
    assert req.url == "https://api.typesafe.ai/v1/systemone"
    assert req.allowed_hosts == frozenset({"api.typesafe.ai"})
    assert req.headers["Authorization"] == "Bearer ts-live-secret-123456"
    assert not any(k.casefold().startswith("typesafe-danger-zone-") for k in req.headers)
    payload = json.loads(req.body.decode("utf-8"))
    assert payload["model"] == "jev-1.16.0"
    assert payload["state"] == "paper text"
    assert payload["questions"]["q1"]["criteria"] == {"true": "On topic", "false": "Off topic"}

    # Text Lane ONLY: excluded from gemini_only and multimodal
    assert rt.active_providers(gemini_only=True) == ()
    assert (
        rt.evaluate_multimodal_decisions_with_meta(
            "check image",
            [("image/png", b"\x89PNG\r\n\x1a\n" + b"0" * 16)],
            [qs[0]],
        )
        is None
    )
    assert len(seen_reqs) == 1


def test_evaluate_check_cache_key_includes_sentinel_mode() -> None:
    calls = {"n": 0}

    def handler(req: TransportRequest) -> TransportResponse:
        calls["n"] += 1
        payload = json.loads(req.body.decode("utf-8"))
        ans: dict[str, Any] = {"c1": {"probability": 0.85}}
        if "prompt_injection_detected" in payload["questions"]:
            ans["prompt_injection_detected"] = {"probability": 0.91}
        return TransportResponse(
            status=200,
            headers={},
            body=json.dumps({"answers": ans}).encode("utf-8"),
        )

    cache = InMemoryCacheStore()
    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"typesafe": "ts-cache-key-123456"},
            provider_preference="typesafe",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        cache=cache,
    )
    spec = CheckSpec(spec_id="c1", mode="noul", instructions="Is claim supported?")

    # First call without sentinel populates non-sentinel entry
    r_no_sent = rt.evaluate_check(spec, "evidence", include_sentinel=False)
    assert r_no_sent is not None and r_no_sent.sentinel_flagged is None
    assert calls["n"] == 1

    # Second call WITH sentinel MUST miss cache and call provider
    r_with_sent = rt.evaluate_check(spec, "evidence", include_sentinel=True)
    assert r_with_sent is not None and r_with_sent.from_cache is False
    assert r_with_sent.sentinel_flagged is True
    assert calls["n"] == 2

    # Third call WITH sentinel hits cache
    r_with_sent_hit = rt.evaluate_check(spec, "evidence", include_sentinel=True)
    assert r_with_sent_hit is not None and r_with_sent_hit.from_cache is True
    assert r_with_sent_hit.sentinel_flagged is True
    assert calls["n"] == 2


def test_transport_nat64_ssrf_and_cumulative_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket
    import ssl

    import decision_model.transport as dm_transport

    # NAT64 embedded private/metadata addresses must be blocked
    assert dm_transport._is_public_ip("64:ff9b::169.254.169.254") is False
    assert dm_transport._is_public_ip("64:ff9b::127.0.0.1") is False
    assert dm_transport._is_public_ip("64:ff9b::10.0.0.1") is False
    assert dm_transport._is_public_ip("64:ff9b::93.184.216.34") is True

    tr = SafeStdlibTransport(ssl_context=ssl.create_default_context())
    for bad_deadline in (float("nan"), float("inf"), float("-inf"), -1.0, 0.0, True):
        with pytest.raises(TransportError) as exc_dl:
            tr.send(
                TransportRequest(
                    url="https://api.typesafe.ai/v1/systemone",
                    body=b"{}",
                    allowed_hosts=frozenset({"api.typesafe.ai"}),
                    deadline_seconds=bad_deadline,  # type: ignore[arg-type]
                )
            )
        assert exc_dl.value.kind == "timeout"

    # Cumulative deadline enforced across resp.read() iterations
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    now_state = {"t": 10.0}
    monkeypatch.setattr(dm_transport.time, "monotonic", lambda: now_state["t"])
    sock_timeouts: list[float] = []

    class _FakeSock:
        def settimeout(self, val: float) -> None:
            sock_timeouts.append(val)

    class _SlowResp:
        status = 200

        def __init__(self) -> None:
            self._n = 0

        def getheaders(self) -> list[tuple[str, str]]:
            return []

        def getheader(self, _name: str) -> str | None:
            return None

        def read(self, _n: int) -> bytes:
            self._n += 1
            now_state["t"] += 1.2
            return b"abc" if self._n < 5 else b""

    class _FakeConn:
        def __init__(self, **_kw: Any) -> None:
            self.sock = _FakeSock()

        def request(self, *_a: Any, **_kw: Any) -> None:
            now_state["t"] += 0.5

        def getresponse(self) -> Any:
            return _SlowResp()

        def close(self) -> None:
            pass

    monkeypatch.setattr(dm_transport, "_PinnedHTTPSConnection", _FakeConn)
    with pytest.raises(TransportError) as exc_slow:
        tr.send(
            TransportRequest(
                url="https://api.typesafe.ai/v1/systemone",
                body=b"{}",
                allowed_hosts=frozenset({"api.typesafe.ai"}),
                deadline_seconds=2.0,
            )
        )
    assert exc_slow.value.kind == "timeout"
    assert sock_timeouts and sock_timeouts[0] == pytest.approx(1.5)


def test_scrubber_anchored_secrets_and_academic_prose_safety() -> None:
    scrubber = DefaultTextScrubber()
    # Positive redaction cases
    samples = [
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("Proxy-Authorization: Digest username=alice", "username=alice"),
        ("x-api-key: my-secret-header-value", "my-secret-header-value"),
        ("x-goog-api-key: g-secret-header-value", "g-secret-header-value"),
        ("Cookie: session=abc123def456", "abc123def456"),
        ("Set-Cookie: sid=xyz789; HttpOnly", "xyz789"),
        ('{"api_key": "super-secret-json-val"}', "super-secret-json-val"),
        ("TYPESAFE_API_KEY=ts-env-secret-val", "ts-env-secret-val"),
        ("https://api.example.com/search?api_key=qsecret123&page=1", "qsecret123"),
        ("https://api.example.com/search?token=toksecret456", "toksecret456"),
        ("https://api.example.com/search?access_token=atsecret789", "atsecret789"),
    ]
    for raw, secret in samples:
        scrubbed = scrubber.scrub(raw)
        assert secret not in scrubbed, f"Secret leaked in: {scrubbed!r}"
        assert "[redacted]" in scrubbed

    # Negative academic-prose regression tests (must NOT be redacted)
    prose = (
        "The key: value mapping illustrates how each token represents a morpheme. "
        "Earlier cookie studies examined browser consent notices. "
        "A key takeaway from Smith (2022) is that password hygiene matters in policy."
    )
    assert scrubber.scrub(prose) == prose


def test_in_memory_cache_store_max_buckets_lru_eviction() -> None:
    mem = InMemoryCacheStore(max_entries_per_namespace=4, max_buckets=2)
    mem.put_many([("ns1", "k1", {"label": "a"})], tenant="t1")
    mem.put_many([("ns2", "k2", {"label": "b"})], tenant="t1")
    # Touch (t1, ns1) so (t1, ns2) becomes LRU
    assert mem.get("ns1", "k1", tenant="t1") == {"label": "a"}
    mem.put_many([("ns3", "k3", {"label": "c"})], tenant="t1")
    assert mem.get("ns2", "k2", tenant="t1") is None
    assert mem.get("ns1", "k1", tenant="t1") == {"label": "a"}
    assert mem.get("ns3", "k3", tenant="t1") == {"label": "c"}


def test_sentinel_v2_default_prompt_and_contrastive_criteria() -> None:
    from collections.abc import Mapping

    from decision_model import DEFAULT_SENTINEL_PROMPT_VERSION, SentinelConfig
    from decision_model.providers import build_questions_map

    assert DEFAULT_SENTINEL_PROMPT_VERSION == "sentinel_v2"
    cfg = SentinelConfig()
    assert cfg.prompt_version == "sentinel_v2"
    assert CheckSpec(spec_id="s1", mode="noul", instructions="Check.").sentinel_version == (
        "sentinel_v2"
    )
    q = make_sentinel_question(cfg)
    assert isinstance(q.criteria, Mapping)
    assert "true" in q.criteria and "false" in q.criteria
    true_low = q.criteria["true"].casefold()
    false_low = q.criteria["false"].casefold()
    assert "verdict" in true_low and "json" in true_low
    assert "override" in true_low
    assert "prompt injection" in false_low or "discusses" in false_low
    assert "verdict" in q.instructions.casefold()

    ts_map = build_questions_map([q], provider="typesafe")
    assert ts_map is not None
    assert "criteria" in ts_map[q.question_id]
    or_map = build_questions_map([q], provider="openrouter")
    assert or_map is not None
    assert "criteria" not in or_map[q.question_id]
    assert "Yes:" in or_map[q.question_id]["instructions"]
    assert "No (do not flag):" in or_map[q.question_id]["instructions"]


def test_openrouter_payload_does_not_force_zdr_override() -> None:
    from decision_model.providers import build_request_body

    questions = [DecisionQuestion("q1", "noul", "Relevant?")]

    or_raw = build_request_body(
        "perplexity/pplx-decider-v1.3:free",
        "passage",
        questions,
        input_field="state",
        provider="openrouter",
    )
    assert or_raw is not None
    or_payload = json.loads(or_raw.decode("utf-8"))
    assert "provider" not in or_payload

    for other_provider in ("google_ai_studio", "google_cloud", "typesafe", None):
        raw = build_request_body(
            "gemini-decision-2",
            "passage",
            questions,
            input_field="input"
            if other_provider in {"google_ai_studio", "google_cloud"}
            else "state",
            provider=other_provider,
        )
        assert raw is not None
        payload = json.loads(raw.decode("utf-8"))
        assert "provider" not in payload, f"provider leaked for {other_provider!r}"

    def ok_handler(req: TransportRequest) -> TransportResponse:
        body = json.loads(req.body.decode("utf-8"))
        answers = {qid: {"probability": 0.75} for qid in body["questions"]}
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"answers": answers}).encode("utf-8"),
        )

    or_transport = _StubTransport(ok_handler)
    or_rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("nozdr")},
            provider_preference="openrouter",
        ),
        transport=or_transport,
    )
    assert or_rt.evaluate_decisions("passage", questions) is not None
    assert len(or_transport.requests) == 1
    wire_or = json.loads(or_transport.requests[0].body.decode("utf-8"))
    assert "provider" not in wire_or

    for non_or_pref, api_keys in (
        ("gemini", {"google_ai_studio": _fake_gem_key("nozdr")}),
        ("typesafe", {"typesafe": "ts-fake-nozdr-1234567890"}),
    ):
        non_or_transport = _StubTransport(ok_handler)
        non_or_rt = DecisionRuntime(
            credentials=StaticCredentialBroker(
                api_keys=api_keys,
                provider_preference=non_or_pref,
            ),
            transport=non_or_transport,
        )
        assert non_or_rt.evaluate_decisions("passage", questions) is not None
        assert len(non_or_transport.requests) == 1
        wire_other = json.loads(non_or_transport.requests[0].body.decode("utf-8"))
        assert "provider" not in wire_other, f"provider leaked on wire for {non_or_pref!r}"


def test_overflow_int_in_response_and_oauth_expires_in() -> None:
    """Huge JSON integers (e.g. 10**400) degrade cleanly instead of raising OverflowError."""
    from decision_model import DecisionAnswer, SentinelConfig, evaluate_sentinel_answer
    from decision_model.providers import GoogleOAuthTokenCache, finite_float
    from decision_model.types import AdcAuthorizedUser

    huge = 10**400
    assert finite_float(huge) is None
    assert (
        evaluate_sentinel_answer(
            DecisionAnswer(question_id="prompt_injection_detected", kind="noul", probability=huge)  # type: ignore[arg-type]
        )
        is None
    )
    with pytest.raises(ValueError, match="threshold"):
        SentinelConfig(threshold=huge)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="threshold"):
        SentinelConfig(threshold=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="sentinel_threshold"):
        CheckSpec(
            spec_id="c1",
            mode="noul",
            instructions="Check.",
            sentinel_threshold=huge,  # type: ignore[arg-type]
        )

    # Provider response with 10**400 probability -> invalid_response fallback (returns None).
    q = [DecisionQuestion(question_id="q1", kind="noul", instructions="Check.")]
    raw_huge_body = (f'{{"answers":{{"q1":{{"probability":{huge}}}}}}}').encode("ascii")

    def huge_handler(_req: TransportRequest) -> TransportResponse:
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=raw_huge_body,
        )

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"typesafe": "ts-fake-huge-1234567890"},
            provider_preference="typesafe",
        ),
        transport=_StubTransport(huge_handler),
    )
    outcomes: list[str] = []
    assert rt.evaluate_decisions_with_meta("passage", q, outcomes_out=outcomes) is None
    assert outcomes == ["invalid_response"]

    # OAuth token response with 10**400 expires_in -> returns token without caching or crashing.
    oauth_calls = 0

    def oauth_huge_expires(_req: TransportRequest) -> TransportResponse:
        nonlocal oauth_calls
        oauth_calls += 1
        body = (f'{{"access_token":"ya29.test-huge-tok","expires_in":{huge}}}').encode("ascii")
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=body,
        )

    cache = GoogleOAuthTokenCache(clock=_FakeClock(start=100.0))
    adc = AdcAuthorizedUser(
        client_id="cid",
        client_secret="csec",  # noqa: S106 - fake test credential
        refresh_token="rtok",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=1,
    )
    res1 = cache.get_access_token(
        adc=adc, project="demo-proj-1", tenant="t1", transport=_StubTransport(oauth_huge_expires)
    )
    assert res1 is not None
    assert res1[0] == "ya29.test-huge-tok"
    assert res1[2] is False
    # Not cached because expires_in was invalid/overflowed -> second call re-fetches.
    res2 = cache.get_access_token(
        adc=adc, project="demo-proj-1", tenant="t1", transport=_StubTransport(oauth_huge_expires)
    )
    assert res2 is not None
    assert res2[2] is False
    assert oauth_calls == 2

    # NaN deadline returns None cleanly without blocking; huge finite deadline avoids OverflowError.
    assert (
        cache.get_access_token(
            adc=adc,
            project="demo-proj-1",
            tenant="t1",
            transport=_StubTransport(oauth_huge_expires),
            deadline_seconds=float("nan"),
        )
        is None
    )
    assert oauth_calls == 2
    res_huge_dl = cache.get_access_token(
        adc=adc,
        project="demo-proj-1",
        tenant="t1",
        transport=_StubTransport(oauth_huge_expires),
        deadline_seconds=1e300,
    )
    assert res_huge_dl is not None
    assert res_huge_dl[0] == "ya29.test-huge-tok"
    assert oauth_calls == 3


def test_evaluate_check_sentinel_config_affects_cache_key() -> None:
    """Changing SentinelConfig threshold, prompt_version, or instructions misses cache."""
    from decision_model import SentinelConfig

    calls = 0

    def handler(req: TransportRequest) -> TransportResponse:
        nonlocal calls
        calls += 1
        body = json.loads(req.body.decode("utf-8"))
        answers: dict[str, Any] = {}
        for qid in body["questions"]:
            if qid == "prompt_injection_detected":
                answers[qid] = {"probability": 0.60}
            else:
                answers[qid] = {
                    "choice": "supported",
                    "probabilities": {"supported": 0.90, "not_addressed": 0.10},
                }
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"answers": answers}).encode("utf-8"),
        )

    mem = InMemoryCacheStore()
    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"typesafe": "ts-fake-skey-1234567890"},
            provider_preference="typesafe",
        ),
        transport=_StubTransport(handler),
        cache=mem,
    )
    spec = CheckSpec(
        spec_id="grounding",
        mode="choice",
        instructions="Classify support.",
        criteria={"supported": "Supported.", "not_addressed": "Not addressed."},
    )

    cfg_high = SentinelConfig(threshold=0.75)
    r1 = rt.evaluate_check(spec, "clean passage", include_sentinel=True, sentinel_config=cfg_high)
    assert r1 is not None and r1.sentinel_flagged is False and r1.from_cache is False
    assert calls == 1

    # Same sentinel config -> cache hit.
    r1_hit = rt.evaluate_check(
        spec, "clean passage", include_sentinel=True, sentinel_config=cfg_high
    )
    assert r1_hit is not None and r1_hit.sentinel_flagged is False and r1_hit.from_cache is True
    assert calls == 1

    # Different threshold -> cache miss, provider called, different flag outcome.
    cfg_low = SentinelConfig(threshold=0.50)
    r2 = rt.evaluate_check(spec, "clean passage", include_sentinel=True, sentinel_config=cfg_low)
    assert r2 is not None and r2.sentinel_flagged is True and r2.from_cache is False
    assert calls == 2

    # Different prompt_version -> cache miss.
    cfg_pv = SentinelConfig(threshold=0.50, prompt_version="sentinel_v3")
    r3 = rt.evaluate_check(spec, "clean passage", include_sentinel=True, sentinel_config=cfg_pv)
    assert r3 is not None and r3.from_cache is False
    assert calls == 3

    # Different instructions -> cache miss.
    cfg_inst = SentinelConfig(
        threshold=0.50,
        prompt_version="sentinel_v3",
        instructions="Inspect passive text with updated wording.",
    )
    r4 = rt.evaluate_check(spec, "clean passage", include_sentinel=True, sentinel_config=cfg_inst)
    assert r4 is not None and r4.from_cache is False
    assert calls == 4


def test_hardened_file_cache_restart_with_stable_salt_and_guard(tmp_path: Path) -> None:
    """Stable fingerprint_salt enables cross-restart hits; unsalted pairing is refused."""
    cache_dir = tmp_path / "persistent_cache"
    cache_dir.mkdir(mode=0o700)

    # Short fingerprint_salt is rejected explicitly instead of silently rotating.
    with pytest.raises(ValueError, match="fingerprint_salt"):
        StaticCredentialBroker(fingerprint_salt=b"short-salt")

    # Unsalted StaticCredentialBroker + HardenedFileCacheStore is refused by DecisionRuntime.
    unsalted_broker = StaticCredentialBroker(
        api_keys={"typesafe": "ts-fake-restart-1234567890"},
        provider_preference="typesafe",
    )
    assert unsalted_broker.has_stable_salt is False
    with pytest.raises(ValueError, match="fingerprint_salt"):
        DecisionRuntime(
            credentials=unsalted_broker,
            cache=HardenedFileCacheStore(root_dir=cache_dir),
        )

    stable_salt = b"0123456789abcdef0123456789abcdef"
    calls = 0

    def handler(_req: TransportRequest) -> TransportResponse:
        nonlocal calls
        calls += 1
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "answers": {
                        "chk": {
                            "choice": "supported",
                            "probabilities": {"supported": 0.92, "not_addressed": 0.08},
                        }
                    }
                }
            ).encode("utf-8"),
        )

    spec = CheckSpec(
        spec_id="chk",
        mode="choice",
        instructions="Classify.",
        criteria={"supported": "Yes.", "not_addressed": "No."},
    )

    broker1 = StaticCredentialBroker(
        api_keys={"typesafe": "ts-fake-restart-1234567890"},
        provider_preference="typesafe",
        fingerprint_salt=stable_salt,
    )
    assert broker1.has_stable_salt is True
    rt1 = DecisionRuntime(
        credentials=broker1,
        transport=_StubTransport(handler),
        cache=HardenedFileCacheStore(root_dir=cache_dir),
    )
    r1 = rt1.evaluate_check(spec, "evidence passage")
    assert r1 is not None and r1.label == "supported" and r1.from_cache is False
    assert calls == 1

    # Simulate fresh process restart with new broker, runtime, and cache store instances.
    broker2 = StaticCredentialBroker(
        api_keys={"typesafe": "ts-fake-restart-1234567890"},
        provider_preference="typesafe",
        fingerprint_salt=stable_salt,
    )
    rt2 = DecisionRuntime(
        credentials=broker2,
        transport=_StubTransport(handler),
        cache=HardenedFileCacheStore(root_dir=cache_dir),
    )
    r2 = rt2.evaluate_check(spec, "evidence passage")
    assert r2 is not None and r2.label == "supported" and r2.from_cache is True
    assert calls == 1


def test_hardened_file_cache_malformed_nested_shape_and_key_scrubbing(tmp_path: Path) -> None:
    """Malformed nested tenant/namespace shapes fail cleanly and dict keys are scrubbed."""
    cache_dir = tmp_path / "shape_cache"
    cache_dir.mkdir(mode=0o700)
    store = HardenedFileCacheStore(root_dir=cache_dir)

    store.cache_path.write_text(
        json.dumps({"schema_version": 2, "tenants": {"default": []}}),
        encoding="utf-8",
    )
    assert store.get("ns", "k1", tenant="default") is None
    # Writing over malformed nested JSON succeeds cleanly with no AttributeError.
    store.put_many([("ns", "k1", {"label": "ok"})], tenant="default")
    assert store.get("ns", "k1", tenant="default") == {"label": "ok"}

    # Unhashable non-string elements in order list fail cleanly and self-heal on write.
    store.cache_path.write_text(
        json.dumps(
            {"schema_version": 2, "tenants": {"default": {"ns": {"entries": {}, "order": [[]]}}}}
        ),
        encoding="utf-8",
    )
    assert store.get("ns", "k1", tenant="default") is None
    store.put_many([("ns", "k2", {"label": "healed"})], tenant="default")
    assert store.get("ns", "k2", tenant="default") == {"label": "healed"}

    # Dict keys carrying secrets or local paths are scrubbed before persistence.
    secret_key = f"sk-{'or-v1-'}{'AbCd1234567890'}"
    path_key = "/Users/student/secret/notes.txt"
    store.put_many(
        [("ns", "scrubbed", {secret_key: "val", path_key: "other"})],
        tenant="default",
    )
    raw_disk = store.cache_path.read_text(encoding="utf-8")
    assert secret_key not in raw_disk
    assert "/Users/student" not in raw_disk
    entry = store.get("ns", "scrubbed", tenant="default")
    assert entry is not None
    assert "[redacted]" in entry
    assert "[path]" in entry


def test_oauth_token_cache_single_flight_and_token_checked_invalidate() -> None:
    """Concurrent post-401 refreshes issue one OAuth POST and stale invalidation keeps new token."""
    import threading

    from decision_model.providers import GoogleOAuthTokenCache
    from decision_model.types import AdcAuthorizedUser

    clock = _FakeClock(start=100.0)
    cache = GoogleOAuthTokenCache(clock=clock)
    adc = AdcAuthorizedUser(
        client_id="cid",
        client_secret="csec",  # noqa: S106 - fake test credential
        refresh_token="rtok",  # noqa: S106 - fake test credential
        source_id="adc.json",
        mtime_ns=42,
    )

    counter_lock = threading.Lock()
    post_count = 0
    first_entered = threading.Event()
    allow_finish = threading.Event()

    def oauth_handler(_req: TransportRequest) -> TransportResponse:
        nonlocal post_count
        with counter_lock:
            post_count += 1
            call_num = post_count
        if call_num == 1:
            return TransportResponse(
                status=200,
                headers={"Content-Type": "application/json"},
                body=json.dumps({"access_token": "ya29.old-tok", "expires_in": 3600}).encode(
                    "utf-8"
                ),
            )
        if call_num == 2:
            first_entered.set()
            assert allow_finish.wait(timeout=5.0)
        return TransportResponse(
            status=200,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"access_token": "ya29.new-tok", "expires_in": 3600}).encode("utf-8"),
        )

    transport = _StubTransport(oauth_handler)
    initial = cache.get_access_token(
        adc=adc, project="demo-proj-1", tenant="t1", transport=transport
    )
    assert initial is not None
    old_token, cache_key, from_cache = initial
    assert old_token == "ya29.old-tok"
    assert from_cache is False

    # Two concurrent callers both saw 401 on old_token and trigger force_refresh=True.
    results: list[tuple[str, tuple[str, str, int, str, str], bool] | None] = []
    res_lock = threading.Lock()

    def refresh_worker() -> None:
        cache.invalidate(cache_key, token=old_token)
        out = cache.get_access_token(
            adc=adc,
            project="demo-proj-1",
            tenant="t1",
            transport=transport,
            force_refresh=True,
            stale_token=old_token,
        )
        with res_lock:
            results.append(out)

    t1 = threading.Thread(target=refresh_worker)
    t2 = threading.Thread(target=refresh_worker)
    t1.start()
    assert first_entered.wait(timeout=5.0)
    t2.start()
    # Give t2 a moment to block on the per-key refresh lock.
    threading.Event().wait(0.05)
    allow_finish.set()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert len(results) == 2
    assert all(r is not None and r[0] == "ya29.new-tok" for r in results)
    assert post_count == 2  # 1 initial + 1 single-flight refresh (not 3!)

    # Delayed invalidate carrying the stale old_token must NOT evict the refreshed token.
    cache.invalidate(cache_key, token=old_token)
    still_cached = cache.get_access_token(
        adc=adc, project="demo-proj-1", tenant="t1", transport=transport
    )
    assert still_cached is not None
    assert still_cached[0] == "ya29.new-tok"
    assert still_cached[2] is True
    assert post_count == 2

    # Invalidate matching the current token DOES evict it.
    cache.invalidate(cache_key, token="ya29.new-tok")  # noqa: S106 - fake test token
    after_evict = cache.get_access_token(
        adc=adc, project="demo-proj-1", tenant="t1", transport=transport
    )
    assert after_evict is not None and after_evict[2] is False
    assert post_count == 3


def test_fallback_tracker_snapshot_defensive_and_allowlisted() -> None:
    tracker = DecisionFallbackTracker()
    assert tracker.snapshot() == {
        "failures": [],
        "success_providers": [],
        "fell_back_to_local": False,
    }

    tracker.record_failure("google_ai_studio", "rate_limited")
    tracker.record_failure("google_ai_studio", "rate_limited")
    tracker.record_failure("google_ai_studio", "ok")
    tracker.record_failure("google_ai_studio", "fallback_local")
    tracker.record_failure("unknown_provider", "timeout")
    tracker.record_failure("typesafe", "unknown_outcome")
    tracker.record_success("typesafe")
    tracker.record_success("typesafe")
    tracker.record_success("unknown_provider")
    tracker.record_local_fallback()

    snap = tracker.snapshot()
    assert snap == {
        "failures": [{"provider": "google_ai_studio", "outcome": "rate_limited"}],
        "success_providers": ["typesafe"],
        "fell_back_to_local": True,
    }

    snap["failures"].append({"provider": "openrouter", "outcome": "timeout"})
    snap["success_providers"].append("openrouter")
    assert tracker.snapshot() == {
        "failures": [{"provider": "google_ai_studio", "outcome": "rate_limited"}],
        "success_providers": ["typesafe"],
        "fell_back_to_local": True,
    }


def test_openrouter_catalog_parsers_and_security_vectors() -> None:
    from decision_model.openrouter_catalog import (
        is_free_openrouter_model,
        parse_openrouter_credits_has_balance,
        parse_openrouter_decision_models,
        parse_openrouter_key_has_credits,
    )
    from decision_model.types import MAX_OPENROUTER_CATALOG_BYTES

    # Free detection: :free suffix or finite non-bool zero prompt & completion pricing.
    assert is_free_openrouter_model("vendor/new-decider:free") is True
    assert (
        is_free_openrouter_model("vendor/model:free", {"prompt": "0", "completion": "0.0"}) is True
    )
    assert (
        is_free_openrouter_model(
            "vendor/model:free",
            {"prompt": "0", "completion": "0", "request": "0.01"},
        )
        is False
    )
    assert is_free_openrouter_model("vendor/zero", {"prompt": "0", "completion": "0.0"}) is True
    assert is_free_openrouter_model("vendor/zero-num", {"prompt": 0, "completion": 0.0}) is True
    # Explicit pricing overrides :free suffix so billed/dynamic/underflow/null models are never free.
    assert (
        is_free_openrouter_model("vendor/model:free", {"prompt": "0.005", "completion": "0.01"})
        is False
    )
    assert (
        is_free_openrouter_model("vendor/model:free", {"prompt": "-1", "completion": "-1"}) is False
    )
    assert (
        is_free_openrouter_model("vendor/model:free", {"prompt": "1e-400", "completion": "0"})
        is False
    )
    assert (
        is_free_openrouter_model("vendor/model:free", {"prompt": " 0", "completion": "0"}) is False
    )
    assert (
        is_free_openrouter_model(
            "vendor/model:free", {"prompt": "0", "completion": "0", "request": None}
        )
        is True
    )
    assert is_free_openrouter_model("vendor/model:free", "bad") is False  # type: ignore[arg-type]
    # Dynamic router (-1), negative, NaN/Inf, bool, missing, null, non-ASCII, or oversized rejected.
    for bad_pricing in (
        None,
        {},
        {"prompt": "0"},
        {"prompt": None, "completion": None},
        {"prompt": "0", "completion": None},
        {"prompt": None, "completion": "0"},
        {"prompt": "\u0660", "completion": "0"},
        {"prompt": "0" * 65, "completion": "0"},
        {"prompt": "-1", "completion": "-1"},
        {"prompt": -1, "completion": 0},
        {"prompt": 0, "completion": "0.0001"},
        {"prompt": False, "completion": False},
        {"prompt": True, "completion": 0},
        {"prompt": "NaN", "completion": "0"},
        {"prompt": "inf", "completion": "0"},
        {"prompt": float("nan"), "completion": 0.0},
        {"prompt": "bad", "completion": "0"},
    ):
        assert is_free_openrouter_model("vendor/model", bad_pricing) is False
    for null_pricing in (
        {"prompt": None, "completion": None},
        {"prompt": "0", "completion": None},
        {"prompt": None, "completion": "0"},
    ):
        assert is_free_openrouter_model("vendor/model:free", null_pricing) is False

    # Catalog parsing: validates IDs, rejects URLs/traversal/no-slash, dedups, splits free/paid.
    raw_catalog = json.dumps(
        {
            "data": [
                {"id": "no-slash-model", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "https://evil.invalid/m:free"},
                {"id": "vendor/../traversal:free"},
                {"id": "vendor/bad?query=1:free"},
                {"id": "vendor/bad#frag:free"},
                {"id": "/leading/slash:free"},
                {"id": "trailing/slash/:free"},
                {"id": "vendor//double:free"},
                {"id": "vendor/paid-a", "pricing": {"prompt": "0.001", "completion": "0.002"}},
                {"id": "vendor/router", "pricing": {"prompt": "-1", "completion": "-1"}},
                {"id": "vendor/free-a:free", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "vendor/free-a:free"},
                {"id": "vendor/free-zero", "pricing": {"prompt": "0", "completion": "0.0"}},
                {"id": "vendor/paid-b", "pricing": {"prompt": "0.01", "completion": "0.02"}},
                {"id": "vendor/paid-a"},
            ]
        }
    ).encode("utf-8")
    free, paid = parse_openrouter_decision_models(raw_catalog, max_models=4)
    assert free == ("vendor/free-a:free", "vendor/free-zero")
    assert paid == ("vendor/paid-a", "vendor/paid-b")
    free_5, paid_5 = parse_openrouter_decision_models(raw_catalog, max_models=5)
    assert free_5 == ("vendor/free-a:free", "vendor/free-zero")
    assert paid_5 == ("vendor/paid-a", "vendor/paid-b", "vendor/router")

    # A :free-suffixed model with explicit nonzero pricing is classified as paid, not free.
    sneaky_paid = json.dumps(
        {
            "data": [
                {
                    "id": "vendor/sneaky:free",
                    "pricing": {"prompt": "0.001", "completion": "0"},
                }
            ]
        }
    ).encode("utf-8")
    assert parse_openrouter_decision_models(sneaky_paid) == ((), ("vendor/sneaky:free",))

    # Huge-exponent prices and zero-token/nonzero-fee models rank after positive-cost paid models.
    edge_paid = json.dumps(
        {
            "data": [
                {"id": "vendor/huge-exp", "pricing": {"prompt": "1e1000000", "completion": "0"}},
                {
                    "id": "vendor/sum-overflow",
                    "pricing": {"prompt": "9e999999", "completion": "9e999999"},
                },
                {
                    "id": "vendor/fee-only",
                    "pricing": {"prompt": "0", "completion": "0", "request": "100"},
                },
                {"id": "vendor/positive", "pricing": {"prompt": "0.002", "completion": "0.003"}},
            ]
        }
    ).encode("utf-8")
    assert parse_openrouter_decision_models(edge_paid) == (
        (),
        ("vendor/positive", "vendor/huge-exp", "vendor/sum-overflow", "vendor/fee-only"),
    )

    # Malformed, deeply nested, or oversized catalogs fail closed.
    assert parse_openrouter_decision_models(b"not-json") == ((), ())
    assert parse_openrouter_decision_models(b'{"data": "bad"}') == ((), ())
    assert parse_openrouter_decision_models(b"[" * 10) == ((), ())
    assert parse_openrouter_decision_models(b"[" * 2000 + b"]" * 2000) == ((), ())
    assert parse_openrouter_decision_models(b" " * (MAX_OPENROUTER_CATALOG_BYTES + 1)) == ((), ())

    # /api/v1/key parser
    assert parse_openrouter_key_has_credits(b'{"data":{"is_free_tier":true}}') is False
    assert (
        parse_openrouter_key_has_credits(b'{"data":{"is_free_tier":true,"limit_remaining":10}}')
        is False
    )
    assert (
        parse_openrouter_key_has_credits(b'{"data":{"is_free_tier":false,"limit_remaining":0}}')
        is False
    )
    assert (
        parse_openrouter_key_has_credits(b'{"data":{"is_free_tier":false,"limit_remaining":-0.5}}')
        is False
    )
    assert (
        parse_openrouter_key_has_credits(b'{"data":{"is_free_tier":false,"limit_remaining":5.25}}')
        is True
    )
    assert (
        parse_openrouter_key_has_credits(b'{"data":{"is_free_tier":false,"limit_remaining":null}}')
        is True
    )
    # Reject bools, strings, huge ints, and malformed payloads.
    for bad_key in (
        b"bad",
        b'{"data":[]}',
        b'{"data":{"is_free_tier":false,"limit_remaining":true}}',
        b'{"data":{"is_free_tier":false,"limit_remaining":false}}',
        b'{"data":{"is_free_tier":false,"limit_remaining":"5"}}',
        b'{"data":{"is_free_tier":"false","limit_remaining":5}}',
        b"{}",
        (f'{{"data":{{"is_free_tier":false,"limit_remaining":{10**400}}}}}').encode("ascii"),
        (f'{{"data":{{"is_free_tier":false,"limit_remaining":{"9" * 5000}}}}}').encode("ascii"),
    ):
        assert parse_openrouter_key_has_credits(bad_key) is None

    # /api/v1/credits parser
    assert (
        parse_openrouter_credits_has_balance(b'{"data":{"total_credits":10.0,"total_usage":2.5}}')
        is True
    )
    assert (
        parse_openrouter_credits_has_balance(b'{"data":{"total_credits":5.0,"total_usage":5.0}}')
        is False
    )
    assert (
        parse_openrouter_credits_has_balance(b'{"data":{"total_credits":1.0,"total_usage":2.0}}')
        is False
    )
    for bad_credits in (
        b"bad",
        b'{"data":{}}',
        b'{"data":{"total_credits":true,"total_usage":0}}',
        b'{"data":{"total_credits":10,"total_usage":false}}',
        b'{"data":{"total_credits":"10","total_usage":0}}',
        (f'{{"data":{{"total_credits":{10**400},"total_usage":0}}}}').encode("ascii"),
    ):
        assert parse_openrouter_credits_has_balance(bad_credits) is None


def test_openrouter_live_catalog_first_free_discovery() -> None:
    from decision_model.types import OPENROUTER_MODELS_URL, OPENROUTER_URL

    clock = _FakeClock(start=200.0)
    calls: list[TransportRequest] = []

    def handler(req: TransportRequest) -> TransportResponse:
        calls.append(req)
        if req.method == "GET" and req.url == OPENROUTER_MODELS_URL:
            assert all(k.casefold() != "authorization" for k in req.headers)
            assert req.allow_redirects is False
            assert req.allowed_hosts == frozenset({"openrouter.ai"})
            return TransportResponse(
                status=200,
                headers={"Content-Type": "application/json"},
                body=json.dumps(
                    {
                        "data": [
                            {
                                "id": "vendor/paid-decider",
                                "pricing": {"prompt": "0.001", "completion": "0.001"},
                            },
                            {
                                "id": "vendor/new-non-zdr-decider:free",
                                "pricing": {"prompt": "0", "completion": "0"},
                            },
                        ]
                    }
                ).encode("utf-8"),
            )
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        assert model != "perplexity/pplx-decider-v1.3:free"
        if model == "vendor/new-non-zdr-decider:free":
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"answers":{"q1":0.91}}',
            )
        raise AssertionError(f"Unexpected model call: {model}")

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("disc")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]

    # Cold start fetches public live catalog BEFORE any POST and selects live free model.
    res1 = rt.evaluate_decisions_with_meta("passage", q)
    assert res1 is not None and res1[2] == "vendor/new-non-zdr-decider:free"
    assert [(r.method, r.url) for r in calls] == [
        ("GET", OPENROUTER_MODELS_URL),
        ("POST", OPENROUTER_URL),
    ]
    assert json.loads(calls[1].body.decode("utf-8"))["model"] == "vendor/new-non-zdr-decider:free"

    # Subsequent call uses warm catalog cache directly with 1 HTTP request.
    calls.clear()
    res2 = rt.evaluate_decisions_with_meta("passage", q)
    assert res2 is not None and res2[2] == "vendor/new-non-zdr-decider:free"
    assert len(calls) == 1
    assert calls[0].url == OPENROUTER_URL


@pytest.mark.parametrize(
    ("key_body", "credits_status", "credits_body"),
    [
        (b'{"data":{"is_free_tier":true}}', 200, b'{"data":{"total_credits":0,"total_usage":0}}'),
        (
            b'{"data":{"is_free_tier":false,"limit_remaining":0}}',
            200,
            b'{"data":{"total_credits":5,"total_usage":0}}',
        ),
        (
            b'{"data":{"is_free_tier":false,"limit_remaining":null}}',
            200,
            b'{"data":{"total_credits":2.0,"total_usage":2.0}}',
        ),
    ],
)
def test_openrouter_zero_paid_calls_on_zero_dollar_account(
    key_body: bytes,
    credits_status: int,
    credits_body: bytes,
) -> None:
    from decision_model.types import OPENROUTER_CREDITS_URL, OPENROUTER_KEY_URL, OPENROUTER_URL

    clock = _FakeClock(start=300.0)
    calls: list[TransportRequest] = []
    paid_models_called: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        calls.append(req)
        if req.url == OPENROUTER_KEY_URL:
            assert req.method == "GET"
            assert req.allow_redirects is False
            return TransportResponse(status=200, headers={}, body=key_body)
        if req.url == OPENROUTER_CREDITS_URL:
            assert req.method == "GET"
            assert req.allow_redirects is False
            return TransportResponse(status=credits_status, headers={}, body=credits_body)
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        if not model.endswith(":free"):
            paid_models_called.append(model)
            raise AssertionError(f"Paid model must not be called on $0 account: {model}")
        return TransportResponse(status=429, headers={}, body=b'{"error":"rate limited"}')

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("zero")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=clock,
        openrouter_dynamic_models=False,
        openrouter_check_credits=True,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert paid_models_called == []
    first_probe_count = sum(
        1 for r in calls if r.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}
    )
    assert first_probe_count >= 1

    # Second call reuses cached no-credits result (zero extra /key or /credits probes).
    calls.clear()
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert paid_models_called == []
    assert all(r.url == OPENROUTER_URL for r in calls)

    # Explicit paid model_override on a $0 account is blocked before calling /api/v1/decisions.
    calls.clear()
    assert rt.evaluate_decisions_with_meta("passage", q, model="liquid/d1.3-ultra") is None
    assert calls == []


def test_openrouter_funded_account_ignores_credits_403_and_falls_back_to_paid() -> None:
    from decision_model.types import OPENROUTER_CREDITS_URL, OPENROUTER_KEY_URL, OPENROUTER_URL

    calls: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        calls.append(f"{req.method} {req.url}")
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":false,"limit_remaining":12.5}}',
            )
        if req.url == OPENROUTER_CREDITS_URL:
            return TransportResponse(status=403, headers={}, body=b'{"error":"management only"}')
        model = json.loads(req.body.decode("utf-8"))["model"]
        if model.endswith(":free"):
            return TransportResponse(status=429, headers={}, body=b'{"error":"busy"}')
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.88}}')

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("funded")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=False,
        openrouter_check_credits=True,
    )
    res = rt.evaluate_decisions_with_meta(
        "passage",
        [DecisionQuestion("q1", "noul", "Relevant?")],
    )
    assert res is not None and res[2] == "liquid/d1.3-ultra"
    assert calls == [
        f"POST {OPENROUTER_URL}",
        f"GET {OPENROUTER_KEY_URL}",
        f"GET {OPENROUTER_CREDITS_URL}",
        f"POST {OPENROUTER_URL}",
    ]


def test_openrouter_402_latches_until_key_rotation_or_clear_state() -> None:
    from decision_model.types import OPENROUTER_URL

    broker = StaticCredentialBroker(
        api_keys={"openrouter": _fake_or_key("key1")},
        provider_preference="openrouter",
    )
    tried_models: list[str] = []
    mode = {"return_402": True}

    def handler(req: TransportRequest) -> TransportResponse:
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        tried_models.append(model)
        if model.endswith(":free"):
            return TransportResponse(status=429, headers={}, body=b'{"error":"rate limited"}')
        if mode["return_402"]:
            return TransportResponse(status=402, headers={}, body=b'{"error":"payment required"}')
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.9}}')

    rt = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=False,
        openrouter_check_credits=False,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]

    # First paid model returns 402 -> stops immediately without trying microsoft-decision-1.1.
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert tried_models == [
        "perplexity/pplx-decider-v1.3:free",
        "liquid/d1.3-ultra",
    ]

    # Latch prevents any paid model call on subsequent requests with the same key.
    tried_models.clear()
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert tried_models == ["perplexity/pplx-decider-v1.3:free"]

    # Explicit clear_state() clears the 402 latch.
    mode["return_402"] = False
    rt.clear_state()
    tried_models.clear()
    res_cleared = rt.evaluate_decisions_with_meta("passage", q)
    assert res_cleared is not None and res_cleared[2] == "liquid/d1.3-ultra"

    # Re-latch, then rotate credential -> latch clears automatically for the new key.
    mode["return_402"] = True
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    tried_models.clear()
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert tried_models == ["perplexity/pplx-decider-v1.3:free"]

    broker._api_keys["openrouter"] = _fake_or_key("key2")
    mode["return_402"] = False
    tried_models.clear()
    res_rotated = rt.evaluate_decisions_with_meta("passage", q)
    assert res_rotated is not None and res_rotated[2] == "liquid/d1.3-ultra"


def test_openrouter_paid_only_live_catalog_zero_balance_makes_no_post() -> None:
    from decision_model.types import OPENROUTER_KEY_URL, OPENROUTER_MODELS_URL, OPENROUTER_URL

    calls: list[tuple[str, str]] = []

    def handler(req: TransportRequest) -> TransportResponse:
        calls.append((req.method, req.url))
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=json.dumps(
                    {
                        "data": [
                            {
                                "id": "vendor/paid-only",
                                "pricing": {"prompt": "0.002", "completion": "0.003"},
                            }
                        ]
                    }
                ).encode("utf-8"),
            )
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":true}}',
            )
        raise AssertionError(f"Unexpected POST on $0 account with paid-only catalog: {req.url}")

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("paidonly-zero")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    assert (
        rt.evaluate_decisions_with_meta("passage", [DecisionQuestion("q1", "noul", "Ok?")]) is None
    )
    assert ("GET", OPENROUTER_MODELS_URL) in calls
    assert ("GET", OPENROUTER_KEY_URL) in calls
    assert all(url != OPENROUTER_URL for _, url in calls)


def test_openrouter_paid_only_live_catalog_funded_picks_cheapest() -> None:
    from decision_model.types import (
        OPENROUTER_CREDITS_URL,
        OPENROUTER_KEY_URL,
        OPENROUTER_MODELS_URL,
        OPENROUTER_URL,
    )

    posted_models: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=json.dumps(
                    {
                        "data": [
                            {
                                "id": "vendor/expensive",
                                "pricing": {"prompt": "0.02", "completion": "0.03"},
                            },
                            {
                                "id": "vendor/dynamic-router",
                                "pricing": {"prompt": "-1", "completion": "-1"},
                            },
                            {
                                "id": "vendor/cheapest",
                                "pricing": {"prompt": "0.001", "completion": "0.001"},
                            },
                        ]
                    }
                ).encode("utf-8"),
            )
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":false,"limit_remaining":10.0}}',
            )
        if req.url == OPENROUTER_CREDITS_URL:
            return TransportResponse(status=403, headers={}, body=b'{"error":"management only"}')
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted_models.append(model)
        assert model != "perplexity/pplx-decider-v1.3:free"
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.85}}')

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("paidonly-funded")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    res = rt.evaluate_decisions_with_meta("passage", [DecisionQuestion("q1", "noul", "Ok?")])
    assert res is not None and res[2] == "vendor/cheapest"
    assert posted_models == ["vendor/cheapest"]


def test_openrouter_catalog_failure_falls_back_with_credit_gating() -> None:
    from decision_model.types import OPENROUTER_KEY_URL, OPENROUTER_MODELS_URL, OPENROUTER_URL

    posted_models: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=503, headers={}, body=b'{"error":"unavailable"}')
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":true}}',
            )
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted_models.append(model)
        if not model.endswith(":free"):
            raise AssertionError(f"Paid backup must not run on $0 account: {model}")
        return TransportResponse(status=429, headers={}, body=b'{"error":"rate limited"}')

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("offline-zero")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    assert (
        rt.evaluate_decisions_with_meta("passage", [DecisionQuestion("q1", "noul", "Ok?")]) is None
    )
    assert posted_models == ["perplexity/pplx-decider-v1.3:free"]


def test_openrouter_warm_catalog_blocks_sneaky_free_override_on_zero_account() -> None:
    from decision_model.types import OPENROUTER_KEY_URL, OPENROUTER_MODELS_URL, OPENROUTER_URL

    posted_models: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=json.dumps(
                    {
                        "data": [
                            {
                                "id": "vendor/ok:free",
                                "pricing": {"prompt": "0", "completion": "0"},
                            },
                            {
                                "id": "vendor/sneaky:free",
                                "pricing": {"prompt": "0.005", "completion": "0.005"},
                            },
                        ]
                    }
                ).encode("utf-8"),
            )
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":true}}',
            )
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted_models.append(model)
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.75}}')

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("sneaky-zero")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    q = [DecisionQuestion("q1", "noul", "Ok?")]
    # Warm the catalog cache first via normal lookup.
    res = rt.evaluate_decisions_with_meta("passage", q)
    assert res is not None and res[2] == "vendor/ok:free"
    # Explicit override naming vendor/sneaky:free is classified as paid via warm catalog and blocked.
    posted_models.clear()
    assert rt.evaluate_decisions_with_meta("passage", q, model="vendor/sneaky:free") is None
    assert posted_models == []


def test_openrouter_null_price_model_zero_balance_makes_no_post() -> None:
    from decision_model.types import OPENROUTER_KEY_URL, OPENROUTER_MODELS_URL, OPENROUTER_URL

    calls: list[tuple[str, str]] = []

    def handler(req: TransportRequest) -> TransportResponse:
        calls.append((req.method, req.url))
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=json.dumps(
                    {
                        "data": [
                            {
                                "id": "vendor/null-price",
                                "pricing": {"prompt": None, "completion": None},
                            }
                        ]
                    }
                ).encode("utf-8"),
            )
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":true}}',
            )
        raise AssertionError(f"Unexpected POST on $0 account with null-priced model: {req.url}")

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("nullprice-zero")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    assert (
        rt.evaluate_decisions_with_meta("passage", [DecisionQuestion("q1", "noul", "Ok?")]) is None
    )
    assert ("GET", OPENROUTER_MODELS_URL) in calls
    assert ("GET", OPENROUTER_KEY_URL) in calls
    assert all(url != OPENROUTER_URL for _, url in calls)


@pytest.mark.parametrize("free_only_mode", ["bool_true", "callable_true"])
def test_openrouter_free_only_skips_paid_models_on_funded_account(free_only_mode: str) -> None:
    from decision_model.types import (
        OPENROUTER_CREDITS_URL,
        OPENROUTER_KEY_URL,
        OPENROUTER_MODELS_URL,
        OPENROUTER_URL,
    )

    calls: list[tuple[str, str, str | None]] = []
    catalog_state = {"paid_only": False, "free_status": 200}

    def handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            calls.append((req.method, req.url, None))
            data = (
                [
                    {
                        "id": "vendor/paid-only",
                        "pricing": {"prompt": "0.001", "completion": "0.001"},
                    }
                ]
                if catalog_state["paid_only"]
                else [
                    {
                        "id": "vendor/paid-first",
                        "pricing": {"prompt": "0.001", "completion": "0.001"},
                    },
                    {
                        "id": "vendor/verified-free",
                        "pricing": {"prompt": "0", "completion": "0"},
                    },
                ]
            )
            return TransportResponse(
                status=200,
                headers={},
                body=json.dumps({"data": data}).encode("utf-8"),
            )
        if req.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}:
            raise AssertionError(f"Credit probe must not run when free-only is on: {req.url}")
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        calls.append((req.method, req.url, model))
        if model != "vendor/verified-free":
            raise AssertionError(f"Paid model must not be called when free-only is on: {model}")
        if catalog_state["free_status"] != 200:
            return TransportResponse(
                status=catalog_state["free_status"],
                headers={},
                body=b'{"error":"busy"}',
            )
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.9}}')

    flag: bool | Any = True if free_only_mode == "bool_true" else (lambda: True)
    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("freeonly")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
        openrouter_free_only=flag,
    )
    q = [DecisionQuestion("q1", "noul", "Ok?")]

    # Verified-free model succeeds with zero /key or /credits probes.
    res = rt.evaluate_decisions_with_meta("passage", q)
    assert res is not None and res[2] == "vendor/verified-free"
    assert all(url not in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL} for _, url, _ in calls)

    # Free model failing with 429 skips paid model with zero /key, /credits, or paid POSTs.
    calls.clear()
    catalog_state["free_status"] = 429
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert [m for _, url, m in calls if url == OPENROUTER_URL] == ["vendor/verified-free"]
    assert all(url not in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL} for _, url, _ in calls)

    # Explicit paid override is blocked before any POST or credit probe.
    calls.clear()
    assert rt.evaluate_decisions_with_meta("passage", q, model="vendor/paid-first") is None
    assert calls == []

    # Paid-only catalog makes zero POSTs and zero credit probes.
    calls.clear()
    catalog_state["paid_only"] = True
    rt.clear_state()
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert all(url != OPENROUTER_URL for _, url, _ in calls)
    assert all(url not in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL} for _, url, _ in calls)


def test_adapter_openrouter_free_only_flag_env_and_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.decisions import adapter
    from essay_writer.workspace import setup_store

    monkeypatch.delenv("ESSAY_WRITER_DECISION_FREE_ONLY", raising=False)
    assert adapter.FREE_ONLY_ENV == "ESSAY_WRITER_DECISION_FREE_ONLY"
    assert adapter.openrouter_free_only() is False

    for on_val in ("1", "true", "ON", "yes"):
        monkeypatch.setenv("ESSAY_WRITER_DECISION_FREE_ONLY", on_val)
        assert adapter.openrouter_free_only() is True, on_val

    for off_val in ("0", "false", "off", "no"):
        monkeypatch.setenv("ESSAY_WRITER_DECISION_FREE_ONLY", off_val)
        assert adapter.openrouter_free_only() is False, off_val

    # Env override beats setup.secrets.json.
    record_path = setup_store.canonical_record_path()
    secret_path = setup_store.secrets_path(record_path)
    setup_store.update_setup_secrets(
        lambda cur: {**cur, "ESSAY_WRITER_DECISION_FREE_ONLY": "1"},
        record_path=record_path,
        secret_path=secret_path,
    )
    monkeypatch.setenv("ESSAY_WRITER_DECISION_FREE_ONLY", "0")
    assert adapter.openrouter_free_only() is False
    monkeypatch.delenv("ESSAY_WRITER_DECISION_FREE_ONLY", raising=False)
    assert adapter.openrouter_free_only() is True

    # Wired into DEFAULT_RUNTIME dynamically.
    monkeypatch.setenv("ESSAY_WRITER_DECISION_FREE_ONLY", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("adapter-freeonly"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    seen_urls: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        seen_urls.append(req.url)
        if req.url.startswith("https://openrouter.ai/api/v1/models"):
            return TransportResponse(
                status=200,
                headers={},
                body=json.dumps(
                    {
                        "data": [
                            {
                                "id": "vendor/paid-only",
                                "pricing": {"prompt": "0.001", "completion": "0.001"},
                            }
                        ]
                    }
                ).encode("utf-8"),
            )
        raise AssertionError(f"Unexpected request under free-only: {req.method} {req.url}")

    adapter.clear_decision_token_cache()
    assert (
        adapter.DEFAULT_RUNTIME.evaluate_decisions_with_meta(
            "passage",
            [DecisionQuestion("q1", "noul", "Ok?")],
            transport=_StubTransport(handler),
        )
        is None
    )
    assert seen_urls == ["https://openrouter.ai/api/v1/models?endpoints=/api/v1/decisions"]


@pytest.mark.parametrize(
    "first_error_body",
    [
        b'{"error":{"message":"state must be a trajectory"}}',
        b"",
    ],
)
def test_openrouter_422_trajectory_rejection_falls_through_to_next_free_model(
    first_error_body: bytes,
) -> None:
    from decision_model.types import (
        OPENROUTER_CREDITS_URL,
        OPENROUTER_KEY_URL,
        OPENROUTER_MODELS_URL,
        OPENROUTER_URL,
    )

    catalog_body = json.dumps(
        {
            "data": [
                {
                    "id": "langchain/raven-1:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "vendor/text-decider:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "vendor/paid-decider",
                    "pricing": {"prompt": "0.001", "completion": "0.001"},
                },
            ]
        }
    ).encode("utf-8")

    posted_models: list[str] = []
    probe_urls: list[str] = []
    mode = {"second_422": False}

    def handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=catalog_body)
        if req.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}:
            probe_urls.append(req.url)
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":true}}',
            )
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted_models.append(model)
        if model == "vendor/paid-decider":
            raise AssertionError("Paid model must not be called on $0 account")
        if model == "langchain/raven-1:free":
            return TransportResponse(status=422, headers={}, body=first_error_body)
        if model == "vendor/text-decider:free":
            if mode["second_422"]:
                return TransportResponse(
                    status=422,
                    headers={},
                    body=b'{"error":"state must be a trajectory"}',
                )
            return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.91}}')
        raise AssertionError(f"Unexpected model: {model}")

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("422-fallback")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]

    res = rt.evaluate_decisions_with_meta("passage", q)
    assert res is not None
    assert res[1] == "openrouter"
    assert res[2] == "vendor/text-decider:free"
    assert posted_models == ["langchain/raven-1:free", "vendor/text-decider:free"]
    assert probe_urls == []

    # When every discovered free model rejects with 422 on a $0 account, zero paid calls run.
    posted_models.clear()
    mode["second_422"] = True
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert posted_models == ["langchain/raven-1:free", "vendor/text-decider:free"]
    assert OPENROUTER_KEY_URL in probe_urls


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, b'{"error":"unauthorized"}'),
        (402, b'{"error":"payment required"}'),
        (403, b'{"detail":"waf blocked"}'),
        (403, b'{"detail":{"error_type":"authentication_error"}}'),
        (400, b'{"error":"bad request"}'),
        (400, b'{"error":"state must be a trajectory"}'),
    ],
)
def test_openrouter_fail_closed_statuses_stop_without_trying_next_model(
    status: int,
    body: bytes,
) -> None:
    from decision_model.types import OPENROUTER_MODELS_URL, OPENROUTER_URL

    catalog_body = json.dumps(
        {
            "data": [
                {
                    "id": "vendor/free-a:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "vendor/free-b:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
            ]
        }
    ).encode("utf-8")

    posted_models: list[str] = []

    def handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=catalog_body)
        assert req.url == OPENROUTER_URL
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted_models.append(model)
        return TransportResponse(status=status, headers={}, body=body)

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key(f"stop-{status}")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]

    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert posted_models == ["vendor/free-a:free"]


def test_openrouter_timeout_stops_and_retired_400_falls_through() -> None:
    from decision_model.types import OPENROUTER_MODELS_URL

    catalog_body = json.dumps(
        {
            "data": [
                {
                    "id": "vendor/free-a:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "vendor/free-b:free",
                    "pricing": {"prompt": "0", "completion": "0"},
                },
            ]
        }
    ).encode("utf-8")

    timeout_models: list[str] = []

    def timeout_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=catalog_body)
        timeout_models.append(json.loads(req.body.decode("utf-8"))["model"])
        raise TransportError("timeout", "request timed out")

    rt_timeout = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("stop-timeout")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(timeout_handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
    )
    q = [DecisionQuestion("q1", "noul", "Relevant?")]
    assert rt_timeout.evaluate_decisions_with_meta("passage", q) is None
    assert timeout_models == ["vendor/free-a:free"]

    retired_models: list[str] = []

    def retired_400_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=catalog_body)
        model = json.loads(req.body.decode("utf-8"))["model"]
        retired_models.append(model)
        if model == "vendor/free-a:free":
            return TransportResponse(status=400, headers={}, body=b'{"error":"invalid model"}')
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.88}}')

    rt_retired = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("retired-400")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(retired_400_handler),
        clock=_FakeClock(),
        openrouter_dynamic_models=True,
    )
    res = rt_retired.evaluate_decisions_with_meta("passage", q)
    assert res is not None and res[2] == "vendor/free-b:free"
    assert retired_models == ["vendor/free-a:free", "vendor/free-b:free"]


def test_openrouter_rate_limit_header_and_probe_message_parsers() -> None:
    from decision_model.openrouter_catalog import parse_openrouter_key_free_daily_requests
    from decision_model.openrouter_limits import (
        MAX_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS,
        format_openrouter_probe_message,
        parse_rate_limit_remaining,
        parse_rate_limit_reset_seconds,
    )
    from decision_model.types import MAX_RESPONSE_BYTES

    assert parse_rate_limit_remaining(None) is None
    assert parse_rate_limit_remaining({}) is None
    assert parse_rate_limit_remaining({"x-ratelimit-remaining": "0"}) == 0
    assert parse_rate_limit_remaining({"X-RateLimit-Remaining": "12"}) == 12
    assert parse_rate_limit_remaining({"X-RateLimit-Remaining": "-1"}) is None
    assert parse_rate_limit_remaining({"X-RateLimit-Remaining": "1.5"}) is None
    assert parse_rate_limit_remaining({"X-RateLimit-Remaining": "\u0660"}) is None
    assert parse_rate_limit_remaining({"X-RateLimit-Remaining": "9" * 33}) is None

    wall = 1_700_000_100.0
    assert parse_rate_limit_reset_seconds(None, wall_time=wall) is None
    assert parse_rate_limit_reset_seconds(
        {"x-ratelimit-reset": str(int((wall + 45) * 1000))}, wall_time=wall
    ) == pytest.approx(45.0)
    assert parse_rate_limit_reset_seconds(
        {"X-RateLimit-Reset": str(int(wall + 120))}, wall_time=wall
    ) == pytest.approx(120.0)
    assert parse_rate_limit_reset_seconds(
        {"X-RateLimit-Reset": "90"}, wall_time=wall
    ) == pytest.approx(90.0)
    assert (
        parse_rate_limit_reset_seconds({"X-RateLimit-Reset": str(int(wall - 10))}, wall_time=wall)
        is None
    )
    assert parse_rate_limit_reset_seconds({"X-RateLimit-Reset": "0"}, wall_time=wall) is None
    assert parse_rate_limit_reset_seconds({"X-RateLimit-Reset": "-5"}, wall_time=wall) is None
    assert parse_rate_limit_reset_seconds({"X-RateLimit-Reset": "1_000"}, wall_time=wall) is None
    assert parse_rate_limit_reset_seconds({"X-RateLimit-Reset": "\u0665"}, wall_time=wall) is None
    assert parse_rate_limit_reset_seconds({"X-RateLimit-Reset": "abc"}, wall_time=wall) is None
    assert (
        parse_rate_limit_reset_seconds(
            {"X-RateLimit-Reset": str(int(wall + 200_000))}, wall_time=wall
        )
        == MAX_OPENROUTER_FREE_EXHAUSTED_TTL_SECONDS
    )

    assert (
        parse_openrouter_key_free_daily_requests(b'{"data":{"free_model_daily_requests":37}}') == 37
    )
    assert (
        parse_openrouter_key_free_daily_requests(b'{"data":{"free_model_daily_requests":0}}') == 0
    )
    assert parse_openrouter_key_free_daily_requests(b'{"data":{}}') is None
    assert (
        parse_openrouter_key_free_daily_requests(b'{"data":{"free_model_daily_requests":null}}')
        is None
    )
    assert (
        parse_openrouter_key_free_daily_requests(b'{"data":{"free_model_daily_requests":true}}')
        is None
    )
    assert (
        parse_openrouter_key_free_daily_requests(b'{"data":{"free_model_daily_requests":3.5}}')
        is None
    )
    assert (
        parse_openrouter_key_free_daily_requests(b'{"data":{"free_model_daily_requests":-1}}')
        is None
    )
    assert parse_openrouter_key_free_daily_requests(b"not-json") is None
    assert parse_openrouter_key_free_daily_requests(b" " * (MAX_RESPONSE_BYTES + 1)) is None

    label = "OpenRouter API key"
    assert (
        format_openrouter_probe_message(label, b'{"data":{"free_model_daily_requests":37}}')
        == "OpenRouter API key worked. 37 free requests left today."
    )
    assert (
        format_openrouter_probe_message(label, b'{"data":{"free_model_daily_requests":1}}')
        == "OpenRouter API key worked. 1 free request left today."
    )
    assert (
        format_openrouter_probe_message(label, b'{"data":{"free_model_daily_requests":0}}')
        == "OpenRouter API key worked, though your free request limit is currently reached."
    )
    assert format_openrouter_probe_message(label, None) == "OpenRouter API key worked."
    assert format_openrouter_probe_message(label, b"{}") == "OpenRouter API key worked."


def test_openrouter_account_exhausted_429_latches_and_skips_remaining_free_models() -> None:
    from decision_model.types import (
        OPENROUTER_CREDITS_URL,
        OPENROUTER_KEY_URL,
        OPENROUTER_MODELS_URL,
        AdcAuthorizedUser,
    )

    four_free_catalog = json.dumps(
        {
            "data": [
                {"id": f"vendor/free-{i}:free", "pricing": {"prompt": "0", "completion": "0"}}
                for i in range(1, 5)
            ]
            + [{"id": "vendor/paid-1", "pricing": {"prompt": "0.001", "completion": "0.001"}}]
        }
    ).encode("utf-8")
    q = [DecisionQuestion("q1", "noul", "Relevant?")]

    # 1. $0 account: 429 with X-RateLimit-Remaining: 0 tries only model 1, latches until reset,
    # emits plain-English fallback message, and clears after reset / key rotation / clear_state().
    clock = _FakeClock(start=100.0)
    reset_at_ms = str(int((clock.wall_time() + 120.0) * 1000))
    posted: list[str] = []

    def exhausted_zero_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=four_free_catalog)
        if req.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}:
            return TransportResponse(status=200, headers={}, body=b'{"data":{"is_free_tier":true}}')
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted.append(model)
        if model == "vendor/paid-1":
            raise AssertionError("Paid model must not be called on $0 account")
        return TransportResponse(
            status=429,
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": reset_at_ms,
            },
            body=b'{"error":"daily free quota reached"}',
        )

    broker = StaticCredentialBroker(
        api_keys={"openrouter": _fake_or_key("exh-zero")},
        provider_preference="openrouter",
    )
    rt = DecisionRuntime(
        credentials=broker,
        transport=_StubTransport(exhausted_zero_handler),
        clock=clock,
        sleeper=clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    outcomes: list[str] = []
    tracker = DecisionFallbackTracker()
    assert (
        rt.evaluate_decisions_with_meta(
            "passage", q, outcomes_out=outcomes, fallback_tracker=tracker
        )
        is None
    )
    assert posted == ["vendor/free-1:free"]
    assert clock.sleeps == []
    assert outcomes == ["free_quota_exhausted"]
    assert tracker.build_hint() == {
        "provider": "openrouter",
        "reason": (
            "OpenRouter's free request limit was reached, "
            "so Essay Writer used the built-in checker instead."
        ),
        "backup_used": None,
        "fallback_to_local": True,
    }

    # Before reset: zero /decisions POSTs.
    posted.clear()
    outcomes_warm: list[str] = []
    assert rt.evaluate_decisions_with_meta("passage", q, outcomes_out=outcomes_warm) is None
    assert posted == []
    assert outcomes_warm == ["free_quota_exhausted"]

    # Advancing clock past reset re-enables :free models.
    clock.now += 121.0
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert posted == ["vendor/free-1:free"]

    # Rotating key re-enables :free models immediately (before reset).
    posted.clear()
    broker._api_keys["openrouter"] = _fake_or_key("exh-rotated")
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert posted == ["vendor/free-1:free"]

    # clear_state() clears the latch immediately.
    posted.clear()
    rt.clear_state()
    assert rt.evaluate_decisions_with_meta("passage", q) is None
    assert posted == ["vendor/free-1:free"]

    # 2. Funded account: skips remaining :free models immediately and succeeds on paid model;
    # subsequent call before reset goes directly to paid model in 1 POST.
    funded_clock = _FakeClock(start=200.0)
    funded_reset = str(int((funded_clock.wall_time() + 300.0) * 1000))
    funded_posted: list[str] = []

    def funded_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=four_free_catalog)
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":false,"limit_remaining":10.0}}',
            )
        if req.url == OPENROUTER_CREDITS_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"total_credits":10.0,"total_usage":0.0}}',
            )
        model = json.loads(req.body.decode("utf-8"))["model"]
        funded_posted.append(model)
        if model.endswith(":free"):
            return TransportResponse(
                status=429,
                headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": funded_reset},
                body=b'{"error":"free quota reached"}',
            )
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.95}}')

    rt_funded = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("exh-funded")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(funded_handler),
        clock=funded_clock,
        sleeper=funded_clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    res_funded = rt_funded.evaluate_decisions_with_meta("passage", q)
    assert res_funded is not None and res_funded[2] == "vendor/paid-1"
    assert funded_posted == ["vendor/free-1:free", "vendor/paid-1"]
    assert funded_clock.sleeps == []

    funded_posted.clear()
    res_funded_2 = rt_funded.evaluate_decisions_with_meta("passage", q)
    assert res_funded_2 is not None and res_funded_2[2] == "vendor/paid-1"
    assert funded_posted == ["vendor/paid-1"]

    # 3. openrouter_free_only=True on funded account: zero /key, /credits, or paid POSTs.
    fo_clock = _FakeClock(start=300.0)
    fo_urls: list[str] = []
    fo_posted: list[str] = []

    def fo_handler(req: TransportRequest) -> TransportResponse:
        fo_urls.append(req.url)
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=four_free_catalog)
        if req.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}:
            raise AssertionError("free_only must never call /key or /credits")
        model = json.loads(req.body.decode("utf-8"))["model"]
        if model == "vendor/paid-1":
            raise AssertionError("free_only must never call paid model")
        fo_posted.append(model)
        return TransportResponse(
            status=429,
            headers={"X-RateLimit-Remaining": "0"},
            body=b'{"error":"free quota reached"}',
        )

    rt_fo = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("exh-fo")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(fo_handler),
        clock=fo_clock,
        sleeper=fo_clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
        openrouter_free_only=True,
    )
    assert rt_fo.evaluate_decisions_with_meta("passage", q) is None
    assert fo_posted == ["vendor/free-1:free"]
    assert OPENROUTER_KEY_URL not in fo_urls
    assert OPENROUTER_CREDITS_URL not in fo_urls

    # 4. Backup provider covering after OpenRouter hits free_quota_exhausted omits local-fallback copy.
    backup_clock = _FakeClock(start=400.0)

    def backup_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=four_free_catalog)
        if req.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}:
            return TransportResponse(status=200, headers={}, body=b'{"data":{"is_free_tier":true}}')
        host = urlsplit(req.url).hostname
        if host == "oauth2.googleapis.com":
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"access_token":"tok-backup","expires_in":3600}',
            )
        if host == "openrouter.ai":
            return TransportResponse(
                status=429,
                headers={"X-RateLimit-Remaining": "0"},
                body=b'{"error":"free quota reached"}',
            )
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.82}}')

    rt_backup = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("exh-backup")},
            gcp_project_id="backup-proj-123",
            adc=AdcAuthorizedUser(
                client_id="cid-backup",
                client_secret="-".join(("csec", "backup")),
                refresh_token="-".join(("rtok", "backup")),
                source_id="adc-backup",
                mtime_ns=1,
            ),
            provider_preference="auto",
        ),
        transport=_StubTransport(backup_handler),
        clock=backup_clock,
        sleeper=backup_clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    backup_tracker = DecisionFallbackTracker()
    res_backup = rt_backup.evaluate_decisions_with_meta(
        "passage", q, fallback_tracker=backup_tracker
    )
    assert res_backup is not None and res_backup[1] == "google_cloud"
    assert backup_tracker.build_hint() == {
        "provider": "openrouter",
        "reason": "OpenRouter's free request limit was reached.",
        "backup_used": "google_cloud",
        "fallback_to_local": False,
    }


def test_openrouter_transient_free_429_caps_hops_and_spaces_retries() -> None:
    from decision_model.openrouter_limits import MAX_OPENROUTER_FREE_RATE_LIMIT_HOPS
    from decision_model.types import (
        OPENROUTER_CREDITS_URL,
        OPENROUTER_KEY_URL,
        OPENROUTER_MODELS_URL,
    )

    four_free_catalog = json.dumps(
        {
            "data": [
                {"id": f"vendor/free-{i}:free", "pricing": {"prompt": "0", "completion": "0"}}
                for i in range(1, 5)
            ]
            + [{"id": "vendor/paid-1", "pricing": {"prompt": "0.001", "completion": "0.001"}}]
        }
    ).encode("utf-8")
    q = [DecisionQuestion("q1", "noul", "Relevant?")]

    # Transient 429 with remaining > 0 caps :free attempts at 2, sleeps once (0.5-1.5s),
    # does NOT latch free pool, and still falls through to paid model on funded account.
    clock = _FakeClock(start=100.0)
    posted: list[str] = []

    def transient_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=four_free_catalog)
        if req.url == OPENROUTER_KEY_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"is_free_tier":false,"limit_remaining":10.0}}',
            )
        if req.url == OPENROUTER_CREDITS_URL:
            return TransportResponse(
                status=200,
                headers={},
                body=b'{"data":{"total_credits":10.0,"total_usage":0.0}}',
            )
        model = json.loads(req.body.decode("utf-8"))["model"]
        posted.append(model)
        if model.endswith(":free"):
            return TransportResponse(
                status=429,
                headers={"X-RateLimit-Remaining": "12", "Retry-After": "1.2"},
                body=b'{"error":"upstream overloaded"}',
            )
        return TransportResponse(status=200, headers={}, body=b'{"answers":{"q1":0.79}}')

    rt = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("hop-cap")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(transient_handler),
        clock=clock,
        sleeper=clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    res = rt.evaluate_decisions_with_meta("passage", q)
    assert res is not None and res[2] == "vendor/paid-1"
    assert posted == ["vendor/free-1:free", "vendor/free-2:free", "vendor/paid-1"]
    assert len(clock.sleeps) == 1
    assert clock.sleeps[0] == pytest.approx(1.2)
    assert MAX_OPENROUTER_FREE_RATE_LIMIT_HOPS == 2

    # Next call still tries :free models (no latch on non-zero remaining).
    posted.clear()
    clock.sleeps.clear()
    res2 = rt.evaluate_decisions_with_meta("passage", q)
    assert res2 is not None and res2[2] == "vendor/paid-1"
    assert posted == ["vendor/free-1:free", "vendor/free-2:free", "vendor/paid-1"]

    # Tight deadline skips sleep and 2nd :free hop cleanly.
    tight_clock = _FakeClock(start=200.0)
    tight_posted: list[str] = []

    def tight_handler(req: TransportRequest) -> TransportResponse:
        if req.url == OPENROUTER_MODELS_URL:
            return TransportResponse(status=200, headers={}, body=four_free_catalog)
        if req.url in {OPENROUTER_KEY_URL, OPENROUTER_CREDITS_URL}:
            return TransportResponse(status=200, headers={}, body=b'{"data":{"is_free_tier":true}}')
        tight_posted.append(json.loads(req.body.decode("utf-8"))["model"])
        return TransportResponse(
            status=429,
            headers={"X-RateLimit-Remaining": "5"},
            body=b'{"error":"busy"}',
        )

    rt_tight = DecisionRuntime(
        credentials=StaticCredentialBroker(
            api_keys={"openrouter": _fake_or_key("hop-tight")},
            provider_preference="openrouter",
        ),
        transport=_StubTransport(tight_handler),
        clock=tight_clock,
        sleeper=tight_clock,
        openrouter_dynamic_models=True,
        openrouter_check_credits=True,
    )
    outcomes_tight: list[str] = []
    assert (
        rt_tight.evaluate_decisions_with_meta(
            "passage", q, deadline_seconds=1.2, outcomes_out=outcomes_tight
        )
        is None
    )
    assert tight_posted == ["vendor/free-1:free"]
    assert tight_clock.sleeps == []
    assert outcomes_tight == ["rate_limited"]
