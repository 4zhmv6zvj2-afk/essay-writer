"""The Confirm fallback and student-facing reply copy.

A host that cannot show a tappable card still has a path: a typed yes, ok, or
Confirm saves the waiting card when no card fields are supplied. Student copy
does not carry model directives ("do not...", "never...") and refuses with a
plain next action.
"""

from helpers import open_sequence

from essay_writer.server import INSTRUCTIONS
from essay_writer.specialists.grok_bot import (
    STAGE9_OWN_WORDS,
    missing_confirm_next,
    saved_next,
)
from essay_writer.stages.stage_run import essay_stage
from essay_writer.stages.stage_state import load_pointer
from essay_writer.stages.writing_basics import STAGE_ORDER
from essay_writer.workspace.confirm import phase_refusal

LOOK = "The task is a short report."


def _assert_student_copy(value: str) -> None:
    lowered = value.casefold()
    for directive in ("do not", "never", "show the card", "pick the next stage"):
        assert directive not in lowered, (directive, value)
    for jargon in ("basics pass", "stage file", "tracking note"):
        assert jargon not in lowered, (jargon, value)


def test_saved_next_is_student_copy():
    for stage in STAGE_ORDER:
        text = saved_next(stage, "Stage title")
        _assert_student_copy(text)
        assert "Stage title" in text
        assert "The Confirm card for that stage is in this reply." not in text
        assert text.startswith("Start Stage title") or text.index("Start Stage title") > 0
    assert saved_next("10", "Finish the Word file").startswith(STAGE9_OWN_WORDS)


def test_missing_confirm_next_names_the_typed_fallback():
    text = missing_confirm_next("2", "Establish a thesis")
    _assert_student_copy(text)
    assert text == (
        "Open the Confirm card for Establish a thesis in this chat. "
        "If you cannot use the card, type yes to save that step."
    )
    assert "Confirm card" in text
    assert "type yes to save that step" in text.casefold()


def test_confirm_phase_refusal_is_plain():
    refused = phase_refusal(None)
    assert refused["ok"] is False
    assert "do not" not in refused["reason"].casefold()
    assert "silently" not in refused["reason"].casefold()
    assert "has not been shown yet" in refused["reason"].casefold()
    assert "show this" not in refused["reason"].casefold()


def test_server_instructions_offer_the_typed_fallback():
    """essay-u1-d2: a typed yes does not remove a module, and the stage paragraph does not repeat the typed-yes sentence.

    The server-instructions snapshot matches this briefing.
    """
    from pathlib import Path

    briefing = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "essay_writer"
        / "prompts"
        / "chat"
        / "briefing.md"
    ).read_text(encoding="utf-8")
    delete = next(
        line for line in briefing.splitlines() if line.startswith("Call essay_project_delete")
    )
    stage = next(
        line
        for line in briefing.splitlines()
        if line.startswith("essay_stage and essay_project_delete")
    )
    assert "A typed yes does not remove anything." in delete
    assert "Not yet does not remove anything." in delete
    assert "a typed ok, yes, or confirm saves" not in delete.casefold()
    assert (
        "If the card cannot be used, a typed ok, yes, or confirm saves that waiting step."
        not in stage
    )
    assert (
        "A typed reply does not save a stage unless it is a yes, ok, or Confirm on a waiting card."
        not in stage
    )
    assert "Not yet does not save." in stage
    assert "Stage 5 stores on the draft" in stage
    assert "cardAction save and previewFingerprint from that card" in stage
    assert "If the stage is in saved, or current is a later stage, do not show that card." in stage
    import json

    snapshot = json.loads(
        (Path(__file__).resolve().parents[1] / "tests" / "snapshots" / "prompts.json").read_text(
            encoding="utf-8"
        )
    )
    assert snapshot["instructions"] == INSTRUCTIONS
    assert "A typed yes does not remove anything." in snapshot["instructions"]
    assert "a typed ok, yes, or confirm saves that waiting step" not in INSTRUCTIONS
    assert "A typed ok, yes, or confirm is not a pick" not in INSTRUCTIONS


def test_typed_ok_saves_a_waiting_card(workspace):
    seq = open_sequence()
    draft = essay_stage(seq, "1", "preview", LOOK)
    assert draft["stored"] is False
    spoken = essay_stage(seq, "1", "save", "ok")
    assert spoken["ok"] is True, spoken
    assert spoken["stored"] is True
    assert load_pointer(seq)["saved"] == ["1"]
    assert load_pointer(seq)["current"] == "2"


def test_typed_fallback_does_not_override_a_supplied_card_field(workspace):
    seq = open_sequence()
    draft = essay_stage(seq, "1", "preview", LOOK)
    refused = essay_stage(
        seq, "1", "save", "yes", cardAction="not_yet", previewFingerprint=draft["digest"]
    )
    assert refused["ok"] is False
    assert load_pointer(seq)["saved"] == []
