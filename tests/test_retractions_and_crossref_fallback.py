"""Tests for strict retraction hard-refusal and Crossref book/report fallback."""

from __future__ import annotations

from typing import Any

import pytest

from essay_writer.research import resolvers, search
from essay_writer.research.saved_sources import _present_entry
from essay_writer.research.sources import is_retracted_source
from essay_writer.word.draft_record import check_record_citations
from essay_writer.word.gates import evaluate_gates
from essay_writer.word.validate import inspect_pack
from essay_writer.word.word import render_word


def test_openalex_search_marks_retracted_and_excludes_from_downloads_and_abstracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)
    monkeypatch.setattr(
        search,
        "_get_json",
        lambda url, headers=None: {
            "results": [
                {
                    "title": "Retracted study on coastal trends",
                    "publication_year": 2018,
                    "doi": "https://doi.org/10.5555/retracted-1",
                    "is_retracted": True,
                    "authorships": [{"author": {"display_name": "Jane Smith"}}],
                    "abstract_inverted_index": {"Retracted": [0], "findings": [1]},
                    "open_access": {"oa_url": "https://example.org/retracted.pdf"},
                    "best_oa_location": {"pdf_url": "https://example.org/retracted-direct.pdf"},
                },
                {
                    "title": "Valid study on coastal trends",
                    "publication_year": 2021,
                    "doi": "https://doi.org/10.5555/valid-1",
                    "is_retracted": False,
                    "authorships": [{"author": {"display_name": "Rohan Patel"}}],
                    "abstract_inverted_index": {"Solid": [0], "evidence": [1]},
                    "open_access": {"oa_url": "https://example.org/valid.pdf"},
                    "best_oa_location": {"pdf_url": "https://example.org/valid-direct.pdf"},
                },
            ],
            "meta": {},
        },
    )

    result = search.openalex_search("coastal trends")
    hits = result["hits"]
    assert len(hits) == 2
    assert is_retracted_source(hits[0]) is True
    assert is_retracted_source(hits[1]) is False

    lines = search._hit_lines(hits)
    assert "[RETRACTED — excluded; do not cite]" in lines[0]
    assert "RETRACTED" not in lines[1]

    card: dict[str, Any] = {
        "openalex": result,
        "consensus": {"called": False, "hits": [], "remind": ""},
        "unpaywall": [
            {
                "called": True,
                "doi": "10.5555/retracted-1",
                "oa_url": "https://example.org/unpaywall-retracted.pdf",
            },
            {
                "called": True,
                "doi": "10.5555/valid-1",
                "oa_url": "https://example.org/unpaywall-valid.pdf",
            },
        ],
    }
    candidates = search._open_candidates(card)
    candidate_urls = [item["url"] for item in candidates]
    assert "https://example.org/retracted.pdf" not in candidate_urls
    assert "https://example.org/retracted-direct.pdf" not in candidate_urls
    assert "https://example.org/unpaywall-retracted.pdf" not in candidate_urls
    assert "https://example.org/valid-direct.pdf" in candidate_urls
    assert "https://example.org/unpaywall-valid.pdf" in candidate_urls

    abstracts = search._abstract_hits(card)
    assert [hit["doi"] for hit in abstracts] == ["10.5555/valid-1"]


def test_crossref_lookup_falls_back_to_books_and_reports_on_journal_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_urls: list[str] = []
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)

    def fake_lookup(url: str) -> dict[str, Any]:
        seen_urls.append(url)
        if "type%3Ajournal-article" in url or "type:journal-article" in url:
            return {"message": {"items": []}}
        return {
            "message": {
                "items": [
                    {
                        "DOI": "10.5555/book-design",
                        "title": ["Research Design in Practice"],
                        "publisher": "Academic Press",
                        "publisher-location": "London",
                        "issued": {"date-parts": [[2022]]},
                        "author": [{"family": "Creswell"}],
                    }
                ]
            }
        }

    monkeypatch.setattr(resolvers, "_lookup_json", fake_lookup)
    record = resolvers.crossref_lookup(
        "Research Design in Practice", year="2022", author="Creswell, J."
    )
    assert record is not None
    assert record["doi"] == "10.5555/book-design"
    assert record["publisher"] == "Academic Press"
    assert record["place"] == "London"
    assert len(seen_urls) == 2
    assert "journal-article" in seen_urls[0]
    assert "book-chapter" in seen_urls[1]
    assert "updated-by" in seen_urls[0]


def test_crossref_doi_lookup_catches_retraction_watch_notice_in_lookup_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)

    def fake_lookup(url: str) -> dict[str, Any] | None:
        if "api.crossref.org/works/10.5555%2Fretracted-doi" in url:
            return {
                "message": {
                    "DOI": "10.5555/retracted-doi",
                    "container-title": ["Journal of Testing"],
                    "updated-by": [
                        {
                            "DOI": "10.5555/retraction-notice",
                            "type": "retraction",
                            "label": "Retraction",
                            "source": "retraction-watch",
                        }
                    ],
                }
            }
        if "doi.org/api/handles/" in url:
            return None
        return None

    monkeypatch.setattr(resolvers, "_lookup_json", fake_lookup)
    source = {
        "id": "doi:10.5555/retracted-doi",
        "locator": "uploads/MOD1004AA/paper.pdf",
        "doi": "10.5555/retracted-doi",
        "author": "Smith, J.",
        "year": "2019",
        "title": "Uploaded paper with DOI",
    }
    updated, calls, provenance = resolvers.apply_lookup_fields(
        source, "Uploaded paper text citing 10.5555/retracted-doi."
    )
    assert updated.get("retracted") is True
    assert updated.get("retraction_doi") == "10.5555/retraction-notice"
    assert provenance.get("retracted") == "lookup"
    assert any(call["name"] == "crossref" and call["result"] == "matched" for call in calls)


def test_strict_hard_refusal_across_citations_gates_validate_render_and_saved_sources() -> None:
    retracted_source: dict[str, Any] = {
        "short_id": "S1",
        "source_id": "doi:10.5555/retracted-1",
        "id": "doi:10.5555/retracted-1",
        "locator": "uploads/MOD1004AA/retracted.pdf",
        "author": "Smith, J.",
        "authors": [{"family": "Smith", "given": "Jane"}],
        "year": "2018",
        "title": "Retracted study on coastal trends",
        "doi": "10.5555/retracted-1",
        "retracted": True,
        "retraction_doi": "10.5555/retraction-notice",
        "reference": "Smith, J. (2018) 'Retracted study on coastal trends', Journal, 1(1), pp. 1-5.",
    }
    draft = {
        "title": "Coastal adaptation",
        "sections": [
            {
                "heading": "Introduction",
                "paragraphs": ["Coastal policy shifted rapidly [@S1]."],
            }
        ],
    }

    # 1. check_record_citations refuses retracted citation
    cite_report = check_record_citations(draft, [retracted_source])
    assert cite_report["ok"] is False
    assert any(issue["code"] == "retracted-source" for issue in cite_report["issues"])

    # 2. evaluate_gates fails Gate 7 (citations) and Gate 9 (references)
    gate_report = evaluate_gates(
        "MOD1004AA-1",
        pack={
            "title": "Coastal adaptation",
            "sections": [{"heading": "Introduction", "paragraphs": ["Policy shifted [@S1]."]}],
            "sources": [retracted_source],
        },
    )
    assert gate_report["ok"] is False
    gates_by_name = {item["name"]: item for item in gate_report["gates"]}
    assert gates_by_name["citations"]["passed"] is False
    assert "retracted" in gates_by_name["citations"]["reason"].casefold()
    assert gates_by_name["references"]["passed"] is False
    assert "retracted" in gates_by_name["references"]["reason"].casefold()

    # 3. inspect_pack adds a retracted-source blocker
    pack_report = inspect_pack(
        "MOD1004AA-1",
        {
            "essay_id": "MOD1004AA-1",
            "format": "docx",
            "referencing": "harvard",
            "title": "Coastal adaptation",
            "sections": [{"heading": "Introduction", "body": "Policy shifted [@S1]."}],
            "sources": [retracted_source],
        },
    )
    assert any(blocker["code"] == "retracted-source" for blocker in pack_report["blockers"])

    # 4. render_word refuses to build a .docx citing a retracted source
    with pytest.raises(ValueError, match="retracted"):
        render_word(draft, [retracted_source], {"module": "MOD1004AA"})

    # 5. saved_sources marks retracted entries unusable
    presented = _present_entry("MOD1004AA-1", dict(retracted_source))
    assert presented["usable"] is False
    assert presented["retracted"] is True
    assert "retracted" in presented["gap"].casefold()
