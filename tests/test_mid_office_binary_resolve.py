"""Spawn resolves Grok Build binary via setup helpers and enforces the single command shape.

The opener is injected through `launch`, so these tests run the real spawn
branch with a fake binary and a fake launcher. No CLI starts.
"""

from pathlib import Path

from essay_writer.setup import cursor_cli_binary, grokbuild_binary
from essay_writer.stage_command import spawn_grok

_VALID_GROK = [
    "grok",
    "--model",
    "grok-4.7",
    "--effort",
    "high",
    "--rules",
    "Apply every line.",
    "--no-memory",
]


class _Proc:
    pid = 4242

    def __init__(self):
        self.stdout = None


class _Launcher:
    """Record the argv the real spawn branch hands to the opener."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        return _Proc(), None


def _thin_path(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(
        "essay_writer.setup.shutil.which",
        lambda _name: None,
    )


def _home_with_binary(monkeypatch, tmp_path: Path, rel: str) -> Path:
    home = tmp_path / "home"
    binary = home.joinpath(*rel.split("/"))
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(0o755)
    monkeypatch.setattr("essay_writer.setup.Path.home", lambda: home)
    return binary


def test_cursor_cli_binary_finds_home_when_path_thin(monkeypatch, tmp_path):
    _thin_path(monkeypatch)
    agent = _home_with_binary(monkeypatch, tmp_path, ".local/bin/agent")
    assert cursor_cli_binary() == str(agent)


def test_grokbuild_binary_finds_home_when_path_thin(monkeypatch, tmp_path):
    _thin_path(monkeypatch)
    grok = _home_with_binary(monkeypatch, tmp_path, ".local/bin/grok")
    assert grokbuild_binary() == str(grok)


def test_spawn_grok_uses_resolved_home_binary(monkeypatch, tmp_path):
    _thin_path(monkeypatch)
    grok = _home_with_binary(monkeypatch, tmp_path, ".grok/bin/grok")
    launch = _Launcher()
    started = spawn_grok(_VALID_GROK, launch=launch)
    assert started["started"] is True
    assert started["pid"] == 4242
    assert started["stdout"] is None
    assert launch.calls == [[str(grok), *_VALID_GROK[1:]]]


def test_spawn_missing_only_when_no_candidate(monkeypatch, tmp_path):
    _thin_path(monkeypatch)
    home = tmp_path / "empty-home"
    home.mkdir()
    monkeypatch.setattr("essay_writer.setup.Path.home", lambda: home)
    launch = _Launcher()
    missing_grok = spawn_grok(_VALID_GROK, launch=launch)
    assert missing_grok["started"] is False
    assert missing_grok["reason"] == "grok-cli-missing"
    assert launch.calls == []


def test_spawn_runs_in_pytest_without_an_env_branch(monkeypatch):
    """The real branch runs here. No PYTEST_CURRENT_TEST short-circuit exists."""
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: "/bin/grok")
    grok_launch = _Launcher()
    grok = spawn_grok(_VALID_GROK, launch=grok_launch)
    assert grok["started"] is True
    assert grok_launch.calls == [["/bin/grok", *_VALID_GROK[1:]]]


def test_spawn_refuses_remote_cloud_and_disallowed_shapes_before_binary(monkeypatch):
    launch = _Launcher()
    for command in (
        ["grok", "--cloud"],
        ["grok", "--remote"],
        ["cloud", *_VALID_GROK[1:]],
        ["agent", "--model", "grok-4.7-high", "--no-memory"],
        ["grok", "--worktree", *_VALID_GROK[1:]],
        _VALID_GROK[:-1],
    ):
        refused_grok = spawn_grok(command, launch=launch)
        assert refused_grok["started"] is False
        assert refused_grok["reason"] == "not-grok-build"
    assert launch.calls == []


def test_spawn_launch_oserror_is_a_missing_tool(monkeypatch):
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: "/bin/grok")

    def no_terminal(_argv):
        raise OSError("openpty: out of pty devices")

    missing_grok = spawn_grok(_VALID_GROK, launch=no_terminal)
    assert missing_grok["reason"] == "grok-cli-missing"


def test_spawn_helpers_use_setup_resolvers_and_real_opener():
    import inspect

    grok_src = inspect.getsource(spawn_grok)
    assert "grokbuild_binary" in grok_src
    assert "shutil.which" not in grok_src
    assert "open_mid_child" in grok_src
