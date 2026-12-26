"""TDD tests for Word Track Changes (.docx) auto-generation on V2+ and on-demand version comparison."""

from __future__ import annotations

import hashlib
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from helpers import make_standard_pdf, setup_workspace
from lxml import etree
from openxml_audit import OpenXmlValidator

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
from essay_writer.engine.compiler import (
    CompileError,
    compile_deliverables,
    generate_version_track_changes,
)
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import commit_section, skip_micro_writing_sheet
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.roll_forward import roll_forward_sequence
from essay_writer.mcp.schemas import WRITER_TOOL_SPECS
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
from essay_writer.word.track_changes import (
    TrackChangesSection,
    write_track_changes_docx,
)
from essay_writer.workspace.paths import essay_dir, sequence_dir

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _snapshot_tree_hashes(folder: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name.endswith(".lock"):
            continue
        rel = path.relative_to(folder).as_posix()
        out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _read_document_xml(docx_path: Path) -> etree._Element:
    with zipfile.ZipFile(docx_path, "r") as zf:
        raw = zf.read("word/document.xml")
    return etree.fromstring(raw)


def _assert_clean_submission_docx(docx_path: Path) -> None:
    """Submission <module>-final.docx MUST have zero w:ins, zero w:del, zero comments."""
    with zipfile.ZipFile(docx_path, "r") as zf:
        names = set(zf.namelist())
        assert "word/comments.xml" not in names
        assert not any("comment" in name.casefold() for name in names)
        doc_xml = etree.fromstring(zf.read("word/document.xml"))
    assert doc_xml.findall(f".//{{{_W_NS}}}ins") == []
    assert doc_xml.findall(f".//{{{_W_NS}}}del") == []
    assert doc_xml.findall(f".//{{{_W_NS}}}delText") == []
    assert doc_xml.findall(f".//{{{_W_NS}}}commentReference") == []
    validation = OpenXmlValidator().validate(str(docx_path))
    assert validation.is_valid, [str(e) for e in validation.errors]


def _assert_valid_track_changes_docx(docx_path: Path) -> etree._Element:
    assert docx_path.is_file()
    validation = OpenXmlValidator().validate(str(docx_path))
    assert validation.is_valid, [str(e) for e in validation.errors]
    return _read_document_xml(docx_path)


def _seed_compiled_v1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "TRK1001",
) -> tuple[Path, str, Path, Any]:
    root = setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    sources = folder / "sources"
    sources.mkdir(parents=True, exist_ok=True)

    (sources / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing in Practice",
                    "Peak private car traffic fell 18 percent across central districts.",
                ],
                [
                    "13",
                    "Dedicated bus corridors improved average peak speeds.",
                ],
            ]
        )
    )
    (sources / "jones-2024.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "5",
                    "Equitable Transit Finance",
                    "Targeted bus fare rebates offset regressive costs for shift workers.",
                ],
                [
                    "6",
                    "Transparent public reporting sustains commuter trust after launch.",
                ],
            ]
        )
    )

    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate equitable urban congestion pricing and transit investment.",
        word_band=WordBand(min_words=15, max_words=600, target_words=120),
        cover_spec=CoverSpec(
            required_fields=("Module",),
            field_values=(("Module", f"{module} Urban Policy"),),
        ),
        required_headings=("Introduction", "Equity Analysis"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical Evaluation",
                weight_percent=100.0,
                top_band_description="Integrates empirical sources cleanly.",
            ),
        ),
        gather_floor=2,
    )
    store.save_contract(contract, actor="student")

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/example.trk1",
                locator="sources/smith-2023.pdf",
                printed_pages=("12", "13"),
                quotes=("Peak private car traffic fell 18 percent across central districts.",),
                key_findings=("Peak car traffic fell 18 percent.",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Equitable Transit Finance",
                authors=("Jones, A.",),
                year="2024",
                doi="10.1000/example.trk2",
                locator="sources/jones-2024.pdf",
                printed_pages=("5", "6"),
                quotes=("Targeted bus fare rebates offset regressive costs for shift workers.",),
                key_findings=("Targeted bus rebates protect lower-income commuters.",),
            ),
        )
    )
    verified = verify_and_open_evidence(seq_id, catalog, base_dir=folder)
    store.save_evidence(verified.catalog, actor="assistant")

    graph = ClaimGraph(
        thesis_or_purpose="Cordon pricing cuts central traffic fairly when paired with bus rebates.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-intro",
                claim_text="Peak traffic drops when cordon pricing launches.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-equity",
                claim_text="Targeted bus rebates protect shift workers.",
                rhetorical_move="synthesis",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="5"),),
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
            "Urban cordon pricing cuts weekday vehicle traffic across inner districts [@S1, p. 12]. "
            "Priority bus corridors maintain faster commuter flows during peak hours [@S1, p. 13]."
        ),
        title="Equitable Urban Congestion Pricing",
    )
    commit_section(
        store,
        "sec-equity",
        "Equity Analysis",
        (
            "Targeted bus fare rebates protect shift workers from regressive travel costs [@S2, p. 5]. "
            "Clear public reporting helps sustain commuter trust after launch [@S2, p. 6]."
        ),
    )

    ctx = inspect_for_review(seq_id)
    verdict = build_review_verdict(ctx, passed=True, rubric_rows=contract.rubric_criteria)
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(verdict.ir_sha256, actor="student")
    compiled = compile_deliverables(seq_id, store=store)
    return root, seq_id, folder, compiled


def _roll_forward_edit_and_compile(
    parent_id: str,
    *,
    intro_body: str,
    equity_body: str,
    extra_section: tuple[str, str, str] | None = None,
    use_mcp: bool = False,
    copy_to_documents: bool = False,
    documents_dir: Path | None = None,
) -> tuple[str, Path, Any]:
    rolled = roll_forward_sequence(parent_id, target_stage="Stage 4 (Verify and revise)")
    new_id = rolled["essay_id"]
    new_folder = sequence_dir(new_id.rsplit("-", 1)[0], int(new_id.rsplit("-", 1)[1]))
    store = SequenceStore(new_id)
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        intro_body,
        title="Equitable Urban Congestion Pricing",
    )
    commit_section(store, "sec-equity", "Equity Analysis", equity_body)
    if extra_section is not None:
        commit_section(store, extra_section[0], extra_section[1], extra_section[2])

    contract = store.load_contract()
    ctx = inspect_for_review(new_id)
    verdict = build_review_verdict(
        ctx,
        passed=True,
        rubric_rows=contract.rubric_criteria if contract is not None else (),
    )
    record_review_verdict(new_id, verdict)
    store.approve_draft_for_compile(verdict.ir_sha256, actor="student")

    if use_mcp:
        mcp_args: dict[str, Any] = {"action": "compile", "essay_id": new_id}
        if copy_to_documents:
            mcp_args["copy_to_documents"] = True
        if documents_dir is not None:
            mcp_args["documents_dir"] = str(documents_dir)
        res = dispatch_writer_tool("essay_compile", mcp_args)
        assert res.is_error is False, res.structured_content
        return new_id, new_folder, res

    compiled = compile_deliverables(new_id, store=store)
    return new_id, new_folder, compiled


# ---------------------------------------------------------------------------
# 1. Native OOXML Track Changes Generator (word/track_changes.py)
# ---------------------------------------------------------------------------


def test_write_track_changes_docx_native_ooxml_sections_sanitization_and_bounds(
    tmp_path: Path,
) -> None:
    out_path = tmp_path / "BUS101-track-changes-v1-to-v2.docx"
    from_sections = (
        TrackChangesSection(
            heading="Introduction",
            paragraphs=(
                "Urban cordon pricing cuts weekday vehicle traffic.",
                "Old paragraph slated for removal.",
            ),
        ),
        TrackChangesSection(
            heading="Removed Section",
            paragraphs=("This entire section disappeared in version two.",),
        ),
    )
    to_sections = (
        TrackChangesSection(
            heading="Introduction",
            paragraphs=("Urban cordon pricing sharply reduces weekday car traffic.\x00\u202e",),
        ),
        TrackChangesSection(
            heading="Policy Outlook",
            paragraphs=("Brand new forward-looking recommendation for local councils.",),
        ),
    )

    stats = write_track_changes_docx(
        out_path,
        module="BUS101",
        from_version=1,
        to_version=2,
        from_sections=from_sections,
        to_sections=to_sections,
        author="Essay Writer\u202e",
        date_utc="2026-12-15T10:00:00Z",
    )

    assert stats.output_path == out_path
    assert stats.sha256 == hashlib.sha256(out_path.read_bytes()).hexdigest()
    assert stats.insertions > 0
    assert stats.deletions > 0
    assert stats.changed_paragraphs >= 3

    doc_xml = _assert_valid_track_changes_docx(out_path)
    ins_nodes = doc_xml.findall(f".//{{{_W_NS}}}ins")
    del_nodes = doc_xml.findall(f".//{{{_W_NS}}}del")
    assert len(ins_nodes) >= 2
    assert len(del_nodes) >= 2

    seen_ids: set[str] = set()
    for node in (*ins_nodes, *del_nodes):
        rev_id = node.get(f"{{{_W_NS}}}id")
        author = node.get(f"{{{_W_NS}}}author")
        date_val = node.get(f"{{{_W_NS}}}date")
        assert rev_id is not None and rev_id.isdigit()
        assert rev_id not in seen_ids
        seen_ids.add(rev_id)
        assert author == "Essay Writer"
        assert date_val == "2026-12-15T10:00:00Z"

    # Inserted runs use <w:t xml:space="preserve">; deleted runs use <w:delText xml:space="preserve"> (never <w:t>).
    ins_texts: list[str] = []
    for ins in ins_nodes:
        t_els = ins.findall(f".//{{{_W_NS}}}t")
        assert t_els
        for t_el in t_els:
            assert t_el.get(_XML_SPACE) == "preserve"
            ins_texts.append(t_el.text or "")
    del_texts: list[str] = []
    for dele in del_nodes:
        assert dele.findall(f".//{{{_W_NS}}}t") == []
        dt_els = dele.findall(f".//{{{_W_NS}}}delText")
        assert dt_els
        for dt_el in dt_els:
            assert dt_el.get(_XML_SPACE) == "preserve"
            del_texts.append(dt_el.text or "")

    joined_ins = "".join(ins_texts)
    joined_del = "".join(del_texts)
    assert "sharply" in joined_ins
    assert "reduces" in joined_ins
    assert "Policy Outlook" in joined_ins
    assert "cuts" in joined_del
    assert "Removed Section" in joined_del

    # Control and BiDi characters are stripped everywhere in XML.
    raw_xml = etree.tostring(doc_xml, encoding="unicode")
    assert "\u202e" not in raw_xml
    assert "\x00" not in raw_xml

    # Crisp banner and revision-aware accepted + rejected prose reconstruction.
    doc = open_docx_safe(out_path)
    all_accepted = "\n".join(paragraph_text(p) for p in doc.paragraphs)
    assert "Track Changes: Version 1 -> Version 2" in all_accepted
    assert "Urban cordon pricing sharply reduces weekday car traffic." in all_accepted
    assert "Old paragraph slated for removal." not in all_accepted

    # Rejecting all Track Changes (keeping unchanged + w:delText, excluding w:ins) reconstructs V1 prose!
    def _rejected_text(p_el: etree._Element) -> str:
        chunks: list[str] = []
        for child in p_el:
            if child.tag == f"{{{_W_NS}}}ins":
                continue
            if child.tag == f"{{{_W_NS}}}del":
                chunks.extend(el.text or "" for el in child.findall(f".//{{{_W_NS}}}delText"))
            elif child.tag == f"{{{_W_NS}}}r":
                chunks.extend(el.text or "" for el in child.findall(f".//{{{_W_NS}}}t"))
        return "".join(chunks)

    all_rejected = "\n".join(_rejected_text(p._p) for p in doc.paragraphs)
    assert "Urban cordon pricing cuts weekday vehicle traffic." in all_rejected
    assert "Old paragraph slated for removal." in all_rejected
    assert "Removed Section" in all_rejected
    assert "Policy Outlook" not in all_rejected

    # Symlink target is refused and never overwritten.
    real_victim = tmp_path / "victim.docx"
    real_victim.write_bytes(b"original-protected-bytes")
    sym_target = tmp_path / "symlink.docx"
    sym_target.symlink_to(real_victim)
    with pytest.raises(OSError, match="symlink"):
        write_track_changes_docx(
            sym_target,
            module="BUS101",
            from_version=1,
            to_version=2,
            from_sections=from_sections,
            to_sections=to_sections,
        )
    assert real_victim.read_bytes() == b"original-protected-bytes"


def test_write_track_changes_docx_identical_and_bounded_pathological_input(tmp_path: Path) -> None:
    same_sections = (
        TrackChangesSection(heading="Introduction", paragraphs=("Exact matching sentence.",)),
    )
    same_path = tmp_path / "same.docx"
    same_stats = write_track_changes_docx(
        same_path,
        module="BUS101",
        from_version=1,
        to_version=2,
        from_sections=same_sections,
        to_sections=same_sections,
    )
    assert same_stats.insertions == 0
    assert same_stats.deletions == 0
    same_xml = _assert_valid_track_changes_docx(same_path)
    assert same_xml.findall(f".//{{{_W_NS}}}ins") == []
    assert same_xml.findall(f".//{{{_W_NS}}}del") == []

    # Pathological large paragraph completes rapidly via safe bounded fallback.
    big_old = " ".join(f"alpha{i}" for i in range(2500))
    big_new = " ".join(f"beta{i}" for i in range(2500))
    big_path = tmp_path / "big.docx"
    t0 = time.process_time()
    big_stats = write_track_changes_docx(
        big_path,
        module="BUS101",
        from_version=1,
        to_version=2,
        from_sections=(TrackChangesSection(heading="Large", paragraphs=(big_old,)),),
        to_sections=(TrackChangesSection(heading="Large", paragraphs=(big_new,)),),
    )
    elapsed = time.process_time() - t0
    assert elapsed < 3.0
    assert big_stats.insertions > 0
    assert big_stats.deletions > 0
    _assert_valid_track_changes_docx(big_path)


# ---------------------------------------------------------------------------
# 2. V1 Clean Compile (No Track Changes) & V2 Auto-Created Track Changes
# ---------------------------------------------------------------------------


def test_v1_compile_has_no_track_changes_and_v2_compile_auto_creates_without_touching_v1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, v1_id, v1_folder, v1_compiled = _seed_compiled_v1(
        tmp_path, monkeypatch, module="TRK2001"
    )

    # V1: <module>-final.docx is 100% clean AND no Track Changes file exists.
    _assert_clean_submission_docx(v1_compiled.docx_path)
    assert v1_compiled.track_changes_path is None
    assert v1_compiled.track_changes_sha256 is None
    assert list(v1_folder.glob("*track-changes*")) == []
    assert "track_changes_path" not in v1_compiled.to_dict()

    # Freeze snapshot of V1 archive before V2 lifecycle & compile.
    v1_hashes_before = _snapshot_tree_hashes(v1_folder)
    v1_db_before = (v1_folder / SEQUENCE_DB_NAME).read_bytes()

    # Prepare Documents handoff directory for V2 copy_to_documents=True.
    docs_dir = tmp_path / "StudentDocs"
    docs_dir.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(docs_dir))

    v2_id, v2_folder, v2_mcp_res = _roll_forward_edit_and_compile(
        v1_id,
        intro_body=(
            "Urban cordon pricing dramatically lowers weekday vehicle congestion across central "
            "districts [@S1, p. 12]. Dedicated bus corridors improve peak speeds [@S1, p. 13]."
        ),
        equity_body=(
            "Targeted bus fare rebates protect shift workers from regressive travel costs [@S2, p. 5]. "
            "Clear public reporting helps sustain commuter trust after launch [@S2, p. 6]."
        ),
        use_mcp=True,
        copy_to_documents=True,
        documents_dir=docs_dir,
    )

    assert v2_id == "TRK2001-2"
    sc = v2_mcp_res.structured_content
    assert sc is not None
    assert sc["ok"] is True

    v2_final = v2_folder / "TRK2001-final.docx"
    v2_tc = v2_folder / "TRK2001-track-changes-v1-to-v2.docx"
    assert v2_final.is_file()
    assert v2_tc.is_file()

    # V2 submission file stays 100% spotless (zero w:ins/w:del/comments).
    _assert_clean_submission_docx(v2_final)

    # V2 Track Changes file contains valid native OOXML redlines showing V1 -> V2 changes.
    tc_xml = _assert_valid_track_changes_docx(v2_tc)
    ins_text = "".join(el.text or "" for el in tc_xml.findall(f".//{{{_W_NS}}}ins//{{{_W_NS}}}t"))
    del_text = "".join(
        el.text or "" for el in tc_xml.findall(f".//{{{_W_NS}}}del//{{{_W_NS}}}delText")
    )
    assert "dramatically" in ins_text
    assert "lowers" in ins_text
    assert "cuts" in del_text

    # MCP reply surfaces track_changes_path and copy_to_documents mirrored it alongside -final.docx.
    deliverables = sc["data"]["deliverables"]
    assert deliverables["track_changes_path"] == str(v2_tc)
    assert deliverables["track_changes_sha256"] == hashlib.sha256(v2_tc.read_bytes()).hexdigest()
    assert sc["data"]["track_changes_path"] == str(v2_tc)
    assert v2_tc.name in sc["summary"]

    assert (docs_dir / "TRK2001-final.docx").is_file()
    assert (docs_dir / "TRK2001-track-changes-v1-to-v2.docx").is_file()
    _assert_clean_submission_docx(docs_dir / "TRK2001-final.docx")

    # V1 archive stayed 100% byte-for-byte identical and archived read-only!
    assert (v1_folder / SEQUENCE_DB_NAME).read_bytes() == v1_db_before
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes_before
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is True

    # V2 is also archived and its compiled deliverables record includes track_changes_path.
    v2_ro = SequenceStore.open_readonly(v2_id)
    assert v2_ro.is_version_archived() is True
    assert v2_ro.load_compiled_deliverables().get("track_changes_path") == str(v2_tc)


# ---------------------------------------------------------------------------
# 3. Multi-Version On-Demand Read-Only Compare (V1 -> V3) & Refusals
# ---------------------------------------------------------------------------


def test_on_demand_any_two_version_compare_keeps_all_archives_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, v1_id, v1_folder, _v1_compiled = _seed_compiled_v1(
        tmp_path, monkeypatch, module="TRK3001"
    )
    v2_id, v2_folder, _v2_compiled = _roll_forward_edit_and_compile(
        v1_id,
        intro_body=(
            "Urban cordon pricing significantly reduces weekday car traffic [@S1, p. 12]. "
            "Priority bus corridors maintain faster commuter flows during peak hours [@S1, p. 13]."
        ),
        equity_body=(
            "Targeted bus fare rebates protect shift workers from regressive travel costs [@S2, p. 5]. "
            "Clear public reporting helps sustain commuter trust after launch [@S2, p. 6]."
        ),
    )
    v3_id, v3_folder, _v3_compiled = _roll_forward_edit_and_compile(
        v2_id,
        intro_body=(
            "Metropolitan cordon pricing dramatically curbs weekday car congestion [@S1, p. 12]. "
            "Dedicated bus corridors accelerate morning commutes [@S1, p. 13]."
        ),
        equity_body=(
            "Targeted bus fare rebates safeguard shift workers from unfair travel burdens [@S2, p. 5]. "
            "Transparent governance keeps public trust strong after launch [@S2, p. 6]."
        ),
        extra_section=(
            "sec-outlook",
            "Policy Outlook",
            "Phased cordon rollouts strengthen regional transit equity [@S2, p. 6].",
        ),
    )
    assert v3_id == "TRK3001-3"

    # Snapshot ALL THREE archived version trees before on-demand comparison!
    v1_hashes = _snapshot_tree_hashes(v1_folder)
    v2_hashes = _snapshot_tree_hashes(v2_folder)
    v3_hashes = _snapshot_tree_hashes(v3_folder)

    docs_dir = tmp_path / "StudentDocs"
    docs_dir.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(docs_dir))

    # On-demand MCP compare V1 -> V3 (works with archived versions!).
    res = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": "TRK3001",
            "from_version": 1,
            "to_version": 3,
            "copy_to_documents": True,
            "documents_dir": str(docs_dir),
        },
    )
    assert res.is_error is False, res.structured_content
    sc = res.structured_content
    assert sc is not None
    expected_tc = essay_dir("TRK3001") / "comparisons" / "TRK3001-track-changes-v1-to-v3.docx"
    assert expected_tc.is_file()
    assert sc["data"]["track_changes_path"] == str(expected_tc)
    assert sc["data"]["from_version"] == 1
    assert sc["data"]["to_version"] == 3
    assert sc["data"]["insertions"] > 0
    assert sc["data"]["deletions"] > 0

    tc_xml = _assert_valid_track_changes_docx(expected_tc)
    ins_text = "".join(el.text or "" for el in tc_xml.findall(f".//{{{_W_NS}}}ins//{{{_W_NS}}}t"))
    del_text = "".join(
        el.text or "" for el in tc_xml.findall(f".//{{{_W_NS}}}del//{{{_W_NS}}}delText")
    )
    assert "Metropolitan" in ins_text
    assert "Policy Outlook" in ins_text
    assert "Urban" in del_text

    # Mirrored cleanly to Documents.
    assert (docs_dir / "TRK3001-track-changes-v1-to-v3.docx").is_file()

    # Also test direct Python helper with string versions (V2 -> V3).
    direct = generate_version_track_changes(root, "TRK3001-3", "2", "3")
    direct_path = Path(direct["track_changes_path"])
    assert (
        direct_path == essay_dir("TRK3001") / "comparisons" / "TRK3001-track-changes-v2-to-v3.docx"
    )
    _assert_valid_track_changes_docx(direct_path)

    # ALL THREE archived version folders stayed 100% byte-for-byte identical!
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes
    assert _snapshot_tree_hashes(v2_folder) == v2_hashes
    assert _snapshot_tree_hashes(v3_folder) == v3_hashes


def test_on_demand_compare_refusals_invalid_missing_same_traversal_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, v1_id, v1_folder, _v1_compiled = _seed_compiled_v1(
        tmp_path, monkeypatch, module="TRK4001"
    )
    _v2_id, _v2_folder, _v2_compiled = _roll_forward_edit_and_compile(
        v1_id,
        intro_body=(
            "Urban cordon pricing reduces weekday car queues across central zones [@S1, p. 12]. "
            "Dedicated bus lanes keep peak travel reliable [@S1, p. 13]."
        ),
        equity_body=(
            "Targeted bus fare rebates protect shift workers [@S2, p. 5]. "
            "Transparent public reporting sustains commuter trust [@S2, p. 6]."
        ),
    )

    # Create an empty version 3 folder with no draft or compiled docx.
    empty_v3 = sequence_dir("TRK4001", 3)
    empty_v3.mkdir(parents=True, exist_ok=True)

    # Missing version -> calm refusal listing available versions (Version 1, Version 2).
    res_missing = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": "TRK4001",
            "from_version": 1,
            "to_version": 9,
        },
    )
    assert res_missing.is_error is True
    sc_missing = res_missing.structured_content
    assert sc_missing is not None
    assert "Version 1" in sc_missing["summary"]
    assert "Version 2" in sc_missing["summary"]
    assert sc_missing["data"]["available_versions"] == [1, 2]

    # Empty version without draft -> calm refusal listing available saved versions.
    res_empty = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": "TRK4001",
            "from_version": 1,
            "to_version": 3,
        },
    )
    assert res_empty.is_error is True
    assert res_empty.structured_content is not None
    assert "Version 1" in res_empty.structured_content["summary"]
    assert "Version 2" in res_empty.structured_content["summary"]

    # Same version -> calm refusal listing available versions.
    res_same = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": "TRK4001",
            "from_version": 2,
            "to_version": 2,
        },
    )
    assert res_same.is_error is True
    assert res_same.structured_content is not None
    assert "different" in res_same.structured_content["summary"].casefold()

    # Invalid / non-canonical / traversal version inputs -> refused.
    for bad_ver in ("01", "0", "-1", "../1", "1/../../etc", "v1", True, "", None):
        res_bad = dispatch_writer_tool(
            "essay_compile",
            {
                "action": "track_changes",
                "essay_id": "TRK4001",
                "from_version": bad_ver,
                "to_version": 2,
            },
        )
        assert res_bad.is_error is True, f"Expected refusal for from_version={bad_ver!r}"
        assert res_bad.structured_content is not None
        assert "Version 1" in res_bad.structured_content["summary"]

    # Explicit output_dir pointing inside an archived version folder MUST be refused!
    with pytest.raises(CompileError) as exc_archived_out:
        generate_version_track_changes(root, "TRK4001", 1, 2, output_dir=v1_folder)
    assert exc_archived_out.value.code == "invalid-output-dir"

    # Explicit output_dir outside module folder MUST be refused!
    with pytest.raises(CompileError) as exc_escape_out:
        generate_version_track_changes(root, "TRK4001", 1, 2, output_dir=tmp_path)
    assert exc_escape_out.value.code == "invalid-output-dir"

    # Symlinked comparisons directory MUST be refused!
    outside = tmp_path / "outside"
    outside.mkdir()
    comp_dir = essay_dir("TRK4001") / "comparisons"
    comp_dir.symlink_to(outside)
    with pytest.raises(CompileError):
        generate_version_track_changes(root, "TRK4001", 1, 2)
    assert list(outside.iterdir()) == []
    comp_dir.unlink()

    # Unsafe copy_to_documents target returns a clean MCP refusal (never crashes).
    res_bad_docs = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": "TRK4001",
            "from_version": 1,
            "to_version": 2,
            "copy_to_documents": True,
            "documents_dir": "/etc",
        },
    )
    assert res_bad_docs.is_error is True
    assert res_bad_docs.structured_content is not None
    assert res_bad_docs.structured_content["error_code"] == "invalid-input"


def test_on_demand_compare_archived_v1_against_uncompiled_v2_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, v1_id, v1_folder, _v1_compiled = _seed_compiled_v1(
        tmp_path, monkeypatch, module="TRK5001"
    )
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    rolled = roll_forward_sequence(v1_id, target_stage="Stage 4 (Verify and revise)")
    v2_id = rolled["essay_id"]
    v2_folder = sequence_dir("TRK5001", 2)
    store = SequenceStore(v2_id)
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        (
            "Urban cordon pricing cuts weekday vehicle traffic across inner districts [@S1, p. 12]. "
            "Upgraded bus corridors maintain faster commuter flows during peak hours [@S1, p. 13]."
        ),
        title="Equitable Urban Congestion Pricing",
    )
    v2_hashes = _snapshot_tree_hashes(v2_folder)

    # Compare compiled V1 against uncompiled V2 draft: both read from ManuscriptIR so
    # unchanged [@S1, p. 12] stays unchanged (zero spurious citation format diffs!).
    res = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "track_changes",
            "essay_id": "TRK5001",
            "from_version": 1,
            "to_version": 2,
        },
    )
    assert res.is_error is False, res.structured_content
    sc = res.structured_content
    assert sc is not None
    out_path = Path(sc["data"]["track_changes_path"])
    tc_xml = _assert_valid_track_changes_docx(out_path)
    ins_text = "".join(el.text or "" for el in tc_xml.findall(f".//{{{_W_NS}}}ins//{{{_W_NS}}}t"))
    del_text = "".join(
        el.text or "" for el in tc_xml.findall(f".//{{{_W_NS}}}del//{{{_W_NS}}}delText")
    )
    assert "Upgraded" in ins_text
    assert "Priority" in del_text
    assert "@S1" not in ins_text and "@S1" not in del_text
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes
    assert _snapshot_tree_hashes(v2_folder) == v2_hashes


def test_track_changes_preserves_unicode_underscores_large_fallback_and_del_breaks(
    tmp_path: Path,
) -> None:
    from essay_writer.word.track_changes import MAX_WORD_DIFF_TOKENS

    old_unicode = "Müller studied café naïve résumé 日本語 foo_bar in 2020."
    new_unicode = "Müller studied café naïve résumé 日本語 foo_bar in 2021."
    out_uni = tmp_path / "unicode-tc.docx"
    stats_uni = write_track_changes_docx(
        out_uni,
        module="UNI101",
        from_version=1,
        to_version=2,
        from_sections=[TrackChangesSection(heading="Findings", paragraphs=(old_unicode,))],
        to_sections=[TrackChangesSection(heading="Findings", paragraphs=(new_unicode,))],
    )
    assert stats_uni.insertions == 1
    assert stats_uni.deletions == 1
    uni_xml = _assert_valid_track_changes_docx(out_uni)
    accepted = "".join(
        el.text or ""
        for p in uni_xml.findall(f".//{{{_W_NS}}}body/{{{_W_NS}}}p")
        for el in p.iter()
        if el.tag == f"{{{_W_NS}}}t"
        and not any(anc.tag == f"{{{_W_NS}}}del" for anc in el.iterancestors())
    )
    assert "Müller studied café naïve résumé 日本語 foo_bar in 2021." in accepted

    out_cjk = tmp_path / "cjk-tc.docx"
    stats_cjk = write_track_changes_docx(
        out_cjk,
        module="UNI102",
        from_version=1,
        to_version=2,
        from_sections=[TrackChangesSection(heading="概要", paragraphs=("日本語の文章です。",))],
        to_sections=[
            TrackChangesSection(heading="概要", paragraphs=("改訂された日本語の文章です。",))
        ],
    )
    assert stats_cjk.insertions >= 1
    assert stats_cjk.deletions >= 1
    assert stats_cjk.changed_paragraphs == 1

    # Large fallback (> MAX_WORD_DIFF_TOKENS) must still keep Unicode words intact.
    prefix = " ".join(f"w{i}" for i in range(MAX_WORD_DIFF_TOKENS + 50))
    out_large = tmp_path / "large-unicode-tc.docx"
    write_track_changes_docx(
        out_large,
        module="UNI103",
        from_version=1,
        to_version=2,
        from_sections=[
            TrackChangesSection(heading="Data", paragraphs=(f"{prefix} Müller résumé.",))
        ],
        to_sections=[
            TrackChangesSection(heading="Data", paragraphs=(f"{prefix} Müller résumé revised.",))
        ],
    )
    large_xml = _assert_valid_track_changes_docx(out_large)
    large_accepted = "".join(
        el.text or ""
        for el in large_xml.iter(f"{{{_W_NS}}}t")
        if not any(anc.tag == f"{{{_W_NS}}}del" for anc in el.iterancestors())
    )
    assert "Müller résumé revised." in large_accepted

    # Deleted line breaks and tabs emit <w:br/> and <w:tab/> instead of raw control chars in w:delText.
    out_br = tmp_path / "del-breaks-tc.docx"
    write_track_changes_docx(
        out_br,
        module="UNI104",
        from_version=1,
        to_version=2,
        from_sections=[TrackChangesSection(heading="Lines", paragraphs=("Alpha\nBeta\tEnd",))],
        to_sections=[TrackChangesSection(heading="Lines", paragraphs=("Gamma",))],
    )
    br_xml = _assert_valid_track_changes_docx(out_br)
    del_nodes = br_xml.findall(f".//{{{_W_NS}}}del")
    assert del_nodes
    del_texts = [el.text or "" for d in del_nodes for el in d.findall(f".//{{{_W_NS}}}delText")]
    assert all("\n" not in txt and "\t" not in txt for txt in del_texts)
    assert any(d.findall(f".//{{{_W_NS}}}br") for d in del_nodes)
    assert any(d.findall(f".//{{{_W_NS}}}tab") for d in del_nodes)


def test_essay_compile_schema_includes_track_changes_action_and_version_params() -> None:
    spec = next(t for t in WRITER_TOOL_SPECS if t.name == "essay_compile")
    props = spec.input_schema["properties"]
    assert "track_changes" in props["action"]["enum"]
    assert "from_version" in props
    assert "to_version" in props
