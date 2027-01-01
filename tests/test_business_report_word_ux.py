"""Tests for business-report Word tables, bullet lists, and referencing-style notices."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from essay_writer.brief.assignment_gate import read_assignment
from essay_writer.brief.brief_checks import before_word
from essay_writer.word.render import render_word
from essay_writer.workspace.paths import essay_dir


def _sample_sources() -> list[dict[str, Any]]:
    return [
        {
            "source_id": "doi:10.1000/strait",
            "short_id": "S1",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "container": "Maritime Policy",
            "volume": "12",
            "issue": "3",
            "pages": "10-18",
            "doi": "10.1000/strait",
            "authors": [{"family": "Smith", "given": "J."}],
        },
        {
            "source_id": "doi:10.1000/delays",
            "short_id": "S2",
            "author": "Jones, A.",
            "year": "2021",
            "title": "Maritime delays",
            "container": "Port Economics",
            "volume": "4",
            "issue": "1",
            "pages": "22-30",
            "doi": "10.1000/delays",
            "authors": [{"family": "Jones", "given": "A."}],
        },
    ]


def _extract_citation_instructions(element: Any) -> list[str]:
    return [el.text for el in element.iter(qn("w:instrText")) if el.text and "CITATION" in el.text]


def _body_element_order(doc: Document) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for child in doc.element.body:
        if child.tag == qn("w:p"):
            text = "".join(t.text or "" for t in child.iter(qn("w:t"))).strip()
            if text:
                items.append(("p", text))
        elif child.tag == qn("w:tbl"):
            items.append(("tbl", ""))
    return items


def test_render_word_styled_table_with_headers_rows_and_cell_citations() -> None:
    sources = _sample_sources()
    draft = {
        "title": "Corridor Risk Report",
        "sections": [
            {
                "heading": "Findings",
                "paragraphs": ["Volatility rises during peak disruption [@S1]."],
            }
        ],
        "tables": [
            {
                "label": "Table 1. Corridor disruption metrics",
                "source_line": "Source: Adapted from Smith (2020) and Jones (2021).",
                "headers": ["Indicator", "Observed impact", "Evidence"],
                "rows": [
                    ["Freight volatility", "High", "Peak spikes [@S1]"],
                    ["Port queuing", "+14%", "Delay cost [@S2, p. 24]"],
                ],
            }
        ],
    }
    req = {"module": "BUS7001AA", "page_layout": {"body_pt": 11, "heading_pt": 14}}
    data = render_word(draft, sources, req)
    doc = Document(io.BytesIO(data))

    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    assert len(tbl.rows) == 3
    assert len(tbl.columns) == 3

    assert [cell.text for cell in tbl.rows[0].cells] == [
        "Indicator",
        "Observed impact",
        "Evidence",
    ]
    assert doc.styles["Normal"].font.name == "Arial"
    assert doc.styles["Normal"].font.size == Pt(11)
    for cell in tbl.rows[0].cells:
        runs = [r for r in cell.paragraphs[0].runs if r.text]
        assert runs
        assert all(r.bold is True for r in runs)
        assert all(r.font.name is None for r in runs)
        assert all(r.font.size is None for r in runs)
    assert tbl.rows[0]._tr.find(f"{qn('w:trPr')}/{qn('w:tblHeader')}") is not None

    row1 = [cell.text for cell in tbl.rows[1].cells]
    row2 = [cell.text for cell in tbl.rows[2].cells]
    assert row1[:2] == ["Freight volatility", "High"]
    assert "(Smith, 2020)" in row1[2]
    assert "[@S1]" not in row1[2]
    assert row2[:2] == ["Port queuing", "+14%"]
    assert "(Jones, 2021, p. 24)" in row2[2]
    assert "[@S2" not in row2[2]

    for row in tbl.rows[1:]:
        for cell in row.cells:
            runs = [r for r in cell.paragraphs[0].runs if r.text]
            assert runs
            assert all(r.bold is None for r in runs)
            assert all(r.font.name is None for r in runs)
            assert all(r.font.size is None for r in runs)

    tbl_cites = _extract_citation_instructions(tbl._tbl)
    assert any("doi:10.1000/strait" in instr for instr in tbl_cites)
    assert any("doi:10.1000/delays" in instr and '"24"' in instr for instr in tbl_cites)

    # S2 was cited only inside the table cell and must appear in References.
    all_paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    assert any("Jones, A. (2021)" in text for text in all_paras)

    # Caption above table, source line below table.
    order = _body_element_order(doc)
    cap_idx = order.index(("p", "Table 1. Corridor disruption metrics"))
    tbl_idx = order.index(("tbl", ""))
    src_idx = order.index(("p", "Source: Adapted from Smith (2020) and Jones (2021)."))
    assert cap_idx < tbl_idx < src_idx


def test_render_word_table_backwards_compat_and_rows_only() -> None:
    sources = _sample_sources()
    caption_only = {
        "title": "Caption Only",
        "sections": [{"heading": "Intro", "paragraphs": ["Summary [@S1]."]}],
        "tables": [{"label": "Table 1. Summary", "source_line": "Source: Smith (2020)."}],
    }
    doc_caption = Document(io.BytesIO(render_word(caption_only, sources, {"module": "BUS7001AA"})))
    assert len(doc_caption.tables) == 0
    texts = [p.text.strip() for p in doc_caption.paragraphs if p.text.strip()]
    assert "Table 1. Summary" in texts
    assert "Source: Smith (2020)." in texts

    rows_only = {
        "title": "Rows Only",
        "sections": [{"heading": "Intro", "paragraphs": ["Summary [@S1]."]}],
        "tables": [
            {
                "label": "Table 1. Raw matrix",
                "rows": [["Option A", "Low risk"], ["Option B", "Medium risk"]],
            }
        ],
    }
    doc_rows = Document(io.BytesIO(render_word(rows_only, sources, {"module": "BUS7001AA"})))
    assert len(doc_rows.tables) == 1
    assert len(doc_rows.tables[0].rows) == 2
    assert [c.text for c in doc_rows.tables[0].rows[0].cells] == ["Option A", "Low risk"]


@pytest.mark.parametrize(
    "bad_table",
    [
        {"label": "Table 1", "headers": "not-a-list"},
        {"label": "Table 1", "headers": []},
        {"label": "Table 1", "headers": ["   "]},
        {"label": "Table 1", "headers": ["Metric", 123]},
        {"label": "Table 1", "rows": "not-a-list"},
        {"label": "Table 1", "rows": []},
        {"label": "Table 1", "rows": ["not-a-row"]},
        {"label": "Table 1", "rows": [[]]},
        {"label": "Table 1", "rows": [["ok", 42]]},
        {"label": "Table 1", "headers": ["A", "B"], "rows": [["only-one"]]},
        {"label": "Table 1", "rows": [["A", "B"], ["only-one"]]},
        {"label": "Table 1", "headers": ["A"], "rows": [["Unknown [@S99]"]]},
    ],
)
def test_render_word_refuses_malformed_table_structures(bad_table: dict[str, Any]) -> None:
    draft = {
        "title": "Bad Table",
        "sections": [{"heading": "Intro", "paragraphs": ["Body [@S1]."]}],
        "tables": [bad_table],
    }
    with pytest.raises(ValueError):
        render_word(draft, _sample_sources(), {"module": "BUS7001AA"})


def test_render_word_bullet_lists_and_non_bullet_preservation() -> None:
    sources = _sample_sources()
    draft = {
        "title": "Strategic Recommendations",
        "sections": [
            {
                "heading": "Recommendations",
                "paragraphs": [
                    "Management should prioritise three actions:",
                    "- Dual-source critical inputs [@S1].",
                    "* Expand regional buffer stock [@S2, p. 25].",
                    "• Audit tier-two supplier lead times with @S1.",
                    "## Subheading stays heading",
                    "---",
                    "- - -",
                    "-5% margin decline is ordinary prose.",
                    "*Emphasis* at the start stays ordinary prose.",
                ],
            }
        ],
    }
    req = {"module": "BUS7004AA", "page_layout": {"body_pt": 12, "heading_pt": 14, "justify": True}}
    doc = Document(io.BytesIO(render_word(draft, sources, req)))

    bullets = [p for p in doc.paragraphs if p.style.name == "List Bullet"]
    assert len(bullets) == 3
    assert bullets[0].text == "Dual-source critical inputs (Smith, 2020)."
    assert bullets[1].text == "Expand regional buffer stock (Jones, 2021, p. 25)."
    assert bullets[2].text == "Audit tier-two supplier lead times with Smith (2020)."
    assert doc.styles["List Bullet"].font.name == "Arial"
    assert doc.styles["List Bullet"].font.size == Pt(12)
    for para in bullets:
        assert para.paragraph_format.line_spacing == 1.5
        runs = [r for r in para.runs if r.text]
        assert runs
        assert all(r.font.name is None for r in runs)
        assert all(r.font.size is None for r in runs)
        assert _extract_citation_instructions(para._p)

    headings = [p for p in doc.paragraphs if p.style.name == "Heading 2"]
    assert [h.text for h in headings] == ["Subheading stays heading"]

    normal_paras = [p for p in doc.paragraphs if p.style.name == "Normal"]
    normal_texts = [p.text for p in normal_paras]
    assert "Management should prioritise three actions:" in normal_texts
    assert "---" in normal_texts
    assert "- - -" in normal_texts
    assert "-5% margin decline is ordinary prose." in normal_texts
    assert "Emphasis at the start stays ordinary prose." in normal_texts
    emphasis_para = next(
        p for p in normal_paras if p.text == "Emphasis at the start stays ordinary prose."
    )
    assert [(r.text, r.italic) for r in emphasis_para.runs if r.text] == [
        ("Emphasis", True),
        (" at the start stays ordinary prose.", None),
    ]


@pytest.mark.parametrize(
    ("brief_text", "expected_style"),
    [
        (
            "Genre: report\nQuestion: Evaluate firm strategy.\nReferencing: APA 6th edition.\n",
            "APA 6th",
        ),
        (
            "Genre: report\nQuestion: Evaluate firm strategy.\nReferencing style: Chicago.\n",
            "Chicago",
        ),
        (
            "Genre: essay\nQuestion: Evaluate corporate governance.\n"
            "All citations must follow MLA 9th edition.\n",
            "MLA",
        ),
        (
            "Genre: report\nQuestion: Evaluate logistics automation.\n"
            "Use IEEE referencing throughout.\n",
            "IEEE",
        ),
        (
            "Genre: report\nQuestion: Evaluate health-system procurement.\n"
            "Referencing: Vancouver.\n",
            "Vancouver",
        ),
        (
            "Genre: essay\nQuestion: Evaluate competition law remedies.\n"
            "Follow OSCOLA for legal citations.\n",
            "OSCOLA",
        ),
        (
            "Genre: report\nQuestion: Analyse the Harvard Business Review case on Zara.\n"
            "Referencing: APA 6th.\n",
            "APA 6th",
        ),
    ],
)
def test_non_harvard_referencing_style_notice_positive(
    workspace: Path, brief_text: str, expected_style: str
) -> None:
    module = "BUS7010AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief_text, encoding="utf-8")

    record = read_assignment(module)
    notice = record.get("referencing_style_notice")
    assert isinstance(notice, str) and notice.strip()
    assert expected_style.casefold() in notice.casefold()
    assert "apa 7th edition" in notice.casefold()

    view = before_word(
        module,
        [{"heading": "Introduction", "body": "Body text."}],
        acknowledged_sections=False,
        acknowledged_contradiction=False,
        acknowledged_simulation=False,
        exclude_citations=False,
    )
    assert not any(b.get("code") == "referencing-style-notice" for b in view["blockers"])
    style_notes = [n for n in view["notes"] if n.get("code") == "referencing-style-notice"]
    assert len(style_notes) == 1
    assert expected_style.casefold() in str(style_notes[0]["reason"]).casefold()
    assert "apa 7th edition" in str(style_notes[0]["reason"]).casefold()


@pytest.mark.parametrize(
    "brief_text",
    [
        "Genre: report\nQuestion: Evaluate firm strategy.\nReferencing: Harvard.\n",
        "Genre: report\nQuestion: Evaluate firm strategy.\nReferencing: APA 7th edition.\n",
        "Genre: report\nQuestion: Evaluate firm strategy.\nUse APA 7 for all citations.\n",
        (
            "Genre: report\nQuestion: Analyse the Harvard Business Review case on Zara.\n"
            "Referencing: APA 7th.\n"
        ),
        "Genre: report\nQuestion: Evaluate firm strategy.\nWord count: 2,000 words.\n",
        "Genre: report\nQuestion: Evaluate firm strategy.\nReferencing: Harvard or APA 7th.\n",
        "Genre: report\nQuestion: Evaluate firm strategy.\nUse Harvard/APA referencing.\n",
        (
            "Genre: report\n"
            "Question: Compare retail growth in Chicago and Vancouver.\n"
            "References should include market data from Vancouver and firms operating in Chicago.\n"
        ),
        (
            "Genre: report\n"
            "Question: Evaluate IEEE 802.11 adoption in automated warehouses.\n"
            "Word count: 2,000 words.\n"
        ),
    ],
)
def test_non_harvard_referencing_style_notice_negative(workspace: Path, brief_text: str) -> None:
    module = "BUS7011AA"
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "brief.md").write_text(brief_text, encoding="utf-8")

    record = read_assignment(module)
    assert "referencing_style_notice" not in record

    view = before_word(
        module,
        [{"heading": "Introduction", "body": "Body text."}],
        acknowledged_sections=False,
        acknowledged_contradiction=False,
        acknowledged_simulation=False,
        exclude_citations=False,
    )
    assert not any(n.get("code") == "referencing-style-notice" for n in view["notes"])
    assert not any(b.get("code") == "referencing-style-notice" for b in view["blockers"])


def test_daily_mode_omits_referencing_style_notice(workspace: Path) -> None:
    record = read_assignment("BUS7012AA")
    assert record["active"] is False
    assert "referencing_style_notice" not in record
