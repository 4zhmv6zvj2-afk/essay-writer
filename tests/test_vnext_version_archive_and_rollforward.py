"""TDD tests for per-version completion archiving, edited Word import, and roll-forward core."""

from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import make_standard_pdf, setup_workspace, write_standard_pdf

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
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.compiler import CompileError, compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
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
from essay_writer.engine.roll_forward import (
    ROLL_FORWARD_STAGE_NAMES,
    RollForwardStageError,
    parse_roll_forward_stage,
    roll_forward_sequence,
)
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.mcp.server_vnext import (
    dispatch_reviewer_tool,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import essay_dir, is_archived, sequence_dir, work_dir
from essay_writer.workspace.vnext_projects import archive_module_direct


def _snapshot_tree_hashes(folder: Path) -> dict[str, str]:
    """Return {relative_posix_path: sha256} for every regular file under ``folder``."""
    out: dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name.endswith(".lock"):
            continue
        rel = path.relative_to(folder).as_posix()
        out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _seed_compiled_v1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "URB9100",
) -> tuple[str, Path, Path]:
    """Build and compile a realistic multi-source Version 1 essay with real PDFs."""
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    folder.mkdir(parents=True, exist_ok=True)

    write_standard_pdf(
        folder,
        "sources/gonzalez-2023.pdf",
        [
            [
                "Sustainability 2023, 15, 2086 4 of 18",
                "Transit Corridors and Urban Emissions",
                "Dedicated bus lanes reduce central congestion across peak commuter periods.",
            ],
            [
                "Sustainability 2023, 15, 2086 5 of 18",
                "Integrated fare caps encourage daily rail adoption in outer districts.",
            ],
        ],
    )
    write_standard_pdf(
        folder,
        "sources/smith-jones-2020.pdf",
        [
            [
                "12",
                "Metropolitan Road Pricing Outcomes",
                "Cordon charges lower weekday vehicle queues in dense historic cores.",
            ],
            [
                "13",
                "Public acceptance rises when toll revenue visibly funds local buses.",
            ],
        ],
    )
    write_standard_pdf(
        folder,
        "sources/abulibdeh-2017.pdf",
        [
            [
                "205",
                "Implementing Congestion Pricing Policies",
                "Equitable pricing requires clear exemptions for lower-income shift workers.",
            ],
            [
                "222",
                "Transparent governance keeps public support steady after launch.",
            ],
        ],
    )

    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate equitable urban congestion pricing and transit investment.",
        word_band=WordBand(min_words=15, max_words=600, target_words=120),
        cover_spec=CoverSpec(
            required_fields=("Module", "Tutor"),
            field_values=(("Module", f"{module} Urban Policy"), ("Tutor", "Dr. Taylor")),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical Evaluation",
                weight_percent=60.0,
                top_band_description="Integrates empirical sources with balanced critique.",
            ),
            RubricRow(
                criterion="Academic Style",
                weight_percent=40.0,
                top_band_description="Clear structure and accurate Harvard citations.",
            ),
        ),
        gather_floor=3,
    )
    store.save_contract(contract, actor="student")

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Corridors and Urban Emissions",
                authors=("González-Aliste, P.", "Derpich, I.", "López, M."),
                year="2023",
                locator="sources/gonzalez-2023.pdf",
                printed_pages=("4", "5"),
                quotes=(
                    "Dedicated bus lanes reduce central congestion across peak commuter periods.",
                ),
                key_findings=("Dedicated bus lanes reduce central congestion.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Metropolitan Road Pricing Outcomes",
                authors=("Smith, A.", "Jones, B."),
                year="2020",
                locator="sources/smith-jones-2020.pdf",
                printed_pages=("12", "13"),
                quotes=("Cordon charges lower weekday vehicle queues in dense historic cores.",),
                key_findings=("Cordon charges lower weekday queues.",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Implementing Congestion Pricing Policies",
                authors=("Abulibdeh, A.",),
                year="2017",
                locator="sources/abulibdeh-2017.pdf",
                printed_pages=("205", "222"),
                quotes=(
                    "Equitable pricing requires clear exemptions for lower-income shift workers.",
                ),
                key_findings=("Equitable pricing requires clear exemptions.",),
            ),
        )
    )
    verified = verify_and_open_evidence(seq_id, catalog, base_dir=folder)
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Cordon pricing works fairly when paired with bus investment and worker exemptions.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Cordon charges and bus lanes cut peak congestion.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="4"),
                    EvidenceSpanRef(source_id="S2", page="12"),
                ),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-equity",
                claim_text="Exemptions and bus funding protect lower-income commuters.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S3", page="205"),
                    EvidenceSpanRef(source_id="S2", page="13"),
                ),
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
            "City cordon charges reduce weekday car queues across historic urban centres [@S2, p. 12]. "
            "Priority bus corridors sustain faster commuter flows throughout morning peak hours [@S1, p. 4]."
        ),
        title="Equitable Urban Congestion Pricing",
    )
    commit_section(
        store,
        "sec-equity",
        "Equity Analysis",
        (
            "@S3 explains that fair road pricing depends on clear protections for lower-income commuters. "
            "Directing toll revenue into local buses strengthens public support across outer districts [@S2, p. 13; @S3, p. 205]."
        ),
    )

    ctx = inspect_for_review(seq_id)
    verdict = build_review_verdict(ctx, passed=True, rubric_rows=contract.rubric_criteria)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(verdict.ir_sha256, actor="student")
    compiled = compile_deliverables(seq_id, store=store)
    return seq_id, folder, compiled.docx_path


# ---------------------------------------------------------------------------
# 1. Per-Version Completion Archiving & Strict Immutability
# ---------------------------------------------------------------------------


def test_compile_auto_archives_version_enforces_immutability_and_allows_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, folder, docx_path = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9101")
    ro_store = SequenceStore.open_readonly(seq_id)

    # Version 1 is automatically archived, while module URB9101 stays active (no archived.json!).
    assert ro_store.is_version_archived() is True
    info = ro_store.version_archived_info()
    assert info["archived"] is True
    assert isinstance(info["archived_at"], str) and info["archived_at"]
    assert info["ir_sha256"] == ro_store.load_latest_manuscript().ir_sha256  # type: ignore[union-attr]
    assert is_archived("URB9101") is False
    assert not (folder.parent.parent / "archived.json").exists()
    assert any(ev["event_type"] == "version_archived" for ev in ro_store.list_provenance())

    # Visible on default essay_project(action="list", view="continue") as Completed (archived), NOT legacy.
    res_list = dispatch_writer_tool("essay_project", {"action": "list"})
    assert res_list.is_error is False
    sc_list = res_list.structured_content
    assert sc_list is not None
    assert "previous version" not in sc_list["summary"].casefold()
    assert "completed and archived" in sc_list["summary"].casefold()
    proj = next(p for p in sc_list["projects"] if p["essay_id"] == seq_id)
    assert proj["format"] == "current"
    assert proj["version_archived"] is True
    assert proj["read_only"] is True
    assert proj["status_label"] == "Completed (archived)"
    assert proj["phase"] == "COMPLETE"
    assert proj["compiled_deliverables"]["docx_path"] == str(docx_path)

    folder_hashes_before = _snapshot_tree_hashes(folder)
    db_before = (folder / SEQUENCE_DB_NAME).read_bytes()

    # Mutating actions across writer & reviewer tools MUST be refused with version-archived-readonly.
    mutating_writer_calls: list[tuple[str, dict[str, Any]]] = [
        (
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq_id,
                "section_id": "sec-intro",
                "heading": "Introduction",
                "body_markdown": "Attempted overwrite [@S1, p. 4].",
            },
        ),
        ("essay_draft", {"action": "writing_sheet_create", "essay_id": seq_id}),
        ("essay_draft", {"action": "writing_sheet_skip", "essay_id": seq_id}),
        ("essay_draft", {"action": "next_section", "essay_id": seq_id}),
        ("essay_draft", {"action": "acknowledge_word_count", "essay_id": seq_id}),
        ("essay_draft", {"action": "confirm_action", "essay_id": seq_id, "tx_id": "tx-fake"}),
        ("essay_draft", {"action": "discard_action", "essay_id": seq_id, "tx_id": "tx-fake"}),
        (
            "essay_intake",
            {"action": "save_contract", "essay_id": seq_id, "question": "Changed question"},
        ),
        (
            "essay_intake",
            {"action": "voice_profile_save", "essay_id": seq_id, "preset": "standard"},
        ),
        ("essay_intake", {"action": "voice_profile_clear", "essay_id": seq_id}),
        (
            "essay_intake",
            {"action": "upload_file", "essay_id": seq_id, "name": "extra.pdf"},
        ),
        (
            "essay_research",
            {"action": "save_evidence", "essay_id": seq_id, "records": []},
        ),
        (
            "essay_research",
            {
                "action": "save_claim_graph",
                "essay_id": seq_id,
                "thesis_or_purpose": "Changed",
                "nodes": [],
            },
        ),
        ("essay_research", {"action": "approve_plan", "essay_id": seq_id}),
        ("essay_compile", {"action": "approve_draft", "essay_id": seq_id}),
        ("essay_compile", {"action": "compile", "essay_id": seq_id}),
        (
            "essay_system",
            {"action": "backups", "essay_id": seq_id, "mode": "create"},
        ),
        (
            "essay_system",
            {"action": "backups", "essay_id": seq_id, "mode": "restore", "snapshot": "snap-1"},
        ),
        (
            "essay_project",
            {"action": "delete", "module": "URB9101", "version": "1"},
        ),
        (
            "essay_project",
            {"action": "delete", "module": "URB9101", "version": "1", "confirm": True},
        ),
    ]
    for tool_name, args in mutating_writer_calls:
        res = dispatch_writer_tool(tool_name, args)
        assert res.is_error is True, f"Expected refusal for {tool_name}({args['action']})"
        assert res.structured_content is not None
        assert res.structured_content["error_code"] == "version-archived-readonly", (
            tool_name,
            args["action"],
            res.structured_content,
        )

    res_verdict = dispatch_reviewer_tool(
        "essay_review",
        {"action": "record_verdict", "essay_id": seq_id, "passed": False},
    )
    assert res_verdict.is_error is True
    assert res_verdict.structured_content is not None
    assert res_verdict.structured_content["error_code"] == "version-archived-readonly"

    # Direct Python compile_deliverables also refuses re-compiling an archived version.
    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id)
    assert exc_info.value.code == "version-archived-readonly"

    # Entire archived folder and sequence.db stayed byte-for-byte identical through every refused mutation!
    assert (folder / SEQUENCE_DB_NAME).read_bytes() == db_before
    assert _snapshot_tree_hashes(folder) == folder_hashes_before

    # Read-only, inspection, and delivery actions stay ALLOWED on archived Version 1.
    res_resume = dispatch_writer_tool("essay_project", {"action": "resume", "essay_id": seq_id})
    assert res_resume.is_error is False
    assert res_resume.structured_content is not None
    assert res_resume.structured_content["phase"] == "COMPLETE"
    assert res_resume.structured_content["version_archived"] is True

    res_preview = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert res_preview.is_error is False
    sc_prev = res_preview.structured_content
    assert sc_prev is not None
    assert sc_prev["data"]["version_archived"] is True
    assert sc_prev["data"]["compiled"] is True
    assert sc_prev["data"]["ready"] is False

    res_gates = dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": seq_id})
    assert res_gates.is_error is False

    res_inspect = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert res_inspect.is_error is False

    res_open = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": seq_id, "locator": "sources/gonzalez-2023.pdf"},
    )
    assert res_open.is_error is False

    res_bkp_list = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "list"}
    )
    assert res_bkp_list.is_error is False

    docs_out = tmp_path / "StudentDocs"
    docs_out.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(docs_out))
    res_copy = dispatch_writer_tool(
        "essay_system",
        {"action": "copy_to_documents", "essay_id": seq_id, "documents_dir": str(docs_out)},
    )
    assert res_copy.is_error is False
    assert (docs_out / "URB9101-final.docx").is_file()


# ---------------------------------------------------------------------------
# 2. Pure Roll-Forward Stage Parser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 4),
        ("", 4),
        ("   ", 4),
        (1, 1),
        ("1", 1),
        ("Stage 1", 1),
        ("phase 1", 1),
        ("brief", 1),
        ("voice", 1),
        ("Brief and voice", 1),
        ("contract", 1),
        ("intake", 1),
        ("1 - Brief and voice", 1),
        (2, 2),
        ("2", 2),
        ("stage 2", 2),
        ("phase 2", 2),
        ("research", 2),
        ("sources", 2),
        ("evidence", 2),
        ("plan", 2),
        ("Evidence and plan", 2),
        ("claim graph", 2),
        (3, 3),
        ("3", 3),
        ("stage 3", 3),
        ("phase 3", 3),
        ("draft", 3),
        ("drafting", 3),
        ("writing sheet", 3),
        ("Writing sheet and drafting", 3),
        ("rewrite", 3),
        (4, 4),
        ("4", 4),
        ("stage 4", 4),
        ("phase 4", 4),
        ("verify", 4),
        ("revise", 4),
        ("review", 4),
        ("Verify and revise", 4),
        ("Stage 4 (Verify and revise)", 4),
    ],
)
def test_parse_roll_forward_stage_positive(raw: str | int | None, expected: int) -> None:
    assert parse_roll_forward_stage(raw) == expected
    assert expected in ROLL_FORWARD_STAGE_NAMES


@pytest.mark.parametrize(
    "blocked",
    [
        5,
        "5",
        "stage 5",
        "Phase 5",
        "5 - Compile",
        "compile",
        "export",
        "word",
        "final",
        "complete",
        "finished",
        "done",
        "archive",
    ],
)
def test_parse_roll_forward_stage_refuses_stage_5_compile_jumps(blocked: str | int) -> None:
    with pytest.raises(RollForwardStageError) as exc_info:
        parse_roll_forward_stage(blocked)
    assert exc_info.value.code == "invalid-roll-forward-stage"
    assert "final Word export" in exc_info.value.message
    assert "Stage 4" in exc_info.value.message


@pytest.mark.parametrize(
    "invalid",
    [0, -1, 6, 10, "0", "6", "10", "stage 10", True, False, "nonsense", "jump to moon", 4.5],
)
def test_parse_roll_forward_stage_refuses_out_of_range_and_nonsense(invalid: Any) -> None:
    with pytest.raises(RollForwardStageError) as exc_info:
        parse_roll_forward_stage(invalid)
    assert exc_info.value.code == "invalid-roll-forward-stage"
    assert "Stage 4" in exc_info.value.message
    assert "Stage 1" in exc_info.value.message


# ---------------------------------------------------------------------------
# 3. Edited Word (.docx) Importer & Deterministic Harvard-to-@S# Re-linking
# ---------------------------------------------------------------------------


def test_import_edited_word_manuscript_relinks_citations_preserves_quotes_and_flags_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, _folder, compiled_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9102")
    store = SequenceStore.open_readonly(seq_id)
    contract = store.load_contract()
    evidence = store.load_evidence()
    parent_ms = store.load_latest_manuscript()
    assert evidence is not None
    assert parent_ms is not None

    # Open compiled Version 1 Word file and simulate real student edits in Microsoft Word:
    # 1. Edit Introduction paragraph with a multi-source semicolon citation + 3-author full name
    #    + a direct quote containing an inline citation (quote must stay untouched!).
    # 2. Edit Equity Analysis with a narrative citation with page + an unverified (Unknown, 2025).
    # 3. Add a brand-new section heading "Policy Outlook".
    doc = Document(str(compiled_docx))
    edited_intro = False
    edited_equity = False
    for para in doc.paragraphs:
        if "historic urban centres" in para.text:
            para.text = (
                "Student-edited opening: cordon pricing lowers central traffic and funds buses "
                "(Abulibdeh, 2017, p. 205; González-Aliste, Derpich and López, 2023). "
                'As one analyst wrote, "earlier models (Smith and Jones, 2020) missed shift workers" '
                "(Smith and Jones, 2020, p. 12)."
            )
            edited_intro = True
        elif "strengthens public support" in para.text:
            para.text = (
                "Abulibdeh (2017, p. 222) emphasizes transparent governance after launch. "
                "A recent unverified blog post argues otherwise (Unknown, 2025)."
            )
            edited_equity = True
    assert edited_intro and edited_equity

    # Insert a new section BEFORE References (or test that adding a heading works cleanly).
    # Build a clean copy with Policy Outlook right before References to simulate Word editing.
    edited_path = tmp_path / "URB9102-student-edited.docx"
    # Move References to the end by adding a fresh doc copying paragraphs with Policy Outlook inserted.
    rebuilt = Document()
    inserted_outlook = False
    for para in doc.paragraphs:
        if para.text.strip().casefold() == "references" and not inserted_outlook:
            rebuilt.add_heading("Policy Outlook", level=1)
            rebuilt.add_paragraph(
                "Abulibdeh (2017) suggests phasing cordon rules with clear commuter notice."
            )
            inserted_outlook = True
        style_val = para._p.find(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr/"
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pStyle"
        )
        sid = (
            style_val.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")
            if style_val is not None
            else None
        )
        if sid and sid.casefold().startswith("heading"):
            rebuilt.add_heading(para.text, level=1)
        elif not para.text.strip():
            # Preserve cover page break
            if any(
                br.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}type")
                == "page"
                for br in para._p.iter(
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br"
                )
            ):
                rebuilt.add_page_break()
        else:
            rebuilt.add_paragraph(para.text)
    rebuilt.save(str(edited_path))

    result = import_edited_word_manuscript(
        edited_path,
        sequence_id="URB9102-2",
        contract=contract,
        evidence=evidence,
        parent_manuscript=parent_ms,
    )

    assert result.docx_sha256 == hashlib.sha256(edited_path.read_bytes()).hexdigest()
    assert result.stripped_cover_lines >= 2
    assert result.stripped_reference_lines >= 2
    assert result.relinked_citations >= 4
    assert any("Unknown, 2025" in hit for hit in result.unrecognized_citations)

    ms = result.manuscript
    assert ms.sequence_id == "URB9102-2"
    assert ms.revision == 1
    assert [sec.heading for sec in ms.sections] == [
        "Introduction",
        "Equity Analysis",
        "Policy Outlook",
    ]
    # Original sections preserve parent section_ids; brand-new heading gets fresh sec-<n>.
    assert ms.sections[0].section_id == "sec-intro"
    assert ms.sections[1].section_id == "sec-equity"
    assert ms.sections[2].section_id.startswith("sec-")
    assert ms.sections[2].section_id not in {"sec-intro", "sec-equity"}

    intro_text = " ".join(u.text for p in ms.sections[0].paragraphs for u in p)
    assert "Student-edited opening:" in intro_text
    assert "[@S3, p. 205; @S1]" in intro_text
    # Inside direct quotation marks MUST stay untouched verbatim!
    assert '"earlier models (Smith and Jones, 2020) missed shift workers"' in intro_text
    # Trailing citation outside quotes IS re-linked!
    assert "[@S2, p. 12]" in intro_text
    intro_anchors = extract_citation_anchors(intro_text)
    assert {(a.source_id, a.page) for a in intro_anchors} == {
        ("S3", "205"),
        ("S1", None),
        ("S2", "12"),
    }

    equity_text = " ".join(u.text for p in ms.sections[1].paragraphs for u in p)
    assert "Abulibdeh [@S3, p. 222]" in equity_text
    assert "(Unknown, 2025)" in equity_text  # Left untouched so Gate 1 catches it honestly!

    outlook_text = " ".join(u.text for p in ms.sections[2].paragraphs for u in p)
    assert "@S3 suggests phasing" in outlook_text

    # Stage 4 Gate 1 catches the untouched (Unknown, 2025) citation as citation-raw-author-year!
    gate_report = run_unified_gates(ms, contract=contract, evidence=evidence)
    assert any(b.code == "citation-raw-author-year" for b in gate_report.blockers)


def test_import_edited_word_ambiguous_author_year_never_guesses_and_negative_inputs(
    tmp_path: Path,
) -> None:
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Alpha Congestion Study",
                authors=("Smith, A.",),
                year="2023",
                locator="sources/smith-a.pdf",
                printed_pages=("10",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Beta Congestion Study",
                authors=("Smith, A.",),
                year="2023",
                locator="sources/smith-b.pdf",
                printed_pages=("20",),
            ),
        )
    )
    doc_path = tmp_path / "ambiguous.docx"
    doc = Document()
    doc.add_paragraph("Word count: 25")
    doc.add_paragraph(
        "Unlettered citation stays ambiguous (Smith, 2023), while disambiguated works (Smith, 2023a, p. 10)."
    )
    doc.save(str(doc_path))

    res = import_edited_word_manuscript(
        doc_path,
        sequence_id="URB9103-2",
        contract=None,
        evidence=evidence,
        parent_manuscript=None,
    )
    body_text = " ".join(
        u.text for sec in res.manuscript.sections for p in sec.paragraphs for u in p
    )
    assert "(Smith, 2023)" in body_text  # Ambiguous: NEVER guessed!
    assert "[@S1, p. 10]" in body_text  # Disambiguated 2023a -> S1!
    assert any("Smith, 2023" in h for h in res.unrecognized_citations)

    # Symlink .docx refused.
    sym = tmp_path / "link.docx"
    sym.symlink_to(doc_path)
    with pytest.raises(ValueError, match="symlink"):
        import_edited_word_manuscript(
            sym,
            sequence_id="URB9103-2",
            contract=None,
            evidence=evidence,
            parent_manuscript=None,
        )

    # Missing .docx refused.
    with pytest.raises(FileNotFoundError):
        import_edited_word_manuscript(
            tmp_path / "missing.docx",
            sequence_id="URB9103-2",
            contract=None,
            evidence=evidence,
            parent_manuscript=None,
        )

    # Non-.docx suffix refused.
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.docx"):
        import_edited_word_manuscript(
            txt_file,
            sequence_id="URB9103-2",
            contract=None,
            evidence=evidence,
            parent_manuscript=None,
        )

    # Empty / cover-only .docx refused.
    empty_doc = tmp_path / "empty.docx"
    d_empty = Document()
    d_empty.add_paragraph("Word count: 0")
    d_empty.add_heading("References", level=1)
    d_empty.add_paragraph("Smith, A. (2023) Alpha Congestion Study.")
    d_empty.save(str(empty_doc))
    with pytest.raises(ValueError, match="No essay body paragraphs"):
        import_edited_word_manuscript(
            empty_doc,
            sequence_id="URB9103-2",
            contract=None,
            evidence=evidence,
            parent_manuscript=None,
        )


# ---------------------------------------------------------------------------
# 4. Atomic Roll-Forward Builder Across Stages 1–4 & Full Version 2 Lifecycle
# ---------------------------------------------------------------------------


def test_roll_forward_stage_4_from_edited_docx_to_compiled_v2_without_touching_v1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9104")
    # Also plant a writing-sheet.docx in V1 to prove it is NOT copied into V2.
    (v1_folder / "writing-sheet.docx").write_bytes(b"placeholder-sheet")
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)

    # Prepare an edited Word copy based on V1's compiled docx with one unverified citation.
    edited_docx = tmp_path / "URB9104-edits.docx"
    doc = Document(str(v1_docx))
    for para in doc.paragraphs:
        if "historic urban centres" in para.text:
            para.text = (
                "Revised opening: cordon charges lower weekday car queues (Smith and Jones, 2020, p. 12) "
                "and bus corridors improve peak flows (González-Aliste, Derpich and López, 2023, p. 4). "
                "An unchecked claim sits here (Unknown, 2025)."
            )
            break
    doc.save(str(edited_docx))

    rolled = roll_forward_sequence(
        v1_id,
        target_stage="Stage 4 (Verify and revise)",
        edited_docx_path=edited_docx,
    )
    v2_id = rolled["essay_id"]
    assert v2_id == "URB9104-2"
    assert rolled["parent_id"] == v1_id
    assert rolled["target_stage"] == 4
    assert rolled["stage_label"] == "Verify and revise"
    assert rolled["phase"] == "VERIFY_AND_REVISE"
    assert rolled["from_docx"] is True
    assert rolled["parent_archived"] is True
    assert rolled["relinked_citations"] >= 2
    assert any("Unknown, 2025" in hit for hit in rolled["unrecognized_citations"])

    # Version 1 folder is 100% byte-for-byte untouched!
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # Old compiled deliverables & writing-sheet.docx were NOT copied into Version 2!
    v2_folder = work_dir(v2_id)
    assert not (v2_folder / "URB9104-final.docx").exists()
    assert not (v2_folder / "URB9104-findings.docx").exists()
    assert not (v2_folder / "URB9104-comments.docx").exists()
    assert not (v2_folder / "URB9104-provenance.json").exists()
    assert not (v2_folder / "writing-sheet.docx").exists()
    assert (v2_folder / "imported-edits.docx").is_file()
    assert (v2_folder / "sources" / "gonzalez-2023.pdf").is_file()

    # Old verdicts, approvals, compiled flags, and archived flags are completely cleared in Version 2!
    v2_store = SequenceStore.open_readonly(v2_id)
    assert v2_store.is_version_archived() is False
    assert v2_store.is_compiled_for() is False
    assert v2_store.is_draft_approved_for_compile() is False
    assert v2_store.load_latest_review_verdict() is None
    assert v2_store.list_pending_tx() == []
    assert any(ev["event_type"] == "rolled_forward" for ev in v2_store.list_provenance())

    # Compile preview on Version 2 reports ready=False, review_passed=False, student_approved=False.
    res_prev = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": v2_id})
    assert res_prev.is_error is False
    sc_prev = res_prev.structured_content
    assert sc_prev is not None
    assert sc_prev["phase"] == "VERIFY_AND_REVISE"
    assert sc_prev["data"]["ready"] is False
    assert sc_prev["data"]["review_passed"] is False
    assert sc_prev["data"]["student_approved"] is False
    assert any(b["code"] == "citation-raw-author-year" for b in sc_prev["data"]["blockers"])

    # Fix the unverified citation in sec-intro -> Reviewer PASS -> Stop 4 approve -> Compile Version 2!
    res_fix = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": v2_id,
            "section_id": "sec-intro",
            "heading": "Introduction",
            "body_markdown": (
                "Revised opening: cordon charges lower weekday car queues [@S2, p. 12] "
                "and bus corridors improve peak flows [@S1, p. 4]. "
                "Verified exemptions keep shift workers protected during peak toll hours [@S3, p. 205]."
            ),
        },
    )
    assert res_fix.is_error is False
    assert res_fix.structured_content is not None
    assert res_fix.structured_content["data"]["gate_report"]["passed"] is True

    res_insp_v2 = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": v2_id})
    assert res_insp_v2.is_error is False
    assert res_insp_v2.structured_content is not None
    res_pass = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": v2_id,
            "ir_sha256": res_insp_v2.structured_content["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "Version 2 satisfies both saved rubric criteria.",
            "rubric_rows": [
                {"criterion": "Critical Evaluation", "feedback": "Balanced critique."},
                {"criterion": "Academic Style", "feedback": "Accurate citations."},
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
                for t in res_insp_v2.structured_content["data"]["required_disposition_targets"]
            ],
        },
    )
    assert res_pass.is_error is False
    assert res_pass.structured_content is not None
    assert res_pass.structured_content["data"]["verdict"]["passed"] is True

    res_approve = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": v2_id}
    )
    assert res_approve.is_error is False

    res_compile = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": v2_id})
    assert res_compile.is_error is False
    assert (v2_folder / "URB9104-final.docx").is_file()
    assert SequenceStore.open_readonly(v2_id).is_version_archived() is True
    assert compute_phase(SequenceStore.open_readonly(v2_id)) is Phase.COMPLETE

    # Version 1 is STILL 100% byte-for-byte untouched after Version 2 finished compiling!
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before


def test_roll_forward_stages_1_2_3_resets_and_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9105")
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # Stage 3: Writing sheet and drafting (keeps contract, evidence, claim_graph, plan approval).
    r3 = roll_forward_sequence(v1_id, target_stage=3)
    assert r3["essay_id"] == "URB9105-2"
    assert r3["phase"] == "MICRO_SHEET_AND_DRAFTING"
    s3 = SequenceStore("URB9105-2")
    assert s3.is_plan_approved() is True
    assert s3.is_drafting_reopen_required() is True
    assert compute_phase(s3) is Phase.MICRO_SHEET_AND_DRAFTING
    # Skipping writing sheet or committing a section clears drafting_reopen_required!
    skip_micro_writing_sheet(s3, actor="student")
    assert s3.is_drafting_reopen_required() is False
    assert compute_phase(s3) is Phase.VERIFY_AND_REVISE

    # Stage 2: Evidence and plan (clears plan approval, keeps contract/evidence/claim_graph).
    r2 = roll_forward_sequence(v1_id, target_stage="evidence and plan")
    assert r2["essay_id"] == "URB9105-3"
    assert r2["phase"] == "EVIDENCE_GRAPH"
    s2 = SequenceStore("URB9105-3")
    assert s2.load_contract() is not None
    assert s2.load_evidence() is not None
    assert s2.load_claim_graph() is not None
    assert s2.is_plan_approved() is False
    assert compute_phase(s2) is Phase.EVIDENCE_GRAPH

    # Stage 1: Brief and voice (sets contract_reopen_required, clears plan approval).
    r1 = roll_forward_sequence(v1_id, target_stage="brief")
    assert r1["essay_id"] == "URB9105-4"
    assert r1["phase"] == "INGEST_CONTRACT"
    s1 = SequenceStore("URB9105-4")
    assert s1.is_contract_reopen_required() is True
    assert s1.is_plan_approved() is False
    assert compute_phase(s1) is Phase.INGEST_CONTRACT
    # Re-saving contract clears contract_reopen_required and moves cleanly to EVIDENCE_GRAPH.
    existing_contract = s1.load_contract()
    assert existing_contract is not None
    s1.save_contract(existing_contract, actor="student")
    assert s1.is_contract_reopen_required() is False
    assert compute_phase(s1) is Phase.EVIDENCE_GRAPH

    # Stage 5 jump refused without creating a new version folder!
    with pytest.raises(RollForwardStageError):
        roll_forward_sequence(v1_id, target_stage=5)
    assert not sequence_dir("URB9105", 5).exists()

    # Manually archived module refused!
    arch_res = archive_module_direct("URB9105")
    assert arch_res["ok"] is True
    with pytest.raises(ValueError, match="archived"):
        roll_forward_sequence(v1_id, target_stage=4)

    # Parent V1 remained byte-for-byte untouched across all roll-forwards!
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


# ---------------------------------------------------------------------------
# 5. Security & Immutability Regression Tests (Review Rematch Hardening)
# ---------------------------------------------------------------------------


def test_upload_file_roll_forward_true_refused_on_archived_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9301")
    extra_pdf = tmp_path / "extra.pdf"
    extra_pdf.write_bytes(make_standard_pdf([["1", "Extra paper body."]]))
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)

    res = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "name": "extra.pdf",
            "source_path": str(extra_pdf),
            "rollForward": True,
        },
    )
    assert res.is_error is True
    assert res.structured_content is not None
    assert res.structured_content["error_code"] == "version-archived-readonly"
    assert not (v1_folder / "extra.pdf").exists()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # Also test file_path alias with rollForward=True!
    res_alias = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "name": "extra-alias.pdf",
            "file_path": str(extra_pdf),
            "rollForward": True,
        },
    )
    assert res_alias.is_error is True
    assert res_alias.structured_content is not None
    assert res_alias.structured_content["error_code"] == "version-archived-readonly"
    assert not (v1_folder / "extra-alias.pdf").exists()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before


def test_adversarial_delete_mismatch_and_pre_compile_staged_delete_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Conflicting essay_id/version delete targets and pre-compile staged deletes never delete archived V1."""
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9407")
    # Create an active Version 2 so URB9407-2 exists and is NOT archived.
    rolled = roll_forward_sequence(v1_id, target_stage=4)
    v2_id = rolled["essay_id"]
    assert v2_id == "URB9407-2"
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)

    # 1. Adversarial mismatch with confirm=True: version="1" vs essay_id="URB9407-2" MUST refuse!
    res_mismatch_confirm = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9407",
            "version": "1",
            "essay_id": v2_id,
            "confirm": True,
        },
    )
    assert res_mismatch_confirm.is_error is True
    assert res_mismatch_confirm.structured_content is not None
    assert res_mismatch_confirm.structured_content["error_code"] == "invalid-input"
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 2. Adversarial mismatch on preview (confirm omitted) MUST also refuse!
    res_mismatch_preview = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9407",
            "version": "1",
            "essay_id": v2_id,
        },
    )
    assert res_mismatch_preview.is_error is True
    assert res_mismatch_preview.structured_content is not None
    assert res_mismatch_preview.structured_content["error_code"] == "invalid-input"
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 3. Module-level delete while an archived version exists in the module MUST refuse!
    res_mod_del = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9407",
            "confirm": True,
        },
    )
    assert res_mod_del.is_error is True
    assert res_mod_del.structured_content is not None
    assert res_mod_del.structured_content["error_code"] == "version-archived-readonly"
    assert res_mod_del.structured_content["data"]["folder_path"] == str(essay_dir("URB9407"))
    assert "Finder or File Explorer" in res_mod_del.structured_content["summary"]
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 3b. Direct single-version archived delete MUST refuse with version folder_path hint.
    res_v1_del = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9407",
            "version": "1",
            "confirm": True,
        },
    )
    assert res_v1_del.is_error is True
    assert res_v1_del.structured_content is not None
    assert res_v1_del.structured_content["error_code"] == "version-archived-readonly"
    assert res_v1_del.structured_content["data"]["folder_path"] == str(v1_folder)
    assert "Finder or File Explorer" in res_v1_del.structured_content["summary"]
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 4. Pre-compile staged delete on V2 -> compile & archive V2 -> confirm_action MUST refuse!
    res_stage_del = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "URB9407", "version": "2"},
    )
    assert res_stage_del.is_error is False
    assert res_stage_del.structured_content is not None
    assert res_stage_del.structured_content["data"]["staged"] is True
    staged_tx_id = res_stage_del.structured_content["data"]["tx_id"]

    # Finish reviewing, approving, and compiling V2 so V2 becomes archived!
    v2_ctx = inspect_for_review(v2_id)
    v2_verdict = build_review_verdict(v2_ctx, passed=True)
    record_review_verdict(v2_id, v2_verdict)
    v2_store = SequenceStore(v2_id)
    v2_store.approve_draft_for_compile(v2_verdict.ir_sha256, actor="student")
    compile_deliverables(v2_id, store=v2_store)
    assert SequenceStore.open_readonly(v2_id).is_version_archived() is True
    v2_folder = work_dir(v2_id)
    v2_hashes_before = _snapshot_tree_hashes(v2_folder)

    # Confirming the pre-compile staged delete MUST refuse with version-archived-readonly!
    res_confirm_del = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": v2_id, "tx_id": staged_tx_id},
    )
    assert res_confirm_del.is_error is True
    assert res_confirm_del.structured_content is not None
    assert res_confirm_del.structured_content["error_code"] == "version-archived-readonly"
    assert v2_folder.is_dir()
    assert _snapshot_tree_hashes(v2_folder) == v2_hashes_before

    # Also verify defense-in-depth inside execute_confirmed_payload directly (even if hosted on an unarchived store)!
    from essay_writer.engine.fsm import WorkflowGateError
    from essay_writer.mcp.transactions import execute_confirmed_payload

    v3 = roll_forward_sequence(v2_id, target_stage=4)
    v3_store = SequenceStore(v3["essay_id"])
    with pytest.raises(WorkflowGateError) as exc_info:
        execute_confirmed_payload(
            v3_store,
            {
                "kind": "delete_project",
                "module": "URB9407",
                "where": "grokbot",
                "localPaths": None,
                "version": "1",
            },
        )
    assert exc_info.value.code == "version-archived-readonly"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before


def test_non_canonical_version_numbers_cannot_bypass_archive_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leading-zero and Unicode-digit version tokens ('01', '０１', 'MOD-01') are rejected everywhere."""
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9408")
    v2 = roll_forward_sequence(v1_id, target_stage=4)
    v2_store = SequenceStore(v2["essay_id"])
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)

    # 1. version="01" with confirm=True -> refused, versions/1/ intact!
    res_zero_pad = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "URB9408", "version": "01", "confirm": True},
    )
    assert res_zero_pad.is_error is True
    assert res_zero_pad.structured_content is not None
    assert res_zero_pad.structured_content["error_code"] == "invalid-input"
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 2. essay_id="URB9408-01" with confirm=True -> refused, versions/1/ intact!
    res_id_zero_pad = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "URB9408", "essay_id": "URB9408-01", "confirm": True},
    )
    assert res_id_zero_pad.is_error is True
    assert res_id_zero_pad.structured_content is not None
    assert res_id_zero_pad.structured_content["error_code"] == "invalid-input"
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 3. Unicode fullwidth digits version="０１" with confirm=True -> refused, versions/1/ intact!
    res_unicode_digits = dispatch_writer_tool(
        "essay_project",
        {"action": "delete", "module": "URB9408", "version": "\uff10\uff11", "confirm": True},
    )
    assert res_unicode_digits.is_error is True
    assert res_unicode_digits.structured_content is not None
    assert res_unicode_digits.structured_content["error_code"] == "invalid-input"
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 4. Direct execute_confirmed_payload with "01" and "０１" -> refused, versions/1/ intact!
    from essay_writer.mcp.transactions import execute_confirmed_payload

    for bad_ver in ("01", "\uff10\uff11", "URB9408-01", "URB9408-\uff10\uff11"):
        with pytest.raises(ValueError, match="not a valid version"):
            execute_confirmed_payload(
                v2_store,
                {
                    "kind": "delete_project",
                    "module": "URB9408",
                    "where": "grokbot",
                    "localPaths": None,
                    "version": bad_ver,
                },
            )
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 5. Direct vnext_project_delete & parse_sequence_id reject non-canonical digits too!
    from essay_writer.workspace.vnext_projects import (
        parse_sequence_id,
        vnext_project_delete,
    )

    assert parse_sequence_id("URB9408-01") is None
    assert parse_sequence_id("URB9408-\uff10\uff11") is None
    assert parse_sequence_id("URB9408-1") == ("URB9408", 1)
    for bad_ver in ("01", "\uff10\uff11", "URB9408-01"):
        direct = vnext_project_delete("URB9408", step="save", version=bad_ver)
        assert direct["ok"] is False
        assert direct["refused"] == "version"
    assert v1_folder.is_dir()
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before


def test_db_path_override_cannot_bypass_archived_immutability_on_clone_create_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9302")
    archived_db = str(v1_folder / SEQUENCE_DB_NAME)
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)

    # 1. clone with db_path pointing at archived parent DB MUST refuse & leave V1 untouched!
    res_clone = dispatch_writer_tool(
        "essay_project",
        {
            "action": "clone",
            "module": "URB9302",
            "parent": "1",
            "db_path": archived_db,
        },
    )
    assert res_clone.is_error is True
    assert res_clone.structured_content is not None
    assert res_clone.structured_content["error_code"] == "version-archived-readonly"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is True
    assert SequenceStore.open_readonly(v1_id).get_meta("sequence_id") == v1_id

    # 2. create with db_path pointing at archived parent DB MUST refuse & leave V1 untouched!
    res_create = dispatch_writer_tool(
        "essay_project",
        {
            "action": "create",
            "module": "URB9302",
            "number": 2,
            "db_path": archived_db,
        },
    )
    assert res_create.is_error is True
    assert res_create.structured_content is not None
    assert res_create.structured_content["error_code"] == "version-archived-readonly"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 3. create targeting archived number=1 directly MUST also refuse!
    res_create_same = dispatch_writer_tool(
        "essay_project",
        {
            "action": "create",
            "module": "URB9302",
            "number": 1,
        },
    )
    assert res_create_same.is_error is True
    assert res_create_same.structured_content is not None
    assert res_create_same.structured_content["error_code"] == "version-archived-readonly"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 4. backups mode="create" with db_path pointing at archived V1 MUST refuse & leave V1 untouched!
    res_bkp = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "essay_id": "URB9302-2",
            "mode": "create",
            "db_path": archived_db,
        },
    )
    assert res_bkp.is_error is True
    assert res_bkp.structured_content is not None
    assert res_bkp.structured_content["error_code"] == "version-archived-readonly"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before

    # 5. Legitimate clone WITHOUT rogue db_path STILL works and leaves V1 untouched!
    res_ok_clone = dispatch_writer_tool(
        "essay_project",
        {"action": "clone", "module": "URB9302", "parent": "1"},
    )
    assert res_ok_clone.is_error is False
    assert res_ok_clone.structured_content is not None
    assert res_ok_clone.structured_content["essay_id"] == "URB9302-2"
    assert SequenceStore.open_readonly("URB9302-2").is_version_archived() is False
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is True
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before


def test_roll_forward_refuses_symlinked_child_versions_existing_and_dangling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9303")
    versions_dir = v1_folder.parent
    outside_target = tmp_path / "outside_dir"
    outside_target.mkdir()

    # Case A: versions/2 is a symlink to an existing directory (default numbering AND explicit child_number=2).
    sym_v2 = versions_dir / "2"
    sym_v2.symlink_to(outside_target)
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, target_stage=4)
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, target_stage=4, child_number=2)
    assert not (versions_dir / "3").exists()

    # Case B: versions/2 is a dangling symlink (default numbering AND explicit child_number=2).
    sym_v2.unlink()
    sym_v2.symlink_to(tmp_path / "does_not_exist")
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, target_stage=4)
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, target_stage=4, child_number=2)
    assert not (versions_dir / "3").exists()


def test_import_edited_word_in_place_preserves_word_citation_fields_and_relinks_typed_harvard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Editing a real compiled .docx in place preserves intact Word CITATION XML fields AND re-links new text."""
    seq_id, _folder, compiled_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9304")
    store = SequenceStore.open_readonly(seq_id)
    contract = store.load_contract()
    evidence = store.load_evidence()
    parent_ms = store.load_latest_manuscript()
    assert evidence is not None
    assert parent_ms is not None

    # Open the REAL compiled docx (containing Word CITATION fields!) and edit ONLY the Equity paragraph
    # while leaving the Introduction paragraph's XML CITATION fields completely intact!
    in_place_copy = tmp_path / "URB9304-in-place-edited.docx"
    doc = Document(str(compiled_docx))
    edited = False
    for para in doc.paragraphs:
        if "strengthens public support" in para.text:
            para.text = (
                "Student added note: bus funding builds support (Smith and Jones, 2020, p. 13) "
                "and Abulibdeh (2017, p. 222) highlights clear governance."
            )
            edited = True
    assert edited
    doc.save(str(in_place_copy))

    res = import_edited_word_manuscript(
        in_place_copy,
        sequence_id="URB9304-2",
        contract=contract,
        evidence=evidence,
        parent_manuscript=parent_ms,
    )
    assert res.unrecognized_citations == ()
    assert res.relinked_citations >= 4

    # Introduction kept its intact Word CITATION XML fields re-linked back to [@S2, p. 12] and [@S1, p. 4]!
    intro_text = " ".join(u.text for p in res.manuscript.sections[0].paragraphs for u in p)
    assert "[@S2, p. 12]" in intro_text
    assert "[@S1, p. 4]" in intro_text

    # Equity Analysis re-linked the newly typed plain-text Harvard citations!
    equity_text = " ".join(u.text for p in res.manuscript.sections[1].paragraphs for u in p)
    assert "[@S2, p. 13]" in equity_text
    assert "Abulibdeh [@S3, p. 222]" in equity_text

    # Unified gates pass with zero citation blockers!
    report = run_unified_gates(res.manuscript, contract=contract, evidence=evidence)
    citation_blockers = [b for b in report.blockers if b.gate_group == "citation"]
    assert citation_blockers == []


def test_roll_forward_reads_edited_docx_once_preventing_toctou_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import patch

    from essay_writer.engine import roll_forward as rf_mod

    seq_id, _folder, compiled_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9305")
    original_bytes = compiled_docx.read_bytes()
    alt_doc = Document()
    alt_doc.add_heading("Introduction", level=1)
    alt_doc.add_paragraph("Swapped concurrent file content.")
    alt_path = tmp_path / "swapped-alt.docx"
    alt_doc.save(str(alt_path))
    alt_bytes = alt_path.read_bytes()

    edited_docx = tmp_path / "toctou-edited.docx"
    edited_docx.write_bytes(original_bytes)

    real_import = rf_mod.import_edited_word_manuscript

    def _swap_and_import(path: Path, **kwargs: Any) -> Any:
        Path(path).write_bytes(alt_bytes)
        return real_import(path, **kwargs)

    with patch.object(rf_mod, "import_edited_word_manuscript", side_effect=_swap_and_import):
        rolled = roll_forward_sequence(seq_id, target_stage=4, edited_docx_path=edited_docx)

    stored_copy = sequence_dir("URB9305", 2) / "imported-edits.docx"
    stored_sha = hashlib.sha256(stored_copy.read_bytes()).hexdigest()
    assert stored_sha == rolled["imported_docx_sha256"]
    assert stored_sha == hashlib.sha256(original_bytes).hexdigest()


def test_engine_package_has_zero_direct_docx_imports() -> None:
    """Every module under src/essay_writer/engine/ routes Word operations through word/ helpers."""
    engine_dir = Path(__file__).resolve().parents[1] / "src" / "essay_writer" / "engine"
    offenders: list[tuple[str, str]] = []
    for path in sorted(engine_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "docx" or alias.name.startswith("docx."):
                        offenders.append((path.name, alias.name))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "docx" or mod.startswith("docx."):
                    offenders.append((path.name, mod))
    assert offenders == []


# ---------------------------------------------------------------------------
# 6. Fresh-Start Roll-Forward (fresh_start=True) Core & Store Invariants
# ---------------------------------------------------------------------------


def test_fresh_start_from_compiled_v1_stage2_and_stage1_and_store_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.domain.ir import StylometricProfile
    from essay_writer.engine.fsm import resume_status

    module = "URB9601"
    # Build V1 unarchived first so we can attach a stylometric profile cleanly, then compile + archive.
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    v1_id = f"{module}-1"
    v1_folder = sequence_dir(module, 1)
    v1_folder.mkdir(parents=True, exist_ok=True)

    write_standard_pdf(
        v1_folder,
        "sources/gonzalez-2023.pdf",
        [
            [
                "4",
                "Transit Corridors and Urban Emissions",
                "Dedicated bus lanes reduce central congestion across peak commuter periods.",
            ]
        ],
    )
    store_v1 = SequenceStore(v1_id)
    contract = AssignmentContract(
        brief_sha256="b" * 64,
        rubric_sha256="c" * 64,
        genre="essay",
        question="Evaluate equitable urban congestion pricing.",
        word_band=WordBand(min_words=15, max_words=600, target_words=120),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Critical Evaluation",
                weight_percent=100.0,
                top_band_description="Balanced source critique.",
            ),
        ),
        gather_floor=1,
    )
    store_v1.save_contract(contract, actor="student")
    profile = StylometricProfile(
        mode="esl_plain",
        sample_hashes=("e" * 64,),
        sentence_len_mean=16.0,
        sentence_len_std=3.5,
        clause_depth_mean=1.4,
        nominalization_rate=3.2,
        discourse_marker_rate=18.0,
        passive_voice_ratio=0.1,
        integral_citation_ratio=0.5,
        long_word_rate=6.0,
        scrubbed_excerpts=("Clear student sample sentence.",),
    )
    store_v1.save_profile(profile, actor="student")
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Corridors and Urban Emissions",
                authors=("González-Aliste, P.",),
                year="2023",
                locator="sources/gonzalez-2023.pdf",
                printed_pages=("4",),
                quotes=(
                    "Dedicated bus lanes reduce central congestion across peak commuter periods.",
                ),
                key_findings=("Dedicated bus lanes reduce central congestion.",),
            ),
        )
    )
    verified = verify_and_open_evidence(v1_id, catalog, base_dir=v1_folder)
    store_v1.save_evidence(verified.catalog, actor="assistant")
    graph = ClaimGraph(
        thesis_or_purpose="Dedicated bus lanes ease central peak congestion.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Dedicated bus lanes cut peak congestion.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="4"),),
            ),
        ),
    )
    store_v1.save_claim_graph(graph, actor="assistant")
    store_v1.approve_plan(actor="student")
    skip_micro_writing_sheet(store_v1, actor="student")
    commit_section(
        store_v1,
        "sec-intro",
        "Introduction",
        (
            "Dedicated bus lanes reduce central congestion across peak commuter periods [@S1, p. 4]. "
            "Clear public transit investment helps cities manage commuter demand equitably."
        ),
        title="Urban Congestion Pricing",
    )
    ctx = inspect_for_review(v1_id)
    verdict = build_review_verdict(ctx, passed=True, rubric_rows=contract.rubric_criteria)
    assert verdict.passed is True
    record_review_verdict(v1_id, verdict)
    store_v1.approve_draft_for_compile(verdict.ir_sha256, actor="student")
    compile_deliverables(v1_id, store=store_v1)
    assert store_v1.is_version_archived() is True

    # Plant research/common/brief files and stale artifacts on V1 before snapshotting.
    kept_files: dict[str, bytes] = {
        "brief.pdf": b"%PDF-1.4 brief",
        "rubric.pdf": b"%PDF-1.4 rubric",
        "common-notes.md": b"Common module guidance",
        "extracted-text/gonzalez-2023.txt": b"Extracted source text",
        "search-results.json": b'{"hits": []}',
        "output/research-summary.md": b"Saved research summary",
    }
    (v1_folder / "download-run.json").write_bytes(b'{"downloaded": 1}')
    for rel, content in kept_files.items():
        p = v1_folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    (v1_folder / "writing-sheet.docx").write_bytes(b"stale-sheet")
    (v1_folder / "first-draft.md").write_text("# Old first draft\n", encoding="utf-8")
    (v1_folder / f"{module}-track-changes-v0-to-v1.docx").write_bytes(b"stale-track-changes")

    v1_hashes = _snapshot_tree_hashes(v1_folder)
    v1_prov_before = store_v1.list_provenance()
    v1_contract = store_v1.load_contract()
    v1_profile = store_v1.load_profile()
    v1_evidence = store_v1.load_evidence()
    assert v1_contract is not None and v1_profile is not None and v1_evidence is not None

    # 1. Default fresh_start=True -> V2 at EVIDENCE_GRAPH (Stage 2).
    r2 = roll_forward_sequence(v1_id, fresh_start=True)
    v2_id = r2["essay_id"]
    assert v2_id == f"{module}-2"
    assert r2["target_stage"] == 2
    assert r2["fresh_start"] is True
    assert r2["from_docx"] is False
    assert r2["phase"] == "EVIDENCE_GRAPH"
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    v2_folder = work_dir(v2_id)
    for rel, content in kept_files.items():
        assert (v2_folder / rel).read_bytes() == content, rel
    assert (v2_folder / "sources" / "gonzalez-2023.pdf").is_file()
    for excluded in (
        "writing-sheet.docx",
        "first-draft.md",
        "download-run.json",
        f"{module}-final.docx",
        f"{module}-findings.docx",
        f"{module}-comments.docx",
        f"{module}-provenance.json",
        f"{module}-track-changes-v0-to-v1.docx",
    ):
        assert not (v2_folder / excluded).exists(), excluded

    s2 = SequenceStore.open_readonly(v2_id)
    assert s2.load_contract() == v1_contract
    assert s2.is_contract_reopen_required() is False
    assert s2.load_profile() == v1_profile
    assert s2.load_evidence() == v1_evidence
    assert s2.load_claim_graph() is None
    assert s2.is_plan_approved() is False
    assert s2.load_latest_manuscript() is None
    assert s2.get_writing_sheet_status() == "pending"
    assert s2.load_latest_review_verdict() is None
    assert s2.is_draft_approved_for_compile() is False
    assert s2.is_drafting_reopen_required() is False
    assert s2.is_version_archived() is False
    assert s2.is_compiled_for() is False
    assert s2.list_pending_tx() == []

    v2_prov = s2.list_provenance()
    assert len(v2_prov) == len(v1_prov_before) + 1
    assert v2_prov[:-1] == v1_prov_before
    last_ev = v2_prov[-1]
    assert last_ev["event_type"] == "rolled_forward"
    assert last_ev["actor"] == "student"
    assert last_ev["details"]["fresh_start"] is True
    assert last_ev["details"]["target_stage"] == 2
    assert last_ev["details"]["from_docx"] is False
    assert last_ev["details"]["imported_docx_sha256"] is None
    assert last_ev["details"]["ir_sha256"] is None

    snap = resume_status(s2)
    assert snap.current_phase is Phase.EVIDENCE_GRAPH
    assert snap.plan_approved is False
    assert snap.writing_sheet_status == "pending"
    assert snap.drafted_section_ids == ()
    assert snap.remaining_section_ids == ()
    assert snap.review_passed_for_current_ir is False
    assert snap.draft_approved_for_compile is False
    assert snap.version_archived is False

    # 2. Explicit fresh_start=True, target_stage=1 -> V3 at INGEST_CONTRACT (Stage 1).
    r3 = roll_forward_sequence(v1_id, target_stage=1, fresh_start=True)
    v3_id = r3["essay_id"]
    assert v3_id == f"{module}-3"
    assert r3["target_stage"] == 1
    assert r3["fresh_start"] is True
    assert r3["phase"] == "INGEST_CONTRACT"
    s3 = SequenceStore(v3_id)
    assert s3.is_contract_reopen_required() is True
    assert s3.load_contract() == v1_contract
    assert s3.load_profile() == v1_profile
    assert s3.load_evidence() == v1_evidence
    assert s3.load_claim_graph() is None
    assert s3.load_latest_manuscript() is None
    assert s3.get_writing_sheet_status() == "pending"
    assert s3.list_provenance()[:-1] == v1_prov_before
    assert s3.list_provenance()[-1]["details"]["target_stage"] == 1
    assert s3.list_provenance()[-1]["details"]["fresh_start"] is True
    # Re-saving contract clears reopen flag and advances cleanly to EVIDENCE_GRAPH with cleared plan/draft.
    s3.save_contract(v1_contract, actor="student")
    assert s3.is_contract_reopen_required() is False
    assert compute_phase(s3) is Phase.EVIDENCE_GRAPH
    assert s3.load_claim_graph() is None
    assert s3.load_latest_manuscript() is None

    # 3. Non-fresh-start roll-forward records fresh_start=False in return dict and provenance.
    r4 = roll_forward_sequence(v1_id, target_stage=4, fresh_start=False)
    assert r4["fresh_start"] is False
    s4 = SequenceStore.open_readonly(r4["essay_id"])
    assert s4.list_provenance()[-1]["details"]["fresh_start"] is False

    # 4. Direct SequenceStore.reset_for_roll_forward validation.
    with pytest.raises(TypeError, match="fresh_start"):
        s3.reset_for_roll_forward(
            v3_id,
            target_stage=2,
            parent_id=v1_id,
            fresh_start="yes",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="target_stage"):
        s3.reset_for_roll_forward(v3_id, target_stage=3, parent_id=v1_id, fresh_start=True)
    with pytest.raises(ValueError, match="target_stage"):
        s3.reset_for_roll_forward(v3_id, target_stage=4, parent_id=v1_id, fresh_start=True)
    v1_ms = store_v1.load_latest_manuscript()
    assert v1_ms is not None
    with pytest.raises(ValueError, match="imported_manuscript"):
        s3.reset_for_roll_forward(
            v3_id,
            target_stage=2,
            imported_manuscript=v1_ms,
            parent_id=v1_id,
            fresh_start=True,
        )

    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


def test_fresh_start_from_in_progress_unarchived_v1_and_symlink_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = "URB9602"
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    v1_id = f"{module}-1"
    v1_folder = sequence_dir(module, 1)
    v1_folder.mkdir(parents=True, exist_ok=True)

    write_standard_pdf(
        v1_folder,
        "sources/gonzalez-2023.pdf",
        [
            [
                "4",
                "Transit Corridors",
                "Dedicated bus lanes reduce central congestion across peak commuter periods.",
            ]
        ],
    )
    store_v1 = SequenceStore(v1_id)
    contract = AssignmentContract(
        brief_sha256="d" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Assess urban transit priority lanes.",
        word_band=WordBand(min_words=10, max_words=500, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=1,
    )
    store_v1.save_contract(contract, actor="student")
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Corridors",
                authors=("González-Aliste, P.",),
                year="2023",
                locator="sources/gonzalez-2023.pdf",
                printed_pages=("4",),
                quotes=(
                    "Dedicated bus lanes reduce central congestion across peak commuter periods.",
                ),
                key_findings=("Dedicated bus lanes reduce central congestion.",),
            ),
        )
    )
    verified = verify_and_open_evidence(v1_id, catalog, base_dir=v1_folder)
    store_v1.save_evidence(verified.catalog, actor="assistant")
    store_v1.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Bus lanes cut peak delay.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-intro",
                    claim_text="Bus lanes reduce congestion.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="4"),),
                ),
            ),
        ),
        actor="assistant",
    )
    store_v1.approve_plan(actor="student")
    skip_micro_writing_sheet(store_v1, actor="student")
    commit_section(
        store_v1,
        "sec-intro",
        "Introduction",
        "Dedicated bus lanes reduce central congestion across peak commuter periods [@S1, p. 4].",
    )
    assert store_v1.is_version_archived() is False
    v1_non_db_hashes = {
        k: v for k, v in _snapshot_tree_hashes(v1_folder).items() if k != SEQUENCE_DB_NAME
    }
    v1_manuscript_before = store_v1.load_latest_manuscript()

    r2 = roll_forward_sequence(v1_id, fresh_start=True)
    assert r2["essay_id"] == f"{module}-2"
    assert r2["phase"] == "EVIDENCE_GRAPH"
    assert r2["fresh_start"] is True
    assert r2["parent_archived"] is True
    assert r2["frozen_versions"] == [v1_id]
    s2 = SequenceStore.open_readonly(r2["essay_id"])
    assert s2.load_contract() == contract
    assert s2.load_evidence() == verified.catalog
    assert s2.load_claim_graph() is None
    assert s2.load_latest_manuscript() is None
    assert s2.get_writing_sheet_status() == "pending"
    v1_ro = SequenceStore.open_readonly(v1_id)
    assert v1_ro.is_version_archived() is True
    assert v1_ro.version_archived_info()["reason"] == "superseded"
    assert v1_ro.load_latest_manuscript() == v1_manuscript_before
    assert {
        k: v for k, v in _snapshot_tree_hashes(v1_folder).items() if k != SEQUENCE_DB_NAME
    } == v1_non_db_hashes
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # Symlink refusal still holds on fresh_start=True (existing and dangling child symlinks).
    versions_dir = v1_folder.parent
    outside = tmp_path / "outside-fresh"
    outside.mkdir()
    sym_v3 = versions_dir / "3"
    sym_v3.symlink_to(outside)
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, fresh_start=True)
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, fresh_start=True, child_number=3)
    sym_v3.unlink()
    sym_v3.symlink_to(tmp_path / "dangling-fresh")
    with pytest.raises(ValueError, match="symbolic link"):
        roll_forward_sequence(v1_id, fresh_start=True)
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    # Edited .docx and Stages 3–5 refused cleanly on roll_forward_sequence(..., fresh_start=True).
    dummy_docx = tmp_path / "edited.docx"
    Document().save(str(dummy_docx))
    with pytest.raises(ValueError, match="edited Word"):
        roll_forward_sequence(v1_id, fresh_start=True, edited_docx_path=dummy_docx)
    for bad_stage in (3, 4, 5, "3", "4", "5", "revise"):
        with pytest.raises(RollForwardStageError) as exc_info:
            roll_forward_sequence(v1_id, target_stage=bad_stage, fresh_start=True)
        assert exc_info.value.code == "invalid-roll-forward-stage"
    with pytest.raises(TypeError, match="fresh_start"):
        roll_forward_sequence(v1_id, fresh_start="true")  # type: ignore[arg-type]
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


def test_roll_forward_excludes_decision_audit_sidecars_and_nofollow_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import stat

    from essay_writer.engine.roll_forward import (
        _copy_parent_for_roll_forward,
        _read_regular_file_nofollow,
    )

    module = "URB9603"
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module=module)
    private_sidecars = (
        ".decision-audit-cache.json",
        ".decision-audit-provenance.json",
        ".decision-audit-cache.lock",
        ".decision-audit-provenance.lock",
        ".decision-audit-cache.LOCK",
        "..decision-audit-cache.json.abc123.tmp",
        "..decision-audit-provenance.json.def456.tmp",
        ".sequence.db.abc123.TMP",
    )
    for name in private_sidecars:
        sidecar = v1_folder / name
        sidecar.write_text('{"private": true}\n', encoding="utf-8")
        os.chmod(sidecar, 0o600)

    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # Normal roll-forward excludes all 0600 Decision AI cache/provenance sidecars and locks.
    r2 = roll_forward_sequence(v1_id, target_stage=4, fresh_start=False)
    v2_folder = work_dir(r2["essay_id"])
    for name in private_sidecars:
        assert not (v2_folder / name).exists(), f"normal roll-forward leaked {name}"
        if sys.platform != "win32":
            assert stat.S_IMODE((v1_folder / name).stat().st_mode) == 0o600

    # Fresh-start roll-forward also excludes all 0600 Decision AI sidecars and locks.
    r3 = roll_forward_sequence(v1_id, fresh_start=True)
    v3_folder = work_dir(r3["essay_id"])
    for name in private_sidecars:
        assert not (v3_folder / name).exists(), f"fresh_start roll-forward leaked {name}"
        if sys.platform != "win32":
            assert stat.S_IMODE((v1_folder / name).stat().st_mode) == 0o600

    assert _snapshot_tree_hashes(v1_folder) == v1_hashes

    # _read_regular_file_nofollow reads regular files and returns None for symlinks, dirs, FIFOs, and missing paths.
    reg_file = tmp_path / "regular.txt"
    reg_file.write_bytes(b"hello regular")
    assert _read_regular_file_nofollow(reg_file) == b"hello regular"

    sym_file = tmp_path / "sym.txt"
    sym_file.symlink_to(reg_file)
    assert _read_regular_file_nofollow(sym_file) is None

    dangling_sym = tmp_path / "dangling.txt"
    dangling_sym.symlink_to(tmp_path / "missing-target.txt")
    assert _read_regular_file_nofollow(dangling_sym) is None

    assert _read_regular_file_nofollow(tmp_path) is None
    assert _read_regular_file_nofollow(tmp_path / "does-not-exist.txt") is None

    if hasattr(os, "mkfifo"):
        fifo_path = tmp_path / "pipe.fifo"
        os.mkfifo(fifo_path)
        assert _read_regular_file_nofollow(fifo_path) is None

    # Even when os.O_NOFOLLOW is 0 (as on Windows), is_link() still blocks reading.
    monkeypatch.setattr("essay_writer.engine.roll_forward.is_link", lambda p: p == reg_file)
    monkeypatch.setattr(os, "O_NOFOLLOW", 0, raising=False)
    assert _read_regular_file_nofollow(reg_file) is None

    # _copy_parent_for_roll_forward copies regular files and skips symlinked files safely.
    copy_src = tmp_path / "copy-src"
    copy_dst = tmp_path / "copy-dst"
    copy_src.mkdir()
    (copy_src / "notes.txt").write_bytes(b"keep me")
    (copy_src / "sneaky.txt").symlink_to(reg_file)
    (copy_src / ".Decision-Audit-Cache.JSON").write_bytes(b'{"secret": true}')
    _copy_parent_for_roll_forward(copy_src, copy_dst)
    assert (copy_dst / "notes.txt").read_bytes() == b"keep me"
    assert not (copy_dst / "sneaky.txt").exists()
    assert not (copy_dst / ".Decision-Audit-Cache.JSON").exists()


def test_execute_roll_forward_payload_checks_parent_module_before_unarchive_and_unifies_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.roll_forward import (
        _FRESH_START_DOCX_REFUSAL_MSG,
        execute_roll_forward_payload,
    )
    from essay_writer.workspace.paths import archived_path

    module = "URB9604"
    v1_id, v1_folder, v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module=module)
    arch = archive_module_direct(module)
    assert arch.get("ok") is True
    assert is_archived(module) is True
    marker = archived_path(module)
    marker_bytes = marker.read_bytes()
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    # Mismatched parent_id vs module and malformed parent_id fail BEFORE unarchiving.
    for bad_parent in ("OTHER999-1", "not-a-sequence-id", ""):
        with pytest.raises(ValueError, match=f"does not belong to module {module}"):
            execute_roll_forward_payload(
                {
                    "kind": "reopen_module_roll_forward",
                    "module": module,
                    "parent_id": bad_parent,
                    "target_stage": 4,
                }
            )
        assert is_archived(module) is True
        assert marker.read_bytes() == marker_bytes
        assert not sequence_dir(module, 2).exists()

    # Module string carrying a version suffix also mismatches parent_id[0] before unarchiving.
    with pytest.raises(ValueError, match=f"does not belong to module {v1_id}"):
        execute_roll_forward_payload(
            {
                "kind": "reopen_module_roll_forward",
                "module": v1_id,
                "parent_id": v1_id,
                "target_stage": 4,
            }
        )
    assert is_archived(module) is True
    assert marker.read_bytes() == marker_bytes

    # Tampered fresh_start=True + edited_docx_path (string or non-string) raises exact unified message before unarchiving.
    for bad_edited in (str(v1_docx), 123):
        with pytest.raises(ValueError) as exc_info:
            execute_roll_forward_payload(
                {
                    "kind": "reopen_module_roll_forward",
                    "module": module,
                    "parent_id": v1_id,
                    "fresh_start": True,
                    "target_stage": 2,
                    "edited_docx_path": bad_edited,
                }
            )
        assert str(exc_info.value) == _FRESH_START_DOCX_REFUSAL_MSG
        assert is_archived(module) is True
        assert marker.read_bytes() == marker_bytes
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes


def test_reset_for_roll_forward_refuses_same_id_and_parent_db_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    module = "URB9605"
    v1_id, v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module=module)
    parent_db = v1_folder / SEQUENCE_DB_NAME
    parent_db_bytes = parent_db.read_bytes()

    parent_store = SequenceStore(v1_id)
    with pytest.raises(ValueError, match="child_sequence_id must differ from parent_id"):
        parent_store.reset_for_roll_forward(v1_id, target_stage=2, parent_id=v1_id)

    with pytest.raises(ValueError, match=r"Cannot reset parent sequence\.db in place"):
        parent_store.reset_for_roll_forward(f"{module}-2", target_stage=2, parent_id=v1_id)

    # Calling on SequenceStore(v1_id) with a mismatched parent_id is also refused.
    with pytest.raises(ValueError, match=r"Cannot reset parent sequence\.db in place"):
        parent_store.reset_for_roll_forward(f"{module}-2", target_stage=2, parent_id=f"{module}-99")

    # Non-canonical parent path pointing at parent's sequence.db is also refused.
    dotdot_parent_db = v1_folder.parent / "1" / ".." / "1" / SEQUENCE_DB_NAME
    dotdot_store = SequenceStore(f"{module}-2", db_path=dotdot_parent_db)
    with pytest.raises(ValueError, match=r"Cannot reset parent sequence\.db in place"):
        dotdot_store.reset_for_roll_forward(f"{module}-2", target_stage=2, parent_id=v1_id)

    # Symlink pointing at parent's sequence.db is also refused before touching parent.
    sym_db = tmp_path / "sym-sequence.db"
    sym_db.symlink_to(parent_db)
    sym_store = SequenceStore(f"{module}-2", db_path=sym_db)
    with pytest.raises(ValueError, match=r"Cannot reset parent sequence\.db in place"):
        sym_store.reset_for_roll_forward(f"{module}-2", target_stage=2, parent_id=v1_id)

    # Hard link pointing at parent's sequence.db is also refused before touching parent.
    hardlink_db = tmp_path / "hardlink-sequence.db"
    os.link(parent_db, hardlink_db)
    hardlink_store = SequenceStore(f"{module}-2", db_path=hardlink_db)
    with pytest.raises(ValueError, match=r"Cannot reset parent sequence\.db in place"):
        hardlink_store.reset_for_roll_forward(f"{module}-2", target_stage=2, parent_id=v1_id)

    # Resolution failure fails closed instead of bypassing the parent DB guard.
    orig_resolve = Path.resolve

    def _boom_resolve(self: Path, strict: bool = False) -> Path:
        if self == hardlink_db:
            raise OSError("resolve failed")
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _boom_resolve)
    with pytest.raises(ValueError, match=r"Cannot reset parent sequence\.db in place"):
        hardlink_store.reset_for_roll_forward(f"{module}-2", target_stage=2, parent_id=v1_id)

    assert parent_db.read_bytes() == parent_db_bytes
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is True


def test_roll_forward_sequence_warnings_omit_raw_exception_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Post-publish warnings preserve plain-English meaning without leaking raw exception text."""
    import essay_writer.engine.roll_forward as roll_forward_mod

    v1_id, _v1_folder, _v1_docx = _seed_compiled_v1(tmp_path, monkeypatch, module="URB9606")
    leaks = {
        "pointer": "pointer-boom /Users/alice/private/last.txt",
        "phase": "phase-boom /Users/alice/private/phase.db",
        "comments": "comments-boom /Users/alice/private/comments.db",
        "archive": "archive-boom /Users/alice/private/parent.db",
        "reopen": "reopen-boom /Users/alice/private/child.db",
    }

    def _boom_pointer(_module: str, _num: int) -> None:
        raise OSError(leaks["pointer"])

    def _boom_phase(_store: SequenceStore) -> Any:
        raise RuntimeError(leaks["phase"])

    def _boom_comments(self: SequenceStore) -> list[dict[str, Any]]:
        raise ValueError(leaks["comments"])

    def _boom_archived(self: SequenceStore) -> bool:
        raise RuntimeError(leaks["archive"])

    monkeypatch.setattr(roll_forward_mod, "write_last_saved", _boom_pointer)
    monkeypatch.setattr(roll_forward_mod, "compute_phase", _boom_phase)
    monkeypatch.setattr(SequenceStore, "load_tutor_comments", _boom_comments)
    monkeypatch.setattr(SequenceStore, "is_version_archived", _boom_archived)

    r2 = roll_forward_sequence(v1_id, target_stage=2)
    warnings = r2["warnings"]
    assert any("last-saved version pointer" in w for w in warnings)
    assert any("Could not compute phase" in w for w in warnings)
    assert any("Could not read tutor comments" in w for w in warnings)
    assert any("Could not read archive status" in w for w in warnings)
    for leak in leaks.values():
        assert all(leak not in w for w in warnings)
        assert all("/Users/alice" not in w for w in warnings)

    orig_open_readonly = SequenceStore.open_readonly

    def _boom_reopen(cls: type[SequenceStore], essay_id: str, **kwargs: Any) -> SequenceStore:
        if essay_id.endswith("-3"):
            raise OSError(leaks["reopen"])
        return orig_open_readonly(essay_id, **kwargs)

    monkeypatch.setattr(SequenceStore, "open_readonly", classmethod(_boom_reopen))
    r3 = roll_forward_sequence(v1_id, target_stage=2, child_number=3)
    assert any("read-only" in w for w in r3["warnings"])
    assert all(leaks["reopen"] not in w for w in r3["warnings"])
    assert all("/Users/alice" not in w for w in r3["warnings"])
