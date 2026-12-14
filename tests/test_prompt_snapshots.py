"""Composed prompt snapshots: extraction must not drift the runtime text."""

from __future__ import annotations

import json
from pathlib import Path

from essay_writer.install.antigravity_plugin import render_plugin_skill
from essay_writer.install.setup import SETUP_PROMPT
from essay_writer.mcp.server_vnext import (
    REVIEWER_TOOL_SPECS,
    WRITER_TOOL_SPECS,
    vnext_instructions,
    vnext_reviewer_instructions,
)

SNAPSHOT = Path(__file__).resolve().parent / "snapshots" / "prompts.json"


def _snapshot() -> dict:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_instructions_match_snapshot() -> None:
    data = _snapshot()
    assert vnext_instructions() == data["instructions"]
    assert vnext_reviewer_instructions() == data["reviewer_instructions"]


def test_antigravity_skill_matches_snapshot() -> None:
    assert render_plugin_skill() == _snapshot()["antigravity_skill"]


def test_tool_descriptions_match_snapshot() -> None:
    live = {
        spec.name: spec.description or "" for spec in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)
    }
    assert live == _snapshot()["tools"]


def test_install_prompts_match_snapshot() -> None:
    data = _snapshot()["setup"]
    assert SETUP_PROMPT == data["setup_prompt"]
    assert "cursor_setup_prompt" not in data
