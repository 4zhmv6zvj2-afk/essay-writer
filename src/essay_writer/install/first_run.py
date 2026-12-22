"""First-run glue for an uploaded copy: CLI coordinator and public entry points.

Keeps argument parsing, usage text, and CLI dispatch in this module while
delegating install/update, host config attach, Mac handoff, and Antigravity
plugin attach to their focused submodules, with shared primitives in
``host_env``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from essay_writer.diagnostics.operator_event import (
    handoff_outcome,
    handoff_refuse_reason,
    note_cli_handoff,
)
from essay_writer.install import (
    antigravity_plugin,
    dsh_plugin,
    first_run_host,
    first_run_install,
    host_env,
    mac_handoff,
)
from essay_writer.install.antigravity_plugin import (
    attach_antigravity_plugin,
    default_antigravity_plugin_dir,
)
from essay_writer.install.dsh_plugin import (
    attach_dsh_plugin,
    default_dsh_plugin_dir,
)
from essay_writer.install.first_run_host import (
    attach_build_mcp,
    enable_build_mcp,
    expose_writer_on_path,
    grok_config_home,
    mcp_launch_command,
    render_server_table,
    repo_bot_share,
    resolve_build_config,
    resolve_cursor_mcp_config,
    write_bot_share,
)
from essay_writer.install.first_run_install import (
    GROK_INSTALL_HASH_MISMATCH,
    GROK_INSTALL_NEEDS_CONSENT,
    GROK_INSTALL_NEEDS_HASH,
    GROK_INSTALL_SHA256_ENV,
    GROK_INSTALL_URL,
    GROK_MANUAL_INSTALL,
    GROK_VERSION_NOT_UNIFIED,
    ensure_grok,
    grok_install_consent,
    install_self_check,
    install_uploaded_copy,
)
from essay_writer.install.host_env import (
    RESIDUALS,
    HostEnv,
    first_run_prompt,
    mcp_template,
    package_root,
)
from essay_writer.install.mac_handoff import (
    DELIVERABLE_SUFFIXES,
    MAC_DELIVERABLES_NAME,
    MAC_FOUR_WAY_CARD,
    MAC_FOUR_WAY_FRIEND_SPEECH,
    UPGRADE_REREAD_MARKER,
    UPGRADE_REREAD_SPEECH,
    attach_friend_upgrade_fo_card,
    choose_mac_handoff,
    copy_deliverable_to_mac,
    ensure_sequence_mac_folder,
    essay_id_from_deliverable_path,
    friend_mac_home,
    mac_deliverables_dir,
    mac_deliverables_record,
    module_mac_deliverables_dir,
    module_shared_mac_deliverables_dir,
    read_mac_handoff_dir,
    recommended_mac_handoff_dir,
    remember_mac_handoff_dir,
    sequence_mac_candidates,
    sequence_mac_deliverables_dir,
    sequence_mac_handoff_place,
    upgrade_reread_tip_sha,
    visible_canonical_mac_handoff_dir,
)
from essay_writer.workspace.paths import work_dir

__all__ = [
    # CLI and install entry points.
    "main",
    "install_uploaded_copy",
    "install_self_check",
    "ensure_grok",
    "grok_install_consent",
    "GROK_INSTALL_URL",
    "GROK_MANUAL_INSTALL",
    "GROK_INSTALL_HASH_MISMATCH",
    "GROK_INSTALL_NEEDS_CONSENT",
    "GROK_INSTALL_NEEDS_HASH",
    "GROK_INSTALL_SHA256_ENV",
    "GROK_VERSION_NOT_UNIFIED",
    # Host config and attach.
    "attach_antigravity_plugin",
    "attach_build_mcp",
    "attach_dsh_plugin",
    "default_antigravity_plugin_dir",
    "default_dsh_plugin_dir",
    "enable_build_mcp",
    "expose_writer_on_path",
    "grok_config_home",
    "mcp_launch_command",
    "mcp_template",
    "render_server_table",
    "repo_bot_share",
    "resolve_build_config",
    "resolve_cursor_mcp_config",
    "write_bot_share",
    # Mac handoff helpers and their stable constants.
    "DELIVERABLE_SUFFIXES",
    "MAC_DELIVERABLES_NAME",
    "MAC_FOUR_WAY_CARD",
    "MAC_FOUR_WAY_FRIEND_SPEECH",
    "UPGRADE_REREAD_MARKER",
    "UPGRADE_REREAD_SPEECH",
    "attach_friend_upgrade_fo_card",
    "choose_mac_handoff",
    "copy_deliverable_to_mac",
    "ensure_sequence_mac_folder",
    "friend_mac_home",
    "mac_deliverables_dir",
    "mac_deliverables_record",
    "module_mac_deliverables_dir",
    "module_shared_mac_deliverables_dir",
    "read_mac_handoff_dir",
    "recommended_mac_handoff_dir",
    "remember_mac_handoff_dir",
    "sequence_mac_candidates",
    "sequence_mac_deliverables_dir",
    "sequence_mac_handoff_place",
    "upgrade_reread_tip_sha",
    "visible_canonical_mac_handoff_dir",
    # Shared path, host environment, and prompt helpers.
    "HostEnv",
    "first_run_prompt",
    "package_root",
]


def _parse(args: list[str]) -> dict[str, Any]:
    reviewer = True
    upload: str | None = None
    dest: str | None = None
    action = "install"
    copy_path: str | None = None
    mac_handoff: str | None = None
    plugin_dir: str | None = None
    dsh_profile: str | None = None
    attach_antigravity = False
    attach_dsh = False
    attach_mcp = False
    allow_grok_install: bool | None = None
    grok_sha256: str | None = None
    upload_sha256: str | None = None
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--reviewer":
            reviewer = True
        elif token == "--no-reviewer":
            reviewer = False
        elif token == "--install-grok":
            allow_grok_install = True
        elif token == "--no-install-grok":
            allow_grok_install = False
        elif token == "--grok-sha256":
            index += 1
            if index >= len(args):
                raise ValueError("--grok-sha256 needs a 64-character hex SHA-256")
            value = args[index].strip().casefold()
            if first_run_install.SHA256_HEX.fullmatch(value) is None:
                raise ValueError("--grok-sha256 needs a 64-character hex SHA-256")
            grok_sha256 = value
        elif token == "--upload-sha256":
            index += 1
            if index >= len(args):
                raise ValueError("--upload-sha256 needs a 64-character hex SHA-256")
            value = args[index].strip().casefold()
            if first_run_install.SHA256_HEX.fullmatch(value) is None:
                raise ValueError("--upload-sha256 needs a 64-character hex SHA-256")
            upload_sha256 = value
        elif token == "--remember-mac-dir":
            action = "remember_mac"
            index += 1
            if index >= len(args):
                raise ValueError("--remember-mac-dir needs a folder")
            mac_handoff = args[index]
        elif token in {"--upload", "--install-upload"}:
            action = "install"
            index += 1
            if index >= len(args):
                raise ValueError(f"{token} needs a zip path")
            upload = args[index]
        elif token == "--dest":
            index += 1
            if index >= len(args):
                raise ValueError("--dest needs a folder")
            dest = args[index]
        elif token == "--attach-mcp":
            attach_mcp = True
            action = "attach"
        elif token == "--attach-antigravity":
            attach_antigravity = True
            action = "attach_antigravity"
        elif token == "--attach-dsh":
            attach_dsh = True
            action = "attach_dsh"
        elif token == "--dsh-profile":
            index += 1
            if index >= len(args) or not args[index].strip():
                raise ValueError("--dsh-profile needs a profile name")
            dsh_profile = args[index].strip()
        elif token == "--plugin-dir":
            index += 1
            if index >= len(args) or not args[index].strip():
                raise ValueError("--plugin-dir needs a folder")
            plugin_dir = args[index]
        elif token == "--copy-to-mac":
            action = "copy"
            index += 1
            if index >= len(args):
                raise ValueError("--copy-to-mac needs a file or folder")
            copy_path = args[index]
        else:
            raise ValueError(token)
        index += 1
    if attach_antigravity and attach_dsh:
        raise ValueError("--attach-dsh cannot combine with --attach-antigravity")
    if attach_antigravity and attach_mcp:
        raise ValueError("--attach-antigravity cannot combine with --attach-mcp")
    if attach_antigravity and (
        upload or upload_sha256 is not None or dest or copy_path or mac_handoff
    ):
        raise ValueError("--attach-antigravity does not unpack, copy, or remember")
    if attach_antigravity and allow_grok_install is not None:
        raise ValueError("--attach-antigravity does not install Grok")
    if attach_antigravity and grok_sha256 is not None:
        raise ValueError("--attach-antigravity does not take --grok-sha256")
    if attach_dsh and attach_mcp:
        raise ValueError("--attach-dsh cannot combine with --attach-mcp")
    if attach_dsh and (upload or upload_sha256 is not None or dest or copy_path or mac_handoff):
        raise ValueError("--attach-dsh does not unpack, copy, or remember")
    if attach_dsh and allow_grok_install is not None:
        raise ValueError("--attach-dsh does not install Grok")
    if attach_dsh and grok_sha256 is not None:
        raise ValueError("--attach-dsh does not take --grok-sha256")
    if dsh_profile is not None and action != "attach_dsh":
        raise ValueError("--dsh-profile requires --attach-dsh")
    if plugin_dir is not None and action not in {"attach_antigravity", "attach_dsh"}:
        raise ValueError("--plugin-dir requires --attach-antigravity or --attach-dsh")
    if action == "copy" and (upload or dest):
        raise ValueError("--copy-to-mac does not unpack or install")
    if action == "attach" and upload:
        raise ValueError("--attach-mcp does not take a zip")
    if action == "remember_mac" and (upload or dest or copy_path):
        raise ValueError("--remember-mac-dir does not unpack, install, or copy")
    if action in {"copy", "remember_mac"} and allow_grok_install is not None:
        raise ValueError("--install-grok does not copy or remember")
    if action in {"copy", "remember_mac"} and grok_sha256 is not None:
        raise ValueError("--grok-sha256 does not copy or remember")
    if upload_sha256 is not None and not upload:
        raise ValueError("--upload-sha256 needs --upload ZIP")
    return {
        "action": action,
        "reviewer": reviewer,
        "upload": upload,
        "dest": dest,
        "copy_path": copy_path,
        "mac_handoff": mac_handoff,
        "plugin_dir": plugin_dir,
        "dsh_profile": dsh_profile,
        "allow_grok_install": allow_grok_install,
        "grok_sha256": grok_sha256,
        "upload_sha256": upload_sha256,
    }


def _record_copy_handoff(copy_path: str | None, result: dict[str, Any]) -> None:
    """One ml-events row for --copy-to-mac. The stream stays off when debug is off."""

    payload = result if isinstance(result, dict) else None
    essay_id = payload.get("essay_id") if isinstance(payload, dict) else None
    if not isinstance(essay_id, str) or not essay_id.strip():
        essay_id = essay_id_from_deliverable_path(Path(copy_path or ""))
    outcome = handoff_outcome(payload)
    reason = handoff_refuse_reason(payload) if outcome == "refused" else ""
    note_cli_handoff(
        "--copy-to-mac",
        essay_id if isinstance(essay_id, str) else None,
        outcome,
        reason,
    )


def _mac_missing(result: dict[str, Any]) -> bool:
    if result.get("reason") == "mac-not-mounted":
        return True
    files = result.get("files")
    if isinstance(files, list):
        return any(isinstance(item, dict) and _mac_missing(item) for item in files)
    return False


def build_deliverable_handoff(source: Path, *, mac_dir: Path | None = None) -> dict[str, Any]:
    """Copy existing stage deliverables for a sequence, or copy one docx/zip to Mac."""
    essay_id = essay_id_from_deliverable_path(source)
    if essay_id:
        folder = work_dir(essay_id) / "output"
        staged = [
            folder / name for name in mac_handoff.STAGE_DELIVERABLES if (folder / name).is_file()
        ]
        copies = [dict(copy_deliverable_to_mac(path, mac_dir=mac_dir)) for path in staged]
        result: dict[str, Any] = {
            "ok": all(item.get("ok", False) for item in copies) if copies else True,
            "copied": any(item.get("copied") for item in copies),
            "files": copies,
            "source": str(staged[0].parent) if staged else "",
            "handoff": "stage-deliverables",
            "essay_id": essay_id,
            "deliverables": [path.name for path in staged],
            # Mid-session phase signaling was retired; keep the key with its empty default.
            "status": [],
        }
        ids: list[str] = []
        notes: list[str] = []
        if _mac_missing(result):
            ids.append("mac-handoff")
            notes.append(RESIDUALS["mac-handoff"])
        result["residual_ids"] = ids
        extra = " ".join(notes)
        prior = result.get("residual")
        result["residual"] = (
            f"{prior} {extra}".strip() if isinstance(prior, str) and prior else extra
        )
        return result

    result = dict(copy_deliverable_to_mac(source, mac_dir=mac_dir))
    result["handoff"] = "copy_deliverable_to_mac"
    ids = ["deliverable-packing"]
    notes = [RESIDUALS["deliverable-packing"]]
    if _mac_missing(result):
        ids.append("mac-handoff")
        notes.append(RESIDUALS["mac-handoff"])
    result["residual_ids"] = ids
    extra = " ".join(notes)
    prior = result.get("residual")
    result["residual"] = f"{prior} {extra}".strip() if isinstance(prior, str) and prior else extra
    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        parsed = _parse(args)
    except ValueError as exc:
        sys.stderr.write(
            "usage: first_run.py [--upload ZIP --upload-sha256 SHA256] [--dest FOLDER]\n"
            "       [--no-reviewer] [--install-grok | --no-install-grok]\n"
            "       [--grok-sha256 SHA256]\n"
            "       essay-writer [--install-upload ZIP --upload-sha256 SHA256] [--attach-mcp]\n"
            "       [--attach-antigravity [--plugin-dir FOLDER]]\n"
            "       [--attach-dsh [--dsh-profile NAME] [--plugin-dir FOLDER]]\n"
            "       [--copy-to-mac PATH] [--remember-mac-dir FOLDER] [--no-reviewer]\n"
            "       [--install-grok] [--grok-sha256 SHA256]\n"
            f"{exc}\n"
        )
        return 2
    if parsed["action"] == "remember_mac":
        result = mac_handoff.choose_mac_handoff(parsed["mac_handoff"])
    elif parsed["action"] == "copy":
        result = build_deliverable_handoff(Path(parsed["copy_path"]))
        _record_copy_handoff(parsed["copy_path"], result)
    elif parsed["action"] == "attach_antigravity":
        result = antigravity_plugin.attach_antigravity_plugin(
            reviewer=parsed["reviewer"],
            plugin_dir=Path(parsed["plugin_dir"]) if parsed["plugin_dir"] else None,
        )
        if result.get("ok"):
            health_check = first_run_install.install_self_check()
            result["health_check"] = health_check
            if not health_check.get("ok"):
                result["ok"] = False
                result["reason"] = "essay_health did not pass after attach."
    elif parsed["action"] == "attach_dsh":
        result = dsh_plugin.attach_dsh_plugin(
            reviewer=parsed["reviewer"],
            profile=parsed["dsh_profile"],
            plugin_dir=Path(parsed["plugin_dir"]) if parsed["plugin_dir"] else None,
        )
        if result.get("ok"):
            health_check = first_run_install.install_self_check()
            result["health_check"] = health_check
            if not health_check.get("ok"):
                result["ok"] = False
                result["reason"] = "essay_health did not pass after attach."
    elif parsed["action"] == "attach":
        root = host_env.package_root()
        grok_cli = first_run_install.ensure_grok(
            allow_install=parsed["allow_grok_install"],
            expected_sha256=parsed["grok_sha256"],
        )
        build = first_run_host.attach_build_mcp(root, reviewer=parsed["reviewer"])
        result = dict(build)
        result["grok_cli"] = grok_cli
        result["build"] = build
        result["ok"] = bool(build.get("ok"))
        if result["ok"]:
            health_check = first_run_install.install_self_check()
            result["health_check"] = health_check
            if not health_check.get("ok"):
                result["ok"] = False
                result["reason"] = "essay_health did not pass after attach."
            mac_handoff.attach_friend_upgrade_fo_card(result, root=root)
    else:
        upload = Path(parsed["upload"]) if parsed["upload"] else None
        dest = Path(parsed["dest"]) if parsed["dest"] else None
        if isinstance(parsed["upload"], str) and host_env.clone_url(parsed["upload"]):
            result = host_env.fail("Nothing is cloned. Pass the uploaded zip, not a git URL.")
        else:
            result = first_run_install.install_uploaded_copy(
                upload,
                dest=dest,
                reviewer=parsed["reviewer"],
                allow_grok_install=parsed["allow_grok_install"],
                grok_sha256=parsed["grok_sha256"],
                upload_sha256=parsed["upload_sha256"],
            )
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
