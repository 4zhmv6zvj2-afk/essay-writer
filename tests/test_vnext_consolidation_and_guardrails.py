"""vNext consolidation, regression, and strangler-fig integration tests.

Covers:
1. Direct regression test for ``confirm_mw.resolve_pending_action`` when ``on_confirm``
   calls ``store.save_manuscript(...)`` starting from an existing revision (actively pruning
   ``pending_tx`` before ``consume_pending_tx()`` runs).
2. Explicit POSIX ``0o600`` permission assertion on ``essay_system(action="support_bundle")``.
3. Legacy ``essay_writing_sheet(action="import", step="save")`` persistence of typed
   ``StudentSeedNote``s and blended live Voice Anchor into ``sequence.db`` with zero
   WAL/SHM/journal sidecars, plus shared parity with vNext ``essay_draft(action="writing_sheet_import")``.
4. ``diagnostics/health.py`` and ``diagnostics/pack_backup.py`` awareness and safe restore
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
from helpers import open_sequence

from essay_writer.diagnostics.health import essay_health
from essay_writer.diagnostics.pack_backup import (
    backups_dir,
    essay_pack_restore,
    snapshot_after_stage_save,
)
from essay_writer.domain.ir import (
    ManuscriptIR,
    ReviewVerdict,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.mcp.confirm_mw import resolve_pending_action, stage_pending_action
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.writing_sheet import (
    DRAFT_PLACEHOLDER,
    WRITING_SHEET_NAME,
    essay_writing_sheet,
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


def _create_and_fill_writing_sheet(
    seq_id: str,
    drafts: dict[str, list[str]],
) -> Path:
    preview = essay_writing_sheet(
        essay_id=seq_id,
        action="create",
        step="preview",
        title="Urban Congestion Pricing",
        sections=_writing_sheet_sections(),
        word_target=2000,
    )
    assert preview["ok"] is True, preview
    saved = essay_writing_sheet(
        essay_id=seq_id,
        action="create",
        step="save",
        title="Urban Congestion Pricing",
        sections=_writing_sheet_sections(),
        word_target=2000,
        previewFingerprint=preview["previewFingerprint"],
    )
    assert saved["ok"] is True, saved
    sheet_path = work_dir(seq_id) / WRITING_SHEET_NAME
    assert sheet_path.is_file()
    _fill_writing_sheet(sheet_path, drafts)
    return sheet_path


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
# 3. Legacy writing_sheet import -> sequence.db persistence & Voice Anchor blend
# ---------------------------------------------------------------------------


def test_legacy_writing_sheet_import_persists_seed_notes_and_voice_anchor_to_sequence_db(
    workspace: Path,
) -> None:
    """essay_writing_sheet(action='import', step='save') persists StudentSeedNotes and
    calibrates the live Voice Anchor in sequence.db with zero WAL/SHM/journal sidecars."""
    seq_id = open_sequence()
    _create_and_fill_writing_sheet(
        seq_id,
        {
            "Introduction": ["- city road tolls cut central car traffic fast [@S1, p. 12]"],
            "Equity Analysis": [
                "the charge make outer commuters pay more when early buses stay thin [@S2, p. 5]"
            ],
        },
    )

    preview = essay_writing_sheet(essay_id=seq_id, action="import", step="preview")
    assert preview["ok"] is True, preview
    assert preview["wrote"] is False
    # Preview must NOT create sequence.db or mutate it.
    assert not SequenceStore(seq_id).exists()

    saved = essay_writing_sheet(
        essay_id=seq_id,
        action="import",
        step="save",
        previewFingerprint=preview["previewFingerprint"],
    )
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["seed_note_count"] == 2

    store = SequenceStore(seq_id)
    assert store.exists()
    profile = store.load_profile()
    assert profile is not None
    assert profile.mode == "writing_sheet"

    manuscript = store.load_latest_manuscript()
    assert manuscript is not None
    assert len(manuscript.seed_notes) == 2
    assert manuscript.seed_notes[0].kind == "bullet"
    assert manuscript.seed_notes[0].citation_ids == ("S1",)
    assert manuscript.seed_notes[1].citation_ids == ("S2",)

    events = store.list_provenance()
    assert any(ev["event_type"] == "writing_sheet_imported" for ev in events)
    assert _sidecar_files(work_dir(seq_id)) == []


def test_legacy_writing_sheet_import_blends_saved_global_voice_profile(
    workspace: Path, tmp_path: Path
) -> None:
    """When a past essay voice profile is saved in voice-profile.json, legacy writing-sheet
    import blends it with the imported rough notes into a mode='combined' Voice Anchor."""
    sample_doc = _make_past_sample_docx(tmp_path / "past-sample.docx")
    vp_prev = essay_voice_profile(
        action="save",
        step="preview",
        mode="sample",
        sample_paths=[str(sample_doc)],
    )
    assert vp_prev["ok"] is True, vp_prev
    vp_saved = essay_voice_profile(
        action="save",
        step="save",
        mode="sample",
        sample_paths=[str(sample_doc)],
        previewFingerprint=vp_prev["previewFingerprint"],
    )
    assert vp_saved["ok"] is True, vp_saved

    seq_id = open_sequence()
    _create_and_fill_writing_sheet(
        seq_id,
        {
            "Introduction": ["Road charges lower peak car queues across central zones [@S1]."],
            "Equity Analysis": [
                "Outer-ring workers face higher travel costs unless toll funds expand bus routes [@S2]."
            ],
        },
    )

    imp_prev = essay_writing_sheet(essay_id=seq_id, action="import", step="preview")
    assert imp_prev["ok"] is True, imp_prev
    imp_saved = essay_writing_sheet(
        essay_id=seq_id,
        action="import",
        step="save",
        previewFingerprint=imp_prev["previewFingerprint"],
    )
    assert imp_saved["ok"] is True, imp_saved

    store = SequenceStore(seq_id)
    blended = store.load_profile()
    assert blended is not None
    assert blended.mode == "combined"
    manuscript = store.load_latest_manuscript()
    assert manuscript is not None
    assert len(manuscript.seed_notes) == 2
    assert _sidecar_files(work_dir(seq_id)) == []


def test_vnext_writing_sheet_import_shares_single_write_and_voice_blend_with_legacy(
    workspace: Path, tmp_path: Path
) -> None:
    """essay_draft(action='writing_sheet_import') over a .docx file does not double-write
    revisions and produces the exact same blended Voice Anchor as legacy import."""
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

    seq_id = open_sequence()
    _create_and_fill_writing_sheet(
        seq_id,
        {
            "Introduction": ["- peak road charges cut inner congestion quickly [@S1]"],
            "Equity Analysis": ["- bus rebates protect low-income outer commuters [@S2]"],
        },
    )

    prev_res = dispatch_writer_tool(
        "essay_draft",
        {"action": "writing_sheet_import", "essay_id": seq_id, "step": "preview"},
    )
    assert prev_res.is_error is False
    assert prev_res.structured_content is not None
    fp = prev_res.structured_content["data"]["result"]["previewFingerprint"]
    assert not SequenceStore(seq_id).exists()

    save_res = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "writing_sheet_import",
            "essay_id": seq_id,
            "step": "save",
            "previewFingerprint": fp,
        },
    )
    assert save_res.is_error is False
    assert save_res.structured_content is not None
    data = save_res.structured_content["data"]
    assert data["imported_count"] == 2
    assert data["manuscript_revision"] == 1
    assert data["stylometric_profile"]["mode"] == "combined"

    store = SequenceStore(seq_id)
    assert len(store.list_manuscript_revisions()) == 1
    assert _sidecar_files(work_dir(seq_id)) == []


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
    }


def test_pack_backup_captures_and_restores_sequence_db_safely(workspace: Path) -> None:
    """snapshot_after_stage_save backs up sequence.db alongside pack.json, essay_pack_restore
    restores it cleanly, and a corrupted snapshot sequence.db is refused safely."""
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

    snap_info = snapshot_after_stage_save(seq_id, "5", "Saved version one.")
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

    prev = essay_pack_restore(seq_id, snap_id, "preview")
    assert prev["ok"] is True, prev
    assert prev["wrote"] is False
    assert prev["sequence_db"] is True
    # Preview must not revert revision 2 yet.
    latest_before_save = store.load_latest_manuscript()
    assert latest_before_save is not None
    assert latest_before_save.revision == 2

    restored = essay_pack_restore(seq_id, snap_id, "save")
    assert restored["ok"] is True, restored
    assert restored["stored"] is True
    assert restored["sequence_db"] is True

    latest_after_restore = store.load_latest_manuscript()
    assert latest_after_restore is not None
    assert latest_after_restore.revision == 1
    assert latest_after_restore.ir_sha256 == rev1.ir_sha256
    assert _sidecar_files(work_dir(seq_id)) == []

    # Corrupt sequence.db inside the snapshot -> restore MUST refuse with snapshot-corrupt
    # and leave the live sequence.db completely untouched!
    (snap_dir / SEQUENCE_DB_NAME).write_bytes(b"not-a-valid-sqlite-file")
    bad = essay_pack_restore(seq_id, snap_id, "preview")
    assert bad["ok"] is False
    assert bad["refused"] == "snapshot-corrupt"
    still_intact = store.load_latest_manuscript()
    assert still_intact is not None
    assert still_intact.ir_sha256 == rev1.ir_sha256
