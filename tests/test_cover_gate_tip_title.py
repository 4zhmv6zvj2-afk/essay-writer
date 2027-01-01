"""Cover title must be the brief assessment title, never a gate or genre tip.

AC1: Gate tip phrasing (how to score, 70+, mark-scheme opener) is not the cover title.
AC2: RPT5001AA-style diary cover prints the brief assignment title when the pack carries a tip.
"""

from helpers import pack

from essay_writer.brief.cover_spec import (
    brief_title_line,
    cover_stored_title,
    gate_tip_cover_title,
    title_page_spec,
)
from essay_writer.word.render_ooxml import render_cover_lines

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
        assert cover_stored_title(tip) == ""
    assert brief_title_line(BRIEF) == ASSIGNMENT


def test_diary_cover_uses_brief_title_when_pack_carries_gate_tip():
    """AC2. Diary cover prints the brief assignment title when the title holds a gate tip."""
    sections = [
        {"heading": sec["heading"], "paragraphs": [sec["body"]]} for sec in pack(SEQ)["sections"]
    ]
    req = {
        "assignment_title": brief_title_line(BRIEF),
        "module": MODULE,
        "module_title": "The Challenge Module",
        "title_page": title_page_spec(BRIEF),
    }
    lines = render_cover_lines("How to score high: 70+.", sections, req, 42)
    assert ASSIGNMENT in lines
    assert not any(gate_tip_cover_title(line) for line in lines)
    assert lines.count(ASSIGNMENT) == 1
