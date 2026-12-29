"""Post-publish sibling freezing and result assembly for atomic roll-forward."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from essay_writer.engine.word_import import WordImportResult
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_codecs import (
    ArchivedSequenceError,
    filter_displayable_tutor_comments,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    run_readonly_safe,
)
from essay_writer.workspace.durable import is_link
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    path_has_symlink_from,
    sequence_dir,
    sequence_numbers,
)


def freeze_superseded_siblings(
    module: str,
    *,
    child_num: int,
    child_id: str,
    ws_root: Path,
) -> tuple[list[str], list[str]]:
    """Freeze every other active version in ``module`` as a read-only superseded save point."""
    frozen: list[str] = []
    warnings: list[str] = []
    for ver_num in sequence_numbers(module):
        if ver_num == child_num:
            continue
        sib_id = f"{module}-{ver_num}"
        sib_dir = sequence_dir(module, ver_num)
        sib_db = sib_dir / SEQUENCE_DB_NAME
        if (
            is_link(sib_dir)
            or path_has_symlink_from(sib_dir, ws_root)
            or is_link(sib_db)
            or path_has_symlink_from(sib_db, ws_root)
        ):
            warnings.append(f"Skipped symlinked version folder for {sib_id}.")
            continue
        if not sib_db.is_file():
            continue
        sib_marker = sib_dir / ARCHIVED_NAME
        if is_link(sib_marker) or sib_marker.exists():
            continue
        try:
            ro_sib = SequenceStore.open_readonly(sib_id, db_path=sib_db)
            if run_readonly_safe(ro_sib.is_version_archived):
                continue
            SequenceStore(sib_id, db_path=sib_db).mark_version_archived(
                "",
                actor="system",
                reason="superseded",
                superseded_by=child_id,
            )
            frozen.append(sib_id)
        except (PermissionError, ArchivedSequenceError):
            try:
                ro_check = SequenceStore.open_readonly(sib_id, db_path=sib_db)
                if run_readonly_safe(ro_check.is_version_archived):
                    continue
            except (OSError, ValueError, RuntimeError):
                pass
            warnings.append(f"Could not freeze previous version {sib_id}.")
        except (OSError, ValueError, RuntimeError):
            warnings.append(f"Could not freeze previous version {sib_id}.")
    return sorted(frozen), warnings


def build_roll_forward_result(
    *,
    module: str,
    parent_id: str,
    child_num: int,
    child_id: str,
    stage: int,
    stage_label: str,
    fresh_start: bool,
    word_result: WordImportResult | None,
    imported_tutor_comments: Sequence[dict[str, Any]],
    frozen_versions: Sequence[str],
    initial_warnings: Sequence[str],
    write_last_saved_fn: Callable[[str, int], Any],
    compute_phase_fn: Callable[[SequenceStore], Any],
) -> dict[str, Any]:
    """Update last-saved pointer and build the structured roll-forward response dict."""
    warnings: list[str] = list(initial_warnings)
    try:
        write_last_saved_fn(module, child_num)
    except (OSError, ValueError, RuntimeError):
        warnings.append("Could not update last-saved version pointer.")

    child_phase = "unknown"
    persisted_tutor_comments: list[dict[str, Any]] = list(imported_tutor_comments)
    try:
        ro_child = SequenceStore.open_readonly(child_id)
        try:
            child_phase = run_readonly_safe(lambda: compute_phase_fn(ro_child).value)
        except (OSError, ValueError, RuntimeError):
            warnings.append(f"Could not compute phase for {child_id}.")
        try:
            persisted_tutor_comments = filter_displayable_tutor_comments(
                run_readonly_safe(ro_child.load_tutor_comments)
            )
        except (OSError, ValueError, RuntimeError):
            warnings.append(f"Could not read tutor comments for {child_id}.")
    except (OSError, ValueError, RuntimeError):
        warnings.append(f"Could not reopen {child_id} read-only.")
    persisted_tutor_comments = filter_displayable_tutor_comments(persisted_tutor_comments)

    parent_archived = False
    try:
        ro_parent = SequenceStore.open_readonly(parent_id)
        parent_archived = run_readonly_safe(ro_parent.is_version_archived)
    except (OSError, ValueError, RuntimeError):
        warnings.append(f"Could not read archive status for {parent_id}.")

    result: dict[str, Any] = {
        "parent_id": parent_id,
        "essay_id": child_id,
        "module": module,
        "target_stage": stage,
        "stage_label": stage_label,
        "phase": child_phase,
        "fresh_start": fresh_start,
        "from_docx": word_result is not None,
        "imported_docx_sha256": word_result.docx_sha256 if word_result is not None else None,
        "relinked_citations": word_result.relinked_citations if word_result is not None else 0,
        "unrecognized_citations": (
            list(word_result.unrecognized_citations) if word_result is not None else []
        ),
        "stripped_cover_lines": (
            word_result.stripped_cover_lines if word_result is not None else 0
        ),
        "stripped_reference_lines": (
            word_result.stripped_reference_lines if word_result is not None else 0
        ),
        "tutor_comments": persisted_tutor_comments,
        "tutor_comment_count": len(persisted_tutor_comments),
        "parent_archived": parent_archived,
        "frozen_versions": list(frozen_versions),
        "warnings": warnings,
    }
    if persisted_tutor_comments:
        result["untrusted"] = True
        result["untrusted_notice"] = UNTRUSTED_FENCE
    return result


def extract_displayable_tutor_comments(
    word_result: WordImportResult | None,
) -> list[dict[str, Any]]:
    """Return top-level unresolved tutor comment dicts from an edited Word import."""
    if word_result is None or not word_result.tutor_comments:
        return []
    return [
        comment.to_dict()
        for comment in word_result.tutor_comments
        if not comment.resolved and not comment.is_reply
    ]
