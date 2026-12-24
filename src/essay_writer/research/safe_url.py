"""SSRF and download-size guard for every remote URL this package opens.

The six URL opens in downloads, dig, and resolvers go through open_url.
Only http and https are allowed. The host must resolve, and every address it
resolves to must be public: loopback, private, link-local, reserved,
multicast, unspecified, and IPv6 ULA addresses are refused before a
connection is made. An operator may opt in to subnets of the fake-IP range
198.18.0.0/15. One invalid or wider network disables that opt-in. A private opener re-validates every redirect Location
with the same rules, refuses a downgrade or cross-scheme redirect (allowing
one-way http -> https), and allows at most six redirects. A response is read
whole up to max_bytes; a declared
Content-Length or a streamed body over the cap raises TooLarge instead of
returning a truncated payload. Callers map a refusal onto their existing
empty download / None behaviour, so nothing here reaches an MCP tool as an
exception.

The connection is opened to an address that passed that check. TLS SNI and
the HTTP Host header stay the original hostname, including when the address
is in the trusted fake-IP range. The https certificate check stays on.
"""

from __future__ import annotations

import errno
import http.client
import http.cookiejar
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import string
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, Literal

from decision_model.types import MAX_POST_BODY_BYTES as MAX_POST_BODY_BYTES
from essay_writer.diagnostics.incident import note
from essay_writer.workspace import setup_store

HTTP_SCHEMES = frozenset({"http", "https"})
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_REDIRECTS = 6
MAX_EPHEMERAL_COOKIES = 16
MAX_EPHEMERAL_COOKIE_BYTES = 4096
MAX_RESOLVED_ADDRESSES = 8
MAX_URL_LENGTH = 4096
MAX_MULTIMODAL_POST_BODY_BYTES = 6 * 1024 * 1024
MULTIMODAL_POST_ALLOWED_HOSTS = frozenset(
    {"aiplatform.googleapis.com", "generativelanguage.googleapis.com"}
)
DEFAULT_TIMEOUT = 20.0
READ_ATTEMPTS = 3
MAX_RETRY_AFTER = 5.0
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504, 529})
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+\-.^_`|~]+$")
_HTTP_METHOD_RE = re.compile(r"^[A-Za-z]{1,16}$")
_AMBIGUOUS_IPV4_LABEL_RE = re.compile(r"^(?:0[xX][0-9A-Fa-f]+|[0-9]+)$")
TIMEOUT_COPY = "The look-up timed out. Try this look-up again."
RATE_COPY = "The look-up is busy. Try this look-up again."
SERVER_COPY = "The look-up service failed. Try this look-up again."
DNS_COPY = "The host did not resolve. Check the address and try again."
OFFLINE_COPY = "The look-up did not answer. Try this look-up again."
REDIRECT_COPY = "The address redirected too many times. Use a direct link."
TOO_LARGE_COPY = "The file is larger than the cap. Use a smaller file."
TRUSTED_EGRESS_ENV = "ESSAY_WRITER_TRUSTED_EGRESS"
_FAKE_IP_NETWORK = ipaddress.IPv4Network("198.18.0.0/15")
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_READ_CHUNK = 64 * 1024
_SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-goog-api-key",
        "x-goog-user-project",
        "cookie",
    }
)
_QUOTA_CAP_PHRASES = (
    "hard_cap_reached",
    "hard cap",
    "usage cap",
    "usage limit",
    "monthly cap",
    "monthly limit",
    "credit limit",
    "credits exhausted",
    "out of credits",
    "plan limit",
    "spending limit",
)
_QUOTA_QUALIFIERS = ("cap", "limit", "exceed", "reach", "exhaust", "period", "usage")


def is_quota_cap_text(text: str) -> bool:
    """True when error text describes a billing or usage quota cap rather than transient throttling."""
    if not isinstance(text, str) or not text.strip():
        return False
    folded = text.casefold()
    if any(phrase in folded for phrase in _QUOTA_CAP_PHRASES):
        return True
    if "billing" in folded and any(word in folded for word in _QUOTA_QUALIFIERS):
        return True
    return "quota" in folded and any(word in folded for word in _QUOTA_QUALIFIERS)


def is_quota_cap_body(body: bytes) -> bool:
    """True when an HTTP 429 body signals a billing or quota cap."""
    if not body:
        return False
    sample = body[:16384].decode("utf-8", errors="ignore")
    if not sample.strip():
        return False
    try:
        payload = json.loads(sample)
    except (json.JSONDecodeError, RecursionError):
        payload = None
    if isinstance(payload, dict):
        for key in ("error", "code", "type", "detail", "message"):
            value = payload.get(key)
            if isinstance(value, str) and is_quota_cap_text(value):
                return True
            if isinstance(value, dict):
                for nested_key in ("code", "type", "detail", "message"):
                    nested_val = value.get(nested_key)
                    if isinstance(nested_val, str) and is_quota_cap_text(nested_val):
                        return True
    return is_quota_cap_text(sample)


def resolver_mode() -> str:
    """Active resolver mode ('live', 'fixture', or 'off')."""
    return os.environ.get("ESSAY_WRITER_RESOLVERS", "live").strip().casefold() or "live"


class Refused(urllib.error.URLError):
    """A fetch this module refuses. Subclasses URLError so callers catch it."""

    def __str__(self) -> str:
        if isinstance(self.reason, str):
            return self.reason
        return super().__str__()


class BlockedURL(Refused):
    """The URL or one of its redirect hops is not a public http(s) address."""


class TooLarge(Refused):
    """The response is larger than the caller's byte cap. No truncated body."""


class GaveUp(Refused):
    """A read failed after its bounded attempts. The body was not returned."""

    def __init__(
        self,
        reason: str | BaseException,
        *,
        status: int | None = None,
        headers: Any = None,
    ) -> None:
        super().__init__(reason)
        self.status: int | None = (
            status if isinstance(status, int) and not isinstance(status, bool) else None
        )
        if headers is not None and hasattr(headers, "items"):
            self.headers: dict[str, str] = {str(k): str(v) for k, v in headers.items()}
        else:
            self.headers = {}


class Clock:
    """Monotonic time. A test clock records sleep and does not wait on the wall."""

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class _BoundedClock(Clock):
    """Clock wrapper carrying DNS attempt and deadline bounds without changing _resolve_addresses arity."""

    def __init__(
        self,
        inner: Clock,
        *,
        max_attempts: int,
        deadline_at: float | None,
    ) -> None:
        self._inner = inner
        self._max_attempts = max_attempts
        self._deadline_at = deadline_at

    def now(self) -> float:
        return self._inner.now()

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


_CLOCK = Clock()
Transport = Callable[[urllib.request.Request, float], Any]


class Response:
    """A fully read response. Callers keep their ``with ... as response`` shape."""

    def __init__(self, status: int, headers: Any, body: bytes, url: str = "") -> None:
        self.status = status
        self.headers = headers
        self.code = status
        self.url = url
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _trusted_networks() -> tuple[ipaddress.IPv4Network, ...]:
    """Subnets of 198.18.0.0/15, the standard proxy fake-IP range.

    Empty by default. Set ESSAY_WRITER_TRUSTED_EGRESS (environment or the
    setup secrets file) only on a host whose proxy or DNS is trusted. A
    token that is not a subnet of that range, including a supernet, a
    private range, or text that is not a network, disables the opt-in.
    """
    raw = os.environ.get(TRUSTED_EGRESS_ENV, "").strip()
    if not raw:
        try:
            raw = (setup_store.read_setup_secret(TRUSTED_EGRESS_ENV) or "").strip()
        except Exception:
            raw = ""
    if not raw:
        return ()
    networks: list[ipaddress.IPv4Network] = []
    for part in re.split(r"[,\s]+", raw):
        if not part:
            continue
        try:
            network = ipaddress.ip_network(part, strict=False)
        except ValueError:
            return ()
        if not isinstance(network, ipaddress.IPv4Network) or not network.subnet_of(
            _FAKE_IP_NETWORK
        ):
            return ()
        networks.append(network)
    return tuple(networks)


def _unwrap_ip(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped
        if mapped is not None:
            return mapped
        if address in _NAT64_WELL_KNOWN:
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address


def _fake_ip_hint(address: str) -> str:
    """Tell the operator how to opt in when the blocked address is fake-IP."""
    try:
        parsed: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(address)
    except ValueError:
        return ""
    parsed = _unwrap_ip(parsed)
    if parsed not in _FAKE_IP_NETWORK:
        return ""
    return (
        " If this host uses a trusted proxy with fake-IP DNS in 198.18.0.0/15, "
        "set ESSAY_WRITER_TRUSTED_EGRESS to a subnet of that range. "
        "Other ranges are not accepted."
    )


def _public_address(
    raw: str,
    trusted: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (),
) -> bool:
    """True when a resolved address is public, or in a trusted egress network."""
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return False
    address = _unwrap_ip(address)
    if any(address.version == network.version and address in network for network in trusted):
        return True
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or (isinstance(address, ipaddress.IPv6Address) and address.is_site_local)
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        or not address.is_global
    ):
        return False
    return True


def _note_read(code: str, *, disposition: str) -> None:

    severity = "info" if disposition == "retry" else "warn"
    note(code, severity=severity, disposition=disposition, tool="read", step="fetch")


def _retryable(exc: BaseException) -> bool:
    """True for a timeout, a DNS error, or a dropped connection. A refusal is not."""
    if isinstance(exc, (Refused, ssl.SSLCertVerificationError)):
        return False
    if isinstance(exc, (TimeoutError, socket.timeout, socket.gaierror, http.client.HTTPException)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, BaseException):
            return _retryable(reason)
        return True
    return isinstance(exc, OSError)


def _failure_copy(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return TIMEOUT_COPY
    if isinstance(exc, socket.gaierror):
        return DNS_COPY
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, BaseException):
        return _failure_copy(exc.reason)
    return OFFLINE_COPY


def _status_copy(status: int) -> str:
    if status == 429:
        return RATE_COPY
    return SERVER_COPY


def _is_ambiguous_ip_literal_candidate(host: str, *, reject_canonical_ipv4: bool = False) -> bool:
    stripped = host.rstrip(".")
    if not stripped or ":" in stripped:
        return False
    try:
        ipaddress.IPv4Address(stripped)
        return reject_canonical_ipv4
    except ValueError:
        pass
    parts = stripped.split(".")
    return 1 <= len(parts) <= 4 and all(
        _AMBIGUOUS_IPV4_LABEL_RE.fullmatch(part) is not None for part in parts
    )


def _is_ambiguous_ip_literal(host: str) -> bool:
    """True for non-canonical numeric IPv4 literals (octal, hex, integer, shorthand, or non-ASCII)."""
    if _is_ambiguous_ip_literal_candidate(host, reject_canonical_ipv4=False):
        return True
    non_ascii = not host.isascii()
    nfkc = (
        unicodedata.normalize("NFKC", host)
        .replace("\u3002", ".")
        .replace("\uff0e", ".")
        .replace("\uff61", ".")
    )
    if (non_ascii or nfkc != host) and _is_ambiguous_ip_literal_candidate(
        nfkc, reject_canonical_ipv4=True
    ):
        return True
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    return (non_ascii or ascii_host != host) and _is_ambiguous_ip_literal_candidate(
        ascii_host, reject_canonical_ipv4=True
    )


def _resolve_addresses(host: str, port: int, clock: Clock | None = None) -> list[str]:
    """Every address the host resolves to. A host that does not resolve is refused."""
    timer = clock or _CLOCK
    bound_attempts = getattr(clock, "_max_attempts", None)
    deadline_at = getattr(clock, "_deadline_at", None)
    if clock is None:
        attempts = 1
    elif isinstance(bound_attempts, int) and not isinstance(bound_attempts, bool):
        attempts = max(1, min(bound_attempts, READ_ATTEMPTS))
    else:
        attempts = READ_ATTEMPTS
    infos: list[Any] | None = None
    for attempt in range(attempts):
        if (
            clock is not None
            and isinstance(deadline_at, (int, float))
            and timer.now() >= deadline_at
        ):
            _note_read("read-dns", disposition="fallback")
            raise BlockedURL(DNS_COPY)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            break
        except (OSError, UnicodeError):
            if clock is not None and attempt + 1 < attempts:
                if _retry_sleep(timer, attempt, deadline_at=deadline_at):
                    continue
            if clock is not None:
                _note_read("read-dns", disposition="fallback")
            raise BlockedURL(DNS_COPY) from None
    if not infos:
        if clock is not None:
            _note_read("read-dns", disposition="fallback")
        raise BlockedURL(DNS_COPY)
    found: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not isinstance(sockaddr, tuple) or not sockaddr:
            continue
        raw = sockaddr[0]
        if not isinstance(raw, str) or not raw:
            continue
        found.append(raw.split("%", 1)[0])
    if not found:
        if clock is not None:
            _note_read("read-dns", disposition="fallback")
        raise BlockedURL(DNS_COPY)
    return found


def _check_allowed_host(url: object, allowed_hosts: frozenset[str] | None) -> None:
    if allowed_hosts is None:
        return
    if not isinstance(url, str) or not url.strip():
        raise BlockedURL("the address is empty")
    try:
        parts = urllib.parse.urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        raise BlockedURL("the address could not be parsed") from None
    normalized_host = (host or "").casefold().rstrip(".")
    if not normalized_host or normalized_host not in allowed_hosts:
        raise BlockedURL(f"the host is not allowed ({normalized_host or 'missing host'})")


def _checked_url(url: object, clock: Clock | None = None) -> tuple[str, tuple[str, ...]]:
    """The fragment-free URL and the addresses that passed validation."""
    if not isinstance(url, str) or not url.strip():
        raise BlockedURL("the address is empty")
    raw = url.strip()
    if len(raw) > MAX_URL_LENGTH:
        raise BlockedURL("the address is too long")
    for character in raw:
        if ord(character) <= 0x20 or ord(character) == 0x7F:
            raise BlockedURL("the address contains a control character")
    try:
        parts = urllib.parse.urlsplit(raw)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise BlockedURL("the address could not be parsed") from None
    scheme = parts.scheme.casefold()
    if scheme not in HTTP_SCHEMES:
        raise BlockedURL("only http and https are allowed")
    if "@" in parts.netloc:
        raise BlockedURL("an address with userinfo is not allowed")
    if not host:
        raise BlockedURL("the address has no host")
    if _is_ambiguous_ip_literal(host):
        raise BlockedURL("non-canonical numeric IP literals are not allowed")
    default_port = DEFAULT_PORTS[scheme]
    if port is None:
        port = default_port
    elif port != default_port:
        raise BlockedURL("only the default port is allowed")
    trusted = _trusted_networks()
    raw_addresses = _resolve_addresses(host, port, clock)
    unique_addresses: list[str] = []
    seen_addresses: set[str] = set()
    for address in raw_addresses:
        if not _public_address(address, trusted):
            hint = _fake_ip_hint(address)
            raise BlockedURL(f"the host resolves to a non-public address ({address}).{hint}")
        if address not in seen_addresses:
            seen_addresses.add(address)
            if len(unique_addresses) < MAX_RESOLVED_ADDRESSES:
                unique_addresses.append(address)
    addresses = tuple(unique_addresses)
    clean = urllib.parse.urlunsplit((scheme, parts.netloc, parts.path, parts.query, ""))
    return clean, addresses


def validate_url(url: object) -> str:
    """Return the URL with its fragment removed, or raise BlockedURL.

    Only http(s), a default port, a host with no userinfo, and a host whose
    every resolved address is public are allowed.
    """
    clean, _addresses = _checked_url(url)
    return clean


class _GuardedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect hop. Same scheme only, at most MAX_REDIRECTS."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if getattr(req, "_safe_url_allow_redirects", True) is False:
            raise BlockedURL("redirects are not allowed")
        followed = getattr(req, "_safe_url_redirects", 0)
        if not isinstance(followed, int) or followed < 0:
            followed = 0
        if followed >= MAX_REDIRECTS:
            raise BlockedURL(REDIRECT_COPY)
        base = urllib.parse.urlsplit(req.full_url)
        try:
            target = urllib.parse.urlsplit(urllib.parse.urljoin(req.full_url, newurl))
        except ValueError:
            raise BlockedURL("the redirect target could not be parsed") from None
        base_scheme = base.scheme.casefold()
        target_scheme = target.scheme.casefold()
        if target_scheme != base_scheme and not (
            base_scheme == "http" and target_scheme == "https"
        ):
            raise BlockedURL("a cross-scheme redirect is not allowed")
        clock = getattr(req, "_safe_url_clock", None)
        dns_clock = getattr(req, "_safe_url_dns_clock", None)
        allowed_hosts = getattr(req, "_safe_url_allowed_hosts", None)
        target_url = urllib.parse.urlunsplit(target)
        _check_allowed_host(target_url, allowed_hosts)
        clean, addresses = _checked_url(target_url, dns_clock or clock)
        new = super().redirect_request(req, fp, code, msg, headers, clean)
        if new is not None:
            new._safe_url_addresses = addresses  # type: ignore[attr-defined]
            if allowed_hosts is not None:
                new._safe_url_allowed_hosts = allowed_hosts  # type: ignore[attr-defined]
            new._safe_url_allow_redirects = getattr(req, "_safe_url_allow_redirects", True)  # type: ignore[attr-defined]
            if hasattr(req, "_connect_timeout"):
                new._connect_timeout = req._connect_timeout  # type: ignore[attr-defined]
            if hasattr(req, "_read_timeout"):
                new._read_timeout = req._read_timeout  # type: ignore[attr-defined]
            if clock is not None:
                new._safe_url_clock = clock  # type: ignore[attr-defined]
            if dns_clock is not None:
                new._safe_url_dns_clock = dns_clock  # type: ignore[attr-defined]
            if (target.hostname or "").casefold() != (base.hostname or "").casefold():
                for key in list(new.headers):
                    if key.casefold() in _SENSITIVE_HEADERS:
                        del new.headers[key]
            new._safe_url_redirects = followed + 1  # type: ignore[attr-defined]
        return new

    def http_error_302(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
    ) -> Any:
        if getattr(req, "_safe_url_allow_redirects", True) is False:
            if fp is not None:
                _close(fp)
            raise BlockedURL("redirects are not allowed")
        if "location" in headers:
            newurl = headers["location"]
        elif "uri" in headers:
            newurl = headers["uri"]
        else:
            return None
        if (
            not isinstance(newurl, str)
            or not newurl.strip()
            or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in newurl)
            or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in newurl.strip())
        ):
            if fp is not None:
                _close(fp)
            raise BlockedURL("the redirect target contains a control character")
        try:
            urlparts = urllib.parse.urlparse(newurl)
        except ValueError:
            if fp is not None:
                _close(fp)
            raise BlockedURL("the redirect target could not be parsed") from None
        if urlparts.scheme.casefold() not in ("http", "https", ""):
            if fp is not None:
                _close(fp)
            raise BlockedURL("only http and https are allowed")
        if not urlparts.path and urlparts.netloc:
            urlparts = urlparts._replace(path="/")
        newurl = urllib.parse.urlunparse(urlparts)
        newurl = urllib.parse.quote(newurl, encoding="utf-8", safe=string.punctuation)
        newurl = urllib.parse.urljoin(req.full_url, newurl)
        try:
            new = self.redirect_request(req, fp, code, msg, headers, newurl)
        except BaseException:
            if fp is not None:
                _close(fp)
            raise
        if new is None:
            return None
        if hasattr(req, "redirect_dict"):
            visited = new.redirect_dict = req.redirect_dict  # type: ignore[attr-defined]
            if visited.get(newurl, 0) >= self.max_repeats or len(visited) >= self.max_redirections:
                if fp is not None:
                    _close(fp)
                raise BlockedURL(REDIRECT_COPY)
        else:
            visited = new.redirect_dict = req.redirect_dict = {}  # type: ignore[attr-defined]
        visited[newurl] = visited.get(newurl, 0) + 1
        # Close without reading so an attacker's redirect response cannot bypass max_bytes.
        if fp is not None:
            _close(fp)
        if hasattr(req, "timeout"):
            return self.parent.open(new, timeout=req.timeout)
        return self.parent.open(new)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


_DEFAULT_OPENER: urllib.request.OpenerDirector | None = None
_SSL_CONTEXT: ssl.SSLContext | None = None
_PREFERRED_TLS_GROUPS = (
    "X25519MLKEM768",
    "SecP256r1MLKEM768",
    "SecP384r1MLKEM1024",
    "x25519",
    "secp384r1",
    "secp256r1",
)
_CA_FALLBACKS = (
    "/etc/ssl/cert.pem",  # macOS system bundle
    "/etc/pki/tls/certs/ca-bundle.crt",  # Red Hat family
    "/etc/ssl/certs/ca-certificates.crt",  # Debian family
)


def _certifi_bundle() -> str | None:
    """The certifi bundle when that optional package is installed."""
    try:
        import certifi
    except ImportError:
        return None
    try:
        found = certifi.where()
    except Exception:
        return None
    return found if found and os.path.isfile(found) else None


def _ca_bundle() -> str | None:
    """A readable CA bundle. None means the interpreter's own defaults."""
    found = _certifi_bundle()
    if found:
        return found
    # A python.org framework build ships no CA file until "Install
    # Certificates.command" is run. The OS bundle is the same trust store.
    for candidate in (os.environ.get("SSL_CERT_FILE"), *_CA_FALLBACKS):
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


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


def _ssl_context() -> ssl.SSLContext:
    """The HTTPS trust store. Certificates still verify; the check stays on."""
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        bundle = _ca_bundle()
        context = (
            ssl.create_default_context(cafile=bundle) if bundle else ssl.create_default_context()
        )
        _SSL_CONTEXT = _configure_tls_context(context)
    return _SSL_CONTEXT


def _tcp_connect(
    address: tuple[str, int],
    timeout: Any,
    source_address: Any = None,
) -> socket.socket:
    """Open the TCP connection. Tests replace this with a local socket double."""
    return socket.create_connection(address, timeout, source_address)


def _wrap_tls(context: ssl.SSLContext, sock: socket.socket, server_hostname: str) -> socket.socket:
    """TLS with the original hostname as SNI. The certificate check stays on."""
    return context.wrap_socket(sock, server_hostname=server_hostname)


def _pin_targets(connection: http.client.HTTPConnection) -> tuple[str, ...]:
    """Addresses from validation. The hostname is only a fallback."""
    addresses = getattr(connection, "_safe_url_addresses", ())
    if isinstance(addresses, tuple) and addresses:
        return addresses
    return (connection.host,)


def _set_tcp_nodelay(sock: socket.socket) -> None:
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError as exc:
        if exc.errno != errno.ENOPROTOOPT:
            raise


def _open_pinned_socket(connection: http.client.HTTPConnection) -> None:
    """Connect to a validated address. Do not look the hostname up again."""
    port = connection.port
    if not isinstance(port, int):
        raise OSError("the host has no port")
    targets = tuple(dict.fromkeys(_pin_targets(connection)))[:MAX_RESOLVED_ADDRESSES]
    connect_timeout: Any = getattr(connection, "_connect_timeout", connection.timeout)
    deadline: float | None = (
        time.monotonic() + float(connect_timeout)
        if isinstance(connect_timeout, (int, float)) and not isinstance(connect_timeout, bool)
        else None
    )
    error: OSError | None = None
    for target in targets:
        attempt_timeout: Any = connect_timeout
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                error = error or TimeoutError("timed out")
                break
            attempt_timeout = remaining
        try:
            sock = _tcp_connect(
                (target, port),
                attempt_timeout,
                getattr(connection, "source_address", None),
            )
        except OSError as exc:
            error = exc
            continue
        _set_tcp_nodelay(sock)
        read_timeout = getattr(connection, "_read_timeout", connection.timeout)
        sock.settimeout(read_timeout)
        connection.sock = sock
        return
    raise error if error is not None else OSError("the host did not connect")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection pinned to the addresses stored on the request."""

    _safe_url_addresses: tuple[str, ...] = ()
    _connect_timeout: float | None = None
    _read_timeout: float | None = None

    def connect(self) -> None:
        _open_pinned_socket(self)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to the validated address. SNI stays the hostname."""

    _safe_url_addresses: tuple[str, ...] = ()
    _connect_timeout: float | None = None
    _read_timeout: float | None = None

    def connect(self) -> None:
        _open_pinned_socket(self)
        context = getattr(self, "_context", None)
        if not isinstance(context, ssl.SSLContext):
            raise OSError("the https connection has no TLS context")
        sock = self.sock
        if sock is None:
            raise OSError("the host did not connect")
        # No proxy CONNECT tunnel. A fake-IP proxy is reached by connecting to
        # the validated address while SNI stays the original hostname.
        self.sock = _wrap_tls(context, sock, self.host)


def _bind_pin(
    connection: _PinnedHTTPConnection | _PinnedHTTPSConnection,
    request: urllib.request.Request,
) -> None:
    addresses = getattr(request, "_safe_url_addresses", ())
    if isinstance(addresses, tuple):
        connection._safe_url_addresses = addresses
    connection._connect_timeout = getattr(request, "_connect_timeout", connection.timeout)
    connection._read_timeout = getattr(request, "_read_timeout", connection.timeout)


class _PinningHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        def factory(host: str, **kwargs: Any) -> _PinnedHTTPConnection:
            connection = _PinnedHTTPConnection(host, **kwargs)
            _bind_pin(connection, req)
            return connection

        return self.do_open(factory, req)


class _PinningHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, context: ssl.SSLContext) -> None:
        super().__init__(context=context)
        self._pin_context = context

    def https_open(self, req: urllib.request.Request) -> Any:
        def factory(host: str, **kwargs: Any) -> _PinnedHTTPSConnection:
            kwargs["context"] = self._pin_context
            connection = _PinnedHTTPSConnection(host, **kwargs)
            _bind_pin(connection, req)
            return connection

        return self.do_open(factory, req, context=self._pin_context)


def _opener() -> urllib.request.OpenerDirector:
    """One private opener with only HTTP/HTTPS pinning handlers and no proxy/file/ftp/data."""
    global _DEFAULT_OPENER
    if _DEFAULT_OPENER is None:
        opener = urllib.request.OpenerDirector()
        for handler in (
            _GuardedRedirectHandler(),
            _PinningHTTPHandler(),
            _PinningHTTPSHandler(context=_ssl_context()),
            urllib.request.HTTPDefaultErrorHandler(),
            urllib.request.HTTPErrorProcessor(),
        ):
            opener.add_handler(handler)
        _DEFAULT_OPENER = opener
    return _DEFAULT_OPENER


def _build_ephemeral_cookie_opener() -> urllib.request.OpenerDirector:
    """Fresh per-call opener with a bounded in-memory cookie jar. Never mutates _DEFAULT_OPENER."""
    jar = _BoundedCookieJar()
    opener = urllib.request.OpenerDirector()
    for handler in (
        _GuardedRedirectHandler(),
        _PinningHTTPHandler(),
        _PinningHTTPSHandler(context=_ssl_context()),
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


class _BoundedCookieJar(http.cookiejar.CookieJar):
    """In-memory cookie jar capped in count and serialized size with RFC domain matching."""

    def __init__(
        self,
        *,
        max_cookies: int = MAX_EPHEMERAL_COOKIES,
        max_bytes: int = MAX_EPHEMERAL_COOKIE_BYTES,
    ) -> None:
        # stdlib has no Public Suffix List, so multi-tenant suffixes such as
        # .github.io/.cloudfront.net remain a known stdlib boundary.
        # strict_domain + DomainStrictNonDomain block host-only subdomain leaks
        # and second-level supercookies (.ac.uk/.co.uk) while preserving
        # legitimate publisher domain cookies (e.g. Domain=.wiley.com).
        super().__init__(
            policy=http.cookiejar.DefaultCookiePolicy(
                rfc2965=False,
                strict_domain=True,
                strict_ns_domain=http.cookiejar.DefaultCookiePolicy.DomainStrictNonDomain,
            )
        )
        self._max_cookies = max_cookies
        self._max_bytes = max_bytes

    @staticmethod
    def _cookie_size(cookie: http.cookiejar.Cookie) -> int:
        total = 0
        for part in (
            cookie.name,
            cookie.value or "",
            cookie.domain or "",
            cookie.path or "",
            cookie.comment or "",
            cookie.comment_url or "",
        ):
            total += len(part.encode("utf-8", "ignore"))
        # Account for '=' and '; ' delimiter overhead between name=value and attributes.
        total += 4
        rest = getattr(cookie, "_rest", None)
        if isinstance(rest, dict):
            for key, value in rest.items():
                total += len(str(key).encode("utf-8", "ignore"))
                if value is not None:
                    total += len(str(value).encode("utf-8", "ignore"))
                total += 3
        return total

    def set_cookie(self, cookie: http.cookiejar.Cookie) -> None:
        size = self._cookie_size(cookie)
        if size > self._max_bytes:
            return
        key = (cookie.domain, cookie.path, cookie.name)
        existing = list(self)
        already_present = any((c.domain, c.path, c.name) == key for c in existing)
        if not already_present and len(existing) >= self._max_cookies:
            return
        other_bytes = sum(
            self._cookie_size(c) for c in existing if (c.domain, c.path, c.name) != key
        )
        if other_bytes + size > self._max_bytes:
            return
        super().set_cookie(cookie)


def _clean_response_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped or len(stripped) > MAX_URL_LENGTH:
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in stripped):
        return None
    try:
        parts = urllib.parse.urlsplit(stripped)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme.casefold() not in HTTP_SCHEMES:
        return None
    if not parts.hostname or "@" in parts.netloc:
        return None
    return stripped


def _response_url(raw: Any, fallback: str) -> str:
    candidate = _clean_response_url(getattr(raw, "url", None))
    if candidate is not None:
        return candidate
    getter = getattr(raw, "geturl", None)
    if callable(getter):
        got = _clean_response_url(getter())
        if got is not None:
            return got
    return fallback


def _open(request: urllib.request.Request, timeout: float) -> Any:
    """Network seam. Tests patch this instead of the callers' urllib names."""
    return _opener().open(request, timeout=timeout)


def _header(headers: Any, name: str) -> str | None:
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return None
    value = getter(name)
    if value is None:
        value = getter(name.casefold())
    if value is None:
        return None
    return str(value)


def _declared_too_large(headers: Any, max_bytes: int) -> bool:
    declared = _header(headers, "Content-Length")
    if declared is None:
        return False
    try:
        length = int(declared.strip())
    except ValueError:
        return False
    return length > max_bytes


def _read_capped(
    raw: Any,
    headers: Any,
    max_bytes: int,
    *,
    clock: Clock | None = None,
    read_budget: float | None = None,
    deadline_at: float | None = None,
) -> bytes:
    """Read the whole body. Raise TooLarge rather than return a short read."""
    if _declared_too_large(headers, max_bytes):
        raise TooLarge(TOO_LARGE_COPY)
    deadline: float | None = None
    if clock is not None and read_budget is not None and read_budget > 0:
        deadline = clock.now() + float(read_budget)
    if deadline_at is not None:
        deadline = deadline_at if deadline is None else min(deadline, deadline_at)
    chunks: list[bytes] = []
    total = 0
    while True:
        if deadline is not None and clock is not None and clock.now() >= deadline:
            raise TimeoutError("read deadline exceeded")
        chunk = raw.read(_READ_CHUNK)
        if not chunk:
            break
        if deadline is not None and clock is not None and clock.now() > deadline:
            raise TimeoutError("read deadline exceeded")
        total += len(chunk)
        if total > max_bytes:
            raise TooLarge(TOO_LARGE_COPY)
        chunks.append(chunk)
    return b"".join(chunks)


def _read_error_body(
    exc: urllib.error.HTTPError,
    max_bytes: int,
    *,
    clock: Clock | None = None,
    read_budget: float | None = None,
    deadline_at: float | None = None,
) -> bytes:
    try:
        return _read_capped(
            exc,
            exc.headers,
            max_bytes,
            clock=clock,
            read_budget=read_budget,
            deadline_at=deadline_at,
        )
    finally:
        try:
            exc.close()
        except OSError:
            pass


def _close(raw: Any) -> None:
    closer = getattr(raw, "close", None)
    if callable(closer):
        try:
            closer()
        except OSError:
            pass


def _validate_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Validate HTTP request header names and values without echoing invalid values."""
    if not headers:
        return {}
    cleaned: dict[str, str] = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not _HEADER_NAME_RE.fullmatch(name):
            raise BlockedURL("invalid request header")
        if not isinstance(value, str) or any(ord(ch) < 32 or ord(ch) >= 127 for ch in value):
            raise BlockedURL("invalid request header")
        cleaned[name] = value
    return cleaned


def _retry_after_seconds(headers: Any) -> float | None:
    """Parse a numeric Retry-After header and cap it to MAX_RETRY_AFTER."""
    raw = _header(headers, "Retry-After")
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        delay = float(stripped)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(delay) or delay < 0.0:
        return None
    return min(delay, MAX_RETRY_AFTER)


def _retry_sleep(
    clock: Clock,
    attempt: int,
    *,
    delay: float | None = None,
    deadline_at: float | None = None,
) -> bool:
    """Sleep for retry backoff bounded by deadline_at. Return False when budget is exhausted."""
    now = clock.now()
    wait = (0.05 * (2**attempt) + (now % 0.01)) if delay is None else delay
    if deadline_at is not None:
        remaining = deadline_at - now
        if remaining <= 0.0:
            return False
        wait = min(wait, remaining)
    _note_read("read-retry", disposition="retry")
    clock.sleep(wait)
    return True


def _status_action(
    status: int,
    attempt: int,
    attempts: int,
    timer: Clock,
    body: Any,
    headers: Any = None,
    *,
    deadline_at: float | None = None,
) -> Literal["retry", "gave_up", "keep"]:
    """Close and classify one retryable HTTP status. Other statuses stay open."""
    if status not in _RETRY_STATUSES:
        return "keep"
    _close(body)
    if attempt + 1 < attempts:
        delay = _retry_after_seconds(headers) if status in {429, 503, 529} else None
        if _retry_sleep(timer, attempt, delay=delay, deadline_at=deadline_at):
            return "retry"
        _note_read("read-fallback", disposition="fallback")
        return "gave_up"
    _note_read("read-fallback", disposition="fallback")
    return "gave_up"


def _normalize_open_url_args(
    *,
    max_bytes: int,
    allowed_hosts: frozenset[str] | None,
    max_post_bytes: int | None,
    allow_redirects: bool,
    data: bytes | None,
    deadline_seconds: float | None,
    method: str,
    max_attempts: int | None,
) -> tuple[frozenset[str] | None, float | None, str, int]:
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    normalized_hosts = (
        frozenset(
            h.strip().casefold().rstrip(".")
            for h in allowed_hosts
            if isinstance(h, str) and h.strip()
        )
        if allowed_hosts is not None
        else None
    )
    effective_max_post_bytes = MAX_POST_BODY_BYTES
    if max_post_bytes is not None:
        if (
            isinstance(max_post_bytes, bool)
            or not isinstance(max_post_bytes, int)
            or max_post_bytes <= 0
            or max_post_bytes > MAX_MULTIMODAL_POST_BODY_BYTES
        ):
            raise ValueError(
                "max_post_bytes must be a positive integer <= MAX_MULTIMODAL_POST_BODY_BYTES"
            )
        if max_post_bytes > MAX_POST_BODY_BYTES and (
            allow_redirects is not False
            or not normalized_hosts
            or not normalized_hosts.issubset(MULTIMODAL_POST_ALLOWED_HOSTS)
        ):
            raise BlockedURL(
                "multimodal POST bodies above MAX_POST_BODY_BYTES require allow_redirects=False "
                "and allowed_hosts pinned to MULTIMODAL_POST_ALLOWED_HOSTS"
            )
        effective_max_post_bytes = max_post_bytes
    if data is not None:
        if not isinstance(data, bytes):
            raise ValueError("data must be bytes")
        if len(data) > effective_max_post_bytes:
            raise TooLarge(TOO_LARGE_COPY)
    deadline_cap: float | None = None
    if deadline_seconds is not None:
        if isinstance(deadline_seconds, bool) or not isinstance(deadline_seconds, (int, float)):
            raise ValueError("deadline_seconds must be a positive finite number")
        try:
            deadline_cap = float(deadline_seconds)
        except OverflowError as exc:
            raise ValueError("deadline_seconds must be a positive finite number") from exc
        if not math.isfinite(deadline_cap) or deadline_cap <= 0.0:
            raise ValueError("deadline_seconds must be a positive finite number")
    if not isinstance(method, str) or not _HTTP_METHOD_RE.fullmatch(method):
        raise BlockedURL("invalid request method")
    verb = method.upper()
    idempotent = verb in {"GET", "HEAD"} and data is None
    default_attempts = READ_ATTEMPTS if idempotent else 1
    if max_attempts is None:
        attempts = default_attempts
    else:
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
            raise ValueError("max_attempts must be an integer")
        attempts = max(1, min(max_attempts, READ_ATTEMPTS))
    return normalized_hosts, deadline_cap, verb, attempts


def open_url(
    url: object,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_bytes: int,
    headers: dict[str, str] | None = None,
    transport: Transport | None = None,
    clock: Clock | None = None,
    connect_timeout: float | None = None,
    read_timeout: float | None = None,
    max_attempts: int | None = None,
    method: str = "GET",
    allowed_hosts: frozenset[str] | None = None,
    data: bytes | None = None,
    allow_redirects: bool = True,
    deadline_seconds: float | None = None,
    max_post_bytes: int | None = None,
    use_ephemeral_cookies: bool = False,
) -> Response:
    """Read a public http(s) address. The body is whole or TooLarge is raised.

    Connect and read each have a timeout. The default uses ``timeout`` for both.
    A GET or HEAD without a body retries a timeout, a dropped connection, a 429,
    or a 5xx up to READ_ATTEMPTS. POST or requests with ``data`` try once by
    default. A retry waits on ``clock``. An HTTP status that is not retried is
    returned as a Response.

    When ``use_ephemeral_cookies`` is True and no custom ``transport`` is
    supplied, a fresh per-call opener with a bounded in-memory cookie jar is
    used and discarded when this call returns.
    """
    normalized_hosts, deadline_cap, verb, attempts = _normalize_open_url_args(
        max_bytes=max_bytes,
        allowed_hosts=allowed_hosts,
        max_post_bytes=max_post_bytes,
        allow_redirects=allow_redirects,
        data=data,
        deadline_seconds=deadline_seconds,
        method=method,
        max_attempts=max_attempts,
    )
    timer = clock or _CLOCK
    if transport is not None:
        opener: Transport = transport
    elif use_ephemeral_cookies:
        cookie_opener = _build_ephemeral_cookie_opener()

        def _cookie_transport(req: urllib.request.Request, req_timeout: float) -> Any:
            return cookie_opener.open(req, timeout=req_timeout)

        opener = _cookie_transport
    else:
        opener = _open
    deadline_at: float | None = (timer.now() + deadline_cap) if deadline_cap is not None else None
    try:
        connect = float(timeout if connect_timeout is None else connect_timeout)
        read = float(timeout if read_timeout is None else read_timeout)
    except OverflowError as exc:
        raise ValueError("timeout must be a finite number") from exc
    read_budget = max(60.0, read * 6.0)
    error_budget = max(30.0, read * 2.0)
    if deadline_cap is not None:
        connect, read = min(connect, deadline_cap), min(read, deadline_cap)
        read_budget, error_budget = min(read_budget, deadline_cap), min(error_budget, deadline_cap)
    _check_allowed_host(url, normalized_hosts)
    dns_clock: Clock = (
        timer
        if attempts == READ_ATTEMPTS and deadline_at is None
        else _BoundedClock(timer, max_attempts=attempts, deadline_at=deadline_at)
    )
    clean, addresses = _checked_url(url, dns_clock)
    safe_headers = _validate_headers(headers)
    last_status = 0
    for attempt in range(attempts):
        attempt_connect, attempt_read = connect, read
        if deadline_at is not None:
            remaining = deadline_at - timer.now()
            if remaining <= 0.0:
                _note_read("read-fallback", disposition="fallback")
                raise GaveUp(
                    _status_copy(last_status) if last_status else TIMEOUT_COPY,
                    status=last_status or None,
                )
            attempt_connect = min(attempt_connect, remaining)
            attempt_read = min(attempt_read, remaining)
        raw: Any = None
        try:
            try:
                request = urllib.request.Request(  # noqa: S310 - the scheme and host are validated above
                    clean,
                    data=data,
                    headers=dict(safe_headers),
                    method=verb,
                )
            except ValueError:
                raise BlockedURL("invalid request header") from None
            request._safe_url_addresses = addresses  # type: ignore[attr-defined]
            if normalized_hosts is not None:
                request._safe_url_allowed_hosts = normalized_hosts  # type: ignore[attr-defined]
            request._safe_url_allow_redirects = bool(allow_redirects)  # type: ignore[attr-defined]
            request._connect_timeout = attempt_connect  # type: ignore[attr-defined]
            request._read_timeout = attempt_read  # type: ignore[attr-defined]
            request._safe_url_clock = timer  # type: ignore[attr-defined]
            request._safe_url_dns_clock = dns_clock  # type: ignore[attr-defined]
            try:
                raw = opener(request, attempt_connect)
            except urllib.error.HTTPError as exc:
                status = int(exc.code or 0)
                last_status = status
                if not allow_redirects and status in {301, 302, 303, 307, 308}:
                    _close(exc)
                    raise BlockedURL("redirects are not allowed") from None
                if status == 429:
                    error_body = _read_error_body(
                        exc,
                        max_bytes,
                        clock=timer,
                        read_budget=error_budget,
                        deadline_at=deadline_at,
                    )
                    if is_quota_cap_body(error_body):
                        return Response(
                            status, exc.headers, error_body, url=_response_url(exc, clean)
                        )
                    action = _status_action(
                        status,
                        attempt,
                        attempts,
                        timer,
                        exc,
                        exc.headers,
                        deadline_at=deadline_at,
                    )
                    if action == "retry":
                        continue
                    if action == "gave_up":
                        raise GaveUp(
                            _status_copy(status), status=status, headers=exc.headers
                        ) from None
                    return Response(status, exc.headers, error_body, url=_response_url(exc, clean))
                action = _status_action(
                    status,
                    attempt,
                    attempts,
                    timer,
                    exc,
                    exc.headers,
                    deadline_at=deadline_at,
                )
                if action == "retry":
                    continue
                if action == "gave_up":
                    raise GaveUp(_status_copy(status), status=status, headers=exc.headers) from None
                return Response(
                    status,
                    exc.headers,
                    _read_error_body(
                        exc,
                        max_bytes,
                        clock=timer,
                        read_budget=error_budget,
                        deadline_at=deadline_at,
                    ),
                    url=_response_url(exc, clean),
                )
            except (ssl.SSLError, OSError):
                raise
            except ValueError:
                raise BlockedURL("invalid request header") from None
            status = int(getattr(raw, "status", 200) or 200)
            if not allow_redirects and status in {301, 302, 303, 307, 308}:
                _close(raw)
                raw = None
                raise BlockedURL("redirects are not allowed")
            last_status = status
            response_headers = getattr(raw, "headers", None)
            if status == 429:
                body = _read_capped(
                    raw,
                    response_headers,
                    max_bytes,
                    clock=timer,
                    read_budget=error_budget,
                    deadline_at=deadline_at,
                )
                if is_quota_cap_body(body):
                    return Response(status, response_headers, body, url=_response_url(raw, clean))
                action = _status_action(
                    status,
                    attempt,
                    attempts,
                    timer,
                    raw,
                    response_headers,
                    deadline_at=deadline_at,
                )
                if action == "retry":
                    raw = None
                    continue
                if action == "gave_up":
                    raw = None
                    raise GaveUp(
                        _status_copy(status), status=status, headers=response_headers
                    ) from None
                return Response(status, response_headers, body, url=_response_url(raw, clean))
            action = _status_action(
                status,
                attempt,
                attempts,
                timer,
                raw,
                response_headers,
                deadline_at=deadline_at,
            )
            if action == "retry":
                raw = None
                continue
            if action == "gave_up":
                raw = None
                raise GaveUp(
                    _status_copy(status), status=status, headers=response_headers
                ) from None
            body = _read_capped(
                raw,
                response_headers,
                max_bytes,
                clock=timer,
                read_budget=read_budget,
                deadline_at=deadline_at,
            )
            return Response(status, response_headers, body, url=_response_url(raw, clean))
        except GaveUp:
            raise
        except Refused as exc:
            if isinstance(exc, TooLarge):
                _note_read("read-too-large", disposition="fallback")
            elif isinstance(exc, BlockedURL) and str(exc) == REDIRECT_COPY:
                _note_read("read-redirect", disposition="fallback")
            raise
        except (http.client.HTTPException, TimeoutError, urllib.error.URLError, OSError) as exc:
            if attempt + 1 < attempts and _retryable(exc):
                if _retry_sleep(timer, attempt, deadline_at=deadline_at):
                    continue
            if _retryable(exc):
                _note_read("read-fallback", disposition="fallback")
                raise GaveUp(_failure_copy(exc)) from exc
            raise
        finally:
            if raw is not None:
                _close(raw)
    _note_read("read-fallback", disposition="fallback")
    raise GaveUp(
        _status_copy(last_status) if last_status else OFFLINE_COPY,
        status=last_status or None,
    )
