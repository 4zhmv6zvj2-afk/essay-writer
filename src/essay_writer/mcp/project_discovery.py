"""Project discovery helper for ``essay_project(action='list')``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from essay_writer.engine.fsm import compute_phase
from essay_writer.store.sequence_codecs import version_archived_status_label
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SETUP_DIRNAME,
    is_archived,
    is_link,
    workspace_root,
)
from essay_writer.workspace.vnext_projects import canonical_version_number


def format_project_list_summary(projects: list[dict[str, Any]]) -> str:
    """Format the plain-English summary for ``essay_project(action='list')``."""
    if not projects:
        return "No essay projects found yet. Tell me your module code to start a new essay."
    current_count = 0
    compiled_archived_count = 0
    superseded_count = 0
    legacy_count = 0
    for item in projects:
        fmt = item.get("format")
        if fmt == "current":
            current_count += 1
            if item.get("version_archived") is True:
                if item.get("version_archived_reason") == "superseded":
                    superseded_count += 1
                else:
                    compiled_archived_count += 1
        elif fmt == "previous_version_readonly":
            legacy_count += 1
    if legacy_count > 0 and current_count > 0:
        return (
            f"Found {len(projects)} essay project(s): {current_count} current and "
            f"{legacy_count} from a previous version (kept read-only)."
        )
    if legacy_count > 0:
        return f"Found {legacy_count} essay project(s) from a previous version (kept read-only)."
    if compiled_archived_count > 0 and superseded_count > 0:
        return (
            f"Found {current_count} essay project(s) "
            f"({compiled_archived_count} completed and archived, "
            f"{superseded_count} saved read-only)."
        )
    if compiled_archived_count > 0:
        return (
            f"Found {current_count} essay project(s) "
            f"({compiled_archived_count} completed and archived)."
        )
    if superseded_count > 0:
        return f"Found {current_count} essay project(s) ({superseded_count} saved read-only)."
    return f"Found {current_count} essay project(s)."


def discover_projects(
    *,
    view: str = "continue",
    module: str | None = None,
) -> list[dict[str, Any]]:
    """Discover current single-database essays."""
    essay_root = workspace_root() / SETUP_DIRNAME
    if is_link(essay_root) or not essay_root.is_dir():
        return []

    want_archived = view == "unarchive"
    projects: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_realpaths: set[Path] = set()
    for mod_dir in sorted(essay_root.iterdir(), key=lambda p: p.name):
        if is_link(mod_dir) or not mod_dir.is_dir() or not ESSAY_ID.fullmatch(mod_dir.name):
            continue
        if module and mod_dir.name != module:
            continue
        archived = is_archived(mod_dir.name, folder=mod_dir)
        if view != "all" and archived != want_archived:
            continue

        versions_dir = mod_dir / "versions"
        if versions_dir.is_dir() and not is_link(versions_dir):
            numbered: list[tuple[int, Path]] = []
            for child in versions_dir.iterdir():
                if is_link(child) or not child.is_dir():
                    continue
                ver_num = canonical_version_number(child.name)
                if ver_num is None:
                    continue
                numbered.append((ver_num, child))
            numbered.sort(key=lambda item: (item[0], item[1].name))
            for ver_num, child in numbered:
                seq_id = f"{mod_dir.name}-{ver_num}"
                resolved_child = child.resolve()
                if seq_id in seen_ids or resolved_child in seen_realpaths:
                    continue
                db_file = child / SEQUENCE_DB_NAME
                if db_file.is_file() and not is_link(db_file):
                    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)
                    arch_info = ro_store.version_archived_info()
                    version_archived = bool(arch_info["archived"])
                    version_archived_reason = arch_info["reason"]
                    compiled_archived = version_archived and version_archived_reason != "superseded"
                    phase = compute_phase(ro_store).value
                    contract = ro_store.load_contract()
                    ms = ro_store.load_latest_manuscript()
                    title = ""
                    if ms is not None and ms.title.strip():
                        title = ms.title.strip()
                    elif contract is not None and contract.question.strip():
                        title = contract.question.strip()
                    compiled_deliverables = (
                        ro_store.load_compiled_deliverables(ms.ir_sha256)
                        if ms is not None
                        and (compiled_archived or ro_store.is_compiled_for(ms.ir_sha256))
                        else {}
                    )
                    entry: dict[str, Any] = {
                        "essay_id": seq_id,
                        "module": mod_dir.name,
                        "format": "current",
                        "version_archived": version_archived,
                        "version_archived_reason": version_archived_reason,
                        "status_label": version_archived_status_label(
                            version_archived=version_archived,
                            version_archived_reason=version_archived_reason,
                        ),
                        "read_only": version_archived,
                        "phase": phase,
                        "title": title,
                    }
                    if compiled_deliverables:
                        entry["compiled_deliverables"] = compiled_deliverables
                    projects.append(entry)
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)

    return projects
