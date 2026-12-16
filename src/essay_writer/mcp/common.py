"""Shared response, error, guard, and roll-forward helpers for vNext MCP tools."""

from __future__ import annotations

import hashlib
import json
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import redaction as diagnostics_redaction
from essay_writer.domain.ir import ManuscriptIR, RubricRow
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.compiler import CompileError
from essay_writer.engine.evidence_verify import load_verified_source_texts
from essay_writer.engine.fsm import WorkflowGateError, compute_phase
from essay_writer.engine.gates import GateReport, run_unified_gates
from essay_writer.engine.reviewer import RubricNumericScoreError
from essay_writer.engine.roll_forward import (
    ROLL_FORWARD_STAGE_NAMES,
    RollForwardStageError,
    parse_roll_forward_stage,
    roll_forward_sequence,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    stage_roll_forward_action,
    supports_elicitation,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
    sequence_db_path,
)
from essay_writer.word.docx_primitives import read_docx_bytes_bounded
from essay_writer.workspace.durable import RepoSaveRefused, replace_bytes
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    archived_path,
    confine,
    essay_dir,
    essay_id_error,
    is_archived,
    module_code,
    read_last_saved,
    refuse_internal_volume,
    sequence_dir,
    sequence_numbers,
    unassigned_dir,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES
from essay_writer.workspace.vnext_projects import (
    normalize_version_target,
    parse_sequence_id,
    unarchive_module_direct,
)

_SHA256_HEX_RE: Final[re.Pattern[str]] = re.compile(r"\b[0-9a-fA-F]{64}\b")
_TRACEBACK_RE: Final[re.Pattern[str]] = re.compile(r"Traceback \(most recent call last\):[\s\S]*")
_SQLITE_ERR_RE: Final[re.Pattern[str]] = re.compile(r"\bsqlite3\.[A-Za-z_]+\b")
_JARGON_SUBS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"\bEQR\b"), "independent review"),
    (re.compile(r"\bbase_ir_sha256\b"), "draft version"),
    (re.compile(r"\bir_sha256\b"), "draft version"),
    (re.compile(r"\bManuscriptIR\b"), "draft"),
    (re.compile(r"\bSequenceStore\b"), "essay record"),
    (re.compile(r"\bpending_tx\b"), "saved preview"),
    (re.compile(r"\bClaimGraph\b"), "argument plan"),
    (re.compile(r"\bEvidenceCatalog\b"), "source list"),
    (re.compile(r"\bpreviewFingerprint\b"), "preview confirmation"),
    (re.compile(r"\bStylometricProfile\b"), "voice profile"),
    (re.compile(r"\bAssignmentContract\b"), "assignment summary"),
    (re.compile(r"\bReviewVerdict\b"), "review outcome"),
)

DEFAULT_ERROR_SUMMARY: Final[str] = "That step could not be completed right now."
DEFAULT_ERROR_NEXT_STEP: Final[str] = (
    "Review the message above and try that step again, or ask to pack a support zip."
)
_LEGACY_FINGERPRINT_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|(?<=[.!?\n]))[^.!?\n]*previewFingerprint[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)
_MAC_SYSTEM_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})
_STUDENT_TEXT_DATA_KEYS: Final[frozenset[str]] = frozenset(
    {"notice", "local_notice", "reason", "message", "summary", "next", "error"}
)


def sanitize_student_text(text: str, *, fallback: str = "Done.") -> str:
    """Guarantee calm, plain-English student prose free of tracebacks, hashes, secrets, and paths."""
    if not isinstance(text, str) or not text.strip():
        return fallback
    cleaned = _TRACEBACK_RE.sub("", text).strip()
    if "previewfingerprint" in cleaned.casefold():
        cleaned = _LEGACY_FINGERPRINT_SENTENCE_RE.sub("", cleaned).strip()
    cleaned = _SQLITE_ERR_RE.sub("storage issue", cleaned)
    cleaned = _SHA256_HEX_RE.sub("the current draft version", cleaned)
    for pattern, replacement in _JARGON_SUBS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = diagnostics_redaction.scrub(cleaned)
    cleaned = " ".join(cleaned.splitlines()).strip() if "\n\n\n" in cleaned else cleaned.strip()
    return cleaned or fallback


def default_next_step_for_code(error_code: str | None) -> str:
    """Return the default plain-English next step for a stable vNext error code."""
    mapping: dict[str, str] = {
        "missing-manuscript": "Draft and save at least one section first, then try compiling again.",
        "missing-sequence": "Create or resume an essay project first, then try that step again.",
        "unreviewed-manuscript": (
            "Run independent review on the latest saved draft first, then approve it for Word export."
        ),
        "student-approval-required": (
            "Read the reviewed draft and approve it for final Word export, then compile again."
        ),
        "gate-blockers": (
            "Fix the flagged citation, source, or assignment checks in your draft and run independent review again."
        ),
        "word-render-failed": (
            "Check your draft formatting and verified sources, then try compiling again or pack a support zip."
        ),
        "plan-approval-required": (
            "Review the assignment summary and section argument plan, then approve the plan to begin drafting."
        ),
        "writing-sheet-required": (
            "Offer the quick Micro Writing Sheet to capture a few rough points, or record an explicit skip."
        ),
        "reviewer-seat-required": (
            "Run independent review on the separate reviewer connection so the draft stays read-only."
        ),
        "writer-seat-only": "Switch back to the writer connection to edit or compile the essay.",
        "unknown-action": "Pick one of the supported actions listed above and try again.",
        "unknown-tool": "Use one of the available Essay Writer tools and try again.",
        "invalid-mode": "Pick one of the supported modes listed above and try again.",
        "invalid-input": "Check the missing or invalid detail mentioned above and try that step again.",
        "not-found": "Check the essay name or file path, or list your essays to choose an existing one.",
        "repo-write-refused": "Use your normal essay folder outside the application directory and try again.",
        "symlink-refused": "Move or copy the file into a regular folder (not a shortcut or alias) and try again.",
        "storage-error": "Wait a moment and try again, or ask to pack a privacy-scrubbed support zip.",
        "io-error": "Check that the file is not locked in another app and folder permissions allow saving, then try again.",
        "tx-stale": "Generate a fresh preview against the latest draft before confirming.",
        "tx-missing": "Create a new preview first, then confirm or discard it.",
        "legacy-format-readonly": (
            "You can finish editing your existing Word drafts directly in Microsoft Word, or start "
            "a fresh essay in the new format using those same brief and PDF files."
        ),
        "version-archived-readonly": (
            "Upload your edited Word file or start a new version to make changes."
        ),
        "invalid-roll-forward-stage": (
            "Choose Stage 4 (Verify and revise), or pick Stage 1 (brief), Stage 2 (sources and plan), "
            "or Stage 3 (drafting)."
        ),
        "rubric-numeric-score-forbidden": (
            "Rewrite the examiner feedback in plain qualitative language tied to the rubric "
            "criteria without marks out of 100 or predicted grades, then record the verdict again."
        ),
        "evidence-source-in-use": (
            "Remove or replace citations to that source in your argument plan or saved draft "
            "first, then try removing the source again."
        ),
    }
    if error_code and error_code in mapping:
        return mapping[error_code]
    return DEFAULT_ERROR_NEXT_STEP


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


def format_student_error(exc: BaseException) -> tuple[str, str, str]:
    """Map internal exceptions to calm plain-English messages, stable codes, and next steps."""
    if isinstance(exc, RubricNumericScoreError):
        diagnostics_incident.note(
            "rubric-numeric-score-forbidden",
            severity="info",
            disposition="refuse",
            tool="essay_review",
            step="record-verdict",
        )
        msg = sanitize_student_text(exc.message, fallback=DEFAULT_ERROR_SUMMARY)
        step = sanitize_student_text(exc.next_step, fallback=default_next_step_for_code(exc.code))
        return exc.code, msg, step
    if isinstance(exc, RollForwardStageError):
        msg = sanitize_student_text(exc.message, fallback=DEFAULT_ERROR_SUMMARY)
        step = sanitize_student_text(exc.next_step, fallback=default_next_step_for_code(exc.code))
        return exc.code, msg, step
    if isinstance(exc, WorkflowGateError):
        msg = sanitize_student_text(exc.message, fallback=DEFAULT_ERROR_SUMMARY)
        step = sanitize_student_text(exc.next_step, fallback=default_next_step_for_code(exc.code))
        return exc.code, msg, step
    if isinstance(exc, CompileError):
        code = (
            exc.code.strip() if isinstance(exc.code, str) and exc.code.strip() else "compile-error"
        )
        fallback_msg = default_compile_error_message(code)
        msg = sanitize_student_text(exc.message, fallback=fallback_msg)
        if msg == "Done.":
            msg = fallback_msg
        return code, msg, default_next_step_for_code(code)
    if isinstance(exc, RepoSaveRefused):
        return (
            "repo-write-refused",
            "Files cannot be saved inside the application folder. Please use your normal essay folder.",
            default_next_step_for_code("repo-write-refused"),
        )
    if isinstance(exc, FileNotFoundError):
        return (
            "not-found",
            "That essay or file could not be found yet. Check the essay name or create it first.",
            default_next_step_for_code("not-found"),
        )
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    if exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower():
        return (
            "storage-error",
            "Your essay record could not be updated right now. Please try again, or ask me to pack a support zip.",
            default_next_step_for_code("storage-error"),
        )
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        fallback_msg = "Some required details were missing or formatted unexpectedly. Please check and try again."
        raw_err = str(exc)[:4000]
        msg = sanitize_student_text(raw_err, fallback=fallback_msg)
        if not msg or msg == "Done.":
            msg = fallback_msg
        return "invalid-input", msg, default_next_step_for_code("invalid-input")
    if isinstance(exc, OSError):
        lower_err = str(exc).lower()
        if "symlink" in lower_err or "symbolic link" in lower_err:
            return (
                "symlink-refused",
                "For safety, linked folders or shortcuts cannot be used here. Choose a regular folder instead.",
                default_next_step_for_code("symlink-refused"),
            )
        return (
            "io-error",
            "A file could not be read or saved right now. Please check folder permissions and try again.",
            default_next_step_for_code("io-error"),
        )
    return (
        "unexpected-error",
        "Something unexpected happened on that step. Please try again, or ask me to pack a support zip.",
        DEFAULT_ERROR_NEXT_STEP,
    )


def _scrub_mcp_data_value(value: Any, *, key: str | None = None) -> Any:
    """Recursively scrub secrets from MCP data payloads and scrub paths from student text fields."""
    if isinstance(value, Mapping):
        return {
            str(k): _scrub_mcp_data_value(v, key=str(k))
            for k, v in value.items()
            if str(k) != "previewFingerprint"
        }
    if isinstance(value, list):
        return [_scrub_mcp_data_value(item, key=key) for item in value]
    if isinstance(value, tuple):
        return [_scrub_mcp_data_value(item, key=key) for item in value]
    if isinstance(value, str):
        if key in _STUDENT_TEXT_DATA_KEYS:
            return diagnostics_redaction.scrub(value)
        return diagnostics_redaction.scrub_preserving_paths(value)
    return value


def strip_legacy_fingerprint_keys(value: Any) -> Any:
    """Recursively remove legacy ``previewFingerprint`` keys from serialized tool payloads."""
    if isinstance(value, Mapping):
        return {
            str(k): strip_legacy_fingerprint_keys(v)
            for k, v in value.items()
            if str(k) != "previewFingerprint"
        }
    if isinstance(value, list):
        return [strip_legacy_fingerprint_keys(item) for item in value]
    if isinstance(value, tuple):
        return [strip_legacy_fingerprint_keys(item) for item in value]
    return value


def make_result(
    *,
    tool: str,
    action: str,
    ok: bool,
    summary: str,
    essay_id: str | None = None,
    phase: str | None = None,
    error_code: str | None = None,
    next_step: str | None = None,
    data: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Build a dual-channel MCP CallToolResult with plain-English text and structuredContent."""
    if ok:
        student_text = sanitize_student_text(summary)
        clean_next: str | None = None
        if isinstance(next_step, str) and next_step.strip():
            candidate_next = sanitize_student_text(next_step, fallback="")
            if candidate_next and candidate_next != "Done.":
                clean_next = candidate_next
        display_text = student_text
    else:
        student_text = sanitize_student_text(summary, fallback=DEFAULT_ERROR_SUMMARY)
        if student_text == "Done.":
            student_text = DEFAULT_ERROR_SUMMARY
        fallback_next = default_next_step_for_code(error_code)
        raw_next = next_step if isinstance(next_step, str) and next_step.strip() else fallback_next
        clean_next = sanitize_student_text(raw_next, fallback=fallback_next)
        if not clean_next or clean_next == "Done.":
            clean_next = fallback_next
        display_text = (
            f"{student_text} Next step: {clean_next}"
            if clean_next.casefold() not in student_text.casefold()
            else student_text
        )

    structured: dict[str, Any] = {
        "ok": ok,
        "tool": tool,
        "action": action,
        "summary": student_text,
        "next_step": clean_next,
        "error_code": error_code,
        "essay_id": essay_id,
        "phase": phase,
        "data": dict(data) if data is not None else {},
    }
    if extra:
        for key, value in extra.items():
            structured[key] = value
    sanitized_structured = _scrub_mcp_data_value(structured)
    payload_json = json.dumps(
        sanitized_structured,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return types.CallToolResult(
        content=[
            types.TextContent(type="text", text=display_text),
            types.TextContent(type="text", text=payload_json),
        ],
        structured_content=sanitized_structured,
        is_error=not ok,
    )


def require_str(args: Mapping[str, Any], key: str, label: str | None = None) -> str:
    """Require a non-empty stripped string argument or raise ValueError."""
    raw = args.get(key)
    if not isinstance(raw, str) or not raw.strip():
        field = label or key.replace("_", " ")
        raise ValueError(f"Please provide {field}.")
    return raw.strip()


def optional_str(args: Mapping[str, Any], key: str) -> str | None:
    """Return a non-empty stripped string argument or None."""
    raw = args.get(key)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


_SENSITIVE_SOURCE_NAMES: Final[frozenset[str]] = frozenset(
    {*SETUP_SENSITIVE_FILES, "incident.jsonl", SEQUENCE_DB_NAME, ".sequence.db.lock"}
)
MAX_UPLOAD_FILE_BYTES: Final[int] = 50 * 1024 * 1024


def optional_db_path(args: Mapping[str, Any]) -> Path | None:
    """Extract an optional explicit sequence.db path override from tool arguments."""
    raw = optional_str(args, "db_path")
    if raw is None:
        return None
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        raise ValueError("Custom database paths are not allowed.")
    if raw.startswith("~"):
        raise ValueError("Custom database paths are not allowed.")
    if any(part == ".." for part in raw.replace("\\", "/").split("/")):
        raise ValueError("Custom database paths are not allowed.")
    return Path(raw)


def confine_db_path_for_sequence(essay_id: str, db_path: Path | None) -> Path | None:
    """Confine an explicit ``db_path`` override strictly to ``sequence_db_path(essay_id)``."""
    if db_path is None:
        return None
    if db_path.name.casefold() != SEQUENCE_DB_NAME:
        raise ValueError("Custom database paths are not allowed.")
    refuse_absolute_symlink_chain(db_path)
    expected = sequence_db_path(essay_id).resolve()
    try:
        resolved = db_path.resolve()
    except OSError as exc:
        raise ValueError("Custom database paths are not allowed.") from exc
    if resolved != expected:
        raise ValueError("Custom database paths are not allowed.")
    return db_path


def store_for(essay_id: str, args: Mapping[str, Any], *, read_only: bool = False) -> SequenceStore:
    """Open a read-write or read-only SequenceStore for ``essay_id`` and ``args``."""
    db_path = confine_db_path_for_sequence(essay_id, optional_db_path(args))
    if read_only:
        return SequenceStore.open_readonly(essay_id, db_path=db_path)
    return SequenceStore(essay_id, db_path=db_path)


def validate_upload_source_path(
    src: Path,
    *,
    active_essay_id: str | None = None,
    active_module: str | None = None,
    max_bytes: int = MAX_UPLOAD_FILE_BYTES,
) -> Path:
    """Validate an uploaded or roll-forward source path against secrets, dotfiles, volumes, cross-essay reads, and size."""
    if refuse_internal_volume(src):
        raise ValueError("Files on protected volumes cannot be read here.")
    if src.is_symlink():
        raise OSError("Uploaded files cannot be symlinks.")
    try:
        resolved = src.resolve(strict=True)
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise ValueError("That file path is not valid.") from exc

    leaf_folded = resolved.name.strip().casefold()
    if (
        leaf_folded in _SENSITIVE_SOURCE_NAMES
        or leaf_folded.startswith(f"{SEQUENCE_DB_NAME}-")
        or resolved.name.startswith(".")
    ):
        raise ValueError("Internal setup, secret, or database files cannot be uploaded.")

    try:
        ew_home = (Path.home() / ".essay-writer").resolve()
        if resolved == ew_home or resolved.is_relative_to(ew_home):
            raise ValueError("Internal Essay Writer configuration files cannot be uploaded.")
    except OSError:
        pass

    ws_resolved = workspace_root().resolve()
    in_ws = resolved == ws_resolved or resolved.is_relative_to(ws_resolved)
    parts_to_check = resolved.relative_to(ws_resolved).parts if in_ws else resolved.parts
    if any(part.startswith(".") for part in parts_to_check if part not in {"", "."}):
        raise ValueError("Hidden files and dot-directories cannot be uploaded.")

    effective_mod = active_module
    if effective_mod is None and active_essay_id:
        try:
            effective_mod = module_code(active_essay_id)
        except ValueError:
            effective_mod = None

    # Block cross-essay reads inside Essay-writer/ and uploads/
    essays_root = (ws_resolved / SETUP_DIRNAME).resolve()
    if resolved.is_relative_to(essays_root):
        rel_parts = resolved.relative_to(essays_root).parts
        if rel_parts:
            target_mod = rel_parts[0]
            if effective_mod and target_mod != effective_mod:
                raise ValueError("Files from another essay project cannot be uploaded here.")
            if active_essay_id and len(rel_parts) >= 3 and rel_parts[1] == "versions":
                active_dir = work_dir(active_essay_id).resolve()
                if not resolved.is_relative_to(active_dir):
                    raise ValueError("Files from another essay version cannot be uploaded here.")

    uploads_root = (ws_resolved / "uploads").resolve()
    if resolved.is_relative_to(uploads_root):
        rel_up = resolved.relative_to(uploads_root).parts
        if rel_up and effective_mod and rel_up[0] != effective_mod:
            raise ValueError("Files from another module's uploads folder cannot be uploaded here.")

    st = src.lstat()
    if stat.S_ISLNK(st.st_mode):
        raise OSError("Uploaded files cannot be symlinks.")
    if not stat.S_ISREG(st.st_mode):
        raise FileNotFoundError(src)
    if st.st_size > max_bytes:
        raise ValueError(
            f"That file is too large to upload (maximum {max_bytes // (1024 * 1024)} MB)."
        )
    return src


def coerce_bool(value: Any, *, default: bool = False) -> bool:
    """Return ``value`` if it is a strict bool, else ``default``."""
    if isinstance(value, bool):
        return value
    return default


def legacy_summary(result: Mapping[str, Any], fallback_ok: str, fallback_err: str) -> str:
    """Extract a clean student-facing summary from a wrapped helper result dictionary."""
    ok = result.get("ok") is True
    keys = (
        ("next", "message", "summary", "reason") if ok else ("reason", "message", "summary", "next")
    )
    for key in keys:
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            cleaned = sanitize_student_text(val, fallback="")
            if cleaned and cleaned != "Done.":
                return cleaned
    return fallback_ok if ok else fallback_err


def legacy_next_step(result: Mapping[str, Any], fallback_err_next: str) -> str | None:
    """Extract a clean next step from a failed wrapped helper result dictionary."""
    if result.get("ok") is True:
        return None
    raw_next = result.get("next")
    if isinstance(raw_next, str) and raw_next.strip():
        cleaned = sanitize_student_text(raw_next, fallback="")
        if cleaned and cleaned != "Done.":
            return cleaned
    return fallback_err_next


def run_two_step_action(
    call_fn: Callable[[str, str | None], Mapping[str, Any]],
    *,
    requested_step: str | None = None,
    preview_fingerprint: str | None = None,
    auto_save: bool = False,
) -> dict[str, Any]:
    """Execute a wrapped 2-step preview/save helper; never auto-chain preview->save unless opted in."""
    if requested_step == "preview":
        return dict(call_fn("preview", None))
    if requested_step == "save":
        if preview_fingerprint or not auto_save:
            return dict(call_fn("save", preview_fingerprint))
        first = dict(call_fn("preview", None))
        if first.get("ok") is not True or first.get("wrote") is True or first.get("stored") is True:
            return first
        if first.get("sequence_pick") or first.get("roll_forward_ask"):
            return first
        fp = optional_str(first, "previewFingerprint")
        return dict(call_fn("save", fp))

    first = dict(call_fn("preview", None))
    if not auto_save:
        return first
    if first.get("ok") is not True or first.get("wrote") is True or first.get("stored") is True:
        return first
    if first.get("sequence_pick") or first.get("roll_forward_ask"):
        return first
    fp = optional_str(first, "previewFingerprint")
    return dict(call_fn("save", fp))


def legacy_readonly_refusal(
    tool: str,
    action: str,
    essay_id: str | None,
    args: Mapping[str, Any],
    *,
    extra_ids: Sequence[str | None] = (),
    check_module_versions: str | None = None,
) -> types.CallToolResult | None:
    """Refuse vNext operations on pre-update legacy folders without mutating a single file."""
    matched_label: str | None = None
    db_path = optional_db_path(args)
    if db_path is not None and is_legacy_readonly_folder(db_path.parent):
        matched_label = essay_id or db_path.parent.name

    if matched_label is None:
        for candidate_id in (essay_id, *extra_ids):
            if not isinstance(candidate_id, str) or not candidate_id.strip():
                continue
            cleaned = candidate_id.strip()
            try:
                folder = work_dir(cleaned)
            except ValueError:
                continue
            if is_legacy_readonly_folder(folder):
                matched_label = cleaned
                break

    if (
        matched_label is None
        and isinstance(check_module_versions, str)
        and check_module_versions.strip()
    ):
        mod = check_module_versions.strip()
        if essay_id_error(mod) is None:
            if is_legacy_readonly_folder(essay_dir(mod)):
                matched_label = mod
            else:
                for num in sequence_numbers(mod):
                    seq_folder = sequence_dir(mod, num)
                    if is_legacy_readonly_folder(seq_folder):
                        matched_label = f"{mod}-{num}"
                        break

    if matched_label is None:
        return None
    return make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code="legacy-format-readonly",
        essay_id=essay_id or matched_label,
        summary=(
            f"{matched_label} was created in a previous version of Essay Writer and is kept read-only "
            "so nothing in it is altered. Your PDFs and Word drafts remain safely untouched in its folder."
        ),
        next_step=(
            "You can finish editing those Word drafts directly in Microsoft Word, or start a fresh "
            "essay in the new format using the same brief and PDF files."
        ),
        data={
            "read_only": True,
            "format": "previous_version_readonly",
            "status_label": "Previous version (read-only)",
        },
    )


def version_archived_refusal(
    tool: str,
    action: str,
    essay_id: str | None,
    args: Mapping[str, Any],
    *,
    check_essay_id: bool = True,
    check_module_versions: str | None = None,
) -> types.CallToolResult | None:
    """Refuse any mutating action on a completed, archived version without touching its database."""
    matched_seq_id: str | None = None
    archived_info: dict[str, Any] = {}

    db_path = optional_db_path(args)
    if db_path is not None:
        fallback_id = (
            essay_id.strip()
            if isinstance(essay_id, str) and essay_id.strip()
            else (db_path.parent.name or "archived-version")
        )
        try:
            ro_override = SequenceStore.open_readonly(fallback_id, db_path=db_path)
            if ro_override.exists() and ro_override.is_version_archived():
                matched_seq_id = ro_override.get_meta("sequence_id") or fallback_id
                archived_info = ro_override.version_archived_info()
        except (ValueError, OSError):
            pass

    if matched_seq_id is None and check_essay_id and isinstance(essay_id, str) and essay_id.strip():
        seq_id = essay_id.strip()
        try:
            ro_store = SequenceStore.open_readonly(seq_id)
            if ro_store.exists() and ro_store.is_version_archived():
                matched_seq_id = seq_id
                archived_info = ro_store.version_archived_info()
        except (ValueError, OSError):
            pass

    if (
        matched_seq_id is None
        and isinstance(check_module_versions, str)
        and check_module_versions.strip()
        and essay_id_error(check_module_versions.strip()) is None
    ):
        mod = check_module_versions.strip()
        for num in sequence_numbers(mod):
            cand_id = f"{mod}-{num}"
            try:
                ro_cand = SequenceStore.open_readonly(cand_id)
                if ro_cand.exists() and ro_cand.is_version_archived():
                    matched_seq_id = cand_id
                    archived_info = ro_cand.version_archived_info()
                    break
            except (ValueError, OSError):
                continue

    if matched_seq_id is None:
        candidate_modules: list[str] = []
        if check_essay_id and isinstance(essay_id, str) and essay_id.strip():
            try:
                candidate_modules.append(module_code(essay_id.strip()))
            except ValueError:
                pass
        if (
            isinstance(check_module_versions, str)
            and check_module_versions.strip()
            and essay_id_error(check_module_versions.strip()) is None
        ):
            mod_cand = check_module_versions.strip()
            if mod_cand not in candidate_modules:
                candidate_modules.append(mod_cand)
        for mod_cand in candidate_modules:
            if is_archived(mod_cand):
                return make_result(
                    tool=tool,
                    action=action,
                    ok=False,
                    error_code="module-archived",
                    essay_id=essay_id or mod_cand,
                    summary=(
                        f"Module {mod_cand} is archived so its essays stay protected. "
                        f"Unarchive {mod_cand} first to make changes."
                    ),
                    next_step=(f"Unarchive {mod_cand} first, or reopen it to start a new version."),
                    data={
                        "read_only": True,
                        "module_archived": True,
                        "module": mod_cand,
                    },
                )
        return None
    diagnostics_incident.note(
        "version-archived-readonly",
        severity="info",
        disposition="refuse",
        tool=tool,
        step=action.replace("_", "-"),
        sequence=matched_seq_id,
    )
    return make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code="version-archived-readonly",
        essay_id=matched_seq_id,
        phase="COMPLETE",
        summary=(
            f"Version {matched_seq_id} is finished and archived so your approved Word file stays protected. "
            "Start a new version to make changes."
        ),
        next_step="Upload your edited Word file or start a new version to make changes.",
        data={
            "read_only": True,
            "version_archived": True,
            "archived_at": archived_info.get("archived_at"),
            "format": "current",
            "status_label": "Completed (archived)",
        },
    )


def refuse_symlink_chain(path: Path, stop_at: Path) -> None:
    """Reject symlinks on ``path`` or any intermediate parent down to ``stop_at``."""
    cur = path
    while True:
        if cur.is_symlink():
            raise OSError(f"{cur.name} cannot be a symlink.")
        if cur == stop_at or cur.parent == cur:
            break
        cur = cur.parent


def refuse_absolute_symlink_chain(path: Path) -> None:
    """Reject symlinks on ``path`` or any ancestor directory (ignoring macOS root OS links)."""
    cur = path
    while True:
        is_os_root_link = (
            cur.parent == cur.parent.parent and cur.name in _MAC_SYSTEM_ROOT_SYMLINK_NAMES
        )
        if cur.is_symlink() and not is_os_root_link:
            raise OSError(f"{cur.name or str(cur)} cannot be a symlink.")
        if cur.parent == cur:
            break
        cur = cur.parent


def parse_rubric_row(item: Mapping[str, Any]) -> RubricRow:
    """Normalize rubric row aliases (weight/description/details) into a RubricRow."""
    normalized = dict(item)
    if "weight_percent" not in normalized and "weight" in normalized:
        normalized["weight_percent"] = normalized["weight"]
    if "top_band_description" not in normalized:
        if "description" in normalized:
            normalized["top_band_description"] = normalized["description"]
        elif "details" in normalized:
            normalized["top_band_description"] = normalized["details"]
    return RubricRow.from_dict(normalized)


def validate_draft_ready_for_approval(
    store: SequenceStore,
    *,
    expected_ir_sha256: str | None = None,
    expected_contract_sha256: str | None = None,
    expected_evidence_sha256: str | None = None,
    word_count_acknowledged: bool | None = None,
) -> tuple[ManuscriptIR, GateReport, bool]:
    """Verify manuscript presence, plan approval, contract/evidence bindings, verdict, and live gates."""
    manuscript = store.load_latest_manuscript()
    if manuscript is None:
        raise CompileError(
            "missing-manuscript",
            "No saved draft exists yet. Draft and review your sections before approving for Word export.",
        )
    if expected_ir_sha256 is not None:
        cleaned = expected_ir_sha256.strip()
        if not cleaned or cleaned != manuscript.ir_sha256:
            raise CompileError(
                "unreviewed-manuscript",
                "Your draft changed since this approval preview was created. "
                "Run independent review on the latest draft before approving it for Word export.",
                details={"ir_sha256": manuscript.ir_sha256},
            )
    contract = store.load_contract()
    evidence = store.load_evidence()
    claim_graph = store.load_claim_graph()
    if store.is_contract_reopen_required() or (
        contract is not None and claim_graph is not None and not store.is_plan_approved()
    ):
        raise CompileError(
            "plan-approval-required",
            "Your assignment summary or argument plan changed and needs approval before approving the draft.",
            details={"ir_sha256": manuscript.ir_sha256},
        )
    if store.is_drafting_reopen_required():
        raise CompileError(
            "unreviewed-manuscript",
            "Drafting was reopened for this version. Finish revising and run independent review before approving.",
            details={"ir_sha256": manuscript.ir_sha256},
        )
    if contract is not None:
        live_contract_sha = contract.content_sha256()
        if (
            expected_contract_sha256 is not None
            and expected_contract_sha256.strip()
            and expected_contract_sha256.strip() != live_contract_sha
        ) or (manuscript.contract_sha256 and manuscript.contract_sha256 != live_contract_sha):
            raise CompileError(
                "unreviewed-manuscript",
                "Your assignment summary changed after this draft was reviewed. "
                "Approve the updated plan and re-run independent review before approving for Word export.",
                details={"ir_sha256": manuscript.ir_sha256},
            )
    if evidence is not None:
        live_evidence_sha = evidence.catalog_sha256
        if (
            expected_evidence_sha256 is not None
            and expected_evidence_sha256.strip()
            and expected_evidence_sha256.strip() != live_evidence_sha
        ) or (manuscript.evidence_sha256 and manuscript.evidence_sha256 != live_evidence_sha):
            raise CompileError(
                "unreviewed-manuscript",
                "Your verified source list changed after this draft was reviewed. "
                "Re-run independent review on the latest draft before approving for Word export.",
                details={"ir_sha256": manuscript.ir_sha256},
            )
    verdict = store.load_passing_verdict_for(manuscript.ir_sha256)
    if (
        verdict is None
        or not verdict.passed
        or verdict.reviewer_seat != "reviewer"
        or verdict.ir_sha256 != manuscript.ir_sha256
    ):
        raise CompileError(
            "unreviewed-manuscript",
            "This draft has changed or has not passed independent review yet. "
            "Run independent review before approving it for Word export.",
            details={"ir_sha256": manuscript.ir_sha256},
        )
    profile = store.load_profile()
    effective_wc_ack = (
        word_count_acknowledged
        if isinstance(word_count_acknowledged, bool)
        else store.is_word_count_acknowledged(manuscript.ir_sha256)
    )
    loaded_evidence = load_verified_source_texts(
        store.essay_id,
        evidence,
        base_dir=store.db_path.parent,
    )
    gate_report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        profile=profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded_evidence.edge_stripped_texts_by_source_id,
        disk_blockers=loaded_evidence.disk_blockers,
        word_count_acknowledged=effective_wc_ack,
    )
    if not gate_report.passed:
        first_msg = (
            gate_report.blockers[0].message if gate_report.blockers else "Gate check failed."
        )
        raise CompileError(
            "gate-blockers",
            f"Cannot approve draft while {len(gate_report.blockers)} required check(s) still fail: "
            f"{first_msg}",
            details={"blocker_codes": [b.code for b in gate_report.blockers]},
        )
    return manuscript, gate_report, effective_wc_ack


def roll_forward_stage_refusal(
    tool: str,
    action: str,
    essay_id: str | None,
    exc: RollForwardStageError,
) -> types.CallToolResult:
    """Record incident and return a structured refusal for an invalid roll-forward stage."""
    diagnostics_incident.note(
        "invalid-roll-forward-stage",
        severity="info",
        disposition="refuse",
        tool=tool,
        step=action.replace("_", "-"),
        sequence=essay_id or "",
    )
    return make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code="invalid-roll-forward-stage",
        essay_id=essay_id,
        summary=exc.message,
        next_step=exc.next_step,
    )


def has_non_docx_upload_hint(args: Mapping[str, Any]) -> bool:
    """True when an explicit upload file/name argument carries a suffix other than ``.docx``."""
    source_raw = optional_str(args, "source_path") or optional_str(args, "file_path")
    name = optional_str(args, "name")
    if source_raw is not None and Path(source_raw).suffix.lower() != ".docx":
        return True
    if name is not None and Path(name).suffix.lower() != ".docx":
        return True
    return False


def resolve_roll_forward_source_docx(
    args: Mapping[str, Any],
    *,
    require_file: bool,
    active_module: str | None = None,
    parent_id: str | None = None,
) -> Path | None:
    """Resolve and validate an edited ``.docx`` path with strict confinement and symlink checks."""
    source_raw = optional_str(args, "source_path") or optional_str(args, "file_path")
    name = optional_str(args, "name")
    if not source_raw and not name:
        if require_file:
            raise ValueError("Please provide an edited Word (.docx) file to start a new version.")
        return None

    if name is not None and Path(name).suffix.lower() != ".docx":
        raise ValueError("Only an edited Word (.docx) file can be used to start a new version.")

    src: Path
    if source_raw is not None:
        if "\x00" in source_raw or "\n" in source_raw or "\r" in source_raw:
            raise ValueError("That file path is not valid.")
        raw_path = Path(source_raw).expanduser()
        if raw_path.is_absolute():
            if any(part == ".." for part in source_raw.replace("\\", "/").split("/")):
                raise ValueError("File paths cannot climb out of their folder.")
            refuse_absolute_symlink_chain(raw_path)
            src = raw_path
        else:
            if any(part == ".." for part in source_raw.replace("\\", "/").split("/")):
                raise ValueError("File paths cannot climb out of their folder.")
            loose_root = unassigned_dir()
            ws_root = workspace_root()
            if loose_root.is_symlink() or ws_root.is_symlink():
                raise OSError("Uploads folder cannot be a symlink.")
            raw_loose = loose_root / source_raw
            if raw_loose.exists() or raw_loose.is_symlink():
                refuse_symlink_chain(raw_loose, loose_root)
                src = confine(loose_root, source_raw)
            else:
                raw_ws = ws_root / source_raw
                if raw_ws.exists() or raw_ws.is_symlink():
                    refuse_symlink_chain(raw_ws, ws_root)
                src = confine(ws_root, source_raw)
    elif name is not None:
        if "\x00" in name or "\n" in name or "\r" in name:
            raise ValueError("That file name is not valid.")
        if any(part == ".." for part in name.replace("\\", "/").split("/")):
            raise ValueError("File paths cannot climb out of their folder.")
        loose_root = unassigned_dir()
        if loose_root.is_symlink():
            raise OSError("The loose uploads folder cannot be a symlink.")
        raw_loose = loose_root / name
        refuse_symlink_chain(raw_loose, loose_root)
        src = confine(loose_root, name)
    else:
        raise ValueError("Please provide an edited Word (.docx) file to start a new version.")

    if src.is_symlink():
        raise OSError("Uploaded files cannot be symlinks.")
    if src.suffix.lower() != ".docx":
        raise ValueError("Only an edited Word (.docx) file can be used to start a new version.")
    validate_upload_source_path(
        src,
        active_essay_id=parent_id,
        active_module=active_module,
    )
    if not src.is_file():
        raise FileNotFoundError(src)
    return src


def resolve_roll_forward_parent(
    args: Mapping[str, Any],
    *,
    require_module: bool,
) -> tuple[str, int, str, int, str]:
    """Validate and resolve canonical ``(module, parent_num, parent_id, child_num, child_id)``."""
    raw_module = optional_str(args, "module")
    raw_essay_id = optional_str(args, "essay_id")
    raw_parent = optional_str(args, "parent")
    raw_version = optional_str(args, "version")

    mod: str
    norm_essay_id: str | None = None
    if raw_module is not None:
        if parse_sequence_id(raw_module) is not None:
            raise ValueError(
                f"Give the module code without a version number (for example {raw_module.rpartition('-')[0]})."
            )
        mod_err = essay_id_error(raw_module)
        if mod_err:
            raise ValueError(mod_err)
        mod = raw_module
        if raw_essay_id is not None:
            norm_essay_id = normalize_version_target(mod, raw_essay_id)
            if norm_essay_id is None:
                raise ValueError(
                    f"{raw_essay_id} is not a valid version for {mod}. "
                    f"Give a version such as {mod}-1."
                )
    else:
        if require_module:
            raise ValueError("Please provide a module code.")
        if raw_essay_id is None:
            raise ValueError("Please provide an essay ID or module code.")
        parsed_eid = parse_sequence_id(raw_essay_id)
        if parsed_eid is None:
            raise ValueError(
                f"{raw_essay_id} is not a valid essay version ID (for example MOD101-1)."
            )
        mod = parsed_eid[0]
        norm_essay_id = f"{parsed_eid[0]}-{parsed_eid[1]}"

    norm_parent: str | None = None
    if raw_parent is not None:
        norm_parent = normalize_version_target(mod, raw_parent)
        if norm_parent is None:
            raise ValueError(
                f"{raw_parent} is not a valid version for {mod}. "
                f"Give a version such as 1 or {mod}-1."
            )

    norm_version: str | None = None
    if raw_version is not None:
        norm_version = normalize_version_target(mod, raw_version)
        if norm_version is None:
            raise ValueError(
                f"{raw_version} is not a valid version for {mod}. "
                f"Give a version such as 1 or {mod}-1."
            )

    specified = [tok for tok in (norm_essay_id, norm_parent, norm_version) if tok is not None]
    unique_targets = list(dict.fromkeys(specified))
    if len(unique_targets) > 1:
        raise ValueError(
            f"Conflicting essay targets ({' vs '.join(unique_targets)}). "
            "Specify only one parent version."
        )

    numbers = sequence_numbers(mod)
    parent_id: str
    parent_num: int
    if unique_targets:
        parent_id = unique_targets[0]
        parsed_target = parse_sequence_id(parent_id)
        if parsed_target is None:
            raise ValueError(f"{parent_id} is not a valid essay version ID.")
        parent_num = parsed_target[1]
    else:
        if not numbers:
            raise ValueError(f"{mod} has no version to start a new version from yet.")
        saved = read_last_saved(mod)
        parent_num = saved if saved in numbers else numbers[-1]
        parent_id = f"{mod}-{parent_num}"

    child_num = (max(numbers) + 1) if numbers else (parent_num + 1)
    child_id = f"{mod}-{child_num}"
    return mod, parent_num, parent_id, child_num, child_id


def format_roll_forward_summary(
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
    if rolled.get("from_docx"):
        relinked = int(rolled.get("relinked_citations") or 0)
        unrec = rolled.get("unrecognized_citations") or []
        unrec_note = (
            f" {len(unrec)} hand-typed citation(s) could not be matched automatically and will be "
            "flagged for you to check."
            if unrec
            else ""
        )
        return (
            f"{prefix}{child_id} from your edited Word file at Stage {stage} ({stage_label}), "
            f"re-linking {relinked} verified citation(s). {parent_id} stays archived and untouched."
            f"{unrec_note}"
        )
    return (
        f"{prefix}{child_id} from {parent_id} at Stage {stage} ({stage_label}). "
        f"{parent_id} stays untouched."
    )


def execute_roll_forward_payload(
    payload: Mapping[str, Any],
    *,
    override_stage: str | int | None = None,
) -> dict[str, Any]:
    """Execute a validated roll-forward or archived-module-reopen payload atomically."""
    kind = str(payload.get("kind") or "roll_forward")
    module = str(payload["module"])
    parent_id = str(payload["parent_id"])
    raw_stage: str | int | None = (
        override_stage
        if override_stage is not None
        and (not isinstance(override_stage, str) or override_stage.strip())
        else payload.get("target_stage", 4)
    )
    effective_stage = parse_roll_forward_stage(raw_stage)

    edited_path: Path | None = None
    raw_edited = payload.get("edited_docx_path")
    if isinstance(raw_edited, str) and raw_edited.strip():
        edited_path = Path(raw_edited)
        if edited_path.is_absolute():
            refuse_absolute_symlink_chain(edited_path)
        elif edited_path.is_symlink():
            raise OSError("Uploaded files cannot be symlinks.")
        if edited_path.suffix.lower() != ".docx":
            raise ValueError("Edited draft must be a Word (.docx) file.")
        raw_bytes = read_docx_bytes_bounded(edited_path)
        expected_sha = payload.get("edited_docx_sha256")
        if isinstance(expected_sha, str) and expected_sha.strip():
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()
            if actual_sha != expected_sha.strip():
                raise ValueError(
                    "Your edited Word file changed after this preview was created. "
                    "Upload the file again to start the new version."
                )

    reopened_module = False
    saved_archived_bytes: bytes | None = None
    marker_path = archived_path(module)
    if kind == "reopen_module_roll_forward" and is_archived(module):
        if marker_path.is_symlink():
            raise OSError("Archive marker cannot be a symlink.")
        saved_archived_bytes = marker_path.read_bytes()
        unarch = unarchive_module_direct(module)
        if unarch.get("ok") is not True:
            raise ValueError(
                legacy_summary(unarch, "", f"Could not reopen archived module {module}.")
            )
        reopened_module = True

    try:
        rolled = roll_forward_sequence(
            parent_id,
            target_stage=effective_stage,
            edited_docx_path=edited_path,
        )
    except BaseException:
        if reopened_module and saved_archived_bytes is not None:
            marker_path.parent.mkdir(parents=True, exist_ok=True)
            replace_bytes(marker_path, saved_archived_bytes)
        raise

    return {
        "roll_forward": rolled,
        "reopened_module": reopened_module,
        "essay_id": rolled["essay_id"],
        "phase": rolled["phase"],
    }


def handle_roll_forward_request(
    tool: str,
    action: str,
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None,
    require_docx: bool,
    require_module: bool,
) -> types.CallToolResult:
    """Shared handler for ``essay_project(action='clone')`` and ``essay_intake(action='upload_file', rollForward=True)``."""
    essay_id_hint = optional_str(args, "essay_id") or optional_str(args, "parent")
    archived_db_refused = version_archived_refusal(
        tool,
        action,
        essay_id_hint,
        args,
        check_essay_id=False,
    )
    if archived_db_refused is not None:
        return archived_db_refused

    mod, parent_num, parent_id, child_num, child_id = resolve_roll_forward_parent(
        args,
        require_module=require_module,
    )

    refused = legacy_readonly_refusal(
        tool,
        action,
        parent_id,
        args,
        extra_ids=(parent_id, mod),
    )
    if refused is not None:
        return refused

    raw_start_stage = args.get("start_stage")
    has_explicit_start_stage = raw_start_stage is not None and (
        not isinstance(raw_start_stage, str) or bool(raw_start_stage.strip())
    )
    try:
        parsed_stage = parse_roll_forward_stage(raw_start_stage) if has_explicit_start_stage else 4
    except RollForwardStageError as exc:
        return roll_forward_stage_refusal(tool, action, parent_id, exc)

    edited_docx_path = resolve_roll_forward_source_docx(
        args,
        require_file=require_docx,
        active_module=mod,
        parent_id=parent_id,
    )
    edited_docx_sha256: str | None = None
    if edited_docx_path is not None:
        edited_bytes = read_docx_bytes_bounded(edited_docx_path)
        edited_docx_sha256 = hashlib.sha256(edited_bytes).hexdigest()

    ws_root = workspace_root()
    mod_dir = essay_dir(mod)
    versions_dir = mod_dir / "versions"
    src_dir = sequence_dir(mod, parent_num)
    if (
        mod_dir.is_symlink()
        or versions_dir.is_symlink()
        or src_dir.is_symlink()
        or ws_root.is_symlink()
    ):
        raise OSError("Cannot roll forward through a symbolic link in the essay workspace.")

    ro_parent = SequenceStore.open_readonly(parent_id)
    if not ro_parent.exists():
        raise FileNotFoundError(ro_parent.db_path)
    parent_ms = ro_parent.load_latest_manuscript()
    parent_ir_sha = parent_ms.ir_sha256 if parent_ms is not None else ""
    parent_archived = ro_parent.is_version_archived()
    parent_phase = compute_phase(ro_parent).value

    stage_preview = coerce_bool(args.get("stage_preview"), default=False) or (
        optional_str(args, "step") == "preview"
    )
    wants_elicitation = supports_elicitation(client_capabilities)

    if is_archived(mod):
        reopen_confirmed = coerce_bool(args.get("reopen_archived_module"), default=False)
        payload_reopen: dict[str, Any] = {
            "kind": "reopen_module_roll_forward",
            "module": mod,
            "parent_id": parent_id,
            "parent_num": parent_num,
            "child_id": child_id,
            "child_num": child_num,
            "target_stage": parsed_stage,
            "explicit_start_stage": has_explicit_start_stage,
            "from_docx": edited_docx_path is not None,
            "parent_archived": parent_archived,
            "edited_docx_path": str(edited_docx_path) if edited_docx_path is not None else None,
            "edited_docx_sha256": edited_docx_sha256,
        }
        if not reopen_confirmed or stage_preview:
            preview_lines = [
                f"Module {mod} is currently archived.",
                f"Version {parent_num} ({parent_id}) will stay permanently archived and untouched.",
                f"Version {child_num} ({child_id}) will open at Stage {parsed_stage} — {ROLL_FORWARD_STAGE_NAMES[parsed_stage]}.",
            ]
            if edited_docx_path is not None:
                preview_lines.append(f"Edited Word file: {edited_docx_path.name}")
            pending = stage_roll_forward_action(
                parent_id=parent_id,
                action="reopen_module_roll_forward",
                summary=(
                    f"{mod} is archived. Confirm to reopen {mod} and start Version {child_num} "
                    f"({child_id}) while keeping Version {parent_num} ({parent_id}) permanently archived."
                ),
                diff_preview="\n".join(preview_lines),
                base_ir_sha256=parent_ir_sha,
                payload=payload_reopen,
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return make_result(
                tool=tool,
                action=action,
                ok=True,
                summary=(
                    f"{mod} is archived. Confirm to reopen {mod} and start Version {child_num} "
                    f"while keeping Version {parent_num} permanently archived, or cancel to leave both untouched."
                ),
                essay_id=parent_id,
                phase=parent_phase,
                data={
                    "staged": True,
                    "reopen_required": True,
                    "tx_id": pending.tx_id,
                    "parent_id": parent_id,
                    "next_essay_id": child_id,
                    "confirmation": prompt,
                },
            )

        executed = execute_roll_forward_payload(payload_reopen)
        rolled = executed["roll_forward"]
        return make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=format_roll_forward_summary(rolled, reopened_module=True),
            essay_id=rolled["essay_id"],
            phase=rolled["phase"],
            data={
                "staged": False,
                "reopened_module": True,
                "roll_forward": rolled,
                "result": rolled,
            },
        )

    wants_popup = stage_preview or (not has_explicit_start_stage and wants_elicitation)
    payload_rf: dict[str, Any] = {
        "kind": "roll_forward",
        "module": mod,
        "parent_id": parent_id,
        "parent_num": parent_num,
        "child_id": child_id,
        "child_num": child_num,
        "target_stage": parsed_stage,
        "from_docx": edited_docx_path is not None,
        "parent_archived": parent_archived,
        "edited_docx_path": str(edited_docx_path) if edited_docx_path is not None else None,
        "edited_docx_sha256": edited_docx_sha256,
    }
    if wants_popup:
        preview_lines = [
            f"Parent version: {parent_id} ({'archived and untouched' if parent_archived else 'unchanged'})",
            f"New version: {child_id}",
            f"Recommended stage: Stage {parsed_stage} — {ROLL_FORWARD_STAGE_NAMES[parsed_stage]}",
        ]
        if edited_docx_path is not None:
            preview_lines.append(f"Edited Word file: {edited_docx_path.name}")
        lead_summary = (
            f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
            f"Start Version {child_num} ({child_id}) at Stage {parsed_stage} "
            f"({ROLL_FORWARD_STAGE_NAMES[parsed_stage]})?"
            if parent_archived
            else f"Version {parent_num} stays untouched. Start Version {child_num} ({child_id}) "
            f"at Stage {parsed_stage} ({ROLL_FORWARD_STAGE_NAMES[parsed_stage]})?"
        )
        pending = stage_roll_forward_action(
            parent_id=parent_id,
            action="roll_forward",
            summary=lead_summary,
            diff_preview="\n".join(preview_lines),
            base_ir_sha256=parent_ir_sha,
            payload=payload_rf,
        )
        prompt = build_confirmation_prompt(pending, client_capabilities)
        return make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=lead_summary,
            essay_id=parent_id,
            phase=parent_phase,
            data={
                "staged": True,
                "tx_id": pending.tx_id,
                "parent_id": parent_id,
                "next_essay_id": child_id,
                "confirmation": prompt,
            },
        )

    executed = execute_roll_forward_payload(payload_rf)
    rolled = executed["roll_forward"]
    return make_result(
        tool=tool,
        action=action,
        ok=True,
        summary=format_roll_forward_summary(rolled, reopened_module=False),
        essay_id=rolled["essay_id"],
        phase=rolled["phase"],
        data={
            "staged": False,
            "roll_forward": rolled,
            "result": rolled,
        },
    )


_PREVIEW_WHITESPACE_CTRL_RE: Final[re.Pattern[str]] = re.compile(r"[\t\n\r]+")
_PREVIEW_UNSAFE_CHARS_RE: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    r"\ud800-\udfff\ufffe\uffff\U000e0000-\U000e007f]"
)
_MAX_PREVIEW_VISUAL_LINES: Final[int] = 4
_MAX_PREVIEW_BULLET_CHARS: Final[int] = 85


def sanitize_preview_line(text: str, *, max_chars: int = 80) -> str:
    """Sanitize untrusted text into a single bounded plain-English line safe for confirmation popups."""
    if not isinstance(text, str) or not text:
        return ""
    spaced = _PREVIEW_WHITESPACE_CTRL_RE.sub(" ", text)
    cleaned = _PREVIEW_UNSAFE_CHARS_RE.sub("", spaced)
    collapsed = " ".join(cleaned.split()).strip()
    if max_chars > 3 and len(collapsed) > max_chars:
        return collapsed[: max_chars - 3].rstrip() + "..."
    return collapsed[:max_chars]


def summarize_manuscript_visuals(
    manuscript: ManuscriptIR,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build structured visual metadata and bounded plain-English preview lines for approval popups."""
    items: list[dict[str, Any]] = []
    lines: list[str] = []
    for section in manuscript.sections:
        raw_sec = section.heading.strip() or section.section_id
        sec_label = sanitize_preview_line(raw_sec, max_chars=60) or section.section_id
        for visual in section.visuals:
            cited: list[str] = []
            seen_cited: set[str] = set()
            for anchor in (
                *visual.label_citations,
                *extract_citation_anchors(visual.label),
                *(
                    anchor
                    for text in (visual.caption, visual.source_note)
                    if text
                    for anchor in extract_citation_anchors(text)
                ),
                *(anchor for cell in visual.headers for anchor in extract_citation_anchors(cell)),
                *(
                    anchor
                    for row in visual.rows
                    for cell in row
                    for anchor in extract_citation_anchors(cell)
                ),
            ):
                if anchor.source_id not in seen_cited:
                    seen_cited.add(anchor.source_id)
                    cited.append(anchor.source_id)
            clean_label = sanitize_preview_line(visual.label, max_chars=80) or visual.visual_id
            visual_type = visual.chart_type if visual.chart_type else visual.kind
            categories = [
                clean_cat
                for row in visual.rows[:4]
                if row and (clean_cat := sanitize_preview_line(row[0], max_chars=32))
            ]
            items.append(
                {
                    "visual_id": visual.visual_id,
                    "label": clean_label,
                    "kind": visual.kind,
                    "visual_type": visual_type,
                    "section_id": section.section_id,
                    "section_heading": sec_label,
                    "cited_sources": cited,
                    "row_count": len(visual.rows),
                    "categories_preview": categories,
                }
            )
            if len(lines) < _MAX_PREVIEW_VISUAL_LINES:
                kind_desc = f"{visual.chart_type} chart" if visual.chart_type else visual.kind
                cites_part = (
                    f", cites {', '.join('@' + sid for sid in cited[:3])}"
                    if cited
                    else ", no citations"
                )
                cat_part = f": {', '.join(categories[:3])}" if categories else ""
                row_noun = "row" if len(visual.rows) == 1 else "rows"
                raw_bullet = (
                    f"- {clean_label} ({kind_desc}, in '{sec_label}'{cites_part}, "
                    f"{len(visual.rows)} {row_noun}{cat_part})"
                )
                lines.append(sanitize_preview_line(raw_bullet, max_chars=_MAX_PREVIEW_BULLET_CHARS))
    if items:
        if len(items) > _MAX_PREVIEW_VISUAL_LINES:
            lines.append(f"- ... and {len(items) - _MAX_PREVIEW_VISUAL_LINES} more")
        lines.insert(0, f"Visuals ({len(items)}):")
    return items, lines
