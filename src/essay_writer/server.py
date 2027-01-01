"""stdio MCP server and CLI entry point for Essay Writer (8-tool vNext surface: 7 writer + 1 reviewer)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from essay_writer import __version__

__all__ = ["build_vnext_review_server", "build_vnext_server", "first_run_request", "main"]

_FIRST_RUN_FLAGS = frozenset(
    {
        "--install-upload",
        "--attach-mcp",
        "--attach-antigravity",
        "--attach-dsh",
        "--dsh-profile",
        "--plugin-dir",
        "--copy-to-mac",
        "--remember-mac-dir",
        "--upload",
        "--dest",
        "--install-grok",
        "--no-install-grok",
        "--grok-sha256",
        "--upload-sha256",
    }
)


def __getattr__(name: str) -> Any:
    if name == "essay_debug_export":
        from essay_writer.diagnostics.debug_log import essay_debug_export

        return essay_debug_export
    if name == "support_bundle":
        from essay_writer.diagnostics.debug_log import support_bundle

        return support_bundle
    if name == "debug_tail":
        from essay_writer.diagnostics.operator_event import debug_tail

        return debug_tail
    if name == "vnext_essay_health":
        from essay_writer.diagnostics.vnext_health import vnext_essay_health

        return vnext_essay_health
    if name == "build_vnext_reviewer_server":
        from essay_writer.mcp.server_vnext import build_vnext_reviewer_server

        return build_vnext_reviewer_server
    if name == "build_vnext_writer_server":
        from essay_writer.mcp.server_vnext import build_vnext_writer_server

        return build_vnext_writer_server
    if name == "run_vnext_reviewer_stdio":
        from essay_writer.mcp.server_vnext import run_vnext_reviewer_stdio

        return run_vnext_reviewer_stdio
    if name == "run_vnext_writer_stdio":
        from essay_writer.mcp.server_vnext import run_vnext_writer_stdio

        return run_vnext_writer_stdio
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _resolve_server_symbol(name: str) -> Any:
    if name in globals():
        return globals()[name]
    return __getattr__(name)


def build_vnext_server() -> Any:
    """Build the 7-tool stateless writer MCP server (6 essay workflow tools + standalone camp_cite)."""
    return _resolve_server_symbol("build_vnext_writer_server")()


def build_vnext_review_server() -> Any:
    """Build the 1-tool isolated reviewer MCP server (read-only inspection, verdict-only writes)."""
    return _resolve_server_symbol("build_vnext_reviewer_server")()


def first_run_request(args: list[str]) -> bool:
    """True when this process should install, attach MCP, or copy a deliverable.

    ``essay-writer --reviewer`` alone stays the reviewer server.
    """
    return any(token in _FIRST_RUN_FLAGS for token in args)


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--version"]:
        sys.stdout.write(f"{__version__}\n")
        return
    if args == ["--health"]:
        json.dump(_resolve_server_symbol("vnext_essay_health")(), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    if args == ["--check-update"]:
        from essay_writer.install.update import check_update

        payload = check_update()
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if (
        args[:1] == ["--update"]
        and set(args[1:]) <= {"--force", "--verify-signature"}
        and len(args[1:]) == len(set(args[1:]))
    ):
        from essay_writer.install.update import apply_update

        payload = apply_update(
            force="--force" in args[1:],
            verify_signature="--verify-signature" in args[1:],
        )
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args == ["--debug-export"]:
        payload = _resolve_server_symbol("essay_debug_export")()
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--debug-tail"]:
        if len(args) > 2:
            raise SystemExit("usage: essay-writer --debug-tail [SEQUENCE]")
        code = _resolve_server_symbol("debug_tail")(args[1] if len(args) == 2 else None)
        if code:
            raise SystemExit(code)
        return
    if args == ["--support-bundle"]:
        payload = _resolve_server_symbol("support_bundle")()
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args == ["--vnext"]:
        _resolve_server_symbol("run_vnext_writer_stdio")()
        return
    if args in (["--reviewer"], ["--vnext", "--reviewer"], ["--reviewer", "--vnext"]):
        _resolve_server_symbol("run_vnext_reviewer_stdio")()
        return
    if first_run_request(args):
        from essay_writer.install.first_run import main as first_run_main

        raise SystemExit(first_run_main(args))
    if args[:1] == ["--read-photo"]:
        if len(args) != 2:
            raise SystemExit("usage: essay-writer --read-photo PATH")
        from essay_writer.brief.vision import prepare_photo

        payload = prepare_photo(Path(args[1]))
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--set-keys"]:
        from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, set_keys_via_mac_dialog

        choices_usage = "|".join(VALID_KEY_CHOICES)
        usage = f"usage: essay-writer --set-keys [--key {choices_usage}]"
        if len(args) == 1:
            only: str | None = None
        elif len(args) == 3 and args[1] == "--key" and args[2] in VALID_KEY_CHOICES:
            only = args[2]
        else:
            raise SystemExit(usage)
        payload = set_keys_via_mac_dialog(only=only)
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--clear-key"]:
        from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, clear_saved_key

        choices_usage = "|".join(VALID_KEY_CHOICES)
        usage = f"usage: essay-writer --clear-key {choices_usage}"
        if len(args) != 2 or args[1] not in VALID_KEY_CHOICES:
            sys.stderr.write(f"{usage}\n")
            raise SystemExit(2)
        payload = clear_saved_key(args[1])
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--test-keys"]:
        from essay_writer.install.mac_keys_dialog import VALID_KEY_CHOICES, test_saved_keys

        choices_usage = "|".join(VALID_KEY_CHOICES)
        usage = f"usage: essay-writer --test-keys [--key {choices_usage}]"
        if len(args) == 1:
            test_only: str | None = None
        elif len(args) == 3 and args[1] == "--key" and args[2] in VALID_KEY_CHOICES:
            test_only = args[2]
        else:
            sys.stderr.write(f"{usage}\n")
            raise SystemExit(2)
        payload = test_saved_keys(only=test_only)
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--set-provider"]:
        from essay_writer.install.mac_keys_dialog import (
            VALID_PROVIDER_PREFERENCES,
            normalize_provider_preference,
            set_decision_provider,
        )

        choices_usage = "|".join(VALID_PROVIDER_PREFERENCES)
        usage = f"usage: essay-writer --set-provider {choices_usage}"
        if len(args) != 2 or normalize_provider_preference(args[1]) is None:
            sys.stderr.write(f"{usage}\n")
            raise SystemExit(2)
        payload = set_decision_provider(args[1])
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args[:1] == ["--set-audit"]:
        from essay_writer.install.mac_keys_dialog import (
            VALID_AUDIT_VALUES,
            normalize_audit_toggle,
            set_decision_audit,
        )

        choices_usage = "|".join(VALID_AUDIT_VALUES)
        usage = f"usage: essay-writer --set-audit {choices_usage}"
        if len(args) != 2 or normalize_audit_toggle(args[1]) is None:
            sys.stderr.write(f"{usage}\n")
            raise SystemExit(2)
        payload = set_decision_audit(args[1])
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
        if payload.get("ok") is not True:
            raise SystemExit(1)
        return
    if args:
        raise SystemExit(
            "usage: essay-writer [--version | --health | --check-update | "
            "--update [--force] [--verify-signature] | "
            "--debug-export | --debug-tail [SEQUENCE] | --support-bundle | "
            "--reviewer | --vnext [--reviewer] | "
            "--read-photo PATH | "
            "--set-keys [--key openalex|unpaywall|consensus|google_cloud|gemini|typesafe|openrouter] | "
            "--clear-key openalex|unpaywall|consensus|google_cloud|gemini|typesafe|openrouter | "
            "--test-keys [--key openalex|unpaywall|consensus|google_cloud|gemini|typesafe|openrouter] | "
            "--set-provider auto|google_cloud|gemini|typesafe|openrouter|local | "
            "--set-audit on|off | "
            "--install-upload ZIP [--upload-sha256 SHA256] [--no-reviewer] "
            "[--install-grok] [--grok-sha256 SHA256] | "
            "--attach-mcp [--no-reviewer] [--install-grok] [--grok-sha256 SHA256] | "
            "--attach-antigravity [--plugin-dir FOLDER] [--no-reviewer] | "
            "--attach-dsh [--dsh-profile NAME] [--plugin-dir FOLDER] [--no-reviewer] | "
            "--copy-to-mac PATH | --remember-mac-dir FOLDER]"
        )
    _resolve_server_symbol("run_vnext_writer_stdio")()
