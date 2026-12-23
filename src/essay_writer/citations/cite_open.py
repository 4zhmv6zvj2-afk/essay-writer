"""Open a gathered source or PDF for reading and citation checks.

A .pdf is opened, including a file larger than 2MB. Author, year, and page
are checked against that text. The publication year is the year on that
file's own cite line. A page with no extractable text is recorded
in pdf-read-gaps.json and is not quoted. A gap file from the read chop is
used when it is already there. Sequence-scoped PDF reads share one
extracted-text/ sidecar cache keyed on (source, mtime_ns, size, gaps).

The surname comes from the article's own author line when a download cover
or a please-cite token inverts a compound surname. A reference page is a
number the file prints. The PDF viewer index is not a page. An article
number stays in the article-number slot.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from essay_writer.brief.vision import is_image_suffix, saved_photo_words
from essay_writer.citations.pdf_cache import load_pdf_pages
from essay_writer.citations.pdf_folio_extract import (
    strip_repeated_edge_headers,
    strip_repeated_edge_headers_per_page,
)
from essay_writer.citations.pdf_folio_verify import printed_numbers, printed_numbers_by_page
from essay_writer.citations.pdf_gaps import can_record_gaps, is_byte_mask_gap, record_read_gaps
from essay_writer.citations.pdf_metadata import (
    article_number_in,
    compound_author,
    is_publisher_cover_sheet,
    publication_year,
)
from essay_writer.citations.textutil import decode_stored_text
from essay_writer.diagnostics.incident import note
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.known_paths import research_file
from essay_writer.workspace.paths import (
    TEXT_SUFFIXES,
    refuse_absolute_symlink_chain,
    sequence_number,
    workspace_root,
)


@dataclass(frozen=True)
class OpenedPaper:
    text: str
    printed_pages: tuple[str, ...]
    article_number: str | None
    author: str | None
    unquoted: bool
    year: str | None = None
    body_text: str = ""


def open_for_citation(
    path: Path,
    essay_id: str | None = None,
    *,
    write_cache: bool = True,
) -> OpenedPaper:
    """Read one PDF for citation. Size is not a reason to refuse the file."""
    target = Path(path)
    try:
        refuse_absolute_symlink_chain(target)
        if not target.is_absolute():
            refuse_absolute_symlink_chain(workspace_root() if essay_id else Path.cwd())
    except OSError:
        return OpenedPaper("", (), None, None, True)
    if target.is_symlink():
        return OpenedPaper("", (), None, None, True)
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return OpenedPaper("", (), None, None, True)
        target = allowed
    effective_write_cache = bool(write_cache and essay_id and sequence_number(essay_id) is not None)
    try:
        loaded = load_pdf_pages(
            target,
            essay_id,
            write_cache=effective_write_cache,
            record_gaps=write_cache,
        )
    except OSError as exc:
        gap = {
            "source": target.name,
            "part": 1,
            "reason": "unreadable",
            "detail": str(exc),
            "bytes_on_machine": False,
            "quoted": False,
        }
        if write_cache and can_record_gaps(target.parent, essay_id):
            try:
                record_read_gaps(target.parent, [gap])
            except (OSError, RepoSaveRefused):
                note(
                    "pdf-gap-unwritten",
                    severity="warn",
                    disposition="fallback",
                    tool="cite",
                    step="read",
                )
        return OpenedPaper("", (), None, None, True)
    page_texts = loaded.page_texts
    text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(text)
    has_blank = not page_texts or any(not page.strip() for page in page_texts)
    source_gaps = loaded.source_gaps
    if not has_blank:
        source_gaps = [gap for gap in source_gaps if is_byte_mask_gap(gap)]
    unquoted = bool(has_blank or loaded.fresh_blank_gaps or source_gaps)
    first_page = page_texts[0] if page_texts else ""
    year = publication_year(first_page)
    if year is None and len(page_texts) >= 2 and is_publisher_cover_sheet(first_page):
        year = publication_year(page_texts[1])
    printed = printed_numbers(page_texts, number)
    stripped_body = strip_repeated_edge_headers(page_texts, printed_pages=printed)
    body_text = stripped_body if stripped_body != text else ""
    return OpenedPaper(
        text,
        printed,
        number,
        compound_author(text),
        unquoted,
        year=year,
        body_text=body_text,
    )


def extract_printed_page_map(
    path: Path,
    *,
    essay_id: str | None = None,
) -> dict[str, str]:
    """Return a read-only ``printed_page_token -> cleaned_page_text`` map for a PDF, or ``{}``."""
    target = Path(path)
    if target.is_symlink() or target.suffix.lower() != ".pdf":
        return {}
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return {}
        target = allowed
        if target.is_symlink() or target.suffix.lower() != ".pdf":
            return {}
    try:
        loaded = load_pdf_pages(
            target,
            essay_id,
            write_cache=False,
            record_gaps=False,
        )
    except OSError:
        return {}
    page_texts = loaded.page_texts
    if not page_texts:
        return {}
    joined_text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(joined_text)
    by_page = printed_numbers_by_page(page_texts, number)
    printed = tuple(tok for toks in by_page for tok in toks)
    cleaned_pages = strip_repeated_edge_headers_per_page(page_texts, printed_pages=printed)
    page_map: dict[str, str] = {}
    for page_idx, tokens in enumerate(by_page):
        page_body = cleaned_pages[page_idx].strip() or page_texts[page_idx].strip()
        if not page_body:
            continue
        for token in tokens:
            key = token.strip()
            if not key:
                continue
            existing = page_map.get(key)
            if existing is None:
                page_map[key] = page_body
            elif page_body not in existing:
                page_map[key] = f"{existing}\n{page_body}"
    return page_map


def extract_printed_page_index_map_and_total(
    path: Path,
    *,
    essay_id: str | None = None,
) -> tuple[dict[str, tuple[int, int]], int]:
    """Return read-only ``(printed_page_token -> (0-based_pdf_page_index, stripped_char_count), total_pdf_pages)``."""
    target = Path(path)
    try:
        refuse_absolute_symlink_chain(target)
        if not target.is_absolute():
            refuse_absolute_symlink_chain(workspace_root() if essay_id else Path.cwd())
    except OSError:
        return {}, 0
    if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
        return {}, 0
    if essay_id:
        allowed = research_file(essay_id, str(target))
        if allowed is None:
            return {}, 0
        target = allowed
        try:
            refuse_absolute_symlink_chain(target)
        except OSError:
            return {}, 0
        if target.is_symlink() or target.suffix.lower() != ".pdf" or not target.is_file():
            return {}, 0
    try:
        loaded = load_pdf_pages(
            target,
            essay_id,
            write_cache=False,
            record_gaps=False,
        )
    except OSError:
        return {}, 0
    page_texts = loaded.page_texts
    if not page_texts:
        return {}, 0
    joined_text = "\n".join(page for page in page_texts if page.strip())
    number = article_number_in(joined_text)
    by_page = printed_numbers_by_page(page_texts, number)
    printed = tuple(tok for toks in by_page for tok in toks)
    cleaned_pages = strip_repeated_edge_headers_per_page(page_texts, printed_pages=printed)
    index_map: dict[str, tuple[int, int]] = {}
    for page_idx, tokens in enumerate(by_page):
        char_count = len(cleaned_pages[page_idx].strip())
        for token in tokens:
            key = token.strip()
            if key and key not in index_map:
                index_map[key] = (page_idx, char_count)
    total_pages = len(page_texts) if (index_map or bool(joined_text)) else 0
    return index_map, total_pages


def extract_printed_page_index_map(
    path: Path,
    *,
    essay_id: str | None = None,
) -> dict[str, tuple[int, int]]:
    """Return a read-only ``printed_page_token -> (0-based_pdf_page_index, stripped_char_count)`` map."""
    index_map, _total_pages = extract_printed_page_index_map_and_total(path, essay_id=essay_id)
    return index_map


def read_gathered_text(path: Any, essay_id: str | None = None) -> str:
    """Text of a gathered file. A PDF is opened, including one larger than 2MB."""
    if essay_id:
        allowed = research_file(essay_id, str(path))
        if allowed is None:
            raise ValueError("Do not invent a student folder path.")
        path = allowed
    target = Path(path)
    suffix = target.suffix.lower()
    if suffix == ".pdf":
        return open_for_citation(target, essay_id).text
    if suffix == ".docx":
        from essay_writer.word.docx_primitives import extract_docx_text

        return extract_docx_text(target)

    if is_image_suffix(suffix):
        return saved_photo_words(target)
    if suffix in TEXT_SUFFIXES:
        from essay_writer.word.docx_primitives import MAX_DOCX_FILE_BYTES

        try:
            if target.is_symlink():
                raise ValueError(f"{target.name} cannot be a symlink.")
            if target.stat().st_size > MAX_DOCX_FILE_BYTES:
                raise ValueError(f"{target.name} exceeds the maximum readable file size.")
            return decode_stored_text(target.read_bytes())
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"{target.name} is not UTF-8. Re-save it as UTF-8 and run this check again."
            ) from exc
    raise ValueError(
        f"cannot verify citations against {suffix or 'that file'}; bring a text or Word original"
    )
