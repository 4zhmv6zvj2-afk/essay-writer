"""One core product and one chat shell: Grok Bot with Essay Bot as the student voice.

Door functions live in this package. The writer seat mounts them once, from
essay_writer.server.HANDLERS. The shell runs the local essay-writer command
taken from placeholders/mcp.config.json. It does not keep a second copy of
a door, and it does not point at a hosted MCP URL.

Essay Bot is the front office: it says the door reply. Grok Build is the
file-work host (essay_writer.stages.stage_launch). This module does not replace
that host and does not carry a second stage table.
"""

from __future__ import annotations

from typing import Any

from essay_writer.install.first_run_host import (
    BOT_SHARE_NAME as BOT_SHARE_NAME,
)
from essay_writer.install.first_run_host import (
    bot_share_document as bot_share_document,
)
from essay_writer.tool_reply import invoke_tool

SHELL_GROK_BOT = "grok_bot"
SHELLS = (SHELL_GROK_BOT,)

CORE_COMMAND = "essay-writer"
ENTRY_SOURCE = "placeholders/mcp.config.json"


def _servers() -> dict[str, Any]:
    from essay_writer.install.first_run import mcp_template

    servers = mcp_template()
    if not isinstance(servers, dict):
        raise RuntimeError("the MCP template is not an object")
    return servers


def mcp_entry(*, reviewer: bool = False) -> dict[str, Any]:
    """Command and args every shell runs. One template. No hosted URL."""
    name = "essay-reviewer" if reviewer else "essay-writer"
    entry = _servers().get(name)
    if not isinstance(entry, dict):
        raise RuntimeError(f"{name} is missing from {ENTRY_SOURCE}")
    if any(key in entry for key in ("url", "uri", "serverUrl")):
        raise RuntimeError("essay-writer MCP stays local")
    command = entry.get("command")
    args = entry.get("args")
    if (
        command != CORE_COMMAND
        or not isinstance(args, list)
        or not all(isinstance(arg, str) for arg in args)
    ):
        raise RuntimeError("shells run the local essay-writer command")
    return {"name": name, "command": command, "args": list(args), "source": ENTRY_SOURCE}


def writer_handlers() -> dict[str, Any]:
    from essay_writer.server import HANDLERS

    return HANDLERS


def front_office() -> dict[str, Any]:
    """Essay Bot shell. It speaks. The functions are the writer handlers."""
    from essay_writer.server import INSTRUCTIONS

    return {
        "shell": SHELL_GROK_BOT,
        "role": "front office",
        "owns_handlers": False,
        "handlers": writer_handlers(),
        "briefing": INSTRUCTIONS,
        "entry": mcp_entry(),
    }


def front_office_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Say one writer-door reply. The function is HANDLERS[name]."""
    return invoke_tool(name, writer_handlers()[name], arguments, mode="writer")
