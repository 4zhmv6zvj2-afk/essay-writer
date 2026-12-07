"""Stage launch and status. Stable ids: AC1, AC2, AC3, AC4, AC5.

Stage 4a research starts the Cursor CLI. The front office does not run
that research. Status stays plain English and does not skip Confirm.
"""

import pytest
from helpers import ESSAY, open_sequence, picked, stage_command

from essay_writer.build_status import (
    _BANNED,
    HEARTBEAT_SECONDS,
    due_lines,
    heartbeat_sentence,
    milestone_sentence,
    note_milestone,
    reset_status,
    start_sentence,
)
from essay_writer.search import essay_dig
from essay_writer.server import HANDLERS, REVIEW_HANDLERS
from essay_writer.setup import SHELL_GROK_BUILD
from essay_writer.shells import cursor_shell, front_office, front_office_call
from essay_writer.specialists import researcher
from essay_writer.stage_command import stage_launch
from essay_writer.stage_list import advances_without_confirm, stage_uses_confirm_card
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_run import essay_stage
from essay_writer.stage_start import (
    REMOTE_CLOUD_BANNED,
    cursor_stage_launch,
    spawn_agent,
    stage_host_launch,
    start_4a_research,
)
from essay_writer.stage_state import load_pointer

QUESTION = "How should Inditex manage its supply chain?"
LOOK = (
    "No mark scheme is on this module.\n"
    "Format: report.\n"
    f"Question: {QUESTION}\n"
    "This report asks how Inditex should manage its supply chain."
)


@pytest.fixture(autouse=True)
def _clear_status():
    reset_status()
    yield
    reset_status()


def _plain(line: str) -> None:
    assert _BANNED.search(line) is None
    folded = line.casefold()
    for word in ("cli", "path", "review", "agent", "dig", "door", "watch"):
        assert word not in folded
    assert "http" not in folded
    assert "/" not in line


def _save_through(seq: str, look: str, stages: tuple[str, ...]) -> None:
    for stage in stages:
        draft = essay_stage(
            seq, stage, "preview", f"{look} This sentence belongs to stage {stage}."
        )
        assert draft["ok"] is True, draft
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["ok"] is True, saved


class _Proc:
    pid = 4242
    stdout = None


def _unavailable_spawn(command):
    """A failed start with no spoken reason. The process never opened."""
    return {"started": False, "reason": "", "command": list(command)}


_REMOTE_COMMANDS = (
    ["cloud-agent"],
    ["cloud-agent", "--model", "grok-4.7-high"],
    ["agent", "--cloud"],
    ["agent", "--remote"],
    ["agent", "--cloud-agent"],
    ["agent", "https://cursor.com/agents/bc-1"],
    ["agent", "--model", "grok-4.7-high", "https://cursor.com/agents/bc-1"],
)


def test_ac1_stage_4a_launches_cursor_cli_not_the_front_office(workspace, monkeypatch):
    """Local agent only. Remote and cloud agents are refused."""
    seen: list[list[str]] = []

    def fake_spawn(command):
        seen.append(list(command))
        return {"started": True, "reason": "", "pid": 7, "command": list(command)}

    monkeypatch.setattr("essay_writer.stage_start.spawn_agent", fake_spawn)
    seq = open_sequence()
    look = "The task is a short report."
    _save_through(seq, look, ("1", "2", "3"))
    assert seen == []
    draft = essay_stage(seq, "annotated-bibliography", "preview", look)
    assert draft["ok"] is True, draft
    research = draft["mid_office_launch"]["research"]
    cursor_4a = stage_command(["agent", "--model", "grok-4.7-high"], "cursor")
    assert research["runner"] == "cursor-cli"
    assert research["command"] == cursor_4a
    assert research["command"] == cursor_stage_launch("annotated-bibliography")["command"]
    assert research["command"] == stage_host_launch("annotated-bibliography")["command"]
    assert research["command"][0] == "agent"
    assert "url" not in research
    assert "http" not in " ".join(research["command"])
    assert "cursor.com" not in " ".join(research["command"])
    launch_command = draft["mid_office_launch"]["command"]
    assert launch_command == cursor_4a
    assert "url" not in draft["mid_office_launch"]
    assert "cursor.com/agents" not in " ".join(launch_command)
    assert research["heartbeat_seconds"] == HEARTBEAT_SECONDS
    assert seen == [cursor_4a]
    assert draft["card"]["kind"] == "confirm"
    spoken = front_office_call(
        "essay.stage",
        {"essay_id": seq, "stage": "annotated-bibliography", "step": "preview", "look": look},
    )
    assert spoken["ok"] is True, spoken
    assert "mid_office_launch" not in spoken
    assert spoken["card"]["kind"] == "confirm"
    for command in _REMOTE_COMMANDS:
        refused = spawn_agent(command)
        assert refused["started"] is False
        assert refused["reason"] == REMOTE_CLOUD_BANNED
    kept = start_4a_research(
        seq,
        launch={
            "command": ["agent", "--cloud", "https://cursor.com/agents/bc-1"],
            "settings": stage_settings("annotated-bibliography"),
        },
    )
    assert kept["command"] == cursor_4a
    assert kept["reason"] != REMOTE_CLOUD_BANNED
    assert "url" not in kept
    assert "cursor.com" not in " ".join(kept["command"])

    monkeypatch.setattr("essay_writer.stage_start.spawn_agent", spawn_agent)
    monkeypatch.setattr("essay_writer.setup.cursor_cli_binary", lambda: None)
    missing = spawn_agent(["agent", "--model", "grok-4.7-high"])
    assert missing["started"] is False
    assert missing["reason"] == "agent-cli-missing"

    monkeypatch.setattr("essay_writer.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    host = stage_host_launch("annotated-bibliography")
    assert host["command"][0] == "grok"
    monkeypatch.setattr("essay_writer.stage_command.spawn_grok", _unavailable_spawn)
    switched = start_4a_research(seq)
    assert switched["command"][0] == "grok"
    assert switched["command"] == host["command"]
    assert switched["runner"] == "grok-build"
    assert switched["started"] is False
    assert switched["status"] == []
    assert switched["settings"] == stage_settings("annotated-bibliography")

    launched: list[list[str]] = []

    def fake_launch(argv):
        launched.append(list(argv))
        return _Proc(), None

    monkeypatch.setattr("essay_writer.setup.cursor_cli_binary", lambda: "/bin/agent")
    started = spawn_agent(["agent", "--model", "grok-4.7-high"], launch=fake_launch)
    assert started["started"] is True
    assert started["pid"] == 4242
    assert launched == [["/bin/agent", "--model", "grok-4.7-high"]]
    for command in _REMOTE_COMMANDS:
        refused = spawn_agent(command, launch=fake_launch)
        assert refused["started"] is False
        assert refused["reason"] == REMOTE_CLOUD_BANNED
    assert launched == [["/bin/agent", "--model", "grok-4.7-high"]]


def test_ac2_essay_dig_stays_the_shared_handler(workspace, monkeypatch):
    """The look-up door stays one HANDLERS entry. The 4a chat path does not run it."""
    assert HANDLERS["essay.search"] is essay_dig
    assert researcher.essay_dig is essay_dig
    assert cursor_shell()["handlers"] is HANDLERS
    assert front_office()["handlers"] is HANDLERS
    assert "essay.search" not in REVIEW_HANDLERS
    calls = {"n": 0}
    original = HANDLERS["essay.search"]

    def wrapped(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setitem(HANDLERS, "essay.search", wrapped)
    seq = open_sequence()
    look = "The task is a short report."
    _save_through(seq, look, ("1", "2", "3"))
    draft = front_office_call(
        "essay.stage",
        {"essay_id": seq, "stage": "annotated-bibliography", "step": "preview", "look": look},
    )
    assert draft["ok"] is True, draft
    assert calls["n"] == 0
    monkeypatch.setattr("essay_writer.stage_start.spawn_agent", _unavailable_spawn)
    start_4a_research(seq)
    assert calls["n"] == 0


def test_ac3_same_run_posts_start_milestone_and_heartbeat(workspace, monkeypatch):
    """Start, a real milestone, and the five-minute line. No watch card."""

    def _started(command):
        return {"started": True, "reason": "", "pid": 11, "command": list(command)}

    monkeypatch.setattr("essay_writer.stage_start.spawn_agent", _started)
    clock = {"t": 0.0}
    monkeypatch.setattr("essay_writer.build_status._now", lambda: clock["t"])
    seq = open_sequence()
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(f"Format: report\nQuestion: {QUESTION}\n", encoding="utf-8")
    run = start_4a_research(seq)
    assert HEARTBEAT_SECONDS == 300
    assert run["heartbeat_seconds"] == 300
    assert run["status"] == [start_sentence("gathering", "your report")]
    for line in run["status"]:
        _plain(line)
    assert "your report" in run["status"][0]
    assert run.get("kind") != "watch"
    assert "url" not in run
    assert "watch" not in run
    gathered = note_milestone(seq, "sources")
    assert gathered == [milestone_sentence("sources", "your report")]
    assert start_sentence("gathering", "your report") not in gathered
    for line in gathered:
        _plain(line)
    annotated = note_milestone(seq, "annotation", activity="annotating")
    assert annotated == [milestone_sentence("annotation", "your report")]
    assert "annotated the sources" in annotated[0]
    _plain(annotated[0])
    clock["t"] = HEARTBEAT_SECONDS - 1
    assert due_lines(seq) == []
    clock["t"] = HEARTBEAT_SECONDS
    beat = due_lines(seq)
    assert beat == [heartbeat_sentence("annotating", "your report")]
    assert "still working" in beat[0]
    _plain(beat[0])
    assert run["runner"] == "cursor-cli"


def test_ac4_status_does_not_skip_basics_or_confirm(workspace, monkeypatch):
    """Status lines do not clear Basics or the assignment Confirm gate."""
    calls: list[list[str]] = []

    def fake_spawn(command):
        calls.append(list(command))
        return {"started": True, "reason": "", "pid": 11, "command": list(command)}

    monkeypatch.setattr("essay_writer.stage_start.spawn_agent", fake_spawn)
    seq = open_sequence()
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(f"Format: report\nQuestion: {QUESTION}\n", encoding="utf-8")
    _save_through(seq, LOOK, ("1", "2", "3"))
    assert calls == []
    assert advances_without_confirm("annotated-bibliography") is None
    assert stage_uses_confirm_card("annotated-bibliography") is True
    seeded = front_office_call(
        "essay.stage",
        {"essay_id": seq, "stage": "annotated-bibliography", "step": "preview", "look": "hello"},
    )
    assert seeded["ok"] is True, seeded
    assert seeded.get("basics_seeded") is True
    assert seeded.get("stored") is not True
    assert seeded["status"] == [start_sentence("gathering", "your report")]
    for line in seeded["status"]:
        _plain(line)
    cursor_4a = stage_command(["agent", "--model", "grok-4.7-high"], "cursor")
    assert calls == [cursor_4a]
    assert load_pointer(seq)["current"] == "annotated-bibliography"
    draft = front_office_call(
        "essay.stage",
        {"essay_id": seq, "stage": "annotated-bibliography", "step": "preview", "look": LOOK},
    )
    assert draft["ok"] is True, draft
    assert draft["stored"] is False
    assert draft["card"]["kind"] == "confirm"
    assert draft["card"]["actions"][0]["label"] == "Confirm"
    assert draft["basics_pass"][2] == f"Question: {QUESTION}"
    assert "mid_office_launch" not in draft
    assert draft.get("kind") != "watch"
    assert len(calls) == 2 and all(entry == cursor_4a for entry in calls)
    assert "annotated-bibliography" not in load_pointer(seq)["saved"]
    typed = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "annotated-bibliography",
            "step": "save",
            "look": LOOK,
            "cardAction": "yes",
            "previewFingerprint": draft["digest"],
        },
    )
    assert typed["ok"] is False
    assert typed["refused"] == "confirm-card"
    assert typed.get("stored") is not True
    assert "status" not in typed
    assert load_pointer(seq)["saved"] == ["1", "2", "3"]
    held = front_office_call(
        "essay.stage",
        {
            "essay_id": seq,
            "stage": "annotated-bibliography",
            "step": "save",
            "look": LOOK,
            **picked(draft),
        },
    )
    assert held["ok"] is False
    assert held.get("advanced") is False
    assert held.get("stored") is not True
    assert load_pointer(seq)["current"] == "annotated-bibliography"
    assert len(calls) == 2 and all(entry == cursor_4a for entry in calls)


def test_ac5_build_covered_shared_handlers_and_stage_settings(monkeypatch):
    """Cursor and Grok Build share HANDLERS and the stage 4a settings row."""
    item = stage_settings("annotated-bibliography")
    cursor = cursor_stage_launch("annotated-bibliography")
    grok = stage_launch("annotated-bibliography")
    assert cursor["settings"] == item
    assert grok["settings"] == item
    assert cursor["settings"]["rules"] == grok["settings"]["rules"]
    assert cursor["settings"]["model"] == grok["settings"]["model"] == "grok-4.7"
    assert cursor["settings"]["reasoning"] == grok["settings"]["reasoning"] == "high"
    assert stage_host_launch("annotated-bibliography")["settings"] == item
    assert stage_host_launch("annotated-bibliography")["command"] == cursor["command"]
    monkeypatch.setattr("essay_writer.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    hosted = stage_host_launch("annotated-bibliography")
    assert hosted["command"][0] == "grok"
    assert hosted["settings"] == item
    assert cursor_stage_launch("annotated-bibliography")["settings"] == item
    assert front_office()["handlers"] is HANDLERS
    assert cursor_shell()["handlers"] is HANDLERS
    assert HANDLERS["essay.search"] is essay_dig
