"""Handler and diagnostics/snapshot helpers for the ``essay_system`` MCP tool."""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from mcp import types

from essay_writer import __version__
from essay_writer.diagnostics import incident as diagnostics_incident
from essay_writer.diagnostics import redaction
from essay_writer.diagnostics.pack_backup import (
    create_sequence_backup,
    list_sequence_backups,
    verify_sequence_backup,
)
from essay_writer.diagnostics.vnext_health import vnext_essay_health as essay_health
from essay_writer.domain.ir import SCHEMA_VERSION
from essay_writer.install.mac_handoff import copy_deliverable_to_mac
from essay_writer.install.setup import essay_setup
from essay_writer.install.update import apply_update, check_update
from essay_writer.mcp.common import (
    coerce_bool,
    confine_db_path_for_sequence,
    legacy_next_step,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_db_path,
    optional_str,
    require_str,
    run_two_step_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import (
    build_confirmation_prompt,
    extract_capabilities_mapping,
    stage_pending_action,
    supports_elicitation,
)
from essay_writer.mcp.popup_copy import restore_backup_popup_body
from essay_writer.mcp.schemas import REVIEWER_TOOL_NAMES, WRITER_TOOL_NAMES
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    is_legacy_readonly_folder,
)
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.paths import (
    SETUP_DIRNAME,
    confine,
    module_code,
    refuse_absolute_symlink_chain,
    refuse_internal_volume,
    refuse_symlink_chain,
    work_dir,
    workspace_root,
)
from essay_writer.workspace.setup_store import SETUP_SENSITIVE_FILES
from essay_writer.workspace.ui_language import (
    UiLanguage,
    load_ui_language,
    save_ui_language,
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

_PRE_UPDATE_FORMAT_NOTICE: Final[str] = (
    "Heads-up before updating: please finish any in-progress older-format essays (or save your "
    "Word drafts) first, because new essays use the new single-database format and older essay "
    "folders remain safely untouched as read-only."
)

_MCP_PROTOCOL_VERSION_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9A-Za-z._-]{1,32}$")
_STANDARD_CAPABILITY_KEYS: Final[tuple[str, ...]] = ("elicitation", "sampling", "roots", "tasks")
_EXTENSION_CAPABILITY_KEYS: Final[tuple[str, ...]] = ("experimental", "extensions")
_CAPABILITY_SUBKEY_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_EXTENSION_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
_WINDOWS_DRIVE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:(?:[/\\]|$)")
_SECRET_LIKE_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:bearer|(?:sk|pk)[_-]|xai-|aiza|ya29\.|gocspx-|gh[pousr]_|github_pat_|(?:akia|asia)[0-9a-z]{12,}|xox[abposr]-)",
    re.IGNORECASE,
)
_MAX_CAPABILITY_DEPTH: Final[int] = 4
_MAX_CAPABILITY_NODES: Final[int] = 64
_MAX_EXTENSION_KEYS: Final[int] = 64


def _sanitize_mcp_protocol_version(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not _MCP_PROTOCOL_VERSION_RE.fullmatch(cleaned):
        return None
    return cleaned


def _is_safe_capability_subkey(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    if not _CAPABILITY_SUBKEY_RE.fullmatch(key) or ".." in key:
        return False
    if _SECRET_LIKE_KEY_RE.search(key):
        return False
    if any(tok in key.casefold() for tok in _SENSITIVE_KEY_TOKENS):
        return False
    return redaction.scrub(key) == key


def _is_safe_extension_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    if not _EXTENSION_KEY_RE.fullmatch(key):
        return False
    if key.startswith("/") or ".." in key or "://" in key or _WINDOWS_DRIVE_RE.match(key):
        return False
    if _SECRET_LIKE_KEY_RE.search(key):
        return False
    if any(tok in key.casefold() for tok in _SENSITIVE_KEY_TOKENS):
        return False
    return redaction.scrub(key) == key


def _scrub_capability_shape(
    value: Mapping[str, Any],
    *,
    depth: int = 0,
    budget: list[int] | None = None,
) -> dict[str, Any]:
    if depth >= _MAX_CAPABILITY_DEPTH:
        return {}
    remaining = budget if budget is not None else [_MAX_CAPABILITY_NODES]
    cleaned: dict[str, Any] = {}
    for k, v in value.items():
        if remaining[0] <= 0:
            break
        remaining[0] -= 1
        if not _is_safe_capability_subkey(k):
            continue
        if isinstance(v, Mapping):
            cleaned[k] = _scrub_capability_shape(v, depth=depth + 1, budget=remaining)
        elif isinstance(v, bool) or v is None:
            cleaned[k] = v
    return cleaned


def _sanitize_mcp_client_capabilities(
    client_capabilities: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Project declared MCP ClientCapabilities to a privacy-safe structural summary."""
    caps = extract_capabilities_mapping(client_capabilities)
    if caps is None:
        return None
    sanitized: dict[str, Any] = {}
    node_budget = [_MAX_CAPABILITY_NODES]
    for key in _STANDARD_CAPABILITY_KEYS:
        if key not in caps:
            continue
        val = caps[key]
        if isinstance(val, Mapping):
            sanitized[key] = _scrub_capability_shape(val, budget=node_budget)
        elif isinstance(val, bool):
            sanitized[key] = val
    for key in _EXTENSION_CAPABILITY_KEYS:
        val = caps.get(key)
        if isinstance(val, Mapping):
            names = sorted(
                k
                for k in itertools.islice(val.keys(), _MAX_EXTENSION_KEYS)
                if _is_safe_extension_key(k)
            )
            if names:
                sanitized[key] = names
    return sanitized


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


@dataclass(frozen=True, slots=True)
class _SystemContext:
    action: str
    args: Mapping[str, Any]
    essay_id: str | None
    client_capabilities: Mapping[str, Any] | None
    protocol_version: str | None
    essay_setup_fn: Callable[..., Mapping[str, Any]]
    check_update_fn: Callable[[], Mapping[str, Any]]
    apply_update_fn: Callable[..., Mapping[str, Any]]


def _action_health(ctx: _SystemContext) -> types.CallToolResult:
    health_res = dict(essay_health())
    health_res["mcp_protocol_version"] = _sanitize_mcp_protocol_version(ctx.protocol_version)
    health_res["mcp_client_capabilities"] = _sanitize_mcp_client_capabilities(
        ctx.client_capabilities
    )
    health_res["mcp_form_elicitation"] = supports_elicitation(ctx.client_capabilities)
    health_res["ui_language"] = load_ui_language()
    alive = health_res.get("alive") is True
    summary = (
        "Essay Writer is healthy and ready to use."
        if alive
        else "Essay Writer found a setup issue that needs attention."
    )
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=alive,
        summary=summary,
        next_step=None if alive else "Run setup or pack a support zip to inspect the issue.",
        essay_id=ctx.essay_id,
        data={"health": health_res},
    )


def _action_setup(ctx: _SystemContext) -> types.CallToolResult:
    install_gb = coerce_bool(ctx.args.get("install_grokbuild"), default=False)
    app_path = optional_str(ctx.args, "app_path")
    kb1_path = optional_str(ctx.args, "kb1_path")
    consensus_api_key = optional_str(ctx.args, "consensus_api_key")
    unpaywall_email = optional_str(ctx.args, "unpaywall_email")
    openalex_api_key = optional_str(ctx.args, "openalex_api_key")
    ack_skipped = coerce_bool(ctx.args.get("acknowledge_skipped_searches"), default=False)
    consensus_plan = optional_str(ctx.args, "consensus_plan")
    setup_res = run_two_step_action(
        lambda step, _fp: ctx.essay_setup_fn(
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
        requested_step=optional_str(ctx.args, "step"),
        auto_save=False,
    )
    ok = setup_res.get("ok") is True
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=ok,
        summary=legacy_summary(
            setup_res, "Saved your Essay Writer setup.", "Could not update setup right now."
        ),
        next_step=legacy_next_step(
            setup_res, "Check the workspace folder settings and try setup again."
        ),
        data={"setup": setup_res},
    )


def _action_update(ctx: _SystemContext) -> types.CallToolResult:
    mode = optional_str(ctx.args, "mode") or "check"
    if mode == "check":
        check_res = ctx.check_update_fn()
        ok = check_res.get("ok") is True
        data_out: dict[str, Any] = {"update": check_res}
        if ok and check_res.get("update_available") is True:
            latest = check_res.get("latest") or "a newer version"
            summary = (
                f"Update available: {latest}. {_PRE_UPDATE_FORMAT_NOTICE} "
                "Ask me to apply the update whenever you are ready."
            )
            data_out["pre_update_notice"] = _PRE_UPDATE_FORMAT_NOTICE
        elif ok:
            summary = f"You are already on the latest version ({__version__})."
        else:
            summary = "Could not check for updates right now. Check your internet connection and try again."
        return make_result(
            tool="essay_system",
            action=ctx.action,
            ok=ok,
            summary=summary,
            data=data_out,
        )
    if mode == "apply":
        if not coerce_bool(ctx.args.get("confirm"), default=False):
            preview = ctx.check_update_fn()
            return make_result(
                tool="essay_system",
                action=ctx.action,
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
        apply_res = ctx.apply_update_fn(
            force=coerce_bool(ctx.args.get("force"), default=False),
            verify_signature=coerce_bool(ctx.args.get("verify_signature"), default=False),
        )
        ok = apply_res.get("ok") is True
        summary = (
            "Essay Writer updated cleanly. Restart or reload your chat app to use the new version."
            if ok
            else "The update could not be applied right now. Your essays were not changed."
        )
        return make_result(
            tool="essay_system",
            action=ctx.action,
            ok=ok,
            summary=summary,
            data={"update": apply_res},
        )
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=False,
        error_code="invalid-mode",
        summary="Choose update mode 'check' or 'apply'.",
    )


def _action_backups(ctx: _SystemContext) -> types.CallToolResult:
    seq_id = require_str(ctx.args, "essay_id", "an essay ID")
    refused = legacy_readonly_refusal("essay_system", ctx.action, seq_id, ctx.args)
    if refused is not None:
        return refused
    mode = optional_str(ctx.args, "mode") or "list"
    if mode == "create":
        archived_refused = version_archived_refusal("essay_system", ctx.action, seq_id, ctx.args)
        if archived_refused is not None:
            return archived_refused
        db_override = confine_db_path_for_sequence(seq_id, optional_db_path(ctx.args))
        reason = optional_str(ctx.args, "reason") or "manual"
        created = create_sequence_backup(seq_id, db_path=db_override, reason=reason)
        return make_result(
            tool="essay_system",
            action=ctx.action,
            ok=True,
            summary=f"Saved backup snapshot {created['snapshot_id']} for {seq_id}.",
            essay_id=seq_id,
            data=created,
        )
    if mode == "list":
        db_override = confine_db_path_for_sequence(seq_id, optional_db_path(ctx.args))
        snaps = list_sequence_backups(seq_id, db_path=db_override)
        summary = (
            f"Found {len(snaps)} saved backup snapshot(s) for {seq_id}."
            if snaps
            else f"No backup snapshots are saved yet for {seq_id}."
        )
        return make_result(
            tool="essay_system",
            action=ctx.action,
            ok=True,
            summary=summary,
            essay_id=seq_id,
            data={"snapshots": snaps},
        )
    if mode == "restore":
        archived_refused = version_archived_refusal("essay_system", ctx.action, seq_id, ctx.args)
        if archived_refused is not None:
            return archived_refused
        db_override = confine_db_path_for_sequence(seq_id, optional_db_path(ctx.args))
        snapshot_id = require_str(ctx.args, "snapshot", "the backup snapshot name to restore")
        verified = verify_sequence_backup(seq_id, snapshot_id, db_path=db_override)
        store = store_for(seq_id, ctx.args)
        lang = load_ui_language()
        manifest = verified.get("manifest")
        created_at = manifest.get("created_at") if isinstance(manifest, Mapping) else None
        popup_summary, diff_preview = restore_backup_popup_body(
            lang=lang,
            essay_id=seq_id,
            created_at=created_at,
        )
        pending = stage_pending_action(
            store,
            action="restore_backup",
            summary=popup_summary,
            diff_preview=diff_preview,
            payload={
                "kind": "restore_backup",
                "snapshot": snapshot_id,
                "essay_id": seq_id,
                "created_at": str(created_at) if isinstance(created_at, str) else "",
                "sequence_db_sha256": verified["sequence_db_sha256"],
            },
        )
        prompt = build_confirmation_prompt(pending, ctx.client_capabilities, ui_language=lang)
        return make_result(
            tool="essay_system",
            action=ctx.action,
            ok=True,
            summary=(
                f"Ready to restore backup for {seq_id}. "
                "Confirm to overwrite the current draft state, or discard to keep your current draft."
            ),
            essay_id=seq_id,
            data={"staged": True, "tx_id": pending.tx_id, "confirmation": prompt},
        )
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=False,
        error_code="invalid-mode",
        summary="Choose backups mode 'create', 'list', or 'restore'.",
        essay_id=seq_id,
    )


def _action_support_bundle(ctx: _SystemContext) -> types.CallToolResult:
    ws_root = workspace_root()
    ws_resolved = ws_root.resolve()
    dest_raw = optional_str(ctx.args, "output_path")
    if dest_raw is not None:
        if "\x00" in dest_raw or "\n" in dest_raw or "\r" in dest_raw:
            raise ValueError("That support bundle path is not valid.")
        if any(part == ".." for part in dest_raw.replace("\\", "/").split("/")):
            raise ValueError("Support bundle paths cannot climb out of the workspace.")
        raw_dest = Path(dest_raw).expanduser()
        if raw_dest.is_absolute():
            refuse_absolute_symlink_chain(raw_dest)
            dest = raw_dest
        else:
            if ws_root.is_symlink():
                raise OSError("Workspace folder cannot be a symlink.")
            refuse_symlink_chain(ws_root / dest_raw, ws_root)
            dest = confine(ws_root, dest_raw)
        refuse_repo_write(dest)
        dest_resolved = dest.resolve()
        if not dest_resolved.is_relative_to(ws_resolved):
            raise ValueError(
                "Support bundles can only be saved inside your Essay Writer workspace folder."
            )
        rel_parts = dest_resolved.relative_to(ws_resolved).parts
        if not rel_parts or any(part.startswith(".") for part in rel_parts):
            raise ValueError("Support bundles cannot overwrite hidden files or dot-directories.")
        dest_folded = dest_resolved.name.strip().casefold()
        if (
            dest_resolved.suffix.casefold() != ".zip"
            or dest_folded == SEQUENCE_DB_NAME
            or dest_folded.startswith(f"{SEQUENCE_DB_NAME}-")
            or dest_folded in {".sequence.db.lock", "incident.jsonl", *SETUP_SENSITIVE_FILES}
        ):
            raise ValueError("Support bundles must be saved as a .zip file inside your workspace.")
        cur_ancestor = dest_resolved.parent
        while True:
            if is_legacy_readonly_folder(cur_ancestor):
                raise ValueError(
                    "Cannot write a support bundle into a read-only previous-version folder."
                )
            ancestor_db = cur_ancestor / SEQUENCE_DB_NAME
            if ancestor_db.is_file() and not ancestor_db.is_symlink():
                try:
                    ro_parent = SequenceStore.open_readonly(
                        cur_ancestor.name or "check", db_path=ancestor_db
                    )
                    if ro_parent.is_version_archived():
                        raise ValueError(
                            "Cannot write a support bundle into an archived essay version folder."
                        )
                except ValueError:
                    raise
                except OSError:
                    pass
            if cur_ancestor == ws_resolved or cur_ancestor.parent == cur_ancestor:
                break
            cur_ancestor = cur_ancestor.parent
    else:
        dest = ws_root / diagnostics_incident.BUNDLE_NAME
        refuse_absolute_symlink_chain(dest)
        refuse_repo_write(dest)

    snap_db = (
        confine_db_path_for_sequence(ctx.essay_id, optional_db_path(ctx.args))
        if ctx.essay_id is not None
        else None
    )
    if ctx.essay_id is None and optional_db_path(ctx.args) is not None:
        raise ValueError("Custom database paths are not allowed.")
    redacted_incidents = [
        (name, redaction.redact_bytes(payload))
        for name, payload in diagnostics_incident.locked_incident_files()
    ]
    snapshot_bytes = _build_scrubbed_sequence_snapshot(ctx.essay_id, db_path=snap_db)
    entries = diagnostics_incident.pack_support_zip(
        dest,
        redacted_incidents,
        [("sequence-snapshot.json", snapshot_bytes)],
        doors=(*WRITER_TOOL_NAMES, *REVIEWER_TOOL_NAMES),
    )
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=True,
        summary=(
            f"Packed a privacy-scrubbed support bundle at {dest.name}. "
            "Personal paths, keys, and tokens were removed automatically."
        ),
        essay_id=ctx.essay_id,
        data={
            "bundle_path": str(dest),
            "entries": entries,
        },
    )


def _action_copy_to_documents(ctx: _SystemContext) -> types.CallToolResult:
    mac_dir_raw = optional_str(ctx.args, "documents_dir")
    mac_dir = Path(mac_dir_raw) if mac_dir_raw is not None else None
    source_raw = optional_str(ctx.args, "source_path")
    targets: list[Path] = []
    if source_raw:
        if "\x00" in source_raw or "\n" in source_raw or "\r" in source_raw:
            raise ValueError("That deliverable path is not valid.")
        if any(part == ".." for part in source_raw.replace("\\", "/").split("/")):
            raise ValueError("Deliverable paths cannot climb out of the workspace.")
        ws_root = workspace_root()
        essays_root = (ws_root / SETUP_DIRNAME).resolve()
        cand = Path(source_raw).expanduser()
        if cand.is_absolute():
            refuse_absolute_symlink_chain(cand)
        else:
            if ws_root.is_symlink():
                raise OSError("Workspace folder cannot be a symlink.")
            refuse_symlink_chain(ws_root / source_raw, ws_root)
            cand = confine(ws_root, source_raw)
        if refuse_internal_volume(cand):
            raise ValueError("Files on protected volumes cannot be copied.")
        if cand.is_symlink() or not cand.is_file():
            raise ValueError("Provide a regular compiled deliverable file inside your workspace.")
        cand_resolved = cand.resolve()
        if cand_resolved.name.casefold() in {*SETUP_SENSITIVE_FILES, "incident.jsonl"} or (
            cand_resolved.name == diagnostics_incident.BUNDLE_NAME
        ):
            raise ValueError("Internal or private support files cannot be copied to Documents.")
        if not cand_resolved.is_relative_to(essays_root):
            raise ValueError(
                "Only deliverables inside your Essay Writer workspace can be copied to Documents."
            )
        if ctx.essay_id is not None:
            seq_root = work_dir(ctx.essay_id).resolve()
            if not cand_resolved.is_relative_to(seq_root):
                raise ValueError(
                    "Deliverable source_path must stay inside the requested essay folder."
                )
        rel_parts = cand_resolved.relative_to(essays_root).parts
        if any(part.startswith(".") for part in rel_parts):
            raise ValueError("Hidden files cannot be copied to Documents.")
        targets.append(cand)
    elif ctx.essay_id:
        prefix = module_code(ctx.essay_id)
        folder = work_dir(ctx.essay_id)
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
    results = [
        copy_deliverable_to_mac(
            path,
            mac_dir=mac_dir,
            confine_to_handoff_root=True,
            confine_source_to_workspace=True,
        )
        for path in targets
    ]
    ok = all(item.get("ok") is True for item in results)
    summary = (
        f"Copied {len(results)} Word deliverable(s) to your Documents folder."
        if ok
        else "Could not copy all files to your Documents folder. Check that the folder is accessible."
    )
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=ok,
        summary=summary,
        essay_id=ctx.essay_id,
        data={"copies": results},
    )


_LANGUAGE_SAVED_SUMMARIES: Final[dict[UiLanguage, str]] = {
    "en": "Saved popup and interface language: English.",
    "zh-HK": "已儲存介面及彈窗語言：繁體中文。文章 Word 檔案會繼續使用學術英文。",
    "yue": "幫你記低咗介面同彈窗語言：香港廣東話。出嘅 Word 檔會繼續用學術英文。",
    "zh-CN": "已保存界面及弹窗语言：简体中文。论文 Word 文件将继续使用学术英文。",
}


def _action_set_language(ctx: _SystemContext) -> types.CallToolResult:
    raw = require_str(ctx.args, "ui_language", "a language (en, zh-HK, yue, or zh-CN)")
    lang = save_ui_language(raw)
    return make_result(
        tool="essay_system",
        action=ctx.action,
        ok=True,
        summary=_LANGUAGE_SAVED_SUMMARIES[lang],
        essay_id=ctx.essay_id,
        data={"ui_language": lang},
    )


_ACTION_HANDLERS: Final[dict[str, Callable[[_SystemContext], types.CallToolResult]]] = {
    "health": _action_health,
    "setup": _action_setup,
    "update": _action_update,
    "backups": _action_backups,
    "support_bundle": _action_support_bundle,
    "copy_to_documents": _action_copy_to_documents,
    "set_language": _action_set_language,
}


def handle_system(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    protocol_version: str | None = None,
    essay_setup_fn: Callable[..., Mapping[str, Any]] = essay_setup,
    check_update_fn: Callable[[], Mapping[str, Any]] = check_update,
    apply_update_fn: Callable[..., Mapping[str, Any]] = apply_update,
) -> types.CallToolResult:
    """Handle all ``essay_system`` actions."""
    action = require_str(args, "action")
    essay_id = optional_str(args, "essay_id")
    handler = _ACTION_HANDLERS.get(action)
    if handler is None:
        return make_result(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="unknown-action",
            summary=(
                "Choose a system action: health, setup, update, backups, "
                "support_bundle, copy_to_documents, or set_language."
            ),
            essay_id=essay_id,
        )
    ctx = _SystemContext(
        action=action,
        args=args,
        essay_id=essay_id,
        client_capabilities=client_capabilities,
        protocol_version=protocol_version,
        essay_setup_fn=essay_setup_fn,
        check_update_fn=check_update_fn,
        apply_update_fn=apply_update_fn,
    )
    return handler(ctx)
