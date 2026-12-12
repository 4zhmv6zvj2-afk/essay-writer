"""Layer 6. The spine routes to the specialists and does not score the constitution."""

from pathlib import Path

import pytest

from essay_writer.brief.assignment_gate import north_star_gate
from essay_writer.server import HANDLERS
from essay_writer.specialists.grok_bot import confirm_line
from essay_writer.stages import stage_run
from essay_writer.stages.stage_llm import advances_without_confirm
from essay_writer.stages.stage_run import essay_stage as tracked
from essay_writer.word import essay_draft, review
from essay_writer.word.essay_draft import deliver_bibliography
from essay_writer.word.review import final_review


def test_stage_door_is_the_track_export():
    assert tracked is HANDLERS["essay_stage"]
    assert north_star_gate.__module__ == "essay_writer.brief.assignment_gate"
    assert (
        confirm_line("10", None)
        == "Confirm to save your sentence for this stage. The tool does not submit."
    )
    assert deliver_bibliography.__module__ == "essay_writer.word.essay_draft"


@pytest.mark.parametrize("case_id", [pytest.param("essay-left-a1", id="essay-left-a1")])
def test_spine_does_not_keep_a_second_constitution_check(case_id):
    """essay-left-a1: The spine keeps no second constitution check, and stage 4a still stores a brief answer."""
    assert case_id == "essay-left-a1"
    review_src = Path(review.__file__).read_text(encoding="utf-8")
    draft_src = Path(essay_draft.__file__).read_text(encoding="utf-8")
    stage = Path(stage_run.__file__).read_text(encoding="utf-8")
    assert "def assignment_gate" not in review_src
    assert "def assignment_gate" not in draft_src
    assert "def assignment_gate(" not in stage
    # The brief-answer store rides in on its own import; a second check does not.
    assert "from essay_writer.brief.assignment_gate import store_brief_answer" in stage
    assert stage.count("essay_writer.brief.assignment_gate import north_star_gate") == 1
    assert stage.count("essay_writer.word.review import final_review") == 1
    assert stage.count("essay_writer.word.essay_draft import deliver_bibliography") == 1
    assert "quiet_stage5" in stage
    assert advances_without_confirm("5") == "6"
    assert advances_without_confirm("7") is None
    assert advances_without_confirm("8") is None
    assert advances_without_confirm("9") is None
    assert final_review.__module__ == "essay_writer.word.review"
