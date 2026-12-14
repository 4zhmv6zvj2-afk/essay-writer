"""Mid-build progress: a start, a finished step, and a line after about 90 seconds."""

import json
from pathlib import Path

import pytest
from helpers import open_sequence

from essay_writer.diagnostics.build_status import (
    HEARTBEAT_SECONDS,
    arm_idle_clock,
    begin_mid_build,
    due_lines,
    heartbeat_sentence,
    launch_status,
    milestone_sentence,
    note_milestone,
    reply_status,
    reset_status,
    saved_pack_status,
    start_sentence,
)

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


def _clock(monkeypatch, clock: dict[str, float]) -> None:
    monkeypatch.setattr("essay_writer.diagnostics.build_status._now", lambda: clock["t"])


def _plain(line: str) -> None:
    folded = line.casefold()
    assert "cli" not in folded
    assert "cursor" not in folded
    assert "grok" not in folded
    assert "path" not in folded
    assert "review" not in folded
    assert "heartbeat" not in folded
    assert "milestone" not in folded
    assert "http" not in folded
    assert "/" not in line
    assert "watch" not in folded


def test_clock_posts_a_start_then_a_line_after_90_seconds(monkeypatch):
    clock = {"t": 0.0}
    _clock(monkeypatch, clock)
    started = begin_mid_build("MOD1004AA-2", "gathering", subject="the Inditex question")
    assert started == [start_sentence("gathering", "the Inditex question")]
    assert "Inditex" in started[0]
    _plain(started[0])

    clock["t"] = HEARTBEAT_SECONDS - 1
    assert due_lines("MOD1004AA-2") == []
    clock["t"] = HEARTBEAT_SECONDS
    beat = due_lines("MOD1004AA-2")
    assert beat == [heartbeat_sentence("gathering", "the Inditex question")]
    assert "still working on the Inditex question" in beat[0]
    _plain(beat[0])

    clock["t"] = (HEARTBEAT_SECONDS * 2) - 1
    assert due_lines("MOD1004AA-2") == []
    clock["t"] = HEARTBEAT_SECONDS * 2
    assert due_lines("MOD1004AA-2") == []


def test_a_finished_step_resets_the_90_second_gap(monkeypatch):
    clock = {"t": 0.0}
    _clock(monkeypatch, clock)
    begin_mid_build("MOD1004AA-2", "gathering", subject="the Inditex question")
    clock["t"] = 100
    done = note_finished()
    assert done == [milestone_sentence("annotation", "the Inditex question")]
    assert "annotated the sources for the Inditex question" in done[0]
    _plain(done[0])
    clock["t"] = 100 + HEARTBEAT_SECONDS - 1
    assert due_lines("MOD1004AA-2") == []
    clock["t"] = 100 + HEARTBEAT_SECONDS
    beat = due_lines("MOD1004AA-2")
    assert beat == [heartbeat_sentence("annotating", "the Inditex question")]
    assert "still working on the Inditex question" in beat[0]
    assert "Inditex" in beat[0]


def note_finished():
    from essay_writer.diagnostics.build_status import note_milestone

    return note_milestone("MOD1004AA-2", "annotation", activity="annotating")


def test_jargon_in_the_subject_stays_off_the_sentence():
    hostile = "cursor cli path /tmp/review"
    for line in (
        start_sentence("gathering", hostile),
        milestone_sentence("sources", hostile),
        heartbeat_sentence("drafting", hostile),
    ):
        _plain(line)
        assert line == "I am still working on your assignment." or "your assignment" in line
        assert "tmp" not in line.casefold()


def test_host_and_build_share_the_same_sentences(workspace):
    assert launch_status("annotated-bibliography") == [
        start_sentence("gathering", "your assignment")
    ]
    assert launch_status("critical-review") == [start_sentence("notes", "your assignment")]
    assert launch_status("5") == [start_sentence("drafting", "your assignment")]
    assert launch_status("1") == []

    assert saved_pack_status("MOD1004AA-2") == []
    begin_mid_build("MOD1004AA-2", "gathering", subject="MOD1004AA-2")
    note_milestone("MOD1004AA-2", "sources")
    note_milestone("MOD1004AA-2", "annotation", activity="annotating")
    pack = saved_pack_status("MOD1004AA-2")
    assert start_sentence("gathering", "MOD1004AA-2") not in pack
    assert pack == [
        milestone_sentence("sources", "MOD1004AA-2"),
        milestone_sentence("annotation", "MOD1004AA-2"),
    ]

    reset_status()
    spoken = reply_status(
        "essay_stage",
        {"essay_id": "MOD1004AA-2", "stage": "annotated-bibliography", "step": "preview"},
        {"ok": True, "essay_id": "MOD1004AA-2", "mid_started": True},
    )
    assert spoken == [start_sentence("gathering", "MOD1004AA-2")]
    assert spoken[0].startswith("I have started gathering sources for ")

    ready = reply_status(
        "essay_stage",
        {
            "essay_id": "MOD1004AA-2",
            "stage": "5",
            "step": "save",
            "look": "The first draft answers the question.",
        },
        {"ok": True, "stored": True, "essay_id": "MOD1004AA-2"},
    )
    assert ready == [milestone_sentence("draft", "MOD1004AA-2")]
    assert due_lines("MOD1004AA-2") == []

    reset_status()
    stored_draft = reply_status(
        "essay_stage",
        {
            "essay_id": "MOD1004AA-2",
            "stage": "5",
            "step": "preview",
            "look": "The first draft answers the question.",
        },
        {"ok": True, "stored": True, "essay_id": "MOD1004AA-2", "started": {"stage": "6"}},
    )
    assert stored_draft == [milestone_sentence("draft", "MOD1004AA-2")]
    assert start_sentence("drafting", "MOD1004AA-2") not in stored_draft
    assert "card" not in stored_draft
    assert due_lines("MOD1004AA-2") == []
    assert all(isinstance(line, str) for line in spoken + ready + stored_draft + pack)


def test_idle_clock_thread_is_a_daemon_and_only_arms_once(monkeypatch):
    """The idle loop cannot keep a process alive: it is a daemon and arms once."""
    import essay_writer.diagnostics.build_status as build_status

    made: list[dict] = []

    class _Thread:
        def __init__(self, *, target, name, daemon):
            self.target = target
            made.append({"name": name, "daemon": daemon})

        def start(self):
            made[-1]["started"] = True

    monkeypatch.setattr(build_status, "_clock_started", False)
    monkeypatch.setattr(build_status.threading, "Thread", _Thread)
    assert arm_idle_clock() is True
    assert arm_idle_clock() is False
    assert made == [{"name": "essay-writer-idle", "daemon": True, "started": True}]


def test_idle_clock_explicit_no_start_policy(monkeypatch):
    """A caller can record the clock as handled without leaving a thread behind."""
    import essay_writer.diagnostics.build_status as build_status

    made: list[dict] = []

    def _thread(**kwargs):
        made.append(kwargs)

    monkeypatch.setattr(build_status, "_clock_started", False)
    monkeypatch.setattr(build_status.threading, "Thread", _thread)
    assert arm_idle_clock(start=False) is False
    assert arm_idle_clock() is False
    assert made == []


def test_build_status_load_payload_refuses_index_outside_essay_writer(
    workspace: Path, tmp_path: Path
) -> None:
    import essay_writer.diagnostics.build_status as build_status

    seq1 = open_sequence()
    outside_session = tmp_path / ".build-session.json"
    outside_session.write_text(json.dumps({"pid": 999999, "activity": "x"}), encoding="utf-8")
    index_path = workspace / ".build-sessions.json"
    index_path.write_text(json.dumps({seq1: str(outside_session)}), encoding="utf-8")
    assert build_status._load_payload(seq1) is None
    assert outside_session.is_file()  # must not be unlinked
