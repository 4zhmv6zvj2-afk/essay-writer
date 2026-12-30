"""Module code resolution and brief-based detection for ``essay_project(action="create")``."""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.brief.cover_spec import (
    mint_module_id,
    module_title_from_brief,
    printed_module_code_from_brief,
)
from essay_writer.citations.pdf_extract import extract_pdf_pages
from essay_writer.citations.textutil import decode_stored_text
from essay_writer.mcp.common import optional_str, require_str
from essay_writer.word.docx_primitives import extract_docx_text
from essay_writer.workspace.durable import is_link
from essay_writer.workspace.lexical_guards import validate_lexical_path_text
from essay_writer.workspace.paths import (
    MAX_UPLOAD_FILE_BYTES,
    TEXT_SUFFIXES,
    essay_dir,
    essay_id_error,
    is_archived,
    resolve_upload_source_path,
)
from essay_writer.workspace.system_paths import refuse_system_source_path
from essay_writer.workspace.upload_io import read_upload_source_bytes_bounded
from essay_writer.workspace.vnext_projects import modules_on_disk

ModuleSource = Literal["explicit", "detected", "minted"]

_MAX_BRIEF_TEXT_CHARS: Final[int] = 200_000
_MAX_PDF_DETECT_PAGES: Final[int] = 10
_MAX_TEXT_DECODE_BYTES: Final[int] = 512 * 1024
_MAX_SEED_LINES: Final[int] = 20
_DEFAULT_MINT_BASE: Final[str] = "ESSAY"
_MINT_STOP: Final[frozenset[str]] = frozenset(
    {"the", "a", "an", "of", "and", "for", "module", "assignment", "individual"}
)
_UTF_WIDE_BOMS: Final[tuple[bytes, ...]] = (
    b"\xff\xfe\x00\x00",
    b"\x00\x00\xfe\xff",
    b"\xff\xfe",
    b"\xfe\xff",
)
_CODE_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[ _-]+")
_ASCII_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]+")
_TITLE_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?im)^[ \t>*_-]*(?:assignment(?:\s+title)?|title)\s*:\s*(.+?)\s*$"
)
_SUFFIX_ALPHABET: Final[str] = "BCDEFGHIJKLMNOPQRSTUVWXYZA"


@dataclass(frozen=True, slots=True)
class CreateModuleResolution:
    module: str
    source: ModuleSource
    archived_detected: bool = False


def _validate_optional_str_arg(args: Mapping[str, Any], key: str) -> str | None:
    raw = args.get(key)
    if raw is not None and not isinstance(raw, str):
        raise ValueError(f"Parameter '{key}' must be a string.")
    return optional_str(args, key)


def _decode_brief_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    has_wide_bom = raw.startswith(_UTF_WIDE_BOMS)
    if not has_wide_bom and b"\x00" in raw:
        return ""
    try:
        return decode_stored_text(raw)
    except UnicodeDecodeError:
        if has_wide_bom:
            return ""
    for encoding in ("cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return ""


def _extract_brief_text_from_bytes(path: Path, raw_bytes: bytes) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            pages = extract_pdf_pages(raw_bytes, max_pages=_MAX_PDF_DETECT_PAGES)
        except (ValueError, OSError):
            return ""
        return "\n".join(page for page in pages if page.strip())[:_MAX_BRIEF_TEXT_CHARS]
    if suffix == ".docx":
        try:
            return extract_docx_text(raw_bytes)[:_MAX_BRIEF_TEXT_CHARS]
        except (ValueError, OSError):
            return ""
    if suffix in TEXT_SUFFIXES:
        return _decode_brief_bytes(raw_bytes[:_MAX_TEXT_DECODE_BYTES])[:_MAX_BRIEF_TEXT_CHARS]
    return ""


def _read_brief_file_safely(source_raw: str) -> tuple[str, str]:
    raw_src_path = validate_lexical_path_text(
        source_raw,
        label="file path",
        reject_traversal=True,
        reject_backslash_root=True,
    )
    refuse_system_source_path(raw_src_path)
    src = resolve_upload_source_path(source_path=source_raw, max_bytes=MAX_UPLOAD_FILE_BYTES)
    refuse_system_source_path(src)
    raw_bytes, _is_private = read_upload_source_bytes_bounded(src, max_bytes=MAX_UPLOAD_FILE_BYTES)
    return _extract_brief_text_from_bytes(src, raw_bytes), src.stem


def _has_mintable_words(text: str) -> bool:
    return any(word.casefold() not in _MINT_STOP for word in _ASCII_WORD_RE.findall(text))


def _first_mintable_text_seed(combined: str) -> str:
    module_title = module_title_from_brief(combined)
    if module_title and _has_mintable_words(module_title):
        return module_title
    title_match = _TITLE_LINE_RE.search(combined)
    if title_match and _has_mintable_words(title_match.group(1)):
        return title_match.group(1)
    seen = 0
    for line in combined.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        seen += 1
        if _has_mintable_words(stripped):
            return stripped
        if seen >= _MAX_SEED_LINES:
            break
    return ""


def _mint_base_candidate(combined: str, filename_stem: str) -> str:
    seed = _first_mintable_text_seed(combined)
    if seed:
        candidate = mint_module_id(seed)
    elif filename_stem and _has_mintable_words(filename_stem):
        candidate = mint_module_id(filename_stem)
    else:
        candidate = _DEFAULT_MINT_BASE
    if essay_id_error(candidate) is not None or candidate.endswith("HK"):
        return _DEFAULT_MINT_BASE
    return candidate


def _iter_mint_suffixes() -> Iterator[str]:
    for length in (1, 2, 3):
        for combo in itertools.product(_SUFFIX_ALPHABET, repeat=length):
            yield "".join(combo)


def _is_module_slot_free(candidate: str, taken_folded: set[str]) -> bool:
    if candidate.endswith("HK") or essay_id_error(candidate) is not None:
        return False
    if candidate.casefold() in taken_folded or is_archived(candidate):
        return False
    folder = essay_dir(candidate)
    return not (folder.exists() or is_link(folder))


def _pick_non_colliding_minted_module(base: str) -> str:
    taken_folded = {mod.casefold() for mod in modules_on_disk()}
    if _is_module_slot_free(base, taken_folded):
        return base
    for suffix in _iter_mint_suffixes():
        candidate = f"{base[: 16 - len(suffix)]}{suffix}"
        if _is_module_slot_free(candidate, taken_folded):
            return candidate
    raise ValueError("Could not allocate a unique module code for this brief.")


def _detected_printed_code(combined: str) -> str | None:
    printed = printed_module_code_from_brief(combined)
    if not printed:
        return None
    normalized = _CODE_SEP_RE.sub("", printed.strip().upper())
    if essay_id_error(normalized) is not None:
        return None
    return normalized


def resolve_create_module(args: Mapping[str, Any]) -> CreateModuleResolution:
    """Resolve ``module`` for ``essay_project(action='create')`` from explicit arg or brief."""
    raw_module = args.get("module")
    if raw_module is not None and not isinstance(raw_module, str):
        require_str(args, "module", "a module code (for example URB7010)")
    explicit_module = optional_str(args, "module")
    if explicit_module is not None:
        mod_err = essay_id_error(explicit_module)
        if mod_err:
            raise ValueError(mod_err)
        if is_archived(explicit_module):
            raise ValueError(
                f"{explicit_module} is archived. Unarchive it before creating a new essay."
            )
        return CreateModuleResolution(module=explicit_module, source="explicit")

    source_path = _validate_optional_str_arg(args, "source_path")
    file_path = _validate_optional_str_arg(args, "file_path")
    if source_path is not None and file_path is not None and source_path != file_path:
        raise ValueError("Provide either file_path or source_path, not two different paths.")
    selected_path = source_path or file_path
    brief_text = _validate_optional_str_arg(args, "brief_text")

    if selected_path is None and brief_text is None:
        require_str(args, "module", "a module code (for example URB7010)")

    file_text = ""
    filename_stem = ""
    if selected_path is not None:
        file_text, filename_stem = _read_brief_file_safely(selected_path)
    inline_text = brief_text[:_MAX_BRIEF_TEXT_CHARS] if brief_text is not None else ""
    combined = "\n\n".join(part for part in (file_text, inline_text) if part.strip())

    detected = _detected_printed_code(combined)
    if detected is not None:
        if is_archived(detected):
            return CreateModuleResolution(
                module=detected,
                source="detected",
                archived_detected=True,
            )
        return CreateModuleResolution(module=detected, source="detected")

    base = _mint_base_candidate(combined, filename_stem)
    return CreateModuleResolution(module=_pick_non_colliding_minted_module(base), source="minted")
