"""Confined PDF byte reading, bounded in-memory PDFium saving, and single-page slicing."""

from __future__ import annotations

import ctypes
import os
import re
import stat
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

from essay_writer.citations.pdf_extract import MAX_PDF_PAGES, PDFIUM_LOCK
from essay_writer.citations.pdf_gaps import MAX_PAGE_IMAGE_PDF_BYTES, pdf_magic
from essay_writer.workspace.known_paths import research_file

FORBIDDEN_SLICE_PDF_TOKENS_RE = re.compile(
    rb"/(?:Metadata|PieceInfo|AA|JavaScript|JS|OpenAction|Launch|RichMedia|"
    rb"Filespec|EF|EmbeddedFiles|AcroForm|XFA|Annots|ObjStm)(?![A-Za-z0-9_])"
)
_PDF_WS = frozenset(b" \t\r\n\f\x00")
_PDF_DELIM = frozenset(b"()<>[]{}/%")
_PDF_WS_OR_DELIM = _PDF_WS | _PDF_DELIM
_BYTE_PERCENT = ord("%")
_BYTE_LPAREN = ord("(")
_BYTE_RPAREN = ord(")")
_BYTE_SLASH = ord("/")
_BYTE_LT = ord("<")
_BYTE_GT = ord(">")
_BYTE_LBRACKET = ord("[")
_BYTE_BACKSLASH = ord("\\")
_BYTE_RBRACKET = ord("]")
_PDF_TOP_SCAN_RE = re.compile(
    rb"(?<![^ \t\r\n\f\x00()<>[\]{}/%])\d+[ \t\r\n\f\x00]+\d+[ \t\r\n\f\x00]+obj"
    rb"(?=[ \t\r\n\f\x00()<>[\]{}/%])|[(\[<%]"
)
_PDF_STREAM_START_RE = re.compile(rb"[ \t\r\n\f\x00]*stream(?:\r\n|\n)")
_PDF_ENDSTREAM_AFTER_BODY_RE = re.compile(rb"(?:\r\n|\n|\r)?endstream(?![A-Za-z0-9_])")
_PDF_COMMENT_END_RE = re.compile(rb"[\r\n]")


def read_confined_pdf_bytes(path: Path, *, essay_id: str | None = None) -> bytes | None:
    """Safely read a regular non-symlink PDF under MAX_PAGE_IMAGE_PDF_BYTES with optional essay confinement."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf":
        return None
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return None
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf":
            return None

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(target, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > MAX_PAGE_IMAGE_PDF_BYTES:
            return None
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PAGE_IMAGE_PDF_BYTES:
                return None
            chunks.append(chunk)
        data = b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if pdf_magic(data) else None


class ByteLimitExceeded(Exception):
    """Raised by ``BoundedBytesWriter`` as soon as a write would exceed ``max_bytes``."""


class BoundedBytesWriter:
    """In-memory byte writer that aborts early without retaining memory past ``max_bytes``."""

    def __init__(self, *, max_bytes: int) -> None:
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        self.max_bytes = max_bytes
        self.total_bytes = 0
        self.exceeded = False
        self._buf = bytearray()

    def abort(self) -> None:
        self.exceeded = True
        self._buf.clear()

    def write(self, data: bytes | bytearray | memoryview) -> int:
        size = len(data)
        self.total_bytes += size
        if self.exceeded or self.total_bytes > self.max_bytes:
            self.abort()
            raise ByteLimitExceeded(f"PDF slice exceeded {self.max_bytes} bytes")
        self._buf.extend(data)
        return size

    def getvalue(self) -> bytes:
        return b"" if self.exceeded else bytes(self._buf)


def save_pdf_bounded(dst_doc: Any, *, max_bytes: int) -> bytes | None:
    """Serialize ``dst_doc`` with early abort in PDFium as soon as ``max_bytes`` is exceeded."""
    writer = BoundedBytesWriter(max_bytes=max_bytes)
    cb_type = dict(pdfium.raw.FPDF_FILEWRITE._fields_)["WriteBlock"]

    def _write_block(_self: Any, p_data: Any, size: int) -> int:
        chunk_len = int(size)
        if chunk_len < 0:
            writer.abort()
            return 0
        if chunk_len == 0:
            return 1
        if not p_data:
            writer.abort()
            return 0
        if writer.exceeded or writer.total_bytes + chunk_len > writer.max_bytes:
            writer.abort()
            return 0
        try:
            writer.write(ctypes.string_at(p_data, chunk_len))
        except ByteLimitExceeded:
            return 0
        return 1

    file_write = pdfium.raw.FPDF_FILEWRITE()
    file_write.version = 1
    file_write.WriteBlock = cb_type(_write_block)
    ok = pdfium.raw.FPDF_SaveAsCopy(dst_doc.raw, ctypes.byref(file_write), 0)
    if not ok or writer.exceeded:
        return None
    return writer.getvalue()


def _skip_pdf_ws_and_comments(data: bytes, pos: int) -> int:
    n = len(data)
    while pos < n:
        b = data[pos]
        if b in _PDF_WS:
            pos += 1
        elif b == _BYTE_PERCENT:
            m = _PDF_COMMENT_END_RE.search(data, pos + 1)
            pos = m.end() if m is not None else n
        else:
            break
    return pos


def _is_stream_keyword_at(data: bytes, pos: int) -> bool:
    if not data.startswith(b"stream", pos):
        return False
    after = pos + 6
    if after >= len(data):
        return True
    b = data[after]
    return not ((65 <= b <= 90) or (97 <= b <= 122) or (48 <= b <= 57) or b == 95)


def _skip_pdf_literal_string(data: bytes, pos: int) -> int:
    """Skip a balanced PDF literal string starting at '('; return end index or -1 if malformed."""
    n = len(data)
    if pos >= n or data[pos] != _BYTE_LPAREN:
        return -1
    depth = 1
    pos += 1
    while pos < n and depth > 0:
        b = data[pos]
        if b == _BYTE_BACKSLASH:
            pos += 2
            continue
        if b == _BYTE_LPAREN:
            depth += 1
        elif b == _BYTE_RPAREN:
            depth -= 1
        pos += 1
    return pos if depth == 0 else -1


def _skip_pdf_array(data: bytes, pos: int) -> int:
    """Skip a balanced PDF array starting at '['; return end index or -1 if malformed."""
    n = len(data)
    if pos >= n or data[pos] != _BYTE_LBRACKET:
        return -1
    depth = 1
    pos += 1
    while pos < n and depth > 0:
        b = data[pos]
        if b == _BYTE_PERCENT:
            pos = _skip_pdf_ws_and_comments(data, pos)
            continue
        if b == _BYTE_LPAREN:
            end = _skip_pdf_literal_string(data, pos)
            if end < 0:
                return -1
            pos = end
            continue
        if b == _BYTE_LT:
            if data[pos : pos + 2] == b"<<":
                pos += 2
                continue
            gt = data.find(b">", pos + 1)
            if gt < 0:
                return -1
            pos = gt + 1
            continue
        if b == _BYTE_LBRACKET:
            depth += 1
        elif b == _BYTE_RBRACKET:
            depth -= 1
        pos += 1
    return pos if depth == 0 else -1


def _skip_pdf_nested_dict(data: bytes, pos: int) -> int:
    """Skip a balanced nested PDF dictionary starting at '<<'; return end index or -1."""
    n = len(data)
    if data[pos : pos + 2] != b"<<":
        return -1
    depth = 1
    pos += 2
    while pos < n and depth > 0:
        b = data[pos]
        if b == _BYTE_PERCENT:
            pos = _skip_pdf_ws_and_comments(data, pos)
            continue
        if b == _BYTE_LPAREN:
            end = _skip_pdf_literal_string(data, pos)
            if end < 0:
                return -1
            pos = end
            continue
        if b == _BYTE_LT:
            if data[pos : pos + 2] == b"<<":
                depth += 1
                pos += 2
                continue
            gt = data.find(b">", pos + 1)
            if gt < 0:
                return -1
            pos = gt + 1
            continue
        if b == _BYTE_GT:
            if data[pos : pos + 2] == b">>":
                depth -= 1
                pos += 2
                continue
            return -1
        pos += 1
    return pos if depth == 0 else -1


def _skip_pdf_value(data: bytes, pos: int) -> int:
    """Skip one PDF dictionary value (including indirect ref 'N M R'); return end or -1."""
    n = len(data)
    pos = _skip_pdf_ws_and_comments(data, pos)
    if pos >= n or data[pos : pos + 2] == b">>":
        return -1
    b = data[pos]
    if b == _BYTE_LPAREN:
        return _skip_pdf_literal_string(data, pos)
    if b == _BYTE_LBRACKET:
        return _skip_pdf_array(data, pos)
    if b == _BYTE_LT:
        if data[pos : pos + 2] == b"<<":
            return _skip_pdf_nested_dict(data, pos)
        gt = data.find(b">", pos + 1)
        return gt + 1 if gt >= 0 else -1
    if b == _BYTE_SLASH:
        end = pos + 1
        while end < n and data[end] not in _PDF_WS_OR_DELIM:
            end += 1
        return end
    if b in _PDF_DELIM:
        return -1
    t1_end = pos
    while t1_end < n and data[t1_end] not in _PDF_WS_OR_DELIM:
        t1_end += 1
    if data[pos:t1_end].isdigit():
        p2 = _skip_pdf_ws_and_comments(data, t1_end)
        t2_end = p2
        while t2_end < n and data[t2_end] not in _PDF_WS_OR_DELIM:
            t2_end += 1
        if t2_end > p2 and data[p2:t2_end].isdigit():
            p3 = _skip_pdf_ws_and_comments(data, t2_end)
            t3_end = p3
            while t3_end < n and data[t3_end] not in _PDF_WS_OR_DELIM:
                t3_end += 1
            if data[p3:t3_end] == b"R":
                return t3_end
    return t1_end


def _parse_pdf_dict_and_length(data: bytes, pos: int) -> tuple[int, int | None] | None:
    """Parse a balanced top-level PDF dictionary as (key, value) pairs and extract /Length.

    Any unexpected non-name token in key position fails closed by invalidating /Length.
    """
    n = len(data)
    if data[pos : pos + 2] != b"<<":
        return None
    pos += 2
    length_value: int | None = None
    length_invalid = False
    while pos < n:
        pos = _skip_pdf_ws_and_comments(data, pos)
        if pos >= n:
            return None
        if data[pos : pos + 2] == b">>":
            return pos + 2, (None if length_invalid else length_value)
        if data[pos] != _BYTE_SLASH:
            length_invalid = True
            end = _skip_pdf_value(data, pos)
            if end < 0:
                return None
            pos = end
            continue
        name_end = pos + 1
        while name_end < n and data[name_end] not in _PDF_WS_OR_DELIM:
            name_end += 1
        key_name = data[pos:name_end]
        if b"#" in key_name:
            length_invalid = True
        pos = name_end

        if key_name == b"/Length":
            d_start = pos
            while d_start < n and data[d_start] in _PDF_WS:
                d_start += 1
            val_pos = d_start
            while val_pos < n and 48 <= data[val_pos] <= 57:
                val_pos += 1
            after_val_ws = val_pos
            while after_val_ws < n and data[after_val_ws] in _PDF_WS:
                after_val_ws += 1
            if (
                length_value is None
                and d_start > pos
                and 1 <= (val_pos - d_start) <= 18
                and after_val_ws < n
                and (
                    data[after_val_ws] == _BYTE_SLASH
                    or data[after_val_ws : after_val_ws + 2] == b">>"
                )
            ):
                length_value = int(data[d_start:val_pos])
                pos = after_val_ws
                continue
            length_invalid = True

        val_end = _skip_pdf_value(data, pos)
        if val_end < 0:
            check_close = _skip_pdf_ws_and_comments(data, pos)
            if data[check_close : check_close + 2] == b">>":
                return check_close + 2, None
            return None
        pos = val_end
    return None


def strip_verified_pdf_stream_bodies(pdf_bytes: bytes) -> bytes:
    """Strip only length-verified PDF stream bodies so dictionary/structure tokens stay intact.

    A ``stream\\r?\\n...endstream`` body is skipped only when its immediately preceding
    indirect-object dictionary specifies a single explicit non-negative literal integer
    ``/Length <N>`` (not an indirect ``N 0 R`` reference) and ``stream_body_start + N``
    lands directly on optional ``\\r\\n``/``\\n``/``\\r`` + ``endstream``. Missing, indirect,
    negative, ambiguous, malformed, or out-of-bounds lengths keep bytes intact (fail closed).
    """
    n = len(pdf_bytes)
    out: list[bytes] = []
    cursor = 0
    pos = 0
    while pos < n:
        match = _PDF_TOP_SCAN_RE.search(pdf_bytes, pos)
        if match is None:
            break
        start = match.start()
        token = match.group(0)
        if token == b"%":
            pos = _skip_pdf_ws_and_comments(pdf_bytes, start)
            continue
        if token == b"(":
            end = _skip_pdf_literal_string(pdf_bytes, start)
            if end < 0:
                break
            pos = end
            continue
        if token == b"[":
            end = _skip_pdf_array(pdf_bytes, start)
            if end < 0:
                break
            pos = end
            continue
        if token == b"<":
            if pdf_bytes[start : start + 2] == b"<<":
                parsed = _parse_pdf_dict_and_length(pdf_bytes, start)
                if parsed is None:
                    break
                dict_end = parsed[0]
                after_dict = _skip_pdf_ws_and_comments(pdf_bytes, dict_end)
                if _is_stream_keyword_at(pdf_bytes, after_dict):
                    break
                pos = dict_end
                continue
            gt = pdf_bytes.find(b">", start + 1)
            if gt < 0:
                break
            pos = gt + 1
            continue

        obj_body_pos = _skip_pdf_ws_and_comments(pdf_bytes, match.end())
        if pdf_bytes[obj_body_pos : obj_body_pos + 2] != b"<<":
            pos = obj_body_pos
            continue
        parsed = _parse_pdf_dict_and_length(pdf_bytes, obj_body_pos)
        if parsed is None:
            break
        dict_end, length = parsed
        stream_match = _PDF_STREAM_START_RE.match(pdf_bytes, dict_end)
        if stream_match is None:
            after_dict = _skip_pdf_ws_and_comments(pdf_bytes, dict_end)
            if _is_stream_keyword_at(pdf_bytes, after_dict):
                break
            pos = dict_end
            continue
        stream_body_start = stream_match.end()
        if length is None:
            break
        end_pos = stream_body_start + length
        if end_pos > n:
            break
        end_match = _PDF_ENDSTREAM_AFTER_BODY_RE.match(pdf_bytes, end_pos)
        if end_match is None:
            break
        out.append(pdf_bytes[cursor:stream_body_start])
        cursor = end_pos
        pos = end_match.end()

    if not out:
        return pdf_bytes
    out.append(pdf_bytes[cursor:])
    return b"".join(out)


def slice_pdf_page_bytes(
    path: Path,
    page_index: int,
    *,
    essay_id: str | None = None,
    max_pdf_bytes: int = 1_200_000,
) -> bytes | None:
    """Slice one annotation-free PDF page in memory into a metadata-stripped single-page PDF."""
    if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
        return None
    if isinstance(max_pdf_bytes, bool) or not isinstance(max_pdf_bytes, int) or max_pdf_bytes <= 0:
        return None
    data = read_confined_pdf_bytes(path, essay_id=essay_id)
    if data is None:
        return None

    src_doc = None
    dst_doc = None
    with PDFIUM_LOCK:
        try:
            src_doc = pdfium.PdfDocument(data)
            page_count = min(len(src_doc), MAX_PDF_PAGES)
            if page_index >= page_count:
                return None
            if src_doc.get_formtype() != pdfium.raw.FORMTYPE_NONE:
                return None
            if src_doc.count_attachments() > 0:
                return None
            src_page = src_doc[page_index]
            try:
                annot_count = int(pdfium.raw.FPDFPage_GetAnnotCount(src_page.raw))
                if annot_count != 0:
                    return None
            finally:
                src_page.close()

            dst_doc = pdfium.PdfDocument.new()
            dst_doc.import_pages(src_doc, pages=[page_index])
            if len(dst_doc) != 1:
                return None
            dst_page = dst_doc[0]
            try:
                if int(pdfium.raw.FPDFPage_GetAnnotCount(dst_page.raw)) != 0:
                    return None
            finally:
                dst_page.close()

            sliced = save_pdf_bounded(dst_doc, max_bytes=max_pdf_bytes)
        except Exception:
            return None
        finally:
            if dst_doc is not None:
                dst_doc.close()
            if src_doc is not None:
                src_doc.close()

    if sliced is None or not sliced.startswith(b"%PDF-") or len(sliced) > max_pdf_bytes:
        return None
    if FORBIDDEN_SLICE_PDF_TOKENS_RE.search(strip_verified_pdf_stream_bodies(sliced)) is not None:
        return None
    return sliced
