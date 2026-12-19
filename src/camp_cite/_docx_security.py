"""Path, symlink, zip-member, and XML token safety checks for ``.docx`` I/O."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Final

MAC_SYSTEM_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})

UNSAFE_XML_TOKENS: Final[tuple[bytes, ...]] = (
    b"<!ENTITY",
    b"<!DOCTYPE",
    "<!ENTITY".encode("utf-16le"),
    "<!DOCTYPE".encode("utf-16le"),
    "<!ENTITY".encode("utf-16be"),
    "<!DOCTYPE".encode("utf-16be"),
    "<!ENTITY".encode("utf-32le"),
    "<!DOCTYPE".encode("utf-32le"),
    "<!ENTITY".encode("utf-32be"),
    "<!DOCTYPE".encode("utf-32be"),
)

XML_PART_SUFFIXES: Final[tuple[str, ...]] = (".xml", ".rels", ".vml")
_WINDOWS_DRIVE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:")


def is_xml_part_name(name: str) -> bool:
    """True when a zip member path carries an XML, relationship, or VML suffix."""
    return name.rstrip(" \t\r\n/.").casefold().endswith(XML_PART_SUFFIXES)


def _walk_and_reject_symlinks(start: Path, refusal_cls: type[Exception]) -> None:
    cur = start
    while True:
        is_os_root_link = (
            cur.is_absolute()
            and cur.parent == cur.parent.parent
            and cur.name in MAC_SYSTEM_ROOT_SYMLINK_NAMES
        )
        if cur.is_symlink() and not is_os_root_link:
            raise refusal_cls(
                "symlink-refused",
                "Linked files or shortcuts cannot be opened or written for safety.",
                "Move or copy the Word file into a regular folder and try again.",
            )
        if cur.parent == cur:
            break
        cur = cur.parent


def reject_symlink_chain(path: Path, refusal_cls: type[Exception]) -> None:
    """Reject symlinks on ``path``, relative components, and cwd/absolute ancestors.

    Only macOS system root symlinks (``/tmp``, ``/var``, ``/etc``) are exempted;
    relative directories of the same name (such as ``./tmp``) are always refused.
    """
    _walk_and_reject_symlinks(path, refusal_cls)
    if not path.is_absolute():
        _walk_and_reject_symlinks(Path.cwd(), refusal_cls)


def validate_and_normalize_zip_member_name(
    raw_name: str,
    *,
    seen_folded: set[str],
    refusal_cls: type[Exception],
) -> str:
    """Validate zip member path safety and uniqueness; return the normalized path."""
    if (
        not raw_name
        or raw_name != raw_name.rstrip()
        or "\x00" in raw_name
        or "\\" in raw_name
        or raw_name.startswith("/")
        or _WINDOWS_DRIVE_RE.match(raw_name) is not None
    ):
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive contains an unsafe internal file path.",
            "Re-save a clean copy of the document in Word and try again.",
        )

    is_dir_entry = raw_name.endswith("/")
    stripped = raw_name.rstrip("/")
    if not stripped:
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive contains an unsafe internal file path.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    if is_dir_entry and is_xml_part_name(stripped):
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive contains an invalid XML directory entry.",
            "Re-save a clean copy of the document in Word and try again.",
        )

    segments = stripped.split("/")
    if any(seg in ("", ".", "..") or seg != seg.strip() or seg.endswith(".") for seg in segments):
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive contains an unsafe internal file path.",
            "Re-save a clean copy of the document in Word and try again.",
        )

    normalized = posixpath.normpath(stripped).rstrip("/")
    folded = normalized.casefold()
    if folded in seen_folded:
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive contains duplicate internal file entries.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    seen_folded.add(folded)
    return normalized


def check_compression_ratio(
    uncompressed_size: int,
    compress_size: int,
    archive_len: int,
    *,
    min_bytes: int,
    max_ratio: float,
    refusal_cls: type[Exception],
) -> None:
    """Reject spoofed ZIP compression headers and excessive expansion ratios."""
    if compress_size > archive_len:
        raise refusal_cls(
            "zip-bounds-exceeded",
            "This Word archive contains an invalid compression header.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    if uncompressed_size > min_bytes and (
        compress_size <= 0 or uncompressed_size > compress_size * max_ratio
    ):
        raise refusal_cls(
            "zip-bounds-exceeded",
            "This Word archive has an unsafe compression ratio.",
            "Re-save a clean copy of the document in Word and try again.",
        )
