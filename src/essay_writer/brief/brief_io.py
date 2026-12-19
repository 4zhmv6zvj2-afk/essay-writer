"""Brief file discovery, reads, per-ask caching, and marking-table extraction."""

from __future__ import annotations

import re
from contextvars import ContextVar, Token
from pathlib import Path
from typing import Any

from essay_writer.citations.textutil import unmarked_labels
from essay_writer.workspace.paths import (
    BRIEF_NAMES,
    essay_dir,
    refuse_absolute_symlink_chain,
    refuse_internal_volume,
    work_dir,
    workspace_root,
)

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
    r"assessment\s++criteria|grade\s++descriptors|marking\s++table|feedback\s++form|"
    r"(?:marking\s++|assessment\s++)?rubric)\b"
)
CONTINUATION_HEAD = re.compile(
    r"(?i)^#{0,3}\s*+(?:"
    r"(?:page\s++\d+|rubric|mark(?:ing)?\s++(?:criteria|scheme|rubric|table)|"
    r"assessment\s++criteria|grade\s++descriptors)[^\n]{0,40}\bcont(?:inued|\.)\b"
    r"|page\s++\d+\s*+(?:\([^)\n]{0,30}\))?\s*+$"
    r")"
)
_KNOWN_SCHEME = re.compile(r"(?i)^#{0,3}\s*(?:mark scheme|marking guidelines?)\b")
_FORM_FIELD = re.compile(
    r"(?i)^(?:#{0,3}\s*)?(?:participant number|comments|strengths|"
    r"areas for improvement|marker(?:['’]s|s)? comments)\b"
)
_HAS_BAND = re.compile(
    r"(?im)(?:(?<![\d,])(?:\d{1,3}\s*+\+|\d{1,3}\s*+[-–]\s*+\d{1,3})(?!\d)|"
    r"\b(?:high\s++distinction|distinction|merit|credit|"
    r"first\s++class|1st(?:\s++class)?|upper\s++second|lower\s++second|2:1|2:2|3rd(?:\s++class)?|"
    r"(?:upper|middle|mid|lower)\s++(?:100|[1-9]?\d))\b|"
    r"(?:\||(?<![ \t])(?:[ \t]*+\t| {2,}+))[ \t]*+(?:first|pass|fail)\b(?![ \t]*+,[ \t]*+[a-z])|"
    r"^[ \t]*+(?:first|pass|fail)\b(?=[ \t]*+$|[ \t]*+[:|(–—\-/]| {2,}|\t|[ \t]++\d))"
)
_RUBRIC_LEAD = re.compile(
    r"(?i)^(?:\|\s*)?(?:item\s*/\s*criteria|item\s*/\s*criterion|criteria|criterion|"
    r"marking\s+criteria|assessment\s+criteria|assessment\s+area|marking\s+area|"
    r"component|dimension|aspect|area|element|domain|"
    r"classification|category|grade|band)\b"
)
_BAND_RANGE_TOKEN = re.compile(r"(?<![\d,])(?:\d{1,3}\s*\+|\d{1,3}\s*[-–]\s*\d{1,3})(?!\d)")
_NAMED_BAND_TOKEN = re.compile(
    r"(?i)\b(?:1st|first(?:\s+class)?|2:1|2:2|3rd|high\s+distinction|distinction|merit|credit|"
    r"pass|fail|(?:upper|middle|mid|lower)\s+(?:100|[1-9]?\d))\b"
)
AU_ABBREV_BAND_RANKS: dict[str, float] = {
    "HD": 100.0,
    "D": 85.0,
    "DN": 85.0,
    "C": 65.0,
    "CR": 65.0,
    "P": 50.0,
    "PS": 50.0,
    "F": 0.0,
    "FL": 0.0,
    "N": 0.0,
}
_TABULAR_SEP = re.compile(r"\||\t| {2,}")
_RUBRIC_STOP_LABEL = re.compile(
    r"(?i)^#{0,3}\s*+(?:assignment\s++question|essay\s++question|report\s++question|"
    r"question|assessment\s++task|assignment\s++task|task\s++description|task|prompt|"
    r"assignment\s++ask|ask)\s*+(?::\s*+)?$"
)
PLAIN_SECTION_STOP = re.compile(
    r"(?i)^(?:format|genre|word\s++(?:count|limit)|length|formatting|layout|presentation|"
    r"title\s++page|cover\s++page|referencing(?:\s++style)?|submission(?:\s++(?:date|deadline|details?|requirements?|guidelines?))?|"
    r"deadline|due\s++date|instructions?|general\s++instructions?|learning\s++outcomes?|"
    r"module\s++(?:code|title|name)|course\s++(?:code|title|name)|programme|degree)\s*+:"
)
PERCENT_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*%")
_MAX_BRIEF_TEXT_BYTES = 10 * 1024 * 1024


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


def candidate_brief_folders(essay_id: str) -> list[Path]:
    """Candidate folders for a brief or mark scheme: module folder, then version folder."""
    folders = [essay_dir(essay_id)]
    wdir = work_dir(essay_id)
    if wdir != folders[0]:
        folders.append(wdir)
    return folders


def safe_folder_and_file(folder: Path, path: Path) -> bool:
    """True when ``folder`` and ``path`` have no symlinks and stay confined to the workspace."""
    if folder.is_symlink() or path.is_symlink():
        return False
    try:
        refuse_absolute_symlink_chain(path)
        ws_root = workspace_root().resolve()
        folder_resolved = folder.resolve()
        path_resolved = path.resolve()
    except OSError:
        return False
    return folder_resolved.is_relative_to(ws_root) and path_resolved.is_relative_to(folder_resolved)


def _decode_brief_fallback(path: Path) -> str:
    if path.suffix.lower() not in {".md", ".txt"}:
        return ""
    if path.is_symlink() or not path.is_file():
        return ""
    try:
        if path.stat().st_size > _MAX_BRIEF_TEXT_BYTES:
            return ""
        raw = path.read_bytes()
    except OSError:
        return ""
    if b"\x00" in raw:
        return ""
    for encoding in ("cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return ""


def brief_path(essay_id: str) -> Path | None:
    """First non-empty brief file (``brief.md``, ``brief.txt``, ``brief.docx``, ``brief.pdf``) on disk."""
    for folder in candidate_brief_folders(essay_id):
        if folder.is_symlink() or not folder.is_dir():
            continue
        for name in _BRIEF_READ_ORDER:
            if name not in BRIEF_NAMES:
                continue
            path = folder / name
            if not safe_folder_and_file(folder, path):
                continue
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

    for folder in candidate_brief_folders(essay_id):
        if folder.is_symlink() or not folder.is_dir():
            continue
        chunks: list[str] = []
        for name in _BRIEF_READ_ORDER:
            if name not in BRIEF_NAMES:
                continue
            path = folder / name
            if not safe_folder_and_file(folder, path) or not path.is_file():
                continue
            try:
                chunks.append(read_gathered_text(path, essay_id))
            except ValueError as exc:
                if "not utf-8" in str(exc).casefold() and not refuse_internal_volume(path):
                    fallback = _decode_brief_fallback(path)
                    if fallback:
                        chunks.append(fallback)
            except OSError:
                continue
        if chunks:
            return "\n".join(chunks)
    return ""


_RANK_TO_TIER = {rank: tier for tier, rank in enumerate(sorted(set(AU_ABBREV_BAND_RANKS.values())))}
_AU_ABBREV_TIERS: dict[str, int] = {
    code: _RANK_TO_TIER[rank] for code, rank in AU_ABBREV_BAND_RANKS.items()
}
_CANONICAL_NAMED_BAND_RE = re.compile(
    r"(?i)\b(high\s+distinction|distinction|first\s+class|1st|first|merit|credit|2:1|2:2|3rd|pass|fail)\b"
)
_CANONICAL_NAMED_RANK: dict[str, float] = {
    "high distinction": 100.0,
    "distinction": 85.0,
    "first class": 84.0,
    "first": 80.0,
    "1st": 80.0,
    "merit": 70.0,
    "credit": 65.0,
    "2:1": 65.0,
    "2:2": 55.0,
    "pass": 50.0,
    "3rd": 45.0,
    "fail": 0.0,
}
_TRAILING_PROSE_WORD = re.compile(r"\b[a-z]{2,}\b")


def _valid_header_prefix(prefix: str) -> bool:
    cleaned = unmarked_labels(prefix).strip(" *`|:–—-")
    if not cleaned:
        return True
    return _RUBRIC_LEAD.fullmatch(cleaned) is not None


def _has_trailing_lowercase_prose(suffix: str) -> bool:
    cleaned = re.sub(r"\([^)]*\)", " ", suffix)
    return _TRAILING_PROSE_WORD.search(cleaned) is not None


def _contiguous_canonical_au_bands(line: str) -> list[str]:
    """Return 4+ contiguous AU band tokens in canonical order on a non-prose header line."""
    raw_tokens = line.strip().split()
    tokens = [tok.strip(" *`:") for tok in raw_tokens]
    best: list[str] = []
    n = len(tokens)
    for start in range(n):
        first = tokens[start]
        if first not in _AU_ABBREV_TIERS:
            continue
        prefix = " ".join(raw_tokens[:start])
        if not _valid_header_prefix(prefix):
            continue
        for step in (-1, 1):
            run = [first]
            expected_tier = _AU_ABBREV_TIERS[first] + step
            pos = start + 1
            while pos < n and tokens[pos] in _AU_ABBREV_TIERS:
                if _AU_ABBREV_TIERS[tokens[pos]] != expected_tier:
                    break
                run.append(tokens[pos])
                expected_tier += step
                pos += 1
            if len(run) >= 4:
                suffix = " ".join(raw_tokens[pos:])
                if not _has_trailing_lowercase_prose(suffix) and len(run) > len(best):
                    best = run
    return best


def au_abbrev_bands_in_line(line: str) -> list[str]:
    """Return AU abbreviated grade-band tokens from a tabular or canonical PDF header line."""
    if _TABULAR_SEP.search(line):
        if "|" in line:
            cells = [cell.strip(" *`:") for cell in line.strip().strip("|").split("|")]
            matched = [cell for cell in cells if cell in AU_ABBREV_BAND_RANKS]
            tiers = {_AU_ABBREV_TIERS[c] for c in matched}
            if len(tiers) >= 3 or ("HD" in matched and len(tiers) >= 2):
                return matched
        else:
            cells = [cell.strip(" *`:") for cell in re.split(r"\t| {2,}", line.strip())]
            band_indices = [i for i, cell in enumerate(cells) if cell in AU_ABBREV_BAND_RANKS]
            matched = [cells[i] for i in band_indices]
            tiers = {_AU_ABBREV_TIERS[c] for c in matched}
            if len(tiers) >= 3:
                trailing = " ".join(cells[band_indices[-1] + 1 :])
                if not _has_trailing_lowercase_prose(trailing):
                    return matched
    return _contiguous_canonical_au_bands(line)


def canonical_named_bands_in_line(line: str) -> list[str]:
    """Return 3+ canonical named grade bands in monotonic rank order on a header line."""
    matches = list(_CANONICAL_NAMED_BAND_RE.finditer(line))
    if len(matches) < 3:
        return []
    prefix = line[: matches[0].start()]
    suffix = line[matches[-1].end() :]
    if not _valid_header_prefix(prefix) or _has_trailing_lowercase_prose(suffix):
        return []
    labels = [re.sub(r"\s+", " ", m.group(1)).strip() for m in matches]
    ranks = [_CANONICAL_NAMED_RANK[lbl.casefold()] for lbl in labels]
    if len(set(ranks)) < 3:
        return []
    strictly_desc = all(ranks[i] > ranks[i + 1] for i in range(len(ranks) - 1))
    strictly_asc = all(ranks[i] < ranks[i + 1] for i in range(len(ranks) - 1))
    if strictly_desc or strictly_asc:
        return labels
    return []


def _text_has_band(text: str) -> bool:
    if _HAS_BAND.search(text):
        return True
    return any(
        len(au_abbrev_bands_in_line(line)) >= 2 or len(canonical_named_bands_in_line(line)) >= 3
        for line in text.splitlines()
    )


def _rubric_band_count(text: str) -> int:
    """Count grade-band columns on a candidate rubric header line."""
    ranges = _BAND_RANGE_TOKEN.findall(text)
    if len(ranges) >= 2:
        return len(ranges)
    au_count = len(au_abbrev_bands_in_line(text))
    named_canonical = len(canonical_named_bands_in_line(text))
    if _TABULAR_SEP.search(text):
        return max(len(ranges), len(_NAMED_BAND_TOKEN.findall(text)), au_count, named_canonical)
    return max(au_count, named_canonical)


def _is_rubric_header(lines: list[str], index: int) -> bool:
    """True when a rubric table opens with a criterion lead and multiple grade-band columns."""
    raw = unmarked_labels(lines[index]).strip()
    if not raw or not _RUBRIC_LEAD.match(raw):
        return False
    if _rubric_band_count(raw) >= 2:
        return True
    if index + 1 < len(lines):
        nxt = unmarked_labels(lines[index + 1]).strip()
        if nxt and (
            len(_BAND_RANGE_TOKEN.findall(f"{raw} {nxt}")) >= 2 or _rubric_band_count(nxt) >= 2
        ):
            return True
    return False


def _heading_reaches_band(lines: list[str], start: int) -> bool:
    """True when a table heading reaches a grade band in its first block."""
    if _text_has_band(lines[start]):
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
        if not stripped.startswith("|") and PLAIN_SECTION_STOP.match(stripped):
            return False
        if stripped.startswith("#") and not _TABLE_HEADING.match(stripped):
            return False
        seen_content = True
        if _text_has_band(stripped):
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
        if (
            index > start
            and stripped.startswith("#")
            and not _TABLE_HEADING.match(stripped)
            and not CONTINUATION_HEAD.match(stripped)
        ):
            break
        if index > start and _RUBRIC_STOP_LABEL.match(stripped):
            break
        if index > start and not stripped.startswith("|") and PLAIN_SECTION_STOP.match(stripped):
            break
        end = index + 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    text = "\n".join(lines[start:end]).strip()
    if not text or not _text_has_band(text):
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
