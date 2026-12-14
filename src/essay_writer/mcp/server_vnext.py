"""Clean 7-tool vNext MCP surface (6 Writer + 1 Physically Isolated Reviewer).

Designed for dual-era MCP ``2025-11-25`` + ``2026-07-28`` using stateless per-request
handlers, valid JSON Schema ``outputSchema`` on every tool, dual ``structuredContent``
+ plain-English student ``content`` replies, and zero deprecated host-sampling or
roots primitives.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

import anyio
import mcp.server.stdio as mcp_stdio
from mcp import types
from mcp.server.lowlevel import Server

from essay_writer import __version__
from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import redaction
from essay_writer.diagnostics.health import essay_health
from essay_writer.diagnostics.pack_backup import essay_pack_restore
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
    load_verified_source_texts,
    verify_and_open_evidence,
)
from essay_writer.engine.fsm import (
    HostSliceExecutor,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    resume_status,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.install.first_run_mac import copy_deliverable_to_mac
from essay_writer.install.setup import essay_setup
from essay_writer.install.update import apply_update, check_update
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    resolve_pending_action,
    stage_pending_action,
)
from essay_writer.prompt_loader import raw as load_prompt_raw
from essay_writer.research.downloads import essay_download_leftovers
from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.research.search import essay_dig
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    migrate_legacy_sequence,
)
from essay_writer.word.writing_sheet import (
    WRITING_SHEET_OUTLINE_NAME,
    essay_writing_sheet,
    extract_student_seed_notes,
)
from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.intake import essay_intake as legacy_essay_intake
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    module_code,
    sequence_dir,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.projects import (
    essay_project_archive,
    essay_project_delete,
    essay_project_unarchive,
    essay_projects,
    essay_sequence_new,
)
from essay_writer.workspace.sequence_handoff import essay_handoff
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


def sanitize_student_text(text: str) -> str:
    """Guarantee calm, plain-English student prose free of tracebacks, hashes, and jargon."""
    if not isinstance(text, str) or not text.strip():
        return "Done."
    cleaned = _TRACEBACK_RE.sub("", text).strip()
    cleaned = _SQLITE_ERR_RE.sub("storage issue", cleaned)
    cleaned = _SHA256_HEX_RE.sub("the current draft version", cleaned)
    for pattern, replacement in _JARGON_SUBS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = " ".join(cleaned.splitlines()).strip() if "\n\n\n" in cleaned else cleaned.strip()
    return cleaned or "Done."


def _format_student_error(exc: BaseException) -> tuple[str, str]:
    """Map internal exceptions to calm plain-English student messages and stable error codes."""
    if isinstance(exc, CompileError):
        return exc.code, sanitize_student_text(exc.message)
    if isinstance(exc, RepoSaveRefused):
        return (
            "repo-write-refused",
            "Files cannot be saved inside the application folder. Please use your normal essay folder.",
        )
    if isinstance(exc, FileNotFoundError):
        return (
            "not-found",
            "That essay or file could not be found yet. Check the essay name or create it first.",
        )
    exc_mod = type(exc).__module__ or ""
    exc_name = type(exc).__name__
    if exc_mod.startswith("sqlite3") or "sqlite" in exc_name.lower():
        return (
            "storage-error",
            "Your essay record could not be updated right now. Please try again, or ask me to pack a support zip.",
        )
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        msg = sanitize_student_text(str(exc))
        if not msg or msg == "Done.":
            msg = "Some required details were missing or formatted unexpectedly. Please check and try again."
        return "invalid-input", msg
    if isinstance(exc, OSError):
        if "symlink" in str(exc).lower():
            return (
                "symlink-refused",
                "For safety, linked folders or shortcuts cannot be used here. Choose a regular folder instead.",
            )
        return (
            "io-error",
            "A file could not be read or saved right now. Please check folder permissions and try again.",
        )
    return (
        "unexpected-error",
        "Something unexpected happened on that step. Please try again, or ask me to pack a support zip.",
    )


def _base_output_schema(extra_properties: Mapping[str, Any] | None = None) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "ok": {"type": "boolean"},
        "tool": {"type": "string"},
        "action": {"type": "string"},
        "summary": {"type": "string"},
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


def _make_result(
    *,
    tool: str,
    action: str,
    ok: bool,
    summary: str,
    essay_id: str | None = None,
    phase: str | None = None,
    error_code: str | None = None,
    data: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    student_text = sanitize_student_text(summary)
    structured: dict[str, Any] = {
        "ok": ok,
        "tool": tool,
        "action": action,
        "summary": student_text,
        "error_code": error_code,
        "essay_id": essay_id,
        "phase": phase,
        "data": dict(data) if data is not None else {},
    }
    if extra:
        for key, value in extra.items():
            structured[key] = value
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=student_text)],
        structured_content=structured,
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


def _coerce_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _legacy_summary(result: Mapping[str, Any], fallback_ok: str, fallback_err: str) -> str:
    for key in ("next", "reason", "message", "summary"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return fallback_ok if result.get("ok") is True else fallback_err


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


# ---------------------------------------------------------------------------
# Tool 1: essay_project
# ---------------------------------------------------------------------------


def _handle_project(args: Mapping[str, Any]) -> types.CallToolResult:
    action = _require_str(args, "action")
    essay_id = _optional_str(args, "essay_id")

    if action == "list":
        view = _optional_str(args, "view") or "continue"
        module = _optional_str(args, "module")
        res = essay_projects(view=view, module=module)
        ok = res.get("ok") is True
        summary = _legacy_summary(res, "Listed your essay projects.", "Could not list projects.")
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=summary,
            essay_id=essay_id,
            data={"result": res},
            extra={"projects": res.get("projects", [])},
        )

    if action == "create":
        module = _require_str(args, "module", "a module code (for example URB7010)")
        direct = _coerce_bool(args.get("direct"), default=False)
        if direct:
            number = args.get("number")
            seq_num = int(number) if isinstance(number, int) and number >= 1 else 1
            seq_id = f"{module}-{seq_num}"
            folder = sequence_dir(module, seq_num)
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
                data={"essay_id": seq_id, "folder": str(folder)},
            )
        res = essay_sequence_new(
            module=module,
            step=_optional_str(args, "step") or "preview",
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        created_id = _optional_str(res, "essay_id") or _optional_str(res, "version_id")
        if ok and res.get("wrote") is True and created_id:
            _store_for(created_id, args).initialize()
        summary = _legacy_summary(
            res,
            f"Prepared new essay under {module}.",
            "Could not create that essay.",
        )
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=summary,
            essay_id=created_id,
            data={"result": res},
        )

    if action == "resume":
        seq_id = _require_str(args, "essay_id", "an essay ID")
        store = _store_for(seq_id, args)
        if not store.exists():
            migrate_legacy_sequence(seq_id, db_path=_optional_db_path(args))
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
            },
        )

    if action == "clone":
        module = _require_str(args, "module", "a module code")
        res = essay_sequence_new(
            module=module,
            step=_optional_str(args, "step") or "preview",
            parent=_optional_str(args, "parent"),
            start_stage=_optional_str(args, "start_stage"),
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Prepared a new copy of your essay.", "Could not clone that essay."
            ),
            essay_id=_optional_str(res, "essay_id") or essay_id,
            data={"result": res},
        )

    if action == "archive":
        module = _require_str(args, "module", "a module code")
        res = essay_project_archive(module=module, step=_optional_str(args, "step") or "preview")
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=_legacy_summary(res, f"Archived {module}.", f"Could not archive {module}."),
            data={"result": res},
        )

    if action == "unarchive":
        module = _require_str(args, "module", "a module code")
        res = essay_project_unarchive(module=module, step=_optional_str(args, "step") or "preview")
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, f"Restored {module} from archive.", f"Could not restore {module}."
            ),
            data={"result": res},
        )

    if action == "delete":
        module = _require_str(args, "module", "a module code")
        local_paths = args.get("localPaths")
        res = essay_project_delete(
            module=module,
            step=_optional_str(args, "step") or "preview",
            where=_optional_str(args, "where"),
            localPaths=local_paths if isinstance(local_paths, (list, str)) else None,
            version=_optional_str(args, "version"),
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=_legacy_summary(res, "Updated delete request.", "Could not delete that item."),
            data={"result": res},
        )

    if action in {"export", "import"}:
        res = essay_handoff(
            action=action,
            step=_optional_str(args, "step") or "preview",
            essay_id=essay_id,
            archive_path=_optional_str(args, "archive_path"),
        )
        ok = res.get("ok") is True
        fallback = "Prepared essay export." if action == "export" else "Prepared essay import."
        return _make_result(
            tool="essay_project",
            action=action,
            ok=ok,
            summary=_legacy_summary(res, fallback, f"Could not {action} that essay."),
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


def _build_contract_from_args(args: Mapping[str, Any]) -> AssignmentContract:
    raw_contract = args.get("contract")
    if isinstance(raw_contract, Mapping):
        return AssignmentContract.from_dict(raw_contract)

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

    raw_cover = args.get("cover_fields") or ()
    cover_fields = tuple(str(f).strip() for f in raw_cover if isinstance(f, str) and f.strip())

    raw_cover_values = args.get("cover_field_values") or args.get("field_values") or ()
    cover_field_values: tuple[tuple[str, str], ...] = ()
    if isinstance(raw_cover_values, Mapping):
        cover_field_values = tuple(
            sorted(
                (str(k).strip(), str(v).strip())
                for k, v in raw_cover_values.items()
                if isinstance(k, str) and k.strip() and isinstance(v, str)
            )
        )

    raw_rubric = args.get("rubric_criteria") or ()
    rubric_rows: list[RubricRow] = []
    if isinstance(raw_rubric, Sequence) and not isinstance(raw_rubric, (str, bytes)):
        for item in raw_rubric:
            if isinstance(item, Mapping):
                rubric_rows.append(RubricRow.from_dict(item))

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
        cover_spec=CoverSpec(
            required_fields=cover_fields,
            registration_required=_coerce_bool(args.get("registration_required"), default=False),
            layout_justified=_coerce_bool(args.get("layout_justified"), default=False),
            anonymous_marking=_coerce_bool(args.get("anonymous_marking"), default=False),
            field_values=cover_field_values,
        ),
        required_headings=required_headings,
        rubric_criteria=tuple(rubric_rows),
        gather_floor=gather_floor,
    )


def _handle_intake(args: Mapping[str, Any]) -> types.CallToolResult:
    action = _require_str(args, "action")
    essay_id = _optional_str(args, "essay_id")

    if action == "read_brief":
        seq_id = _require_str(args, "essay_id", "an essay ID")
        files_res = essay_originals(essay_id=seq_id, action="list")
        store = _store_for(seq_id, args, read_only=True)
        saved_contract = store.load_contract() if store.exists() else None
        phase = compute_phase(store).value if store.exists() else "INGEST_CONTRACT"
        if saved_contract is not None:
            summary = (
                f"Found your saved assignment summary for {seq_id} "
                f"({saved_contract.word_band.target_words} target words)."
            )
        else:
            raw_files = files_res.get("files") if isinstance(files_res, Mapping) else None
            file_count = len(raw_files) if isinstance(raw_files, Sequence) else 0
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
        res = essay_voice_profile(
            action="clear",
            step=_optional_str(args, "step") or "preview",
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res,
                "Updated your writing voice profile.",
                "Could not clear the writing voice profile.",
            ),
            essay_id=essay_id,
            data={"result": res},
        )

    if action == "upload_file":
        name = _require_str(args, "name", "the file name to add")
        res = legacy_essay_intake(
            name=name,
            step=_optional_str(args, "step") or "preview",
            module=_optional_str(args, "module"),
            create=_coerce_bool(args.get("create"), default=False),
            rollForward=_coerce_bool(args.get("rollForward"), default=False),
            reading=_optional_str(args, "reading"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_intake",
            action=action,
            ok=ok,
            summary=_legacy_summary(res, f"Processed file {name}.", f"Could not add {name}."),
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


def _build_evidence_from_args(args: Mapping[str, Any]) -> EvidenceCatalog:
    raw_ev = args.get("evidence")
    if isinstance(raw_ev, Mapping):
        return EvidenceCatalog.from_dict(raw_ev)
    raw_records = args.get("records")
    if not isinstance(raw_records, Sequence) or isinstance(raw_records, (str, bytes)):
        raise ValueError("Please provide a list of verified source records.")
    records = tuple(
        EvidenceRecord.from_dict(item) for item in raw_records if isinstance(item, Mapping)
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


def _handle_research(args: Mapping[str, Any]) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")

    if action == "search":
        query = _require_str(args, "query", "a search query")
        smaller = args.get("smallerQuestions")
        res = essay_dig(
            essay_id=seq_id,
            query=query,
            step=_optional_str(args, "step") or "preview",
            previewFingerprint=_optional_str(args, "previewFingerprint"),
            smallerQuestions=smaller if isinstance(smaller, list) else None,
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, f"Ran source search for {seq_id}.", "Could not run the source search."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "download_remaining":
        res = essay_download_leftovers(
            essay_id=seq_id,
            step=_optional_str(args, "step") or "preview",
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
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "summarize":
        res = essay_research_summary(
            essay_id=seq_id,
            topic=_optional_str(args, "topic"),
            step=_optional_str(args, "step") or "preview",
            sources=args.get("sources") if isinstance(args.get("sources"), list) else None,
            claims=args.get("claims") if isinstance(args.get("claims"), list) else None,
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Prepared your source summary.", "Could not summarize sources."
            ),
            essay_id=seq_id,
            data={"result": res},
        )

    if action == "critical_review":
        res = essay_research_full(
            essay_id=seq_id,
            topic=_optional_str(args, "topic"),
            step=_optional_str(args, "step") or "preview",
            sources=args.get("sources") if isinstance(args.get("sources"), list) else None,
            claims=args.get("claims") if isinstance(args.get("claims"), list) else None,
            reviews=args.get("reviews") if isinstance(args.get("reviews"), list) else None,
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_research",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Prepared your critical review pack.", "Could not build critical reviews."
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
                "structure tip(s) to make sections less repetitive before drafting."
            )
        else:
            summary = (
                f"Saved your argument plan ({len(graph.nodes)} claims) for {seq_id}. "
                "Ready for the Micro Writing Sheet or section-by-section drafting."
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
            "Choose a research action: search, download_remaining, check_pdfs, summarize, "
            "critical_review, save_evidence, save_claim_graph, or lint_claim_graph."
        ),
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool 4: essay_draft
# ---------------------------------------------------------------------------


def _parse_seed_notes_from_args(args: Mapping[str, Any]) -> tuple[StudentSeedNote, ...]:
    raw_notes = args.get("seed_notes")
    if isinstance(raw_notes, Sequence) and not isinstance(raw_notes, (str, bytes)):
        parsed: list[StudentSeedNote] = []
        for idx, item in enumerate(raw_notes, start=1):
            if not isinstance(item, Mapping):
                continue
            if {"note_id", "section_id", "kind", "raw_text"} <= set(item.keys()):
                parsed.append(StudentSeedNote.from_dict(item))
            else:
                text = str(item.get("raw_text") or item.get("text") or "").strip()
                if not text:
                    continue
                sec_id = str(item.get("section_id") or f"sec-{idx}").strip()
                kind = classify_student_seed(text)
                anchors = extract_citation_anchors(text)
                cids = tuple(dict.fromkeys(a.source_id for a in anchors))
                parsed.append(
                    StudentSeedNote(
                        note_id=str(item.get("note_id") or f"{sec_id}.note-{idx}"),
                        section_id=sec_id,
                        kind=kind,
                        raw_text=text,
                        citation_ids=cids,
                    )
                )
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


def _execute_confirmed_draft_payload(
    store: SequenceStore,
    payload: Mapping[str, Any],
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
    raise ValueError(f"Unsupported staged action payload kind: {kind!r}")


def _handle_draft(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")
    store = _store_for(seq_id, args)

    if action == "writing_sheet_create":
        contract = store.load_contract() if store.exists() else None
        word_target = args.get("word_target")
        if word_target is None and contract is not None:
            word_target = contract.word_band.target_words
        rec_points = (
            recommended_writing_sheet_points(int(word_target))
            if isinstance(word_target, int) and word_target > 0
            else None
        )
        res = essay_writing_sheet(
            essay_id=seq_id,
            action="create",
            step=_optional_str(args, "step") or "preview",
            title=_optional_str(args, "title")
            or (contract.question if contract is not None else None),
            sections=args.get("sections") if isinstance(args.get("sections"), list) else None,
            word_target=word_target if isinstance(word_target, (int, str)) else None,
            voice_hint=_optional_str(args, "voice_hint"),
            previewFingerprint=_optional_str(args, "previewFingerprint"),
        )
        ok = res.get("ok") is True
        point_note = (
            f" Aim for about {rec_points} quick rough points." if rec_points is not None else ""
        )
        summary = _legacy_summary(
            res,
            f"Prepared your 1-page Micro Writing Sheet.{point_note}",
            "Could not create the writing sheet.",
        )
        return _make_result(
            tool="essay_draft",
            action=action,
            ok=ok,
            summary=summary,
            essay_id=seq_id,
            phase=compute_phase(store).value if store.exists() else None,
            data={"result": res, "recommended_points": rec_points},
        )

    if action == "writing_sheet_import":
        notes = _parse_seed_notes_from_args(args)
        legacy_res: dict[str, Any] | None = None
        if not notes:
            legacy_res = essay_writing_sheet(
                essay_id=seq_id,
                action="import",
                step=_optional_str(args, "step") or "save",
                source_path=_optional_str(args, "source_path"),
                previewFingerprint=_optional_str(args, "previewFingerprint"),
            )
            if legacy_res.get("ok") is not True:
                return _make_result(
                    tool="essay_draft",
                    action=action,
                    ok=False,
                    error_code="writing-sheet-import-failed",
                    summary=_legacy_summary(
                        legacy_res,
                        "Imported your writing sheet.",
                        "Could not read notes from that writing sheet.",
                    ),
                    essay_id=seq_id,
                    data={"result": legacy_res},
                )
            if legacy_res.get("wrote") is not True:
                return _make_result(
                    tool="essay_draft",
                    action=action,
                    ok=True,
                    summary=_legacy_summary(
                        legacy_res,
                        "Prepared your writing sheet import preview.",
                        "Could not preview that writing sheet.",
                    ),
                    essay_id=seq_id,
                    phase=compute_phase(store).value if store.exists() else None,
                    data={"result": legacy_res},
                )
            if _optional_db_path(args) is None and store.exists():
                loaded_profile = store.load_profile()
                loaded_ms = store.load_latest_manuscript()
                if loaded_profile is not None and loaded_ms is not None and loaded_ms.seed_notes:
                    return _make_result(
                        tool="essay_draft",
                        action=action,
                        ok=True,
                        summary=(
                            f"Imported {len(loaded_ms.seed_notes)} writing-sheet point(s) as your live voice anchor. "
                            "We will keep your wording natural and match this tone across the rest of the essay."
                        ),
                        essay_id=seq_id,
                        phase=compute_phase(store).value,
                        data={
                            "imported_count": len(loaded_ms.seed_notes),
                            "stylometric_profile": loaded_profile.to_dict(),
                            "manuscript_revision": loaded_ms.revision,
                            "ir_sha256": loaded_ms.ir_sha256,
                            "legacy_result": legacy_res,
                        },
                    )
            outline_file = work_dir(seq_id) / "student-outline" / WRITING_SHEET_OUTLINE_NAME
            if outline_file.is_file() and not outline_file.is_symlink():
                notes = extract_student_seed_notes(outline_file.read_text(encoding="utf-8"))
            if not notes:
                notes = extract_student_seed_notes(legacy_res)
            if not notes and isinstance(legacy_res.get("outline"), str):
                notes = extract_student_seed_notes(str(legacy_res["outline"]))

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
                "stylometric_profile": profile.to_dict(),
                "manuscript_revision": saved_ms.revision,
                "ir_sha256": saved_ms.ir_sha256,
                "legacy_result": legacy_res,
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
                f"Saved '{heading}' (body: {commit_res.gate_report.word_count} words). "
                f"{blockers_n} required check(s) need fixing before review."
            )
        elif highlights_n > 0:
            summary = (
                f"Saved '{heading}' (body: {commit_res.gate_report.word_count} words). "
                f"All required checks passed, with {highlights_n} optional polish suggestion(s)."
            )
        else:
            summary = (
                f"Saved '{heading}' (body: {commit_res.gate_report.word_count} words). "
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
            on_confirm=lambda payload: _execute_confirmed_draft_payload(store, payload),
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
            "next_section, commit_section, confirm_action, discard_action, "
            "acknowledge_word_count, or gates."
        ),
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool 5: essay_compile
# ---------------------------------------------------------------------------


def _handle_compile(args: Mapping[str, Any]) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")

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
                data={"ready": False, "review_passed": False, "blockers": []},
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
        ready = gate_report.passed and review_passed
        if ready:
            summary = (
                f"Your essay ({gate_report.word_count} words) passed all required checks and "
                "independent review. Ready to compile the final Word files."
            )
        elif not gate_report.passed:
            summary = (
                f"Not ready to compile yet: {len(gate_report.blockers)} required check(s) "
                "must be fixed first."
            )
        else:
            summary = (
                "All automated checks passed, but independent review has not sealed the current "
                "draft yet. Run independent review before compiling."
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
                "review_passed": review_passed,
                "ir_sha256": manuscript.ir_sha256,
                "word_count": gate_report.word_count,
                "blockers": [b.to_dict() for b in gate_report.blockers],
                "advisories": [a.to_dict() for a in gate_report.advisories],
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
            },
        )

    return _make_result(
        tool="essay_compile",
        action=action,
        ok=False,
        error_code="unknown-action",
        summary="Choose a compile action: preview or compile.",
        essay_id=seq_id,
    )


# ---------------------------------------------------------------------------
# Tool 6: essay_system (Zero-terminal student maintenance)
# ---------------------------------------------------------------------------


def _handle_system(args: Mapping[str, Any]) -> types.CallToolResult:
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
            essay_id=essay_id,
            data={"health": res},
        )

    if action == "setup":
        res = essay_setup(
            install_grokbuild=_coerce_bool(args.get("install_grokbuild"), default=False),
            app_path=_optional_str(args, "app_path"),
            kb1_path=_optional_str(args, "kb1_path"),
            step=_optional_str(args, "step") or "preview",
            consensus_api_key=_optional_str(args, "consensus_api_key"),
            unpaywall_email=_optional_str(args, "unpaywall_email"),
            openalex_api_key=_optional_str(args, "openalex_api_key"),
            acknowledge_skipped_searches=_coerce_bool(
                args.get("acknowledge_skipped_searches"), default=False
            ),
            consensus_plan=_optional_str(args, "consensus_plan"),
        )
        ok = res.get("ok") is True
        return _make_result(
            tool="essay_system",
            action=action,
            ok=ok,
            summary=_legacy_summary(
                res, "Checked your Essay Writer setup.", "Could not update setup right now."
            ),
            data={"setup": res},
        )

    if action == "update":
        mode = _optional_str(args, "mode") or "check"
        if mode == "check":
            res = check_update()
            ok = res.get("ok") is True
            if ok and res.get("update_available") is True:
                latest = res.get("latest") or "a newer version"
                summary = f"Update available: {latest}. Ask me to apply the update whenever you are ready."
            elif ok:
                summary = f"You are already on the latest version ({__version__})."
            else:
                summary = "Could not check for updates right now. Check your internet connection and try again."
            return _make_result(
                tool="essay_system",
                action=action,
                ok=ok,
                summary=summary,
                data={"update": res},
            )
        if mode == "apply":
            if not _coerce_bool(args.get("confirm"), default=False):
                preview = check_update()
                return _make_result(
                    tool="essay_system",
                    action=action,
                    ok=True,
                    summary=(
                        "Ready to install the update. Confirm explicitly to apply it "
                        "(your saved essays and settings stay untouched)."
                    ),
                    data={"needs_confirmation": True, "check": preview},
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
        mode = _optional_str(args, "mode") or "list"
        if mode == "list":
            res = essay_pack_restore(essay_id=seq_id, snapshot=None, step="preview")
            ok = res.get("ok") is True
            snaps = res.get("snapshots") if isinstance(res.get("snapshots"), list) else []
            summary = (
                f"Found {len(snaps)} saved backup snapshot(s) for {seq_id}."
                if ok and snaps
                else (
                    f"No backup snapshots are saved yet for {seq_id}."
                    if ok
                    else _legacy_summary(res, "", "Could not check backups.")
                )
            )
            return _make_result(
                tool="essay_system",
                action=action,
                ok=ok,
                summary=summary,
                essay_id=seq_id,
                data={"result": res, "snapshots": snaps},
            )
        if mode == "restore":
            snapshot_id = _require_str(args, "snapshot", "the backup snapshot name to restore")
            res = essay_pack_restore(
                essay_id=seq_id,
                snapshot=snapshot_id,
                step=_optional_str(args, "step") or "preview",
            )
            ok = res.get("ok") is True
            return _make_result(
                tool="essay_system",
                action=action,
                ok=ok,
                summary=_legacy_summary(
                    res,
                    f"Processed backup restore for {seq_id}.",
                    "Could not restore that backup snapshot.",
                ),
                essay_id=seq_id,
                data={"result": res},
            )
        return _make_result(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="invalid-mode",
            summary="Choose backups mode 'list' or 'restore'.",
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


def _handle_review(args: Mapping[str, Any]) -> types.CallToolResult:
    action = _require_str(args, "action")
    seq_id = _require_str(args, "essay_id", "an essay ID")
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
            data={"review_context": ctx.to_dict()},
        )

    if action == "record_verdict":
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

        raw_rubric = args.get("rubric_rows") or ()
        rubric_rows = tuple(
            RubricRow.from_dict(item) for item in raw_rubric if isinstance(item, Mapping)
        )
        raw_findings = args.get("craft_findings") or ()
        extra_findings = tuple(
            GateFinding.from_dict(item) for item in raw_findings if isinstance(item, Mapping)
        )
        raw_tickets = args.get("revision_tickets") or ()
        revision_tickets = tuple(
            RevisionTicket.from_dict(item) for item in raw_tickets if isinstance(item, Mapping)
        )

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
                "start_stage": {"type": "string"},
                "where": {"type": "string"},
                "version": {"type": "string"},
                "archive_path": {"type": "string"},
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
                "rubric_criteria": {"type": "array"},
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
                "module": {"type": "string"},
                "step": {"type": "string"},
                "create": {"type": "boolean"},
                "rollForward": {"type": "boolean"},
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
            "Search academic catalogs, download remaining papers, summarize and critically review "
            "sources, save verified evidence, and save/lint the non-templated claim graph."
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
                        "summarize",
                        "critical_review",
                        "save_evidence",
                        "save_claim_graph",
                        "lint_claim_graph",
                    ],
                },
                "essay_id": {"type": "string"},
                "query": {"type": "string"},
                "smallerQuestions": {"type": "array", "items": {"type": "string"}},
                "topic": {"type": "string"},
                "step": {"type": "string"},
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
                "stage_preview": {"type": "boolean"},
                "tx_id": {"type": "string"},
                "seed_notes": {"type": "array"},
                "markdown": {"type": "string"},
                "sections": {"type": "array"},
                "source_path": {"type": "string"},
                "word_target": {"type": ["integer", "string"]},
                "voice_hint": {"type": "string"},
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
                "action": {"type": "string", "enum": ["preview", "compile"]},
                "essay_id": {"type": "string"},
                "output_dir": {"type": "string"},
                "word_count_acknowledged": {"type": "boolean"},
                "copy_to_documents": {"type": "boolean"},
                "documents_dir": {"type": "string"},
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
            "updates, list or restore backups, pack a privacy-scrubbed support zip, and copy "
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
                "rubric_rows": {"type": "array"},
                "craft_findings": {"type": "array"},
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
            return _handle_project(args)
        if name == "essay_intake":
            return _handle_intake(args)
        if name == "essay_research":
            return _handle_research(args)
        if name == "essay_draft":
            return _handle_draft(args, client_capabilities=client_capabilities)
        if name == "essay_compile":
            return _handle_compile(args)
        if name == "essay_system":
            return _handle_system(args)
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code="unknown-tool",
            summary="That tool is not available on the writer connection.",
            essay_id=essay_id,
        )
    except Exception as exc:
        code, message = _format_student_error(exc)
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code=code,
            summary=message,
            essay_id=essay_id,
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
        code, message = _format_student_error(exc)
        return _make_result(
            tool=name,
            action=action or "unknown",
            ok=False,
            error_code=code,
            summary=message,
            essay_id=essay_id,
        )


def _extract_request_capabilities(ctx: Any) -> Mapping[str, Any] | None:
    meta = getattr(ctx, "meta", None)
    if isinstance(meta, Mapping):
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
        return dispatch_writer_tool(params.name, params.arguments, client_capabilities=caps)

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
