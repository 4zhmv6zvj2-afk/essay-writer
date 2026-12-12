"""Open a gathered PDF for the citation check.

A .pdf is opened, including a file larger than 2MB. Author, year, and page
are checked against that text. The publication year is the year on that
file's own cite line. A page with no extractable text is recorded
in pdf-read-gaps.json and is not quoted. A gap file from the read chop is
used when it is already there.

The surname comes from the article's own author line when a download cover
or a please-cite token inverts a compound surname. A reference page is a
number the file prints. The PDF viewer index is not a page. An article
number stays in the article-number slot.
"""

from __future__ import annotations

import json
import re
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.research.sources import is_organisation_name
from essay_writer.workspace.durable import replace_bytes, replace_text
from essay_writer.workspace.known_paths import RepoSaveRefused, refuse_repo_write, research_file
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    module_code,
    uploads_dir,
    work_dir,
    workspace_root,
)

PART_LIMIT = 20_000_000
GAPS_NAME = "pdf-read-gaps.json"
MAX_CHOP_PARTS = 64
MAX_STREAM_BYTES = 4 * 1024 * 1024
MAX_DOC_STREAM_BYTES = 16 * 1024 * 1024
MAX_DOC_TEXT_CHARS = 4_000_000
MAX_PDF_PAGES = 512
MAX_PDF_OBJECTS = 50_000
MAX_PDF_STREAMS = 5_000
MAX_BLANK_PAGE_GAPS = 64
MAX_TOTAL_GAPS = 256
MAX_GAPS_FILE_BYTES = 2 * 1024 * 1024

_YEAR = r"1[6-9]\d{2}|20\d{2}"
_WORD = r"[A-Z][A-Za-z'’\-]+"
_NAME = rf"{_WORD}(?:\s+{_WORD})*"
_NAMES = rf"{_NAME}(?:\s+(?:and|&)\s+{_NAME})*"
_INITIALS = r"[A-Z](?:\.\s*[A-Z])*\.?"
_PLEASE = re.compile(
    r"please\s+cite(?:\s+this\s+article)?\s+as:\s*",
    re.IGNORECASE,
)
_PLEASE_CITE = re.compile(
    r"please\s+cite(?:\s+this\s+article)?\s+as:\s*([^\n]+)",
    re.IGNORECASE,
)
_PLEASE_AUTHOR = re.compile(r"^([A-Z][A-Za-z'’\-]+),\s*([A-Z](?:\s*\.?\s*[A-Z])*\.?)")
_SURNAME_FIRST = re.compile(
    r"^([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+)+),\s+([A-Z](?:\.[A-Z])*\.?|[A-Z][A-Za-z.\-]+(?:\s+[A-Z][A-Za-z.\-]+)*)\.?$"
)
_BYLINE = re.compile(r"^([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){1,6})$")
_YEAR_BYLINE = re.compile(rf"^{_NAME}$")
_CITE = re.compile(
    rf"(?<![A-Za-z'’\-])(?P<who>{_NAMES})"
    rf"(?:,\s*(?P<initials>{_INITIALS}))?"
    rf"\s*\((?P<year>{_YEAR})[a-z]?(?P<close>\))?"
    rf"(?P<after>\s*[A-Za-z][A-Za-z'’\-]*)?"
)
_PAREN_YEAR = re.compile(rf"\(({_YEAR})[a-z]?\)?")
_AND = re.compile(r"\s+and\s+|\s*&\s*", re.IGNORECASE)
_DOWNLOAD = re.compile(r"(?i)\b(?:downloaded|download|retrieved)\b")
_VOLUME_YEAR = re.compile(rf"(?<!\d)\d{{1,3}}\s*\((?P<year>{_YEAR})[a-z]?\)")
_LOWER_WORD = re.compile(r"\b[a-z][a-z'’\-]{3,}\b")
_ARTICLE = re.compile(
    r"\barticle\s*(?:number|no\.?)\s*[:.]?\s*([A-Za-z]?\d{3,8})\b",
    re.IGNORECASE,
)
_NARRATIVE_PAGE = re.compile(
    # A joint label ("Smith and Jones") or an et al. label names every
    # author the page check has to look at, not only the last one.
    r"\b([A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+)*"
    r"(?:\s+(?:and|&)\s+[A-Z][A-Za-z'’\-]+)?"
    r"(?:\s+et\s+al\.?)?)\s+\(\s*\d{4}[a-z]?,\s*pp?\.\s*([0-9]+(?:\s*[–-]\s*[0-9]+)?)\)"
)
_YEAR_TOKEN = re.compile(r"^(?:1[6-9]\d{2}|20\d{2})$")
_BRACKET_WITH_YEAR = re.compile(r"\(([^()\n]*\d{4}[^()\n]*)\)")
_PAGE_ITEM = re.compile(r"\s*([^,;()\n]+),\s*(\d{4}[a-z]?),\s*pp?\.\s*(\d+(?:\s*[–-]\s*\d+)?)\s*")
_ET_AL_LABEL = re.compile(r"\s+et\s+al\.?", re.IGNORECASE)
_UNQUOTED = " A page with no extractable text is recorded in pdf-read-gaps.json and is not quoted."

_SURNAME_SPLIT = re.compile(r"([-\u2010\u2011\u2012\u2013'’])")
_SURNAME_ALLOWED = re.compile(r"^[^\W\d_]+(?:[-\u2010\u2011\u2012\u2013'’][^\W\d_]+)*$")
_ROMAN_SUFFIXES = frozenset({"II", "III", "IV", "VI", "VII", "VIII"})
_AUTHOR_CONJ_SPLIT = re.compile(r"(\s+(?:and|&)\s+)", re.IGNORECASE)
_AUTHOR_ET_AL_TAIL = re.compile(r"(\s+et\s+al\.?\s*)$", re.IGNORECASE)


def _fold_author_case(value: str) -> str:
    """Casefold an author token cleanly, removing combining dots from Turkish İ (U+0130)."""
    return value.casefold().replace("i\u0307", "i")


def _lower_tail(text: str) -> str:
    """Lowercase the tail of a surname segment without leaving a stray combining dot."""
    return text.replace("\u0130", "i").lower().replace("i\u0307", "i")


def _is_all_caps_surname_word(word: str) -> bool:
    if not word or word in _ROMAN_SUFFIXES or _SURNAME_ALLOWED.fullmatch(word) is None:
        return False
    letters = [ch for ch in word if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)


def _title_caps_word(word: str) -> str:
    parts = _SURNAME_SPLIT.split(word)
    rendered: list[str] = []
    for part in parts:
        if not part or _SURNAME_SPLIT.fullmatch(part) is not None:
            rendered.append(part)
            continue
        rendered.append(part[0] + _lower_tail(part[1:]))
    return "".join(rendered)


def normalize_personal_surname(surname: str) -> str:
    """Normalize ALL-CAPS personal surname tokens into standard Harvard title case."""
    words = surname.split()
    if not words:
        return surname
    changed = False
    out: list[str] = []
    for word in words:
        if _is_all_caps_surname_word(word):
            out.append(_title_caps_word(word))
            changed = True
        else:
            out.append(word)
    return " ".join(out) if changed else surname


def _is_initial_token(token: str) -> bool:
    if not token:
        return False
    pieces = [piece for piece in re.split(r"[.\-\u2010\u2011\u2012\u2013]+", token) if piece]
    if not pieces:
        return False
    if "." not in token and len(token) > 1:
        return False
    return all(len(piece) == 1 and piece.isalpha() for piece in pieces)


def _is_initial_part(text: str) -> bool:
    words = text.split()
    return bool(words) and all(_is_initial_token(word) for word in words)


def _is_personal_given_token(token: str) -> bool:
    if _is_initial_token(token):
        return True
    return any(ch.islower() for ch in token)


def _multi_word_natural(part: str) -> bool:
    return len(part.split()) >= 2 and not _is_initial_part(part)


def _normalize_natural_person(chunk: str) -> str:
    stripped = chunk.strip()
    if not stripped or is_organisation_name(stripped):
        return chunk
    words = stripped.split()
    if len(words) < 2:
        return chunk
    start = len(words)
    while start > 0 and _is_all_caps_surname_word(words[start - 1]):
        start -= 1
    if start == len(words) or start == 0:
        return chunk
    if not all(_is_personal_given_token(word) for word in words[:start]):
        return chunk
    normalized = words[:start] + [_title_caps_word(word) for word in words[start:]]
    return " ".join(normalized)


def _normalize_inverted_chunk(chunk: str) -> str:
    stripped = chunk.strip()
    if not stripped or is_organisation_name(stripped):
        return chunk
    trailing_comma = stripped.endswith(",")
    body = stripped[:-1].rstrip() if trailing_comma else stripped
    parts = [part.strip() for part in body.split(",") if part.strip()]
    if not parts:
        return chunk
    if len(parts) == 1:
        result = _normalize_natural_person(parts[0])
    elif len(parts) == 2:
        if _multi_word_natural(parts[0]) and _multi_word_natural(parts[1]):
            result = ", ".join(_normalize_natural_person(part) for part in parts)
        elif (
            not is_organisation_name(parts[0])
            and not is_organisation_name(parts[1])
            and (
                _is_initial_part(parts[1])
                or all(_is_personal_given_token(tok) for tok in parts[1].split())
            )
        ):
            result = f"{normalize_personal_surname(parts[0])}, {parts[1]}"
        else:
            return chunk
    elif (
        len(parts) >= 4
        and len(parts) % 2 == 0
        and all(_is_initial_part(parts[index]) for index in range(1, len(parts), 2))
    ):
        updated = list(parts)
        for index in range(0, len(updated), 2):
            if not is_organisation_name(updated[index]):
                updated[index] = normalize_personal_surname(updated[index])
        result = ", ".join(updated)
    else:
        result = ", ".join(_normalize_natural_person(part) for part in parts)
    return f"{result}," if trailing_comma else result


def normalize_author_string(author: str, *, organisation: bool = False) -> str:
    """Normalize ALL-CAPS personal surnames in an author string while preserving organisations."""
    if not isinstance(author, str) or not author.strip() or organisation:
        return author
    stripped = author.strip()
    if is_organisation_name(stripped):
        return author
    suffix = ""
    et_al = _AUTHOR_ET_AL_TAIL.search(stripped)
    if et_al is not None:
        head = stripped[: et_al.start()].strip()
        suffix = et_al.group(1)
    else:
        head = stripped
    if not head:
        return author
    if ";" in head:
        pieces: list[str] = []
        for raw_piece in head.split(";"):
            lead_ws = raw_piece[: len(raw_piece) - len(raw_piece.lstrip())]
            trail_ws = raw_piece[len(raw_piece.rstrip()) :]
            inner = raw_piece.strip()
            norm = normalize_author_string(inner, organisation=False) if inner else ""
            pieces.append(f"{lead_ws}{norm}{trail_ws}")
        return ";".join(pieces) + suffix
    if _AUTHOR_CONJ_SPLIT.search(head):
        tokens = _AUTHOR_CONJ_SPLIT.split(head)
        rendered: list[str] = []
        for index, token in enumerate(tokens):
            if index % 2 == 1:
                rendered.append(token)
            elif "," in token:
                rendered.append(_normalize_inverted_chunk(token))
            else:
                rendered.append(_normalize_natural_person(token))
        return "".join(rendered) + suffix
    if "," in head:
        return _normalize_inverted_chunk(head) + suffix
    return _normalize_natural_person(head) + suffix


def _normalize_source_authors(source: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of source with ALL-CAPS personal author surnames normalized."""
    org = source.get("organisation") is True
    updated = dict(source)
    author = updated.get("author")
    if isinstance(author, str) and author.strip():
        updated["author"] = normalize_author_string(author.strip(), organisation=org)
    records = updated.get("authors")
    if isinstance(records, (list, tuple)) and records:
        normalized_records: list[Any] = []
        for record in records:
            if isinstance(record, str):
                normalized_records.append(normalize_author_string(record.strip(), organisation=org))
            elif isinstance(record, Mapping):
                copied = dict(record)
                if not copied.get("organisation"):
                    family = copied.get("family")
                    given = copied.get("given")
                    if (
                        isinstance(family, str)
                        and family.strip()
                        and isinstance(given, str)
                        and given.strip()
                    ):
                        copied["family"] = normalize_personal_surname(family.strip())
                normalized_records.append(copied)
            else:
                normalized_records.append(record)
        updated["authors"] = normalized_records
    return updated


@dataclass(frozen=True)
class OpenedPaper:
    text: str
    printed_pages: tuple[str, ...]
    article_number: str | None
    author: str | None
    unquoted: bool
    gaps_name: str = GAPS_NAME
    year: str | None = None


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


def _concatenated(data: bytes, *, max_parts: int = MAX_CHOP_PARTS) -> tuple[list[bytes], bool]:
    parts: list[bytes] = []
    start = 0
    overflowed = False
    while start < len(data):
        if len(parts) >= max_parts:
            if data[start:].strip():
                overflowed = True
            break
        eof = data.find(b"%%EOF", start)
        if eof < 0:
            remainder = data[start:]
            if remainder.strip():
                parts.append(remainder)
            break
        end = eof + len(b"%%EOF")
        while end < len(data) and data[end : end + 1] in (b"\n", b"\r", b" "):
            end += 1
        chunk = data[start:end]
        if chunk.strip():
            parts.append(chunk)
        start = end
    return (parts or [data]), overflowed


def _load_gaps(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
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


def record_read_gaps(folder: Path, gaps: list[dict[str, Any]]) -> Path | None:
    """Append missing parts. The later citation pass reads this file."""
    if not gaps:
        return None
    path = folder / GAPS_NAME
    refuse_repo_write(path)
    folder.mkdir(parents=True, exist_ok=True)
    merged: list[dict[str, Any]] = []
    seen: set[tuple[object, ...]] = set()
    for item in [*_load_gaps(path), *gaps]:
        if not isinstance(item, dict):
            continue
        key = _gap_key(item)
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


def chop_pdf(path: Path, *, limit: int = PART_LIMIT) -> dict[str, Any]:
    """Split one on-disk PDF into readable parts of at most `limit` bytes.

    A concatenated PDF becomes one file per readable document that fits.
    A single document larger than the limit stays on disk as itself. The
    span past the limit is a gap, not a broken slice. A truncated body is
    only a gap. PDF bytes are not sent off this machine.
    """
    target = Path(path)
    try:
        data = target.read_bytes()
    except OSError as exc:
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": str(exc),
            "bytes_on_machine": False,
        }
        return {
            "ok": False,
            "bytes_leave_machine": False,
            "parts": [],
            "gaps": [gap],
            "gaps_path": None,
        }
    pieces, overflowed = _concatenated(data, max_parts=MAX_CHOP_PARTS)
    parts: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    single_fit = (
        not overflowed
        and len(pieces) == 1
        and pieces[0] == data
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
    index = 0
    for piece in pieces[:MAX_CHOP_PARTS]:
        index += 1
        if readable_pdf(piece) and len(piece) <= limit:
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / f"part-{index}.pdf"
            replace_bytes(dest, piece)
            parts.append({"name": dest.name, "path": str(dest), "readable": True})
            continue
        if readable_pdf(piece) and len(piece) > limit:
            gaps.append(
                {
                    "source": target.name,
                    "part": index,
                    "reason": "read past 20MB is not a separate readable PDF",
                    "bytes_on_machine": True,
                    "offset": limit,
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
                "offset": 0,
                "length": len(piece),
            }
        )
    if overflowed:
        gaps.append(
            {
                "source": target.name,
                "part": len(pieces) + 1,
                "reason": f"too many PDF parts (over {MAX_CHOP_PARTS})",
                "bytes_on_machine": target.is_file(),
                "offset": 0,
                "length": 0,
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


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _keys(who: str) -> set[str]:
    keys: set[str] = set()
    for part in _AND.split(who.strip()):
        tokens = [token.strip(".,") for token in part.split() if token.strip(".,")]
        if tokens:
            keys.add(tokens[-1].casefold())
    return keys


def _please_body(flat: str) -> str | None:
    """The please-cite citation, stopping before the next sentence."""
    match = _PLEASE.search(flat)
    if match is None:
        return None
    rest = flat[match.end() : match.end() + 220]
    cut = re.search(r"(?<![A-Z])\.\s+", rest)
    if cut:
        rest = rest[: cut.start()]
    return rest


def _year_in(body: str) -> str | None:
    """A parenthetical year. A cut-off PDF string may omit the closing paren."""
    for match in _PAREN_YEAR.finditer(body):
        if match.group(0).endswith(")"):
            return match.group(1)
        if not body[match.end() :].strip():
            return match.group(1)
    return None


def _download_cite(flat: str, start: int) -> bool:
    """True when this year sits in a download or retrieval clause."""
    window = flat[max(0, start - 80) : start]
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if cut >= 0:
        window = window[cut + 2 :]
    return _DOWNLOAD.search(window) is not None


def _header_cites(flat: str) -> list[tuple[set[str], str]]:
    """Author+year cite lines. A lowercase word after the year is a cited work."""
    found: list[tuple[set[str], str]] = []
    for match in _CITE.finditer(flat):
        after = (match.group("after") or "").strip()
        if match.group("close") is None and after:
            continue
        if after and after[0].islower():
            continue
        if _download_cite(flat, match.start()):
            continue
        found.append((_keys(match.group("who")), match.group("year")))
    return found


def _header_volume_year(first_page: str) -> str | None:
    """Volume (year) printed in the page title or header. A download stamp is not one."""
    years: list[str] = []
    lines = [line.strip() for line in first_page.splitlines() if line.strip()]
    if not lines and first_page.strip():
        lines = [first_page.strip()]
    for line in lines[:8]:
        cut = _DOWNLOAD.search(line)
        if cut:
            line = line[: cut.start()]
        if not line.strip() or _LOWER_WORD.search(line):
            continue
        for match in _VOLUME_YEAR.finditer(line):
            years.append(match.group("year"))
    unique = list(dict.fromkeys(years))
    if len(unique) == 1:
        return unique[0]
    return None


def _one_year(cites: list[tuple[set[str], str]], surnames: set[str]) -> str | None:
    if not surnames:
        return None
    years = list(dict.fromkeys(year for keys, year in cites if keys & surnames))
    if len(years) == 1:
        return years[0]
    return None


def _byline_keys(text: str) -> set[str]:
    keys: set[str] = set()
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip().strip(".")
        if not line or _PLEASE.search(line):
            continue
        if _YEAR_BYLINE.match(line) is None:
            continue
        keys.add(line.split()[-1].casefold())
    return keys


def _please_surnames(body: str) -> set[str]:
    match = _PLEASE_AUTHOR.match(body.strip())
    if match is None:
        return set()
    return {match.group(1).casefold()}


def publication_year(first_page: str) -> str | None:
    """Year on this file's own cite line.

    A please-cite line supplies the year when it prints one. Otherwise the
    year is the article author's own author+year on the first page, or the
    year printed beside the volume in the page title or header. A download
    date, a file timestamp, and a year that belongs only to a cited work
    are left off. No year is invented when the page prints none.
    """
    if not isinstance(first_page, str) or not first_page.strip():
        return None
    flat = _flat(first_page)
    body = _please_body(flat)
    if body is not None:
        year = _year_in(body)
        if year:
            return year
        return _one_year(_header_cites(flat), _please_surnames(body))
    cites = _header_cites(flat)
    years = list(dict.fromkeys(year for _names, year in cites))
    if len(years) == 1:
        return years[0]
    if len(years) > 1:
        return _one_year(cites, _byline_keys(first_page))
    return _header_volume_year(first_page)


def citation_year(path: Path, essay_id: str | None = None) -> str | None:
    """Publication year of an opened PDF. File age is not consulted."""
    return open_for_citation(path, essay_id).year


def apply_citation_year(source: dict[str, object], pdf_path: Path | None) -> dict[str, object]:
    """Keep a year only when the opened PDF's own cite line prints it.

    A year taken from the file's modified time is dropped when that cite
    line does not print a year. A cited work's year is not copied onto
    this source. This does not invent a year the page omits.
    """
    updated = dict(source)
    if pdf_path is None:
        return updated
    found = citation_year(pdf_path)
    if found:
        updated["year"] = found
        return updated
    updated.pop("year", None)
    return updated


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


def _objects(data: bytes) -> dict[int, bytes]:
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


def _streams(body: bytes, *, budget: list[int] | None = None) -> list[bytes]:
    chunks: list[bytes] = []
    pos = 0
    size = len(body)
    while pos < size and len(chunks) < MAX_PDF_STREAMS:
        remaining = budget[0] if budget is not None else MAX_DOC_STREAM_BYTES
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
        raw = body[raw_start:end_pos].rstrip(b"\r\n")
        header = body[max(0, start_kw - 200) : start_kw]
        if b"FlateDecode" in header:
            cap = min(MAX_STREAM_BYTES, remaining)
            try:
                decompressor = zlib.decompressobj()
                raw = decompressor.decompress(raw, cap)
            except zlib.error:
                raw = raw[:cap]
            if budget is not None:
                budget[0] = max(0, budget[0] - len(raw))
        chunks.append(raw)
        pos = end_pos + len(b"endstream")
    return chunks


def _paren_text(blob: bytes) -> str:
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
            if byte == 0x5C:  # backslash escape
                cursor += 2
                continue
            if byte == 0x29:  # ')'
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


def _page_texts(data: bytes) -> list[str]:
    objects = _objects(data)
    budget = [MAX_DOC_STREAM_BYTES]
    content_text_cache: dict[int, str] = {}
    matched_pages: list[tuple[int, bytes]] = []
    for number, body in objects.items():
        if re.search(rb"/Type\s*/Page(?!s)\b", body):
            matched_pages.append((number, body))
    if matched_pages:
        matched_pages.sort(key=lambda pair: pair[0])
        matched_pages = matched_pages[:MAX_PDF_PAGES]
        pages: list[str] = []
        total_chars = 0
        for _number, body in matched_pages:
            if total_chars >= MAX_DOC_TEXT_CHARS:
                pages.append("")
                continue
            contents = re.findall(rb"/Contents\s+(\d+)\s+0\s+R", body)
            page_chunks: list[str] = []
            for content_id in contents:
                cid = int(content_id)
                cached = content_text_cache.get(cid)
                if cached is None:
                    content = objects.get(cid)
                    if content is None:
                        continue
                    streams = _streams(content, budget=budget)
                    blob = b"\n".join(streams) if streams else content
                    cached = _paren_text(blob)
                    content_text_cache[cid] = cached
                if cached:
                    page_chunks.append(cached)
                    if sum(len(chunk) for chunk in page_chunks) + total_chars >= MAX_DOC_TEXT_CHARS:
                        break
            if not page_chunks and not contents:
                streams = _streams(body, budget=budget)
                blobs = streams or [body]
                for blob in blobs:
                    chunk = _paren_text(blob)
                    if chunk:
                        page_chunks.append(chunk)
            page_text = "\n".join(page_chunks)
            remaining_chars = MAX_DOC_TEXT_CHARS - total_chars
            if len(page_text) > remaining_chars:
                page_text = page_text[:remaining_chars]
            total_chars += len(page_text)
            pages.append(page_text)
        return pages
    streams = _streams(data, budget=budget)
    blob = b"\n".join(streams) if streams else data
    return [_paren_text(blob)[:MAX_DOC_TEXT_CHARS]]


def _mask_gaps(data: bytes, gaps: list[dict[str, Any]]) -> bytes:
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


_PAGE_OF = re.compile(r"^\s*page\s+(\d{1,4})\s+of\s+\d{1,4}\s*$", re.IGNORECASE)


def _printed_numbers(page_texts: list[str], article_number: str | None) -> tuple[str, ...]:
    found: list[str] = []
    for text in page_texts:
        for line in text.splitlines():
            token = line.strip()
            if not re.fullmatch(r"\d{1,4}", token):
                # A Word export prints its folio as "Page 32 of 40". That
                # leading number is the page the file prints.
                page_of = _PAGE_OF.match(token)
                if page_of is None:
                    continue
                token = page_of.group(1)
            if _YEAR_TOKEN.fullmatch(token):
                continue
            if article_number and token == article_number:
                continue
            found.append(token)
    return tuple(found)


def _initials(tokens: list[str]) -> str:
    rendered: list[str] = []
    for token in tokens:
        chunks = [piece for piece in token.split("-") if piece]
        if len(chunks) > 1:
            rendered.append(".-".join(chunk[0] for chunk in chunks) + ".")
        elif token:
            rendered.append(token[0] + ".")
    return "".join(rendered)


def _please_author(text: str) -> tuple[str, list[str]] | None:
    match = _PLEASE_CITE.search(text)
    if not match:
        return None
    head = _PLEASE_AUTHOR.match(match.group(1).strip())
    if not head:
        return None
    return head.group(1), re.findall(r"[A-Z]", head.group(2))


def _article_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip().strip(".")
        if not line or _PLEASE_CITE.search(line):
            continue
        lines.append(line)
    return lines


def _surname_and_given(text: str) -> tuple[str | None, list[str]]:
    """Surname as the article author line prints it, not the please-cite token."""
    lines = _article_lines(text)
    for line in lines:
        match = _SURNAME_FIRST.match(line)
        if not match:
            continue
        surname = match.group(1).strip()
        if len(surname.split()) < 2:
            continue
        given = [piece for piece in match.group(2).replace(".", " ").split() if piece]
        words = [piece for piece in given if len(piece) > 1]
        return surname, words or given
    bylines = [line for line in lines if _BYLINE.match(line)]
    for line in bylines:
        tokens = line.split()
        if len(tokens) < 3:
            continue
        for size in range(len(tokens) - 1, 1, -1):
            surname = " ".join(tokens[-size:])
            if surname in lines and surname != line:
                return surname, tokens[:-size]
    return None, []


def compound_author(text: str) -> str | None:
    """Harvard author when a please-cite token inverts the author-line surname.

    Fosso Wamba on the author line stays Fosso Wamba. It does not become
    Wamba, S.F. A Western two-initial name is left as printed when the
    author line does not state a longer surname.
    """
    please = _please_author(text)
    if please is None:
        return None
    inverted_surname, inverted_initials = please
    surname, given = _surname_and_given(text)
    if not surname or not given:
        return None
    words = surname.split()
    if len(words) < 2 or words[-1].casefold() != inverted_surname.casefold():
        return None
    given_initials = [token[0].upper() for token in given]
    if inverted_initials[: len(given_initials)] != given_initials:
        return None
    extra = inverted_initials[len(given_initials) :]
    head = words[:-1]
    if [word[0].upper() for word in head] != extra:
        return None
    return f"{normalize_personal_surname(surname)}, {_initials(given)}"


def article_number_in(text: str) -> str | None:
    match = _ARTICLE.search(text)
    if not match:
        return None
    return match.group(1)


def _gap_key(gap: dict[str, Any]) -> tuple[object, ...]:
    return (gap.get("source"), gap.get("part"), gap.get("reason"))


def _can_record_gaps(folder: Path, essay_id: str | None) -> bool:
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


def _record_blank_pages(
    path: Path,
    page_texts: list[str],
    existing: list[dict[str, Any]],
    *,
    essay_id: str | None = None,
) -> list[dict[str, Any]]:
    known = {_gap_key(gap) for gap in existing}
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
        if _gap_key(gap) in known:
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
        if _gap_key(overflow_gap) not in known:
            fresh.append(overflow_gap)
    if fresh and _can_record_gaps(path.parent, essay_id):
        try:
            record_read_gaps(path.parent, fresh)
        except (OSError, RepoSaveRefused):
            from essay_writer.diagnostics.incident import note

            note(
                "pdf-gap-unwritten",
                severity="warn",
                disposition="fallback",
                tool="cite",
                step="read",
            )
    return fresh


def open_for_citation(path: Path, essay_id: str | None = None) -> OpenedPaper:
    """Read one PDF for citation. Size is not a reason to refuse the file."""
    target = Path(path)
    if target.is_symlink():
        return OpenedPaper("", (), None, None, True)
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return OpenedPaper("", (), None, None, True)
        target = allowed
    source_gaps = [gap for gap in load_gaps(target.parent) if gap.get("source") == target.name]
    try:
        data = target.read_bytes()
    except OSError as exc:
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": str(exc),
            "bytes_on_machine": False,
            "quoted": False,
        }
        if _can_record_gaps(target.parent, essay_id):
            try:
                record_read_gaps(target.parent, [gap])
            except (OSError, RepoSaveRefused):
                from essay_writer.diagnostics.incident import note

                note(
                    "pdf-gap-unwritten",
                    severity="warn",
                    disposition="fallback",
                    tool="cite",
                    step="read",
                )
        return OpenedPaper("", (), None, None, True)
    page_texts = _page_texts(_mask_gaps(data, source_gaps))
    text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(text)
    blank = _record_blank_pages(target, page_texts, source_gaps, essay_id=essay_id)
    unquoted = bool(blank or source_gaps)
    first_page = page_texts[0] if page_texts else ""
    return OpenedPaper(
        text,
        _printed_numbers(page_texts, number),
        number,
        compound_author(text),
        unquoted,
        year=publication_year(first_page),
    )


def _valid_essay_ref(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if ESSAY_ID.fullmatch(text) or SEQUENCE_ID.fullmatch(text):
        return text
    return None


def _essay_from_source(source: dict[str, Any]) -> str | None:
    locator = source.get("locator")
    if not isinstance(locator, str):
        return None
    parts = [
        part for part in locator.strip().replace("\\", "/").split("/") if part not in ("", ".")
    ]
    if len(parts) >= 2 and parts[0] in {"uploads", "Essay-writer", "KB1"} and ".." not in parts:
        try:
            code = module_code(parts[1])
        except ValueError:
            return None
        if ESSAY_ID.fullmatch(code):
            return parts[1]
    return None


def pdf_from_source(source: dict[str, Any], essay_id: str | None = None) -> Path | None:
    essay = _valid_essay_ref(essay_id) if essay_id is not None else _essay_from_source(source)
    if not essay:
        return None
    for key in ("locator", "path"):
        raw = source.get(key)
        if not isinstance(raw, str) or not raw.lower().endswith(".pdf"):
            continue
        candidate = Path(raw)
        if not candidate.is_file():
            candidate = workspace_root() / raw.strip().replace("\\", "/")
        if candidate.is_symlink():
            continue
        allowed = research_file(essay, str(candidate))
        if allowed is None or allowed.is_symlink() or not allowed.is_file():
            continue
        return allowed
    return None


def printed_pages_for(
    source: dict[str, Any], essay_id: str | None = None
) -> tuple[str, ...] | None:
    """Printed page numbers, or None when the source is not a PDF."""
    path = pdf_from_source(source, essay_id)
    if path is None:
        return None
    return open_for_citation(path, essay_id or _essay_from_source(source)).printed_pages


def source_by_short_id(
    short_id: str, sources: Sequence[Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """Return the unique source matching ``short_id``, or None if missing or duplicated."""
    if not isinstance(short_id, str) or not short_id.strip():
        return None
    target = short_id.strip()
    matches = [
        source
        for source in sources
        if isinstance(source.get("short_id"), str) and source["short_id"].strip() == target
    ]
    if len(matches) != 1:
        return None
    return matches[0]


def printed_pages_by_id(
    short_id: str,
    sources: Sequence[Mapping[str, Any]],
    essay_id: str | None = None,
    *,
    opened_pages: Mapping[str, Sequence[object]] | None = None,
) -> tuple[str, ...] | None:
    """Printed pages for ``short_id``, checking explicit opened pages then the opened file."""
    key = short_id.strip() if isinstance(short_id, str) else ""
    if not key:
        return None
    if opened_pages is not None and key in opened_pages:
        return tuple(str(page).strip() for page in opened_pages[key] if str(page).strip())
    source = source_by_short_id(key, sources)
    if source is None:
        return None
    opened = printed_pages_for(dict(source), essay_id)
    if opened is not None:
        return opened
    stored = source.get("printed_pages")
    if isinstance(stored, (list, tuple)):
        return tuple(str(page).strip() for page in stored if str(page).strip())
    return ()


def page_printed_for_id(
    short_id: str,
    page: str,
    sources: Sequence[Mapping[str, Any]],
    essay_id: str | None = None,
    *,
    opened_pages: Mapping[str, Sequence[object]] | None = None,
) -> bool:
    """True when ``page`` is printed in the opened file for ``short_id``."""
    if not isinstance(page, str) or not page.strip():
        return False
    token = re.sub(r"\s+", "", page)
    source = source_by_short_id(short_id, sources)
    printed = printed_pages_by_id(short_id, sources, essay_id, opened_pages=opened_pages)
    if printed is None:
        return False
    if printed and page_span_printed(token, printed):
        return True
    if not printed and source is not None and lookup_page_covers(dict(source), token):
        return True
    return False


_PAGE_RANGE = re.compile(r"^\d+\s*[-–—]\s*\d+$")
# A lone printed page line is 1–4 digits. A longer number, or a letter
# plus digits, is an article id that Crossref often puts in the page field.
_ARTICLE_ID = re.compile(r"^(?:[A-Za-z]\d{2,8}|\d{5,8})$")


def page_value_kind(value: str) -> str:
    """Classify a page field: range, article, or page.

    A hyphenated span is a page range. A value that cannot be a lone
    printed page line is an article id. A 1–4 digit value is a page.
    """
    text = value.strip()
    if _PAGE_RANGE.fullmatch(text):
        return "range"
    if _ARTICLE_ID.fullmatch(text):
        return "article"
    return "page"


def page_span_printed(claimed: str, printed: tuple[str, ...]) -> bool:
    """True when every claimed page is in the printed list.

    A hyphen, en dash, or em dash between two numbers is that whole span.
    A comma keeps the named pages only. A page the file does not print is
    not a printed page.
    """
    if not isinstance(claimed, str) or not claimed.strip() or not printed:
        return False
    pieces = re.findall(r"\d+\s*[-–—]\s*\d+|\d+", claimed)
    if not pieces:
        return False
    have = set(printed)
    needed: list[str] = []
    for piece in pieces:
        span = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", piece)
        if span is None:
            needed.append(piece)
            continue
        start = int(span.group(1))
        end = int(span.group(2))
        if end < start or end - start > 2000:
            return False
        needed.extend(str(number) for number in range(start, end + 1))
    return all(number in have for number in needed)


def quote_refusal(quote_missing: bool, opened: OpenedPaper | None) -> str | None:
    if not quote_missing:
        return None
    reason = "quote is not an exact span of the gathered text."
    if opened is not None and opened.unquoted:
        reason += _UNQUOTED
    return reason


def _is_inverted_claim(claimed: str, corrected: str) -> bool:
    if "," not in claimed or "," not in corrected:
        return False
    claim_surname = _fold_author_case(claimed.split(",", 1)[0].strip())
    full = corrected.split(",", 1)[0].strip()
    words = full.split()
    if len(words) < 2:
        return False
    return claim_surname == _fold_author_case(words[-1])


def author_kept(claimed: str, opened: OpenedPaper) -> str | None:
    """Corrected author when the claim is the author line or the inverted token."""
    if not opened.author:
        return None
    if _fold_author_case(claimed) == _fold_author_case(opened.author) or _is_inverted_claim(
        claimed, opened.author
    ):
        return opened.author
    return None


def _pages_marked_lookup(source: dict[str, Any], value: str) -> bool:
    """True when this page value was stored from a matching look-up."""
    provenance = source.get("field_sources")
    if not isinstance(provenance, dict) or provenance.get("pages") != "lookup":
        return False
    current = source.get("pages")
    return isinstance(current, str) and current.strip() == value.strip()


def lookup_page_covers(source: dict[str, Any], claimed: str) -> bool:
    """True when a looked-up page field holds the claimed page.

    A stored page range covers a page inside it. A page the opened file
    prints is checked against the file, not against this look-up.
    """
    provenance = source.get("field_sources")
    if not isinstance(provenance, dict) or provenance.get("pages") != "lookup":
        return False
    stored = source.get("pages")
    if not isinstance(stored, str) or not stored.strip():
        return False
    stored_text = re.sub(r"\s+", "", re.sub(r"^pp?\.\s*", "", stored, flags=re.IGNORECASE))
    claimed_text = re.sub(r"\s+", "", claimed)
    if not stored_text or not claimed_text:
        return False
    if stored_text == claimed_text:
        return True
    span = re.fullmatch(r"(\d+)[-–—](\d+)", stored_text)
    if span is None or not claimed_text.isdigit():
        return False
    return int(span.group(1)) <= int(claimed_text) <= int(span.group(2))


def promote_lookup_article_page(source: dict[str, Any]) -> dict[str, object]:
    """Move a look-up article id out of the page field.

    Crossref sometimes returns that id in `page` when the work has no range.
    It is an article number, not `pp.`. A page range is left as pages.
    """
    pages = source.get("pages")
    if not isinstance(pages, str):
        return source
    text = pages.strip()
    if page_value_kind(text) != "article" or not _pages_marked_lookup(source, text):
        return source
    updated = dict(source)
    updated.pop("pages", None)
    if not updated.get("article_number"):
        updated["article_number"] = text
    return updated


def apply_opened_citation(source: dict[str, Any], essay_id: str | None = None) -> dict[str, object]:
    """Apply the opened PDF to one citation. A missing locator stays blank.

    A look-up page stays when the PDF has no lone printed page lines, and a
    look-up article id is stored as an article number. A page with neither
    of those, and no printed line, stays blank.
    """
    path = pdf_from_source(source, essay_id)
    if path is None:
        return _normalize_source_authors(promote_lookup_article_page(source))
    opened = open_for_citation(path, essay_id or _essay_from_source(source))
    updated = dict(source)
    provenance = updated.get("field_sources")
    lookup_author = isinstance(provenance, dict) and provenance.get("author") == "lookup"
    corrected = opened.author
    claimed = updated.get("author")
    # A missing author stays blank. A look-up author is not replaced from the PDF.
    if (
        not lookup_author
        and isinstance(corrected, str)
        and isinstance(claimed, str)
        and (
            _fold_author_case(claimed.strip()) == _fold_author_case(corrected)
            or _is_inverted_claim(claimed, corrected)
        )
    ):
        updated["author"] = corrected
    pages = updated.get("pages")
    page_text = str(pages).strip() if pages is not None and not isinstance(pages, bool) else ""
    if page_text:
        kind = page_value_kind(page_text)
        looked_up = _pages_marked_lookup(updated, page_text)
        printed_set = set(opened.printed_pages)
        is_isolated_article_id = (
            kind == "page"
            and re.fullmatch(r"\d{4}", page_text) is not None
            and {"1", "2"} <= printed_set
            and str(int(page_text) - 1) not in printed_set
            and str(int(page_text) + 1) not in printed_set
        )
        if is_isolated_article_id:
            updated.pop("pages", None)
            if not updated.get("article_number"):
                updated["article_number"] = page_text
        elif looked_up and kind in {"range", "page"}:
            # A matching look-up keeps its page, including a lone page. A
            # page range stays even when the file prints no page lines.
            updated["pages"] = page_text
        elif not (kind == "article" and looked_up) and not page_span_printed(
            page_text, opened.printed_pages
        ):
            updated.pop("pages", None)
    if opened.article_number:
        updated["article_number"] = opened.article_number
    if opened.year:
        updated["year"] = opened.year
    else:
        updated.pop("year", None)
    return _normalize_source_authors(promote_lookup_article_page(updated))


def _label_names(label: str) -> list[str]:
    """Family names a cite label names, with `et al.` taken off."""
    text = _ET_AL_LABEL.sub("", label)
    return [part.strip() for part in re.split(r"\s+and\s+|\s*&\s*", text) if part.strip()]


def _matches_author(label: str, source: dict[str, Any]) -> bool:
    author = source.get("author")
    if not isinstance(author, str) or not author.strip():
        return False
    surname = _fold_author_case(author.split(",", 1)[0].strip())
    return any(_fold_author_case(name) == surname for name in _label_names(label))


# A short lead-in before the name in a bracket. It is not part of the label.
_LEAD_IN = re.compile(
    r"^(?:see\s+(?:also\s+)?|cf\.?\s+|e\.g\.,?\s+|i\.e\.,?\s+|compare\s+|also\s+)",
    re.IGNORECASE,
)


def _matches_page_label(label: str, source: dict[str, Any]) -> bool:
    """True when the page label names this author, with a lead-in read off."""
    return _matches_author(_LEAD_IN.sub("", label).strip(), source)


def in_text_page_issues(
    sections: list[dict[str, Any]], sources: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """In-text pages only when that author's opened file prints them."""
    issues: list[dict[str, str]] = []
    pdf_sources = [source for source in sources if pdf_from_source(source) is not None]
    if not pdf_sources:
        return issues
    for section in sections:
        body = section.get("body")
        if not isinstance(body, str):
            continue
        found: list[tuple[str, str]] = []
        for bracket in _BRACKET_WITH_YEAR.finditer(body):
            for part in bracket.group(1).split(";"):
                item = _PAGE_ITEM.fullmatch(part)
                if item is not None:
                    found.append((item.group(1), item.group(3)))
        found.extend((match.group(1), match.group(2)) for match in _NARRATIVE_PAGE.finditer(body))
        for label, page in found:
            owners = [source for source in pdf_sources if _matches_page_label(label, source)]
            if not owners:
                continue
            printed_lists = [printed_pages_for(owner) or () for owner in owners]
            token = re.sub(r"\s+", "", page)
            if any(page_span_printed(token, printed) for printed in printed_lists):
                continue
            # A matching look-up supports the page when the opened file
            # prints no page lines of its own. A printed page still wins.
            if any(
                not printed and lookup_page_covers(owner, token)
                for owner, printed in zip(owners, printed_lists, strict=False)
            ):
                continue
            issues.append(
                {
                    "code": "not-in-sources",
                    "reason": (
                        f"In-text page {token} is not printed in the opened file. "
                        "Omit the page. Do not cite the PDF viewer index."
                    ),
                }
            )
    return issues
