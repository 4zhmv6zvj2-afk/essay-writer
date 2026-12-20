"""Shared response, error, guard, and roll-forward helpers for vNext MCP tools."""

from __future__ import annotations

import errno
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import redaction as diagnostics_redaction
from essay_writer.domain.ir import MAX_CHARTS_PER_DOC, ManuscriptIR, RubricRow, VisualBlock
from essay_writer.domain.manuscript_codec import collect_visual_anchors, extract_citation_anchors
from essay_writer.engine.compiler import CompileError
from essay_writer.engine.fsm import WorkflowGateError
from essay_writer.engine.reviewer import RubricNumericScoreError
from essay_writer.engine.roll_forward import (
    RollForwardStageError,
    execute_roll_forward_payload,
    prepare_roll_forward_plan,
    resolve_roll_forward_parent,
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
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import (
    essay_dir,
    essay_id_error,
    is_archived,
    module_code,
    refuse_absolute_symlink_chain,
    sequence_dir,
    sequence_numbers,
    work_dir,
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
        "review-stale-draft": (
            "Inspect the latest saved draft again, then record the review outcome."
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
        err_text = exc.strerror if isinstance(exc.strerror, str) else str(exc)
        lower_err = err_text.lower()
        if not isinstance(exc, PermissionError) and (
            exc.errno == errno.ELOOP or "symlink" in lower_err or "symbolic link" in lower_err
        ):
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
            if str(k) not in {"previewFingerprint", "internal_preview_fp"}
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


def _coerce_visual_row_cell(cell: Any, *, row_idx: int, col_idx: int) -> Any:
    if isinstance(cell, bool):
        raise TypeError(f"rows[{row_idx}][{col_idx}] must be str or number, got bool")
    if isinstance(cell, int):
        return str(cell)
    if isinstance(cell, float):
        if not math.isfinite(cell):
            raise ValueError(f"rows[{row_idx}][{col_idx}] must be finite")
        return str(cell)
    return cell


def parse_visuals(raw: Any) -> tuple[VisualBlock, ...]:
    """Normalize raw MCP visual-block payloads into typed ``VisualBlock`` tuples."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    if len(raw) > MAX_CHARTS_PER_DOC:
        raise ValueError(
            f"Too many visuals ({len(raw)}); maximum allowed per section is {MAX_CHARTS_PER_DOC}."
        )
    parsed: list[VisualBlock] = []
    for idx, item in enumerate(raw, start=1):
        if not isinstance(item, Mapping):
            continue
        normalized: dict[str, Any] = dict(item)
        raw_vid = normalized.get("visual_id")
        if raw_vid is None or (isinstance(raw_vid, str) and not raw_vid.strip()):
            normalized["visual_id"] = f"vis-{idx}"
        if normalized.get("label_citations") is None and isinstance(normalized.get("label"), str):
            normalized["label_citations"] = [
                anchor.to_dict() for anchor in extract_citation_anchors(normalized["label"])
            ]
        raw_rows = normalized.get("rows")
        if isinstance(raw_rows, Sequence) and not isinstance(raw_rows, (str, bytes)):
            coerced_rows: list[Any] = []
            for r_idx, row in enumerate(raw_rows):
                if isinstance(row, Sequence) and not isinstance(row, (str, bytes)):
                    coerced_rows.append(
                        [
                            _coerce_visual_row_cell(cell, row_idx=r_idx, col_idx=c_idx)
                            for c_idx, cell in enumerate(row)
                        ]
                    )
                else:
                    coerced_rows.append(row)
            normalized["rows"] = coerced_rows
        parsed.append(VisualBlock.from_dict(normalized))
    return tuple(parsed)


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
    if rolled.get("fresh_start"):
        parent_state = "archived and untouched" if rolled.get("parent_archived") else "untouched"
        return (
            f"{prefix}{child_id} fresh from {parent_id} at Stage {stage} ({stage_label}), "
            "keeping your brief, voice profile, research files, and provenance while clearing "
            f"the old argument plan and draft. {parent_id} stays {parent_state}."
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
        return (
            f"{prefix}{child_id} from your edited Word file at Stage {stage} ({stage_label}), "
            f"re-linking {relinked} verified citation(s). {parent_id} stays archived and untouched."
            f"{unrec_note}"
        )
    return (
        f"{prefix}{child_id} from {parent_id} at Stage {stage} ({stage_label}). "
        f"{parent_id} stays untouched."
    )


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

    try:
        plan = prepare_roll_forward_plan(
            module=mod,
            parent_num=parent_num,
            parent_id=parent_id,
            child_num=child_num,
            child_id=child_id,
            args=args,
            require_docx=require_docx,
        )
    except RollForwardStageError as exc:
        return roll_forward_stage_refusal(tool, action, parent_id, exc)

    stage_preview = coerce_bool(args.get("stage_preview"), default=False) or (
        optional_str(args, "step") == "preview"
    )
    wants_elicitation = supports_elicitation(client_capabilities)

    if plan.module_archived:
        reopen_confirmed = coerce_bool(args.get("reopen_archived_module"), default=False)
        payload_reopen = plan.build_payload(kind="reopen_module_roll_forward")
        if not reopen_confirmed or stage_preview:
            if plan.fresh_start:
                preview_lines = [
                    f"Module {mod} is currently archived.",
                    f"Version {parent_num} ({parent_id}) will stay permanently archived and untouched.",
                    f"Version {child_num} ({child_id}) will start fresh at Stage {plan.target_stage} — {plan.stage_label}.",
                    "Keeps your brief, voice profile, research files, and provenance; clears the old plan and draft.",
                ]
                reopen_summary = (
                    f"{mod} is archived. Confirm to reopen {mod} and start Version {child_num} "
                    f"({child_id}) fresh at Stage {plan.target_stage} ({plan.stage_label}) — "
                    "keeping your brief, voice profile, research files, and provenance while "
                    "clearing the old plan and draft — and leaving "
                    f"Version {parent_num} ({parent_id}) permanently archived."
                )
                reopen_return_summary = (
                    f"{mod} is archived. Confirm to reopen {mod} and start Version {child_num} "
                    f"fresh at Stage {plan.target_stage} ({plan.stage_label}) while keeping "
                    f"Version {parent_num} permanently archived, or cancel to leave both untouched."
                )
            else:
                preview_lines = [
                    f"Module {mod} is currently archived.",
                    f"Version {parent_num} ({parent_id}) will stay permanently archived and untouched.",
                    f"Version {child_num} ({child_id}) will open at Stage {plan.target_stage} — {plan.stage_label}.",
                ]
                if plan.edited_docx_path is not None:
                    safe_name = sanitize_preview_line(plan.edited_docx_path.name, max_chars=80)
                    preview_lines.append(f"Edited Word file: {safe_name}")
                reopen_summary = (
                    f"{mod} is archived. Confirm to reopen {mod} and start Version {child_num} "
                    f"({child_id}) while keeping Version {parent_num} ({parent_id}) permanently archived."
                )
                reopen_return_summary = (
                    f"{mod} is archived. Confirm to reopen {mod} and start Version {child_num} "
                    f"while keeping Version {parent_num} permanently archived, or cancel to leave both untouched."
                )
            pending = stage_roll_forward_action(
                parent_id=parent_id,
                action="reopen_module_roll_forward",
                summary=reopen_summary,
                diff_preview="\n".join(preview_lines),
                base_ir_sha256=plan.parent_ir_sha256,
                payload=payload_reopen,
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return make_result(
                tool=tool,
                action=action,
                ok=True,
                summary=reopen_return_summary,
                essay_id=parent_id,
                phase=plan.parent_phase,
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

    wants_popup = stage_preview or (not plan.has_explicit_start_stage and wants_elicitation)
    payload_rf = plan.build_payload(kind="roll_forward")
    if wants_popup:
        if plan.fresh_start:
            preview_lines = [
                f"Parent version: {parent_id} ({'archived and untouched' if plan.parent_archived else 'unchanged'})",
                f"New version: {child_id}",
                f"Starting stage: Stage {plan.target_stage} — {plan.stage_label} (fresh start)",
                "Keeps: brief, voice profile, research files, and provenance.",
                "Clears: old argument plan, writing sheet, draft, and review verdicts.",
            ]
            lead_summary = (
                f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
                f"Start Version {child_num} ({child_id}) fresh at Stage {plan.target_stage} "
                f"({plan.stage_label}), keeping your brief, voice profile, research files, and "
                "provenance while clearing the old plan and draft?"
                if plan.parent_archived
                else f"Version {parent_num} stays untouched. Start Version {child_num} ({child_id}) "
                f"fresh at Stage {plan.target_stage} ({plan.stage_label}), keeping your brief, voice "
                "profile, research files, and provenance while clearing the old plan and draft?"
            )
        else:
            preview_lines = [
                f"Parent version: {parent_id} ({'archived and untouched' if plan.parent_archived else 'unchanged'})",
                f"New version: {child_id}",
                f"Recommended stage: Stage {plan.target_stage} — {plan.stage_label}",
            ]
            if plan.edited_docx_path is not None:
                safe_name = sanitize_preview_line(plan.edited_docx_path.name, max_chars=80)
                preview_lines.append(f"Edited Word file: {safe_name}")
            lead_summary = (
                f"Your finished essay (Version {parent_num}) is safely archived and won't be changed. "
                f"Start Version {child_num} ({child_id}) at Stage {plan.target_stage} "
                f"({plan.stage_label})?"
                if plan.parent_archived
                else f"Version {parent_num} stays untouched. Start Version {child_num} ({child_id}) "
                f"at Stage {plan.target_stage} ({plan.stage_label})?"
            )
        pending = stage_roll_forward_action(
            parent_id=parent_id,
            action="roll_forward",
            summary=lead_summary,
            diff_preview="\n".join(preview_lines),
            base_ir_sha256=plan.parent_ir_sha256,
            payload=payload_rf,
        )
        prompt = build_confirmation_prompt(pending, client_capabilities)
        return make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=lead_summary,
            essay_id=parent_id,
            phase=plan.parent_phase,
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
            cited = list(
                dict.fromkeys(anchor.source_id for anchor in collect_visual_anchors(visual))
            )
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
