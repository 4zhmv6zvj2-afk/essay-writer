"""Helpful friend speech, idle heartbeat, and the curtain."""

from pathlib import Path

from helpers import open_sequence, picked, plant_gathered_source, plant_stage6_pass_record

from essay_writer.diagnostics.build_status import (
    HEARTBEAT_SECONDS,
    attach_launch_status,
    begin_mid_build,
    heartbeat_sentence,
    pump_idle,
    reset_status,
)
from essay_writer.server import INSTRUCTIONS, mount_handler
from essay_writer.shells import front_office_call
from essay_writer.stages.late_chain import (
    FIRST_DRAFT_READY,
    QUIET_STEP,
    STAGE6_OPEN,
    quiet_next,
)
from essay_writer.stages.next_step import card_next, stage7_lead
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import AUTO_START
from essay_writer.stages.stage_run import essay_stage
from essay_writer.student_turns import STAGE7_LINE
from essay_writer.student_voice import say
from essay_writer.tool_reply import hide_curtain
from essay_writer.workspace.projects import essay_project_delete, essay_projects


def test_role_note_is_a_helpful_friend():
    friend = (
        "Sound like a helpful friend guiding one step at a time, not a help desk or a system log."
    )
    assert friend in INSTRUCTIONS
    assert "private banking" not in INSTRUCTIONS
    assert "Relationship Manager" not in INSTRUCTIONS
    assert "satisfaction" not in INSTRUCTIONS
    assert "this client's" not in INSTRUCTIONS
    assert "brief" in INSTRUCTIONS
    assert "mark scheme" in INSTRUCTIONS
    assert "Not sales." in INSTRUCTIONS
    assert "Not a thin script." in INSTRUCTIONS
    sheet = (Path(__file__).resolve().parents[1] / "docs" / "templates" / "bot.md").read_text(
        encoding="utf-8"
    )
    assert friend in sheet
    assert "private banking" not in sheet
    assert "Relationship Manager" not in sheet
    assert "satisfaction" not in sheet
    assert "client" not in sheet.casefold()
    assert "Not sales." in sheet
    assert "generic script" in sheet.casefold()


def test_stage6_and_quiet_lines_are_a_verb_and_a_destination():
    assert STAGE6_OPEN == "Your draft is saved. Start the first read in this chat."
    assert "saved" in STAGE6_OPEN.casefold()
    assert "first read" in STAGE6_OPEN.casefold()
    assert STAGE6_OPEN != "Stage 6 is the first read."
    assert QUIET_STEP == "Wait while the first draft is written."
    assert "Say yes" not in QUIET_STEP
    assert FIRST_DRAFT_READY == "Read the first draft in this chat."
    assert quiet_next("8", blocked=False, place="Documents/x") is None
    assert quiet_next("9", blocked=False, place="Documents/x") is None
    assert "Say yes" not in card_next("8", "Edit and redraft")
    assert card_next("annotated-bibliography", "Annotated bibliography").startswith(
        "Open the Confirm card to save Annotated bibliography"
    )
    assert "Confirm card" in say(card_next("annotated-bibliography", "Annotated bibliography"))
    assert AUTO_START == {"5": "6"}


def test_stage7_lead_names_the_questions_and_the_confirm_card():
    sample_questions = [
        'On "The firm cut emissions in 2024.", should that figure stay as written?',
        'Under "Supply Chain Impact", should any point move earlier?',
    ]
    lead = stage7_lead(sample_questions, "Ask for feedback")
    assert lead.startswith(STAGE7_LINE)
    assert "Please answer these questions in this chat." in lead
    for question in sample_questions:
        assert question in lead
    assert "Then open the Confirm card to save Ask for feedback" in lead
    assert "Not yet" in lead
    assert "waiting" not in lead.casefold()
    assert "Say yes" not in lead


def test_idle_clock_posts_a_heartbeat_without_a_door_reply(monkeypatch):
    reset_status()
    clock = {"t": 0.0}
    monkeypatch.setattr("essay_writer.diagnostics.build_status._now", lambda: clock["t"])
    begin_mid_build("MOD1004AA-2", "gathering", subject="the Inditex question")
    clock["t"] = HEARTBEAT_SECONDS
    posted = pump_idle()
    assert posted == [heartbeat_sentence("gathering", "the Inditex question")]
    assert "still working on the Inditex question" in posted[0]
    assert "cursor" not in posted[0].casefold()
    assert "cli" not in posted[0].casefold()
    assert "/" not in posted[0]
    build = Path(stage_launch.__code__.co_filename).read_text(encoding="utf-8")
    assert "attach_launch_status" in build
    assert "pump_idle" in Path(attach_launch_status.__code__.co_filename).read_text(
        encoding="utf-8"
    )
    reset_status()


def test_front_office_hides_the_launch_and_curtain_echoes(workspace):
    seq = open_sequence()
    raw = essay_stage(seq, "1", "preview", "The task is a short report.")
    assert "command" in raw["mid_office_launch"]
    spoken = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "1",
            "step": "preview",
            "look": "The task is a short report.",
        },
    )
    assert spoken["ok"] is True
    assert "mid_office_launch" not in spoken
    assert "--model" not in spoken["next"]
    assert spoken["card"]["actions"][0]["label"] == "Confirm"
    assert spoken["next"].startswith("Open the Confirm card to save Analyse the task")
    mounted = mount_handler("essay_stage")
    live = mounted(
        essay_id=seq,
        stage="1",
        step="preview",
        look="The task is a short report.",
    )
    assert "mid_office_launch" not in live
    assert live["card"]["kind"] == "confirm"
    assert "status" not in live or all("agent" not in line.casefold() for line in live["status"])
    echoed = hide_curtain("launching cursor cli… see cli-prompt and status-run.txt")
    assert "cli" not in echoed.casefold()
    scratch = hide_curtain("Read output/5-draft-scratch/cli-prompt and agent-cli.log")
    assert scratch == echoed
    assert "draft-scratch" not in scratch
    assert "agent-cli" not in scratch
    assert "status" not in echoed.casefold()
    assert echoed == hide_curtain("The Researcher will run agent --model grok-4.7")


def test_delete_uses_a_confirm_card_and_a_typed_yes_does_not_remove(workspace):
    open_sequence()
    from helpers import ESSAY

    draft = essay_project_delete(ESSAY, "preview")
    assert draft["ok"] is True
    assert draft["wrote"] is False
    assert draft["card"]["kind"] == "confirm"
    assert draft["card"]["actions"] == [
        {"id": "save", "label": "Confirm"},
        {"id": "not_yet", "label": "Not yet"},
    ]
    assert "Confirm card" in draft["next"]
    assert "yes" not in draft["next"].casefold()
    typed = essay_project_delete(
        ESSAY, "save", cardAction="yes", previewFingerprint=draft["digest"]
    )
    assert typed["refused"] == "confirm-card"
    assert typed["deleted"] is not True
    held = essay_project_delete(
        ESSAY, "save", cardAction="not_yet", previewFingerprint=draft["digest"]
    )
    assert held["refused"] == "confirm-card"
    assert held["stored"] is not True
    removed = essay_project_delete(ESSAY, "save", **picked(draft))
    assert removed["deleted"] is True


def test_wrong_stage_refuse_stays_a_gate_in_student_english(workspace):
    seq = open_sequence()
    refused = essay_stage(seq, "7", "preview", "Still on the first step.")
    assert refused["ok"] is False
    assert refused["refused"] == "stage"
    assert refused["stored"] is not True
    assert "current stage is Analyse the task" in refused["reason"]
    assert "Send that stage" not in refused["reason"]
    assert "confirmPhase" not in refused["reason"]
    assert "phase" not in refused["reason"]
    assert "before Ask for feedback" in refused["reason"]


def test_roll_forward_speech_has_no_tool_id(workspace):
    open_sequence()
    from helpers import ESSAY

    row = essay_projects("continue")["rows"][0]
    speech = row["roll_forward_next"]
    assert "essay." not in speech
    assert "essay_" not in speech
    assert "roll_forward_next" not in speech
    assert "confirmPhase" not in speech
    assert ESSAY in speech
    view = essay_projects("roll-forward", ESSAY)
    assert "essay." not in view["next"]
    assert "essay_" not in view["next"]
    assert "confirmPhase" not in view["next"]
    assert "yes" not in view["next"].casefold()


def test_stage7_draft_leads_with_questions(workspace):
    seq = open_sequence()
    for stage in ("1", "2", "3", "annotated-bibliography", "critical-review", "5", "6"):
        look = f"Kept. This sentence belongs to stage {stage}."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            assert "card" not in draft
            assert draft["next"] == STAGE6_OPEN
            continue
        if stage == "6":
            plant_stage6_pass_record(seq)
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, saved
    asked = essay_stage(seq, "7", "preview", "Kept. This sentence belongs to stage 7.")
    assert asked["ok"] is True, asked
    assert asked["questions"]
    assert asked["next"].startswith(STAGE7_LINE)
    assert "Please answer these questions" in asked["next"]
    assert "Confirm card" in asked["next"]
    assert asked["card"]["actions"] == [
        {"id": "save", "label": "Confirm"},
        {"id": "not_yet", "label": "Not yet"},
    ]
    refused = essay_stage(
        seq, "7", "save", look, cardAction="yes", previewFingerprint=asked["digest"]
    )
    assert refused["refused"] == "confirm-card"
    assert refused["stored"] is not True
