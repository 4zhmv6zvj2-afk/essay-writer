"""Regression tests for brief simulation checks and workspace HOME isolation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    marker_pack,
    open_sequence,
    source,
    write_upload,
)

from essay_writer.brief.brief_checks import invented_simulation, simulation_in_brief
from essay_writer.install import first_run_mac
from essay_writer.install import setup as essay_setup
from essay_writer.research.research import essay_research_summary
from essay_writer.server import HANDLERS
from essay_writer.workspace import paths as essay_paths


def _ready_sequence(workspace: Path, brief: str) -> str:
    write_upload(workspace)
    folder = workspace / "Essay-writer" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    saved = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert saved["stored"] is True
    return seq


def test_invented_simulation_allows_normal_simulation_prose_without_brief_cue() -> None:
    brief = "Genre: report\nQuestion: How do hydrological drought models perform?\n"
    sections = [
        {
            "heading": "Analysis",
            "body": (
                "Hydrological drought simulation relies on calibrated runoff parameters "
                "across multi-year catchment records."
            ),
        }
    ]
    assert simulation_in_brief(brief) is False
    assert invented_simulation(sections, brief, []) == []


def test_essay_draft_validate_allows_simulation_prose_without_brief_cue(
    workspace: Path,
) -> None:
    brief = "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n"
    seq = _ready_sequence(workspace, brief)
    body = marker_pack()
    body["sections"] = list(body["sections"])
    body["sections"][0] = {
        "heading": "Introduction",
        "body": (
            "Hydrological drought simulation shows how narrow straits constrain supply "
            "during low-flow seasons [@S1]."
        ),
    }

    result = HANDLERS["essay_draft_validate"](seq, body, "preview")

    assert result["ok"] is True
    assert result.get("refused") != "not-in-sources"
    assert result["simulation_events"]["noticed"] is False
    assert "not-in-sources" not in [item["code"] for item in result["blockers"]]


def test_brief_naming_simulation_events_still_rejects_ungrounded_simulation(
    workspace: Path,
) -> None:
    brief = (
        "Genre: report\n"
        "Question: How do chokepoints constrain the corridor?\n"
        "The module names simulation events.\n"
    )
    sections = [
        {
            "heading": "Introduction",
            "body": "The simulation closed the strait for nine whole days (Smith, 2020).",
        }
    ]
    issues = invented_simulation(sections, brief, [])
    assert len(issues) == 1
    assert issues[0]["code"] == "not-in-sources"
    assert "The brief names simulation events" in str(issues[0]["reason"])

    seq = _ready_sequence(workspace, brief)
    body = marker_pack(simulation_acknowledged=True)
    body["sections"] = list(body["sections"])
    body["sections"][0] = sections[0]

    result = HANDLERS["essay_draft_validate"](seq, body, "preview")

    assert result["ok"] is False
    assert result["refused"] == "not-in-sources"


def test_workspace_isolates_home_and_friend_mac_home(workspace: Path, monkeypatch) -> None:
    assert os.environ.get("HOME") == str(workspace)
    assert Path.home() == workspace
    assert essay_paths.Path.home() == workspace
    assert first_run_mac.Path.home() == workspace
    assert essay_paths.local_setup_record() == workspace / ".essay-writer" / "setup.json"

    if sys.platform == "darwin":
        assert first_run_mac.friend_mac_home() == workspace
        assert first_run_mac.recommended_mac_handoff_dir() == (
            workspace / "Documents" / first_run_mac.RECOMMENDED_MAC_HANDOFF_NAME
        )

    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    assert first_run_mac.friend_mac_home() == workspace
    assert first_run_mac.recommended_mac_handoff_dir() == (
        workspace / "Documents" / first_run_mac.RECOMMENDED_MAC_HANDOFF_NAME
    )


def test_workspace_keeps_downstream_path_home_monkeypatch_working(
    workspace: Path, tmp_path: Path, monkeypatch
) -> None:
    custom_home = tmp_path / "custom-home"
    custom_home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: custom_home)

    assert Path.home() == custom_home
    assert essay_paths.Path.home() == custom_home
    assert essay_setup.Path.home() == custom_home
    assert first_run_mac.Path.home() == custom_home
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    assert first_run_mac.friend_mac_home() == custom_home
