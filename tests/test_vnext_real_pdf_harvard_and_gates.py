"""End-to-end tests for PR A: real downloaded-PDF verification, full Harvard rendering, and complete gates."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import make_standard_pdf

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ReviewVerdict,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.compiler import CompileError, compile_deliverables
from essay_writer.engine.evidence_verify import (
    check_downloaded_pdfs,
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import (
    Phase,
    commit_section,
    compute_phase,
    skip_micro_writing_sheet,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    return root


def _docx_paragraphs(path: Path) -> list[str]:
    doc = Document(str(path))
    return [p.text for p in doc.paragraphs if p.text.strip()]


def _docx_italic_runs(path: Path) -> list[str]:
    doc = Document(str(path))
    return [
        run.text
        for para in doc.paragraphs
        for run in para.runs
        if run.italic is True and run.text.strip()
    ]


def _make_seq(
    root: Path, module: str = "URB8010", number: int = 1
) -> tuple[str, Path, SequenceStore]:
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    return seq_id, folder, SequenceStore(seq_id)


def _write_pdf(folder: Path, rel: str, pages: list[list[str]]) -> Path:
    dest = folder / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(make_standard_pdf(pages))
    return dest


# ---------------------------------------------------------------------------
# 1. Disk-verified save_evidence / verify_and_open_evidence hard rule
# ---------------------------------------------------------------------------


def test_save_evidence_refuses_missing_symlink_traversal_bad_page_and_fabricated_quote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, _store = _make_seq(root, module="URB8010", number=1)

    # Plant one genuine PDF inside sources/ and one outside file for traversal/symlink checks.
    real_pdf = _write_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "14",
                "Urban Congestion Pricing in Practice",
                "Peak cordon tolls lowered central car volume by eighteen percent across three months.",
            ],
            [
                "15",
                "Dedicated revenue transfers expanded early-morning regional bus frequencies.",
            ],
        ],
    )
    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(make_standard_pdf([["1", "Outside file text."]]))

    # 1a. Missing file refused
    res_missing = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Ghost Paper",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "locator": "sources/not-downloaded.pdf",
                }
            ],
        },
    )
    assert res_missing.is_error is True
    assert "@S1" in res_missing.content[0].text
    assert "not found" in res_missing.content[0].text.lower()

    # 1b. Path traversal outside essay folder refused
    res_traversal = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Escaped Paper",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "locator": "../../outside.pdf",
                }
            ],
        },
    )
    assert res_traversal.is_error is True
    assert "escape" in res_traversal.content[0].text.lower()

    # 1c. Symlinked file & symlinked directory refused (POSIX)
    if os.name == "posix":
        link_file = folder / "sources" / "linked.pdf"
        link_file.symlink_to(outside_pdf)
        res_symlink = dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Linked Paper",
                        "authors": ["Smith, J."],
                        "year": "2023",
                        "locator": "sources/linked.pdf",
                    }
                ],
            },
        )
        assert res_symlink.is_error is True
        assert "symlink" in res_symlink.content[0].text.lower()

        outside_dir = tmp_path / "outside-dir"
        outside_dir.mkdir()
        (outside_dir / "nested.pdf").write_bytes(make_standard_pdf([["2", "Nested text."]]))
        (folder / "linked-dir").symlink_to(outside_dir)
        res_symlink_dir = dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": seq_id,
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Linked Dir Paper",
                        "authors": ["Smith, J."],
                        "year": "2023",
                        "locator": "linked-dir/nested.pdf",
                    }
                ],
            },
        )
        assert res_symlink_dir.is_error is True
        assert "symlink" in res_symlink_dir.content[0].text.lower()

    # 1d. Fabricated quote not in opened PDF refused
    res_bad_quote = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing in Practice",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "locator": "sources/smith-2023.pdf",
                    "quotes": ["Traffic vanished completely overnight across every highway."],
                }
            ],
        },
    )
    assert res_bad_quote.is_error is True
    assert "quote" in res_bad_quote.content[0].text.lower()

    # 1e. Unprinted / fabricated PDF page refused
    res_bad_page = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing in Practice",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "locator": "sources/smith-2023.pdf",
                    "printed_pages": ["14", "99"],
                }
            ],
        },
    )
    assert res_bad_page.is_error is True
    assert "99" in res_bad_page.content[0].text

    # 1f. Valid real PDF accepted -> populates file_sha256 and real printed_pages automatically!
    res_ok = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing in Practice",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "locator": "sources/smith-2023.pdf",
                    "quotes": [
                        "Peak cordon tolls lowered central car volume by eighteen percent across three months."
                    ],
                }
            ],
        },
    )
    assert res_ok.is_error is False, res_ok
    assert res_ok.structured_content is not None
    saved_rec = res_ok.structured_content["data"]["evidence"]["records"][0]
    expected_sha = hashlib.sha256(real_pdf.read_bytes()).hexdigest()
    assert saved_rec["file_sha256"] == expected_sha
    assert saved_rec["printed_pages"] == ["14", "15"]


def test_verify_and_open_evidence_accepts_non_pdf_text_and_rejects_hash_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, _store = _make_seq(root, module="URB8011", number=1)
    txt_file = folder / "sources" / "policy-note.txt"
    txt_file.parent.mkdir(parents=True, exist_ok=True)
    txt_file.write_text(
        "Municipal bus lanes improved peak-hour reliability by 22 percent in outer corridors.",
        encoding="utf-8",
    )

    cat = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Municipal Transit Note",
                authors=("Patel, R.",),
                year="2024",
                locator="sources/policy-note.txt",
                quotes=("Municipal bus lanes improved peak-hour reliability by 22 percent",),
            ),
        )
    )
    bundle = verify_and_open_evidence(seq_id, cat, base_dir=folder)
    assert len(bundle.catalog.records[0].file_sha256) == 64
    assert "22 percent" in bundle.texts_by_source_id["S1"]

    # Wrong expected file_sha256 is refused.
    bad_hash_cat = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Municipal Transit Note",
                authors=("Patel, R.",),
                year="2024",
                locator="sources/policy-note.txt",
                file_sha256="0" * 64,
            ),
        )
    )
    with pytest.raises(ValueError, match="hash"):
        verify_and_open_evidence(seq_id, bad_hash_cat, base_dir=folder)


# ---------------------------------------------------------------------------
# 2. Unquoted verbatim copy from real PDF blocked end-to-end across all callers
# ---------------------------------------------------------------------------


def test_unquoted_exact_copy_from_real_pdf_blocked_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module="URB8012", number=1)
    exact_pdf_sentence = "Peak cordon tolls reduced inner-city commuter traffic by nineteen percent within six months."
    _write_pdf(
        folder,
        "sources/smith-2023.pdf",
        [["12", "Urban Cordon Study", exact_pdf_sentence]],
    )

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Assess urban congestion pricing.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(criterion="Analysis", weight_percent=100.0, top_band_description="Clear."),
        ),
        gather_floor=1,
    )
    store.save_contract(contract)
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Cordon Study",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon tolls lower peak traffic.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Tolls cut peak volume.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    # Paste the exact PDF sentence WITHOUT quotation marks!
    copied_body = f"{exact_pdf_sentence} [@S1, p. 12] Commuters switched to bus routes soon after."
    commit_res = commit_section(store, "sec-1", "Introduction", copied_body, title="Cordon Pricing")
    assert commit_res.gate_report.passed is False
    assert any(b.code == "citation-unquoted-exact" for b in commit_res.gate_report.blockers)

    # inspect_for_review sees the same blocker from the real PDF on disk.
    review_ctx = inspect_for_review(seq_id)
    assert review_ctx.gate_report.passed is False
    assert any(b.code == "citation-unquoted-exact" for b in review_ctx.gate_report.blockers)

    # essay_compile(preview) reports ready=False with citation-unquoted-exact.
    prev = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert prev.structured_content is not None
    assert prev.structured_content["data"]["ready"] is False
    assert any(
        b["code"] == "citation-unquoted-exact" for b in prev.structured_content["data"]["blockers"]
    )

    # Even if a review verdict were somehow present for this IR, compile_deliverables re-opens
    # the real PDF on disk and refuses with gate-blockers / citation-unquoted-exact!
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=commit_res.manuscript.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            reviewer_seat="reviewer",
            created_at="2026-12-14T00:00:00+00:00",
        )
    )
    with pytest.raises(CompileError) as compile_err:
        compile_deliverables(seq_id)
    assert compile_err.value.code == "gate-blockers"
    assert "citation-unquoted-exact" in compile_err.value.details["blocker_codes"]

    # Properly quoting the exact sentence with quotation marks & page citation passes!
    quoted_body = (
        f'As Smith notes, "{exact_pdf_sentence}" [@S1, p. 12]. '
        "This early drop eased rush-hour delays across the central ring."
    )
    fixed_res = commit_section(store, "sec-1", "Introduction", quoted_body, title="Cordon Pricing")
    assert fixed_res.gate_report.passed is True, fixed_res.gate_report.blockers


# ---------------------------------------------------------------------------
# 3. Fabricated direct quote & unverified page on empty printed_pages
# ---------------------------------------------------------------------------


def test_fabricated_direct_quote_and_empty_printed_pages_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module="URB8013", number=1)

    # PDF with printed page 14 and real text.
    _write_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "14",
                "Rural households faced steeper daily travel costs when bus routes stayed infrequent.",
            ]
        ],
    )
    # Plain text source with NO printed_pages metadata.
    txt_src = folder / "sources" / "brief-note.txt"
    txt_src.write_text("Regional rail fares increased modestly during winter.", encoding="utf-8")

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Examine rural travel equity.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(criterion="Evidence", weight_percent=100.0, top_band_description="Accurate."),
        ),
        gather_floor=2,
    )
    store.save_contract(contract)
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Rural Travel Equity",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Winter Rail Fares Note",
                    authors=("Lee, K.",),
                    year="2024",
                    locator="sources/brief-note.txt",
                    printed_pages=(),
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Rural travel equity requires dependable bus links.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Outer shift workers depend on bus routes.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="14"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    # 3a. Fabricated >=4 word direct quote citing @S1 -> blocked!
    res_fab = commit_section(
        store,
        "sec-1",
        "Introduction",
        (
            'According to the study, "rural motorists paid zero tolls across every county" [@S1, p. 14]. '
            "Bus access remained essential for outer shift workers."
        ),
        title="Rural Travel Equity",
    )
    assert res_fab.gate_report.passed is False
    assert any(b.code == "citation-quote-not-in-source" for b in res_fab.gate_report.blockers)

    # 3b. Citing p. 7 on @S2 whose printed_pages is empty -> blocked with citation-page-unverified!
    res_unverified_page = commit_section(
        store,
        "sec-1",
        "Introduction",
        (
            "Real quote: “Rural households faced steeper daily travel costs when bus routes stayed infrequent” [@S1, p. 14]. "
            'Short scare quote "winter fares" rose modestly [@S2, p. 7].'
        ),
        title="Rural Travel Equity",
    )
    codes = {b.code for b in res_unverified_page.gate_report.blockers}
    assert "citation-page-unverified" in codes
    # Real curly-quoted quote from S1 and short <4 word scare quote do NOT trigger quote blocker!
    assert "citation-quote-not-in-source" not in codes


# ---------------------------------------------------------------------------
# 4. Deleted or tampered PDF after save_evidence blocks preview & compile
# ---------------------------------------------------------------------------


def test_deleted_or_tampered_pdf_after_save_evidence_blocks_compile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module="URB8014", number=1)
    pdf_path = _write_pdf(
        folder,
        "sources/smith-2023.pdf",
        [["10", "Cordon tolls reduced downtown traffic delays by 15 percent."]],
    )

    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Do cordon tolls cut delays?",
            word_band=WordBand(min_words=10, max_words=400, target_words=100),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(
                    criterion="Analysis", weight_percent=100.0, top_band_description="Clear."
                ),
            ),
            gather_floor=1,
        )
    )
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Downtown Traffic Delays",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon tolls reduce traffic delays.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Delays fell 15 percent.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="10"),),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")
    commit_section(
        store,
        "sec-1",
        "Introduction",
        "Road charges lowered downtown traffic delays by fifteen percent in the first year [@S1, p. 10].",
        title="Downtown Cordon Evaluation",
    )
    # Pass independent review & Stop 4 student approval while PDF is intact.
    ctx = inspect_for_review(seq_id)
    assert ctx.gate_report.passed is True
    record_review_verdict(seq_id, build_review_verdict(ctx, passed=True))
    store.approve_draft_for_compile(actor="student")
    assert compute_phase(store) is Phase.COMPILE

    # Case A: Tamper with PDF bytes on disk -> ready becomes False and compile raises gate-blockers!
    original_bytes = pdf_path.read_bytes()
    pdf_path.write_bytes(make_standard_pdf([["10", "Tampered different document text."]]))
    prev_tampered = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert prev_tampered.structured_content is not None
    assert prev_tampered.structured_content["data"]["ready"] is False
    assert any(
        b["code"] == "citation-source-changed"
        for b in prev_tampered.structured_content["data"]["blockers"]
    )
    assert compute_phase(store) is Phase.VERIFY_AND_REVISE
    with pytest.raises(CompileError) as tampered_err:
        compile_deliverables(seq_id)
    assert tampered_err.value.code == "gate-blockers"
    assert "citation-source-changed" in tampered_err.value.details["blocker_codes"]

    # Case B: Delete PDF on disk -> citation-unopened-source blocks preview & compile!
    pdf_path.unlink()
    prev_deleted = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert prev_deleted.structured_content is not None
    assert prev_deleted.structured_content["data"]["ready"] is False
    assert any(
        b["code"] == "citation-unopened-source"
        for b in prev_deleted.structured_content["data"]["blockers"]
    )
    with pytest.raises(CompileError) as deleted_err:
        compile_deliverables(seq_id)
    assert deleted_err.value.code == "gate-blockers"
    assert "citation-unopened-source" in deleted_err.value.details["blocker_codes"]

    # Restore exact original bytes -> ready returns to True and compile succeeds!
    pdf_path.write_bytes(original_bytes)
    assert compute_phase(store) is Phase.COMPILE
    compiled = compile_deliverables(seq_id)
    assert compiled.docx_path.is_file()


# ---------------------------------------------------------------------------
# 5. Full Harvard References + Cover-Page Fields in Compiled .docx
# ---------------------------------------------------------------------------


def test_full_harvard_metadata_and_cover_fields_render_in_compiled_docx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module="URB8015", number=1)

    _write_pdf(
        folder,
        "sources/smith-2023.pdf",
        [["14", "Peak congestion fell sharply in the inner cordon."]],
    )
    _write_pdf(
        folder,
        "sources/patel-2022.pdf",
        [["42", "Regional transport planning requires stable multi-year funding."]],
    )
    web_txt = folder / "sources" / "dft-2025.txt"
    web_txt.write_text(
        "National bus patronage grew 8 percent across pilot towns.", encoding="utf-8"
    )

    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate congestion pricing and regional transit investment.",
        word_band=WordBand(min_words=15, max_words=500, target_words=120),
        cover_spec=CoverSpec(
            required_fields=("Module Code", "Module Title", "Tutor"),
            registration_required=True,
            anonymous_marking=True,
            field_values=(
                ("Module Code", "URB8015"),
                ("Module Title", "Urban Mobility Policy"),
                ("Registration Number", "REG-90412"),
                ("Tutor", "Dr. Patel"),
            ),
        ),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Referencing", weight_percent=100.0, top_band_description="Full Harvard."
            ),
        ),
        gather_floor=3,
    )
    store.save_contract(contract)

    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing in Practice",
                    authors=("Smith, J.",),
                    year="2023",
                    doi="10.1000/example.s1",
                    locator="sources/smith-2023.pdf",
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="14-28",
                    source_type="journal_article",
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Regional Transport Systems",
                    authors=("Patel, R.",),
                    year="2022",
                    locator="sources/patel-2022.pdf",
                    edition="2nd",
                    place="London",
                    publisher="Routledge",
                    source_type="book",
                ),
                EvidenceRecord(
                    source_id="S3",
                    title="National Bus Patronage Review",
                    authors=("Department for Transport",),
                    year="2025",
                    locator="sources/dft-2025.txt",
                    url="https://example.org/bus-patronage-2025",
                    accessed="12 May 2026",
                    source_type="web",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog)
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon tolls work best with stable bus funding.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Combine tolls with bus funding.",
                    rhetorical_move="synthesis",
                    evidence_refs=(
                        EvidenceSpanRef(source_id="S1", page="14"),
                        EvidenceSpanRef(source_id="S2", page="42"),
                        EvidenceSpanRef(source_id="S3"),
                    ),
                ),
            ),
        )
    )
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    commit_section(
        store,
        "sec-1",
        "Introduction",
        (
            "Inner cordon tolls cut peak congestion rapidly [@S1, p. 14]. "
            "Regional transport networks still require steady multi-year budgets [@S2, p. 42]. "
            "Pilot towns saw bus ridership climb eight percent after route upgrades [@S3]."
        ),
        title="Congestion Pricing and Transit Investment",
    )
    res_inspect = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert res_inspect.is_error is False
    res_verdict = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": res_inspect.structured_content["data"]["ir_sha256"],
            "passed": True,
        },
    )
    assert res_verdict.is_error is False
    store.approve_draft_for_compile(actor="student")

    compiled = compile_deliverables(seq_id)
    paras = _docx_paragraphs(compiled.docx_path)
    full_text = "\n".join(paras)
    italics = _docx_italic_runs(compiled.docx_path)

    # Full Harvard journal article: single-quoted title, italicized journal, vol(issue), pages, DOI
    assert (
        "'Urban congestion pricing in practice', Transport Policy, 128(2), pp. 14\u201328."
        in full_text
    )
    assert "Available at: https://doi.org/10.1000/example.s1" in full_text
    assert any("Transport Policy" in run for run in italics)

    # Full Harvard book: edition, publisher (CTR 13th omits place of publication)
    assert "2nd edn." in full_text
    assert "Routledge." in full_text

    # Full Harvard web source: URL + Accessed date
    assert (
        "Available at: https://example.org/bus-patronage-2025 (Accessed: 12 May 2026)." in full_text
    )

    # Cover-page fields rendered cleanly on the cover page!
    assert "URB8015 Urban Mobility Policy" in full_text
    assert "Registration number: REG-90412" in full_text
    assert "Tutor: Dr. Patel" in full_text


# ---------------------------------------------------------------------------
# 6. Gate 1 & Gate 2: gather_floor, decorative_citations, cover, anonymous, genre
# ---------------------------------------------------------------------------


def test_gates_block_gather_floor_decorative_cover_anonymous_and_genre_with_negative_guards() -> (
    None
):
    sec_body = parse_section_markdown(
        "sec-1",
        "Introduction",
        "Peak car trips dropped eighteen percent after inner cordon tolls launched [@S1, p. 14].",
    )
    sec_concl = parse_section_markdown(
        "sec-2",
        "Conclusion",
        "Dedicated bus lanes helped outer shift workers commute more reliably [@S1, p. 14].",
    )
    from essay_writer.domain.ir import ManuscriptIR

    ms_two_sec = ManuscriptIR(
        sequence_id="URB8016-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Urban Cordon Pricing",
        sections=(sec_body, sec_concl),
    )
    ev_one_active_one_retracted = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Cordon Study",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/smith.pdf",
                printed_pages=("14",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Retracted Note",
                authors=("Doe, J.",),
                year="2022",
                locator="sources/doe.pdf",
                printed_pages=("3",),
                retracted=True,
            ),
        )
    )

    # 6a. gather_floor=2 fails when only 1 active non-retracted source exists
    contract_floor = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Assess cordon tolls.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction", "Conclusion"),
        rubric_criteria=(),
        gather_floor=2,
    )
    rep_floor = run_unified_gates(
        ms_two_sec, contract=contract_floor, evidence=ev_one_active_one_retracted
    )
    assert rep_floor.passed is False
    assert any(b.code == "contract-insufficient-sources" for b in rep_floor.blockers)

    # 6b. Decorative citation blocked, concrete empirical citation allowed
    sec_dec = parse_section_markdown(
        "sec-1",
        "Introduction",
        "It is widely known that transport matters in the modern world [@S1, p. 14].",
    )
    ms_dec = ManuscriptIR(
        sequence_id="URB8016-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Urban Cordon Pricing",
        sections=(sec_dec,),
    )
    rep_dec = run_unified_gates(ms_dec, evidence=ev_one_active_one_retracted)
    assert rep_dec.passed is False
    assert any(b.code == "citation-decorative" for b in rep_dec.blockers)

    # 6c. Missing cover field + anonymous marking violation (and negative prose guard!)
    contract_cover_fail = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Assess cordon tolls.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(
            required_fields=("Module Code", "Submission Date"),
            registration_required=True,
            anonymous_marking=True,
            field_values=(
                ("Module Code", "URB8016"),
                ("Student Name", "Alice Example"),
                ("Registration Number", "REG-12345"),
            ),
        ),
        required_headings=("Introduction", "Conclusion"),
        rubric_criteria=(),
        gather_floor=1,
    )
    rep_cover = run_unified_gates(
        ms_two_sec, contract=contract_cover_fail, evidence=ev_one_active_one_retracted
    )
    cover_codes = {b.code for b in rep_cover.blockers}
    assert "contract-missing-cover-field" in cover_codes
    assert "contract-anonymous-marking-violation" in cover_codes

    # Negative-context prose guard: mentioning "the author" in normal academic prose does NOT
    # trigger anonymous-marking violation when cover_spec has no personal identity fields!
    sec_neg_prose = parse_section_markdown(
        "sec-1",
        "Introduction",
        "The author of the Stockholm evaluation noted faster bus speeds after cordon launch [@S1, p. 14].",
    )
    ms_neg_prose = ManuscriptIR(
        sequence_id="URB8016-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Stockholm Cordon Evaluation",
        sections=(sec_neg_prose, sec_concl),
    )
    contract_anon_ok = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Assess cordon tolls.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(
            required_fields=("Module Code", "Registration Number"),
            registration_required=True,
            anonymous_marking=True,
            field_values=(
                ("module code", "URB8016"),
                ("registration number", "REG-12345"),
            ),
        ),
        required_headings=("Introduction", "Conclusion"),
        rubric_criteria=(),
        gather_floor=1,
    )
    rep_anon_ok = run_unified_gates(
        ms_neg_prose, contract=contract_anon_ok, evidence=ev_one_active_one_retracted
    )
    assert rep_anon_ok.passed is True, rep_anon_ok.blockers

    # 6d. Genre structural checks (report blocks essay-only Intro+Conclusion; reflective_diary checks reflection)
    contract_report = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="report",
        question="Write an operational transit report.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=(),
        rubric_criteria=(),
        gather_floor=1,
    )
    rep_report_fail = run_unified_gates(
        ms_two_sec, contract=contract_report, evidence=ev_one_active_one_retracted
    )
    assert any(b.code == "contract-genre-structure" for b in rep_report_fail.blockers)

    sec_findings = parse_section_markdown(
        "sec-3",
        "Operational Findings",
        "Bus corridor reliability rose eighteen percent across outer terminals [@S1, p. 14].",
    )
    ms_report_ok = ManuscriptIR(
        sequence_id="URB8016-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Transit Operations Report",
        sections=(sec_body, sec_findings, sec_concl),
    )
    rep_report_ok = run_unified_gates(
        ms_report_ok, contract=contract_report, evidence=ev_one_active_one_retracted
    )
    assert rep_report_ok.passed is True, rep_report_ok.blockers

    contract_diary = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="reflective_diary",
        question="Reflect on weekly seminar learning.",
        word_band=WordBand(min_words=10, max_words=400, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=(),
        rubric_criteria=(),
        gather_floor=1,
    )
    rep_diary_fail = run_unified_gates(
        ms_two_sec, contract=contract_diary, evidence=ev_one_active_one_retracted
    )
    assert any(b.code == "contract-genre-structure" for b in rep_diary_fail.blockers)

    sec_diary = parse_section_markdown(
        "sec-1",
        "Week 1 Reflection",
        "During this week's seminar I reconsidered how cordon tolls affect my outer-suburb neighbours [@S1, p. 14].",
    )
    ms_diary_ok = ManuscriptIR(
        sequence_id="URB8016-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Weekly Reflective Diary",
        sections=(sec_diary,),
    )
    rep_diary_ok = run_unified_gates(
        ms_diary_ok, contract=contract_diary, evidence=ev_one_active_one_retracted
    )
    assert rep_diary_ok.passed is True, rep_diary_ok.blockers


# ---------------------------------------------------------------------------
# 7. Stop 2 check_pdfs MCP action & check_downloaded_pdfs helper
# ---------------------------------------------------------------------------


def test_essay_research_check_pdfs_pauses_when_short_and_autopasses_when_floor_met(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, folder, store = _make_seq(root, module="URB8017", number=1)

    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Assess urban transit equity.",
            word_band=WordBand(min_words=500, max_words=2000, target_words=1200),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=(),
            rubric_criteria=(),
            gather_floor=2,
        )
    )

    # Plant only 1 real PDF (plus 1 fake non-PDF renamed .pdf and 1 symlink to verify they are ignored).
    _write_pdf(folder, "sources/smith-2023.pdf", [["1", "Smith paper text."]])
    (folder / "sources" / "not-a-pdf.pdf").write_text("plain text, not pdf bytes", encoding="utf-8")
    if os.name == "posix":
        ext = tmp_path / "ext.pdf"
        ext.write_bytes(make_standard_pdf([["1", "External"]]))
        (folder / "sources" / "symlink.pdf").symlink_to(ext)

    candidates: list[dict[str, Any]] = [
        {
            "title": "Urban Congestion Pricing",
            "authors": ["Smith, J."],
            "year": "2023",
            "locator": "sources/smith-2023.pdf",
        },
        {
            "title": "Paywalled Commuter Equity Review",
            "authors": ["Jones, A."],
            "year": "2024",
            "doi": "10.1000/example.paywall",
            "url": "https://example.org/paywalled",
        },
    ]

    res_short = dispatch_writer_tool(
        "essay_research",
        {
            "action": "check_pdfs",
            "essay_id": seq_id,
            "candidate_papers": candidates,
        },
    )
    assert res_short.is_error is False
    assert res_short.structured_content is not None
    data_short = res_short.structured_content["data"]
    assert data_short["needs_student_download"] is True
    assert data_short["downloaded_count"] == 1
    assert data_short["gather_floor"] == 2
    assert data_short["downloaded_files"] == ["sources/smith-2023.pdf"]
    assert len(data_short["missing_papers"]) == 1
    assert data_short["missing_papers"][0]["title"] == "Paywalled Commuter Equity Review"

    # Now add the second real PDF on disk -> Stop 2 auto-passes!
    _write_pdf(folder, "papers/jones-2024.pdf", [["5", "Jones equity paper text."]])
    res_ready = dispatch_writer_tool(
        "essay_research",
        {
            "action": "check_pdfs",
            "essay_id": seq_id,
            "candidate_papers": candidates,
        },
    )
    assert res_ready.is_error is False
    assert res_ready.structured_content is not None
    data_ready = res_ready.structured_content["data"]
    assert data_ready["needs_student_download"] is False
    assert data_ready["downloaded_count"] == 2
    assert sorted(data_ready["downloaded_files"]) == [
        "papers/jones-2024.pdf",
        "sources/smith-2023.pdf",
    ]

    # Direct helper check with empty folder & no contract -> needs_student_download=True
    empty_dir = tmp_path / "empty-essay"
    empty_dir.mkdir()
    empty_res = check_downloaded_pdfs(seq_id, contract=None, base_dir=empty_dir)
    assert empty_res["needs_student_download"] is True
    assert empty_res["downloaded_count"] == 0

    # Verify load_verified_source_texts never silently returns empty when locator is empty
    loaded = load_verified_source_texts(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Unopened Paper",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="",
                ),
            )
        ),
        base_dir=folder,
    )
    assert len(loaded.disk_blockers) == 1
    assert loaded.disk_blockers[0].code == "citation-unopened-source"
