"""Student chat paths and speech locks."""

from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    confirm_download_words,
    open_sequence,
    source,
    write_upload,
)

from essay_writer.paths import student_chat_path
from essay_writer.prompt_loader import text as prompt_text
from essay_writer.research.research import essay_research_summary
from essay_writer.server import INSTRUCTIONS
from essay_writer.specialists.grok_bot import CHECKLIST_WALK
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.student_voice import say, speak
from essay_writer.tools import DOORS

MCP_DOWN_SPEECH = prompt_text("chat/chat.md", "mcp_down_speech")

JOURNAL_TEXT = (
    "Smith, J. (2020) Chokepoints and crude. Maritime Policy 12(3) pp. 4-9. doi:10.1000/strait\n"
    "The Strait handles a large share of flows.\n"
)


def _docx(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def test_student_chat_path_never_shows_tilde_internal_volume_or_ssd(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/student")
    monkeypatch.setattr(Path, "home", lambda: Path("/Users/student"))
    assert "~/" not in student_chat_path("~/Documents/Essays/MOD1004AA")
    assert student_chat_path("~/Documents/Essays/MOD1004AA") == "Documents/Essays/MOD1004AA"
    assert student_chat_path("/Users/student/Documents/work") == "Documents/work"
    assert student_chat_path("/Users/student/my-app") == "a folder you named on this computer"
    assert "ResearchDrive" not in student_chat_path("/Volumes/ResearchDrive/out/essay.docx")
    assert (
        student_chat_path("/Volumes/ResearchDrive/out/essay.docx")
        == "a folder you named on this computer"
    )
    assert student_chat_path("/Volumes/ArchiveDrive/app") == "a folder you named on this computer"
    spoken = say("Save copies under ~/Documents/zips and /Volumes/ResearchDrive/out.zip")
    assert "~/" not in spoken
    assert "ResearchDrive" not in spoken
    assert "Documents/zips" in spoken


def test_speak_scrubs_path_fields(monkeypatch):
    monkeypatch.setenv("HOME", "/Users/student")
    body = speak(
        {
            "ok": True,
            "app_path": "/Volumes/ResearchDrive/app",
            "localPaths": ["~/Documents/paper.zip"],
        }
    )
    assert body["app_path"] == "a folder you named on this computer"
    assert body["localPaths"] == ["Documents/paper.zip"]


def test_checklist_walk_and_instructions_carry_path_speech():
    assert "Student chat never shows ~/…" in CHECKLIST_WALK
    assert MCP_DOWN_SPEECH in INSTRUCTIONS
    assert "hand-write annotation.docx" in INSTRUCTIONS
    assert "option C: Download leftovers first" in INSTRUCTIONS
    overlay_4a = stage_settings("annotated-bibliography")["prompt_overlay"]
    assert "leftovers only" in overlay_4a.casefold()
    assert "speech only" in overlay_4a
    overlay_4b = stage_settings("critical-review")["prompt_overlay"]
    assert "option C: Download leftovers first" in overlay_4b
    overlay_5 = stage_settings("5")["prompt_overlay"]
    assert "Do not set the conclusion label" not in overlay_5
    assert "independent re-review" in overlay_5.casefold()
    summary = next(
        door["description"] for door in DOORS if door["tool"] == "essay_research_summary"
    )
    assert "leftovers only" in summary.casefold()


def test_4a_download_list_is_leftovers_not_annotation_repeat(workspace):
    write_upload(workspace, text=JOURNAL_TEXT)
    seq = open_sequence()
    ann = (
        "Smith (2020) argues the corridor is narrow. "
        'The paper says "The Strait handles a large share of flows."'
    )
    row = source()
    row["annotation"] = ann
    confirm_download_words(seq, "Chokepoints crude")
    essay_research_summary(seq, TOPIC, "preview", [row])
    confirmed = essay_research_summary(
        seq, TOPIC, "save", [row], previewFingerprint=card_digest_for(seq, "essay_research_summary")
    )
    assert confirmed["stored"] is True
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    listed = _docx(folder / "download-list.docx")
    assert "Leftovers only" in listed
    assert "Still needs a PDF" in listed
    assert "Chokepoints and crude" in listed
    assert "Annotated bibliography" not in listed
    assert "No failed download is waiting" not in listed
    assert "listed in the annotation" not in listed.casefold()
