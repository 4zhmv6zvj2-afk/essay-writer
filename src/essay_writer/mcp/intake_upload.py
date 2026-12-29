"""Upload and folder-listing helpers for the ``essay_intake`` MCP tool."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer.install.mac_handoff import MAC_DELIVERABLES_NAME
from essay_writer.mcp.common import (
    confine_db_path_for_sequence,
    make_result,
    optional_db_path,
    optional_str,
    store_for,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research.download_state import STATE_NAME as DOWNLOAD_RUN_NAME
from essay_writer.research.search_state import SEARCH_RESULTS_FILENAME
from essay_writer.store.sequence_codecs import filter_displayable_tutor_comments
from essay_writer.store.sequence_db import (
    DRAFT_JSON_NAME,
    SEQUENCE_DB_NAME,
    SOURCES_NAME,
)
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.lexical_guards import (
    PRIVATE_DIAGNOSTIC_FILENAMES,
    replace_preserving_privacy,
    validate_lexical_path_text,
)
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    MAX_UPLOAD_FILE_BYTES,
    STAGE_POINTER_REL,
    STATE_FILENAME,
    confine,
    is_link,
    refuse_absolute_symlink_chain,
    refuse_symlink_chain,
    resolve_upload_source_path,
    validate_windows_safe_relative_path,
    work_dir,
)
from essay_writer.workspace.roll_forward import RECORD as ROLL_FORWARD_RECORD
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES
from essay_writer.workspace.system_paths import refuse_system_source_path
from essay_writer.workspace.upload_io import read_upload_source_bytes_bounded

INTERNAL_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        ".sequence.db.lock",
        "incident.jsonl",
        STATE_FILENAME.casefold(),
        "brief-meta.json",
        ARCHIVED_NAME.casefold(),
        "pdf-read-gaps.json",
        "last-saved.json",
        "marking-table.md",
        MAC_DELIVERABLES_NAME.casefold(),
        DOWNLOAD_RUN_NAME.casefold(),
        ROLL_FORWARD_RECORD.casefold(),
        SEARCH_RESULTS_FILENAME.casefold(),
        SOURCES_NAME.casefold(),
        DRAFT_JSON_NAME.casefold(),
        Path(STAGE_POINTER_REL).name.casefold(),
        *(name.casefold() for name in SETUP_SENSITIVE_FILES),
        *PRIVATE_DIAGNOSTIC_FILENAMES,
    }
)
_MAX_UPLOAD_FILENAME_CHARS: Final[int] = 200
_RESERVED_UPLOAD_DIRS: Final[frozenset[str]] = frozenset({"output", "versions", "tracking"})


def upload_file_to_vnext_folder(
    seq_id: str,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    """Copy a student's brief or PDF directly into the ordinary vNext essay folder."""
    confine_db_path_for_sequence(seq_id, optional_db_path(args))
    dest_root = work_dir(seq_id)
    if is_link(dest_root):
        raise OSError("The essay folder cannot be a symlink.")
    refuse_absolute_symlink_chain(dest_root)
    refuse_repo_write(dest_root)

    source_raw = optional_str(args, "source_path") or optional_str(args, "file_path")
    name = optional_str(args, "name")
    if source_raw is not None:
        raw_src_path = validate_lexical_path_text(
            source_raw,
            label="file path",
            reject_traversal=True,
            reject_backslash_root=True,
        )
        refuse_system_source_path(raw_src_path)
    src = resolve_upload_source_path(
        source_path=source_raw,
        name=name,
        active_essay_id=seq_id,
    )
    refuse_system_source_path(src)

    raw_target_arg = args.get("name")
    target_rel = (
        raw_target_arg if isinstance(raw_target_arg, str) and raw_target_arg.strip() else src.name
    )
    if "\x00" in target_rel or "\n" in target_rel or "\r" in target_rel:
        raise ValueError("That target filename is not valid.")
    target_parts = target_rel.replace("\\", "/").split("/")
    if any(
        part != part.strip() or not part.strip() or part.strip().startswith(".")
        for part in target_parts
    ):
        raise ValueError("Target filenames cannot be hidden or have leading/trailing whitespace.")
    if any(part.strip().casefold() in _RESERVED_UPLOAD_DIRS for part in target_parts):
        raise ValueError(
            "Cannot upload directly into reserved output, version archive, or tracking folders."
        )
    for part in target_parts:
        if (
            len(part) > _MAX_UPLOAD_FILENAME_CHARS
            or len(part.encode("utf-8")) > _MAX_UPLOAD_FILENAME_CHARS
        ):
            raise ValueError("Target filename is too long (maximum 200 characters).")
    validate_windows_safe_relative_path(target_rel)
    dest_root.mkdir(parents=True, exist_ok=True)
    target = confine(dest_root, target_rel.strip())
    refuse_symlink_chain(target, dest_root)
    target_folded = target.name.strip().casefold()
    if (
        target_folded == SEQUENCE_DB_NAME
        or target_folded.startswith(f"{SEQUENCE_DB_NAME}-")
        or target_folded in INTERNAL_CONTROL_FILENAMES
        or target.name.startswith(".")
    ):
        raise ValueError(
            "Cannot overwrite internal essay database or configuration files directly."
        )
    refuse_repo_write(target)

    raw_bytes, is_private = read_upload_source_bytes_bounded(src, max_bytes=MAX_UPLOAD_FILE_BYTES)
    replace_preserving_privacy(target, raw_bytes, is_private=is_private)

    store = store_for(seq_id, args)
    if store.exists():
        store.append_provenance(
            "file_uploaded",
            actor="student",
            summary=f"Added {target.name} to {seq_id}",
            details={
                "filename": target.name,
                "relative_path": target.relative_to(dest_root.resolve()).as_posix(),
                "size_bytes": len(raw_bytes),
            },
        )
    return {
        "filename": target.name,
        "relative_path": target.relative_to(dest_root.resolve()).as_posix(),
        "path": str(target),
        "size_bytes": len(raw_bytes),
        "sha256": file_sha256(target),
    }


def list_ordinary_folder_files(folder: Path) -> list[str]:
    """List visible student files inside a vNext essay folder (excluding sequence.db and hidden files)."""
    if is_link(folder) or not folder.is_dir():
        return []
    found: list[str] = []
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if is_link(item) or not item.is_file():
            continue
        if item.name.startswith(".") or item.name == SEQUENCE_DB_NAME:
            continue
        found.append(item.name)
    return found


def enrich_roll_forward_tutor_comments(
    result: types.CallToolResult,
) -> types.CallToolResult:
    """Surface extracted tutor comments and untrusted fence on completed roll-forward uploads."""
    if result.is_error or not isinstance(result.structured_content, Mapping):
        return result
    structured = dict(result.structured_content)
    data_raw = structured.get("data")
    if not isinstance(data_raw, Mapping) or data_raw.get("staged") is True:
        return result
    rolled = data_raw.get("roll_forward")
    if not isinstance(rolled, Mapping):
        return result

    raw_comments = rolled.get("tutor_comments")
    tutor_comments = (
        filter_displayable_tutor_comments([c for c in raw_comments if isinstance(c, Mapping)])
        if isinstance(raw_comments, list)
        else []
    )
    count = len(tutor_comments)

    updated_data = dict(data_raw)
    updated_data["tutor_comments"] = tutor_comments
    updated_data["tutor_comment_count"] = count

    summary = str(structured.get("summary") or "")
    if count > 0:
        updated_data["untrusted"] = True
        updated_data["untrusted_notice"] = UNTRUSTED_FENCE
        checklist_note = f"Extracted {count} tutor comment(s) into your Stage 4 revision checklist."
        if checklist_note not in summary:
            summary = f"{summary} {checklist_note}".strip()

    raw_essay_id = structured.get("essay_id")
    raw_phase = structured.get("phase")
    raw_next_step = structured.get("next_step")
    return make_result(
        tool=str(structured.get("tool") or "essay_intake"),
        action=str(structured.get("action") or "upload_file"),
        ok=True,
        summary=summary,
        essay_id=raw_essay_id if isinstance(raw_essay_id, str) else None,
        phase=raw_phase if isinstance(raw_phase, str) else None,
        next_step=raw_next_step if isinstance(raw_next_step, str) else None,
        data=updated_data,
    )
