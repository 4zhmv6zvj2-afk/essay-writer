"""Bundled ``lean_manifest.json`` loader and platform detection for ``camp-cite-cli``."""

from __future__ import annotations

import functools
import importlib.resources
import json
import os
import platform
import sys
import sysconfig
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "ENV_ALLOW_UNPINNED",
    "ENV_CACHE_DIR",
    "ENV_CLI_PATH",
    "LeanKernelUnavailableError",
    "LeanManifest",
    "PlatformAsset",
    "SUPPORTED_PLATFORMS",
    "default_cache_root",
    "detect_platform",
    "expected_binary_path",
    "load_lean_manifest",
    "resolve_machine",
    "unsupported_platform_message",
]

SUPPORTED_PLATFORMS: tuple[str, ...] = ("macos-arm64", "linux-x64", "windows-x64")
ENV_CLI_PATH = "CAMP_CITE_CLI_PATH"
ENV_CACHE_DIR = "CAMP_CITE_CACHE_DIR"
ENV_ALLOW_UNPINNED = "CAMP_CITE_ALLOW_UNPINNED_CLI"
_HEX_CHARS = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class PlatformAsset:
    """Pinned binary asset metadata for one supported OS/architecture."""

    platform_key: str
    filename: str
    sha256: str
    byte_size: int
    download_url: str


@dataclass(frozen=True)
class LeanManifest:
    """Pinned release metadata for ``camp-cite-cli``."""

    version: str
    tag: str
    commit_sha: str
    lean_toolchain: str
    release_base_url: str
    platforms: dict[str, PlatformAsset]


class LeanKernelUnavailableError(RuntimeError):
    """Raised when ``camp-cite-cli`` cannot be located, verified, or executed."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def _parse_asset(key: str, raw: object, release_base_url: str) -> PlatformAsset:
    if not isinstance(raw, dict):
        raise LeanKernelUnavailableError(
            f"lean_manifest.json platform entry for {key} is invalid.",
            code="invalid_manifest",
        )
    filename = raw.get("filename")
    sha256 = raw.get("sha256")
    byte_size = raw.get("byteSize")
    if (
        not isinstance(filename, str)
        or not filename.strip()
        or "/" in filename
        or "\\" in filename
        or ".." in filename
    ):
        raise LeanKernelUnavailableError(
            f"lean_manifest.json filename for {key} is invalid.",
            code="invalid_manifest",
        )
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(ch not in _HEX_CHARS for ch in sha256)
    ):
        raise LeanKernelUnavailableError(
            f"lean_manifest.json sha256 for {key} is invalid.",
            code="invalid_manifest",
        )
    if not isinstance(byte_size, int) or isinstance(byte_size, bool) or byte_size <= 0:
        raise LeanKernelUnavailableError(
            f"lean_manifest.json byteSize for {key} is invalid.",
            code="invalid_manifest",
        )
    base = release_base_url.rstrip("/")
    return PlatformAsset(
        platform_key=key,
        filename=filename,
        sha256=sha256,
        byte_size=byte_size,
        download_url=f"{base}/{filename}",
    )


@functools.lru_cache(maxsize=1)
def load_lean_manifest() -> LeanManifest:
    """Load and validate the bundled ``lean_manifest.json``."""
    raw_text = (
        importlib.resources.files(__package__)
        .joinpath("lean_manifest.json")
        .read_text(encoding="utf-8")
    )
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise LeanKernelUnavailableError(
            "lean_manifest.json must be a JSON object.",
            code="invalid_manifest",
        )
    version = data.get("version")
    tag = data.get("tag")
    commit_sha = data.get("commitSha")
    lean_toolchain = data.get("leanToolchain")
    release_base_url = data.get("releaseBaseUrl")
    raw_platforms = data.get("platforms")
    if not (
        isinstance(version, str)
        and isinstance(tag, str)
        and isinstance(commit_sha, str)
        and isinstance(lean_toolchain, str)
        and isinstance(release_base_url, str)
        and isinstance(raw_platforms, dict)
    ):
        raise LeanKernelUnavailableError(
            "lean_manifest.json is missing required release metadata.",
            code="invalid_manifest",
        )
    platforms = {
        key: _parse_asset(key, raw_platforms.get(key), release_base_url)
        for key in SUPPORTED_PLATFORMS
    }
    return LeanManifest(
        version=version,
        tag=tag,
        commit_sha=commit_sha,
        lean_toolchain=lean_toolchain,
        release_base_url=release_base_url,
        platforms=platforms,
    )


def resolve_machine(
    sys_platform: str | None = None,
    machine: str | None = None,
    *,
    sys_version: str | None = None,
) -> str:
    """Resolve normalized architecture, falling back on Windows when env vars are stripped."""
    plat = (sys.platform if sys_platform is None else sys_platform).lower()
    mach = (platform.machine() if machine is None else machine).strip().lower()
    if mach or plat != "win32":
        return mach
    version_text = (sys.version if sys_version is None else sys_version).lower()
    if "(amd64)" in version_text:
        return "amd64"
    if "(arm64)" in version_text:
        return "arm64"
    if "(intel)" in version_text:
        return "x86"
    if sys_version is None and os.name == "nt":
        win_plat = sysconfig.get_platform().lower()
        if win_plat == "win-amd64":
            return "amd64"
        if win_plat == "win-arm64":
            return "arm64"
    return ""


def detect_platform(
    sys_platform: str | None = None,
    machine: str | None = None,
    *,
    sys_version: str | None = None,
) -> str | None:
    """Return the pinned asset platform key, or None on unsupported OS/arch."""
    plat = (sys.platform if sys_platform is None else sys_platform).lower()
    mach = resolve_machine(sys_platform=plat, machine=machine, sys_version=sys_version)
    if plat == "darwin" and mach in {"arm64", "aarch64"}:
        return "macos-arm64"
    if plat.startswith("linux") and mach in {"x86_64", "amd64"}:
        return "linux-x64"
    if plat == "win32" and mach in {"amd64", "x86_64", "arm64", "aarch64"}:
        # Lean 4 ships x64 Windows binaries only; Windows 11 ARM64 runs them via Prism emulation.
        return "windows-x64"
    return None


def unsupported_platform_message(
    sys_platform: str | None = None,
    machine: str | None = None,
    *,
    sys_version: str | None = None,
) -> str:
    """Plain-English refusal explaining supported platforms and available styles."""
    plat = (sys.platform if sys_platform is None else sys_platform).lower()
    mach = resolve_machine(sys_platform=plat, machine=machine, sys_version=sys_version)
    current = (
        f"Intel Mac ({plat}/{mach})" if plat == "darwin" and mach == "x86_64" else f"{plat}/{mach}"
    )
    return (
        f"The verified camp-cite-cli kernel (harvard_ctr, apa7, and harvard_au) is not available "
        f"on {current}. Supported platforms are macOS Apple Silicon (macos-arm64), "
        f"Linux x86_64 (linux-x64), and 64-bit Windows (windows-x64, including Windows ARM64)."
    )


def default_cache_root(env: Mapping[str, str] | None = None) -> Path:
    """Return the base directory where verified ``camp-cite-cli`` binaries are cached."""
    active_env = os.environ if env is None else env
    override = active_env.get(ENV_CACHE_DIR, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".essay-writer" / "bin" / "camp-cite-cli"


def expected_binary_path(
    manifest: LeanManifest | None = None,
    *,
    platform_key: str,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return the default cached binary path for ``platform_key``."""
    active_manifest = load_lean_manifest() if manifest is None else manifest
    asset = active_manifest.platforms[platform_key]
    return default_cache_root(env) / active_manifest.tag / asset.filename
