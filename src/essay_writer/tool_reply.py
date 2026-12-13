"""Single MCP tool reply envelope, curtain filter, speech shaper, and mount layer.

Every mounted MCP tool runs through this module in either ``writer`` mode
(all doors on ``build_server()``, including ``essay_intake`` with image
attachment layered outside the shaped dict) or ``reviewer`` mode
(``essay_review`` on ``build_review_server()``).

Every refusal leaving the MCP boundary carries a non-empty plain-English
``next`` sentence. ``student_voice.speak()`` remains free of stage selection.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from essay_writer.prompt_loader import text as prompt_text
from essay_writer.stages.next_step import (
    confirm_in_speech,
    may_speak_confirm,
    mid_run_wait_next,
    rewrite_essay_stage_next,
    rewritten_stage_next,
    sanitize_progress_line,
    upload_reconcile_next,
    wait_fallback,
)
from essay_writer.student_voice import say, speak
from essay_writer.workspace.durable import RepoSaveRefused, replace_text
from essay_writer.workspace.paths import ESSAY_ID, SEQUENCE_ID, workspace_root
from essay_writer.workspace.state import refusal_for_damage

ToolMode = Literal["writer", "reviewer"]

__all__ = [
    "EQR_FIRST_RUN_SPEECH",
    "REFUSAL_NEXT_FALLBACK",
    "ToolMode",
    "attach_eqr_first_run_speech",
    "attach_standing_heading",
    "ensure_refusal_next",
    "hide_curtain",
    "invoke_tool",
    "may_speak_confirm",
    "mid_run_wait_next",
    "mount_tool",
    "rewrite_essay_stage_next",
    "sanitize_progress_line",
    "shape_reviewer_reply",
    "shape_student_reply",
    "shape_writer_reply",
    "standing_heading_label",
    "upload_reconcile_next",
    "wait_fallback",
]

# First time the writer path needs independent review before Word. Spoken once per workspace.
EQR_FIRST_RUN_SPEECH = prompt_text("chat/chat.md", "eqr_first_run_speech")

REFUSAL_NEXT_FALLBACK = "Fix what was refused above, then try this step again."

_CURTAIN = re.compile(
    r"cli-prompt|agent-cli\.log|5-draft-scratch|status\S{0,40}\.txt|launching\s+cursor\s+cli|"
    r"\bcursor\s+cli\b|\bagent\s+--model\b|--model\b|\bmid_office_launch\b|"
    r"(?-i:\b(?:Researcher|(?<!Essay )Writer|Reviewer)\b)|\bEQR\b|\b(?:mid|front)[ -]office\b|"
    r"(?:Essay-writer|uploads|tracking|sequences)/",
    re.IGNORECASE,
)
_CURTAIN_FALLBACK = "I am still with you on this step. The next choice is in this chat."

# Standing chat heading. Sequence id alone. There is no host call that renames
# the Grok chat or the agent, so front office posts this line from the reply field.
_PREFIXED_SEQUENCE = re.compile(r"^(?P<module>[A-Za-z0-9]+)\s*[·•]\s*(?P<sequence>\S+?)\s*$")
_HEADING_SKIP = frozenset(
    {
        "essay_debug_wipe",
        "essay_health",
        "essay_setup",
        "essay_projects",
        "essay_project_archive",
        "essay_project_unarchive",
        "essay_project_delete",
        "essay_files_sort",
        "essay_intake",
        "essay_voice_profile",
    }
)
_LAST_STANDING_HEADING: dict[str, str] = {}
_HEADING_LOCK = threading.Lock()
_MAX_STANDING_HEADING_KEYS = 256


def _eqr_first_run_marker_path() -> Path | None:
    root = workspace_root() / "Essay-writer"
    if not root.is_dir() and not os.environ.get("ESSAY_WRITER_ROOT"):
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
    return root / ".eqr-first-run.json"


def _eqr_first_run_seen() -> bool:
    path = _eqr_first_run_marker_path()
    if path is None or path.is_symlink() or not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(data, dict) and data.get("spoken") is True


def _mark_eqr_first_run_seen() -> None:
    path = _eqr_first_run_marker_path()
    if path is None or path.is_symlink():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_text(path, json.dumps({"spoken": True}, indent=2) + "\n")
    except (OSError, RepoSaveRefused):
        return


def _take_eqr_first_run_intro() -> str | None:
    if _eqr_first_run_seen():
        return None
    _mark_eqr_first_run_seen()
    return EQR_FIRST_RUN_SPEECH


def attach_eqr_first_run_speech(body: dict[str, Any]) -> dict[str, Any]:
    """Mark the one-time independent review path line on the writer Word door."""
    stage = body.get("stage")
    if stage not in {"6", "9"} or body.get("eqr") == "PASS":
        return body
    intro = _take_eqr_first_run_intro()
    if intro:
        body["eqr_first_run_line"] = intro
    return body


def hide_curtain(text: str) -> str:
    """Student speech is what happened and what is next. Not the machinery."""
    if not isinstance(text, str) or not text:
        return text
    if _CURTAIN.search(text):
        return _CURTAIN_FALLBACK
    return text


def _hide_reply(body: dict[str, Any]) -> dict[str, Any]:
    """Drop the launch payload and any curtain echo from speech fields."""
    intro = body.pop("eqr_first_run_line", None)
    body.pop("mid_office_launch", None)
    for key in ("next", "chat", "reason", "confirm_line", "roll_forward_next"):
        value = body.get(key)
        if isinstance(value, str):
            body[key] = hide_curtain(value)
    status = body.get("status")
    if isinstance(status, list):
        body["status"] = [hide_curtain(line) if isinstance(line, str) else line for line in status]
    questions = body.get("questions")
    if isinstance(questions, list):
        body["questions"] = [
            hide_curtain(line) if isinstance(line, str) else line for line in questions
        ]
    card = body.get("card")
    if isinstance(card, dict) and isinstance(card.get("text"), str):
        updated_card = dict(card)
        updated_card["text"] = hide_curtain(card["text"])
        body["card"] = updated_card
    encourage = body.get("encourage")
    if isinstance(encourage, dict):
        updated_encourage = dict(encourage)
        if isinstance(updated_encourage.get("speech"), str):
            updated_encourage["speech"] = hide_curtain(updated_encourage["speech"])
        ask = updated_encourage.get("ask")
        if isinstance(ask, dict) and isinstance(ask.get("speech"), str):
            updated_ask = dict(ask)
            updated_ask["speech"] = hide_curtain(ask["speech"])
            updated_encourage["ask"] = updated_ask
        body["encourage"] = updated_encourage
    rows = body.get("rows")
    if isinstance(rows, list):
        cleaned_rows: list[Any] = []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("next"), str):
                updated_row = dict(row)
                updated_row["next"] = hide_curtain(row["next"])
                cleaned_rows.append(updated_row)
            else:
                cleaned_rows.append(row)
        body["rows"] = cleaned_rows
    if isinstance(intro, str) and intro.strip():
        tail = body.get("next")
        if isinstance(tail, str) and tail.strip():
            body["next"] = say(f"{intro} {tail}")
        else:
            body["next"] = say(intro)
    return body


def ensure_refusal_next(body: dict[str, Any]) -> dict[str, Any]:
    """Ensure every refusal leaving the MCP boundary has a plain-English next sentence."""
    if body.get("ok") is not False:
        return body
    current = body.get("next")
    if isinstance(current, str) and current.strip():
        return body
    reason = body.get("reason")
    if isinstance(reason, str) and " " in reason.strip():
        cleaned = hide_curtain(say(reason.strip()))
        if cleaned.strip():
            body["next"] = cleaned
            return body
    body["next"] = REFUSAL_NEXT_FALLBACK
    return body


def standing_heading_label(value: object, module: str | None = None) -> str | None:
    """Sequence id alone. A module prefix is dropped when the id already starts with it."""
    from essay_writer.workspace.projects import parse_sequence_id, sequence_id

    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    prefixed = _PREFIXED_SEQUENCE.fullmatch(cleaned)
    if prefixed:
        cleaned = prefixed.group("sequence").strip()
    parsed = parse_sequence_id(cleaned)
    if parsed is None:
        return None
    label = sequence_id(parsed[0], parsed[1])
    named = module.strip() if isinstance(module, str) else ""
    if named and label.casefold().startswith(named.casefold()):
        return label
    return label


def _heading_phase(arguments: dict[str, Any], body: dict[str, Any]) -> str:
    phase = arguments.get("step")
    if not isinstance(phase, str) or not phase.strip():
        phase = body.get("step")
    if not isinstance(phase, str):
        return ""
    return phase.strip()


def _heading_module(arguments: dict[str, Any], body: dict[str, Any]) -> str | None:
    for source in (body, arguments):
        module = source.get("module")
        if isinstance(module, str) and module.strip():
            return module.strip()
    return None


def _active_sequence_label(arguments: dict[str, Any], body: dict[str, Any]) -> str | None:
    module = _heading_module(arguments, body)
    candidates: list[object] = [
        arguments.get("essay_id"),
        arguments.get("version"),
        body.get("version_id"),
        body.get("essay_id"),
    ]
    card = body.get("card")
    if isinstance(card, dict):
        candidates.append(card.get("essay_id"))
    for item in candidates:
        label = standing_heading_label(item, module=module)
        if label:
            return label
    return None


def _heading_workspace_key() -> str:
    return str(workspace_root())


def attach_standing_heading(
    body: dict[str, Any],
    *,
    tool: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Set heading to the sequence id at open, after stage Confirm, and on a switch.

    Later turns of the same essay omit the field so the line is not dumped every turn.
    """
    if body.get("ok") is False or tool in _HEADING_SKIP:
        return body
    phase = _heading_phase(arguments, body)
    stored = body.get("stored") is True
    if tool == "essay_version_new" and not (phase == "save" and stored):
        return body
    label = _active_sequence_label(arguments, body)
    if label is None:
        return body
    key = _heading_workspace_key()
    opened = tool == "essay_version_new" and phase == "save" and stored
    after_confirm = tool == "essay_stage" and phase == "save" and stored
    with _HEADING_LOCK:
        previous = _LAST_STANDING_HEADING.get(key)
        if opened or after_confirm or previous != label:
            body["heading"] = label
            _LAST_STANDING_HEADING.pop(key, None)
            _LAST_STANDING_HEADING[key] = label
            while len(_LAST_STANDING_HEADING) > _MAX_STANDING_HEADING_KEYS:
                oldest = next(iter(_LAST_STANDING_HEADING))
                del _LAST_STANDING_HEADING[oldest]
    return body


def _store_other_door_next(body: dict[str, Any], *, mid_started: bool) -> None:
    """Doors other than essay_stage still store their own next sentence here."""
    sentence = rewritten_stage_next(body, mid_started=mid_started)
    if sentence is None:
        return
    body["next"] = sentence


def shape_student_reply(
    body: dict[str, Any],
    *,
    tool: str,
    mid_started: bool,
    status_lines: list[str],
) -> dict[str, Any]:
    """Drop operator Confirm rules from speech. Keep the card on the reply."""
    if body.get("ok") is False:
        return body
    stage = body.get("stage") if isinstance(body.get("stage"), str) else None
    if tool == "essay_stage" and not stage:
        stage = None
    allow_confirm = may_speak_confirm(body, mid_started=mid_started)

    filtered: list[str] = []
    for line in status_lines:
        cleaned = sanitize_progress_line(line, allow_confirm=allow_confirm, stage=stage)
        if cleaned:
            filtered.append(cleaned)
    if filtered:
        body["status"] = filtered
    elif "status" in body:
        body["status"] = []

    if tool == "essay_stage":
        rewrite_essay_stage_next(body, mid_started=mid_started)
    else:
        _store_other_door_next(body, mid_started=mid_started)

    for key in ("chat", "reason"):
        value = body.get(key)
        if isinstance(value, str):
            if not allow_confirm and confirm_in_speech(value):
                continue
            body[key] = sanitize_progress_line(value, allow_confirm=allow_confirm, stage=stage)
    from essay_writer.stages.follow_up import append_encourage_speech

    return append_encourage_speech(body)


def shape_writer_reply(
    body: dict[str, Any],
    *,
    tool: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Shape a writer-seat tool reply: speak, status/idle, progress, curtain, refusal next, heading."""
    from essay_writer.diagnostics.build_status import reply_status, take_idle

    spoken = speak(body)
    mid_started = spoken.get("mid_started") is True
    lines = reply_status(tool, arguments, spoken)
    found = spoken.get("essay_id")
    raw_essay_id = found if isinstance(found, str) and found.strip() else arguments.get("essay_id")
    essay_id = raw_essay_id.strip() if isinstance(raw_essay_id, str) else ""
    if not (ESSAY_ID.fullmatch(essay_id) or SEQUENCE_ID.fullmatch(essay_id)):
        essay_id = ""
    if essay_id:
        for line in take_idle(essay_id):
            if line not in lines:
                lines.append(line)
    spoken = shape_student_reply(
        spoken,
        tool=tool,
        mid_started=mid_started,
        status_lines=lines,
    )
    spoken.pop("mid_phases", None)
    spoken.pop("mid_started", None)
    if (
        spoken.get("ok") is not False
        and spoken.get("status")
        and not isinstance(spoken.get("next"), str)
    ):
        spoken["next"] = wait_fallback()
    hidden = _hide_reply(spoken)
    guarded = ensure_refusal_next(hidden)
    return attach_standing_heading(guarded, tool=tool, arguments=arguments)


def shape_reviewer_reply(body: dict[str, Any]) -> dict[str, Any]:
    """Shape a reviewer-seat tool reply: speak, curtain, and defensive refusal next only."""
    spoken = speak(body)
    hidden = _hide_reply(spoken)
    return ensure_refusal_next(hidden)


def _layer_intake_image(body: dict[str, Any], shown: object) -> Any:
    if not isinstance(shown, str) or not shown:
        return body
    from mcp.server.mcpserver.utilities.types import Image

    media = body.get("media_type")
    image_format = media.split("/", 1)[1] if isinstance(media, str) and "/" in media else None
    return [body, Image(path=shown, format=image_format)]


def invoke_tool(
    name: str,
    handler: Callable[..., Any],
    arguments: dict[str, Any],
    *,
    mode: ToolMode = "writer",
    attach_image: bool = False,
) -> Any:
    """Invoke one tool handler with tracing, damage-refusal, and mode-appropriate reply shaping."""
    from essay_writer.diagnostics.debug_log import note_call
    from essay_writer.diagnostics.incident import call_frame, note, note_exception

    with call_frame(name, arguments):
        try:
            result = handler(**arguments)
        except Exception as exc:
            refused = refusal_for_damage(exc)
            if refused is None:
                note_call(name, arguments, error=exc)
                note_exception(exc)
                raise
            result = refused
        note_call(name, arguments, result=result)
        if isinstance(result, dict) and isinstance(result.get("refused"), str):
            note(result["refused"], severity="error", disposition="refuse")
    if not isinstance(result, dict):
        return result
    shown = result.pop("show_image", None) if attach_image else None
    if mode == "reviewer":
        shaped = shape_reviewer_reply(result)
    else:
        shaped = shape_writer_reply(result, tool=name, arguments=arguments)
    if attach_image:
        return _layer_intake_image(shaped, shown)
    return shaped


def mount_tool(
    tool: str,
    handler: Callable[..., Any],
    *,
    mode: ToolMode = "writer",
    attach_image: bool = False,
) -> Callable[..., Any]:
    """Wrap one tool handler for MCP mounting while keeping its typed signature."""
    sig = inspect.signature(handler)

    @functools.wraps(handler)
    def mounted(*args: Any, **kwargs: Any) -> Any:
        """Live MCP speech. Same door, with status, next, and no launch payload."""
        if args:
            bound = sig.bind(*args, **kwargs)
            arguments = dict(bound.arguments)
        else:
            arguments = dict(kwargs)
        return invoke_tool(
            tool,
            handler,
            arguments,
            mode=mode,
            attach_image=attach_image,
        )

    return mounted
