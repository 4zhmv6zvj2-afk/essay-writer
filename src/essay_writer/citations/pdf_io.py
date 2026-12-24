"""Single-fd confined PDF path validation and O_NOFOLLOW + samestat regular-file reader."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    is_link,
    refuse_absolute_symlink_chain,
    workspace_root,
)

MAX_PAGE_IMAGE_PDF_BYTES = 100 * 1024 * 1024
_PDF_MAGIC_HEAD_BYTES = 1024
_READ_CHUNK_BYTES = 65536


class PdfReadError(OSError):
    """Typed ``OSError`` carrying a machine-readable failure reason for PDF safety checks."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class RegularPdfRead:
    """Verified regular-file metadata, optional SHA-256 hex digest, and optional file bytes."""

    stat_result: os.stat_result
    is_pdf: bool = False
    sha256: str | None = None
    data: bytes | None = None


def pdf_magic(body: bytes) -> bool:
    """True when the bytes are a PDF, allowing a short BOM or whitespace prefix."""
    if not body:
        return False
    window = body[:_PDF_MAGIC_HEAD_BYTES].lstrip(b"\xef\xbb\xbf \t\r\n\x0c\x00")
    return window.startswith(b"%PDF-")


def confine_pdf_path(
    path: Path | os.PathLike[str] | str,
    *,
    essay_id: str | None = None,
    require_pdf_suffix: bool = True,
    require_file: bool = False,
    check_symlink_chain: bool = True,
    research_file_fn: Callable[[str, str], Path | None] = research_file,
    workspace_root_fn: Callable[[], Path] = workspace_root,
) -> Path | None:
    """Validate symlink/junction chain, optional ``.pdf`` suffix, and essay confinement."""
    target = Path(path)
    for check_relative in (True, False):
        if check_symlink_chain:
            try:
                refuse_absolute_symlink_chain(target)
                if check_relative and not target.is_absolute():
                    refuse_absolute_symlink_chain(workspace_root_fn() if essay_id else Path.cwd())
            except OSError:
                return None
        if is_link(target):
            return None
        if require_pdf_suffix and target.suffix.lower() != ".pdf":
            return None
        if require_file and not target.is_file():
            return None
        if not (check_relative and essay_id):
            break
        try:
            allowed = research_file_fn(essay_id, str(target))
        except ValueError:
            return None
        if allowed is None:
            return None
        target = allowed
    return target


def read_regular_pdf(
    target: Path | os.PathLike[str] | str,
    *,
    max_bytes: int = MAX_PAGE_IMAGE_PDF_BYTES,
    require_nonempty: bool = False,
    require_pdf_magic: bool = False,
    compute_sha256: bool = False,
    return_bytes: bool = False,
) -> RegularPdfRead:
    """Open ``target`` once via ``O_NOFOLLOW`` + ``samestat`` + ``S_ISREG`` with bounded read."""
    path = Path(target)
    if is_link(path):
        raise PdfReadError("symlink", f"{path.name} cannot be a symlink.")
    lst = os.lstat(path)
    if stat.S_ISLNK(lst.st_mode):
        raise PdfReadError("symlink", f"{path.name} cannot be a symlink.")
    if not stat.S_ISREG(lst.st_mode):
        raise PdfReadError("not-regular", f"{path.name} must be a regular file.")

    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise PdfReadError("not-regular", f"{path.name} must be a regular file.")
        if not os.path.samestat(lst, st):
            raise PdfReadError(
                "symlink",
                f"{path.name} changed while opening (symlink or file swap refused).",
            )
        if require_nonempty and st.st_size <= 0:
            raise PdfReadError("empty", f"{path.name} is empty.")
        if st.st_size > max_bytes:
            raise PdfReadError("too-large", f"{path.name} exceeds the maximum readable PDF size.")

        if not compute_sha256 and not return_bytes:
            head_buf = bytearray()
            while len(head_buf) < _PDF_MAGIC_HEAD_BYTES:
                chunk = os.read(fd, _PDF_MAGIC_HEAD_BYTES - len(head_buf))
                if not chunk:
                    break
                head_buf.extend(chunk)
            if require_nonempty and not head_buf:
                raise PdfReadError("empty", f"{path.name} is empty.")
            is_pdf = pdf_magic(bytes(head_buf))
            if require_pdf_magic and not is_pdf:
                raise PdfReadError("invalid-magic", f"{path.name} is not a valid PDF document.")
            return RegularPdfRead(stat_result=st, is_pdf=is_pdf)

        hasher = hashlib.sha256() if compute_sha256 else None
        buf = bytearray() if return_bytes else None
        head_buf = bytearray()
        total = 0
        while True:
            chunk = os.read(fd, _READ_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise PdfReadError(
                    "too-large",
                    f"{path.name} exceeds the maximum readable PDF size.",
                )
            if len(head_buf) < _PDF_MAGIC_HEAD_BYTES:
                head_buf.extend(chunk[: _PDF_MAGIC_HEAD_BYTES - len(head_buf)])
            if hasher is not None:
                hasher.update(chunk)
            if buf is not None:
                buf.extend(chunk)
        if require_nonempty and total == 0:
            raise PdfReadError("empty", f"{path.name} is empty.")
        is_pdf = pdf_magic(bytes(head_buf))
        if require_pdf_magic and not is_pdf:
            raise PdfReadError("invalid-magic", f"{path.name} is not a valid PDF document.")
        return RegularPdfRead(
            stat_result=st,
            is_pdf=is_pdf,
            sha256=hasher.hexdigest() if hasher is not None else None,
            data=bytes(buf) if buf is not None else None,
        )
    finally:
        os.close(fd)


def read_confined_pdf_bytes(
    path: Path | os.PathLike[str] | str,
    *,
    essay_id: str | None = None,
    max_bytes: int = MAX_PAGE_IMAGE_PDF_BYTES,
    research_file_fn: Callable[[str, str], Path | None] = research_file,
    workspace_root_fn: Callable[[], Path] = workspace_root,
) -> bytes | None:
    """Safely read a regular non-symlink PDF within ``max_bytes`` with optional essay confinement."""
    target = confine_pdf_path(
        path,
        essay_id=essay_id,
        require_pdf_suffix=True,
        require_file=False,
        check_symlink_chain=True,
        research_file_fn=research_file_fn,
        workspace_root_fn=workspace_root_fn,
    )
    if target is None:
        return None
    try:
        result = read_regular_pdf(
            target,
            max_bytes=max_bytes,
            require_nonempty=True,
            require_pdf_magic=True,
            compute_sha256=False,
            return_bytes=True,
        )
    except OSError:
        return None
    return result.data
