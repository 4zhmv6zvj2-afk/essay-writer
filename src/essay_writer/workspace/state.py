"""Per-essay Confirm state. One file, one essay id, no cross-read."""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any, NamedTuple, cast

# File locks are POSIX-only. Importing the package on Windows must succeed;
# only taking a lock refuses, and the refusal names the platform.
try:
    import fcntl
except ImportError:  # pragma: no cover - exercised by the no-fcntl subprocess test
    fcntl = None  # type: ignore[assignment]

from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.workspace.known_paths import refuse_repo_write
from essay_writer.workspace.paths import module_code, sequence_number, work_dir, write_last_saved
from essay_writer.workspace.records import write_json

STATE_DAMAGED = "The state file is damaged."
STAGE_COMMIT = "tracking/.stage.commit"
DAMAGED_COMMIT = "The last confirm record was damaged and was not applied."
_STAGE_NOTE_RELS = frozenset(f"tracking/{stage}.md" for stage in STAGE_ORDER)
_UNSET = object()

# Keys the 0.9.14 through 0.9.19 writers stored on state.json, plus the empty record.
# A key outside this set is kept and recorded. It is not dropped on load.
_KNOWN_STATE_KEYS = frozenset(
    {
        "approved_look",
        "attempts",
        "branch_reason",
        "branched_from",
        "eqr",
        "essay_id",
        "failures",
        "first_draft",
        "last_useful_at",
        "papers",
        "reference_index",
        "registration_number",
        "research",
        "research_on_request",
        "revisions",
        "room_grant",
        "room_lock",
        "saved_pack",
        "seen_urls",
        "sequence",
        "sequence_id",
        "shelf",
        "specialist_lookup",
        "started_at",
        "stop_reason",
        "stopped",
        "unresolved_references",
        "user_feedback",
        "validations",
        "word",
    }
)


class DamagedState(Exception):
    """state.json exists and is not a JSON object."""

    def __init__(self) -> None:
        super().__init__(STATE_DAMAGED)


class DamagedStageCommit(Exception):
    """A stage save log exists and cannot be applied."""

    def __init__(self) -> None:
        super().__init__(DAMAGED_COMMIT)


def commit_record_ok(record: object) -> bool:
    """True when the save log can be applied without wiping the progress record."""
    if not isinstance(record, dict):
        return False
    pointer = record.get("pointer")
    if not isinstance(pointer, dict) or pointer.get("current") not in STAGE_ORDER:
        return False
    saved = pointer.get("saved", [])
    # An unknown saved entry is kept. A value that is not a list still cannot be applied.
    if not isinstance(saved, list):
        return False
    note_rel = record.get("note")
    note_text = record.get("note_text")
    if note_rel is None and note_text is None:
        return True
    return isinstance(note_rel, str) and note_rel in _STAGE_NOTE_RELS and isinstance(note_text, str)


def journal_damaged(root: Path) -> bool:
    """True when the save log is present but is not a commit record.

    A missing file is not damage. Damage is not applied.
    """
    journal = root / STAGE_COMMIT
    if not journal.is_file():
        return False
    try:
        record = json.loads(journal.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return True
    return not commit_record_ok(record)


def raise_if_journal_damaged(root: Path) -> None:
    """Stop when the save log exists and is not a commit record.

    A missing file is not damage. The damaged file stays where it is and is
    not applied.
    """
    if journal_damaged(root):
        raise DamagedStageCommit()


_STATE_LOCK = "state.json.lock"
_LOCKS = threading.local()


def _held_locks() -> set[str]:
    held = getattr(_LOCKS, "held", None)
    if held is None:
        held = set()
        _LOCKS.held = held
    return held


def require_fcntl(module: Any = _UNSET) -> Any:
    """The POSIX ``fcntl`` module, or a clear unsupported-platform refusal.

    This module imports on every platform. Only a caller that actually takes a
    lock needs fcntl, and only then is the platform named.
    """
    resolved = fcntl if module is _UNSET else module
    if resolved is None:
        raise RuntimeError(
            "Cross-process file locking needs POSIX fcntl, which this platform "
            f"({sys.platform}) does not provide. Run the essay writer on macOS or Linux; "
            "Windows is not supported."
        )
    return resolved


@contextmanager
def state_lock(essay_id: str):
    """Exclusive cross-process lock for this sequence's state.json.

    The lock is the sibling ``state.json.lock`` and is shared by every thread
    and process that saves this sequence. ``save_state`` takes it for the
    write. A caller that does ``load_state``, changes the record, then calls
    ``save_state`` must hold this lock across that whole read-modify-write;
    the write alone cannot see an update made after the caller's read. The
    same thread may re-enter.
    """
    held = _held_locks()
    if essay_id in held:
        yield
        return
    module = require_fcntl()
    path = state_path(essay_id).with_name(_STATE_LOCK)
    refuse_repo_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        module.flock(handle.fileno(), module.LOCK_EX)
        held.add(essay_id)
        try:
            yield
        finally:
            held.discard(essay_id)
    finally:
        module.flock(handle.fileno(), module.LOCK_UN)
        handle.close()


def empty_state(essay_id: str) -> dict[str, Any]:
    return {
        "essay_id": essay_id,
        "research": {"summary": None, "full": None},
        "validations": {},
        "word": {},
        "revisions": [],
        "shelf": {},
    }


def state_path(essay_id: str):
    return work_dir(essay_id) / "state.json"


def _note_state(code: str, *, disposition: str, severity: str = "info") -> None:
    from essay_writer.diagnostics.incident import note

    note(code, severity=severity, disposition=disposition, tool="state", step="load")


class StateInspection(NamedTuple):
    """Non-raising inspection result for a sequence state.json."""

    state: dict[str, Any]
    damaged: bool


def _normalize_loaded_state(data: dict[str, Any] | None, essay_id: str) -> dict[str, Any]:
    base = empty_state(essay_id)
    if data is not None:
        if any(key not in data for key in base):
            _note_state("state-field-filled", disposition="fallback")
        if any(key not in _KNOWN_STATE_KEYS for key in data):
            _note_state("state-unknown-field", disposition="fallback")
        for key in base:
            if key in data:
                base[key] = data[key]
        for key, value in data.items():
            if key not in base:
                base[key] = value
    base["essay_id"] = essay_id
    return base


def _read_state_bytes(raw: bytes, essay_id: str) -> tuple[StateInspection, BaseException | None]:
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        _note_state("state-damaged", disposition="refuse", severity="warn")
        return StateInspection(state=empty_state(essay_id), damaged=True), exc
    if not isinstance(loaded, dict):
        _note_state("state-damaged", disposition="refuse", severity="warn")
        return StateInspection(state=empty_state(essay_id), damaged=True), None
    return StateInspection(state=_normalize_loaded_state(loaded, essay_id), damaged=False), None


def _read_state_file(path: Path, essay_id: str) -> tuple[StateInspection, BaseException | None]:
    if not path.is_file():
        return StateInspection(state=_normalize_loaded_state(None, essay_id), damaged=False), None
    return _read_state_bytes(path.read_bytes(), essay_id)


def parse_state_bytes(raw: bytes, essay_id: str) -> dict[str, Any]:
    """Decode and normalize raw ``state.json`` bytes, raising DamagedState on damage."""
    inspection, cause = _read_state_bytes(raw, essay_id)
    if inspection.damaged:
        if cause is not None:
            raise DamagedState() from cause
        raise DamagedState()
    return inspection.state


def inspect_state(essay_id: str, *, path: Path | None = None) -> StateInspection:
    """Inspect one sequence's state without raising on damage.

    Intended for read-only sequence listings and health checks. Missing files
    return an empty state with ``damaged=False``. Damaged files return
    ``damaged=True`` without rewriting the file, while still recording the
    usual incident/drift telemetry.
    """
    target = state_path(essay_id) if path is None else path
    inspection, _cause = _read_state_file(target, essay_id)
    return inspection


def load_state(essay_id: str, *, path: Path | None = None) -> dict[str, Any]:
    """Load one sequence's state.

    A missing file starts empty. A file that exists and is not a JSON object
    is damage: the sequence is not treated as empty, and the file is not
    rewritten. A missing known field is filled in memory and recorded. An
    unknown field is kept and recorded. Neither fill writes the file.
    """
    target = state_path(essay_id) if path is None else path
    inspection, cause = _read_state_file(target, essay_id)
    if inspection.damaged:
        if cause is not None:
            raise DamagedState() from cause
        raise DamagedState()
    return inspection.state


def state_file_refusal() -> dict[str, Any]:
    """Refusal when state.json exists and cannot be read as an object."""
    from essay_writer.workspace.confirm import refuse

    return refuse(
        "state",
        STATE_DAMAGED,
        next="Restore the saved essay state or start a new version before trying again.",
        wrote=False,
        stored=False,
    )


def record_damage_refusal(essay_id: str) -> dict[str, Any] | None:
    """Refusal when the state file or the stage confirm record is damaged.

    A missing file is not damage. A damaged confirm record is not applied.
    When both are damaged, the refusal names both.
    """
    reasons: list[str] = []
    try:
        load_state(essay_id)
    except DamagedState:
        reasons.append(STATE_DAMAGED)
    if journal_damaged(work_dir(essay_id)):
        reasons.append(DAMAGED_COMMIT)
    if not reasons:
        return None
    from essay_writer.workspace.confirm import refuse

    if reasons == [DAMAGED_COMMIT]:
        code = "stage"
    else:
        code = "state"
    return refuse(
        code,
        " ".join(reasons),
        next="Repair or restore the damaged essay state before trying this step again.",
        wrote=False,
        stored=False,
    )


def refusal_for_damage(exc: BaseException) -> dict[str, Any] | None:
    """Refusal for a damaged state file or confirm record. Other errors stay."""
    if isinstance(exc, DamagedState):
        return state_file_refusal()
    if isinstance(exc, DamagedStageCommit):
        from essay_writer.workspace.confirm import refuse

        reason = str(exc).strip() or DAMAGED_COMMIT
        return refuse(
            "stage",
            reason,
            next="Check the saved stage record or restore a backup, then try this step again.",
            wrote=False,
            stored=False,
        )
    return None


def guard_damaged_records[F: Callable[..., Any]](fn: F) -> F:
    """Turn a damaged state file or confirm record into a refusal."""

    @wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            refused = refusal_for_damage(exc)
            if refused is None:
                raise
            return refused

    return cast(F, wrapped)


def write_staged_state(folder: Path, state: dict[str, Any]) -> None:
    """Write a cloned sequence's state.json inside its private staging folder.

    The staging folder is published atomically via ``os.replace`` afterwards, so
    this does not touch ``last-saved.json`` or create the live sequence folder.
    """
    write_json(folder / "state.json", state, mkdir=True)


def save_state(essay_id: str, state: dict[str, Any]) -> None:
    """Write one sequence's state under the cross-process state lock.

    A caller that loads, changes, then saves the same record should hold
    :func:`state_lock` across that whole sequence, not just this call.
    """
    with state_lock(essay_id):
        write_json(state_path(essay_id), state, mkdir=True)
        number = sequence_number(essay_id)
        if number is not None:
            write_last_saved(module_code(essay_id), number)


def update_state(
    essay_id: str,
    mutator: Callable[[dict[str, Any]], Any],
) -> dict[str, Any]:
    """Load, mutate, and save one sequence's state under ``state_lock``.

    When ``mutator`` returns ``False``, the state file is not rewritten.
    """
    with state_lock(essay_id):
        state = load_state(essay_id)
        if mutator(state) is not False:
            save_state(essay_id, state)
        return state


def research_index(
    state: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, str | None]]:
    """Index stored research sources by locator alongside summary/full digests."""
    allowed: dict[str, dict[str, Any]] = {}
    digests: dict[str, str | None] = {"summary": None, "full": None}
    for depth in ("summary", "full"):
        record = (state.get("research") or {}).get(depth)
        if not isinstance(record, dict):
            continue
        digests[depth] = record.get("digest")
        for source in record.get("sources") or []:
            if isinstance(source, dict) and source.get("locator"):
                allowed[source["locator"]] = source
    return allowed, digests
