"""Regression tests for security audit Batch 2: PDF/DOCX DoS, ReDoS, SSRF, and redaction."""

from __future__ import annotations

import http.client
import io
import json
import stat
import time
import urllib.request
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from lxml import etree

from essay_writer import (
    cite_open,
    cover_spec,
    debug_log,
    downloads,
    min_sources,
    not_in_sources,
    operator_event,
    safe_url,
    search,
    word,
    writer_markers,
)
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


@pytest.mark.parametrize(
    "url",
    [
        "http://[64:ff9b::169.254.169.254]/latest/meta-data/",
        "http://[64:ff9b::127.0.0.1]/",
        "http://[64:ff9b::10.0.0.1]/",
        "http://[64:ff9b::192.168.1.1]/",
    ],
)
def test_nat64_non_public_ipv4_targets_are_blocked(url: str) -> None:
    with pytest.raises(safe_url.BlockedURL):
        safe_url.validate_url(url)


def test_nat64_public_ipv4_target_is_allowed() -> None:
    cleaned = safe_url.validate_url("http://[64:ff9b::93.184.216.34]/paper.pdf")
    assert cleaned == "http://[64:ff9b::93.184.216.34]/paper.pdf"


def test_redirect_handler_closes_without_reading_body(monkeypatch) -> None:
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["93.184.216.34"]
    )

    class ExplodingReadFP:
        closed = False

        def read(self, *_args, **_kwargs) -> bytes:
            raise AssertionError("redirect body must never be read")

        def close(self) -> None:
            self.closed = True

    class DummyParent:
        def __init__(self) -> None:
            self.opened: list[str] = []

        def open(self, req: urllib.request.Request, timeout: float | None = None) -> str:
            self.opened.append(req.full_url)
            return "final-response"

    handler = safe_url._GuardedRedirectHandler()
    parent = DummyParent()
    handler.add_parent(parent)  # type: ignore[arg-type]

    for fn in (handler.http_error_302, handler.http_error_301):
        fp = ExplodingReadFP()
        req = urllib.request.Request("https://api.example.org/start")
        result = fn(req, fp, 302, "Found", {"location": "https://api.example.org/next"})
        assert result == "final-response"
        assert fp.closed is True


def test_downloads_fetch_url_catches_http_exception(monkeypatch) -> None:
    def raise_bad_status(*_args: Any, **_kwargs: Any) -> Any:
        raise http.client.BadStatusLine("HTTP/1.1 999 BAD")

    monkeypatch.setattr(safe_url, "open_url", raise_bad_status)
    assert downloads.fetch_url("https://api.example.org/paper.pdf") == (0, None, b"")


def test_logs_and_remote_errors_redact_stored_secrets_tokens_and_paths(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    setup_dir = workspace / ".essay-writer"
    setup_dir.mkdir(parents=True, exist_ok=True)
    stored_key = "stored-secret-consensus-key-9876"
    stored_email = "author-secret@example.org"
    (setup_dir / "setup.secrets.json").write_text(
        json.dumps(
            {
                "CONSENSUS_API_KEY": stored_key,
                "ESSAY_WRITER_UNPAYWALL_EMAIL": stored_email,
            }
        ),
        encoding="utf-8",
    )

    gh_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0"
    aws_tok = "AKIA" + "0123456789ABCDEF"
    slack_tok = "xoxb-" + "1234567890-abcdef"
    sample = (
        f"key={stored_key} mail={stored_email} {gh_tok} {aws_tok} {slack_tok} "
        "x-api-key: secret-hdr https://api.example.org/?api_key=querysecret "
        "/Users/alice/Documents/paper.pdf /Volumes/Data/work"
    )
    cleaned = debug_log.scrub(sample)
    for sensitive in (
        stored_key,
        stored_email,
        gh_tok,
        aws_tok,
        slack_tok,
        "secret-hdr",
        "querysecret",
        "/Users/alice",
        "/Volumes/Data",
    ):
        assert sensitive not in cleaned
    assert "<home>/Documents/paper.pdf" in cleaned
    assert "<volume>/work" in cleaned

    operator_event.emit(
        {
            "tool": "essay_search",
            "reason": f"failed for {stored_key} at /Users/alice/Desktop/secret.txt x-api-key: hdrval",
        }
    )
    log_path = debug_log.debug_log_path()
    events_path = log_path.with_name(debug_log.ML_EVENTS_FILENAME)
    assert log_path.is_file() and events_path.is_file()
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(events_path.stat().st_mode) == 0o600
    assert stored_key not in log_path.read_text(encoding="utf-8")
    assert "hdrval" not in events_path.read_text(encoding="utf-8")
    assert "/Users/alice" not in log_path.read_text(encoding="utf-8")

    monkeypatch.setenv("OPENALEX_API_KEY", stored_key)
    detail = search._refusal_detail(
        401,
        json.dumps({"error": f"bad api_key={stored_key} for {stored_email}"}).encode("utf-8"),
    )
    assert stored_key not in detail
    assert stored_email not in detail

    sentence = min_sources._refusal_sentence(
        [{"openalex": {"refused": {"status": 401, "detail": f"bad {stored_key} {gh_tok}"}}}]
    )
    assert stored_key not in sentence
    assert gh_tok not in sentence
