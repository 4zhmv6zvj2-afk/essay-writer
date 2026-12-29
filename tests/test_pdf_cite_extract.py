"""Tests for bounded stateless PDF citation preview extraction and camp_cite(action='extract_pdf')."""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from helpers import (
    AES128_LOCKED_USER_PASSWORD_PDF_B64,
    assemble_pdf,
    setup_workspace,
)

from essay_writer.citations import pdf_cite_extract, pdf_extract
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import resolvers
from essay_writer.workspace.paths import ARCHIVED_NAME, MAX_UPLOAD_FILE_BYTES


def _build_pdf(pages: list[list[str]]) -> bytes:
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    page_ids: list[int] = []
    next_id = 4
    for lines in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        if lines:
            ops = ["BT", "/F1 12 Tf", "72 720 Td"]
            for idx, line in enumerate(lines):
                if idx > 0:
                    ops.append("0 -18 Td")
                escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"({escaped}) Tj")
            ops.append("ET")
            stream = "\n".join(ops).encode("latin-1", errors="replace")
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
    return assemble_pdf(objects)


def test_extract_pdf_preview_reads_at_most_3_pages_and_writes_no_sidecars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(
        _build_pdf(
            [
                [
                    "Urban Transit Resilience in Coastal Cities",
                    "Elena Clark",
                    "Journal of Transport Studies, 14(2), pp. 101-118",
                    "Copyright (c) 2023 Elsevier",
                    "DOI: https://doi.org/10.1000/Coastal.2023",
                ],
                ["Article number e1042", "Introduction", "Body text on page 2."],
                ["Page 3 text."],
                ["DOI: 10.1000/SHOULD-NOT-BE-READ", "Copyright (c) 1999 Late Page"],
                ["Page 5 text."],
                ["Page 6 text."],
            ]
        )
    )
    seen_max_pages: list[int | None] = []
    real_extract = pdf_extract.extract_pdf_pages

    def _spy_extract(data: bytes, *, max_pages: int | None = None) -> list[str]:
        seen_max_pages.append(max_pages)
        return real_extract(data, max_pages=max_pages)

    monkeypatch.setattr(pdf_cite_extract, "extract_pdf_pages", _spy_extract)
    monkeypatch.setattr(
        resolvers,
        "crossref_doi_lookup",
        lambda _d: (_ for _ in ()).throw(AssertionError("offline by default")),
    )
    monkeypatch.setattr(
        resolvers,
        "doi_org_lookup",
        lambda _d: (_ for _ in ()).throw(AssertionError("offline by default")),
    )

    preview = pdf_cite_extract.extract_pdf_citation_preview(str(pdf_path))
    assert seen_max_pages == [3]
    assert preview["preview_pages_read"] == 3
    assert preview["title"] == "Urban Transit Resilience in Coastal Cities"
    assert preview["sanitized_title"] == "Urban Transit Resilience in Coastal Cities"
    assert preview["authors"] == ["Elena Clark"]
    assert preview["year"] == "2023"
    assert preview["doi"] == "10.1000/coastal.2023"
    assert preview["container_title"] == "Journal of Transport Studies"
    assert preview["volume"] == "14"
    assert preview["issue"] == "2"
    assert preview["pages"] == "101-118"
    assert preview["article_number"] == "e1042"
    assert preview["source_type"] == "journal_article"
    assert preview["is_scanned"] is False
    assert preview["needs_metadata"] is False
    assert preview["used_online_lookup"] is False
    assert preview["field_provenance"]["title"] == "pdf"
    assert preview["field_provenance"]["doi"] == "pdf"
    assert preview["untrusted"] is True
    assert preview["untrusted_notice"] == UNTRUSTED_FENCE
    assert not (tmp_path / "extracted-text").exists()
    assert not (tmp_path / "pdf-read-gaps.json").exists()
    assert list(tmp_path.rglob("pdf-read-gaps.json")) == []
    assert list(tmp_path.rglob("extracted-text")) == []


def test_extract_pdf_preview_rejects_bad_paths_magic_empty_oversized_and_encrypted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    valid_pdf = tmp_path / "valid.pdf"
    valid_pdf.write_bytes(_build_pdf([["Simple Title", "2024"]]))

    link_path = tmp_path / "link.pdf"
    os.symlink(valid_pdf, link_path)
    with pytest.raises(OSError, match="symlink"):
        pdf_cite_extract.extract_pdf_citation_preview(str(link_path))

    txt_path = tmp_path / "notes.txt"
    txt_path.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(ValueError, match=r"\.pdf"):
        pdf_cite_extract.extract_pdf_citation_preview(str(txt_path))

    fake_pdf = tmp_path / "fake.pdf"
    fake_pdf.write_bytes(b"not really a pdf")
    with pytest.raises(ValueError, match="PDF"):
        pdf_cite_extract.extract_pdf_citation_preview(str(fake_pdf))

    empty_pdf = tmp_path / "empty.pdf"
    empty_pdf.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        pdf_cite_extract.extract_pdf_citation_preview(str(empty_pdf))

    oversized = tmp_path / "huge.pdf"
    with oversized.open("wb") as fh:
        fh.write(b"%PDF-1.4\n")
        fh.truncate(MAX_UPLOAD_FILE_BYTES + 1)
    with pytest.raises(ValueError, match="50 MB"):
        pdf_cite_extract.extract_pdf_citation_preview(str(oversized))

    encrypted_pdf = tmp_path / "locked.pdf"
    encrypted_pdf.write_bytes(base64.b64decode(AES128_LOCKED_USER_PASSWORD_PDF_B64))
    with pytest.raises(ValueError, match="password"):
        pdf_cite_extract.extract_pdf_citation_preview(str(encrypted_pdf))

    for bad_raw in (
        f"{valid_pdf}\x00.pdf",
        f"{valid_pdf}\n",
        f"{valid_pdf}\r",
        "\\\\server\\share\\file.pdf",
        "//server/share/file.pdf",
        "\\\\?\\C:\\temp\\file.pdf",
    ):
        with pytest.raises(ValueError):
            pdf_cite_extract.extract_pdf_citation_preview(bad_raw)


def test_extract_pdf_preview_handles_scanned_cover_sheet_and_sanitizes_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    scanned_pdf = tmp_path / "scan.pdf"
    scanned_pdf.write_bytes(_build_pdf([[], [], [], []]))
    scanned = pdf_cite_extract.extract_pdf_citation_preview(str(scanned_pdf))
    assert scanned["preview_pages_read"] == 3
    assert scanned["is_scanned"] is True
    assert scanned["needs_metadata"] is True
    assert scanned["title"] == ""
    assert scanned["sanitized_title"] == ""
    assert scanned["authors"] == []
    assert scanned["year"] == ""
    assert scanned["doi"] == ""

    cover_pdf = tmp_path / "jstor.pdf"
    cover_pdf.write_bytes(
        _build_pdf(
            [
                [
                    "JSTOR is a not-for-profit service that helps scholars.",
                    "Your use of the JSTOR archive indicates acceptance.",
                    "To cite this article: Maya Patel (2022) Coastal Policy, 10(1), pp. 1-12.",
                ],
                [
                    "Coastal Adaptation Metrics",
                    "Maya Patel",
                    "Copyright (c) 2022 Policy Press",
                    "Introduction",
                ],
            ]
        )
    )
    covered = pdf_cite_extract.extract_pdf_citation_preview(str(cover_pdf))
    assert covered["title"] == "Coastal Adaptation Metrics"
    assert covered["year"] == "2022"
    assert covered["is_scanned"] is False

    dirty = pdf_cite_extract.sanitize_preview_text(
        "Cafe\u0301\x00\x07\x7f\u0085\u202e\u200b\u2028Title\u2029" + ("x" * 400),
        max_chars=300,
    )
    assert len(dirty) == 300
    assert dirty.startswith("Café Title ")
    for forbidden in ("\x00", "\x07", "\x7f", "\u0085", "\u202e", "\u200b", "\u2028", "\u2029"):
        assert forbidden not in dirty


def test_extract_pdf_online_enrichment_crossref_and_doi_org_honest_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    pdf_path = tmp_path / "with-doi.pdf"
    pdf_path.write_bytes(
        _build_pdf(
            [
                [
                    "Noisy Draft Title",
                    "PRIVATE PDF BODY SECRET SENTENCE",
                    "DOI: 10.1000/enrich.2024",
                ]
            ]
        )
    )

    seen_dois: list[str] = []

    def _fake_crossref(doi: str) -> dict[str, Any]:
        seen_dois.append(doi)
        return {
            "doi": doi,
            "title": "Clean Registry Title",
            "authors": ["Patel, Maya"],
            "published_date": "2024-03-10",
            "container": "Transport Policy",
            "volume": "42",
            "issue": "3",
            "pages": "101-118",
            "publisher": "Elsevier",
            "source_type": "journal-article",
            "url": "https://doi.org/10.1000/enrich.2024",
        }

    monkeypatch.setattr(resolvers, "crossref_doi_lookup", _fake_crossref)
    enriched = pdf_cite_extract.extract_pdf_citation_preview(
        str(pdf_path), allow_online_lookup=True
    )
    assert seen_dois == ["10.1000/enrich.2024"]
    assert enriched["used_online_lookup"] is True
    assert enriched["title"] == "Clean Registry Title"
    assert enriched["sanitized_title"] == "Clean Registry Title"
    assert enriched["authors"] == ["Patel, Maya"]
    assert enriched["year"] == "2024"
    assert enriched["source_type"] == "journal_article"
    assert enriched["field_provenance"]["title"] == "crossref"
    assert enriched["field_provenance"]["authors"] == "crossref"
    assert enriched["field_provenance"]["publisher"] == "crossref"
    assert enriched["field_provenance"]["doi"] == "pdf"

    monkeypatch.setattr(resolvers, "crossref_doi_lookup", lambda _d: None)
    monkeypatch.setattr(
        resolvers,
        "doi_org_lookup",
        lambda d: {
            "doi": d,
            "url": "https://publisher.example/landing",
            "container": "Should Not Be Copied",
        },
    )
    fallback = pdf_cite_extract.extract_pdf_citation_preview(
        str(pdf_path), allow_online_lookup=True
    )
    assert fallback["used_online_lookup"] is True
    assert fallback["url"] == "https://publisher.example/landing"
    assert fallback["field_provenance"]["url"] == "doi_org"
    assert "crossref" not in fallback["field_provenance"].values()
    assert fallback["container_title"] == ""


def test_camp_cite_extract_pdf_mcp_stateless_archived_and_linear_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    archived_dir = tmp_path / "archived-mod"
    archived_dir.mkdir(parents=True, exist_ok=True)
    (archived_dir / ARCHIVED_NAME).write_text(json.dumps({"archived": True}), encoding="utf-8")
    pdf_path = archived_dir / "paper.pdf"
    pdf_path.write_bytes(_build_pdf([["Adversarial Test Paper", "Ada Smith", "2024"]]))

    res = dispatch_writer_tool(
        "camp_cite",
        {"action": "extract_pdf", "file_path": str(pdf_path)},
    )
    assert res.is_error is False, res
    sc = res.structured_content
    assert isinstance(sc, dict)
    assert sc["ok"] is True
    assert sc["essay_id"] is None
    data = sc["data"]
    assert data["untrusted"] is True
    assert data["untrusted_notice"] == UNTRUSTED_FENCE
    assert data["sanitized_title"] == "Adversarial Test Paper"
    assert data["used_online_lookup"] is False

    bad_arg = dispatch_writer_tool(
        "camp_cite",
        {"action": "extract_pdf", "file_path": str(pdf_path), "unexpected": True},
    )
    assert bad_arg.is_error is True
    assert bad_arg.structured_content is not None
    assert bad_arg.structured_content["error_code"] == "invalid-input"

    adversarial = "10.1000/" + ("a" * 50000) + "\n" + ("Vol. 1 " * 10000)
    t0 = time.process_time()
    _ = pdf_cite_extract.extract_metadata_from_pages([adversarial])
    assert time.process_time() - t0 < 2.0
