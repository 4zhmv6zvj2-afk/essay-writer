"""Files that arrive without a module, and a Word draft edited outside the app.

A supporting document is filed on the module and shared by every sequence.
A changed Word draft is identified, confirmed, then rolled forward onto the
next sequence. The parent sequence stays where it is.

A Word file with no saved research trail is a new essay: say so, treat the
first draft as done, and land on user feedback. Research starts only when
the user asks.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from essay_writer.brief.vision import (
    clean_reading,
    is_photo_name,
    photo_words_path,
    prepare_photo,
)
from essay_writer.citations.textutil import decode_stored_text
from essay_writer.student_voice import say
from essay_writer.word.docx_primitives import (
    MAX_DOCX_TABLE_CELLS,
    MAX_DOCX_TEXT_CHARS,
    open_docx_safe,
    rewrite_docx_token,
    tc_text,
)
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    load_draft,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import refuse_repo_write, replace_text
from essay_writer.workspace.fingerprint import digest, dump, file_sha256
from essay_writer.workspace.paths import (
    BRIEF_NAMES,
    confine,
    essay_dir,
    essay_id_error,
    is_archived,
    kb1_sequence_dir,
    last_saved_path,
    read_last_saved,
    sequence_dir,
    unassigned_dir,
    uploads_dir,
    uploads_root,
    workspace_root,
    write_last_saved,
)
from essay_writer.workspace.projects import (
    SequenceCloneError,
    clone_sequence,
    empty_sequence_state,
    module_sequence_label,
    modules_on_disk,
    parent_tree_pin,
    sequence_id,
    sequence_numbers,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES as _EXCLUDED_LOOSE
from essay_writer.workspace.state import (
    guard_damaged_records,
    load_state,
    save_state,
    state_lock,
)

TOOL = "essay_intake"
GENERIC_LINES = frozenset({"reference list", "references", "bibliography"})
REWRITE_MIN_SHARED = 3
REWRITE_MIN_SCORE = 0.6
_STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "and",
        "or",
        "to",
        "in",
        "for",
        "on",
        "with",
        "from",
        "by",
        "at",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "this",
        "that",
        "it",
        "its",
        "their",
        "these",
        "those",
        "not",
        "but",
    }
)
HONESTY = (
    "No saved research trail for this Word file. "
    "Next steps use an upload, a look-up, or a source card from here. "
    "I won't start research unless you ask. "
    "I'm treating this first draft as done, and the next stage is your feedback."
)
WORD_LIST = (
    "I can't tell which module this Word file belongs to. "
    "Here are the modules. Pick one and I will roll this upload forward onto that module's next sequence. "
    "If none of these is yours, say so and I'll start a new module from this file."
)
FILE_LIST = (
    "I can't tell which module this file belongs to. "
    "Here are the modules. Name one and I'll file it there for every sequence."
)
UNIDENTIFIED_CONFIRM = (
    "I still need the module this file belongs to. "
    "Pick a module and I will roll a Word draft forward onto its next sequence, "
    "or say if you want a new module."
)


_README_NAMES = frozenset({"readme", "readme.md", "readme.txt"})

COLLECT = "essay_files_sort"


def _is_readme(name: str) -> bool:
    return name.casefold() in _README_NAMES


def _loose_files() -> list[Path]:
    found: list[Path] = []
    for root in (uploads_root(), workspace_root() / "Essay-writer"):
        if root.is_symlink() or not root.is_dir():
            continue
        for child in sorted(root.iterdir(), key=lambda item: item.name):
            if (
                child.is_symlink()
                or not child.is_file()
                or child.name.startswith(".")
                or child.name.casefold() in _EXCLUDED_LOOSE
                or _is_readme(child.name)
            ):
                continue
            found.append(child)
    return found


def essay_unassigned_collect(step: str | None = None) -> dict[str, Any]:
    """Preview lists loose files and writes nothing. Save moves them. READMEs stay."""
    phase = phase_refusal(step)
    if phase:
        return phase

    holding = unassigned_dir()
    if holding.is_symlink():
        return refuse(
            "intake",
            "The loose/ folder cannot be a link.",
            next="Replace loose/ with a normal folder inside your workspace, then try again.",
        )
    blocked = guard_write_door(holding)
    if blocked:
        return blocked
    loose = _loose_files()
    pins = [{"name": path.name, "sha256": file_sha256(path)} for path in loose]
    names = [item["name"] for item in pins]
    payload = {"action": "collect", "files": names}
    fingerprint = {"files": pins}
    body: dict[str, Any] = {
        "ok": True,
        "step": step,
        "files": names,
        "folder": "loose",
        "readmes": "stay",
        "wrote": False,
        "stored": False,
    }
    if step == PREVIEW:
        body["digest"] = save_draft("loose", COLLECT, payload, fingerprint)
        body["next"] = say(
            "These loose files will move into loose/. READMEs stay. Nothing moves until you say yes."
        )
        return body
    ready = confirm_ready("loose", COLLECT, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    holding = unassigned_dir()
    holding.mkdir(parents=True, exist_ok=True)
    moved: list[str] = []
    for path in loose:
        if not path.is_file():
            continue
        dest = _unique(holding, path.name)
        shutil.move(str(path), str(dest))
        moved.append(dest.name)
    body["files"] = sorted(moved)
    body["wrote"] = True
    body["stored"] = True
    body["digest"] = ready["digest"]
    consume_draft("loose", COLLECT, payload)
    return body


def _unique(folder: Path, name: str) -> Path:
    candidate = folder / name
    if not candidate.exists() and not candidate.is_symlink():
        return candidate
    stem = Path(name).stem
    suffix = Path(name).suffix
    index = 2
    while True:
        candidate = folder / f"{stem}-{index}{suffix}"
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        index += 1


MAX_INTAKE_TEXT_BYTES = 10 * 1024 * 1024
MAX_INTAKE_PDF_BYTES = 20 * 1024 * 1024
_MAX_INTAKE_HEADINGS = 40
_MAX_INTAKE_HEADING_CHARS = 200
_MAX_INTAKE_REFS = 60
_MAX_INTAKE_REF_CHARS = 300
_BRIEF_SUFFIXES = frozenset({".md", ".txt", ".docx", ".pdf"})
_COURSE_CODE_TOKEN = re.compile(r"^[a-z]{2,6}\d{3,4}(?:[a-z]{2,8})?$")
_BRIEF_EXCLUDED_MEMBERSHIP = (
    ("policy", "brief"),
    ("research", "brief"),
    ("issue", "brief"),
    ("evidence", "brief"),
    ("technical", "brief"),
    ("executive", "brief"),
    ("data", "brief"),
    ("fact", "brief"),
    ("legal", "brief"),
    ("case", "brief"),
    ("amicus", "brief"),
    ("practice", "brief"),
)
_BRIEF_EXCLUDED_ADJACENT = frozenset(
    {
        ("brief", "report"),
        ("brief", "communication"),
        ("brief", "review"),
        ("brief", "history"),
        ("brief", "overview"),
        ("brief", "introduction"),
    }
)
_BRIEF_CONTEXT_TOKENS = frozenset(
    {
        "assignment",
        "assessment",
        "coursework",
        "module",
        "essay",
        "report",
        "diary",
        "journal",
        "dissertation",
        "project",
        "task",
        "cw",
        "cw1",
        "cw2",
    }
)
_BRIEF_ALT_DOC_TOKENS = frozenset(
    {"instructions", "specification", "spec", "guidelines", "prompt", "task"}
)
_BRIEF_HEADER_RE = re.compile(
    r"(?im)(?:^|\b)(?:"
    r"(?:assignment|assessment|coursework|module)\s+brief"
    r"|module\s+(?:code|title)\s*(?::|\t| {2,})"
    r"|module\s*:\s*[A-Z]{2,6}\d{3,4}"
    r"|(?:assessment|assignment)(?:\s+type|\s+title)?\s*(?::|\t| {2,})"
    r"|^\s*(?:genre|format)\s*:\s*(?:essay|report|diary|reflective\s+diary|learning\s+diary|reflective\s+journal)\b"
    r")"
)
_BRIEF_QUESTION_RE = re.compile(
    r"(?im)(?:"
    r"^\s*(?:assignment|essay|report|diary)\s+(?:question|task|ask)\s*:"
    r"|^\s*(?:question|task|aim)\s*:\s*\S"
    r"|^\s*(?:question|task|aim)\s*:\s*$"
    r"|^#{1,3}\s*(?:assignment\s+question|essay\s+question|report\s+question|"
    r"diary\s+task|assignment\s+task|question|task|aim)\s*:?\s*$"
    r")"
)
_BRIEF_WORD_SUBMISSION_RE = re.compile(
    r"(?im)(?:"
    r"\bword\s+(?:count|limit)\s*(?::|\t| {2,}|\n)"
    r"|^#{1,3}\s*word\s+(?:count|limit)\b"
    r"|\bsubmission\s+(?:date|deadline|details)\b"
    r"|\blearning\s+outcomes?\b"
    r"|\bhand[\s-]?in\s+date\b"
    r")"
)
_BRIEF_RUBRIC_RE = re.compile(
    r"(?im)(?:"
    r"^#{0,3}\s*(?:mark\s+scheme|marking\s+(?:criteria|guidelines?|rubric|table)|"
    r"assessment\s+criteria|rubric|section\s+weights?)\b"
    r"|\b(?:1st|first|2:1|2:2|3rd|distinction|merit|pass)\s*\(\s*\d{1,3}\s*[-–]\s*\d{1,3}\s*%?\s*\)"
    r")"
)
_PAPER_DOI_RE = re.compile(
    r"(?i)(?:\bdoi\s*:\s*10\.\d{4,9}/|https?://(?:dx\.)?doi\.org/10\.\d{4,9}/|\b10\.\d{4,9}/[^\s]+)"
)
_PAPER_META_RE = re.compile(
    r"(?im)(?:"
    r"\bcorresponding\s+author\b"
    r"|\bissn\b"
    r"|\bplease\s+cite(?:\s+this\s+article)?\s+as\b"
    r"|\breceived\b[^\n]{0,60}\baccepted\b"
    r"|^\s*working\s+paper\b"
    r")"
)
_PAPER_ABSTRACT_RE = re.compile(r"(?im)^#{0,3}\s*abstract\s*:?\s*$")
_PAPER_REFS_RE = re.compile(r"(?im)^#{0,3}\s*(?:references|reference\s+list|bibliography)\s*:?\s*$")


def _has_module_brief(module: str) -> bool:
    folder = essay_dir(module)
    if not folder.is_dir():
        return False
    return any((folder / name).is_file() for name in BRIEF_NAMES)


def _is_brief_filename(name: str, module: str) -> bool:
    tokens = re.findall(r"[a-z0-9]+", Path(name).stem.casefold())
    if not tokens:
        return False
    token_set = set(tokens)
    for left, right in _BRIEF_EXCLUDED_MEMBERSHIP:
        if left in token_set and right in token_set:
            return False
    for pair in zip(tokens, tokens[1:], strict=False):
        if pair in _BRIEF_EXCLUDED_ADJACENT:
            return False
    if tokens == ["brief"]:
        return True
    if "brief" in token_set:
        if tokens[0] == "brief":
            return True
        folded_module = module.casefold()
        if any(
            token == folded_module
            or token in _BRIEF_CONTEXT_TOKENS
            or _COURSE_CODE_TOKEN.fullmatch(token)
            for token in tokens
        ):
            return True
    if token_set & {"assignment", "assessment", "coursework"} and token_set & _BRIEF_ALT_DOC_TOKENS:
        return True
    return False


def _looks_like_research_paper(text: str) -> bool:
    head = text[:2000]
    if _PAPER_META_RE.search(head) or _PAPER_DOI_RE.search(head):
        return True
    return bool(_PAPER_ABSTRACT_RE.search(text) and _PAPER_REFS_RE.search(text))


def _is_module_brief(path: Path, module: str, text: str) -> bool:
    """True when a loose file is a module assignment brief rather than a research paper."""
    if path.suffix.lower() not in _BRIEF_SUFFIXES:
        return False
    if not text or not text.strip():
        return False
    has_header = bool(_BRIEF_HEADER_RE.search(text))
    has_question = bool(_BRIEF_QUESTION_RE.search(text))
    has_word_sub = bool(_BRIEF_WORD_SUBMISSION_RE.search(text))
    has_rubric = bool(_BRIEF_RUBRIC_RE.search(text))
    marker_count = sum((has_header, has_question, has_word_sub, has_rubric))
    is_paper = _looks_like_research_paper(text)
    if _is_brief_filename(path.name, module):
        return not (is_paper and marker_count < 2)
    if is_paper:
        return False
    return marker_count >= 2 and (has_header or has_question)


def _docx_brief_text_from_doc(document: Any) -> str:
    chunks: list[str] = []
    total_chars = 0
    for paragraph in document.paragraphs:
        line = paragraph.text.strip()
        if not line:
            continue
        chunks.append(line)
        total_chars += len(line) + 1
        if total_chars >= MAX_DOCX_TEXT_CHARS:
            return "\n".join(chunks)[:MAX_DOCX_TEXT_CHARS]
    cells_read = 0
    for table in document.tables:
        tbl = getattr(table, "_tbl", None)
        if tbl is None:
            continue
        table_lines: list[str] = []
        for tr in tbl.tr_lst:
            row_cells: list[str] = []
            seen_row: set[int] = set()
            for tc in tr.tc_lst:
                ident = id(tc)
                if ident in seen_row:
                    continue
                seen_row.add(ident)
                cells_read += 1
                if cells_read > MAX_DOCX_TABLE_CELLS:
                    break
                cell = " ".join(part.strip() for part in tc_text(tc).splitlines() if part.strip())
                if cell:
                    row_cells.append(cell)
            if row_cells:
                table_lines.append("\t".join(row_cells))
            if cells_read > MAX_DOCX_TABLE_CELLS:
                break
        if table_lines:
            if chunks:
                chunks.append("")
            for row_line in table_lines:
                chunks.append(row_line)
                total_chars += len(row_line) + 1
                if total_chars >= MAX_DOCX_TEXT_CHARS:
                    return "\n".join(chunks)[:MAX_DOCX_TEXT_CHARS]
        if cells_read > MAX_DOCX_TABLE_CELLS:
            break
    return "\n".join(chunks)


def _docx_brief_text(path: Path) -> str:
    try:
        document = open_docx_safe(path)
    except (OSError, ValueError):
        return ""
    return _docx_brief_text_from_doc(document)


def _extract_brief_text(path: Path) -> str:
    """Read-only text extraction for supported brief formats (.md, .txt, .docx, .pdf)."""
    try:
        if path.is_symlink() or not path.is_file():
            return ""
    except OSError:
        return ""
    suffix = path.suffix.lower()
    if suffix in {".md", ".txt"}:
        try:
            if path.stat().st_size > MAX_INTAKE_TEXT_BYTES:
                return ""
            raw = decode_stored_text(path.read_bytes())
        except (OSError, UnicodeDecodeError, ValueError):
            return ""
        return raw.replace("\r\n", "\n").replace("\r", "\n")
    if suffix == ".docx":
        return _docx_brief_text(path)
    if suffix == ".pdf":
        from essay_writer.citations import cite_open

        try:
            if path.stat().st_size > MAX_INTAKE_PDF_BYTES:
                return ""
            data = path.read_bytes()
        except OSError:
            return ""
        pages = cite_open.extract_pdf_pages(data)
        cleaned = [page.replace("\r\n", "\n").replace("\r", "\n").strip() for page in pages]
        return "\n\n".join(page for page in cleaned if page)
    return ""


def _docx_parts_from_doc(document: Any) -> tuple[list[str], list[str]]:
    from essay_writer.word.docx_primitives import docx_style_names, paragraph_style_name

    style_names = docx_style_names(document)
    headings: list[str] = []
    paragraphs: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = paragraph_style_name(paragraph, style_names)
        if style.startswith("Heading"):
            headings.append(text)
        paragraphs.append(text)
    return headings, paragraphs


def _docx_parts(path: Path) -> tuple[list[str], list[str]]:
    try:
        document = open_docx_safe(path)
    except (OSError, ValueError):
        return [], []
    return _docx_parts_from_doc(document)


def _extract_docx_once(path: Path) -> tuple[list[str], list[str], str]:
    """Open a .docx file once and extract headings, paragraphs, and brief text."""
    try:
        document = open_docx_safe(path)
    except (OSError, ValueError):
        return [], [], ""
    headings, paragraphs = _docx_parts_from_doc(document)
    brief_text = _docx_brief_text_from_doc(document)
    return headings, paragraphs, brief_text


def _words(paragraphs: list[str]) -> int:
    return sum(len(text.split()) for text in paragraphs)


_NOT_THE_ESSAY = frozenset({"annotation.docx", "download-list.docx"})


def _output_path(module: str, number: int) -> Path | None:
    """The sequence Word file. Annotation and the download list are not that file."""
    folder = sequence_dir(module, number) / "output"
    if not folder.is_dir():
        return None
    named = folder / f"{sequence_id(module, number)}.docx"
    if named.is_file():
        return named
    matches = [path for path in folder.glob("*.docx") if path.name.casefold() not in _NOT_THE_ESSAY]
    if not matches:
        return None
    return sorted(matches)[-1]


def _body_paragraphs(paragraphs: list[str]) -> list[str]:
    """Essay body only. Reference lines and the counted-words cover line are not a match."""
    body: list[str] = []
    in_refs = False
    for text in paragraphs:
        folded = text.casefold().strip()
        if folded in GENERIC_LINES:
            in_refs = True
            continue
        if folded.startswith(("word count", "counted words")):
            continue
        if in_refs:
            continue
        body.append(text)
    return body


def _content_tokens(paragraphs: list[str]) -> set[str]:
    tokens: set[str] = set()
    for text in _body_paragraphs(paragraphs):
        for word in re.findall(r"[a-z0-9]+", text.casefold()):
            if len(word) > 2 and word not in _STOP:
                tokens.add(word)
    return tokens


def _rewrite_score(current: list[str], latest: list[str]) -> float:
    """How much of the shorter body is the same essay, ignoring the cover line and the reference list."""
    left = _content_tokens(current)
    right = _content_tokens(latest)
    if not left or not right:
        return 0.0
    shared = left & right
    if len(shared) < REWRITE_MIN_SHARED:
        return 0.0
    return len(shared) / min(len(left), len(right))


def _is_rewrite(current: list[str], latest: list[str]) -> bool:
    return _rewrite_score(current, latest) >= REWRITE_MIN_SCORE


def _identify(paragraphs: list[str]) -> str | None:
    """The one module whose last-saved Word file this upload rewrites. Ambiguous matches stay unnamed."""
    scores: list[tuple[float, str]] = []
    for module in modules_on_disk():
        if is_archived(module):
            continue
        number = read_last_saved(module)
        if number is None:
            continue
        latest = _output_path(module, number)
        if latest is None:
            continue
        _, latest_paragraphs = _docx_parts(latest)
        scores.append((_rewrite_score(paragraphs, latest_paragraphs), module))
    scores.sort(reverse=True)
    if not scores or scores[0][0] < REWRITE_MIN_SCORE:
        return None
    if len(scores) > 1 and scores[1][0] >= REWRITE_MIN_SCORE:
        return None
    return scores[0][1]


def _sources(state: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    research = state.get("research") or {}
    if not isinstance(research, dict):
        return found
    for depth in ("full", "summary"):
        record = research.get(depth)
        if isinstance(record, dict) and isinstance(record.get("sources"), list):
            for source in record["sources"]:
                if isinstance(source, dict):
                    found.append(source)
    return found


def _research_trail(state: dict[str, Any]) -> bool:
    research = state.get("research") or {}
    if not isinstance(research, dict):
        return False
    for depth in ("full", "summary"):
        record = research.get(depth)
        if isinstance(record, dict) and record:
            return True
    return False


def _reference_lines(paragraphs: list[str]) -> list[str]:
    lines: list[str] = []
    seen = False
    for text in paragraphs:
        if text in {"Reference List", "References"}:
            seen = True
            continue
        if seen:
            lines.append(text)
    return lines


def _title_usable(source: dict[str, Any], title: str) -> bool:
    """A title match is a gathered identity. A surname, or a title that is only a surname, is not."""
    if source.get("gathered") is False:
        return False
    origin = source.get("origin")
    if origin in {"sample", "samples", "reference-list"}:
        return False
    if len(title) < 8 or " " not in title:
        return False
    authors = source.get("authors")
    if isinstance(authors, list):
        names = {author.casefold().strip() for author in authors if isinstance(author, str)}
        if title.casefold() in names:
            return False
    return True


def _match_references(
    lines: list[str], sources: list[dict[str, Any]]
) -> tuple[list[dict[str, str]], list[str]]:
    """Link a reference line only when its title is a gathered source. Surnames stay unresolved."""
    matched: list[dict[str, str]] = []
    unresolved: list[str] = []
    for line in lines:
        lowered = line.casefold()
        hit: str | None = None
        for source in sources:
            title = source.get("title")
            if not isinstance(title, str):
                continue
            title = title.strip()
            if not _title_usable(source, title):
                continue
            if title.casefold() in lowered:
                hit = str(source.get("id") or title)
                break
        if hit:
            matched.append({"line": line, "source_id": hit})
        else:
            unresolved.append(line)
    return matched, unresolved


def _summary(
    module: str | None,
    number: int | None,
    headings: list[str],
    paragraphs: list[str],
    latest_headings: list[str],
    latest_paragraphs: list[str],
    current_hash: str,
    latest_path: Path | None,
) -> dict[str, Any]:
    latest_hash = file_sha256(latest_path) if latest_path and latest_path.is_file() else None
    same = latest_hash is not None and latest_hash == current_hash
    headings_added = [
        item[:_MAX_INTAKE_HEADING_CHARS]
        for item in [h for h in headings if h not in latest_headings][:_MAX_INTAKE_HEADINGS]
    ]
    headings_removed = [
        item[:_MAX_INTAKE_HEADING_CHARS]
        for item in [h for h in latest_headings if h not in headings][:_MAX_INTAKE_HEADINGS]
    ]
    return {
        "module": module,
        "latest": sequence_id(module, number) if module and number else None,
        "current_words": _words(paragraphs),
        "latest_words": _words(latest_paragraphs) if latest_paragraphs else None,
        "headings_added": headings_added,
        "headings_removed": headings_removed,
        "same_file": same,
        "latest_sha256": latest_hash,
    }


def _extract_intake_content(path: Path) -> tuple[list[str], list[str], str]:
    """Single-pass extraction of headings, paragraphs, and raw brief text."""
    suffix = path.suffix.lower()
    if suffix == ".docx":
        return _extract_docx_once(path)
    if suffix in {".md", ".txt", ".csv"}:
        try:
            if path.is_symlink() or path.stat().st_size > MAX_INTAKE_TEXT_BYTES:
                return [], [], ""
            raw = decode_stored_text(path.read_bytes())
        except (OSError, UnicodeDecodeError, ValueError):
            return [], [], ""
        normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
        paragraphs = [line.strip() for line in normalized.splitlines() if line.strip()]
        return [], paragraphs, normalized
    if suffix == ".pdf":
        text = _extract_brief_text(path)
        if not text:
            return [], [], ""
        paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
        return [], paragraphs, text
    return [], [], ""


def _text_paragraphs(path: Path) -> tuple[list[str], list[str]]:
    """Headings and paragraphs. Markdown, text, and PDF count the same way as Word."""
    headings, paragraphs, _text = _extract_intake_content(path)
    return headings, paragraphs


def _against_module(
    path: Path,
    module: str,
    *,
    pre_extracted: tuple[list[str], list[str], str] | None = None,
) -> dict[str, Any]:
    headings, paragraphs, extracted_text = (
        pre_extracted if pre_extracted is not None else _extract_intake_content(path)
    )
    number = read_last_saved(module)
    latest_headings: list[str] = []
    latest_paragraphs: list[str] = []
    latest_path = _output_path(module, number) if number else None
    if latest_path is not None and path.suffix.lower() == ".docx":
        latest_headings, latest_paragraphs = _docx_parts(latest_path)
    brief_target: str | None = None
    brief_text: str | None = None
    keep_original_upload = False
    if path.name.lower() in BRIEF_NAMES:
        kind = "brief"
        brief_target = path.name
    elif path.suffix.lower() == ".docx" and _is_rewrite(paragraphs, latest_paragraphs):
        kind = "output"
    elif path.suffix.lower() in _BRIEF_SUFFIXES and not _has_module_brief(module):
        if _is_module_brief(path, module, extracted_text):
            kind = "brief"
            brief_target = "brief.md"
            brief_text = extracted_text if extracted_text.endswith("\n") else extracted_text + "\n"
            keep_original_upload = path.suffix.lower() in {".docx", ".pdf"}
        else:
            kind = "supporting"
    else:
        kind = "supporting"
    sha = file_sha256(path)
    summary = _summary(
        module,
        number,
        headings,
        paragraphs,
        latest_headings,
        latest_paragraphs,
        sha,
        latest_path,
    )
    return {
        "kind": kind,
        "summary": summary,
        "sha256": sha,
        "paragraphs": paragraphs,
        "latest_path": latest_path,
        "brief_target": brief_target,
        "brief_text": brief_text,
        "keep_original_upload": keep_original_upload,
    }


def _module_rows() -> list[dict[str, str]]:
    """Continue's modules, with the sequence id left off. An upload does not ask for a sequence."""
    rows: list[dict[str, str]] = []
    for module in modules_on_disk():
        if is_archived(module):
            continue
        saved = read_last_saved(module)
        rows.append({"essay_id": module_sequence_label(module, saved)})
    return rows


def _module_list(path: Path, confirm_phase: str, *, word: bool) -> dict[str, Any]:
    return {
        "ok": True,
        "name": path.name,
        "identified": False,
        "sequence_pick": False,
        "rows": _module_rows(),
        "kind": None,
        "module": None,
        "step": confirm_phase,
        "wrote": False,
        "stored": False,
        "sha256": file_sha256(path),
        "research_started": False,
        "next": say(WORD_LIST if word else FILE_LIST),
    }


def _roll_target(module: str) -> tuple[int | None, int] | str:
    parent = read_last_saved(module)
    numbers = sequence_numbers(module)
    if numbers and parent is None:
        return (
            f"I don't know which sequence of {module} was saved last. "
            "Name it with a new sequence, or say if this Word file is a new module. "
            "I won't guess from the highest folder number."
        )
    child = 1 if not numbers else max(numbers) + 1
    return parent, child


def _fresh_child(module: str) -> int:
    numbers = sequence_numbers(module)
    return 1 if not numbers else max(numbers) + 1


def _mark_feedback(state: dict[str, Any]) -> None:
    state["user_feedback"] = True
    state["first_draft"] = "done"
    state["research_on_request"] = True


def _apply_uploaded_word_state(
    state: dict[str, Any],
    module: str,
    child: int,
    child_id: str,
    dest: Path,
    paragraphs: list[str],
    reason: str,
) -> None:
    matched, unresolved = _match_references(_reference_lines(paragraphs), _sources(state))
    word = state.get("word")
    if not isinstance(word, dict):
        word = {}
    word["upload"] = {
        "path": f"Essay-writer/{module}/versions/{child}/output/{child_id}.docx",
        "sha256": file_sha256(dest),
        "source": reason,
    }
    state["word"] = word
    state["reference_index"] = matched
    state["unresolved_references"] = unresolved
    state["branch_reason"] = reason
    if not _research_trail(state):
        _mark_feedback(state)


def _restore_last_saved(module: str, previous: int | None) -> None:
    if previous is not None:
        try:
            write_last_saved(module, previous)
        except OSError:
            pass
    else:
        marker = last_saved_path(module)
        if not marker.is_symlink() and marker.is_file():
            marker.unlink(missing_ok=True)


def _atomic_move_file(src: Path, dest: Path) -> None:
    """Copy src to a sibling temp file, fsync, atomically replace dest, then unlink src."""
    refuse_repo_write(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            with src.open("rb") as reader:
                shutil.copyfileobj(reader, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    src.unlink()


def _invalidate_stale_marking_table(module_folder: Path) -> None:
    """Remove any extracted marking-table.md beside a newly filed/replaced brief."""
    stale = module_folder / "marking-table.md"
    if not stale.is_symlink() and stale.is_file():
        stale.unlink(missing_ok=True)


def _place_word(
    module: str,
    child: int,
    path: Path,
    paragraphs: list[str],
    *,
    parent_number: int | None,
    reason: str,
) -> dict[str, Any] | tuple[dict[str, Any], Path]:
    child_id = sequence_id(module, child)
    if parent_number is None:
        folder = sequence_dir(module, child)
        if folder.exists():
            return refuse(
                "version",
                f"{child_id} already exists. Preview again.",
                next="Ask me to preview filing this Word draft again, then save.",
            )
        dest = folder / "output" / f"{child_id}.docx"
        try:
            dest.parent.mkdir(parents=True)
            shutil.copy2(path, dest)
            state = empty_sequence_state(module, child, parent=None, reason=reason)
            _apply_uploaded_word_state(state, module, child, child_id, dest, paragraphs, reason)
            save_state(child_id, state)
        except Exception:
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
            return refuse(
                "version",
                "I couldn't finish the new sequence, so I didn't keep a partial copy. "
                "Say if you want me to try again.",
                next="Ask me to preview and save this Word draft again.",
            )
        path.unlink()
        return state, dest
    previous_last = read_last_saved(module)
    kb1_target = kb1_sequence_dir(module, child)
    kb1_existed = kb1_target.exists()
    try:
        clone_sequence(module, parent_number, child, reason=reason)
    except FileExistsError:
        return refuse(
            "version",
            f"{child_id} already exists. Preview again.",
            next="Ask me to preview filing this Word draft again, then save.",
        )
    except SequenceCloneError:
        return refuse(
            "version",
            "I couldn't finish the new sequence, so I didn't keep a partial copy. "
            "Say if you want me to try again.",
            next="Ask me to preview and save this Word draft again.",
        )
    target = sequence_dir(module, child)
    dest = target / "output" / f"{child_id}.docx"
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        rewrite_docx_token(dest, sequence_id(module, parent_number), child_id)
        rewrite_docx_token(dest, f"versions/{parent_number}", f"versions/{child}")
        with state_lock(child_id):
            state = load_state(child_id)
            _apply_uploaded_word_state(state, module, child, child_id, dest, paragraphs, reason)
            save_state(child_id, state)
    except Exception:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        if not kb1_existed and kb1_target.exists():
            shutil.rmtree(kb1_target, ignore_errors=True)
        _restore_last_saved(module, previous_last)
        return refuse(
            "version",
            "I couldn't finish the new sequence, so I didn't keep a partial copy. "
            "Say if you want me to try again.",
            next="Ask me to preview and save this Word draft again.",
        )
    path.unlink()
    return state, dest


def _unchanged(
    module: str, path: Path, confirm_phase: str, summary: dict[str, Any], sha: str
) -> dict[str, Any]:
    payload = {
        "name": path.name,
        "module": module,
        "kind": "output",
        "sha256": sha,
        "unchanged": True,
    }
    fingerprint = {
        "sha256": sha,
        "versions": [sequence_id(module, number) for number in sequence_numbers(module)],
        "kind": "output",
        "latest_docx": summary.get("latest_sha256"),
        "unchanged": True,
    }
    latest = read_last_saved(module)
    body = {
        "ok": True,
        "name": path.name,
        "kind": "output",
        "module": module,
        "essay_id": module_sequence_label(module, latest),
        "summary": summary,
        "step": confirm_phase,
        "wrote": False,
        "stored": False,
        "sha256": sha,
        "sequence_pick": False,
        "unchanged": True,
        "stays": "loose",
        "research_started": False,
        "next": say(
            f"This Word file matches the latest output of "
            f"{module_sequence_label(module, read_last_saved(module))}. "
            "It stays in loose/. I left every sequence as it is. Nothing was written."
        ),
    }
    if confirm_phase == PREVIEW:
        body["digest"] = save_draft(module, TOOL, payload, fingerprint)
        return body
    record = load_draft(module, TOOL, payload)
    if record is not None and dump(record.get("fingerprint")) != dump(fingerprint):
        return refuse(
            "preview",
            "The latest Word file changed after the draft. Fresh preview required.",
            digest=digest(payload),
            next="Ask me to show this step again, then save.",
        )
    return body


def _draft_body(
    path: Path,
    module: str,
    confirm_phase: str,
    kind: str,
    summary: dict[str, Any],
    sha: str,
    child_id: str | None,
    *,
    identified: bool,
    next_text: str,
    create: bool,
) -> dict[str, Any]:
    from essay_writer.workspace.projects import strip_duplicate_card_ids

    body = {
        "ok": True,
        "name": path.name,
        "kind": kind,
        "module": module,
        "essay_id": module_sequence_label(module, sequence=child_id),
        "summary": summary,
        "step": confirm_phase,
        "wrote": False,
        "stored": False,
        "sha256": sha,
        "version_id": child_id,
        "sequence_pick": False,
        "identified": identified,
        "new_from_word": create,
        "research_started": False,
        "next": say(next_text),
    }
    if summary.get("headings_added") or summary.get("headings_removed"):
        from essay_writer.stages.stage_llm import UNTRUSTED_FENCE

        body["untrusted"] = True
        body["untrusted_notice"] = UNTRUSTED_FENCE
    return strip_duplicate_card_ids(body)


def _photo_pair(folder: Path, name: str) -> tuple[Path, Path]:
    """Image and sidecar names that are both free. The sidecar is image name + .txt."""
    candidate = folder / name
    text = photo_words_path(candidate)
    if (
        not candidate.exists()
        and not candidate.is_symlink()
        and not text.exists()
        and not text.is_symlink()
    ):
        return candidate, text
    stem = Path(name).stem
    suffix = Path(name).suffix
    index = 2
    while True:
        candidate = folder / f"{stem}-{index}{suffix}"
        text = photo_words_path(candidate)
        if (
            not candidate.exists()
            and not candidate.is_symlink()
            and not text.exists()
            and not text.is_symlink()
        ):
            return candidate, text
        index += 1


def _place_photo(module: str, path: Path, text: str) -> tuple[Path, Path]:
    folder = uploads_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    dest, text_path = _photo_pair(folder, path.name)
    shutil.move(str(path), str(dest))
    try:
        replace_text(text_path, text + "\n")
    except OSError:
        try:
            shutil.move(str(dest), str(path))
        except OSError:
            pass
        raise
    return dest, text_path


def _file_photo(
    path: Path,
    confirm_phase: str,
    module: str | None,
    reading: object,
    *,
    create: bool,
    roll_forward: bool,
) -> dict[str, Any]:
    """Show a photo to the model, then file the words it reads."""
    prepared = prepare_photo(path)
    if prepared.get("ok") is not True:
        return refuse(
            "intake",
            str(prepared.get("reason")),
            next="Upload a clear PNG, JPEG, GIF, or WEBP photo into loose/ and try again.",
        )
    if create or roll_forward:
        return refuse(
            "intake",
            "This is a photo, not a Word draft. Name the module and I'll file the words for every sequence.",
            next="Name the module to file this photo on, without starting a new module or rolling forward a Word draft.",
        )
    from essay_writer.stages.stage_llm import UNTRUSTED_FENCE

    if module is None:
        if confirm_phase == SAVE:
            return refuse(
                "intake",
                UNIDENTIFIED_CONFIRM,
                next="Name the module this photo belongs to, then ask me to preview it.",
            )
        body = _module_list(path, confirm_phase, word=False)
        body["kind"] = "photo"
        body["needs_reading"] = True
        body["media_type"] = prepared["media_type"]
        body["prompt"] = prepared["prompt"]
        body["show_image"] = prepared["show_image"]
        body["source"] = prepared["source"]
        body["untrusted"] = True
        body["untrusted_notice"] = UNTRUSTED_FENCE
        body["next"] = say(
            "I can't tell which module this photo belongs to. "
            "Here are the modules. Name one and I'll read the photo and file the words there."
        )
        return body
    error = essay_id_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Send a standard module code such as CS101 or URB7010.",
        )
    if is_archived(module):
        return refuse(
            "intake",
            f"{module} is archived. Unarchive it before filing this document.",
            next=f"Unarchive {module} first, or name an active module to file this photo on.",
        )
    text, problem = clean_reading(reading)
    if problem:
        return refuse(
            "intake",
            problem,
            next="Send the visible words from the photo as plain text, or upload a clearer photo.",
        )
    shown = {
        "media_type": prepared["media_type"],
        "prompt": prepared["prompt"],
        "show_image": prepared["show_image"],
        "source": prepared["source"],
    }
    if text is None:
        if confirm_phase == SAVE:
            return refuse(
                "intake",
                "Show the words from this photo first. Nothing was filed.",
                next="Ask me to read the photo and show the words first, then save.",
            )
        return {
            "ok": True,
            "name": path.name,
            "kind": "photo",
            "module": module,
            "needs_reading": True,
            "step": confirm_phase,
            "wrote": False,
            "stored": False,
            "sha256": prepared["sha256"],
            "bytes": prepared["bytes"],
            "sequence_pick": False,
            "research_started": False,
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
            "next": say(
                f"I'll read the words in this photo and show them before filing them with {module}. "
                "Nothing is written yet."
            ),
            **shown,
        }
    sha = prepared["sha256"]
    payload = {
        "name": path.name,
        "module": module,
        "kind": "photo",
        "sha256": sha,
        "reading": text,
        "create": False,
        "rollForward": False,
    }
    fingerprint = {
        "sha256": sha,
        "versions": [sequence_id(module, number) for number in sequence_numbers(module)],
        "kind": "photo",
        "reading": text,
    }
    body = {
        "ok": True,
        "name": path.name,
        "kind": "photo",
        "module": module,
        "needs_reading": False,
        "reading": text,
        "untrusted": True,
        "untrusted_notice": UNTRUSTED_FENCE,
        "step": confirm_phase,
        "wrote": False,
        "stored": False,
        "sha256": sha,
        "sequence_pick": False,
        "identified": False,
        "research_started": False,
        "next": say(
            "These are the words I read in the photo. "
            f"Say yes and I'll file the photo and these words with {module} for every sequence. "
            "Nothing is written until then."
        ),
        **shown,
    }
    if confirm_phase == PREVIEW:
        essay_dir(module).mkdir(parents=True, exist_ok=True)
        body["digest"] = save_draft(module, TOOL, payload, fingerprint)
        return body
    ready = confirm_ready(module, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    try:
        dest, text_path = _place_photo(module, path, text)
    except OSError:
        return refuse(
            "intake",
            "I couldn't file this photo. It is still waiting, and nothing was saved.",
            next="Ask me to file the photo again.",
        )
    body["wrote"] = True
    body["stored"] = True
    body["path"] = f"uploads/{module}/{dest.name}"
    body["text_path"] = f"uploads/{module}/{text_path.name}"
    body["digest"] = ready["digest"]
    body.pop("show_image", None)
    body["next"] = say(
        f"I've filed this photo and the words from it on {module} for every sequence."
    )
    consume_draft(module, TOOL, payload)
    return body


@guard_damaged_records
def essay_intake(
    name: str,
    step: str | None = None,
    module: str | None = None,
    create: bool = False,
    rollForward: bool = False,
    reading: str | None = None,
) -> dict[str, Any]:
    """File one loose document.

    A Word draft is identified, then previewed, then saved and rolled onto the next
    sequence. If it cannot be identified, the reply is the module list and
    the user picks a module. create=True starts a new module from the file.

    A photo is shown to the model. Save files the photo and the words
    the model read from it.
    """
    phase = phase_refusal(step)
    if phase:
        return phase
    confirm_phase = step if isinstance(step, str) else ""

    holding = unassigned_dir()
    if holding.is_symlink():
        return refuse(
            "intake",
            "The loose/ folder cannot be a link.",
            next="Replace loose/ with a normal folder inside your workspace, then try again.",
        )
    targets = [holding]
    if isinstance(module, str) and module.strip() and essay_id_error(module) is None:
        targets.append(uploads_dir(module))
        targets.append(essay_dir(module))
    blocked = guard_write_door(*targets)
    if blocked:
        return blocked
    if create and rollForward:
        return refuse(
            "intake",
            "Say whether this is a new module or a roll-forward onto a module you already have.",
            next="Choose either a new module or a roll-forward onto an existing module, then try again.",
        )
    if create is not True and create:
        return refuse("intake", "create is yes or no.", next="Send create as yes or no.")
    if rollForward is not True and rollForward:
        return refuse("intake", "rollForward is yes or no.", next="Send rollForward as yes or no.")
    try:
        path = confine(unassigned_dir(), name)
    except ValueError as exc:
        return refuse(
            "intake",
            str(exc),
            next="Use a plain filename inside loose/, then try again.",
        )
    if not path.is_file():
        return refuse(
            "intake",
            f"{name} is not in loose/.",
            next="Check the filename in loose/ or move the file into loose/ first, then try again.",
        )
    if is_photo_name(path.name):
        return _file_photo(
            path,
            confirm_phase,
            module,
            reading,
            create=bool(create),
            roll_forward=bool(rollForward),
        )
    if create:
        return _new_from_word(path, confirm_phase, module)
    if rollForward and module is None:
        return refuse(
            "intake",
            "Name the module. I roll this forward onto that module's next sequence.",
            next="Name the module code to roll this Word draft forward onto, then try again.",
        )
    if rollForward and path.suffix.lower() != ".docx":
        return refuse(
            "intake",
            "That file isn't a Word draft, so I can't roll it forward. "
            "Name the module if you want it filed for every sequence.",
            next="Name the module without rolling forward to file this document for every sequence.",
        )

    identified = False
    pre_extracted: tuple[list[str], list[str], str] | None = None
    if module is None:
        if path.suffix.lower() != ".docx":
            if confirm_phase == SAVE:
                return refuse(
                    "intake",
                    UNIDENTIFIED_CONFIRM,
                    next="Name the module this file belongs to, then ask me to preview it.",
                )
            return _module_list(path, confirm_phase, word=False)
        pre_extracted = _extract_intake_content(path)
        found = _identify(pre_extracted[1])
        if found is None:
            if confirm_phase == SAVE:
                return refuse(
                    "intake",
                    UNIDENTIFIED_CONFIRM,
                    next="Pick a module to roll this Word draft onto, or name a new module, then ask me to preview it.",
                )
            return _module_list(path, confirm_phase, word=True)
        module = found
        identified = True

    error = essay_id_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Send a standard module code such as CS101 or URB7010.",
        )
    if is_archived(module):
        return refuse(
            "intake",
            f"{module} is archived. Unarchive it before filing this document.",
            next=f"Unarchive {module} first, or name an active module to file this document on.",
        )

    classified = _against_module(path, module, pre_extracted=pre_extracted)
    summary = classified["summary"]
    if path.suffix.lower() == ".docx" and summary.get("same_file"):
        return _unchanged(module, path, confirm_phase, summary, classified["sha256"])
    if path.suffix.lower() == ".docx" and (rollForward or identified):
        classified["kind"] = "output"
    return _file_named(
        path,
        confirm_phase,
        module,
        classified,
        identified=identified,
        create=False,
        roll_forward=bool(rollForward),
    )


def _new_from_word(path: Path, confirm_phase: str, module: str | None) -> dict[str, Any]:
    if not isinstance(module, str):
        return refuse(
            "intake",
            "Name the module code for the new essay, such as MOD1008AA.",
            next="Send a standard module code such as CS101 or URB7010 to start the new essay.",
        )
    error = essay_id_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Send a standard module code such as CS101 or URB7010.",
        )
    if is_archived(module):
        return refuse(
            "intake",
            f"{module} is archived. Unarchive it before filing this document.",
            next=f"Unarchive {module} first, or name an active module code for the new essay.",
        )
    if path.suffix.lower() != ".docx":
        return refuse(
            "intake",
            "A new essay from Word needs a Word file. Name the module if you want this one filed for every sequence.",
            next="Use a Word (.docx) file to start a new essay, or file this document on the module without starting a new essay.",
        )
    headings, paragraphs = _docx_parts(path)
    child = _fresh_child(module)
    child_id = sequence_id(module, child)
    sha = file_sha256(path)
    summary = _summary(module, None, headings, paragraphs, [], [], sha, None)
    kind = "output"
    next_text = f"{HONESTY} This will start {child_id}. Say yes and I'll file the Word draft there. Nothing is written until then."
    return _file_named(
        path,
        confirm_phase,
        module,
        {"kind": kind, "summary": summary, "paragraphs": paragraphs},
        identified=False,
        create=True,
        roll_forward=False,
        next_text=next_text,
        child=child,
    )


def _file_named(
    path: Path,
    confirm_phase: str,
    module: str,
    classified: dict[str, Any],
    *,
    identified: bool,
    create: bool,
    roll_forward: bool,
    next_text: str | None = None,
    child: int | None = None,
) -> dict[str, Any]:
    kind = classified["kind"]
    summary = classified["summary"]
    sha = file_sha256(path)
    if create:
        parent: int | None = None
        if child is None:
            child = _fresh_child(module)
    elif kind == "output":
        target = _roll_target(module)
        if isinstance(target, str):
            return refuse(
                "intake",
                target,
                next=f"Start a new sequence on {module}, or say if this Word file should start a new module.",
            )
        parent, child = target
    else:
        parent, child = None, None
    child_id = sequence_id(module, child) if child else None
    parent_id = sequence_id(module, parent) if parent else None
    parent_has_trail = bool(parent_id and _research_trail(load_state(parent_id)))
    brief_target = classified.get("brief_target") or path.name
    if next_text is None:
        if kind == "brief":
            next_text = (
                f"I'll file this as the brief for {module}. "
                "Say yes and I'll move it. Nothing is written until then."
            )
        elif kind == "supporting":
            next_text = (
                f"I'll file this on {module} so every sequence can use it. "
                "Say yes and I'll move it. Nothing is written until then."
            )
        elif parent_has_trail:
            next_text = (
                f"This Word file belongs with {module}. "
                f"I'll leave {parent_id} as it is and roll forward onto {child_id}. "
                "Say yes and I'll do that. Nothing is written until then."
            )
        else:
            next_text = (
                f"{HONESTY} This will start {child_id}. "
                "Say yes and I'll file the Word draft there. Nothing is written until then."
            )
    payload = {
        "name": path.name,
        "module": module,
        "kind": kind,
        "sha256": sha,
        "version_id": child_id,
        "create": create,
        "rollForward": roll_forward,
    }
    latest_path = classified.get("latest_path")
    if not isinstance(latest_path, Path) and parent is not None:
        latest_path = _output_path(module, parent)
    latest_sha = (
        file_sha256(latest_path)
        if isinstance(latest_path, Path) and latest_path.is_file()
        else None
    )
    fingerprint = {
        "sha256": sha,
        "versions": [sequence_id(module, number) for number in sequence_numbers(module)],
        "kind": kind,
        "latest_docx": latest_sha,
        "parent_tree": parent_tree_pin(module, parent) if parent is not None else [],
    }
    if kind == "brief":
        fingerprint["brief_target"] = brief_target
        module_folder = essay_dir(module)
        target_brief = module_folder / str(brief_target)
        fingerprint["brief_sha256"] = (
            file_sha256(target_brief)
            if target_brief.is_file() and not target_brief.is_symlink()
            else ("symlink" if target_brief.is_symlink() else None)
        )
        fingerprint["existing_briefs"] = {
            name: (
                "symlink"
                if (module_folder / name).is_symlink()
                else file_sha256(module_folder / name)
            )
            for name in sorted(BRIEF_NAMES)
            if (module_folder / name).is_symlink() or (module_folder / name).is_file()
        }
    body = _draft_body(
        path,
        module,
        confirm_phase,
        kind,
        summary,
        sha,
        child_id,
        identified=identified,
        next_text=next_text,
        create=create,
    )
    if kind not in {"supporting", "brief"} and not parent_has_trail:
        body["stage"] = "user-feedback"
        body["first_draft"] = "done"
    if confirm_phase == PREVIEW:
        essay_dir(module).mkdir(parents=True, exist_ok=True)
        body["digest"] = save_draft(module, TOOL, payload, fingerprint)
        return body
    ready = confirm_ready(module, TOOL, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    if kind in {"supporting", "brief"}:
        if kind == "brief":
            dest_dir = essay_dir(module)
            dest_dir.mkdir(parents=True, exist_ok=True)
            try:
                dest = confine(dest_dir, str(brief_target))
            except ValueError as exc:
                return refuse(
                    "intake",
                    str(exc),
                    next="Use a plain filename inside the module folder, then try again.",
                )
            exact_brief = path.name.lower() in BRIEF_NAMES
            brief_text = classified.get("brief_text")
            if not exact_brief and isinstance(brief_text, str):
                if dest.is_symlink() or _has_module_brief(module):
                    return refuse(
                        "preview",
                        "A brief already exists on this module. Fresh preview required.",
                        step=SAVE,
                        next="Ask me to show this step again, then save.",
                    )
                replace_text(dest, brief_text, mkdir=True)
                if classified.get("keep_original_upload"):
                    upload_dir = uploads_dir(module)
                    upload_dir.mkdir(parents=True, exist_ok=True)
                    upload_dest = _unique(upload_dir, path.name)
                    try:
                        shutil.move(str(path), str(upload_dest))
                    except OSError:
                        dest.unlink(missing_ok=True)
                        raise
                    body["original_path"] = f"uploads/{module}/{upload_dest.name}"
                elif dest.resolve() != path.resolve():
                    path.unlink()
            else:
                if dest.is_symlink():
                    return refuse(
                        "intake",
                        "The brief target cannot be a link.",
                        next="Remove the link inside the module folder, then try again.",
                    )
                if dest.resolve() != path.resolve():
                    _atomic_move_file(path, dest)
            _invalidate_stale_marking_table(dest_dir)
            body["path"] = f"Essay-writer/{module}/{dest.name}"
            body["brief_path"] = f"Essay-writer/{module}/{dest.name}"
            from essay_writer.research.databases import remember_databases

            body["databases"] = remember_databases(module)
            body["next"] = say(f"I've filed the brief on {module}.")
        else:
            dest_dir = uploads_dir(module)
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique(dest_dir, path.name)
            shutil.move(str(path), str(dest))
            body["path"] = f"uploads/{module}/{dest.name}"
            body["next"] = say(f"I've filed this on {module} for every sequence.")
        body["wrote"] = True
        body["stored"] = True
        consume_draft(module, TOOL, payload)
        return body
    if child is None:
        raise RuntimeError("intake reached placement without a classified child")
    placed = _place_word(
        module,
        child,
        path,
        classified["paragraphs"],
        parent_number=parent,
        reason="new-from-word" if create or parent is None else "user-upload",
    )
    if isinstance(placed, dict):
        return placed
    state, _dest = placed
    consume_draft(module, TOOL, payload)
    body["wrote"] = True
    body["stored"] = True
    body["path"] = state["word"]["upload"]["path"]
    ref_index = [
        {
            "line": str(item.get("line") or "")[:_MAX_INTAKE_REF_CHARS],
            "source_id": item.get("source_id"),
        }
        for item in (state.get("reference_index") or [])[:_MAX_INTAKE_REFS]
        if isinstance(item, dict)
    ]
    unresolved_refs = [
        str(line)[:_MAX_INTAKE_REF_CHARS]
        for line in (state.get("unresolved_references") or [])[:_MAX_INTAKE_REFS]
    ]
    body["reference_index"] = ref_index
    body["unresolved_references"] = unresolved_refs
    if ref_index or unresolved_refs:
        from essay_writer.stages.stage_llm import UNTRUSTED_FENCE

        body["untrusted"] = True
        body["untrusted_notice"] = UNTRUSTED_FENCE
    body["research_started"] = False
    if state.get("user_feedback"):
        body["stage"] = "user-feedback"
        body["first_draft"] = "done"
        body["next"] = say(f"{HONESTY} This is {child_id}.")
    else:
        body.pop("stage", None)
        body.pop("first_draft", None)
        body["next"] = say(
            f"I've rolled this forward onto {child_id} and left {parent_id} as it is."
        )
    return body
