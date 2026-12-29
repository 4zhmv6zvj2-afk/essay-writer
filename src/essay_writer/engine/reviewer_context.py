"""Read-only context helpers for independent review inspection and verdict building."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from essay_writer.citations.manual_citation_gates import (
    build_reviewer_manual_citations_summary,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    GateFinding,
)
from essay_writer.domain.source_relevance import sanitize_evidence_text
from essay_writer.student_voice import scrub_local_paths_preserving_urls


def build_planned_claims_by_section(
    claim_graph: ClaimGraph | None,
) -> Mapping[str, tuple[Mapping[str, Any], ...]]:
    """Project bounded, sanitized planned claims grouped by section for reviewer inspection."""
    if claim_graph is None or not claim_graph.nodes:
        return MappingProxyType({})
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for node in claim_graph.nodes:
        sec_key = sanitize_evidence_text(node.section_id, max_chars=80) or "unassigned"
        sec_claims = grouped.setdefault(sec_key, [])
        if len(sec_claims) >= 20:
            continue
        refs = tuple(
            MappingProxyType(
                {
                    "source_id": sanitize_evidence_text(ref.source_id, max_chars=40),
                    "page": sanitize_evidence_text(ref.page, max_chars=40) if ref.page else None,
                    "quote_or_fact": sanitize_evidence_text(ref.quote_or_fact, max_chars=200),
                }
            )
            for ref in node.evidence_refs[:6]
        )
        sec_claims.append(
            MappingProxyType(
                {
                    "claim_id": sanitize_evidence_text(node.claim_id, max_chars=80),
                    "rhetorical_move": node.rhetorical_move,
                    "claim_text": sanitize_evidence_text(node.claim_text, max_chars=300),
                    "student_note": (
                        sanitize_evidence_text(node.student_note, max_chars=200)
                        if node.student_note
                        else None
                    ),
                    "evidence_refs": refs,
                    "untrusted": True,
                }
            )
        )
    return MappingProxyType({sec_id: tuple(items) for sec_id, items in grouped.items()})


def build_reviewer_manual_summary_for_eval(
    cited_ids: tuple[str, ...],
    *,
    contract: AssignmentContract | None,
    evidence: EvidenceCatalog | None,
    manual_citations: Mapping[str, Mapping[str, Mapping[str, str]]] | None,
) -> tuple[Mapping[str, str], ...]:
    """Resolve active referencing style and return ``Manual / unverified`` reviewer entries."""
    ref_style = contract.referencing_style if contract is not None else "harvard_ctr"
    return build_reviewer_manual_citations_summary(
        cited_ids,
        evidence=evidence,
        referencing_style=ref_style,
        manual_citations=manual_citations,
        scrub_fn=scrub_local_paths_preserving_urls,
    )


def should_include_verdict_advisory(finding: GateFinding) -> bool:
    """Return True when a gate advisory must be carried onto the sealed review verdict."""
    return finding.gate_group in {"preservation", "stylometry"} or (
        finding.code == "citation-manual-unverified"
    )
