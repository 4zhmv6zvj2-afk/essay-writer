"""Regression tests for Run 2 Medium Batch 3 (M13)."""

from __future__ import annotations

import json

from helpers import ESSAY, open_sequence, write_upload

from essay_writer import projects
from essay_writer.paths import sequence_dir, work_dir
from essay_writer.state import load_state, save_state


def test_m13_cloned_sequence_strips_eqr_validations_word_and_stage7(workspace) -> None:
    write_upload(workspace, name="smith.md")
    seq1 = open_sequence()
    state = load_state(seq1)
    state["eqr"] = {"6": {"verdict": "PASS"}, "9": {"verdict": "PASS"}}
    state["word"] = {"wrote": True, "path": "x"}
    state["validations"] = {"digest-1": {"ok": True}}
    save_state(seq1, state)

    (work_dir(seq1) / "tracking").mkdir(parents=True, exist_ok=True)
    (work_dir(seq1) / "tracking" / "stage7.json").write_text('{"edited": true}\n', encoding="utf-8")
    (work_dir(seq1) / "draft.json").write_text('{"sections": []}\n', encoding="utf-8")

    projects.clone_sequence(ESSAY, 1, 2, reason="test-clone")
    child_state = json.loads((sequence_dir(ESSAY, 2) / "state.json").read_text(encoding="utf-8"))
    assert "eqr" not in child_state
    assert "validations" not in child_state
    assert not (sequence_dir(ESSAY, 2) / "tracking" / "stage7.json").exists()
    assert not (sequence_dir(ESSAY, 2) / "draft.json").exists()
