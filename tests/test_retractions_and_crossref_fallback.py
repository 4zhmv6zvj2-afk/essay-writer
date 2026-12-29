"""Tests for strict retraction hard-refusal and Crossref book/report fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord, ManuscriptIR
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine.gates import run_unified_gates
from essay_writer.research import abstract_backfill, resolvers, search, search_cards, search_helpers
from essay_writer.research.saved_sources import _present_entry
from essay_writer.research.sources import is_retracted_source
from essay_writer.word.render import render_word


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

    lines = search_cards.hit_lines(hits)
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

    abstracts = search_helpers.abstract_hits(card)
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

    def fake_open_url(url: str, **_kwargs: Any) -> Any:
        import json as json_mod

        payload = fake_lookup(url)
        if payload is None:
            return resolvers.safe_url.Response(404, {}, b"{}")
        return resolvers.safe_url.Response(200, {}, json_mod.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(resolvers.safe_url, "open_url", fake_open_url)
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

    # 1. Unified vNext gates add a retracted-source blocker
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title=retracted_source["title"],
                authors=(retracted_source["author"],),
                year=retracted_source["year"],
                doi=retracted_source["doi"],
                retracted=True,
                file_sha256="a" * 64,
            ),
        )
    )
    section = parse_section_markdown(
        section_id="sec-1",
        heading="Introduction",
        body_markdown="Policy shifted [@S1].",
        heading_locked=False,
    )
    ir = ManuscriptIR(
        sequence_id="MOD1004AA-1",
        revision=1,
        contract_sha256="",
        evidence_sha256="",
        title="Coastal adaptation",
        sections=(section,),
    )
    gate_report = run_unified_gates(ir, evidence=catalog)
    assert gate_report.passed is False
    assert any(
        b.code == "citation-retracted-source" and "retracted" in b.message.casefold()
        for b in gate_report.blockers
    )

    # 2. render_word refuses to build a .docx citing a retracted source
    with pytest.raises(ValueError, match="retracted"):
        render_word(draft, [retracted_source], {"module": "MOD1004AA"})

    # 3. saved_sources marks retracted entries unusable
    presented = _present_entry("MOD1004AA-1", dict(retracted_source))
    assert presented["usable"] is False
    assert presented["retracted"] is True
    assert "retracted" in presented["gap"].casefold()


def test_cross_registry_retraction_and_fail_safe_or_invariants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.ir import EvidenceCatalog, EvidenceRecord
    from essay_writer.engine import research_ops
    from essay_writer.research import resolvers, saved_sources, search, search_state
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.paths import bind_workspace_root, uploads_dir, work_dir
    from essay_writer.workspace.state import load_state, save_state

    # 1. Crossref withdrawal / label='Retracted' / relation.is-retracted-by (positive + negative)
    assert resolvers.crossref_retraction_info(
        {"updated-by": [{"type": "withdrawal", "DOI": "10.1000/w1"}]}
    ) == (True, "10.1000/w1")
    assert resolvers.crossref_retraction_info(
        {"updated-by": [{"type": "other", "label": "Retracted", "DOI": "10.1000/r1"}]}
    ) == (True, "10.1000/r1")
    assert resolvers.crossref_retraction_info(
        {"relation": {"is-retracted-by": [{"id": "10.1000/rel1", "id-type": "doi"}]}}
    ) == (True, "10.1000/rel1")
    assert resolvers.crossref_retraction_info(
        {"relation": {"is-referenced-by": [{"id": "10.1000/ref1", "id-type": "doi"}]}}
    ) == (False, "")

    # 2. Cross-registry retraction exclusion in search card (OA retracted, Consensus same DOI clean)
    app_root = tmp_path / "app"
    seq_id = "MOD1004AA-1"
    (app_root / "Essay-writer" / "MOD1004AA" / "versions" / "1").mkdir(parents=True)
    (app_root / "uploads" / "MOD1004AA").mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(app_root))
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    bind_workspace_root(app_root)
    try:
        card = {
            "openalex": {
                "called": True,
                "hits": [
                    {
                        "title": "Retracted Trial",
                        "year": "2022",
                        "doi": "10.1000/ret-cross",
                        "authors": ["Alice Smith"],
                        "retracted": True,
                    },
                    {
                        "title": "Valid Trial",
                        "year": "2023",
                        "doi": "10.1000/valid-cross",
                        "authors": ["Bob Jones"],
                        "abstract": "Valid empirical findings on transit reliability.",
                    },
                ],
            },
            "consensus": {
                "called": True,
                "hits": [
                    {
                        "title": "Retracted Trial",
                        "year": "2022",
                        "doi": "10.1000/ret-cross",
                        "authors": ["Alice Smith"],
                        "abstract": "Consensus copy without retraction flag.",
                    }
                ],
            },
            "unpaywall": [],
        }
        assert [h["doi"] for h in search_helpers.abstract_hits(card)] == ["10.1000/valid-cross"]
        assert [h["doi"] for h in search._card_hits_for_summary(card)] == ["10.1000/valid-cross"]
        saved_abs = search._save_lookup_abstracts(seq_id, card, set())
        assert [row.get("doi") for row in saved_abs] == ["10.1000/valid-cross"]
        slot = {
            "openalex": card["openalex"],
            "consensus": card["consensus"],
            "unpaywall": [],
        }
        assert search._count_slots([slot]) == 1
        assert search._collect_unpaywall_dois(slot, set()) == ["10.1000/valid-cross"]

        # 3. Fail-safe OR across merge, conflict, refresh, all_gathered, and slot compaction
        merged_pdf = search_helpers.merge_pdf_record(
            {"locator": "uploads/MOD1004AA/a.pdf", "doi": "10.1000/ret-cross", "retracted": True},
            {"locator": "uploads/MOD1004AA/a.pdf", "doi": "10.1000/ret-cross", "retracted": False},
        )
        assert merged_pdf.get("retracted") is True

        compacted = search_helpers.compact_slot_hit(card["openalex"]["hits"][0])
        assert compacted.get("retracted") is True

        kept_conflict, _, _ = saved_sources._enrich_frozen(
            {"source_id": "doi:10.1000/c1", "author": "Smith, A.", "year": "2022", "title": "T"},
            "",
            {"id": "doi:10.1000/c1", "conflict": "mismatch", "retracted": True},
        )
        assert kept_conflict.get("retracted") is True

        state = load_state(seq_id)
        state["research"] = {
            "full": {
                "sources": [
                    {
                        "id": "doi:10.1000/g1",
                        "doi": "10.1000/g1",
                        "title": "Gathered",
                        "year": "2022",
                        "author": "Smith, A.",
                        "retracted": False,
                    }
                ]
            },
            "summary": {
                "sources": [
                    {
                        "id": "doi:10.1000/g1",
                        "doi": "10.1000/g1",
                        "title": "Gathered",
                        "year": "2022",
                        "author": "Smith, A.",
                        "retracted": True,
                    }
                ]
            },
        }
        save_state(seq_id, state)
        gathered = saved_sources.all_gathered(seq_id)
        assert len(gathered) == 1 and gathered[0].get("retracted") is True

        # 4. Offline save_verified_evidence honors search-card retractions & snowball skips retracted seeds
        ev_seq_id = "MOD1005AA-1"
        (app_root / "Essay-writer" / "MOD1005AA" / "versions" / "1").mkdir(parents=True)
        (app_root / "uploads" / "MOD1005AA").mkdir(parents=True)
        store = SequenceStore(ev_seq_id, db_path=work_dir(ev_seq_id) / "sequence.db")
        store.initialize()
        search_state.save_search_card(ev_seq_id, card)
        note_path = uploads_dir(ev_seq_id) / "ret-note.md"
        note_path.write_text("Retracted Trial empirical notes.", encoding="utf-8")
        catalog = EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Retracted Trial",
                    authors=("Alice Smith",),
                    year="2022",
                    doi="10.1000/ret-cross",
                    locator="uploads/MOD1005AA/ret-note.md",
                    retracted=False,
                ),
            )
        )
        saved_ev = research_ops.save_verified_evidence(store, catalog)
        assert saved_ev.catalog.records[0].retracted is True
        seed_dois, seed_titles = research_ops._resolve_snowball_seeds(
            evidence=saved_ev.catalog, seed_dois=None, source_ids=None
        )
        assert seed_dois == [] and seed_titles == []

        # 5. backfill_missing_abstracts skips retracted hits and same-title preprint twins
        backfill_calls: list[str] = []
        monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
        backfill_hits: list[dict[str, Any]] = [
            {"title": "Retracted Trial", "doi": "10.1000/ret", "retracted": True},
            {"title": "Retracted Trial", "doi": "10.48550/arxiv.2401.2"},
        ]

        def record_backfill(url: str, _hosts: frozenset[str]) -> Any:
            backfill_calls.append(url)
            return {"message": {"abstract": "Should never be fetched."}}

        filled = abstract_backfill.backfill_missing_abstracts(
            backfill_hits, fetch_json=record_backfill
        )
        assert filled == 0
        assert backfill_calls == []
    finally:
        bind_workspace_root(None)
