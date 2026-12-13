"""Single stage launch and mid-office file-work runner for Grok Build.

Reads each stage row directly from ``essay_writer.stages.stage_llm.stage_settings``
(model, reasoning effort, rules, context window, and tracking paths) and
runs only validated local ``grok`` commands in a pseudo-terminal child.
"""

from __future__ import annotations

import os
import pty
import subprocess
from collections.abc import Callable
from typing import IO, Any

from essay_writer.install.host_env import RESIDUALS
from essay_writer.stages.stage_llm import RULES_SOURCE, stage_settings

SOURCE = RULES_SOURCE
REMOTE_CLOUD_BANNED = "remote-cloud-banned"

_REMOTE_FLAGS = frozenset(
    {
        "--cloud",
        "--remote",
        "--cloud-agent",
        "--remote-agent",
    }
)
_REMOTE_NAMES = frozenset(
    {
        "cloud-agent",
        "cloud_agent",
        "cloudagent",
        "remote-agent",
        "remote_agent",
    }
)
_VALUE_FLAGS = frozenset(
    {
        "--effort",
        "--mode",
        "--model",
        "--prompt",
        "--rules",
    }
)
_URL_FLAGS = frozenset(
    {
        "--endpoint",
        "-e",
    }
)
_VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh"})
_MID_ACTIVITY = {
    "annotated-bibliography": "gathering",
    "critical-review": "notes",
    "5": "drafting",
    "6": "work",
    "7": "work",
    "8": "work",
    "9": "work",
    "10": "work",
}


def _flag_name(token: str) -> str:
    return token.partition("=")[0]


def _url_token(token: str) -> bool:
    return token.startswith(("http://", "https://", "cursor.com/agents"))


def remote_cloud_argv(command: list[str]) -> bool:
    """True when an argv token would start a remote or cloud program.

    A URL inside a longer instruction is not a launch target. A remote flag,
    including an equals form such as --cloud-agent=true, is. So is a URL passed
    to --endpoint or -e. A model named cloud-agent is not a launch.
    """
    parts = [str(part).strip() for part in command]
    for index, part in enumerate(parts):
        flag = part.casefold()
        if not flag:
            continue
        name = _flag_name(flag)
        value = flag.partition("=")[2]
        previous = _flag_name(parts[index - 1].casefold()) if index else ""
        if name in _REMOTE_FLAGS or name.startswith(("--cloud", "--remote")):
            return True
        if name in _VALUE_FLAGS:
            continue
        if name in _URL_FLAGS:
            target = value
            if not target and index + 1 < len(parts):
                target = parts[index + 1].strip().casefold()
            if _url_token(target) or "://" in target:
                return True
            continue
        if " " in flag or "\n" in flag:
            continue
        if previous in _VALUE_FLAGS:
            continue
        if flag in _REMOTE_NAMES or _url_token(flag):
            return True
    return False


def valid_grok_argv(command: list[str]) -> bool:
    """True only when command is the exact 8-token Grok Build invocation."""
    argv = [str(part) for part in command]
    if len(argv) != 8:
        return False
    if argv[0] != "grok":
        return False
    if argv[1] != "--model" or not argv[2].strip() or argv[2].strip().startswith("-"):
        return False
    if argv[3] != "--effort" or argv[4].strip() not in _VALID_EFFORTS:
        return False
    if argv[5] != "--rules" or not argv[6].strip():
        return False
    if argv[7] != "--no-memory":
        return False
    return not remote_cloud_argv(argv)


def _refuse_fast(item: dict[str, Any]) -> None:
    if item.get("fast") is not False:
        raise RuntimeError("stage settings have fast on")
    model = str(item.get("model", ""))
    if "fast" in model.casefold():
        raise RuntimeError("stage settings name a fast model")


def _rules(
    item: dict[str, Any],
    saved_sources: list[str] | None = None,
    *,
    voice_ceiling: str | None = None,
) -> str:
    tracking = item["tracking_file"] if item["tracking_file"] else "none"
    following = item["next_stage"] if item["next_stage"] else "none"
    pointer = item["pointer_file"] if item["pointer_file"] else "none"
    sources_block = ""
    if saved_sources:
        sources_block = (
            "\nSaved sources (cite by source marker only; never type author-year text or reference lines):\n"
            + "\n".join(saved_sources)
            + "\n"
        )
    voice_block = f"\n{voice_ceiling}\n" if voice_ceiling else ""
    return (
        f"Stage {item['stage']}. Model {item['model']}. "
        f"Reasoning {item['reasoning']}. Fast is off. "
        f"Context window {item['context_window']}. "
        f"Apply the stage guidance as rules:\n{item['rules']}\n"
        f"{voice_block}"
        f"{sources_block}"
        f"Tracking file: {tracking}. Pointer: {pointer}. Next stage: {following}. "
        "When a phase on the mid-status tip sheet finishes, print one line: mid-phase: <name>."
    )


def _voice_ceiling_for_stage(stage: str) -> str:
    if stage not in {"5", "6", "7", "8"}:
        return ""
    from essay_writer.workspace.known_paths import RepoSaveRefused
    from essay_writer.workspace.voice_profile import (
        load_voice_profile,
        render_voice_ceiling_block,
    )

    try:
        profile = load_voice_profile()
    except (ValueError, RepoSaveRefused):
        return ""
    return render_voice_ceiling_block(profile, include_excerpts=False)


def stage_launch(
    stage: str,
    *,
    reviews: list[dict[str, Any]] | None = None,
    reopens: list[dict[str, Any]] | None = None,
    budget: int | None = None,
    version_line: str | None = None,
    essay_id: str | None = None,
) -> dict[str, Any]:
    """Grok command and stage settings for one stage.

    The rules on ``grok --rules`` carry the Basics checklist walk and, for
    early/mid stages, the plan revisit. ``--no-memory`` is always last.
    """
    del version_line
    item = stage_settings(stage)
    _refuse_fast(item)
    saved_sources: list[str] = []
    if essay_id and stage in {"5", "6", "7", "8", "9"}:
        from essay_writer.research.saved_sources import writer_sources_lines

        saved_sources = writer_sources_lines(essay_id)
    voice_ceiling = _voice_ceiling_for_stage(stage) or None
    command = [
        "grok",
        "--model",
        str(item["model"]),
        "--effort",
        str(item["reasoning"]),
        "--rules",
        _rules(item, saved_sources or None, voice_ceiling=voice_ceiling),
        "--no-memory",
    ]
    launch: dict[str, Any] = {
        "ok": True,
        "stage": stage,
        "source": SOURCE,
        "settings": item,
        "command": command,
        "context_residual_id": "context-flag",
        "context_residual": RESIDUALS["context-flag"],
    }
    if saved_sources:
        launch["saved_sources"] = saved_sources
    if stage == "5":
        from essay_writer.word.draft_length import fit_critical_reviews

        window = item["context_window"] if budget is None else budget
        launch["context_fit"] = fit_critical_reviews(reviews, reopens=reopens, budget=window)
    from essay_writer.diagnostics.build_status import attach_launch_status

    attach_launch_status(launch, stage)
    return launch


def open_mid_child(argv: list[str]) -> tuple[subprocess.Popen[bytes], IO[bytes]]:
    """Start argv with a terminal on stdin and stdout, and a pipe on stderr.

    The caller reads the returned stream for mid-phase lines. On OSError the
    terminal is closed and the error is re-raised without falling back to a
    closed stdin.
    """
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=slave,
            stdout=slave,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
            shell=False,
        )
    except Exception:
        os.close(master)
        os.close(slave)
        raise
    os.close(slave)
    existing = proc.stdout
    stream: IO[bytes]
    if existing is None:
        stream = os.fdopen(master, "rb", buffering=0)
    else:
        os.close(master)
        stream = existing
    return proc, stream


def spawn_grok(
    command: list[str],
    *,
    launch: Callable[[list[str]], tuple[Any, Any]] | None = None,
) -> dict[str, Any]:
    """Start the local Grok Build CLI with a pseudo-terminal stdio child."""
    from essay_writer.install.setup import grokbuild_binary

    argv = [str(part) for part in command]
    if not valid_grok_argv(argv):
        return {"started": False, "reason": "not-grok-build", "command": argv}
    binary = grokbuild_binary()
    if not binary:
        return {"started": False, "reason": "grok-cli-missing", "command": argv}
    opener = open_mid_child if launch is None else launch
    try:
        proc, stream = opener([binary, *argv[1:]])
    except OSError:
        return {"started": False, "reason": "grok-cli-missing", "command": argv}
    return {
        "started": True,
        "reason": "",
        "pid": proc.pid,
        "command": argv,
        "stdout": stream,
        "proc": proc,
    }


def _resolved_launch(
    stage: str,
    launch: dict[str, Any] | None,
) -> tuple[list[str], Any, str, str | None]:
    """Local Grok Build command for this stage, or a refusal reason when disallowed."""
    if launch is None:
        host = stage_launch(stage)
        return [str(part) for part in host["command"]], host.get("settings"), "grok", None
    raw_cmd = launch.get("command") if isinstance(launch, dict) else None
    command = [str(part) for part in raw_cmd] if isinstance(raw_cmd, list) else []
    settings = launch.get("settings") if isinstance(launch, dict) else None
    if valid_grok_argv(command):
        return command, settings, "grok", None
    reason = REMOTE_CLOUD_BANNED if remote_cloud_argv(command) else "not-grok-build"
    return command, settings, "", reason


def start_stage_mid(
    essay_id: str,
    stage: str,
    launch: dict[str, Any] | None = None,
    *,
    spawn: Callable[[list[str]], dict[str, Any]] | None = None,
    report: Callable[[str, str], list[str]] | None = None,
) -> dict[str, Any]:
    """Start the Grok Build file-work job for one stage. Arm only when it starts."""
    from essay_writer.diagnostics.build_status import (
        HEARTBEAT_SECONDS,
        begin_mid_build,
        bind_job,
        follow_mid_process,
        live_mid_job,
        register_mid_process,
        signal_phase,
        spawn_exit_status,
    )
    from essay_writer.diagnostics.debug_log import note_mid_office

    activity = _MID_ACTIVITY.get(stage)
    if activity is None:
        return {
            "ok": True,
            "stage": stage,
            "runner": "",
            "command": [],
            "settings": None,
            "started": False,
            "reason": "no-mid-stage",
            "status": [],
            "heartbeat_seconds": HEARTBEAT_SECONDS,
            "shell": "",
        }
    command, settings, shell, refusal = _resolved_launch(stage, launch)
    if refusal is not None:
        return {
            "ok": False,
            "stage": stage,
            "runner": "",
            "command": command,
            "settings": settings,
            "started": False,
            "reason": refusal,
            "status": [],
            "heartbeat_seconds": HEARTBEAT_SECONDS,
            "shell": "",
        }
    live = live_mid_job(essay_id)
    if live is not None:
        return {
            "ok": True,
            "stage": stage,
            "runner": "",
            "command": command,
            "settings": settings,
            "started": False,
            "reason": "file-work-live",
            "status": [],
            "heartbeat_seconds": HEARTBEAT_SECONDS,
            "shell": str(live.get("shell") or ""),
            "live": True,
        }
    spawn_fn = spawn_grok if spawn is None else spawn
    report_fn = signal_phase if report is None else report
    spawned = spawn_fn(command)
    runner = "grok-build"
    status: list[str] = []
    if spawned.get("started"):
        register_mid_process(essay_id, spawned.get("proc"))
        status = begin_mid_build(essay_id, activity)
        bind_job(essay_id, pid=spawned.get("pid"), stage=stage, shell=shell)
        note_mid_office("start", essay_id, "Build", stage=stage)
        stream = spawned.get("stdout")
        if stream is not None:
            follow_mid_process(
                essay_id,
                stream,
                report=report_fn,
                proc=spawned.get("proc"),
                shell=shell,
            )
    elif spawned.get("reason"):
        status = spawn_exit_status(essay_id, str(spawned.get("reason") or ""))
    return {
        "ok": True,
        "stage": stage,
        "runner": runner,
        "command": command,
        "settings": settings,
        "started": bool(spawned.get("started")),
        "reason": spawned.get("reason", ""),
        "status": status,
        "heartbeat_seconds": HEARTBEAT_SECONDS,
        "shell": shell,
    }
