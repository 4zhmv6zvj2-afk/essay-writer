"""Comprehensive tests for the interactive Draft tab backend, model, and MCP tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from helpers import setup_workspace

from essay_ui import build_draft_view
from essay_writer.decisions.provenance_store import PROVENANCE_RUNS_FILENAME
from essay_writer.domain.ir import (
    AssignmentContract,
    CitationAnchor,
    ClaimGraph,
    ClaimNode,
    ClaimSupportNote,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    ReviewVerdict,
    RevisionTicket,
    RubricRow,
    SectionIR,
    SentenceUnit,
    WordBand,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.ui_draft import (
    MAX_FILTERED_SENTENCES,
    DraftActionError,
    edit_draft_sentence,
    load_draft_state,
)
from essay_writer.mcp.schemas import (
    ALL_WRITER_TOOL_SPECS,
    REVIEWER_TOOL_SPECS,
    WRITER_APP_TOOL_SPECS,
    WRITER_TOOL_SPECS,
)
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import (
    ArchivedSequenceError,
    ManuscriptHashMismatchError,
    SequenceStore,
)
from essay_writer.workspace.paths import ARCHIVED_NAME, essay_dir, sequence_dir


def _make_contract() -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban greening policy.",
        referencing_style="apa7",
        word_band=WordBand(min_words=800, target_words=1000, max_words=1200),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=("Introduction", "Analysis", "Conclusion"),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Uses peer-reviewed sources accurately.",
            ),
        ),
        gather_floor=2,
    )


def _make_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Canopy Cooling",
                authors=("Chen, Lin", "Patel, Priya"),
                year="2022",
                journal="Urban Studies",
                doi="10.1000/canopy.2022",
                locator="10.1000/canopy.2022",
                printed_pages=("44", "45"),
                quotes=("Tree canopy lowers afternoon air temperatures by two degrees.",),
                key_findings=("Urban canopies reduce peak heat.",),
                retracted=False,
            ),
            EvidenceRecord(
                source_id="S2",
                title="Transit Equity Review",
                authors=("Smith, Alice",),
                year="2023",
                journal="Transport Policy",
                doi="10.1000/transit.2023",
                locator="10.1000/transit.2023",
                printed_pages=("12",),
                quotes=("Fare rebates help low-income commuters.",),
                key_findings=("Rebates support equitable access.",),
                retracted=False,
            ),
        )
    )


def _seed_project(
    ws: Path,
    essay_id: str = "URB7010-1",
    *,
    num_extra_sentences: int = 0,
    archive_version: bool = False,
    archive_module: bool = False,
) -> tuple[SequenceStore, ManuscriptIR, Path]:
    del ws
    module, num_str = essay_id.split("-")
    seq_folder = sequence_dir(module, int(num_str))
    seq_folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(essay_id)
    store.initialize()
    contract = _make_contract()
    c_sha = store.save_contract(contract)
    evidence = _make_evidence()
    e_sha = store.save_evidence(evidence)
    cg = ClaimGraph(
        thesis_or_purpose="Evaluate urban greening and transit equity.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Tree canopies cool dense neighbourhoods.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="44", quote_or_fact="two degrees"),
                ),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-2",
                claim_text="Fare rebates support equitable transit.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S2", page="12", quote_or_fact="low-income"),
                ),
            ),
        ),
    )
    store.save_claim_graph(cg)
    store.approve_plan(actor="student")

    s1_units = [
        SentenceUnit(
            sentence_id="sec1-s1",
            text="Tree canopy cools dense streets [@S1, p. 44].",
            origin="assistant",
            locked_citations=(
                CitationAnchor(source_id="S1", page="44", raw_marker="[@S1, p. 44]"),
            ),
        ),
        SentenceUnit(
            sentence_id="sec1-s2",
            text="District planners therefore expand shade corridors.",
            origin="assistant",
            locked_citations=(),
        ),
    ]
    s2_units = [
        SentenceUnit(
            sentence_id="sec2-s1",
            text="Fare rebates ease costs for commuters [@S2, p. 12].",
            origin="assistant",
            locked_citations=(
                CitationAnchor(source_id="S2", page="12", raw_marker="[@S2, p. 12]"),
            ),
        ),
    ]
    for i in range(num_extra_sentences):
        s2_units.append(
            SentenceUnit(
                sentence_id=f"sec2-x{i}",
                text=f"Additional transit policy sentence number {i} mentions urban equity.",
                origin="assistant",
                locked_citations=(),
            )
        )

    ms = ManuscriptIR(
        sequence_id=essay_id,
        revision=1,
        contract_sha256=c_sha,
        evidence_sha256=e_sha,
        title="Urban Greening Policy",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Cooling Measures",
                heading_locked_by_outline=True,
                paragraphs=(tuple(s1_units),),
            ),
            SectionIR(
                section_id="sec-2",
                heading="Transit Equity",
                heading_locked_by_outline=True,
                paragraphs=(tuple(s2_units),),
            ),
        ),
    )
    saved = store.save_manuscript(ms, actor="assistant", summary="Initial draft")
    if archive_version:
        store.mark_version_archived(saved.ir_sha256, actor="system")
    if archive_module:
        (essay_dir(module) / ARCHIVED_NAME).write_text("archived\n", encoding="utf-8")
    return store, saved, seq_folder


def _write_decision_checks(seq_folder: Path, ir_sha256: str, items: list[dict[str, Any]]) -> None:
    payload = {
        "schema_version": 1,
        "runs": [],
        "verdicts": [],
        "draft_claim_checks": {
            "ir_sha256": ir_sha256,
            "items": items,
        },
    }
    (seq_folder / PROVENANCE_RUNS_FILENAME).write_text(json.dumps(payload), encoding="utf-8")


def test_draft_model_sanitizes_control_and_bidi_chars() -> None:
    payload = build_draft_view(
        active_essay_id="URB7010-1",
        essay_title="Hello\u202e World\x07",
        review_state="INVALID",
        filter_mode="INVALID",
        sections=[
            {
                "section_id": "sec-1",
                "index": 1,
                "heading": "Intro\x00",
                "heading_subtitle": "Intro",
                "word_count": 10,
                "note_count": 0,
                "drafted": True,
            }
        ],
    )
    assert payload.essay_title == "Hello World"
    assert payload.review_state == "unreviewed"
    assert payload.filter_mode == "section"
    assert payload.sections[0].heading == "Intro"
    assert payload.sections[0].heading_subtitle == ""


def test_on_demand_single_section_loading_excludes_unselected_prose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    _seed_project(ws)

    state = load_draft_state(essay_id="URB7010-1", section_id="sec-1")
    assert state.payload.selected_section_id == "sec-1"
    assert len(state.payload.sections) == 2
    assert len(state.payload.paragraphs) == 1

    serialized = json.dumps(state.payload_dict)
    assert "Tree canopy cools dense streets" in serialized
    assert "Fare rebates ease costs for commuters" not in serialized
    # Formatted APA 7 citation is rendered, raw marker removed from prose_text.
    first = state.payload.paragraphs[0].sentences[0]
    assert "[@S1" not in first.prose_text
    assert "Chen" in first.display_text
    assert "2022" in first.display_text
    assert first.citation_summary != ""


def test_cross_section_flagged_and_search_filtering_and_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws, num_extra_sentences=MAX_FILTERED_SENTENCES + 10)

    verdict = ReviewVerdict(
        ir_sha256=saved.ir_sha256,
        passed=False,
        rubric_rows=(),
        craft_findings=(),
        revision_tickets=(
            RevisionTicket(
                ticket_id="t1",
                section_id="sec-2",
                sentence_id="sec2-s1",
                reason="Clarify commuter group.",
                excerpt="Fare rebates",
                suggested_action="Specify lower-income households.",
                status="open",
            ),
        ),
    )
    store.save_review_verdict(verdict)

    flagged = load_draft_state(essay_id="URB7010-1", flagged_only=True)
    assert flagged.payload.filter_mode == "flagged"
    assert flagged.payload.total_note_count == 1
    assert flagged.payload.reviewer_note_count == 1
    assert len(flagged.payload.paragraphs) == 1
    assert flagged.payload.paragraphs[0].sentences[0].sentence_id == "sec2-s1"

    searched = load_draft_state(essay_id="URB7010-1", query="urban equity")
    assert searched.payload.filter_mode == "search"
    assert searched.payload.truncated is True
    total_returned = sum(len(p.sentences) for p in searched.payload.paragraphs)
    assert total_returned == MAX_FILTERED_SENTENCES


def test_exact_hash_gating_for_reviewer_and_decision_model_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, seq_folder = _seed_project(ws)

    stale_sha = "f" * 64
    # Record stale Reviewer verdict and stale Decision Model checks -> must NOT show.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=stale_sha,
            passed=False,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            claim_support_notes=(
                ClaimSupportNote(
                    section_id="sec-1",
                    sentence_id="sec1-s1",
                    source_id="S1",
                    essay_claim="Overstated claim.",
                    source_says="Two degrees only.",
                    severity="blocker",
                ),
            ),
        )
    )
    _write_decision_checks(
        seq_folder,
        stale_sha,
        [
            {
                "section_id": "sec-1",
                "sentence_id": "sec1-s1",
                "verdict": "overclaims",
                "lane": "text",
                "source_ids": ["S1"],
            }
        ],
    )
    stale_state = load_draft_state(essay_id="URB7010-1", section_id="sec-1")
    assert stale_state.payload.review_state == "unreviewed"
    assert stale_state.payload.total_note_count == 0
    assert stale_state.payload.paragraphs[0].sentences[0].notes == ()

    # Now record BOTH on the exact current ir_sha256 -> MUST show.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=saved.ir_sha256,
            passed=False,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            claim_support_notes=(
                ClaimSupportNote(
                    section_id="sec-1",
                    sentence_id="sec1-s1",
                    source_id="S1",
                    essay_claim="Canopy effect overstated.",
                    source_says="Afternoon drop of 2 C.",
                    suggested_fix="Note afternoon temperatures.",
                    severity="advisory",
                ),
            ),
        )
    )
    _write_decision_checks(
        seq_folder,
        saved.ir_sha256,
        [
            {
                "section_id": "sec-1",
                "sentence_id": "sec1-s1",
                "verdict": "contradicted",
                "lane": "text",
                "source_ids": ["S1"],
            },
            {
                "section_id": "sec-1",
                "sentence_id": "sec1-s2",
                "verdict": "supported",
                "lane": "text",
                "source_ids": ["S1"],
            },
        ],
    )
    current_state = load_draft_state(essay_id="URB7010-1", section_id="sec-1")
    assert current_state.payload.review_state == "flagged"
    assert current_state.payload.reviewer_note_count == 1
    assert current_state.payload.decision_note_count == 1
    assert current_state.payload.total_note_count == 2
    s1_notes = current_state.payload.paragraphs[0].sentences[0].notes
    assert {n.source_kind for n in s1_notes} == {"reviewer", "decision_model"}
    # Supported Decision Model items do NOT become notes.
    assert current_state.payload.paragraphs[0].sentences[1].notes == ()


def test_edit_preserves_citation_lock_and_auto_invalidates_review_and_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, seq_folder = _seed_project(ws)

    # Mark draft reviewed (clear) and approved for compile.
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=saved.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
        )
    )
    store.approve_draft_for_compile(ir_sha256=saved.ir_sha256, actor="student")
    _write_decision_checks(
        seq_folder,
        saved.ir_sha256,
        [
            {
                "section_id": "sec-1",
                "sentence_id": "sec1-s1",
                "verdict": "overclaims",
                "lane": "text",
                "source_ids": ["S1"],
            }
        ],
    )
    before = load_draft_state(essay_id="URB7010-1", section_id="sec-1")
    assert before.payload.draft_approved_for_compile is True
    assert before.payload.decision_note_count == 1

    # Clear notes test: check clear state when zero notes + passing verdict.
    _write_decision_checks(seq_folder, saved.ir_sha256, [])
    clear_state = load_draft_state(essay_id="URB7010-1", section_id="sec-1")
    assert clear_state.payload.review_state == "clear"

    # Edit sentence prose (without markers) -> preserves locked citation & invalidates approval/review.
    after = edit_draft_sentence(
        essay_id="URB7010-1",
        section_id="sec-1",
        sentence_id="sec1-s1",
        expected_ir_sha256=saved.ir_sha256,
        text="Urban tree canopy cools dense neighbourhood streets.",
    )
    assert after.payload.ir_sha256 != saved.ir_sha256
    assert after.payload.review_state == "unreviewed"
    assert after.payload.draft_approved_for_compile is False
    assert after.payload.decision_note_count == 0
    assert store.is_draft_approved_for_compile(after.payload.ir_sha256) is False

    latest = store.load_latest_manuscript()
    assert latest is not None
    updated_sent = latest.sections[0].paragraphs[0][0]
    assert updated_sent.origin == "student_repaired"
    assert updated_sent.text == "Urban tree canopy cools dense neighbourhood streets [@S1, p. 44]."
    assert extract_citation_anchors(updated_sent.text) == updated_sent.locked_citations
    assert latest.student_revision_log[-1].actor == "student"


@pytest.mark.parametrize(
    "bad_text",
    [
        "",
        "   ",
        "Injected marker [@S9].",
        "Bare marker @S2 in prose.",
        "Other marker @R1 in prose.",
        "Bad control\x07 char.",
        "Line\nbreak inside sentence.",
        "Bidi\u202e spoof.",
        "x" * 4001,
    ],
)
def test_edit_rejects_invalid_and_injected_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_text: str
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, _seq_folder = _seed_project(ws)

    with pytest.raises(DraftActionError) as exc_info:
        edit_draft_sentence(
            essay_id="URB7010-1",
            section_id="sec-1",
            sentence_id="sec1-s1",
            expected_ir_sha256=saved.ir_sha256,
            text=bad_text,
        )
    assert exc_info.value.code in {"invalid-input", "citation-marker-not-allowed"}


def test_optimistic_concurrency_and_archive_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws)

    # Stale hash at engine layer.
    with pytest.raises(DraftActionError) as exc_info:
        edit_draft_sentence(
            essay_id="URB7010-1",
            section_id="sec-1",
            sentence_id="sec1-s1",
            expected_ir_sha256="0" * 64,
            text="Trying stale edit.",
        )
    assert exc_info.value.code == "stale-draft"

    # Stale hash at store layer.
    with pytest.raises(ManuscriptHashMismatchError):
        store.save_manuscript_if_hash_matches(
            saved,
            expected_ir_sha256="1" * 64,
            actor="student",
        )

    # Version archived refuses both store and engine.
    store.mark_version_archived(saved.ir_sha256, actor="system")
    with pytest.raises(ArchivedSequenceError):
        store.save_manuscript_if_hash_matches(
            saved,
            expected_ir_sha256=saved.ir_sha256,
            actor="student",
        )
    with pytest.raises(DraftActionError) as exc_arch:
        edit_draft_sentence(
            essay_id="URB7010-1",
            section_id="sec-1",
            sentence_id="sec1-s1",
            expected_ir_sha256=saved.ir_sha256,
            text="Should not save.",
        )
    assert exc_arch.value.code == "version-archived-readonly"

    # Module archived refuses edit.
    _seed_project(ws, essay_id="URB7020-1", archive_module=True)
    m_state = load_draft_state(essay_id="URB7020-1")
    assert m_state.payload.read_only is True
    with pytest.raises(DraftActionError) as exc_mod:
        edit_draft_sentence(
            essay_id="URB7020-1",
            section_id="sec-1",
            sentence_id="sec1-s1",
            expected_ir_sha256=m_state.payload.ir_sha256,
            text="Should not save.",
        )
    assert exc_mod.value.code == "module-archived"


def test_mcp_draft_tools_visibility_and_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(WRITER_TOOL_SPECS) == 7
    assert len(REVIEWER_TOOL_SPECS) == 1
    assert len(WRITER_APP_TOOL_SPECS) == 4

    by_name = {t.name: t for t in ALL_WRITER_TOOL_SPECS}
    for name in ("essay_ui_draft_state", "essay_ui_draft_edit_sentence"):
        spec = by_name[name]
        assert spec.meta == {"ui": {"visibility": ["app"]}}
        assert spec.input_schema.get("additionalProperties") is False
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"unexpected": True}, spec.input_schema)

    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, _seq_folder = _seed_project(ws)

    res_load = dispatch_writer_tool(
        "essay_ui_draft_state",
        {"essay_id": "URB7010-1", "section_id": "sec-1"},
    )
    assert res_load.is_error is False
    assert isinstance(res_load.structured_content, dict)
    data = res_load.structured_content["data"]
    assert data["draft_version"] == saved.ir_sha256
    assert data["selected_section_id"] == "sec-1"

    # Edit via expected_version alias (used by bundled companion UI).
    res_edit = dispatch_writer_tool(
        "essay_ui_draft_edit_sentence",
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "sentence_id": "sec1-s1",
            "expected_version": saved.ir_sha256,
            "text": "City canopy cools urban avenues.",
        },
    )
    assert res_edit.is_error is False
    assert isinstance(res_edit.structured_content, dict)
    updated_data = res_edit.structured_content["data"]
    assert updated_data["draft_version"] != saved.ir_sha256
    assert updated_data["review_state"] == "unreviewed"
