"""Unified operator event schema, builders, and private JSONL/text sink.

Absorbs the former ``ml_events.py`` door/handoff builders alongside the
closed-record ``OperatorEvent`` writer so one schema governs every event.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Required, TypedDict

from essay_writer.diagnostics import redaction
from essay_writer.diagnostics.redaction import (
    DEBUG_WIPE_TOOL,
    LOG_FILENAME,
    LOG_ROTATED_FILENAME,
    ML_EVENTS_FILENAME,
    ML_EVENTS_ROTATED_FILENAME,
    cover_audit_fields,
    redact_text,
    scrub,
    secret_values,
)
from essay_writer.workspace.durable import file_lock
from essay_writer.workspace.paths import ESSAY_ID, SEQUENCE_ID, work_dir

MAX_LINES = 200
MAX_BYTES = 256 * 1024
QUERY_LIMIT = 80
TITLE_LIMIT = 120
REASON_LIMIT = 160
STDERR_LIMIT = 160
TAIL_LIMIT = 50
WIPE_TOOL = DEBUG_WIPE_TOOL
LAND_TOOL = "essay-writer.land"
LOG_ROTATED = LOG_ROTATED_FILENAME
EVENTS_ROTATED = ML_EVENTS_ROTATED_FILENAME
OPERATOR_LOG_LOCK = ".operator-logs.lock"

_LOCK = threading.Lock()


@contextmanager
def operator_log_lock(folder: Path) -> Iterator[None]:
    """Cross-process exclusive lock covering debug.log and ml-events.jsonl in ``folder``."""
    with _LOCK, file_lock(Path(folder) / OPERATOR_LOG_LOCK, file_mode=0o600):
        yield


_STAGE_IDS = frozenset(
    {
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "critical-review",
        "5",
        "6",
        "7",
        "8",
        "9",
        "10",
        "eqr",
    }
)
_PHASES = frozenset({"preview", "save", "read"})
_HANDOFFS = frozenset({"copy_only", "rebuilt", "refused"})
_HANDOFF_REASONS = frozenset({"unmounted", "missing file", "not copied", "no return"})
_SHELLS = frozenset({"Cursor", "Build"})
_SHELL_EVENTS = frozenset({"start", "done", "exit"})
_SHA = re.compile(r"^[a-f0-9]{64}$")
_TOKEN = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
_CLASS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_STAGE = re.compile(r"^(?:eqr|[0-9]{1,2}|annotated-bibliography|critical-review)$")
_FLAG = re.compile(r"^--[a-z0-9-]{1,40}$")
_LAND = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_STATE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
_GATE = re.compile(r"^(?:[a-z][a-z0-9._-]{0,48}|[0-9]{1,2})$")
_LIMITS = {
    "query": QUERY_LIMIT,
    "title": TITLE_LIMIT,
    "reason": REASON_LIMIT,
    "stderr": STDERR_LIMIT,
}


class OperatorEvent(TypedDict, total=False):
    """Closed record. Only keys that are set are written."""

    t: Required[str]
    tool: Required[str]
    phase: str
    essay_id: str
    stage: str
    ok: bool
    wrote: bool
    stored: bool
    advanced: bool
    refused: str
    error: str
    refs_n: int
    sources_n: int
    sha256: str
    land: str
    flag: str
    handoff: str
    shell: str
    shell_event: str
    exit_code: int
    digest: str
    card_present: bool
    gate: str
    module: str
    parent: str
    saved_pack: str
    cover_n: int
    cover_sequence_id: int
    cover_title_line: int
    cover_counted_words: int
    query: str
    title: str
    reason: str
    stderr: str


_KEYS = frozenset(
    {
        "t",
        "tool",
        "phase",
        "essay_id",
        "stage",
        "ok",
        "wrote",
        "stored",
        "advanced",
        "refused",
        "error",
        "refs_n",
        "sources_n",
        "sha256",
        "land",
        "flag",
        "handoff",
        "shell",
        "shell_event",
        "exit_code",
        "digest",
        "card_present",
        "gate",
        "module",
        "parent",
        "saved_pack",
        "cover_n",
        "cover_sequence_id",
        "cover_title_line",
        "cover_counted_words",
        "query",
        "title",
        "reason",
        "stderr",
    }
)
_BOOLS = frozenset({"ok", "wrote", "stored", "advanced", "card_present"})
_COUNTS = frozenset(
    {
        "refs_n",
        "sources_n",
        "exit_code",
        "cover_n",
        "cover_sequence_id",
        "cover_title_line",
        "cover_counted_words",
    }
)


def events_enabled() -> bool:
    """Same split as debug.log. Students off. Cloud where alone stays off."""
    return redaction.debug_enabled()


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _essay_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if ESSAY_ID.fullmatch(text) or SEQUENCE_ID.fullmatch(text):
        return text
    return None


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _content(key: str, value: object) -> str | None:
    cleaned = _text(value)
    if cleaned is None:
        return None
    cleaned = redact_text(scrub(cleaned))
    if not cleaned:
        return None
    limit = _LIMITS[key]
    if len(cleaned) > limit:
        return cleaned[:limit]
    return cleaned


def _count(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _store(event: Mapping[str, object]) -> dict[str, object] | None:
    tool = event.get("tool")
    if not isinstance(tool, str) or _TOKEN.fullmatch(tool) is None:
        tool = "unknown"
    if tool == WIPE_TOOL:
        return None
    stamp = _text(event.get("t")) or _now()
    kept: dict[str, object] = {"t": stamp, "tool": tool}
    for key in _KEYS:
        if key in {"t", "tool"} or key not in event:
            continue
        value = event[key]
        if key in _LIMITS:
            text = _content(key, value)
            if text is not None:
                kept[key] = text
            continue
        if key in _BOOLS:
            if isinstance(value, bool):
                kept[key] = value
            continue
        if key in _COUNTS:
            number = _count(value)
            if number is not None:
                kept[key] = number
            continue
        if key == "phase" and value in _PHASES:
            kept[key] = value
        elif key == "handoff" and value in _HANDOFFS:
            kept[key] = value
        elif key == "shell" and value in _SHELLS:
            kept[key] = value
        elif key == "shell_event" and value in _SHELL_EVENTS:
            kept[key] = value
        elif key in {"essay_id", "parent", "module"}:
            found = _essay_id(value)
            if found is not None:
                kept[key] = found
        elif key == "stage" and isinstance(value, str) and _STAGE.fullmatch(value):
            kept[key] = value
        elif key in {"sha256", "digest"} and isinstance(value, str) and _SHA.fullmatch(value):
            kept[key] = value
        elif key == "flag" and isinstance(value, str) and _FLAG.fullmatch(value):
            kept[key] = value
        elif key == "land" and isinstance(value, str) and _LAND.fullmatch(value.strip()):
            kept[key] = value.strip()
        elif key == "saved_pack" and isinstance(value, str) and _STATE.fullmatch(value.strip()):
            kept[key] = value.strip()
        elif key == "error" and isinstance(value, str) and _CLASS.fullmatch(value):
            kept[key] = value
        elif key in {"refused", "gate"} and isinstance(value, str) and _GATE.fullmatch(value):
            kept[key] = value
    return kept


def _render_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def render(event: Mapping[str, object]) -> str:
    kept = _store(event)
    if kept is None:
        return ""
    tool = str(kept.pop("tool"))
    stamp = str(kept.pop("t"))
    parts = [stamp, tool]
    for key in sorted(kept):
        parts.append(f"{key}={_render_value(kept[key])}")
    return " ".join(parts)


def _over(payload: bytes) -> bool:
    if not payload:
        return False
    if len(payload) >= MAX_BYTES:
        return True
    return len(payload.splitlines()) >= MAX_LINES


def _read(path: Path) -> bytes | None:
    if not path.is_file():
        return b""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _can_append(debug_path: Path, events_path: Path) -> bool:
    debug_bytes = _read(debug_path)
    event_bytes = _read(events_path)
    if debug_bytes is None or event_bytes is None:
        return False
    if not (_over(debug_bytes) or _over(event_bytes)):
        return True
    for live in (debug_path, events_path):
        if not live.is_file():
            continue
        rotated = LOG_ROTATED if live.name == LOG_FILENAME else EVENTS_ROTATED
        rotated_path = live.with_name(rotated)
        if rotated_path.is_symlink():
            return False
        try:
            os.replace(live, rotated_path)
            try:
                os.chmod(rotated_path, 0o600)
            except OSError:
                pass
        except OSError:
            return False
    return True


def _append_private_line(path: Path, line: str) -> None:
    if path.is_symlink():
        raise OSError(f"Refusing to append to symlink log file: {path.name}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except AttributeError:
            pass
        payload = (line + "\n").encode("utf-8")
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write")
            view = view[written:]
    finally:
        os.close(fd)


def _write_pair(debug_path: Path, events_path: Path, record: Mapping[str, object]) -> None:
    prose = render(record)
    raw = json.dumps(record, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    _append_private_line(events_path, raw)
    _append_private_line(debug_path, prose)


def _land_record(essay_id: str) -> dict[str, object] | None:
    record = _store(
        {
            "t": _now(),
            "tool": LAND_TOOL,
            "essay_id": essay_id,
            "land": redaction.land_sha(),
        }
    )
    return record


def _append(folder: Path, record: dict[str, object], essay_id: str | None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    debug_path = folder / LOG_FILENAME
    events_path = folder / ML_EVENTS_FILENAME
    if not _can_append(debug_path, events_path):
        return
    if essay_id and not events_path.is_file():
        land = _land_record(essay_id)
        if land is not None:
            _write_pair(debug_path, events_path, land)
    _write_pair(debug_path, events_path, record)


def emit(event: Mapping[str, object]) -> None:
    """Append one JSON line and one rendered line. Never raises."""
    try:
        if not redaction.debug_enabled():
            return
        if event.get("tool") == WIPE_TOOL:
            return
        payload = dict(event)
        payload["t"] = _now()
        record = _store(payload)
        if record is None:
            return
        essay_id = record.get("essay_id")
        found = essay_id if isinstance(essay_id, str) else None
        target_id = found
        if (
            target_id
            and SEQUENCE_ID.fullmatch(target_id)
            and record.get("phase") == "preview"
            and not work_dir(target_id).is_dir()
        ):
            target_id = None
        folder = redaction.debug_log_path(target_id).parent
        with operator_log_lock(folder):
            _append(folder, record, target_id)
    except Exception:
        return


def _json_lines(path: Path) -> list[dict[str, object]]:
    text = path.read_text(encoding="utf-8")
    rows: list[dict[str, object]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def debug_tail(sequence: str | None = None, limit: int = TAIL_LIMIT) -> int:
    """Print recent rendered lines. Does not enable debug or create a file.

    A missing live file prints nothing and returns 0, including when only
    the rotated file is present. An unreadable file returns 1.
    """
    found = _essay_id(sequence) if isinstance(sequence, str) else None
    live = redaction.debug_log_path(found).parent / ML_EVENTS_FILENAME
    if not live.exists():
        return 0
    if not live.is_file():
        return 1
    try:
        rows = _json_lines(live)
    except (OSError, UnicodeError):
        return 1
    if len(rows) < limit:
        rotated = live.with_name(EVENTS_ROTATED)
        if rotated.is_file():
            try:
                older = _json_lines(rotated)
            except (OSError, UnicodeError):
                return 1
            need = limit - len(rows)
            rows = older[-need:] + rows
        window = rows
    else:
        window = rows[-limit:]
    for row in window:
        line = redact_text(render(row))
        if line:
            sys.stdout.write(line + "\n")
    return 0


def _body(result: object) -> dict[str, object] | None:
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict):
                return item
    return None


def _tool(tool: object) -> str:
    if isinstance(tool, str) and _TOKEN.fullmatch(tool):
        return tool
    return "unknown"


def _phase(arguments: dict[str, object], body: dict[str, object] | None) -> str:
    raw = arguments.get("step")
    if raw not in _PHASES and isinstance(body, dict):
        raw = body.get("step")
    if raw in _PHASES:
        return str(raw)
    return "read"


def _stage_id(value: object) -> str | None:
    if isinstance(value, str) and value in _STAGE_IDS:
        return value
    return None


def _flag(body: dict[str, object] | None, key: str) -> bool | None:
    if not isinstance(body, dict):
        return None
    value = body.get(key)
    if isinstance(value, bool):
        return value
    return None


def _gate_code(value: object) -> str | None:
    if isinstance(value, str) and _TOKEN.fullmatch(value.strip()):
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return str(value)
    return None


def _failed_gate(body: dict[str, object] | None) -> str | None:
    """The first failed essay_gates check. An essay-id refusal has no gate."""
    if not isinstance(body, dict):
        return None
    gates = body.get("gates")
    if isinstance(gates, list):
        for item in gates:
            if not isinstance(item, dict) or item.get("passed") is not False:
                continue
            name = _gate_code(item.get("name"))
            if name:
                return name
            number = _gate_code(item.get("gate"))
            if number:
                return number
    plagiarism = body.get("plagiarism")
    if isinstance(plagiarism, dict) and plagiarism.get("passed") is False:
        code = _gate_code(plagiarism.get("code"))
        if code:
            return code
    blockers = body.get("before_word")
    if isinstance(blockers, list):
        for item in blockers:
            if not isinstance(item, dict):
                continue
            code = _gate_code(item.get("code"))
            if code:
                return code
    return None


def _sequence_sha(essay_id: str) -> str | None:
    path = work_dir(essay_id) / "output" / f"{essay_id}.docx"
    if not path.is_file():
        return None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _digest(arguments: dict[str, object], body: dict[str, object] | None) -> str | None:
    values: list[object] = [arguments.get("previewFingerprint")]
    if isinstance(body, dict):
        values.append(body.get("previewFingerprint"))
        values.append(body.get("digest"))
        card = body.get("card")
        if isinstance(card, dict):
            values.append(card.get("digest"))
            values.append(card.get("previewFingerprint"))
    for value in values:
        if isinstance(value, str) and _SHA.fullmatch(value):
            return value
    return None


def _scrubbed(value: object, secrets: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = scrub(value, secrets)
    return cleaned or None


def _door_event(
    tool: str,
    arguments: dict[str, object],
    result: object,
    error: BaseException | None,
) -> OperatorEvent:
    body = _body(result)
    name = _tool(tool)
    phase = _phase(arguments, body)
    essay_id = _essay_id(arguments.get("essay_id"))
    if essay_id is None and isinstance(body, dict):
        essay_id = _essay_id(body.get("essay_id"))
    secrets = secret_values(dict(arguments))
    event: OperatorEvent = {"t": "", "tool": name, "phase": phase}
    if essay_id:
        event["essay_id"] = essay_id
    module = _essay_id(arguments.get("module"))
    if module and module != essay_id:
        event["module"] = module
    parent = _essay_id(arguments.get("parent"))
    if parent:
        event["parent"] = parent
    stage = _stage_id(arguments.get("stage"))
    if stage is None and isinstance(body, dict):
        stage = _stage_id(body.get("stage"))
    if stage:
        event["stage"] = stage
    if error is not None:
        event["ok"] = False
        kind = type(error).__name__
        if _CLASS.fullmatch(kind):
            event["error"] = kind
    else:
        ok = _flag(body, "ok")
        if ok is None:
            ok = _flag(body, "passed")
        if ok is not None:
            event["ok"] = ok
    for key in ("wrote", "stored", "advanced"):
        flag = _flag(body, key)
        if flag is not None:
            event[key] = flag
    if isinstance(body, dict):
        refused = _gate_code(body.get("refused"))
        if refused:
            event["refused"] = refused
        saved = body.get("saved_pack_state")
        if isinstance(saved, str) and saved.strip() and "/" not in saved and "\\" not in saved:
            event["saved_pack"] = saved.strip()
        references = body.get("references")
        if isinstance(references, list):
            event["refs_n"] = len(references)
        sources = body.get("sources")
        if isinstance(sources, list):
            event["sources_n"] = len(sources)
        cover = body.get("cover")
        if isinstance(cover, list) and essay_id:
            cover_fields = cover_audit_fields(essay_id, cover)
            event["cover_n"] = cover_fields["cover_n"]
            event["cover_sequence_id"] = cover_fields["cover_sequence_id"]
            event["cover_title_line"] = cover_fields["cover_title_line"]
            event["cover_counted_words"] = cover_fields["cover_counted_words"]
        title = _scrubbed(body.get("title"), secrets)
        if title:
            event["title"] = title
        reason = _scrubbed(body.get("reason"), secrets)
        if reason is None:
            reason = _scrubbed(body.get("mid_exit_reason"), secrets)
        if reason:
            event["reason"] = reason
    query = _scrubbed(arguments.get("query"), secrets)
    if query:
        event["query"] = query
    if name == "essay_gates" and event.get("ok") is False:
        gate = _failed_gate(body)
        if gate:
            event["gate"] = gate
        if "refused" not in event:
            event["refused"] = gate or "gates"
    action = arguments.get("cardAction")
    if phase == "save" or action == "save":
        event["card_present"] = isinstance(body, dict) and isinstance(body.get("card"), dict)
    found = _digest(arguments, body)
    if found:
        event["digest"] = found
    if (
        name == "essay_stage"
        and stage == "10"
        and phase == "save"
        and essay_id
        and "sha256" not in event
    ):
        digest = _sequence_sha(essay_id)
        if digest:
            event["sha256"] = digest
    if isinstance(body, dict):
        shell_event = body.get("mid_office")
        shell = body.get("mid_shell")
        if (
            isinstance(shell, str)
            and isinstance(shell_event, str)
            and shell in _SHELLS
            and shell_event in _SHELL_EVENTS
        ):
            event["shell"] = shell
            event["shell_event"] = shell_event
            if shell_event in {"done", "exit"}:
                code = body.get("mid_exit_code")
                if isinstance(code, int) and not isinstance(code, bool):
                    event["exit_code"] = code
                stderr = _scrubbed(body.get("mid_stderr"), secrets)
                if stderr:
                    event["stderr"] = stderr
    return event


def note_events(
    tool: str,
    arguments: dict[str, object] | None = None,
    result: object = None,
    error: BaseException | None = None,
) -> None:
    """Append one record when the stream is on. Never raises into the door."""
    if tool == WIPE_TOOL:
        return
    if not events_enabled():
        return
    try:
        args = arguments if isinstance(arguments, dict) else {}
        emit(_door_event(tool, args, result, error))
    except Exception:
        return


def note_stage10_sha(essay_id: str) -> None:
    found = _essay_id(essay_id.strip() if isinstance(essay_id, str) else "")
    if not found:
        return
    try:
        digest = _sequence_sha(found)
        if not digest:
            return
        emit(
            {
                "t": "",
                "tool": "essay_stage",
                "essay_id": found,
                "stage": "10",
                "sha256": digest,
            }
        )
    except Exception:
        return


def handoff_outcome(result: dict[str, object] | None) -> str:
    """copy_only when a handoff copied existing files. rebuilt when it wrote them. refused otherwise."""
    if not isinstance(result, dict):
        return "refused"
    if result.get("rebuilt") is True:
        return "rebuilt"
    if result.get("ok") is False or result.get("copied") is not True:
        return "refused"
    return "copy_only"


def _map_refuse_reason(text: str) -> str:
    cleaned = " ".join(text.split())
    folded = cleaned.casefold().rstrip(".")
    if folded in {"mac-not-mounted", "documents unmounted", "unmounted"} or folded.endswith(
        " unmounted"
    ):
        return "unmounted"
    if (
        folded in {"missing file", "that deliverable is not a file"}
        or "not a file" in folded
        or "no such file" in folded
    ):
        return "missing file"
    if len(cleaned) > 160:
        return cleaned[:160].rstrip()
    return cleaned


def handoff_refuse_reason(result: dict[str, object] | None) -> str:
    """Short copy-to-Mac refuse reason: unmounted, missing file, or the return."""
    if not isinstance(result, dict):
        return "no return"
    raw = result.get("reason")
    if isinstance(raw, str) and raw.strip():
        return _map_refuse_reason(raw)
    files = result.get("files")
    if isinstance(files, list):
        if not files and result.get("copied") is not True:
            return "missing file"
        for item in files:
            if not isinstance(item, dict) or item.get("copied") is True:
                continue
            nested = handoff_refuse_reason(item)
            if nested and nested not in {"no return", "not copied"}:
                return nested
    if result.get("ok") is False or result.get("copied") is not True:
        return "not copied"
    return ""


def note_cli_handoff(flag: str, essay_id: str | None, outcome: str, reason: str = "") -> None:
    if outcome not in _HANDOFFS:
        return
    if not isinstance(flag, str) or not flag.startswith("--") or len(flag) > 40:
        return
    try:
        event: OperatorEvent = {"t": "", "tool": "essay-writer", "flag": flag, "handoff": outcome}
        if outcome == "refused" and isinstance(reason, str) and reason.strip():
            short = _map_refuse_reason(reason)
            if short in _HANDOFF_REASONS:
                event["reason"] = short
        found = _essay_id(essay_id) if isinstance(essay_id, str) else None
        if found:
            event["essay_id"] = found
        emit(event)
    except Exception:
        return
