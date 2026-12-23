"""Extracted PDF page text sidecar cache keyed on source, stat stamp, and gaps."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.citations import pdf_extract
from essay_writer.citations.pdf_gaps import (
    GAPS_NAME,
    MAX_GAPS_FILE_BYTES,
    MAX_PAGE_IMAGE_PDF_BYTES,
    load_gaps,
    mask_gaps,
    read_regular_pdf_bytes,
    record_blank_pages,
)
from essay_writer.workspace.durable import file_lock, refuse_repo_write, replace_text
from essay_writer.workspace.fingerprint import file_stat_stamp
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import relative, uploads_dir, work_dir

MAX_PDF_CACHE_BYTES = pdf_extract.MAX_DOC_TEXT_CHARS * 4 + 65_536
_PAGE_MARKER = re.compile(r"^--- Page (\d+) ---$")


@dataclass(frozen=True)
class LoadedPdfPages:
    page_texts: list[str]
    source_gaps: list[dict[str, Any]]
    fresh_blank_gaps: list[dict[str, Any]]
    cache_path: Path | None


def _pdf_gaps_sig(pdf_path: Path) -> list[int]:
    gaps_path = pdf_path.parent / GAPS_NAME
    try:
        if gaps_path.is_file() and not gaps_path.is_symlink():
            mtime_ns, size = file_stat_stamp(gaps_path)
            return [mtime_ns, size]
    except OSError:
        pass
    return [0, 0]


def _format_pdf_pages(page_texts: list[str]) -> str:
    chunks: list[str] = []
    for index, page in enumerate(page_texts, start=1):
        if page.strip():
            chunks.append(f"--- Page {index} ---\n{page}")
    return "\n\n".join(chunks)


def _slice_cached_pdf_pages(text: str, page_lengths: list[int]) -> list[str] | None:
    """Deterministically slice cached PDF text using exact recorded per-page lengths."""
    if not page_lengths or len(page_lengths) > pdf_extract.MAX_PDF_PAGES:
        return None
    pos = 0
    emitted = 0
    total_len = len(text)
    pages: list[str] = []
    for index, length in enumerate(page_lengths, start=1):
        if isinstance(length, bool) or not isinstance(length, int) or length < 0:
            return None
        if length > pdf_extract.MAX_DOC_TEXT_CHARS:
            return None
        if length == 0:
            pages.append("")
            continue
        if emitted > 0:
            if text[pos : pos + 2] != "\n\n":
                return None
            pos += 2
        header = f"--- Page {index} ---\n"
        if not text.startswith(header, pos):
            return None
        pos += len(header)
        if pos + length > total_len:
            return None
        pages.append(text[pos : pos + length])
        pos += length
        emitted += 1
    if pos != total_len:
        return None
    return pages


def parse_cached_pdf_pages(text: str, *, page_count: int | None = None) -> list[str]:
    """Recover per-page text list (preserving blank-page indices) from a cached sidecar."""
    max_pages = pdf_extract.MAX_PDF_PAGES
    capped_count = min(page_count, max_pages) if page_count and page_count > 0 else 0
    if not text:
        return [""] * capped_count if capped_count > 0 else []
    by_page: dict[int, str] = {}
    current_page: int | None = None
    current_lines: list[str] = []
    for line in text.split("\n"):
        match = _PAGE_MARKER.fullmatch(line)
        if match is not None:
            digits = match.group(1)
            if len(digits) <= 6:
                page_num = int(digits)
                if 1 <= page_num <= max_pages:
                    if current_page is not None:
                        if current_lines and current_lines[-1] == "":
                            current_lines.pop()
                        by_page[current_page] = "\n".join(current_lines)
                        current_lines = []
                    current_page = page_num
                    continue
        if current_page is not None:
            current_lines.append(line)
    if current_page is not None:
        by_page[current_page] = "\n".join(current_lines)
    if not by_page:
        return [text]
    total = min(max_pages, max(capped_count, max(by_page)))
    return [by_page.get(index, "") for index in range(1, total + 1)]


def _pdf_cache_paths(essay_id: str, target: Path) -> tuple[Path, Path]:
    folder = work_dir(essay_id) / "extracted-text"
    stem = target.stem
    try:
        is_top_upload = target.parent.resolve() == uploads_dir(essay_id).resolve()
    except OSError:
        is_top_upload = False
    if not is_top_upload:
        digest = hashlib.sha256(relative(target).encode("utf-8")).hexdigest()[:8]
        stem = f"{stem}-{digest}"
    return folder / f"{stem}.txt", folder / f".{stem}.meta.json"


def _resolve_cache_target(
    target: Path,
    essay_id: str | None,
    *,
    write_cache: bool,
) -> tuple[bool, tuple[int, int] | None, Path | None, Path | None]:
    can_cache = (
        write_cache
        and bool(essay_id)
        and target.suffix.lower() == ".pdf"
        and not target.is_symlink()
        and target.is_file()
    )
    if not can_cache or essay_id is None:
        return False, None, None, None
    try:
        stamp = file_stat_stamp(target)
    except OSError:
        return False, None, None, None
    cache_path, meta_path = _pdf_cache_paths(essay_id, target)
    if cache_path.parent.is_symlink():
        return False, stamp, None, None
    return True, stamp, cache_path, meta_path


def _try_load_cached_pdf_pages(
    target: Path,
    stamp: tuple[int, int],
    cache_path: Path,
    meta_path: Path,
    source_gaps: list[dict[str, Any]],
) -> LoadedPdfPages | None:
    if not (
        cache_path.is_file()
        and not cache_path.is_symlink()
        and meta_path.is_file()
        and not meta_path.is_symlink()
    ):
        return None
    expected_key = {
        "source": relative(target),
        "mtime_ns": stamp[0],
        "size": stamp[1],
        "gaps": _pdf_gaps_sig(target),
    }
    try:
        with file_lock(meta_path.with_name(f"{meta_path.name}.lock")):
            if not (
                cache_path.is_file()
                and not cache_path.is_symlink()
                and meta_path.is_file()
                and not meta_path.is_symlink()
                and meta_path.stat().st_size <= MAX_GAPS_FILE_BYTES
                and cache_path.stat().st_size <= MAX_PDF_CACHE_BYTES
            ):
                return None
            stored = json.loads(meta_path.read_text(encoding="utf-8"))
            page_count = stored.get("page_count") if isinstance(stored, dict) else None
            if not (
                isinstance(stored, dict)
                and all(stored.get(key) == value for key, value in expected_key.items())
                and isinstance(page_count, int)
                and not isinstance(page_count, bool)
                and 1 <= page_count <= pdf_extract.MAX_PDF_PAGES
            ):
                return None
            cached_text = cache_path.read_text(encoding="utf-8")
            raw_lengths = stored.get("page_lengths")
            page_texts: list[str] | None = None
            if raw_lengths is not None:
                if (
                    isinstance(raw_lengths, list)
                    and len(raw_lengths) == page_count
                    and all(
                        isinstance(item, int)
                        and not isinstance(item, bool)
                        and 0 <= item <= pdf_extract.MAX_DOC_TEXT_CHARS
                        for item in raw_lengths
                    )
                    and sum(raw_lengths) <= pdf_extract.MAX_DOC_TEXT_CHARS
                ):
                    page_texts = _slice_cached_pdf_pages(cached_text, raw_lengths)
            else:
                page_texts = parse_cached_pdf_pages(cached_text, page_count=page_count)
            if page_texts:
                return LoadedPdfPages(
                    page_texts=page_texts,
                    source_gaps=source_gaps,
                    fresh_blank_gaps=[],
                    cache_path=cache_path,
                )
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _extract_and_record_pdf_pages(
    target: Path,
    essay_id: str | None,
    source_gaps: list[dict[str, Any]],
    *,
    stamp: tuple[int, int] | None,
    record_gaps: bool,
) -> tuple[list[str], list[dict[str, Any]]]:
    if stamp is not None and stamp[1] > MAX_PAGE_IMAGE_PDF_BYTES:
        raise OSError(f"{target.name} exceeds the maximum readable PDF size.")
    data = read_regular_pdf_bytes(target, max_bytes=MAX_PAGE_IMAGE_PDF_BYTES)
    page_texts = pdf_extract.extract_pdf_pages(mask_gaps(data, source_gaps))
    fresh = (
        record_blank_pages(target, page_texts, source_gaps, essay_id=essay_id)
        if record_gaps
        else []
    )
    return page_texts, fresh


def _write_pdf_cache(
    target: Path,
    stamp: tuple[int, int],
    cache_path: Path,
    meta_path: Path,
    page_texts: list[str],
) -> Path | None:
    if cache_path.parent.is_symlink() or cache_path.is_symlink() or meta_path.is_symlink():
        return None
    formatted = _format_pdf_pages(page_texts)
    lock_path = meta_path.with_name(f"{meta_path.name}.lock")
    if not formatted.strip():
        if cache_path.exists() or meta_path.exists():
            try:
                with file_lock(lock_path):
                    cache_path.unlink(missing_ok=True)
                    meta_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None
    meta_payload = {
        "source": relative(target),
        "mtime_ns": stamp[0],
        "size": stamp[1],
        "gaps": _pdf_gaps_sig(target),
        "page_count": len(page_texts),
        "page_lengths": [len(page) if page.strip() else 0 for page in page_texts],
    }
    try:
        with file_lock(lock_path):
            if (
                not cache_path.parent.is_symlink()
                and not cache_path.is_symlink()
                and not meta_path.is_symlink()
            ):
                refuse_repo_write(cache_path)
                refuse_repo_write(meta_path)
                replace_text(cache_path, formatted, mkdir=True)
                replace_text(
                    meta_path,
                    json.dumps(meta_payload, sort_keys=True) + "\n",
                    mkdir=True,
                )
                return cache_path
    except OSError:
        return None
    return None


def load_pdf_pages(
    target: Path,
    essay_id: str | None,
    *,
    write_cache: bool,
    record_gaps: bool = True,
) -> LoadedPdfPages:
    source_gaps = [gap for gap in load_gaps(target.parent) if gap.get("source") == target.name]
    can_cache, stamp, cache_path, meta_path = _resolve_cache_target(
        target,
        essay_id,
        write_cache=write_cache,
    )
    if can_cache and stamp is not None and cache_path is not None and meta_path is not None:
        cached = _try_load_cached_pdf_pages(target, stamp, cache_path, meta_path, source_gaps)
        if cached is not None:
            return cached
    page_texts, fresh = _extract_and_record_pdf_pages(
        target,
        essay_id,
        source_gaps,
        stamp=stamp,
        record_gaps=record_gaps,
    )
    written_cache: Path | None = None
    if can_cache and stamp is not None and cache_path is not None and meta_path is not None:
        written_cache = _write_pdf_cache(target, stamp, cache_path, meta_path, page_texts)
    return LoadedPdfPages(
        page_texts=page_texts,
        source_gaps=source_gaps,
        fresh_blank_gaps=fresh,
        cache_path=written_cache,
    )


def cached_pdf_text_path(essay_id: str, pdf_path: Path | str) -> Path | None:
    """Return the cached page-numbered UTF-8 text path for a gathered PDF.

    Writes under ``work_dir(essay_id) / "extracted-text" / f"{pdf_path.stem}.txt"``
    (never inside ``uploads/``) and keys freshness by ``(source, mtime_ns, size, gaps)``
    so unchanged PDFs are never re-parsed and stale caches refresh automatically.
    """
    if not isinstance(essay_id, str) or not essay_id.strip():
        return None
    allowed = research_file(essay_id, str(pdf_path))
    if allowed is None or allowed.is_symlink() or not allowed.is_file():
        return None
    if allowed.suffix.lower() != ".pdf":
        return None
    try:
        loaded = load_pdf_pages(allowed, essay_id, write_cache=True)
    except OSError:
        return None
    return loaded.cache_path
