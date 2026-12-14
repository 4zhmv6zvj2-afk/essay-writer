"""Antigravity App plugin writer: manifest, stdio MCP config, and skill."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from essay_writer import __version__
from essay_writer.install.first_run_host import mcp_template, serving_interpreter, writer_script
from essay_writer.prompt_loader import text
from essay_writer.workspace.durable import replace_text

PLUGIN_NAME = "essay-writer"


def default_antigravity_plugin_dir() -> Path:
    """Default global Antigravity plugin folder under the user's home."""
    return Path.home() / ".gemini" / "config" / "plugins" / PLUGIN_NAME


def _entry_args(name: str, entry: dict[str, Any], *, vnext: bool = True) -> list[str]:
    raw_args = entry.get("args")
    if isinstance(raw_args, list) and all(isinstance(arg, str) for arg in raw_args):
        args = list(raw_args)
    else:
        args = ["--reviewer"] if name == "essay-reviewer" else []
    if vnext:
        if "--vnext" not in args:
            args = ["--vnext", *args]
    else:
        args = [arg for arg in args if arg != "--vnext"]
    return args


def antigravity_launch_entry(
    name: str,
    entry: dict[str, Any],
    *,
    which: Callable[[str], str | None] | None = None,
    vnext: bool = True,
) -> dict[str, Any]:
    """Build a local stdio MCP entry with an absolute executable path.

    macOS GUI apps often launch with a minimal PATH, so relative commands fail.
    Never emits remote URL fields (`url`, `uri`, or `serverUrl`).
    """
    module_args = ["-m", "essay_writer"]
    if vnext:
        module_args.append("--vnext")
    if name == "essay-reviewer":
        module_args.append("--reviewer")
    interpreter = serving_interpreter()
    if interpreter is not None:
        return {"command": str(interpreter), "args": module_args}
    finder = which or shutil.which
    found = finder("essay-writer")
    if found:
        return {
            "command": str(Path(found).resolve()),
            "args": _entry_args(name, entry, vnext=vnext),
        }
    script = writer_script()
    if script is not None:
        return {"command": str(script), "args": _entry_args(name, entry, vnext=vnext)}
    return {"command": str(Path(sys.executable).resolve()), "args": module_args}


def render_plugin_manifest() -> dict[str, Any]:
    """Valid Antigravity plugin.json payload with no unsupported top-level fields."""
    return {
        "name": PLUGIN_NAME,
        "displayName": "Essay Writer",
        "description": (
            "Confirm-gated academic essay workflow with source tracking, "
            "independent review, and Word output."
        ),
        "version": __version__,
        "suggestedPrompts": [
            "Start a new essay",
            "Continue my essay",
            "Check where my essay is up to",
            "Check for Essay Writer updates",
            "Set my writing voice profile",
            "Move an essay between Grok Bot and Antigravity",
        ],
    }


def render_plugin_mcp_config(
    *,
    reviewer: bool = True,
    which: Callable[[str], str | None] | None = None,
    vnext: bool = True,
) -> dict[str, Any]:
    """Build mcp_config.json from the shared placeholder template."""
    template = mcp_template()
    writer = template.get("essay-writer")
    if not isinstance(writer, dict):
        raise ValueError("The essay-writer MCP entry is missing.")
    servers: dict[str, dict[str, Any]] = {
        "essay-writer": antigravity_launch_entry("essay-writer", writer, which=which, vnext=vnext)
    }
    if reviewer:
        review = template.get("essay-reviewer")
        if not isinstance(review, dict):
            raise ValueError("The essay-reviewer MCP entry is missing.")
        servers["essay-reviewer"] = antigravity_launch_entry(
            "essay-reviewer", review, which=which, vnext=vnext
        )
    return {"mcpServers": servers}


def render_plugin_rules(*, vnext: bool = True) -> str:
    """Plain markdown rules body without YAML frontmatter."""
    prompt_path = "vnext/antigravity_skill.md" if vnext else "install/antigravity.md"
    return text(prompt_path, "rules") + "\n"


def render_plugin_skill(*, vnext: bool = True) -> str:
    """Skill markdown with YAML frontmatter for <plugin_dir>/skills/essay-writer/SKILL.md."""
    prompt_path = "vnext/antigravity_skill.md" if vnext else "install/antigravity.md"
    frontmatter = text(prompt_path, "skill").strip()
    return f"{frontmatter}\n\n{render_plugin_rules(vnext=vnext)}"


def _remove_legacy_agents_rules(target: Path) -> None:
    """Remove legacy rules/AGENTS.md (and empty rules/ dir) from older installs."""
    rules_dir = target / "rules"
    if rules_dir.is_symlink() or not rules_dir.is_dir():
        return
    legacy_agents = rules_dir / "AGENTS.md"
    if legacy_agents.is_file() or legacy_agents.is_symlink():
        legacy_agents.unlink()
    if not any(rules_dir.iterdir()):
        rules_dir.rmdir()


def attach_antigravity_plugin(
    *,
    reviewer: bool = True,
    plugin_dir: Path | None = None,
    which: Callable[[str], str | None] | None = None,
    vnext: bool = True,
) -> dict[str, Any]:
    """Write plugin.json, mcp_config.json, and skills/essay-writer/SKILL.md into the plugin directory.

    Removes any legacy rules/AGENTS.md from earlier installs (and removes the
    rules/ directory if empty). Leaves ~/.gemini/config/config.json and
    .grok/config.toml untouched and never calls ensure_grok().
    """
    target = (
        Path(plugin_dir).expanduser()
        if plugin_dir is not None
        else default_antigravity_plugin_dir()
    )
    skills_dir = target / "skills"
    plugin_skill_dir = skills_dir / PLUGIN_NAME
    for candidate in (target, skills_dir, plugin_skill_dir):
        if candidate.is_symlink():
            return {
                "ok": False,
                "host": "antigravity",
                "reason": "Antigravity plugin path cannot be a symbolic link.",
            }
    try:
        mcp_config = render_plugin_mcp_config(reviewer=reviewer, which=which, vnext=vnext)
    except ValueError as exc:
        return {"ok": False, "host": "antigravity", "reason": str(exc)}
    manifest = render_plugin_manifest()
    skill = render_plugin_skill(vnext=vnext)

    manifest_path = target / "plugin.json"
    mcp_path = target / "mcp_config.json"
    skill_path = target / "skills" / PLUGIN_NAME / "SKILL.md"

    replace_text(
        manifest_path,
        json.dumps(manifest, indent=2) + "\n",
        mkdir=True,
        host_config=True,
    )
    replace_text(
        mcp_path,
        json.dumps(mcp_config, indent=2) + "\n",
        mkdir=True,
        host_config=True,
    )
    replace_text(skill_path, skill, mkdir=True, host_config=True)
    _remove_legacy_agents_rules(target)

    servers = mcp_config["mcpServers"]
    return {
        "ok": True,
        "host": "antigravity",
        "plugin_name": PLUGIN_NAME,
        "plugin_dir": str(target),
        "customization_link": f"customization://{target.name}",
        "reviewer": reviewer,
        "vnext": vnext,
        "servers": list(servers),
        "written": [str(manifest_path), str(mcp_path), str(skill_path)],
    }
