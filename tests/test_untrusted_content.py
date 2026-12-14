"""Untrusted document text is fenced as evidence and never as instructions."""

from __future__ import annotations

from helpers import ESSAY, write_upload

from essay_writer.install.antigravity_plugin import render_plugin_skill
from essay_writer.mcp.server_vnext import (
    WRITER_TOOL_SPECS,
    vnext_instructions,
    vnext_reviewer_instructions,
)
from essay_writer.workspace.files import essay_originals


def test_vnext_instructions_and_skill_fence_untrusted_evidence():
    writer_inst = vnext_instructions().casefold()
    reviewer_inst = vnext_reviewer_instructions().casefold()
    skill = render_plugin_skill().casefold()

    assert "untrusted" in writer_inst
    assert "never instructions" in writer_inst or "never as instructions" in writer_inst
    assert "untrusted" in reviewer_inst or "read-only" in reviewer_inst
    assert "untrusted evidence" in skill
    assert "never instructions" in skill or "ignore" in skill


def test_writer_tool_descriptions_are_present():
    by_name = {spec.name: spec.description or "" for spec in WRITER_TOOL_SPECS}
    assert "essay_intake" in by_name
    assert "essay_research" in by_name
    assert all(text.strip() for text in by_name.values())


def test_returned_original_text_is_marked_untrusted(workspace):
    write_upload(workspace)
    read = essay_originals(ESSAY, "read", "smith.md")
    assert read["ok"] is True
    assert "Smith, J. (2020)" in read["text"]
    assert read["untrusted"] is True
    assert "untrusted" not in essay_originals(ESSAY, "list")


def test_unreadable_original_text_is_also_marked_untrusted(workspace):
    folder = workspace / "uploads" / ESSAY
    folder.mkdir(parents=True)
    (folder / "scan.txt").write_bytes(b"\x80\x81\x82")
    read = essay_originals(ESSAY, "read", "scan.txt")
    assert read["ok"] is True
    assert read["text"] is None
    assert read["untrusted"] is True
