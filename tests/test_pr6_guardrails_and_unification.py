"""Regression tests for PR 6 constant unification, locator normalization, and boundary fixes."""

from __future__ import annotations

from pathlib import Path

from essay_writer.brief import assignment_gate, brief_io
from essay_writer.citations import annotation_prose, textutil
from essay_writer.model_contract import SEARCH_OPERATOR_RE
from essay_writer.research import min_sources, sources
from essay_writer.word import render
from essay_writer.workspace import known_paths, paths, setup_store


def test_percent_regex_rejects_overlong_digit_prefix() -> None:
    """Shared PERCENT_RE refuses matching the trailing 250% inside '1250%' while matching '50%' and '100%'."""
    assert brief_io.PERCENT_RE is assignment_gate.PERCENT_RE
    assert brief_io.PERCENT_RE.findall("1250%") == []
    assert brief_io.PERCENT_RE.findall("1050%") == []
    assert brief_io.PERCENT_RE.findall("50% and 100%") == ["50", "100"]


def test_unified_constants_and_helpers_share_single_owners() -> None:
    """Unified constants/validators point to one canonical definition with zero dead shadows."""
    assert min_sources.SEARCH_OPERATOR_RE is SEARCH_OPERATOR_RE
    assert "_OPERATOR" not in min_sources.__dict__
    assert min_sources.accept_smaller_questions(
        "How do ports manage congestion?",
        ["port congestion site:edu", "shipping AND logistics", "port throughput delays"],
    ) == ["port throughput delays", "How do ports manage congestion?"]

    assert annotation_prose.WORD is textutil.WORD
    assert "_WORD" not in annotation_prose.__dict__

    assert known_paths.is_roam_root is paths.is_roam_root
    assert not hasattr(setup_store, "_is_roam_root")
    assert paths.is_roam_root(Path.home()) is True
    assert paths.is_roam_root(Path("/")) is True

    assert sources.ET_AL_TAIL.search("Smith et al.") is not None
    assert sources.issued_count(3) == 3
    assert sources.issued_count(-1) == 0
    assert sources.issued_count(True) == 0

    headers, rows, err = render.validate_table_grid(["A", "B"], [["1", "2"]], table_index=0)
    assert (headers, rows, err) == (["A", "B"], [["1", "2"]], None)
    _h, _r, mismatch_err = render.validate_table_grid(["A", "B"], [["1"]], table_index=0)
    assert mismatch_err is not None and "expected 2" in mismatch_err
