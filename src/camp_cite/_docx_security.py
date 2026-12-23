"""Path, symlink, zip-member, and XML token safety checks for ``.docx`` I/O."""

from __future__ import annotations

import errno
import os
import posixpath
import re
import stat
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Final

MAC_SYSTEM_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
MAX_DOCX_RELS_BYTES: Final[int] = 1 * 1024 * 1024
MAX_DOCX_RELS_ENTRIES: Final[int] = 5_000
MAX_DOCX_REL_TARGET_LEN: Final[int] = 2_048
NEW_FILE_MODE: Final[int] = 0o644
CORE_XML_MEMBERS: Final[frozenset[str]] = frozenset(
    {
        "word/document.xml",
        "word/styles.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
        "word/comments.xml",
    }
)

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


def checked_zip_member_name(info: zipfile.ZipInfo, refusal_cls: type[Exception]) -> str:
    """Return the ZIP entry name, refusing mismatches between ``orig_filename`` and ``filename``."""
    orig = getattr(info, "orig_filename", None)
    raw_name = orig if isinstance(orig, str) else info.filename
    if raw_name != info.filename:
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive contains an unsafe internal file path.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    return raw_name


def is_zip_symlink(external_attr: int) -> bool:
    """True when a ZIP central-directory external_attr encodes a POSIX symbolic link."""
    return stat.S_ISLNK(external_attr >> 16)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _walk_and_reject_symlinks(start: Path, refusal_cls: type[Exception]) -> None:
    cur = start
    while True:
        is_os_root_link = (
            cur.is_absolute()
            and cur.parent == cur.parent.parent
            and cur.name in MAC_SYSTEM_ROOT_SYMLINK_NAMES
        )
        if _is_link(cur) and not is_os_root_link:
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


def read_and_check_zip_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    archive_len: int,
    total_uncompressed: int,
    total_compressed: int,
    rels_total_bytes: int,
    max_name_bytes: int,
    max_member_bytes: int,
    max_total_uncompressed: int,
    min_ratio_bytes: int,
    max_ratio: float,
    refusal_cls: type[Exception],
) -> tuple[bytes | None, int, int, int]:
    """Stream one ZIP member enforcing size, compression ratio, and cumulative ``.rels`` bounds."""
    raw_name = checked_zip_member_name(info, refusal_cls)
    if len(raw_name.encode("utf-8", errors="surrogatepass")) > max_name_bytes:
        raise refusal_cls(
            "zip-bounds-exceeded",
            "This Word archive contains an oversized internal entry name.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    if info.file_size > max_member_bytes:
        raise refusal_cls(
            "zip-bounds-exceeded",
            "This Word archive contains an oversized internal file.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    is_rels = not info.is_dir() and is_rels_part_name(raw_name)
    if is_rels and info.file_size > MAX_DOCX_RELS_BYTES:
        raise refusal_cls(
            "zip-bounds-exceeded",
            "This Word document relationships exceed size limit.",
            "Re-save a clean copy of the document in Word and try again.",
        )
    check_compression_ratio(
        info.file_size,
        info.compress_size,
        archive_len,
        min_bytes=min_ratio_bytes,
        max_ratio=max_ratio,
        refusal_cls=refusal_cls,
    )
    total_compressed += info.compress_size
    keep_xml = not info.is_dir() and (raw_name in CORE_XML_MEMBERS or is_xml_part_name(raw_name))
    member_chunks: list[bytes] = []
    member_total = 0
    try:
        with zf.open(info, "r") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                member_total += len(chunk)
                total_uncompressed += len(chunk)
                if member_total > max_member_bytes or total_uncompressed > max_total_uncompressed:
                    raise refusal_cls(
                        "zip-bounds-exceeded",
                        "This Word archive expands beyond safe memory limits.",
                        "Re-save a clean copy of the document in Word and try again.",
                    )
                if is_rels:
                    rels_total_bytes += len(chunk)
                    if rels_total_bytes > MAX_DOCX_RELS_BYTES:
                        raise refusal_cls(
                            "zip-bounds-exceeded",
                            "This Word document relationships exceed size limit.",
                            "Re-save a clean copy of the document in Word and try again.",
                        )
                check_compression_ratio(
                    member_total,
                    info.compress_size,
                    archive_len,
                    min_bytes=min_ratio_bytes,
                    max_ratio=max_ratio,
                    refusal_cls=refusal_cls,
                )
                check_compression_ratio(
                    total_uncompressed,
                    total_compressed,
                    archive_len,
                    min_bytes=min_ratio_bytes,
                    max_ratio=max_ratio,
                    refusal_cls=refusal_cls,
                )
                if keep_xml:
                    member_chunks.append(chunk)
    except (zipfile.BadZipFile, RuntimeError) as exc:
        msg = str(exc).casefold()
        if "encrypted" in msg or "password" in msg:
            raise refusal_cls(
                "encrypted-docx",
                "This Word file is password-protected or encrypted and cannot be read.",
                "Remove password protection before checking.",
            ) from exc
        raise refusal_cls(
            "corrupt-docx",
            "This Word archive is damaged and cannot be read cleanly.",
            "Open the file in Word and re-save it as .docx, then try checking again.",
        ) from exc
    payload = b"".join(member_chunks) if keep_xml else None
    return payload, total_uncompressed, total_compressed, rels_total_bytes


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


_REPLACE_BACKOFF_SECONDS = (0.02, 0.04, 0.08, 0.12, 0.16)
_RETRYABLE_REPLACE_WINERRORS = frozenset({5, 32, 33})
_UNSUPPORTED_LINK_ERRNOS = frozenset(
    code
    for name in ("ENOTSUP", "EOPNOTSUPP", "EXDEV", "ENOSYS")
    if (code := getattr(errno, name, None)) is not None
)
_UNSUPPORTED_LINK_WINERRORS = frozenset({1, 50})


def _atomic_replace(src: str | os.PathLike[str], dst: Path) -> None:
    attempt = 0
    while True:
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            is_retryable_win = sys.platform == "win32" and (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) in _RETRYABLE_REPLACE_WINERRORS
            )
            if not is_retryable_win or attempt >= len(_REPLACE_BACKOFF_SECONDS):
                if is_retryable_win and dst.suffix.casefold() == ".docx":
                    raise PermissionError(
                        exc.errno,
                        f"Cannot replace '{dst.name}' because it is open in another program. "
                        "Close Microsoft Word and try again.",
                        str(dst),
                    ) from exc
                raise
            time.sleep(_REPLACE_BACKOFF_SECONDS[attempt])
            attempt += 1


def _is_unsupported_link_error(exc: OSError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror in _UNSUPPORTED_LINK_WINERRORS:
        return True
    return exc.errno in _UNSUPPORTED_LINK_ERRNOS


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
    reject_symlink_chain(dest, refusal_cls)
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
        except (AttributeError, OSError):
            pass
        os.close(fd)
        closed = True
        if overwrite:
            _atomic_replace(tmp_name, dest)
        else:
            try:
                try:
                    os.link(tmp_name, dest)
                except FileExistsError as exc:
                    raise refusal_cls(
                        "file-exists",
                        f"Refused to overwrite existing file '{dest.name}'.",
                        "Choose a new output filename or pass overwrite=True to replace it.",
                    ) from exc
                except OSError as exc:
                    if not _is_unsupported_link_error(exc):
                        raise
                    excl_flags = (
                        os.O_CREAT
                        | os.O_EXCL
                        | os.O_WRONLY
                        | getattr(os, "O_BINARY", 0)
                        | getattr(os, "O_NOFOLLOW", 0)
                    )
                    try:
                        dst_fd = os.open(dest, excl_flags, mode)
                    except FileExistsError as exists_exc:
                        raise refusal_cls(
                            "file-exists",
                            f"Refused to overwrite existing file '{dest.name}'.",
                            "Choose a new output filename or pass overwrite=True to replace it.",
                        ) from exists_exc
                    try:
                        _write_all(dst_fd, payload)
                        os.fsync(dst_fd)
                        try:
                            os.fchmod(dst_fd, mode)
                        except (AttributeError, OSError):
                            pass
                    except BaseException:
                        try:
                            os.close(dst_fd)
                        except OSError:
                            pass
                        try:
                            os.unlink(dest)
                        except OSError:
                            pass
                        raise
                    else:
                        os.close(dst_fd)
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
