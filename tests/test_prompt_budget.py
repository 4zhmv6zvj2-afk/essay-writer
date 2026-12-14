"""Prompt-bundle budget and single-source guards for the 7-tool vNext server.

The startup instructions, reviewer instructions, Antigravity skill, and 7 tool
descriptions stay compact so the host catalog never bloats student chats, and
retired 10-stage prompt trees remain absent.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from essay_writer.install.antigravity_plugin import render_plugin_skill
from essay_writer.install.setup import SETUP_PROMPT
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_SPECS,
    WRITER_TOOL_SPECS,
    vnext_instructions,
    vnext_reviewer_instructions,
)
from essay_writer.prompt_loader import text as prompt_text

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
PROMPTS = REPO / "src" / "essay_writer" / "prompts"

# Approximate budget: startup instructions + all 7 tool descriptions (~4 chars/token).
MAX_ASSEMBLED_TOKENS = 4_000
MAX_STARTUP_INSTRUCTIONS_BYTES = 6_000


def test_retired_stage_and_genre_prompt_trees_are_gone():
    assert not (PROMPTS / "stages").exists()
    assert not (PROMPTS / "genres").exists()
    assert not (PROMPTS / "chat" / "briefing.md").exists()
    assert not (PROMPTS / "chat" / "tools.json").exists()
    assert not (PROMPTS / "chat" / "tools.md").exists()
    assert not (PROMPTS / "writer" / "write.md").exists()
    assert not (PROMPTS / "install" / "antigravity.md").exists()
    assert not (PROMPTS / "seats" / "research.md").exists()


def test_startup_instructions_and_tool_descriptions_stay_under_budget():
    writer_inst = vnext_instructions()
    reviewer_inst = vnext_reviewer_instructions()
    assert len(writer_inst.encode("utf-8")) < MAX_STARTUP_INSTRUCTIONS_BYTES
    assert reviewer_inst.strip()

    all_tools = [*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS]
    assert len(all_tools) == 7
    descriptions = " ".join(spec.description or "" for spec in all_tools)
    assembled = writer_inst + "\n" + reviewer_inst + "\n" + descriptions
    tokens = len(assembled) // 4
    assert tokens < MAX_ASSEMBLED_TOKENS, (tokens, MAX_ASSEMBLED_TOKENS)


def test_setup_prompt_and_antigravity_skill_share_single_sources():
    ordinary = prompt_text("install/operator.md", "ordinary_setup")
    assert SETUP_PROMPT.count(ordinary) == 1
    skill = render_plugin_skill()
    assert "essay_project" in skill
    assert "essay_review" in skill
