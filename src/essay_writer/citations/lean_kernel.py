"""Thin adapter exposing read-only Lean kernel manifest and status metadata from ``camp_cite``."""

from __future__ import annotations

from camp_cite.styles.harvard_ctr._lean_locator import (
    SUPPORTED_PLATFORMS,
    LeanManifest,
    PlatformAsset,
    default_cache_root,
    describe_lean_kernel_status,
    detect_platform,
    expected_binary_path,
    hash_regular_file_nofollow,
    load_lean_manifest,
    resolve_machine,
    unsupported_platform_message,
)

__all__ = [
    "SUPPORTED_PLATFORMS",
    "LeanManifest",
    "PlatformAsset",
    "default_cache_root",
    "describe_lean_kernel_status",
    "detect_platform",
    "expected_binary_path",
    "hash_regular_file_nofollow",
    "load_lean_manifest",
    "resolve_machine",
    "unsupported_platform_message",
]
