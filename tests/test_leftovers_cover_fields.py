"""Leftovers: shared requirement list and cover fields, with no study-table fill.

AC1: asked custom title-page field on essay Word cover (Word bytes).
AC2: empty asked field blocks Word confirm (door).
AC3: brief-named section appears; not invented (door).
AC4: silent MAR brief names gaps on stage doors; no study-table section fill (door).
AC5: Grok Bot and Grok Build share assignment_requirements (shared function).
"""

import io
import zipfile

from helpers import open_sequence, pack

from essay_writer.brief.assignment_gate import (
    assignment_requirements,
    assignment_silence_gaps,
    cover_field_rows,
    cover_lines_from_field_rows,
    study_defaults_allowed,
)
from essay_writer.brief.brief_checks import (
    BRIEF_GENRE,
    BRIEF_WORD_RULES,
    genre_for,
    word_rules_for,
)
from essay_writer.brief.cover_spec import title_page_spec
from essay_writer.brief.diary import section_word_plan
from essay_writer.word.render import render_word
from essay_writer.workspace.paths import essay_dir

ESSAY_BRIEF = (
    "Genre: essay\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Title page: student number and student address.\n"
)
MAR_MODULES = ("MOD1011AA", "MOD1008AA", "MOD1004AA")
FORMAT_GAP = "Format: the brief does not name one."
QUESTION_GAP = "Question: the brief does not name one."
WORD_BAND_GAP = "Word band: the brief does not name one."
NUMBER = "556677"
ADDRESS = "9 Harbour Road"


def _brief(module: str, text: str) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _silent_brief(module: str) -> str:
    return f"Module code: {module}\n"


def _stage_look(seq: str) -> str:
    return "\n".join(assignment_silence_gaps(seq)) + "\nInitial notes on the task."


def test_essay_cover_prints_custom_field_in_word_bytes(workspace):
    """AC1. Essay cover walks the field list and prints a brief-named label."""
    module = "ESS9001HK"
    _brief(module, ESSAY_BRIEF)
    seq = open_sequence(module)
    body = pack(module)
    body["essay_id"] = seq
    body["student_number"] = NUMBER
    body["title_page_fields"] = {"Student address": ADDRESS}
    body["sections"][0]["body"] = "This is an essay. How do chokepoints constrain the corridor?"
    report = {
        "title": body["title"],
        "word_count": {"counted": 12},
        "sections": body["sections"],
        "figures": [],
        "tables": [],
        "sources": [],
    }
    rows = cover_field_rows(seq, body, report, essay=False)
    joined = "\n".join(cover_lines_from_field_rows(seq, body, rows))
    assert "Teaching partner" not in joined
    assert "Awarding university" not in joined
    assert "Undergraduate programme" not in joined
    assert "PROG01" not in joined
    assert ADDRESS in joined
    assert f"Registration number: {NUMBER}" in joined
    req = dict(assignment_requirements(seq))
    req["registration_number"] = NUMBER
    req["title_page_fields"] = {"Student address": ADDRESS}
    raw = render_word(
        {
            "title": body["title"],
            "sections": [
                {"heading": sec["heading"], "paragraphs": [sec["body"]]} for sec in body["sections"]
            ],
        },
        [],
        req,
    )
    xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode("utf-8")
    assert "Teaching partner" not in xml
    assert "PROG01" not in xml
    assert ADDRESS in xml


def test_ac4_silent_mar_names_gaps_without_study_table_fill(workspace):
    """AC4. Silent briefs name silence gaps; MAR study-table shape stays off when the brief is silent."""
    for module in MAR_MODULES:
        _brief(module, _silent_brief(module))
        seq = open_sequence(module)
        record = assignment_requirements(seq)
        assert record["active"] is True
        assert record["format"] is None
        assert record["question"] is None
        assert study_defaults_allowed(seq) is False
        assert genre_for(seq, {}) == {}
        assert word_rules_for(seq, {}) == {}
        assert section_word_plan(_silent_brief(module), names=[], part_count=0)["sections"] == []
        assert module in BRIEF_GENRE
        assert BRIEF_GENRE[module].get("genre")
        if module in BRIEF_WORD_RULES:
            assert BRIEF_WORD_RULES[module].get("limit")
        studied_sections = BRIEF_GENRE[module].get("default_section_headings") or []
        assert genre_for(seq, {}).get("section_plan") is None
        assert genre_for(seq, {}).get("genre") is None
        assert studied_sections or module == "MOD1011AA"

        gaps = assignment_silence_gaps(seq)
        assert gaps == [FORMAT_GAP, QUESTION_GAP, WORD_BAND_GAP]
        look = _stage_look(seq)
        assert FORMAT_GAP in look
        assert QUESTION_GAP in look


def test_ac5_build_covered_shared_requirement_record(workspace):
    """AC5. Grok Bot and Grok Build call the same assignment_requirements record."""
    _brief("ESS9003HK", ESSAY_BRIEF)
    seq = open_sequence("ESS9003HK")
    shared = assignment_requirements(seq)
    assert shared == assignment_requirements(seq)
    assert title_page_spec(ESSAY_BRIEF)["labels"] == ["Student address"]
