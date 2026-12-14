"""Read-only health. Alive, doors, and the packs on disk."""

from __future__ import annotations

from typing import Any

from essay_writer.diagnostics.vnext_health import (
    build_health_report,
)
from essay_writer.diagnostics.vnext_health import (
    health_read as _vnext_health_read,
)
from essay_writer.stages.stage_state import (
    DAMAGED_COMMIT,
    DamagedStageCommit,
    has_pointer_or_commit,
    load_pointer,
)
from essay_writer.tools import DOORS
from essay_writer.workspace import setup_store as setup_store

_LEGACY_SEQUENCE: tuple[str, ...] = (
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
)


def health_read(payload: dict[str, Any] | object) -> dict[str, Any]:
    """Did essay_health pass? Delegates to the single shared short health reader."""
    return _vnext_health_read(payload)


def _legacy_pointer_enrichment(sequence: str, body: dict[str, Any]) -> None:
    if not has_pointer_or_commit(sequence):
        return
    try:
        pointer = load_pointer(sequence)
    except DamagedStageCommit:
        body["writing_notice"] = DAMAGED_COMMIT
    else:
        body["writing_stage"] = pointer["current"]
        body["writing_saved"] = list(pointer["saved"])
        if body["stage"] == "open":
            body["stage"] = pointer["current"]


def essay_health() -> dict[str, Any]:
    """Read-only legacy 10-stage health summary delegating shared logic to vnext_health."""
    doors = [
        {
            "id": door["id"],
            "tool": door["tool"],
            "confirm": door["confirm"],
            "read_only": door["read_only"],
            "requires": door["requires"],
            "writes": door["writes"],
        }
        for door in DOORS
    ]
    return build_health_report(
        doors=doors,
        sequence=list(_LEGACY_SEQUENCE),
        enrich_sequence=_legacy_pointer_enrichment,
    )
