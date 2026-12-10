"""Command-line entry point for first-run setup.

The parser, usage text, and main dispatch live here. `essay_writer.first_run`
remains the importable facade, so callers keep importing `main` from there.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from essay_writer import (
    antigravity_plugin,
    first_run_common,
    first_run_host,
    first_run_install,
    first_run_mac,
)


def _parse(args: list[str]) -> dict[str, Any]:
    reviewer = True
    upload: str | None = None
    dest: str | None = None
    action = "install"
    copy_path: str | None = None
    mac_handoff: str | None = None
    plugin_dir: str | None = None
    attach_antigravity = False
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
            if first_run_install._SHA256_HEX.fullmatch(value) is None:
                raise ValueError("--grok-sha256 needs a 64-character hex SHA-256")
            grok_sha256 = value
        elif token == "--upload-sha256":
            index += 1
            if index >= len(args):
                raise ValueError("--upload-sha256 needs a 64-character hex SHA-256")
            value = args[index].strip().casefold()
            if first_run_install._SHA256_HEX.fullmatch(value) is None:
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
    if plugin_dir is not None and action != "attach_antigravity":
        raise ValueError("--plugin-dir requires --attach-antigravity")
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
        "allow_grok_install": allow_grok_install,
        "grok_sha256": grok_sha256,
        "upload_sha256": upload_sha256,
    }


def _record_copy_handoff(copy_path: str | None, result: dict[str, Any]) -> None:
    """One ml-events row for --copy-to-mac. The stream stays off when debug is off."""
    from essay_writer.ml_events import handoff_outcome, handoff_refuse_reason, note_cli_handoff
    from essay_writer.stage_command import essay_id_from_deliverable_path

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
            "       [--copy-to-mac PATH] [--remember-mac-dir FOLDER] [--no-reviewer]\n"
            "       [--install-grok] [--grok-sha256 SHA256]\n"
            f"{exc}\n"
        )
        return 2
    if parsed["action"] == "remember_mac":
        result = first_run_mac.choose_mac_handoff(parsed["mac_handoff"])
    elif parsed["action"] == "copy":
        from essay_writer.stage_command import build_deliverable_handoff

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
    elif parsed["action"] == "attach":
        root = first_run_common.package_root()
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
            first_run_mac.attach_friend_upgrade_fo_card(result, root=root)
    else:
        upload = Path(parsed["upload"]) if parsed["upload"] else None
        dest = Path(parsed["dest"]) if parsed["dest"] else None
        if isinstance(parsed["upload"], str) and first_run_common._clone_url(parsed["upload"]):
            result = first_run_common._fail(
                "Nothing is cloned. Pass the uploaded zip, not a git URL."
            )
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
