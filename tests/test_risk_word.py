"""Regressions for Word final, recovery, withheld cites, and diary columns."""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from camp_cite import read_docx as camp_read_docx
from essay_writer import student_voice
from essay_writer.brief.assignment_gate import top_column_quote
from essay_writer.citations import not_in_sources
from essay_writer.word import docx_primitives, render
from essay_writer.word.docx_primitives import MAX_DOCX_MEMBER_BYTES, open_docx_safe


def test_diary_column_keeps_the_printed_name(workspace):
    """The quote uses the column header printed on the diary table."""
    del workspace
    table = (
        "| Clarity of the decisions | 70 + |\n| --- | --- |\n| Reflection | exact and evidenced |\n"
    )
    quoted = top_column_quote(table, "70+")
    assert quoted.startswith("70 +")
    assert "exact and evidenced" in quoted
    assert "mark scheme" not in quoted.casefold()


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
    assert opened.tables


def test_docx_zip_bomb_is_refused(tmp_path: Path) -> None:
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


def _craft_xpath_injection_docx(path: Path) -> None:
    doc = Document()
    para = doc.add_paragraph("Introduction")
    p_pr = para._p.get_or_add_pPr()
    p_style = OxmlElement("w:pStyle")
    p_style.set(qn("w:val"), 'Heading1" or "a"="a')
    p_pr.append(p_style)
    doc.add_paragraph("Body paragraph line")
    doc.save(path)


def test_docx_readers_handle_xpath_hostile_style_ids(tmp_path: Path) -> None:
    bad_docx = tmp_path / "hostile-style.docx"
    _craft_xpath_injection_docx(bad_docx)

    doc = docx_primitives.open_docx_safe(bad_docx)
    styles = docx_primitives.docx_style_names(doc)
    assert docx_primitives.paragraph_style_name(doc.paragraphs[0], styles).startswith("Heading")

    snapshot = camp_read_docx(bad_docx)
    assert snapshot.body_paragraphs and snapshot.body_paragraphs[0].text == "Introduction"
    assert render.read_citation_fields(doc, []).paragraphs[0] == "Introduction"


def test_open_docx_safe_reads_path_once_and_enforces_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docx_path = tmp_path / "sample.docx"
    seed = Document()
    seed.add_paragraph("Single read body")
    seed.save(docx_path)

    real_validate = docx_primitives.validate_docx_archive
    real_document = docx_primitives.Document
    validate_sources: list[Any] = []
    document_sources: list[Any] = []

    def _spy_validate(source: Any) -> None:
        validate_sources.append(source)
        real_validate(source)

    def _spy_document(source: Any = None) -> Any:
        document_sources.append(source)
        return real_document(source)

    real_os_open = os.open
    open_count = {"n": 0}

    def _counting_open(path_arg: Any, *args: Any, **kwargs: Any) -> int:
        if Path(path_arg) == docx_path:
            open_count["n"] += 1
        return real_os_open(path_arg, *args, **kwargs)

    monkeypatch.setattr(docx_primitives, "validate_docx_archive", _spy_validate)
    monkeypatch.setattr(docx_primitives, "Document", _spy_document)
    monkeypatch.setattr(os, "open", _counting_open)

    opened = docx_primitives.open_docx_safe(docx_path)
    assert opened.paragraphs[0].text == "Single read body"
    assert open_count["n"] == 1
    assert len(validate_sources) == 1 and isinstance(validate_sources[0], bytes)
    assert len(document_sources) == 1 and isinstance(document_sources[0], io.BytesIO)

    opened_str = docx_primitives.open_docx_safe(str(docx_path))
    assert opened_str.paragraphs[0].text == "Single read body"
    assert open_count["n"] == 2
    assert len(validate_sources) == 2 and isinstance(validate_sources[1], bytes)
    assert len(document_sources) == 2 and isinstance(document_sources[1], io.BytesIO)

    # Symlink rejection (both open_docx_safe and validate_docx_archive)
    sym_path = tmp_path / "link.docx"
    sym_path.symlink_to(docx_path)
    with pytest.raises(ValueError, match="symlink"):
        docx_primitives.open_docx_safe(sym_path)
    assert len(validate_sources) == 2 and len(document_sources) == 2
    with pytest.raises(ValueError, match="symlink"):
        docx_primitives.validate_docx_archive(sym_path)

    # Oversized file rejected before reading bytes
    monkeypatch.undo()
    monkeypatch.setattr(docx_primitives, "MAX_DOCX_FILE_BYTES", 16)
    oversized_read = {"flag": False}
    real_os_read = os.read

    def _forbid_read(fd: int, size: int) -> bytes:
        oversized_read["flag"] = True
        raise AssertionError("oversized file should not be read")

    monkeypatch.setattr(os, "read", _forbid_read)
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.open_docx_safe(docx_path)
    assert oversized_read["flag"] is False
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.validate_docx_archive(docx_path)

    # Growing file cannot bypass the cap while streaming
    monkeypatch.undo()
    tiny_path = tmp_path / "growing.docx"
    tiny_path.write_bytes(b"PK")
    monkeypatch.setattr(docx_primitives, "MAX_DOCX_FILE_BYTES", 8)
    bytes_read = {"n": 0}
    target_fds: set[int] = set()

    def _tracking_open(path_arg: Any, *args: Any, **kwargs: Any) -> int:
        fd = real_os_open(path_arg, *args, **kwargs)
        if Path(path_arg) == tiny_path:
            target_fds.add(fd)
        return fd

    def _growing_read(fd: int, size: int) -> bytes:
        if fd in target_fds:
            chunk = b"x" * size
            bytes_read["n"] += len(chunk)
            return chunk
        return real_os_read(fd, size)

    monkeypatch.setattr(os, "open", _tracking_open)
    monkeypatch.setattr(os, "read", _growing_read)
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.open_docx_safe(tiny_path)
    assert bytes_read["n"] == 9

    # Missing file propagates OSError unchanged; corrupt archive wraps parse failure in ValueError
    monkeypatch.undo()
    with pytest.raises(FileNotFoundError):
        docx_primitives.open_docx_safe(tmp_path / "missing.docx")
    bad_zip = tmp_path / "corrupt.docx"
    bad_zip.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="could not be opened"):
        docx_primitives.open_docx_safe(bad_zip)


def test_student_voice_sentinel_oob_and_word_field_backslash_escape() -> None:
    text = "Draft text with literal \x00999\x00 marker"
    assert "\x00999\x00" in student_voice.say(text)

    sources = [
        {
            "id": "S1",
            "short_id": "S1",
            "source_id": "Smith\\",
            "author": "Smith",
            "year": 2024,
            "title": "T",
        }
    ]
    data = render.render_word(
        {"title": "T", "sections": [{"heading": "H", "paragraphs": ["See [@S1, p. 12]."]}]},
        sources,
        {"module": "MOD1004AA"},
    )
    doc = Document(io.BytesIO(data))
    xml = "".join(p._p.xml for p in doc.paragraphs)
    assert 'CITATION "Smith\\\\" \\p "12"' in xml
