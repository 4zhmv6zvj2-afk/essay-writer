"""Cover-label crumbs: mark-scheme band words are not title-page fields.

AC1: Consistent and clear / exact / sound-class crumbs are not kept cover labels.
AC2: PBS-style diary with polluted stored labels scrubs band crumbs cleanly.
AC3: A real brief field (Student address) stays required and prints when supplied.

: assignment_requirements and cover_label_kept are shared; Grok Bot and
Grok Build delegate to assignment_gate.assignment_requirements.
"""

from helpers import open_sequence

from essay_writer.brief.assignment_gate import (
    assignment_requirements,
    read_assignment,
)
from essay_writer.brief.cover_spec import (
    cover_label_kept,
    scrub_title_page_labels,
    title_page_spec,
)
from essay_writer.word.render_ooxml import render_cover_lines
from essay_writer.workspace.paths import essay_dir

MODULE = "RPT5001AA"
NUMBER = "445566"
ASSIGNMENT = "Individual reflective diary on sustainability in business practice"
MODULE_TITLE = "The Challenge Module"

BRIEF = f"""
Assignment title: {ASSIGNMENT}

Module title: {MODULE_TITLE}
Module code: {MODULE}

Assignment task: Write four entries.

Title page
It should specify the module title, the module code, the assignment title, student registration numbers, the word count, and the student address.
DO NOT include your name.
Consistent

# Marking criteria/feedback form

| Criterion | 0-39 | 70+ |
| --- | --- | --- |
| Title page | thin | Consistent |
| Structure | clear | sound |
"""


def _write(text: str) -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def test_cover_prints_asked_custom_label_not_band_crumbs(workspace):
    """AC1. Student address is kept as a title-page label; Consistent band crumbs stay off."""
    _write(BRIEF)
    seq = open_sequence(MODULE)
    req = dict(assignment_requirements(seq))
    assert req["title_page"]["labels"] == ["Student address"]
    req["title_page_fields"] = {"Student address": "12 Quay Road", "Consistent": "Band crumb"}
    lines = render_cover_lines(
        "Individual reflective diary",
        [{"heading": "One decision", "paragraphs": ["A decision with theory."]}],
        req,
        120,
    )
    assert "12 Quay Road" in lines
    assert all("consistent" not in line.casefold() for line in lines)
    assert all("band crumb" not in line.casefold() for line in lines)


def test_band_crumbs_are_not_kept_cover_labels():
    """AC1. Mark-scheme band words are crumbs, not cover fields."""
    for crumb in ("Consistent", "clear", "exact", "sound"):
        assert cover_label_kept(crumb) is False
    assert cover_label_kept("Student address") is True
    assert title_page_spec(BRIEF)["labels"] == ["Student address"]


def test_polluted_assignment_labels_scrub_on_read(workspace):
    """AC2. Stored Consistent/clear/exact/sound crumbs scrub out while Student address stays."""
    _write(BRIEF)
    seq = open_sequence(MODULE)
    record = read_assignment(seq)
    page = dict(record["title_page"])
    page["labels"] = list(page.get("labels") or []) + [
        "Consistent",
        "clear",
        "exact",
        "sound",
    ]
    scrubbed = scrub_title_page_labels(page, BRIEF)
    lowered = [item.casefold() for item in scrubbed["labels"]]
    assert "consistent" not in lowered
    assert "clear" not in lowered
    assert "exact" not in lowered
    assert "sound" not in lowered
    assert scrubbed["labels"] == ["Student address"]


def test_ac3_real_cover_field_still_required_when_empty(workspace):
    """AC3. Student address stays on title_page labels and renders once a value is supplied."""
    _write(BRIEF)
    seq = open_sequence(MODULE)
    req = dict(assignment_requirements(seq))
    req["registration_number"] = NUMBER
    assert req["title_page"]["labels"] == ["Student address"]
    empty_lines = render_cover_lines(
        "Individual reflective diary",
        [{"heading": "One decision", "paragraphs": ["A decision with theory."]}],
        req,
        120,
    )
    assert f"Registration number: {NUMBER}" in empty_lines
    assert "12 Quay Road" not in empty_lines

    filled = dict(req)
    filled["title_page_fields"] = {"Student address": "12 Quay Road"}
    filled_lines = render_cover_lines(
        "Individual reflective diary",
        [{"heading": "One decision", "paragraphs": ["A decision with theory."]}],
        filled,
        120,
    )
    assert "12 Quay Road" in filled_lines


def test_build_and_cursor_share_scrubbed_assignment_requirements(workspace):
    """: both shells read the same scrubbed assignment record."""
    _write(BRIEF)
    seq = open_sequence(MODULE)
    shared = read_assignment(seq)
    assert shared["title_page"]["labels"] == ["Student address"]
    assert shared["title_page"] == assignment_requirements(seq)["title_page"]
