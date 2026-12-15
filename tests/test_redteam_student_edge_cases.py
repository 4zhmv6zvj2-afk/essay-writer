"""Permanent regression tests for realistic student-facing Red-Team bug fixes."""

from __future__ import annotations

import hashlib
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

from essay_writer.brief.assignment_gate import (
    _brief_without_scheme,
    _format_of,
    _highest_band,
    _scheme_in_brief,
    numeric_band,
)
from essay_writer.brief.cover_spec import (
    blocked_identity_keys_from_record,
    title_page_spec,
)
from essay_writer.brief.diary import entry_count, named_entries
from essay_writer.citations.cite_open import _printed_numbers
from essay_writer.citations.harvard import HarvardCatalog, ReferenceDocument
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    WordBand,
)
from essay_writer.domain.manuscript_codec import extract_citation_anchors
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.word.render import paragraph_segments, render_word
from essay_writer.word.writing_sheet import (
    DRAFT_PLACEHOLDER,
    GUIDE_END_MARKER,
    GUIDE_START_MARKER,
    extract_writing_sheet,
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_paragraph_segments_preserves_word_moveto_and_sdt_citations() -> None:
    doc = Document()
    para = doc.add_paragraph()
    xml = parse_xml(
        f"<w:p {nsdecls('w')}>"
        "<w:r><w:t>Before </w:t></w:r>"
        "<w:moveTo><w:r><w:t>MOVED SENTENCE </w:t></w:r></w:moveTo>"
        "<w:sdt><w:sdtContent><w:r><w:t>(Smith, 2023)</w:t></w:r></w:sdtContent></w:sdt>"
        "<w:r><w:t> after.</w:t></w:r>"
        "</w:p>"
    )
    para._p.getparent().replace(para._p, xml)
    segs = paragraph_segments(doc.paragraphs[0])
    combined = "".join(str(val) for kind, val in segs if kind == "text")
    assert "MOVED SENTENCE" in combined
    assert "(Smith, 2023)" in combined


def test_writing_sheet_keeps_enter_inherited_shading_and_strips_dictate_placeholder(
    tmp_path: Path,
) -> None:
    doc = Document()
    doc.add_heading("Introduction", level=1)
    g1 = doc.add_paragraph(GUIDE_START_MARKER)
    shd1 = OxmlElement("w:shd")
    shd1.set(qn("w:fill"), "F2F4F7")
    g1._p.get_or_add_pPr().append(shd1)

    g2 = doc.add_paragraph(GUIDE_END_MARKER)
    shd2 = OxmlElement("w:shd")
    shd2.set(qn("w:fill"), "F2F4F7")
    g2._p.get_or_add_pPr().append(shd2)

    # Simulate Microsoft Word copying guide shading onto the student's Enter-created paragraph.
    student_p = doc.add_paragraph("My real student draft written right after the guide.")
    shd3 = OxmlElement("w:shd")
    shd3.set(qn("w:fill"), "F2F4F7")
    student_p._p.get_or_add_pPr().append(shd3)

    # Simulate clicking Dictate on the placeholder line without deleting it first.
    doc.add_paragraph(f"{DRAFT_PLACEHOLDER} Urban transport policy must prioritise buses.")

    sheet_path = tmp_path / "writing-sheet.docx"
    doc.save(str(sheet_path))
    extracted = extract_writing_sheet(sheet_path)
    paras = extracted["sections"][0]["paragraphs"]
    assert "My real student draft written right after the guide." in paras
    assert "Urban transport policy must prioritise buses." in paras
    assert all(DRAFT_PLACEHOLDER not in p for p in paras)


def test_word_import_honours_edited_or_deleted_citation_fields_and_unheaded_page_breaks(
    tmp_path: Path,
) -> None:
    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                "S1", "Transit Study", ("Jane Smith",), "2023", printed_pages=("14", "22")
            ),
            EvidenceRecord("S2", "Equity Study", ("Alex Jones",), "2024", printed_pages=("10",)),
        )
    )
    contract = AssignmentContract(
        brief_sha256=_sha256("brief"),
        rubric_sha256=None,
        genre="essay",
        question="Evaluate regional policy.",
        word_band=WordBand(500, 3000, 1500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=(),
        rubric_criteria=(),
        gather_floor=2,
    )

    # 1. Render a Word CITATION field, then simulate a student editing visible text in Word.
    rendered = render_word(
        {
            "title": "Transit Policy",
            "sections": [
                {"heading": "Introduction", "paragraphs": ["Policy shifted [@S1, p. 14]."]},
                {"heading": "Discussion", "paragraphs": ["Deleted cite stays gone [@S1]."]},
            ],
        },
        [
            {"id": "S1", "author": "Smith, J.", "year": "2023", "title": "Transit Study"},
            {"id": "S2", "author": "Jones, A.", "year": "2024", "title": "Equity Study"},
        ],
        {"title": "Transit Policy", "module_code": "POL301"},
    )
    edited_path = tmp_path / "edited-fields.docx"
    edited_path.write_bytes(rendered)
    doc = Document(str(edited_path))
    for p in doc.paragraphs:
        if "Policy shifted" in p.text:
            for t_el in p._p.iter(qn("w:t")):
                if t_el.text and "Smith, 2023" in t_el.text:
                    t_el.text = "(Smith, 2023, p. 22; Jones, 2024)"
        if "Deleted cite stays gone" in p.text:
            for t_el in p._p.iter(qn("w:t")):
                if t_el.text and "Smith, 2023" in t_el.text:
                    t_el.text = ""
    doc.save(str(edited_path))

    imported = import_edited_word_manuscript(
        edited_path,
        sequence_id="POL301-2",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
    )
    sec0 = " ".join(u.text for p in imported.manuscript.sections[0].paragraphs for u in p)
    sec1 = " ".join(u.text for p in imported.manuscript.sections[1].paragraphs for u in p)
    anchors0 = {(a.source_id, a.page) for a in extract_citation_anchors(sec0)}
    assert ("S1", "22") in anchors0
    assert ("S2", None) in anchors0
    assert extract_citation_anchors(sec1) == ()

    # 2. Unheaded essay with a page break must NOT strip body paragraphs as a cover page.
    unheaded = Document()
    unheaded.add_paragraph(
        "First full analytical body paragraph examining transport policy (Smith, 2023)."
    )
    unheaded.add_paragraph(
        "Second full analytical body paragraph evaluating equity impacts (Jones, 2024)."
    )
    unheaded.add_page_break()
    unheaded.add_paragraph("Third paragraph after page break.")
    unheaded_path = tmp_path / "unheaded.docx"
    unheaded.save(str(unheaded_path))
    res_unheaded = import_edited_word_manuscript(
        unheaded_path,
        sequence_id="POL301-3",
        contract=contract,
        evidence=evidence,
        parent_manuscript=None,
    )
    full_body = " ".join(
        u.text for sec in res_unheaded.manuscript.sections for para in sec.paragraphs for u in para
    )
    assert "First full analytical body paragraph" in full_body
    assert "Second full analytical body paragraph" in full_body
    assert "Third paragraph after page break." in full_body


def test_harvard_comma_organisations_book_editions_and_edited_chapters() -> None:
    sources = [
        {
            "id": "s1",
            "author": "Department for Environment, Food and Rural Affairs",
            "year": "2024",
            "title": "Air quality report",
        },
        {
            "id": "b1",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Research Methods",
            "edition": "2nd edition",
            "place": "London",
            "publisher": "SAGE",
        },
        {
            "id": "ch1",
            "author": "Jane Smith",
            "year": "2020",
            "title": "Memory in classrooms",
            "container": "Handbook of Educational Psychology",
            "edition": "3rd ed.",
            "place": "London",
            "publisher": "Routledge",
            "pages": "45-62",
        },
    ]
    cat = HarvardCatalog.from_sources(sources)
    assert (
        cat.cite({"source_id": "s1"})
        == "(Department for Environment, Food and Rural Affairs, 2024)"
    )
    entries = cat.reference_entries()
    assert entries[0].source_id == "s1"  # Sorted under D, not E!
    assert "2nd edn." in next(e.text for e in entries if e.source_id == "b1")
    ch_line = next(e.text for e in entries if e.source_id == "ch1")
    assert "3rd edn." in ch_line and "London: Routledge" in ch_line
    report = cat.verify(ReferenceDocument.from_entries(entries))
    assert report.ok, report.misses


def test_pdf_printed_pages_survive_jstor_cover_and_sentence_case_headers() -> None:
    jstor_pages = [
        "JSTOR Download Cover\nPage 1 of 5\nTerms and Conditions",
        "341\nBody text on journal page 341.",
        "342\nBody text on journal page 342.",
        "343\nBody text on journal page 343.",
        "344\nBody text on journal page 344.",
    ]
    jstor_nums = _printed_numbers(jstor_pages, None)
    for page in ("341", "342", "343", "344"):
        assert page in jstor_nums

    running_head_pages = [
        "Article Title\nBody text\n140",
        "Artificial intelligence in higher education 141\nBody text on page 141.",
        "142 J. Smith\nBody text on page 142.",
        "Artificial intelligence in higher education 143\nBody text on page 143.",
    ]
    rh_nums = _printed_numbers(running_head_pages, None)
    assert set(("140", "141", "142", "143")).issubset(set(rh_nums))


def test_anonymous_marking_diary_and_uk_percent_mark_scheme_fixes() -> None:
    # 1. Anonymous marking never leaks student name on "anonymously marked", "module name", "tutor name", or "omit your name".
    brief_anon = (
        "All submissions are anonymously marked.\n"
        "Title page: Module code, module name, assignment title, student number, tutor name, word count.\n"
        "Module code: BUS201\n"
    )
    spec = title_page_spec(brief_anon)
    assert spec["name"] == "forbidden"
    assert "name" not in spec["fields"]
    record = {
        "title_page": spec,
        "module_code": "BUS201",
        "title": "Operations Strategy",
        "registration_number": "12345678",
        "student_name": "Jane Doe",
    }
    pack = {"student_name": "Jane Doe", "registration_number": "12345678"}
    assert "student_name" in blocked_identity_keys_from_record(record, pack)

    assert (
        title_page_spec("Title page: Module code, word count. Please omit your name.")["name"]
        == "forbidden"
    )
    assert (
        title_page_spec("Title page: Student ID, module code. Do not state your name.")["name"]
        == "forbidden"
    )

    # 2. Reflective diary: no cross-sentence hijack; supports • bullets, indented lines, and "6 weekly entries".
    diary_a = (
        "Title: Reflective Diary\n"
        "Write one entry for each workshop. Total word count: 2,000 words.\n\n"
        "Workshops:\n"
        "\u2022 Workshop 1: Ethics\n"
        "  Reflect on key tensions.\n"
        "\u2022 Workshop 2: Leadership\n"
        "  Evaluate trade-offs.\n"
    )
    assert named_entries(diary_a) == ["Workshop 1: Ethics", "Workshop 2: Leadership"]
    assert entry_count("Submit 6 weekly entries during placement.") == 6
    assert entry_count("Submit ten entries across the term.") == 10

    # 3. UK % grade bands, blank line after ## Mark Scheme, and Format: 2,500-word essay.
    assert numeric_band("70%+") == (70.5, "70+")
    assert numeric_band("70% - 100%") == (100.0, "70-100")
    rubric_pct = (
        "| Criterion | 70%+ (First) | 60-69% (2:1) | 50-59% (2:2) |\n"
        "| --- | --- | --- | --- |\n"
        "| Analysis | Critical synthesis | Strong | Sound |\n"
    )
    assert _highest_band(rubric_pct) == "70+"

    md_brief = (
        "Format: 2,500-word essay\n"
        "Question: Evaluate UK fiscal policy since 2020.\n\n"
        "## Mark Scheme\n\n"
        "- First Class (70%+): Critical synthesis and original argument.\n"
        "- Upper Second (60-69%): Clear analysis with strong evidence.\n"
    )
    assert _format_of(md_brief) == "essay"
    assert "First Class" in _scheme_in_brief(md_brief)
    assert "First Class" not in _brief_without_scheme(md_brief)
