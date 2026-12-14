"""Read-only health. Alive, doors, and the packs on disk."""

from __future__ import annotations

import platform
import sys
from typing import Any

from essay_writer import __version__, build_commit
from essay_writer.brief.programme import (
    MODULE_EXAMPLES,
    PROGRAMME,
    STYLE_ID,
    referencing_record,
)
from essay_writer.diagnostics.redaction import FERRY_ZIP_TIP, ferry_tip_sha, known_land
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.research.resolvers import unpaywall_email
from essay_writer.research.search import openalex_status
from essay_writer.stages.stage_state import (
    DAMAGED_COMMIT,
    DamagedStageCommit,
    has_pointer_or_commit,
    load_pointer,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.tools import DOORS
from essay_writer.workspace import setup_store
from essay_writer.workspace.files import material_locators
from essay_writer.workspace.paths import (
    ESSAY_ID,
    essay_dir,
    is_archived,
    local_pack_index,
    read_last_saved,
    uploads_dir,
    workspace_root,
)
from essay_writer.workspace.projects import (
    module_sequence_label,
    sequence_id,
    sequence_numbers,
    stage_name,
    strip_duplicate_card_ids,
)
from essay_writer.workspace.state import STATE_DAMAGED, inspect_state


def health_read(payload: dict[str, Any] | object) -> dict[str, Any]:
    """Did essay_health pass? The short read install, update, and attach share.

    It only reads a payload the caller already has. The caller that ran the
    check still decides what to do with a failed read, and none of them
    combines this with the install write.
    """
    health = payload if isinstance(payload, dict) else {}
    doors = health.get("doors")
    tool_count = len(doors) if isinstance(doors, list) else 0
    version = health.get("version")
    alive = health.get("alive")
    return {
        "ok": bool(health.get("ok") and alive and tool_count > 0),
        "tool": "essay_health",
        "alive": alive,
        "tool_count": tool_count,
        "version": version if isinstance(version, str) else None,
    }


def _discover() -> list[str]:
    found: set[str] = set()
    root = workspace_root()
    for folder in (root / "Essay-writer", root / "uploads"):
        if not folder.is_dir():
            continue
        for child in folder.iterdir():
            if child.is_dir() and ESSAY_ID.fullmatch(child.name):
                found.add(child.name)
    return sorted(found)


def _sequence_db_status(sequence: str) -> dict[str, Any] | None:
    """Return read-only ``sequence.db`` status metadata when present on disk, or None."""
    try:
        store = SequenceStore.open_readonly(sequence)
        if not store.exists():
            return None
        latest = store.load_latest_manuscript()
        pending = store.list_pending_tx()
        review_passed = (
            store.load_passing_verdict_for(latest.ir_sha256) is not None
            if latest is not None
            else False
        )
        return {
            "present": True,
            "readable": True,
            "manuscript_revision": latest.revision if latest is not None else 0,
            "pending_tx_count": len(pending),
            "review_passed": review_passed,
        }
    except (OSError, ValueError, TypeError, RuntimeError):
        return {"present": True, "readable": False}


def _pack(essay_id: str, state: dict[str, Any], sequence: str | None) -> dict[str, Any]:
    research = state.get("research") or {}
    label = module_sequence_label(essay_id, sequence=sequence)
    body: dict[str, Any] = {
        "essay_id": label,
        "stage": stage_name(state),
        "uploads": len(material_locators(essay_id)),
        "research_summary": bool(research.get("summary")),
        "research_full": bool(research.get("full")),
        "validated": sorted(
            key
            for key, item in (state.get("validations") or {}).items()
            if isinstance(item, dict) and item.get("ok")
        ),
        "word": sorted((state.get("word") or {}).keys()),
        "revisions": len(state.get("revisions") or []),
        "shelf": sorted((state.get("shelf") or {}).keys()),
        "brief": (essay_dir(essay_id) / "brief.md").is_file()
        or (essay_dir(essay_id) / "brief.txt").is_file()
        or (essay_dir(essay_id) / "brief.docx").is_file(),
        "upload_dir": uploads_dir(essay_id).is_dir(),
    }
    if sequence:
        body["version_id"] = sequence
        if has_pointer_or_commit(sequence):
            try:
                pointer = load_pointer(sequence)
            except DamagedStageCommit:
                body["writing_notice"] = DAMAGED_COMMIT
            else:
                body["writing_stage"] = pointer["current"]
                body["writing_saved"] = list(pointer["saved"])
                if body["stage"] == "open":
                    body["stage"] = pointer["current"]
        db_status = _sequence_db_status(sequence)
        if db_status is not None:
            body["sequence_db"] = db_status
    return strip_duplicate_card_ids(body)


def _app_folder() -> str:
    """Folder later tools load. The word open is not a folder."""
    root = workspace_root()
    if root.name.casefold() == "open":
        return ""
    return str(root)


def essay_health() -> dict[str, Any]:
    packs: list[dict[str, Any]] = []
    for essay_id in _discover():
        if is_archived(essay_id):
            continue
        numbers = sequence_numbers(essay_id)
        sequential = numbers[-1] if numbers else None
        saved = read_last_saved(essay_id)
        if saved is None and sequential is not None:
            sequential_id = sequence_id(essay_id, sequential)
            entry: dict[str, Any] = {
                "essay_id": sequential_id,
                "state": "no-last-saved",
                "last_sequential_id": sequential_id,
                "next": (
                    f"I don't have a last-saved sequence for {essay_id}. "
                    f"The last sequential id is {sequential_id}. "
                    "Name the sequence, or start a new one?"
                ),
            }
            db_status = _sequence_db_status(sequential_id)
            if db_status is not None:
                entry["sequence_db"] = db_status
            packs.append(strip_duplicate_card_ids(entry))
            continue
        sequence = sequence_id(essay_id, saved) if saved else None
        inspection = inspect_state(sequence or essay_id)
        if inspection.damaged:
            if sequence:
                item: dict[str, Any] = {
                    "essay_id": module_sequence_label(essay_id, sequence=sequence),
                    "version_id": sequence,
                    "state": "unreadable",
                    "next": (
                        f"I can't read the saved state for {sequence}, "
                        "so I won't treat it as ready to continue."
                    ),
                }
                packs.append(strip_duplicate_card_ids(item))
            else:
                packs.append(
                    {
                        "essay_id": essay_id,
                        "state": "unreadable",
                        "next": STATE_DAMAGED,
                    }
                )
            continue
        packs.append(_pack(essay_id, inspection.state, sequence))

    body: dict[str, Any] = {
        "ok": True,
        "alive": True,
        "name": "essay-writer",
        "app_path": _app_folder(),
        "version": __version__,
        "build_commit": build_commit(),
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "python_ok": sys.version_info >= (3, 12),
        "read_only": True,
        "confirm": "draft-then-confirm",
        "doors": [
            {
                "id": door["id"],
                "tool": door["tool"],
                "confirm": door["confirm"],
                "read_only": door["read_only"],
                "requires": door["requires"],
                "writes": door["writes"],
            }
            for door in DOORS
        ],
        "packs": packs,
        "local_packs": local_pack_index(),
        "essay_ids": [pack["essay_id"] for pack in packs if "essay_id" in pack],
        "module_examples": list(MODULE_EXAMPLES),
        "programme": PROGRAMME,
        "referencing": referencing_record(),
        "style": STYLE_ID,
        "word": "docx-only",
        "slack": "out",
        "resolvers": "free-only",
        "consensus": setup_store.consensus_status(),
        "openalex": openalex_status(),
        "unpaywall": {"email_present": unpaywall_email() is not None},
        "invent_forbid": True,
        "opening": ["new", "continue", "roll-forward", "archive", "unarchive", "delete"],
        "first_turn_card": prompt_text("chat/chat.md", "first_turn_card"),
        "sequence": [
            "essay_health",
            "essay_files",
            "essay_search",
            "essay_download_remaining",
            "essay_research_summary or essay_research_full",
            "essay_gates",
            "essay_draft_validate",
            "essay_draft_render_word",
            "essay_revise",
            "essay_copy_save",
        ],
    }
    land = known_land()
    if land:
        body["land"] = land
    body["ferry_tip"] = FERRY_ZIP_TIP
    body["ferry_tip_sha"] = ferry_tip_sha()
    return body
