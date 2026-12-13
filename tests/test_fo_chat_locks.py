"""FO chat locks, per-sequence logs, land SHA, and gates ml-events.

Stable ids: AC1–AC17.: Grok Bot and Grok Build share HANDLERS.
"""

import inspect
import json
import subprocess
from pathlib import Path

import pytest
from helpers import picked

from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.diagnostics.debug_log import debug_log_path, land_sha, ml_events_path
from essay_writer.install.first_run import mac_deliverables_record
from essay_writer.server import HANDLERS, INSTRUCTIONS
from essay_writer.shells import front_office, front_office_call
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_tool_description
from essay_writer.stages.stage_notes import render_tracking
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import (
    FO_STAGES_ROLL_FORWARD,
    STAGE_COMMIT,
    DamagedStageCommit,
    inherited_lock_pending,
    inherited_locks,
    load_pointer,
    prior_saved_lock_line,
    resolve_inherited_lock,
    saved_note_look,
    snapshot_inherited_locks,
)
from essay_writer.workspace.new_version import load_record
from essay_writer.workspace.paths import essay_dir, sequence_dir, work_dir
from essay_writer.workspace.projects import essay_project_delete, essay_sequence_new

MODULE = "RPT5001AA"
DIARY_BRIEF = """
Assignment title: Individual reflective diary
Module title: Practice module
Module code: RPT5001AA
Assignment task: Write four entries. Each entry names one decision and critically analyses it with theory and evidence.
One entry for each occasion: North occasion, South occasion, East occasion, and West occasion.
Title page: module title, module code, assignment title, registration number, and the word count.
# Marking criteria/feedback form
| Criterion | 70+ |
| Clarity | exact |
"""
ENTRY_LOCK = (
    "North occasion: the firm chose the corridor route.\n"
    "South occasion: the team delayed the launch.\n"
    "East occasion: the budget was re-cut.\n"
    "West occasion: the client asked for proof."
)
REPO = Path(__file__).resolve().parents[1]


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(DIARY_BRIEF, encoding="utf-8")


def _look(seq: str, *extra: str) -> str:
    lines = list(basics_pass_lines(seq))
    lines.extend(extra)
    return "\n".join(lines)


def _save_stage(seq: str, stage: str, look: str) -> None:
    draft = essay_stage(seq, stage, "preview", look)
    assert draft["ok"] is True, draft
    essay_stage(seq, stage, "save", look, **picked(draft))


def _parent_with_stage2_lock() -> str:
    _brief()
    draft = essay_sequence_new(MODULE, "preview")
    assert draft["ok"] is True, draft
    parent = essay_sequence_new(MODULE, "save", previewFingerprint=draft["previewFingerprint"])[
        "version_id"
    ]
    _save_stage(parent, "1", _look(parent, "Task noted for the diary."))
    _save_stage(parent, "2", _look(parent, ENTRY_LOCK, "The entries are the student's own."))
    return parent


def _child_from(parent: str) -> str:
    draft = essay_sequence_new(MODULE, "preview", parent)
    assert draft["ok"] is True, draft
    opened = essay_sequence_new(
        MODULE, "save", parent, previewFingerprint=draft["previewFingerprint"]
    )
    assert opened["ok"] is True, opened
    child = opened["version_id"]
    record = load_record(child)
    assert record is not None
    locks = record.get("inherited_locks") or []
    assert any(
        row.get("stage") == "2" and ENTRY_LOCK.splitlines()[0] in row.get("look", "")
        for row in locks
    )
    _save_stage(child, "1", _look(child, "Child opens on stage 1."))
    return child


def test_prior_saved_lock_named_before_revise_keep(workspace):
    """AC1. FO names prior save (stage, title, essay_id) before revise/keep."""
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    landed = essay_stage(child, "2", "preview")
    assert landed["ok"] is True, landed
    assert "card" not in landed
    prior = landed["prior_saved_lock"]
    assert prior["stage"] == "2"
    assert prior["essay_id"] == parent
    assert "Establish" in prior["title"] or "entries" in prior["title"].casefold()
    assert parent in prior_saved_lock_line(prior)
    assert "revise" in landed["next"].casefold()
    assert "keep" in landed["next"].casefold()


def test_keep_skips_confirm_revise_shows_card(workspace):
    """AC2. Confirm only on revise/re-lock; keep does not re-Confirm."""
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    assert "card" not in essay_stage(child, "2", "preview")
    kept = essay_stage(child, "2", "preview", lockChoice="keep")
    assert kept["stored"] is True, kept
    assert kept.get("inherited_keep") is True
    assert "card" not in kept
    assert load_pointer(child)["current"] == "3"

    child2 = _child_from(parent)
    essay_stage(child2, "2", "preview", lockChoice="revise")
    revised = essay_stage(
        child2, "2", "preview", _look(child2, ENTRY_LOCK, "The entries are the student's own.")
    )
    assert revised.get("card", {}).get("stage") == "2"


def test_inherited_lock_stays_until_the_revised_card_is_saved(workspace):
    """Revise does not clear the lock. A bare draft asks again until the card is saved."""
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    revised = essay_stage(child, "2", "preview", lockChoice="revise")
    assert revised.get("card", {}).get("stage") == "2"
    assert revised.get("stored") is not True
    bare = essay_stage(child, "2", "preview")
    assert bare.get("prior_saved_lock")
    assert bare.get("stored") is False
    note = (work_dir(child) / "tracking" / "2.md").read_text(encoding="utf-8")
    assert "North occasion" in note
    saved = essay_stage(child, "2", "save", **picked(revised))
    assert saved["stored"] is True, saved
    assert "prior_saved_lock" not in saved
    assert "North occasion" in (work_dir(child) / "tracking" / "2.md").read_text(encoding="utf-8")


def test_ac3_delete_scope_refuses_without_where(workspace):
    """AC3. Delete draft refuses until workspace|local|both is chosen."""
    parent = _parent_with_stage2_lock()
    mac_deliverables_record(parent).write_text(
        '{"paths": ["/tmp/example.docx"]}\n', encoding="utf-8"
    )
    refused = essay_project_delete(MODULE, "preview")
    assert refused["ok"] is False
    assert refused.get("needs_where_choice") is True
    assert refused.get("wrote") is False
    assert "grokbot" not in refused["reason"].casefold()
    assert "essay workspace only" in refused["reason"]
    allowed = essay_project_delete(MODULE, "preview", where="grokbot")
    assert allowed["ok"] is True
    assert allowed["where"] == "grokbot"


def test_ac4_no_silent_grokbot_when_mac_may_exist(workspace):
    """AC4. Omitted where does not silently become grokbot when Mac copies may exist."""
    parent = _parent_with_stage2_lock()
    mac_deliverables_record(parent).write_text(
        '{"paths": ["/tmp/example.docx"]}\n', encoding="utf-8"
    )
    refused = essay_project_delete(MODULE, "preview")
    assert refused["ok"] is False
    assert refused.get("needs_where_choice") is True
    assert refused.get("guessed") is not True


def test_ac5_suite_hooks_and_build_covered(workspace):
    """AC5. Shared handlers and FO copy are wired."""
    assert "delete_where_gate" in (
        REPO / "src" / "essay_writer" / "workspace" / "projects.py"
    ).read_text(encoding="utf-8")
    assert FO_STAGES_ROLL_FORWARD in stage_tool_description()
    assert "Mac-local" in INSTRUCTIONS or "Mac-local copies" in INSTRUCTIONS
    assert front_office()["handlers"]["essay_stage"] is HANDLERS["essay_stage"]
    assert front_office()["handlers"]["essay_project_delete"] is HANDLERS["essay_project_delete"]
    assert "stage_settings(" in inspect.getsource(stage_launch)


def test_ac6_child_inherits_parent_stage2_entry_locks(workspace):
    """AC6. sequence.new child inherits parent Stage 2 entry locks, not Basics-only."""
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    essay_stage(child, "2", "preview", lockChoice="revise")
    essay_stage(child, "2", "preview")
    note = (work_dir(child) / "tracking" / "2.md").read_text(encoding="utf-8")
    assert "North occasion" in note
    basics = "\n".join(basics_pass_lines(child))
    assert note.strip() != basics.strip()


def test_ac7_inherited_locks_visible_on_revise_keep_path(workspace):
    """AC7. Inherited entry locks visible on roll-forward revise/keep path."""
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    landed = essay_stage(child, "2", "preview")
    assert "North occasion" in landed.get("inherited_lock_preview", "")
    assert "North occasion" in landed["prior_saved_lock"]["look"]


def test_ac8_stage_events_write_sequence_debug_and_ml_paths(workspace, monkeypatch):
    """AC8. essay_id events append under that sequence debug.log and ml-events.jsonl."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    traced = front_office_call(
        "essay_stage",
        {"essay_id": child, "stage": "2", "step": "preview", "look": "AC8 trace line."},
    )
    assert traced["ok"] is True, traced
    assert debug_log_path(child).is_file()
    assert ml_events_path(child).is_file()
    log_text = debug_log_path(child).read_text(encoding="utf-8")
    ml_text = ml_events_path(child).read_text(encoding="utf-8")
    assert child in log_text
    assert f'"essay_id":"{child}"' in ml_text.replace(" ", "")


def test_ac9_two_sequences_do_not_share_one_long_debug_ml_trail(workspace, monkeypatch):
    """AC9. Two sequences keep separate long debug and ml trails."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    parent = _parent_with_stage2_lock()
    child_a = _child_from(parent)
    child_b = _child_from(parent)
    front_office_call(
        "essay_stage",
        {"essay_id": child_a, "stage": "2", "step": "preview", "look": "Trail A only."},
    )
    front_office_call(
        "essay_stage",
        {"essay_id": child_b, "stage": "2", "step": "preview", "look": "Trail B only."},
    )
    log_a = debug_log_path(child_a).read_text(encoding="utf-8")
    log_b = debug_log_path(child_b).read_text(encoding="utf-8")
    ml_a = ml_events_path(child_a).read_text(encoding="utf-8")
    ml_b = ml_events_path(child_b).read_text(encoding="utf-8")
    assert child_a in log_a and child_b not in log_a
    assert child_b in log_b and child_a not in log_b
    assert child_a in ml_a and child_b not in ml_a
    assert child_b in ml_b and child_a not in ml_b
    assert log_a != log_b
    assert ml_a != ml_b


def test_health_reports_real_land_sha_when_available(workspace):
    """AC10. essay_health includes land when install or git provides a SHA."""
    report = front_office_call("essay_health", {})
    assert report["alive"] is True
    expected = subprocess.check_output(
        ["git", "-C", str(REPO), "rev-parse", "HEAD"],
        text=True,
    ).strip()
    assert report.get("land") == expected
    assert report["land"] == land_sha()
    assert report["land"] != "unknown"


def test_new_sequence_debug_trail_opens_with_land_sha(workspace, monkeypatch):
    """AC11. A new sequence debug.log opens with the land SHA on its first line."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    front_office_call(
        "essay_stage",
        {"essay_id": child, "stage": "2", "step": "preview", "look": "AC11 land header."},
    )
    first = debug_log_path(child).read_text(encoding="utf-8").splitlines()[0]
    land = land_sha()
    assert land != "unknown"
    assert f"land={land}" in first
    assert f"essay_id={child}" in first
    assert "essay-writer.land" in first
    ml_first = json.loads(ml_events_path(child).read_text(encoding="utf-8").splitlines()[0])
    assert ml_first["tool"] == "essay-writer.land"
    assert ml_first.get("land") == land


def test_failed_essay_gates_outcome_names_refused_or_gate(workspace, monkeypatch):
    """AC12. Failed essay_gates ml-events outcome always carries refused and/or gate."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    body = front_office_call("essay_gates", {"essay_id": child})
    assert body["ok"] is False, body
    rows = [
        json.loads(line)
        for line in ml_events_path(child).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    outcomes = [row for row in rows if row.get("tool") == "essay_gates"]
    assert outcomes
    last = outcomes[-1]
    assert last["ok"] is False
    assert last.get("refused") or last.get("gate")
    if last.get("gate"):
        assert (
            last["gate"]
            in {
                "brief",
                "module",
                "genre",
                "body",
                "citations",
                "word-band",
                "references",
                "identity",
                "conclusion",
                "unquoted-exact",
            }
            or last["gate"].isdigit()
        )


def _parent_stage1_only() -> str:
    _brief()
    draft0 = essay_sequence_new(MODULE, "preview")
    parent = essay_sequence_new(MODULE, "save", previewFingerprint=draft0["previewFingerprint"])[
        "version_id"
    ]
    _save_stage(parent, "1", _look(parent, "Task noted for the diary."))
    return parent


def _open_child(parent: str) -> str:
    draft = essay_sequence_new(MODULE, "preview", parent)
    assert draft["ok"] is True, draft
    opened = essay_sequence_new(
        MODULE, "save", parent, previewFingerprint=draft["previewFingerprint"]
    )
    assert opened["ok"] is True, opened
    return opened["version_id"]


def test_local_delete_refuses_without_reachable_mac_paths(workspace):
    """AC13. local with no named paths refuses; nothing removed."""
    parent = _parent_with_stage2_lock()
    refused = essay_project_delete(MODULE, "preview", where="local")
    assert refused["ok"] is False
    assert refused["wrote"] is False
    assert refused.get("needs_local_paths") is True
    reason = refused.get("reason", "").casefold()
    assert "nothing" in reason and "removed" in reason
    assert sequence_dir(MODULE, int(parent.split("-")[-1])).is_dir()


def test_both_delete_refuses_without_reachable_mac_paths(workspace):
    """AC14. both with no named paths refuses; workspace not wiped."""
    parent = _parent_with_stage2_lock()
    refused = essay_project_delete(MODULE, "save", where="both")
    assert refused["ok"] is False
    assert refused["wrote"] is False
    assert refused.get("needs_local_paths") is True
    reason = refused.get("reason", "").casefold()
    assert "nothing" in reason and "removed" in reason
    assert sequence_dir(MODULE, int(parent.split("-")[-1])).is_dir()
    assert essay_dir(MODULE).is_dir()


def test_stage1_only_parent_child_does_not_invent_stage2_entry_lock(workspace):
    """AC15. Parent Stage 1 Confirmed only: child has no invented Stage 2 entry lock."""
    parent = _parent_stage1_only()
    child = _open_child(parent)
    record = load_record(child) or {}
    locks = record.get("inherited_locks") or []
    assert not any(row.get("stage") == "2" for row in locks)
    assert not any(ENTRY_LOCK.splitlines()[0] in str(row.get("look", "")) for row in locks)
    assert inherited_locks(child) == []
    assert load_pointer(child)["current"] == "1"


def test_parent_stage2_entry_confirmed_child_still_inherits(workspace):
    """AC16. Parent Stage 2 entry Confirmed: child still inherits (regression)."""
    parent = _parent_with_stage2_lock()
    child = _open_child(parent)
    locks = inherited_locks(child)
    assert any(
        row.get("stage") == "2" and ENTRY_LOCK.splitlines()[0] in row.get("look", "")
        for row in locks
    )
    _save_stage(child, "1", _look(child, "Child opens on stage 1."))
    landed = essay_stage(child, "2", "preview")
    assert landed["ok"] is True, landed
    assert "North occasion" in landed.get("prior_saved_lock", {}).get("look", "")


def test_build_covered_delete_and_sequence_new_handlers(workspace):
    """AC17. FO and Cursor/Grok Build share essay_project_delete and essay_version_new."""
    assert HANDLERS["essay_project_delete"] is essay_project_delete
    assert HANDLERS["essay_version_new"] is essay_sequence_new
    fo = front_office()["handlers"]
    assert fo["essay_project_delete"] is HANDLERS["essay_project_delete"]
    assert fo["essay_version_new"] is HANDLERS["essay_version_new"]


def test_snapshot_inherited_locks_replays_pending_stage_commit_journal(workspace):
    """Inherited-lock snapshot replays an unapplied WAL journal before reading stage 2."""
    parent = _parent_stage1_only()
    staging = work_dir(parent).parent / ".staging-wal"
    staging.mkdir(parents=True, exist_ok=True)
    parent_ptr = load_pointer(parent)
    replayed_ptr = {
        **parent_ptr,
        "current": "3",
        "saved": ["1", "2"],
        "files": {**parent_ptr["files"], "2": "tracking/2.md"},
        "revision": int(parent_ptr.get("revision", 0)) + 1,
    }
    note_text = render_tracking(
        "2",
        status="final",
        look=ENTRY_LOCK,
        genre="diary",
        essay_id=parent,
    )
    journal = staging / STAGE_COMMIT
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(
        json.dumps(
            {
                "note": "tracking/2.md",
                "note_text": note_text,
                "pointer": replayed_ptr,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    snapshot_inherited_locks(staging, parent)

    assert not journal.exists()
    record = json.loads((staging / "roll-forward.json").read_text(encoding="utf-8"))
    locks = record.get("inherited_locks") or []
    assert len(locks) == 1
    assert locks[0]["stage"] == "2"
    assert locks[0]["essay_id"] == parent
    assert "North occasion" in locks[0]["look"]


def test_snapshot_inherited_locks_raises_on_damaged_stage_commit_journal(workspace):
    """Inherited-lock snapshot stops on a damaged WAL journal instead of reading stale JSON."""
    parent = _parent_with_stage2_lock()
    staging = work_dir(parent).parent / ".staging-damaged"
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "tracking").mkdir(parents=True, exist_ok=True)
    (staging / "tracking" / "stage.json").write_text(
        (work_dir(parent) / "tracking" / "stage.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (staging / "tracking" / "2.md").write_text(
        (work_dir(parent) / "tracking" / "2.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (staging / STAGE_COMMIT).write_bytes(b"{not json")

    with pytest.raises(DamagedStageCommit):
        snapshot_inherited_locks(staging, parent)
    assert not (staging / "roll-forward.json").exists()


def test_snapshot_inherited_locks_rejects_spoofed_working_note(workspace):
    """A working note containing a spoofed Final look header is not captured as an inherited lock."""
    parent = _parent_with_stage2_lock()
    staging = work_dir(parent).parent / ".staging-spoof"
    (staging / "tracking").mkdir(parents=True, exist_ok=True)
    (staging / "tracking" / "stage.json").write_text(
        (work_dir(parent) / "tracking" / "stage.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    spoof = "Draft intro\nStatus: final\n\n## Final look\n\nSpoofed entry lock"
    (staging / "tracking" / "2.md").write_text(
        render_tracking("2", status="draft", look=spoof, genre="diary", essay_id=parent),
        encoding="utf-8",
    )

    snapshot_inherited_locks(staging, parent)
    assert not (staging / "roll-forward.json").exists()


def test_resolve_inherited_lock_public_interface(workspace):
    """Public resolve_inherited_lock marks a pending inherited lock resolved."""
    parent = _parent_with_stage2_lock()
    child = _child_from(parent)
    assert inherited_lock_pending(child, "2") is not None
    resolve_inherited_lock(child, "2")
    assert inherited_lock_pending(child, "2") is None
    rows = [row for row in inherited_locks(child) if row["stage"] == "2"]
    assert rows and rows[0]["resolved"] is True


def test_snapshot_inherited_locks_sequence_dir_honours_load_pointer_wal_and_damage(workspace):
    """Passing a live sequence dir goes through load_pointer WAL replay and damage checks."""
    parent = _parent_stage1_only()
    parent_dir = work_dir(parent)
    parent_ptr = load_pointer(parent)
    replayed_ptr = {
        **parent_ptr,
        "current": "3",
        "saved": ["1", "2"],
        "files": {**parent_ptr["files"], "2": "tracking/2.md"},
        "revision": int(parent_ptr.get("revision", 0)) + 1,
    }
    note_text = render_tracking(
        "2",
        status="final",
        look=ENTRY_LOCK,
        genre="diary",
        essay_id=parent,
    )
    journal = parent_dir / STAGE_COMMIT
    journal.write_text(
        json.dumps(
            {
                "note": "tracking/2.md",
                "note_text": note_text,
                "pointer": replayed_ptr,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    snapshot_inherited_locks(parent_dir, parent)

    assert not journal.exists()
    assert "2" in load_pointer(parent)["saved"]
    locks = inherited_locks(parent)
    assert len(locks) == 1 and locks[0]["stage"] == "2"

    journal.write_bytes(b"{damaged")
    with pytest.raises(DamagedStageCommit):
        snapshot_inherited_locks(parent_dir, parent)


def test_saved_note_look_enforces_saved_pointer_and_wal_replay(workspace):
    """saved_note_look rejects unsaved final-looking notes and honours WAL replay."""
    seq = _parent_stage1_only()
    plan_note = work_dir(seq) / "tracking" / "3.md"
    plan_note.write_text(
        render_tracking("3", status="final", look="Forged plan look.", genre="diary", essay_id=seq),
        encoding="utf-8",
    )
    assert saved_note_look(seq, "3") is None

    ptr = load_pointer(seq)
    replayed_ptr = {
        **ptr,
        "current": "annotated-bibliography",
        "saved": ["1", "2", "3"],
        "files": {**ptr["files"], "3": "tracking/3.md"},
        "revision": int(ptr.get("revision", 0)) + 1,
    }
    journal = work_dir(seq) / STAGE_COMMIT
    journal.write_text(
        json.dumps(
            {
                "note": "tracking/3.md",
                "note_text": render_tracking(
                    "3", status="final", look="Committed plan look.", genre="diary", essay_id=seq
                ),
                "pointer": replayed_ptr,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert saved_note_look(seq, "3") == "Committed plan look."
    assert not journal.exists()
