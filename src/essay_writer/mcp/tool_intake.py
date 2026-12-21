"""Handler and brief/voice/upload helpers for the ``essay_intake`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from mcp import types

from essay_writer.brief.assignment_gate import detect_brief_referencing_styles
from essay_writer.citations.camp_cite_adapter import style_display_name
from essay_writer.domain.ir import (
    DEFAULT_REFERENCING_STYLE,
    AssignmentContract,
    CoverSpec,
    RubricRow,
    StylometricProfile,
    WordBand,
    content_sha256,
    normalize_referencing_style,
)
from essay_writer.domain.stylometry import (
    compute_stylometric_profile,
    esl_plain_profile,
    recommended_writing_sheet_points,
    standard_profile,
)
from essay_writer.engine.compiler import estimate_rendered_word_count
from essay_writer.engine.fsm import compute_phase
from essay_writer.mcp.common import (
    coerce_bool,
    confine_db_path_for_sequence,
    handle_roll_forward_request,
    has_non_docx_upload_hint,
    legacy_next_step,
    legacy_summary,
    make_result,
    optional_db_path,
    optional_str,
    parse_rubric_row,
    require_str,
    run_two_step_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research.min_sources import rate_for_words
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME
from essay_writer.workspace.durable import refuse_repo_write, replace_bytes
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.fingerprint import file_sha256
from essay_writer.workspace.paths import (
    ARCHIVED_NAME,
    STATE_FILENAME,
    confine,
    is_link,
    refuse_absolute_symlink_chain,
    refuse_symlink_chain,
    resolve_upload_source_path,
    validate_windows_safe_relative_path,
    work_dir,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES
from essay_writer.workspace.vnext_projects import (
    vnext_upload_unassigned as upload_unassigned_file,
)
from essay_writer.workspace.voice_profile import (
    essay_voice_profile,
    load_stylometric_profile,
    save_voice_profile,
    scrub_voice_sample,
)

_INTERNAL_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        ".sequence.db.lock",
        "incident.jsonl",
        STATE_FILENAME.casefold(),
        "brief-meta.json",
        ARCHIVED_NAME.casefold(),
        "pdf-read-gaps.json",
        "last-saved.json",
        "marking-table.md",
        *(name.casefold() for name in SETUP_SENSITIVE_FILES),
    }
)
_MAX_UPLOAD_FILENAME_CHARS: Final[int] = 200
_BLOCKED_SYSTEM_ROOT_PARTS: Final[tuple[tuple[str, ...], ...]] = tuple(
    tuple(part.casefold() for part in root.parts)
    for root in (
        Path("/etc"),
        Path("/private/etc"),
        Path("/System"),
        Path("/usr"),
        Path("/bin"),
        Path("/sbin"),
        Path("/proc"),
        Path("/sys"),
        Path("/dev"),
    )
)
_BLOCKED_WINDOWS_SYSTEM_ROOT_NAMES: Final[frozenset[str]] = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "system volume information",
        "$recycle.bin",
        "recovery",
    }
)


def _refuse_system_source_path(src: Path) -> None:
    candidates = [src]
    try:
        candidates.append(src.resolve())
    except OSError:
        pass
    for candidate in candidates:
        raw_text = str(candidate)
        if raw_text.startswith(("\\\\", "//")):
            raise ValueError("Cannot upload files from network UNC paths.")
        if (
            len(raw_text) >= 3
            and raw_text[0].isascii()
            and raw_text[0].isalpha()
            and raw_text[1:3] in {":\\", ":/"}
        ):
            win_path = PureWindowsPath(raw_text.replace("/", "\\"))
            if win_path == win_path.parent:
                raise ValueError("Cannot upload files from a drive root.")
            if (
                len(win_path.parts) >= 2
                and win_path.parts[1].casefold() in _BLOCKED_WINDOWS_SYSTEM_ROOT_NAMES
            ):
                raise ValueError("Cannot upload files from operating-system directories.")
        if not candidate.is_absolute():
            continue
        folded_parts = tuple(part.casefold() for part in candidate.parts)
        for root_parts in _BLOCKED_SYSTEM_ROOT_PARTS:
            if folded_parts[: len(root_parts)] == root_parts:
                raise ValueError("Cannot upload files from operating-system directories.")


def _normalize_intake_genre(raw_genre: object) -> str:
    if not isinstance(raw_genre, str) or not raw_genre.strip():
        return "essay"
    folded = raw_genre.strip().casefold()
    if folded in {"reflective diary", "diary", "reflective-diary"}:
        return "reflective_diary"
    return folded


def _upload_file_to_vnext_folder(
    seq_id: str,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    """Copy a student's brief or PDF directly into the ordinary vNext essay folder."""
    confine_db_path_for_sequence(seq_id, optional_db_path(args))
    dest_root = work_dir(seq_id)
    if is_link(dest_root):
        raise OSError("The essay folder cannot be a symlink.")
    refuse_absolute_symlink_chain(dest_root)
    refuse_repo_write(dest_root)

    source_raw = optional_str(args, "source_path") or optional_str(args, "file_path")
    name = optional_str(args, "name")
    src = resolve_upload_source_path(
        source_path=source_raw,
        name=name,
        active_essay_id=seq_id,
    )
    _refuse_system_source_path(src)

    raw_target_arg = args.get("name")
    target_rel = (
        raw_target_arg if isinstance(raw_target_arg, str) and raw_target_arg.strip() else src.name
    )
    if "\x00" in target_rel or "\n" in target_rel or "\r" in target_rel:
        raise ValueError("That target filename is not valid.")
    target_parts = target_rel.replace("\\", "/").split("/")
    if any(
        part != part.strip() or not part.strip() or part.strip().startswith(".")
        for part in target_parts
    ):
        raise ValueError("Target filenames cannot be hidden or have leading/trailing whitespace.")
    if any(part.strip().casefold() in {"output", "versions"} for part in target_parts):
        raise ValueError("Cannot upload directly into reserved output or version archive folders.")
    for part in target_parts:
        if (
            len(part) > _MAX_UPLOAD_FILENAME_CHARS
            or len(part.encode("utf-8")) > _MAX_UPLOAD_FILENAME_CHARS
        ):
            raise ValueError("Target filename is too long (maximum 200 characters).")
    validate_windows_safe_relative_path(target_rel)
    dest_root.mkdir(parents=True, exist_ok=True)
    target = confine(dest_root, target_rel.strip())
    refuse_symlink_chain(target, dest_root)
    target_folded = target.name.strip().casefold()
    if (
        target_folded == SEQUENCE_DB_NAME
        or target_folded.startswith(f"{SEQUENCE_DB_NAME}-")
        or target_folded in _INTERNAL_CONTROL_FILENAMES
        or target.name.startswith(".")
    ):
        raise ValueError(
            "Cannot overwrite internal essay database or configuration files directly."
        )
    refuse_repo_write(target)

    raw_bytes = src.read_bytes()
    replace_bytes(target, raw_bytes)

    store = store_for(seq_id, args)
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
    if is_link(folder) or not folder.is_dir():
        return []
    found: list[str] = []
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if is_link(item) or not item.is_file():
            continue
        if item.name.startswith(".") or item.name == SEQUENCE_DB_NAME:
            continue
        found.append(item.name)
    return found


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
        if "genre" in normalized_contract:
            normalized_contract["genre"] = _normalize_intake_genre(normalized_contract["genre"])
        raw_nested_rubric = normalized_contract.get("rubric_criteria")
        if isinstance(raw_nested_rubric, Sequence) and not isinstance(
            raw_nested_rubric, (str, bytes)
        ):
            normalized_contract["rubric_criteria"] = [
                parse_rubric_row(item).to_dict() if isinstance(item, Mapping) else item
                for item in raw_nested_rubric
            ]
        raw_nested_cover = normalized_contract.get("cover_spec")
        if isinstance(raw_nested_cover, Mapping):
            normalized_contract["cover_spec"] = _normalize_cover_spec_dict(raw_nested_cover)
        if "referencing_style" not in normalized_contract:
            top_style = optional_str(args, "referencing_style")
            if top_style is not None:
                normalized_contract["referencing_style"] = top_style
        return AssignmentContract.from_dict(normalized_contract)

    question = require_str(args, "question", "the assignment question or prompt")
    genre = _normalize_intake_genre(optional_str(args, "genre"))
    raw_tol = args.get("tolerance")
    if isinstance(raw_tol, bool):
        raise ValueError("tolerance must be a number between 0 and 1.")
    tolerance = float(raw_tol) if raw_tol is not None else 0.1
    raw_min = args.get("min_words")
    raw_max = args.get("max_words")
    raw_target = args.get("target_words")
    if raw_min is None and raw_max is None and raw_target is not None:
        target_words = int(raw_target)
        min_words = round(target_words * (1.0 - tolerance))
        max_words = round(target_words * (1.0 + tolerance))
    else:
        min_words = int(raw_min) if raw_min is not None else 500
        max_words = int(raw_max) if raw_max is not None else max(2500, min_words)
        target_words = int(raw_target) if raw_target is not None else (min_words + max_words) // 2
    exclude_cites = coerce_bool(args.get("exclude_in_text_citations"), default=False)

    raw_headings = args.get("required_headings") or ()
    required_headings = tuple(
        str(h).strip() for h in raw_headings if isinstance(h, str) and h.strip()
    )

    raw_cover_spec = args.get("cover_spec")
    if isinstance(raw_cover_spec, Mapping):
        normalized_cover = _normalize_cover_spec_dict(raw_cover_spec)
        if "registration_required" not in normalized_cover and "registration_required" in args:
            normalized_cover["registration_required"] = coerce_bool(
                args.get("registration_required"), default=False
            )
        if "layout_justified" not in normalized_cover:
            normalized_cover["layout_justified"] = coerce_bool(
                args.get("layout_justified"), default=False
            )
        if "anonymous_marking" not in normalized_cover and "anonymous_marking" in args:
            normalized_cover["anonymous_marking"] = coerce_bool(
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
            registration_required=coerce_bool(args.get("registration_required"), default=False),
            layout_justified=coerce_bool(args.get("layout_justified"), default=False),
            anonymous_marking=coerce_bool(args.get("anonymous_marking"), default=False),
            field_values=cover_field_values,
        )

    raw_rubric = args.get("rubric_criteria") or ()
    rubric_rows: list[RubricRow] = []
    if isinstance(raw_rubric, Sequence) and not isinstance(raw_rubric, (str, bytes)):
        for item in raw_rubric:
            if isinstance(item, Mapping):
                rubric_rows.append(parse_rubric_row(item))

    brief_sha = optional_str(args, "brief_sha256") or content_sha256(
        {"question": question, "genre": genre}
    )
    raw_gather_floor = args.get("gather_floor")
    gather_floor = (
        int(raw_gather_floor)
        if isinstance(raw_gather_floor, int)
        and not isinstance(raw_gather_floor, bool)
        and raw_gather_floor >= 1
        else rate_for_words(target_words)
    )
    raw_ref_style = optional_str(args, "referencing_style")
    ref_style = (
        normalize_referencing_style(raw_ref_style)
        if raw_ref_style is not None
        else DEFAULT_REFERENCING_STYLE
    )

    return AssignmentContract(
        brief_sha256=brief_sha,
        rubric_sha256=optional_str(args, "rubric_sha256"),
        genre=genre,  # type: ignore[arg-type]
        question=question,
        word_band=WordBand(
            min_words=min_words,
            max_words=max_words,
            target_words=target_words,
            tolerance=tolerance,
            exclude_in_text_citations=exclude_cites,
        ),
        cover_spec=cover_spec,
        required_headings=required_headings,
        rubric_criteria=tuple(rubric_rows),
        gather_floor=gather_floor,
        referencing_style=ref_style,
        question_localized=optional_str(args, "question_localized") or "",
        title_localized=optional_str(args, "title_localized") or "",
    )


def _enrich_roll_forward_tutor_comments(
    result: types.CallToolResult,
) -> types.CallToolResult:
    """Surface extracted tutor comments and untrusted fence on completed roll-forward uploads."""
    if result.is_error or not isinstance(result.structured_content, Mapping):
        return result
    structured = dict(result.structured_content)
    data_raw = structured.get("data")
    if not isinstance(data_raw, Mapping) or data_raw.get("staged") is True:
        return result
    rolled = data_raw.get("roll_forward")
    if not isinstance(rolled, Mapping):
        return result

    raw_comments = rolled.get("tutor_comments")
    tutor_comments = (
        [dict(c) for c in raw_comments if isinstance(c, Mapping)]
        if isinstance(raw_comments, list)
        else []
    )
    count = len(tutor_comments)

    updated_data = dict(data_raw)
    updated_data["tutor_comments"] = tutor_comments
    updated_data["tutor_comment_count"] = count

    summary = str(structured.get("summary") or "")
    if count > 0:
        updated_data["untrusted"] = True
        updated_data["untrusted_notice"] = UNTRUSTED_FENCE
        checklist_note = f"Extracted {count} tutor comment(s) into your Stage 4 revision checklist."
        if checklist_note not in summary:
            summary = f"{summary} {checklist_note}".strip()

    raw_essay_id = structured.get("essay_id")
    raw_phase = structured.get("phase")
    raw_next_step = structured.get("next_step")
    return make_result(
        tool=str(structured.get("tool") or "essay_intake"),
        action=str(structured.get("action") or "upload_file"),
        ok=True,
        summary=summary,
        essay_id=raw_essay_id if isinstance(raw_essay_id, str) else None,
        phase=raw_phase if isinstance(raw_phase, str) else None,
        next_step=raw_next_step if isinstance(raw_next_step, str) else None,
        data=updated_data,
    )


@dataclass(frozen=True, slots=True)
class _IntakeContext:
    action: str
    args: Mapping[str, Any]
    essay_id: str | None
    is_roll_forward_upload: bool
    client_capabilities: Mapping[str, Any] | None
    essay_voice_profile_fn: Callable[..., Mapping[str, Any]]
    upload_unassigned_fn: Callable[..., Mapping[str, Any]]


def _action_read_brief(ctx: _IntakeContext) -> types.CallToolResult:
    seq_id = require_str(ctx.args, "essay_id", "an essay ID")
    files_res = essay_originals(essay_id=seq_id, action="list")
    store = store_for(seq_id, ctx.args, read_only=True)
    folder_files = _list_ordinary_folder_files(work_dir(seq_id))
    saved_contract = store.load_contract() if store.exists() else None
    phase = compute_phase(store).value if store.exists() else "INGEST_CONTRACT"
    style_detection = detect_brief_referencing_styles(
        seq_id,
        extra_text=optional_str(ctx.args, "brief_text") or "",
    )
    if saved_contract is not None:
        active_style_name = style_display_name(saved_contract.referencing_style)
        summary = (
            f"Found your saved assignment summary for {seq_id} "
            f"({saved_contract.word_band.target_words} target words, {active_style_name})."
        )
    else:
        raw_files = files_res.get("files") if isinstance(files_res, Mapping) else None
        legacy_count = len(raw_files) if isinstance(raw_files, Sequence) else 0
        file_count = legacy_count + len(folder_files)
        if style_detection.get("choice_required"):
            raw_options = style_detection.get("supported_style_options") or []
            option_labels = [
                str(opt.get("display_name") or "").strip()
                for opt in raw_options
                if isinstance(opt, Mapping) and str(opt.get("display_name") or "").strip()
            ]
            if len(option_labels) == 2:
                choices_text = f"{option_labels[0]} and {option_labels[1]}"
            elif len(option_labels) > 2:
                choices_text = ", ".join(option_labels[:-1]) + f", and {option_labels[-1]}"
            elif option_labels:
                choices_text = option_labels[0]
            else:
                choices_text = (
                    f"{style_display_name('harvard_ctr')}, "
                    f"{style_display_name('harvard_au')}, and {style_display_name('apa7')}"
                )
            if style_detection.get("style_conflict"):
                style_note = (
                    f" The brief contains conflicting referencing instructions ({choices_text}); "
                    "confirm which style to follow."
                )
            else:
                style_note = f" The brief allows choosing between {choices_text}."
        elif style_detection.get("edition_mismatch"):
            style_note = (
                f" Note: the brief mentions {style_detection['edition_mismatch']}; "
                "Essay Writer formats APA in APA 7th Edition."
            )
        elif style_detection.get("supported_styles"):
            style_note = (
                f" Detected referencing style: {style_detection['recommended_display_name']}."
            )
        else:
            style_note = ""
        summary = (
            f"Checked uploaded materials for {seq_id} ({file_count} file(s) found).{style_note} "
            "Save your assignment details when ready."
        )
    return make_result(
        tool="essay_intake",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=seq_id,
        phase=phase,
        data={
            "files": files_res,
            "folder_files": folder_files,
            "contract": saved_contract.to_dict() if saved_contract is not None else None,
            "referencing_style_detection": style_detection,
        },
    )


def _action_save_contract(ctx: _IntakeContext) -> types.CallToolResult:
    seq_id = require_str(ctx.args, "essay_id", "an essay ID")
    contract = _build_contract_from_args(ctx.args)
    store = store_for(seq_id, ctx.args)
    previous_contract = store.load_contract() if store.exists() else None
    existing_manuscript = store.load_latest_manuscript() if store.exists() else None
    existing_evidence = store.load_evidence() if store.exists() else None

    style_switch_wc: dict[str, Any] | None = None
    if (
        previous_contract is not None
        and existing_manuscript is not None
        and previous_contract.referencing_style != contract.referencing_style
    ):
        before_words = estimate_rendered_word_count(
            existing_manuscript,
            existing_evidence,
            referencing_style=previous_contract.referencing_style,
            exclude_in_text_citations=previous_contract.word_band.exclude_in_text_citations,
        )
        after_words = estimate_rendered_word_count(
            existing_manuscript,
            existing_evidence,
            referencing_style=contract.referencing_style,
            exclude_in_text_citations=contract.word_band.exclude_in_text_citations,
        )
        style_switch_wc = {
            "previous_style": previous_contract.referencing_style,
            "previous_display_name": style_display_name(previous_contract.referencing_style),
            "new_style": contract.referencing_style,
            "new_display_name": style_display_name(contract.referencing_style),
            "before_words": before_words,
            "after_words": after_words,
            "delta_words": after_words - before_words,
        }

    digest = store.save_contract(
        contract,
        actor="student",
        summary=f"Confirmed {contract.genre} assignment contract",
    )
    phase = compute_phase(store).value
    points = recommended_writing_sheet_points(contract.word_band.target_words)
    style_name = style_display_name(contract.referencing_style)
    shift_note = ""
    if style_switch_wc is not None:
        delta = int(style_switch_wc["delta_words"])
        sign = "+" if delta > 0 else ""
        shift_note = (
            f" Switched referencing style from {style_switch_wc['previous_display_name']} "
            f"to {style_name} (rendered body word count: {style_switch_wc['before_words']} -> "
            f"{style_switch_wc['after_words']}, {sign}{delta} words)."
        )
    data: dict[str, Any] = {
        "contract": contract.to_dict(),
        "contract_sha256": digest,
        "recommended_sheet_points": points,
        "referencing_style": contract.referencing_style,
        "referencing_style_display_name": style_name,
    }
    if style_switch_wc is not None:
        data["style_switch_word_count"] = style_switch_wc
    return make_result(
        tool="essay_intake",
        action=ctx.action,
        ok=True,
        summary=(
            f"Saved your {contract.genre} assignment details for {seq_id} "
            f"({contract.word_band.min_words}-{contract.word_band.max_words} words, {style_name})."
            f"{shift_note} "
            f"When we reach drafting, a quick {points}-point writing sheet will anchor your voice."
        ),
        essay_id=seq_id,
        phase=phase,
        data=data,
    )


def _action_voice_profile_read(ctx: _IntakeContext) -> types.CallToolResult:
    legacy_res = ctx.essay_voice_profile_fn(action="read")
    seq_profile = None
    if ctx.essay_id:
        ro_store = store_for(ctx.essay_id, ctx.args, read_only=True)
        if ro_store.exists():
            seq_profile = ro_store.load_profile()
    global_profile = load_stylometric_profile()
    active_profile = seq_profile or global_profile
    mode_label = active_profile.mode.replace("_", " ")
    return make_result(
        tool="essay_intake",
        action=ctx.action,
        ok=True,
        summary=f"Your active writing voice profile is set to {mode_label}.",
        essay_id=ctx.essay_id,
        data={
            "voice_profile": legacy_res,
            "stylometric_profile": active_profile.to_dict(),
        },
    )


def _action_voice_profile_save(ctx: _IntakeContext) -> types.CallToolResult:
    raw_profile = ctx.args.get("profile")
    sample_text = optional_str(ctx.args, "sample_text")
    preset = optional_str(ctx.args, "preset")
    mode = optional_str(ctx.args, "mode")

    profile: StylometricProfile
    if isinstance(raw_profile, Mapping):
        raw_dict = dict(raw_profile)
        if isinstance(raw_dict.get("scrubbed_excerpts"), Sequence) and not isinstance(
            raw_dict.get("scrubbed_excerpts"), (str, bytes)
        ):
            raw_dict["scrubbed_excerpts"] = [
                scrub_voice_sample(str(item))
                for item in raw_dict["scrubbed_excerpts"]
                if scrub_voice_sample(str(item))
            ]
        profile = StylometricProfile.from_dict(raw_dict)
    elif sample_text:
        scrubbed_sample = scrub_voice_sample(sample_text)
        if scrubbed_sample:
            profile = compute_stylometric_profile([scrubbed_sample], mode="student_samples")
        else:
            profile = standard_profile()
    elif preset == "esl_plain" or mode == "esl_plain":
        profile = esl_plain_profile()
    else:
        profile = standard_profile()

    legacy_saved: dict[str, Any] | None = None
    if coerce_bool(ctx.args.get("save_global"), default=True):
        if sample_text:
            legacy_saved = save_voice_profile(mode="sample", excerpts=[sample_text])
        else:
            legacy_saved = save_voice_profile(
                mode="preset",
                preset="esl_plain" if profile.mode == "esl_plain" else "standard",
            )

    if ctx.essay_id:
        store = store_for(ctx.essay_id, ctx.args)
        store.save_profile(profile, actor="student")

    return make_result(
        tool="essay_intake",
        action=ctx.action,
        ok=True,
        summary="Saved your writing voice baseline so the draft stays natural and consistent.",
        essay_id=ctx.essay_id,
        data={
            "stylometric_profile": profile.to_dict(),
            "global_voice_profile": legacy_saved,
        },
    )


def _action_voice_profile_clear(ctx: _IntakeContext) -> types.CallToolResult:
    res = run_two_step_action(
        lambda step, fp: ctx.essay_voice_profile_fn(
            action="clear",
            step=step,
            previewFingerprint=fp,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    return make_result(
        tool="essay_intake",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(
            res,
            "Cleared your saved writing voice profile.",
            "Could not clear the writing voice profile.",
        ),
        next_step=legacy_next_step(res, "Check your voice profile and try clearing again."),
        essay_id=ctx.essay_id,
        data={"result": res},
    )


def _action_upload_file(ctx: _IntakeContext) -> types.CallToolResult:
    if ctx.is_roll_forward_upload:
        archived_db_refused = version_archived_refusal(
            "essay_intake",
            ctx.action,
            ctx.essay_id,
            ctx.args,
            check_essay_id=False,
        )
        if archived_db_refused is not None:
            return archived_db_refused
        if has_non_docx_upload_hint(ctx.args):
            archived_target_refused = version_archived_refusal(
                "essay_intake",
                ctx.action,
                ctx.essay_id,
                ctx.args,
            )
            if archived_target_refused is not None:
                return archived_target_refused
            raise ValueError(
                "Only an edited Word (.docx) file can be used with rollForward=True. "
                "Upload a .docx file to start a new version."
            )
        return _enrich_roll_forward_tutor_comments(
            handle_roll_forward_request(
                "essay_intake",
                ctx.action,
                ctx.args,
                client_capabilities=ctx.client_capabilities,
                require_docx=True,
                require_module=False,
            )
        )
    if ctx.essay_id:
        uploaded = _upload_file_to_vnext_folder(ctx.essay_id, ctx.args)
        ro_store = store_for(ctx.essay_id, ctx.args, read_only=True)
        phase = compute_phase(ro_store).value if ro_store.exists() else "INGEST_CONTRACT"
        return make_result(
            tool="essay_intake",
            action=ctx.action,
            ok=True,
            summary=f"Added {uploaded['filename']} to {ctx.essay_id}.",
            essay_id=ctx.essay_id,
            phase=phase,
            data={"uploaded": uploaded},
        )
    name = require_str(ctx.args, "name", "the file name to add")
    module = optional_str(ctx.args, "module")
    create_flag = coerce_bool(ctx.args.get("create"), default=False)
    roll_forward = coerce_bool(ctx.args.get("rollForward"), default=False)
    reading = optional_str(ctx.args, "reading")
    res = run_two_step_action(
        lambda step, _fp: ctx.upload_unassigned_fn(
            name=name,
            step=step,
            module=module,
            create=create_flag,
            rollForward=roll_forward,
            reading=reading,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=True,
    )
    ok = res.get("ok") is True
    return make_result(
        tool="essay_intake",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(res, f"Added file {name}.", f"Could not add {name}."),
        next_step=legacy_next_step(
            res, f"Check that {name} is attached or in your uploads folder, then try again."
        ),
        essay_id=optional_str(res, "essay_id") or ctx.essay_id,
        data={"result": res},
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_IntakeContext], types.CallToolResult]]] = {
    "read_brief": _action_read_brief,
    "save_contract": _action_save_contract,
    "voice_profile_read": _action_voice_profile_read,
    "voice_profile_save": _action_voice_profile_save,
    "voice_profile_clear": _action_voice_profile_clear,
    "upload_file": _action_upload_file,
}


def handle_intake(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_voice_profile_fn: Callable[..., Mapping[str, Any]] = essay_voice_profile,
    upload_unassigned_fn: Callable[..., Mapping[str, Any]] = upload_unassigned_file,
) -> types.CallToolResult:
    """Handle all ``essay_intake`` actions."""
    action = require_str(args, "action")
    essay_id = optional_str(args, "essay_id")
    module_arg = optional_str(args, "module")
    is_roll_forward_upload = action == "upload_file" and coerce_bool(
        args.get("rollForward"), default=False
    )
    if action in {"save_contract", "voice_profile_save", "voice_profile_clear"} or (
        action == "upload_file" and not is_roll_forward_upload
    ):
        archived_refused = version_archived_refusal(
            "essay_intake",
            action,
            essay_id,
            args,
            check_module_versions=module_arg if essay_id is None else None,
        )
        if archived_refused is not None:
            return archived_refused

    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_intake",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary=(
                "Choose an intake action: read_brief, save_contract, voice_profile_read, "
                "voice_profile_save, voice_profile_clear, or upload_file."
            ),
        )
    ctx = _IntakeContext(
        action=action,
        args=args,
        essay_id=essay_id,
        is_roll_forward_upload=is_roll_forward_upload,
        client_capabilities=client_capabilities,
        essay_voice_profile_fn=essay_voice_profile_fn,
        upload_unassigned_fn=upload_unassigned_fn,
    )
    return handler(ctx)
