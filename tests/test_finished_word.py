"""The finished Word file is one build on the stage 10 save.

Page-number and reference checks run on that build, then those bytes are saved
and copied. A failed check leaves the previous files. Earlier Word steps do not
write the final-named file. Stage 9 reviews the opened working Word file and
does not write a Word file, and the Word writer no longer runs the specialist
look-up. A successful build is remembered and reused.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    open_sequence,
    pack,
    picked,
    plant_review_word_hash,
    source,
    with_word_references,
    write_upload,
)

from essay_writer import late_chain
from essay_writer.late_chain import build_finished_word, write_stage10
from essay_writer.paths import essay_dir, module_code, work_dir
from essay_writer.research import essay_research_summary
from essay_writer.review import essay_review
from essay_writer.server import HANDLERS
from essay_writer.shells import front_office
from essay_writer.specialists.grok_bot import basics_pass_lines
from essay_writer.specialists.reviewer import read_submit_word, submit_word_path
from essay_writer.stage_command import stage_launch
from essay_writer.stage_run import _commit_pointer, essay_stage
from essay_writer.stage_start import stage_host_launch
from essay_writer.stage_state import load_pointer
from essay_writer.state import load_state, save_state
from essay_writer.validate import essay_pack_validate
from essay_writer.word import essay_pack_render_word, word_manifest, write_docx

REPO = Path(__file__).resolve().parents[1]
QUESTION = "How do chokepoints constrain the corridor?"
SAVED_SENTENCE = "The saved draft names the corridor."
WORKING_SENTENCE = "The working file names the strait."


def _brief(text: str | None = None) -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        text or f"Genre: report\nQuestion: {QUESTION}\n",
        encoding="utf-8",
    )


def _working(seq: str) -> Path:
    return work_dir(seq) / "output" / f"{seq}.docx"


def _sequence_final(seq: str) -> Path:
    project = module_code(seq)
    return work_dir(seq) / "output" / f"{project}-10" / f"{project}-final.docx"


def _student_final(folder: Path, seq: str) -> Path:
    project = module_code(seq)
    return folder / project / seq / f"{project}-final.docx"


def _park(seq: str) -> None:
    pointer = load_pointer(seq)
    pointer["current"] = "10"
    pointer["saved"] = [
        "1",
        "2",
        "3",
        "annotated-bibliography",
        "critical-review",
        "5",
        "6",
        "7",
        "8",
        "9",
    ]
    pointer["closed"] = False
    pointer["waiting_stage"] = None
    pointer["waiting_digest"] = None
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")


def _spy_build(monkeypatch):
    seen: list[dict] = []
    real = build_finished_word

    def spy(essay_id, draft, report, path, **kwargs):
        seen.append(draft)
        return real(essay_id, draft, report, path, **kwargs)

    monkeypatch.setattr(late_chain, "build_finished_word", spy)
    return seen


def _spy_copy(monkeypatch):
    seen: list[tuple[str, Path]] = []
    real = late_chain.copy_final_word

    def spy(essay_id, src, **kwargs):
        seen.append((essay_id, Path(src)))
        return real(essay_id, src, **kwargs)

    monkeypatch.setattr(late_chain, "copy_final_word", spy)
    return seen


def _plant_reviewed_word(seq: str, draft_pack: dict) -> bytes:
    prepared, report = word_manifest(seq, draft_pack, product_log=False)
    target = _working(seq)
    write_docx(seq, prepared, report, target)
    plant_review_word_hash(seq, target)
    return target.read_bytes()


def _store(seq: str, sentence: str) -> dict:
    body = with_word_references(
        {
            "essay_id": seq,
            "title": "Chokepoints on the corridor",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "noted",
            "sections": [{"heading": "Notes", "body": sentence}],
        }
    )
    state = load_state(seq)
    state["saved_pack"] = body
    save_state(seq, state)
    return body


@pytest.mark.parametrize(
    "case_id",
    [pytest.param("AC-ew-word-1", id="AC-ew-word-1")],
)
def test_one_build_is_checked_then_copied(case_id: str, workspace, monkeypatch, tmp_path) -> None:
    """AC-ew-word-1: stage 10 checks the existing sequence Word file, then copies byte-for-byte."""
    assert case_id == "AC-ew-word-1"
    monkeypatch.setattr("essay_writer.stage_list.final_review", lambda _seq: (None, "PASS"))
    _brief()
    saved_seq = open_sequence()
    saved_pack = _store(saved_seq, SAVED_SENTENCE)
    saved_bytes = _plant_reviewed_word(saved_seq, saved_pack)
    saved_seen = _spy_build(monkeypatch)
    saved_copied = _spy_copy(monkeypatch)
    saved_result = write_stage10(saved_seq)
    assert saved_result["ok"] is True, saved_result
    assert saved_seen == []
    assert len(saved_copied) == 1
    assert _working(saved_seq).read_bytes() == saved_bytes
    assert _sequence_final(saved_seq).read_bytes() == saved_bytes
    monkeypatch.setattr(late_chain, "build_finished_word", build_finished_word)
    monkeypatch.setattr(late_chain, "copy_final_word", late_chain.copy_final_word)

    _brief()
    working_seq = open_sequence()
    drafted = with_word_references(
        {
            "essay_id": working_seq,
            "title": "Chokepoints on the corridor",
            "referencing": "harvard",
            "assessment": "Individual report",
            "conclusion": "noted",
            "sections": [{"heading": "Notes", "body": WORKING_SENTENCE}],
        }
    )
    prepared, report = word_manifest(working_seq, drafted, product_log=False)
    write_docx(working_seq, prepared, report, _working(working_seq))
    working_bytes = _working(working_seq).read_bytes()
    plant_review_word_hash(working_seq, _working(working_seq))
    state = load_state(working_seq)
    state["saved_pack"] = None
    save_state(working_seq, state)
    working_seen = _spy_build(monkeypatch)
    working_copied = _spy_copy(monkeypatch)
    working_result = write_stage10(working_seq)
    assert working_result["ok"] is True, working_result
    assert working_result.get("pack_path") == "read_paragraphs"
    assert working_seen == []
    assert len(working_copied) == 1
    assert _working(working_seq).read_bytes() == working_bytes
    assert _sequence_final(working_seq).read_bytes() == working_bytes
    monkeypatch.setattr(late_chain, "build_finished_word", build_finished_word)
    monkeypatch.setattr(late_chain, "copy_final_word", late_chain.copy_final_word)

    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()
    final_pack = _store(seq, "The finished file names one corridor.")
    final_bytes = _plant_reviewed_word(seq, final_pack)
    _park(seq)
    seen = _spy_build(monkeypatch)
    copied_calls = _spy_copy(monkeypatch)
    before_save = {"copied": 0, "saved": True}

    def watching(essay_id, base, proposed, *, note=None, note_text=None):
        if proposed.get("closed") is True:
            before_save["copied"] = len(copied_calls)
            before_save["saved"] = "10" in (base.get("saved") or [])
            assert _sequence_final(essay_id).is_file()
            assert _student_final(documents, essay_id).is_file()
            assert _working(essay_id).read_bytes() == final_bytes
            assert _sequence_final(essay_id).read_bytes() == final_bytes
            assert _student_final(documents, essay_id).read_bytes() == final_bytes
        return _commit_pointer(essay_id, base, proposed, note=note, note_text=note_text)

    monkeypatch.setattr("essay_writer.stage_run._commit_pointer", watching)
    look = "\n".join(basics_pass_lines(seq)) + "\nThe final file is ready."
    draft = essay_stage(seq, "10", "preview", look)
    assert draft["ok"] is True, draft
    assert seen == []
    assert copied_calls == []
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert "10" in load_pointer(seq)["saved"]
    assert before_save == {"copied": 1, "saved": False}
    assert seen == []
    assert len(copied_calls) == 1
    chat = saved["final_word"]["chat_docx"]
    assert chat["name"] == f"{ESSAY}-final.docx"
    assert chat["docx_base64"]
    project = module_code(seq)
    assert saved["final_word"]["final_name"] == f"{project}-final.docx"


@pytest.mark.parametrize(
    "case_id",
    [pytest.param("AC-ew-word-2", id="AC-ew-word-2")],
)
def test_a_failed_check_leaves_files_and_the_step_unsaved(
    case_id: str, workspace, monkeypatch, tmp_path
) -> None:
    """AC-ew-word-2: failed check leaves previous files and stage 10 unsaved."""
    assert case_id == "AC-ew-word-2"
    monkeypatch.setattr("essay_writer.stage_list.final_review", lambda _seq: (None, "PASS"))
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    seq = open_sequence()
    _store(seq, "A previous draft stays on the sequence.")
    _park(seq)
    working = _working(seq)
    working.parent.mkdir(parents=True, exist_ok=True)
    working.write_bytes(b"previous-working")
    sequence_final = _sequence_final(seq)
    sequence_final.parent.mkdir(parents=True, exist_ok=True)
    sequence_final.write_bytes(b"previous-sequence-final")
    student = _student_final(documents, seq)
    student.parent.mkdir(parents=True, exist_ok=True)
    student.write_bytes(b"previous-student-final")
    seen = _spy_build(monkeypatch)
    copied_calls = _spy_copy(monkeypatch)

    def refuse_page(_path):
        return {
            "ok": False,
            "refused": "footer",
            "reason": "The page number is missing. An empty footer is refused.",
            "wrote": False,
        }

    monkeypatch.setattr("essay_writer.word.empty_footer_refusal", refuse_page)
    look = "\n".join(basics_pass_lines(seq)) + "\nThe final file is ready."
    draft = essay_stage(seq, "10", "preview", look)
    assert draft["ok"] is True, draft
    refused = essay_stage(seq, "10", "save", **picked(draft))
    assert refused["ok"] is False, refused
    assert refused.get("stored") is not True
    assert refused.get("closed") is not True
    assert "10" not in load_pointer(seq)["saved"]
    assert load_pointer(seq)["closed"] is False
    assert seen == []
    assert copied_calls == []
    assert working.read_bytes() == b"previous-working"
    assert sequence_final.read_bytes() == b"previous-sequence-final"
    assert student.read_bytes() == b"previous-student-final"
    assert not working.with_suffix(".docx.tmp").exists()


@pytest.mark.parametrize(
    "case_id",
    [pytest.param("AC-ew-word-3", id="AC-ew-word-3")],
)
def test_earlier_steps_do_not_write_the_final_name(case_id: str, workspace, monkeypatch) -> None:
    """AC-ew-word-3: earlier Word steps write the working file only; stage 9 refuses to write a Word file and reviews the opened working file; specialist look-up does not run."""
    assert case_id == "AC-ew-word-3"
    workflow = (REPO / "docs" / "workflow.md").read_text(encoding="utf-8")
    old_phrase = " ".join(("references", "confirm"))
    old_waiting = f"The {old_phrase} is waiting on the reviewer."
    assert old_phrase not in workflow.casefold()
    assert "At the final Word (stage 9" not in workflow
    assert "stage 9 does not write a Word file" in workflow
    assert "Finish does not run that look-up" in workflow

    write_upload(workspace)
    _brief(
        f"Genre: report\nQuestion: {QUESTION}\n"
        "Use at least one specialist industry source (Statista).\n"
    )
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay.research.summary"),
    )
    body = pack()
    body["sources"] = [dict(body["sources"][0], short_id="S1")]
    body["sections"] = [
        {
            "heading": section["heading"],
            "body": (
                f"This is a report. {QUESTION} " + section["body"].replace("(Smith, 2020)", "[@S1]")
                if idx == 0
                else section["body"].replace("(Smith, 2020)", "[@S1]")
            ),
        }
        for idx, section in enumerate(body["sections"])
    ]
    essay_pack_validate(seq, body, "preview")
    essay_pack_validate(seq, body, "save")
    for stage in ("6", "7", "9"):
        held = essay_pack_render_word(seq, body, "save", stage=stage)
        assert held.get("wrote") is not True
        assert "final Word file" not in json.dumps(held)
        assert not _sequence_final(seq).exists()
        if stage == "9":
            assert held["ok"] is False
            assert held["refused"] == "stage"
            assert held["wrote"] is False
            assert not _working(seq).exists()
            assert old_phrase not in json.dumps(held).casefold()
            assert old_waiting not in json.dumps(held)

    from essay_writer.stage7 import load_stage7, save_stage7

    stage7 = load_stage7(seq)
    stage7["edited"] = True
    save_stage7(seq, stage7)
    preview7 = essay_pack_render_word(seq, body, "preview", stage="7")
    written = essay_pack_render_word(seq, body, "save", stage="7")
    assert preview7["wrote"] is False
    assert written["wrote"] is True, written
    assert written["file_work"] == "grok_build"
    assert _working(seq).is_file()
    assert not _sequence_final(seq).exists()

    drafted = essay_review(
        seq,
        "9",
        "PASS",
        "preview",
        constitution=f"This is a report. {QUESTION}",
    )
    assert drafted["ok"] is True, drafted
    stored = essay_review(
        seq,
        "9",
        "PASS",
        "save",
        constitution=f"This is a report. {QUESTION}",
    )
    assert stored["stored"] is True, stored
    assert read_submit_word(seq)["opened"] is True
    assert submit_word_path(seq) == _working(seq)
    assert submit_word_path(seq).name != f"{ESSAY}-final.docx"

    lookups: list[str] = []

    def search(query: str) -> dict:
        lookups.append(query)
        return {"called": False, "hits": [], "skipped": "test"}

    monkeypatch.setattr("essay_writer.mark_scheme_fit._default_specialist_search", search)
    preview = essay_pack_render_word(seq, body, "preview", stage="9")
    assert preview["ok"] is False, preview
    assert preview["refused"] == "stage"
    assert preview["wrote"] is False
    assert old_phrase not in json.dumps(preview).casefold()
    assert "final Word file" not in json.dumps(preview)
    before = _working(seq).read_bytes()
    refused = essay_pack_render_word(seq, body, "save", stage="9")
    assert refused["ok"] is False, refused
    assert refused["refused"] == "stage"
    assert refused["wrote"] is False
    assert old_phrase not in json.dumps(refused).casefold()
    assert old_waiting not in json.dumps(refused)
    assert "final Word file" not in json.dumps(refused)
    assert _working(seq).read_bytes() == before
    assert not _sequence_final(seq).exists()
    assert lookups == []
    finished = write_stage10(seq)
    assert finished["ok"] is True, finished
    assert lookups == []
    assert _sequence_final(seq).is_file()


@pytest.mark.parametrize(
    "case_id",
    [pytest.param("AC-ew-word-4", id="AC-ew-word-4")],
)
def test_a_remembered_file_is_reused_by_both_hosts(
    case_id: str, workspace, monkeypatch, tmp_path
) -> None:
    """AC-ew-word-4: remember-and-reuse, missing-remembered-file stop, and separate comments/review files hold;"""
    assert case_id == "AC-ew-word-4"
    assert front_office()["handlers"]["essay.stage"] is HANDLERS["essay.stage"]
    assert stage_host_launch("10")["settings"]["rules"] == stage_launch("10")["settings"]["rules"]

    _brief()
    seq = open_sequence()
    remembered_pack = _store(seq, "The remembered file stays in this chat.")
    _plant_reviewed_word(seq, remembered_pack)
    first = write_stage10(seq)
    assert first["ok"] is True, first
    assert first["copied"] is False
    assert first["chat_docx"]["name"] == f"{ESSAY}-final.docx"
    mark = _working(seq).with_name(".stage10-copied.json")
    assert mark.is_file()
    record = json.loads(mark.read_text(encoding="utf-8"))
    assert record["copied"] is False
    assert record["sequence_written"] is True
    remembered = _sequence_final(seq).read_bytes()
    seen = _spy_build(monkeypatch)
    reused_copied = _spy_copy(monkeypatch)
    again = write_stage10(seq)
    assert again["ok"] is True, again
    assert again.get("reused") is True
    assert again["chat_docx"]["name"] == f"{ESSAY}-final.docx"
    assert seen == []
    assert reused_copied == []
    assert _sequence_final(seq).read_bytes() == remembered
    monkeypatch.setattr(late_chain, "build_finished_word", build_finished_word)
    monkeypatch.setattr(late_chain, "copy_final_word", late_chain.copy_final_word)

    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    mounted = open_sequence()
    mounted_pack = _store(mounted, "The folder copy stays beside the notes.")
    _plant_reviewed_word(mounted, mounted_pack)
    copied = write_stage10(mounted)
    assert copied["copied"] is True, copied
    student = _student_final(documents, mounted)
    comments = student.with_name(f"{ESSAY}-comments.docx")
    assert student.is_file()
    assert comments.is_file()
    assert comments.read_bytes() != student.read_bytes()
    assert student.read_bytes() == _sequence_final(mounted).read_bytes()
    findings = copied.get("findings_file")
    assert isinstance(findings, dict)
    assert findings.get("place") != str(student)
    project = module_code(mounted)
    findings_name = f"{project}-findings.docx"
    assert findings_name != student.name
    assert comments.name != student.name
    sequence_bytes = _working(mounted).read_bytes()
    final_bytes = _sequence_final(mounted).read_bytes()
    student.unlink()
    stopped = _spy_build(monkeypatch)
    missing = write_stage10(mounted)
    assert missing["ok"] is False, missing
    assert missing["reason"] == "The final Word file is missing."
    assert stopped == []
    assert not student.exists()
    assert comments.is_file()
    assert _working(mounted).read_bytes() == sequence_bytes
    assert _sequence_final(mounted).read_bytes() == final_bytes
