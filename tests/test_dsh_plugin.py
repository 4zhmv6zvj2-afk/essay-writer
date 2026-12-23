"""Tests for DeepSeek Harness (dsh) host adapter, CLI wiring, docs, and security guards."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from essay_writer import __version__
from essay_writer.decisions import adapter as decisions_adapter
from essay_writer.install import first_run
from essay_writer.install.first_run import _parse
from essay_writer.install.first_run import main as first_run_cli_main
from essay_writer.research import resolvers
from essay_writer.server import first_run_request
from essay_writer.server import main as server_main
from essay_writer.workspace import setup_store

REPO = Path(__file__).resolve().parents[1]


def _forbid_call(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("this helper must not be called for DeepSeek Harness attach")


def _make_fake_cli(path: Path) -> Path:
    if sys.platform == "win32" and not path.suffix:
        path = path.with_suffix(".exe")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _write_registered_profile(
    dsh_home_dir: Path,
    profile: str,
    *,
    package_name: str = "@local/essay-writer-mcp",
    target: Path | None = None,
    include_dependency: bool = True,
    include_bundle: bool = True,
) -> Path:
    profile_dir = dsh_home_dir / "profiles" / profile
    profile_dir.mkdir(parents=True, exist_ok=True)
    pkg: dict[str, Any] = {"name": f"dsh-profile-{profile}", "private": True}
    if include_dependency:
        pkg["dependencies"] = {package_name: f"file:{target}" if target else "file:../plugin"}
    if include_bundle:
        pkg["dsh"] = {"profile": {"bundles": [package_name]}}
    pkg_path = profile_dir / "package.json"
    pkg_path.write_text(json.dumps(pkg, indent=2) + "\n", encoding="utf-8")
    return pkg_path


def test_dsh_constants_and_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from essay_writer.install import dsh_plugin

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("DSH_HOME", raising=False)

    assert dsh_plugin.DSH_PACKAGE_NAME == "@local/essay-writer-mcp"
    assert dsh_plugin.DSH_WRITER_SERVER_NAME == "essay_writer"
    assert dsh_plugin.DSH_REVIEWER_SERVER_NAME == "essay_reviewer"
    assert dsh_plugin.DSH_WRITER_TIMEOUT_MS == 300_000
    assert dsh_plugin.DSH_REVIEWER_TIMEOUT_MS == 120_000
    assert dsh_plugin.DSH_FORWARDED_ENV_VARS == (
        "OPENALEX_API_KEY",
        "CONSENSUS_API_KEY",
        "GEMINI_API_KEY",
        "TYPESAFE_API_KEY",
        "OPENROUTER_API_KEY",
    )
    assert dsh_plugin.DSH_DEFAULT_APP_CLI == Path(
        "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
    )
    assert dsh_plugin.default_dsh_plugin_dir() == home / ".essay-writer" / "dsh-plugin"
    assert dsh_plugin.dsh_home() == home / ".dsh"

    custom_home = tmp_path / "custom-dsh"
    monkeypatch.setenv("DSH_HOME", f"  {custom_home}  ")
    assert dsh_plugin.dsh_home() == custom_home


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "   ",
        "../escape",
        "a/b",
        "a\\b",
        "desk top",
        "desk\ntop",
        "desk\rtop",
        "desk\x00top",
        ".hidden",
        "-leading-dash",
        "foo..bar",
        "a" * 65,
    ],
)
def test_validate_dsh_profile_name_rejects_invalid_values(bad_name: str) -> None:
    from essay_writer.install.dsh_plugin import validate_dsh_profile_name

    with pytest.raises(ValueError):
        validate_dsh_profile_name(bad_name)


@pytest.mark.parametrize("good_name", ["desktop", "web", "a", "my_profile-1.0", "A" * 64])
def test_validate_dsh_profile_name_accepts_valid_values(good_name: str) -> None:
    from essay_writer.install.dsh_plugin import validate_dsh_profile_name

    assert validate_dsh_profile_name(good_name) == good_name


def test_resolve_dsh_profile_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from essay_writer.install.dsh_plugin import resolve_dsh_profile

    home = tmp_path / "dsh-home"
    profiles = home / "profiles"
    profiles.mkdir(parents=True)
    monkeypatch.delenv("DSH_PROFILE", raising=False)

    # Fallback when neither desktop nor web exists.
    assert resolve_dsh_profile(home=home) == "desktop"

    # Existing web wins when desktop is absent.
    (profiles / "web").mkdir()
    assert resolve_dsh_profile(home=home) == "web"

    # Existing non-symlink desktop wins over web.
    (profiles / "desktop").mkdir()
    assert resolve_dsh_profile(home=home) == "desktop"

    # Symlinked desktop is ignored in favor of non-symlink web.
    (profiles / "desktop").rmdir()
    outside = tmp_path / "outside-desktop"
    outside.mkdir()
    (profiles / "desktop").symlink_to(outside)
    assert resolve_dsh_profile(home=home) == "web"

    # DSH_PROFILE env overrides auto-detection.
    monkeypatch.setenv("DSH_PROFILE", "custom-env")
    assert resolve_dsh_profile(home=home) == "custom-env"

    # Invalid DSH_PROFILE raises.
    monkeypatch.setenv("DSH_PROFILE", "../bad")
    with pytest.raises(ValueError):
        resolve_dsh_profile(home=home)

    # Explicit profile overrides DSH_PROFILE.
    assert resolve_dsh_profile("explicit-1", home=home) == "explicit-1"

    # Explicit empty profile raises.
    with pytest.raises(ValueError):
        resolve_dsh_profile("", home=home)


def test_find_dsh_cli_checks_which_default_and_node_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import dsh_plugin
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
    missing_default = tmp_path / "missing-app" / "dsh"
    monkeypatch.setattr(dsh_plugin_cli, "DSH_DEFAULT_APP_CLI", missing_default)

    # 1. which("dsh") wins when executable.
    cli_which = _make_fake_cli(tmp_path / "bin" / "dsh")
    assert dsh_plugin.find_dsh_cli(which=lambda _n: str(cli_which)) == cli_which

    # Non-executable which result is ignored (POSIX execute bit).
    if sys.platform != "win32":
        non_exec = tmp_path / "bin" / "dsh-noexec"
        non_exec.write_text("#!/bin/sh\n", encoding="utf-8")
        non_exec.chmod(0o644)
        assert dsh_plugin.find_dsh_cli(which=lambda _n: str(non_exec)) is None

    # Unsafe control char in which result is ignored.
    assert dsh_plugin.find_dsh_cli(which=lambda _n: f"{cli_which}\n--bad") is None

    # 2. DSH_DEFAULT_APP_CLI fallback.
    app_cli = _make_fake_cli(
        tmp_path / "app" / "Contents" / "Resources" / "runtime" / "cli" / "bin" / "dsh"
    )
    monkeypatch.setattr(dsh_plugin_cli, "DSH_DEFAULT_APP_CLI", app_cli)
    assert dsh_plugin.find_dsh_cli(which=lambda _n: None) == app_cli

    # 3. DSH_NODE_EXECUTABLE derived sibling cli/bin/dsh.
    monkeypatch.setattr(dsh_plugin_cli, "DSH_DEFAULT_APP_CLI", missing_default)
    runtime = tmp_path / "bundle" / "Contents" / "Resources" / "runtime"
    node_exe = _make_fake_cli(runtime / "node" / "bin" / "node")
    derived_cli = _make_fake_cli(runtime / "cli" / "bin" / "dsh")
    monkeypatch.setenv("DSH_NODE_EXECUTABLE", str(node_exe))
    assert dsh_plugin.find_dsh_cli(which=lambda _n: None) == derived_cli

    # Upward walk stops before world-writable / temp / PUBLIC roots.
    ww_root = tmp_path / "world-writable"
    ww_root.mkdir()
    ww_root.chmod(0o777)
    if sys.platform == "win32":
        monkeypatch.setenv("PUBLIC", str(ww_root))
    try:
        decoy_cli = _make_fake_cli(ww_root / "cli" / "bin" / "dsh")
        ww_node = _make_fake_cli(ww_root / "runtime" / "node" / "bin" / "node")
        candidates = dsh_plugin_cli.node_executable_cli_candidates(str(ww_node))
        assert decoy_cli not in candidates
        monkeypatch.setenv("DSH_NODE_EXECUTABLE", str(ww_node))
        assert dsh_plugin.find_dsh_cli(which=lambda _n: None) is None
    finally:
        ww_root.chmod(0o700)


def test_dsh_launch_entry_and_single_quote_yaml_escaping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import bundle as dsh_plugin_bundle
    from essay_writer.install.dsh_plugin import (
        dsh_launch_entry,
        render_dsh_cordis_patch,
    )

    quoted_dir = tmp_path / "student's venv" / "bin"
    quoted_dir.mkdir(parents=True)
    interp = quoted_dir / "python"
    interp.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("ESSAY_WRITER_INTERPRETER", str(interp))

    writer = dsh_launch_entry("essay_writer")
    reviewer = dsh_launch_entry("essay_reviewer")
    assert writer == {"command": str(interp), "args": ["-m", "essay_writer"]}
    assert reviewer == {"command": str(interp), "args": ["-m", "essay_writer", "--reviewer"]}
    assert dsh_launch_entry("essay-reviewer") == reviewer

    patch = render_dsh_cordis_patch(reviewer=True)
    expected_escaped = "'" + str(interp).replace("'", "''") + "'"
    assert f"command: {expected_escaped}" in patch
    assert "id: essay-writer-mcp" in patch
    assert "id: essay-writer-reviewer-mcp" in patch
    assert "name: '@deepseek-ai/dsh-mcp-client'" in patch
    # mcp-client plugin rows read their options from ``config``; flat row
    # fields leave ``config`` undefined and fail activation on DSH 0.3.0-rc.4.
    assert "      config:\n        serverName: essay_writer" in patch
    assert "      config:\n        serverName: essay_reviewer" in patch
    env_js = dsh_plugin_bundle.render_dsh_env_js()
    for server_name, args_list, timeout_ms in (
        ("essay_writer", "['-m', 'essay_writer']", 300000),
        ("essay_reviewer", "['-m', 'essay_writer', '--reviewer']", 120000),
    ):
        assert (
            "      config:\n"
            f"        serverName: {server_name}\n"
            "        transport: stdio\n"
            f"        command: {expected_escaped}\n"
            f"        args: {args_list}\n"
            "        env: !!js >-\n"
            f"          {env_js}\n"
            "        failOnStartupError: true\n"
            f"        toolCallTimeoutMs: {timeout_ms}\n"
        ) in patch
    for flat_field in (
        "serverName",
        "transport",
        "command",
        "args",
        "env",
        "failOnStartupError",
        "toolCallTimeoutMs",
    ):
        assert f"\n      {flat_field}:" not in patch
    assert "serverName: essay_writer" in patch
    assert "serverName: essay_reviewer" in patch
    assert "transport: stdio" in patch
    assert "args: ['-m', 'essay_writer']" in patch
    assert "args: ['-m', 'essay_writer', '--reviewer']" in patch
    assert "failOnStartupError: true" in patch
    assert "toolCallTimeoutMs: 300000" in patch
    assert "toolCallTimeoutMs: 120000" in patch

    # Reviewer off omits reviewer row.
    patch_no_rev = render_dsh_cordis_patch(reviewer=False)
    assert "essay-writer-mcp" in patch_no_rev
    assert "essay-writer-reviewer-mcp" not in patch_no_rev
    assert "serverName: essay_reviewer" not in patch_no_rev

    # Control chars rejected.
    monkeypatch.setattr(
        dsh_plugin_bundle,
        "serving_interpreter",
        lambda: Path("/tmp/bad\npython"),
    )
    with pytest.raises(ValueError):
        dsh_launch_entry("essay_writer")

    # Symlinked venv interpreter is preserved when ESSAY_WRITER_INTERPRETER is unset.
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    monkeypatch.setattr(dsh_plugin_bundle, "serving_interpreter", lambda: None)
    base_python = tmp_path / "base" / "bin" / "python3.15"
    base_python.parent.mkdir(parents=True)
    base_python.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_python = tmp_path / "venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.symlink_to(base_python)
    monkeypatch.setattr(dsh_plugin_bundle.sys, "executable", str(venv_python))

    venv_writer = dsh_launch_entry("essay_writer")
    venv_reviewer = dsh_launch_entry("essay_reviewer")
    assert venv_writer["command"] == str(venv_python)
    assert venv_reviewer["command"] == str(venv_python)
    assert str(base_python) not in venv_writer["command"]

    venv_patch = render_dsh_cordis_patch(reviewer=True)
    assert f"command: '{venv_python}'" in venv_patch
    assert str(base_python) not in venv_patch


@pytest.mark.parametrize(
    "bad_value",
    [
        "bad\x07bell",
        "bad\x1besc",
        "bad\x7fdel",
        "bad\x85nel",
        "bad\x9bcsi",
        "bad\u2028ls",
        "bad\u2029ps",
    ],
)
def test_yaml_single_quote_rejects_control_and_line_separator_chars(bad_value: str) -> None:
    from essay_writer.install.dsh_plugin import validation as dsh_plugin_validation

    with pytest.raises(ValueError):
        dsh_plugin_validation.yaml_single_quote(bad_value)


def test_render_dsh_env_passthrough_never_emits_secrets_or_undefined(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.install.dsh_plugin import DSH_FORWARDED_ENV_VARS, render_dsh_cordis_patch

    secret_values = {
        "OPENALEX_API_KEY": "oa-secret-test-value-12345",
        "CONSENSUS_API_KEY": "cs-secret-test-value-67890",
        "GEMINI_API_KEY": "gm-secret-test-value-abcde",
        "TYPESAFE_API_KEY": "ts-secret-test-value-fghij",
        "OPENROUTER_API_KEY": "or-secret-test-value-klmno",
    }
    for key, val in secret_values.items():
        monkeypatch.setenv(key, val)

    patch = render_dsh_cordis_patch(reviewer=True)
    for val in secret_values.values():
        assert val not in patch
    assert "|| undefined" not in patch
    assert "undefined" not in patch
    assert "env: !!js >-" in patch
    assert "Object.fromEntries(" in patch
    assert ".flatMap(" in patch
    assert "process.env[k].trim()" in patch
    for key in DSH_FORWARDED_ENV_VARS:
        assert f"'{key}'" in patch


@pytest.mark.parametrize(
    ("env_name", "loader_kind"),
    [
        ("OPENALEX_API_KEY", "openalex"),
        ("CONSENSUS_API_KEY", "consensus"),
        ("GEMINI_API_KEY", "decision"),
        ("TYPESAFE_API_KEY", "decision"),
        ("OPENROUTER_API_KEY", "decision"),
    ],
)
@pytest.mark.parametrize("empty_value", ["", "   "])
def test_essay_writer_secret_loaders_ignore_empty_env_and_use_setup_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    loader_kind: str,
    empty_value: str,
) -> None:
    stored_secret = f"stored-secret-for-{env_name}"
    monkeypatch.setenv(env_name, empty_value)
    monkeypatch.setattr(
        setup_store,
        "read_setup_secret",
        lambda key: stored_secret if key == env_name else None,
    )
    if loader_kind == "openalex":
        assert resolvers.openalex_api_key() == stored_secret
    elif loader_kind == "consensus":
        assert setup_store.consensus_api_key() == stored_secret
    else:
        assert decisions_adapter._env_or_secret(env_name) == stored_secret


def test_render_dsh_bundle_files_and_dsh_native_wording() -> None:
    from essay_writer.install.dsh_plugin import (
        DSH_PLUGIN_DESCRIPTION,
        render_dsh_icon_svg,
        render_dsh_locale_en,
        render_dsh_package_json,
        render_dsh_readme,
    )

    pkg = render_dsh_package_json()
    assert pkg["name"] == "@local/essay-writer-mcp"
    assert pkg["version"] == __version__
    assert pkg["private"] is True
    assert pkg["type"] == "module"
    assert pkg["main"] == "lib/index.js"
    assert pkg["icon"] == "icon.svg"
    assert pkg["exports"] == {
        ".": "./lib/index.js",
        "./client": "./lib/client.js",
        "./locale/*.json": "./locale/*.json",
        "./icon": "./icon.svg",
        "./package.json": "./package.json",
    }
    assert pkg["files"] == [
        "cordis.patch.yml",
        "lib/**",
        "assets/sources.html",
        "locale/*.json",
        "icon.svg",
        "README.md",
    ]
    assert pkg["dsh"] == {
        "bundle": {"patch": "./cordis.patch.yml"},
        "client": {
            "platform": "web",
            "inject": [
                "@deepseek-ai/dsh-api-remotes",
                "@deepseek-ai/dsh-client-connection",
                "@deepseek-ai/dsh-client-locale",
                "@deepseek-ai/dsh-client-ui-conversation",
                "@deepseek-ai/dsh-client-ui-sidebar-right",
                "@deepseek-ai/dsh-client-ui-slots",
            ],
        },
    }

    locale = render_dsh_locale_en()
    assert locale["meta"]["title"] == "Essay Writer"
    desc = locale["meta"]["description"]
    assert desc == DSH_PLUGIN_DESCRIPTION
    for jargon in ("mcp__essay_writer__*", "mcp__essay_reviewer__essay_review", "~/.essay-writer"):
        assert jargon not in desc

    svg = render_dsh_icon_svg()
    assert svg.lstrip().startswith("<svg")
    assert "</svg>" in svg
    assert "<script" not in svg.casefold()
    assert 'href="http' not in svg.casefold()

    forbidden_readme_jargon = (
        "ask_user_question",
        "mcp_form_elicitation",
        "confirm_action",
        "discard_action",
        "invoke_subagent",
        "ask_question",
        "lib/launcher.mjs",
        "--only-binary=:all:",
        "runtime-manifest.json",
        "mcp__essay_writer__*",
        "mcp__essay_reviewer__essay_review",
    )
    for mode in ("npm", "local"):
        for reviewer in (True, False):
            readme = render_dsh_readme(
                package_name="dsh-essay-writer" if mode == "npm" else None,
                reviewer=reviewer,
                profile="desktop",
                mode=mode,
            )
            assert "## Getting started" in readme
            for tab in (
                "Progress & Review",
                "Citations & Sources",
                "Writing Sheet",
                "Draft",
            ):
                assert tab in readme, (mode, reviewer, tab)
            assert "essay-writer-mcp" in readme
            assert "essay-writer-ui" in readme
            if reviewer:
                assert "essay-writer-reviewer-mcp" in readme
                assert "read-only" in readme.casefold()
            else:
                assert "disabled" in readme.casefold()
            assert "Harvard" in readme
            assert "APA" in readme
            assert "~/.essay-writer" in readme
            if mode == "npm":
                assert "Plugins → Installed → Essay Writer" in readme
            else:
                assert "essay-writer --update" in readme
                assert "essay-writer --attach-dsh" in readme
            for jargon in forbidden_readme_jargon:
                assert jargon not in readme, (mode, reviewer, jargon)


def test_attach_dsh_plugin_writes_registers_verifies_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import (
        attach_dsh_plugin,
        default_dsh_plugin_dir,
        dsh_reviewer_enabled,
    )

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("essay_writer.install.first_run_install.ensure_grok", _forbid_call)
    monkeypatch.setattr("essay_writer.install.first_run_host.attach_build_mcp", _forbid_call)
    monkeypatch.setenv("DSH_NODE_EXECUTABLE", "/opt/fake/node")

    cli = _make_fake_cli(tmp_path / "bin" / "dsh")
    target = tmp_path / "dsh-plugin"
    dsh_home_dir = tmp_path / "dsh-home"
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((list(argv), dict(kwargs.get("env") or {})))
        _write_registered_profile(dsh_home_dir, "desktop", target=target)
        return subprocess.CompletedProcess(argv, 0, stdout="added\n", stderr="")

    res = attach_dsh_plugin(
        reviewer=True,
        profile="desktop",
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=fake_runner,
    )
    assert res["ok"] is True
    assert res["host"] == "dsh"
    assert res["registered"] is True
    assert res["registration_status"] == "registered"
    assert res["profile"] == "desktop"
    assert res["servers"] == ["essay_writer", "essay_reviewer"]
    assert len(res["written"]) == 8
    assert res["next_step"] == (
        "If DeepSeek Harness Desktop was already running, reload the Essay Writer "
        "plugin or restart DeepSeek Harness Desktop so the updated tools load."
    )

    written_files = sorted(
        p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
    )
    assert written_files == [
        "README.md",
        "assets/sources.html",
        "cordis.patch.yml",
        "icon.svg",
        "lib/client.js",
        "lib/index.js",
        "locale/en.json",
        "package.json",
    ]
    # Leaf-first write order: manifests last so partial writes never dangle.
    written_rel_order = [Path(p).relative_to(target).as_posix() for p in res["written"]]
    assert written_rel_order == [
        "lib/index.js",
        "lib/client.js",
        "assets/sources.html",
        "locale/en.json",
        "icon.svg",
        "README.md",
        "cordis.patch.yml",
        "package.json",
    ]
    assert calls[0][0] == [str(cli), "plugin", "--profile", "desktop", "add", str(target.resolve())]
    assert calls[0][1]["DSH_HOME"] == str(dsh_home_dir)
    assert calls[0][1]["DSH_NODE_EXECUTABLE"] == "/opt/fake/node"
    assert dsh_reviewer_enabled(target) is True

    # Idempotent re-attach with reviewer=False updates bundle and preserves registration.
    res2 = attach_dsh_plugin(
        reviewer=False,
        profile="desktop",
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=fake_runner,
    )
    assert res2["ok"] is True
    assert res2["registered"] is True
    assert res2["servers"] == ["essay_writer"]
    assert dsh_reviewer_enabled(target) is False

    # Non-desktop profiles omit the desktop reload/restart reminder.
    def fake_web_runner(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        _write_registered_profile(dsh_home_dir, "web", target=target)
        return subprocess.CompletedProcess(argv, 0, stdout="added\n", stderr="")

    res_web = attach_dsh_plugin(
        reviewer=True,
        profile="web",
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=fake_web_runner,
    )
    assert res_web["ok"] is True
    assert res_web["registered"] is True
    assert res_web["profile"] == "web"
    assert res_web["next_step"] == ""

    # Facade exports.
    assert first_run.attach_dsh_plugin is attach_dsh_plugin
    assert first_run.default_dsh_plugin_dir is default_dsh_plugin_dir


def test_attach_dsh_plugin_graceful_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import dsh_plugin
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli, "DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh")
    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    dsh_home_dir = tmp_path / "dsh-home"
    target = tmp_path / "bundle"

    # 1. CLI missing keeps bundle intact.
    res_missing = dsh_plugin.attach_dsh_plugin(
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: None,
    )
    assert res_missing["ok"] is True
    assert res_missing["registered"] is False
    assert res_missing["registration_status"] == "cli_missing"
    assert "Plugins" in res_missing["next_step"]
    assert "Add plugin" in res_missing["next_step"]
    assert (target / "package.json").is_file()
    assert (target / "cordis.patch.yml").is_file()

    cli = _make_fake_cli(tmp_path / "bin" / "dsh")

    # 2. Profile locked by Electron desktop app.
    def locked_runner(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            argv,
            1,
            stdout="",
            stderr="EBUSY: profile lock held by DeepSeek Harness Desktop",
        )

    res_locked = dsh_plugin.attach_dsh_plugin(
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=locked_runner,
    )
    assert res_locked["ok"] is True
    assert res_locked["registered"] is False
    assert res_locked["registration_status"] == "profile_locked"
    assert "--attach-dsh" in res_locked["next_step"]

    # 3. Generic CLI failure scrubs secrets.
    def fail_runner(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            argv,
            1,
            stdout="",
            stderr="boom OPENALEX_API_KEY=sk-secret-must-redact",
        )

    res_fail = dsh_plugin.attach_dsh_plugin(
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=fail_runner,
    )
    assert res_fail["ok"] is True
    assert res_fail["registered"] is False
    assert res_fail["registration_status"] == "cli_failed"
    assert "sk-secret-must-redact" not in json.dumps(res_fail)

    # 4. Unverified profile package.json (missing bundle entry).
    def unverified_runner(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        _write_registered_profile(
            dsh_home_dir, "desktop", target=target, include_dependency=True, include_bundle=False
        )
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    res_unverified = dsh_plugin.attach_dsh_plugin(
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=unverified_runner,
    )
    assert res_unverified["ok"] is True
    assert res_unverified["registered"] is False
    assert res_unverified["registration_status"] == "unverified"

    # 5. Timeout handled cleanly.
    def timeout_runner(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(argv, 120)

    res_timeout = dsh_plugin.attach_dsh_plugin(
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda _n: str(cli),
        runner=timeout_runner,
    )
    assert res_timeout["ok"] is True
    assert res_timeout["registered"] is False
    assert res_timeout["registration_status"] == "cli_failed"


def test_attach_dsh_plugin_rejects_symlinks_and_invalid_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import dsh_plugin
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli, "DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh")
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    outside = tmp_path / "outside"
    outside.mkdir()

    # Invalid profile refused before writing.
    clean_target = tmp_path / "clean"
    bad_prof = dsh_plugin.attach_dsh_plugin(profile="../evil", plugin_dir=clean_target)
    assert bad_prof["ok"] is False
    assert not clean_target.exists()

    # Symlinked bundle dir.
    sym_target = tmp_path / "sym-bundle"
    sym_target.symlink_to(outside)
    res = dsh_plugin.attach_dsh_plugin(plugin_dir=sym_target, which=lambda _n: None)
    assert res["ok"] is False
    assert list(outside.iterdir()) == []

    # Symlinked ancestor dir.
    sym_parent = tmp_path / "sym-parent"
    sym_parent.symlink_to(outside)
    res_anc = dsh_plugin.attach_dsh_plugin(plugin_dir=sym_parent / "child", which=lambda _n: None)
    assert res_anc["ok"] is False
    assert list(outside.iterdir()) == []

    # Relative plugin_dir traversing a symlink, and relative plugin_dir under a symlinked cwd.
    with monkeypatch.context() as scoped:
        scoped.chdir(tmp_path)
        res_rel_sym = dsh_plugin.attach_dsh_plugin(
            plugin_dir=Path("sym-parent/child"), which=lambda _n: None
        )
        assert res_rel_sym["ok"] is False
        assert list(outside.iterdir()) == []

        scoped.setattr(Path, "cwd", classmethod(lambda _cls: sym_parent))
        res_rel_anc = dsh_plugin.attach_dsh_plugin(
            plugin_dir=Path("rel-child"), which=lambda _n: None
        )
        assert res_rel_anc["ok"] is False
        assert list(outside.iterdir()) == []

    # Symlinked bundle subdirectories (locale/, lib/, assets/).
    for subdir_name in ("locale", "lib", "assets"):
        target_sub = tmp_path / f"sym-{subdir_name}"
        target_sub.mkdir()
        (target_sub / subdir_name).symlink_to(outside)
        res_sub = dsh_plugin.attach_dsh_plugin(plugin_dir=target_sub, which=lambda _n: None)
        assert res_sub["ok"] is False, subdir_name
        assert list(outside.iterdir()) == []

    # Symlinked bundle files (all 8 emitted files).
    for rel in (
        "lib/index.js",
        "lib/client.js",
        "assets/sources.html",
        "locale/en.json",
        "icon.svg",
        "README.md",
        "cordis.patch.yml",
        "package.json",
    ):
        bundle = tmp_path / f"sym-file-{rel.replace('/', '-')}"
        file_path = bundle / rel
        file_path.parent.mkdir(parents=True, exist_ok=True)
        outside_file = outside / f"target-{rel.replace('/', '-')}"
        outside_file.write_text("do-not-overwrite\n", encoding="utf-8")
        file_path.symlink_to(outside_file)
        r = dsh_plugin.attach_dsh_plugin(plugin_dir=bundle, which=lambda _n: None)
        assert r["ok"] is False, rel
        assert outside_file.read_text(encoding="utf-8") == "do-not-overwrite\n"

    # Symlinked profile dir / package.json during verification fails safely.
    cli = _make_fake_cli(tmp_path / "bin" / "dsh")
    ok_bundle = tmp_path / "ok-bundle"
    sym_home = tmp_path / "sym-dsh-home"
    prof_parent = sym_home / "profiles"
    prof_parent.mkdir(parents=True)
    outside_prof = tmp_path / "outside-prof"
    outside_prof.mkdir()
    (outside_prof / "package.json").write_text(
        json.dumps(
            {
                "dependencies": {"@local/essay-writer-mcp": "file:x"},
                "dsh": {"profile": {"bundles": ["@local/essay-writer-mcp"]}},
            }
        ),
        encoding="utf-8",
    )
    (prof_parent / "desktop").symlink_to(outside_prof)
    runner_calls: list[list[str]] = []

    def forbid_runner(argv: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        runner_calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    res_sym_prof = dsh_plugin.attach_dsh_plugin(
        plugin_dir=ok_bundle,
        dsh_home_dir=sym_home,
        which=lambda _n: str(cli),
        runner=forbid_runner,
    )
    assert res_sym_prof["ok"] is True
    assert res_sym_prof["registered"] is False
    assert res_sym_prof["registration_status"] == "unverified"
    assert runner_calls == []

    # Symlinked profile package.json.
    sym_home2 = tmp_path / "sym-dsh-home2"
    prof_dir2 = sym_home2 / "profiles" / "desktop"
    prof_dir2.mkdir(parents=True)
    (prof_dir2 / "package.json").symlink_to(outside_prof / "package.json")
    res_sym_pkg = dsh_plugin.attach_dsh_plugin(
        plugin_dir=ok_bundle,
        dsh_home_dir=sym_home2,
        which=lambda _n: str(cli),
        runner=forbid_runner,
    )
    assert res_sym_pkg["ok"] is True
    assert res_sym_pkg["registered"] is False
    assert res_sym_pkg["registration_status"] == "unverified"
    assert runner_calls == []

    # dsh_reviewer_enabled refuses symlinked cordis.patch.yml and defaults to True.
    sym_rev = tmp_path / "sym-rev"
    sym_rev.mkdir()
    outside_patch = tmp_path / "outside-patch.yml"
    outside_patch.write_text("- insert:\n    - id: essay-writer-mcp\n", encoding="utf-8")
    (sym_rev / "cordis.patch.yml").symlink_to(outside_patch)
    assert dsh_plugin.dsh_reviewer_enabled(sym_rev) is True


def test_attach_dsh_plugin_refuses_repo_checkout_path() -> None:
    from essay_writer.install.dsh_plugin import attach_dsh_plugin

    repo_target = REPO / "docs" / "should-never-exist-dsh-plugin"
    res = attach_dsh_plugin(plugin_dir=repo_target, which=lambda _n: None)
    assert res["ok"] is False
    assert not repo_target.exists()


def test_cli_parse_dsh_flags_and_conflicts() -> None:
    assert first_run_request(["--attach-dsh"]) is True
    assert first_run_request(["--dsh-profile", "web"]) is True

    parsed = _parse(["--attach-dsh"])
    assert parsed["action"] == "attach_dsh"
    assert parsed["reviewer"] is True
    assert parsed["plugin_dir"] is None
    assert parsed["dsh_profile"] is None

    parsed_custom = _parse(
        ["--attach-dsh", "--dsh-profile", "web", "--no-reviewer", "--plugin-dir", "/tmp/dsh"]
    )
    assert parsed_custom["action"] == "attach_dsh"
    assert parsed_custom["reviewer"] is False
    assert parsed_custom["dsh_profile"] == "web"
    assert parsed_custom["plugin_dir"] == "/tmp/dsh"

    conflicts = [
        ["--attach-dsh", "--attach-antigravity"],
        ["--attach-antigravity", "--attach-dsh"],
        ["--attach-dsh", "--attach-mcp"],
        ["--attach-mcp", "--attach-dsh"],
        ["--attach-dsh", "--upload", "x.zip"],
        ["--attach-dsh", "--install-upload", "x.zip"],
        ["--attach-dsh", "--upload-sha256", "a" * 64],
        ["--attach-dsh", "--dest", "/tmp/d"],
        ["--attach-dsh", "--copy-to-mac", "a.docx"],
        ["--attach-dsh", "--remember-mac-dir", "ok"],
        ["--attach-dsh", "--install-grok"],
        ["--attach-dsh", "--no-install-grok"],
        ["--attach-dsh", "--grok-sha256", "a" * 64],
        ["--dsh-profile", "web"],
        ["--attach-antigravity", "--dsh-profile", "web"],
        ["--attach-dsh", "--dsh-profile"],
        ["--attach-dsh", "--dsh-profile", "  "],
    ]
    for argv in conflicts:
        with pytest.raises(ValueError):
            _parse(argv)


def test_first_run_and_server_main_attach_dsh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr("essay_writer.install.first_run_install.ensure_grok", _forbid_call)
    monkeypatch.setattr("essay_writer.install.first_run_host.attach_build_mcp", _forbid_call)
    monkeypatch.setattr(
        "essay_writer.install.dsh_plugin.cli.DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh"
    )
    monkeypatch.setattr("essay_writer.install.dsh_plugin.cli.shutil.which", lambda _n: None)
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "alive": True},
    )

    target = tmp_path / "dsh-out"
    code = first_run.main(["--attach-dsh", "--dsh-profile", "web", "--plugin-dir", str(target)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["host"] == "dsh"
    assert payload["profile"] == "web"
    assert payload["servers"] == ["essay_writer", "essay_reviewer"]
    assert payload["health_check"] == {"ok": True, "alive": True}
    assert len(payload["written"]) == 8

    # Health failure returns exit code 1.
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": False, "reason": "broken"},
    )
    fail_code = first_run.main(["--attach-dsh", "--plugin-dir", str(target)])
    assert fail_code == 1
    fail_payload = json.loads(capsys.readouterr().out)
    assert fail_payload["ok"] is False
    assert fail_payload["reason"] == "essay_health did not pass after attach."

    # server.main routes --attach-dsh --no-reviewer cleanly.
    monkeypatch.setattr(
        "essay_writer.install.first_run_install.install_self_check",
        lambda: {"ok": True, "alive": True},
    )
    target2 = tmp_path / "dsh-no-rev"
    with pytest.raises(SystemExit) as caught:
        server_main(["--attach-dsh", "--plugin-dir", str(target2), "--no-reviewer"])
    assert caught.value.code == 0
    server_payload = json.loads(capsys.readouterr().out)
    assert server_payload["ok"] is True
    assert server_payload["servers"] == ["essay_writer"]


def test_usage_text_includes_dsh_flags(capsys: pytest.CaptureFixture[str]) -> None:
    assert first_run_cli_main(["--not-a-flag"]) == 2
    cli_err = capsys.readouterr().err
    assert "--attach-dsh" in cli_err
    assert "--dsh-profile" in cli_err

    with pytest.raises(SystemExit) as caught:
        server_main(["--not-a-flag"])
    assert "--attach-dsh" in str(caught.value)
    assert "--dsh-profile" in str(caught.value)


def test_dsh_setup_guide_and_readme_link() -> None:
    doc_path = REPO / "docs" / "dsh-setup.md"
    assert doc_path.is_file()
    doc = doc_path.read_text(encoding="utf-8")
    for needle in (
        "--attach-dsh",
        "--dsh-profile",
        "--plugin-dir",
        "--no-reviewer",
        "ask_user_question",
        "mcp_form_elicitation",
        "confirm_action",
        "discard_action",
        "~/.essay-writer",
        "Plugins",
        "Add plugin",
        "--update",
    ):
        assert needle in doc, needle
    assert "ask_question" not in doc
    assert "invoke_subagent" not in doc
    assert "|| undefined" not in doc
    assert re.search(r"\bsubagent\b|\bworkflow\b", doc, re.IGNORECASE)
    assert "reload the Essay Writer plugin or restart DeepSeek Harness Desktop" in doc

    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "docs/dsh-setup.md" in readme


def test_render_dsh_bundle_leaf_first_env_isolation_and_ui_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import (
        dsh_reviewer_enabled,
        render_dsh_bundle,
        write_dsh_bundle,
    )

    # Ambient ESSAY_WRITER_UI_SOURCES_HTML must NEVER leak into generated bundles.
    override_html = tmp_path / "ambient-override.html"
    override_html.write_text(
        "<!doctype html><html><head></head><body>AMBIENT_OVERRIDE_SENTINEL</body></html>",
        encoding="utf-8",
    )
    monkeypatch.setenv("ESSAY_WRITER_UI_SOURCES_HTML", str(override_html))

    bundle = render_dsh_bundle(
        package_name="@local/custom-essay-ui",
        reviewer=False,
        profile="web",
        interpreter="/opt/student/bin/python",
    )
    assert list(bundle.keys()) == [
        "lib/index.js",
        "lib/client.js",
        "assets/sources.html",
        "locale/en.json",
        "icon.svg",
        "README.md",
        "cordis.patch.yml",
        "package.json",
    ]
    assert "AMBIENT_OVERRIDE_SENTINEL" not in bundle["assets/sources.html"]
    assert "<head>" in bundle["assets/sources.html"].lower()
    assert "@local/custom-essay-ui" in bundle["lib/client.js"]
    assert "__DSH_PACKAGE_NAME__" not in bundle["lib/client.js"]
    assert "id: essay-writer-ui" in bundle["cordis.patch.yml"]
    assert "name: '@local/custom-essay-ui'" in bundle["cordis.patch.yml"]
    assert "config: {}" in bundle["cordis.patch.yml"]
    assert "command: '/opt/student/bin/python'" in bundle["cordis.patch.yml"]
    pkg = json.loads(bundle["package.json"])
    assert pkg["name"] == "@local/custom-essay-ui"
    assert pkg["private"] is True

    # Invalid package names rejected before writing.
    for bad_pkg in (
        "",
        "@local/bad'quote",
        '@local/bad"quote',
        "@local/bad\nname",
        "@local/has space",
        "@local/a..b",
        "UPPERCASE",
    ):
        with pytest.raises(ValueError):
            render_dsh_bundle(package_name=bad_pkg)

    # Verify dsh_reviewer_enabled stays False with the 3rd UI row present.
    out_dir = tmp_path / "bundle-no-rev"
    written = write_dsh_bundle(out_dir, bundle)
    assert [p.relative_to(out_dir).as_posix() for p in written] == list(bundle.keys())
    assert dsh_reviewer_enabled(out_dir) is False


def test_attach_dsh_plugin_upgrades_legacy_5_file_bundle_to_8_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import dsh_plugin
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli, "DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh")
    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
    monkeypatch.delenv("DSH_PROFILE", raising=False)

    target = tmp_path / "legacy-5-file-bundle"
    (target / "locale").mkdir(parents=True)
    (target / "package.json").write_text(
        json.dumps({"name": "@local/essay-writer-mcp", "version": "0.18.0"}) + "\n",
        encoding="utf-8",
    )
    (target / "cordis.patch.yml").write_text(
        "- insert:\n    - id: essay-writer-mcp\n      name: '@deepseek-ai/dsh-mcp-client'\n",
        encoding="utf-8",
    )
    (target / "locale" / "en.json").write_text('{"meta":{"title":"Old"}}\n', encoding="utf-8")
    (target / "icon.svg").write_text("<svg></svg>\n", encoding="utf-8")
    (target / "README.md").write_text("# Old\n", encoding="utf-8")

    res = dsh_plugin.attach_dsh_plugin(
        reviewer=True,
        profile="desktop",
        plugin_dir=target,
        dsh_home_dir=tmp_path / "dsh-home",
        which=lambda _n: None,
    )
    assert res["ok"] is True
    assert len(res["written"]) == 8
    assert sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()) == [
        "README.md",
        "assets/sources.html",
        "cordis.patch.yml",
        "icon.svg",
        "lib/client.js",
        "lib/index.js",
        "locale/en.json",
        "package.json",
    ]
    upgraded_pkg = json.loads((target / "package.json").read_text(encoding="utf-8"))
    assert upgraded_pkg["main"] == "lib/index.js"
    assert upgraded_pkg["exports"]["./client"] == "./lib/client.js"
    assert "client" in upgraded_pkg["dsh"]


def test_dsh_win32_hardening_stop_walk_cli_filtering_cmd_execution_and_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install import dsh_plugin
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli.sys, "platform", "win32")
    monkeypatch.delenv("DSH_PROFILE", raising=False)

    # 1. Stop-walk roots include LOCALAPPDATA, USERPROFILE, TEMP, TMP on win32.
    local_app = tmp_path / "LocalAppData"
    user_prof = tmp_path / "UserProfile"
    win_temp = tmp_path / "WinTemp"
    win_tmp = tmp_path / "WinTmp"
    for d in (local_app, user_prof, win_temp, win_tmp):
        d.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    monkeypatch.setenv("USERPROFILE", str(user_prof))
    monkeypatch.setenv("TEMP", str(win_temp))
    monkeypatch.setenv("TMP", str(win_tmp))

    for root in (local_app, user_prof, win_temp, win_tmp):
        assert dsh_plugin_cli.is_stop_walk_root(root) is True
    assert dsh_plugin_cli.is_stop_walk_root(local_app / "Programs") is False

    # 2. is_usable_cli rejects .ps1 and extensionless files, respects PATHEXT intersection.
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD;.PS1")
    dsh_ps1 = tmp_path / "dsh.ps1"
    dsh_ps1.write_text("Write-Host hi\n", encoding="utf-8")
    dsh_bare = tmp_path / "dsh"
    dsh_bare.write_text("binary\n", encoding="utf-8")
    dsh_exe = tmp_path / "dsh.exe"
    dsh_exe.write_text("exe\n", encoding="utf-8")
    dsh_cmd = tmp_path / "dsh.cmd"
    dsh_cmd.write_text("@echo off\n", encoding="utf-8")

    assert dsh_plugin_cli.is_usable_cli(dsh_ps1) is False
    assert dsh_plugin_cli.is_usable_cli(dsh_bare) is False
    assert dsh_plugin_cli.is_usable_cli(dsh_exe) is True
    assert dsh_plugin_cli.is_usable_cli(dsh_cmd) is True

    # 3. find_dsh_cli prefers .exe over .cmd and checks %LOCALAPPDATA%\Programs\DeepSeek Harness\...
    assert (
        dsh_plugin.find_dsh_cli(which=lambda n: str(dsh_exe) if n == "dsh.exe" else str(dsh_cmd))
        == dsh_exe
    )
    app_cli_dir = (
        local_app / "Programs" / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin"
    )
    app_cli_dir.mkdir(parents=True)
    app_dsh_cmd = app_cli_dir / "dsh.cmd"
    app_dsh_cmd.write_text("@echo off\n", encoding="utf-8")
    assert dsh_plugin.find_dsh_cli(which=lambda _n: None) == app_dsh_cmd
    app_dsh_exe = app_cli_dir / "dsh.exe"
    app_dsh_exe.write_text("exe\n", encoding="utf-8")
    assert dsh_plugin.find_dsh_cli(which=lambda _n: None) == app_dsh_exe

    # node_executable_cli_candidates prefers dsh.exe before dsh.cmd.
    node_dir = tmp_path / "dsh-rt" / "node" / "bin"
    node_dir.mkdir(parents=True)
    fake_node = node_dir / "node.exe"
    fake_node.write_text("exe\n", encoding="utf-8")
    node_cands = dsh_plugin_cli.node_executable_cli_candidates(str(fake_node))
    names_in_order = [p.name for p in node_cands[:3]]
    assert names_in_order == ["dsh.exe", "dsh.cmd", "dsh.bat"]

    # 4. Safe .cmd execution: resolves sibling node.exe + JS entrypoint first (zero cmd.exe).
    rt_dir = tmp_path / "shim-runtime"
    (rt_dir / "node").mkdir(parents=True)
    (rt_dir / "cli" / "bin").mkdir(parents=True)
    sibling_node = rt_dir / "node" / "node.exe"
    sibling_node.write_text("exe\n", encoding="utf-8")
    sibling_js = rt_dir / "cli" / "bin" / "dsh.mjs"
    sibling_js.write_text("console.log('ok');\n", encoding="utf-8")
    shim_cmd = rt_dir / "cli" / "bin" / "dsh.cmd"
    shim_cmd.write_text('@echo off\nnode "%~dp0\\dsh.mjs" %*\n', encoding="utf-8")
    argv_node = dsh_plugin_cli.prepare_dsh_cli_argv(shim_cmd, ["plugin", "add", "C:\\bundle"])
    assert argv_node == [str(sibling_node), str(sibling_js), "plugin", "add", "C:\\bundle"]

    # 5. Fallback .cmd execution without sibling node.exe: rejects batch metacharacters & uses ComSpec /d /s /c.
    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
    fake_comspec = tmp_path / "System32" / "cmd.exe"
    fake_comspec.parent.mkdir(parents=True)
    fake_comspec.write_text("exe\n", encoding="utf-8")
    monkeypatch.setenv("ComSpec", str(fake_comspec))
    solo_dir = tmp_path / "solo cmd dir"
    solo_dir.mkdir()
    solo_cmd = solo_dir / "dsh.cmd"
    solo_cmd.write_text("@echo off\n", encoding="utf-8")

    argv_safe = dsh_plugin_cli.prepare_dsh_cli_argv(
        solo_cmd, ["plugin", "--profile", "desktop", "add", str(tmp_path / "my bundle")]
    )
    assert argv_safe[:4] == [str(fake_comspec), "/d", "/s", "/c"]
    assert argv_safe[4].startswith('""') and argv_safe[4].endswith('""')
    assert f'"{solo_cmd}"' in argv_safe[4]

    for bad_arg in (
        "C:\\evil&calc",
        "C:\\evil|dir",
        "C:\\evil>out",
        "C:\\evil<in",
        "C:\\evil^cmd",
        "C:\\evil%PATH%",
        "C:\\evil!VAR!",
        "C:\\evil(1)",
        'C:\\evil"quote',
        "C:\\evil\nline",
        "C:\\evil\x00nul",
    ):
        with pytest.raises(ValueError, match="metacharacters"):
            dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", bad_arg])

    # 6. attach_dsh_plugin passes encoding="utf-8", errors="replace" and handles bad metachar paths safely.
    seen_kwargs: list[dict[str, Any]] = []
    dsh_home_dir = tmp_path / "dsh-home"
    target = tmp_path / "clean-win-bundle"

    def capture_runner(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen_kwargs.append(dict(kwargs))
        _write_registered_profile(dsh_home_dir, "desktop", target=target)
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    ok_res = dsh_plugin.attach_dsh_plugin(
        plugin_dir=target,
        dsh_home_dir=dsh_home_dir,
        which=lambda n: str(solo_cmd) if n == "dsh.cmd" else None,
        runner=capture_runner,
    )
    assert ok_res["ok"] is True
    assert ok_res["registered"] is True
    assert seen_kwargs[0]["encoding"] == "utf-8"
    assert seen_kwargs[0]["errors"] == "replace"

    bad_dir = tmp_path / "bad&dir"
    bad_res = dsh_plugin.attach_dsh_plugin(
        plugin_dir=bad_dir,
        dsh_home_dir=dsh_home_dir,
        which=lambda n: str(solo_cmd) if n == "dsh.cmd" else None,
        runner=capture_runner,
    )
    assert bad_res["ok"] is True
    assert bad_res["registered"] is False
    assert bad_res["registration_status"] == "cli_failed"
    assert "metacharacters" in bad_res["detail"]


def test_dsh_win32_cmd_resolver_clamps_stop_walk_roots_and_refuses_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli.sys, "platform", "win32")
    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)

    # 1. cli.parent is a stop-walk root -> returns None immediately.
    stop_p1 = tmp_path / "stop-p1"
    stop_p1.mkdir()
    monkeypatch.setenv("TEMP", str(stop_p1))
    (stop_p1 / "node.exe").write_text("exe\n", encoding="utf-8")
    (stop_p1 / "dsh.mjs").write_text("ok\n", encoding="utf-8")
    p1_cmd = stop_p1 / "dsh.cmd"
    p1_cmd.write_text('@echo off\nnode "%~dp0\\dsh.mjs" %*\n', encoding="utf-8")
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(p1_cmd) is None

    # 2. cli.parent.parent is a stop-walk root -> clamps allowed_root to cli.parent,
    #    omits p2/node.exe, p2/dist/cli.js, and p3/node/node.exe.
    stop_p2 = tmp_path / "stop-p2"
    p2_child = stop_p2 / "bin"
    p2_child.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(stop_p2))
    (stop_p2 / "node.exe").write_text("exe\n", encoding="utf-8")
    (stop_p2 / "dist").mkdir()
    (stop_p2 / "dist" / "cli.js").write_text("ok\n", encoding="utf-8")
    (tmp_path / "node").mkdir()
    (tmp_path / "node" / "node.exe").write_text("exe\n", encoding="utf-8")
    p2_cmd = p2_child / "dsh.cmd"
    p2_cmd.write_text('@echo off\nnode "%~dp0\\..\\dist\\cli.js" %*\n', encoding="utf-8")
    # Even if p1 has node.exe, %~dp0\..\dist\cli.js escapes clamped allowed_root (p1) and p2 fallbacks are omitted.
    (p2_child / "node.exe").write_text("exe\n", encoding="utf-8")
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(p2_cmd) is None

    # Without p1/node.exe, p2/node.exe and p3/node/node.exe are NOT used.
    (p2_child / "node.exe").unlink()
    (p2_child / "dsh.mjs").write_text("ok\n", encoding="utf-8")
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(p2_cmd) is None

    # 3. cli.parent.parent.parent is a stop-walk root -> omits p3/node/node.exe.
    stop_p3 = tmp_path / "stop-p3"
    p3_bin = stop_p3 / "app" / "bin"
    p3_bin.mkdir(parents=True)
    monkeypatch.setenv("USERPROFILE", str(stop_p3))
    (stop_p3 / "node").mkdir()
    (stop_p3 / "node" / "node.exe").write_text("exe\n", encoding="utf-8")
    (p3_bin / "dsh.mjs").write_text("ok\n", encoding="utf-8")
    p3_cmd = p3_bin / "dsh.cmd"
    p3_cmd.write_text("@echo off\n", encoding="utf-8")
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(p3_cmd) is None

    # 4. Pre-resolve symlink refusal on %~dp0 JS target (both direct file symlink and symlinked subdir).
    sym_rt = tmp_path / "sym-rt" / "cli" / "bin"
    sym_rt.mkdir(parents=True)
    (sym_rt / "node.exe").write_text("exe\n", encoding="utf-8")
    real_entry = sym_rt / "real-entry.mjs"
    real_entry.write_text("console.log('ok');\n", encoding="utf-8")
    (sym_rt / "linked.mjs").symlink_to(real_entry)
    cmd_sym_js = sym_rt / "dsh.cmd"
    cmd_sym_js.write_text('@echo off\nnode "%~dp0\\linked.mjs" %*\n', encoding="utf-8")
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(cmd_sym_js) is None

    real_sub = sym_rt / "real-sub"
    real_sub.mkdir()
    (real_sub / "entry.mjs").write_text("console.log('ok');\n", encoding="utf-8")
    (sym_rt / "sym-sub").symlink_to(real_sub)
    cmd_sym_dir = sym_rt / "dsh2.cmd"
    cmd_sym_dir.write_text('@echo off\nnode "%~dp0\\sym-sub\\entry.mjs" %*\n', encoding="utf-8")
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(cmd_sym_dir) is None

    # Symlinked .cmd shim itself is NOT read for %~dp0 targets.
    cmd_real = sym_rt / "real-shim.cmd"
    cmd_real.write_text('@echo off\nnode "%~dp0\\real-entry.mjs" %*\n', encoding="utf-8")
    cmd_link = sym_rt / "link-shim.cmd"
    cmd_link.symlink_to(cmd_real)
    assert dsh_plugin_cli.resolve_win32_cmd_node_entrypoint(cmd_link) is None


def test_render_dsh_npm_bundle_cordis_patch_and_package_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64

    from essay_writer.install import dsh_plugin

    # Ensure mode="local" default stays 100% unchanged (8 files, private, failOnStartupError: true).
    local_bundle = dsh_plugin.render_dsh_bundle(interpreter="/opt/student/bin/python")
    assert list(local_bundle.keys()) == [
        "lib/index.js",
        "lib/client.js",
        "assets/sources.html",
        "locale/en.json",
        "icon.svg",
        "README.md",
        "cordis.patch.yml",
        "package.json",
    ]
    assert "failOnStartupError: true" in local_bundle["cordis.patch.yml"]
    assert "startupTimeoutMs" not in local_bundle["cordis.patch.yml"]

    # Secrets in env must never leak into mode="npm" cordis.patch.yml.
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-must-not-leak-999")
    monkeypatch.setenv("DSH_HOME", "/opt/student/.dsh")

    fake_sha = "a" * 64
    fake_reqs = "mcp==2.3.0 \\\n    --hash=sha256:" + ("b" * 64) + "\n"
    fake_license = "Apache License\nVersion 2.0\n"

    npm_bundle = dsh_plugin.render_dsh_bundle(
        mode="npm",
        version="1.2.3",
        wheel_sha256=fake_sha,
        requirements_text=fake_reqs,
        license_text=fake_license,
    )
    assert list(npm_bundle.keys()) == [
        "lib/index.js",
        "lib/client.js",
        "lib/launcher.mjs",
        "assets/sources.html",
        "locale/en.json",
        "icon.svg",
        "runtime-manifest.json",
        "requirements-runtime.txt",
        "LICENSE",
        "README.md",
        "cordis.patch.yml",
        "package.json",
    ]

    pkg = json.loads(npm_bundle["package.json"])
    assert pkg["name"] == "dsh-essay-writer"
    assert pkg["version"] == "1.2.3"
    assert "private" not in pkg
    assert pkg["license"] == "Apache-2.0"
    assert pkg["repository"] == {
        "type": "git",
        "url": "git+https://github.com/4zhmv6zvj2-afk/essay-writer.git",
    }
    assert pkg["homepage"] == "https://github.com/4zhmv6zvj2-afk/essay-writer"
    assert pkg["bugs"] == {"url": "https://github.com/4zhmv6zvj2-afk/essay-writer/issues"}
    assert pkg["keywords"] == [
        "dsh-plugin",
        "deepseek-harness",
        "dsh",
        "cordis",
        "mcp",
        "essay",
        "academic",
    ]
    assert pkg["engines"] == {"node": "^22.19.0 || >=24.0.0", "dsh": ">=0.3.0-rc.2"}
    assert pkg["exports"]["./launcher"] == "./lib/launcher.mjs"
    assert pkg["files"] == [
        "cordis.patch.yml",
        "lib/**",
        "assets/sources.html",
        "locale/*.json",
        "icon.svg",
        "runtime-manifest.json",
        "requirements-runtime.txt",
        "LICENSE",
        "README.md",
    ]

    manifest = json.loads(npm_bundle["runtime-manifest.json"])
    assert manifest == {
        "version": "1.2.3",
        "wheel_filename": "essay_writer-1.2.3-py3-none-any.whl",
        "wheel_sha256": fake_sha,
        "wheel_url": "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/essay_writer-1.2.3-py3-none-any.whl",
    }
    assert npm_bundle["requirements-runtime.txt"] == fake_reqs
    assert npm_bundle["LICENSE"] == fake_license
    assert "__DSH_PACKAGE_NAME__" not in npm_bundle["lib/client.js"]
    assert '"dsh-essay-writer"' in npm_bundle["lib/client.js"]

    patch = npm_bundle["cordis.patch.yml"]
    assert "oa-secret-must-not-leak-999" not in patch
    assert "/opt/student/.dsh" not in patch
    assert "command: !!js process.execPath" in patch
    assert (
        '!!js \'process.getBuiltinModule("node:module").createRequire(baseUrl)'
        '.resolve("dsh-essay-writer/launcher")\''
    ) in patch
    assert "- '--reviewer'" in patch
    assert "ELECTRON_RUN_AS_NODE: '1'" in patch
    assert "'DSH_HOME'" in patch
    assert "'DSH_PRIMARY_RUNTIME'" in patch
    assert "startupTimeoutMs: 180000" in patch
    assert "failOnStartupError: false" in patch
    assert "failOnStartupError: true" not in patch
    assert "name: 'dsh-essay-writer'" in patch

    # Missing required npm arguments fail closed.
    with pytest.raises(ValueError, match="wheel_sha256"):
        dsh_plugin.render_dsh_bundle(
            mode="npm", version="1.2.3", requirements_text=fake_reqs, license_text=fake_license
        )
    with pytest.raises(ValueError, match="requirements_text"):
        dsh_plugin.render_dsh_bundle(
            mode="npm", version="1.2.3", wheel_sha256=fake_sha, license_text=fake_license
        )
    with pytest.raises(ValueError, match="license_text"):
        dsh_plugin.render_dsh_bundle(
            mode="npm", version="1.2.3", wheel_sha256=fake_sha, requirements_text=fake_reqs
        )

    # Market index Format 1: fresh render + SemVer descending merge & deduplication.
    idx1 = dsh_plugin.render_dsh_market_index(version="1.2.3", publish_timestamp=1_750_000_000)
    assert idx1["format"] == 1
    assert idx1["title"]["en"] == "Essay Writer"
    assert idx1["metadata"] == {}
    assert len(idx1["plugins"]) == 1
    p0 = idx1["plugins"][0]
    assert p0["name"] == "dsh-essay-writer"
    assert p0["repository"] == {"url": "https://github.com/4zhmv6zvj2-afk/essay-writer"}
    assert p0["icon"].startswith("data:image/svg+xml;base64,")
    decoded_icon = base64.b64decode(p0["icon"].split(",", 1)[1])
    assert 0 < len(decoded_icon) <= 32 * 1024
    assert b"<svg" in decoded_icon
    assert p0["versions"] == [
        {
            "version": "1.2.3",
            "publishTimestamp": 1_750_000_000,
            "source": {"type": "npm"},
            "engines": {"node": "^22.19.0 || >=24.0.0", "dsh": ">=0.3.0-rc.2"},
        }
    ]

    existing = {
        "format": 1,
        "title": {"en": "Custom Index"},
        "description": {"en": "Desc"},
        "metadata": {"maintainer": "example"},
        "plugins": [
            {
                "name": "dsh-essay-writer",
                "versions": [
                    {
                        "version": "1.2.3-rc.1",
                        "publishTimestamp": 1_740_000_000,
                        "source": {"type": "npm"},
                    },
                    {
                        "version": "1.10.0",
                        "publishTimestamp": 1_760_000_000,
                        "source": {"type": "npm"},
                    },
                    {
                        "version": "1.2.3",
                        "publishTimestamp": 1_745_000_000,
                        "source": {"type": "npm"},
                    },
                    {
                        "version": "1.2.3-rc.2",
                        "publishTimestamp": 1_741_000_000,
                        "source": {"type": "npm"},
                    },
                ],
            },
            {"name": "other-plugin", "versions": []},
        ],
    }
    merged = dsh_plugin.render_dsh_market_index(
        version="1.2.3",
        publish_timestamp=1_755_000_000,
        existing_index=existing,
    )
    assert merged["title"]["en"] == "Custom Index"
    assert merged["metadata"] == {"maintainer": "example"}
    assert [p["name"] for p in merged["plugins"]] == ["dsh-essay-writer", "other-plugin"]
    merged_versions = merged["plugins"][0]["versions"]
    assert [v["version"] for v in merged_versions] == [
        "1.10.0",
        "1.2.3",
        "1.2.3-rc.2",
        "1.2.3-rc.1",
    ]
    # Deduplicated 1.2.3 takes the updated publishTimestamp.
    v123 = next(v for v in merged_versions if v["version"] == "1.2.3")
    assert v123["publishTimestamp"] == 1_755_000_000

    # Invalid publishTimestamp / format / leading-zero SemVer prerelease rejected.
    for bad_ts in (-1, 100_000_000_000, True):
        with pytest.raises(ValueError, match="publishTimestamp"):
            dsh_plugin.render_dsh_market_index(version="1.2.3", publish_timestamp=bad_ts)
    for bad_fmt in (2, True):
        with pytest.raises(ValueError, match="format"):
            dsh_plugin.render_dsh_market_index(
                version="1.2.3",
                publish_timestamp=100,
                existing_index={"format": bad_fmt, "plugins": []},
            )
    for bad_ver in ("1.0.0-01", "1.2.3-rc.01"):
        with pytest.raises(ValueError, match="SemVer"):
            dsh_plugin.validate_dsh_semver(bad_ver)
    assert dsh_plugin.validate_dsh_semver("1.0.0-0a") == "1.0.0-0a"
    assert dsh_plugin.validate_dsh_semver("1.0.0+001") == "1.0.0+001"


def test_build_dsh_npm_package_cli_verifies_sha256_and_refuses_tampering_or_repo_writes(
    tmp_path: Path,
) -> None:
    import hashlib

    wheel = tmp_path / "essay_writer-1.2.3-py3-none-any.whl"
    wheel_bytes = b"PK\x03\x04synthetic-wheel-payload-1.2.3"
    wheel.write_bytes(wheel_bytes)
    wheel_sha = hashlib.sha256(wheel_bytes).hexdigest()

    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{wheel_sha}  {wheel.name}\n", encoding="utf-8")
    reqs = tmp_path / "requirements-runtime.txt"
    reqs.write_text("mcp==2.3.0 --hash=sha256:" + ("c" * 64) + "\n", encoding="utf-8")
    lic = tmp_path / "LICENSE"
    lic.write_text("Apache-2.0\n", encoding="utf-8")

    existing_idx = tmp_path / "existing-index.json"
    existing_idx.write_text(
        json.dumps(
            {
                "format": 1,
                "title": {"en": "Essay Writer"},
                "description": {"en": "Index"},
                "metadata": {},
                "plugins": [
                    {
                        "name": "dsh-essay-writer",
                        "versions": [
                            {
                                "version": "1.2.0",
                                "publishTimestamp": 1_700_000_000,
                                "source": {"type": "npm"},
                            }
                        ],
                    }
                ],
            }
        )
        + "\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "npm-out"
    index_out = tmp_path / "dsh-market-index.json"
    script = REPO / "tools" / "build_dsh_npm_package.py"

    ok = subprocess.run(
        [
            sys.executable,
            str(script),
            "--wheel",
            str(wheel),
            "--sha256sums",
            str(sums),
            "--requirements",
            str(reqs),
            "--license",
            str(lic),
            "--out-dir",
            str(out_dir),
            "--market-index-out",
            str(index_out),
            "--existing-market-index",
            str(existing_idx),
            "--publish-timestamp",
            "1750000123",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0, ok.stderr
    summary = json.loads(ok.stdout)
    assert summary["ok"] is True
    assert summary["version"] == "1.2.3"
    assert summary["wheel_sha256"] == wheel_sha
    assert summary["written_count"] == 12
    assert (out_dir / "lib" / "launcher.mjs").is_file()
    assert (out_dir / "runtime-manifest.json").is_file()
    emitted_manifest = json.loads((out_dir / "runtime-manifest.json").read_text(encoding="utf-8"))
    assert emitted_manifest["wheel_sha256"] == wheel_sha
    emitted_index = json.loads(index_out.read_text(encoding="utf-8"))
    assert [v["version"] for v in emitted_index["plugins"][0]["versions"]] == ["1.2.3", "1.2.0"]

    # Tampered SHA256SUMS fails closed before writing output.
    bad_sums = tmp_path / "BAD_SHA256SUMS"
    bad_sums.write_text(f"{'0' * 64}  {wheel.name}\n", encoding="utf-8")
    tampered_out = tmp_path / "tampered-out"
    tampered_idx = tmp_path / "tampered-idx.json"
    bad = subprocess.run(
        [
            sys.executable,
            str(script),
            "--wheel",
            str(wheel),
            "--sha256sums",
            str(bad_sums),
            "--requirements",
            str(reqs),
            "--license",
            str(lic),
            "--out-dir",
            str(tampered_out),
            "--market-index-out",
            str(tampered_idx),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert bad.returncode == 1
    assert "SHA-256 mismatch" in bad.stderr
    assert not tampered_out.exists()
    assert not tampered_idx.exists()

    # Writing anywhere inside repo checkout (including uploads/Essay-writer/loose/KB1) is refused.
    for repo_rel in (
        "docs/should-never-exist-npm-out",
        "uploads/should-never-exist-npm-out",
        "Essay-writer/should-never-exist-npm-out",
    ):
        repo_out = REPO / repo_rel
        repo_refused = subprocess.run(
            [
                sys.executable,
                str(script),
                "--wheel",
                str(wheel),
                "--sha256sums",
                str(sums),
                "--requirements",
                str(reqs),
                "--license",
                str(lic),
                "--out-dir",
                str(repo_out),
                "--market-index-out",
                str(tmp_path / "unused-idx.json"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert repo_refused.returncode == 1, repo_rel
        assert not repo_out.exists()

    # Symlinked input parent directory is refused before writing any output.
    real_inputs = tmp_path / "real-inputs"
    real_inputs.mkdir()
    (real_inputs / wheel.name).write_bytes(wheel_bytes)
    sym_inputs = tmp_path / "sym-inputs"
    sym_inputs.symlink_to(real_inputs, target_is_directory=True)
    sym_out = tmp_path / "sym-in-out"
    sym_idx = tmp_path / "sym-in-idx.json"
    sym_refused = subprocess.run(
        [
            sys.executable,
            str(script),
            "--wheel",
            str(sym_inputs / wheel.name),
            "--sha256sums",
            str(sums),
            "--requirements",
            str(reqs),
            "--license",
            str(lic),
            "--out-dir",
            str(sym_out),
            "--market-index-out",
            str(sym_idx),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert sym_refused.returncode == 1
    assert "symbolic link" in sym_refused.stderr
    assert not sym_out.exists()
    assert not sym_idx.exists()

    # Invalid --existing-market-index fails BEFORE writing any files to --out-dir.
    bad_existing_idx = tmp_path / "bad-existing-index.json"
    bad_existing_idx.write_text(json.dumps({"format": 99, "plugins": []}) + "\n", encoding="utf-8")
    atomic_out = tmp_path / "atomic-out"
    atomic_idx = tmp_path / "atomic-idx.json"
    bad_idx_res = subprocess.run(
        [
            sys.executable,
            str(script),
            "--wheel",
            str(wheel),
            "--sha256sums",
            str(sums),
            "--requirements",
            str(reqs),
            "--license",
            str(lic),
            "--out-dir",
            str(atomic_out),
            "--market-index-out",
            str(atomic_idx),
            "--existing-market-index",
            str(bad_existing_idx),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert bad_idx_res.returncode == 1
    assert not atomic_out.exists()
    assert not atomic_idx.exists()


def test_attach_dsh_profile_lock_markers_avoid_false_positives() -> None:
    from essay_writer.install.dsh_plugin.attach import _looks_like_profile_lock

    for locked_msg in (
        "EBUSY: profile lock held by DeepSeek Harness Desktop",
        "Another instance is currently running",
        "lockfile exists at profile dir",
        "resource busy or locked",
        "Quit DeepSeek Harness before adding plugins",
        "SQLITE_BUSY: database is locked",
        "ERROR_SHARING_VIOLATION: being used by another process",
        "ERROR_LOCK_VIOLATION",
        "EWOULDBLOCK",
    ):
        assert _looks_like_profile_lock(locked_msg) is True, locked_msg

    for unrelated_msg in (
        "error running node script",
        "package-lock.json parse failed",
        "deadlock detected in npm registry",
        "running postinstall hook failed with exit code 1",
        "plugin user rejected install",
        "request blocked by proxy",
        "workspace unlocked successfully",
        "electronic mail notification failed",
    ):
        assert _looks_like_profile_lock(unrelated_msg) is False, unrelated_msg


def test_dsh_reviewer_enabled_ignores_yaml_comments(tmp_path: Path) -> None:
    from essay_writer.install.dsh_plugin.bundle import dsh_reviewer_enabled

    commented_dir = tmp_path / "commented"
    commented_dir.mkdir()
    (commented_dir / "cordis.patch.yml").write_text(
        "- insert:\n"
        "    - id: essay-writer-mcp\n"
        "      name: '@deepseek-ai/dsh-mcp-client'\n"
        "      config:\n"
        "        serverName: essay_writer\n"
        "    # - id: essay-writer-reviewer-mcp\n"
        "    #   config:\n"
        "    #     serverName: essay_reviewer\n",
        encoding="utf-8",
    )
    assert dsh_reviewer_enabled(commented_dir) is False

    active_dir = tmp_path / "active"
    active_dir.mkdir()
    (active_dir / "cordis.patch.yml").write_text(
        "- insert:\n"
        "    - id: 'essay-writer-reviewer-mcp' # active # comment\n"
        "      config:\n"
        "        serverName: 'essay_reviewer'\n",
        encoding="utf-8",
    )
    assert dsh_reviewer_enabled(active_dir) is True

    quoted_hash_dir = tmp_path / "quoted-hash"
    quoted_hash_dir.mkdir()
    (quoted_hash_dir / "cordis.patch.yml").write_text(
        "- insert:\n    - id: 'foo#bar'\n      note: \"keep # hash essay_reviewer\"\n",
        encoding="utf-8",
    )
    assert dsh_reviewer_enabled(quoted_hash_dir) is True

    assert dsh_reviewer_enabled(tmp_path / "missing") is True

    unquoted_hash_dir = tmp_path / "unquoted-hash"
    unquoted_hash_dir.mkdir()
    (unquoted_hash_dir / "cordis.patch.yml").write_text(
        "- insert:\n    - command: /opt/tool#v1/essay_reviewer\n",
        encoding="utf-8",
    )
    assert dsh_reviewer_enabled(unquoted_hash_dir) is True

    apostrophe_dir = tmp_path / "apostrophe"
    apostrophe_dir.mkdir()
    (apostrophe_dir / "cordis.patch.yml").write_text(
        "- insert:\n"
        "    - note: it's active # essay_reviewer\n"
        '      size: 24" display # essay-writer-reviewer-mcp\n',
        encoding="utf-8",
    )
    assert dsh_reviewer_enabled(apostrophe_dir) is False


def test_prepare_dsh_cli_argv_rejects_symlinked_comspec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import cli as dsh_plugin_cli

    monkeypatch.setattr(dsh_plugin_cli.sys, "platform", "win32")
    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
    monkeypatch.setenv("SystemRoot", str(tmp_path / "missing_winroot"))

    solo_dir = tmp_path / "solo"
    solo_dir.mkdir()
    solo_cmd = solo_dir / "dsh.cmd"
    solo_cmd.write_text("@echo off\n", encoding="utf-8")

    real_dir = tmp_path / "real_bin"
    real_dir.mkdir()
    real_cmd = real_dir / "cmd.exe"
    real_cmd.write_text("exe\n", encoding="utf-8")

    monkeypatch.setenv("ComSpec", str(real_cmd))
    argv_real = dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])
    assert argv_real[0] == str(real_cmd)

    sym_leaf = real_dir / "cmd-link.exe"
    sym_leaf.symlink_to(real_cmd)
    monkeypatch.setenv("ComSpec", str(sym_leaf))
    argv_sym_leaf = dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])
    assert argv_sym_leaf[0] == "cmd.exe"

    sym_dir = tmp_path / "sym_bin"
    sym_dir.symlink_to(real_dir, target_is_directory=True)
    monkeypatch.setenv("ComSpec", str(sym_dir / "cmd.exe"))
    argv_sym_dir = dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])
    assert argv_sym_dir[0] == "cmd.exe"

    monkeypatch.setenv("ComSpec", "cmd.exe")
    assert (
        dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])[0] == "cmd.exe"
    )

    monkeypatch.setenv("ComSpec", "relative/cmd.exe")
    assert (
        dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])[0] == "cmd.exe"
    )

    non_cmd = real_dir / "evil.exe"
    non_cmd.write_text("exe\n", encoding="utf-8")
    monkeypatch.setenv("ComSpec", str(non_cmd))
    assert (
        dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])[0] == "cmd.exe"
    )

    monkeypatch.setenv("ComSpec", f"{real_cmd}\x07")
    assert (
        dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])[0] == "cmd.exe"
    )

    sys_root = tmp_path / "winroot"
    fallback_cmd = sys_root / "System32" / "cmd.exe"
    fallback_cmd.parent.mkdir(parents=True)
    fallback_cmd.write_text("exe\n", encoding="utf-8")
    monkeypatch.setenv("SystemRoot", str(sys_root))
    monkeypatch.setenv("ComSpec", str(non_cmd))
    assert dsh_plugin_cli.prepare_dsh_cli_argv(solo_cmd, ["plugin", "add", "bundle"])[0] == str(
        fallback_cmd
    )


def test_dsh_bundle_helpers_do_not_accept_unused_which_param() -> None:
    import inspect

    from essay_writer.install.dsh_plugin import (
        attach_dsh_plugin,
        dsh_launch_entry,
        find_dsh_cli,
        render_dsh_bundle,
        render_dsh_cordis_patch,
    )

    assert "which" not in inspect.signature(dsh_launch_entry).parameters
    assert "which" not in inspect.signature(render_dsh_cordis_patch).parameters
    assert "which" not in inspect.signature(render_dsh_bundle).parameters
    assert "which" in inspect.signature(attach_dsh_plugin).parameters
    assert "which" in inspect.signature(find_dsh_cli).parameters


def test_root_package_json_matches_npm_dsh_manifest() -> None:
    from essay_writer.install.dsh_plugin import render_dsh_package_json

    pkg_path = REPO / "package.json"
    assert pkg_path.is_file()

    expected_obj = render_dsh_package_json(mode="npm")
    expected_text = json.dumps(expected_obj, indent=2) + "\n"
    actual_text = pkg_path.read_text(encoding="utf-8")
    assert actual_text == expected_text

    parsed = json.loads(actual_text)
    assert parsed["name"] == "dsh-essay-writer"
    assert parsed["dsh"]["bundle"]["patch"] == "./cordis.patch.yml"
    assert parsed["license"] == "Apache-2.0"
    assert "4zhmv6zvj2-afk/essay-writer" in parsed["repository"]["url"]

    manifest_lines = (REPO / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "include package.json" in manifest_lines
