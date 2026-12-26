"""Shared validation and optimistic-concurrency save guards for Draft tab edits."""

from __future__ import annotations

from typing import Final

from essay_writer.domain.ir import ManuscriptIR
from essay_writer.engine.ui_access import (
    UiActionError,
    WritableEssay,
    has_forbidden_single_line_chars,
    parse_sha256,
)
from essay_writer.engine.ui_access import (
    validate_writable_essay as validate_writable_essay_access,
)
from essay_writer.store.sequence_db import (
    ArchivedSequenceError,
    ManuscriptHashMismatchError,
    SequenceStore,
)
from essay_writer.workspace.paths import is_archived

MAX_ID_CHARS: Final[int] = 128


class DraftActionError(UiActionError):
    """Typed plain-language refusal raised by Draft tab engine actions."""


def draft_err(
    code: str, message: str, next_step: str, *, essay_id: str, phase: str
) -> DraftActionError:
    return DraftActionError(code, message, next_step, essay_id=essay_id, phase=phase)


def _stale_draft_err(stale_code: str, *, essay_id: str, phase: str) -> DraftActionError:
    return draft_err(
        stale_code,
        "The draft was updated since you opened it.",
        "Refresh the Draft tab to view the latest text before saving your edit.",
        essay_id=essay_id,
        phase=phase,
    )


def validate_writable_essay(essay_id: object) -> WritableEssay:
    """Validate an essay ID, link/junction safety, and archive state for Draft edits."""
    return validate_writable_essay_access(
        essay_id,
        error_cls=DraftActionError,
        version_archived_next_step="Start a new version if you want to edit this draft.",
    )


def require_draft_id(
    raw: object, *, message: str, next_step: str, essay_id: str, phase: str
) -> str:
    if (
        not isinstance(raw, str)
        or len(raw) > MAX_ID_CHARS
        or not raw.strip()
        or has_forbidden_single_line_chars(raw)
    ):
        raise draft_err("invalid-input", message, next_step, essay_id=essay_id, phase=phase)
    return raw.strip()


def require_expected_sha(raw: object, *, essay_id: str, phase: str) -> str:
    expected_sha = parse_sha256(raw)
    if expected_sha is None:
        raise draft_err(
            "invalid-input",
            "The draft version token was missing or invalid.",
            "Refresh the Draft tab and try saving again.",
            essay_id=essay_id,
            phase=phase,
        )
    return expected_sha


def validate_draft_edit_header(
    essay_id: object,
    section_id: object,
    expected_ir_sha256: object,
    *,
    section_next_step: str = "Refresh the Draft tab and select a section again.",
) -> tuple[WritableEssay, str, str]:
    """Validate writable essay, section ID, and SHA-256 token before payload checks."""
    writable = validate_writable_essay(essay_id)
    cleaned_id, phase = writable.essay_id, writable.phase
    sec_id = require_draft_id(
        section_id,
        message="Choose a valid section to edit.",
        next_step=section_next_step,
        essay_id=cleaned_id,
        phase=phase,
    )
    expected_sha = require_expected_sha(expected_ir_sha256, essay_id=cleaned_id, phase=phase)
    return writable, sec_id, expected_sha


def require_manuscript_matching_sha(
    manuscript: ManuscriptIR | None,
    expected_sha: str,
    *,
    stale_code: str,
    essay_id: str,
    phase: str,
) -> ManuscriptIR:
    """Verify a manuscript exists and matches ``expected_sha``."""
    if manuscript is None:
        raise draft_err(
            "not-found",
            "No saved draft exists yet for this essay.",
            "Finish drafting the section first, then edit it here.",
            essay_id=essay_id,
            phase=phase,
        )
    if manuscript.ir_sha256 != expected_sha:
        raise _stale_draft_err(stale_code, essay_id=essay_id, phase=phase)
    return manuscript


def save_draft_manuscript_checked(
    store: SequenceStore,
    manuscript: ManuscriptIR,
    *,
    expected_sha: str,
    summary: str,
    stale_code: str,
    essay_id: str,
    phase: str,
    check_module_archive: bool = False,
) -> None:
    """Save a manuscript edit atomically with exact DraftActionError mapping."""
    try:
        store.save_manuscript_if_hash_matches(
            manuscript, expected_ir_sha256=expected_sha, actor="student", summary=summary
        )
    except ArchivedSequenceError as exc:
        if check_module_archive and is_archived(essay_id.rsplit("-", 1)[0]):
            raise draft_err(
                "module-archived",
                "This module is archived and read-only.",
                "Unarchive the module or start a new essay project to make changes.",
                essay_id=essay_id,
                phase=phase,
            ) from exc
        raise draft_err(
            "version-archived-readonly",
            "This completed essay version is archived and read-only.",
            "Start a new version if you want to edit this draft.",
            essay_id=essay_id,
            phase=phase,
        ) from exc
    except ManuscriptHashMismatchError as exc:
        raise _stale_draft_err(stale_code, essay_id=essay_id, phase=phase) from exc
