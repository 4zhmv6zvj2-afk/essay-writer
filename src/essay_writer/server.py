"""stdio MCP server for the essay door."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.types import LoggingMessageNotification, LoggingMessageNotificationParams

from essay_writer import __version__
from essay_writer.diagnostics import build_status as _build_status
from essay_writer.diagnostics import incident as _incident
from essay_writer.diagnostics.build_status import (
    arm_idle_clock,
    bind_mcp_session,
)
from essay_writer.diagnostics.debug_log import (
    essay_debug_export,
    essay_debug_wipe,
    support_bundle,
)
from essay_writer.diagnostics.health import essay_health
from essay_writer.diagnostics.operator_event import debug_tail
from essay_writer.diagnostics.pack_backup import essay_pack_restore
from essay_writer.install.setup import essay_setup, setup_prompt
from essay_writer.mcp.server_vnext import (
    build_vnext_reviewer_server,
    build_vnext_writer_server,
    run_vnext_reviewer_stdio,
    run_vnext_writer_stdio,
)
from essay_writer.prompt_loader import raw, render_tokens, text
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.search import essay_dig
from essay_writer.stages.stage_llm import (
    eqr_llm_note,
    first_draft_note,
    stage_llm_note,
    stage_rules_briefing,
    stage_settings,
)
from essay_writer.stages.stage_run import essay_stage
from essay_writer.tool_reply import invoke_tool, mount_tool
from essay_writer.tools import DOORS
from essay_writer.word.gates import essay_gates
from essay_writer.word.review import REVIEW_INSTRUCTIONS, REVIEW_PROMPT, essay_review
from essay_writer.word.revise import essay_revise
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.word.writing_sheet import essay_writing_sheet
from essay_writer.workspace.copy import essay_shelf_get, essay_shelf_put
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.intake import essay_intake, essay_unassigned_collect
from essay_writer.workspace.projects import (
    essay_project_archive,
    essay_project_delete,
    essay_project_unarchive,
    essay_projects,
    essay_sequence_new,
)
from essay_writer.workspace.sequence_handoff import essay_handoff
from essay_writer.workspace.voice_profile import essay_voice_profile


def seat_reading(seat: str) -> str:
    """The write seat reads the stage rules and Harvard Referencing.

    The reviewer seat reads neither. The old research seat was never wired and
    is gone; the research stages read the writing helpers from the server
    instructions.
    """
    if seat == "write":
        return raw("writer/write.md")
    return ""


INSTRUCTIONS = render_tokens(text("chat/briefing.md", "server"))
INSTRUCTIONS = (
    INSTRUCTIONS.strip()
    + "\n\n"
    + stage_llm_note()
    + "\n\n"
    + first_draft_note()
    + "\n\n"
    + stage_rules_briefing()
    + "\n\n"
    + seat_reading("write")
)

HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "essay_debug_wipe": essay_debug_wipe,
    "essay_debug_export": essay_debug_export,
    "essay_health": essay_health,
    "essay_files": essay_originals,
    "essay_research_summary": essay_research_summary,
    "essay_research_full": essay_research_full,
    "essay_draft_validate": essay_pack_validate,
    "essay_draft_restore": essay_pack_restore,
    "essay_draft_render_word": essay_pack_render_word,
    "essay_revise": essay_revise,
    "essay_stage": essay_stage,
    "essay_copy_save": essay_shelf_put,
    "essay_copy_open": essay_shelf_get,
    "essay_setup": essay_setup,
    "essay_projects": essay_projects,
    "essay_project_archive": essay_project_archive,
    "essay_project_unarchive": essay_project_unarchive,
    "essay_project_delete": essay_project_delete,
    "essay_version_new": essay_sequence_new,
    "essay_files_sort": essay_unassigned_collect,
    "essay_intake": essay_intake,
    "essay_search": essay_dig,
    "essay_download_remaining": essay_download_leftovers,
    "essay_gates": essay_gates,
    "essay_handoff": essay_handoff,
    "essay_voice_profile": essay_voice_profile,
    "essay_writing_sheet": essay_writing_sheet,
}

REVIEW_HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "essay_review": essay_review,
}


def intake_with_image(
    name: str,
    step: str | None = None,
    module: str | None = None,
    create: bool = False,
    rollForward: bool = False,
    reading: str | None = None,
) -> Any:
    """essay_intake, plus the photo itself so the model can see the words."""
    arguments: dict[str, Any] = {
        "name": name,
        "step": step,
        "module": module,
        "create": create,
        "rollForward": rollForward,
        "reading": reading,
    }
    return invoke_tool("essay_intake", essay_intake, arguments, mode="writer", attach_image=True)


def mount_handler(tool: str) -> Callable[..., Any]:
    """Function the stdio server mounts for one writer door.

    A photo on essay_intake is layered outside the shaped reply dict.
    The product function stays HANDLERS['essay_intake'].
    """
    if tool not in HANDLERS:
        raise KeyError(tool)
    return mount_tool(
        tool,
        HANDLERS[tool],
        mode="writer",
        attach_image=(tool == "essay_intake"),
    )


def _mount(
    server: MCPServer,
    doors: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    handlers: dict[str, Any],
) -> None:
    """Mount the writer doors. The map is HANDLERS. Shells do not pass another."""
    if handlers is not HANDLERS:
        raise RuntimeError("the writer server mounts HANDLERS")
    for door in doors:
        tool = door["tool"]
        if tool not in handlers:
            raise KeyError(tool)
        server.add_tool(
            mount_handler(tool),
            name=tool,
            description=door["description"],
            structured_output=False,
        )


def house_instructions(text: str | None = None) -> str:
    """Operator briefing. File work is Grok Build.

    Writer and reviewer both take this path. Student copy does not.
    """
    source = INSTRUCTIONS if text is None else text
    if text is None:
        source = f"{source}\n\n{setup_prompt(include_ordinary_setup=False)}"
    elif text == REVIEW_INSTRUCTIONS:
        relay_tail = REVIEW_INSTRUCTIONS.removeprefix(REVIEW_PROMPT).strip()
        source = f"{eqr_llm_note()}\n\n{relay_tail}" if relay_tail else eqr_llm_note()
    return source


class _StatusServer(MCPServer):
    """Writer or reviewer server that can push a stale line after the tool returns."""

    async def _handle_call_tool(self, ctx: Any, params: Any) -> Any:

        bind_mcp_session(ctx.session)
        return await super()._handle_call_tool(ctx, params)


@asynccontextmanager
async def _status_lifespan(_server: MCPServer) -> AsyncIterator[dict[str, Any]]:
    """Flush a queued status line to the open client. This is not a heartbeat."""

    async def _drain() -> None:

        last_logged: dict[str, float] = {}

        async def _send(essay_id: str, lines: list[str]) -> None:
            del essay_id
            session = _build_status.bound_mcp_session()
            if session is None or not lines:
                return
            await session.send_notification(
                LoggingMessageNotification(
                    params=LoggingMessageNotificationParams(
                        level="info",
                        logger="essay-writer",
                        data={"status": lines},
                    )
                )
            )

        while True:
            await anyio.sleep(0.25)
            if _build_status.bound_mcp_session() is None:
                continue
            try:
                await _build_status.flush_student_push(_send)
            except Exception as exc:
                now = time.monotonic()
                key = type(exc).__name__
                if now - last_logged.get(key, -60.0) >= 60.0:
                    last_logged[key] = now
                    _incident.note_exception(exc)
                continue

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(_drain)
        try:
            yield {}
        finally:
            tasks.cancel_scope.cancel()


def build_server() -> MCPServer:

    arm_idle_clock()
    server = _StatusServer(
        name="essay-writer",
        title="Essay writer",
        instructions=house_instructions(),
        version=__version__,
        log_level="ERROR",
        lifespan=_status_lifespan,
    )
    _mount(server, DOORS, HANDLERS)
    return server


def build_vnext_server() -> Any:
    """Build the vNext 6-tool stateless writer MCP server."""
    return build_vnext_writer_server()


def build_vnext_review_server() -> Any:
    """Build the vNext 1-tool physically isolated reviewer MCP server."""
    return build_vnext_reviewer_server()


def build_review_server() -> MCPServer:
    """Reviewer seat. The writer server does not mount essay_review."""

    arm_idle_clock()
    server = _StatusServer(
        name="essay-reviewer",
        title="Essay reviewer",
        instructions=house_instructions(REVIEW_INSTRUCTIONS),
        version=__version__,
        log_level="ERROR",
        lifespan=_status_lifespan,
    )

    server.add_tool(
        mount_tool("essay_review", essay_review, mode="reviewer"),
        name="essay_review",
        description=(
            "Essay: essay_review (Confirm two-step, reviewer seat only). "
            "Records EQR PASS or FAIL for stage 6 or stage 9. "
            "The writer seat is refused. This tool does not draft the essay. "
            "When the finished Word file is already saved, the review opens that file "
            "and the Documents copy when one exists. "
            "The findings note is the place the tool returns, in the project folder, "
            "not the stage 10 folder. "
            "A pass with no findings note does not clear. "
            "Apply these independent-review rules. Follow every line.\n"
            + stage_settings("eqr")["rules"]
        ),
        structured_output=False,
    )
    return server


_FIRST_RUN_FLAGS = frozenset(
    {
        "--install-upload",
        "--attach-mcp",
        "--attach-antigravity",
        "--plugin-dir",
        "--copy-to-mac",
        "--remember-mac-dir",
        "--upload",
        "--dest",
        "--install-grok",
        "--no-install-grok",
        "--grok-sha256",
        "--upload-sha256",
    }
)


def first_run_request(args: list[str]) -> bool:
    """True when this process should install, attach MCP, or copy a deliverable.

    essay-writer --reviewer alone stays the reviewer server.
    """
    return any(token in _FIRST_RUN_FLAGS for token in args)


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--health"]:
        json.dump(essay_health(), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    if args == ["--check-update"]:
        from essay_writer.install.update import check_update

        payload = check_update()
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if (
        args[:1] == ["--update"]
        and set(args[1:]) <= {"--force", "--verify-signature"}
        and len(args[1:]) == len(set(args[1:]))
    ):
        from essay_writer.install.update import apply_update

        payload = apply_update(
            force="--force" in args[1:],
            verify_signature="--verify-signature" in args[1:],
        )
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args == ["--debug-export"]:
        payload = essay_debug_export()
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--debug-tail"]:
        if len(args) > 2:
            raise SystemExit("usage: essay-writer --debug-tail [SEQUENCE]")
        code = debug_tail(args[1] if len(args) == 2 else None)
        if code:
            raise SystemExit(code)
        return
    if args == ["--support-bundle"]:
        payload = support_bundle()
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args == ["--vnext"]:
        run_vnext_writer_stdio()
        return
    if args in (["--vnext", "--reviewer"], ["--reviewer", "--vnext"]):
        run_vnext_reviewer_stdio()
        return
    if args == ["--reviewer"]:
        build_review_server().run(transport="stdio")
        return
    if first_run_request(args):
        from essay_writer.install.first_run import main as first_run_main

        raise SystemExit(first_run_main(args))
    if args[:1] == ["--stage-launch"]:
        if len(args) != 2:
            raise SystemExit("usage: essay-writer --stage-launch STAGE")
        from essay_writer.stages.stage_launch import stage_launch

        try:
            payload = stage_launch(args[1])
        except KeyError:
            raise SystemExit(f"unknown stage {args[1]}") from None
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    if args[:1] == ["--read-photo"]:
        if len(args) != 2:
            raise SystemExit("usage: essay-writer --read-photo PATH")
        from essay_writer.brief.vision import prepare_photo

        payload = prepare_photo(Path(args[1]))
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--set-keys"]:
        from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, set_keys_via_mac_dialog

        usage = "usage: essay-writer --set-keys [--key openalex|unpaywall|consensus]"
        if len(args) == 1:
            only: str | None = None
        elif len(args) == 3 and args[1] == "--key" and args[2] in VALID_KEY_CHOICES:
            only = args[2]
        else:
            raise SystemExit(usage)
        payload = set_keys_via_mac_dialog(only=only)
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--clear-key"]:
        from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, clear_saved_key

        usage = "usage: essay-writer --clear-key openalex|unpaywall|consensus"
        if len(args) != 2 or args[1] not in VALID_KEY_CHOICES:
            sys.stderr.write(f"{usage}\n")
            raise SystemExit(2)
        payload = clear_saved_key(args[1])
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--test-keys"]:
        from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, test_saved_keys

        usage = "usage: essay-writer --test-keys [--key openalex|unpaywall|consensus]"
        if len(args) == 1:
            test_only: str | None = None
        elif len(args) == 3 and args[1] == "--key" and args[2] in VALID_KEY_CHOICES:
            test_only = args[2]
        else:
            sys.stderr.write(f"{usage}\n")
            raise SystemExit(2)
        payload = test_saved_keys(only=test_only)
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args:
        raise SystemExit(
            "usage: essay-writer [--health | --check-update | --update [--force] [--verify-signature] | "
            "--debug-export | --debug-tail [SEQUENCE] | --support-bundle | "
            "--reviewer | --vnext [--reviewer] | --stage-launch STAGE | "
            "--read-photo PATH | --set-keys [--key openalex|unpaywall|consensus] | "
            "--clear-key openalex|unpaywall|consensus | "
            "--test-keys [--key openalex|unpaywall|consensus] | "
            "--install-upload ZIP [--upload-sha256 SHA256] [--no-reviewer] "
            "[--install-grok] [--grok-sha256 SHA256] | "
            "--attach-mcp [--no-reviewer] [--install-grok] [--grok-sha256 SHA256] | "
            "--attach-antigravity [--plugin-dir FOLDER] [--no-reviewer] | "
            "--copy-to-mac PATH | --remember-mac-dir FOLDER]"
        )
    build_server().run(transport="stdio")


def tool_names() -> list[str]:
    return [door["tool"] for door in DOORS]


def call_local(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """In-process call. Essay Bot and Grok Build use this same handler map."""
    return invoke_tool(name, HANDLERS[name], arguments, mode="writer")
