"""Module lists, archive, and sequence clones.

Continue shows the last saved sequence id. Archive, unarchive, and delete
list the module code only. Uploads, the brief, and KB1 paper notes stay on
the module. Everything else is copied onto a new sequence and then updated.
The writing progress record is not kept on that copy, whether the parent is open
or closed. The child starts open on stage 1 with no saved stages, so
stages 1–3 run again. Research and papers stay. The previous final is
parked under reference/.

Delete then asks where. grokbot clears this essay workspace. local clears
named Word and zip copies on the student's computer. both clears both.
Omitting where stays workspace-only. Local files are not searched for.
A sequence id removes only that sequence. The brief, uploads, and the
other sequences stay. where both reuses Mac copies already stored for
that sequence, or across the sequences when the whole module is removed,
and asks for a path only when those files are not there.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from essay_writer.specialists.grok_bot import (
    accept_card_pick,
    delete_confirm_card,
    sequence_delete_speech,
)
from essay_writer.stages import stage_state as _stage_state
from essay_writer.stages.next_step import saved_next
from essay_writer.stages.stage_llm import STAGE_TITLES, brief_genre, stage_title, tracking_file
from essay_writer.stages.stage_state import (
    DAMAGED_COMMIT,
    DamagedStageCommit,
    init_cloned_sequence_pointer,
    read_valid_pointer,
    rebind_cloned_confirms,
    snapshot_inherited_locks,
)
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.student_voice import say, speak
from essay_writer.word.docx_primitives import (
    replace_sequence_token as _replace_token,
)
from essay_writer.word.docx_primitives import (
    rewrite_docx_token,
)
from essay_writer.word.review_state import eqr_verdict, essay_record_fingerprint
from essay_writer.word.saved_draft import load_draft_json
from essay_writer.workspace.confirm import (
    NO_MATCHING_DRAFT,
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    guard_write_door,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.durable import replace_text, repo_save_refused
from essay_writer.workspace.fingerprint import digest, file_sha256
from essay_writer.workspace.new_version import (
    apply_cloned_start_stage,
    inspect_parent_start_options,
    normalize_start_stage,
    parent_stage9_carry_ready,
    shape_cloned_child,
)
from essay_writer.workspace.paths import (
    ESSAY_ID,
    archived_path,
    essay_dir,
    essay_id_error,
    is_archived,
    kb1_module_dir,
    kb1_root,
    kb1_sequence_dir,
    last_saved_path,
    read_last_saved,
    refuse_internal_volume,
    sequence_dir,
    sequence_numbers,
    uploads_dir,
    uploads_root,
    workspace_root,
    write_last_saved,
)
from essay_writer.workspace.state import (
    DamagedState,
    empty_state,
    folder_state_path,
    guard_damaged_records,
    inspect_state,
    load_state,
    save_state,
    state_lock,
    write_staged_state,
)

SEQUENCE_NEW = "essay_version_new"
ARCHIVE = "essay_project_archive"
UNARCHIVE = "essay_project_unarchive"
DELETE = "essay_project_delete"
WHERE_GROKBOT = "grokbot"
WHERE_LOCAL = "local"
WHERE_BOTH = "both"
WHERE_CHOICES = frozenset({WHERE_GROKBOT, WHERE_LOCAL, WHERE_BOTH})
WHERE_LABELS = {
    WHERE_GROKBOT: "Essay workspace only",
    WHERE_LOCAL: "Copies on your computer only",
    WHERE_BOTH: "Essay workspace and copies on your computer",
}
LOCAL_SUFFIXES = frozenset({".docx", ".zip"})
LOCAL_REMOVAL_SENTENCE = "files on your computer will be removed"
DELETE_RESIDUAL_ID = "local-path-discovery"
DELETE_RESIDUAL = (
    "essay_project_delete does not search the Mac or Documents. "
    "A sequence delete with where both reuses Word and zip paths already stored for that sequence, "
    "and the default Mac handoff names for that sequence, when this computer can already see those files. "
    "If those files are not there, the front office asks for the full path. "
    "A module delete with where both gathers those saved and default paths across the sequences in the module, "
    "and asks for a path only when none of them are there. "
    "A path the caller names is the list. "
    "A file is removed only when this computer can already see that regular .docx or .zip. "
    "When the server runs on this computer and the Mac folder is not mounted, those copies stay until a path this computer can see is named. "
    "ESSAY_WRITER_MAC_DIR is not scanned."
)
LEAVE_BEHIND_NOTICE = say(
    "Word and zip copies on your computer stay unless you name each full path "
    "this computer can already see and choose copies on your computer only or both. "
    "If the Mac folder is not mounted here, those copies stay until you name a path this computer can open."
)


def sequence_id(module: str, number: int) -> str:
    return f"{module}-{number}"


def module_sequence_label(
    module: str,
    number: int | None = None,
    *,
    sequence: str | None = None,
) -> str:
    """User-visible module + sequence id. Bare module only when no sequence exists yet."""
    if isinstance(sequence, str) and sequence.strip():
        return sequence.strip()
    if number is not None:
        return sequence_id(module, number)
    return module


def parse_sequence_id(value: object) -> tuple[str, int] | None:
    if not isinstance(value, str) or "-" not in value:
        return None
    module, _, raw = value.rpartition("-")
    if essay_id_error(module) or not raw.isdigit() or int(raw) < 1:
        return None
    return module, int(raw)


def strip_duplicate_card_ids(row: dict[str, Any]) -> dict[str, Any]:
    """Student-facing rows: one card id, not bare module plus the same sequence twice."""
    essay_id = row.get("essay_id")
    if isinstance(essay_id, str):
        if row.get("module") == essay_id or parse_sequence_id(essay_id):
            row.pop("module", None)
    version = row.get("version_id")
    if isinstance(version, str) and version == essay_id:
        row.pop("version_id", None)
    return row


def modules_on_disk() -> list[str]:
    found: set[str] = set()
    for folder in (workspace_root() / "Essay-writer", uploads_root(), kb1_root()):
        if not folder.is_dir():
            continue
        for child in folder.iterdir():
            if child.is_dir() and ESSAY_ID.fullmatch(child.name):
                found.add(child.name)
    return sorted(found)


def stage_name(state: dict[str, Any]) -> str:
    if state.get("shelf"):
        return "shelved"
    if state.get("revisions"):
        return "revised"
    if state.get("user_feedback"):
        return "user-feedback"
    if state.get("word"):
        return "word"
    validations = state.get("validations") or {}
    if any(isinstance(item, dict) and item.get("ok") for item in validations.values()):
        return "validated"
    research = state.get("research") or {}
    if research.get("summary") or research.get("full"):
        return "research"
    return "open"


def empty_sequence_state(
    module: str, number: int, *, parent: str | None, reason: str
) -> dict[str, Any]:
    state = empty_state(sequence_id(module, number))
    state["sequence"] = number
    state["sequence_id"] = sequence_id(module, number)
    state["branched_from"] = parent
    state["branch_reason"] = reason
    state["reference_index"] = []
    state["unresolved_references"] = []
    return state


def _module_error(module: object) -> str | None:
    if not isinstance(module, str):
        return "Name the module code, such as MOD1011AA."
    return essay_id_error(module)


def _roll_forward_fields(module: str, numbers: list[int]) -> dict[str, Any]:
    if not numbers:
        return {}
    child = max(numbers) + 1
    child_id = sequence_id(module, child)
    sequences = [sequence_id(module, number) for number in numbers]
    return {
        "roll_forward_ask": True,
        "sequence_pick": False,
        "versions": sequences,
        "next_sequence_id": child_id,
        "roll_forward_next": say(
            f"You can keep working on the last-saved sequence, or start the next one. "
            f"To start the next one, pick which {module} sequence to copy. "
            f"The next id will be {child_id}."
        ),
    }


_MAX_CONTINUE_TITLE = 120
_MAX_DRAFT_JSON_BYTES = 5 * 1024 * 1024
_MAX_BRIEF_HEAD_CHARS = 8192
_MAX_BRIEF_SCAN_LINES = 60
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]+")
_BRIEF_TITLE_LINE = re.compile(
    r"^\s*(?:[-*•]\s+)?(?:\*{1,2}|_{1,2})?"
    r"(?:(?:essay|report|assignment|project|module|assessment)\s+)?title"
    r"(?:\*{1,2}|_{1,2})?\s*[:\-–—](?:(?:\*{1,2}|_{1,2})\s+|\s*)(.+?)\s*$",
    re.IGNORECASE,
)
_BRIEF_HEADING_LINE = re.compile(r"^\s*(#{1,2})\s+(.+?)\s*$")
_PLACEHOLDER_CONTINUE_TITLES = frozenset(
    {
        "draft",
        "final",
        "untitled",
        "title",
        "brief",
        "assignment brief",
        "module brief",
        "assessment brief",
        "essay",
        "report",
        "diary",
        "reflective diary",
        "instructions",
        "overview",
        "module overview",
        "tbd",
        "n/a",
        "none",
    }
)


def _strip_md_wrapper(text: str) -> str:
    cleaned = text.strip().rstrip("#").strip()
    for wrapper in ("**", "__", "*", "_", "`"):
        if (
            len(cleaned) > 2 * len(wrapper)
            and cleaned.startswith(wrapper)
            and cleaned.endswith(wrapper)
        ):
            cleaned = cleaned[len(wrapper) : -len(wrapper)].strip()
    return cleaned


def _clean_continue_title(value: object, *, module: str = "") -> str:
    """Return a short, single-line, scrubbed title or empty string if absent/placeholder."""
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(_CONTROL_CHARS.sub(" ", value).split())
    if not cleaned:
        return ""
    cleaned = " ".join(say(cleaned).split()).strip(" \t\r\n")
    if not cleaned:
        return ""
    folded = cleaned.casefold()
    if folded in _PLACEHOLDER_CONTINUE_TITLES or (module and folded == module.casefold()):
        return ""
    if not any(ch.isalnum() for ch in cleaned):
        return ""
    if len(cleaned) > _MAX_CONTINUE_TITLE:
        cut = cleaned[: _MAX_CONTINUE_TITLE - 1].rstrip()
        if " " in cut and cut.rfind(" ") >= _MAX_CONTINUE_TITLE // 2:
            cut = cut[: cut.rfind(" ")].rstrip(" ,;:-")
        cleaned = f"{cut}…"
    return cleaned


def _brief_continue_title(module: str) -> str:
    """Extract an explicit Title line or clean heading from brief.md / brief.txt."""
    root = essay_dir(module)
    for name in ("brief.md", "brief.txt"):
        path = root / name
        if not path.is_file():
            continue
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                head = handle.read(_MAX_BRIEF_HEAD_CHARS)
        except OSError:
            continue
        heading_h1 = ""
        heading_h2 = ""
        for line in head.splitlines()[:_MAX_BRIEF_SCAN_LINES]:
            match = _BRIEF_TITLE_LINE.match(line)
            if match:
                titled = _clean_continue_title(_strip_md_wrapper(match.group(1)), module=module)
                if titled:
                    return titled
            heading = _BRIEF_HEADING_LINE.match(line)
            if heading:
                level, raw = heading.group(1), heading.group(2)
                candidate = _clean_continue_title(_strip_md_wrapper(raw), module=module)
                if candidate:
                    if level == "#" and not heading_h1:
                        heading_h1 = candidate
                    elif level == "##" and not heading_h2:
                        heading_h2 = candidate
        if heading_h1:
            return heading_h1
        if heading_h2:
            return heading_h2
    return ""


def _continue_title(module: str, saved: int, state: dict[str, Any]) -> str:
    """Stored title from sequence draft.json, state.json, or module brief."""

    draft_obj = load_draft_json(folder=sequence_dir(module, saved), max_bytes=_MAX_DRAFT_JSON_BYTES)
    if isinstance(draft_obj, dict):
        found = _clean_continue_title(draft_obj.get("title"), module=module)
        if found:
            return found

    saved_pack = state.get("saved_pack")
    if isinstance(saved_pack, dict):
        for key in ("title", "assessment"):
            found = _clean_continue_title(saved_pack.get(key), module=module)
            if found:
                return found

    for key in ("title", "topic"):
        found = _clean_continue_title(state.get(key), module=module)
        if found:
            return found

    research = state.get("research")
    if isinstance(research, dict):
        for slot in ("full", "summary"):
            entry = research.get(slot)
            if isinstance(entry, dict):
                for key in ("title", "topic"):
                    found = _clean_continue_title(entry.get(key), module=module)
                    if found:
                        return found

    return _brief_continue_title(module)


def _continue_writing_stage(module: str, saved: int, saved_id: str) -> tuple[str, str] | None:
    """Read current writing stage and human-readable label from tracking/stage.json."""

    try:
        data = read_valid_pointer(saved_id)
    except (DamagedStageCommit, OSError):
        return None
    if data is None:
        return None
    current = data.get("current")
    if not isinstance(current, str) or current not in STAGE_ORDER:
        return None
    try:
        genre = brief_genre(saved_id)
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError):
        genre = None
    if genre in {"essay", "report", "diary"}:
        label = stage_title(current, genre)
    else:
        label = STAGE_TITLES[current]
    return current, label


def _continue_updated_at(module: str, saved: int) -> str | None:
    """ISO-8601 UTC timestamp from the newest existing state/tracking file mtime."""
    folder = sequence_dir(module, saved)
    candidates: list[Path] = [folder_state_path(folder)]
    tracking = folder / "tracking"
    if tracking.is_dir():
        try:
            for child in tracking.iterdir():
                if not child.name.startswith("."):
                    candidates.append(child)
        except OSError:
            pass
    newest: float | None = None
    for path in candidates:
        try:
            if not path.is_file():
                continue
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if newest is None or mtime > newest:
            newest = mtime
    if newest is None:
        return None
    try:
        return datetime.fromtimestamp(newest, tz=UTC).replace(microsecond=0).isoformat()
    except (OSError, OverflowError, ValueError):
        return None


def _continue_row(module: str) -> dict[str, Any]:
    """One continue line. Say this to the user."""
    numbers = sequence_numbers(module)
    sequential = numbers[-1] if numbers else None
    saved = read_last_saved(module)
    if saved is None and sequential is None:
        return strip_duplicate_card_ids(
            {
                "essay_id": module,
                "next": say(f"I can't find a sequence for {module}. Start a new one?"),
            }
        )
    if saved is None:
        if sequential is None:
            raise RuntimeError("a saved sequence needs a sequential id")
        sequential_id = sequence_id(module, sequential)
        continue_row = {
            "module": module,
            "essay_id": sequential_id,
            "last_sequential_id": sequential_id,
            "last_sequential": sequential,
            "next": say(
                f"I don't have a last-saved sequence for {module}. "
                f"The last sequential id is {sequential_id}. "
                "Name the sequence, or start a new one?"
            ),
        }
        continue_row.update(_roll_forward_fields(module, numbers))
        return strip_duplicate_card_ids(continue_row)
    saved_id = sequence_id(module, saved)
    inspection = inspect_state(saved_id)
    row: dict[str, Any] = {
        "module": module,
        "essay_id": saved_id,
        "version_id": saved_id,
        "version": saved,
    }
    if inspection.damaged:
        row["state"] = "unreadable"
        row["next"] = say(
            f"I can't read the saved state for {saved_id}, "
            "so I won't treat it as ready to continue."
        )
    else:
        row["stage"] = stage_name(inspection.state)
        writing = _continue_writing_stage(module, saved, saved_id)
        if writing is not None:
            row["writing_stage"], row["stage_title"] = writing
        title = _continue_title(module, saved, inspection.state)
        if title:
            row["title"] = title
        updated_at = _continue_updated_at(module, saved)
        if updated_at is not None:
            row["updated_at"] = updated_at
    if sequential is not None and sequential != saved:
        row["last_sequential_id"] = sequence_id(module, sequential)
        row["last_sequential"] = sequential
    row.update(_roll_forward_fields(module, numbers))
    return strip_duplicate_card_ids(row)


def _roll_forward_view(module: str) -> dict[str, Any]:
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to roll forward again.",
        )
    if is_archived(module):
        return refuse(
            "projects",
            f"{module} is archived. Unarchive it before roll-forward.",
            next=f"Unarchive {module} first, then ask to roll forward again.",
        )
    numbers = sequence_numbers(module)
    if not numbers:
        return refuse(
            "projects",
            f"I can't find a sequence for {module}. Start a new one in this chat?",
            next=f"Start a new sequence for {module} in this chat first.",
        )
    child_id = sequence_id(module, max(numbers) + 1)
    sequences = [sequence_id(module, number) for number in numbers]
    return strip_duplicate_card_ids(
        {
            "ok": True,
            "view": "roll-forward",
            "module": module,
            "essay_id": module_sequence_label(module, numbers[-1]),
            "sequence_pick": True,
            "versions": sequences,
            "next_sequence_id": child_id,
            "next": say(
                f"Pick which {module} sequence to copy. "
                f"I will start {child_id} as the next id on that module."
            ),
        }
    )


def essay_projects(view: str, module: str | None = None) -> dict[str, Any]:
    """Lists for the opening choice. Continue uses sequence ids. The others use module codes."""
    if view == "roll-forward":
        if not isinstance(module, str) or not module.strip():
            return refuse(
                "projects",
                "Name the module code for roll-forward.",
                next="Give the module code you want to roll forward, then try again.",
            )
        return _roll_forward_view(module.strip())
    if view not in {"continue", "archive", "delete", "unarchive"}:
        return refuse(
            "projects",
            "view must be continue, roll-forward, archive, delete, or unarchive.",
            next="Send view as continue, roll-forward, archive, delete, or unarchive.",
        )
    if view == "continue":
        rows = [_continue_row(module) for module in modules_on_disk() if not is_archived(module)]
        return {
            "ok": True,
            "view": view,
            "rows": rows,
            "next": say(
                "A new essay starts as a new sequence. "
                "Continue only a sequence this student names. "
                "Do not continue a leftover module they did not name, and do not delete it."
            ),
        }
    if view == "unarchive":
        modules = [module for module in modules_on_disk() if is_archived(module)]
    else:
        modules = [module for module in modules_on_disk() if not is_archived(module)]
    return {"ok": True, "view": view, "modules": modules}


def _owned_tree(path: Path, root: Path) -> Path | None:
    if root.is_symlink() or path.is_symlink():
        return None
    try:
        rel = path.relative_to(root)
    except ValueError:
        return None
    if not rel.parts or ".." in rel.parts:
        return None
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return None
    if not path.exists():
        return None
    resolved = path.resolve()
    base = root.resolve()
    if resolved == base or not resolved.is_relative_to(base):
        return None
    return resolved


def _remove_tree(path: Path, root: Path) -> None:
    target = _owned_tree(path, root)
    if target is not None:
        shutil.rmtree(target)


def tree_pin(root: Path) -> list[dict[str, str]]:
    """Relative path and sha256 for every file under root. Missing roots pin nothing."""
    if not root.is_dir():
        return []
    pins: list[dict[str, str]] = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative_parts = path.relative_to(root).parts
        if any(part.startswith(".") for part in relative_parts):
            continue
        pins.append({"path": path.relative_to(root).as_posix(), "sha256": file_sha256(path)})
    return pins


def parent_tree_pin(module: str, parent_number: int | None) -> list[dict[str, str]]:
    """Files on the parent sequence, including its KB1 sequence notes."""
    if parent_number is None:
        return []
    pins: list[dict[str, str]] = []
    prefix = f"versions/{parent_number}"
    for item in tree_pin(sequence_dir(module, parent_number)):
        pins.append({"path": f"{prefix}/{item['path']}", "sha256": item["sha256"]})
    kb1_prefix = f"KB1/versions/{parent_number}"
    for item in tree_pin(kb1_sequence_dir(module, parent_number)):
        pins.append({"path": f"{kb1_prefix}/{item['path']}", "sha256": item["sha256"]})
    return pins


def _snapshot(module: str) -> dict[str, Any]:
    numbers = sequence_numbers(module)
    return {
        "module": module,
        "versions": [sequence_id(module, number) for number in numbers],
        "uploads": uploads_dir(module).is_dir(),
        "brief": any(
            (essay_dir(module) / name).is_file() for name in ("brief.md", "brief.txt", "brief.docx")
        ),
        "kb1": kb1_module_dir(module).is_dir(),
    }


def _delete_pin(module: str) -> dict[str, Any]:
    """Sequence ids plus the real files under uploads, the brief, and KB1.

    Paper notes live in the KB1 module folder and under Essay-writer/<module>/kb1.
    Both are part of the drafted list. Confirm removes that list, not a note
    that appeared after the draft.
    """
    brief_root = essay_dir(module)
    brief_pins: list[dict[str, str]] = []
    for name in ("brief.md", "brief.txt", "brief.docx"):
        path = brief_root / name
        if path.is_file():
            brief_pins.append({"path": name, "sha256": file_sha256(path)})
    kb1 = tree_pin(kb1_module_dir(module))
    for item in tree_pin(brief_root / "kb1"):
        kb1.append({"path": f"kb1/{item['path']}", "sha256": item["sha256"]})
    return {
        "module": module,
        "versions": [sequence_id(module, number) for number in sequence_numbers(module)],
        "uploads": tree_pin(uploads_dir(module)),
        "brief": brief_pins,
        "kb1": kb1,
        "sequence_files": {
            sequence_id(module, number): tree_pin(sequence_dir(module, number))
            for number in sequence_numbers(module)
        },
    }


def archive_module_direct(module: str) -> dict[str, Any]:
    """Archive a module atomically via archived.json without creating legacy .drafts/ files."""
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to archive it again.",
        )
    mod_dir = essay_dir(module)
    if mod_dir.is_symlink():
        raise OSError("Module folder cannot be a symlink.")
    blocked = guard_write_door(mod_dir)
    if blocked:
        return blocked
    if module not in modules_on_disk():
        return refuse(
            "archive",
            f"{module} is not on disk.",
            next="Check your module list and choose a module that exists before archiving.",
        )
    if is_archived(module):
        return refuse(
            "archive",
            f"{module} is already archived.",
            next="No change is needed; unarchive the module if you want to work on it again.",
        )
    path = archived_path(module)
    if path.is_symlink():
        raise OSError("Archive marker cannot be a symlink.")
    snapshot = _snapshot(module)
    marker = {
        "module": module,
        "archived_at": now(),
        "versions": snapshot["versions"],
    }
    replace_text(path, json.dumps(marker, indent=2) + "\n", mkdir=True)
    return {
        "ok": True,
        "module": module,
        "versions": snapshot["versions"],
        "wrote": True,
        "stored": True,
        "archived": True,
    }


def unarchive_module_direct(module: str) -> dict[str, Any]:
    """Unarchive a module cleanly without creating legacy .drafts/ files."""
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to unarchive it again.",
        )
    mod_dir = essay_dir(module)
    if mod_dir.is_symlink():
        raise OSError("Module folder cannot be a symlink.")
    blocked = guard_write_door(mod_dir)
    if blocked:
        return blocked
    if not is_archived(module):
        return refuse(
            "unarchive",
            f"{module} is not archived.",
            next="No change is needed; this module is already active.",
        )
    path = archived_path(module)
    if path.is_symlink():
        raise OSError("Archive marker cannot be a symlink.")
    snapshot = _snapshot(module)
    path.unlink()
    return {
        "ok": True,
        "module": module,
        "versions": snapshot["versions"],
        "wrote": True,
        "stored": True,
        "archived": False,
    }


def essay_project_archive(module: str, step: str | None = None) -> dict[str, Any]:
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to archive it again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(essay_dir(module))
    if blocked:
        return blocked
    if module not in modules_on_disk():
        return refuse(
            "archive",
            f"{module} is not on disk.",
            next="Check your module list and choose a module that exists before archiving.",
        )
    if is_archived(module):
        return refuse(
            "archive",
            f"{module} is already archived.",
            next="No change is needed; unarchive the module if you want to work on it again.",
        )
    snapshot = _snapshot(module)
    payload = {"module": module, "action": "archive"}
    fingerprint = snapshot
    body: dict[str, Any] = {
        "ok": True,
        "module": module,
        "step": step,
        "versions": snapshot["versions"],
        "wrote": False,
        "stored": False,
    }
    if step == PREVIEW:
        body["digest"] = save_draft(module, ARCHIVE, payload, fingerprint)
        body["next"] = say("Archiving this module hides every sequence. Say yes to continue.")
        return body
    ready = confirm_ready(module, ARCHIVE, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    marker = {
        "module": module,
        "archived_at": now(),
        "versions": snapshot["versions"],
    }
    path = archived_path(module)
    replace_text(path, json.dumps(marker, indent=2) + "\n", mkdir=True)
    consume_draft(module, ARCHIVE, payload)
    body["wrote"] = True
    body["stored"] = True
    body["archived"] = True
    return body


def essay_project_unarchive(module: str, step: str | None = None) -> dict[str, Any]:
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to unarchive it again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(essay_dir(module))
    if blocked:
        return blocked
    if not is_archived(module):
        return refuse(
            "unarchive",
            f"{module} is not archived.",
            next="No change is needed; this module is already active.",
        )
    snapshot = _snapshot(module)
    payload = {"module": module, "action": "unarchive"}
    fingerprint = snapshot
    body = {
        "ok": True,
        "module": module,
        "step": step,
        "versions": snapshot["versions"],
        "wrote": False,
        "stored": False,
    }
    if step == PREVIEW:
        body["digest"] = save_draft(module, UNARCHIVE, payload, fingerprint)
        body["next"] = say(
            "Unarchive returns this module to the continue list. Say yes to continue."
        )
        return body
    ready = confirm_ready(module, UNARCHIVE, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    archived_path(module).unlink()
    consume_draft(module, UNARCHIVE, payload)
    body["wrote"] = True
    body["stored"] = True
    body["archived"] = False
    return body


def _delete_where(where: object) -> str | dict[str, Any]:
    if where is None:
        return WHERE_GROKBOT
    if isinstance(where, str):
        text = where.strip()
        if text == "":
            return WHERE_GROKBOT
        if text in WHERE_CHOICES:
            return text
    return refuse(
        "delete",
        "Choose where to delete: essay workspace only, copies on your computer only, or both. "
        "Nothing was removed.",
        next="Say whether to delete in the workspace only, on your computer only, or both.",
    )


def _coerce_local_paths(local_paths: object) -> tuple[list[str], dict[str, Any] | None]:
    if local_paths is None:
        return [], None
    if isinstance(local_paths, str):
        text = local_paths.strip()
        return ([text] if text else []), None
    if isinstance(local_paths, list):
        paths: list[str] = []
        for item in local_paths:
            if not isinstance(item, str) or not item.strip():
                return [], refuse(
                    "delete",
                    "Each path must be a Word file or a zip on your computer. Nothing was removed.",
                    next="Name a Word file or a zip on this computer.",
                )
            paths.append(item.strip())
        return paths, None
    return [], refuse(
        "delete",
        "Name each Word file or zip on your computer as a path. Nothing was removed.",
        next="Give the full path of each Word file or zip on your computer, then try again.",
    )


def _in_product_tree(path: Path) -> bool:
    resolved = path.resolve()
    for root in (workspace_root(), kb1_root()):
        base = root.resolve()
        if resolved == base or resolved.is_relative_to(base):
            return True
    return False


def _linked(path: Path) -> bool:
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            return True
    return False


def _local_pin(raw: str) -> dict[str, Any]:
    """One regular Word file or zip this computer can already see, or a refusal."""
    if "\x00" in raw:
        return refuse(
            "delete",
            "That path is not a file name. Nothing was removed.",
            next="Give a valid file path on your computer, then try again.",
        )
    expanded = Path(raw).expanduser()
    if ".." in expanded.parts:
        return refuse(
            "delete",
            "That path escapes its folder. Nothing was removed.",
            path=raw,
            next="Name a Word file or zip on your computer.",
        )
    if not expanded.is_absolute():
        return refuse(
            "delete",
            "Name the full path of the Word file or zip, starting from the top of the computer. "
            "Nothing was removed.",
            next="Give the full path starting from the top of your computer, then try again.",
            path=raw,
        )
    if refuse_internal_volume(expanded):
        return refuse(
            "delete",
            "That path is not a named file on this computer. Nothing was removed.",
            path=str(expanded),
            next="Name a file on this computer.",
        )
    if _linked(expanded):
        return refuse(
            "delete",
            "That path is a link. Name the Word file or zip itself. Nothing was removed.",
            next=(
                "Give the path to the actual Word file or zip instead of a shortcut or link, "
                "then try again."
            ),
            path=str(expanded),
        )
    if repo_save_refused(expanded):
        return refuse(
            "delete",
            "The code checkout is not a student save. Nothing was removed.",
            path=str(expanded),
            next="Name a copy on this computer, outside the code checkout.",
        )
    if len(expanded.parts) < 3:
        return refuse(
            "delete",
            "Name the Word file or zip in its folder. Nothing was removed.",
            next="Give the full path to the Word file or zip inside its folder, then try again.",
            path=str(expanded),
        )
    if expanded.suffix.lower() not in LOCAL_SUFFIXES:
        return refuse(
            "delete",
            "That path is not a Word file or a zip. Name a .docx or a .zip on your computer. "
            "Nothing was removed.",
            next="Choose a .docx or .zip file on your computer, then try again.",
            path=str(expanded),
        )
    if _in_product_tree(expanded):
        return refuse(
            "delete",
            "That file is in this essay workspace. It is not a copy on your computer. Nothing was removed.",
            path=str(expanded),
            next="Name a copy on this computer, outside the essay folder.",
        )
    if expanded.is_dir():
        return refuse(
            "delete",
            "This computer will not remove a folder. Name the Word file or zip. Nothing was removed.",
            next="Name the specific Word file or zip instead of a folder, then try again.",
            path=str(expanded),
        )
    if not expanded.is_file():
        return refuse(
            "delete",
            "I can't see that file on this computer, so it was not removed. "
            "Name a Word file or zip this computer can already open. "
            "If that copy sits on a Mac folder that is not mounted here, it stays until this computer can see it.",
            next="Choose a Word file or zip that this computer can currently open, then try again.",
            path=str(expanded),
            leave_behind=True,
        )
    return {"path": str(expanded), "name": expanded.name, "sha256": file_sha256(expanded)}


def _local_pins(paths: list[str]) -> tuple[list[dict[str, str]], dict[str, Any] | None]:
    pins: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in paths:
        pin = _local_pin(raw)
        if pin.get("ok") is False:
            return [], pin
        path = str(pin["path"])
        if path in seen:
            continue
        seen.add(path)
        pins.append({"path": path, "name": str(pin["name"]), "sha256": str(pin["sha256"])})
    return pins, None


def _local_notice(pins: list[dict[str, str]]) -> str:
    lines = ["These files on your computer will be removed:"]
    lines.extend(item["path"] for item in pins)
    text = "\n".join(lines)
    if LOCAL_REMOVAL_SENTENCE not in text:
        return ""
    return text


def _recheck_local(pins: list[dict[str, str]]) -> dict[str, Any] | None:
    for pin in pins:
        fresh = _local_pin(pin["path"])
        if (
            fresh.get("ok") is False
            or fresh.get("sha256") != pin["sha256"]
            or fresh.get("path") != pin["path"]
        ):
            return refuse(
                "delete",
                "That file changed after the draft, or this computer can no longer see it. "
                "Nothing was removed. Show the list again in this chat.",
                next="Ask me to show the delete list again before confirming.",
                path=pin["path"],
            )
    return None


def _local_draft_root(module: str) -> Path:
    """Drafts for a computer-only delete. This folder is not a module."""
    return workspace_root() / "Essay-writer" / ".delete-drafts" / module


def _clear_local_drafts(module: str) -> None:
    root = _local_draft_root(module)
    if root.exists():
        _remove_tree(root, root.parent)
    parent = root.parent
    if parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()


def _delete_targets(where: str, snapshot: dict[str, Any], pins: list[dict[str, str]]) -> list[str]:
    rows: list[str] = []
    if where in {WHERE_GROKBOT, WHERE_BOTH}:
        sequences = snapshot["versions"]
        rows.append("essay workspace sequences: " + (", ".join(sequences) if sequences else "none"))
        for item in snapshot["uploads"]:
            rows.append("essay workspace upload: " + item["path"])
        for item in snapshot["brief"]:
            rows.append("essay workspace brief: " + item["path"])
        for item in snapshot["kb1"]:
            rows.append("essay workspace paper note: " + item["path"])
    if where in {WHERE_LOCAL, WHERE_BOTH}:
        for item in pins:
            rows.append("your computer: " + item["path"])
    return rows


def _delete_next(where: str, pins: list[dict[str, str]]) -> str:
    if where == WHERE_LOCAL:
        prose = say(
            "This removes only the Word and zip files on your computer. "
            "This module stays. "
            "Open the Confirm card to remove this list, or choose Not yet to keep it. "
            "These files on your computer will be removed."
        )
    elif where == WHERE_BOTH:
        prose = say(
            "This removes this module from the chat, including its sequences, the brief, "
            "the uploads, and the paper notes, and the Word and zip files on your computer. "
            "Open the Confirm card to remove this list, or choose Not yet to keep it. "
            "These files on your computer will be removed."
        )
    else:
        prose = say(
            "This removes this module from the chat, including its sequences, the brief, "
            "the uploads, and the paper notes. Copies on your computer stay. "
            "Open the Confirm card to remove this list, or choose Not yet to keep it."
        )
    if not pins:
        return prose
    return prose + "\n" + "\n".join(item["path"] for item in pins)


def _sequence_delete_target(
    module: str,
    sequence: object,
    chosen: str,
) -> tuple[tuple[str, int] | None, dict[str, Any] | None]:
    """One sequence to remove, or a refusal. None means the whole module."""
    if sequence is None:
        return None, None
    if not isinstance(sequence, str) or not sequence.strip():
        return None, refuse(
            "delete",
            "Name the sequence id, such as MOD1004AA-2. Nothing was removed.",
            next="Name the sequence ID you want to delete, such as MOD1004AA-2, then try again.",
        )
    parsed = parse_sequence_id(sequence.strip())
    named = sequence.strip()
    if parsed is None or parsed[0] != module:
        return None, refuse(
            "delete",
            "Name a sequence of this module, such as MOD1004AA-2. Nothing was removed.",
            next="Choose a sequence ID belonging to this module, then try again.",
        )
    if chosen == WHERE_LOCAL:
        return None, refuse(
            "delete",
            "A sequence delete removes that sequence in this essay workspace. "
            "Choose the workspace, or both. Nothing was removed.",
            next="Choose workspace or both to delete a sequence, then try again.",
            where=chosen,
        )
    if parsed[1] not in sequence_numbers(module):
        return None, refuse(
            "delete",
            f"{named} is not on disk. Nothing was removed.",
            next="Check your module list and choose a sequence that exists before deleting.",
        )
    return parsed, None


def _known_mac_pins(essay_id: str) -> list[dict[str, str]]:
    """Saved and default Mac copies this computer can already see.

    A missing path is skipped. Documents and the Mac folder are not listed.
    """
    from essay_writer.install.first_run import sequence_mac_candidates

    pins: list[dict[str, str]] = []
    seen: set[Path] = set()
    for raw in sequence_mac_candidates(essay_id):
        pin = _local_pin(raw)
        if pin.get("ok") is False:
            continue
        path = str(pin["path"])
        try:
            resolved = Path(path).resolve()
        except OSError:
            resolved = Path(path)
        if resolved in seen:
            continue
        seen.add(resolved)
        pins.append({"path": path, "name": str(pin["name"]), "sha256": str(pin["sha256"])})
    return pins


def _module_mac_pins(module: str) -> list[dict[str, str]]:
    """Saved and default Mac copies for every sequence in the module.

    A missing path is skipped. Documents and the Mac folder are not listed.
    The same file named by two sequences is kept once.
    """
    pins: list[dict[str, str]] = []
    seen: set[Path] = set()
    for number in sequence_numbers(module):
        for pin in _known_mac_pins(sequence_id(module, number)):
            path = str(pin["path"])
            try:
                resolved = Path(path).resolve()
            except OSError:
                resolved = Path(path)
            if resolved in seen:
                continue
            seen.add(resolved)
            pins.append(pin)
    return pins


def _resolve_delete_local_pins(
    module: str,
    chosen: str,
    one_sequence: tuple[str, int] | None,
    paths: list[str],
) -> tuple[list[dict[str, str]], bool, dict[str, Any] | None]:
    """Resolve and pin local delete paths, reusing stored Mac paths for where both."""
    reused = False
    if chosen == WHERE_BOTH and not paths:
        if one_sequence is not None:
            known = _known_mac_pins(sequence_id(module, one_sequence[1]))
        else:
            known = _module_mac_pins(module)
        if known:
            paths = [item["path"] for item in known]
            reused = True
    if not paths:
        if chosen == WHERE_BOTH and one_sequence is not None:
            return (
                [],
                False,
                refuse(
                    "delete",
                    "The saved Word and zip copies for this sequence are not on this computer. "
                    "Name the full path of each file. Nothing was removed.",
                    next="Give the full path of each Word file or zip on your computer, then try again.",
                    where=chosen,
                    needs_local_paths=True,
                    computer_list=[],
                    guessed=False,
                    mac_paths_reused=False,
                    scope="sequence",
                    version=sequence_id(module, one_sequence[1]),
                ),
            )
        if chosen == WHERE_BOTH:
            return (
                [],
                False,
                refuse(
                    "delete",
                    "The saved Word and zip copies for this module are not on this computer. "
                    "Name the full path of each file. Nothing was removed.",
                    next="Give the full path of each Word file or zip on your computer, then try again.",
                    where=chosen,
                    needs_local_paths=True,
                    computer_list=[],
                    guessed=False,
                    mac_paths_reused=False,
                    scope="module",
                ),
            )
        return (
            [],
            False,
            refuse(
                "delete",
                "Name each Word file or zip on your computer. "
                "Nothing is removed until those paths are listed and you say yes to that list.",
                next=(
                    "List the full path of each Word file or zip on your computer, "
                    "then ask to preview the delete."
                ),
                where=chosen,
                needs_local_paths=True,
                computer_list=[],
                guessed=False,
            ),
        )
    pins, pin_error = _local_pins(paths)
    if pin_error:
        return [], False, pin_error
    if not pins:
        return (
            [],
            False,
            refuse(
                "delete",
                "Name each Word file or zip on your computer. "
                "Nothing is removed until those paths are listed and you say yes to that list.",
                next=(
                    "List the full path of each Word file or zip on your computer, "
                    "then ask to preview the delete."
                ),
                where=chosen,
                needs_local_paths=True,
            ),
        )
    return pins, reused, None


def _delete_snapshot_and_binding(
    module: str,
    chosen: str,
    one_sequence: tuple[str, int] | None,
    pins: list[dict[str, str]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build the workspace snapshot, Confirm payload, and Confirm fingerprint."""
    local_scope = chosen in {WHERE_LOCAL, WHERE_BOTH}
    workspace_scope = chosen in {WHERE_GROKBOT, WHERE_BOTH}
    snapshot: dict[str, Any]
    if one_sequence is not None:
        number = one_sequence[1]
        snapshot = {
            "module": module,
            "versions": [sequence_id(module, number)],
            "uploads": [],
            "brief": [],
            "kb1": tree_pin(kb1_sequence_dir(module, number)),
            "sequence_files": {sequence_id(module, number): tree_pin(sequence_dir(module, number))},
        }
    elif workspace_scope:
        snapshot = _delete_pin(module)
    else:
        snapshot = {
            "module": module,
            "versions": [],
            "uploads": [],
            "brief": [],
            "kb1": [],
        }
    payload: dict[str, Any] = {
        "module": module,
        "action": "delete-sequence" if one_sequence is not None else "delete",
        "where": chosen,
        "versions": snapshot["versions"],
        "local": [item["path"] for item in pins],
    }
    if one_sequence is not None:
        payload["version"] = snapshot["versions"][0]
    fingerprint: dict[str, Any] = {"where": chosen}
    if workspace_scope:
        fingerprint["workspace"] = snapshot
    if local_scope:
        fingerprint["local"] = pins
    if one_sequence is not None:
        fingerprint["version"] = snapshot["versions"][0]
    return snapshot, payload, fingerprint


def _build_delete_body(
    module: str,
    step: str | None,
    chosen: str,
    one_sequence: tuple[str, int] | None,
    snapshot: dict[str, Any],
    pins: list[dict[str, str]],
    notice: str,
    *,
    reused: bool,
) -> dict[str, Any]:
    """Assemble the student-facing reply body shared by preview and save."""
    local_scope = chosen in {WHERE_LOCAL, WHERE_BOTH}
    body: dict[str, Any] = {
        "ok": True,
        "module": module,
        "where": chosen,
        "where_label": WHERE_LABELS[chosen],
        "step": step,
        "versions": snapshot["versions"],
        "count": len(snapshot["versions"]),
        "uploads": snapshot["uploads"],
        "brief": snapshot["brief"],
        "kb1": snapshot["kb1"],
        "local": pins,
        "targets": _delete_targets(chosen, snapshot, pins),
        "wrote": False,
        "stored": False,
        "deleted": False,
        "deleted_local": False,
    }
    if one_sequence is not None:
        body["scope"] = "sequence"
        body["version"] = snapshot["versions"][0]
        body["next"] = sequence_delete_speech(body["version"], computer=chosen == WHERE_BOTH)
        if chosen == WHERE_BOTH and pins:
            body["next"] = body["next"] + "\n" + "\n".join(item["path"] for item in pins)
    elif local_scope:
        body["next"] = _delete_next(chosen, pins)
    else:
        body["next"] = _delete_next(WHERE_GROKBOT, [])
    if local_scope:
        body["local_notice"] = notice
        body["local_discovery"] = (
            "This does not search your computer. "
            "Only the Word and zip files you named, which this computer can already see, can be removed."
        )
    if chosen == WHERE_BOTH:
        body["mac_paths_reused"] = reused
        if reused:
            whose = "this sequence" if one_sequence is not None else "the sequences in this module"
            body["local_discovery"] = (
                "This does not search your computer. "
                f"These Word and zip files are the copies already stored for {whose}. "
                "A file is removed only when this computer can already see it."
            )
    body["workspace_list"] = [
        row for row in body["targets"] if isinstance(row, str) and row.startswith("essay workspace")
    ]
    body["computer_list"] = [item["path"] for item in pins]
    body["guessed"] = False
    if not local_scope:
        body["leave_behind_notice"] = LEAVE_BEHIND_NOTICE
    return body


def _preview_delete_reply(
    module: str,
    body: dict[str, Any],
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    draft_root: Path | None,
) -> dict[str, Any]:
    """Save the delete draft, attach the Confirm card, and return the preview reply."""
    body["digest"] = save_draft(module, DELETE, payload, fingerprint, root=draft_root)

    body["card"] = delete_confirm_card(
        module,
        body["digest"],
        body["next"],
        version=body.get("version") if isinstance(body.get("version"), str) else None,
    )
    return speak(body)


def _verify_delete_confirm(
    module: str,
    payload: dict[str, Any],
    fingerprint: dict[str, Any],
    draft_root: Path | None,
    *,
    card_action: str | None,
    preview_fingerprint: str | None,
) -> dict[str, Any] | None:
    """Verify the saved draft, Confirm card action, and preview fingerprint."""
    ready = confirm_ready(module, DELETE, payload, fingerprint, root=draft_root)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready

    blocked_card = accept_card_pick(card_action)
    if blocked_card:
        blocked_card["step"] = SAVE
        blocked_card["deleted"] = False
        blocked_card["deleted_local"] = False
        return blocked_card
    if preview_fingerprint != ready.get("digest"):
        return refuse(
            "confirm-card",
            "That card does not match this list. Show the list again in this chat.",
            next="Ask me to show the delete list again in this chat before confirming.",
            deleted=False,
            deleted_local=False,
        )
    return None


def _delete_local_files(
    chosen: str,
    pins: list[dict[str, str]],
) -> tuple[list[str], dict[str, Any] | None]:
    """Recheck and remove pinned local Word/zip copies without touching the workspace."""
    mismatch = _recheck_local(pins)
    if mismatch:
        if mismatch.get("step") is None:
            mismatch["step"] = SAVE
        return [], mismatch
    removed: list[str] = []
    try:
        for pin in pins:
            path = Path(pin["path"])
            if path.is_symlink() or not path.is_file() or file_sha256(path) != pin["sha256"]:
                raise OSError(pin["path"])
            path.unlink()
            removed.append(pin["path"])
    except OSError:
        return (
            [],
            refuse(
                "delete",
                "I could not remove every named file. The essay workspace was left in place.",
                where=chosen,
                step=SAVE,
                removed_local=removed,
                next="Name the files again. The essay folder was left in place.",
            ),
        )
    return removed, None


def _delete_workspace_target(
    module: str,
    one_sequence: tuple[str, int] | None,
    payload: dict[str, Any],
    draft_root: Path | None,
) -> None:
    """Remove either one sequence or the whole module from the workspace and KB1."""
    if one_sequence is not None:
        number = one_sequence[1]
        prior = read_last_saved(module)
        _remove_tree(sequence_dir(module, number), essay_dir(module))
        _remove_tree(kb1_sequence_dir(module, number), kb1_module_dir(module))
        if prior == number and not essay_dir(module).is_symlink():
            remaining = sequence_numbers(module)
            marker = last_saved_path(module)
            if remaining:
                write_last_saved(module, remaining[-1])
            elif marker.is_file():
                marker.unlink()
        consume_draft(module, DELETE, payload, root=draft_root, unlink=True)
        return
    _remove_tree(essay_dir(module), essay_dir(module).parent)
    _remove_tree(uploads_dir(module), uploads_root())
    _remove_tree(kb1_module_dir(module), kb1_root())


class _DeleteTarget(NamedTuple):
    chosen: str
    local_scope: bool
    workspace_scope: bool
    one_sequence: tuple[str, int] | None
    pins: list[dict[str, str]]
    reused: bool


def module_mac_deliverables_may_exist(module: str) -> bool:
    """True when stored or default Mac handoff paths may exist for this module."""
    from essay_writer.install.first_run import mac_deliverables_record, sequence_mac_candidates

    for number in sequence_numbers(module):
        essay_id = sequence_id(module, number)
        if mac_deliverables_record(essay_id).is_file():
            return True
        if sequence_mac_candidates(essay_id):
            return True
    return False


def delete_where_gate(
    module: str,
    where: object,
    *,
    version: str | None,
) -> str | dict[str, Any]:
    """Refuse a silent workspace-only delete when Mac copies may still exist."""
    if isinstance(where, str):
        text = where.strip()
        if text:
            return text  # caller still validates choices
    if version is not None:
        parsed = parse_sequence_id(version) if isinstance(version, str) else None
        if parsed is not None and parsed[0] == module:
            return WHERE_GROKBOT
    if module_mac_deliverables_may_exist(module):
        return refuse(
            "delete",
            "Choose whether to delete the essay workspace only, copies on your computer only, "
            "or both. Nothing was removed.",
            next=(
                "Tell me whether to delete the workspace only, "
                "the copies on your computer only, or both."
            ),
            needs_where_choice=True,
            where_choices=sorted(WHERE_CHOICES),
            where_labels=WHERE_LABELS,
            guessed=False,
        )
    return WHERE_GROKBOT


def _resolve_delete_target(
    module: str,
    step: str | None,
    where: str | None,
    local_paths: list[str] | str | None,
    version: str | None,
) -> _DeleteTarget | dict[str, Any]:
    """Validate delete inputs, gate where, and collect verified local/workspace targets."""
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to delete again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase
    gated = delete_where_gate(module, where, version=version)
    if isinstance(gated, dict):
        return gated
    chosen = _delete_where(gated)
    if isinstance(chosen, dict):
        return chosen
    paths, path_error = _coerce_local_paths(local_paths)
    if path_error:
        return path_error
    local_scope = chosen in {WHERE_LOCAL, WHERE_BOTH}
    workspace_scope = chosen in {WHERE_GROKBOT, WHERE_BOTH}
    if not local_scope and paths:
        return refuse(
            "delete",
            "A workspace-only delete does not remove files on your computer. "
            "Choose local or both to include those Word and zip files. Nothing was removed.",
            next=(
                "Choose local or both if you want to remove files on your computer, "
                "or omit those paths."
            ),
        )
    one_sequence, sequence_error = _sequence_delete_target(module, version, chosen)
    if sequence_error:
        return sequence_error
    pins, reused, pin_error = (
        _resolve_delete_local_pins(module, chosen, one_sequence, paths)
        if local_scope
        else ([], False, None)
    )
    if pin_error:
        return pin_error
    if workspace_scope:
        blocked = guard_write_door(essay_dir(module), uploads_dir(module), kb1_module_dir(module))
        if blocked is not None:
            return blocked
    if workspace_scope and module not in modules_on_disk():
        if chosen == WHERE_BOTH:
            return refuse(
                "delete",
                f"{module} is not in this essay workspace. "
                "Choose local to remove only the Word and zip files on your computer. Nothing was removed.",
                next=(
                    "Choose local to delete only the Word and zip files on your computer, "
                    "then try again."
                ),
                where=chosen,
            )
        return refuse(
            "delete",
            f"{module} is not on disk.",
            next="Check your module list and choose a module that exists before deleting.",
        )
    return _DeleteTarget(
        chosen=chosen,
        local_scope=local_scope,
        workspace_scope=workspace_scope,
        one_sequence=one_sequence,
        pins=pins,
        reused=reused,
    )


def essay_project_delete(
    module: str,
    step: str | None = None,
    where: str | None = None,
    localPaths: list[str] | str | None = None,
    version: str | None = None,
    *,
    cardAction: str | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    """Preview lists what will be removed. Save removes only that same list.

    where grokbot, or no where, clears this essay workspace and leaves copies
    on the student's computer. where local requires localPaths. where both
    reuses saved and default Mac copies when localPaths is omitted, for one
    sequence or across the sequences in the module, and asks for a path only
    when those files are not there. A path the caller names is the list.
    The preview returns a Confirm card. Save removes the list only when
    cardAction is save and previewFingerprint is that card. A typed yes does not.
    The computer list still has to say those files on the computer will be removed.
    sequence, such as MOD1004AA-2, removes only that sequence. The brief,
    uploads, and every other sequence stay.
    """
    target = _resolve_delete_target(module, step, where, localPaths, version)
    if isinstance(target, dict):
        return target
    snapshot, payload, fingerprint = _delete_snapshot_and_binding(
        module, target.chosen, target.one_sequence, target.pins
    )
    draft_root = _local_draft_root(module) if target.chosen == WHERE_LOCAL else None
    notice = _local_notice(target.pins) if target.local_scope else ""
    if target.local_scope and LOCAL_REMOVAL_SENTENCE not in notice:
        return refuse(
            "delete",
            "The confirm did not say the files on your computer will be removed. Nothing was removed.",
            next="Ask me to show the delete list again so the confirmation includes your computer files.",
            where=target.chosen,
        )
    body = _build_delete_body(
        module,
        step,
        target.chosen,
        target.one_sequence,
        snapshot,
        target.pins,
        notice,
        reused=target.reused,
    )
    if step == PREVIEW:
        return _preview_delete_reply(module, body, payload, fingerprint, draft_root)
    blocked = _verify_delete_confirm(
        module,
        payload,
        fingerprint,
        draft_root,
        card_action=cardAction,
        preview_fingerprint=previewFingerprint,
    )
    if blocked:
        return blocked
    if target.local_scope:
        removed, remove_error = _delete_local_files(target.chosen, target.pins)
        if remove_error:
            return remove_error
        body["removed_local"] = removed
        body["deleted_local"] = True
    if target.workspace_scope:
        _delete_workspace_target(module, target.one_sequence, payload, draft_root)
        body["deleted"] = True
        if target.one_sequence is not None:
            body["scope"] = "sequence"
    if target.chosen == WHERE_LOCAL:
        _clear_local_drafts(module)
    body["wrote"] = True
    body["stored"] = True
    return speak(body)


def _replace_tokens(text: str, replacements: list[tuple[str, str]]) -> str:
    updated = text
    for old, new in replacements:
        updated = _replace_token(updated, old, new)
    return updated


def _rewrite_value(value: Any, replacements: list[tuple[str, str]]) -> Any:
    if isinstance(value, str):
        return _replace_tokens(value, replacements)
    if isinstance(value, list):
        return [_rewrite_value(item, replacements) for item in value]
    if isinstance(value, dict):
        return {
            (_replace_tokens(key, replacements) if isinstance(key, str) else key): _rewrite_value(
                item, replacements
            )
            for key, item in value.items()
        }
    return value


def _rewrite(value: Any, old: str, new: str) -> Any:
    return _rewrite_value(value, [(old, new)])


def _rewrite_tree(
    root: Path,
    old: str | list[tuple[str, str]],
    new: str = "",
) -> None:
    """Rewrite sequence id and version path tokens across JSON, text, docx, and filenames in one pass."""
    replacements = old if isinstance(old, list) else [(old, new)]
    if not root.is_dir() or not replacements:
        return
    text_suffixes = {".md", ".txt", ".csv", ".html", ".htm"}
    files = [path for path in root.rglob("*") if not path.is_symlink() and path.is_file()]
    for path in files:
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                raw_text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                raw_text = None
            if raw_text is not None:
                try:
                    data = json.loads(raw_text)
                except json.JSONDecodeError:
                    updated_raw = _replace_tokens(raw_text, replacements)
                    if updated_raw != raw_text:
                        replace_text(path, updated_raw)
                else:
                    rewritten = _rewrite_value(data, replacements)
                    if rewritten != data:
                        replace_text(
                            path,
                            json.dumps(rewritten, indent=2, ensure_ascii=False) + "\n",
                        )
        elif suffix in text_suffixes:
            try:
                text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                text = None
            if text is not None:
                updated = _replace_tokens(text, replacements)
                if updated != text:
                    replace_text(path, updated)
        elif suffix == ".docx":
            for src_tok, dst_tok in replacements:
                rewrite_docx_token(path, src_tok, dst_tok)
        renamed = _replace_tokens(path.name, replacements)
        if renamed != path.name:
            path.rename(path.with_name(renamed))


def rewrite_sequence_tree(root: Path, replacements: list[tuple[str, str]]) -> None:
    """Public alias for single-pass sequence tree token rewriting."""
    _rewrite_tree(root, replacements)


class SequenceCloneError(Exception):
    """The clone did not finish. No new sequence folder was kept."""


class StartStageGateError(Exception):
    """Requested start_stage cannot carry forward because a gate or file changed."""


def _discard_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def _prepare_cloned_state(
    folder: Path,
    module: str,
    child: int,
    old: str,
    new: str,
    reason: str,
    *,
    start_stage: str = "1",
    carried_eqr: dict[str, Any] | None = None,
) -> None:
    state = empty_sequence_state(module, child, parent=old, reason=reason)
    copied = load_state(new, path=folder_state_path(folder))
    state.update(copied)
    state["essay_id"] = new
    state["sequence"] = child
    state["sequence_id"] = new
    state["branched_from"] = old
    state["branch_reason"] = reason
    start_idx = STAGE_ORDER.index(start_stage) if start_stage in STAGE_ORDER else 0
    state["shelf"] = {}
    if start_idx < STAGE_ORDER.index("8"):
        state.pop("user_feedback", None)
        state["revisions"] = []
    if start_idx < STAGE_ORDER.index("6"):
        state["validations"] = {}
        state.pop("saved_pack", None)
        state.pop("first_draft", None)
        word_map = state.get("word")
        if isinstance(word_map, dict):
            state["word"] = {
                k: ({**v, "inherited": True} if isinstance(v, dict) else v)
                for k, v in word_map.items()
            }
    if carried_eqr:
        state["eqr"] = carried_eqr
    else:
        state.pop("eqr", None)
    write_staged_state(folder, state)


def _snapshot_carried_notes(folder: Path, start_stage: str) -> dict[str, str]:

    start_idx = STAGE_ORDER.index(start_stage)
    notes: dict[str, str] = {}
    for stage in STAGE_ORDER[:start_idx]:
        rel = tracking_file(stage)
        if not isinstance(rel, str):
            continue
        path = folder / rel
        if path.is_file() and not path.is_symlink():
            try:
                notes[rel] = path.read_text(encoding="utf-8")
            except OSError:
                continue
    return notes


def _snapshot_review_drafts(folder: Path) -> dict[str, str]:
    review_dir = folder / ".drafts" / "essay_review"
    if not review_dir.is_dir():
        return {}
    drafts: dict[str, str] = {}
    for path in sorted(review_dir.glob("*.json")):
        if not path.is_file() or path.is_symlink() or path.name.endswith(".tmp"):
            continue
        try:
            drafts[path.name] = path.read_text(encoding="utf-8")
        except OSError:
            continue
    return drafts


def _extract_carried_eqr(
    staging: Path,
    new: str,
    *,
    start_stage: str,
    parent_stage6_passed: bool,
    parent_stage9_word_sha: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Build carried-forward review records without weakening Stage 6 or Stage 9/10 gates."""

    carried: dict[str, Any] = {}
    review_drafts: dict[str, str] = {}
    start_idx = STAGE_ORDER.index(start_stage)
    inspection = inspect_state(new, path=folder_state_path(staging))
    raw_state: dict[str, Any] = {} if inspection.damaged else inspection.state
    raw_eqr_val = raw_state.get("eqr")
    raw_eqr: dict[str, Any] = raw_eqr_val if isinstance(raw_eqr_val, dict) else {}
    child_word = staging / "output" / f"{new}.docx"
    child_word_sha = file_sha256(child_word) if child_word.is_file() else ""

    if start_idx >= STAGE_ORDER.index("7") and parent_stage6_passed:
        rec6 = raw_eqr.get("6")
        if (
            isinstance(rec6, dict)
            and rec6.get("seat") == "reviewer"
            and rec6.get("verdict") == "PASS"
        ):
            if rec6.get("word_opened") is not True or (
                child_word_sha and rec6.get("submit_sha256") == child_word_sha
            ):
                carried["6"] = dict(rec6)

    if start_stage == "10":
        rec9 = raw_eqr.get("9")
        if (
            not parent_stage9_word_sha
            or not child_word_sha
            or child_word_sha != parent_stage9_word_sha
            or not isinstance(rec9, dict)
            or rec9.get("seat") != "reviewer"
            or rec9.get("verdict") != "PASS"
        ):
            raise StartStageGateError(
                "The Word file changed when copied to the new version, "
                "so the independent review must run again before Finish the Word file."
            )
        entry9 = dict(rec9)
        entry9["submit_sha256"] = child_word_sha
        if isinstance(entry9.get("record_sha256"), str) and entry9["record_sha256"]:
            entry9["record_sha256"] = essay_record_fingerprint(staging)
        carried["9"] = entry9
        review_drafts = _snapshot_review_drafts(staging)

    return carried, review_drafts


def clone_sequence(
    module: str,
    parent: int,
    child: int,
    *,
    reason: str,
    start_stage: str = "1",
) -> None:
    """Copy a sequence, then publish it with one rename.

    A failure deletes the staging copy. The numbered folder is created only
    after the copy, the id rewrite, the state file, and progress record init are
    complete, so a partial clone cannot become the latest sequence.
    The parent copy takes the stage lock after any torn commit is finished,
    so the child does not publish a new note with an old progress record.
    When start_stage is '1' (default), the copied progress record is replaced
    before publish and stage notes are cleared so the child starts on stage 1.
    When start_stage is later than '1', completed earlier stages are carried
    forward cleanly while keeping review and citation gates intact.
    """
    source = sequence_dir(module, parent)
    target = sequence_dir(module, child)
    if target.exists():
        raise FileExistsError(sequence_id(module, child))
    staging = target.with_name(f".{child}.partial")
    kb1_source = kb1_sequence_dir(module, parent)
    kb1_target = kb1_sequence_dir(module, child)
    kb1_staging = kb1_target.with_name(f".{child}.partial")
    published = False
    kb1_published = False

    try:
        _discard_tree(staging)
        _discard_tree(kb1_staging)
        target.parent.mkdir(parents=True, exist_ok=True)
        old = sequence_id(module, parent)
        new = sequence_id(module, child)

        parent_stage6_passed = False
        parent_stage9_word_sha = ""
        if start_stage != "1":
            start_idx = STAGE_ORDER.index(start_stage)
            if start_idx >= STAGE_ORDER.index("7"):
                parent_stage6_passed = eqr_verdict(old, "6") == "PASS"
            if start_stage == "10":
                ready9, word_sha9 = parent_stage9_carry_ready(old, source)
                if not ready9:
                    raise StartStageGateError(
                        "Finish the independent review on the unchanged Word file "
                        "before starting at Finish the Word file."
                    )
                parent_stage9_word_sha = word_sha9

        if source.is_dir():
            with _stage_state.stage_lock(old), state_lock(old):
                load_state(old)
                shutil.copytree(
                    source,
                    staging,
                    ignore=shutil.ignore_patterns("*.lock"),
                )
        else:
            staging.mkdir(parents=True)
        replacements = [(old, new), (f"versions/{parent}", f"versions/{child}")]
        _rewrite_tree(staging, replacements)
        copy_kb1 = kb1_source.is_dir() and not kb1_target.exists()
        if copy_kb1:
            kb1_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(kb1_source, kb1_staging)
            _rewrite_tree(kb1_staging, replacements)

        kept_notes: dict[str, str] = {}
        carried_eqr: dict[str, Any] = {}
        review_drafts: dict[str, str] = {}
        if start_stage != "1":
            kept_notes = _snapshot_carried_notes(staging, start_stage)
            carried_eqr, review_drafts = _extract_carried_eqr(
                staging,
                new,
                start_stage=start_stage,
                parent_stage6_passed=parent_stage6_passed,
                parent_stage9_word_sha=parent_stage9_word_sha,
            )

        _prepare_cloned_state(
            staging,
            module,
            child,
            old,
            new,
            reason,
            start_stage=start_stage,
            carried_eqr=carried_eqr or None,
        )
        snapshot_inherited_locks(staging, old, start_stage=start_stage)
        init_cloned_sequence_pointer(staging)
        if start_stage != "1":
            apply_cloned_start_stage(
                staging,
                module,
                child,
                start_stage,
                kept_notes=kept_notes,
                review_drafts=review_drafts or None,
            )
        rebind_cloned_confirms(staging, new)
        shape_cloned_child(staging, new, start_stage=start_stage)
        os.replace(staging, target)
        published = True
        if copy_kb1:
            os.replace(kb1_staging, kb1_target)
            kb1_published = True
        write_last_saved(module, child)
    except (DamagedStageCommit, DamagedState, FileExistsError, StartStageGateError):
        _discard_tree(staging)
        _discard_tree(kb1_staging)
        if published:
            _discard_tree(target)
        if kb1_published:
            _discard_tree(kb1_target)
        raise
    except Exception as exc:
        _discard_tree(staging)
        _discard_tree(kb1_staging)
        if published:
            _discard_tree(target)
        if kb1_published:
            _discard_tree(kb1_target)
        raise SequenceCloneError(sequence_id(module, child)) from exc


@guard_damaged_records
def essay_sequence_new(
    module: str,
    step: str | None = None,
    parent: str | None = None,
    start_stage: str | None = None,
    previewFingerprint: str | None = None,
) -> dict[str, Any]:
    error = _module_error(module)
    if error:
        return refuse(
            "essay-id",
            error,
            next="Give a valid module code, then ask to start a new version again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(essay_dir(module))
    if blocked:
        return blocked
    if is_archived(module):
        return refuse(
            "version",
            f"{module} is archived. Unarchive it before a new sequence.",
            next=f"Unarchive {module} first, then ask to start a new version.",
        )
    resolved_start_stage, stage_error = normalize_start_stage(start_stage)
    if stage_error or resolved_start_stage is None:
        return stage_error or refuse(
            "version",
            "Send a starting step from 1 to 10, including annotated-bibliography and critical-review.",
            next=(
                "Choose a starting stage from 1 to 10, "
                "including annotated-bibliography and critical-review."
            ),
        )

    numbers = sequence_numbers(module)
    if parent is None:
        parent_number = read_last_saved(module)
        if numbers and parent_number is None:
            return refuse(
                "version",
                f"I don't know which sequence of {module} was saved last. "
                "Name the parent sequence id. I won't guess from the highest folder number.",
                next="Name the parent sequence ID you want to branch from, then try again.",
            )
        parent_id = sequence_id(module, parent_number) if parent_number else None
    else:
        parsed = parse_sequence_id(parent)
        if parsed is None or parsed[0] != module:
            return refuse(
                "version",
                "parent must be a sequence id of this module, such as MOD1011AA-5.",
                next="Name a sequence in this module, such as MOD1011AA-5.",
            )
        parent_number = parsed[1]
        parent_id = sequence_id(module, parent_number)
        if parent_number not in numbers:
            return refuse(
                "version",
                f"{parent_id} is not on disk.",
                next="Check your module list and choose an existing parent sequence ID, then try again.",
            )
    child = 1 if not numbers else max(numbers) + 1
    child_id = sequence_id(module, child)

    if parent_id is not None:
        load_state(parent_id)
    start_info = inspect_parent_start_options(module, parent_number, child_id=child_id)
    available_stages: list[str] = list(start_info["available_start_stages"])
    recommended_stage: str = str(start_info["recommended_start_stage"])
    if parent_id is None and resolved_start_stage != "1":
        return refuse(
            "version",
            "A brand-new essay starts at Step 1 because there is no earlier version to carry forward.",
            available_start_stages=available_stages,
            recommended_start_stage=recommended_stage,
            next="Start from Step 1.",
        )
    if parent_id is not None and resolved_start_stage not in available_stages:
        genre = brief_genre(parent_id)
        target_label = stage_title(resolved_start_stage, genre)
        rec_label = stage_title(recommended_stage, genre)
        if resolved_start_stage == "10" and "9" in start_info["parent_saved"]:
            reason = (
                "Finish the independent review on the unchanged Word file "
                f"before starting at {target_label}."
            )
        else:
            reason = (
                f"You cannot start at {target_label} yet because earlier steps or files "
                f"are not ready on {parent_id}."
            )
        return refuse(
            "version",
            reason,
            available_start_stages=available_stages,
            recommended_start_stage=recommended_stage,
            next=f"Choose Step 1, {rec_label}, or another available step.",
        )

    payload = {
        "module": module,
        "parent": parent_id,
        "version_id": child_id,
        "action": "new-sequence",
        "start_stage": resolved_start_stage,
    }
    fingerprint = {
        "parent": parent_id,
        "versions": [sequence_id(module, n) for n in sequence_numbers(module)],
        "parent_tree": parent_tree_pin(module, parent_number),
        "start_stage": resolved_start_stage,
    }
    body: dict[str, Any] = {
        "ok": True,
        "module": module,
        "essay_id": child_id,
        "version_id": child_id,
        "parent": parent_id,
        "start_stage": resolved_start_stage,
        "step": step,
        "wrote": False,
        "stored": False,
    }
    if step == PREVIEW:
        essay_dir(module).mkdir(parents=True, exist_ok=True)
        draft_digest = save_draft(module, SEQUENCE_NEW, payload, fingerprint)
        body["digest"] = draft_digest
        body["previewFingerprint"] = draft_digest
        body["recommended_start_stage"] = recommended_stage
        body["available_start_stages"] = available_stages
        body["start_stage_options"] = start_info["start_stage_options"]
        body["start_stage_summary"] = start_info["start_stage_summary"]
        if parent_id is None:
            body["next"] = say(
                f"This starts {child_id}. Say yes and I will create it. Nothing is written until then."
            )
        elif resolved_start_stage != "1":
            label = stage_title(resolved_start_stage, brief_genre(parent_id))
            body["next"] = say(
                f"This copies {parent_id} and starts {child_id} at {label}. "
                "Say yes and I will copy it. Nothing is written until then."
            )
        elif len(available_stages) > 1:
            body["next"] = say(
                f"This copies {parent_id} and starts {child_id}. "
                f"{start_info['start_stage_summary']} "
                "Say yes and I will copy it. Nothing is written until then."
            )
        else:
            body["next"] = say(
                f"This copies {parent_id} and starts {child_id}. "
                "Say yes and I will copy it. Nothing is written until then."
            )
        return body

    caller_fp = previewFingerprint.strip() if isinstance(previewFingerprint, str) else ""
    if caller_fp != digest(payload):
        return refuse(
            "preview",
            NO_MATCHING_DRAFT,
            step=SAVE,
            next="Ask me to show this step again, then save.",
        )
    ready = confirm_ready(module, SEQUENCE_NEW, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    if parent_number is None:
        save_state(child_id, empty_sequence_state(module, child, parent=None, reason="new"))
    else:
        try:
            clone_sequence(
                module,
                parent_number,
                child,
                reason="new-sequence",
                start_stage=resolved_start_stage,
            )
        except DamagedStageCommit as exc:
            return refuse(
                "stage",
                str(exc).strip() or DAMAGED_COMMIT,
                next=(
                    "Check the saved stage record or restore a backup, "
                    "then try starting the new version again."
                ),
                wrote=False,
                stored=False,
            )
        except StartStageGateError as exc:
            return refuse(
                "version",
                str(exc),
                next="Choose one of the available starting stages listed above, then preview again.",
                available_start_stages=available_stages,
                recommended_start_stage=recommended_stage,
                wrote=False,
                stored=False,
            )
        except FileExistsError:
            return refuse(
                "version",
                f"{child_id} already exists. Preview again.",
                next="Ask me to preview the new version again so I can assign the next number.",
            )
        except SequenceCloneError:
            return refuse(
                "version",
                "I couldn't finish the new sequence, so I didn't keep a partial copy. "
                "Say if you want me to try again.",
                next="Ask me to try creating the new version again.",
            )
    start_idx = STAGE_ORDER.index(resolved_start_stage)
    body["wrote"] = True
    body["stored"] = True
    body["current"] = resolved_start_stage
    body["carried_stages"] = list(STAGE_ORDER[:start_idx])
    body["digest"] = digest(payload)
    consume_draft(module, SEQUENCE_NEW, payload)
    from essay_writer.stages.stage_run import door_card_reply

    opened = door_card_reply(child_id)
    card = opened.get("card") if isinstance(opened, dict) else None
    if isinstance(opened, dict) and isinstance(card, dict) and card.get("essay_id") == child_id:
        body["card"] = card
        if opened.get("cardAction"):
            body["cardAction"] = opened["cardAction"]
        if opened.get("previewFingerprint"):
            body["previewFingerprint"] = opened["previewFingerprint"]
        nxt = opened.get("next")
        if isinstance(nxt, str) and nxt.strip():
            body["next"] = nxt
    else:
        body["next"] = saved_next(
            resolved_start_stage,
            stage_title(resolved_start_stage, brief_genre(child_id)),
        )
    return body
