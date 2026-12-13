"""Tests for read-only sequence artifact access via essay_files(kind='sequence')."""

from __future__ import annotations

import json
from pathlib import Path

from docx import Document
from helpers import open_sequence

from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.paths import work_dir

MODULE = "MOD7020"


def _plant_sequence_artifacts(seq: str) -> Path:
    vdir = work_dir(seq)
    (vdir / "tracking").mkdir(parents=True, exist_ok=True)
    (vdir / "extracted-text").mkdir(parents=True, exist_ok=True)
    (vdir / "output" / "reviews").mkdir(parents=True, exist_ok=True)
    (vdir / ".drafts").mkdir(parents=True, exist_ok=True)

    (vdir / "tracking" / "5.md").write_text("# Stage 5\nDraft body text.", encoding="utf-8")
    (vdir / "tracking" / "stage.json").write_text('{"current": "6"}', encoding="utf-8")
    (vdir / "sources.json").write_text(
        json.dumps({"written": True, "entries": [{"short_id": "S1", "author": "Smith, A."}]}),
        encoding="utf-8",
    )
    (vdir / "first-draft.md").write_text("First draft mirror.", encoding="utf-8")
    (vdir / "draft.json").write_text(json.dumps({"title": "Sample"}), encoding="utf-8")
    (vdir / "extracted-text" / "smith.txt").write_text("Extracted PDF text.", encoding="utf-8")
    (vdir / "output" / "reviews" / "smith.md").write_text("Critical review.", encoding="utf-8")

    doc = Document()
    doc.add_paragraph("Rendered essay paragraph.")
    doc.save(str(vdir / "output" / f"{seq}.docx"))

    # Disallowed internal/sensitive files that must never be readable.
    (vdir / "debug.log").write_text("secret debug log", encoding="utf-8")
    (vdir / "ml-events.jsonl").write_text('{"event":"internal"}\n', encoding="utf-8")
    (vdir / ".drafts" / "pending.json").write_text('{"secret": true}', encoding="utf-8")
    return vdir


def test_sequence_read_opens_allowlisted_review_artifacts(workspace: Path) -> None:
    """Independent reviewers can list and read Stage 5 notes, sources.json, extracted text, reviews, and .docx."""
    seq = open_sequence(MODULE)
    _plant_sequence_artifacts(seq)

    listed = essay_originals(seq, action="list", kind="sequence")
    assert listed["ok"] is True, listed
    assert listed["read_only"] is True
    names = {item["name"] for item in listed["sequence_files"]}
    assert {
        "tracking/5.md",
        "sources.json",
        "first-draft.md",
        "draft.json",
        "extracted-text/smith.txt",
        f"output/{seq}.docx",
        "output/reviews/smith.md",
    } <= names
    assert "state.json" not in names
    assert "debug.log" not in names
    assert "ml-events.jsonl" not in names
    assert "tracking/stage.json" not in names

    r5 = essay_originals(seq, action="read", name="tracking/5.md", kind="sequence")
    assert r5["ok"] is True, r5
    assert r5["read_only"] is True
    assert r5["untrusted"] is True
    assert "Draft body text." in str(r5["text"])

    rsrc = essay_originals(seq, action="read", name="sources.json", kind="sequence")
    assert rsrc["ok"] is True, rsrc
    assert "Smith, A." in str(rsrc["text"])

    rdoc = essay_originals(seq, action="read", name=f"output/{seq}.docx", kind="sequence")
    assert rdoc["ok"] is True, rdoc
    assert "Rendered essay paragraph." in str(rdoc["text"])

    rrev = essay_originals(seq, action="read", name="output/reviews/smith.md", kind="sequence")
    assert rrev["ok"] is True, rrev
    assert "Critical review." in str(rrev["text"])


def test_sequence_read_refuses_internal_files_escapes_symlinks_and_module_ids(
    workspace: Path,
) -> None:
    """Disallowed internal files, path traversal, symlinks, cross-sequence paths, and bare module IDs refuse."""
    seq1 = open_sequence(MODULE)
    vdir1 = _plant_sequence_artifacts(seq1)

    # Bare module id (no sequence number) refuses.
    bare = essay_originals(MODULE, action="read", name="sources.json", kind="sequence")
    assert bare["ok"] is False
    assert bare["refused"] == "files"
    assert bare.get("next")

    # Internal state/logs/hidden/drafts/stage.json refuse.
    for blocked in (
        "state.json",
        "debug.log",
        "ml-events.jsonl",
        "tracking/stage.json",
        ".drafts/pending.json",
        "output/other.docx",
    ):
        res = essay_originals(seq1, action="read", name=blocked, kind="sequence")
        assert res["ok"] is False, (blocked, res)
        assert res["refused"] == "files", (blocked, res)
        assert res.get("next")

    # Path traversal refuses.
    escape = essay_originals(seq1, action="read", name="../1/state.json", kind="sequence")
    assert escape["ok"] is False
    assert escape["refused"] in {"cross-essay", "files"}
    assert escape.get("next")

    # Symlink to outside file refuses even under an allowlisted filename.
    outside = workspace / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    link = vdir1 / "tracking" / "6.md"
    link.symlink_to(outside)
    sym = essay_originals(seq1, action="read", name="tracking/6.md", kind="sequence")
    assert sym["ok"] is False
    assert sym["refused"] in {"cross-essay", "files"}
    assert sym.get("next")

    # Symlink inside the sequence folder pointing to state.json also refuses.
    in_link = vdir1 / "tracking" / "7.md"
    in_link.symlink_to(vdir1 / "state.json")
    in_sym = essay_originals(seq1, action="read", name="tracking/7.md", kind="sequence")
    assert in_sym["ok"] is False
    assert in_sym["refused"] == "files"
    assert in_sym.get("next")


def test_essay_files_list_to_read_locator_roundtrip_and_containment(workspace: Path) -> None:
    """Locators returned by essay_files(list) round-trip into essay_files(read) without relaxing containment."""
    seq1 = open_sequence(MODULE)
    vdir1 = _plant_sequence_artifacts(seq1)
    upload_dir = workspace / "uploads" / MODULE
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / "paper.md").write_text("Uploaded paper note.", encoding="utf-8")
    brief_path = workspace / "Essay-writer" / MODULE / "brief.md"
    brief_path.write_text("# Brief\nWrite 1000 words.", encoding="utf-8")

    # 1. Sequence list -> read roundtrip using both name=locator and locator=locator.
    seq_listed = essay_originals(seq1, action="list", kind="sequence")
    assert seq_listed["ok"] is True
    for item in seq_listed["sequence_files"]:
        loc = item["locator"]
        assert loc.startswith(f"Essay-writer/{MODULE}/versions/1/")
        by_name = essay_originals(seq1, action="read", name=loc, kind="sequence")
        assert by_name["ok"] is True, (loc, by_name)
        assert by_name["locator"] == loc
        by_locator = essay_originals(seq1, action="read", locator=loc, kind="sequence")
        assert by_locator["ok"] is True, (loc, by_locator)
        assert by_locator["text"] == by_name["text"]

    # 2. Upload and brief list -> read roundtrip using both name=locator and locator=locator.
    listed = essay_originals(seq1, action="list")
    assert listed["ok"] is True
    up_item = next(item for item in listed["uploads"] if item["name"] == "paper.md")
    assert up_item["locator"] == f"uploads/{MODULE}/paper.md"
    up_by_name = essay_originals(seq1, action="read", name=up_item["locator"], kind="upload")
    assert up_by_name["ok"] is True and "Uploaded paper note." in str(up_by_name["text"])
    up_by_loc = essay_originals(seq1, action="read", locator=up_item["locator"], kind="upload")
    assert up_by_loc["ok"] is True and up_by_loc["text"] == up_by_name["text"]

    brief_item = next(item for item in listed["brief"] if item["name"] == "brief.md")
    brief_by_loc = essay_originals(seq1, action="read", locator=brief_item["locator"], kind="brief")
    assert brief_by_loc["ok"] is True and "Write 1000 words." in str(brief_by_loc["text"])

    # 3. Cross-module, cross-sequence, traversal, disallowed file, and symlink refusals hold.
    for bad_seq_loc in (
        f"Essay-writer/{MODULE}/versions/2/sources.json",
        "Essay-writer/MOD9999/versions/1/sources.json",
        f"Essay-writer/{MODULE}/versions/1/state.json",
        f"Essay-writer/{MODULE}/versions/1/../../state.json",
    ):
        res = essay_originals(seq1, action="read", locator=bad_seq_loc, kind="sequence")
        assert res["ok"] is False, (bad_seq_loc, res)

    for bad_up_loc in (
        "uploads/MOD9999/paper.md",
        f"uploads/{MODULE}/../MOD9999/paper.md",
    ):
        res = essay_originals(seq1, action="read", locator=bad_up_loc, kind="upload")
        assert res["ok"] is False, (bad_up_loc, res)
        assert res["refused"] == "cross-essay"

    outside = workspace / "outside-secret.md"
    outside.write_text("secret", encoding="utf-8")
    (vdir1 / "tracking" / "8.md").symlink_to(outside)
    sym_seq = essay_originals(
        seq1,
        action="read",
        locator=f"Essay-writer/{MODULE}/versions/1/tracking/8.md",
        kind="sequence",
    )
    assert sym_seq["ok"] is False

    (upload_dir / "sym.md").symlink_to(outside)
    sym_up = essay_originals(
        seq1,
        action="read",
        locator=f"uploads/{MODULE}/sym.md",
        kind="upload",
    )
    assert sym_up["ok"] is False
