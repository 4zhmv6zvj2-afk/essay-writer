"""Decide-and-refuse callers stop reading surname-year prose as a citation."""

from __future__ import annotations

import ast
from pathlib import Path

from docx import Document
from helpers import (
    ESSAY,
    TOPIC,
    add_citation_field,
    card_digest_for,
    open_sequence,
    source,
    write_upload,
)

import essay_writer.citations.annotation_prose as annotation_prose_mod
import essay_writer.citations.harvard._verify as harvard_verify_mod
from essay_writer.citations import textutil
from essay_writer.citations.annotation_prose import prose_issues
from essay_writer.citations.cite_open import apply_opened_citation
from essay_writer.citations.harvard import HarvardCatalog, format_reference
from essay_writer.research.research import essay_research_summary
from essay_writer.word import review as eqr
from essay_writer.word import revise, validate
from essay_writer.word.review import essay_review, read_submit_word
from essay_writer.word.revise import essay_revise
from essay_writer.word.validate import _cited_sentences
from essay_writer.workspace.paths import work_dir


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


def _write_docx(path: Path, paragraphs: list[str], *, citation_field: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = Document()
    for line in paragraphs:
        paragraph = document.add_paragraph(line)
        if citation_field:
            add_citation_field(paragraph, ' CITATION "src-1" ', "(Smith, 2020)")
            citation_field = False
    document.save(str(path))


def test_decide_and_refuse_callers_do_not_call_prose_citation_reader():
    from essay_writer.word import review_state

    targets = (
        (eqr, "essay_review"),
        (review_state, "read_submit_word"),
        (validate, "_cited_sentences"),
        (validate, "inspect_pack"),
        (revise, "essay_revise"),
        (annotation_prose_mod, "prose_issues"),
        (harvard_verify_mod, "verify_references"),
    )
    assert not hasattr(validate, "_stand_back_noted")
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


def test_read_submit_word_and_review_require_marker_or_citation_field(workspace):
    write_upload(workspace)
    seq = open_sequence()
    path = work_dir(seq) / "output" / f"{seq}.docx"

    _write_docx(path, ["The corridor held (Smith, 2020)."])
    prose_only = read_submit_word(seq)
    assert prose_only["opened"] is True
    assert prose_only["citations"] is False

    refused = essay_review(seq, "9", "PASS", "preview")
    assert refused["ok"] is False
    assert refused["reason"] == "The opened Word file has no citations. Nothing was recorded."

    _write_docx(path, ["The corridor held [@S1]."])
    assert read_submit_word(seq)["citations"] is True

    _write_docx(path, ["The corridor held "], citation_field=True)
    assert read_submit_word(seq)["citations"] is True


def test_cited_sentences_reads_markers_and_ignores_prose():
    assert _cited_sentences("Smith (2020) says the corridor held.", set()) == []
    assert _cited_sentences(
        "The corridor held [@S1].",
        set(),
        {"S1": {"id": "src-1", "author": "Smith, A.", "year": "2020"}},
    ) == ["The corridor held [@S1]."]


def test_prose_issues_keeps_quotation_and_house_jargon_without_prose_cite_loop():
    row = {"author": "Smith, A.", "year": "2020"}
    gathered = "The strait carries a steady share of corridor flows."
    prose = "Jones (2019) discusses the corridor and its steady share of flows."
    assert prose_issues("src-1 annotation", row, gathered, prose) == []

    bad_quote = 'The paper claims "invented words not in the file" about the corridor.'
    quote_issues = prose_issues("src-1 annotation", row, gathered, bad_quote)
    assert any(item["code"] == "not-in-sources" for item in quote_issues)

    ordinary = "Dig into the Confirm card in the front office."
    assert prose_issues("src-1 annotation", row, gathered, ordinary) == []

    jargon = "Note mentions invent-forbid."
    jargon_issues = prose_issues("src-1 annotation", row, gathered, jargon)
    assert jargon_issues == []


def test_harvard_ref_check_keeps_paragraph_match_without_prose_token_scan(tmp_path):
    smith = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/smith.md",
        "author": "Smith, A.",
        "year": "2020",
        "title": "Corridor limits",
        "place": "Bristol",
        "publisher": "Harbour Press",
    }
    lee = {
        "id": "src-2",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/lee.md",
        "author": "Lee, K.",
        "year": "2018",
        "title": "Port delays",
        "place": "Bristol",
        "publisher": "Harbour Press",
    }
    path = tmp_path / "prose-only.docx"
    document = Document()
    document.add_paragraph("The corridor stayed narrow (Lee, 2018).")
    document.add_paragraph("References")
    paragraph = document.add_paragraph()
    styled = format_reference(apply_opened_citation(smith))
    for text, italic in styled.runs:
        run = paragraph.add_run(text)
        run.italic = italic
    assert styled.text
    document.save(str(path))

    # Prose "(Lee, 2018)" without a marker or CITATION field does not pull lee into accounted verification.
    accounted_report = HarvardCatalog.from_sources([smith, lee]).verify(path, accounted_only=True)
    assert accounted_report.ok is True, accounted_report.misses

    misses = HarvardCatalog.from_sources([smith]).verify(path).miss_dicts()
    assert [item for item in misses if item["code"] == "author-date"] == []


def test_revise_ignores_prose_citations_when_no_source_list_blocks_them(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["stored"] is True

    draft = essay_revise(seq, "Tighten the paragraph around (Nobody, 1999).", "preview")
    assert draft["ok"] is True, draft
    assert draft.get("refused") != "not-in-sources"
    assert "cite_held" not in draft
