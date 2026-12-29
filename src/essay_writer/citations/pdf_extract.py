"""Bounded PDF text extraction via pypdfium2 with unencrypted stream fallback."""

from __future__ import annotations

import itertools
import re
import threading
import unicodedata
import zlib
from typing import Any

import pypdfium2 as pdfium

from essay_writer.citations.pdf_gaps import pdf_magic
from essay_writer.citations.pdf_grounding_helpers import (
    PDF_TYPOGRAPHIC_NORMALIZE_MAP,
    extract_two_column_page_text,
    has_pdf_encrypt_name,
)
from essay_writer.domain.manuscript_codec import join_soft_hyphen_wraps
from essay_writer.domain.text_norm import LIGATURE_SOFT_HYPHEN_TRANS

MAX_STREAM_BYTES = 4 * 1024 * 1024
MAX_DOC_STREAM_BYTES = 16 * 1024 * 1024
MAX_DOC_TEXT_CHARS = 4_000_000
MAX_PDF_PAGES = 512
MAX_PDF_OBJECTS = 50_000
MAX_PDF_STREAMS = 5_000
_BYTE_BACKSLASH = ord("\\")
_BYTE_RPAREN = ord(")")

# PDFium is not thread-safe; serialize all pypdfium2 calls process-wide.
PDFIUM_LOCK = threading.Lock()


def _unescape(raw: bytes) -> str:
    inner = raw[1:-1]
    text = bytearray()
    index = 0
    while index < len(inner):
        byte = inner[index]
        if byte == 0x5C and index + 1 < len(inner):
            nxt = inner[index + 1]
            mapping = {ord("n"): ord("\n"), ord("r"): ord("\r"), ord("t"): ord("\t")}
            text.append(mapping.get(nxt, nxt))
            index += 2
            continue
        text.append(byte)
        index += 1
    return text.decode("latin-1", errors="ignore")


_OBJ_HEADER = re.compile(rb"(\d{1,9})\s+0\s+obj\b")


def objects(data: bytes) -> dict[int, bytes]:
    found: dict[int, bytes] = {}
    pos = 0
    size = len(data)
    while pos < size and len(found) < MAX_PDF_OBJECTS:
        match = _OBJ_HEADER.search(data, pos)
        if match is None:
            break
        body_start = match.end()
        end_pos = data.find(b"endobj", body_start)
        if end_pos == -1:
            break
        found[int(match.group(1))] = data[body_start:end_pos]
        pos = end_pos + len(b"endobj")
    return found


def streams(body: bytes, *, budget: list[int] | None = None) -> list[bytes]:
    chunks: list[bytes] = []
    pos = 0
    size = len(body)
    active_budget = budget if budget is not None else [MAX_DOC_STREAM_BYTES]
    while pos < size and len(chunks) < MAX_PDF_STREAMS:
        remaining = active_budget[0]
        if remaining <= 0:
            break
        start_kw = body.find(b"stream", pos)
        if start_kw == -1:
            break
        after = start_kw + len(b"stream")
        if after < size and body[after : after + 2] == b"\r\n":
            raw_start = after + 2
        elif after < size and body[after : after + 1] in (b"\n", b"\r"):
            raw_start = after + 1
        else:
            pos = after
            continue
        end_pos = body.find(b"endstream", raw_start)
        if end_pos == -1:
            break
        header = body[max(0, start_kw - 200) : start_kw]
        if b"FlateDecode" in header:
            raw = body[raw_start:end_pos].rstrip(b"\r\n")
            cap = min(MAX_STREAM_BYTES, remaining)
            try:
                decompressor = zlib.decompressobj()
                raw = decompressor.decompress(raw, cap)
            except zlib.error:
                raw = raw[:cap]
        else:
            trimmed_end = end_pos
            while trimmed_end > raw_start and body[trimmed_end - 1] in (10, 13):
                trimmed_end -= 1
            raw = body[raw_start : min(trimmed_end, raw_start + remaining)]
        active_budget[0] = max(0, active_budget[0] - len(raw))
        chunks.append(raw)
        pos = end_pos + len(b"endstream")
    return chunks


def paren_text(blob: bytes) -> str:
    pieces: list[str] = []
    idx = 0
    size = len(blob)
    while idx < size:
        open_pos = blob.find(b"(", idx)
        if open_pos == -1:
            break
        cursor = open_pos + 1
        closed = False
        while cursor < size:
            byte = blob[cursor]
            if byte == _BYTE_BACKSLASH:
                cursor += 2
                continue
            if byte == _BYTE_RPAREN:
                piece = _unescape(blob[open_pos : cursor + 1])
                if piece.strip():
                    pieces.append(piece)
                idx = cursor + 1
                closed = True
                break
            cursor += 1
        if not closed:
            break
    return "\n".join(pieces)


_LIGATURE_AND_CONTROL_TABLE: dict[int, str | None] = {
    **LIGATURE_SOFT_HYPHEN_TRANS,
    **str.maketrans(
        {
            "\u00a0": " ",
            **PDF_TYPOGRAPHIC_NORMALIZE_MAP,
            "\x02": None,
            "\ufeff": None,
            "\ufffe": None,
        }
    ),
}
_SPACING_DIACRITIC = re.compile(
    r"(?P<mark>[\u0060\u00a8\u00b4\u00b8\u02c6\u02c7\u02da\u02dc])(?P<base>[A-Za-z])"
)
_SPACING_TO_COMBINING = {
    "\u0060": "\u0300",
    "\u00a8": "\u0308",
    "\u00b4": "\u0301",
    "\u00b8": "\u0327",
    "\u02c6": "\u0302",
    "\u02c7": "\u030c",
    "\u02da": "\u030a",
    "\u02dc": "\u0303",
}


_GRAVE_VOWELS = frozenset("AaEeIiOoUu")
_ACUTE_VOWELS = frozenset("AaEeIiOoUuYy")
_ACUTE_CLITIC_LETTERS = frozenset("cjly")


def _combine_spacing_diacritic(match: re.Match[str]) -> str:
    mark = match.group("mark")
    base = match.group("base")
    text = match.string
    start = match.start()
    end = match.end()
    prev_ch = text[start - 1] if start > 0 else ""
    next_ch = text[end] if end < len(text) else ""
    if mark == "\u00b4":
        if base not in _ACUTE_VOWELS:
            return match.group(0)
        if prev_ch.isalpha():
            if base.isupper() and next_ch.islower():
                return match.group(0)
            prev_prev = text[start - 2] if start >= 2 else ""
            if not prev_prev.isalpha():
                prev_cf = prev_ch.casefold()
                if prev_cf in _ACUTE_CLITIC_LETTERS or (prev_cf == "d" and base.casefold() != "e"):
                    return match.group(0)
    elif mark == "\u0060":
        if base not in _GRAVE_VOWELS or prev_ch == "\u0060":
            return match.group(0)
        if not prev_ch.isalpha():
            if next_ch.isalpha() or next_ch in ("'", "\u2019", "\u0060"):
                return match.group(0)
            after_next = text[end + 1] if end + 1 < len(text) else ""
            if next_ch in (".", ",", ":", ";", "!", "?") and (
                after_next.isalpha() or after_next in ("'", "\u2019")
            ):
                return match.group(0)
    combining = _SPACING_TO_COMBINING[mark]
    composed = unicodedata.normalize("NFC", base + combining)
    return composed if len(composed) == 1 else match.group(0)


def normalize_page_text(text: str) -> str:
    """Normalize extracted PDF page text without corrupting punctuation or quote checks."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\x02" in cleaned or "\ufffe" in cleaned:
        cleaned = cleaned.replace("\x02", "\u00ad").replace("\ufffe", "\u00ad")
    if "\u00ad" in cleaned:
        cleaned = join_soft_hyphen_wraps(cleaned)
    cleaned = cleaned.translate(_LIGATURE_AND_CONTROL_TABLE)
    if any(mark in cleaned for mark in _SPACING_TO_COMBINING):
        cleaned = _SPACING_DIACRITIC.sub(_combine_spacing_diacritic, cleaned)
    return unicodedata.normalize("NFC", cleaned)


def stacked_text_object_lines(page: Any, textpage: Any) -> list[str] | None:
    """Recover line breaks when separate text objects overprint on the same baseline."""
    objs = list(
        itertools.islice(
            page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT], textpage=textpage),
            257,
        )
    )
    if len(objs) < 2 or len(objs) > 256:
        return None
    bounds = [obj.get_bounds() for obj in objs]
    stacked = False
    for prev, curr in zip(bounds, bounds[1:], strict=False):
        same_baseline = abs(curr[1] - prev[1]) < 3.0 and abs(curr[3] - prev[3]) < 3.0
        restarts_left = curr[0] < prev[2] - 1.0 and curr[0] <= prev[0] + 4.0
        if same_baseline and restarts_left:
            stacked = True
            break
    if not stacked:
        return None
    lines: list[str] = []
    for obj in objs:
        try:
            piece = obj.extract().strip()
        except pdfium.PdfiumError:
            continue
        if piece:
            lines.append(piece)
    return lines or None


def extract_page_text_pypdfium2(
    page: Any, textpage: Any, *, max_chars: int = MAX_DOC_TEXT_CHARS
) -> str:
    char_count = textpage.count_chars()
    if char_count <= 0:
        return ""
    if char_count > max_chars:
        return textpage.get_text_range(0, max_chars)
    raw = textpage.get_text_bounded()
    if not raw and char_count > 0:
        raw = textpage.get_text_range()
    if raw and "\n" not in raw and "\r" not in raw:
        stacked_lines = stacked_text_object_lines(page, textpage)
        if stacked_lines is not None:
            return "\n".join(stacked_lines)
    elif raw:
        two_col = extract_two_column_page_text(page, textpage, pdfium)
        if two_col is not None:
            return two_col
    return raw


def _resolve_page_limit(max_pages: int | None) -> int:
    if max_pages is None:
        return MAX_PDF_PAGES
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages <= 0:
        raise ValueError(f"max_pages must be a positive integer, got {max_pages!r}")
    return min(MAX_PDF_PAGES, max_pages)


def _extract_pages_pypdfium2(data: bytes, *, max_pages: int | None = None) -> list[str] | None:
    """Extract per-page text via pypdfium2, respecting page and character caps.

    Returns ``None`` when pypdfium2 cannot open ``data`` (e.g. minimal synthetic
    PDFs without an xref table), or ``[""]`` when a password-locked PDF cannot
    be decrypted so raw ciphertext is never passed to the fallback stream parser.
    """
    page_limit = _resolve_page_limit(max_pages)
    if not data or not pdf_magic(data):
        return None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            if "password" in str(exc).casefold():
                return [""]
            return None
        pages: list[str] = []
        total_chars = 0
        try:
            page_count = min(len(doc), page_limit)
            for index in range(page_count):
                if total_chars >= MAX_DOC_TEXT_CHARS:
                    pages.append("")
                    continue
                try:
                    page = doc[index]
                except pdfium.PdfiumError:
                    pages.append("")
                    continue
                remaining_chars = MAX_DOC_TEXT_CHARS - total_chars
                try:
                    textpage = page.get_textpage()
                    try:
                        raw = extract_page_text_pypdfium2(page, textpage, max_chars=remaining_chars)
                    finally:
                        textpage.close()
                except pdfium.PdfiumError:
                    raw = ""
                finally:
                    page.close()
                page_text = normalize_page_text(raw)
                if len(page_text) > remaining_chars:
                    page_text = page_text[:remaining_chars]
                total_chars += len(page_text)
                pages.append(page_text)
        except pdfium.PdfiumError:
            return None
        finally:
            doc.close()
        return pages


def _looks_like_text_fallback(data: bytes, fallback_pages: list[str]) -> bool:
    """True when fallback text came from unencrypted text streams, not binary noise."""
    if not any(page.strip() for page in fallback_pages):
        return False
    if has_pdf_encrypt_name(data):
        return False
    joined = "\n".join(fallback_pages)
    visible = [ch for ch in joined if not ch.isspace()]
    if not visible:
        return False
    printable = sum(1 for ch in visible if ch.isprintable())
    if printable / len(visible) < 0.9:
        return False
    return b"BT" in data and (b"Tj" in data or b"TJ" in data)


def _page_texts_fallback(data: bytes, *, max_pages: int | None = None) -> list[str]:
    page_limit = _resolve_page_limit(max_pages)
    found_objects = objects(data)
    budget = [MAX_DOC_STREAM_BYTES]
    content_text_cache: dict[int, str] = {}
    matched_pages: list[tuple[int, bytes]] = []
    for number, body in found_objects.items():
        if re.search(rb"/Type\s*/Page(?!s)\b", body):
            matched_pages.append((number, body))
    if matched_pages:
        matched_pages.sort(key=lambda pair: pair[0])
        matched_pages = matched_pages[:page_limit]
        pages: list[str] = []
        total_chars = 0
        for _number, body in matched_pages:
            if total_chars >= MAX_DOC_TEXT_CHARS:
                pages.append("")
                continue
            contents = re.findall(rb"/Contents\s+(\d+)\s+0\s+R", body)
            page_chunks: list[str] = []
            page_chars = 0
            for content_id in contents:
                cid = int(content_id)
                cached = content_text_cache.get(cid)
                if cached is None:
                    content = found_objects.get(cid)
                    if content is None:
                        continue
                    found_streams = streams(content, budget=budget)
                    blob = b"\n".join(found_streams) if found_streams else content
                    cached = paren_text(blob)
                    content_text_cache[cid] = cached
                if cached:
                    page_chunks.append(cached)
                    page_chars += len(cached)
                    if page_chars + total_chars >= MAX_DOC_TEXT_CHARS:
                        break
            if not page_chunks and not contents:
                found_streams = streams(body, budget=budget)
                blobs = found_streams or [body]
                for blob in blobs:
                    chunk = paren_text(blob)
                    if chunk:
                        page_chunks.append(chunk)
            page_text = normalize_page_text("\n".join(page_chunks))
            remaining_chars = MAX_DOC_TEXT_CHARS - total_chars
            if len(page_text) > remaining_chars:
                page_text = page_text[:remaining_chars]
            total_chars += len(page_text)
            pages.append(page_text)
        return pages
    found_streams = streams(data, budget=budget)
    blob = b"\n".join(found_streams) if found_streams else data
    return [normalize_page_text(paren_text(blob))[:MAX_DOC_TEXT_CHARS]]


def extract_pdf_pages(data: bytes, *, max_pages: int | None = None) -> list[str]:
    """Extract normalized per-page text from PDF bytes with bounded fallback."""
    page_limit = _resolve_page_limit(max_pages)
    if not data or not pdf_magic(data):
        return [""]
    pages = _extract_pages_pypdfium2(data, max_pages=page_limit)
    if pages is not None:
        if any(page.strip() for page in pages):
            return pages
        if has_pdf_encrypt_name(data):
            return [""]
        fallback = _page_texts_fallback(data, max_pages=page_limit)
        if _looks_like_text_fallback(data, fallback):
            return fallback
        return pages or [""]
    if has_pdf_encrypt_name(data):
        return [""]
    fallback = _page_texts_fallback(data, max_pages=page_limit)
    if _looks_like_text_fallback(data, fallback):
        return fallback
    return [""] * max(1, len(fallback))
