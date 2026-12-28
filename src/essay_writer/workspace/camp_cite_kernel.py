"""Workspace-level facade for read-only ``camp-cite-cli`` cache location and health status."""

from __future__ import annotations

from essay_writer.citations.lean_kernel import (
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
