"""Reference-line matchers follow source markers and ignore prose surname-year text."""

from __future__ import annotations

import ast
from pathlib import Path

from helpers import open_sequence

import essay_writer
import essay_writer.citation_list as citation_list
import essay_writer.essay_cites as essay_cites
import essay_writer.late_chain as late_chain
import essay_writer.textutil as textutil
import essay_writer.word_references as word_references
from essay_writer.citation_list import load_citation_list, stored_reference_lines
from essay_writer.essay_cites import cited_source_ids
from essay_writer.late_chain import _draft_reference_lines
from essay_writer.research_packs import ship_4b
from essay_writer.word_references import cite_reference_gaps, stage10_reference_block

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
        (word_references, "cite_reference_gaps"),
        (essay_cites, "cited_source_ids"),
    )
    for mod, func_name in targets:
        called = _called_names(mod, func_name)
        assert "citation_tokens" not in called, f"{mod.__name__}.{func_name}"
        assert "citation_records" not in called, f"{mod.__name__}.{func_name}"

    for name in (
        "citation_records",
        "citation_tokens",
        "in_text_forms",
        "token_allowed",
        "prepare_word_citations",
        "without_narrative_citations",
        "_strip_counted_citations",
    ):
        assert hasattr(textutil, name), name

    assert essay_writer.__version__ == "0.9.25"


def test_prose_only_selects_no_line_gap_or_source_id(workspace, monkeypatch):
    del workspace
    seq = open_sequence()
    by_short = _ship_rows(seq, [_patel_source()])
    patel_ref = str(by_short["S1"]["reference"])

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("prose citation reader must not be called")

    monkeypatch.setattr(textutil, "citation_tokens", fail_if_called)
    monkeypatch.setattr(textutil, "citation_records", fail_if_called)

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
    assert cite_reference_gaps([], [{"heading": "Body", "body": prose}], seq) == []
    assert cite_reference_gaps([patel_ref], [{"heading": "Body", "body": prose}]) == []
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

    assert (
        cite_reference_gaps(
            [s1_ref], [{"heading": "Body", "body": "The corridor held [@S1]."}], seq
        )
        == []
    )

    wrong_line_gaps = cite_reference_gaps(
        ["Jones, A. (2019) 'Other', Practice, 1, pp. 1-2."],
        [{"heading": "Body", "body": "The corridor held [@S1]."}],
        seq,
    )
    assert wrong_line_gaps
    assert any("S1" in gap for gap in wrong_line_gaps)

    s9_gaps_with_seq = cite_reference_gaps(
        [s1_ref],
        [{"heading": "Body", "body": "The corridor held [@S9]."}],
        seq,
    )
    assert s9_gaps_with_seq
    assert any("S9" in gap for gap in s9_gaps_with_seq)

    s9_gaps_no_seq = cite_reference_gaps(
        [s1_ref],
        [{"heading": "Body", "body": "The corridor held [@S9]."}],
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
