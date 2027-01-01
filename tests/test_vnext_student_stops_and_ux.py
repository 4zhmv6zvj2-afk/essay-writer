"""Tests for PR B: 3-4 student stops, honest draft status, live MCP elicitation, error hygiene, and trap-free wrapped actions."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types

import essay_writer.mcp.server_vnext as server_vnext
from essay_writer.diagnostics.pack_backup import create_sequence_backup
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RevisionTicket,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.compiler import CompileError, compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import (
    Phase,
    WorkflowGateError,
    commit_section,
    compute_phase,
    next_section_slice,
    resume_status,
    skip_micro_writing_sheet,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.server_vnext import (
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
    sanitize_student_text,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet import WRITING_SHEET_NAME
from essay_writer.workspace.paths import sequence_dir, work_dir
from essay_writer.workspace.voice_profile import load_voice_profile, save_voice_profile

_SHA256_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")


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
                ["13", "Bus lane travel times improved across central corridors."],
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
                ["6", "Targeted bus rebates reduced regressive commuter costs."],
            ]
        )
    )


def _seed_contract_evidence_plan(
    root: Path,
    *,
    module: str = "URB7050",
    number: int = 1,
    min_words: int = 20,
) -> tuple[str, Path, SequenceStore, AssignmentContract, ClaimGraph]:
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
        word_band=WordBand(min_words=min_words, max_words=2000, target_words=1200),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical synthesis",
                weight_percent=100.0,
                top_band_description="Balances empirical findings with commuter equity.",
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

    graph = ClaimGraph(
        thesis_or_purpose="Cordon charges cut peak traffic quickly when paired with rural bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Inner-city road pricing lowers rush-hour car volume.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-2",
                claim_text="Outer commuters need bus rebates to avoid regressive fares.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    return seq_id, folder, store, contract, graph


# ---------------------------------------------------------------------------
# 1. Stop 1 — Brief & argument plan approval gating and invalidation
# ---------------------------------------------------------------------------


def test_stop1_plan_approval_gates_drafting_and_resets_on_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, contract, graph = _seed_contract_evidence_plan(root)

    # Before Stop 1 approval: phase stays EVIDENCE_GRAPH and next_section is refused.
    assert store.is_plan_approved() is False
    assert compute_phase(store) is Phase.EVIDENCE_GRAPH
    snap_before = resume_status(store)
    assert snap_before.plan_approved is False
    assert snap_before.current_phase is Phase.EVIDENCE_GRAPH

    with pytest.raises(ValueError, match="plan"):
        next_section_slice(store)

    res_blocked = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": seq_id}
    )
    assert res_blocked.is_error is True
    assert res_blocked.structured_content is not None
    assert res_blocked.structured_content["error_code"] == "plan-approval-required"
    assert res_blocked.structured_content["next_step"]
    assert res_blocked.content[0].text != "Done."

    # Approve plan via essay_research(action="approve_plan") -> unlocks MICRO_SHEET_AND_DRAFTING.
    res_approve = dispatch_writer_tool(
        "essay_research", {"action": "approve_plan", "essay_id": seq_id}
    )
    assert res_approve.is_error is False
    assert res_approve.structured_content is not None
    assert res_approve.structured_content["phase"] == "MICRO_SHEET_AND_DRAFTING"
    assert res_approve.structured_content["data"]["plan_approved"] is True
    assert store.is_plan_approved() is True
    assert compute_phase(store) is Phase.MICRO_SHEET_AND_DRAFTING
    assert any(ev["event_type"] == "plan_approved" for ev in store.list_provenance())

    # Record writing-sheet skip so we can test joint-state preservation when editing contract/plan.
    skip_micro_writing_sheet(store)
    assert store.get_writing_sheet_status() == "skipped"
    assert next_section_slice(store).section_id == "sec-1"

    # Re-saving the contract automatically invalidates prior plan approval (while keeping writing_sheet_status!).
    edited_contract = AssignmentContract(
        brief_sha256=contract.brief_sha256,
        rubric_sha256=contract.rubric_sha256,
        genre=contract.genre,
        question="Does urban congestion pricing cut emissions fairly across outer suburbs?",
        word_band=contract.word_band,
        cover_spec=contract.cover_spec,
        required_headings=contract.required_headings,
        rubric_criteria=contract.rubric_criteria,
        gather_floor=contract.gather_floor,
    )
    store.save_contract(edited_contract, actor="student")
    assert store.is_plan_approved() is False
    assert compute_phase(store) is Phase.EVIDENCE_GRAPH
    assert store.get_writing_sheet_status() == "skipped"
    with pytest.raises(ValueError, match="plan"):
        next_section_slice(store)

    # Re-approve, then edit ClaimGraph -> invalidates approval again!
    store.approve_plan(actor="student")
    assert store.is_plan_approved() is True
    edited_graph = ClaimGraph(
        thesis_or_purpose="Updated thesis on congestion pricing and transit rebates.",
        nodes=graph.nodes,
    )
    store.save_claim_graph(edited_graph, actor="assistant")
    assert store.is_plan_approved() is False
    assert compute_phase(store) is Phase.EVIDENCE_GRAPH
    assert store.get_writing_sheet_status() == "skipped"


def test_next_section_returns_all_sections_drafted_code_unless_tickets_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_contract_evidence_plan(
        root, module="URB7051", number=1
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    commit_section(
        store,
        "sec-1",
        "Introduction",
        "Inner-city road pricing cuts peak traffic and frees space for buses [@S1, p. 12].",
        title="Urban Congestion Pricing",
    )
    commit_section(
        store,
        "sec-2",
        "Equity Analysis",
        "Outer commuters without rail links pay more each week without rebates [@S2, p. 5].",
    )

    res_done = dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id})
    assert res_done.is_error is True
    assert res_done.structured_content is not None
    assert res_done.structured_content["ok"] is False
    assert res_done.structured_content["error_code"] == "all-sections-drafted"
    assert "already drafted" in res_done.structured_content["summary"].casefold()
    assert res_done.structured_content["next_step"]

    with pytest.raises(ValueError, match="All planned sections are already drafted") as exc_info:
        next_section_slice(store)
    assert isinstance(exc_info.value, WorkflowGateError)
    assert exc_info.value.code == "all-sections-drafted"

    ctx = inspect_for_review(seq_id)
    open_ticket = RevisionTicket(
        ticket_id="t-rev-1",
        section_id="sec-2",
        sentence_id=None,
        reason="Add concrete bus rebate evidence.",
        excerpt="without rebates",
        suggested_action="Cite the rebate finding from @S2, p. 6.",
        status="open",
    )
    record_review_verdict(
        seq_id,
        build_review_verdict(ctx, passed=False, revision_tickets=(open_ticket,)),
    )

    res_rev = dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id})
    assert res_rev.is_error is False
    assert res_rev.structured_content is not None
    assert res_rev.structured_content["ok"] is True
    assert res_rev.structured_content["error_code"] is None
    slice_data = res_rev.structured_content["data"]["section_slice"]
    assert slice_data["section_id"] == "sec-2"
    assert [t["ticket_id"] for t in slice_data["open_tickets"]] == ["t-rev-1"]


# ---------------------------------------------------------------------------
# 2. Stop 3 — Micro Writing Sheet gate, explicit skip, and always-on Gate 4
# ---------------------------------------------------------------------------


def test_stop3_micro_writing_sheet_gate_skip_and_always_on_stylometry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_contract_evidence_plan(
        root, module="URB7051", number=1
    )
    store.approve_plan(actor="student")

    # Immediately after Stop 1 approval, writing_sheet_status is pending -> next_section refused!
    assert store.get_writing_sheet_status() == "pending"
    assert resume_status(store).writing_sheet_status == "pending"

    res_blocked = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": seq_id}
    )
    assert res_blocked.is_error is True
    assert res_blocked.structured_content is not None
    assert res_blocked.structured_content["error_code"] == "writing-sheet-required"
    assert "writing sheet" in res_blocked.content[0].text.lower()
    assert res_blocked.structured_content["next_step"]

    # Explicit student skip via essay_draft(action="writing_sheet_skip") unlocks drafting.
    res_skip = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_skip", "essay_id": seq_id, "reason": "Student chose to skip"},
    )
    assert res_skip.is_error is False
    assert res_skip.structured_content is not None
    assert res_skip.structured_content["data"]["writing_sheet_status"] == "skipped"
    assert store.get_writing_sheet_status() == "skipped"
    assert store.is_plan_approved() is True
    assert any(ev["event_type"] == "writing_sheet_skipped" for ev in store.list_provenance())

    res_slice = dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id})
    assert res_slice.is_error is False
    assert res_slice.structured_content is not None
    assert res_slice.structured_content["data"]["section_slice"]["section_id"] == "sec-1"

    # Even with NO student profile saved, Gate 4 stylometry checks MUST run automatically!
    assert store.load_profile() is None
    robotic_prose = (
        "Furthermore, municipal decarbonization underscores infrastructural transformation across metropolitan regions [@S1, p. 12]. "
        "Moreover, regulatory prioritization serves as a pivotal centralization mechanism for institutional optimization [@S1, p. 13]. "
        "It is important to note that operational rationalization reflects systemic modernization across regional corridors [@S2, p. 5]. "
        "It is worth noting that administrative standardization reinforces financialization across suburban jurisdictions [@S2, p. 6]. "
        "In conclusion, institutional harmonization illustrates comprehensive stabilization across urban transit networks [@S1, p. 12]."
    )
    commit_res = commit_section(
        store,
        "sec-1",
        "Introduction",
        robotic_prose,
        title="Urban Congestion Pricing",
    )
    advisory_codes = {f.code for f in commit_res.gate_report.advisories}
    assert "stylometry-rlhf-crutches" in advisory_codes
    assert "stylometry-nominalization-cluster" in advisory_codes
    assert len(commit_res.polish_highlights) >= 1

    # Direct run_unified_gates with profile=None also runs Gate 4 automatically.
    direct_report = run_unified_gates(commit_res.manuscript, profile=None)
    assert "stylometry-rlhf-crutches" in {f.code for f in direct_report.advisories}

    # Path B: importing Micro Writing Sheet notes also unlocks next_section directly.
    seq_id2, _folder2, store2, _c2, _g2 = _seed_contract_evidence_plan(
        root, module="URB7051", number=2
    )
    store2.approve_plan(actor="student")
    assert store2.get_writing_sheet_status() == "pending"
    res_imp = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id2,
            "seed_notes": [
                {"section_id": "sec-1", "raw_text": "- road fees cut peak queues fast [@S1, p. 12]"}
            ],
        },
    )
    assert res_imp.is_error is False
    assert res_imp.structured_content is not None
    assert res_imp.structured_content["data"]["staged"] is True
    res_imp_ok = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "confirm_action",
            "essay_id": seq_id2,
            "tx_id": res_imp.structured_content["data"]["tx_id"],
        },
    )
    assert res_imp_ok.is_error is False
    assert store2.get_writing_sheet_status() == "imported"
    assert store2.is_plan_approved() is True
    assert next_section_slice(store2).section_id == "sec-1"


# ---------------------------------------------------------------------------
# 3. Stop 4 — Honest draft status & explicit student approval before compile
# ---------------------------------------------------------------------------


def test_stop4_honest_draft_status_and_explicit_student_approval_before_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_contract_evidence_plan(
        root, module="URB7052", number=1
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    res_sec1 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": "Urban Congestion Pricing",
            "actor": "assistant",
            "body_markdown": (
                "Inner-city road pricing cuts peak traffic and frees space for buses [@S1, p. 12]. "
                "Central junctions move faster during morning rush hours [@S1, p. 13]."
            ),
        },
    )
    assert res_sec1.is_error is False
    assert res_sec1.structured_content is not None
    assert res_sec1.structured_content["data"]["draft_status"] == "draft_awaiting_student_approval"
    assert res_sec1.structured_content["data"]["student_approved"] is False
    assert res_sec1.structured_content["data"]["actor"] == "assistant"

    res_sec2 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "actor": "assistant",
            "body_markdown": (
                "Outer commuters without rail links pay more each week when buses stay infrequent [@S2, p. 5]. "
                "Targeted bus rebates lower that burden for lower-income workers [@S2, p. 6]."
            ),
        },
    )
    assert res_sec2.is_error is False

    # Independent reviewer inspects & seals PASS.
    rev_insp = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert rev_insp.is_error is False
    assert rev_insp.structured_content is not None
    rev_res = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": rev_insp.structured_content["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "The draft balances empirical findings with commuter equity.",
            "rubric_rows": [
                {
                    "criterion": "Critical synthesis",
                    "feedback": "Balances empirical findings with commuter equity.",
                }
            ],
            "claim_support_notes": [
                {
                    "section_id": t["section_id"],
                    "sentence_id": t["sentence_id"],
                    "source_id": t["source_id"],
                    "essay_claim": "Cited claim reviewed against the opened source.",
                    "source_says": "Checked against the opened source excerpt.",
                    "severity": "supported",
                }
                for t in rev_insp.structured_content["data"]["required_disposition_targets"]
            ],
        },
    )
    assert rev_res.is_error is False
    assert rev_res.structured_content is not None
    assert rev_res.structured_content["data"]["verdict"]["passed"] is True

    # Even after reviewer PASS, phase stays VERIFY_AND_REVISE until student approves!
    assert store.is_draft_approved_for_compile() is False
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    snap_wait = resume_status(store)
    assert snap_wait.review_passed_for_current_ir is True
    assert snap_wait.draft_approved_for_compile is False
    assert snap_wait.draft_status == "draft_awaiting_student_approval"

    prev_unapproved = dispatch_writer_tool(
        "essay_compile", {"action": "preview", "essay_id": seq_id}
    )
    assert prev_unapproved.is_error is False
    assert prev_unapproved.structured_content is not None
    assert prev_unapproved.structured_content["data"]["ready"] is False
    assert prev_unapproved.structured_content["data"]["review_passed"] is True
    assert prev_unapproved.structured_content["data"]["student_approved"] is False

    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id)
    assert exc_info.value.code == "student-approval-required"

    res_compile_blocked = dispatch_writer_tool(
        "essay_compile", {"action": "compile", "essay_id": seq_id}
    )
    assert res_compile_blocked.is_error is True
    assert res_compile_blocked.structured_content is not None
    assert res_compile_blocked.structured_content["error_code"] == "student-approval-required"
    assert res_compile_blocked.structured_content["next_step"]

    # Student explicitly approves the reviewed draft -> COMPILE unlocks!
    res_approve = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert res_approve.is_error is False
    assert res_approve.structured_content is not None
    assert res_approve.structured_content["phase"] == "COMPILE"
    assert res_approve.structured_content["data"]["student_approved"] is True
    assert store.is_draft_approved_for_compile() is True
    assert compute_phase(store) is Phase.COMPILE

    # Editing ONE word after student approval invalidates approval (and keeps Stop 1 & Stop 3 intact).
    dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "heading": "Equity Analysis",
            "actor": "student",
            "body_markdown": (
                "Outer commuters without rail links pay more each week when buses stay scarce [@S2, p. 5]. "
                "Targeted bus rebates lower that burden for lower-income workers [@S2, p. 6]."
            ),
        },
    )
    assert store.is_draft_approved_for_compile() is False
    assert store.is_plan_approved() is True
    assert store.get_writing_sheet_status() == "skipped"
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE

    # Re-review PASS + re-approve -> deterministic compile succeeds!
    rev_insp2 = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert rev_insp2.is_error is False
    assert rev_insp2.structured_content is not None
    assert (
        dispatch_reviewer_tool(
            "essay_review",
            {
                "action": "record_verdict",
                "essay_id": seq_id,
                "ir_sha256": rev_insp2.structured_content["data"]["ir_sha256"],
                "passed": True,
                "examiner_summary": "The updated draft balances empirical findings with equity.",
                "rubric_rows": [
                    {
                        "criterion": "Critical synthesis",
                        "feedback": "Balances empirical findings with commuter equity.",
                    }
                ],
                "claim_support_notes": [
                    {
                        "section_id": t["section_id"],
                        "sentence_id": t["sentence_id"],
                        "source_id": t["source_id"],
                        "essay_claim": "Cited claim reviewed against the opened source.",
                        "source_says": "Checked against the opened source excerpt.",
                        "severity": "supported",
                    }
                    for t in rev_insp2.structured_content["data"]["required_disposition_targets"]
                ],
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
        ).is_error
        is False
    )
    res_compile = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert res_compile.is_error is False
    assert res_compile.structured_content is not None
    prov_path = Path(res_compile.structured_content["data"]["deliverables"]["provenance_path"])
    prov = json.loads(prov_path.read_text(encoding="utf-8"))
    assert prov["student_approved_ir_sha256"] == store.load_latest_manuscript().ir_sha256  # type: ignore[union-attr]
    assert any(ev["event_type"] == "draft_approved_for_compile" for ev in prov["provenance_events"])


# ---------------------------------------------------------------------------
# 4. Real MCP Form Elicitation over ServerSession + durable fallback
# ---------------------------------------------------------------------------


def test_real_mcp_form_elicitation_confirm_discard_and_graceful_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_contract_evidence_plan(
        root, module="URB7053", number=1
    )

    class _FakeServerSession:
        def __init__(
            self,
            *,
            capabilities: dict[str, Any],
            response: types.ElicitResult | None = None,
            raise_exc: Exception | None = None,
        ) -> None:
            self.client_params = SimpleNamespace(capabilities=capabilities)
            self.response = response
            self.raise_exc = raise_exc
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
            if self.raise_exc is not None:
                raise self.raise_exc
            assert self.response is not None
            return self.response

    writer_srv = build_vnext_writer_server()
    call_handler = writer_srv.get_request_handler("tools/call")
    assert call_handler is not None

    async def _run() -> None:
        # 4a. Stop 1 plan approval via live elicit_form -> accept confirm resolves immediately!
        sess_confirm_plan = _FakeServerSession(
            capabilities={"elicitation": {"form": {}}},
            response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
        )
        ctx1 = SimpleNamespace(session=sess_confirm_plan, request_id="req-plan-1", meta=None)
        res_plan = await call_handler.handler(
            ctx1,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_research",
                arguments={"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
            ),
        )
        assert res_plan.is_error is False
        assert len(sess_confirm_plan.calls) == 1
        assert sess_confirm_plan.calls[0]["related_request_id"] == "req-plan-1"
        assert "decision" in sess_confirm_plan.calls[0]["requested_schema"]["properties"]
        assert res_plan.structured_content is not None
        assert res_plan.structured_content["data"]["elicitation_resolved"] is True
        assert res_plan.structured_content["data"]["staged"] is False
        assert store.is_plan_approved() is True
        assert store.list_pending_tx() == []

        skip_micro_writing_sheet(store)

        # 4b. Staged section preview via live elicit_form -> decline discards cleanly!
        sess_decline = _FakeServerSession(
            capabilities={"elicitation": {"form": {}}},
            response=types.ElicitResult(action="decline"),
        )
        ctx2 = SimpleNamespace(session=sess_decline, request_id="req-sec-2", meta=None)
        res_declined = await call_handler.handler(
            ctx2,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "body_markdown": "Candidate paragraph that student declines [@S1, p. 12].",
                    "stage_preview": True,
                },
            ),
        )
        assert res_declined.is_error is False
        assert len(sess_decline.calls) == 1
        assert res_declined.structured_content is not None
        assert res_declined.structured_content["data"]["elicitation_resolved"] is True
        assert res_declined.structured_content["data"]["decision"] == "discard"
        assert store.load_latest_manuscript() is None
        assert store.list_pending_tx() == []

        # 4c. Unsupported host -> falls back cleanly to durable pending_tx without calling elicit_form!
        sess_unsupported = _FakeServerSession(
            capabilities={},
            response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
        )
        ctx3 = SimpleNamespace(session=sess_unsupported, request_id="req-sec-3", meta=None)
        res_fallback_unsup = await call_handler.handler(
            ctx3,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-1",
                    "heading": "Introduction",
                    "body_markdown": (
                        "Inner-city road pricing cuts rush-hour car queues quickly [@S1, p. 12]. "
                        "Central buses run on time when car volume drops [@S1, p. 13]."
                    ),
                    "stage_preview": True,
                },
            ),
        )
        assert res_fallback_unsup.is_error is False
        assert len(sess_unsupported.calls) == 0
        assert res_fallback_unsup.structured_content is not None
        assert res_fallback_unsup.structured_content["data"]["staged"] is True
        assert (
            res_fallback_unsup.structured_content["data"]["confirmation"]["mode"] == "chat_fallback"
        )
        tx_unsup = res_fallback_unsup.structured_content["data"]["tx_id"]
        assert store.load_pending_tx(tx_unsup) is not None

        # Confirm the surviving durable preview via normal confirm_action.
        assert (
            dispatch_writer_tool(
                "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_unsup}
            ).is_error
            is False
        )

        # 4d. Transport/protocol error from elicit_form -> graceful fallback keeping pending_tx!
        sess_error = _FakeServerSession(
            capabilities={"elicitation": {"form": {}}},
            raise_exc=RuntimeError("No back-channel available"),
        )
        ctx4 = SimpleNamespace(session=sess_error, request_id="req-sec-4", meta=None)
        res_fallback_err = await call_handler.handler(
            ctx4,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_draft",
                arguments={
                    "action": "commit_section",
                    "essay_id": seq_id,
                    "section_id": "sec-2",
                    "heading": "Equity Analysis",
                    "body_markdown": (
                        "Outer commuters without rail links pay more each week when buses stay thin [@S2, p. 5]. "
                        "Targeted bus rebates lower that burden for shift workers [@S2, p. 6]."
                    ),
                    "stage_preview": True,
                },
            ),
        )
        assert res_fallback_err.is_error is False
        assert len(sess_error.calls) == 1
        assert res_fallback_err.structured_content is not None
        assert res_fallback_err.structured_content["data"]["staged"] is True
        assert (
            res_fallback_err.structured_content["data"]["confirmation"]["mode"] == "chat_fallback"
        )
        tx_err = res_fallback_err.structured_content["data"]["tx_id"]
        assert store.load_pending_tx(tx_err) is not None

        # Confirm section 2, pass review, then test Stop 4 live elicitation!
        assert (
            dispatch_writer_tool(
                "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_err}
            ).is_error
            is False
        )
        ctx_rev = inspect_for_review(seq_id)
        record_review_verdict(seq_id, build_review_verdict(ctx_rev, passed=True))

        sess_confirm_draft = _FakeServerSession(
            capabilities={"elicitation": {"form": {}}},
            response=types.ElicitResult(action="accept", content={"decision": "confirm"}),
        )
        ctx5 = SimpleNamespace(session=sess_confirm_draft, request_id="req-stop4-5", meta=None)
        res_stop4 = await call_handler.handler(
            ctx5,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_compile",
                arguments={"action": "approve_draft", "essay_id": seq_id, "stage_preview": True},
            ),
        )
        assert res_stop4.is_error is False
        assert len(sess_confirm_draft.calls) == 1
        assert res_stop4.structured_content is not None
        assert res_stop4.structured_content["data"]["elicitation_resolved"] is True
        assert res_stop4.structured_content["phase"] == "COMPILE"
        assert store.is_draft_approved_for_compile() is True

    anyio.run(_run)


# ---------------------------------------------------------------------------
# 5. Failures NEVER return "Done." and ALWAYS include plain-English next_step
# ---------------------------------------------------------------------------


def test_failures_never_return_done_and_always_include_plain_english_next_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # Default sanitizer preserves "Done." for ok callers, custom fallback for errors.
    assert sanitize_student_text("") == "Done."
    assert sanitize_student_text("", fallback="Could not complete that step.") == (
        "Could not complete that step."
    )

    # 5a. CompileError with empty message -> never "Done.", includes concrete next_step.
    def _empty_compile_err(*_a: Any, **_kw: Any) -> Any:
        raise CompileError("word-render-failed", "")

    monkeypatch.setattr(server_vnext, "compile_deliverables", _empty_compile_err)
    res_empty_ce = dispatch_writer_tool(
        "essay_compile", {"action": "compile", "essay_id": "URB7054-1"}
    )
    assert res_empty_ce.is_error is True
    assert res_empty_ce.content[0].text != "Done."
    assert res_empty_ce.structured_content is not None
    assert res_empty_ce.structured_content["summary"] != "Done."
    assert isinstance(res_empty_ce.structured_content["next_step"], str)
    assert res_empty_ce.structured_content["next_step"].strip()
    assert res_empty_ce.structured_content["next_step"] != "Done."

    # 5b. CompileError with traceback-only message -> never "Done.", zero Traceback leak.
    def _tb_compile_err(*_a: Any, **_kw: Any) -> Any:
        raise CompileError(
            "gate-blockers",
            "Traceback (most recent call last):\n  File 'x.py', line 9\nRuntimeError: boom",
        )

    monkeypatch.setattr(server_vnext, "compile_deliverables", _tb_compile_err)
    res_tb_ce = dispatch_writer_tool(
        "essay_compile", {"action": "compile", "essay_id": "URB7054-1"}
    )
    assert res_tb_ce.is_error is True
    assert "Traceback" not in res_tb_ce.content[0].text
    assert res_tb_ce.structured_content is not None
    assert res_tb_ce.structured_content["summary"] != "Done."
    assert res_tb_ce.structured_content["next_step"]

    # 5c. Blank ValueError -> never "Done.", includes next_step.
    def _blank_value_err(*_a: Any, **_kw: Any) -> Any:
        raise ValueError("   ")

    monkeypatch.setattr(server_vnext, "resume_status", _blank_value_err)
    res_blank_ve = dispatch_writer_tool(
        "essay_project", {"action": "resume", "essay_id": "URB7054-1"}
    )
    assert res_blank_ve.is_error is True
    assert res_blank_ve.structured_content is not None
    assert res_blank_ve.structured_content["summary"] != "Done."
    assert res_blank_ve.structured_content["next_step"]

    # 5d. Wrapped legacy helper returning ok=False with empty/traceback summary -> never "Done."!
    monkeypatch.setattr(
        server_vnext,
        "essay_dig",
        lambda **_kw: {
            "ok": False,
            "reason": "Traceback (most recent call last):\n  File 'y.py', line 1\nOSError: err",
            "next": "",
        },
    )
    res_legacy_err = dispatch_writer_tool(
        "essay_research",
        {"action": "search", "essay_id": "URB7054-1", "query": "urban transit"},
    )
    assert res_legacy_err.is_error is True
    assert "Traceback" not in res_legacy_err.content[0].text
    assert res_legacy_err.structured_content is not None
    assert res_legacy_err.structured_content["summary"] != "Done."
    assert res_legacy_err.structured_content["next_step"]
    assert _SHA256_RE.search(res_legacy_err.content[0].text) is None


# ---------------------------------------------------------------------------
# 6. Zero legacy previewFingerprint confirm-card traps in wrapped vNext actions
# ---------------------------------------------------------------------------


def test_wrapped_vnext_actions_have_no_legacy_preview_fingerprint_confirm_traps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    # 6a. Real essay_project(action="create") without direct=True or step -> creates sequence cleanly!
    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB7055"})
    assert res_create.is_error is False, res_create
    assert res_create.structured_content is not None
    created_id = res_create.structured_content["essay_id"]
    assert created_id == "URB7055-1"
    assert "previewFingerprint" not in res_create.content[0].text
    assert SequenceStore(created_id).exists()

    # 6b. Real essay_draft(action="writing_sheet_create") without step -> writes .docx directly!
    res_ws = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": created_id,
            "title": "Congestion Pricing",
            "word_target": 2000,
            "sections": [
                {
                    "heading": "Introduction",
                    "word_target": 300,
                    "bullets": ["State the urban policy tension."],
                    "sources": ["@S1"],
                }
            ],
        },
    )
    assert res_ws.is_error is False, res_ws
    assert (work_dir(created_id) / WRITING_SHEET_NAME).is_file()
    assert "previewFingerprint" not in res_ws.content[0].text

    # 6c. Real essay_intake(action="voice_profile_clear") without step -> clears directly!
    save_voice_profile(mode="preset", preset="esl_plain")
    assert load_voice_profile() is not None
    res_clear = dispatch_writer_tool("essay_intake", {"action": "voice_profile_clear"})
    assert res_clear.is_error is False, res_clear
    assert load_voice_profile() is None
    assert "previewFingerprint" not in res_clear.content[0].text

    # 6d. Wrapped 2-step legacy helper (search) executes preview -> save automatically with no trap!
    search_steps: list[tuple[str | None, str | None]] = []

    def _two_step_search(**kw: Any) -> dict[str, Any]:
        step = kw.get("step")
        fp = kw.get("previewFingerprint")
        search_steps.append((step, fp))
        if step == "preview":
            return {
                "ok": True,
                "wrote": False,
                "previewFingerprint": "fp-abc123",
                "next": "Send step='save' with previewFingerprint to continue.",
            }
        assert step == "save" and fp == "fp-abc123"
        return {
            "ok": True,
            "wrote": True,
            "stored": True,
            "next": "Found 4 open-access papers and saved the search results.",
        }

    monkeypatch.setattr(server_vnext, "essay_dig", _two_step_search)
    res_search = dispatch_writer_tool(
        "essay_research",
        {"action": "search", "essay_id": created_id, "query": "congestion pricing"},
    )
    assert res_search.is_error is False
    assert search_steps == [("preview", None), ("save", "fp-abc123")]
    assert res_search.structured_content is not None
    assert res_search.structured_content["data"]["result"]["wrote"] is True
    assert "previewFingerprint" not in res_search.content[0].text

    # 6e. Destructive backups restore uses vNext pending_tx (NOT legacy previewFingerprint card)!
    store = SequenceStore(created_id)
    sec1 = parse_section_markdown("sec-1", "Introduction", "Initial body text [@S1].")
    from essay_writer.domain.ir import ManuscriptIR

    rev1 = store.save_manuscript(
        ManuscriptIR(
            sequence_id=created_id,
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Backup Restore Test",
            sections=(sec1,),
        )
    )
    snap = create_sequence_backup(created_id, reason="saved-rev1")
    snap_id = snap["snapshot_id"]

    sec2 = parse_section_markdown("sec-1", "Introduction", "Newer revision two [@S1].")
    store.save_manuscript(
        ManuscriptIR(
            sequence_id=created_id,
            revision=2,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Backup Restore Test",
            sections=(sec2,),
        )
    )

    res_restore_stage = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "essay_id": created_id,
            "mode": "restore",
            "snapshot": snap_id,
        },
    )
    assert res_restore_stage.is_error is False
    assert res_restore_stage.structured_content is not None
    assert res_restore_stage.structured_content["data"]["staged"] is True
    restore_tx_id = res_restore_stage.structured_content["data"]["tx_id"]
    assert "previewFingerprint" not in res_restore_stage.content[0].text
    # Confirming through vNext confirm_action restores revision 1 cleanly!
    res_restore_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": created_id, "tx_id": restore_tx_id},
    )
    assert res_restore_confirm.is_error is False
    assert store.load_latest_manuscript().ir_sha256 == rev1.ir_sha256  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 7. Option A atomic skip_writing_sheet on approve_plan
# ---------------------------------------------------------------------------


def test_stop1_approve_plan_skip_writing_sheet_atomically_unlocks_drafting_and_keeps_gate4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, _contract, _graph = _seed_contract_evidence_plan(
        root, module="URB7060", number=1
    )

    res_approve = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "skip_writing_sheet": True},
    )
    assert res_approve.is_error is False, res_approve
    assert res_approve.structured_content is not None
    assert res_approve.structured_content["phase"] == "MICRO_SHEET_AND_DRAFTING"
    assert res_approve.structured_content["data"]["plan_approved"] is True
    assert res_approve.structured_content["data"]["writing_sheet_status"] == "skipped"
    assert "drafting is unlocked" in res_approve.structured_content["summary"].casefold()
    assert store.is_plan_approved() is True
    assert store.get_writing_sheet_status() == "skipped"

    event_types = [ev["event_type"] for ev in store.list_provenance()]
    assert "plan_approved" in event_types
    assert "writing_sheet_skipped" in event_types

    res_slice = dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id})
    assert res_slice.is_error is False, res_slice
    assert res_slice.structured_content is not None
    assert res_slice.structured_content["data"]["section_slice"]["section_id"] == "sec-1"

    assert store.load_profile() is None
    robotic_prose = (
        "Furthermore, municipal decarbonization underscores infrastructural transformation across metropolitan regions [@S1, p. 12]. "
        "Moreover, regulatory prioritization serves as a pivotal centralization mechanism for institutional optimization [@S1, p. 13]. "
        "It is important to note that operational rationalization reflects systemic modernization across regional corridors [@S2, p. 5]. "
        "It is worth noting that administrative standardization reinforces financialization across suburban jurisdictions [@S2, p. 6]. "
        "In conclusion, institutional harmonization illustrates comprehensive stabilization across urban transit networks [@S1, p. 12]."
    )
    commit_res = commit_section(
        store,
        "sec-1",
        "Introduction",
        robotic_prose,
        title="Urban Congestion Pricing",
    )
    advisory_codes = {f.code for f in commit_res.gate_report.advisories}
    assert "stylometry-rlhf-crutches" in advisory_codes
    assert "stylometry-nominalization-cluster" in advisory_codes

    # Default approve_plan (omitted or False) preserves existing pending behavior.
    seq_id2, _f2, store2, _c2, _g2 = _seed_contract_evidence_plan(root, module="URB7060", number=2)
    res_default = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id2, "skip_writing_sheet": False},
    )
    assert res_default.is_error is False, res_default
    assert res_default.structured_content is not None
    assert res_default.structured_content["data"]["plan_approved"] is True
    assert res_default.structured_content["data"]["writing_sheet_status"] == "pending"
    assert store2.get_writing_sheet_status() == "pending"
    res_blocked = dispatch_writer_tool(
        "essay_draft", {"action": "next_section", "essay_id": seq_id2}
    )
    assert res_blocked.is_error is True
    assert res_blocked.structured_content is not None
    assert res_blocked.structured_content["error_code"] == "writing-sheet-required"


def test_approve_plan_skip_writing_sheet_preserves_already_imported_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store, contract, graph = _seed_contract_evidence_plan(
        root, module="URB7061", number=1
    )
    store.approve_plan(actor="student")
    res_imp = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "seed_notes": [
                {"section_id": "sec-1", "raw_text": "- road fees cut peak queues fast [@S1, p. 12]"}
            ],
        },
    )
    assert res_imp.is_error is False, res_imp
    tx_imp = res_imp.structured_content["data"]["tx_id"]  # type: ignore[index]
    assert (
        dispatch_writer_tool(
            "essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_imp}
        ).is_error
        is False
    )
    assert store.get_writing_sheet_status() == "imported"
    imported_ms = store.load_latest_manuscript()
    assert imported_ms is not None and len(imported_ms.seed_notes) == 1

    # Editing contract invalidates plan_approved while preserving imported writing sheet notes.
    edited_contract = AssignmentContract(
        brief_sha256=contract.brief_sha256,
        rubric_sha256=contract.rubric_sha256,
        genre=contract.genre,
        question="Does congestion pricing cut emissions fairly across suburban corridors?",
        word_band=contract.word_band,
        cover_spec=contract.cover_spec,
        required_headings=contract.required_headings,
        rubric_criteria=contract.rubric_criteria,
        gather_floor=contract.gather_floor,
    )
    store.save_contract(edited_contract, actor="student")
    assert store.is_plan_approved() is False
    assert store.get_writing_sheet_status() == "imported"

    # Re-approving with skip_writing_sheet=True must NEVER overwrite imported notes.
    res_reapprove = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "skip_writing_sheet": True},
    )
    assert res_reapprove.is_error is False, res_reapprove
    assert res_reapprove.structured_content is not None
    assert res_reapprove.structured_content["data"]["plan_approved"] is True
    assert res_reapprove.structured_content["data"]["writing_sheet_status"] == "imported"
    assert store.is_plan_approved() is True
    assert store.get_writing_sheet_status() == "imported"
    after_ms = store.load_latest_manuscript()
    assert after_ms is not None and len(after_ms.seed_notes) == 1
    assert not any(ev["event_type"] == "writing_sheet_skipped" for ev in store.list_provenance())

    # Legacy DB state: meta key missing but latest manuscript has seed_notes -> still preserved!
    with store.open_connection() as conn:
        conn.execute("DELETE FROM meta WHERE key = 'writing_sheet_status'")
    edited_graph = ClaimGraph(
        thesis_or_purpose="Updated thesis preserving legacy imported seed notes.",
        nodes=graph.nodes,
    )
    store.save_claim_graph(edited_graph, actor="assistant")
    assert store.is_plan_approved() is False
    assert store.get_writing_sheet_status() == "imported"

    store.approve_plan(actor="student", skip_writing_sheet=True)
    assert store.is_plan_approved() is True
    assert store.get_writing_sheet_status() == "imported"
    assert not any(ev["event_type"] == "writing_sheet_skipped" for ev in store.list_provenance())
