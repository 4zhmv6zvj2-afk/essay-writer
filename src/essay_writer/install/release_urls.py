"""Shared GitHub release asset URL allowlist validation for installer modules."""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable

__all__ = [
    "GITHUB_RELEASE_ASSET_HOSTS",
    "validate_github_release_asset_url",
]

GITHUB_RELEASE_ASSET_HOSTS: frozenset[str] = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)


def validate_github_release_asset_url(
    url: str,
    *,
    expected_path_prefix: str,
    host_error: Callable[[str], Exception],
    path_error: Callable[[str], Exception] | None = None,
    parse_error: Callable[[], Exception] | None = None,
) -> str:
    """Validate an HTTPS port-443 GitHub release asset URL with strict host and path checks."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as exc:
        if parse_error is not None:
            raise parse_error() from exc
        raise host_error("missing host") from None
    host = (parts.hostname or "").casefold().rstrip(".")
    host_label = host or "missing host"
    if "@" in parts.netloc or port not in (None, 443):
        raise host_error(host_label)
    if parts.scheme != "https" or host not in GITHUB_RELEASE_ASSET_HOSTS:
        raise host_error(host_label)
    if host == "github.com":
        raw_path = parts.path
        decoded = urllib.parse.unquote(raw_path)
        for candidate in (raw_path, decoded):
            if (
                not candidate.startswith(expected_path_prefix)
                or "\\" in candidate
                or "\x00" in candidate
                or ".." in candidate.split("/")
            ):
                if path_error is not None:
                    raise path_error(host)
                raise host_error(host)
    return url
