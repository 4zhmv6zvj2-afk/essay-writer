"""Hash-verified HTTPS downloader and cache installer for ``camp-cite-cli``."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import platform
import stat
import sys
import tempfile
import urllib.error
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from essay_writer.install.quarantine import clear_mac_quarantine
from essay_writer.research import safe_url
from essay_writer.workspace import durable
from essay_writer.workspace.camp_cite_kernel import (
    describe_lean_kernel_status,
    detect_platform,
    expected_binary_path,
    load_lean_manifest,
    unsupported_platform_message,
)
from essay_writer.workspace.paths import has_symlink_ancestor

__all__ = [
    "DOWNLOAD_TIMEOUT_S",
    "ensure_camp_cite_cli",
    "ensure_for_install",
    "ensure_for_update",
]

DOWNLOAD_TIMEOUT_S = 60.0
_EXECUTABLE_MODE = 0o755
_DOWNLOAD_SIZE_MARGIN_BYTES = 1024 * 1024
_STREAM_CHUNK_BYTES = 64 * 1024
_RELEASE_REPO = "4zhmv6zvj2-afk/camp-cite-lean"
_RELEASE_PATH_PREFIX = f"/{_RELEASE_REPO}/releases/download/"
_ASSET_HOSTS = frozenset(
    {
        "github.com",
        "release-assets.githubusercontent.com",
        "objects.githubusercontent.com",
    }
)

Opener = Callable[[str, int, float], Any]


def _checked_release_url(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError("camp-cite-cli download URL could not be parsed.") from exc
    host = (parts.hostname or "").casefold().rstrip(".")
    if "@" in parts.netloc or port not in (None, 443):
        raise ValueError(f"camp-cite-cli download URL is not allowed: {host or 'missing host'}")
    if parts.scheme != "https" or host not in _ASSET_HOSTS:
        raise ValueError(f"camp-cite-cli download host is not allowed: {host or 'missing host'}")
    if host == "github.com":
        raw_path = parts.path
        decoded = urllib.parse.unquote(raw_path)
        for candidate in (raw_path, decoded):
            if (
                not candidate.startswith(_RELEASE_PATH_PREFIX)
                or "\\" in candidate
                or "\x00" in candidate
                or ".." in candidate.split("/")
            ):
                raise ValueError("camp-cite-cli download path is not allowed on github.com.")
    return url


def _default_opener(url: str, max_bytes: int, timeout: float) -> Any:
    return safe_url.open_url(
        url,
        timeout=timeout,
        max_bytes=max_bytes,
        headers={"User-Agent": "essay-writer"},
        allowed_hosts=_ASSET_HOSTS,
    )


def _clear_windows_zone_identifier(target: Path) -> bool:
    ads_path = f"{target}:Zone.Identifier"
    try:
        os.unlink(ads_path)
        return True
    except OSError:
        return False


def _apply_platform_post_install(target: Path, *, sys_platform: str) -> None:
    if sys_platform != "win32":
        with contextlib.suppress(OSError):
            os.chmod(target, _EXECUTABLE_MODE)
    if sys_platform == "darwin":
        clear_mac_quarantine(target)
    elif sys_platform == "win32":
        _clear_windows_zone_identifier(target)


def _hash_regular_file(target: Path) -> str | None:
    if durable.is_link(target):
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(target, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, _STREAM_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write while staging camp-cite-cli")
        view = view[written:]


def _iter_response_chunks(response: Any) -> list[bytes] | Any:
    read_fn = response.read
    try:
        first = read_fn(_STREAM_CHUNK_BYTES)
    except TypeError:
        body = read_fn()
        return [body] if body else []

    def _gen() -> Any:
        chunk = first
        while chunk:
            yield chunk
            chunk = read_fn(_STREAM_CHUNK_BYTES)

    return _gen()


def _stream_to_staging(
    response: Any,
    staging_fd: int,
    *,
    max_bytes: int,
) -> tuple[str, int]:
    status = int(getattr(response, "status", 200) or 200)
    if status != 200:
        raise OSError(f"HTTP {status}")
    digest = hashlib.sha256()
    total = 0
    for chunk in _iter_response_chunks(response):
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"download exceeded maximum allowed size ({max_bytes} bytes)")
        digest.update(chunk)
        _write_all(staging_fd, chunk)
    os.fsync(staging_fd)
    return digest.hexdigest(), total


def _fail_result(
    *,
    status: str,
    reason: str,
    message: str,
    platform_key: str | None,
    version: str | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "status": status,
        "installed": False,
        "already_present": False,
        "platform": platform_key,
        "version": version,
        "path": str(path) if path is not None else None,
        "reason": reason,
        "message": message,
    }


def _download_and_publish(
    *,
    checked_url: str,
    expected_sha256: str,
    byte_size: int,
    filename: str,
    manifest_version: str,
    manifest_tag: str,
    platform_key: str,
    plat: str,
    target: Path,
    fetch: Opener,
    timeout: float,
) -> dict[str, Any]:
    max_bytes = byte_size + _DOWNLOAD_SIZE_MARGIN_BYTES
    fd, staging_name = tempfile.mkstemp(
        prefix=f".{filename}.",
        suffix=".tmp",
        dir=target.parent,
    )
    staging_path = Path(staging_name)
    replaced = False
    try:
        try:
            with fetch(checked_url, max_bytes, timeout) as response:
                actual_sha256, _written = _stream_to_staging(response, fd, max_bytes=max_bytes)
        except (safe_url.Refused, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return _fail_result(
                status="error",
                reason="download_failed",
                message=f"Could not download camp-cite-cli {manifest_tag}: {exc}",
                platform_key=platform_key,
                version=manifest_version,
                path=target,
            )
        finally:
            if fd >= 0:
                os.close(fd)
                fd = -1
        if not hmac.compare_digest(actual_sha256, expected_sha256):
            return _fail_result(
                status="unverified",
                reason="hash_mismatch",
                message=(
                    f"Downloaded camp-cite-cli {manifest_tag} did not match its pinned SHA-256 "
                    f"(expected {expected_sha256[:12]}..., got {actual_sha256[:12]}...)."
                ),
                platform_key=platform_key,
                version=manifest_version,
                path=target,
            )
        if plat != "win32":
            os.chmod(staging_path, _EXECUTABLE_MODE)
        if durable.is_link(target) or has_symlink_ancestor(target):
            return _fail_result(
                status="unverified",
                reason="symlink_refused",
                message="Refusing to replace a symlinked camp-cite-cli target.",
                platform_key=platform_key,
                version=manifest_version,
                path=target,
            )
        durable.atomic_replace(staging_path, target)
        replaced = True
        _apply_platform_post_install(target, sys_platform=plat)
        return {
            "ok": True,
            "status": "verified",
            "installed": True,
            "already_present": False,
            "platform": platform_key,
            "version": manifest_version,
            "path": str(target),
            "sha256": expected_sha256,
            "reason": None,
            "message": f"Installed verified camp-cite-cli {manifest_tag} ({platform_key}).",
        }
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        if not replaced:
            with contextlib.suppress(OSError):
                staging_path.unlink(missing_ok=True)


def ensure_camp_cite_cli(
    *,
    env: Mapping[str, str] | None = None,
    sys_platform: str | None = None,
    machine: str | None = None,
    opener: Opener | None = None,
    timeout: float = DOWNLOAD_TIMEOUT_S,
) -> dict[str, Any]:
    """Download, SHA-256 verify, and atomically cache ``camp-cite-cli``."""
    plat = (sys.platform if sys_platform is None else sys_platform).lower()
    mach = (platform.machine() if machine is None else machine).lower()
    platform_key = detect_platform(sys_platform=plat, machine=mach)
    if platform_key is None:
        return _fail_result(
            status="unsupported",
            reason="unsupported_platform",
            message=unsupported_platform_message(sys_platform=plat, machine=mach),
            platform_key=None,
        )
    manifest = load_lean_manifest()
    asset = manifest.platforms[platform_key]
    target = expected_binary_path(manifest, platform_key=platform_key, env=env)
    if durable.is_link(target) or has_symlink_ancestor(target):
        return _fail_result(
            status="unverified",
            reason="symlink_refused",
            message="Refusing to install camp-cite-cli because the target or cache path is a symlink.",
            platform_key=platform_key,
            version=manifest.version,
            path=target,
        )
    existing_digest = _hash_regular_file(target)
    if existing_digest is not None and hmac.compare_digest(existing_digest, asset.sha256):
        _apply_platform_post_install(target, sys_platform=plat)
        return {
            "ok": True,
            "status": "verified",
            "installed": True,
            "already_present": True,
            "platform": platform_key,
            "version": manifest.version,
            "path": str(target),
            "sha256": asset.sha256,
            "reason": None,
            "message": f"camp-cite-cli {manifest.tag} ({platform_key}) is already verified.",
        }
    try:
        checked_url = _checked_release_url(asset.download_url)
    except ValueError as exc:
        return _fail_result(
            status="error",
            reason="invalid_url",
            message=str(exc),
            platform_key=platform_key,
            version=manifest.version,
            path=target,
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        return _fail_result(
            status="error",
            reason="cache_dir_unavailable",
            message=f"Could not create camp-cite-cli cache directory: {exc}",
            platform_key=platform_key,
            version=manifest.version,
            path=target,
        )
    if durable.is_link(target.parent) or has_symlink_ancestor(target):
        return _fail_result(
            status="unverified",
            reason="symlink_refused",
            message="Refusing to install camp-cite-cli into a symlinked cache directory.",
            platform_key=platform_key,
            version=manifest.version,
            path=target,
        )
    return _download_and_publish(
        checked_url=checked_url,
        expected_sha256=asset.sha256,
        byte_size=asset.byte_size,
        filename=asset.filename,
        manifest_version=manifest.version,
        manifest_tag=manifest.tag,
        platform_key=platform_key,
        plat=plat,
        target=target,
        fetch=_default_opener if opener is None else opener,
        timeout=timeout,
    )


def ensure_for_install(
    *,
    installer: Callable[[], dict[str, Any]] | None = None,
    skip_network: bool = False,
) -> dict[str, Any]:
    """Install hook for ``first_run_install`` (uses read-only status when offline/simulated)."""
    if installer is not None:
        return installer()
    if skip_network:
        return describe_lean_kernel_status()
    return ensure_camp_cite_cli()


def ensure_for_update(
    *,
    refresher: Callable[[], dict[str, Any]] | None = None,
    skip_network: bool = False,
    injected: tuple[object, ...] = (),
) -> dict[str, Any]:
    """Update hook for ``update.apply_update`` (fail-soft when offline or unsupported)."""
    if refresher is not None:
        return refresher()
    if skip_network or any(item is not None for item in injected):
        return describe_lean_kernel_status()
    return ensure_camp_cite_cli()
