"""Single reader for Stage 5 saved first drafts and Sequence draft files.

Sits below ``word/word.py``, ``word/review.py``, ``stages/stage7.py``,
``stages/late_chain.py``, ``workspace/projects.py``, and
``workspace/new_version.py`` so reading a saved draft never imports Word
export or creates a mutual loop between ``word/word.py`` and ``word/review.py``.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from essay_writer.stages.stage_notes import note_look
from essay_writer.stages.stage_state import load_pointer, note_path
from essay_writer.word.docx_primitives import (
    DOCX_OPEN_ERRORS,
    MAX_DOCX_TEXT_CHARS,
    docx_style_names,
    open_docx_safe,
    paragraph_style_name,
    paragraph_text,
)
from essay_writer.word.draft_record import first_draft_below_minimum, first_draft_unreadable
from essay_writer.workspace.durable import read_json
from essay_writer.workspace.paths import work_dir

_MAX_MARKDOWN_BYTES = 512 * 1024
_REFERENCE_HEADINGS = frozenset({"references", "reference list", "bibliography"})
_COVER_META = re.compile(
    r"^(?:word\s+count|counted\s+words|stated\s+word\s+count|module(?:\s+(?:code|title))?|"
    r"programme|award|registration\s+number|student\s+(?:id|number|name)|"
    r"submission\s+date|date|assessment(?:\s+title)?|assignment\s+title|title|conclusion)\s*:",
    re.IGNORECASE,
)


DRAFT_JSON_NAME = "draft.json"


def draft_json_path(essay_id: str) -> Path:
    return work_dir(essay_id) / DRAFT_JSON_NAME


def draft_json_in(folder: Path) -> Path:
    """Path to ``draft.json`` inside a sequence or staging folder."""
    return Path(folder) / DRAFT_JSON_NAME


def load_draft_json(
    essay_id: str | None = None,
    *,
    folder: Path | None = None,
    max_bytes: int | None = None,
) -> dict[str, Any] | None:
    """Read persisted ``draft.json`` for a sequence or folder, or None when absent/invalid."""
    if folder is not None:
        path = draft_json_in(folder)
    elif essay_id is not None:
        path = draft_json_path(essay_id)
    else:
        return None
    if path.is_symlink() or not path.is_file():
        return None
    if max_bytes is not None:
        try:
            if path.stat().st_size > max_bytes:
                return None
        except OSError:
            return None
    return read_json(path)


def saved_first_draft_text(essay_id: str) -> str | None:
    """Final stage 5 look, when that stage was saved. A working note is not saved."""
    pointer = load_pointer(essay_id)
    if "5" not in (pointer.get("saved") or []):
        return None
    try:
        path = note_path(essay_id, "5")
    except KeyError:
        return None
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8")
    status_head = raw.split("## ", 1)[0]
    if "Status: final" not in status_head or "## Final look\n\n" not in raw:
        return None
    look = note_look(essay_id, "5")
    if not isinstance(look, str) or not look.strip():
        return None
    return look


def intact_saved_first_draft(essay_id: str) -> str | None:
    """Saved stage 5 look that is still readable and inside a stated word band."""
    look = saved_first_draft_text(essay_id)
    if look is None:
        return None
    if first_draft_unreadable(look) is not None:
        return None
    if first_draft_below_minimum(essay_id, look) is not None:
        return None
    return look


def _read_bounded_markdown(path: Path, *, max_bytes: int = _MAX_MARKDOWN_BYTES) -> str:
    """Read a regular UTF-8 markdown file without following symlinks or exceeding max_bytes."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return ""
    chunks: list[bytes] = []
    total = 0
    limit = max_bytes + 1
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return ""
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            total += len(chunk)
            chunks.append(chunk)
    except OSError:
        return ""
    finally:
        os.close(fd)
    if total > max_bytes:
        return ""
    try:
        return b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _is_cover_line(line: str, essay_id: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if stripped.casefold() == essay_id.casefold():
        return True
    return bool(_COVER_META.match(stripped))


def saved_draft_text(essay_id: str) -> str:
    """Text of the saved draft Word file, or ``first-draft.md`` when no Word file exists."""
    path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if path.is_file() and not path.is_symlink():
        try:
            document = open_docx_safe(path)
        except DOCX_OPEN_ERRORS:
            document = None
        if document is not None:
            lines: list[str] = []
            total_chars = 0
            for paragraph in document.paragraphs:
                line = paragraph_text(paragraph).strip()
                if not line:
                    continue
                total_chars += len(line)
                if total_chars > MAX_DOCX_TEXT_CHARS:
                    break
                lines.append(line)
            if lines:
                return "\n".join(lines)
    md_path = work_dir(essay_id) / "first-draft.md"
    if md_path.is_file() and not md_path.is_symlink():
        text = _read_bounded_markdown(md_path).strip()
        if text:
            return text
    return ""


def saved_draft_headings_and_paragraphs(essay_id: str) -> tuple[list[str], list[str]]:
    """Extract section headings and body paragraphs from saved .docx, first-draft.md, or draft.json."""
    headings: list[str] = []
    paragraphs: list[str] = []
    docx_path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if docx_path.is_file() and not docx_path.is_symlink():
        try:
            document = open_docx_safe(docx_path)
        except DOCX_OPEN_ERRORS:
            document = None
        if document is not None:
            style_names = docx_style_names(document)
            total_chars = 0
            for paragraph in document.paragraphs:
                raw_para = paragraph_text(paragraph)
                total_chars += len(raw_para)
                if total_chars > MAX_DOCX_TEXT_CHARS:
                    break
                line = re.sub(r"\s+", " ", raw_para).strip()
                if not line or _is_cover_line(line, essay_id):
                    continue
                if line.casefold() in _REFERENCE_HEADINGS:
                    break
                style_name = paragraph_style_name(paragraph, style_names)
                if style_name.casefold().startswith("heading"):
                    headings.append(line)
                else:
                    paragraphs.append(line)
            if headings or paragraphs:
                return headings, paragraphs

    md_path = work_dir(essay_id) / "first-draft.md"
    if md_path.is_file() and not md_path.is_symlink():
        raw_md = _read_bounded_markdown(md_path)
        for raw_line in raw_md.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped == "---" or _is_cover_line(stripped, essay_id):
                continue
            if stripped.startswith("#"):
                heading = re.sub(r"\s+", " ", stripped.lstrip("#").strip())
                if heading.casefold() in _REFERENCE_HEADINGS:
                    break
                if heading:
                    headings.append(heading)
            else:
                if stripped.casefold() in _REFERENCE_HEADINGS:
                    break
                paragraphs.append(re.sub(r"\s+", " ", stripped))
        if headings or paragraphs:
            return headings, paragraphs

    draft_data = load_draft_json(essay_id)
    if isinstance(draft_data, dict):
        sections = draft_data.get("sections")
        if isinstance(sections, list):
            for section in sections:
                if not isinstance(section, dict):
                    continue
                heading_val = section.get("heading")
                if isinstance(heading_val, str) and heading_val.strip():
                    heading_clean = re.sub(r"\s+", " ", heading_val).strip()
                    if heading_clean.casefold() in _REFERENCE_HEADINGS:
                        continue
                    headings.append(heading_clean)
                body_val = section.get("body")
                if isinstance(body_val, str) and body_val.strip():
                    for raw_line in body_val.splitlines():
                        line = re.sub(r"\s+", " ", raw_line).strip()
                        if (
                            not line
                            or _is_cover_line(line, essay_id)
                            or line.casefold() in _REFERENCE_HEADINGS
                        ):
                            continue
                        paragraphs.append(line)
                paras_val = section.get("paragraphs")
                if isinstance(paras_val, list):
                    for para in paras_val:
                        if not isinstance(para, str) or not para.strip():
                            continue
                        for raw_line in para.splitlines():
                            line = re.sub(r"\s+", " ", raw_line).strip()
                            if (
                                not line
                                or _is_cover_line(line, essay_id)
                                or line.casefold() in _REFERENCE_HEADINGS
                            ):
                                continue
                            paragraphs.append(line)
    return headings, paragraphs
