"""Regression tests for security audit Low Batch A (CI, supply chain, permissions, paths)."""

from __future__ import annotations

import json
import stat
from pathlib import Path

from helpers import ESSAY, open_sequence

from essay_writer import (
    assignment_gate,
    build_status,
    essay_draft,
    incident,
    known_paths,
    new_version,
    user_place,
)

REPO = Path(__file__).resolve().parents[1]


def test_ci_and_reproduce_workflows_harden_grep_wheel_and_ref_checks() -> None:
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "git ls-files -z" in ci
    assert "xargs -0 -r grep -noE --" in ci
    assert "xargs -0 -r grep -nE --" in ci
    assert "pip install --require-hashes -r requirements-runtime.txt" in ci
    assert "pip install --no-deps dist/*.whl" in ci

    reproduce = (REPO / ".github" / "workflows" / "reproduce.yml").read_text(encoding="utf-8")
    assert "\nenv:\n  GH_TOKEN:" not in reproduce
    assert "Verify the checked-out tag sits on main" in reproduce
    assert "git merge-base --is-ancestor" in reproduce
    assert "'--jq' '.draft'" not in reproduce  # uses --jq '.draft'
    assert "--jq '.draft'" in reproduce

    gates = (REPO / "tools" / "run_gates.py").read_text(encoding="utf-8")
    assert '"--no-build-isolation"' in gates
    assert '"uv", "sync"' not in gates


def test_incident_support_zip_mode_0600_and_sequence_length_cap(tmp_path: Path) -> None:
    dest = tmp_path / "support.zip"
    incident._write_zip(dest, [("a.txt", b"hello")])
    assert dest.is_file()
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600

    long_seq = "MOD1004AA-" + ("9" * 200)
    assert incident._sequence({"essay_id": long_seq}) == ""
    assert incident._kept_sequence(long_seq) == ""
    assert incident._kept_sequence("MOD1004AA-1") == "MOD1004AA-1"


def test_assignment_gate_build_status_known_paths_new_version_and_user_place_confinement(
    workspace: Path, tmp_path: Path
) -> None:
    seq1 = open_sequence()
    open_sequence()

    # 1. assignment_gate._scheme_file ignores symlinks and passes essay_id confinement
    scheme_real = tmp_path / "outside-scheme.txt"
    scheme_real.write_text("secret rubric", encoding="utf-8")
    mod_folder = workspace / "Essay-writer" / ESSAY
    (mod_folder / "mark-scheme.txt").symlink_to(scheme_real)
    assert assignment_gate._scheme_file(seq1) == ""

    # 2. build_status._load_payload refuses index entries pointing outside Essay-writer
    outside_session = tmp_path / ".build-session.json"
    outside_session.write_text(json.dumps({"pid": 999999, "activity": "x"}), encoding="utf-8")
    index_path = workspace / ".build-sessions.json"
    index_path.write_text(json.dumps({seq1: str(outside_session)}), encoding="utf-8")
    assert build_status._load_payload(seq1) is None
    assert outside_session.is_file()  # must not be unlinked

    # 3. known_paths excludes sibling sequence versions/<other> and _gathered_texts skips external files
    seq2_note = workspace / "Essay-writer" / ESSAY / "versions" / "2" / "tracking" / "notes.md"
    seq2_note.parent.mkdir(parents=True, exist_ok=True)
    seq2_note.write_text("sibling secret note", encoding="utf-8")
    assert known_paths.allow_research_path(seq1, str(seq2_note), save=False)["allowed"] is False

    external_doc = tmp_path / "outside.txt"
    external_doc.write_text("outside body", encoding="utf-8")
    assert essay_draft._gathered_texts(seq1, [{"locator": str(external_doc)}]) == {}

    # 4. new_version._file_still_there rejects traversal and symlinks outside workspace
    assert new_version._file_still_there({"path": "../outside.txt"}) is False
    assert new_version._file_still_there({"path": "/etc/passwd"}) is False
    sym_paper = workspace / "uploads" / "sym.pdf"
    sym_paper.parent.mkdir(parents=True, exist_ok=True)
    sym_paper.symlink_to(external_doc)
    assert new_version._file_still_there({"path": "uploads/sym.pdf"}) is False

    # 5. user_place._folder refuses arbitrary host folders, hidden folders, and symlinks
    hidden_ws = workspace / ".hidden-folder"
    hidden_ws.mkdir()
    sym_ws = workspace / "sym-folder"
    sym_ws.symlink_to(workspace / "Essay-writer" / ESSAY)
    assert user_place._folder(str(known_paths.repo_root() / "src")) is None
    assert user_place._folder(str(hidden_ws)) is None
    assert user_place._folder(str(sym_ws)) is None
    assert user_place._folder(str(workspace / "Essay-writer" / ESSAY)) is not None
