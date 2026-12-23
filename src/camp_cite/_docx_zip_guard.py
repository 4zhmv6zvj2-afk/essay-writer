"""Pure-stdlib file, symlink, ZIP-container safety guard and atomic-write wrapper for ``.docx`` I/O."""

from __future__ import annotations

import errno
import io
import os
import re
import stat
import zipfile
from pathlib import Path
from typing import Final

import camp_cite._docx_security as _sec

MAX_DOCX_FILE_BYTES: Final[int] = 50 * 1024 * 1024
MAX_DOCX_ENTRIES: Final[int] = 2_000
MAX_DOCX_MEMBER_BYTES: Final[int] = 20 * 1024 * 1024
MAX_DOCX_TOTAL_UNCOMPRESSED: Final[int] = 64 * 1024 * 1024
MAX_DOCX_MEMBER_NAME_BYTES: Final[int] = 512
MAX_COMPRESSION_RATIO: Final[float] = 100.0
COMPRESSION_RATIO_MIN_BYTES: Final[int] = 512 * 1024

_OLE_MAGIC: Final[bytes] = b"\xd0\xcf\x11\xe0"
_ENCRYPTED_MARKERS: Final[tuple[bytes, ...]] = (
    b"EncryptionInfo",
    b"EncryptedPackage",
    "EncryptionInfo".encode("utf-16le"),
    "EncryptedPackage".encode("utf-16le"),
)

_CONTROL_AND_BIDI_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)


class DocxRefusalError(Exception):
    """Structured refusal raised when a Word file fails safety, format, or write checks."""

    def __init__(self, code: str, reason: str, next_step: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.next_step = next_step


def _strip_control_and_bidi(text: str) -> str:
    if not text:
        return ""
    return _CONTROL_AND_BIDI_RE.sub("", text)


def reject_symlink_chain(path: Path) -> None:
    """Reject symlinks on ``path`` or any ancestor directory (exempting macOS root links)."""
    _sec.reject_symlink_chain(path, DocxRefusalError)


def _read_file_bytes_bounded(path: Path) -> bytes:
    reject_symlink_chain(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    flags |= getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError as exc:
        raise DocxRefusalError(
            "file-not-found",
            f"Word file could not be found: {path.name}.",
            "Check the file path and try again.",
        ) from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise DocxRefusalError(
                "symlink-refused",
                "Linked files or shortcuts cannot be opened for safety.",
                "Move or copy the Word file into a regular folder and try again.",
            ) from exc
        raise DocxRefusalError(
            "io-error",
            f"Word file could not be opened: {path.name}.",
            "Check that the file is not locked in another app and permissions allow reading.",
        ) from exc

    chunks: list[bytes] = []
    total = 0
    limit = MAX_DOCX_FILE_BYTES + 1
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise DocxRefusalError(
                "invalid-file",
                "Only regular Word (.docx) files can be checked.",
                "Choose a regular .docx file and try again.",
            )
        if st.st_size > MAX_DOCX_FILE_BYTES:
            total = st.st_size
        else:
            while total < limit:
                chunk = os.read(fd, min(65536, limit - total))
                if not chunk:
                    break
                total += len(chunk)
                chunks.append(chunk)
    finally:
        os.close(fd)

    if total > MAX_DOCX_FILE_BYTES:
        raise DocxRefusalError(
            "file-too-large",
            f"This Word file exceeds the {MAX_DOCX_FILE_BYTES // (1024 * 1024)} MB safety limit.",
            "Reduce embedded media size or save a text-focused copy as .docx and try again.",
        )
    return b"".join(chunks)


def _read_and_check_zip_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    archive_len: int,
    total_uncompressed: int,
    total_compressed: int,
    rels_total_bytes: int,
) -> tuple[bytes | None, int, int, int]:
    return _sec.read_and_check_zip_member(
        zf,
        info,
        archive_len=archive_len,
        total_uncompressed=total_uncompressed,
        total_compressed=total_compressed,
        rels_total_bytes=rels_total_bytes,
        max_name_bytes=MAX_DOCX_MEMBER_NAME_BYTES,
        max_member_bytes=MAX_DOCX_MEMBER_BYTES,
        max_total_uncompressed=MAX_DOCX_TOTAL_UNCOMPRESSED,
        min_ratio_bytes=COMPRESSION_RATIO_MIN_BYTES,
        max_ratio=MAX_COMPRESSION_RATIO,
        refusal_cls=DocxRefusalError,
    )


def _validate_and_read_zip_members(raw: bytes) -> dict[str, bytes]:
    if raw.startswith(_OLE_MAGIC):
        if any(marker in raw for marker in _ENCRYPTED_MARKERS):
            raise DocxRefusalError(
                "encrypted-docx",
                "This Word file is password-protected or encrypted and cannot be read.",
                "Remove password protection before checking.",
            )
        raise DocxRefusalError(
            "legacy-doc",
            "Legacy .doc files are not supported.",
            "Save this file as .docx in Word.",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw), "r")
    except zipfile.BadZipFile as exc:
        raise DocxRefusalError(
            "corrupt-docx",
            "This file is not a valid Word (.docx) document or its archive is damaged.",
            "Open the file in Word and re-save it as .docx, then try checking again.",
        ) from exc

    members: dict[str, bytes] = {}
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_DOCX_ENTRIES:
            raise DocxRefusalError(
                "zip-bounds-exceeded",
                "This Word archive contains too many entries to scan safely.",
                "Re-save a clean copy of the document in Word and try again.",
            )

        names_folded: set[str] = set()
        for info in infos:
            if _sec.is_zip_symlink(info.external_attr):
                raise DocxRefusalError(
                    "corrupt-docx",
                    "This Word archive contains a symbolic link entry.",
                    "Re-save a clean copy of the document in Word and try again.",
                )
            _sec.validate_and_normalize_zip_member_name(
                _sec.checked_zip_member_name(info, DocxRefusalError),
                seen_folded=names_folded,
                refusal_cls=DocxRefusalError,
            )
        if "encryptioninfo" in names_folded or "encryptedpackage" in names_folded:
            raise DocxRefusalError(
                "encrypted-docx",
                "This Word file is password-protected or encrypted and cannot be read.",
                "Remove password protection before checking.",
            )

        archive_len = len(raw)
        total_uncompressed = 0
        total_compressed = 0
        rels_total_bytes = 0
        for info in infos:
            payload, total_uncompressed, total_compressed, rels_total_bytes = (
                _read_and_check_zip_member(
                    zf,
                    info,
                    archive_len=archive_len,
                    total_uncompressed=total_uncompressed,
                    total_compressed=total_compressed,
                    rels_total_bytes=rels_total_bytes,
                )
            )
            if payload is not None:
                members[info.filename] = payload

    if "word/document.xml" not in members:
        raise DocxRefusalError(
            "corrupt-docx",
            "This file is missing Word document content (word/document.xml).",
            "Save this file as .docx in Word.",
        )
    return members


def _write_bytes_atomic(dest: Path, payload: bytes, *, overwrite: bool) -> None:
    _sec.write_bytes_atomic(dest, payload, overwrite=overwrite, refusal_cls=DocxRefusalError)
