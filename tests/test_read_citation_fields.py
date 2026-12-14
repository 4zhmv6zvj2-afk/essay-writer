"""Tests for `essay_writer.word.render.read_citation_fields`."""

from __future__ import annotations

import io
from pathlib import Path

from docx import Document

from essay_writer.word.render import read_citation_fields, render_word

ROOT = Path(__file__).resolve().parents[1]
FIELD_DOC = ROOT / "tests" / "fixtures" / "citation-forms" / "citation-field.docx"


def _doc_bytes(paragraphs: list[str]) -> bytes:
    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


def test_single_saved_id_with_empty_single_and_range_pages() -> None:
    sources = [
        {
            "source_id": "S3",
            "author": "Smith, A.",
            "year": "2020",
            "title": "Example study",
        }
    ]
    draft = {
        "title": "Reading Fields",
        "sections": [
            {
                "heading": "## Body",
                "paragraphs": [
                    "First claim [@S3].",
                    "Quoted claim [@S3, p. 12].",
                    "Extended claim [@S3, pp. 12-14].",
                ],
            }
        ],
    }
    docx_bytes = render_word(draft, sources, {"module": "TST100"})
    result = read_citation_fields(docx_bytes, sources)

    assert result.markers == ("[@S3]", "[@S3, p. 12]", "[@S3, pp. 12-14]")
    assert "First claim [@S3]." in result.paragraphs
    assert "Quoted claim [@S3, p. 12]." in result.paragraphs
    assert "Extended claim [@S3, pp. 12-14]." in result.paragraphs
    assert result.unmatched == ()
    assert result.plain_citations == ()


def test_multi_id_field_only_places_pages_where_non_empty() -> None:
    sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"},
        {"source_id": "S7", "author": "Jones, B.", "year": "2021", "title": "Second"},
    ]
    draft = {
        "title": "Multi Field",
        "sections": [
            {
                "heading": "## Body",
                "paragraphs": [
                    "Both [@S3; @S7].",
                    "First paged [@S3, p. 12; @S7].",
                    "Second paged [@S3; @S7, pp. 12-14].",
                ],
            }
        ],
    }
    docx_bytes = render_word(draft, sources, {"module": "TST100"})
    result = read_citation_fields(docx_bytes, sources)

    assert result.markers == (
        "[@S3; @S7]",
        "[@S3, p. 12; @S7]",
        "[@S3; @S7, pp. 12-14]",
    )
    assert "Both [@S3; @S7]." in result.paragraphs
    assert "First paged [@S3, p. 12; @S7]." in result.paragraphs
    assert "Second paged [@S3; @S7, pp. 12-14]." in result.paragraphs
    assert result.unmatched == ()
    assert result.plain_citations == ()


def test_visible_names_are_not_used_to_choose_source() -> None:
    render_sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"},
    ]
    draft = {
        "title": "Hidden Id Wins",
        "sections": [{"heading": "## Body", "paragraphs": ["Evidence [@S3]."]}],
    }
    docx_bytes = render_word(draft, render_sources, {"module": "TST100"})

    swapped_sources = [
        {"source_id": "S3", "author": "Completely Different", "year": "1999", "title": "Other"},
        {"source_id": "S9", "author": "Smith, A.", "year": "2020", "title": "First"},
    ]
    result = read_citation_fields(docx_bytes, swapped_sources)

    assert result.markers == ("[@S3]",)
    assert [m.source_ids for m in result.matched] == [("S3",)]
    assert "Evidence [@S3]." in result.paragraphs
    assert result.unmatched == ()


def test_visible_citation_like_text_without_field_is_listed_not_marked() -> None:
    sources = [{"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"}]
    docx_bytes = _doc_bytes(
        [
            "Prior studies support this (Smith, 2020).",
            "A specific claim appears (Smith, 2020, p. 12).",
            "Smith (2020) argues similarly.",
            "In 2020, supply chains shifted.",
        ]
    )
    result = read_citation_fields(docx_bytes, sources)

    assert result.markers == ()
    assert result.matched == ()
    assert result.unmatched == ()
    assert all("@" not in para for para in result.paragraphs)
    assert [c.text for c in result.plain_citations] == [
        "(Smith, 2020)",
        "(Smith, 2020, p. 12)",
        "Smith (2020)",
    ]


def test_plain_citations_exclude_field_text_bare_years_and_markers() -> None:
    sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"},
    ]
    draft = {
        "title": "Mixed Plain And Field",
        "sections": [
            {
                "heading": "## Body",
                "paragraphs": [
                    "Field claim [@S3].",
                ],
            }
        ],
    }
    raw_docx = render_word(draft, sources, {"module": "TST100"})
    doc = Document(io.BytesIO(raw_docx))
    refs_heading = next(p for p in doc.paragraphs if p.text.strip() == "References")
    refs_heading.insert_paragraph_before(
        "Plain text from Smith (2020, p. 12), a baseline (1922), and [@S1] sit outside fields."
    )
    buf = io.BytesIO()
    doc.save(buf)

    result = read_citation_fields(buf.getvalue(), sources)
    assert result.markers == ("[@S3]",)
    assert [m.source_ids for m in result.matched] == [("S3",)]
    assert result.unmatched == ()
    assert [c.text for c in result.plain_citations] == ["Smith (2020, p. 12)"]


def test_unmatched_and_duplicate_field_ids_stay_unmatched_and_unmarked() -> None:
    render_sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"},
        {"source_id": "S7", "author": "Jones, B.", "year": "2021", "title": "Second"},
    ]
    single_docx = render_word(
        {
            "title": "Unmatched",
            "sections": [{"heading": "## Body", "paragraphs": ["Claim [@S3, p. 12]."]}],
        },
        [render_sources[0]],
        {"module": "TST100"},
    )
    other_sources = [
        {"source_id": "S9", "author": "Smith, A.", "year": "2020", "title": "First"},
    ]
    unmatched = read_citation_fields(single_docx, other_sources)
    assert unmatched.markers == ()
    assert unmatched.matched == ()
    assert [u.source_id for u in unmatched.unmatched] == ["S3"]
    assert unmatched.unmatched[0].page == "12"
    assert unmatched.plain_citations == ()
    assert all("@" not in para for para in unmatched.paragraphs)

    dup_sources = [
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "First"},
        {"source_id": "S3", "author": "Smith, A.", "year": "2020", "title": "Duplicate"},
    ]
    dup = read_citation_fields(single_docx, dup_sources)
    assert dup.markers == ()
    assert dup.matched == ()
    assert [u.source_id for u in dup.unmatched] == ["S3"]
    assert all("@" not in para for para in dup.paragraphs)

    mixed_docx = render_word(
        {
            "title": "Mixed",
            "sections": [{"heading": "## Body", "paragraphs": ["Claim [@S3; @S7]."]}],
        },
        render_sources,
        {"module": "TST100"},
    )
    mixed = read_citation_fields(mixed_docx, [render_sources[0]])
    assert mixed.markers == ()
    assert mixed.matched == ()
    assert [u.source_id for u in mixed.unmatched] == ["S7"]
    assert all("@" not in para for para in mixed.paragraphs)


def test_fixture_doi_citation_field_matches_exact_doi_or_stays_unmatched() -> None:
    matched_sources = [
        {
            "source_id": "doi:10.3390/su11041137",
            "author": "Saeed, M. A. and Kersten, W.",
            "year": "2019",
        }
    ]
    matched = read_citation_fields(FIELD_DOC, matched_sources)
    assert matched.markers == ("[@doi:10.3390/su11041137]",)
    assert matched.matched[0].source_ids == ("doi:10.3390/su11041137",)
    assert "@S" not in matched.markers[0]
    assert "@S" not in matched.paragraphs[0]
    assert matched.unmatched == ()
    assert matched.plain_citations == ()

    non_doi_sources = [
        {
            "source_id": "S1",
            "author": "Saeed, M. A. and Kersten, W.",
            "year": "2019",
        }
    ]
    for sources in (non_doi_sources, []):
        unmatched = read_citation_fields(FIELD_DOC, sources)
        assert unmatched.markers == ()
        assert unmatched.matched == ()
        assert [u.source_id for u in unmatched.unmatched] == ["doi:10.3390/su11041137"]
        assert "@" not in unmatched.paragraphs[0]


def test_round_trip_with_saved_short_id_and_doi_source_id() -> None:
    sources = [
        {
            "short_id": "S3",
            "source_id": "doi:10.3390/su11041137",
            "author": "Saeed, M. A. and Kersten, W.",
            "year": "2019",
            "title": "Drivers",
        }
    ]
    draft = {
        "title": "DOI Round Trip",
        "sections": [{"heading": "## Body", "paragraphs": ["Drivers [@S3, p. 12]."]}],
    }
    docx_bytes = render_word(draft, sources, {"module": "TST100"})
    result = read_citation_fields(docx_bytes, sources)

    assert result.markers == ("[@S3, p. 12]",)
    assert result.matched[0].source_ids == ("doi:10.3390/su11041137",)
    assert "Drivers [@S3, p. 12]." in result.paragraphs
    assert result.unmatched == ()
