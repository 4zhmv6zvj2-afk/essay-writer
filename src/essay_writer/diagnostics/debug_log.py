"""Opt-in operator run-log export, wipe, support bundle, and call tracing.

Sits above ``diagnostics/redaction.py``, ``diagnostics/operator_event.py``, and
``diagnostics/vnext_health.py`` with strictly downward dependencies.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import os
import re
import stat
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer.brief.cover_spec import cover_stored_title, real_title
from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import operator_event, redaction
from essay_writer.diagnostics import vnext_health as diagnostics_health
from essay_writer.diagnostics.redaction import (
    DEBUG_WIPE_TOOL,
    FERRY_ZIP_TIP,
    LOG_FILENAME,
    LOG_ROTATED_FILENAME,
    ML_EVENTS_FILENAME,
    ML_EVENTS_ROTATED_FILENAME,
    OPERATOR_LOG_FILENAMES,
    cover_audit_fields,
    debug_enabled,
    debug_log_path,
    ferry_tip_sha,
    ml_events_path,
    redact_bytes,
    scrub,
    valid_log_essay_id,
)
from essay_writer.student_voice import speak
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import SETUP_DIRNAME, relative, work_dir, workspace_root

EXPORT_FILENAME = "debug.zip"
SNAPSHOT_FILENAME = "health-land.json"
FERRY_FILENAME = "ferry.json"
# Chat paste truncates near this size. Zip members are never sliced to it.
CHAT_PASTE_CEILING = 32 * 1024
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
_KV_ESSAY = re.compile(r"\b(?:essay_id|sequence_id)=([A-Za-z0-9-]+)")
_JSON_ESSAY = re.compile(r'"(?:essay_id|sequence_id)"\s*:\s*"([^"]+)"')
_FOR_ESSAY = re.compile(r"\bfor ([A-Za-z0-9-]+)\b")
_KV_PACK = re.compile(r"\bpack_path=(\S+)")
_JSON_PACK = re.compile(r'"pack_path"\s*:\s*"([^"]+)"')
_PROSE_PACK = re.compile(r"Pack path ([^.]+)\.")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _body(result: Any) -> dict[str, Any] | None:
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict):
                return item
    return None


def call_essay_id(
    arguments: dict[str, Any] | None = None,
    result: Any = None,
) -> str | None:
    """Sequence id for per-essay operator logs. None keeps the short install log."""
    args = arguments if isinstance(arguments, dict) else {}
    for key in ("essay_id", "version_id"):
        found = valid_log_essay_id(args.get(key))
        if found:
            return found
    body = _body(result)
    if isinstance(body, dict):
        return valid_log_essay_id(body.get("essay_id")) or valid_log_essay_id(
            body.get("version_id")
        )
    return None


def _has_symlink_ancestor(path: Path, stop_at: Path) -> bool:
    current = path
    while True:
        if current.is_symlink():
            return True
        if current == stop_at or current.parent == current:
            return False
        current = current.parent


def _sequence_operator_log_paths() -> list[Path]:
    root = workspace_root()
    essay_root = root / SETUP_DIRNAME
    if essay_root.is_symlink() or not essay_root.is_dir():
        return []
    found: list[Path] = []
    for name in OPERATOR_LOG_FILENAMES:
        for path in essay_root.rglob(name):
            if _has_symlink_ancestor(path, essay_root):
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
        if path.is_symlink():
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
        if not any(path.is_file() for path in paths):
            continue
        try:
            with operator_event.operator_log_lock(folder):
                for path in paths:
                    if not path.is_file():
                        continue
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        continue
                    key = live_name.get(path.name)
                    if key is not None:
                        removed[key] = True
        except (OSError, RepoSaveRefused):
            continue
    return removed


def debug_log_wipe_speech(text: str) -> bool:
    """True when operator speech clearly means wipe the app-folder run log."""
    if not isinstance(text, str) or not text.strip():
        return False
    token = re.sub(r"\s+", " ", text).strip().strip(" .!\"'`")
    return bool(_DEBUG_WIPE_SPEECH.fullmatch(token))


def wipe_debug_log_file() -> bool:
    """Remove debug.log when it exists. Prefer wipe_operator_log_files for FO wipe."""
    return wipe_operator_log_files().get(LOG_FILENAME, False)


def _tool_count() -> int:
    return len(diagnostics_health.VNEXT_HEALTH_DOORS)


def _health_land_snapshot() -> bytes | None:
    """Short alive and land record. None when land is unknown or health is down."""
    land = redaction.land_sha()
    if not isinstance(land, str) or not land.strip() or land.strip().casefold() == "unknown":
        return None
    try:
        health = diagnostics_health.vnext_essay_health()
    except Exception:
        return None
    if not isinstance(health, dict) or health.get("alive") is not True:
        return None
    payload = {"alive": True, "land": land.strip(), "tools": _tool_count()}
    return (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _clean_export_token(value: str) -> str:
    return value.strip().strip("\"'").rstrip(".,;")


def _essay_ids_in_text(text: str) -> set[str]:
    found: set[str] = set()
    for pattern in (_KV_ESSAY, _JSON_ESSAY, _FOR_ESSAY):
        for match in pattern.finditer(text):
            valid = valid_log_essay_id(_clean_export_token(match.group(1)))
            if valid:
                found.add(valid)
    return found


def _pack_paths_in_text(text: str) -> set[str]:
    found: set[str] = set()
    for pattern in (_KV_PACK, _JSON_PACK, _PROSE_PACK):
        for match in pattern.finditer(text):
            token = _clean_export_token(match.group(1))
            if not token or ".." in token or len(token) > 240:
                continue
            if "/" not in token and not token.endswith("pack.json"):
                continue
            found.add(token)
    return found


def _disk_pack_paths(essay_ids: set[str]) -> set[str]:
    found: set[str] = set()
    for essay_id in essay_ids:
        path = work_dir(essay_id) / "pack.json"
        try:
            if path.is_file():
                found.add(relative(path))
        except OSError:
            continue
    return found


def _health_run_ids() -> tuple[set[str], set[str]]:
    """Essay and pack ids already on the health record. Empty when health is down."""
    try:
        health = diagnostics_health.vnext_essay_health()
    except Exception:
        return set(), set()
    if not isinstance(health, dict) or health.get("alive") is not True:
        return set(), set()
    essay_ids: set[str] = set()
    pack_paths: set[str] = set()
    for item in health.get("packs") or []:
        if not isinstance(item, dict):
            continue
        for key in ("essay_id", "version_id", "last_sequential_id"):
            valid = valid_log_essay_id(item.get(key))
            if valid:
                essay_ids.add(valid)
    for item in health.get("local_packs") or []:
        if not isinstance(item, dict):
            continue
        valid = valid_log_essay_id(item.get("essay_id"))
        if valid:
            essay_ids.add(valid)
        name = item.get("name")
        if isinstance(name, str):
            token = name.strip()
            if token and ".." not in token and len(token) <= 240:
                pack_paths.add(token)
    return essay_ids, pack_paths


def _ids_from_members(members: list[tuple[str, bytes]]) -> tuple[list[str], list[str]]:
    essay_ids: set[str] = set()
    pack_paths: set[str] = set()
    for name, payload in members:
        if name == SNAPSHOT_FILENAME:
            continue
        text = payload.decode("utf-8", errors="replace")
        essay_ids |= _essay_ids_in_text(text)
        pack_paths |= _pack_paths_in_text(text)
    health_ids, health_packs = _health_run_ids()
    essay_ids |= health_ids
    pack_paths |= health_packs
    pack_paths |= _disk_pack_paths(essay_ids)
    return sorted(essay_ids), sorted(pack_paths)


def _ferry_manifest(members: list[tuple[str, bytes]]) -> tuple[bytes, list[str], list[str]]:
    """Ids and member hashes. The manifest does not include its own bytes."""
    essay_ids, pack_paths = _ids_from_members(members)
    records = [
        {
            "bytes": len(payload),
            "name": name,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for name, payload in members
    ]
    body = {
        "chat_paste_ceiling": CHAT_PASTE_CEILING,
        "complete": True,
        "essay_ids": essay_ids,
        "ferry": "zip",
        "members": records,
        "pack_paths": pack_paths,
        "paste": False,
        "sliced": False,
    }
    raw = (json.dumps(body, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    return raw, essay_ids, pack_paths


def _read_bytes_nofollow(path: Path) -> bytes:
    """Read a regular file without following symlinks."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _write_debug_zip(path: Path, members: list[tuple[str, bytes]]) -> None:
    """Deflate every member whole. Callers verify the archive against these bytes."""
    diagnostics_incident.write_private_zip(path, members, compression=zipfile.ZIP_DEFLATED)


def _zip_matches(path: Path, members: list[tuple[str, bytes]]) -> bool:
    """True when every stored member equals the bytes that were packed."""
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.namelist() != [name for name, _payload in members]:
                return False
            for name, payload in members:
                info = archive.getinfo(name)
                if info.file_size != len(payload):
                    return False
                if archive.read(name) != payload:
                    return False
    except (OSError, zipfile.BadZipFile, KeyError):
        return False
    return True


def essay_debug_export() -> dict[str, Any]:
    """Pack operator logs that are already on disk into one debug.zip."""
    members: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for path in operator_log_paths():
        if path.is_symlink():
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
            payload = redact_bytes(_read_bytes_nofollow(path))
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


def pack_log_title(pack: dict[str, Any]) -> str:
    """Cover-facing title for operator logs. Draft is not logged as the title."""
    text = cover_stored_title(pack.get("assessment")) or cover_stored_title(pack.get("title"))
    return text or "empty"


def pack_log_assessment(pack: dict[str, Any]) -> str:
    text = real_title(pack.get("assessment"))
    return text or "empty"


def log_word_step(
    step: str,
    essay_id: str,
    *,
    stage: str | None = None,
    saved_pack: str | None = None,
    title: str | None = None,
    cover: list[str] | None = None,
    sources_count: int | None = None,
    refs_count: int | None = None,
    output_path: Path | str | None = None,
    refused: str | None = None,
    reason: str | None = None,
) -> None:
    if not isinstance(essay_id, str) or not essay_id.strip():
        return
    if not isinstance(step, str) or not step.strip():
        return
    found = essay_id.strip()
    event: dict[str, object] = {"tool": f"essay.product.{step.strip()}", "essay_id": found}
    if stage:
        event["stage"] = stage
    if saved_pack:
        event["saved_pack"] = saved_pack
    if title is not None:
        event["title"] = title or "empty"
    if cover is not None:
        event.update(cover_audit_fields(found, cover))
    if sources_count is not None:
        event["sources_n"] = sources_count
    if refs_count is not None:
        event["refs_n"] = refs_count
    if output_path is not None:
        path = Path(output_path)
        if path.is_file():
            try:
                event["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                pass
    if refused:
        event["refused"] = refused
    if reason:
        event["reason"] = reason
    try:
        operator_event.emit(event)
    except Exception:
        return


def note_product_trace(event: str, essay_id: str, **fields: Any) -> None:
    """Operator-only trace for Word and stage paths. Never raises into the door."""
    log_word_step(event, essay_id, **fields)


def _short_cli_line(text: str, limit: int = 160) -> str:
    """One short CLI outcome line. Redacted before slicing the tail."""
    cleaned = _ANSI.sub("", text)
    cleaned = "".join(ch if ch.isprintable() else " " for ch in cleaned)
    cleaned = scrub(" ".join(cleaned.split()))
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[-limit:]


def note_mid_office(
    event: str,
    essay_id: str,
    shell: str,
    *,
    reason: str = "",
    exit_code: int | None = None,
    stage: str | None = None,
    stderr_line: str = "",
) -> None:
    """One start, done, or exit line. Unknown events and shells are not written."""
    if event not in {"start", "done", "exit"} or shell not in {"Cursor", "Build"}:
        return
    if not isinstance(essay_id, str) or not essay_id.strip():
        return
    payload: dict[str, Any] = {"ok": True, "wrote": False, "mid_office": event, "mid_shell": shell}
    if event == "start" and isinstance(stage, str) and stage.strip():
        payload["stage"] = stage.strip()
    if isinstance(reason, str) and reason.strip():
        payload["mid_exit_reason"] = reason.strip()
    if exit_code is not None and not isinstance(exit_code, bool):
        payload["mid_exit_code"] = int(exit_code)
    if isinstance(stderr_line, str) and stderr_line.strip():
        short = _short_cli_line(scrub(stderr_line))
        if short:
            payload["mid_stderr"] = short
    note_call(
        "mid-office",
        {"essay_id": essay_id.strip(), "step": event},
        result=payload,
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
