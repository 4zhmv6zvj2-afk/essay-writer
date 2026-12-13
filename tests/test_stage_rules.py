"""Stage guidance is applied as rules, and confirm saves the tracking note."""

import ast
import asyncio
import json
from pathlib import Path

from helpers import (
    ESSAY,
    OTHER,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_renderable_pack,
    plant_stage6_pass_record,
)

from essay_writer.brief.basics_opening import cached_approved_look
from essay_writer.prompt_content import CHECKLIST_WALK
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.server import INSTRUCTIONS, build_review_server, build_server
from essay_writer.shells import front_office_call
from essay_writer.stages import stage_state
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import (
    STAGE_ORDER,
    brief_genre,
    stage_settings,
    stage_title,
)
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import commit_pointer, load_pointer
from essay_writer.stages.writing_basics import CHECKLISTS, basics_lines
from essay_writer.tools import DOORS

REVISIT_DOOR = prompt_text("chat/chat.md", "revisit_door")
DOOR_WALK = prompt_text("chat/chat.md", "door_walk")

REPO_DOCS = Path(__file__).resolve().parents[1]


def _rules(command: list[str]) -> str:
    return command[command.index("--rules") + 1]


def _door(tool: str) -> str:
    return next(door["description"] for door in DOORS if door["tool"] == tool)


def test_every_stage_loads_its_guidance_as_rules():
    for stage, lines in CHECKLISTS.items():
        item = stage_settings(stage)
        bullets = "\n".join(f"- {line}" for line in lines)
        assert item["prompt_overlay"].startswith(CHECKLIST_WALK)
        assert bullets in item["prompt_overlay"]
        assert item["rules"].startswith(f"Rules for {stage_title(stage)}. ")
        assert "Apply every line." in item["rules"]
        assert item["prompt_overlay"] in item["rules"]
        assert CHECKLIST_WALK in item["rules"]
        assert item["tracking_file"] == f"tracking/{stage}.md"
        assert item["pointer_file"] == "tracking/stage.json"
        assert item["source"] == "essay_writer.stages.stage_llm.stage_settings"
        assert "invent-forbid" not in (item["prompt_overlay"]).casefold()
        assert "invent-forbid" not in (item["rules"]).casefold()
    review = stage_settings("eqr")
    assert review["prompt_overlay"] in review["rules"]
    assert "Apply every line." in review["rules"]
    assert review["tracking_file"] is None
    assert review["next_stage"] is None
    assert stage_settings("10")["next_stage"] is None
    assert stage_settings("1")["next_stage"] == "2"
    assert stage_settings("annotated-bibliography")["next_stage"] == "critical-review"
    assert stage_settings("9")["next_stage"] == "10"


def test_cursor_briefing_and_tools_load_the_same_rules():
    assert ("Rules for Establish the focus. Apply every line.") in INSTRUCTIONS
    assert "Rules for Ask for feedback. Apply every line." in INSTRUCTIONS
    assert CHECKLISTS["2"][0] in INSTRUCTIONS
    assert "central theme" in INSTRUCTIONS
    assert "A report has no thesis." in INSTRUCTIONS
    assert CHECKLIST_WALK in INSTRUCTIONS
    assert "Stage 1 limiting conditions" in INSTRUCTIONS
    originals = _door("essay_files")
    assert "quoted evidence" in originals
    assert DOOR_WALK not in originals
    assert "Basics checklist" not in originals
    assert "stage checklist" not in originals
    assert stage_settings("1")["tracking_file"] == "tracking/1.md"
    assert "Analyse the task" in stage_settings("1")["rules"]
    assert "A report has no thesis." in stage_settings("2")["rules"]
    summary = _door("essay_research_summary")
    assert "Basics checklist" not in summary
    assert "stage checklist" not in summary
    assert "tracking/annotated-bibliography.md" not in summary
    assert (
        stage_settings("annotated-bibliography")["tracking_file"]
        == "tracking/annotated-bibliography.md"
    )
    assert "Critical review" in stage_settings("critical-review")["rules"]
    stage = _door("essay_stage")
    assert DOOR_WALK not in stage
    assert "The tool does not submit." in stage
    assert "tracking/<stage>.md" in stage
    assert "central theme" in stage_settings("3")["rules"]
    assert stage_settings("3")["tracking_file"] == "tracking/3.md"
    assert "Ask for feedback" in stage_settings("7")["rules"]
    assert stage_settings("7")["tracking_file"] == "tracking/7.md"
    assert "Finish the Word file" in stage_settings("10")["rules"]
    assert "Apply stage 1" not in _door("essay_health")
    reviewer = build_review_server()
    tools = reviewer._tool_manager.list_tools()
    assert stage_settings("eqr")["rules"] in tools[0].description
    assert "Follow every line." in tools[0].description


def test_build_launch_puts_the_same_rules_and_path_on_the_command():
    for stage in ("2", "7", "critical-review", "10", "eqr"):
        item = stage_settings(stage)
        rules = _rules(stage_launch(stage)["command"])
        assert item["rules"] in rules
        assert item["prompt_overlay"] in rules
        assert "Apply the stage guidance as rules:" in rules
        if item["tracking_file"]:
            assert item["tracking_file"] in rules
            assert "tracking/stage.json" in rules
        else:
            assert "Tracking file: none" in rules
    assert "tracking/7.md" in _rules(stage_launch("7")["command"])
    assert "Next stage: 8" in _rules(stage_launch("7")["command"])
    assert "Next stage: none" in _rules(stage_launch("10")["command"])


def test_build_launch_carries_the_checklist_walk_and_the_plan_revisit():
    """Grok Build stage_launch and Grok Bot stage_settings share one rules text."""
    for stage in STAGE_ORDER:
        launch = stage_launch(stage)
        rules = _rules(launch["command"])
        item = stage_settings(stage)
        assert launch["source"] == "essay_writer.stages.stage_llm.stage_settings"
        assert launch["settings"]["rules"] == item["rules"]
        assert item["rules"] in rules
        assert CHECKLIST_WALK in rules
        assert "Walk this stage checklist internally before the save." in rules
    for stage in ("2", "3", "annotated-bibliography", "critical-review", "5"):
        rules = _rules(stage_launch(stage)["command"])
        assert "revisit the stage 3 plan" in rules or "reopen" in rules
        assert "Do not silently rewrite the plan into the draft." in rules
        assert "purpose and scope" in rules
        assert "central theme" in rules
        assert "A report has no thesis." in rules or "no thesis" in rules.casefold()
    stage_two = _rules(stage_launch("2")["command"])
    assert "An essay's kept decision is the thesis." in stage_two
    assert "A report's kept decision is purpose and scope." in stage_two
    assert CHECKLIST_WALK not in _rules(stage_launch("eqr")["command"])


def test_draft_writes_the_tracking_note_and_confirm_advances(workspace):
    seq = open_sequence()
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking"
    draft = front_office_call(
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "1",
            "step": "preview",
            "look": "The task is a report on one named chain.",
        },
    )
    assert draft["ok"] is True
    assert draft["stored"] is False
    assert draft["advanced"] is False
    assert draft["current"] == "1"
    assert draft["rules"] == stage_settings("1")["rules"]
    assert draft["source"] == "essay_writer.stages.stage_llm.stage_settings"
    assert draft["stage_title"] == "Analyse the task"
    assert draft["confirm_line"] == (
        "Confirm to save your sentence for this stage and go to **Establish purpose and scope**."
    )
    assert "Show this stage note" not in draft["next"]
    note = folder / "1.md"
    text = note.read_text(encoding="utf-8")
    assert f"Sequence id: {seq}" in text
    assert "Status: draft" in text
    assert "## Working look" in text
    assert "The task is a report on one named chain." in text
    for line in CHECKLISTS["1"]:
        assert line in text
    assert "invent-forbid" not in (text).casefold()
    pointer = json.loads((folder / "stage.json").read_text(encoding="utf-8"))
    assert pointer["current"] == "1"
    assert pointer["saved"] == []

    saved = essay_stage(
        seq, "1", "save", "The task is a report on one named chain.", **picked(draft)
    )
    assert saved["ok"] is True
    assert saved["stored"] is True
    assert saved["advanced"] is True
    assert saved["current"] == "2"
    assert saved["next_stage"] == "2"
    assert saved["submitted"] is False
    assert "markdown" not in saved["next"].casefold()
    final = note.read_text(encoding="utf-8")
    assert f"Sequence id: {seq}" in final
    assert "Status: final" in final
    assert "## Final look" in final
    assert "The task is a report on one named chain." in final
    for line in CHECKLISTS["1"]:
        assert line in final
    pointer = json.loads((folder / "stage.json").read_text(encoding="utf-8"))
    assert pointer["current"] == "2"
    assert pointer["saved"] == ["1"]
    assert pointer["files"]["1"].endswith("tracking/1.md")
    assert pointer["closed"] is False


def test_confirm_keeps_the_card_look_and_refuses_a_skipped_stage(workspace):
    seq = open_sequence()
    opened = essay_stage(seq, "1", "preview", "Thesis is still open.")
    changed = essay_stage(
        seq,
        "1",
        "save",
        "A different thesis.",
        cardAction="save",
        previewFingerprint=opened["digest"],
    )
    assert changed["ok"] is True, changed
    assert changed["stored"] is True
    final = (workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking" / "1.md").read_text(
        encoding="utf-8"
    )
    assert "Thesis is still open." in final
    assert "A different thesis." not in final
    skipped = essay_stage(seq, "3", "preview")
    assert skipped["ok"] is False
    assert skipped["refused"] == "stage"
    assert "current stage is Establish purpose and scope" in skipped["reason"]
    assert "Send that stage" not in skipped["reason"]
    assert "Finish that step in this chat" in skipped["reason"]
    bare = essay_stage(ESSAY, "1", "preview")
    assert bare["ok"] is False
    assert bare["wrote"] is False
    assert not (workspace / "Essay-writer" / ESSAY / "tracking").exists()


def test_a_house_label_in_the_look_is_refused_before_the_file(workspace):
    seq = open_sequence()
    plain = essay_stage(
        seq,
        "1",
        "preview",
        "Take a tip on smoke by the door of the house pack shelf seat.",
    )
    assert plain["ok"] is True
    assert plain.get("refused") != "house-jargon"
    assert plain["wrote"] is True
    labelled = essay_stage(seq, "1", "preview", "Confirm the pack before EQR.")
    assert labelled["ok"] is True
    assert labelled.get("refused") != "house-jargon"
    assert labelled["wrote"] is True
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking"
    assert (folder / "1.md").is_file()


def test_each_stage_confirm_saves_the_final_look_then_the_next_stage(workspace):
    seq = open_sequence()
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking"
    genre = brief_genre(seq)
    assert genre == "report"
    for stage in STAGE_ORDER:
        item = stage_settings(stage, genre)
        following = item["next_stage"]
        draft = essay_stage(seq, stage, "preview", f"The student's sentence for stage {stage}.")
        assert draft["ok"] is True, draft
        assert draft["rules"] == item["rules"]
        assert draft["stage_title"] == stage_title(stage, genre)
        note = (folder / f"{stage}.md").read_text(encoding="utf-8")
        for line in basics_lines(stage, genre):
            assert line in note
        assert CHECKLIST_WALK in note
        assert "invent-forbid" not in (note).casefold()
        if stage == "2":
            assert draft["stage_title"] == "Establish purpose and scope"
            assert "locked thesis" not in item["prompt_overlay"]
            assert "kept thesis" not in item["prompt_overlay"]
            assert "purpose and scope" in item["prompt_overlay"]
            assert "A report has no thesis." in item["prompt_overlay"]
            assert item["rules"].startswith(
                "Rules for Establish purpose and scope. Apply every line."
            )
        if stage == "3":
            assert draft["stage_title"] == "Write a report plan"
            assert "central theme" in item["prompt_overlay"]
            assert "holds the thesis" not in item["prompt_overlay"]
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            saved = draft
        else:
            if stage == "6":
                plant_stage6_pass_record(seq)
            if stage == "10":
                plant_renderable_pack(seq)
            saved = essay_stage(seq, stage, "save", **picked(draft))
        assert saved["stored"] is True
        assert saved["submitted"] is False
        final = (folder / f"{stage}.md").read_text(encoding="utf-8")
        assert "## Final look" in final
        assert item["prompt_overlay"] in final
        if following:
            assert saved["advanced"] is True
            assert saved["current"] == following
        else:
            assert saved["advanced"] is False
            assert saved["closed"] is True
            assert saved["current"] == "10"
            assert "does not submit" in saved["next"]
    pointer = json.loads((folder / "stage.json").read_text(encoding="utf-8"))
    assert pointer["saved"] == list(STAGE_ORDER)
    assert pointer["closed"] is True
    again = essay_stage(seq, "10", "save")
    assert again["ok"] is False
    assert again["refused"] == "stage"


def test_shared_overlay_walks_the_checklist_and_names_both_genres():
    shared_two = stage_settings("2")["prompt_overlay"]
    shared_three = stage_settings("3")["prompt_overlay"]
    assert shared_two.startswith(CHECKLIST_WALK)
    assert "Do not paste the rest of the stage checklist into the chat." in shared_two
    assert "Stage 1 limiting conditions" in shared_two
    assert "An essay's kept decision is the thesis." in shared_two
    assert "A report's kept decision is purpose and scope." in shared_two
    assert "central theme" in shared_three
    report_two = stage_settings("2", "report")["prompt_overlay"]
    report_three = stage_settings("3", "report")["prompt_overlay"]
    assert "locked thesis" not in report_two
    assert "kept thesis" not in report_two
    assert "purpose and scope" in report_two
    assert "A report has no thesis." in report_two
    assert "central theme" in report_three
    assert "holds the thesis" not in report_three
    essay_two = stage_settings("2", "essay")["prompt_overlay"]
    essay_three = stage_settings("3", "essay")["prompt_overlay"]
    assert "kept thesis" in essay_two
    assert stage_title("2", "essay") == "Establish a thesis"
    assert "central theme" not in essay_three
    assert stage_title("3", "essay") == "Write an essay plan"
    assert "invent-forbid" not in (report_two).casefold()
    assert "invent-forbid" not in (essay_two).casefold()


def test_essay_sequence_keeps_the_thesis_label(workspace):
    seq = open_sequence(OTHER)
    assert brief_genre(seq) == "essay"
    draft = essay_stage(seq, "1", "preview", "The task is an essay.")
    assert draft["confirm_line"] == (
        "Confirm to save your sentence for this stage and go to **Establish a thesis**."
    )
    saved = essay_stage(seq, "1", "save", "The task is an essay.", **picked(draft))
    assert saved.get("card") is None
    assert saved["next"] == "Start Establish a thesis in this chat."
    stage_two = essay_stage(
        seq,
        "2",
        "preview",
        "The thesis is that chokepoints constrain the corridor.",
    )
    assert stage_two["stage_title"] == "Establish a thesis"
    assert "kept thesis" in stage_two["rules"]
    assert "Establish purpose and scope" not in stage_two["stage_title"]
    essay_stage(
        seq,
        "2",
        "save",
        "The thesis is that chokepoints constrain the corridor.",
        **picked(stage_two),
    )
    stage_three = essay_stage(seq, "3", "preview", "Three points support the thesis.")
    assert stage_three["stage_title"] == "Write an essay plan"
    assert "thesis" in stage_three["rules"]
    assert "central theme" not in stage_three["rules"]


def _save_through(seq: str, stop: str) -> None:
    for stage in STAGE_ORDER:
        look = f"Saved from the brief. This sentence belongs to stage {stage}."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            assert draft["stored"] is True, draft
            if stage == stop:
                return
            continue
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, saved
        if stage == stop:
            return


def test_post_research_revisit_is_on_the_overlay_and_the_door():
    for stage in ("annotated-bibliography", "critical-review", "5"):
        shared = stage_settings(stage)["prompt_overlay"]
        assert "revisit the stage 3 plan" in shared
        assert "Do not silently rewrite the plan into the draft." in shared
        assert "purpose and scope" in shared
        assert "central theme" in shared
        assert "invent-forbid" not in (shared).casefold()
        report = stage_settings(stage, "report")["prompt_overlay"]
        assert "Revisit purpose and scope only if the research breaks them." in report
        assert "central theme" in report
        assert "A report has no thesis." in report
        assert "locked thesis" not in report
        assert "kept thesis" not in report
        essay = stage_settings(stage, "essay")["prompt_overlay"]
        assert "Revisit the thesis only if the research breaks it." in essay
        assert "central theme" not in essay
        assert "invent-forbid" not in (essay).casefold()
    for tool in (
        "essay_research_summary",
        "essay_research_full",
        "essay_draft_validate",
        "essay_stage",
    ):
        assert REVISIT_DOOR not in _door(tool)
        assert "Do not silently rewrite the plan into the draft." not in _door(tool)
    assert (
        "After the annotated bibliography and the critical review are saved, "
        "revisit the stage 3 plan before the first draft."
    ) in INSTRUCTIONS
    router = (REPO_DOCS / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    essay_help = (REPO_DOCS / "docs" / "essay-writing-helpers.md").read_text(encoding="utf-8")
    report_help = (REPO_DOCS / "docs" / "report-writing-helpers.md").read_text(encoding="utf-8")
    assert "revisit the stage 3 plan" in router
    assert "central theme" in router
    assert "Do not silently rewrite the plan into the draft." in router
    assert "invent-forbid" not in (router).casefold()
    assert "Revisit the thesis only if the research breaks it." in essay_help
    assert "Do not silently rewrite the plan into the draft." in essay_help
    assert "Revisit purpose and scope only if the research breaks them." in report_help
    assert "central theme" in report_help
    assert "A report has no thesis." in report_help


def test_plan_revisit_updates_tracking_and_blocks_a_silent_draft(workspace):
    seq = open_sequence()
    _save_through(seq, "critical-review")
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking"
    empty = essay_stage(seq, "3", "preview", "   ")
    assert empty["ok"] is False
    assert empty["refused"] == "guidance-only"
    delta = "The analysis now follows Smith 2020. The central theme still holds."
    opened = essay_stage(seq, "3", "preview", delta)
    assert opened["revisit"] is True
    assert "Write your first draft" in opened["confirm_line"]
    silent = essay_stage(seq, "5", "preview", "A draft that skips the plan save.")
    assert silent["ok"] is False
    assert silent["refused"] == "stage"
    saved = essay_stage(seq, "3", "save", delta, **picked(opened))
    assert saved["stored"] is True
    assert saved["advanced"] is False
    assert saved["closed"] is False
    assert saved["revisit"] is True
    assert saved["current"] == "5"
    assert saved["next_stage"] == "5"
    assert cached_approved_look(seq) == delta
    note = (folder / "3.md").read_text(encoding="utf-8")
    assert delta in note
    assert "Status: final" in note
    draft = essay_stage(seq, "5", "preview", "The first draft can start.")
    assert draft["ok"] is True
    assert draft["stored"] is True
    assert draft["current"] == "6"
    assert draft["revisit"] is False
    assert "card" not in draft
    late = essay_stage(seq, "3", "preview", "Too late to reopen the plan.")
    assert late["ok"] is False
    assert "already saved" in late["reason"]


def test_a_broken_lock_confirms_stage_2_before_the_plan(workspace):
    seq = open_sequence()
    _save_through(seq, "critical-review")
    lock = "Purpose and scope now name one chain because Smith 2020 shows it."
    opened = essay_stage(seq, "2", "preview", lock)
    assert opened["revisit"] is True
    assert opened["stage_title"] == "Establish purpose and scope"
    assert "Write a report plan" in opened["confirm_line"]
    early_plan = essay_stage(seq, "3", "preview", "The plan waits on the lock.")
    assert early_plan["ok"] is False
    assert "purpose and scope" in early_plan["reason"]
    early_draft = essay_stage(seq, "5", "preview", "Silent draft.")
    assert early_draft["ok"] is False
    saved_lock = essay_stage(seq, "2", "save", lock, **picked(opened))
    assert saved_lock["current"] == "5"
    assert saved_lock["advanced"] is False
    assert saved_lock["closed"] is False
    assert saved_lock["revisit"] is True
    assert saved_lock["next_stage"] == "3"
    assert cached_approved_look(seq) == lock
    still = essay_stage(seq, "5", "preview", "Still too soon.")
    assert still["ok"] is False
    assert "plan again" in still["reason"]
    plan = "The plan names that chain because Smith 2020 shows it."
    planned = essay_stage(seq, "3", "preview", plan)
    saved_plan = essay_stage(seq, "3", "save", plan, **picked(planned))
    assert saved_plan["closed"] is False
    assert saved_plan["revisit"] is True
    assert cached_approved_look(seq) == plan
    assert saved_plan["current"] == "5"
    assert saved_plan["next"] == (
        "Start Write your first draft in this chat. "
        "The first full draft is saved when it is written, then shown."
    )
    ready = essay_stage(seq, "5", "preview", "Now the draft.")
    assert ready["ok"] is True
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking"
    assert lock in (folder / "2.md").read_text(encoding="utf-8")
    assert plan in (folder / "3.md").read_text(encoding="utf-8")


def test_a_lost_pointer_does_not_save_the_revisit(workspace, monkeypatch):
    seq = open_sequence()
    _save_through(seq, "critical-review")
    delta = "The analysis now follows Smith 2020. The central theme still holds."
    opened = essay_stage(seq, "3", "preview", delta)
    assert opened["revisit"] is True
    before = load_pointer(seq)
    note = (workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking" / "3.md").read_text(
        encoding="utf-8"
    )
    assert "Status: draft" in note

    def lose_the_save(essay_id, base, proposed, *, note=None, note_text=None):
        fresh = load_pointer(essay_id)
        if fresh.get("revision") == base.get("revision"):
            commit_pointer(essay_id, fresh, dict(fresh))
        return commit_pointer(essay_id, base, proposed, note=note, note_text=note_text)

    monkeypatch.setattr(stage_state, "commit_pointer", lose_the_save)
    lost = essay_stage(seq, "3", "save", delta, **picked(opened))
    assert lost["ok"] is False, lost
    assert lost["refused"] == "pointer"
    assert lost["stored"] is False
    assert lost["wrote"] is False
    assert lost["advanced"] is False
    kept = load_pointer(seq)
    assert kept["current"] == "5"
    assert kept["revision"] == before["revision"] + 1
    assert kept.get("revisit_open") == "3"
    assert "Status: draft" in (
        workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking" / "3.md"
    ).read_text(encoding="utf-8")


def test_workflow_records_tracking_notes_for_both_shells():
    workflow = (REPO_DOCS / "docs" / "workflow.md").read_text(encoding="utf-8")
    assert "Essay-writer/<module>/versions/<n>/tracking/<stage>.md" in workflow
    bot = (REPO_DOCS / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")
    assert "switched on" in bot.casefold()
    assert "not switched on" not in bot.casefold()
    assert "tracking/" not in bot
    setup_store_src = (
        REPO_DOCS / "src" / "essay_writer" / "workspace" / "setup_store.py"
    ).read_text(encoding="utf-8")
    assert "ESSAY_WRITER_CONSENSUS" in setup_store_src
    root = REPO_DOCS / "src" / "essay_writer"
    found: dict[str, list[str]] = {}
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in {
                "stage_settings",
                "stage_rules",
                "essay_stage",
            }:
                found.setdefault(node.name, []).append(path.name)
    assert found["stage_settings"] == ["stage_llm.py"]
    assert found["stage_rules"] == ["stage_llm.py"]
    assert found["essay_stage"] == ["stage_run.py"]
    names = {tool.name for tool in asyncio.run(build_server().list_tools())}
    assert "essay_stage" in names
