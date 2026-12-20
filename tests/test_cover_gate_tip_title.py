"""Cover title must be the brief assessment title, never a gate or genre tip.

AC1: Gate tip phrasing (how to score, 70+, mark-scheme opener) is not the cover title.
AC2: RPT5001AA-style diary cover prints the brief assignment title when the pack carries a tip.
"""

from helpers import pack

from essay_writer.brief.assignment_gate import (
    cover_field_rows,
    cover_lines_from_field_rows,
)
from essay_writer.brief.cover_spec import assignment_on_cover, gate_tip_cover_title

MODULE = "RPT5001AA"
SEQ = f"{MODULE}-1"
ASSIGNMENT = "Individual reflective diary"
BRIEF = f"""
Assignment title: {ASSIGNMENT}

Module title: The Challenge Module
Module code: {MODULE}

Title page
It should specify the module title, the module code, the assignment title, and student registration numbers.
DO NOT include your name.

# Marking criteria/feedback form

| Criterion | 0-39 | 70+ |
| --- | --- | --- |
| Structure | thin | clear |
"""

_GATE_TIPS = (
    "How to score high: 70+.",
    "How to score high 70+",
    "The mark scheme scores 70+.",
    "No mark scheme is on this module.",
    "70+",
)


def test_gate_tip_phrases_are_not_cover_assignment_titles():
    """AC1. Gate and genre tip lines are rejected for the cover assignment title."""
    for tip in _GATE_TIPS:
        assert gate_tip_cover_title(tip) is True
        assert (
            assignment_on_cover({"title": tip, "assessment": tip}, {"title": tip}, BRIEF)
            == ASSIGNMENT
        )


def test_diary_cover_uses_brief_title_when_pack_carries_gate_tip(workspace, monkeypatch):
    """AC2. Diary cover prints the brief assignment title when pack/report hold a gate tip."""
    saved = {
        "essay_id": SEQ,
        "title": "How to score high: 70+.",
        "assessment": "Draft",
        "referencing": "harvard",
        "module_title": "The Challenge Module",
        "conclusion": "noted",
        "sections": pack(SEQ)["sections"],
    }
    report = {"title": "How to score high: 70+.", "word_count": {"counted": 42}}
    monkeypatch.setattr(
        "essay_writer.brief.brief_io.module_brief_text",
        lambda _essay_id: BRIEF,
    )
    rows = cover_field_rows(SEQ, saved, report, essay=False)
    lines = cover_lines_from_field_rows(SEQ, saved, rows)
    assert ASSIGNMENT in lines
    assert not any(gate_tip_cover_title(line) for line in lines)
    assert lines.count(ASSIGNMENT) == 1
    diary = cover_lines_from_field_rows(
        SEQ, saved, cover_field_rows(SEQ, saved, report, essay=False)
    )
    assert ASSIGNMENT in diary
    assert not any(gate_tip_cover_title(line) for line in diary)
