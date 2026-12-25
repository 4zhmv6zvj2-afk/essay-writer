"""vNext consolidation, regression, and strangler-fig integration tests.

Covers:
1. Direct regression test for ``confirm_mw.resolve_pending_action`` when ``on_confirm``
   calls ``store.save_manuscript(...)`` starting from an existing revision (actively pruning
   ``pending_tx`` before ``consume_pending_tx()`` runs).
2. Explicit POSIX ``0o600`` permission assertion on ``essay_system(action="support_bundle")``.
3. Single-database cutover for writing sheets: vNext
   ``essay_draft(action="writing_sheet_create")`` and
   ``essay_draft(action="writing_sheet_import")`` persist typed ``StudentSeedNote``s
   and blended live Voice Anchors exclusively into ``sequence.db`` with zero legacy
   ``state.json``/``draft.json``/``.drafts/`` and zero WAL/SHM/journal sidecars.
4. ``diagnostics/vnext_health.py`` and ``diagnostics/pack_backup.py`` awareness and safe restore
   of ``sequence.db``.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import open_sequence, setup_workspace

from essay_writer.diagnostics.pack_backup import (
    backups_dir,
    create_sequence_backup,
    restore_sequence_backup,
    verify_sequence_backup,
)
from essay_writer.diagnostics.vnext_health import vnext_essay_health as essay_health
from essay_writer.domain.ir import (
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.mcp.confirm_mw import (
    load_module_delete_action,
    load_roll_forward_action,
    resolve_module_delete_action,
    resolve_pending_action,
    resolve_roll_forward_action,
    stage_module_delete_action,
    stage_pending_action,
    stage_roll_forward_action,
)
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.writing_sheet import (
    DRAFT_PLACEHOLDER,
    WRITING_SHEET_NAME,
)
from essay_writer.workspace.paths import sequence_dir, work_dir
from essay_writer.workspace.voice_profile import essay_voice_profile


def _sidecar_files(folder: Path) -> list[str]:
    return [p.name for p in folder.iterdir() if p.name.endswith(("-wal", "-shm", "-journal"))]


def _fill_writing_sheet(path: Path, drafts: dict[str, list[str]]) -> None:
    doc = Document(str(path))
    current_heading = ""
    for para in list(doc.paragraphs):
        style_name = para.style.name if para.style is not None else ""
        text = para.text.strip()
        if style_name == "Heading 1":
            current_heading = text
            continue
        if text == DRAFT_PLACEHOLDER and current_heading in drafts:
            student_paras = drafts[current_heading]
            para.text = student_paras[0]
            anchor = para._element
            for extra in student_paras[1:]:
                new_p = doc.add_paragraph(extra)
                anchor.addnext(new_p._element)
                anchor = new_p._element
    doc.save(str(path))


def _writing_sheet_sections() -> list[dict[str, Any]]:
    return [
        {
            "heading": "Introduction",
            "word_target": 200,
            "bullets": ["State the urban policy tension clearly."],
            "sources": ["@S1"],
        },
        {
            "heading": "Equity Analysis",
            "word_target": 350,
            "bullets": ["Examine commuter costs in outer areas."],
            "sources": ["@S2"],
        },
    ]


def _make_past_sample_docx(path: Path) -> Path:
    doc = Document()
    doc.add_heading("Past Urban Transport Essay", level=1)
    doc.add_paragraph(
        "Local buses move more commuters when councils keep dedicated lanes clear at peak hours. "
        "Drivers leave cars at home when fares stay predictable and timetables hold steady. "
        "Simple regional passes cut daily costs for shift workers travelling from outer towns."
    )
    doc.add_paragraph(
        "Short pilot schemes rarely shift habits because people wait to see if routes survive. "
        "Steady multi-year funding matters more than flashy phone apps or one-off campaigns."
    )
    doc.save(str(path))
    return path


# ---------------------------------------------------------------------------
# 1. Confirm MW regression: on_confirm calls save_manuscript (already-pruned tx)
# ---------------------------------------------------------------------------


def test_resolve_pending_action_succeeds_when_on_confirm_prunes_pending_tx_via_save_manuscript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When on_confirm calls store.save_manuscript from a non-empty base_ir_sha256,
    save_manuscript prunes pending_tx before consume_pending_tx() runs; resolve_pending_action
    must still return status='confirmed' with the callback result intact."""
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))

    seq_id = "URB7010-1"
    sequence_dir("URB7010", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)

    sec1 = parse_section_markdown(
        "sec-1",
        "Introduction",
        "Congestion pricing reduces peak traffic quickly in dense city centres [@S1, p. 12].",
    )
    rev1 = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Urban Congestion Pricing",
            sections=(sec1,),
        ),
        actor="assistant",
        summary="Initial revision",
    )
    assert rev1.ir_sha256

    pending = stage_pending_action(
        store,
        action="commit_section",
        summary="Update introduction section",
        diff_preview="Updated introduction text.",
        payload={"section_id": "sec-1", "text": "Updated body text [@S1, p. 12]."},
    )
    assert pending.base_ir_sha256 == rev1.ir_sha256
    assert store.load_pending_tx(pending.tx_id) == pending

    pruned_during_callback: list[bool] = []

    def _on_confirm(payload: dict[str, Any]) -> dict[str, Any]:
        sec_updated = parse_section_markdown("sec-1", "Introduction", payload["text"])
        rev2 = store.save_manuscript(
            ManuscriptIR(
                sequence_id=seq_id,
                revision=2,
                contract_sha256="a" * 64,
                evidence_sha256="b" * 64,
                title="Urban Congestion Pricing",
                sections=(sec_updated,),
            ),
            actor="student",
            summary="Applied updated intro",
        )
        # Confirm that save_manuscript ALREADY pruned pending_tx before consume_pending_tx()!
        pruned_during_callback.append(store.load_pending_tx(pending.tx_id) is None)
        return {"revision": rev2.revision, "ir_sha256": rev2.ir_sha256}

    resolution = resolve_pending_action(
        store,
        pending.tx_id,
        decision="confirm",
        on_confirm=_on_confirm,
    )

    assert pruned_during_callback == [True]
    assert resolution.status == "confirmed"
    assert resolution.tx_id == pending.tx_id
    assert resolution.action == pending
    assert resolution.result is not None
    assert resolution.result["revision"] == 2
    assert store.load_pending_tx(pending.tx_id) is None
    events = store.list_provenance()
    assert any(
        ev["event_type"] == "pending_tx_applied" and ev["details"].get("tx_id") == pending.tx_id
        for ev in events
    )


# ---------------------------------------------------------------------------
# 2. Explicit POSIX 0o600 permission check on support_bundle zip
# ---------------------------------------------------------------------------


def test_essay_system_support_bundle_writes_0600_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """essay_system(action='support_bundle') creates a mode-0600 archive on POSIX hosts."""
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))

    seq_id = "URB7010-2"
    sequence_dir("URB7010", 2).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).initialize()

    zip_path = root / "private-support.zip"
    res = dispatch_writer_tool(
        "essay_system",
        {"action": "support_bundle", "essay_id": seq_id, "output_path": str(zip_path)},
    )
    assert res.is_error is False
    assert zip_path.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(zip_path.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# 3. Single-database cutover for writing-sheet import & Voice Anchor blend
# ---------------------------------------------------------------------------


def test_vnext_writing_sheet_import_persists_seed_notes_and_blends_saved_voice_profile(
    workspace: Path, tmp_path: Path
) -> None:
    """vNext essay_draft(action='writing_sheet_import') reads writing-sheet.docx directly,
    blends any saved global voice profile into mode='combined', writes a single revision into
    sequence.db, and leaves zero legacy state.json/.drafts/ or SQLite sidecars."""
    sample_doc = _make_past_sample_docx(tmp_path / "past-sample-vnext.docx")
    vp_prev = essay_voice_profile(
        action="save",
        step="preview",
        mode="sample",
        sample_paths=[str(sample_doc)],
    )
    assert vp_prev["ok"] is True
    vp_saved = essay_voice_profile(
        action="save",
        step="save",
        mode="sample",
        sample_paths=[str(sample_doc)],
        previewFingerprint=vp_prev["previewFingerprint"],
    )
    assert vp_saved["ok"] is True

    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": "MOD9100"})
    assert res_create.is_error is False, res_create
    seq_id = res_create.structured_content["essay_id"]  # type: ignore[index]
    folder = work_dir(seq_id)

    res_ws_create = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": seq_id,
            "title": "Urban Congestion Pricing",
            "word_target": 2000,
            "sections": [
                {"heading": "Introduction", "bullets": ["State the problem."]},
                {"heading": "Equity Analysis", "bullets": ["Weigh commuter impact."]},
            ],
        },
    )
    assert res_ws_create.is_error is False, res_ws_create
    ws_path = folder / WRITING_SHEET_NAME
    assert ws_path.is_file()
    _fill_writing_sheet(
        ws_path,
        {
            "Introduction": ["- peak road charges cut inner congestion quickly [@S1]"],
            "Equity Analysis": ["- bus rebates protect low-income outer commuters [@S2]"],
        },
    )

    # Approve Stop 1 plan before importing the filled Micro Writing Sheet.
    assert (
        dispatch_writer_tool(
            "essay_intake",
            {
                "action": "save_contract",
                "essay_id": seq_id,
                "question": "Evaluate urban congestion pricing.",
                "min_words": 1500,
                "max_words": 2500,
                "target_words": 2000,
                "gather_floor": 1,
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {
                "action": "save_claim_graph",
                "essay_id": seq_id,
                "thesis_or_purpose": "Congestion pricing works best with equity rebates.",
                "nodes": [
                    {
                        "claim_id": "c1",
                        "section_id": "sec-1",
                        "claim_text": "Peak charges reduce inner congestion.",
                        "rhetorical_move": "argument",
                        "evidence_refs": [{"source_id": "S1"}],
                    }
                ],
            },
        ).is_error
        is False
    )
    assert (
        dispatch_writer_tool(
            "essay_research",
            {"action": "approve_plan", "essay_id": seq_id},
        ).is_error
        is False
    )

    save_res = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_import", "essay_id": seq_id},
    )
    assert save_res.is_error is False, save_res
    assert save_res.structured_content is not None
    data = save_res.structured_content["data"]
    assert data["imported_count"] == 2
    assert data["manuscript_revision"] == 1
    assert data["stylometric_profile"]["mode"] == "combined"

    store = SequenceStore(seq_id)
    assert len(store.list_manuscript_revisions()) == 1
    manuscript = store.load_latest_manuscript()
    assert manuscript is not None
    assert len(manuscript.seed_notes) == 2
    assert manuscript.seed_notes[0].kind == "bullet"
    assert manuscript.seed_notes[0].citation_ids == ("S1",)
    assert manuscript.seed_notes[1].citation_ids == ("S2",)
    events = store.list_provenance()
    assert any(ev["event_type"] == "writing_sheet_imported" for ev in events)
    assert not (folder / "state.json").exists()
    assert not (folder / "draft.json").exists()
    assert not (folder / ".drafts").exists()
    assert _sidecar_files(folder) == []


# ---------------------------------------------------------------------------
# 4. Diagnostics health & pack_backup awareness of sequence.db
# ---------------------------------------------------------------------------


def test_health_reports_sequence_db_status_when_present(workspace: Path) -> None:
    """essay_health() includes read-only sequence_db status only when sequence.db exists."""
    seq_id = open_sequence()

    before = essay_health()
    pack_before = next(p for p in before["packs"] if p["essay_id"] == seq_id)
    assert "sequence_db" not in pack_before

    store = SequenceStore(seq_id)
    sec = parse_section_markdown(
        "sec-1", "Introduction", "Transit lanes reduce rush-hour delays [@S1]."
    )
    saved_ms = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Urban Transit Policy",
            sections=(sec,),
        )
    )
    stage_pending_action(
        store,
        action="commit_section",
        summary="Pending edit",
        diff_preview="Pending body",
        payload={"section_id": "sec-1"},
    )
    store.save_review_verdict(
        ReviewVerdict(
            ir_sha256=saved_ms.ir_sha256,
            passed=True,
            rubric_rows=(),
            craft_findings=(),
            revision_tickets=(),
            reviewer_seat="reviewer",
        )
    )

    after = essay_health()
    pack_after = next(p for p in after["packs"] if p["essay_id"] == seq_id)
    assert pack_after["sequence_db"] == {
        "present": True,
        "readable": True,
        "manuscript_revision": 1,
        "pending_tx_count": 1,
        "review_passed": True,
        "gate_blocker_summary": {
            "blocked_commits": 0,
            "total_blockers": 0,
            "by_code": {},
            "latest_revision_codes": [],
        },
    }


def test_pack_backup_captures_and_restores_sequence_db_safely(workspace: Path) -> None:
    """create_sequence_backup backs up sequence.db, restore_sequence_backup restores it cleanly,
    and a corrupted snapshot sequence.db is refused safely."""
    seq_id = open_sequence()
    store = SequenceStore(seq_id)
    sec_v1 = parse_section_markdown("sec-1", "Introduction", "Version one body text [@S1].")
    rev1 = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Backup Test Essay",
            sections=(sec_v1,),
        )
    )

    snap_info = create_sequence_backup(seq_id, reason="saved-v1")
    assert snap_info["ok"] is True
    snap_id = snap_info["snapshot_id"]
    snap_dir = backups_dir(seq_id) / snap_id
    manifest = json.loads((snap_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sequence_db"] == SEQUENCE_DB_NAME
    assert (snap_dir / SEQUENCE_DB_NAME).is_file()

    # Advance live sequence.db to revision 2, then restore snapshot back to revision 1.
    sec_v2 = parse_section_markdown("sec-1", "Introduction", "Version two overwritten body [@S1].")
    rev2 = store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq_id,
            revision=2,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Backup Test Essay",
            sections=(sec_v2,),
        )
    )
    assert rev2.revision == 2

    verified = verify_sequence_backup(seq_id, snap_id)
    assert verified["sequence_db_sha256"] == snap_info["sequence_db_sha256"]
    # Verify must not revert revision 2 yet.
    latest_before_save = store.load_latest_manuscript()
    assert latest_before_save is not None
    assert latest_before_save.revision == 2

    restored = restore_sequence_backup(seq_id, snap_id)
    assert restored["ok"] is True, restored

    latest_after_restore = store.load_latest_manuscript()
    assert latest_after_restore is not None
    assert latest_after_restore.revision == 1
    assert latest_after_restore.ir_sha256 == rev1.ir_sha256
    assert _sidecar_files(work_dir(seq_id)) == []

    # Corrupt sequence.db inside the snapshot -> verify/restore MUST refuse
    # and leave the live sequence.db completely untouched!
    (snap_dir / SEQUENCE_DB_NAME).write_bytes(b"not-a-valid-sqlite-file")
    with pytest.raises(ValueError, match="corrupted"):
        verify_sequence_backup(seq_id, snap_id)
    with pytest.raises(ValueError, match="corrupted"):
        restore_sequence_backup(seq_id, snap_id)
    still_intact = store.load_latest_manuscript()
    assert still_intact is not None
    assert still_intact.ir_sha256 == rev1.ir_sha256


def test_unified_pending_tx_lifecycle_ordering_and_error_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unified lifecycle preserves discard/stale ordering and single-use error cleanup across all 3 stores."""
    ws = setup_workspace(tmp_path, monkeypatch)

    # 1. module_delete: discard runs before staleness check, and error path cleans claim + ledger.
    fp_discard = "a" * 32
    ledger_dir = ws / ".pending-delete"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    (ledger_dir / f"{fp_discard}.json").write_text("{}", encoding="utf-8")
    md_discard = stage_module_delete_action(
        module="LFC1001",
        summary="Delete LFC1001",
        diff_preview="Will delete LFC1001.",
        base_ir_sha256="snap-v1",
        payload={
            "kind": "delete_module",
            "module": "LFC1001",
            "internal_preview_fp": fp_discard,
        },
    )
    res_md_discard = resolve_module_delete_action(
        md_discard.tx_id,
        expected_module="LFC1001",
        current_snapshot_sha256="snap-changed",
        decision="discard",
        on_confirm=lambda _p: {"ok": True},
    )
    assert res_md_discard.status == "discarded"
    assert load_module_delete_action(md_discard.tx_id) is None
    assert not (ledger_dir / f"{fp_discard}.json").exists()

    fp_err = "b" * 32
    ledger_dir.mkdir(parents=True, exist_ok=True)
    (ledger_dir / f"{fp_err}.json").write_text("{}", encoding="utf-8")
    md_err = stage_module_delete_action(
        module="LFC1002",
        summary="Delete LFC1002",
        diff_preview="Will delete LFC1002.",
        base_ir_sha256="snap-v1",
        payload={"kind": "delete_module", "module": "LFC1002", "internal_preview_fp": fp_err},
    )
    with pytest.raises(RuntimeError, match="delete boom"):
        resolve_module_delete_action(
            md_err.tx_id,
            expected_module="LFC1002",
            current_snapshot_sha256="snap-v1",
            decision="confirm",
            on_confirm=lambda _p: (_ for _ in ()).throw(RuntimeError("delete boom")),
        )
    assert load_module_delete_action(md_err.tx_id) is None
    assert not (ledger_dir / f"{fp_err}.json").exists()
    assert not (ws / ".pending-module-delete").exists()
    res_md_replay = resolve_module_delete_action(
        md_err.tx_id,
        expected_module="LFC1002",
        current_snapshot_sha256="snap-v1",
        decision="confirm",
        on_confirm=lambda _p: {"ok": True},
    )
    assert res_md_replay.status == "missing"

    # 2. roll_forward: staleness runs before discard, and error path consumes preview.
    rf_stale = stage_roll_forward_action(
        parent_id="LFC1003-1",
        action="roll_forward",
        summary="Roll forward LFC1003-1",
        diff_preview="Parent version: LFC1003-1",
        base_ir_sha256="ir-v1",
        payload={"parent_id": "LFC1003-1"},
    )
    res_rf_stale = resolve_roll_forward_action(
        rf_stale.tx_id,
        expected_parent_id="LFC1003-1",
        current_ir_sha256="ir-v2",
        decision="discard",
        on_confirm=lambda _p: {"ok": True},
    )
    assert res_rf_stale.status == "stale"
    assert load_roll_forward_action(rf_stale.tx_id) is None

    rf_err = stage_roll_forward_action(
        parent_id="LFC1003-1",
        action="roll_forward",
        summary="Roll forward LFC1003-1",
        diff_preview="Parent version: LFC1003-1",
        base_ir_sha256="ir-v2",
        payload={"parent_id": "LFC1003-1"},
    )
    with pytest.raises(RuntimeError, match="rf boom"):
        resolve_roll_forward_action(
            rf_err.tx_id,
            expected_parent_id="LFC1003-1",
            current_ir_sha256="ir-v2",
            decision="confirm",
            on_confirm=lambda _p: (_ for _ in ()).throw(RuntimeError("rf boom")),
        )
    assert load_roll_forward_action(rf_err.tx_id) is None
    res_rf_replay = resolve_roll_forward_action(
        rf_err.tx_id,
        expected_parent_id="LFC1003-1",
        current_ir_sha256="ir-v2",
        decision="confirm",
        on_confirm=lambda _p: {"ok": True},
    )
    assert res_rf_replay.status == "missing"

    # 3. pending_tx: staleness runs before discard and records pending_tx_stale provenance.
    seq_id = "LFC1004-1"
    sequence_dir("LFC1004", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.initialize()
    pending_db = stage_pending_action(
        store,
        action="commit_section",
        summary="Update intro",
        diff_preview="Intro preview",
        payload={"section_id": "sec-1"},
    )
    store.save_manuscript(
        ManuscriptIR(
            sequence_id=seq_id,
            revision=1,
            contract_sha256="a" * 64,
            evidence_sha256="b" * 64,
            title="Lifecycle Essay",
            sections=(parse_section_markdown("sec-1", "Intro", "Body [@S1]."),),
        ),
        actor="assistant",
        summary="New revision",
    )
    res_db_stale = resolve_pending_action(
        store,
        pending_db.tx_id,
        decision="discard",
        on_confirm=lambda _p: {"ok": True},
    )
    assert res_db_stale.status == "stale"
    assert any(
        ev["event_type"] == "pending_tx_stale" and ev["details"].get("tx_id") == pending_db.tx_id
        for ev in store.list_provenance()
    )
