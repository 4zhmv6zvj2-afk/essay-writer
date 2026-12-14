"""Clean 7-tool vNext MCP surface (6 Writer + 1 Physically Isolated Reviewer).

Designed for dual-era MCP ``2025-11-25`` + ``2026-07-28`` using stateless per-request
handlers, valid JSON Schema ``outputSchema`` on every tool, dual ``structuredContent``
+ plain-English student ``content`` replies, and zero deprecated host-sampling or
roots primitives.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import anyio
import mcp.server.stdio as mcp_stdio
from mcp import types
from mcp.server.lowlevel import Server

from essay_writer import __version__
from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import redaction
from essay_writer.diagnostics.pack_backup import (
    create_sequence_backup,
    list_sequence_backups,
    restore_sequence_backup,
    verify_sequence_backup,
)
from essay_writer.diagnostics.vnext_health import vnext_essay_health as essay_health
from essay_writer.domain.ir import (
    SCHEMA_VERSION,
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    GateFinding,
    ManuscriptIR,
    RevisionTicket,
    RubricRow,
    StudentSeedNote,
    StylometricProfile,
    VisualBlock,
    WordBand,
    content_sha256,
    lint_claim_graph,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import (
    classify_student_seed,
    compute_stylometric_profile,
    esl_plain_profile,
    recommended_writing_sheet_points,
    standard_profile,
)
from essay_writer.engine.compiler import CompileError, compile_deliverables
from essay_writer.engine.evidence_verify import (
    check_downloaded_pdfs,
    inspect_downloaded_source,
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import (
    HostSliceExecutor,
    WorkflowGateError,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    require_drafting_stops,
    resume_status,
    skip_micro_writing_sheet,
)
from essay_writer.engine.gates import GateReport, run_unified_gates
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.engine.roll_forward import (
    ROLL_FORWARD_STAGE_NAMES,
    RollForwardStageError,
    parse_roll_forward_stage,
    roll_forward_sequence,
)
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.install.setup import essay_setup
from essay_writer.install.update import apply_update, check_update
from essay_writer.mcp.confirm_mw import (
    ROLL_FORWARD_STAGED_ACTIONS,
    attempt_form_elicitation,
    build_confirmation_prompt,
    delete_roll_forward_action,
    load_roll_forward_action,
    resolve_pending_action,
    resolve_roll_forward_action,
    stage_pending_action,
    stage_roll_forward_action,
    supports_elicitation,
)
from essay_writer.prompt_loader import raw as load_prompt_raw
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.search import essay_dig
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
)
from essay_writer.word.docx_primitives import read_docx_bytes_bounded
from essay_writer.word.writing_sheet import (
    create_writing_sheet_docx,
    extract_student_seed_notes,
    read_writing_sheet_docx,
)
from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write, replace_bytes
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SETUP_DIRNAME,
    archived_path,
    confine,
    essay_dir,
    essay_id_error,
    is_archived,
    module_code,
    read_last_saved,
    sequence_dir,
    sequence_numbers,
    unassigned_dir,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.sequence_handoff import essay_handoff
from essay_writer.workspace.vnext_projects import (
    archive_module_direct,
    normalize_version_target,
    parse_sequence_id,
    unarchive_module_direct,
)
from essay_writer.workspace.vnext_projects import (
    vnext_project_delete as essay_project_delete,
)
from essay_writer.workspace.vnext_projects import (
    vnext_upload_unassigned as legacy_essay_intake,
)
from essay_writer.workspace.voice_profile import (
    essay_voice_profile,
    load_saved_stylometric_profile,
    load_stylometric_profile,
    save_voice_profile,
)

WRITER_TOOL_NAMES: Final[tuple[str, ...]] = (
    "essay_project",
    "essay_intake",
    "essay_research",
    "essay_draft",
    "essay_compile",
    "essay_system",
)

REVIEWER_TOOL_NAMES: Final[tuple[str, ...]] = ("essay_review",)

VNEXT_INSTRUCTIONS_PATH: Final[str] = "vnext/instructions.md"

_REVIEWER_INSTRUCTIONS: Final[str] = (
    "# Essay Reviewer — Independent Read-Only Seat\n\n"
    "You are the physically isolated independent reviewer for Essay Writer. "
    "You have read-only access to the essay record and one tool: `essay_review`.\n\n"
    "1. Call `essay_review(action='inspect', essay_id=...)` to read the saved draft, "
    "assignment contract, opened evidence, voice profile, and automated gate report.\n"
    "2. Evaluate argument strength, evidence alignment, rubric coverage, and natural voice.\n"
    "3. Call `essay_review(action='record_verdict', essay_id=..., passed=..., ...)` to "
    "seal your verdict to the exact inspected draft. Required gate blockers automatically "
    "prevent a PASS verdict.\n"
    "4. Write concise, plain-English feedback for the student without internal jargon, "
    "hashes, or stack traces.\n"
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
_SENSITIVE_KEY_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "api_key",
        "apikey",
        "authorization",
        "bearer",
        "cookie",
        "email",
        "mailto",
        "password",
        "secret",
        "token",
    }
)


def vnext_instructions() -> str:
    """Return the thin (<6 KB) vNext startup instructions."""
    return load_prompt_raw(VNEXT_INSTRUCTIONS_PATH)


def vnext_reviewer_instructions() -> str:
    """Return concise instructions for the physically isolated reviewer seat."""
    return _REVIEWER_INSTRUCTIONS


_DEFAULT_ERROR_SUMMARY: Final[str] = "That step could not be completed right now."
_DEFAULT_ERROR_NEXT_STEP: Final[str] = (
    "Review the message above and try that step again, or ask to pack a support zip."
)
_PRE_UPDATE_FORMAT_NOTICE: Final[str] = (
    "Heads-up before updating: please finish any in-progress older-format essays (or save your "
    "Word drafts) first, because new essays use the new single-database format and older essay "
    "folders remain safely untouched as read-only."
)
_LEGACY_FINGERPRINT_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"[^.!?\n]*previewFingerprint[^.!?\n]*[.!?]?",
    re.IGNORECASE,
)


def sanitize_student_text(text: str, *, fallback: str = "Done.") -> str:
    """Guarantee calm, plain-English student prose free of tracebacks, hashes, and jargon."""
    if not isinstance(text, str) or not text.strip():
        return fallback
    cleaned = _TRACEBACK_RE.sub("", text).strip()
    cleaned = _LEGACY_FINGERPRINT_SENTENCE_RE.sub("", cleaned).strip()
    cleaned = _SQLITE_ERR_RE.sub("storage issue", cleaned)
    cleaned = _SHA256_HEX_RE.sub("the current draft version", cleaned)
    for pattern, replacement in _JARGON_SUBS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = " ".join(cleaned.splitlines()).strip() if "\n\n\n" in cleaned else cleaned.strip()
    return cleaned or fallback


def _default_next_step_for_code(error_code: str | None) -> str:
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
    }
    if error_code and error_code in mapping:
        return mapping[error_code]
    return _DEFAULT_ERROR_NEXT_STEP


def _default_compile_error_message(code: str) -> str:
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


def _format_student_error(exc: BaseException) -> tuple[str, str, str]:
    """Map internal exceptions to calm plain-English messages, stable codes, and next steps."""
    if isinstance(exc, RollForwardStageError):
        msg = sanitize_student_text(exc.message, fallback=_DEFAULT_ERROR_SUMMARY)
        step = sanitize_student_text(exc.next_step, fallback=_default_next_step_for_code(exc.code))
        return exc.code, msg, step
    if isinstance(exc, WorkflowGateError):
        msg = sanitize_student_text(exc.message, fallback=_DEFAULT_ERROR_SUMMARY)
        step = sanitize_student_text(exc.next_step, fallback=_default_next_step_for_code(exc.code))
        return exc.code, msg, step
    if isinstance(exc, CompileError):
        code = (
            exc.code.strip() if isinstance(exc.code, str) and exc.code.strip() else "compile-error"
        )
        fallback_msg = _default_compile_error_message(code)
        msg = sanitize_student_text(exc.message, fallback=fallback_msg)
        if msg == "Done.":
            msg = fallback_msg
        return code, msg, _default_next_step_for_code(code)
    if isinstance(exc, RepoSaveRefused):
        return (
            "repo-write-refused",
            "Files cannot be saved inside the application folder. Please use your normal essay folder.",
            _default_next_step_for_code("repo-write-refused"),
        )
    if isinstance(exc, FileNotFoundError):
        return (
            "not-found",
            "That essay or file could not be found yet. Check the essay name or create it first.",
            _default_next_step_for_code("not-found"),
        )
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    if exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower():
        return (
            "storage-error",
            "Your essay record could not be updated right now. Please try again, or ask me to pack a support zip.",
            _default_next_step_for_code("storage-error"),
        )
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        fallback_msg = "Some required details were missing or formatted unexpectedly. Please check and try again."
        msg = sanitize_student_text(str(exc), fallback=fallback_msg)
        if not msg or msg == "Done.":
            msg = fallback_msg
        return "invalid-input", msg, _default_next_step_for_code("invalid-input")
    if isinstance(exc, OSError):
        lower_err = str(exc).lower()
        if "symlink" in lower_err or "symbolic link" in lower_err:
            return (
                "symlink-refused",
                "For safety, linked folders or shortcuts cannot be used here. Choose a regular folder instead.",
                _default_next_step_for_code("symlink-refused"),
            )
        return (
            "io-error",
            "A file could not be read or saved right now. Please check folder permissions and try again.",
            _default_next_step_for_code("io-error"),
        )
    return (
        "unexpected-error",
        "Something unexpected happened on that step. Please try again, or ask me to pack a support zip.",
        _DEFAULT_ERROR_NEXT_STEP,
    )


def _base_output_schema(extra_properties: Mapping[str, Any] | None = None) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "ok": {"type": "boolean"},
        "tool": {"type": "string"},
        "action": {"type": "string"},
        "summary": {"type": "string"},
        "next_step": {"type": ["string", "null"]},
        "error_code": {"type": ["string", "null"]},
        "essay_id": {"type": ["string", "null"]},
        "phase": {"type": ["string", "null"]},
        "data": {"type": "object", "additionalProperties": True},
    }
    if extra_properties:
        properties.update(extra_properties)
    return {
        "type": "object",
        "properties": properties,
        "required": ["ok", "tool", "action", "summary"],
        "additionalProperties": True,
    }


def _strip_legacy_fingerprint_keys(value: Any) -> Any:
    """Recursively remove legacy ``previewFingerprint`` keys from serialized tool payloads."""
    if isinstance(value, Mapping):
        return {
            str(k): _strip_legacy_fingerprint_keys(v)
            for k, v in value.items()
            if str(k) != "previewFingerprint"
        }
    if isinstance(value, list):
        return [_strip_legacy_fingerprint_keys(item) for item in value]
    if isinstance(value, tuple):
        return [_strip_legacy_fingerprint_keys(item) for item in value]
    return value


def _make_result(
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
    if ok:
        student_text = sanitize_student_text(summary)
        clean_next: str | None = None
        if isinstance(next_step, str) and next_step.strip():
            candidate_next = sanitize_student_text(next_step, fallback="")
            if candidate_next and candidate_next != "Done.":
                clean_next = candidate_next
        display_text = student_text
    else:
        student_text = sanitize_student_text(summary, fallback=_DEFAULT_ERROR_SUMMARY)
        if student_text == "Done.":
            student_text = _DEFAULT_ERROR_SUMMARY
        fallback_next = _default_next_step_for_code(error_code)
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
    sanitized_structured = _strip_legacy_fingerprint_keys(structured)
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


def _require_str(args: Mapping[str, Any], key: str, label: str | None = None) -> str:
    raw = args.get(key)
    if not isinstance(raw, str) or not raw.strip():
        field = label or key.replace("_", " ")
        raise ValueError(f"Please provide {field}.")
    return raw.strip()


def _optional_str(args: Mapping[str, Any], key: str) -> str | None:
    raw = args.get(key)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _optional_db_path(args: Mapping[str, Any]) -> Path | None:
    raw = _optional_str(args, "db_path")
    return Path(raw) if raw is not None else None


def _store_for(essay_id: str, args: Mapping[str, Any], *, read_only: bool = False) -> SequenceStore:
    db_path = _optional_db_path(args)
    if read_only:
        return SequenceStore.open_readonly(essay_id, db_path=db_path)
    return SequenceStore(essay_id, db_path=db_path)


def _legacy_readonly_refusal(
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
    db_path = _optional_db_path(args)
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
    return _make_result(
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


def _version_archived_refusal(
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

    db_path = _optional_db_path(args)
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
        return None
    diagnostics_incident.note(
        "version-archived-readonly",
        severity="info",
        disposition="refuse",
        tool=tool,
        step=action.replace("_", "-"),
        sequence=matched_seq_id,
    )
    return _make_result(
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


def _discover_projects(
    *,
    view: str = "continue",
    module: str | None = None,
) -> list[dict[str, Any]]:
    """Discover both current single-database essays and read-only pre-update legacy folders."""
    essay_root = workspace_root() / SETUP_DIRNAME
    if essay_root.is_symlink() or not essay_root.is_dir():
        return []

    want_archived = view == "unarchive"
    projects: list[dict[str, Any]] = []
    for mod_dir in sorted(essay_root.iterdir(), key=lambda p: p.name):
        if mod_dir.is_symlink() or not mod_dir.is_dir() or not ESSAY_ID.fullmatch(mod_dir.name):
            continue
        if module and mod_dir.name != module:
            continue
        archived = is_archived(mod_dir.name, folder=mod_dir)
        if view != "all" and archived != want_archived:
            continue

        versions_dir = mod_dir / "versions"
        if versions_dir.is_dir() and not versions_dir.is_symlink():
            numbered = [
                child
                for child in versions_dir.iterdir()
                if not child.is_symlink()
                and child.is_dir()
                and child.name.isdigit()
                and int(child.name) >= 1
            ]
            numbered.sort(key=lambda p: int(p.name))
            for child in numbered:
                seq_id = f"{mod_dir.name}-{int(child.name)}"
                db_file = child / SEQUENCE_DB_NAME
                if db_file.is_file() and not db_file.is_symlink():
                    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)
                    version_archived = ro_store.is_version_archived()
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
                        and (version_archived or ro_store.is_compiled_for(ms.ir_sha256))
                        else {}
                    )
                    entry: dict[str, Any] = {
                        "essay_id": seq_id,
                        "module": mod_dir.name,
                        "format": "current",
                        "version_archived": version_archived,
                        "status_label": "Completed (archived)" if version_archived else "Current",
                        "read_only": version_archived,
                        "phase": phase,
                        "title": title,
                    }
                    if compiled_deliverables:
                        entry["compiled_deliverables"] = compiled_deliverables
                    projects.append(entry)
                elif is_legacy_readonly_folder(child):
                    projects.append(
                        {
                            "essay_id": seq_id,
                            "module": mod_dir.name,
                            "format": "previous_version_readonly",
                            "status_label": "Previous version (read-only)",
                            "read_only": True,
                            "phase": None,
                            "title": "",
                        }
                    )

        if is_legacy_readonly_folder(mod_dir):
            projects.append(
                {
                    "essay_id": mod_dir.name,
                    "module": mod_dir.name,
                    "format": "previous_version_readonly",
                    "status_label": "Previous version (read-only)",
                    "read_only": True,
                    "phase": None,
                    "title": "",
                }
            )

    return projects


def _refuse_symlink_chain(path: Path, stop_at: Path) -> None:
    """Reject symlinks on ``path`` or any intermediate parent down to ``stop_at``."""
    cur = path
    while True:
        if cur.is_symlink():
            raise OSError(f"{cur.name} cannot be a symlink.")
        if cur == stop_at or cur.parent == cur:
            break
        cur = cur.parent


def _upload_file_to_vnext_folder(
    seq_id: str,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    """Copy a student's brief or PDF directly into the ordinary vNext essay folder."""
    db_path = _optional_db_path(args)
    dest_root = db_path.parent if db_path is not None else work_dir(seq_id)
    if dest_root.is_symlink():
        raise OSError("The essay folder cannot be a symlink.")
    refuse_repo_write(dest_root)

    source_raw = _optional_str(args, "source_path") or _optional_str(args, "file_path")
    name = _optional_str(args, "name")
    if not source_raw and not name:
        raise ValueError("Please provide the file name or source path to add.")

    src: Path
    if source_raw:
        if "\x00" in source_raw or "\n" in source_raw or "\r" in source_raw:
            raise ValueError("That file path is not valid.")
        raw_path = Path(source_raw).expanduser()
        if raw_path.is_absolute():
            if any(part == ".." for part in source_raw.replace("\\", "/").split("/")):
                raise ValueError("File paths cannot climb out of their folder.")
            src = raw_path
        else:
            loose_cand = confine(unassigned_dir(), source_raw)
            src = (
                loose_cand
                if loose_cand.exists() or loose_cand.is_symlink()
                else confine(workspace_root(), source_raw)
            )
    elif name is not None:
        loose_root = unassigned_dir()
        if loose_root.is_symlink():
            raise OSError("The loose uploads folder cannot be a symlink.")
        src = confine(loose_root, name)
        _refuse_symlink_chain(src, loose_root)
    else:
        raise ValueError("Please provide the file name or source path to add.")

    if src.is_symlink():
        raise OSError("Uploaded files cannot be symlinks.")
    if not src.is_file():
        raise FileNotFoundError(src)

    target_rel = name if name else src.name
    dest_root.mkdir(parents=True, exist_ok=True)
    target = confine(dest_root, target_rel)
    _refuse_symlink_chain(target, dest_root)
    if target.name == SEQUENCE_DB_NAME:
        raise ValueError("Cannot overwrite the internal essay database file directly.")
    refuse_repo_write(target)

    raw_bytes = src.read_bytes()
    replace_bytes(target, raw_bytes)

    store = _store_for(seq_id, args)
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


def _list_ordinary_folder_files(folder: Path) -> list[str]:
    """List visible student files inside a vNext essay folder (excluding sequence.db and hidden files)."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    found: list[str] = []
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if item.is_symlink() or not item.is_file():
            continue
        if item.name.startswith(".") or item.name == SEQUENCE_DB_NAME:
            continue
        found.append(item.name)
    return found


def _coerce_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _legacy_summary(result: Mapping[str, Any], fallback_ok: str, fallback_err: str) -> str:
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


def _legacy_next_step(result: Mapping[str, Any], fallback_err_next: str) -> str | None:
    if result.get("ok") is True:
        return None
    raw_next = result.get("next")
    if isinstance(raw_next, str) and raw_next.strip():
        cleaned = sanitize_student_text(raw_next, fallback="")
        if cleaned and cleaned != "Done.":
            return cleaned
    return fallback_err_next


def _run_legacy_action(
    call_fn: Callable[[str, str | None], Mapping[str, Any]],
    *,
    requested_step: str | None = None,
    preview_fingerprint: str | None = None,
    auto_save: bool = True,
) -> dict[str, Any]:
    """Execute a wrapped legacy 2-step helper cleanly without bouncing students into confirm cards."""
    if requested_step == "preview":
        return dict(call_fn("preview", None))
    if requested_step == "save":
        if preview_fingerprint:
            return dict(call_fn("save", preview_fingerprint))
        first = dict(call_fn("preview", None))
        if first.get("ok") is not True or first.get("wrote") is True or first.get("stored") is True:
            return first
        if first.get("sequence_pick") or first.get("roll_forward_ask"):
            return first
        fp = _optional_str(first, "previewFingerprint")
        return dict(call_fn("save", fp))

    first = dict(call_fn("preview", None))
    if not auto_save:
        return first
    if first.get("ok") is not True or first.get("wrote") is True or first.get("stored") is True:
        return first
    if first.get("sequence_pick") or first.get("roll_forward_ask"):
        return first
    fp = _optional_str(first, "previewFingerprint")
    return dict(call_fn("save", fp))


def _scrub_json_value(value: Any) -> Any:
    """Recursively redact secrets, emails, tokens, and local home/volume paths."""
    if isinstance(value, str):
        return redaction.scrub(value)
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            lowered = key_str.casefold()
            if any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS):
                cleaned[key_str] = redaction.REDACTED
            else:
                cleaned[key_str] = _scrub_json_value(v)
        return cleaned
    if isinstance(value, list):
        return [_scrub_json_value(item) for item in value]
    if isinstance(value, tuple):
        return [_scrub_json_value(item) for item in value]
    return value


def _discover_sequence_dbs() -> list[tuple[str, Path]]:
    """Find non-symlink sequence.db files under Essay-writer/ for automatic support bundles."""
    essay_root = workspace_root() / SETUP_DIRNAME
    if essay_root.is_symlink() or not essay_root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for db_file in sorted(essay_root.rglob(SEQUENCE_DB_NAME)):
        if db_file.is_symlink() or not db_file.is_file():
            continue
        cur = db_file.parent
        symlinked = False
        while cur != essay_root and cur.parent != cur:
            if cur.is_symlink():
                symlinked = True
                break
            cur = cur.parent
        if symlinked:
            continue
        rel = db_file.relative_to(essay_root).parts
        if len(rel) >= 4 and rel[1] == "versions" and rel[2].isdigit():
            seq_id = f"{rel[0]}-{rel[2]}"
        elif len(rel) >= 2:
            seq_id = rel[0]
        else:
            seq_id = "sequence"
        found.append((seq_id, db_file))
    return found


def _build_scrubbed_sequence_snapshot(
    essay_id: str | None,
    db_path: Path | None = None,
) -> bytes:
    """Build a redaction-scrubbed sequence-snapshot.json payload for support bundles."""
    if essay_id:
        store = SequenceStore.open_readonly(essay_id, db_path=db_path)
        raw_snap = store.export_debug_snapshot()
        scrubbed = _scrub_json_value(raw_snap)
    else:
        discovered = _discover_sequence_dbs()
        if len(discovered) == 1:
            seq_id, path = discovered[0]
            raw_snap = SequenceStore.open_readonly(seq_id, db_path=path).export_debug_snapshot()
            scrubbed = _scrub_json_value(raw_snap)
        else:
            snapshots = [
                _scrub_json_value(
                    SequenceStore.open_readonly(seq_id, db_path=path).export_debug_snapshot()
                )
                for seq_id, path in discovered
            ]
            scrubbed = {
                "schema_version": SCHEMA_VERSION,
                "exists": bool(snapshots),
                "sequences": snapshots,
            }
    encoded = (json.dumps(scrubbed, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    return redaction.redact_bytes(encoded)


_MAC_SYSTEM_ROOT_SYMLINK_NAMES: Final[frozenset[str]] = frozenset({"var", "tmp", "etc"})


def _roll_forward_stage_refusal(
    tool: str,
    action: str,
    essay_id: str | None,
    exc: RollForwardStageError,
) -> types.CallToolResult:
    diagnostics_incident.note(
        "invalid-roll-forward-stage",
        severity="info",
        disposition="refuse",
        tool=tool,
        step=action.replace("_", "-"),
        sequence=essay_id or "",
    )
    return _make_result(
        tool=tool,
        action=action,
        ok=False,
        error_code="invalid-roll-forward-stage",
        essay_id=essay_id,
        summary=exc.message,
        next_step=exc.next_step,
    )


def _refuse_absolute_symlink_chain(path: Path) -> None:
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


def _has_non_docx_upload_hint(args: Mapping[str, Any]) -> bool:
    """True when an explicit upload file/name argument carries a suffix other than ``.docx``."""
    source_raw = _optional_str(args, "source_path") or _optional_str(args, "file_path")
    name = _optional_str(args, "name")
    if source_raw is not None and Path(source_raw).suffix.lower() != ".docx":
        return True
    if name is not None and Path(name).suffix.lower() != ".docx":
        return True
    return False


def _resolve_roll_forward_source_docx(
    args: Mapping[str, Any],
    *,
    require_file: bool,
) -> Path | None:
    """Resolve and validate an edited ``.docx`` path with strict confinement and symlink checks."""
    source_raw = _optional_str(args, "source_path") or _optional_str(args, "file_path")
    name = _optional_str(args, "name")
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
            _refuse_absolute_symlink_chain(raw_path)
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
                _refuse_symlink_chain(raw_loose, loose_root)
                src = confine(loose_root, source_raw)
            else:
                raw_ws = ws_root / source_raw
                if raw_ws.exists() or raw_ws.is_symlink():
                    _refuse_symlink_chain(raw_ws, ws_root)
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
        _refuse_symlink_chain(raw_loose, loose_root)
        src = confine(loose_root, name)
    else:
        raise ValueError("Please provide an edited Word (.docx) file to start a new version.")

    if src.is_symlink():
        raise OSError("Uploaded files cannot be symlinks.")
    if src.suffix.lower() != ".docx":
        raise ValueError("Only an edited Word (.docx) file can be used to start a new version.")
    if not src.is_file():
        raise FileNotFoundError(src)
    return src


def _resolve_roll_forward_parent(
    args: Mapping[str, Any],
    *,
    require_module: bool,
) -> tuple[str, int, str, int, str]:
    """Validate and resolve canonical ``(module, parent_num, parent_id, child_num, child_id)``."""
    raw_module = _optional_str(args, "module")
    raw_essay_id = _optional_str(args, "essay_id")
    raw_parent = _optional_str(args, "parent")
    raw_version = _optional_str(args, "version")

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


def _format_roll_forward_summary(
    rolled: Mapping[str, Any],
    *,
    reopened_module: bool = False,
) -> str:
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


def _execute_roll_forward_payload(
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
            _refuse_absolute_symlink_chain(edited_path)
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
                _legacy_summary(unarch, "", f"Could not reopen archived module {module}.")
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


def _handle_roll_forward_request(
    tool: str,
    action: str,
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None,
    require_docx: bool,
    require_module: bool,
) -> types.CallToolResult:
    """Shared handler for ``essay_project(action='clone')`` and ``essay_intake(action='upload_file', rollForward=True)``."""
    essay_id_hint = _optional_str(args, "essay_id") or _optional_str(args, "parent")
    archived_db_refused = _version_archived_refusal(
        tool,
        action,
        essay_id_hint,
        args,
        check_essay_id=False,
    )
    if archived_db_refused is not None:
        return archived_db_refused

    mod, parent_num, parent_id, child_num, child_id = _resolve_roll_forward_parent(
        args,
        require_module=require_module,
    )

    refused = _legacy_readonly_refusal(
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
        return _roll_forward_stage_refusal(tool, action, parent_id, exc)

    edited_docx_path = _resolve_roll_forward_source_docx(args, require_file=require_docx)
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

    stage_preview = _coerce_bool(args.get("stage_preview"), default=False) or (
        _optional_str(args, "step") == "preview"
    )
    wants_elicitation = supports_elicitation(client_capabilities)

    if is_archived(mod):
        reopen_confirmed = _coerce_bool(args.get("reopen_archived_module"), default=False)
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
        if not reopen_confirmed or stage_preview or wants_elicitation:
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
            return _make_result(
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

        executed = _execute_roll_forward_payload(payload_reopen)
        rolled = executed["roll_forward"]
        return _make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=_format_roll_forward_summary(rolled, reopened_module=True),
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
        return _make_result(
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

    executed = _execute_roll_forward_payload(payload_rf)
    rolled = executed["roll_forward"]
    return _make_result(
        tool=tool,
        action=action,
        ok=True,
        summary=_format_roll_forward_summary(rolled, reopened_module=False),
        essay_id=rolled["essay_id"],
        phase=rolled["phase"],
        data={
            "staged": False,
            "roll_forward": rolled,
            "result": rolled,
        },
    )


# ---------------------------------------------------------------------------
# Tool 1: essay_project
# ---------------------------------------------------------------------------


def _handle_project(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    essay_id = _optional_str(args, "essay_id")

    if action == "list":
        view = _optional_str(args, "view") or "continue"
        if view not in {"continue", "archive", "delete", "unarchive", "all"}:
            return _make_result(
                tool="essay_project",
                action=action,
                ok=False,
                error_code="invalid-mode",
                summary="Choose list view 'continue', 'archive', 'delete', 'unarchive', or 'all'.",
                essay_id=essay_id,
            )
        module = _optional_str(args, "module")
        projects = _discover_projects(view=view, module=module)
        current_count = sum(1 for item in projects if item.get("format") == "current")
        archived_version_count = sum(
            1
            for item in projects
            if item.get("format") == "current" and item.get("version_archived") is True
        )
        legacy_count = sum(
            1 for item in projects if item.get("format") == "previous_version_readonly"
        )
        if not projects:
            summary = "No essay projects found yet. Tell me your module code to start a new essay."
        elif legacy_count > 0 and current_count > 0:
            summary = (
                f"Found {len(projects)} essay project(s): {current_count} current and "
                f"{legacy_count} from a previous version (kept read-only)."
            )
        elif legacy_count > 0:
            summary = (
                f"Found {legacy_count} essay project(s) from a previous version (kept read-only)."
            )
        elif archived_version_count > 0:
            summary = (
                f"Found {current_count} essay project(s) "
                f"({archived_version_count} completed and archived)."
            )
        else:
            summary = f"Found {current_count} essay project(s)."
        return _make_result(
            tool="essay_project",
            action=action,
            ok=True,
            summary=summary,
            essay_id=essay_id,
            data={"projects": projects, "view": view},
            extra={"projects": projects},
        )

    if action == "create":
        module_arg = _require_str(args, "module", "a module code (for example URB7010)")
        mod_err = essay_id_error(module_arg)
        if mod_err:
            raise ValueError(mod_err)
        if is_archived(module_arg):
            raise ValueError(f"{module_arg} is archived. Unarchive it before creating a new essay.")
        number = args.get("number")
        if isinstance(number, int) and not isinstance(number, bool) and number >= 1:
            seq_num = number
        else:
            existing_nums = sequence_numbers(module_arg)
            seq_num = (max(existing_nums) + 1) if existing_nums else 1
        seq_id = f"{module_arg}-{seq_num}"
        folder = sequence_dir(module_arg, seq_num)
        refused = _legacy_readonly_refusal("essay_project", action, seq_id, args)
        if refused is not None:
            return refused
        archived_refused = _version_archived_refusal("essay_project", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
        mod_dir = essay_dir(module_arg)
        if mod_dir.is_symlink() or folder.parent.is_symlink() or folder.is_symlink():
            raise OSError("Essay project folders cannot be symlinks.")
        refuse_repo_write(folder)
        folder.mkdir(parents=True, exist_ok=True)
        store = _store_for(seq_id, args)
        store.initialize()
        phase = compute_phase(store).value
        return _make_result(
            tool="essay_project",
            action=action,
            ok=True,
            summary=f"Created essay {seq_id}. Next, share your assignment brief so we can set the plan.",
            essay_id=seq_id,
            phase=phase,
            data={
                "essay_id": seq_id,
                "folder": str(folder),
                "format": "current",
                "read_only": False,
            },
        )

    if action == "resume":
        seq_id = _require_str(args, "essay_id", "an essay ID")
        refused = _legacy_readonly_refusal("essay_project", action, seq_id, args)
        if refused is not None:
            return refused
        store = _store_for(seq_id, args, read_only=True)
        snapshot = resume_status(store)
        return _make_result(
            tool="essay_project",
            action=action,
            ok=True,
            summary=snapshot.next_action_summary,
            essay_id=snapshot.sequence_id,
            phase=snapshot.current_phase.value,
            data={"resume": snapshot.to_dict()},
            extra={
                "drafted_section_ids": list(snapshot.drafted_section_ids),
                "remaining_section_ids": list(snapshot.remaining_section_ids),
                "pending_actions": [p.to_dict() for p in snapshot.pending_actions],
                "review_passed_for_current_ir": snapshot.review_passed_for_current_ir,
                "plan_approved": snapshot.plan_approved,
                "writing_sheet_status": snapshot.writing_sheet_status,
                "draft_approved_for_compile": snapshot.draft_approved_for_compile,
                "draft_status": snapshot.draft_status,
                "compiled_deliverables": dict(snapshot.compiled_deliverables),
                "version_archived": snapshot.version_archived,
            },
        )

    if action == "clone":
        return _handle_roll_forward_request(
            "essay_project",
            action,
            args,
            client_capabilities=client_capabilities,
            require_docx=False,
            require_module=True,
        )

    if action == "archive":
        archive_module = _require_str(args, "module", "a module code")
        refused = _legacy_readonly_refusal(
            "essay_project",
            action,
            essay_id or archive_module,
            args,
            extra_ids=(archive_module,),
            check_module_versions=archive_module,
        )
        if refused is not None:
            return refused
        res = archive_module_direct(archive_module)
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            error_code=None if ok else str(res.get("refused") or "archive-failed"),
            summary=_legacy_summary(
                res, f"Archived {archive_module}.", f"Could not archive {archive_module}."
            ),
            next_step=_legacy_next_step(res, "Check the module code and try archiving again."),
            data={"result": res},
        )

    if action == "unarchive":
        unarchive_module = _require_str(args, "module", "a module code")
        refused = _legacy_readonly_refusal(
            "essay_project",
            action,
            essay_id or unarchive_module,
            args,
            extra_ids=(unarchive_module,),
            check_module_versions=unarchive_module,
        )
        if refused is not None:
            return refused
        res = unarchive_module_direct(unarchive_module)
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            error_code=None if ok else str(res.get("refused") or "unarchive-failed"),
            summary=_legacy_summary(
                res,
                f"Restored {unarchive_module} from archive.",
                f"Could not restore {unarchive_module}.",
            ),
            next_step=_legacy_next_step(
                res, "Check the archived module code and try restoring again."
            ),
            data={"result": res},
        )

    if action == "delete":
        delete_module = _require_str(args, "module", "a module code")
        where = _optional_str(args, "where")
        local_paths = args.get("localPaths")
        local_paths_arg = local_paths if isinstance(local_paths, (list, str)) else None
        version = _optional_str(args, "version")
        norm_version: str | None = None
        if version is not None:
            norm_version = normalize_version_target(delete_module, version)
            if norm_version is None:
                raise ValueError(
                    f"{version} is not a valid version for {delete_module}. "
                    f"Give a version such as 1 or {delete_module}-1."
                )
        norm_essay_id: str | None = None
        if essay_id is not None:
            norm_essay_id = normalize_version_target(delete_module, essay_id)
            if norm_essay_id is None:
                raise ValueError(
                    f"{essay_id} is not a valid version for {delete_module}. "
                    f"Give a version such as {delete_module}-1."
                )
        if norm_essay_id is not None and norm_version is not None and norm_essay_id != norm_version:
            raise ValueError(
                f"Conflicting essay targets ({norm_essay_id} vs {norm_version}). "
                "Specify only one version to delete."
            )
        target_seq_id = norm_version or norm_essay_id
        effective_version = target_seq_id
        refused = _legacy_readonly_refusal(
            "essay_project",
            action,
            target_seq_id,
            args,
            extra_ids=(norm_version, delete_module),
            check_module_versions=None if target_seq_id else delete_module,
        )
        if refused is not None:
            return refused
        archived_refused = _version_archived_refusal(
            "essay_project",
            action,
            target_seq_id,
            args,
            check_module_versions=None if target_seq_id else delete_module,
        )
        if archived_refused is not None:
            return archived_refused
        requested_step = _optional_str(args, "step")
        confirmed = _coerce_bool(args.get("confirm"), default=False) or requested_step == "save"

        if confirmed:
            res = _run_legacy_action(
                lambda step, fp: essay_project_delete(
                    module=delete_module,
                    step=step,
                    where=where,
                    localPaths=local_paths_arg,
                    version=effective_version,
                    previewFingerprint=fp,
                ),
                requested_step="save",
                preview_fingerprint=_optional_str(args, "previewFingerprint"),
            )
            ok = res.get("ok") is True
            return _make_result(
                tool="essay_project",
                action=action,
                ok=ok,
                summary=_legacy_summary(
                    res,
                    f"Deleted {target_seq_id or delete_module}.",
                    "Could not delete that item.",
                ),
                next_step=_legacy_next_step(
                    res, "Check the essay or module details and try again."
                ),
                essay_id=target_seq_id,
                data={"result": res},
            )

        preview = essay_project_delete(
            module=delete_module,
            step="preview",
            where=where,
            localPaths=local_paths_arg,
            version=effective_version,
        )
        if preview.get("ok") is not True:
            return _make_result(
                tool="essay_project",
                action=action,
                ok=False,
                error_code="delete-preview-failed",
                summary=_legacy_summary(preview, "", "Could not prepare that delete request."),
                next_step=_legacy_next_step(
                    preview, "Check the module name and what you want removed, then try again."
                ),
                essay_id=target_seq_id,
                data={"result": preview},
            )

        diff_summary = _legacy_summary(
            preview, f"Delete {target_seq_id or delete_module}", "Could not delete that item."
        )
        if target_seq_id:
            store = _store_for(target_seq_id, args)
            pending = stage_pending_action(
                store,
                action="delete_project",
                summary=f"Delete {target_seq_id}",
                diff_preview=diff_summary,
                payload={
                    "kind": "delete_project",
                    "module": delete_module,
                    "where": where,
                    "localPaths": local_paths_arg,
                    "version": effective_version,
                },
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return _make_result(
                tool="essay_project",
                action=action,
                ok=True,
                summary=(
                    f"Ready to delete {target_seq_id}. Confirm to permanently remove it, or discard to keep it."
                ),
                essay_id=target_seq_id,
                data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
            )

        return _make_result(
            tool="essay_project",
            action=action,
            ok=True,
            summary=(
                f"Ready to delete {delete_module}. Confirm explicitly before permanently removing it."
            ),
            data={"needs_confirmation": True, "preview_summary": diff_summary},
        )

    if action in {"export", "import"}:
        refused = _legacy_readonly_refusal("essay_project", action, essay_id, args)
        if refused is not None:
            return refused
        archive_path = _optional_str(args, "archive_path")
        res = _run_legacy_action(
            lambda step, _fp: essay_handoff(
                action=action,
                step=step,
                essay_id=essay_id,
                archive_path=archive_path,
            ),
            requested_step=_optional_str(args, "step"),
        )
        ok = res.get("ok") is True
        fallback = (
            "Exported your essay handoff bundle."
            if action == "export"
            else "Imported your essay handoff bundle."
        )
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=_legacy_summary(res, fallback, f"Could not {action} that essay."),
            next_step=_legacy_next_step(
                res, f"Check the essay ID or archive path and try {action} again."
            ),
            essay_id=essay_id,
            data={"result": res},
        )

    return _make_result(
        tool="essay_project",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            "Choose a project action: list, create, resume, clone, archive, unarchive, "
            "delete, export, or import."
        ),
    )


# ---------------------------------------------------------------------------
# Tool 2: essay_intake
# ---------------------------------------------------------------------------


def _parse_rubric_row(item: Mapping[str, Any]) -> RubricRow:
    normalized = dict(item)
    if "weight_percent" not in normalized and "weight" in normalized:
        normalized["weight_percent"] = normalized["weight"]
    if "top_band_description" not in normalized:
        if "description" in normalized:
            normalized["top_band_description"] = normalized["description"]
        elif "details" in normalized:
            normalized["top_band_description"] = normalized["details"]
    return RubricRow.from_dict(normalized)


def _extract_field_values_dict(
    raw_values: Any, *, field_name: str = "field_values"
) -> dict[str, str]:
    out: dict[str, str] = {}
    if raw_values is None:
        return out
    if isinstance(raw_values, Mapping):
        for raw_k, raw_v in raw_values.items():
            if not isinstance(raw_k, str) or not raw_k.strip():
                raise ValueError(f"{field_name} keys must be non-empty strings.")
            if not isinstance(raw_v, str):
                raise ValueError(f"{field_name}[{raw_k!r}] must be a string.")
            out[raw_k.strip()] = raw_v.strip()
        return out
    if isinstance(raw_values, Sequence) and not isinstance(raw_values, (str, bytes)):
        for idx, pair in enumerate(raw_values):
            if isinstance(pair, (str, bytes)) or not isinstance(pair, Sequence) or len(pair) != 2:
                raise ValueError(f"{field_name}[{idx}] must be a [key, value] string pair.")
            if not isinstance(pair[0], str) or not pair[0].strip():
                raise ValueError(f"{field_name}[{idx}][0] must be a non-empty string.")
            if not isinstance(pair[1], str):
                raise ValueError(f"{field_name}[{idx}][1] must be a string.")
            out[pair[0].strip()] = pair[1].strip()
        return out
    raise ValueError(f"{field_name} must be an object mapping cover field names to strings.")


def _normalize_cover_spec_dict(raw_cover_spec: Mapping[str, Any]) -> dict[str, Any]:
    spec = dict(raw_cover_spec)
    raw_req = spec.get("required_fields")
    if isinstance(raw_req, Mapping):
        req_keys: list[str] = []
        extracted_values: dict[str, str] = {}
        for raw_k, raw_v in raw_req.items():
            if not isinstance(raw_k, str) or not raw_k.strip():
                raise ValueError("cover_spec.required_fields keys must be non-empty strings.")
            key_clean = raw_k.strip()
            req_keys.append(key_clean)
            if raw_v is None:
                continue
            if not isinstance(raw_v, str):
                raise ValueError(
                    f"cover_spec.required_fields[{key_clean!r}] must be a string value (or null)."
                )
            val_clean = raw_v.strip()
            if val_clean:
                extracted_values[key_clean] = val_clean
        explicit_values = _extract_field_values_dict(
            spec.get("field_values"), field_name="cover_spec.field_values"
        )
        merged_values = dict(extracted_values)
        merged_values.update(explicit_values)
        spec["required_fields"] = req_keys
        spec["field_values"] = merged_values
    elif "required_fields" not in spec:
        spec["required_fields"] = []
    return spec


def _build_contract_from_args(args: Mapping[str, Any]) -> AssignmentContract:
    raw_contract = args.get("contract")
    if isinstance(raw_contract, Mapping):
        normalized_contract = dict(raw_contract)
        raw_nested_rubric = normalized_contract.get("rubric_criteria")
        if isinstance(raw_nested_rubric, Sequence) and not isinstance(
            raw_nested_rubric, (str, bytes)
        ):
            normalized_contract["rubric_criteria"] = [
                _parse_rubric_row(item).to_dict() if isinstance(item, Mapping) else item
                for item in raw_nested_rubric
            ]
        raw_nested_cover = normalized_contract.get("cover_spec")
        if isinstance(raw_nested_cover, Mapping):
            normalized_contract["cover_spec"] = _normalize_cover_spec_dict(raw_nested_cover)
        return AssignmentContract.from_dict(normalized_contract)

    question = _require_str(args, "question", "the assignment question or prompt")
    genre = _optional_str(args, "genre") or "essay"
    min_words = int(args.get("min_words", 500))
    max_words = int(args.get("max_words", 2500))
    target_words = int(args.get("target_words", (min_words + max_words) // 2))
    exclude_cites = _coerce_bool(args.get("exclude_in_text_citations"), default=False)

    raw_headings = args.get("required_headings") or ()
    required_headings = tuple(
        str(h).strip() for h in raw_headings if isinstance(h, str) and h.strip()
    )

    raw_cover_spec = args.get("cover_spec")
    if isinstance(raw_cover_spec, Mapping):
        normalized_cover = _normalize_cover_spec_dict(raw_cover_spec)
        if "registration_required" not in normalized_cover and "registration_required" in args:
            normalized_cover["registration_required"] = _coerce_bool(
                args.get("registration_required"), default=False
            )
        if "layout_justified" not in normalized_cover:
            normalized_cover["layout_justified"] = _coerce_bool(
                args.get("layout_justified"), default=False
            )
        if "anonymous_marking" not in normalized_cover and "anonymous_marking" in args:
            normalized_cover["anonymous_marking"] = _coerce_bool(
                args.get("anonymous_marking"), default=False
            )
        raw_top_values = args.get("cover_field_values") or args.get("field_values")
        if raw_top_values is not None:
            merged_fv = _extract_field_values_dict(
                normalized_cover.get("field_values"), field_name="cover_spec.field_values"
            )
            merged_fv.update(
                _extract_field_values_dict(raw_top_values, field_name="cover_field_values")
            )
            normalized_cover["field_values"] = merged_fv
        cover_spec = CoverSpec.from_dict(normalized_cover)
    else:
        raw_cover = args.get("cover_fields")
        extracted_cover_values: dict[str, str] = {}
        if isinstance(raw_cover, Mapping):
            coerced = _normalize_cover_spec_dict({"required_fields": raw_cover})
            cover_fields = tuple(coerced["required_fields"])
            extracted_cover_values = dict(coerced.get("field_values") or {})
        else:
            raw_cover_seq = raw_cover or ()
            cover_fields = tuple(
                str(f).strip() for f in raw_cover_seq if isinstance(f, str) and f.strip()
            )

        raw_cover_values = args.get("cover_field_values") or args.get("field_values")
        if raw_cover_values is not None:
            extracted_cover_values.update(
                _extract_field_values_dict(raw_cover_values, field_name="cover_field_values")
            )
        cover_field_values = tuple(sorted(extracted_cover_values.items()))
        cover_spec = CoverSpec(
            required_fields=cover_fields,
            registration_required=_coerce_bool(args.get("registration_required"), default=False),
            layout_justified=_coerce_bool(args.get("layout_justified"), default=False),
            anonymous_marking=_coerce_bool(args.get("anonymous_marking"), default=False),
            field_values=cover_field_values,
        )

    raw_rubric = args.get("rubric_criteria") or ()
    rubric_rows: list[RubricRow] = []
    if isinstance(raw_rubric, Sequence) and not isinstance(raw_rubric, (str, bytes)):
        for item in raw_rubric:
            if isinstance(item, Mapping):
                rubric_rows.append(_parse_rubric_row(item))

    brief_sha = _optional_str(args, "brief_sha256") or content_sha256(
        {"question": question, "genre": genre}
    )
    raw_gather_floor = args.get("gather_floor")
    gather_floor = (
        int(raw_gather_floor)
        if isinstance(raw_gather_floor, int)
        and not isinstance(raw_gather_floor, bool)
        and raw_gather_floor >= 1
        else 8
    )

    return AssignmentContract(
        brief_sha256=brief_sha,
        rubric_sha256=_optional_str(args, "rubric_sha256"),
        genre=genre,  # type: ignore[arg-type]
        question=question,
        word_band=WordBand(
            min_words=min_words,
            max_words=max_words,
            target_words=target_words,
            exclude_in_text_citations=exclude_cites,
        ),
        cover_spec=cover_spec,
        required_headings=required_headings,
        rubric_criteria=tuple(rubric_rows),
        gather_floor=gather_floor,
    )


def _handle_intake(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    essay_id = _optional_str(args, "essay_id")
    refused = _legacy_readonly_refusal("essay_intake", action, essay_id, args)
    if refused is not None:
        return refused
    is_roll_forward_upload = action == "upload_file" and _coerce_bool(
        args.get("rollForward"), default=False
    )
    if action in {"save_contract", "voice_profile_save", "voice_profile_clear"} or (
        action == "upload_file" and not is_roll_forward_upload
    ):
        archived_refused = _version_archived_refusal("essay_intake", action, essay_id, args)
        if archived_refused is not None:
            return archived_refused

    if action == "read_brief":
        seq_id = _require_str(args, "essay_id", "an essay ID")
        files_res = essay_originals(essay_id=seq_id, action="list")
        store = _store_for(seq_id, args, read_only=True)
        folder_files = _list_ordinary_folder_files(store.db_path.parent)
        saved_contract = store.load_contract() if store.exists() else None
        phase = compute_phase(store).value if store.exists() else "INGEST_CONTRACT"
        if saved_contract is not None:
            summary = (
                f"Found your saved assignment summary for {seq_id} "
                f"({saved_contract.word_band.target_words} target words)."
            )
        else:
            raw_files = files_res.get("files") if isinstance(files_res, Mapping) else None
            legacy_count = len(raw_files) if isinstance(raw_files, Sequence) else 0
            file_count = legacy_count + len(folder_files)
            summary = (
                f"Checked uploaded materials for {seq_id} ({file_count} file(s) found). "
                "Save your assignment details when ready."
            )
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=phase,
            data={
                "files": files_res,
                "folder_files": folder_files,
                "contract": saved_contract.to_dict() if saved_contract is not None else None,
            },
        )

    if action == "save_contract":
        seq_id = _require_str(args, "essay_id", "an essay ID")
        contract = _build_contract_from_args(args)
        store = _store_for(seq_id, args)
        digest = store.save_contract(
            contract,
            actor="student",
            summary=f"Confirmed {contract.genre} assignment contract",
        )
        phase = compute_phase(store).value
        points = recommended_writing_sheet_points(contract.word_band.target_words)
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=True,
            summary=(
                f"Saved your {contract.genre} assignment details for {seq_id} "
                f"({contract.word_band.min_words}-{contract.word_band.max_words} words). "
                f"When we reach drafting, a quick {points}-point writing sheet will anchor your voice."
            ),
            essay_id=seq_id,
            phase=phase,
            data={
                "contract": contract.to_dict(),
                "contract_sha256": digest,
                "recommended_sheet_points": points,
            },
        )

    if action == "voice_profile_read":
        legacy_res = essay_voice_profile(action="read")
        seq_profile = None
        if essay_id:
            ro_store = _store_for(essay_id, args, read_only=True)
            if ro_store.exists():
                seq_profile = ro_store.load_profile()
        global_profile = load_stylometric_profile()
        active_profile = seq_profile or global_profile
        mode_label = active_profile.mode.replace("_", " ")
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=True,
            summary=f"Your active writing voice profile is set to {mode_label}.",
            essay_id=essay_id,
            data={
                "voice_profile": legacy_res,
                "stylometric_profile": active_profile.to_dict(),
            },
        )

    if action == "voice_profile_save":
        raw_profile = args.get("profile")
        sample_text = _optional_str(args, "sample_text")
        preset = _optional_str(args, "preset")
        mode = _optional_str(args, "mode")

        profile: StylometricProfile
        if isinstance(raw_profile, Mapping):
            profile = StylometricProfile.from_dict(raw_profile)
        elif sample_text:
            profile = compute_stylometric_profile([sample_text], mode="student_samples")
        elif preset == "esl_plain" or mode == "esl_plain":
            profile = esl_plain_profile()
        else:
            profile = standard_profile()

        legacy_saved: dict[str, Any] | None = None
        if _coerce_bool(args.get("save_global"), default=True):
            if sample_text:
                legacy_saved = save_voice_profile(mode="sample", excerpts=[sample_text])
            else:
                legacy_saved = save_voice_profile(
                    mode="preset",
                    preset="esl_plain" if profile.mode == "esl_plain" else "standard",
                )

        if essay_id:
            store = _store_for(essay_id, args)
            store.save_profile(profile, actor="student")

        return _make_result(
            tool="essay_intake",
            action=action,
            ok=True,
            summary="Saved your writing voice baseline so the draft stays natural and consistent.",
            essay_id=essay_id,
            data={
                "stylometric_profile": profile.to_dict(),
                "global_voice_profile": legacy_saved,
            },
        )

    if action == "voice_profile_clear":
        res = _run_legacy_action(
            lambda step, fp: essay_voice_profile(
                action="clear",
                step=step,
                previewFingerprint=fp,
            ),
            requested_step=_optional_str(args, "step"),
            preview_fingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res,
                "Cleared your saved writing voice profile.",
                "Could not clear the writing voice profile.",
            ),
            next_step=_legacy_next_step(res, "Check your voice profile and try clearing again."),
            essay_id=essay_id,
            data={"result": res},
        )

    if action == "upload_file":
        if is_roll_forward_upload:
            archived_db_refused = _version_archived_refusal(
                "essay_intake",
                action,
                essay_id,
                args,
                check_essay_id=False,
            )
            if archived_db_refused is not None:
                return archived_db_refused
            if _has_non_docx_upload_hint(args):
                archived_target_refused = _version_archived_refusal(
                    "essay_intake",
                    action,
                    essay_id,
                    args,
                )
                if archived_target_refused is not None:
                    return archived_target_refused
                raise ValueError(
                    "Only an edited Word (.docx) file can be used with rollForward=True. "
                    "Upload a .docx file to start a new version."
                )
            return _handle_roll_forward_request(
                "essay_intake",
                action,
                args,
                client_capabilities=client_capabilities,
                require_docx=True,
                require_module=False,
            )
        if essay_id:
            uploaded = _upload_file_to_vnext_folder(essay_id, args)
            ro_store = _store_for(essay_id, args, read_only=True)
            phase = compute_phase(ro_store).value if ro_store.exists() else "INGEST_CONTRACT"
            return _make_result(
                tool="essay_intake",
                action=action,
                ok=True,
                summary=f"Added {uploaded['filename']} to {essay_id}.",
                essay_id=essay_id,
                phase=phase,
                data={"uploaded": uploaded},
            )
        name = _require_str(args, "name", "the file name to add")
        module = _optional_str(args, "module")
        create_flag = _coerce_bool(args.get("create"), default=False)
        roll_forward = _coerce_bool(args.get("rollForward"), default=False)
        reading = _optional_str(args, "reading")
        res = _run_legacy_action(
            lambda step, _fp: legacy_essay_intake(
                name=name,
                step=step,
                module=module,
                create=create_flag,
                rollForward=roll_forward,
                reading=reading,
            ),
            requested_step=_optional_str(args, "step"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=ok,
            summary=_legacy_summary(res, f"Added file {name}.", f"Could not add {name}."),
            next_step=_legacy_next_step(
                res, f"Check that {name} is attached or in your uploads folder, then try again."
            ),
            essay_id=_optional_str(res, "essay_id") or essay_id,
            data={"result": res},
        )

    return _make_result(
        tool="essay_intake",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            "Choose an intake action: read_brief, save_contract, voice_profile_read, "
            "voice_profile_save, voice_profile_clear, or upload_file."
        ),
    )


# ---------------------------------------------------------------------------
# Tool 3: essay_research
# ---------------------------------------------------------------------------


def _normalize_evidence_record_dict(item: Mapping[str, Any]) -> dict[str, Any]:
    rec = dict(item)
    if "year" in rec:
        raw_year = rec["year"]
        if isinstance(raw_year, bool):
            raise ValueError(
                "Evidence record 'year' cannot be a boolean; provide a 4-digit year such as '2023'."
            )
        if isinstance(raw_year, int):
            if not (1000 <= raw_year <= 2100):
                raise ValueError(
                    f"Evidence record 'year' must be a valid 4-digit publication year (1000-2100), got {raw_year}."
                )
            rec["year"] = str(raw_year)
    if "key_findings" not in rec and "findings" in rec:
        rec["key_findings"] = rec["findings"]
    return rec


def _build_evidence_from_args(args: Mapping[str, Any]) -> EvidenceCatalog:
    raw_ev = args.get("evidence")
    if isinstance(raw_ev, Mapping):
        normalized_ev = dict(raw_ev)
        raw_nested_records = normalized_ev.get("records")
        if isinstance(raw_nested_records, Sequence) and not isinstance(
            raw_nested_records, (str, bytes)
        ):
            normalized_ev["records"] = [
                _normalize_evidence_record_dict(item) if isinstance(item, Mapping) else item
                for item in raw_nested_records
            ]
        return EvidenceCatalog.from_dict(normalized_ev)
    raw_records = args.get("records")
    if not isinstance(raw_records, Sequence) or isinstance(raw_records, (str, bytes)):
        raise ValueError("Please provide a list of verified source records.")
    records = tuple(
        EvidenceRecord.from_dict(_normalize_evidence_record_dict(item))
        for item in raw_records
        if isinstance(item, Mapping)
    )
    if not records:
        raise ValueError("At least one verified source record is required.")
    return EvidenceCatalog(records=records)


def _build_claim_graph_from_args(args: Mapping[str, Any]) -> ClaimGraph:
    raw_graph = args.get("claim_graph")
    if isinstance(raw_graph, Mapping):
        return ClaimGraph.from_dict(raw_graph)
    thesis = _require_str(args, "thesis_or_purpose", "the essay thesis or main purpose")
    raw_nodes = args.get("nodes")
    if not isinstance(raw_nodes, Sequence) or isinstance(raw_nodes, (str, bytes)):
        raise ValueError("Please provide section claim nodes for the argument plan.")
    nodes: list[ClaimNode] = []
    for item in raw_nodes:
        if not isinstance(item, Mapping):
            continue
        if "evidence_refs" in item and isinstance(item["evidence_refs"], Sequence):
            refs = tuple(
                EvidenceSpanRef.from_dict(r) if isinstance(r, Mapping) else EvidenceSpanRef(str(r))
                for r in item["evidence_refs"]
            )
            nodes.append(
                ClaimNode(
                    claim_id=str(item["claim_id"]),
                    section_id=str(item["section_id"]),
                    claim_text=str(item["claim_text"]),
                    rhetorical_move=item["rhetorical_move"],  # type: ignore[arg-type]
                    evidence_refs=refs,
                    student_note=(
                        str(item["student_note"])
                        if isinstance(item.get("student_note"), str)
                        else None
                    ),
                )
            )
        else:
            nodes.append(ClaimNode.from_dict(item))
    if not nodes:
        raise ValueError("The argument plan needs at least one section claim.")
    return ClaimGraph(thesis_or_purpose=thesis, nodes=tuple(nodes))


def _default_contract_question(seq_id: str, args: Mapping[str, Any]) -> str | None:
    ro_store = _store_for(seq_id, args, read_only=True)
    contract = ro_store.load_contract() if ro_store.exists() else None
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return None


def _handle_research(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")
    refused = _legacy_readonly_refusal("essay_research", action, seq_id, args)
    if refused is not None:
        return refused
    if action in {
        "search",
        "download_remaining",
        "summarize",
        "critical_review",
        "save_evidence",
        "save_claim_graph",
        "approve_plan",
    }:
        archived_refused = _version_archived_refusal("essay_research", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused

    if action == "search":
        query = _require_str(args, "query", "a search query")
        smaller = args.get("smallerQuestions")
        smaller_arg = smaller if isinstance(smaller, list) else None
        effective_question = (
            _optional_str(args, "question") or _default_contract_question(seq_id, args) or query
        )
        res = _run_legacy_action(
            lambda step, fp: essay_dig(
                essay_id=seq_id,
                query=query,
                step=step,
                previewFingerprint=fp,
                smallerQuestions=smaller_arg,
                question=effective_question,
                vnext_sequence=True,
            ),
            requested_step=_optional_str(args, "step"),
            preview_fingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, f"Ran source search for {seq_id}.", "Could not run the source search."
            ),
            next_step=_legacy_next_step(
                res, "Check your search query and internet connection, then try searching again."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "download_remaining":
        raw_candidates = args.get("candidate_papers")
        extra_candidates = (
            [item for item in raw_candidates if isinstance(item, Mapping)]
            if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
            else None
        )
        res = _run_legacy_action(
            lambda step, _fp: essay_download_leftovers(
                essay_id=seq_id,
                step=step,
                vnext_sequence=True,
                extra_candidates=extra_candidates,
            ),
            requested_step=_optional_str(args, "step"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res,
                "Checked remaining papers to download.",
                "Could not download remaining papers.",
            ),
            next_step=_legacy_next_step(
                res, "Run check_pdfs to see which papers still need library PDFs."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "summarize":
        topic = _optional_str(args, "topic") or _default_contract_question(seq_id, args)
        sources_arg = args.get("sources") if isinstance(args.get("sources"), list) else None
        claims_arg = args.get("claims") if isinstance(args.get("claims"), list) else None
        res = _run_legacy_action(
            lambda step, fp: essay_research_summary(
                essay_id=seq_id,
                topic=topic,
                step=step,
                sources=sources_arg,
                claims=claims_arg,
                previewFingerprint=fp,
            ),
            requested_step=_optional_str(args, "step"),
            preview_fingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Saved your source summary.", "Could not summarize sources."
            ),
            next_step=_legacy_next_step(
                res, "Make sure verified sources are saved first, then try summarizing again."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "critical_review":
        topic = _optional_str(args, "topic") or _default_contract_question(seq_id, args)
        sources_arg = args.get("sources") if isinstance(args.get("sources"), list) else None
        claims_arg = args.get("claims") if isinstance(args.get("claims"), list) else None
        reviews_arg = args.get("reviews") if isinstance(args.get("reviews"), list) else None
        res = _run_legacy_action(
            lambda step, fp: essay_research_full(
                essay_id=seq_id,
                topic=topic,
                step=step,
                sources=sources_arg,
                claims=claims_arg,
                reviews=reviews_arg,
                previewFingerprint=fp,
            ),
            requested_step=_optional_str(args, "step"),
            preview_fingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Saved your critical review notes.", "Could not build critical reviews."
            ),
            next_step=_legacy_next_step(
                res, "Check your opened sources and try building the critical review again."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "check_pdfs":
        ro_store = _store_for(seq_id, args, read_only=True)
        contract = ro_store.load_contract() if ro_store.exists() else None
        raw_candidates = args.get("candidate_papers") or ()
        candidates = (
            [item for item in raw_candidates if isinstance(item, Mapping)]
            if isinstance(raw_candidates, Sequence) and not isinstance(raw_candidates, (str, bytes))
            else []
        )
        pdf_status = check_downloaded_pdfs(
            seq_id,
            contract=contract,
            candidate_papers=candidates,
            base_dir=ro_store.db_path.parent,
        )
        phase = compute_phase(ro_store).value if ro_store.exists() else None
        return _make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=str(pdf_status["summary"]),
            essay_id=seq_id,
            phase=phase,
            data=pdf_status,
        )

    if action == "open_source":
        locator = _require_str(args, "locator", "a downloaded file path inside the essay folder")
        raw_offset = args.get("offset", 0)
        if isinstance(raw_offset, bool) or not isinstance(raw_offset, int) or raw_offset < 0:
            raise ValueError("offset must be a non-negative integer.")
        raw_max_chars = args.get("max_chars", 12000)
        if (
            isinstance(raw_max_chars, bool)
            or not isinstance(raw_max_chars, int)
            or raw_max_chars <= 0
        ):
            raise ValueError("max_chars must be a positive integer.")
        opened = inspect_downloaded_source(
            seq_id,
            locator,
            base_dir=None,
            offset=raw_offset,
            max_chars=raw_max_chars,
        )
        ro_store = SequenceStore.open_readonly(seq_id)
        phase = compute_phase(ro_store).value if ro_store.exists() else None
        pages = opened["printed_pages"]
        page_info = (
            f" ({len(pages)} printed page(s): {', '.join(pages[:6])}"
            + ("..." if len(pages) > 6 else "")
            + ")"
            if pages
            else ""
        )
        trunc_note = (
            " (showing a slice; pass a higher offset to read further)"
            if opened["truncated"]
            else ""
        )
        summary = (
            f"Opened {opened['locator']}{page_info} — {opened['total_chars']} character(s) "
            f"of readable text{trunc_note}."
        )
        return _make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=phase,
            data=opened,
        )

    if action == "save_evidence":
        catalog = _build_evidence_from_args(args)
        store = _store_for(seq_id, args)
        verified = verify_and_open_evidence(
            seq_id,
            catalog,
            base_dir=store.db_path.parent,
        )
        digest = store.save_evidence(verified.catalog, actor="assistant")
        phase = compute_phase(store).value
        return _make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=f"Saved {len(verified.catalog.records)} verified source(s) for {seq_id}.",
            essay_id=seq_id,
            phase=phase,
            data={
                "source_count": len(verified.catalog.records),
                "catalog_sha256": digest,
                "evidence": verified.catalog.to_dict(),
            },
        )

    if action == "save_claim_graph":
        graph = _build_claim_graph_from_args(args)
        warnings = lint_claim_graph(graph)
        store = _store_for(seq_id, args)
        store.save_claim_graph(graph, actor="assistant")
        phase = compute_phase(store).value
        if warnings:
            summary = (
                f"Saved your argument plan ({len(graph.nodes)} claims), with {len(warnings)} "
                "structure tip(s) to make sections less repetitive. "
                "Review the brief and argument plan with the student and approve the plan before drafting."
            )
        else:
            summary = (
                f"Saved your argument plan ({len(graph.nodes)} claims) for {seq_id}. "
                "Review the brief and argument plan with the student and approve the plan before drafting."
            )
        return _make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=phase,
            data={
                "claim_graph": graph.to_dict(),
                "lint_warnings": [w.to_dict() for w in warnings],
                "plan_approved": False,
            },
        )

    if action == "approve_plan":
        store = _store_for(seq_id, args)
        contract = store.load_contract()
        loaded_graph = store.load_claim_graph()
        if contract is None and loaded_graph is None:
            raise WorkflowGateError(
                "plan-approval-required",
                "Save both your assignment summary and section argument plan before approving the plan.",
                next_step="Save the assignment brief summary and section argument plan first, then approve.",
            )
        if contract is None:
            raise WorkflowGateError(
                "plan-approval-required",
                "Save your assignment summary before approving the plan.",
                next_step="Save the assignment brief summary first, then approve.",
            )
        if loaded_graph is None:
            raise WorkflowGateError(
                "plan-approval-required",
                "Save your section argument plan before approving the plan.",
                next_step="Save the section argument plan first, then approve.",
            )

        stage_preview = (
            _coerce_bool(args.get("stage_preview"), default=False)
            or _optional_str(args, "step") == "preview"
            or supports_elicitation(client_capabilities)
        )
        if stage_preview:
            current_plan_sha = store.current_plan_sha256()
            preview_lines = [
                f"Question: {contract.question}",
                f"Word band: {contract.word_band.min_words}-{contract.word_band.max_words} words (target {contract.word_band.target_words})",
                f"Thesis / purpose: {loaded_graph.thesis_or_purpose}",
                f"Planned claims: {len(loaded_graph.nodes)}",
            ]
            pending = stage_pending_action(
                store,
                action="approve_plan",
                summary=f"Approve brief and argument plan for {seq_id}",
                diff_preview="\n".join(preview_lines),
                payload={"kind": "approve_plan", "plan_sha256": current_plan_sha},
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return _make_result(
                tool="essay_research",
                action=action,
                ok=True,
                summary=(
                    f"Brief and argument plan for {seq_id} are ready for your approval. "
                    "Confirm to lock the plan and unlock drafting, or discard to revise first."
                ),
                essay_id=seq_id,
                phase=compute_phase(store).value,
                data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
            )

        plan_sha = store.approve_plan(actor="student")
        phase = compute_phase(store).value
        points = recommended_writing_sheet_points(contract.word_band.target_words)
        return _make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=(
                f"Approved your brief and section argument plan for {seq_id}. "
                f"Next, jot {points} quick rough points on your Micro Writing Sheet (or explicitly skip it) before drafting."
            ),
            essay_id=seq_id,
            phase=phase,
            data={
                "staged": False,
                "plan_approved": True,
                "plan_approved_sha256": plan_sha,
                "recommended_sheet_points": points,
            },
        )

    if action == "lint_claim_graph":
        if "claim_graph" in args or "nodes" in args:
            graph = _build_claim_graph_from_args(args)
        else:
            store = _store_for(seq_id, args, read_only=True)
            loaded = store.load_claim_graph() if store.exists() else None
            if loaded is None:
                raise ValueError("No argument plan is saved yet. Save your section plan first.")
            graph = loaded
        warnings = lint_claim_graph(graph)
        if warnings:
            summary = f"Found {len(warnings)} structure suggestion(s) to vary your sections."
        else:
            summary = "Your argument plan looks well balanced with no repetitive templates."
        return _make_result(
            tool="essay_research",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            data={"lint_warnings": [w.to_dict() for w in warnings]},
        )

    return _make_result(
        tool="essay_research",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            "Choose a research action: search, download_remaining, check_pdfs, open_source, "
            "summarize, critical_review, save_evidence, save_claim_graph, approve_plan, or lint_claim_graph."
        ),
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool 4: essay_draft
# ---------------------------------------------------------------------------


def _slugify_section_heading(heading: str, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", heading.strip().casefold()).strip("-")
    return slug or fallback


def _append_seed_note(
    parsed: list[StudentSeedNote],
    *,
    sec_id: str,
    text: str,
    note_id: str | None = None,
) -> None:
    cleaned = text.strip()
    if not cleaned:
        return
    kind = classify_student_seed(cleaned)
    anchors = extract_citation_anchors(cleaned)
    cids = tuple(dict.fromkeys(a.source_id for a in anchors))
    seq_num = len(parsed) + 1
    parsed.append(
        StudentSeedNote(
            note_id=note_id or f"{sec_id}.note-{seq_num}",
            section_id=sec_id,
            kind=kind,
            raw_text=cleaned,
            citation_ids=cids,
        )
    )


def _normalize_heading_key(text: str) -> str:
    cleaned = re.sub(r"^(?:sec|section)[-_ ]+", "", text.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned.casefold())
    return " ".join(cleaned.split())


def _heading_to_section_id_map(store: SequenceStore | None) -> dict[str, str]:
    if store is None or not store.exists():
        return {}
    contract = store.load_contract()
    claim_graph = store.load_claim_graph()
    manuscript = store.load_latest_manuscript()
    mapping: dict[str, str] = {}

    planned_ids = (
        tuple(dict.fromkeys(node.section_id for node in claim_graph.nodes))
        if claim_graph is not None
        else ()
    )
    req_headings = contract.required_headings if contract is not None else ()
    for idx, sid in enumerate(planned_ids):
        sid_key = _normalize_heading_key(sid)
        if sid_key:
            mapping.setdefault(sid_key, sid)
        matched_heading: str | None = None
        for req in req_headings:
            if _normalize_heading_key(req) == sid_key:
                matched_heading = req
                break
        if matched_heading is None and idx < len(req_headings):
            matched_heading = req_headings[idx]
        if matched_heading:
            h_key = _normalize_heading_key(matched_heading)
            if h_key:
                mapping[h_key] = sid

    if manuscript is not None:
        for sec in manuscript.sections:
            sec_key = _normalize_heading_key(sec.heading)
            if sec_key:
                mapping[sec_key] = sec.section_id
            sid_key = _normalize_heading_key(sec.section_id)
            if sid_key:
                mapping.setdefault(sid_key, sec.section_id)

    return mapping


def _parse_seed_notes_from_args(
    args: Mapping[str, Any],
    *,
    store: SequenceStore | None = None,
) -> tuple[StudentSeedNote, ...]:
    raw_notes = args.get("seed_notes")
    if isinstance(raw_notes, Sequence) and not isinstance(raw_notes, (str, bytes)):
        heading_map = _heading_to_section_id_map(store)
        parsed: list[StudentSeedNote] = []
        for idx, item in enumerate(raw_notes, start=1):
            if isinstance(item, str):
                _append_seed_note(parsed, sec_id=f"sec-{idx}", text=item)
                continue
            if not isinstance(item, Mapping):
                continue
            if {"note_id", "section_id", "kind", "raw_text"} <= set(item.keys()):
                parsed.append(StudentSeedNote.from_dict(item))
                continue

            raw_sec = item.get("section_id")
            raw_heading = item.get("heading")
            if isinstance(raw_sec, str) and raw_sec.strip():
                sec_id = raw_sec.strip()
            elif isinstance(raw_heading, str) and raw_heading.strip():
                resolved_sid = heading_map.get(_normalize_heading_key(raw_heading))
                sec_id = resolved_sid or _slugify_section_heading(raw_heading, f"sec-{idx}")
            else:
                sec_id = f"sec-{idx}"

            explicit_note_id = (
                str(item["note_id"]).strip()
                if isinstance(item.get("note_id"), str) and item["note_id"].strip()
                else None
            )
            single_text = ""
            for key in ("raw_text", "text", "note", "bullet"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    single_text = val.strip()
                    break
            if single_text:
                _append_seed_note(parsed, sec_id=sec_id, text=single_text, note_id=explicit_note_id)

            for list_key in ("notes", "bullets", "points"):
                raw_list = item.get(list_key)
                if isinstance(raw_list, str) and raw_list.strip():
                    _append_seed_note(parsed, sec_id=sec_id, text=raw_list)
                elif isinstance(raw_list, Sequence) and not isinstance(raw_list, (str, bytes)):
                    for entry in raw_list:
                        if isinstance(entry, str) and entry.strip():
                            _append_seed_note(parsed, sec_id=sec_id, text=entry)
        if parsed:
            return tuple(parsed)

    raw_md = _optional_str(args, "markdown")
    if raw_md:
        return extract_student_seed_notes(raw_md)

    raw_sections = args.get("sections")
    if isinstance(raw_sections, Sequence) and not isinstance(raw_sections, (str, bytes)):
        return extract_student_seed_notes(raw_sections)

    return ()


def _parse_visuals(raw: Any) -> tuple[VisualBlock, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(VisualBlock.from_dict(item) for item in raw if isinstance(item, Mapping))


def _validate_draft_ready_for_approval(
    store: SequenceStore,
    *,
    expected_ir_sha256: str | None = None,
    word_count_acknowledged: bool | None = None,
) -> tuple[ManuscriptIR, GateReport, bool]:
    """Verify manuscript presence, optional hash match, passing reviewer verdict, and live gates."""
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
    contract = store.load_contract()
    evidence = store.load_evidence()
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
        profile=profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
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


def _execute_confirmed_payload(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    tx_id: str | None = None,
) -> dict[str, Any]:
    kind = str(payload.get("kind") or "commit_section")
    if kind == "commit_section":
        wc_ack = payload.get("word_count_acknowledged")
        res = commit_section(
            store,
            str(payload["section_id"]),
            str(payload["heading"]),
            str(payload["body_markdown"]),
            actor=payload.get("actor", "assistant"),  # type: ignore[arg-type]
            visuals=_parse_visuals(payload.get("visuals")),
            heading_locked=bool(payload.get("heading_locked", False)),
            title=payload.get("title") if isinstance(payload.get("title"), str) else None,
            summary=str(payload.get("summary") or ""),
            word_count_acknowledged=wc_ack if isinstance(wc_ack, bool) else None,
        )
        return res.to_dict()
    if kind == "approve_plan":
        raw_plan_sha = payload.get("plan_sha256")
        expected_plan_sha = raw_plan_sha.strip() if isinstance(raw_plan_sha, str) else ""
        current_plan_sha = store.current_plan_sha256()
        if (
            not expected_plan_sha
            or current_plan_sha is None
            or current_plan_sha != expected_plan_sha
        ):
            if tx_id:
                store.discard_pending_tx(tx_id)
            raise WorkflowGateError(
                "plan-approval-required",
                "Your assignment summary or argument plan changed after this approval preview was created. Review the updated plan and approve again.",
                next_step="Review the updated plan and request approval again.",
            )
        plan_sha = store.approve_plan(actor="student")
        contract = store.load_contract()
        points = (
            recommended_writing_sheet_points(contract.word_band.target_words)
            if contract is not None
            else None
        )
        approved_out: dict[str, Any] = {
            "plan_approved": True,
            "plan_approved_sha256": plan_sha,
            "phase": compute_phase(store).value,
        }
        if points is not None:
            approved_out["recommended_sheet_points"] = points
        return approved_out
    if kind == "writing_sheet_skip":
        reason = str(payload.get("reason") or "").strip()
        status = skip_micro_writing_sheet(store, actor="student", reason=reason)
        return {
            "writing_sheet_status": status,
            "phase": compute_phase(store).value if store.exists() else "MICRO_SHEET_AND_DRAFTING",
        }
    if kind == "approve_draft":
        raw_target = payload.get("ir_sha256")
        expected_ir_sha = raw_target.strip() if isinstance(raw_target, str) else ""
        wc_ack = payload.get("word_count_acknowledged")
        wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None
        try:
            manuscript, _gate_report, effective_wc_ack = _validate_draft_ready_for_approval(
                store,
                expected_ir_sha256=expected_ir_sha,
                word_count_acknowledged=wc_ack_opt,
            )
        except CompileError as exc:
            if tx_id and exc.code in {
                "missing-manuscript",
                "unreviewed-manuscript",
                "gate-blockers",
            }:
                store.discard_pending_tx(tx_id)
            raise
        approved_sha = store.approve_draft_for_compile(manuscript.ir_sha256, actor="student")
        return {
            "ready": True,
            "student_approved": True,
            "draft_approved_for_compile": True,
            "ir_sha256": approved_sha,
            "phase": compute_phase(store, word_count_acknowledged=effective_wc_ack).value,
        }
    if kind == "delete_project":
        module = str(payload["module"])
        where = payload.get("where") if isinstance(payload.get("where"), str) else None
        local_paths = payload.get("localPaths")
        local_paths_arg = local_paths if isinstance(local_paths, (list, str)) else None
        version = payload.get("version") if isinstance(payload.get("version"), str) else None
        norm_ver: str | None = None
        if version is not None and version.strip():
            norm_ver = normalize_version_target(module, version)
            if norm_ver is None:
                if tx_id and not store.is_version_archived():
                    store.discard_pending_tx(tx_id)
                raise ValueError(
                    f"{version.strip()} is not a valid version for {module}. "
                    f"Give a version such as 1 or {module}-1."
                )
        archived_target: str | None = None
        if norm_ver:
            try:
                ro_target = SequenceStore.open_readonly(norm_ver)
                if ro_target.exists() and ro_target.is_version_archived():
                    archived_target = norm_ver
            except (ValueError, OSError):
                archived_target = None
        elif essay_id_error(module) is None:
            for num in sequence_numbers(module):
                cand_id = f"{module}-{num}"
                try:
                    ro_cand = SequenceStore.open_readonly(cand_id)
                    if ro_cand.exists() and ro_cand.is_version_archived():
                        archived_target = cand_id
                        break
                except (ValueError, OSError):
                    continue
        if archived_target is not None:
            if tx_id and not store.is_version_archived():
                store.discard_pending_tx(tx_id)
            raise WorkflowGateError(
                "version-archived-readonly",
                (
                    f"Version {archived_target} is finished and archived so your approved Word "
                    "file stays protected. Start a new version to make changes."
                ),
                next_step="Upload your edited Word file or start a new version to make changes.",
            )
        del_res = _run_legacy_action(
            lambda step, fp: essay_project_delete(
                module=module,
                step=step,
                where=where,
                localPaths=local_paths_arg,
                version=norm_ver,
                previewFingerprint=fp,
            ),
            requested_step="save",
        )
        if del_res.get("ok") is not True:
            raise ValueError(
                _legacy_summary(del_res, "", "Could not complete that delete request.")
            )
        return {"result": del_res}
    if kind == "restore_backup":
        snapshot_id = str(payload["snapshot"])
        expected_sha = (
            str(payload["sequence_db_sha256"])
            if isinstance(payload.get("sequence_db_sha256"), str)
            and payload["sequence_db_sha256"].strip()
            else None
        )
        raw_db_override = payload.get("db_path")
        db_override = (
            Path(raw_db_override)
            if isinstance(raw_db_override, str) and raw_db_override.strip()
            else None
        )
        restore_res = restore_sequence_backup(
            store.essay_id,
            snapshot_id,
            db_path=db_override,
            expected_sha256=expected_sha,
        )
        return {"result": restore_res}
    raise ValueError(f"Unsupported staged action payload kind: {kind!r}")


def _default_writing_sheet_sections(store: SequenceStore) -> list[dict[str, Any]]:
    """Derive sensible section headings from saved contract/claim graph when omitted."""
    contract = store.load_contract() if store.exists() else None
    claim_graph = store.load_claim_graph() if store.exists() else None
    if contract is not None and contract.required_headings:
        return [{"heading": h} for h in contract.required_headings]
    if claim_graph is not None and claim_graph.nodes:
        seen_ids = list(dict.fromkeys(node.section_id for node in claim_graph.nodes))
        return [{"heading": sid.replace("-", " ").replace("_", " ").title()} for sid in seen_ids]
    return [
        {"heading": "Introduction"},
        {"heading": "Main Argument"},
        {"heading": "Conclusion"},
    ]


def _handle_draft(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")
    refused = _legacy_readonly_refusal("essay_draft", action, seq_id, args)
    if refused is not None:
        return refused
    if action in {"confirm_action", "discard_action"}:
        archived_db_refused = _version_archived_refusal(
            "essay_draft",
            action,
            seq_id,
            args,
            check_essay_id=False,
        )
        if archived_db_refused is not None:
            return archived_db_refused
        tx_id_cand = _optional_str(args, "tx_id")
        is_db_pending = False
        if tx_id_cand is not None:
            ro_check = _store_for(seq_id, args, read_only=True)
            if (
                ro_check.exists()
                and not ro_check.is_version_archived()
                and ro_check.load_pending_tx(tx_id_cand) is not None
            ):
                is_db_pending = True
        rf_pending = (
            load_roll_forward_action(tx_id_cand)
            if tx_id_cand is not None and not is_db_pending
            else None
        )
        if rf_pending is not None and str(rf_pending.payload.get("parent_id") or "") == seq_id:
            decision_rf = "confirm" if action == "confirm_action" else "discard"
            override_raw: str | int | None = None
            if decision_rf == "confirm":
                raw_ovr = (
                    args.get("start_stage")
                    if args.get("start_stage") is not None
                    else args.get("other_stage")
                )
                if raw_ovr is not None and (not isinstance(raw_ovr, str) or raw_ovr.strip()):
                    try:
                        override_raw = parse_roll_forward_stage(raw_ovr)
                    except RollForwardStageError as exc:
                        delete_roll_forward_action(tx_id_cand or "")
                        return _roll_forward_stage_refusal("essay_draft", action, seq_id, exc)
            ro_parent = SequenceStore.open_readonly(seq_id)
            parent_ms = ro_parent.load_latest_manuscript() if ro_parent.exists() else None
            current_ir = parent_ms.ir_sha256 if parent_ms is not None else ""
            rf_resolution = resolve_roll_forward_action(
                tx_id_cand or "",
                expected_parent_id=seq_id,
                current_ir_sha256=current_ir,
                decision=decision_rf,  # type: ignore[arg-type]
                on_confirm=lambda payload: _execute_roll_forward_payload(
                    payload,
                    override_stage=override_raw,
                ),
            )
            ok = rf_resolution.status in {"confirmed", "discarded"}
            res_payload = rf_resolution.result if isinstance(rf_resolution.result, Mapping) else {}
            rolled = res_payload.get("roll_forward")
            reopened = bool(res_payload.get("reopened_module", False))
            out_phase: str | None
            if rf_resolution.status == "confirmed" and isinstance(rolled, Mapping):
                out_essay_id = str(rolled["essay_id"])
                out_phase = str(rolled["phase"])
                out_summary = _format_roll_forward_summary(rolled, reopened_module=reopened)
                out_data: dict[str, Any] = {
                    "resolution": rf_resolution.to_dict(),
                    "roll_forward": dict(rolled),
                    "reopened_module": reopened,
                }
            else:
                out_essay_id = seq_id
                out_phase = compute_phase(ro_parent).value if ro_parent.exists() else None
                out_summary = rf_resolution.message
                out_data = {
                    "resolution": rf_resolution.to_dict(),
                    "cancelled": rf_resolution.status == "discarded",
                }
            return _make_result(
                tool="essay_draft",
                action=action,
                ok=ok,
                error_code=None if ok else f"tx-{rf_resolution.status}",
                summary=out_summary,
                essay_id=out_essay_id,
                phase=out_phase,
                data=out_data,
            )

    if action in {
        "writing_sheet_create",
        "writing_sheet_import",
        "writing_sheet_skip",
        "next_section",
        "commit_section",
        "confirm_action",
        "discard_action",
        "acknowledge_word_count",
    }:
        archived_refused = _version_archived_refusal("essay_draft", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
    store = _store_for(seq_id, args, read_only=(action == "gates"))

    if action == "writing_sheet_create":
        contract = store.load_contract() if store.exists() else None
        word_target = args.get("word_target")
        if word_target is None and contract is not None:
            word_target = contract.word_band.target_words
        rec_points = (
            recommended_writing_sheet_points(int(word_target))
            if isinstance(word_target, int)
            and not isinstance(word_target, bool)
            and word_target > 0
            else None
        )
        title_arg = _optional_str(args, "title") or (
            contract.question if contract is not None else seq_id
        )
        raw_sections = args.get("sections")
        sections_arg = (
            raw_sections
            if isinstance(raw_sections, list)
            else _default_writing_sheet_sections(store)
        )
        wt_arg = word_target if isinstance(word_target, (int, str)) else None
        voice_hint = _optional_str(args, "voice_hint")
        db_override = _optional_db_path(args)
        copy_to_documents = _coerce_bool(args.get("copy_to_documents"), default=True)
        created = create_writing_sheet_docx(
            seq_id,
            title=title_arg,
            sections=sections_arg,
            word_target=wt_arg,
            voice_hint=voice_hint,
            dest_dir=db_override.parent if db_override is not None else None,
            copy_to_documents=copy_to_documents,
        )
        point_note = (
            f" Aim for about {rec_points} quick rough points." if rec_points is not None else ""
        )
        summary = (
            f"Created your 1-page Micro Writing Sheet ({created['filename']}).{point_note} "
            "Open it in Microsoft Word, jot a few rough points under each heading, save it, "
            "and let me know when you are ready to import it."
        )
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=compute_phase(store).value if store.exists() else None,
            data={"result": created, "recommended_points": rec_points},
        )

    if action == "writing_sheet_skip":
        reason = _optional_str(args, "reason") or ""
        stage_preview = (
            _coerce_bool(args.get("stage_preview"), default=False)
            or _optional_str(args, "step") == "preview"
            or supports_elicitation(client_capabilities)
        )
        if stage_preview:
            preview_lines = [
                "You can skip the short Micro Writing Sheet and start drafting right away.",
                "Plain academic style checks stay active automatically even when you skip.",
            ]
            if reason:
                preview_lines.append(f"Reason: {reason}")
            pending = stage_pending_action(
                store,
                action="writing_sheet_skip",
                summary=f"Skip the Micro Writing Sheet for {seq_id} and start drafting",
                diff_preview="\n".join(preview_lines),
                payload={"kind": "writing_sheet_skip", "reason": reason},
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return _make_result(
                tool="essay_draft",
                action=action,
                ok=True,
                summary=(
                    f"Ready to skip the Micro Writing Sheet for {seq_id} and unlock drafting. "
                    "Confirm to start drafting now, or cancel to fill out the writing sheet first."
                ),
                essay_id=seq_id,
                phase=compute_phase(store).value if store.exists() else "MICRO_SHEET_AND_DRAFTING",
                data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
            )
        status = skip_micro_writing_sheet(store, actor="student", reason=reason)
        phase = compute_phase(store).value if store.exists() else "MICRO_SHEET_AND_DRAFTING"
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=(
                "Skipped the Micro Writing Sheet for now and unlocked section drafting. "
                "Plain academic style checks stay active automatically."
            ),
            essay_id=seq_id,
            phase=phase,
            data={"writing_sheet_status": status},
        )

    if action == "writing_sheet_import":
        notes = _parse_seed_notes_from_args(args, store=store)
        extracted_meta: dict[str, Any] | None = None
        if not notes and not any(
            args.get(k) is not None for k in ("seed_notes", "markdown", "sections")
        ):
            source_path = _optional_str(args, "source_path")
            db_override = _optional_db_path(args)
            chosen_path, extracted, notes = read_writing_sheet_docx(
                seq_id,
                source_path=source_path,
                base_dir=db_override.parent if db_override is not None else None,
            )
            extracted_meta = {
                "source_file": chosen_path.name,
                "title": extracted.get("title"),
                "total_words": extracted.get("total_words", 0),
                "section_count": len(extracted.get("sections", ())),
            }

        if not notes:
            raise ValueError(
                "No student notes were found to import. Add at least one rough bullet or sentence."
            )

        profile, saved_ms = apply_micro_writing_sheet(
            store,
            notes,
            baseline_profile=load_saved_stylometric_profile(),
            actor="student",
        )
        phase = compute_phase(store).value
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=(
                f"Imported {len(notes)} writing-sheet point(s) as your live voice anchor. "
                "We will keep your wording natural and match this tone across the rest of the essay."
            ),
            essay_id=seq_id,
            phase=phase,
            data={
                "imported_count": len(notes),
                "writing_sheet_status": store.get_writing_sheet_status(),
                "stylometric_profile": profile.to_dict(),
                "manuscript_revision": saved_ms.revision,
                "ir_sha256": saved_ms.ir_sha256,
                "writing_sheet": extracted_meta,
            },
        )

    if action == "next_section":
        section_id = _optional_str(args, "section_id")
        sec_slice = next_section_slice(store, section_id=section_id)
        brief_text = HostSliceExecutor().draft_section(sec_slice)
        phase = compute_phase(store).value
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=(
                f"Ready to draft section '{sec_slice.heading}' "
                f"(about {sec_slice.target_words} words, {len(sec_slice.claims)} claim(s), "
                f"{len(sec_slice.evidence)} verified source(s))."
            ),
            essay_id=seq_id,
            phase=phase,
            data={
                "section_slice": sec_slice.to_dict(),
                "slice_brief": brief_text,
            },
        )

    if action == "commit_section":
        section_id = _require_str(args, "section_id", "a section ID")
        heading = _require_str(args, "heading", "a section heading")
        body_markdown = _require_str(args, "body_markdown", "the section draft text")
        actor = _optional_str(args, "actor") or "assistant"
        heading_locked = _coerce_bool(args.get("heading_locked"), default=False)
        visuals = _parse_visuals(args.get("visuals"))
        title = _optional_str(args, "title")
        diff_summary = _optional_str(args, "summary") or f"Update section '{heading}'"
        wc_ack = args.get("word_count_acknowledged")
        wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None

        stage_preview = _coerce_bool(args.get("stage_preview"), default=False) or (
            _optional_str(args, "step") == "preview"
        )
        if stage_preview:
            require_drafting_stops(store)
            payload: dict[str, Any] = {
                "kind": "commit_section",
                "section_id": section_id,
                "heading": heading,
                "body_markdown": body_markdown,
                "actor": actor,
                "visuals": [v.to_dict() for v in visuals],
                "heading_locked": heading_locked,
                "title": title,
                "summary": diff_summary,
                "word_count_acknowledged": wc_ack_opt,
            }
            pending = stage_pending_action(
                store,
                action="commit_section",
                summary=diff_summary,
                diff_preview=body_markdown[:500],
                payload=payload,
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return _make_result(
                tool="essay_draft",
                action=action,
                ok=True,
                summary=(
                    f"Preview saved for '{heading}'. Confirm to apply it or discard to cancel."
                ),
                essay_id=seq_id,
                phase=compute_phase(store).value,
                data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
            )

        commit_res = commit_section(
            store,
            section_id,
            heading,
            body_markdown,
            actor=actor,  # type: ignore[arg-type]
            visuals=visuals,
            heading_locked=heading_locked,
            title=title,
            summary=diff_summary,
            word_count_acknowledged=wc_ack_opt,
        )
        blockers_n = len(commit_res.gate_report.blockers)
        highlights_n = len(commit_res.polish_highlights)
        if blockers_n > 0:
            summary = (
                f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
                f"{blockers_n} required check(s) need fixing before independent review."
            )
        elif highlights_n > 0:
            summary = (
                f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
                f"All required checks passed, with {highlights_n} optional polish suggestion(s)."
            )
        else:
            summary = (
                f"Saved draft of '{heading}' (body: {commit_res.gate_report.word_count} words, awaiting your review). "
                "All required checks passed cleanly."
            )
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=commit_res.phase.value,
            data={
                "staged": False,
                "revision": commit_res.manuscript.revision,
                "ir_sha256": commit_res.manuscript.ir_sha256,
                "draft_status": commit_res.draft_status,
                "student_approved": commit_res.student_approved,
                "actor": commit_res.actor,
                "gate_report": commit_res.gate_report.to_dict(),
                "polish_highlights": [h.to_dict() for h in commit_res.polish_highlights],
            },
        )

    if action in {"confirm_action", "discard_action"}:
        tx_id = _require_str(args, "tx_id", "a saved preview ID")
        decision = "confirm" if action == "confirm_action" else "discard"
        resolution = resolve_pending_action(
            store,
            tx_id,
            decision=decision,  # type: ignore[arg-type]
            on_confirm=lambda payload: _execute_confirmed_payload(store, payload, tx_id=tx_id),
        )
        ok = resolution.status in {"confirmed", "discarded"}
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=ok,
            error_code=None if ok else f"tx-{resolution.status}",
            summary=resolution.message,
            essay_id=seq_id,
            phase=compute_phase(store).value if store.exists() else None,
            data={"resolution": resolution.to_dict()},
        )

    if action == "acknowledge_word_count":
        acked_sha = store.acknowledge_word_count(actor="student")
        phase = compute_phase(store).value
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=(
                "Noted that you accept the current word count for this draft. "
                "This choice stays saved even if you close the app and return later."
            ),
            essay_id=seq_id,
            phase=phase,
            data={"word_count_acknowledged": True, "ir_sha256": acked_sha},
        )

    if action == "gates":
        manuscript = store.load_latest_manuscript()
        if manuscript is None:
            raise ValueError("No draft has been saved yet. Draft at least one section first.")
        contract = store.load_contract()
        evidence = store.load_evidence()
        loaded_profile = store.load_profile()
        wc_ack = args.get("word_count_acknowledged")
        effective_wc_ack = (
            wc_ack
            if isinstance(wc_ack, bool)
            else store.is_word_count_acknowledged(manuscript.ir_sha256)
        )
        loaded_evidence = load_verified_source_texts(
            store.essay_id,
            evidence,
            base_dir=store.db_path.parent,
        )
        report = run_unified_gates(
            manuscript,
            contract=contract,
            evidence=evidence,
            profile=loaded_profile,
            gathered_texts=loaded_evidence.gathered_texts,
            source_texts_by_id=loaded_evidence.texts_by_source_id,
            disk_blockers=loaded_evidence.disk_blockers,
            word_count_acknowledged=effective_wc_ack,
        )
        if report.passed:
            summary = (
                f"All required checks passed ({report.word_count} body words, "
                f"{len(report.cited_ids)} cited source(s), "
                f"{len(report.polish_highlights)} polish suggestion(s))."
            )
        else:
            first_msg = report.blockers[0].message if report.blockers else "Check failed."
            summary = f"{len(report.blockers)} required check(s) still need fixing: {first_msg}"
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=compute_phase(store, word_count_acknowledged=effective_wc_ack).value,
            data={"gate_report": report.to_dict()},
        )

    return _make_result(
        tool="essay_draft",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            "Choose a drafting action: writing_sheet_create, writing_sheet_import, "
            "writing_sheet_skip, next_section, commit_section, confirm_action, "
            "discard_action, acknowledge_word_count, or gates."
        ),
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool 5: essay_compile
# ---------------------------------------------------------------------------


def _handle_compile(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")
    refused = _legacy_readonly_refusal("essay_compile", action, seq_id, args)
    if refused is not None:
        return refused
    if action in {"approve_draft", "compile"}:
        archived_refused = _version_archived_refusal("essay_compile", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused

    if action == "preview":
        ro_store = _store_for(seq_id, args, read_only=True)
        if not ro_store.exists():
            return _make_result(
                tool="essay_compile",
                action=action,
                ok=False,
                error_code="missing-sequence",
                summary=f"No saved essay record exists yet for {seq_id}. Start drafting first.",
                essay_id=seq_id,
                phase="INGEST_CONTRACT",
            )
        manuscript = ro_store.load_latest_manuscript()
        contract = ro_store.load_contract()
        evidence = ro_store.load_evidence()
        profile = ro_store.load_profile()
        wc_ack = args.get("word_count_acknowledged")
        effective_wc_ack = (
            wc_ack
            if isinstance(wc_ack, bool)
            else (
                ro_store.is_word_count_acknowledged(manuscript.ir_sha256)
                if manuscript is not None
                else False
            )
        )
        phase = compute_phase(ro_store, word_count_acknowledged=effective_wc_ack).value
        if manuscript is None:
            return _make_result(
                tool="essay_compile",
                action=action,
                ok=True,
                summary="No drafted sections exist yet. Finish drafting before compiling to Word.",
                essay_id=seq_id,
                phase=phase,
                data={
                    "ready": False,
                    "review_passed": False,
                    "student_approved": False,
                    "draft_status": "no_draft",
                    "blockers": [],
                },
            )
        loaded_evidence = load_verified_source_texts(
            ro_store.essay_id,
            evidence,
            base_dir=ro_store.db_path.parent,
        )
        gate_report = run_unified_gates(
            manuscript,
            contract=contract,
            evidence=evidence,
            profile=profile,
            gathered_texts=loaded_evidence.gathered_texts,
            source_texts_by_id=loaded_evidence.texts_by_source_id,
            disk_blockers=loaded_evidence.disk_blockers,
            word_count_acknowledged=effective_wc_ack,
        )
        verdict = ro_store.load_passing_verdict_for(manuscript.ir_sha256)
        review_passed = (
            verdict is not None
            and verdict.passed
            and verdict.reviewer_seat == "reviewer"
            and verdict.ir_sha256 == manuscript.ir_sha256
        )
        student_approved = ro_store.is_draft_approved_for_compile(manuscript.ir_sha256)
        version_archived = ro_store.is_version_archived()
        compiled = version_archived or ro_store.is_compiled_for(manuscript.ir_sha256)
        compiled_deliverables = (
            ro_store.load_compiled_deliverables(manuscript.ir_sha256) if compiled else {}
        )
        ready = not version_archived and gate_report.passed and review_passed and student_approved
        if version_archived:
            draft_status = "compiled"
            summary = (
                f"Version {seq_id} ({gate_report.word_count} words) is finished and archived "
                "(read-only) so your approved Word file stays protected. Start a new version "
                "to make changes."
            )
        elif ready and compiled:
            draft_status = "compiled"
            summary = (
                f"Your final Word essay ({gate_report.word_count} words) is already compiled "
                "and ready to review and submit."
            )
        elif ready:
            draft_status = "approved_for_compile"
            summary = (
                f"Your essay ({gate_report.word_count} words) passed all required checks, "
                "independent review, and your approval. Ready to compile the final Word files."
            )
        elif not gate_report.passed:
            draft_status = "draft_awaiting_review"
            summary = (
                f"Not ready to compile yet: {len(gate_report.blockers)} required check(s) "
                "must be fixed first."
            )
        elif not review_passed:
            draft_status = "draft_awaiting_review"
            summary = (
                "All automated checks passed, but independent review has not sealed the current "
                "draft yet. Run independent review before compiling."
            )
        else:
            draft_status = "draft_awaiting_student_approval"
            summary = (
                f"Independent review passed ({gate_report.word_count} words). "
                "Read the draft and approve it before creating your final Word files."
            )
        return _make_result(
            tool="essay_compile",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase=phase,
            data={
                "ready": ready,
                "compiled": compiled,
                "version_archived": version_archived,
                "compiled_deliverables": compiled_deliverables,
                "review_passed": review_passed,
                "student_approved": student_approved,
                "draft_approved_for_compile": student_approved,
                "draft_status": draft_status,
                "ir_sha256": manuscript.ir_sha256,
                "word_count": gate_report.word_count,
                "blockers": [b.to_dict() for b in gate_report.blockers],
                "advisories": [a.to_dict() for a in gate_report.advisories],
            },
        )

    if action == "approve_draft":
        store = _store_for(seq_id, args)
        wc_ack = args.get("word_count_acknowledged")
        wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None
        manuscript, gate_report, effective_wc_ack = _validate_draft_ready_for_approval(
            store,
            word_count_acknowledged=wc_ack_opt,
        )

        stage_preview = (
            _coerce_bool(args.get("stage_preview"), default=False)
            or _optional_str(args, "step") == "preview"
            or supports_elicitation(client_capabilities)
        )
        if stage_preview:
            preview_lines = [
                f"Title: {manuscript.title}",
                f"Body words: {gate_report.word_count}",
                f"Sections: {len(manuscript.sections)}",
                f"Cited verified sources: {len(gate_report.cited_ids)}",
            ]
            pending = stage_pending_action(
                store,
                action="approve_draft",
                summary=f"Approve reviewed draft of {seq_id} for final Word export",
                diff_preview="\n".join(preview_lines),
                payload={
                    "kind": "approve_draft",
                    "ir_sha256": manuscript.ir_sha256,
                    "word_count_acknowledged": effective_wc_ack,
                },
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return _make_result(
                tool="essay_compile",
                action=action,
                ok=True,
                summary=(
                    f"Your reviewed draft for {seq_id} ({gate_report.word_count} words) is ready for final approval. "
                    "Confirm to unlock final Word compilation, or discard to make edits first."
                ),
                essay_id=seq_id,
                phase=compute_phase(store, word_count_acknowledged=effective_wc_ack).value,
                data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
            )

        approved_sha = store.approve_draft_for_compile(manuscript.ir_sha256, actor="student")
        phase = compute_phase(store, word_count_acknowledged=effective_wc_ack).value
        return _make_result(
            tool="essay_compile",
            action=action,
            ok=True,
            summary=(
                f"Approved your reviewed draft for {seq_id} ({gate_report.word_count} words). "
                "Ready to compile your final Word files."
            ),
            essay_id=seq_id,
            phase=phase,
            data={
                "staged": False,
                "ready": True,
                "student_approved": True,
                "draft_approved_for_compile": True,
                "ir_sha256": approved_sha,
            },
        )

    if action == "compile":
        store = _store_for(seq_id, args)
        output_dir_raw = _optional_str(args, "output_dir")
        output_dir = Path(output_dir_raw) if output_dir_raw is not None else None
        wc_ack = args.get("word_count_acknowledged")
        wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None
        result = compile_deliverables(
            seq_id,
            store=store,
            output_dir=output_dir,
            word_count_acknowledged=wc_ack_opt,
        )
        copied_docs: list[dict[str, Any]] = []
        if _coerce_bool(args.get("copy_to_documents"), default=False):
            mac_dir_raw = _optional_str(args, "documents_dir")
            mac_dir = Path(mac_dir_raw) if mac_dir_raw is not None else None
            for deliverable in (result.docx_path, result.findings_path, result.comments_path):
                copied_docs.append(copy_deliverable_to_mac(deliverable, mac_dir=mac_dir))

        summary = (
            f"Compiled your final Word files for {seq_id}: "
            f"{result.docx_path.name}, {result.findings_path.name}, "
            f"{result.comments_path.name}, and {result.provenance_path.name}."
        )
        if copied_docs:
            summary += " Also copied the Word deliverables to your Documents folder."
        return _make_result(
            tool="essay_compile",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            phase="COMPILE",
            data={
                "deliverables": result.to_dict(),
                "copied_to_documents": copied_docs,
                "version_archived": True,
            },
        )

    return _make_result(
        tool="essay_compile",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary="Choose a compile action: preview, approve_draft, or compile.",
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool 6: essay_system (Zero-terminal student maintenance)
# ---------------------------------------------------------------------------


def _handle_system(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    essay_id = _optional_str(args, "essay_id")

    if action == "health":
        res = essay_health()
        alive = res.get("alive") is True
        summary = (
            "Essay Writer is healthy and ready to use."
            if alive
            else "Essay Writer found a setup issue that needs attention."
        )
        return _make_result(
            tool="essay_system",
            action=action,
            ok=alive,
            summary=summary,
            next_step=None if alive else "Run setup or pack a support zip to inspect the issue.",
            essay_id=essay_id,
            data={"health": res},
        )

    if action == "setup":
        install_gb = _coerce_bool(args.get("install_grokbuild"), default=False)
        app_path = _optional_str(args, "app_path")
        kb1_path = _optional_str(args, "kb1_path")
        consensus_api_key = _optional_str(args, "consensus_api_key")
        unpaywall_email = _optional_str(args, "unpaywall_email")
        openalex_api_key = _optional_str(args, "openalex_api_key")
        ack_skipped = _coerce_bool(args.get("acknowledge_skipped_searches"), default=False)
        consensus_plan = _optional_str(args, "consensus_plan")
        res = _run_legacy_action(
            lambda step, _fp: essay_setup(
                install_grokbuild=install_gb,
                app_path=app_path,
                kb1_path=kb1_path,
                step=step,
                consensus_api_key=consensus_api_key,
                unpaywall_email=unpaywall_email,
                openalex_api_key=openalex_api_key,
                acknowledge_skipped_searches=ack_skipped,
                consensus_plan=consensus_plan,
            ),
            requested_step=_optional_str(args, "step"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_system",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Saved your Essay Writer setup.", "Could not update setup right now."
            ),
            next_step=_legacy_next_step(
                res, "Check the workspace folder settings and try setup again."
            ),
            data={"setup": res},
        )

    if action == "update":
        mode = _optional_str(args, "mode") or "check"
        if mode == "check":
            res = check_update()
            ok = res.get("ok") is True
            data_out: dict[str, Any] = {"update": res}
            if ok and res.get("update_available") is True:
                latest = res.get("latest") or "a newer version"
                summary = (
                    f"Update available: {latest}. {_PRE_UPDATE_FORMAT_NOTICE} "
                    "Ask me to apply the update whenever you are ready."
                )
                data_out["pre_update_notice"] = _PRE_UPDATE_FORMAT_NOTICE
            elif ok:
                summary = f"You are already on the latest version ({__version__})."
            else:
                summary = "Could not check for updates right now. Check your internet connection and try again."
            return _make_result(
                tool="essay_system",
                action=action,
                ok=ok,
                summary=summary,
                data=data_out,
            )
        if mode == "apply":
            if not _coerce_bool(args.get("confirm"), default=False):
                preview = check_update()
                return _make_result(
                    tool="essay_system",
                    action=action,
                    ok=True,
                    summary=(
                        f"Ready to install the update. {_PRE_UPDATE_FORMAT_NOTICE} "
                        "Confirm explicitly to apply it (your saved essays and settings stay untouched)."
                    ),
                    data={
                        "needs_confirmation": True,
                        "check": preview,
                        "pre_update_notice": _PRE_UPDATE_FORMAT_NOTICE,
                    },
                )
            res = apply_update(
                force=_coerce_bool(args.get("force"), default=False),
                verify_signature=_coerce_bool(args.get("verify_signature"), default=False),
            )
            ok = res.get("ok") is True
            summary = (
                "Essay Writer updated cleanly. Restart or reload your chat app to use the new version."
                if ok
                else "The update could not be applied right now. Your essays were not changed."
            )
            return _make_result(
                tool="essay_system",
                action=action,
                ok=ok,
                summary=summary,
                data={"update": res},
            )
        return _make_result(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="invalid-mode",
            summary="Choose update mode 'check' or 'apply'.",
        )

    if action == "backups":
        seq_id = _require_str(args, "essay_id", "an essay ID")
        refused = _legacy_readonly_refusal("essay_system", action, seq_id, args)
        if refused is not None:
            return refused
        db_override = _optional_db_path(args)
        mode = _optional_str(args, "mode") or "list"
        if mode == "create":
            archived_refused = _version_archived_refusal("essay_system", action, seq_id, args)
            if archived_refused is not None:
                return archived_refused
            reason = _optional_str(args, "reason") or "manual"
            created = create_sequence_backup(seq_id, db_path=db_override, reason=reason)
            return _make_result(
                tool="essay_system",
                action=action,
                ok=True,
                summary=f"Saved backup snapshot {created['snapshot_id']} for {seq_id}.",
                essay_id=seq_id,
                data=created,
            )
        if mode == "list":
            snaps = list_sequence_backups(seq_id, db_path=db_override)
            summary = (
                f"Found {len(snaps)} saved backup snapshot(s) for {seq_id}."
                if snaps
                else f"No backup snapshots are saved yet for {seq_id}."
            )
            return _make_result(
                tool="essay_system",
                action=action,
                ok=True,
                summary=summary,
                essay_id=seq_id,
                data={"snapshots": snaps},
            )
        if mode == "restore":
            archived_refused = _version_archived_refusal("essay_system", action, seq_id, args)
            if archived_refused is not None:
                return archived_refused
            snapshot_id = _require_str(args, "snapshot", "the backup snapshot name to restore")
            verified = verify_sequence_backup(seq_id, snapshot_id, db_path=db_override)
            store = _store_for(seq_id, args)
            diff_preview = (
                f"Restore verified backup snapshot {snapshot_id} for {seq_id} "
                f"({verified['size_bytes']} bytes)."
            )
            pending = stage_pending_action(
                store,
                action="restore_backup",
                summary=f"Restore backup snapshot {snapshot_id} for {seq_id}",
                diff_preview=diff_preview,
                payload={
                    "kind": "restore_backup",
                    "snapshot": snapshot_id,
                    "sequence_db_sha256": verified["sequence_db_sha256"],
                    "db_path": str(db_override) if db_override is not None else None,
                },
            )
            prompt = build_confirmation_prompt(pending, client_capabilities)
            return _make_result(
                tool="essay_system",
                action=action,
                ok=True,
                summary=(
                    f"Ready to restore backup snapshot {snapshot_id} for {seq_id}. "
                    "Confirm to overwrite the current draft state, or discard to keep your current draft."
                ),
                essay_id=seq_id,
                data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
            )
        return _make_result(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="invalid-mode",
            summary="Choose backups mode 'create', 'list', or 'restore'.",
            essay_id=seq_id,
        )

    if action == "support_bundle":
        dest_raw = _optional_str(args, "output_path")
        dest = (
            Path(dest_raw).expanduser()
            if dest_raw is not None
            else workspace_root() / diagnostics_incident.BUNDLE_NAME
        )
        refuse_repo_write(dest)
        redacted_incidents = [
            (name, redaction.redact_bytes(payload))
            for name, payload in diagnostics_incident.locked_incident_files()
        ]
        snapshot_bytes = _build_scrubbed_sequence_snapshot(
            essay_id, db_path=_optional_db_path(args)
        )
        entries = diagnostics_incident.pack_support_zip(
            dest,
            redacted_incidents,
            [("sequence-snapshot.json", snapshot_bytes)],
            doors=(*WRITER_TOOL_NAMES, *REVIEWER_TOOL_NAMES),
        )
        return _make_result(
            tool="essay_system",
            action=action,
            ok=True,
            summary=(
                f"Packed a privacy-scrubbed support bundle at {dest.name}. "
                "Personal paths, keys, and tokens were removed automatically."
            ),
            essay_id=essay_id,
            data={
                "bundle_path": str(dest),
                "entries": entries,
            },
        )

    if action == "copy_to_documents":
        mac_dir_raw = _optional_str(args, "documents_dir")
        mac_dir = Path(mac_dir_raw) if mac_dir_raw is not None else None
        source_raw = _optional_str(args, "source_path")
        targets: list[Path] = []
        if source_raw:
            targets.append(Path(source_raw).expanduser())
        elif essay_id:
            prefix = module_code(essay_id)
            folder = work_dir(essay_id)
            for name in (
                f"{prefix}-final.docx",
                f"{prefix}-findings.docx",
                f"{prefix}-comments.docx",
            ):
                candidate = folder / name
                if candidate.is_file():
                    targets.append(candidate)
        if not targets:
            raise ValueError(
                "No compiled Word document was found to copy. Compile your essay first or provide a file path."
            )
        results = [copy_deliverable_to_mac(path, mac_dir=mac_dir) for path in targets]
        ok = all(item.get("ok") is True for item in results)
        summary = (
            f"Copied {len(results)} Word deliverable(s) to your Documents folder."
            if ok
            else "Could not copy all files to your Documents folder. Check that the folder is accessible."
        )
        return _make_result(
            tool="essay_system",
            action=action,
            ok=ok,
            summary=summary,
            essay_id=essay_id,
            data={"copies": results},
        )

    return _make_result(
        tool="essay_system",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary=(
            "Choose a system action: health, setup, update, backups, "
            "support_bundle, or copy_to_documents."
        ),
        essay_id=essay_id,
    )


# ---------------------------------------------------------------------------
# Tool 7: essay_review (Physically isolated --reviewer seat ONLY)
# ---------------------------------------------------------------------------


def _parse_review_craft_findings(raw_findings: Any) -> tuple[GateFinding, ...]:
    if raw_findings is None:
        return ()
    if isinstance(raw_findings, (str, bytes)) or not isinstance(raw_findings, Sequence):
        raise ValueError(
            "craft_findings must be a list of finding objects or plain-English strings."
        )
    parsed: list[GateFinding] = []
    for idx, item in enumerate(raw_findings):
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            parsed.append(
                GateFinding(
                    code="review-craft",
                    severity="advisory",
                    gate_group="stylometry",
                    message=text,
                )
            )
            continue
        if isinstance(item, Mapping):
            normalized = dict(item)
            if "message" not in normalized:
                for alias in ("note", "finding", "text", "comment"):
                    val = normalized.get(alias)
                    if isinstance(val, str) and val.strip():
                        normalized["message"] = val.strip()
                        break
            normalized.setdefault("code", "review-craft")
            normalized.setdefault("severity", "advisory")
            normalized.setdefault("gate_group", "stylometry")
            parsed.append(GateFinding.from_dict(normalized))
            continue
        raise ValueError(
            f"craft_findings[{idx}] must be a finding object or plain-English string, "
            f"got {type(item).__name__}."
        )
    return tuple(parsed)


def _parse_review_rubric_rows(
    raw_rubric: Any,
    *,
    contract: AssignmentContract | None,
) -> tuple[RubricRow, ...]:
    if raw_rubric is None:
        return ()
    if isinstance(raw_rubric, (str, bytes)) or not isinstance(raw_rubric, Sequence):
        raise ValueError("rubric_rows must be a list of rubric criterion objects.")
    contract_by_criterion: dict[str, RubricRow] = (
        {row.criterion.strip().casefold(): row for row in contract.rubric_criteria}
        if contract is not None
        else {}
    )
    parsed: list[RubricRow] = []
    assessment_fields: tuple[tuple[str, str], ...] = (
        ("band", "Band"),
        ("score", "Score"),
        ("status", "Status"),
        ("evidence", "Evidence"),
        ("feedback", "Feedback"),
        ("assessment", "Assessment"),
        ("comments", "Comments"),
    )
    for idx, item in enumerate(raw_rubric):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"rubric_rows[{idx}] must be an object with 'criterion', got {type(item).__name__}."
            )
        normalized = dict(item)
        raw_criterion = normalized.get("criterion")
        if not isinstance(raw_criterion, str) or not raw_criterion.strip():
            raise ValueError(f"rubric_rows[{idx}] must include a non-empty 'criterion' string.")
        matched_contract = contract_by_criterion.get(raw_criterion.strip().casefold())
        if "weight_percent" not in normalized and "weight" not in normalized:
            normalized["weight_percent"] = (
                matched_contract.weight_percent if matched_contract is not None else 0.0
            )
        assessment_parts: list[str] = []
        for field_key, label in assessment_fields:
            raw_val = normalized.get(field_key)
            if isinstance(raw_val, bool):
                assessment_parts.append(f"{label}: {'yes' if raw_val else 'no'}")
            elif isinstance(raw_val, (int, float)):
                assessment_parts.append(f"{label}: {raw_val}")
            elif isinstance(raw_val, str) and raw_val.strip():
                assessment_parts.append(f"{label}: {raw_val.strip()}")
        assessment_summary = " | ".join(assessment_parts)

        base_desc = ""
        for desc_key in ("top_band_description", "description", "details"):
            val = normalized.get(desc_key)
            if isinstance(val, str) and val.strip():
                base_desc = val.strip()
                break
        if base_desc and assessment_summary:
            normalized["top_band_description"] = f"{base_desc} [{assessment_summary}]"
        elif assessment_summary:
            normalized["top_band_description"] = assessment_summary
        elif base_desc:
            normalized["top_band_description"] = base_desc
        elif matched_contract is not None:
            normalized["top_band_description"] = matched_contract.top_band_description
        else:
            normalized["top_band_description"] = ""

        parsed.append(_parse_rubric_row(normalized))
    return tuple(parsed)


def _parse_review_tickets(raw_tickets: Any) -> tuple[RevisionTicket, ...]:
    if raw_tickets is None:
        return ()
    if isinstance(raw_tickets, (str, bytes)) or not isinstance(raw_tickets, Sequence):
        raise ValueError("revision_tickets must be a list of revision ticket objects.")
    parsed: list[RevisionTicket] = []
    for idx, item in enumerate(raw_tickets):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"revision_tickets[{idx}] must be a revision ticket object, got {type(item).__name__}."
            )
        parsed.append(RevisionTicket.from_dict(item))
    return tuple(parsed)


def _handle_review(args: Mapping[str, Any]) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")
    refused = _legacy_readonly_refusal("essay_review", action, seq_id, args)
    if refused is not None:
        return refused
    db_path = _optional_db_path(args)
    wc_ack = args.get("word_count_acknowledged")
    wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None

    if action == "inspect":
        ctx = inspect_for_review(
            seq_id,
            db_path=db_path,
            word_count_acknowledged=wc_ack_opt,
        )
        blockers_n = len(ctx.gate_report.blockers)
        advisories_n = len(ctx.gate_report.advisories)
        if blockers_n > 0:
            summary = (
                f"Inspected {seq_id} ({ctx.gate_report.word_count} words). "
                f"{blockers_n} required check(s) still fail, so this draft cannot pass review yet."
            )
        else:
            summary = (
                f"Inspected {seq_id} ({ctx.gate_report.word_count} words). "
                f"All required checks pass ({advisories_n} style/voice advisory note(s)). "
                "Ready to record your independent review verdict."
            )
        return _make_result(
            tool="essay_review",
            action=action,
            ok=True,
            summary=summary,
            essay_id=ctx.essay_id,
            data={
                "review_context": ctx.to_dict(),
                "ir_sha256": ctx.manuscript.ir_sha256,
                "can_pass": blockers_n == 0,
            },
        )

    if action == "record_verdict":
        archived_refused = _version_archived_refusal("essay_review", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
        if not isinstance(args.get("passed"), bool):
            raise ValueError(
                "Please specify passed as true or false when recording a review verdict."
            )
        requested_passed = bool(args["passed"])
        ctx = inspect_for_review(
            seq_id,
            db_path=db_path,
            word_count_acknowledged=wc_ack_opt,
        )

        rubric_rows = _parse_review_rubric_rows(args.get("rubric_rows"), contract=ctx.contract)
        extra_findings = _parse_review_craft_findings(args.get("craft_findings"))
        revision_tickets = _parse_review_tickets(args.get("revision_tickets"))

        verdict = build_review_verdict(
            ctx,
            passed=requested_passed,
            rubric_rows=rubric_rows,
            extra_craft_findings=extra_findings,
            revision_tickets=revision_tickets,
        )
        sealed = record_review_verdict(seq_id, verdict, db_path=db_path)
        blocked_override = requested_passed and not sealed.passed
        if sealed.passed:
            summary = (
                f"Independent review passed for {seq_id}. "
                "Your essay is sealed and ready to compile into final Word documents."
            )
        elif blocked_override:
            summary = (
                f"Independent review recorded as needs revision for {seq_id} because "
                f"{len(ctx.gate_report.blockers)} required check(s) still fail."
            )
        else:
            summary = (
                f"Independent review recorded as needs revision for {seq_id} "
                f"({len(sealed.revision_tickets)} revision note(s))."
            )
        return _make_result(
            tool="essay_review",
            action=action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            data={
                "verdict": sealed.to_dict(),
                "blocked_by_required_checks": blocked_override,
            },
        )

    return _make_result(
        tool="essay_review",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary="Choose a review action: inspect or record_verdict.",
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool Specifications (EXACTLY 6 Writer + 1 Reviewer)
# ---------------------------------------------------------------------------


WRITER_TOOL_SPECS: Final[tuple[types.Tool, ...]] = (
    types.Tool(
        name="essay_project",
        title="Essay Project",
        description=(
            "Manage essay projects: list, create, resume (including surviving unconfirmed previews), "
            "clone, archive, unarchive, delete, export, or import."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "list",
                        "create",
                        "resume",
                        "clone",
                        "archive",
                        "unarchive",
                        "delete",
                        "export",
                        "import",
                    ],
                },
                "essay_id": {"type": "string"},
                "module": {"type": "string"},
                "view": {"type": "string"},
                "step": {"type": "string"},
                "direct": {"type": "boolean"},
                "number": {"type": "integer"},
                "parent": {"type": "string"},
                "start_stage": {"type": ["string", "integer"]},
                "file_path": {"type": "string"},
                "source_path": {"type": "string"},
                "reopen_archived_module": {"type": "boolean"},
                "stage_preview": {"type": "boolean"},
                "where": {"type": "string"},
                "version": {"type": "string"},
                "archive_path": {"type": "string"},
                "confirm": {"type": "boolean"},
                "previewFingerprint": {"type": "string"},
                "db_path": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(
            {
                "projects": {"type": "array"},
                "drafted_section_ids": {"type": "array", "items": {"type": "string"}},
                "remaining_section_ids": {"type": "array", "items": {"type": "string"}},
                "pending_actions": {"type": "array"},
                "review_passed_for_current_ir": {"type": "boolean"},
                "plan_approved": {"type": "boolean"},
                "writing_sheet_status": {"type": "string"},
                "draft_approved_for_compile": {"type": "boolean"},
                "draft_status": {"type": "string"},
                "compiled_deliverables": {"type": "object"},
            }
        ),
    ),
    types.Tool(
        name="essay_intake",
        title="Essay Intake",
        description=(
            "Read briefs and mark schemes, save the assignment contract, manage student voice "
            "profiles, and upload assignment files."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "read_brief",
                        "save_contract",
                        "voice_profile_read",
                        "voice_profile_save",
                        "voice_profile_clear",
                        "upload_file",
                    ],
                },
                "essay_id": {"type": "string"},
                "contract": {"type": "object"},
                "question": {"type": "string"},
                "genre": {"type": "string", "enum": ["essay", "report", "reflective_diary"]},
                "min_words": {"type": "integer"},
                "max_words": {"type": "integer"},
                "target_words": {"type": "integer"},
                "exclude_in_text_citations": {"type": "boolean"},
                "required_headings": {"type": "array", "items": {"type": "string"}},
                "rubric_criteria": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "criterion": {"type": "string"},
                            "weight_percent": {"type": "number"},
                            "weight": {"type": "number"},
                            "top_band_description": {"type": "string"},
                            "description": {"type": "string"},
                            "details": {"type": "string"},
                        },
                        "required": ["criterion"],
                        "additionalProperties": True,
                    },
                },
                "cover_fields": {"type": "array", "items": {"type": "string"}},
                "cover_field_values": {"type": "object"},
                "anonymous_marking": {"type": "boolean"},
                "registration_required": {"type": "boolean"},
                "gather_floor": {"type": "integer"},
                "profile": {"type": "object"},
                "sample_text": {"type": "string"},
                "preset": {"type": "string"},
                "mode": {"type": "string"},
                "save_global": {"type": "boolean"},
                "name": {"type": "string"},
                "source_path": {"type": "string"},
                "file_path": {"type": "string"},
                "module": {"type": "string"},
                "step": {"type": "string"},
                "create": {"type": "boolean"},
                "rollForward": {"type": "boolean"},
                "parent": {"type": "string"},
                "version": {"type": "string"},
                "start_stage": {"type": ["string", "integer"]},
                "reopen_archived_module": {"type": "boolean"},
                "stage_preview": {"type": "boolean"},
                "reading": {"type": "string"},
                "previewFingerprint": {"type": "string"},
                "db_path": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(),
    ),
    types.Tool(
        name="essay_research",
        title="Essay Research",
        description=(
            "Search academic catalogs, download remaining papers, check and open downloaded "
            "sources, summarize and critically review sources, save verified evidence, and "
            "save/lint the non-templated claim graph."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "search",
                        "download_remaining",
                        "check_pdfs",
                        "open_source",
                        "summarize",
                        "critical_review",
                        "save_evidence",
                        "save_claim_graph",
                        "approve_plan",
                        "lint_claim_graph",
                    ],
                },
                "essay_id": {"type": "string"},
                "query": {"type": "string"},
                "smallerQuestions": {"type": "array", "items": {"type": "string"}},
                "topic": {"type": "string"},
                "locator": {"type": "string"},
                "offset": {"type": "integer", "minimum": 0},
                "max_chars": {"type": "integer", "minimum": 1},
                "step": {"type": "string"},
                "stage_preview": {"type": "boolean"},
                "candidate_papers": {"type": "array"},
                "evidence": {"type": "object"},
                "records": {"type": "array"},
                "claim_graph": {"type": "object"},
                "thesis_or_purpose": {"type": "string"},
                "nodes": {"type": "array"},
                "previewFingerprint": {"type": "string"},
                "db_path": {"type": "string"},
            },
            "required": ["action", "essay_id"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(),
    ),
    types.Tool(
        name="essay_draft",
        title="Essay Draft",
        description=(
            "Create/import Micro Writing Sheets as live voice anchors, fetch 1-section drafting "
            "slices, stage/commit sections with unified gates, resolve previews, acknowledge "
            "word count, and run gate audits."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "writing_sheet_create",
                        "writing_sheet_import",
                        "writing_sheet_skip",
                        "next_section",
                        "commit_section",
                        "confirm_action",
                        "discard_action",
                        "acknowledge_word_count",
                        "gates",
                    ],
                },
                "essay_id": {"type": "string"},
                "section_id": {"type": "string"},
                "heading": {"type": "string"},
                "body_markdown": {"type": "string"},
                "actor": {"type": "string"},
                "heading_locked": {"type": "boolean"},
                "visuals": {"type": "array"},
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "reason": {"type": "string"},
                "stage_preview": {"type": "boolean"},
                "tx_id": {"type": "string"},
                "start_stage": {"type": ["string", "integer"]},
                "other_stage": {"type": ["string", "integer"]},
                "seed_notes": {
                    "type": "array",
                    "description": (
                        "Rough student writing-sheet points as plain strings or objects "
                        "({section_id/heading, text/note/bullet/notes/bullets/points})."
                    ),
                    "items": {
                        "type": ["string", "object"],
                        "properties": {
                            "note_id": {"type": "string"},
                            "section_id": {"type": "string"},
                            "heading": {"type": "string"},
                            "kind": {"type": "string"},
                            "raw_text": {"type": "string"},
                            "text": {"type": "string"},
                            "note": {"type": "string"},
                            "bullet": {"type": "string"},
                            "notes": {"type": ["string", "array"]},
                            "bullets": {"type": ["string", "array"]},
                            "points": {"type": ["string", "array"]},
                        },
                        "additionalProperties": True,
                    },
                },
                "markdown": {"type": "string"},
                "sections": {"type": "array"},
                "source_path": {"type": "string"},
                "word_target": {"type": ["integer", "string"]},
                "voice_hint": {"type": "string"},
                "copy_to_documents": {"type": "boolean"},
                "word_count_acknowledged": {"type": "boolean"},
                "step": {"type": "string"},
                "previewFingerprint": {"type": "string"},
                "db_path": {"type": "string"},
            },
            "required": ["action", "essay_id"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(),
    ),
    types.Tool(
        name="essay_compile",
        title="Essay Compile",
        description=(
            "Preview compile readiness or deterministically compile a reviewer-sealed draft into "
            "final Word deliverables, findings report, revision notes, and provenance record."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["preview", "approve_draft", "compile"]},
                "essay_id": {"type": "string"},
                "output_dir": {"type": "string"},
                "word_count_acknowledged": {"type": "boolean"},
                "copy_to_documents": {"type": "boolean"},
                "documents_dir": {"type": "string"},
                "stage_preview": {"type": "boolean"},
                "step": {"type": "string"},
                "db_path": {"type": "string"},
            },
            "required": ["action", "essay_id"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(),
    ),
    types.Tool(
        name="essay_system",
        title="Essay System",
        description=(
            "Zero-terminal maintenance in plain chat: check health, run setup, check or apply "
            "updates, create/list/restore backups, pack a privacy-scrubbed support zip, and copy "
            "finished Word deliverables to Documents."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "health",
                        "setup",
                        "update",
                        "backups",
                        "support_bundle",
                        "copy_to_documents",
                    ],
                },
                "essay_id": {"type": "string"},
                "mode": {"type": "string"},
                "step": {"type": "string"},
                "confirm": {"type": "boolean"},
                "force": {"type": "boolean"},
                "verify_signature": {"type": "boolean"},
                "snapshot": {"type": "string"},
                "output_path": {"type": "string"},
                "source_path": {"type": "string"},
                "documents_dir": {"type": "string"},
                "app_path": {"type": "string"},
                "kb1_path": {"type": "string"},
                "consensus_api_key": {"type": "string"},
                "unpaywall_email": {"type": "string"},
                "openalex_api_key": {"type": "string"},
                "db_path": {"type": "string"},
            },
            "required": ["action"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(),
    ),
)

REVIEWER_TOOL_SPECS: Final[tuple[types.Tool, ...]] = (
    types.Tool(
        name="essay_review",
        title="Essay Review (Isolated Reviewer)",
        description=(
            "Physically isolated independent review tool. Inspect a saved draft read-only and "
            "record a cryptographically sealed review verdict."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["inspect", "record_verdict"]},
                "essay_id": {"type": "string"},
                "passed": {"type": "boolean"},
                "rubric_rows": {
                    "type": "array",
                    "description": (
                        "Rubric criterion evaluations. Accepts standard rubric rows "
                        "(criterion, weight_percent, top_band_description) and/or reviewer "
                        "assessment fields (band, status, evidence, feedback)."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "criterion": {"type": "string"},
                            "weight_percent": {"type": "number"},
                            "weight": {"type": "number"},
                            "top_band_description": {"type": "string"},
                            "description": {"type": "string"},
                            "details": {"type": "string"},
                            "band": {"type": "string"},
                            "status": {"type": "string"},
                            "evidence": {"type": "string"},
                            "feedback": {"type": "string"},
                        },
                        "required": ["criterion"],
                        "additionalProperties": True,
                    },
                },
                "craft_findings": {
                    "type": "array",
                    "description": (
                        "Editorial and craft notes as plain-English strings or GateFinding objects "
                        "({code, severity, gate_group, message, section_id, sentence_id, excerpt, remediation})."
                    ),
                    "items": {
                        "type": ["string", "object"],
                        "properties": {
                            "code": {"type": "string"},
                            "severity": {"type": "string", "enum": ["blocker", "advisory"]},
                            "gate_group": {
                                "type": "string",
                                "enum": [
                                    "citation",
                                    "contract",
                                    "preservation",
                                    "stylometry",
                                    "claim_graph",
                                ],
                            },
                            "message": {"type": "string"},
                            "section_id": {"type": ["string", "null"]},
                            "sentence_id": {"type": ["string", "null"]},
                            "excerpt": {"type": "string"},
                            "remediation": {"type": "string"},
                        },
                        "additionalProperties": True,
                    },
                },
                "revision_tickets": {"type": "array"},
                "word_count_acknowledged": {"type": "boolean"},
                "db_path": {"type": "string"},
            },
            "required": ["action", "essay_id"],
            "additionalProperties": True,
        },
        output_schema=_base_output_schema(),
    ),
)


# ---------------------------------------------------------------------------
# Stateless Dispatchers & Low-Level MCP Server Builders
# ---------------------------------------------------------------------------


def dispatch_writer_tool(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Stateless dispatcher for the 6 writer tools (never exposes ``essay_review``)."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    action = str(args.get("action") or "")
    essay_id = _optional_str(args, "essay_id")

    if name == "essay_review":
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="reviewer-seat-required",
            summary=(
                "Independent review runs only on the separate reviewer connection so the draft "
                "cannot be changed during review."
            ),
            essay_id=essay_id,
        )

    try:
        if name == "essay_project":
            return _handle_project(args, client_capabilities=client_capabilities)
        if name == "essay_intake":
            return _handle_intake(args, client_capabilities=client_capabilities)
        if name == "essay_research":
            return _handle_research(args, client_capabilities=client_capabilities)
        if name == "essay_draft":
            return _handle_draft(args, client_capabilities=client_capabilities)
        if name == "essay_compile":
            return _handle_compile(args, client_capabilities=client_capabilities)
        if name == "essay_system":
            return _handle_system(args, client_capabilities=client_capabilities)
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="unknown-tool",
            summary="That tool is not available on the writer connection.",
            essay_id=essay_id,
        )
    except Exception as exc:
        code, message, next_step = _format_student_error(exc)
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )


async def _maybe_resolve_with_elicitation(
    result: types.CallToolResult,
    *,
    arguments: Mapping[str, Any] | None,
    client_capabilities: Mapping[str, Any] | None,
    session: Any | None,
    related_request_id: Any | None,
) -> types.CallToolResult:
    """Invoke live MCP Form Elicitation for staged previews when supported, with durable fallback."""
    if result.is_error or not isinstance(result.structured_content, Mapping):
        return result
    structured = dict(result.structured_content)
    data = structured.get("data")
    if not isinstance(data, Mapping) or data.get("staged") is not True:
        return result
    tx_id = data.get("tx_id")
    essay_id = structured.get("essay_id")
    if not isinstance(tx_id, str) or not tx_id.strip():
        return result
    if not isinstance(essay_id, str) or not essay_id.strip():
        return result

    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    tool_name = str(structured.get("tool") or "essay_draft")
    action_name = str(structured.get("action") or "confirm_action")

    raw_conf_meta = data.get("confirmation")
    raw_pending_meta = raw_conf_meta.get("pending") if isinstance(raw_conf_meta, Mapping) else None
    staged_action = (
        str(raw_pending_meta.get("action") or "") if isinstance(raw_pending_meta, Mapping) else ""
    )

    rf_pending = None
    if staged_action in ROLL_FORWARD_STAGED_ACTIONS:
        try:
            rf_pending = load_roll_forward_action(tx_id)
        except Exception as exc:
            code, message, next_step = _format_student_error(exc)
            return _make_result(
                tool=tool_name,
                action=action_name,
                ok=False,
                error_code=code,
                summary=message,
                next_step=next_step,
                essay_id=essay_id,
            )
    if rf_pending is not None and str(rf_pending.payload.get("parent_id") or "") == essay_id:
        outcome = await attempt_form_elicitation(
            rf_pending,
            session=session,
            client_capabilities=client_capabilities,
            related_request_id=related_request_id,
        )
        if outcome.decision is None:
            updated_data = dict(data)
            raw_conf = updated_data.get("confirmation")
            if isinstance(raw_conf, Mapping):
                conf = dict(raw_conf)
                conf["mode"] = "chat_fallback"
                if outcome.fallback_reason:
                    conf["fallback_reason"] = outcome.fallback_reason
                updated_data["confirmation"] = conf
            return _make_result(
                tool=tool_name,
                action=action_name,
                ok=True,
                summary=str(structured.get("summary") or f"Preview ready: {rf_pending.summary}."),
                essay_id=essay_id,
                phase=structured.get("phase") if isinstance(structured.get("phase"), str) else None,
                data=updated_data,
            )

        override_stage: int | None = None
        if outcome.decision == "confirm" and outcome.other_stage:
            try:
                override_stage = parse_roll_forward_stage(outcome.other_stage)
            except RollForwardStageError as exc:
                delete_roll_forward_action(tx_id)
                return _roll_forward_stage_refusal(tool_name, action_name, essay_id, exc)

        ro_parent = SequenceStore.open_readonly(essay_id)
        parent_ms = ro_parent.load_latest_manuscript() if ro_parent.exists() else None
        current_ir = parent_ms.ir_sha256 if parent_ms is not None else ""

        try:
            rf_resolution = resolve_roll_forward_action(
                tx_id,
                expected_parent_id=essay_id,
                current_ir_sha256=current_ir,
                decision=outcome.decision,
                on_confirm=lambda payload: _execute_roll_forward_payload(
                    payload,
                    override_stage=override_stage,
                ),
            )
        except RollForwardStageError as exc:
            delete_roll_forward_action(tx_id)
            return _roll_forward_stage_refusal(tool_name, action_name, essay_id, exc)
        except Exception as exc:
            delete_roll_forward_action(tx_id)
            code, message, next_step = _format_student_error(exc)
            return _make_result(
                tool=tool_name,
                action=action_name,
                ok=False,
                error_code=code,
                summary=message,
                next_step=next_step,
                essay_id=essay_id,
            )

        ok = rf_resolution.status in {"confirmed", "discarded"}
        res_data_rf: dict[str, Any] = {
            "staged": False,
            "elicitation_resolved": True,
            "decision": outcome.decision,
            "resolution": rf_resolution.to_dict(),
        }
        if outcome.other_stage:
            res_data_rf["other_stage"] = outcome.other_stage
        res_payload = rf_resolution.result if isinstance(rf_resolution.result, Mapping) else {}
        rolled = res_payload.get("roll_forward")
        reopened = bool(res_payload.get("reopened_module", False))
        if rf_resolution.status == "confirmed" and isinstance(rolled, Mapping):
            res_data_rf["roll_forward"] = dict(rolled)
            res_data_rf["result"] = dict(rolled)
            res_data_rf["reopened_module"] = reopened
            return _make_result(
                tool=tool_name,
                action=action_name,
                ok=True,
                summary=_format_roll_forward_summary(rolled, reopened_module=reopened),
                essay_id=str(rolled["essay_id"]),
                phase=str(rolled["phase"]),
                data=res_data_rf,
            )

        res_data_rf["cancelled"] = rf_resolution.status == "discarded"
        return _make_result(
            tool=tool_name,
            action=action_name,
            ok=ok,
            error_code=None if ok else f"tx-{rf_resolution.status}",
            summary=rf_resolution.message,
            essay_id=essay_id,
            phase=compute_phase(ro_parent).value if ro_parent.exists() else None,
            data=res_data_rf,
        )

    store = _store_for(essay_id, args)
    pending = store.load_pending_tx(tx_id)
    if pending is None:
        return result

    outcome = await attempt_form_elicitation(
        pending,
        session=session,
        client_capabilities=client_capabilities,
        related_request_id=related_request_id,
    )

    if outcome.decision is None:
        # Clean durable fallback: keep pending_tx in sequence.db and advertise chat_fallback.
        updated_data = dict(data)
        raw_conf = updated_data.get("confirmation")
        if isinstance(raw_conf, Mapping):
            conf = dict(raw_conf)
            conf["mode"] = "chat_fallback"
            if outcome.fallback_reason:
                conf["fallback_reason"] = outcome.fallback_reason
            updated_data["confirmation"] = conf
        return _make_result(
            tool=tool_name,
            action=action_name,
            ok=True,
            summary=str(structured.get("summary") or f"Preview ready: {pending.summary}."),
            essay_id=essay_id,
            phase=structured.get("phase") if isinstance(structured.get("phase"), str) else None,
            data=updated_data,
        )

    def _on_confirm(payload: dict[str, Any]) -> dict[str, Any]:
        effective_payload: Mapping[str, Any] = payload
        if (
            pending.action == "writing_sheet_skip"
            and outcome.note
            and not str(payload.get("reason") or "").strip()
        ):
            effective_payload = {**payload, "reason": outcome.note}
        return _execute_confirmed_payload(store, effective_payload, tx_id=tx_id)

    try:
        resolution = resolve_pending_action(
            store,
            tx_id,
            decision=outcome.decision,
            on_confirm=_on_confirm,
        )
    except Exception as exc:
        code, message, next_step = _format_student_error(exc)
        return _make_result(
            tool=tool_name,
            action=action_name,
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )

    ok = resolution.status in {"confirmed", "discarded"}
    res_data: dict[str, Any] = {
        "staged": False,
        "elicitation_resolved": True,
        "decision": outcome.decision,
        "resolution": resolution.to_dict(),
    }
    if outcome.note:
        res_data["student_note"] = outcome.note
    if isinstance(resolution.result, Mapping):
        for k in (
            "plan_approved",
            "plan_approved_sha256",
            "recommended_sheet_points",
            "writing_sheet_status",
            "ready",
            "student_approved",
            "draft_approved_for_compile",
            "ir_sha256",
        ):
            if k in resolution.result:
                res_data[k] = resolution.result[k]
    elif outcome.decision == "discard":
        if pending.action == "approve_plan":
            res_data["plan_approved"] = store.is_plan_approved()
        elif pending.action == "writing_sheet_skip":
            res_data["writing_sheet_status"] = store.get_writing_sheet_status()
        elif pending.action == "approve_draft":
            latest = store.load_latest_manuscript()
            approved = latest is not None and store.is_draft_approved_for_compile(latest.ir_sha256)
            res_data["student_approved"] = approved
            res_data["draft_approved_for_compile"] = approved
            res_data["ready"] = False

    wc_ack = args.get("word_count_acknowledged")
    wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None
    return _make_result(
        tool=tool_name,
        action=action_name,
        ok=ok,
        error_code=None if ok else f"tx-{resolution.status}",
        summary=resolution.message,
        essay_id=essay_id,
        phase=compute_phase(store, word_count_acknowledged=wc_ack_opt).value
        if store.exists()
        else None,
        data=res_data,
    )


async def dispatch_writer_tool_async(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    session: Any | None = None,
    related_request_id: Any | None = None,
) -> types.CallToolResult:
    """Async writer dispatcher supporting live MCP Form Elicitation with durable fallback."""
    result = dispatch_writer_tool(
        name,
        arguments,
        client_capabilities=client_capabilities,
    )
    return await _maybe_resolve_with_elicitation(
        result,
        arguments=arguments,
        client_capabilities=client_capabilities,
        session=session,
        related_request_id=related_request_id,
    )


def dispatch_reviewer_tool(
    name: str,
    arguments: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    """Stateless dispatcher for the physically isolated reviewer seat (ONLY ``essay_review``)."""
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    action = str(args.get("action") or "")
    essay_id = _optional_str(args, "essay_id")

    if name != "essay_review":
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="writer-seat-only",
            summary=(
                "The independent reviewer seat only inspects drafts and records review verdicts. "
                "Switch back to the writer seat for editing or compiling."
            ),
            essay_id=essay_id,
        )

    try:
        return _handle_review(args)
    except Exception as exc:
        code, message, next_step = _format_student_error(exc)
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )


def _extract_request_capabilities(ctx: Any) -> Mapping[str, Any] | None:
    meta = getattr(ctx, "meta", None)
    if isinstance(meta, Mapping) and isinstance(meta.get("capabilities"), Mapping):
        return {"_meta": meta}
    session = getattr(ctx, "session", None)
    client_params = getattr(session, "client_params", None)
    caps = getattr(client_params, "capabilities", None)
    if caps is None:
        return None
    if hasattr(caps, "model_dump"):
        dumped = caps.model_dump(by_alias=True, exclude_none=True)
        if isinstance(dumped, Mapping):
            return dumped
    return caps if isinstance(caps, Mapping) else None


def build_vnext_writer_server() -> Server[Any]:
    """Build the stateless 6-tool vNext MCP writer server."""

    async def _on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(WRITER_TOOL_SPECS))

    async def _on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        caps = _extract_request_capabilities(ctx)
        session = getattr(ctx, "session", None)
        request_id = getattr(ctx, "request_id", None)
        return await dispatch_writer_tool_async(
            params.name,
            params.arguments,
            client_capabilities=caps,
            session=session,
            related_request_id=request_id,
        )

    return Server(
        name="essay-writer",
        version=__version__,
        title="Essay Writer",
        instructions=vnext_instructions(),
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )


def build_vnext_reviewer_server() -> Server[Any]:
    """Build the stateless 1-tool physically isolated vNext MCP reviewer server."""

    async def _on_list_tools(
        _ctx: Any, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(REVIEWER_TOOL_SPECS))

    async def _on_call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        return dispatch_reviewer_tool(params.name, params.arguments)

    return Server(
        name="essay-reviewer",
        version=__version__,
        title="Essay Reviewer",
        instructions=vnext_reviewer_instructions(),
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )


async def _serve_stdio(server: Server[Any]) -> None:
    async with mcp_stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def run_vnext_writer_stdio() -> None:
    """Run the 6-tool vNext writer server over stdio."""
    anyio.run(_serve_stdio, build_vnext_writer_server())


def run_vnext_reviewer_stdio() -> None:
    """Run the 1-tool physically isolated vNext reviewer server over stdio."""
    anyio.run(_serve_stdio, build_vnext_reviewer_server())
