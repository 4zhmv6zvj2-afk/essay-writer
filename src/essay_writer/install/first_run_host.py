"""Host config and attach: Grok Build MCP files.

This module owns the launch command written into an MCP entry, the JSON and
TOML merges, and the enable calls that make an already-open host pick up the
server. It also carries the MCP template lookup shared with the shells.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer.install.host_env import (
    RESIDUALS,
    Enable,
    has_unsafe_argv_char,
    mcp_template,
    serving_interpreter,
    writer_script,
    writer_script_candidates,
)
from essay_writer.workspace.durable import is_link, replace_text

# Canonical client-language rule. Shells and the bot sheet use this text.
LANGUAGE = (
    "Default to English in student chat. Match the language of the student's current "
    "message: reply in the same language family they used. Word files, stages, "
    "helpers, referencing styles (UK Harvard, Australian Harvard, APA 7th Edition), "
    "not-in-sources, and tool names stay English unless the brief requires otherwise. "
    "Do not translate authors, journals, paper titles, DOIs/URLs, in-text citations, "
    "module ids, tool names, or file names."
)

BOT_SHARE_NAME = "essay-bot.share.json"


def bot_share_document(servers: dict[str, Any]) -> dict[str, Any]:
    """Shareable Essay Bot JSON. MCP tables come from the shared template."""
    return {
        "name": "Essay Bot",
        "host_note": (
            "Template for Essay Bot. The person installing the tool publishes "
            "docs/templates/essay-bot.share.json through the host share tool on this computer."
        ),
        "switched_on": True,
        "instructions": "docs/templates/bot.md",
        "chat_tone": {"language": LANGUAGE},
        "server": "essay_writer.mcp.server_vnext",
        "mcpServers": servers,
        "delete": {
            "tool": "essay_project",
            "action": "delete",
            "confirmation": "essay_project(action='delete') stages a durable preview with tx_id; confirm via native popup or essay_draft(action='confirm_action', tx_id=...)",
            "where": ["grokbot", "local", "both"],
            "localPaths": (
                "where local needs each Word or zip path the student names. "
                "where both, when localPaths is omitted, uses Word and zip paths already stored "
                "for that sequence, or across every sequence when the whole module is deleted, "
                "and the default handoff names when those files are already there. "
                "Ask for a path only when none are there. A path the caller names is the list. "
                "Do not guess a path. Do not search Documents or home. "
                "Show the computer list, including when it is empty."
            ),
            "version": "Optional version id, such as MOD1004AA-2. Confirm removes only that version. Omit it to remove the whole module.",
            "skip_computer_list": False,
        },
    }


_writer_script_candidates = writer_script_candidates
_has_unsafe_argv_char = has_unsafe_argv_char


def mcp_launch_command() -> str:
    """Absolute path to the essay-writer script or running Python interpreter.

    A host whose PATH omits ~/.local/bin or virtualenv bin directories must
    still start the server from the command written into the MCP entry.
    """
    found = shutil.which("essay-writer")
    if found:
        return os.path.abspath(found)
    script = writer_script()
    if script is not None:
        return str(script)
    return os.path.abspath(sys.executable)


def _validate_launch_argv(command: object, args: object, label: str) -> tuple[str, list[str]]:
    if (
        not isinstance(command, str)
        or not command
        or _has_unsafe_argv_char(command)
        or not isinstance(args, list)
        or not all(isinstance(arg, str) and not _has_unsafe_argv_char(arg) for arg in args)
    ):
        raise ValueError(f"Invalid launch command or arguments for {label}.")
    return command, args


def _launch_entry(name: str, entry: dict[str, Any]) -> dict[str, Any]:
    interpreter = serving_interpreter()
    if interpreter is not None:
        args = ["-P", "-m", "essay_writer"] if sys.platform == "win32" else ["-m", "essay_writer"]
        if name == "essay-reviewer":
            args.append("--reviewer")
        cmd, valid_args = _validate_launch_argv(str(interpreter), args, name)
        return {"command": cmd, "args": valid_args}
    copied = json.loads(json.dumps(entry))
    if copied.get("command") == "essay-writer":
        raw_args = copied.get("args")
        if isinstance(raw_args, list) and all(isinstance(arg, str) for arg in raw_args):
            extra_args = [arg for arg in raw_args if arg != "--vnext"]
        else:
            extra_args = ["--reviewer"] if name == "essay-reviewer" else []
        args = ["-P", "-m", "essay_writer", *extra_args]
        # Preserve venv symlink paths on POSIX so pyvenv.cfg stays active.
        python_cmd = (
            str(Path(sys.executable).resolve())
            if sys.platform == "win32"
            else os.path.abspath(sys.executable)
        )
        cmd, valid_args = _validate_launch_argv(python_cmd, args, name)
        return {"command": cmd, "args": valid_args}
    cmd, valid_args = _validate_launch_argv(copied.get("command"), copied.get("args"), name)
    copied["command"] = cmd
    copied["args"] = valid_args
    return copied


def expose_writer_on_path(
    *,
    script: Path | None = None,
    search_dirs: list[str] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> str | None:
    """Link the installed script into a directory this shell already searches.

    Production calls with no arguments: it resolves the installed script and
    walks PATH. Tests pass an explicit script and a temp search directory (or a
    fake ``which``) so no test writes into the system PATH. Returns the bare
    name when the link is on a searched directory.
    """
    finder = which or shutil.which
    if finder("essay-writer"):
        return "essay-writer"
    if sys.platform == "win32":
        return None
    resolved = script if script is not None else writer_script()
    if resolved is None:
        return None
    dirs = (
        os.environ.get("PATH", "").split(os.pathsep) if search_dirs is None else list(search_dirs)
    )
    for folder in dirs:
        if not folder:
            continue
        dest_dir = Path(folder)
        if not dest_dir.is_dir() or not os.access(dest_dir, os.W_OK):
            continue
        dest = dest_dir / "essay-writer"
        if dest.exists():
            continue
        try:
            dest.symlink_to(resolved)
        except OSError:
            continue
        if dest.exists():
            return "essay-writer"
    return None


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Host attach JSON. This is the install, not a student save."""
    replace_text(
        path,
        json.dumps(payload, indent=2) + "\n",
        mkdir=True,
        host_config=True,
    )


def grok_config_home() -> str:
    """Grok CLI config home. Not the essay code install folder."""
    override = os.environ.get("GROK_HOME")
    if override is not None and override.strip():
        return str(Path(override).expanduser())
    return str(Path.home() / ".grok")


def enable_build_mcp(
    identifier: str,
    *,
    which: Callable[[str], str | None] | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Approve one server already written to .grok/config.toml.

    The defaults are the real ``grok`` lookup and ``subprocess.run``. Tests
    pass a fake ``which`` and runner to exercise enable and refusal branches.
    """
    finder = which or shutil.which
    grok = finder("grok")
    if not grok:
        return {"identifier": identifier, "enabled": False, "reason": "grok-cli-missing"}
    if _has_unsafe_argv_char(grok) or _has_unsafe_argv_char(identifier):
        return {"identifier": identifier, "enabled": False, "reason": "invalid launch argv"}
    run = runner or subprocess.run
    try:
        completed = run(
            [grok, "mcp", "enable", identifier],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"identifier": identifier, "enabled": False, "reason": str(exc)}
    return {
        "identifier": identifier,
        "enabled": completed.returncode == 0,
        "returncode": completed.returncode,
    }


def write_bot_share(project: Path, *, reviewer: bool = True) -> Path:
    """Write the shareable Essay Bot JSON beside the Grok attach file.

    The MCP tables are the same command and args the attach just wrote.
    """
    grok_dir = Path(project) / ".grok"
    path = grok_dir / BOT_SHARE_NAME
    if Path(project).is_symlink() or grok_dir.is_symlink() or path.is_symlink():
        raise ValueError("Grok config directory cannot be a symbolic link.")
    payload = bot_share_document(_template_servers(reviewer))
    _write_json(path, payload)
    return path


def repo_bot_share() -> dict[str, Any]:
    """Share JSON aligned with docs/templates/essay-bot.share.json."""
    template = mcp_template()
    servers = {"essay-writer": template["essay-writer"]}
    return bot_share_document(servers)


def _toml_string(value: str) -> str:
    return json.dumps(value).replace("\x7f", "\\u007f")


def _template_servers(reviewer: bool) -> dict[str, dict[str, Any]]:
    template = mcp_template()
    writer = template.get("essay-writer")
    if not isinstance(writer, dict):
        raise ValueError("The essay-writer MCP entry is missing.")
    servers = {"essay-writer": _launch_entry("essay-writer", writer)}
    if reviewer:
        review = template.get("essay-reviewer")
        if not isinstance(review, dict):
            raise ValueError("The essay-reviewer MCP entry is missing.")
        servers["essay-reviewer"] = _launch_entry("essay-reviewer", review)
    return servers


def render_server_table(name: str, entry: dict[str, Any]) -> str:
    """One [mcp_servers.<name>] table. Command and args come from the shared template."""
    command, args = _validate_launch_argv(entry.get("command"), entry.get("args"), name)
    rendered_args = "[" + ", ".join(_toml_string(arg) for arg in args) + "]"
    return (
        f"[mcp_servers.{name}]\n"
        f"command = {_toml_string(command)}\n"
        f"args = {rendered_args}\n"
        f"enabled = true\n"
    )


def render_build_config(reviewer: bool = False) -> str:
    servers = _template_servers(reviewer)
    tables = [render_server_table(name, servers[name]).rstrip("\n") for name in servers]
    return "\n".join(tables) + "\n"


_MANAGED_TOML_HEADERS = frozenset({"mcp_servers.essay-writer", "mcp_servers.essay-reviewer"})


def _strip_toml_comment(line: str) -> str:
    """Strip a trailing ``#`` comment outside single- or double-quoted TOML strings."""
    in_single = False
    in_double = False
    escaped = False
    for index, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
        elif ch == "'":
            in_single = True
        elif ch == "#":
            return line[:index]
    return line


def _normalize_toml_key(raw: str) -> str | None:
    """Parse a TOML table header key via tomllib for exact quote/dot normalization."""
    candidate = raw.strip()
    if not candidate:
        return None
    try:
        parsed = tomllib.loads(f"[{candidate}]\n")
    except tomllib.TOMLDecodeError:
        return None
    parts: list[str] = []
    node: Any = parsed
    while isinstance(node, dict) and len(node) == 1:
        key, value = next(iter(node.items()))
        parts.append(str(key))
        node = value
    return ".".join(parts) if parts else None


def _toml_header(line: str) -> tuple[bool, str] | None:
    """Return ``(is_array_of_tables, normalized_key)`` for a TOML header line, or None."""
    stripped = _strip_toml_comment(line).strip()
    if stripped.startswith("[[") and stripped.endswith("]]"):
        key = _normalize_toml_key(stripped[2:-2])
        return (True, key) if key is not None else None
    if stripped.startswith("[") and stripped.endswith("]") and not stripped.startswith("[["):
        key = _normalize_toml_key(stripped[1:-1])
        return (False, key) if key is not None else None
    return None


def _strip_toml_tables(text: str, headers: set[str] | frozenset[str]) -> str:
    kept: list[str] = []
    skipping = False
    for line in text.splitlines():
        header = _toml_header(line)
        if header is not None:
            is_array, name = header
            skipping = (not is_array) and (name in headers)
            if skipping:
                continue
        if skipping:
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _merge_build_toml(path: Path, reviewer: bool) -> None:
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Grok config path cannot be a symbolic link.")
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    body = _strip_toml_tables(existing, _MANAGED_TOML_HEADERS)
    addition = render_build_config(reviewer).rstrip("\n")
    text = f"{body}\n\n{addition}\n" if body else addition + "\n"
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Merged Grok config is not valid TOML: {exc}") from None
    replace_text(path, text, mkdir=True, host_config=True)


def resolve_build_config(
    user_config: Path | None = None, *, include_user: bool = True
) -> Path | None:
    """User grok config. Project .grok/config.toml is always written separately.

    ``include_user`` is an explicit policy: production leaves it True, and a
    test that must not touch the real home passes False. The documented
    GROK_HOME override still wins over the home fallback.
    """
    if user_config is not None:
        resolved_user = Path(user_config).expanduser()
        if resolved_user.parent.is_symlink() or resolved_user.is_symlink():
            raise ValueError("Grok config directory cannot be a symbolic link.")
        return resolved_user
    if not include_user:
        return None
    override = os.environ.get("GROK_HOME")
    if override is not None and override.strip():
        root = Path(override).expanduser()
        if root.is_symlink():
            raise ValueError("Grok config directory cannot be a symbolic link.")
        if root.is_dir():
            return root / "config.toml"
        return None
    home = Path.home() / ".grok"
    if home.is_symlink():
        raise ValueError("Grok config directory cannot be a symbolic link.")
    if home.is_dir():
        return home / "config.toml"
    return None


_MAX_CURSOR_MCP_BYTES = 2 * 1024 * 1024


def resolve_cursor_mcp_config(
    cursor_config: Path | None = None, *, include_user: bool = True
) -> Path | None:
    """User Grok Build Desktop MCP config (~/.cursor/mcp.json), if applicable.

    Returns an explicit path regardless of ``include_user``. Otherwise returns
    ``~/.cursor/mcp.json`` only when ``include_user`` is True and ``~/.cursor``
    exists as a non-symlink directory.
    """
    if cursor_config is not None:
        resolved = Path(cursor_config).expanduser()
        if is_link(resolved.parent) or is_link(resolved):
            raise ValueError("Grok Build Desktop config directory cannot be a symbolic link.")
        return resolved
    if not include_user:
        return None
    cursor_dir = Path.home() / ".cursor"
    if is_link(cursor_dir):
        raise ValueError("Grok Build Desktop config directory cannot be a symbolic link.")
    if cursor_dir.is_dir():
        target = cursor_dir / "mcp.json"
        if is_link(target):
            raise ValueError("Grok Build Desktop config directory cannot be a symbolic link.")
        return target
    return None


def _load_cursor_mcp_payload(path: Path) -> dict[str, Any]:
    if is_link(path.parent) or is_link(path):
        raise ValueError("Grok Build Desktop config directory cannot be a symbolic link.")
    if not path.is_file():
        return {}
    with path.open("rb") as handle:
        data = handle.read(_MAX_CURSOR_MCP_BYTES + 1)
    if len(data) > _MAX_CURSOR_MCP_BYTES:
        raise ValueError("Grok Build Desktop config exceeds maximum supported size.")
    try:
        raw = data.decode("utf-8")
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"Grok Build Desktop config is not valid JSON: {exc}") from None
    if not isinstance(payload, dict):
        raise ValueError("Grok Build Desktop config must be a JSON object.")
    if "mcpServers" in payload and not isinstance(payload["mcpServers"], dict):
        raise ValueError("Grok Build Desktop config mcpServers must be a JSON object.")
    return payload


def _merge_cursor_mcp_json(
    path: Path,
    servers: dict[str, dict[str, Any]],
    *,
    reviewer: bool,
    payload: dict[str, Any] | None = None,
) -> None:
    if is_link(path.parent) or is_link(path):
        raise ValueError("Grok Build Desktop config directory cannot be a symbolic link.")
    data = payload if payload is not None else _load_cursor_mcp_payload(path)
    mcp_servers = data.setdefault("mcpServers", {})
    mcp_servers["essay-writer"] = dict(servers["essay-writer"])
    if reviewer:
        mcp_servers["essay-reviewer"] = dict(servers["essay-reviewer"])
    else:
        mcp_servers.pop("essay-reviewer", None)
    _write_json(path, data)


def attach_build_mcp(
    project: Path,
    *,
    reviewer: bool = True,
    user_config: Path | None = None,
    cursor_config: Path | None = None,
    include_user: bool = True,
    enable: Enable | None = None,
) -> dict[str, Any]:
    """Merge essay-writer into project .grok/config.toml and user host configs.

    Grok Build reads [mcp_servers.<name>] from .grok/config.toml, and Grok
    Build Desktop reads ~/.cursor/mcp.json when ~/.cursor exists. Reviewer is
    on by default. ``include_user=False`` keeps the write to the project config
    only unless explicit user/cursor config paths are supplied.
    """
    project_path = Path(project)
    project_grok = project_path / ".grok"
    project_file = project_grok / "config.toml"
    if project_path.is_symlink() or project_grok.is_symlink() or project_file.is_symlink():
        return {"ok": False, "reason": "Grok config directory cannot be a symbolic link."}
    try:
        servers = _template_servers(reviewer)
        user_file = resolve_build_config(user_config, include_user=include_user)
        if user_file is not None and (user_file.parent.is_symlink() or user_file.is_symlink()):
            raise ValueError("Grok config directory cannot be a symbolic link.")
        cursor_file = resolve_cursor_mcp_config(
            cursor_config, include_user=(include_user and user_config is None)
        )
        cursor_payload = _load_cursor_mcp_payload(cursor_file) if cursor_file is not None else None
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": str(exc)}
    written = [project_file]
    try:
        _merge_build_toml(project_file, reviewer)
        if user_file is not None:
            _merge_build_toml(user_file, reviewer)
            written.append(user_file)
        if cursor_file is not None:
            _merge_cursor_mcp_json(cursor_file, servers, reviewer=reviewer, payload=cursor_payload)
            written.append(cursor_file)
        share = write_bot_share(project_path, reviewer=reviewer)
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": str(exc)}
    approver = enable or enable_build_mcp
    enabled = [approver(name) for name in servers]
    return {
        "ok": True,
        "reviewer": reviewer,
        "servers": list(servers),
        "project_config": str(project_file),
        "user_config": str(user_file) if user_file is not None else None,
        "cursor_config": str(cursor_file) if cursor_file is not None else None,
        "wrote": [str(path) for path in written],
        "enabled": enabled,
        "residual_id": "open-grok-session",
        "residual": RESIDUALS["open-grok-session"],
        "bot_share": str(share),
    }
