"""Read-only health check and shared health helpers for Essay Writer.

Keeps diagnostics strictly read-only and decoupled from the MCP tool handlers
and workflow engine.
"""

from __future__ import annotations

import platform
import sys
from collections.abc import Callable
from typing import Any

from essay_writer import __version__, build_commit
from essay_writer.brief.programme import (
    MODULE_EXAMPLES,
    PROGRAMME,
    STYLE_ID,
    referencing_record,
)
from essay_writer.decisions.adapter import (
    decision_audit_health,
    decision_reranker_health,
)
from essay_writer.diagnostics.redaction import FERRY_ZIP_TIP, ferry_tip_sha, known_land
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.research.resolvers import unpaywall_email
from essay_writer.research.search import openalex_status
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace import setup_store
from essay_writer.workspace.camp_cite_kernel import describe_lean_kernel_status
from essay_writer.workspace.files import material_locators
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    BRIEF_NAMES,
    ESSAY_ID,
    essay_dir,
    is_archived,
    local_pack_index,
    read_last_saved,
    uploads_dir,
    workspace_root,
)
from essay_writer.workspace.state import STATE_DAMAGED, inspect_state
from essay_writer.workspace.vnext_projects import (
    module_sequence_label,
    sequence_id,
    sequence_numbers,
    stage_name,
    strip_duplicate_card_ids,
)

VNEXT_HEALTH_DOORS: tuple[dict[str, Any], ...] = (
    {
        "id": "vnext.project",
        "tool": "essay_project",
        "confirm": "direct-or-elicit",
        "read_only": False,
        "requires": ["action"],
        "writes": ["sequence.db", ARCHIVED_NAME],
    },
    {
        "id": "vnext.intake",
        "tool": "essay_intake",
        "confirm": "direct-or-elicit",
        "read_only": False,
        "requires": ["action"],
        "writes": ["sequence.db", "uploads/"],
    },
    {
        "id": "vnext.research",
        "tool": "essay_research",
        "confirm": "direct-or-elicit",
        "read_only": False,
        "requires": ["action"],
        "writes": ["sequence.db", "uploads/"],
    },
    {
        "id": "vnext.draft",
        "tool": "essay_draft",
        "confirm": "direct-or-elicit",
        "read_only": False,
        "requires": ["action"],
        "writes": ["sequence.db"],
    },
    {
        "id": "vnext.compile",
        "tool": "essay_compile",
        "confirm": "direct-or-elicit",
        "read_only": False,
        "requires": ["action"],
        "writes": ["output/"],
    },
    {
        "id": "vnext.system",
        "tool": "essay_system",
        "confirm": "direct-or-elicit",
        "read_only": False,
        "requires": ["action"],
        "writes": ["setup.json", "backups/"],
    },
    {
        "id": "vnext.review",
        "tool": "essay_review",
        "confirm": "read-only-verdict",
        "read_only": True,
        "requires": ["action"],
        "writes": [],
    },
)

VNEXT_HEALTH_SEQUENCE: tuple[str, ...] = (
    "essay_project",
    "essay_intake",
    "essay_research",
    "essay_draft",
    "essay_review",
    "essay_compile",
    "essay_system",
)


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


def discover_health_entries() -> list[str]:
    """Sorted module codes visible under Essay-writer/ or uploads/."""
    found: set[str] = set()
    root = workspace_root()
    for folder in (root / "Essay-writer", root / "uploads"):
        if not folder.is_dir():
            continue
        for child in folder.iterdir():
            if child.is_dir() and ESSAY_ID.fullmatch(child.name):
                found.add(child.name)
    return sorted(found)


def sequence_db_state(sequence: str) -> dict[str, Any] | None:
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
            "gate_blocker_summary": store.summarize_gate_blockers(),
        }
    except Exception:
        return {"present": True, "readable": False}


def pack_health(
    essay_id: str,
    state: dict[str, Any],
    sequence: str | None,
    *,
    enrich_sequence: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Build one read-only health summary entry for a module or active sequence."""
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
        "brief": any((essay_dir(essay_id) / name).is_file() for name in BRIEF_NAMES),
        "upload_dir": uploads_dir(essay_id).is_dir(),
    }
    if sequence:
        body["version_id"] = sequence
        if enrich_sequence is not None:
            enrich_sequence(sequence, body)
        db_status = sequence_db_state(sequence)
        if db_status is not None:
            body["sequence_db"] = db_status
    return strip_duplicate_card_ids(body)


def app_folder_health() -> str:
    """Folder later tools load. The word open is not a folder."""
    root = workspace_root()
    if root.name.casefold() == "open":
        return ""
    return str(root)


def build_health_packs(
    *,
    enrich_sequence: Callable[[str, dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Inspect active (non-archived) modules on disk and return health pack rows."""
    packs: list[dict[str, Any]] = []
    for essay_id in discover_health_entries():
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
            db_status = sequence_db_state(sequential_id)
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
        packs.append(
            pack_health(essay_id, inspection.state, sequence, enrich_sequence=enrich_sequence)
        )
    return packs


def build_health_report(
    *,
    doors: list[dict[str, Any]],
    sequence: list[str],
    enrich_sequence: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Assemble the complete read-only health payload."""
    packs = build_health_packs(enrich_sequence=enrich_sequence)
    body: dict[str, Any] = {
        "ok": True,
        "alive": True,
        "name": "essay-writer",
        "app_path": app_folder_health(),
        "version": __version__,
        "build_commit": build_commit(),
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "python_ok": sys.version_info >= (3, 12),
        "read_only": True,
        "confirm": "draft-then-confirm",
        "doors": doors,
        "packs": packs,
        "local_packs": local_pack_index(),
        "essay_ids": [pack["essay_id"] for pack in packs if "essay_id" in pack],
        "module_examples": list(MODULE_EXAMPLES),
        "programme": PROGRAMME,
        "referencing": referencing_record(),
        "camp_cite_kernel": describe_lean_kernel_status(),
        "style": STYLE_ID,
        "word": "docx-only",
        "slack": "out",
        "resolvers": "free-only",
        "consensus": setup_store.consensus_status(),
        "openalex": openalex_status(),
        "unpaywall": {"email_present": unpaywall_email() is not None},
        "decision_reranker": decision_reranker_health(),
        "decision_audit": decision_audit_health(),
        "invent_forbid": True,
        "opening": ["new", "continue", "roll-forward", "archive", "unarchive", "delete"],
        "first_turn_card": prompt_text("chat/chat.md", "first_turn_card"),
        "sequence": sequence,
    }
    land = known_land()
    if land:
        body["land"] = land
    body["ferry_tip"] = FERRY_ZIP_TIP
    body["ferry_tip_sha"] = ferry_tip_sha()
    return body


def vnext_essay_health() -> dict[str, Any]:
    """Read-only vNext health summary (zero legacy 10-stage imports)."""
    return build_health_report(
        doors=[dict(door) for door in VNEXT_HEALTH_DOORS],
        sequence=list(VNEXT_HEALTH_SEQUENCE),
    )
