"""Reviewer seat. Stable ids: AC1, AC2, AC3, AC4, AC5.

Independent-review findings land in Documents/<project>/, not the stage 10 folder.
A verdict-only pass does not clear. An unmounted Documents folder invents no file.
"""

from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement
from helpers import (
    ESSAY,
    append_sample_references,
    card_digest_for,
    ensure_word_refs,
    mac_handoff_sequence_dir,
    marker_pack,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_saved_draft,
    write_upload,
)

from essay_writer.server import HANDLERS, REVIEW_HANDLERS, build_review_server
from essay_writer.stages.late_chain import write_stage10
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer, note_path
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.word import review as review_mod
from essay_writer.word.review import (
    BOTH_PLACES,
    CLAIM_CHECKS,
    NORTH_STAR,
    REVIEW_PROMPT,
    essay_review,
    findings_note_clears,
    writer_clears_left,
)
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.state import load_state, save_state
from essay_writer.workspace.user_place import findings_place

REPO = Path(__file__).resolve().parents[1]
QUESTION = "How do chokepoints constrain the corridor?"
CONSTITUTION = f"This is a report. {QUESTION}"
STOLEN = "The opened paper states a measured corridor limit today."


def _brief() -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nQuestion: {QUESTION}\n",
        encoding="utf-8",
    )


def _docx(path: Path, paragraphs: list[str], *, essay_id: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    for line in paragraphs:
        document.add_paragraph(line)
    if any("[@S" in line for line in paragraphs):
        append_sample_references(document, essay_id)
    document.save(str(path))


def _pdf(sentence: str) -> bytes:
    stream = f"({sentence})".encode("latin-1")
    return (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Type /Page /Contents 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n"
        b"trailer\n<<>>\n%%EOF\n"
    )


def _plant_pdf(workspace, seq: str) -> None:
    pdf = workspace / "uploads" / ESSAY / "paper.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(_pdf(STOLEN))
    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                {
                    "id": "src-pdf",
                    "locator": f"uploads/{ESSAY}/paper.pdf",
                    "title": "Opened paper",
                }
            ]
        }
    }
    save_state(seq, state)


def _student_word(seq: str, paragraphs: list[str]) -> Path:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    _docx(path, paragraphs, essay_id=seq)
    return path


def test_findings_docx_under_project_folder_not_stage10(workspace, monkeypatch, tmp_path):
    """Findings Word is Documents/<project>/, not Documents/<project>-10/."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()
    _student_word(seq, [CONSTITUTION + " [@S1].", "Student copy of the finished draft."])
    draft = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert draft["ok"] is True, draft
    stored = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored
    note = documents / ESSAY / f"{ESSAY}-findings.docx"
    assert note.is_file()
    assert findings_place(seq) == f"Documents/{ESSAY}/{ESSAY}-findings.docx"
    assert stored["findings_file"]["place"] == findings_place(seq)
    seq_mac = mac_handoff_sequence_dir(documents, seq)
    assert (seq_mac / f"{ESSAY}-findings.docx").is_file()

    ensure_word_refs(seq)
    final = write_stage10(seq)
    assert final["copied"] is True, final
    assert (seq_mac / f"{ESSAY}-final.docx").is_file()
    assert (seq_mac / f"{ESSAY}-comments.docx").is_file()
    assert (seq_mac / f"{ESSAY}-findings.docx").is_file()
    assert note.is_file()
    assert final["findings_place"] == findings_place(seq)
    text = "\n".join(paragraph.text for paragraph in Document(str(note)).paragraphs)
    assert text.splitlines()[0] == "Findings"
    assert NORTH_STAR in text
    assert f"Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-final.docx" in text
    assert BOTH_PLACES in text
    assert "the saved Word file" in text


def test_review_opens_student_word_documents_copy_and_pdfs(workspace, monkeypatch, tmp_path):
    """Review opens both Word files, claim-checks opened PDFs, and writes the note."""
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()
    _plant_pdf(workspace, seq)
    student = [
        "Student copy of the finished draft.",
        CONSTITUTION,
        STOLEN,
    ]
    _student_word(seq, student)
    copied = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert copied["ok"] is False, copied
    assert copied["stored"] is not True
    assert STOLEN in " ".join(copied.get("matches") or [])

    _student_word(seq, ["Student copy of the finished draft.", CONSTITUTION + " [@S1]."])
    _docx(
        mac_handoff_sequence_dir(documents, seq) / f"{ESSAY}-final.docx",
        ["Harbour copy of the finished draft.", CONSTITUTION],
    )
    draft = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert draft["ok"] is True, draft
    assert draft["word_opened"] is True
    findings = draft["findings"]
    rows = [line.strip() for line in findings.splitlines() if line.strip()]
    assert rows[0] == NORTH_STAR
    assert "mark scheme" in rows[1].casefold()
    assert rows[2].startswith("Format:")
    assert "assignment" in rows[3].casefold()
    assert rows.index(CLAIM_CHECKS) > 3
    assert "Opened the saved Word file" in findings
    assert "Student copy of the finished draft." in findings
    assert f"Opened Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-final.docx." in findings
    assert "Harbour copy of the finished draft." in findings
    assert BOTH_PLACES in findings
    assert "Opened PDF paper.pdf." in findings
    assert "Claim checks against the opened PDFs." in findings
    stored = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored
    note = documents / ESSAY / f"{ESSAY}-findings.docx"
    assert note.is_file()
    assert (mac_handoff_sequence_dir(documents, seq) / f"{ESSAY}-findings.docx").is_file()
    file_text = "\n".join(paragraph.text for paragraph in Document(str(note)).paragraphs)
    assert BOTH_PLACES in file_text
    assert "Opened PDF paper.pdf." in file_text
    assert "Harbour copy of the finished draft." in file_text
    assert "Student copy of the finished draft." in file_text


def test_ac3_verdict_only_pass_does_not_clear(workspace):
    """A one-line or verdict-only stored PASS does not clear the Word file."""
    assert findings_note_clears("PASS") is False
    assert findings_note_clears("The independent review recorded a pass.") is False
    bare_north = (
        f"{NORTH_STAR}\n"
        "No mark scheme is on this module.\n"
        "Format: the brief does not name one.\n"
        "The draft does the assignment.\n"
    )
    assert findings_note_clears(bare_north) is False
    write_upload(workspace)
    _brief()
    seq = open_sequence()
    from essay_writer.research.research import essay_research_summary

    essay_research_summary(seq, "chokepoints", "preview", [marker_source()])
    essay_research_summary(
        seq,
        "chokepoints",
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    body = marker_pack()
    assert essay_pack_validate(seq, body, "preview")["ok"] is True
    assert essay_pack_validate(seq, body, "save")["stored"] is True
    state = load_state(seq)
    state["eqr"] = {
        "9": {"verdict": "PASS", "seat": "reviewer", "stage": "9", "findings": "PASS"},
        "6": {
            "verdict": "PASS",
            "seat": "reviewer",
            "stage": "6",
            "findings": "The independent review recorded a pass.",
        },
    }
    save_state(seq, state)
    from essay_writer.word.review import eqr_verdict

    assert eqr_verdict(seq, "9") is None
    assert eqr_verdict(seq, "6") is None
    waiting = essay_pack_render_word(seq, body, "preview", stage="6")
    assert waiting["wrote"] is False
    blocked = essay_pack_render_word(seq, body, "save", stage="6")
    assert blocked["wrote"] is False
    assert blocked["refused"] == "eqr"
    refused9 = essay_pack_render_word(seq, body, "save", stage="9")
    assert refused9["wrote"] is False
    assert refused9["refused"] == "stage"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").exists()


def test_ac4_documents_unmounted_refuses_without_inventing_a_file(workspace, monkeypatch):
    """Documents not mounted: refuse the findings file and do not invent one."""
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    _brief()
    seq = open_sequence()
    _student_word(seq, [CONSTITUTION + " [@S1]."])
    drafted = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert drafted["ok"] is True, drafted
    assert drafted["word_opened"] is True
    stored = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored
    findings_file = stored["findings_file"]
    assert findings_file["wrote"] is False
    assert findings_file["ok"] is False
    assert findings_file["refused"] == "documents"
    assert findings_file["reason"] == "mac-not-mounted"
    assert findings_file["place"] == ""
    ensure_word_refs(seq)
    final = write_stage10(seq)
    assert final["reason"] == "mac-not-mounted"
    assert final["findings_place"] == ""
    assert final["findings_file"]["refused"] == "documents"
    assert final["copied"] is False
    sequence_note = work_dir(seq) / "output" / f"{ESSAY}-findings.docx"
    assert sequence_note.is_file()
    assert findings_file.get("chat_docx", {}).get("name") == f"{ESSAY}-findings.docx"
    assert list(workspace.rglob("*findings.docx")) == [sequence_note]
    assert not (workspace / "Documents").exists()


def test_ac5_build_covered_reviewer_seat_writer_cannot_self_pass(workspace):
    """The writer server cannot self-pass. essay_review stays the reviewer seat."""
    assert "essay_review" not in HANDLERS
    assert set(REVIEW_HANDLERS).isdisjoint(HANDLERS)
    assert REVIEW_HANDLERS["essay_review"] is essay_review
    assert writer_clears_left() == 0
    settings = stage_settings("eqr")
    assert REVIEW_PROMPT in settings["rules"]
    assert (
        "the place the tool returns, in the project folder, not the stage 10 folder"
        in settings["rules"]
    )
    assert settings["fast"] is False
    grok = stage_launch("eqr")
    assert grok["source"] == "essay_writer.stages.stage_llm.stage_settings"
    assert "the place the tool returns, in the project folder, not the stage 10 folder" in " ".join(
        grok["command"]
    )
    assert grok["settings"]["rules"] == settings["rules"]
    reviewer = build_review_server()
    tools = list(reviewer._tool_manager.list_tools())
    assert [tool.name for tool in tools] == ["essay_review"]
    assert (
        "the place the tool returns, in the project folder, not the stage 10 folder"
        in tools[0].description
    )
    seq = open_sequence()
    refused = essay_review(seq, "9", "PASS", "save", seat="writer")
    assert refused["ok"] is False
    assert refused["refused"] == "seat"
    assert refused.get("stored") is not True


def _assert_matches_schema(payload: dict[str, object], schema: type) -> None:
    keys = set(payload)
    required = schema.__required_keys__
    allowed = required | schema.__optional_keys__
    assert required <= keys, f"missing keys {required - keys} for {schema.__name__}"
    assert keys <= allowed, f"unexpected keys {keys - allowed} for {schema.__name__}"


def test_review_record_typed_dicts_match_runtime_outputs(workspace, monkeypatch, tmp_path):
    """Exported review TypedDict schemas match the exact keys returned at runtime."""
    from essay_writer.word import review, review_state
    from essay_writer.word.review import (
        CopyShaEntry,
        EqrStageRecord,
        OpenedDocxRead,
        OpenedWordCopy,
        OpenedWordReport,
        SubmitUnlockReport,
        eqr_record,
        open_finished_word,
        read_submit_word,
        submit_pass_unlocked,
    )

    _read_docx = review_state.read_docx_report

    for name in (
        "CopyShaEntry",
        "EqrStageRecord",
        "OpenedDocxRead",
        "OpenedWordCopy",
        "OpenedWordReport",
        "SubmitUnlockReport",
    ):
        assert name in review.__all__

    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()

    missing_read = _read_docx(tmp_path / "absent.docx")
    _assert_matches_schema(missing_read, OpenedDocxRead)
    assert missing_read["opened"] is False

    corrupt_path = work_dir(seq) / "output" / f"{seq}.docx"
    corrupt_path.parent.mkdir(parents=True, exist_ok=True)
    corrupt_path.write_bytes(b"not a docx archive")
    unreadable_read = _read_docx(corrupt_path)
    _assert_matches_schema(unreadable_read, OpenedDocxRead)
    assert unreadable_read["unreadable"] is True

    unreadable_report = open_finished_word(seq, documents=documents)
    _assert_matches_schema(unreadable_report, OpenedWordReport)
    assert unreadable_report.get("unreadable") is True

    corrupt_path.unlink()
    absent_report = open_finished_word(seq, documents=documents)
    _assert_matches_schema(absent_report, OpenedWordReport)
    assert absent_report["opened"] is False

    locked = submit_pass_unlocked(seq)
    _assert_matches_schema(locked, SubmitUnlockReport)
    assert locked["unlocked"] is False

    student_path = _student_word(
        seq, ["Student copy of the finished draft.", CONSTITUTION + " [@S1]."]
    )
    _docx(
        mac_handoff_sequence_dir(documents, seq) / f"{ESSAY}-final.docx",
        ["Harbour copy of the finished draft.", CONSTITUTION],
    )

    valid_read = _read_docx(student_path)
    _assert_matches_schema(valid_read, OpenedDocxRead)
    assert valid_read["opened"] is True

    submit_read = read_submit_word(seq)
    _assert_matches_schema(submit_read, OpenedDocxRead)
    assert submit_read["citations"] is True

    opened_report = open_finished_word(seq, documents=documents)
    _assert_matches_schema(opened_report, OpenedWordReport)
    assert opened_report["opened"] is True
    assert len(opened_report["copies"]) == 2
    for copy_item in opened_report["copies"]:
        _assert_matches_schema(copy_item, OpenedWordCopy)
    copies_sha = opened_report.get("copies_sha256")
    assert isinstance(copies_sha, list) and len(copies_sha) == 2
    for digest_item in copies_sha:
        _assert_matches_schema(digest_item, CopyShaEntry)

    preview = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert preview["ok"] is True, preview
    saved = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
    assert saved["stored"] is True, saved

    record = eqr_record(seq, "9")
    assert record is not None
    _assert_matches_schema(record, EqrStageRecord)
    expected_stage9_keys = {
        "verdict",
        "seat",
        "stage",
        "at",
        "word_opened",
        "submit_sha256",
        "findings",
        "findings_place",
        "opened_places",
        "record_sha256",
        "top_band",
    }
    assert expected_stage9_keys <= set(record)

    unlocked = submit_pass_unlocked(seq)
    _assert_matches_schema(unlocked, SubmitUnlockReport)
    assert unlocked["unlocked"] is True


def test_stage6_pass_preview_requires_intact_draft_and_binds_draft_and_sources(
    workspace: Path,
) -> None:
    report_brief = f"Genre: report\nQuestion: {QUESTION}\n"
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(report_brief, encoding="utf-8")
    seq = open_sequence()

    # Refuses Stage 6 PASS preview without an opened Word file or intact Stage 5 draft.
    no_draft = essay_review(
        seq, "6", "PASS", "preview", constitution=f"This report answers {QUESTION}"
    )
    assert no_draft["ok"] is False
    assert no_draft["refused"] == "review"
    assert "not intact" in str(no_draft.get("reason") or "").casefold()

    look = f"This report explains how chokepoints constrain the corridor. {QUESTION}"
    plant_saved_draft(seq, look)
    sources_path = work_dir(seq) / "sources.json"
    sources_path.write_text('{"written": true, "entries": []}\n', encoding="utf-8")

    # Mutating the Stage 5 draft after preview must fail Confirm fingerprint verification.
    preview = essay_review(seq, "6", "PASS", "preview")
    assert preview["ok"] is True, preview
    note5 = note_path(seq, "5")
    note5.write_text(
        note5.read_text(encoding="utf-8").replace(look, look + " Swapped sentence.", 1),
        encoding="utf-8",
    )
    swapped_save = essay_review(seq, "6", "PASS", "save")
    assert swapped_save["stored"] is not True
    assert swapped_save["refused"] == "preview"

    # Mutating sources.json after preview must also fail Confirm fingerprint verification.
    plant_saved_draft(seq, look)
    preview2 = essay_review(seq, "6", "PASS", "preview")
    assert preview2["ok"] is True, preview2
    sources_path.write_text('{"written": true, "entries": [{"id": "X"}]}\n', encoding="utf-8")
    swapped_sources = essay_review(seq, "6", "PASS", "save")
    assert swapped_sources["stored"] is not True
    assert swapped_sources["refused"] == "preview"


def test_stage6_confirm_requires_stage6_eqr_pass(workspace: Path) -> None:
    report_brief = f"Genre: report\nQuestion: {QUESTION}\n"
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(report_brief, encoding="utf-8")
    seq = open_sequence()

    for stage in STAGE_ORDER:
        if stage == "6":
            break
        look = f"This report answers {QUESTION} Sentence for stage {stage}."
        draft = essay_stage(seq, stage, "preview", look)
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            continue
        saved = essay_stage(seq, stage, "save", look, **picked(draft))
        assert saved["stored"] is True, saved

    draft6 = essay_stage(seq, "6", "preview", f"Stage 6 preview. {QUESTION}")
    assert draft6["ok"] is True, draft6

    # Missing EQR PASS refuses Stage 6 confirmation and keeps pointer at 6.
    blocked_missing = essay_stage(seq, "6", "save", **picked(draft6))
    assert blocked_missing["ok"] is False
    assert blocked_missing["refused"] == "eqr"
    assert load_pointer(seq)["current"] == "6"

    # EQR FAIL also keeps Stage 6 blocked from advancing to Stage 7.
    assert essay_review(seq, "6", "FAIL", "preview")["ok"] is True
    assert essay_review(seq, "6", "FAIL", "save")["stored"] is True
    blocked_fail = essay_stage(seq, "6", "save", **picked(draft6))
    assert blocked_fail["ok"] is False
    assert blocked_fail["refused"] == "eqr"
    assert load_pointer(seq)["current"] == "6"

    # Recording a Stage 6 PASS lets Stage 6 confirm advance cleanly to Stage 7.
    assert essay_review(seq, "6", "PASS", "preview")["ok"] is True
    assert essay_review(seq, "6", "PASS", "save")["stored"] is True
    confirmed6 = essay_stage(seq, "6", "save", **picked(draft6))
    assert confirmed6["stored"] is True, confirmed6
    assert load_pointer(seq)["current"] == "7"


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

    from essay_writer.word import review_state

    doc.save(str(docx_path))
    parsed = review_state.read_docx_report(docx_path)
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

    opened = review_mod.open_finished_word(seq, documents=docs_dir)
    assert opened["text"] == "Plain text only."
    assert opened["has_citation_fields"] is False
    assert len(opened["copies_sha256"]) == 2
