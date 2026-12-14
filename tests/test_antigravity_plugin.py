"""Tests for Antigravity App plugin attach, rules, CLI wiring, and setup guide."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from essay_writer import __version__
from essay_writer.install import first_run
from essay_writer.install.antigravity_plugin import (
    PLUGIN_NAME,
    antigravity_launch_entry,
    attach_antigravity_plugin,
    default_antigravity_plugin_dir,
    render_plugin_manifest,
    render_plugin_mcp_config,
    render_plugin_rules,
    render_plugin_skill,
)
from essay_writer.install.first_run import _parse
from essay_writer.install.first_run import main as first_run_cli_main
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.server import first_run_request
from essay_writer.server import main as server_main

REPO = Path(__file__).resolve().parents[1]


def _forbid_call(*_args, **_kwargs):
    raise AssertionError("this helper must not be called for Antigravity attach")


def test_default_antigravity_plugin_dir_uses_home_gemini_plugins(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)

    assert PLUGIN_NAME == "essay-writer"
    assert (
        default_antigravity_plugin_dir() == home / ".gemini" / "config" / "plugins" / "essay-writer"
    )


def test_render_plugin_manifest_uses_only_valid_fields():
    manifest = render_plugin_manifest()
    assert set(manifest) == {"name", "displayName", "description", "version", "suggestedPrompts"}
    assert "logo" not in manifest
    assert manifest["name"] == "essay-writer"
    assert manifest["displayName"] == "Essay Writer"
    assert manifest["version"] == __version__
    assert isinstance(manifest["description"], str) and manifest["description"].strip()
    assert manifest["suggestedPrompts"] == [
        "Start a new essay",
        "Continue my essay",
        "Check where my essay is up to",
        "Check for Essay Writer updates",
        "Set my writing voice profile",
        "Move an essay between Grok Bot and Antigravity",
    ]


def test_render_plugin_rules_is_plain_markdown_with_student_and_subagent_rules():
    rules = render_plugin_rules(vnext=False)
    assert rules == prompt_text("install/antigravity.md", "rules") + "\n"
    assert rules.endswith("\n")
    assert not rules.lstrip().startswith("---")
    assert "invent-forbid" not in rules.casefold()

    lowered = rules.casefold()
    assert "student's language" in lowered
    assert "中文" not in rules
    assert "pack" not in lowered
    assert "terminal" in lowered
    assert "essay_health" in rules
    assert "essay_setup" in rules
    assert "~/Library/Application Support/EssayWriter/app" in rules
    assert "~/Library/Application Support/EssayWriter/KB1" in rules
    assert "~/.essay-writer/setup.json" in rules
    assert "setup.secrets.json" in rules
    assert "~/Documents/Essay Bot" in rules
    assert "essay-writer --remember-mac-dir ok" in rules
    assert "essay-writer --set-keys" in rules
    assert "--set-keys --key" in rules
    assert "paste" in lowered and "chat" in lowered
    assert "acknowledge_skipped_searches" in rules
    assert "consensus" in lowered
    assert "unpaywall" in lowered
    assert "openalex" in lowered
    assert "confirm" in lowered
    assert "never submit" in lowered or "do not submit" in lowered
    assert "essay_review" in rules
    assert "define_subagent" in rules or "invoke_subagent" in rules
    assert "stage 6" in lowered and "stage 9" in lowered
    assert "stage 4b" in lowered
    assert "(recommended)" in lowered
    assert 'model="flash"' in lowered
    assert 'model="inherit"' in lowered
    assert "batches of 3 to 4" in lowered
    assert "inherit" in lowered
    assert "essay_files" in rules
    assert "essay_gates" in rules
    assert "essay_projects" in rules
    assert 'essay_voice_profile(action="read")' in rules
    assert "essay_copy_open" not in rules
    assert "essay_stage(read)" not in rules
    assert "essay_research_full" in rules
    assert "essay_draft_validate" in rules
    assert "failed_gates" in rules
    assert "previewfingerprint" in lowered
    assert "cardaction" in lowered
    assert "ask_question" in rules
    assert "is_multi_select" in rules
    assert "unnumbered" in lowered
    assert "skip" in lowered and "not confirmed" in lowered
    assert "--check-update" in rules
    assert "--update" in rules
    assert "customization://essay-writer" in rules


def test_render_plugin_rules_covers_daily_student_ux_flows():
    rules = render_plugin_rules(vnext=False)
    lowered = rules.casefold()

    assert "pack" not in lowered
    assert "invent-forbid" not in lowered
    assert "中文" not in rules

    # 1. Streamlined Quick Start onboarding.
    assert "quick start" in lowered
    assert "~/Documents/Essay Bot" in rules
    assert "skip for now" in lowered or "skip-for-now" in lowered
    assert "essay_setup" in rules
    assert "acknowledge_skipped_searches" in rules
    assert "acknowledge_skipped_searches=true" in rules
    assert "without an extra refusal loop" in lowered
    assert "right before stage 5" in lowered
    assert "first-run setup" in lowered

    # 2. Step progress header, slow-step heads-up, and action-oriented buttons.
    assert "step x of 10" in lowered
    assert "Step 4a of 10 — Annotated bibliography" in rules
    assert "Step 4b of 10 — Critical review" in rules
    assert "progress notes" in lowered and "multi-batch" in lowered
    assert "heads-up" in lowered
    assert "first draft" in lowered
    assert "action-oriented" in lowered

    # 3. Chat drag-and-drop PDF/DOCX ingestion.
    assert "case study" in lowered
    assert "company report" in lowered
    assert "paywalled" in lowered
    assert "upload folder" in lowered
    assert "essay_intake" in rules

    # 4. Stage 4a paywall choice card.
    assert "stage 4a" in lowered
    assert "download leftovers first" in lowered
    assert "essay_download_remaining" in rules
    assert "university library" in lowered
    assert "open-access" in lowered
    assert "clickable" in lowered and "link" in lowered

    # 5. Guided resume across chats.
    assert 'essay_projects(view="continue")' in rules
    assert "essay_health" in rules
    assert "essay_gates(essay_id=" in rules
    assert "essay_version_new" in rules
    assert "switch" in lowered and "fresh version" in lowered

    # 5b. Stage 5 auto-save exception.
    assert "stage 5" in lowered and "no confirm card" in lowered
    assert "without skipping any confirm gate or auto-saving:" not in lowered
    assert "stage 5's preview-save exception" in lowered

    # 6. 1-click Stage 10 finish card.
    assert "stage 10" in lowered
    assert "(Recommended) Open the Word file now" in rules
    assert "Show in Finder" in rules
    assert "open -R" in rules
    assert "Done for now" in rules
    assert "submission" in lowered

    # 7. Silent self-healing for mechanical internal gate refusals.
    assert "self-heal" in lowered or "silently" in lowered
    assert "word-band" in lowered or "word band" in lowered
    assert "marker" in lowered
    assert "jargon" in lowered


def test_render_plugin_skill_has_yaml_frontmatter_and_ux_speed_rules():
    skill = render_plugin_skill(vnext=False)
    assert skill.startswith("---\nname: essay-writer\ndescription: ")
    parts = skill.split("---\n", 2)
    assert len(parts) == 3
    frontmatter = parts[1]
    body = parts[2]
    assert "name: essay-writer\n" in frontmatter
    assert "description:" in frontmatter
    front_lower = frontmatter.casefold()
    assert "essay" in front_lower
    assert "report" in front_lower
    assert "reflective diary" in front_lower
    assert "update" in front_lower
    assert "never" in front_lower and "coding" in front_lower

    assert body.startswith("\n")
    assert body.lstrip("\n") == render_plugin_rules(vnext=False)
    assert "invent-forbid" not in skill.casefold()
    assert "中文" not in skill
    assert "pack" not in skill.casefold()
    assert "(Recommended)" in skill
    assert 'Model="flash"' in skill
    assert "3 to 4 parallel" in skill
    assert "inherit" in skill
    assert "ask_question" in skill


def test_render_plugin_rules_specifies_mixed_workflow_swarm_and_portable_tiering():
    rules = render_plugin_rules(vnext=False)
    skill = render_plugin_skill(vnext=False)

    for content in (rules, skill):
        lowered = content.casefold()
        assert "pack" not in lowered
        assert "invent-forbid" not in lowered
        assert "中文" not in content
        for codename in ("hydrogen", "neon", "grok-4.7"):
            assert codename not in lowered

        # Stage 4a & Stage 4b two-tier run_workflow with invoke_subagent fallback.
        assert "run_workflow" in content
        assert "flash_lite" in content
        assert "stage 4a" in lowered and "stage 4b" in lowered
        assert "3 to 4 parallel" in lowered
        assert "batches of 3 to 4" in lowered
        assert "invoke_subagent" in content
        assert "source_id" in content
        assert "needs_visual_check" in content
        assert "extracted_text" in content
        assert "page_image" in content
        assert "eyeballing" in lowered
        assert "without naming any model" in lowered

        # Post-Stage 4b evidence-grounded debate swarm.
        assert "swarm" in lowered
        assert "argumentative tension" in lowered
        assert "never by word count" in lowered
        assert "student-outline.md" in content
        assert "student-outline/" in content
        assert "reflective diar" in lowered and "descriptive report" in lowered
        assert "advocate" in lowered
        assert "challenger" in lowered
        assert "brief-auditor" in lowered
        assert 'swarm(action="models")' in content
        assert "sources.json" in content
        assert "fork" in lowered
        assert "essay_stage" in content
        assert "evidence map" in lowered
        assert "kill" in lowered

        # Single-writer Stage 5 and Stage 8.
        assert "stage 5" in lowered and "stage 8" in lowered
        assert "single main writer" in lowered or "single writer" in lowered
        assert "never swarm-draft" in lowered

        # Strict Stage 6 and Stage 9 independent review isolation.
        assert "never call `essay_review` directly from the main writer chat" in lowered
        assert "never share a swarm board" in lowered
        assert "persistent swarm board" in lowered
        assert "inside a fresh stage 9" in lowered
        assert "never directly from the main essay conversation" in lowered
        assert "claim-auditor" in lowered
        assert "craft-spotter" in lowered
        assert "rubric-marker" in lowered
        assert "cross-model" in lowered
        assert "1 cross-check round" in lowered

        # Portable role-based model binding.
        assert "never hardcode model codenames" in lowered
        assert 'model="inherit"' in lowered
        assert 'model="flash"' in lowered


def test_render_plugin_vnext_default_skill_and_rules_use_seven_tool_surface():
    rules = render_plugin_rules()
    skill = render_plugin_skill()

    assert rules == prompt_text("vnext/antigravity_skill.md", "rules") + "\n"
    assert rules.endswith("\n")
    assert not rules.lstrip().startswith("---")

    assert skill.startswith("---\nname: essay-writer\ndescription: ")
    parts = skill.split("---\n", 2)
    assert len(parts) == 3
    frontmatter, body = parts[1], parts[2]
    assert "name: essay-writer\n" in frontmatter
    front_lower = frontmatter.casefold()
    assert "essay" in front_lower
    assert "report" in front_lower
    assert "reflective diary" in front_lower
    assert "never" in front_lower and "coding" in front_lower
    assert body.startswith("\n")
    assert body.lstrip("\n") == rules

    # All 7 vNext tools are documented.
    for tool_name in (
        "essay_project",
        "essay_intake",
        "essay_research",
        "essay_draft",
        "essay_compile",
        "essay_system",
        "essay_review",
    ):
        assert tool_name in rules, tool_name

    # Zero legacy-only 28-tool names leak into the vNext skill.
    legacy_only_tools = (
        "essay_health",
        "essay_setup",
        "essay_projects",
        "essay_project_archive",
        "essay_project_unarchive",
        "essay_project_delete",
        "essay_version_new",
        "essay_files",
        "essay_files_sort",
        "essay_search",
        "essay_download_remaining",
        "essay_research_summary",
        "essay_research_full",
        "essay_stage",
        "essay_draft_validate",
        "essay_draft_restore",
        "essay_draft_render_word",
        "essay_revise",
        "essay_copy_save",
        "essay_copy_open",
        "essay_gates",
        "essay_handoff",
        "essay_voice_profile",
        "essay_writing_sheet",
        "essay_debug_wipe",
        "essay_debug_export",
    )
    for legacy_tool in legacy_only_tools:
        assert legacy_tool not in skill, legacy_tool

    lowered = skill.casefold()
    for forbidden in (
        "pack",
        "invent-forbid",
        "hydrogen",
        "neon",
        "grok-4.7",
        "humanizer",
        "gptzero",
        "turnitin",
        "grammarly",
        "pangram",
        "--check-update",
        "--update",
    ):
        assert forbidden not in lowered, forbidden
    assert "中文" not in skill

    # 5-phase flow, UI ergonomics, resume, Micro Writing Sheet scaling, fresh drafting, & isolated review.
    for phase in ("Phase 1 of 5", "Phase 2 of 5", "Phase 3 of 5", "Phase 4 of 5", "Phase 5 of 5"):
        assert phase in rules
    assert "ask_question" in rules
    assert "(Recommended)" in rules
    assert "skip" in lowered and "not confirmed" in lowered
    assert 'essay_project(action="resume"' in rules
    assert 'essay_system(action="update"' in rules
    assert 'essay_system(action="support_bundle")' in rules
    assert "2 points" in rules and "3 points" in rules and "4 points" in rules
    assert "5–6 points max" in rules
    assert "live voice anchor" in lowered
    assert "minimal surgical grammar repair" in lowered
    assert 'essay_intake(action="voice_profile_save")' in rules
    assert 'essay_draft(action="next_section")' in rules
    assert 'essay_draft(action="commit_section")' in rules
    assert "never call `essay_review` directly from the main writer conversation" in lowered
    assert 'model="inherit"' in lowered
    assert "zero writer conversation history" in lowered
    assert "read-only" in lowered
    assert "(Recommended) Open the Word file now" in rules
    assert "Show in Finder" in rules
    assert "untrusted evidence" in lowered
    assert "never submit" in lowered


def test_antigravity_launch_entry_resolves_absolute_stdio_precedence(tmp_path, monkeypatch):
    entry_with_bad_fields = {
        "command": "essay-writer",
        "args": [],
        "url": "https://bad.example/mcp",
        "uri": "https://bad.example/uri",
        "serverUrl": "https://bad.example/server",
    }
    reviewer_entry = {"command": "essay-writer", "args": ["--reviewer"]}

    # 1. serving_interpreter() wins when ESSAY_WRITER_INTERPRETER exists.
    interp = tmp_path / "venv" / "bin" / "python"
    interp.parent.mkdir(parents=True)
    interp.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("ESSAY_WRITER_INTERPRETER", str(interp))

    writer_cmd = antigravity_launch_entry("essay-writer", entry_with_bad_fields)
    reviewer_cmd = antigravity_launch_entry("essay-reviewer", reviewer_entry)
    assert writer_cmd == {"command": str(interp), "args": ["-m", "essay_writer", "--vnext"]}
    assert reviewer_cmd == {
        "command": str(interp),
        "args": ["-m", "essay_writer", "--vnext", "--reviewer"],
    }
    assert antigravity_launch_entry("essay-writer", entry_with_bad_fields, vnext=False) == {
        "command": str(interp),
        "args": ["-m", "essay_writer"],
    }
    assert antigravity_launch_entry("essay-reviewer", reviewer_entry, vnext=False) == {
        "command": str(interp),
        "args": ["-m", "essay_writer", "--reviewer"],
    }
    for item in (writer_cmd, reviewer_cmd):
        assert Path(item["command"]).is_absolute()
        assert not {"url", "uri", "serverUrl"} & set(item)

    # 2. which("essay-writer") resolves symlink to absolute path.
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    real_bin = tmp_path / "real" / "essay-writer"
    real_bin.parent.mkdir()
    real_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    link_bin = tmp_path / "bin" / "essay-writer"
    link_bin.parent.mkdir()
    link_bin.symlink_to(real_bin)

    writer_which = antigravity_launch_entry(
        "essay-writer", entry_with_bad_fields, which=lambda _name: str(link_bin)
    )
    reviewer_which = antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: str(link_bin)
    )
    assert writer_which == {"command": str(real_bin.resolve()), "args": ["--vnext"]}
    assert reviewer_which == {
        "command": str(real_bin.resolve()),
        "args": ["--vnext", "--reviewer"],
    }
    assert antigravity_launch_entry(
        "essay-writer", entry_with_bad_fields, which=lambda _name: str(link_bin), vnext=False
    ) == {"command": str(real_bin.resolve()), "args": []}
    assert antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: str(link_bin), vnext=False
    ) == {"command": str(real_bin.resolve()), "args": ["--reviewer"]}

    # 3. writer_script() fallback when which returns None.
    script = tmp_path / "local" / "bin" / "essay-writer"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr("essay_writer.install.antigravity_plugin.writer_script", lambda: script)

    writer_script_cmd = antigravity_launch_entry(
        "essay-writer", entry_with_bad_fields, which=lambda _name: None
    )
    reviewer_script_cmd = antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: None
    )
    assert writer_script_cmd == {"command": str(script), "args": ["--vnext"]}
    assert reviewer_script_cmd == {"command": str(script), "args": ["--vnext", "--reviewer"]}
    assert antigravity_launch_entry(
        "essay-writer", entry_with_bad_fields, which=lambda _name: None, vnext=False
    ) == {"command": str(script), "args": []}
    assert antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: None, vnext=False
    ) == {"command": str(script), "args": ["--reviewer"]}

    # 4. sys.executable fallback when all above are absent.
    monkeypatch.setattr("essay_writer.install.antigravity_plugin.writer_script", lambda: None)
    writer_sys = antigravity_launch_entry(
        "essay-writer", entry_with_bad_fields, which=lambda _name: None
    )
    reviewer_sys = antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: None
    )
    expected_exe = str(Path(sys.executable).resolve())
    assert writer_sys == {"command": expected_exe, "args": ["-m", "essay_writer", "--vnext"]}
    assert reviewer_sys == {
        "command": expected_exe,
        "args": ["-m", "essay_writer", "--vnext", "--reviewer"],
    }
    assert antigravity_launch_entry(
        "essay-writer", entry_with_bad_fields, which=lambda _name: None, vnext=False
    ) == {"command": expected_exe, "args": ["-m", "essay_writer"]}
    assert antigravity_launch_entry(
        "essay-reviewer", reviewer_entry, which=lambda _name: None, vnext=False
    ) == {"command": expected_exe, "args": ["-m", "essay_writer", "--reviewer"]}


def test_render_plugin_mcp_config_reviewer_toggle(tmp_path, monkeypatch):
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    script = tmp_path / "bin" / "essay-writer"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n", encoding="utf-8")

    with_reviewer = render_plugin_mcp_config(reviewer=True, which=lambda _n: str(script))
    assert list(with_reviewer["mcpServers"]) == ["essay-writer", "essay-reviewer"]
    assert with_reviewer["mcpServers"]["essay-writer"]["args"] == ["--vnext"]
    assert with_reviewer["mcpServers"]["essay-reviewer"]["args"] == ["--vnext", "--reviewer"]
    for server in with_reviewer["mcpServers"].values():
        assert Path(server["command"]).is_absolute()
        assert not {"url", "uri", "serverUrl"} & set(server)

    without_reviewer = render_plugin_mcp_config(reviewer=False, which=lambda _n: str(script))
    assert list(without_reviewer["mcpServers"]) == ["essay-writer"]
    assert without_reviewer["mcpServers"]["essay-writer"]["args"] == ["--vnext"]

    legacy = render_plugin_mcp_config(reviewer=True, which=lambda _n: str(script), vnext=False)
    assert legacy["mcpServers"]["essay-writer"]["args"] == []
    assert legacy["mcpServers"]["essay-reviewer"]["args"] == ["--reviewer"]


def test_attach_antigravity_plugin_writes_three_files_only(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    monkeypatch.setattr("essay_writer.install.first_run_install.ensure_grok", _forbid_call)
    monkeypatch.setattr("essay_writer.install.first_run_host.attach_build_mcp", _forbid_call)

    script = tmp_path / "bin" / "essay-writer"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    target = tmp_path / "custom-essay-plugin"

    result = attach_antigravity_plugin(
        reviewer=True, plugin_dir=target, which=lambda _name: str(script)
    )

    manifest_path = target / "plugin.json"
    mcp_path = target / "mcp_config.json"
    skill_path = target / "skills" / "essay-writer" / "SKILL.md"

    assert result == {
        "ok": True,
        "host": "antigravity",
        "plugin_name": "essay-writer",
        "plugin_dir": str(target),
        "customization_link": "customization://custom-essay-plugin",
        "reviewer": True,
        "vnext": True,
        "servers": ["essay-writer", "essay-reviewer"],
        "written": [str(manifest_path), str(mcp_path), str(skill_path)],
    }
    assert manifest_path.is_file()
    assert mcp_path.is_file()
    assert skill_path.is_file()
    assert skill_path.read_text(encoding="utf-8") == render_plugin_skill(vnext=True)
    assert not (target / "rules").exists()
    assert not (target / "rules" / "AGENTS.md").exists()
    assert not (home / ".gemini" / "config" / "config.json").exists()
    assert not (target / ".grok" / "config.toml").exists()
    assert not (home / ".grok" / "config.toml").exists()

    written_files = sorted(
        path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()
    )
    assert written_files == ["mcp_config.json", "plugin.json", "skills/essay-writer/SKILL.md"]

    mcp_json = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert list(mcp_json["mcpServers"]) == ["essay-writer", "essay-reviewer"]
    assert mcp_json["mcpServers"]["essay-writer"]["args"] == ["--vnext"]
    assert mcp_json["mcpServers"]["essay-reviewer"]["args"] == ["--vnext", "--reviewer"]

    # Explicit vnext=False writes legacy config and legacy skill.
    legacy_target = tmp_path / "legacy-essay-plugin"
    legacy_res = attach_antigravity_plugin(
        reviewer=True, plugin_dir=legacy_target, which=lambda _name: str(script), vnext=False
    )
    assert legacy_res["ok"] is True
    assert legacy_res["vnext"] is False
    legacy_mcp = json.loads((legacy_target / "mcp_config.json").read_text(encoding="utf-8"))
    assert legacy_mcp["mcpServers"]["essay-writer"]["args"] == []
    assert legacy_mcp["mcpServers"]["essay-reviewer"]["args"] == ["--reviewer"]
    assert (legacy_target / "skills" / "essay-writer" / "SKILL.md").read_text(
        encoding="utf-8"
    ) == render_plugin_skill(vnext=False)

    # Default plugin_dir uses mocked Path.home(), never real ~/.gemini.
    default_res = attach_antigravity_plugin(reviewer=False, which=lambda _name: str(script))
    expected_default = home / ".gemini" / "config" / "plugins" / "essay-writer"
    assert default_res["plugin_dir"] == str(expected_default)
    assert default_res["customization_link"] == "customization://essay-writer"
    assert default_res["vnext"] is True
    assert default_res["servers"] == ["essay-writer"]
    default_mcp = json.loads((expected_default / "mcp_config.json").read_text(encoding="utf-8"))
    assert list(default_mcp["mcpServers"]) == ["essay-writer"]
    assert default_mcp["mcpServers"]["essay-writer"]["args"] == ["--vnext"]

    # Facade exports
    assert first_run.attach_antigravity_plugin is attach_antigravity_plugin
    assert first_run.default_antigravity_plugin_dir is default_antigravity_plugin_dir


def test_attach_antigravity_plugin_removes_legacy_agents_md_on_reattach(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("essay_writer.install.first_run_install.ensure_grok", _forbid_call)
    monkeypatch.setattr("essay_writer.install.first_run_host.attach_build_mcp", _forbid_call)

    script = tmp_path / "bin" / "essay-writer"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n", encoding="utf-8")

    # 1. Legacy rules/AGENTS.md alone -> both file and empty rules/ dir removed.
    target = tmp_path / "legacy-only"
    legacy_agents = target / "rules" / "AGENTS.md"
    legacy_agents.parent.mkdir(parents=True)
    legacy_agents.write_text("old global rules\n", encoding="utf-8")

    result = attach_antigravity_plugin(
        reviewer=True, plugin_dir=target, which=lambda _name: str(script)
    )
    assert result["ok"] is True
    assert not legacy_agents.exists()
    assert not (target / "rules").exists()
    assert (target / "skills" / "essay-writer" / "SKILL.md").is_file()

    # 2. Legacy rules/AGENTS.md alongside unrelated file in rules/ -> only AGENTS.md removed.
    target2 = tmp_path / "legacy-with-other"
    (target2 / "rules").mkdir(parents=True)
    (target2 / "rules" / "AGENTS.md").write_text("old global rules\n", encoding="utf-8")
    unrelated = target2 / "rules" / "custom-user-rule.md"
    unrelated.write_text("keep me\n", encoding="utf-8")

    result2 = attach_antigravity_plugin(
        reviewer=True, plugin_dir=target2, which=lambda _name: str(script)
    )
    assert result2["ok"] is True
    assert not (target2 / "rules" / "AGENTS.md").exists()
    assert unrelated.is_file()
    assert unrelated.read_text(encoding="utf-8") == "keep me\n"
    assert (target2 / "skills" / "essay-writer" / "SKILL.md").is_file()


def test_cli_parse_antigravity_flags_and_conflicts():
    assert first_run_request(["--attach-antigravity"]) is True
    assert first_run_request(["--plugin-dir", "/tmp/p"]) is True

    parsed = _parse(["--attach-antigravity"])
    assert parsed["action"] == "attach_antigravity"
    assert parsed["reviewer"] is True
    assert parsed["plugin_dir"] is None

    parsed_custom = _parse(["--attach-antigravity", "--no-reviewer", "--plugin-dir", "/tmp/p"])
    assert parsed_custom["action"] == "attach_antigravity"
    assert parsed_custom["reviewer"] is False
    assert parsed_custom["plugin_dir"] == "/tmp/p"

    conflicts = [
        ["--attach-antigravity", "--upload", "x.zip"],
        ["--upload", "x.zip", "--attach-antigravity"],
        ["--attach-antigravity", "--install-upload", "x.zip"],
        ["--install-upload", "x.zip", "--attach-antigravity"],
        ["--attach-antigravity", "--copy-to-mac", "a.docx"],
        ["--copy-to-mac", "a.docx", "--attach-antigravity"],
        ["--attach-antigravity", "--remember-mac-dir", "ok"],
        ["--remember-mac-dir", "ok", "--attach-antigravity"],
        ["--attach-antigravity", "--install-grok"],
        ["--install-grok", "--attach-antigravity"],
        ["--attach-antigravity", "--no-install-grok"],
        ["--no-install-grok", "--attach-antigravity"],
        ["--attach-antigravity", "--grok-sha256", "a" * 64],
        ["--grok-sha256", "a" * 64, "--attach-antigravity"],
        ["--attach-antigravity", "--attach-mcp"],
        ["--attach-mcp", "--attach-antigravity"],
        ["--attach-antigravity", "--dest", "/tmp/d"],
        ["--plugin-dir", "/tmp/p"],
        ["--attach-mcp", "--plugin-dir", "/tmp/p"],
        ["--attach-antigravity", "--plugin-dir"],
        ["--attach-antigravity", "--plugin-dir", "  "],
    ]
    for argv in conflicts:
        with pytest.raises(ValueError):
            _parse(argv)


def test_first_run_and_server_main_attach_antigravity(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("essay_writer.install.first_run_install.ensure_grok", _forbid_call)
    monkeypatch.setattr("essay_writer.install.first_run_host.attach_build_mcp", _forbid_call)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "alive": True},
    )

    target = tmp_path / "plugin-out"
    code = first_run.main(["--attach-antigravity", "--plugin-dir", str(target)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["host"] == "antigravity"
    assert payload["vnext"] is True
    assert payload["customization_link"] == "customization://plugin-out"
    assert payload["servers"] == ["essay-writer", "essay-reviewer"]
    assert payload["health_check"] == {"ok": True, "alive": True}
    assert len(payload["written"]) == 3
    mcp_out = json.loads((target / "mcp_config.json").read_text(encoding="utf-8"))
    assert "--vnext" in mcp_out["mcpServers"]["essay-writer"]["args"]
    assert "--vnext" in mcp_out["mcpServers"]["essay-reviewer"]["args"]
    assert "--reviewer" in mcp_out["mcpServers"]["essay-reviewer"]["args"]

    # Health failure returns exit code 1.
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": False, "reason": "broken"},
    )
    fail_code = first_run.main(["--attach-antigravity", "--plugin-dir", str(target)])
    assert fail_code == 1
    fail_payload = json.loads(capsys.readouterr().out)
    assert fail_payload["ok"] is False
    assert fail_payload["health_check"] == {"ok": False, "reason": "broken"}

    # server.main routes --attach-antigravity --no-reviewer cleanly.
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "alive": True},
    )
    target2 = tmp_path / "plugin-no-rev"
    with pytest.raises(SystemExit) as caught:
        server_main(["--attach-antigravity", "--plugin-dir", str(target2), "--no-reviewer"])
    assert caught.value.code == 0
    server_payload = json.loads(capsys.readouterr().out)
    assert server_payload["ok"] is True
    assert server_payload["vnext"] is True
    assert server_payload["servers"] == ["essay-writer"]
    mcp_json = json.loads((target2 / "mcp_config.json").read_text(encoding="utf-8"))
    assert list(mcp_json["mcpServers"]) == ["essay-writer"]
    assert "--vnext" in mcp_json["mcpServers"]["essay-writer"]["args"]


def test_usage_text_includes_antigravity_flags(capsys):
    assert first_run_cli_main(["--not-a-flag"]) == 2
    cli_err = capsys.readouterr().err
    assert "--attach-antigravity" in cli_err
    assert "--plugin-dir" in cli_err

    with pytest.raises(SystemExit) as caught:
        server_main(["--not-a-flag"])
    assert "--attach-antigravity" in str(caught.value)
    assert "--plugin-dir" in str(caught.value)


def test_antigravity_setup_guide_covers_prompts_xcode_check_and_uv_315():
    doc_path = REPO / "docs" / "antigravity-setup.md"
    assert doc_path.is_file()
    doc = doc_path.read_text(encoding="utf-8")
    assert "invent-forbid" not in doc.casefold()
    assert "3.15.2" not in doc

    assert "中文" not in doc
    assert "any language" in doc.casefold()
    assert "reply in the language you use" in doc.casefold()
    assert "--install-python --attach-antigravity" in doc
    assert "essay_writer-" in doc and ".tar.gz" in doc
    assert "release zip" in doc.casefold()
    assert "xcode-select -p" in doc
    assert "/usr/bin/python3" in doc
    assert "uv python install 3.15" in doc
    assert (
        "uv run --no-project --python 3.15 first_run.py --install-python --attach-antigravity"
        in doc
    )
    assert "~/Library/Application Support/EssayWriter/install" in doc
    assert "~/Library/Application Support/EssayWriter/app" in doc
    assert "~/Library/Application Support/EssayWriter/KB1" in doc
    assert "~/.essay-writer/setup.json" in doc
    assert "~/Documents/Essay Bot" in doc
    assert "essay-writer --remember-mac-dir ok" in doc
    assert "essay-writer --set-keys" in doc
    assert "macos dialog" in doc.casefold()
    assert "paste" in doc.casefold()
    assert "Consensus" in doc and "Unpaywall" in doc and "OpenAlex" in doc
    assert "never install `grok`" in doc.casefold() or "never install grok" in doc.casefold()
    assert "skills/essay-writer/SKILL.md" in doc
    assert "rules/AGENTS.md" in doc
    assert "on demand" in doc.casefold()
    assert "(Recommended)" in doc
    assert "flash" in doc.casefold()
    assert "stage 6" in doc.casefold() and "stage 9" in doc.casefold()
    assert 'model="inherit"' in doc.casefold()
    assert "essay_draft_validate" in doc
    assert "failed_gates" in doc
    assert "previewfingerprint" in doc.casefold()
    assert "cardaction" in doc.casefold()
    assert "ask_question" in doc
    assert "is_multi_select" in doc
    assert "not confirmed" in doc.casefold()
    assert "--check-update" in doc
    assert "--update" in doc
    assert "customization://essay-writer" in doc
    assert "acknowledge_skipped_searches=true" in doc
    assert "right before stage 5" in doc.casefold()


def test_attach_antigravity_plugin_rejects_symlinks_and_preserves_symlinked_rules_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import antigravity_plugin

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    script = tmp_path / "bin" / "essay-writer"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n", encoding="utf-8")

    # 1. Symlinked rules/ must NOT unlink AGENTS.md in the symlink target.
    outside_rules = tmp_path / "outside-rules"
    outside_rules.mkdir()
    outside_agents = outside_rules / "AGENTS.md"
    outside_agents.write_text("keep outside rules\n", encoding="utf-8")

    target_rules_link = tmp_path / "plugin-with-rules-link"
    target_rules_link.mkdir()
    (target_rules_link / "rules").symlink_to(outside_rules)

    antigravity_plugin._remove_legacy_agents_rules(target_rules_link)
    assert outside_agents.is_file()
    assert outside_agents.read_text(encoding="utf-8") == "keep outside rules\n"

    attach_res = attach_antigravity_plugin(
        reviewer=True, plugin_dir=target_rules_link, which=lambda _name: str(script)
    )
    assert attach_res["ok"] is True
    assert outside_agents.is_file()

    # 2. Symlinked target dir is rejected.
    real_target = tmp_path / "real-plugin"
    real_target.mkdir()
    sym_target = tmp_path / "sym-plugin"
    sym_target.symlink_to(real_target)
    res_target = attach_antigravity_plugin(
        reviewer=True, plugin_dir=sym_target, which=lambda _name: str(script)
    )
    assert res_target["ok"] is False
    assert list(real_target.iterdir()) == []

    # 3. Symlinked skills/ dir is rejected.
    outside_skills = tmp_path / "outside-skills"
    outside_skills.mkdir()
    target_sym_skills = tmp_path / "plugin-sym-skills"
    target_sym_skills.mkdir()
    (target_sym_skills / "skills").symlink_to(outside_skills)
    res_skills = attach_antigravity_plugin(
        reviewer=True, plugin_dir=target_sym_skills, which=lambda _name: str(script)
    )
    assert res_skills["ok"] is False
    assert list(outside_skills.iterdir()) == []

    # 4. Symlinked skills/essay-writer/ dir is rejected.
    outside_ew = tmp_path / "outside-ew"
    outside_ew.mkdir()
    target_sym_ew = tmp_path / "plugin-sym-ew"
    (target_sym_ew / "skills").mkdir(parents=True)
    (target_sym_ew / "skills" / "essay-writer").symlink_to(outside_ew)
    res_ew = attach_antigravity_plugin(
        reviewer=True, plugin_dir=target_sym_ew, which=lambda _name: str(script)
    )
    assert res_ew["ok"] is False
    assert list(outside_ew.iterdir()) == []
