import json
from pathlib import Path

from docx import Document
from helpers import (
    CLARIFY_OPEN,
    ESSAY,
    TOPIC,
    append_sample_references,
    card_digest_for,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    write_upload,
)

from essay_writer.research.research import essay_research_full, essay_research_summary
from essay_writer.stages.stage_run import essay_stage
from essay_writer.word import review
from essay_writer.word.revise import essay_revise
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word


def _research(seq):
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["stored"] is True
    return confirmed


def test_render_without_confirm_writes_nothing(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    target = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    missing = essay_pack_render_word(seq, marker_pack(), None)
    assert missing["refused"] == "preview"
    assert missing["wrote"] is False
    mark_stage7_edited(seq)
    draft = essay_pack_render_word(seq, marker_pack(), "preview", stage="7")
    assert draft["wrote"] is False
    silent = essay_pack_render_word(seq, marker_pack(), "save", stage="7")
    # draft then confirm of a pack that was not validate-confirmed must not write
    assert silent["wrote"] is False
    assert not target.exists()


def test_confirm_without_draft_is_refused(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    essay_pack_validate(seq, marker_pack(), "preview")
    essay_pack_validate(seq, marker_pack(), "save")
    mark_stage7_edited(seq)
    result = essay_pack_render_word(seq, marker_pack(), "save", stage="7")
    assert result["refused"] == "preview"
    assert result["wrote"] is False


def test_changed_pack_needs_a_fresh_draft(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    original = marker_pack()
    changed = marker_pack(title="A different title")
    essay_pack_validate(seq, original, "preview")
    moved = essay_pack_validate(seq, changed, "save")
    assert moved["refused"] == "preview"
    essay_pack_validate(seq, original, "save")
    mark_stage7_edited(seq)
    essay_pack_render_word(seq, original, "preview", stage="7")
    rendered = essay_pack_render_word(seq, changed, "save", stage="7")
    assert rendered["refused"] == "preview"
    assert rendered["wrote"] is False
    assert not (workspace / "Essay-writer" / ESSAY / "output").exists()


def test_full_research_does_not_assume_leave_open(workspace):
    seq = open_sequence()
    refused = essay_research_full(seq, TOPIC, "preview", clarify_context=None)
    assert refused["refused"] == "clarify"
    assert "not assumed" in refused["reason"] or "not filled" in refused["reason"]
    partial = essay_research_full(
        seq,
        TOPIC,
        "preview",
        clarify_context={"objective": "Frame the corridor"},
    )
    assert partial["refused"] == "clarify"
    assert any("background" in item["reason"] for item in partial["issues"])
    opened = essay_research_full(seq, TOPIC, "preview", clarify_context=CLARIFY_OPEN)
    assert opened["ok"] is True
    assert opened["stored"] is False
    assert opened["clarify_is_not_evidence"] is True
    assert opened["clarify_context"]["objective"] == {"leave_open": True}


def test_file_change_after_draft_blocks_confirm(workspace):
    path = write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    path.write_text(path.read_text(encoding="utf-8") + "\nA later sentence.\n", encoding="utf-8")
    result = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert result["ok"] is False
    assert result["refused"] == "preview"
    assert result["stored"] is False


def test_noted_conclusion_without_evidence_is_allowed(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    bare = marker_pack(sections=[{"heading": "Introduction", "body": "The corridor is exposed."}])
    result = essay_pack_validate(seq, bare, "preview")
    assert result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in result["blockers"])


def test_open_conclusion_can_stand_without_a_citation(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    # Research confirmed the source, and the pack does not cite it.
    open_pack = marker_pack(
        conclusion="open",
        sections=[{"heading": "Introduction", "body": "The corridor is exposed."}],
        sources=[],
    )
    draft = essay_pack_validate(seq, open_pack, "preview")
    assert draft["passed"] is True
    assert not any(item["code"] == "conclusion" for item in draft["notes"])


def test_missing_conclusion_is_allowed_and_not_filled_by_the_door(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    body = marker_pack()
    del body["conclusion"]
    result = essay_pack_validate(seq, body, "preview")
    assert result["passed"] is True
    assert not any(item["code"] == "conclusion" for item in result["blockers"])
    assert "conclusion" not in body


def test_revise_does_not_write_word(workspace):
    write_upload(workspace)
    seq = open_sequence()
    _research(seq)
    note = essay_revise(seq, "Tighten the opening. Do not add sources.", "preview")
    assert note["wrote"] is False
    assert note["word_rewritten"] is False
    done = essay_revise(seq, "Tighten the opening. Do not add sources.", "save")
    assert done["stored"] is True
    assert done["wrote"] is False
    invented = essay_revise(
        seq,
        "Cite [@S99] as well.",
        "preview",
        pack=marker_pack(
            conclusion="open",
            sections=[{"heading": "Introduction", "body": "The corridor is exposed [@S99]."}],
        ),
    )
    assert invented["refused"] == "not-in-sources"
    assert not list((workspace / "Essay-writer" / ESSAY).glob("output/*.docx"))


def test_originals_do_not_cross(workspace):
    from essay_writer.workspace.files import essay_originals

    write_upload(workspace, ESSAY)
    write_upload(workspace, "MOD1011AA", name="secret.md", text="other essay")
    listed = essay_originals(ESSAY, "list")
    assert [item["name"] for item in listed["uploads"]] == ["smith.md"]
    escaped = essay_originals(ESSAY, "read", "../MOD1011AA/secret.md")
    assert escaped["ok"] is False
    assert "secret" not in json.dumps(escaped)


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
