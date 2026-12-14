"""Regression tests for gate-failure diagnostics, Antigravity speed rules, and test isolation."""

from __future__ import annotations

import os
import re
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

from essay_writer.brief.brief_checks import invented_simulation
from essay_writer.install import first_run_mac
from essay_writer.install.antigravity_plugin import render_plugin_rules, render_plugin_skill
from essay_writer.research.research import essay_research_summary
from essay_writer.server import HANDLERS
from essay_writer.word.gates import failed_gate_summaries
from essay_writer.workspace import paths as essay_paths

REPO = Path(__file__).resolve().parents[1]
JARGON = re.compile(
    r"\b(?:doors?|packs?|shelf|seats?|spine|canon|minted?|house|EQR)\b", re.IGNORECASE
)


def _setup_ready_sequence(workspace: Path) -> str:
    write_upload(workspace)
    folder = workspace / "Essay-writer" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nQuestion: {TOPIC}\n",
        encoding="utf-8",
    )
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


def test_failed_gate_summaries_sanitizes_jargon_and_filters_failed() -> None:
    report = {
        "gates": [
            {
                "gate": 1,
                "name": "brief",
                "passed": True,
                "reason": "A non-empty brief is on the module.",
            },
            {"gate": 2, "name": "module", "passed": False, "reason": "The pack is missing."},
            {"gate": 6, "name": "review", "passed": False, "reason": "EQR is not recorded yet."},
        ]
    }

    summaries = failed_gate_summaries(report)

    assert len(summaries) == 2
    assert summaries[0]["number"] == 2
    assert summaries[0]["name"] == "module"
    assert summaries[1]["number"] == 6
    assert summaries[1]["name"] == "review"
    for item in summaries:
        assert set(item) == {"number", "name", "reason"}
        assert not JARGON.search(item["reason"]), item


def test_essay_draft_validate_attaches_advisory_failed_gates_without_blocking(
    workspace: Path,
) -> None:
    seq = _setup_ready_sequence(workspace)
    draft = marker_pack()
    draft.pop("essay_id", None)

    result = HANDLERS["essay_draft_validate"](seq, draft, "preview")

    assert result["ok"] is True
    assert result["passed"] is True
    assert "failed_gates" in result
    failed = result["failed_gates"]
    assert any(item["number"] == 2 and item["name"] == "module" for item in failed)
    for item in failed:
        assert not JARGON.search(item["reason"]), item

    # When essay_id is present and all gates pass, failed_gates is omitted.
    complete = marker_pack()
    complete["essay_id"] = seq
    clean = HANDLERS["essay_draft_validate"](seq, complete, "preview")
    assert clean["ok"] is True
    assert "failed_gates" not in clean


def test_stage6_render_word_gate_refusal_surfaces_failed_gates_without_jargon(
    workspace: Path,
) -> None:
    seq = _setup_ready_sequence(workspace)
    draft = marker_pack()
    draft.pop("essay_id", None)

    result = HANDLERS["essay_draft_render_word"](seq, draft, "preview", stage="6")

    assert result["ok"] is False
    assert result["refused"] == "gates"
    assert result["reason"].startswith("Mechanical gates 1–11 did not pass. Word was not written.")
    assert "failed_gates" in result
    assert any(item["number"] == 2 and item["name"] == "module" for item in result["failed_gates"])
    assert "gate 2 (module):" in result["reason"]
    assert not JARGON.search(result["reason"]), result["reason"]


def test_stage6_render_word_caps_reason_summary_at_four_gates(workspace: Path) -> None:
    seq = open_sequence()
    draft = {
        "title": "   ",
        "assessment": "Unknown format",
        "conclusion": "noted",
        "sections": [{"heading": "Intro", "body": ""}],
        "sources": [],
    }

    result = HANDLERS["essay_draft_render_word"](seq, draft, "preview", stage="6")

    assert result["ok"] is False
    assert result["refused"] == "gates"
    assert len(result["failed_gates"]) >= 5
    prefix = "Mechanical gates 1–11 did not pass. Word was not written."
    assert result["reason"].startswith(prefix)
    summary_tail = result["reason"].removeprefix(prefix).strip()
    assert summary_tail.count("; ") == 3
    assert not JARGON.search(result["reason"]), result["reason"]


def test_non_workspace_test_isolates_home_and_path_home(tmp_path: Path, monkeypatch) -> None:
    assert list(tmp_path.iterdir()) == []

    isolated_home = Path.home()
    assert isolated_home == Path(os.environ["HOME"])
    assert isolated_home.is_dir()
    assert isolated_home != tmp_path
    assert not isolated_home.is_relative_to(tmp_path)
    assert essay_paths.Path.home() == isolated_home
    assert essay_paths.local_setup_record() == isolated_home / ".essay-writer" / "setup.json"

    monkeypatch.setattr("essay_writer.install.host_env.on_mac", lambda: True)
    assert first_run_mac.recommended_mac_handoff_dir() == (
        isolated_home / "Documents" / first_run_mac.RECOMMENDED_MAC_HANDOFF_NAME
    )

    env_home = tmp_path / "env-home"
    env_home.mkdir()
    monkeypatch.setenv("HOME", str(env_home))
    assert Path.home() == env_home

    monkeypatch.delenv("HOME", raising=False)
    assert Path.home() == isolated_home

    custom = tmp_path / "override-home"
    custom.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: custom))
    assert Path.home() == custom


def test_antigravity_rules_and_docs_match_stage6_flash_batching_and_scope() -> None:
    rules = render_plugin_rules(vnext=False)
    skill = render_plugin_skill(vnext=False)

    for text in (rules, skill):
        lowered = text.casefold()
        assert "stage 6" in lowered and "stage 9" in lowered
        assert 'model="flash"' in lowered
        assert 'model="inherit"' in lowered
        assert "essay_files" in text
        assert "essay_gates" in text
        assert "essay_health" in text
        assert "essay_projects" in text
        assert 'essay_voice_profile(action="read")' in text
        assert "essay_copy_open" not in text
        assert "essay_stage(read)" not in text
        assert "essay_research_full" in text
        assert "essay_draft_validate" in text
        assert "failed_gates" in text
        assert "previewfingerprint" in lowered
        assert "cardaction" in lowered
        assert '"essay_id"' in text or "essay_id" in text

    setup_doc = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    security_doc = (REPO / "SECURITY.md").read_text(encoding="utf-8")
    arch_doc = (REPO / "ARCHITECTURE.md").read_text(encoding="utf-8")

    for doc in (security_doc, arch_doc):
        lowered = doc.casefold()
        assert "essay, report, or reflective diary" in lowered
        assert "never coding or unrelated chats" in lowered

    for doc in (setup_doc, arch_doc):
        lowered = doc.casefold()
        assert "stage 6" in lowered and "stage 9" in lowered
        assert "flash" in lowered
        assert "inherit" in lowered


def test_antigravity_orchestration_parity_across_skill_setup_and_architecture() -> None:
    rules = render_plugin_rules(vnext=False)
    skill = render_plugin_skill(vnext=False)
    setup_doc = (REPO / "docs" / "antigravity-setup.md").read_text(encoding="utf-8")
    arch_doc = (REPO / "ARCHITECTURE.md").read_text(encoding="utf-8")

    for name, content in (
        ("rules", rules),
        ("skill", skill),
        ("docs/antigravity-setup.md", setup_doc),
        ("ARCHITECTURE.md", arch_doc),
    ):
        lowered = content.casefold()
        for codename in ("hydrogen", "neon", "grok-4.7"):
            assert codename not in lowered, (name, codename)
        assert "run_workflow" in content, name
        assert "flash_lite" in content, name
        assert "flash" in lowered, name
        assert "inherit" in lowered, name
        assert "swarm" in lowered, name
        assert 'swarm(action="models")' in content, name
        assert "invoke_subagent" in content, name
        assert "student-outline.md" in content, name
        assert "stage 4a" in lowered and "stage 4b" in lowered, name
        assert "stage 5" in lowered and "stage 8" in lowered, name
        assert "stage 6" in lowered and "stage 9" in lowered, name
        assert "single-writer" in lowered or "single main writer" in lowered, name
        assert "isolated" in lowered, name
        assert "inside a fresh stage 9" in lowered, name
        assert "own clean board" in lowered or "own brand-new board" in lowered, name
        assert "hardcode" in lowered or "hardcoded" in lowered, name

    setup_lower = setup_doc.casefold()
    assert "argumentative tension" in setup_lower
    assert "never by word count" in setup_lower
    assert "advocate" in setup_lower
    assert "challenger" in setup_lower
    assert "brief-auditor" in setup_lower
    assert "claim-auditor" in setup_lower
    assert "craft-spotter" in setup_lower
    assert "rubric-marker" in setup_lower
    assert "cross-model" in setup_lower
    assert "kill" in setup_lower


def test_invented_simulation_docstring_matches_behavior() -> None:
    doc = (invented_simulation.__doc__ or "").casefold()
    assert "[]" in doc
    assert "does not name simulation events" in doc
    assert "brief or gathered" in doc
