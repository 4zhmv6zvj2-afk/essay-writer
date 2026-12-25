"""Handler and project discovery helpers for the ``essay_project`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from mcp import types

from essay_writer.engine.fsm import compute_phase, resume_status
from essay_writer.install.mac_handoff import (
    mac_deliverables_dir,
    recommended_mac_handoff_dir,
)
from essay_writer.mcp.common import (
    handle_roll_forward_request,
    legacy_next_step,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    run_two_step_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    stage_module_delete_action,
    stage_pending_action,
)
from essay_writer.mcp.elicitation import build_confirmation_prompt
from essay_writer.mcp.project_discovery import discover_projects as _discover_projects
from essay_writer.mcp.tx_snapshots import module_delete_snapshot_sha256
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.lexical_guards import validate_lexical_local_delete_path
from essay_writer.workspace.paths import (
    essay_dir,
    essay_id_error,
    is_archived,
    sequence_dir,
    sequence_numbers,
)
from essay_writer.workspace.sequence_handoff import essay_handoff
from essay_writer.workspace.vnext_projects import (
    LOCAL_SUFFIXES,
    archive_module_direct,
    normalize_version_target,
    parse_sequence_id,
    unarchive_module_direct,
)
from essay_writer.workspace.vnext_projects import (
    vnext_project_delete as essay_project_delete,
)


@dataclass(frozen=True, slots=True)
class _ProjectContext:
    action: str
    args: Mapping[str, Any]
    essay_id: str | None
    client_capabilities: Mapping[str, Any] | None
    resume_status_fn: Callable[..., Any]
    essay_project_delete_fn: Callable[..., Mapping[str, Any]]
    essay_handoff_fn: Callable[..., Mapping[str, Any]]


def _action_list(ctx: _ProjectContext) -> types.CallToolResult:
    view = optional_str(ctx.args, "view") or "continue"
    if view not in {"continue", "archive", "delete", "unarchive", "all"}:
        return make_result(
            tool="essay_project",
            action=ctx.action,
            ok=False,
            error_code="invalid-mode",
            summary="Choose list view 'continue', 'archive', 'delete', 'unarchive', or 'all'.",
            essay_id=ctx.essay_id,
        )
    module = optional_str(ctx.args, "module")
    projects = _discover_projects(view=view, module=module)
    current_count = sum(1 for item in projects if item.get("format") == "current")
    archived_version_count = sum(
        1
        for item in projects
        if item.get("format") == "current" and item.get("version_archived") is True
    )
    legacy_count = sum(1 for item in projects if item.get("format") == "previous_version_readonly")
    if not projects:
        summary = "No essay projects found yet. Tell me your module code to start a new essay."
    elif legacy_count > 0 and current_count > 0:
        summary = (
            f"Found {len(projects)} essay project(s): {current_count} current and "
            f"{legacy_count} from a previous version (kept read-only)."
        )
    elif legacy_count > 0:
        summary = f"Found {legacy_count} essay project(s) from a previous version (kept read-only)."
    elif archived_version_count > 0:
        summary = (
            f"Found {current_count} essay project(s) "
            f"({archived_version_count} completed and archived)."
        )
    else:
        summary = f"Found {current_count} essay project(s)."
    return make_result(
        tool="essay_project",
        action=ctx.action,
        ok=True,
        summary=summary,
        essay_id=ctx.essay_id,
        data={"projects": projects, "view": view},
        extra={"projects": projects},
    )


def _action_create(ctx: _ProjectContext) -> types.CallToolResult:
    module_arg = require_str(ctx.args, "module", "a module code (for example URB7010)")
    mod_err = essay_id_error(module_arg)
    if mod_err:
        raise ValueError(mod_err)
    if is_archived(module_arg):
        raise ValueError(f"{module_arg} is archived. Unarchive it before creating a new essay.")
    number = ctx.args.get("number")
    if isinstance(number, int) and not isinstance(number, bool) and number >= 1:
        seq_num = number
    else:
        existing_nums = sequence_numbers(module_arg)
        seq_num = (max(existing_nums) + 1) if existing_nums else 1
    seq_id = f"{module_arg}-{seq_num}"
    folder = sequence_dir(module_arg, seq_num)
    archived_refused = version_archived_refusal("essay_project", ctx.action, seq_id, ctx.args)
    if archived_refused is not None:
        return archived_refused
    mod_dir = essay_dir(module_arg)
    if mod_dir.is_symlink() or folder.parent.is_symlink() or folder.is_symlink():
        raise OSError("Essay project folders cannot be symlinks.")
    refuse_repo_write(folder)
    folder.mkdir(parents=True, exist_ok=True)
    store = store_for(seq_id, ctx.args)
    store.initialize()
    phase = compute_phase(store).value
    return make_result(
        tool="essay_project",
        action=ctx.action,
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


def _action_resume(ctx: _ProjectContext) -> types.CallToolResult:
    seq_id = require_str(ctx.args, "essay_id", "an essay ID")
    store = store_for(seq_id, ctx.args, read_only=True)
    snapshot = ctx.resume_status_fn(store)
    return make_result(
        tool="essay_project",
        action=ctx.action,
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


def _action_clone(ctx: _ProjectContext) -> types.CallToolResult:
    return handle_roll_forward_request(
        "essay_project",
        ctx.action,
        ctx.args,
        client_capabilities=ctx.client_capabilities,
        require_docx=False,
        require_module=True,
    )


def _action_archive(ctx: _ProjectContext) -> types.CallToolResult:
    archive_module = require_str(ctx.args, "module", "a module code")
    res = archive_module_direct(archive_module)
    ok = res.get("ok") is True
    return make_result(
        tool="essay_project",
        action=ctx.action,
        ok=ok,
        error_code=None if ok else str(res.get("refused") or "archive-failed"),
        summary=legacy_summary(
            res, f"Archived {archive_module}.", f"Could not archive {archive_module}."
        ),
        next_step=legacy_next_step(res, "Check the module code and try archiving again."),
        data={"result": res},
    )


def _action_unarchive(ctx: _ProjectContext) -> types.CallToolResult:
    unarchive_module = require_str(ctx.args, "module", "a module code")
    res = unarchive_module_direct(unarchive_module)
    ok = res.get("ok") is True
    return make_result(
        tool="essay_project",
        action=ctx.action,
        ok=ok,
        error_code=None if ok else str(res.get("refused") or "unarchive-failed"),
        summary=legacy_summary(
            res,
            f"Restored {unarchive_module} from archive.",
            f"Could not restore {unarchive_module}.",
        ),
        next_step=legacy_next_step(res, "Check the archived module code and try restoring again."),
        data={"result": res},
    )


def _action_delete(ctx: _ProjectContext) -> types.CallToolResult:
    delete_module = require_str(ctx.args, "module", "a module code")
    where = optional_str(ctx.args, "where")
    local_paths = ctx.args.get("localPaths")
    local_paths_arg = local_paths if isinstance(local_paths, (list, str)) else None
    version = optional_str(ctx.args, "version")
    norm_version: str | None = None
    if version is not None:
        norm_version = normalize_version_target(delete_module, version)
        if norm_version is None:
            raise ValueError(
                f"{version} is not a valid version for {delete_module}. "
                f"Give a version such as 1 or {delete_module}-1."
            )
    norm_essay_id: str | None = None
    if ctx.essay_id is not None:
        norm_essay_id = normalize_version_target(delete_module, ctx.essay_id)
        if norm_essay_id is None:
            raise ValueError(
                f"{ctx.essay_id} is not a valid version for {delete_module}. "
                f"Give a version such as {delete_module}-1."
            )
    if norm_essay_id is not None and norm_version is not None and norm_essay_id != norm_version:
        raise ValueError(
            f"Conflicting essay targets ({norm_essay_id} vs {norm_version}). "
            "Specify only one version to delete."
        )
    target_seq_id = norm_version or norm_essay_id
    effective_version = target_seq_id
    if local_paths_arg is not None:
        raw_items = (
            [local_paths_arg]
            if isinstance(local_paths_arg, str)
            else [item for item in local_paths_arg if isinstance(item, str)]
        )
        parsed_target = parse_sequence_id(target_seq_id) if target_seq_id else None
        lexical_roots = [
            sequence_dir(delete_module, parsed_target[1])
            if parsed_target is not None
            else essay_dir(delete_module)
        ]
        for mac_root in (mac_deliverables_dir(), recommended_mac_handoff_dir()):
            if mac_root is not None:
                lexical_roots.append(mac_root)
        for item in raw_items:
            _lp, lp_err = validate_lexical_local_delete_path(
                item.strip(),
                allowed_roots=lexical_roots,
                suffixes=LOCAL_SUFFIXES,
            )
            if lp_err is not None:
                return make_result(
                    tool="essay_project",
                    action=ctx.action,
                    ok=False,
                    error_code="delete-preview-failed",
                    summary=lp_err,
                    next_step="Check the path and try again.",
                    essay_id=target_seq_id,
                    data={"result": {"ok": False, "refused": "local-paths", "reason": lp_err}},
                )
    archived_refused = version_archived_refusal(
        "essay_project",
        ctx.action,
        target_seq_id,
        ctx.args,
        check_module_versions=None if target_seq_id else delete_module,
    )
    if archived_refused is not None:
        return archived_refused

    preview = ctx.essay_project_delete_fn(
        module=delete_module,
        step="preview",
        where=where,
        localPaths=local_paths_arg,
        version=effective_version,
    )
    if preview.get("ok") is not True:
        return make_result(
            tool="essay_project",
            action=ctx.action,
            ok=False,
            error_code="delete-preview-failed",
            summary=legacy_summary(preview, "", "Could not prepare that delete request."),
            next_step=legacy_next_step(
                preview, "Check the module name and what you want removed, then try again."
            ),
            essay_id=target_seq_id,
            data={"result": preview},
        )

    diff_summary = legacy_summary(
        preview, f"Delete {target_seq_id or delete_module}", "Could not delete that item."
    )
    if target_seq_id:
        store = store_for(target_seq_id, ctx.args)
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
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
        return make_result(
            tool="essay_project",
            action=ctx.action,
            ok=True,
            summary=(
                f"Ready to delete {target_seq_id}. Confirm to permanently remove it, or discard to keep it."
            ),
            essay_id=target_seq_id,
            data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
        )

    raw_local_files = preview.get("local_files")
    preview_local_files = (
        [str(p) for p in raw_local_files if isinstance(p, str)]
        if isinstance(raw_local_files, list)
        else []
    )
    internal_preview_fp = optional_str(preview, "previewFingerprint")
    mod_payload: dict[str, Any] = {
        "kind": "delete_module",
        "module": delete_module,
        "where": where,
        "localPaths": local_paths_arg,
    }
    if preview_local_files:
        mod_payload["local_files"] = preview_local_files
    if internal_preview_fp is not None:
        mod_payload["internal_preview_fp"] = internal_preview_fp

    pending = stage_module_delete_action(
        module=delete_module,
        summary=f"Delete module {delete_module}",
        diff_preview=diff_summary,
        base_ir_sha256=module_delete_snapshot_sha256(
            delete_module,
            local_files=preview_local_files or None,
        ),
        payload=mod_payload,
    )
    prompt = build_confirmation_prompt(pending, ctx.client_capabilities)
    return make_result(
        tool="essay_project",
        action=ctx.action,
        ok=True,
        summary=(
            f"Ready to delete {delete_module}. Confirm to permanently remove it, or discard to keep it."
        ),
        essay_id=delete_module,
        data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
    )


def _action_handoff(ctx: _ProjectContext) -> types.CallToolResult:
    if ctx.action == "export":
        archived_refused = version_archived_refusal(
            "essay_project", ctx.action, ctx.essay_id, ctx.args
        )
        if archived_refused is not None:
            return archived_refused
    archive_path = optional_str(ctx.args, "archive_path")
    res = run_two_step_action(
        lambda step, _fp: ctx.essay_handoff_fn(
            action=ctx.action,
            step=step,
            essay_id=ctx.essay_id,
            archive_path=archive_path,
        ),
        requested_step=optional_str(ctx.args, "step"),
        auto_save=False,
    )
    ok = res.get("ok") is True
    fallback = (
        "Exported your essay handoff bundle."
        if ctx.action == "export"
        else "Imported your essay handoff bundle."
    )
    return make_result(
        tool="essay_project",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(res, fallback, f"Could not {ctx.action} that essay."),
        next_step=legacy_next_step(
            res, f"Check the essay ID or archive path and try {ctx.action} again."
        ),
        essay_id=ctx.essay_id,
        data={"result": res},
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_ProjectContext], types.CallToolResult]]] = {
    "list": _action_list,
    "create": _action_create,
    "resume": _action_resume,
    "clone": _action_clone,
    "archive": _action_archive,
    "unarchive": _action_unarchive,
    "delete": _action_delete,
    "export": _action_handoff,
    "import": _action_handoff,
}


def handle_project(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    resume_status_fn: Callable[..., Any] = resume_status,
    essay_project_delete_fn: Callable[..., Mapping[str, Any]] = essay_project_delete,
    essay_handoff_fn: Callable[..., Mapping[str, Any]] = essay_handoff,
) -> types.CallToolResult:
    """Handle all ``essay_project`` actions."""
    action = require_str(args, "action")
    essay_id = optional_str(args, "essay_id")
    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_project",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary=(
                "Choose a project action: list, create, resume, clone, archive, unarchive, "
                "delete, export, or import."
            ),
        )
    ctx = _ProjectContext(
        action=action,
        args=args,
        essay_id=essay_id,
        client_capabilities=client_capabilities,
        resume_status_fn=resume_status_fn,
        essay_project_delete_fn=essay_project_delete_fn,
        essay_handoff_fn=essay_handoff_fn,
    )
    return handler(ctx)
