"""Reflective diary is a third writing type. Essay and report stay as they are."""

from pathlib import Path

from helpers import ESSAY, harvard_cite, open_sequence, pack

from essay_writer.brief import diary
from essay_writer.brief.assignment_gate import (
    blocked_identity_keys,
    body_is_justified,
    cover_field_rows,
    document_word_band,
    layout_for,
    read_assignment,
)
from essay_writer.brief.basics_opening import basics_pass_lines
from essay_writer.brief.brief_contract import genre_from_brief_text
from essay_writer.brief.cover_spec import module_id_from_brief, print_cover_row
from essay_writer.brief.diary import (
    diary_signals,
    section_word_plan,
)
from essay_writer.citations.textutil import word_band_from_brief_text
from essay_writer.workspace.paths import essay_dir, essay_id_error

REPO = Path(__file__).resolve().parents[1]
DIARY = "RPT5001AA"
SPELL = (
    "In the text, write out every author when there are more than two, "
    "and spell them out again in the reference list."
)

DIARY_BRIEF = (
    """
Assignment title: Individual reflective diary

Module title: Practice module
Module code: RPT5001AA

Aim: Understand the practice by reflecting on your own decisions.

Assignment task: Write four entries. Each entry names one decision and critically analyses it with theory and evidence.

The main body of the report is the diary. First person is allowed.

One entry for each occasion: North occasion, South occasion, East occasion, and West occasion.

Each entry is about 500 words, plus or minus 10%.
The whole diary is 2,000 words, plus or minus 10%.

Title page: module title, module code, assignment title, registration number, and the word count.
The name does not appear on the title page or anywhere else in the file.

Pages: Arial, size 12. Headings bold and left-aligned. Body text fully justified. 1.5 line spacing. 2.5 cm margins on all sides. Page numbers in the lower right.

# Marking criteria/feedback form

| Criterion | 0-39 | 40-49 | 50-59 | 60-69 | 70+ |
| --- | --- | --- | --- | --- | --- |
| Clarity of the decisions | thin | partial | sound | clear | exact and evidenced |

Participant number
Comments
Strengths
Areas for improvement

"""
    + SPELL
    + "\n"
)

ESSAY_BRIEF = (
    "Genre: essay\n"
    "Assignment title: Essay on the corridor\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Include a reflective section on what you learned.\n"
)
REPORT_BRIEF = (
    "Genre: report\n"
    "Assignment title: Individual business report\n"
    "Question: How do chokepoints constrain the corridor?\n"
    "Reflection\n"
    "One short reflective section on the process.\n"
)


def _open(module: str) -> str:
    return open_sequence(module)


def _write_brief(module: str, text: str) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def test_diary_activates_and_essay_report_stay(workspace):
    assert diary_signals(DIARY_BRIEF) is True
    assert genre_from_brief_text(DIARY_BRIEF) == "diary"
    assert genre_from_brief_text("This assignment is a reflective diary.\n") is None
    assert diary_signals("This assignment is a logbook of weekly entries.\n") is False
    assert genre_from_brief_text(ESSAY_BRIEF) == "essay"
    assert genre_from_brief_text(REPORT_BRIEF) == "report"
    assert genre_from_brief_text("**Genre:** report\n") == "report"
    assert genre_from_brief_text("*Genre:* essay\n") == "essay"

    _write_brief(DIARY, DIARY_BRIEF)
    _write_brief(ESSAY, "")
    seq = _open(DIARY)
    assert read_assignment(seq)["format"] == "reflective diary"

    router = (REPO / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    helper = (REPO / "docs" / "reflective-diary-helpers.md").read_text(encoding="utf-8")
    assert "docs/reflective-diary-helpers.md" in router
    assert "docs/essay-writing-helpers.md" in router
    assert "docs/report-writing-helpers.md" in router
    assert "reflective section" in router.casefold()
    assert "invent-forbid" not in (router).casefold()
    assert "invent-forbid" not in (helper).casefold()
    for banned in ("RPT5001AA", "Environmental sustainability", "28 Nov", "Stakeholder mapping"):
        assert banned not in helper
    assert "University of Sydney" in helper or "Sydney Learning Centre" in helper
    assert "Reflective writing" in helper
    assert "Harvard Referencing" in helper
    assert "et al." in helper


def test_brief_table_is_extracted_and_the_top_band_is_printed(workspace):
    from essay_writer.brief.assignment_gate import extract_marking_table

    _write_brief(DIARY, DIARY_BRIEF)
    seq = _open(DIARY)
    seen = read_assignment(seq)
    table = essay_dir(DIARY) / "marking-table.md"
    # Read-only read_assignment computes the marking table in memory without mutating disk.
    assert not table.exists()
    copied = extract_marking_table(seq)
    assert table.is_file()
    assert table.read_text(encoding="utf-8") == copied
    assert "70+" in copied
    assert "exact and evidenced" in copied
    for field in ("Participant number", "Comments", "Strengths", "Areas for improvement"):
        assert field not in copied
    assert seen["mark_scheme"] is True
    assert seen["highest_band"] == "70+"
    assert seen["format"] == "reflective diary"
    for invented in ("Distinction", "Merit", "First"):
        assert invented not in (seen["highest_band"] or "")
        assert invented not in copied

    lines = basics_pass_lines(seq)
    assert lines[0].startswith("How to score high: 70+")
    assert "exact and evidenced" in lines[0]
    assert lines[1] == "Format: reflective diary."
    for invented in ("Distinction", "Merit", "First"):
        assert invented not in lines[0]

    bare = (
        "Marking criteria\n\n"
        "Clarity of the decisions is one criterion.\n"
        "There is no band column on this table.\n"
    )
    from essay_writer.brief.assignment_gate import _highest_band

    assert _highest_band(bare) is None
    assert (
        _highest_band("High Distinction (80-100): evidenced\nMerit (60-69): sound\n")
        == "High Distinction"
    )

    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: essay\nQuestion: Should the council publish the figure?\n",
        encoding="utf-8",
    )
    (folder / "mark-scheme.md").write_text(
        "High Distinction (80-100): evidenced\nPass (50-59): adequate\n",
        encoding="utf-8",
    )
    essay = _open(ESSAY)
    essay_seen = read_assignment(essay)
    assert essay_seen["highest_band"] == "High Distinction"
    assert essay_seen["format"] == "essay"
    assert not (essay_dir(ESSAY) / "marking-table.md").exists()
    assert basics_pass_lines(essay)[0].startswith("The mark scheme scores")


def test_ac3_aim_and_assignment_task_are_the_ask(workspace):
    _write_brief(DIARY, DIARY_BRIEF)
    seq = _open(DIARY)
    seen = read_assignment(seq)
    question = seen["question"]
    assert "Understand the practice by reflecting on your own decisions." in question
    assert (
        "Each entry names one decision and critically analyses it with theory and evidence."
        in question
    )
    assert "Question:" not in DIARY_BRIEF.split("Assignment task", 1)[0]
    line = basics_pass_lines(seq)[2]
    assert line.startswith("Question: ")
    assert "Understand the practice" in line
    assert "critically analyses it with theory" in line

    _write_brief("RPT6001AA", ESSAY_BRIEF)
    essay = _open("RPT6001AA")
    essay_seen = read_assignment(essay)
    assert essay_seen["question"] == "How do chokepoints constrain the corridor?"
    assert essay_seen["format"] == "essay"


def test_ac4_total_and_section_words_and_a_silent_plan(workspace):
    plan = section_word_plan(DIARY_BRIEF)
    assert plan["total"]["limit"] == 2000
    assert plan["total"]["min"] == 1800
    assert plan["total"]["max"] == 2200
    assert plan["clash"] is None
    assert plan["plan_not_brief_rule"] is False
    assert [row["name"] for row in plan["sections"]] == [
        "North occasion",
        "South occasion",
        "East occasion",
        "West occasion",
    ]
    assert all(row["from_brief"] is True for row in plan["sections"])
    assert all(row["limit"] == 500 for row in plan["sections"])
    assert word_band_from_brief_text(DIARY_BRIEF)["limit"] == 2000
    assert word_band_from_brief_text(DIARY_BRIEF)["min"] == 1800

    _write_brief(DIARY, DIARY_BRIEF)
    assert document_word_band(DIARY)["limit"] == 2000

    clash = section_word_plan(
        "Assignment title: Individual reflective diary\n"
        "Write four entries. Each entry names one decision and analyses it with theory.\n"
        "One entry for each occasion: North occasion, South occasion, East occasion, and West occasion.\n"
        "Each entry is about 800 words.\n"
        "The whole diary is 2,000 words.\n"
    )
    assert clash["clash"]
    assert clash["total"]["limit"] == 2000
    assert clash["sections"][0]["limit"] == 800
    assert "do not add up" in clash["clash"].casefold() or "do not add up" in clash["clash"]

    silent = (
        "Assignment title: Individual reflective diary\n"
        "Write two entries. Each entry names one decision and analyses it with theory.\n"
        "One entry for each occasion: North occasion and South occasion.\n"
        "The whole diary is 2,000 words, plus or minus 10%.\n"
    )
    planned = section_word_plan(silent)
    assert planned["plan_not_brief_rule"] is True
    assert planned["clash"] is None
    assert len(planned["sections"]) == 2
    assert all(row["from_brief"] is False for row in planned["sections"])
    assert sum(row["limit"] for row in planned["sections"]) == 2000
    assert "rule the brief wrote" not in str(planned["sections"])

    essay_band = word_band_from_brief_text("Word count: 800 words (720 to 880).\n")
    assert essay_band["min"] == 720
    assert essay_band["max"] == 880
    assert word_band_from_brief_text("Word count: 500 words.\n")["limit"] == 500


def test_ac5_module_id_accepts_a_brief_code_or_mints(workspace):
    assert essay_id_error(DIARY) is None
    assert essay_id_error("PBS5001C") is not None
    assert module_id_from_brief(DIARY_BRIEF) == DIARY
    assert module_id_from_brief(DIARY_BRIEF) != "RPT5001BB"
    assert module_id_from_brief(DIARY_BRIEF) != "PBS5001C"
    seq = _open(DIARY)
    assert seq == f"{DIARY}-1"

    untitled = (
        "Module title: Coastal Practice Diary\n"
        "Assignment title: Individual reflective diary\n"
        "Write two entries. Each entry names one decision and analyses it with theory.\n"
    )
    minted = module_id_from_brief(untitled)
    assert minted
    assert not minted.endswith("HK")
    assert essay_id_error(minted) is None
    assert essay_id_error("MOD1004AA") is None
    opened = _open(minted)
    assert opened == f"{minted}-1"


def test_ac6_title_page_follows_the_brief_and_blocks_a_forbidden_name(workspace):
    _write_brief(DIARY, DIARY_BRIEF)
    seq = _open(DIARY)
    body = pack(DIARY)
    body["assessment"] = "Individual reflective diary"
    body["module_title"] = "Practice module"
    body["registration_number"] = "445566"
    body["sections"] = [
        {"heading": "North occasion", "body": "One decision, with theory."},
        {"heading": "South occasion", "body": "A later decision, with theory."},
    ]
    report = {
        "title": "Individual reflective diary",
        "word_count": {"counted": 40, "stated": 2000},
        "sections": body["sections"],
        "figures": [],
        "tables": [],
        "sources": [],
    }
    rows = cover_field_rows(seq, body, report, essay=False)
    joined = "\n".join(print_cover_row(row) for row in rows)
    assert "Practice module" in joined
    assert DIARY in joined
    assert "Individual reflective diary" in joined
    assert "Registration number: 445566" in joined
    assert "Teaching partner" not in joined
    assert "PROG01" not in joined
    assert "Conclusion:" not in joined
    assert blocked_identity_keys(seq, body) == []

    named = dict(body)
    named["student_name"] = "Ada Example"
    assert "student_name" in blocked_identity_keys(seq, named)
    named_rows = cover_field_rows(seq, named, report, essay=False)
    named_lines = "\n".join(print_cover_row(row) for row in named_rows)
    assert "Ada Example" not in named_lines
    assert "Registration number: 445566" in named_lines

    essay_body = pack(ESSAY)
    essay_body["student_number"] = "445566"
    assert "student_number" in blocked_identity_keys(ESSAY, essay_body)

    assert layout_for(seq)["margin_cm"] == 2.5
    assert layout_for(seq)["page_number"] == "right"
    assert layout_for(seq)["heading_pt"] == 12
    assert body_is_justified(seq) is True
    assert layout_for(ESSAY) == {}


def _uses_et_al(count: int) -> bool:
    authors = [{"family": f"Author{i}", "given": "A."} for i in range(count)]
    cited = harvard_cite(
        [{"source_id": "s1", "authors": authors, "year": "2020", "title": "Study"}],
        {"source_id": "s1"},
    )
    return "et al." in cited


def test_ac7_harvard_et_al_ignores_a_spell_all_authors_line():
    assert _uses_et_al(2) is False
    assert _uses_et_al(3) is False
    assert _uses_et_al(4) is True
    guide = (REPO / "docs" / "referencing-harvard.md").read_text(encoding="utf-8")
    helper = (REPO / "docs" / "reflective-diary-helpers.md").read_text(encoding="utf-8")
    assert "does not replace this rule" in guide
    assert "Four or more" in guide
    assert "spell every author" in helper.casefold()
    assert "et al." in helper
    assert "invent-forbid" not in (guide).casefold()


def test_diary_caps_entry_count_and_word_plan() -> None:
    brief = "Diary brief with 9999999 entries of 200 words each."
    assert diary.entry_count(brief) == diary.MAX_DIARY_ENTRIES
    plan = diary.section_word_plan(brief, part_count=50000)
    assert len(plan["sections"]) == diary.MAX_DIARY_ENTRIES


def test_diary_north_star_accepts_named_first_person_entries_and_rejects_non_reflective_prose(
    workspace: Path,
) -> None:
    """Reflective diary Stage 5 prose with all named entries + first-person reflection passes north-star."""
    from essay_writer.brief.assignment_gate import north_star_gate

    _write_brief(DIARY, DIARY_BRIEF.split("# Marking criteria", 1)[0])
    seq = _open(DIARY)

    genuine_diary_body = (
        "## North occasion\n"
        "During this practice session I decided to pause and examine my own decision using "
        "theory and evidence.\n\n"
        "## South occasion\n"
        "I critically analysed my second decision against clinical evidence.\n\n"
        "## East occasion\n"
        "Reflecting on my third decision showed how practice theory guided the outcome.\n\n"
        "## West occasion\n"
        "In my fourth entry I evaluated the trade-off with supporting evidence.\n"
    )
    assert "reflective diary" not in genuine_diary_body.casefold()
    passed = north_star_gate(seq, genuine_diary_body)
    assert passed["format_met"] is True, passed
    assert passed["passed"] is True, passed

    # Negative-context guard 1: third-person prose carrying every entry name without
    # first-person or reflective voice must still fail format_met.
    third_person_only = (
        "## North occasion\n"
        "The team examined one decision using theory and evidence in practice.\n\n"
        "## South occasion\n"
        "The unit critically analysed another decision with evidence.\n\n"
        "## East occasion\n"
        "Operators evaluated the third decision against theory.\n\n"
        "## West occasion\n"
        "Staff assessed the final decision with supporting evidence.\n"
    )
    no_reflection = north_star_gate(seq, third_person_only)
    assert no_reflection["passed"] is False, no_reflection
    assert no_reflection["format_met"] is False, no_reflection

    # Negative-context guard 2: first-person reflective prose missing named entries fails format_met.
    missing_entries = (
        "## North occasion\n"
        "I decided to reflect on my practice decision using theory and evidence.\n"
    )
    incomplete = north_star_gate(seq, missing_entries)
    assert incomplete["passed"] is False, incomplete
    assert incomplete["format_met"] is False, incomplete


def test_diary_split_list_preserves_compound_and_ampersand_names() -> None:
    """Compound workshop names with internal 'and' or '&' stay whole; Oxford 'and' still splits."""
    assert diary.named_entries(
        "One entry for each workshop: Research and Development, Teamwork, Risk and Compliance."
    ) == ["Research and Development", "Teamwork", "Risk and Compliance"]
    assert diary.named_entries(
        "One entry for each workshop: Research & Development, Health & Safety, and Risk & Compliance."
    ) == ["Research & Development", "Health & Safety", "Risk & Compliance"]
    assert diary.named_entries(
        "One entry for each workshop: Strategy; People and Culture; and Operations."
    ) == ["Strategy", "People and Culture", "Operations"]
    assert diary.named_entries(
        "One entry for each occasion: North occasion and South occasion."
    ) == ["North occasion", "South occasion"]


def test_explicit_format_negations_and_report_modifiers_override_diary_heuristics(
    workspace,
) -> None:
    # Explicit Format/Genre beats heuristic diary signals and diary titles.
    for code, brief_text, expected in (
        (
            "NURS3001",
            "Format: Essay\nQuestion: Critically evaluate the role of a reflective journal in nursing education, analysing evidence and clinical decisions.\n",
            "essay",
        ),
        (
            "NURS3002",
            "Format:\u00a0Report\nThis is a business report, not a reflective diary. Analyse strategic decisions with evidence.\n",
            "report",
        ),
        (
            "NURS3003",
            "Genre: Essay\nTitle: Evaluating the reflective diary in teacher training\nAnalyse evidence and decisions.\n",
            "essay",
        ),
        (
            "BMAN3010",
            "Task: Do not write an essay; write a business report evaluating supply chain risk.\n",
            "report",
        ),
        (
            "MGMT4020",
            "Assessment Task: Write a formal business report analysing corporate governance decisions using agency theory.\n"
            "Note: Unlike a reflective diary, do not write personal entries or use first person.\n",
            "report",
        ),
        (
            "FIN3001",
            "Format: Financial Report\nQuestion: Evaluate liquidity.\n",
            "report",
        ),
        (
            "FIN3002",
            "Task: Write an individual 2,500-word business report on capital structure.\n",
            "report",
        ),
        (
            "CHEM2001",
            "Genre: Lab report\nQuestion: Measure viscosity.\n",
            "report",
        ),
    ):
        _write_brief(code, brief_text)
        seq = _open(code)
        assert read_assignment(seq)["format"] == expected, code

    # Positive reflective log / learning journal recognition.
    log_brief = (
        "Assignment Title: Clinical Reflective Log\n"
        "Write 5 weekly entries reflecting on your own practice and learning events "
        "using Gibbs' reflective cycle.\n"
    )
    assert genre_from_brief_text(log_brief) == "diary"
    assert (
        genre_from_brief_text(
            "Write a formal business report. Unlike a reflective diary, do not write personal entries."
        )
        != "diary"
    )

    assert genre_from_brief_text("Genre: Essay (not a reflective diary)") == "essay"
    assert genre_from_brief_text("Genre: Report - not a diary") == "report"

    # Negative-context guard: an essay or report discussing a reflective log/portfolio stays essay/report.
    for code, prose_brief, expected in (
        (
            "NURS3004",
            "Write an essay discussing a reflective portfolio in clinical practice, analysing evidence and decisions.\n",
            "essay",
        ),
        (
            "NURS3005",
            "Write a report evaluating a reflective log in nursing training, analysing evidence and decisions.\n",
            "report",
        ),
    ):
        assert genre_from_brief_text(prose_brief) != "diary", code
        _write_brief(code, prose_brief)
        assert read_assignment(_open(code))["format"] == expected, code
