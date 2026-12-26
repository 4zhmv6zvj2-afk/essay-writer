"""Policy-driven bounded ZIP archive opening, member validation, and streaming reads."""

from __future__ import annotations

import errno
import hashlib
import io
import os
import re
import stat
import unicodedata
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, BinaryIO, Final

from essay_writer.workspace.paths import (
    is_link,
    refuse_absolute_symlink_chain,
    validate_windows_safe_relative_path,
)

DEFAULT_CHUNK_BYTES: Final[int] = 65_536
DEFAULT_MAX_COMPRESSION_RATIO: Final[int] = 100
DEFAULT_MIN_RATIO_CHECK_BYTES: Final[int] = 1 * 1024 * 1024

_WINDOWS_DRIVE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:")


class ZipGuardError(ValueError):
    """Structured safety error raised when an archive or ZIP member violates policy."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ZipPolicy:
    """Bounds and path-safety policy applied to one ZIP archive consumer."""

    max_archive_bytes: int
    max_entries: int
    max_total_uncompressed: int
    max_member_bytes: int | None = None
    max_member_name_bytes: int | None = None
    max_compression_ratio: int = DEFAULT_MAX_COMPRESSION_RATIO
    min_ratio_check_bytes: int = DEFAULT_MIN_RATIO_CHECK_BYTES
    allow_directories: bool = True
    check_symlink_ancestors: bool = True
    enforce_windows_safe_names: bool = False
    forbid_hidden_segments: bool = False
    forbid_trailing_slash_exts: tuple[str, ...] = ()
    verify_declared_size: bool = False
    chunk_bytes: int = DEFAULT_CHUNK_BYTES


@dataclass(frozen=True)
class ValidatedZipMember:
    """Validated ZIP entry with its normalized casefold key and path segments."""

    info: zipfile.ZipInfo
    name: str
    norm_key: str
    parts: tuple[str, ...]
    is_dir: bool


@dataclass(frozen=True)
class OpenedZip:
    """Bounded, O_NOFOLLOW-opened ZIP archive handle with compressed length and optional hash."""

    archive: zipfile.ZipFile
    archive_len: int
    sha256: str | None


@dataclass
class ZipReadBudget:
    """Tracks cumulative decompressed bytes and ratio bounds across streamed member reads."""

    archive_len: int
    policy: ZipPolicy
    total_uncompressed: int = 0


def _canonical_member_key(path: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", path).casefold())


def _check_regular_mode(mode: int) -> None:
    if stat.S_ISLNK(mode):
        raise ZipGuardError("symlink", "Archive path must not be a symlink.")
    if stat.S_ISDIR(mode):
        raise ZipGuardError("directory", "Archive path is a directory, not a regular file.")
    if not stat.S_ISREG(mode):
        raise ZipGuardError("not-regular", "Archive path must be a regular file.")


def refuse_symlink_path(path: Path, *, check_ancestors: bool = True) -> None:
    """Reject a symlink/junction path and, optionally, any non-OS symlink/junction ancestor."""
    source = Path(path)
    if check_ancestors:
        try:
            refuse_absolute_symlink_chain(source)
            if not source.is_absolute():
                refuse_absolute_symlink_chain(Path.cwd())
        except OSError as exc:
            raise ZipGuardError("symlink", "Archive path cannot be inside a symlink.") from exc
    if is_link(source):
        raise ZipGuardError("symlink", "Archive path must not be a symlink.")


def _open_regular_fd_nofollow(
    path: Path, *, max_bytes: int, check_symlink_ancestors: bool = True
) -> tuple[int, int]:
    """Open a regular file fd without following symlinks, verifying lstat/fstat/samestat and size."""
    source = Path(path)
    refuse_symlink_path(source, check_ancestors=check_symlink_ancestors)
    lstat_st = source.lstat()
    _check_regular_mode(lstat_st.st_mode)

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(source, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ZipGuardError("symlink", "Archive path must not be a symlink.") from exc
        if exc.errno == errno.EISDIR:
            raise ZipGuardError("directory", "Archive path is not a regular file.") from exc
        raise

    handover = False
    try:
        st = os.fstat(fd)
        if not os.path.samestat(lstat_st, st):
            raise ZipGuardError("symlink", "Archive path changed to a symlink or different file.")
        _check_regular_mode(st.st_mode)
        if st.st_size < 0 or st.st_size > max_bytes:
            raise ZipGuardError("archive-too-large", "Archive exceeds maximum size limit.")
        handover = True
        return fd, st.st_size
    finally:
        if not handover:
            os.close(fd)


@contextmanager
def open_regular_file_nofollow(
    path: Path, *, max_bytes: int, check_symlink_ancestors: bool = True
) -> Iterator[tuple[BinaryIO, int]]:
    """Open a regular file without following symlinks, verifying lstat/fstat/samestat and size."""
    fd, size = _open_regular_fd_nofollow(
        path, max_bytes=max_bytes, check_symlink_ancestors=check_symlink_ancestors
    )
    with os.fdopen(fd, "rb") as handle:
        yield handle, size


def _iter_handle_chunks(
    handle: IO[bytes],
    *,
    max_bytes: int,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    error_code: str = "archive-too-large",
    error_message: str = "Archive exceeds maximum size limit.",
) -> Iterator[bytes]:
    total = 0
    while chunk := handle.read(chunk_bytes):
        total += len(chunk)
        if total > max_bytes:
            raise ZipGuardError(error_code, error_message)
        yield chunk


def read_file_bytes_bounded(
    path: Path,
    *,
    max_bytes: int,
    check_symlink_ancestors: bool = True,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
) -> bytes:
    """Read a regular file once without following symlinks, enforcing ``max_bytes``."""
    fd, _size = _open_regular_fd_nofollow(
        path, max_bytes=max_bytes, check_symlink_ancestors=check_symlink_ancestors
    )
    chunks: list[bytes] = []
    total = 0
    limit = max_bytes + 1
    try:
        while total < limit:
            chunk = os.read(fd, min(chunk_bytes, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
    finally:
        os.close(fd)
    if total > max_bytes:
        raise ZipGuardError("archive-too-large", "Archive exceeds maximum size limit.")
    return b"".join(chunks)


@contextmanager
def open_zip_file_bounded(
    path: Path, *, policy: ZipPolicy, compute_sha256: bool = False
) -> Iterator[OpenedZip]:
    """Open a ZIP archive on disk with O_NOFOLLOW, size bounds, and optional single-pass SHA-256."""
    with open_regular_file_nofollow(
        path,
        max_bytes=policy.max_archive_bytes,
        check_symlink_ancestors=policy.check_symlink_ancestors,
    ) as (handle, archive_len):
        digest: str | None = None
        if compute_sha256:
            hasher = hashlib.sha256()
            hashed_bytes = 0
            for chunk in _iter_handle_chunks(
                handle, max_bytes=policy.max_archive_bytes, chunk_bytes=policy.chunk_bytes
            ):
                hashed_bytes += len(chunk)
                hasher.update(chunk)
            digest = hasher.hexdigest()
            archive_len = hashed_bytes
            handle.seek(0)
        with zipfile.ZipFile(handle, "r") as archive:
            yield OpenedZip(archive=archive, archive_len=archive_len, sha256=digest)


def archive_byte_length(archive: zipfile.ZipFile) -> int:
    """Determine the compressed byte length of an open ``ZipFile`` without moving its cursor."""
    fp = getattr(archive, "fp", None)
    if fp is None:
        return 0
    if isinstance(fp, io.BytesIO):
        return len(fp.getbuffer())
    if hasattr(fp, "fileno"):
        try:
            return max(0, os.fstat(fp.fileno()).st_size)
        except (OSError, io.UnsupportedOperation, ValueError):
            pass
    if hasattr(fp, "tell") and hasattr(fp, "seek"):
        try:
            pos = fp.tell()
            end = fp.seek(0, io.SEEK_END)
            fp.seek(pos)
            return max(0, int(end))
        except OSError:
            pass
    return 0


def is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    """True when a ZIP central-directory entry carries the POSIX symlink file type."""
    return stat.S_ISLNK(info.external_attr >> 16)


def checked_member_name(info: zipfile.ZipInfo) -> str:
    """Return ``info.filename`` only when ``orig_filename`` matches ``filename``."""
    orig = getattr(info, "orig_filename", None)
    if not isinstance(orig, str) or orig != info.filename:
        raise ZipGuardError("mismatched-name", "Archive contains a mismatched entry name.")
    return info.filename


def validate_member_name(
    name: str,
    *,
    is_dir: bool | None = None,
    allow_directories: bool = True,
    max_name_bytes: int | None = None,
    enforce_windows_safe_names: bool = False,
    forbid_hidden_segments: bool = False,
    forbid_trailing_slash_exts: tuple[str, ...] = (),
) -> tuple[str, tuple[str, ...]]:
    """Validate one ZIP member path and return ``(casefold_norm_key, segments)``."""
    if (
        not name
        or name != name.strip()
        or any(ord(ch) <= 0x1F for ch in name)
        or "\\" in name
        or name.startswith(("/", "~"))
        or _WINDOWS_DRIVE_RE.match(name) is not None
    ):
        raise ZipGuardError("unsafe-name", "Archive contains an unsafe entry path.")
    if (
        max_name_bytes is not None
        and len(name.encode("utf-8", errors="surrogatepass")) > max_name_bytes
    ):
        raise ZipGuardError("name-too-long", "Archive contains an oversized ZIP member name.")
    has_slash = name.endswith("/")
    effective_dir = has_slash if is_dir is None else is_dir
    trimmed = name[:-1] if (effective_dir and has_slash) else name
    if (
        (has_slash and (not effective_dir or not allow_directories))
        or not trimmed
        or (
            has_slash
            and forbid_trailing_slash_exts
            and trimmed.rstrip(" \t\r\n/.").casefold().endswith(forbid_trailing_slash_exts)
        )
    ):
        raise ZipGuardError("unsafe-name", "Archive contains an unsafe entry path.")
    parts = tuple(trimmed.split("/"))
    for part in parts:
        if part in ("", ".", "..") or part != part.strip() or part.endswith("."):
            raise ZipGuardError("unsafe-name", "Archive contains an unsafe entry path.")
        if forbid_hidden_segments and part.startswith("."):
            raise ZipGuardError("unsafe-name", "Archive contains a hidden entry path.")
    if enforce_windows_safe_names:
        try:
            validate_windows_safe_relative_path(trimmed)
        except ValueError as exc:
            raise ZipGuardError("unsafe-name", f"Windows-unsafe path ({exc}).") from exc
    return _canonical_member_key("/".join(parts)), parts


def safe_member_name(
    info: zipfile.ZipInfo, *, forbid_trailing_slash_exts: tuple[str, ...] = ()
) -> str | None:
    """Return ``info.filename`` when the entry is not a symlink and has a safe, matching name."""
    if is_zip_symlink(info):
        return None
    try:
        name = checked_member_name(info)
        validate_member_name(name, forbid_trailing_slash_exts=forbid_trailing_slash_exts)
    except ZipGuardError:
        return None
    return name


def find_safe_zip_member(
    archive: zipfile.ZipFile,
    target_path: str,
    *,
    forbid_trailing_slash_exts: tuple[str, ...] = (),
) -> str | None:
    """Locate a unique safe non-symlink ZIP member by exact or case-insensitive match."""
    names = archive.namelist()
    target_folded = _canonical_member_key(target_path.lstrip("/"))
    matches = [
        info
        for info in archive.infolist()
        if _canonical_member_key(info.filename.lstrip("/")) == target_folded
    ]
    if len(matches) != 1 or names.count(matches[0].filename) != 1:
        return None
    exts = forbid_trailing_slash_exts
    safe = safe_member_name(matches[0], forbid_trailing_slash_exts=exts)
    if not safe or safe_member_name(archive.getinfo(safe), forbid_trailing_slash_exts=exts) != safe:
        return None
    return safe


def check_compression_ratio(
    uncompressed_size: int, compress_size: int, archive_len: int, policy: ZipPolicy
) -> None:
    """Reject spoofed compression headers and high-ratio single-member ZIP bombs."""
    if compress_size < 0 or compress_size > archive_len:
        raise ZipGuardError("invalid-compression-header", "Invalid ZIP compression header.")
    if uncompressed_size > policy.min_ratio_check_bytes and (
        compress_size <= 0 or uncompressed_size > compress_size * policy.max_compression_ratio
    ):
        raise ZipGuardError(
            "compression-ratio", "Suspiciously compressed entry (compression ratio exceeded)."
        )


def check_archive_compression_ratio(
    total_uncompressed: int, archive_len: int, policy: ZipPolicy
) -> None:
    """Reject split-member archives whose cumulative expansion exceeds the compression ratio."""
    if (
        total_uncompressed > policy.min_ratio_check_bytes
        and total_uncompressed > max(archive_len, 1) * policy.max_compression_ratio
    ):
        raise ZipGuardError(
            "compression-ratio", "Suspiciously compressed archive (compression ratio exceeded)."
        )


def _check_member_bounds(
    member_bytes: int, total_bytes: int, member_cap: int | None, max_total: int
) -> None:
    if member_bytes < 0:
        raise ZipGuardError("invalid-size", "Archive contains an invalid entry size.")
    if member_cap is not None and member_bytes > member_cap:
        raise ZipGuardError("member-too-large", "Oversized ZIP member exceeds size limit.")
    if total_bytes > max_total:
        raise ZipGuardError("uncompressed-too-large", "Archive exceeds decompressed size limit.")


def validate_zip_members(
    archive: zipfile.ZipFile, *, policy: ZipPolicy, archive_len: int | None = None
) -> list[ValidatedZipMember]:
    """Validate all entries against count, path, symlink, duplicate, size, and ratio bounds."""
    infos = archive.infolist()
    if len(infos) > policy.max_entries:
        raise ZipGuardError("too-many-entries", f"Archive has too many entries ({len(infos)}).")
    effective_len = archive_byte_length(archive) if archive_len is None else archive_len
    seen_keys: set[str] = set()
    declared_total = 0
    validated: list[ValidatedZipMember] = []
    for info in infos:
        raw_name = checked_member_name(info)
        if is_zip_symlink(info):
            raise ZipGuardError("symlink-member", "Archive must not contain symlink entries.")
        is_dir = info.is_dir()
        norm_key, parts = validate_member_name(
            raw_name,
            is_dir=is_dir,
            allow_directories=policy.allow_directories,
            max_name_bytes=policy.max_member_name_bytes,
            enforce_windows_safe_names=policy.enforce_windows_safe_names,
            forbid_hidden_segments=policy.forbid_hidden_segments,
            forbid_trailing_slash_exts=policy.forbid_trailing_slash_exts,
        )
        if norm_key in seen_keys:
            raise ZipGuardError("duplicate-member", "Archive contains duplicate entries.")
        seen_keys.add(norm_key)
        declared_total += info.file_size
        _check_member_bounds(
            info.file_size, declared_total, policy.max_member_bytes, policy.max_total_uncompressed
        )
        check_compression_ratio(info.file_size, info.compress_size, effective_len, policy)
        validated.append(ValidatedZipMember(info, raw_name, norm_key, parts, is_dir))
    check_archive_compression_ratio(declared_total, effective_len, policy)
    return validated


def iter_zip_member_chunks(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    budget: ZipReadBudget,
    max_member_bytes: int | None = None,
) -> Iterator[bytes]:
    """Stream one ZIP member in bounded chunks while enforcing size and compression-ratio limits."""
    policy = budget.policy
    caps = [cap for cap in (policy.max_member_bytes, max_member_bytes) if cap is not None]
    member_cap = min(caps) if caps else None
    _check_member_bounds(
        info.file_size,
        budget.total_uncompressed + info.file_size,
        member_cap,
        policy.max_total_uncompressed,
    )
    check_compression_ratio(info.file_size, info.compress_size, budget.archive_len, policy)
    member_total = 0
    with archive.open(info, "r") as handle:
        while chunk := handle.read(policy.chunk_bytes):
            member_total += len(chunk)
            budget.total_uncompressed += len(chunk)
            _check_member_bounds(
                member_total, budget.total_uncompressed, member_cap, policy.max_total_uncompressed
            )
            check_compression_ratio(member_total, info.compress_size, budget.archive_len, policy)
            check_archive_compression_ratio(budget.total_uncompressed, budget.archive_len, policy)
            yield chunk
    if policy.verify_declared_size and member_total != info.file_size:
        raise ZipGuardError("invalid-size", "Archive entry size does not match its header.")


def read_zip_member_bytes(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    budget: ZipReadBudget,
    max_member_bytes: int | None = None,
) -> bytes:
    """Read one ZIP member fully into memory under ``budget`` size and ratio enforcement."""
    return b"".join(
        iter_zip_member_chunks(archive, info, budget=budget, max_member_bytes=max_member_bytes)
    )


def read_zip_member_bounded(
    archive: zipfile.ZipFile,
    member: str | zipfile.ZipInfo,
    *,
    max_bytes: int,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
) -> bytes:
    """Read one ZIP member in bounded chunks, raising ``ZipGuardError`` if it exceeds ``max_bytes``."""
    msg = f"ZIP member {member!r} exceeds {max_bytes} bytes."
    with archive.open(member, "r") as handle:
        return b"".join(
            _iter_handle_chunks(
                handle,
                max_bytes=max_bytes,
                chunk_bytes=chunk_bytes,
                error_code="member-too-large",
                error_message=msg,
            )
        )
