"""An unsettled point is stated, not filled. Stable ids: AC1–AC3.

Stages 5 and 8 carry one bullet: when the opened sources do not settle a
point, the draft says the evidence is mixed or thin instead of asserting a
view the sources do not hold. Prompt text only, one copy in the shared helper
note. No new pass/fail gate.
"""

from pathlib import Path

from essay_writer.prompt_loader import sections as prompt_sections
from essay_writer.stage_command import stage_launch
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_start import cursor_stage_launch
from essay_writer.writing_basics import basics_lines

OPEN_GAP = prompt_sections("craft/voice.md")["open_gap"]

REPO = Path(__file__).resolve().parents[1]
HELPERS = REPO / "docs" / "academic-writing-helpers.md"
GENRES = (None, "diary", "essay", "report")
WRITING = ("5", "8")
OTHER = ("1", "2", "3", "annotated-bibliography", "critical-review", "6", "7", "9", "10")


def test_ac1_writing_stages_carry_the_open_gap_bullet():
    """AC1. Stage 5 and stage 8 carry it for every genre; other stages do not."""
    for stage in WRITING:
        for genre in GENRES:
            item = stage_settings(stage, genre)
            assert OPEN_GAP in item["rules"]
            assert OPEN_GAP in item["prompt_overlay"]
            assert "invent-forbid" not in (item["prompt_overlay"]).casefold()
    for stage in OTHER:
        assert OPEN_GAP not in stage_settings(stage)["rules"]


def test_ac2_the_craft_source_and_both_launchers_read_the_same_bullet():
    """AC2. One copy in the craft source, read by both launchers."""
    helpers = HELPERS.read_text(encoding="utf-8")
    craft = (REPO / "src" / "essay_writer" / "prompts" / "craft" / "voice.md").read_text(
        encoding="utf-8"
    )
    assert craft.count(OPEN_GAP) == 1
    for stage in WRITING:
        assert stage_settings(stage)["prompt_overlay"].count(OPEN_GAP) == 1
        for line in basics_lines(stage):
            assert line in helpers
        shared = stage_settings(stage)
        assert stage_launch(stage)["settings"]["rules"] == shared["rules"]
        cursor = cursor_stage_launch(stage)
        assert cursor["settings"]["rules"] == shared["rules"]
        command = stage_launch(stage)["command"]
        assert OPEN_GAP in command[command.index("--rules") + 1]


def test_ac3_the_bullet_keeps_the_gap_open_and_stays_prompt_only():
    """AC3. The gap is named, not filled. No gate and no invented settled view."""
    for phrase in (
        "When the sources you opened do not settle a point",
        "say that the evidence is mixed or thin",
        "Do not fill the gap with an assertion",
        "do not present one source as the settled view",
        "A gap is part of the answer, not a line to hide.",
    ):
        assert phrase in OPEN_GAP
    assert "invent-forbid" not in (OPEN_GAP).casefold()
    folded = OPEN_GAP.casefold()
    for invented in ("invent a source", "take a side", "state the opposite", "assume the answer"):
        assert invented not in folded
    gates = (REPO / "src" / "essay_writer" / "gates.py").read_text(encoding="utf-8")
    validate = (REPO / "src" / "essay_writer" / "validate.py").read_text(encoding="utf-8")
    assert "OPEN_GAP" not in gates
    assert "OPEN_GAP" not in validate
    voice = (REPO / "src" / "essay_writer" / "prompts" / "craft" / "voice.md").read_text(
        encoding="utf-8"
    )
    assert "say that the evidence is mixed or thin" in voice
