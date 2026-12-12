"""Specialist ownership and single-source invariants."""

from pathlib import Path

from essay_writer.install.first_run import package_root
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.search import essay_dig
from essay_writer.server import HANDLERS, REVIEW_HANDLERS
from essay_writer.shells import (
    bot_share_document,
    front_office,
    front_office_call,
)
from essay_writer.specialists import ROLES
from essay_writer.specialists.grok_bot import LANGUAGE
from essay_writer.specialists.grok_bot import front_office_call as grok_speak
from essay_writer.specialists.writer import FIRST_DRAFT_NOTE
from essay_writer.stages import late_chain, stage_launch, stage_run
from essay_writer.stages.stage_llm import first_draft_note
from essay_writer.stages.stage_run import essay_stage as stage_run_stage
from essay_writer.word import word
from essay_writer.word.essay_draft import ship_4a
from essay_writer.word.review import REVIEW_PROMPT, eqr_verdict, essay_review
from essay_writer.word.word import essay_pack_render_word as word_render
from essay_writer.workspace.known_paths import allow_research_path


def test_four_roles_and_the_spine():
    assert ROLES == ("grok_bot", "writer", "researcher", "eqr")
    assert stage_run_stage is HANDLERS["essay_stage"]


def test_handlers_are_the_direct_owning_functions():
    assert HANDLERS["essay_search"] is essay_dig
    assert front_office()["handlers"]["essay_search"] is essay_dig
    assert HANDLERS["essay_research_summary"] is essay_research_summary
    assert HANDLERS["essay_research_full"] is essay_research_full
    assert word_render is HANDLERS["essay_draft_render_word"]
    assert REVIEW_HANDLERS["essay_review"] is essay_review
    assert callable(ship_4a)
    assert callable(allow_research_path)
    assert callable(eqr_verdict)


def test_personality_has_one_source():
    assert first_draft_note() == FIRST_DRAFT_NOTE
    share = bot_share_document({"essay-writer": {"command": "essay-writer", "args": []}})
    assert share["chat_tone"]["language"] is LANGUAGE
    sheet = (package_root() / "docs" / "templates" / "bot.md").read_text(encoding="utf-8")
    assert "Default to English" in LANGUAGE
    assert "current message" in LANGUAGE.casefold()
    assert "reply in the same language family" in LANGUAGE
    assert "Default to English" in sheet
    assert front_office_call is grok_speak
    assert REVIEW_PROMPT


def test_spine_and_build_call_consolidated_modules_without_duplicating_gates():
    spine = Path(stage_run.__file__).read_text(encoding="utf-8")
    assert "essay_writer.word.essay_draft" in spine
    assert "essay_writer.word.review" in spine
    assert "def assignment_gate" not in spine
    office = Path(stage_launch.__file__).read_text(encoding="utf-8")
    assert "def essay_dig" not in office
    assert "def assignment_gate" not in office
    assert "stage_settings" in office
    assert "essay_writer.word.review" in Path(word.__file__).read_text(encoding="utf-8")
    assert "essay_writer.word.review" in Path(late_chain.__file__).read_text(encoding="utf-8")


def test_later_layers_are_not_in_this_ship():
    root = package_root() / "src" / "essay_writer"
    text = "\n".join(path.read_text(encoding="utf-8") for path in root.rglob("*.py"))
    assert "def assignment_gate" in text
    assert "per-sequence delete" not in text.casefold()
