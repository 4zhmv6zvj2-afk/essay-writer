"""Read-only context helpers for independent review inspection and verdict building."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from essay_writer.citations.manual_citation_gates import (
    build_reviewer_manual_citations_summary,
)
from essay_writer.domain.claim_audit import format_claim_support_note, short_citation_for_record
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimSupportNote,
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


def serialize_planned_claims_by_section(
    planned_claims_by_section: Mapping[str, tuple[Mapping[str, Any], ...]],
) -> dict[str, list[dict[str, Any]]]:
    """Serialize read-only planned claims grouped by section into JSON-safe dicts."""
    planned_out: dict[str, list[dict[str, Any]]] = {}
    for sec_id, items in planned_claims_by_section.items():
        serialized_claims: list[dict[str, Any]] = []
        for item in items:
            entry = dict(item)
            raw_refs = entry.get("evidence_refs")
            if isinstance(raw_refs, Sequence) and not isinstance(raw_refs, (str, bytes)):
                entry["evidence_refs"] = [dict(r) for r in raw_refs if isinstance(r, Mapping)]
            serialized_claims.append(entry)
        planned_out[sec_id] = serialized_claims
    return planned_out


def build_rubric_audit_checklist(
    contract: AssignmentContract | None,
) -> tuple[Mapping[str, Any], ...]:
    """Build qualitative rubric checklist entries for the independent reviewer seat."""
    return tuple(
        MappingProxyType(
            {
                "criterion": row.criterion,
                "weight_percent": row.weight_percent,
                "top_band_description": row.top_band_description,
                "guidance": (
                    "Give qualitative feedback on what is strong, what is weak, and what to fix "
                    "first against this criterion. Never output a mark out of 100 or predicted grade."
                ),
            }
        )
        for row in (contract.rubric_criteria if contract is not None else ())
    )


def build_claim_source_mismatch_finding(
    note: ClaimSupportNote,
    evidence: EvidenceCatalog | None,
) -> GateFinding:
    """Convert a blocker claim-support note into a structured citation gate finding."""
    rec = evidence.get(note.source_id) if evidence is not None else None
    short_cite = short_citation_for_record(rec, note.source_id)
    return GateFinding(
        code="claim-source-mismatch",
        severity="blocker",
        gate_group="citation",
        section_id=note.section_id,
        sentence_id=note.sentence_id,
        message=format_claim_support_note(note, short_citation=short_cite),
        excerpt=note.essay_claim[:180],
        remediation=(
            note.suggested_fix.strip()
            or "Change the sentence so it matches the opened paper, or cite a different paper."
        ),
    )
