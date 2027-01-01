"""Fail-closed archive state probing shared by MCP guards and transaction execution."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from essay_writer.engine.fsm_errors import WorkflowGateError
from essay_writer.store.sequence_codecs import version_archived_readonly_message
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    essay_dir,
    essay_id_error,
    is_link,
    refuse_absolute_symlink_chain,
    sequence_number,
    sequence_numbers,
)


def _checked_sequence_numbers(mod: str) -> list[int]:
    mod_dir = essay_dir(mod)
    refuse_absolute_symlink_chain(mod_dir)
    versions_dir = mod_dir / "versions"
    if is_link(versions_dir):
        raise OSError("Refusing symlinked versions directory.")
    return sequence_numbers(mod)


def is_sqlite_error(exc: BaseException) -> bool:
    """Return True when ``exc`` originates from SQLite."""
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    return exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower()


def is_archive_probe_error(exc: BaseException) -> bool:
    """Return True for exceptions raised by fail-closed archive probing."""
    return isinstance(exc, (ValueError, OSError)) or is_sqlite_error(exc)


def default_compile_error_message(code: str) -> str:
    """Return a plain-English fallback message for compile error codes."""
    defaults = {
        "missing-manuscript": "No saved draft exists yet.",
        "unreviewed-manuscript": "This draft has changed or has not passed independent review yet.",
        "student-approval-required": (
            "Independent review passed, but you have not approved this draft for final Word export yet."
        ),
        "gate-blockers": "Some required citation, source, or assignment checks still need fixing.",
        "word-render-failed": "The final Word files could not be generated right now.",
    }
    return defaults.get(code, "Could not finish compiling the Word files right now.")


def has_version_archive_marker(db_path: Path) -> bool:
    """Return True when a version folder carries an on-disk ``archived.json`` marker or link."""
    if db_path.parent.parent.name != "versions":
        return False
    marker = db_path.parent / ARCHIVED_NAME
    return is_link(marker) or marker.exists()


def probe_version_archived(
    target_id: str,
    *,
    db_override: Path | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Return ``(archived_seq_id, info)`` for ``target_id``, failing closed on read errors.

    Returns ``(None, {})`` when ``sequence.db`` does not exist yet on a clean path.
    Raises ``ValueError``, ``OSError``, or SQLite errors when an existing or symlinked
    database/parent cannot be safely inspected.
    """
    ro = SequenceStore.open_readonly(target_id, db_path=db_override)
    if has_version_archive_marker(ro.db_path):
        refuse_absolute_symlink_chain(ro.db_path.parent)
        return target_id, {
            "archived": True,
            "archived_at": None,
            "ir_sha256": None,
            "reason": "compiled",
        }
    if ro.exists() and ro.is_version_archived():
        resolved_id = (ro.get_meta("sequence_id") or target_id) if db_override else target_id
        return resolved_id, ro.version_archived_info()
    return None, {}


def find_archived_version(
    essay_id: str | None,
    db_path: Path | None,
    *,
    check_essay_id: bool = True,
    check_module_versions: str | None = None,
) -> tuple[str | None, dict[str, Any], tuple[str | None, BaseException] | None]:
    """Probe explicit ``db_path``, sequence ID, and module versions; fail closed on read errors."""
    if db_path is not None:
        fallback_id = (
            essay_id.strip()
            if isinstance(essay_id, str) and essay_id.strip()
            else (db_path.parent.name or "archived-version")
        )
        try:
            found_id, info = probe_version_archived(fallback_id, db_override=db_path)
            if found_id is not None:
                return found_id, info, None
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            return None, {}, (fallback_id, exc)

    modules_to_probe: list[str] = []
    if check_essay_id and isinstance(essay_id, str) and essay_id.strip():
        seq_id = essay_id.strip()
        try:
            found_id, info = probe_version_archived(seq_id)
            if found_id is not None:
                return found_id, info, None
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            return None, {}, (seq_id, exc)
        canonical_mod = seq_id.upper()
        if sequence_number(seq_id) is None and essay_id_error(canonical_mod) is None:
            modules_to_probe.append(canonical_mod)

    if (
        isinstance(check_module_versions, str)
        and check_module_versions.strip()
        and essay_id_error(check_module_versions.strip()) is None
    ):
        mod = check_module_versions.strip()
        if mod not in modules_to_probe:
            modules_to_probe.append(mod)

    for mod in modules_to_probe:
        try:
            nums = _checked_sequence_numbers(mod)
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            return None, {}, (mod, exc)
        for num in nums:
            cand_id = f"{mod}-{num}"
            try:
                found_id, info = probe_version_archived(cand_id)
                if found_id is not None:
                    return found_id, info, None
            except Exception as exc:
                if not is_archive_probe_error(exc):
                    raise
                return None, {}, (cand_id, exc)

    return None, {}, None


def resolve_archived_readonly_message(
    target_id: str,
    *,
    reason: str | None = None,
) -> str:
    """Return an honest read-only refusal message for ``target_id``, probing reason if omitted."""
    resolved_reason = reason
    if resolved_reason is None:
        try:
            resolved_reason = SequenceStore.open_readonly(target_id).version_archived_info()[
                "reason"
            ]
        except Exception as exc:
            if not is_archive_probe_error(exc):
                raise
            resolved_reason = None
    return version_archived_readonly_message(target_id, resolved_reason)


def archived_readonly_error(target_id: str, *, reason: str | None = None) -> WorkflowGateError:
    """Build a ``WorkflowGateError`` for a read-only archived version."""
    return WorkflowGateError(
        "version-archived-readonly",
        resolve_archived_readonly_message(target_id, reason=reason),
        next_step="Upload your edited Word file or start a new version to make changes.",
    )


def version_archived_refusal_parts(
    matched_seq_id: str,
    archived_info: Mapping[str, Any],
) -> tuple[str, str | None, dict[str, Any]]:
    """Return ``(summary, phase, data)`` tailored to compiled vs superseded archived versions."""
    reason = "superseded" if archived_info.get("reason") == "superseded" else "compiled"
    is_superseded = reason == "superseded"
    data: dict[str, Any] = {
        "read_only": True,
        "version_archived": True,
        "version_archived_reason": reason,
        "archived_at": archived_info.get("archived_at"),
        "format": "current",
        "status_label": "Saved version" if is_superseded else "Completed (archived)",
    }
    summary = version_archived_readonly_message(matched_seq_id, reason)
    return summary, (None if is_superseded else "COMPLETE"), data


def format_roll_forward_outcome_summary(
    rolled: Mapping[str, Any],
    *,
    reopened_module: bool = False,
) -> str:
    """Format a plain-English summary after rolling forward to a new essay version."""
    child_id = str(rolled["essay_id"])
    parent_id = str(rolled["parent_id"])
    stage = int(rolled["target_stage"])
    stage_label = str(rolled["stage_label"])
    prefix = f"Reopened {rolled['module']} and started " if reopened_module else "Started "
    frozen = [str(v) for v in (rolled.get("frozen_versions") or ()) if isinstance(v, str) and v]
    other_frozen = [v for v in frozen if v != parent_id]
    other_note = (
        f" Previous active version(s) {', '.join(other_frozen)} are now read-only saved versions."
        if other_frozen
        else ""
    )
    if rolled.get("fresh_start"):
        if parent_id in frozen:
            parent_state = "saved as a read-only version"
        elif rolled.get("parent_archived"):
            parent_state = "archived and untouched"
        else:
            parent_state = "untouched"
        return (
            f"{prefix}{child_id} fresh from {parent_id} at Stage {stage} ({stage_label}), "
            "keeping your brief, voice profile, research files, and provenance while clearing "
            f"the old argument plan and draft. {parent_id} stays {parent_state}.{other_note}"
        )
    if rolled.get("from_docx"):
        relinked = int(rolled.get("relinked_citations") or 0)
        unrec = rolled.get("unrecognized_citations") or []
        unrec_note = (
            f" {len(unrec)} hand-typed citation(s) could not be matched automatically and will be "
            "flagged for you to check."
            if unrec
            else ""
        )
        parent_clause = (
            f"{parent_id} is now a read-only saved version."
            if parent_id in frozen
            else f"{parent_id} stays archived and untouched."
        )
        return (
            f"{prefix}{child_id} from your edited Word file at Stage {stage} ({stage_label}), "
            f"re-linking {relinked} verified citation(s). {parent_clause}{other_note}{unrec_note}"
        )
    if parent_id in frozen:
        parent_clause = f"{parent_id} is now a read-only saved version."
    elif rolled.get("parent_archived"):
        parent_clause = f"{parent_id} stays archived and untouched."
    else:
        parent_clause = f"{parent_id} stays untouched."
    return (
        f"{prefix}{child_id} from {parent_id} at Stage {stage} ({stage_label}). "
        f"{parent_clause}{other_note}"
    )


def format_compile_preview_summary(
    seq_id: str,
    *,
    word_count: int = 0,
    blocker_count: int = 0,
    version_archived: bool = False,
    version_archived_reason: str | None = None,
    ready: bool = False,
    compiled: bool = False,
    gate_passed: bool = False,
    review_passed: bool = False,
    has_manuscript: bool = True,
) -> str:
    """Format the plain-English summary for ``essay_compile(action='preview')``."""
    if not has_manuscript:
        if version_archived:
            if version_archived_reason == "superseded":
                return (
                    f"Version {seq_id} is a read-only saved version with no drafted sections. "
                    "Switch to the current version or start a new version to make changes."
                )
            return version_archived_readonly_message(seq_id, version_archived_reason)
        return "No drafted sections exist yet. Finish drafting before compiling to Word."
    if version_archived:
        base = version_archived_readonly_message(seq_id, version_archived_reason)
        return base.replace(f"Version {seq_id} ", f"Version {seq_id} ({word_count} words) ", 1)
    if ready and compiled:
        return (
            f"Your final Word essay ({word_count} words) is already compiled and ready to review "
            "and submit."
        )
    if ready:
        return (
            f"Your essay ({word_count} words) passed all required checks, independent review, "
            "and your approval. Ready to compile the final Word files."
        )
    if not gate_passed:
        return f"Not ready to compile yet: {blocker_count} required check(s) must be fixed first."
    if not review_passed:
        return (
            "All automated checks passed, but independent review has not sealed the current "
            "draft yet. Run independent review before compiling."
        )
    return (
        f"Independent review passed ({word_count} words). "
        "Read the draft and approve it before creating your final Word files."
    )


def find_archived_delete_target(module: str, norm_ver: str | None) -> str | None:
    """Return the first archived sequence ID matching a delete target, failing closed on errors."""
    candidates = (
        (norm_ver,)
        if norm_ver
        else (
            tuple(f"{module}-{num}" for num in _checked_sequence_numbers(module))
            if essay_id_error(module) is None
            else ()
        )
    )
    for cand_id in candidates:
        archived_id, _info = probe_version_archived(cand_id)
        if archived_id is not None:
            return archived_id
    return None
