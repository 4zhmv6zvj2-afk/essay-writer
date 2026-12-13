"""Stage 10 Confirm writes the sequence Word file, then closes.

AC1: a cloned diary Word file (page number, no registration) is rewritten on
the child by essay_stage Confirm, with the stored registration number.
AC2: the same run writes Documents/<module>-10/<module>-final.docx.
AC3: the parent sequence output is not rewritten.
AC4: a missing required number does not close and does not record the file final.
Calling write_docx on the child alone is not this proof.
: Grok Bot and Grok Build share essay_stage, write_docx, and note_call.
"""

import inspect
import json
import zipfile
from pathlib import Path
from typing import Any

from helpers import (
    mac_handoff_sequence_dir,
    plant_gathered_source,
    plant_stage9_pass,
    with_word_references,
)

from essay_writer.brief.assignment_gate import remember_registration
from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.diagnostics.redaction import LOG_FILENAME, debug_log_path
from essay_writer.install.setup import SHELL_GROK_BUILD
from essay_writer.shells import front_office, front_office_call
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import commit_pointer as hold_commit
from essay_writer.stages.stage_state import load_pointer
from essay_writer.tool_reply import invoke_tool
from essay_writer.word.word import write_docx
from essay_writer.workspace.paths import essay_dir, work_dir
from essay_writer.workspace.projects import essay_sequence_new
from essay_writer.workspace.state import load_state, save_state

MODULE = "RPT5001AA"
NUMBER = "445566"
NAME = "Ada Example"
BRIEF = """
Assignment title: Individual reflective diary

Module title: Practice module
Module code: RPT5001AA

Aim: Understand the practice by reflecting on your own decisions.

Assignment task: Write four entries. Each entry names one decision and critically analyses it with theory and evidence.

Title page: module title, module code, assignment title, and the word count.
Include your student ID.
The name stays off the title page and the file.

Pages: Arial, size 12. 2.5 cm margins on all sides. Page numbers in the lower right.
"""


def _brief() -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(BRIEF, encoding="utf-8")


def _kick(parent: str | None = None) -> dict:
    args = {"module": MODULE, "step": "preview"}
    if parent is not None:
        args["parent"] = parent
    draft = essay_sequence_new(MODULE, "preview", parent)
    assert draft["ok"] is True, draft
    opened = front_office_call(
        "essay_version_new",
        {
            "module": MODULE,
            "step": "save",
            "parent": parent,
            "previewFingerprint": draft["previewFingerprint"],
        }
        if parent
        else {
            "module": MODULE,
            "step": "save",
            "previewFingerprint": draft["previewFingerprint"],
        },
    )
    assert opened["ok"] is True, opened
    assert isinstance(opened.get("essay_id"), str) and opened["essay_id"]
    return opened


def _all_debug_log_text(workspace: Path) -> str:
    chunks: list[str] = []
    root_log = workspace / LOG_FILENAME
    if root_log.is_file():
        chunks.append(root_log.read_text(encoding="utf-8"))
    essay_root = workspace / "Essay-writer"
    if essay_root.is_dir():
        for path in essay_root.rglob(LOG_FILENAME):
            if path.is_file():
                chunks.append(path.read_text(encoding="utf-8"))
    return "\n".join(chunks)


def _assert_sequence_log(opened: dict, line: str) -> None:
    """The rendered record matches the card the door returned on that confirm."""
    card = opened.get("card")
    digest = opened.get("previewFingerprint")
    if isinstance(card, dict) and isinstance(digest, str) and digest.strip() and digest != "none":
        assert card.get("digest") == digest
        assert f"digest={digest}" in line
        assert "card_present=true" in line
        return
    assert "card_present=false" in line


def _pack(seq: str) -> dict:
    return with_word_references(
        {
            "essay_id": seq,
            "title": "Individual reflective diary",
            "referencing": "harvard",
            "assessment": "Individual reflective diary",
            "module_title": "Practice module",
            "conclusion": "noted",
            "student_name": NAME,
            "sections": [
                {
                    "heading": "One decision",
                    "body": "A decision, with theory, on the practice the brief names [@S1].",
                }
            ],
        }
    )


def _report(pack: dict) -> dict:
    return {
        "title": "Individual reflective diary",
        "word_count": {"counted": 40, "stated": 2000},
        "sections": pack["sections"],
        "figures": [],
        "tables": [],
        "sources": [],
    }


def _output(seq: str) -> Path:
    return work_dir(seq) / "output" / f"{seq}.docx"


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
    pointer["room_grant"] = None
    pointer["room_lock"] = False
    path = work_dir(seq) / "tracking" / "stage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pointer, indent=2) + "\n", encoding="utf-8")


def _title(path: Path) -> str:
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    return xml.split('w:type="page"', 1)[0]


def _footer(path: Path) -> str:
    return zipfile.ZipFile(path).read("word/footer1.xml").decode("utf-8")


def _assert_cover(path: Path) -> None:
    title = _title(path)
    document = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    assert "Practice module" in title
    assert MODULE in title
    assert "Individual reflective diary" in title
    assert f"Registration number: {NUMBER}" in title
    assert "Word count:" in title
    assert NAME not in title
    assert NAME not in document
    footer = _footer(path)
    assert "PAGE" in footer
    assert "instrText" in footer
    assert 'w:val="right"' in footer


def test_clone_then_stage10_confirm_writes_the_child_and_documents(
    workspace, monkeypatch, tmp_path
):
    """Clone, store the number, then Confirm through essay_stage. The parent file stays."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    parent_open = _kick()
    parent = parent_open["version_id"]
    pack = _pack(parent)
    parent_path = _output(parent)
    write_docx(parent, pack, _report(pack), parent_path)
    assert f"Registration number: {NUMBER}" not in _title(parent_path)
    assert "PAGE" in _footer(parent_path)
    state = load_state(parent)
    state["saved_pack"] = pack
    save_state(parent, state)

    child_open = _kick(parent)
    child = child_open["version_id"]
    assert child != parent
    child_path = _output(child)
    assert not child_path.exists()
    parked_child = work_dir(child) / "reference" / f"{child}-earlier.docx"
    assert parked_child.is_file()
    assert f"Registration number: {NUMBER}" not in _title(parked_child)
    assert remember_registration(child, NUMBER) == NUMBER
    child_pack = _pack(child)
    write_docx(child, child_pack, _report(child_pack), child_path)
    plant_gathered_source(child)
    plant_stage9_pass(child, child_path)
    _park(child)
    look = "\n".join(basics_pass_lines(child)) + "\nThe final file is ready."
    draft = essay_stage(child, "10", "preview", look)
    assert draft["ok"] is True, draft
    parent_before = parent_path.read_bytes()
    child_before = child_path.read_bytes()
    assert child_before != parent_before
    final_path = mac_handoff_sequence_dir(documents, child) / f"{MODULE}-final.docx"
    wrote_before_commit = {"ok": False}

    def _commit_after_word(essay_id, base, proposed, **kwargs):
        if essay_id == child and isinstance(proposed, dict) and proposed.get("closed") is True:
            assert child_path.is_file()
            assert child_path.read_bytes() == child_before
            assert final_path.is_file()
            assert final_path.read_bytes() == child_before
            wrote_before_commit["ok"] = True
        return hold_commit(essay_id, base, proposed, **kwargs)

    monkeypatch.setattr("essay_writer.stages.stage_state.commit_pointer", _commit_after_word)

    saved = front_office_call(
        "essay_stage",
        {
            "essay_id": child,
            "stage": "10",
            "step": "save",
            "cardAction": "save",
            "previewFingerprint": draft["previewFingerprint"],
        },
    )
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["closed"] is True
    assert wrote_before_commit["ok"] is True
    assert saved.get("card") is None
    assert load_pointer(child)["closed"] is True
    assert "10" in load_pointer(child)["saved"]
    assert child_path.read_bytes() != parent_before
    assert child_path.read_bytes() == child_before
    assert parent_path.read_bytes() == parent_before
    _assert_cover(child_path)
    assert final_path.is_file()
    assert final_path.read_bytes() == child_before
    _assert_cover(final_path)

    log = _all_debug_log_text(workspace)
    kicks = (parent_open, child_open)
    for opened in kicks:
        digest = opened.get("previewFingerprint")
        card = opened.get("card")
        if not isinstance(digest, str) and isinstance(card, dict):
            digest = card.get("digest")
        candidates = [
            line
            for line in log.splitlines()
            if "essay_version_new" in line and "phase=save" in line
        ]
        matches = (
            [line for line in candidates if isinstance(digest, str) and digest in line]
            if isinstance(digest, str) and digest
            else []
        )
        if not matches:
            sid = opened["essay_id"]
            matches = [line for line in candidates if sid in line]
        if not matches and opened.get("card") is None:
            matches = [line for line in candidates if "card_present=false" in line]
        assert matches, f"missing version.new save log for {opened.get('essay_id')}"
        _assert_sequence_log(opened, matches[-1])
    stage_line = next(
        line
        for line in log.splitlines()
        if "essay_stage" in line and "phase=save" in line and f"essay_id={child}" in line
    )
    assert "stored=true" in stage_line
    assert "card_present=false" in stage_line
    assert "sha256=" in stage_line
    assert f"/{child}.docx" not in stage_line
    assert f"{MODULE}-final.docx" not in stage_line
    assert "debug.log" not in json.dumps(saved)


def test_ac4_missing_registration_does_not_close_or_record_the_sequence_final(
    workspace, monkeypatch, tmp_path
):
    """Confirm without the required number stays open. The cloned file is not the final."""
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    documents = tmp_path / "Documents"
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief()
    parent = _kick()["version_id"]
    pack = _pack(parent)
    write_docx(parent, pack, _report(pack), _output(parent))
    state = load_state(parent)
    state["saved_pack"] = pack
    save_state(parent, state)
    child = _kick(parent)["version_id"]
    child_path = _output(child)
    assert not child_path.exists()
    assert (work_dir(child) / "reference" / f"{child}-earlier.docx").is_file()
    child_pack = _pack(child)
    write_docx(child, child_pack, _report(child_pack), child_path)
    before = child_path.read_bytes()
    plant_gathered_source(child)
    plant_stage9_pass(child, child_path)
    _park(child)
    look = "\n".join(basics_pass_lines(child)) + "\nThe final file is ready."
    draft = essay_stage(child, "10", "preview", look)
    assert draft["ok"] is True, draft
    note = work_dir(child) / "tracking" / "10.md"
    draft_note = note.read_bytes()

    refused = front_office_call(
        "essay_stage",
        {
            "essay_id": child,
            "stage": "10",
            "step": "save",
            "cardAction": "save",
            "previewFingerprint": draft["previewFingerprint"],
        },
    )
    assert refused["ok"] is False, refused
    assert refused["closed"] is False
    assert refused.get("stored") is not True
    assert load_pointer(child)["closed"] is False
    assert load_pointer(child)["current"] == "10"
    assert "10" not in load_pointer(child)["saved"]
    assert child_path.read_bytes() == before
    assert f"Registration number: {NUMBER}" not in _title(child_path)
    assert "Status: final" not in note.read_text(encoding="utf-8")
    assert note.read_bytes() == draft_note
    assert not (mac_handoff_sequence_dir(documents, child) / f"{MODULE}-final.docx").exists()
    log = debug_log_path(child).read_text(encoding="utf-8")
    stage_line = next(
        line
        for line in log.splitlines()
        if "essay_stage" in line and "phase=save" in line and f"essay_id={child}" in line
    )
    assert "stored=true" not in stage_line
    assert "sha256=" in stage_line
    assert f"/{child}.docx" not in stage_line


def test_build_covered_both_shells_share_the_write_and_the_log(workspace, monkeypatch):
    """Grok Bot and Grok Build share the stage door, write_docx, and the log."""
    assert front_office()["handlers"]["essay_stage"] is essay_stage
    assert front_office()["entry"]["command"] == "essay-writer"
    from essay_writer.stages import late_chain

    _brief()
    seq = _kick()["version_id"]
    assert remember_registration(seq, NUMBER) == NUMBER
    seq_pack = _pack(seq)
    seq_path = _output(seq)
    write_docx(seq, seq_pack, _report(seq_pack), seq_path)
    before = seq_path.read_bytes()
    plant_gathered_source(seq)
    plant_stage9_pass(seq, seq_path)
    state = load_state(seq)
    state["saved_pack"] = seq_pack
    save_state(seq, state)

    def forbid(*_args, **_kwargs):
        raise AssertionError("stage 10 must not call shutil.copy2")

    monkeypatch.setattr("shutil.copy2", forbid)
    result = late_chain.write_stage10(seq)
    assert result["ok"] is True, result
    assert seq_path.read_bytes() == before
    seq_final = seq_path.parent / f"{MODULE}-10" / f"{MODULE}-final.docx"
    assert seq_final.read_bytes() == before
    assert "note_call" in inspect.getsource(invoke_tool)
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    grok = stage_launch("10")
    assert grok["settings"]["rules"] == stage_settings("10")["rules"]


def test_stage10_cross_essay_gate(workspace: Path) -> None:
    from essay_writer.stages import late_chain

    valid = (
        workspace / "Essay-writer" / "MOD1004AA" / "versions" / "1" / "output" / "MOD1004AA.docx"
    )
    valid.parent.mkdir(parents=True)
    valid.write_bytes(b"doc")

    body: dict[str, Any] = {}
    prepared = {
        "pack": {"essay_id": "OTHER99-1", "sections": []},
        "report": {"sources": [], "sections": []},
        "saved_pack_state": "final",
        "refs_count": 0,
        "sources_count": 0,
        "cover": [],
        "pack_path": "saved_pack",
    }
    res_prepared, blocked = late_chain._stage10_gate(
        "MOD1004AA-1",
        source=valid,
        body=body,
        prepared=prepared,
    )
    assert res_prepared is None
    assert blocked is not None and blocked.get("refused") == "cross-essay"
