"""Title-page instruction prose is not a cover line, and the cover is one block.

AC1: stage 10 Word for a RPT5001AA-style brief has one title block.
AC2: brief instructions and a sample Draft page are not cover lines.
AC3: a real asked field still prints an empty label, and a banned name stays off.
AC4: registration, module, assignment title, and word count stay when the brief asks.
"""

import io
from pathlib import Path

from docx import Document
from helpers import open_sequence

from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.brief.cover_spec import blocked_identity_keys_from_record, title_page_spec
from essay_writer.brief.diary import named_entries
from essay_writer.word.render import render_word
from essay_writer.word.render_ooxml import render_cover_lines
from essay_writer.workspace.paths import essay_dir

MODULE = "RPT5001AA"
NUMBER = "445566"
NAME = "Ada Example"
ADDRESS = "12 Quay Road"
ASSIGNMENT = "Individual reflective diary – Sustainability in business practice"
MODULE_TITLE = "The Challenge Module – Sustainable Business"
ENTRIES = ("North workshop", "South workshop", "East workshop", "West workshop")
COVER_SHA = "4e879358e6b2b11608b67b880db9c4014bdb58158cee89af8d583b3debd853be"

BRIEF = f"""
Assignment title: {ASSIGNMENT}

Module title: {MODULE_TITLE}
Module code: {MODULE}

Aim: Understand sustainability in business practice by reflecting on your own decisions.

Assignment task: Write four entries. Each entry names one decision and critically analyses it with theory and evidence.

One entry for each occasion: North workshop, South workshop, East workshop, and West workshop.

Each entry is about 500 words, plus or minus 10%.
The whole diary is 2,000 words, plus or minus 10%.
Title page, references, and appendices are outside the count.

Title page
It should specify the module title, the module code, the assignment title, student registration numbers, the word count (2,000 words), and the student address.
DO NOT include your name.
The cover of the file is marked Draft until you submit.
Draft
{MODULE_TITLE}
{MODULE}
Individual reflective diary
Registration number
Word count: 2,000
Use Arial, size 12, and 1.5 line spacing.
2.5 cm margins on all sides.
Page numbers in the lower right.
Body text fully justified.
Headings in bold and title case.
Harvard is the referencing style.

Pages: Arial, size 12. Headings bold and left-aligned. Body text fully justified. 1.5 line spacing. 2.5 cm margins on all sides. Page numbers in the lower right.

# Marking criteria/feedback form

| Criterion | 0-39 | 40-49 | 50-59 | 60-69 | 70+ |
| --- | --- | --- | --- | --- | --- |
| Structure and presentation | title page missing, name shown | partial | sound | clear | title page complete, Harvard followed, margins correct |
| Title page | thin | student address |
"""

_FRAGMENTS = (
    "It should specify the module title",
    "Student registration numbers",
    "000 words",
    "Draft",
    "Arial",
    "margins",
    "Harvard",
    "Structure",
    "Presentation",
    "title case",
    "Individual reflective diary:",
)


def _write(text: str) -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _kick() -> str:
    return open_sequence(MODULE)


def _pack(seq: str) -> dict:
    return {
        "essay_id": seq,
        "title": "Draft",
        "assessment": "Draft",
        "referencing": "harvard",
        "module_title": MODULE_TITLE,
        "conclusion": "noted",
        "student_name": NAME,
        "sections": [
            {
                "heading": name,
                "body": "A decision, with theory, on the practice the brief names.",
            }
            for name in ENTRIES
        ],
    }


def _report(pack: dict) -> dict:
    return {
        "title": "Draft",
        "word_count": {"counted": 40, "stated": 2000},
        "sections": pack["sections"],
        "figures": [],
        "tables": [],
        "sources": [],
    }


def _cover(path: Path) -> list[str]:
    document = Document(str(path))
    lines: list[str] = []
    for paragraph in document.paragraphs:
        style = paragraph.style.name if paragraph.style is not None else ""
        if style.startswith("Heading"):
            break
        text = paragraph.text.strip()
        if text:
            lines.append(text)
    return lines


def _stable(lines: list[str]) -> str:
    shown = ["Word count:" if line.startswith("Word count:") else line for line in lines]
    return "\n".join(shown)


def test_instruction_prose_is_not_a_cover_line():
    """AC2. Instruction prose, a sample Draft page, and marking comments are not fields."""
    spec = title_page_spec(BRIEF)
    assert spec["labels"] == ["Student address"]
    assert spec["name"] == "forbidden"
    assert "name" not in spec["fields"]
    blob = "\n".join(spec["labels"])
    for fragment in _FRAGMENTS:
        assert fragment.casefold() not in blob.casefold()
    assert named_entries(BRIEF) == list(ENTRIES)


def test_ac3_asked_label_stays_empty_and_name_stays_off(workspace):
    """AC3. Student address stays asked, registration stays empty until set, and banned name stays off."""
    _write(BRIEF)
    seq = _kick()
    pack = _pack(seq)
    req = dict(assignment_requirements(seq))
    assert req["title_page"]["labels"] == ["Student address"]
    assert "student_name" in blocked_identity_keys_from_record(req, pack)
    sections = [
        {"heading": sec["heading"], "paragraphs": [sec["body"]]} for sec in pack["sections"]
    ]
    lines = render_cover_lines(ASSIGNMENT, sections, req, 40)
    assert NUMBER not in "\n".join(lines)
    assert NAME not in "\n".join(lines)
    assert not any(line.casefold().startswith("name:") for line in lines)
    assert "2,000" not in "\n".join(lines)
    assert "Draft" not in lines


def test_ac4_registration_module_assignment_and_word_count(workspace):
    """AC4. Module, code, assignment title, registration, and word count stay on the cover."""
    spec = title_page_spec(BRIEF)
    for key in ("module_title", "module_code", "assignment_title", "registration", "word_count"):
        assert key in spec["fields"]
    assert spec["registration"] is True
    _write(BRIEF)
    seq = _kick()
    pack = {**_pack(seq), "registration_number": NUMBER}
    req = dict(assignment_requirements(seq))
    req["registration_number"] = NUMBER
    req["module"] = MODULE
    req["module_title"] = MODULE_TITLE
    sections = [
        {"heading": sec["heading"], "paragraphs": [sec["body"]]} for sec in pack["sections"]
    ]
    lines = render_cover_lines(ASSIGNMENT, sections, req, 40)
    assert ASSIGNMENT in lines
    assert f"{MODULE} {MODULE_TITLE}" in lines
    assert f"Registration number: {NUMBER}" in lines
    assert "Word count: 40" in lines
    assert lines.count(ASSIGNMENT) == 1
    assert "Draft" not in lines


def test_rendered_word_has_one_cover_block(workspace):
    """AC1. Rendered Word has one cover. The assignment title is on that cover, once."""
    _write(BRIEF)
    seq = _kick()
    pack = {**_pack(seq), "registration_number": NUMBER}
    pack["title_page_fields"] = {"Student address": ADDRESS}
    req = dict(assignment_requirements(seq))
    req["registration_number"] = NUMBER
    req["title_page_fields"] = {"Student address": ADDRESS}
    draft = {
        "title": ASSIGNMENT,
        "sections": [
            {"heading": sec["heading"], "paragraphs": [sec["body"]]} for sec in pack["sections"]
        ],
    }
    raw = render_word(draft, [], req)
    doc = Document(io.BytesIO(raw))
    lines = render_cover_lines(ASSIGNMENT, draft["sections"], req, 40)
    assert f"Registration number: {NUMBER}" in lines
    assert ADDRESS in lines
    assert NAME not in "\n".join(lines)
    texts = [paragraph.text for paragraph in doc.paragraphs]
    assert texts.count(ASSIGNMENT) == 1
    assert not any(text.strip() == "Draft" for text in texts)
    assert NAME not in "\n".join(texts)
    headings = [
        paragraph.text
        for paragraph in doc.paragraphs
        if paragraph.style is not None and paragraph.style.name.startswith("Heading")
    ]
    assert headings[: len(ENTRIES)] == list(ENTRIES)
    joined = "\n".join(texts)
    for fragment in _FRAGMENTS:
        assert fragment not in joined
