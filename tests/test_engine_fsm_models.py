"""Direct unit tests for pure FSM models and helpers in ``essay_writer.engine.fsm_models``."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import pytest
from helpers import setup_workspace

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ManuscriptIR,
    PendingAction,
    RevisionTicket,
    SectionIR,
    SentenceUnit,
    StudentSeedNote,
    StylometricProfile,
    WordBand,
)
from essay_writer.engine import fsm, fsm_models
from essay_writer.engine.fsm import commit_section, resume_status, skip_micro_writing_sheet
from essay_writer.engine.fsm_models import (
    PHASE_ORDER,
    UI_STAGES,
    CommitSectionResult,
    Phase,
    ResumeSnapshot,
    SectionSlice,
    UiStage,
    allocate_target_words,
    build_voice_targets,
    canonicalize_seed_notes,
    format_commit_status_note,
    format_draft_craft_lines,
    humanize_section_id,
    merge_section_ordered,
    normalize_slug,
    planned_section_ids,
    resolve_section_heading,
    seed_note_matches_section,
)
from essay_writer.engine.gates import GateReport
from essay_writer.engine.sequence_eval import SequenceSnapshot, derive_ui_stage
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir
from essay_writer.workspace.vnext_projects import archive_module_direct, unarchive_module_direct


def _make_contract(
    *,
    target_words: int = 1200,
    required_headings: tuple[str, ...] = (),
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Does transit pricing reduce peak congestion?",
        word_band=WordBand(
            min_words=min(target_words, max(0, target_words - 200)),
            max_words=target_words + 200,
            target_words=target_words,
        ),
        cover_spec=CoverSpec(required_fields=("title",)),
        required_headings=required_headings,
        rubric_criteria=(),
        gather_floor=2,
    )


def _make_claim(
    claim_id: str,
    section_id: str,
    text: str = "Peak fares shift short trips.",
    *,
    refs: tuple[EvidenceSpanRef, ...] = (EvidenceSpanRef(source_id="S1"),),
    student_note: str | None = None,
) -> ClaimNode:
    return ClaimNode(
        claim_id=claim_id,
        section_id=section_id,
        claim_text=text,
        rhetorical_move="argument",
        evidence_refs=refs,
        student_note=student_note,
    )


def _make_evidence(source_id: str = "S1") -> EvidenceRecord:
    return EvidenceRecord(
        source_id=source_id,
        title="Transit Pricing Study",
        authors=("Doe, Jane",),
        year="2024",
        doi="10.1000/example",
        journal="Journal of Transport",
        url="https://example.org/paper",
        printed_pages=("12",),
        key_findings=("Peak fares cut weekday trips.",),
        quotes=("Demand fell during peak hours.",),
    )


def _make_section(section_id: str, heading: str, *, locked: bool = False) -> SectionIR:
    return SectionIR(
        section_id=section_id,
        heading=heading,
        heading_locked_by_outline=locked,
        paragraphs=(
            (
                SentenceUnit(
                    sentence_id="u1", text="Transit fares shifted demand.", origin="assistant"
                ),
            ),
        ),
    )


def test_reexports_match_fsm_models_identity() -> None:
    assert fsm.Phase is fsm_models.Phase
    assert fsm.PHASE_ORDER is fsm_models.PHASE_ORDER
    assert fsm.ResumeSnapshot is fsm_models.ResumeSnapshot
    assert fsm.SectionSlice is fsm_models.SectionSlice
    assert fsm.CommitSectionResult is fsm_models.CommitSectionResult
    assert fsm.resolve_section_heading is fsm_models.resolve_section_heading
    assert fsm.allocate_target_words is fsm_models.allocate_target_words
    assert fsm.seed_note_matches_section is fsm_models.seed_note_matches_section


def test_phase_enum_and_order() -> None:
    assert PHASE_ORDER == (
        Phase.INGEST_CONTRACT,
        Phase.EVIDENCE_GRAPH,
        Phase.MICRO_SHEET_AND_DRAFTING,
        Phase.VERIFY_AND_REVISE,
        Phase.COMPILE,
        Phase.COMPLETE,
    )
    assert [p.value for p in PHASE_ORDER] == [
        "INGEST_CONTRACT",
        "EVIDENCE_GRAPH",
        "MICRO_SHEET_AND_DRAFTING",
        "VERIFY_AND_REVISE",
        "COMPILE",
        "COMPLETE",
    ]


def test_planned_section_ids_and_slug_helpers() -> None:
    assert planned_section_ids(None) == ()
    graph = ClaimGraph(
        thesis_or_purpose="Transit pricing moderates congestion.",
        nodes=(
            _make_claim("c1", "sec-intro"),
            _make_claim("c2", "sec-policy"),
            _make_claim("c3", "sec-intro"),
        ),
    )
    assert planned_section_ids(graph) == ("sec-intro", "sec-policy")
    assert normalize_slug("Section 1_Policy Analysis") == "1 policy analysis"
    assert normalize_slug("  sec-bus_lanes  ") == "bus lanes"
    assert humanize_section_id("sec-bus_lanes") == "Bus Lanes"
    assert humanize_section_id("sec-") == "sec-"


def test_resolve_section_heading_precedence() -> None:
    existing = _make_section("sec-a", "Locked Outline Title", locked=True)
    assert resolve_section_heading(
        "sec-a",
        existing_section=existing,
        planned_ids=("sec-a",),
        contract=_make_contract(required_headings=("Ignored",)),
    ) == ("Locked Outline Title", True)

    contract = _make_contract(required_headings=("Introduction", "Policy Impacts"))
    assert resolve_section_heading(
        "sec-policy-impacts",
        existing_section=None,
        planned_ids=("sec-intro", "sec-policy-impacts"),
        contract=contract,
    ) == ("Policy Impacts", False)
    assert resolve_section_heading(
        "sec-custom",
        existing_section=None,
        planned_ids=("sec-intro", "sec-custom"),
        contract=contract,
    ) == ("Policy Impacts", False)
    assert resolve_section_heading(
        "sec-findings_review",
        existing_section=None,
        planned_ids=(),
        contract=None,
    ) == ("Findings Review", False)


def test_canonicalize_seed_notes_maps_headings_slugs_and_positions() -> None:
    graph = ClaimGraph(
        thesis_or_purpose="Pricing reduces peak loads.",
        nodes=(
            _make_claim("c1", "intro-frame"),
            _make_claim("c2", "fare-equity"),
        ),
    )
    contract = _make_contract(required_headings=("Introduction", "Equity Analysis"))
    notes = (
        StudentSeedNote(note_id="n1", section_id="intro-frame", kind="bullet", raw_text="Exact"),
        StudentSeedNote(note_id="n2", section_id="General", kind="bullet", raw_text="General"),
        StudentSeedNote(
            note_id="n3",
            section_id="equity analysis",
            kind="bullet",
            raw_text="By heading",
            citation_ids=("S1",),
        ),
        StudentSeedNote(
            note_id="n4",
            section_id="sec-equity_analysis",
            kind="bullet",
            raw_text="By slug",
        ),
        StudentSeedNote(note_id="n5", section_id="sec-1", kind="bullet", raw_text="Positional"),
        StudentSeedNote(note_id="n6", section_id="sec-9", kind="bullet", raw_text="Out of range"),
    )

    assert canonicalize_seed_notes(notes, claim_graph=None, contract=contract) is notes
    resolved = canonicalize_seed_notes(notes, claim_graph=graph, contract=contract)
    assert [n.section_id for n in resolved] == [
        "intro-frame",
        "General",
        "fare-equity",
        "fare-equity",
        "intro-frame",
        "sec-9",
    ]
    assert resolved[2].citation_ids == ("S1",)


def test_seed_note_matches_section() -> None:
    note_exact = StudentSeedNote(note_id="n1", section_id="sec-body", kind="bullet", raw_text="x")
    note_general = StudentSeedNote(
        note_id="n2", section_id="Unassigned", kind="bullet", raw_text="x"
    )
    note_heading = StudentSeedNote(
        note_id="n3", section_id="SEC-Policy Impact", kind="bullet", raw_text="x"
    )
    assert seed_note_matches_section(note_exact, "sec-body", "Body")
    assert seed_note_matches_section(note_general, "sec-other", "Other")
    assert seed_note_matches_section(note_heading, "sec-body", "Policy Impact")
    assert not seed_note_matches_section(note_exact, "sec-other", "Other")


def test_allocate_target_words() -> None:
    assert allocate_target_words("sec-a", claim_graph=None, contract=None) == 1000
    assert (
        allocate_target_words("sec-a", claim_graph=None, contract=_make_contract(target_words=20))
        == 50
    )
    graph = ClaimGraph(
        thesis_or_purpose="Word budget split.",
        nodes=(
            _make_claim("c1", "sec-a"),
            _make_claim("c2", "sec-b"),
            _make_claim("c3", "sec-b"),
            _make_claim("c4", "sec-b"),
        ),
    )
    contract = _make_contract(target_words=1000)
    assert allocate_target_words("sec-a", claim_graph=graph, contract=contract) == 250
    assert allocate_target_words("sec-b", claim_graph=graph, contract=contract) == 750
    assert allocate_target_words("sec-extra", claim_graph=graph, contract=contract) == 500


def test_build_voice_targets_default_and_custom() -> None:
    default_targets = build_voice_targets(None)
    assert isinstance(default_targets, MappingProxyType)
    assert default_targets["mode"] == "standard"
    assert default_targets["sentence_len_mean"] == 17.5
    assert default_targets["sentence_len_std"] == 7.0
    assert default_targets["nominalization_rate"] == 4.2
    assert default_targets["ceiling_rules"] == ()
    assert "10-24 words" in default_targets["guidance"]
    assert "mean ~17.5, std ~7.0" in default_targets["guidance"]
    assert "@S#" in default_targets["guidance"]

    with_ceiling = build_voice_targets(None, ceiling=("  Rule one.  ", "", "   ", "Rule two."))
    assert with_ceiling["ceiling_rules"] == ("Rule one.", "Rule two.")

    profile = StylometricProfile(
        mode="writing_sheet",
        sample_hashes=("0123456789abcdef",),
        sentence_len_mean=18.0,
        sentence_len_std=5.0,
        clause_depth_mean=1.4,
        nominalization_rate=3.2,
        discourse_marker_rate=1.1,
        passive_voice_ratio=0.12,
        integral_citation_ratio=0.25,
        long_word_rate=0.18,
        scrubbed_excerpts=("Short sample sentence.",),
    )
    targets = build_voice_targets(profile)
    assert targets["mode"] == "writing_sheet"
    assert targets["scrubbed_excerpts"] == ("Short sample sentence.",)
    assert targets["ceiling_rules"] == ()
    assert "13-23 words" in targets["guidance"]
    assert "3.2%" in targets["guidance"]
    with pytest.raises(TypeError):
        targets["mode"] = "other"  # type: ignore[index]


def test_format_draft_craft_lines_ceiling_and_plain_first_rules() -> None:
    without_ceiling = "\n".join(format_draft_craft_lines(build_voice_targets(None)))
    assert "Voice ceiling rules:" not in without_ceiling
    assert "Writing craft & visuals:" in without_ceiling
    assert "column" in without_ceiling and "bar" in without_ceiling and "line" in without_ceiling
    assert "plain-English takeaway" in without_ceiling
    assert "concrete actors" in without_ceiling
    assert "short punchy sentences" in without_ceiling
    assert "never alter student-authored sentences" in without_ceiling

    with_ceiling = "\n".join(
        format_draft_craft_lines(
            build_voice_targets(None, ceiling=("Lead with plain English.", "Use direct verbs."))
        )
    )
    assert "Voice ceiling rules:" in with_ceiling
    assert "- Lead with plain English." in with_ceiling
    assert "- Use direct verbs." in with_ceiling
    assert with_ceiling.index("Voice ceiling rules:") < with_ceiling.index(
        "Writing craft & visuals:"
    )


def test_format_commit_status_note_variants() -> None:
    highlight_with_tip = GateFinding(
        code="stylometry-clause-overload",
        severity="advisory",
        gate_group="stylometry",
        message="Stacked clauses.",
        remediation="Split stacked clauses into two clear sentences.",
    )
    highlight_blank_tip = GateFinding(
        code="stylometry-clause-overload",
        severity="advisory",
        gate_group="stylometry",
        message="Stacked clauses.",
        remediation="   ",
    )

    assert (
        format_commit_status_note(2, (highlight_with_tip,))
        == "2 required check(s) need fixing before independent review."
    )
    assert format_commit_status_note(0, (highlight_with_tip, highlight_blank_tip)) == (
        "All required checks passed, with 2 optional polish suggestion(s) "
        "(top: Split stacked clauses into two clear sentences)."
    )
    assert (
        format_commit_status_note(0, (highlight_blank_tip,))
        == "All required checks passed, with 1 optional polish suggestion(s)."
    )
    assert format_commit_status_note(0, ()) == "All required checks passed cleanly."


def test_resume_snapshot_to_dict() -> None:
    pending = PendingAction(
        tx_id="tx-1",
        action="commit_section",
        summary="Save intro",
        diff_preview="+intro",
        base_ir_sha256="",
        payload=MappingProxyType({"section_id": "sec-1"}),
        created_at="2026-01-01T00:00:00+00:00",
    )
    ticket = RevisionTicket(
        ticket_id="t1",
        section_id="sec-1",
        sentence_id="u1",
        reason="Tighten claim",
        excerpt="Old text",
        suggested_action="Clarify scope",
    )
    snap = ResumeSnapshot(
        sequence_id="essay-1",
        current_phase=Phase.VERIFY_AND_REVISE,
        completed_phases=(
            Phase.INGEST_CONTRACT,
            Phase.EVIDENCE_GRAPH,
            Phase.MICRO_SHEET_AND_DRAFTING,
        ),
        drafted_section_ids=("sec-1",),
        remaining_section_ids=(),
        pending_actions=(pending,),
        open_revision_tickets=(ticket,),
        latest_ir_sha256="b" * 64,
        review_passed_for_current_ir=False,
        recommended_sheet_points=3,
        next_action_summary="Address open note.",
        compiled_deliverables=MappingProxyType({"docx": "essay.docx"}),
    )
    data = snap.to_dict()
    assert data["current_phase"] == "VERIFY_AND_REVISE"
    assert data["completed_phases"] == [
        "INGEST_CONTRACT",
        "EVIDENCE_GRAPH",
        "MICRO_SHEET_AND_DRAFTING",
    ]
    assert data["drafted_section_ids"] == ["sec-1"]
    assert data["pending_actions"][0]["tx_id"] == "tx-1"
    assert data["open_revision_tickets"][0]["ticket_id"] == "t1"
    assert data["compiled_deliverables"] == {"docx": "essay.docx"}
    assert isinstance(data["compiled_deliverables"], dict)


def test_section_slice_and_commit_result_to_dict() -> None:
    claim = _make_claim(
        "c1",
        "sec-1",
        "Claim\x00text",
        refs=(EvidenceSpanRef(source_id="S1", page="12", quote_or_fact="Peak fell 8%."),),
        student_note="Keep concise.",
    )
    note = StudentSeedNote(note_id="n1", section_id="sec-1", kind="bullet", raw_text="Short point")
    voice = build_voice_targets(None, ceiling=("Keep prose clear.",))
    section_slice = SectionSlice(
        section_id="sec-1",
        heading="Introduction",
        heading_locked=True,
        target_words=300,
        claims=(claim,),
        evidence=(_make_evidence("S1"),),
        student_notes=(note,),
        student_note_instructions="Preserve voice.",
        voice_targets=voice,
        existing_section_markdown="Old draft.",
        anchored_evidence=(
            MappingProxyType({"claim_id": "c1", "printed_pages": ("12", "13"), "source_id": "S1"}),
        ),
    )
    slice_dict = section_slice.to_dict()
    assert slice_dict["untrusted"] is True
    assert slice_dict["untrusted_notice"] == UNTRUSTED_FENCE
    assert isinstance(slice_dict["voice_targets"]["scrubbed_excerpts"], list)
    assert slice_dict["voice_targets"]["ceiling_rules"] == ["Keep prose clear."]
    assert slice_dict["anchored_evidence"][0]["printed_pages"] == ["12", "13"]
    assert "\x00" not in slice_dict["claims"][0]["claim_text"]
    assert slice_dict["claims"][0]["evidence_refs"][0]["page"] == "12"

    manuscript = ManuscriptIR(
        sequence_id="essay-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="c" * 64,
        title="Transit Pricing",
        sections=(_make_section("sec-1", "Introduction"),),
    )
    finding = GateFinding(
        code="style-note",
        severity="advisory",
        gate_group="stylometry",
        message="Consider shorter phrasing.",
    )
    report = GateReport(
        ir_sha256=manuscript.ir_sha256,
        passed=True,
        blockers=(),
        advisories=(),
        polish_highlights=(finding,),
        word_count=4,
        cited_ids=(),
    )
    unanchored: tuple[Mapping[str, object], ...] = (
        MappingProxyType({"source_id": "S1", "printed_pages": ("12", "13")}),
    )
    commit_res = CommitSectionResult(
        manuscript=manuscript,
        gate_report=report,
        phase=Phase.VERIFY_AND_REVISE,
        polish_highlights=(finding,),
        unanchored_citation_notes=unanchored,
    )
    res_dict = commit_res.to_dict()
    assert res_dict["phase"] == "VERIFY_AND_REVISE"
    assert res_dict["polish_highlights"][0]["code"] == "style-note"
    assert res_dict["unanchored_citation_notes"] == [
        {"source_id": "S1", "printed_pages": ["12", "13"]}
    ]


def test_merge_section_ordered_precedence_and_duplicate_slug_guard() -> None:
    req = ("Introduction", "Thermal Performance", "Conclusion")
    planned = ("thermal-performance", "design-limits")

    secs: tuple[SectionIR, ...] = ()
    secs = merge_section_ordered(
        secs,
        _make_section("extra-a", "Appendix A"),
        required_headings=req,
        planned_ids=planned,
    )
    secs = merge_section_ordered(
        secs,
        _make_section("design-limits", "Design Limits"),
        required_headings=req,
        planned_ids=planned,
    )
    secs = merge_section_ordered(
        secs,
        _make_section("thermal-performance", "Thermal Performance"),
        required_headings=req,
        planned_ids=planned,
    )
    secs = merge_section_ordered(
        secs,
        _make_section("extra-b", "Appendix B"),
        required_headings=req,
        planned_ids=planned,
    )
    secs = merge_section_ordered(
        secs,
        _make_section("conclusion", "Overview Ending"),
        required_headings=req,
        planned_ids=planned,
    )
    secs = merge_section_ordered(
        secs,
        _make_section("intro-alt", "Introduction"),
        required_headings=req,
        planned_ids=planned,
    )
    secs = merge_section_ordered(
        secs,
        _make_section("introduction", "Preface"),
        required_headings=req,
        planned_ids=planned,
    )
    assert [sec.section_id for sec in secs] == [
        "intro-alt",
        "thermal-performance",
        "conclusion",
        "design-limits",
        "extra-a",
        "extra-b",
        "introduction",
    ]

    updated = merge_section_ordered(
        tuple(reversed(secs)),
        _make_section("design-limits", "Design Limits Updated"),
        required_headings=(),
        planned_ids=planned,
    )
    assert [sec.section_id for sec in updated[:2]] == ["thermal-performance", "design-limits"]


def _make_sequence_snapshot(
    *,
    claim_graph: ClaimGraph | None = None,
    manuscript: ManuscriptIR | None = None,
    plan_approved: bool = False,
    writing_sheet_status: Any = "pending",
    pending_actions: tuple[PendingAction, ...] = (),
    version_archived: bool = False,
    version_archived_reason: Any = None,
) -> SequenceSnapshot:
    return SequenceSnapshot(
        essay_id="URB7010-1",
        db_path=Path("/tmp/sequence.db"),
        contract=_make_contract(),
        evidence=EvidenceCatalog(records=(_make_evidence("S1"),)),
        claim_graph=claim_graph,
        profile=None,
        manuscript=manuscript,
        word_count_acknowledged=False,
        version_archived=version_archived,
        version_archived_reason=version_archived_reason,
        plan_approved=plan_approved,
        writing_sheet_status=writing_sheet_status,
        pending_actions=pending_actions,
    )


def test_ui_stages_and_resume_snapshot_default_and_serialization() -> None:
    assert UI_STAGES == (
        "brief",
        "research",
        "plan",
        "notes",
        "drafting",
        "editing",
        "archived",
    )
    assert "missing_pdfs" not in UI_STAGES

    default_snap = ResumeSnapshot(
        sequence_id="URB7010-1",
        current_phase=Phase.INGEST_CONTRACT,
        completed_phases=(),
        drafted_section_ids=(),
        remaining_section_ids=(),
        pending_actions=(),
        open_revision_tickets=(),
        latest_ir_sha256=None,
        review_passed_for_current_ir=False,
        recommended_sheet_points=None,
        next_action_summary="Add brief.",
    )
    assert default_snap.ui_stage == "brief"
    assert default_snap.to_dict()["ui_stage"] == "brief"

    explicit_stage: UiStage = "editing"
    explicit_snap = ResumeSnapshot(
        sequence_id="URB7010-1",
        current_phase=Phase.VERIFY_AND_REVISE,
        completed_phases=(
            Phase.INGEST_CONTRACT,
            Phase.EVIDENCE_GRAPH,
            Phase.MICRO_SHEET_AND_DRAFTING,
        ),
        drafted_section_ids=("sec-1",),
        remaining_section_ids=(),
        pending_actions=(),
        open_revision_tickets=(),
        latest_ir_sha256=None,
        review_passed_for_current_ir=False,
        recommended_sheet_points=3,
        next_action_summary="Review draft.",
        ui_stage=explicit_stage,
    )
    assert explicit_snap.to_dict()["ui_stage"] == "editing"


def test_derive_ui_stage_all_seven_transitions() -> None:
    graph = ClaimGraph(
        thesis_or_purpose="Transit pricing cuts peak congestion.",
        nodes=(_make_claim("c1", "sec-1"),),
    )
    pending = PendingAction(
        tx_id="tx-plan",
        action="approve_plan",
        summary="Approve plan",
        diff_preview="+plan",
        base_ir_sha256="",
        payload=MappingProxyType({}),
        created_at="2026-01-01T00:00:00+00:00",
    )
    manuscript_with_prose = ManuscriptIR(
        sequence_id="URB7010-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Transit Pricing",
        sections=(_make_section("sec-1", "Introduction"),),
    )

    assert derive_ui_stage(_make_sequence_snapshot(), Phase.INGEST_CONTRACT) == "brief"
    assert derive_ui_stage(_make_sequence_snapshot(), Phase.EVIDENCE_GRAPH) == "research"
    assert (
        derive_ui_stage(_make_sequence_snapshot(claim_graph=graph), Phase.EVIDENCE_GRAPH) == "plan"
    )
    assert (
        derive_ui_stage(_make_sequence_snapshot(pending_actions=(pending,)), Phase.EVIDENCE_GRAPH)
        == "plan"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(claim_graph=graph, plan_approved=True),
            Phase.EVIDENCE_GRAPH,
        )
        == "notes"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(plan_approved=True, writing_sheet_status="pending"),
            Phase.MICRO_SHEET_AND_DRAFTING,
        )
        == "notes"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(
                plan_approved=True,
                writing_sheet_status=cast(Any, "offered"),
            ),
            Phase.MICRO_SHEET_AND_DRAFTING,
        )
        == "notes"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(plan_approved=True, writing_sheet_status="imported"),
            Phase.MICRO_SHEET_AND_DRAFTING,
        )
        == "drafting"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(plan_approved=True, writing_sheet_status="skipped"),
            Phase.MICRO_SHEET_AND_DRAFTING,
        )
        == "drafting"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(
                plan_approved=True,
                writing_sheet_status="pending",
                manuscript=manuscript_with_prose,
            ),
            Phase.MICRO_SHEET_AND_DRAFTING,
        )
        == "drafting"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(manuscript=manuscript_with_prose),
            Phase.VERIFY_AND_REVISE,
        )
        == "editing"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(manuscript=manuscript_with_prose),
            Phase.COMPILE,
        )
        == "editing"
    )
    assert derive_ui_stage(_make_sequence_snapshot(), Phase.COMPLETE) == "archived"
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(version_archived=True, version_archived_reason="compiled"),
            Phase.VERIFY_AND_REVISE,
        )
        == "archived"
    )
    assert (
        derive_ui_stage(
            _make_sequence_snapshot(version_archived=True, version_archived_reason="superseded"),
            Phase.INGEST_CONTRACT,
        )
        == "archived"
    )
    for phase in PHASE_ORDER:
        assert derive_ui_stage(_make_sequence_snapshot(), phase, module_archived=True) == "archived"


def test_resume_status_ui_stage_end_to_end_and_archived_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "URB7090-1"
    folder = sequence_dir("URB7090", 1)
    folder.mkdir(parents=True, exist_ok=True)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "doe-2024.txt").write_text(
        "Doe, J. (2024) Transit Pricing Study.\nDemand fell during peak hours.\n",
        encoding="utf-8",
    )

    store = SequenceStore(seq_id)
    store.initialize()
    assert resume_status(store).ui_stage == "brief"

    store.save_contract(_make_contract(target_words=200, required_headings=("Introduction",)))
    assert resume_status(store).ui_stage == "research"

    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Transit Pricing Study",
                    authors=("Doe, Jane",),
                    year="2024",
                    locator="sources/doe-2024.txt",
                    key_findings=("Peak fares cut weekday trips.",),
                    quotes=("Demand fell during peak hours.",),
                ),
            )
        )
    )
    assert resume_status(store).ui_stage == "research"

    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Transit pricing moderates peak demand.",
            nodes=(_make_claim("c1", "sec-1"),),
        )
    )
    assert resume_status(store).ui_stage == "plan"

    store.approve_plan(actor="student")
    assert resume_status(store).ui_stage == "notes"

    skip_micro_writing_sheet(store, actor="student")
    assert resume_status(store).ui_stage == "drafting"

    commit_section(
        store,
        "sec-1",
        "Introduction",
        'Peak fares cut weekday trips, and "Demand fell during peak hours." [@S1].',
        title="Transit Pricing",
    )
    assert resume_status(store).ui_stage == "editing"

    archive_res = archive_module_direct("URB7090")
    assert archive_res["ok"] is True
    archived_snap = resume_status(store)
    assert archived_snap.current_phase is Phase.VERIFY_AND_REVISE
    assert archived_snap.version_archived is False
    assert archived_snap.ui_stage == "archived"

    unarchive_res = unarchive_module_direct("URB7090")
    assert unarchive_res["ok"] is True
    assert resume_status(store).ui_stage == "editing"

    custom_store = SequenceStore("custom_non_sequence", db_path=tmp_path / "custom" / "sequence.db")
    custom_store.initialize()
    assert resume_status(custom_store).ui_stage == "brief"
