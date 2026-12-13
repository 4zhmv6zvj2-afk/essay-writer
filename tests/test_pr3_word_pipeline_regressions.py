"""Regression tests for PR 3 (fix/word-pipeline-p0s) across src/essay_writer/word/."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches
from helpers import (
    ESSAY,
    TOPIC,
    card_digest_for,
    mark_stage7_edited,
    open_sequence,
    plant_saved_draft,
    plant_stage6_pass,
    report_sections,
    write_upload,
)

from essay_writer.citations import cite_open
from essay_writer.research import saved_sources
from essay_writer.research.research import essay_research_summary
from essay_writer.word import (
    docx_primitives,
    draft_record,
    essay_draft,
    gates,
    reference_gates,
    review,
    review_state,
    validate,
    word,
)
from essay_writer.workspace.durable import write_json
from essay_writer.workspace.paths import essay_dir, uploads_dir, work_dir
from essay_writer.workspace.state import load_state, save_state

QUESTION = "How do maritime chokepoints constrain corridor throughput?"


def _write_brief(module: str = ESSAY, body: str | None = None) -> None:
    folder = essay_dir(module)
    folder.mkdir(parents=True, exist_ok=True)
    text = body or (
        f"Module code: {module}\nGenre: report\nQuestion: {QUESTION}\nLength: 200 words.\n"
    )
    (folder / "brief.md").write_text(text, encoding="utf-8")


def _extract_citation_instrs(doc: Document) -> list[str]:
    instrs: list[str] = []
    for el in doc.element.body.iter(qn("w:instrText")):
        if el.text and "CITATION" in el.text.upper():
            instrs.append(el.text.strip())
    return instrs


def _append_citation_field(para: Any, source_id: str, visible: str) -> None:
    for kind, text in (
        ("begin", None),
        (None, f' CITATION "{source_id}" \\p "" '),
        ("separate", None),
    ):
        el = OxmlElement("w:fldChar" if kind else "w:instrText")
        el.set(qn("w:fldCharType" if kind else "xml:space"), kind or "preserve")
        if text is not None:
            el.text = text
        para.add_run()._r.append(el)
    para.add_run(visible)
    end_el = OxmlElement("w:fldChar")
    end_el.set(qn("w:fldCharType"), "end")
    para.add_run()._r.append(end_el)


def _minimal_pdf_bytes(text: str = "Corridor throughput report 2020.") -> bytes:
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("ascii")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
            + stream
            + b"\nendstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


# ---------------------------------------------------------------------------
# 1. Fail-closed plagiarism scans & dedup
# ---------------------------------------------------------------------------


def test_plagiarism_scan_fails_closed_on_corrupt_pdf_and_docx(workspace: Path) -> None:
    """Corrupt .pdf and .docx gathered sources fail closed as gathered-unreadable."""
    _write_brief()
    seq = open_sequence()
    up = uploads_dir(seq)
    up.mkdir(parents=True, exist_ok=True)
    bad_pdf = up / "corrupt.pdf"
    bad_pdf.write_bytes(b"not a real pdf binary")
    bad_docx = up / "corrupt.docx"
    bad_docx.write_bytes(b"not a zip archive")

    for filename in ("corrupt.pdf", "corrupt.docx"):
        pack = {
            "essay_id": seq,
            "title": "Corridor report",
            "genre": "report",
            "referencing": "harvard",
            "sections": [{"heading": "Body", "body": "Independent summary prose."}],
            "sources": [
                {
                    "id": "src-1",
                    "origin": "upload",
                    "locator": f"uploads/{ESSAY}/{filename}",
                    "author": "Smith, J.",
                    "year": "2020",
                    "title": "Corridor study",
                }
            ],
        }
        report = gates.evaluate_gates(seq, pack)
        assert report["passed"] is False
        assert report["plagiarism"]["passed"] is False
        assert report["plagiarism"]["code"] == "gathered-unreadable"
        assert filename in report["plagiarism"]["reason"]


def test_claim_check_opened_dedups_summary_and_full_and_refuses_unreadable_pass(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shared PDFs across summary+full are scanned once; corrupt PDFs block Stage 6/9 PASS."""
    _write_brief()
    seq = open_sequence()
    up = uploads_dir(seq)
    up.mkdir(parents=True, exist_ok=True)
    pdf_path = up / "shared.pdf"
    pdf_path.write_bytes(_minimal_pdf_bytes("Distinct maritime finding from 2020."))
    locator = f"uploads/{ESSAY}/shared.pdf"

    state = load_state(seq)
    state["research"] = {
        "summary": {"sources": [{"id": "s1", "locator": locator}]},
        "full": {"sources": [{"id": "s1", "locator": locator}]},
    }
    save_state(seq, state)

    calls: list[Path] = []
    real_read = review.read_gathered_text

    def spy_read(path: Path, essay_id: str | None = None) -> str:
        calls.append(Path(path).resolve())
        return real_read(path, essay_id)

    monkeypatch.setattr(review, "read_gathered_text", spy_read)
    claim = review.claim_check_opened(seq, "Original prose discussing maritime corridors.")
    assert claim["ran"] is True
    assert claim["pdfs"] == ["shared.pdf"]
    assert claim["unreadable"] == []
    assert len(calls) == 1

    opened_stub: review_state.OpenedWordReport = {
        "exists": False,
        "opened": False,
        "text": "Original prose.",
        "paragraphs": 1,
        "sha256": None,
        "excerpt": "",
        "places": [],
        "copies": [],
        "has_citation_fields": False,
    }
    findings = review.build_findings(seq, opened_stub, claim)
    assert findings.count("Opened PDF shared.pdf.") == 1

    # Now corrupt the PDF and confirm Stage 6 and Stage 9 PASS both fail closed.
    pdf_path.write_bytes(b"corrupted-pdf-bytes")
    plant_saved_draft(seq, f"Original draft answering {QUESTION} " + "word " * 195)
    res6 = review.essay_review(seq, "6", "PASS", "preview")
    assert res6["ok"] is False
    assert res6["refused"] == "review"
    assert "shared.pdf" in str(res6.get("reason") or "")
    assert res6.get("unreadable") == ["shared.pdf"]

    # Stage 9 PASS also refuses when a gathered PDF is unreadable.
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_paragraph(f"Original draft answering {QUESTION} [@S1].")
    doc.save(out_docx)
    res9 = review.essay_review(seq, "9", "PASS", "preview")
    assert res9["ok"] is False
    assert res9["refused"] == "review"
    assert "shared.pdf" in str(res9.get("reason") or "")


# ---------------------------------------------------------------------------
# 2. Unify 4-way word-band & body-counting drift
# ---------------------------------------------------------------------------


def test_docx_baseline_body_excludes_cover_headings_revisions_citations_and_references(
    workspace: Path,
) -> None:
    """evaluate_word_band baseline_words excludes cover, headings, w:del/moveFrom/Fallback, citations, and Reference List."""
    _write_brief(ESSAY, f"Module code: {ESSAY}\nGenre: essay\nQuestion: {QUESTION}\n")
    seq = open_sequence()
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    out_docx.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    doc.add_paragraph("Sample Essay Title")
    doc.add_paragraph(f"Module: {ESSAY}")
    doc.add_paragraph("Word count: 10")
    doc.add_page_break()
    doc.add_heading("Introduction with many heading words that should never be counted", level=1)
    body_p = doc.add_paragraph()
    body_p.add_run("One two three four five six seven eight nine ten ")
    body_p._p.append(
        parse_xml(
            f"<w:del {nsdecls('w')} w:id='1' w:author='x'>"
            "<w:r><w:delText>deleted extra words one two three four five six</w:delText></w:r>"
            "</w:del>"
        )
    )
    body_p._p.append(
        parse_xml(
            f"<w:moveFrom {nsdecls('w')} w:id='2' w:author='x'>"
            "<w:r><w:t>moved away words seven eight nine ten eleven twelve</w:t></w:r>"
            "</w:moveFrom>"
        )
    )
    body_p._p.append(
        parse_xml(
            "<mc:AlternateContent "
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<mc:Choice Requires='wps'><w:r><w:t></w:t></w:r></mc:Choice>"
            "<mc:Fallback><w:r><w:t>fallback noise words alpha beta gamma delta</w:t></w:r></mc:Fallback>"
            "</mc:AlternateContent>"
        )
    )
    _append_citation_field(body_p, "doi:10.1000/strait", "(Smith and Jones, 2020, pp. 12-14)")
    doc.add_heading("Reference List", level=1)
    doc.add_paragraph(" ".join(["Smith, J. (2020) Corridor study."] * 10))
    doc.save(out_docx)

    verdict_excl = draft_record.evaluate_word_band(
        {"min": 8, "max": 12, "exclude_in_text_citations": True},
        counted=13,
        essay_id=seq,
        exclude_citations=True,
    )
    assert verdict_excl.baseline_words == 10
    assert verdict_excl.waived is False
    assert verdict_excl.passed is False

    verdict_incl = draft_record.evaluate_word_band(
        {"min": 8, "max": 12, "exclude_in_text_citations": False},
        counted=13,
        essay_id=seq,
        exclude_citations=False,
    )
    # 10 prose words + 6 rendered citation tokens ("Smith", "and", "Jones", "2020", "pp", "12-14")
    assert verdict_incl.baseline_words == 16


def test_markdown_heading_parity_without_markers(workspace: Path) -> None:
    """exact_draft_word_count and first_draft_below_minimum exclude # Headings even without @S markers."""
    _write_brief(
        ESSAY,
        f"Module code: {ESSAY}\nGenre: essay\nQuestion: {QUESTION}\nLength: 6-10 words.\n",
    )
    seq = open_sequence()
    draft = "# Introduction with four extra words\n\nOne two three four five."
    assert draft_record.exact_draft_word_count(seq, draft) == 5
    assert draft_record.prepare_draft(None, draft).word_count == 5
    below = draft_record.first_draft_below_minimum(seq, draft)
    assert below is not None
    assert below["refused"] == "word-band"
    assert below["counted"] == 5
    finished = draft_record.finish_first_draft(seq, draft)
    assert finished["ready"] is False
    assert finished["block"]["counted"] == 5


def test_word_band_default_tolerance_and_missed_word_band_parity(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """limit-only word_rules uses 10% tolerance identically across inspect_pack, evaluate_gates, and review."""
    _write_brief(ESSAY, f"Module code: {ESSAY}\nGenre: report\nQuestion: {QUESTION}\n")
    write_upload(workspace, ESSAY, "smith.md", "Smith, J. (2020)\nCorridor evidence.\n")
    seq = open_sequence()
    src = {
        "id": "src-smith",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/smith.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Corridor evidence",
        "quote": "Corridor evidence.",
    }
    essay_research_summary(seq, TOPIC, "preview", [src])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [src],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )

    body_over = " ".join(["corridor"] * 250)
    pack_over = {
        "essay_id": seq,
        "title": "Corridor report",
        "genre": "report",
        "referencing": "harvard",
        "word_rules": {"limit": 200},
        "sections": [{"heading": "Body", "body": body_over}],
        "sources": [src],
    }
    inspected = validate.inspect_pack(seq, pack_over)
    gated = gates.evaluate_gates(seq, pack_over)
    gate8 = next(g for g in gated["gates"] if g["name"] == "word-band")
    assert any(b["code"] == "word-count" for b in inspected["blockers"])
    assert gate8["passed"] is False

    # _missed_word_band honors top-level exclude_in_text_citations and default_tolerance=0.10.
    monkeypatch.setattr(
        review,
        "assignment_requirements",
        lambda _eid: {"word_band": {"limit": 10}, "exclude_in_text_citations": True},
    )
    assert (
        review._missed_word_band(
            seq,
            "One two three four five six seven eight nine ten (Smith, 2020).",
            body_text="One two three four five six seven eight nine ten (Smith, 2020) (Jones, 2021).",
            body_text_no_citations="One two three four five six seven eight nine ten.",
        )
        is None
    )

    # _missed_word_band never accepts bool as int min/max.
    monkeypatch.setattr(
        review,
        "assignment_requirements",
        lambda _eid: {"word_band": {"min": True, "max": False}},
    )
    assert review._missed_word_band(seq, "One two three.") is None


# ---------------------------------------------------------------------------
# 3. Visual figure/table label citations
# ---------------------------------------------------------------------------


def test_visual_label_citations_render_as_fields_and_appear_in_references(
    workspace: Path,
) -> None:
    """@S markers in figure/table labels render as Harvard CITATION fields and appear in References."""
    _write_brief()
    seq = open_sequence()
    sources = [
        {
            "source_id": "doi:10.1000/body",
            "id": "doi:10.1000/body",
            "short_id": "S1",
            "author": "Adams, A.",
            "year": "2020",
            "title": "Body study",
            "container": "Journal One",
        },
        {
            "source_id": "doi:10.1000/fig",
            "id": "doi:10.1000/fig",
            "short_id": "S2",
            "author": "Brown, B.",
            "year": "2021",
            "title": "Figure label study",
            "container": "Journal Two",
        },
        {
            "source_id": "doi:10.1000/tbl",
            "id": "doi:10.1000/tbl",
            "short_id": "S3",
            "author": "Clark, C.",
            "year": "2022",
            "title": "Table label study",
            "container": "Journal Three",
        },
    ]
    draft = {
        "title": "Visual Citations",
        "sections": [{"heading": "Findings", "paragraphs": ["Main finding [@S1]."]}],
        "figures": [{"label": "Figure 1. Corridor trend [@S2]"}],
        "tables": [
            {
                "label": "Table 1. Summary matrix [@S3]",
                "headers": ["Metric", "Value"],
                "rows": [["Delay", "Low"]],
            }
        ],
    }
    prepared = draft_record.prepare_draft(
        draft,
        sources=sources,
        visuals=[*draft["figures"], *draft["tables"]],
    )
    assert set(prepared.cited_ids) == {
        "doi:10.1000/body",
        "doi:10.1000/fig",
        "doi:10.1000/tbl",
    }

    docx_bytes = word.render_word(draft, sources, {"module_code": ESSAY})
    doc = Document(io.BytesIO(docx_bytes))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "[@S2]" not in all_text
    assert "[@S3]" not in all_text
    assert "Figure 1. Corridor trend (Brown, 2021)" in all_text
    assert "Table 1. Summary matrix (Clark, 2022)" in all_text
    instrs = _extract_citation_instrs(doc)
    assert any("doi:10.1000/fig" in i for i in instrs)
    assert any("doi:10.1000/tbl" in i for i in instrs)
    ref_paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    ref_slice = ref_paras[ref_paras.index("References") + 1 :]
    assert any("Brown, B. (2021)" in line for line in ref_slice)
    assert any("Clark, C. (2022)" in line for line in ref_slice)

    # write_docx (unified onto render_word) also renders label citations cleanly.
    direct_out = work_dir(seq) / "output" / "direct-label.docx"
    pack = {
        "essay_id": seq,
        "title": "Visual Citations",
        "sections": [{"heading": "Findings", "body": "Main finding [@S1]."}],
        "sources": sources,
    }
    report = {
        "sources": sources,
        "sections": pack["sections"],
        "figures": draft["figures"],
        "tables": draft["tables"],
    }
    word.write_docx(seq, pack, report, direct_out, product_log=False)
    direct_doc = Document(str(direct_out))
    direct_text = "\n".join(p.text for p in direct_doc.paragraphs)
    assert "[@S2]" not in direct_text
    assert "Figure 1. Corridor trend (Brown, 2021)" in direct_text


# ---------------------------------------------------------------------------
# 4. OOXML .docx reader hardening & bug fixes
# ---------------------------------------------------------------------------


def test_ooxml_reader_hardening_single_read_revision_fields_and_reference_headings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """open_docx_safe drops _read_docx_bytes; read_docx_report hashes+parses once; citation/revision/heading fixes hold."""
    assert not hasattr(docx_primitives, "_read_docx_bytes")

    # Build a rich .docx exercising fldSimple, w:ins, table cell, same-run fldChar+instrText,
    # w:del, w:moveFrom, mc:Fallback, w:fldData, BiDi controls, and Reference List + negative-context prose.
    doc = Document()
    p1 = doc.add_paragraph()
    p1.add_run("Live\u202e text ")
    p1._p.append(
        parse_xml(
            f"<w:moveFrom {nsdecls('w')} w:id='1' w:author='x'><w:r><w:t>moved</w:t></w:r></w:moveFrom>"
        )
    )
    p1._p.append(
        parse_xml(
            "<mc:AlternateContent "
            'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<mc:Choice Requires='wps'><w:r><w:t></w:t></w:r></mc:Choice>"
            "<mc:Fallback><w:r><w:t>fallback</w:t></w:r></mc:Fallback>"
            "</mc:AlternateContent>"
        )
    )
    p1._p.append(parse_xml(f"<w:r {nsdecls('w')}><w:fldData>hidden-fld-data</w:fldData></w:r>"))
    p2 = doc.add_paragraph(
        "This sentence discusses the reference list and bibliography conventions."
    )
    assert p2.text.startswith("This sentence")
    doc.add_heading("Reference List", level=1)
    doc.add_paragraph("Smith, J. (2020) Corridor evidence.")
    sample_path = tmp_path / "hardened.docx"
    doc.save(sample_path)
    expected_sha = hashlib.sha256(sample_path.read_bytes()).hexdigest()

    bounded_calls = 0
    real_bounded = review_state.read_docx_bytes_bounded

    def spy_bounded(p: Path) -> bytes:
        nonlocal bounded_calls
        bounded_calls += 1
        return real_bounded(p)

    def forbid_read_bytes(self: Path) -> bytes:
        raise AssertionError("read_docx_report must not call unbounded Path.read_bytes()")

    monkeypatch.setattr(review_state, "read_docx_bytes_bounded", spy_bounded)
    monkeypatch.setattr(Path, "read_bytes", forbid_read_bytes)

    report = review_state.read_docx_report(sample_path)
    assert report["opened"] is True
    assert bounded_calls == 1
    assert report["sha256"] == expected_sha
    assert "\u202e" not in report["text"]
    assert "moved" not in report["text"]
    assert "fallback" not in report["text"]
    assert "hidden-fld-data" not in report["text"]
    # Negative-context prose mentioning "reference list" and "bibliography" stays intact!
    assert "reference list and bibliography conventions" in report["word_band_text"]
    # Entries after the "Reference List" heading are excluded!
    assert "Corridor evidence" not in report["word_band_text"]
    monkeypatch.undo()

    # Check _body_without_references and _body_for_word_band with Reference List, Bibliography,
    # and negative-context prose.
    prose_and_refs = (
        "This paragraph reviews the reference list and bibliography style.\n"
        "Bibliography\n"
        "Smith, J. (2020) Corridor evidence."
    )
    assert "reference list and bibliography style" in review._body_without_references(
        prose_and_refs
    )
    assert "Corridor evidence" not in review._body_without_references(prose_and_refs)
    assert "reference list and bibliography style" in review._body_for_word_band(prose_and_refs)
    assert "Corridor evidence" not in review._body_for_word_band(prose_and_refs)

    # Check word.read_citation_fields stops at Heading "Reference List".
    read_fields = word.read_citation_fields(sample_path, [])
    assert not any("Corridor evidence" in p for p in read_fields.paragraphs)

    # Verify _has_citation_fields across w:fldSimple, w:ins, table cell, same-run fldChar+instrText,
    # and negative w:del case.
    def _doc_with_xml(xml_fragment: str, *, in_table: bool = False) -> Document:
        d = Document()
        if in_table:
            tbl = d.add_table(rows=1, cols=1)
            target_p = tbl.rows[0].cells[0].paragraphs[0]
        else:
            target_p = d.add_paragraph()
        target_p._p.append(parse_xml(xml_fragment))
        return d

    doc_simple = _doc_with_xml(
        f'<w:fldSimple {nsdecls("w")} w:instr=" CITATION S1 "><w:r><w:t>(Smith, 2020)</w:t></w:r></w:fldSimple>'
    )
    assert review_state._has_citation_fields(doc_simple) is True

    doc_ins = _doc_with_xml(
        f'<w:ins {nsdecls("w")} w:id="1" w:author="a">'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> CITATION S1 </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        "<w:r><w:t>(Smith, 2020)</w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        "</w:ins>"
    )
    assert review_state._has_citation_fields(doc_ins) is True

    doc_table = _doc_with_xml(
        f'<w:fldSimple {nsdecls("w")} w:instr=" CITATION S2 "><w:r><w:t>(Jones, 2021)</w:t></w:r></w:fldSimple>',
        in_table=True,
    )
    assert review_state._has_citation_fields(doc_table) is True

    # Same-run fldChar + instrText (previously broken by elif).
    doc_same_run = _doc_with_xml(
        f"<w:r {nsdecls('w')}>"
        '<w:fldChar w:fldCharType="begin"/>'
        '<w:instrText xml:space="preserve"> CITATION S3 </w:instrText>'
        '<w:fldChar w:fldCharType="separate"/>'
        "<w:t>(Clark, 2022)</w:t>"
        '<w:fldChar w:fldCharType="end"/>'
        "</w:r>"
    )
    assert review_state._has_citation_fields(doc_same_run) is True

    # Deleted CITATION field inside w:del must NOT count as a live citation.
    doc_del = _doc_with_xml(
        f'<w:del {nsdecls("w")} w:id="1" w:author="a">'
        '<w:fldSimple w:instr=" CITATION S1 "><w:r><w:t>(Smith, 2020)</w:t></w:r></w:fldSimple>'
        "</w:del>"
    )
    assert review_state._has_citation_fields(doc_del) is False


# ---------------------------------------------------------------------------
# 5. essay_draft.py Stage 4a/4b & reconciliation fixes
# ---------------------------------------------------------------------------


def test_deliver_saved_sources_short_circuits_on_ship_4a_refusal(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """deliver_saved_sources returns False and does not call ship_4b when ship_4a refuses."""
    seq = open_sequence()
    monkeypatch.setattr(
        essay_draft,
        "bibliography_sources",
        lambda _eid: [{"id": "s1", "author": "Smith, J.", "year": "2020", "annotation": "stub"}],
    )
    monkeypatch.setattr(
        essay_draft,
        "ship_4a",
        lambda _eid, _sources, _notes: {
            "ok": False,
            "refused": "annotation-prose",
            "reason": "stub",
            "wrote": False,
        },
    )
    called_4b: list[str] = []

    def forbid_4b(eid: str, *_a: Any, **_kw: Any) -> dict[str, Any]:
        called_4b.append(eid)
        return {}

    monkeypatch.setattr(essay_draft, "ship_4b", forbid_4b)
    assert essay_draft.deliver_saved_sources(seq) is False
    assert called_4b == []


def test_append_citation_preserves_harvard_italics_hanging_indent_dedup_and_batches(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_append_citation preserves hanging indent + italics + dedup, and _refresh_4a batches in one pass."""
    seq = open_sequence()
    annotation = work_dir(seq) / "output" / essay_draft.ANNOTATION_NAME
    paper1 = {
        "id": "p1",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "container": "Maritime Policy Journal",
        "volume": "12",
        "issue": "2",
        "pages": "10-20",
    }
    paper2 = {
        "id": "p2",
        "author": "Jones, A.",
        "year": "2021",
        "title": "Port delays",
        "container": "Transport Economics Review",
        "volume": "8",
        "issue": "1",
        "pages": "5-15",
    }
    essay_draft.write_annotation_docx(
        annotation,
        [{"parts": essay_draft.format_reference(paper1).runs, "paragraph": None}],
        empty_note="None.",
    )

    open_calls = 0
    save_calls = 0
    real_open = docx_primitives.open_docx_safe
    real_save = essay_draft.save_docx

    def spy_open(src: Any) -> Any:
        nonlocal open_calls
        open_calls += 1
        return real_open(src)

    def spy_save(path: Path, document: Any) -> None:
        nonlocal save_calls
        save_calls += 1
        real_save(path, document)

    monkeypatch.setattr(docx_primitives, "open_docx_safe", spy_open)
    monkeypatch.setattr(essay_draft, "save_docx", spy_save)

    # Batch append duplicate paper1 + new paper2 + duplicate paper2 -> single open & single save.
    essay_draft._append_citations(seq, annotation, [paper1, paper2, paper2])
    assert open_calls == 1
    assert save_calls == 1

    doc = Document(str(annotation))
    body_paras = [p for p in doc.paragraphs if p.text.strip() and p.style.name == "Normal"]
    assert len(body_paras) == 2
    appended = body_paras[1]
    assert appended.paragraph_format.left_indent == Inches(0.5)
    assert appended.paragraph_format.first_line_indent == Inches(-0.5)
    assert any(r.italic is True and "Transport Economics Review" in r.text for r in appended.runs)

    # Calling _append_citation again for paper2 must be a no-op (no duplicate, no extra save).
    essay_draft._append_citation(seq, annotation, paper2)
    assert save_calls == 1


def test_ship_4b_does_not_record_missing_reuse_note_path_when_prose_is_none(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a previously saved review .md is missing on disk and prose is None, ship_4b omits it from notes."""
    seq = open_sequence()
    missing_rel = f"Essay-writer/{ESSAY}/versions/1/output/reviews/smith.md"
    write_json(
        work_dir(seq) / "sources.json",
        {
            "written": True,
            "entries": [
                {
                    "source_id": "p1",
                    "short_id": "S1",
                    "author": "Smith, J.",
                    "year": "2020",
                    "title": "Chokepoints",
                    "locator": f"uploads/{ESSAY}/smith.md",
                    "note": missing_rel,
                }
            ],
        },
        mkdir=True,
    )
    captured_notes: dict[str, str] = {}
    real_receive = saved_sources.receive_sources

    def spy_receive(eid: str, srcs: list[dict[str, Any]], notes: dict[str, str]) -> dict[str, Any]:
        captured_notes.update(notes)
        return real_receive(eid, srcs, notes)

    monkeypatch.setattr(saved_sources, "receive_sources", spy_receive)
    monkeypatch.setattr("essay_writer.research.min_sources.draft_block", lambda _eid: None)

    result = essay_draft.ship_4b(
        seq,
        [
            {
                "id": "p1",
                "author": "Smith, J.",
                "year": "2020",
                "title": "Chokepoints",
                "locator": f"uploads/{ESSAY}/smith.md",
            }
        ],
        None,
    )
    assert "p1" not in captured_notes
    assert result["reviews"] == []


# ---------------------------------------------------------------------------
# 6. render_word references_markdown parity
# ---------------------------------------------------------------------------


def test_render_word_emits_references_markdown_on_markerless_draft(workspace: Path) -> None:
    """render_word emits references_markdown on marker-less drafts so .docx matches preview."""
    ref_line = "Smith, J. (2020) 'Chokepoints and crude', Maritime Policy, 12(1), pp. 10-20."
    draft = {
        "title": "Markerless Report",
        "sections": [{"heading": "Overview", "paragraphs": ["Summary prose without markers."]}],
        "references_markdown": ref_line,
    }
    data = word.render_word(draft, [], {"module_code": ESSAY})
    doc = Document(io.BytesIO(data))
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    assert "References" in paras
    ref_idx = paras.index("References")
    assert paras[ref_idx + 1 :] == [ref_line]


# ---------------------------------------------------------------------------
# 7. Hot-path redundant I/O elimination (spy counters)
# ---------------------------------------------------------------------------


def test_hot_path_io_bounds_gates_sources_hydration_first_draft_and_review(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify bounded disk/OOXML/PDF I/O across gates, ship_4b, reference_gates, render, and review."""
    _write_brief(ESSAY, f"Module code: {ESSAY}\nGenre: report\nQuestion: {QUESTION}\n")
    seq = open_sequence()
    up = uploads_dir(seq)
    up.mkdir(parents=True, exist_ok=True)
    pdf_path = up / "paper1.pdf"
    pdf_path.write_bytes(
        _minimal_pdf_bytes(
            "Smith, J. (2020) Corridor throughput study. Chokepoints raise transit delays by 14 percent."
        )
    )
    locator = f"uploads/{ESSAY}/paper1.pdf"

    # (a) evaluate_gates calls _gathered_scan ONCE (not twice).
    scan_calls = 0
    real_scan = gates._gathered_scan

    def spy_scan(eid: str, pk: dict[str, Any] | None) -> tuple[list[str], list[str], list[str]]:
        nonlocal scan_calls
        scan_calls += 1
        return real_scan(eid, pk)

    monkeypatch.setattr(gates, "_gathered_scan", spy_scan)
    sample_src = {
        "id": "doi:10.1000/paper1",
        "source_id": "doi:10.1000/paper1",
        "short_id": "S1",
        "origin": "upload",
        "locator": locator,
        "author": "Smith, J.",
        "year": "2020",
        "title": "Corridor throughput study",
        "quote": "Chokepoints raise transit delays by 14 percent.",
    }
    gates.evaluate_gates(
        seq,
        {
            "essay_id": seq,
            "title": "Corridor report",
            "genre": "report",
            "referencing": "harvard",
            "sections": [{"heading": "Body", "body": "Independent analysis [@S1]."}],
            "sources": [sample_src],
        },
    )
    assert scan_calls == 1
    monkeypatch.undo()

    # (b) reference_gates._marker_catalog_inputs loads sources.json ONCE for 5 entries.
    five_entries = [
        {
            "source_id": f"src-{i}",
            "short_id": f"S{i}",
            "author": f"Author{i}, A.",
            "year": "2020",
            "title": f"Study {i}",
            "locator": f"uploads/{ESSAY}/paper1.pdf",
            "note": f"Essay-writer/{ESSAY}/versions/1/output/reviews/p{i}.md",
            "usable": True,
            "reference": f"Author{i}, A. (2020) Study {i}.",
        }
        for i in range(1, 6)
    ]
    write_json(
        work_dir(seq) / "sources.json",
        {"written": True, "entries": five_entries, "short_ids_issued": 5},
        mkdir=True,
    )
    list_loads = 0
    real_load_list = reference_gates.load_citation_list

    def spy_load_list(eid: str) -> dict[str, Any]:
        nonlocal list_loads
        list_loads += 1
        return real_load_list(eid)

    monkeypatch.setattr(reference_gates, "load_citation_list", spy_load_list)
    reference_gates._marker_catalog_inputs(seq, [])
    assert list_loads == 1
    monkeypatch.undo()

    # (c) ship_4b loads stored sources.json ONCE before looping over 5 sources.
    raw_reads = 0
    real_raw = saved_sources._raw

    def spy_raw(eid: str) -> dict[str, Any]:
        nonlocal raw_reads
        raw_reads += 1
        return real_raw(eid)

    monkeypatch.setattr(saved_sources, "_raw", spy_raw)
    monkeypatch.setattr("essay_writer.research.min_sources.draft_block", lambda _eid: None)
    # Stub receive_sources/student_list_text/writer_sources_lines so we isolate the pre-loop reads.
    monkeypatch.setattr(
        saved_sources,
        "receive_sources",
        lambda _eid, _s, _n: {"written": True, "entries": five_entries, "already": []},
    )
    monkeypatch.setattr(saved_sources, "writer_sources_lines", lambda _eid: [])
    monkeypatch.setattr(saved_sources, "student_list_text", lambda _eid: "")
    essay_draft.ship_4b(
        seq,
        [
            {
                "id": f"src-{i}",
                "author": f"Author{i}, A.",
                "year": "2020",
                "title": f"Study {i}",
                "locator": locator,
            }
            for i in range(1, 6)
        ],
        None,
    )
    assert raw_reads == 1
    monkeypatch.undo()

    # (d) essay_pack_render_word (preview + save) calls apply_opened_citation at most ONCE per PDF.
    note_rel = f"Essay-writer/{ESSAY}/versions/1/output/reviews/paper1.md"
    note_abs = work_dir(seq) / "output" / "reviews" / "paper1.md"
    note_abs.parent.mkdir(parents=True, exist_ok=True)
    note_abs.write_text(
        'Smith, J. (2020) Corridor throughput study.\n\n"Chokepoints raise transit delays by 14 percent."\n',
        encoding="utf-8",
    )
    write_json(
        work_dir(seq) / "sources.json",
        {
            "written": True,
            "entries": [
                {
                    "source_id": "doi:10.1000/paper1",
                    "short_id": "S1",
                    "author": "Smith, J.",
                    "year": "2020",
                    "title": "Corridor throughput study",
                    "locator": locator,
                    "note": note_rel,
                    "usable": True,
                }
            ],
            "short_ids_issued": 1,
        },
        mkdir=True,
    )
    res_prev = essay_research_summary(seq, TOPIC, "preview", [sample_src])
    assert res_prev["ok"] is True, res_prev
    res_save = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [sample_src],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert res_save["ok"] is True, res_save
    render_pack = {
        "essay_id": seq,
        "title": "Corridor report",
        "genre": "report",
        "assessment": "Individual report",
        "referencing": "harvard",
        "word_count_acknowledged": True,
        "sections": report_sections(
            f"This report evaluates {QUESTION} and notes transit delays rose 14 percent [@S1].",
            "Maritime corridor throughput faces bottlenecks that increase delays by 14 percent [@S1].",
            "Empirical analysis shows chokepoints increase transit delays by 14 percent [@S1].",
            "Targeted capacity reduces the 14 percent chokepoint delay impact [@S1].",
        ),
        "sources": [sample_src],
    }
    val_prev = validate.essay_pack_validate(seq, render_pack, "preview")
    assert val_prev["ok"] is True, val_prev
    val_save = validate.essay_pack_validate(seq, render_pack, "save")
    assert val_save["ok"] is True, val_save
    mark_stage7_edited(seq)
    plant_stage6_pass(seq)

    opened_cite_calls = 0
    real_apply = cite_open.apply_opened_citation

    def spy_apply(src: dict[str, Any], eid: str | None = None) -> dict[str, object]:
        nonlocal opened_cite_calls
        opened_cite_calls += 1
        return real_apply(src, eid)

    monkeypatch.setattr(cite_open, "apply_opened_citation", spy_apply)
    prev = word.essay_pack_render_word(seq, render_pack, "preview", stage="7")
    assert prev["ok"] is True, prev
    assert opened_cite_calls <= 1
    opened_cite_calls = 0
    saved_word = word.essay_pack_render_word(seq, render_pack, "save", stage="7")
    assert saved_word["wrote"] is True, saved_word
    assert opened_cite_calls <= 1
    monkeypatch.undo()

    # (e) write_first_draft_word does NOT re-open the saved .docx via open_docx_safe.
    seq2 = open_sequence()
    plant_saved_draft(seq2, "One two three four five six seven eight nine ten.")
    reopen_calls = 0
    real_open_safe = word.open_docx_safe

    def spy_open_safe(src: Any) -> Any:
        nonlocal reopen_calls
        reopen_calls += 1
        return real_open_safe(src)

    monkeypatch.setattr(word, "open_docx_safe", spy_open_safe)
    monkeypatch.setattr(docx_primitives, "open_docx_safe", spy_open_safe)
    first_res = word.write_first_draft_word(seq2)
    assert first_res["wrote"] is True, first_res
    assert first_res["counted_words"] == 10
    assert reopen_calls == 0
    monkeypatch.undo()

    # (f) review_state.final_review opens the submit .docx AT MOST ONCE on stale non-pass.
    seq3 = open_sequence()
    submit_docx = work_dir(seq3) / "output" / f"{seq3}.docx"
    submit_docx.parent.mkdir(parents=True, exist_ok=True)
    d3 = Document()
    d3.add_paragraph("Body prose [@S1].")
    d3.save(submit_docx)
    st3 = load_state(seq3)
    st3["eqr"] = {
        "9": {
            "seat": "reviewer",
            "verdict": "PASS",
            "stage": "9",
            "word_opened": True,
            "submit_sha256": "0" * 64,  # intentionally stale
            "findings": "Overall judgement\nScores\nFormat\nOK",
        }
    }
    save_state(seq3, st3)
    monkeypatch.setattr(review_state, "findings_note_clears", lambda *_a, **_kw: True)
    submit_reads = 0
    real_read_submit = review_state.read_submit_word

    def spy_read_submit(eid: str) -> review_state.OpenedDocxRead:
        nonlocal submit_reads
        submit_reads += 1
        return real_read_submit(eid)

    monkeypatch.setattr(review_state, "read_submit_word", spy_read_submit)
    msg, status = review_state.final_review(seq3)
    assert msg is not None and status == "missing"
    assert submit_reads == 1
    monkeypatch.undo()

    # (g) review.essay_review with invalid/missing step does ZERO .docx / PDF I/O.
    io_calls = 0

    def forbid_open_word(*_a: Any, **_kw: Any) -> Any:
        nonlocal io_calls
        io_calls += 1
        raise AssertionError("open_finished_word must not run for invalid step")

    def forbid_claim_check(*_a: Any, **_kw: Any) -> Any:
        nonlocal io_calls
        io_calls += 1
        raise AssertionError("claim_check_opened must not run for invalid step")

    monkeypatch.setattr(review, "open_finished_word", forbid_open_word)
    monkeypatch.setattr(review, "claim_check_opened", forbid_claim_check)
    bad_step = review.essay_review(seq3, "9", "PASS", step="invalid-step")
    assert bad_step["ok"] is False
    assert bad_step["refused"] == "preview"
    assert io_calls == 0
    missing_step = review.essay_review(seq3, "9", "PASS", step=None)
    assert missing_step["ok"] is False
    assert missing_step["refused"] == "preview"
    assert io_calls == 0
