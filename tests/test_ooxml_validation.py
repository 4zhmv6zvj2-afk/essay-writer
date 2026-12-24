"""OOXML schema and semantic validation for generated Word (.docx) deliverables."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from openxml_audit import OpenXmlValidator

from essay_writer.word.docx_primitives import (
    add_heading,
    hanging_paragraph,
    paragraph,
    save_docx,
    style_document,
)
from essay_writer.word.render import render_word


def _sample_sources() -> list[dict[str, Any]]:
    return [
        {
            "short_id": "S1",
            "source_id": "doi:10.5555/ooxml-alpha",
            "author": "Smith, J.",
            "authors": [{"family": "Smith", "given": "Jane"}],
            "year": "2020",
            "title": "Climate resilience in coastal cities",
            "container": "Journal of Urban Policy",
            "volume": "14",
            "issue": "2",
            "pages": "101-118",
            "doi": "10.5555/ooxml-alpha",
            "url": "https://doi.org/10.5555/ooxml-alpha",
            "reference": (
                "Smith, J. (2020) 'Climate resilience in coastal cities', "
                "Journal of Urban Policy, 14(2), pp. 101-118."
            ),
        },
        {
            "short_id": "S2",
            "source_id": "doi:10.5555/ooxml-beta",
            "author": "Patel, R.",
            "authors": [{"family": "Patel", "given": "Rohan"}],
            "year": "2022",
            "title": "Flood adaptation finance",
            "publisher": "Academic Press",
            "place": "London",
            "doi": "10.5555/ooxml-beta",
            "url": "https://doi.org/10.5555/ooxml-beta",
            "reference": "Patel, R. (2022) Flood adaptation finance. London: Academic Press.",
        },
    ]


def _assert_valid_ooxml(path: Path) -> None:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        assert not any("stylesWithEffects" in name for name in names)
        content_types = zf.read("[Content_Types].xml").decode("utf-8")
        assert "stylesWithEffects" not in content_types
    result = OpenXmlValidator().validate(str(path))
    assert result.is_valid, [str(err) for err in result.errors]
    assert result.errors == []


@pytest.mark.parametrize(
    ("name", "draft", "requirements"),
    [
        (
            "essay-with-title-page",
            {
                "title": "Coastal adaptation and public finance",
                "sections": [
                    {
                        "heading": "Introduction",
                        "paragraphs": ["Coastal policy requires sustained funding [@S1]."],
                    },
                    {
                        "heading": "Financing models",
                        "paragraphs": [
                            "Public and private instruments complement each other [@S1; @S2]."
                        ],
                    },
                ],
            },
            {
                "module": "MOD1004AA",
                "question": "Coastal adaptation and public finance",
                "title_page": {
                    "required": True,
                    "fields": ["Module", "Title", "Word count"],
                },
            },
        ),
        (
            "report-with-table",
            {
                "title": "Regional flood resilience report",
                "sections": [
                    {
                        "heading": "Executive summary",
                        "paragraphs": ["This report compares adaptation options [@S1]."],
                    },
                    {
                        "heading": "Comparison",
                        "paragraphs": ["Both options show distinct trade-offs [@S1; @S2]."],
                    },
                ],
                "visuals": [
                    {
                        "kind": "table",
                        "title": "Adaptation options",
                        "after_section": "Comparison",
                        "headers": ["Option", "Evidence"],
                        "rows": [
                            ["Sea walls", "Strong"],
                            ["Green buffers", "Growing"],
                        ],
                        "source_ids": ["S1", "S2"],
                    }
                ],
            },
            {
                "module": "RPT1008AA",
                "genre": "report",
                "question": "Regional flood resilience report",
            },
        ),
        (
            "reflective-diary",
            {
                "title": "Reflective learning diary",
                "sections": [
                    {
                        "heading": "Entry 1: Initial framing",
                        "paragraphs": [
                            "Reading the urban policy literature reshaped my view [@S1]."
                        ],
                    },
                    {
                        "heading": "Entry 2: Revising assumptions",
                        "paragraphs": ["Comparing funding evidence highlighted trade-offs [@S2]."],
                    },
                ],
            },
            {
                "module": "MOD1011AA",
                "genre": "diary",
                "question": "Reflective learning diary",
            },
        ),
    ],
)
def test_render_word_produces_valid_ooxml(
    tmp_path: Path,
    name: str,
    draft: dict[str, Any],
    requirements: dict[str, Any],
) -> None:
    data = render_word(draft, _sample_sources(), requirements)
    output = tmp_path / f"{name}.docx"
    output.write_bytes(data)
    _assert_valid_ooxml(output)


def test_save_docx_strips_stale_styles_with_effects_and_passes_ooxml_audit(
    tmp_path: Path,
) -> None:
    output = tmp_path / "styled.docx"
    doc = Document()
    style_document(doc)
    add_heading(doc, "Introduction", level=1)
    paragraph(doc, "Climate policy matters (Smith, 2020).")
    add_heading(doc, "## Discussion", level=1)
    paragraph(doc, "Evidence shows clear trends.", justify=True)
    paragraph(doc, "- Point one", justify=True)
    ref = hanging_paragraph(doc)
    ref.add_run("Smith, J. (2020) Climate policy. London: Academic Press.")
    save_docx(output, doc)
    _assert_valid_ooxml(output)


def _nested_w_xml(
    root_tag: str, depth: int, inner: str, *, outer_prefix: str = "", outer_suffix: str = ""
) -> Any:
    from lxml import etree

    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    opens = "".join("<w:customXml>" for _ in range(depth))
    closes = "</w:customXml>" * depth
    xml = (
        f'<w:{root_tag} xmlns:w="{w_ns}">'
        f"{outer_prefix}{opens}{inner}{closes}{outer_suffix}"
        f"</w:{root_tag}>"
    )
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    return etree.fromstring(xml.encode("utf-8"), parser=parser)


def test_docx_primitives_xml_walkers_handle_deep_nesting_without_recursion_error() -> None:
    from essay_writer.word.docx_primitives import (
        _collect_comment_node_text,
        _collect_document_comment_anchors,
        paragraph_text,
    )

    deep_inner = "<w:r><w:t>too-deep</w:t></w:r>"
    deep_p = _nested_w_xml("p", 1500, deep_inner)
    assert paragraph_text(deep_p) == ""
    assert paragraph_text(deep_p, exclude_citation_fields=True) == ""

    deep_comment = _nested_w_xml("comment", 1500, deep_inner)
    assert _collect_comment_node_text(deep_comment) == ""

    deep_body = _nested_w_xml(
        "body",
        1500,
        '<w:commentRangeStart w:id="1"/><w:r><w:t>deep</w:t></w:r><w:commentRangeEnd w:id="1"/>',
    )
    excerpts, headings = _collect_document_comment_anchors(
        deep_body, known_ids=frozenset({"1"}), style_names={}
    )
    assert excerpts == {"1": ""}
    assert headings == {"1": ""}

    # Depth strictly within _MAX_XML_WALK_DEPTH (64) extracts unchanged.
    ok_p = _nested_w_xml("p", 20, "<w:r><w:t>nested-ok</w:t></w:r>")
    assert paragraph_text(ok_p) == "nested-ok"
    assert paragraph_text(ok_p, exclude_citation_fields=True) == "nested-ok"

    ok_comment = _nested_w_xml("comment", 20, "<w:r><w:t>comment-ok</w:t></w:r>")
    assert _collect_comment_node_text(ok_comment) == "comment-ok"

    ok_body = _nested_w_xml(
        "body",
        20,
        '<w:commentRangeStart w:id="7"/><w:r><w:t>quoted-ok</w:t></w:r><w:commentRangeEnd w:id="7"/>',
    )
    ok_excerpts, _ = _collect_document_comment_anchors(
        ok_body, known_ids=frozenset({"7"}), style_names={}
    )
    assert ok_excerpts["7"] == "quoted-ok"
