"""Legacy Python in-text cluster renderer for HarvardCtrPlugin."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from camp_cite.model import (
    CitationCluster,
    DocumentCitationPlan,
    RenderedCitation,
    TextRun,
)
from camp_cite.names import fold_sort_text
from camp_cite.styles._style_common import validate_citation_form
from camp_cite.styles.harvard_ctr._authors import cite_name, sort_name
from camp_cite.styles.harvard_ctr._common import format_locator_ctr, merge_runs
from camp_cite.styles.harvard_ctr._extended import ctr_in_text_name_and_year
from camp_cite.styles.harvard_ctr._format import italicize_et_al_runs
from camp_cite.styles.harvard_ctr.source_adapter import source_card_to_mapping

__all__ = ["render_python_cluster"]


@dataclass(frozen=True)
class _ClusterRow:
    index: int
    cite_name: str
    name_runs: tuple[TextRun, ...]
    sort_name: str
    year: str
    raw_year: str
    locator: str
    prefix: str
    suffix: str
    prim_author: str | None
    prim_year: str | None


def _append_suffix_run(out: list[TextRun], suffix: str) -> None:
    if not suffix:
        return
    sep_s = "" if suffix[0] in ",;:" else ", "
    out.append(TextRun(f"{sep_s}{suffix}"))


def _append_name_year_loc(
    out: list[TextRun],
    name_runs: tuple[TextRun, ...],
    year: str,
    loc: str,
    *,
    suppress_author: bool = False,
) -> None:
    if suppress_author:
        core = f"{year}, {loc}" if (year and loc) else (year or loc)
        if core:
            out.append(TextRun(core))
        return
    if name_runs:
        out.extend(name_runs)
        if year:
            out.append(TextRun(f", {year}"))
    elif year:
        out.append(TextRun(year))
    if loc:
        sep = ", " if (out and not out[-1].text.endswith(" ")) else ""
        out.append(TextRun(f"{sep}{loc}"))


def _inside_runs(row: _ClusterRow, *, suppress_author: bool) -> list[TextRun]:
    out: list[TextRun] = [TextRun(f"{row.prefix} ")] if row.prefix else []
    if row.prim_author:
        prim_lead = (
            f"{row.prim_author}, {row.prim_year}, cited in "
            if row.prim_year
            else f"{row.prim_author}, cited in "
        )
        out.append(TextRun(prim_lead))
    _append_name_year_loc(
        out,
        row.name_runs,
        row.year,
        row.locator,
        suppress_author=suppress_author and not row.prim_author,
    )
    _append_suffix_run(out, row.suffix)
    return out


def _render_single_row(
    row: _ClusterRow,
    *,
    form: str,
    suppress_author: bool,
) -> list[TextRun]:
    out: list[TextRun] = []
    if form == "narrative" and not suppress_author and row.prim_author:
        out.append(TextRun(f"{row.prim_author} ("))
        if row.prefix:
            out.append(TextRun(f"{row.prefix} "))
        out.append(TextRun(f"{row.prim_year}, cited in " if row.prim_year else "cited in "))
        _append_name_year_loc(out, row.name_runs, row.year, row.locator)
        _append_suffix_run(out, row.suffix)
        out.append(TextRun(")"))
        return out
    if form == "narrative" and not suppress_author and row.name_runs:
        out.extend(row.name_runs)
        inner_parts: list[str] = [row.prefix] if row.prefix else []
        core_piece = (
            f"{row.year}, {row.locator}"
            if (row.year and row.locator)
            else (row.year or row.locator)
        )
        if core_piece:
            inner_parts.append(core_piece)
        inner_text = " ".join(inner_parts)
        if row.suffix:
            if inner_text:
                sep_s = "" if row.suffix[0] in ",;:" else ", "
                inner_text = f"{inner_text}{sep_s}{row.suffix}"
            else:
                inner_text = row.suffix
        if inner_text:
            out.append(TextRun(f" ({inner_text})"))
        return out
    out.append(TextRun("("))
    out.extend(_inside_runs(row, suppress_author=suppress_author))
    out.append(TextRun(")"))
    return out


def render_python_cluster(
    cluster: CitationCluster,
    plan: DocumentCitationPlan,
    *,
    style: Mapping[str, Any],
    base_year_fn: Callable[[Mapping[str, Any], Mapping[str, Any]], str],
    with_year_letter_fn: Callable[[str, str], str],
    year_sort_key_fn: Callable[[str], tuple[int, str]],
) -> RenderedCitation:
    """Render one in-text citation cluster with the legacy Python CTR formatter."""
    form = validate_citation_form(cluster.form)
    if not cluster.items:
        return RenderedCitation(inline_runs=())

    cached_mappings = plan.extra.get("mappings")
    mapping_by_id = cached_mappings if isinstance(cached_mappings, Mapping) else {}
    cached_overrides = plan.extra.get("cite_name_overrides")
    cite_overrides = cached_overrides if isinstance(cached_overrides, Mapping) else {}

    rows: list[_ClusterRow] = []
    for idx, item in enumerate(cluster.items):
        card = plan.cards.get(item.source_id)
        if card is None:
            raise ValueError(f"{item.source_id} is not in the list.")
        raw_mapping = mapping_by_id.get(item.source_id)
        mapping = raw_mapping if isinstance(raw_mapping, Mapping) else source_card_to_mapping(card)
        override_name = cite_overrides.get(item.source_id)
        c_name = (
            override_name
            if isinstance(override_name, str) and override_name
            else cite_name(mapping, style)
        )
        raw_year = with_year_letter_fn(
            base_year_fn(mapping, style),
            plan.year_suffixes.get(item.source_id, ""),
        )
        name_runs, year = ctr_in_text_name_and_year(mapping, base_name=c_name, year=raw_year)
        loc = format_locator_ctr(
            item.locator,
            page_single=str(style["page_single"]),
            page_range=str(style["page_range"]),
        )
        prim_author = item.secondary_of.author.strip() if item.secondary_of else None
        prim_year = item.secondary_of.year.strip() if item.secondary_of else None
        rows.append(
            _ClusterRow(
                index=idx,
                cite_name=c_name,
                name_runs=name_runs,
                sort_name=sort_name(mapping),
                year=year,
                raw_year=raw_year,
                locator=loc,
                prefix=item.prefix.strip(),
                suffix=item.suffix.strip(),
                prim_author=prim_author or None,
                prim_year=prim_year or None,
            )
        )

    if len(rows) > 1:
        rows.sort(
            key=lambda row: (
                year_sort_key_fn(row.prim_year or row.raw_year),
                fold_sort_text(row.prim_author or row.sort_name),
                fold_sort_text(row.cite_name),
                row.index,
            )
        )

    if len(rows) == 1:
        final_runs = _render_single_row(rows[0], form=form, suppress_author=cluster.suppress_author)
    else:
        sep_str = str(style["citation_separator"])
        final_runs = [TextRun("(")]
        for r_idx, row in enumerate(rows):
            if r_idx > 0:
                final_runs.append(TextRun(sep_str))
            final_runs.extend(_inside_runs(row, suppress_author=cluster.suppress_author))
        final_runs.append(TextRun(")"))

    runs = merge_runs(italicize_et_al_runs(final_runs))
    return RenderedCitation(
        inline_runs=runs,
        note_runs=(),
        placement="inline",
        replaces_sentence_author=False,
    )
