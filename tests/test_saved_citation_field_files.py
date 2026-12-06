"""Tests for `read_citation_fields` on real Microsoft Word and LibreOffice saves."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from docx import Document

from essay_writer.late_chain import (
    _pack_from_docx,
    _reference_lines_from_docx,
    _source_for_reference_line,
)
from essay_writer.word import read_citation_fields

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "citation-forms"
WORD_SAVED = FIXTURES / "citation-field-word-saved.docx"
LIBREOFFICE_SAVED = FIXTURES / "citation-field-libreoffice-saved.docx"
EXPECTED_SHA256 = {
    WORD_SAVED: "c9e6ce64440ff91cfa4f5fce12cfed2900a770a20ef8f95212de78697700e9fd",
    LIBREOFFICE_SAVED: "ffb170a8f3a42c4b52f1afea99a6913a090d54ad3be9554f2722153c0b70fb07",
}
DOI_ID = "doi:10.3390/su11041137"


@pytest.mark.parametrize("docx_path", [WORD_SAVED, LIBREOFFICE_SAVED])
def test_saved_citation_field_files_match_sha256_and_read_by_hidden_source_id(
    docx_path: Path,
) -> None:
    """Real Word and LibreOffice saves read back by hidden source_id, ignoring visible name."""
    digest = hashlib.sha256(docx_path.read_bytes()).hexdigest()
    assert digest == EXPECTED_SHA256[docx_path]

    visible_text = "\n".join(p.text for p in Document(str(docx_path)).paragraphs)
    assert "Saeed and Kersten (2019)" in visible_text

    single_source = [
        {
            "source_id": DOI_ID,
            "author": "Different, Z.",
            "year": "1999",
            "title": "Unrelated title",
        }
    ]
    two_sources = [
        *single_source,
        {
            "source_id": "S1",
            "author": "Saeed, M. A. and Kersten, W.",
            "year": "2019",
            "in_text": "Saeed and Kersten (2019)",
        },
    ]
    for sources in (single_source, two_sources):
        result = read_citation_fields(docx_path, sources)
        assert result.markers == (f"[@{DOI_ID}]",)
        assert len(result.matched) == 1
        assert result.matched[0].source_ids == (DOI_ID,)
        assert result.matched[0].visible == "Saeed and Kersten (2019)"
        assert any(f"[@{DOI_ID}]" in para for para in result.paragraphs)
        assert "@S1" not in "\n".join(result.paragraphs)
        assert result.unmatched == ()
        assert result.plain_citations == ()


@pytest.mark.parametrize("docx_path", [WORD_SAVED, LIBREOFFICE_SAVED])
def test_saved_citation_field_files_do_not_match_by_visible_name_alone(
    docx_path: Path,
) -> None:
    """A saved source matching only the visible name stays unmatched and produces no marker."""
    assert callable(_pack_from_docx)
    assert callable(_reference_lines_from_docx)
    assert callable(_source_for_reference_line)

    wrong_id_sources = [
        {
            "source_id": "S1",
            "author": "Saeed and Kersten",
            "year": "2019",
            "in_text": "Saeed and Kersten (2019)",
        }
    ]
    result = read_citation_fields(docx_path, wrong_id_sources)

    assert result.markers == ()
    assert result.matched == ()
    assert [u.source_id for u in result.unmatched] == [DOI_ID]
    assert "@" not in "\n".join(result.paragraphs)
