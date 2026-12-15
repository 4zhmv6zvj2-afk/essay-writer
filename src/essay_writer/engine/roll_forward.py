"""Pure roll-forward stage parser and atomic child-version builder for essay-writer vNext.

Creates a fresh child version (e.g. ``MOD101-2``) from an existing version (e.g. ``MOD101-1``)
without ever mutating the parent version folder or database:
- Parses human stage descriptions for Stages 1–4 while refusing Stage 5 / Compile / Complete /
  Archive jumps with plain-English explanations.
- Copies the parent folder cleanly into a staging directory (excluding old compiled deliverables,
  writing sheets, lock files, and legacy artifacts), optionally imports an edited ``.docx`` via
  ``word_import``, atomically resets ``sequence.db`` via ``reset_for_roll_forward``, and publishes
  the child directory with ``os.replace``.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Final

from essay_writer.domain.ir import EvidenceCatalog
from essay_writer.engine.fsm import compute_phase
from essay_writer.engine.word_import import WordImportResult, import_edited_word_manuscript
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import (
    DRAFT_JSON_NAME,
    SEQUENCE_DB_NAME,
    SOURCES_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
)
from essay_writer.word.docx_primitives import read_docx_bytes_bounded
from essay_writer.workspace.durable import refuse_repo_write, replace_bytes
from essay_writer.workspace.paths import (
    STAGE_POINTER_REL,
    STATE_FILENAME,
    essay_dir,
    is_archived,
    last_saved_path,
    sequence_dir,
    sequence_numbers,
    workspace_root,
    write_last_saved,
)
from essay_writer.workspace.vnext_projects import parse_sequence_id

ROLL_FORWARD_STAGE_NAMES: Final[dict[int, str]] = {
    1: "Brief and voice",
    2: "Evidence and plan",
    3: "Writing sheet and drafting",
    4: "Verify and revise",
}

_STAGE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:stage|phase)[\s:\-]+")
_NUMERIC_STAGE_WITH_LABEL_RE: Final[re.Pattern[str]] = re.compile(r"^([1-5])(?:\s*[-:–—(].*)?$")

_STAGE_1_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "1",
        "brief",
        "voice",
        "brief and voice",
        "brief & voice",
        "brief/voice",
        "assignment brief",
        "contract",
        "intake",
    }
)
_STAGE_2_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "2",
        "research",
        "sources",
        "evidence",
        "plan",
        "evidence and plan",
        "evidence & plan",
        "sources and plan",
        "sources & plan",
        "claim graph",
        "argument plan",
        "evidence graph",
    }
)
_STAGE_3_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "3",
        "draft",
        "drafting",
        "writing sheet",
        "micro writing sheet",
        "writing sheet and drafting",
        "writing sheet & drafting",
        "rewrite",
        "redraft",
    }
)
_STAGE_4_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "4",
        "verify",
        "revise",
        "review",
        "verify and revise",
        "verify & revise",
        "check",
        "gates",
        "independent review",
    }
)
_STAGE_5_BLOCKED_ALIASES: Final[frozenset[str]] = frozenset(
    {
        "5",
        "compile",
        "export",
        "word",
        "word export",
        "final",
        "final word",
        "final word export",
        "complete",
        "completed",
        "finished",
        "done",
        "archive",
        "archived",
        "compile and export",
        "submit",
    }
)

_STAGE_5_REFUSAL_MSG: Final[str] = (
    "I can't jump straight to final Word export because your edits haven't been checked or "
    "reviewed yet. Choose Stage 4 (Verify and revise) to check them first, or pick Stages 1–3 "
    "if you want to revisit your brief, sources, or drafting."
)
_STAGE_5_NEXT_STEP: Final[str] = (
    "Choose Stage 4 (Verify and revise), or pick Stage 1 (brief), Stage 2 (sources and plan), "
    "or Stage 3 (drafting)."
)
_UNRECOGNIZED_STAGE_MSG: Final[str] = (
    "I didn't recognize that stage. Choose Stage 4 (Verify and revise), or type Stage 1 (brief), "
    "Stage 2 (sources and plan), or Stage 3 (drafting)."
)

_EXCLUDED_COPY_DIRS: Final[frozenset[str]] = frozenset({".drafts", "backups"})
_EXCLUDED_COPY_EXACT_FILES: Final[frozenset[str]] = frozenset(
    {
        "writing-sheet.docx",
        "imported-edits.docx",
        STATE_FILENAME,
        DRAFT_JSON_NAME,
        SOURCES_NAME,
        Path(STAGE_POINTER_REL).name,
    }
)
_EXCLUDED_DELIVERABLE_SUFFIXES: Final[tuple[str, ...]] = (
    "-final.docx",
    "-findings.docx",
    "-comments.docx",
    "-provenance.json",
)


class RollForwardStageError(ValueError):
    """Plain-English refusal raised when a roll-forward stage choice is invalid or blocked."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "invalid-roll-forward-stage",
        next_step: str = _STAGE_5_NEXT_STEP,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step


def parse_roll_forward_stage(raw: str | int | None) -> int:
    """Parse a student or tool stage choice into ``1``, ``2``, ``3``, or ``4`` (default ``4``).

    Refuses Stage 5 / compile / export / complete / archive jumps, out-of-range numbers,
    booleans, and unrecognized text with plain-English ``RollForwardStageError``.
    """
    if raw is None:
        return 4
    if isinstance(raw, bool):
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    if isinstance(raw, int):
        if raw in (1, 2, 3, 4):
            return raw
        if raw == 5:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)
    if not isinstance(raw, str):
        raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)

    cleaned = " ".join(raw.strip().casefold().split())
    if not cleaned:
        return 4

    core = _STAGE_PREFIX_RE.sub("", cleaned).strip()
    if core in _STAGE_5_BLOCKED_ALIASES:
        raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
    if core in _STAGE_1_ALIASES:
        return 1
    if core in _STAGE_2_ALIASES:
        return 2
    if core in _STAGE_3_ALIASES:
        return 3
    if core in _STAGE_4_ALIASES:
        return 4

    num_match = _NUMERIC_STAGE_WITH_LABEL_RE.fullmatch(core)
    if num_match is not None:
        digit = int(num_match.group(1))
        if digit == 5:
            raise RollForwardStageError(_STAGE_5_REFUSAL_MSG)
        return digit

    raise RollForwardStageError(_UNRECOGNIZED_STAGE_MSG)


def _chain_has_symlink(path: Path, root: Path) -> bool:
    if root.is_symlink() or path.is_symlink():
        return True
    try:
        rel = path.relative_to(root)
    except ValueError:
        return True
    if ".." in rel.parts:
        return True
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def _remove_staging_tree(staging: Path, ws_root: Path) -> None:
    if _chain_has_symlink(staging, ws_root) or not staging.exists():
        return
    resolved = staging.resolve()
    base = ws_root.resolve()
    if resolved == base or not resolved.is_relative_to(base):
        return
    if resolved.is_dir():
        shutil.rmtree(resolved)


def _should_exclude_file(name: str, rel_dir: Path) -> bool:
    if name.endswith(".lock") or name.startswith(".tmp-"):
        return True
    lowered = name.casefold()
    if rel_dir == Path("."):
        if lowered in _EXCLUDED_COPY_EXACT_FILES:
            return True
        if any(lowered.endswith(suffix) for suffix in _EXCLUDED_DELIVERABLE_SUFFIXES):
            return True
    if (rel_dir / name).as_posix().casefold() == STAGE_POINTER_REL.casefold():
        return True
    return False


def _copy_parent_for_roll_forward(src_dir: Path, staging_dir: Path) -> None:
    """Symlink-safe copy of a parent version folder excluding compiled deliverables and legacy files."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src_dir, followlinks=False):
        current = Path(dirpath)
        rel = current.relative_to(src_dir)
        dirnames[:] = [
            name
            for name in sorted(dirnames)
            if name not in _EXCLUDED_COPY_DIRS and not (current / name).is_symlink()
        ]
        target_dir = staging_dir / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in sorted(filenames):
            if _should_exclude_file(name, rel):
                continue
            src_file = current / name
            if src_file.is_symlink() or not src_file.is_file():
                continue
            replace_bytes(target_dir / name, src_file.read_bytes())


def roll_forward_sequence(
    parent_id: str,
    *,
    target_stage: int | str | None = 4,
    edited_docx_path: Path | None = None,
    child_number: int | None = None,
) -> dict[str, Any]:
    """Atomically create a new child version from ``parent_id`` at ``target_stage`` (1–4).

    Never modifies ``parent_id``'s folder or ``sequence.db``. When ``edited_docx_path`` is
    supplied, imports the student's edited Word manuscript with deterministic Harvard-to-``@S#``
    re-linking and stores a copy at ``imported-edits.docx`` inside the new child folder.
    """
    parsed = parse_sequence_id(parent_id)
    if parsed is None:
        raise ValueError(f"{parent_id!r} is not a valid version ID (for example MOD101-1).")
    module, parent_num = parsed
    stage = parse_roll_forward_stage(target_stage)

    if is_archived(module):
        raise ValueError(f"{module} is archived. Reopen {module} before starting a new version.")

    ws_root = workspace_root()
    mod_dir = essay_dir(module)
    versions_dir = mod_dir / "versions"
    src_dir = sequence_dir(module, parent_num)
    last_path = last_saved_path(module)
    if (
        _chain_has_symlink(mod_dir, ws_root)
        or _chain_has_symlink(versions_dir, ws_root)
        or _chain_has_symlink(src_dir, ws_root)
        or _chain_has_symlink(last_path, ws_root)
    ):
        raise ValueError("Cannot roll forward through a symbolic link in the essay workspace.")

    if versions_dir.is_dir():
        for entry in versions_dir.iterdir():
            if entry.is_symlink():
                raise ValueError(
                    "Cannot roll forward through a symbolic link in the essay workspace."
                )

    if is_legacy_readonly_folder(src_dir):
        raise ValueError(
            f"{parent_id} was created in a previous version of Essay Writer (read-only) "
            "and cannot be rolled forward directly."
        )

    src_db = src_dir / SEQUENCE_DB_NAME
    if src_db.is_symlink():
        raise OSError(f"{SEQUENCE_DB_NAME} cannot be a symlink.")
    if not src_db.is_file():
        raise FileNotFoundError(src_db)

    edited_bytes: bytes | None = None
    edited_path_obj: Path | None = None
    if edited_docx_path is not None:
        edited_path_obj = Path(edited_docx_path)
        if edited_path_obj.suffix.lower() != ".docx":
            raise ValueError("Edited draft must be a Word (.docx) file.")
        edited_bytes = read_docx_bytes_bounded(edited_path_obj)

    existing_nums = sequence_numbers(module)
    if child_number is not None:
        if isinstance(child_number, bool) or not isinstance(child_number, int) or child_number < 1:
            raise ValueError("child_number must be a positive integer.")
        candidate_dir = sequence_dir(module, child_number)
        if _chain_has_symlink(candidate_dir, ws_root):
            raise ValueError("Cannot roll forward through a symbolic link in the essay workspace.")
        if child_number in existing_nums or candidate_dir.exists():
            raise ValueError(f"{module}-{child_number} already exists.")
        child_num = child_number
    else:
        child_num = (max(existing_nums) + 1) if existing_nums else (parent_num + 1)

    child_id = f"{module}-{child_num}"
    dst_dir = sequence_dir(module, child_num)
    staging = dst_dir.with_name(f".{child_num}.partial")

    if _chain_has_symlink(dst_dir, ws_root) or _chain_has_symlink(staging, ws_root):
        raise ValueError("Cannot roll forward through a symbolic link in the essay workspace.")
    if dst_dir.exists():
        raise ValueError(f"{child_id} already exists.")
    refuse_repo_write(dst_dir)
    refuse_repo_write(staging)

    word_result: WordImportResult | None = None
    try:
        _remove_staging_tree(staging, ws_root)
        _copy_parent_for_roll_forward(src_dir, staging)

        staging_db = staging / SEQUENCE_DB_NAME
        staging_store = SequenceStore(child_id, db_path=staging_db)

        if edited_path_obj is not None and edited_bytes is not None:
            contract = staging_store.load_contract()
            evidence = staging_store.load_evidence() or EvidenceCatalog(records=())
            parent_ms = staging_store.load_latest_manuscript()
            word_result = import_edited_word_manuscript(
                edited_path_obj,
                sequence_id=child_id,
                contract=contract,
                evidence=evidence,
                parent_manuscript=parent_ms,
            )
            replace_bytes(staging / "imported-edits.docx", edited_bytes)

        imported_tutor_comments = (
            [comment.to_dict() for comment in word_result.tutor_comments]
            if word_result is not None and word_result.tutor_comments
            else []
        )
        staging_store.reset_for_roll_forward(
            child_id,
            target_stage=stage,
            imported_manuscript=word_result.manuscript if word_result is not None else None,
            parent_id=parent_id,
            imported_docx_sha256=word_result.docx_sha256 if word_result is not None else None,
            tutor_comments=imported_tutor_comments,
        )

        # Remove transient staging lock file before publishing.
        staging_lock = staging / ".sequence.db.lock"
        if staging_lock.is_file() and not staging_lock.is_symlink():
            staging_lock.unlink()

        os.replace(staging, dst_dir)
    except BaseException:
        _remove_staging_tree(staging, ws_root)
        raise

    write_last_saved(module, child_num)

    ro_child = SequenceStore.open_readonly(child_id)
    ro_parent = SequenceStore.open_readonly(parent_id)
    child_phase = compute_phase(ro_child).value
    persisted_tutor_comments = ro_child.load_tutor_comments()

    result: dict[str, Any] = {
        "parent_id": parent_id,
        "essay_id": child_id,
        "module": module,
        "target_stage": stage,
        "stage_label": ROLL_FORWARD_STAGE_NAMES[stage],
        "phase": child_phase,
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
        "parent_archived": ro_parent.is_version_archived(),
    }
    if persisted_tutor_comments:
        result["untrusted"] = True
        result["untrusted_notice"] = UNTRUSTED_FENCE
    return result
