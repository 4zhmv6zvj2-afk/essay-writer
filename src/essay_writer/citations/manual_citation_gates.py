"""Gate 1 auditing, export notes, and reviewer summaries for double-locked manual citations."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, Final

from camp_cite import (
    CitationCluster,
    CitationItem,
    SourceCard,
    StylePlugin,
    get_style,
    mapping_to_source_card,
)
from essay_writer.citations.manual_citations import (
    PartitionedCitationPlan,
    plan_document_with_manual_partition,
)
from essay_writer.citations.record_mapping import evidence_record_to_mapping
from essay_writer.domain.ir import (
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
    normalize_referencing_style,
)

__all__ = [
    "audit_cited_sources_lean_and_manual",
    "build_reviewer_manual_citations_summary",
    "manual_citation_export_note",
    "render_citation_surface_for_record",
]

_STYLE_DISPLAY: Final[dict[str, str]] = {
    "harvard_ctr": "Harvard (Cite Them Right, UK)",
    "harvard_au": "Harvard (Australian / UNSW)",
    "apa7": "APA 7th Edition",
}


def manual_citation_export_note(count: int) -> str:
    """Return the exact student-facing export note for active manual citations."""
    if count <= 0:
        return ""
    if count == 1:
        return "1 citation entered manually, not checked."
    return f"{count} citations entered manually, not checked."


def _records_to_cards(records: Sequence[EvidenceRecord]) -> list[SourceCard]:
    return [
        mapping_to_source_card(evidence_record_to_mapping(rec), source_id=rec.source_id)
        for rec in records
    ]


def _partition_cited_records(
    cited_ids: Sequence[str],
    *,
    evidence: EvidenceCatalog | None,
    referencing_style: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
) -> tuple[str, list[EvidenceRecord], PartitionedCitationPlan | None]:
    if not cited_ids or evidence is None or not evidence.records:
        return normalize_referencing_style(referencing_style), [], None
    canon_style = normalize_referencing_style(referencing_style)
    cited_records = [
        rec
        for sid in dict.fromkeys(cited_ids)
        if (rec := evidence.get(sid)) is not None and not rec.retracted
    ]
    if not cited_records:
        return canon_style, [], None
    plugin = get_style(canon_style)
    partitioned = plan_document_with_manual_partition(
        plugin,
        _records_to_cards(cited_records),
        (),
        style_id=canon_style,
        manual_citations=manual_citations,
    )
    return canon_style, cited_records, partitioned


def audit_cited_sources_lean_and_manual(
    cited_ids: Sequence[str],
    *,
    evidence: EvidenceCatalog | None,
    referencing_style: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
) -> tuple[list[GateFinding], int]:
    """Emit Gate 1 blockers for refused sources without manual entries and advisories for active manual citations."""
    canon_style, cited_records, partitioned = _partition_cited_records(
        cited_ids,
        evidence=evidence,
        referencing_style=referencing_style,
        manual_citations=manual_citations,
    )
    if partitioned is None:
        return [], 0
    style_name = _STYLE_DISPLAY.get(canon_style, canon_style)
    findings: list[GateFinding] = []
    manual_count = 0

    for rec in cited_records:
        sid = rec.source_id
        if sid in partitioned.refused_without_manual_ids:
            diags = partitioned.lean_diagnostics_by_id.get(sid, ())
            reason = diags[0].message if diags and diags[0].message else ""
            detail = f" ({reason})" if reason else ""
            findings.append(
                GateFinding(
                    code="citation-refused-unsupported",
                    severity="blocker",
                    gate_group="citation",
                    message=(
                        f"Source @{sid} cannot be formatted automatically in {style_name}{detail}."
                    ),
                    remediation=(
                        "Open Sources & Citations to enter a manual citation for this unsupported "
                        "source, or switch to a supported referencing style."
                    ),
                )
            )
        elif sid in partitioned.active_manual_by_id:
            manual_count += 1
            findings.append(
                GateFinding(
                    code="citation-manual-unverified",
                    severity="advisory",
                    gate_group="citation",
                    message=(
                        f"Source @{sid} uses a Manual / unverified citation entered by you and "
                        "was not checked by Camp Cite."
                    ),
                    remediation=(
                        "Check the in-text citation and reference list entry against your "
                        "university style guide before submitting."
                    ),
                )
            )
    return findings, manual_count


def build_reviewer_manual_citations_summary(
    cited_ids: Sequence[str],
    *,
    evidence: EvidenceCatalog | None,
    referencing_style: str,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None = None,
    scrub_fn: Callable[[str], str] | None = None,
) -> tuple[Mapping[str, str], ...]:
    """Return read-only ``Manual / unverified`` reviewer context entries for active manual citations."""
    if not manual_citations:
        return ()
    _canon_style, cited_records, partitioned = _partition_cited_records(
        cited_ids,
        evidence=evidence,
        referencing_style=referencing_style,
        manual_citations=manual_citations,
    )
    if partitioned is None or not partitioned.active_manual_by_id:
        return ()
    scrubber: Callable[[str], str] = scrub_fn if scrub_fn is not None else (lambda s: s)
    rows: list[Mapping[str, str]] = []
    for rec in cited_records:
        entry = partitioned.active_manual_by_id.get(rec.source_id)
        if entry is None:
            continue
        rows.append(
            MappingProxyType(
                {
                    "source_id": entry.source_id,
                    "style_id": entry.style_id,
                    "label": "Manual / unverified",
                    "in_text": entry.in_text,
                    "reference_text": scrubber(entry.reference_text),
                    "note": "Entered manually by the student; not checked by Camp Cite.",
                }
            )
        )
    return tuple(rows)


def render_citation_surface_for_record(
    source_id: str,
    plugin: StylePlugin,
    partitioned: PartitionedCitationPlan | None,
) -> tuple[str, str]:
    """Return ``(rendered_inline_text, manual_fallback_title)`` for one source card."""
    if partitioned is None:
        return "", ""
    manual_entry = partitioned.active_manual_by_id.get(source_id)
    if manual_entry is not None:
        rendered = manual_entry.in_text.strip()
        inner = (
            rendered[1:-1].strip()
            if rendered.startswith("(") and rendered.endswith(")")
            else rendered
        )
        return rendered, inner
    plan = partitioned.lean_plan
    if plan is None or source_id not in plan.cards:
        return "", ""
    cluster = CitationCluster(
        occurrence_id="first",
        form="parenthetical",
        items=(CitationItem(source_id=source_id),),
        position_index=0,
    )
    try:
        return plugin.render_cluster(cluster, plan).inline_text.strip(), ""
    except ValueError:
        return "", ""


def collect_surface_lists_for_record(
    rec: EvidenceRecord,
    *,
    is_legislation: bool,
    year_suffix: str,
    fallback_nd: str,
    base_year_raw: str,
    base_year_norm: str,
    plugin: StylePlugin,
    partitioned: PartitionedCitationPlan | None,
    extract_fn: Any,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Return deduplicated ``(authors, years, title_only)`` surfaces for one record."""
    rendered_authors: list[str] = []
    rendered_years: list[str] = [base_year_raw]
    title_only: list[str] = []
    if year_suffix and not base_year_norm.endswith(year_suffix):
        rendered_years.append(f"{base_year_norm}{year_suffix}")
    rendered, manual_fallback = render_citation_surface_for_record(
        rec.source_id, plugin, partitioned
    )
    if rendered:
        r_auth, r_yr, r_title = extract_fn(rendered, plugin, is_legislation=is_legislation)
        rendered_authors.extend(r_auth)
        rendered_years.extend(r_yr)
        title_only.extend(r_title)
        if manual_fallback and not r_auth:
            title_only.append(manual_fallback)
    if is_legislation:
        for legal_surface in (rec.short_title.strip(), rec.title.strip()):
            if legal_surface:
                title_only.append(legal_surface)
    return (
        tuple(dict.fromkeys(a for a in rendered_authors if a)),
        tuple(dict.fromkeys(y for y in rendered_years if y)),
        tuple(dict.fromkeys(t for t in title_only if t)),
    )
