"""Reference-line matchers follow source markers and ignore prose surname-year text."""

from __future__ import annotations

import ast
from pathlib import Path

from helpers import open_sequence

import essay_writer.citations.camp_cite_adapter as camp_cite_adapter
import essay_writer.citations.textutil as textutil
import essay_writer.research.papers_to_download as essay_cites
import essay_writer.research.saved_sources as citation_list
from essay_writer.citations.camp_cite_adapter import uncovered_citation_markers
from essay_writer.research.papers_to_download import cited_source_ids
from essay_writer.research.saved_sources import load_citation_list, stored_reference_lines
from essay_writer.word.essay_draft import ship_4b

NOTE = "The opened file states the limit, and the year is the one stored on the list."


def _called_names(module: object, func_name: str) -> set[str]:
    file_path = getattr(module, "__file__", None)
    assert isinstance(file_path, str)
    tree = ast.parse(Path(file_path).read_text(encoding="utf-8"))
    target = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == func_name
    )
    names: set[str] = set()
    for node in ast.walk(target):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                names.add(node.func.attr)
    return names


def _smith_source() -> dict[str, str]:
    return {
        "id": "src-smith",
        "author": "Smith, A.",
        "year": "2020",
        "title": "Corridor limits",
        "doi": "10.1000/smith-2020",
    }


def _patel_source() -> dict[str, str]:
    return {
        "id": "src-patel",
        "author": "Patel, R.",
        "year": "2019",
        "title": "Corridor delays",
        "doi": "10.1000/patel-2019",
    }


def _ship_rows(seq: str, rows: list[dict[str, str]]) -> dict[str, dict]:
    delivered = ship_4b(seq, rows, {row["id"]: NOTE for row in rows})
    assert delivered.get("blocked") is not True, delivered
    entries = load_citation_list(seq)["entries"]
    assert all(entry.get("usable") is True for entry in entries)
    return {str(entry["short_id"]): entry for entry in entries}


def test_reference_line_matchers_do_not_call_prose_citation_reader():
    targets = (
        (citation_list, "stored_reference_lines"),
        (camp_cite_adapter, "uncovered_citation_markers"),
        (essay_cites, "cited_source_ids"),
    )
    for mod, func_name in targets:
        called = _called_names(mod, func_name)
        assert "citation_tokens" not in called, f"{mod.__name__}.{func_name}"
        assert "citation_records" not in called, f"{mod.__name__}.{func_name}"

    for name in (
        "cite_sightings",
        "citation_records",
        "citation_tokens",
        "in_text_forms",
        "token_allowed",
        "without_narrative_citations",
        "prepare_word_citations",
        "_strip_counted_citations",
    ):
        assert not hasattr(textutil, name), name


def test_prose_only_selects_no_line_gap_or_source_id(workspace):
    del workspace
    seq = open_sequence()
    by_short = _ship_rows(seq, [_patel_source()])
    patel_ref = str(by_short["S1"]["reference"])

    assert not hasattr(textutil, "citation_tokens")
    assert not hasattr(textutil, "citation_records")

    prose = "Similarly, Patel (2019) shows a gap in the corridor."
    assert (
        stored_reference_lines(
            seq,
            [],
            {"essay_id": seq, "sections": [{"heading": "Body", "body": prose}]},
        )
        is None
    )
    stored_refs = {sid: str(entry.get("reference") or "") for sid, entry in by_short.items()}
    assert (
        uncovered_citation_markers(
            list(by_short.values()), [], [prose], stored_references=stored_refs
        )
        == []
    )
    assert uncovered_citation_markers(list(by_short.values()), [patel_ref], [prose]) == []
    assert (
        cited_source_ids(
            prose,
            [{"id": "src-patel", "short_id": "S1", "author": "Patel, R.", "year": "2019"}],
        )
        == []
    )
    assert (
        cited_source_ids(
            "Smith (2020) says the corridor held.",
            [{"id": "src-smith", "short_id": "S1", "author": "Smith, A.", "year": "2020"}],
        )
        == []
    )


def test_source_markers_select_stored_lines_and_source_ids(workspace):
    del workspace
    seq = open_sequence()
    smith = _smith_source()
    patel = _patel_source()
    by_short = _ship_rows(seq, [smith, patel])
    s1_ref = str(by_short["S1"]["reference"])
    assert s1_ref

    marked = "The corridor held [@S1]."
    assert stored_reference_lines(
        seq,
        [],
        {"essay_id": seq, "sections": [{"heading": "Body", "body": marked}]},
    ) == [s1_ref]
    assert cited_source_ids(
        marked,
        [{"id": "src-smith", "short_id": "S1", "author": "Smith, A.", "year": "2020"}],
    ) == ["src-smith"]

    unmarked = "The corridor held."
    assert stored_reference_lines(
        seq,
        [smith],
        {"essay_id": seq, "sections": [{"heading": "Body", "body": unmarked}]},
    ) == [s1_ref]


def test_cite_reference_gaps_and_stage10_block_follow_markers(workspace):
    del workspace
    seq = open_sequence()
    by_short = _ship_rows(seq, [_smith_source()])
    s1_ref = str(by_short["S1"]["reference"])

    saved_list = list(by_short.values())
    stored_refs = {sid: str(entry.get("reference") or "") for sid, entry in by_short.items()}
    assert (
        uncovered_citation_markers(
            saved_list, [s1_ref], ["The corridor held [@S1]."], stored_references=stored_refs
        )
        == []
    )

    wrong_line_gaps = uncovered_citation_markers(
        saved_list,
        ["Jones, A. (2019) 'Other', Practice, 1, pp. 1-2."],
        ["The corridor held [@S1]."],
        stored_references=stored_refs,
    )
    assert wrong_line_gaps
    assert any("S1" in gap for gap in wrong_line_gaps)

    s9_gaps_with_seq = uncovered_citation_markers(
        saved_list,
        [s1_ref],
        ["The corridor held [@S9]."],
        stored_references=stored_refs,
    )
    assert s9_gaps_with_seq
    assert any("S9" in gap for gap in s9_gaps_with_seq)

    s9_gaps_no_seq = uncovered_citation_markers(
        (),
        [s1_ref],
        ["The corridor held [@S9]."],
    )
    assert s9_gaps_no_seq
    assert any("S9" in gap for gap in s9_gaps_no_seq)
