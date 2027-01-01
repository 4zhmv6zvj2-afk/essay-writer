"""Tests for the in-app Writing Sheet view model, engine, and MCP adapter."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import anyio
import jsonschema
import pytest
from helpers import setup_workspace
from mcp import types
from mcp.shared.exceptions import MCPError

from essay_ui import (
    WRITING_SHEET_VIEW_SCHEMA_VERSION,
    WritingSheetPoint,
    WritingSheetSourceRef,
    build_writing_sheet_view,
)
from essay_writer.domain.ai_declaration import build_ai_use_declaration
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    RubricRow,
    StudentSeedNote,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.fsm import next_section_slice
from essay_writer.engine.ui_sources import load_sources_view_state
from essay_writer.engine.ui_writing_sheet import (
    MAX_UI_NOTE_CHARS,
    MAX_UI_TOTAL_NOTE_CHARS,
    MAX_UI_WRITING_SHEET_POINTS,
    load_writing_sheet_state,
)
from essay_writer.mcp.schemas import ALL_WRITER_TOOL_SPECS
from essay_writer.mcp.server_vnext import (
    build_vnext_reviewer_server,
    dispatch_writer_tool,
)
from essay_writer.mcp.transactions import resolve_staged_tx
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    sanitize_imported_sequence_db,
)
from essay_writer.workspace.paths import ARCHIVED_NAME, essay_dir, sequence_dir
from essay_writer.workspace.ui_language import save_ui_language


def _make_contract(
    *,
    target_words: int = 2000,
    required_headings: tuple[str, ...] = ("Introduction", "Policy Impacts", "Equity", "Conclusion"),
    question: str = "Evaluate urban transit pricing policy.",
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question=question,
        referencing_style="apa7",
        word_band=WordBand(
            min_words=max(100, target_words - 200),
            target_words=target_words,
            max_words=target_words + 200,
        ),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=required_headings,
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Critically synthesises peer-reviewed sources.",
            ),
        ),
        gather_floor=2,
    )


def _seed_project(
    essay_id: str = "URB7010-1",
    *,
    target_words: int = 2000,
    approve_plan: bool = True,
    sections: tuple[tuple[str, str, int], ...] = (
        ("intro", "Introduction to congestion pricing", 1),
        ("impacts", "Peak pricing lowers rush-hour congestion by 12 percent", 2),
        ("equity", "Equity rebates shield lower-income commuters from fees", 2),
        ("conclusion", "Conclusion summarizing policy tradeoffs", 1),
    ),
    seed_notes: tuple[StudentSeedNote, ...] = (),
    with_draft_section: bool = False,
    archive_version: bool = False,
    archive_module: bool = False,
) -> tuple[SequenceStore, Path]:
    module, num_str = essay_id.split("-")
    seq_folder = sequence_dir(module, int(num_str))
    seq_folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(essay_id)
    store.initialize()

    headings = tuple(sid.replace("_", " ").title() for sid, _desc, _cnt in sections)
    contract = _make_contract(target_words=target_words, required_headings=headings)
    contract_sha = store.save_contract(contract)

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Peak Pricing and Urban Mobility",
                authors=("Smith, Alice",),
                year="2023",
                locator="sources/smith2023.pdf",
                quotes=("Transit pricing reduced peak congestion by twelve percent.",),
                key_findings=("Peak congestion fell after congestion pricing.",),
                printed_pages=("14",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Commuter Equity Under Road Pricing",
                authors=("Jones, Bob", "Lee, Carol"),
                year="2022",
                locator="sources/jones2022.pdf",
                quotes=("Equity rebates offset commuter costs in lower-income wards.",),
                key_findings=("Targeted rebates protect low-income riders.",),
                printed_pages=("22",),
            ),
        ),
    )
    store.save_evidence(evidence)

    nodes: list[ClaimNode] = []
    cid = 1
    for sid, desc, count in sections:
        for idx in range(count):
            src_id = "S1" if idx % 2 == 0 else "S2"
            nodes.append(
                ClaimNode(
                    claim_id=f"C{cid}",
                    section_id=sid,
                    claim_text=f"{desc} (point {idx + 1}).",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id=src_id,
                            page="14" if src_id == "S1" else "22",
                            quote_or_fact=(
                                "Transit pricing reduced peak congestion by twelve percent."
                                if src_id == "S1"
                                else "Equity rebates offset commuter costs in lower-income wards."
                            ),
                        ),
                    ),
                )
            )
            cid += 1

    cg = ClaimGraph(
        thesis_or_purpose="Targeted transit pricing works best when paired with equity rebates.",
        nodes=tuple(nodes),
    )
    store.save_claim_graph(cg)

    if approve_plan:
        store.approve_plan(actor="student")

    if seed_notes or with_draft_section:
        draft_sections = ()
        if with_draft_section:
            first_sid = sections[0][0]
            draft_sections = (
                parse_section_markdown(
                    first_sid,
                    headings[0],
                    "Transit pricing reduces peak congestion [@S1, p. 14].",
                ),
            )
        ms = ManuscriptIR(
            sequence_id=essay_id,
            revision=1,
            contract_sha256=contract_sha,
            evidence_sha256=evidence.catalog_sha256,
            title=contract.question,
            sections=draft_sections,
            seed_notes=seed_notes,
        )
        store.save_manuscript(ms, actor="assistant")

    if archive_version:
        latest = store.load_latest_manuscript()
        sha = latest.ir_sha256 if latest is not None else "c" * 64
        store.mark_version_archived(sha)
    if archive_module:
        (essay_dir(module) / ARCHIVED_NAME).write_text("archived\n", encoding="utf-8")

    return store, seq_folder


# ---------------------------------------------------------------------------
# 1. Pure view model tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("target_words", "expected"),
    [
        (800, 2),
        (1500, 2),
        (1501, 3),
        (3500, 3),
        (3501, 4),
        (5500, 4),
        (5501, 5),
        (7500, 5),
        (7501, 6),
        (10000, 6),
    ],
)
def test_build_writing_sheet_view_point_scaling(target_words: int, expected: int) -> None:
    payload = build_writing_sheet_view(
        active_essay_id="URB7010-1",
        plan_approved=True,
        target_words=target_words,
    )
    assert payload.schema_version == WRITING_SHEET_VIEW_SCHEMA_VERSION
    assert payload.recommended_points == expected


def test_build_writing_sheet_view_sanitizes_and_counts_en_and_cjk() -> None:
    payload = build_writing_sheet_view(
        ui_language="yue",
        active_essay_id="URB7010-1",
        essay_title="Title\u202e\x00 test",
        plan_approved=True,
        read_only=False,
        target_words=2000,
        points=(
            WritingSheetPoint(
                section_id="sec_1",
                heading="Policy\x07 Impacts",
                target_words=500,
                goal="Goal\u200f " + ("x" * 400),
                sources=(
                    WritingSheetSourceRef(
                        source_id="S1",
                        short_citation="Smith (2023)",
                        title="Peak\x00 Pricing",
                        page="14",
                        excerpt="Quote " + ("y" * 600),
                    ),
                ),
                note_text="My point\x00\u202e line 1\n第二行筆記",
                word_count=0,
            ),
        ),
    )
    assert payload.ui_language == "zh-HK"
    assert payload.can_edit is True
    assert "\x00" not in payload.essay_title
    assert "\u202e" not in payload.essay_title
    pt = payload.points[0]
    assert "\x07" not in pt.heading
    assert "\u200f" not in pt.goal
    assert pt.goal == "Goal " + ("x" * 400)
    assert not pt.goal.endswith("…")
    assert len(pt.sources[0].excerpt) <= 500
    assert "\x00" not in pt.note_text
    assert "\u202e" not in pt.note_text
    assert "\n" in pt.note_text
    # "My", "point", "line", "1" (4) + "第二行筆記" (5 CJK chars) = 9
    assert pt.word_count == 9
    assert payload.total_note_words == 9

    oversized = build_writing_sheet_view(
        active_essay_id="URB7010-1",
        plan_approved=True,
        points=(
            WritingSheetPoint(
                section_id="sec_overflow",
                heading="Q " + ("h" * 800),
                target_words=500,
                goal="Instruction " + ("g" * 4_500),
                sources=(),
                note_text="",
                word_count=0,
            ),
        ),
    )
    assert len(oversized.points[0].heading) <= 600
    assert len(oversized.points[0].goal) <= 4_000


def test_writing_sheet_preserves_full_multi_claim_goal_and_long_question_heading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store = SequenceStore("URB7010-1")
    store.initialize()

    long_heading = (
        "Question 1: Critically evaluate how urban tree canopy expansion and peak-hour "
        "congestion pricing interact to reduce afternoon street-level heat exposure and "
        "commuter emissions across lower-income metropolitan wards?"
    )
    assert len(long_heading) > 180

    claim_one = (
        "Explain how dense street-tree canopy lowers peak afternoon surface temperatures "
        "along commercial arterial corridors compared with unshaded asphalt streets."
    )
    claim_two = (
        "Assess why nocturnal heat retention in impervious road surfaces limits vegetation-only "
        "cooling programmes and motivates complementary cool-pavement and transit measures."
    )
    claim_three = (
        "Evaluate how targeted commuter fare rebates and maintenance budgets determine whether "
        "lower-income households capture equitable benefits from combined climate policies."
    )
    assert len(f"{claim_one} {claim_two} {claim_three}") > 450

    claim_zh_one = "分析高密度街道樹冠如何降低商業主幹道於下午高峰時段的路面溫度，並與缺乏遮蔭的柏油路面作出比較，說明微氣候降溫機制的實際幅度。"
    claim_zh_two = "評估不透水瀝青路面於夜間釋放蓄熱的現象為何限制單純植樹方案的成效，並探討結合冷路面與公共交通政策以補救夜間熱島效應的必要性。"
    claim_zh_three = "討論針對低收入通勤者的車費回贈安排與長期養護預算，如何決定綜合氣候政策能否在基層社區實現公平的降溫與減排效益。"
    assert len(f"{claim_zh_one} {claim_zh_two} {claim_zh_three}") > 150

    contract = _make_contract(
        target_words=2000,
        required_headings=(long_heading, "Conclusion"),
        question=long_heading,
    )
    store.save_contract(contract)
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Cooling and Transit Equity",
                    authors=("Smith, Alice",),
                    year="2024",
                    locator="sources/smith2024.pdf",
                    quotes=("Shaded corridors reduced peak heat across dense wards.",),
                    printed_pages=("14",),
                ),
            )
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Integrated canopy and pricing policies outperform isolated measures.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec_1",
                    claim_text=claim_one,
                    claim_text_localized=claim_zh_one,
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="14",
                            quote_or_fact="Shaded corridors reduced peak heat across dense wards.",
                        ),
                    ),
                ),
                ClaimNode(
                    claim_id="C2",
                    section_id="sec_1",
                    claim_text=claim_two,
                    claim_text_localized=claim_zh_two,
                    rhetorical_move="counter_evidence",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="14",
                            quote_or_fact="Shaded corridors reduced peak heat across dense wards.",
                        ),
                    ),
                ),
                ClaimNode(
                    claim_id="C3",
                    section_id="sec_1",
                    claim_text=claim_three,
                    claim_text_localized=claim_zh_three,
                    rhetorical_move="synthesis",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="14",
                            quote_or_fact="Shaded corridors reduced peak heat across dense wards.",
                        ),
                    ),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")

    loaded_en = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert loaded_en.is_error is False
    assert loaded_en.structured_content is not None
    pt_en = loaded_en.structured_content["data"]["points"][0]
    assert pt_en["heading"] == long_heading
    assert not pt_en["heading"].endswith("…")
    assert pt_en["goal"] == f"{claim_one} {claim_two} {claim_three}"
    assert not pt_en["goal"].endswith("…")

    save_ui_language("zh-HK")
    loaded_hk = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert loaded_hk.is_error is False
    assert loaded_hk.structured_content is not None
    pt_hk = loaded_hk.structured_content["data"]["points"][0]
    assert pt_hk["goal"] == f"{claim_zh_one} {claim_zh_two} {claim_zh_three}"
    assert not pt_hk["goal"].endswith("…")


def test_build_writing_sheet_view_language_and_empty_states() -> None:
    assert build_writing_sheet_view(ui_language="zh-CN").ui_language == "zh-CN"
    assert build_writing_sheet_view(ui_language="zh-HK").ui_language == "zh-HK"
    assert build_writing_sheet_view(ui_language="fr").ui_language == "en"
    assert build_writing_sheet_view(ui_language="en" * 200).ui_language == "en"

    before_plan = build_writing_sheet_view(active_essay_id="URB7010-1", plan_approved=False)
    assert before_plan.can_edit is False
    assert before_plan.points == ()
    assert before_plan.empty_reason == (
        "Approve your essay plan first to unlock your guided writing sheet."
    )


# ---------------------------------------------------------------------------
# 2. Engine + MCP load / autosave / save / skip tests
# ---------------------------------------------------------------------------


def test_load_is_strictly_readonly_and_handles_before_plan_and_extra_notes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    _store, seq_folder = _seed_project("URB7010-1", approve_plan=False)
    db_file = seq_folder / SEQUENCE_DB_NAME
    before_bytes = db_file.read_bytes()

    before = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert before.is_error is False
    assert before.structured_content is not None
    data = before.structured_content["data"]
    assert data["plan_approved"] is False
    assert data["points"] == []
    assert "Approve your essay plan" in data["empty_reason"]
    assert db_file.read_bytes() == before_bytes

    # Seed approved project with 4 sections (recommended = 3 for 2000 words),
    # plus a saved note on the lowest-ranked section ("conclusion") so it stays visible.
    _seed_project(
        "URB7010-2",
        target_words=2000,
        approve_plan=True,
        seed_notes=(
            StudentSeedNote(
                note_id="conclusion.note-1",
                section_id="conclusion",
                kind="rough_sentence",
                raw_text="Keep conclusion grounded in equity rebates [@S2, p. 22].",
                citation_ids=("S2",),
            ),
        ),
    )
    db_file_2 = sequence_dir("URB7010", 2) / SEQUENCE_DB_NAME
    sha_before = hashlib.sha256(db_file_2.read_bytes()).hexdigest()

    loaded = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-2"}
    )
    assert loaded.is_error is False
    assert loaded.structured_content is not None
    ldata = loaded.structured_content["data"]
    assert ldata["plan_approved"] is True
    assert ldata["recommended_points"] == 3
    section_ids = [pt["section_id"] for pt in ldata["points"]]
    assert "conclusion" in section_ids
    assert "impacts" in section_ids and "equity" in section_ids
    concl = next(pt for pt in ldata["points"] if pt["section_id"] == "conclusion")
    assert "equity rebates" in concl["note_text"]
    assert concl["sources"][0]["short_citation"] == "Smith (2023)"
    assert concl["sources"][0]["excerpt"]
    assert hashlib.sha256(db_file_2.read_bytes()).hexdigest() == sha_before


def _ai_decl_for(store: SequenceStore, manuscript: ManuscriptIR | None) -> dict[str, Any]:
    return build_ai_use_declaration(
        essay_id=store.essay_id,
        question="Evaluate urban transit pricing policy.",
        genre="essay",
        body_words=0,
        verified_source_count=2,
        cited_source_count=0,
        student_seed_count=len(manuscript.seed_notes) if manuscript is not None else 0,
        provenance_events=store.list_provenance_tail(50),
        review_passed=False,
        student_approved=False,
    )


def test_autosave_coalesces_replaces_clears_and_preserves_ai_declaration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7010-1", target_words=2000, approve_plan=True)

    # First autosave creates revision 1 with genuine StudentSeedNote without mutating profile.
    res1 = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [
                {
                    "section_id": "impacts",
                    "text": "Peak fees clearly reduced traffic [@S1, p. 14].",
                },
                {"section_id": "equity", "text": ""},
            ],
        },
    )
    assert res1.is_error is False
    revs_after_1 = store.list_manuscript_revisions()
    prov_after_1 = [
        e for e in store.list_provenance_tail(50) if e["event_type"] == "writing_sheet_imported"
    ]
    assert len(revs_after_1) == 1
    assert len(prov_after_1) == 1
    assert store.get_writing_sheet_status() == "imported"
    assert store.load_profile() is None

    # Idempotent no-op autosave with unchanged notes creates zero extra rows.
    res_same = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [
                {
                    "section_id": "impacts",
                    "text": "Peak fees clearly reduced traffic [@S1, p. 14].",
                },
                {"section_id": "equity", "text": ""},
            ],
        },
    )
    assert res_same.is_error is False
    assert len(store.list_manuscript_revisions()) == 1
    assert (
        len(
            [
                e
                for e in store.list_provenance_tail(50)
                if e["event_type"] == "writing_sheet_imported"
            ]
        )
        == 1
    )

    # Second autosave with updated text coalesces in place (still 1 revision & 1 provenance row).
    res2 = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [
                {
                    "section_id": "impacts",
                    "text": "Peak fees cut congestion by twelve percent [@S1, p. 14].",
                },
                {
                    "section_id": "equity",
                    "text": "Rebates keep fares fair for low-income riders [@S2, p. 22].",
                },
            ],
        },
    )
    assert res2.is_error is False
    assert len(store.list_manuscript_revisions()) == 1
    assert (
        len(
            [
                e
                for e in store.list_provenance_tail(50)
                if e["event_type"] == "writing_sheet_imported"
            ]
        )
        == 1
    )
    latest = store.load_latest_manuscript()
    assert latest is not None
    assert len(latest.seed_notes) == 2
    decl = _ai_decl_for(store, latest)
    assert decl["student_voice_notes_used"] == 2

    # Replacing a card with empty text removes that card's note while keeping the other.
    res3 = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [
                {"section_id": "impacts", "text": "Peak fees cut congestion [@S1, p. 14]."},
                {"section_id": "equity", "text": ""},
            ],
        },
    )
    assert res3.is_error is False
    latest3 = store.load_latest_manuscript()
    assert latest3 is not None
    assert [n.section_id for n in latest3.seed_notes] == ["impacts"]

    # Clearing all cards via autosave resets status to 'pending' and leaves 0 notes.
    res_clear = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [
                {"section_id": "impacts", "text": ""},
                {"section_id": "equity", "text": ""},
            ],
        },
    )
    assert res_clear.is_error is False
    assert store.get_writing_sheet_status() == "pending"
    latest_cleared = store.load_latest_manuscript()
    assert latest_cleared is not None
    assert latest_cleared.seed_notes == ()
    assert _ai_decl_for(store, latest_cleared)["student_voice_notes_used"] == 0


def test_save_preserves_revision_history_when_draft_already_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project(
        "URB7010-1",
        approve_plan=True,
        with_draft_section=True,
    )
    before_revs = len(store.list_manuscript_revisions())

    res = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": "Keep focus on rush-hour data [@S1]."}],
        },
    )
    assert res.is_error is False
    assert len(store.list_manuscript_revisions()) == before_revs + 1


def test_skip_never_fabricates_notes_and_unlocks_next_section_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7010-1", approve_plan=True)

    res = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {"action": "skip", "essay_id": "URB7010-1", "reason": "Ready to draft"},
    )
    assert res.is_error is False
    assert res.structured_content is not None
    assert res.structured_content["data"]["writing_sheet_status"] == "skipped"
    assert store.get_writing_sheet_status() == "skipped"
    assert any(e["event_type"] == "writing_sheet_skipped" for e in store.list_provenance_tail(20))
    latest = store.load_latest_manuscript()
    assert latest is None or latest.seed_notes == ()
    assert _ai_decl_for(store, latest)["student_voice_notes_used"] == 0

    sec_slice = next_section_slice(store)
    assert sec_slice.section_id == "intro"


def test_skip_stages_confirmation_for_elicitation_clients(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7010-1", approve_plan=True)

    staged = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {"action": "skip", "essay_id": "URB7010-1", "reason": "Draft from outline"},
        client_capabilities={"elicitation": {"form": {}}},
    )
    assert staged.is_error is False
    assert staged.structured_content is not None
    sdata = staged.structured_content["data"]
    assert sdata["staged"] is True
    assert isinstance(sdata["tx_id"], str) and sdata["tx_id"]
    assert store.get_writing_sheet_status() == "pending"

    confirmed = resolve_staged_tx(
        tool="essay_ui_writing_sheet",
        action="skip",
        essay_id="URB7010-1",
        tx_id=sdata["tx_id"],
        decision="confirm",
        elicitation_resolved=True,
    )
    assert confirmed.is_error is False
    assert store.get_writing_sheet_status() == "skipped"


def test_explicit_save_protected_from_autosave_overwrite_and_profile_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7010-1", target_words=2000, approve_plan=True)

    # Provisional autosave + clear leaves stylometric_profiles untouched.
    a1 = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": "Draft thought [@S1]."}],
        },
    )
    assert a1.is_error is False
    assert store.load_profile() is None
    aclear = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": ""}],
        },
    )
    assert aclear.is_error is False
    assert store.load_profile() is None
    assert store.get_writing_sheet_status() == "pending"

    # Explicit save inserts a committed revision, provenance event, and live voice profile.
    explicit = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [
                {
                    "section_id": "impacts",
                    "text": "Peak congestion charges demonstrably lowered rush-hour traffic volumes [@S1, p. 14].",
                }
            ],
        },
    )
    assert explicit.is_error is False
    assert store.load_profile() is not None
    explicit_revs = store.list_manuscript_revisions()
    explicit_rev_num = explicit_revs[-1][0]
    explicit_rev_sha = explicit_revs[-1][1]
    explicit_prov = [
        e for e in store.list_provenance_tail(50) if e["event_type"] == "writing_sheet_imported"
    ]
    explicit_prov_count = len(explicit_prov)

    # Subsequent autosave with changed notes must INSERT a new revision & provenance event.
    after_edit = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": "Updated peak traffic note [@S1, p. 14]."}],
        },
    )
    assert after_edit.is_error is False
    revs_after_edit = store.list_manuscript_revisions()
    assert len(revs_after_edit) == len(explicit_revs) + 1
    assert revs_after_edit[-2][0] == explicit_rev_num
    assert revs_after_edit[-2][1] == explicit_rev_sha
    prov_after_edit = [
        e for e in store.list_provenance_tail(50) if e["event_type"] == "writing_sheet_imported"
    ]
    assert len(prov_after_edit) == explicit_prov_count + 1

    # Explicit save followed immediately by autosave clear must INSERT rather than overwrite.
    explicit2 = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": "Committed note two [@S1, p. 14]."}],
        },
    )
    assert explicit2.is_error is False
    revs_before_clear = store.list_manuscript_revisions()
    prov_before_clear = store.list_provenance_tail(50)

    cleared = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": ""}],
        },
    )
    assert cleared.is_error is False
    revs_after_clear = store.list_manuscript_revisions()
    assert len(revs_after_clear) == len(revs_before_clear) + 1
    assert revs_after_clear[-2] == revs_before_clear[-1]
    assert len(store.list_provenance_tail(50)) == len(prov_before_clear) + 1
    assert store.get_writing_sheet_status() == "pending"


def test_general_seed_note_not_merged_into_card_one_or_duplicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project(
        "URB7010-1",
        target_words=2000,
        approve_plan=True,
        seed_notes=(
            StudentSeedNote(
                note_id="general.note-1",
                section_id="general",
                kind="rough_sentence",
                raw_text="Overall thesis connects pricing to fairness.",
                citation_ids=(),
            ),
        ),
    )

    loaded = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert loaded.is_error is False
    assert loaded.structured_content is not None
    points = loaded.structured_content["data"]["points"]
    assert all(
        "Overall thesis connects pricing to fairness." not in pt["note_text"] for pt in points
    )

    first_sid = points[0]["section_id"]
    saved = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": first_sid, "text": "Specific point for card one [@S1]."}],
        },
    )
    assert saved.is_error is False
    latest = store.load_latest_manuscript()
    assert latest is not None
    general_notes = [n for n in latest.seed_notes if n.section_id == "general"]
    assert len(general_notes) == 1
    sec_notes = [n for n in latest.seed_notes if n.section_id == first_sid]
    assert len(sec_notes) == 1


def test_localized_ir_empty_omission_and_roundtrip() -> None:
    contract_empty = _make_contract()
    c_dict = contract_empty.to_dict()
    assert "question_localized" not in c_dict
    assert "title_localized" not in c_dict
    assert (
        AssignmentContract.from_dict(
            {**c_dict, "question_localized": None, "title_localized": None}
        )
        == contract_empty
    )

    rec_empty = EvidenceRecord(
        source_id="S1",
        title="Peak Pricing",
        authors=("Smith, Alice",),
        year="2023",
        locator="sources/smith2023.pdf",
    )
    r_dict = rec_empty.to_dict()
    assert "summary_localized" not in r_dict
    assert "translated_title" not in r_dict
    assert (
        EvidenceRecord.from_dict({**r_dict, "summary_localized": None, "translated_title": None})
        == rec_empty
    )

    node_empty = ClaimNode(
        claim_id="C1",
        section_id="intro",
        claim_text="Transit pricing lowers congestion.",
        rhetorical_move="argument",
        evidence_refs=(EvidenceSpanRef(source_id="S1", page="14", quote_or_fact="Peak fell."),),
    )
    n_dict = node_empty.to_dict()
    assert "claim_text_localized" not in n_dict
    assert "heading_localized" not in n_dict
    assert (
        ClaimNode.from_dict({**n_dict, "claim_text_localized": None, "heading_localized": None})
        == node_empty
    )

    contract_loc = AssignmentContract.from_dict(
        {
            **c_dict,
            "question_localized": "評估城市交通擁擠收費政策。",
            "title_localized": "城市交通收費評估",
        }
    )
    assert contract_loc.to_dict()["question_localized"] == "評估城市交通擁擠收費政策。"
    assert contract_loc.to_dict()["title_localized"] == "城市交通收費評估"
    assert contract_loc.question == contract_empty.question


def test_localized_writing_sheet_and_sources_projections_keep_english_citations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store = SequenceStore("URB7010-1")
    store.initialize()
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban transit pricing policy.",
        referencing_style="harvard_ctr",
        word_band=WordBand(min_words=1800, target_words=2000, max_words=2200),
        cover_spec=CoverSpec(required_fields=("module_code",), optional_fields=()),
        required_headings=("Introduction", "Policy Impacts"),
        rubric_criteria=(
            RubricRow(
                criterion="Evidence",
                weight_percent=50.0,
                top_band_description="Critically synthesises peer-reviewed sources.",
            ),
        ),
        gather_floor=2,
        question_localized="評估城市交通擁擠收費政策。",
        title_localized="城市交通收費評估",
    )
    store.save_contract(contract)
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Peak Pricing and Urban Mobility",
                    authors=("Chen, Wei", "Patel, Nina"),
                    year="2022",
                    locator="sources/chen2022.pdf",
                    quotes=("Transit pricing reduced peak congestion by twelve percent.",),
                    key_findings=("Peak congestion fell after congestion pricing.",),
                    printed_pages=("44",),
                    translated_title="繁忙時段收費與城市流動性",
                    summary_localized="研究顯示繁忙時段收費可將擠塞減少約一成二。",
                ),
            )
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Targeted pricing lowers congestion.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="intro",
                    claim_text="Congestion pricing reduces peak traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="44",
                            quote_or_fact="Transit pricing reduced peak congestion by twelve percent.",
                        ),
                    ),
                    claim_text_localized="擁擠收費能有效降低繁忙時段車流。",
                    heading_localized="引言",
                ),
                ClaimNode(
                    claim_id="C2",
                    section_id="impacts",
                    claim_text="Long-term effects depend on public transit supply.",
                    rhetorical_move="synthesis",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="44",
                            quote_or_fact="Transit pricing reduced peak congestion by twelve percent.",
                        ),
                    ),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")

    save_ui_language("zh-HK")
    ws_hk = load_writing_sheet_state(essay_id="URB7010-1").payload
    assert ws_hk.ui_language == "zh-HK"
    assert ws_hk.essay_title == "城市交通收費評估"
    intro_pt, impacts_pt = ws_hk.points
    assert intro_pt.heading == "引言"
    assert intro_pt.heading_subtitle == "Introduction"
    assert "擁擠收費" in intro_pt.goal
    src_hk = intro_pt.sources[0]
    assert src_hk.short_citation == "Chen & Patel (2022)"
    assert src_hk.title == "繁忙時段收費與城市流動性"
    assert "減少約一成二" in src_hk.summary
    assert "twelve percent" in src_hk.excerpt
    # Fallback to English when localized fields omitted on a section.
    assert impacts_pt.heading == "Policy Impacts"
    assert impacts_pt.heading_subtitle == ""
    assert "Long-term effects" in impacts_pt.goal

    src_view_hk = load_sources_view_state(essay_id="URB7010-1").payload
    assert src_view_hk.essay_title == "城市交通收費評估"
    assert src_view_hk.essay_question == "評估城市交通擁擠收費政策。"
    card_hk = src_view_hk.sources[0]
    assert card_hk.short_citation == "Chen & Patel (2022)"
    assert card_hk.translated_title == "繁忙時段收費與城市流動性"
    assert "減少約一成二" in card_hk.summary_localized
    assert "twelve percent" in card_hk.quotes[0]
    assert card_hk.planned_claims[0].section_heading == "引言"
    assert "擁擠收費" in card_hk.planned_claims[0].claim_text

    # English UI keeps English fields clean and omits localized summaries/subtitles.
    save_ui_language("en")
    ws_en = load_writing_sheet_state(essay_id="URB7010-1").payload
    assert ws_en.essay_title == "Evaluate urban transit pricing policy."
    assert ws_en.points[0].heading == "Introduction"
    assert ws_en.points[0].heading_subtitle == ""
    assert ws_en.points[0].sources[0].title == "Peak Pricing and Urban Mobility"
    assert ws_en.points[0].sources[0].summary == ""

    src_view_en = load_sources_view_state(essay_id="URB7010-1").payload
    assert src_view_en.essay_question == "Evaluate urban transit pricing policy."
    assert src_view_en.sources[0].translated_title == ""
    assert src_view_en.sources[0].summary_localized == ""


def test_sanitize_imported_sequence_db_strips_forged_autosave_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, seq_folder = _seed_project("URB7010-1", approve_plan=True)
    dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "autosave",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "impacts", "text": "Draft note [@S1]."}],
        },
    )
    assert store.get_meta("pre_draft_autosave_ir_sha256")
    sanitize_imported_sequence_db(
        seq_folder / SEQUENCE_DB_NAME,
        "URB7010-1",
        remapped=False,
    )
    assert store.get_meta("pre_draft_autosave_ir_sha256") is None


# ---------------------------------------------------------------------------
# 3. Security, refusal, and bounds tests
# ---------------------------------------------------------------------------


def test_security_refusals_and_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    _seed_project("URB7010-1", approve_plan=True)
    _seed_project("URB7010-2", approve_plan=False)
    _seed_project("URB7010-3", approve_plan=True, archive_version=True)
    _seed_project("ARC7010-1", approve_plan=True, archive_module=True)

    # Folder without sequence.db (even with stale state.json) is treated as not-found
    legacy_dir = sequence_dir("URB7010", 5)
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "state.json").write_text("{}", encoding="utf-8")

    # Symlinked sequence.db
    sym_dir = sequence_dir("URB7010", 6)
    sym_dir.mkdir(parents=True, exist_ok=True)
    outside_db = tmp_path / "outside.db"
    outside_db.write_bytes(b"")
    os.symlink(outside_db, sym_dir / SEQUENCE_DB_NAME)

    # Symlinked essay folder
    outside_folder = tmp_path / "outside_ws_seq"
    outside_folder.mkdir(parents=True, exist_ok=True)
    sym_folder = sequence_dir("URB7010", 8)
    os.symlink(outside_folder, sym_folder)

    cases: list[tuple[dict[str, Any], str]] = [
        (
            {
                "action": "save",
                "essay_id": "../URB7010-1",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-99",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "not-found",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-2",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "plan-approval-required",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-3",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "version-archived-readonly",
        ),
        (
            {"action": "skip", "essay_id": "URB7010-3"},
            "version-archived-readonly",
        ),
        (
            {
                "action": "save",
                "essay_id": "ARC7010-1",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "module-archived",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-5",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "not-found",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-6",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-8",
                "notes": [{"section_id": "intro", "text": "x"}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "intro", "text": "   "}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "nonexistent", "text": "ok"}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [
                    {"section_id": "intro", "text": "a"},
                    {"section_id": "intro", "text": "b"},
                ],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "intro", "text": "bad\x00text"}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "intro", "text": "bad\u202etext"}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "intro", "text": "x" * (MAX_UI_NOTE_CHARS + 1)}],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [
                    {"section_id": f"s{i}", "text": "x"}
                    for i in range(MAX_UI_WRITING_SHEET_POINTS + 1)
                ],
            },
            "invalid-input",
        ),
        (
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [
                    {"section_id": "intro", "text": "a" * MAX_UI_NOTE_CHARS},
                    {"section_id": "impacts", "text": "b" * MAX_UI_NOTE_CHARS},
                    {"section_id": "equity", "text": "c" * MAX_UI_NOTE_CHARS},
                    {"section_id": "conclusion", "text": "d" * MAX_UI_NOTE_CHARS},
                    {"section_id": "intro", "text": "e"},
                ],
            },
            "invalid-input",
        ),
        (
            {"action": "skip", "essay_id": "URB7010-1", "reason": "bad\x00reason"},
            "invalid-input",
        ),
    ]
    for args, expected_code in cases:
        res = dispatch_writer_tool("essay_ui_writing_sheet", args)
        assert res.is_error is True, f"Expected error for {args}"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == expected_code, f"Wrong code for {args}"

    # Verify total char bound specifically (32,001 chars across valid distinct sections).
    _seed_project(
        "URB7010-7",
        approve_plan=True,
        sections=(
            ("s1", "One", 1),
            ("s2", "Two", 1),
            ("s3", "Three", 1),
            ("s4", "Four", 1),
            ("s5", "Five", 1),
        ),
    )
    over_total = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "save",
            "essay_id": "URB7010-7",
            "notes": [
                {"section_id": "s1", "text": "a" * MAX_UI_NOTE_CHARS},
                {"section_id": "s2", "text": "b" * MAX_UI_NOTE_CHARS},
                {"section_id": "s3", "text": "c" * MAX_UI_NOTE_CHARS},
                {"section_id": "s4", "text": "d" * MAX_UI_NOTE_CHARS},
                {"section_id": "s5", "text": "e"},
            ],
        },
    )
    assert MAX_UI_TOTAL_NOTE_CHARS == 32_000
    assert over_total.is_error is True
    assert over_total.structured_content is not None
    assert over_total.structured_content["error_code"] == "invalid-input"

    # Nonexistent essay never creates a directory or DB file.
    assert not sequence_dir("URB7010", 99).exists()

    # Schema additionalProperties rejection.
    ws_spec = next(t for t in ALL_WRITER_TOOL_SPECS if t.name == "essay_ui_writing_sheet")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"action": "load", "bogus": True}, ws_spec.input_schema)

    # Reviewer server refuses essay_ui_writing_sheet.
    reviewer = build_vnext_reviewer_server()
    r_call = reviewer.get_request_handler("tools/call")
    assert r_call is not None

    async def _check_reviewer() -> None:
        with pytest.raises(MCPError):
            await r_call.handler(
                None,  # type: ignore[arg-type]
                types.CallToolRequestParams(
                    name="essay_ui_writing_sheet",
                    arguments={"action": "load", "essay_id": "URB7010-1"},
                ),
            )

    anyio.run(_check_reviewer)
    assert ws.exists()


def test_localized_claim_control_and_bidi_chars_stripped_in_sources_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store = SequenceStore("URB7010-1")
    store.initialize()
    store.save_contract(_make_contract())
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Peak Pricing and Urban Mobility",
                    authors=("Smith, Alice",),
                    year="2023",
                    locator="sources/smith2023.pdf",
                    quotes=("Transit pricing reduced peak congestion by twelve percent.",),
                    printed_pages=("14",),
                ),
            )
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Targeted pricing lowers congestion.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="intro",
                    claim_text="Congestion pricing reduces peak traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="14",
                            quote_or_fact="Transit pricing reduced peak congestion by twelve percent.",
                        ),
                    ),
                    claim_text_localized="擁擠\u202e收費\x07降低\x00車流。",
                    heading_localized="引\u200f言\x00",
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    save_ui_language("zh-HK")

    src_view = load_sources_view_state(essay_id="URB7010-1").payload
    planned = src_view.sources[0].planned_claims[0]
    assert planned.section_heading == "引言"
    assert planned.claim_text == "擁擠收費降低車流。"
    for forbidden in ("\x00", "\x07", "\u200f", "\u202e"):
        assert forbidden not in planned.section_heading
        assert forbidden not in planned.claim_text


def test_writing_sheet_preserves_corporate_author_short_citation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store = SequenceStore("URB7010-1")
    store.initialize()
    store.save_contract(_make_contract())
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Municipal climate adaptation budgeting guide",
                    authors=("World Health Organization",),
                    year="2021",
                    locator="sources/who2021.pdf",
                ),
            )
        )
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Adaptation requires maintenance funding.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="intro",
                    claim_text="Budgeting matters.",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page="19",
                            quote_or_fact="Maintenance budgets matter.",
                        ),
                    ),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")

    ws_view = load_writing_sheet_state(essay_id="URB7010-1").payload
    assert ws_view.points[0].sources[0].short_citation == "World Health Organization (2021)"
    src_view = load_sources_view_state(essay_id="URB7010-1").payload
    assert src_view.sources[0].short_citation == "World Health Organization (2021)"


def test_writing_sheet_rejects_invisible_unicode_and_windows_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine import ui_writing_sheet

    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    _seed_project("URB7010-1", approve_plan=True)

    # Invisible Unicode Cf / zero-width / line-separator parity across notes, section_id, skip, essay_id.
    for bad_ch in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u00ad", "\u180e", "\u2028", "\u2029"):
        res_note = dispatch_writer_tool(
            "essay_ui_writing_sheet",
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": "intro", "text": f"bad{bad_ch}note"}],
            },
        )
        assert res_note.is_error is True, f"Expected invisible char {bad_ch!r} rejected in note"
        assert res_note.structured_content is not None
        assert res_note.structured_content["error_code"] == "invalid-input"

        res_sid = dispatch_writer_tool(
            "essay_ui_writing_sheet",
            {
                "action": "save",
                "essay_id": "URB7010-1",
                "notes": [{"section_id": f"intro{bad_ch}", "text": "plain text"}],
            },
        )
        assert res_sid.is_error is True
        assert res_sid.structured_content is not None
        assert res_sid.structured_content["error_code"] == "invalid-input"

        res_skip = dispatch_writer_tool(
            "essay_ui_writing_sheet",
            {"action": "skip", "essay_id": "URB7010-1", "reason": f"skip{bad_ch}reason"},
        )
        assert res_skip.is_error is True
        assert res_skip.structured_content is not None
        assert res_skip.structured_content["error_code"] == "invalid-input"

        res_id = dispatch_writer_tool(
            "essay_ui_writing_sheet",
            {"action": "load", "essay_id": f"URB7010-1{bad_ch}"},
        )
        assert res_id.is_error is True
        assert res_id.structured_content is not None
        assert res_id.structured_content["error_code"] == "invalid-input"

    # Windows NTFS junction rejection (Path.is_symlink=False, mocked Path.is_junction=True).
    seq_folder = sequence_dir("URB7010", 1)
    db_file = seq_folder / SEQUENCE_DB_NAME
    junction_targets: set[Path] = set()
    monkeypatch.setattr(Path, "is_symlink", lambda _self: False)
    monkeypatch.setattr(Path, "is_junction", lambda self: self in junction_targets, raising=False)

    junction_targets.add(db_file)
    with pytest.raises(OSError, match=r"symlink|junction"):
        ui_writing_sheet._read_snapshot("URB7010-1", db_file)

    res_db_junc = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "intro", "text": "clean note"}],
        },
    )
    assert res_db_junc.is_error is True
    assert res_db_junc.structured_content is not None
    assert res_db_junc.structured_content["error_code"] == "invalid-input"

    junction_targets.clear()
    junction_targets.add(seq_folder)
    with pytest.raises(OSError, match=r"symlink|junction"):
        ui_writing_sheet._read_snapshot("URB7010-1", db_file)

    res_dir_junc = dispatch_writer_tool(
        "essay_ui_writing_sheet",
        {
            "action": "save",
            "essay_id": "URB7010-1",
            "notes": [{"section_id": "intro", "text": "clean note"}],
        },
    )
    assert res_dir_junc.is_error is True
    assert res_dir_junc.structured_content is not None
    assert res_dir_junc.structured_content["error_code"] == "invalid-input"


def test_writing_sheet_skip_confirm_save_notes_and_cjk_word_count_contract(tmp_path: Path) -> None:
    import re
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    repo = Path(__file__).resolve().parents[1]
    html = load_sources_html(env={})
    decoded = re.sub(
        r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))",
        lambda m: chr(int(m.group(1) or m.group(2), 16)),
        html,
    )

    # Item 2: Inline Skip confirmation strip tokens, ARIA, and trilingual copy.
    for token in (
        "ws-skip-confirm",
        "ws-skip-btn",
        "ws-skip-confirm-btn",
        "ws-skip-cancel-btn",
        "Skip writing sheet?",
        "略過寫作表？",
        "跳过写作表？",
        "Confirm skip",
        "確認略過",
        "确认跳过",
    ):
        assert token in decoded, f"Missing Skip confirm token in sources.html: {token}"

    # Item 4: Global view save button label ("Save notes").
    for label in ("Save notes", "儲存筆記", "保存笔记"):
        assert label in decoded, f"Missing Save notes copy in sources.html: {label}"

    # Item 2, 4, 6 runtime checks via Node + esbuild when available.
    node_bin = shutil.which("node")
    esbuild_dir = repo / "ui" / "sources" / "node_modules" / "esbuild"
    if node_bin is None or not esbuild_dir.exists():
        return

    outdir = tmp_path / "ws_bundle"
    script = f"""
const assert = require("node:assert/strict");
const esbuild = require({str(esbuild_dir)!r});
esbuild.buildSync({{
  entryPoints: [
    {str(repo / "ui" / "sources" / "src" / "i18n.ts")!r},
    {str(repo / "ui" / "sources" / "src" / "writing_sheet.ts")!r},
  ],
  bundle: true,
  format: "cjs",
  platform: "node",
  outdir: {str(outdir)!r},
  outExtension: {{ ".js": ".cjs" }},
  logLevel: "silent",
}});
const i18n = require({str(outdir / "i18n.cjs")!r});
const ws = require({str(outdir / "writing_sheet.cjs")!r});

// Minimal DOM shim for renderWritingSheetTab
class FakeNode {{
  constructor(tag, text = "") {{
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this.textContent = text;
    this.children = [];
    this.attrs = new Map();
    this.dataset = {{}};
    this.listeners = new Map();
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.value = "";
    this.rows = 0;
    this.title = "";
    this.placeholder = "";
  }}
  appendChild(child) {{ this.children.push(child); return child; }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  click() {{ for (const fn of this.listeners.get("click") || []) fn({{}}); }}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) if (c instanceof FakeNode) c.findAll(pred, acc);
    return acc;
  }}
}}
global.document = {{
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (text) => new FakeNode("#text", text),
}};

// Item 6: Chinese word-count copy uses 字詞 / 字词 instead of bare 字.
assert.equal(i18n.fmtWsWordCount("zh-HK", 42), "42 字詞");
assert.equal(i18n.fmtWsWordCount("zh-CN", 42), "42 字词");
assert.equal(i18n.fmtWsTargetWords("zh-HK", 2000), "約 2,000 字詞");
assert.equal(i18n.fmtWsTargetWords("zh-CN", 2000), "约 2,000 字词");
assert.equal(i18n.fmtWsMetaSummary("zh-HK", 3, 2000), "3 個要點，約 2,000 字詞");
assert.equal(i18n.fmtWsMetaSummary("zh-CN", 3, 2000), "3 个要点，约 2,000 字词");

const payload = {{
  schema_version: 1,
  ui_language: "en",
  active_essay_id: "URB7010-1",
  essay_title: "Urban Policy",
  phase: "MICRO_SHEET_AND_DRAFTING",
  read_only: false,
  plan_approved: true,
  can_edit: true,
  writing_sheet_status: "pending",
  recommended_points: 1,
  target_words: 1000,
  has_draft: false,
  saved_note_count: 0,
  total_note_words: 0,
  points: [{{
    section_id: "sec-1",
    heading: "Intro",
    heading_subtitle: "",
    target_words: 200,
    goal: "Frame the problem.",
    sources: [],
    note_text: "",
    word_count: 0,
  }}],
  empty_reason: null,
}};

let toggled = null;
let confirmed = false;
const resGlobal = ws.renderWritingSheetTab({{
  lang: "en",
  payload,
  draftNotes: new Map(),
  saveState: "idle",
  savedAtMs: null,
  isLoading: false,
  isBusy: false,
  canSendMessage: false,
  skipConfirmOpen: false,
  wordMenuOpen: false,
  createChevron: () => new FakeNode("svg"),
  onNoteInput: () => {{}},
  onRetrySave: () => {{}},
  onJumpToSource: () => {{}},
  onToggleWordMenu: () => {{}},
  onWordAction: () => {{}},
  onToggleSkipConfirm: (open) => {{ toggled = open; }},
  onConfirmSkip: () => {{ confirmed = true; }},
  onSaveAndDraft: () => {{}},
}});
const buttonsClosed = resGlobal.root.findAll((n) => n.tagName === "BUTTON");
assert.ok(buttonsClosed.some((b) => b.textContent === "Save notes"));
const skipBtnClosed = buttonsClosed.find((b) => b.dataset.focusKey === "ws-skip-btn");
assert.equal(skipBtnClosed.getAttribute("aria-expanded"), "false");
assert.equal(resGlobal.root.findAll((n) => n.id === "ws-skip-confirm").length, 0);
skipBtnClosed.click();
assert.equal(toggled, true);

const resOpen = ws.renderWritingSheetTab({{
  lang: "en",
  payload,
  draftNotes: new Map(),
  saveState: "idle",
  savedAtMs: null,
  isLoading: false,
  isBusy: false,
  canSendMessage: true,
  skipConfirmOpen: true,
  wordMenuOpen: false,
  createChevron: () => new FakeNode("svg"),
  onNoteInput: () => {{}},
  onRetrySave: () => {{}},
  onJumpToSource: () => {{}},
  onToggleWordMenu: () => {{}},
  onWordAction: () => {{}},
  onToggleSkipConfirm: (open) => {{ toggled = open; }},
  onConfirmSkip: () => {{ confirmed = true; }},
  onSaveAndDraft: () => {{}},
}});
assert.ok(resOpen.root.findAll((n) => n.tagName === "BUTTON").some((b) => b.textContent === "Save & start drafting"));
assert.equal(resOpen.root.findAll((n) => n.id === "ws-skip-confirm").length, 1);
const confirmBtn = resOpen.root.findAll((n) => n.dataset.focusKey === "ws-skip-confirm-btn")[0];
const cancelBtn = resOpen.root.findAll((n) => n.dataset.focusKey === "ws-skip-cancel-btn")[0];
confirmBtn.click();
assert.equal(confirmed, true);
cancelBtn.click();
assert.equal(toggled, false);

// Forbidden Unicode chars (Plane-14 Tag, U+2061, U+180E, BiDi RLO) are stripped
// both in parseWritingSheetPayload and when rendering Writing Sheet directly.
const badChars = [
  String.fromCodePoint(0x202e),
  String.fromCodePoint(0x2061),
  String.fromCodePoint(0x180e),
  String.fromCodePoint(0xe0020),
];
const dirty = badChars.join("");
const dirtyPayload = {{
  ...payload,
  essay_title: `Title${{dirty}}Safe`,
  empty_reason: `Empty${{dirty}}Reason`,
  points: [{{
    section_id: "sec-1",
    heading: `Head${{dirty}}One`,
    heading_subtitle: `Sub${{dirty}}One`,
    target_words: 200,
    goal: `Goal${{dirty}}Line`,
    sources: [{{
      source_id: "S1",
      short_citation: `Doe${{dirty}}(2024)`,
      title: `Source${{dirty}}Title`,
      page: `12${{dirty}}a`,
      excerpt: `Excerpt${{dirty}}Text`,
      summary: `Summary${{dirty}}Text`,
    }}],
    note_text: `Note${{dirty}}Text`,
    word_count: 2,
  }}],
}};
const parsedDirty = ws.parseWritingSheetPayload(dirtyPayload);
assert.ok(parsedDirty);
const parsedJson = JSON.stringify(parsedDirty);
for (const bad of badChars) {{
  assert.ok(!parsedJson.includes(bad), `parsed payload leaked ${{JSON.stringify(bad)}}`);
}}
assert.equal(parsedDirty.points[0].heading, "HeadOne");
assert.equal(parsedDirty.points[0].sources[0].summary, "SummaryText");
assert.equal(parsedDirty.points[0].sources[0].excerpt, "ExcerptText");
assert.equal(parsedDirty.points[0].note_text, "NoteText");

const renderedDirty = ws.renderWritingSheetTab({{
  lang: "en",
  payload: dirtyPayload,
  draftNotes: new Map(),
  saveState: "idle",
  savedAtMs: null,
  isLoading: false,
  isBusy: false,
  canSendMessage: false,
  skipConfirmOpen: false,
  wordMenuOpen: false,
  createChevron: () => new FakeNode("svg"),
  onNoteInput: () => {{}},
  onRetrySave: () => {{}},
  onJumpToSource: () => {{}},
  onToggleWordMenu: () => {{}},
  onWordAction: () => {{}},
  onToggleSkipConfirm: () => {{}},
  onConfirmSkip: () => {{}},
  onSaveAndDraft: () => {{}},
}});
const collected = [];
renderedDirty.root.findAll((n) => {{
  if (n.textContent) collected.push(n.textContent);
  if (n.value) collected.push(n.value);
  if (n.title) collected.push(n.title);
  for (const v of n.attrs.values()) collected.push(v);
  return false;
}});
const renderedText = collected.join("\\n");
for (const bad of badChars) {{
  assert.ok(!renderedText.includes(bad), `rendered DOM leaked ${{JSON.stringify(bad)}}`);
}}
"""
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Node WS runtime check failed:\n{proc.stderr}\n{proc.stdout}"


def test_writing_sheet_projection_strips_forbidden_unicode_and_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7088-1", approve_plan=False)
    dirty = "\u202e\u2061\u180e\U000e0020"
    leak_path = "/Users/alice/secret/notes.pdf"
    poison_path = "/Users/\u200balice/secret/notes.pdf"
    from essay_writer.engine.ui_sources_scrub import scrub_ui_text

    cleaned_opt = scrub_ui_text(f"See {poison_path} {dirty}done", allow_multiline_ws=True)
    for bad in ("/Users/alice", "\u200b", "\u202e", "\u2061", "\u180e", "\U000e0020"):
        assert bad not in cleaned_opt, f"Leaked {bad!r} in scrub_ui_text"

    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question=f"Evaluate {poison_path} {dirty}transit.",
            word_band=WordBand(target_words=1000, min_words=900, max_words=1100),
            cover_spec=CoverSpec(required_fields=(), anonymous_marking=True),
            required_headings=(f"Intro {dirty}Section",),
            rubric_criteria=(),
            gather_floor=1,
        ),
        actor="student",
    )
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title=f"Report {poison_path} {dirty}Title",
                    authors=(f"Alice Smith {dirty}",),
                    year="2024",
                    printed_pages=(f"12{dirty}",),
                    quotes=(f"Quote {poison_path} {dirty}Body",),
                    summary_localized=f"摘要 {dirty}內容",
                    translated_title=f"譯名 {dirty}標題",
                ),
            )
        ),
        actor="assistant",
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose=f"Thesis {dirty}",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text=f"Claim {leak_path} {dirty}Goal",
                    claim_text_localized=f"論點 {dirty}目標",
                    heading_localized=f"引言 {dirty}標題",
                    rhetorical_move="argument",
                    evidence_refs=(
                        EvidenceSpanRef(
                            source_id="S1",
                            page=f"12{dirty}",
                            quote_or_fact=f"Fact {poison_path} {dirty}Excerpt",
                        ),
                    ),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    save_ui_language("zh-HK")

    state = load_writing_sheet_state(essay_id="URB7088-1")
    raw_json = json.dumps(state.payload_dict, ensure_ascii=False)
    for bad in ("/Users/alice", "\u202e", "\u2061", "\u180e", "\U000e0020"):
        assert bad not in raw_json, f"Leaked {bad!r} in Writing Sheet payload"
    pt = state.payload.points[0]
    assert pt.heading == "引言 標題"
    assert pt.sources[0].summary == "摘要 內容"
    assert pt.sources[0].excerpt.endswith("Excerpt")


def test_compiled_sources_html_tab3_writing_sheet_wave2b(tmp_path: Path) -> None:
    import re
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    html = load_sources_html(env={})
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)

    for required_css in (
        ".ws-point",
        ".ws-source-prefix",
        "margin-right:4px",
        ".ws-source-link",
        ".ws-word-menu",
        ".ws-footer",
        ".ws-status-text",
    ):
        assert required_css in css, f"Missing Tab 3 Wave 2B CSS: {required_css}"

    for removed_css in (".ws-card{", ".ws-source-chip{", ".ws-excerpt-peek{", ".ws-status-chip{"):
        assert removed_css not in css, f"Removed legacy Tab 3 CSS still present: {removed_css}"

    node_bin = shutil.which("node")
    if node_bin is None:
        return
    script_match = re.search(r"(?is)<script>(.*?)</script>", html)
    assert script_match is not None
    bundle_js = tmp_path / "tab3_ws_bundle.js"
    bundle_js.write_text(script_match.group(1), encoding="utf-8")

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const scriptSrc = fs.readFileSync(process.argv[1], "utf8");
let activeDoc = null;

class NodeBase {
  constructor(tag, text = "") {
    this.nodeType = tag === "#text" ? 3 : 1;
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this._text = text;
    this.children = [];
    this.parentNode = null;
    this.attrs = new Map();
    this.dataset = {};
    this.listeners = new Map();
    this.style = { colorScheme: "", height: "", setProperty() {}, removeProperty() {} };
    this.hidden = false;
    this.disabled = false;
    this.tabIndex = 0;
    this.type = "";
    this.value = "";
    this.title = "";
    this.rows = 0;
    this.scrollHeight = 96;
    this.classList = {
      add: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) if (c) s.add(c); this.className = [...s].join(" "); },
      remove: (...cs) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); for (const c of cs) s.delete(c); this.className = [...s].join(" "); },
      toggle: (c, force) => { const s = new Set(this.className.split(/\s+/).filter(Boolean)); const has = force !== undefined ? !!force : !s.has(c); if (has) s.add(c); else s.delete(c); this.className = [...s].join(" "); return has; },
      contains: (c) => this.className.split(/\s+/).filter(Boolean).includes(c),
    };
  }
  get childNodes() { return this.children; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this._text = String(v ?? ""); this.children = []; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  appendChild(child) { child.parentNode = this; this.children.push(child); return child; }
  remove() { if (this.parentNode) { const i = this.parentNode.children.indexOf(this); if (i >= 0) this.parentNode.children.splice(i, 1); this.parentNode = null; } }
  setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === "id") this.id = String(v); if (k === "class") this.className = String(v); if (k.startsWith("data-")) { this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v); } }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  hasAttribute(k) { return this.attrs.has(k); }
  contains(n) { return n === this || this.children.some((c) => c.contains(n)); }
  addEventListener(t, fn) { if (!this.listeners.has(t)) this.listeners.set(t, []); this.listeners.get(t).push(fn); }
  removeEventListener() {}
  dispatch(t, ev = {}) {
    const event = { type: t, target: this, currentTarget: this, defaultPrevented: false, stopped: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, ...ev };
    let cur = this;
    while (cur && !event.stopped) { event.currentTarget = cur; for (const fn of (cur.listeners.get(t) || []).slice()) fn(event); cur = cur.parentNode; }
    if (t === "click" && !event.stopped && activeDoc) { activeDoc.dispatch("click", { target: this }); }
    return event;
  }
  focus() { if (activeDoc) activeDoc.activeElement = this; }
  click() { this.dispatch("click"); }
  scrollIntoView() {}
  getBoundingClientRect() { return { top: 0, bottom: 20, left: 0, right: 100, width: 100, height: 20 }; }
  matches(sel) {
    const parts = sel.match(/#[a-zA-Z0-9_-]+|\[[^\]]+\]|\.[a-zA-Z0-9_-]+|^[a-zA-Z0-9]+/g);
    if (!parts || parts.length === 0) return false;
    for (const part of parts) {
      if (part.startsWith("#")) { if (this.id !== part.slice(1)) return false; }
      else if (part.startsWith(".")) { if (!this.classList.contains(part.slice(1))) return false; }
      else if (part.startsWith("[")) {
        const m = part.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/);
        if (!m) return false;
        const val = m[1].startsWith("data-") ? this.dataset[m[1].slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] : this.getAttribute(m[1]);
        if (m[2] !== undefined ? val !== m[2] : (val === undefined || val === null)) return false;
      } else { if (this.tagName !== part.toUpperCase()) return false; }
    }
    return true;
  }
  closest(sel) { let c = this; while (c) { if (c.nodeType === 1 && c.matches(sel)) return c; c = c.parentNode; } return null; }
  querySelectorAll(sel) { const o = []; const w = (n) => { for (const c of n.children) { if (c.nodeType === 1 && c.matches(sel)) o.push(c); w(c); } }; w(this); return o; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function runScenario(canMessage) {
  return new Promise((resolve, reject) => {
    const byId = new Map();
    const makeEl = (id, tag) => { const n = new NodeBase(tag); n.id = id; byId.set(id, n); return n; };
    const rootEl = new NodeBase("html"); rootEl.lang = "en";
    const bodyEl = new NodeBase("body"); rootEl.appendChild(bodyEl);
    const labelProject = new NodeBase("label");
    const projectSelect = makeEl("project-select", "select");
    const versionPickerWrap = makeEl("version-picker-wrap", "div"); versionPickerWrap.hidden = true;
    const versionPickerBtn = makeEl("version-picker-btn", "button");
    const versionPopover = makeEl("version-popover", "div"); versionPopover.hidden = true;
    versionPickerWrap.appendChild(versionPickerBtn);
    versionPickerWrap.appendChild(versionPopover);
    const refreshBtn = makeEl("refresh-btn", "button");
    const tabRow = makeEl("tab-row", "div");
    const makeTab = (id) => {
      const b = makeEl(id, "button");
      const s = new NodeBase("span"); s.className = "tab-label-short";
      const f = new NodeBase("span"); f.className = "tab-label-full";
      b.appendChild(s); b.appendChild(f);
      return b;
    };
    const tabProgress = makeTab("tab-progress");
    const tabSources = makeTab("tab-sources");
    const tabWritingSheet = makeTab("tab-writing-sheet");
    const tabDraft = makeTab("tab-draft");
    const filterRow = makeEl("filter-row", "nav");
    const readonlyStrip = makeEl("readonly-strip", "div"); readonlyStrip.hidden = true;
    const noticeBar = makeEl("notice-bar", "div"); noticeBar.hidden = true;
    const toastEl = makeEl("toast", "div"); toastEl.hidden = true;
    const content = makeEl("content", "main");
    const srLive = makeEl("sr-live", "div");
    for (const n of [labelProject, projectSelect, versionPickerWrap, refreshBtn, tabRow, tabProgress, tabSources, tabWritingSheet, tabDraft, filterRow, readonlyStrip, noticeBar, toastEl, content, srLive]) bodyEl.appendChild(n);

    const docListeners = new Map();
    const doc = {
      documentElement: rootEl, body: bodyEl, title: "", activeElement: bodyEl,
      createElement: (t) => new NodeBase(t), createElementNS: (_ns, t) => new NodeBase(t), createTextNode: (t) => new NodeBase("#text", t),
      getElementById: (id) => byId.get(id) || null,
      querySelector: (s) => s === 'label[for="project-select"]' ? labelProject : rootEl.querySelector(s),
      querySelectorAll: (s) => rootEl.querySelectorAll(s),
      addEventListener: (t, fn) => { if (!docListeners.has(t)) docListeners.set(t, []); docListeners.get(t).push(fn); },
      removeEventListener: () => {},
      dispatch: (t, ev = {}) => { const e = { type: t, target: doc.activeElement, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() {}, ...ev }; for (const fn of (docListeners.get(t) || []).slice()) fn(e); return e; },
    };
    activeDoc = doc;

    const winListeners = new Map();
    const sentMessages = [];
    const wsCalls = [];
    const scheduledDelays = [];
    let failNextAction = null;
    let delayNextSave = false;
    let releaseDelayedSave = null;
    const trackedSetTimeout = (fn, ms, ...rest) => {
      scheduledDelays.push(ms);
      return setTimeout(fn, ms, ...rest);
    };
    const win = {
      document: doc, innerWidth: 440, innerHeight: 800, setTimeout: trackedSetTimeout, clearTimeout,
      matchMedia: () => ({ matches: false }),
      requestAnimationFrame: (cb) => setTimeout(cb, 0), cancelAnimationFrame: clearTimeout, scrollBy() {},
      addEventListener: (t, fn) => { if (!winListeners.has(t)) winListeners.set(t, []); winListeners.get(t).push(fn); },
      removeEventListener: () => {},
      parent: null,
      Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase,
    };
    const deliverMessage = (data) => { for (const fn of (winListeners.get("message") || []).slice()) fn({ data, source: hostWin }); };
    const sourcesPayload = {
      schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Heat",
      phase: "MICRO_SHEET_AND_DRAFTING", referencing_style: "harvard_ctr", referencing_style_label: "Harvard",
      read_only: false, projects: [{ essay_id: "URB7010-1", module: "URB7010", title: "Urban Heat", phase: "MICRO_SHEET_AND_DRAFTING", version_archived: false, status_label: "Current", read_only: false }],
      counts: { total: 2, cited: 0, planned: 2, unused: 0, retracted: 0, missing_pdf: 0 },
      sources: [
        { source_id: "S1", status: "planned", title: "Canopy Cooling", short_citation: "Chen & Davies (2024)", formatted_reference: "Chen (2024).", key_findings: ["Cools streets."], draft_citations: [], draft_sections: [], planned_claims: [], review_notes: [] },
        { source_id: "S2", status: "planned", title: "Transit Equity", short_citation: "Smith & Brown (2022)", formatted_reference: "Smith (2022).", key_findings: ["Rebates help."], draft_citations: [], draft_sections: [], planned_claims: [], review_notes: [] },
      ],
    };
    const wsPayload = {
      schema_version: 1, ui_language: "en", active_essay_id: "URB7010-1", essay_title: "Urban Heat",
      phase: "MICRO_SHEET_AND_DRAFTING", read_only: false, plan_approved: true, can_edit: true,
      writing_sheet_status: canMessage ? "pending" : "imported", recommended_points: 2, target_words: 2000, has_draft: false,
      saved_note_count: 0, total_note_words: 0,
      points: [
        {
          section_id: "sec-1", heading: "Urban Heat Mitigation", heading_subtitle: "", target_words: 1000,
          goal: "Focus on afternoon shade.",
          sources: [
            { source_id: "S1", short_citation: "Chen & Davies (2024)", title: "Canopy Cooling", page: "14", excerpt: "2.4 C.", summary: "" },
            { source_id: "S2", short_citation: "Smith & Brown (2022)", title: "Transit Equity", page: "88", excerpt: "Rebates.", summary: "" },
          ],
          note_text: "", word_count: 0,
        },
      ],
    };
    const hostWin = {
      postMessage: (msg) => {
        if (msg && msg.method === "ui/initialize") {
          setImmediate(() => deliverMessage({
            jsonrpc: "2.0", id: msg.id,
            result: { protocolVersion: msg.params.protocolVersion, hostInfo: { name: "test", version: "1.0" }, hostCapabilities: canMessage ? { message: {} } : {}, hostContext: { locale: "en", theme: "light" } },
          }));
        } else if (msg && msg.method === "ui/message") {
          sentMessages.push(msg.params?.content?.[0]?.text ?? "");
          setImmediate(() => deliverMessage({ jsonrpc: "2.0", id: msg.id, result: {} }));
        } else if (msg && msg.method === "tools/call") {
          const name = msg.params.name;
          const args = msg.params.arguments || {};
          setImmediate(() => {
            if (name === "essay_ui_sources_state") {
              deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: sourcesPayload } });
            } else if (name === "essay_ui_writing_sheet") {
              if (args.action === "autosave" || args.action === "save" || args.action === "skip") {
                wsCalls.push(args);
                const finish = () => {
                  if (failNextAction === args.action) {
                    failNextAction = null;
                    deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: true, content: [], structuredContent: {} } });
                    return;
                  }
                  const nextStatus = args.action === "skip" ? "skipped" : "imported";
                  const noteById = new Map((args.notes || []).map((n) => [n.section_id, n.text]));
                  const updatedPoints = wsPayload.points.map((pt) => ({
                    ...pt,
                    note_text: noteById.has(pt.section_id) ? noteById.get(pt.section_id) : pt.note_text,
                  }));
                  deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: { ...wsPayload, points: updatedPoints, writing_sheet_status: nextStatus } } });
                };
                if (args.action === "save" && delayNextSave) {
                  delayNextSave = false;
                  releaseDelayedSave = finish;
                } else {
                  finish();
                }
                return;
              }
              deliverMessage({ jsonrpc: "2.0", id: msg.id, result: { isError: false, content: [], structuredContent: wsPayload } });
            }
          });
        }
      },
    };
    win.parent = hostWin;
    const sandbox = {
      window: win, document: doc, navigator: {}, Node: NodeBase, HTMLElement: NodeBase, HTMLInputElement: NodeBase, HTMLTextAreaElement: NodeBase, HTMLButtonElement: NodeBase, HTMLSelectElement: NodeBase, InputEvent: class InputEvent {},
      console: { log() {}, warn() {}, error() {}, debug() {} },
      setTimeout, clearTimeout, requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
      URL, AbortController, AbortSignal, Object, Array, Map, Set, Promise, RegExp, JSON, Math, Date, Number, String, Boolean, Error, TypeError, Symbol, WeakMap, WeakSet, parseInt, parseFloat, isNaN, isFinite, encodeURIComponent, decodeURIComponent, queueMicrotask,
      ResizeObserver: class { observe() {} disconnect() {} },
    };
    const waitFor = async (pred, label) => {
      const deadline = Date.now() + 8000;
      while (Date.now() < deadline) {
        if (pred()) return;
        await new Promise((r) => setTimeout(r, 10));
      }
      throw new Error(`Timeout waiting for ${label}`);
    };

    (async () => {
      vm.runInNewContext(scriptSrc, sandbox);
      await waitFor(() => projectSelect.children.length > 0, "hydrated");
      tabWritingSheet.click();
      await waitFor(() => content.querySelector(".ws-point") !== null, "ws-point rendered");
      assert.equal(content.querySelector(".ws-card"), null);
      assert.ok(content.querySelector(".ws-footer") !== null);

      const wordBtn = content.querySelector('[data-focus-key="ws-word-btn"]');
      if (canMessage) {
        assert.ok(wordBtn !== null);
        const taPreWord = content.querySelector(".ws-textarea");
        taPreWord.value = "Draft note before Word handoff.";
        taPreWord.dispatch("input");
        wordBtn.click();
        const wordMenu = content.querySelector("#ws-word-menu");
        assert.ok(wordMenu !== null && !wordMenu.hidden);
        wordMenu.querySelector('[data-action="ws-open-word"]').click();
        await waitFor(() => sentMessages.length === 1 && !toastEl.hidden && wsCalls.length === 1, "Open in Word flushed autosave and sent");
        assert.equal(wsCalls[0].action, "autosave");
        assert.equal(toastEl.textContent, "Sent to chat");

        wordBtn.click();
        content.querySelector('[data-action="ws-import-word"]').click();
        await waitFor(() => sentMessages.length === 2, "Import from Word sent");
      } else {
        assert.equal(wordBtn, null);
        assert.ok(scheduledDelays.includes(3000), "initial imported load schedules 3s Saved relax timer");
      }

      const callsBeforeJump = wsCalls.length;
      const ta = content.querySelector(".ws-textarea");
      failNextAction = "autosave";
      ta.value = "Afternoon shade first.";
      ta.dispatch("input");
      const s2Link = content.querySelector('.ws-source-link[data-source-id="S2"]');
      assert.ok(s2Link !== null);
      s2Link.click();
      await waitFor(
        () =>
          tabSources.getAttribute("aria-selected") === "true" &&
          content.querySelector('.source-row[data-source-id="S2"]')?.querySelector(".source-row-body") !== null,
        "jumped to Tab 2 and expanded S2",
      );
      await waitFor(() => wsCalls.length === callsBeforeJump + 1, "flushed pending autosave on tab switch");

      tabWritingSheet.click();
      await waitFor(() => content.querySelector(".ws-retry-btn") !== null, "Retry link visible after failed autosave");
      content.querySelector(".ws-retry-btn").click();
      await waitFor(() => wsCalls.length === callsBeforeJump + 2 && content.querySelector("#ws-status-text").textContent.includes("Saved"), "Retry succeeded");
      assert.equal(wsCalls[wsCalls.length - 1].action, "autosave");

      const findSaveBtn = () => content.querySelectorAll("button").find((b) => b.textContent === "Save notes" || b.textContent === "Save & start drafting");
      const saveBtn = findSaveBtn();
      assert.ok(saveBtn !== null);
      failNextAction = "save";
      saveBtn.click();
      await waitFor(() => content.querySelector(".ws-retry-btn") !== null, "Retry visible after failed Save");
      assert.equal(wsCalls[wsCalls.length - 1].action, "save");
      content.querySelector(".ws-retry-btn").click();
      await waitFor(
        () => wsCalls.filter((c) => c.action === "save").length === 2 && findSaveBtn() && !findSaveBtn().disabled,
        "Retry replayed save action and finished",
      );

      delayNextSave = true;
      findSaveBtn().click();
      await waitFor(() => releaseDelayedSave !== null, "delayed save in flight");
      const taDuringSave = content.querySelector(".ws-textarea");
      taDuringSave.value = "Typed during save.";
      taDuringSave.dispatch("input");
      releaseDelayedSave();
      await waitFor(
        () => {
          const btnAfter = findSaveBtn();
          return btnAfter && !btnAfter.disabled && wsCalls[wsCalls.length - 1].action === "autosave";
        },
        "wsBusy cleared and queued autosave flushed after in-flight edit",
      );

      resolve();
    })().catch(reject);
  });
}

(async () => {
  await runScenario(true);
  await runScenario(false);
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(bundle_js)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Tab 3 Writing Sheet Wave 2B check failed:\n{proc.stderr}\n{proc.stdout}"
    )


def test_writing_sheet_guides_store_round_trip_bounds_import_and_fresh_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, seq_folder = _seed_project("URB7010-1", approve_plan=True)

    assert store.load_writing_sheet_guides() == {}

    saved = store.save_writing_sheet_guides(
        {
            "impacts": "Peak\x00 pricing\u202e cut traffic.\n\nRevenues funded buses.\x07",
            "equity": "Rebates shield low-income riders.\r\nSecond line.\x85",
            "blank_entry": "   \u200f  ",
            "": "missing id",
        },
        actor="assistant",
    )
    assert saved == {
        "impacts": "Peak pricing cut traffic.\n\nRevenues funded buses.",
        "equity": "Rebates shield low-income riders.\nSecond line.",
    }
    assert store.load_writing_sheet_guides() == saved

    db_file = seq_folder / SEQUENCE_DB_NAME
    before_bytes = db_file.read_bytes()
    ro_store = SequenceStore.open_readonly("URB7010-1")
    assert ro_store.load_writing_sheet_guides() == saved
    assert db_file.read_bytes() == before_bytes

    oversized_input = {f"sec_{idx}": f"Guide {idx} " + ("g" * 4_500) for idx in range(16)}
    oversized_input["s" * 160] = "Too long section id"
    bounded = store.save_writing_sheet_guides(oversized_input, actor="assistant")
    assert len(bounded) == 12
    assert all(len(k) <= 128 for k in bounded)
    assert all(len(v) <= 4_000 for v in bounded.values())

    store.save_writing_sheet_guides(
        {"impacts": "Keep through import.", "equity": "Keep through clone."},
        actor="assistant",
    )
    imported_db = tmp_path / "imported-sequence.db"
    imported_db.write_bytes(db_file.read_bytes())
    sanitize_imported_sequence_db(imported_db, "URB7010-1", remapped=False)
    imported_store = SequenceStore("URB7010-1", db_path=imported_db)
    assert imported_store.load_writing_sheet_guides() == {
        "impacts": "Keep through import.",
        "equity": "Keep through clone.",
    }

    staging_dir = seq_folder.parent / ".2.partial"
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_db = staging_dir / SEQUENCE_DB_NAME
    staged_db.write_bytes(db_file.read_bytes())
    child_store = SequenceStore("URB7010-2", db_path=staged_db)
    child_store.reset_for_roll_forward(
        "URB7010-2",
        target_stage=2,
        parent_id="URB7010-1",
        fresh_start=True,
    )
    assert child_store.load_writing_sheet_guides() == {}
    assert child_store.load_contract() is not None
    assert child_store.load_evidence() is not None

    assert store.save_writing_sheet_guides({}, actor="assistant") == {}
    assert store.load_writing_sheet_guides() == {}
    assert store.get_meta("writing_sheet_guides") is None

    for malformed in ("{broken", "[]"):
        store.set_meta("writing_sheet_guides", malformed)
        assert store.load_writing_sheet_guides() == {}


def test_save_claim_graph_persists_filters_prunes_and_surfaces_section_guides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7010-1", approve_plan=False)

    nodes_payload = [
        {
            "claim_id": "C1",
            "section_id": "impacts",
            "claim_text": "Peak pricing lowers rush-hour congestion by 12 percent.",
            "rhetorical_move": "argument",
            "evidence_refs": [
                {
                    "source_id": "S1",
                    "page": "14",
                    "quote_or_fact": "Transit pricing reduced peak congestion by twelve percent.",
                }
            ],
        },
        {
            "claim_id": "C2",
            "section_id": "equity",
            "claim_text": "Equity rebates shield lower-income commuters from fees.",
            "rhetorical_move": "synthesis",
            "evidence_refs": [
                {
                    "source_id": "S2",
                    "page": "22",
                    "quote_or_fact": "Equity rebates offset commuter costs in lower-income wards.",
                }
            ],
        },
    ]

    res_dict = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": "URB7010-1",
            "thesis_or_purpose": "Targeted transit pricing works best with equity rebates.",
            "nodes": nodes_payload,
            "section_guides": {
                "impacts": "Peak-hour charges curb congestion by 12 percent (@S1, p. 14), easing central road delays.",
                "equity": "Targeted fare rebates cushion low-income riders against regressive toll burdens (@S2, p. 22).",
                "nonexistent_section": "Should be ignored because it is not in the claim graph.",
            },
        },
    )
    assert res_dict.is_error is False
    assert store.load_writing_sheet_guides() == {
        "impacts": "Peak-hour charges curb congestion by 12 percent (@S1, p. 14), easing central road delays.",
        "equity": "Targeted fare rebates cushion low-income riders against regressive toll burdens (@S2, p. 22).",
    }

    res_list = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": "URB7010-1",
            "thesis_or_purpose": "Targeted transit pricing works best with equity rebates.",
            "nodes": nodes_payload,
            "section_guides": [
                {
                    "section_id": "impacts",
                    "guide_paragraph": "List-form guide for impacts grounded in @S1.",
                },
                {"section_id": "equity", "guide": "List-form alias guide for equity using @S2."},
                {"section_id": "unknown", "text": "Ignored unknown section."},
            ],
        },
    )
    assert res_list.is_error is False
    assert store.load_writing_sheet_guides() == {
        "impacts": "List-form guide for impacts grounded in @S1.",
        "equity": "List-form alias guide for equity using @S2.",
    }

    store.approve_plan(actor="student")
    loaded = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert loaded.is_error is False
    assert loaded.structured_content is not None
    points_by_id = {pt["section_id"]: pt for pt in loaded.structured_content["data"]["points"]}
    assert points_by_id["impacts"]["guide_paragraph"] == (
        "List-form guide for impacts grounded in @S1."
    )
    assert points_by_id["impacts"]["guide_is_fallback"] is False
    assert points_by_id["equity"]["guide_paragraph"] == (
        "List-form alias guide for equity using @S2."
    )
    assert points_by_id["equity"]["guide_is_fallback"] is False

    store.save_writing_sheet_guides(
        {
            "impacts": (
                "Peak charges lowered delays (@S1, p. 14); notes drafted from "
                "/Users/alice/private/paper.pdf."
            ),
            "equity": "List-form alias guide for equity using @S2.",
        },
        actor="assistant",
    )
    redacted_load = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert redacted_load.is_error is False
    assert redacted_load.structured_content is not None
    redacted_impacts = next(
        pt
        for pt in redacted_load.structured_content["data"]["points"]
        if pt["section_id"] == "impacts"
    )
    assert "Peak charges lowered delays" in redacted_impacts["guide_paragraph"]
    assert "/Users/alice/private/paper.pdf" not in redacted_impacts["guide_paragraph"]
    assert redacted_impacts["guide_is_fallback"] is False

    store.save_writing_sheet_guides(
        {
            "impacts": "List-form guide for impacts grounded in @S1.",
            "equity": "List-form alias guide for equity using @S2.",
        },
        actor="assistant",
    )

    res_pruned = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": "URB7010-1",
            "thesis_or_purpose": "Focused congestion pricing analysis.",
            "nodes": [nodes_payload[0]],
        },
    )
    assert res_pruned.is_error is False
    assert store.load_writing_sheet_guides() == {
        "impacts": "List-form guide for impacts grounded in @S1.",
    }

    res_text_alias = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": "URB7010-1",
            "thesis_or_purpose": "Focused congestion pricing analysis.",
            "nodes": [nodes_payload[0]],
            "section_guides": [
                {"section_id": "impacts", "text": "Text-alias impacts guide (@S1)."}
            ],
        },
    )
    assert res_text_alias.is_error is False
    assert store.load_writing_sheet_guides() == {"impacts": "Text-alias impacts guide (@S1)."}

    res_cleared = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": "URB7010-1",
            "thesis_or_purpose": "Focused congestion pricing analysis.",
            "nodes": [nodes_payload[0]],
            "section_guides": {},
        },
    )
    assert res_cleared.is_error is False
    assert store.load_writing_sheet_guides() == {}


def test_older_essay_without_saved_guides_synthesizes_plan_and_evidence_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, seq_folder = _seed_project("URB7010-1", approve_plan=True)
    assert store.load_writing_sheet_guides() == {}

    db_file = seq_folder / SEQUENCE_DB_NAME
    before_bytes = db_file.read_bytes()

    loaded = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert loaded.is_error is False
    assert loaded.structured_content is not None
    assert db_file.read_bytes() == before_bytes

    points = loaded.structured_content["data"]["points"]
    assert points
    impacts = next(pt for pt in points if pt["section_id"] == "impacts")
    assert impacts["guide_is_fallback"] is True
    assert impacts["goal"] in impacts["guide_paragraph"]
    assert "twelve percent" in impacts["guide_paragraph"].lower()
    assert "Smith (2023" in impacts["guide_paragraph"]

    from essay_writer.engine.ui_writing_sheet_guides import resolve_section_guide_paragraph

    assert resolve_section_guide_paragraph(
        section_id="empty", saved_guides={}, goal="", sources=()
    ) == ("", False)


def test_writing_sheet_create_persists_explicit_guides_and_uses_saved_guides_in_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    store, _seq_folder = _seed_project("URB7010-1", approve_plan=True)

    explicit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": "URB7010-1",
            "copy_to_documents": False,
            "sections": [
                {
                    "heading": "Impacts",
                    "goal": "Discuss congestion reduction.",
                    "guide_paragraph": "Peak tolls cut rush-hour congestion by 12 percent (@S1, p. 14).",
                },
                {
                    "heading": "Equity",
                    "goal": "Discuss rebate fairness.",
                    "draft_paragraph": "Rebates shield lower-income households from peak fares (@S2, p. 22).",
                },
            ],
        },
    )
    assert explicit.is_error is False
    assert explicit.structured_content is not None
    created_path = Path(explicit.structured_content["data"]["result"]["file_path"])
    assert created_path.is_file()

    assert store.load_writing_sheet_guides() == {
        "impacts": "Peak tolls cut rush-hour congestion by 12 percent (@S1, p. 14).",
        "equity": "Rebates shield lower-income households from peak fares (@S2, p. 22).",
    }

    loaded = dispatch_writer_tool(
        "essay_ui_writing_sheet", {"action": "load", "essay_id": "URB7010-1"}
    )
    assert loaded.is_error is False
    assert loaded.structured_content is not None
    pts = {pt["section_id"]: pt for pt in loaded.structured_content["data"]["points"]}
    assert pts["impacts"]["guide_paragraph"] == (
        "Peak tolls cut rush-hour congestion by 12 percent (@S1, p. 14)."
    )
    assert pts["impacts"]["guide_is_fallback"] is False
    assert pts["equity"]["guide_paragraph"] == (
        "Rebates shield lower-income households from peak fares (@S2, p. 22)."
    )
    assert pts["equity"]["guide_is_fallback"] is False

    default_res = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": "URB7010-1",
            "copy_to_documents": False,
        },
    )
    assert default_res.is_error is False
    assert default_res.structured_content is not None
    default_docx = Path(default_res.structured_content["data"]["result"]["file_path"])
    from essay_writer.word.docx_primitives import open_docx_safe

    doc_text = "\n".join(p.text for p in open_docx_safe(default_docx).paragraphs)
    assert "Peak tolls cut rush-hour congestion by 12 percent (@S1, p. 14)." in doc_text
    assert "Rebates shield lower-income households from peak fares (@S2, p. 22)." in doc_text


def test_build_writing_sheet_view_guide_paragraph_defaults_sanitization_and_bounds() -> None:
    legacy_payload = build_writing_sheet_view(
        active_essay_id="URB7010-1",
        plan_approved=True,
        points=(
            {
                "section_id": "sec_1",
                "heading": "Policy Impacts",
                "target_words": 400,
                "goal": "Explain peak toll outcomes.",
                "sources": [],
                "note_text": "",
            },
        ),
    )
    legacy_pt = legacy_payload.points[0]
    assert legacy_pt.guide_paragraph == ""
    assert legacy_pt.guide_is_fallback is False
    legacy_dict = legacy_pt.to_dict()
    assert legacy_dict["guide_paragraph"] == ""
    assert legacy_dict["guide_is_fallback"] is False

    sanitized_payload = build_writing_sheet_view(
        active_essay_id="URB7010-1",
        plan_approved=True,
        points=(
            WritingSheetPoint(
                section_id="sec_2",
                heading="Equity",
                target_words=400,
                goal="Assess commuter equity.",
                sources=(),
                note_text="",
                word_count=0,
                guide_paragraph="First\x00 paragraph\u202e from sequence.db.\n\nSecond paragraph "
                + ("w" * 4_500),
                guide_is_fallback=True,
            ),
        ),
    )
    pt2 = sanitized_payload.points[0]
    assert pt2.guide_is_fallback is True
    assert "\x00" not in pt2.guide_paragraph
    assert "\u202e" not in pt2.guide_paragraph
    assert "sequence.db" not in pt2.guide_paragraph
    assert "\n\n" in pt2.guide_paragraph
    assert len(pt2.guide_paragraph) <= 4_000


def test_writing_sheet_guide_paragraph_and_similarity_hint_ui(tmp_path: Path) -> None:
    import re
    import shutil
    import subprocess

    from essay_ui import load_sources_html

    repo = Path(__file__).resolve().parents[1]
    html = load_sources_html(env={})
    style_match = re.search(r"(?is)<style>(.*?)</style>", html)
    assert style_match is not None
    css = style_match.group(1)
    for selector in (
        ".ws-intro-hint",
        ".ws-guide-block",
        ".ws-guide-label",
        ".ws-note-prompt",
        ".ws-similarity-hint",
    ):
        assert selector in css, f"Missing Writing Sheet Slice 2 CSS selector: {selector}"

    decoded_html = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)),
        html,
    )
    for expected_copy in (
        "Guide paragraph (following your plan)",
        "Plan guide (from your approved plan)",
        "Rewrite in your own words (rough wording is fine — citations are formatted for you)",
        "Very close to the guide paragraph — try rephrasing in your own words so it sounds naturally like you.",
        "參考段落（按大綱擬定）",
        "参考段落（按大纲拟定）",
    ):
        assert expected_copy in decoded_html, f"Missing Writing Sheet Slice 2 copy: {expected_copy}"

    node_bin = shutil.which("node")
    esbuild_dir = repo / "ui" / "sources" / "node_modules" / "esbuild"
    if node_bin is None or not esbuild_dir.exists():
        return

    outdir = tmp_path / "ws_slice2_bundle"
    script = f"""
const assert = require("node:assert/strict");
const esbuild = require({str(esbuild_dir)!r});
esbuild.buildSync({{
  entryPoints: [
    {str(repo / "ui" / "sources" / "src" / "i18n.ts")!r},
    {str(repo / "ui" / "sources" / "src" / "writing_sheet.ts")!r},
  ],
  bundle: true,
  format: "cjs",
  platform: "node",
  outdir: {str(outdir)!r},
  outExtension: {{ ".js": ".cjs" }},
  logLevel: "silent",
}});
const ws = require({str(outdir / "writing_sheet.cjs")!r});

class FakeNode {{
  constructor(tag, text = "") {{
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this.textContent = text;
    this.children = [];
    this.attrs = new Map();
    this.dataset = {{}};
    this.listeners = new Map();
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.value = "";
    this.rows = 0;
    this.title = "";
    this.placeholder = "";
    this.htmlFor = "";
  }}
  appendChild(child) {{ this.children.push(child); return child; }}
  setAttribute(k, v) {{
    const sv = String(v);
    this.attrs.set(k, sv);
    if (k === "id") this.id = sv;
    if (k === "for") this.htmlFor = sv;
  }}
  getAttribute(k) {{
    if (k === "id" && this.id) return this.id;
    if (k === "for" && this.htmlFor) return this.htmlFor;
    return this.attrs.get(k) ?? null;
  }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  dispatch(type) {{
    for (const fn of this.listeners.get(type) || []) fn({{ type, target: this }});
  }}
  findAll(pred, acc = []) {{
    if (pred(this)) acc.push(this);
    for (const c of this.children) if (c instanceof FakeNode) c.findAll(pred, acc);
    return acc;
  }}
}}
global.document = {{
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (text) => new FakeNode("#text", text),
}};

const parsed = ws.parseWritingSheetPayload({{
  schema_version: 1,
  ui_language: "en",
  active_essay_id: "URB7010-1",
  essay_title: "Urban Policy",
  phase: "MICRO_SHEET_AND_DRAFTING",
  read_only: false,
  plan_approved: true,
  can_edit: true,
  writing_sheet_status: "pending",
  recommended_points: 2,
  target_words: 1200,
  has_draft: false,
  saved_note_count: 0,
  total_note_words: 0,
  empty_reason: null,
  points: [
    {{
      section_id: "sec-1",
      heading: "Cooling",
      heading_subtitle: "",
      target_words: 600,
      goal: "Fallback goal.",
      guide_paragraph: "First\\u202e para.\\n\\nSecond para (@S1, p. 12).",
      guide_is_fallback: false,
      sources: [],
      note_text: "",
      word_count: 0,
    }},
    {{
      section_id: "sec-2",
      heading: "Legacy",
      heading_subtitle: "",
      target_words: 600,
      goal: "Legacy goal only.",
      sources: [],
      note_text: "",
      word_count: 0,
    }},
  ],
}});
assert.ok(parsed);
assert.equal(parsed.points[0].guide_paragraph, "First para.\\n\\nSecond para (@S1, p. 12).");
assert.equal(parsed.points[0].guide_is_fallback, false);
assert.equal(parsed.points[1].guide_paragraph, "");
assert.equal(parsed.points[1].guide_is_fallback, false);

const enGuide =
  "Urban tree canopy expansion substantially lowers peak afternoon street temperatures along shaded commercial corridors (@S1, p. 12), while asphalt heat retention limits vegetation-only approaches.";
assert.equal(ws.isNearlyIdenticalToGuide(enGuide, enGuide), true);
assert.equal(
  ws.isNearlyIdenticalToGuide(
    "Urban tree canopy expansion substantially lowers peak afternoon street temperatures along shaded commercial corridors [@S1, p. 12], while asphalt heat retention limits vegetation-only approaches.",
    enGuide,
  ),
  true,
);
assert.equal(
  ws.isNearlyIdenticalToGuide(
    "Planting more trees along busy retail lanes clearly cools afternoon sidewalks, yet dark road surfaces stay warm at night so cities must combine green shade with reflective pavements.",
    enGuide,
  ),
  false,
);
assert.equal(
  ws.isNearlyIdenticalToGuide("Urban tree canopy expansion lowers peak temperatures.", enGuide),
  false,
);
assert.equal(
  ws.isNearlyIdenticalToGuide("Short guide copy here.", "Short guide copy here."),
  false,
);

const cjkGuide =
  "城市街道樹冠擴展能夠在下午高溫時段顯著降低商業主幹道的路面溫度（@S1, p. 12），但瀝青夜間蓄熱限制了單一植樹方案的降溫幅度。";
assert.equal(ws.isNearlyIdenticalToGuide(cjkGuide, cjkGuide), true);
assert.equal(
  ws.isNearlyIdenticalToGuide(
    "在繁忙街道種植更多樹木確實有助於緩和午後熱浪，不過夜間路面散熱緩慢，因此政策上仍需搭配冷路面與社區養護預算。",
    cjkGuide,
  ),
  false,
);

const renderPayload = {{
  ...parsed,
  points: [
    {{
      section_id: "sec-1",
      heading: "Cooling Measures",
      heading_subtitle: "",
      target_words: 600,
      goal: "Discuss urban cooling.",
      guide_paragraph: enGuide + "\\n\\nSecond paragraph on equitable maintenance budgets across lower-income wards.",
      guide_is_fallback: false,
      sources: [
        {{
          source_id: "S1",
          short_citation: "Smith (2024)",
          title: "Urban Cooling",
          page: "12",
          excerpt: "Cools streets.",
          summary: "",
        }},
      ],
      note_text: "",
      word_count: 0,
    }},
    {{
      section_id: "sec-2",
      heading: "Transit Policy",
      heading_subtitle: "",
      target_words: 600,
      goal: "Discuss rail corridors and car trips.",
      guide_paragraph: "Plan-derived fallback summary of rail corridors and car trips.",
      guide_is_fallback: true,
      sources: [],
      note_text: "",
      word_count: 0,
    }},
  ],
}};

const baseOpts = {{
  lang: "en",
  payload: renderPayload,
  draftNotes: new Map(),
  saveState: "idle",
  savedAtMs: null,
  isLoading: false,
  isBusy: false,
  canSendMessage: true,
  skipConfirmOpen: false,
  wordMenuOpen: false,
  createChevron: () => new FakeNode("svg"),
  onNoteInput: () => {{}},
  onRetrySave: () => {{}},
  onJumpToSource: () => {{}},
  onToggleWordMenu: () => {{}},
  onWordAction: () => {{}},
  onToggleSkipConfirm: () => {{}},
  onConfirmSkip: () => {{}},
  onSaveAndDraft: () => {{}},
}};

const rendered = ws.renderWritingSheetTab(baseOpts);
assert.equal(rendered.root.children[0].className, "ws-meta-bar");
assert.equal(rendered.root.children[1].className, "ws-intro-hint");
assert.ok(rendered.root.children[1].textContent.includes("Rewrite it in your own words"));

const sections = rendered.root.findAll((n) => n.className === "ws-point");
assert.equal(sections.length, 2);

const block1 = sections[0].findAll((n) => n.className === "ws-guide-block")[0];
assert.ok(block1);
assert.equal(
  block1.findAll((n) => n.className === "ws-guide-label")[0].textContent,
  "Guide paragraph (following your plan)",
);
const paras1 = block1.findAll((n) => n.className === "ws-point-goal");
assert.equal(paras1.length, 2);
assert.ok(paras1[1].textContent.includes("equitable maintenance budgets"));
assert.equal(block1.findAll((n) => n.className === "ws-source-links").length, 1);

const block2 = sections[1].findAll((n) => n.className === "ws-guide-block")[0];
assert.equal(
  block2.findAll((n) => n.className === "ws-guide-label")[0].textContent,
  "Plan guide (from your approved plan)",
);

const label1 = sections[0].findAll((n) => n.className === "ws-note-prompt")[0];
const ta1 = sections[0].findAll((n) => n.className === "ws-textarea")[0];
assert.ok(label1 && ta1);
assert.equal(label1.tagName, "LABEL");
assert.equal(ta1.id, "ws-note-0");
assert.equal(label1.getAttribute("for"), "ws-note-0");
assert.equal(ta1.placeholder, "Rewrite the guide paragraph above in your own words…");
assert.equal(ta1.getAttribute("aria-label"), "Notes for Cooling Measures");

const hint1 = sections[0].findAll((n) => n.className === "ws-similarity-hint")[0];
assert.ok(hint1);
assert.equal(hint1.getAttribute("role"), "status");
assert.equal(hint1.getAttribute("aria-live"), "polite");
assert.equal(hint1.hidden, true);

const saveBtn = rendered.root.findAll((n) => n.className === "btn btn-primary")[0];
assert.equal(saveBtn.disabled, false);

ta1.value = enGuide;
ta1.dispatch("input");
assert.equal(hint1.hidden, false);
assert.equal(saveBtn.disabled, false);

ta1.value = "My own view is that street trees cool retail lanes while cool pavements tackle nighttime heat.";
ta1.dispatch("input");
assert.equal(hint1.hidden, true);

const roRendered = ws.renderWritingSheetTab({{
  ...baseOpts,
  payload: {{ ...renderPayload, read_only: true, can_edit: false }},
}});
assert.equal(roRendered.root.findAll((n) => n.className === "ws-intro-hint").length, 0);
assert.equal(roRendered.root.findAll((n) => n.className === "ws-note-prompt").length, 0);
assert.equal(roRendered.root.findAll((n) => n.className === "ws-similarity-hint").length, 0);
assert.equal(roRendered.root.findAll((n) => n.className === "ws-guide-block").length, 2);
const roTa = roRendered.root.findAll((n) => n.className === "ws-textarea")[0];
assert.equal(roTa.disabled, true);
assert.equal(roTa.getAttribute("aria-label"), "Notes for Cooling Measures");
"""
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Slice 2 Node WS check failed:\n{proc.stderr}\n{proc.stdout}"
