"""Tests for the one-active-version-per-module roll-forward invariant."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest
from docx import Document
from helpers import setup_workspace, write_standard_pdf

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
from essay_writer.engine.compiler import compile_deliverables
from essay_writer.engine.evidence_verify import verify_and_open_evidence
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
from essay_writer.engine.roll_forward import roll_forward_sequence
from essay_writer.engine.ui_delete_archived import compute_archived_trash_plan
from essay_writer.engine.ui_sources import load_sources_view_state
from essay_writer.mcp.confirm_mw import stage_pending_action
from essay_writer.mcp.popup_copy import roll_forward_popup_body, roll_forward_popup_copy
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.mcp.tx_fallback import is_chat_fallback, mark_chat_fallback
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import sequence_dir, work_dir, workspace_root


def _snapshot_tree_hashes(folder: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.name.endswith(".lock"):
            continue
        out[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _seed_active_drafted_v1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str,
    compile_v1: bool = False,
) -> tuple[str, Path, Path | None]:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    folder.mkdir(parents=True, exist_ok=True)
    write_standard_pdf(
        folder,
        "sources/smith-2023.pdf",
        [
            [
                "12",
                "Urban Transit Pricing",
                "Cordon charges reduced weekday peak car traffic by 18 percent in inner corridors.",
            ]
        ],
    )
    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate equitable urban congestion pricing.",
        word_band=WordBand(min_words=10, max_words=600, target_words=100),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(
            RubricRow(
                criterion="Critical Evaluation",
                weight_percent=100.0,
                top_band_description="Integrates empirical evidence with balanced critique.",
            ),
        ),
        gather_floor=1,
    )
    store.save_contract(contract, actor="student")
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Transit Pricing",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/smith-2023.pdf",
                printed_pages=("12",),
                quotes=(
                    "Cordon charges reduced weekday peak car traffic by 18 percent in inner corridors.",
                ),
                key_findings=("Cordon charges reduced weekday peak car traffic.",),
            ),
        )
    )
    verified = verify_and_open_evidence(seq_id, catalog, base_dir=folder)
    store.save_evidence(verified.catalog, actor="assistant")
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon charges lower peak car traffic.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-intro",
                    claim_text="Cordon charges cut peak car traffic.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store, actor="student")
    commit_section(
        store,
        "sec-intro",
        "Introduction",
        (
            "City cordon charges reduce weekday peak car traffic across central corridors [@S1, p. 12]. "
            "Targeted bus rebates keep commuter costs fair."
        ),
        title="Equitable Urban Congestion Pricing",
    )
    docx_path: Path | None = None
    if compile_v1:
        ctx = inspect_for_review(seq_id)
        verdict = build_review_verdict(ctx, passed=True, rubric_rows=contract.rubric_criteria)
        record_review_verdict(seq_id, verdict)
        store.approve_draft_for_compile(verdict.ir_sha256, actor="student")
        compiled = compile_deliverables(seq_id, store=store)
        docx_path = compiled.docx_path
    return seq_id, folder, docx_path


def _seed_predraft_v1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str,
) -> tuple[str, Path]:
    setup_workspace(tmp_path, monkeypatch, isolate_home=True)
    seq_id = f"{module}-1"
    folder = sequence_dir(module, 1)
    folder.mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="b" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Assess urban transit priority lanes.",
            word_band=WordBand(min_words=10, max_words=600, target_words=100),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(),
            gather_floor=1,
        ),
        actor="student",
    )
    return seq_id, folder


def test_store_archive_reason_legacy_compat_superseded_empty_ir_and_pruning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_codecs import VERSION_ARCHIVED_REASON_META_KEY

    v1_id, v1_folder = _seed_predraft_v1(tmp_path, monkeypatch, module="ONE1001")
    store = SequenceStore(v1_id)

    info_before = store.version_archived_info()
    assert info_before == {
        "archived": False,
        "archived_at": None,
        "ir_sha256": None,
        "reason": None,
    }

    with pytest.raises(ValueError, match="ir_sha256"):
        store.mark_version_archived("", reason="compiled")
    with pytest.raises(ValueError, match="ir_sha256"):
        store.seal_compiled_and_archive("")
    with pytest.raises(ValueError, match="reason"):
        store.mark_version_archived("a" * 64, reason="bogus")  # type: ignore[arg-type]

    pending = stage_pending_action(
        store,
        action="approve_plan",
        summary="Approve plan",
        diff_preview="Plan preview",
        payload={"kind": "approve_plan"},
    )
    mark_chat_fallback(pending.tx_id, reason="test")
    assert is_chat_fallback(pending.tx_id) is True

    sealed = store.mark_version_archived(
        "",
        actor="system",
        reason="superseded",
        superseded_by="ONE1001-2",
    )
    assert sealed["archived"] is True
    assert sealed["ir_sha256"] == ""
    assert sealed["reason"] == "superseded"
    assert store.get_meta(VERSION_ARCHIVED_REASON_META_KEY) == "superseded"
    assert store.list_pending_tx() == []
    assert is_chat_fallback(pending.tx_id) is False

    info_after = store.version_archived_info()
    assert info_after["archived"] is True
    assert info_after["ir_sha256"] == ""
    assert info_after["reason"] == "superseded"

    prov = [ev for ev in store.list_provenance() if ev["event_type"] == "version_archived"]
    assert len(prov) == 1
    assert prov[0]["details"]["reason"] == "superseded"
    assert prov[0]["details"]["superseded_by"] == "ONE1001-2"

    legacy_id = "ONE1001-2"
    legacy_dir = sequence_dir("ONE1001", 2)
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_store = SequenceStore(legacy_id)
    legacy_store.initialize()
    legacy_store.mark_version_archived("f" * 64, actor="system")
    conn = sqlite3.connect(str(legacy_dir / SEQUENCE_DB_NAME))
    try:
        conn.execute(
            "DELETE FROM meta WHERE key = ?",
            (VERSION_ARCHIVED_REASON_META_KEY,),
        )
        conn.commit()
    finally:
        conn.close()

    legacy_info = SequenceStore.open_readonly(legacy_id).version_archived_info()
    assert legacy_info["archived"] is True
    assert legacy_info["reason"] == "compiled"
    assert compute_phase(SequenceStore.open_readonly(legacy_id)) is Phase.COMPLETE
    assert v1_folder.is_dir()


def test_roll_forward_from_active_drafted_v1_freezes_v1_and_honest_readers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1002", compile_v1=False
    )
    v1_store = SequenceStore(v1_id)
    assert v1_store.is_version_archived() is False

    pending = stage_pending_action(
        v1_store,
        action="commit_section",
        summary="Pending edit on V1",
        diff_preview="preview",
        payload={"kind": "commit_section"},
    )
    mark_chat_fallback(pending.tx_id, reason="test")

    rolled = roll_forward_sequence(v1_id, target_stage=4)
    v2_id = rolled["essay_id"]
    assert v2_id == "ONE1002-2"
    assert rolled["parent_archived"] is True
    assert rolled["frozen_versions"] == [v1_id]

    ro_v1 = SequenceStore.open_readonly(v1_id)
    assert ro_v1.is_version_archived() is True
    v1_info = ro_v1.version_archived_info()
    assert v1_info["reason"] == "superseded"
    assert v1_info["ir_sha256"] == ro_v1.load_latest_manuscript().ir_sha256  # type: ignore[union-attr]
    assert ro_v1.is_compiled_for() is False
    assert ro_v1.list_pending_tx() == []
    assert is_chat_fallback(pending.tx_id) is False
    assert compute_phase(ro_v1) is Phase.VERIFY_AND_REVISE

    ro_v2 = SequenceStore.open_readonly(v2_id)
    assert ro_v2.is_version_archived() is False
    assert ro_v2.version_archived_info()["reason"] is None

    res_mut = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": v1_id,
            "section_id": "sec-intro",
            "heading": "Introduction",
            "body_markdown": "Illegal edit on superseded V1 [@S1, p. 12].",
        },
    )
    assert res_mut.is_error is True
    sc_mut = res_mut.structured_content
    assert sc_mut is not None
    assert sc_mut["error_code"] == "version-archived-readonly"
    assert sc_mut["data"]["version_archived_reason"] == "superseded"
    assert sc_mut["data"]["status_label"] == "Saved version"
    assert "approved word file" not in sc_mut["summary"].casefold()

    res_prev = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": v1_id})
    assert res_prev.is_error is False
    sc_prev = res_prev.structured_content
    assert sc_prev is not None
    assert sc_prev["phase"] == "VERIFY_AND_REVISE"
    assert sc_prev["data"]["compiled"] is False
    assert sc_prev["data"]["ready"] is False
    assert sc_prev["data"]["version_archived"] is True
    assert sc_prev["data"]["version_archived_reason"] == "superseded"
    assert sc_prev["data"]["compiled_deliverables"] == {}
    assert sc_prev["data"]["draft_status"] != "compiled"
    assert "approved word file" not in sc_prev["summary"].casefold()

    res_resume = dispatch_writer_tool("essay_project", {"action": "resume", "essay_id": v1_id})
    assert res_resume.is_error is False
    sc_res = res_resume.structured_content
    assert sc_res is not None
    assert sc_res["phase"] == "VERIFY_AND_REVISE"
    assert sc_res["version_archived"] is True
    assert sc_res["version_archived_reason"] == "superseded"
    assert sc_res["draft_status"] != "compiled"
    assert "compiled" not in sc_res["summary"].casefold()
    snap_v1 = resume_status(ro_v1)
    assert snap_v1.version_archived is True
    assert snap_v1.version_archived_reason == "superseded"
    assert snap_v1.draft_status != "compiled"

    res_list = dispatch_writer_tool("essay_project", {"action": "list", "module": "ONE1002"})
    assert res_list.is_error is False
    sc_list = res_list.structured_content
    assert sc_list is not None
    by_id = {p["essay_id"]: p for p in sc_list["projects"]}
    assert by_id[v1_id]["version_archived"] is True
    assert by_id[v1_id]["version_archived_reason"] == "superseded"
    assert by_id[v1_id]["status_label"] == "Saved version"
    assert by_id[v1_id]["read_only"] is True
    assert by_id[v1_id]["phase"] == "VERIFY_AND_REVISE"
    assert "compiled_deliverables" not in by_id[v1_id]
    assert by_id[v2_id]["version_archived"] is False
    assert by_id[v2_id]["version_archived_reason"] is None
    assert by_id[v2_id]["status_label"] == "Current"
    assert by_id[v2_id]["read_only"] is False

    ui_state = load_sources_view_state(essay_id=v1_id)
    ui_dict = ui_state.payload_dict
    assert ui_dict["read_only"] is True
    assert ui_dict["phase"] == "VERIFY_AND_REVISE"
    assert ui_dict["ai_use_declaration"] is None
    ui_by_id = {p["essay_id"]: p for p in ui_dict["projects"]}
    assert ui_by_id[v1_id]["version_archived"] is True
    assert ui_by_id[v1_id]["version_archived_reason"] == "superseded"
    assert ui_by_id[v1_id]["status_label"] == "Saved version"
    assert ui_by_id[v1_id]["read_only"] is True
    assert ui_by_id[v2_id]["version_archived"] is False
    assert ui_by_id[v2_id]["version_archived_reason"] is None
    assert ui_by_id[v2_id]["status_label"] == "Current"
    assert ui_by_id[v2_id]["read_only"] is False

    trash_plan = compute_archived_trash_plan(v1_id)
    assert trash_plan.version_archived is True
    assert trash_plan.scope == "version"
    assert trash_plan.target_path == work_dir(v1_id)

    from essay_writer.engine.compiler import CompileError

    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(v1_id)
    assert exc_info.value.code == "version-archived-readonly"
    assert "approved word file" not in exc_info.value.message.casefold()


def test_fresh_start_from_predraft_v1_freezes_v1_without_manuscript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, _v1_folder = _seed_predraft_v1(tmp_path, monkeypatch, module="ONE1003")

    res = dispatch_writer_tool(
        "essay_project",
        {"action": "clone", "module": "ONE1003", "parent": v1_id, "fresh_start": True},
    )
    assert res.is_error is False
    sc = res.structured_content
    assert sc is not None
    assert sc["essay_id"] == "ONE1003-2"
    rolled = sc["data"]["roll_forward"]
    assert rolled["frozen_versions"] == [v1_id]
    assert rolled["parent_archived"] is True

    ro_v1 = SequenceStore.open_readonly(v1_id)
    info = ro_v1.version_archived_info()
    assert info["archived"] is True
    assert info["reason"] == "superseded"
    assert info["ir_sha256"] == ""
    assert ro_v1.load_latest_manuscript() is None

    prev = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": v1_id})
    assert prev.is_error is False
    sc_prev = prev.structured_content
    assert sc_prev is not None
    assert sc_prev["data"]["compiled"] is False
    assert sc_prev["data"]["ready"] is False
    assert sc_prev["data"]["version_archived"] is True
    assert sc_prev["data"]["version_archived_reason"] == "superseded"
    assert sc_prev["data"]["draft_status"] == "no_draft"


def test_restore_older_compiled_v1_while_v2_active_freezes_v2_and_preserves_v1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _v1_docx = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1004", compile_v1=True
    )
    v1_hashes = _snapshot_tree_hashes(v1_folder)
    assert SequenceStore.open_readonly(v1_id).version_archived_info()["reason"] == "compiled"

    r2 = roll_forward_sequence(v1_id, target_stage=4)
    v2_id = r2["essay_id"]
    assert v2_id == "ONE1004-2"
    assert r2["frozen_versions"] == []
    assert SequenceStore.open_readonly(v2_id).is_version_archived() is False

    r3 = roll_forward_sequence(v1_id, target_stage=4)
    v3_id = r3["essay_id"]
    assert v3_id == "ONE1004-3"
    assert r3["frozen_versions"] == [v2_id]
    assert r3["parent_archived"] is True

    assert _snapshot_tree_hashes(v1_folder) == v1_hashes
    assert SequenceStore.open_readonly(v1_id).version_archived_info()["reason"] == "compiled"

    ro_v2 = SequenceStore.open_readonly(v2_id)
    assert ro_v2.is_version_archived() is True
    assert ro_v2.version_archived_info()["reason"] == "superseded"
    prov_v2 = [ev for ev in ro_v2.list_provenance() if ev["event_type"] == "version_archived"]
    assert prov_v2 and prov_v2[-1]["details"]["superseded_by"] == v3_id

    ro_v3 = SequenceStore.open_readonly(v3_id)
    assert ro_v3.is_version_archived() is False
    assert ro_v3.version_archived_info()["reason"] is None

    res_list = dispatch_writer_tool("essay_project", {"action": "list", "module": "ONE1004"})
    assert res_list.is_error is False
    sc_list = res_list.structured_content
    assert sc_list is not None
    by_id = {p["essay_id"]: p for p in sc_list["projects"]}
    assert by_id[v1_id]["status_label"] == "Completed (archived)"
    assert by_id[v1_id]["version_archived_reason"] == "compiled"
    assert by_id[v2_id]["status_label"] == "Saved version"
    assert by_id[v2_id]["version_archived_reason"] == "superseded"
    assert by_id[v3_id]["status_label"] == "Current"
    assert by_id[v3_id]["version_archived_reason"] is None


def test_failed_roll_forward_and_upload_leave_active_versions_unfrozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    v1_id, v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1005", compile_v1=False
    )
    v1_hashes = _snapshot_tree_hashes(v1_folder)

    bad_docx = tmp_path / "empty-edits.docx"
    Document().save(str(bad_docx))
    with pytest.raises(ValueError, match="No essay body paragraphs"):
        roll_forward_sequence(v1_id, target_stage=4, edited_docx_path=bad_docx)
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is False
    assert _snapshot_tree_hashes(v1_folder) == v1_hashes
    assert not sequence_dir("ONE1005", 2).exists()

    good_docx = tmp_path / "good-edits.docx"
    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph(
        "Revised cordon charges reduce peak traffic across central corridors (Smith, 2023, p. 12)."
    )
    doc.save(str(good_docx))

    res = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "essay_id": v1_id,
            "source_path": str(good_docx),
            "rollForward": True,
            "start_stage": 4,
        },
    )
    assert res.is_error is False
    sc = res.structured_content
    assert sc is not None
    assert sc["essay_id"] == "ONE1005-2"
    assert sc["data"]["roll_forward"]["frozen_versions"] == [v1_id]
    assert SequenceStore.open_readonly(v1_id).version_archived_info()["reason"] == "superseded"
    assert SequenceStore.open_readonly("ONE1005-2").is_version_archived() is False


def test_freeze_superseded_siblings_skips_symlinks_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.roll_forward_freeze import freeze_superseded_siblings

    v1_id, _v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1006", compile_v1=False
    )
    outside_dir = tmp_path / "outside-version-dir"
    outside_dir.mkdir()
    outside_dir_db = outside_dir / SEQUENCE_DB_NAME
    SequenceStore("OUTSIDE-DIR-1", db_path=outside_dir_db).initialize()
    sequence_dir("ONE1006", 2).symlink_to(outside_dir)

    v3_dir = sequence_dir("ONE1006", 3)
    v3_dir.mkdir(parents=True, exist_ok=True)
    outside_db = tmp_path / "outside.db"
    SequenceStore("OUTSIDE-1", db_path=outside_db).initialize()
    (v3_dir / SEQUENCE_DB_NAME).symlink_to(outside_db)

    v4_dir = sequence_dir("ONE1006", 4)
    v4_dir.mkdir(parents=True, exist_ok=True)
    SequenceStore("ONE1006-4").initialize()

    frozen, warnings = freeze_superseded_siblings(
        "ONE1006",
        child_num=4,
        child_id="ONE1006-4",
        ws_root=workspace_root(),
    )
    assert frozen == [v1_id]
    assert "Skipped symlinked version folder for ONE1006-2." in warnings
    assert "Skipped symlinked version folder for ONE1006-3." in warnings
    assert SequenceStore.open_readonly(v1_id).version_archived_info()["reason"] == "superseded"
    assert (
        SequenceStore.open_readonly("OUTSIDE-DIR-1", db_path=outside_dir_db).is_version_archived()
        is False
    )
    assert (
        SequenceStore.open_readonly("OUTSIDE-1", db_path=outside_db).is_version_archived() is False
    )


def test_freeze_superseded_siblings_skips_legacy_archived_marker_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.roll_forward_freeze import freeze_superseded_siblings
    from essay_writer.workspace.paths import ARCHIVED_NAME

    v1_id, v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1009", compile_v1=False
    )
    (v1_folder / ARCHIVED_NAME).write_text('{"archived": true}\n', encoding="utf-8")
    v1_db_bytes = (v1_folder / SEQUENCE_DB_NAME).read_bytes()

    v2_dir = sequence_dir("ONE1009", 2)
    v2_dir.mkdir(parents=True, exist_ok=True)
    SequenceStore("ONE1009-2").initialize()

    frozen, warnings = freeze_superseded_siblings(
        "ONE1009",
        child_num=2,
        child_id="ONE1009-2",
        ws_root=workspace_root(),
    )
    assert frozen == []
    assert warnings == []
    assert (v1_folder / SEQUENCE_DB_NAME).read_bytes() == v1_db_bytes
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is False


def test_reset_for_roll_forward_clears_raw_version_archived_reason_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_codecs import VERSION_ARCHIVED_REASON_META_KEY

    v1_id, v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1010", compile_v1=False
    )
    SequenceStore(v1_id).mark_version_archived(
        "", actor="system", reason="superseded", superseded_by="ONE1010-2"
    )
    assert (
        SequenceStore.open_readonly(v1_id).get_meta(VERSION_ARCHIVED_REASON_META_KEY)
        == "superseded"
    )

    staging_dir = v1_folder.parent / ".2.partial"
    staging_dir.mkdir(parents=True, exist_ok=True)
    staging_db = staging_dir / SEQUENCE_DB_NAME
    staging_db.write_bytes((v1_folder / SEQUENCE_DB_NAME).read_bytes())

    staging_store = SequenceStore("ONE1010-2", db_path=staging_db)
    staging_store.reset_for_roll_forward("ONE1010-2", target_stage=4, parent_id=v1_id)
    assert staging_store.is_version_archived() is False
    assert staging_store.get_meta(VERSION_ARCHIVED_REASON_META_KEY) is None


def test_superseded_and_unarchived_parent_popup_copy_and_refusal_surfaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.mcp.transactions import _archived_readonly_error
    from essay_writer.workspace.vnext_projects import vnext_upload_unassigned

    copy = roll_forward_popup_copy(
        lang="en",
        parent_num=1,
        child_num=2,
        from_docx=False,
        fresh_start=False,
        parent_archived=True,
        parent_archived_reason="superseded",
        target_stage=4,
    )
    assert "finished essay" not in copy.lead.casefold()
    assert "read-only saved version" in copy.lead.casefold()

    summary, lines = roll_forward_popup_body(
        lang="en",
        parent_id="ONE1007-1",
        parent_num=1,
        child_id="ONE1007-2",
        child_num=2,
        target_stage=4,
        fresh_start=False,
        parent_archived=True,
        parent_archived_reason="superseded",
    )
    assert "finished essay" not in summary.casefold()
    assert any("saved read-only" in ln.casefold() for ln in lines)

    unarch_copy = roll_forward_popup_copy(
        lang="en",
        parent_num=1,
        child_num=2,
        from_docx=False,
        fresh_start=False,
        parent_archived=False,
        target_stage=4,
    )
    assert "read-only saved version" in unarch_copy.lead.casefold()
    assert "stays untouched" not in unarch_copy.lead.casefold()

    unarch_summary, unarch_lines = roll_forward_popup_body(
        lang="en",
        parent_id="ONE1007-1",
        parent_num=1,
        child_id="ONE1007-2",
        child_num=2,
        target_stage=4,
        fresh_start=False,
        parent_archived=False,
    )
    assert "read-only saved version" in unarch_summary.casefold()
    assert any("read-only saved version" in ln.casefold() for ln in unarch_lines)

    v1_id, _v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1011", compile_v1=False
    )
    roll_forward_sequence(v1_id, target_stage=4)

    tx_err = _archived_readonly_error(v1_id)
    assert tx_err.code == "version-archived-readonly"
    assert "read-only saved version" in tx_err.message.casefold()
    assert "approved word file" not in tx_err.message.casefold()

    upload_res = vnext_upload_unassigned(name="notes.pdf", module="ONE1011")
    assert upload_res["ok"] is False
    assert upload_res["refused"] == "version-archived-readonly"
    assert "read-only saved version" in str(upload_res["reason"]).casefold()
    assert "finished and archived" not in str(upload_res["reason"]).casefold()


def test_roll_forward_freezes_multiple_legacy_active_siblings_and_sanitizes_imported_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.store.sequence_codecs import VERSION_ARCHIVED_REASON_META_KEY
    from essay_writer.store.sequence_db import sanitize_imported_sequence_db

    v1_id, _v1_folder, _ = _seed_active_drafted_v1(
        tmp_path, monkeypatch, module="ONE1008", compile_v1=False
    )
    v2_id = "ONE1008-2"
    v2_dir = sequence_dir("ONE1008", 2)
    v2_dir.mkdir(parents=True, exist_ok=True)
    SequenceStore(v2_id).initialize()
    assert SequenceStore.open_readonly(v1_id).is_version_archived() is False
    assert SequenceStore.open_readonly(v2_id).is_version_archived() is False

    r3 = roll_forward_sequence(v1_id, target_stage=4)
    assert r3["essay_id"] == "ONE1008-3"
    assert r3["frozen_versions"] == [v1_id, v2_id]
    assert SequenceStore.open_readonly(v1_id).version_archived_info()["reason"] == "superseded"
    assert SequenceStore.open_readonly(v2_id).version_archived_info()["reason"] == "superseded"
    assert SequenceStore.open_readonly("ONE1008-3").is_version_archived() is False

    imported_copy = tmp_path / "imported-sequence.db"
    imported_copy.write_bytes((work_dir(v1_id) / SEQUENCE_DB_NAME).read_bytes())
    sanitize_imported_sequence_db(imported_copy, "ONE1008-4", remapped=True)
    sanitized_ro = SequenceStore.open_readonly("ONE1008-4", db_path=imported_copy)
    assert sanitized_ro.is_version_archived() is False
    assert sanitized_ro.get_meta(VERSION_ARCHIVED_REASON_META_KEY) is None
