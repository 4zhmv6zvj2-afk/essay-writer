"""Path, symlink, zip-member, and XML token safety checks for ``.docx`` I/O."""

from __future__ import annotations

import os
import posixpath
import re
import stat
import tempfile
from pathlib import Path
from typing import Any, Final

MAC_SYSTEM_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
MAX_DOCX_RELS_BYTES: Final[int] = 1 * 1024 * 1024
MAX_DOCX_RELS_ENTRIES: Final[int] = 5_000
MAX_DOCX_REL_TARGET_LEN: Final[int] = 2_048
NEW_FILE_MODE: Final[int] = 0o644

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


def is_rels_part_name(name: str) -> bool:
    """True when a zip member path is an OOXML relationships (.rels) part."""
    return name.rstrip(" \t\r\n/.").casefold().endswith(".rels")


def is_zip_symlink(external_attr: int) -> bool:
    """True when a ZIP central-directory external_attr encodes a POSIX symbolic link."""
    return stat.S_ISLNK(external_attr >> 16)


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
    stripped = raw_name[:-1] if is_dir_entry else raw_name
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


def validate_rels_root(
    root: Any,
    *,
    remaining_entries: int,
    refusal_cls: type[Exception],
) -> int:
    """Enforce Relationship element count and Target length bounds on a parsed ``.rels`` root."""
    count = 0
    for elem in root.iter():
        tag = elem.tag
        if isinstance(tag, str) and (tag == "Relationship" or tag.endswith("}Relationship")):
            count += 1
            if count > remaining_entries:
                raise refusal_cls(
                    "zip-bounds-exceeded",
                    "This Word document has too many relationships.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
            target_val = elem.get("Target")
            if target_val is not None and len(target_val) > MAX_DOCX_REL_TARGET_LEN:
                raise refusal_cls(
                    "zip-bounds-exceeded",
                    "This Word document contains an oversized relationship target.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
    return count


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        return
    finally:
        os.close(fd)


def _target_file_mode(dest: Path, *, overwrite: bool) -> int:
    if overwrite and not dest.is_symlink():
        try:
            if dest.is_file():
                return stat.S_IMODE(dest.stat().st_mode)
        except OSError:
            return NEW_FILE_MODE
    return NEW_FILE_MODE


def write_bytes_atomic(
    dest: Path,
    payload: bytes,
    *,
    overwrite: bool,
    refusal_cls: type[Exception],
) -> None:
    """Write ``payload`` atomically via temp file + fsync + replace/link with consistent mode."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    reject_symlink_chain(dest, refusal_cls)
    mode = _target_file_mode(dest, overwrite=overwrite)
    fd, tmp_name = tempfile.mkstemp(prefix=".camp_cite_", suffix=".tmp", dir=str(dest.parent))
    closed = False
    try:
        _write_all(fd, payload)
        os.fsync(fd)
        try:
            os.fchmod(fd, mode)
        except AttributeError:
            pass
        os.close(fd)
        closed = True
        if overwrite:
            os.replace(tmp_name, dest)
        else:
            try:
                os.link(tmp_name, dest)
            except FileExistsError as exc:
                raise refusal_cls(
                    "file-exists",
                    f"Refused to overwrite existing file '{dest.name}'.",
                    "Choose a new output filename or pass overwrite=True to replace it.",
                ) from exc
            finally:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
        _fsync_dir(dest.parent)
    except BaseException:
        if not closed:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        except OSError:
            pass
        raise
