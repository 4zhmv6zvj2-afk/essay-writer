"""PDF visual object inspection, in-memory PNG rendering, and visual attachment extraction."""

from __future__ import annotations

import itertools
import struct
import zlib
from collections.abc import Sequence
from pathlib import Path

import pypdfium2 as pdfium

from essay_writer.citations.pdf_cache import load_pdf_pages
from essay_writer.citations.pdf_extract import MAX_PDF_PAGES, PDFIUM_LOCK
from essay_writer.citations.pdf_folio_extract import strip_repeated_edge_headers_per_page
from essay_writer.citations.pdf_folio_verify import printed_numbers_by_page
from essay_writer.citations.pdf_grounding_helpers import has_pdf_encrypt_name
from essay_writer.citations.pdf_metadata import article_number_in
from essay_writer.citations.pdf_slice import (
    read_confined_pdf_bytes,
    slice_pdf_page_bytes,
    strip_verified_pdf_stream_bodies,
)
from essay_writer.workspace.known_paths import research_file

MAX_PAGE_IMAGE_SIDE = 5000
MAX_PAGE_IMAGE_PIXELS = 20_000_000
MULTIMODAL_RENDER_DPIS: tuple[int, ...] = (140, 110)
MAX_VISUAL_PAGE_OBJECTS = 4096
MAX_VISUAL_TRAVERSAL_OBJECTS = 16_384
MAX_VISUAL_FORM_DEPTH = 4


def _inspect_pdf_pages_visual_objects(
    data: bytes,
    page_indices: Sequence[int],
) -> dict[int, tuple[float, bool]]:
    """Inspect pypdfium2 page objects for ``page_indices`` -> ``(max_image_area_ratio, has_visual_object)``."""
    results: dict[int, tuple[float, bool]] = {}
    if not page_indices:
        return results
    visual_filter_set = frozenset(
        {
            pdfium.raw.FPDF_PAGEOBJ_IMAGE,
            pdfium.raw.FPDF_PAGEOBJ_PATH,
            pdfium.raw.FPDF_PAGEOBJ_SHADING,
        }
    )
    doc = None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
            page_count = min(len(doc), MAX_PDF_PAGES)
            for page_idx in sorted(set(page_indices)):
                if page_idx < 0 or page_idx >= page_count:
                    continue
                pdf_page = doc[page_idx]
                try:
                    pt_w, pt_h = pdf_page.get_size()
                    page_area = float(pt_w) * float(pt_h)
                    if page_area <= 0.0:
                        results[page_idx] = (0.0, False)
                        continue
                    max_img_ratio = 0.0
                    has_visual = False
                    thin_path_count = 0
                    min_l = float("inf")
                    min_b = float("inf")
                    max_r = float("-inf")
                    max_t = float("-inf")
                    visited = 0
                    inspected = 0
                    for obj in itertools.islice(
                        pdf_page.get_objects(filter=None, max_depth=MAX_VISUAL_FORM_DEPTH),
                        MAX_VISUAL_TRAVERSAL_OBJECTS + 1,
                    ):
                        visited += 1
                        if visited > MAX_VISUAL_TRAVERSAL_OBJECTS:
                            break
                        if obj.type not in visual_filter_set:
                            continue
                        inspected += 1
                        if inspected > MAX_VISUAL_PAGE_OBJECTS:
                            has_visual = True
                            break
                        try:
                            left, bottom, right, top = obj.get_bounds()
                        except pdfium.PdfiumError:
                            continue
                        obj_w = max(0.0, float(right) - float(left))
                        obj_h = max(0.0, float(top) - float(bottom))
                        obj_area = obj_w * obj_h
                        if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
                            if obj_area > 0.0:
                                ratio = min(1.0, max(0.0, obj_area / page_area))
                                if ratio > max_img_ratio:
                                    max_img_ratio = ratio
                                has_visual = True
                        else:
                            if obj_w >= 18.0 and obj_h >= 18.0:
                                has_visual = True
                            elif obj_w >= 12.0 or obj_h >= 12.0:
                                thin_path_count += 1
                                if float(left) < min_l:
                                    min_l = float(left)
                                if float(bottom) < min_b:
                                    min_b = float(bottom)
                                if float(right) > max_r:
                                    max_r = float(right)
                                if float(top) > max_t:
                                    max_t = float(top)
                                if (
                                    thin_path_count >= 4
                                    and (max_r - min_l) >= 36.0
                                    and (max_t - min_b) >= 18.0
                                ):
                                    has_visual = True
                    results[page_idx] = (min(1.0, max(0.0, max_img_ratio)), has_visual)
                finally:
                    pdf_page.close()
        except Exception:
            return results
        finally:
            if doc is not None:
                doc.close()
    return results


def extract_printed_page_visual_metrics(
    path: Path,
    *,
    essay_id: str | None = None,
) -> dict[str, tuple[int, int, float, bool]]:
    """Return ``printed_page_token -> (pdf_page_index, body_char_count, max_image_area_ratio, has_visual_object)``."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
        return {}
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return {}
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
            return {}
    try:
        loaded = load_pdf_pages(
            target,
            essay_id,
            write_cache=False,
            record_gaps=False,
        )
    except OSError:
        return {}
    page_texts = loaded.page_texts
    if not page_texts:
        return {}
    joined_text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(joined_text)
    by_page = printed_numbers_by_page(page_texts, number)
    printed = tuple(tok for toks in by_page for tok in toks)
    cleaned_pages = strip_repeated_edge_headers_per_page(page_texts, printed_pages=printed)

    mapped_indices = [
        page_idx for page_idx, tokens in enumerate(by_page) if any(t.strip() for t in tokens)
    ]
    pdf_data = read_confined_pdf_bytes(target, essay_id=essay_id)
    visual_by_idx = (
        _inspect_pdf_pages_visual_objects(pdf_data, mapped_indices)
        if pdf_data is not None
        and not has_pdf_encrypt_name(strip_verified_pdf_stream_bodies(pdf_data))
        else {}
    )

    metrics_map: dict[str, tuple[int, int, float, bool]] = {}
    for page_idx, tokens in enumerate(by_page):
        body_chars = len(cleaned_pages[page_idx].strip())
        max_img_ratio, has_visual = visual_by_idx.get(page_idx, (0.0, False))
        for token in tokens:
            key = token.strip()
            if key and key not in metrics_map:
                metrics_map[key] = (page_idx, body_chars, max_img_ratio, has_visual)
    return metrics_map


def _sub_filter_scanlines(rows: Sequence[bytes], row_bytes: int, bpp: int) -> bytearray:
    """Apply PNG Sub filter (filter byte 1) per scanline using stdlib-only bytewise subtraction."""
    scanlines = bytearray()
    n_sub = row_bytes - bpp
    if n_sub <= 0:
        for row in rows:
            scanlines.append(1)
            scanlines.extend(row[:row_bytes])
        return scanlines

    hi_mask = int.from_bytes(b"\x80" * n_sub, "big")
    lo_mask = int.from_bytes(b"\x7f" * n_sub, "big")
    for row in rows:
        scanlines.append(1)
        scanlines.extend(row[:bpp])
        a_int = int.from_bytes(row[bpp:row_bytes], "big")
        b_int = int.from_bytes(row[:n_sub], "big")
        diff = ((a_int & lo_mask) | hi_mask) - (b_int & lo_mask)
        scanlines.extend((diff ^ ((a_int ^ b_int ^ hi_mask) & hi_mask)).to_bytes(n_sub, "big"))
    return scanlines


def _encode_png_bitmap(width: int, height: int, raw: bytes, stride: int, mode: str) -> bytes:
    """Encode a rendered PDF bitmap to metadata-stripped PNG bytes using Sub filter and Python stdlib only."""
    if mode == "RGB":
        color_type = 2
        bpp = 3
        row_bytes = width * 3
        rows = [raw[row * stride : row * stride + row_bytes] for row in range(height)]
    elif mode == "RGBA":
        color_type = 6
        bpp = 4
        row_bytes = width * 4
        rows = [raw[row * stride : row * stride + row_bytes] for row in range(height)]
    elif mode == "RGBX":
        color_type = 2
        bpp = 3
        row_bytes = width * 3
        rows = []
        src_len = width * 4
        for row in range(height):
            offset = row * stride
            line = raw[offset : offset + src_len]
            rgb = bytearray(row_bytes)
            rgb[0::3] = line[0::4]
            rgb[1::3] = line[1::4]
            rgb[2::3] = line[2::4]
            rows.append(bytes(rgb))
    elif mode == "L":
        color_type = 0
        bpp = 1
        row_bytes = width
        rows = [raw[row * stride : row * stride + row_bytes] for row in range(height)]
    else:
        raise ValueError(f"Unsupported rendered bitmap mode: {mode}")

    scanlines = _sub_filter_scanlines(rows, row_bytes, bpp)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(scanlines), level=6)
    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def render_pdf_page_png_bytes(
    path: Path,
    page_index: int,
    *,
    essay_id: str | None = None,
    max_png_bytes: int = 1_200_000,
) -> bytes | None:
    """Render one PDF page strictly in memory to metadata-stripped RGB Sub-filtered PNG bytes (>= 110 DPI)."""
    if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
        return None
    if isinstance(max_png_bytes, bool) or not isinstance(max_png_bytes, int) or max_png_bytes <= 0:
        return None
    data = read_confined_pdf_bytes(path, essay_id=essay_id)
    if data is None or has_pdf_encrypt_name(strip_verified_pdf_stream_bodies(data)):
        return None

    doc = None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
            page_count = min(len(doc), MAX_PDF_PAGES)
            if page_index >= page_count:
                return None
            pdf_page = doc[page_index]
            try:
                pt_w, pt_h = pdf_page.get_size()
                if pt_w <= 0 or pt_h <= 0:
                    return None
                for dpi in MULTIMODAL_RENDER_DPIS:
                    scale = dpi / 72.0
                    est_w = pt_w * scale
                    est_h = pt_h * scale
                    if est_w > MAX_PAGE_IMAGE_SIDE or est_h > MAX_PAGE_IMAGE_SIDE:
                        scale *= min(MAX_PAGE_IMAGE_SIDE / est_w, MAX_PAGE_IMAGE_SIDE / est_h)
                        est_w = pt_w * scale
                        est_h = pt_h * scale
                    if est_w * est_h > MAX_PAGE_IMAGE_PIXELS:
                        scale *= (MAX_PAGE_IMAGE_PIXELS / (est_w * est_h)) ** 0.5
                    bitmap = pdf_page.render(
                        scale=scale,
                        rev_byteorder=True,
                        grayscale=False,
                        draw_annots=False,
                        may_draw_forms=False,
                    )
                    try:
                        width = int(bitmap.width)
                        height = int(bitmap.height)
                        stride = int(bitmap.stride)
                        mode = str(bitmap.mode)
                        raw = bytes(bitmap.buffer)
                    finally:
                        bitmap.close()
                    if width <= 0 or height <= 0:
                        return None
                    png_bytes = _encode_png_bitmap(width, height, raw, stride, mode)
                    if len(png_bytes) <= max_png_bytes:
                        return png_bytes
            finally:
                pdf_page.close()
        except Exception:
            return None
        finally:
            if doc is not None:
                doc.close()
    return None


def extract_pdf_page_visual_attachment(
    path: Path,
    page_index: int,
    *,
    essay_id: str | None = None,
    max_bytes: int = 1_200_000,
) -> tuple[str, bytes] | None:
    """Return ``("application/pdf", slice_bytes)`` or fallback ``("image/png", png_bytes)`` in memory.

    Prefers a metadata-stripped, annotation-free single-page PDF slice and falls back cleanly
    to an in-memory ``>= 110`` DPI RGB Sub-filtered PNG when annotations/forms are present or
    slicing exceeds ``max_bytes``.
    """
    sliced = slice_pdf_page_bytes(
        path,
        page_index,
        essay_id=essay_id,
        max_pdf_bytes=max_bytes,
    )
    if sliced is not None:
        return ("application/pdf", sliced)
    png_bytes = render_pdf_page_png_bytes(
        path,
        page_index,
        essay_id=essay_id,
        max_png_bytes=max_bytes,
    )
    if png_bytes is not None:
        return ("image/png", png_bytes)
    return None
