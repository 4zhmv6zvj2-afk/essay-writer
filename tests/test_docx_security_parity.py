"""Shared security parity contract between essay_writer.word.docx_ooxml and camp_cite.docx_io."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

import pytest
from docx import Document

from camp_cite.docx_io import DocxRefusalError, read_docx
from essay_writer.word.docx_ooxml import read_docx_bytes_bounded, validate_docx_archive

pytestmark = pytest.mark.contract

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _build_base_docx(path: Path) -> Path:
    doc = Document()
    doc.add_paragraph("Valid academic paragraph.")
    doc.save(str(path))
    return path


def _with_extra_members(
    base_docx: Path,
    dest_docx: Path,
    *,
    extra: list[tuple[str, bytes]],
    replace: dict[str, bytes] | None = None,
    compression: int = zipfile.ZIP_DEFLATED,
) -> Path:
    repl = replace or {}
    with (
        zipfile.ZipFile(base_docx, "r") as zin,
        zipfile.ZipFile(dest_docx, "w", compression=compression) as zout,
    ):
        for item in zin.infolist():
            if item.filename in repl:
                zout.writestr(item.filename, repl[item.filename])
            else:
                zout.writestr(item, zin.read(item.filename))
        for name, payload in extra:
            zout.writestr(name, payload)
    return dest_docx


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


def _assert_both_refuse(path: Path) -> None:
    with pytest.raises(ValueError):
        validate_docx_archive(path)
    with pytest.raises(DocxRefusalError):
        read_docx(path)


def test_positive_control_valid_docx_with_directory_entry(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    ok_docx = _with_extra_members(
        base,
        tmp_path / "valid_with_dir.docx",
        extra=[("word/", b"")],
    )
    raw = read_docx_bytes_bounded(ok_docx)
    assert raw
    validate_docx_archive(ok_docx)
    snap = read_docx(ok_docx)
    assert snap.body_paragraphs[0].text == "Valid academic paragraph."


def test_relative_tmp_symlink_ancestor_refused_by_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_dir = tmp_path / "real_docs"
    real_dir.mkdir()
    _build_base_docx(real_dir / "essay.docx")
    (tmp_path / "tmp").symlink_to(real_dir, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    rel_path = Path("tmp/essay.docx")

    with pytest.raises(ValueError, match="symlink"):
        read_docx_bytes_bounded(rel_path)
    with pytest.raises(ValueError, match="symlink"):
        validate_docx_archive(rel_path)
    with pytest.raises(DocxRefusalError) as exc_info:
        read_docx(rel_path)
    assert exc_info.value.code == "symlink-refused"


@pytest.mark.parametrize(
    ("label", "member_name"),
    [
        ("zip_slip", "../evil.xml"),
        ("dot_segment", "word/./document.xml"),
        ("double_slash", "word//document.xml"),
        ("trailing_slash_xml", "word/document.xml/"),
        ("trailing_whitespace", "word/document.xml "),
        ("leading_whitespace", " word/document.xml"),
        ("segment_whitespace", "word/ document.xml"),
        ("trailing_dot", "word/document.xml."),
        ("segment_trailing_dot", "word./document.xml"),
    ],
)
def test_unsafe_zip_member_names_refused_by_both(
    tmp_path: Path, label: str, member_name: str
) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    bad = _with_extra_members(
        base,
        tmp_path / f"{label}.docx",
        extra=[(member_name, b"<x/>")],
    )
    _assert_both_refuse(bad)


def test_casefolded_duplicate_entries_refused_by_both(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    dup = _with_extra_members(
        base,
        tmp_path / "casefold_dup.docx",
        extra=[
            ("WORD/Document.xml", f'<w:document xmlns:w="{_W_NS}"><w:body/></w:document>'.encode())
        ],
    )
    _assert_both_refuse(dup)


@pytest.mark.parametrize("decl", ["<!doctype", "<!entity", "<!DocType", "<!EnTiTy"])
@pytest.mark.parametrize("enc", ["utf-8", "utf-16le", "utf-16be", "utf-32le", "utf-32be"])
def test_mixed_case_xml_declarations_refused_across_encodings(
    tmp_path: Path, decl: str, enc: str
) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    payload = (
        '<?xml version="1.0"?>'
        f'{decl} foo [<!entity xxe SYSTEM "file:///etc/passwd">]>'
        f'<w:document xmlns:w="{_W_NS}"><w:body/></w:document>'
    ).encode(enc)
    bad = _with_extra_members(
        base,
        tmp_path / f"xxe_{enc}_{decl.lstrip('<!')}.docx",
        extra=[],
        replace={"word/document.xml": payload},
    )
    with pytest.raises(ValueError, match="disallowed XML"):
        validate_docx_archive(bad)
    with pytest.raises(DocxRefusalError) as exc_info:
        read_docx(bad)
    assert exc_info.value.code == "unsafe-xml"


def test_spoofed_compress_size_headers_refused_by_both(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    payload = (
        f'<w:document xmlns:w="{_W_NS}"><w:body><w:p><w:r><w:t>'
        + ("A" * 1_200_000)
        + "</w:t></w:r></w:p></w:body></w:document>"
    ).encode("utf-8")
    buf = io.BytesIO()
    with (
        zipfile.ZipFile(base, "r") as zin,
        zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            if item.filename == "word/document.xml":
                zout.writestr(item.filename, payload)
            else:
                zout.writestr(item, zin.read(item.filename))
    raw_large = buf.getvalue()

    zero_hdr = tmp_path / "spoof_zero.docx"
    zero_hdr.write_bytes(
        _patch_cd_compress_size(raw_large, target_name=b"word/document.xml", new_size=0)
    )
    with pytest.raises(ValueError, match="compressed"):
        validate_docx_archive(zero_hdr)
    with pytest.raises(DocxRefusalError) as exc_zero:
        read_docx(zero_hdr)
    assert exc_zero.value.code == "zip-bounds-exceeded"

    over_hdr = tmp_path / "spoof_over.docx"
    over_hdr.write_bytes(
        _patch_cd_compress_size(
            base.read_bytes(),
            target_name=b"word/document.xml",
            new_size=base.stat().st_size + 10_000,
        )
    )
    with pytest.raises(ValueError, match="compression header"):
        validate_docx_archive(over_hdr)
    with pytest.raises(DocxRefusalError) as exc_over:
        read_docx(over_hdr)
    assert exc_over.value.code == "zip-bounds-exceeded"


def test_split_payload_zip_bomb_refused_by_both(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    chunk_xml = b"<x>" + (b"A" * 400_000) + b"</x>"
    split_docx = _with_extra_members(
        base,
        tmp_path / "split_bomb.docx",
        extra=[(f"word/customXml/item{i}.xml", chunk_xml) for i in range(10)],
    )
    with pytest.raises(ValueError, match="compressed"):
        validate_docx_archive(split_docx)
    with pytest.raises(DocxRefusalError) as exc_info:
        read_docx(split_docx)
    assert exc_info.value.code == "zip-bounds-exceeded"

    # Spoofed overlapping compress_size fitting individually under archive_len must still fail.
    raw = split_docx.read_bytes()
    spoof_per_member = max(len(raw) - 100, 1)
    for i in range(10):
        raw = _patch_cd_compress_size(
            raw,
            target_name=f"word/customXml/item{i}.xml".encode(),
            new_size=spoof_per_member,
        )
    spoof_split = tmp_path / "split_bomb_spoofed.docx"
    spoof_split.write_bytes(raw)
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        validate_docx_archive(spoof_split)
    with pytest.raises(DocxRefusalError) as exc_spoof:
        read_docx(spoof_split)
    assert exc_spoof.value.code in {"zip-bounds-exceeded", "corrupt-docx"}
