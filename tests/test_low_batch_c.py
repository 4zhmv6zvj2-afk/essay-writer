"""Regression tests for security audit Low Batch C (Confirm consumption, stage/review/revise)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import (
    ESSAY,
    append_sample_references,
    open_sequence,
    picked,
    plant_gathered_source,
)

from essay_writer import intake, new_version, sequence_handoff
from essay_writer.citations import shorter_citations
from essay_writer.paths import work_dir
from essay_writer.specialists import grok_bot
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.word import review, revise


def test_confirm_consumes_drafts_on_save_while_preserving_review_hash_index(
    workspace: Path,
) -> None:
    seq = open_sequence()
    draft = essay_stage(seq, "1", "preview", "First look")
    assert draft["ok"] is True
    saved = essay_stage(seq, "1", "save", **picked(draft))
    assert saved["stored"] is True
    replay = essay_stage(seq, "1", "save", **picked(draft))
    assert replay["ok"] is False

    # Review draft is marked consumed (replay refused), yet hash stays readable for Stage 10.
    plant_gathered_source(seq)
    doc_path = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    doc_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_paragraph("This is a report. How do chokepoints constrain the corridor? [@S1].")
    append_sample_references(doc, seq)
    doc.save(str(doc_path))

    folder = workspace / "Essay-writer" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
        encoding="utf-8",
    )
    rev_preview = review.essay_review(seq, "9", "PASS", "preview")
    assert rev_preview["ok"] is True, rev_preview
    rev_save = review.essay_review(seq, "9", "PASS", "save")
    assert rev_save["stored"] is True
    assert review.stored_review_word_hashes(workspace / "Essay-writer" / ESSAY / "versions" / "1")
    rev_replay = review.essay_review(seq, "9", "PASS", "save")
    assert rev_replay["ok"] is False


def test_intake_fences_and_caps_untrusted_docx_headings_and_refs(tmp_path: Path) -> None:
    headings = [f"H{i}-" + ("x" * 300) for i in range(60)]
    summary = intake._summary("MOD1004AA", None, headings, ["body"], [], [], "a" * 64, None)
    assert len(summary["headings_added"]) == intake._MAX_INTAKE_HEADINGS
    assert all(len(h) <= intake._MAX_INTAKE_HEADING_CHARS for h in summary["headings_added"])

    body = intake._draft_body(
        tmp_path / "draft.docx",
        "MOD1004AA",
        "preview",
        "draft",
        summary,
        "a" * 64,
        "MOD1004AA-1",
        identified=True,
        next_text="Next.",
        create=True,
    )
    assert body["untrusted"] is True
    assert "untrusted evidence" in body["untrusted_notice"].casefold()


def test_stage_and_new_version_guards_card_only_lock_choice_and_closed_sequence(
    workspace: Path,
) -> None:
    seq = open_sequence()
    with pytest.raises(TypeError):
        essay_stage(seq, "1", "preview", card_only=True)  # type: ignore[call-arg]

    # Stripped lockChoice handling & closed-sequence guards on encourageChoice/paperChoice.
    pointer = load_pointer(seq)
    pointer["closed"] = True
    stage_file = work_dir(seq) / "tracking" / "stage.json"
    stage_file.parent.mkdir(parents=True, exist_ok=True)
    stage_file.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")

    closed_enc = essay_stage(seq, "1", encourageChoice="skip")
    assert closed_enc["ok"] is False
    assert closed_enc["refused"] == "stage"

    closed_paper = essay_stage(
        seq, "1", paperChoice={"choice": "keep", "url": "https://example.org/a.pdf"}
    )
    assert closed_paper["ok"] is False
    assert closed_paper["refused"] == "stage"

    closed_nv = new_version.choose_paper(
        seq, {"choice": "keep", "url": "https://example.org/a.pdf"}
    )
    assert closed_nv["ok"] is False
    assert closed_nv["refused"] == "papers"


def test_revise_short_cites_handoff_essay_id_and_grok_bot_state_lock(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    plant_gathered_source(seq)
    res = revise.essay_revise(seq, "Shorten cites to 2 sentences.", "preview")
    assert res["ok"] is True, res
    assert shorter_citations.limit_for(seq) is None

    # Save commits short-cites.json.
    saved = revise.essay_revise(seq, "Shorten cites to 2 sentences.", "save")
    assert saved["stored"] is True
    assert shorter_citations.limit_for(seq) == 2

    # Handoff import refuses unexpected essay_id.
    zip_path = tmp_path / "handoff.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("manifest.json", "{}")
    blocked = sequence_handoff.essay_handoff(
        "import", step="preview", essay_id="MOD9999AA-1", archive_path=str(zip_path)
    )
    assert blocked["ok"] is False
    assert blocked["refused"] == "handoff"

    # remember_approved_look acquires state_lock.
    lock_calls: list[str] = []
    real_lock = grok_bot.state_lock

    class _TrackedLock:
        def __init__(self, eid: str) -> None:
            self._inner = real_lock(eid)
            lock_calls.append(eid)

        def __enter__(self) -> Any:
            return self._inner.__enter__()

        def __exit__(self, *args: Any) -> Any:
            return self._inner.__exit__(*args)

    monkeypatch.setattr(grok_bot, "state_lock", _TrackedLock)
    grok_bot.remember_approved_look(seq, "Look line")
    assert lock_calls == [seq]
    assert (
        json.loads(
            (workspace / "Essay-writer" / ESSAY / "versions" / "1" / "state.json").read_text()
        )["approved_look"]
        == "Look line"
    )
