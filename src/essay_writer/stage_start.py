"""Single file-work launch through Grok Build.

stage_command.stage_launch puts model, effort, rules, and --no-memory on
the grok command. Any legacy setup record reads that same command and
does not start an agent CLI.

Only the local Grok Build command is started. Remote, cloud, and agent
commands are refused and not started. The chat says the door reply and the status sentences.
It does not run essay.search, and it does not start a shell, as the annotated
bibliography research runner. essay.search stays the one look-up on
essay_writer.server.HANDLERS.
"""

from __future__ import annotations

from typing import Any

from essay_writer.assignment_gate import assignment_requirements as _requirements
from essay_writer.pack_backup import essay_pack_restore as restore_pack  # noqa: F401


def unified_grok_2(version_line: str | None) -> bool:
    """True when the version line is the unified 2.x build."""
    if not version_line:
        return False
    text = " ".join(version_line.split()).casefold()
    return "grok 2." in text and "[unified]" in text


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


def start_4a_research(
    essay_id: str,
    launch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Annotated bibliography research runner. Starts only the local Grok Build command.

    A disallowed or remote command is refused and is not started. Status is the
    shared tip sheet: a start line only when this process starts, a mid tip when
    it prints a phase, and one calm still-working line if it stays silent for
    about five minutes. No watch card.
    """
    return start_stage_mid(essay_id, "annotated-bibliography", launch=launch)


def report_phase(essay_id: str, kind: str) -> list[str]:
    """Forward a finished phase to the shared tip sheet."""
    from essay_writer.build_status import signal_phase

    return signal_phase(essay_id, kind)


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


def _resolved_launch(
    stage: str,
    launch: dict[str, Any] | None,
) -> tuple[list[str], Any, str, str | None]:
    """Local Grok Build command for this stage, or a refusal reason when disallowed."""
    from essay_writer.stage_command import valid_grok_argv

    if launch is None:
        host = stage_host_launch(stage)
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
) -> dict[str, Any]:
    """Start the Grok Build file-work job for one stage. Arm only when it starts.

    Stdout is read for mid-phase lines. A failed start does not open a session.
    """
    from essay_writer.build_status import (
        HEARTBEAT_SECONDS,
        begin_mid_build,
        bind_job,
        follow_mid_process,
        live_mid_job,
        spawn_exit_status,
    )
    from essay_writer.debug_log import note_mid_office
    from essay_writer.stage_command import report_phase as grok_report
    from essay_writer.stage_command import spawn_grok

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
    spawned = spawn_grok(command)
    runner = "grok-build"
    status: list[str] = []
    if spawned.get("started"):
        status = begin_mid_build(essay_id, activity)
        bind_job(essay_id, pid=spawned.get("pid"), stage=stage, shell=shell)
        note_mid_office("start", essay_id, "Build", stage=stage)
        stream = spawned.get("stdout")
        if stream is not None:
            follow_mid_process(
                essay_id,
                stream,
                report=grok_report,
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


def eqr_pass_unlock(essay_id: str) -> dict[str, Any]:
    """Submit-file pass. Grok Build calls this same function."""
    from essay_writer.specialists.reviewer import submit_pass_unlocked

    return submit_pass_unlocked(essay_id)


def top_band_mark(essay_id: str, text: str) -> dict[str, Any]:
    """Top-band table rows. Grok Build calls this same function."""
    from essay_writer.specialists.reviewer import mark_top_band_rows

    return mark_top_band_rows(essay_id, text)


def opened_word_gate(essay_id: str, text: str) -> dict[str, Any] | None:
    """Requirement list on the opened Word file. Grok Build calls this same function."""
    from essay_writer.specialists.reviewer import opened_word_gate as _gate

    return _gate(essay_id, text)


def rewrite_vs_opened_word(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Rewrite and independent review length pressure against the opened Word file.

    Grok Build calls this same function.
    """
    from essay_writer.rewrite_baseline import rewrite_vs_opened_word as _gate

    return _gate(*args, **kwargs)


def stage_host_launch(
    stage: str,
    *,
    reviews: list[dict[str, Any]] | None = None,
    reopens: list[dict[str, Any]] | None = None,
    budget: int | None = None,
    essay_id: str | None = None,
) -> dict[str, Any]:
    """Grok Build command from stage_command.stage_launch for one Grok Build job."""
    from essay_writer.stage_command import stage_launch

    return stage_launch(stage, reviews=reviews, reopens=reopens, budget=budget, essay_id=essay_id)


def assignment_requirements(essay_id: str) -> dict[str, Any]:
    """Requirement list from the brief and mark scheme. Same record as the product doors."""

    return _requirements(essay_id)
