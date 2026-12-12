"""Regression tests for security audit Low Batch B (parsers, XPath, DoS bounds, network)."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from essay_writer import fingerprint, projects, sequence_handoff, student_voice
from essay_writer.brief import vision
from essay_writer.word import docx_primitives, essay_draft, word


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
