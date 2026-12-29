"""Hardened stdlib HTTPS transport enforcing SSRF/metadata denial and byte caps."""

from __future__ import annotations

import http.client
import ipaddress
import math
import os
import socket
import ssl
import time
import urllib.parse
from pathlib import Path
from typing import Final

from decision_model.scrubber import DefaultTextScrubber
from decision_model.types import (
    TextScrubber,
    TransportError,
    TransportRequest,
    TransportResponse,
)

MAX_URL_LENGTH: Final[int] = 4096
MAX_RESOLVED_ADDRESSES: Final[int] = 8
_READ_CHUNK: Final[int] = 64 * 1024
_IPV6_ULA: Final[ipaddress.IPv6Network] = ipaddress.IPv6Network("fc00::/7")
_IPV6_NAT64: Final[ipaddress.IPv6Network] = ipaddress.IPv6Network("64:ff9b::/96")
_CA_FALLBACKS: Final[tuple[str, ...]] = (
    "/etc/ssl/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
)
_PREFERRED_TLS_GROUPS: Final[tuple[str, ...]] = (
    "X25519MLKEM768",
    "SecP256r1MLKEM768",
    "SecP384r1MLKEM1024",
    "x25519",
    "secp384r1",
    "secp256r1",
)


def _configure_tls_context(context: ssl.SSLContext) -> ssl.SSLContext:
    """Enforce TLS 1.2+ and prefer hybrid PQ key exchange groups when supported."""
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    get_groups = getattr(context, "get_groups", None)
    set_groups = getattr(context, "set_groups", None)
    if callable(get_groups) and callable(set_groups):
        try:
            raw_groups = get_groups()
        except (NotImplementedError, ssl.SSLError, OSError, ValueError):
            raw_groups = ()
        if isinstance(raw_groups, (list, tuple, set)):
            supported = {group.casefold(): group for group in raw_groups if isinstance(group, str)}
            chosen = [
                supported[name.casefold()]
                for name in _PREFERRED_TLS_GROUPS
                if name.casefold() in supported
            ]
            if chosen:
                try:
                    set_groups(":".join(chosen))
                except (NotImplementedError, ssl.SSLError, ValueError):
                    pass
    return context


def _build_ssl_context() -> ssl.SSLContext:
    env_ca = os.environ.get("SSL_CERT_FILE", "").strip()
    cafile: str | None = None
    if env_ca and Path(env_ca).is_file():
        cafile = env_ca
    else:
        default_paths = ssl.get_default_verify_paths()
        if not default_paths.cafile or not Path(default_paths.cafile).is_file():
            for candidate in _CA_FALLBACKS:
                if Path(candidate).is_file():
                    cafile = candidate
                    break
    ctx = ssl.create_default_context(cafile=cafile)
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return _configure_tls_context(ctx)


def _is_public_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return _is_public_ip(str(addr.ipv4_mapped))
        if addr in _IPV6_NAT64:
            return _is_public_ip(str(ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)))
        if addr in _IPV6_ULA:
            return False
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    ):
        return False
    return addr.is_global


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to a validated IP while preserving TLS SNI and Host header."""

    def __init__(
        self,
        *,
        connect_ip: str,
        server_hostname: str,
        port: int,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host=server_hostname, port=port, timeout=timeout, context=context)
        self._connect_ip = connect_ip
        self._server_hostname = server_hostname
        self._ssl_ctx = context

    def connect(self) -> None:
        sock = socket.create_connection((self._connect_ip, self.port), self.timeout)
        try:
            self.sock = self._ssl_ctx.wrap_socket(sock, server_hostname=self._server_hostname)
        except Exception:
            sock.close()
            raise


class SafeStdlibTransport:
    """Default standalone ``Transport`` with strict HTTPS, allowlist, SSRF, and byte-cap checks."""

    def __init__(
        self,
        *,
        scrubber: TextScrubber | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._scrubber = scrubber or DefaultTextScrubber()
        self._ssl_context = ssl_context

    def _scrub(self, text: str) -> str:
        return self._scrubber.scrub(text)

    def _validate_url(self, request: TransportRequest) -> tuple[str, int, str]:
        url = request.url
        if not isinstance(url, str) or not url or len(url) > MAX_URL_LENGTH:
            raise TransportError("refused", "URL missing or exceeds maximum length")
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.casefold() != "https":
            raise TransportError("refused", "Only https URLs are permitted")
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            raise TransportError("refused", "URL userinfo is not permitted")
        hostname = (parsed.hostname or "").strip().casefold()
        if not hostname:
            raise TransportError("refused", "URL hostname is missing")
        allowed = {h.strip().casefold() for h in request.allowed_hosts if h.strip()}
        if not allowed or hostname not in allowed:
            raise TransportError("refused", f"Host {self._scrub(hostname)} is not allowlisted")
        try:
            port = parsed.port if parsed.port is not None else 443
        except ValueError as exc:
            raise TransportError("refused", "Invalid URL port") from exc
        if port != 443:
            raise TransportError("refused", "Only port 443 is permitted")
        path = parsed.path or "/"
        target = f"{path}?{parsed.query}" if parsed.query else path
        return hostname, port, target

    def _resolve_public_ip(self, hostname: str, port: int) -> str:
        # stdlib socket.getaddrinfo() has no timeout argument; hosts needing bounded DNS use an injected Transport.
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise TransportError("network_error", self._scrub(f"DNS lookup failed: {exc}")) from exc
        if not infos:
            raise TransportError("network_error", "DNS returned no addresses")
        seen: list[str] = []
        for info in infos[:MAX_RESOLVED_ADDRESSES]:
            sockaddr: object = info[4]
            if not isinstance(sockaddr, tuple) or not sockaddr:
                continue
            raw_ip = str(sockaddr[0]).split("%", 1)[0]
            if not _is_public_ip(raw_ip):
                raise TransportError("refused", "Host resolved to a non-public IP address")
            if raw_ip not in seen:
                seen.append(raw_ip)
        if not seen:
            raise TransportError("refused", "Host resolved to no usable public IP address")
        return seen[0]

    def send(self, request: TransportRequest) -> TransportResponse:
        if request.allow_redirects:
            raise TransportError("refused", "Redirects are forbidden")
        if (
            isinstance(request.deadline_seconds, bool)
            or not isinstance(request.deadline_seconds, (int, float))
            or not math.isfinite(float(request.deadline_seconds))
            or float(request.deadline_seconds) <= 0.0
        ):
            raise TransportError("timeout", "Request deadline expired")
        if len(request.body) > request.max_request_bytes:
            raise TransportError("too_large", "Request body exceeds max_request_bytes")
        deadline_at = time.monotonic() + float(request.deadline_seconds)
        hostname, port, target = self._validate_url(request)
        connect_ip = self._resolve_public_ip(hostname, port)
        remaining = deadline_at - time.monotonic()
        if remaining <= 0.0:
            raise TransportError("timeout", "Request deadline expired")
        ctx = self._ssl_context if self._ssl_context is not None else _build_ssl_context()
        conn = _PinnedHTTPSConnection(
            connect_ip=connect_ip,
            server_hostname=hostname,
            port=port,
            timeout=remaining,
            context=ctx,
        )
        headers = dict(request.headers)
        headers.setdefault("Host", hostname)
        headers["Accept-Encoding"] = "identity"
        try:
            conn.request(request.method, target, body=request.body or None, headers=headers)
            remaining = deadline_at - time.monotonic()
            if remaining <= 0.0:
                raise TransportError("timeout", "Request deadline expired")
            if getattr(conn, "sock", None) is not None:
                conn.sock.settimeout(remaining)
            resp = conn.getresponse()
            status = int(resp.status)
            resp_headers = {str(k): str(v) for k, v in resp.getheaders()}
            if 300 <= status <= 399:
                raise TransportError(
                    "refused",
                    f"Redirect response ({status}) refused",
                    status=status,
                    headers=resp_headers,
                )
            declared_len = resp.getheader("Content-Length")
            if declared_len is not None:
                try:
                    if int(declared_len.strip()) > request.max_response_bytes:
                        raise TransportError(
                            "too_large",
                            "Declared Content-Length exceeds max_response_bytes",
                            status=status,
                            headers=resp_headers,
                        )
                except ValueError:
                    pass
            chunks: list[bytes] = []
            total = 0
            while True:
                remaining = deadline_at - time.monotonic()
                if remaining <= 0.0:
                    raise TransportError("timeout", "Request deadline expired")
                if getattr(conn, "sock", None) is not None:
                    conn.sock.settimeout(remaining)
                chunk = resp.read(_READ_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > request.max_response_bytes:
                    raise TransportError(
                        "too_large",
                        "Response body exceeds max_response_bytes",
                        status=status,
                        headers=resp_headers,
                    )
                chunks.append(chunk)
            return TransportResponse(status=status, headers=resp_headers, body=b"".join(chunks))
        except TransportError:
            raise
        except TimeoutError as exc:
            raise TransportError("timeout", self._scrub(str(exc))) from exc
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise TransportError("network_error", self._scrub(str(exc))) from exc
        finally:
            conn.close()
