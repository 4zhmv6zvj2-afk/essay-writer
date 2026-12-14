"""Regression tests for PR 6 constant unification, locator normalization, and boundary fixes."""

from __future__ import annotations

from pathlib import Path

import pytest

from essay_writer.brief import assignment_gate, brief_io, mark_scheme_fit
from essay_writer.citations import annotation_prose, textutil
from essay_writer.model_contract import SEARCH_OPERATOR_RE
from essay_writer.research import min_sources, sources
from essay_writer.word import draft_record, saved_draft, validate, word
from essay_writer.workspace import known_paths, paths, setup_store


def test_short_id_source_map_normalizes_windows_separators_and_case() -> None:
    """word/validate.py matches saved short IDs across backslash and case variants consistently."""
    entries = [
        {
            "short_id": "S1",
            "source_id": "",
            "locator": r"uploads\MOD1004AA\Paper_One.PDF",
            "author": "Alpha, A.",
            "year": "2023",
            "title": "Shipping corridors",
        }
    ]
    pack_sources = [
        {
            "id": "src-1",
            "locator": "uploads/mod1004aa/paper_one.pdf",
            "author": "Alpha, A.",
            "year": "2023",
            "title": "Shipping corridors",
        }
    ]
    mapped = validate._short_id_source_map(
        "MOD1004AA-1",
        pack_sources,
        preloaded_entries=entries,
    )
    assert mapped == {"S1": pack_sources[0]}


def test_mark_scheme_fit_percent_regex_rejects_overlong_digit_prefix() -> None:
    """Shared PERCENT_RE refuses matching the trailing 250% inside '1250%' while matching '50%' and '100%'."""
    assert brief_io.PERCENT_RE is mark_scheme_fit.PERCENT_RE
    assert brief_io.PERCENT_RE is assignment_gate.PERCENT_RE

    assert brief_io.PERCENT_RE.findall("1250%") == []
    assert brief_io.PERCENT_RE.findall("1050%") == []
    assert brief_io.PERCENT_RE.findall("50% and 100%") == ["50", "100"]

    brief_with_1050 = (
        "| Section | Weight |\n"
        "| --- | --- |\n"
        "| Overview | 1050% |\n"
        "| Appendix | 1250% |\n"
        "| Analysis | 60% |\n"
        "| Conclusion | 40% |\n"
    )
    rows = mark_scheme_fit.weighted_sections(brief_with_1050)
    names_and_weights = [(row["name"], row["weight"]) for row in rows]
    assert ("Overview", 50) not in names_and_weights
    assert ("Appendix", 250) not in names_and_weights
    assert ("Analysis", 60) in names_and_weights
    assert ("Conclusion", 40) in names_and_weights


def test_unified_constants_and_helpers_share_single_owners() -> None:
    """Unified constants/validators point to one canonical definition with zero dead shadows."""
    # Search-operator regex shared between model_contract and research.min_sources
    assert min_sources.SEARCH_OPERATOR_RE is SEARCH_OPERATOR_RE
    assert "_OPERATOR" not in min_sources.__dict__
    assert min_sources.accept_smaller_questions(
        "How do ports manage congestion?",
        ["port congestion site:edu", "shipping AND logistics", "port throughput delays"],
    ) == ["port throughput delays", "How do ports manage congestion?"]

    # WORD regex shared from citations.textutil
    assert draft_record.WORD is textutil.WORD
    assert annotation_prose.WORD is textutil.WORD
    assert "_WORD" not in draft_record.__dict__
    assert "_WORD" not in annotation_prose.__dict__

    # Reference headings shared from citations.textutil
    assert saved_draft.REFERENCE_HEADINGS is textutil.REFERENCE_HEADINGS

    # Roam-root helper shared from workspace.paths
    assert known_paths.is_roam_root is paths.is_roam_root
    assert not hasattr(setup_store, "_is_roam_root")
    assert paths.is_roam_root(Path.home()) is True
    assert paths.is_roam_root(Path("/")) is True

    # Public sources.py symbols replace cross-module private imports
    assert sources.ET_AL_TAIL.search("Smith et al.") is not None
    assert sources.issued_count(3) == 3
    assert sources.issued_count(-1) == 0
    assert sources.issued_count(True) == 0

    # Table grid validation shared between word.validate and word.word
    headers, rows, err = validate.validate_table_grid(["A", "B"], [["1", "2"]], table_index=0)
    assert (headers, rows, err) == (["A", "B"], [["1", "2"]], None)
    with pytest.raises(ValueError, match="column count"):
        word._validate_table_grid(["A", "B"], [["1"]], strict=True)
