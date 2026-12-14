"""PR C single-database cutover tests for essay-writer vNext.

Verifies:
1. Unbypassable Stop 1 (plan approval) & Stop 3 (writing sheet) inside ``commit_section``.
2. Removal of ``migrate_legacy_sequence`` and legacy dual-write sync hooks in
   ``word/word.py``, ``word/review.py``, and ``word/writing_sheet.py``.
3. Pure single-database + ordinary visible files across the full vNext lifecycle
   (zero legacy ``state.json``, ``draft.json``, ``sources.json``, ``tracking/stage.json``,
   or ``.drafts/`` created in the essay folder).
4. Strict read-only safety for pre-update old-format folders (discovered as
   ``Previous version (read-only)`` in ``essay_project(action="list")`` and refused with
   ``legacy-format-readonly`` with zero file mutation across all vNext tools).
5. Plain-English pre-update student notice in ``essay_system(action="update")``.
6. Native ``sequence.db`` backup create/list/restore with SHA-256 verification and
   ``pending_tx`` confirmation.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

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
from essay_writer.word import review as legacy_review_mod
from essay_writer.word import word as legacy_word_mod
from essay_writer.word import writing_sheet as legacy_ws_mod
from essay_writer.word.writing_sheet import WRITING_SHEET_NAME, essay_writing_sheet
from essay_writer.workspace.paths import (
    essay_dir,
    sequence_dir,
    unassigned_dir,
    work_dir,
)


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "workspace"
    home = tmp_path / "home"
    root.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    monkeypatch.setenv("HOME", str(home))
    return root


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
    _setup_workspace(tmp_path, monkeypatch)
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
    _setup_workspace(tmp_path, monkeypatch)
    assert not hasattr(sequence_db_mod, "migrate_legacy_sequence")
    assert not hasattr(legacy_word_mod, "_sync_manuscript_to_sequence_db")
    assert not hasattr(legacy_review_mod, "_sync_review_verdict_to_sequence_db")
    assert not hasattr(legacy_ws_mod, "_sync_writing_sheet_to_sequence_db")

    # Legacy _finalize_word_save no longer creates or mutates sequence.db.
    seq_id = "URB8002-1"
    folder = sequence_dir("URB8002", 1)
    (folder / "output").mkdir(parents=True, exist_ok=True)
    docx_path = folder / "output" / f"{seq_id}.docx"
    docx_path.write_bytes(b"PK\x03\x04placeholder")
    pack = {
        "title": "Legacy Word Only",
        "sections": [{"heading": "Intro", "body": "Legacy prose body [@S1]."}],
    }
    res = legacy_word_mod._finalize_word_save(
        seq_id,
        pack,
        {"files": {}},
        stage="10",
        identity="pack-digest-1",
        target=docx_path,
        digest="draft-digest-1",
        payload={"essay_id": seq_id, "pack": pack, "format": "docx"},
        body={},
    )
    assert res["ok"] is True
    assert not (folder / SEQUENCE_DB_NAME).exists()

    # Legacy essay_writing_sheet import no longer creates or mutates sequence.db.
    ws_seq = "URB8003-1"
    ws_folder = sequence_dir("URB8003", 1)
    ws_folder.mkdir(parents=True, exist_ok=True)
    created = legacy_ws_mod.write_writing_sheet(
        ws_seq,
        title="Legacy Sheet",
        sections=[{"heading": "Introduction", "bullets": ["Note."]}],
    )
    from docx import Document

    doc = Document(str(created))
    doc.add_paragraph("My rough note for legacy import [@S1].")
    doc.save(str(created))
    prev = essay_writing_sheet(essay_id=ws_seq, action="import", step="preview")
    assert prev["ok"] is True
    saved = essay_writing_sheet(
        essay_id=ws_seq,
        action="import",
        step="save",
        previewFingerprint=prev["previewFingerprint"],
    )
    assert saved["ok"] is True
    assert not (ws_folder / SEQUENCE_DB_NAME).exists()


# ---------------------------------------------------------------------------
# 3. Full vNext lifecycle produces ZERO legacy tracking files
# ---------------------------------------------------------------------------


def test_full_vnext_lifecycle_produces_zero_legacy_files_and_supports_native_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)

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
        {"action": "record_verdict", "essay_id": seq_id, "passed": True},
    )
    assert res_verdict.is_error is False, res_verdict
    assert res_verdict.structured_content is not None
    assert res_verdict.structured_content["data"]["verdict"]["passed"] is True

    res_approve_draft = dispatch_writer_tool(
        "essay_compile", {"action": "approve_draft", "essay_id": seq_id}
    )
    assert res_approve_draft.is_error is False, res_approve_draft

    res_compile = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": seq_id})
    assert res_compile.is_error is False, res_compile
    assert (folder / "URB8010-final.docx").is_file()
    _assert_zero_legacy_tracking_files(folder)

    # 6. Native sequence.db backup create -> list -> modify -> restore via pending_tx!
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


# ---------------------------------------------------------------------------
# 4. Pre-update legacy folders are strictly read-only across all vNext tools
# ---------------------------------------------------------------------------


def test_legacy_readonly_folder_discovery_and_strict_non_mutating_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)

    # Seed one pre-update legacy folder (URB8020-1) and one current vNext folder (URB8021-1).
    legacy_id = "URB8020-1"
    legacy_folder = sequence_dir("URB8020", 1)
    legacy_folder.mkdir(parents=True, exist_ok=True)
    (legacy_folder / "state.json").write_text(
        json.dumps({"essay_id": legacy_id, "saved_pack": {"title": "Old Draft"}}),
        encoding="utf-8",
    )
    (legacy_folder / "sources.json").write_text(json.dumps({"entries": []}), encoding="utf-8")
    (legacy_folder / "URB8020-draft.docx").write_bytes(b"PK\x03\x04old-word-draft")
    (legacy_folder / "paper.pdf").write_bytes(_make_minimal_pdf("Original untouched PDF text."))
    before_hashes = _snapshot_tree_hashes(legacy_folder)

    assert sequence_db_mod.is_legacy_readonly_folder(legacy_folder) is True

    # Create a current vNext essay alongside it.
    res_new = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB8021"})
    assert res_new.is_error is False
    current_id = res_new.structured_content["essay_id"]  # type: ignore[index]
    assert sequence_db_mod.is_legacy_readonly_folder(work_dir(current_id)) is False

    # essay_project(action="list") reports both with clear current vs Previous version (read-only) labels.
    res_list = dispatch_writer_tool("essay_project", {"action": "list"})
    assert res_list.is_error is False, res_list
    assert res_list.structured_content is not None
    projects = res_list.structured_content["projects"]
    by_id = {row["essay_id"]: row for row in projects}
    assert legacy_id in by_id
    assert by_id[legacy_id]["format"] == "previous_version_readonly"
    assert by_id[legacy_id]["status_label"] == "Previous version (read-only)"
    assert by_id[legacy_id]["read_only"] is True
    assert current_id in by_id
    assert by_id[current_id]["format"] == "current"
    assert by_id[current_id]["read_only"] is False

    # Every vNext operation targeting the legacy folder refuses with legacy-format-readonly.
    writer_calls: list[tuple[str, dict[str, Any]]] = [
        ("essay_project", {"action": "resume", "essay_id": legacy_id}),
        (
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": legacy_id,
                "question": "Attempt overwrite",
            },
        ),
        (
            "essay_intake",
            {"action": "upload_file", "essay_id": legacy_id, "name": "brief.md"},
        ),
        (
            "essay_research",
            {
                "action": "save_evidence",
                "essay_id": legacy_id,
                "records": [{"source_id": "S1", "title": "Paper", "locator": "paper.pdf"}],
            },
        ),
        (
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": legacy_id,
                "section_id": "sec-1",
                "heading": "Intro",
                "body_markdown": "Should not touch legacy folder.",
            },
        ),
        ("essay_compile", {"action": "compile", "essay_id": legacy_id}),
        ("essay_system", {"action": "backups", "essay_id": legacy_id, "mode": "list"}),
    ]
    for tool_name, payload in writer_calls:
        res = dispatch_writer_tool(tool_name, payload)
        assert res.is_error is True, (tool_name, payload, res)
        assert res.structured_content is not None
        assert res.structured_content["ok"] is False
        assert res.structured_content["error_code"] == "legacy-format-readonly"
        assert res.structured_content["next_step"]
        assert "previous version" in res.structured_content["summary"].casefold()

    res_rev = dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": legacy_id})
    assert res_rev.is_error is True
    assert res_rev.structured_content is not None
    assert res_rev.structured_content["error_code"] == "legacy-format-readonly"
    assert res_rev.structured_content["next_step"]

    # Guarantee zero files in the legacy folder were created, modified, or deleted!
    assert not (legacy_folder / SEQUENCE_DB_NAME).exists()
    assert _snapshot_tree_hashes(legacy_folder) == before_hashes

    # Check all legacy artifact triggers independently: draft.json, tracking/stage.json, .drafts/
    for idx, setup_artifact in enumerate(
        (
            lambda p: (p / "draft.json").write_text("{}", encoding="utf-8"),
            lambda p: (
                (p / "tracking").mkdir(parents=True, exist_ok=True),
                (p / "tracking" / "stage.json").write_text("{}", encoding="utf-8"),
            ),
            lambda p: (p / ".drafts").mkdir(parents=True, exist_ok=True),
        ),
        start=2,
    ):
        cand = essay_dir("URB8020") / "versions" / str(idx)
        cand.mkdir(parents=True, exist_ok=True)
        assert sequence_db_mod.is_legacy_readonly_folder(cand) is False
        setup_artifact(cand)
        assert sequence_db_mod.is_legacy_readonly_folder(cand) is True


def test_legacy_readonly_protection_cannot_be_bypassed_via_db_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Passing db_path=<legacy_folder>/sequence.db must still refuse with legacy-format-readonly
    and leave zero sequence.db or .sequence.db.lock files in the legacy folder."""
    _setup_workspace(tmp_path, monkeypatch)

    legacy_id = "URB8022-1"
    legacy_folder = sequence_dir("URB8022", 1)
    legacy_folder.mkdir(parents=True, exist_ok=True)
    (legacy_folder / "state.json").write_text(
        json.dumps({"essay_id": legacy_id, "saved_pack": {"title": "Pre-Update Essay"}}),
        encoding="utf-8",
    )
    (legacy_folder / "paper.pdf").write_bytes(_make_minimal_pdf("Untouched legacy PDF."))
    before_hashes = _snapshot_tree_hashes(legacy_folder)
    explicit_db = str(legacy_folder / SEQUENCE_DB_NAME)

    res_contract = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": legacy_id,
            "question": "Should be refused even with explicit db_path.",
            "db_path": explicit_db,
        },
    )
    assert res_contract.is_error is True
    assert res_contract.structured_content is not None
    assert res_contract.structured_content["ok"] is False
    assert res_contract.structured_content["error_code"] == "legacy-format-readonly"

    res_commit = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": legacy_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Should never create sequence.db inside legacy folder.",
            "db_path": explicit_db,
        },
    )
    assert res_commit.is_error is True
    assert res_commit.structured_content is not None
    assert res_commit.structured_content["ok"] is False
    assert res_commit.structured_content["error_code"] == "legacy-format-readonly"

    assert not (legacy_folder / SEQUENCE_DB_NAME).exists()
    assert not (legacy_folder / ".sequence.db.lock").exists()
    assert _snapshot_tree_hashes(legacy_folder) == before_hashes


def test_legacy_readonly_protection_blocks_mutating_project_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutating essay_project actions (delete, clone, export, import) targeting a legacy folder
    must refuse with legacy-format-readonly and never create sequence.db or .sequence.db.lock."""
    _setup_workspace(tmp_path, monkeypatch)

    legacy_id = "URB8023-1"
    legacy_folder = sequence_dir("URB8023", 1)
    legacy_folder.mkdir(parents=True, exist_ok=True)
    (legacy_folder / "draft.json").write_text(
        json.dumps({"title": "Pre-Update Draft", "sections": []}),
        encoding="utf-8",
    )
    before_hashes = _snapshot_tree_hashes(legacy_folder)

    project_calls: list[dict[str, Any]] = [
        {"action": "delete", "module": "URB8023", "essay_id": legacy_id},
        {"action": "delete", "module": "URB8023", "version": legacy_id},
        {"action": "delete", "module": "URB8023", "essay_id": legacy_id, "confirm": True},
        {"action": "delete", "module": "URB8023"},
        {"action": "clone", "module": "URB8023", "parent": legacy_id},
        {"action": "export", "essay_id": legacy_id},
        {"action": "import", "essay_id": legacy_id, "archive_path": "bundle.zip"},
    ]
    for payload in project_calls:
        res = dispatch_writer_tool("essay_project", payload)
        assert res.is_error is True, (payload, res)
        assert res.structured_content is not None
        assert res.structured_content["ok"] is False
        assert res.structured_content["error_code"] == "legacy-format-readonly"
        assert res.structured_content["next_step"]

    assert not (legacy_folder / SEQUENCE_DB_NAME).exists()
    assert not (legacy_folder / ".sequence.db.lock").exists()
    assert _snapshot_tree_hashes(legacy_folder) == before_hashes


# ---------------------------------------------------------------------------
# 5. Pre-update student notice in essay_system(action="update")
# ---------------------------------------------------------------------------


def test_essay_system_update_surfaces_plain_english_pre_update_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)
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
