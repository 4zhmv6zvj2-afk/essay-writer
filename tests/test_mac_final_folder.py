"""Final Word folder: Mac handoff when configured, project-10 as the fallback.

The findings chat path names the project file. A copy also lands in the
sequence folder with the final Word. Stable ids: AC1–AC5.
"""

from pathlib import Path

from docx import Document
from helpers import ESSAY, ensure_word_refs, mac_handoff_sequence_dir, open_sequence

from essay_writer.prompt_loader import text
from essay_writer.stages.late_chain import write_stage10
from essay_writer.word.review import essay_review
from essay_writer.workspace.paths import essay_dir, student_chat_path, work_dir
from essay_writer.workspace.user_place import comments_place, final_place, findings_place

QUESTION = "How do chokepoints constrain the corridor?"
CONSTITUTION = f"This is a report. {QUESTION}"
REPO = Path(__file__).resolve().parents[1]


def _brief() -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        f"Genre: report\nQuestion: {QUESTION}\n",
        encoding="utf-8",
    )


def _student_word(seq: str) -> None:
    path = work_dir(seq) / "output" / f"{seq}.docx"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    document.add_paragraph(CONSTITUTION + " [@S1].")
    document.add_paragraph("Student copy of the finished draft.")
    document.save(str(path))


def _pass_review(seq: str) -> None:
    draft = essay_review(seq, "9", "PASS", "preview", constitution=CONSTITUTION)
    assert draft["ok"] is True, draft
    stored = essay_review(seq, "9", "PASS", "save", constitution=CONSTITUTION)
    assert stored["stored"] is True, stored


def test_configured_handoff_names_the_essay_bot_folder(workspace, monkeypatch, tmp_path):
    """AC1. The sequence folder keeps a findings copy. The chat names the project file."""
    handoff = tmp_path / "Documents" / "Essay Bot"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(handoff))
    _brief()
    seq = open_sequence()
    _student_word(seq)
    _pass_review(seq)
    ensure_word_refs(seq)
    final = write_stage10(seq)
    project_findings = handoff / ESSAY / f"{ESSAY}-findings.docx"
    sequence = mac_handoff_sequence_dir(handoff, seq)
    spoken_final = f"Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-final.docx"
    spoken_notes = f"Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-comments.docx"
    spoken_findings = f"Documents/Essay Bot/{ESSAY}/{ESSAY}-findings.docx"
    assert final["copied"] is True, final
    assert final_place(seq) == spoken_final
    assert comments_place(seq) == spoken_notes
    assert final["place"] == spoken_final
    assert (sequence / f"{ESSAY}-final.docx").is_file()
    assert (sequence / f"{ESSAY}-comments.docx").is_file()
    assert (sequence / f"{ESSAY}-findings.docx").is_file()
    assert project_findings.is_file()
    assert not (handoff / f"{ESSAY}-10").exists()
    assert findings_place(seq) == spoken_findings
    assert final["findings_place"] == spoken_findings
    assert findings_place(seq) != f"Documents/{ESSAY}/{ESSAY}-findings.docx"


def test_fallback_uses_project_10_when_no_handoff(workspace, monkeypatch, tmp_path):
    """AC2. With no Mac handoff, Documents/<project>-10/ is the folder the tool returns."""
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.first_run_mac.mac_deliverables_dir", lambda **_kwargs: None
    )
    documents = tmp_path / "Documents"
    documents.mkdir()
    _brief()
    seq = open_sequence()
    _student_word(seq)
    _pass_review(seq)
    ensure_word_refs(seq)
    final = write_stage10(seq, documents=documents)
    spoken_final = f"Documents/{ESSAY}-10/{ESSAY}-final.docx"
    spoken_notes = f"Documents/{ESSAY}-10/{ESSAY}-comments.docx"
    folder = documents / f"{ESSAY}-10"
    assert final["copied"] is True, final
    assert final_place(seq) == spoken_final
    assert comments_place(seq) == spoken_notes
    assert final["place"] == spoken_final
    assert (folder / f"{ESSAY}-final.docx").is_file()
    assert (folder / f"{ESSAY}-comments.docx").is_file()
    assert not (documents / "Essay Bot").exists()


def test_ac3_stage10_prompt_names_the_returned_folder_not_a_hardcoded_path():
    """AC3. Stage 10 does not hardcode a Documents path the tool may not produce."""
    stage = text("stages/10.md", "shared")
    assert "Documents/<project>-10/" not in stage
    assert "folder the tool returns" in stage
    helper = (REPO / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    assert "Documents/<project>-10/" not in helper
    assert "folder the tool returns" in helper


def test_ac4_fallback_findings_path_names_the_passed_documents_folder(tmp_path, monkeypatch):
    """AC4. findings_place names Documents/<project>/ when that folder is passed."""
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    documents = tmp_path / "Documents"
    documents.mkdir()
    assert findings_place(ESSAY, documents=documents) == f"Documents/{ESSAY}/{ESSAY}-findings.docx"


def test_ac5_custom_mac_dir_is_not_spoken_as_essay_bot(tmp_path, monkeypatch):
    """AC5. A Mac folder other than Documents/Essay Bot is named from that folder."""
    named = tmp_path / "Documents" / "Course Copies"
    named.mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(named))
    assert findings_place(ESSAY) == f"Documents/Course Copies/{ESSAY}/{ESSAY}-findings.docx"
    custom = tmp_path / "Course Copies"
    custom.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(custom))
    tail = f"{ESSAY}/{ESSAY}-findings.docx"
    spoken = findings_place(ESSAY)
    assert spoken == student_chat_path((custom / tail).as_posix())
    assert "Essay Bot" not in spoken
    assert not spoken.startswith("Documents/")
