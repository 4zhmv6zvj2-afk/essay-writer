"""Handler and diagnostics/snapshot helpers for the ``essay_system`` MCP tool."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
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
    legacy_next_step,
    legacy_readonly_refusal,
    legacy_summary,
    make_result,
    optional_db_path,
    optional_str,
    require_str,
    run_legacy_action,
    store_for,
    version_archived_refusal,
)
from essay_writer.mcp.confirm_mw import build_confirmation_prompt, stage_pending_action
from essay_writer.mcp.schemas import REVIEWER_TOOL_NAMES, WRITER_TOOL_NAMES
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.workspace.durable import refuse_repo_write
from essay_writer.workspace.paths import SETUP_DIRNAME, module_code, work_dir, workspace_root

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


def handle_system(
    args: Mapping[str, Any],
    *,
    client_capabilities: Mapping[str, Any] | None = None,
    essay_setup_fn: Callable[..., Mapping[str, Any]] = essay_setup,
    check_update_fn: Callable[[], Mapping[str, Any]] = check_update,
    apply_update_fn: Callable[..., Mapping[str, Any]] = apply_update,
) -> types.CallToolResult:
    """Handle all ``essay_system`` actions."""
    action = require_str(args, "action")
    essay_id = optional_str(args, "essay_id")

    if action == "health":
        health_res = essay_health()
        alive = health_res.get("alive") is True
        summary = (
            "Essay Writer is healthy and ready to use."
            if alive
            else "Essay Writer found a setup issue that needs attention."
        )
        return make_result(
            tool="essay_system",
            action=action,
            ok=alive,
            summary=summary,
            next_step=None if alive else "Run setup or pack a support zip to inspect the issue.",
            essay_id=essay_id,
            data={"health": health_res},
        )

    if action == "setup":
        install_gb = coerce_bool(args.get("install_grokbuild"), default=False)
        app_path = optional_str(args, "app_path")
        kb1_path = optional_str(args, "kb1_path")
        consensus_api_key = optional_str(args, "consensus_api_key")
        unpaywall_email = optional_str(args, "unpaywall_email")
        openalex_api_key = optional_str(args, "openalex_api_key")
        ack_skipped = coerce_bool(args.get("acknowledge_skipped_searches"), default=False)
        consensus_plan = optional_str(args, "consensus_plan")
        setup_res = run_legacy_action(
            lambda step, _fp: essay_setup_fn(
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
            requested_step=optional_str(args, "step"),
        )
        ok = setup_res.get("ok") is True
        return make_result(
            tool="essay_system",
            action=action,
            ok=ok,
            summary=legacy_summary(
                setup_res, "Saved your Essay Writer setup.", "Could not update setup right now."
            ),
            next_step=legacy_next_step(
                setup_res, "Check the workspace folder settings and try setup again."
            ),
            data={"setup": setup_res},
        )

    if action == "update":
        mode = optional_str(args, "mode") or "check"
        if mode == "check":
            check_res = check_update_fn()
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
                action=action,
                ok=ok,
                summary=summary,
                data=data_out,
            )
        if mode == "apply":
            if not coerce_bool(args.get("confirm"), default=False):
                preview = check_update_fn()
                return make_result(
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
            apply_res = apply_update_fn(
                force=coerce_bool(args.get("force"), default=False),
                verify_signature=coerce_bool(args.get("verify_signature"), default=False),
            )
            ok = apply_res.get("ok") is True
            summary = (
                "Essay Writer updated cleanly. Restart or reload your chat app to use the new version."
                if ok
                else "The update could not be applied right now. Your essays were not changed."
            )
            return make_result(
                tool="essay_system",
                action=action,
                ok=ok,
                summary=summary,
                data={"update": apply_res},
            )
        return make_result(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="invalid-mode",
            summary="Choose update mode 'check' or 'apply'.",
        )

    if action == "backups":
        seq_id = require_str(args, "essay_id", "an essay ID")
        refused = legacy_readonly_refusal("essay_system", action, seq_id, args)
        if refused is not None:
            return refused
        db_override = optional_db_path(args)
        mode = optional_str(args, "mode") or "list"
        if mode == "create":
            archived_refused = version_archived_refusal("essay_system", action, seq_id, args)
            if archived_refused is not None:
                return archived_refused
            reason = optional_str(args, "reason") or "manual"
            created = create_sequence_backup(seq_id, db_path=db_override, reason=reason)
            return make_result(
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
            return make_result(
                tool="essay_system",
                action=action,
                ok=True,
                summary=summary,
                essay_id=seq_id,
                data={"snapshots": snaps},
            )
        if mode == "restore":
            archived_refused = version_archived_refusal("essay_system", action, seq_id, args)
            if archived_refused is not None:
                return archived_refused
            snapshot_id = require_str(args, "snapshot", "the backup snapshot name to restore")
            verified = verify_sequence_backup(seq_id, snapshot_id, db_path=db_override)
            store = store_for(seq_id, args)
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
            return make_result(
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
        return make_result(
            tool="essay_system",
            action=action,
            ok=False,
            error_code="invalid-mode",
            summary="Choose backups mode 'create', 'list', or 'restore'.",
            essay_id=seq_id,
        )

    if action == "support_bundle":
        dest_raw = optional_str(args, "output_path")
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
        snapshot_bytes = _build_scrubbed_sequence_snapshot(essay_id, db_path=optional_db_path(args))
        entries = diagnostics_incident.pack_support_zip(
            dest,
            redacted_incidents,
            [("sequence-snapshot.json", snapshot_bytes)],
            doors=(*WRITER_TOOL_NAMES, *REVIEWER_TOOL_NAMES),
        )
        return make_result(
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
        mac_dir_raw = optional_str(args, "documents_dir")
        mac_dir = Path(mac_dir_raw) if mac_dir_raw is not None else None
        source_raw = optional_str(args, "source_path")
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
        return make_result(
            tool="essay_system",
            action=action,
            ok=ok,
            summary=summary,
            essay_id=essay_id,
            data={"copies": results},
        )

    return make_result(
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
