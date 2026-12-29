"""PR C single-database cutover tests for essay-writer vNext.

Verifies:
1. Unbypassable Stop 1 (plan approval) & Stop 3 (writing sheet) inside ``commit_section``.
2. Removal of ``migrate_legacy_sequence`` and legacy dual-write sync hooks in
   ``word/word.py``, ``word/review.py``, and ``word/writing_sheet.py``.
3. Pure single-database + ordinary visible files across the full vNext lifecycle
   (zero legacy ``state.json``, ``draft.json``, ``sources.json``, ``tracking/stage.json``,
   or ``.drafts/`` created in the essay folder).
4. Non-DB folders (even with leftover ``state.json`` or ``.drafts/``) are cleanly
   ignored by ``discover_projects_readonly()`` and ``essay_project(action="list")``,
   skipped safely by ``essay_project(action="create")``, and left untouched on disk.
5. Plain-English pre-update student notice in ``essay_system(action="update")``.
6. Native ``sequence.db`` backup create/list/restore with SHA-256 verification and
   ``pending_tx`` confirmation.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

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
    WordBand,
)
from essay_writer.engine.fsm import (
    WorkflowGateError,
    commit_section,
    skip_micro_writing_sheet,
)
from essay_writer.mcp import server_vnext
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.store import sequence_db as sequence_db_mod
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word import writing_sheet as legacy_ws_mod
from essay_writer.word.writing_sheet import WRITING_SHEET_NAME
from essay_writer.workspace.paths import (
    essay_dir,
    sequence_dir,
    unassigned_dir,
    work_dir,
)


def _make_minimal_pdf(text: str) -> bytes:
    """Create a valid tiny single-page PDF containing ``text`` for real pdfium extraction."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _assert_zero_legacy_tracking_files(folder: Path) -> None:
    """Assert that a vNext essay folder contains ZERO legacy tracking artifacts or SQLite sidecars."""
    assert not (folder / "state.json").exists(), f"Unexpected legacy state.json in {folder}"
    assert not (folder / "draft.json").exists(), f"Unexpected legacy draft.json in {folder}"
    assert not (folder / "sources.json").exists(), f"Unexpected legacy sources.json in {folder}"
    assert not (folder / "tracking" / "stage.json").exists(), (
        f"Unexpected legacy tracking/stage.json in {folder}"
    )
    assert not (folder / ".drafts").exists(), f"Unexpected legacy .drafts/ in {folder}"
    sidecars = [p.name for p in folder.glob("sequence.db*") if p.name != SEQUENCE_DB_NAME]
    assert sidecars == [], f"Unexpected SQLite sidecars in {folder}: {sidecars}"


def _snapshot_tree_hashes(folder: Path) -> dict[str, str]:
    """Return relative-path -> SHA-256 map of every file under ``folder``."""
    hashes: dict[str, str] = {}
    for item in sorted(folder.rglob("*")):
        if item.is_file():
            rel = item.relative_to(folder).as_posix()
            hashes[rel] = hashlib.sha256(item.read_bytes()).hexdigest()
    return hashes


def _sample_contract() -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban congestion pricing in medium-sized cities.",
        word_band=WordBand(min_words=15, max_words=400, target_words=120),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=1,
    )


def _sample_claim_graph() -> ClaimGraph:
    return ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces peak traffic when paired with reliable buses.",
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-1",
                claim_text="Peak commuter traffic fell after cordon pricing started.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1"),),
            ),
        ),
    )


def _sample_evidence() -> EvidenceCatalog:
    return EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Cordon Pricing Outcomes",
                authors=("Smith, J.",),
                year="2023",
                locator="smith2023.pdf",
                printed_pages=("1",),
            ),
        )
    )


# ---------------------------------------------------------------------------
# 1. Unbypassable Stop 1 & Stop 3 directly inside commit_section
# ---------------------------------------------------------------------------


def test_commit_section_enforces_plan_approval_and_writing_sheet_directly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = "URB8001-1"
    folder = sequence_dir("URB8001", 1)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "smith2023.pdf").write_bytes(
        _make_minimal_pdf("Peak commuter traffic dropped by 18 percent after cordon pricing began.")
    )

    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract())
    store.save_evidence(_sample_evidence())
    store.save_claim_graph(_sample_claim_graph())

    # Stop 1: direct commit_section refuses while plan is unapproved.
    with pytest.raises(WorkflowGateError) as exc_plan:
        commit_section(
            store,
            "sec-1",
            "Introduction",
            "Peak commuter traffic dropped after cordon pricing started [@S1, p. 1].",
        )
    assert exc_plan.value.code == "plan-approval-required"
    assert store.load_latest_manuscript() is None

    # Approve plan (Stop 1 satisfied), but Stop 3 writing sheet is still pending.
    store.approve_plan(actor="student")
    with pytest.raises(WorkflowGateError) as exc_ws:
        commit_section(
            store,
            "sec-1",
            "Introduction",
            "Peak commuter traffic dropped after cordon pricing started [@S1, p. 1].",
        )
    assert exc_ws.value.code == "writing-sheet-required"
    assert store.load_latest_manuscript() is None

    # Skip writing sheet (Stop 3 satisfied) -> direct commit_section succeeds!
    skip_micro_writing_sheet(store, actor="student")
    committed = commit_section(
        store,
        "sec-1",
        "Introduction",
        "Peak commuter traffic dropped after cordon pricing started [@S1, p. 1].",
    )
    assert committed.manuscript.revision == 1
    assert store.load_latest_manuscript() is not None


# ---------------------------------------------------------------------------
# 2. Legacy migration & silent dual-write sync hooks are removed
# ---------------------------------------------------------------------------


def test_legacy_migration_and_dual_write_hooks_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    assert not hasattr(sequence_db_mod, "migrate_legacy_sequence")
    assert importlib.util.find_spec("essay_writer.word.word") is None
    assert importlib.util.find_spec("essay_writer.word.review") is None
    assert not hasattr(legacy_ws_mod, "_sync_writing_sheet_to_sequence_db")


# ---------------------------------------------------------------------------
# 3. Full vNext lifecycle produces ZERO legacy tracking files
# ---------------------------------------------------------------------------


def test_full_vnext_lifecycle_produces_zero_legacy_files_and_supports_native_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    # 1. Create vNext essay directly (no direct=True needed) -> zero legacy files!
    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB8010"})
    assert res_create.is_error is False, res_create
    assert res_create.structured_content is not None
    seq_id = res_create.structured_content["essay_id"]
    assert seq_id == "URB8010-1"
    folder = work_dir(seq_id)
    assert (folder / SEQUENCE_DB_NAME).is_file()
    _assert_zero_legacy_tracking_files(folder)

    # 2. Upload brief and PDF directly into ordinary essay folder -> zero legacy files!
    loose = unassigned_dir()
    loose.mkdir(parents=True, exist_ok=True)
    (loose / "brief.md").write_text(
        "# Assignment Brief\nEvaluate urban congestion pricing in medium-sized cities.\n",
        encoding="utf-8",
    )
    pdf_bytes = _make_minimal_pdf(
        "Peak commuter traffic dropped by 18 percent after cordon pricing began in 2023."
    )
    external_pdf = tmp_path / "smith2023.pdf"
    external_pdf.write_bytes(pdf_bytes)

    res_up_brief = dispatch_writer_tool(
        "essay_intake",
        {"action": "upload_file", "essay_id": seq_id, "name": "brief.md"},
    )
    assert res_up_brief.is_error is False, res_up_brief
    assert (folder / "brief.md").is_file()

    res_up_pdf = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": seq_id,
            "name": "smith2023.pdf",
            "source_path": str(external_pdf),
        },
    )
    assert res_up_pdf.is_error is False, res_up_pdf
    assert (folder / "smith2023.pdf").read_bytes() == pdf_bytes
    _assert_zero_legacy_tracking_files(folder)

    # 3. Save contract, verified evidence, and claim graph, then approve plan (Stop 1).
    res_contract = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": seq_id,
            "question": "Evaluate urban congestion pricing in medium-sized cities.",
            "genre": "essay",
            "min_words": 15,
            "max_words": 400,
            "target_words": 120,
            "required_headings": ["Introduction"],
            "gather_floor": 1,
        },
    )
    assert res_contract.is_error is False, res_contract

    res_ev = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Cordon Pricing Outcomes",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "locator": "smith2023.pdf",
                    "printed_pages": [],
                }
            ],
        },
    )
    assert res_ev.is_error is False, res_ev

    res_cg = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "thesis_or_purpose": "Congestion pricing cuts peak cars while funding bus priority.",
            "nodes": [
                {
                    "claim_id": "c1",
                    "section_id": "sec-1",
                    "claim_text": "Peak traffic fell sharply after cordon pricing began.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [{"source_id": "S1"}],
                }
            ],
        },
    )
    assert res_cg.is_error is False, res_cg

    res_approve_plan = dispatch_writer_tool(
        "essay_research", {"action": "approve_plan", "essay_id": seq_id}
    )
    assert res_approve_plan.is_error is False, res_approve_plan

    # 4. Writing sheet create -> ordinary visible writing-sheet.docx, zero legacy files!
    res_ws_create = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": seq_id,
            "title": "Urban Congestion Pricing",
            "word_target": 120,
            "sections": [{"heading": "Introduction", "bullets": ["Explain peak car reduction."]}],
        },
    )
    assert res_ws_create.is_error is False, res_ws_create
    ws_file = folder / WRITING_SHEET_NAME
    assert ws_file.is_file()
    _assert_zero_legacy_tracking_files(folder)

    # Student adds rough bullet inside writing-sheet.docx and imports it directly into sequence.db.
    from docx import Document

    doc = Document(str(ws_file))
    doc.add_paragraph("- cordon tolls cut rush-hour car queues fast [@S1]")
    doc.save(str(ws_file))

    res_ws_import = dispatch_writer_tool(
        "essay_draft", {"action": "writing_sheet_import", "essay_id": seq_id}
    )
    assert res_ws_import.is_error is False, res_ws_import
    assert res_ws_import.structured_content is not None
    assert res_ws_import.structured_content["data"]["imported_count"] == 1
    _assert_zero_legacy_tracking_files(folder)

    # 5. Draft section, run independent review, approve draft (Stop 4), and compile!
    res_slice = dispatch_writer_tool("essay_draft", {"action": "next_section", "essay_id": seq_id})
    assert res_slice.is_error is False, res_slice

    res_commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "Cordon tolls cut peak rush-hour queues in medium-sized cities when bus lanes run "
                "reliably alongside the zone [@S1]. Commuters shift trips quickly once "
                "clear travel times hold across weekday mornings."
            ),
        },
    )
    assert res_commit.is_error is False, res_commit
    rev1_sha = res_commit.structured_content["data"]["ir_sha256"]  # type: ignore[index]

    res_inspect = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": seq_id})
    assert res_inspect.is_error is False, res_inspect

    res_verdict = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": res_inspect.structured_content["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "Draft is grounded in the opened sources.",
        },
    )
    assert res_verdict.is_error is False, res_verdict
    assert res_verdict.structured_content is not None
    assert res_verdict.structured_content["data"]["verdict"]["passed"] is True

    res_approve_draft = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert res_approve_draft.is_error is False, res_approve_draft

    # 6. Native sequence.db backup create -> list -> modify -> restore via pending_tx (while editable)!
    res_bkp_create = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "create"}
    )
    assert res_bkp_create.is_error is False, res_bkp_create
    assert res_bkp_create.structured_content is not None
    snap_id = res_bkp_create.structured_content["data"]["snapshot_id"]

    res_bkp_list = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "list"}
    )
    assert res_bkp_list.is_error is False, res_bkp_list
    assert snap_id in res_bkp_list.structured_content["data"]["snapshots"]  # type: ignore[index]

    # Overwrite manuscript with a newer revision, then restore back to rev1 via pending_tx.
    res_commit2 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": (
                "Revised second draft that should be rolled back by backup restore [@S1]. "
                "Extra sentence keeps the draft well above the minimum word band."
            ),
        },
    )
    assert res_commit2.is_error is False, res_commit2
    assert SequenceStore(seq_id).load_latest_manuscript().ir_sha256 != rev1_sha  # type: ignore[union-attr]

    res_restore_stage = dispatch_writer_tool(
        "essay_system",
        {"action": "backups", "essay_id": seq_id, "mode": "restore", "snapshot": snap_id},
    )
    assert res_restore_stage.is_error is False, res_restore_stage
    assert res_restore_stage.structured_content is not None
    assert res_restore_stage.structured_content["data"]["staged"] is True
    tx_id = res_restore_stage.structured_content["data"]["tx_id"]

    res_restore_confirm = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id},
    )
    assert res_restore_confirm.is_error is False, res_restore_confirm
    assert SequenceStore(seq_id).load_latest_manuscript().ir_sha256 == rev1_sha  # type: ignore[union-attr]
    _assert_zero_legacy_tracking_files(folder)

    # Tamper detection: corrupting snapshot sequence.db refuses restore cleanly.
    from essay_writer.diagnostics.pack_backup import backups_dir

    snap_db = backups_dir(seq_id) / snap_id / SEQUENCE_DB_NAME
    snap_db.write_bytes(b"corrupted-not-sqlite")
    res_corrupt = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "essay_id": seq_id,
            "mode": "restore",
            "snapshot": snap_id,
            "confirm": True,
        },
    )
    assert res_corrupt.is_error is True
    assert SequenceStore(seq_id).load_latest_manuscript().ir_sha256 == rev1_sha  # type: ignore[union-attr]

    # 7. Restore clears prior approvals and verdicts, so compile refuses until re-approved.
    res_compile_blocked = dispatch_writer_tool(
        "essay_compile", {"action": "compile", "essay_id": seq_id}
    )
    assert res_compile_blocked.is_error is True
    assert res_compile_blocked.structured_content is not None
    assert res_compile_blocked.structured_content["error_code"] == "plan-approval-required"

    restored_store = SequenceStore(seq_id)
    restored_store.approve_plan(actor="student")
    restored_store.set_writing_sheet_status("skipped", actor="student")
    res_re_inspect = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    )
    assert res_re_inspect.is_error is False, res_re_inspect
    res_re_verdict = dispatch_reviewer_tool(
        "essay_review",
        {
            "action": "record_verdict",
            "essay_id": seq_id,
            "ir_sha256": res_re_inspect.structured_content["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": "Restored draft remains grounded in the opened sources.",
        },
    )
    assert res_re_verdict.is_error is False, res_re_verdict
    res_re_approve_draft = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert res_re_approve_draft.is_error is False, res_re_approve_draft

    res_compile = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert res_compile.is_error is False, res_compile
    assert (folder / "URB8010-final.docx").is_file()
    assert SequenceStore.open_readonly(seq_id).is_version_archived() is True
    _assert_zero_legacy_tracking_files(folder)


# ---------------------------------------------------------------------------
# 4. Pre-update legacy folders are strictly read-only across all vNext tools
# ---------------------------------------------------------------------------


def test_non_db_folders_are_ignored_untouched_and_skipped_on_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.ui_access import discover_projects_readonly

    setup_workspace(tmp_path, monkeypatch, isolate_home=True)

    # Seed non-DB folders with stale state.json / .drafts/ and a current sequence.db essay.
    stale_id = "URB8020-1"
    stale_folder = sequence_dir("URB8020", 1)
    stale_folder.mkdir(parents=True, exist_ok=True)
    (stale_folder / "state.json").write_text(
        json.dumps({"essay_id": stale_id, "saved_pack": {"title": "Old Draft"}}),
        encoding="utf-8",
    )
    (stale_folder / "sources.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
    (stale_folder / "URB8020-draft.docx").write_bytes(b"PK\x03\x04old-word-draft")
    (stale_folder / "paper.pdf").write_bytes(_make_minimal_pdf("Original untouched PDF text."))
    before_hashes = _snapshot_tree_hashes(stale_folder)

    drafts_only_mod = essay_dir("URB8022")
    (drafts_only_mod / ".drafts").mkdir(parents=True, exist_ok=True)
    (drafts_only_mod / ".drafts" / "old.json").write_text("{}", encoding="utf-8")
    before_drafts_hashes = _snapshot_tree_hashes(drafts_only_mod)

    res_new = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB8021"})
    assert res_new.is_error is False
    current_id = res_new.structured_content["essay_id"]  # type: ignore[index]

    # essay_project(action="list") and discover_projects_readonly() list only real sequence.db essays.
    res_list = dispatch_writer_tool("essay_project", {"action": "list"})
    assert res_list.is_error is False, res_list
    assert res_list.structured_content is not None
    by_id = {row["essay_id"]: row for row in res_list.structured_content["projects"]}
    assert stale_id not in by_id
    assert "URB8022" not in by_id
    assert current_id in by_id
    assert by_id[current_id]["format"] == "current"
    assert by_id[current_id]["read_only"] is False

    ui_ids = {p.option.essay_id for p in discover_projects_readonly()}
    assert stale_id not in ui_ids
    assert "URB8022" not in ui_ids
    assert current_id in ui_ids

    # essay_project(action="create") skips leftover numbered directory 1 via sequence_numbers().
    res_skip = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB8020"})
    assert res_skip.is_error is False, res_skip
    assert res_skip.structured_content is not None
    assert res_skip.structured_content["essay_id"] == "URB8020-2"
    assert (sequence_dir("URB8020", 2) / SEQUENCE_DB_NAME).is_file()

    # Non-DB folders remain byte-for-byte untouched with no sequence.db created inside them.
    assert not (stale_folder / SEQUENCE_DB_NAME).exists()
    assert _snapshot_tree_hashes(stale_folder) == before_hashes
    assert _snapshot_tree_hashes(drafts_only_mod) == before_drafts_hashes


# ---------------------------------------------------------------------------
# 5. Pre-update student notice in essay_system(action="update")
# ---------------------------------------------------------------------------


def test_essay_system_update_surfaces_plain_english_pre_update_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    monkeypatch.setattr(
        server_vnext,
        "check_update",
        lambda: {"ok": True, "current": "1.0.0", "latest": "1.2.0", "update_available": True},
    )

    res_check = dispatch_writer_tool("essay_system", {"action": "update", "mode": "check"})
    assert res_check.is_error is False
    assert res_check.structured_content is not None
    check_text = res_check.content[0].text.casefold()
    assert "finish" in check_text
    assert "word" in check_text
    assert "single-database" in check_text
    assert res_check.structured_content["data"]["pre_update_notice"]

    res_preview = dispatch_writer_tool("essay_system", {"action": "update", "mode": "apply"})
    assert res_preview.is_error is False
    assert res_preview.structured_content is not None
    assert res_preview.structured_content["data"]["needs_confirmation"] is True
    preview_text = res_preview.content[0].text.casefold()
    assert "finish" in preview_text
    assert "word" in preview_text
    assert "single-database" in preview_text
    assert res_preview.structured_content["data"]["pre_update_notice"]
