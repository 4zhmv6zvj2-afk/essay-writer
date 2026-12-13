"""Last-step Confirm writes the essay Word file when Documents is not on this computer.

The waiting card already keeps the file in this chat. A missing Mac Documents
folder must not refuse the save and leave the sequence without that Word file.
: both shells share essay_stage and the stage 10 write.
"""

import json
from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    mac_handoff_sequence_dir,
    marker_source,
    open_sequence,
    picked,
    plant_gathered_source,
    plant_saved_draft,
    plant_stage9_pass,
    source,
    write_upload,
)

from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.citations.cite_open import apply_opened_citation
from essay_writer.citations.harvard import format_reference
from essay_writer.citations.textutil import count_words
from essay_writer.install.setup import SHELL_GROK_BUILD
from essay_writer.shells import front_office
from essay_writer.stages.stage_launch import stage_launch
from essay_writer.stages.stage_llm import stage_settings
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.word.validate import essay_pack_validate
from essay_writer.workspace.paths import essay_dir, module_code, work_dir, workspace_root
from essay_writer.workspace.state import load_state, save_state


def reference_line(source: dict) -> str:
    return format_reference(apply_opened_citation(source)).text


DRAFT = "The corridor depends on a narrow strait [@S1]."
DRAFT_REFERENCE = "Smith, J. (2020) 'Chokepoints and crude'."
# The host sets this field on a pack. Student next and reason never name it.
_ACCEPTED = "word_count_acknowledged"
BRIEF = (
    "Genre: report\n"
    "Assignment title: Individual report\n"
    "Module title: Supply chain\n"
    "Module code: MOD1004AA\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Title page: module title, module code, assignment title, and the word count.\n"
)
BANDED = BRIEF + "Word count: 2000 words, plus or minus 10%.\n"


def _brief(text: str = BRIEF) -> None:
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _over_band() -> str:
    """A saved draft past the brief band, so length is the stop until the host accepts it."""
    body = f"{DRAFT} How do chokepoints constrain the corridor?"
    extra = "The flow continues through the corridor."
    while count_words(body, exclude_citations=False) <= 2300:
        body = f"{body} {extra}"
    return body


def _prose_of(words: int) -> str:
    """Essay prose of an exact word count, before any References heading."""
    body = f"{DRAFT} How do chokepoints constrain the corridor? This is an Individual report."
    while count_words(body, exclude_citations=False) < words:
        body = f"{body} corridor"
    return body


def _three_reference_lines(words: int) -> str:
    """Three reference lines. The first names the in-text cite. The rest pad the count."""
    rest = words - count_words(DRAFT_REFERENCE, exclude_citations=False)
    first = rest // 2
    second = rest - first
    return "\n".join(
        (
            DRAFT_REFERENCE,
            " ".join(["Lane"] * first),
            " ".join(["Note"] * second),
        )
    )


def _draft_with_reference_lines(prose_words: int, list_words: int) -> str:
    """Full saved draft: prose, a References heading, and three reference lines."""
    return f"{_prose_of(prose_words)}\n\nReferences\n{_three_reference_lines(list_words)}\n"


def _host_pack(seq: str, body: str, *, accepted: bool) -> dict:
    pack = {
        "essay_id": seq,
        "title": "Individual report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "conclusion": "noted",
        "sections": [{"heading": "Draft", "body": body}],
    }
    if accepted:
        pack[_ACCEPTED] = True
    return pack


def _host_validate(seq: str, body: str, *, accepted: bool) -> None:
    """The host sends the draft through essay_draft_validate. The tool does not set the flag."""
    write_upload(workspace_root(), ESSAY)
    pack = _host_pack(seq, body, accepted=accepted)
    pack["sources"] = [marker_source(ESSAY)]
    drafted = essay_pack_validate(seq, pack, "preview")
    assert drafted.get("ok") is True, drafted
    stored = essay_pack_validate(seq, pack, "save")
    assert stored.get("stored") is True, stored
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


def _host_validate_unstored(seq: str, body: str, *, accepted: bool) -> None:
    """The host sends the pack, and another gate keeps that validate from storing."""
    pack = _host_pack(seq, body, accepted=accepted)
    pack["sources"] = [marker_source(ESSAY)]
    checked = essay_pack_validate(seq, pack, "preview")
    assert checked.get("ok") is False, checked
    assert checked.get("stored") is not True, checked
    assert checked.get("refused") not in (None, "word-count"), checked
    assert "accept this length" not in str(checked.get("reason") or "")
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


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


def _ready(
    monkeypatch,
    documents: Path | None,
    *,
    brief: str = BRIEF,
    look: str = DRAFT,
) -> tuple[str, dict]:
    if documents is None:
        monkeypatch.delenv("ESSAY_WRITER_MAC_DIR", raising=False)
    else:
        documents.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(documents))
    _brief(brief)
    seq = open_sequence()
    plant_gathered_source(seq)
    _park(seq)
    plant_saved_draft(seq, look)
    _bibliography(seq)
    assert _docx_names(seq) == ["annotation.docx", "download-list.docx"]
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    look = "\n".join(basics_pass_lines(seq)) + "\nThe final file is ready."
    draft = essay_stage(seq, "10", "preview", look)
    assert draft["ok"] is True, draft
    card = draft["card"]
    assert card["deliver"] == "chat"
    assert card["stage"] == "10"
    return seq, draft


def _plant_draft_word(seq: str) -> Path:
    """Render the saved first draft into output/<seq>.docx and store its review hash."""
    from essay_writer.stages.late_chain import _pack_from_saved_draft, _report_for_saved_draft_write
    from essay_writer.word.word import word_manifest, write_docx

    pack = _pack_from_saved_draft(seq)
    assert pack is not None
    prepared, report = word_manifest(seq, pack, product_log=False)
    report = _report_for_saved_draft_write(report)
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    write_docx(seq, prepared, report, essay)
    plant_stage9_pass(seq, essay)
    return essay


def test_unmounted_confirm_writes_the_essay_into_the_sequence(workspace, monkeypatch):
    """No Documents folder: Confirm still delivers the sequence Word file without Mac mount."""
    seq, draft = _ready(monkeypatch, None)
    _plant_draft_word(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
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


def _student_lines(saved: dict) -> str:
    return f"{saved.get('next') or ''}\n{saved.get('reason') or ''}"


def test_host_accepted_length_writes_the_unmounted_draft(workspace, monkeypatch):
    """A host-set accepted length lets the unmounted last step write the saved draft."""
    look = _over_band()
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate(seq, look, accepted=False)
    _host_validate(seq, look, accepted=True)
    _plant_draft_word(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert saved.get("waiting_confirm") is not True
    assert saved.get("refused") != "word-count"
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    assert essay.is_file()
    assert "narrow strait" in _text(essay)
    assert not (workspace / "Documents").exists()
    assert "Documents/" not in _student_lines(saved)
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None
    assert load_pointer(seq)["closed"] is True


def test_unstored_host_validate_still_writes_the_unmounted_draft(workspace, monkeypatch):
    """An accepted length still counts when validate does not store the pack."""
    look = _over_band()
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate_unstored(seq, look, accepted=True)
    _plant_draft_word(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert saved.get("refused") != "word-count"
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    assert essay.is_file()
    assert "narrow strait" in _text(essay)
    assert not (workspace / "Documents").exists()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None
    assert load_pointer(seq)["closed"] is True


def test_unstored_validate_without_acceptance_still_blocks(workspace, monkeypatch):
    """The same unstored validate without an accepted length still stops on word count."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _over_band()
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate_unstored(seq, look, accepted=False)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved.get("refused") == "word-count"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    spoken = _student_lines(saved)
    assert "Shorten it, or tell me you accept this length." in spoken
    assert _ACCEPTED not in spoken
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None
    assert not (workspace / "Documents").exists()


def _with_draft_references(body: str) -> str:
    return f"{body}\n\nReferences\n{DRAFT_REFERENCE}\n"


def _citation_list_without_the_draft_cite(seq: str) -> None:
    """A written citation list with no line for the draft's in-text cite."""
    payload = {
        "written": True,
        "entries": [
            {
                "source_id": "jones",
                "author": "Jones, A.",
                "year": "2011",
                "title": "Other corridor",
                "in_text": "(Jones, 2011)",
                "reference": "Jones, A. (2011) 'Other corridor'.",
                "usable": True,
            }
        ],
    }
    path = work_dir(seq) / "sources.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _paragraph_rows(path: Path) -> list[tuple[int, str, bool]]:
    """One walk of the Word file: index, text, and whether the paragraph is a heading."""
    document = Document(str(path))
    rows: list[tuple[int, str, bool]] = []
    for index, paragraph in enumerate(document.paragraphs):
        style = paragraph.style.name if paragraph.style is not None else ""
        rows.append((index, paragraph.text.strip(), style.startswith("Heading")))
    return rows


def _official_reference_lines(rows: list[tuple[int, str, bool]]) -> list[str]:
    """Lines under the last References heading in one paragraph walk."""
    lines: list[str] = []
    opened = False
    for _index, text, heading in rows:
        if heading and text.casefold() == "references":
            opened = True
            lines = []
            continue
        if opened and heading and text:
            break
        if opened and text:
            lines.append(text)
    return lines


def test_draft_reference_lines_write_when_the_citation_list_has_no_match(workspace, monkeypatch):
    """Model-supplied reference lines on the draft are refused, not adopted into Word."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _with_draft_references(_over_band())
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    checked = essay_pack_validate(
        seq,
        {**_host_pack(seq, look, accepted=True), "sources": [source(ESSAY)]},
        "preview",
    )
    assert checked["ok"] is False, checked
    assert checked["refused"] == "references-from-model"
    _host_validate_unstored(seq, _over_band(), accepted=True)
    _citation_list_without_the_draft_cite(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved.get("refused") == "empty-references"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    assert not (workspace / "Documents").exists()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


def _withhold(seq: str, names: list[str]) -> None:
    """The withheld-citation record lists these names. Nothing else is added."""
    path = work_dir(seq) / "cite-fit.json"
    path.write_text(
        json.dumps({"ok": [], "rejected": [], "withheld": names}) + "\n",
        encoding="utf-8",
    )


def test_draft_reference_lines_stay_when_the_withheld_record_lists_them(workspace, monkeypatch):
    """Model-supplied reference lines are refused even when the withheld record lists those names."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _with_draft_references(_over_band())
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    checked = essay_pack_validate(
        seq,
        {**_host_pack(seq, look, accepted=True), "sources": [source(ESSAY)]},
        "preview",
    )
    assert checked["ok"] is False, checked
    assert checked["refused"] == "references-from-model"
    _host_validate_unstored(seq, _over_band(), accepted=True)
    _citation_list_without_the_draft_cite(seq)
    _withhold(seq, ["smith, 2020"])
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved.get("refused") == "empty-references"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    assert not (workspace / "Documents").exists()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


def test_draft_reference_lines_are_printed_once(workspace, monkeypatch):
    """Model-supplied reference lines are not printed into Word when sources.json has no match."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _with_draft_references(_over_band())
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate_unstored(seq, _over_band(), accepted=True)
    _citation_list_without_the_draft_cite(seq)
    _withhold(seq, ["smith, 2020"])
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved.get("refused") == "empty-references"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    assert not (workspace / "Documents").exists()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


def test_unaccepted_in_band_count_includes_the_reference_lines(workspace, monkeypatch):
    """In-band draft uses the tool-built reference line from gathered sources, not model prose."""
    look = _draft_with_reference_lines(1790, 50)
    assert count_words(look.split("\n\nReferences\n", 1)[0], exclude_citations=False) == 1790
    assert count_words(look, exclude_citations=False) == 1841
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    state = load_state(seq)
    gathered = state["research"]["summary"]["sources"][0]
    gathered["edition"] = "2nd"
    gathered["place"] = "London"
    gathered["publisher"] = "International Maritime Corridor Energy Policy Research Press"
    save_state(seq, state)
    printed_words = count_words(reference_line(gathered), exclude_citations=False)
    assert printed_words >= 15
    planted = _plant_draft_word(seq)
    ref_started = False
    planted_refs: list[str] = []
    for paragraph in Document(str(planted)).paragraphs:
        text = paragraph.text.strip()
        style = paragraph.style.name if paragraph.style is not None else ""
        if style.startswith("Heading") and text.casefold() == "references":
            ref_started = True
            continue
        if ref_started and text:
            planted_refs.append(text)
    assert count_words("\n".join(planted_refs), exclude_citations=False) == printed_words
    assert count_words("\n".join(planted_refs), exclude_citations=False) >= 15
    assert 1800 <= 1790 + printed_words <= 2200
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    assert saved["closed"] is True
    assert saved.get("refused") != "word-count"
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    assert essay.is_file()
    rendered = _text(essay)
    assert "Smith, J. (2020) Chokepoints and crude." in rendered
    assert DRAFT_REFERENCE not in rendered
    assert not (workspace / "Documents").exists()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


def test_unaccepted_over_band_count_includes_the_reference_lines(workspace, monkeypatch):
    """Reference lines still count, so a draft past the band still stops."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _draft_with_reference_lines(2195, 24)
    assert count_words(look.split("\n\nReferences\n", 1)[0], exclude_citations=False) == 2195
    assert count_words(look, exclude_citations=False) == 2220
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved["closed"] is not True
    assert saved.get("refused") == "word-count"
    assert "Shorten it, or tell me you accept this length." in _student_lines(saved)
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None
    assert not (workspace / "Documents").exists()


def test_text_after_the_reference_list_stays_in_the_word_file(workspace, monkeypatch):
    """Text after a planted References heading stays in Word while tool-built refs are used."""
    note = "The annex keeps the later corridor note."
    look = f"{_with_draft_references(_over_band())}\n# Appendix\n{note}\n"
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate_unstored(seq, _over_band(), accepted=True)
    _plant_draft_word(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is True, saved
    assert saved["wrote"] is True
    assert saved["stored"] is True
    essay = work_dir(seq) / "output" / f"{seq}.docx"
    assert essay.is_file()
    text = _text(essay)
    assert note in text
    assert text.index(note) < text.casefold().rindex("references")
    assert DRAFT_REFERENCE not in text
    assert "Smith, J. (2020) Chokepoints and crude." in text
    assert not (workspace / "Documents").exists()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None


def test_draft_without_reference_lines_still_blocks_on_empty_references(workspace, monkeypatch):
    """A saved draft with no reference lines still stops on the existing empty-references line."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _over_band()
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate_unstored(seq, look, accepted=True)
    _citation_list_without_the_draft_cite(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved.get("refused") == "empty-references"
    assert (
        saved.get("reason")
        == "The References section has no entries. Add reference lines before this step can close."
    )
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    assert _ACCEPTED not in _student_lines(saved)
    assert load_state(seq).get(_ACCEPTED) is not True
    assert load_state(seq).get("saved_pack") is None
    assert not (workspace / "Documents").exists()


def test_unaccepted_length_still_blocks_the_unmounted_draft(workspace, monkeypatch):
    """Without a host-set accepted length, the existing word-count stop still holds."""
    monkeypatch.setattr("essay_writer.word.review_state.final_review", lambda _seq: (None, "PASS"))
    look = _over_band()
    seq, draft = _ready(monkeypatch, None, brief=BANDED, look=look)
    _host_validate(seq, look, accepted=False)
    saved = essay_stage(seq, "10", "save", **picked(draft))
    assert saved["ok"] is False, saved
    assert saved["wrote"] is False
    assert saved["stored"] is False
    assert saved.get("refused") == "word-count"
    assert not (work_dir(seq) / "output" / f"{seq}.docx").is_file()
    spoken = _student_lines(saved)
    assert "Shorten it, or tell me you accept this length." in spoken
    assert _ACCEPTED not in spoken
    assert load_state(seq).get(_ACCEPTED) is not True
    assert not (workspace / "Documents").exists()


def test_mounted_documents_still_copies_the_final(workspace, monkeypatch, tmp_path):
    """A Documents folder that is already here still receives the Mac copy."""
    documents = tmp_path / "Documents"
    seq, draft = _ready(monkeypatch, documents)
    _plant_draft_word(seq)
    saved = essay_stage(seq, "10", "save", **picked(draft))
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
    """Both shells share the last-step door and its rules."""
    assert front_office()["handlers"]["essay_stage"] is essay_stage
    assert front_office()["entry"]["command"] == "essay-writer"
    monkeypatch.setattr("essay_writer.install.setup.persisted_shell", lambda: SHELL_GROK_BUILD)
    build = stage_launch("10")
    assert build["settings"]["rules"] == stage_settings("10")["rules"]
