"""_strip_citations does not call the prose citation reader."""

from __future__ import annotations

import ast
from pathlib import Path

import essay_writer.textutil as textutil
import essay_writer.validate as validate
from essay_writer.validate import _strip_citations


def test_strip_citations_does_not_call_citation_tokens_in_source():
    tree = ast.parse(Path(validate.__file__).read_text(encoding="utf-8"))
    strip_fn = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_strip_citations"
    )
    called_names = [
        node.func.id
        for node in ast.walk(strip_fn)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert "citation_tokens" not in called_names
    assert hasattr(validate, "citation_tokens")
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


def test_strip_citations_removes_parentheses_and_markers_without_reading_prose(monkeypatch):
    def fail_if_called(_text: str) -> list[str]:
        raise AssertionError("citation_tokens should not be called by _strip_citations")

    monkeypatch.setattr(validate, "citation_tokens", fail_if_called)

    assert _strip_citations("See (Smith, 2020).") == "See  ."
    assert (
        _strip_citations("Smith (2020) says the corridor held.")
        == "Smith   says the corridor held."
    )
    assert _strip_citations("See [@S3].") == "See      ."
