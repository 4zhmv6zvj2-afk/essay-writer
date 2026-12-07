"""Stage commands on the unified 2.x build.

Build covered: the Cursor command and the Grok Build command.
"""

from essay_writer.stage_command import spawn_grok, stage_launch
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_start import (
    REMOTE_CLOUD_BANNED,
    cursor_stage_launch,
    remote_cloud_argv,
    spawn_agent,
)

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


def test_unified_stage_commands_end_with_no_memory():
    """A unified 2.x version line puts --no-memory at the end of both commands."""
    item = stage_settings("annotated-bibliography")
    cursor_today = ["agent", "--model", f"{item['model']}-{item['reasoning']}"]
    build_today = stage_launch("annotated-bibliography", version_line="grok 2.0.0")["command"]
    for line in (_UNIFIED, _REPORTED, "grok 2.0.0 [unified]", "Grok 2.3.1 [Unified]"):
        cursor = cursor_stage_launch("annotated-bibliography", version_line=line)["command"]
        build = stage_launch("annotated-bibliography", version_line=line)["command"]
        assert cursor == [*cursor_today, "--no-memory"]
        assert build[:-1] == build_today
        assert cursor[-1] == build[-1] == "--no-memory"


def test_older_stage_commands_stay_exactly_as_they_are():
    """A version line without [unified] is the command this tree already builds."""
    item = stage_settings("annotated-bibliography")
    cursor_today = ["agent", "--model", f"{item['model']}-{item['reasoning']}"]
    build_today = stage_launch("annotated-bibliography", version_line="grok 2.0.0")["command"]
    assert build_today[:6] == [
        "grok",
        "--model",
        item["model"],
        "--effort",
        item["reasoning"],
        "--rules",
    ]
    assert len(build_today) == 7
    assert item["rules"] in build_today[6]
    assert "--no-memory" not in build_today
    for line in _OLDER:
        assert cursor_stage_launch("6", version_line=line)["command"] == [
            "agent",
            "--model",
            f"grok-4.7-{stage_settings('6')['reasoning']}",
        ]
        assert (
            cursor_stage_launch("annotated-bibliography", version_line=line)["command"]
            == cursor_today
        )
        assert stage_launch("annotated-bibliography", version_line=line)["command"] == build_today


def test_cloud_refusal_runs_on_the_longer_command():
    """A cloud flag is still refused after --no-memory makes the command longer."""
    cursor = cursor_stage_launch("6", version_line=_UNIFIED)["command"]
    build = stage_launch("6", version_line=_UNIFIED)["command"]
    assert cursor[-1] == build[-1] == "--no-memory"
    assert remote_cloud_argv(cursor) is False
    assert remote_cloud_argv(build) is False
    longer_cursor = ["agent", "--cloud-agent=true", *cursor[1:]]
    longer_build = ["grok", "--remote", *build[1:]]
    assert longer_cursor[-1] == longer_build[-1] == "--no-memory"
    assert remote_cloud_argv(longer_cursor) is True
    assert remote_cloud_argv(longer_build) is True
    refused_cursor = spawn_agent(longer_cursor, launch=_forbid)
    refused_build = spawn_grok(longer_build, launch=_forbid)
    assert refused_cursor["started"] is False
    assert refused_cursor["reason"] == REMOTE_CLOUD_BANNED
    assert refused_cursor["command"] == longer_cursor
    assert refused_build["started"] is False
    assert refused_build["reason"] == "not-grok-build"
    assert refused_build["command"] == longer_build


def _install_version(monkeypatch, line: str) -> None:
    monkeypatch.setattr("essay_writer.setup.cursor_cli_binary", lambda: "/bin/agent")
    monkeypatch.setattr("essay_writer.setup.grokbuild_binary", lambda: "/bin/grok")
    monkeypatch.setattr("essay_writer.setup.cursor_cli_version", lambda _binary: line)
    monkeypatch.setattr("essay_writer.setup.grokbuild_version", lambda _binary: line)


def test_a_live_probe_follows_the_version_line(monkeypatch):
    """The default stage command reads the installed program's version line."""
    item = stage_settings("annotated-bibliography")
    cursor_today = ["agent", "--model", f"{item['model']}-{item['reasoning']}"]
    build_today = stage_launch("annotated-bibliography", version_line="grok 2.0.0")["command"]
    _install_version(monkeypatch, "grok 2.0.0")
    assert cursor_stage_launch("annotated-bibliography")["command"] == cursor_today
    assert stage_launch("annotated-bibliography")["command"] == build_today
    _install_version(monkeypatch, _REPORTED)
    assert cursor_stage_launch("annotated-bibliography")["command"] == [
        *cursor_today,
        "--no-memory",
    ]
    assert stage_launch("annotated-bibliography")["command"] == [*build_today, "--no-memory"]
