"""Pure, zero-I/O claim-graph evidence auditing against saved catalogs and assignment contracts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import essay_writer.domain.relevance_scoring as relevance_scoring
from essay_writer.domain.grounding_index import SourceGroundingIndex
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    EvidenceCatalog,
    EvidenceRecord,
    GateFinding,
)
from essay_writer.domain.manuscript_codec import (
    find_quote_spans,
    is_non_page_locator,
    missing_printed_pages,
    normalize_quote_text,
)
from essay_writer.domain.relevance_models import (
    RelevanceContext,
    clamp_text,
    prepare_context_profile,
)
from essay_writer.domain.relevance_scoring import score_candidate_relevance
from essay_writer.domain.source_identity import sanitize_remote_text


def is_evidence_record_off_topic(
    record: EvidenceRecord,
    contract: AssignmentContract,
    *,
    section_claims: Sequence[str] = (),
) -> bool:
    """Return True when ``record`` scores ``off_topic`` against both ``contract`` and ``section_claims``."""
    cand = evidence_record_as_candidate(record)
    contract_ctx = RelevanceContext(
        question=contract.question,
        rubric_criteria=contract_rubric_criteria_texts(contract),
    )
    if score_candidate_relevance(cand, contract_ctx).band != "off_topic":
        return False
    clean_claims = tuple(c.strip() for c in section_claims if isinstance(c, str) and c.strip())
    if not clean_claims:
        return True
    for claim_text in clean_claims:
        if (
            score_candidate_relevance(cand, RelevanceContext(question=claim_text)).band
            != "off_topic"
        ):
            return False
    return True


def contract_rubric_criteria_texts(contract: AssignmentContract) -> tuple[str, ...]:
    """Flatten rubric criteria rows from ``contract`` into text strings for relevance context."""
    items: list[str] = []
    for row in contract.rubric_criteria:
        criterion = row.criterion.strip()
        desc = row.top_band_description.strip()
        if criterion and desc:
            items.append(f"{criterion}: {desc}")
        elif criterion:
            items.append(criterion)
        elif desc:
            items.append(desc)
    return tuple(items)


def evidence_record_as_candidate(rec: EvidenceRecord) -> dict[str, Any]:
    """Convert an ``EvidenceRecord`` into the candidate mapping shape used by relevance scoring."""
    title = rec.title.strip()
    subtitle = rec.subtitle.strip()
    if subtitle:
        title = f"{title}: {subtitle}" if title else subtitle
    notes = " ".join(
        part.strip()
        for part in (*rec.key_findings, *rec.quotes)
        if isinstance(part, str) and part.strip()
    )
    topic = " ".join(d.strip() for d in rec.descriptors if isinstance(d, str) and d.strip())
    return {
        "title": title,
        "abstract": notes,
        "primary_topic": topic,
        "journal": rec.journal or "",
    }


def audit_claim_graph_evidence(
    graph: ClaimGraph,
    evidence: EvidenceCatalog | None,
    contract: AssignmentContract | None = None,
    *,
    source_texts_by_id: Mapping[str, str] | None = None,
) -> list[GateFinding]:
    """Audit a ClaimGraph against its saved EvidenceCatalog and AssignmentContract.

    All findings are advisory ``claim_graph`` notes in plain student English with
    zero numeric relevance scores.
    """
    if evidence is None:
        return [
            GateFinding(
                code="plan-evidence-unverifiable-no-catalog",
                severity="advisory",
                gate_group="claim_graph",
                message=(
                    "Your verified source list is not saved yet, so cited sources and page "
                    "numbers in this argument plan could not be checked."
                ),
                remediation=(
                    "Save your verified sources first, then review this argument plan again."
                ),
            )
        ]

    findings: list[GateFinding] = []
    contract_ctx = (
        RelevanceContext(
            question=contract.question,
            rubric_criteria=contract_rubric_criteria_texts(contract),
        )
        if contract is not None
        else None
    )
    contract_profile = prepare_context_profile(contract_ctx) if contract_ctx is not None else None

    candidate_by_id: dict[str, dict[str, Any]] = {}
    safe_title_by_id: dict[str, str] = {}
    printed_pages_by_id: dict[str, frozenset[str]] = {}
    contract_off_by_id: dict[str, bool] = {}
    grounding_index = (
        SourceGroundingIndex(source_texts_by_id) if source_texts_by_id is not None else None
    )

    referenced_source_ids: set[str] = set()
    section_stats: dict[str, list[int]] = {}

    for node in graph.nodes:
        stats = section_stats.setdefault(node.section_id, [0, 0])
        claim_ctx = RelevanceContext(question=node.claim_text)
        claim_profile = prepare_context_profile(claim_ctx)

        for ref in node.evidence_refs:
            sid = ref.source_id
            referenced_source_ids.add(sid)
            rec = evidence.get(sid)
            if rec is None:
                findings.append(
                    GateFinding(
                        code="plan-evidence-unknown-source",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=node.section_id,
                        excerpt=sid,
                        message=(
                            f"Planned claim cites {sid}, which is not in your saved source list."
                        ),
                        remediation=(
                            f"Save {sid} to your verified sources or replace it with an existing "
                            "saved source."
                        ),
                    )
                )
                continue

            safe_title = safe_title_by_id.get(sid)
            if safe_title is None:
                safe_title = clamp_text(sanitize_remote_text(rec.title), 120)
                safe_title_by_id[sid] = safe_title

            if rec.retracted:
                findings.append(
                    GateFinding(
                        code="plan-evidence-retracted-source",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=node.section_id,
                        excerpt=sid,
                        message=(
                            f"Planned claim cites {sid} ({safe_title}), which is flagged as "
                            "retracted."
                        ),
                        remediation=(
                            f"Remove {sid} from this argument plan and replace it with an "
                            "unretracted source."
                        ),
                    )
                )
                continue

            page_spec = ref.page.strip() if isinstance(ref.page, str) else ""
            if page_spec and not is_non_page_locator(page_spec) and rec.printed_pages:
                printed_set = printed_pages_by_id.get(sid)
                if printed_set is None:
                    printed_set = frozenset(p.strip() for p in rec.printed_pages if p.strip())
                    printed_pages_by_id[sid] = printed_set
                missing = missing_printed_pages(page_spec, printed_set)
                if missing:
                    safe_page = clamp_text(sanitize_remote_text(page_spec), 60)
                    missing_str = ", ".join(sanitize_remote_text(m) for m in missing[:5])
                    findings.append(
                        GateFinding(
                            code="plan-evidence-unprinted-page",
                            severity="advisory",
                            gate_group="claim_graph",
                            section_id=node.section_id,
                            excerpt=f"{sid}, p. {safe_page}",
                            message=(
                                f"Planned page {safe_page} for {sid} ({safe_title}) was not found "
                                f"among its verified printed pages (missing: {missing_str})."
                            ),
                            remediation=(
                                f"Open {sid} and check the exact printed page number before drafting."
                            ),
                        )
                    )

            cand = candidate_by_id.get(sid)
            if cand is None:
                cand = evidence_record_as_candidate(rec)
                candidate_by_id[sid] = cand

            claim_verdict, _c_score, _c_cites = relevance_scoring.evaluate_candidate(
                cand, claim_ctx, claim_profile
            )
            claim_off = claim_verdict.band == "off_topic"
            if contract_ctx is not None and contract_profile is not None:
                contract_off = contract_off_by_id.get(sid)
                if contract_off is None:
                    c_verdict, _s, _c = relevance_scoring.evaluate_candidate(
                        cand, contract_ctx, contract_profile
                    )
                    contract_off = c_verdict.band == "off_topic"
                    contract_off_by_id[sid] = contract_off
                is_off_topic = contract_off and claim_off
            else:
                is_off_topic = claim_off

            stats[0] += 1
            if not is_off_topic:
                stats[1] += 1
            else:
                findings.append(
                    GateFinding(
                        code="plan-evidence-off-topic-source",
                        severity="advisory",
                        gate_group="claim_graph",
                        section_id=node.section_id,
                        excerpt=clamp_text(f"{sid}: {safe_title}", 180),
                        message=(
                            f"Source {sid} ({safe_title}) appears off-topic for both the "
                            "assignment question and this planned claim."
                        ),
                        remediation=(
                            f"Check whether {sid} directly supports this claim, or swap in a "
                            "more closely aligned source."
                        ),
                    )
                )

            if (
                grounding_index is not None
                and ref.quote_or_fact
                and ('"' in ref.quote_or_fact or "\u201c" in ref.quote_or_fact)
                and grounding_index.has_source(sid)
            ):
                quoted_spans = [
                    ref.quote_or_fact[start:end]
                    for start, end in find_quote_spans(
                        ref.quote_or_fact,
                        min_non_ws_chars=15,
                        max_spans=20,
                    )
                ]
                for span in quoted_spans:
                    norm_q = normalize_quote_text(span)
                    if norm_q and not grounding_index.contains_quote(sid, norm_q, normalized=True):
                        safe_span = clamp_text(sanitize_remote_text(span), 140)
                        findings.append(
                            GateFinding(
                                code="plan-evidence-ungrounded-quote",
                                severity="advisory",
                                gate_group="claim_graph",
                                section_id=node.section_id,
                                excerpt=f'{sid}: "{safe_span}"',
                                message=(
                                    f"A quoted wording planned for {sid} ({safe_title}) "
                                    "could not be matched in the opened source text."
                                ),
                                remediation=(
                                    f"Re-open {sid} to verify the exact wording verbatim "
                                    "or record it as a paraphrase without quotation marks."
                                ),
                            )
                        )

    for sec_id, (known_active, on_topic) in section_stats.items():
        if known_active > 0 and on_topic == 0:
            safe_sec_id = clamp_text(sanitize_remote_text(sec_id), 80)
            findings.append(
                GateFinding(
                    code="plan-evidence-section-weak-coverage",
                    severity="advisory",
                    gate_group="claim_graph",
                    section_id=sec_id,
                    message=(
                        f"Section '{safe_sec_id}' currently relies only on sources that appear "
                        "off-topic for both the assignment question and its planned claims."
                    ),
                    remediation=(
                        f"Link at least one closely aligned saved source to section '{safe_sec_id}' "
                        "before drafting."
                    ),
                )
            )

    unused_ids = [
        rec.source_id
        for rec in evidence.active_records()
        if rec.source_id not in referenced_source_ids
    ]
    if unused_ids:
        listed = ", ".join(unused_ids)
        findings.append(
            GateFinding(
                code="plan-evidence-unused-sources",
                severity="advisory",
                gate_group="claim_graph",
                excerpt=clamp_text(listed, 180),
                message=f"Saved source(s) not yet referenced in this argument plan: {listed}.",
                remediation=(
                    "Link these sources to planned section claims if you expect to cite them, "
                    "or remove unused sources from your saved source list before drafting."
                ),
            )
        )

    return findings
