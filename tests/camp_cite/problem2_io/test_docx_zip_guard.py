"""Security and boundary unit tests for ``camp_cite._docx_zip_guard``."""

from __future__ import annotations

import io
import os
import stat
import struct
import sys
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from camp_cite import _docx_zip_guard as guard
from camp_cite import docx_io

_MINIMAL_DOC_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    b"<w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>"
)


def _zip_bytes(
    entries: list[tuple[str | zipfile.ZipInfo, bytes]], *, compress: int = zipfile.ZIP_DEFLATED
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compress) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def _patch_cd_compress_size(raw: bytes, *, target_name: bytes, new_size: int) -> bytes:
    buf = bytearray(raw)
    pos = 0
    patched = False
    while True:
        idx = buf.find(b"PK\x01\x02", pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", buf, idx + 28)[0]
        extra_len = struct.unpack_from("<H", buf, idx + 30)[0]
        comment_len = struct.unpack_from("<H", buf, idx + 32)[0]
        name = bytes(buf[idx + 46 : idx + 46 + name_len])
        if name == target_name:
            struct.pack_into("<I", buf, idx + 20, new_size)
            patched = True
        pos = idx + 46 + name_len + extra_len + comment_len
    assert patched, f"Central directory entry {target_name!r} not found"
    return bytes(buf)


def test_docx_io_reexports_guard_symbols_identically() -> None:
    for name in (
        "DocxRefusalError",
        "MAX_DOCX_FILE_BYTES",
        "MAX_DOCX_ENTRIES",
        "MAX_DOCX_TOTAL_UNCOMPRESSED",
        "MAX_DOCX_MEMBER_BYTES",
        "MAX_DOCX_MEMBER_NAME_BYTES",
        "MAX_COMPRESSION_RATIO",
        "COMPRESSION_RATIO_MIN_BYTES",
        "reject_symlink_chain",
        "_strip_control_and_bidi",
        "_read_file_bytes_bounded",
        "_read_and_check_zip_member",
        "_validate_and_read_zip_members",
        "_write_bytes_atomic",
    ):
        assert getattr(docx_io, name) is getattr(guard, name), name


def test_strip_control_and_bidi_removes_unsafe_chars() -> None:
    assert guard._strip_control_and_bidi("") == ""
    dirty = "A\x00B\x08C\x0bD\x0cE\x1fF\x7fG\u202eH\u2066I\u200eJ\U000e0001K\t\n L"
    assert guard._strip_control_and_bidi(dirty) == "ABCDEFGHIJK\t\n L"


def test_strip_control_and_bidi_matches_forbidden_control_parity_and_docx_xml(
    tmp_path: Path,
) -> None:
    from camp_cite.model import BibliographyLayout, ReferenceEntry, TextRun

    forbidden = (
        "\x00\x08\x0b\x0c\x1f\x7f\x85\x9b\u00ad\u034f\u061c\u180e"
        "\u200b\u200e\u200f\u2028\u2029\u202a\u202e\u2060\u2066\u2069"
        "\ud800\ufeff\ufff9\ufffa\ufffb\ufffe\uffff\U000e0000\U000e0100\U000e0fff"
    )
    preserved = "\t\n\r\u200c\u200d"
    assert guard._strip_control_and_bidi(f"X{forbidden}{preserved}Y") == f"X{preserved}Y"

    out_path = tmp_path / "sanitized.docx"
    entry = ReferenceEntry(
        source_id="S1",
        text="Smith, A. (2024) Title\x9b[31m\u034f\U000e0100\x85\u200dSafe.",
        runs=(TextRun("Smith, A. (2024) Title\x9b[31m\u034f\U000e0100\x85\u200dSafe."),),
    )
    docx_io.write_references_docx(
        (entry,),
        out_path,
        layout=BibliographyLayout(),
        style_display_name="Test\x9bStyle",
        heading="References\u034f",
        overwrite=True,
    )
    with zipfile.ZipFile(out_path, "r") as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
    for bad in ("\x9b", "\u034f", "\U000e0100", "\x85"):
        assert bad not in doc_xml
    assert "\u200d" in doc_xml
    assert "Title[31m\u200dSafe." in doc_xml


def test_reject_symlink_chain_refuses_file_and_relative_tmp_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    real_file = real_dir / "paper.docx"
    real_file.write_bytes(b"ok")

    direct_link = tmp_path / "link.docx"
    direct_link.symlink_to(real_file)
    with pytest.raises(guard.DocxRefusalError) as exc_direct:
        guard.reject_symlink_chain(direct_link)
    assert exc_direct.value.code == "symlink-refused"

    workdir = tmp_path / "workdir"
    workdir.mkdir()
    (workdir / "tmp").symlink_to(real_dir, target_is_directory=True)
    monkeypatch.chdir(workdir)
    with pytest.raises(guard.DocxRefusalError) as exc_rel:
        guard.reject_symlink_chain(Path("tmp/paper.docx"))
    assert exc_rel.value.code == "symlink-refused"


def test_read_file_bytes_bounded_missing_symlink_oversized_and_non_regular(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(guard.DocxRefusalError) as exc_missing:
        guard._read_file_bytes_bounded(tmp_path / "missing.docx")
    assert exc_missing.value.code == "file-not-found"

    # Directory (non-regular file)
    folder = tmp_path / "not_a_file.docx"
    folder.mkdir()
    with pytest.raises(guard.DocxRefusalError) as exc_dir:
        guard._read_file_bytes_bounded(folder)
    assert exc_dir.value.code == ("io-error" if sys.platform == "win32" else "invalid-file")

    # FIFO mode reported by fstat (avoids blocking open on a real FIFO)
    regular = tmp_path / "doc.docx"
    regular.write_bytes(b"123456789")
    real_fstat = os.fstat
    monkeypatch.setattr(
        guard.os,
        "fstat",
        lambda _fd: SimpleNamespace(st_mode=stat.S_IFIFO | 0o644, st_size=0),
    )
    with pytest.raises(guard.DocxRefusalError) as exc_fifo:
        guard._read_file_bytes_bounded(regular)
    assert exc_fifo.value.code == "invalid-file"
    monkeypatch.setattr(guard.os, "fstat", real_fstat)

    # Oversized via st_size check
    monkeypatch.setattr(guard, "MAX_DOCX_FILE_BYTES", 8)
    with pytest.raises(guard.DocxRefusalError) as exc_large:
        guard._read_file_bytes_bounded(regular)
    assert exc_large.value.code == "file-too-large"

    # Oversized discovered during streaming read (st_size under-reported)
    monkeypatch.setattr(
        guard.os,
        "fstat",
        lambda _fd: SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=4),
    )
    with pytest.raises(guard.DocxRefusalError) as exc_stream_large:
        guard._read_file_bytes_bounded(regular)
    assert exc_stream_large.value.code == "file-too-large"

    # Symlink refused on bounded read
    monkeypatch.setattr(guard.os, "fstat", real_fstat)
    monkeypatch.setattr(guard, "MAX_DOCX_FILE_BYTES", 1024)
    link = tmp_path / "shortcut.docx"
    link.symlink_to(regular)
    with pytest.raises(guard.DocxRefusalError) as exc_sym:
        guard._read_file_bytes_bounded(link)
    assert exc_sym.value.code == "symlink-refused"

    # Valid regular file read
    assert guard._read_file_bytes_bounded(regular) == b"123456789"


@pytest.mark.parametrize(
    "marker",
    [
        b"EncryptionInfo",
        b"EncryptedPackage",
        "EncryptionInfo".encode("utf-16le"),
        "EncryptedPackage".encode("utf-16le"),
    ],
)
def test_validate_zip_ole_encrypted_vs_legacy_doc(marker: bytes) -> None:
    encrypted = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + marker + b"\x00" * 32
    with pytest.raises(guard.DocxRefusalError) as exc_enc:
        guard._validate_and_read_zip_members(encrypted)
    assert exc_enc.value.code == "encrypted-docx"

    legacy = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    with pytest.raises(guard.DocxRefusalError) as exc_leg:
        guard._validate_and_read_zip_members(legacy)
    assert exc_leg.value.code == "legacy-doc"


def test_validate_zip_corrupt_missing_doc_entry_bomb_and_symlink_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(guard.DocxRefusalError) as exc_corrupt:
        guard._validate_and_read_zip_members(b"not a zip")
    assert exc_corrupt.value.code == "corrupt-docx"

    # Missing word/document.xml
    no_doc = _zip_bytes([("word/styles.xml", b"<s/>")])
    with pytest.raises(guard.DocxRefusalError) as exc_missing:
        guard._validate_and_read_zip_members(no_doc)
    assert exc_missing.value.code == "corrupt-docx"
    assert "word/document.xml" in exc_missing.value.reason

    # Entry-count bomb
    monkeypatch.setattr(guard, "MAX_DOCX_ENTRIES", 2)
    too_many = _zip_bytes(
        [
            ("word/document.xml", _MINIMAL_DOC_XML),
            ("word/a.xml", b"<a/>"),
            ("word/b.xml", b"<b/>"),
        ]
    )
    with pytest.raises(guard.DocxRefusalError) as exc_entries:
        guard._validate_and_read_zip_members(too_many)
    assert exc_entries.value.code == "zip-bounds-exceeded"

    # Symlink entry inside ZIP
    monkeypatch.setattr(guard, "MAX_DOCX_ENTRIES", 2_000)
    sym_info = zipfile.ZipInfo("word/link.xml")
    sym_info.create_system = 3
    sym_info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with_sym = _zip_bytes([("word/document.xml", _MINIMAL_DOC_XML), (sym_info, b"../secret")])
    with pytest.raises(guard.DocxRefusalError) as exc_sym_entry:
        guard._validate_and_read_zip_members(with_sym)
    assert exc_sym_entry.value.code == "corrupt-docx"
    assert "symbolic link" in exc_sym_entry.value.reason.casefold()


def test_validate_zip_compression_bomb_and_spoofed_header() -> None:
    bomb = _zip_bytes([("word/document.xml", b"A" * (2 * 1024 * 1024))])
    with pytest.raises(guard.DocxRefusalError) as exc_bomb:
        guard._validate_and_read_zip_members(bomb)
    assert exc_bomb.value.code == "zip-bounds-exceeded"

    # Spoofed zero compress_size header on large payload
    large_doc = _zip_bytes(
        [
            (
                "word/document.xml",
                b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                b"<w:body><w:p><w:r><w:t>"
                + (b"B" * 600_000)
                + b"</w:t></w:r></w:p></w:body></w:document>",
            )
        ]
    )
    spoofed = _patch_cd_compress_size(large_doc, target_name=b"word/document.xml", new_size=0)
    with pytest.raises(guard.DocxRefusalError) as exc_spoof:
        guard._validate_and_read_zip_members(spoofed)
    assert exc_spoof.value.code == "zip-bounds-exceeded"


@pytest.mark.parametrize(
    "bad_name",
    [
        "../evil.xml",
        "word/./document.xml",
        "word//document.xml",
        "word/document.xml/",
        "word/extra.xml ",
        "word/ extra.xml",
        "word/extra.xml.",
        "word\\document.xml",
        "word\\extra.xml",
        "word/extra.xml\x00.txt",
        "/word/extra.xml",
        "C:evil.xml",
        "WORD/Document.xml",
    ],
)
def test_validate_zip_path_traversal_and_casefold_duplicates(bad_name: str) -> None:
    zinfo = zipfile.ZipInfo("placeholder")
    zinfo.filename = bad_name
    raw = _zip_bytes([("word/document.xml", _MINIMAL_DOC_XML), (zinfo, b"<x/>")])
    with pytest.raises(guard.DocxRefusalError) as exc:
        guard._validate_and_read_zip_members(raw)
    assert exc.value.code == "corrupt-docx"


def test_validate_zip_refuses_raw_backslash_when_zipfile_normalizes_sep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    zinfo = zipfile.ZipInfo("placeholder")
    zinfo.filename = "word\\extra.xml"
    raw = _zip_bytes([("word/document.xml", _MINIMAL_DOC_XML), (zinfo, b"<x/>")])
    monkeypatch.setattr(os, "sep", "\\")
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        entry = zf.infolist()[1]
        assert entry.orig_filename == "word\\extra.xml"
        assert entry.filename == "word/extra.xml"
    with pytest.raises(guard.DocxRefusalError) as exc:
        guard._validate_and_read_zip_members(raw)
    assert exc.value.code == "corrupt-docx"


def _unicode_path_extra(orig_name: bytes, unicode_name: str) -> bytes:
    u_bytes = unicode_name.encode("utf-8")
    crc = zlib.crc32(orig_name) & 0xFFFFFFFF
    return struct.pack("<HHBL", 0x7075, 5 + len(u_bytes), 1, crc) + u_bytes


@pytest.mark.parametrize(
    "spoofed_unicode_name",
    [
        "word/document.xml",
        "../evil.xml",
        "word/_rels/document.xml.rels",
        "EncryptionInfo",
        "word/" + ("a" * 600) + ".xml",
        "word\\extra.xml",
        "word/extra.xml\x00.txt",
    ],
)
def test_validate_zip_refuses_info_zip_0x7075_spoofed_filename(
    spoofed_unicode_name: str,
) -> None:
    zinfo = zipfile.ZipInfo("word/benign.xml")
    zinfo.extra = _unicode_path_extra(b"word/benign.xml", spoofed_unicode_name)
    raw = _zip_bytes([("word/document.xml", _MINIMAL_DOC_XML), (zinfo, b"<x/>")])
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        entry = zf.infolist()[1]
        assert entry.orig_filename == "word/benign.xml"
        assert entry.filename != entry.orig_filename
    with pytest.raises(guard.DocxRefusalError) as exc:
        guard._validate_and_read_zip_members(raw)
    assert exc.value.code == "corrupt-docx"


def test_validate_zip_accepts_valid_archive_and_directory_entry() -> None:
    raw = _zip_bytes([("word/", b""), ("word/document.xml", _MINIMAL_DOC_XML)])
    members = guard._validate_and_read_zip_members(raw)
    assert members["word/document.xml"] == _MINIMAL_DOC_XML


def test_write_bytes_atomic_refuses_existing_without_overwrite(tmp_path: Path) -> None:
    dest = tmp_path / "out.docx"
    guard._write_bytes_atomic(dest, b"first", overwrite=False)
    assert dest.read_bytes() == b"first"

    with pytest.raises(guard.DocxRefusalError) as exc:
        guard._write_bytes_atomic(dest, b"second", overwrite=False)
    assert exc.value.code == "file-exists"
    assert dest.read_bytes() == b"first"

    guard._write_bytes_atomic(dest, b"updated", overwrite=True)
    assert dest.read_bytes() == b"updated"


def test_docx_io_xml_walkers_handle_deep_nesting_without_recursion_error() -> None:
    from lxml import etree

    from camp_cite import docx_io

    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

    def _nested_p(depth: int, inner: str) -> object:
        xml = (
            f'<w:p xmlns:w="{w_ns}">'
            + ("<w:customXml>" * depth)
            + inner
            + ("</w:customXml>" * depth)
            + "</w:p>"
        )
        parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
        return etree.fromstring(xml.encode("utf-8"), parser=parser)

    deep_p = _nested_p(1500, "<w:r><w:t>too-deep</w:t></w:r>")
    para, has_tracked, txbx_count, native_fields = docx_io._extract_paragraph(
        deep_p,
        index=0,
        style_names={},
        in_table=False,
        location_prefix="Paragraph",
        third_party_out=set(),
        mismatches_out=[],
    )
    assert para.text == ""
    assert not has_tracked and txbx_count == 0 and native_fields == 0
    assert docx_io._collect_visible_run_segments(deep_p) == []

    # Depth strictly within _MAX_XML_WALK_DEPTH (64) extracts unchanged.
    ok_p = _nested_p(20, "<w:r><w:t>nested-ok</w:t></w:r>")
    ok_para, _, _, _ = docx_io._extract_paragraph(
        ok_p,
        index=0,
        style_names={},
        in_table=False,
        location_prefix="Paragraph",
        third_party_out=set(),
        mismatches_out=[],
    )
    assert ok_para.text == "nested-ok"
    segs = docx_io._collect_visible_run_segments(ok_p)
    assert "".join(seg[2] for seg in segs) == "nested-ok"
