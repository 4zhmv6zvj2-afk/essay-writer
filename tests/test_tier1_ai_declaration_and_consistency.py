"""Tests for Tier 1 PR 1: University AI-Use Declaration, mechanical consistency advisories, and trim_check."""

from __future__ import annotations

import time
import zipfile
from pathlib import Path

import docx
import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_writer.domain.ai_declaration import build_ai_use_declaration
from essay_writer.domain.consistency import (
    UNIVERSAL_ACRONYM_WHITELIST,
    audit_mechanical_consistency,
    check_citation_safe_trim,
)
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
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import apply_micro_writing_sheet, commit_section
from essay_writer.engine.gates import run_unified_gates
from essay_writer.mcp.schemas import WRITER_TOOL_SPECS
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _make_manuscript(
    sections: list[tuple[str, str, str]],
    *,
    title: str = "Urban Congestion Pricing Evaluation",
    sequence_id: str = "URB8100-1",
) -> ManuscriptIR:
    parsed = tuple(
        parse_section_markdown(sec_id, heading, body) for sec_id, heading, body in sections
    )
    return ManuscriptIR(
        sequence_id=sequence_id,
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title=title,
        sections=parsed,
    )


def _seed_ready_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "URB8100",
    number: int = 1,
) -> tuple[str, Path, SequenceStore]:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak private car traffic fell 18 percent in the inner charging zone during weekday mornings.",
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
                    "Targeted bus fare rebates offset most regressive costs for low-income workers.",
                ],
            ]
        )
    )

    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing reduce emissions fairly?",
        word_band=WordBand(min_words=20, max_words=1500, target_words=600),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(("Module", module), ("Title", "Urban Congestion Pricing")),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=100.0,
                top_band_description="Weighs empirical evidence clearly.",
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
                        "Targeted bus fare rebates offset most regressive costs for low-income workers.",
                    ),
                    quotes=(
                        "Targeted bus fare rebates offset most regressive costs for low-income workers.",
                    ),
                    journal="Journal of Transport Geography",
                    volume="114",
                    issue="1",
                    pages="5",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Cordon charges cut peak car traffic when paired with targeted bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Road pricing lowers weekday peak car volume.",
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
                claim_text="Bus rebates cushion lower-income commuters from cordon fees.",
                rhetorical_move="counter_evidence",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S2",
                        page="5",
                        quote_or_fact="Targeted bus fare rebates offset most regressive costs.",
                    ),
                ),
            ),
        ),
    )
    store.save_claim_graph(graph, actor="assistant")
    store.approve_plan(actor="student")

    apply_micro_writing_sheet(
        store,
        (
            StudentSeedNote(
                note_id="sec-1.note-1",
                section_id="sec-1",
                kind="rough_sentence",
                raw_text="Inner-city pricing cuts weekday rush traffic quickly.",
                citation_ids=("S1",),
            ),
            StudentSeedNote(
                note_id="sec-2.note-1",
                section_id="sec-2",
                kind="rough_sentence",
                raw_text="Rebates protect rural workers who lack rail links.",
                citation_ids=("S2",),
            ),
        ),
        actor="student",
    )

    commit_section(
        store,
        "sec-1",
        "Introduction",
        (
            "Inner-city pricing cuts weekday rush traffic quickly across the charging zone. Evidence confirms that "
            '"Peak private car traffic fell 18 percent in the inner charging zone during weekday mornings" '
            "[@S1, p. 12]. Bus corridors also gained speed across central routes [@S1, p. 13]."
        ),
        actor="assistant",
        title="Urban Congestion Pricing",
    )
    commit_section(
        store,
        "sec-2",
        "Equity Analysis",
        (
            "Rebates protect rural workers who lack rail links when cordon charges start. Studies show that "
            '"Targeted bus fare rebates offset most regressive costs for low-income workers" '
            "[@S2, p. 5]. Pairing charges with transit discounts therefore balances climate and equity aims [@S1, p. 12; @S2, p. 5]."
        ),
        actor="assistant",
    )
    return seq_id, folder, store


# ---------------------------------------------------------------------------
# Feature 1 — University AI-Use Declaration (Chat Only, NEVER in Word File!)
# ---------------------------------------------------------------------------


def test_build_ai_use_declaration_produces_plain_statement_and_structured_facts() -> None:
    decl = build_ai_use_declaration(
        essay_id="URB8100-1",
        question="Does urban congestion pricing reduce emissions fairly?",
        genre="reflective_diary",
        body_words=1450,
        verified_source_count=6,
        cited_source_count=5,
        student_seed_count=3,
        provenance_events=[
            {"event_type": "contract_saved"},
            {"event_type": "evidence_saved"},
            {"event_type": "plan_approved"},
            {"event_type": "writing_sheet_imported"},
            {"event_type": "manuscript_saved"},
            {"event_type": "review_verdict_saved"},
            {"event_type": "draft_approved_for_compile"},
            {"event_type": "compiled"},
        ],
        review_passed=True,
        student_approved=True,
    )

    stmt = decl["statement"]
    assert "Essay Writer" in stmt
    assert "reflective diary" in stmt
    assert "1450 words" in stmt
    assert "6 verified PDFs, 5 cited" in stmt
    assert "zero unverified citations were exported" in stmt
    assert "3 points" in stmt
    assert "reviewed and approved" in stmt
    assert "full scholarly responsibility" in stmt
    # No internal jargon or hashes leak into student copy-paste text.
    for forbidden in ("ir_sha256", "ManuscriptIR", "sequence.db", "EQR", "SHA-256"):
        assert forbidden not in stmt

    assert decl["opened_pdf_count"] == 6
    assert decl["cited_source_count"] == 5
    assert decl["student_voice_notes_used"] == 3
    assert decl["unverified_citations_exported"] == 0
    assert "assignment_planning" in decl["stages_assisted"]
    assert "source_verification" in decl["stages_assisted"]
    assert "voice_anchoring" in decl["stages_assisted"]
    assert "formatting_and_compilation" in decl["stages_assisted"]
    assert decl["checkpoints_approved"] == [
        "plan_approved",
        "writing_sheet_imported",
        "independent_review_passed",
        "final_draft_approved",
    ]


def test_build_ai_use_declaration_handles_singular_counts_and_unapproved_state() -> None:
    decl = build_ai_use_declaration(
        essay_id="HIST101-1",
        question="Evaluate primary archival letters.",
        genre="report",
        body_words=1,
        verified_source_count=1,
        cited_source_count=1,
        student_seed_count=0,
        provenance_events=[],
        review_passed=False,
        student_approved=False,
    )
    assert "1 verified PDF, 1 cited" in decl["statement"]
    assert "report" in decl["statement"]
    assert "Final student review and approval remain required" in decl["statement"]
    assert "writing notes" not in decl["statement"]
    assert decl["checkpoints_approved"] == []


def test_compile_returns_ai_declaration_in_chat_and_never_writes_it_to_final_docx(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seq_id, _folder, store = _seed_ready_project(tmp_path, monkeypatch)

    ms_rev = store.load_latest_manuscript()
    assert ms_rev is not None
    # Seal independent review & approve draft via MCP tools.
    inspected = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected.is_error is False and inspected.structured_content is not None
    claim_notes = [
        {
            "section_id": t["section_id"],
            "sentence_id": t["sentence_id"],
            "source_id": t["source_id"],
            "essay_claim": "Cited claim reviewed against the opened source.",
            "source_says": "Checked against the opened source excerpt.",
            "severity": "supported",
        }
        for t in inspected.structured_content["data"]["required_disposition_targets"]
    ]
    rev = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_rev.ir_sha256,
            "passed": True,
            "examiner_summary": "Clear argument backed by opened transport studies.",
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "feedback": "Weighs the opened transport studies clearly.",
                }
            ],
            "claim_support_notes": claim_notes,
        },
    )
    assert rev.is_error is False

    approve = dispatch_writer_tool(
        "essay_compile",
        {"action": "approve_draft", "essay_id": seq_id},
    )
    assert approve.is_error is False

    compiled = dispatch_writer_tool(
        "essay_compile",
        {"action": "compile", "essay_id": seq_id},
    )
    assert compiled.is_error is False
    sc = compiled.structured_content
    assert sc is not None

    # Present in both tool JSON data and CompileResult deliverables dict + chat summary.
    decl = sc["data"]["ai_use_declaration"]
    assert isinstance(decl, dict)
    assert decl["opened_pdf_count"] == 2
    assert decl["cited_source_count"] == 2
    assert decl["student_voice_notes_used"] == 2
    assert "plan_approved" in decl["checkpoints_approved"]
    assert "independent_review_passed" in decl["checkpoints_approved"]
    assert "final_draft_approved" in decl["checkpoints_approved"]
    assert sc["data"]["deliverables"]["ai_use_declaration"] == decl
    assert "University AI-Use Declaration" in sc["summary"]
    assert decl["statement"] in sc["summary"]

    # HARD RULE: NEVER written into <module>-final.docx (body, headers, footers, or XML).
    docx_path = Path(sc["data"]["deliverables"]["docx_path"])
    assert docx_path.is_file()
    doc = docx.Document(str(docx_path))
    all_docx_text = "\n".join(p.text for p in doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                all_docx_text += "\n" + cell.text
    for section in doc.sections:
        for hf in (section.header, section.footer):
            for p in hf.paragraphs:
                all_docx_text += "\n" + p.text

    with zipfile.ZipFile(docx_path, "r") as zf:
        raw_xml = "\n".join(
            zf.read(name).decode("utf-8", errors="ignore")
            for name in zf.namelist()
            if name.endswith(".xml")
        )

    for forbidden_phrase in (
        "AI-Use",
        "Essay Writer",
        "scholarly responsibility",
        "unverified citations were exported",
        "verified PDFs",
    ):
        assert forbidden_phrase.casefold() not in all_docx_text.casefold()
        assert forbidden_phrase.casefold() not in raw_xml.casefold()

    # Also verify direct compile_deliverables returns CompileResult with ai_use_declaration on a fresh version.
    seq2_id, _folder2, store2 = _seed_ready_project(tmp_path, monkeypatch, module="URB8101")
    ms_rev2 = store2.load_latest_manuscript()
    assert ms_rev2 is not None
    inspected2 = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq2_id})
    assert inspected2.is_error is False and inspected2.structured_content is not None
    claim_notes2 = [
        {
            "section_id": t["section_id"],
            "sentence_id": t["sentence_id"],
            "source_id": t["source_id"],
            "essay_claim": "Cited claim reviewed against the opened source.",
            "source_says": "Checked against the opened source excerpt.",
            "severity": "supported",
        }
        for t in inspected2.structured_content["data"]["required_disposition_targets"]
    ]
    rev2 = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq2_id,
            "ir_sha256": ms_rev2.ir_sha256,
            "passed": True,
            "examiner_summary": "Well-evidenced draft.",
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "feedback": "Weighs the opened transport studies clearly.",
                }
            ],
            "claim_support_notes": claim_notes2,
        },
    )
    assert rev2.is_error is False
    ms2 = store2.load_latest_manuscript()
    assert ms2 is not None
    store2.approve_draft_for_compile(ms2.ir_sha256, actor="student")
    direct_res = compile_deliverables(seq2_id, store=store2)
    assert direct_res.ai_use_declaration is not None
    assert direct_res.ai_use_declaration["opened_pdf_count"] == 2
    assert direct_res.ai_use_declaration["cited_source_count"] == 2


# ---------------------------------------------------------------------------
# Feature 2 — Deterministic Mechanical Consistency Advisories (Zero-LLM)
# ---------------------------------------------------------------------------


def test_consistency_empty_manuscript_is_safe() -> None:
    empty_ir = _make_manuscript([])
    assert audit_mechanical_consistency(empty_ir) == []

    blank_sec_ir = _make_manuscript([("sec-1", "Introduction", "")])
    assert audit_mechanical_consistency(blank_sec_ir) == []


def test_consistency_spelling_flags_mixed_uk_us_and_ignores_quotes() -> None:
    consistent_uk = _make_manuscript(
        [
            (
                "sec-1",
                "Analysis",
                "We analyse organisational behaviour across the city centre programme.",
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(consistent_uk)
        if f.code == "consistency-spelling-mixed"
    ] == []

    consistent_us = _make_manuscript(
        [
            (
                "sec-1",
                "Analysis",
                "We analyze organizational behavior across the city center program using two statistical analyses.",
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(consistent_us)
        if f.code == "consistency-spelling-mixed"
    ] == []

    # US spellings ONLY inside direct quotes must be ignored when prose is UK.
    quoted_us = _make_manuscript(
        [
            (
                "sec-1",
                "Analysis",
                (
                    "We analyse organisational behaviour carefully. As one report wrote, "
                    '"organizational behavior and color modeling must prioritize defense" [@S1, p. 4]. '
                    "Curly quotes “utilize and summarize” are also ignored [@S1, p. 5]."
                ),
            )
        ]
    )
    assert [
        f for f in audit_mechanical_consistency(quoted_us) if f.code == "consistency-spelling-mixed"
    ] == []

    # Mixed UK + US in non-quoted prose emits an advisory listing both sides.
    mixed = _make_manuscript(
        [
            ("sec-1", "Intro", "We analyse organisational behaviour in this programme."),
            ("sec-2", "Body", "Later sections optimize color modeling and prioritize defense."),
        ]
    )
    findings = [
        f for f in audit_mechanical_consistency(mixed) if f.code == "consistency-spelling-mixed"
    ]
    assert len(findings) == 1
    f = findings[0]
    assert f.severity == "advisory"
    assert f.gate_group == "stylometry"
    assert f.section_id == "sec-2"
    assert "analyse" in f.message
    assert "optimize" in f.message


def test_consistency_hyphenation_flags_mixed_curated_and_general_and_ignores_quotes() -> None:
    consistent = _make_manuscript(
        [
            (
                "sec-1",
                "Body",
                "Long-term decision-making improves well-being through evidence-based policy-making.",
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(consistent)
        if f.code == "consistency-hyphenation-mixed"
    ] == []

    # Quoted opposite form must NOT trigger an advisory.
    quoted_only = _make_manuscript(
        [
            (
                "sec-1",
                "Body",
                'Our long-term strategy works, whereas Smith called it "long term drift" [@S1].',
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(quoted_only)
        if f.code == "consistency-hyphenation-mixed"
    ] == []

    # Punctuation between words must NOT count as an open compound.
    punctuated = _make_manuscript(
        [
            (
                "sec-1",
                "Body",
                "Our long-term plan lasts long. Term limits are unrelated.",
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(punctuated)
        if f.code == "consistency-hyphenation-mixed"
    ] == []

    # Both curated and general lowercase compounds are detected.
    mixed = _make_manuscript(
        [
            ("sec-1", "Body", "Decision-making and budget-cutting shape municipal transport."),
            ("sec-2", "Review", "Better decision making reduces abrupt budget cutting."),
        ]
    )
    findings = [
        f for f in audit_mechanical_consistency(mixed) if f.code == "consistency-hyphenation-mixed"
    ]
    assert len(findings) == 1
    f = findings[0]
    assert f.severity == "advisory"
    assert f.gate_group == "stylometry"
    assert "decision-making vs decision making" in f.message
    assert "budget-cutting vs budget cutting" in f.message


def test_consistency_acronyms_handles_definitions_whitelist_order_and_quotes() -> None:
    # Universal whitelist terms produce zero advisories.
    universal_sample = (
        "Researchers in the UK, US, USA, EU, and UN used AI, IT, API, HTML, CSS, PDF, URL, and DOI "
        "tools alongside DNA, RNA, GDP, COVID, HIV, AIDS, ISBN, ISSN, IQ, EQ, ID, HR, PR, CEO, TV, "
        "PhD, BA, MA, MSc, BSc, AM, PM, AD, BC, R&D, Q1, Q2, Q3, and Q4 records."
    )
    assert "UK" in UNIVERSAL_ACRONYM_WHITELIST
    assert "GDP" in UNIVERSAL_ACRONYM_WHITELIST
    clean_universal = _make_manuscript([("sec-1", "Context", universal_sample)])
    assert [
        f
        for f in audit_mechanical_consistency(clean_universal)
        if f.code == "consistency-undefined-acronym"
    ] == []

    # Defined earlier via "Full Name (ACRONYM)" or "ACRONYM (Full Name)" or heading -> clean.
    defined_ir = _make_manuscript(
        [
            (
                "sec-1",
                "National Health Service (NHS) Overview",
                (
                    "Cognitive Behavioural Therapy (CBT) is widely offered by the NHS. "
                    "GDPR (General Data Protection Regulation) governs patient records, and "
                    "Randomised Controlled Trials (RCTs) confirm CBT efficacy under GDPR."
                ),
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(defined_ir)
        if f.code == "consistency-undefined-acronym"
    ] == []

    # Undefined acronym ONLY inside quotes -> ignored.
    quoted_acro = _make_manuscript(
        [
            (
                "sec-1",
                "Body",
                'The manual noted "XQZ protocols failed" [@S1] and “ZZZ logs stopped” [@S2].',
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(quoted_acro)
        if f.code == "consistency-undefined-acronym"
    ] == []

    # Roman numerals in headings/prose (Part IV, Henry VIII, Section VI, Chapter XII) -> clean.
    roman_ir = _make_manuscript(
        [
            (
                "sec-1",
                "Part IV",
                (
                    "Part IV compares Henry VIII and Section VI alongside Chapter XII "
                    "and World War II and Phase III."
                ),
            )
        ]
    )
    assert [
        f
        for f in audit_mechanical_consistency(roman_ir)
        if f.code == "consistency-undefined-acronym"
    ] == []

    # Non-definition parens ("see CBT", "(see CBT)", "CBT (see Smith)") still flag CBT as undefined.
    non_def_ir = _make_manuscript(
        [
            (
                "sec-1",
                "Review",
                (
                    "Several clinics see CBT outcomes rise. Later trials noted (see CBT) "
                    "and compared CBT (see Smith) across regions."
                ),
            )
        ]
    )
    non_def_findings = [
        f
        for f in audit_mechanical_consistency(non_def_ir)
        if f.code == "consistency-undefined-acronym"
    ]
    assert len(non_def_findings) == 1
    assert "CBT" in non_def_findings[0].message

    # Used before definition (NLP) or never defined (CBT, LLM) -> flagged as advisory.
    undef_ir = _make_manuscript(
        [
            ("sec-1", "Intro", "Early NLP models and CBT clinics adopted LLM scoring."),
            ("sec-2", "Methods", "Natural Language Processing (NLP) was introduced later."),
        ]
    )
    findings = [
        f
        for f in audit_mechanical_consistency(undef_ir)
        if f.code == "consistency-undefined-acronym"
    ]
    assert len(findings) == 1
    f = findings[0]
    assert f.severity == "advisory"
    assert f.gate_group == "stylometry"
    assert "NLP" in f.message
    assert "CBT" in f.message
    assert "LLM" in f.message


def test_consistency_regexes_are_linear_time_under_adversarial_input() -> None:
    adversarial = (
        'word-word-word "'
        + ("a " * 10000)
        + "("
        + ("alpha " * 4000)
        + "XYZ "
        + ("beta-" * 4000)
        + "end"
    )
    assert len(adversarial) >= 50_000
    ir = _make_manuscript([("sec-1", "Stress", adversarial)])
    t0 = time.process_time()
    _ = audit_mechanical_consistency(ir)
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Consistency check took {elapsed:.3f}s on adversarial text"


def test_unified_gates_wires_mechanical_consistency_as_advisories_never_blockers() -> None:
    ir = _make_manuscript(
        [
            (
                "sec-1",
                "Introduction",
                (
                    "We analyse decision-making in CBT clinics across urban areas. "
                    "Later teams optimize decision making without defining GDPR."
                ),
            )
        ]
    )
    report = run_unified_gates(ir)
    assert report.passed is True
    assert report.blockers == ()
    advisory_codes = {f.code for f in report.advisories}
    assert "consistency-spelling-mixed" in advisory_codes
    assert "consistency-hyphenation-mixed" in advisory_codes
    assert "consistency-undefined-acronym" in advisory_codes
    for f in report.advisories:
        if f.code.startswith("consistency-"):
            assert f.severity == "advisory"
            assert f.gate_group == "stylometry"


# ---------------------------------------------------------------------------
# Feature 3 — Citation-Safe Word-Limit Trim Verification (trim_check)
# ---------------------------------------------------------------------------


def test_check_citation_safe_trim_pure_cases() -> None:
    original = (
        "Urban road pricing reduces peak private vehicle traffic substantially across central zones "
        'during busy mornings, as "Peak private car traffic fell 18 percent" [@S1, p. 12]. '
        "Meanwhile, targeted rural rebates protect lower-income commuters from regressive charges [@S2, p. 5]."
    )

    # 1. Safe trim: shorter, preserves @S1, @S2, and exact quote (even with curly quotes).
    safe_candidate = (
        "Road pricing cuts peak car traffic, as "
        "“Peak private car traffic fell 18 percent” [@S1, p. 12], "
        "while rural rebates protect low-income commuters [@S2, p. 5]."
    )
    ok_res = check_citation_safe_trim(original, safe_candidate)
    assert ok_res["safe"] is True
    assert ok_res["words_saved"] > 0
    assert ok_res["candidate_words"] < ok_res["original_words"]
    assert ok_res["dropped_citations"] == []
    assert ok_res["dropped_or_altered_quotes"] == []
    assert ok_res["issues"] == []

    # 2. Dropped citation @S2 (with page locator).
    dropped_cite = (
        'Road pricing cuts peak traffic: "Peak private car traffic fell 18 percent" [@S1, p. 12].'
    )
    bad_cite = check_citation_safe_trim(original, dropped_cite)
    assert bad_cite["safe"] is False
    assert bad_cite["dropped_citations"] == ["@S2, p. 5"]
    assert bad_cite["dropped_or_altered_quotes"] == []

    # 2b. Dropping one of two @S1 citations is flagged as unsafe.
    dup_orig = (
        "Point one uses evidence [@S1, p. 12]. Point two also cites that source [@S1, p. 12]."
    )
    dup_trimmed = "Merged point cites once [@S1, p. 12]."
    dup_res = check_citation_safe_trim(dup_orig, dup_trimmed)
    assert dup_res["safe"] is False
    assert dup_res["dropped_citations"] == ["@S1, p. 12"]

    # 2c. Dropping or altering a page locator on an otherwise kept source is flagged as unsafe.
    dropped_page = (
        'Road pricing cuts traffic: "Peak private car traffic fell 18 percent" [@S1], '
        "and rebates protect commuters [@S2, p. 5]."
    )
    dropped_page_res = check_citation_safe_trim(original, dropped_page)
    assert dropped_page_res["safe"] is False
    assert dropped_page_res["dropped_citations"] == ["@S1, p. 12"]

    altered_page = (
        'Road pricing cuts traffic: "Peak private car traffic fell 18 percent" [@S1, p. 14], '
        "and rebates protect commuters [@S2, p. 5]."
    )
    altered_page_res = check_citation_safe_trim(original, altered_page)
    assert altered_page_res["safe"] is False
    assert altered_page_res["dropped_citations"] == ["@S1, p. 12"]

    # 3. Altered direct quote (dropped "private").
    altered_quote = (
        'Road pricing cuts traffic: "Peak car traffic fell 18 percent" [@S1, p. 12], '
        "and rebates protect commuters [@S2, p. 5]."
    )
    bad_quote = check_citation_safe_trim(original, altered_quote)
    assert bad_quote["safe"] is False
    assert bad_quote["dropped_citations"] == []
    assert bad_quote["dropped_or_altered_quotes"] == ["Peak private car traffic fell 18 percent"]

    # 4. Longer candidate fails safe trim check even if citations/quotes stay intact.
    longer = original + " Adding extra unnecessary filler words makes this section longer."
    longer_res = check_citation_safe_trim(original, longer)
    assert longer_res["safe"] is False
    assert longer_res["words_saved"] < 0
    assert any("longer" in issue for issue in longer_res["issues"])


def test_essay_draft_trim_check_schema_and_mcp_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Schema advertises trim_check in essay_draft enum.
    draft_spec = next(spec for spec in WRITER_TOOL_SPECS if spec.name == "essay_draft")
    actions = draft_spec.input_schema["properties"]["action"]["enum"]
    assert "trim_check" in actions

    # 2. Missing sequence refuses cleanly without creating sequence.db.
    setup_workspace(tmp_path, monkeypatch)
    missing_seq = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "trim_check",
            "essay_id": "MISS100-1",
            "section_id": "sec-1",
            "body_markdown": "Short draft.",
        },
    )
    assert missing_seq.is_error is True
    assert missing_seq.structured_content is not None
    assert missing_seq.structured_content["error_code"] == "missing-sequence"
    assert not (sequence_dir("MISS100", 1) / SEQUENCE_DB_NAME).exists()

    # 3. Live saved section: safe trim & unsafe trim, strictly read-only.
    seq_id, folder, store = _seed_ready_project(tmp_path, monkeypatch, module="TRIM200")
    db_path = folder / SEQUENCE_DB_NAME
    db_before = db_path.read_bytes()
    ms_before = store.load_latest_manuscript()
    assert ms_before is not None

    # Unknown section_id refuses cleanly.
    bad_sec = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "trim_check",
            "essay_id": seq_id,
            "section_id": "sec-missing",
            "body_markdown": "Trimmed.",
        },
    )
    assert bad_sec.is_error is True
    assert bad_sec.structured_content is not None
    assert bad_sec.structured_content["error_code"] == "not-found"

    # Safe trim on sec-2 preserves both @S2, p. 5 citations, @S1, p. 12, and the exact quote.
    safe_trim = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "trim_check",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "body_markdown": (
                "Rebates help: "
                '"Targeted bus fare rebates offset most regressive costs for low-income workers" '
                "[@S2, p. 5], balancing climate and equity [@S1, p. 12; @S2, p. 5]."
            ),
        },
    )
    assert safe_trim.is_error is False
    sc_safe = safe_trim.structured_content
    assert sc_safe is not None
    assert sc_safe["data"]["safe"] is True
    assert sc_safe["data"]["words_saved"] > 0
    assert sc_safe["data"]["dropped_citations"] == []
    assert sc_safe["data"]["dropped_or_altered_quotes"] == []

    # Unsafe trim dropping @S1, p. 12, dropping one @S2, p. 5, and altering quote.
    unsafe_trim = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "trim_check",
            "essay_id": seq_id,
            "section_id": "sec-2",
            "body_markdown": 'Rebates help: "Targeted bus rebates offset costs" [@S2, p. 5].',
        },
    )
    assert unsafe_trim.is_error is False
    sc_unsafe = unsafe_trim.structured_content
    assert sc_unsafe is not None
    assert sc_unsafe["data"]["safe"] is False
    assert sc_unsafe["data"]["dropped_citations"] == ["@S2, p. 5", "@S1, p. 12"]
    assert sc_unsafe["data"]["dropped_or_altered_quotes"] == [
        "Targeted bus fare rebates offset most regressive costs for low-income workers"
    ]

    # Draft and sequence.db were NEVER mutated by trim_check.
    assert db_path.read_bytes() == db_before
    ms_after = store.load_latest_manuscript()
    assert ms_after is not None
    assert ms_after.ir_sha256 == ms_before.ir_sha256

    # 4. Archived version stays byte-for-byte intact while allowing read-only trim_check.
    inspected = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert inspected.is_error is False and inspected.structured_content is not None
    claim_notes = [
        {
            "section_id": t["section_id"],
            "sentence_id": t["sentence_id"],
            "source_id": t["source_id"],
            "essay_claim": "Cited claim reviewed against the opened source.",
            "source_says": "Checked against the opened source excerpt.",
            "severity": "supported",
        }
        for t in inspected.structured_content["data"]["required_disposition_targets"]
    ]
    rev = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": ms_after.ir_sha256,
            "passed": True,
            "examiner_summary": "Ready for archive.",
            "rubric_rows": [
                {
                    "criterion": "Critical evaluation",
                    "feedback": "Balanced evaluation backed by opened evidence.",
                }
            ],
            "claim_support_notes": claim_notes,
        },
    )
    assert rev.is_error is False
    assert (
        dispatch_writer_tool(
            "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id}).is_error
        is False
    )
    archived_db_bytes = db_path.read_bytes()
    archived_trim = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "trim_check",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "body_markdown": (
                "Charges cut traffic: "
                '"Peak private car traffic fell 18 percent in the inner charging zone during weekday mornings" '
                "[@S1, p. 12]; central buses sped up [@S1, p. 13]."
            ),
        },
    )
    assert archived_trim.is_error is False
    assert archived_trim.structured_content is not None
    assert archived_trim.structured_content["data"]["safe"] is True
    assert archived_trim.structured_content["data"]["version_archived"] is True
    assert db_path.read_bytes() == archived_db_bytes


def test_consistency_hardened_proper_nouns_quotes_acronyms_hyphenation_and_trim() -> None:
    """Hardened consistency guards prevent false positives while still catching genuine defects."""
    # 1. Positive: US spellings in institutional proper nouns, computing 'program', single/multi-sentence quotes,
    #    inch marks before quotes, universal acronyms, valid comma/quoted/single-word/accented definitions,
    #    and grammatical modifier vs predicative/noun/phrasal-verb hyphenation pairs.
    clean_ir = _make_manuscript(
        [
            (
                "sec-1",
                "Global Standards",
                (
                    "UK analysts examine how the World Health Organization and the International Labour "
                    "Organization coordinate vaccination programmes using a Python program. "
                    "Data from the Centers for Disease Control, the Federal Reserve Center, the Department "
                    "of Defense, and the Program for International Student Assessment inform modelling. "
                    'On a 15" display, Smith wrote, "The organization analyzed commuter color preferences. '
                    'City centers prioritized defense contracts." [@S1, p. 8] '
                    "Another reviewer noted ‘the council’s program optimized neighborhood labor rules’ [@S2, p. 3]. "
                    "WHO, NATO, NASA, BBC, NHS, UNESCO, UNICEF, OECD, IMF, WTO, NGOs, STEM, MP, DC, and CFO "
                    "reports are standard. "
                    'Strengths, Weaknesses, Opportunities, Threats (SWOT), "Universal Basic Income" (UBI), '
                    "Electrocardiogram (ECG), Ultraviolet (UV), and Société Générale (SG) appear before "
                    "SWOT, UBI, ECG, UV, and SG metrics. "
                    "A long-term strategy protects riders over the long term. "
                    "Strong decision-making frameworks improve municipal decision making. "
                    "A well-known researcher whose findings are well known studied second-language learners "
                    "acquiring a second language. "
                    "Follow-up visits let nurses follow up with patients, and a roll-out plan helps councils "
                    "roll out new buses."
                ),
            )
        ]
    )
    assert audit_mechanical_consistency(clean_ir) == []

    # 2. Negative: undefined specialist acronyms in/before non-defining parens MUST still trigger.
    bypass_acro_ir = _make_manuscript(
        [
            (
                "sec-1",
                "Clinical Review",
                (
                    "Patients received standard care (CBT) while models improved accuracy (RMSE). "
                    "GDPR (which took effect in 2018) and EBITDA (a key profitability metric) shaped compliance. "
                    "Later CBT, RMSE, GDPR, and EBITDA were compared."
                ),
            )
        ]
    )
    acro_findings = [
        f
        for f in audit_mechanical_consistency(bypass_acro_ir)
        if f.code == "consistency-undefined-acronym"
    ]
    assert len(acro_findings) == 1
    for code in ("CBT", "RMSE", "GDPR", "EBITDA"):
        assert code in acro_findings[0].message

    # 3. Negative: mixed US manuscript title with UK body prose MUST trigger consistency-spelling-mixed.
    mixed_title_ir = ManuscriptIR(
        sequence_id="MOD4001-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Organizational Behavior Analysis",
        sections=_make_manuscript(
            [("sec-1", "Introduction", "Teams analyse organisational behaviour across councils.")]
        ).sections,
    )
    assert any(
        f.code == "consistency-spelling-mixed" for f in audit_mechanical_consistency(mixed_title_ir)
    )

    # 4. Prepositional noun-phrase hyphenation pairs pass, while same-role mixed hyphenation triggers.
    prep_np_hyph = _make_manuscript(
        [
            (
                "sec-1",
                "Policy",
                (
                    "Low-income households benefit when households with low income receive rebates. "
                    "Large-scale trials show that savings at a large scale emerge quickly."
                ),
            )
        ]
    )
    assert not any(
        f.code == "consistency-hyphenation-mixed"
        for f in audit_mechanical_consistency(prep_np_hyph)
    )

    same_role_hyph = _make_manuscript(
        [
            (
                "sec-1",
                "Methods",
                "Our decision-making process improved the low-income households plan.",
            ),
            ("sec-2", "Results", "Their decision making process weakened low income households."),
        ]
    )
    assert any(
        f.code == "consistency-hyphenation-mixed"
        for f in audit_mechanical_consistency(same_role_hyph)
    )

    # 5. Secondary citation attribution must survive check_citation_safe_trim.
    orig_sec = (
        "Early welfare economics shaped congestion pricing [Pigou, 1920, cited in @S1, p. 12]."
    )
    stripped_sec = "Welfare economics shaped congestion pricing [@S1, p. 12]."
    kept_sec = "Welfare economics shaped pricing [Pigou, 1920, cited in @S1, p. 12]."
    assert check_citation_safe_trim(orig_sec, stripped_sec)["safe"] is False
    assert check_citation_safe_trim(orig_sec, kept_sec)["safe"] is True

    # 6. Linear-time O(n) guard on unpaired single quotes (no O(n^2) scan).
    t0 = time.process_time()
    unpaired_ir = _make_manuscript(
        [("sec-1", "Stress", (" 'a" * 20_000) + " " + ("\u2018" * 20_000))]
    )
    _ = audit_mechanical_consistency(unpaired_ir)
    assert time.process_time() - t0 < 2.0
