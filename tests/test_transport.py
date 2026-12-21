import asyncio
import json
import os
import re
import sys
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from essay_writer.mcp.server_vnext import (
    ALL_WRITER_TOOL_NAMES,
    WRITER_TOOL_NAMES,
    WRITER_TOOL_SPECS,
    build_vnext_writer_server,
    dispatch_writer_tool,
)

ROOT = Path(__file__).resolve().parents[1]


def test_in_process_health_tool(workspace):
    server = build_vnext_writer_server()
    assert server.name == "essay-writer"
    assert {tool.name for tool in WRITER_TOOL_SPECS} == set(WRITER_TOOL_NAMES)
    result = dispatch_writer_tool("essay_system", {"action": "health"})
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["ok"] is True
    assert result.structured_content["data"]["health"]["alive"] is True
    assert result.structured_content["data"]["health"]["essay_ids"] == []


def test_stdio_health(workspace):
    async def run():
        child_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "COMSPEC",
                "PATHEXT",
                "TEMP",
                "TMP",
                "TMPDIR",
                "USERPROFILE",
                "HOME",
                "APPDATA",
                "LOCALAPPDATA",
            }
        }
        child_env["PYTHONPATH"] = str(ROOT / "src")
        child_env["ESSAY_WRITER_ROOT"] = str(workspace)
        child_env["PYTHONUTF8"] = "1"
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "essay_writer"],
            cwd=str(ROOT),
            env=child_env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                called = await session.call_tool("essay_system", {"action": "health"})
                return listed, called

    listed, called = asyncio.run(run())
    names = {tool.name for tool in listed.tools}
    assert names == set(ALL_WRITER_TOOL_NAMES)
    assert "essay_review" not in names
    assert called.is_error is False
    assert called.structured_content is not None
    assert called.structured_content["ok"] is True
    assert called.structured_content["data"]["health"]["alive"] is True


# Host clients write each tool to tools/<sanitized>.json and can drop large tools/list payloads.
_HOST_FILE = re.compile(r"[^a-zA-Z0-9_-]")
_HOST_CATALOG_BUDGET = 120_000


def test_host_catalog_stays_compact_with_unique_sanitized_names():
    tools = list(WRITER_TOOL_SPECS)
    names = {tool.name for tool in tools}
    assert names == set(WRITER_TOOL_NAMES)
    assert "essay_draft" in names
    assert "essay_compile" in names
    payload = [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in tools]
    assert len(json.dumps(payload).encode()) < _HOST_CATALOG_BUDGET
    files = [_HOST_FILE.sub("_", name) for name in names]
    assert len(files) == len(set(files))
    assert "essay_draft" in files
    assert "essay_compile" in files
