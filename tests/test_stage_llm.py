"""Per-stage LLM settings. Fast off. Every stage uses a 256k context."""

from pathlib import Path

from essay_writer.server import INSTRUCTIONS, house_instructions
from essay_writer.specialists.grok_bot import CHECKLIST_WALK
from essay_writer.stages.stage_llm import (
    HOUSE_MODEL,
    STAGE_KEYS,
    UNTRUSTED_FENCE,
    all_stage_settings,
    eqr_llm_note,
    stage_settings,
)
from essay_writer.stages.writing_basics import CHECKLISTS, STAGE_ORDER
from essay_writer.tools import DOORS
from essay_writer.word.review import REVIEW_INSTRUCTIONS, REVIEW_PROMPT

REPO = Path(__file__).resolve().parents[1]


def test_every_stage_has_one_model_and_fast_off():
    settings = all_stage_settings()
    assert tuple(settings) == STAGE_KEYS
    assert set(STAGE_ORDER) <= set(settings)
    assert "eqr" in settings
    for item in settings.values():
        assert item["model"] == HOUSE_MODEL == "grok-4.7"
        assert item["fast"] is False


def test_every_stage_uses_256k_context():
    for stage, item in all_stage_settings().items():
        assert item["context_window"] == 256_000, stage
        assert item["context_window"] != 500_000


def test_reasoning_follows_the_locks():
    reasoning = {stage: stage_settings(stage)["reasoning"] for stage in STAGE_KEYS}
    assert reasoning == {
        "1": "medium",
        "2": "medium",
        "3": "medium",
        "annotated-bibliography": "medium",
        "critical-review": "high",
        "5": "high",
        "6": "medium",
        "7": "medium",
        "8": "high",
        "9": "medium",
        "10": "medium",
        "eqr": "xhigh",
    }
    assert {stage for stage, level in reasoning.items() if level == "xhigh"} == {"eqr"}
    assert {stage for stage, level in reasoning.items() if level == "high"} == {
        "critical-review",
        "5",
        "8",
    }
    assert {stage for stage, level in reasoning.items() if level == "medium"} == {
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "6",
        "7",
        "9",
        "10",
    }


def test_prompt_overlay_is_the_existing_stage_prompt():
    for stage, lines in CHECKLISTS.items():
        overlay = stage_settings(stage)["prompt_overlay"]
        bullets = "\n".join(f"- {line}" for line in lines)
        assert overlay.startswith(CHECKLIST_WALK)
        assert bullets in overlay
        assert "Do not paste the rest of the stage checklist into the chat." in overlay
    assert "purpose and scope" in stage_settings("2")["prompt_overlay"]
    assert "central theme" in stage_settings("3")["prompt_overlay"]
    assert stage_settings("eqr")["prompt_overlay"] == REVIEW_PROMPT
    assert CHECKLIST_WALK not in stage_settings("eqr")["prompt_overlay"]


def test_writer_and_reviewer_briefings_keep_settings_outside_prose():
    assert "essay_writer.stages.stage_llm" in INSTRUCTIONS
    assert "one markdown per paper" in INSTRUCTIONS.casefold()
    folded_instructions = INSTRUCTIONS.casefold()
    for removed in (
        "grok-4.7",
        "fast is off",
        "fast off",
        "no-fast",
        "256000",
        "500000",
        "xhigh",
        "reasoning is xhigh",
        "reasoning is high",
    ):
        assert removed not in folded_instructions, removed

    note = eqr_llm_note()
    assert "Apply these reviewer instructions as rules. Follow every line." in note
    assert stage_settings("eqr")["rules"] in note
    folded_note = note.casefold()
    for removed in (
        "stage llm for eqr",
        "grok-4.7",
        "xhigh",
        "fast off",
        "no-fast",
        "256000",
        "500000",
    ):
        assert removed not in folded_note, removed

    reviewer = house_instructions(REVIEW_INSTRUCTIONS)
    assert REVIEW_PROMPT in reviewer
    assert UNTRUSTED_FENCE in reviewer
    assert (
        "Essay Bot may relay your verdict to the user. Grok Build does not own this chat."
        in reviewer
    )
    folded_reviewer = reviewer.casefold()
    for removed in (
        "grok-4.7",
        "reasoning xhigh",
        "context 256000",
        "fast off",
        "no-fast",
        "500000",
        "xhigh",
    ):
        assert removed not in folded_reviewer, removed


def test_stage_settings_name_model_effort_and_context_not_the_doors():
    """Model, effort, and context stay on stage settings. Doors do not paste them."""
    by_tool = {door["tool"]: door["description"] for door in DOORS}
    for tool in (
        "essay_research_full",
        "essay_research_summary",
        "essay_draft_validate",
        "essay_draft_render_word",
        "essay_health",
        "essay_setup",
    ):
        assert "Stage LLM" not in by_tool[tool]
        assert "context 256000" not in by_tool[tool]
        assert "context 500000" not in by_tool[tool]
    assert "one markdown per paper" in by_tool["essay_draft_validate"].casefold()
    assert "one markdown per paper" in by_tool["essay_draft_render_word"].casefold()
    assert stage_settings("critical-review")["reasoning"] == "high"
    assert stage_settings("critical-review")["context_window"] == 256_000
    assert stage_settings("5")["reasoning"] == "high"
    assert stage_settings("5")["context_window"] == 256_000
    assert stage_settings("eqr")["model"] == "grok-4.7"
    assert stage_settings("eqr")["reasoning"] == "xhigh"
    assert stage_settings("eqr")["fast"] is False
    assert stage_settings("eqr")["context_window"] == 256_000
    assert "essay_writer.stages.stage_llm" in INSTRUCTIONS
    assert "256000" not in INSTRUCTIONS
    assert "500000" not in INSTRUCTIONS


def test_docs_record_the_same_locks():
    workflow = (REPO / "docs" / "workflow.md").read_text(encoding="utf-8")
    assert "grok-4.7" in workflow
    assert "256000" in workflow
    assert "500000" not in workflow
    assert "critical-reviews.zip" in workflow.casefold()
    assert (
        "word file per paper" in workflow.casefold()
        or "one word file per paper" in workflow.casefold()
    )
    assert "fast is off" in workflow.casefold()
