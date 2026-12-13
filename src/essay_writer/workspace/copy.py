"""Local essay shelf. Get and put are both two-step."""

from __future__ import annotations

import re
from typing import Any

from essay_writer.student_voice import say
from essay_writer.word.validate import inspect_pack, pack_identity
from essay_writer.workspace.confirm import (
    PREVIEW,
    SAVE,
    confirm_ready,
    consume_draft,
    now,
    phase_refusal,
    refuse,
    save_draft,
)
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.known_paths import guard_write_door
from essay_writer.workspace.paths import (
    module_code,
    relative,
    sequence_number,
    sequence_write_error,
    work_dir,
)
from essay_writer.workspace.records import read_json, write_json
from essay_writer.workspace.state import guard_damaged_records, load_state, update_state

PUT = "essay_copy_save"
GET = "essay_copy_open"
PACK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _clean_id(value: object) -> str | None:
    if isinstance(value, str) and PACK_ID.fullmatch(value):
        return value
    return None


def _derive(essay_id: str, draft: dict[str, object], copy_id: str | None) -> str:
    cleaned = _clean_id(copy_id) if copy_id else None
    if cleaned:
        return cleaned
    return "pack-" + pack_identity(essay_id, draft)[:12]


def _shelf_file(essay_id: str, copy_id: str):
    return work_dir(essay_id) / "copy" / f"{copy_id}.json"


def _shelf_card_path(essay_id: str, copy_id: str) -> str:
    """Path the Bot shows on the copy preview. It is the sequence copy, not the module root."""
    number = sequence_number(essay_id)
    module = module_code(essay_id)
    if number is None:
        return ""
    return f"Essay-writer/{module}/versions/{number}/copy/{copy_id}.json"


@guard_damaged_records
def essay_shelf_put(
    essay_id: str,
    draft: dict[str, object],
    step: str | None = None,
    copy_id: str | None = None,
    topic: str | None = None,
) -> dict[str, object]:
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to save a copy again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    if not isinstance(draft, dict):
        return refuse(
            "draft",
            "The draft was not sent in a form I can read.",
            next="Send the draft again.",
        )
    if copy_id is not None and _clean_id(copy_id) is None:
        return refuse(
            "copy",
            "That id has characters the saved copy will not store.",
            next="Use an id this saved copy can store.",
        )
    if (
        isinstance(topic, str)
        and topic.strip()
        and topic.strip() != str(draft.get("title", "")).strip()
    ):
        return refuse(
            "copy",
            "The topic does not match the draft title. Confirm one title, not two.",
            next="Use one matching title for both the draft and topic, then try saving the copy again.",
        )
    report = inspect_pack(essay_id, draft)
    hard = [
        item for item in report["blockers"] if item["code"] in {"not-in-sources", "cross-essay"}
    ]
    if hard:
        return refuse(
            hard[0]["code"],
            hard[0]["reason"],
            next="Use only gathered sources from this essay, then try saving the copy again.",
            blockers=report["blockers"],
        )
    identity = pack_identity(essay_id, draft)
    state = load_state(essay_id)
    word = (state.get("word") or {}).get(identity)
    if not isinstance(word, dict):
        return refuse(
            "copy",
            "A saved copy is kept only after Word confirm for that same draft.",
            next="Confirm the Word file for this draft first, then ask to save a copy.",
        )
    if not report["passed"] or word.get("files") != report["files"]:
        return refuse(
            "preview",
            "The draft or its gathered files changed after Word. "
            "Validate and write Word again before the saved copy.",
            next="Validate and confirm the updated Word file first, then ask to save a copy.",
        )
    local_id = _derive(essay_id, draft, copy_id)
    payload = {"essay_id": essay_id, "draft": draft, "copy_id": local_id}
    if topic is not None:
        payload["topic"] = topic
    fingerprint = {"word": word, "files": report["files"]}
    body: dict[str, object] = {
        "ok": True,
        "essay_id": essay_id,
        "step": step,
        "wrote": False,
        "stored": False,
        "copy_id": local_id,
        "pack_digest": identity,
        "title": report["title"],
        "path": _shelf_card_path(essay_id, local_id),
        "same_arguments_required": True,
    }
    if step == PREVIEW:
        body["digest"] = save_draft(essay_id, PUT, payload, fingerprint)
        body["next"] = say("Say yes to keep this step. That stores this copy on this computer.")
        return body
    ready = confirm_ready(essay_id, PUT, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    target = _shelf_file(essay_id, local_id)
    record = {
        "essay_id": essay_id,
        "copy_id": local_id,
        "pack_digest": identity,
        "title": report["title"],
        "topic": topic.strip() if isinstance(topic, str) else report["title"],
        "draft": draft,
        "word": word.get("path"),
        "confirmed_at": now(),
    }
    write_json(target, record, mkdir=True)

    def _record_shelf(current: dict[str, Any]) -> None:
        current["shelf"][local_id] = {
            "copy_id": local_id,
            "pack_digest": identity,
            "path": relative(target),
            "title": report["title"],
            "confirmed_at": record["confirmed_at"],
        }

    update_state(essay_id, _record_shelf)
    body["stored"] = True
    body["wrote"] = True
    body["digest"] = ready["digest"]
    body["path"] = relative(target)
    consume_draft(essay_id, PUT, payload)
    return body


def essay_shelf_get(
    essay_id: str,
    copy_id: str,
    step: str | None = None,
) -> dict[str, object]:
    id_error = sequence_write_error(essay_id)
    if id_error:
        return refuse(
            "essay-id",
            id_error,
            next="Choose an existing essay ID, then ask to open a saved copy again.",
        )
    phase = phase_refusal(step)
    if phase:
        return phase

    blocked = guard_write_door(work_dir(essay_id))
    if blocked:
        return blocked
    cleaned = _clean_id(copy_id)
    if cleaned is None:
        return refuse(
            "copy",
            "That id is not a saved-copy id.",
            next="Choose an id from this saved copy.",
        )
    path = _shelf_file(essay_id, cleaned)
    if not path.is_file():
        return refuse(
            "copy",
            "No saved copy for this essay.",
            next="Save a copy of a confirmed Word draft first, then ask to open it.",
        )
    record = read_json(path)
    if record is None:
        return refuse(
            "copy",
            "No saved copy for this essay.",
            next="Save a copy of a confirmed Word draft first, then ask to open it.",
        )
    if record.get("essay_id") != essay_id:
        return refuse(
            "cross-essay",
            "That saved copy is not this essay.",
            next="Choose a draft saved for this essay.",
        )
    payload = {"essay_id": essay_id, "copy_id": cleaned}
    fingerprint = {"sha256": file_sha256(path)}
    body: dict[str, object] = {
        "ok": True,
        "essay_id": essay_id,
        "step": step,
        "wrote": False,
        "stored": False,
        "copy_id": cleaned,
        "title": record.get("title"),
        "pack_digest": record.get("pack_digest"),
        "same_arguments_required": True,
    }
    if step == PREVIEW:
        body["digest"] = save_draft(essay_id, GET, payload, fingerprint)
        body["next"] = say(
            "The preview shows the label only. Saying yes with the same id returns it."
        )
        return body
    ready = confirm_ready(essay_id, GET, payload, fingerprint)
    if ready.get("ok") is False:
        ready["step"] = SAVE
        return ready
    body["stored"] = True
    body["draft"] = record.get("draft") if "draft" in record else record.get("pack")
    body["word"] = record.get("word")
    body["digest"] = ready["digest"]
    consume_draft(essay_id, GET, payload)
    return body
