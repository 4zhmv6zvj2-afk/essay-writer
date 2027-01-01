"""Scheme-file-only title-page asks become asked cover labels (AC5)."""

from helpers import open_sequence

from essay_writer.brief.assignment_gate import assignment_requirements
from essay_writer.brief.cover_spec import title_page_spec
from essay_writer.word.render_ooxml import render_cover_lines
from essay_writer.workspace.paths import essay_dir

MODULE = "RPT5001AA"
ADDRESS = "12 Quay Road"

SCHEME_ONLY_TITLE_PAGE = """
Assignment title: Individual reflective diary

Module title: Practice module
Module code: RPT5001AA

Assignment task: Write four entries.

# Marking criteria/feedback form

| Criterion | 0-39 | 70+ |
| --- | --- | --- |
| Title page | thin | student address |
"""


def _write(text: str) -> None:
    folder = essay_dir(MODULE)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(text, encoding="utf-8")


def test_ac5_scheme_only_title_page_ask_is_asked_cover_row(workspace):
    """AC5. A title-page field named only in the marking table is recorded and rendered."""
    _write(SCHEME_ONLY_TITLE_PAGE)
    seq = open_sequence(MODULE)
    spec = title_page_spec(SCHEME_ONLY_TITLE_PAGE)
    assert spec["labels"] == ["Student address"]

    req = dict(assignment_requirements(seq))
    assert req["title_page"]["labels"] == ["Student address"]
    req["title_page_fields"] = {"Student address": ADDRESS}
    lines = render_cover_lines(
        "Individual reflective diary",
        [{"heading": "One decision", "paragraphs": ["A decision with theory."]}],
        req,
        120,
    )
    assert ADDRESS in lines
