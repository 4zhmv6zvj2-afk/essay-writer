"""Regression tests for security audit Low Batch C (Confirm consumption, stage/review/revise)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement
from helpers import (
    ESSAY,
    append_sample_references,
    open_sequence,
    picked,
    plant_gathered_source,
)

from essay_writer import (
    harvard_ref_check,
    intake,
    new_version,
    review,
    revise,
    sequence_handoff,
    setup,
    shorter_citations,
)
from essay_writer.paths import work_dir
from essay_writer.specialists import grok_bot
from essay_writer.stage_run import essay_stage
from essay_writer.stage_state import load_pointer


def test_setup_fingerprint_binds_disk_state_and_consumes_draft(
    workspace: Path, tmp_path: Path
) -> None:
    app = workspace / "Essay-writer"
    kb1 = workspace / "KB1"
    app.mkdir(parents=True, exist_ok=True)
    kb1.mkdir(parents=True, exist_ok=True)

    p1 = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    assert p1["ok"] is True

    # Mutating setup.json on disk invalidates the old preview against replay.
    rec = setup._setup_record_path(app)
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text('{"app_path": "modified"}\n', encoding="utf-8")
    stale = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert stale["ok"] is False

    # Fresh preview -> save succeeds once, then consumed draft prevents second replay.
    p2 = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    assert p2["ok"] is True
    s2 = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert s2["stored"] is True
    replay = setup.essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert replay["ok"] is False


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


def test_harvard_ref_check_rejects_missing_references_and_accepts_heading_variants(
    tmp_path: Path,
) -> None:
    src = {
        "id": "S1",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
    }
    no_refs = tmp_path / "no-refs.docx"
    doc1 = Document()
    doc1.add_paragraph("Body citing Smith [@S1].")
    doc1.save(str(no_refs))
    misses = harvard_ref_check.compliance_misses(no_refs, [src])
    assert any(item["code"] == "references-section" for item in misses)

    for variant in ("Reference List:", "Bibliography"):
        var_path = tmp_path / f"{variant.replace(' ', '_')}.docx"
        doc2 = Document()
        doc2.add_paragraph("Body citing Smith [@S1].")
        doc2.add_heading(variant, level=1)
        p = doc2.add_paragraph()
        p.add_run("Smith, J. (2020) ")
        r = p.add_run("Chokepoints and crude")
        r.italic = True
        p.add_run(".")
        doc2.save(str(var_path))
        assert harvard_ref_check.compliance_misses(var_path, [src]) == []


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


def test_review_reads_tables_sdt_ins_textboxes_skips_del_and_isolates_secondary_copy(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    docx_path = tmp_path / "complex.docx"
    doc = Document()
    doc.add_paragraph("Normal line.")
    tbl = doc.add_table(rows=1, cols=1)
    tbl.cell(0, 0).text = "Table cell line."
    body = doc.element.body

    sdt = OxmlElement("w:sdt")
    sdt_content = OxmlElement("w:sdtContent")
    sdt_p = OxmlElement("w:p")
    sdt_r = OxmlElement("w:r")
    sdt_t = OxmlElement("w:t")
    sdt_t.text = "SDT hidden line."
    sdt_r.append(sdt_t)
    sdt_p.append(sdt_r)
    sdt_content.append(sdt_p)
    sdt.append(sdt_content)
    body.append(sdt)

    p_ins = doc.add_paragraph()
    ins = OxmlElement("w:ins")
    ins_r = OxmlElement("w:r")
    ins_t = OxmlElement("w:t")
    ins_t.text = "Tracked insert line."
    ins_r.append(ins_t)
    ins.append(ins_r)
    p_ins._p.append(ins)

    dele = OxmlElement("w:del")
    del_r = OxmlElement("w:r")
    del_t = OxmlElement("w:delText")
    del_t.text = "Deleted secret line."
    del_r.append(del_t)
    dele.append(del_r)
    p_ins._p.append(dele)

    doc.save(str(docx_path))
    parsed = review._read_docx(docx_path)
    assert "Normal line." in parsed["text"]
    assert "Table cell line." in parsed["text"]
    assert "SDT hidden line." in parsed["text"]
    assert "Tracked insert line." in parsed["text"]
    assert "Deleted secret line." not in parsed["text"]

    # Secondary copy text/citation fields must not satisfy primary student copy check.
    seq = open_sequence()
    student_docx = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    student_docx.parent.mkdir(parents=True, exist_ok=True)
    d1 = Document()
    d1.add_paragraph("Plain text only.")
    d1.save(str(student_docx))

    docs_dir = tmp_path / "Documents"
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    copy_dir = docs_dir / f"{ESSAY}-10"
    copy_dir.mkdir(parents=True, exist_ok=True)
    d2 = Document()
    d2.add_paragraph("Divergent copy [@S1].")
    d2.save(str(copy_dir / f"{ESSAY}-final.docx"))

    opened = review.open_finished_word(seq, documents=docs_dir)
    assert opened["text"] == "Plain text only."
    assert opened["has_citation_fields"] is False
    assert len(opened["copies_sha256"]) == 2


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
