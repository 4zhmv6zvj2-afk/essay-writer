"""Standalone tests for the portable ``decision_model`` package (zero essay_writer imports)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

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
    broker._api_keys["openrouter"] = _fake_or_key("rotated")  # noqa: SLF001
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

    ctx = dm_transport._build_ssl_context()  # noqa: SLF001
    assert ctx.check_hostname is True
    assert dm_transport._is_public_ip("8.8.8.8") is True  # noqa: SLF001
    assert dm_transport._is_public_ip("not-an-ip") is False  # noqa: SLF001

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
