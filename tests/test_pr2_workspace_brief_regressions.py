"""Regression tests for PR 2 Part B: workspace, handoff, intake, clone, and brief P0 fixes."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from docx import Document
from helpers import open_sequence

from essay_writer.brief import assignment_gate, brief_checks, cover_spec
from essay_writer.workspace import sequence_handoff
from essay_writer.workspace.paths import (
    essay_dir,
    sequence_dir,
    work_dir,
)
from essay_writer.workspace.state import load_state, save_state

MODULE = "WSP2001AA"


def _open_seq(module: str = MODULE) -> str:
    return open_sequence(module)


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for line in paragraphs:
        doc.add_paragraph(line)
    doc.save(str(path))


# ---------------------------------------------------------------------------
# Item 6: extract_marking_table symlink refusal, read-only reads, stale rubric
# ---------------------------------------------------------------------------


def test_extract_marking_table_refuses_symlink_and_read_assignment_is_read_only(
    workspace: Path,
) -> None:
    """P0-6a/6b: read_assignment never writes marking-table.md; extract_marking_table refuses symlinks."""
    brief_text = (
        "Genre: essay\n"
        "Question: Evaluate urban rail investment.\n"
        "# Marking criteria/feedback form\n"
        "| Criterion | 50-59 | 70+ |\n"
        "| Analysis | sound | rigorous and original |\n"
    )
    mod_dir = essay_dir(MODULE)
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "brief.md").write_text(brief_text, encoding="utf-8")
    seq = _open_seq()

    # Read-only read_assignment must NOT create marking-table.md on disk.
    table_path = mod_dir / "marking-table.md"
    seen = assignment_gate.read_assignment(seq)
    assert seen["mark_scheme"] is True
    assert seen["highest_band"] == "70+"
    assert not table_path.exists()

    # Symlinked marking-table.md must never be read or followed.
    outside_secret = workspace / "outside-secret.md"
    outside_secret.write_text("TOP SECRET LEAK 99%", encoding="utf-8")
    table_path.symlink_to(outside_secret)
    extracted = assignment_gate.extract_marking_table(seq)
    assert extracted == ""
    assert "TOP SECRET" not in extracted
    assert table_path.is_symlink()


# ---------------------------------------------------------------------------
# Item 7: sequence_handoff remapped import, export completeness, transactional publish, drafts
# ---------------------------------------------------------------------------


def test_sequence_handoff_exports_rubric_meta_databases_and_remaps_cleanly(
    workspace: Path, tmp_path: Path
) -> None:
    """P0-7: export includes mark scheme, brief-meta, databases; remapped import rewrites all refs; drafts under .handoff-drafts."""
    mod_dir = essay_dir(MODULE)
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "brief.md").write_text(
        "Genre: essay\nQuestion: Evaluate transit.\n", encoding="utf-8"
    )
    (mod_dir / "mark-scheme.md").write_text("High Distinction (80-100): sharp\n", encoding="utf-8")
    (mod_dir / "brief-meta.json").write_text(
        json.dumps({"brief_sha256": "abc123", "format": "essay"}) + "\n", encoding="utf-8"
    )
    (mod_dir / "tracking").mkdir(parents=True, exist_ok=True)
    (mod_dir / "tracking" / "databases.json").write_text(
        json.dumps({"databases": ["Scopus", "Web of Science"]}) + "\n", encoding="utf-8"
    )

    seq1 = _open_seq()
    seq1_dir = work_dir(seq1)
    # Plant stage.json, docx with sequence id, copy/*.json, roll-forward.json, and state word/shelf refs.
    (seq1_dir / "tracking").mkdir(parents=True, exist_ok=True)
    (seq1_dir / "tracking" / "stage.json").write_text(
        json.dumps(
            {
                "current": "2",
                "saved": ["1"],
                "files": {"1": f"Essay-writer/{MODULE}/versions/1/tracking/1.md"},
                "closed": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (seq1_dir / "tracking" / "1.md").write_text(f"Sequence {seq1} note.\n", encoding="utf-8")
    _write_docx(seq1_dir / "output" / f"{seq1}.docx", [f"Cover {seq1}", "Body text."])
    (seq1_dir / "copy").mkdir(parents=True, exist_ok=True)
    (seq1_dir / "copy" / "draft.json").write_text(
        json.dumps(
            {"essay_id": seq1, "path": f"Essay-writer/{MODULE}/versions/1/output/{seq1}.docx"}
        )
        + "\n",
        encoding="utf-8",
    )
    (seq1_dir / "roll-forward.json").write_text(
        json.dumps({"essay_id": seq1, "papers": []}) + "\n",
        encoding="utf-8",
    )
    state = load_state(seq1)
    state["word"] = {"path": f"Essay-writer/{MODULE}/versions/1/output/{seq1}.docx"}
    state["shelf"] = {f"Essay-writer/{MODULE}/versions/1/output/{seq1}.docx": {"ok": True}}
    save_state(seq1, state)

    # Export
    exp_prev = sequence_handoff.essay_handoff(
        "export", "preview", essay_id=seq1, reject_legacy_versions=False
    )
    assert exp_prev["ok"] is True, exp_prev
    exp_save = sequence_handoff.essay_handoff(
        "export", "save", essay_id=seq1, reject_legacy_versions=False
    )
    assert exp_save["ok"] is True, exp_save

    zip_path = seq1_dir / "output" / exp_save["filename"]
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    assert "module/mark-scheme.md" in names
    assert "module/brief-meta.json" in names
    assert "module/tracking/databases.json" in names

    # Copy archive outside workspace and import into the SAME workspace so seq1 remaps to seq2.
    external_zip = tmp_path / "handoff-copy.zip"
    external_zip.write_bytes(zip_path.read_bytes())

    imp_prev = sequence_handoff.essay_handoff(
        "import", "preview", archive_path=str(external_zip), reject_legacy_versions=False
    )
    assert imp_prev["ok"] is True, imp_prev
    assert imp_prev["remapped"] is True
    assert imp_prev["target_essay_id"] == f"{MODULE}-2"
    # No stray Essay-writer/handoff-import-<module> dir!
    assert not (workspace / "Essay-writer" / f"handoff-import-{MODULE}").exists()
    assert (workspace / "Essay-writer" / ".handoff-drafts" / MODULE).is_dir()

    imp_save = sequence_handoff.essay_handoff(
        "import", "save", archive_path=str(external_zip), reject_legacy_versions=False
    )
    assert imp_save["ok"] is True, imp_save
    assert imp_save["essay_id"] == f"{MODULE}-2"
    assert not (workspace / "Essay-writer" / f"handoff-import-{MODULE}").exists()
    assert not (workspace / "Essay-writer" / ".handoff-drafts" / MODULE).exists()

    seq2 = f"{MODULE}-2"
    seq2_dir = work_dir(seq2)
    # Renamed docx + rewritten internal token
    assert not (seq2_dir / "output" / f"{seq1}.docx").exists()
    remapped_docx = seq2_dir / "output" / f"{seq2}.docx"
    assert remapped_docx.is_file()
    docx_text = "\n".join(p.text for p in Document(str(remapped_docx)).paragraphs)
    assert seq2 in docx_text
    assert seq1 not in docx_text
    assert any(f"output/{seq2}.docx" in item for item in imp_save["imported_files"])

    # Rewritten stage.json, copy/*.json, roll-forward.json, state word/shelf
    pointer2 = json.loads((seq2_dir / "tracking" / "stage.json").read_text(encoding="utf-8"))
    assert pointer2["files"]["1"] == f"Essay-writer/{MODULE}/versions/2/tracking/1.md"
    copy_data = json.loads((seq2_dir / "copy" / "draft.json").read_text(encoding="utf-8"))
    assert copy_data["essay_id"] == seq2
    assert "versions/2" in copy_data["path"]
    roll_data = json.loads((seq2_dir / "roll-forward.json").read_text(encoding="utf-8"))
    assert roll_data["essay_id"] == seq2
    state2 = load_state(seq2)
    assert f"versions/2/output/{seq2}.docx" in state2["word"]["path"]
    assert any(f"versions/2/output/{seq2}.docx" in k for k in state2["shelf"])


def test_sequence_handoff_import_prevalidates_shared_entries_before_publish(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-7c: invalid shared_entries must refuse BEFORE os.replace publishes final_seq_dir."""
    mod_dir = essay_dir(MODULE)
    mod_dir.mkdir(parents=True, exist_ok=True)
    (mod_dir / "brief.md").write_text(
        "Genre: essay\nQuestion: Evaluate transit.\n", encoding="utf-8"
    )
    seq1 = _open_seq()
    exp_prev = sequence_handoff.essay_handoff("export", "preview", essay_id=seq1)
    assert exp_prev["ok"] is True
    exp_save = sequence_handoff.essay_handoff("export", "save", essay_id=seq1)
    assert exp_save["ok"] is True
    zip_path = tmp_path / "handoff.zip"
    zip_path.write_bytes((work_dir(seq1) / "output" / exp_save["filename"]).read_bytes())

    imp_prev = sequence_handoff.essay_handoff(
        "import", "preview", archive_path=str(zip_path), reject_legacy_versions=False
    )
    assert imp_prev["ok"] is True

    real_confine = sequence_handoff.confine

    def fail_on_module_root(base: Path, rel: str) -> Path:
        if base == mod_dir:
            raise ValueError("simulated escape")
        return real_confine(base, rel)

    monkeypatch.setattr(sequence_handoff, "confine", fail_on_module_root)
    blocked = sequence_handoff.essay_handoff(
        "import", "save", archive_path=str(zip_path), reject_legacy_versions=False
    )
    assert blocked["ok"] is False
    assert blocked["refused"] == "handoff"
    # Transactional: versions/2 must NOT have been published!
    assert not sequence_dir(MODULE, 2).exists()


# ---------------------------------------------------------------------------
# Item 10: Negative-context prose regex fixes (positive + negative pairs)
# ---------------------------------------------------------------------------


def test_cover_spec_registration_and_justify_negative_and_positive_prose() -> None:
    """P0-10a: Turnitin/filename/login/email student-number mentions and rubric 'fully justified' do not false-positive."""
    # Negative registration prose
    neg_turnitin = (
        "Submit your essay via Turnitin using your student number as the filename.\n"
        "Log in to Moodle with your student ID and password.\n"
        "Email the tutor with your student number for an extension request.\n"
        "Title page: module title, module code, assignment title, and word count.\n"
    )
    tp_neg = cover_spec.title_page_spec(neg_turnitin)
    assert tp_neg["registration"] is False
    assert "registration" not in tp_neg["fields"]

    # Positive registration prose (still required!)
    pos_cover = "Title page: module code, student number, and word count."
    assert cover_spec.title_page_spec(pos_cover)["registration"] is True
    pos_mixed = "Put your student number on the cover page before uploading to Turnitin."
    assert cover_spec.title_page_spec(pos_mixed)["registration"] is True
    pos_direct = "Include your student ID."
    assert cover_spec.title_page_spec(pos_direct)["registration"] is True

    # Negative justify prose (rubric language)
    rubric_prose = (
        "Marking criteria: All arguments must be fully justified with peer-reviewed evidence. "
        "Recommendations should be fully justified."
    )
    assert cover_spec.layout_spec(rubric_prose).get("justify") is not True

    # Positive justify prose (layout language)
    assert cover_spec.layout_spec("Body text fully justified.").get("justify") is True
    assert cover_spec.layout_spec("Formatting: Arial 12pt, justified text.").get("justify") is True
    assert cover_spec.layout_spec("Pages: Arial 12, fully justified.").get("justify") is True


def test_brief_contradictions_negative_and_positive_prose() -> None:
    """P0-10b: Total|100% weight tables, negated APA/Harvard, and group+individual reflection do not clash."""
    # Negative cases (zero contradictions)
    weight_table = (
        "Section weights:\n"
        "| Section | Weight |\n"
        "| --- | --- |\n"
        "| Part A | 50% |\n"
        "| Part B | 50% |\n"
        "| Total | 100% |\n"
    )
    assert brief_checks.brief_contradictions(weight_table) == []
    assert brief_checks.brief_contradictions("Use Harvard referencing, not APA.") == []
    assert (
        brief_checks.brief_contradictions("Harvard referencing is required; APA is not accepted.")
        == []
    )
    assert (
        brief_checks.brief_contradictions(
            "This group assessment requires each member to reflect on individual contributions."
        )
        == []
    )

    # Positive cases (real contradictions still caught!)
    assert brief_checks.brief_contradictions(
        "Worth 50% of the module and also 100% of the module."
    ) == ["The brief states both 50% and 100%."]
    assert brief_checks.brief_contradictions("Use Harvard/APA referencing.") == [
        'The brief names both Harvard and APA ("Harvard/APA" when written that way).'
    ]
    assert brief_checks.brief_contradictions(
        "This assignment is a group assessment and it is also individual."
    ) == ["The brief says the work is both a group assessment and individual."]
