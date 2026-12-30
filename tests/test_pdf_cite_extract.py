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
    setup_workspace,
    write_standard_pdf,
)

from essay_writer.citations import pdf_cite_extract, pdf_extract
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import resolvers
from essay_writer.workspace import paths as paths_mod
from essay_writer.workspace.paths import ARCHIVED_NAME, MAX_UPLOAD_FILE_BYTES


def test_extract_pdf_preview_reads_at_most_3_pages_and_writes_no_sidecars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    pdf_path = write_standard_pdf(
        tmp_path,
        "sample.pdf",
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
        ],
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
    assert list(tmp_path.rglob("pdf-read-gaps.json")) == []
    assert list(tmp_path.rglob("extracted-text")) == []


def test_extract_pdf_preview_rejects_bad_paths_magic_empty_oversized_and_encrypted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    valid_pdf = write_standard_pdf(tmp_path, "valid.pdf", [["Simple Title", "2024"]])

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
        "\\\\example\\share\\file.pdf",
        "//example/share/file.pdf",
        "\\\\?\\C:\\temp\\file.pdf",
        f"{tmp_path}/../valid.pdf",
    ):
        with pytest.raises(ValueError):
            pdf_cite_extract.extract_pdf_citation_preview(bad_raw)

    monkeypatch.setattr(paths_mod, "refuse_internal_volume", lambda _p: True)
    with pytest.raises(ValueError, match="protected volumes"):
        pdf_cite_extract.extract_pdf_citation_preview(str(valid_pdf))


def test_extract_pdf_preview_handles_scanned_cover_sheet_and_sanitizes_title(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)

    scanned_pdf = write_standard_pdf(tmp_path, "scan.pdf", [[], [], [], []])
    scanned = pdf_cite_extract.extract_pdf_citation_preview(str(scanned_pdf))
    assert scanned["preview_pages_read"] == 3
    assert scanned["is_scanned"] is True
    assert scanned["needs_metadata"] is True
    assert scanned["title"] == ""
    assert scanned["sanitized_title"] == ""
    assert scanned["authors"] == []
    assert scanned["year"] == ""
    assert scanned["doi"] == ""
    assert scanned["warnings"] == [
        "No selectable text was found in the first pages; enter the source details manually."
    ]

    cover_pdf = write_standard_pdf(
        tmp_path,
        "jstor.pdf",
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
        ],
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
    pdf_path = write_standard_pdf(
        tmp_path,
        "with-doi.pdf",
        [
            [
                "Noisy Draft Title",
                "PRIVATE PDF BODY SECRET SENTENCE",
                "DOI: 10.1000/enrich.2024",
            ]
        ],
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


def test_camp_cite_extract_pdf_mcp_stateless_offline_default_and_linear_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        resolvers,
        "crossref_doi_lookup",
        lambda _d: (_ for _ in ()).throw(AssertionError("MCP extract_pdf must default offline")),
    )
    monkeypatch.setattr(
        resolvers,
        "doi_org_lookup",
        lambda _d: (_ for _ in ()).throw(AssertionError("MCP extract_pdf must default offline")),
    )

    archived_dir = tmp_path / "archived-mod"
    archived_dir.mkdir(parents=True, exist_ok=True)
    (archived_dir / ARCHIVED_NAME).write_text(json.dumps({"archived": True}), encoding="utf-8")
    pdf_path = write_standard_pdf(
        archived_dir,
        "paper.pdf",
        [["Adversarial Test Paper", "Ada Smith", "2024", "DOI: 10.1000/offline.2024"]],
    )

    res = dispatch_writer_tool(
        "camp_cite",
        {"action": "extract_pdf", "file_path": str(pdf_path)},
    )
    assert res.is_error is False, res
    sc = res.structured_content
    assert isinstance(sc, dict)
    assert sc["ok"] is True
    assert sc["essay_id"] is None
    assert "Adversarial Test Paper" not in sc["summary"]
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


_VERSO_FIXTURE_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "camp_cite"
    / "pdf_verso_and_corporate_authors.json"
)
_VERSO_FIXTURE: dict[str, Any] = json.loads(_VERSO_FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", _VERSO_FIXTURE["pdf_verso_cases"], ids=lambda c: c["id"])
def test_extract_metadata_from_pages_verso_and_corporate_cases(case: dict[str, Any]) -> None:
    meta = pdf_cite_extract.extract_metadata_from_pages(case["pages"])
    for key, expected_val in case["expected"].items():
        assert meta[key] == expected_val, (case["id"], key, meta[key], expected_val)
    for prov_key in case["expected_provenance_keys"]:
        assert meta["field_provenance"].get(prov_key) == "pdf", (
            case["id"],
            prov_key,
            meta["field_provenance"],
        )
    assert meta["untrusted"] is True
    assert meta["untrusted_notice"] == UNTRUSTED_FENCE


@pytest.mark.parametrize("trap", _VERSO_FIXTURE["pdf_negative_prose_traps"], ids=lambda c: c["id"])
def test_extract_metadata_from_pages_negative_prose_guards(trap: dict[str, Any]) -> None:
    assert trap["must_be_empty"] or trap["must_not_be_source_type"], trap["id"]
    meta = pdf_cite_extract.extract_metadata_from_pages(trap["pages"])
    for key in trap["must_be_empty"]:
        assert not meta[key], (trap["id"], key, meta[key])
        assert key not in meta["field_provenance"], (trap["id"], key, meta["field_provenance"])
    for forbidden_type in trap["must_not_be_source_type"]:
        assert meta["source_type"] != forbidden_type, (trap["id"], meta["source_type"])


def test_extract_metadata_from_pages_sanitizes_verso_bidi_and_stays_linear_time() -> None:
    dirty_pages = [
        "In J.\u202e Smith & R. Patel (Eds.), Hand\x00book of Coastal Policy (pp. 45–68)\n"
        "Surge\u200b Barriers\nElena Clark\n",
        "Cam\x07bridge: Cam\u202ebridge University Press\n"
        "2nd\u200b ed.\n"
        "ISBN 978-0-19-884049-7\n"
        "Copyright © 2023 by Cambridge University Press\n",
    ]
    meta = pdf_cite_extract.extract_metadata_from_pages(dirty_pages)
    assert meta["isbn"] == "9780198840497"
    assert meta["publisher"] == "Cambridge University Press"
    assert meta["publisher_place"] == "Cambridge"
    assert meta["edition"] == "2nd ed."
    assert meta["container_title"] == "Handbook of Coastal Policy"
    assert meta["editors"] == ["J. Smith", "R. Patel"]
    for val in (
        meta["title"],
        meta["publisher"],
        meta["publisher_place"],
        meta["edition"],
        meta["container_title"],
        *meta["editors"],
    ):
        for forbidden in ("\x00", "\x07", "\u202e", "\u200b"):
            assert forbidden not in val

    adversarial_verso = "\n".join(
        [
            "In " + ("A. " * 2000) + "Smith (2020), " + ("the council reviewed " * 1000),
            "Published in " + ("the summer " * 2000) + "of 2022 as part of a trial",
            "ISBN " + ("9-" * 5000) + "0",
            "Cambridge" + (": " * 2000) + "Press",
            "arXiv:" + ("1" * 50000),
            "PMID: " + ("9" * 50000),
        ]
    )
    t0 = time.process_time()
    adv_meta = pdf_cite_extract.extract_metadata_from_pages([adversarial_verso])
    assert time.process_time() - t0 < 2.0
    assert adv_meta["isbn"] == ""
    assert adv_meta["arxiv_id"] == ""
    assert adv_meta["pmid"] == ""
    assert adv_meta["editors"] == []

    no_heading_prose = (
        "Summary of Pilot Study\n"
        "Thomas Bank\n"
        "During (second edition of the experiment), In Smith (2020), the council reviewed findings.\n"
        "Published in the summer of 2022 as part of a trial.\n"
        "ISBN 978-0-00-000000-0\n"
    )
    prose_meta = pdf_cite_extract.extract_metadata_from_pages([no_heading_prose])
    assert prose_meta["edition"] == ""
    assert prose_meta["isbn"] == ""
    assert prose_meta["publisher"] == ""
    assert prose_meta["publisher_place"] == ""
    assert prose_meta["editors"] == []
    assert prose_meta["container_title"] == ""


def test_extract_pdf_preview_end_to_end_book_verso_ignores_page_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    book_pdf = write_standard_pdf(
        tmp_path,
        "verso-book.pdf",
        [
            ["Coastal Infrastructure Governance", "World Health Organization", "2nd ed."],
            [
                "Geneva: World Health Organization, 2023.",
                "Published by World Health Organization",
                "ISBN 978-92-4-003422-8",
            ],
            ["Contents", "Chapter 1 Overview"],
            ["ISBN 978-0-19-884049-7", "PMID: 34567890", "arXiv:2301.12345v2"],
        ],
    )
    preview = pdf_cite_extract.extract_pdf_citation_preview(str(book_pdf))
    assert preview["preview_pages_read"] == 3
    assert preview["title"] == "Coastal Infrastructure Governance"
    assert preview["authors"] == ["World Health Organization"]
    assert preview["year"] == "2023"
    assert preview["isbn"] == "9789240034228"
    assert preview["publisher"] == "World Health Organization"
    assert preview["publisher_place"] == "Geneva"
    assert preview["edition"] == "2nd ed."
    assert preview["source_type"] == "book"
    assert preview["pmid"] == ""
    assert preview["arxiv_id"] == ""
    assert preview["needs_metadata"] is False
    assert preview["field_provenance"]["isbn"] == "pdf"
    assert preview["field_provenance"]["publisher"] == "pdf"
    assert preview["field_provenance"]["publisher_place"] == "pdf"
    assert preview["field_provenance"]["edition"] == "pdf"
