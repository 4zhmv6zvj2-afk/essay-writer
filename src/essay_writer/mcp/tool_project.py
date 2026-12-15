"""Handler and project discovery helpers for the ``essay_project`` MCP tool."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer.engine.fsm import compute_phase, resume_status
from essay_writer.mcp.common import (
    coerce_bool,
    handle_roll_forward_request,
    legacy_next_step,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_str,
    require_str,
    run_two_step_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import build_confirmation_prompt, stage_pending_action
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
)
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SETUP_DIRNAME,
    essay_dir,
    essay_id_error,
    is_archived,
    sequence_dir,
    sequence_numbers,
    workspace_root,
)
from essay_writer.workspace.sequence_handoff import essay_handoff
from essay_writer.workspace.vnext_projects import (
    archive_module_direct,
    canonical_version_number,
    normalize_version_target,
    unarchive_module_direct,
)
from essay_writer.workspace.vnext_projects import (
    vnext_project_delete as essay_project_delete,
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
    seen_ids: set[str] = set()
    seen_realpaths: set[Path] = set()
    for mod_dir in sorted(essay_root.iterdir(), key=lambda p: p.name):
        if mod_dir.is_symlink() or not mod_dir.is_dir() or not ESSAY_ID.fullmatch(mod_dir.name):
            continue
        if module and mod_dir.name != module:
            continue
        archived = is_archived(mod_dir.name, folder=mod_dir)
        if view != "all" and archived != want_archived:
            continue

        found_versions = False
        versions_dir = mod_dir / "versions"
        if versions_dir.is_dir() and not versions_dir.is_symlink():
            numbered: list[tuple[int, Path]] = []
            for child in versions_dir.iterdir():
                if child.is_symlink() or not child.is_dir():
                    continue
                ver_num = canonical_version_number(child.name)
                if ver_num is None:
                    continue
                numbered.append((ver_num, child))
            numbered.sort(key=lambda item: (item[0], item[1].name))
            for ver_num, child in numbered:
                seq_id = f"{mod_dir.name}-{ver_num}"
                resolved_child = child.resolve()
                if seq_id in seen_ids or resolved_child in seen_realpaths:
                    continue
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
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)
                    found_versions = True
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
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)
                    found_versions = True

        if not found_versions and is_legacy_readonly_folder(mod_dir):
            resolved_mod = mod_dir.resolve()
            if mod_dir.name not in seen_ids and resolved_mod not in seen_realpaths:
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
                seen_ids.add(mod_dir.name)
                seen_realpaths.add(resolved_mod)

    return projects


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
    refused = legacy_readonly_refusal(
        "essay_project",
        ctx.action,
        seq_id,
        ctx.args,
        extra_ids=(module_arg,),
        check_module_versions=module_arg,
    )
    if refused is not None:
        return refused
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
    refused = legacy_readonly_refusal("essay_project", ctx.action, seq_id, ctx.args)
    if refused is not None:
        return refused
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
    refused = legacy_readonly_refusal(
        "essay_project",
        ctx.action,
        ctx.essay_id or archive_module,
        ctx.args,
        extra_ids=(archive_module,),
        check_module_versions=archive_module,
    )
    if refused is not None:
        return refused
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
    refused = legacy_readonly_refusal(
        "essay_project",
        ctx.action,
        ctx.essay_id or unarchive_module,
        ctx.args,
        extra_ids=(unarchive_module,),
        check_module_versions=unarchive_module,
    )
    if refused is not None:
        return refused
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
    refused = legacy_readonly_refusal(
        "essay_project",
        ctx.action,
        target_seq_id,
        ctx.args,
        extra_ids=(norm_version, delete_module),
        check_module_versions=None if target_seq_id else delete_module,
    )
    if refused is not None:
        return refused
    archived_refused = version_archived_refusal(
        "essay_project",
        ctx.action,
        target_seq_id,
        ctx.args,
        check_module_versions=None if target_seq_id else delete_module,
    )
    if archived_refused is not None:
        return archived_refused
    requested_step = optional_str(ctx.args, "step")
    preview_fp = optional_str(ctx.args, "previewFingerprint")
    confirmed_module_delete = (
        target_seq_id is None
        and (coerce_bool(ctx.args.get("confirm"), default=False) or requested_step == "save")
        and preview_fp is not None
    )

    if confirmed_module_delete:
        res = dict(
            ctx.essay_project_delete_fn(
                module=delete_module,
                step="save",
                where=where,
                localPaths=local_paths_arg,
                version=None,
                previewFingerprint=preview_fp,
            )
        )
        ok = res.get("ok") is True
        return make_result(
            tool="essay_project",
            action=ctx.action,
            ok=ok,
            error_code=None if ok else "delete-confirm-failed",
            summary=legacy_summary(
                res,
                f"Deleted {delete_module}.",
                "Could not delete that item.",
            ),
            next_step=legacy_next_step(res, "Preview the delete request first, then confirm."),
            essay_id=None,
            data={"result": res},
        )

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

    return make_result(
        tool="essay_project",
        action=ctx.action,
        ok=True,
        summary=(
            f"Ready to delete {delete_module}. Confirm explicitly before permanently removing it."
        ),
        data={
            "needs_confirmation": True,
            "preview_summary": diff_summary,
            "previewFingerprint": optional_str(preview, "previewFingerprint"),
        },
    )


def _action_handoff(ctx: _ProjectContext) -> types.CallToolResult:
    refused = legacy_readonly_refusal("essay_project", ctx.action, ctx.essay_id, ctx.args)
    if refused is not None:
        return refused
    if ctx.action == "export":
        archived_refused = version_archived_refusal(
            "essay_project", ctx.action, ctx.essay_id, ctx.args
        )
        if archived_refused is not None:
            return archived_refused
    archive_path = optional_str(ctx.args, "archive_path")
    res = run_two_step_action(
        lambda step, _fp: (
            ctx.essay_handoff_fn(
                action=ctx.action,
                step=step,
                essay_id=ctx.essay_id,
                archive_path=archive_path,
                reject_legacy_versions=True,
            )
            if ctx.essay_handoff_fn is essay_handoff
            else ctx.essay_handoff_fn(
                action=ctx.action,
                step=step,
                essay_id=ctx.essay_id,
                archive_path=archive_path,
            )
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
