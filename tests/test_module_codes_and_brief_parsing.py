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
from essay_writer.brief.basics_opening import (
    basics_pass_lines,
    basics_pass_opens,
    confirm_gate,
    standard_opening,
)
from essay_writer.brief.cover_spec import module_id_from_brief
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
    assert module_id_from_brief("Module code: A101\n") is None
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


def test_markdown_rubric_table_fallbacks(workspace) -> None:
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


def test_module_codes_positive_variants_and_non_module_traps() -> None:
    assert (
        module_id_from_brief("Module Code: LAW204A\nModule Title: Administrative Law") == "LAW204A"
    )
    assert (
        module_id_from_brief("Module Code: COMP-3012\nModule Title: Distributed Systems")
        == "COMP-3012"
    )
    assert (
        module_id_from_brief("Module Code: BUS_501\nModule Title: Organisational Behaviour")
        == "BUS_501"
    )
    assert module_id_from_brief("Module Code: MGT-7001B\nModule Title: Strategy") == "MGT-7001B"
    assert module_id_from_brief("Module code: EN101\n") == "EN101"
    assert module_id_from_brief("Module code: BS2010\n") == "BS2010"

    # Negative guards: months, seasons, acronyms+year, generic unit labels must not capture.
    for trap in (
        "MAY 2026: Assessment Brief",
        "FALL 2026 - Research Methods",
        "UNIT 101: Introduction to Ethics",
        "# GDPR-2018: Data Governance Compliance\n# SDG-2030: Sustainable Cities Framework",
    ):
        assert module_id_from_brief(trap) is None, trap


def test_multipage_rubrics_au_bands_decimal_and_point_weights(workspace) -> None:
    from essay_writer.brief.assignment_gate import percentage_weights_only, read_assignment
    from essay_writer.brief.brief_io import PERCENT_RE, marking_table_bounds

    # AU abbreviated bands (HD | D | C | P | F).
    au_brief = (
        "Module code: MGMT2005\nGenre: report\n"
        "Question: Analyse supply chain resilience.\nWord count: 2,500 words.\n\n"
        "## Marking Criteria\n"
        "| Criterion | HD | D | C | P | F |\n| --- | --- | --- | --- | --- | --- |\n"
        "| Analysis | Insightful | Strong | Competent | Basic | Incomplete |\n"
    )
    au_seq = _plant("MGMT2005", au_brief)
    au_rec = read_assignment(au_seq)
    assert au_rec["mark_scheme"] is True
    assert au_rec["highest_band"] == "HD"

    # Named bands without numeric ranges never fall back to Pass; 0-100 scale never beats Distinction.
    named_brief = (
        "Module code: MGMT2006\nGenre: essay\nQuestion: Evaluate governance.\n\n"
        "## Marking Criteria\n"
        "| Criterion | High Distinction | Distinction | Credit | Pass | Fail |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| Analysis | Exceptional | Strong | Good | Basic | Poor |\n"
    )
    assert read_assignment(_plant("MGMT2006", named_brief))["highest_band"] == "High Distinction"

    scale_brief = (
        "Module code: MGMT2007\nGenre: essay\nQuestion: Evaluate governance.\n\n"
        "## Mark scheme\nMarking scale: scored 0-100.\n"
        "Distinction (70%+): Original work.\n"
    )
    assert read_assignment(_plant("MGMT2007", scale_brief))["highest_band"] in {
        "Distinction",
        "70+",
    }

    # Pointer line skipped + multi-page continuation preserved + opening includes Page 3 criteria.
    multipage_brief = (
        "Module code: PUBH4010\nGenre: essay\nWord count: 3,000 words.\n"
        "Question: Evaluate vaccine hesitancy interventions.\n"
        "Rubric: see the full assessment rubric at the end of this brief.\n\n"
        "Instructions: Read all case readings carefully.\n\n"
        "## Rubric\n"
        "| Assessment Area | Exemplary (85-100%) | Proficient (70-84%) | Pass (50-69%) | Fail (0-49%) |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| Epidemiological rigour | Authoritative | Clear | Adequate | Flawed |\n\n"
        "## Page 3 (continued)\n"
        "| Policy feasibility | Actionable | Sound | Limited | Absent |\n"
        "| Referencing accuracy | Flawless | Minor slips | Inconsistent | Missing |\n"
    )
    mp_seq = _plant("PUBH4010", multipage_brief)
    mp_rec = read_assignment(mp_seq)
    assert mp_rec["mark_scheme"] is True
    assert mp_rec["highest_band"] == "85-100"
    assert "Policy feasibility" in mark_scheme_text(mp_seq)
    mp_opening = standard_opening(mp_seq)
    assert "Policy feasibility" in mp_opening

    # Plain-text tail stop (even with numeric ranges on Word count/Referencing) and curly apostrophe.
    pdf_style = (
        "Module code: ECON3001\nMarking Criteria\n"
        "Criterion | 70-100 | 60-69\nAnalysis | Great | Good\n"
        "Word count: 2,000-2,500 words.\nReferencing: 10-20%\n"
    )
    assert marking_table_bounds(pdf_style) == (1, 4)
    curly = (
        "Marking Criteria\nCriterion | 70-100 | 60-69\nAnalysis | Great | Good\n"
        "Marker\u2019s comments:\nWell done.\n"
    )
    assert marking_table_bounds(curly) == (0, 3)

    # "## Mark scheme (continued)" continuation heading is kept.
    ms_cont = (
        "Module code: PUBH4011\nGenre: essay\nQuestion: Assess screening.\n\n"
        "## Mark scheme\n| Criterion | 70-100 | 60-69 |\n| --- | --- | --- |\n"
        "| Rigour | Original | Strong |\n\n"
        "## Mark scheme (continued)\n| Clarity | Crisp | Clear |\n"
    )
    assert "Clarity" in mark_scheme_text(_plant("PUBH4011", ms_cont))

    # Decimal % weights and point-based weights.
    assert PERCENT_RE.findall("12.5% / 50% / 37.5%") == ["12.5", "50", "37.5"]
    dec_brief = (
        "Module code: ECON3002\nGenre: essay\nQuestion: Evaluate inflation.\n\n"
        "| Criterion | Weight |\n| --- | --- |\n"
        "| Argument | 12.5% |\n| Evidence | 50% |\n| Clarity | 37.5% |\n"
    )
    assert percentage_weights_only(_plant("ECON3002", dec_brief)) is True

    pts_brief = (
        "Module code: CIVL3002\nGenre: report\nQuestion: Assess flood barriers.\n\n"
        "## Marking Breakdown (out of 100 points)\n"
        "| Criterion | Max Points |\n| --- | --- |\n"
        "| Hydrological modelling | 40 pts |\n| Cost-benefit | 35 pts |\n| Clarity | 25 pts |\n"
    )
    pts_seq = _plant("CIVL3002", pts_brief)
    assert read_assignment(pts_seq)["mark_scheme"] is True
    assert "Hydrological modelling" in mark_scheme_text(pts_seq)

    # Whitespace-delimited AU abbreviated grade-band header (plain-text / PDF without pipes).
    ws_au_brief = (
        "Module code: MGMT2008\nGenre: essay\nQuestion: Evaluate trade policy.\n\n"
        "Assessment Criteria\n"
        "Dimension      HD         D          C          P          F\n"
        "Analysis       Original   Strong     Sound      Basic      Weak\n"
    )
    ws_au_seq = _plant("MGMT2008", ws_au_brief)
    ws_au_rec = read_assignment(ws_au_seq)
    assert ws_au_rec["mark_scheme"] is True
    assert ws_au_rec["highest_band"] == "HD"

    # Negative guard: plain prose mentioning single-letter initials does not trigger AU bands.
    initials_brief = (
        "Module code: MGMT2009\nGenre: essay\n"
        "Question: Compare participants D, C, P, and F in the survey cohort.\n"
    )
    assert read_assignment(_plant("MGMT2009", initials_brief))["mark_scheme"] is False

    # Single-space collapsed PDF AU band headers (canonical descending and ascending order).
    from essay_writer.brief.brief_io import au_abbrev_bands_in_line

    pdf_desc_brief = (
        "Module code: MGMT2010\nGenre: essay\nQuestion: Evaluate trade policy.\n\n"
        "Criterion HD D C P F\n"
        "Analysis Original Strong Sound Basic Weak\n"
    )
    pdf_desc_rec = read_assignment(_plant("MGMT2010", pdf_desc_brief))
    assert pdf_desc_rec["mark_scheme"] is True
    assert pdf_desc_rec["highest_band"] == "HD"

    assert au_abbrev_bands_in_line("Criterion F P C D HD") == ["F", "P", "C", "D", "HD"]
    assert au_abbrev_bands_in_line("Compare options A B C D in the table.") == []
    assert au_abbrev_bands_in_line("Sections C P cover methodology.") == []
    assert au_abbrev_bands_in_line("Grades C P F are used.") == []
    assert au_abbrev_bands_in_line("Compare D C P F cohorts.") == []
    assert au_abbrev_bands_in_line("Option   HD   D   grades") == []

    # Single-space UK/AU named band headers.
    named_ss = (
        "Module code: MGMT2011\nGenre: essay\nQuestion: Evaluate trade policy.\n\n"
        "Criterion High Distinction Distinction Credit Pass Fail\n"
        "Analysis Original Strong Sound Basic Weak\n"
    )
    named_ss_rec = read_assignment(_plant("MGMT2011", named_ss))
    assert named_ss_rec["mark_scheme"] is True
    assert named_ss_rec["highest_band"] == "High Distinction"
