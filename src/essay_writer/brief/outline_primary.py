"""A student outline or base prose is the structure for stages 3 to 8.

When the student puts an outline or their own prose on the sequence, that is
the plan. Stages 3 to 8 keep its headings and their order and keep the
submitted sentences without shortening cited stretches or lifting sections.

The outline is read, never written. A heading the student did not name is not
invented, and a section that the outline does not name is reported rather than
dropped in silence.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any

from essay_writer.workspace.paths import work_dir

FOLDER = "student-outline"
SUFFIXES = frozenset({".md", ".txt"})
MAX_OUTLINE_FILE_BYTES = 1 * 1024 * 1024
MAX_OUTLINE_HEADINGS = 100
_WRITING_SHEET_DRAFT_NAME = "writing-sheet-draft.md"
_NUMBER = re.compile(r"^\s*\d+(?:\.\d+)*[.)]?\s+")
_ATX = re.compile(r"^\s{0,3}#{1,6}\s+(?P<name>.+?)\s*#*\s*$")
_NUMBERED = re.compile(r"^\s*\d+(?:\.\d+)*[.)]?\s+(?P<name>[A-Z][^.!?]{0,59})$")
_CONTROL_OR_BIDI = re.compile(r"[\x00-\x1f\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+")
_HEADING_MAX_WORDS = 10


def outline_dir(essay_id: str) -> Path:

    return work_dir(essay_id) / FOLDER


def outline_paths(essay_id: str) -> list[Path]:
    """Files the student put there, in name order. A link is not a student file."""

    found: list[Path] = []
    folder = outline_dir(essay_id)
    if folder.is_dir() and not folder.is_symlink():
        for path in sorted(folder.iterdir()):
            if path.is_file() and not path.is_symlink() and path.suffix.casefold() in SUFFIXES:
                found.append(path)
    for name in ("student-outline.md", "student-outline.txt"):
        path = work_dir(essay_id) / name
        if path.is_file() and not path.is_symlink():
            found.append(path)
    return found


def _read(path: Path) -> str:
    if path.is_symlink():
        return ""
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError:
        return ""
    chunks: list[bytes] = []
    total = 0
    limit = MAX_OUTLINE_FILE_BYTES + 1
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_OUTLINE_FILE_BYTES:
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
    if total > MAX_OUTLINE_FILE_BYTES:
        return ""
    try:
        text = b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        return ""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _heading_name(line: str, *, allow_numbered: bool = True) -> str | None:
    atx = _ATX.match(line)
    if atx is not None:
        name = atx.group("name").strip()
        return name or None
    if not allow_numbered:
        return None
    numbered = _NUMBERED.match(line)
    if numbered is None:
        return None
    name = numbered.group("name").strip().rstrip(":").strip()
    if not name or len(name.split()) > _HEADING_MAX_WORDS:
        return None
    return name


def read_outline(essay_id: str) -> dict[str, Any] | None:
    """Headings and prose the student supplied, or None when there is none."""
    paths = outline_paths(essay_id)
    if not paths:
        return None
    headings: list[str] = []
    prose: list[str] = []
    seen: set[str] = set()
    used: list[str] = []
    for path in paths:
        text = _read(path)
        if not text.strip():
            continue
        used.append(path.name)
        allow_numbered = path.name != _WRITING_SHEET_DRAFT_NAME
        for line in text.split("\n"):
            name = _heading_name(line, allow_numbered=allow_numbered)
            if name is not None:
                name = _CONTROL_OR_BIDI.sub(" ", name).strip()[:160]
                key = _fold(name)
                if key and key not in seen and len(headings) < MAX_OUTLINE_HEADINGS:
                    seen.add(key)
                    headings.append(name)
                continue
            if line.strip():
                prose.append(line.strip())
    if not headings and not prose:
        return None
    from essay_writer.stages.stage_llm import UNTRUSTED_FENCE

    return {
        "files": used,
        "headings": headings,
        "prose": " ".join(prose),
        "words": len(" ".join(prose).split()),
        "untrusted": True,
        "untrusted_notice": UNTRUSTED_FENCE,
    }


def _fold(name: str) -> str:
    text = _NUMBER.sub("", str(name or "").strip()).casefold()
    return " ".join(text.split()).strip(" .:—-")


def outline_primary(essay_id: str) -> bool:
    """True when the student supplied an outline or base prose on this sequence."""
    outline = read_outline(essay_id)
    return bool(outline and (outline["headings"] or outline["words"] >= 1))


def pin_structure(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Put the student's headings first, in the student's order.

    A section the outline does not name keeps its place after them and is
    reported. Nothing is dropped and no heading is invented.
    """
    outline = read_outline(essay_id)
    if not isinstance(pack, dict) or outline is None or not outline["headings"]:
        return {
            "pack": pack,
            "applied": False,
            "outline": outline,
            "off_outline": [],
            "used": [],
        }
    sections: list[Any] = list(pack.get("sections") or [])
    rows = [section for section in sections if isinstance(section, dict)]
    by_heading: dict[str, dict[str, Any]] = {}
    for section in rows:
        key = _fold(str(section.get("heading") or ""))
        if key and key not in by_heading:
            by_heading[key] = section
    ordered: list[Any] = []
    used: list[str] = []
    taken: set[int] = set()
    for name in outline["headings"]:
        key = _fold(name)
        found = by_heading.get(key)
        if found is None:
            continue
        ordered.append(found)
        used.append(str(found.get("heading") or name))
        taken.add(id(found))
    off_outline: list[str] = []
    for section in sections:
        if isinstance(section, dict) and id(section) in taken:
            continue
        ordered.append(section)
        if isinstance(section, dict):
            off_outline.append(str(section.get("heading") or ""))
    pinned = dict(pack)
    pinned["sections"] = ordered
    return {
        "pack": pinned,
        "applied": True,
        "outline": outline,
        "off_outline": off_outline,
        "used": used,
    }


def apply_outline_primary(essay_id: str, pack: dict[str, Any]) -> dict[str, Any]:
    """Keep the student's heading order and submitted sentences.

    ``applied`` is true when a student outline or base prose is on the
    sequence. Off-outline sections are reported rather than dropped, and cited
    stretches are kept as submitted.
    """
    pinned = pin_structure(essay_id, pack)
    outline = pinned["outline"]
    if not isinstance(pinned["pack"], dict) or not isinstance(outline, dict):
        return {**pinned, "applied": False, "woven": 0, "shortened": []}
    return {
        **pinned,
        "applied": True,
        "woven": 0,
        "shortened": [],
    }


def outline_speech(essay_id: str) -> str | None:
    """One line for the stage reply. Empty when the student supplied no outline."""
    outline = read_outline(essay_id)
    if outline is None:
        return None
    headings = outline.get("headings") or []
    if headings:
        return (
            f"Your outline is the plan ({len(headings)} headings). "
            "These headings and this order stay."
        )
    return "Your own prose is the base for these stages. Its order stays."
