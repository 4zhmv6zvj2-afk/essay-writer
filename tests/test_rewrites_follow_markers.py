"""Rewrites, Word citation prep, and word counts follow markers and ignore prose."""

from __future__ import annotations

import ast
from pathlib import Path

from helpers import open_sequence

import essay_writer.cite_fit as cite_fit
import essay_writer.short_cites as short_cites
import essay_writer.textutil as textutil
from essay_writer.cite_fit import (
    _bare,
    _claim_words,
    _write_record,
    apply_body_cites,
    cited_pairs,
    load_record,
    withhold_body_cites,
)
from essay_writer.short_cites import shorten
from essay_writer.specialists.writer import land_body_cites
from essay_writer.textutil import count_words, prepare_word_citations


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


def test_rewrite_and_word_count_functions_do_not_call_prose_citation_reader():
    for func_name in ("_gate_text", "apply_body_cites", "cited_pairs"):
        called = _called_names(cite_fit, func_name)
        assert "citation_tokens" not in called, func_name
        assert "citation_records" not in called, func_name

    assert "without_narrative_citations" not in _called_names(cite_fit, "_bare")
    assert "without_narrative_citations" not in _called_names(textutil, "_strip_counted_citations")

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


def test_prose_citations_are_ignored_by_apply_cited_pairs_and_shorten(workspace, monkeypatch):
    del workspace

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("prose citation reader must not be called")

    monkeypatch.setattr(textutil, "citation_tokens", fail_if_called)
    monkeypatch.setattr(textutil, "citation_records", fail_if_called)
    monkeypatch.setattr(textutil, "without_narrative_citations", fail_if_called)

    seq = open_sequence()
    res = apply_body_cites(seq, "5", "The corridor held (Smith, 2020).")
    assert res["applied"] is False
    assert res["ask"] is None
    assert res["held"] == []
    assert res["text"] == "The corridor held (Smith, 2020)."

    assert cited_pairs("Smith (2020) says the corridor held.") == []

    prose_stretch = "One point (Smith, 2020). Two points (Smith, 2020). Three points (Smith, 2020)."
    shortened, report = shorten(prose_stretch, 1)
    assert shortened == prose_stretch
    assert report["cut"] == []
    assert report["applied"] is False

    assert short_cites._pairs("The corridor held [@S1].") == ["@S1"]


def test_student_drop_swap_and_land_body_cites_marker_skip(workspace, monkeypatch):
    del workspace
    seq = open_sequence()

    dropped = apply_body_cites(seq, "6", "The corridor held.", answers="drop Beldad")
    assert dropped["applied"] is True
    assert "beldad" in load_record(seq)["rejected"]

    swapped = apply_body_cites(seq, "6", "The corridor held.", answers="swap Peng for Yamoah")
    assert swapped["applied"] is True
    assert "peng" in load_record(seq)["rejected"]

    monkeypatch.setattr(
        cite_fit,
        "apply_body_cites",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("apply_body_cites called")),
    )
    skipped = land_body_cites(seq, "5", "The corridor held [@S1].")
    assert skipped["applied"] is False
    assert skipped["text"] == "The corridor held [@S1]."


def test_withhold_body_cites_and_prepare_word_citations_follow_short_id_and_rejected_surname(
    workspace,
):
    del workspace
    seq = open_sequence()
    _write_record(seq, {"ok": [], "rejected": ["beldad"], "withheld": ["s1", "smith, 2020"]})
    s1 = {"id": "src-1", "short_id": "S1", "author": "Jones, A.", "year": "2019", "title": "Port"}
    s2 = {
        "id": "src-2",
        "short_id": "S2",
        "author": "Beldad, A.",
        "year": "2019",
        "title": "Privacy",
    }
    s3 = {
        "id": "src-3",
        "short_id": "S3",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Corridor",
    }
    sections = [{"heading": "Findings", "body": "The corridor held (Smith, 2020) and [@S1]."}]

    kept, out_sections = withhold_body_cites(seq, [s1, s2, s3], sections)
    assert [row["id"] for row in kept] == ["src-3"]
    assert out_sections[0]["body"] == sections[0]["body"]

    prep_sources, prep_sections = prepare_word_citations(seq, [s1, s2, s3], sections)
    assert [row["id"] for row in prep_sources] == ["src-3"]
    assert prep_sections[0]["body"] == sections[0]["body"]


def test_count_words_and_bare_leave_prose_names_and_strip_only_markers():
    narrative = "one two three four five six seven eight nine Smith (2020)"
    paren = "one two three four five six seven eight nine (Smith, 2020)"
    assert count_words(narrative, exclude_citations=True) == count_words(
        narrative, exclude_citations=False
    )
    assert count_words(paren, exclude_citations=True) == count_words(paren, exclude_citations=False)
    assert count_words("The corridor held [@S1].", exclude_citations=True) == count_words(
        "The corridor held.", exclude_citations=True
    )

    sentence = "Smith (2020) says the corridor held the freight line today."
    assert "Smith" in _bare(sentence)
    assert "smith" in _claim_words(sentence)
