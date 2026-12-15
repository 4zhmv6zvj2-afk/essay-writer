"""Brief file discovery, reads, per-ask caching, and marking-table extraction."""

from __future__ import annotations

import re
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any

from essay_writer.citations.textutil import unmarked_labels
from essay_writer.workspace.paths import BRIEF_NAMES, essay_dir

_BRIEF_ASK: ContextVar[dict[str, str] | None] = ContextVar("essay_writer_brief_ask", default=None)
_OPENING_ASK: ContextVar[dict[str, Any] | None] = ContextVar(
    "essay_writer_opening_ask", default=None
)

_BRIEF_READ_ORDER = ("brief.md", "brief.txt", "brief.docx", "brief.pdf")

_TABLE_HEADING = re.compile(
    r"(?i)^#{0,3}\s*+"
    r"(?:[^.;!?\n–—\-:|]{1,64}[–—\-:|]\s*+)?"
    r"(?:(?:generic|undergraduate|postgraduate|module)\s++)?"
    r"(?:marking\s++criteria(?:\s*+/\s*+feedback\s++form)?|"
    r"assessment\s++criteria|grade\s++descriptors|marking\s++table|feedback\s++form)\b"
)
_KNOWN_SCHEME = re.compile(r"(?i)^#{0,3}\s*(?:mark scheme|marking guidelines?|rubric)\b")
_FORM_FIELD = re.compile(
    r"(?i)^(?:#{0,3}\s*)?(?:participant number|comments|strengths|"
    r"areas for improvement|marker(?:'s|s)? comments)\b"
)
_HAS_BAND = re.compile(
    r"(?im)(?:\d{1,3}\s*+\+|\d{1,3}\s*+[-–]\s*+\d{1,3}|"
    r"\b(?:high\s++distinction|distinction|merit|credit|"
    r"first\s++class|1st(?:\s++class)?|upper\s++second|lower\s++second|2:1|2:2|3rd(?:\s++class)?|"
    r"(?:upper|middle|mid|lower)\s++(?:100|[1-9]?\d))\b|"
    r"(?:\||(?<![ \t])(?:[ \t]*+\t| {2,}+))[ \t]*+(?:first|pass|fail)\b(?![ \t]*+,[ \t]*+[a-z])|"
    r"^[ \t]*+(?:first|pass|fail)\b(?=[ \t]*+$|[ \t]*+[:|(–—\-/]| {2,}|\t|[ \t]++\d))"
)
_RUBRIC_LEAD = re.compile(
    r"(?i)^(?:\|\s*)?(?:item\s*/\s*criteria|item\s*/\s*criterion|criteria|criterion|"
    r"marking\s+criteria|assessment\s+criteria|component|dimension|aspect|"
    r"classification|category|grade|band)\b"
)
_BAND_RANGE_TOKEN = re.compile(r"(?<!\d)(?:\d{1,3}\s*\+|\d{1,3}\s*[-–]\s*\d{1,3})(?!\d)")
_NAMED_BAND_TOKEN = re.compile(
    r"(?i)\b(?:1st|first(?:\s+class)?|2:1|2:2|3rd|high\s+distinction|distinction|merit|credit|"
    r"pass|fail|(?:upper|middle|mid|lower)\s+(?:100|[1-9]?\d))\b"
)
_TABULAR_SEP = re.compile(r"\||\t| {2,}")
_RUBRIC_STOP_LABEL = re.compile(
    r"(?i)^#{0,3}\s*+(?:assignment\s++question|essay\s++question|report\s++question|"
    r"question|assessment\s++task|assignment\s++task|task\s++description|task|prompt|"
    r"assignment\s++ask|ask)\s*+(?::\s*+)?$"
)
PERCENT_RE = re.compile(r"(?<!\d)(\d{1,3})\s*%")


def begin_brief_ask() -> tuple[Token[dict[str, str] | None], Token[dict[str, Any] | None]]:
    """Start one draft ask. The brief file and the basics opening load once."""
    return _BRIEF_ASK.set({}), _OPENING_ASK.set({})


def end_brief_ask(
    token: tuple[Token[dict[str, str] | None], Token[dict[str, Any] | None]],
) -> None:
    _BRIEF_ASK.reset(token[0])
    _OPENING_ASK.reset(token[1])


def brief_ask_active() -> bool:
    return _BRIEF_ASK.get() is not None


def take_opening(essay_id: str) -> Any:
    cache = _OPENING_ASK.get()
    if cache is None:
        return None
    return cache.get(essay_id)


def keep_opening(essay_id: str, opening: Any) -> None:
    cache = _OPENING_ASK.get()
    if cache is not None:
        cache[essay_id] = opening


def brief_path(essay_id: str) -> Path | None:
    """First non-empty brief file (``brief.md``, ``brief.txt``, ``brief.docx``, ``brief.pdf``) on disk."""
    folder = essay_dir(essay_id)
    for name in _BRIEF_READ_ORDER:
        if name not in BRIEF_NAMES:
            continue
        path = folder / name
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def module_brief_text(essay_id: str) -> str:
    """Text of the module brief file. Empty when the slot is empty.

    One draft ask reads the file once. A later read in that ask returns the
    same text. A call outside an ask still reads the file.
    """
    cache = _BRIEF_ASK.get()
    if cache is not None and essay_id in cache:
        return cache[essay_id]
    text = _read_module_brief(essay_id)
    if cache is not None:
        cache[essay_id] = text
    return text


def _read_module_brief(essay_id: str) -> str:
    # Lazy import keeps setup/debug_log/diary free of a top-level load path into
    # cite_open/pypdfium2.
    from essay_writer.citations.cite_open import read_gathered_text

    folder = essay_dir(essay_id)
    if not folder.is_dir():
        return ""
    chunks: list[str] = []
    for name in _BRIEF_READ_ORDER:
        if name not in BRIEF_NAMES:
            continue
        path = folder / name
        if not path.is_file():
            continue
        try:
            chunks.append(read_gathered_text(path, essay_id))
        except (OSError, ValueError):
            continue
    return "\n".join(chunks)


def _rubric_band_count(text: str) -> int:
    """Count grade-band columns on a candidate rubric header line."""
    ranges = _BAND_RANGE_TOKEN.findall(text)
    if len(ranges) >= 2:
        return len(ranges)
    if _TABULAR_SEP.search(text):
        return max(len(ranges), len(_NAMED_BAND_TOKEN.findall(text)))
    return 0


def _is_rubric_header(lines: list[str], index: int) -> bool:
    """True when a rubric table opens with a criterion lead and multiple grade-band columns."""
    raw = unmarked_labels(lines[index]).strip()
    if not raw or not _RUBRIC_LEAD.match(raw):
        return False
    if _rubric_band_count(raw) >= 2:
        return True
    if index + 1 < len(lines):
        nxt = unmarked_labels(lines[index + 1]).strip()
        if nxt and len(_BAND_RANGE_TOKEN.findall(f"{raw} {nxt}")) >= 2:
            return True
    return False


def _heading_reaches_band(lines: list[str], start: int) -> bool:
    """True when a table heading reaches a grade band in its first block."""
    if _HAS_BAND.search(lines[start]):
        return True
    seen_content = False
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped:
            if seen_content:
                return False
            continue
        if _FORM_FIELD.match(stripped) or _RUBRIC_STOP_LABEL.match(stripped):
            return False
        if stripped.startswith("#") and not _TABLE_HEADING.match(stripped):
            return False
        seen_content = True
        if _HAS_BAND.search(stripped):
            return True
    return False


def marking_table_bounds(brief: str) -> tuple[int, int] | None:
    """Line-index bounds (start, end) of the brief's marking table, or None."""
    if not isinstance(brief, str) or not brief.strip():
        return None
    lines = brief.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if _KNOWN_SCHEME.match(stripped):
            continue
        if _TABLE_HEADING.match(stripped) and _heading_reaches_band(lines, index):
            start = index
            break
        if _is_rubric_header(lines, index):
            start = index
            break
    if start is None:
        return None
    end = start
    for index in range(start, len(lines)):
        stripped = lines[index].strip()
        if index > start and _FORM_FIELD.match(stripped):
            break
        if index > start and stripped.startswith("#") and not _TABLE_HEADING.match(stripped):
            break
        if index > start and _RUBRIC_STOP_LABEL.match(stripped):
            break
        end = index + 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    text = "\n".join(lines[start:end]).strip()
    if not text or not _HAS_BAND.search(text):
        return None
    return start, end


def marking_table_span(brief: str) -> str:
    """The mark table printed in the brief, without the marker's form fields."""
    bounds = marking_table_bounds(brief)
    if bounds is None:
        return ""
    start, end = bounds
    lines = brief.splitlines()[start:end]
    return "\n".join(lines).strip() + "\n"
