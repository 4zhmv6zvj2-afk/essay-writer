"""TDD regression tests for Live E2E Run #2 real-PDF & UX polish items."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import setup_workspace, write_standard_pdf

from essay_writer.citations.cite_open import open_for_citation
from essay_writer.citations.pdf_folio_verify import printed_numbers as _printed_numbers
from essay_writer.diagnostics.vnext_health import vnext_essay_health
from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown, quote_appears_in_text
from essay_writer.domain.stylometry import audit_stylometry, standard_profile
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.evidence_verify import inspect_downloaded_source, verify_and_open_evidence
from essay_writer.engine.fsm import (
    Phase,
    commit_section,
    compute_phase,
    resume_status,
    skip_micro_writing_sheet,
)
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_SPECS,
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _make_seq(
    root: Path, module: str = "URB9020", number: int = 1
) -> tuple[str, Path, SequenceStore]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    return seq_id, folder, SequenceStore(seq_id)


def _seed_approved_reviewed_sequence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "URB9020",
    number: int = 1,
) -> tuple[str, Path, SequenceStore]:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module=module, number=number)

    write_standard_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "Sustainability 2023, 15, 2086 7 of 21",
                "Urban Congestion Pricing in Practice",
                "Peak cordon tolls lowered central car volume across three months.",
            ],
            [
                "Sustainability 2023, 15, 2086 8 of 21",
                "Targeted bus funding improves commuter equity across outer boroughs.",
            ],
        ],
    )
    contract = AssignmentContract(
        brief_sha256="b" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban congestion pricing and transit equity.",
        word_band=WordBand(min_words=10, max_words=500, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Critical Analysis",
                weight_percent=50.0,
                top_band_description="Sustained critical evaluation of empirical evidence.",
            ),
            RubricRow(
                criterion="Academic Writing",
                weight_percent=50.0,
                top_band_description="Clear structure and accurate Harvard referencing.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, A.",),
                year="2023",
                locator="sources/smith-2023.pdf",
                printed_pages=("7", "8"),
                quotes=("Peak cordon tolls lowered central car volume across three months.",),
                key_findings=("Peak cordon tolls lowered central car volume.",),
            ),
        )
    )
    verified = verify_and_open_evidence(seq_id, catalog, base_dir=folder)
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Cordon pricing paired with bus investment improves urban mobility.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Cordon tolls lower central traffic and fund buses.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="7"),),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")

    commit_section(
        store,
        "sec-intro",
        "Introduction",
        (
            "Peak cordon pricing cuts central car traffic and supports faster local buses "
            "for outer-borough commuters across the metro region [@S1, p. 7]. "
            "Dedicated bus revenue reduces daily travel gaps across lower-income corridors [@S1, p. 8]."
        ),
    )
    return seq_id, folder, store


# ---------------------------------------------------------------------------
# 1. Real Journal PDF Page Numbers & Line-Numbered Preprint Quote Matching
# ---------------------------------------------------------------------------


def test_mdpi_n_of_m_headers_extracted_and_chart_ticks_ignored(tmp_path: Path) -> None:
    """MDPI 'N of M' headers yield real printed pages and ignore figure axis numbers."""
    pages = [
        # Page 1: MDPI single-space running header + spurious chart axis ticks in body
        (
            "Sustainability 2023, 15, 2086 7 of 21\n"
            "Figure 3 shows daily trip counts across corridors.\n"
            "0\n5\n10\n15\n20\n"
            "Transit ridership rose steadily after peak pricing."
        ),
        # Page 2: Standalone 'N of M' footer + body table numbers
        ("Remote Sensing Analysis\nSample counts by zone:\n12\n24\n36\n8 of 21"),
        # Page 3: Explicit 'Page N of M' footer
        ("Discussion of mobility equity outcomes.\n0\n100\nPage 9 of 21"),
    ]
    assert _printed_numbers(pages, None) == ("7", "8", "9")

    # End-to-end on a real generated PDF via open_for_citation
    pdf_path = write_standard_pdf(
        tmp_path,
        "mdpi-sustainability.pdf",
        [
            [
                "Sustainability 2023, 15, 2086 7 of 21",
                "0",
                "5",
                "10",
                "15",
                "20",
                "Transit ridership rose steadily after peak pricing.",
            ],
            [
                "Sensors 2024, 24, 1234 8 of 21",
                "Figure axis ticks 0 and 10 should not become pages.",
                "0",
                "10",
            ],
        ],
    )
    opened = open_for_citation(pdf_path)
    assert opened.printed_pages == ("7", "8")


def test_mdpi_n_of_m_negative_guards_and_margin_line_numbers_ignored() -> None:
    """Invalid N of M bounds, body prose '3 of 5', and margin line numbers are never pages."""
    # Negative guards on N of M bounds and body prose
    invalid_pages = [
        "Sustainability 2023, 15, 2086 22 of 21\nBody text.",  # N > M
        "Sustainability 2023, 15, 2086 1 of 1\nBody text.",  # M < 2
        "Sustainability 2023, 15, 2086 0 of 12\nBody text.",  # N < 1
        "We surveyed 3 of 5\nBody prose continues here.",  # lowercase prose before N of M
    ]
    assert _printed_numbers(invalid_pages, None) == ()

    # Line-numbered Elsevier / Scholaris accepted manuscript WITHOUT printed page numbers
    line_numbered_no_page = [
        "\n".join(
            [
                "1\tEquity objectives are rarely defined",
                "2\tin metropolitan transport plans",
                "3\tacross North America.",
                "4\tPlanners emphasize ridership totals",
                "5\tmore often than distributional access.",
            ]
        )
    ]
    assert _printed_numbers(line_numbered_no_page, None) == ()

    # Line-numbered preprint WITH a genuine printed page footer
    line_numbered_with_footer = [
        "\n".join(
            [
                "1\tEquity objectives are rarely defined",
                "2\tin metropolitan transport plans",
                "3\tacross North America.",
                "4\tPlanners emphasize ridership totals",
                "5\tmore often than distributional access.",
                "Page 4 of 18",
            ]
        )
    ]
    assert _printed_numbers(line_numbered_with_footer, None) == ("4",)


def test_quote_appears_in_text_line_numbered_preprint_positive_and_negative() -> None:
    """Multi-line quotes match tab-delimited margin line numbers without weakening number checks."""
    preprint_text = (
        "1\tEquity objectives are rarely defined\n"
        "2\tin metropolitan transport plans\n"
        "3\tacross North America.\n"
        "4\tOnly 3 cities adopted full cordon pricing\n"
        "5\tduring the review period."
    )
    # Positive: multi-line verbatim quote interrupted by '\n2\t' and '\n3\t'
    assert quote_appears_in_text(
        "Equity objectives are rarely defined in metropolitan transport plans across North America.",
        preprint_text,
    )
    # Positive: ellipsis quote spanning line-numbered lines
    assert quote_appears_in_text(
        "Equity objectives are rarely defined [...] across North America.",
        preprint_text,
    )
    # Positive: genuine number preserved inside line-numbered prose
    assert quote_appears_in_text(
        "Only 3 cities adopted full cordon pricing during the review period.",
        preprint_text,
    )

    # Negative: altered number MUST still fail
    assert not quote_appears_in_text(
        "Only 4 cities adopted full cordon pricing during the review period.",
        preprint_text,
    )
    # Negative: fabricated quote MUST still fail
    assert not quote_appears_in_text(
        "Equity objectives are always enforced in European transport plans.",
        preprint_text,
    )
    # Negative: ordinary prose numbers followed by a space (not tab) MUST NOT be stripped!
    ordinary_prose = "In 2023\n3 cities adopted road pricing."
    assert not quote_appears_in_text("In 2023 cities adopted road pricing.", ordinary_prose)
    assert not quote_appears_in_text("4 cities adopted road pricing.", ordinary_prose)


# ---------------------------------------------------------------------------
# 2. Post-Compile COMPLETE Phase on resume & Automatic Invalidation on Edit
# ---------------------------------------------------------------------------


def test_post_compile_complete_phase_on_resume_and_invalidation_on_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, _folder, store = _seed_approved_reviewed_sequence(tmp_path, monkeypatch)

    ctx = inspect_for_review(seq_id)
    verdict = build_review_verdict(ctx, passed=True)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(verdict.ir_sha256, actor="student")

    # Before compile: phase is COMPILE
    assert compute_phase(store) is Phase.COMPILE
    pre_snap = resume_status(store)
    assert pre_snap.current_phase is Phase.COMPILE
    assert pre_snap.draft_status == "approved_for_compile"

    # After compile: phase is COMPLETE, COMPILE is in completed_phases, draft_status is compiled,
    # and the completed version is automatically archived read-only.
    compiled = compile_deliverables(seq_id, store=store)
    assert store.is_compiled_for(compiled.ir_sha256) is True
    assert store.is_version_archived() is True
    assert compute_phase(store) is Phase.COMPLETE

    post_snap = resume_status(store)
    assert post_snap.current_phase is Phase.COMPLETE
    assert post_snap.version_archived is True
    assert Phase.COMPILE in post_snap.completed_phases
    assert post_snap.draft_status == "compiled"
    assert post_snap.compiled_deliverables.get("docx_path") == str(compiled.docx_path)
    assert "compiled" in post_snap.next_action_summary.casefold()
    assert "archived" in post_snap.next_action_summary.casefold()
    assert "when ready" not in post_snap.next_action_summary.casefold()

    # Via MCP essay_project(action="resume"): returns COMPLETE phase, compiled draft_status, deliverables
    res_resume = dispatch_writer_tool("essay_project", {"action": "resume", "essay_id": seq_id})
    sc_resume = res_resume.structured_content
    assert sc_resume is not None
    assert sc_resume["ok"] is True
    assert sc_resume["phase"] == "COMPLETE"
    assert sc_resume["draft_status"] == "compiled"
    assert sc_resume["version_archived"] is True
    resume_data = sc_resume["data"]["resume"]
    assert resume_data["current_phase"] == "COMPLETE"
    assert resume_data["version_archived"] is True
    assert "COMPILE" in resume_data["completed_phases"]
    assert resume_data["compiled_deliverables"]["docx_path"] == str(compiled.docx_path)

    # Direct MCP commit_section on compiled/archived Version 1 MUST be refused (version-archived-readonly)
    # and Version 1 stays COMPLETE & archived!
    refused_edit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-intro",
            "heading": "Introduction",
            "body_markdown": (
                "Peak cordon pricing cuts central car traffic and supports faster local buses "
                "for outer-borough commuters across the wider metro region [@S1, p. 7]."
            ),
        },
    )
    assert refused_edit.is_error is True
    assert refused_edit.structured_content is not None
    assert refused_edit.structured_content["error_code"] == "version-archived-readonly"
    assert store.is_version_archived() is True
    assert compute_phase(store) is Phase.COMPLETE

    # Low-level save_manuscript invalidation still clears compiled/approval flags on an unarchived store.
    from essay_writer.engine.roll_forward import roll_forward_sequence

    rolled = roll_forward_sequence(seq_id, target_stage=4)
    v2_id = rolled["essay_id"]
    v2_store = SequenceStore(v2_id)
    v2_ctx = inspect_for_review(v2_id)
    v2_verdict = build_review_verdict(v2_ctx, passed=True)
    record_review_verdict(v2_id, v2_verdict)
    v2_store.approve_draft_for_compile(v2_verdict.ir_sha256, actor="student")
    v2_store.record_compiled(v2_verdict.ir_sha256, deliverables={"docx_path": "URB9020-final.docx"})
    assert compute_phase(v2_store) is Phase.COMPLETE
    commit_section(
        v2_store,
        "sec-intro",
        "Introduction",
        (
            "Peak cordon pricing cuts central car traffic and supports faster local buses "
            "for outer-borough commuters across the wider metro region [@S1, p. 7]. "
            "Dedicated bus revenue reduces daily travel gaps across lower-income corridors [@S1, p. 8]."
        ),
    )
    assert v2_store.is_compiled_for() is False
    assert v2_store.is_draft_approved_for_compile() is False
    assert compute_phase(v2_store) is Phase.VERIFY_AND_REVISE
    after_edit_snap = resume_status(v2_store)
    assert after_edit_snap.current_phase is Phase.VERIFY_AND_REVISE
    assert Phase.COMPILE not in after_edit_snap.completed_phases
    assert after_edit_snap.draft_status == "draft_awaiting_review"
    assert dict(after_edit_snap.compiled_deliverables) == {}


# ---------------------------------------------------------------------------
# 3. essay_review(action="record_verdict") Preserves Plain-Text craft_findings & Rubric Assessments
# ---------------------------------------------------------------------------


def test_record_verdict_preserves_plain_text_craft_findings_and_rubric_assessments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, _folder, store = _seed_approved_reviewed_sequence(
        tmp_path, monkeypatch, module="URB9021"
    )

    ms_craft = store.load_latest_manuscript()
    assert ms_craft is not None
    # Reviewer passes plain-English string craft_findings + full GateFinding dict + rubric assessment fields
    res = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_craft.ir_sha256,
            "passed": True,
            "craft_findings": [
                "Paragraph 2 could tighten its transition.",
                {
                    "code": "review-clarity",
                    "severity": "advisory",
                    "gate_group": "stylometry",
                    "section_id": "sec-intro",
                    "message": "Clarify the timeframe of bus funding rollout.",
                },
            ],
            "rubric_rows": [
                {
                    "criterion": "Critical Analysis",
                    "band": "Distinction (75%)",
                    "status": "met",
                    "evidence": "Connects cordon traffic reduction directly to bus equity.",
                    "feedback": "Strong analytical focus.",
                },
                {
                    "criterion": "Academic Writing",
                    "weight_percent": 50,
                    "top_band_description": "Clear structure and accurate referencing.",
                    "band": "Distinction",
                    "status": "met",
                },
            ],
            "examiner_summary": "Both criteria are met with one optional transition tweak.",
        },
    )
    sc = res.structured_content
    assert sc is not None
    assert sc["ok"] is True
    verdict_data = sc["data"]["verdict"]
    assert verdict_data["passed"] is True

    # Plain-text craft finding was preserved (not silently dropped!)
    messages = [f["message"] for f in verdict_data["craft_findings"]]
    assert "Paragraph 2 could tighten its transition." in messages
    assert "Clarify the timeframe of bus funding rollout." in messages
    plain_finding = next(
        f
        for f in verdict_data["craft_findings"]
        if f["message"] == "Paragraph 2 could tighten its transition."
    )
    assert plain_finding["code"] == "review-craft"
    assert plain_finding["severity"] == "advisory"

    # Rubric assessments (band, status, evidence, feedback) preserved without breaking RubricRow
    rows_by_crit = {row["criterion"]: row for row in verdict_data["rubric_rows"]}
    assert "Critical Analysis" in rows_by_crit
    crit_row = rows_by_crit["Critical Analysis"]
    assert crit_row["weight_percent"] == 50.0  # Filled from contract rubric!
    assert "Distinction (75%)" in crit_row["top_band_description"]
    assert "met" in crit_row["top_band_description"]
    assert "Connects cordon traffic reduction" in crit_row["top_band_description"]
    assert "Strong analytical focus." in crit_row["top_band_description"]

    writing_row = rows_by_crit["Academic Writing"]
    assert "Clear structure and accurate referencing." in writing_row["top_band_description"]
    assert "Distinction" in writing_row["top_band_description"]

    # Negative test: unsupported non-empty entry type in craft_findings raises clear error (never silent drop)
    bad_res = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_craft.ir_sha256,
            "passed": True,
            "examiner_summary": "Invalid craft finding input test.",
            "craft_findings": [12345],
        },
    )
    bad_sc = bad_res.structured_content
    assert bad_sc is not None
    assert bad_sc["ok"] is False

    # REVIEWER_TOOL_SPECS documents craft_findings and rubric_rows item schemas
    reviewer_spec = REVIEWER_TOOL_SPECS[0]
    props = reviewer_spec.input_schema["properties"]
    assert "items" in props["craft_findings"]
    assert "items" in props["rubric_rows"]
    rubric_props = props["rubric_rows"]["items"]["properties"]
    for key in ("criterion", "band", "status", "evidence", "feedback"):
        assert key in rubric_props

    # Findings docx renders the preserved craft findings and rubric assessments cleanly
    store.approve_draft_for_compile(verdict_data["ir_sha256"], actor="student")
    compiled = compile_deliverables(seq_id, store=store)
    findings_text = "\n".join(p.text for p in Document(str(compiled.findings_path)).paragraphs)
    assert "Paragraph 2 could tighten its transition." in findings_text
    assert "Distinction (75%)" in findings_text


# ---------------------------------------------------------------------------
# 4. Grok's Plain-English Stylometry Wording
# ---------------------------------------------------------------------------


def test_stylometry_crutches_plain_english_wording() -> None:
    """Message uses plain English while preserving internal gate code stylometry-rlhf-crutches."""
    from essay_writer.domain.ir import ManuscriptIR

    sec = parse_section_markdown(
        "sec-1",
        "Analysis",
        (
            "Furthermore, it is pivotal to delve into the intricate tapestry of urban transit. "
            "Moreover, this is not merely a cost issue, but a profound paradigm shift."
        ),
    )
    manuscript = ManuscriptIR(
        sequence_id="URB9022-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Transit",
        sections=(sec,),
    )
    findings = audit_stylometry(manuscript, standard_profile())
    crutch_findings = [f for f in findings if f.code == "stylometry-rlhf-crutches"]
    assert crutch_findings, "Expected stylometry-rlhf-crutches finding"
    msg = crutch_findings[0].message
    assert msg.startswith("Overused stock transition phrases detected outside direct quotes:")
    assert "RLHF" not in msg


# ---------------------------------------------------------------------------
# 5. Quick Run #2 Friction Cleanups
# ---------------------------------------------------------------------------


def test_cover_spec_required_fields_dict_coercion_positive_and_negative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _make_seq(root, module="URB9023", number=1)

    # Positive 1: dict inside contract.cover_spec.required_fields populates both required_fields and field_values
    res = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "contract": {
                "brief_sha256": "c" * 64,
                "genre": "essay",
                "question": "Assess transit policy.",
                "word_band": {"min_words": 500, "max_words": 1500, "target_words": 1000},
                "cover_spec": {
                    "required_fields": {
                        "module": "TEST9901 Urban Mobility",
                        "tutor": "Dr. Morgan",
                    },
                    "field_values": {
                        "tutor": "Prof. Explicit Override",
                    },
                },
                "required_headings": ["Introduction"],
                "rubric_criteria": [],
                "gather_floor": 2,
            },
        },
    )
    sc = res.structured_content
    assert sc is not None
    assert sc["ok"] is True
    saved = store.load_contract()
    assert saved is not None
    assert saved.cover_spec.required_fields == ("module", "tutor")
    fv = dict(saved.cover_spec.field_values)
    assert fv["module"] == "TEST9901 Urban Mobility"
    # Explicit field_values MUST NOT be overwritten by required_fields dict value
    assert fv["tutor"] == "Prof. Explicit Override"

    # Positive 2: top-level cover_spec dict in flat args also works
    res2 = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Assess transit policy flat.",
            "cover_spec": {
                "required_fields": {"module": "TEST9902", "tutor": "Dr. Taylor"},
            },
        },
    )
    assert res2.structured_content is not None
    assert res2.structured_content["ok"] is True
    saved2 = store.load_contract()
    assert saved2 is not None
    assert saved2.cover_spec.required_fields == ("module", "tutor")
    assert dict(saved2.cover_spec.field_values) == {
        "module": "TEST9902",
        "tutor": "Dr. Taylor",
    }

    # Negative: non-string junk value or empty key in required_fields dict rejected
    bad_val = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Bad cover value.",
            "cover_spec": {
                "required_fields": {"module": ["not-a-string"]},
            },
        },
    )
    assert bad_val.structured_content is not None
    assert bad_val.structured_content["ok"] is False

    bad_key = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Bad cover key.",
            "cover_spec": {
                "required_fields": {"": "TEST9902"},
            },
        },
    )
    assert bad_key.structured_content is not None
    assert bad_key.structured_content["ok"] is False


def test_save_evidence_ergonomic_year_int_and_findings_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module="URB9024", number=1)
    write_standard_pdf(
        folder,
        "sources/paper.pdf",
        [["12", "Congestion tolls cut central peak traffic."]],
    )

    res_alias = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Transit Study",
                    "authors": ["Smith, A."],
                    "year": 2023,
                    "locator": "sources/paper.pdf",
                    "printed_pages": ["12"],
                    "findings": ["Congestion tolls cut peak traffic."],
                }
            ],
        },
    )
    assert res_alias.is_error is True
    assert res_alias.structured_content is not None
    assert res_alias.structured_content["error_code"] == "invalid-input"

    res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Transit Study",
                    "authors": ["Smith, A."],
                    "year": 2023,
                    "locator": "sources/paper.pdf",
                    "printed_pages": ["12"],
                    "key_findings": ["Congestion tolls cut peak traffic."],
                }
            ],
        },
    )
    sc = res.structured_content
    assert sc is not None
    assert sc["ok"] is True
    saved = store.load_evidence()
    assert saved is not None
    rec = saved.by_id("S1")
    assert rec.year == "2023"
    assert rec.key_findings == ("Congestion tolls cut peak traffic.",)

    # Negative: boolean year and non-year integer junk MUST be rejected
    for bad_year in (True, False, 42, -2023, 999999):
        bad_res = dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Transit Study",
                        "authors": ["Smith, A."],
                        "year": bad_year,
                        "locator": "sources/paper.pdf",
                        "printed_pages": ["12"],
                    }
                ],
            },
        )
        assert bad_res.structured_content is not None
        assert bad_res.structured_content["ok"] is False, f"Expected failure for year={bad_year!r}"


def test_health_ferry_tip_references_support_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    health = vnext_essay_health()
    tip = health["ferry_tip"]
    assert "essay_system" in tip
    assert "support_bundle" in tip
    assert "essay_debug_export" not in tip


def test_writing_sheet_create_optional_copy_to_documents_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    seq_id, _folder, _store = _make_seq(root, module="URB9025", number=1)

    called_copy: list[Any] = []
    import essay_writer.word.writing_sheet as ws_mod

    orig_copy = ws_mod.copy_deliverable_to_mac

    def _spy_copy(*args: Any, **kwargs: Any) -> dict[str, Any]:
        called_copy.append((args, kwargs))
        return orig_copy(*args, **kwargs)

    monkeypatch.setattr(ws_mod, "copy_deliverable_to_mac", _spy_copy)

    res_no_copy = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": seq_id,
            "word_target": 1500,
            "copy_to_documents": False,
        },
    )
    sc_no = res_no_copy.structured_content
    assert sc_no is not None
    assert sc_no["ok"] is True
    assert called_copy == []
    assert sc_no["data"]["result"]["mac_copy"]["copied"] is False

    # Default (copy_to_documents omitted -> True) still copies to Documents as before
    res_default = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": seq_id,
            "word_target": 1500,
        },
    )
    sc_yes = res_default.structured_content
    assert sc_yes is not None
    assert sc_yes["ok"] is True
    assert len(called_copy) == 1


def test_evidence_verify_error_grammar_no_duplicated_file_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, _store = _make_seq(root, module="URB9026", number=1)

    with pytest.raises(ValueError) as exc_traversal:
        inspect_downloaded_source(seq_id, "../outside.pdf", base_dir=folder)
    msg_traversal = str(exc_traversal.value)
    assert "The requested file path cannot escape" in msg_traversal
    assert "file file" not in msg_traversal

    with pytest.raises(ValueError) as exc_hidden:
        inspect_downloaded_source(seq_id, ".secret.pdf", base_dir=folder)
    msg_hidden = str(exc_hidden.value)
    assert "The requested file path cannot reference hidden" in msg_hidden
    assert "file file" not in msg_hidden
