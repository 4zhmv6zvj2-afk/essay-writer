"""Focused unit tests for surviving shared helpers: draft_length and roll_forward."""

from __future__ import annotations

from pathlib import Path

from helpers import open_sequence

from essay_writer.word.draft_length import (
    MODEL_LINE,
    student_review_text,
    trim_model_line,
)
from essay_writer.workspace import roll_forward
from essay_writer.workspace.durable import write_json
from essay_writer.workspace.paths import work_dir


def test_draft_length_trim_and_student_review_text() -> None:
    """trim_model_line and student_review_text strip model/marker lines cleanly."""
    body = "The gathered note says the corridor is narrow."
    padded = f"{MODEL_LINE}\nCritical note:\n{body}\n"
    cleaned, dropped = trim_model_line(padded)
    assert dropped == 1
    assert MODEL_LINE not in cleaned
    assert student_review_text(padded) == f"{body}\n"
    assert student_review_text("") == ""


def test_roll_forward_persistence_and_keeper_filtering(workspace: Path) -> None:
    """roll_forward persists records atomically and filters kept papers from search/download cards."""
    del workspace
    seq = open_sequence()
    assert roll_forward.load_roll_record(seq) is None
    assert roll_forward.keepers(seq) == []
    assert roll_forward.valid_roll_record({}) is False
    assert roll_forward.valid_roll_record({"papers": "bad"}) is False
    assert roll_forward.valid_roll_record({"inherited_locks": True}) is True

    kept_paper = {
        "doi": "10.1000/kept-1",
        "title": "Maritime corridor throughput",
        "oa_url": "https://example.org/kept.pdf",
        "choice": "keep",
    }
    dropped_paper = {
        "doi": "10.1000/drop-1",
        "title": "Dropped study",
        "choice": "drop",
    }
    write_json(
        roll_forward.roll_record_path(work_dir(seq)),
        {"papers": [kept_paper, dropped_paper]},
        mkdir=True,
    )
    loaded = roll_forward.load_roll_record(seq)
    assert loaded is not None and len(loaded["papers"]) == 2
    assert len(roll_forward.keepers(seq)) == 1
    assert roll_forward.as_source(kept_paper)["url"] == "https://example.org/kept.pdf"

    other_row = {"doi": "10.1000/new-1", "title": "Fresh study"}
    assert roll_forward.without_keepers(seq, None) == []
    assert roll_forward.without_keepers(seq, [kept_paper, other_row]) == [other_row]

    card = {
        "openalex": {"hits": [{"doi": "10.1000/kept-1"}, {"doi": "10.1000/new-1"}]},
        "consensus": {"hits": [{"doi": "10.1000/kept-1"}]},
        "unpaywall": [{"doi": "10.1000/kept-1"}, {"doi": "10.1000/new-1"}],
    }
    filtered = roll_forward.omit_keepers_from_card(seq, card)
    assert filtered["openalex"]["hits"] == [{"doi": "10.1000/new-1"}]
    assert filtered["consensus"]["hits"] == []
    assert filtered["unpaywall"] == [{"doi": "10.1000/new-1"}]
