"""DeepSeek Harness plugin registration and profile verification."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from essay_writer.diagnostics import redaction
from essay_writer.workspace.durable import RepoSaveRefused
from essay_writer.workspace.paths import has_symlink_ancestor, is_link

from .bundle import render_dsh_bundle, write_dsh_bundle
from .cli import find_dsh_cli, prepare_dsh_cli_argv
from .validation import (
    DSH_PACKAGE_NAME,
    DSH_REVIEWER_SERVER_NAME,
    DSH_WRITER_SERVER_NAME,
    default_dsh_plugin_dir,
    dsh_home,
    resolve_dsh_profile,
    validate_dsh_package_name,
)

_DSH_CLI_TIMEOUT_SECONDS: Final[int] = 120
_PROFILE_LOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"profile lock"
    r"|lockfile"
    r"|lock file"
    r"|locked"
    r"|lock violation"
    r"|error_lock_violation"
    r"|sharing violation"
    r"|error_sharing_violation"
    r"|being used by another process"
    r"|ebusy"
    r"|ewouldblock"
    r"|sqlite_busy"
    r"|resource busy"
    r"|already in use"
    r"|in use"
    r"|electron"
    r"|desktop app"
    r"|quit deepseek"
    r"|close deepseek"
    r"|another instance"
    r"|currently running"
    r"|is running"
    r")\b",
    re.IGNORECASE,
)


def _looks_like_profile_lock(text: str) -> bool:
    return _PROFILE_LOCK_RE.search(text) is not None


def _profile_symlink_error(home: Path, profile: str) -> str | None:
    profiles_dir = home / "profiles"
    profile_dir = profiles_dir / profile
    pkg_path = profile_dir / "package.json"
    for candidate in (home, profiles_dir, profile_dir, pkg_path):
        if is_link(candidate):
            return "DeepSeek Harness profile path cannot be a symbolic link."
    if has_symlink_ancestor(pkg_path) or has_symlink_ancestor(Path(os.path.abspath(str(pkg_path)))):
        return "DeepSeek Harness profile path cannot live under a symbolic link."
    return None


def _verify_dsh_profile_registration(
    home: Path,
    profile: str,
    package_name: str,
) -> tuple[bool, str]:
    symlink_error = _profile_symlink_error(home, profile)
    if symlink_error is not None:
        return False, symlink_error
    pkg_path = home / "profiles" / profile / "package.json"
    if not pkg_path.is_file():
        return False, f"Profile package.json was not found at {pkg_path}."
    try:
        payload = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False, f"Profile package.json at {pkg_path} could not be parsed."
    if not isinstance(payload, dict):
        return False, f"Profile package.json at {pkg_path} is not a JSON object."
    deps = payload.get("dependencies")
    has_dep = (
        isinstance(deps, dict)
        and isinstance(deps.get(package_name), str)
        and bool(deps[package_name].strip())
    )
    dsh_block = payload.get("dsh")
    profile_block = dsh_block.get("profile") if isinstance(dsh_block, dict) else None
    bundles = profile_block.get("bundles") if isinstance(profile_block, dict) else None
    has_bundle = isinstance(bundles, list) and package_name in bundles
    if not has_dep or not has_bundle:
        return (
            False,
            f"Profile package.json does not list {package_name} in both "
            "dependencies and dsh.profile.bundles.",
        )
    return True, ""


def _manual_add_next_step(bundle_dir: Path) -> str:
    return (
        "Open DeepSeek Harness -> Plugins -> Add plugin -> select "
        f"{bundle_dir} to enable Essay Writer."
    )


def _locked_next_step(profile: str) -> str:
    profile_flag = f" --dsh-profile {profile}" if profile != "desktop" else ""
    return (
        "Quit DeepSeek Harness Desktop to release the profile lock, then re-run "
        f"essay-writer --attach-dsh{profile_flag}."
    )


def _run_dsh_plugin_add(
    *,
    cli: Path,
    target: Path,
    resolved_profile: str,
    effective_home: Path,
    dsh_home_dir: Path | None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None,
) -> tuple[subprocess.CompletedProcess[str] | None, str | None]:
    sub_env = dict(os.environ)
    if dsh_home_dir is not None or os.environ.get("DSH_HOME", "").strip():
        sub_env["DSH_HOME"] = str(effective_home)
    node_exe = os.environ.get("DSH_NODE_EXECUTABLE", "").strip()
    if node_exe:
        sub_env["DSH_NODE_EXECUTABLE"] = node_exe

    run_cmd = runner or subprocess.run
    try:
        argv = prepare_dsh_cli_argv(
            cli,
            ["plugin", "--profile", resolved_profile, "add", str(target.resolve())],
        )
        completed = run_cmd(
            argv,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_DSH_CLI_TIMEOUT_SECONDS,
            env=sub_env,
        )
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return None, redaction.scrub(str(exc))
    return completed, None


def _classify_cli_failure(
    completed: subprocess.CompletedProcess[str],
    *,
    base_result: dict[str, Any],
    cli: Path,
    target: Path,
    resolved_profile: str,
) -> dict[str, Any]:
    stdout = redaction.scrub(completed.stdout or "")
    stderr = redaction.scrub(completed.stderr or "")
    combined = "\n".join(part for part in (stderr.strip(), stdout.strip()) if part)
    if _looks_like_profile_lock(combined):
        return {
            **base_result,
            "registered": False,
            "registration_status": "profile_locked",
            "cli_path": str(cli),
            "detail": combined[-1000:],
            "next_step": _locked_next_step(resolved_profile),
        }
    return {
        **base_result,
        "registered": False,
        "registration_status": "cli_failed",
        "cli_path": str(cli),
        "detail": combined[-1000:],
        "next_step": _manual_add_next_step(target),
    }


def _register_dsh_plugin_via_cli(
    *,
    base_result: dict[str, Any],
    cli: Path,
    target: Path,
    resolved_profile: str,
    effective_home: Path,
    dsh_home_dir: Path | None,
    validated_package: str,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None,
) -> dict[str, Any]:
    profile_symlink_error = _profile_symlink_error(effective_home, resolved_profile)
    if profile_symlink_error is not None:
        return {
            **base_result,
            "registered": False,
            "registration_status": "unverified",
            "cli_path": str(cli),
            "detail": redaction.scrub(profile_symlink_error),
            "next_step": _manual_add_next_step(target),
        }

    completed, run_error = _run_dsh_plugin_add(
        cli=cli,
        target=target,
        resolved_profile=resolved_profile,
        effective_home=effective_home,
        dsh_home_dir=dsh_home_dir,
        runner=runner,
    )
    if completed is None:
        return {
            **base_result,
            "registered": False,
            "registration_status": "cli_failed",
            "cli_path": str(cli),
            "detail": run_error,
            "next_step": _manual_add_next_step(target),
        }
    if completed.returncode != 0:
        return _classify_cli_failure(
            completed,
            base_result=base_result,
            cli=cli,
            target=target,
            resolved_profile=resolved_profile,
        )

    verified, verify_reason = _verify_dsh_profile_registration(
        effective_home,
        resolved_profile,
        validated_package,
    )
    if not verified:
        return {
            **base_result,
            "registered": False,
            "registration_status": "unverified",
            "cli_path": str(cli),
            "detail": redaction.scrub(verify_reason),
            "next_step": _manual_add_next_step(target),
        }

    next_step = (
        "If DeepSeek Harness Desktop was already running, reload the Essay Writer "
        "plugin or restart DeepSeek Harness Desktop so the updated tools load."
        if resolved_profile == "desktop"
        else ""
    )
    return {
        **base_result,
        "registered": True,
        "registration_status": "registered",
        "cli_path": str(cli),
        "next_step": next_step,
    }


def attach_dsh_plugin(
    *,
    reviewer: bool = True,
    profile: str | None = None,
    plugin_dir: Path | None = None,
    dsh_home_dir: Path | None = None,
    which: Callable[[str], str | None] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    package_name: str = DSH_PACKAGE_NAME,
    interpreter: str | Path | None = None,
) -> dict[str, Any]:
    """Write the 8-file DeepSeek Harness plugin bundle and register it via ``dsh``.

    Refuses invalid profile/package names, symlinks, and writes inside the code
    checkout. When the ``dsh`` CLI is missing, the desktop app holds the
    profile lock, registration fails, or profile ``package.json`` verification
    fails, the written bundle stays intact and ``ok: True`` is returned with
    ``registered: False`` and plain-English recovery guidance.
    """
    effective_home = Path(dsh_home_dir).expanduser() if dsh_home_dir is not None else dsh_home()
    try:
        resolved_profile = resolve_dsh_profile(profile, home=effective_home)
        validated_package = validate_dsh_package_name(package_name)
    except ValueError as exc:
        return {"ok": False, "host": "dsh", "reason": str(exc)}

    target = Path(plugin_dir).expanduser() if plugin_dir is not None else default_dsh_plugin_dir()

    try:
        bundle = render_dsh_bundle(
            package_name=validated_package,
            reviewer=reviewer,
            profile=resolved_profile,
            interpreter=interpreter,
        )
        written_paths = write_dsh_bundle(target, bundle)
    except (ValueError, RepoSaveRefused) as exc:
        return {"ok": False, "host": "dsh", "reason": str(exc)}

    servers = [DSH_WRITER_SERVER_NAME]
    if reviewer:
        servers.append(DSH_REVIEWER_SERVER_NAME)
    base_result: dict[str, Any] = {
        "ok": True,
        "host": "dsh",
        "package_name": validated_package,
        "profile": resolved_profile,
        "plugin_dir": str(target),
        "dsh_home": str(effective_home),
        "reviewer": reviewer,
        "servers": servers,
        "written": [str(path) for path in written_paths],
    }

    cli = find_dsh_cli(which=which)
    if cli is None:
        return {
            **base_result,
            "registered": False,
            "registration_status": "cli_missing",
            "cli_path": None,
            "next_step": _manual_add_next_step(target),
        }

    return _register_dsh_plugin_via_cli(
        base_result=base_result,
        cli=cli,
        target=target,
        resolved_profile=resolved_profile,
        effective_home=effective_home,
        dsh_home_dir=dsh_home_dir,
        validated_package=validated_package,
        runner=runner,
    )
