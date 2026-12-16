"""Handler, writing-sheet helpers, and confirmed-payload executor for ``essay_draft``."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from mcp import types

from essay_writer.diagnostics.pack_backup import restore_sequence_backup
from essay_writer.domain.consistency import check_citation_safe_trim
from essay_writer.domain.ir import MAX_CHARTS_PER_DOC, StudentSeedNote, VisualBlock
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.domain.stylometry import classify_student_seed, recommended_writing_sheet_points
from essay_writer.engine.compiler import CompileError
from essay_writer.engine.evidence_verify import load_verified_source_texts
from essay_writer.engine.fsm import (
    HostSliceExecutor,
    WorkflowGateError,
    apply_micro_writing_sheet,
    commit_section,
    compute_phase,
    next_section_slice,
    require_drafting_stops,
    skip_micro_writing_sheet,
)
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.roll_forward import RollForwardStageError, parse_roll_forward_stage
from essay_writer.mcp.common import (
    coerce_bool,
    execute_roll_forward_payload,
    format_roll_forward_summary,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    roll_forward_stage_refusal,
    run_two_step_action,
    store_for,
    validate_draft_ready_for_approval,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    delete_roll_forward_action,
    load_roll_forward_action,
    resolve_pending_action,
    resolve_roll_forward_action,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.word.writing_sheet import (
    create_writing_sheet_docx,
    extract_student_seed_notes,
    read_writing_sheet_docx,
)
from essay_writer.workspace.paths import essay_id_error, sequence_numbers
from essay_writer.workspace.vnext_projects import normalize_version_target
from essay_writer.workspace.vnext_projects import (
    vnext_project_delete as essay_project_delete,
)
from essay_writer.workspace.voice_profile import load_saved_stylometric_profile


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

    raw_md = optional_str(args, "markdown")
    if raw_md:
        return extract_student_seed_notes(raw_md)

    raw_sections = args.get("sections")
    if isinstance(raw_sections, Sequence) and not isinstance(raw_sections, (str, bytes)):
        return extract_student_seed_notes(raw_sections)

    return ()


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


def _parse_visuals(raw: Any) -> tuple[VisualBlock, ...]:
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


def execute_confirmed_payload(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    tx_id: str | None = None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] = essay_project_delete,
) -> dict[str, Any]:
    """Execute a confirmed ``pending_tx`` payload stored in ``sequence.db``."""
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
        raw_contract_sha = payload.get("contract_sha256")
        expected_contract_sha = (
            raw_contract_sha.strip() if isinstance(raw_contract_sha, str) else None
        )
        raw_evidence_sha = payload.get("evidence_sha256")
        expected_evidence_sha = (
            raw_evidence_sha.strip() if isinstance(raw_evidence_sha, str) else None
        )
        try:
            manuscript, _gate_report, effective_wc_ack = validate_draft_ready_for_approval(
                store,
                expected_ir_sha256=expected_ir_sha,
                expected_contract_sha256=expected_contract_sha,
                expected_evidence_sha256=expected_evidence_sha,
                word_count_acknowledged=None,
            )
        except CompileError as exc:
            if tx_id and exc.code in {
                "missing-manuscript",
                "unreviewed-manuscript",
                "plan-approval-required",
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
        del_res = run_two_step_action(
            lambda step, fp: essay_project_delete_fn(
                module=module,
                step=step,
                where=where,
                localPaths=local_paths_arg,
                version=norm_ver,
                previewFingerprint=fp,
            ),
            requested_step="save",
            auto_save=True,
        )
        if del_res.get("ok") is not True:
            raise ValueError(legacy_summary(del_res, "", "Could not complete that delete request."))
        return {"result": del_res}
    if kind == "restore_backup":
        if store.is_version_archived():
            raise WorkflowGateError(
                "version-archived-readonly",
                (
                    f"Version {store.essay_id} is finished and archived so your approved Word "
                    "file stays protected. Start a new version to make changes."
                ),
                next_step="Upload your edited Word file or start a new version to make changes.",
            )
        snapshot_id = str(payload["snapshot"])
        expected_sha = (
            str(payload["sequence_db_sha256"])
            if isinstance(payload.get("sequence_db_sha256"), str)
            and payload["sequence_db_sha256"].strip()
            else None
        )
        restore_res = restore_sequence_backup(
            store.essay_id,
            snapshot_id,
            db_path=None,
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


@dataclass(frozen=True, slots=True)
class _DraftContext:
    action: str
    seq_id: str
    args: Mapping[str, Any]
    store: SequenceStore
    client_capabilities: Mapping[str, Any] | None
    essay_project_delete_fn: Callable[..., Mapping[str, Any]]


_ARCHIVED_GUARDED_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "writing_sheet_create",
        "writing_sheet_import",
        "writing_sheet_skip",
        "next_section",
        "commit_section",
        "confirm_action",
        "discard_action",
        "acknowledge_word_count",
    }
)

_READONLY_ACTIONS: Final[frozenset[str]] = frozenset({"gates", "trim_check"})


def _try_resolve_roll_forward_tx(
    action: str,
    seq_id: str,
    args: Mapping[str, Any],
) -> types.CallToolResult | None:
    archived_db_refused = version_archived_refusal(
        "essay_draft",
        action,
        seq_id,
        args,
        check_essay_id=False,
    )
    if archived_db_refused is not None:
        return archived_db_refused
    tx_id_cand = optional_str(args, "tx_id")
    is_db_pending = False
    if tx_id_cand is not None:
        ro_check = store_for(seq_id, args, read_only=True)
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
    if rf_pending is None or str(rf_pending.payload.get("parent_id") or "") != seq_id:
        return None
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
                return roll_forward_stage_refusal("essay_draft", action, seq_id, exc)
    ro_parent = SequenceStore.open_readonly(seq_id)
    parent_ms = ro_parent.load_latest_manuscript() if ro_parent.exists() else None
    current_ir = parent_ms.ir_sha256 if parent_ms is not None else ""
    rf_resolution = resolve_roll_forward_action(
        tx_id_cand or "",
        expected_parent_id=seq_id,
        current_ir_sha256=current_ir,
        decision=decision_rf,  # type: ignore[arg-type]
        on_confirm=lambda payload: execute_roll_forward_payload(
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
        out_summary = format_roll_forward_summary(rolled, reopened_module=reopened)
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
    return make_result(
        tool="essay_draft",
        action=action,
        ok=ok,
        error_code=None if ok else f"tx-{rf_resolution.status}",
        summary=out_summary,
        essay_id=out_essay_id,
        phase=out_phase,
        data=out_data,
    )


def _action_writing_sheet_create(ctx: _DraftContext) -> types.CallToolResult:
    contract = ctx.store.load_contract() if ctx.store.exists() else None
    word_target = ctx.args.get("word_target")
    if word_target is None and contract is not None:
        word_target = contract.word_band.target_words
    rec_points = (
        recommended_writing_sheet_points(int(word_target))
        if isinstance(word_target, int) and not isinstance(word_target, bool) and word_target > 0
        else None
    )
    title_arg = optional_str(ctx.args, "title") or (
        contract.question if contract is not None else ctx.seq_id
    )
    raw_sections = ctx.args.get("sections")
    sections_arg = (
        raw_sections
        if isinstance(raw_sections, list)
        else _default_writing_sheet_sections(ctx.store)
    )
    wt_arg = word_target if isinstance(word_target, (int, str)) else None
    voice_hint = optional_str(ctx.args, "voice_hint")
    copy_to_documents = coerce_bool(ctx.args.get("copy_to_documents"), default=True)
    created = create_writing_sheet_docx(
        ctx.seq_id,
        title=title_arg,
        sections=sections_arg,
        word_target=wt_arg,
        voice_hint=voice_hint,
        dest_dir=None,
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
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store).value if ctx.store.exists() else None,
        data={"result": created, "recommended_points": rec_points},
    )


def _action_writing_sheet_skip(ctx: _DraftContext) -> types.CallToolResult:
    reason = optional_str(ctx.args, "reason") or ""
    stage_preview = (
        coerce_bool(ctx.args.get("stage_preview"), default=False)
        or optional_str(ctx.args, "step") == "preview"
        or supports_elicitation(ctx.client_capabilities)
    )
    if stage_preview:
        preview_lines = [
            "You can skip the short Micro Writing Sheet and start drafting right away.",
            "Plain academic style checks stay active automatically even when you skip.",
        ]
        if reason:
            preview_lines.append(f"Reason: {reason}")
        pending = stage_pending_action(
            ctx.store,
            action="writing_sheet_skip",
            summary=f"Skip the Micro Writing Sheet for {ctx.seq_id} and start drafting",
            diff_preview="\n".join(preview_lines),
            payload={"kind": "writing_sheet_skip", "reason": reason},
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=True,
            summary=(
                f"Ready to skip the Micro Writing Sheet for {ctx.seq_id} and unlock drafting. "
                "Confirm to start drafting now, or cancel to fill out the writing sheet first."
            ),
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value
            if ctx.store.exists()
            else "MICRO_SHEET_AND_DRAFTING",
            data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
        )
    status = skip_micro_writing_sheet(ctx.store, actor="student", reason=reason)
    phase = compute_phase(ctx.store).value if ctx.store.exists() else "MICRO_SHEET_AND_DRAFTING"
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            "Skipped the Micro Writing Sheet for now and unlocked section drafting. "
            "Plain academic style checks stay active automatically."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={"writing_sheet_status": status},
    )


def _action_writing_sheet_import(ctx: _DraftContext) -> types.CallToolResult:
    notes = _parse_seed_notes_from_args(ctx.args, store=ctx.store)
    extracted_meta: dict[str, Any] | None = None
    if not notes and not any(
        ctx.args.get(k) is not None for k in ("seed_notes", "markdown", "sections")
    ):
        source_path = optional_str(ctx.args, "source_path")
        chosen_path, extracted, notes = read_writing_sheet_docx(
            ctx.seq_id,
            source_path=source_path,
            base_dir=None,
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
        ctx.store,
        notes,
        baseline_profile=load_saved_stylometric_profile(),
        actor="student",
    )
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            f"Imported {len(notes)} writing-sheet point(s) as your live voice anchor. "
            "We will keep your wording natural and match this tone across the rest of the essay."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "imported_count": len(notes),
            "writing_sheet_status": ctx.store.get_writing_sheet_status(),
            "stylometric_profile": profile.to_dict(),
            "manuscript_revision": saved_ms.revision,
            "ir_sha256": saved_ms.ir_sha256,
            "writing_sheet": extracted_meta,
        },
    )


def _action_next_section(ctx: _DraftContext) -> types.CallToolResult:
    section_id = optional_str(ctx.args, "section_id")
    sec_slice = next_section_slice(ctx.store, section_id=section_id)
    brief_text = HostSliceExecutor().draft_section(sec_slice)
    slice_dict = sec_slice.to_dict()
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            f"Ready to draft section '{sec_slice.heading}' "
            f"(about {sec_slice.target_words} words, {len(sec_slice.claims)} claim(s), "
            f"{len(sec_slice.evidence)} verified source(s))."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={
            "section_slice": slice_dict,
            "anchored_evidence": slice_dict["anchored_evidence"],
            "slice_brief": brief_text,
            "untrusted": True,
            "untrusted_notice": UNTRUSTED_FENCE,
        },
    )


def _action_commit_section(ctx: _DraftContext) -> types.CallToolResult:
    section_id = require_str(ctx.args, "section_id", "a section ID")
    heading = require_str(ctx.args, "heading", "a section heading")
    body_markdown = require_str(ctx.args, "body_markdown", "the section draft text")
    actor = optional_str(ctx.args, "actor") or "assistant"
    heading_locked = coerce_bool(ctx.args.get("heading_locked"), default=False)
    visuals = _parse_visuals(ctx.args.get("visuals"))
    title = optional_str(ctx.args, "title")
    diff_summary = optional_str(ctx.args, "summary") or f"Update section '{heading}'"
    wc_ack = ctx.args.get("word_count_acknowledged")
    wc_ack_opt = wc_ack if isinstance(wc_ack, bool) else None

    stage_preview = coerce_bool(ctx.args.get("stage_preview"), default=False) or (
        optional_str(ctx.args, "step") == "preview"
    )
    if stage_preview:
        require_drafting_stops(ctx.store)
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
            ctx.store,
            action="commit_section",
            summary=diff_summary,
            diff_preview=body_markdown[:500],
            payload=payload,
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=True,
            summary=(f"Preview saved for '{heading}'. Confirm to apply it or discard to cancel."),
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
            data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
        )

    commit_res = commit_section(
        ctx.store,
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
    commit_dict = commit_res.to_dict()
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=commit_res.phase.value,
        data={
            "staged": False,
            "revision": commit_res.manuscript.revision,
            "ir_sha256": commit_res.manuscript.ir_sha256,
            "draft_status": commit_res.draft_status,
            "student_approved": commit_res.student_approved,
            "actor": commit_res.actor,
            "gate_report": commit_dict["gate_report"],
            "polish_highlights": commit_dict["polish_highlights"],
            "unanchored_citation_notes": commit_dict["unanchored_citation_notes"],
        },
    )


def _action_resolve_pending_tx(ctx: _DraftContext) -> types.CallToolResult:
    tx_id = require_str(ctx.args, "tx_id", "a saved preview ID")
    decision = "confirm" if ctx.action == "confirm_action" else "discard"
    resolution = resolve_pending_action(
        ctx.store,
        tx_id,
        decision=decision,  # type: ignore[arg-type]
        on_confirm=lambda payload: execute_confirmed_payload(
            ctx.store,
            payload,
            tx_id=tx_id,
            essay_project_delete_fn=ctx.essay_project_delete_fn,
        ),
    )
    ok = resolution.status in {"confirmed", "discarded"}
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=ok,
        error_code=None if ok else f"tx-{resolution.status}",
        summary=resolution.message,
        essay_id=ctx.seq_id,
        phase=(
            compute_phase(ctx.store).value
            if ctx.store.db_path.parent.exists() and ctx.store.exists()
            else None
        ),
        data={"resolution": resolution.to_dict()},
    )


def _action_acknowledge_word_count(ctx: _DraftContext) -> types.CallToolResult:
    acked_sha = ctx.store.acknowledge_word_count(actor="student")
    phase = compute_phase(ctx.store).value
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=(
            "Noted that you accept the current word count for this draft. "
            "This choice stays saved even if you close the app and return later."
        ),
        essay_id=ctx.seq_id,
        phase=phase,
        data={"word_count_acknowledged": True, "ir_sha256": acked_sha},
    )


def _action_gates(ctx: _DraftContext) -> types.CallToolResult:
    manuscript = ctx.store.load_latest_manuscript()
    if manuscript is None:
        raise ValueError("No draft has been saved yet. Draft at least one section first.")
    contract = ctx.store.load_contract()
    evidence = ctx.store.load_evidence()
    claim_graph = ctx.store.load_claim_graph()
    loaded_profile = ctx.store.load_profile()
    wc_ack = ctx.args.get("word_count_acknowledged")
    effective_wc_ack = (
        wc_ack
        if isinstance(wc_ack, bool)
        else ctx.store.is_word_count_acknowledged(manuscript.ir_sha256)
    )
    loaded_evidence = load_verified_source_texts(
        ctx.store.essay_id,
        evidence,
        base_dir=ctx.store.db_path.parent,
    )
    report = run_unified_gates(
        manuscript,
        contract=contract,
        evidence=evidence,
        claim_graph=claim_graph,
        profile=loaded_profile,
        gathered_texts=loaded_evidence.gathered_texts,
        source_texts_by_id=loaded_evidence.texts_by_source_id,
        edge_stripped_source_texts_by_id=loaded_evidence.edge_stripped_texts_by_source_id,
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
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store, word_count_acknowledged=effective_wc_ack).value,
        data={"gate_report": report.to_dict()},
    )


def _action_trim_check(ctx: _DraftContext) -> types.CallToolResult:
    section_id = require_str(ctx.args, "section_id", "a section ID")
    raw_candidate = ctx.args.get("body_markdown")
    if not isinstance(raw_candidate, str):
        raise ValueError(
            "Please provide the candidate trimmed section text (body_markdown) to check."
        )
    if not ctx.store.exists():
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=False,
            error_code="missing-sequence",
            summary=(
                f"No saved essay record exists yet for {ctx.seq_id}. "
                "Save a section draft before running a trim check."
            ),
            essay_id=ctx.seq_id,
            phase="INGEST_CONTRACT",
        )
    manuscript = ctx.store.load_latest_manuscript()
    if manuscript is None:
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=False,
            error_code="missing-manuscript",
            summary="No draft has been saved yet. Save a section before running a trim check.",
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
        )
    section = next((sec for sec in manuscript.sections if sec.section_id == section_id), None)
    if section is None:
        return make_result(
            tool="essay_draft",
            action=ctx.action,
            ok=False,
            error_code="not-found",
            summary=f"Section '{section_id}' does not exist in the saved draft yet.",
            essay_id=ctx.seq_id,
            phase=compute_phase(ctx.store).value,
            data={"available_section_ids": [sec.section_id for sec in manuscript.sections]},
        )
    original_markdown = "\n\n".join(
        " ".join(unit.text.strip() for unit in para if unit.text.strip())
        for para in section.paragraphs
        if para
    )
    trim_report = check_citation_safe_trim(original_markdown, raw_candidate)
    return make_result(
        tool="essay_draft",
        action=ctx.action,
        ok=True,
        summary=str(trim_report["summary"]),
        essay_id=ctx.seq_id,
        phase=compute_phase(ctx.store).value,
        data={
            "section_id": section.section_id,
            "heading": section.heading,
            "version_archived": ctx.store.is_version_archived(),
            **trim_report,
        },
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_DraftContext], types.CallToolResult]]] = {
    "writing_sheet_create": _action_writing_sheet_create,
    "writing_sheet_skip": _action_writing_sheet_skip,
    "writing_sheet_import": _action_writing_sheet_import,
    "next_section": _action_next_section,
    "commit_section": _action_commit_section,
    "confirm_action": _action_resolve_pending_tx,
    "discard_action": _action_resolve_pending_tx,
    "acknowledge_word_count": _action_acknowledge_word_count,
    "gates": _action_gates,
    "trim_check": _action_trim_check,
}


def handle_draft(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] = essay_project_delete,
) -> types.CallToolResult:
    """Handle all ``essay_draft`` actions."""
    action = require_str(args, "action")
    seq_id = require_str(args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_draft", action, seq_id, args)
    if refused is not None:
        return refused
    if action in {"confirm_action", "discard_action"}:
        rf_result = _try_resolve_roll_forward_tx(action, seq_id, args)
        if rf_result is not None:
            return rf_result
    if action in _ARCHIVED_GUARDED_ACTIONS:
        archived_refused = version_archived_refusal("essay_draft", action, seq_id, args)
        if archived_refused is not None:
            return archived_refused
    store = store_for(seq_id, args, read_only=(action in _READONLY_ACTIONS))

    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_draft",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary=(
                "Choose a drafting action: writing_sheet_create, writing_sheet_import, "
                "writing_sheet_skip, next_section, commit_section, confirm_action, "
                "discard_action, acknowledge_word_count, gates, or trim_check."
            ),
            essay_id=seq_id,
        )
    ctx = _DraftContext(
        action=action,
        seq_id=seq_id,
        args=args,
        store=store,
        client_capabilities=client_capabilities,
        essay_project_delete_fn=essay_project_delete_fn,
    )
    return handler(ctx)
