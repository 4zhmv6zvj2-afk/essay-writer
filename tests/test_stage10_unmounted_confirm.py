"""Last-step Confirm writes the essay Word file when Documents is not on this computer.

The waiting card already keeps the file in this chat. A missing Mac Documents
folder must not refuse the save and leave the sequence without that Word file.
Build covered: both shells share essay.stage and the stage 10 write.
"""

import json
from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    mac_handoff_sequence_dir,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_saved_draft,
)

from essay_writer.build_office import stage_launch
from essay_writer.cursor_office import cursor_stage_launch
from essay_writer.paths import essay_dir, module_code, work_dir
from essay_writer.setup import SHELL_CURSOR, SHELL_GROK_BUILD
from essay_writer.shells import cursor_shell, front_office
from essay_writer.specialists.grok_bot import basics_pass_lines
from essay_writer.stage_llm import stage_settings
from essay_writer.stage_run import essay_stage
from essay_writer.stage_state import load_pointer

DRAFT = "The corridor depends on a narrow strait (Smith, 2020)."
BRIEF = (
    "Genre: report\n"
    "Assignment title: Individual report\n"
    "Module title: Supply chain\n"
    "Module code: MOD1004AA\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Title page: module title, module code, assignment title, and the word count.\n"
)


def _brief() -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(BRIEF, encoding="utf-8")


def _park(seq: str) -> None:
    pointer = load_pointer(seq)
    pointer["current"] = "10"
    pointer["saved"] = ["1", "2", "3", "4a", "4b", "5", "6", "7", "8", "9"]
    pointer["closed"] = False
    pointer["chain_armed"] = False
    pointer["waiting_stage"] = "10"
    pointer["waiting_digest"] = None
    pointer["room_grant"] = None
    pointer["room_lock"] = False
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")


def _bibliography(seq: str) -> None:
    """The only Word files before the last step: annotation and the download list."""
    folder = work_dir(seq) / "output"
    folder.mkdir(parents=True, exist_ok=True)
    for name, line in (
        ("annotation.docx", "Smith, J. (2020) 'Chokepoints and crude'."),
        ("download-list.docx", "One leftover paper is not in the zip."),
    ):
        document = Document()
        document.add_paragraph(line)
        document.save(str(folder / name))


def _docx_names(seq: str) -> list[str]:
    folder = work_dir(seq) / "output"
    if not folder.is_dir():
        return []
    return sorted(path.name for path in folder.rglob("*.docx") if path.is_file())


def _text(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def _ready(monkeypatch, documents: Path | None) -> tuple[str, dict]:
    if documents is None:
        monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    else:
        documents.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()
    plant_gathered_source(seq)
    _park(seq)
    plant_saved_draft(seq, DRAFT)
    _bibliography(seq)
    assert _docx_names(seq) == ["annotation.docx", "download-list.docx"]
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    look = "\n".join(basics_pass_lines(seq)) + "\nThe final file is ready."
    draft = essay_stage(seq, "10", "draft", look)
    assert draft["ok"] is True, draft
    card = draft["card"]
    assert card["deliver"] == "chat"
    assert card["stage"] == "10"
    return seq, draft


def test_ac1_unmounted_confirm_writes_the_essay_into_the_sequence(workspace, monkeypatch):
    """No Documents folder: Confirm still writes the essay Word file into the sequence."""
    seq, draft = _ready(monkeypatch, None)
    saved = essay_stage(seq, "10", "confirm", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert saved.get("waiting_confirm") is not True
    assert saved.get("reason") != "mac-not-mounted"
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    final = work_dir(seq) / "output" / f"{module_code(seq)}-10" / f"{module_code(seq)}-final.docx"
    assert essay.is_file()
    assert final.is_file()
    assert final.read_bytes() == essay.read_bytes()
    assert "narrow strait" in _text(essay)
    assert "annotation.docx" in _docx_names(seq)
    assert "download-list.docx" in _docx_names(seq)
    chat = saved["delivery"]["word"]
    assert chat["deliver"] == "chat"
    assert chat["name"]
    assert not (workspace / "Documents").exists()
    spoken = str(saved.get("next") or "")
    assert "Documents/" not in spoken
    assert "this chat" in spoken
    assert "sequence" in spoken
    assert load_pointer(seq)["closed"] is True
    assert "10" in load_pointer(seq)["saved"]


def test_ac2_mounted_documents_still_copies_the_final(workspace, monkeypatch, tmp_path):
    """A Documents folder that is already here still receives the Mac copy."""
    documents = tmp_path / "Documents"
    seq, draft = _ready(monkeypatch, documents)
    saved = essay_stage(seq, "10", "confirm", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    copied = mac_handoff_sequence_dir(documents, seq) / f"{module_code(seq)}-final.docx"
    assert essay.is_file()
    assert copied.is_file()
    assert copied.read_bytes() == essay.read_bytes()
    assert "narrow strait" in _text(copied)
    assert saved["final_word"]["copied"] is True
    assert workspace is not None


def test_build_covered_both_shells_share_the_last_step_write(monkeypatch):
    """Build covered. Both shells share the last-step door and its rules."""
    assert cursor_shell()["handlers"]["essay.stage"] is front_office()["handlers"]["essay.stage"]
    assert cursor_shell()["handlers"]["essay.stage"] is essay_stage
    monkeypatch.setattr("essay_writer.setup.persisted_shell", lambda: SHELL_CURSOR)
    cursor = cursor_stage_launch("10")
    monkeypatch.setattr("essay_writer.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    build = stage_launch("10")
    assert (
        cursor["settings"]["rules"] == build["settings"]["rules"] == stage_settings("10")["rules"]
    )
