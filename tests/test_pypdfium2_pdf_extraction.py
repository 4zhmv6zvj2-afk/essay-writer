"""Tests for pypdfium2-backed PDF text extraction, normalization, fallback, and safety caps."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from helpers import make_standard_pdf, open_sequence, unquoted_exact

from essay_writer.citations import cite_open, pdf_extract, pdf_folio_extract, pdf_gaps
from essay_writer.citations.cite_open import read_gathered_text

# Pre-built AES-128 (ISO 32000-1 V=4/R=4) owner-locked PDF with an empty user password
# containing:
#   "Alice Example (2022) Encrypted academic paper"
#   "Regional terminals absorb seasonal congestion shocks."
#   "19"
_AES128_EMPTY_USER_PASSWORD_PDF_B64 = (
    "JVBERi0xLjYKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4K"
    "ZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4K"
    "ZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAg"
    "MCA2MTIgNzkyXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA0IDAgUiA+PiA+PiAvQ29udGVu"
    "dHMgNSAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUx"
    "IC9CYXNlRm9udCAvSGVsdmV0aWNhIC9FbmNvZGluZyAvV2luQW5zaUVuY29kaW5nID4+CmVuZG9i"
    "ago1IDAgb2JqCjw8IC9MZW5ndGggMTkyID4+CnN0cmVhbQpmZWRjYmE5ODc2NTQzMjEwISketptx"
    "QmCogeOkgNkOROdy+yi6XYNS8PqJIc8XcUTBqinNDSNQFXV3ShGZD3qdF43lLNpHsxAx3jPzzAna"
    "4nj9U8SOQlhBZta5L8Us4k5YSOdXH3WZwAMsqw5LXxVKwax38ubwrPRhDhSBnH6EBgO0TMj2OZlk"
    "E3SzlDOABeLJ8UWCxo53LppmbZ3vQjwyF51k7OhBQZqO+3hRa55hv7m5Lvkd8A1ypRe+PkdrqekK"
    "ZW5kc3RyZWFtCmVuZG9iago2IDAgb2JqCjw8IC9GaWx0ZXIgL1N0YW5kYXJkIC9WIDQgL1IgNCAv"
    "TGVuZ3RoIDEyOCAvUCAtNCAvTyA8MTY2RjFBNjgwRDcxMUVCMkZCMTE1N0Q5NDQyRDg4RTk2NTRE"
    "Qzk3OUI2M0ZGNTcwODdEQUYzNkJCMDc3OURDND4gL1UgPEQzQ0Q1NzRCNTZEQzVGOEUxQTE5QjVF"
    "Rjc2QjQyMjFDMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA+IC9DRiA8PCAvU3RkQ0Yg"
    "PDwgL0F1dGhFdmVudCAvRG9jT3BlbiAvQ0ZNIC9BRVNWMiAvTGVuZ3RoIDE2ID4+ID4+IC9TdG1G"
    "IC9TdGRDRiAvU3RyRiAvU3RkQ0YgPj4KZW5kb2JqCnhyZWYKMCA3CjAwMDAwMDAwMDAgNjU1MzUg"
    "ZiAKMDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDY0IDAwMDAwIG4gCjAwMDAwMDAxMjEgMDAw"
    "MDAgbiAKMDAwMDAwMDI0NyAwMDAwMCBuIAowMDAwMDAwMzQ0IDAwMDAwIG4gCjAwMDAwMDA1ODcg"
    "MDAwMDAgbiAKdHJhaWxlcgo8PCAvU2l6ZSA3IC9Sb290IDEgMCBSIC9FbmNyeXB0IDYgMCBSIC9J"
    "RCBbPDMwMzEzMjMzMzQzNTM2MzczODM5NjE2MjYzNjQ2NTY2PiA8MzAzMTMyMzMzNDM1MzYzNzM4"
    "Mzk2MTYyNjM2NDY1NjY+XSA+PgpzdGFydHhyZWYKODg2CiUlRU9GCg=="
)

# Pre-built AES-128 (ISO 32000-1 V=4/R=4) encrypted PDF requiring a non-empty user password
# containing:
#   "Locked content should not leak as raw bytes."
_AES128_LOCKED_USER_PASSWORD_PDF_B64 = (
    "JVBERi0xLjYKJeLjz9MKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4K"
    "ZW5kb2JqCjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4K"
    "ZW5kb2JqCjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAg"
    "MCA2MTIgNzkyXSAvUmVzb3VyY2VzIDw8IC9Gb250IDw8IC9GMSA0IDAgUiA+PiA+PiAvQ29udGVu"
    "dHMgNSAwIFIgPj4KZW5kb2JqCjQgMCBvYmoKPDwgL1R5cGUgL0ZvbnQgL1N1YnR5cGUgL1R5cGUx"
    "IC9CYXNlRm9udCAvSGVsdmV0aWNhIC9FbmNvZGluZyAvV2luQW5zaUVuY29kaW5nID4+CmVuZG9i"
    "ago1IDAgb2JqCjw8IC9MZW5ndGggOTYgPj4Kc3RyZWFtCmZlZGNiYTk4NzY1NDMyMTC2nas9FwAa"
    "KpeJSjIvSiWGKDtreyDxH4AWuqj5aYcJjo31hziEv12OqqqqB9AKedh1qu6yZz5IqJOTwqKsqnEo"
    "XZ/8eWdloJvCaFXIwXtAsQplbmRzdHJlYW0KZW5kb2JqCjYgMCBvYmoKPDwgL0ZpbHRlciAvU3Rh"
    "bmRhcmQgL1YgNCAvUiA0IC9MZW5ndGggMTI4IC9QIC00IC9PIDw0Q0I1MzU1MjI2NzZCOTgzRkU2"
    "MjZBQTcwNDk5RDdBRjNFRTk4OEFCNjYxOTlEMEY1MkQ3NTJCQkZBMjQ0MjZFPiAvVSA8REE4NEFD"
    "NzZBMUY4RjBEM0JGOEFFRjEwRTBBNTdGQzQwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAw"
    "MD4gL0NGIDw8IC9TdGRDRiA8PCAvQXV0aEV2ZW50IC9Eb2NPcGVuIC9DRk0gL0FFU1YyIC9MZW5n"
    "dGggMTYgPj4gPj4gL1N0bUYgL1N0ZENGIC9TdHJGIC9TdGRDRiA+PgplbmRvYmoKeHJlZgowIDcK"
    "MDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAwMDAwNjQgMDAwMDAg"
    "biAKMDAwMDAwMDEyMSAwMDAwMCBuIAowMDAwMDAwMjQ3IDAwMDAwIG4gCjAwMDAwMDAzNDQgMDAw"
    "MDAgbiAKMDAwMDAwMDQ5MCAwMDAwMCBuIAp0cmFpbGVyCjw8IC9TaXplIDcgL1Jvb3QgMSAwIFIg"
    "L0VuY3J5cHQgNiAwIFIgL0lEIFs8MzAzMTMyMzMzNDM1MzYzNzM4Mzk2MTYyNjM2NDY1NjY+IDwz"
    "MDMxMzIzMzM0MzUzNjM3MzgzOTYxNjI2MzY0NjU2Nj5dID4+CnN0YXJ0eHJlZgo3ODkKJSVFT0YK"
)


def _assemble_pdf(
    objects: dict[int, bytes],
    *,
    root_id: int = 1,
) -> bytes:
    """Assemble a valid PDF 1.6 document with an accurate byte-offset xref table."""
    max_id = max(objects)
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {max_id + 1} /Root {root_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def _tounicode_pdf(lines: list[str]) -> bytes:
    """Build a valid PDF using a custom ToUnicode CMap and hex glyph strings (no ASCII parens)."""
    unique_chars: list[str] = []
    char_to_code: dict[str, int] = {}
    for line in lines:
        for ch in line:
            if ch not in char_to_code:
                code = len(unique_chars) + 1
                assert code <= 0xFE, "too many unique characters for single-byte test CMap"
                char_to_code[ch] = code
                unique_chars.append(ch)

    bf_entries = "\n".join(f"<{code:02X}> <{ord(ch):04X}>" for ch, code in char_to_code.items())
    cmap = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<01> <FF>\n"
        "endcodespacerange\n"
        f"{len(char_to_code)} beginbfchar\n"
        f"{bf_entries}\n"
        "endbfchar\n"
        "endcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    ).encode("ascii")

    stream_ops = ["BT", "/F1 12 Tf", "72 720 Td"]
    for idx, line in enumerate(lines):
        if idx > 0:
            stream_ops.append("0 -18 Td")
        hex_codes = "".join(f"{char_to_code[ch]:02X}" for ch in line)
        stream_ops.append(f"<{hex_codes}> Tj")
    stream_ops.append("ET")
    content_stream = "\n".join(stream_ops).encode("ascii")

    widths = " ".join("500" for _ in range(len(unique_chars)))
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 6 0 R >>"
        ),
        4: (
            f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            f"/FirstChar 1 /LastChar {len(unique_chars)} /Widths [{widths}] "
            f"/ToUnicode 5 0 R >>"
        ).encode("ascii"),
        5: f"<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"\nendstream",
        6: (
            f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
            + content_stream
            + b"\nendstream"
        ),
    }
    return _assemble_pdf(objects)


def _standard_pages_pdf(pages: list[list[str]]) -> bytes:
    """Build a valid multi-page PDF with Helvetica font and explicit line positioning."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for page_lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        if page_lines:
            ops = ["BT", "/F1 12 Tf", "72 720 Td"]
            for idx, line in enumerate(page_lines):
                if idx > 0:
                    ops.append("0 -18 Td")
                escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"({escaped}) Tj")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1")
        else:
            stream = b""
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    return _assemble_pdf(objects)


def _tj_kerning_pdf(tj_array_expr: str) -> bytes:
    """Build a valid PDF with a TJ kerning array in its content stream."""
    stream = f"BT\n/F1 12 Tf\n72 720 Td\n{tj_array_expr} TJ\nET".encode("latin-1")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        5: f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
    }
    return _assemble_pdf(objects)


def test_tounicode_cmap_and_ligatures_extract_cleanly(tmp_path: Path) -> None:
    """CID/ToUnicode hex glyph streams and Unicode ligatures decode cleanly to searchable text."""
    pdf_bytes = _tounicode_pdf(
        [
            "Smith, J. (2023) Maritime supply chains",
            "Ef\ufb01cient \ufb02ows rely on o\ufb00shore bu\ufb00ers and tra\ufb03c ba\ufb04es.",
            "Soft\u00adhyphenated corridors stay unbroken.",
            "42",
        ]
    )
    pdf_path = tmp_path / "elsevier-cid.pdf"
    pdf_path.write_bytes(pdf_bytes)

    opened = cite_open.open_for_citation(pdf_path)
    assert "Smith, J. (2023) Maritime supply chains" in opened.text
    assert "Efficient flows rely on offshore buffers and traffic baffles." in opened.text
    assert "Softhyphenated corridors stay unbroken." in opened.text
    assert "\r" not in opened.text
    assert "\ufb01" not in opened.text
    assert "\ufb02" not in opened.text
    assert "\u00ad" not in opened.text
    assert opened.year == "2023"
    assert "42" in opened.printed_pages
    assert opened.unquoted is False


def test_tj_kerning_array_reconstructs_single_line_sentence(workspace: Path) -> None:
    """TJ kerning arrays stay intact so exact-sentence matching and read_gathered_text match 1:1."""
    module = "PDF1001AA"
    seq = open_sequence(module)
    folder = workspace / "uploads" / module
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "kerning.pdf"
    pdf_path.write_bytes(
        _tj_kerning_pdf("[(The ) -15 (Strait ) 10 (han) -20 (dles ) -5 (crude ) 15 (flows.)]")
    )

    sentence = "The Strait handles crude flows."
    opened = cite_open.open_for_citation(pdf_path, seq)
    gathered = read_gathered_text(pdf_path, seq)

    assert sentence in opened.text
    assert gathered == opened.text
    assert sentence in unquoted_exact(sentence, [gathered])


def test_aes128_empty_user_password_pdf_extracts_text(tmp_path: Path) -> None:
    """AES-128 owner-locked PDFs with an empty user password extract cleanly."""
    pdf_bytes = base64.b64decode(_AES128_EMPTY_USER_PASSWORD_PDF_B64)
    pdf_path = tmp_path / "encrypted.pdf"
    pdf_path.write_bytes(pdf_bytes)

    opened = cite_open.open_for_citation(pdf_path)
    assert "Regional terminals absorb seasonal congestion shocks." in opened.text
    assert opened.year == "2022"
    assert "19" in opened.printed_pages
    assert opened.unquoted is False


def test_aes128_nonempty_user_password_does_not_leak_ciphertext(tmp_path: Path) -> None:
    """A password-locked PDF requiring a user password records a gap instead of ciphertext noise."""
    pdf_bytes = base64.b64decode(_AES128_LOCKED_USER_PASSWORD_PDF_B64)
    pdf_path = tmp_path / "locked.pdf"
    pdf_path.write_bytes(pdf_bytes)

    opened = cite_open.open_for_citation(pdf_path)
    assert opened.text == ""
    assert opened.unquoted is True
    gaps_path = tmp_path / pdf_gaps.GAPS_NAME
    assert gaps_path.is_file()
    gaps = json.loads(gaps_path.read_text(encoding="utf-8"))["gaps"]
    assert any(
        gap.get("source") == "locked.pdf" and gap.get("reason") == "no extractable text"
        for gap in gaps
    )


def test_normalize_page_text_handles_ligatures_line_endings_and_diacritics() -> None:
    """Normalization cleans CRLF, ligatures, soft hyphens, NBSP, and diacritics without altering punctuation."""
    raw = (
        "Ef\ufb01cient\u00a0\ufb02ows\r\n"
        "o\ufb00shore tra\ufb03c ba\ufb04es\r"
        "Soft\u00adhyphen and M\u00a8uller and Mu\u0308ller \u2014 \u201cexact\u201d; it's 2\u00b2."
    )
    cleaned = pdf_extract.normalize_page_text(raw)
    assert cleaned == (
        "Efficient flows\n"
        "offshore traffic baffles\n"
        "Softhyphen and M\u00fcller and M\u00fcller \u2014 \u201cexact\u201d; it's 2\u00b2."
    )


def test_valid_xref_without_font_falls_back_and_image_only_with_metadata_stays_blank(
    tmp_path: Path,
) -> None:
    """Zero-text pypdfium2 docs fall back for real text streams only, keeping scanned PDFs blank."""
    stream = b"BT /F1 12 Tf 72 720 Td (Fallback recovered line) Tj ET"
    no_font_pdf = _assemble_pdf(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
            4: f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream",
        }
    )
    no_font_path = tmp_path / "no-font.pdf"
    no_font_path.write_bytes(no_font_pdf)
    assert "Fallback recovered line" in cite_open.open_for_citation(no_font_path).text

    # An image-only PDF with metadata strings must stay blank and record a read gap.
    scanned_stream = b"q 612 0 0 792 0 0 cm /Im0 Do Q"
    scanned_pdf = _assemble_pdf(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>",
            4: (
                f"<< /Length {len(scanned_stream)} >>\nstream\n".encode("ascii")
                + scanned_stream
                + b"\nendstream"
            ),
            5: b"<< /Producer (Scanner Utility 1.0) /Title (Scan Metadata) >>",
        }
    )
    scanned_path = tmp_path / "scanned.pdf"
    scanned_path.write_bytes(scanned_pdf)
    scanned = cite_open.open_for_citation(scanned_path)
    assert scanned.text == ""
    assert scanned.unquoted is True


def test_repeated_open_is_deterministic_and_matches_read_gathered_text(workspace: Path) -> None:
    """Repeated open_for_citation calls are deterministic and match read_gathered_text 1:1."""
    module = "PDF1002AA"
    seq = open_sequence(module)
    folder = workspace / "uploads" / module
    folder.mkdir(parents=True, exist_ok=True)
    pdf_path = folder / "tounicode-cache.pdf"
    pdf_path.write_bytes(
        _tounicode_pdf(
            [
                "Alice Example (2023) Port logistics",
                "Ef\ufb01cient berths reduce vessel queue delays.",
                "12",
            ]
        )
    )

    first = cite_open.open_for_citation(pdf_path, seq)
    second = cite_open.open_for_citation(pdf_path, seq)
    gathered = read_gathered_text(pdf_path, seq)
    assert first == second
    assert gathered == first.text
    assert "Efficient berths reduce vessel queue delays." in gathered


def test_minimal_synthetic_pdf_without_xref_falls_back_cleanly(tmp_path: Path) -> None:
    """Minimal synthetic PDFs lacking an xref table fall back to the lightweight stream parser."""
    stream = b"BT /F1 12 Tf 72 720 Td (Bob Example \\(2021\\) Synthetic note) Tj (7) Tj ET"
    synthetic = (
        b"%PDF-1.4\n1 0 obj<</Length "
        + str(len(stream)).encode("ascii")
        + b">>stream\n"
        + stream
        + b"\nendstream\nendobj\ntrailer<<>>\n%%EOF\n"
    )
    pdf_path = tmp_path / "synthetic.pdf"
    pdf_path.write_bytes(synthetic)

    opened = cite_open.open_for_citation(pdf_path)
    assert "Bob Example (2021) Synthetic note" in opened.text
    assert opened.year == "2021"
    assert "7" in opened.printed_pages


def test_blank_pages_recorded_in_pdf_read_gaps_and_unquoted(tmp_path: Path) -> None:
    """Image-only or blank pages in a multi-page PDF are recorded in pdf-read-gaps.json."""
    pdf_path = tmp_path / "mixed.pdf"
    pdf_path.write_bytes(
        _standard_pages_pdf(
            [
                ["Smith, J. (2024) Mixed layout", "1"],
                [],
                ["Closing discussion on throughput.", "3"],
            ]
        )
    )

    opened = cite_open.open_for_citation(pdf_path)
    assert "Mixed layout" in opened.text
    assert "Closing discussion on throughput." in opened.text
    assert opened.unquoted is True
    gaps_path = tmp_path / pdf_gaps.GAPS_NAME
    assert gaps_path.is_file()
    gaps = json.loads(gaps_path.read_text(encoding="utf-8"))["gaps"]
    assert any(
        gap.get("source") == "mixed.pdf"
        and gap.get("part") == 2
        and gap.get("reason") == "no extractable text"
        for gap in gaps
    )


def test_page_and_char_caps_and_corrupted_bytes_are_bounded(tmp_path: Path, monkeypatch) -> None:
    """MAX_PDF_PAGES and MAX_DOC_TEXT_CHARS caps apply to pypdfium2 extraction, and corrupt bytes stay safe."""
    pdf_path = tmp_path / "five-pages.pdf"
    pdf_path.write_bytes(
        _standard_pages_pdf([[f"Page {i} body content for testing caps."] for i in range(1, 6)])
    )

    monkeypatch.setattr(pdf_extract, "MAX_PDF_PAGES", 3)
    pages = pdf_extract.extract_pdf_pages(pdf_path.read_bytes())
    assert len(pages) == 3
    assert "Page 3" in pages[2]

    monkeypatch.setattr(pdf_extract, "MAX_PDF_PAGES", 512)
    monkeypatch.setattr(pdf_extract, "MAX_DOC_TEXT_CHARS", 25)
    capped_pages = pdf_extract.extract_pdf_pages(pdf_path.read_bytes())
    assert sum(len(page) for page in capped_pages) <= 25

    corrupt_path = tmp_path / "corrupt.pdf"
    corrupt_path.write_bytes(b"%PDF-1.6\nnot-actually-valid-pdf-bytes\n")
    corrupt = cite_open.open_for_citation(corrupt_path)
    assert corrupt.text == ""
    assert corrupt.unquoted is True


def _build_positioned_test_pdf(pages: list[list[tuple[int, int, str]]]) -> bytes:
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for items in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        ops = []
        for x, y, text in items:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"BT /F1 11 Tf 1 0 0 1 {x} {y} Tm ({escaped}) Tj ET")
        stream = "\n".join(ops).encode("latin-1")
        objects[content_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    out = bytearray(b"%PDF-1.6\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for obj_id in range(1, max(objects) + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {max(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max(objects) + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {max(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def test_non_pdf_corrupt_encrypt_and_symlink_ancestor_security(tmp_path: Path) -> None:
    html_fake_pdf = b"<html><body>(fabricated academic quote here) BT Tj</body></html>"
    assert pdf_extract.extract_pdf_pages(html_fake_pdf) == [""]

    corrupt_encrypted = b"%PDF-1.6\n1 0 obj << /Encrypt 2 0 R >> (CIPHER_TOKEN) BT Tj endobj"
    assert pdf_extract.extract_pdf_pages(corrupt_encrypted) == [""]

    hex_encrypted = b"%PDF-1.6\n1 0 obj << /Enc#72ypt 2 0 R >> (CIPHER_TOKEN) BT Tj endobj"
    assert pdf_extract.extract_pdf_pages(hex_encrypted) == [""]

    hex_encrypted_first = b"%PDF-1.6\n1 0 obj << /#45ncrypt 2 0 R >> (CIPHER_TOKEN) BT Tj endobj"
    assert pdf_extract.extract_pdf_pages(hex_encrypted_first) == [""]

    polyglot_html = b"%PDF-1.4\n<html><body>(fabricated academic quote)</body></html>"
    assert pdf_extract.extract_pdf_pages(polyglot_html) == [""]

    real_dir = tmp_path / "real_docs"
    real_dir.mkdir()
    real_pdf = real_dir / "paper.pdf"
    real_pdf.write_bytes(make_standard_pdf([["Valid academic source text."]]))
    direct = cite_open.open_for_citation(real_pdf, essay_id=None, write_cache=False)
    assert direct.unquoted is False
    assert "Valid academic source text." in direct.text

    linked_dir = tmp_path / "linked_docs"
    linked_dir.symlink_to(real_dir, target_is_directory=True)
    via_link = cite_open.open_for_citation(
        linked_dir / "paper.pdf", essay_id=None, write_cache=False
    )
    assert via_link.text == ""
    assert via_link.unquoted is True


def test_pdf_typography_normalization_and_two_column_order_with_negatives(tmp_path: Path) -> None:
    assert (
        pdf_extract.normalize_page_text("\u017fample\u202ftext\u2009\ufb05ow") == "sample text stow"
    )

    two_col_pdf = tmp_path / "two_col.pdf"
    two_col_pdf.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (60, 740, "Coastal port terminals face acute"),
                    (320, 740, "Rail freight corridors absorb excess"),
                    (60, 724, "seasonal capacity bottlenecks during"),
                    (320, 724, "container volume when inland yards"),
                    (60, 708, "monsoon shipping surges."),
                    (320, 708, "operate extended night shifts."),
                    (300, 60, "1"),
                ]
            ]
        )
    )
    opened_two = cite_open.open_for_citation(two_col_pdf, write_cache=False)
    assert "acute\nseasonal" in opened_two.text
    assert "excess\ncontainer" in opened_two.text

    # Negative control: short numeric/label 2-column table keeps row order (not column-scrambled).
    table_pdf = tmp_path / "two_col_table.pdf"
    table_pdf.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (60, 740, "North"),
                    (320, 740, "42%"),
                    (60, 724, "South"),
                    (320, 724, "19%"),
                ]
            ]
        )
    )
    opened_table = cite_open.open_for_citation(table_pdf, write_cache=False)
    assert "North 42%" in opened_table.text
    assert "South 19%" in opened_table.text

    # Negative control: single-column prose stays untouched.
    single_pdf = tmp_path / "single.pdf"
    single_pdf.write_bytes(
        make_standard_pdf(
            [
                [
                    "First sentence in a single wide prose column.",
                    "Second sentence immediately below the first.",
                ]
            ]
        )
    )
    opened_single = cite_open.open_for_citation(single_pdf, write_cache=False)
    assert opened_single.text.index("First sentence") < opened_single.text.index("Second sentence")


def test_running_headers_two_page_alternating_doi_and_prose_negative() -> None:
    two_pages = [
        "Journal of Transport 18(2)\nKerr (2023) Freight\nBody one.\ndoi:10.1000/jrt.1\n14",
        "Journal of Transport 18(2)\nKerr (2023) Freight\nBody two.\ndoi:10.1000/jrt.1\n15",
    ]
    stripped_two = pdf_folio_extract.strip_repeated_edge_headers(
        two_pages, printed_pages=("14", "15")
    )
    assert "Journal of Transport 18(2)" not in stripped_two
    assert "doi:10.1000/jrt.1" not in stripped_two
    assert "Body one." in stripped_two and "Body two." in stripped_two

    alt_pages = [
        "Kerr (2023) Maritime Logistics\nIntro.\n101",
        "102   M. Kerr\nPage two prose.\nCopyright 2023 Press",
        "Maritime Logistics   103\nPage three prose.\nCopyright 2023 Press",
        "104   M. Kerr\nPage four prose.\nCopyright 2023 Press",
    ]
    stripped_alt = pdf_folio_extract.strip_repeated_edge_headers(
        alt_pages, printed_pages=("101", "102", "103", "104")
    )
    assert "102   M. Kerr" not in stripped_alt
    assert "Maritime Logistics   103" not in stripped_alt
    assert "Page two prose." in stripped_alt and "Page three prose." in stripped_alt

    doi_pages = [
        "Journal A\nAuthors A\nDOI: 10.1000/xyz.1\nUnique body one.\n21",
        "Journal A\nAuthors A\nDOI: 10.1000/xyz.1\nUnique body two.\n22",
        "Journal A\nAuthors A\nDOI: 10.1000/xyz.1\nUnique body three.\n23",
    ]
    stripped_doi = pdf_folio_extract.strip_repeated_edge_headers(
        doi_pages, printed_pages=("21", "22", "23")
    )
    assert "DOI: 10.1000/xyz.1" not in stripped_doi

    # Negative control: repeated genuine body prose sentences at interior/3rd lines are kept.
    prose_pages = [
        "Journal B\nAuthors B\nThe cohort responded consistently.\nBody one.\n31",
        "Journal B\nAuthors B\nThe cohort responded consistently.\nBody two.\n32",
        "Journal B\nAuthors B\nThe cohort responded consistently.\nBody three.\n33",
    ]
    stripped_prose = pdf_folio_extract.strip_repeated_edge_headers(
        prose_pages, printed_pages=("31", "32", "33")
    )
    assert stripped_prose.count("The cohort responded consistently.") == 3

    # Negative control: 2-page PDF without verified standalone folios or with sentence-ending body prose keeps lines.
    two_page_prose = [
        "Findings remained stable.\nSecond line.\nMiddle one.\nFourth line.\nFifth line.",
        "Findings remained stable.\nSecond line.\nMiddle two.\nFourth line.\nFifth line.",
    ]
    stripped_two_prose = pdf_folio_extract.strip_repeated_edge_headers(two_page_prose)
    assert stripped_two_prose.count("Findings remained stable.") == 2

    # Negative control: alternating sentence-ending prose lines are NOT stripped as headers.
    alt_prose = [
        "The cohort improved overall.\nBody one.\n1",
        "Controls stayed flat.\nBody two.\n2",
        "The cohort improved overall.\nBody three.\n3",
        "Controls stayed flat.\nBody four.\n4",
    ]
    stripped_alt_prose = pdf_folio_extract.strip_repeated_edge_headers(
        alt_prose, printed_pages=("1", "2", "3", "4")
    )
    assert stripped_alt_prose.count("The cohort improved overall.") == 2
    assert stripped_alt_prose.count("Controls stayed flat.") == 2


def test_two_column_skips_already_ordered_stream_and_clusters_same_baseline_runs(
    tmp_path: Path,
) -> None:
    import pypdfium2 as pdfium

    from essay_writer.citations.pdf_grounding_helpers import extract_two_column_page_text

    ordered_pdf = tmp_path / "already_ordered_two_col.pdf"
    ordered_pdf.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (60, 740, "Coastal port terminals face acute"),
                    (60, 724, "seasonal capacity bottlenecks during"),
                    (60, 708, "monsoon shipping surges."),
                    (320, 740, "Rail freight corridors absorb excess"),
                    (320, 724, "container volume when inland yards"),
                    (320, 708, "operate extended night shifts."),
                ]
            ]
        )
    )
    doc = pdfium.PdfDocument(ordered_pdf.read_bytes())
    try:
        page = doc[0]
        textpage = page.get_textpage()
        assert extract_two_column_page_text(page, textpage, pdfium) is None
    finally:
        doc.close()

    opened_ordered = cite_open.open_for_citation(ordered_pdf, write_cache=False)
    assert "Coastal port terminals face acute" in opened_ordered.text
    assert "monsoon shipping surges." in opened_ordered.text
    assert "Rail freight corridors absorb excess" in opened_ordered.text
    assert "operate extended night shifts." in opened_ordered.text
    assert opened_ordered.text.index("monsoon shipping surges.") < opened_ordered.text.index(
        "Rail freight corridors absorb excess"
    )

    interleaved_stream = "\n".join(
        [
            "BT /F1 10 Tf 1 0 0 1 40 740 Tm (resources management.) Tj ET",
            "BT /F2 10.5 Tf 1 0 0 1 148 740 Tm (Journal of Policy Modeling) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 320 740 Tm (Rail freight corridors absorb excess) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 40 724 Tm (seasonal capacity bottlenecks during major surges) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 320 724 Tm (container volume when inland yards) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 40 708 Tm (monsoon shipping surges continue across ports.) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 320 708 Tm (operate extended night shifts daily.) Tj ET",
        ]
    ).encode("latin-1")
    interleaved_bytes = _assemble_pdf(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>"
            ),
            4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            5: (
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Oblique "
                b"/Encoding /WinAnsiEncoding >>"
            ),
            6: (
                f"<< /Length {len(interleaved_stream)} >>\nstream\n".encode("ascii")
                + interleaved_stream
                + b"\nendstream"
            ),
        }
    )
    interleaved_pdf = tmp_path / "interleaved_inline_runs.pdf"
    interleaved_pdf.write_bytes(interleaved_bytes)

    doc2 = pdfium.PdfDocument(interleaved_bytes)
    try:
        page2 = doc2[0]
        textpage2 = page2.get_textpage()
        reordered = extract_two_column_page_text(page2, textpage2, pdfium)
    finally:
        doc2.close()

    assert reordered is not None
    assert "resources management. Journal of Policy Modeling" in reordered
    assert reordered.index("Journal of Policy Modeling") < reordered.index(
        "seasonal capacity bottlenecks during"
    )
    assert reordered.index("monsoon shipping surges continue across ports.") < reordered.index(
        "Rail freight corridors absorb excess"
    )


def test_two_column_peels_split_running_headers_and_footers(tmp_path: Path) -> None:
    """Split edge headers/footers do not trigger false reordering or slip between body columns."""
    import pypdfium2 as pdfium

    from essay_writer.citations.pdf_grounding_helpers import extract_two_column_page_text

    # Case 1: Already-ordered two-column body with split left/right running header
    # emitted right-then-left in the PDF stream.
    ordered_with_header = tmp_path / "ordered_with_split_header.pdf"
    ordered_with_header.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (460, 762, "Page 3 of 18"),
                    (60, 762, "Author et al. Journal (2024)"),
                    (60, 720, "Coastal port terminals face acute"),
                    (60, 704, "seasonal capacity bottlenecks during"),
                    (60, 688, "monsoon shipping surges that require"),
                    (320, 720, "coordinated rail freight transfers"),
                    (320, 704, "across inland distribution yards"),
                    (320, 688, "operating extended night shifts."),
                ]
            ]
        )
    )
    doc = pdfium.PdfDocument(ordered_with_header.read_bytes())
    try:
        page = doc[0]
        textpage = page.get_textpage()
        assert extract_two_column_page_text(page, textpage, pdfium) is None
    finally:
        doc.close()

    opened_ordered = cite_open.open_for_citation(ordered_with_header, write_cache=False)
    assert "Page 3 of 18" in opened_ordered.text
    assert "monsoon shipping surges that require" in opened_ordered.text
    assert "coordinated rail freight transfers" in opened_ordered.text
    assert opened_ordered.text.index("Page 3 of 18") < opened_ordered.text.index(
        "Coastal port terminals face acute"
    )
    assert opened_ordered.text.index("monsoon shipping surges that require") < (
        opened_ordered.text.index("coordinated rail freight transfers")
    )

    # Case 2: Genuinely interleaved two-column body WITH split header and split footer.
    interleaved_with_edges = tmp_path / "interleaved_with_split_edges.pdf"
    interleaved_with_edges.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (460, 762, "Page 3 of 18"),
                    (60, 762, "Author et al. Journal (2024)"),
                    (60, 720, "Coastal port terminals face acute"),
                    (320, 720, "Rail freight corridors absorb excess"),
                    (60, 704, "seasonal capacity bottlenecks during"),
                    (320, 704, "container volume when inland yards"),
                    (60, 688, "monsoon shipping surges annually."),
                    (320, 688, "operate extended night shifts."),
                    (490, 48, "Page 3"),
                    (60, 48, "doi:10.1000/jrt.2024.3"),
                ]
            ]
        )
    )
    doc2 = pdfium.PdfDocument(interleaved_with_edges.read_bytes())
    try:
        page2 = doc2[0]
        textpage2 = page2.get_textpage()
        reordered = extract_two_column_page_text(page2, textpage2, pdfium)
    finally:
        doc2.close()

    assert reordered is not None
    lines = reordered.splitlines()
    assert lines[0] == "Author et al. Journal (2024) Page 3 of 18"
    assert lines[-1] == "doi:10.1000/jrt.2024.3 Page 3"
    assert reordered.index("Author et al. Journal (2024) Page 3 of 18") < reordered.index(
        "Coastal port terminals face acute"
    )
    assert reordered.index("monsoon shipping surges annually.") < reordered.index(
        "Rail freight corridors absorb excess"
    )
    assert reordered.index("operate extended night shifts.") < reordered.index(
        "doi:10.1000/jrt.2024.3 Page 3"
    )


def test_two_column_edge_peeling_is_conservative_and_skips_bad_bounds(tmp_path: Path) -> None:
    """Edge peeling never fuses body prose or headings, and skips non-finite/inverted bounds."""
    from types import SimpleNamespace

    import pypdfium2 as pdfium

    from essay_writer.citations.pdf_grounding_helpers import extract_two_column_page_text

    # (a) 1-row split running header + gap + 1-row body heading + gap + body:
    # peels ONLY row 0, NOT the body heading row.
    header_plus_heading = tmp_path / "header_plus_heading.pdf"
    header_plus_heading.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (460, 762, "Page 3 of 18"),
                    (60, 762, "Author et al. Journal (2024)"),
                    (60, 728, "Methods and Participants"),
                    (60, 690, "Coastal port terminals face acute"),
                    (320, 690, "Rail freight corridors absorb excess"),
                    (60, 674, "seasonal capacity bottlenecks during"),
                    (320, 674, "container volume when inland yards"),
                    (60, 658, "monsoon shipping surges annually."),
                    (320, 658, "operate extended night shifts."),
                ]
            ]
        )
    )
    doc_a = pdfium.PdfDocument(header_plus_heading.read_bytes())
    try:
        page_a = doc_a[0]
        reordered_a = extract_two_column_page_text(page_a, page_a.get_textpage(), pdfium)
    finally:
        doc_a.close()
    # Row 0 is peeled into headers; row 1 ("Methods and Participants") fails the edge-row check
    # and stays in body_items (top of left_col), never peeled past row 0.
    assert reordered_a is not None
    lines_a = reordered_a.splitlines()
    assert lines_a[0] == "Author et al. Journal (2024) Page 3 of 18"
    assert lines_a[1] == "Methods and Participants"
    assert reordered_a.index("monsoon shipping surges annually.") < reordered_a.index(
        "Rail freight corridors absorb excess"
    )

    # (b) Non-header two-column body row with >= 24pt gap below it MUST NOT fuse across gutter.
    non_header_gap = tmp_path / "non_header_top_gap.pdf"
    non_header_gap.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (60, 740, "Coastal port terminals face acute"),
                    (320, 740, "Rail freight corridors absorb excess"),
                    (60, 700, "seasonal capacity bottlenecks during"),
                    (320, 700, "container volume when inland yards"),
                    (60, 684, "monsoon shipping surges annually."),
                    (320, 684, "operate extended night shifts."),
                ]
            ]
        )
    )
    doc_b = pdfium.PdfDocument(non_header_gap.read_bytes())
    try:
        page_b = doc_b[0]
        reordered_b = extract_two_column_page_text(page_b, page_b.get_textpage(), pdfium)
    finally:
        doc_b.close()
    assert reordered_b is not None
    assert (
        "Coastal port terminals face acute Rail freight corridors absorb excess" not in reordered_b
    )
    assert reordered_b.index("Coastal port terminals face acute") < reordered_b.index(
        "seasonal capacity bottlenecks during"
    )
    assert reordered_b.index("monsoon shipping surges annually.") < reordered_b.index(
        "Rail freight corridors absorb excess"
    )

    # (c) Asymmetric column offset (right column starts >= 24pt above left column with body prose):
    # MUST NOT displace right-column body prose into headers.
    asym_col = tmp_path / "asymmetric_columns.pdf"
    asym_col.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (320, 740, "Rail freight corridors begin early."),
                    (60, 700, "Coastal port terminals face acute"),
                    (320, 700, "container volume when inland yards"),
                    (60, 684, "seasonal capacity bottlenecks during"),
                    (320, 684, "operate extended night shifts."),
                    (60, 668, "monsoon shipping surges annually."),
                    (320, 668, "cargo arrives throughout peak months."),
                ]
            ]
        )
    )
    doc_c = pdfium.PdfDocument(asym_col.read_bytes())
    try:
        page_c = doc_c[0]
        reordered_c = extract_two_column_page_text(page_c, page_c.get_textpage(), pdfium)
    finally:
        doc_c.close()
    assert reordered_c is not None
    assert reordered_c.index("monsoon shipping surges annually.") < reordered_c.index(
        "Rail freight corridors begin early."
    )

    # (d) Already-ordered page with split running footer returns None and keeps footer at bottom.
    ordered_with_footer = tmp_path / "ordered_with_split_footer.pdf"
    ordered_with_footer.write_bytes(
        _build_positioned_test_pdf(
            [
                [
                    (60, 720, "Coastal port terminals face acute"),
                    (60, 704, "seasonal capacity bottlenecks during"),
                    (60, 688, "monsoon shipping surges that require"),
                    (320, 720, "coordinated rail freight transfers"),
                    (320, 704, "across inland distribution yards"),
                    (320, 688, "operating extended night shifts."),
                    (490, 48, "Page 3"),
                    (60, 48, "doi:10.1000/jrt.2024.3"),
                ]
            ]
        )
    )
    doc_d = pdfium.PdfDocument(ordered_with_footer.read_bytes())
    try:
        page_d = doc_d[0]
        assert extract_two_column_page_text(page_d, page_d.get_textpage(), pdfium) is None
    finally:
        doc_d.close()
    opened_d = cite_open.open_for_citation(ordered_with_footer, write_cache=False)
    assert opened_d.text.index("operating extended night shifts.") < opened_d.text.index(
        "doi:10.1000/jrt.2024.3"
    )

    # (e) Non-finite and inverted bounds (NaN, Inf, -Inf, right < left, top < bottom) are skipped.
    class _FakeObj:
        def __init__(self, text: str, bounds: tuple[float, float, float, float]) -> None:
            self._text = text
            self._bounds = bounds

        def extract(self) -> str:
            return self._text

        def get_bounds(self) -> tuple[float, float, float, float]:
            return self._bounds

    fake_objs = [
        _FakeObj("bad nan token here", (float("nan"), 700.0, 200.0, 712.0)),
        _FakeObj("bad inf token here", (60.0, float("inf"), 200.0, 712.0)),
        _FakeObj("bad neginf token here", (60.0, 700.0, float("-inf"), 712.0)),
        _FakeObj("bad inverted x here", (220.0, 700.0, 60.0, 712.0)),
        _FakeObj("bad inverted y here", (60.0, 720.0, 200.0, 700.0)),
        _FakeObj("Left column first valid line.", (60.0, 720.0, 240.0, 732.0)),
        _FakeObj("Right column first valid line.", (320.0, 720.0, 500.0, 732.0)),
        _FakeObj("Left column second valid line.", (60.0, 704.0, 240.0, 716.0)),
        _FakeObj("Right column second valid line.", (320.0, 704.0, 500.0, 716.0)),
    ]
    fake_page = SimpleNamespace(get_objects=lambda **_kw: iter(fake_objs))
    fake_pdfium = SimpleNamespace(
        raw=SimpleNamespace(FPDF_PAGEOBJ_TEXT=1),
        PdfiumError=RuntimeError,
    )
    reordered_e = extract_two_column_page_text(fake_page, object(), fake_pdfium)
    assert reordered_e is not None
    assert "bad nan" not in reordered_e
    assert "bad inf" not in reordered_e
    assert "bad neginf" not in reordered_e
    assert "bad inverted" not in reordered_e
    assert reordered_e.splitlines() == [
        "Left column first valid line.",
        "Left column second valid line.",
        "Right column first valid line.",
        "Right column second valid line.",
    ]


def test_two_column_extraction_excludes_rotated_vertical_margin_watermarks() -> None:
    """Rotated 90/270-degree vertical margin watermarks never collapse two-column rows."""
    from essay_writer.domain.manuscript_codec import quote_appears_in_text

    def _build_watermarked_two_col(watermark_op: str) -> bytes:
        ops = [
            "BT /F1 10 Tf 50 750 Td (Journal of Urban Transport Policy  Vol 12) Tj ET",
            watermark_op,
            "BT /F1 9 Tf 62 700 Td (First paragraph begins with an indent in the left) Tj ET",
            "BT /F1 9 Tf 330 700 Td (Meanwhile the right column continues the discussion) Tj ET",
            "BT /F1 9 Tf 50 684 Td (column describing urban transit reliability across cities.) Tj ET",
            "BT /F1 9 Tf 330 684 Td (of municipal bus corridors and peak congestion pricing.) Tj ET",
            "BT /F1 9 Tf 50 668 Td (Second line in left column reports lower boarding delays.) Tj ET",
            "BT /F1 9 Tf 330 668 Td (Third sentence in right column summarizes annual savings.) Tj ET",
            "BT /F1 9 Tf 50 652 Td (Third line in left column tracks weekend ridership gains.) Tj ET",
            "BT /F1 9 Tf 330 652 Td (Fourth sentence in right column concludes the section.) Tj ET",
        ]
        stream = "\n".join(ops).encode("latin-1")
        return _assemble_pdf(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                3: (
                    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
                ),
                4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                5: f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                + stream
                + b"\nendstream",
            }
        )

    left_quote = (
        "First paragraph begins with an indent in the left "
        "column describing urban transit reliability across cities."
    )
    right_quote = (
        "Meanwhile the right column continues the discussion "
        "of municipal bus corridors and peak congestion pricing."
    )
    for wm_op in (
        "BT /F1 9 Tf 0 1 -1 0 24 380 Tm (Downloaded from https://publisher.example.org/doi/10.1000/urban-2026 on 2026-01-15) Tj ET",
        "BT /F1 9 Tf 0 -1 1 0 588 720 Tm (Downloaded from https://publisher.example.org/doi/10.1000/urban-2026 on 2026-01-15) Tj ET",
    ):
        pages = pdf_extract.extract_pdf_pages(_build_watermarked_two_col(wm_op))
        assert quote_appears_in_text(left_quote, pages[0])
        assert quote_appears_in_text(right_quote, pages[0])
        assert "Downloaded from" not in pages[0]


def test_normalize_page_text_preserves_tex_quotes_and_acute_apostrophes() -> None:
    """TeX backtick quotes and acute apostrophes stay intact while real diacritics recompose."""
    got = pdf_extract.normalize_page_text(
        "The policy proved `effective' and ``available''. It\u00b4s Smith\u00b4s view on `a', `e.g.' and `i.e.'."
    )
    assert "`effective'" in got
    assert "``available''" in got
    assert "It\u00b4s Smith\u00b4s" in got
    assert "`a'" in got
    assert "`e.g.'" in got
    assert "`i.e.'" in got

    clitics = pdf_extract.normalize_page_text(
        "c\u00b4est d\u00b4accord for y\u00b4all and D\u00b4Angelo."
    )
    assert clitics == "c\u00b4est d\u00b4accord for y\u00b4all and D\u00b4Angelo."

    accented = pdf_extract.normalize_page_text(
        "M\u00a8uller wrote a r\u00b4esum\u00b4e at a caf\u00b4e tr\u0060es d\u00b4ej\u0060a \u0060a la carte fran\u00b8cais."
    )
    assert (
        accented
        == "M\u00fcller wrote a r\u00e9sum\u00e9 at a caf\u00e9 tr\u00e8s d\u00e9j\u00e0 \u00e0 la carte fran\u00e7ais."
    )
