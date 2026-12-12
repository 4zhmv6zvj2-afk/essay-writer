"""Blocked shape locks."""

import json
from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    TOPIC,
    add_page_number_footer,
    card_digest_for,
    mac_handoff_sequence_dir,
    marker_pack,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_stage6_pass_record,
    write_upload,
)

from essay_writer.citations.not_in_sources import gather_source
from essay_writer.research.databases import database_view, names_from_brief, remember_databases
from essay_writer.research.research import essay_research_summary
from essay_writer.specialists.grok_bot import CHECKLIST_WALK
from essay_writer.stages.late_chain import next_run
from essay_writer.stages.stage7 import claim_delta, note_edits, note_questions
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import blank_pointer, load_pointer
from essay_writer.stages.writing_basics import CHECKLISTS
from essay_writer.student_voice import say
from essay_writer.word.review import essay_review
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word
from essay_writer.workspace.files import essay_originals
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.user_place import CHAT_PLACE, NAMED_PLACE, chat_place

REPO = Path(__file__).resolve().parents[1]
STAGES = ("1", "2", "3", "annotated-bibliography", "critical-review", "5", "6", "7", "8", "9", "10")
BEFORE = (
    "GHG means greenhouse gases. "
    "Available at: doi:10.1000/abc. "
    "The firm cut emissions in 2024. "
    "The limit is the sample year."
)
AFTER = (
    "GHG means greenhouse gas. "
    "Available at: doi:10.1000/def. "
    "The firm cut emissions in 2023. "
    "The limit is one site."
)


def _advance(seq: str, stop: str, look: str = "Kept.") -> dict:
    last: dict = {}
    for stage in STAGES:
        if stage == stop:
            return last
        draft = essay_stage(
            seq, stage, "preview", f"{look} This sentence belongs to stage {stage}."
        )
        assert draft["ok"] is True, draft
        if stage == "annotated-bibliography":
            plant_gathered_source(seq)
        if stage == "5":
            assert draft["stored"] is True, draft
            last = draft
            continue
        if stage == "6":
            plant_stage6_pass_record(seq)
        last = essay_stage(seq, stage, "save", look, **picked(draft))
        assert last["ok"] is True, last
    return last


def _write_docx(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    for sentence in text.split(". "):
        line = sentence.strip()
        if not line:
            continue
        if not line.endswith("."):
            line += "."
        document.add_paragraph(line)
    document.save(str(path))


def test_user_facing_place_and_stage6_master(workspace):
    assert chat_place(None) == CHAT_PLACE
    assert chat_place("~/Documents/Essays/MOD1004AA") == "Documents/Essays/MOD1004AA"
    assert chat_place("/Volumes/ResearchDrive/out") == NAMED_PLACE
    assert chat_place("/Volumes/ArchiveDrive/notes/foo") == NAMED_PLACE
    assert chat_place("/Users/student/BackupDrive/notes") == NAMED_PLACE
    spoken = say(f"The place is {CHAT_PLACE}.")
    assert CHAT_PLACE in spoken
    assert "ResearchDrive" not in spoken
    assert CHECKLIST_WALK.index("never shows") < CHECKLIST_WALK.index(f"the place is {CHAT_PLACE}")
    overlay = stage_settings("6")["prompt_overlay"]
    assert "first read uses chat delivery, or a folder the student already named" in overlay
    assert CHAT_PLACE in overlay
    assert "missing or renamed" in overlay
    assert "Do not guess" in overlay
    assert "invent-forbid" not in (overlay).casefold()

    seq = open_sequence()
    saved6 = _advance(seq, "6")
    assert saved6["stage"] == "5"
    output = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    _write_docx(output / "renamed-draft.docx", "The firm cut emissions in 2024.")
    asked = essay_stage(seq, "6", "preview", "Kept.")
    assert asked["ok"] is True
    assert asked["master_ask"] is True
    assert asked["place"] == CHAT_PLACE
    assert asked["choices"] == ["renamed-draft.docx"]
    assert "chain_started" not in asked
    assert "next_run" not in asked
    blocked = essay_stage(seq, "6", "save", "Kept.", **picked(asked))
    assert blocked["ok"] is False
    assert blocked["refused"] == "master"
    assert blocked["choices"] == ["renamed-draft.docx"]
    assert CHAT_PLACE in blocked["reason"]
    assert "ResearchDrive" not in blocked["reason"]
    assert "SSD" not in blocked["reason"]
    named = essay_stage(seq, "6", "preview", "Kept.", master="renamed-draft.docx")
    assert named["ok"] is True
    assert named["master_ask"] is False
    plant_stage6_pass_record(seq)
    kept = essay_stage(seq, "6", "save", "Kept.", master="renamed-draft.docx", **picked(named))
    assert kept["ok"] is True
    assert kept["current"] == "7"
    assert "chain_started" not in kept
    assert "next_run" not in kept


def test_brief_named_database_and_student_file_slot(workspace):
    folder = workspace / "Essay-writer" / ESSAY
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Databases: Statista, Lloyd's List, and Clarksons.\nThe library list also names scopus.\n",
        encoding="utf-8",
    )
    assert names_from_brief((folder / "brief.md").read_text(encoding="utf-8")) == [
        "Statista",
        "Lloyd's List",
        "Clarksons",
        "scopus",
    ]
    seq = open_sequence()
    listed = essay_originals(seq, "list")
    assert listed["databases"]["names"] == ["Statista", "Lloyd's List", "Clarksons", "scopus"]
    assert listed["databases"]["slot"] == "student-held file"
    assert listed["databases"]["path_stored"] is False
    remembered = remember_databases(seq, "/Volumes/ResearchDrive/secret/statista.csv")
    assert remembered["held_file"] == "statista.csv"
    assert remembered["path_stored"] is False
    stored = json.loads(
        (
            workspace / "Essay-writer" / ESSAY / "versions" / "1" / "tracking" / "databases.json"
        ).read_text(encoding="utf-8")
    )
    dumped = json.dumps(stored)
    assert "ResearchDrive" not in dumped
    assert "secret" not in dumped
    assert stored["path_stored"] is False
    assert database_view(seq)["held_file"] == "statista.csv"
    _item, issues = gather_source(seq, {"database": "scopus", "origin": "upload"}, 0)
    assert issues[0]["code"] == "not-in-sources"
    stage1 = stage_settings("1")["prompt_overlay"]
    stage4 = stage_settings("annotated-bibliography")["prompt_overlay"]
    assert "slot for a file the student holds" in stage1
    assert "not a look-up" in stage4
    assert "Inditex" not in stage1


def test_stage7_asks_then_edits_and_lists_every_claim(workspace):
    from essay_writer.stages.stage7 import load_stage7, save_stage7

    seq = open_sequence()
    _advance(seq, "7")
    opened = essay_stage(seq, "7", "preview", "Kept. This sentence belongs to stage 7.")
    assert opened["card"]["stage"] == "7"
    assert opened["questions"]
    assert load_stage7(seq).get("asked") is True
    record = load_stage7(seq)
    record["asked"] = False
    save_stage7(seq, record)
    early = essay_stage(
        seq,
        "7",
        "preview",
        "Kept.",
        answers="Use the later year.",
        edited=AFTER,
        webCheck={"currency": True, "tone": True},
    )
    assert early["ok"] is False
    assert "Ask" in early["reason"]
    asked = essay_stage(seq, "7", "preview", "Kept.")
    assert asked["ok"] is True
    assert asked["file_work"] == "chat"
    assert "chain_started" not in asked
    assert "next_run" not in asked
    assert len(asked["questions"]) >= 4
    output = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    _write_docx(output, BEFORE)
    thin = essay_stage(
        seq,
        "7",
        "preview",
        "Kept.",
        answers="Use the later year.",
        edited=AFTER,
        webCheck={"currency": True},
    )
    assert thin["ok"] is False
    edit = essay_stage(
        seq,
        "7",
        "preview",
        "Kept.",
        answers="Use 2023 and one site.",
        edited=AFTER,
        webCheck={"currency": True, "tone": True},
    )
    assert edit["ok"] is True, edit
    assert edit["file_work"] == "chat"
    delta = edit["delta"]
    assert "The firm cut emissions in 2024." in delta
    assert "The limit is the sample year." in delta
    assert "The firm cut emissions in 2023." in delta
    assert "The limit is one site." in delta
    assert all("means" not in line.casefold() for line in delta)
    assert all("doi:" not in line.casefold() for line in delta)
    saved = essay_stage(
        seq,
        "7",
        "save",
        "Kept.",
        answers="Use 2023 and one site.",
        edited=AFTER,
        webCheck={"currency": True, "tone": True},
        **picked(edit),
    )
    assert saved["ok"] is True, saved
    assert saved["current"] == "8"
    assert saved["executed_runs"] == ["7"]
    assert saved["next_run"] == {
        "stage": "8",
        "run": "edit",
        "separate": True,
        "runs_in_this_step": 1,
    }
    assert "chain_armed" not in saved
    assert "chain_armed" not in load_pointer(seq)
    overlay = stage_settings("7")["prompt_overlay"]
    rules = stage_settings("7")["rules"]
    assert overlay.index("asks questions and edits from the student's answers") < overlay.index(
        "delta lists every sentence"
    )
    assert "The chat reads the stage 6 draft" in rules
    assert "Grok Build does heavy file work only" in rules
    assert "invent-forbid" not in ("\n".join(CHECKLISTS["7"])).casefold()
    only_gloss = claim_delta("GHG means greenhouse gases.", "GHG means greenhouse gas.")
    assert only_gloss == []


def test_split_chain_shows_blocked_review_then_final_word(workspace, monkeypatch):
    documents = workspace / "Documents"
    documents.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    seq = open_sequence()
    stage6 = _advance(seq, "7")
    assert "chain_started" not in stage6
    assert "next_run" not in stage6
    output = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    _write_docx(output, BEFORE + " [@S1] supports the corridor.")
    doc = Document(str(output))
    doc.add_heading("References", level=1)
    ref = doc.add_paragraph()
    ref.add_run("Smith, J. (2020) ")
    ref.add_run("Chokepoints and crude").italic = True
    ref.add_run(", Maritime Policy, 12(3), pp. 4-9.")
    add_page_number_footer(doc)
    doc.save(str(output))
    essay_stage(seq, "7", "preview", "Kept.")
    web = {"currency": True, "clarity": True}
    edited = essay_stage(
        seq, "7", "preview", "Kept.", answers="Use 2023 and one site.", edited=AFTER, webCheck=web
    )
    saved7 = essay_stage(
        seq,
        "7",
        "save",
        "Kept.",
        answers="Use 2023 and one site.",
        edited=AFTER,
        webCheck=web,
        **picked(edited),
    )
    assert saved7["current"] == "8"
    quiet = essay_stage(seq, "8", "preview", "Kept. This sentence belongs to stage 8.")
    assert quiet["ok"] is True
    assert quiet["stored"] is False
    assert "Open the Confirm card to save Edit and redraft" in quiet["next"]
    assert "Not yet" in quiet["next"]
    assert "Say yes" not in quiet["next"]
    assert quiet["card"]["actions"][0]["label"] == "Confirm"
    saved8 = essay_stage(seq, "8", "save", "Kept.", **picked(quiet))
    assert saved8["current"] == "9"
    assert saved8["executed_runs"] == ["8"]
    assert saved8["next_run"]["stage"] == "9"
    assert saved8["next_run"]["runs_in_this_step"] == 1
    assert "10" not in saved8["executed_runs"]
    saved9 = essay_stage(seq, "9", "preview", "Kept.")
    assert saved9["stored"] is False
    kept9 = essay_stage(seq, "9", "save", "Kept.", **picked(saved9))
    assert kept9["current"] == "10"
    assert kept9["blocked"] is True
    assert kept9["eqr"] == "missing"
    assert kept9["next_run"]["run"] == "review"
    assert "independent review" in kept9["next"].casefold()
    drafted10 = essay_stage(seq, "10", "preview", "Kept. This sentence belongs to stage 10.")
    blocked = essay_stage(seq, "10", "save", "Kept.", **picked(drafted10))
    assert blocked["ok"] is False
    assert blocked["refused"] == "eqr"
    assert blocked["blocked"] is True
    assert not (mac_handoff_sequence_dir(documents, seq) / f"{ESSAY}-final.docx").exists()
    essay_review(seq, "9", "PASS", "preview")
    essay_review(seq, "9", "PASS", "save")
    from helpers import with_word_references

    from essay_writer.workspace.state import load_state, save_state

    state = load_state(seq)
    state["saved_pack"] = with_word_references(
        {
            "essay_id": seq,
            "referencing": "harvard",
            "conclusion": "noted",
            "sections": [{"heading": "Draft", "body": "Draft text for Word."}],
        }
    )
    save_state(seq, state)
    final = essay_stage(seq, "10", "save", "Kept.", **picked(drafted10))
    assert final["ok"] is True, final
    assert final["stored"] is True
    assert final["submitted"] is False
    assert final["place"] == f"Documents/Essay Bot/{ESSAY}/{seq}/{ESSAY}-final.docx"
    assert final["place"] in final["next"]
    assert "first-draft.md" not in final["next"]
    assert str(documents) not in final["next"]
    folder = mac_handoff_sequence_dir(documents, seq)
    assert (folder / f"{ESSAY}-final.docx").is_file()
    assert (folder / f"{ESSAY}-comments.docx").is_file()
    assert f"{seq}.docx" != f"{ESSAY}-final.docx"
    comments = "\n".join(
        paragraph.text for paragraph in Document(str(folder / f"{ESSAY}-comments.docx")).paragraphs
    )
    assert "independent review" in comments.casefold()
    assert "2024" in comments or "sample year" in comments


def test_word_save_rewrites_sequence_draft_note(workspace):
    write_upload(workspace)
    # The shared splitter now keeps short bibliography lines in the upload.
    # The exact bibliography line would match its Word reference-list copy and
    # count as an unquoted copy, so this fixture gathers the same author,
    # title, and quote in prose instead.
    write_upload(
        workspace,
        text="Smith, J. (2020) 'Chokepoints and crude'. The Strait handles a large share of flows.\n",
    )
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text(
        "Genre: report\nQuestion: How do chokepoints constrain the corridor?\n",
        encoding="utf-8",
    )
    payload = marker_pack()
    essay_pack_validate(seq, payload, "preview")
    essay_pack_validate(seq, payload, "save")
    note = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "first-draft.md"
    missing = essay_pack_render_word(seq, payload, "preview", stage="7")
    assert missing["ok"] is False
    assert not note.exists()
    plant_stage6_pass_record(seq)
    note_questions(seq)
    note_edits(
        seq,
        answers="Keep the corridor claim.",
        edited="The corridor claim stays.",
        web_check={"currency": True, "tone": True},
    )
    essay_pack_render_word(seq, payload, "preview", stage="7")
    written7 = essay_pack_render_word(seq, payload, "save", stage="7")
    assert written7["wrote"] is True
    assert written7["file_work"] == "grok_build"
    assert written7["draft_note_rewritten"] is True
    assert note.is_file()
    assert "first-draft.md" not in written7["next"]
    assert "Introduction" in note.read_text(encoding="utf-8")
    note_text = "This is a report. How do chokepoints constrain the corridor?"
    essay_review(seq, "9", "PASS", "preview", constitution=note_text)
    essay_review(seq, "9", "PASS", "save", constitution=note_text)
    note.write_text("stale\n", encoding="utf-8")
    preview9 = essay_pack_render_word(seq, payload, "preview", stage="9")
    assert preview9["refused"] == "stage"
    assert preview9["wrote"] is False
    written9 = essay_pack_render_word(seq, payload, "save", stage="9")
    assert written9["ok"] is False
    assert written9["refused"] == "stage"
    assert written9["wrote"] is False
    assert " ".join(("references", "confirm")) not in json.dumps(written9).casefold()
    assert note.read_text(encoding="utf-8") == "stale\n"
    assert "first-draft.md" not in written9["next"]
    assert "versions/" not in written9["next"]


def test_helpers_keep_the_stage6_question_line():
    helpers = (REPO / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    assert "invent-forbid" not in (helpers).casefold()
    assert "Stage 7 asks questions and edits from the student's answers." in helpers
    assert "Cursor" not in helpers
    assert "Grok Bot" not in helpers


def test_late_chain_runs_and_legacy_pointer_drop_without_chain_armed(workspace):
    seq = open_sequence()
    assert "chain_armed" not in blank_pointer()
    assert next_run(seq, "6") is None
    assert next_run(seq, "7") == {
        "stage": "8",
        "run": "edit",
        "separate": True,
        "runs_in_this_step": 1,
    }
    assert next_run(seq, "8") == {
        "stage": "9",
        "run": "references",
        "separate": True,
        "runs_in_this_step": 1,
    }
    assert next_run(seq, "9") == {
        "stage": "9",
        "run": "review",
        "separate": True,
        "runs_in_this_step": 1,
        "blocked": True,
        "eqr": "missing",
    }

    pointer_path = work_dir(seq) / "tracking" / "stage.json"
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    legacy = {
        **blank_pointer(),
        "current": "10",
        "saved": [stage for stage in STAGES if stage != "10"],
        "chain_armed": True,
    }
    pointer_path.write_text(json.dumps(legacy, indent=2) + "\n", encoding="utf-8")
    before = pointer_path.read_bytes()
    loaded = load_pointer(seq)
    assert "chain_armed" not in loaded
    assert pointer_path.read_bytes() == before

    draft10 = essay_stage(seq, "10", "preview", "Kept. This sentence belongs to stage 10.")
    assert draft10["ok"] is True, draft10
    assert "chain_armed" not in draft10
    blocked10 = essay_stage(seq, "10", "save", "Kept.", **picked(draft10))
    assert blocked10["ok"] is False
    assert blocked10["refused"] == "eqr"
    assert blocked10["blocked"] is True
    assert "chain_armed" not in json.loads(pointer_path.read_text(encoding="utf-8"))

    seq2 = open_sequence()
    draft1 = essay_stage(seq2, "1", "preview", "Kept. This sentence belongs to stage 1.")
    assert draft1["ok"] is True, draft1
    saved1 = essay_stage(seq2, "1", "save", "Kept.", **picked(draft1))
    assert saved1["stored"] is True, saved1
    assert "chain_armed" not in json.loads(
        (work_dir(seq2) / "tracking" / "stage.json").read_text(encoding="utf-8")
    )
