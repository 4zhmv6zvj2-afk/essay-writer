"""Always-on metadata for a refusal, an exception, a fallback, or a repair.

One JSON line in the app folder. The line has a code, a severity, and a
disposition. It does not have essay text, a prompt, a chat, a file body, a
path, or a secret. Debug logs stay on their own opt-in stream.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from essay_writer import __version__, build_commit
from essay_writer.workspace.durable import (
    atomic_replace,
    file_lock,
    harden_private_fd,
    refuse_repo_write,
)
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    SETUP_DIRNAME,
    STAGE_POINTER_REL,
    STATE_FILENAME,
    workspace_root,
)

FILENAME = "incident.jsonl"
ROTATED_NAME = "incident.jsonl.1"
BUNDLE_NAME = "support.zip"
DEFAULT_DOORS: tuple[str, ...] = (
    "essay_project",
    "essay_intake",
    "essay_research",
    "essay_draft",
    "essay_compile",
    "essay_system",
    "essay_review",
)
MODE = 0o600
MAX_LINES = 200
MAX_BYTES = 256 * 1024
# Exact exception text only. A free-form message is dropped. Redaction does
# not make essay or prompt text safe to store.
ALLOWED_MESSAGES = frozenset({"Windows is not supported."})
UNHANDLED = "unhandled"

_SEVERITY = frozenset({"warn", "info", "error"})
_DISPOSITION = frozenset({"retry", "fallback", "refuse"})
_CODE = re.compile(r"^[a-z][a-z0-9_]*(?:-[a-z0-9_]+)*$")
_TOKEN = re.compile(r"^[a-z0-9._-]+$")
_STEP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$")
_STAGE = re.compile(r"^(?:[0-9]{1,2}|annotated-bibliography|critical-review)$")
_CLASS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, str] = {}
_FRAME: contextvars.ContextVar[_Frame | None] = contextvars.ContextVar(
    "essay_writer_incident_frame",
    default=None,
)


class _Frame:
    def __init__(self, tool: str, sequence: str, stage: str) -> None:
        self.tool = tool
        self.sequence = sequence
        self.stage = stage
        self.seen: set[tuple[str, str]] = set()


def incident_path() -> Path:

    return workspace_root() / FILENAME


def rotated_path() -> Path:
    return incident_path().with_name(ROTATED_NAME)


@contextmanager
def _incident_lock() -> Iterator[None]:

    with _LOCK, file_lock(incident_path().with_name(f".{FILENAME}.lock"), file_mode=MODE):
        yield


@contextmanager
def call_frame(tool: str, arguments: Mapping[str, Any] | None) -> Iterator[None]:
    """One door call. The same code is written once inside this frame."""
    args = dict(arguments) if isinstance(arguments, Mapping) else {}
    frame = _Frame(tool if _TOKEN.fullmatch(tool) else "", _sequence(args), _stage_of(args))
    token = _FRAME.set(frame)
    try:
        yield
    finally:
        _FRAME.reset(token)


def note(
    code: str,
    *,
    severity: str,
    disposition: str,
    tool: str = "",
    step: str = "",
    exc: str = "",
    message: str = "",
    sequence: str = "",
) -> None:
    """Append one metadata line. A logging failure does not stop the student."""
    try:
        if severity not in _SEVERITY or disposition not in _DISPOSITION:
            return
        if not isinstance(code, str) or _CODE.fullmatch(code) is None:
            return
        frame = _FRAME.get()
        tool = _token(tool) or (frame.tool if frame is not None else "")
        step = _step(step) or (frame.stage if frame is not None else "")
        sequence = _kept_sequence(sequence) or (frame.sequence if frame is not None else "")
        if frame is not None and (code, sequence) in frame.seen:
            return
        if message not in ALLOWED_MESSAGES:
            message = ""
        if not isinstance(exc, str) or _CLASS.fullmatch(exc) is None:
            exc = ""
        payload = {
            "build": _build(),
            "code": code,
            "disposition": disposition,
            "exc": exc,
            "message": message,
            "prompt": _prompt(),
            "sequence": sequence,
            "severity": severity,
            "stage": step,
            "time": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "tool": tool,
        }
        line = json.dumps(payload, sort_keys=True) + "\n"
        wrote = _commit(line, code, tool, sequence, dedupe_file=frame is None)
        if wrote and frame is not None:
            frame.seen.add((code, sequence))
    except Exception:
        return


def note_exception(exc: BaseException) -> None:
    """Record the class and a stable code. The message is stored only when allowlisted."""
    try:
        raw = str(exc)
        name = type(exc).__name__
        note(
            UNHANDLED,
            severity="error",
            disposition="refuse",
            exc=name if _CLASS.fullmatch(name) else "Exception",
            message=raw if raw in ALLOWED_MESSAGES else "",
        )
    except Exception:
        return


def wipe_incident_files() -> bool:
    """Remove the live record and the rotated file. Missing files stay missing."""
    removed = False
    try:
        root = incident_path().parent
        if not any((root / name).exists() for name in (FILENAME, ROTATED_NAME)):
            return False
        with _incident_lock():
            for name in (FILENAME, ROTATED_NAME):
                path = root / name
                try:
                    if path.is_file():
                        path.unlink(missing_ok=True)
                        removed = True
                except OSError:
                    pass
    except Exception:
        return removed
    return removed


def locked_incident_files() -> list[tuple[str, bytes]]:
    """Live and rotated records. The lock covers the read."""
    root = incident_path().parent
    if not any((root / name).exists() for name in (FILENAME, ROTATED_NAME)):
        return []
    with _incident_lock():
        return _read_pair()


def pack_support_zip(
    dest: Path,
    incident_members: list[tuple[str, bytes]],
    extra: list[tuple[str, bytes]],
    *,
    doors: Sequence[str] | None = None,
) -> list[str]:
    """Zip the incident members, health, file hashes, extras, and the manifest."""
    counts, severity, soft = _counts([payload for _name, payload in incident_members])
    health = json.dumps(_health(doors=doors), sort_keys=True).encode("utf-8") + b"\n"
    files = json.dumps(_file_hashes(), sort_keys=True).encode("utf-8") + b"\n"
    members: list[tuple[str, bytes]] = [
        *incident_members,
        ("health.json", health),
        ("files.json", files),
        *extra,
    ]
    manifest = {
        "counts": counts,
        "members": [name for name, _payload in members] + ["manifest.json"],
        "severity": severity,
        "soft": soft,
    }
    encoded = json.dumps(manifest, sort_keys=True).encode("utf-8") + b"\n"
    members.append(("manifest.json", encoded))
    _write_zip(dest, members)
    return [name for name, _payload in members]


def _read_regular_bytes(path: Path) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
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


def _commit(
    line: str,
    code: str,
    tool: str,
    sequence: str,
    *,
    dedupe_file: bool,
) -> bool:

    with _incident_lock():
        path = incident_path()
        refuse_repo_write(path)
        if path.is_symlink():
            raise OSError("refusing symlink incident file")
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = _read_regular_bytes(path) if path.exists() else b""
        if dedupe_file and _last_matches(existing, code, tool, sequence):
            return False
        if _over_cap(existing):
            rotated = path.with_name(ROTATED_NAME)
            if rotated.is_symlink():
                raise OSError("refusing symlink rotated incident file")
            atomic_replace(path, rotated)
            try:
                os.chmod(rotated, MODE)
            except OSError:
                pass
            existing = b""
        payload = line.encode("utf-8")
        if existing and not existing.endswith(b"\n"):
            payload = b"\n" + payload
        _append_bytes(path, payload)
        return True


def _over_cap(existing: bytes) -> bool:
    if not existing:
        return False
    if len(existing) >= MAX_BYTES:
        return True
    return len(existing.splitlines()) >= MAX_LINES


def _last_matches(existing: bytes, code: str, tool: str, sequence: str) -> bool:
    """A damaged last line is not a reason to drop the new one."""
    try:
        lines = existing.decode("utf-8").splitlines()
        if not lines:
            return False
        last = json.loads(lines[-1])
    except (UnicodeError, json.JSONDecodeError):
        return False
    return (
        isinstance(last, dict)
        and last.get("code") == code
        and last.get("tool") == tool
        and last.get("sequence") == sequence
    )


def _append_bytes(path: Path, data: bytes) -> None:
    if path.is_symlink():
        raise OSError("refusing symlink incident file")
    flags = (
        os.O_APPEND
        | os.O_CREAT
        | os.O_WRONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NOINHERIT", 0)
        | getattr(os, "O_BINARY", 0)
    )
    fd = os.open(path, flags, MODE)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        harden_private_fd(fd, MODE)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write")
            view = view[written:]
    finally:
        os.close(fd)


def _read_pair() -> list[tuple[str, bytes]]:
    found: list[tuple[str, bytes]] = []
    for name, path in ((FILENAME, incident_path()), (ROTATED_NAME, rotated_path())):
        if path.is_symlink():
            continue
        try:
            if path.is_file():
                found.append((name, _read_regular_bytes(path)))
        except OSError:
            continue
    return found


def _counts(blobs: list[bytes]) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    counts: dict[str, int] = {}
    severity = {"error": 0, "info": 0, "warn": 0}
    soft: dict[str, int] = {}
    for blob in blobs:
        for line in blob.decode("utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            code = row.get("code")
            level = row.get("severity")
            if not isinstance(code, str):
                continue
            counts[code] = counts.get(code, 0) + 1
            if level in severity:
                severity[level] += 1
            if level in {"info", "warn"}:
                soft[code] = soft.get(code, 0) + 1
    return counts, severity, soft


def _health(*, doors: Sequence[str] | None = None) -> dict[str, Any]:
    door_names = list(doors) if doors is not None else list(DEFAULT_DOORS)
    return {
        "build": _build(),
        "doors": door_names,
        "prompt": _prompt(),
        "version": __version__,
    }


def _file_hashes() -> list[dict[str, str]]:

    root = workspace_root() / SETUP_DIRNAME
    found: list[tuple[float, dict[str, str]]] = []
    if not root.is_dir():
        return []
    try:
        modules = list(root.iterdir())
    except OSError:
        return []
    for module in modules:
        if not module.is_dir() or ESSAY_ID.fullmatch(module.name) is None:
            continue
        states = [module / STATE_FILENAME]
        seq_root = module / "versions"
        if seq_root.is_dir():
            try:
                numbers = list(seq_root.iterdir())
            except OSError:
                numbers = []
            for number in numbers:
                if number.is_dir() and number.name.isdigit():
                    states.append(number / STATE_FILENAME)
        for state in states:
            row = _hash_row(module.name, state, pointer_rel=STAGE_POINTER_REL)
            if row is None:
                continue
            found.append(row)
    found.sort(key=lambda item: item[0], reverse=True)
    return [row for _mtime, row in found[:5]]


def _hash_row(
    module: str,
    state: Path,
    *,
    pointer_rel: str = STAGE_POINTER_REL,
) -> tuple[float, dict[str, str]] | None:
    if not state.is_file():
        return None
    try:
        data = state.read_bytes()
        mtime = state.stat().st_mtime
    except OSError:
        return None
    sequence = module if state.parent.name == module else f"{module}-{state.parent.name}"
    pointer = state.parent / pointer_rel
    row = {"sequence": sequence, "state_sha256": hashlib.sha256(data).hexdigest()}
    try:
        if pointer.is_file():
            row["pointer_sha256"] = hashlib.sha256(pointer.read_bytes()).hexdigest()
    except OSError:
        pass
    return mtime, row


def write_private_zip(
    dest: Path,
    members: list[tuple[str, bytes]],
    *,
    compression: int = zipfile.ZIP_DEFLATED,
) -> None:
    """Write a mode-0600 zip atomically, refusing symlinks and repo-checkout paths."""

    refuse_repo_write(dest)
    cur = dest
    while True:
        is_os_root_link = cur.parent == cur.parent.parent and cur.name in {"var", "tmp", "etc"}
        if cur.is_symlink() and not is_os_root_link:
            raise OSError("refusing symlink destination")
        if cur.parent == cur:
            break
        cur = cur.parent
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dest.name}-",
        suffix=".tmp",
        dir=str(dest.parent),
    )
    temporary = Path(tmp_name)
    try:
        try:
            harden_private_fd(fd, 0o600)
        except Exception:
            os.close(fd)
            raise
        with os.fdopen(fd, "wb") as handle:
            with zipfile.ZipFile(handle, "w", compression=compression) as archive:
                for name, payload in members:
                    archive.writestr(name, payload)
        atomic_replace(temporary, dest)
    finally:
        try:
            if temporary.is_symlink() or temporary.exists():
                temporary.unlink()
        except OSError:
            pass


def _write_zip(dest: Path, members: list[tuple[str, bytes]]) -> None:
    write_private_zip(dest, members)


def _build() -> str:
    if "build" in _CACHE:
        return _CACHE["build"]
    with _CACHE_LOCK:
        if "build" not in _CACHE:
            try:
                _CACHE["build"] = _read_build()
            except Exception:
                _CACHE["build"] = ""
        return _CACHE["build"]


def _read_build() -> str:

    value = build_commit()
    return value if isinstance(value, str) else ""


def _prompt() -> str:
    if "prompt" in _CACHE:
        return _CACHE["prompt"]
    with _CACHE_LOCK:
        if "prompt" not in _CACHE:
            try:
                _CACHE["prompt"] = _prompt_digest()
            except Exception:
                _CACHE["prompt"] = ""
        return _CACHE["prompt"]


def _prompt_digest() -> str:
    root = Path(__file__).resolve().parents[1] / "prompts"
    if not root.is_dir():
        return ""
    hasher = hashlib.sha256()
    paths = sorted(
        path
        for path in root.rglob("*")
        if path.is_file()
        and path.suffix in {".md", ".json", ".toml"}
        and "__pycache__" not in path.parts
    )
    for path in paths:
        hasher.update(path.relative_to(root).as_posix().encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(path.read_bytes())
        hasher.update(b"\0")
    return hasher.hexdigest()[:12]


_MAX_SEQUENCE_LEN = 64


def _sequence(arguments: dict[str, Any]) -> str:

    for key in ("version_id", "essay_id"):
        value = arguments.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if len(text) <= _MAX_SEQUENCE_LEN and (
            SEQUENCE_ID.fullmatch(text) or ESSAY_ID.fullmatch(text)
        ):
            return text
    return ""


def _kept_sequence(value: str) -> str:

    raw_value: object = value
    if not isinstance(raw_value, str):
        return ""
    text = value.strip()
    if len(text) <= _MAX_SEQUENCE_LEN and (SEQUENCE_ID.fullmatch(text) or ESSAY_ID.fullmatch(text)):
        return text
    return ""


def _stage_of(arguments: dict[str, Any]) -> str:
    for key in ("stage", "phase"):
        value = arguments.get(key)
        if isinstance(value, str) and _STAGE.fullmatch(value.strip()):
            return value.strip()
    return ""


def _token(value: str) -> str:
    if isinstance(value, str) and _TOKEN.fullmatch(value):
        return value
    return ""


def _step(value: str) -> str:
    if isinstance(value, str) and _STEP.fullmatch(value):
        return value
    return ""
