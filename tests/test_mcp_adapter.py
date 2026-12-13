"""The MCP adapter edge: schemas, private-SDK touchpoints, and prompt host lines.

The writer server mounts handlers through the SDK's private call path and relies
on ``inspect.signature`` following the ``__wrapped__`` attribute set in
shells.py. These tests fail loudly if a tool loses its typed schema, if the SDK
moves that private touchpoint, or if a host-line replacement silently no-ops
because the prompt prose changed.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
from importlib.resources import files

from mcp.server.mcpserver import MCPServer

from essay_writer.server import (
    INSTRUCTIONS,
    REVIEW_INSTRUCTIONS,
    _StatusServer,
    build_review_server,
    build_server,
    house_instructions,
)

_SPEC_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_WRITER_PREFIX = "mcp_essay-writer_essay-writer_"
_REVIEWER_PREFIX = "mcp_essay-writer_essay-reviewer_"
_EXPECTED_WRITER_TOOLS = frozenset(
    {
        "essay_health",
        "essay_setup",
        "essay_stage",
        "essay_handoff",
        "essay_files",
        "essay_files_sort",
        "essay_intake",
        "essay_search",
        "essay_research_summary",
        "essay_research_full",
        "essay_download_remaining",
        "essay_draft_validate",
        "essay_draft_restore",
        "essay_draft_render_word",
        "essay_revise",
        "essay_copy_save",
        "essay_copy_open",
        "essay_projects",
        "essay_project_archive",
        "essay_project_unarchive",
        "essay_project_delete",
        "essay_version_new",
        "essay_gates",
        "essay_voice_profile",
        "essay_writing_sheet",
        "essay_debug_export",
        "essay_debug_wipe",
    }
)
_EXPECTED_REVIEWER_TOOLS = frozenset({"essay_review"})


def _tools() -> dict[str, object]:
    server = build_server()

    async def listed():
        return await server.list_tools()

    return {tool.name: tool for tool in asyncio.run(listed())}


def _review_tools() -> dict[str, object]:
    server = build_review_server()

    async def listed():
        return await server.list_tools()

    return {tool.name: tool for tool in asyncio.run(listed())}


def _call_json(server: MCPServer, name: str, arguments: dict[str, object]) -> dict[str, object]:
    async def run():
        return await server.call_tool(name, arguments)

    result = asyncio.run(run())
    for block in getattr(result, "content", ()):
        text = getattr(block, "text", None)
        if isinstance(text, str):
            return json.loads(text)
    raise AssertionError(f"tool {name} returned no text content: {result!r}")


def test_mounted_tool_names_match_spec_bare_and_prefixed():
    writer_tools = _tools()
    reviewer_tools = _review_tools()
    assert len(writer_tools) == 27
    assert set(writer_tools) == _EXPECTED_WRITER_TOOLS
    assert len(reviewer_tools) == 1
    assert set(reviewer_tools) == _EXPECTED_REVIEWER_TOOLS

    for name in writer_tools:
        assert "." not in name, name
        assert _SPEC_NAME.fullmatch(name), name
        assert _SPEC_NAME.fullmatch(_WRITER_PREFIX + name), _WRITER_PREFIX + name

    for name in reviewer_tools:
        assert "." not in name, name
        assert _SPEC_NAME.fullmatch(name), name
        assert _SPEC_NAME.fullmatch(_REVIEWER_PREFIX + name), _REVIEWER_PREFIX + name


def test_canonical_underscore_tools_are_callable_end_to_end(workspace):
    server = build_server()
    reviewer = build_review_server()

    health = _call_json(server, "essay_health", {})
    assert health["ok"] is True
    assert health["alive"] is True
    assert isinstance(health["doors"], list)
    assert {
        row["tool"] for row in health["doors"] if isinstance(row, dict)
    } == _EXPECTED_WRITER_TOOLS

    setup_preview = _call_json(
        server,
        "essay_setup",
        {
            "app_path": str(workspace / "app"),
            "kb1_path": str(workspace / "KB1"),
            "step": "preview",
            "acknowledge_skipped_searches": True,
        },
    )
    assert setup_preview["ok"] is True
    assert setup_preview["step"] == "preview"

    ver_prev = _call_json(server, "essay_version_new", {"module": "MOD1004AA", "step": "preview"})
    opened = _call_json(
        server,
        "essay_version_new",
        {
            "module": "MOD1004AA",
            "step": "save",
            "previewFingerprint": ver_prev["previewFingerprint"],
        },
    )
    seq = str(opened["version_id"])

    staged = _call_json(
        server,
        "essay_stage",
        {
            "essay_id": seq,
            "stage": "1",
            "step": "preview",
            "look": "Initial task check.",
        },
    )
    assert staged["ok"] is True

    handoff = _call_json(
        server,
        "essay_handoff",
        {"action": "export", "essay_id": seq, "step": "preview"},
    )
    assert "ok" in handoff

    remaining = _call_json(
        server,
        "essay_download_remaining",
        {"essay_id": seq, "step": "preview"},
    )
    assert "ok" in remaining

    reviewed = _call_json(
        reviewer,
        "essay_review",
        {"essay_id": seq, "stage": "6", "verdict": "PASS", "step": "preview"},
    )
    assert "ok" in reviewed


def test_every_mounted_tool_has_a_typed_input_schema():
    tools = _tools()
    assert len(tools) == 27
    for name, tool in tools.items():
        schema = tool.input_schema
        assert schema.get("type") == "object", name
        properties = schema.get("properties") or {}
        if name not in {"essay_health", "essay_debug_export"}:
            assert properties, f"{name} exposes no input properties"
    # The confirm-time card digest is part of the public dig/research schema.
    for name in ("essay_search", "essay_research_summary", "essay_research_full"):
        assert "previewFingerprint" in (tools[name].input_schema.get("properties") or {}), name
    assert {"essay_id", "stage"} <= set(tools["essay_stage"].input_schema["properties"])
    assert {"action", "step"} <= set(tools["essay_handoff"].input_schema["properties"])
    assert "mid_office_shell" not in (tools["essay_setup"].input_schema.get("properties") or {})


def test_private_sdk_call_path_is_pinned():
    """The SDK version is pinned; if this private method moves, port the adapter."""
    assert hasattr(MCPServer, "_handle_call_tool"), "mcp SDK moved _handle_call_tool"
    assert _StatusServer._handle_call_tool is not MCPServer._handle_call_tool
    source = inspect.getsource(_StatusServer._handle_call_tool)
    assert "bind_mcp_session" in source
    assert "super()._handle_call_tool" in source
    # The writer and reviewer entries both use the patched server class.
    assert isinstance(build_server(), _StatusServer)


def test_active_host_lines_stay_grok_build():
    """House instructions keep Grok Build wording for both writer and reviewer."""
    assert "Grok Build does the file work and does not own the chat." in INSTRUCTIONS
    assert "Grok Build does not own this chat." in REVIEW_INSTRUCTIONS
    writer = house_instructions()
    reviewer = house_instructions(REVIEW_INSTRUCTIONS)
    assert "Grok Build does the file work and does not own the chat." in writer
    assert "Grok Build does not own this chat." in reviewer
    assert "Cursor does the file work" not in writer
    assert "Cursor does not own this chat." not in reviewer


def test_py_typed_marker_ships_with_the_package():
    assert (files("essay_writer") / "py.typed").is_file()
