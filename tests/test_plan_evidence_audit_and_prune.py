"""Tests for PR 2: plan-level evidence auditing, prune_evidence, save_evidence enrichment, and plan-ranked downloads."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types

import essay_writer.engine.research_ops as research_ops
from essay_writer.diagnostics.incident import incident_path
from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    RubricRow,
    SectionIR,
    SentenceUnit,
    VisualBlock,
    WordBand,
)
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    audit_claim_graph_evidence,
    rank_and_filter_candidates,
    score_candidate_relevance,
)
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_SPECS,
    WRITER_TOOL_SPECS,
    build_vnext_writer_server,
    dispatch_writer_tool,
)
from essay_writer.research.search_state import save_search_card
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir

_NUMERIC_SCORE_RE = re.compile(
    r"(?:\bscore\s*[:=]|\b0\.\d{2,}\b|\b\d{1,3}\s*/\s*100\b|\b\d{1,3}\s+out\s+of\s+100\b)",
    re.IGNORECASE,
)
_FORBIDDEN_STUDENT_TOKENS = (
    "Traceback",
    "sqlite3",
    "EQR",
    "ir_sha256",
    "base_ir_sha256",
    "ManuscriptIR",
    "SequenceStore",
    "pending_tx",
    "previewFingerprint",
    "ClaimGraph",
    "EvidenceCatalog",
)


def _sample_contract(module: str = "URB8100") -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing reduce vehicle emissions fairly?",
        word_band=WordBand(min_words=50, max_words=2500, target_words=1500),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=50.0,
                top_band_description="Weigh empirical transport evidence and distributional equity.",
            ),
        ),
        gather_floor=4,
    )


def _plant_pdfs(folder: Path) -> None:
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic fell 18 percent in the inner charging zone.",
                ],
                ["13", "Bus speeds rose across central junctions after congestion pricing began."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Rural Commuter Equity Impacts",
                    "Outer commuters without rail faced higher weekly fares.",
                ],
                ["6", "Targeted rural bus rebates reduced regressive commuter costs."],
            ]
        )
    )
    (sources_dir / "spare-2022.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "9",
                    "Unused Transit Parking Study",
                    "Park-and-ride lot occupancy rose slightly near outer highways.",
                ]
            ]
        )
    )


def _sample_evidence_records_dicts() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "S1",
            "title": "Urban Congestion Pricing in Practice",
            "authors": ["Smith, J."],
            "year": "2023",
            "doi": "10.1000/example.s1",
            "locator": "sources/smith-2023.pdf",
            "printed_pages": ["12", "13"],
            "quotes": ["Peak traffic fell 18 percent in the inner charging zone."],
            "key_findings": ["Peak vehicle emissions and congestion dropped in central roads."],
            "journal": "Transport Policy",
        },
        {
            "source_id": "S2",
            "title": "Rural Commuter Equity Impacts",
            "authors": ["Jones, A."],
            "year": "2024",
            "locator": "sources/jones-2024.pdf",
            "printed_pages": ["5", "6"],
            "quotes": ["Outer commuters without rail faced higher weekly fares."],
            "key_findings": ["Targeted rural bus rebates offset regressive commuter costs."],
            "journal": "Journal of Transport Geography",
        },
        {
            "source_id": "S3",
            "title": "Unused Transit Parking Study",
            "authors": ["Taylor, R."],
            "year": "2022",
            "doi": "10.1000/example.s3",
            "locator": "sources/spare-2022.pdf",
            "printed_pages": ["9"],
            "quotes": ["Park-and-ride lot occupancy rose slightly near outer highways."],
            "key_findings": ["Outer park-and-ride occupancy rose mildly."],
            "journal": "Transport Notes",
        },
    ]


def _assert_plain_student_text(text: str) -> None:
    assert isinstance(text, str) and text.strip()
    assert _NUMERIC_SCORE_RE.search(text) is None, f"Numeric score leaked: {text!r}"
    for tok in _FORBIDDEN_STUDENT_TOKENS:
        assert tok not in text, f"Forbidden internal token {tok!r} leaked in: {text!r}"


# ---------------------------------------------------------------------------
# 1. RelevanceContext.section_claims boost
# ---------------------------------------------------------------------------


def test_section_claims_boost_plan_relevant_candidates_without_rescuing_boilerplate() -> None:
    ctx_base = RelevanceContext(
        question="Does urban congestion pricing reduce vehicle emissions?",
    )
    ctx_with_claims = RelevanceContext(
        question="Does urban congestion pricing reduce vehicle emissions?",
        section_claims=(
            "Targeted rural bus rebates offset regressive commuter costs in outer boroughs.",
        ),
    )

    plan_aligned = {
        "title": "Targeted Rural Bus Rebates for Outer Commuters",
        "abstract": (
            "We evaluate rural bus rebates designed to offset regressive commuter costs "
            "for households living outside metropolitan rail corridors."
        ),
    }
    generic_urban = {
        "title": "Urban Land Use Zoning History",
        "abstract": (
            "A historical overview of urban land use zoning ordinances in twentieth-century "
            "port towns with limited attention to transport finance."
        ),
    }
    boilerplate_unrelated = {
        "title": "Quantum Lattice Study Framework Analysis",
        "abstract": (
            "This study presents a research framework and empirical analysis model of "
            "superconducting qubits in cryogenic microwave resonators."
        ),
    }

    assert score_candidate_relevance(plan_aligned, ctx_with_claims).band != "off_topic"
    assert score_candidate_relevance(boilerplate_unrelated, ctx_with_claims).band == "off_topic"

    ranked = rank_and_filter_candidates([generic_urban, plan_aligned], ctx_with_claims)
    assert ranked[0]["title"] == plan_aligned["title"]

    # Without section_claims, plan_aligned had no overlap with the base question.
    assert score_candidate_relevance(plan_aligned, ctx_base).band == "off_topic"


# ---------------------------------------------------------------------------
# 2. audit_claim_graph_evidence unit tests
# ---------------------------------------------------------------------------


def test_audit_claim_graph_evidence_none_catalog_returns_single_advisory() -> None:
    graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing lowers emissions when paired with bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Inner road pricing lowers peak car traffic.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="12"),
                    EvidenceSpanRef(source_id="S2", page="5"),
                ),
            ),
        ),
    )
    findings = audit_claim_graph_evidence(graph, None, _sample_contract())
    assert len(findings) == 1
    f = findings[0]
    assert f.code == "plan-evidence-unverifiable-no-catalog"
    assert f.gate_group == "claim_graph"
    assert f.severity == "advisory"
    _assert_plain_student_text(f.message)
    _assert_plain_student_text(f.remediation)


def test_audit_claim_graph_evidence_structural_relevance_coverage_quotes_and_unused() -> None:
    contract = _sample_contract()
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                printed_pages=("12", "13"),
                key_findings=("Peak vehicle emissions dropped 18 percent in central zones.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Deep Sea Hydrothermal Vent Mineralogy",
                authors=("Coral, M.",),
                year="2021",
                printed_pages=("40", "41"),
                key_findings=("Sulfide chimney precipitates form around volcanic ocean vents.",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Retracted Traffic Simulation",
                authors=("Bad, A.",),
                year="2020",
                printed_pages=("1", "2"),
                retracted=True,
            ),
            EvidenceRecord(
                source_id="S4",
                title="Feeder Bus Electrification",
                authors=("Patel, N.",),
                year="2024",
                printed_pages=("7", "8"),
                key_findings=("Electric feeder buses improve outer commuter reliability.",),
            ),
            EvidenceRecord(
                source_id="S5",
                title="Unused Urban Emissions Dataset",
                authors=("Unused, U.",),
                year="2023",
                printed_pages=("3",),
                key_findings=("Longitudinal vehicle emissions inventory.",),
            ),
            EvidenceRecord(
                source_id="S6",
                title="Retracted Unused Paper",
                authors=("Old, O.",),
                year="2019",
                retracted=True,
            ),
        )
    )

    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces emissions when paired with bus investment.",
        nodes=(
            # Valid source S1, unprinted page 99, plus grounded hyphen-wrapped quote and ungrounded quote
            ClaimNode(
                claim_id="c1",
                section_id="sec-valid",
                claim_text="Urban congestion pricing cuts peak vehicle emissions across inner zones.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="99",
                        quote_or_fact=(
                            'Found "congestion pricing reduced peak emissions" and also claimed '
                            '"this invented quotation never appears anywhere in the PDF".'
                        ),
                    ),
                ),
            ),
            # Valid non-page locator on S4 -> no unprinted-page warning; partial/weak overlap -> no weak coverage
            ClaimNode(
                claim_id="c2",
                section_id="sec-partial",
                claim_text="Electric feeder buses help outer commuters reach work reliably.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S4",
                        page="Chapter 2",
                        quote_or_fact='Short "tiny quote" ignored.',
                    ),
                ),
            ),
            # Off-topic source S2 even though quote_or_fact copies S2's own geology words!
            # And S2 is the ONLY known active source in sec-offtopic -> triggers section-weak-coverage.
            ClaimNode(
                claim_id="c3",
                section_id="sec-offtopic",
                claim_text="Congestion pricing revenue funds affordable metropolitan rail.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S2",
                        page="40",
                        quote_or_fact="Sulfide chimney precipitates form around hydrothermal ocean vents.",
                    ),
                ),
            ),
            # Unknown source S99 and retracted source S3
            ClaimNode(
                claim_id="c4",
                section_id="sec-bad-refs",
                claim_text="Traffic models must be checked carefully.",
                rhetorical_move="method_critique",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S99", page="4"),
                    EvidenceSpanRef(source_id="S3", page="1"),
                ),
            ),
        ),
    )

    source_texts = {
        "S1": (
            "[p. 12]\n"
            "In central corridors, conges-\ntion pricing   reduced peak emissions markedly.\n"
        ),
    }

    findings = audit_claim_graph_evidence(
        graph,
        catalog,
        contract,
        source_texts_by_id=source_texts,
    )

    codes = [f.code for f in findings]
    assert "plan-evidence-unprinted-page" in codes
    assert "plan-evidence-ungrounded-quote" in codes
    assert "plan-evidence-off-topic-source" in codes
    assert "plan-evidence-section-weak-coverage" in codes
    assert "plan-evidence-unknown-source" in codes
    assert "plan-evidence-retracted-source" in codes
    assert "plan-evidence-unused-sources" in codes

    # Only the ungrounded quote should trigger plan-evidence-ungrounded-quote (not the hyphen-wrapped one).
    quote_findings = [f for f in findings if f.code == "plan-evidence-ungrounded-quote"]
    assert len(quote_findings) == 1
    assert "invented quotation" in quote_findings[0].excerpt

    # Section weak coverage must flag ONLY sec-offtopic (never sec-valid, sec-partial, or sec-bad-refs).
    weak_sec_findings = [f for f in findings if f.code == "plan-evidence-section-weak-coverage"]
    assert [f.section_id for f in weak_sec_findings] == ["sec-offtopic"]

    # Unused sources must list S5 (active) and NOT S6 (retracted).
    unused_findings = [f for f in findings if f.code == "plan-evidence-unused-sources"]
    assert len(unused_findings) == 1
    assert "S5" in unused_findings[0].message
    assert "S6" not in unused_findings[0].message

    # Every finding must be claim_graph + advisory + plain student English + zero numeric scores.
    for f in findings:
        assert f.gate_group == "claim_graph"
        assert f.severity == "advisory"
        _assert_plain_student_text(f.message)
        if f.remediation:
            _assert_plain_student_text(f.remediation)


def test_audit_claim_graph_evidence_accepts_curly_quotes_and_never_flags_weak_section() -> None:
    contract = _sample_contract()
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Feeder Bus Reliability",
                authors=("Lee, K.",),
                year="2024",
                printed_pages=("4",),
                key_findings=("Bus reliability improved slightly in urban areas.",),
            ),
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing supports bus reliability.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Urban bus reliability improves under congestion pricing.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="4",
                        quote_or_fact="\u201cBus reliability improved slightly in urban areas\u201d",
                    ),
                ),
            ),
        ),
    )
    findings = audit_claim_graph_evidence(
        graph,
        catalog,
        contract,
        source_texts_by_id={"S1": "Bus reliability improved slightly in urban areas."},
    )
    assert findings == []


# ---------------------------------------------------------------------------
# 3. MCP tool wiring: save_claim_graph, lint_claim_graph, approve_plan & elicitation
# ---------------------------------------------------------------------------


def test_claim_graph_audit_wired_into_save_lint_approve_and_elicitation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8101-1"
    folder = sequence_dir("URB8101", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8101"), actor="assistant")

    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts(),
        },
    )
    assert res_ev.is_error is False

    # Save a claim graph that leaves S3 unused and cites an unprinted page on S1.
    nodes = [
        {
            "claim_id": "c1",
            "section_id": "sec-1",
            "claim_text": "Urban congestion pricing reduces peak vehicle emissions.",
            "rhetorical_move": "argument",
            "evidence_refs": [{"source_id": "S1", "page": "77"}],
        },
        {
            "claim_id": "c2",
            "section_id": "sec-2",
            "claim_text": "Rural bus rebates reduce regressive commuter costs.",
            "rhetorical_move": "counter_evidence",
            "evidence_refs": [{"source_id": "S2", "page": "5"}],
        },
    ]
    res_save = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "thesis_or_purpose": "Urban congestion pricing works best with rural bus rebates.",
            "nodes": nodes,
        },
    )
    assert res_save.is_error is False
    assert res_save.structured_content is not None
    save_codes = {w["code"] for w in res_save.structured_content["data"]["lint_warnings"]}
    assert "plan-evidence-unprinted-page" in save_codes
    assert "plan-evidence-unused-sources" in save_codes

    res_lint = dispatch_writer_tool(
        "essay_research",
        {"action": "lint_claim_graph", "essay_id": seq_id},
    )
    assert res_lint.is_error is False
    assert res_lint.structured_content is not None
    lint_codes = {w["code"] for w in res_lint.structured_content["data"]["lint_warnings"]}
    assert "plan-evidence-unprinted-page" in lint_codes
    assert "plan-evidence-unused-sources" in lint_codes

    # Staged preview on approve_plan attaches plan_evidence_warnings and includes preview note.
    res_staged = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_staged.is_error is False
    assert res_staged.structured_content is not None
    staged_data = res_staged.structured_content["data"]
    assert staged_data["staged"] is True
    assert {w["code"] for w in staged_data["plan_evidence_warnings"]} >= {
        "plan-evidence-unprinted-page",
        "plan-evidence-unused-sources",
    }
    diff_preview = staged_data["confirmation"]["pending"]["diff_preview"]
    assert "S3" in diff_preview or "page" in diff_preview.casefold()
    _assert_plain_student_text(diff_preview)

    # Live MCP elicitation passthrough preserves plan_evidence_warnings on confirm!
    class _FakeSession:
        def __init__(self) -> None:
            self.client_params = SimpleNamespace(capabilities={"elicitation": {"form": {}}})

        async def elicit_form(self, **_kwargs: Any) -> types.ElicitResult:
            return types.ElicitResult(action="accept", content={"decision": "confirm"})

    writer_srv = build_vnext_writer_server()
    call_handler = writer_srv.get_request_handler("tools/call")
    assert call_handler is not None

    async def _run_elicit() -> types.CallToolResult:
        ctx = SimpleNamespace(session=_FakeSession(), request_id="req-plan-warn", meta=None)
        return await call_handler.handler(
            ctx,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_research",
                arguments={"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
            ),
        )

    res_elicit = anyio.run(_run_elicit)
    assert res_elicit.is_error is False
    assert res_elicit.structured_content is not None
    elicit_data = res_elicit.structured_content["data"]
    assert elicit_data["elicitation_resolved"] is True
    assert elicit_data["plan_approved"] is True
    assert {w["code"] for w in elicit_data["plan_evidence_warnings"]} >= {
        "plan-evidence-unprinted-page",
        "plan-evidence-unused-sources",
    }

    # Immediate approve_plan also attaches plan_evidence_warnings.
    res_imm = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id},
    )
    assert res_imm.is_error is False
    assert res_imm.structured_content is not None
    imm_data = res_imm.structured_content["data"]
    assert imm_data["staged"] is False
    assert imm_data["plan_approved"] is True
    assert {w["code"] for w in imm_data["plan_evidence_warnings"]} >= {
        "plan-evidence-unprinted-page",
        "plan-evidence-unused-sources",
    }


# ---------------------------------------------------------------------------
# 4. prune_evidence: validation, refusals, archived guard, pre-draft & post-draft
# ---------------------------------------------------------------------------


def test_prune_evidence_validation_and_in_use_refusals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8102-1"
    folder = sequence_dir("URB8102", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    # 1. Missing catalog refusal.
    res_no_cat = dispatch_writer_tool(
        "essay_research",
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["S3"]},
    )
    assert res_no_cat.is_error is True
    assert res_no_cat.structured_content is not None
    assert res_no_cat.structured_content["ok"] is False
    _assert_plain_student_text(res_no_cat.structured_content["summary"])

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8102"), actor="assistant")
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts(),
        },
    )
    assert res_ev.is_error is False
    initial_sha = store.load_evidence().catalog_sha256  # type: ignore[union-attr]

    # 2. Missing / empty drop_source_ids -> clean refusal.
    for bad_args in (
        {"action": "prune_evidence", "essay_id": seq_id},
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": []},
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["   "]},
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": "S3"},
    ):
        res_bad = dispatch_writer_tool("essay_research", bad_args)
        assert res_bad.is_error is True
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == "invalid-input"
        _assert_plain_student_text(res_bad.structured_content["summary"])

    # 3. Cited in ClaimGraph -> evidence-source-in-use refusal + incident + catalog unchanged.
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Urban congestion pricing reduces emissions.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Pricing reduces inner traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )
    res_in_graph = dispatch_writer_tool(
        "essay_research",
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["S1", "S3"]},
    )
    assert res_in_graph.is_error is True
    assert res_in_graph.structured_content is not None
    assert res_in_graph.structured_content["error_code"] == "evidence-source-in-use"
    _assert_plain_student_text(res_in_graph.structured_content["summary"])
    _assert_plain_student_text(res_in_graph.structured_content["next_step"])
    assert store.load_evidence().catalog_sha256 == initial_sha  # type: ignore[union-attr]
    assert len(store.load_evidence().records) == 3  # type: ignore[union-attr]

    inc_lines = [
        json.loads(line)
        for line in incident_path().read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        row.get("code") == "evidence-source-in-use"
        and row.get("disposition") == "refuse"
        and row.get("tool") == "essay_research"
        for row in inc_lines
    )

    # 4. Cited in ManuscriptIR via locked_citations, inline anchor text, and visual.label_citations.
    # First clear ClaimGraph citation of S1 by replacing it with a node citing nothing (case_analysis),
    # so S1 is tested strictly via ManuscriptIR locked_citations!
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Urban congestion pricing reduces emissions.",
            nodes=(
                ClaimNode(
                    claim_id="c-case",
                    section_id="sec-1",
                    claim_text="Case study framing for urban charging.",
                    rhetorical_move="case_analysis",
                    evidence_refs=(),
                ),
            ),
        ),
        actor="assistant",
    )
    contract_sha = store.load_contract().content_sha256()  # type: ignore[union-attr]
    ms = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=initial_sha,
        title="Urban Congestion Pricing",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=True,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s0",
                            text="Inner congestion dropped after launch.",
                            origin="assistant",
                            locked_citations=(CitationAnchor(source_id="S1", page="12"),),
                        ),
                        SentenceUnit(
                            sentence_id="s1",
                            text="Commuters faced higher fares [@S2, p. 5].",
                            origin="assistant",
                            locked_citations=(),
                        ),
                    ),
                ),
                visuals=(
                    VisualBlock(
                        visual_id="v1",
                        kind="table",
                        label="Summary of transit parking",
                        label_citations=(CitationAnchor(source_id="S3", page="9"),),
                        headers=("Metric", "Value"),
                        rows=(("Occupancy", "Up"),),
                    ),
                ),
            ),
        ),
    )
    store.save_manuscript(ms, actor="assistant")

    for sid in ("S1", "S2", "S3"):
        res_in_ms = dispatch_writer_tool(
            "essay_research",
            {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": [sid]},
        )
        assert res_in_ms.is_error is True
        assert res_in_ms.structured_content is not None
        assert res_in_ms.structured_content["error_code"] == "evidence-source-in-use"
        assert store.load_evidence().catalog_sha256 == initial_sha  # type: ignore[union-attr]


def test_prune_evidence_pre_draft_skips_pdf_reopen_and_post_draft_rebinds_manuscript(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8103-1"
    folder = sequence_dir("URB8103", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8103"), actor="assistant")
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts(),
        },
    )
    assert res_ev.is_error is False
    before_sha = store.load_evidence().catalog_sha256  # type: ignore[union-attr]

    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Urban congestion pricing reduces emissions.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Pricing reduces inner traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )

    # Prove surviving PDFs are NEVER re-opened or re-verified during prune_evidence.
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("verify_and_open_evidence must not be called by prune_evidence")

    monkeypatch.setattr(research_ops, "verify_and_open_evidence", _boom)

    # All-unknown drop_source_ids -> clean no-op without changing catalog_sha256 or requiring re-review.
    res_noop = dispatch_writer_tool(
        "essay_research",
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["S88"]},
    )
    assert res_noop.is_error is False
    assert res_noop.structured_content is not None
    noop_data = res_noop.structured_content["data"]
    assert noop_data["dropped_source_ids"] == []
    assert noop_data["unknown_source_ids"] == ["S88"]
    assert noop_data["remaining_source_count"] == 3
    assert noop_data["catalog_sha256"] == before_sha
    assert noop_data["re_review_required"] is False

    # Pre-draft prune: drops S3, reports S99 as unknown, re_review_required=False.
    res_prune = dispatch_writer_tool(
        "essay_research",
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["S3", "S99"]},
    )
    assert res_prune.is_error is False
    assert res_prune.structured_content is not None
    pdata = res_prune.structured_content["data"]
    assert pdata["dropped_source_ids"] == ["S3"]
    assert pdata["unknown_source_ids"] == ["S99"]
    assert pdata["remaining_source_count"] == 2
    assert pdata["remaining_source_ids"] == ["S1", "S2"]
    assert pdata["catalog_sha256"] != before_sha
    assert pdata["re_review_required"] is False

    # Post-draft prune: create and approve a manuscript citing only S1, then prune uncited S2.
    mid_sha = pdata["catalog_sha256"]
    contract_sha = store.load_contract().content_sha256()  # type: ignore[union-attr]
    ms = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=mid_sha,
        title="Urban Congestion Pricing",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=True,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s1",
                            text="Inner traffic dropped significantly [@S1, p. 12].",
                            origin="assistant",
                            locked_citations=(CitationAnchor(source_id="S1", page="12"),),
                        ),
                    ),
                ),
            ),
        ),
    )
    store.save_manuscript(ms, actor="assistant")
    store.approve_draft_for_compile(ms.ir_sha256, actor="student")
    assert store.is_draft_approved_for_compile(ms.ir_sha256) is True

    res_post = dispatch_writer_tool(
        "essay_research",
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["S2"]},
    )
    assert res_post.is_error is False
    assert res_post.structured_content is not None
    post_data = res_post.structured_content["data"]
    assert post_data["dropped_source_ids"] == ["S2"]
    assert post_data["remaining_source_ids"] == ["S1"]
    assert post_data["re_review_required"] is True

    latest_ms = store.load_latest_manuscript()
    assert latest_ms is not None
    assert latest_ms.evidence_sha256 == post_data["catalog_sha256"]
    assert latest_ms.ir_sha256 != ms.ir_sha256
    assert store.is_draft_approved_for_compile(latest_ms.ir_sha256) is False


def test_prune_evidence_blocked_on_archived_sequence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8104-1"
    folder = sequence_dir("URB8104", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8104"), actor="assistant")
    dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts(),
        },
    )

    store.mark_version_archived("c" * 64, actor="system")

    res_arch = dispatch_writer_tool(
        "essay_research",
        {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": ["S3"]},
    )
    assert res_arch.is_error is True
    assert res_arch.structured_content is not None
    assert res_arch.structured_content["error_code"] == "version-archived-readonly"


# ---------------------------------------------------------------------------
# 5. save_evidence enrichment: cited_by_count & qualitative source_relevance_by_id
# ---------------------------------------------------------------------------


def test_save_evidence_enriches_cited_by_and_returns_qualitative_relevance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8105-1"
    folder = sequence_dir("URB8105", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8105"), actor="assistant")

    # Plant search-results.json with DOI match for S1 and normalized-title match for S2.
    save_search_card(
        seq_id,
        {
            "openalex": {
                "hits": [
                    {
                        "doi": "https://doi.org/10.1000/EXAMPLE.S1",
                        "title": "Different Stored Title",
                        "cited_by_count": 245,
                        "abstract": (
                            "Empirical evaluation of urban congestion pricing showing sustained "
                            "vehicle emission drops across central metropolitan corridors."
                        ),
                        "primary_topic": {"display_name": "Urban Transport Economics"},
                    },
                    {
                        "title": "Rural Commuter Equity Impacts!",
                        "cited_by_count": 88,
                        "abstract": (
                            "Commuter equity analysis of rural bus rebates offsetting weekly "
                            "charges for outer-ring drivers."
                        ),
                        "primary_topic": "Transport Equity",
                    },
                ]
            }
        },
    )

    res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts(),
        },
    )
    assert res.is_error is False
    assert res.structured_content is not None
    data = res.structured_content["data"]

    assert data["study_quality_by_id"]["S1"]["cited_by_count"] == 245
    assert data["study_quality_by_id"]["S2"]["cited_by_count"] == 88
    assert data["study_quality_by_id"]["S3"]["cited_by_count"] is None

    rel_by_id = data["source_relevance_by_id"]
    assert set(rel_by_id) == {"S1", "S2", "S3"}
    assert rel_by_id["S1"]["band"] in {"strong", "partial"}
    for sid, entry in rel_by_id.items():
        assert set(entry) == {"band", "matched_terms", "title_only", "reason"}, sid
        assert entry["band"] in {"strong", "partial", "weak", "off_topic"}
        assert isinstance(entry["matched_terms"], list)
        assert isinstance(entry["title_only"], bool)
        _assert_plain_student_text(entry["reason"])


def test_save_evidence_succeeds_without_search_card_or_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8106-1"
    folder = sequence_dir("URB8106", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts()[:1],
        },
    )
    assert res.is_error is False
    assert res.structured_content is not None
    data = res.structured_content["data"]
    assert data["study_quality_by_id"]["S1"]["cited_by_count"] is None
    assert "source_relevance_by_id" not in data


# ---------------------------------------------------------------------------
# 6. download_remaining re-ranks leftovers against ClaimGraph while keeping overrides
# ---------------------------------------------------------------------------


def test_download_remaining_ranks_against_claim_graph_and_preserves_candidate_papers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8107-1"
    folder = sequence_dir("URB8107", 1)
    folder.mkdir(parents=True, exist_ok=True)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8107"), actor="assistant")
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Urban congestion pricing reduces emissions fairly when paired with rural bus rebates.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Targeted rural bus rebates offset regressive outer commuter fares.",
                    rhetorical_move="counter_evidence",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )

    save_search_card(
        seq_id,
        {
            "openalex": {
                "hits": [
                    {
                        "title": "Urban Zoning History",
                        "doi": "10.1000/example.zoning",
                        "pdf_url": "https://example.org/zoning.pdf",
                        "abstract": "Historical notes on urban zoning and building heights.",
                    },
                    {
                        "title": "Targeted Rural Bus Rebates and Commuter Equity",
                        "doi": "10.1000/example.rebates",
                        "pdf_url": "https://example.org/rebates.pdf",
                        "abstract": (
                            "Empirical study showing targeted rural bus rebates offset "
                            "regressive commuter fares in outer suburbs."
                        ),
                    },
                ]
            }
        },
    )

    res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "download_remaining",
            "essay_id": seq_id,
            "step": "preview",
            "candidate_papers": [
                {
                    "title": "Explicit Student Override Paper",
                    "url": "https://example.org/override.pdf",
                    "doi": "10.1000/example.override",
                }
            ],
        },
    )
    assert res.is_error is False
    assert res.structured_content is not None
    leftovers = res.structured_content["data"]["result"]["leftovers"]
    urls = [row["url"] for row in leftovers]
    assert urls[0] == "https://example.org/override.pdf"
    assert urls.index("https://example.org/rebates.pdf") < urls.index(
        "https://example.org/zoning.pdf"
    )


# ---------------------------------------------------------------------------
# 7. MCP tool surface contract: exact tool count == 8 and schema exposes prune_evidence
# ---------------------------------------------------------------------------


def test_mcp_surface_preserves_exact_tool_count_and_exposes_prune_evidence() -> None:
    assert len(WRITER_TOOL_SPECS) == 7
    assert len(REVIEWER_TOOL_SPECS) == 1
    research_spec = next(spec for spec in WRITER_TOOL_SPECS if spec.name == "essay_research")
    props = research_spec.input_schema["properties"]
    assert "prune_evidence" in props["action"]["enum"]
    drop_schema = props["drop_source_ids"]
    assert drop_schema["type"] == "array"
    assert drop_schema["items"] == {"type": "string"}
    assert set(drop_schema) <= {"type", "items", "description"}
    assert isinstance(drop_schema.get("description"), str) and drop_schema["description"].strip()
    assert "prune" in (research_spec.description or "").casefold()


# ---------------------------------------------------------------------------
# 8. Regression tests: heading/table citations, live PDF quote checks, sanitization, O(N) quote scan
# ---------------------------------------------------------------------------


def test_prune_evidence_refuses_sources_cited_in_heading_visual_headers_or_table_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8108-1"
    folder = sequence_dir("URB8108", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8108"), actor="assistant")
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts(),
        },
    )
    assert res_ev.is_error is False
    ev_sha = store.load_evidence().catalog_sha256  # type: ignore[union-attr]
    contract_sha = store.load_contract().content_sha256()  # type: ignore[union-attr]

    # S1 cited ONLY in section.heading, S2 cited ONLY in visual.headers, S3 cited ONLY in visual.rows.
    ms = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=ev_sha,
        title="Urban Congestion Pricing",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Inner Zone Effects [@S1, p. 12]",
                heading_locked_by_outline=True,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s1",
                            text="Central traffic patterns shifted after pricing began.",
                            origin="assistant",
                        ),
                    ),
                ),
                visuals=(
                    VisualBlock(
                        visual_id="v1",
                        kind="table",
                        label="Observed shifts across corridors",
                        headers=("Metric", "Outer Corridors [@S2, p. 5]"),
                        rows=(("Parking", "Higher lot use [@S3, p. 9]"),),
                    ),
                ),
            ),
        ),
    )
    store.save_manuscript(ms, actor="assistant")

    for sid in ("S1", "S2", "S3"):
        res = dispatch_writer_tool(
            "essay_research",
            {"action": "prune_evidence", "essay_id": seq_id, "drop_source_ids": [sid]},
        )
        assert res.is_error is True, f"Expected refusal for {sid}"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "evidence-source-in-use"
        assert store.load_evidence().catalog_sha256 == ev_sha  # type: ignore[union-attr]


def test_live_plan_audit_actions_flag_ungrounded_quotes_from_opened_pdfs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8109-1"
    folder = sequence_dir("URB8109", 1)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract("URB8109"), actor="assistant")
    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": _sample_evidence_records_dicts()[:1],
        },
    )
    assert res_ev.is_error is False

    nodes = [
        {
            "claim_id": "c1",
            "section_id": "sec-1",
            "claim_text": "Urban congestion pricing lowers peak vehicle emissions.",
            "rhetorical_move": "argument",
            "evidence_refs": [
                {
                    "source_id": "S1",
                    "page": "12",
                    "quote_or_fact": (
                        '"This fabricated quotation is completely absent from the opened PDF"'
                    ),
                }
            ],
        }
    ]
    res_save = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "thesis_or_purpose": "Urban congestion pricing lowers peak emissions.",
            "nodes": nodes,
        },
    )
    assert res_save.is_error is False
    assert res_save.structured_content is not None
    assert "plan-evidence-ungrounded-quote" in {
        w["code"] for w in res_save.structured_content["data"]["lint_warnings"]
    }

    res_lint = dispatch_writer_tool(
        "essay_research",
        {"action": "lint_claim_graph", "essay_id": seq_id},
    )
    assert res_lint.is_error is False
    assert res_lint.structured_content is not None
    assert "plan-evidence-ungrounded-quote" in {
        w["code"] for w in res_lint.structured_content["data"]["lint_warnings"]
    }

    res_approve = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_approve.is_error is False
    assert res_approve.structured_content is not None
    assert "plan-evidence-ungrounded-quote" in {
        w["code"] for w in res_approve.structured_content["data"]["plan_evidence_warnings"]
    }


def test_plan_audit_and_stop1_preview_sanitize_newlines_bidi_and_unicode_tags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB8110-1"
    folder = sequence_dir("URB8110", 1)
    folder.mkdir(parents=True, exist_ok=True)

    spoofed_title = "Marine Volcanoes\n- Fake preview line\u202e\U000e0041 " + ("X" * 160)
    contract = _sample_contract("URB8110")
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title=spoofed_title,
                authors=("Coral, M.",),
                year="2023",
                printed_pages=("4",),
            ),
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces emissions fairly.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Urban congestion pricing cuts peak car traffic.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="99\nspoof",
                        quote_or_fact='"Injected\nline\u202e\U000e0041 quote missing from source"',
                    ),
                ),
            ),
        ),
    )

    findings = audit_claim_graph_evidence(
        graph,
        catalog,
        contract,
        source_texts_by_id={"S1": "Unrelated geology text."},
    )
    assert findings
    for f in findings:
        for field_val in (f.message, f.excerpt):
            assert "\n" not in field_val
            assert "\r" not in field_val
            assert "\u202e" not in field_val
            assert "\U000e0041" not in field_val
    off_topic = [f for f in findings if f.code == "plan-evidence-off-topic-source"]
    assert len(off_topic) == 1
    assert len(off_topic[0].message) < 260

    store = SequenceStore(seq_id)
    store.save_contract(contract, actor="assistant")
    store.save_evidence(catalog, actor="assistant")
    store.save_claim_graph(graph, actor="assistant")

    res_staged = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert res_staged.is_error is False
    assert res_staged.structured_content is not None
    staged_data = res_staged.structured_content["data"]
    diff_preview = staged_data["confirmation"]["pending"]["diff_preview"]
    assert "\u202e" not in diff_preview
    assert "\U000e0041" not in diff_preview
    assert "\n- Fake preview line" not in diff_preview
    for w in staged_data["plan_evidence_warnings"]:
        assert "\n" not in w["message"]
        assert "\u202e" not in w["message"]
        assert "\U000e0041" not in w["message"]


def test_quote_span_extraction_is_linear_and_capped_at_20() -> None:
    contract = _sample_contract()
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                printed_pages=("12",),
            ),
        )
    )
    # 1. Pathological 25,000 empty straight quotes with zero curly quotes must run in O(N) << 0.5s.
    empty_quotes_blob = '""' * 25_000
    graph_empty = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces emissions.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Urban congestion pricing reduces peak traffic.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="12", quote_or_fact=empty_quotes_blob),
                ),
            ),
        ),
    )
    start = time.process_time()
    findings_empty = audit_claim_graph_evidence(
        graph_empty,
        catalog,
        contract,
        source_texts_by_id={"S1": "Urban congestion pricing lowered traffic."},
    )
    elapsed = time.process_time() - start
    assert elapsed < 2.0, f"Quote extraction took {elapsed:.3f}s (expected < 2.0s)"
    assert findings_empty == []

    # 2. More than 20 explicit long quotes in one quote_or_fact is capped at <= 20 findings.
    many_quotes = " ".join(
        f'"ungrounded quote number {idx:02d} absent from text"' for idx in range(30)
    )
    graph_many = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces emissions.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Urban congestion pricing reduces peak traffic.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="12", quote_or_fact=many_quotes),
                ),
            ),
        ),
    )
    findings_many = audit_claim_graph_evidence(
        graph_many,
        catalog,
        contract,
        source_texts_by_id={"S1": "Urban congestion pricing lowered traffic."},
    )
    quote_findings = [f for f in findings_many if f.code == "plan-evidence-ungrounded-quote"]
    assert len(quote_findings) == 20
