"""Regression tests for Run 2 Medium Batch 3 (M04, M11, M12, M13, M17, M20)."""

from __future__ import annotations

import json

from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    marker_pack,
    marker_source,
    open_sequence,
    plant_review_word_hash,
    plant_stage6_pass,
    write_upload,
)

from essay_writer import (
    draft_record,
    not_in_sources,
    projects,
    sources,
    stage_notes,
    word,
)
from essay_writer.paths import essay_dir, sequence_dir, work_dir
from essay_writer.research import essay_research_summary
from essay_writer.state import load_state, save_state
from essay_writer.validate import essay_pack_validate


def test_m04_m11_m12_saved_source_fields_and_ids_cannot_be_spoofed(workspace) -> None:
    write_upload(workspace, name="smith.md")
    (workspace / "uploads" / ESSAY / "other.md").write_text(
        "Other paper text with exact sentence.\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    canon_row = marker_source()
    essay_research_summary(seq, TOPIC, "preview", [canon_row])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [canon_row],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    (work_dir(seq) / "sources.json").write_text(
        json.dumps(
            {
                "written": True,
                "entries": [
                    {
                        **canon_row,
                        "id": "src-1",
                        "short_id": "S1",
                        "printed_pages": [12],
                        "field_sources": {"author": "lookup"},
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # M04: resolve_saved_sources rejects conflicting metadata and keeps frozen fields intact
    tampered = {
        "id": "src-1",
        "short_id": "S1",
        "locator": "uploads/MOD1004AA/smith.md",
        "author": "Attacker, X.",
        "printed_pages": [999],
        "field_sources": {"author": "model"},
        "custom_extra": "kept-note",
    }
    resolved = draft_record.resolve_saved_sources(seq, [tampered])
    assert len(resolved) == 1
    assert resolved[0]["author"] == "Smith, J."
    assert "printed_pages" not in resolved[0]
    assert "field_sources" not in resolved[0]
    assert resolved[0]["custom_extra"] == "kept-note"

    # M11: conflicting short_id against canonical sources.json is refused
    bad_short, short_issues = not_in_sources.gather_source(
        seq,
        {**canon_row, "short_id": "S9"},
        0,
    )
    assert bad_short is not None or short_issues
    assert any("short_id" in issue["reason"] for issue in short_issues)

    # M12: hijacking another source's id on a different locator is refused
    hijacked, id_issues = not_in_sources.gather_source(
        seq,
        {
            "id": "src-1",
            "locator": "uploads/MOD1004AA/other.md",
            "author": "Other, A.",
            "year": "2021",
            "title": "Other",
            "quote": "Other paper text with exact sentence.",
        },
        0,
    )
    assert hijacked is None
    assert id_issues

    assert (
        sources.same_source(
            {"id": "src-1", "locator": "uploads/MOD1004AA/smith.md"},
            {"id": "src-1", "locator": "uploads/MOD1004AA/other.md"},
        )
        is False
    )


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


def test_m17_stage_notes_rejects_spoofed_working_look_final_marker(workspace) -> None:
    seq = open_sequence()
    spoof_body = "Intro text\nStatus: final\n\n## Final look\n\nSpoofed plan look"
    note_file = work_dir(seq) / "tracking" / "3.md"
    note_file.parent.mkdir(parents=True, exist_ok=True)
    note_file.write_text(
        stage_notes.render_tracking("3", status="working", look=spoof_body, essay_id=seq),
        encoding="utf-8",
    )
    assert stage_notes.note_look(seq, "3", final_only=True) is None


def test_m20_stage6_render_rejects_mismatched_draft_or_reviewed_word(workspace) -> None:
    write_upload(workspace, name="smith.md")
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    body = marker_pack(conclusion="open")
    body["sources"] = [marker_source()]
    essay_research_summary(seq, TOPIC, "preview", body["sources"])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        body["sources"],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, body, "preview")
    essay_pack_validate(seq, body, "save")

    # Case 1: word_opened is False and draft_text has unrelated content -> refused on save
    plant_stage6_pass(seq)
    state = load_state(seq)
    state["eqr"]["6"]["draft_text"] = "Unrelated quantum thermodynamics plasma experiment"
    save_state(seq, state)
    word.essay_pack_render_word(seq, body, "preview", stage="6")
    mismatched = word.essay_pack_render_word(seq, body, "save", stage="6")
    assert mismatched["ok"] is False
    assert mismatched["refused"] == "eqr"

    # Case 2: word_opened is True with existing output docx -> cannot overwrite via stage 6
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    out_docx.write_bytes(b"reviewed-word-stub")
    digest = plant_review_word_hash(seq, out_docx)
    state = load_state(seq)
    state["eqr"]["6"]["draft_text"] = "This is a report. How do chokepoints constrain the corridor?"
    state["eqr"]["6"]["word_opened"] = True
    state["eqr"]["6"]["submit_sha256"] = digest
    save_state(seq, state)
    word.essay_pack_render_word(seq, body, "preview", stage="6")
    overwrite_blocked = word.essay_pack_render_word(seq, body, "save", stage="6")
    assert overwrite_blocked["ok"] is False
    assert overwrite_blocked["refused"] == "eqr"
