"""Regression tests for brief simulation checks and workspace HOME isolation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from essay_writer.brief.brief_checks import invented_simulation, simulation_in_brief
from essay_writer.install import mac_handoff
from essay_writer.install import setup as essay_setup
from essay_writer.workspace import paths as essay_paths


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


def test_brief_naming_simulation_events_still_rejects_ungrounded_simulation() -> None:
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


def test_workspace_isolates_home_and_friend_mac_home(workspace: Path, monkeypatch) -> None:
    assert os.environ.get("HOME") == str(workspace)
    assert Path.home() == workspace
    assert essay_paths.Path.home() == workspace
    assert mac_handoff.Path.home() == workspace
    assert essay_paths.local_setup_record() == workspace / ".essay-writer" / "setup.json"

    if sys.platform == "darwin":
        assert mac_handoff.friend_mac_home() == workspace
        assert mac_handoff.recommended_mac_handoff_dir() == (
            workspace / "Documents" / mac_handoff.RECOMMENDED_MAC_HANDOFF_NAME
        )

    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    assert mac_handoff.friend_mac_home() == workspace
    assert mac_handoff.recommended_mac_handoff_dir() == (
        workspace / "Documents" / mac_handoff.RECOMMENDED_MAC_HANDOFF_NAME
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
    assert mac_handoff.Path.home() == custom_home
    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    assert mac_handoff.friend_mac_home() == custom_home
