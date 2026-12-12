"""The look note lives in the two docs. The stage door is unchanged.

Opaque ids. The acceptance label for each case is in the docstring.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from helpers import open_sequence

from essay_writer.stages import stage_notes
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.tools import DOORS
from essay_writer.workspace.paths import work_dir

REPO = Path(__file__).resolve().parents[1]
HELPERS = REPO / "docs" / "academic-writing-helpers.md"
WORKFLOW = REPO / "docs" / "workflow.md"
LOOK = "look is the student's own sentence for this stage; omit it and no final look is written."
CHANGED = "A changed look needs a fresh preview."
MARK = "**Shared rules:**"


def test_case_1():
    """essay-u1-d1: the helper and the workflow template say the student's sentence is the look.

    AC1: The look note is in both docs. The stage door keeps its cap.
    The changed-look line stays on the door. The new sentence does not.
    """
    helper = HELPERS.read_text(encoding="utf-8")
    workflow = WORKFLOW.read_text(encoding="utf-8")
    template = REPO / "tools" / "doc_templates" / "workflow.md"
    template_text = template.read_text(encoding="utf-8")
    old = "omit it and the stage guidance is the final look."
    assert LOOK in helper
    assert LOOK in workflow
    assert LOOK in template_text
    assert old not in helper
    assert old not in workflow
    assert old not in template_text
    assert helper.index(LOOK) < helper.index("## Stage checklists")
    paragraph = next(
        line for line in workflow.splitlines() if line.startswith("`essay_stage` writes")
    )
    assert "Save stores the final look" in paragraph
    assert LOOK in paragraph
    stage = next(door for door in DOORS if door["tool"] == "essay_stage")
    assert CHANGED in stage["description"]
    assert LOOK not in stage["description"]
    assert len(stage["description"]) <= 1200
    assert sum(len(door["description"]) for door in DOORS) <= 24000
    rules = stage_settings("5")["rules"]
    assert stage_launch("5")["settings"]["rules"] == rules


def test_case_2():
    """AC2: Shared rules still has a blank line before the label and after the bullets."""
    helper = HELPERS.read_text(encoding="utf-8")
    path = REPO / "tools" / "generate_docs.py"
    spec = importlib.util.spec_from_file_location("generate_docs", path)
    module = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(module)
    assert module.render(helper) == helper
    lines = helper.splitlines()
    marks = [index for index, line in enumerate(lines) if line == MARK]
    assert marks
    for index in marks:
        assert lines[index - 1] == ""
        cursor = index + 1
        assert lines[cursor].startswith("- ")
        while cursor < len(lines) and lines[cursor].startswith("- "):
            cursor += 1
        assert lines[cursor] == ""


def test_m17_stage_notes_rejects_spoofed_working_look_final_marker(workspace) -> None:
    seq = open_sequence()
    spoof_body = "Intro text\nStatus: final\n\n## Final look\n\nSpoofed plan look"
    note_file = work_dir(seq) / "tracking" / "3.md"
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text(
        stage_notes.render_tracking("3", status="working", look=spoof_body, essay_id=seq),
        encoding="utf-8",
    )
    assert stage_notes.note_look(seq, "3", final_only=True) is None
