"""SSRF and size-guard tests for safe_url and its call sites.

A remote address that the model or a fetched paper can influence is only
fetched through safe_url. These tests pin the guard: http(s) only, no
userinfo, default ports, every resolved address public, redirects revalidated
and capped, and a hard byte cap that raises instead of truncating. They also
pin that the six call sites map a refusal onto their empty-download / None
behaviour instead of raising into an MCP tool.
"""

from __future__ import annotations

import http.client
import io
import socket
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, ClassVar

import pytest

from essay_writer.research import downloads, resolvers, safe_url, search, snowball

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:4700:4700::1111"


def _public_dns(monkeypatch) -> None:
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: [PUBLIC_V4])


class FakeRaw:
    """One HTTP response body. read(size) drains so open_url reaches EOF."""

    status = 200

    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self.body = body
        self.headers = dict(headers or {})
        self.closed = False
        self.reads: list[int] = []

    def read(self, size: int = -1) -> bytes:
        self.reads.append(size)
        if size is None or size < 0:
            chunk, self.body = self.body, b""
            return chunk
        chunk, self.body = self.body[:size], self.body[size:]
        return chunk

    def close(self) -> None:
        self.closed = True


def _fake_open(monkeypatch, raw: FakeRaw) -> dict[str, object]:
    seen: dict[str, object] = {}

    def fake(request, timeout):
        seen["request"] = request
        seen["timeout"] = timeout
        return raw

    monkeypatch.setattr(safe_url, "_open", fake)
    return seen


def test_public_https_url_is_opened_and_the_body_is_read(monkeypatch):
    _public_dns(monkeypatch)
    raw = FakeRaw(b"%PDF-1.4 body", {"Content-Type": "application/pdf"})
    seen = _fake_open(monkeypatch, raw)

    with safe_url.open_url(
        "https://api.example.org/paper.pdf#page=2",
        timeout=7,
        max_bytes=1024,
        headers={"User-Agent": "essay-writer"},
    ) as response:
        assert response.read() == b"%PDF-1.4 body"
        assert response.status == 200
        assert response.headers.get("Content-Type") == "application/pdf"

    request = seen["request"]
    assert isinstance(request, urllib.request.Request)
    assert request.full_url == "https://api.example.org/paper.pdf"
    assert request.get_header("User-agent") == "essay-writer"
    assert seen["timeout"] == 7
    assert raw.closed is True


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/latest/meta-data/",
        "http://[::1]/admin",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.20/camera",
        "http://172.16.0.10/",
        "http://0.0.0.0/",
        "http://[fc00::1]/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
def test_non_public_addresses_are_refused(url):
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url(url)[0]


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.org/paper.pdf",
        "data:text/plain,hello",
        "gopher://example.org/1",
        "https://user:pass@example.org/paper.pdf",
        "https://user@example.org/paper.pdf",
        "https://example.org:8443/paper.pdf",
        "http://example.org:22/",
        "https:///paper.pdf",
        "",
    ],
)
def test_only_plain_public_http_urls_are_allowed(url):
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url(url)[0]


def test_every_resolved_address_must_be_public(monkeypatch):
    monkeypatch.setattr(
        safe_url,
        "_resolve_addresses",
        lambda host, port, clock=None: [PUBLIC_V4, "10.0.0.7"],
    )
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://rebind.example.org/paper.pdf")[0]


def test_a_host_that_does_not_resolve_is_refused(monkeypatch):
    def no_answer(*_args, **_kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "no name")

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", no_answer)
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://nowhere.invalid/paper.pdf")[0]


def test_declared_content_length_over_the_cap_raises_before_reading(monkeypatch, workspace):
    assert workspace.is_dir()
    _public_dns(monkeypatch)

    class NotRead(FakeRaw):
        def read(self, size: int = -1) -> bytes:
            raise AssertionError("an over-cap Content-Length must not be read")

    raw = NotRead(b"", {"Content-Length": "4096"})
    _fake_open(monkeypatch, raw)
    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url("https://api.example.org/paper.pdf", max_bytes=1024)
    assert raw.closed is True


def test_streamed_body_over_the_cap_raises_too_large_and_returns_no_body(monkeypatch, workspace):
    assert workspace.is_dir()
    _public_dns(monkeypatch)
    raw = FakeRaw(b"x" * 4096)
    _fake_open(monkeypatch, raw)
    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url("https://api.example.org/paper.pdf", max_bytes=1024)
    assert raw.closed is True


def test_a_body_at_the_cap_is_returned_whole(monkeypatch):
    _public_dns(monkeypatch)
    body = b"y" * 1024
    _fake_open(monkeypatch, FakeRaw(body))
    with safe_url.open_url("https://api.example.org/paper.pdf", max_bytes=1024) as response:
        assert response.read() == body


def test_http_error_status_is_returned_for_the_caller_to_classify(monkeypatch):
    _public_dns(monkeypatch)

    def not_found(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url,
            404,
            "Not Found",
            {"Content-Type": "text/html"},
            io.BytesIO(b"gone"),
        )

    monkeypatch.setattr(safe_url, "_open", not_found)
    with safe_url.open_url("https://api.example.org/paper.pdf", max_bytes=1024) as response:
        assert response.status == 404
        assert response.headers.get("Content-Type") == "text/html"
        assert response.read() == b"gone"


def test_redirect_to_a_private_address_is_refused(monkeypatch):
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: [PUBLIC_V4])
    handler = safe_url._GuardedRedirectHandler()
    request = urllib.request.Request("https://api.example.org/a")
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(request, None, 302, "Found", {}, "http://127.0.0.1/secret")


def test_cross_scheme_redirect_is_refused(monkeypatch):
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    request = urllib.request.Request("https://api.example.org/a")
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(request, None, 302, "Found", {}, "http://api.example.org/b")
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(request, None, 302, "Found", {}, "file:///etc/passwd")


def test_redirect_loop_is_capped_at_three_hops(monkeypatch):
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    request = urllib.request.Request("https://api.example.org/a")
    request._safe_url_redirects = safe_url.MAX_REDIRECTS
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(request, None, 302, "Found", {}, "https://api.example.org/b")


def test_a_valid_same_host_redirect_is_followed_once(monkeypatch):
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    request = urllib.request.Request("https://api.example.org/a")
    new = handler.redirect_request(request, None, 302, "Found", {}, "/b")
    assert new is not None
    assert new.full_url == "https://api.example.org/b"
    assert new._safe_url_redirects == 1


def test_a_cross_host_redirect_drops_sensitive_headers(monkeypatch):
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    request = urllib.request.Request(
        "https://api.example.org/a",
        headers={
            "Authorization": "Bearer secret",
            "X-Api-Key": "key",
            "User-Agent": "essay-writer",
        },
    )
    new = handler.redirect_request(request, None, 302, "Found", {}, "https://cdn.example.org/b")
    assert new is not None
    lowered = {key.casefold() for key in new.headers}
    assert "authorization" not in lowered
    assert "x-api-key" not in lowered
    assert "user-agent" in lowered


def test_a_trusted_egress_network_allows_a_fake_ip(monkeypatch):
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "198.18.0.0/15")
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    raw = FakeRaw(b"{}")
    _fake_open(monkeypatch, raw)
    with safe_url.open_url("https://api.openalex.org/works", max_bytes=1024) as response:
        assert response.status == 200
    assert raw.closed is True


def test_trusted_egress_can_come_from_the_setup_secret(monkeypatch):
    monkeypatch.delenv(safe_url.TRUSTED_EGRESS_ENV, raising=False)
    monkeypatch.setattr(
        "essay_writer.workspace.setup_store.read_setup_secret",
        lambda name: "198.18.0.0/15" if name == safe_url.TRUSTED_EGRESS_ENV else None,
    )
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    assert (
        safe_url._checked_url("https://api.openalex.org/works")[0]
        == "https://api.openalex.org/works"
    )


def test_trusted_egress_does_not_allow_another_private_range(monkeypatch):
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "198.18.0.0/15")
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: ["10.0.0.1"])
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://api.openalex.org/works")[0]


def test_unset_trusted_egress_refuses_the_fake_ip_and_names_the_setting(monkeypatch):
    monkeypatch.delenv(safe_url.TRUSTED_EGRESS_ENV, raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    with pytest.raises(safe_url.BlockedURL) as caught:
        safe_url._checked_url("https://api.openalex.org/works")[0]
    assert "198.18.0.0/15" in str(caught.value)
    assert safe_url.TRUSTED_EGRESS_ENV in str(caught.value)
    assert "Other ranges are not accepted" in str(caught.value)


def test_a_host_address_inside_the_fake_ip_range_is_trusted(monkeypatch):
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "198.18.0.1/32")
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    assert (
        safe_url._checked_url("https://api.openalex.org/works")[0]
        == "https://api.openalex.org/works"
    )


def test_a_mapped_fake_ip_is_trusted_and_names_the_setting_when_it_is_not(monkeypatch):
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "198.18.0.0/15")
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["::ffff:198.18.0.1"]
    )
    assert (
        safe_url._checked_url("https://api.openalex.org/works")[0]
        == "https://api.openalex.org/works"
    )
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "")
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)
    with pytest.raises(safe_url.BlockedURL) as caught:
        safe_url._checked_url("https://api.openalex.org/works")[0]
    assert "198.18.0.0/15" in str(caught.value)


@pytest.mark.parametrize(
    "setting",
    [
        "0.0.0.0/0",
        "::/0",
        "10.0.0.0/8",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "100.64.0.0/10",
        "198.16.0.0/12",
        "::ffff:198.18.0.1/128",
        "198.18.0.0/15, 0.0.0.0/0",
        "198.18.0.0/15, not-a-cidr",
    ],
)
def test_trusted_egress_rejects_a_network_outside_the_fake_ip_range(monkeypatch, setting):
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, setting)
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://api.openalex.org/works")[0]
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["169.254.169.254"]
    )
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("https://api.openalex.org/works")[0]


def test_the_private_opener_carries_the_guarded_redirect_handler(monkeypatch):
    monkeypatch.setattr(safe_url, "_DEFAULT_OPENER", None)
    opener = safe_url._opener()
    guarded = [
        handler
        for handler in opener.handlers
        if isinstance(handler, safe_url._GuardedRedirectHandler)
    ]
    assert guarded


def test_the_https_context_still_verifies_certificates(monkeypatch):
    monkeypatch.setattr(safe_url, "_SSL_CONTEXT", None)
    context = safe_url._ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2


def test_configure_tls_context_prefers_pq_groups_with_classical_fallbacks():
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
    result = safe_url._configure_tls_context(fake)  # type: ignore[arg-type]
    assert result is fake
    assert fake.minimum_version == ssl.TLSVersion.TLSv1_2
    assert fake.configured == "X25519MLKEM768:x25519:secp384r1:secp256r1"


def test_configure_tls_context_handles_missing_or_failing_set_groups():
    class _LegacyContext:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

    legacy = _LegacyContext()
    assert safe_url._configure_tls_context(legacy) is legacy  # type: ignore[arg-type]
    assert legacy.minimum_version == ssl.TLSVersion.TLSv1_2

    class _FailingGroupContext:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

        def get_groups(self) -> list[str]:
            return ["X25519MLKEM768", "x25519"]

        def set_groups(self, spec: str) -> None:
            raise ssl.SSLError("unsupported group")

    failing = _FailingGroupContext()
    assert safe_url._configure_tls_context(failing) is failing  # type: ignore[arg-type]
    assert failing.minimum_version == ssl.TLSVersion.TLSv1_2


def test_configure_tls_context_handles_not_implemented_groups():
    class _NotImplementedGetGroups:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

        def get_groups(self) -> list[str]:
            raise NotImplementedError("Getting implemented groups requires OpenSSL 3.5 or later")

        def set_groups(self, spec: str) -> None:
            raise AssertionError("set_groups should not be called when get_groups is unimplemented")

    ctx_get = _NotImplementedGetGroups()
    assert safe_url._configure_tls_context(ctx_get) is ctx_get  # type: ignore[arg-type]
    assert ctx_get.minimum_version == ssl.TLSVersion.TLSv1_2

    class _NotImplementedSetGroups:
        minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED

        def get_groups(self) -> list[str]:
            return ["X25519MLKEM768", "x25519"]

        def set_groups(self, spec: str) -> None:
            raise NotImplementedError("Setting groups requires OpenSSL 3.5 or later")

    ctx_set = _NotImplementedSetGroups()
    assert safe_url._configure_tls_context(ctx_set) is ctx_set  # type: ignore[arg-type]
    assert ctx_set.minimum_version == ssl.TLSVersion.TLSv1_2


class _ScriptedSocket:
    """A local socket double. It records the request and returns one HTTP response."""

    def __init__(self, payload: bytes) -> None:
        self.sent = bytearray()
        self._payload = io.BytesIO(payload)

    def setsockopt(self, *args: object, **kwargs: object) -> None:
        return None

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def sendall(self, data: bytes, *args: object, **kwargs: object) -> None:
        self.sent.extend(data)

    def send(self, data: bytes, *args: object, **kwargs: object) -> int:
        self.sent.extend(data)
        return len(data)

    def makefile(self, *args: object, **kwargs: object) -> io.BytesIO:
        return self._payload

    def close(self) -> None:
        return None


def test_open_connects_to_the_validated_address(monkeypatch):
    """The TCP target is the address that passed validation. SNI and Host stay the name."""
    monkeypatch.setattr(safe_url, "_DEFAULT_OPENER", None)
    monkeypatch.setattr(
        safe_url,
        "_resolve_addresses",
        lambda host, port, clock=None: ["93.184.216.34", "1.1.1.1"],
    )
    seen: dict[str, object] = {}
    sock = _ScriptedSocket(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")

    def connect(address, timeout, source_address=None):
        seen["address"] = address
        return sock

    def wrap(context, raw, server_hostname):
        seen["sni"] = server_hostname
        return sock

    monkeypatch.setattr(safe_url, "_tcp_connect", connect)
    monkeypatch.setattr(safe_url, "_wrap_tls", wrap)
    with safe_url.open_url("https://api.example.org/works?q=1", max_bytes=100) as response:
        assert response.read() == b"ok"
    assert seen["address"] == ("93.184.216.34", 443)
    assert seen["sni"] == "api.example.org"
    assert b"Host: api.example.org" in sock.sent
    assert b"93.184.216.34" not in sock.sent

    monkeypatch.setattr(safe_url, "_DEFAULT_OPENER", None)
    monkeypatch.setenv(safe_url.TRUSTED_EGRESS_ENV, "198.18.0.0/15")
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["198.18.0.1"]
    )
    fake = _ScriptedSocket(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")

    def connect_fake(address, timeout, source_address=None):
        seen["fake_address"] = address
        return fake

    def wrap_fake(context, raw, server_hostname):
        seen["fake_sni"] = server_hostname
        return fake

    monkeypatch.setattr(safe_url, "_tcp_connect", connect_fake)
    monkeypatch.setattr(safe_url, "_wrap_tls", wrap_fake)
    with safe_url.open_url("https://api.example.org/works", max_bytes=100) as response:
        assert response.read() == b"ok"
    assert seen["fake_address"] == ("198.18.0.1", 443)
    assert seen["fake_sni"] == "api.example.org"
    assert b"Host: api.example.org" in fake.sent
    assert b"198.18.0.1" not in fake.sent


def test_the_https_opener_uses_that_context(monkeypatch):
    monkeypatch.setattr(safe_url, "_DEFAULT_OPENER", None)
    monkeypatch.setattr(safe_url, "_SSL_CONTEXT", None)
    opener = safe_url._opener()
    handlers = [
        handler for handler in opener.handlers if isinstance(handler, urllib.request.HTTPSHandler)
    ]
    assert handlers
    assert handlers[0]._context.verify_mode == ssl.CERT_REQUIRED


def test_a_discovered_ca_bundle_is_a_readable_file():
    bundle = safe_url._ca_bundle()
    if bundle is None:
        pytest.skip("no system or certifi CA bundle discovered on this host")
    assert Path(bundle).is_file()


def test_downloads_map_a_blocked_url_to_an_empty_download():
    assert downloads.fetch_url("http://127.0.0.1/paper.pdf") == (0, None, b"")
    assert downloads.fetch_url("file:///etc/passwd") == (0, None, b"")


def test_downloads_keep_an_http_error_status_like_before(monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _public_dns(monkeypatch)

    def not_found(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url,
            404,
            "Not Found",
            {"Content-Type": "text/html"},
            io.BytesIO(b"gone"),
        )

    class _StubOpener:
        def open(self, request, timeout=None):
            return not_found(request, timeout)

    monkeypatch.setattr(safe_url, "_build_ephemeral_cookie_opener", lambda: _StubOpener())
    assert downloads.fetch_url("https://api.example.org/paper.pdf") == (404, "text/html", b"gone")


def test_downloads_map_an_oversize_paper_to_an_empty_download(monkeypatch, workspace):
    assert workspace.is_dir()
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _public_dns(monkeypatch)
    monkeypatch.setattr(downloads, "MAX_PAPER_BYTES", 8)
    raw = FakeRaw(b"z" * 64)

    class _StubOpener:
        def open(self, request, timeout=None):
            return raw

    monkeypatch.setattr(safe_url, "_build_ephemeral_cookie_opener", lambda: _StubOpener())
    assert downloads.fetch_url("https://api.example.org/paper.pdf") == (0, None, b"")


def test_dig_maps_a_blocked_url_to_a_refusal(monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    with pytest.raises(search.LookupRefused) as caught:
        search._get_json("http://169.254.169.254/latest/meta-data/")
    assert caught.value.status == 0
    assert "non-public" in caught.value.detail


def test_dig_maps_an_oversize_lookup_to_a_refusal(monkeypatch, workspace):
    assert workspace.is_dir()
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _public_dns(monkeypatch)
    monkeypatch.setattr(search, "MAX_API_BYTES", 8)
    _fake_open(monkeypatch, FakeRaw(b'{"results": []}'))
    with pytest.raises(search.LookupRefused):
        search._get_json("https://api.openalex.org/works?search=x")


def test_a_refused_lookup_keeps_its_status_and_detail(monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _public_dns(monkeypatch)

    def refused(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            {"Content-Type": "application/json"},
            io.BytesIO(b'{"detail": "Invalid authentication credentials."}'),
        )

    monkeypatch.setattr(safe_url, "_open", refused)
    with pytest.raises(search.LookupRefused) as caught:
        search._get_json("https://api.consensus.app/v1/search?query=x")
    assert caught.value.record() == {
        "status": 401,
        "detail": "Invalid authentication credentials.",
    }


def test_resolvers_map_a_blocked_or_oversize_lookup_to_none(monkeypatch, workspace):
    assert workspace.is_dir()
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    assert resolvers._lookup_json("http://10.0.0.1/") is None
    _public_dns(monkeypatch)
    monkeypatch.setattr(resolvers, "MAX_LOOKUP_BYTES", 8)
    _fake_open(monkeypatch, FakeRaw(b'{"message": {"items": []}}'))
    assert resolvers._lookup_json("https://api.crossref.org/works?q=x") is None


def test_a_url_with_a_query_email_is_not_userinfo(monkeypatch):
    _public_dns(monkeypatch)
    raw = FakeRaw(b"{}")
    seen = _fake_open(monkeypatch, raw)
    clean = safe_url._checked_url("https://api.unpaywall.org/v2/10.1%2Fx?email=reader@example.org")[
        0
    ]
    assert clean == "https://api.unpaywall.org/v2/10.1%2Fx?email=reader@example.org"
    with safe_url.open_url(clean, max_bytes=1024):
        pass
    assert seen["request"].full_url == clean


@pytest.mark.parametrize(
    "url",
    [
        "http://[64:ff9b::169.254.169.254]/latest/meta-data/",
        "http://[64:ff9b::127.0.0.1]/",
        "http://[64:ff9b::10.0.0.1]/",
        "http://[64:ff9b::192.168.1.1]/",
    ],
)
def test_nat64_non_public_ipv4_targets_are_blocked(url: str) -> None:
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url(url)[0]


def test_nat64_public_ipv4_target_is_allowed() -> None:
    cleaned = safe_url._checked_url("http://[64:ff9b::93.184.216.34]/paper.pdf")[0]
    assert cleaned == "http://[64:ff9b::93.184.216.34]/paper.pdf"


def test_redirect_handler_closes_without_reading_body(monkeypatch) -> None:
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["93.184.216.34"]
    )

    class ExplodingReadFP:
        closed = False

        def read(self, *_args, **_kwargs) -> bytes:
            raise AssertionError("redirect body must never be read")

        def close(self) -> None:
            self.closed = True

    class DummyParent:
        def __init__(self) -> None:
            self.opened: list[str] = []

        def open(self, req: urllib.request.Request, timeout: float | None = None) -> str:
            self.opened.append(req.full_url)
            return "final-response"

    handler = safe_url._GuardedRedirectHandler()
    parent = DummyParent()
    handler.add_parent(parent)  # type: ignore[arg-type]

    for fn in (handler.http_error_302, handler.http_error_301):
        fp = ExplodingReadFP()
        req = urllib.request.Request("https://api.example.org/start")
        result = fn(req, fp, 302, "Found", {"location": "https://api.example.org/next"})
        assert result == "final-response"
        assert fp.closed is True


def test_safe_url_read_deadline_and_http_exception_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        safe_url,
        "_checked_url",
        lambda url, _clock: (str(url), ["93.184.216.34"]),
    )

    class _AdvancingClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0

        def now(self) -> float:
            self.t += 1.0
            return self.t

        def sleep(self, seconds: float) -> None:
            pass

    class _DripStream:
        status = 200
        headers: ClassVar[dict[str, str]] = {}

        def read(self, _size: int) -> bytes:
            return b"a"

        def close(self) -> None:
            pass

    with pytest.raises(safe_url.GaveUp):
        safe_url.open_url(
            "https://example.org/slow",
            timeout=1.0,
            read_timeout=1.0,
            max_bytes=1024 * 1024,
            clock=_AdvancingClock(),
            transport=lambda _req, _t: _DripStream(),
        )

    attempts = {"n": 0}

    def _flaky_transport(_req: Any, _t: float) -> Any:
        attempts["n"] += 1
        if attempts["n"] < 2:
            raise http.client.IncompleteRead(b"partial")

        class _ChunkedOk:
            status = 200
            headers: ClassVar[dict[str, str]] = {"Content-Type": "application/json"}

            def __init__(self) -> None:
                self._sent = False

            def read(self, _n: int = -1) -> bytes:
                if self._sent:
                    return b""
                self._sent = True
                return b'{"ok": true}'

            def close(self) -> None:
                pass

        return _ChunkedOk()

    res = safe_url.open_url(
        "https://example.org/ok",
        max_bytes=4096,
        clock=_AdvancingClock(),
        transport=_flaky_transport,
    )
    assert res.status == 200
    assert attempts["n"] == 2
    assert res.read() == b'{"ok": true}'


def test_opener_registers_only_clean_http_handlers_even_with_proxy_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8080")
    monkeypatch.setattr(safe_url, "_DEFAULT_OPENER", None)
    opener = safe_url._opener()
    handler_types = [type(h) for h in opener.handlers]
    assert set(handler_types) == {
        safe_url._GuardedRedirectHandler,
        safe_url._PinningHTTPHandler,
        safe_url._PinningHTTPSHandler,
        urllib.request.HTTPDefaultErrorHandler,
        urllib.request.HTTPErrorProcessor,
    }
    for forbidden in (
        urllib.request.ProxyHandler,
        urllib.request.FTPHandler,
        urllib.request.FileHandler,
        urllib.request.DataHandler,
        urllib.request.UnknownHandler,
    ):
        assert not any(isinstance(h, forbidden) for h in opener.handlers)


def test_deprecated_ipv6_site_local_is_blocked() -> None:
    assert safe_url._public_address("fec0::1") is False
    assert safe_url._public_address("feff::1") is False
    with pytest.raises(safe_url.BlockedURL):
        safe_url._checked_url("http://[fec0::1]/secret")[0]


def test_http_to_https_upgrade_redirect_allowed_while_downgrade_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    http_req = urllib.request.Request("http://api.example.org/paper")
    upgraded = handler.redirect_request(
        http_req, None, 301, "Moved Permanently", {}, "https://api.example.org/paper"
    )
    assert upgraded is not None
    assert upgraded.full_url == "https://api.example.org/paper"
    assert upgraded._safe_url_redirects == 1

    # Upgrade to a different public host strips sensitive headers.
    auth_req = urllib.request.Request(
        "http://api.example.org/paper",
        headers={"Authorization": "Bearer topsecret", "User-Agent": "essay-writer"},
    )
    cross = handler.redirect_request(
        auth_req, None, 302, "Found", {}, "https://cdn.example.org/paper"
    )
    assert cross is not None
    assert "authorization" not in {k.casefold() for k in cross.headers}

    # Downgrade https -> http remains blocked.
    https_req = urllib.request.Request("https://api.example.org/paper")
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(https_req, None, 302, "Found", {}, "http://api.example.org/paper")

    # Upgrade to private IP remains blocked.
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["127.0.0.1"]
    )
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(http_req, None, 302, "Found", {}, "https://127.0.0.1/admin")


def test_ssl_cert_verification_error_is_not_retried_as_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)

    class _RecordingClock(safe_url.Clock):
        def __init__(self) -> None:
            self.slept: list[float] = []

        def now(self) -> float:
            return 0.0

        def sleep(self, seconds: float) -> None:
            self.slept.append(seconds)

    for exc_factory in (
        lambda: ssl.SSLCertVerificationError(1, "certificate verify failed"),
        lambda: urllib.error.URLError(ssl.SSLCertVerificationError(1, "cert verify failed")),
    ):
        calls = {"n": 0}
        clock = _RecordingClock()

        def failing(
            _req: Any,
            _timeout: float,
            factory: Any = exc_factory,
            counter: dict[str, int] = calls,
        ) -> Any:
            counter["n"] += 1
            raise factory()

        with pytest.raises((ssl.SSLCertVerificationError, urllib.error.URLError)) as caught:
            safe_url.open_url(
                "https://api.example.org/works",
                max_bytes=1024,
                transport=failing,
                clock=clock,
            )
        assert not isinstance(caught.value, safe_url.GaveUp)
        assert calls["n"] == 1
        assert clock.slept == []


@pytest.mark.parametrize("status", [429, 503])
def test_retry_after_numeric_header_is_honored_and_capped(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    _public_dns(monkeypatch)

    class _RecordingClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0
            self.slept: list[float] = []

        def now(self) -> float:
            return self.t

        def sleep(self, seconds: float) -> None:
            self.slept.append(seconds)
            self.t += seconds

    clock = _RecordingClock()
    retry_headers = ["2", "9999"]
    calls = {"n": 0}

    def transport(req: urllib.request.Request, _timeout: float) -> Any:
        idx = calls["n"]
        calls["n"] += 1
        if idx < 2:
            raise urllib.error.HTTPError(
                req.full_url,
                status,
                "Busy",
                {"Retry-After": retry_headers[idx]},  # type: ignore[arg-type]
                io.BytesIO(b"slow down"),
            )
        return FakeRaw(b"ok")

    res = safe_url.open_url(
        "https://api.example.org/works",
        max_bytes=1024,
        transport=transport,
        clock=clock,
    )
    assert res.read() == b"ok"
    assert calls["n"] == 3
    assert len(clock.slept) == 2
    assert clock.slept[0] == pytest.approx(2.0)
    assert 2.0 <= clock.slept[1] <= safe_url.MAX_RETRY_AFTER


def test_open_url_validates_headers_and_hides_value_error_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)
    secret = "super-secret-header-token"
    for bad_headers in (
        {"x-api-key": f"{secret}\r\nX-Injected: yes"},
        {"x-api-key": f"{secret}\n"},
        {"x-api-key": f"{secret}\x00"},
        {"x-api-key": f"{secret}\x7f"},
        {"x-api-key": f"{secret}é"},
        {"Bad Header": secret},
        {"": secret},
    ):
        with pytest.raises(safe_url.BlockedURL) as caught:
            safe_url.open_url(
                "https://api.example.org/works",
                max_bytes=1024,
                headers=bad_headers,
                transport=lambda _req, _t: FakeRaw(b"{}"),
            )
        assert str(caught.value) == "invalid request header"
        assert secret not in str(caught.value)

    def _raise_value_error(_req: Any, _t: float) -> Any:
        raise ValueError(f"Invalid header value b'{secret}\\n'")

    with pytest.raises(safe_url.BlockedURL) as caught_opener:
        safe_url.open_url(
            "https://api.example.org/works",
            max_bytes=1024,
            headers={"User-Agent": "essay-writer"},
            transport=_raise_value_error,
        )
    assert str(caught_opener.value) == "invalid request header"
    assert secret not in str(caught_opener.value)


def test_consensus_search_newline_key_never_leaks_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)
    raw_secret = "consensus-top-secret-xyz\nX-Injected: evil"
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("CONSENSUS_API_KEY", raw_secret)

    # 1. Through real safe_url.open_url validation.
    res = search.consensus_search("sleep")
    assert res["called"] is True
    assert res["hits"] == []
    assert "refused" in res
    assert "consensus-top-secret-xyz" not in str(res)
    assert "X-Injected" not in str(res)

    # 2. Even if safe_url.open_url raises a raw ValueError containing the secret.
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError(f"Invalid header value {raw_secret!r}")

    monkeypatch.setattr(safe_url, "open_url", _boom)
    res_val = search.consensus_search("sleep")
    assert res_val["called"] is True
    assert res_val["hits"] == []
    assert "refused" in res_val
    assert "consensus-top-secret-xyz" not in str(res_val)
    assert "X-Injected" not in str(res_val)


def test_open_url_post_body_validation_caps_and_single_attempt_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)
    assert safe_url.MAX_POST_BODY_BYTES == 128 * 1024

    for bad_data in ("hello", bytearray(b"abc"), 123, {"a": 1}):
        with pytest.raises(ValueError):
            safe_url.open_url(
                "https://api.example.org/decide",
                max_bytes=1024,
                method="POST",
                data=bad_data,  # type: ignore[arg-type]
                transport=lambda _req, _t: FakeRaw(b"{}"),
            )

    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url(
            "https://api.example.org/decide",
            max_bytes=1024,
            method="POST",
            data=b"x" * (safe_url.MAX_POST_BODY_BYTES + 1),
            transport=lambda _req, _t: FakeRaw(b"{}"),
        )

    calls = {"n": 0}
    seen_req: dict[str, Any] = {}

    def flaky_post(req: urllib.request.Request, _timeout: float) -> Any:
        calls["n"] += 1
        seen_req["req"] = req
        if calls["n"] == 1:
            raise TimeoutError("timed out")
        return FakeRaw(b'{"ok":true}')

    with pytest.raises(safe_url.GaveUp) as caught:
        safe_url.open_url(
            "https://api.example.org/decide",
            max_bytes=1024,
            method="POST",
            data=b'{"q":"test"}',
            transport=flaky_post,
        )
    assert calls["n"] == 1
    assert caught.value.status is None
    assert seen_req["req"].data == b'{"q":"test"}'

    # GET with data also defaults to 1 attempt (not retried implicitly).
    calls["n"] = 0
    with pytest.raises(safe_url.GaveUp):
        safe_url.open_url(
            "https://api.example.org/decide",
            max_bytes=1024,
            method="GET",
            data=b"payload",
            transport=flaky_post,
        )
    assert calls["n"] == 1

    # Explicit max_attempts allows bounded retry on POST when caller requests it.
    calls["n"] = 0
    res = safe_url.open_url(
        "https://api.example.org/decide",
        max_bytes=1024,
        method="POST",
        data=b"{}",
        max_attempts=2,
        transport=flaky_post,
    )
    assert res.read() == b'{"ok":true}'
    assert calls["n"] == 2


def test_allow_redirects_false_blocks_3xx_and_sensitive_google_headers_strip_on_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    req = urllib.request.Request(
        "https://api.example.org/decide",
        data=b'{"secret":"body"}',
        headers={
            "x-goog-api-key": "goog-key-123",
            "x-goog-user-project": "proj-123",
            "User-Agent": "essay-writer",
        },
        method="POST",
    )
    req._safe_url_allow_redirects = False  # type: ignore[attr-defined]
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(
            req, None, 307, "Temporary Redirect", {}, "https://evil.example.org/x"
        )

    fp = FakeRaw(b"redirect-body")
    with pytest.raises(safe_url.BlockedURL):
        handler.http_error_302(req, fp, 302, "Found", {"location": "https://api.example.org/next"})
    assert fp.closed is True

    # Also verified via open_url with allow_redirects=False when transport returns/raises 3xx.
    def _redirect_transport(request: urllib.request.Request, _t: float) -> Any:
        raise urllib.error.HTTPError(
            request.full_url,
            307,
            "Temporary Redirect",
            {"Location": "https://other.example.org/hook"},  # type: ignore[arg-type]
            io.BytesIO(b"nope"),
        )

    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://api.example.org/decide",
            max_bytes=1024,
            method="POST",
            data=b"{}",
            allow_redirects=False,
            transport=_redirect_transport,
        )

    # When redirects ARE allowed, cross-host redirect strips Google sensitive headers too.
    allow_req = urllib.request.Request(
        "https://api.example.org/a",
        headers={
            "x-goog-api-key": "goog-key-123",
            "x-goog-user-project": "proj-123",
            "User-Agent": "essay-writer",
        },
    )
    redirected = handler.redirect_request(
        allow_req, None, 302, "Found", {}, "https://cdn.example.org/b"
    )
    assert redirected is not None
    lowered = {k.casefold() for k in redirected.headers}
    assert "x-goog-api-key" not in lowered
    assert "x-goog-user-project" not in lowered
    assert "user-agent" in lowered


def test_deadline_seconds_caps_budgets_and_gave_up_exposes_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)

    for bad_deadline in (0, -1.0, float("nan"), float("inf"), True, "10"):
        with pytest.raises(ValueError):
            safe_url.open_url(
                "https://api.example.org/slow",
                max_bytes=1024,
                deadline_seconds=bad_deadline,  # type: ignore[arg-type]
                transport=lambda _req, _t: FakeRaw(b"{}"),
            )

    class _AdvancingClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0

        def now(self) -> float:
            self.t += 1.0
            return self.t

        def sleep(self, seconds: float) -> None:
            pass

    class _DripStream:
        status = 200
        headers: ClassVar[dict[str, str]] = {}

        def read(self, _size: int) -> bytes:
            return b"a"

        def close(self) -> None:
            pass

    # Without deadline_seconds, floor is 60s; with deadline_seconds=2.5, read_budget caps at 2.5s.
    with pytest.raises(safe_url.GaveUp) as caught_dl:
        safe_url.open_url(
            "https://api.example.org/slow",
            max_bytes=1024 * 1024,
            deadline_seconds=2.5,
            clock=_AdvancingClock(),
            transport=lambda _req, _t: _DripStream(),
        )
    assert caught_dl.value.status is None

    # HTTP 429 (non-quota-cap), 503, and 529 on single-attempt POST expose GaveUp.status and headers while keeping str(exc).
    for status_code, expected_copy in (
        (429, safe_url.RATE_COPY),
        (503, safe_url.SERVER_COPY),
        (529, safe_url.SERVER_COPY),
    ):

        def _err_transport(req: urllib.request.Request, _t: float, code: int = status_code) -> Any:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                "Err",
                {"Retry-After": "1.25"},
                io.BytesIO(b'{"error": "temporary"}'),
            )

        with pytest.raises(safe_url.GaveUp) as exc_info:
            safe_url.open_url(
                "https://api.example.org/decide",
                max_bytes=4096,
                method="POST",
                data=b"{}",
                deadline_seconds=2.0,
                transport=_err_transport,
            )
        assert exc_info.value.status == status_code
        assert exc_info.value.headers.get("Retry-After") == "1.25"
        assert str(exc_info.value) == expected_copy


def test_open_url_enforces_end_to_end_monotonic_deadline_across_connect_read_and_retry_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)

    class _StepClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0
            self.slept: list[float] = []

        def now(self) -> float:
            return self.t

        def sleep(self, seconds: float) -> None:
            self.slept.append(seconds)
            self.t += seconds

    # 1. Connect/headers + body read share one monotonic deadline (no fresh budget on read).
    clock1 = _StepClock()
    seen_timeouts: list[float] = []

    class _SlowChunks:
        status = 200
        headers: ClassVar[dict[str, str]] = {}

        def __init__(self) -> None:
            self._n = 0

        def read(self, _size: int = -1) -> bytes:
            self._n += 1
            clock1.t += 0.5
            return b"abc" if self._n <= 3 else b""

        def close(self) -> None:
            pass

    def _slow_connect_then_read(_req: Any, t: float) -> Any:
        seen_timeouts.append(t)
        clock1.t += 2.2
        return _SlowChunks()

    with pytest.raises(safe_url.GaveUp) as caught1:
        safe_url.open_url(
            "https://api.example.org/slow-body",
            max_bytes=1024,
            deadline_seconds=3.0,
            clock=clock1,
            transport=_slow_connect_then_read,
        )
    assert caught1.value.status is None
    assert len(seen_timeouts) == 1
    assert seen_timeouts[0] == pytest.approx(3.0)
    assert clock1.slept == []

    # 2a. Retry-After on 429 is bounded by remaining budget (never sleeps past deadline).
    clock2 = _StepClock()
    calls2 = {"n": 0}

    def _retry_after_429(req: urllib.request.Request, _t: float) -> Any:
        calls2["n"] += 1
        clock2.t += 1.5
        raise urllib.error.HTTPError(
            req.full_url,
            429,
            "Too Many Requests",
            {"Retry-After": "5"},  # type: ignore[arg-type]
            io.BytesIO(b'{"error": "rate limit"}'),
        )

    with pytest.raises(safe_url.GaveUp) as caught2:
        safe_url.open_url(
            "https://api.example.org/rl",
            max_bytes=1024,
            deadline_seconds=2.0,
            clock=clock2,
            transport=_retry_after_429,
        )
    assert caught2.value.status == 429
    assert calls2["n"] == 1
    assert sum(clock2.slept) <= 0.5 + 1e-9
    assert clock2.t <= 2.0 + 1e-9

    # 2b. When remaining budget <= 0 after response, retry aborts immediately with 0 sleep.
    clock3 = _StepClock()
    calls3 = {"n": 0}

    def _exhausted_503(req: urllib.request.Request, _t: float) -> Any:
        calls3["n"] += 1
        clock3.t += 2.5
        raise urllib.error.HTTPError(
            req.full_url,
            503,
            "Unavailable",
            {"Retry-After": "2"},  # type: ignore[arg-type]
            io.BytesIO(b"busy"),
        )

    with pytest.raises(safe_url.GaveUp) as caught3:
        safe_url.open_url(
            "https://api.example.org/down",
            max_bytes=1024,
            deadline_seconds=2.0,
            clock=clock3,
            transport=_exhausted_503,
        )
    assert caught3.value.status == 503
    assert calls3["n"] == 1
    assert clock3.slept == []

    # 2c. Second retry attempt receives strictly remaining connect/read timeout.
    clock4 = _StepClock()
    timeouts4: list[tuple[float, float]] = []

    def _flaky_then_ok(req: urllib.request.Request, t: float) -> Any:
        timeouts4.append((t, float(getattr(req, "_read_timeout", t))))
        if len(timeouts4) == 1:
            clock4.t += 1.2
            raise TimeoutError("first try timed out")
        return FakeRaw(b"ok")

    res4 = safe_url.open_url(
        "https://api.example.org/retry-ok",
        max_bytes=1024,
        deadline_seconds=2.0,
        clock=clock4,
        transport=_flaky_then_ok,
    )
    assert res4.read() == b"ok"
    assert len(timeouts4) == 2
    assert timeouts4[0][0] == pytest.approx(2.0)
    assert 0.0 < timeouts4[1][0] < 0.8
    assert timeouts4[1][1] == pytest.approx(timeouts4[1][0])

    # 3. Error body read (HTTP 400) also respects remaining end-to-end deadline_at.
    clock5 = _StepClock()

    class _SlowErrFP:
        def __init__(self) -> None:
            self._n = 0

        def read(self, _size: int = -1) -> bytes:
            self._n += 1
            clock5.t += 0.4
            return b"err" if self._n <= 4 else b""

        def close(self) -> None:
            pass

    def _slow_400_body(req: urllib.request.Request, _t: float) -> Any:
        clock5.t += 1.5
        raise urllib.error.HTTPError(
            req.full_url,
            400,
            "Bad Request",
            {},
            _SlowErrFP(),  # type: ignore[arg-type]
        )

    with pytest.raises(safe_url.GaveUp):
        safe_url.open_url(
            "https://api.example.org/err-body",
            max_bytes=1024,
            deadline_seconds=2.0,
            clock=clock5,
            transport=_slow_400_body,
        )
    assert clock5.slept == []


def test_multimodal_post_body_cap_requires_google_host_pin_and_no_redirects(monkeypatch):
    _public_dns(monkeypatch)
    assert safe_url.MAX_POST_BODY_BYTES == 128 * 1024
    assert safe_url.MAX_MULTIMODAL_POST_BODY_BYTES == 6 * 1024 * 1024
    assert safe_url.MULTIMODAL_POST_ALLOWED_HOSTS == frozenset(
        {"aiplatform.googleapis.com", "generativelanguage.googleapis.com"}
    )

    over_default = b"x" * (safe_url.MAX_POST_BODY_BYTES + 1)
    transport_calls: list[str] = []

    def fake_transport(req: urllib.request.Request, _timeout: float) -> FakeRaw:
        transport_calls.append(req.full_url)
        return FakeRaw(b'{"ok":true}')

    # Default cap (max_post_bytes=None) still rejects 128 KiB + 1 even on Google hosts.
    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url(
            "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
            method="POST",
            data=over_default,
            max_bytes=1024,
            allow_redirects=False,
            allowed_hosts=frozenset({"aiplatform.googleapis.com"}),
            transport=fake_transport,
        )

    # Invalid max_post_bytes values fail closed with ValueError.
    for bad_cap in (
        0,
        -1,
        True,
        False,
        "1024",
        safe_url.MAX_MULTIMODAL_POST_BODY_BYTES + 1,
    ):
        with pytest.raises(ValueError):
            safe_url.open_url(
                "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
                method="POST",
                data=b"{}",
                max_bytes=1024,
                allow_redirects=False,
                allowed_hosts=frozenset({"aiplatform.googleapis.com"}),
                max_post_bytes=bad_cap,  # type: ignore[arg-type]
                transport=fake_transport,
            )

    # Above 128 KiB requires allow_redirects=False and strict Google multimodal host pin.
    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
            method="POST",
            data=over_default,
            max_bytes=1024,
            allow_redirects=True,
            allowed_hosts=frozenset({"aiplatform.googleapis.com"}),
            max_post_bytes=safe_url.MAX_MULTIMODAL_POST_BODY_BYTES,
            transport=fake_transport,
        )

    for bad_hosts, url in (
        (
            None,
            "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
        ),
        (
            frozenset(),
            "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
        ),
        (frozenset({"openrouter.ai"}), "https://openrouter.ai/api/v1/decisions"),
        (
            frozenset({"aiplatform.googleapis.com", "evil.example.com"}),
            "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
        ),
    ):
        with pytest.raises(safe_url.BlockedURL):
            safe_url.open_url(
                url,
                method="POST",
                data=over_default,
                max_bytes=1024,
                allow_redirects=False,
                allowed_hosts=bad_hosts,
                max_post_bytes=safe_url.MAX_MULTIMODAL_POST_BODY_BYTES,
                transport=fake_transport,
            )

    # Over custom max_post_bytes raises TooLarge before hitting transport.
    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url(
            "https://generativelanguage.googleapis.com/v1beta/decisions",
            method="POST",
            data=b"y" * (safe_url.MAX_POST_BODY_BYTES + 2048),
            max_bytes=1024,
            allow_redirects=False,
            allowed_hosts=frozenset({"generativelanguage.googleapis.com"}),
            max_post_bytes=safe_url.MAX_POST_BODY_BYTES + 1024,
            transport=fake_transport,
        )

    assert transport_calls == []

    # Valid pinned multimodal POST succeeds on both allowed Google hosts.
    for host, url in (
        (
            "aiplatform.googleapis.com",
            "https://aiplatform.googleapis.com/v1beta1/projects/demo/locations/global/decisions",
        ),
        (
            "generativelanguage.googleapis.com",
            "https://generativelanguage.googleapis.com/v1beta/decisions",
        ),
    ):
        with safe_url.open_url(
            url,
            method="POST",
            data=over_default,
            max_bytes=1024,
            allow_redirects=False,
            allowed_hosts=frozenset({host}),
            max_post_bytes=safe_url.MAX_MULTIMODAL_POST_BODY_BYTES,
            transport=fake_transport,
        ) as resp:
            assert resp.status == 200
            assert resp.read() == b'{"ok":true}'

    assert len(transport_calls) == 2

    # Tighter custom cap <= 128 KiB works on any normal host and enforces the tighter cap.
    with pytest.raises(safe_url.TooLarge):
        safe_url.open_url(
            "https://api.example.org/submit",
            method="POST",
            data=b"12345",
            max_bytes=1024,
            max_post_bytes=4,
            transport=fake_transport,
        )


def test_safe_url_octal_ip_method_crlf_location_ssl_dns_budget_and_registry_pinning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket
    import ssl

    from essay_writer.research import resolvers, search

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")

    # 1. Ambiguous octal/hex/integer IPv4 literals blocked before DNS
    orig_open_url = safe_url.open_url
    orig_resolve_addresses = safe_url._resolve_addresses
    dns_called = False

    def forbid_dns(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal dns_called
        dns_called = True
        raise AssertionError("getaddrinfo must not run for non-canonical numeric IP literals")

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", forbid_dns)
    for bad_ip_url in (
        "http://0177.0.0.1/",
        "http://012.0.0.1/",
        "http://0x7f000001/",
        "http://2130706433/",
        "http://127.1/",
        "http://０１７７.０.０.１/",
        "http://１２７.０.０.１/",
        "http://①②⑦。⓪。⓪。①/",
    ):
        with pytest.raises(safe_url.BlockedURL):
            safe_url._checked_url(bad_ip_url)[0]
    assert dns_called is False

    # 2. HTTP method CRLF injection and raw Location control chars blocked
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: [PUBLIC_V4])
    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://api.example.org/",
            max_bytes=1024,
            method="GET /evil HTTP/1.1\r\nX-Injected: 1\r\n\r\n",
            transport=lambda _r, _t: FakeRaw(b"{}"),
        )

    handler = safe_url._GuardedRedirectHandler()
    req = urllib.request.Request("https://api.example.org/start")
    with pytest.raises(safe_url.BlockedURL):
        handler.http_error_302(
            req,
            io.BytesIO(b""),
            302,
            "Found",
            {"location": "https://api.example.org/a\r\nX-Injected: 1"},
        )

    # 3. allowed_hosts trims whitespace
    with safe_url.open_url(
        "https://api.openalex.org/works",
        max_bytes=1024,
        allowed_hosts=frozenset({" api.openalex.org "}),
        transport=lambda _r, _t: FakeRaw(b'{"ok":true}'),
    ) as resp:
        assert resp.status == 200

    # 4. SSLCertVerificationError is NOT misclassified as invalid request header, and _lookup_json catches OSError
    def raise_ssl(_req: Any, _timeout: float) -> Any:
        raise ssl.SSLCertVerificationError(1, "certificate verify failed")

    with pytest.raises(ssl.SSLCertVerificationError):
        safe_url.open_url("https://api.example.org/", max_bytes=1024, transport=raise_ssl)

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            ssl.SSLCertVerificationError(1, "certificate verify failed")
        ),
    )
    with pytest.raises(search.LookupRefused) as ssl_exc:
        search._get_json("https://api.openalex.org/works?search=test")
    assert "invalid request header" not in str(ssl_exc.value).casefold()
    assert "certificate verify failed" in str(ssl_exc.value).casefold()

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("connection reset")),
    )
    assert resolvers._lookup_json("https://api.crossref.org/works/10.1000/x") is None

    # 5. Registry calls pin allowed_hosts
    seen_hosts: list[frozenset[str] | None] = []

    def spy_open(url: str, **kwargs: Any) -> Any:
        seen_hosts.append(kwargs.get("allowed_hosts"))
        return safe_url.Response(200, {}, b"{}")

    monkeypatch.setattr(safe_url, "open_url", spy_open)
    search._get_json("https://api.openalex.org/works?search=test")
    search._get_json("https://api.consensus.app/v1/search?query=test")
    resolvers._lookup_json("https://api.crossref.org/works/10.1000/abc")
    resolvers._lookup_json("https://doi.org/api/handles/10.1000/abc")
    assert seen_hosts == [
        frozenset({"api.openalex.org"}),
        frozenset({"api.consensus.app"}),
        frozenset({"api.crossref.org"}),
        frozenset({"doi.org"}),
    ]

    # 6. _resolve_addresses respects max_attempts=1 and deadline_seconds
    dns_attempts = 0
    monkeypatch.setattr(safe_url, "open_url", orig_open_url)
    monkeypatch.setattr(safe_url, "_resolve_addresses", orig_resolve_addresses)

    def fail_dns(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal dns_attempts
        dns_attempts += 1
        raise socket.gaierror("fail")

    class _RecordingClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0
            self.slept: list[float] = []

        def now(self) -> float:
            return self.t

        def sleep(self, seconds: float) -> None:
            self.slept.append(seconds)
            self.t += seconds

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", fail_dns)
    clock = _RecordingClock()
    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://api.example.org/works",
            max_bytes=1024,
            max_attempts=1,
            deadline_seconds=0.01,
            clock=clock,
        )
    assert dns_attempts == 1
    assert clock.slept == []

    # 6b. Redirect hop inherits dns_clock (respecting max_attempts and deadline_seconds)
    redirect_dns_attempts = 0

    def selective_dns(host: str, *_args: Any, **_kwargs: Any) -> Any:
        nonlocal redirect_dns_attempts
        if host == "api.example.org":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_V4, 443))]
        redirect_dns_attempts += 1
        raise socket.gaierror("redirect host failed")

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", selective_dns)
    redirect_clock = _RecordingClock()

    def trigger_redirect_hop(req: urllib.request.Request, _timeout: float) -> Any:
        redir_handler = safe_url._GuardedRedirectHandler()
        redir_handler.redirect_request(
            req,
            io.BytesIO(b""),
            302,
            "Found",
            {"location": "https://redirect.example.org/next"},
            "https://redirect.example.org/next",
        )
        return FakeRaw(b"{}")

    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://api.example.org/start",
            max_bytes=1024,
            max_attempts=1,
            deadline_seconds=0.05,
            clock=redirect_clock,
            transport=trigger_redirect_hop,
        )
    assert redirect_dns_attempts == 1
    assert redirect_clock.slept == []

    # 7. Resolver error scrubbing removes resolved non-public IP addresses
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, clock=None: ["10.0.0.5"])
    reg_res = resolvers.check_two_registry_existence(doi="10.1000/ssrf-test")
    sb_res = snowball.openalex_snowball(["10.1000/ssrf-test"])
    assert all("10.0.0.5" not in err for err in reg_res["errors"] + sb_res["errors"])


def test_redirect_limit_allows_six_hops_and_refuses_seventh(monkeypatch):
    _public_dns(monkeypatch)
    assert safe_url.MAX_REDIRECTS == 6
    handler = safe_url._GuardedRedirectHandler()
    req = urllib.request.Request("https://api.example.org/hop-0")
    for hop in range(1, 7):
        nxt = handler.redirect_request(
            req, None, 302, "Found", {}, f"https://api.example.org/hop-{hop}"
        )
        assert nxt is not None
        assert nxt._safe_url_redirects == hop
        req = nxt
    with pytest.raises(safe_url.BlockedURL) as caught:
        handler.redirect_request(req, None, 302, "Found", {}, "https://api.example.org/hop-7")
    assert str(caught.value) == safe_url.REDIRECT_COPY


def test_http_to_https_redirect_allowed_and_https_to_http_refused(monkeypatch):
    _public_dns(monkeypatch)
    handler = safe_url._GuardedRedirectHandler()
    http_req = urllib.request.Request("http://api.example.org/paper")
    upgraded = handler.redirect_request(
        http_req, None, 301, "Moved", {}, "https://api.example.org/paper"
    )
    assert upgraded is not None
    assert upgraded.full_url == "https://api.example.org/paper"

    https_req = urllib.request.Request("https://api.example.org/paper")
    with pytest.raises(safe_url.BlockedURL):
        handler.redirect_request(https_req, None, 302, "Found", {}, "http://api.example.org/paper")


def test_response_url_populated_on_redirect_and_error(monkeypatch):
    _public_dns(monkeypatch)

    class _RedirectedRaw(FakeRaw):
        def __init__(self, body: bytes, final_url: str, headers: dict[str, str] | None = None):
            super().__init__(body, headers)
            self.url = final_url

        def geturl(self) -> str:
            return self.url

    monkeypatch.setattr(
        safe_url,
        "_open",
        lambda req, timeout: _RedirectedRaw(
            b"%PDF-1.4", "https://cdn.example.org/final.pdf", {"Content-Type": "application/pdf"}
        ),
    )
    with safe_url.open_url("https://api.example.org/start", max_bytes=1024) as resp:
        assert resp.url == "https://cdn.example.org/final.pdf"

    def raise_404(req, timeout):
        err = urllib.error.HTTPError(
            "https://cdn.example.org/gone.pdf",
            404,
            "Not Found",
            {"Content-Type": "text/html"},
            io.BytesIO(b"gone"),
        )
        raise err

    monkeypatch.setattr(safe_url, "_open", raise_404)
    with safe_url.open_url("https://api.example.org/start", max_bytes=1024) as resp404:
        assert resp404.status == 404
        assert resp404.url == "https://cdn.example.org/gone.pdf"


def test_ephemeral_cookies_carry_within_one_call_discarded_after_and_isolated(monkeypatch):
    import email.message
    import http.cookiejar

    _public_dns(monkeypatch)
    # Default opener must never carry a cookie processor or proxy/file/ftp/data handler.
    default_handlers = safe_url._opener().handlers
    assert not any(isinstance(h, urllib.request.HTTPCookieProcessor) for h in default_handlers)
    real_ephemeral = safe_url._build_ephemeral_cookie_opener()
    handler_types = tuple(type(h) for h in real_ephemeral.handlers)
    assert urllib.request.HTTPCookieProcessor in handler_types
    assert not any(
        issubclass(
            t,
            (
                urllib.request.ProxyHandler,
                urllib.request.FileHandler,
                urllib.request.FTPHandler,
                urllib.request.DataHandler,
            ),
        )
        for t in handler_types
    )

    seen_requests: list[tuple[str, str | None]] = []
    routes: dict[str, tuple[int, list[tuple[str, str]], bytes]] = {}

    class _FakeHTTPHandler(urllib.request.BaseHandler):
        handler_order = 100

        def _dispatch(self, req: urllib.request.Request) -> Any:
            seen_requests.append((req.full_url, req.get_header("Cookie")))
            status, header_pairs, body = routes[req.full_url]
            msg = email.message.Message()
            for k, v in header_pairs:
                msg.add_header(k, v)
            resp = urllib.response.addinfourl(io.BytesIO(body), msg, req.full_url, code=status)
            resp.reason = "OK" if status == 200 else "Found"
            resp.msg = resp.reason
            return resp

        https_open = _dispatch
        http_open = _dispatch

    def _make_test_opener():
        jar = safe_url._BoundedCookieJar()
        opener = urllib.request.OpenerDirector()
        for handler in (
            safe_url._GuardedRedirectHandler(),
            _FakeHTTPHandler(),
            urllib.request.HTTPCookieProcessor(jar),
            urllib.request.HTTPDefaultErrorHandler(),
            urllib.request.HTTPErrorProcessor(),
        ):
            opener.add_handler(handler)
        return opener

    monkeypatch.setattr(safe_url, "_build_ephemeral_cookie_opener", _make_test_opener)

    # 1. Redirect on Host A sets cookie -> carried to next hop on Host A -> discarded on next call.
    routes["https://host-a.example.org/step1"] = (
        302,
        [
            ("Location", "https://host-a.example.org/step2"),
            ("Set-Cookie", "sess=abc123; Path=/"),
        ],
        b"",
    )
    routes["https://host-a.example.org/step2"] = (
        200,
        [("Content-Type", "application/pdf")],
        b"%PDF-1.4 ok",
    )
    resp1 = safe_url.open_url(
        "https://host-a.example.org/step1", max_bytes=1024, use_ephemeral_cookies=True
    )
    assert resp1.status == 200
    assert resp1.url == "https://host-a.example.org/step2"
    assert seen_requests == [
        ("https://host-a.example.org/step1", None),
        ("https://host-a.example.org/step2", "sess=abc123"),
    ]

    # Second call gets a fresh empty jar — cookie from call 1 must not persist.
    seen_requests.clear()
    resp2 = safe_url.open_url(
        "https://host-a.example.org/step2", max_bytes=1024, use_ephemeral_cookies=True
    )
    assert resp2.status == 200
    assert seen_requests == [("https://host-a.example.org/step2", None)]

    # 2. Cross-host redirect from Host A to Host B must never leak Host A's cookie.
    seen_requests.clear()
    routes["https://host-a.example.org/to-b"] = (
        302,
        [
            ("Location", "https://host-b.example.org/paper.pdf"),
            ("Set-Cookie", "secret=hosta; Path=/"),
        ],
        b"",
    )
    routes["https://host-b.example.org/paper.pdf"] = (
        200,
        [("Content-Type", "application/pdf")],
        b"%PDF-1.4 b",
    )
    resp3 = safe_url.open_url(
        "https://host-a.example.org/to-b", max_bytes=1024, use_ephemeral_cookies=True
    )
    assert resp3.status == 200
    assert seen_requests == [
        ("https://host-a.example.org/to-b", None),
        ("https://host-b.example.org/paper.pdf", None),
    ]

    # 3. Private redirect hop is still refused when ephemeral cookies are enabled.
    monkeypatch.setattr(
        safe_url,
        "_resolve_addresses",
        lambda host, port, clock=None: ["127.0.0.1"] if host == "127.0.0.1" else [PUBLIC_V4],
    )
    routes["https://host-a.example.org/to-priv"] = (
        302,
        [("Location", "https://127.0.0.1/secret")],
        b"",
    )
    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://host-a.example.org/to-priv", max_bytes=1024, use_ephemeral_cookies=True
        )

    # 4. Bounded cookie jar caps count (<=16) and byte size (<=4096).
    jar = safe_url._BoundedCookieJar()

    def _mk_cookie(name: str, value: str) -> http.cookiejar.Cookie:
        return http.cookiejar.Cookie(
            version=0,
            name=name,
            value=value,
            port=None,
            port_specified=False,
            domain="example.org",
            domain_specified=False,
            domain_initial_dot=False,
            path="/",
            path_specified=True,
            secure=True,
            expires=None,
            discard=True,
            comment=None,
            comment_url=None,
            rest={},
            rfc2109=False,
        )

    for idx in range(25):
        jar.set_cookie(_mk_cookie(f"c{idx}", "v"))
    assert len(list(jar)) == safe_url.MAX_EPHEMERAL_COOKIES

    size_jar = safe_url._BoundedCookieJar()
    size_jar.set_cookie(_mk_cookie("huge", "x" * (safe_url.MAX_EPHEMERAL_COOKIE_BYTES + 10)))
    assert len(list(size_jar)) == 0
    size_jar.set_cookie(_mk_cookie("a", "x" * 2048))
    size_jar.set_cookie(_mk_cookie("b", "x" * 2048))
    assert len(list(size_jar)) == 1

    # 5. Host-only cookies do not leak to subdomains; .ac.uk supercookies are rejected.
    routes["https://example.org/ho"] = (
        302,
        [
            ("Location", "https://evil.example.org/dest"),
            ("Set-Cookie", "ho=secret; Path=/"),
        ],
        b"",
    )
    routes["https://evil.example.org/dest"] = (
        200,
        [("Content-Type", "application/pdf")],
        b"%PDF-1.4",
    )
    seen_requests.clear()
    safe_url.open_url("https://example.org/ho", max_bytes=1024, use_ephemeral_cookies=True)
    assert seen_requests == [
        ("https://example.org/ho", None),
        ("https://evil.example.org/dest", None),
    ]

    routes["https://evil.ac.uk/super"] = (
        302,
        [
            ("Location", "https://oxford.ac.uk/paper.pdf"),
            ("Set-Cookie", "super=bad; Domain=.ac.uk; Path=/"),
        ],
        b"",
    )
    routes["https://oxford.ac.uk/paper.pdf"] = (
        200,
        [("Content-Type", "application/pdf")],
        b"%PDF-1.4",
    )
    seen_requests.clear()
    safe_url.open_url("https://evil.ac.uk/super", max_bytes=1024, use_ephemeral_cookies=True)
    assert seen_requests == [
        ("https://evil.ac.uk/super", None),
        ("https://oxford.ac.uk/paper.pdf", None),
    ]

    # 6. Oversized cookie attributes (comment/rest/path/domain) count toward byte cap.
    attr_jar = safe_url._BoundedCookieJar()
    big_attr_cookie = _mk_cookie("k", "v")
    big_attr_cookie.comment = "c" * (safe_url.MAX_EPHEMERAL_COOKIE_BYTES + 1)
    attr_jar.set_cookie(big_attr_cookie)
    assert len(list(attr_jar)) == 0
    big_rest_cookie = _mk_cookie("k2", "v2")
    big_rest_cookie._rest = {"ext": "r" * (safe_url.MAX_EPHEMERAL_COOKIE_BYTES + 1)}
    attr_jar.set_cookie(big_rest_cookie)
    assert len(list(attr_jar)) == 0

    # 7. Caller-supplied Cookie header is stripped on cross-host redirect.
    routes["https://host-a.example.org/caller-cookie"] = (
        302,
        [("Location", "https://host-b.example.org/paper.pdf")],
        b"",
    )
    seen_requests.clear()
    safe_url.open_url(
        "https://host-a.example.org/caller-cookie",
        max_bytes=1024,
        headers={"Cookie": "caller=secret"},
        use_ephemeral_cookies=True,
    )
    assert seen_requests == [
        ("https://host-a.example.org/caller-cookie", "caller=secret"),
        ("https://host-b.example.org/paper.pdf", None),
    ]

    # 8. Malformed Response.url falls back to the validated request URL.
    class _BadUrlRaw(FakeRaw):
        def __init__(self, bad_url: str) -> None:
            super().__init__(b"{}")
            self.url = bad_url

    for bad_url in (
        "javascript:alert(1)",
        "https://user@example.org/x",
        "https://example.org/bad\r\nurl",
        "https://example.org/" + ("a" * (safe_url.MAX_URL_LENGTH + 1)),
    ):
        monkeypatch.setattr(safe_url, "_open", lambda req, timeout, u=bad_url: _BadUrlRaw(u))
        resp_bad = safe_url.open_url("https://api.example.org/clean", max_bytes=1024)
        assert resp_bad.url == "https://api.example.org/clean"


def test_open_url_and_retry_after_reject_huge_ints_without_overflow_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)
    huge_pos = 10**400
    huge_neg = -(10**400)

    for bad in (huge_pos, huge_neg):
        with pytest.raises(ValueError, match="deadline_seconds"):
            safe_url.open_url(
                "https://api.example.org/huge",
                max_bytes=1024,
                deadline_seconds=bad,
                transport=lambda _req, _t: FakeRaw(b"{}"),
            )
        for kw in (
            {"timeout": bad},
            {"connect_timeout": bad},
            {"read_timeout": bad},
        ):
            with pytest.raises(ValueError, match="timeout"):
                safe_url.open_url(
                    "https://api.example.org/huge",
                    max_bytes=1024,
                    transport=lambda _req, _t: FakeRaw(b"{}"),
                    **kw,
                )

    assert safe_url._retry_after_seconds({"Retry-After": str(huge_pos)}) is None
    assert safe_url._retry_after_seconds({"Retry-After": str(huge_neg)}) is None

    def _raise_overflow(_val: Any) -> float:
        raise OverflowError("float overflow")

    monkeypatch.setattr(safe_url, "float", _raise_overflow, raising=False)
    assert safe_url._retry_after_seconds({"Retry-After": "10"}) is None


def test_is_quota_cap_body_fails_closed_on_huge_json_integer() -> None:
    huge = b'{"n": ' + (b"9" * 5000) + b"}"
    assert safe_url.is_quota_cap_body(huge) is False
    huge_with_phrase = b'{"error": "hard_cap_reached", "n": ' + (b"9" * 5000) + b"}"
    assert safe_url.is_quota_cap_body(huge_with_phrase) is True


def test_http_429_inspection_caps_read_and_closes_without_draining(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _public_dns(monkeypatch)

    class _CountingClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0

        def now(self) -> float:
            return self.t

        def sleep(self, seconds: float) -> None:
            self.t += seconds

    class _TrackedStream:
        def __init__(self, payload: bytes, *, status: int = 429) -> None:
            self.status = status
            self.headers: dict[str, str] = {"Content-Length": str(len(payload))}
            self._data = payload
            self._pos = 0
            self.bytes_read = 0
            self.closed = False

        def read(self, size: int = -1) -> bytes:
            if size is None or size < 0:
                chunk = self._data[self._pos :]
            else:
                chunk = self._data[self._pos : self._pos + size]
            self._pos += len(chunk)
            self.bytes_read += len(chunk)
            return chunk

        def close(self) -> None:
            self.closed = True

    big_transient = b"busy " * 20_000  # 100 KB > 16 KiB
    streams_resp: list[_TrackedStream] = []

    def _resp_429(_req: Any, _t: float) -> _TrackedStream:
        stream = _TrackedStream(big_transient, status=429)
        streams_resp.append(stream)
        return stream

    with pytest.raises(safe_url.GaveUp) as caught_resp:
        safe_url.open_url(
            "https://api.example.org/rl-resp",
            max_bytes=2 * 1024 * 1024,
            max_attempts=2,
            clock=_CountingClock(),
            transport=_resp_429,
        )
    assert caught_resp.value.status == 429
    assert len(streams_resp) == 2
    assert all(s.closed for s in streams_resp)
    assert all(s.bytes_read <= 16_384 for s in streams_resp)

    # HTTPError branch also caps inspection to min(max_bytes, 16_384) and closes before retry.
    streams_err: list[_TrackedStream] = []

    def _http_err_429(req: urllib.request.Request, _t: float) -> Any:
        stream = _TrackedStream(big_transient, status=429)
        streams_err.append(stream)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, stream)  # type: ignore[arg-type]

    with pytest.raises(safe_url.GaveUp) as caught_err:
        safe_url.open_url(
            "https://api.example.org/rl-err",
            max_bytes=2 * 1024 * 1024,
            max_attempts=2,
            clock=_CountingClock(),
            transport=_http_err_429,
        )
    assert caught_err.value.status == 429
    assert len(streams_err) == 2
    assert all(s.closed for s in streams_err)
    assert all(s.bytes_read <= 16_384 for s in streams_err)

    # Smaller max_bytes caps below 16_384.
    small_streams: list[_TrackedStream] = []

    def _small_429(_req: Any, _t: float) -> _TrackedStream:
        stream = _TrackedStream(b"z" * 8_192, status=429)
        small_streams.append(stream)
        return stream

    with pytest.raises(safe_url.GaveUp):
        safe_url.open_url(
            "https://api.example.org/rl-small",
            max_bytes=512,
            max_attempts=1,
            clock=_CountingClock(),
            transport=_small_429,
        )
    assert small_streams[0].closed is True
    assert small_streams[0].bytes_read <= 512

    # Quota-cap phrase in first 16 KiB returns immediately without retrying or draining.
    quota_payload = b'{"error": "hard_cap_reached", "pad": "' + (b"x" * 50_000) + b'"}'
    quota_streams: list[_TrackedStream] = []

    def _quota_429(_req: Any, _t: float) -> _TrackedStream:
        stream = _TrackedStream(quota_payload, status=429)
        quota_streams.append(stream)
        return stream

    resp = safe_url.open_url(
        "https://api.example.org/rl-quota",
        max_bytes=2 * 1024 * 1024,
        max_attempts=3,
        clock=_CountingClock(),
        transport=_quota_429,
    )
    assert resp.status == 429
    assert len(quota_streams) == 1
    assert quota_streams[0].closed is True
    assert quota_streams[0].bytes_read <= 16_384
    assert len(resp.read()) <= 16_384


def test_redirect_handler_propagates_and_enforces_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ManualClock(safe_url.Clock):
        def __init__(self, t: float = 10.0) -> None:
            self.t = t

        def now(self) -> float:
            return self.t

    clock = _ManualClock(10.0)
    monkeypatch.setattr(safe_url, "_resolve_addresses", lambda host, port, c=None: [PUBLIC_V4])
    handler = safe_url._GuardedRedirectHandler()

    # 1. Remaining time shrinks _connect_timeout, _read_timeout, and propagates _safe_url_deadline_at.
    req = urllib.request.Request("https://api.example.org/start")
    req._safe_url_clock = clock  # type: ignore[attr-defined]
    req._safe_url_deadline_at = 12.5  # type: ignore[attr-defined]
    req._connect_timeout = 10.0  # type: ignore[attr-defined]
    req._read_timeout = 10.0  # type: ignore[attr-defined]
    req.timeout = 10.0  # type: ignore[attr-defined]

    redirected = handler.redirect_request(
        req, None, 302, "Found", {}, "https://cdn.example.org/next"
    )
    assert redirected is not None
    assert redirected._safe_url_deadline_at == 12.5  # type: ignore[attr-defined]
    assert redirected._connect_timeout == pytest.approx(2.5)  # type: ignore[attr-defined]
    assert redirected._read_timeout == pytest.approx(2.5)  # type: ignore[attr-defined]

    # 2. Exhausted deadline aborts in redirect_request before resolving DNS.
    dns_called = False

    def _no_dns(_host: str, _port: int, _c: Any = None) -> list[str]:
        nonlocal dns_called
        dns_called = True
        return [PUBLIC_V4]

    monkeypatch.setattr(safe_url, "_resolve_addresses", _no_dns)
    clock.t = 13.0
    with pytest.raises(TimeoutError):
        handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.example.org/late")
    assert dns_called is False

    # 3. http_error_302 checks deadline again after redirect_request (e.g., DNS spent time) and caps open timeout.
    opened: list[float | None] = []

    class _FakeParent:
        def open(self, new_req: Any, timeout: Any = None) -> str:
            opened.append(timeout)
            return "ok"

    handler.add_parent(_FakeParent())  # type: ignore[arg-type]

    def _slow_dns(_host: str, _port: int, _c: Any = None) -> list[str]:
        clock.t += 1.5
        return [PUBLIC_V4]

    monkeypatch.setattr(safe_url, "_resolve_addresses", _slow_dns)
    clock.t = 10.0
    fp_ok = FakeRaw(b"")
    assert (
        handler.http_error_302(
            req, fp_ok, 302, "Found", {"location": "https://cdn.example.org/slow-ok"}
        )
        == "ok"
    )
    assert fp_ok.closed is True
    assert opened == [pytest.approx(1.0)]

    def _expired_dns(_host: str, _port: int, _c: Any = None) -> list[str]:
        clock.t += 3.0
        return [PUBLIC_V4]

    monkeypatch.setattr(safe_url, "_resolve_addresses", _expired_dns)
    clock.t = 10.0
    opened.clear()
    fp_exp = FakeRaw(b"")
    with pytest.raises(TimeoutError):
        handler.http_error_302(
            req, fp_exp, 302, "Found", {"location": "https://cdn.example.org/slow-expired"}
        )
    assert fp_exp.closed is True
    assert opened == []


def test_read_capped_prefers_read1_shrinks_socket_timeout_and_falls_back_to_read() -> None:
    class _ManualClock(safe_url.Clock):
        def __init__(self) -> None:
            self.t = 0.0

        def now(self) -> float:
            return self.t

    class _FakeSock:
        def __init__(self) -> None:
            self.timeouts: list[float] = []

        def settimeout(self, timeout: float) -> None:
            self.timeouts.append(timeout)

    # 1. Direct read1() with wrapped socket.
    clock1 = _ManualClock()
    sock1 = _FakeSock()

    class _Read1Stream:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.fp = type("_Inner", (), {"raw": type("_Raw", (), {"_sock": sock1})()})()
            self._chunks = [b"hello ", b"world", b""]

        def read1(self, size: int = -1) -> bytes:
            self.calls.append(f"read1:{size}")
            clock1.t += 0.4
            return self._chunks.pop(0)

        def read(self, _size: int = -1) -> bytes:
            raise AssertionError("read() must not be called when read1() is available")

    s1 = _Read1Stream()
    data1 = safe_url._read_capped(s1, {}, 1024, clock=clock1, deadline_at=1.0)
    assert data1 == b"hello world"
    assert len(s1.calls) == 3
    assert sock1.timeouts == [pytest.approx(1.0), pytest.approx(0.6), pytest.approx(0.2)]

    # 2. raw.fp.read1() when wrapper itself lacks read1().
    clock2 = _ManualClock()
    sock2 = _FakeSock()

    class _FpRead1:
        def __init__(self) -> None:
            self.calls = 0
            self.raw = type("_Raw", (), {"_sock": sock2})()
            self._chunks = [b"abc", b""]

        def read1(self, _size: int = -1) -> bytes:
            self.calls += 1
            clock2.t += 0.25
            return self._chunks.pop(0)

    class _WrapperNoRead1:
        def __init__(self) -> None:
            self.fp = _FpRead1()

        def read(self, _size: int = -1) -> bytes:
            raise AssertionError("read() must not be called when fp.read1() is available")

    w2 = _WrapperNoRead1()
    data2 = safe_url._read_capped(w2, {}, 1024, clock=clock2, deadline_at=0.5)
    assert data2 == b"abc"
    assert w2.fp.calls == 2
    assert sock2.timeouts == [pytest.approx(0.5), pytest.approx(0.25)]

    # 3. Fallback to read() when neither raw nor raw.fp defines read1().
    clock3 = _ManualClock()
    sock3 = _FakeSock()

    class _PlainStream:
        def __init__(self) -> None:
            self.sock = sock3
            self.reads = 0
            self._chunks = [b"xy", b""]

        def read(self, _size: int = -1) -> bytes:
            self.reads += 1
            clock3.t += 0.9995
            return self._chunks.pop(0)

    s3 = _PlainStream()
    data3 = safe_url._read_capped(s3, {}, 1024, clock=clock3, deadline_at=1.0)
    assert data3 == b"xy"
    assert s3.reads == 2
    assert sock3.timeouts == [pytest.approx(1.0), pytest.approx(0.001)]

    # 4. Never widens an existing shorter socket timeout under a longer deadline, then shrinks when remaining < initial.
    clock4 = _ManualClock()

    class _BoundedSock:
        def __init__(self, initial: float) -> None:
            self._timeout = initial
            self.timeouts: list[float] = []

        def gettimeout(self) -> float:
            return self._timeout

        def settimeout(self, timeout: float) -> None:
            self._timeout = timeout
            self.timeouts.append(timeout)

    sock4 = _BoundedSock(5.0)

    class _LongBudgetStream:
        def __init__(self) -> None:
            self.sock = sock4
            self._steps = [(b"a", 1.0), (b"b", 56.5), (b"", 0.0)]

        def read1(self, _size: int = -1) -> bytes:
            chunk, dt = self._steps.pop(0)
            clock4.t += dt
            return chunk

    data4 = safe_url._read_capped(_LongBudgetStream(), {}, 1024, clock=clock4, deadline_at=60.0)
    assert data4 == b"ab"
    assert sock4.timeouts == [pytest.approx(5.0), pytest.approx(5.0), pytest.approx(2.5)]
    assert all(t <= 5.0 for t in sock4.timeouts)
