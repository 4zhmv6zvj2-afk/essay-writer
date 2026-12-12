"""Regression tests for security audit Low Batch B (parsers, XPath, DoS bounds, network)."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from helpers import ESSAY, open_sequence

from essay_writer import (
    cite_open,
    diary,
    docx_primitives,
    essay_draft,
    fingerprint,
    harvard_ref_check,
    intake,
    late_chain,
    projects,
    rewrite_baseline,
    sequence_handoff,
    student_voice,
    vision,
    word,
)


def test_cite_open_linear_scanners_handle_unclosed_tokens_quickly() -> None:
    n = 10_000
    assert cite_open._objects(b"1 0 obj " * n) == {}
    assert cite_open._streams(b"stream\n" * n) == []
    assert cite_open._paren_text(b"(abc\\" * n) == ""
    sample = b"1 0 obj\n<< /Length 20 >>\nstream\nBT (Hello \\(World\\)) Tj ET\nendstream\nendobj\n"
    objs = cite_open._objects(sample)
    assert 1 in objs
    streams = cite_open._streams(objs[1])
    assert streams == [b"BT (Hello \\(World\\)) Tj ET"]
    assert cite_open._paren_text(streams[0]) == "Hello (World)"


def test_diary_caps_entry_count_and_word_plan() -> None:
    brief = "Diary brief with 9999999 entries of 200 words each."
    assert diary.entry_count(brief) == diary.MAX_DIARY_ENTRIES
    plan = diary.section_word_plan(brief, part_count=50000)
    assert len(plan["sections"]) == diary.MAX_DIARY_ENTRIES


def test_write_papers_zip_streams_pdfs_and_skips_symlinks(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_pdf = tmp_path / "real.pdf"
    real_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    sym_pdf = tmp_path / "sym.pdf"
    sym_pdf.symlink_to(real_pdf)

    out_zip = tmp_path / "papers.zip"
    read_calls = {"count": 0}
    real_read_bytes = Path.read_bytes

    def _guard_read_bytes(self: Path) -> bytes:
        read_calls["count"] += 1
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", _guard_read_bytes)
    names = essay_draft.write_papers_zip(out_zip, [real_pdf, sym_pdf])
    assert names == ["real.pdf"]
    assert read_calls["count"] == 0
    with zipfile.ZipFile(out_zip) as archive:
        assert archive.namelist() == ["real.pdf"]


def _craft_xpath_injection_docx(path: Path) -> None:
    doc = Document()
    para = doc.add_paragraph("Introduction")
    p_pr = para._p.get_or_add_pPr()
    p_style = OxmlElement("w:pStyle")
    p_style.set(qn("w:val"), 'Heading1" or "a"="a')
    p_pr.append(p_style)
    doc.add_paragraph("Body paragraph line")
    doc.save(path)


def test_docx_readers_handle_xpath_hostile_style_ids(workspace: Path, tmp_path: Path) -> None:
    seq = open_sequence()
    bad_docx = tmp_path / "hostile-style.docx"
    _craft_xpath_injection_docx(bad_docx)

    doc = docx_primitives.open_docx_safe(bad_docx)
    styles = docx_primitives.docx_style_names(doc)
    assert docx_primitives.paragraph_style_name(doc.paragraphs[0], styles).startswith("Heading")

    # Every migrated reader should succeed without XPathEvalError.
    body, refs = harvard_ref_check._split(doc)
    assert isinstance(body, list) and isinstance(refs, list)
    headings, paras = intake._docx_parts(bad_docx)
    assert paras
    text, style = late_chain._paragraph_text_style(doc.paragraphs[0], styles)
    assert text == "Introduction" and style.startswith("Heading")
    assert word.read_citation_fields(doc, []).paragraphs[0] == "Introduction"

    out = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    _craft_xpath_injection_docx(out)
    assert rewrite_baseline._read_opened(seq, []) is not None


def test_vision_and_rewrite_docx_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"\x89PNG")
    sidecar = Path(str(photo) + ".txt")
    sidecar.write_text("a" * (vision.MAX_READING_CHARS * 4 + 10), encoding="utf-8")
    with pytest.raises(ValueError):
        vision.saved_photo_words(photo)

    # External relationship in _rewrite_docx should not crash.
    doc_path = tmp_path / "ext.docx"
    doc = Document()
    doc.add_paragraph("MOD1004AA-1 sample")
    doc.save(doc_path)

    class _FakeRel:
        is_external = True
        reltype = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header"

    real_open = docx_primitives.open_docx_safe

    def _patched_open(p: Any) -> Any:
        d = real_open(p)
        d.part.rels["rId999"] = _FakeRel()
        return d

    monkeypatch.setattr(docx_primitives, "open_docx_safe", _patched_open)
    projects._rewrite_docx(doc_path, "MOD1004AA-1", "MOD1004AA-2")


def test_sequence_handoff_pre_hash_size_and_dir_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Oversize zip rejected before reading bytes for SHA-256; streaming file_sha256 matches hashlib
    small_zip = tmp_path / "big.zip"
    small_zip.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    assert fingerprint.file_sha256(small_zip) == hashlib.sha256(small_zip.read_bytes()).hexdigest()
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_BYTES", 5)
    hash_called = {"flag": False}

    def _fail_hash(_path: Any) -> str:
        hash_called["flag"] = True
        raise AssertionError("file_sha256 should not run on oversized archive")

    monkeypatch.setattr(sequence_handoff, "file_sha256", _fail_hash)
    parsed, blocked = sequence_handoff._inspect_archive(small_zip)
    assert parsed is None and blocked is not None
    assert hash_called["flag"] is False

    # Directory flood capped via len(archive.infolist())
    monkeypatch.undo()
    monkeypatch.setattr(sequence_handoff, "MAX_ARCHIVE_FILES", 3)
    dir_zip = tmp_path / "dirs.zip"
    with zipfile.ZipFile(dir_zip, "w") as archive:
        for i in range(5):
            archive.writestr(f"sequence/d{i}/", b"")
    parsed2, blocked2 = sequence_handoff._inspect_archive(dir_zip)
    assert parsed2 is None and blocked2 is not None


def test_student_voice_sentinel_oob_and_word_field_backslash_escape() -> None:
    text = "Draft text with literal \x00999\x00 marker"
    assert "\x00999\x00" in student_voice.say(text)

    doc = Document()
    para = doc.add_paragraph()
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
    by_id = {"S1": sources[0]}
    word._render_span_text(para, "See [@S1, p. 12].", by_id, sources, [], 12)
    xml = para._p.xml
    assert 'CITATION "Smith\\\\" \\p "12"' in xml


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

    real_path_open = Path.open
    open_count = {"n": 0}

    def _counting_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == docx_path:
            open_count["n"] += 1
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(docx_primitives, "validate_docx_archive", _spy_validate)
    monkeypatch.setattr(docx_primitives, "Document", _spy_document)
    monkeypatch.setattr(Path, "open", _counting_open)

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

    # Oversized file rejected before buffering
    monkeypatch.undo()
    monkeypatch.setattr(docx_primitives, "MAX_DOCX_FILE_BYTES", 16)
    oversized_opened = {"flag": False}

    def _forbid_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == docx_path:
            oversized_opened["flag"] = True
            raise AssertionError("oversized file should not be opened")
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _forbid_open)
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.open_docx_safe(docx_path)
    assert oversized_opened["flag"] is False
    with pytest.raises(ValueError, match="size limit"):
        docx_primitives.validate_docx_archive(docx_path)

    # Growing file cannot bypass the cap while streaming
    monkeypatch.undo()
    tiny_path = tmp_path / "growing.docx"
    tiny_path.write_bytes(b"PK")
    monkeypatch.setattr(docx_primitives, "MAX_DOCX_FILE_BYTES", 8)
    bytes_read = {"n": 0}

    class _GrowingHandle:
        def __enter__(self) -> _GrowingHandle:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def read(self, size: int = -1) -> bytes:
            chunk = b"x" * (64 if size < 0 else size)
            bytes_read["n"] += len(chunk)
            return chunk

    def _growing_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == tiny_path:
            return _GrowingHandle()
        return real_path_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _growing_open)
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
