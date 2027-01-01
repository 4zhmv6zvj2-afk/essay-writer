"""Tests for vNext PR 3: 5-phase FSM, read-only reviewer, confirm middleware, and compiler."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from helpers import make_standard_pdf, setup_workspace
from mcp import types

from essay_writer.domain.ir import (
    SCHEMA_VERSION,
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    RevisionTicket,
    RubricRow,
    StudentSeedNote,
    WordBand,
)
from essay_writer.domain.stylometry import compute_stylometric_profile
from essay_writer.engine.compiler import (
    CompileError,
    compile_deliverables,
    verify_ready_for_compile,
)
from essay_writer.engine.fsm import (
    HostSliceExecutor,
    Phase,
    SectionExecutor,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    resume_status,
    skip_micro_writing_sheet,
)
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.confirm_mw import (
    resolve_pending_action,
    stage_pending_action,
)
from essay_writer.mcp.elicitation import (
    SUPPORTED_PROTOCOL_VERSIONS,
    build_confirmation_prompt,
    build_elicitation_request,
    supports_elicitation,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
from essay_writer.workspace.durable import RepoSaveRefused, repo_root
from essay_writer.workspace.paths import sequence_dir


def _make_sequence(root: Path, module: str = "URB7010", number: int = 1) -> tuple[str, Path]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    _plant_sample_pdfs(folder)
    return seq_id, folder


def _plant_sample_pdfs(folder: Path) -> None:
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak traffic dropped by 18 percent across the inner cordon.",
                ],
                ["13", "Bus lane travel times improved across all monitored corridors."],
                ["14", "Dedicated cordon receipts funded regional bus expansion."],
            ]
        )
    )
    (sources_dir / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "4",
                    "Rural Commuter Equity Impacts",
                    "Household expenditure survey across outer districts.",
                ],
                ["5", "Rural shift workers lacked viable early-morning bus alternatives."],
                ["6", "Targeted fare discounts reduced commuter cost burdens."],
            ]
        )
    )
    (sources_dir / "patel-2021.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "20",
                    "Unrelated Coastal Freight Logistics",
                    "Port dredging improved shipping turnaround.",
                ],
                ["21", "Bulk vessel waiting times declined by nine hours."],
            ]
        )
    )


def _sample_contract(
    *,
    min_words: int = 40,
    max_words: int = 2500,
    target_words: int = 2000,
    required_headings: tuple[str, ...] = ("Introduction", "Equity Analysis", "Conclusion"),
    gather_floor: int = 3,
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing reduce emissions without harming rural commuters?",
        word_band=WordBand(
            min_words=min_words,
            max_words=max_words,
            target_words=target_words,
        ),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(
                ("Module", "URB7010"),
                ("Title", "Urban Congestion Pricing and Rural Commuter Equity"),
            ),
        ),
        required_headings=required_headings,
        rubric_criteria=(
            RubricRow(
                criterion="Critical synthesis",
                weight_percent=50.0,
                top_band_description="Integrates contrasting empirical studies with clear judgement.",
            ),
            RubricRow(
                criterion="Evidence & referencing",
                weight_percent=50.0,
                top_band_description="Accurate Harvard citations tied to printed page numbers.",
            ),
        ),
        gather_floor=gather_floor,
    )


def _sample_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/example.s1",
                locator="sources/smith-2023.pdf",
                printed_pages=("12", "13", "14"),
                quotes=("Peak traffic dropped by 18 percent across the inner cordon.",),
                key_findings=("Peak car trips fell 18 percent after cordon launch.",),
                journal="Transport Policy",
                volume="128",
                issue="2",
                pages="12-14",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                authors=("Jones, A.", "Lee, K."),
                year="2024",
                doi="10.1000/example.s2",
                locator="sources/jones-2024.pdf",
                printed_pages=("4", "5", "6"),
                quotes=("Rural shift workers lacked viable early-morning bus alternatives.",),
                key_findings=("Low-income outer commuters paid a higher income share.",),
                journal="Journal of Transport Geography",
                volume="114",
                issue="1",
                pages="4-6",
            ),
            EvidenceRecord(
                source_id="S3",
                title="Unrelated Coastal Freight Logistics",
                authors=("Patel, R.",),
                year="2021",
                doi="10.1000/example.s3",
                locator="sources/patel-2021.pdf",
                printed_pages=("20", "21"),
                key_findings=("Port dredging improved shipping turnaround.",),
                journal="Maritime Economics",
                volume="23",
                issue="4",
                pages="20-21",
            ),
        )
    )


def _sample_claim_graph() -> ClaimGraph:
    return ClaimGraph(
        thesis_or_purpose=(
            "Urban congestion charges cut peak emissions quickly, but fair outcomes depend on "
            "reinvesting toll revenue into rural transit links."
        ),
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-intro",
                claim_text="Cordon charges lower peak inner-city car volume within months.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="12",
                        quote_or_fact="Peak car trips fell 18 percent after launch.",
                    ),
                ),
                student_note="Keep the opening direct and mention peak hours.",
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-analysis",
                claim_text="Outer-ring commuters face uneven costs where bus links stay thin.",
                rhetorical_move="counter_evidence",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S2",
                        page="5",
                        quote_or_fact="Rural shift workers lacked viable early-morning buses.",
                    ),
                ),
            ),
            ClaimNode(
                claim_id="c3",
                section_id="sec-conclusion",
                claim_text="Combining cordon tolls with targeted rural transit rebates balances both goals.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="14"),
                    EvidenceSpanRef(source_id="S2", page="6"),
                ),
            ),
        ),
    )


def _sample_seed_notes() -> tuple[StudentSeedNote, ...]:
    return (
        StudentSeedNote(
            note_id="seed-1",
            section_id="sec-intro",
            kind="bullet",
            raw_text="- city charges cut peak car queues fast [@S1, p. 12]",
            citation_ids=("S1",),
        ),
        StudentSeedNote(
            note_id="seed-2",
            section_id="sec-analysis",
            kind="rough_sentence",
            raw_text="the policy make rural shift workers pay more when bus lines stay scarce [@S2, p. 5]",
            citation_ids=("S2",),
        ),
        StudentSeedNote(
            note_id="seed-3",
            section_id="sec-conclusion",
            kind="complete_sentence",
            raw_text="Reinvesting toll income into rural buses makes the road charge fairer [@S1, p. 14; @S2, p. 6].",
            citation_ids=("S1", "S2"),
        ),
    )


def _docx_all_text(path: Path) -> str:
    doc = open_docx_safe(path)
    return "\n".join(paragraph_text(p) for p in doc.paragraphs if paragraph_text(p).strip())


def test_full_five_phase_lifecycle_to_deterministic_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder = _make_sequence(root)
    store = SequenceStore(seq_id)

    # Phase 1: INGEST_CONTRACT
    assert compute_phase(store) is Phase.INGEST_CONTRACT
    snap1 = resume_status(store)
    assert snap1.current_phase is Phase.INGEST_CONTRACT
    assert snap1.completed_phases == ()
    assert snap1.recommended_sheet_points is None

    contract = _sample_contract()
    store.save_contract(contract, actor="student")
    past_profile = compute_stylometric_profile(
        [
            "Cities test road fees to cut morning traffic. Some drivers switch to rail quickly. "
            "Others still need cars for long rural trips."
        ],
        mode="student_samples",
        sample_hashes=("past-sample-1",),
    )
    store.save_profile(past_profile, actor="student")

    # Phase 2: EVIDENCE_GRAPH (stays in EVIDENCE_GRAPH until Stop 1 plan approval!)
    assert compute_phase(store) is Phase.EVIDENCE_GRAPH
    store.save_evidence(_sample_evidence(), actor="system")
    assert compute_phase(store) is Phase.EVIDENCE_GRAPH
    store.save_claim_graph(_sample_claim_graph(), actor="assistant")
    assert compute_phase(store) is Phase.EVIDENCE_GRAPH
    store.approve_plan(actor="student")

    # Phase 3: MICRO_SHEET_AND_DRAFTING
    assert compute_phase(store) is Phase.MICRO_SHEET_AND_DRAFTING
    snap3 = resume_status(store)
    assert snap3.recommended_sheet_points == 3  # 2000 target words -> 3 points
    assert snap3.remaining_section_ids == ("sec-intro", "sec-analysis", "sec-conclusion")

    # Import 3 rough/broken/complete Micro Writing Sheet points -> live Voice Anchor.
    blended_profile, seeded_ir = apply_micro_writing_sheet(store, _sample_seed_notes())
    assert blended_profile.mode == "combined"
    assert len(seeded_ir.seed_notes) == 3
    prov_types = [ev["event_type"] for ev in store.list_provenance()]
    assert "writing_sheet_imported" in prov_types

    # Fresh 1-section slice drafting with Mode A HostSliceExecutor.
    executor = HostSliceExecutor()
    assert isinstance(executor, SectionExecutor)

    slice_intro = next_section_slice(store)
    assert slice_intro.section_id == "sec-intro"
    assert slice_intro.heading == "Introduction"
    assert [r.source_id for r in slice_intro.evidence] == ["S1"]  # S2 and unrelated S3 excluded!
    assert [n.note_id for n in slice_intro.student_notes] == ["seed-1"]
    assert slice_intro.voice_targets["mode"] == "combined"
    brief_text = executor.draft_section(slice_intro)
    assert "Introduction" in brief_text
    assert "@S1" in brief_text
    assert "@S3" not in brief_text

    res1 = commit_section(
        store,
        "sec-intro",
        "Introduction",
        (
            "City road charges cut peak car queues fast after launch [@S1, p. 12]. "
            "Drivers in central zones shifted away from rush-hour trips within months."
        ),
        title="Urban Congestion Pricing and Rural Commuter Equity",
    )
    assert res1.phase is Phase.MICRO_SHEET_AND_DRAFTING

    slice_analysis = next_section_slice(store)
    assert slice_analysis.section_id == "sec-analysis"
    assert slice_analysis.heading == "Equity Analysis"
    assert [r.source_id for r in slice_analysis.evidence] == ["S2"]
    assert [n.note_id for n in slice_analysis.student_notes] == ["seed-2"]

    res2 = commit_section(
        store,
        "sec-analysis",
        "Equity Analysis",
        (
            "The policy makes rural shift workers pay more when bus lines stay scarce [@S2, p. 5]. "
            "Households living outside rail corridors absorb a larger share of daily travel costs."
        ),
    )
    assert res2.phase is Phase.MICRO_SHEET_AND_DRAFTING

    slice_concl = next_section_slice(store)
    assert slice_concl.section_id == "sec-conclusion"
    assert slice_concl.heading == "Conclusion"
    assert [r.source_id for r in slice_concl.evidence] == ["S1", "S2"]
    assert [n.note_id for n in slice_concl.student_notes] == ["seed-3"]

    res3 = commit_section(
        store,
        "sec-conclusion",
        "Conclusion",
        (
            "Reinvesting toll income into rural buses makes the road charge fairer [@S1, p. 14; @S2, p. 6]. "
            "Clear revenue ring-fencing keeps emission cuts intact while easing pressure on outer workers."
        ),
    )

    # Phase 4: VERIFY_AND_REVISE (all sections drafted & gate blockers clear, awaiting reviewer).
    assert res3.gate_report.passed is True
    assert res3.phase is Phase.VERIFY_AND_REVISE
    revisions_before_review = store.list_manuscript_revisions()

    # Independent read-only reviewer inspects & seals PASS verdict.
    review_ctx = inspect_for_review(seq_id)
    assert review_ctx.gate_report.passed is True
    assert review_ctx.manuscript.ir_sha256 == res3.manuscript.ir_sha256

    verdict = build_review_verdict(
        review_ctx,
        passed=True,
        rubric_rows=contract.rubric_criteria,
        revision_tickets=(
            RevisionTicket(
                ticket_id="t1",
                section_id="sec-analysis",
                sentence_id=None,
                reason="Optional clarity note on rural bus timetable.",
                excerpt="bus lines stay scarce",
                suggested_action="Keep as-is or specify early shift hours.",
                status="accepted_as_is",
                student_response="Kept concise.",
            ),
        ),
    )
    assert verdict.passed is True
    assert verdict.reviewer_seat == "reviewer"
    assert verdict.ir_sha256 == res3.manuscript.ir_sha256

    record_review_verdict(seq_id, verdict)
    assert store.list_manuscript_revisions() == revisions_before_review

    # Stop 4: student approves reviewed draft before COMPILE unlocks.
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    store.approve_draft_for_compile(res3.manuscript.ir_sha256, actor="student")

    # Phase 5: COMPILE
    assert compute_phase(store) is Phase.COMPILE
    snap5 = resume_status(store)
    assert snap5.current_phase is Phase.COMPILE
    assert snap5.review_passed_for_current_ir is True
    assert snap5.completed_phases == (
        Phase.INGEST_CONTRACT,
        Phase.EVIDENCE_GRAPH,
        Phase.MICRO_SHEET_AND_DRAFTING,
        Phase.VERIFY_AND_REVISE,
    )

    compiled = compile_deliverables(seq_id)
    assert compiled.ir_sha256 == res3.manuscript.ir_sha256
    assert compiled.docx_path == folder / "URB7010-final.docx"
    assert compiled.findings_path == folder / "URB7010-findings.docx"
    assert compiled.comments_path == folder / "URB7010-comments.docx"
    assert compiled.provenance_path == folder / "URB7010-provenance.json"

    for artifact in (
        compiled.docx_path,
        compiled.findings_path,
        compiled.comments_path,
        compiled.provenance_path,
    ):
        assert artifact.is_file()

    assert hashlib.sha256(compiled.docx_path.read_bytes()).hexdigest() == compiled.docx_sha256

    final_text = _docx_all_text(compiled.docx_path)
    assert "Smith, 2023" in final_text
    assert "Jones and Lee, 2024" in final_text
    assert "References" in final_text
    assert "Urban congestion pricing in practice" in final_text
    assert "@S1" not in final_text

    findings_text = _docx_all_text(compiled.findings_path)
    assert "Critical synthesis" in findings_text
    assert "Outcome: Passed" in findings_text

    comments_text = _docx_all_text(compiled.comments_path)
    assert "sec-intro" in comments_text
    assert "t1" in comments_text
    assert "Kept concise." in comments_text

    prov = json.loads(compiled.provenance_path.read_text(encoding="utf-8"))
    assert prov["schema_version"] == SCHEMA_VERSION
    assert prov["sequence_id"] == seq_id
    assert prov["ir_sha256"] == res3.manuscript.ir_sha256
    assert prov["docx_sha256"] == compiled.docx_sha256
    assert prov["writing_sheet_seed_count"] == 3
    assert len(prov["opened_sources"]) == 3
    assert prov["review_seal"]["passed"] is True
    assert len(prov["revision_log"]) == 3
    assert any(ev["event_type"] == "writing_sheet_imported" for ev in prov["provenance_events"])

    # Compiled event appended to sequence.db and zero WAL/SHM sidecars left behind.
    assert store.list_provenance()[-1]["event_type"] == "compiled"
    sidecars = [p.name for p in folder.iterdir() if p.name.endswith(("-wal", "-shm", "-journal"))]
    assert sidecars == []


def test_sudden_shutdown_and_multiday_resume_with_surviving_pending_tx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="MOD2001", number=2)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract())
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Urban charges reduce rush-hour car queues quickly [@S1, p. 12].",
        title="Road Pricing Review",
    )

    ten_days_ago = (datetime.now(UTC) - timedelta(days=10)).replace(microsecond=0).isoformat()
    staged = stage_pending_action(
        store,
        action="commit_section",
        summary="Save Equity Analysis draft",
        diff_preview="+ Rural workers pay more when early buses are missing [@S2, p. 5].",
        payload={
            "section_id": "sec-analysis",
            "heading": "Equity Analysis",
            "body_markdown": "Rural workers pay more when early buses are missing [@S2, p. 5].",
        },
        created_at=ten_days_ago,
    )
    assert staged.created_at == ten_days_ago

    # Drop store instance to simulate sudden shutdown and fresh chat 10 days later.
    del store
    reopened = SequenceStore(seq_id)
    snapshot = resume_status(reopened)
    assert snapshot.sequence_id == seq_id
    assert snapshot.current_phase is Phase.MICRO_SHEET_AND_DRAFTING
    assert snapshot.completed_phases == (Phase.INGEST_CONTRACT, Phase.EVIDENCE_GRAPH)
    assert snapshot.drafted_section_ids == ("sec-intro",)
    assert snapshot.remaining_section_ids == ("sec-analysis", "sec-conclusion")
    assert len(snapshot.pending_actions) == 1
    assert snapshot.pending_actions[0].tx_id == staged.tx_id
    assert "unconfirmed preview" in snapshot.next_action_summary.lower()

    # Confirm the 10-day-old preview cleanly!
    resolution = resolve_pending_action(
        reopened,
        staged.tx_id,
        decision="confirm",
        on_confirm=lambda payload: commit_section(
            reopened,
            payload["section_id"],
            payload["heading"],
            payload["body_markdown"],
        ),
    )
    assert resolution.status == "confirmed"
    assert resolution.result is not None
    assert reopened.list_pending_tx() == []

    after_snap = resume_status(reopened)
    assert after_snap.drafted_section_ids == ("sec-intro", "sec-analysis")
    assert after_snap.remaining_section_ids == ("sec-conclusion",)

    # Verify discard path leaves manuscript untouched.
    discardable = stage_pending_action(
        reopened,
        action="commit_section",
        summary="Draft conclusion candidate",
        diff_preview="+ Candidate conclusion",
        payload={"section_id": "sec-conclusion"},
    )
    called = False

    def _never_called(_payload: dict[str, object]) -> str:
        nonlocal called
        called = True
        return "unexpected"

    discarded = resolve_pending_action(
        reopened,
        discardable.tx_id,
        decision="discard",
        on_confirm=_never_called,
    )
    assert discarded.status == "discarded"
    assert called is False
    assert reopened.load_pending_tx(discardable.tx_id) is None


def test_tamper_after_review_pass_refuses_compile_until_fresh_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7011", number=1)
    store = SequenceStore(seq_id)

    # Empty store refuses compile with missing-manuscript.
    with pytest.raises(CompileError) as missing_exc:
        compile_deliverables(seq_id)
    assert missing_exc.value.code == "missing-manuscript"

    store.save_contract(_sample_contract(min_words=20))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "City tolls lower central congestion rapidly after launch [@S1, p. 12].",
        title="Congestion Pricing",
    )
    commit_section(
        store,
        "sec-analysis",
        "Equity Analysis",
        "Rural shift drivers absorb higher daily costs without buses [@S2, p. 5].",
    )
    commit_section(
        store,
        "sec-conclusion",
        "Conclusion",
        "Targeted bus funding balances lower emissions with commuter fairness [@S1, p. 14; @S2, p. 6].",
    )

    ctx1 = inspect_for_review(seq_id)
    v1 = build_review_verdict(ctx1, passed=True)
    record_review_verdict(seq_id, v1)
    store.approve_draft_for_compile(v1.ir_sha256, actor="student")
    assert compute_phase(store) is Phase.COMPILE

    # Edit ONE word after Reviewer PASS -> ir_sha256 changes -> compile MUST refuse!
    edited = commit_section(
        store,
        "sec-conclusion",
        "Conclusion",
        "Targeted bus funding balances lower emissions with rural fairness [@S1, p. 14; @S2, p. 6].",
    )
    assert edited.manuscript.ir_sha256 != v1.ir_sha256
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE

    with pytest.raises(CompileError) as tamper_exc:
        compile_deliverables(seq_id)
    assert tamper_exc.value.code == "unreviewed-manuscript"

    # Trying to record a verdict bound to the OLD ir_sha256 also fails.
    with pytest.raises(ValueError, match="ir_sha256"):
        record_review_verdict(seq_id, v1)

    # Fresh Reviewer PASS + Stop 4 student approval on the new ir_sha256 unlocks compilation.
    ctx2 = inspect_for_review(seq_id)
    v2 = build_review_verdict(ctx2, passed=True)
    record_review_verdict(seq_id, v2)
    store.approve_draft_for_compile(v2.ir_sha256, actor="student")
    result = compile_deliverables(seq_id)
    assert result.ir_sha256 == edited.manuscript.ir_sha256
    assert result.docx_path.is_file()


def test_reviewer_enforces_false_when_hard_blockers_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7012", number=1)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(min_words=100))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    # Unknown source @S99 + word count far below minimum (100 words).
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Unknown source cited here [@S99, p. 1].",
        title="Blocked Draft",
    )

    ctx = inspect_for_review(seq_id)
    assert len(ctx.gate_report.blockers) >= 2
    codes = {b.code for b in ctx.gate_report.blockers}
    assert "citation-unknown-source" in codes
    assert "contract-word-count-low" in codes

    # Attempting to rubber-stamp passed=True is forced to passed=False!
    verdict = build_review_verdict(
        ctx,
        passed=True,
        extra_craft_findings=(
            GateFinding(
                code="reviewer-note",
                severity="advisory",
                gate_group="stylometry",
                section_id="sec-intro",
                message="Expand analysis with verified evidence.",
            ),
        ),
    )
    assert verdict.passed is False
    assert verdict.reviewer_seat == "reviewer"
    finding_codes = {f.code for f in verdict.craft_findings}
    assert "citation-unknown-source" in finding_codes
    assert "reviewer-note" in finding_codes

    record_review_verdict(seq_id, verdict)
    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id)
    assert exc_info.value.code == "unreviewed-manuscript"


def test_stale_pending_tx_refused_when_manuscript_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7013", number=1)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(min_words=10))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    # Case A: staged before any manuscript exists (base_ir_sha256 == ""), then rev 1 lands.
    pre_tx = stage_pending_action(
        store,
        action="commit_section",
        summary="Pre-manuscript draft",
        diff_preview="+ initial text",
        payload={"section_id": "sec-intro"},
    )
    assert pre_tx.base_ir_sha256 == ""

    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "First committed revision with verified citation [@S1, p. 12].",
        title="Freshness Check",
    )

    invoked = False

    def _on_confirm(_payload: dict[str, object]) -> str:
        nonlocal invoked
        invoked = True
        return "ran"

    res_pre = resolve_pending_action(
        store,
        pre_tx.tx_id,
        decision="confirm",
        on_confirm=_on_confirm,
    )
    assert res_pre.status == "stale"
    assert invoked is False
    assert store.load_pending_tx(pre_tx.tx_id) is None

    # Case B: staged against rev 1, then rev 2 lands before confirm.
    rev1_tx = stage_pending_action(
        store,
        action="commit_section",
        summary="Update intro from rev 1",
        diff_preview="+ revision 1 edit",
        payload={"section_id": "sec-intro"},
    )
    assert rev1_tx.base_ir_sha256 != ""

    commit_section(
        store,
        "sec-analysis",
        "Equity Analysis",
        "Second revision alters latest ir_sha256 [@S2, p. 5].",
    )

    res_rev1 = resolve_pending_action(
        store,
        rev1_tx.tx_id,
        decision="confirm",
        on_confirm=_on_confirm,
    )
    assert res_rev1.status == "stale"
    assert invoked is False

    # Case C: unknown tx_id returns missing.
    res_missing = resolve_pending_action(
        store,
        "tx-does-not-exist",
        decision="confirm",
        on_confirm=_on_confirm,
    )
    assert res_missing.status == "missing"


def test_dual_era_elicitation_capabilities_and_form_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7014", number=1)
    store = SequenceStore(seq_id)

    assert SUPPORTED_PROTOCOL_VERSIONS == ("2026-07-28", "2025-11-25")

    # Negative / unsupported capability payloads.
    assert supports_elicitation(None) is False
    assert supports_elicitation({}) is False
    assert supports_elicitation({"elicitation": None}) is False
    assert supports_elicitation({"elicitation": False}) is False
    assert supports_elicitation({"elicitation": True}) is False
    assert supports_elicitation({"elicitation": {"form": False}}) is False
    assert supports_elicitation({"elicitation": {"form": True}}) is False
    assert supports_elicitation({"elicitation": {"form": None, "url": {}}}) is False
    assert supports_elicitation({"elicitation": {"url": {}}}) is False
    assert supports_elicitation({"elicitation": {"unknownMode": {}}}) is False
    assert supports_elicitation({"_meta": {"capabilities": {"elicitation": {"form": {}}}}}) is False

    # 2025-11-25 top-level capabilities (shorthand and explicit form).
    assert supports_elicitation({"elicitation": {}}) is True
    assert supports_elicitation({"elicitation": {"form": {}}}) is True
    assert supports_elicitation({"elicitation": {"form": {}, "url": {}}}) is True

    # 2026-07-28 per-request `_meta[CLIENT_CAPABILITIES_META_KEY]` envelope.
    caps_2026 = {"_meta": {types.CLIENT_CAPABILITIES_META_KEY: {"elicitation": {"form": {}}}}}
    assert supports_elicitation(caps_2026) is True

    pending = stage_pending_action(
        store,
        action="compile_deliverables",
        summary="Compile final Word files for URB7014",
        diff_preview="Will write URB7014-final.docx and provenance record.",
        payload={"essay_id": seq_id},
    )

    req = build_elicitation_request(pending)
    assert req["method"] == "elicitation/create"
    assert req["params"]["mode"] == "form"
    schema = req["params"]["requestedSchema"]
    assert schema["type"] == "object"
    assert schema["required"] == ["decision"]
    decision_schema = schema["properties"]["decision"]
    assert "enum" not in decision_schema
    assert "enumNames" not in decision_schema
    assert decision_schema["oneOf"] == [
        {"const": "confirm", "title": "Confirm and save"},
        {"const": "discard", "title": "Discard preview"},
    ]
    assert schema["properties"]["note"]["type"] == "string"
    assert req["fallback"]["tx_id"] == pending.tx_id

    prompt_elicit = build_confirmation_prompt(pending, caps_2026)
    assert prompt_elicit["mode"] == "elicitation"
    assert prompt_elicit["elicitation"]["method"] == "elicitation/create"

    prompt_fallback = build_confirmation_prompt(pending, {})
    assert prompt_fallback["mode"] == "chat_fallback"
    assert prompt_fallback["pending"]["tx_id"] == pending.tx_id


def test_compile_refuses_checkout_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7015", number=1)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(min_words=5, required_headings=("Introduction",)))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Urban road charges cut peak traffic quickly [@S1, p. 12].",
        title="Checkout Guard",
    )
    record_review_verdict(seq_id, build_review_verdict(inspect_for_review(seq_id), passed=True))

    with pytest.raises(RepoSaveRefused):
        compile_deliverables(seq_id, output_dir=repo_root() / "src")


def test_revision_slice_surfaces_existing_markdown_and_open_tickets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7016", number=1)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(min_words=15))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")

    # Standalone Micro Writing Sheet without prior past-sample profile sets mode="writing_sheet".
    sheet_profile, _ir = apply_micro_writing_sheet(store, (_sample_seed_notes()[0],))
    assert sheet_profile.mode == "writing_sheet"

    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "City road charges cut peak car queues fast [@S1, p. 12].",
        title="Revision Slice Test",
    )
    commit_section(
        store,
        "sec-analysis",
        "Equity Analysis",
        "Rural shift drivers pay more without early buses [@S2, p. 5].",
    )
    commit_section(
        store,
        "sec-conclusion",
        "Conclusion",
        "Reinvesting toll income into rural buses makes the charge fairer [@S1, p. 14; @S2, p. 6].",
    )

    # Record a FAIL review with one open ticket targeting sec-analysis.
    ctx = inspect_for_review(seq_id)
    open_ticket = RevisionTicket(
        ticket_id="t-open-1",
        section_id="sec-analysis",
        sentence_id=None,
        reason="Clarify which shift hours lack bus service.",
        excerpt="without early buses",
        suggested_action="Add concrete shift timing from @S2.",
        status="open",
    )
    record_review_verdict(
        seq_id,
        build_review_verdict(ctx, passed=False, revision_tickets=(open_ticket,)),
    )

    snap = resume_status(store)
    assert snap.current_phase is Phase.VERIFY_AND_REVISE
    assert [t.ticket_id for t in snap.open_revision_tickets] == ["t-open-1"]

    # Default next_section_slice picks the section with an open revision ticket!
    rev_slice = next_section_slice(store)
    assert rev_slice.section_id == "sec-analysis"
    assert rev_slice.existing_section_markdown is not None
    assert "Rural shift drivers" in rev_slice.existing_section_markdown
    assert [t.ticket_id for t in rev_slice.open_tickets] == ["t-open-1"]


def test_compile_refuses_gate_blockers_even_if_verdict_was_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7017", number=1)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(min_words=500, required_headings=("Introduction",)))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        "Urban road charges cut peak traffic quickly [@S1, p. 12].",
        title="Gate Blocker Compile Guard",
    )
    record_review_verdict(
        seq_id,
        build_review_verdict(
            inspect_for_review(seq_id, word_count_acknowledged=True),
            passed=True,
        ),
    )

    # Without word-count acknowledgement, Gate 2 blocks compile even if a PASS verdict was recorded.
    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id)
    assert exc_info.value.code == "gate-blockers"

    # With explicit acknowledgement and Stop 4 student approval, compile proceeds deterministically.
    store.approve_draft_for_compile(actor="student")
    compiled = compile_deliverables(seq_id, word_count_acknowledged=True)
    assert compiled.docx_path.is_file()


def test_compile_provenance_includes_decision_ai_audit_only_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.decisions import audit_cache, provenance_store

    root = setup_workspace(tmp_path, monkeypatch)
    seq_no_ai, _folder_no_ai = _make_sequence(root, module="URB7018", number=1)
    store_no_ai = SequenceStore(seq_no_ai)
    store_no_ai.save_contract(_sample_contract(min_words=10, required_headings=("Introduction",)))
    store_no_ai.save_evidence(_sample_evidence())
    store_no_ai.save_claim_graph(_sample_claim_graph())
    store_no_ai.approve_plan(actor="student")
    skip_micro_writing_sheet(store_no_ai)
    commit_section(
        store_no_ai,
        "sec-intro",
        "Introduction",
        "Urban road charges cut peak traffic quickly [@S1, p. 12].",
        title="No Decision AI Compile",
    )
    record_review_verdict(
        seq_no_ai,
        build_review_verdict(inspect_for_review(seq_no_ai), passed=True),
    )
    store_no_ai.approve_draft_for_compile(actor="student")
    compiled_no_ai = compile_deliverables(seq_no_ai)
    prov_no_ai = json.loads(compiled_no_ai.provenance_path.read_text(encoding="utf-8"))
    assert "decision_ai_audit" not in prov_no_ai
    public_events_no_ai = [
        ev for ev in store_no_ai.list_provenance() if ev["event_type"] != "gate_blockers"
    ]
    assert prov_no_ai["provenance_events"] == public_events_no_ai
    assert prov_no_ai["provenance_events"][-1]["event_type"] == "compiled"

    seq_ai, folder_ai = _make_sequence(root, module="URB7019", number=1)
    store_ai = SequenceStore(seq_ai)
    store_ai.save_contract(_sample_contract(min_words=10, required_headings=("Introduction",)))
    store_ai.save_evidence(_sample_evidence())
    store_ai.save_claim_graph(_sample_claim_graph())
    store_ai.approve_plan(actor="student")
    skip_micro_writing_sheet(store_ai)
    commit_section(
        store_ai,
        "sec-intro",
        "Introduction",
        "Urban road charges cut peak traffic quickly [@S1, p. 12].",
        title="Decision AI Provenance Compile",
    )
    record_review_verdict(
        seq_ai,
        build_review_verdict(inspect_for_review(seq_ai), passed=True),
    )
    store_ai.approve_draft_for_compile(actor="student")
    provenance_store.record_decision_provenance_run(
        folder_ai,
        stage="claim_audit_text",
        providers_used=[
            {
                "provider": "typesafe",
                "model": "jev-1.16.0",
                "prompt_version": audit_cache.CLAIM_AUDIT_PROMPT_VERSION,
            }
        ],
        fallback_hops=[
            {
                "failed_provider": "gemini",
                "outcome": "rate_limited",
                "backup_used": "typesafe",
                "fallback_to_local": False,
            }
        ],
    )
    compiled_ai = compile_deliverables(seq_ai)
    prov_ai = json.loads(compiled_ai.provenance_path.read_text(encoding="utf-8"))
    assert prov_ai["decision_ai_audit"] == {
        "lanes": {
            "claim_audit_text": [
                {
                    "provider": "typesafe",
                    "model": "jev-1.16.0",
                    "prompt_version": audit_cache.CLAIM_AUDIT_PROMPT_VERSION,
                }
            ]
        },
        "fallback_hops": [
            {
                "stage": "claim_audit_text",
                "failed_provider": "gemini",
                "outcome": "rate_limited",
                "backup_used": "typesafe",
                "fallback_to_local": False,
            }
        ],
    }
    public_events_ai = [
        ev for ev in store_ai.list_provenance() if ev["event_type"] != "gate_blockers"
    ]
    assert prov_ai["provenance_events"] == public_events_ai
    assert prov_ai["provenance_events"][-1]["event_type"] == "compiled"
    findings_text = _docx_all_text(compiled_ai.findings_path)
    assert "jev-1.16.0" not in findings_text
    assert "gemini-decision-2" not in findings_text


def test_body_first_drafting_orders_by_required_headings_and_heals_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(root, module="URB7042", number=1)
    store = SequenceStore(seq_id)
    contract = _sample_contract(
        min_words=10,
        required_headings=("Introduction", "Thermal Performance", "Design Limits", "Conclusion"),
    )
    store.save_contract(contract)
    store.save_evidence(_sample_evidence())
    claim_graph = ClaimGraph(
        thesis_or_purpose="Urban road pricing cuts peak demand within clear equity limits.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="thermal-performance",
                claim_text="Peak traffic dropped by 18 percent across the inner cordon.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="design-limits",
                claim_text="Rural shift workers lacked viable early-morning bus alternatives.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
            ),
        ),
    )
    store.save_claim_graph(claim_graph)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")

    commit_section(
        store,
        "thermal-performance",
        "Thermal Performance",
        "Peak traffic dropped by 18 percent across the inner cordon [@S1, p. 12].",
        title="Heading Order Test",
    )
    commit_section(
        store,
        "design-limits",
        "Design Limits",
        "Rural shift workers lacked viable early-morning bus alternatives [@S2, p. 5].",
    )
    commit_section(
        store,
        "introduction",
        "Introduction",
        "This essay evaluates peak traffic and rural transit limits.",
    )
    res_last = commit_section(
        store,
        "conclusion",
        "Conclusion",
        "Policy design should pair pricing with targeted bus support.",
    )
    expected_order = ["Introduction", "Thermal Performance", "Design Limits", "Conclusion"]
    assert [sec.heading for sec in res_last.manuscript.sections] == expected_order

    store.save_manuscript(
        replace(
            res_last.manuscript,
            revision=res_last.manuscript.revision + 1,
            sections=tuple(reversed(res_last.manuscript.sections)),
            ir_sha256="",
        ),
        actor="student",
        summary="Simulate out-of-order manuscript",
    )
    healed = commit_section(
        store,
        "design-limits",
        "Design Limits",
        "Rural shift workers lacked viable early-morning bus alternatives across outer districts [@S2, p. 5].",
    )
    assert [sec.heading for sec in healed.manuscript.sections] == expected_order

    record_review_verdict(
        seq_id,
        build_review_verdict(
            inspect_for_review(seq_id, word_count_acknowledged=True),
            passed=True,
        ),
    )
    store.approve_draft_for_compile(actor="student")
    compiled = compile_deliverables(seq_id, word_count_acknowledged=True)
    doc = open_docx_safe(compiled.docx_path)
    headings = [
        paragraph_text(p).strip()
        for p in doc.paragraphs
        if getattr(p.style, "name", "").startswith("Heading")
    ]
    assert [h for h in headings if h in expected_order] == expected_order


def test_verify_ready_for_compile_word_band_ack_and_stale_hash_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder = _make_sequence(tmp_path, module="URB7018", number=1)
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(_sample_contract(min_words=400, max_words=600, target_words=500))
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")

    commit_section(
        store,
        "introduction",
        "Introduction",
        "Urban congestion pricing shifts travel demand across peak hours [@S1, p. 12].",
        title="Congestion Pricing Equity",
    )
    commit_section(
        store,
        "equity-analysis",
        "Equity Analysis",
        "Rural shift workers lacked viable early-morning bus alternatives [@S2, p. 5].",
    )
    committed = commit_section(
        store,
        "conclusion",
        "Conclusion",
        "Cordon revenue should fund outer bus links [@S1, p. 14] and fare discounts [@S2, p. 6].",
    )
    ms = committed.manuscript

    with pytest.raises(CompileError) as exc_unreviewed:
        verify_ready_for_compile(store, require_student_approval=False)
    assert exc_unreviewed.value.code == "unreviewed-manuscript"

    record_review_verdict(
        seq_id,
        build_review_verdict(
            inspect_for_review(seq_id, word_count_acknowledged=True),
            passed=True,
        ),
    )

    with pytest.raises(CompileError) as exc_band:
        verify_ready_for_compile(
            store, require_student_approval=False, word_count_acknowledged=False
        )
    assert exc_band.value.code == "gate-blockers"
    assert "contract-word-count-low" in exc_band.value.details["blocker_codes"]

    with pytest.raises(CompileError) as exc_stale:
        verify_ready_for_compile(
            store,
            require_student_approval=False,
            expected_ir_sha256="f" * 64,
            word_count_acknowledged=True,
        )
    assert exc_stale.value.code == "unreviewed-manuscript"

    with pytest.raises(CompileError) as exc_unapproved:
        verify_ready_for_compile(store, require_student_approval=True, word_count_acknowledged=True)
    assert exc_unapproved.value.code == "student-approval-required"

    store.approve_draft_for_compile(ms.ir_sha256, actor="student")
    readiness = verify_ready_for_compile(
        store,
        require_student_approval=True,
        expected_ir_sha256=ms.ir_sha256,
        word_count_acknowledged=True,
    )
    assert readiness.manuscript.ir_sha256 == ms.ir_sha256
    assert readiness.verdict.passed is True
    assert readiness.gate_report.passed is True
    assert readiness.word_count_acknowledged is True
