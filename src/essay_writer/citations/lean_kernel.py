"""Thin adapter exposing read-only Lean kernel manifest and status metadata from ``camp_cite``."""

from __future__ import annotations

from camp_cite.styles.harvard_ctr._lean_locator import (
    ENV_ALLOW_UNPINNED,
    ENV_CLI_PATH,
    SUPPORTED_PLATFORMS,
    LeanKernelUnavailableError,
    LeanManifest,
    PlatformAsset,
    default_cache_root,
    describe_lean_kernel_status,
    detect_platform,
    expected_binary_path,
    hash_regular_file_nofollow,
    load_lean_manifest,
    locate_camp_cite_cli,
    resolve_machine,
    unsupported_platform_message,
)

__all__ = [
    "ENV_ALLOW_UNPINNED",
    "ENV_CLI_PATH",
    "SUPPORTED_PLATFORMS",
    "LeanKernelUnavailableError",
    "LeanManifest",
    "PlatformAsset",
    "default_cache_root",
    "describe_lean_kernel_status",
    "detect_platform",
    "expected_binary_path",
    "hash_regular_file_nofollow",
    "load_lean_manifest",
    "locate_camp_cite_cli",
    "resolve_machine",
    "unsupported_platform_message",
]
