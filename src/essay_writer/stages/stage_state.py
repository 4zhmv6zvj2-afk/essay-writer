"""Progress record, save log, stage lock, and inherited stage locks.

This module owns the stage progress state machine (`Pointer`), the atomic
commit journal (`STAGE_COMMIT`), the POSIX `fcntl` stage lock, and inherited
stage 2/3 locks carried across rolled-forward sequences.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, Never, TypedDict

from essay_writer.diagnostics.incident import note
from essay_writer.stages.next_step import write_stage_next
from essay_writer.stages.stage_llm import (
    POINTER_FILE,
    STAGE_ORDER,
    brief_genre,
    stage_title,
    tracking_file,
)
from essay_writer.stages.stage_notes import note_look
from essay_writer.stages.stage_notes import note_path as note_path
from essay_writer.student_voice import say
from essay_writer.workspace.confirm import refuse
from essay_writer.workspace.durable import (
    file_lock,
    is_lock_held,
    refuse_repo_write,
    replace_text,
)
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.roll_forward import (
    load_roll_record,
    read_roll_record,
    roll_forward_lock,
    write_roll_record,
)
from essay_writer.workspace.state import (
    DAMAGED_COMMIT as DAMAGED_COMMIT,
)
from essay_writer.workspace.state import (
    STAGE_COMMIT,
)
from essay_writer.workspace.state import (
    DamagedStageCommit as DamagedStageCommit,
)
from essay_writer.workspace.state import (
    commit_record_ok as _commit_record_ok,
)
from essay_writer.workspace.state import (
    journal_damaged as _journal_damaged,
)
from essay_writer.workspace.state import (
    raise_if_journal_damaged as _raise_if_journal_damaged,
)

TOOL = "essay_stage"
INHERITED_STAGES = frozenset({"2", "3"})
_LOCK_CHOICES = frozenset({"keep", "revise", "relock"})

FO_STAGES_ROLL_FORWARD = (
    "When a copied sequence opens on stage 1, stages 1–3 run again. "
    "If the parent already saved stage 2 or 3, name the prior lock: stage number, "
    "stage title, and the parent sequence id. Ask whether to revise it or keep it. "
    "Show the Confirm card only when they revise or explicitly re-lock. "
    "Keep continues with the saved lock and does not show Confirm again for that same save."
)


def _atomic(path, text: str) -> None:
    refuse_repo_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_text(path, text)


# One file. The note body and the progress record that names it land together.
_STAGE_NOTE_RELS = frozenset(tracking_file(stage) for stage in STAGE_ORDER)
_CRASH_RECOVERED: set[str] = set()
_CRASH_RECOVERED_LOCK = threading.Lock()
_COMMIT_FILE_NAME = STAGE_COMMIT.rpartition("/")[2]
_COMMIT_TEMP_PREFIXES = (f".{_COMMIT_FILE_NAME}.", f"{_COMMIT_FILE_NAME}.")


def pointer_path(essay_id: str) -> Path:
    """Path to the stage progress record JSON for a sequence."""
    return work_dir(essay_id) / POINTER_FILE


def _commit_path(essay_id: str) -> Path:
    return work_dir(essay_id) / STAGE_COMMIT


def has_pointer_or_commit(essay_id: str) -> bool:
    """True when a sequence has a live tracking/stage.json or pending .stage.commit."""
    return pointer_path(essay_id).is_file() or _commit_path(essay_id).is_file()


def write_cloned_pointer(
    folder: Path,
    module: str,
    child: int,
    start_stage: str,
    carried: Sequence[str],
) -> Pointer:
    """Write an initialized tracking/stage.json inside a cloned sequence staging folder."""
    carried_list = [stage for stage in carried if stage in STAGE_ORDER]
    files_map: dict[str, object] = {}
    for stage in carried_list:
        stage_rel = tracking_file(stage)
        if isinstance(stage_rel, str) and (folder / stage_rel).is_file():
            files_map[stage] = f"Essay-writer/{module}/versions/{child}/{stage_rel}"
    pointer = blank_pointer()
    pointer["current"] = start_stage
    pointer["saved"] = carried_list
    pointer["files"] = files_map
    pointer["closed"] = False
    _atomic(folder / POINTER_FILE, _pointer_text(pointer))
    return pointer


def _pointer_text(body: Mapping[str, Any]) -> str:
    # A save log record is a mapping, not a Progress record. The on-disk JSON is unchanged.
    return json.dumps(body, indent=2, ensure_ascii=False) + "\n"


def _note_rel(note) -> str:
    rel = f"tracking/{note.name}"
    if rel not in _STAGE_NOTE_RELS:
        raise ValueError(rel)
    return rel


def _apply_commit(root, record: dict[str, object]) -> None:
    """Publish one save log record onto a sequence folder. The save log is removed last."""
    note_rel = record.get("note")
    note_text = record.get("note_text")
    if note_rel is not None or note_text is not None:
        if (
            not isinstance(note_rel, str)
            or note_rel not in _STAGE_NOTE_RELS
            or not isinstance(note_text, str)
        ):
            raise ValueError("stage commit note is not a tracking note")
        _atomic(root / note_rel, note_text)
    pointer = record.get("pointer")
    if not isinstance(pointer, dict):
        raise ValueError("stage commit is missing the pointer")
    _atomic(root / POINTER_FILE, _pointer_text(pointer))
    journal = root / STAGE_COMMIT
    if journal.is_file():
        journal.unlink()


def _read_commit(root) -> dict[str, object] | None:
    journal = root / STAGE_COMMIT
    if not journal.is_file() or _journal_damaged(root):
        return None
    record = json.loads(journal.read_text(encoding="utf-8"))
    if not _commit_record_ok(record):
        return None
    return record


def _replay_commit(root) -> None:
    record = _read_commit(root)
    if record is not None:
        _apply_commit(root, record)


class Pointer(TypedDict, total=False):
    current: str
    saved: list[str]
    files: dict[str, object]
    closed: bool
    revisit_open: str | None
    revisit_after_lock: bool
    room_grant: str | None
    room_lock: bool
    waiting_stage: str | None
    waiting_digest: str | None
    revision: int


_RETIRED_POINTER_FIELDS = frozenset({"chain_armed"})


class RoomFields(TypedDict):
    room_grant: str | None
    room_lock: bool


class StageResult(TypedDict, total=False):
    ok: bool
    essay_id: str
    stage: str
    step: str | None
    noop: bool
    wrote: bool
    stored: bool
    advanced: bool
    closed: bool
    submitted: bool
    refused: str
    reason: str
    digest: str
    current: str
    next: str


def blank_pointer() -> Pointer:
    """A new sequence is open on stage 1. Nothing is saved yet."""
    return {
        "current": "1",
        "saved": [],
        "files": {},
        "closed": False,
        "revisit_open": None,
        "revisit_after_lock": False,
        "room_grant": None,
        "room_lock": False,
        "waiting_stage": None,
        "waiting_digest": None,
        "revision": 0,
    }


def _clear_copied_writing(folder) -> None:
    """Drop inherited stage notes and drafts. The child writes its own."""
    for rel in _STAGE_NOTE_RELS:
        note = folder / rel
        if note.is_file() or note.is_symlink():
            note.unlink()
    drafts = folder / ".drafts"
    if drafts.is_dir():
        import shutil

        shutil.rmtree(drafts)


def init_cloned_sequence_pointer(folder) -> None:
    """Progress record init after a parent tree is copied onto a new sequence.

    Open and closed parents use the same shape. The child starts open on
    stage 1 with nothing saved. The parent's writing progress record is not kept,
    and the copied stage notes and drafts are removed so stages 1–3 run
    again from the first card. A save log copied with the tree is finished
    first, then replaced, so the child is not a torn pair. A damaged save log
    stops the copy. It is not applied and it is not set aside.
    """
    _raise_if_journal_damaged(folder)
    _replay_commit(folder)
    path = folder / POINTER_FILE
    if path.is_file():
        _atomic(path, _pointer_text(dict(blank_pointer())))
    _clear_copied_writing(folder)


def rebind_cloned_confirms(folder, essay_id: str) -> None:
    """Point copied drafts at this sequence.

    The id rewrite changes the payload, so the file hash changes with it.
    The draft file and a waiting digest still named the parent's hash, and
    that card could not be loaded on the child. The only card that hash
    still opens is the parent's. This writes the child's hash, or clears a
    waiting digest that does not belong to this sequence.
    """
    from essay_writer.workspace.fingerprint import digest as payload_digest

    root = folder / ".drafts"
    stage_map: dict[str, tuple[str, str | None]] = {}
    if root.is_dir():
        for path in list(root.rglob("*.json")):
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(record, dict):
                path.unlink()
                continue
            payload = record.get("payload")
            if not isinstance(payload, dict):
                path.unlink()
                continue
            owner = payload.get("essay_id")
            if isinstance(owner, str) and owner != essay_id:
                path.unlink()
                continue
            new_digest = payload_digest(payload)
            record["digest"] = new_digest
            record["essay_id"] = essay_id
            dest = path.with_name(f"{new_digest}.json")
            replace_text(
                dest,
                json.dumps(record, indent=2, ensure_ascii=False) + "\n",
                mkdir=True,
            )
            if dest != path and path.is_file():
                path.unlink()
            if path.parent.name == TOOL:
                stage = payload.get("stage")
                stage_map[path.stem] = (new_digest, stage if isinstance(stage, str) else None)
    pointer_path = folder / POINTER_FILE
    if not pointer_path.is_file():
        return
    try:
        data = json.loads(pointer_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict) or data.get("closed") is True:
        return
    waiting = data.get("waiting_digest")
    if not isinstance(waiting, str) or not waiting:
        return
    bound = stage_map.get(waiting)
    stage = data.get("waiting_stage")
    if bound is not None and bound[1] == stage:
        data["waiting_digest"] = bound[0]
    else:
        data["waiting_stage"] = None
        data["waiting_digest"] = None
    _atomic(pointer_path, _pointer_text(data))


def _read_pointer_data_at(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeError):
        _note_pointer("pointer-damaged", disposition="fallback", severity="warn")
        return None
    if not isinstance(data, dict):
        _note_pointer("pointer-damaged", disposition="fallback", severity="warn")
        return None
    return data


def _read_pointer_data(essay_id: str) -> dict[str, object] | None:
    return _read_pointer_data_at(pointer_path(essay_id))


def load_folder_pointer(folder: Path) -> Pointer:
    """Replay any valid commit journal on a folder, stopping on damage, then load its pointer."""
    _raise_if_journal_damaged(folder)
    _replay_commit(folder)
    data = _read_pointer_data_at(folder / POINTER_FILE)
    if data is None:
        return blank_pointer()
    return _normalize_pointer(data)


def _load_folder_pointer(folder: Path) -> Pointer:
    return load_folder_pointer(folder)


def _is_commit_temp(name: str) -> bool:
    return name.endswith(".tmp") and name.startswith(_COMMIT_TEMP_PREFIXES)


def _has_commit_temp(root) -> bool:
    tracking = root / "tracking"
    if not tracking.is_dir():
        return False
    return any(entry.is_file() and _is_commit_temp(entry.name) for entry in tracking.iterdir())


def _stage_commit_shape(root) -> Literal["absent", "orphan", "published", "both"]:
    journal = (root / STAGE_COMMIT).is_file()
    temp = _has_commit_temp(root)
    if journal and temp:
        return "both"
    if journal:
        return "published"
    if temp:
        return "orphan"
    return "absent"


def _stage_lock_path(essay_id: str):
    return work_dir(essay_id) / "tracking" / ".stage.lock"


def _note_crash_recovered(sequence: str) -> None:
    with _CRASH_RECOVERED_LOCK:
        if sequence in _CRASH_RECOVERED:
            return
        _CRASH_RECOVERED.add(sequence)
    note(
        "crash-recovered",
        severity="warn",
        disposition="fallback",
        tool="stage",
        step="commit",
        sequence=sequence,
    )


def _settle_stage_commit(essay_id: str) -> None:
    root = work_dir(essay_id)
    shape = _stage_commit_shape(root)
    if shape == "both":
        _raise_if_journal_damaged(root)
        _note_crash_recovered(essay_id)
    elif shape == "orphan":
        _note_crash_recovered(essay_id)
    elif shape != "absent" and shape != "published":
        unexpected: Never = shape
        raise AssertionError(unexpected)
    _raise_if_journal_damaged(root)
    _replay_commit(root)


def load_pointer(essay_id: str) -> Pointer:
    if not pointer_path(essay_id).is_file() and not _commit_path(essay_id).is_file():
        root = work_dir(essay_id)
        lock = _stage_lock_path(essay_id)
        if not lock.is_file():
            orphan = _stage_commit_shape(root) == "orphan"
            if orphan and not lock.is_file():
                _note_crash_recovered(essay_id)
                return blank_pointer()
            if not lock.is_file():
                return blank_pointer()
    with _pointer_lock(essay_id):
        data = _read_pointer_data(essay_id)
        if data is None:
            return blank_pointer()
        return _normalize_pointer(data)


def read_valid_pointer(essay_id: str) -> Pointer | None:
    """Replay any valid commit journal and return the pointer only when valid on disk."""
    if not has_pointer_or_commit(essay_id):
        return None
    with _pointer_lock(essay_id):
        data = _read_pointer_data(essay_id)
        if data is None or data.get("current") not in STAGE_ORDER:
            return None
        return _normalize_pointer(data)


def saved_note_look(essay_id: str, stage: str) -> str | None:
    """Final look for a stage when the progress record confirms it is saved."""
    if pointer_path(essay_id).is_file() or _commit_path(essay_id).is_file():
        saved = load_pointer(essay_id).get("saved") or []
        if stage not in saved:
            return None
    return note_look(essay_id, stage, final_only=True)


def _note_pointer(code: str, *, disposition: str, severity: str = "info") -> None:
    note(code, severity=severity, disposition=disposition, tool="stage", step="pointer")


def _keep_unnamed(
    pointer: Pointer, source: Mapping[str, Any], *, named: Mapping[str, Any] | None = None
) -> None:
    """Copy fields the named progress record keys do not cover. A later save still writes them."""
    if named is None:
        extra = {
            key: value
            for key, value in source.items()
            if key not in pointer and key not in _RETIRED_POINTER_FIELDS
        }
    else:
        extra = {
            key: value
            for key, value in source.items()
            if key not in named and key not in pointer and key not in _RETIRED_POINTER_FIELDS
        }
    if extra:
        dict.update(pointer, extra)


def _waiting_input(data: dict[str, Any]) -> Pointer:
    """The waiting fields from a raw progress record file, before the progress record is normalized."""
    view: Pointer = {}
    stage = data.get("waiting_stage")
    digest = data.get("waiting_digest")
    if isinstance(stage, str):
        view["waiting_stage"] = stage
    if isinstance(digest, str):
        view["waiting_digest"] = digest
    return view


def _normalize_pointer(data: dict[str, Any]) -> Pointer:
    """Load a progress record without writing it.

    A missing known field is filled in memory. An unknown field, including an
    unknown saved entry or file entry, is kept. A current value that is not a
    stage becomes stage 1 in memory. A saved or files value that is not a list
    or an object is left out of the loaded progress record. Each of those is recorded.
    The file on disk is unchanged until a later save.
    """
    known = blank_pointer()
    if any(key not in data for key in known):
        _note_pointer("pointer-field-filled", disposition="fallback")
    saved_raw = data.get("saved")
    files_raw = data.get("files")
    unknown = any(key not in known and key not in _RETIRED_POINTER_FIELDS for key in data)
    if isinstance(saved_raw, list) and any(
        not isinstance(item, str) or item not in STAGE_ORDER for item in saved_raw
    ):
        unknown = True
    if isinstance(files_raw, dict) and any(
        key not in STAGE_ORDER or not isinstance(value, str) for key, value in files_raw.items()
    ):
        unknown = True
    if unknown:
        _note_pointer("pointer-unknown-field", disposition="fallback")
    current = data.get("current")
    if "current" in data and current not in STAGE_ORDER:
        _note_pointer("pointer-unknown-current", disposition="fallback")
        current = "1"
    elif current not in STAGE_ORDER:
        current = "1"
    if isinstance(saved_raw, list):
        saved = list(saved_raw)
    else:
        saved = []
    if isinstance(files_raw, dict):
        files = dict(files_raw)
    else:
        files = {}
    reopen = data.get("revisit_open")
    if reopen not in {"2", "3"}:
        reopen = None
    grant = data.get("room_grant")
    if grant not in STAGE_ORDER:
        grant = None
    waiting_stage, waiting_digest = _waiting_pair(_waiting_input(data))
    result: Pointer = {
        "current": current,
        "saved": saved,
        "files": files,
        "closed": data.get("closed") is True,
        "revisit_open": reopen,
        "revisit_after_lock": data.get("revisit_after_lock") is True,
        "room_grant": grant,
        "room_lock": data.get("room_lock") is True,
        "waiting_stage": waiting_stage,
        "waiting_digest": waiting_digest,
        "revision": _revision(data),
    }
    dropped = ("saved" in data and not isinstance(saved_raw, list)) or (
        "files" in data and not isinstance(files_raw, dict)
    )
    for key, value in result.items():
        if key == "current" or key not in data:
            continue
        if data[key] != value:
            dropped = True
    if dropped:
        _note_pointer("pointer-field-dropped", disposition="fallback")
    _keep_unnamed(result, data)
    return result


def room_state(pointer: Pointer) -> RoomFields:
    """The room press still on the progress record. A card tap leaves both empty."""
    grant = pointer.get("room_grant")
    if grant not in STAGE_ORDER:
        grant = None
    return {"room_grant": grant, "room_lock": pointer.get("room_lock") is True}


def room_after_card_save(pointer: Pointer, stage: str) -> RoomFields:
    """A room press saves only the stage it named. The next stage needs its own press."""
    state = room_state(pointer)
    if state["room_grant"] == stage:
        return {"room_grant": None, "room_lock": True}
    return {"room_grant": None, "room_lock": False}


def saved_after_confirm(pointer: Pointer, stage: str) -> list[str]:
    """One confirm stores this stage only. The next stage is not appended."""
    saved = list(pointer["saved"])
    if stage not in saved:
        saved.append(stage)
    return saved


def room_blocks(pointer: Pointer, stage: str) -> bool:
    """True when a room press for another stage, or a used press, is not this stage's Confirm."""
    state = room_state(pointer)
    if state["room_lock"] and state["room_grant"] != stage:
        return True
    return state["room_grant"] is not None and state["room_grant"] != stage


def _waiting_pair(pointer: Pointer) -> tuple[str | None, str | None]:
    stage = pointer.get("waiting_stage")
    digest = pointer.get("waiting_digest")
    if stage not in STAGE_ORDER or not isinstance(digest, str) or len(digest) != 64:
        return None, None
    return stage, digest


def waiting_digest(pointer: Pointer, stage: str) -> str | None:
    """Digest of the draft that wrote the current note for this stage."""
    waiting_stage, digest = _waiting_pair(pointer)
    if waiting_stage != stage:
        return None
    return digest


def _revision(pointer: Mapping[str, Any]) -> int:
    value = pointer.get("revision")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


@contextmanager
def _pointer_lock(essay_id: str):
    """One exclusive lock for the note and progress record on this sequence."""
    lock_path = _stage_lock_path(essay_id)
    if is_lock_held(lock_path):
        _raise_if_journal_damaged(work_dir(essay_id))
        yield
        return
    with file_lock(lock_path):
        _settle_stage_commit(essay_id)
        yield


def stage_lock(essay_id: str):
    """Exclusive lock for this sequence's note and progress record."""
    return _pointer_lock(essay_id)


def _rolls_backward(fresh: Pointer, proposed: Pointer) -> bool:
    """True when proposed drops a saved stage or moves current to an earlier stage."""
    fresh_saved = [item for item in fresh.get("saved") or [] if item in STAGE_ORDER]
    proposed_saved = [item for item in proposed.get("saved") or [] if item in STAGE_ORDER]
    if any(item not in proposed_saved for item in fresh_saved):
        return True
    if fresh.get("closed") is True and proposed.get("closed") is not True:
        return True
    fresh_at = fresh.get("current")
    proposed_at = proposed.get("current")
    if fresh_at in STAGE_ORDER and proposed_at in STAGE_ORDER:
        return STAGE_ORDER.index(proposed_at) < STAGE_ORDER.index(fresh_at)
    return False


def commit_pointer(
    essay_id: str,
    base: Pointer,
    proposed: Pointer,
    *,
    note=None,
    note_text: str | None = None,
) -> Pointer | None:
    """Commit the note and progress record only while base is still the progress record on disk.

    The revision loaded with base must still be the revision on disk. A newer
    writer has already moved the sequence, so this write is skipped. Proposed
    current and saved are not allowed to move backward from what is on disk.
    The note and the progress record are written into one save log file first. A crash
    between the live files is finished from that save log on the next lock.
    """
    with _pointer_lock(essay_id):
        fresh = load_pointer(essay_id)
        if _revision(fresh) != _revision(base):
            return None
        if _rolls_backward(fresh, proposed):
            return None
        stored: Pointer = {**proposed}
        known = blank_pointer()
        _keep_unnamed(stored, base, named=known)
        stored["revision"] = _revision(fresh) + 1
        record: dict[str, object] = {"pointer": stored}
        if note is not None and note_text is not None:
            record["note"] = _note_rel(note)
            record["note_text"] = note_text
        _atomic(_commit_path(essay_id), _pointer_text(record))
        _apply_commit(work_dir(essay_id), record)
        return stored


def stage_payload(essay_id: str, stage: str, look: str) -> dict[str, object]:
    """Base confirm payload for one stage call."""
    return {"essay_id": essay_id, "stage": stage, "look": look}


def record_waiting_card(
    essay_id: str,
    pointer: Pointer,
    stage: str,
    digest: str,
    *,
    revisit: bool = False,
    note=None,
    note_text: str | None = None,
) -> Pointer | None:
    """Record a waiting preview card (and revisit state when open) under the stage lock."""
    proposed: Pointer = {**pointer}
    proposed["waiting_stage"] = stage
    proposed["waiting_digest"] = digest
    if revisit:
        proposed["revisit_open"] = stage
        if stage == "2":
            proposed["revisit_after_lock"] = True
    return commit_pointer(essay_id, pointer, proposed, note=note, note_text=note_text)


def clear_waiting_card(essay_id: str, pointer: Pointer, stage: str) -> Pointer:
    """Clear a waiting card for this stage before a direct save (such as inherited keep)."""
    if pointer.get("waiting_stage") != stage:
        return pointer
    cleared: Pointer = {**pointer}
    cleared["waiting_stage"] = None
    cleared["waiting_digest"] = None
    refreshed = commit_pointer(essay_id, pointer, cleared, note=None, note_text=None)
    return refreshed if refreshed is not None else pointer


def revisit_save_pointer(pointer: Pointer, stage: str, note_rel: str) -> Pointer:
    """Next progress record after saving a stage 2 or 3 revisit inside the revisit window."""
    files = dict(pointer["files"])
    files[stage] = note_rel
    return {
        "current": "5",
        "saved": saved_after_confirm(pointer, stage),
        "files": files,
        "closed": False,
        "revisit_open": None,
        "revisit_after_lock": stage == "2",
        "waiting_stage": None,
        "waiting_digest": None,
        **room_after_card_save(pointer, stage),
    }


def advance_pointer(
    pointer: Pointer,
    stage: str,
    following: str | None,
    note_rel: str,
    *,
    card_save: bool,
) -> Pointer:
    """Next progress record after saving a stage and advancing (or closing on stage 10)."""
    files = dict(pointer["files"])
    files[stage] = note_rel
    room = room_after_card_save(pointer, stage) if card_save else room_state(pointer)
    return {
        "current": following if following else stage,
        "saved": saved_after_confirm(pointer, stage),
        "files": files,
        "closed": following is None,
        "revisit_open": None,
        "revisit_after_lock": False,
        "waiting_stage": None,
        "waiting_digest": None,
        **room,
    }


def grant_room(essay_id: str, pointer: Pointer, stage: str) -> Pointer | None:
    """Record this stage's press without rewriting current or saved from a stale read."""
    proposed: Pointer = {**pointer}
    proposed["room_grant"] = stage
    proposed["room_lock"] = False
    return commit_pointer(essay_id, pointer, proposed)


def revisit_window(pointer: Pointer) -> bool:
    """After critical review is saved and before stage 5 is saved, the plan may be opened again."""
    return (
        pointer.get("closed") is not True
        and pointer.get("current") == "5"
        and "critical-review" in pointer.get("saved", [])
        and "5" not in pointer.get("saved", [])
    )


def in_first_draft(essay_id: str) -> bool:
    """True after critical review is saved and before stage 5 is saved."""
    pointer = load_pointer(essay_id)
    return pointer.get("current") == "5" and "5" not in pointer.get("saved", [])


def snapshot_inherited_locks(
    folder: Path,
    parent_essay_id: str,
    *,
    start_stage: str = "1",
) -> None:
    """Remember parent saves on stages 2–3 before the child progress record is reset.

    Honours WAL commit-journal replay and damaged-journal checks through the
    stage progress loader, and reads final looks through ``stage_notes.note_look``.
    Stages already carried forward by ``start_stage > "1"`` are not left as
    unresolved inherited locks.
    """
    pointer = (
        load_pointer(parent_essay_id)
        if folder == work_dir(parent_essay_id)
        else _load_folder_pointer(folder)
    )
    carried = (
        frozenset(STAGE_ORDER[: STAGE_ORDER.index(start_stage)])
        if start_stage in STAGE_ORDER
        else frozenset()
    )
    saved = [
        item
        for item in pointer.get("saved") or []
        if item in INHERITED_STAGES and item not in carried
    ]
    if not saved:
        existing = read_roll_record(folder)
        if isinstance(existing, dict) and existing.get("inherited_locks"):
            existing = dict(existing)
            existing.pop("inherited_locks", None)
            write_roll_record(folder, existing)
        return
    genre = brief_genre(parent_essay_id)
    locks: list[dict[str, Any]] = []
    for stage in saved:
        look = (note_look(parent_essay_id, stage, final_only=True, folder=folder) or "").strip()
        if not look:
            continue
        locks.append(
            {
                "stage": stage,
                "title": stage_title(stage, genre),
                "essay_id": parent_essay_id,
                "look": look,
            }
        )
    if not locks:
        existing = read_roll_record(folder)
        if isinstance(existing, dict) and existing.get("inherited_locks"):
            existing = dict(existing)
            existing.pop("inherited_locks", None)
            write_roll_record(folder, existing)
        return
    record = read_roll_record(folder) or {}
    record["inherited_locks"] = locks
    record["parent_essay_id"] = parent_essay_id
    record.setdefault("papers", [])
    record["essay_id"] = parent_essay_id
    write_roll_record(folder, record)


def inherited_locks(essay_id: str) -> list[dict[str, Any]]:
    """Normalized inherited stage 2/3 lock rows recorded for a rolled-forward sequence."""
    record = load_roll_record(essay_id)
    if not isinstance(record, dict):
        return []
    shown: list[dict[str, Any]] = []
    for row in record.get("inherited_locks") or []:
        if not isinstance(row, dict):
            continue
        stage = row.get("stage")
        look = row.get("look")
        if stage not in INHERITED_STAGES or not isinstance(look, str) or not look.strip():
            continue
        shown.append(
            {
                "stage": stage,
                "title": row.get("title")
                if isinstance(row.get("title"), str)
                else stage_title(stage),
                "essay_id": row.get("essay_id") if isinstance(row.get("essay_id"), str) else "",
                "look": look.strip(),
                "resolved": row.get("resolved") is True,
            }
        )
    return shown


def inherited_lock_pending(essay_id: str, stage: str | None) -> dict[str, Any] | None:
    """Unresolved inherited lock row for this stage, or None."""
    if not stage:
        return None
    for row in inherited_locks(essay_id):
        if row["stage"] == stage and row.get("resolved") is not True:
            return row
    return None


def resolve_inherited_lock(essay_id: str, stage: str) -> None:
    """Mark an inherited lock row resolved on the sequence's roll-forward record."""
    folder = work_dir(essay_id)
    with roll_forward_lock(essay_id):
        record = read_roll_record(folder) or {}
        rows = record.get("inherited_locks")
        if not isinstance(rows, list):
            return
        for row in rows:
            if isinstance(row, dict) and row.get("stage") == stage:
                row["resolved"] = True
        write_roll_record(folder, record)


def prior_saved_lock_line(row: dict[str, Any]) -> str:
    parent = row.get("essay_id") or "the parent sequence"
    return f"{row['title']} was already saved on {parent}."


def prior_saved_lock_ask(essay_id: str, stage: str, row: dict[str, Any]) -> dict[str, Any]:
    """Name the prior parent save and ask revise vs keep. No Confirm card."""
    lead = prior_saved_lock_line(row)
    body: dict[str, Any] = {
        "ok": True,
        "essay_id": essay_id,
        "stage": stage,
        "stage_title": row.get("title") or stage_title(stage),
        "step": "preview",
        "prior_saved_lock": {
            "stage": row["stage"],
            "title": row["title"],
            "essay_id": row.get("essay_id"),
            "look": row["look"],
        },
        "inherited_lock_preview": row["look"],
        "lock_choices": ["revise", "keep", "relock"],
        "wrote": False,
        "stored": False,
        "advanced": False,
        "waiting_confirm": False,
    }
    write_stage_next(
        body,
        say(
            f"{lead} Revise it, keep it and continue, or re-lock it with Confirm. "
            "Call essay_stage with lockChoice revise, keep, or relock. "
            "Confirm appears only on revise or relock."
        ),
    )
    body.pop("card", None)
    body.pop("cardAction", None)
    body.pop("previewFingerprint", None)
    return body


def attach_inherited_lock_ask(
    body: dict[str, Any],
    essay_id: str,
    stage: str,
    row: dict[str, Any],
) -> dict[str, Any]:
    """Attach the prior-saved-lock ask onto a stage advance reply and drop any Confirm card."""
    ask = prior_saved_lock_ask(essay_id, stage, row)
    body.pop("card", None)
    body.pop("cardAction", None)
    body.pop("previewFingerprint", None)
    body.pop("explicit_end", None)
    inherited = ask.get("next")
    write_stage_next(body, inherited if isinstance(inherited, str) else "")
    body["prior_saved_lock"] = ask["prior_saved_lock"]
    body["inherited_lock_preview"] = ask["inherited_lock_preview"]
    body["lock_choices"] = ask["lock_choices"]
    body["waiting_confirm"] = False
    return body


def lock_choice_refusal(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, str) or value.strip() not in _LOCK_CHOICES:
        return refuse(
            "lock-choice",
            "lockChoice must be revise, keep, or relock.",
            next="Say whether to revise, keep, or relock the earlier decision, then try again.",
        )
    return None


def merge_inherited_look(inherited: str, text: str) -> str:
    """Carry the parent inherited lock alongside student text without duplicating it."""
    if not inherited:
        return text
    if not text.strip():
        return inherited
    if inherited.casefold() in text.casefold():
        return text
    return f"{inherited}\n{text}".strip()


def seed_inherited_look(essay_id: str, stage: str, text: str) -> str:
    """New version from the edited file look carries parent entry locks, not Basics alone."""
    row = inherited_lock_pending(essay_id, stage)
    if row is None:
        return text
    return merge_inherited_look(row["look"], text)
