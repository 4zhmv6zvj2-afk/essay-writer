"""Direct unit tests for pure tabular weight-table parsing in brief.weight_tables."""

from __future__ import annotations

import pytest

from essay_writer.brief import assignment_gate, weight_tables
from essay_writer.brief.weight_tables import (
    BAND_RANGE,
    FIELD_LINE,
    POINTS_RE,
    is_weight_table_header,
    opens_weights,
    tabular_weights_block,
)


def test_assignment_gate_reexports_weight_table_symbols() -> None:
    """Existing assignment_gate paths point at the extracted leaf definitions."""
    assert assignment_gate.BAND_RANGE is BAND_RANGE
    assert assignment_gate._FIELD_LINE is FIELD_LINE
    assert assignment_gate._POINTS_RE is POINTS_RE
    assert assignment_gate._is_weight_table_header is is_weight_table_header
    assert assignment_gate._opens_weights is opens_weights
    assert assignment_gate._tabular_weights_block is tabular_weights_block


@pytest.mark.parametrize(
    "line",
    [
        "| Section | Weight |",
        "Criterion\tMarks\tLO",
        "Component   Weighting   Notes",
        "Assessment Area   Percentage",
        "Element | Points",
        "Task | % | Description",
    ],
)
def test_is_weight_table_header_accepts_valid_headers(line: str) -> None:
    assert is_weight_table_header(line) is True


@pytest.mark.parametrize(
    "line",
    [
        "",
        "   ",
        "Criterion",
        "The section weight",
        "This criterion carries marks",
        "Section | Weight | 20%",
        "Criterion | Weight | 70-100",
        "Criterion | 1st | 2:1 | 2:2 | Fail",
        "Section | Distinction | Merit | Pass",
        "Area | Weight | C | D | E | F | G",
        "Overview of schedule | Weight",
        "Criterion | Word word word word word word word",
        "Topic | LO1 | Notes",
    ],
)
def test_is_weight_table_header_rejects_non_headers(line: str) -> None:
    assert is_weight_table_header(line) is False


def test_tabular_weights_block_extracts_percentage_table_and_skips_total_and_rule() -> None:
    brief = (
        "Introduction\n"
        "| Section | Weight |\n"
        "| --- | --- |\n"
        "| Analysis | (40%) |\n"
        "| Evaluation | 60% |\n"
        "| Total Weight | 100% |\n"
        "Closing note.\n"
    )
    extracted = tabular_weights_block(brief)
    assert extracted == "| Section | Weight |\n| Analysis | (40%) |\n| Evaluation | 60% |"
    assert tabular_weights_block(brief, unit_filter="%") == extracted
    assert tabular_weights_block(brief, unit_filter="pts") == ""


def test_tabular_weights_block_rejects_percentage_table_not_summing_to_100() -> None:
    brief = "Section   Weight\nPart A    40%\nPart B    50%\n"
    assert tabular_weights_block(brief) == ""


def test_tabular_weights_block_extracts_points_table_with_bare_numbers() -> None:
    brief = (
        "Criterion   Points   Notes\n"
        "Framing     15       Clear scope\n"
        "Evidence    25       Peer-reviewed\n"
        "Total       40\n"
    )
    extracted = tabular_weights_block(brief)
    assert extracted == (
        "Criterion   Points   Notes\n"
        "Framing     15       Clear scope\n"
        "Evidence    25       Peer-reviewed"
    )
    assert tabular_weights_block(brief, unit_filter="pts") == extracted
    assert tabular_weights_block(brief, unit_filter="%") == ""


def test_tabular_weights_block_disables_bare_numbers_when_header_includes_percent() -> None:
    brief = "Criterion   Points   %\nFraming     15       Clear\nEvidence    25       Clear\n"
    assert tabular_weights_block(brief) == ""


def test_tabular_weights_block_supports_explicit_points_and_tail_percent_in_label() -> None:
    pts_brief = (
        "Criterion | Weight | Notes\nFraming | (10 pts) | Intro\nAnalysis | 20 marks | Body\n"
    )
    assert tabular_weights_block(pts_brief, unit_filter="pts") == (
        "Criterion | Weight | Notes\nFraming | (10 pts) | Intro\nAnalysis | 20 marks | Body"
    )

    tail_pct_brief = "Section | Weight\nLiterature review 40% | LO1\nCritical synthesis 60% | LO2\n"
    assert tabular_weights_block(tail_pct_brief, unit_filter="%") == (
        "Section | Weight\nLiterature review 40% | LO1\nCritical synthesis 60% | LO2"
    )


def test_tabular_weights_block_joins_single_wrapped_line_and_stops_on_guards() -> None:
    wrapped = (
        "Criterion   Weight\n\nDepth of empirical\nevaluation   60%\nStructure and clarity   40%\n"
    )
    assert tabular_weights_block(wrapped) == (
        "Criterion   Weight\nDepth of empirical evaluation   60%\nStructure and clarity   40%"
    )

    # Blank line between valid weight rows is tolerated; blank line before a non-row stops scan.
    blank_gap = "Criterion   Weight\nAnalysis   60%\n\nSynthesis   40%\n"
    assert tabular_weights_block(blank_gap) == "Criterion   Weight\nAnalysis   60%\nSynthesis   40%"
    blank_non_row = "Criterion   Weight\nAnalysis   60%\n\nContinued note\nSynthesis   40%\n"
    assert tabular_weights_block(blank_non_row) == ""

    # Field line, heading, prose with %, and band range stop scanning.
    for stopper in (
        "Word count: 2000 words",
        "# Next section",
        "Penalties apply at 10% per day",
        "Pass band 40-49",
    ):
        brief = f"Criterion   Weight\nAnalysis   60%\n{stopper}\nSynthesis   40%\n"
        assert tabular_weights_block(brief) == "", stopper

    # Two consecutive pending lines stop the table.
    double_pending = (
        "Criterion   Weight\nAnalysis   60%\nFirst stray line\nSecond stray line\nSynthesis   40%\n"
    )
    assert tabular_weights_block(double_pending) == ""


def test_tabular_weights_block_falls_through_after_invalid_table() -> None:
    brief = (
        "Criterion   Weight\nIncomplete   30%\n\nSection   Weight\nPart A    45%\nPart B    55%\n"
    )
    assert tabular_weights_block(brief) == "Section   Weight\nPart A    45%\nPart B    55%"


def test_tabular_weights_block_edge_and_refusal_cases() -> None:
    assert tabular_weights_block("") == ""
    assert tabular_weights_block("No weight table here.\n") == ""
    # Single data row is not a table.
    assert tabular_weights_block("Section | Weight\nAll | 100%\n") == ""
    # Mixed units are refused.
    assert tabular_weights_block("Criterion | Weight\nPart A | 50%\nPart B | 10 pts\n") == ""
    # Band-range rows are skipped/refused.
    assert tabular_weights_block("Criterion | Weight\n70-100% | 50%\n60-69% | 50%\n") == ""
    # Out-of-range percentage or zero points refused.
    assert tabular_weights_block("Criterion | Weight\nPart A | 120%\nPart B | 20%\n") == ""
    assert tabular_weights_block("Criterion | Points\nPart A | 0\nPart B | 10\n") == ""
    # Plain single-column rows inside a headed table work.
    plain_rows = "Section   Weight\nIntroduction 25%\nConclusion 75%\n"
    assert tabular_weights_block(plain_rows) == (
        "Section   Weight\nIntroduction 25%\nConclusion 75%"
    )
    # Pending line followed by blank line stops scan.
    pending_blank = "Criterion   Weight\nAnalysis   60%\nDangling line\n\nSynthesis   40%\n"
    assert tabular_weights_block(pending_blank) == ""
    # Note: module exposes pure compiled regexes.
    assert weight_tables.BAND_RANGE.search("70-100%") is not None
    assert weight_tables.POINTS_RE.findall("20 pts and 15 marks") == ["20", "15"]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("| Section | Weight |", True),
        ("Criterion   Weight", True),
        ("Drivers 20%", True),
        ("- Methods: 15 pts", True),
        ("Section Weight", True),
        ("This section is worth 20%", False),
        ("The analysis carries 30%", False),
        ("Word count: 2,000 words (+/- 10%)", False),
        ("One two three four five six seven eight nine 10%", False),
        ("", False),
        ("Random prose sentence.", False),
    ],
)
def test_opens_weights(line: str, expected: bool) -> None:
    assert opens_weights(line) is expected
