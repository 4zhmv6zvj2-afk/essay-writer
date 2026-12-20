"""Unified staged-transaction execution and confirmation dispatch for MCP tools.

Single owner of:
- ``execute_confirmed_payload``: cross-tool execution for confirmed ``pending_tx`` rows
  (``commit_section``, ``approve_plan``, ``writing_sheet_skip``, ``approve_draft``,
  ``delete_project``, ``restore_backup``).
- ``resolve_staged_tx``: unified confirmation/discard dispatcher handling both
  ``pending_tx`` (SQLite-backed) and ``roll_forward`` / ``reopen_module_roll_forward``
  transactions identically across Form Elicitation (``mcp/server_vnext.py``) and chat
  fallback (``mcp/tool_draft.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Literal

from mcp import types

from essay_writer.diagnostics.pack_backup import restore_sequence_backup
from essay_writer.domain.stylometry import recommended_writing_sheet_points
from essay_writer.engine.compiler import CompileError, verify_ready_for_compile
from essay_writer.engine.fsm import (
    WorkflowGateError,
    commit_section,
    compute_phase,
    skip_micro_writing_sheet,
)
from essay_writer.engine.roll_forward import (
    RollForwardStageError,
    execute_roll_forward_payload,
    parse_roll_forward_stage,
)
from essay_writer.mcp.common import (
    format_roll_forward_summary,
    format_student_error,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_str,
    parse_visuals,
    roll_forward_stage_refusal,
    run_two_step_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    ConfirmDecision,
    cleanup_delete_preview_ledger,
    delete_module_delete_action,
    delete_roll_forward_action,
    load_module_delete_action,
    load_roll_forward_action,
    module_delete_snapshot_sha256,
    resolve_module_delete_action,
    resolve_pending_action,
    resolve_roll_forward_action,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import essay_id_error, sequence_number, sequence_numbers
from essay_writer.workspace.vnext_projects import (
    normalize_version_target,
    vnext_project_delete,
)

StagedTxKind = Literal["auto", "pending_tx", "roll_forward", "module_delete"]

_PASSTHROUGH_STAGED_KEYS: tuple[str, ...] = (
    "source_disagreements",
    "plan_evidence_warnings",
    "two_line_check",
    "claim_support_notes",
    "examiner_briefing",
)
_PROMOTED_RESULT_KEYS: tuple[str, ...] = (
    "plan_approved",
    "plan_approved_sha256",
    "recommended_sheet_points",
    "writing_sheet_status",
    "ready",
    "student_approved",
    "draft_approved_for_compile",
    "ir_sha256",
)


def execute_confirmed_payload(
    store: SequenceStore,
    payload: Mapping[str, Any],
    *,
    tx_id: str | None = None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a confirmed ``pending_tx`` payload stored in ``sequence.db``."""
    delete_fn = (
        essay_project_delete_fn if essay_project_delete_fn is not None else vnext_project_delete
    )
    kind = str(payload.get("kind") or "commit_section")
    if kind == "commit_section":
        wc_ack = payload.get("word_count_acknowledged")
        res = commit_section(
            store,
            str(payload["section_id"]),
            str(payload["heading"]),
            str(payload["body_markdown"]),
            actor=payload.get("actor", "assistant"),
            visuals=parse_visuals(payload.get("visuals")),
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
            readiness = verify_ready_for_compile(
                store,
                require_student_approval=False,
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
        approved_sha = store.approve_draft_for_compile(
            readiness.manuscript.ir_sha256, actor="student"
        )
        return {
            "ready": True,
            "student_approved": True,
            "draft_approved_for_compile": True,
            "ir_sha256": approved_sha,
            "phase": compute_phase(
                store,
                word_count_acknowledged=readiness.word_count_acknowledged,
                evaluation=readiness.evaluation,
            ).value,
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
            lambda step, fp: delete_fn(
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


def _scrub_module_delete_resolution(resolution: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(resolution)
    action_data = out.get("action")
    if isinstance(action_data, Mapping):
        clean_action = dict(action_data)
        payload = clean_action.get("payload")
        if isinstance(payload, Mapping):
            clean_action["payload"] = {
                k: v for k, v in payload.items() if k != "internal_preview_fp"
            }
        out["action"] = clean_action
    return out


def _resolve_module_delete_tx(
    *,
    tool: str,
    action: str,
    essay_id: str,
    tx_id: str,
    decision: ConfirmDecision,
    raw_args: Mapping[str, Any],
    elicitation_resolved: bool,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]],
) -> types.CallToolResult:
    cleaned_tx = tx_id.strip() if isinstance(tx_id, str) else ""
    try:
        pending = load_module_delete_action(cleaned_tx) if cleaned_tx else None
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=tool,
            action=action,
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )

    if pending is None or str(pending.payload.get("module") or "") != essay_id:
        return make_result(
            tool=tool,
            action=action,
            ok=False,
            error_code="tx-missing",
            summary="That preview is no longer waiting. Preview the delete request again to continue.",
            essay_id=essay_id,
        )

    internal_preview_fp = pending.payload.get("internal_preview_fp")
    if decision == "confirm":
        legacy_refused = legacy_readonly_refusal(
            tool,
            action,
            None,
            raw_args,
            check_module_versions=essay_id,
        )
        if legacy_refused is not None:
            delete_module_delete_action(cleaned_tx)
            cleanup_delete_preview_ledger(internal_preview_fp)
            return legacy_refused
        archived_refused = version_archived_refusal(
            tool,
            action,
            None,
            raw_args,
            check_essay_id=False,
            check_module_versions=essay_id,
        )
        if archived_refused is not None:
            delete_module_delete_action(cleaned_tx)
            cleanup_delete_preview_ledger(internal_preview_fp)
            return archived_refused

    bound_local_raw = pending.payload.get("local_files")
    bound_local_files = (
        [str(p) for p in bound_local_raw if isinstance(p, str)]
        if isinstance(bound_local_raw, (list, tuple))
        else []
    )

    def _on_confirm(payload: dict[str, Any]) -> dict[str, Any]:
        module = str(payload["module"])
        where = payload.get("where") if isinstance(payload.get("where"), str) else None
        local_paths = payload.get("localPaths")
        local_paths_arg: list[str] | str | None
        if isinstance(local_paths, (list, tuple)):
            local_paths_arg = [str(p) for p in local_paths if isinstance(p, str)]
        elif isinstance(local_paths, str):
            local_paths_arg = local_paths
        else:
            local_paths_arg = None
        effective_local_paths = (
            bound_local_files
            if bound_local_files and where in {"local", "both"}
            else local_paths_arg
        )
        fp = (
            payload["internal_preview_fp"]
            if isinstance(payload.get("internal_preview_fp"), str)
            and payload["internal_preview_fp"].strip()
            else None
        )
        del_res = dict(
            essay_project_delete_fn(
                module=module,
                step="save",
                where=where,
                localPaths=effective_local_paths,
                version=None,
                previewFingerprint=fp,
            )
        )
        if del_res.get("ok") is not True:
            raise ValueError(legacy_summary(del_res, "", "Could not complete that delete request."))
        return {"result": del_res}

    try:
        current_snapshot = (
            module_delete_snapshot_sha256(essay_id, local_files=bound_local_files or None)
            if decision == "confirm"
            else ""
        )
        md_resolution = resolve_module_delete_action(
            cleaned_tx,
            expected_module=essay_id,
            current_snapshot_sha256=current_snapshot,
            decision=decision,
            on_confirm=_on_confirm,
        )
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=tool,
            action=action,
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )

    ok = md_resolution.status in {"confirmed", "discarded"}
    res_data: dict[str, Any] = {
        "staged": False,
        "decision": decision,
        "resolution": _scrub_module_delete_resolution(md_resolution.to_dict()),
        "cancelled": md_resolution.status == "discarded",
    }
    if elicitation_resolved:
        res_data["elicitation_resolved"] = True
    if md_resolution.status == "confirmed" and isinstance(md_resolution.result, Mapping):
        raw_res = md_resolution.result.get("result")
        if isinstance(raw_res, Mapping):
            res_data["result"] = dict(raw_res)
            summary_text = legacy_summary(raw_res, f"Deleted {essay_id}.", f"Deleted {essay_id}.")
        else:
            summary_text = md_resolution.message
    else:
        summary_text = md_resolution.message

    return make_result(
        tool=tool,
        action=action,
        ok=ok,
        error_code=None if ok else f"tx-{md_resolution.status}",
        summary=summary_text,
        essay_id=essay_id,
        data=res_data,
    )


def _resolve_roll_forward_tx(
    *,
    tool: str,
    action: str,
    essay_id: str,
    tx_id: str,
    decision: ConfirmDecision,
    raw_args: Mapping[str, Any],
    override_stage: str | int | None,
    elicitation_resolved: bool,
) -> types.CallToolResult:
    raw_override = override_stage
    if raw_override is None and not elicitation_resolved:
        raw_override = (
            raw_args.get("start_stage")
            if raw_args.get("start_stage") is not None
            else raw_args.get("other_stage")
        )
    other_stage_display = (
        raw_override.strip()
        if isinstance(raw_override, str) and raw_override.strip()
        else (str(raw_override) if raw_override is not None else "")
    )

    parsed_override: int | None = None
    if (
        decision == "confirm"
        and raw_override is not None
        and (not isinstance(raw_override, str) or bool(raw_override.strip()))
    ):
        try:
            parsed_override = parse_roll_forward_stage(raw_override)
        except RollForwardStageError as exc:
            delete_roll_forward_action(tx_id)
            return roll_forward_stage_refusal(tool, action, essay_id, exc)

    ro_parent = SequenceStore.open_readonly(essay_id)
    parent_ms = ro_parent.load_latest_manuscript() if ro_parent.exists() else None
    current_ir = parent_ms.ir_sha256 if parent_ms is not None else ""

    try:
        rf_resolution = resolve_roll_forward_action(
            tx_id,
            expected_parent_id=essay_id,
            current_ir_sha256=current_ir,
            decision=decision,
            on_confirm=lambda payload: execute_roll_forward_payload(
                payload,
                override_stage=parsed_override,
            ),
        )
    except RollForwardStageError as exc:
        delete_roll_forward_action(tx_id)
        return roll_forward_stage_refusal(tool, action, essay_id, exc)
    except Exception as exc:
        delete_roll_forward_action(tx_id)
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=tool,
            action=action,
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )

    ok = rf_resolution.status in {"confirmed", "discarded"}
    res_data: dict[str, Any] = {
        "staged": False,
        "decision": decision,
        "resolution": rf_resolution.to_dict(),
    }
    if elicitation_resolved:
        res_data["elicitation_resolved"] = True
    if other_stage_display:
        res_data["other_stage"] = other_stage_display

    res_payload = rf_resolution.result if isinstance(rf_resolution.result, Mapping) else {}
    rolled = res_payload.get("roll_forward")
    reopened = bool(res_payload.get("reopened_module", False))
    if rf_resolution.status == "confirmed" and isinstance(rolled, Mapping):
        res_data["roll_forward"] = dict(rolled)
        res_data["result"] = dict(rolled)
        res_data["reopened_module"] = reopened
        return make_result(
            tool=tool,
            action=action,
            ok=True,
            summary=format_roll_forward_summary(rolled, reopened_module=reopened),
            essay_id=str(rolled["essay_id"]),
            phase=str(rolled["phase"]),
            data=res_data,
        )

    res_data["cancelled"] = rf_resolution.status == "discarded"
    return make_result(
        tool=tool,
        action=action,
        ok=ok,
        error_code=None if ok else f"tx-{rf_resolution.status}",
        summary=rf_resolution.message,
        essay_id=essay_id,
        phase=compute_phase(ro_parent).value if ro_parent.exists() else None,
        data=res_data,
    )


def _resolve_db_pending_tx(
    *,
    tool: str,
    action: str,
    essay_id: str,
    tx_id: str,
    decision: ConfirmDecision,
    raw_args: Mapping[str, Any],
    note: str,
    elicitation_resolved: bool,
    staged_data: Mapping[str, Any] | None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]],
) -> types.CallToolResult:
    archived_refused = version_archived_refusal(tool, action, essay_id, raw_args)
    if archived_refused is not None:
        return archived_refused

    store = store_for(essay_id, raw_args)
    cleaned_tx = tx_id.strip()
    pending_before = store.load_pending_tx(cleaned_tx) if cleaned_tx else None
    clean_note = note.strip() if isinstance(note, str) and note.strip() else ""
    if not clean_note and not elicitation_resolved:
        clean_note = optional_str(raw_args, "note") or ""

    def _on_confirm(payload: dict[str, Any]) -> dict[str, Any]:
        effective_payload: Mapping[str, Any] = payload
        is_ws_skip = (
            pending_before is not None and pending_before.action == "writing_sheet_skip"
        ) or str(payload.get("kind") or "") == "writing_sheet_skip"
        if is_ws_skip:
            reason_note = clean_note or (
                "" if elicitation_resolved else (optional_str(raw_args, "reason") or "")
            )
            if reason_note and not str(payload.get("reason") or "").strip():
                effective_payload = {**payload, "reason": reason_note}
        return execute_confirmed_payload(
            store,
            effective_payload,
            tx_id=cleaned_tx,
            essay_project_delete_fn=essay_project_delete_fn,
        )

    try:
        resolution = resolve_pending_action(
            store,
            tx_id,
            decision=decision,
            on_confirm=_on_confirm,
        )
    except Exception as exc:
        code, message, next_step = format_student_error(exc)
        return make_result(
            tool=tool,
            action=action,
            ok=False,
            error_code=code,
            summary=message,
            next_step=next_step,
            essay_id=essay_id,
        )

    ok = resolution.status in {"confirmed", "discarded"}
    res_data: dict[str, Any] = {
        "staged": False,
        "decision": decision,
        "resolution": resolution.to_dict(),
    }
    if elicitation_resolved:
        res_data["elicitation_resolved"] = True
    if clean_note:
        res_data["student_note"] = clean_note
    if isinstance(staged_data, Mapping):
        for key in _PASSTHROUGH_STAGED_KEYS:
            if key in staged_data:
                res_data[key] = staged_data[key]
    if isinstance(resolution.result, Mapping):
        for key in _PROMOTED_RESULT_KEYS:
            if key in resolution.result:
                res_data[key] = resolution.result[key]
    elif resolution.status == "discarded":
        resolved_action = resolution.action or pending_before
        action_kind = resolved_action.action if resolved_action is not None else ""
        if action_kind == "approve_plan":
            res_data["plan_approved"] = store.is_plan_approved()
        elif action_kind == "writing_sheet_skip":
            res_data["writing_sheet_status"] = store.get_writing_sheet_status()
        elif action_kind == "approve_draft":
            latest = store.load_latest_manuscript()
            approved = latest is not None and store.is_draft_approved_for_compile(latest.ir_sha256)
            res_data["student_approved"] = approved
            res_data["draft_approved_for_compile"] = approved
            res_data["ready"] = False

    resolved_phase: str | None = None
    if (
        resolution.status == "confirmed"
        and isinstance(resolution.result, Mapping)
        and isinstance(resolution.result.get("phase"), str)
        and resolution.result["phase"]
    ):
        resolved_phase = resolution.result["phase"]
    elif store.db_path.parent.exists() and store.exists():
        resolved_phase = compute_phase(store).value

    return make_result(
        tool=tool,
        action=action,
        ok=ok,
        error_code=None if ok else f"tx-{resolution.status}",
        summary=resolution.message,
        essay_id=essay_id,
        phase=resolved_phase,
        data=res_data,
    )


def resolve_staged_tx(
    *,
    tool: str,
    action: str,
    essay_id: str,
    tx_id: str,
    decision: ConfirmDecision,
    args: Mapping[str, Any] | None = None,
    tx_kind: StagedTxKind = "auto",
    note: str = "",
    override_stage: str | int | None = None,
    elicitation_resolved: bool = False,
    staged_data: Mapping[str, Any] | None = None,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> types.CallToolResult:
    """Resolve a staged ``pending_tx`` or ``roll_forward`` transaction identically across elicitation and chat."""
    raw_args: Mapping[str, Any] = args if isinstance(args, Mapping) else {}
    delete_fn = (
        essay_project_delete_fn if essay_project_delete_fn is not None else vnext_project_delete
    )

    archived_db_refused = version_archived_refusal(
        tool,
        action,
        essay_id,
        raw_args,
        check_essay_id=False,
    )
    if archived_db_refused is not None:
        return archived_db_refused

    resolved_kind: Literal["pending_tx", "roll_forward", "module_delete"]
    if tx_kind == "auto":
        cleaned_tx = tx_id.strip() if isinstance(tx_id, str) else ""
        is_db_pending = False
        if cleaned_tx:
            try:
                ro_check = store_for(essay_id, raw_args, read_only=True)
                if (
                    ro_check.exists()
                    and not ro_check.is_version_archived()
                    and ro_check.load_pending_tx(cleaned_tx) is not None
                ):
                    is_db_pending = True
            except ValueError as exc:
                code, message, next_step = format_student_error(exc)
                return make_result(
                    tool=tool,
                    action=action,
                    ok=False,
                    error_code=code,
                    summary=message,
                    next_step=next_step,
                    essay_id=essay_id,
                )
        rf_pending = None
        if cleaned_tx and not is_db_pending:
            try:
                rf_pending = load_roll_forward_action(cleaned_tx)
            except Exception as exc:
                code, message, next_step = format_student_error(exc)
                return make_result(
                    tool=tool,
                    action=action,
                    ok=False,
                    error_code=code,
                    summary=message,
                    next_step=next_step,
                    essay_id=essay_id,
                )
        if rf_pending is not None and str(rf_pending.payload.get("parent_id") or "") == essay_id:
            resolved_kind = "roll_forward"
        else:
            md_pending = None
            if cleaned_tx and not is_db_pending:
                try:
                    md_pending = load_module_delete_action(cleaned_tx)
                except Exception as exc:
                    code, message, next_step = format_student_error(exc)
                    return make_result(
                        tool=tool,
                        action=action,
                        ok=False,
                        error_code=code,
                        summary=message,
                        next_step=next_step,
                        essay_id=essay_id,
                    )
            if md_pending is not None:
                resolved_kind = "module_delete"
            elif not is_db_pending and sequence_number(essay_id) is None:
                return make_result(
                    tool=tool,
                    action=action,
                    ok=False,
                    error_code="tx-missing",
                    summary="That preview is no longer waiting. Generate a fresh preview to continue.",
                    essay_id=essay_id,
                )
            else:
                resolved_kind = "pending_tx"
    else:
        resolved_kind = tx_kind

    if resolved_kind == "module_delete":
        return _resolve_module_delete_tx(
            tool=tool,
            action=action,
            essay_id=essay_id,
            tx_id=tx_id,
            decision=decision,
            raw_args=raw_args,
            elicitation_resolved=elicitation_resolved,
            essay_project_delete_fn=delete_fn,
        )

    if resolved_kind == "roll_forward":
        return _resolve_roll_forward_tx(
            tool=tool,
            action=action,
            essay_id=essay_id,
            tx_id=tx_id,
            decision=decision,
            raw_args=raw_args,
            override_stage=override_stage,
            elicitation_resolved=elicitation_resolved,
        )

    return _resolve_db_pending_tx(
        tool=tool,
        action=action,
        essay_id=essay_id,
        tx_id=tx_id,
        decision=decision,
        raw_args=raw_args,
        note=note,
        elicitation_resolved=elicitation_resolved,
        staged_data=staged_data,
        essay_project_delete_fn=delete_fn,
    )
