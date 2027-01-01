"""Tests for Word body inline Markdown emphasis, blockquotes, and numbered lists."""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches
from lxml import etree
from openxml_audit import OpenXmlValidator

from essay_writer.citations.textutil import WORD
from essay_writer.word.citation_fields import read_citation_fields
from essay_writer.word.render import (
    count_rendered_word_breakdown,
    render_word,
    render_word_document,
)

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _sample_sources() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "doi:10.1000/alpha",
            "short_id": "S1",
            "author": "Smith, J.",
            "authors": [{"family": "Smith", "given": "Jane"}],
            "year": "2020",
            "title": "Supply chain resilience",
            "container": "Journal of Operations",
            "volume": "14",
            "issue": "2",
            "pages": "101-118",
            "doi": "10.1000/alpha",
        },
        {
            "source_id": "doi:10.1000/beta",
            "short_id": "S2",
            "author": "Jones, A.",
            "authors": [{"family": "Jones", "given": "Alex"}],
            "year": "2021",
            "title": "Maritime freight delays",
            "container": "Port Economics",
            "volume": "4",
            "issue": "1",
            "pages": "22-30",
            "doi": "10.1000/beta",
        },
    ]


def _zip_xml_root(docx_bytes: bytes, member: str) -> etree._Element:
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        raw = zf.read(member)
    return etree.fromstring(raw)


def _assert_valid_ooxml(tmp_path: Path, name: str, docx_bytes: bytes) -> None:
    out = tmp_path / name
    out.write_bytes(docx_bytes)
    with zipfile.ZipFile(out) as zf:
        for member in zf.namelist():
            if member.endswith((".xml", ".rels")):
                etree.fromstring(zf.read(member))
    result = OpenXmlValidator().validate(str(out))
    assert result.is_valid, [str(err) for err in result.errors]
    assert result.errors == []


def _styled_runs(para: Any) -> list[tuple[str, bool | None, bool | None]]:
    return [(r.text, r.bold, r.italic) for r in para.runs if r.text]


def _assert_no_false_bold_italic_or_inline_fonts(docx_bytes: bytes, paras: list[Any]) -> None:
    assert paras
    for para in paras:
        for rpr in para._p.findall(f".//{{{_W_NS}}}rPr"):
            assert rpr.find(qn("w:rFonts")) is None
            assert rpr.find(qn("w:sz")) is None
            assert rpr.find(qn("w:color")) is None
    doc_root = _zip_xml_root(docx_bytes, "word/document.xml")
    for tag in ("b", "i"):
        for el in doc_root.findall(f".//{{{_W_NS}}}{tag}"):
            assert el.get(qn("w:val")) not in {"0", "false"}


def _locked_citation_begins(element: Any) -> list[Any]:
    return [
        el
        for el in element.findall(f".//{{{_W_NS}}}fldChar")
        if el.get(qn("w:fldCharType")) == "begin"
    ]


def test_body_inline_markdown_bold_italic_and_bold_italic_xml_and_clean_runs(
    tmp_path: Path,
) -> None:
    draft = {
        "title": "Inline Markdown Formatting",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Analysis",
                "paragraphs": [
                    "Evidence shows **strong resilience**, *gradual recovery*, and ***critical urgency***.",
                    "Nested **bold with *italic* inside** and *italic with **bold** inside* work.",
                    "Split ***bold italic** then italic* and ***bold italic* then bold** work.",
                    "Punctuation (**bold.**) and (*italic*) and “**quoted**” render cleanly.",
                    "研究显示**重点**与*斜体*以及***加粗斜体***和**“核心”**均有效。",
                ],
            }
        ],
    }
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "PSY7001AA", "referencing_style": "apa7"},
    )
    _assert_valid_ooxml(tmp_path, "inline_markdown.docx", data)
    doc = Document(io.BytesIO(data))

    p1 = next(p for p in doc.paragraphs if "Evidence shows" in p.text)
    assert p1.text == "Evidence shows strong resilience, gradual recovery, and critical urgency."
    assert "*" not in p1.text
    assert _styled_runs(p1) == [
        ("Evidence shows ", None, None),
        ("strong resilience", True, None),
        (", ", None, None),
        ("gradual recovery", None, True),
        (", and ", None, None),
        ("critical urgency", True, True),
        (".", None, None),
    ]

    p2 = next(p for p in doc.paragraphs if p.text.startswith("Nested"))
    assert p2.text == "Nested bold with italic inside and italic with bold inside work."
    assert "*" not in p2.text
    assert _styled_runs(p2) == [
        ("Nested ", None, None),
        ("bold with ", True, None),
        ("italic", True, True),
        (" inside", True, None),
        (" and ", None, None),
        ("italic with ", None, True),
        ("bold", True, True),
        (" inside", None, True),
        (" work.", None, None),
    ]

    p_split = next(p for p in doc.paragraphs if p.text.startswith("Split "))
    assert p_split.text == "Split bold italic then italic and bold italic then bold work."
    assert "*" not in p_split.text
    assert _styled_runs(p_split) == [
        ("Split ", None, None),
        ("bold italic", True, True),
        (" then italic", None, True),
        (" and ", None, None),
        ("bold italic", True, True),
        (" then bold", True, None),
        (" work.", None, None),
    ]

    p3 = next(p for p in doc.paragraphs if p.text.startswith("Punctuation"))
    assert p3.text == "Punctuation (bold.) and (italic) and “quoted” render cleanly."
    assert "*" not in p3.text
    assert any(text == "bold." and bold is True for text, bold, _ in _styled_runs(p3))
    assert any(text == "italic" and italic is True for text, _, italic in _styled_runs(p3))
    assert any(text == "quoted" and bold is True for text, bold, _ in _styled_runs(p3))

    p4 = next(p for p in doc.paragraphs if "研究显示" in p.text)
    assert p4.text == "研究显示重点与斜体以及加粗斜体和“核心”均有效。"
    assert "*" not in p4.text
    assert any(text == "重点" and bold is True for text, bold, _ in _styled_runs(p4))
    assert any(text == "斜体" and italic is True for text, _, italic in _styled_runs(p4))
    assert any(
        text == "加粗斜体" and bold is True and italic is True
        for text, bold, italic in _styled_runs(p4)
    )
    assert any(text == "“核心”" and bold is True for text, bold, _ in _styled_runs(p4))

    _assert_no_false_bold_italic_or_inline_fonts(data, [p1, p2, p3, p4])


def test_inline_markdown_preserves_unmatched_stars_math_urls_and_underscores(
    tmp_path: Path,
) -> None:
    draft = {
        "title": "Literal Preservation",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Literals",
                "paragraphs": [
                    "Math 2 * 3 = 6 and 2 * 3 * 4 stays literal.",
                    "Loose stars a* b, foo * bar, and p < 0.05* and p < 0.01** stay literal.",
                    "URLs https://example.com/a_b*c and https://example.com/a*b*c stay intact.",
                    "Bold URL **https://example.com/a_b*c** keeps internal star.",
                    "Mixed 2 * 3 = 6 is **exact** while a* b stays literal.",
                    "Identifiers snake_case, __init__, and _underscores_ stay verbatim.",
                ],
            }
        ],
    }
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml(tmp_path, "literals.docx", data)
    doc = Document(io.BytesIO(data))

    normal_texts = [p.text for p in doc.paragraphs if p.style.name == "Normal"]
    assert "Math 2 * 3 = 6 and 2 * 3 * 4 stays literal." in normal_texts
    assert "Loose stars a* b, foo * bar, and p < 0.05* and p < 0.01** stay literal." in normal_texts
    assert (
        "URLs https://example.com/a_b*c and https://example.com/a*b*c stay intact." in normal_texts
    )
    assert "Identifiers snake_case, __init__, and _underscores_ stay verbatim." in normal_texts

    mixed_para = next(p for p in doc.paragraphs if p.text.startswith("Mixed 2 * 3"))
    assert mixed_para.text == "Mixed 2 * 3 = 6 is exact while a* b stays literal."
    assert _styled_runs(mixed_para) == [
        ("Mixed 2 * 3 = 6 is ", None, None),
        ("exact", True, None),
        (" while a* b stays literal.", None, None),
    ]

    bold_url_para = next(p for p in doc.paragraphs if p.text.startswith("Bold URL "))
    assert bold_url_para.text == "Bold URL https://example.com/a_b*c keeps internal star."
    assert any(
        text == "https://example.com/a_b*c" and bold is True and italic is None
        for text, bold, italic in _styled_runs(bold_url_para)
    )


def test_inline_markdown_citations_inside_emphasis_render_and_lock(tmp_path: Path) -> None:
    sources = _sample_sources()
    draft = {
        "title": "Citations Inside Emphasis",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Evidence",
                "paragraphs": [
                    "**Strong finding [@S1, p. 104]** and *secondary evidence [@S2]*.",
                    "***Combined emphasis [@S1]*** reinforces the argument.",
                    "**Smith** [@S1] demonstrated resilience under pressure.",
                    "**Smith [@S1]** also noted recovery lags.",
                ],
            }
        ],
    }
    data = render_word(
        draft,
        sources,
        {"module": "PSY7001AA", "referencing_style": "apa7"},
    )
    _assert_valid_ooxml(tmp_path, "cites_in_emphasis.docx", data)
    doc = Document(io.BytesIO(data))

    p1 = next(p for p in doc.paragraphs if "Strong finding" in p.text)
    assert p1.text == "Strong finding (Smith, 2020, p. 104) and secondary evidence (Jones, 2021)."
    assert "*" not in p1.text
    assert "[@S" not in p1.text
    runs_p1 = _styled_runs(p1)
    assert any("(Smith, 2020, p. 104)" in text and bold is True for text, bold, _ in runs_p1)
    assert any("(Jones, 2021)" in text and italic is True for text, _, italic in runs_p1)

    p2 = next(p for p in doc.paragraphs if "Combined emphasis" in p.text)
    assert p2.text == "Combined emphasis (Smith, 2020) reinforces the argument."
    assert "*" not in p2.text
    assert any(
        "(Smith, 2020)" in text and bold is True and italic is True
        for text, bold, italic in _styled_runs(p2)
    )

    p3 = next(p for p in doc.paragraphs if "demonstrated resilience" in p.text)
    assert p3.text == "Smith (2020) demonstrated resilience under pressure."
    assert "*" not in p3.text

    p4 = next(p for p in doc.paragraphs if "noted recovery lags" in p.text)
    assert p4.text == "Smith (2020) also noted recovery lags."
    assert "*" not in p4.text

    begins = _locked_citation_begins(p1._p) + _locked_citation_begins(p2._p)
    assert len(begins) == 3
    for node in begins:
        assert node.get(qn("w:fldLock")) == "true"

    out = tmp_path / "cites_in_emphasis.docx"
    read_back = read_citation_fields(out, sources)
    assert len(read_back.matched) == 5
    assert read_back.unmatched == ()

    ref_entry = next(p for p in doc.paragraphs if "Journal of Operations" in p.text)
    assert any(
        "Journal of Operations" in text and italic is True
        for text, _, italic in _styled_runs(ref_entry)
    )


def test_inline_markdown_composes_with_bold_headings_table_headers_and_visual_labels(
    tmp_path: Path,
) -> None:
    draft = {
        "title": "Composition Test",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "The *Impact* of Buffers",
                "paragraphs": ["Overview [@S1]."],
            }
        ],
        "tables": [
            {
                "section_id": "sec-1",
                "label": "Table 1. *Corridor* risk metrics",
                "headers": ["*Metric*", "Observation"],
                "rows": [["**Lead time**", "*Elevated* [@S2, p. 24]"]],
            }
        ],
    }
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml(tmp_path, "composition.docx", data)
    doc = Document(io.BytesIO(data))

    heading = next(p for p in doc.paragraphs if p.style.name == "Heading 1")
    assert heading.text == "The Impact of Buffers"
    assert "*" not in heading.text
    assert any(text == "Impact" and italic is True for text, _, italic in _styled_runs(heading))

    label = next(p for p in doc.paragraphs if p.text.startswith("Table 1."))
    assert label.text == "Table 1. Corridor risk metrics"
    assert _styled_runs(label) == [
        ("Table 1. ", True, None),
        ("Corridor", True, True),
        (" risk metrics", True, None),
    ]

    tbl = doc.tables[0]
    header_cell_p = tbl.rows[0].cells[0].paragraphs[0]
    assert header_cell_p.text == "Metric"
    assert _styled_runs(header_cell_p) == [("Metric", True, True)]

    data_cell_0 = tbl.rows[1].cells[0].paragraphs[0]
    data_cell_1 = tbl.rows[1].cells[1].paragraphs[0]
    assert _styled_runs(data_cell_0) == [("Lead time", True, None)]
    assert data_cell_1.text == "Elevated (Jones, 2021, p. 24)"
    assert any(
        text == "Elevated" and italic is True for text, _, italic in _styled_runs(data_cell_1)
    )

    _assert_no_false_bold_italic_or_inline_fonts(
        data, [heading, label, header_cell_p, data_cell_0, data_cell_1]
    )


@pytest.mark.parametrize(
    ("style_id", "expected_spacing"),
    [("apa7", 2.0), ("harvard_ctr", 1.5)],
)
def test_blockquote_renders_plain_academic_half_inch_indent_with_citations_and_emphasis(
    tmp_path: Path,
    style_id: str,
    expected_spacing: float,
) -> None:
    sources = _sample_sources()
    draft = {
        "title": "Blockquote Layout",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Literature",
                "paragraphs": [
                    "Smith articulated the mechanism clearly:",
                    "> Supply chains absorb **moderate shocks** when *regional buffers* exist [@S1, p. 104].",
                    ">Direct quote without leading space [@S2].",
                    "> > Nested angle bracket quote.",
                    "> First quoted line.\n> Second quoted line.",
                ],
            }
        ],
    }
    data = render_word(
        draft,
        sources,
        {"module": "PSY7001AA", "referencing_style": style_id},
    )
    _assert_valid_ooxml(tmp_path, f"blockquote_{style_id}.docx", data)
    doc = Document(io.BytesIO(data))

    q1 = next(p for p in doc.paragraphs if "Supply chains absorb" in p.text)
    q2 = next(p for p in doc.paragraphs if "Direct quote without leading space" in p.text)
    q3 = next(p for p in doc.paragraphs if "Nested angle bracket quote." in p.text)
    q4 = next(p for p in doc.paragraphs if "First quoted line." in p.text)

    assert (
        q1.text
        == "Supply chains absorb moderate shocks when regional buffers exist (Smith, 2020, p. 104)."
    )
    assert q2.text == "Direct quote without leading space (Jones, 2021)."
    assert q3.text == "Nested angle bracket quote."
    assert q4.text == "First quoted line.\nSecond quoted line."

    for qpara in (q1, q2, q3, q4):
        assert not qpara.text.startswith(">")
        assert "*" not in qpara.text
        assert qpara.style.name == "Normal"
        assert qpara.paragraph_format.left_indent == Inches(0.5)
        assert qpara.paragraph_format.line_spacing == expected_spacing
        assert qpara._p.find(f"{qn('w:pPr')}/{qn('w:pBdr')}") is None

    assert any(text == "moderate shocks" and bold is True for text, bold, _ in _styled_runs(q1))
    assert any(
        text == "regional buffers" and italic is True for text, _, italic in _styled_runs(q1)
    )

    begins = _locked_citation_begins(q1._p) + _locked_citation_begins(q2._p)
    assert len(begins) == 2
    for node in begins:
        assert node.get(qn("w:fldLock")) == "true"

    read_back = read_citation_fields(tmp_path / f"blockquote_{style_id}.docx", sources)
    assert len(read_back.matched) == 2
    assert read_back.unmatched == ()


def test_blockquote_negative_context_guards_keep_ordinary_prose_unindented(
    tmp_path: Path,
) -> None:
    draft = {
        "title": "Non-Blockquote Angle Brackets",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Findings",
                "paragraphs": [
                    "Efficiency > 90% and p > 0.05 stay ordinary body prose.",
                    "Values > baseline remain unindented.",
                    ">",
                    ">   ",
                    ">>>",
                ],
            }
        ],
    }
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml(tmp_path, "blockquote_negative_guards.docx", data)
    doc = Document(io.BytesIO(data))

    heading_idx = next(i for i, p in enumerate(doc.paragraphs) if p.style.name == "Heading 1")
    body_paras = doc.paragraphs[heading_idx + 1 :]
    assert [p.text for p in body_paras] == [
        "Efficiency > 90% and p > 0.05 stay ordinary body prose.",
        "Values > baseline remain unindented.",
        ">",
        ">",
        ">>>",
    ]
    for para in body_paras:
        assert para.style.name == "Normal"
        assert para.paragraph_format.left_indent is None
        assert para._p.find(f"{qn('w:pPr')}/{qn('w:ind')}") is None


def test_numbered_list_renders_list_number_style_with_citations_and_emphasis_and_guards(
    tmp_path: Path,
) -> None:
    sources = _sample_sources()
    draft = {
        "title": "Numbered Steps",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Recommendations",
                "paragraphs": [
                    "1. Establish **dual-source** contracts [@S1].",
                    "2) Monitor *port queuing* thresholds [@S2, p. 25].",
                    "10. Review buffer targets quarterly.",
                    "1.5% margin decline stays ordinary prose.",
                    "1.NoSpace stays ordinary prose.",
                ],
            }
        ],
    }
    data = render_word(
        draft,
        sources,
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml(tmp_path, "numbered_list.docx", data)
    doc = Document(io.BytesIO(data))

    numbered = [p for p in doc.paragraphs if p.style.name == "List Number"]
    assert len(numbered) == 3
    assert numbered[0].text == "Establish dual-source contracts (Smith, 2020)."
    assert numbered[1].text == "Monitor port queuing thresholds (Jones, 2021, p. 25)."
    assert numbered[2].text == "Review buffer targets quarterly."

    for para in numbered:
        assert para.paragraph_format.line_spacing == 1.5
        assert "*" not in para.text

    assert any(
        text == "dual-source" and bold is True for text, bold, _ in _styled_runs(numbered[0])
    )
    assert any(
        text == "port queuing" and italic is True for text, _, italic in _styled_runs(numbered[1])
    )

    begins = _locked_citation_begins(numbered[0]._p) + _locked_citation_begins(numbered[1]._p)
    assert len(begins) == 2
    for node in begins:
        assert node.get(qn("w:fldLock")) == "true"

    normal_texts = [p.text for p in doc.paragraphs if p.style.name == "Normal"]
    assert "1.5% margin decline stays ordinary prose." in normal_texts
    assert "1.NoSpace stays ordinary prose." in normal_texts


@pytest.mark.parametrize(
    ("case_name", "opening_para", "expected_text"),
    [
        (
            "blockquote-first",
            "> Opening academic quotation [@S1].",
            "Opening academic quotation (Smith, 2020).",
        ),
        (
            "numbered-first",
            "1. First numbered step [@S1].",
            "First numbered step (Smith, 2020).",
        ),
    ],
)
def test_cover_page_break_before_applies_to_leading_blockquote_and_numbered_list(
    tmp_path: Path,
    case_name: str,
    opening_para: str,
    expected_text: str,
) -> None:
    draft = {
        "title": "Unheaded Opening",
        "sections": [{"heading": "", "paragraphs": [opening_para]}],
    }
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml(tmp_path, f"cover_{case_name}.docx", data)
    doc_root = _zip_xml_root(data, "word/document.xml")
    page_breaks = [
        br for br in doc_root.findall(f".//{{{_W_NS}}}br") if br.get(qn("w:type")) == "page"
    ]
    assert page_breaks == []

    doc = Document(io.BytesIO(data))
    first_content = next(p for p in doc.paragraphs if p.text.strip() == expected_text)
    assert first_content.paragraph_format.page_break_before is True


@pytest.mark.parametrize("exclude_citations", [False, True])
def test_count_rendered_word_breakdown_excludes_list_prefixes_quotes_and_emphasis_markers(
    exclude_citations: bool,
) -> None:
    sources = _sample_sources()
    draft = {
        "title": "Word Count Parity",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Body",
                "paragraphs": [
                    "> **Strong** quote from *Smith*'s un**believ**able **high**-risk study [@S1].",
                    "1. First **key** action [@S2, p. 25].",
                    "2) *Second* step for **AI**.",
                    "- Bullet item with ***triple*** emphasis.",
                ],
            }
        ],
    }
    req = {
        "module": "BUS7001AA",
        "referencing_style": "harvard_ctr",
        "exclude_in_text_citations": exclude_citations,
    }
    total, breakdown = count_rendered_word_breakdown(draft, sources, req)
    docx_bytes, rendered_count = render_word_document(draft, sources, req)
    assert total == rendered_count
    assert breakdown == {"sec-1": total}

    expected = 19 if exclude_citations else 25
    assert total == expected

    if not exclude_citations:
        doc = Document(io.BytesIO(docx_bytes))
        heading_idx = next(i for i, p in enumerate(doc.paragraphs) if p.style.name == "Heading 1")
        ref_idx = next(i for i, p in enumerate(doc.paragraphs) if p.text == "References")
        body_paras = doc.paragraphs[heading_idx + 1 : ref_idx]
        assert len(body_paras) == 4
        docx_word_count = sum(len(WORD.findall(p.text)) for p in body_paras)
        assert total == docx_word_count


def test_adversarial_20k_asterisks_linear_time_no_redos() -> None:
    adversarial_paragraphs = [
        "*a " * 6700,
        "a* " * 6700,
        "**a*b " * 3400,
        "*" * 20000,
    ]
    draft = {
        "title": "Adversarial Stress",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Stress",
                "paragraphs": adversarial_paragraphs,
            }
        ],
    }
    start_cpu = time.process_time()
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    elapsed_cpu = time.process_time() - start_cpu
    assert elapsed_cpu < 0.5, f"Adversarial emphasis parsing took {elapsed_cpu:.3f}s CPU time"

    doc = Document(io.BytesIO(data))
    rendered_bodies = [p.text for p in doc.paragraphs if len(p.text) >= 15000]
    assert len(rendered_bodies) == 4
