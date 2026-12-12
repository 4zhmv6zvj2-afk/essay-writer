"""Single Grok Build launch uses grok --model, --effort, --rules, and --no-memory."""

import json

import pytest
from helpers import open_sequence

from essay_writer.install.host_env import RESIDUALS
from essay_writer.install.setup import SHELL_GROK_BUILD
from essay_writer.server import main as server_main
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import STAGE_KEYS, stage_settings
from essay_writer.stages.stage_run import essay_stage


def test_launch_puts_model_effort_rules_and_no_memory_on_grok_command():
    for stage in STAGE_KEYS:
        item = stage_settings(stage)
        launch = stage_launch(stage)
        assert launch["source"] == "essay_writer.stages.stage_llm.stage_settings"
        assert launch["settings"] == item
        command = launch["command"]
        assert command[0] == "grok"
        assert command[command.index("--model") + 1] == item["model"] == "grok-4.7"
        assert command[command.index("--effort") + 1] == item["reasoning"]
        assert "--rules" in command
        assert command[-1] == "--no-memory"
        assert len(command) == 8
        assert launch["context_residual_id"] == "context-flag"
        assert launch["context_residual"] == RESIDUALS["context-flag"]
        assert item["fast"] is False


def test_effort_flags_match_the_stage_locks():
    effort = {}
    for stage in STAGE_KEYS:
        command = stage_launch(stage)["command"]
        effort[stage] = command[command.index("--effort") + 1]
    assert effort["critical-review"] == "high"
    assert effort["5"] == "high"
    assert effort["8"] == "high"
    assert effort["eqr"] == "xhigh"
    assert {stage for stage, level in effort.items() if level == "xhigh"} == {"eqr"}
    assert {stage for stage, level in effort.items() if level == "high"} == {
        "critical-review",
        "5",
        "8",
    }
    assert {stage for stage, level in effort.items() if level == "medium"} == {
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "6",
        "7",
        "9",
        "10",
    }


def test_launch_refuses_fast(monkeypatch):
    def fast_on(stage, genre=None):
        item = dict(stage_settings(stage, genre))
        item["fast"] = True
        return item

    monkeypatch.setattr("essay_writer.stages.stage_launch.stage_settings", fast_on)
    with pytest.raises(RuntimeError, match="fast"):
        stage_launch("1")


def test_stage_launch_cli_prints_the_4b_model_and_drops_cursor_flag(capsys):
    server_main(["--stage-launch", "critical-review"])
    payload = json.loads(capsys.readouterr().out)
    command = payload["command"]
    assert command[0] == "grok"
    assert command[command.index("--model") + 1] == "grok-4.7"
    assert command[command.index("--effort") + 1] == "high"
    assert command[-1] == "--no-memory"
    assert payload["settings"]["context_window"] == 256_000
    assert payload["context_residual_id"] == "context-flag"

    with pytest.raises(SystemExit) as caught:
        server_main(["--stage-launch", "nope"])
    assert caught.value.code == "unknown stage nope"

    with pytest.raises(SystemExit) as removed:
        server_main(["--cursor-stage-launch", "critical-review"])
    assert "usage:" in str(removed.value)


def test_stage_door_always_uses_grok_build_command(workspace, monkeypatch):
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    command = stage_launch("5")["command"]
    assert command[0] == "grok"
    assert command[command.index("--model") + 1] == "grok-4.7"
    assert command[command.index("--effort") + 1] == "high"
    assert command[-1] == "--no-memory"

    seq = open_sequence()
    draft = essay_stage(seq, "1", "preview", "The task asks for a short report.")
    assert draft["ok"] is True, draft
    cmd = draft["mid_office_launch"]["command"]
    assert cmd[0] == "grok"
    assert cmd[cmd.index("--model") + 1] == "grok-4.7"
    assert cmd[cmd.index("--effort") + 1] == "medium"
    assert cmd[-1] == "--no-memory"
