"""Stage commands always use Grok Build and end with --no-memory."""

from essay_writer.stages.stage_launch import (
    REMOTE_CLOUD_BANNED,
    remote_cloud_argv,
    spawn_grok,
    stage_launch,
    valid_grok_argv,
)
from essay_writer.stages.stage_llm import stage_settings

_UNIFIED = "grok 2.4.1 [unified]"
_REPORTED = "grok 2.0.9 (a43f92cc35ed, public 1.0.100) [unified]"
_OLDER = (
    "grok 2.0.0",
    "grok 2.4.1 (unified)",
    "grok 1.9.0 [unified]",
    "agent 2.0.0 [unified]",
    "grok 20.0.0 [unified]",
    "",
)


def _forbid(_argv: list[str]) -> tuple[object, object]:
    raise AssertionError("the program started")


def test_stage_commands_always_use_grok_build_with_no_memory():
    """Every stage command is grok --model ... --effort ... --rules ... --no-memory."""
    item = stage_settings("annotated-bibliography")
    for line in (None, _UNIFIED, _REPORTED, *_OLDER):
        build = stage_launch("annotated-bibliography", version_line=line)["command"]
        assert build[:6] == [
            "grok",
            "--model",
            item["model"],
            "--effort",
            item["reasoning"],
            "--rules",
        ]
        assert len(build) == 8
        assert item["rules"] in build[6]
        assert build[-1] == "--no-memory"
        assert valid_grok_argv(build) is True


def test_disallowed_shapes_and_cloud_flags_are_refused():
    """Missing --no-memory, cloud/agent, --worktree, and remote flags are refused."""
    build = stage_launch("6")["command"]
    assert build[-1] == "--no-memory"
    assert remote_cloud_argv(build) is False

    bad_commands = [
        build[:-1],
        ["cloud", *build[1:]],
        ["agent", *build[1:]],
        ["agent", "--model", "grok-4.7-high", "--no-memory"],
        ["grok", "--worktree", *build[1:]],
        [*build[:-1], "--worktree", "--no-memory"],
        ["grok", "--remote", *build[1:]],
        ["grok", "--cloud-agent=true", *build[1:]],
        ["grok", "--model", "grok-4.7", "--effort", "high", "--no-memory"],
    ]
    for command in bad_commands:
        assert valid_grok_argv(command) is False, command
        refused = spawn_grok(command, launch=_forbid)
        assert refused["started"] is False
        assert refused["reason"] == "not-grok-build"
        assert refused["command"] == command
    assert REMOTE_CLOUD_BANNED == "remote-cloud-banned"


def test_live_probe_no_longer_drops_no_memory(monkeypatch):
    """The command keeps --no-memory regardless of probed version lines."""
    monkeypatch.setattr("essay_writer.install.setup.grokbuild_binary", lambda: "/bin/grok")
    for line in ("grok 2.0.0", _REPORTED):
        monkeypatch.setattr(
            "essay_writer.install.setup.grokbuild_version", lambda _binary, line=line: line
        )
        command = stage_launch("annotated-bibliography")["command"]
        assert command[0] == "grok"
        assert command[-1] == "--no-memory"
