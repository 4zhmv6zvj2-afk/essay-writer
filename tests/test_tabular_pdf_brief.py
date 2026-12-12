"""Tabular PDF-extracted brief parsing regressions.

All fixtures here are purely synthetic approximations of PDF-extracted layouts:
no-colon whitespace-aligned metadata rows, standalone multi-line and bulleted
Task blocks, embedded tabular marking rubrics without a Mark scheme heading,
and standalone tabular weight blocks without a Section weights heading.
"""

from __future__ import annotations

from helpers import open_sequence

from essay_writer.brief.assignment_gate import (
    NO_MARK_SCHEME,
    PERCENTAGE_WEIGHTS,
    _brief_without_scheme,
    _format_cue,
    _question_of,
    _scheme_percentages,
    _scheme_source,
    mark_scheme_text,
    percentage_weights_only,
    read_assignment,
)
from essay_writer.brief.diary import marking_table_span
from essay_writer.specialists.grok_bot import basics_pass_lines
from essay_writer.workspace.paths import essay_dir


def _plant(module: str, brief: str) -> str:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief, encoding="utf-8")
    return open_sequence(module)


def test_tabular_no_colon_metadata_resolves_format_and_keeps_guards(workspace):
    """Tabular no-colon Assessment/Assignment Type rows resolve format; guards hold."""
    cases = (
        ("TAB1001AA", "Assessment Type                  Individual report\n", "report"),
        ("TAB1002AA", "Assessment Type\tEssay\n", "essay"),
        ("TAB1003AA", "Assignment Type   Reflective diary\n", "reflective diary"),
        ("TAB1004AA", "Assignment Type\tIndividual report\n", "report"),
        ("TAB1005AA", "Assessment Type: Individual report\n", "report"),
    )
    for module, brief, expected in cases:
        assert _format_cue(brief) == expected, module
        seq = _plant(module, brief)
        assert read_assignment(seq)["format"] == expected, module

    # Negative guards: negation, either-or ambiguity, topic mentions, single-space prose.
    assert _format_cue("Assessment Type   Not an essay.\n") is None
    assert _format_cue("Do not write an essay.\n") is None
    assert _format_cue("Assessment Type   Essay or report\n") is None
    assert _format_cue("This assignment is an essay or a report.\n") is None
    assert _format_cue("Write an essay on the annual report of one named firm.\n") == "essay"
    assert _format_cue("Assessment Type   Annual report\n") is None
    assert _format_cue("Assessment report summary for logistics teams.\n") is None

    # Explicit Genre/Format label still wins over tabular cue.
    labelled = _plant(
        "TAB1006AA",
        "Genre: essay\nAssessment Type                  Individual report\n",
    )
    assert read_assignment(labelled)["format"] == "essay"


def test_standalone_multiline_and_bulleted_task_returns_full_unwrapped_text(workspace):
    """Standalone multi-line and bulleted Task blocks return complete unwrapped text."""
    brief = (
        "Module Code                  TAB2001AA\n"
        "Assessment Type              Individual report\n"
        "\n"
        "Task:\n"
        "\n"
        "Acting as an external operations advisor for a regional port authority,\n"
        "prepare a diagnostic report that evaluates corridor bottlenecks across\n"
        "its strategic priorities: cost and carbon.\n"
        "\n"
        "• Assess inbound freight schedules and berth turnaround delays across\n"
        "  three peak quarters.\n"
        "- Compare two modal-shift options using published capacity data and\n"
        "  state a justified recommendation.\n"
        "\n"
        "Word Count                   4,000 words (+/- 10%)\n"
        "\n"
        "Criterion   Weight   Learning Outcome (LO)\n"
        "Corridor diagnosis   60%   LO1\n"
        "Modal comparison     40%   LO2\n"
    )
    extracted = _question_of(brief)
    assert extracted is not None
    assert "\n" not in extracted
    assert "Acting as an external operations advisor for a regional port authority" in extracted
    assert "its strategic priorities: cost and carbon." in extracted
    assert (
        "Assess inbound freight schedules and berth turnaround delays across three peak quarters."
        in extracted
    )
    assert (
        "Compare two modal-shift options using published capacity data and state a justified recommendation."
        in extracted
    )
    assert "Word Count" not in extracted
    assert "Corridor diagnosis" not in extracted

    seq = _plant("TAB2001AA", brief)
    record = read_assignment(seq)
    assert record["format"] == "report"
    assert record["question"] == extracted
    assert basics_pass_lines(seq)[2] == f"Question: {extracted}"

    # Blank lines between bullets still capture all bullets and stop at later prose.
    spaced_bullets = (
        "Task:\n"
        "\n"
        "• First wrapped bullet explaining the\n"
        "  network baseline.\n"
        "\n"
        "• Second wrapped bullet evaluating\n"
        "  dispatch options.\n"
        "\n"
        "Submission details appear below.\n"
    )
    spaced_extracted = _question_of(spaced_bullets)
    assert spaced_extracted is not None
    assert "network baseline." in spaced_extracted
    assert "dispatch options." in spaced_extracted
    assert "Submission details" not in spaced_extracted

    # Standalone Task without colon stops before subsequent blank-line prose.
    no_colon = (
        "Task\n"
        "\n"
        "Evaluate how cold-chain warehouses reduce spoilage across\n"
        "regional distribution hubs.\n"
        "\n"
        "Submit your work through the virtual learning portal before noon.\n"
    )
    no_colon_extracted = _question_of(no_colon)
    assert (
        no_colon_extracted
        == "Evaluate how cold-chain warehouses reduce spoilage across regional distribution hubs."
    )

    # Single-line labels and label precedence remain unchanged.
    assert (
        _question_of("Question: Single line question.\nEvaluate how another line reads.\n")
        == "Single line question."
    )
    assert (
        _question_of("Title: Brief title\nQuestion: Preferred question?\n") == "Preferred question?"
    )
    assert (
        _question_of("Title: Brief title\nTask:\n\nEvaluate wrapped task text.\n")
        == "Evaluate wrapped task text."
    )


def test_embedded_tabular_rubric_without_scheme_heading_is_captured_and_excluded(workspace):
    """Embedded tabular marking rubrics set mark_scheme/highest_band and stay out of cues."""
    rubric_brief = (
        "Assessment Type                  Individual report\n"
        "\n"
        "Task:\n"
        "Evaluate how inland rail depots reduce port congestion.\n"
        "\n"
        "Item/Criteria   1st (80-100%)   1st (70-79%)   2:1 (60-69%)   2:2 (50-59%)   3rd (40-49%)   Fail (0-39%)\n"
        "Analysis        Write an essay or report style synthesis; Evaluate how KPIs scale?\n"
        "Evidence        Strong use of industry benchmarks throughout.\n"
    )
    span = marking_table_span(rubric_brief)
    assert "Item/Criteria" in span
    assert "1st (80-100%)" in span

    stripped = _brief_without_scheme(rubric_brief)
    assert "Item/Criteria" not in stripped
    assert "Write an essay" not in stripped
    assert "KPIs scale?" not in stripped

    seq = _plant("TAB3001AA", rubric_brief)
    assert "Item/Criteria" in mark_scheme_text(seq)
    record = read_assignment(seq)
    assert record["mark_scheme"] is True
    assert record["highest_band"] == "80-100"
    assert record["format"] == "report"
    assert record["question"] == "Evaluate how inland rail depots reduce port congestion."
    assert basics_pass_lines(seq)[0].startswith("The mark scheme scores ")

    # Rubric traps do not leak into format or question when the brief has no question label.
    no_question_brief = (
        "Assessment Type                  Individual report\n"
        "\n"
        "The module office keeps this handbook for reference.\n"
        "\n"
        "Criterion   1st (80-100%)   1st (70-79%)   2:1 (60-69%)   2:2 (50-59%)\n"
        "Method      Write an essay comparing metrics. Evaluate how KPIs scale?\n"
    )
    no_q_seq = _plant("TAB3002AA", no_question_brief)
    no_q_record = read_assignment(no_q_seq)
    assert no_q_record["format"] == "report"
    assert no_q_record["question"] is None
    assert no_q_record["mark_scheme"] is True
    assert no_q_record["highest_band"] == "80-100"

    # Non-banded Assessment Criteria section before Task does not swallow Task or skip the rubric.
    split_brief = (
        "Assessment Criteria\n"
        "Criterion   Weight\n"
        "Analysis    60%\n"
        "Evidence    40%\n"
        "\n"
        "Task:\n"
        "Evaluate maritime fuel corridors.\n"
        "\n"
        "Item/Criteria   1st (80-100%)   1st (70-79%)   2:1 (60-69%)   2:2 (50-59%)\n"
        "Analysis        Critical synthesis.\n"
    )
    assert "Evaluate maritime fuel corridors." in _brief_without_scheme(split_brief)
    assert marking_table_span(split_brief).startswith("Item/Criteria")

    # Negative guard: prose opening with Criteria: is not treated as a rubric table.
    prose = "Criteria: students must pass the first draft or fail the module.\n"
    assert marking_table_span(prose) == ""


def test_standalone_tabular_weight_block_and_negative_guards(workspace):
    """Standalone Criterion/Weight tables read percentages; word count and prose stay excluded."""
    weighted_brief = (
        "Assessment Type                  Individual report\n"
        "Word Count                       4,000 words (+/- 10%)\n"
        "\n"
        "Task:\n"
        "Evaluate how coastal carriers decarbonise short-sea routes.\n"
        "\n"
        "Criterion   Weight   Learning Outcome (LO)\n"
        "Fleet baseline and route\n"
        "  emissions profile   30%   LO1\n"
        "Fuel pathway comparison   40%   LO2\n"
        "Implementation roadmap   20%   LO3\n"
        "Presentation and referencing   10%   LO4\n"
        "Total   100%\n"
    )
    seq = _plant("TAB4001AA", weighted_brief)
    assert "Fleet baseline" in _scheme_source(seq)
    assert _scheme_percentages(seq) == [30, 40, 20, 10]
    assert percentage_weights_only(seq) is True
    assert basics_pass_lines(seq)[0] == PERCENTAGE_WEIGHTS
    record = read_assignment(seq)
    assert record["mark_scheme"] is False
    assert record["highest_band"] is None

    # Filed mark-scheme.md overrides the standalone tabular weight block.
    (essay_dir("TAB4001AA") / "mark-scheme.md").write_text(
        "Distinction (70-100): thorough critique.\nPass (50-59): sound.\n",
        encoding="utf-8",
    )
    assert "Distinction" in _scheme_source(seq)
    assert read_assignment(seq)["highest_band"] == "Distinction"

    # Negative guard: Word count +/- 10% alone is never read as a section weight.
    word_only = _plant(
        "TAB4002AA",
        "Assessment Type   Individual report\n"
        "Word count: 4000 words (+/- 10%)\n"
        "Question: How do coastal hubs manage peak demand?\n",
    )
    assert _scheme_percentages(word_only) == []
    assert percentage_weights_only(word_only) is False
    assert basics_pass_lines(word_only)[0] == NO_MARK_SCHEME
    assert read_assignment(word_only)["highest_band"] is None

    # Negative guard: ordinary prose percentages are not read as a standalone weight table.
    prose_pct = _plant(
        "TAB4003AA",
        "Assessment Type   Individual report\n"
        "Question: How do coastal hubs manage peak demand?\n"
        "This module is 30% coursework and 70% examination.\n",
    )
    assert _scheme_percentages(prose_pct) == []
    assert percentage_weights_only(prose_pct) is False
    assert basics_pass_lines(prose_pct)[0] == NO_MARK_SCHEME

    # Negative guard: rows that do not sum to 100% are not captured as a standalone weight block.
    partial_weights = _plant(
        "TAB4004AA",
        "Assessment Type   Individual report\n"
        "Question: How do coastal hubs manage peak demand?\n"
        "Criterion   Weight   Learning Outcome (LO)\n"
        "Analysis    30%      LO1\n"
        "Evidence    30%      LO2\n",
    )
    assert _scheme_percentages(partial_weights) == []
    assert percentage_weights_only(partial_weights) is False
    assert basics_pass_lines(partial_weights)[0] == NO_MARK_SCHEME


def test_combined_pdf_extracted_report_brief_end_to_end(workspace):
    """Combined PDF-extracted report brief resolves format, task, rubric, top band, and word band."""
    combined = (
        "Module Code                      TAB5001AA\n"
        "Assessment Type                  Individual report\n"
        "Word Count                       4,000 words (+/- 10%)\n"
        "\n"
        "Task:\n"
        "\n"
        "Prepare an advisory report for a regional freight operator evaluating\n"
        "how to cut empty container movements across its inland network:\n"
        "\n"
        "• Diagnose current container repositioning imbalances using throughput\n"
        "  and dwell-time indicators.\n"
        "• Evaluate two collaborative scheduling mechanisms and recommend a\n"
        "  phased deployment plan.\n"
        "\n"
        "Criterion\tWeight\tLearning Outcome (LO)\n"
        "Network diagnosis\t35%\tLO1\n"
        "Mechanism evaluation\t40%\tLO2\n"
        "Implementation plan\t25%\tLO3\n"
        "\n"
        "Item/Criteria   1st (80-100%)   1st (70-79%)   2:1 (60-69%)   2:2 (50-59%)   3rd (40-49%)   Fail (0-39%)\n"
        "Diagnosis       Write an essay only if prompted; Evaluate how KPIs scale?\n"
        "Recommendation  Clear trade-offs grounded in operational constraints.\n"
    )
    seq = _plant("TAB5001AA", combined)
    record = read_assignment(seq)
    assert record["format"] == "report"
    assert record["mark_scheme"] is True
    assert record["highest_band"] == "80-100"
    assert record["word_band"]["limit"] == 4000
    assert record["question"] is not None
    assert "Prepare an advisory report for a regional freight operator" in record["question"]
    assert "Diagnose current container repositioning imbalances" in record["question"]
    assert "phased deployment plan." in record["question"]
    assert "Network diagnosis" not in record["question"]
    assert "Item/Criteria" not in record["question"]
