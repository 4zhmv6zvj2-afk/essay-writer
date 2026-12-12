"""Regression tests for bulleted cover-page instructions, bare programme fields, and modified academic formats."""

from __future__ import annotations

import pytest
from helpers import open_sequence

from essay_writer.brief.assignment_gate import (
    _allowed_format,
    _format_cue,
    _format_of,
    read_assignment,
    store_brief_answer,
)
from essay_writer.brief.cover_spec import title_page_spec
from essay_writer.workspace.paths import essay_dir


def _plant(module: str, brief: str) -> str:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    return open_sequence(module)


@pytest.mark.parametrize(
    "line",
    [
        "- Cover page must include the title, programme, module code, and word count.",
        "* Cover page must include the title, programme, module code, and word count.",
        "• Cover page must include the title, programme, module code, and word count.",
        "1. Cover page must include the title, programme, module code, and word count.",
        "1) Cover page must include the title, programme, module code, and word count.",
        "- Include a cover page with the title, programme, module code, and word count.",
        "* Provide a cover page showing title, programme, module code, and word count.",
        "• Use a title page listing the title, programme, module code, and word count.",
        "2. Submit a cover sheet containing title, programme, module code, and word count.",
        "2) Attach a cover page including title, programme, module code, and word count.",
        "- On the cover page, include the title, programme, module code, and word count.",
        "• On your title page, list title, programme, module code, and word count.",
        "3. Include the title, programme, module code, and word count on the cover page.",
        "3) Show title, programme, module code, and word count on the title page.",
        "1. Cover page: title, programme, module code, and word count.",
        "## Cover page\n• Title\n• Programme\n• Module code\n• Word count",
    ],
)
def test_bullet_and_numbered_cover_page_instructions_parse_fields_and_programme(
    line: str,
) -> None:
    brief = (
        "Module: URB7010\n"
        "Programme: MSc Urban Planning\n"
        "Assessment: Academic Report\n"
        "Question: Critically evaluate transit-oriented development.\n"
        f"{line}\n"
    )
    spec = title_page_spec(brief)
    assert "assignment_title" in spec["fields"], (line, spec)
    assert "module_code" in spec["fields"], (line, spec)
    assert "word_count" in spec["fields"], (line, spec)
    assert spec["programme"] is True, (line, spec)
    assert spec["labels"] == [], (line, spec)
    assert spec["name"] == "silent", (line, spec)


@pytest.mark.parametrize(
    "programme_phrase",
    [
        "programme",
        "program",
        "degree programme",
        "degree program",
        "course programme",
        "course program",
        "programme name",
        "program name",
        "degree programme name",
        "name of the programme",
        "name of the program",
        "programme's name",
        "programme code",
        "program code",
        "partner institution",
    ],
)
def test_programme_cover_page_variants_set_flag_without_stray_label_or_student_name(
    programme_phrase: str,
) -> None:
    brief = (
        "Module: URB7010\n"
        f"- Cover page must include the title, {programme_phrase}, module code, and word count.\n"
    )
    spec = title_page_spec(brief)
    assert spec["programme"] is True, (programme_phrase, spec)
    assert spec["labels"] == [], (programme_phrase, spec)
    assert spec["name"] == "silent", (programme_phrase, spec)
    assert "name" not in spec["fields"], (programme_phrase, spec)
    assert {"assignment_title", "module_code", "word_count"} <= set(spec["fields"])


def test_bare_programme_preserves_anonymous_name_forbidden_and_ignores_unrelated_prose() -> None:
    anon_brief = (
        "Module: URB7010\n"
        "Programme: MSc Urban Planning\n"
        "Assessment: Academic Report\n"
        "- Cover page must include the title, programme, module code, and word count.\n"
        "- Do not include your name or student ID.\n"
    )
    spec = title_page_spec(anon_brief)
    assert spec["name"] == "forbidden"
    assert "name" not in spec["fields"]
    assert spec["registration"] is False
    assert "registration" not in spec["fields"]
    assert spec["programme"] is True
    assert spec["labels"] == []
    assert {"assignment_title", "module_code", "word_count"} <= set(spec["fields"])

    anon_single_line = (
        "- Include an anonymous cover page with title, programme, module code, and word count.\n"
    )
    anon_spec = title_page_spec(anon_single_line)
    assert anon_spec["name"] == "forbidden"
    assert anon_spec["programme"] is True
    assert anon_spec["labels"] == []
    assert {"assignment_title", "module_code", "word_count"} <= set(anon_spec["fields"])

    # Unrelated prose mentioning programme/program outside a cover-page ask stays False.
    for prose in (
        "Genre: essay\nQuestion: Evaluate the regional housing programme.\n",
        "Genre: report\nQuestion: Analyse the government reform program.\n",
        "Genre: essay\nStudents follow a degree programme of study in the seminar.\n",
        "Genre: report\nInspect the program code for race conditions.\n",
        "Cover page: title and module code. Do not include your programme.\n",
    ):
        prose_spec = title_page_spec(prose)
        assert prose_spec["programme"] is False, (prose, prose_spec)


@pytest.mark.parametrize(
    "non_cover_brief",
    [
        "Genre: essay\nQuestion: Discuss the programme name used by the council.\n",
        "Genre: essay\nThe handbook lists the programme code beside the module.\n",
        "Question: Do not mention the programme name in the essay body.\n",
        "Genre: report\nQuestion: Evaluate how the name of the programme evolved.\n",
        "Genre: essay\nThe committee changed the programme's name in 2024.\n",
        "Genre: report\nQuestion: Assess governance at the partner institution.\n",
        "Cover page: title and module code. Do not include your programme name or partner institution.\n",
    ],
)
def test_non_cover_page_programme_phrases_stay_false(non_cover_brief: str) -> None:
    spec = title_page_spec(non_cover_brief)
    assert spec["programme"] is False, (non_cover_brief, spec)


@pytest.mark.parametrize(
    ("brief_line", "expected"),
    [
        ("Assessment: Academic Report\n", "report"),
        ("Assessment: Research Report\n", "report"),
        ("Assessment: Technical Report\n", "report"),
        ("Assessment: Business Report\n", "report"),
        ("Assessment: Individual Report\n", "report"),
        ("Assessment Type: Academic Report\n", "report"),
        ("Assessment Type   Research Report\n", "report"),
        ("Assessment Format: Business Report\n", "report"),
        ("Assessment: Critical Essay\n", "essay"),
        ("Assessment: Academic Essay\n", "essay"),
        ("Assessment: Extended Essay\n", "essay"),
        ("Assessment Type: Critical Essay\n", "essay"),
        ("Write an academic report evaluating regional rail freight.\n", "report"),
        ("Write a research report assessing urban flood resilience.\n", "report"),
        ("Write a critical essay examining congestion pricing.\n", "essay"),
        ("This assignment is a technical report on grid stability.\n", "report"),
        ("This assignment is an extended essay on housing policy.\n", "essay"),
        ("Assessment: Reflective Journal\n", "reflective diary"),
        ("Assessment: Individual Reflective Diary\n", "reflective diary"),
    ],
)
def test_modified_academic_format_cues_resolve_canonically(brief_line: str, expected: str) -> None:
    assert _format_cue(brief_line) == expected, brief_line


@pytest.mark.parametrize(
    ("brief_line", "expected"),
    [
        ("Format: Academic Report\n", "report"),
        ("Format: Research Report\n", "report"),
        ("Format: Technical Report\n", "report"),
        ("Format: Business Report\n", "report"),
        ("Format: Individual Report\n", "report"),
        ("Format: Critical Essay\n", "essay"),
        ("Format: Academic Essay\n", "essay"),
        ("Format: Extended Essay\n", "essay"),
        ("Format: Reflective Journal\n", "reflective diary"),
        ("Format: Learning Diary\n", "reflective diary"),
        ("Genre: Academic Report\n", "report"),
        ("Genre: Critical Essay\n", "essay"),
    ],
)
def test_modified_academic_format_labels_resolve_canonically(
    brief_line: str, expected: str
) -> None:
    assert _format_of(brief_line) == expected, brief_line


@pytest.mark.parametrize(
    "ambiguous_or_negated",
    [
        "Assessment: Essay or report\n",
        "Assessment: Academic Report or Critical Essay\n",
        "Format: Essay or report\n",
        "Format: Academic Report or Critical Essay\n",
        "Genre: Essay or report\n",
        "Genre: Academic Report or Critical Essay\n",
        "Write an academic essay or a research report.\n",
        "Assessment: Not an essay\n",
        "Format: Not an essay\n",
        "Do not write an academic report.\n",
        "This assignment is not a critical essay.\n",
        "Assessment Type   Annual report\n",
        "Assessment report summary for logistics teams.\n",
        "Format: Arial 12pt, 1.5 line spacing.\n",
    ],
)
def test_ambiguous_negated_and_non_assessment_formats_stay_none(
    ambiguous_or_negated: str,
) -> None:
    assert _format_of(ambiguous_or_negated) is None, ambiguous_or_negated
    assert _format_cue(ambiguous_or_negated) is None, ambiguous_or_negated


def test_reflective_diary_and_unmapped_genre_stay_intact(workspace) -> None:
    diary_brief = (
        "Module code: RPT5010AA\n"
        "Assignment title: Individual reflective diary\n"
        "Aim: Reflect on your own decisions.\n"
        "Assignment task: Write four entries analysing one decision per entry with theory.\n"
    )
    diary_seq = _plant("RPT5010AA", diary_brief)
    assert read_assignment(diary_seq)["format"] == "reflective diary"

    unmapped_brief = "Genre: fieldnote\nQuestion: What did the site visit show?\n"
    unmapped_seq = _plant("FLD1010AA", unmapped_brief)
    unmapped_record = read_assignment(unmapped_seq)
    assert unmapped_record["format"] == "fieldnote"
    assert unmapped_record["mapped"] is False


def test_end_to_end_read_assignment_with_bulleted_cover_and_modified_format(workspace) -> None:
    brief = (
        "Module: URB7012\n"
        "Programme: MSc Urban Planning\n"
        "Assessment: Academic Report\n"
        "Question: Critically evaluate transit-oriented development in post-industrial cities.\n"
        "Formatting:\n"
        "- Cover page must include the title, programme, module code, and word count.\n"
        "- Submissions are marked anonymously; do not include your name or student ID.\n"
    )
    seq = _plant("URB7012", brief)
    record = read_assignment(seq)
    assert record["format"] == "report"
    assert record["module_code"] == "URB7012"
    assert record["programme"] == "MSc Urban Planning"
    tp = record["title_page"]
    assert tp["programme"] is True
    assert tp["name"] == "forbidden"
    assert tp["registration"] is False
    assert tp["labels"] == []
    assert {"assignment_title", "module_code", "word_count"} <= set(tp["fields"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("essay", "essay"),
        ("report", "report"),
        ("reflective diary", "reflective diary"),
        ("Academic Report", "report"),
        ("Research Report", "report"),
        ("Technical Report", "report"),
        ("Business Report", "report"),
        ("Individual Report", "report"),
        ("Critical Essay", "essay"),
        ("Academic Essay", "essay"),
        ("Extended Essay", "essay"),
        ("Reflective Journal", "reflective diary"),
        ("Learning Diary", "reflective diary"),
        ("  academic   report  ", "report"),
    ],
)
def test_allowed_format_accepts_modified_student_answers(raw: str, expected: str) -> None:
    assert _allowed_format(raw) == expected, raw


@pytest.mark.parametrize(
    "bad_answer",
    [
        "",
        "   ",
        "novel",
        "annual report",
        "essay or report",
        "not an essay",
        "presentation",
        "dissertation",
        "garbage report",
        "random essay",
        None,
        42,
    ],
)
def test_allowed_format_rejects_unknown_and_garbage_strings(bad_answer: object) -> None:
    assert _allowed_format(bad_answer) is None, bad_answer


def test_store_brief_answer_canonicalizes_modified_format_answers(workspace) -> None:
    silent = "Module: URB7015\nQuestion: Evaluate metropolitan freight policy.\n"
    seq = _plant("URB7015", silent)
    assert read_assignment(seq)["format"] is None

    outcome = store_brief_answer(seq, "Academic Report", None)
    assert outcome == ("stored", None)
    assert read_assignment(seq)["format"] == "report"

    outcome_journal = store_brief_answer(seq, "Reflective Journal", None)
    assert outcome_journal == ("stored", None)
    assert read_assignment(seq)["format"] == "reflective diary"

    outcome_bad = store_brief_answer(seq, "annual report", None)
    assert outcome_bad == ("ignored", None)
    assert read_assignment(seq)["format"] == "reflective diary"
