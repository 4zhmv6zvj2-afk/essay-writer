"""Tests for the Google Docs saved citation-field fixture and Word help note."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from docx import Document

from essay_writer.late_chain import (
    _pack_from_docx,
    _reference_lines_from_docx,
    _source_for_reference_line,
)
from essay_writer.word import read_citation_fields

ROOT = Path(__file__).resolve().parents[1]
GDOCS_SAVED = (
    ROOT / "tests" / "fixtures" / "citation-forms" / "citation-field-google-docs-saved.docx"
)
EXPECTED_SHA256 = "fee2f1cf60b6af334e6302833950f135e70aa35331be527d90a2e8eee139d113"
DOI_ID = "doi:10.3390/su11041137"
VISIBLE_CITE = "Saeed and Kersten (2019)"
HELP_SENTENCE = (
    "A Word file that was opened in Google Docs and downloaded again keeps the visible "
    "citation and drops the hidden id. That citation is listed and is not guessed."
)


def _word_section(markdown: str) -> str:
    start = markdown.index("## Word\n")
    rest = markdown[start + len("## Word\n") :]
    next_heading = rest.find("\n## ")
    return rest if next_heading < 0 else rest[:next_heading]


def test_google_docs_saved_fixture_drops_field_and_lists_plain_citation() -> None:
    """Google Docs download drops the hidden field and lists the visible citation without guessing."""
    assert callable(_pack_from_docx)
    assert callable(_reference_lines_from_docx)
    assert callable(_source_for_reference_line)

    digest = hashlib.sha256(GDOCS_SAVED.read_bytes()).hexdigest()
    assert digest == EXPECTED_SHA256

    paragraphs = [p.text for p in Document(str(GDOCS_SAVED)).paragraphs if p.text.strip()]
    assert paragraphs == [VISIBLE_CITE]

    with zipfile.ZipFile(GDOCS_SAVED) as zf:
        xml_blob = "\n".join(
            zf.read(name).decode("utf-8", errors="replace") for name in zf.namelist()
        )
    assert DOI_ID not in xml_blob
    assert "fldChar" not in xml_blob
    assert "fldSimple" not in xml_blob
    assert "instrText" not in xml_blob

    sources = [
        {"source_id": "S1", "author": "Saeed and Kersten", "year": "2019", "in_text": VISIBLE_CITE},
        {"source_id": DOI_ID, "author": "Different, Z.", "year": "1999"},
    ]
    for candidate in ([sources[0]], [sources[1]], sources):
        result = read_citation_fields(GDOCS_SAVED, candidate)
        assert result.markers == ()
        assert result.matched == ()
        assert result.unmatched == ()
        assert [item.text for item in result.plain_citations] == [VISIBLE_CITE]
        assert result.paragraphs == (VISIBLE_CITE,)


def test_workflow_word_help_records_google_docs_download_behaviour() -> None:
    """Both workflow template and generated doc explain the Google Docs round-trip behaviour."""
    template = (ROOT / "tools" / "doc_templates" / "workflow.md").read_text(encoding="utf-8")
    generated = (ROOT / "docs" / "workflow.md").read_text(encoding="utf-8")

    assert HELP_SENTENCE in _word_section(template)
    assert HELP_SENTENCE in _word_section(generated)
