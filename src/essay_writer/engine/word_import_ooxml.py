"""Focused OOXML-delegated and pure text helpers for ``essay_writer.engine.word_import``.

Keeps ``word_import.py`` free of direct ``zipfile``, ``lxml``, or ``python-docx`` imports
by routing XML/archive traversal through ``word.docx_primitives`` alongside small pure
text helpers for zero-width stripping, author boundary scanning, and narrative prefixes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from essay_writer.word.docx_primitives import (
    extract_docx_note_paragraphs_from_bytes,
    iter_body_blocks,
    iter_table_row_paragraphs,
)

ZERO_WIDTH_RE: Final[re.Pattern[str]] = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_AUTHOR_DELIM_RE: Final[re.Pattern[str]] = re.compile(
    r"[\u2013\u2014\u2015(\[{\u201c\"/]|(?<!\w)['\u2018]"
)


@dataclass(frozen=True)
class ParagraphSlot:
    """Minimal ``_p`` adapter so ``render.paragraph_segments`` can inspect any OOXML paragraph."""

    _p: Any


def strip_zero_width(text: str) -> str:
    """Strip zero-width formatting code points that break citation matching."""
    return ZERO_WIDTH_RE.sub("", text)


def author_candidate_starts(stripped_right: str) -> list[int]:
    """Return sorted trailing candidate start indices including starts after dashes or openers."""
    starts: set[int] = {m.start() for m in re.finditer(r"\S+", stripped_right)}
    limit = len(stripped_right)
    for match in _AUTHOR_DELIM_RE.finditer(stripped_right):
        pos = match.end()
        if pos < limit and not stripped_right[pos].isspace():
            starts.add(pos)
    return sorted(starts)[-14:]


def preserve_narrative_field_author(vis_clean: str, formatted_marker: str) -> str:
    """Keep a narrative author prefix when a single Word CITATION field also carries a page."""
    if not vis_clean.endswith(")"):
        return f"[{formatted_marker}]"
    paren_idx = vis_clean.find("(")
    if paren_idx <= 0:
        return f"[{formatted_marker}]"
    author_prefix = vis_clean[:paren_idx].rstrip()
    if not author_prefix or "[" in author_prefix or "]" in author_prefix:
        return f"[{formatted_marker}]"
    return f"{author_prefix} [{formatted_marker}]"


def extract_body_and_table_entries[T](
    document: Any,
    *,
    extract_para: Callable[[Any, bool], tuple[T | None, int]],
    make_row_item: Callable[[str, int], T],
) -> tuple[list[T], int]:
    """Extract body paragraphs and table rows in document order."""
    extracted: list[T] = []
    total_field_relinked = 0

    for kind, node in iter_body_blocks(document):
        if kind == "p":
            item, field_relinked = extract_para(ParagraphSlot(node), True)
            if item is not None:
                extracted.append(item)
                total_field_relinked += field_relinked
            continue

        for row_cells in iter_table_row_paragraphs(node):
            cell_texts: list[str] = []
            row_relinked = 0
            for cell_ps in row_cells:
                para_texts: list[str] = []
                for p_el in cell_ps:
                    cell_item, cell_relinked = extract_para(ParagraphSlot(p_el), False)
                    if cell_item is None:
                        continue
                    cell_text = getattr(cell_item, "text", "").strip()
                    if cell_text:
                        para_texts.append(cell_text)
                        row_relinked += cell_relinked
                if para_texts:
                    cell_texts.append(" ".join(para_texts))
            if cell_texts:
                extracted.append(make_row_item(" | ".join(cell_texts), row_relinked))
                total_field_relinked += row_relinked

    return extracted, total_field_relinked


def extract_note_entries[T](
    raw_bytes: bytes,
    *,
    extract_para: Callable[[Any, bool], tuple[T | None, int]],
) -> tuple[list[T], int]:
    """Extract non-separator footnote and endnote paragraphs using the caller's paragraph extractor."""
    items: list[T] = []
    total_relinked = 0
    for p_el in extract_docx_note_paragraphs_from_bytes(raw_bytes):
        item, relinked = extract_para(ParagraphSlot(p_el), False)
        if item is None:
            continue
        if getattr(item, "text", "").strip():
            items.append(item)
            total_relinked += relinked
    return items, total_relinked
