"""Focused unit tests for surviving shared helpers: draft_length, roll_forward, basics_opening."""

from __future__ import annotations

import json
from pathlib import Path

from helpers import ESSAY, open_sequence

from essay_writer.brief import basics_opening
from essay_writer.word.draft_length import (
    MODEL_LINE,
    fit_critical_reviews,
    student_review_text,
    trim_model_line,
)
from essay_writer.workspace import roll_forward
from essay_writer.workspace.paths import essay_dir


def test_draft_length_trim_split_reopen_and_student_review_text() -> None:
    """fit_critical_reviews trims, splits, and reopens cleanly without silent truncation."""
    assert fit_critical_reviews(None, budget=100)["pending"] is True
    assert fit_critical_reviews([], budget=100)["action"] == "fit"
    assert fit_critical_reviews([{"paper_id": "a", "markdown": "ok"}], budget=0)["ok"] is False
    assert fit_critical_reviews("not-a-list", budget=100)["ok"] is False
    assert fit_critical_reviews([{"paper_id": "", "markdown": "ok"}], budget=100)["ok"] is False
    assert (
        fit_critical_reviews(
            [{"paper_id": "a", "markdown": "x"}, {"paper_id": "a", "markdown": "y"}],
            budget=100,
        )["ok"]
        is False
    )

    short = [{"paper_id": "a", "markdown": "Smith (2020) says the strait is narrow.\n"}]
    fitted = fit_critical_reviews(short, budget=256_000)
    assert fitted["action"] == "fit"
    assert fitted["clear"] is True
    assert fitted["exhausted"] is False
    assert fitted["silent_truncation"] is False

    body = "The gathered note says the corridor is narrow."
    padded = f"{MODEL_LINE}\nCritical note:\n{body}\n"
    cleaned, dropped = trim_model_line(padded)
    assert dropped == 1
    assert MODEL_LINE not in cleaned
    assert student_review_text(padded) == f"{body}\n"
    assert student_review_text("") == ""

    trimmed = fit_critical_reviews(
        [{"paper_id": "a", "markdown": f"{MODEL_LINE}\n{body}\n"}],
        budget=len(body) + 1,
    )
    assert trimmed["action"] == "trim"
    assert trimmed["clear"] is True
    assert trimmed["continue_revise"] is True
    assert trimmed["batches"][0]["working"]["a"].strip() == body

    one = "A" * 60
    two = "B" * 60
    split = fit_critical_reviews(
        [{"paper_id": "a", "markdown": one}, {"paper_id": "b", "markdown": two}],
        budget=80,
    )
    assert split["action"] == "split"
    assert [batch["paper_ids"] for batch in split["batches"]] == [["a"], ["b"]]

    huge = "HEAD " + ("x" * 80) + " EXACT PASSAGE HERE " + ("y" * 80)
    opened = fit_critical_reviews(
        [{"paper_id": "a", "markdown": huge}],
        reopens=[{"paper_id": "a", "gap": "missing limit", "passage": "EXACT PASSAGE HERE"}],
        budget=len("EXACT PASSAGE HERE"),
    )
    assert opened["action"] == "reopen"
    assert opened["clear"] is True
    assert opened["batches"][0]["working"]["a"] == "EXACT PASSAGE HERE"

    invented = fit_critical_reviews(
        [{"paper_id": "a", "markdown": huge}],
        reopens=[
            {"paper_id": "a", "gap": "missing", "passage": ""},
            {"paper_id": "a", "gap": "missing", "passage": "A sentence not in markdown."},
        ],
        budget=40,
    )
    assert invented["exhausted"] is True
    assert invented["invent_forbid"] == "refuse"
    assert "A sentence not in markdown." not in json.dumps(invented["batches"])

    bad_reopen_type = fit_critical_reviews(
        [{"paper_id": "a", "markdown": huge}],
        reopens="not-a-list",
        budget=40,
    )
    assert bad_reopen_type["exhausted"] is True

    stopped = fit_critical_reviews([{"paper_id": "a", "markdown": huge}], budget=40)
    assert stopped["exhausted"] is True
    assert "cut off in silence" in str(stopped["tip"])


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
    roll_forward.save_roll_record(seq, {"papers": [kept_paper, dropped_paper]})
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


def test_basics_opening_reads_seeds_and_blocks_missing_lines(workspace: Path) -> None:
    """basics_opening reads assignment once, seeds missing lines, and blocks missing opening."""
    del workspace
    folder = essay_dir(ESSAY)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(
        "Genre: report\nQuestion: How do maritime corridors manage congestion?\n",
        encoding="utf-8",
    )
    seq = open_sequence()
    opening = basics_opening.read_basics_opening(seq)
    assert opening.active is True
    assert any("report" in line.casefold() for line in opening.lines)
    assert basics_opening.basics_pass_lines(seq) == opening.lines
    assert basics_opening.standard_opening(seq)

    text, seeded, seen = basics_opening.maybe_seed_basics_on_draft(
        seq, "1", "preview", "Initial draft note.", minting=False
    )
    assert seeded is True and seen is not None
    assert "\n".join(opening.lines) in text
    assert basics_opening.basics_pass_block(seq, "Missing opening.") is not None
    assert basics_opening.basics_pass_block(seq, text) is None
