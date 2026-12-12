"""Reference-line matchers follow source markers and ignore prose surname-year text."""

from __future__ import annotations

import ast
from pathlib import Path

from helpers import open_sequence

import essay_writer.citations.harvard as harvard
import essay_writer.citations.textutil as textutil
import essay_writer.research.papers_to_download as essay_cites
import essay_writer.research.saved_sources as citation_list
import essay_writer.stages.late_chain as late_chain
from essay_writer.citations.harvard import HarvardCatalog
from essay_writer.research.papers_to_download import cited_source_ids
from essay_writer.research.saved_sources import load_citation_list, stored_reference_lines
from essay_writer.stages.late_chain import _draft_reference_lines
from essay_writer.word.essay_draft import ship_4b
from essay_writer.word.reference_gates import stage10_reference_block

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
        (late_chain, "_draft_reference_lines"),
        (harvard, "uncovered_markers"),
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
    assert _draft_reference_lines(seq, prose) == []
    catalog = HarvardCatalog.from_sources(list(by_short.values()))
    stored_refs = {sid: str(entry.get("reference") or "") for sid, entry in by_short.items()}
    assert catalog.uncovered_markers([], [prose], stored_references=stored_refs) == []
    assert catalog.uncovered_markers([patel_ref], [prose]) == []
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
    assert _draft_reference_lines(seq, marked) == [s1_ref]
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
    assert _draft_reference_lines(seq, unmarked) == []


def test_cite_reference_gaps_and_stage10_block_follow_markers(workspace):
    del workspace
    seq = open_sequence()
    by_short = _ship_rows(seq, [_smith_source()])
    s1_ref = str(by_short["S1"]["reference"])

    catalog = HarvardCatalog.from_sources(list(by_short.values()))
    stored_refs = {sid: str(entry.get("reference") or "") for sid, entry in by_short.items()}
    assert (
        catalog.uncovered_markers(
            [s1_ref], ["The corridor held [@S1]."], stored_references=stored_refs
        )
        == []
    )

    wrong_line_gaps = catalog.uncovered_markers(
        ["Jones, A. (2019) 'Other', Practice, 1, pp. 1-2."],
        ["The corridor held [@S1]."],
        stored_references=stored_refs,
    )
    assert wrong_line_gaps
    assert any("S1" in gap for gap in wrong_line_gaps)

    s9_gaps_with_seq = catalog.uncovered_markers(
        [s1_ref],
        ["The corridor held [@S9]."],
        stored_references=stored_refs,
    )
    assert s9_gaps_with_seq
    assert any("S9" in gap for gap in s9_gaps_with_seq)

    s9_gaps_no_seq = HarvardCatalog.from_sources(()).uncovered_markers(
        [s1_ref],
        ["The corridor held [@S9]."],
    )
    assert s9_gaps_no_seq
    assert any("S9" in gap for gap in s9_gaps_no_seq)

    refused = stage10_reference_block(
        [],
        {"essay_id": seq, "references_markdown": s1_ref},
        [{"heading": "Body", "body": "The corridor held [@S9]."}],
    )
    assert refused is not None
    assert refused["refused"] == "references-cites"
    reason = str(refused.get("reason") or "")
    assert "The References list does not include every citation in the text." in reason
    assert "S9" in reason
