"""Regression tests for security audit Batch 2: PDF/DOCX DoS, ReDoS, SSRF, and redaction."""

from __future__ import annotations

import io
import json
import time
import zipfile
import zlib
from pathlib import Path

import pytest
from docx import Document
from lxml import etree

from essay_writer import cite_open, cover_spec, not_in_sources, word, writer_markers
from essay_writer.docx_primitives import (
    MAX_DOCX_MEMBER_BYTES,
    open_docx_safe,
)
from essay_writer.late_chain import _reference_lines_from_docx


def test_chop_pdf_caps_split_parts_and_records_overflow(tmp_path: Path) -> None:
    pdf_path = tmp_path / "many.pdf"
    segment = b"%PDF-1.4\n(hello)\n%%EOF\n"
    pdf_path.write_bytes(segment * 200)
    result = cite_open.chop_pdf(pdf_path)
    assert result["ok"] is True
    assert len(result["parts"]) == cite_open.MAX_CHOP_PARTS
    assert any("too many PDF parts" in str(g.get("reason", "")) for g in result["gaps"])


def test_pdf_flate_bomb_and_repeated_contents_are_bounded(tmp_path: Path) -> None:
    # A 10 MiB compressed stream of '(' 'A'*N ')' expands fast under zlib but must stay bounded.
    payload_stream = b"(" + (b"A" * 6_000_000) + b") Tj"
    compressed = zlib.compress(payload_stream, level=9)
    page_objs = "\n".join(
        f"{i} 0 obj\n<< /Type /Page /Contents 2 0 R >>\nendobj" for i in range(3, 43)
    ).encode("ascii")
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"2 0 obj\n<< /Filter /FlateDecode >>\nstream\n"
        + compressed
        + b"\nendstream\nendobj\n"
        + page_objs
        + b"\n%%EOF\n"
    )
    pdf_path = tmp_path / "bomb.pdf"
    pdf_path.write_bytes(pdf_bytes)
    opened = cite_open.open_for_citation(pdf_path)
    assert len(opened.text) <= cite_open.MAX_DOC_TEXT_CHARS


def test_blank_page_gaps_and_total_gaps_are_capped(tmp_path: Path) -> None:
    pdf_path = tmp_path / "blank.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    blank_pages = ["" for _ in range(300)]
    fresh = cite_open._record_blank_pages(pdf_path, blank_pages, [])
    assert len(fresh) == cite_open.MAX_BLANK_PAGE_GAPS + 1
    assert fresh[-1]["part"] == "overflow"

    many_gaps = [
        {"source": f"p-{i}.pdf", "part": i, "reason": "no extractable text"} for i in range(400)
    ]
    gaps_path = cite_open.record_read_gaps(tmp_path, many_gaps)
    assert gaps_path is not None
    stored = json.loads(gaps_path.read_text(encoding="utf-8"))
    assert len(stored["gaps"]) == cite_open.MAX_TOTAL_GAPS


def test_docx_gridspan_and_vmerge_do_not_oom_or_recurse(tmp_path: Path) -> None:
    doc = Document()
    doc.add_heading("References", level=1)
    vmerge_rows = "".join(
        "<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p><w:r><w:t>Row</w:t></w:r></w:p></w:tc></w:tr>"
        for _ in range(1200)
    )
    tbl_xml = (
        '<w:tbl xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:tr><w:tc><w:tcPr><w:gridSpan w:val="1000000000"/></w:tcPr>'
        "<w:p><w:r><w:t>Smith (2020) Huge Span.</w:t></w:r></w:p></w:tc></w:tr>"
        '<w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr>'
        "<w:p><w:r><w:t>Jones (2021) VMerge Head.</w:t></w:r></w:p></w:tc></w:tr>"
        f"{vmerge_rows}"
        "</w:tbl>"
    )
    doc.element.body.append(etree.fromstring(tbl_xml))
    docx_path = tmp_path / "evil-table.docx"
    doc.save(str(docx_path))

    text = not_in_sources.read_gathered_text(docx_path)
    assert "Smith (2020) Huge Span." in text
    assert "Jones (2021) VMerge Head." in text

    opened = open_docx_safe(docx_path)
    ref_lines = _reference_lines_from_docx(opened)
    assert any("Smith (2020)" in line for line in ref_lines)


def test_docx_zip_bomb_and_bad_footer_are_refused(tmp_path: Path) -> None:
    # Oversized XML member compressed small
    huge_payload = (
        b"<w:p><w:r><w:t>" + (b"A" * (MAX_DOCX_MEMBER_BYTES + 1024)) + b"</w:t></w:r></w:p>"
    )
    doc_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b"<w:body>" + huge_payload + b"</w:body></w:document>"
    )
    bomb_path = tmp_path / "bomb.docx"
    bomb_doc = Document()
    bomb_doc.add_paragraph("seed")
    bomb_doc.save(str(bomb_path))
    bomb_buf = io.BytesIO()
    with (
        zipfile.ZipFile(bomb_path, "r") as zin,
        zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename != "word/document.xml":
                zout.writestr(item, zin.read(item.filename))
        zout.writestr("word/document.xml", doc_xml)
    bomb_path.write_bytes(bomb_buf.getvalue())
    with pytest.raises(ValueError):
        open_docx_safe(bomb_path)

    bad_footer_docx = tmp_path / "bad-footer.docx"
    doc = Document()
    doc.add_paragraph("Body")
    doc.save(str(bad_footer_docx))
    # Replace word/footer1.xml with invalid UTF-8
    buf = io.BytesIO()
    with (
        zipfile.ZipFile(bad_footer_docx, "r") as zin,
        zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename != "word/footer1.xml":
                zout.writestr(item, zin.read(item.filename))
        zout.writestr("word/footer1.xml", b"\xff\xfe\xfd")
    bad_footer_docx.write_bytes(buf.getvalue())
    refusal = word.empty_footer_refusal(bad_footer_docx)
    assert isinstance(refusal, dict) and refusal.get("ok") is False


def test_writer_markers_and_cover_spec_resist_redos() -> None:
    start = time.monotonic()
    payload1 = "@S1 " + ("A, B, " * 60) + "C (2020)."
    payload2 = "@S1 " + ("AA " * 60) + "x (2020)."
    hits1 = writer_markers._author_year_hits(payload1, set())
    hits2 = writer_markers._author_year_hits(payload2, set())
    elapsed_markers = time.monotonic() - start
    assert elapsed_markers < 0.5
    assert isinstance(hits1, list) and isinstance(hits2, list)

    # Normal multi-author detection remains intact
    joint_hits = writer_markers._author_year_hits(
        "Mosepele, Moyle and Merron (2009) argue x.", set()
    )
    assert joint_hits

    start_cover = time.monotonic()
    items = cover_spec._phrase_items("Title page: " + ("(" * 50_000))
    elapsed_cover = time.monotonic() - start_cover
    assert elapsed_cover < 0.5
    assert isinstance(items, list)
