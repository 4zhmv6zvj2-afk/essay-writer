"""List and read one essay's uploads and brief, or render one PDF page photo. No cross-essay reads."""

from __future__ import annotations

import hashlib
import json
import re
import struct
import threading
import zlib
from pathlib import Path
from typing import Any

from essay_writer.citations.cite_open import read_gathered_text
from essay_writer.citations.pdf_cache import cached_pdf_text_path
from essay_writer.citations.pdf_extract import PDFIUM_LOCK
from essay_writer.citations.pdf_gaps import MAX_PAGE_IMAGE_PDF_BYTES
from essay_writer.citations.pdf_io import read_regular_pdf
from essay_writer.citations.textutil import decode_stored_text
from essay_writer.research.databases import database_view
from essay_writer.research.saved_sources import writer_sources_lines
from essay_writer.workspace.confirm import guard_write_door, refuse
from essay_writer.workspace.durable import replace_bytes, replace_text
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    BRIEF_NAMES,
    confine,
    essay_dir,
    is_link,
    kb1_module_dir,
    module_code,
    path_has_symlink_from,
    relative,
    sequence_number,
    target_error,
    uploads_dir,
    work_dir,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES as _EXCLUDED_FILES
from essay_writer.workspace.upload_io import read_upload_source_bytes_bounded

READ_CHAR_CAP = 200_000

_SEQUENCE_TOP_ALLOWLIST = frozenset({"sources.json", "first-draft.md", "draft.json"})
_SEQUENCE_JSON_ALLOWLIST = frozenset({"sources.json", "draft.json"})
_SEQUENCE_READ_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_PAGE_IMAGE_DPI = 150
MIN_PAGE_IMAGE_DPI = 72
MAX_PAGE_IMAGE_DPI = 300
MAX_PAGE_IMAGE_SIDE = 5000
MAX_PAGE_IMAGE_PIXELS = 20_000_000
_MAX_PAGE_IMAGE_PAGE = 100_000
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")
_PAGE_IMAGE_IO_LOCK = threading.Lock()


def _files(folder) -> list[dict[str, Any]]:
    if not folder.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(folder.rglob("*")):
        if is_link(path) or not path.is_file():
            continue
        if path.name.casefold() in _EXCLUDED_FILES:
            continue
        if any(part.startswith(".") for part in path.relative_to(folder).parts):
            continue
        found.append(
            {
                "name": path.relative_to(folder).as_posix(),
                "locator": relative(path),
                "bytes": path.stat().st_size,
                "sha256": file_sha256(path),
            }
        )
    return found


def material_locators(essay_id: str) -> list[str]:
    locators = [item["locator"] for item in _files(uploads_dir(essay_id))]
    folder = essay_dir(essay_id)
    if folder.is_dir():
        for name in sorted(BRIEF_NAMES):
            path = folder / name
            if path.is_file():
                locators.append(relative(path))
    return locators


def _resolve_page_image_locator(
    essay_id: str,
    locator: object,
) -> tuple[Path | None, str, dict[str, object] | None]:
    """Confine a page_image locator strictly inside this essay's upload/source roots."""
    if not isinstance(locator, str) or not locator.strip():
        return (
            None,
            "",
            refuse(
                "files",
                "Send the PDF locator to render a page photo.",
                next="Name a PDF file from this essay.",
            ),
        )
    raw = locator.strip().replace("\\", "/")
    if "\x00" in raw:
        return (
            None,
            "",
            refuse(
                "files",
                "That PDF locator is not a valid file path.",
                next="Name a PDF file from this essay.",
            ),
        )
    if raw.startswith("/") or raw.startswith("~") or _WINDOWS_DRIVE.match(raw):
        return (
            None,
            "",
            refuse(
                "cross-essay",
                "Absolute paths are not allowed. Use a PDF locator inside this essay.",
                next="Name a PDF file from this essay.",
            ),
        )
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return (
            None,
            "",
            refuse(
                "cross-essay",
                "That file path leaves this essay folder.",
                next="Name a PDF file from this essay.",
            ),
        )
    if any(part.startswith(".") for part in parts):
        return (
            None,
            "",
            refuse(
                "files",
                "Hidden file paths are not allowed.",
                next="Name a PDF file from this essay.",
            ),
        )

    lowered = raw.casefold()
    if "samples-study" in lowered or lowered.startswith("docs/"):
        return (
            None,
            "",
            refuse(
                "files",
                "That file is not in this essay.",
                next="Name a PDF file from this essay.",
            ),
        )

    mod = module_code(essay_id)
    base: Path
    rel_inside: str
    if parts[0] == "uploads":
        if len(parts) < 3:
            return (
                None,
                "",
                refuse(
                    "files",
                    "That PDF is not in this essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
        if parts[1] != mod:
            return (
                None,
                "",
                refuse(
                    "cross-essay",
                    "That file belongs to a different essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
        base = uploads_dir(essay_id)
        rel_inside = "/".join(parts[2:])
    elif parts[0] == "kb1":
        if len(parts) < 3:
            return (
                None,
                "",
                refuse(
                    "files",
                    "That PDF is not in this essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
        if parts[1] != mod:
            return (
                None,
                "",
                refuse(
                    "cross-essay",
                    "That file belongs to a different essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
        base = kb1_module_dir(essay_id)
        rel_inside = "/".join(parts[2:])
    elif parts[0] == "Essay-writer":
        if len(parts) < 4:
            return (
                None,
                "",
                refuse(
                    "files",
                    "That PDF is not in this essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
        if parts[1] != mod:
            return (
                None,
                "",
                refuse(
                    "cross-essay",
                    "That file belongs to a different essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
        if parts[2] == "kb1":
            base = essay_dir(essay_id) / "kb1"
            rel_inside = "/".join(parts[3:])
        elif (
            parts[2] == "versions"
            and len(parts) >= 5
            and sequence_number(essay_id) is not None
            and parts[3] == str(sequence_number(essay_id))
        ):
            base = work_dir(essay_id)
            rel_inside = "/".join(parts[4:])
        else:
            return (
                None,
                "",
                refuse(
                    "cross-essay",
                    "That file is not in this essay.",
                    next="Name a PDF file from this essay.",
                ),
            )
    else:
        base = uploads_dir(essay_id)
        rel_inside = "/".join(parts)

    raw_candidate = base.joinpath(*rel_inside.split("/"))
    if path_has_symlink_from(raw_candidate, base):
        return (
            None,
            "",
            refuse(
                "files",
                "That file is not in this essay.",
                next="Name a PDF file from this essay.",
            ),
        )
    try:
        target = confine(base, rel_inside)
    except ValueError as exc:
        return (
            None,
            "",
            refuse(
                "cross-essay" if "escape" in str(exc) else "files",
                str(exc),
                next="Choose a file inside this essay's folder, then try again.",
            ),
        )
    if is_link(target) or target.name.casefold() in _EXCLUDED_FILES:
        return (
            None,
            "",
            refuse(
                "files",
                "That file is not in this essay.",
                next="Name a PDF file from this essay.",
            ),
        )
    if not target.is_file():
        return (
            None,
            "",
            refuse(
                "files",
                "That PDF is not in this essay.",
                next="Name a PDF file that is listed for this essay.",
            ),
        )
    if research_file(essay_id, str(target)) is None:
        return (
            None,
            "",
            refuse(
                "invented",
                "Do not invent a student folder path.",
                next="Name a PDF file that is listed for this essay.",
            ),
        )
    if target.suffix.lower() != ".pdf":
        return (
            None,
            "",
            refuse(
                "files",
                "Only PDF files can be turned into a page photo.",
                next="Choose a PDF file from this essay.",
            ),
        )
    stem_source = Path(rel_inside).with_suffix("").as_posix()
    safe_stem = _SAFE_STEM_RE.sub("-", stem_source).strip(".-") or "document"
    return target, safe_stem, None


def _encode_png(width: int, height: int, raw: bytes, stride: int, mode: str) -> bytes:
    """Encode a rendered PDF bitmap to PNG using only Python stdlib."""
    if mode == "RGB":
        color_type = 2
        row_bytes = width * 3
        scanlines = bytearray()
        for row in range(height):
            offset = row * stride
            scanlines.append(0)
            scanlines.extend(raw[offset : offset + row_bytes])
    elif mode == "RGBA":
        color_type = 6
        row_bytes = width * 4
        scanlines = bytearray()
        for row in range(height):
            offset = row * stride
            scanlines.append(0)
            scanlines.extend(raw[offset : offset + row_bytes])
    elif mode == "RGBX":
        color_type = 2
        scanlines = bytearray()
        for row in range(height):
            offset = row * stride
            scanlines.append(0)
            line = raw[offset : offset + width * 4]
            for col in range(0, width * 4, 4):
                scanlines.extend(line[col : col + 3])
    elif mode == "L":
        color_type = 0
        scanlines = bytearray()
        for row in range(height):
            offset = row * stride
            scanlines.append(0)
            scanlines.extend(raw[offset : offset + width])
    else:
        raise ValueError(f"Unsupported rendered bitmap mode: {mode}")

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(scanlines), level=6)
    return (
        b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


def _render_pdf_page_image(
    essay_id: str,
    locator: object,
    page: object,
    dpi: object,
) -> dict[str, object]:
    """Render one requested PDF page to a cached PNG under work_dir(essay_id)/page-images/."""
    if (
        page is None
        or isinstance(page, bool)
        or not isinstance(page, int)
        or page < 1
        or page > _MAX_PAGE_IMAGE_PAGE
    ):
        return refuse(
            "files",
            "Send a page number starting at 1.",
            next="Choose a whole-number page from 1 up to the end of the PDF.",
        )

    target, safe_stem, loc_error = _resolve_page_image_locator(essay_id, locator)
    if loc_error is not None or target is None:
        return loc_error or refuse(
            "files",
            "That PDF is not in this essay.",
            next="Name a PDF file from this essay.",
        )

    if dpi is None:
        resolved_dpi = DEFAULT_PAGE_IMAGE_DPI
    elif isinstance(dpi, bool) or not isinstance(dpi, int):
        return refuse(
            "files",
            f"dpi must be a whole number between {MIN_PAGE_IMAGE_DPI} and {MAX_PAGE_IMAGE_DPI}.",
            next=f"Choose a whole-number dpi between {MIN_PAGE_IMAGE_DPI} and {MAX_PAGE_IMAGE_DPI}, or omit dpi to use {DEFAULT_PAGE_IMAGE_DPI}.",
        )
    elif dpi < MIN_PAGE_IMAGE_DPI or dpi > MAX_PAGE_IMAGE_DPI:
        return refuse(
            "files",
            f"dpi must be between {MIN_PAGE_IMAGE_DPI} and {MAX_PAGE_IMAGE_DPI}.",
            next=f"Choose a dpi between {MIN_PAGE_IMAGE_DPI} and {MAX_PAGE_IMAGE_DPI}, or omit dpi to use {DEFAULT_PAGE_IMAGE_DPI}.",
        )
    else:
        resolved_dpi = dpi

    out_dir = work_dir(essay_id) / "page-images"
    if path_has_symlink_from(out_dir, work_dir(essay_id)):
        return refuse(
            "files",
            "That page-image folder cannot be a symlink.",
            next="Remove the symlinked page-images folder, then try again.",
        )
    blocked = guard_write_door(out_dir)
    if blocked:
        return blocked

    try:
        pdf_read = read_regular_pdf(
            target,
            max_bytes=MAX_PAGE_IMAGE_PDF_BYTES,
            require_nonempty=True,
            require_pdf_magic=True,
            return_bytes=True,
        )
    except OSError as exc:
        reason = getattr(exc, "reason", None)
        msg = (
            "That PDF is too large to render as a page photo."
            if reason == "too-large"
            else "I could not open that PDF to render a page photo."
            if reason in {"empty", "invalid-magic"}
            else "I could not read that PDF file."
        )
        return refuse("files", msg, next="Try another PDF file from this essay.")
    st = pdf_read.stat_result
    data = pdf_read.data or b""

    source_locator = relative(target)
    png_path = out_dir / f"{safe_stem}-p{page}.png"
    meta_path = out_dir / f".{safe_stem}-p{page}.meta.json"

    with _PAGE_IMAGE_IO_LOCK:
        if (
            png_path.is_file()
            and not is_link(png_path)
            and meta_path.is_file()
            and not is_link(meta_path)
        ):
            try:
                stored = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                stored = None
            if (
                isinstance(stored, dict)
                and stored.get("source") == source_locator
                and stored.get("mtime_ns") == st.st_mtime_ns
                and stored.get("size") == st.st_size
                and stored.get("page") == page
                and stored.get("dpi") == resolved_dpi
                and isinstance(stored.get("page_count"), int)
                and isinstance(stored.get("width"), int)
                and isinstance(stored.get("height"), int)
                and 1 <= page <= stored["page_count"]
            ):
                return {
                    "ok": True,
                    "essay_id": essay_id,
                    "read_only": True,
                    "locator": source_locator,
                    "page": page,
                    "page_count": stored["page_count"],
                    "dpi": resolved_dpi,
                    "width": stored["width"],
                    "height": stored["height"],
                    "image_path": relative(png_path),
                    "cached": True,
                }

    import pypdfium2 as pdfium

    doc = None
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
            page_count = len(doc)
            if page_count < 1:
                return refuse(
                    "files",
                    "That PDF has no pages to render.",
                    next="Choose another PDF file from this essay.",
                )
            if page < 1 or page > page_count:
                plural = "page" if page_count == 1 else "pages"
                return refuse(
                    "files",
                    f"Page {page} is out of range. This PDF has {page_count} {plural}.",
                    page_count=page_count,
                    next=f"Choose a page from 1 to {page_count}.",
                )
            pdf_page = doc[page - 1]
            try:
                pt_w, pt_h = pdf_page.get_size()
                if pt_w <= 0 or pt_h <= 0:
                    return refuse(
                        "files",
                        "That PDF page could not be rendered.",
                        next="Choose another page or PDF file from this essay.",
                    )
                scale = resolved_dpi / 72.0
                est_w = pt_w * scale
                est_h = pt_h * scale
                if est_w > MAX_PAGE_IMAGE_SIDE or est_h > MAX_PAGE_IMAGE_SIDE:
                    scale *= min(MAX_PAGE_IMAGE_SIDE / est_w, MAX_PAGE_IMAGE_SIDE / est_h)
                    est_w = pt_w * scale
                    est_h = pt_h * scale
                if est_w * est_h > MAX_PAGE_IMAGE_PIXELS:
                    scale *= (MAX_PAGE_IMAGE_PIXELS / (est_w * est_h)) ** 0.5
                bitmap = pdf_page.render(scale=scale, rev_byteorder=True)
                try:
                    width = int(bitmap.width)
                    height = int(bitmap.height)
                    stride = int(bitmap.stride)
                    mode = str(bitmap.mode)
                    raw = bytes(bitmap.buffer)
                finally:
                    bitmap.close()
            finally:
                pdf_page.close()
        except Exception:
            return refuse(
                "files",
                "I could not open that PDF to render a page photo.",
                next="Try another PDF file from this essay.",
            )
        finally:
            if doc is not None:
                doc.close()

    try:
        png_bytes = _encode_png(width, height, raw, stride, mode)
    except ValueError:
        return refuse(
            "files",
            "I could not encode that PDF page as a PNG photo.",
            next="Try another page or PDF file from this essay.",
        )

    meta = {
        "source": source_locator,
        "mtime_ns": st.st_mtime_ns,
        "size": st.st_size,
        "page": page,
        "dpi": resolved_dpi,
        "page_count": page_count,
        "width": width,
        "height": height,
    }
    with _PAGE_IMAGE_IO_LOCK:
        if is_link(out_dir) or is_link(png_path) or is_link(meta_path):
            return refuse(
                "files",
                "That page-image path cannot be a symlink.",
                next="Remove the symlinked page-image file or folder, then try again.",
            )
        out_dir.mkdir(parents=True, exist_ok=True)
        replace_bytes(png_path, png_bytes)
        replace_text(meta_path, json.dumps(meta, sort_keys=True) + "\n", mkdir=True)
    return {
        "ok": True,
        "essay_id": essay_id,
        "read_only": True,
        "locator": source_locator,
        "page": page,
        "page_count": page_count,
        "dpi": resolved_dpi,
        "width": width,
        "height": height,
        "image_path": relative(png_path),
        "cached": False,
    }


def _is_allowed_sequence_rel(rel_parts: tuple[str, ...], essay_id: str) -> bool:
    """True only for bounded, non-sensitive sequence review artifacts inside work_dir."""
    if not rel_parts or any(part.startswith(".") for part in rel_parts):
        return False
    if len(rel_parts) == 1:
        return rel_parts[0].casefold() in _SEQUENCE_TOP_ALLOWLIST
    if len(rel_parts) == 2:
        folder, filename = rel_parts
        lower_folder = folder.casefold()
        lower_file = filename.casefold()
        if lower_folder == "tracking":
            return lower_file.endswith(".md")
        if lower_folder == "extracted-text":
            return lower_file.endswith(".txt")
        if lower_folder == "output":
            return filename == f"{essay_id}.docx"
        return False
    if len(rel_parts) == 3:
        return (
            rel_parts[0].casefold() == "output"
            and rel_parts[1].casefold() == "reviews"
            and rel_parts[2].casefold().endswith(".md")
        )
    return False


def _sequence_files(essay_id: str) -> list[dict[str, Any]]:
    """List allowlisted review artifacts under this numbered sequence's work_dir."""
    base = work_dir(essay_id)
    if not base.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for path in sorted(base.rglob("*")):
        if is_link(path) or not path.is_file():
            continue
        rel = path.relative_to(base)
        if not _is_allowed_sequence_rel(rel.parts, essay_id):
            continue
        if path_has_symlink_from(path, base):
            continue
        found.append(
            {
                "name": rel.as_posix(),
                "locator": relative(path),
                "bytes": path.stat().st_size,
                "sha256": file_sha256(path),
            }
        )
    return found


def _strip_read_prefix(
    essay_id: str,
    raw_name: str,
    *,
    kind: str,
) -> tuple[str | None, dict[str, object] | None]:
    """Normalize a list-returned locator prefix to a relative path after strict essay/sequence checks."""
    raw = raw_name.strip().replace("\\", "/")
    if not raw or "\x00" in raw:
        return None, refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    if raw.startswith("/") or raw.startswith("~") or _WINDOWS_DRIVE.match(raw):
        return None, refuse(
            "cross-essay",
            "path escapes this essay",
            next="Choose a file inside this essay's folder, then try again.",
        )
    raw_parts = raw.split("/")
    if any(part == ".." for part in raw_parts):
        return None, refuse(
            "cross-essay",
            "path escapes this essay",
            next="Choose a file inside this essay's folder, then try again.",
        )
    parts = [part for part in raw_parts if part not in ("", ".")]
    if not parts:
        return None, refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    mod = module_code(essay_id)
    if kind == "sequence" and parts[0] == "Essay-writer":
        seq_num = sequence_number(essay_id)
        if (
            seq_num is not None
            and len(parts) >= 5
            and parts[1] == mod
            and parts[2] == "versions"
            and parts[3] == str(seq_num)
        ):
            return "/".join(parts[4:]), None
        return None, refuse(
            "cross-essay",
            "That file belongs to a different essay.",
            next="Choose a file inside this essay's folder, then try again.",
        )
    if kind == "upload" and parts[0] == "uploads":
        if len(parts) < 3:
            return None, refuse(
                "files", "that file is not in this essay", next="Name a file that is in this essay."
            )
        if parts[1] != mod:
            return None, refuse(
                "cross-essay",
                "That file belongs to a different essay.",
                next="Choose a file inside this essay's folder, then try again.",
            )
        return "/".join(parts[2:]), None
    if kind == "brief" and parts[0] == "Essay-writer":
        if len(parts) < 3:
            return None, refuse(
                "files", "that file is not in this essay", next="Name a file that is in this essay."
            )
        if parts[1] != mod:
            return None, refuse(
                "cross-essay",
                "That file belongs to a different essay.",
                next="Choose a file inside this essay's folder, then try again.",
            )
        return "/".join(parts[2:]), None
    return raw, None


def _build_read_response(
    essay_id: str,
    path: Path,
    text: str | None,
    *,
    raw_bytes: bytes | None = None,
    reason: str | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "ok": True,
        "essay_id": essay_id,
        "read_only": True,
        "untrusted": True,
        "locator": relative(path),
        "sha256": hashlib.sha256(raw_bytes).hexdigest()
        if raw_bytes is not None
        else file_sha256(path),
        "bytes": len(raw_bytes) if raw_bytes is not None else path.stat().st_size,
    }
    if reason is not None or text is None:
        return {**body, "text": None, "reason": reason}
    truncated = len(text) > READ_CHAR_CAP
    return {**body, "text": text[:READ_CHAR_CAP] if truncated else text, "truncated": truncated}


def _read_sequence_artifact(essay_id: str, name: str) -> dict[str, object]:
    """Read one allowlisted review artifact inside work_dir(essay_id)."""
    if sequence_number(essay_id) is None:
        return refuse(
            "files",
            "sequence read needs a numbered sequence id, such as MOD1011AA-1",
            next="Send a numbered essay ID such as MOD1011AA-1, then try again.",
        )
    rel_name, prefix_error = _strip_read_prefix(essay_id, name, kind="sequence")
    if prefix_error is not None or rel_name is None:
        return prefix_error or refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    base = work_dir(essay_id)
    raw_candidate = base / rel_name
    try:
        path = confine(base, rel_name)
    except ValueError as exc:
        return refuse(
            "cross-essay" if "escape" in str(exc) else "files",
            str(exc),
            next="Choose a file inside this essay's folder, then try again.",
        )
    if path_has_symlink_from(raw_candidate, base) or is_link(path):
        return refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    try:
        rel_parts = path.relative_to(base.resolve()).parts
    except ValueError:
        return refuse(
            "cross-essay",
            "path escapes this essay",
            next="Choose a file inside this essay's folder, then try again.",
        )
    if not _is_allowed_sequence_rel(rel_parts, essay_id) or not path.is_file():
        return refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    if research_file(essay_id, str(path)) is None:
        return refuse(
            "invented",
            "Do not invent a student folder path.",
            next="Name a folder you chose. I will not invent one.",
        )
    raw_bytes: bytes | None = None
    reason: str | None = None
    text: str | None = None
    try:
        if path.name.casefold() in _SEQUENCE_JSON_ALLOWLIST:
            raw_bytes, _is_private = read_upload_source_bytes_bounded(
                path, max_bytes=_SEQUENCE_READ_MAX_BYTES
            )
            text = decode_stored_text(raw_bytes)
        else:
            text = read_gathered_text(path, essay_id)
    except OSError:
        return refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    except (UnicodeDecodeError, ValueError) as exc:
        reason = str(exc)
    return _build_read_response(essay_id, path, text, raw_bytes=raw_bytes, reason=reason)


def essay_originals(
    essay_id: str,
    action: str = "list",
    name: str | None = None,
    kind: str = "upload",
    locator: str | None = None,
    page: int | None = None,
    dpi: int | None = None,
) -> dict[str, object]:
    error = target_error(essay_id)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Choose an existing essay ID, then ask to list or read its files again.",
        )
    if action not in {"list", "read", "page_image"}:
        return refuse(
            "files",
            "action must be list, read, or page_image",
            next="Send action as list, read, or page_image.",
        )
    if action == "page_image":
        return _render_pdf_page_image(essay_id, locator, page, dpi)
    if kind not in {"upload", "brief", "sequence"}:
        return refuse(
            "files",
            "kind must be upload, brief, or sequence",
            next="Ask for uploaded files, the assignment brief, or sequence files, then try again.",
        )
    if action == "list":
        if kind == "sequence":
            if sequence_number(essay_id) is None:
                return refuse(
                    "files",
                    "sequence read needs a numbered sequence id, such as MOD1011AA-1",
                    next="Send a numbered essay ID such as MOD1011AA-1, then try again.",
                )
            return {
                "ok": True,
                "essay_id": essay_id,
                "read_only": True,
                "sequence_files": _sequence_files(essay_id),
            }

        upload_folder = uploads_dir(essay_id)
        uploads = _files(upload_folder)
        if sequence_number(essay_id) is not None:
            for item in uploads:
                rel_name = item.get("name")
                if isinstance(rel_name, str) and rel_name.lower().endswith(".pdf"):
                    cached = cached_pdf_text_path(essay_id, upload_folder / rel_name)
                    if cached is not None:
                        item["extracted_text"] = relative(cached)

        body: dict[str, object] = {
            "ok": True,
            "essay_id": essay_id,
            "read_only": True,
            "uploads": uploads,
            "brief": [
                item for item in _files(essay_dir(essay_id)) if item["name"].lower() in BRIEF_NAMES
            ],
            "databases": database_view(essay_id),
        }
        try:
            saved_sources = writer_sources_lines(essay_id)
        except ValueError:
            saved_sources = []
        if saved_sources:
            body["saved_sources"] = saved_sources
        return body
    requested = (
        name
        if isinstance(name, str) and name.strip()
        else (locator if isinstance(locator, str) and locator.strip() else None)
    )
    if not requested:
        return refuse(
            "files",
            "read needs the file name inside this essay",
            next="Name the file you want me to read from this essay, then try again.",
        )
    if kind == "sequence":
        return _read_sequence_artifact(essay_id, requested)
    rel_name, prefix_error = _strip_read_prefix(essay_id, requested, kind=kind)
    if prefix_error is not None or rel_name is None:
        return prefix_error or refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    try:
        base = uploads_dir(essay_id) if kind == "upload" else essay_dir(essay_id)
        raw_candidate = base / rel_name
        path = confine(base, rel_name)
    except ValueError as exc:
        return refuse(
            "cross-essay" if "escape" in str(exc) else "files",
            str(exc),
            next="Choose a file inside this essay's folder, then try again.",
        )
    if (
        path_has_symlink_from(raw_candidate, base)
        or is_link(path)
        or path.name.casefold() in _EXCLUDED_FILES
    ):
        return refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    if kind == "brief" and path.name.lower() not in BRIEF_NAMES:
        return refuse(
            "files",
            "brief read only opens brief.md, brief.txt, brief.docx, or brief.pdf",
            next="Ask for brief.md, brief.txt, brief.docx, or brief.pdf.",
        )
    if not path.is_file():
        return refuse(
            "files", "that file is not in this essay", next="Name a file that is in this essay."
        )
    try:
        if research_file(essay_id, str(path)) is None:
            return refuse(
                "invented",
                "Do not invent a student folder path.",
                next="Name a folder you chose. I will not invent one.",
            )
        text = read_gathered_text(path, essay_id)
    except ValueError as exc:
        return _build_read_response(essay_id, path, None, reason=str(exc))
    return _build_read_response(essay_id, path, text)
