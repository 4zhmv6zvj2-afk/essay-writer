"""Regression tests for university module codes, Markdown brief headings, and rubric openings."""

from __future__ import annotations

import pytest
from helpers import open_sequence

from essay_writer.brief.assignment_gate import (
    _question_of,
    assignment_requirements,
    confirmed_question,
    mark_scheme_text,
)
from essay_writer.brief.cover_spec import module_id_from_brief
from essay_writer.brief.mark_scheme_fit import weighted_sections
from essay_writer.specialists.grok_bot import (
    basics_pass_lines,
    basics_pass_opens,
    confirm_gate,
    standard_opening,
)
from essay_writer.word.review import build_findings, findings_note_clears
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    essay_dir,
    essay_id_error,
    module_code,
    sequence_number,
)


def _plant(module: str, brief: str) -> str:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    return open_sequence(module)


@pytest.mark.parametrize(
    "code",
    [
        "URB7010",
        "CS101",
        "CS1001",
        "MATH201",
        "ECON3042",
        "MOD1004AA",
        "RPT5001AA",
        "ABCDEF1234ABCDEFGH",
    ],
)
def test_valid_university_module_codes_and_sequences_accepted(code: str) -> None:
    assert ESSAY_ID.fullmatch(code) is not None
    assert essay_id_error(code) is None

    seq = f"{code}-1"
    assert SEQUENCE_ID.fullmatch(seq) is not None
    assert module_code(seq) == code
    assert sequence_number(seq) == 1

    seq_two = f"{code}-12"
    assert SEQUENCE_ID.fullmatch(seq_two) is not None
    assert module_code(seq_two) == code
    assert sequence_number(seq_two) == 12


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "7010",
        "12345",
        "A101",
        "U7010",
        "CS12",
        "CS12345",
        "ABCDEFG1001",
        "AB100ABCDEFGHI",
        "PBS5001C",
        "URB7010A",
        "urb7010",
        "Urb7010",
        "cs101",
        "URB 7010",
        "URB7010/1",
        "../URB7010",
        "URB7010\\1",
        ".URB7010",
        "URB7010:1",
        "URB7010-0",
        "URB7010-a",
        "URB7010-1",
    ],
)
def test_malformed_module_codes_still_refused(bad_id: str) -> None:
    assert ESSAY_ID.fullmatch(bad_id) is None
    assert essay_id_error(bad_id) is not None


@pytest.mark.parametrize(
    "bad_seq",
    [
        "URB7010",
        "URB7010-0",
        "URB7010-01",
        "URB7010-a",
        "urb7010-1",
        "7010-1",
        "../URB7010-1",
        "PBS5001C-1",
    ],
)
def test_malformed_sequence_ids_still_refused(bad_seq: str) -> None:
    assert SEQUENCE_ID.fullmatch(bad_seq) is None
    assert sequence_number(bad_seq) is None


def test_standard_module_code_opens_sequence_and_parses_from_brief(workspace) -> None:
    brief = (
        "Module: URB7010\n"
        "Genre: essay\n"
        "## Essay Question\n"
        "Critically evaluate how urban green infrastructure mitigates surface-water flood risk.\n"
    )
    assert module_id_from_brief(brief) == "URB7010"
    assert module_id_from_brief("Module code: CS1001\n") == "CS1001"
    assert module_id_from_brief("**Module code:** MATH201\n") == "MATH201"
    assert module_id_from_brief("Module code: PBS5001C\n") is None
    assert module_id_from_brief("Module code: urb7010\n") is None

    seq = _plant("URB7010", brief)
    assert seq == "URB7010-1"
    record = assignment_requirements(seq)
    assert record["format"] == "essay"
    assert (
        record["question"]
        == "Critically evaluate how urban green infrastructure mitigates surface-water flood risk."
    )


@pytest.mark.parametrize(
    ("module", "genre", "heading", "question"),
    [
        (
            "URB7010",
            "essay",
            "## Essay Question",
            "Critically evaluate how urban green infrastructure mitigates surface-water flood risk.",
        ),
        (
            "CS1001",
            "essay",
            "# Assignment Question:",
            "Compare consensus protocols for fault-tolerant distributed ledgers.",
        ),
        (
            "MATH201",
            "report",
            "## Report Question",
            "Evaluate congestion pricing outcomes across three metropolitan transit corridors.",
        ),
        (
            "HIST301",
            "essay",
            "### Question:",
            "How did municipal water reforms reshape nineteenth-century public health?",
        ),
        (
            "ECON402",
            "report",
            "## Task",
            "Assess productivity spillovers from regional rail electrification.",
        ),
        (
            "MGMT501",
            "report",
            "### Assignment Task:",
            "Diagnose cold-chain bottlenecks and recommend a staged investment plan.",
        ),
    ],
)
def test_markdown_heading_questions_populate_requirements(
    workspace, module: str, genre: str, heading: str, question: str
) -> None:
    brief = (
        f"Module code: {module}\n"
        f"Genre: {genre}\n\n"
        f"{heading}\n"
        f"{question}\n\n"
        "## Word Count\n"
        "2,500 words (+/- 10%).\n"
    )
    seq = _plant(module, brief)
    record = assignment_requirements(seq)
    assert record["format"] == genre
    assert record["question"] == question
    assert confirmed_question(seq) == question


def test_markdown_heading_multiline_wrapping_and_precedence(workspace) -> None:
    wrapped = (
        "Genre: essay\n\n"
        "## Essay Question\n\n"
        "Critically evaluate how metropolitan housing policy balances\n"
        "affordability with transit-oriented densification.\n"
        "## Word Count\n"
        "2,000 words.\n"
    )
    assert (
        _question_of(wrapped)
        == "Critically evaluate how metropolitan housing policy balances affordability with transit-oriented densification."
    )

    # Inline Label: value keeps precedence over a Markdown heading question.
    inline_wins = (
        "Genre: essay\n"
        "Question: Inline question takes precedence.\n\n"
        "## Essay Question\n"
        "Heading question should not override inline label.\n"
    )
    assert _question_of(inline_wins) == "Inline question takes precedence."

    # Markdown heading question still beats a bare Title: field.
    beats_title = (
        "Title: Urban Sustainability Essay\n\n"
        "## Essay Question\n"
        "How effective are low-emission zones in cutting urban particulate pollution?\n"
    )
    assert (
        _question_of(beats_title)
        == "How effective are low-emission zones in cutting urban particulate pollution?"
    )

    # An empty question heading stops before the next heading.
    empty_heading = "## Essay Question\n\n## Word Count\n2,000 words.\n"
    assert _question_of(empty_heading, cues=False) is None


def test_reflective_diary_markdown_assignment_task_heading(workspace) -> None:
    diary_brief = (
        "Module code: PRAC401\n"
        "Assignment title: Individual reflective diary\n\n"
        "Aim: Reflect critically on weekly studio decisions.\n\n"
        "## Assignment Task\n"
        "Write four weekly entries analysing one decision per entry with theory and evidence.\n\n"
        "## Word Count\n"
        "2,000 words (+/- 10%).\n"
    )
    seq = _plant("PRAC401", diary_brief)
    record = assignment_requirements(seq)
    assert record["format"] == "reflective diary"
    assert record["question"] is not None
    assert "Reflect critically on weekly studio decisions." in record["question"]
    assert (
        "Write four weekly entries analysing one decision per entry with theory and evidence."
        in record["question"]
    )
    assert "Word Count" not in record["question"]


def test_markdown_rubric_table_opening_never_emits_raw_pipes_and_preserves_criteria(
    workspace,
) -> None:
    rubric_brief = (
        "Module code: URB7010\n"
        "Genre: essay\n\n"
        "## Essay Question\n"
        "Critically evaluate how urban green infrastructure mitigates surface-water flood risk.\n\n"
        "## Mark Scheme\n\n"
        "| Criterion | Fail (<50%) | Pass (50–59%) | Merit (60–69%) | Distinction (70–100%) |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Argument | Unclear thesis | Basic thesis | Clear argument | Original, rigorous argument |\n"
        "| Evidence | Minimal sources | Adequate sources | Strong synthesis | Comprehensive critical synthesis |\n"
        "| Structure | Disorganised | Logical flow | Cohesive sections | Seamless analytical arc |\n"
        "| Referencing | Many errors | Mostly accurate | Consistent Harvard | Faultless Harvard |\n"
    )
    seq = _plant("URB7010", rubric_brief)

    scheme = mark_scheme_text(seq)
    for criterion in ("Argument", "Evidence", "Structure", "Referencing"):
        assert criterion in scheme

    record = assignment_requirements(seq)
    assert record["mark_scheme"] is True
    assert record["highest_band"] == "70–100"

    lines = basics_pass_lines(seq)
    scores, format_line, question_line = lines
    assert scores.startswith("The mark scheme scores ")
    assert "|" not in scores
    for criterion in ("Argument", "Evidence", "Structure", "Referencing"):
        assert criterion in scores
    assert "Distinction" in scores
    assert "70–100" in scores
    assert format_line == "Format: essay."
    assert (
        question_line
        == "Question: Critically evaluate how urban green infrastructure mitigates surface-water flood risk."
    )
    assert standard_opening(seq) == scores
    assert basics_pass_opens("\n".join(lines) + "\nPlan notes.", lines) is True
    assert confirm_gate(seq, "\n".join(lines) + "\nPlan notes.") is None

    findings = build_findings(seq, {"text": "", "opened": False}, {"pdfs": [], "ran": False})
    assert "|" not in findings
    assert scores in findings
    assert findings_note_clears(findings, seq) is True


def test_markdown_rubric_table_fallbacks_and_weighted_criteria(workspace) -> None:
    header_only_brief = (
        "Module code: ECON201\n"
        "Genre: report\n\n"
        "## Report Question\n"
        "Assess fiscal multipliers in small open economies.\n\n"
        "## Mark Scheme\n"
        "| Criterion | Fail (<50%) | Pass (50–59%) | Distinction (70–100%) |\n"
        "| --- | --- | --- | --- |\n"
    )
    seq_header = _plant("ECON201", header_only_brief)
    opening_header = standard_opening(seq_header)
    assert opening_header.startswith("The mark scheme scores ")
    assert "|" not in opening_header
    assert "70–100" in opening_header
    findings_header = build_findings(
        seq_header, {"text": "", "opened": False}, {"pdfs": [], "ran": False}
    )
    assert findings_note_clears(findings_header, seq_header) is True

    band_rows_brief = (
        "Module code: ECON202\n"
        "Genre: report\n\n"
        "## Report Question\n"
        "Assess fiscal multipliers in small open economies.\n\n"
        "## Mark Scheme\n"
        "| Band | Descriptor |\n"
        "| --- | --- |\n"
        "| Distinction (70-100%) | Original, rigorous analysis |\n"
        "| Pass (50-59%) | Sound overview |\n"
    )
    seq_rows = _plant("ECON202", band_rows_brief)
    opening_rows = standard_opening(seq_rows)
    assert opening_rows.startswith("The mark scheme scores ")
    assert "|" not in opening_rows
    assert "70-100" in opening_rows
    findings_rows = build_findings(
        seq_rows, {"text": "", "opened": False}, {"pdfs": [], "ran": False}
    )
    assert findings_note_clears(findings_rows, seq_rows) is True

    weighted_table = (
        "| Criterion | Weight |\n"
        "| --- | --- |\n"
        "| Argument | 30% |\n"
        "| Evidence | 30% |\n"
        "| Structure | 20% |\n"
        "| Referencing | 20% |\n"
    )
    assert weighted_sections(weighted_table) == [
        {"name": "Argument", "weight": 30},
        {"name": "Evidence", "weight": 30},
        {"name": "Structure", "weight": 20},
        {"name": "Referencing", "weight": 20},
    ]
