"""Opt-in operator run-log export, wipe, support bundle, and call tracing.

Sits above ``diagnostics/redaction.py``, ``diagnostics/operator_event.py``, and
``diagnostics/vnext_health.py`` with strictly downward dependencies.
"""

from __future__ import annotations

import functools
import inspect
import re
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import log_io, operator_event
from essay_writer.diagnostics import vnext_health as diagnostics_health
from essay_writer.diagnostics.debug_export import CHAT_PASTE_CEILING as CHAT_PASTE_CEILING
from essay_writer.diagnostics.debug_export import FERRY_FILENAME as FERRY_FILENAME
from essay_writer.diagnostics.debug_export import SNAPSHOT_FILENAME as SNAPSHOT_FILENAME
from essay_writer.diagnostics.debug_export import ferry_manifest as _ferry_manifest
from essay_writer.diagnostics.debug_export import health_land_snapshot as _health_land_snapshot
from essay_writer.diagnostics.debug_export import zip_matches as _zip_matches
from essay_writer.diagnostics.log_io import read_bytes_nofollow
from essay_writer.diagnostics.redaction import (
    DEBUG_WIPE_TOOL,
    FERRY_ZIP_TIP,
    LOG_FILENAME,
    LOG_ROTATED_FILENAME,
    ML_EVENTS_FILENAME,
    ML_EVENTS_ROTATED_FILENAME,
    OPERATOR_LOG_FILENAMES,
    debug_enabled,
    debug_log_path,
    ferry_tip_sha,
    ml_events_path,
    redact_bytes,
)
from essay_writer.diagnostics.redaction import scrub as scrub
from essay_writer.student_voice import speak
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    is_link,
    path_has_symlink_from,
    relative,
    workspace_root,
)

EXPORT_FILENAME = "debug.zip"
EMPTY_EXPORT_REASON = "Nothing to export. The run logs are not on disk."
INCOMPLETE_EXPORT_REASON = "The export was incomplete. The zip was not kept."
COLLIDING_EXPORT_REASON = "The export names collided. The zip was not kept."

_DEBUG_WIPE_SPEECH = re.compile(
    r"^(?:please\s+)?(?:"
    r"delete\s+(?:the\s+)?(?:debug\s+)?logs?"
    r"|clear\s+(?:the\s+)?(?:debug\s+)?(?:run\s+)?logs?"
    r"|wipe\s+(?:the\s+)?(?:debug\s+)?(?:run\s+)?logs?"
    r"|clear\s+(?:the\s+)?debug\s+log"
    r"|delete\s+(?:the\s+)?debug\s+log"
    r"|wipe\s+(?:the\s+)?debug\s+log"
    r")\s*[.!]?$",
    re.IGNORECASE,
)


def _sequence_operator_log_paths() -> list[Path]:
    root = workspace_root()
    essay_root = root / SETUP_DIRNAME
    if is_link(essay_root) or not essay_root.is_dir():
        return []
    found: list[Path] = []
    for name in OPERATOR_LOG_FILENAMES:
        for path in essay_root.rglob(name):
            if path_has_symlink_from(path, essay_root):
                continue
            if path.is_file():
                found.append(path)
    return found


def operator_log_paths() -> tuple[Path, ...]:
    """App-folder operator logs FO wipe clears together (global and per-sequence)."""
    seen: set[Path] = set()
    ordered: list[Path] = []
    app = (
        debug_log_path(),
        debug_log_path().with_name(LOG_ROTATED_FILENAME),
        ml_events_path(),
        ml_events_path().with_name(ML_EVENTS_ROTATED_FILENAME),
    )
    for path in (*app, *_sequence_operator_log_paths()):
        if is_link(path):
            continue
        key = path.resolve()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(path)
    return tuple(ordered)


def _export_archive_name(path: Path) -> str:
    if path.parent.resolve() == workspace_root().resolve():
        return path.name
    return relative(path)


def wipe_operator_log_files() -> dict[str, bool]:
    """Remove operator log files when present. Idempotent when a file is missing."""
    removed: dict[str, bool] = {LOG_FILENAME: False, ML_EVENTS_FILENAME: False}
    live_name = {
        LOG_FILENAME: LOG_FILENAME,
        LOG_ROTATED_FILENAME: LOG_FILENAME,
        ML_EVENTS_FILENAME: ML_EVENTS_FILENAME,
        ML_EVENTS_ROTATED_FILENAME: ML_EVENTS_FILENAME,
    }
    by_folder: dict[Path, list[Path]] = {}
    for path in operator_log_paths():
        by_folder.setdefault(path.parent, []).append(path)
    for folder, paths in by_folder.items():
        try:
            unlinked = log_io.locked_wipe_files(
                folder / operator_event.OPERATOR_LOG_LOCK,
                paths,
            )
        except (OSError, RepoSaveRefused):
            continue
        for path in unlinked:
            key = live_name.get(path.name)
            if key is not None:
                removed[key] = True
    return removed


def debug_log_wipe_speech(text: str) -> bool:
    """True when operator speech clearly means wipe the app-folder run log."""
    if not isinstance(text, str) or not text.strip():
        return False
    token = re.sub(r"\s+", " ", text).strip().strip(" .!\"'`")
    return bool(_DEBUG_WIPE_SPEECH.fullmatch(token))


def _write_debug_zip(path: Path, members: list[tuple[str, bytes]]) -> None:
    """Deflate every member whole. Callers verify the archive against these bytes."""
    diagnostics_incident.write_private_zip(path, members, compression=zipfile.ZIP_DEFLATED)


def essay_debug_export() -> dict[str, Any]:
    """Pack operator logs that are already on disk into one debug.zip."""
    members: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for path in operator_log_paths():
        if is_link(path):
            return refuse(
                "debug-export",
                "The export could not be written.",
                next="Ask me to export the log again.",
            )
        if not path.is_file():
            continue
        name = _export_archive_name(path)
        if name in seen:
            return refuse(
                "debug-export",
                COLLIDING_EXPORT_REASON,
                next="Remove duplicate log files before asking to export the log again.",
            )
        seen.add(name)
        try:
            payload = redact_bytes(read_bytes_nofollow(path))
        except OSError:
            return refuse(
                "debug-export",
                "The export could not be written.",
                next="Ask me to export the log again.",
            )
        members.append((name, payload))
    snapshot = _health_land_snapshot()
    if snapshot:
        if SNAPSHOT_FILENAME in seen:
            return refuse(
                "debug-export",
                COLLIDING_EXPORT_REASON,
                next="Remove duplicate log files before asking to export the log again.",
            )
        members.append((SNAPSHOT_FILENAME, redact_bytes(snapshot)))
    if not members:
        return refuse(
            "debug-export",
            EMPTY_EXPORT_REASON,
            next="Run a step with debug logging enabled first, then ask to export the log again.",
        )
    ferry, essay_ids, pack_paths = _ferry_manifest(members)
    if FERRY_FILENAME in {name for name, _payload in members}:
        return refuse(
            "debug-export",
            COLLIDING_EXPORT_REASON,
            next="Remove duplicate log files before asking to export the log again.",
        )
    members.append((FERRY_FILENAME, redact_bytes(ferry)))
    dest = debug_log_path().parent / EXPORT_FILENAME
    try:
        _write_debug_zip(dest, members)
    except (OSError, RepoSaveRefused):
        return refuse(
            "debug-export",
            "The export could not be written.",
            next="Ask me to export the log again.",
        )
    if not _zip_matches(dest, members):
        try:
            if dest.is_file():
                dest.unlink()
        except OSError:
            pass
        return refuse(
            "debug-export",
            INCOMPLETE_EXPORT_REASON,
            next="Ask me to export the log again.",
        )
    return speak(
        {
            "ok": True,
            "wrote": True,
            "name": EXPORT_FILENAME,
            "path": relative(dest),
            "entries": [name for name, _payload in members],
            "complete": True,
            "ferry": "zip",
            "paste": False,
            "sliced": False,
            "essay_ids": essay_ids,
            "pack_paths": pack_paths,
            "member_bytes": {name: len(payload) for name, payload in members},
            "ferry_tip": FERRY_ZIP_TIP,
            "ferry_tip_sha": ferry_tip_sha(),
            "next": "Exported the run logs.",
        }
    )


def essay_debug_wipe(speech: str | None = None) -> dict[str, Any]:
    """Wipe app-folder operator logs when speech matches. One path for every shell."""
    if not debug_log_wipe_speech(speech or ""):
        if not isinstance(speech, str) or not speech.strip():
            return refuse(
                "debug-wipe",
                "Say what you want cleared, such as delete the logs or clear debug log.",
                next="Ask again with delete the logs, or clear debug log.",
            )
        return refuse(
            "debug-wipe",
            "That request does not clear the run log.",
            next="Ask again with delete the logs, or clear debug log.",
        )

    removed = wipe_operator_log_files()
    cleared_incident = diagnostics_incident.wipe_incident_files()
    cleared = any(removed.values()) or cleared_incident
    left = (
        diagnostics_incident.incident_path().is_file()
        or diagnostics_incident.rotated_path().is_file()
    )
    if left:
        next_line = "The incident record is still there. Ask me to clear the logs again."
    elif cleared:
        next_line = "Cleared the run logs."
    else:
        next_line = "The run logs were already empty."
    return speak(
        {
            "ok": True,
            "wrote": cleared,
            "cleared": cleared,
            "cleared_debug": removed[LOG_FILENAME],
            "cleared_ml_events": removed[ML_EVENTS_FILENAME],
            "cleared_incident": cleared_incident,
            "next": next_line,
        }
    )


def support_bundle() -> dict[str, Any]:
    """Write support.zip in the app folder. A failure does not raise."""
    try:
        redacted = [
            (name, redact_bytes(payload))
            for name, payload in diagnostics_incident.locked_incident_files()
        ]
        entries = diagnostics_incident.pack_support_zip(
            diagnostics_incident.incident_path().parent / diagnostics_incident.BUNDLE_NAME,
            redacted,
            [],
            doors=[
                door["tool"]
                for door in diagnostics_health.VNEXT_HEALTH_DOORS
                if isinstance(door.get("tool"), str)
            ],
        )
    except Exception:
        return speak(
            {
                "ok": False,
                "wrote": False,
                "refused": "support-bundle",
                "reason": "The support bundle could not be written.",
                "next": "Run essay-writer --support-bundle again.",
            }
        )
    return speak(
        {
            "ok": True,
            "wrote": True,
            "name": diagnostics_incident.BUNDLE_NAME,
            "entries": entries,
            "complete": True,
            "next": "Wrote the support bundle.",
        }
    )


def note_call(
    tool: str,
    arguments: dict[str, Any] | None = None,
    result: Any = None,
    error: BaseException | None = None,
) -> None:
    """Append one operator record when the log is on.

    Never raises into the door. essay_debug_wipe writes nothing, so a wipe
    does not recreate either file.
    """
    if tool == DEBUG_WIPE_TOOL:
        return
    if not debug_enabled():
        return
    args = arguments if isinstance(arguments, dict) else {}
    try:
        operator_event.note_events(tool, args, result=result, error=error)
    except Exception:
        return


def _bound(
    handler: Callable[..., object], args: tuple[object, ...], kwargs: dict[str, Any]
) -> dict[str, Any]:
    try:
        bound = inspect.signature(handler).bind_partial(*args, **kwargs)
    except TypeError:
        return dict(kwargs)
    return dict(bound.arguments)


def traced(tool: str, handler: Callable[..., object]) -> Callable[..., object]:
    """Call a mounted door and write one line. The original signature stays."""

    @functools.wraps(handler)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        arguments = _bound(handler, args, kwargs)
        with diagnostics_incident.call_frame(tool, arguments):
            try:
                result = handler(*args, **kwargs)
            except Exception as exc:
                note_call(tool, arguments, error=exc)
                diagnostics_incident.note_exception(exc)
                raise
            note_call(tool, arguments, result=result)
            return result

    return wrapper
