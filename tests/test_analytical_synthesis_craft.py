"""Analytical synthesis craft rules for stages 5 and 8.

Stages 5 and 8 carry the analytical synthesis guidance once from craft/voice.md,
mirrored in docs/academic-writing-helpers.md and read from the same stage_settings
row on both launchers. Prompt text only, with no new pass/fail code gate.
"""

from __future__ import annotations

from pathlib import Path

from essay_writer.prompt_content import CRAFT_SECTIONS
from essay_writer.prompt_loader import sections as prompt_sections
from essay_writer.stage_command import stage_launch
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_start import stage_host_launch
from essay_writer.writing_basics import basics_lines

REPO = Path(__file__).resolve().parents[1]
HELPERS = REPO / "docs" / "academic-writing-helpers.md"
VOICE = REPO / "src" / "essay_writer" / "prompts" / "craft" / "voice.md"
GENRES = (None, "diary", "essay", "report")
WRITING = ("5", "8")
OTHER = ("1", "2", "3", "annotated-bibliography", "critical-review", "6", "7", "9", "10", "eqr")


def _analytical_synthesis() -> str:
    return prompt_sections("craft/voice.md")["analytical_synthesis"]


def test_writing_stages_carry_analytical_synthesis_for_every_genre():
    """Stages 5 and 8 carry analytical_synthesis for every genre; other stages and eqr do not."""
    for stage in WRITING:
        sections = CRAFT_SECTIONS[stage]
        content_idx = sections.index("content_check")
        assert sections[content_idx + 1] == "analytical_synthesis"
    assert "analytical_synthesis" not in CRAFT_SECTIONS["6"]
    assert "analytical_synthesis" not in CRAFT_SECTIONS["7"]

    rule = _analytical_synthesis()
    for stage in WRITING:
        for genre in GENRES:
            item = stage_settings(stage, genre)
            assert rule in item["rules"]
            assert rule in item["prompt_overlay"]
            assert item["prompt_overlay"].count(rule) == 1
            assert "invent-forbid" not in item["prompt_overlay"].casefold()
            assert "invent-forbid" not in item["rules"].casefold()
    for stage in OTHER:
        assert rule not in stage_settings(stage)["rules"]
        assert rule not in stage_settings(stage)["prompt_overlay"]
        assert rule not in stage_launch(stage)["settings"]["rules"]
        assert rule not in stage_host_launch(stage)["settings"]["rules"]


def test_craft_source_helper_mirror_and_both_launchers_share_the_rule():
    """One copy in craft/voice.md, mirrored once for 5 and 8 in helpers, shared by both launchers."""
    rule = _analytical_synthesis()
    helpers = HELPERS.read_text(encoding="utf-8")
    craft = VOICE.read_text(encoding="utf-8")
    assert craft.count(rule) == 1
    assert helpers.count(rule) == 2
    for stage in WRITING:
        assert stage_settings(stage)["prompt_overlay"].count(rule) == 1
        for line in basics_lines(stage):
            assert line in helpers
        shared = stage_settings(stage)
        launch = stage_launch(stage)
        host = stage_host_launch(stage)
        assert launch["settings"]["rules"] == shared["rules"]
        assert host["settings"]["rules"] == shared["rules"]
        assert rule in host["settings"]["rules"]
        assert rule in launch["command"][launch["command"].index("--rules") + 1]


def test_analytical_synthesis_states_five_rules_public_wording_and_no_code_gate():
    """All five analytical synthesis rules stay prompt-only with plain public wording."""
    rule = _analytical_synthesis()
    for phrase in (
        "Separate factual grounding from analytical reasoning",
        "never invent a source, figure, date, quotation, or company practice",
        "explaining causal mechanisms",
        "applying a named framework from the opened sources to the case's data",
        "comparing competing studies, and weighing trade-offs are required analysis, not stretching a source",
        "Organise paragraphs by analytical claim rather than by paper",
        "bring supporting and conflicting sources together in the same paragraph around one mechanism or tension",
        "Pull concrete figures, spend totals, sample sizes, and research designs from the critical-review notes",
        "Integrate a study's limits into the argument",
        "Close sections with a reasoned judgement grounded in the weighing",
        "company-claim-versus-caveat template",
    ):
        assert phrase in rule
    assert "invent-forbid" not in rule.casefold()
    assert "\u2014" not in rule
    assert "--" not in rule
    assert "\n" not in rule
    gates = (REPO / "src" / "essay_writer" / "gates.py").read_text(encoding="utf-8")
    validate = (REPO / "src" / "essay_writer" / "validate.py").read_text(encoding="utf-8")
    for source in (gates, validate):
        assert "analytical_synthesis" not in source
        assert "ANALYTICAL_SYNTHESIS" not in source
