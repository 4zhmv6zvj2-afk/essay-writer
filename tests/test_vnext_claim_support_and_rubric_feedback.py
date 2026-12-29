"""TDD tests for PR 5: claim-to-source support checks and qualitative rubric examiner feedback."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types

from essay_writer.domain.claim_audit import (
    build_examiner_briefing,
    contains_numeric_grade_prediction,
    extract_claim_audit_items,
    extract_source_disagreements,
    format_claim_support_note,
    format_two_line_verification_note,
)
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ManuscriptIR,
    ReviewVerdict,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import skip_micro_writing_sheet
from essay_writer.engine.gates import GateReport
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_NAMES,
    WRITER_TOOL_NAMES,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    dispatch_writer_tool_async,
    vnext_instructions,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _plant_pdfs(folder: Path) -> None:
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak private car traffic fell 18 percent in the inner charging zone during weekday mornings.",
                    "No citywide ban on petrol vehicles was studied in this dataset.",
                ],
                [
                    "13",
                    "Bus lane speeds improved by 14 percent across central corridors after pricing launched.",
                ],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Rural Commuter Equity Impacts",
                    "Outer commuters without rail links paid higher weekly travel costs after cordon charges began.",
                ],
                [
                    "6",
                    "Targeted bus fare rebates offset most regressive costs for low-income workers.",
                ],
            ]
        )
    )


def _seed_project(
    root: Path,
    *,
    module: str = "URB7200",
    number: int = 1,
    include_counter: bool = True,
) -> tuple[str, Path, SequenceStore, AssignmentContract, ClaimGraph]:
    del root
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_pdfs(folder)
    store = SequenceStore(seq_id)

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing reduce emissions fairly?",
        word_band=WordBand(min_words=20, max_words=2000, target_words=1200),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=50.0,
                top_band_description="Weighs opposing empirical evidence and justifies a clear stance.",
            ),
            RubricRow(
                criterion="Use of evidence",
                weight_percent=50.0,
                top_band_description="Grounds every claim accurately in opened peer-reviewed sources.",
            ),
        ),
        gather_floor=2,
    )
    store.save_contract(contract, actor="student")

    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing in Practice",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    key_findings=(
                        "Peak private car traffic fell 18 percent in the inner charging zone.",
                        "Bus lane speeds improved by 14 percent across central corridors.",
                    ),
                    quotes=(
                        "Peak private car traffic fell 18 percent in the inner charging zone during weekday mornings.",
                    ),
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="12-13",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Rural Commuter Equity Impacts",
                    authors=("Jones, A.",),
                    year="2024",
                    locator="sources/jones-2024.pdf",
                    key_findings=(
                        "Outer commuters without rail links paid higher weekly travel costs.",
                        "Targeted bus fare rebates offset most regressive costs.",
                    ),
                    quotes=(
                        "Targeted bus fare rebates offset most regressive costs for low-income workers.",
                    ),
                    journal="Journal of Transport Geography",
                    volume="114",
                    issue="1",
                    pages="5-6",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")

    second_move = "counter_evidence" if include_counter else "argument"
    graph = ClaimGraph(
        thesis_or_purpose="Cordon charges cut peak traffic quickly when paired with rural bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Inner-city road pricing lowers weekday rush-hour car volume.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="12",
                        quote_or_fact="Peak private car traffic fell 18 percent.",
                    ),
                ),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-2",
                claim_text="Outer commuters without rail face higher weekly travel costs unless rebates exist.",
                rhetorical_move=second_move,  # type: ignore[arg-type]
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S2",
                        page="5",
                        quote_or_fact="Outer commuters paid higher weekly travel costs.",
                    ),
                ),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    return seq_id, folder, store, contract, graph


class _FakeElicitSession:
    def __init__(self, response: types.ElicitResult) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def elicit_form(
        self,
        message: str,
        requested_schema: dict[str, Any],
        related_request_id: Any = None,
    ) -> types.ElicitResult:
        self.calls.append(
            {
                "message": message,
                "requested_schema": requested_schema,
                "related_request_id": related_request_id,
            }
        )
        return self.response


# ---------------------------------------------------------------------------
# 1. Pure domain unit tests (zero-I/O)
# ---------------------------------------------------------------------------


def test_extract_source_disagreements_identifies_genuine_tension_and_returns_empty_when_sources_agree() -> (
    None
):
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing",
                authors=("Smith, J.",),
                year="2023",
                key_findings=("Peak car traffic dropped 18% in central corridors.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity",
                authors=("Jones, A.",),
                year="2024",
                key_findings=("Outer commuters without rail paid higher weekly fares.",),
            ),
        )
    )
    tension_graph = ClaimGraph(
        thesis_or_purpose="Cordon charges work when paired with bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Inner-city pricing reduces peak congestion.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-2",
                claim_text="Outer commuters face higher costs without rail.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
            ),
        ),
    )
    items = extract_source_disagreements(evidence, tension_graph)
    assert len(items) == 1
    assert items[0]["kind"] == "counter_evidence"
    combined = " ".join(item["summary"] for item in items)
    assert "Smith (2023)" in combined
    assert "Jones (2024)" in combined
    assert "sec-2" in combined

    # Genuine method_critique and multi-source synthesis tension remain surfaced.
    critique_and_synthesis_graph = ClaimGraph(
        thesis_or_purpose="Methodological differences explain diverging estimates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Small commuter survey sample limits generalisation.",
                rhetorical_move="method_critique",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-2",
                claim_text="Traffic gains contrast with rural fare burdens across the two studies.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="12"),
                    EvidenceSpanRef(source_id="S2", page="5"),
                ),
            ),
        ),
    )
    critique_items = extract_source_disagreements(evidence, critique_and_synthesis_graph)
    assert {item["kind"] for item in critique_items} == {"counter_evidence", "multi_source_tension"}

    # Plan with 2+ genuinely agreeing sources returns [] instead of fabricating a disagreement.
    agreeing_graph = ClaimGraph(
        thesis_or_purpose="Pricing and bus rebates complement each other.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Pricing reduces traffic.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-2",
                claim_text="Bus rebates help riders.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="6"),),
            ),
        ),
    )
    assert extract_source_disagreements(evidence, agreeing_graph) == []


def test_extract_claim_audit_items_page_and_keyword_matched_bounded_and_ignores_uncited() -> None:
    sec = parse_section_markdown(
        "sec-1",
        "Analysis",
        (
            "This introductory framing sentence has no citation at all. "
            "Cordon pricing cut rush-hour traffic substantially [@S1, p. 12]. "
            "Targeted rebates reduced regressive commuter costs [@S2]. "
            '"Peak private car traffic fell 18 percent in the inner charging zone." [@S1, p. 12]'
        ),
    )
    manuscript = ManuscriptIR(
        sequence_id="URB7200-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Pricing",
        sections=(sec,),
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing",
                authors=("Smith, J.",),
                year="2023",
                printed_pages=("12", "13"),
                key_findings=("Peak car traffic fell 18%.",),
                quotes=("Peak private car traffic fell 18 percent in the inner charging zone.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity",
                authors=("Jones, A.",),
                year="2024",
                printed_pages=("5", "6"),
                key_findings=("Targeted bus rebates offset regressive costs.",),
            ),
        )
    )
    long_filler = "Background methodology context. " * 40
    source_texts = {
        "S1": (
            f"11\n{long_filler}\n"
            "12\nPeak private car traffic fell 18 percent in the inner charging zone. "
            "No petrol ban was studied.\n"
            "13\nBus lane speeds improved across central corridors."
        ),
        "S2": (
            f"5\n{long_filler}\n"
            "6\nTargeted bus fare rebates offset most regressive commuter costs for workers."
        ),
    }

    items = extract_claim_audit_items(manuscript, evidence, source_texts, max_excerpt_chars=180)
    # Uncited first sentence is ignored; 3 cited sentences remain.
    assert len(items) == 3
    assert all("no citation at all" not in item["sentence_text"] for item in items)

    # First cited sentence: page-matched excerpt from p. 12, non-quote.
    first = items[0]
    assert first["has_direct_quote"] is False
    assert first["citations"][0]["source_id"] == "S1"
    assert first["citations"][0]["short_citation"] == "Smith (2023)"
    assert first["citations"][0]["excerpt_match_mode"] == "page"
    assert "Peak private car traffic fell 18 percent" in first["citations"][0]["opened_excerpt"]
    assert len(first["citations"][0]["opened_excerpt"]) <= 180

    # Second cited sentence: no page number -> keyword-matched excerpt from S2.
    second = items[1]
    assert second["has_direct_quote"] is False
    assert second["citations"][0]["source_id"] == "S2"
    assert second["citations"][0]["excerpt_match_mode"] == "keyword"
    assert "regressive commuter costs" in second["citations"][0]["opened_excerpt"]
    assert len(second["citations"][0]["opened_excerpt"]) <= 180

    # Third cited sentence: direct quote flagged accurately.
    third = items[2]
    assert third["has_direct_quote"] is True


@pytest.mark.parametrize(
    "bad_text",
    [
        "Overall this essay deserves 72/100.",
        "I estimate 68 / 100 on this rubric.",
        "Predicted grade: First",
        "Estimated mark: 68%",
        "Grade: 2:1",
        "Predicted score is strong.",
        "Score: 8/10 for critical analysis.",
        "Mark: 75 for evidence.",
        "This draft would score 74 out of 100.",
        "Likely grade: Upper Second (2:1).",
    ],
)
def test_contains_numeric_grade_prediction_rejects_scores_and_grade_predictions(
    bad_text: str,
) -> None:
    assert contains_numeric_grade_prediction(bad_text) is True


@pytest.mark.parametrize(
    "allowed_text",
    [
        "Critical evaluation (30%)",
        "Critical evaluation (30% weight)",
        "Argument and synthesis — weight 40%",
        "Band: Distinction (75%)",
        "Peak traffic fell 18% in the inner charging zone.",
        "Section 2 needs to weigh Jones (2024) directly against Smith (2023) before concluding.",
        "Fix first: expand the counter-evidence in Section 2 to address commuter equity.",
    ],
)
def test_contains_numeric_grade_prediction_allows_rubric_weights_and_prose(
    allowed_text: str,
) -> None:
    assert contains_numeric_grade_prediction(allowed_text) is False


def test_format_two_line_check_and_examiner_briefing() -> None:
    passing_gate = GateReport(
        ir_sha256="c" * 64,
        passed=True,
        blockers=(),
        advisories=(),
        polish_highlights=(),
        word_count=900,
        cited_ids=("S1", "S2"),
    )
    failing_gate = GateReport(
        ir_sha256="c" * 64,
        passed=False,
        blockers=(
            GateFinding(
                code="citation-quote-missing",
                severity="blocker",
                gate_group="citation",
                message="Direct quote not found in opened PDF @S1.",
            ),
        ),
        advisories=(),
        polish_highlights=(),
        word_count=900,
        cited_ids=("S1",),
    )
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing",
                authors=("Smith, J.",),
                year="2023",
            ),
        )
    )
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does congestion pricing reduce emissions fairly?",
        word_band=WordBand(min_words=100, max_words=2000, target_words=1200),
        cover_spec=CoverSpec(required_fields=("Title",)),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow("Critical evaluation", 60.0, "Weighs competing studies."),
            RubricRow("Use of evidence", 40.0, "Cites opened sources accurately."),
        ),
        gather_floor=2,
    )

    # Pending review
    pending_check = format_two_line_verification_note(passing_gate, None, evidence)
    assert "File check:" in pending_check["file_check"]
    assert pending_check["file_check_passed"] is True
    assert pending_check["claim_check_passed"] is False
    assert "waiting for independent review" in pending_check["claim_check"].lower()

    # File blocker
    file_bad = format_two_line_verification_note(failing_gate, None, evidence)
    assert file_bad["file_check_passed"] is False
    assert "Direct quote not found" in file_bad["file_check"]

    # Claim blocker
    blocker_note = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s1",
        source_id="S1",
        essay_claim="Smith banned all petrol cars citywide",
        source_says="only peak weekday car traffic fell 18 percent and no petrol ban was studied",
        suggested_fix="change the sentence to report the 18 percent drop or cite a different paper",
        severity="blocker",
    )
    formatted_note = format_claim_support_note(blocker_note, short_citation="Smith (2023)")
    assert "Section sec-1 (Smith (2023)):" in formatted_note
    assert "This sentence says" in formatted_note
    assert "the opened paper says" in formatted_note

    failed_verdict = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=False,
        rubric_rows=(
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=60.0,
                top_band_description="Weakness: Section 2 states equity issues briefly | Fix first: weigh Jones against Smith",
            ),
        ),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(blocker_note,),
        examiner_summary="",
    )
    mismatch_check = format_two_line_verification_note(passing_gate, failed_verdict, evidence)
    assert mismatch_check["file_check_passed"] is True
    assert mismatch_check["claim_check_passed"] is False
    assert "Smith (2023)" in mismatch_check["claim_check"]

    briefing = build_examiner_briefing(contract, failed_verdict)
    assert "Critical evaluation" in briefing
    assert contains_numeric_grade_prediction(briefing) is False

    # Clean passing verdict with no notes -> honest phrasing (never claims proved sentence match)
    clean_verdict = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=contract.rubric_criteria,
        craft_findings=(),
        revision_tickets=(),
        examiner_summary=(
            "Your draft meets Critical evaluation (60%) by weighing inner-zone traffic gains "
            "against rural commuter fares. Use of evidence (40%) is grounded in opened papers; "
            "fix first only if you want one sharper transition into the conclusion."
        ),
    )
    clean_check = format_two_line_verification_note(passing_gate, clean_verdict, evidence)
    assert clean_check["file_check_passed"] is True
    assert clean_check["claim_check_passed"] is True
    assert clean_check["claim_check"] == (
        "Claim check: independent review did not flag a mismatch between your sentences "
        "and the opened papers."
    )
    assert "match what those opened papers say" not in clean_check["claim_check"].lower()
    clean_briefing = build_examiner_briefing(contract, clean_verdict)
    assert "Critical evaluation (60%)" in clean_briefing
    assert contains_numeric_grade_prediction(clean_briefing) is False

    # Passing verdict with 1 and 2 advisory notes -> honest phrasing with note/notes pluralisation
    advisory_note_1 = ClaimSupportNote(
        section_id="sec-1",
        sentence_id="sec-1.p1.s2",
        source_id="S1",
        essay_claim="bus lane speeds rose across the city",
        source_says="bus lane speeds improved 14 percent across central corridors",
        suggested_fix="narrow the wording to central corridors",
        severity="advisory",
    )
    advisory_note_2 = ClaimSupportNote(
        section_id="sec-2",
        sentence_id="sec-2.p1.s1",
        source_id="S1",
        essay_claim="commuters switched quickly",
        source_says="mode shift occurred over six months",
        suggested_fix="specify the six-month timeframe",
        severity="advisory",
    )
    advisory_verdict_one = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(advisory_note_1,),
        examiner_summary="",
    )
    adv_check_one = format_two_line_verification_note(passing_gate, advisory_verdict_one, evidence)
    assert adv_check_one["claim_check_passed"] is True
    assert adv_check_one["claim_check"].startswith(
        "Claim check: independent review did not flag a contradiction, with 1 small precision note — "
    )
    assert "match what those opened papers say" not in adv_check_one["claim_check"].lower()

    advisory_verdict_two = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(advisory_note_1, advisory_note_2),
        examiner_summary="",
    )
    adv_check_two = format_two_line_verification_note(passing_gate, advisory_verdict_two, evidence)
    assert adv_check_two["claim_check_passed"] is True
    assert adv_check_two["claim_check"].startswith(
        "Claim check: independent review did not flag a contradiction, with 2 small precision notes — "
    )

    # Failed verdict without blocker claim-support notes stays clear and accurate
    failed_no_claim_notes = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        claim_support_notes=(),
        examiner_summary="",
    )
    failed_check = format_two_line_verification_note(passing_gate, failed_no_claim_notes, evidence)
    assert failed_check["claim_check_passed"] is False
    assert "requested revisions before approval" in failed_check["claim_check"]

    # build_examiner_briefing with empty examiner_summary:
    # (a) populated rubric_rows and non-empty criterion_labels
    verdict_populated_rows = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=contract.rubric_criteria,
        craft_findings=(),
        revision_tickets=(),
        examiner_summary="",
    )
    briefing_populated = build_examiner_briefing(contract, verdict_populated_rows)
    assert (
        "Independent review did not flag a weak area against your saved marking criteria "
        "(Critical evaluation (60%), Use of evidence (40%))."
    ) in briefing_populated
    assert "Your draft addresses the saved marking criteria" not in briefing_populated
    assert contains_numeric_grade_prediction(briefing_populated) is False

    # (b) empty rubric_rows and non-empty criterion_labels
    verdict_empty_rows = ReviewVerdict(
        ir_sha256="c" * 64,
        passed=True,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(),
        examiner_summary="",
    )
    briefing_empty_rows = build_examiner_briefing(contract, verdict_empty_rows)
    assert (
        "Independent review passed without recording criterion-by-criterion notes against your "
        "saved marking criteria (Critical evaluation (60%), Use of evidence (40%))."
    ) in briefing_empty_rows
    assert "Your draft addresses the saved marking criteria" not in briefing_empty_rows
    assert "No major rubric gaps remain" not in briefing_empty_rows
    assert contains_numeric_grade_prediction(briefing_empty_rows) is False

    # (c) empty criterion_labels (both no-rubric contract and contract=None) and empty rubric_rows
    no_rubric_contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Does congestion pricing reduce emissions fairly?",
        word_band=WordBand(min_words=100, max_words=2000, target_words=1200),
        cover_spec=CoverSpec(required_fields=("Title",)),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=2,
    )
    for contract_arg in (no_rubric_contract, None):
        briefing_no_criteria = build_examiner_briefing(contract_arg, verdict_empty_rows)
        assert (
            "Independent review passed without flagging contradictions or revision blockers."
            in briefing_no_criteria
        )
        assert "argument and opened sources aligned" not in briefing_no_criteria
        assert contains_numeric_grade_prediction(briefing_no_criteria) is False


# ---------------------------------------------------------------------------
# 2. End-to-end MCP workflow tests (Stops 1, 3, 4, Phase 3 & Phase 4)
# ---------------------------------------------------------------------------


def test_stop1_disagreement_spotlight_in_lint_and_approve_plan_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, _store, _contract, _graph = _seed_project(
        root, module="URB7201", number=1, include_counter=True
    )

    # lint_claim_graph includes source_disagreements
    lint_res = dispatch_writer_tool(
        "essay_research", {"action": "lint_claim_graph", "essay_id": seq_id}
    )
    assert lint_res.is_error is False
    assert lint_res.structured_content is not None
    disagreements = lint_res.structured_content["data"]["source_disagreements"]
    assert len(disagreements) >= 1
    assert any(
        "Smith (2023)" in d["summary"] and "Jones (2024)" in d["summary"] for d in disagreements
    )

    # approve_plan staged preview includes source_disagreements in data AND diff_preview
    stage_res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    )
    assert stage_res.is_error is False
    assert stage_res.structured_content is not None
    data = stage_res.structured_content["data"]
    assert len(data["source_disagreements"]) >= 1
    diff_preview = data["confirmation"]["pending"]["diff_preview"]
    assert "Smith (2023)" in diff_preview
    assert "Jones (2024)" in diff_preview
    dispatch_writer_tool(
        "essay_draft", {"action": "discard_action", "essay_id": seq_id, "tx_id": data["tx_id"]}
    )

    # Async Stop 1 native popup also displays disagreement spotlight and returns source_disagreements
    async def _run_stop1_popup() -> None:
        session = _FakeElicitSession(
            types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_popup = await dispatch_writer_tool_async(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
            client_capabilities={"elicitation": {"form": {}}},
            session=session,
        )
        assert res_popup.is_error is False
        assert res_popup.structured_content is not None
        assert len(session.calls) == 1
        assert "Where opened papers disagree:" in session.calls[0]["message"]
        assert "Smith (2023)" in session.calls[0]["message"]
        assert len(res_popup.structured_content["data"]["source_disagreements"]) >= 1

    anyio.run(_run_stop1_popup)

    # Agreeing sources (include_counter=False): no synthetic disagreement in lint or Stop 1 preview/popup
    agree_id, _afolder, _astore, _acontract, _agraph = _seed_project(
        root, module="URB7211", number=1, include_counter=False
    )
    agree_lint = dispatch_writer_tool(
        "essay_research", {"action": "lint_claim_graph", "essay_id": agree_id}
    )
    assert agree_lint.is_error is False
    assert agree_lint.structured_content is not None
    assert agree_lint.structured_content["data"]["source_disagreements"] == []

    agree_stage = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": agree_id, "stage_preview": True},
    )
    assert agree_stage.is_error is False
    assert agree_stage.structured_content is not None
    agree_data = agree_stage.structured_content["data"]
    assert agree_data["source_disagreements"] == []
    assert (
        "Where opened papers disagree:" not in agree_data["confirmation"]["pending"]["diff_preview"]
    )
    dispatch_writer_tool(
        "essay_draft",
        {"action": "discard_action", "essay_id": agree_id, "tx_id": agree_data["tx_id"]},
    )


def test_phase3_anchored_evidence_and_unanchored_citation_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7202", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    # next_section returns anchored_evidence pairing planned claims with opened paper pages/findings
    next_res = dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id})
    assert next_res.is_error is False
    assert next_res.structured_content is not None
    sec_slice = next_res.structured_content["data"]["section_slice"]
    anchored = sec_slice["anchored_evidence"]
    assert len(anchored) == 1
    assert anchored[0]["claim_id"] == "c1"
    assert anchored[0]["source_id"] == "S1"
    assert anchored[0]["planned_page"] == "12"
    assert "12" in anchored[0]["printed_pages"]
    assert any("18 percent" in f for f in anchored[0]["key_findings"])
    assert "Page-anchored evidence" in next_res.structured_content["data"]["slice_brief"]

    # commit_section with unanchored [@S1] (no page) succeeds (non-blocking) and surfaces note
    commit_unanchored = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Inner-city road pricing lowers rush-hour traffic [@S1].",
        },
    )
    assert commit_unanchored.is_error is False
    assert commit_unanchored.structured_content is not None
    notes = commit_unanchored.structured_content["data"]["unanchored_citation_notes"]
    assert len(notes) == 1
    assert notes[0]["source_id"] == "S1"
    assert "p." in notes[0]["message"]

    # commit_section via staged preview + confirm_action (sibling path) also returns unanchored_citation_notes
    staged_commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Inner-city road pricing lowers rush-hour traffic [@S1].",
            "stage_preview": True,
        },
    )
    assert staged_commit.is_error is False
    assert staged_commit.structured_content is not None
    tx_commit = staged_commit.structured_content["data"]["tx_id"]
    confirmed_commit = dispatch_writer_tool(
        "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_commit}
    )
    assert confirmed_commit.is_error is False
    assert confirmed_commit.structured_content is not None
    confirmed_notes = confirmed_commit.structured_content["data"]["resolution"]["result"][
        "unanchored_citation_notes"
    ]
    assert len(confirmed_notes) == 1
    assert confirmed_notes[0]["source_id"] == "S1"

    # commit_section with anchored [@S1, p. 12] produces zero unanchored_citation_notes
    commit_anchored = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Inner-city road pricing lowers rush-hour traffic [@S1, p. 12].",
        },
    )
    assert commit_anchored.is_error is False
    assert commit_anchored.structured_content is not None
    assert commit_anchored.structured_content["data"]["unanchored_citation_notes"] == []


def test_phase4_blocker_claim_mismatch_blocks_compile_then_clears_after_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7203", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    # Draft two sections: sec-1 misstates S1 (claims citywide petrol ban!)
    r1 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "Congestion pricing imposed a citywide ban on all petrol vehicles [@S1, p. 12]. "
                "Central bus lanes moved faster after launch [@S1, p. 13]."
            ),
        },
    )
    assert r1.is_error is False
    r2 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "body_markdown": (
                "Outer commuters without rail links paid higher weekly costs [@S2, p. 5]. "
                "Targeted bus fare rebates offset most regressive costs [@S2, p. 6]."
            ),
        },
    )
    assert r2.is_error is False

    # 1. inspect returns claim_audit_items & rubric_audit_checklist
    inspected = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected.is_error is False
    assert inspected.structured_content is not None
    ir_sha_v1 = inspected.structured_content["data"]["ir_sha256"]
    ctx = inspected.structured_content["data"]["review_context"]
    assert len(ctx["claim_audit_items"]) == 4
    assert ctx["claim_audit_items"][0]["citations"][0]["source_id"] == "S1"
    assert (
        "No citywide ban on petrol vehicles"
        in ctx["claim_audit_items"][0]["citations"][0]["opened_excerpt"]
    )
    assert len(ctx["rubric_audit_checklist"]) == 2
    assert ctx["rubric_audit_checklist"][0]["criterion"] == "Critical evaluation"

    # 2. Blocker claim_support_notes forces passed=False EVEN when passed=True is requested!
    verdict_blocked = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_v1,
            "passed": True,
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "sentence_id": "sec-1.p1.s1",
                    "source_id": "S1",
                    "essay_claim": "congestion pricing imposed a citywide petrol ban",
                    "source_says": "peak car traffic fell 18 percent and no petrol ban was studied",
                    "suggested_fix": "change the sentence to report the 18 percent peak traffic drop or cite a different paper",
                    "severity": "blocker",
                }
            ],
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "status": "needs_work",
                    "weakness": "Needs stronger weighing of rural equity against peak traffic gains.",
                    "fix_first": "Pair Section 1 findings explicitly against Jones (2024).",
                },
                {
                    "criterion": "Use of evidence",
                    "status": "needs_work",
                    "weakness": "Section 1 overstates Smith (2023) as a citywide petrol ban.",
                    "fix_first": "Rewrite sentence 1 in Section 1 to match the 18 percent peak-traffic finding.",
                    "section_refs": ["sec-1"],
                },
            ],
            "examiner_summary": (
                "Your Use of evidence (50%) needs one factual correction first: Section 1 claims a "
                "citywide petrol ban that Smith (2023) explicitly did not study. Fix that sentence "
                "before approving the draft."
            ),
        },
    )
    assert verdict_blocked.is_error is False
    assert verdict_blocked.structured_content is not None
    vdata = verdict_blocked.structured_content["data"]
    assert vdata["verdict"]["passed"] is False
    assert vdata["blocked_by_required_checks"] is True
    assert any(
        f["code"] == "claim-source-mismatch" and f["severity"] == "blocker"
        for f in vdata["verdict"]["craft_findings"]
    )
    assert vdata["two_line_check"]["file_check_passed"] is True
    assert vdata["two_line_check"]["claim_check_passed"] is False
    assert "This sentence says" in vdata["claim_support_notes"][0]["plain_english"]
    assert "the opened paper says" in vdata["claim_support_notes"][0]["plain_english"]
    assert "Use of evidence" in vdata["examiner_briefing"]

    # Preview shows not ready + surfaces the two-line check and claim mismatch
    prev_blocked = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert prev_blocked.is_error is False
    assert prev_blocked.structured_content is not None
    pdata = prev_blocked.structured_content["data"]
    assert pdata["ready"] is False
    assert pdata["review_passed"] is False
    assert pdata["two_line_check"]["claim_check_passed"] is False
    assert len(pdata["claim_support_notes"]) == 1

    # Compile is blocked
    comp_blocked = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert comp_blocked.is_error is True
    assert comp_blocked.structured_content is not None
    assert comp_blocked.structured_content["error_code"] == "unreviewed-manuscript"

    # 3. Revise sec-1 to match Smith (2023), then re-review with an advisory note -> PASS + compiles!
    r1_fixed = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "Congestion pricing reduced weekday peak car traffic by 18 percent in the inner zone [@S1, p. 12]. "
                "Central bus lane speeds improved after launch [@S1, p. 13]."
            ),
        },
    )
    assert r1_fixed.is_error is False

    inspected_v2 = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected_v2.is_error is False
    assert inspected_v2.structured_content is not None
    ir_sha_v2 = inspected_v2.structured_content["data"]["ir_sha256"]

    verdict_pass = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_v2,
            "passed": True,
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "sentence_id": "sec-1.p1.s2",
                    "source_id": "S1",
                    "essay_claim": "bus lane speeds improved broadly after launch",
                    "source_says": "bus lane speeds rose 14 percent specifically across central corridors",
                    "suggested_fix": "optionally mention the 14 percent central-corridor figure",
                    "severity": "advisory",
                }
            ],
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "status": "strong",
                    "feedback": "Weighs inner-zone traffic gains against rural commuter equity.",
                },
                {
                    "criterion": "Use of evidence",
                    "status": "strong",
                    "feedback": "Claims accurately reflect Smith (2023) and Jones (2024).",
                },
            ],
            "examiner_summary": (
                "Both Critical evaluation (50%) and Use of evidence (50%) are solidly addressed across "
                "both sections. Your strongest improvement now is optional: add the exact 14 percent "
                "central-corridor bus figure in Section 1."
            ),
        },
    )
    assert verdict_pass.is_error is False
    assert verdict_pass.structured_content is not None
    vp_data = verdict_pass.structured_content["data"]
    assert vp_data["verdict"]["passed"] is True
    assert vp_data["two_line_check"]["file_check_passed"] is True
    assert vp_data["two_line_check"]["claim_check_passed"] is True
    assert len(vp_data["claim_support_notes"]) == 1
    assert vp_data["claim_support_notes"][0]["severity"] == "advisory"

    # Preview surfaces advisory note + examiner briefing without blocking
    prev_ok = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert prev_ok.is_error is False
    assert prev_ok.structured_content is not None
    pok = prev_ok.structured_content["data"]
    assert pok["review_passed"] is True
    assert len(pok["claim_support_notes"]) == 1
    assert "Critical evaluation (50%)" in pok["examiner_briefing"]
    assert pok["two_line_check"]["claim_check_passed"] is True

    # Stop 4 staged approve_draft (sync) includes examiner_briefing in diff_preview and data
    stage_stop4 = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
    )
    assert stage_stop4.is_error is False
    assert stage_stop4.structured_content is not None
    s4_data = stage_stop4.structured_content["data"]
    assert "Critical evaluation (50%)" in s4_data["examiner_briefing"]
    assert "Critical evaluation (50%)" in s4_data["confirmation"]["pending"]["diff_preview"]
    tx_id = s4_data["tx_id"]
    dispatch_writer_tool(
        "essay_draft", {"action": "discard_action", "essay_id": seq_id, "tx_id": tx_id}
    )

    # Stop 4 async native popup also displays examiner_briefing and unlocks compile on confirm!
    async def _run_popup() -> None:
        session = _FakeElicitSession(
            types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_popup = await dispatch_writer_tool_async(
            "essay_compile",
            {"action": "approve_draft", "essay_id": seq_id},
            client_capabilities={"elicitation": {"form": {}}},
            session=session,
        )
        assert res_popup.is_error is False
        assert res_popup.structured_content is not None
        assert len(session.calls) == 1
        assert "Critical evaluation (50%)" in session.calls[0]["message"]
        assert res_popup.structured_content["data"]["student_approved"] is True
        assert (
            "Critical evaluation (50%)" in res_popup.structured_content["data"]["examiner_briefing"]
        )

    anyio.run(_run_popup)

    # Compile succeeds and produces only the normal final deliverables
    compiled = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert compiled.is_error is False


def test_record_verdict_refuses_numeric_marks_and_grade_predictions_without_persisting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7204", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Peak traffic dropped 18 percent in the inner charging zone [@S1, p. 12].",
        },
    )
    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "body_markdown": "Targeted bus rebates offset regressive costs for outer commuters [@S2, p. 6].",
        },
    )

    ms_num = store.load_latest_manuscript()
    assert ms_num is not None
    ir_sha_num = ms_num.ir_sha256

    # 1. Numeric mark in examiner_summary -> refused with rubric-numeric-score-forbidden
    res_num = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_num,
            "passed": True,
            "examiner_summary": "Solid analysis overall, roughly 74/100 on this rubric.",
        },
    )
    assert res_num.is_error is True
    assert res_num.structured_content is not None
    assert res_num.structured_content["error_code"] == "rubric-numeric-score-forbidden"
    assert store.load_latest_review_verdict() is None

    # 2. Predicted grade in rubric_rows feedback -> refused with rubric-numeric-score-forbidden
    res_grade = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_num,
            "passed": True,
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "feedback": "Strong synthesis; predicted grade: First.",
                }
            ],
        },
    )
    assert res_grade.is_error is True
    assert res_grade.structured_content is not None
    assert res_grade.structured_content["error_code"] == "rubric-numeric-score-forbidden"
    assert store.load_latest_review_verdict() is None

    res_score_alias = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_num,
            "passed": True,
            "rubric_rows": [
                {
                    "criterion": "Use of evidence",
                    "score": "8/10",
                }
            ],
        },
    )
    assert res_score_alias.is_error is True
    assert res_score_alias.structured_content is not None
    assert res_score_alias.structured_content["error_code"] == "invalid-input"
    assert store.load_latest_review_verdict() is None

    res_score = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_num,
            "passed": True,
            "rubric_rows": [
                {
                    "criterion": "Use of evidence",
                    "band": "74/100",
                }
            ],
        },
    )
    assert res_score.is_error is True
    assert res_score.structured_content is not None
    assert res_score.structured_content["error_code"] == "rubric-numeric-score-forbidden"
    assert store.load_latest_review_verdict() is None

    # 4. Predicted grade inside claim_support_notes -> refused with rubric-numeric-score-forbidden
    res_note_grade = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ir_sha_num,
            "passed": True,
            "claim_support_notes": [
                {
                    "section_id": "sec-1",
                    "sentence_id": "sec-1.p1.s1",
                    "source_id": "S1",
                    "essay_claim": "traffic dropped 18 percent",
                    "source_says": "traffic dropped 18 percent; estimated mark: 68%",
                    "severity": "advisory",
                }
            ],
        },
    )
    assert res_note_grade.is_error is True
    assert res_note_grade.structured_content is not None
    assert res_note_grade.structured_content["error_code"] == "rubric-numeric-score-forbidden"
    assert store.load_latest_review_verdict() is None


def test_legacy_review_verdict_json_backward_compatibility_and_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7205", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Peak traffic dropped 18 percent in the inner charging zone [@S1, p. 12].",
        },
    )
    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "body_markdown": "Targeted bus rebates offset regressive costs for outer commuters [@S2, p. 6].",
        },
    )
    latest_ms = store.load_latest_manuscript()
    assert latest_ms is not None

    # Inject a legacy ReviewVerdict JSON row lacking claim_support_notes and examiner_summary
    legacy_payload = {
        "ir_sha256": latest_ms.ir_sha256,
        "passed": True,
        "rubric_rows": [
            {
                "criterion": "Critical evaluation",
                "weight_percent": 50.0,
                "top_band_description": "Weighs opposing evidence clearly.",
            }
        ],
        "craft_findings": [],
        "revision_tickets": [],
        "reviewer_seat": "reviewer",
        "created_at": "2026-06-01T00:00:00+00:00",
    }
    with closing(sqlite3.connect(store.db_path)) as conn:
        conn.execute(
            "INSERT INTO review_verdicts (ir_sha256, passed, payload_json, created_at) VALUES (?, ?, ?, ?)",
            (latest_ms.ir_sha256, 1, json.dumps(legacy_payload), "2026-06-01T00:00:00+00:00"),
        )
        conn.commit()

    loaded = store.load_passing_verdict_for(latest_ms.ir_sha256)
    assert loaded is not None
    assert loaded.claim_support_notes == ()
    assert loaded.examiner_summary == ""

    prev = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert prev.is_error is False
    assert prev.structured_content is not None
    assert prev.structured_content["data"]["review_passed"] is True
    assert prev.structured_content["data"]["two_line_check"]["claim_check_passed"] is True
    assert prev.structured_content["data"]["examiner_briefing"]

    app = dispatch_writer_tool("essay_compile", {"action": "approve_draft", "essay_id": seq_id})
    assert app.is_error is False
    assert app.structured_content is not None
    assert app.structured_content["data"]["two_line_check"]["claim_check_passed"] is True
    assert app.structured_content["data"]["examiner_briefing"]
    comp = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert comp.is_error is False

    # Product invariants: strictly 7 writer + 1 reviewer tools and < 6,000 byte instructions.md
    assert len(WRITER_TOOL_NAMES) == 7
    assert len(REVIEWER_TOOL_NAMES) == 1
    assert len(vnext_instructions().encode("utf-8")) < 6000


def test_record_verdict_requires_matching_ir_sha256_freshness_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    from essay_writer.diagnostics.incident import incident_path

    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_project(root, module="URB7206", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Peak traffic dropped 18 percent in the inner charging zone [@S1, p. 12].",
        },
    )
    inspected_a = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected_a.is_error is False
    assert inspected_a.structured_content is not None
    sha_a = inspected_a.structured_content["data"]["ir_sha256"]
    assert isinstance(sha_a, str) and len(sha_a) == 64

    sha_hex_re = re.compile(r"\b[0-9a-fA-F]{64}\b")
    jargon_re = re.compile(
        r"\b(?:ir_sha256|base_ir_sha256|essay_review|doors?|packs?|shelf|seats?|EQR)\b",
        re.IGNORECASE,
    )

    def _assert_clean_refusal(res: types.CallToolResult, *, expected_sha: str) -> None:
        assert res.is_error is True
        sc = res.structured_content
        assert sc is not None
        assert sc["ok"] is False
        assert sc["error_code"] == "review-stale-draft"
        assert sc["data"] == {"stale_draft": True}
        assert "current_ir_sha256" not in sc["data"]
        assert expected_sha not in json.dumps(sc)
        for item in res.content:
            if isinstance(item, types.TextContent):
                assert expected_sha not in item.text
        for field in (sc["summary"], sc["next_step"] or ""):
            assert not sha_hex_re.search(field), field
            assert not jargon_re.search(field), field
        assert store.load_latest_review_verdict() is None

    # 1. Missing, blank, whitespace-only, and non-string ir_sha256 are refused without persisting.
    inc_file = incident_path()
    for bad_value in (None, "", "   ", 12345, ["abc"]):
        payload: dict[str, Any] = {
            "action": "record_verdict",
            "essay_id": seq_id,
            "passed": True,
        }
        if bad_value is not None:
            payload["ir_sha256"] = bad_value
        res_bad = dispatch_reviewer_tool("essay_review", payload)
        _assert_clean_refusal(res_bad, expected_sha=sha_a)
    assert inc_file.is_file()
    step1_codes = [
        json.loads(line).get("code")
        for line in inc_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert "review-stale-draft" in step1_codes, step1_codes

    # 2. Commit Draft B, then try sealing with Draft A's stale ir_sha256 -> refused & logged.
    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "body_markdown": "Targeted bus rebates offset regressive costs for outer commuters [@S2, p. 6].",
        },
    )
    ms_b = store.load_latest_manuscript()
    assert ms_b is not None
    sha_b = ms_b.ir_sha256
    assert sha_b != sha_a

    # Clear incident log (since dispatch_reviewer_tool runs outside call_frame and file-dedupes)
    # so we directly verify the stale-mismatch path records review-stale-draft.
    inc_file.unlink(missing_ok=True)

    res_stale = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": sha_a,
            "passed": True,
        },
    )
    _assert_clean_refusal(res_stale, expected_sha=sha_b)
    assert inc_file.is_file()
    codes = [
        json.loads(line).get("code")
        for line in inc_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert "review-stale-draft" in codes, codes

    # 3. Also test uppercase case-variant value (bypass probe) is refused.
    res_upper = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": sha_b.upper(),
            "passed": True,
        },
    )
    _assert_clean_refusal(res_upper, expected_sha=sha_b)

    # 4. Matching ir_sha256 (after inspecting Draft B) succeeds and seals Draft B.
    inspected_b = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected_b.is_error is False
    assert inspected_b.structured_content is not None
    assert inspected_b.structured_content["data"]["ir_sha256"] == sha_b

    res_ok = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": sha_b,
            "passed": True,
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "feedback": "Weighs both studies clearly.",
                },
                {
                    "criterion": "Use of evidence",
                    "feedback": "Matches Smith (2023) and Jones (2024).",
                },
            ],
            "examiner_summary": "The revised draft matches both opened sources clearly.",
        },
    )
    assert res_ok.is_error is False
    assert res_ok.structured_content is not None
    assert res_ok.structured_content["ok"] is True
    assert res_ok.structured_content["data"]["verdict"]["ir_sha256"] == sha_b
    assert res_ok.structured_content["data"]["verdict"]["passed"] is True
    sealed = store.load_latest_review_verdict()
    assert sealed is not None
    assert sealed.ir_sha256 == sha_b
    assert sealed.passed is True


def test_short_citation_for_record_preserves_corporate_authors_and_particles() -> None:
    """Corporate authors stay intact while personal names still extract surnames cleanly."""
    from essay_writer.domain.claim_audit import short_citation_for_record

    def _rec(source_id: str, authors: tuple[str, ...], year: str) -> EvidenceRecord:
        return EvidenceRecord(
            source_id=source_id,
            title="Test Study",
            authors=authors,
            year=year,
            locator=f"sources/{source_id.lower()}.pdf",
        )

    assert (
        short_citation_for_record(_rec("S1", ("World Health Organization",), "2021"), "S1")
        == "World Health Organization (2021)"
    )
    assert (
        short_citation_for_record(_rec("S2", ("World Bank",), "2023"), "S2") == "World Bank (2023)"
    )
    assert (
        short_citation_for_record(_rec("S3", ("Chatham House",), "2024"), "S3")
        == "Chatham House (2024)"
    )
    assert (
        short_citation_for_record(
            _rec("S4", ("Department for Education, Skills and Employment",), "2022"), "S4"
        )
        == "Department for Education, Skills and Employment (2022)"
    )
    assert short_citation_for_record(_rec("S5", ("WHO",), "2021"), "S5") == "WHO (2021)"
    assert (
        short_citation_for_record(_rec("S6", ("Jan van der Berg",), "2020"), "S6")
        == "van der Berg (2020)"
    )
    assert (
        short_citation_for_record(_rec("S7", ("Martin Luther King Jr.",), "1963"), "S7")
        == "King (1963)"
    )
    # Negative-context personal authors
    assert short_citation_for_record(_rec("S8", ("Smith, Alice",), "2023"), "S8") == "Smith (2023)"
    assert short_citation_for_record(_rec("S9", ("Alice Smith",), "2023"), "S9") == "Smith (2023)"
    assert (
        short_citation_for_record(_rec("S10", ("Chen, Lin", "Davies, Owen"), "2024"), "S10")
        == "Chen & Davies (2024)"
    )
    assert (
        short_citation_for_record(
            _rec("S11", ("Brown, Chris", "Lee, Dana", "Kim, Min"), "2021"), "S11"
        )
        == "Brown et al. (2021)"
    )
