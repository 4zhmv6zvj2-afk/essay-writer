"""PDF magic checks, gap sidecar persistence, byte masking, and safe PDF chopping."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from essay_writer.diagnostics.incident import note
from essay_writer.workspace.durable import (
    RepoSaveRefused,
    file_lock,
    refuse_repo_write,
    replace_bytes,
    replace_text,
)
from essay_writer.workspace.paths import (
    is_link,
    refuse_absolute_symlink_chain,
    uploads_dir,
    work_dir,
)

PART_LIMIT = 20_000_000
GAPS_NAME = "pdf-read-gaps.json"
MAX_CHOP_PARTS = 64
MAX_BLANK_PAGE_GAPS = 64
MAX_TOTAL_GAPS = 256
MAX_GAPS_FILE_BYTES = 2 * 1024 * 1024
MAX_PAGE_IMAGE_PDF_BYTES = 100 * 1024 * 1024


def pdf_magic(body: bytes) -> bool:
    """True when the bytes are a PDF, allowing a short BOM or whitespace prefix."""
    if not body:
        return False
    window = body[:1024].lstrip(b"\xef\xbb\xbf \t\r\n\x0c\x00")
    return window.startswith(b"%PDF-")


def readable_pdf(data: bytes) -> bool:
    """A part is readable when it is a PDF and the file ending is present."""
    if not data or not pdf_magic(data):
        return False
    tail = data[-2048:]
    return b"%%EOF" in tail


def _concatenated(
    data: bytes, *, max_parts: int = MAX_CHOP_PARTS
) -> tuple[list[tuple[int, bytes]], bool]:
    parts: list[tuple[int, bytes]] = []
    start = 0
    search_from = 0
    size = len(data)
    overflowed = False
    while start < size:
        if len(parts) >= max_parts:
            if data[start:].strip():
                overflowed = True
            break
        eof = data.find(b"%%EOF", search_from)
        if eof < 0:
            remainder = data[start:]
            if remainder.strip():
                parts.append((start, remainder))
            break
        end = eof + len(b"%%EOF")
        while end < size and data[end : end + 1] in (b"\n", b"\r", b" ", b"\t", b"\x0c"):
            end += 1
        if end < size:
            after_bom = end + 3 if data.startswith(b"\xef\xbb\xbf", end) else end
            if not data.startswith(b"%PDF-", after_bom):
                search_from = end
                continue
        chunk = data[start:end]
        if chunk.strip():
            parts.append((start, chunk))
        start = end
        search_from = end
    return (parts or [(0, data)]), overflowed


def gap_key(gap: dict[str, Any]) -> tuple[object, ...]:
    return (gap.get("source"), gap.get("part"), gap.get("reason"))


def is_byte_mask_gap(gap: dict[str, Any]) -> bool:
    offset = gap.get("offset")
    length = gap.get("length")
    return isinstance(offset, int) and isinstance(length, int) and offset >= 0 and length > 0


def can_record_gaps(folder: Path, essay_id: str | None) -> bool:
    if folder.is_symlink():
        return False
    if not essay_id:
        return True
    try:
        resolved = folder.resolve()
    except OSError:
        return False
    for allowed_root in (uploads_dir(essay_id), work_dir(essay_id)):
        try:
            if resolved.is_relative_to(allowed_root.resolve()):
                return True
        except OSError:
            continue
    return False


def _load_gaps(path: Path) -> list[dict[str, Any]]:
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        return []
    try:
        if path.stat().st_size > MAX_GAPS_FILE_BYTES:
            return []
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    gaps = data.get("gaps") if isinstance(data, dict) else None
    if not isinstance(gaps, list):
        return []
    return [item for item in gaps if isinstance(item, dict)]


def load_gaps(folder: Path) -> list[dict[str, Any]]:
    """Gaps already recorded beside a PDF. The citation pass reads this list."""
    return _load_gaps(Path(folder) / GAPS_NAME)


def clear_read_gaps(folder: Path, source_name: str) -> bool:
    """Remove stale non-mask gap entries for ``source_name`` from pdf-read-gaps.json.

    Active byte-mask entries and entries for other PDFs stay untouched, and
    the file is not rewritten when nothing changes.
    """
    target_dir = Path(folder)
    path = target_dir / GAPS_NAME
    if target_dir.is_symlink() or not path.is_file() or path.is_symlink():
        return False
    refuse_repo_write(path)
    with file_lock(path.with_name(f".{GAPS_NAME}.lock")):
        if not path.is_file() or path.is_symlink():
            return False
        existing = _load_gaps(path)
        remaining = [
            item for item in existing if item.get("source") != source_name or is_byte_mask_gap(item)
        ]
        if len(remaining) == len(existing):
            return False
        payload = {
            "bytes_leave_machine": False,
            "gaps": remaining,
        }
        replace_text(
            path,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            mkdir=False,
        )
    return True


def record_read_gaps(folder: Path, gaps: list[dict[str, Any]]) -> Path | None:
    """Append missing parts. The later citation pass reads this file."""
    if not gaps:
        return None
    target_dir = Path(folder)
    path = target_dir / GAPS_NAME
    if target_dir.is_symlink() or path.is_symlink():
        raise OSError(f"{path.name} cannot be a symlink.")
    refuse_repo_write(path)
    with file_lock(path.with_name(f".{GAPS_NAME}.lock")):
        target_dir.mkdir(parents=True, exist_ok=True)
        merged: list[dict[str, Any]] = []
        seen: set[tuple[object, ...]] = set()
        for item in [*_load_gaps(path), *gaps]:
            raw_item: object = item
            if not isinstance(raw_item, dict):
                continue
            key = gap_key(item)
            if key in seen:
                continue
            seen.add(key)
            merged.append(item)
            if len(merged) >= MAX_TOTAL_GAPS:
                break
        payload = {
            "bytes_leave_machine": False,
            "gaps": merged,
        }
        replace_text(
            path,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            mkdir=True,
        )
    return path


def mask_gaps(data: bytes, gaps: list[dict[str, Any]]) -> bytes:
    if not gaps:
        return data
    masked = bytearray(data)
    for gap in gaps:
        offset = gap.get("offset")
        length = gap.get("length")
        if not isinstance(offset, int) or not isinstance(length, int) or length <= 0:
            continue
        end = min(len(masked), offset + length)
        if offset < 0 or offset >= end:
            continue
        masked[offset:end] = b" " * (end - offset)
    return bytes(masked)


def record_blank_pages(
    path: Path,
    page_texts: list[str],
    existing: list[dict[str, Any]],
    *,
    essay_id: str | None = None,
) -> list[dict[str, Any]]:
    has_blank = not page_texts or any(not text.strip() for text in page_texts)
    if not has_blank:
        has_stale = any(not is_byte_mask_gap(gap) for gap in existing)
        if has_stale and can_record_gaps(path.parent, essay_id):
            try:
                clear_read_gaps(path.parent, path.name)
            except (OSError, RepoSaveRefused):
                note(
                    "pdf-gap-unwritten",
                    severity="warn",
                    disposition="fallback",
                    tool="cite",
                    step="read",
                )
        return []
    known = {gap_key(gap) for gap in existing}
    fresh: list[dict[str, Any]] = []
    overflow_count = 0
    for index, text in enumerate(page_texts, start=1):
        if text.strip():
            continue
        gap = {
            "source": path.name,
            "part": index,
            "reason": "no extractable text",
            "bytes_on_machine": True,
            "quoted": False,
        }
        if gap_key(gap) in known:
            continue
        if len(fresh) < MAX_BLANK_PAGE_GAPS:
            fresh.append(gap)
        else:
            overflow_count += 1
    if overflow_count:
        overflow_gap: dict[str, Any] = {
            "source": path.name,
            "part": "overflow",
            "reason": "too many blank pages",
            "omitted": overflow_count,
            "bytes_on_machine": True,
            "quoted": False,
        }
        if gap_key(overflow_gap) not in known:
            fresh.append(overflow_gap)
    if fresh and can_record_gaps(path.parent, essay_id):
        try:
            record_read_gaps(path.parent, fresh)
        except (OSError, RepoSaveRefused):
            note(
                "pdf-gap-unwritten",
                severity="warn",
                disposition="fallback",
                tool="cite",
                step="read",
            )
    return fresh


def read_regular_pdf_bytes(
    target: Path,
    *,
    max_bytes: int = MAX_PAGE_IMAGE_PDF_BYTES,
    require_nonempty: bool = False,
) -> bytes:
    """Read a regular non-symlink PDF via O_NOFOLLOW and fstat within ``max_bytes``."""
    if is_link(target):
        raise OSError(f"{target.name} cannot be a symlink.")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(target, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{target.name} must be a regular file.")
        if require_nonempty and st.st_size <= 0:
            raise OSError(f"{target.name} is empty.")
        if st.st_size > max_bytes:
            raise OSError(f"{target.name} exceeds the maximum readable PDF size.")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise OSError(f"{target.name} exceeds the maximum readable PDF size.")
            chunks.append(chunk)
        if require_nonempty and total == 0:
            raise OSError(f"{target.name} is empty.")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _format_part_limit(limit: int) -> str:
    if limit % 1_000_000 == 0:
        return f"{limit // 1_000_000}MB"
    return f"{limit} bytes"


def _read_chop_source_bytes(target: Path) -> tuple[bytes | None, dict[str, Any] | None]:
    try:
        refuse_absolute_symlink_chain(target)
        if not target.is_absolute():
            refuse_absolute_symlink_chain(Path.cwd())
        return read_regular_pdf_bytes(target, max_bytes=MAX_PAGE_IMAGE_PDF_BYTES), None
    except OSError as exc:
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": str(exc),
            "bytes_on_machine": False,
        }
        return None, {
            "ok": False,
            "bytes_leave_machine": False,
            "parts": [],
            "gaps": [gap],
            "gaps_path": None,
        }


def _write_chop_parts_and_gaps(
    target: Path,
    folder: Path,
    data: bytes,
    pieces: list[tuple[int, bytes]],
    *,
    overflowed: bool,
    limit: int,
) -> dict[str, Any]:
    parts: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    index = 0
    for offset, piece in pieces[:MAX_CHOP_PARTS]:
        index += 1
        if readable_pdf(piece) and len(piece) <= limit:
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / f"part-{index}.pdf"
            if dest.is_symlink():
                gaps.append(
                    {
                        "source": target.name,
                        "part": index,
                        "reason": "unreadable",
                        "bytes_on_machine": target.is_file(),
                        "offset": offset,
                        "length": len(piece),
                    }
                )
                continue
            replace_bytes(dest, piece)
            parts.append({"name": dest.name, "path": str(dest), "readable": True})
            continue
        if readable_pdf(piece) and len(piece) > limit:
            gaps.append(
                {
                    "source": target.name,
                    "part": index,
                    "reason": f"read past {_format_part_limit(limit)} is not a separate readable PDF",
                    "bytes_on_machine": True,
                    "offset": offset + limit,
                    "length": len(piece) - limit,
                }
            )
            continue
        gaps.append(
            {
                "source": target.name,
                "part": index,
                "reason": "unreadable",
                "bytes_on_machine": target.is_file(),
                "offset": offset,
                "length": len(piece),
            }
        )
    if overflowed:
        overflow_offset = pieces[-1][0] + len(pieces[-1][1]) if pieces else 0
        gaps.append(
            {
                "source": target.name,
                "part": len(pieces) + 1,
                "reason": f"too many PDF parts (over {MAX_CHOP_PARTS})",
                "bytes_on_machine": target.is_file(),
                "offset": overflow_offset,
                "length": max(0, len(data) - overflow_offset),
            }
        )
    gaps_path = record_read_gaps(target.parent, gaps)
    return {
        "ok": True,
        "bytes_leave_machine": False,
        "parts": parts,
        "gaps": gaps,
        "gaps_path": None if gaps_path is None else str(gaps_path),
    }


def chop_pdf(path: Path, *, limit: int = PART_LIMIT) -> dict[str, Any]:
    """Split one on-disk PDF into readable parts of at most `limit` bytes.

    A concatenated PDF becomes one file per readable document that fits.
    A single document larger than the limit stays on disk as itself. The
    span past the limit is a gap, not a broken slice. A truncated body is
    only a gap. PDF bytes are not sent off this machine.
    """
    target = Path(path)
    data, read_error = _read_chop_source_bytes(target)
    if read_error is not None or data is None:
        return read_error or {
            "ok": False,
            "bytes_leave_machine": False,
            "parts": [],
            "gaps": [],
            "gaps_path": None,
        }
    pieces, overflowed = _concatenated(data, max_parts=MAX_CHOP_PARTS)
    single_fit = (
        not overflowed
        and len(pieces) == 1
        and pieces[0] == (0, data)
        and len(data) <= limit
        and readable_pdf(data)
    )
    if single_fit:
        return {
            "ok": True,
            "bytes_leave_machine": False,
            "parts": [{"name": target.name, "path": str(target), "readable": True}],
            "gaps": [],
            "gaps_path": None,
        }
    folder = target.parent / f"{target.stem}-read-parts"
    if folder.is_symlink():
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": f"{folder.name} cannot be a symlink.",
            "bytes_on_machine": target.is_file(),
        }
        return {
            "ok": False,
            "bytes_leave_machine": False,
            "parts": [],
            "gaps": [gap],
            "gaps_path": None,
        }
    return _write_chop_parts_and_gaps(
        target,
        folder,
        data,
        pieces,
        overflowed=overflowed,
        limit=limit,
    )
