"""Regression tests for PR 2 Part A: stages, Stage 10, server, and tool_reply P0 fixes."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from helpers import (
    mac_handoff_sequence_dir,
    picked,
    plant_gathered_source,
    plant_stage9_pass,
    with_word_references,
)

from essay_writer import server as essay_server
from essay_writer import tool_reply
from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.stages import follow_up, late_chain, stage7, stage_run
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import (
    inherited_lock_pending,
    inherited_locks,
    load_pointer,
    snapshot_inherited_locks,
)
from essay_writer.word.word import word_manifest, write_docx
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.projects import essay_sequence_new
from essay_writer.workspace.roll_forward import read_roll_record
from essay_writer.workspace.state import load_state, save_state

MODULE = "POL1001AA"
BRIEF = """
Assignment title: Comparative policy essay
Module title: Policy analysis
Module code: POL1001AA
Word count: 1000 words (+/- 10%).
Assignment task: Critically evaluate two regional policy interventions using academic evidence.
Title page: module title, module code, assignment title, and the word count.
Pages: Arial, size 12. 2.5 cm margins on all sides. Page numbers in the lower right.
# Marking criteria/feedback form
| Criterion | 70+ |
| Analysis | Critical and evidence-based |
"""


def _write_brief(module: str = MODULE, text: str = BRIEF) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _open_seq(
    module: str = MODULE, *, parent: str | None = None, start_stage: str | None = None
) -> str:
    kwargs: dict[str, Any] = {}
    if start_stage is not None:
        kwargs["start_stage"] = start_stage
    preview = essay_sequence_new(module, "preview", parent, **kwargs)
    assert preview["ok"] is True, preview
    saved = essay_sequence_new(
        module,
        "save",
        parent,
        previewFingerprint=preview["previewFingerprint"],
        **kwargs,
    )
    assert saved["ok"] is True, saved
    return str(saved["version_id"])


def _look(seq: str, *extra: str) -> str:
    lines = list(basics_pass_lines(seq))
    lines.extend(extra)
    return "\n".join(lines)


def _save_stage(seq: str, stage: str, look: str) -> dict[str, Any]:
    preview = essay_stage(seq, stage, "preview", look)
    assert preview["ok"] is True, preview
    saved = essay_stage(seq, stage, "save", look, **picked(preview))
    assert saved["ok"] is True, saved
    return saved


@pytest.mark.parametrize("phrase", ["all fine", "skip", "none"])
def test_non_stage7_no_change_phrases_do_not_bypass_confirm_card(
    workspace: Path, phrase: str
) -> None:
    """P0-1: no-change/skip phrasing on Stage 1 must refuse with confirm-card and keep waiting state."""
    _write_brief()
    seq = _open_seq()
    look = _look(seq, "Scope covers two regional policy interventions with academic evidence.")
    preview = essay_stage(seq, "1", "preview", look)
    assert preview["ok"] is True, preview

    note_path = work_dir(seq) / "tracking" / "1.md"
    note_before = note_path.read_text(encoding="utf-8")
    pointer_before = load_pointer(seq)
    assert pointer_before["waiting_stage"] == "1"
    assert pointer_before["waiting_digest"]

    blocked = essay_stage(seq, "1", "save", phrase)
    assert blocked["ok"] is False, blocked
    assert blocked.get("refused") == "confirm-card"

    pointer_after = load_pointer(seq)
    assert pointer_after["waiting_stage"] == pointer_before["waiting_stage"]
    assert pointer_after["waiting_digest"] == pointer_before["waiting_digest"]
    assert pointer_after["revision"] == pointer_before["revision"]
    assert note_path.read_text(encoding="utf-8") == note_before


def test_stage10_normalized_pack_hash_preserves_missing_final_word_stop_and_avoids_redundant_reads(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-2: Stage 10 hashes the normalized pack and does not re-open source docx redundantly."""
    _write_brief()
    seq = _open_seq()
    plant_gathered_source(seq)
    documents = workspace / "Documents"
    documents.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))

    body_text = " ".join(["Policy evidence demonstrates clear outcomes [@S1]."] * 120)
    # Intentionally store bare module code in essay_id to exercise normalization.
    pack = with_word_references(
        {
            "essay_id": seq,
            "title": "Comparative policy essay",
            "referencing": "harvard",
            "assessment": "Comparative policy essay",
            "module_title": "Policy analysis",
            "word_count_acknowledged": True,
            "sections": [
                {"heading": "Introduction", "body": body_text},
                {"heading": "Conclusion", "body": "The interventions improve outcomes [@S1]."},
            ],
        }
    )
    source = work_dir(seq) / "output" / f"{seq}.docx"
    manifested_pack, report = word_manifest(seq, dict(pack), product_log=False)
    write_docx(seq, manifested_pack, report, source)

    bare_pack = dict(pack)
    bare_pack["essay_id"] = MODULE
    state = load_state(seq)
    state["saved_pack"] = bare_pack
    save_state(seq, state)

    plant_stage9_pass(seq, source)

    ref_in_docx_calls = 0
    real_ref_in_docx = late_chain._reference_lines_in_docx

    def counting_ref_in_docx(path: Path) -> int:
        nonlocal ref_in_docx_calls
        ref_in_docx_calls += 1
        return real_ref_in_docx(path)

    monkeypatch.setattr(late_chain, "_reference_lines_in_docx", counting_ref_in_docx)

    first = late_chain.write_stage10(seq, documents=documents)
    assert first["ok"] is True, first
    assert first["copied"] is True
    assert ref_in_docx_calls == 0

    mark_path = source.with_name(".stage10-copied.json")
    recorded = json.loads(mark_path.read_text(encoding="utf-8"))
    # Normalized pack hash was recorded (not bare module code).
    assert recorded["pack_sha256"] != late_chain._stage10_pack_sha(bare_pack)

    # Repeat call reuses the recorded delivery.
    second = late_chain.write_stage10(seq, documents=documents)
    assert second["ok"] is True, second
    assert second.get("reused") is True

    # Delete the copied final Word file; repeat call must stop with MISSING_FINAL_WORD.
    copied_final = mac_handoff_sequence_dir(documents, seq) / f"{MODULE}-final.docx"
    if not copied_final.is_file():
        copied_final = documents / f"{MODULE}-10" / f"{MODULE}-final.docx"
    assert copied_final.is_file()
    copied_final.unlink()
    third = late_chain.write_stage10(seq, documents=documents)
    assert third["ok"] is False, third
    assert third["reason"] == late_chain.MISSING_FINAL_WORD
    assert not copied_final.exists()


def test_stage7_note_edits_reads_draft_text_once(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-2b: stage7.note_edits binds existing_draft once instead of calling draft_text 3x."""
    _write_brief()
    seq = _open_seq()
    stage7.save_stage7(seq, {"asked": True, "questions": ["Any edits needed?"]})

    calls = 0

    def fake_draft_text(essay_id: str) -> str:
        nonlocal calls
        calls += 1
        assert essay_id == seq
        return "Initial policy draft with clear claims."

    monkeypatch.setattr(stage7, "draft_text", fake_draft_text)
    result = stage7.note_edits(seq, answers="all fine", edited=None, web_check=None)
    assert result["ok"] is True, result
    assert result["draft_read"] is True
    assert calls == 1


def test_inherited_lock_keep_preserves_waiting_card_on_refusal(workspace: Path) -> None:
    """P0-3: refused _inherited_lock_keep must leave waiting_stage, waiting_digest, and revision intact."""
    _write_brief()
    seq = _open_seq()
    _save_stage(seq, "1", _look(seq, "Stage 1 scope locked."))
    # Mint a waiting Stage 2 card so waiting_stage/waiting_digest are active.
    valid_stage2 = _look(seq, "Thesis: Regional interventions improve outcomes with evidence.")
    preview2 = essay_stage(seq, "2", "preview", valid_stage2)
    assert preview2["ok"] is True, preview2

    before = load_pointer(seq)
    assert before["waiting_stage"] == "2"
    assert before["waiting_digest"]

    # An inherited row whose text fails _collect_stage_misses (fails basics/assignment gate).
    bad_row = {
        "stage": "2",
        "title": "Stage 2",
        "essay_id": f"{MODULE}-0",
        "look": "Too short and missing required opening.",
    }
    res = stage_run._inherited_lock_keep(seq, "2", None, before, bad_row)
    assert res["ok"] is False, res

    after = load_pointer(seq)
    assert after["waiting_stage"] == before["waiting_stage"]
    assert after["waiting_digest"] == before["waiting_digest"]
    assert after["revision"] == before["revision"]


def test_clone_with_start_stage_gt_1_clears_carried_inherited_locks(workspace: Path) -> None:
    """P0-4: cloning with start_stage > '1' does not leave pending inherited locks for carried stages."""
    _write_brief()
    parent = _open_seq()
    _save_stage(parent, "1", _look(parent, "Stage 1 scope locked."))
    _save_stage(parent, "2", _look(parent, "Thesis: Regional interventions work cleanly."))
    _save_stage(parent, "3", _look(parent, "Plan: Introduction, analysis, evaluation, conclusion."))

    # Default start_stage="1" retains pending inherited locks for stages 2 and 3.
    child_v2 = _open_seq(parent=parent)
    assert {row["stage"] for row in inherited_locks(child_v2)} == {"2", "3"}
    assert inherited_lock_pending(child_v2, "2") is not None
    assert inherited_lock_pending(child_v2, "3") is not None

    # Cloning at start_stage="3" carries stage 2 (so only stage 3 remains pending).
    child_v3 = _open_seq(parent=parent, start_stage="3")
    assert inherited_lock_pending(child_v3, "2") is None
    assert inherited_lock_pending(child_v3, "3") is not None

    # Cloning at start_stage="annotated-bibliography" carries stages 1, 2, 3 (no pending locks).
    child_v4 = _open_seq(parent=parent, start_stage="annotated-bibliography")
    assert inherited_lock_pending(child_v4, "2") is None
    assert inherited_lock_pending(child_v4, "3") is None
    assert inherited_locks(child_v4) == []

    # Even if parent's roll-forward.json already had inherited_locks (v2), snapshot with start_stage="5" clears them.
    staging = work_dir(child_v2)
    snapshot_inherited_locks(staging, parent, start_stage="5")
    roll = read_roll_record(staging) or {}
    assert not roll.get("inherited_locks")


def test_stage1_save_confirm_does_not_create_mac_folder_on_pointer_lost(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-5a: _save_confirm must only call ensure_sequence_mac_folder after commit succeeds."""
    _write_brief()
    seq = _open_seq()
    look = _look(seq, "Stage 1 scope for pointer-lost test.")
    preview = essay_stage(seq, "1", "preview", look)
    assert preview["ok"] is True, preview

    mac_calls: list[str] = []

    def spy_ensure_mac(essay_id: str) -> dict[str, Any]:
        mac_calls.append(essay_id)
        return {"created": True}

    def fail_commit(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "stored": False, "refused": "pointer-lost", "reason": "Stale pointer."}

    monkeypatch.setattr(stage_run, "ensure_sequence_mac_folder", spy_ensure_mac)
    monkeypatch.setattr(stage_run, "_commit_with_next_card", fail_commit)

    reply = essay_stage(seq, "1", "save", look, **picked(preview))
    assert reply["ok"] is False
    assert mac_calls == []


def test_follow_up_research_locks_handles_damaged_state(workspace: Path) -> None:
    """P0-5c: damaged state.json must not crash follow_up._research_locks or attach_plan_encourage."""
    _write_brief()
    seq = _open_seq()
    state_path = work_dir(seq) / "state.json"
    state_path.write_text("{corrupt json", encoding="utf-8")

    assert follow_up._research_locks(seq) == []
    body = {"ok": True, "stored": True, "stage": "3"}
    out = follow_up.attach_plan_encourage(body, seq, "Plan: Introduction and analysis.")
    assert out["ok"] is True


def test_tool_reply_eqr_marker_guards_and_bounded_heading_cache(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-5d: corrupt/symlinked EQR marker and RepoSaveRefused do not crash; heading cache is thread-safe & bounded."""
    marker = tool_reply._eqr_first_run_marker_path()
    assert marker is not None
    marker.parent.mkdir(parents=True, exist_ok=True)

    # Corrupt UTF-8 bytes
    marker.write_bytes(b"\xff\xfe\x00\x80")
    assert tool_reply._eqr_first_run_seen() is False

    # Symlink marker must not be read or overwritten
    target = workspace / "outside.json"
    target.write_text(json.dumps({"spoken": True}), encoding="utf-8")
    marker.unlink()
    marker.symlink_to(target)
    assert tool_reply._eqr_first_run_seen() is False
    tool_reply._mark_eqr_first_run_seen()
    assert marker.is_symlink()

    # RepoSaveRefused on write must not crash
    marker.unlink()
    monkeypatch.setattr(
        tool_reply,
        "replace_text",
        lambda *_a, **_kw: (_ for _ in ()).throw(RepoSaveRefused("blocked")),
    )
    tool_reply._mark_eqr_first_run_seen()

    # Thread-safe and bounded _LAST_STANDING_HEADING
    with tool_reply._HEADING_LOCK:
        tool_reply._LAST_STANDING_HEADING.clear()

    errors: list[Exception] = []

    def worker(offset: int) -> None:
        try:
            for idx in range(100):
                ws_key = f"/example/ws-{offset}-{idx}"
                monkeypatch.setattr(tool_reply, "_heading_workspace_key", lambda k=ws_key: k)
                reply: dict[str, Any] = {"ok": True, "stored": True, "essay_id": f"{MODULE}-1"}
                tool_reply.attach_standing_heading(
                    reply,
                    tool="essay_stage",
                    arguments={"essay_id": f"{MODULE}-1", "step": "save"},
                )
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    with tool_reply._HEADING_LOCK:
        assert len(tool_reply._LAST_STANDING_HEADING) <= tool_reply._MAX_STANDING_HEADING_KEYS


def test_server_status_lifespan_drain_logs_exception_rate_limited(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-5b: _status_lifespan._drain records unexpected errors via note_exception (rate-limited)."""
    import anyio

    from essay_writer.diagnostics import build_status, incident

    logged: list[Exception] = []

    def fake_note_exception(exc: BaseException, **_kwargs: Any) -> None:
        if isinstance(exc, Exception):
            logged.append(exc)

    async def failing_flush(_send: Any) -> None:
        raise RuntimeError("push-failed")

    monkeypatch.setattr(build_status, "bound_mcp_session", lambda: object())
    monkeypatch.setattr(build_status, "flush_student_push", failing_flush)
    monkeypatch.setattr(incident, "note_exception", fake_note_exception)

    async def exercise() -> None:
        async with essay_server._status_lifespan(object()):  # type: ignore[arg-type]
            await anyio.sleep(0.6)

    asyncio.run(exercise())
    # Should have logged at least once, and rate-limiting keeps it at exactly 1 within 0.6s.
    assert len(logged) == 1
    assert isinstance(logged[0], RuntimeError)
