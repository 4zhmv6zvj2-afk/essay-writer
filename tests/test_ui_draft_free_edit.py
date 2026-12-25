"""Tests for app-only citation-aware free-edit section save (`essay_ui_draft_save_section`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import jsonschema
import pytest
from helpers import setup_workspace
from mcp import types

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
    PendingAction,
    ReviewVerdict,
    RubricRow,
    SectionIR,
    SentenceUnit,
    StudentSeedNote,
    VisualBlock,
    WordBand,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.ui_draft import DraftActionError, load_draft_state
from essay_writer.engine.ui_draft_free_edit import (
    MAX_SECTION_MARKDOWN_CHARS,
    save_draft_section_free_edit,
)
from essay_writer.mcp.schemas import (
    ALL_WRITER_TOOL_NAMES,
    ALL_WRITER_TOOL_SPECS,
    REVIEWER_TOOL_NAMES,
    WRITER_APP_TOOL_NAMES,
    WRITER_APP_TOOL_SPECS,
    WRITER_TOOL_NAMES,
)
from essay_writer.mcp.server_vnext import (
    build_vnext_writer_server,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import ManuscriptHashMismatchError, SequenceStore
from essay_writer.workspace.paths import ARCHIVED_NAME, essay_dir, sequence_dir


def _make_contract() -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban greening and transit equity policy.",
        referencing_style="apa7",
        word_band=WordBand(min_words=800, target_words=1000, max_words=1200),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=("Cooling Measures", "Transit Equity"),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Uses peer-reviewed sources accurately.",
            ),
        ),
        gather_floor=2,
    )


def _make_evidence(
    *,
    s1_locator: str = "10.1000/canopy.2022",
    s1_sha: str = "",
    include_unnumbered: bool = False,
) -> EvidenceCatalog:
    records: list[EvidenceRecord] = [
        EvidenceRecord(
            source_id="S1",
            title="Urban Canopy Cooling",
            authors=("Chen, Lin", "Patel, Priya"),
            year="2022",
            journal="Urban Studies",
            doi="10.1000/canopy.2022",
            locator=s1_locator,
            file_sha256=s1_sha,
            printed_pages=("14", "44", "45"),
            quotes=("Tree canopy lowers afternoon air temperatures by two degrees.",),
            key_findings=("Urban canopies reduce peak heat across dense streets.",),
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
            printed_pages=("12", "13"),
            quotes=("Fare rebates help low-income commuters.",),
            key_findings=("Rebates support equitable access for commuters.",),
            retracted=False,
        ),
        EvidenceRecord(
            source_id="S3",
            title="Retracted Urban Cooling Study",
            authors=("Doe, Jordan",),
            year="2021",
            journal="Retracted Journal",
            doi="10.1000/retracted.2021",
            locator="10.1000/retracted.2021",
            printed_pages=("7",),
            quotes=("Retracted finding.",),
            key_findings=("Retracted finding.",),
            retracted=True,
        ),
    ]
    if include_unnumbered:
        records.append(
            EvidenceRecord(
                source_id="S4",
                title="Unnumbered Policy Brief",
                authors=("Lee, Sam",),
                year="2024",
                journal="Policy Notes",
                locator="10.1000/unnumbered.2024",
                printed_pages=(),
                quotes=("Unnumbered source quote.",),
                key_findings=("Unnumbered policy note.",),
                retracted=False,
            )
        )
    return EvidenceCatalog(records=tuple(records))


def _seed_project(
    ws: Path,
    essay_id: str = "URB7010-1",
    *,
    archive_version: bool = False,
    archive_module: bool = False,
    with_source_file: bool = False,
    include_unnumbered: bool = False,
    rejected_source_ids: tuple[str, ...] = (),
) -> tuple[SequenceStore, ManuscriptIR, Path]:
    del ws
    module, num_str = essay_id.split("-")
    seq_folder = sequence_dir(module, int(num_str))
    seq_folder.mkdir(parents=True, exist_ok=True)

    s1_locator = "10.1000/canopy.2022"
    if with_source_file:
        src_file = seq_folder / "canopy.txt"
        src_file.write_text(
            "--- Page 14 ---\n"
            "Tree canopy lowers afternoon air temperatures by two degrees across dense urban blocks.\n"
            "Building on Jones (2019), district shade planning reduces thermal exposure for pedestrians in summer.\n"
            "--- Page 44 ---\n"
            "Street trees provide measurable microclimate cooling during heatwaves.\n",
            encoding="utf-8",
        )
        s1_locator = "canopy.txt"

    store = SequenceStore(essay_id)
    store.initialize()
    contract = _make_contract()
    c_sha = store.save_contract(contract)
    evidence = _make_evidence(
        s1_locator=s1_locator,
        include_unnumbered=include_unnumbered,
    )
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
                    EvidenceSpanRef(source_id="S1", page="14", quote_or_fact="two degrees"),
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

    seed_note = StudentSeedNote(
        note_id="note-1",
        section_id="sec-1",
        kind="complete_sentence",
        raw_text="District planners therefore expand shade corridors.",
        citation_ids=(),
    )
    visual_table = VisualBlock(
        visual_id="table-1",
        kind="table",
        label="Table 1. Canopy Cooling Summary [@S1, p. 14]",
        label_citations=(CitationAnchor(source_id="S1", page="14", raw_marker="[@S1, p. 14]"),),
        headers=("Intervention", "Cooling"),
        rows=(("Tree canopy", "2 C"),),
        caption="Afternoon street-level temperature reduction.",
        source_note="Adapted from [@S1, p. 14].",
    )

    s1_units = (
        SentenceUnit(
            sentence_id="sec-1.p1.s1",
            text='"Tree canopy lowers afternoon air temperatures by two degrees." [@S1, p. 44]',
            origin="quote",
            locked_citations=(
                CitationAnchor(source_id="S1", page="44", raw_marker="[@S1, p. 44]"),
            ),
        ),
        SentenceUnit(
            sentence_id="sec-1.p1.s2",
            text="District planners therefore expand shade corridors.",
            origin="student_complete",
            locked_citations=(),
            source_note_id="note-1",
            source_note_text="District planners therefore expand shade corridors.",
        ),
        SentenceUnit(
            sentence_id="sec-1.p1.s3",
            text="Early fare pilots reduced commuter strain [@S2, p. 12].",
            origin="assistant",
            locked_citations=(
                CitationAnchor(source_id="S2", page="12", raw_marker="[@S2, p. 12]"),
            ),
        ),
    )
    s2_units = (
        SentenceUnit(
            sentence_id="sec-2.p1.s1",
            text="Fare rebates ease costs for commuters [@S2, p. 12].",
            origin="assistant",
            locked_citations=(
                CitationAnchor(source_id="S2", page="12", raw_marker="[@S2, p. 12]"),
            ),
        ),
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
                paragraphs=(s1_units,),
                visuals=(visual_table,),
            ),
            SectionIR(
                section_id="sec-2",
                heading="Transit Equity",
                heading_locked_by_outline=True,
                paragraphs=(s2_units,),
            ),
        ),
        rejected_source_ids=rejected_source_ids,
        seed_notes=(seed_note,),
    )
    saved = store.save_manuscript(ms, actor="assistant", summary="Initial draft")
    if archive_version:
        store.mark_version_archived(saved.ir_sha256, actor="system")
    if archive_module:
        (essay_dir(module) / ARCHIVED_NAME).write_text("archived\n", encoding="utf-8")
    return store, saved, seq_folder


def test_free_edit_valid_save_invariants_and_stale_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws)

    # Seal prior passing review verdict, draft approval, and pending tx on saved.ir_sha256.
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
    store.save_pending_tx(
        PendingAction(
            tx_id="tx-old-1",
            action="approve_draft",
            summary="Old approval preview",
            diff_preview="old diff",
            base_ir_sha256=saved.ir_sha256,
            payload={},
            created_at="2026-01-01T00:00:00Z",
        )
    )
    assert store.is_draft_approved_for_compile(saved.ir_sha256) is True
    assert store.load_pending_tx("tx-old-1") is not None

    edited_markdown = (
        "Urban canopy cooling lowers afternoon street temperatures across dense blocks [@S1, p. 14]. "
        "District planners therefore expand shade corridors.\n\n"
        "According to @S2, fare rebates also widen transit access for low-income commuters. "
        "Local councils now coordinate street planting schedules."
    )

    state = save_draft_section_free_edit(
        essay_id="URB7010-1",
        section_id="sec-1",
        expected_ir_sha256=saved.ir_sha256,
        markdown=edited_markdown,
    )

    assert state.active_essay_id == "URB7010-1"
    assert state.payload.selected_section_id == "sec-1"
    assert state.payload.ir_sha256 != saved.ir_sha256
    assert state.payload.review_state == "unreviewed"
    assert state.payload.draft_approved_for_compile is False
    assert state.payload_dict["gate_warnings"] == []
    assert store.is_draft_approved_for_compile(state.payload.ir_sha256) is False
    assert store.load_passing_verdict_for(state.payload.ir_sha256) is None
    assert store.load_pending_tx("tx-old-1") is None

    latest = store.load_latest_manuscript()
    assert latest is not None
    assert latest.ir_sha256 == state.payload.ir_sha256
    assert latest.revision == saved.revision + 1
    assert latest.student_revision_log[-1].actor == "student"
    assert latest.student_revision_log[-1].section_id == "sec-1"

    sec1 = latest.sections[0]
    # Preserves heading, locked flag, and visuals verbatim.
    assert sec1.heading == "Cooling Measures"
    assert sec1.heading_locked_by_outline is True
    assert sec1.visuals == saved.sections[0].visuals
    # Untouched sibling section stays verbatim.
    assert latest.sections[1] == saved.sections[1]

    assert len(sec1.paragraphs) == 2
    p1_s1, p1_s2 = sec1.paragraphs[0]
    p2_s1, p2_s2 = sec1.paragraphs[1]

    # Edited sentence (previously origin="quote") resets to "student_repaired" with new anchor.
    assert p1_s1.origin == "student_repaired"
    assert p1_s1.locked_citations == (
        CitationAnchor(source_id="S1", page="14", raw_marker="[@S1, p. 14]"),
    )
    assert extract_citation_anchors(p1_s1.text) == p1_s1.locked_citations

    # Unchanged sentence preserves source_note_id and source_note_text.
    assert p1_s2.text == "District planners therefore expand shade corridors."
    assert p1_s2.source_note_id == "note-1"
    assert p1_s2.source_note_text == "District planners therefore expand shade corridors."

    # Narrative @S2 parsed cleanly into locked_citations; removed citation sentence has empty anchors.
    assert p2_s1.origin == "student_repaired"
    assert p2_s1.locked_citations == (CitationAnchor(source_id="S2", page=None, raw_marker="@S2"),)
    assert p2_s2.origin == "student_repaired"
    assert p2_s2.locked_citations == ()

    # Returned DraftState renders updated formatted citations and proof metadata.
    assert len(state.payload.paragraphs) == 2
    rendered_first = state.payload.paragraphs[0].sentences[0]
    assert "Chen" in rendered_first.display_text
    assert "14" in rendered_first.display_text
    assert len(rendered_first.citations) == 1
    assert rendered_first.citations[0].source_id == "S1"
    assert rendered_first.citations[0].page == "14"


def test_free_edit_never_retains_quote_origin_on_student_edited_quoted_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws, with_source_file=True)

    # Even when a student edits a previously origin="quote" sentence into another quoted sentence,
    # its origin MUST become "student_repaired" (never "quote") so decorative_citations still runs.
    edited_md = (
        '"Tree canopy lowers afternoon air temperatures by two degrees." [@S1, p. 14]\n\n'
        "District planners therefore expand shade corridors."
    )
    state = save_draft_section_free_edit(
        essay_id="URB7010-1",
        section_id="sec-1",
        expected_ir_sha256=saved.ir_sha256,
        markdown=edited_md,
    )
    latest = store.load_latest_manuscript()
    assert latest is not None
    assert latest.ir_sha256 == state.payload.ir_sha256
    edited_unit = latest.sections[0].paragraphs[0][0]
    assert edited_unit.origin == "student_repaired"


def test_free_edit_surfaces_non_blocking_gate_warnings_in_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, _seq_folder = _seed_project(ws, with_source_file=True)

    # Sentence cites S1 with a figure (99%) not present in the opened source -> advisory warning,
    # still saves cleanly and surfaces warning in data["gate_warnings"].
    markdown = (
        "Urban canopy cooling cut temperatures by 99% across the whole metropolitan region [@S1, p. 14]. "
        "District planners therefore expand shade corridors."
    )
    res = dispatch_writer_tool(
        "essay_ui_draft_save_section",
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "expected_ir_sha256": saved.ir_sha256,
            "markdown": markdown,
        },
    )
    assert res.is_error is False
    assert isinstance(res.structured_content, dict)
    data = res.structured_content["data"]
    assert data["draft_version"] != saved.ir_sha256
    warnings = data["gate_warnings"]
    assert isinstance(warnings, list) and len(warnings) >= 1
    codes = {w["code"] for w in warnings}
    assert "citation-number-mismatch" in codes


def test_free_edit_refuses_archived_version_and_archived_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, _seq_folder = _seed_project(ws, archive_version=True)

    with pytest.raises(DraftActionError) as exc_ver:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Urban canopy cools streets [@S1, p. 14].",
        )
    assert exc_ver.value.code == "version-archived-readonly"
    assert exc_ver.value.next_step.strip()

    _store2, saved2, _seq_folder2 = _seed_project(ws, essay_id="URB7020-1", archive_module=True)
    with pytest.raises(DraftActionError) as exc_mod:
        save_draft_section_free_edit(
            essay_id="URB7020-1",
            section_id="sec-1",
            expected_ir_sha256=saved2.ir_sha256,
            markdown="Urban canopy cools streets [@S1, p. 14].",
        )
    assert exc_mod.value.code == "module-archived"


def test_free_edit_refuses_stale_hash_precheck_and_atomic_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws)

    # Pre-check stale hash -> draft-stale.
    with pytest.raises(DraftActionError) as exc_info:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256="0" * 64,
            markdown="Urban canopy cools streets [@S1, p. 14].",
        )
    assert exc_info.value.code == "draft-stale"
    assert exc_info.value.next_step.strip()

    # Atomic race condition: SequenceStore raises ManuscriptHashMismatchError -> draft-stale.
    def _raise_stale(*_args: Any, **_kwargs: Any) -> ManuscriptIR:
        raise ManuscriptHashMismatchError("concurrent update")

    monkeypatch.setattr(SequenceStore, "save_manuscript_if_hash_matches", _raise_stale)
    with pytest.raises(DraftActionError) as exc_race:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Urban canopy cools streets [@S1, p. 14].",
        )
    assert exc_race.value.code == "draft-stale"

    # Database remains unchanged.
    latest = store.load_latest_manuscript()
    assert latest is not None and latest.ir_sha256 == saved.ir_sha256


@pytest.mark.parametrize(
    ("bad_markdown", "expected_code"),
    [
        ("Urban canopy cools streets [@S99, p. 14].", "citation-unknown-source"),
        ("According to @S99, canopy cools streets.", "citation-unknown-source"),
        ("Retracted study claims extreme cooling [@S3, p. 7].", "citation-retracted-source"),
        ("Canopy lowers heat in dense cities (Fake, 2025).", "citation-raw-author-year"),
        (
            "Urban canopy cools dense streets [@S1, p. 14].\n\n## References\n\nSmith, A. (2023) Policy. London: Press.",
            "citation-references-from-model",
        ),
        (
            "Urban canopy cools dense streets [@S1, p. 14].\n\n## References",
            "citation-references-from-model",
        ),
        ("Urban canopy cools streets [@S1, p. 999].", "citation-unprinted-page"),
        ("Malformed zero source [@S0] in text.", "citation-broken-marker"),
        ("Malformed page locator [@S1, p. abc] in text.", "citation-broken-marker"),
        ("Fullwidth spoof ＠Ｓ９ in prose.", "citation-broken-marker"),
        ("Small-commercial-at spoof [\ufe6bS99] in prose.", "citation-broken-marker"),
        ("Math-bold-S spoof [@\U0001d41299] in prose.", "citation-broken-marker"),
        ("", "invalid-input"),
        ("   \n\t  ", "invalid-input"),
        ("x" * (MAX_SECTION_MARKDOWN_CHARS + 1), "invalid-input"),
        ("Control char \x07 in prose.", "invalid-input"),
        ("Bidi spoof \u202e in prose.", "invalid-input"),
        ("Zero width @\u200bS99 spoof.", "invalid-input"),
        ("## Embedded Heading\n\nUrban canopy cools streets [@S1, p. 14].", "invalid-input"),
        (
            "    ## Injected Heading\n\nUrban canopy cools streets [@S1, p. 14].",
            "invalid-input",
        ),
        (
            "##\u00a0Injected Heading\n\nUrban canopy cools streets [@S1, p. 14].",
            "invalid-input",
        ),
        (
            "Embedded Heading\n================\n\nUrban canopy cools streets [@S1, p. 14].",
            "invalid-input",
        ),
    ],
)
def test_free_edit_refuses_citation_and_input_violations_without_mutating_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_markdown: str,
    expected_code: str,
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws)

    with pytest.raises(DraftActionError) as exc_info:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown=bad_markdown,
        )
    assert exc_info.value.code == expected_code
    assert exc_info.value.next_step.strip()

    latest = store.load_latest_manuscript()
    assert latest is not None and latest.ir_sha256 == saved.ir_sha256


def test_free_edit_accepts_verified_citation_with_benign_cjk_punctuation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws)

    state = save_draft_section_free_edit(
        essay_id="URB7010-1",
        section_id="sec-1",
        expected_ir_sha256=saved.ir_sha256,
        markdown="中文說明 [@S1, p. 14]。",
    )
    assert state.payload.ir_sha256 != saved.ir_sha256
    latest = store.load_latest_manuscript()
    assert latest is not None
    unit = latest.sections[0].paragraphs[0][0]
    assert unit.locked_citations == (
        CitationAnchor(source_id="S1", page="14", raw_marker="[@S1, p. 14]"),
    )
    assert unit.origin == "student_repaired"


def test_free_edit_refuses_rejected_source_unverified_page_and_quote_plagiarism(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(
        ws,
        with_source_file=True,
        include_unnumbered=True,
        rejected_source_ids=("S2",),
    )

    # Rejected source.
    with pytest.raises(DraftActionError) as exc_rej:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Fare rebates widen access [@S2, p. 12].",
        )
    assert exc_rej.value.code == "citation-rejected-source"

    # Page citation on source with no extracted printed_pages.
    with pytest.raises(DraftActionError) as exc_unnum:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Policy brief highlights canopy targets [@S4, p. 3].",
        )
    assert exc_unnum.value.code == "citation-page-unverified"

    # Fabricated quotation not found in opened source text.
    with pytest.raises(DraftActionError) as exc_quote:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown='As noted, "solar rooftops entirely replace urban tree canopies in winter" [@S1, p. 14].',
        )
    assert exc_quote.value.code == "citation-quote-not-in-source"

    # Unquoted exact copy of a verbatim sentence from the opened source file.
    with pytest.raises(DraftActionError) as exc_exact:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown=(
                "Street trees provide measurable microclimate cooling during heatwaves. "
                "Local districts expand shade corridors [@S1, p. 44]."
            ),
        )
    assert exc_exact.value.code == "citation-unquoted-exact"

    # Unverified secondary 'cited in' attribution (primary author absent from opened text).
    with pytest.raises(DraftActionError) as exc_sec:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Early cooling pilots reduced heat stress [Invented, 2019, cited in @S1, p. 14].",
        )
    assert exc_sec.value.code == "citation-secondary-unverified"

    # DB stays completely untouched after all refusals.
    latest = store.load_latest_manuscript()
    assert latest is not None and latest.ir_sha256 == saved.ir_sha256

    # Verified secondary 'cited in' attribution (primary author present in opened text) succeeds.
    ok_state = save_draft_section_free_edit(
        essay_id="URB7010-1",
        section_id="sec-1",
        expected_ir_sha256=saved.ir_sha256,
        markdown="Shade corridors lower summer pedestrian exposure [Jones, 2019, cited in @S1, p. 14].",
    )
    assert ok_state.payload.ir_sha256 != saved.ir_sha256
    updated = store.load_latest_manuscript()
    assert updated is not None
    anchors = updated.sections[0].paragraphs[0][0].locked_citations
    assert len(anchors) == 1
    assert anchors[0].source_id == "S1"
    assert anchors[0].primary_author == "Jones"
    assert anchors[0].primary_year == "2019"
    assert anchors[0].page == "14"


def test_free_edit_refuses_symlinked_sequence_db_and_missing_evidence_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, seq_folder = _seed_project(ws)

    # Symlinked sequence.db must be refused at the writable-essay boundary.
    real_db = seq_folder / "sequence.db"
    outside_db = tmp_path / "outside.db"
    outside_db.write_bytes(real_db.read_bytes())
    real_db.unlink()
    real_db.symlink_to(outside_db)

    with pytest.raises(DraftActionError) as exc_sym:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-1",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Urban canopy cools streets [@S1, p. 14].",
        )
    assert exc_sym.value.code == "invalid-input"

    # Essay with no EvidenceCatalog must still refuse unknown @S1 citations.
    no_ev_id = "URB7030-1"
    no_ev_folder = sequence_dir("URB7030", 1)
    no_ev_folder.mkdir(parents=True, exist_ok=True)
    no_ev_store = SequenceStore(no_ev_id)
    no_ev_store.initialize()
    c_sha = no_ev_store.save_contract(_make_contract())
    ms_no_ev = ManuscriptIR(
        sequence_id=no_ev_id,
        revision=1,
        contract_sha256=c_sha,
        evidence_sha256="",
        title="No Evidence Yet",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Cooling Measures",
                heading_locked_by_outline=True,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="sec-1.p1.s1",
                            text="Initial unverified draft sentence.",
                            origin="assistant",
                        ),
                    ),
                ),
            ),
        ),
    )
    saved_no_ev = no_ev_store.save_manuscript(ms_no_ev, actor="assistant")
    with pytest.raises(DraftActionError) as exc_no_ev:
        save_draft_section_free_edit(
            essay_id=no_ev_id,
            section_id="sec-1",
            expected_ir_sha256=saved_no_ev.ir_sha256,
            markdown="Urban canopy cools streets [@S1].",
        )
    assert exc_no_ev.value.code == "citation-unknown-source"


def test_free_edit_refuses_invalid_section_id_and_invalid_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, _seq_folder = _seed_project(ws)

    for bad_sec in ("", "   ", "sec-1\x07", "s" * 129):
        with pytest.raises(DraftActionError) as exc_info:
            save_draft_section_free_edit(
                essay_id="URB7010-1",
                section_id=bad_sec,
                expected_ir_sha256=saved.ir_sha256,
                markdown="Urban canopy cools streets [@S1, p. 14].",
            )
        assert exc_info.value.code == "invalid-input"

    with pytest.raises(DraftActionError) as exc_missing:
        save_draft_section_free_edit(
            essay_id="URB7010-1",
            section_id="sec-does-not-exist",
            expected_ir_sha256=saved.ir_sha256,
            markdown="Urban canopy cools streets [@S1, p. 14].",
        )
    assert exc_missing.value.code == "not-found"

    for bad_hash in ("", "short", "z" * 64):
        with pytest.raises(DraftActionError) as exc_hash:
            save_draft_section_free_edit(
                essay_id="URB7010-1",
                section_id="sec-1",
                expected_ir_sha256=bad_hash,
                markdown="Urban canopy cools streets [@S1, p. 14].",
            )
        assert exc_hash.value.code == "invalid-input"


def test_free_edit_mcp_visibility_schema_dispatch_and_reviewer_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Model-visible tool counts stay strictly 7 writer + 1 reviewer.
    assert len(WRITER_TOOL_NAMES) == 7
    assert len(REVIEWER_TOOL_NAMES) == 1
    assert "essay_ui_draft_save_section" not in WRITER_TOOL_NAMES
    assert "essay_ui_draft_save_section" in WRITER_APP_TOOL_NAMES
    assert "essay_ui_draft_save_section" in ALL_WRITER_TOOL_NAMES

    by_name = {t.name: t for t in ALL_WRITER_TOOL_SPECS}
    spec = by_name["essay_ui_draft_save_section"]
    assert spec.meta == {"ui": {"visibility": ["app"]}}
    assert spec.input_schema.get("additionalProperties") is False
    assert set(spec.input_schema.get("required", ())) == {
        "essay_id",
        "section_id",
        "expected_ir_sha256",
        "markdown",
    }
    jsonschema.validate(
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "expected_ir_sha256": "a" * 64,
            "markdown": "Valid section prose.",
        },
        spec.input_schema,
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {
                "essay_id": "URB7010-1",
                "section_id": "sec-1",
                "expected_ir_sha256": "a" * 64,
                "markdown": "Valid section prose.",
                "extra": True,
            },
            spec.input_schema,
        )

    ws = setup_workspace(tmp_path, monkeypatch)
    _store, saved, _seq_folder = _seed_project(ws)

    # Writer dispatch succeeds end-to-end.
    res = dispatch_writer_tool(
        "essay_ui_draft_save_section",
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "expected_ir_sha256": saved.ir_sha256,
            "markdown": "Street canopy lowers afternoon heat [@S1, p. 14].",
        },
    )
    assert res.is_error is False
    assert isinstance(res.structured_content, dict)
    assert res.structured_content["ok"] is True
    assert res.structured_content["tool"] == "essay_ui_draft_save_section"
    data = res.structured_content["data"]
    assert data["draft_version"] != saved.ir_sha256
    assert data["selected_section_id"] == "sec-1"
    assert isinstance(data["gate_warnings"], list)

    # Reviewer seat strictly refuses essay_ui_draft_save_section.
    rev_res = dispatch_reviewer_tool(
        "essay_ui_draft_save_section",
        {
            "essay_id": "URB7010-1",
            "section_id": "sec-1",
            "expected_ir_sha256": data["draft_version"],
            "markdown": "Should never save on reviewer seat.",
        },
    )
    assert rev_res.is_error is True
    assert isinstance(rev_res.structured_content, dict)
    assert rev_res.structured_content["error_code"] == "writer-seat-only"

    # Wire-level db_path rejection on the MCP server.
    writer = build_vnext_writer_server()
    w_call = writer.get_request_handler("tools/call")
    assert w_call is not None

    async def _call_with_db_path() -> types.CallToolResult:
        return await w_call.handler(
            None,  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_ui_draft_save_section",
                arguments={
                    "essay_id": "URB7010-1",
                    "section_id": "sec-1",
                    "expected_ir_sha256": data["draft_version"],
                    "markdown": "Injected db_path attempt.",
                    "db_path": str(tmp_path / "evil.db"),
                },
            ),
        )

    db_res = anyio.run(_call_with_db_path)
    assert db_res.is_error is True
    assert isinstance(db_res.structured_content, dict)
    assert db_res.structured_content["error_code"] == "invalid-input"

    # Unvalidated essay_id is never echoed on input validation errors.
    bad_res = dispatch_writer_tool(
        "essay_ui_draft_save_section",
        {
            "essay_id": "../escape",
            "section_id": "sec-1",
            "expected_ir_sha256": data["draft_version"],
            "markdown": 123,
        },
    )
    assert bad_res.is_error is True
    assert isinstance(bad_res.structured_content, dict)
    assert bad_res.structured_content["error_code"] == "invalid-input"
    assert bad_res.structured_content["essay_id"] is None

    # Verify load_draft_state reflects the saved prose cleanly.
    reloaded = load_draft_state(essay_id="URB7010-1", section_id="sec-1")
    assert reloaded.payload.ir_sha256 == data["draft_version"]
    assert "Street canopy lowers afternoon heat" in json.dumps(reloaded.payload_dict)
    assert len(WRITER_APP_TOOL_SPECS) == 6


def test_alphanumeric_prefixed_at_s_tokens_never_parse_as_citation_anchors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.citations.writer_markers import parse_markers
    from essay_writer.domain.manuscript_codec import (
        collect_manuscript_cited_source_ids,
        strip_citation_markers,
    )
    from essay_writer.engine.ui_draft import _contains_forged_marker

    sample_email = "user@S2" + ".com"
    fake_tokens = (
        "a@S2",
        "e.g.@S2",
        "x_y@S2",
        "x_@S2",
        "50%@S2",
        "a+b@S2",
        "a+@S2",
        "foo-@S2",
        "(foo@S99)",
        sample_email,
    )
    for token in fake_tokens:
        prose = f"Reach out via {token} for dataset access."
        scan = parse_markers(prose)
        assert scan.spans == (), f"{token!r} parsed by writer_markers.parse_markers"
        assert scan.broken == (), f"{token!r} flagged broken by writer_markers.parse_markers"
        assert extract_citation_anchors(prose) == (), f"{token!r} parsed as citation anchor"
        assert strip_citation_markers(prose) == prose
        assert _contains_forged_marker(prose) is False

    # Valid whitespace, opening-paren, and CJK-spaced narrative anchors parse identically in both.
    for valid_prose, expected_sid in (
        ("Claim follows @S1 directly.", "S1"),
        ("(@S2) confirmed the effect.", "S2"),
        ("研究指出 @S1 支持此觀點。", "S1"),
        ("研究（@S1）支持此觀點。", "S1"),
    ):
        scan = parse_markers(valid_prose)
        assert list(scan.ids) == [expected_sid]
        anchors = extract_citation_anchors(valid_prose)
        assert [a.source_id for a in anchors] == [expected_sid]
        assert _contains_forged_marker(valid_prose) is True

    # Unspaced CJK-preceded narrative markers remain rejected by writer_markers (isalnum)
    # while manuscript_codec still extracts ASCII-boundary narrative anchors.
    cjk_unspaced = "研究指出@S1支持此觀點。"
    assert [a.source_id for a in extract_citation_anchors(cjk_unspaced)] == ["S1"]
    assert _contains_forged_marker(cjk_unspaced) is True

    # Manuscript-level cited source collector ignores email-like tokens.
    ws = setup_workspace(tmp_path, monkeypatch)
    store, saved, _seq_folder = _seed_project(ws)
    edited_ms = ManuscriptIR(
        sequence_id=saved.sequence_id,
        revision=saved.revision + 1,
        contract_sha256=saved.contract_sha256,
        evidence_sha256=saved.evidence_sha256,
        title=saved.title,
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="s-email",
                            text=f"Contact {sample_email} or a@S2 or (foo@S99) for details.",
                            origin="student_repaired",
                        ),
                        SentenceUnit(
                            sentence_id="s-valid",
                            text="Urban canopy cools streets (@S1).",
                            origin="assistant",
                        ),
                    ),
                ),
            ),
        ),
    )
    assert collect_manuscript_cited_source_ids(edited_ms) == ("S1",)
    # Keep legitimate email editable through free-edit while preserving real locked citation.
    state = save_draft_section_free_edit(
        essay_id="URB7010-1",
        section_id="sec-1",
        expected_ir_sha256=saved.ir_sha256,
        markdown=(
            f"Urban canopy cools streets [@S1, p. 14]. Contact {sample_email} for supplementary data."
        ),
    )
    latest = store.load_latest_manuscript()
    assert latest is not None
    sec1_only = ManuscriptIR(
        sequence_id=latest.sequence_id,
        revision=latest.revision,
        contract_sha256=latest.contract_sha256,
        evidence_sha256=latest.evidence_sha256,
        title=latest.title,
        sections=(latest.sections[0],),
    )
    assert collect_manuscript_cited_source_ids(sec1_only) == ("S1",)
    assert sample_email in " ".join(u.text for p in latest.sections[0].paragraphs for u in p)
    assert state.payload.ir_sha256 == latest.ir_sha256


def test_draft_marker_reattachment_guards_parity_with_codecs() -> None:
    """Boundary-aware marker reattachment and verification align with both marker parsers."""
    from essay_writer.citations.writer_markers import parse_markers
    from essay_writer.engine.ui_draft_markers import (
        reattach_locked_markers,
        verify_reattached_citations,
    )

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Policy Evaluation",
                authors=("Smith, Alice",),
                year="2020",
                journal="Urban Policy",
                locator="10.1000/smith.2020",
                printed_pages=("12",),
                quotes=("Policy effect holds.",),
                key_findings=("Effect holds.",),
                retracted=False,
            ),
        )
    )
    target = SentenceUnit(
        sentence_id="s1",
        text="@S1 argued the policy holds.",
        origin="assistant",
        locked_citations=(CitationAnchor(source_id="S1", page=None, raw_marker="@S1"),),
    )

    for unsafe in (
        "Smith (2020)2 argued the policy holds.",
        "[Smith (2020), p. 99] argued the policy holds.",
        "[Fake, 1990, cited in Smith (2020), p. 99] argued the policy holds.",
        "xSmith (2020) argued the policy holds.",
        "a.Smith (2020) argued the policy holds.",
    ):
        rebuilt = reattach_locked_markers(
            unsafe, target, referencing_style="apa7", evidence=evidence
        )
        assert "[@S1]" in rebuilt
        assert "@S12" not in rebuilt
        assert parse_markers(rebuilt).broken == ()
        assert verify_reattached_citations(rebuilt, target) is None
        anchors = extract_citation_anchors(rebuilt)
        assert [(a.source_id, a.page, a.primary_author, a.primary_year) for a in anchors] == [
            ("S1", None, None, None)
        ]

    unclosed = reattach_locked_markers(
        "text [foo.", target, referencing_style="apa7", evidence=evidence
    )
    assert verify_reattached_citations(unclosed, target) is not None

    sic_rebuilt = reattach_locked_markers(
        "Result [sic] holds.", target, referencing_style="apa7", evidence=evidence
    )
    assert sic_rebuilt == "Result [sic] holds [@S1]."
    assert verify_reattached_citations(sic_rebuilt, target) is None

    ok_rebuilt = reattach_locked_markers(
        "Smith (2020) argued the policy holds.",
        target,
        referencing_style="apa7",
        evidence=evidence,
    )
    assert ok_rebuilt == "@S1 argued the policy holds."
    assert verify_reattached_citations(ok_rebuilt, target) is None
