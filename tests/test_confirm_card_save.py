"""Confirm card save. Stable ids: AC1, AC2, AC3, AC4.

Stage 2 Confirm does not save stage 3. Press Confirm together with the waiting
card saves that stage in one call. Mid-build status covers Grok Build. After stage 7 questions, skip is refused and all fine opens Confirm.
"""

import hashlib
from pathlib import Path

from docx import Document
from helpers import OTHER, open_sequence, picked, plant_gathered_source, plant_stage6_pass_record

from essay_writer.diagnostics.build_status import (
    HEARTBEAT_SECONDS,
    MID_BUILD_DOOR,
    MID_BUILD_STATUS,
    MID_BUILD_STATUS_ID,
    TIP_SHEET,
    basis_for,
    begin_mid_build,
    due_lines,
    launch_status,
    reply_status,
    reset_status,
    tip_sheet,
)
from essay_writer.install.setup import SHELL_GROK_BUILD
from essay_writer.server import HANDLERS, INSTRUCTIONS
from essay_writer.shells import front_office, front_office_call
from essay_writer.stages.stage7 import questions_for
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_tool_description
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.workspace.paths import work_dir

REPO = Path(__file__).resolve().parents[1]
LOOK = "Kept."
DRAFT_SENTENCE = "The firm cut emissions in 2024."
MID_BUILD_STATUS_SHA = "b37284590d2242071598a47b8a34fc5478a72943c18e6b6860a00d93cc77eead"
TIP_SHEET_SHA = "41bf6696fce85f859c33149e87fa23ae15d1c7dff9b383358d429e627ed66a12"


def _through(seq: str, stop: str) -> None:
    for stage in STAGE_ORDER:
        if stage == stop:
            return
        draft = essay_stage(
            seq, stage, "preview", f"{LOOK} This sentence belongs to stage {stage}."
        )
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            assert draft["stored"] is True, draft
            continue
        if stage == "6":
            plant_stage6_pass_record(seq)
        saved = essay_stage(seq, stage, "save", LOOK, **picked(draft))
        assert saved["stored"] is True, saved


def _write_docx(seq: str, text: str) -> None:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(text)
    document.save(str(path))


def _ask_stage7(seq: str) -> dict:
    _through(seq, "7")
    _write_docx(seq, DRAFT_SENTENCE)
    asked = essay_stage(seq, "7", "preview", LOOK)
    assert asked["ok"] is True, asked
    assert asked["questions"]
    assert "If the draft is fine as it is, say all fine or skip." in asked["next"]
    assert "all fine saves" not in asked["next"].casefold()
    assert "Please answer these questions" in asked["next"]
    return asked


def _stage_note(seq: str, stage: str) -> str:
    return (work_dir(seq) / "tracking" / f"{stage}.md").read_text(encoding="utf-8")


def _press_card(seq: str, stage: str, draft: dict, *, door: bool = False) -> dict:
    """One call: Press Confirm for this stage plus the waiting card."""
    fields = {
        "essay_id": seq,
        "stage": stage,
        "step": "save",
        "look": f"Press Confirm for Stage {stage}",
        "cardAction": draft["cardAction"],
        "previewFingerprint": draft["previewFingerprint"],
    }
    if door:
        return essay_stage(
            seq,
            stage,
            "save",
            fields["look"],
            cardAction=fields["cardAction"],
            previewFingerprint=fields["previewFingerprint"],
        )
    return front_office_call("essay_stage", fields)


def test_stage2_confirm_does_not_save_stage3(workspace):
    """AC1: Stage 2 Confirm leaves current at 3. Stage 3 waits for its own Confirm."""
    seq = open_sequence()
    saved: list[str] = []
    hops = (("1", "2"), ("2", "3"), ("3", "annotated-bibliography"))
    for stage, following in hops:
        draft = essay_stage(
            seq, stage, "preview", f"{LOOK} This sentence belongs to stage {stage}."
        )
        assert draft["ok"] is True, draft
        assert draft["stored"] is False
        assert stage not in load_pointer(seq)["saved"]

        saved_now = _press_card(seq, stage, draft)
        assert saved_now["ok"] is True, saved_now
        assert saved_now["stored"] is True
        assert isinstance(saved_now.get("next"), str) and saved_now["next"].strip()
        saved.append(stage)
        pointer = load_pointer(seq)
        assert pointer["saved"] == saved
        assert pointer["current"] == following
        assert following not in pointer["saved"]
        assert pointer["room_grant"] is None
        assert pointer["room_lock"] is True
        later = work_dir(seq) / "tracking" / f"{following}.md"
        if later.is_file():
            later_text = later.read_text(encoding="utf-8")
            assert "Status: draft" in later_text
            assert "Status: final" not in later_text
        assert "Status: final" in _stage_note(seq, stage)

        nxt = essay_stage(
            seq, following, "preview", f"{LOOK} This sentence belongs to stage {following}."
        )
        assert nxt["ok"] is True, nxt
        assert nxt["stored"] is False
        jumped = essay_stage(seq, following, "save", **picked(nxt))
        assert jumped["ok"] is False, jumped
        assert jumped["stored"] is not True
        assert isinstance(jumped.get("next"), str) and "Confirm card" in jumped["next"]
        assert load_pointer(seq)["saved"] == saved
        assert load_pointer(seq)["current"] == following
        assert "Status: final" not in _stage_note(seq, following)

    assert load_pointer(seq)["saved"] == ["1", "2", "3"]
    assert load_pointer(seq)["current"] == "annotated-bibliography"
    assert "annotated-bibliography" not in load_pointer(seq)["saved"]
    reused = essay_stage(seq, "3", "save", look="Press Confirm for Stage 2")
    assert reused["stored"] is not True
    assert load_pointer(seq)["saved"] == ["1", "2", "3"]


def test_press_with_card_saves_in_one_call(workspace, monkeypatch):
    """AC2: Press Confirm plus the waiting card saves. A second poke is not the save."""
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    chain = open_sequence()
    _through(chain, "critical-review")
    assert load_pointer(chain)["current"] == "critical-review"
    assert "critical-review" not in load_pointer(chain)["saved"]
    notes = essay_stage(chain, "critical-review", "preview", LOOK)
    assert notes["ok"] is True, notes
    assert notes["stored"] is False
    finished = _press_card(chain, "critical-review", notes)
    assert finished["ok"] is True, finished
    assert finished["stored"] is True
    assert finished["current"] == "5"
    assert isinstance(finished.get("next"), str) and finished["next"].strip()
    assert load_pointer(chain)["saved"][-1] == "critical-review"
    assert "5" not in load_pointer(chain)["saved"]
    assert load_pointer(chain)["room_grant"] is None
    assert load_pointer(chain)["room_lock"] is True
    bare = essay_stage(chain, "5", "save", LOOK)
    assert bare["stored"] is not True
    assert isinstance(bare.get("next"), str) and bare["next"].strip()
    assert load_pointer(chain)["current"] == "5"

    seq = open_sequence(OTHER)
    draft = essay_stage(seq, "1", "preview", LOOK)
    assert draft["stored"] is False
    press = {
        "essay_id": seq,
        "stage": "1",
        "step": "save",
        "look": "Press Confirm for Stage 1",
    }
    held = front_office_call("essay_stage", press)
    assert held["ok"] is False
    assert held["stored"] is not True
    assert isinstance(held.get("next"), str) and held["next"].strip()
    assert load_pointer(seq)["room_grant"] == "1"
    assert load_pointer(seq)["room_lock"] is False
    assert load_pointer(seq)["saved"] == []
    again = front_office_call("essay_stage", press)
    assert again["stored"] is not True
    assert isinstance(again.get("next"), str) and again["next"].strip()
    assert load_pointer(seq)["saved"] == []
    assert load_pointer(seq)["current"] == "1"

    saved = _press_card(seq, "1", draft)
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["current"] == "2"
    assert isinstance(saved.get("next"), str) and saved["next"].strip()
    assert load_pointer(seq)["saved"] == ["1"]
    assert load_pointer(seq)["room_grant"] is None
    assert load_pointer(seq)["room_lock"] is True
    repeat = front_office_call(
        "essay_stage",
        {
            **press,
            "cardAction": draft["cardAction"],
            "previewFingerprint": draft["previewFingerprint"],
        },
    )
    assert repeat["stored"] is not True
    assert isinstance(repeat.get("next"), str) and repeat["next"].strip()
    assert load_pointer(seq)["saved"] == ["1"]
    assert load_pointer(seq)["current"] == "2"

    draft2 = essay_stage(seq, "2", "preview", f"{LOOK} This sentence belongs to stage 2.")
    mute = essay_stage(
        seq,
        "2",
        "save",
        "huh",
        cardAction="not_yet",
        previewFingerprint=draft2["digest"],
    )
    assert mute["ok"] is False
    assert mute["stored"] is not True
    assert isinstance(mute.get("next"), str) and mute["next"].strip()
    assert load_pointer(seq)["saved"] == ["1"]
    assert load_pointer(seq)["current"] == "2"

    door = _press_card(seq, "2", draft2, door=True)
    assert door["ok"] is True, door
    assert door["stored"] is True
    assert door["current"] == "3"
    assert isinstance(door.get("next"), str) and door["next"].strip()
    assert load_pointer(seq)["saved"] == ["1", "2"]
    assert "3" not in load_pointer(seq)["saved"]
    assert load_pointer(seq)["room_grant"] is None
    assert load_pointer(seq)["room_lock"] is True

    assert front_office()["handlers"]["essay_stage"] is HANDLERS["essay_stage"]
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    assert stage_launch("critical-review")["status"] == launch_status("critical-review")


def test_ac3_mid_build_status_is_wired_for_both_shells(workspace, monkeypatch):
    """AC3: start, signaled tips, one stale line, then done or Confirm. No invented phase."""

    def _unavailable(command):
        return {"started": False, "reason": "", "command": list(command)}

    monkeypatch.setattr("essay_writer.stages.stage_launch.spawn_grok", _unavailable)
    reset_status()
    assert MID_BUILD_STATUS_ID == "mid-build-status"
    assert HEARTBEAT_SECONDS == 90
    digest = hashlib.sha256(MID_BUILD_STATUS.encode("utf-8")).hexdigest()
    assert digest == MID_BUILD_STATUS_SHA
    sheet_bytes = TIP_SHEET.read_text(encoding="utf-8")
    assert hashlib.sha256(sheet_bytes.encode("utf-8")).hexdigest() == TIP_SHEET_SHA
    assert "do not invent a phase" in MID_BUILD_STATUS.casefold()
    assert "not only research" in MID_BUILD_STATUS
    assert "stage 1 to 10" in MID_BUILD_STATUS
    assert "Never invent a band." in MID_BUILD_STATUS
    assert "no file-work path is running" in MID_BUILD_STATUS
    assert "90 seconds" in MID_BUILD_STATUS
    assert "90-second" in MID_BUILD_STATUS
    assert "fixed clock" in MID_BUILD_STATUS
    assert MID_BUILD_STATUS in INSTRUCTIONS
    assert MID_BUILD_DOOR not in stage_tool_description()
    assert "Cursor" not in MID_BUILD_DOOR
    assert "Grok Build" not in MID_BUILD_DOOR
    assert "Cursor" not in stage_tool_description()
    assert "Grok Build" not in stage_tool_description()
    bot = (REPO / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")
    workflow = (REPO / "docs" / "workflow.md").read_text(encoding="utf-8")
    for doc in (bot, workflow):
        assert "file-work path" in doc
        assert "do not invent a phase" in doc.casefold()
        assert "not only research" in doc
        assert "stage 1 to 10" in doc
        assert "Never invent a band." in doc
        assert "no file-work path is running" in doc
        assert "90 seconds" in doc
        assert "fixed clock" in doc
        assert "docs/templates/mid-status.md" in doc
    loaded = tip_sheet()
    for section, keys in (
        ("any", ("start", "still", "ready")),
        ("sources", ("gathering", "open_full", "list_notes")),
        ("deep_read", ("carefully", "helps_mark", "notes_ready")),
        ("draft", ("structure", "nearly", "confirm")),
        ("quality", ("check", "rewrite", "fixing", "clear")),
        ("ask_edit", ("questions", "apply", "currency", "heavier", "confirm")),
        ("word_final", ("together", "comments", "no_submit", "keep")),
    ):
        for key in keys:
            assert loaded[section][key]
            assert key in sheet_bytes or f"{key}:" in sheet_bytes

    for stage in ("annotated-bibliography", "critical-review", "5"):
        assert launch_status(stage)
        assert stage_launch(stage)["status"] == launch_status(stage)
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    build_launch = stage_launch("critical-review")
    assert build_launch["command"][0] == "grok"
    assert build_launch["status"] == launch_status("critical-review")
    for stage in ("1", "2", "3", "6", "7"):
        assert launch_status(stage) == []
        assert "status" not in stage_launch(stage)

    clock = {"t": 0.0}
    monkeypatch.setattr("essay_writer.diagnostics.build_status._now", lambda: clock["t"])
    seq = open_sequence()
    chat = front_office_call(
        "essay_stage",
        {"essay_id": seq, "stage": "1", "step": "preview", "look": LOOK},
    )
    assert chat["ok"] is True, chat
    assert "status" not in chat
    quiet = reply_status(
        "essay_stage",
        {"essay_id": seq, "stage": "8", "step": "preview"},
        {"ok": True, "essay_id": seq},
    )
    assert quiet == []

    _through(seq, "critical-review")
    started = front_office_call(
        "essay_stage",
        {"essay_id": seq, "stage": "critical-review", "step": "preview", "look": LOOK},
    )
    assert started["ok"] is True, started
    assert started["stored"] is False
    assert "status" not in started
    clock["t"] = HEARTBEAT_SECONDS
    quiet_card = front_office_call("essay_files", {"essay_id": seq})
    assert quiet_card["ok"] is True, quiet_card
    assert "status" not in quiet_card

    tipped = reply_status(
        "essay_stage",
        {"essay_id": seq, "stage": "critical-review", "step": "preview", "look": LOOK},
        {"ok": True, "essay_id": seq, "mid_phases": ["open_full"]},
    )
    assert any("opens in full" in line for line in tipped)
    assert any("against" in line for line in tipped)
    invented = reply_status(
        "essay_stage",
        {"essay_id": seq, "stage": "critical-review", "step": "save"},
        {"ok": True, "essay_id": seq, "stored": True},
    )
    assert not any("written a note on each source" in line for line in invented)
    assert any(line.endswith("is saved.") for line in invented)
    assert not any("Open the Confirm card" in line for line in invented)

    reset_status()
    clock["t"] = 0.0
    begin_mid_build(seq, "drafting", subject="the assignment ask")
    clock["t"] = HEARTBEAT_SECONDS
    assert due_lines(seq) == ["I am still working on the assignment ask."]
    clock["t"] = HEARTBEAT_SECONDS * 2
    assert due_lines(seq) == []
    reset_status()
    clock["t"] = 0.0
    begin_mid_build("other-seq", "editing", subject="the edit")
    clock["t"] = HEARTBEAT_SECONDS
    assert due_lines("other-seq") == ["I am still working on the edit."]

    reset_status()
    from essay_writer.diagnostics.build_status import signal_phase

    cursor_tip = signal_phase(seq, "list_notes")
    assert "source list and notes" in " ".join(cursor_tip)
    assert "Distinction" not in basis_for(seq)
    reset_status()


def test_ac4_stage7_skip_refuses_and_all_fine_opens_confirm(workspace):
    """AC4: skip and all fine both open Confirm without auto-saving and stay Status draft."""
    seq = open_sequence()
    asked = _ask_stage7(seq)
    assert load_pointer(seq)["current"] == "7"
    assert "7" not in load_pointer(seq)["saved"]
    assert asked["questions"] == questions_for(seq)

    skipped = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "7",
            "step": "save",
            "look": "skip",
            "cardAction": asked["cardAction"],
            "previewFingerprint": asked["previewFingerprint"],
        },
    )
    assert skipped["ok"] is True, skipped
    assert skipped["stored"] is False
    assert skipped["delta"] == []
    assert skipped["cardAction"] == "save"
    assert skipped["previewFingerprint"] == skipped["digest"]
    assert skipped["next"].startswith("Open the Confirm card to save Ask for feedback")
    assert "Please answer these questions" not in skipped["next"]
    assert "Status: draft" in _stage_note(seq, "7")
    assert "Status: final" not in _stage_note(seq, "7")
    assert load_pointer(seq)["current"] == "7"
    assert "7" not in load_pointer(seq)["saved"]

    probe = essay_stage(seq, "7", "preview", "Skip.")
    assert probe["ok"] is True, probe
    assert probe["stored"] is False
    assert probe["next"].startswith("Open the Confirm card to save Ask for feedback")
    assert load_pointer(seq)["current"] == "7"

    opened = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "7",
            "step": "save",
            "look": "all fine / no changes",
        },
    )
    assert opened["ok"] is True, opened
    assert opened["stored"] is False
    assert opened["cardAction"] == "save"
    assert opened["previewFingerprint"] == opened["digest"]
    assert len(opened["previewFingerprint"]) == 64
    assert opened["next"].startswith("Open the Confirm card to save Ask for feedback")
    assert "Please answer these questions" not in opened["next"]
    assert isinstance(opened.get("next"), str) and opened["next"].strip()
    assert "Status: draft" in _stage_note(seq, "7")
    assert "Status: final" not in _stage_note(seq, "7")
    assert load_pointer(seq)["current"] == "7"
    assert "7" not in load_pointer(seq)["saved"]

    saved = essay_stage(seq, "7", "save", **picked(opened))
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["current"] == "8"
    assert "7" in load_pointer(seq)["saved"]
    assert "8" not in load_pointer(seq)["saved"]
    assert "Status: final" in _stage_note(seq, "7")
