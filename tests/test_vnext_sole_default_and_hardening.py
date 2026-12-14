"""Tests for sole 7-tool default launch and workflow safety hardening.

Covers:
1. Bare ``server.main([])`` launches ``run_vnext_writer_stdio``;
   ``server.main(["--reviewer"])`` launches ``run_vnext_reviewer_stdio``;
   ``--vnext``, ``--vnext --reviewer``, and ``--reviewer --vnext`` remain accepted aliases.
2. ``essay_project(action="archive" | "unarchive")`` refuses pre-update
   legacy folders with ``legacy-format-readonly`` (byte-for-byte unchanged, no
   ``archived.json``, no ``.drafts/``, no ``sequence.db``), and archives/unarchives
   current vNext modules cleanly with zero ``.drafts/`` created.
3. ``essay_system(action="backups", mode="restore")`` never allows
   instant-overwrite via ``confirm=True`` or ``step="save"`` — it always verifies
   the snapshot and stages a SHA-256-bound ``pending_tx`` (or confirms via live
   MCP Form Elicitation ``elicit_form``).
4. ``essay_draft(action="commit_section", stage_preview=True)`` rejects
   early preview staging before Stop 1 (``plan-approval-required``) and Stop 3
   (``writing-sheet-required``) with zero ``pending_tx`` rows written.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from helpers import make_standard_pdf
from mcp import types

import essay_writer.server as server_mod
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
from essay_writer.engine.evidence_verify import verify_and_open_evidence
from essay_writer.engine.fsm import (
    WorkflowGateError,
    commit_section,
    require_drafting_stops,
    skip_micro_writing_sheet,
)
from essay_writer.mcp.server_vnext import (
    build_vnext_writer_server,
    dispatch_writer_tool,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
)
from essay_writer.workspace.paths import (
    archived_path,
    essay_dir,
    is_archived,
    sequence_dir,
    unassigned_dir,
    uploads_dir,
    work_dir,
)
from essay_writer.workspace.vnext_projects import vnext_sequence_clone


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))
    return root


def _snapshot_tree_hashes(folder: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    if not folder.exists():
        return snapshot
    for item in sorted(folder.rglob("*")):
        rel = item.relative_to(folder).as_posix()
        if item.is_file():
            snapshot[rel] = hashlib.sha256(item.read_bytes()).hexdigest()
        elif item.is_dir():
            snapshot[rel + "/"] = "DIR"
    return snapshot


def _seed_contract_evidence_plan(
    root: Path,
    *,
    module: str,
    number: int = 1,
) -> tuple[str, Path, SequenceStore]:
    del root
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    folder.mkdir(parents=True, exist_ok=True)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2023.pdf").write_bytes(
        make_standard_pdf(
            [
                [
                    "12",
                    "Urban Congestion Pricing",
                    "Peak traffic fell 18 percent across the inner charging zone.",
                ],
            ]
        )
    )
    store = SequenceStore(seq_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Does urban congestion pricing lower emissions fairly?",
            word_band=WordBand(min_words=15, max_words=1500, target_words=1000),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(),
            gather_floor=1,
        ),
        actor="student",
    )
    verified = verify_and_open_evidence(
        seq_id,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Urban Congestion Pricing",
                    authors=("Smith, J.",),
                    year="2023",
                    locator="sources/smith-2023.pdf",
                    journal="Transport Policy",
                    volume="128",
                    issue="2",
                    pages="12",
                ),
            )
        ),
        base_dir=folder,
    )
    store.save_evidence(verified.catalog, actor="assistant")
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Cordon charges cut peak traffic quickly when bus lanes expand.",
            nodes=(
                ClaimNode(
                    claim_id="c1",
                    section_id="sec-1",
                    claim_text="Inner-city pricing reduces peak car trips.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
                ),
            ),
        ),
        actor="assistant",
    )
    return seq_id, folder, store


# ---------------------------------------------------------------------------
# 1. Sole 7-tool default launch + --vnext compatibility aliases
# ---------------------------------------------------------------------------


def test_bare_server_main_and_reviewer_default_to_vnext_with_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bare essay-writer and essay-writer --reviewer launch vNext stdio by default;
    --vnext flags remain accepted compatibility aliases."""
    called: list[str] = []

    def _forbid_legacy() -> Any:
        raise AssertionError("Legacy server builder must not be invoked by server.main()")

    monkeypatch.setattr(server_mod, "build_server", _forbid_legacy)
    monkeypatch.setattr(server_mod, "build_review_server", _forbid_legacy)
    monkeypatch.setattr(server_mod, "run_vnext_writer_stdio", lambda: called.append("writer"))
    monkeypatch.setattr(server_mod, "run_vnext_reviewer_stdio", lambda: called.append("reviewer"))

    server_mod.main([])
    server_mod.main(["--reviewer"])
    server_mod.main(["--vnext"])
    server_mod.main(["--vnext", "--reviewer"])
    server_mod.main(["--reviewer", "--vnext"])

    assert called == ["writer", "reviewer", "writer", "reviewer", "reviewer"]


# ---------------------------------------------------------------------------
# 2. Archive/unarchive legacy guard + zero .drafts/ on vNext
# ---------------------------------------------------------------------------


def test_archive_and_unarchive_refuse_legacy_modules_and_leave_files_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Archiving or unarchiving a pre-update legacy module returns legacy-format-readonly,
    creates no archived.json / .drafts/ / sequence.db, and leaves the module byte-for-byte intact."""
    _setup_workspace(tmp_path, monkeypatch)

    # Case A: Active legacy module (versions/1/state.json, no sequence.db, no archived.json).
    legacy_mod_a = "URB8101"
    legacy_v1 = sequence_dir(legacy_mod_a, 1)
    legacy_v1.mkdir(parents=True, exist_ok=True)
    (legacy_v1 / "state.json").write_text(
        json.dumps({"essay_id": f"{legacy_mod_a}-1", "stage": "open"}),
        encoding="utf-8",
    )
    mod_a_root = essay_dir(legacy_mod_a)
    before_a = _snapshot_tree_hashes(mod_a_root)

    res_arch = dispatch_writer_tool("essay_project", {"action": "archive", "module": legacy_mod_a})
    assert res_arch.is_error is True
    assert res_arch.structured_content is not None
    assert res_arch.structured_content["ok"] is False
    assert res_arch.structured_content["error_code"] == "legacy-format-readonly"
    assert not archived_path(legacy_mod_a).exists()
    assert not (mod_a_root / ".drafts").exists()
    assert not (legacy_v1 / SEQUENCE_DB_NAME).exists()
    assert _snapshot_tree_hashes(mod_a_root) == before_a

    # Case B: Already-archived legacy module (archived.json + versions/1/draft.json, no sequence.db).
    legacy_mod_b = "URB8102"
    legacy_b_v1 = sequence_dir(legacy_mod_b, 1)
    legacy_b_v1.mkdir(parents=True, exist_ok=True)
    (legacy_b_v1 / "draft.json").write_text(
        json.dumps({"title": "Older Essay", "sections": []}),
        encoding="utf-8",
    )
    archived_path(legacy_mod_b).write_text(
        json.dumps({"module": legacy_mod_b, "versions": [f"{legacy_mod_b}-1"]}) + "\n",
        encoding="utf-8",
    )
    mod_b_root = essay_dir(legacy_mod_b)
    before_b = _snapshot_tree_hashes(mod_b_root)

    res_unarch = dispatch_writer_tool(
        "essay_project", {"action": "unarchive", "module": legacy_mod_b}
    )
    assert res_unarch.is_error is True
    assert res_unarch.structured_content is not None
    assert res_unarch.structured_content["ok"] is False
    assert res_unarch.structured_content["error_code"] == "legacy-format-readonly"
    assert archived_path(legacy_mod_b).is_file()
    assert not (mod_b_root / ".drafts").exists()
    assert not (legacy_b_v1 / SEQUENCE_DB_NAME).exists()
    assert _snapshot_tree_hashes(mod_b_root) == before_b


def test_archive_and_unarchive_vnext_module_creates_zero_drafts_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Archiving and unarchiving a current vNext module updates archived.json cleanly
    with ZERO .drafts/ directories or files created anywhere under the module."""
    _setup_workspace(tmp_path, monkeypatch)

    module = "URB8103"
    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": module})
    assert res_create.is_error is False, res_create
    mod_root = essay_dir(module)
    seq_folder = work_dir(f"{module}-1")
    assert (seq_folder / SEQUENCE_DB_NAME).is_file()

    # Archive current vNext module.
    res_arch = dispatch_writer_tool("essay_project", {"action": "archive", "module": module})
    assert res_arch.is_error is False, res_arch
    assert res_arch.structured_content is not None
    assert res_arch.structured_content["ok"] is True
    assert is_archived(module) is True
    assert not (mod_root / ".drafts").exists()
    assert not (seq_folder / ".drafts").exists()
    assert list(mod_root.rglob(".drafts")) == []

    # Archived module appears under view="unarchive" and disappears from view="continue".
    listed_active = dispatch_writer_tool("essay_project", {"action": "list", "view": "continue"})
    assert listed_active.structured_content is not None
    assert all(p["module"] != module for p in listed_active.structured_content["projects"])

    listed_arch = dispatch_writer_tool("essay_project", {"action": "list", "view": "unarchive"})
    assert listed_arch.structured_content is not None
    assert any(p["module"] == module for p in listed_arch.structured_content["projects"])

    # Unarchive current vNext module -> archived.json removed, zero .drafts/.
    res_unarch = dispatch_writer_tool("essay_project", {"action": "unarchive", "module": module})
    assert res_unarch.is_error is False, res_unarch
    assert res_unarch.structured_content is not None
    assert res_unarch.structured_content["ok"] is True
    assert is_archived(module) is False
    assert not archived_path(module).exists()
    assert list(mod_root.rglob(".drafts")) == []


# ---------------------------------------------------------------------------
# 3. Verified pending_tx backup restore without instant-overwrite bypass
# ---------------------------------------------------------------------------


def test_backup_restore_rejects_instant_overwrite_shortcut_and_requires_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Passing confirm=True or step='save' to essay_system(action='backups', mode='restore')
    must NOT immediately overwrite sequence.db — it must stage a verified pending_tx and only
    restore after explicit confirmation (confirm_action or live MCP Form Elicitation)."""
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_contract_evidence_plan(root, module="URB8104", number=1)
    store.approve_plan(actor="student")
    skip_micro_writing_sheet(store)

    rev1 = commit_section(
        store,
        "sec-1",
        "Introduction",
        "Version one original text backed by verified source [@S1, p. 12].",
        title="Urban Congestion Pricing",
    ).manuscript
    assert rev1.revision == 1

    res_bkp = dispatch_writer_tool(
        "essay_system", {"action": "backups", "essay_id": seq_id, "mode": "create"}
    )
    assert res_bkp.is_error is False, res_bkp
    assert res_bkp.structured_content is not None
    snap_id = res_bkp.structured_content["data"]["snapshot_id"]

    # Advance to revision 2.
    rev2 = commit_section(
        store,
        "sec-1",
        "Introduction",
        "Version two newer draft text that must not be overwritten unconfirmed [@S1, p. 12].",
    ).manuscript
    assert rev2.revision == 2

    # 3a. confirm=True must NOT overwrite sequence.db directly — must stage pending_tx!
    res_confirm_flag = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "essay_id": seq_id,
            "mode": "restore",
            "snapshot": snap_id,
            "confirm": True,
        },
    )
    assert res_confirm_flag.is_error is False, res_confirm_flag
    assert res_confirm_flag.structured_content is not None
    assert res_confirm_flag.structured_content["data"]["staged"] is True
    tx_id_1 = res_confirm_flag.structured_content["data"]["tx_id"]
    assert isinstance(tx_id_1, str) and tx_id_1
    latest_still_rev2 = store.load_latest_manuscript()
    assert latest_still_rev2 is not None
    assert latest_still_rev2.ir_sha256 == rev2.ir_sha256
    pending_row = store.load_pending_tx(tx_id_1)
    assert pending_row is not None
    assert pending_row.payload.get("sequence_db_sha256")

    # 3b. step="save" must ALSO NOT overwrite sequence.db directly — must stage pending_tx!
    res_save_step = dispatch_writer_tool(
        "essay_system",
        {
            "action": "backups",
            "essay_id": seq_id,
            "mode": "restore",
            "snapshot": snap_id,
            "step": "save",
        },
    )
    assert res_save_step.is_error is False, res_save_step
    assert res_save_step.structured_content is not None
    assert res_save_step.structured_content["data"]["staged"] is True
    latest_still_rev2_again = store.load_latest_manuscript()
    assert latest_still_rev2_again is not None
    assert latest_still_rev2_again.ir_sha256 == rev2.ir_sha256

    # 3c. Explicit confirm_action on staged tx_id restores rev1 cleanly!
    res_confirm_tx = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq_id, "tx_id": tx_id_1},
    )
    assert res_confirm_tx.is_error is False, res_confirm_tx
    assert res_confirm_tx.structured_content is not None
    assert res_confirm_tx.structured_content["data"]["resolution"]["status"] == "confirmed"
    restored_via_tx = store.load_latest_manuscript()
    assert restored_via_tx is not None
    assert restored_via_tx.ir_sha256 == rev1.ir_sha256

    # Advance again to a newer revision to test live MCP Form Elicitation decline & accept.
    rev_elicit = commit_section(
        store,
        "sec-1",
        "Introduction",
        "Version three draft text used to verify live Form Elicitation restore [@S1, p. 12].",
    ).manuscript
    assert rev_elicit.ir_sha256 != rev1.ir_sha256

    # 3d. Live MCP Form Elicitation confirms and restores rev1 cleanly!
    class _FakeElicitSession:
        def __init__(self, response: types.ElicitResult) -> None:
            self.client_params = SimpleNamespace(capabilities={"elicitation": {"form": {}}})
            self.response = response
            self.calls: list[dict[str, Any]] = []

        async def elicit_form(
            self,
            message: str,
            requested_schema: dict[str, Any],
            related_request_id: Any = None,
        ) -> types.ElicitResult:
            self.calls.append(
                {
                    "message": message,
                    "requested_schema": requested_schema,
                    "related_request_id": related_request_id,
                }
            )
            return self.response

    writer_srv = build_vnext_writer_server()
    call_handler = writer_srv.get_request_handler("tools/call")
    assert call_handler is not None

    async def _run_elicitation() -> None:
        # Decline via elicit_form keeps rev_elicit untouched.
        decline_sess = _FakeElicitSession(types.ElicitResult(action="decline"))
        res_dec = await call_handler.handler(
            SimpleNamespace(session=decline_sess, request_id="req-bkp-decline", meta=None),  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_system",
                arguments={
                    "action": "backups",
                    "essay_id": seq_id,
                    "mode": "restore",
                    "snapshot": snap_id,
                    "confirm": True,
                },
            ),
        )
        assert res_dec.is_error is False
        assert len(decline_sess.calls) == 1
        assert res_dec.structured_content is not None
        assert res_dec.structured_content["data"]["decision"] == "discard"
        current_after_decline = store.load_latest_manuscript()
        assert current_after_decline is not None
        assert current_after_decline.ir_sha256 == rev_elicit.ir_sha256

        # Accept confirm via elicit_form restores rev1 with SHA-256 verification.
        accept_sess = _FakeElicitSession(
            types.ElicitResult(action="accept", content={"decision": "confirm"})
        )
        res_acc = await call_handler.handler(
            SimpleNamespace(session=accept_sess, request_id="req-bkp-accept", meta=None),  # type: ignore[arg-type]
            types.CallToolRequestParams(
                name="essay_system",
                arguments={
                    "action": "backups",
                    "essay_id": seq_id,
                    "mode": "restore",
                    "snapshot": snap_id,
                    "confirm": True,
                },
            ),
        )
        assert res_acc.is_error is False, res_acc
        assert len(accept_sess.calls) == 1
        assert res_acc.structured_content is not None
        assert res_acc.structured_content["data"]["elicitation_resolved"] is True
        assert res_acc.structured_content["data"]["decision"] == "confirm"
        restored_ms = store.load_latest_manuscript()
        assert restored_ms is not None
        assert restored_ms.ir_sha256 == rev1.ir_sha256

    anyio.run(_run_elicitation)


# ---------------------------------------------------------------------------
# 4. Reject early section preview staging before Stop 1 / Stop 3
# ---------------------------------------------------------------------------


def test_stage_preview_commit_section_rejected_before_stop1_and_stop3_with_zero_pending_tx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Attempting commit_section(..., stage_preview=True) before Stop 1 or Stop 3 fails
    immediately with plan-approval-required / writing-sheet-required and writes ZERO pending_tx rows."""
    root = _setup_workspace(tmp_path, monkeypatch)
    seq_id, _folder, store = _seed_contract_evidence_plan(root, module="URB8105", number=1)

    # Direct public helper check before Stop 1.
    with pytest.raises(WorkflowGateError) as exc1:
        require_drafting_stops(store)
    assert exc1.value.code == "plan-approval-required"

    # MCP stage_preview=True before Stop 1 -> refused, ZERO pending_tx written!
    res_pre_stop1 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Early staged section before plan approval [@S1, p. 12].",
            "stage_preview": True,
        },
    )
    assert res_pre_stop1.is_error is True
    assert res_pre_stop1.structured_content is not None
    assert res_pre_stop1.structured_content["error_code"] == "plan-approval-required"
    assert store.list_pending_tx() == []

    # Approve Stop 1, leave Stop 3 (Micro Writing Sheet) pending.
    store.approve_plan(actor="student")
    assert store.is_plan_approved() is True
    assert store.get_writing_sheet_status() == "pending"

    # Direct public helper check before Stop 3.
    with pytest.raises(WorkflowGateError) as exc3:
        require_drafting_stops(store)
    assert exc3.value.code == "writing-sheet-required"

    # MCP step="preview" before Stop 3 -> refused, ZERO pending_tx written!
    res_pre_stop3 = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Early staged section before writing sheet stop [@S1, p. 12].",
            "step": "preview",
        },
    )
    assert res_pre_stop3.is_error is True
    assert res_pre_stop3.structured_content is not None
    assert res_pre_stop3.structured_content["error_code"] == "writing-sheet-required"
    assert store.list_pending_tx() == []

    # Once Stop 3 is cleared, stage_preview=True succeeds cleanly.
    skip_micro_writing_sheet(store)
    require_drafting_stops(store)
    res_allowed = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Approved staged section after both stops clear [@S1, p. 12].",
            "stage_preview": True,
        },
    )
    assert res_allowed.is_error is False, res_allowed
    assert res_allowed.structured_content is not None
    assert res_allowed.structured_content["data"]["staged"] is True
    assert len(store.list_pending_tx()) == 1


def test_archive_unarchive_allows_vnext_module_with_leftover_root_drafts_but_refuses_mixed_and_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A current vNext module root with a leftover .drafts/ dir archives/unarchives cleanly
    while leaving sequence.db byte-identical; mixed and pure-legacy modules stay strictly read-only."""
    _setup_workspace(tmp_path, monkeypatch)

    # Case 1: Current vNext module with leftover root .drafts/essay_project_archive/consumed.json
    mod_current = "URB8106"
    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": mod_current})
    assert res_create.is_error is False, res_create
    mod_current_root = essay_dir(mod_current)
    seq_db_file = work_dir(f"{mod_current}-1") / SEQUENCE_DB_NAME
    assert seq_db_file.is_file()
    db_bytes_before = seq_db_file.read_bytes()

    leftover_dir = mod_current_root / ".drafts" / "essay_project_archive"
    leftover_dir.mkdir(parents=True, exist_ok=True)
    (leftover_dir / "consumed.json").write_text('{"module": "URB8106"}\n', encoding="utf-8")

    res_arch = dispatch_writer_tool("essay_project", {"action": "archive", "module": mod_current})
    assert res_arch.is_error is False, res_arch
    assert res_arch.structured_content is not None
    assert res_arch.structured_content["ok"] is True
    assert archived_path(mod_current).is_file()
    assert seq_db_file.read_bytes() == db_bytes_before

    res_unarch = dispatch_writer_tool(
        "essay_project", {"action": "unarchive", "module": mod_current}
    )
    assert res_unarch.is_error is False, res_unarch
    assert res_unarch.structured_content is not None
    assert res_unarch.structured_content["ok"] is True
    assert not archived_path(mod_current).exists()
    assert seq_db_file.read_bytes() == db_bytes_before

    # Case 2: Mixed module (versions/1/sequence.db + legacy versions/2/draft.json + root .drafts/)
    mod_mixed = "URB8107"
    assert (
        dispatch_writer_tool("essay_project", {"action": "create", "module": mod_mixed}).is_error
        is False
    )
    mixed_v2 = sequence_dir(mod_mixed, 2)
    mixed_v2.mkdir(parents=True, exist_ok=True)
    (mixed_v2 / "draft.json").write_text(
        '{"title": "Older draft", "sections": []}\n', encoding="utf-8"
    )
    mixed_drafts = essay_dir(mod_mixed) / ".drafts" / "essay_project_archive"
    mixed_drafts.mkdir(parents=True, exist_ok=True)
    (mixed_drafts / "consumed.json").write_text('{"module": "URB8107"}\n', encoding="utf-8")
    mixed_before = _snapshot_tree_hashes(essay_dir(mod_mixed))

    res_mixed_arch = dispatch_writer_tool(
        "essay_project", {"action": "archive", "module": mod_mixed}
    )
    assert res_mixed_arch.is_error is True
    assert res_mixed_arch.structured_content is not None
    assert res_mixed_arch.structured_content["error_code"] == "legacy-format-readonly"
    assert _snapshot_tree_hashes(essay_dir(mod_mixed)) == mixed_before

    # Case 3: Pure legacy module root with only .drafts/ (no versions/*/sequence.db)
    mod_pure_legacy = "URB8108"
    legacy_root = essay_dir(mod_pure_legacy)
    (legacy_root / ".drafts" / "essay_project_archive").mkdir(parents=True, exist_ok=True)
    (legacy_root / ".drafts" / "essay_project_archive" / "consumed.json").write_text(
        '{"module": "URB8108"}\n', encoding="utf-8"
    )
    legacy_before = _snapshot_tree_hashes(legacy_root)

    res_pure_arch = dispatch_writer_tool(
        "essay_project", {"action": "archive", "module": mod_pure_legacy}
    )
    assert res_pure_arch.is_error is True
    assert res_pure_arch.structured_content is not None
    assert res_pure_arch.structured_content["error_code"] == "legacy-format-readonly"
    assert _snapshot_tree_hashes(legacy_root) == legacy_before


def test_commit_section_and_stage_preview_rejected_on_fresh_sequence_without_contract_or_claim_graph(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fresh sequences missing contract, claim graph, or both must reject both stage_preview=True
    (with zero pending_tx rows) and direct commit_section with plan-approval-required."""
    _setup_workspace(tmp_path, monkeypatch)

    # Case 1: Fresh sequence with NO contract and NO claim graph.
    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": "URB8109"})
    assert res_create.is_error is False, res_create
    seq_id = "URB8109-1"
    store = SequenceStore(seq_id)

    res_stage_empty = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Early draft on fresh sequence with no contract or plan [@S1].",
            "stage_preview": True,
        },
    )
    assert res_stage_empty.is_error is True
    assert res_stage_empty.structured_content is not None
    assert res_stage_empty.structured_content["ok"] is False
    assert res_stage_empty.structured_content["error_code"] == "plan-approval-required"
    assert store.list_pending_tx() == []

    with pytest.raises(WorkflowGateError) as exc_direct:
        commit_section(
            store,
            "sec-1",
            "Introduction",
            "Direct commit on fresh sequence with no contract or plan [@S1].",
        )
    assert exc_direct.value.code == "plan-approval-required"
    assert store.load_latest_manuscript() is None

    # Case 2: Sequence with contract ONLY (no claim graph yet).
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="Does congestion pricing lower emissions fairly?",
            word_band=WordBand(min_words=15, max_words=1500, target_words=1000),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(),
            gather_floor=1,
        ),
        actor="student",
    )

    res_stage_no_graph = dispatch_writer_tool(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "body_markdown": "Early draft with contract only and no argument plan [@S1].",
            "stage_preview": True,
        },
    )
    assert res_stage_no_graph.is_error is True
    assert res_stage_no_graph.structured_content is not None
    assert res_stage_no_graph.structured_content["ok"] is False
    assert res_stage_no_graph.structured_content["error_code"] == "plan-approval-required"
    assert store.list_pending_tx() == []

    with pytest.raises(WorkflowGateError) as exc_no_graph:
        commit_section(
            store,
            "sec-1",
            "Introduction",
            "Direct commit with contract only and no argument plan [@S1].",
        )
    assert exc_no_graph.value.code == "plan-approval-required"
    assert store.load_latest_manuscript() is None


@pytest.mark.parametrize(
    ("module", "rel_path", "payload"),
    [
        ("URB8110", "draft.json", '{"title": "Legacy Root Draft", "sections": []}\n'),
        ("URB8111", "state.json", '{"essay_id": "URB8111", "stage": "open"}\n'),
        ("URB8112", "sources.json", '{"sources": []}\n'),
        ("URB8113", "tracking/stage.json", '{"current": "3", "saved": ["1", "2"]}\n'),
    ],
)
def test_root_legacy_files_alongside_vnext_db_and_drafts_remain_readonly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    module: str,
    rel_path: str,
    payload: str,
) -> None:
    """Direct root legacy files alongside versions/1/sequence.db and leftover .drafts/
    still refuse archive with legacy-format-readonly, keep sequence.db byte-identical,
    and write no archived.json."""
    _setup_workspace(tmp_path, monkeypatch)

    res_create = dispatch_writer_tool("essay_project", {"action": "create", "module": module})
    assert res_create.is_error is False, res_create
    mod_root = essay_dir(module)
    seq_db_file = work_dir(f"{module}-1") / SEQUENCE_DB_NAME
    assert seq_db_file.is_file()
    db_bytes_before = seq_db_file.read_bytes()

    leftover = mod_root / ".drafts" / "essay_project_archive"
    leftover.mkdir(parents=True, exist_ok=True)
    (leftover / "consumed.json").write_text(f'{{"module": "{module}"}}\n', encoding="utf-8")

    legacy_file = mod_root / rel_path
    legacy_file.parent.mkdir(parents=True, exist_ok=True)
    legacy_file.write_text(payload, encoding="utf-8")

    assert is_legacy_readonly_folder(mod_root) is True

    res_arch = dispatch_writer_tool("essay_project", {"action": "archive", "module": module})
    assert res_arch.is_error is True
    assert res_arch.structured_content is not None
    assert res_arch.structured_content["ok"] is False
    assert res_arch.structured_content["error_code"] == "legacy-format-readonly"
    assert not archived_path(module).exists()
    assert seq_db_file.read_bytes() == db_bytes_before


def test_legacy_readonly_symlink_safety_never_trusts_or_writes_through_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlinked versions/ or versions/1 alongside root .drafts/ stays legacy-format-readonly
    with outside targets untouched; symlinked .drafts, draft.json, and tracking are never
    written through."""
    _setup_workspace(tmp_path, monkeypatch)

    # Prepare an outside real vNext sequence.db that an attacker might point a symlink at.
    outside_root = tmp_path / "outside-vnext"
    outside_v1 = outside_root / "versions" / "1"
    outside_v1.mkdir(parents=True, exist_ok=True)
    outside_store = SequenceStore("URB8199-1", db_path=outside_v1 / SEQUENCE_DB_NAME)
    outside_store.initialize()
    outside_db = outside_v1 / SEQUENCE_DB_NAME
    outside_db_bytes = outside_db.read_bytes()

    # Case 1: Symlinked versions/ directory alongside root .drafts/ -> stays legacy-readonly.
    mod_sym_versions = "URB8114"
    root_1 = essay_dir(mod_sym_versions)
    (root_1 / ".drafts").mkdir(parents=True, exist_ok=True)
    (root_1 / "versions").symlink_to(outside_root / "versions")
    assert is_legacy_readonly_folder(root_1) is True

    res_1 = dispatch_writer_tool("essay_project", {"action": "archive", "module": mod_sym_versions})
    assert res_1.is_error is True
    assert res_1.structured_content is not None
    assert res_1.structured_content["error_code"] == "legacy-format-readonly"
    assert not archived_path(mod_sym_versions).exists()
    assert outside_db.read_bytes() == outside_db_bytes

    # Case 2: Symlinked versions/1 alongside root .drafts/ -> stays legacy-readonly.
    mod_sym_v1 = "URB8115"
    root_2 = essay_dir(mod_sym_v1)
    (root_2 / ".drafts").mkdir(parents=True, exist_ok=True)
    (root_2 / "versions").mkdir(parents=True, exist_ok=True)
    (root_2 / "versions" / "1").symlink_to(outside_v1)
    assert is_legacy_readonly_folder(root_2) is True

    res_2 = dispatch_writer_tool("essay_project", {"action": "archive", "module": mod_sym_v1})
    assert res_2.is_error is True
    assert res_2.structured_content is not None
    assert res_2.structured_content["error_code"] == "legacy-format-readonly"
    assert not archived_path(mod_sym_v1).exists()
    assert outside_db.read_bytes() == outside_db_bytes

    # Case 3: Symlinked .drafts, draft.json, and tracking are never written through.
    outside_trap = tmp_path / "outside-trap"
    outside_trap.mkdir(parents=True, exist_ok=True)
    outside_draft_file = outside_trap / "draft.json"
    outside_draft_payload = b'{"title": "Outside sentinel", "sections": []}\n'
    outside_draft_file.write_bytes(outside_draft_payload)
    outside_tracking = outside_trap / "tracking"
    outside_tracking.mkdir(parents=True, exist_ok=True)
    outside_stage_file = outside_tracking / "stage.json"
    outside_stage_payload = b'{"current": "2", "saved": ["1"]}\n'
    outside_stage_file.write_bytes(outside_stage_payload)
    outside_drafts_dir = outside_trap / "drafts-target"
    outside_drafts_dir.mkdir(parents=True, exist_ok=True)
    outside_drafts_marker = outside_drafts_dir / "keep.txt"
    outside_drafts_marker.write_bytes(b"untouched\n")
    trap_before = _snapshot_tree_hashes(outside_trap)

    mod_sym_artifacts = "URB8116"
    assert (
        dispatch_writer_tool(
            "essay_project", {"action": "create", "module": mod_sym_artifacts}
        ).is_error
        is False
    )
    root_3 = essay_dir(mod_sym_artifacts)
    (root_3 / ".drafts").symlink_to(outside_drafts_dir)
    (root_3 / "draft.json").symlink_to(outside_draft_file)
    (root_3 / "tracking").symlink_to(outside_tracking)

    # Metadata check does not follow symlinks or mutate targets.
    assert is_legacy_readonly_folder(root_3) is False
    res_3 = dispatch_writer_tool(
        "essay_project", {"action": "archive", "module": mod_sym_artifacts}
    )
    assert res_3.is_error is False, res_3
    assert archived_path(mod_sym_artifacts).is_file()
    assert _snapshot_tree_hashes(outside_trap) == trap_before
    assert outside_draft_file.read_bytes() == outside_draft_payload
    assert outside_stage_file.read_bytes() == outside_stage_payload
    assert outside_drafts_marker.read_bytes() == b"untouched\n"


def test_vnext_delete_refuses_symlinked_module_and_versions_ancestors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting a sequence or module refuses when Essay-writer/<module> or versions/ is a
    symlink pointing outside the workspace, leaving outside sentinel files untouched."""
    _setup_workspace(tmp_path, monkeypatch)

    # Case 1: Symlinked module directory Essay-writer/URB9101 -> outside_mod
    outside_mod = tmp_path / "outside-mod-delete"
    outside_v1 = outside_mod / "versions" / "1"
    outside_v1.mkdir(parents=True, exist_ok=True)
    SequenceStore("URB9101-1", db_path=outside_v1 / SEQUENCE_DB_NAME).initialize()
    sentinel_1 = outside_v1 / "sentinel.txt"
    sentinel_1.write_bytes(b"keep-outside-module\n")

    mod_link = essay_dir("URB9101")
    mod_link.parent.mkdir(parents=True, exist_ok=True)
    mod_link.symlink_to(outside_mod)

    res_seq_del = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9101",
            "version": "1",
            "where": "grokbot",
            "step": "save",
        },
    )
    assert res_seq_del.is_error is True
    assert res_seq_del.structured_content is not None
    assert res_seq_del.structured_content["ok"] is False
    assert sentinel_1.read_bytes() == b"keep-outside-module\n"
    assert (outside_v1 / SEQUENCE_DB_NAME).is_file()

    res_mod_del = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9101",
            "where": "grokbot",
            "step": "save",
        },
    )
    assert res_mod_del.is_error is True
    assert res_mod_del.structured_content is not None
    assert res_mod_del.structured_content["ok"] is False
    assert sentinel_1.read_bytes() == b"keep-outside-module\n"
    assert (outside_v1 / SEQUENCE_DB_NAME).is_file()

    # Case 2: Symlinked versions/ directory Essay-writer/URB9102/versions -> outside_versions
    outside_versions = tmp_path / "outside-versions-delete"
    outside_v1_b = outside_versions / "1"
    outside_v1_b.mkdir(parents=True, exist_ok=True)
    SequenceStore("URB9102-1", db_path=outside_v1_b / SEQUENCE_DB_NAME).initialize()
    sentinel_2 = outside_v1_b / "sentinel.txt"
    sentinel_2.write_bytes(b"keep-outside-versions\n")

    mod_2 = essay_dir("URB9102")
    mod_2.mkdir(parents=True, exist_ok=True)
    (mod_2 / "versions").symlink_to(outside_versions)

    res_ver_del = dispatch_writer_tool(
        "essay_project",
        {
            "action": "delete",
            "module": "URB9102",
            "version": "1",
            "where": "grokbot",
            "step": "save",
        },
    )
    assert res_ver_del.is_error is True
    assert res_ver_del.structured_content is not None
    assert res_ver_del.structured_content["ok"] is False
    assert sentinel_2.read_bytes() == b"keep-outside-versions\n"
    assert (outside_v1_b / SEQUENCE_DB_NAME).is_file()


def test_vnext_upload_unassigned_refuses_symlinked_loose_dir_without_copy_or_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When loose/ (unassigned_dir) is a symlink pointing outside the workspace,
    essay_intake(action='upload_file') refuses, writes nothing, and leaves the outside file intact."""
    _setup_workspace(tmp_path, monkeypatch)

    outside_loose = tmp_path / "outside-loose"
    outside_loose.mkdir(parents=True, exist_ok=True)
    secret_file = outside_loose / "secret-note.txt"
    secret_payload = b"outside-secret-do-not-copy-or-unlink\n"
    secret_file.write_bytes(secret_payload)

    loose_path = unassigned_dir()
    loose_path.parent.mkdir(parents=True, exist_ok=True)
    loose_path.symlink_to(outside_loose)

    res = dispatch_writer_tool(
        "essay_intake",
        {
            "action": "upload_file",
            "name": "secret-note.txt",
            "module": "URB9100",
            "create": True,
            "step": "save",
        },
    )
    assert res.is_error is True
    assert res.structured_content is not None
    assert res.structured_content["ok"] is False
    assert secret_file.is_file()
    assert secret_file.read_bytes() == secret_payload
    assert not (uploads_dir("URB9100") / "secret-note.txt").exists()


def test_vnext_sequence_clone_refuses_symlinked_module_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """vnext_sequence_clone refuses when Essay-writer/<module> (or versions/) is a symlink
    pointing outside the workspace, creating neither versions/2 nor last-saved.json outside."""
    _setup_workspace(tmp_path, monkeypatch)

    outside_mod = tmp_path / "outside-mod-clone"
    outside_v1 = outside_mod / "versions" / "1"
    outside_v1.mkdir(parents=True, exist_ok=True)
    SequenceStore("URB9103-1", db_path=outside_v1 / SEQUENCE_DB_NAME).initialize()

    mod_link = essay_dir("URB9103")
    mod_link.parent.mkdir(parents=True, exist_ok=True)
    mod_link.symlink_to(outside_mod)

    res = vnext_sequence_clone("URB9103", step="save")
    assert res["ok"] is False
    assert not (outside_mod / "versions" / "2").exists()
    assert not (outside_mod / "last-saved.json").exists()
