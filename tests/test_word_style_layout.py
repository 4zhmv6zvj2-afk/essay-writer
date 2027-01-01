"""Tests for style-driven Word (.docx) document layout, typography, field locks, and tables."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt
from lxml import etree
from openxml_audit import OpenXmlValidator

from camp_cite import DocumentLayout, get_style
from essay_writer.brief.cover_spec import layout_spec
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    ManuscriptIR,
    SectionIR,
    WordBand,
)
from essay_writer.engine.compiler import _build_word_requirements
from essay_writer.word.citation_fields import read_citation_fields
from essay_writer.word.docx_primitives import font, style_document
from essay_writer.word.render import render_word, render_word_document
from essay_writer.workspace.paths import essay_dir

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


def _rich_draft() -> dict[str, Any]:
    return {
        "title": "Resilient Maritime Corridors",
        "sections": [
            {
                "section_id": "sec-1",
                "heading": "Introduction",
                "paragraphs": [
                    "Global shipping lanes remain exposed to cascading delays [@S1, p. 104].",
                    "## Regional Bottlenecks",
                    "### Port Queuing Dynamics",
                    "- Buffer inventory absorbs short shocks [@S1].",
                    "- Dual-sourcing lowers tail risk [@S2, p. 25].",
                ],
            }
        ],
        "tables": [
            {
                "section_id": "sec-1",
                "label": "Table 1. Disruption indicators",
                "headers": ["Indicator", "Impact", "Evidence"],
                "rows": [
                    ["Freight volatility", "High", "Peak disruption [@S1]"],
                    ["Port queuing", "+14%", "Delay cost [@S2, p. 24]"],
                ],
                "caption": "Summary of corridor stress indicators.",
                "source_note": "Source: Adapted from [@S1] and [@S2].",
            }
        ],
    }


def _zip_xml_root(docx_bytes: bytes, member: str) -> etree._Element:
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        raw = zf.read(member)
    return etree.fromstring(raw)


def _assert_valid_ooxml_bytes(tmp_path: Path, name: str, docx_bytes: bytes) -> None:
    out = tmp_path / name
    out.write_bytes(docx_bytes)
    with zipfile.ZipFile(out) as zf:
        for member in zf.namelist():
            if member.endswith((".xml", ".rels")):
                etree.fromstring(zf.read(member))
    result = OpenXmlValidator().validate(str(out))
    assert result.is_valid, [str(err) for err in result.errors]
    assert result.errors == []


def test_camp_cite_document_layout_defaults() -> None:
    apa = get_style("apa7").metadata.document_layout
    assert apa == DocumentLayout(
        paper_size="letter",
        margin_cm=2.54,
        line_spacing=2.0,
        font_name="Arial",
        body_pt=11,
        heading_sizes_pt=(11, 11, 11),
        heading_alignments=("center", "left", "left"),
        heading_italics=(False, False, True),
        table_style="academic_rules",
    )

    expected_harvard = DocumentLayout(
        paper_size="a4",
        margin_cm=2.54,
        line_spacing=1.5,
        font_name="Arial",
        body_pt=12,
        heading_sizes_pt=(14, 13, 12),
        heading_alignments=("left", "left", "left"),
        heading_italics=(False, False, True),
        table_style="academic_rules",
    )
    assert get_style("harvard_ctr").metadata.document_layout == expected_harvard
    assert get_style("harvard_au").metadata.document_layout == expected_harvard


def test_apa7_word_defaults_layout_styles_spacing_and_clean_runs(tmp_path: Path) -> None:
    data = render_word(
        _rich_draft(),
        _sample_sources(),
        {"module": "PSY7001AA", "referencing_style": "apa7"},
    )
    _assert_valid_ooxml_bytes(tmp_path, "apa7_defaults.docx", data)
    doc = Document(io.BytesIO(data))

    sec = doc.sections[0]
    assert sec.page_width == Inches(8.5)
    assert sec.page_height == Inches(11)
    assert sec.left_margin == Inches(1)
    assert sec.right_margin == Inches(1)
    assert sec.top_margin == Inches(1)
    assert sec.bottom_margin == Inches(1)

    normal = doc.styles["Normal"]
    assert normal.font.name == "Arial"
    assert normal.font.size == Pt(11)
    assert normal.paragraph_format.line_spacing == 2.0
    assert normal.paragraph_format.widow_control is True

    h1 = doc.styles["Heading 1"]
    h2 = doc.styles["Heading 2"]
    h3 = doc.styles["Heading 3"]
    assert (h1.font.size, h2.font.size, h3.font.size) == (Pt(11), Pt(11), Pt(11))
    assert (
        h1.paragraph_format.alignment,
        h2.paragraph_format.alignment,
        h3.paragraph_format.alignment,
    ) == (WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT)
    assert (h1.font.italic, h2.font.italic, h3.font.italic) == (None, None, True)
    for style in (h1, h2, h3):
        assert style.font.name == "Arial"
        assert style.font.bold is True
        assert style.paragraph_format.keep_with_next is True
        assert style.paragraph_format.keep_together is True
        rpr = style._element.find(qn("w:rPr"))
        assert rpr is not None
        rfonts = rpr.find(qn("w:rFonts"))
        assert rfonts is not None
        assert rfonts.get(qn("w:ascii")) == "Arial"
        assert rfonts.get(qn("w:hAnsi")) == "Arial"
        assert rfonts.get(qn("w:cs")) == "Arial"
        assert rfonts.get(qn("w:asciiTheme")) is None
        color = rpr.find(qn("w:color"))
        assert color is not None and color.get(qn("w:val")) == "000000"
        assert color.get(qn("w:themeColor")) is None
        sz_cs = rpr.find(qn("w:szCs"))
        assert sz_cs is not None and sz_cs.get(qn("w:val")) == "22"

    for list_style_name in ("List Bullet", "List Number"):
        ls = doc.styles[list_style_name]
        assert ls.font.name == "Arial"
        assert ls.font.size == Pt(11)
        assert ls.paragraph_format.line_spacing == 2.0

    body_para = next(p for p in doc.paragraphs if "Global shipping lanes" in p.text)
    bullet_para = next(p for p in doc.paragraphs if p.style.name == "List Bullet")
    label_para = next(p for p in doc.paragraphs if p.text.startswith("Table 1."))
    caption_para = next(p for p in doc.paragraphs if "Summary of corridor" in p.text)
    source_para = next(p for p in doc.paragraphs if p.text.startswith("Source: Adapted"))
    ref_heading = next(p for p in doc.paragraphs if p.text == "References")
    ref_entry = next(p for p in doc.paragraphs if "Smith, J." in p.text and "101" in p.text)
    for para in (
        body_para,
        bullet_para,
        label_para,
        caption_para,
        source_para,
        ref_heading,
        ref_entry,
    ):
        assert para.paragraph_format.line_spacing == 2.0

    assert label_para.paragraph_format.keep_with_next is True

    for para in (body_para, bullet_para, ref_entry):
        rpr_nodes = para._p.findall(f".//{{{_W_NS}}}rPr")
        for rpr in rpr_nodes:
            assert rpr.find(qn("w:rFonts")) is None
            assert rpr.find(qn("w:sz")) is None
            assert rpr.find(qn("w:color")) is None

    doc_root = _zip_xml_root(data, "word/document.xml")
    footer_root = _zip_xml_root(data, "word/footer1.xml")
    for root in (doc_root, footer_root):
        for tag in ("b", "i"):
            for el in root.findall(f".//{{{_W_NS}}}{tag}"):
                assert el.get(qn("w:val")) not in {"0", "false"}


@pytest.mark.parametrize("style_id", ["harvard_ctr", "harvard_au"])
def test_harvard_word_defaults_a4_1_5_spacing_and_tiered_headings(
    tmp_path: Path, style_id: str
) -> None:
    data = render_word(
        _rich_draft(),
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": style_id},
    )
    _assert_valid_ooxml_bytes(tmp_path, f"{style_id}_defaults.docx", data)
    doc = Document(io.BytesIO(data))

    sec = doc.sections[0]
    assert round(sec.page_width.mm, 1) == 210.0
    assert round(sec.page_height.mm, 1) == 297.0
    assert sec.left_margin == Cm(2.54)
    assert sec.right_margin == Cm(2.54)
    assert sec.top_margin == Cm(2.54)
    assert sec.bottom_margin == Cm(2.54)

    assert doc.styles["Normal"].font.name == "Arial"
    assert doc.styles["Normal"].font.size == Pt(12)
    assert doc.styles["Normal"].paragraph_format.line_spacing == 1.5

    h1 = doc.styles["Heading 1"]
    h2 = doc.styles["Heading 2"]
    h3 = doc.styles["Heading 3"]
    assert (h1.font.size, h2.font.size, h3.font.size) == (Pt(14), Pt(13), Pt(12))
    assert (
        h1.paragraph_format.alignment,
        h2.paragraph_format.alignment,
        h3.paragraph_format.alignment,
    ) == (WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT)
    assert (h1.font.italic, h2.font.italic, h3.font.italic) == (None, None, True)

    body_para = next(p for p in doc.paragraphs if "Global shipping lanes" in p.text)
    ref_entry = next(p for p in doc.paragraphs if "Smith, J" in p.text and "101" in p.text)
    assert body_para.paragraph_format.line_spacing == 1.5
    assert ref_entry.paragraph_format.line_spacing == 1.5


def test_explicit_page_layout_overrides_style_defaults(tmp_path: Path) -> None:
    data = render_word(
        _rich_draft(),
        _sample_sources(),
        {
            "module": "PSY7001AA",
            "referencing_style": "apa7",
            "page_layout": {
                "paper_size": "a4",
                "margin_cm": 3.0,
                "font_name": "Times New Roman",
                "line_spacing": 1.5,
                "body_pt": 12,
                "heading_pt": 14,
                "table_style": "grid",
            },
        },
    )
    _assert_valid_ooxml_bytes(tmp_path, "apa7_overridden.docx", data)
    doc = Document(io.BytesIO(data))

    sec = doc.sections[0]
    assert round(sec.page_width.mm, 1) == 210.0
    assert round(sec.page_height.mm, 1) == 297.0
    assert round(sec.left_margin.cm, 2) == 3.0
    assert doc.styles["Normal"].font.name == "Times New Roman"
    assert doc.styles["Normal"].font.size == Pt(12)
    assert doc.styles["Heading 1"].font.name == "Times New Roman"
    assert doc.styles["Heading 1"].font.size == Pt(14)

    body_para = next(p for p in doc.paragraphs if "Global shipping lanes" in p.text)
    ref_entry = next(p for p in doc.paragraphs if "Smith, J" in p.text and "101" in p.text)
    assert body_para.paragraph_format.line_spacing == 1.5
    assert ref_entry.paragraph_format.line_spacing == 1.5
    assert doc.tables[0].style.name == "Table Grid"


def test_citation_fields_are_locked_and_round_trip(tmp_path: Path) -> None:
    sources = _sample_sources()
    data = render_word(
        _rich_draft(),
        sources,
        {"module": "PSY7001AA", "referencing_style": "apa7"},
    )
    doc_root = _zip_xml_root(data, "word/document.xml")

    begin_nodes = [
        el
        for el in doc_root.findall(f".//{{{_W_NS}}}fldChar")
        if el.get(qn("w:fldCharType")) == "begin"
    ]
    assert len(begin_nodes) >= 5
    for node in begin_nodes:
        assert node.get(qn("w:fldLock")) == "true"

    out = tmp_path / "locked_cites.docx"
    out.write_bytes(data)
    read_back = read_citation_fields(out, sources)
    assert len(read_back.matched) >= 3
    assert read_back.unmatched == ()
    assert any(
        m.source_ids == ("doi:10.1000/alpha",) and m.pages == ("104",) for m in read_back.matched
    )
    assert any(
        m.source_ids == ("doi:10.1000/beta",) and m.pages == ("25",) for m in read_back.matched
    )


@pytest.mark.parametrize(
    ("case_name", "draft", "first_expected"),
    [
        (
            "heading-first",
            {
                "title": "Heading First",
                "sections": [{"heading": "Overview", "paragraphs": ["Body [@S1]."]}],
            },
            "Overview",
        ),
        (
            "body-first",
            {
                "title": "Body First",
                "sections": [{"heading": "", "paragraphs": ["Opening prose [@S1]."]}],
            },
            "Opening prose (Smith, 2020).",
        ),
        (
            "bullet-first",
            {
                "title": "Bullet First",
                "sections": [{"heading": "", "paragraphs": ["- First bullet [@S1]."]}],
            },
            "First bullet (Smith, 2020).",
        ),
        (
            "visual-first",
            {
                "title": "Visual First",
                "sections": [{"heading": "", "paragraphs": [""]}],
                "tables": [
                    {
                        "label": "Table 1. Standalone",
                        "headers": ["A", "B"],
                        "rows": [["1", "2"]],
                    }
                ],
            },
            "Table 1. Standalone",
        ),
        (
            "references-only",
            {
                "title": "References Only",
                "sections": [{"heading": "", "paragraphs": [""]}],
                "references_markdown": ["Smith, J. (2020) Supply chain resilience."],
            },
            "References",
        ),
    ],
)
def test_cover_uses_page_break_before_latch_not_empty_br(
    tmp_path: Path,
    case_name: str,
    draft: dict[str, Any],
    first_expected: str,
) -> None:
    data = render_word(
        draft,
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml_bytes(tmp_path, f"cover_{case_name}.docx", data)
    doc_root = _zip_xml_root(data, "word/document.xml")

    page_breaks = [
        br for br in doc_root.findall(f".//{{{_W_NS}}}br") if br.get(qn("w:type")) == "page"
    ]
    assert page_breaks == []

    doc = Document(io.BytesIO(data))
    first_content = next(p for p in doc.paragraphs if p.text.strip() == first_expected)
    assert first_content.paragraph_format.page_break_before is True


def test_academic_three_line_table_xml_and_full_width(tmp_path: Path) -> None:
    data = render_word(
        _rich_draft(),
        _sample_sources(),
        {"module": "BUS7001AA", "referencing_style": "harvard_ctr"},
    )
    _assert_valid_ooxml_bytes(tmp_path, "academic_table.docx", data)
    doc = Document(io.BytesIO(data))
    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    tbl_pr = tbl._tbl.find(qn("w:tblPr"))
    assert tbl_pr is not None

    sec = doc.sections[0]
    expected_twips = round(
        (int(sec.page_width) - int(sec.left_margin) - int(sec.right_margin)) / 635
    )
    tbl_w = tbl_pr.find(qn("w:tblW"))
    assert tbl_w is not None
    assert tbl_w.get(qn("w:type")) == "dxa"
    assert abs(int(tbl_w.get(qn("w:w")) or "0") - expected_twips) <= 2

    tbl_mar = tbl_pr.find(qn("w:tblCellMar"))
    assert tbl_mar is not None
    for side in ("top", "left", "bottom", "right"):
        assert tbl_mar.find(qn(f"w:{side}")) is not None

    borders = tbl_pr.find(qn("w:tblBorders"))
    assert borders is not None
    top = borders.find(qn("w:top"))
    bottom = borders.find(qn("w:bottom"))
    inside_h = borders.find(qn("w:insideH"))
    left = borders.find(qn("w:left"))
    right = borders.find(qn("w:right"))
    inside_v = borders.find(qn("w:insideV"))
    assert top is not None and top.get(qn("w:sz")) == "8" and top.get(qn("w:color")) == "333333"
    assert (
        bottom is not None
        and bottom.get(qn("w:sz")) == "8"
        and bottom.get(qn("w:color")) == "333333"
    )
    assert (
        inside_h is not None
        and inside_h.get(qn("w:sz")) == "4"
        and inside_h.get(qn("w:color")) == "CCCCCC"
    )
    assert left is not None and left.get(qn("w:val")) == "none"
    assert right is not None and right.get(qn("w:val")) == "none"
    assert inside_v is not None and inside_v.get(qn("w:val")) == "none"

    for row_idx, row in enumerate(tbl.rows):
        tr_pr = row._tr.find(qn("w:trPr"))
        assert tr_pr is not None
        assert tr_pr.find(qn("w:cantSplit")) is not None
        if row_idx == 0:
            assert tr_pr.find(qn("w:tblHeader")) is not None
            for cell in row.cells:
                tc_borders = cell._tc.find(f"{qn('w:tcPr')}/{qn('w:tcBorders')}")
                assert tc_borders is not None
                hb = tc_borders.find(qn("w:bottom"))
                assert (
                    hb is not None
                    and hb.get(qn("w:sz")) == "6"
                    and hb.get(qn("w:color")) == "333333"
                )


def test_footer_page_field_has_separate_and_cached_value_and_no_false_bold_italic() -> None:
    essay_bytes = render_word(_rich_draft(), _sample_sources(), {"module": "BUS7001AA"})
    footer_root = _zip_xml_root(essay_bytes, "word/footer1.xml")
    fld_types = [
        el.get(qn("w:fldCharType")) for el in footer_root.findall(f".//{{{_W_NS}}}fldChar")
    ]
    assert fld_types == ["begin", "separate", "end"]
    instr_texts = [el.text for el in footer_root.findall(f".//{{{_W_NS}}}instrText")]
    assert any(txt and "PAGE" in txt for txt in instr_texts)
    cached_texts = [el.text for el in footer_root.findall(f".//{{{_W_NS}}}t")]
    assert "1" in cached_texts

    aux_doc = Document()
    style_document(aux_doc)
    p = aux_doc.add_paragraph()
    font(p.add_run("Plain auxiliary prose"), 12)
    buf = io.BytesIO()
    aux_doc.save(buf)
    aux_doc_root = _zip_xml_root(buf.getvalue(), "word/document.xml")
    aux_footer_root = _zip_xml_root(buf.getvalue(), "word/footer1.xml")
    assert [
        el.get(qn("w:fldCharType")) for el in aux_footer_root.findall(f".//{{{_W_NS}}}fldChar")
    ] == ["begin", "separate", "end"]
    assert "1" in [el.text for el in aux_footer_root.findall(f".//{{{_W_NS}}}t")]
    for tag in ("b", "i"):
        for el in aux_doc_root.findall(f".//{{{_W_NS}}}{tag}"):
            assert el.get(qn("w:val")) not in {"0", "false"}


def _docx_part_digests(docx_bytes: bytes) -> list[tuple[str, str]]:
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as archive:
        return [
            (info.filename, hashlib.sha256(archive.read(info.filename)).hexdigest())
            for info in archive.infolist()
        ]


def test_render_word_is_deterministic_across_runs() -> None:
    first_bytes, first_count = render_word_document(
        _rich_draft(),
        _sample_sources(),
        {"module": "PSY7001AA", "referencing_style": "apa7"},
    )
    second_bytes, second_count = render_word_document(
        _rich_draft(),
        _sample_sources(),
        {"module": "PSY7001AA", "referencing_style": "apa7"},
    )
    assert first_count == second_count
    first_parts = _docx_part_digests(first_bytes)
    second_parts = _docx_part_digests(second_bytes)
    assert any(name == "word/document.xml" for name, _digest in first_parts)
    assert first_parts == second_parts


@pytest.mark.parametrize(
    ("brief_text", "expected"),
    [
        (
            "Format: A4 paper, Times New Roman, double-spaced.",
            {"paper_size": "a4", "font_name": "Times New Roman", "line_spacing": 2.0},
        ),
        (
            "Paper size: US Letter. Font: Calibri. Line spacing: 1.5.",
            {"paper_size": "letter", "font_name": "Calibri", "line_spacing": 1.5},
        ),
        (
            "Use 8.5 x 11 inches page size with Georgia 12pt font and 2.0 line spacing.",
            {"paper_size": "letter", "font_name": "Georgia", "line_spacing": 2.0},
        ),
        (
            "Submit in Arial with 1.5-spaced body text on Letter size pages.",
            {"paper_size": "letter", "font_name": "Arial", "line_spacing": 1.5},
        ),
    ],
)
def test_layout_parser_positive_cases(brief_text: str, expected: dict[str, Any]) -> None:
    parsed = layout_spec(brief_text)
    assert {key: parsed.get(key) for key in expected} == expected


@pytest.mark.parametrize(
    "negative_brief",
    [
        "Do not double-space your bibliography or body text.",
        "Avoid Times New Roman; please use plain readable prose.",
        "Never use Calibri and do not use A4 paper.",
        "Write a formal cover letter addressed to the board of directors.",
        "Case study: economic reform in the Republic of Georgia and Atlanta, Georgia.",
        "Use single spacing rather than 1.5 line spacing or 2.0 line spacing.",
        "Do not submit on US Letter paper; standard online text box only.",
    ],
)
def test_layout_parser_negative_context_guards(negative_brief: str) -> None:
    parsed = layout_spec(negative_brief)
    assert "paper_size" not in parsed
    assert "font_name" not in parsed
    assert "line_spacing" not in parsed


def test_vnext_compiler_merges_persisted_brief_layout_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_WORKSPACE", str(tmp_path))
    seq_id = "PSY7001AA-1"
    brief_dir = essay_dir(seq_id)
    brief_dir.mkdir(parents=True, exist_ok=True)
    (brief_dir / "brief.md").write_text(
        "Module code: PSY7001AA\n"
        "Formatting: A4 paper, Times New Roman, 1.5 line spacing, 3 cm margins.\n"
        "Question: Evaluate supply chain resilience.\n",
        encoding="utf-8",
    )

    manuscript = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256="b" * 64,
        title="Supply Chain Resilience",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Introduction",
                heading_locked_by_outline=False,
                paragraphs=(),
            ),
        ),
    )
    contract = AssignmentContract(
        brief_sha256="c" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate supply chain resilience.",
        word_band=WordBand(min_words=900, max_words=1100, target_words=1000),
        cover_spec=CoverSpec(required_fields=("title",), layout_justified=True),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=5,
        referencing_style="apa7",
    )

    req = _build_word_requirements(seq_id, manuscript, contract)
    layout = req["page_layout"]
    assert layout["paper_size"] == "a4"
    assert layout["font_name"] == "Times New Roman"
    assert layout["line_spacing"] == 1.5
    assert layout["margin_cm"] == 3.0
    assert layout["justify"] is True

    rendered = Document(io.BytesIO(render_word(_rich_draft(), _sample_sources(), req)))
    assert round(rendered.sections[0].page_width.mm, 1) == 210.0
    assert round(rendered.sections[0].left_margin.cm, 2) == 3.0
    assert rendered.styles["Normal"].font.name == "Times New Roman"
    body_para = next(p for p in rendered.paragraphs if "Global shipping lanes" in p.text)
    assert body_para.paragraph_format.line_spacing == 1.5
    assert body_para.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
