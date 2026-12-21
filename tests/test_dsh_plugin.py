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

    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
    missing_default = tmp_path / "missing-app" / "dsh"
    monkeypatch.setattr(dsh_plugin, "DSH_DEFAULT_APP_CLI", missing_default)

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
    monkeypatch.setattr(dsh_plugin, "DSH_DEFAULT_APP_CLI", app_cli)
    assert dsh_plugin.find_dsh_cli(which=lambda _n: None) == app_cli

    # 3. DSH_NODE_EXECUTABLE derived sibling cli/bin/dsh.
    monkeypatch.setattr(dsh_plugin, "DSH_DEFAULT_APP_CLI", missing_default)
    runtime = tmp_path / "bundle" / "Contents" / "Resources" / "runtime"
    node_exe = _make_fake_cli(runtime / "node" / "bin" / "node")
    derived_cli = _make_fake_cli(runtime / "cli" / "bin" / "dsh")
    monkeypatch.setenv("DSH_NODE_EXECUTABLE", str(node_exe))
    assert dsh_plugin.find_dsh_cli(which=lambda _n: None) == derived_cli

    # Upward walk stops before world-writable / temp roots (POSIX mode bits).
    if sys.platform != "win32":
        ww_root = tmp_path / "world-writable"
        ww_root.mkdir()
        ww_root.chmod(0o777)
        try:
            decoy_cli = _make_fake_cli(ww_root / "cli" / "bin" / "dsh")
            ww_node = _make_fake_cli(ww_root / "runtime" / "node" / "bin" / "node")
            candidates = dsh_plugin._node_executable_cli_candidates(str(ww_node))
            assert decoy_cli not in candidates
            monkeypatch.setenv("DSH_NODE_EXECUTABLE", str(ww_node))
            assert dsh_plugin.find_dsh_cli(which=lambda _n: None) is None
        finally:
            ww_root.chmod(0o700)


def test_dsh_launch_entry_and_single_quote_yaml_escaping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.dsh_plugin import (
        _render_dsh_env_js,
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
    env_js = _render_dsh_env_js()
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
        "essay_writer.install.dsh_plugin.serving_interpreter",
        lambda: Path("/tmp/bad\npython"),
    )
    with pytest.raises(ValueError):
        dsh_launch_entry("essay_writer")

    # Symlinked venv interpreter is preserved when ESSAY_WRITER_INTERPRETER is unset.
    monkeypatch.delenv("ESSAY_WRITER_INTERPRETER", raising=False)
    monkeypatch.setattr("essay_writer.install.dsh_plugin.serving_interpreter", lambda: None)
    base_python = tmp_path / "base" / "bin" / "python3.15"
    base_python.parent.mkdir(parents=True)
    base_python.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_python = tmp_path / "venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.symlink_to(base_python)
    monkeypatch.setattr("essay_writer.install.dsh_plugin.sys.executable", str(venv_python))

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
    from essay_writer.install.dsh_plugin import _yaml_single_quote

    with pytest.raises(ValueError):
        _yaml_single_quote(bad_value)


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
    assert pkg["exports"] == {"./locale/*.json": "./locale/*.json", "./icon": "./icon.svg"}
    assert pkg["files"] == ["cordis.patch.yml", "locale/*.json", "icon.svg", "README.md"]
    assert pkg["dsh"] == {"bundle": {"patch": "./cordis.patch.yml"}}

    locale = render_dsh_locale_en(reviewer=True)
    assert locale["meta"]["title"] == "Essay Writer"
    desc = locale["meta"]["description"]
    assert "mcp__essay_writer__*" in desc
    assert "mcp__essay_reviewer__essay_review" in desc
    assert "~/.essay-writer" in desc

    locale_no_rev = render_dsh_locale_en(reviewer=False)
    assert "mcp__essay_reviewer__essay_review" not in locale_no_rev["meta"]["description"]

    svg = render_dsh_icon_svg()
    assert svg.lstrip().startswith("<svg")
    assert "</svg>" in svg
    assert "<script" not in svg.casefold()
    assert 'href="http' not in svg.casefold()

    readme = render_dsh_readme(reviewer=True, profile="desktop")
    assert "ask_user_question" in readme
    assert "subagent" in readme.casefold()
    assert "workflow" in readme.casefold()
    assert "mcp_form_elicitation" in readme
    assert "confirm_action" in readme
    assert "discard_action" in readme
    assert "ask_question" not in readme
    assert "invoke_subagent" not in readme
    assert "mcp__essay_writer__*" in readme
    assert "mcp__essay_reviewer__essay_review" in readme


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
    assert len(res["written"]) == 5
    assert res["next_step"] == (
        "If DeepSeek Harness Desktop was already running, reload the Essay Writer "
        "plugin or restart DeepSeek Harness Desktop so the updated tools load."
    )

    written_files = sorted(
        p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
    )
    assert written_files == [
        "README.md",
        "cordis.patch.yml",
        "icon.svg",
        "locale/en.json",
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

    monkeypatch.setattr(dsh_plugin, "DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh")
    monkeypatch.delenv("DSH_NODE_EXECUTABLE", raising=False)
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

    monkeypatch.setattr(dsh_plugin, "DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh")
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

    # Symlinked locale/ dir.
    target_locale = tmp_path / "sym-locale"
    target_locale.mkdir()
    (target_locale / "locale").symlink_to(outside)
    res_loc = dsh_plugin.attach_dsh_plugin(plugin_dir=target_locale, which=lambda _n: None)
    assert res_loc["ok"] is False
    assert list(outside.iterdir()) == []

    # Symlinked bundle files.
    for rel in ("package.json", "cordis.patch.yml", "locale/en.json", "icon.svg", "README.md"):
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
        "essay_writer.install.dsh_plugin.DSH_DEFAULT_APP_CLI", tmp_path / "missing" / "dsh"
    )
    monkeypatch.setattr("essay_writer.install.dsh_plugin.shutil.which", lambda _n: None)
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
    assert len(payload["written"]) == 5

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
