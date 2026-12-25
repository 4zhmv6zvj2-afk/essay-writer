"""ZIP policy and refusal helpers for portable sequence handoff archives."""

from __future__ import annotations

import errno
from typing import Any

from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.zip_guard import ZipGuardError, ZipPolicy


def fresh_export_refusal(reason: str) -> dict[str, Any]:
    return refuse(
        "handoff",
        reason,
        next="Export a fresh handoff zip from the source app and try again.",
    )


def handoff_zip_policy(
    *,
    max_archive_bytes: int,
    max_archive_files: int,
    max_compression_ratio: int,
    min_ratio_check_bytes: int,
    chunk_bytes: int,
) -> ZipPolicy:
    return ZipPolicy(
        max_archive_bytes=max_archive_bytes,
        max_entries=max_archive_files + 1,
        max_total_uncompressed=max_archive_bytes,
        max_compression_ratio=max_compression_ratio,
        min_ratio_check_bytes=min_ratio_check_bytes,
        allow_directories=True,
        check_symlink_ancestors=True,
        enforce_windows_safe_names=True,
        forbid_hidden_segments=True,
        verify_declared_size=True,
        chunk_bytes=chunk_bytes,
    )


def handoff_zip_error_refusal(exc: ZipGuardError, *, max_archive_files: int) -> dict[str, Any]:
    if exc.code == "symlink":
        return refuse(
            "handoff",
            "That handoff path is a link, not a regular zip file.",
            next="Choose the regular .zip handoff archive file itself.",
        )
    if exc.code == "directory":
        return refuse(
            "handoff",
            "That handoff path is a folder, not a zip file.",
            next="Choose a .zip handoff archive file, not a folder.",
        )
    if exc.code == "not-regular":
        return refuse(
            "handoff",
            "That handoff path is not a regular zip file.",
            next="Choose a regular .zip handoff archive file.",
        )
    if exc.code in {"archive-too-large", "uncompressed-too-large"}:
        return refuse(
            "handoff",
            "The handoff archive exceeds the maximum allowed size.",
            next="Use a smaller handoff archive.",
        )
    if exc.code == "too-many-entries":
        return refuse(
            "handoff",
            f"The handoff archive has more than {max_archive_files} entries.",
            next="Use a smaller handoff archive with fewer files.",
        )
    if exc.code == "mismatched-name":
        return fresh_export_refusal("The handoff archive contains a mismatched entry name.")
    if exc.code == "duplicate-member":
        return fresh_export_refusal("The handoff archive contains duplicate entries.")
    if exc.code == "symlink-member":
        return fresh_export_refusal("The handoff archive contains a symbolic link.")
    if exc.code == "invalid-compression-header":
        return fresh_export_refusal("The handoff archive contains an invalid compression header.")
    if exc.code == "compression-ratio":
        return fresh_export_refusal("The handoff archive has an unsafe compression ratio.")
    if exc.code == "member-too-large":
        return fresh_export_refusal("The handoff archive exceeds the maximum allowed size.")
    if exc.code == "invalid-size":
        return fresh_export_refusal("The handoff archive entry size does not match its header.")
    return fresh_export_refusal(str(exc))


def handoff_os_error_refusal(exc: OSError) -> dict[str, Any]:
    if isinstance(exc, FileNotFoundError) or exc.errno in {errno.ENOENT, errno.ENOTDIR}:
        return refuse(
            "handoff",
            "I could not find that handoff zip file.",
            next="Check the zip file path and try importing again.",
        )
    if exc.errno == errno.EISDIR:
        return refuse(
            "handoff",
            "That handoff path is a folder, not a zip file.",
            next="Choose a .zip handoff archive file, not a folder.",
        )
    return refuse(
        "handoff",
        "I could not read that handoff zip file.",
        next="Check permissions on the zip file and try importing again.",
    )
