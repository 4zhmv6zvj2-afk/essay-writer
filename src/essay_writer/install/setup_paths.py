"""Path validation helpers for first-run setup folders."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from essay_writer.workspace import known_paths as essay_known_paths
from essay_writer.workspace import paths as essay_paths
from essay_writer.workspace.lexical_guards import validate_lexical_path_text
from essay_writer.workspace.path_case import is_relative_to_folded, relative_parts_folded
from essay_writer.workspace.ui_language import MAX_SETUP_JSON_BYTES, normalize_ui_language


def preserved_ui_language(prior_record: bytes | None) -> str | None:
    if prior_record is None or len(prior_record) > MAX_SETUP_JSON_BYTES:
        return None
    try:
        loaded = json.loads(prior_record.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    if not isinstance(loaded, dict) or "ui_language" not in loaded:
        return None
    try:
        return normalize_ui_language(loaded["ui_language"], strict=True)
    except ValueError:
        return None


def check_setup_folder_path(
    path: Path,
    *,
    internal_volume_fn: Callable[[Path], bool] = essay_paths.refuse_internal_volume,
) -> str | None:
    """Validate a named setup folder lexically first, then against roam/workspace/file rules."""
    try:
        validate_lexical_path_text(
            str(path),
            label="save folder path",
            reject_traversal=True,
            reject_backslash_root=True,
        )
    except ValueError as exc:
        return str(exc)
    if internal_volume_fn(path):
        return (
            "That folder is not a named save path on this computer. "
            "Save on a folder you name on this computer, or on the cloud computer."
        )
    if not path.is_absolute():
        return (
            "That path is not absolute. Name a full path, or omit both paths on the cloud computer."
        )
    if essay_known_paths.is_roam_root(path):
        return "Name a dedicated folder, not home, whole Documents, or whole Volumes."
    try:
        resolved = path.resolve()
        ws = essay_paths.workspace_root().resolve()
        uploads_tree = (ws / "uploads").resolve()
        if is_relative_to_folded(resolved, uploads_tree):
            return "Choose a save folder outside uploads."
        ew_tree = (ws / essay_paths.SETUP_DIRNAME).resolve()
        rel_ew = relative_parts_folded(resolved, ew_tree)
        if rel_ew and essay_paths.ESSAY_ID.fullmatch(rel_ew[0].upper()):
            return "Choose a save folder outside an essay module folder."
    except OSError:
        pass
    if path.exists() and not path.is_dir():
        return "That path is a file, so the folder was not created."
    if path.name.casefold() == "open":
        return "Name the save folder. The word open is not a folder."
    return None
