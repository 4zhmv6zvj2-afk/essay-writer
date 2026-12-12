"""Regression tests for security audit Batch 2: PDF/DOCX DoS, ReDoS, SSRF, and redaction."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from docx import Document
from lxml import etree

from essay_writer import word
from essay_writer.citations import not_in_sources
from essay_writer.docx_primitives import (
    MAX_DOCX_MEMBER_BYTES,
    open_docx_safe,
)
from essay_writer.late_chain import _reference_lines_from_docx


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
