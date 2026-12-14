"""Final Word folder places: Mac handoff when configured, project-10 as the fallback."""

from pathlib import Path

from helpers import ESSAY, open_sequence

from essay_writer.workspace.paths import student_chat_path
from essay_writer.workspace.user_place import comments_place, final_place, findings_place

REPO = Path(__file__).resolve().parents[1]


def test_configured_handoff_names_the_essay_bot_folder(workspace, monkeypatch, tmp_path):
    """AC1. Configured Mac handoff names Documents/Essay Bot/<module>/<seq>/."""
    handoff = tmp_path / "Documents" / "Essay Bot"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(handoff))
    seq = open_sequence()
    assert final_place(seq) == f"Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-final.docx"
    assert comments_place(seq) == f"Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-comments.docx"
    assert findings_place(seq) == f"Documents/Essay Bot/{ESSAY}/{ESSAY}-findings.docx"
    assert findings_place(seq) != f"Documents/{ESSAY}/{ESSAY}-findings.docx"


def test_fallback_uses_project_10_when_no_handoff(workspace, monkeypatch, tmp_path):
    """AC2. With no Mac handoff, Documents/<project>-10/ is the folder returned."""
    monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    monkeypatch.setattr(
        "essay_writer.install.mac_handoff.mac_deliverables_dir", lambda **_kwargs: None
    )
    seq = open_sequence()
    assert final_place(seq) == f"Documents/{ESSAY}-10/{ESSAY}-final.docx"
    assert comments_place(seq) == f"Documents/{ESSAY}-10/{ESSAY}-comments.docx"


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
