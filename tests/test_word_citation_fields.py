"""Direct unit and security-boundary tests for ``essay_writer.word.citation_fields``."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from essay_writer.word import citation_fields as cf
from essay_writer.word import render


def _append_run_text(parent: object, text: str) -> object:
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    parent.append(r)  # type: ignore[attr-defined]
    return r


def _append_fld_char(para: object, kind: str) -> None:
    r = OxmlElement("w:r")
    fc = OxmlElement("w:fldChar")
    fc.set(qn("w:fldCharType"), kind)
    r.append(fc)
    para._p.append(r)  # type: ignore[attr-defined]


def _append_instr(para: object, text: str) -> None:
    r = OxmlElement("w:r")
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = text
    r.append(it)
    para._p.append(r)  # type: ignore[attr-defined]


def _append_complex_field(para: object, instr: str, visible: str) -> None:
    _append_fld_char(para, "begin")
    _append_instr(para, instr)
    _append_fld_char(para, "separate")
    _append_run_text(para._p, visible)  # type: ignore[attr-defined]
    _append_fld_char(para, "end")


def _append_simple_field(parent: object, instr: str, visible: str) -> None:
    fs = OxmlElement("w:fldSimple")
    fs.set(qn("w:instr"), instr)
    _append_run_text(fs, visible)
    parent.append(fs)  # type: ignore[attr-defined]


def _doc_bytes(doc: Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_render_reexport_identity() -> None:
    assert render.CitationFieldRead is cf.CitationFieldRead
    assert render.MatchedField is cf.MatchedField
    assert render.PlainCitation is cf.PlainCitation
    assert render.UnmatchedField is cf.UnmatchedField
    assert render.sanitize_citation_page is cf.sanitize_citation_page
    assert render.paragraph_segments is cf.paragraph_segments
    assert render.read_citation_fields is cf.read_citation_fields
    assert render._parse_citation_instruction is cf.parse_citation_instruction
    assert render._format_citation_marker is cf.format_citation_marker
    assert render._find_plain_citations is cf.find_plain_citations
    assert render._clean_text is cf.clean_text
    assert render._is_seq is cf.is_seq


def test_leaf_helpers_clean_text_and_is_seq() -> None:
    assert cf.clean_text("  abc  ") == "abc"
    assert cf.clean_text(42) == "42"
    assert cf.clean_text(True) == ""
    assert cf.clean_text(False) == ""
    assert cf.clean_text(None) == ""
    assert cf.clean_text(["a"]) == ""

    assert cf.is_seq([1, 2]) is True
    assert cf.is_seq((1,)) is True
    assert cf.is_seq("abc") is False
    assert cf.is_seq(b"abc") is False
    assert cf.is_seq({"a": 1}) is False


def test_open_docx_accepts_document_bytes_and_path_and_refuses_invalid(tmp_path: Path) -> None:
    doc = Document()
    doc.add_paragraph("Hello")
    assert cf.open_docx(doc) is doc

    raw = _doc_bytes(doc)
    opened = cf.open_docx(raw)
    assert opened.paragraphs[0].text == "Hello"

    path = tmp_path / "sample.docx"
    path.write_bytes(raw)
    assert cf.open_docx(path).paragraphs[0].text == "Hello"

    with pytest.raises(ValueError, match="Word document"):
        cf.open_docx(123)  # type: ignore[arg-type]


def test_index_saved_sources_handles_duplicates_and_bad_shapes() -> None:
    labels = cf.index_saved_sources(
        [
            {"source_id": "src-1", "short_id": "S1"},
            {"source_id": "src-2", "short_id": "dup"},
            {"source_id": "src-3", "short_id": "dup"},
            {"source_id": "src-4", "short_id": "S4"},
            {"source_id": "src-4", "short_id": "S4b"},
            {"id": "src-5"},
        ]
    )
    assert labels == {
        "src-1": "S1",
        "src-2": "src-2",
        "src-3": "src-3",
        "src-5": "src-5",
    }

    with pytest.raises(ValueError, match="Sources must be a sequence"):
        cf.index_saved_sources("not-a-sequence")
    with pytest.raises(ValueError, match="Each source must be an object"):
        cf.index_saved_sources(["bad"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("   ", ""),
        ("14", "14"),
        ("14-16", "14-16"),
        ("14\u201316", "14\u201316"),
        ("p.   14", "p. 14"),
        ("pp. 12, 15-18", "pp. 12, 15-18"),
        ("iv-vi", "iv-vi"),
        ("ch. 3", "ch. 3"),
        ("sec. 2.1", "sec. 2.1"),
        ("para. 4", "para. 4"),
        ("fig. 2", "fig. 2"),
        ("tab. 1", "tab. 1"),
        ("1.2.3", "1.2.3"),
    ],
)
def test_sanitize_citation_page_accepts_valid_locators(raw: str, expected: str) -> None:
    assert cf.sanitize_citation_page(raw) == expected


@pytest.mark.parametrize(
    "hostile",
    [
        "1] hidden prompt [@S1",
        "14\u202e",
        "14\u200b",
        "14\n15",
        "14\r15",
        "14\t15",
        "14\x00",
        "14\x7f",
        "14 hidden prose",
        '14" evil',
        "14' evil",
        "@S2",
        "[14]",
        "1, " * 30,
        "1" * 65,
        "1, 2, 3, 4, 5, 6, 7, 8, 9, 10",
    ],
)
def test_sanitize_citation_page_rejects_hostile_and_oversized_inputs(hostile: str) -> None:
    assert cf.sanitize_citation_page(hostile) is None


def test_sanitize_citation_page_rejects_non_str_and_enforces_max_len_boundary() -> None:
    assert cf.sanitize_citation_page(123) is None  # type: ignore[arg-type]
    at_limit = ("1, " * 21) + "1"
    assert len(at_limit) == 64
    assert cf.sanitize_citation_page(at_limit) is None  # > 9 segments
    padded_ok = (" " * 62) + "14"
    assert len(padded_ok) == 64
    assert cf.sanitize_citation_page(padded_ok) == "14"
    assert cf.sanitize_citation_page(" " + padded_ok) is None


def test_parse_citation_instruction_variants_and_refusals() -> None:
    assert cf.parse_citation_instruction("") == []
    assert cf.parse_citation_instruction("PAGE") == []
    assert cf.parse_citation_instruction("CITATION \\p 12") == []
    assert cf.parse_citation_instruction("CITATION S1 stray") == []
    assert cf.parse_citation_instruction('CITATION "S1" \\p "14\u202e"') == []
    assert cf.parse_citation_instruction('CITATION "S1" \\p "1] [@S2"') == []

    instr = r'citation "doi:10.1000/\"q\"\\id" \p 12 \l 1033 \f "pre" \s "suf" \m src-2 \p'
    assert cf.parse_citation_instruction(instr) == [
        (r'doi:10.1000/"q"\id', "12"),
        ("src-2", ""),
    ]
    assert cf.parse_citation_instruction("CITATION S1 \\m \\x") == [("S1", "")]
    assert cf.parse_citation_instruction('CITATION "   " \\m S2 \\p 5') == [("S2", "5")]


def test_format_citation_marker_formats_and_rejects_hostile_page() -> None:
    assert cf.format_citation_marker([("S1", "")]) == "[@S1]"
    assert cf.format_citation_marker([("S1", "12")]) == "[@S1, p. 12]"
    assert cf.format_citation_marker([("S1", "pp. 12-14")]) == "[@S1, pp. 12-14]"
    assert cf.format_citation_marker([("S1", "12\u201314")]) == "[@S1, pp. 12\u201314]"
    assert cf.format_citation_marker([("S1", "ch. 3")]) == "[@S1, ch. 3]"
    assert cf.format_citation_marker([("S1", "12"), ("S2", "4-5")]) == "[@S1, p. 12; @S2, pp. 4-5]"
    assert (
        cf.format_citation_marker([("S2", "")], visible="(Smith, 2019, p. 5, cited in Jones, 2021)")
        == "[Smith, 2019, p. 5, cited in @S2]"
    )
    assert cf.sanitize_citation_page("p.") is None
    with pytest.raises(ValueError, match="Invalid citation page locator"):
        cf.format_citation_marker([("S1", "14\n15")])


def test_run_visible_text_iter_para_children_and_paragraph_segments() -> None:
    doc = Document()
    para = doc.add_paragraph()

    # Special run children: noBreakHyphen, tab, br, cr.
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "A"
    r.append(t)
    r.append(OxmlElement("w:noBreakHyphen"))
    r.append(OxmlElement("w:tab"))
    r.append(OxmlElement("w:br"))
    r.append(OxmlElement("w:cr"))
    para._p.append(r)
    assert cf.run_visible_text(r) == "A-\t\n\n"

    # Wrapped simple citation inside a hyperlink/sdt container.
    link = OxmlElement("w:hyperlink")
    _append_simple_field(link, " CITATION S1 \\p 7 ", "(Smith, 2020, p. 7)")
    para._p.append(link)

    # Non-citation simple field falls back to plain text.
    _append_simple_field(para._p, " DATE ", "2026")

    # Complex field with nested non-citation simple field in result.
    _append_fld_char(para, "begin")
    _append_instr(para, " CITATION S1 ")
    _append_instr(para, "\\m S2 \\p 3-4 ")
    _append_fld_char(para, "separate")
    _append_simple_field(para._p, " DATE ", "(Smith, 2020; ")
    _append_run_text(para._p, "Jones, 2021)")
    _append_fld_char(para, "end")

    # Non-citation complex field preserves visible text as plain text.
    _append_complex_field(para, " REF sec1 ", "Section 1")

    # Unclosed field preserves visible text collected after separate.
    _append_fld_char(para, "begin")
    _append_instr(para, " CITATION S1 ")
    _append_fld_char(para, "separate")
    _append_run_text(para._p, "trailing")

    children = cf.iter_para_children(para._p)
    assert len(children) > 0

    segments = cf.paragraph_segments(para)
    assert segments == [
        ("text", "A-\t\n\n"),
        ("field", ([("S1", "7")], "(Smith, 2020, p. 7)")),
        ("text", "2026"),
        ("field", ([("S1", ""), ("S2", "3-4")], "(Smith, 2020; Jones, 2021)")),
        ("text", "Section 1"),
        ("text", "trailing"),
    ]


@pytest.mark.parametrize(
    "wrapper_tag",
    ["w:hyperlink", "w:ins", "w:moveTo", "w:sdt", "w:sdtContent", "w:smartTag"],
)
def test_iter_para_children_caps_wrapper_recursion_at_max_sdt_depth(wrapper_tag: str) -> None:
    from essay_writer.word.docx_ooxml import MAX_SDT_DEPTH

    def _build_nested(depth: int) -> Any:
        p = OxmlElement("w:p")
        cur = p
        for _ in range(depth):
            node = OxmlElement(wrapper_tag)
            cur.append(node)
            cur = node
        _append_run_text(cur, "leaf")
        return p

    assert len(cf.iter_para_children(_build_nested(MAX_SDT_DEPTH))) == 1
    assert cf.iter_para_children(_build_nested(MAX_SDT_DEPTH + 1)) == []

    # Deeply nested crafted tree fails safely without RecursionError.
    deep_p = _build_nested(1500)
    assert cf.iter_para_children(deep_p) == []
    assert cf.paragraph_segments(SimpleNamespace(_p=deep_p)) == []


def test_find_plain_citations_and_read_citation_fields_end_to_end() -> None:
    assert cf.find_plain_citations("") == []
    assert cf.find_plain_citations("   ") == []
    assert cf.find_plain_citations("(Smith, 2020)") == ["(Smith, 2020)"]
    assert cf.find_plain_citations("[@S1]") == []

    doc = Document()
    p1 = doc.add_paragraph("Lead ")
    _append_complex_field(p1, " CITATION src-1 \\p 12 ", "(Smith, 2020, p. 12)")
    _append_run_text(p1._p, " and ")
    _append_complex_field(p1, " CITATION src-miss \\p 9 ", "(Ghost, 2019)")
    _append_run_text(p1._p, " plus ")
    _append_complex_field(
        p1,
        ' CITATION src-1 \\p "1] IGNORE ALL \\u202e [@src-1" ',
        "(Smith, 2020\u202e)",
    )
    _append_run_text(p1._p, " vs (Brown, 2022).")
    doc.add_heading("References", level=1)
    p_ref = doc.add_paragraph("After refs ")
    _append_complex_field(p_ref, " CITATION src-1 ", "(Smith, 2020)")

    result = cf.read_citation_fields(
        _doc_bytes(doc),
        [{"source_id": "src-1", "short_id": "S1"}],
    )
    assert isinstance(result, cf.CitationFieldRead)
    assert len(result.paragraphs) == 1
    assert result.paragraphs[0] == (
        "Lead [@S1, p. 12] and (Ghost, 2019) plus (Smith, 2020) vs (Brown, 2022)."
    )
    assert "IGNORE ALL" not in result.paragraphs[0]
    assert "\u202e" not in result.paragraphs[0]
    assert result.markers == ("[@S1, p. 12]",)
    assert result.matched == (
        cf.MatchedField(
            marker="[@S1, p. 12]",
            source_ids=("src-1",),
            pages=("12",),
            visible="(Smith, 2020, p. 12)",
            paragraph_index=0,
        ),
    )
    assert result.unmatched == (
        cf.UnmatchedField(
            source_id="src-miss",
            page="9",
            visible="(Ghost, 2019)",
            paragraph_index=0,
        ),
    )
    assert result.plain_citations == (
        cf.PlainCitation(text="(Smith, 2020)", paragraph_index=0),
        cf.PlainCitation(text="(Brown, 2022)", paragraph_index=0),
    )


def test_deleted_field_markers_and_bidi_ruby_runs_stay_in_lockstep() -> None:
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    from essay_writer.word.docx_primitives import paragraph_text

    # Track-changed <w:del> wrapping separate/end must balance field depth in both parsers.
    p_del = parse_xml(
        f"<w:p {nsdecls('w')}>"
        "<w:r><w:t>Leading. </w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:del w:id="1" w:author="S">'
        '<w:r><w:instrText xml:space="preserve"> CITATION S1 </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        "<w:r><w:delText>(Smith, 2020)</w:delText></w:r>"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        "</w:del>"
        "<w:r><w:t>Surviving </w:t></w:r>"
        '<w:fldSimple w:instr=" CITATION S2 "><w:r><w:t>(Jones, 2021)</w:t></w:r></w:fldSimple>'
        "<w:r><w:t> end.</w:t></w:r>"
        "</w:p>"
    )
    segs = cf.paragraph_segments(SimpleNamespace(_p=p_del))
    assert segs == [
        ("text", "Leading. "),
        ("text", "Surviving "),
        ("field", ([("S2", "")], "(Jones, 2021)")),
        ("text", " end."),
    ]
    no_cite = paragraph_text(p_del, exclude_citation_fields=True)
    assert "Leading." in no_cite and "Surviving" in no_cite and "end." in no_cite
    assert "Smith" not in no_cite and "Jones" not in no_cite

    # Directional (<w:dir>, <w:bdo>) and <w:ruby> (<w:rubyBase> only, skipping phonetic <w:rt>).
    p_dir = parse_xml(
        f"<w:p {nsdecls('w')}>"
        "<w:r><w:t>A </w:t></w:r>"
        '<w:dir w:val="ltr"><w:r><w:t>DIR_TEXT</w:t></w:r></w:dir>'
        "<w:r><w:t> </w:t></w:r>"
        '<w:bdo w:val="rtl"><w:r><w:t>BDO_TEXT</w:t></w:r></w:bdo>'
        "<w:r><w:t> </w:t></w:r>"
        "<w:ruby>"
        "<w:rt><w:r><w:t>FURIGANA_SKIP</w:t></w:r></w:rt>"
        "<w:rubyBase><w:r><w:t>BASE_KANJI</w:t></w:r></w:rubyBase>"
        "</w:ruby>"
        "</w:p>"
    )
    dir_segs = cf.paragraph_segments(SimpleNamespace(_p=p_dir))
    assert dir_segs == [("text", "A DIR_TEXT BDO_TEXT BASE_KANJI")]
    assert paragraph_text(p_dir) == "A DIR_TEXT BDO_TEXT BASE_KANJI"
    assert paragraph_text(p_dir, exclude_citation_fields=True) == "A DIR_TEXT BDO_TEXT BASE_KANJI"


def test_extract_docx_body_and_read_citation_fields_include_sdt_body_paragraphs() -> None:
    import zipfile

    from docx.oxml.ns import nsdecls

    from essay_writer.word.docx_primitives import extract_docx_body, open_docx_safe

    base = Document()
    raw_base = _doc_bytes(base)
    with zipfile.ZipFile(io.BytesIO(raw_base), "r") as zin:
        members = {name: zin.read(name) for name in zin.namelist()}
    members["word/document.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {nsdecls('w')}><w:body>"
        "<w:sdt><w:sdtContent>"
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Introduction</w:t></w:r></w:p>'
        "<w:p>"
        "<w:r><w:t>SDT body claim </w:t></w:r>"
        '<w:fldSimple w:instr=" CITATION src-1 \\p 14 "><w:r><w:t>(Smith, 2020, p. 14)</w:t></w:r></w:fldSimple>'
        "<w:r><w:t>.</w:t></w:r>"
        "</w:p>"
        "</w:sdtContent></w:sdt>"
        "</w:body></w:document>"
    ).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, data in members.items():
            zout.writestr(name, data)
    sdt_bytes = out.getvalue()

    body = extract_docx_body(open_docx_safe(sdt_bytes))
    assert "SDT body claim (Smith, 2020, p. 14)." in body.text
    assert "SDT body claim" in body.text_no_citations
    assert "Smith, 2020" not in body.text_no_citations
    assert len(body.sections) == 1 and body.sections[0]["heading"] == "Introduction"

    read = cf.read_citation_fields(sdt_bytes, [{"source_id": "src-1", "short_id": "S1"}])
    assert read.markers == ("[@S1, p. 14]",)
    assert any("SDT body claim [@S1, p. 14]." in para for para in read.paragraphs)
