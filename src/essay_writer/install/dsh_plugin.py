"""DeepSeek Harness (dsh) plugin bundle writer, registrar, and safety checks."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from essay_writer import __version__
from essay_writer.diagnostics import redaction
from essay_writer.install.first_run_host import serving_interpreter
from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor, is_link

DSH_PACKAGE_NAME: Final[str] = "@local/essay-writer-mcp"
DSH_WRITER_SERVER_NAME: Final[str] = "essay_writer"
DSH_REVIEWER_SERVER_NAME: Final[str] = "essay_reviewer"
DSH_WRITER_TIMEOUT_MS: Final[int] = 300_000
DSH_REVIEWER_TIMEOUT_MS: Final[int] = 120_000
DSH_FORWARDED_ENV_VARS: Final[tuple[str, ...]] = (
    "OPENALEX_API_KEY",
    "CONSENSUS_API_KEY",
    "GEMINI_API_KEY",
    "TYPESAFE_API_KEY",
    "OPENROUTER_API_KEY",
)
DSH_DEFAULT_APP_CLI: Final[Path] = Path(
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
)

_PROFILE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_DSH_CLI_TIMEOUT_SECONDS: Final[int] = 120
_PROFILE_LOCK_MARKERS: Final[tuple[str, ...]] = (
    "lock",
    "locked",
    "ebusy",
    "resource busy",
    "already in use",
    "in use",
    "electron",
    "desktop app",
    "quit deepseek",
    "close deepseek",
    "another instance",
    "currently running",
    "is running",
    "running",
)


def default_dsh_plugin_dir() -> Path:
    """Stable default DeepSeek Harness plugin bundle directory outside the repo."""
    return Path.home() / ".essay-writer" / "dsh-plugin"


def dsh_home() -> Path:
    """DeepSeek Harness home directory (``$DSH_HOME`` when set, else ``~/.dsh``)."""
    raw = os.environ.get("DSH_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".dsh"


def validate_dsh_profile_name(name: str) -> str:
    """Validate a DeepSeek Harness profile name or raise ``ValueError``."""
    if not isinstance(name, str) or ".." in name or _PROFILE_NAME_RE.fullmatch(name) is None:
        raise ValueError(
            "DeepSeek Harness profile name must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$ "
            "and must not contain '..'."
        )
    return name


def resolve_dsh_profile(profile: str | None = None, *, home: Path | None = None) -> str:
    """Resolve the target DeepSeek Harness profile name.

    Precedence: explicit ``profile`` > ``DSH_PROFILE`` env var > existing
    non-symlink ``desktop`` profile > existing non-symlink ``web`` profile >
    fallback ``"desktop"``.
    """
    if profile is not None:
        return validate_dsh_profile_name(profile)
    env_profile = os.environ.get("DSH_PROFILE", "").strip()
    if env_profile:
        return validate_dsh_profile_name(env_profile)
    base = Path(home).expanduser() if home is not None else dsh_home()
    profiles_dir = base / "profiles"
    if not is_link(base) and not is_link(profiles_dir) and profiles_dir.is_dir():
        for candidate in ("desktop", "web"):
            candidate_dir = profiles_dir / candidate
            if not is_link(candidate_dir) and candidate_dir.is_dir():
                return candidate
    return "desktop"


_STOP_WALK_ROOTS: Final[frozenset[Path]] = frozenset(
    {
        Path("/"),
        # Deny-list roots where upward CLI discovery must stop; never written to.
        Path("/tmp"),  # noqa: S108
        Path("/private/tmp"),
        Path("/var/tmp"),  # noqa: S108
        Path("/private/var/tmp"),
    }
)


def _has_control_chars(value: str) -> bool:
    return any(ch in value for ch in ("\n", "\r", "\x00"))


def _has_yaml_control_chars(value: str) -> bool:
    return any(
        ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F or ch in ("\u2028", "\u2029") for ch in value
    )


def _is_stop_walk_root(path: Path) -> bool:
    if path.parent == path or path in _STOP_WALK_ROOTS:
        return True
    try:
        temp_root = Path(tempfile.gettempdir()).resolve()
        if path.resolve() == temp_root:
            return True
    except OSError:
        pass
    if sys.platform == "win32":
        sys_root = Path((os.environ.get("SystemRoot") or "").strip() or "C:\\Windows")
        sys_drive = (os.environ.get("SystemDrive") or "").strip() or "C:"
        stop_candidates: list[Path] = [
            sys_root,
            sys_root / "Temp",
            Path((os.environ.get("ProgramData") or "").strip() or "C:\\ProgramData"),
            Path((os.environ.get("ProgramFiles") or "").strip() or "C:\\Program Files"),
            Path((os.environ.get("ProgramFiles(x86)") or "").strip() or "C:\\Program Files (x86)"),
            Path((os.environ.get("PUBLIC") or "").strip() or f"{sys_drive}\\Users\\Public"),
        ]
        try:
            stop_candidates.append(Path.home().parent)
        except (OSError, RuntimeError):
            pass
        path_norm = os.path.normcase(os.path.normpath(str(path)))
        for cand in stop_candidates:
            try:
                if path.resolve() == cand.resolve():
                    return True
            except OSError:
                pass
            if path_norm == os.path.normcase(os.path.normpath(str(cand))):
                return True
        return False
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and bool(st.st_mode & 0o002)


def _is_usable_cli(candidate: Path) -> bool:
    raw = str(candidate)
    if not raw or _has_control_chars(raw):
        return False
    try:
        return candidate.is_file() and os.access(candidate, os.X_OK)
    except OSError:
        return False


def _node_executable_cli_candidates(node_raw: str) -> list[Path]:
    raw = node_raw.strip()
    if not raw or _has_control_chars(raw):
        return []
    node_path = Path(raw).expanduser()
    try:
        parent = node_path.resolve().parent
    except OSError:
        return []
    candidates: list[Path] = []
    seen: set[Path] = set()
    current = parent
    cli_names = ("dsh", "dsh.cmd", "dsh.exe") if sys.platform == "win32" else ("dsh",)
    for _ in range(5):
        if _is_stop_walk_root(current):
            break
        for rel_prefix in (("cli", "bin"), ("runtime", "cli", "bin")):
            for cli_name in cli_names:
                cand = current.joinpath(*rel_prefix, cli_name)
                if cand not in seen:
                    seen.add(cand)
                    candidates.append(cand)
        if current.parent == current:
            break
        current = current.parent
    return candidates


def find_dsh_cli(*, which: Callable[[str], str | None] | None = None) -> Path | None:
    """Locate an executable DeepSeek Harness CLI without following unsafe paths.

    Accepts executable CLI shims/symlinks returned by ``which("dsh")`` (plus
    ``dsh.cmd`` / ``dsh.exe`` on Windows), the default macOS app binary, or a
    sibling ``cli/bin/dsh`` derived from ``DSH_NODE_EXECUTABLE`` (stopping at
    ``/``, drive roots, or world-writable/temp roots), while rejecting
    non-executable files and paths containing control characters.
    """
    finder = which or shutil.which
    names = ("dsh", "dsh.cmd", "dsh.exe") if sys.platform == "win32" else ("dsh",)
    for name in names:
        found = finder(name)
        if isinstance(found, str) and found.strip() and not _has_control_chars(found):
            cand = Path(found.strip()).expanduser()
            if _is_usable_cli(cand):
                return cand
    if _is_usable_cli(DSH_DEFAULT_APP_CLI):
        return DSH_DEFAULT_APP_CLI
    node_exe = os.environ.get("DSH_NODE_EXECUTABLE", "")
    if node_exe.strip():
        for cand in _node_executable_cli_candidates(node_exe):
            if _is_usable_cli(cand):
                return cand
    return None


def dsh_launch_entry(
    name: str,
    *,
    which: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Build a local stdio MCP launch entry using an absolute Python interpreter."""
    _ = which
    if name in {DSH_REVIEWER_SERVER_NAME, "essay-reviewer"}:
        args = ["-m", "essay_writer", "--reviewer"]
    elif name in {DSH_WRITER_SERVER_NAME, "essay-writer"}:
        args = ["-m", "essay_writer"]
    else:
        raise ValueError(f"Unknown DeepSeek Harness server name: {name!r}")
    interpreter = serving_interpreter()
    command = str(interpreter) if interpreter is not None else os.path.abspath(sys.executable)
    if _has_control_chars(command) or any(_has_control_chars(arg) for arg in args):
        raise ValueError("DeepSeek Harness launch command contains an unsafe control character.")
    return {"command": command, "args": args}


def _yaml_single_quote(value: str) -> str:
    if _has_yaml_control_chars(value):
        raise ValueError("DeepSeek Harness YAML value contains an unsafe control character.")
    return "'" + value.replace("'", "''") + "'"


def _render_dsh_env_js() -> str:
    keys = ", ".join(_yaml_single_quote(key) for key in DSH_FORWARDED_ENV_VARS)
    return (
        f"Object.fromEntries([{keys}].flatMap((k) => "
        "(process.env[k] && process.env[k].trim()) ? [[k, process.env[k].trim()]] : []))"
    )


def _render_mcp_row(
    *,
    row_id: str,
    server_name: str,
    timeout_ms: int,
    entry: dict[str, Any],
) -> list[str]:
    command = _yaml_single_quote(str(entry["command"]))
    args_list = ", ".join(_yaml_single_quote(str(arg)) for arg in entry["args"])
    return [
        f"    - id: {row_id}",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {server_name}",
        "        transport: stdio",
        f"        command: {command}",
        f"        args: [{args_list}]",
        "        env: !!js >-",
        f"          {_render_dsh_env_js()}",
        "        failOnStartupError: true",
        f"        toolCallTimeoutMs: {timeout_ms}",
    ]


def render_dsh_package_json() -> dict[str, Any]:
    """Render ``package.json`` for the local DeepSeek Harness plugin bundle."""
    return {
        "name": DSH_PACKAGE_NAME,
        "version": __version__,
        "private": True,
        "description": (
            "Confirm-gated academic essay workflow with source tracking, "
            "independent review, and Word output for DeepSeek Harness."
        ),
        "type": "module",
        "exports": {
            "./locale/*.json": "./locale/*.json",
            "./icon": "./icon.svg",
        },
        "files": [
            "cordis.patch.yml",
            "locale/*.json",
            "icon.svg",
            "README.md",
        ],
        "dsh": {
            "bundle": {
                "patch": "./cordis.patch.yml",
            }
        },
    }


def render_dsh_cordis_patch(
    *,
    reviewer: bool = True,
    which: Callable[[str], str | None] | None = None,
) -> str:
    """Render ``cordis.patch.yml`` mounting writer (and optional reviewer) over stdio.

    Uses a single ``!!js`` expression returning a pure ``Record<string, string>``
    with only non-empty trimmed values because ``@deepseek-ai/dsh-mcp-client``
    validates ``env`` against ``z.dict(String)`` and rejects ``undefined``.
    """
    writer_entry = dsh_launch_entry(DSH_WRITER_SERVER_NAME, which=which)
    lines = [
        "- insert:",
        *_render_mcp_row(
            row_id="essay-writer-mcp",
            server_name=DSH_WRITER_SERVER_NAME,
            timeout_ms=DSH_WRITER_TIMEOUT_MS,
            entry=writer_entry,
        ),
    ]
    if reviewer:
        reviewer_entry = dsh_launch_entry(DSH_REVIEWER_SERVER_NAME, which=which)
        lines.extend(
            _render_mcp_row(
                row_id="essay-writer-reviewer-mcp",
                server_name=DSH_REVIEWER_SERVER_NAME,
                timeout_ms=DSH_REVIEWER_TIMEOUT_MS,
                entry=reviewer_entry,
            )
        )
    return "\n".join(lines) + "\n"


def render_dsh_locale_en(*, reviewer: bool = True) -> dict[str, Any]:
    """Render ``locale/en.json`` describing the Essay Writer MCP tools."""
    tools_desc = "mcp__essay_writer__*"
    if reviewer:
        tools_desc += " and isolated read-only review via mcp__essay_reviewer__essay_review"
    return {
        "meta": {
            "title": "Essay Writer",
            "description": (
                "Local confirm-gated academic essay workflow exposing "
                f"{tools_desc}. Reads settings and optional API keys from ~/.essay-writer."
            ),
        }
    }


def render_dsh_icon_svg() -> str:
    """Render a static self-contained quill SVG icon with no scripts or external URLs."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64" '
        'role="img" aria-label="Essay Writer">\n'
        '  <rect width="64" height="64" rx="14" fill="#1e293b"/>\n'
        '  <path d="M46 14C34 15 24 23 19 36l-4 14 14-4c13-5 21-15 22-27-1-2-3-4-5-5z" '
        'fill="#e2e8f0"/>\n'
        '  <path d="M19 46l18-18" stroke="#1e293b" stroke-width="2.5" stroke-linecap="round"/>\n'
        '  <path d="M16 50h20" stroke="#94a3b8" stroke-width="2.5" stroke-linecap="round"/>\n'
        "</svg>\n"
    )


def render_dsh_readme(*, reviewer: bool = True, profile: str = "desktop") -> str:
    """Render DSH-native README guidance for the local plugin bundle."""
    server_lines = [
        "- `essay_writer` (`mcp__essay_writer__*`): 7 stateless writer tools for project "
        "management, intake, research, drafting, compilation, system maintenance, and Camp Cite.",
    ]
    review_note = (
        "Delegate independent review to a fresh `subagent` or `workflow` running "
        "`mcp__essay_reviewer__essay_review` with zero writer conversation history."
        if reviewer
        else (
            "The isolated `essay_reviewer` server is currently disabled for this bundle. "
            "Re-run `essay-writer --attach-dsh` without `--no-reviewer` to enable it."
        )
    )
    if reviewer:
        server_lines.append(
            "- `essay_reviewer` (`mcp__essay_reviewer__essay_review`): 1 isolated reviewer tool "
            "for read-only manuscript inspection and verdict-only writes."
        )
    return (
        "# Essay Writer for DeepSeek Harness\n\n"
        f"Local DeepSeek Harness MCP bundle (`{DSH_PACKAGE_NAME}`) targeting profile `{profile}`.\n\n"
        "## Mounted MCP servers\n\n" + "\n".join(server_lines) + "\n\n"
        "## DeepSeek Harness workflow notes\n\n"
        "- Use `ask_user_question` for plain-language choices at workflow stops.\n"
        "- DeepSeek Harness negotiates `mcp_form_elicitation: false`, so Stops 1, 3, and 4 "
        "(and other confirm-gated actions) use the durable chat confirmation fallback via "
        "`confirm_action` / `discard_action`.\n"
        f"- {review_note}\n\n"
        "## Settings and secrets\n\n"
        "This bundle writes zero secret values to disk. It forwards only non-empty trimmed "
        "environment variables for optional API keys (`OPENALEX_API_KEY`, `CONSENSUS_API_KEY`, "
        "`GEMINI_API_KEY`, `TYPESAFE_API_KEY`, `OPENROUTER_API_KEY`) and leaves unset variables "
        "omitted so `~/.essay-writer/setup.secrets.json` is never shadowed. Shared settings stay "
        "in `~/.essay-writer/setup.json`.\n\n"
        "## Updating or re-attaching\n\n"
        "Run `essay-writer --update` to refresh this bundle after upgrades (preserving whether "
        "the reviewer server is enabled), or run `essay-writer --attach-dsh` directly. If "
        "DeepSeek Harness Desktop is open and holds the profile lock, quit it and re-run "
        "`essay-writer --attach-dsh`, or add this folder manually via "
        "`Plugins -> Add plugin`.\n"
    )


def _looks_like_profile_lock(text: str) -> bool:
    lowered = text.casefold()
    return any(marker in lowered for marker in _PROFILE_LOCK_MARKERS)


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


def dsh_reviewer_enabled(bundle_dir: Path) -> bool:
    """Return whether ``bundle_dir/cordis.patch.yml`` mounts ``essay_reviewer``.

    Defaults to ``True`` when the patch file is missing, unreadable, or symlinked.
    """
    patch_path = Path(bundle_dir).expanduser() / "cordis.patch.yml"
    if is_link(patch_path) or has_symlink_ancestor(patch_path):
        return True
    if not patch_path.is_file():
        return True
    try:
        content = patch_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return True
    return DSH_REVIEWER_SERVER_NAME in content or "essay-writer-reviewer-mcp" in content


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


def attach_dsh_plugin(
    *,
    reviewer: bool = True,
    profile: str | None = None,
    plugin_dir: Path | None = None,
    dsh_home_dir: Path | None = None,
    which: Callable[[str], str | None] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Write the 5-file DeepSeek Harness plugin bundle and register it via ``dsh``.

    Refuses invalid profile names, symlinks, and writes inside the code
    checkout. When the ``dsh`` CLI is missing, the desktop app holds the
    profile lock, registration fails, or profile ``package.json`` verification
    fails, the written bundle stays intact and ``ok: True`` is returned with
    ``registered: False`` and plain-English recovery guidance.
    """
    effective_home = Path(dsh_home_dir).expanduser() if dsh_home_dir is not None else dsh_home()
    try:
        resolved_profile = resolve_dsh_profile(profile, home=effective_home)
    except ValueError as exc:
        return {"ok": False, "host": "dsh", "reason": str(exc)}

    target = Path(plugin_dir).expanduser() if plugin_dir is not None else default_dsh_plugin_dir()
    abs_target = Path(os.path.abspath(str(target)))
    locale_dir = target / "locale"
    package_path = target / "package.json"
    patch_path = target / "cordis.patch.yml"
    locale_path = locale_dir / "en.json"
    icon_path = target / "icon.svg"
    readme_path = target / "README.md"
    bundle_files = (package_path, patch_path, locale_path, icon_path, readme_path)

    if (
        has_symlink_ancestor(target)
        or has_symlink_ancestor(abs_target)
        or (not target.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        return {
            "ok": False,
            "host": "dsh",
            "reason": "DeepSeek Harness plugin path cannot be or live under a symbolic link.",
        }
    for candidate in (target, locale_dir, *bundle_files):
        if is_link(candidate):
            return {
                "ok": False,
                "host": "dsh",
                "reason": "DeepSeek Harness plugin path cannot be a symbolic link.",
            }
    try:
        refuse_repo_write(abs_target)
        for file_path in bundle_files:
            refuse_repo_write(file_path)
    except RepoSaveRefused as exc:
        return {"ok": False, "host": "dsh", "reason": str(exc)}

    try:
        package_json = json.dumps(render_dsh_package_json(), indent=2) + "\n"
        cordis_patch = render_dsh_cordis_patch(reviewer=reviewer, which=which)
        locale_json = json.dumps(render_dsh_locale_en(reviewer=reviewer), indent=2) + "\n"
        icon_svg = render_dsh_icon_svg()
        readme_md = render_dsh_readme(reviewer=reviewer, profile=resolved_profile)
    except ValueError as exc:
        return {"ok": False, "host": "dsh", "reason": str(exc)}

    replace_text(package_path, package_json, mkdir=True, host_config=True)
    replace_text(patch_path, cordis_patch, mkdir=True, host_config=True)
    replace_text(locale_path, locale_json, mkdir=True, host_config=True)
    replace_text(icon_path, icon_svg, mkdir=True, host_config=True)
    replace_text(readme_path, readme_md, mkdir=True, host_config=True)

    servers = [DSH_WRITER_SERVER_NAME]
    if reviewer:
        servers.append(DSH_REVIEWER_SERVER_NAME)
    written = [str(path) for path in bundle_files]

    base_result: dict[str, Any] = {
        "ok": True,
        "host": "dsh",
        "package_name": DSH_PACKAGE_NAME,
        "profile": resolved_profile,
        "plugin_dir": str(target),
        "dsh_home": str(effective_home),
        "reviewer": reviewer,
        "servers": servers,
        "written": written,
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

    sub_env = dict(os.environ)
    if dsh_home_dir is not None or os.environ.get("DSH_HOME", "").strip():
        sub_env["DSH_HOME"] = str(effective_home)
    node_exe = os.environ.get("DSH_NODE_EXECUTABLE", "").strip()
    if node_exe:
        sub_env["DSH_NODE_EXECUTABLE"] = node_exe

    run_cmd = runner or subprocess.run
    argv = [str(cli), "plugin", "--profile", resolved_profile, "add", str(target.resolve())]
    try:
        completed = run_cmd(
            argv,
            check=False,
            capture_output=True,
            text=True,
            timeout=_DSH_CLI_TIMEOUT_SECONDS,
            env=sub_env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            **base_result,
            "registered": False,
            "registration_status": "cli_failed",
            "cli_path": str(cli),
            "detail": redaction.scrub(str(exc)),
            "next_step": _manual_add_next_step(target),
        }

    stdout = redaction.scrub(completed.stdout or "")
    stderr = redaction.scrub(completed.stderr or "")
    combined = "\n".join(part for part in (stderr.strip(), stdout.strip()) if part)
    if completed.returncode != 0:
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

    verified, verify_reason = _verify_dsh_profile_registration(
        effective_home,
        resolved_profile,
        DSH_PACKAGE_NAME,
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
