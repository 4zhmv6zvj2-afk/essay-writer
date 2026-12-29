"""Reference-line extraction and styling helpers for Word rendering."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Protocol

from camp_cite import DocumentCitationPlan, SourceCard, StylePlugin, TextRun
from essay_writer.citations.camp_cite_adapter import (
    source_mapping_to_card,
    style_saved_reference_line,
)
from essay_writer.student_voice import strip_word_labels
from essay_writer.word.citation_fields import clean_text as _clean_text
from essay_writer.word.citation_fields import is_seq as _is_seq
from essay_writer.word.docx_primitives import strip_control_and_bidi

_MD_ITALIC_SPAN = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")


class _ReferenceRenderContext(Protocol):
    @property
    def sources(self) -> tuple[dict[str, Any], ...]: ...
    @property
    def referencing_style(self) -> str: ...
    @property
    def plugin(self) -> StylePlugin: ...
    @property
    def plan(self) -> DocumentCitationPlan: ...


def extract_reference_lines(raw: object) -> list[str]:
    """Normalize a string or sequence of reference lines into stripped non-empty entries."""
    if isinstance(raw, str) and raw.strip():
        return [line.strip() for line in raw.splitlines() if line.strip()]
    if _is_seq(raw):
        return [item.strip() for item in raw if isinstance(item, str) and item.strip()]
    return []


def parse_markdown_italic_runs(line: str) -> tuple[TextRun, ...]:
    """Convert inline ``*italic*`` markdown markers into styled ``TextRun`` tuples."""
    runs: list[TextRun] = []
    cursor = 0
    for match in _MD_ITALIC_SPAN.finditer(line):
        if match.start() > cursor:
            runs.append(TextRun(line[cursor : match.start()]))
        inner = match.group(1)
        if inner:
            runs.append(TextRun(inner, italic=True))
        cursor = match.end()
    if cursor < len(line):
        runs.append(TextRun(line[cursor:]))
    return tuple(runs) if runs else (TextRun(line),)


def _build_exact_reference_lookup(
    prepared: _ReferenceRenderContext,
) -> dict[str, tuple[TextRun, ...]]:
    exact_by_text: dict[str, tuple[TextRun, ...]] = {}
    if not prepared.sources:
        return exact_by_text
    cards: list[SourceCard] = []
    seen_ids: set[str] = set()
    for idx, row in enumerate(prepared.sources, start=1):
        sid = _clean_text(row.get("source_id")) or f"S{idx}"
        if sid in seen_ids:
            continue
        seen_ids.add(sid)
        cards.append(source_mapping_to_card(row, source_id=sid))
    if cards:
        full_plan = prepared.plugin.plan_document(cards)
        for entry in prepared.plugin.render_bibliography(full_plan):
            key = strip_control_and_bidi(entry.text).strip()
            if key:
                exact_by_text[key] = entry.runs
    for entry in prepared.plugin.render_bibliography(prepared.plan):
        key = strip_control_and_bidi(entry.text).strip()
        if key and key not in exact_by_text:
            exact_by_text[key] = entry.runs
    return exact_by_text


def style_explicit_reference_lines(
    raw_lines: Sequence[str],
    prepared: _ReferenceRenderContext,
) -> list[tuple[TextRun, ...]]:
    """Keep Lean-matched reference lines verbatim while scrubbing unverified fallback lines."""
    exact_by_text = _build_exact_reference_lookup(prepared)
    run_rows: list[tuple[TextRun, ...]] = []
    for raw_line in raw_lines:
        raw_key = strip_control_and_bidi(raw_line).strip()
        if not raw_key:
            continue
        exact_hit = exact_by_text.get(raw_key)
        if exact_hit is not None:
            run_rows.append(exact_hit)
            continue
        cleaned = strip_word_labels(raw_key).strip()
        if not cleaned:
            continue
        if "*" in cleaned and _MD_ITALIC_SPAN.search(cleaned) is not None:
            run_rows.append(parse_markdown_italic_runs(cleaned))
            continue
        run_rows.append(
            style_saved_reference_line(
                cleaned,
                prepared.sources,
                referencing_style=prepared.referencing_style,
                exact_lookup=exact_by_text,
            )
        )
    return run_rows
