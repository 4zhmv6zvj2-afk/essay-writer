"""DeepSeek Harness (dsh) plugin bundle writer, registrar, and safety checks."""

from __future__ import annotations

import base64
import functools
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any, Final, Literal

import essay_ui
from essay_writer import __version__
from essay_writer.diagnostics import redaction
from essay_writer.install.first_run_host import serving_interpreter
from essay_writer.workspace.durable import RepoSaveRefused, refuse_repo_write, replace_text
from essay_writer.workspace.paths import has_symlink_ancestor, is_link

DSH_PACKAGE_NAME: Final[str] = "@local/essay-writer-mcp"
DSH_NPM_PACKAGE_NAME: Final[str] = "dsh-essay-writer"
DSH_WRITER_SERVER_NAME: Final[str] = "essay_writer"
DSH_REVIEWER_SERVER_NAME: Final[str] = "essay_reviewer"
DSH_UI_BRIDGE_ROW_ID: Final[str] = "essay-writer-ui"
DSH_WRITER_TIMEOUT_MS: Final[int] = 300_000
DSH_REVIEWER_TIMEOUT_MS: Final[int] = 120_000
DSH_NPM_STARTUP_TIMEOUT_MS: Final[int] = 180_000
DSH_NPM_NODE_ENGINE: Final[str] = "^22.19.0 || >=24.0.0"
DSH_NPM_DSH_ENGINE: Final[str] = ">=0.3.0-rc.2"
DSH_GITHUB_REPO: Final[str] = "4zhmv6zvj2-afk/essay-writer"
DSH_NPM_KEYWORDS: Final[tuple[str, ...]] = (
    "dsh-plugin",
    "deepseek-harness",
    "dsh",
    "cordis",
    "mcp",
    "essay",
    "academic",
)
DSH_NPM_FORWARDED_RUNTIME_ENV_VARS: Final[tuple[str, ...]] = (
    "DSH_HOME",
    "DSH_PRIMARY_RUNTIME",
)
DSH_MARKET_ICON_MAX_BYTES: Final[int] = 32 * 1024
DSH_MARKET_MAX_PUBLISH_TIMESTAMP: Final[int] = 100_000_000_000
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
DSH_CLIENT_INJECT_PACKAGES: Final[tuple[str, ...]] = (
    "@deepseek-ai/dsh-api-remotes",
    "@deepseek-ai/dsh-client-connection",
    "@deepseek-ai/dsh-client-locale",
    "@deepseek-ai/dsh-client-ui-conversation",
    "@deepseek-ai/dsh-client-ui-sidebar-right",
    "@deepseek-ai/dsh-client-ui-slots",
)

_PACKAGE_NAME_PLACEHOLDER: Final[str] = "__DSH_PACKAGE_NAME__"
_PACKAGE_NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:@[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,127}\Z"
)
_PROFILE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_SEMVER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)
_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}\Z")
_WHEEL_FILENAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^essay_writer-[0-9A-Za-z._-]+-py3-none-any\.whl\Z"
)
_DSH_CLI_TIMEOUT_SECONDS: Final[int] = 120
_WIN32_CLI_SUFFIXES: Final[frozenset[str]] = frozenset({".exe", ".com", ".cmd", ".bat"})
_WIN32_CMD_SHIM_SUFFIXES: Final[frozenset[str]] = frozenset({".cmd", ".bat"})
_WIN32_JS_SUFFIXES: Final[frozenset[str]] = frozenset({".js", ".mjs", ".cjs"})
_WIN32_CMD_META_RE: Final[re.Pattern[str]] = re.compile(r'[&|<>^%!()"\r\n\x00]')
_WIN32_DP0_JS_RE: Final[re.Pattern[str]] = re.compile(
    r'"?%~dp0[\\/]([^"\r\n&|<>^%!()]+?\.(?:mjs|cjs|js))"?',
    re.IGNORECASE,
)
_MAX_CMD_SHIM_BYTES: Final[int] = 16 * 1024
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


def validate_dsh_package_name(name: str) -> str:
    """Validate a DeepSeek Harness plugin package name or raise ``ValueError``."""
    if (
        not isinstance(name, str)
        or not name
        or ".." in name
        or _has_yaml_control_chars(name)
        or _PACKAGE_NAME_RE.fullmatch(name) is None
    ):
        raise ValueError(
            "DeepSeek Harness package name must be a valid scoped or unscoped lowercase "
            "npm package name without quotes, whitespace, or control characters."
        )
    return name


def validate_dsh_semver(version: str) -> str:
    """Validate a strict SemVer string for npm/market metadata or raise ``ValueError``."""
    if (
        not isinstance(version, str)
        or not version
        or ".." in version
        or _has_yaml_control_chars(version)
        or _SEMVER_RE.fullmatch(version) is None
    ):
        raise ValueError(f"Invalid SemVer version for DeepSeek Harness package: {version!r}")
    return version


def _compare_semver(left: str, right: str) -> int:
    """Compare two validated SemVer strings according to SemVer 2.0.0 precedence."""
    m_left = _SEMVER_RE.fullmatch(left)
    m_right = _SEMVER_RE.fullmatch(right)
    if m_left is None or m_right is None:
        raise ValueError("Cannot compare invalid SemVer strings.")
    core_left = (int(m_left.group(1)), int(m_left.group(2)), int(m_left.group(3)))
    core_right = (int(m_right.group(1)), int(m_right.group(2)), int(m_right.group(3)))
    if core_left != core_right:
        return -1 if core_left < core_right else 1
    pre_left = m_left.group(4)
    pre_right = m_right.group(4)
    if pre_left == pre_right:
        return 0
    if pre_left is None:
        return 1
    if pre_right is None:
        return -1
    left_ids = pre_left.split(".")
    right_ids = pre_right.split(".")
    for lid, rid in zip(left_ids, right_ids, strict=False):
        if lid == rid:
            continue
        l_num = lid.isdigit()
        r_num = rid.isdigit()
        if l_num and r_num:
            return -1 if int(lid) < int(rid) else 1
        if l_num != r_num:
            return -1 if l_num else 1
        return -1 if lid < rid else 1
    if len(left_ids) == len(right_ids):
        return 0
    return -1 if len(left_ids) < len(right_ids) else 1


def _validate_mode(mode: str) -> Literal["local", "npm"]:
    if mode == "local":
        return "local"
    if mode == "npm":
        return "npm"
    raise ValueError(f"Unsupported DeepSeek Harness bundle mode: {mode!r}")


def _resolve_package_name(package_name: str | None, mode: Literal["local", "npm"]) -> str:
    default_name = DSH_NPM_PACKAGE_NAME if mode == "npm" else DSH_PACKAGE_NAME
    return validate_dsh_package_name(default_name if package_name is None else package_name)


def validate_dsh_sha256(digest: str) -> str:
    """Validate a lowercase 64-character SHA-256 hex digest or raise ``ValueError``."""
    if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
        raise ValueError("SHA-256 digest must be 64 lowercase hexadecimal characters.")
    return digest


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
        for env_key in ("LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP"):
            configured = (os.environ.get(env_key) or "").strip()
            if configured and not _has_control_chars(configured):
                stop_candidates.append(Path(configured))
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
    if sys.platform == "win32":
        allowed = _WIN32_CLI_SUFFIXES
        raw_pathext = (os.environ.get("PATHEXT") or "").strip()
        if raw_pathext:
            env_exts = {ext.strip().lower() for ext in raw_pathext.split(";") if ext.strip()}
            allowed = allowed & env_exts
        try:
            return candidate.is_file() and candidate.suffix.lower() in allowed
        except OSError:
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
    cli_names = ("dsh.exe", "dsh.cmd", "dsh.bat") if sys.platform == "win32" else ("dsh",)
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


def _win32_local_app_cli_candidates() -> list[Path]:
    platform_name: str = sys.platform
    if platform_name != "win32":
        return []
    local_app_data = (os.environ.get("LOCALAPPDATA") or "").strip()
    if not local_app_data or _has_control_chars(local_app_data):
        return []
    cli_dir = (
        Path(local_app_data)
        / "Programs"
        / "DeepSeek Harness"
        / "resources"
        / "runtime"
        / "cli"
        / "bin"
    )
    return [cli_dir / "dsh.exe", cli_dir / "dsh.cmd"]


def find_dsh_cli(*, which: Callable[[str], str | None] | None = None) -> Path | None:
    """Locate an executable DeepSeek Harness CLI without following unsafe paths.

    Accepts executable CLI shims/symlinks returned by ``which`` (preferring
    ``dsh.exe`` before ``dsh.cmd`` / ``dsh.bat`` on Windows and rejecting
    ``.ps1``), the default Desktop app CLI binary on macOS and Windows, or a
    sibling ``cli/bin/dsh`` derived from ``DSH_NODE_EXECUTABLE`` (stopping at
    ``/``, drive roots, or world-writable/temp/profile roots), while rejecting
    non-executable files and paths containing control characters.
    """
    finder = which or shutil.which
    names = ("dsh.exe", "dsh.cmd", "dsh.bat", "dsh") if sys.platform == "win32" else ("dsh",)
    for name in names:
        found = finder(name)
        if isinstance(found, str) and found.strip() and not _has_control_chars(found):
            cand = Path(found.strip()).expanduser()
            if _is_usable_cli(cand):
                return cand
    for win_cand in _win32_local_app_cli_candidates():
        if _is_usable_cli(win_cand):
            return win_cand
    if _is_usable_cli(DSH_DEFAULT_APP_CLI):
        return DSH_DEFAULT_APP_CLI
    node_exe = os.environ.get("DSH_NODE_EXECUTABLE", "")
    if node_exe.strip():
        for cand in _node_executable_cli_candidates(node_exe):
            if _is_usable_cli(cand):
                return cand
    return None


def _resolve_win32_cmd_node_entrypoint(cli: Path) -> tuple[Path, Path] | None:
    """Resolve a sibling ``node.exe`` + JS entrypoint for a Windows ``.cmd``/``.bat`` shim."""
    p1 = cli.parent
    if _is_stop_walk_root(p1):
        return None
    p2 = p1.parent
    p2_allowed = p2 != p1 and not _is_stop_walk_root(p2)
    p3 = p2.parent
    p3_allowed = p2_allowed and p3 != p2 and not _is_stop_walk_root(p3)

    node_candidates: list[Path] = [p1 / "node.exe"]
    if p2_allowed:
        node_candidates.append(p2 / "node.exe")
    if p3_allowed:
        node_candidates.extend(
            [
                p3 / "node" / "node.exe",
                p3 / "node" / "bin" / "node.exe",
            ]
        )
    env_node = (os.environ.get("DSH_NODE_EXECUTABLE") or "").strip()
    if env_node and not _has_control_chars(env_node):
        node_candidates.append(Path(env_node).expanduser())

    node_exe: Path | None = None
    for cand in node_candidates:
        try:
            if (
                cand.suffix.lower() == ".exe"
                and not is_link(cand)
                and not has_symlink_ancestor(cand)
                and cand.is_file()
                and not _has_control_chars(str(cand))
            ):
                node_exe = cand
                break
        except OSError:
            continue
    if node_exe is None:
        return None

    try:
        allowed_root = p2.resolve() if p2_allowed else p1.resolve()
    except OSError:
        return None

    js_candidates: list[Path] = []
    try:
        if (
            not is_link(cli)
            and not has_symlink_ancestor(cli)
            and cli.is_file()
            and cli.stat().st_size <= _MAX_CMD_SHIM_BYTES
        ):
            shim_text = cli.read_text(encoding="utf-8", errors="replace")
            for match in _WIN32_DP0_JS_RE.finditer(shim_text):
                rel_raw = match.group(1).replace("\\", "/")
                if _has_control_chars(rel_raw):
                    continue
                raw_js = p1 / rel_raw
                if is_link(raw_js) or has_symlink_ancestor(raw_js):
                    continue
                resolved_js = raw_js.resolve()
                if not resolved_js.is_relative_to(allowed_root) or not resolved_js.is_file():
                    continue
                js_candidates.append(resolved_js)
    except OSError:
        pass

    js_candidates.extend(
        [
            cli.with_suffix(".mjs"),
            cli.with_suffix(".cjs"),
            cli.with_suffix(".js"),
        ]
    )
    if p2_allowed:
        js_candidates.extend(
            [
                p2 / "dist" / "cli.js",
                p2 / "bin" / "dsh.js",
                p2 / "index.js",
            ]
        )

    for js_cand in js_candidates:
        try:
            if (
                js_cand.suffix.lower() in _WIN32_JS_SUFFIXES
                and not is_link(js_cand)
                and not has_symlink_ancestor(js_cand)
                and js_cand.is_file()
                and js_cand.resolve().is_relative_to(allowed_root)
                and not _has_control_chars(str(js_cand))
            ):
                return node_exe, js_cand
        except OSError:
            continue
    return None


def _prepare_dsh_cli_argv(cli: Path, args: list[str]) -> list[str]:
    """Build a safe subprocess argv for ``dsh`` (hardened for Windows ``.cmd``/``.bat``)."""
    raw_argv = [str(cli), *args]
    platform_name: str = sys.platform
    if platform_name != "win32" or cli.suffix.lower() not in _WIN32_CMD_SHIM_SUFFIXES:
        return raw_argv

    resolved_node = _resolve_win32_cmd_node_entrypoint(cli)
    if resolved_node is not None:
        node_exe, js_entry = resolved_node
        return [str(node_exe), str(js_entry), *args]

    for part in raw_argv:
        if _WIN32_CMD_META_RE.search(part):
            raise ValueError(
                "DeepSeek Harness CLI argument contains unsafe Windows batch metacharacters."
            )

    comspec_raw = (os.environ.get("ComSpec") or "").strip()
    comspec = comspec_raw if comspec_raw and not _has_control_chars(comspec_raw) else "cmd.exe"
    inner = " ".join(f'"{part}"' for part in raw_argv)
    quoted_cmdline = f'"{inner}"'
    return [comspec, "/d", "/s", "/c", quoted_cmdline]


def dsh_launch_entry(
    name: str,
    *,
    which: Callable[[str], str | None] | None = None,
    interpreter: str | Path | None = None,
) -> dict[str, Any]:
    """Build a local stdio MCP launch entry using an absolute Python interpreter."""
    _ = which
    if name in {DSH_REVIEWER_SERVER_NAME, "essay-reviewer"}:
        args = ["-m", "essay_writer", "--reviewer"]
    elif name in {DSH_WRITER_SERVER_NAME, "essay-writer"}:
        args = ["-m", "essay_writer"]
    else:
        raise ValueError(f"Unknown DeepSeek Harness server name: {name!r}")
    if interpreter is not None:
        command = str(interpreter)
    else:
        resolved_interp = serving_interpreter()
        command = (
            str(resolved_interp) if resolved_interp is not None else os.path.abspath(sys.executable)
        )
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


def _render_dsh_npm_env_js() -> str:
    all_keys = (*DSH_FORWARDED_ENV_VARS, *DSH_NPM_FORWARDED_RUNTIME_ENV_VARS)
    keys = ", ".join(_yaml_single_quote(key) for key in all_keys)
    return (
        "Object.assign({ ELECTRON_RUN_AS_NODE: '1' }, "
        f"Object.fromEntries([{keys}].flatMap((k) => "
        "(process.env[k] && process.env[k].trim()) ? [[k, process.env[k].trim()]] : [])))"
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


def _render_npm_mcp_row(
    *,
    row_id: str,
    server_name: str,
    timeout_ms: int,
    package_name: str,
    extra_args: tuple[str, ...] = (),
) -> list[str]:
    launcher_specifier = f"{package_name}/launcher"
    resolve_expr = (
        'process.getBuiltinModule("node:module")'
        f'.createRequire(baseUrl).resolve("{launcher_specifier}")'
    )
    arg_lines = [f"          - !!js {_yaml_single_quote(resolve_expr)}"]
    for extra in extra_args:
        arg_lines.append(f"          - {_yaml_single_quote(extra)}")
    return [
        f"    - id: {row_id}",
        "      name: '@deepseek-ai/dsh-mcp-client'",
        "      config:",
        f"        serverName: {server_name}",
        "        transport: stdio",
        "        command: !!js process.execPath",
        "        args:",
        *arg_lines,
        "        env: !!js >-",
        f"          {_render_dsh_npm_env_js()}",
        f"        startupTimeoutMs: {DSH_NPM_STARTUP_TIMEOUT_MS}",
        "        failOnStartupError: false",
        f"        toolCallTimeoutMs: {timeout_ms}",
    ]


def _read_packaged_asset(filename: str) -> str:
    return (
        files("essay_writer.install.dsh_plugin")
        .joinpath("assets", filename)
        .read_text(encoding="utf-8")
    )


def render_dsh_runtime_manifest(
    *,
    version: str | None = None,
    wheel_sha256: str,
    wheel_filename: str | None = None,
    wheel_url: str | None = None,
) -> dict[str, str]:
    """Render validated ``runtime-manifest.json`` for the ``mode="npm"`` launcher."""
    validated_version = validate_dsh_semver(__version__ if version is None else version)
    validated_sha = validate_dsh_sha256(wheel_sha256)
    filename = (
        f"essay_writer-{validated_version}-py3-none-any.whl"
        if wheel_filename is None
        else wheel_filename
    )
    if (
        not isinstance(filename, str)
        or ".." in filename
        or _WHEEL_FILENAME_RE.fullmatch(filename) is None
    ):
        raise ValueError(f"Invalid wheel filename for runtime manifest: {filename!r}")
    expected_prefix = f"https://github.com/{DSH_GITHUB_REPO}/releases/download/"
    url = f"{expected_prefix}v{validated_version}/{filename}" if wheel_url is None else wheel_url
    if (
        not isinstance(url, str)
        or _has_yaml_control_chars(url)
        or "?" in url
        or "#" in url
        or ".." in url.split("/")
        or not url.startswith(expected_prefix)
        or not url.endswith(f"/{filename}")
    ):
        raise ValueError(f"Invalid release wheel URL for runtime manifest: {url!r}")
    return {
        "version": validated_version,
        "wheel_filename": filename,
        "wheel_sha256": validated_sha,
        "wheel_url": url,
    }


def render_dsh_package_json(
    *,
    package_name: str | None = None,
    mode: Literal["local", "npm"] = "local",
    version: str | None = None,
) -> dict[str, Any]:
    """Render ``package.json`` for the DeepSeek Harness plugin bundle."""
    validated_mode = _validate_mode(mode)
    validated_name = _resolve_package_name(package_name, validated_mode)
    validated_version = (
        __version__
        if version is None and validated_mode == "local"
        else validate_dsh_semver(__version__ if version is None else version)
    )
    if validated_mode == "local":
        pkg: dict[str, Any] = {
            "name": validated_name,
            "version": validated_version,
        }
        if validated_name.startswith("@local/"):
            pkg["private"] = True
        pkg.update(
            {
                "description": (
                    "Confirm-gated academic essay workflow with source tracking, "
                    "independent review, and Word output for DeepSeek Harness."
                ),
                "type": "module",
                "main": "lib/index.js",
                "icon": "icon.svg",
                "exports": {
                    ".": "./lib/index.js",
                    "./client": "./lib/client.js",
                    "./locale/*.json": "./locale/*.json",
                    "./icon": "./icon.svg",
                    "./package.json": "./package.json",
                },
                "files": [
                    "cordis.patch.yml",
                    "lib/**",
                    "assets/sources.html",
                    "locale/*.json",
                    "icon.svg",
                    "README.md",
                ],
                "dsh": {
                    "bundle": {
                        "patch": "./cordis.patch.yml",
                    },
                    "client": {
                        "platform": "web",
                        "inject": list(DSH_CLIENT_INJECT_PACKAGES),
                    },
                },
            }
        )
        return pkg

    return {
        "name": validated_name,
        "version": validated_version,
        "license": "AGPL-3.0-only",
        "description": (
            "Confirm-gated academic essay workflow with source tracking, "
            "independent review, and Word output for DeepSeek Harness."
        ),
        "repository": {
            "type": "git",
            "url": f"git+https://github.com/{DSH_GITHUB_REPO}.git",
        },
        "homepage": f"https://github.com/{DSH_GITHUB_REPO}",
        "bugs": {
            "url": f"https://github.com/{DSH_GITHUB_REPO}/issues",
        },
        "keywords": list(DSH_NPM_KEYWORDS),
        "engines": {
            "node": DSH_NPM_NODE_ENGINE,
            "dsh": DSH_NPM_DSH_ENGINE,
        },
        "type": "module",
        "main": "lib/index.js",
        "icon": "icon.svg",
        "exports": {
            ".": "./lib/index.js",
            "./client": "./lib/client.js",
            "./launcher": "./lib/launcher.mjs",
            "./locale/*.json": "./locale/*.json",
            "./icon": "./icon.svg",
            "./package.json": "./package.json",
        },
        "files": [
            "cordis.patch.yml",
            "lib/**",
            "assets/sources.html",
            "locale/*.json",
            "icon.svg",
            "runtime-manifest.json",
            "requirements-runtime.txt",
            "LICENSE",
            "README.md",
        ],
        "dsh": {
            "bundle": {
                "patch": "./cordis.patch.yml",
            },
            "client": {
                "platform": "web",
                "inject": list(DSH_CLIENT_INJECT_PACKAGES),
            },
        },
    }


def render_dsh_cordis_patch(
    *,
    package_name: str | None = None,
    reviewer: bool = True,
    which: Callable[[str], str | None] | None = None,
    interpreter: str | Path | None = None,
    mode: Literal["local", "npm"] = "local",
) -> str:
    """Render ``cordis.patch.yml`` mounting writer, optional reviewer, and UI bridge.

    Uses a single ``!!js`` expression returning a pure ``Record<string, string>``
    with only non-empty trimmed values because ``@deepseek-ai/dsh-mcp-client``
    validates ``env`` against ``z.dict(String)`` and rejects ``undefined``.
    """
    validated_mode = _validate_mode(mode)
    validated_name = _resolve_package_name(package_name, validated_mode)
    if validated_mode == "npm":
        lines = [
            "- insert:",
            *_render_npm_mcp_row(
                row_id="essay-writer-mcp",
                server_name=DSH_WRITER_SERVER_NAME,
                timeout_ms=DSH_WRITER_TIMEOUT_MS,
                package_name=validated_name,
            ),
        ]
        if reviewer:
            lines.extend(
                _render_npm_mcp_row(
                    row_id="essay-writer-reviewer-mcp",
                    server_name=DSH_REVIEWER_SERVER_NAME,
                    timeout_ms=DSH_REVIEWER_TIMEOUT_MS,
                    package_name=validated_name,
                    extra_args=("--reviewer",),
                )
            )
    else:
        writer_entry = dsh_launch_entry(
            DSH_WRITER_SERVER_NAME, which=which, interpreter=interpreter
        )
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
            reviewer_entry = dsh_launch_entry(
                DSH_REVIEWER_SERVER_NAME, which=which, interpreter=interpreter
            )
            lines.extend(
                _render_mcp_row(
                    row_id="essay-writer-reviewer-mcp",
                    server_name=DSH_REVIEWER_SERVER_NAME,
                    timeout_ms=DSH_REVIEWER_TIMEOUT_MS,
                    entry=reviewer_entry,
                )
            )
    lines.extend(
        [
            f"    - id: {DSH_UI_BRIDGE_ROW_ID}",
            f"      name: {_yaml_single_quote(validated_name)}",
            "      config: {}",
        ]
    )
    return "\n".join(lines) + "\n"


def render_dsh_locale_en(*, reviewer: bool = True) -> dict[str, Any]:
    """Render ``locale/en.json`` describing the Essay Writer MCP tools and sidebar UI."""
    tools_desc = "mcp__essay_writer__*"
    if reviewer:
        tools_desc += " and isolated read-only review via mcp__essay_reviewer__essay_review"
    return {
        "meta": {
            "title": "Essay Writer",
            "description": (
                "Local confirm-gated academic essay workflow with a right-sidebar companion UI "
                f"exposing {tools_desc}. Reads settings and optional API keys from ~/.essay-writer."
            ),
        }
    }


def render_dsh_icon_svg() -> str:
    """Return the static self-contained quill SVG icon with no scripts or external URLs."""
    return _read_packaged_asset("icon.svg")


def render_dsh_readme(
    *,
    package_name: str | None = None,
    reviewer: bool = True,
    profile: str = "desktop",
    mode: Literal["local", "npm"] = "local",
) -> str:
    """Render DSH-native README guidance for the local or npm plugin bundle."""
    validated_mode = _validate_mode(mode)
    validated_name = _resolve_package_name(package_name, validated_mode)
    server_lines = [
        "- `essay_writer` (`mcp__essay_writer__*`): 7 stateless writer tools for project "
        "management, intake, research, drafting, compilation, system maintenance, and Camp Cite.",
    ]
    if reviewer:
        server_lines.append(
            "- `essay_reviewer` (`mcp__essay_reviewer__essay_review`): 1 isolated reviewer tool "
            "for read-only manuscript inspection and verdict-only writes."
        )
    if validated_mode == "npm":
        review_note = (
            "Delegate independent review to a fresh `subagent` or `workflow` running "
            "`mcp__essay_reviewer__essay_review` with zero writer conversation history."
            if reviewer
            else "The isolated `essay_reviewer` server is disabled in this bundle."
        )
        return (
            "# Essay Writer for DeepSeek Harness\n\n"
            f"Installable DeepSeek Harness MCP & sidebar UI plugin (`{validated_name}`).\n\n"
            "## Mounted MCP servers and sidebar UI\n\n"
            + "\n".join(server_lines)
            + "\n- `essay-writer-ui`: right-sidebar tab hosting the 4-tab Progress, Sources, "
            "Writing Sheet, and Draft companion interface.\n\n"
            "## Verified Python runtime bootstrap\n\n"
            "On first launch, `lib/launcher.mjs` creates an isolated Python 3.12+ virtual "
            "environment under `~/.essay-writer/dsh-runtime/v<version>/`, installs hash-pinned "
            "binary dependencies from `requirements-runtime.txt` (`--require-hashes "
            "--only-binary=:all:`), downloads the pinned `essay_writer` release wheel over HTTPS, "
            "verifies its SHA-256 against `runtime-manifest.json`, and hands stdio directly to "
            "the Python MCP server.\n\n"
            "## DeepSeek Harness workflow notes\n\n"
            "- Use `ask_user_question` for plain-language choices at workflow stops.\n"
            "- DeepSeek Harness negotiates `mcp_form_elicitation: false`, so Stops 1, 3, and 4 "
            "(and other confirm-gated actions) use the durable chat confirmation fallback via "
            "`confirm_action` / `discard_action`.\n"
            f"- {review_note}\n\n"
            "## Settings and secrets\n\n"
            "This plugin writes zero secret values to disk. It forwards only non-empty trimmed "
            "environment variables for optional API keys (`OPENALEX_API_KEY`, `CONSENSUS_API_KEY`, "
            "`GEMINI_API_KEY`, `TYPESAFE_API_KEY`, `OPENROUTER_API_KEY`) and leaves unset variables "
            "omitted so `~/.essay-writer/setup.secrets.json` is never shadowed. Shared settings stay "
            "in `~/.essay-writer/setup.json`.\n\n"
            "## Updating\n\n"
            f"Update `{validated_name}` directly from DeepSeek Harness -> Plugins. Do not mutate "
            "`~/.essay-writer/dsh-runtime/` in place with `essay-writer --update`.\n"
        )

    review_note = (
        "Delegate independent review to a fresh `subagent` or `workflow` running "
        "`mcp__essay_reviewer__essay_review` with zero writer conversation history."
        if reviewer
        else (
            "The isolated `essay_reviewer` server is currently disabled for this bundle. "
            "Re-run `essay-writer --attach-dsh` without `--no-reviewer` to enable it."
        )
    )
    return (
        "# Essay Writer for DeepSeek Harness\n\n"
        f"Local DeepSeek Harness MCP & sidebar UI bundle (`{validated_name}`) targeting "
        f"profile `{profile}`.\n\n"
        "## Mounted MCP servers and sidebar UI\n\n"
        + "\n".join(server_lines)
        + "\n- `essay-writer-ui`: right-sidebar tab hosting the 4-tab Progress, Sources, "
        "Writing Sheet, and Draft companion interface.\n\n"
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


def render_dsh_bundle(
    *,
    package_name: str | None = None,
    reviewer: bool = True,
    profile: str = "desktop",
    which: Callable[[str], str | None] | None = None,
    interpreter: str | Path | None = None,
    mode: Literal["local", "npm"] = "local",
    version: str | None = None,
    wheel_sha256: str | None = None,
    requirements_text: str | None = None,
    license_text: str | None = None,
) -> dict[str, str]:
    """Render DeepSeek Harness plugin bundle files in leaf-first write order.

    ``mode="local"`` emits the exact 8 local-attach files.
    ``mode="npm"`` emits the 12 publishable ``dsh-essay-writer`` package files
    including ``lib/launcher.mjs``, ``runtime-manifest.json``,
    ``requirements-runtime.txt``, and ``LICENSE``.

    Leaf assets are ordered before ``cordis.patch.yml`` and ``package.json`` so an
    interrupted write or mid-write reload never leaves manifests pointing at missing
    assets. Loads ``sources.html`` with ``env={}`` so ambient overrides never leak
    into emitted bundles.
    """
    validated_mode = _validate_mode(mode)
    validated_name = _resolve_package_name(package_name, validated_mode)
    validated_profile = validate_dsh_profile_name(profile)

    host_js = _read_packaged_asset("host.mjs")
    client_template = _read_packaged_asset("client.cjs")
    if _PACKAGE_NAME_PLACEHOLDER not in client_template:
        raise ValueError("Packaged DeepSeek Harness client asset is missing package placeholder.")
    client_js = client_template.replace(_PACKAGE_NAME_PLACEHOLDER, validated_name)
    sources_html = essay_ui.load_sources_html(env={})
    locale_json = json.dumps(render_dsh_locale_en(reviewer=reviewer), indent=2) + "\n"
    icon_svg = render_dsh_icon_svg()
    readme_md = render_dsh_readme(
        package_name=validated_name,
        reviewer=reviewer,
        profile=validated_profile,
        mode=validated_mode,
    )
    cordis_patch = render_dsh_cordis_patch(
        package_name=validated_name,
        reviewer=reviewer,
        which=which,
        interpreter=interpreter,
        mode=validated_mode,
    )
    package_json = (
        json.dumps(
            render_dsh_package_json(
                package_name=validated_name,
                mode=validated_mode,
                version=version,
            ),
            indent=2,
        )
        + "\n"
    )

    if validated_mode == "local":
        return {
            "lib/index.js": host_js,
            "lib/client.js": client_js,
            "assets/sources.html": sources_html,
            "locale/en.json": locale_json,
            "icon.svg": icon_svg,
            "README.md": readme_md,
            "cordis.patch.yml": cordis_patch,
            "package.json": package_json,
        }

    if not wheel_sha256:
        raise ValueError("wheel_sha256 is required when rendering a mode='npm' bundle.")
    if not isinstance(requirements_text, str) or not requirements_text.strip():
        raise ValueError("requirements_text is required when rendering a mode='npm' bundle.")
    if not isinstance(license_text, str) or not license_text.strip():
        raise ValueError("license_text is required when rendering a mode='npm' bundle.")

    launcher_mjs = _read_packaged_asset("launcher.mjs")
    runtime_manifest = render_dsh_runtime_manifest(version=version, wheel_sha256=wheel_sha256)
    runtime_manifest_json = json.dumps(runtime_manifest, indent=2) + "\n"

    return {
        "lib/index.js": host_js,
        "lib/client.js": client_js,
        "lib/launcher.mjs": launcher_mjs,
        "assets/sources.html": sources_html,
        "locale/en.json": locale_json,
        "icon.svg": icon_svg,
        "runtime-manifest.json": runtime_manifest_json,
        "requirements-runtime.txt": requirements_text,
        "LICENSE": license_text,
        "README.md": readme_md,
        "cordis.patch.yml": cordis_patch,
        "package.json": package_json,
    }


def _validate_publish_timestamp(ts: int) -> int:
    if (
        isinstance(ts, bool)
        or not isinstance(ts, int)
        or ts < 0
        or ts >= DSH_MARKET_MAX_PUBLISH_TIMESTAMP
    ):
        raise ValueError(
            "DeepSeek Harness market publishTimestamp must be an integer Unix timestamp "
            f"in [0, {DSH_MARKET_MAX_PUBLISH_TIMESTAMP})."
        )
    return ts


def render_dsh_market_index(
    *,
    version: str | None = None,
    publish_timestamp: int,
    existing_index: Mapping[str, Any] | None = None,
    package_name: str = DSH_NPM_PACKAGE_NAME,
) -> dict[str, Any]:
    """Render or merge a DSH Discover Format 1 plugin market index JSON object.

    Validates SemVer versions, deduplicates by version, sorts versions descending
    by SemVer precedence, and embeds the packaged SVG icon as a base64 data URI
    strictly within the 32 KiB decoded size limit.
    """
    validated_name = validate_dsh_package_name(package_name)
    validated_version = validate_dsh_semver(__version__ if version is None else version)
    validated_ts = _validate_publish_timestamp(publish_timestamp)

    icon_svg = render_dsh_icon_svg()
    icon_bytes = icon_svg.encode("utf-8")
    if len(icon_bytes) == 0 or len(icon_bytes) > DSH_MARKET_ICON_MAX_BYTES:
        raise ValueError(f"DeepSeek Harness market icon exceeds {DSH_MARKET_ICON_MAX_BYTES} bytes.")
    icon_data_uri = "data:image/svg+xml;base64," + base64.b64encode(icon_bytes).decode("ascii")

    new_version_entry: dict[str, Any] = {
        "version": validated_version,
        "publishTimestamp": validated_ts,
        "source": {"type": "npm"},
        "engines": {
            "node": DSH_NPM_NODE_ENGINE,
            "dsh": DSH_NPM_DSH_ENGINE,
        },
    }

    versions_by_semver: dict[str, dict[str, Any]] = {}
    other_plugins: list[dict[str, Any]] = []
    title: dict[str, str] = {"en": "Essay Writer"}
    description: dict[str, str] = {"en": "Official Essay Writer plugin index for DeepSeek Harness."}
    metadata: dict[str, Any] = {}

    if existing_index is not None:
        if not isinstance(existing_index, Mapping):
            raise ValueError("Existing DeepSeek Harness market index must have format == 1.")
        existing_format = existing_index.get("format")
        if (
            isinstance(existing_format, bool)
            or not isinstance(existing_format, int)
            or existing_format != 1
        ):
            raise ValueError("Existing DeepSeek Harness market index must have format == 1.")
        raw_plugins = existing_index.get("plugins")
        if not isinstance(raw_plugins, list):
            raise ValueError("Existing DeepSeek Harness market index must have a plugins list.")
        if isinstance(existing_index.get("title"), Mapping) and isinstance(
            existing_index["title"].get("en"), str
        ):
            title = {str(k): str(v) for k, v in existing_index["title"].items()}
        if isinstance(existing_index.get("description"), Mapping) and isinstance(
            existing_index["description"].get("en"), str
        ):
            description = {str(k): str(v) for k, v in existing_index["description"].items()}
        if isinstance(existing_index.get("metadata"), Mapping):
            metadata = dict(existing_index["metadata"])

        for raw_plugin in raw_plugins:
            if not isinstance(raw_plugin, Mapping):
                raise ValueError("Existing market index plugin entry must be a JSON object.")
            if raw_plugin.get("name") != validated_name:
                other_plugins.append(dict(raw_plugin))
                continue
            raw_versions = raw_plugin.get("versions")
            if not isinstance(raw_versions, list):
                raise ValueError("Existing market index plugin versions must be a list.")
            for raw_ver in raw_versions:
                if not isinstance(raw_ver, Mapping):
                    raise ValueError("Existing market index version entry must be a JSON object.")
                ver_str = validate_dsh_semver(str(raw_ver.get("version") or ""))
                ver_ts = _validate_publish_timestamp(raw_ver.get("publishTimestamp"))  # type: ignore[arg-type]
                source_obj = raw_ver.get("source")
                if not isinstance(source_obj, Mapping) or source_obj.get("type") != "npm":
                    raise ValueError(
                        f"Existing market index version {ver_str!r} must have source.type == 'npm'."
                    )
                entry_copy: dict[str, Any] = {
                    "version": ver_str,
                    "publishTimestamp": ver_ts,
                    "source": {"type": "npm"},
                }
                if isinstance(raw_ver.get("engines"), Mapping):
                    entry_copy["engines"] = {str(k): str(v) for k, v in raw_ver["engines"].items()}
                versions_by_semver[ver_str] = entry_copy

    versions_by_semver[validated_version] = new_version_entry
    sorted_versions = [
        versions_by_semver[ver]
        for ver in sorted(
            versions_by_semver.keys(),
            key=functools.cmp_to_key(_compare_semver),
            reverse=True,
        )
    ]

    plugin_entry: dict[str, Any] = {
        "name": validated_name,
        "title": {"en": "Essay Writer"},
        "description": {
            "en": (
                "Confirm-gated academic essay workflow with source tracking, "
                "independent review, and Word output for DeepSeek Harness."
            )
        },
        "icon": icon_data_uri,
        "author": "Ron",
        "homepage": f"https://github.com/{DSH_GITHUB_REPO}",
        "repository": {"url": f"https://github.com/{DSH_GITHUB_REPO}"},
        "metadata": {
            "keywords": list(DSH_NPM_KEYWORDS),
        },
        "versions": sorted_versions,
    }

    return {
        "format": 1,
        "title": title,
        "description": description,
        "metadata": metadata,
        "plugins": [plugin_entry, *other_plugins],
    }


def write_dsh_market_index(target: Path, index: Mapping[str, Any]) -> Path:
    """Validate target safety and atomically write ``dsh-market-index.json``."""
    resolved_target = Path(target).expanduser()
    abs_target = Path(os.path.abspath(str(resolved_target)))
    if (
        is_link(resolved_target)
        or has_symlink_ancestor(resolved_target)
        or has_symlink_ancestor(abs_target)
        or (not resolved_target.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError(
            "DeepSeek Harness market index path cannot be or live under a symbolic link."
        )
    refuse_repo_write(abs_target)
    payload = json.dumps(index, indent=2) + "\n"
    replace_text(resolved_target, payload, mkdir=True, host_config=True)
    return resolved_target


def write_dsh_bundle(target: Path, bundle: Mapping[str, str]) -> list[Path]:
    """Validate target safety and write ``bundle`` files in leaf-first order.

    Refuses symlinks/junctions on the target directory, any ancestor, any
    emitted subdirectory (``lib/``, ``assets/``, ``locale/``), or any emitted
    file, and refuses writes inside the repository checkout.
    """
    resolved_target = Path(target).expanduser()
    abs_target = Path(os.path.abspath(str(resolved_target)))
    if (
        has_symlink_ancestor(resolved_target)
        or has_symlink_ancestor(abs_target)
        or (not resolved_target.is_absolute() and has_symlink_ancestor(Path.cwd()))
    ):
        raise ValueError("DeepSeek Harness plugin path cannot be or live under a symbolic link.")

    ordered_paths: list[tuple[Path, str]] = []
    dirs_to_check: list[Path] = [resolved_target]
    seen_dirs: set[Path] = {resolved_target}
    for rel_path, content in bundle.items():
        file_path = resolved_target / rel_path
        ordered_paths.append((file_path, content))
        cur = file_path.parent
        while cur != resolved_target and cur != cur.parent:
            if cur not in seen_dirs:
                seen_dirs.add(cur)
                dirs_to_check.append(cur)
            cur = cur.parent

    for candidate in (*dirs_to_check, *(p for p, _ in ordered_paths)):
        if is_link(candidate):
            raise ValueError("DeepSeek Harness plugin path cannot be a symbolic link.")

    refuse_repo_write(abs_target)
    for file_path, _ in ordered_paths:
        refuse_repo_write(file_path)

    written: list[Path] = []
    for file_path, content in ordered_paths:
        replace_text(file_path, content, mkdir=True, host_config=True)
        written.append(file_path)
    return written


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
            which=which,
            interpreter=interpreter,
        )
        written_paths = write_dsh_bundle(target, bundle)
    except (ValueError, RepoSaveRefused) as exc:
        return {"ok": False, "host": "dsh", "reason": str(exc)}

    servers = [DSH_WRITER_SERVER_NAME]
    if reviewer:
        servers.append(DSH_REVIEWER_SERVER_NAME)
    written = [str(path) for path in written_paths]

    base_result: dict[str, Any] = {
        "ok": True,
        "host": "dsh",
        "package_name": validated_package,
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
    try:
        argv = _prepare_dsh_cli_argv(
            cli,
            ["plugin", "--profile", resolved_profile, "add", str(target.resolve())],
        )
    except ValueError as exc:
        return {
            **base_result,
            "registered": False,
            "registration_status": "cli_failed",
            "cli_path": str(cli),
            "detail": redaction.scrub(str(exc)),
            "next_step": _manual_add_next_step(target),
        }

    try:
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
