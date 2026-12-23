"""Shared error type and writable-essay validation for companion UI engine actions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.paths import (
    SEQUENCE_ID,
    is_archived,
    refuse_absolute_symlink_chain,
    work_dir,
)


class UiActionError(Exception):
    """Typed plain-language refusal raised by companion UI engine actions."""

    def __init__(
        self,
        code: str,
        message: str,
        next_step: str,
        *,
        essay_id: str | None = None,
        phase: str | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
        self.essay_id = essay_id
        self.phase = phase
        self.data = dict(data) if data is not None else None


class WritableSnapshot(Protocol):
    @property
    def version_archived(self) -> bool: ...

    @property
    def phase(self) -> str: ...


def validate_writable_essay_core[ErrorT: UiActionError, SnapshotT: WritableSnapshot](
    essay_id: object,
    *,
    error_cls: type[ErrorT],
    read_snapshot: Callable[[str, Path], SnapshotT],
    has_forbidden_chars: Callable[[str], bool],
    version_archived_next_step: str,
) -> tuple[str, Path, SequenceStore, SnapshotT]:
    """Validate an essay ID, filesystem path/symlinks, archive state, and open a writable store."""
    if not isinstance(essay_id, str) or has_forbidden_chars(essay_id):
        raise error_cls(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    if any(ch in essay_id for ch in ("/", "\\")) or ".." in essay_id:
        raise error_cls(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    cleaned = essay_id.strip()
    if not cleaned or not SEQUENCE_ID.fullmatch(cleaned):
        raise error_cls(
            "invalid-input",
            "Use a valid versioned essay ID such as URB7010-1.",
            "Choose a versioned essay project ID such as URB7010-1 and try again.",
        )

    seq_folder = work_dir(cleaned)
    try:
        refuse_absolute_symlink_chain(seq_folder)
    except OSError as exc:
        raise error_cls(
            "invalid-input",
            "This essay folder could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if seq_folder.is_symlink() or not seq_folder.is_dir():
        raise error_cls(
            "not-found",
            f"Essay project {cleaned} was not found.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    db_file = seq_folder / SEQUENCE_DB_NAME
    try:
        refuse_absolute_symlink_chain(db_file)
    except OSError as exc:
        raise error_cls(
            "invalid-input",
            "This essay database path could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if db_file.is_symlink():
        raise error_cls(
            "invalid-input",
            "This essay database path cannot be a symlink.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        )

    if not db_file.is_file():
        raise error_cls(
            "not-found",
            f"No saved database was found for {cleaned}.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    module_id = cleaned.rsplit("-", 1)[0]
    if is_archived(module_id):
        raise error_cls(
            "module-archived",
            "This module is archived and read-only.",
            "Unarchive the module or start a new essay project to make changes.",
            essay_id=cleaned,
        )

    try:
        snapshot = read_snapshot(cleaned, db_file)
    except (OSError, ValueError) as exc:
        raise error_cls(
            "not-found",
            f"Could not read saved data for {cleaned}.",
            "Refresh the essay list and try again.",
            essay_id=cleaned,
        ) from exc

    if snapshot.version_archived:
        raise error_cls(
            "version-archived-readonly",
            "This completed essay version is archived and read-only.",
            version_archived_next_step,
            essay_id=cleaned,
            phase=snapshot.phase,
        )

    store = SequenceStore(cleaned, db_path=db_file)
    return cleaned, db_file, store, snapshot
