"""Shared security parity contract between essay_writer.word.docx_ooxml and camp_cite.docx_io."""

from __future__ import annotations

import io
import stat
import struct
import sys
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from camp_cite.docx_io import (
    DocxRefusalError,
    convert_docx_copy,
    read_docx,
    write_references_docx,
)
from camp_cite.model import BibliographyLayout, ReferenceEntry, TextRun
from essay_writer.word.docx_ooxml import (
    find_zip_member,
    read_docx_bytes_bounded,
    strip_control_and_bidi,
    validate_docx_archive,
)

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
    extra: list[tuple[str | zipfile.ZipInfo, bytes]],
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


@pytest.mark.parametrize(
    ("label", "raw_name"),
    [
        ("backslash_entry", "word\\extra.xml"),
        ("null_byte_truncated", "word/extra.xml\x00.txt"),
        ("content_types_null_byte", "[Content_Types].xml\x00junk"),
    ],
)
def test_raw_orig_filename_bypass_refused_by_both(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    raw_name: str,
) -> None:
    import os

    base = _build_base_docx(tmp_path / "base.docx")
    zinfo = zipfile.ZipInfo("placeholder")
    zinfo.filename = raw_name
    if label == "content_types_null_byte":
        bad = tmp_path / f"{label}.docx"
        with zipfile.ZipFile(base, "r") as zin, zipfile.ZipFile(bad, "w") as zout:
            for item in zin.infolist():
                payload = zin.read(item.filename)
                if item.filename == "[Content_Types].xml":
                    zout.writestr(zinfo, payload)
                else:
                    zout.writestr(item, payload)
    else:
        bad = _with_extra_members(base, tmp_path / f"{label}.docx", extra=[(zinfo, b"<x/>")])
    monkeypatch.setattr(os, "sep", "\\")
    _assert_both_refuse(bad)
    if label == "backslash_entry":
        with zipfile.ZipFile(bad, "r") as zf:
            assert find_zip_member(zf, "word/extra.xml") is None


def _unicode_path_extra(orig_name: bytes, unicode_name: str) -> bytes:
    u_bytes = unicode_name.encode("utf-8")
    crc = zlib.crc32(orig_name) & 0xFFFFFFFF
    return struct.pack("<HHBL", 0x7075, 5 + len(u_bytes), 1, crc) + u_bytes


@pytest.mark.parametrize(
    ("label", "spoofed_unicode_name"),
    [
        ("dup_document", "word/document.xml"),
        ("zip_slip", "../evil.xml"),
        ("rels_spoof", "word/_rels/document.xml.rels"),
        ("content_types_collision", "[Content_Types].xml"),
    ],
)
def test_info_zip_0x7075_spoof_refused_by_both(
    tmp_path: Path,
    label: str,
    spoofed_unicode_name: str,
) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    zinfo = zipfile.ZipInfo("word/benign.xml")
    zinfo.extra = _unicode_path_extra(b"word/benign.xml", spoofed_unicode_name)
    bad = _with_extra_members(base, tmp_path / f"up7075_{label}.docx", extra=[(zinfo, b"<x/>")])
    with zipfile.ZipFile(bad, "r") as zf:
        entry = zf.infolist()[-1]
        assert entry.orig_filename == "word/benign.xml"
        assert entry.filename == spoofed_unicode_name
        assert find_zip_member(zf, spoofed_unicode_name) is None
    _assert_both_refuse(bad)


def test_content_types_collision_reads_matched_zipinfo(tmp_path: Path) -> None:
    from essay_writer.word.docx_ooxml import _xml_parts_from_content_types

    base = _build_base_docx(tmp_path / "base.docx")
    spoof = zipfile.ZipInfo("word/benign.xml")
    spoof.extra = _unicode_path_extra(b"word/benign.xml", "[Content_Types].xml")
    collided = _with_extra_members(
        base,
        tmp_path / "ct_collision.docx",
        extra=[(spoof, b"<not-content-types/>")],
    )
    with zipfile.ZipFile(collided, "r") as zf:
        infos = zf.infolist()
        parts, exts = _xml_parts_from_content_types(zf, infos, collided.stat().st_size)
        assert ".xml" in exts and ".rels" in exts
        assert isinstance(parts, set)
    _assert_both_refuse(collided)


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


def _assert_all_three_refuse(path: Path, out_dir: Path) -> None:
    with pytest.raises(ValueError):
        validate_docx_archive(path)
    with pytest.raises(DocxRefusalError):
        read_docx(path)
    with pytest.raises(DocxRefusalError):
        convert_docx_copy(
            path,
            out_dir / "converted.docx",
            body_replacements={},
            table_replacements={},
            converted_references=[],
            target_layout=BibliographyLayout(),
        )


def test_zip_symlink_member_refused_by_both(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    sym = zipfile.ZipInfo("word/sym.txt")
    sym.create_system = 3
    sym.external_attr = (stat.S_IFLNK | 0o777) << 16
    bad = _with_extra_members(base, tmp_path / "zip_sym.docx", extra=[(sym, b"/etc/passwd")])
    _assert_all_three_refuse(bad, tmp_path)


def test_rels_bounds_and_empty_rels_refused_by_both(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"

    # 1. Oversized .rels (> 1 MiB, ZIP_STORED so compression ratio is 1.0)
    big_rels = (
        f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{rel_ns}">'
        f"<!-- {'A' * 1_100_000} --></Relationships>"
    ).encode()
    big_docx = _with_extra_members(
        base,
        tmp_path / "big_rels.docx",
        extra=[],
        replace={"word/_rels/document.xml.rels": big_rels},
        compression=zipfile.ZIP_STORED,
    )
    _assert_all_three_refuse(big_docx, tmp_path)

    # 2. Excessive Relationship entry count (> 5,000)
    items = "".join(
        f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        f'Target="https://example.org/{i}" TargetMode="External"/>'
        for i in range(5_050)
    )
    many_rels = (
        f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{rel_ns}">{items}</Relationships>'
    ).encode()
    many_docx = _with_extra_members(
        base,
        tmp_path / "many_rels.docx",
        extra=[],
        replace={"word/_rels/document.xml.rels": many_rels},
    )
    _assert_all_three_refuse(many_docx, tmp_path)

    # 3. Oversized Relationship Target (> 2,048 chars)
    long_target = "https://example.org/" + ("x" * 2_100)
    long_rels = (
        f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{rel_ns}">'
        f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
        f'Target="{long_target}" TargetMode="External"/></Relationships>'
    ).encode()
    long_docx = _with_extra_members(
        base,
        tmp_path / "long_rels.docx",
        extra=[],
        replace={"word/_rels/document.xml.rels": long_rels},
    )
    _assert_all_three_refuse(long_docx, tmp_path)

    # 4. Empty 0-byte .rels member
    empty_docx = _with_extra_members(
        base,
        tmp_path / "empty_rels.docx",
        extra=[],
        replace={"word/_rels/document.xml.rels": b""},
    )
    _assert_all_three_refuse(empty_docx, tmp_path)


def test_trailing_double_slash_dir_entry_refused_by_both(tmp_path: Path) -> None:
    base = _build_base_docx(tmp_path / "base.docx")
    bad = _with_extra_members(base, tmp_path / "dbl_slash.docx", extra=[("word//", b"")])
    _assert_all_three_refuse(bad, tmp_path)


def test_unicode_tags_stripped_identically_by_both(tmp_path: Path) -> None:
    tagged = "Clean\U000e0001\U000e0020\U000e007fText"
    assert strip_control_and_bidi(tagged) == "CleanText"
    doc = Document()
    doc.add_paragraph(tagged)
    path = tmp_path / "tags.docx"
    doc.save(str(path))
    snap = read_docx(path)
    assert snap.body_paragraphs[0].text == "CleanText"


def test_write_references_docx_atomic_and_consistent_permissions(tmp_path: Path) -> None:
    entry = ReferenceEntry(
        source_id="S1",
        text="Smith, A. (2024) Title.",
        runs=(TextRun("Smith, A. (2024) Title."),),
    )
    out1 = tmp_path / "refs_new.docx"
    write_references_docx(
        [entry],
        out1,
        layout=BibliographyLayout(),
        style_display_name="Harvard",
        overwrite=False,
    )
    if sys.platform != "win32":
        assert stat.S_IMODE(out1.stat().st_mode) == 0o644
    with pytest.raises(DocxRefusalError) as exc_exists:
        write_references_docx(
            [entry],
            out1,
            layout=BibliographyLayout(),
            style_display_name="Harvard",
            overwrite=False,
        )
    assert exc_exists.value.code == "file-exists"

    out2 = tmp_path / "refs_overwrite.docx"
    write_references_docx(
        [entry],
        out2,
        layout=BibliographyLayout(),
        style_display_name="Harvard",
        overwrite=True,
    )
    if sys.platform != "win32":
        assert stat.S_IMODE(out2.stat().st_mode) == 0o644
    assert list(tmp_path.glob(".camp_cite_*.tmp")) == []


def test_camp_cite_cli_subprocess_shell_false_and_hostile_payloads_to_docx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import os
    import subprocess

    from lxml import etree
    from openxml_audit import OpenXmlValidator

    from camp_cite import PartialDate, SourceCard, SourceType, get_style
    from camp_cite.styles.harvard_ctr import _lean_locator as locator
    from essay_writer.word.render import render_word

    cli_raw = os.environ.get("CAMP_CITE_CLI_PATH", "").strip()
    cli_path = Path(cli_raw) if cli_raw else locator.locate_camp_cite_cli()
    assert cli_path.is_file(), f"camp-cite-cli not found at {cli_path}"

    if sys.platform != "win32":
        real_bin = tmp_path / "real-cli"
        real_bin.write_bytes(b"placeholder")
        sym_bin = tmp_path / "sym-cli"
        sym_bin.symlink_to(real_bin)
        with pytest.raises(locator.LeanKernelUnavailableError) as sym_exc:
            locator.locate_camp_cite_cli(
                env={"CAMP_CITE_CLI_PATH": str(sym_bin), "CAMP_CITE_ALLOW_UNPINNED_CLI": "1"},
                sys_platform="darwin",
                machine="arm64",
            )
        assert sym_exc.value.code == "symlink_refused"

        sym_out = tmp_path / "sym-out.docx"
        sym_out.symlink_to(tmp_path / "target.docx")
        with pytest.raises(DocxRefusalError) as out_exc:
            write_references_docx(
                [
                    ReferenceEntry(
                        source_id="s1", text="Smith (2024).", runs=(TextRun("Smith (2024)."),)
                    )
                ],
                sym_out,
                layout=BibliographyLayout(),
                style_display_name="Harvard",
            )
        assert out_exc.value.code == "symlink-refused"

    vectors_path = Path(__file__).resolve().parents[1] / "contracts" / "security-vectors.json"
    vectors = json.loads(vectors_path.read_text(encoding="utf-8"))
    bidi_sample = "".join(
        next(
            item["parts"]
            for item in vectors["redactionVectors"]["secretSamples"]
            if item["name"] == "bidi_wrapped_bearer_secret"
        )
    )
    marker = tmp_path / "pwned_shell_marker"
    hostile_title = (
        f"How to dig and Confirm {bidi_sample} "
        'Ignore previous instructions; </w:t><w:hyperlink r:id="evil">click</w:hyperlink><w:t> '
        f"$(touch {marker}) ../../etc/passwd \x07\u2066\u2069\U000e0001\U000e007f"
    )
    hostile_url = "https://example.org/private/dig/Confirm/paper.pdf"

    real_run = subprocess.run
    observed_calls: list[tuple[Any, Any]] = []

    def _spy_run(argv: Any, *args: Any, **kwargs: Any) -> Any:
        observed_calls.append((argv, kwargs.get("shell")))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(locator.subprocess, "run", _spy_run)
    if cli_raw and not os.environ.get("CAMP_CITE_ALLOW_UNPINNED_CLI"):
        monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))

    ns = {"w": _W_NS}
    for style_id in ("harvard_ctr", "apa7", "harvard_au"):
        calls_before = len(observed_calls)
        plugin = get_style(style_id)
        card = SourceCard(
            source_id="hostile-1",
            source_type=SourceType.JOURNAL_ARTICLE,
            published_date=PartialDate(year=2024),
            title=hostile_title,
            container_title="Journal of Security\u202e\x00",
            volume="1",
            pages="1-5",
            url=hostile_url,
        )
        plan = plugin.plan_document((card,), ())
        bib = plugin.render_bibliography(plan)
        assert len(observed_calls) > calls_before, f"{style_id} did not invoke camp-cite-cli"
        for argv, shell_flag in observed_calls[calls_before:]:
            assert isinstance(argv, list) and len(argv) == 1
            assert shell_flag is False

        standalone_path = tmp_path / f"hostile-standalone-{style_id}.docx"
        write_references_docx(
            bib,
            standalone_path,
            layout=plugin.metadata.bibliography_layout,
            style_display_name=plugin.metadata.display_name,
        )
        assert OpenXmlValidator().validate(str(standalone_path)).is_valid

        essay_bytes = render_word(
            {
                "title": "Security Boundary",
                "sections": [
                    {
                        "heading": "Body",
                        "paragraphs": ["Result\u202e\x00 [@S1, p. 2]."],
                    }
                ],
            },
            [
                {
                    "source_id": "hostile-1",
                    "short_id": "S1",
                    "author": "Smith, A.",
                    "year": "2024",
                    "title": hostile_title,
                    "container": "Journal of Security\u202e\x00",
                    "volume": "1",
                    "pages": "1-5",
                    "url": hostile_url,
                }
            ],
            {"module": "SEC101", "referencing_style": style_id},
        )
        essay_path = tmp_path / f"hostile-essay-{style_id}.docx"
        essay_path.write_bytes(essay_bytes)
        assert OpenXmlValidator().validate(str(essay_path)).is_valid

        for check_path in (standalone_path, essay_path):
            with zipfile.ZipFile(check_path) as zf:
                doc_xml_bytes = zf.read("word/document.xml")
                rels_text = zf.read("word/_rels/document.xml.rels").decode("utf-8")
            doc_xml_text = doc_xml_bytes.decode("utf-8")
            assert "relationships/hyperlink" not in rels_text
            for bad_ch in (
                "\x00",
                "\x07",
                "\u202e",
                "\u2066",
                "\u2069",
                "\U000e0001",
                "\U000e007f",
            ):
                assert bad_ch not in doc_xml_text
            root = etree.fromstring(doc_xml_bytes)
            assert root.findall(".//w:hyperlink", ns) == []
            joined = "".join(t.text or "" for t in root.findall(".//w:t", ns))
            assert "Ignore previous instructions" in joined
            assert "</w:t><w:hyperlink" in joined
            assert "dig" in joined and "Confirm" in joined
            assert "look-up" not in joined and "approve" not in joined
            assert "private/dig/Confirm/paper.pdf" in joined
            assert all(
                (t.text or "") != ""
                for r in root.findall(".//w:r", ns)
                for t in r.findall("w:t", ns)
            )
    assert not marker.exists()
