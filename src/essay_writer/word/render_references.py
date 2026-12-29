"""Reference-line extraction and styling helpers for Word rendering."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import replace
from typing import Any, Protocol

from camp_cite import (
    CitationCluster,
    DocumentCitationPlan,
    RenderedCitation,
    SourceCard,
    StylePlugin,
    TextRun,
)
from essay_writer.citations.camp_cite_adapter import (
    source_mapping_to_card,
    style_display_name,
    style_saved_reference_line,
)
from essay_writer.citations.manual_citations import (
    PartitionedCitationPlan,
    plan_document_with_manual_partition,
    render_cluster_with_manual,
    sort_and_merge_bibliography_rows,
)
from essay_writer.student_voice import scrub_local_paths_preserving_urls, strip_word_labels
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
        partitioned = plan_document_with_manual_partition(
            prepared.plugin, cards, (), style_id=prepared.referencing_style
        )
        if partitioned.lean_plan is not None:
            for entry in prepared.plugin.render_bibliography(partitioned.lean_plan):
                key = strip_control_and_bidi(entry.text).strip()
                if key:
                    exact_by_text[key] = entry.runs
    for entry in prepared.plugin.render_bibliography(prepared.plan):
        key = strip_control_and_bidi(entry.text).strip()
        if key and key not in exact_by_text:
            exact_by_text[key] = entry.runs
    return exact_by_text


def render_partitioned_bibliography_rows(
    partitioned: PartitionedCitationPlan,
    *,
    cited_ids: Sequence[str],
    omitted_ids: AbstractSet[str],
) -> list[tuple[TextRun, ...]]:
    """Render Lean and active manual references for cited sources in sorted order."""
    cited_set = set(cited_ids)
    lean_entries: Sequence[Any] = ()
    if partitioned.lean_plan is not None:
        filtered_order = tuple(
            sid
            for sid in partitioned.lean_plan.bibliography_order
            if sid in cited_set and sid not in omitted_ids
        )
        if filtered_order:
            bib_plan = replace(partitioned.lean_plan, bibliography_order=filtered_order)
            lean_entries = partitioned.plugin.render_bibliography(bib_plan)
    manual_entries = [
        entry
        for sid, entry in partitioned.active_manual_by_id.items()
        if sid in cited_set and sid not in omitted_ids
    ]
    return sort_and_merge_bibliography_rows(
        lean_entries,
        manual_entries,
        omitted_ids=omitted_ids,
        scrub_fn=scrub_local_paths_preserving_urls,
    )


def extract_manual_citations_opt(
    requirements: Mapping[str, Any],
) -> Mapping[str, Mapping[str, Mapping[str, str]]] | None:
    raw = requirements.get("manual_citations")
    return raw if isinstance(raw, Mapping) else None


def plan_render_citations(
    plugin: StylePlugin,
    cards: Sequence[SourceCard],
    clusters: Sequence[CitationCluster],
    *,
    canon_style: str,
    cited_ids: Sequence[str],
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
    render_error: str | None,
) -> tuple[PartitionedCitationPlan, DocumentCitationPlan, str | None]:
    """Run partitioned Lean planning and record a fail-closed error for refused unmapped citations."""
    partitioned = plan_document_with_manual_partition(
        plugin, cards, clusters, style_id=canon_style, manual_citations=manual_citations
    )
    plan = partitioned.lean_plan or DocumentCitationPlan(
        style_id=canon_style, cards={}, bibliography_order=()
    )
    err = render_error
    if err is None:
        missing_manual = next(
            (cid for cid in cited_ids if cid in partitioned.refused_without_manual_ids), None
        )
        if missing_manual is not None:
            err = (
                f"{missing_manual}: citation is not supported in "
                f"{style_display_name(canon_style)} and has no manual citation."
            )
    return partitioned, plan, err


def index_render_sources(
    sources: Sequence[Mapping[str, Any]],
) -> tuple[
    tuple[dict[str, Any], ...],
    dict[str, dict[str, Any]],
    set[str],
    str | None,
]:
    if not _is_seq(sources):
        return (), {}, set(), "Sources must be a sequence."
    if any(not isinstance(item, Mapping) for item in sources):
        return (), {}, set(), "Each source must be an object."

    prepared: list[dict[str, Any]] = []
    by_lookup: dict[str, dict[str, Any]] = {}
    dups: set[str] = set()
    canons: set[str] = set()
    dup_canon_error: str | None = None

    for src in sources:
        row = dict(src)
        short_id = _clean_text(row.get("short_id"))
        canon = _clean_text(row.get("source_id")) or _clean_text(row.get("id")) or short_id
        if canon:
            if canon in canons:
                if dup_canon_error is None:
                    dup_canon_error = f"{canon}: two sources share one source id."
            else:
                canons.add(canon)
            row["source_id"] = canon
        prepared.append(row)
        key = short_id or canon
        if key in by_lookup:
            dups.add(key)
        elif key:
            by_lookup[key] = row

    return tuple(prepared), by_lookup, dups, dup_canon_error


def render_cluster_scrubbed(
    cluster: CitationCluster,
    partitioned: PartitionedCitationPlan,
) -> RenderedCitation:
    return render_cluster_with_manual(
        cluster, partitioned, scrub_fn=scrub_local_paths_preserving_urls
    )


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
