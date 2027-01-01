"""Focused unit tests for PR 4: deepened research/search_state.py and zero-MCP engine/research_ops.py."""

from __future__ import annotations

import inspect
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from helpers import setup_workspace, write_standard_pdf

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    ManuscriptIR,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.domain.source_relevance import RelevanceContext
from essay_writer.engine.research_ops import (
    ResearchProviders,
    audit_claim_graph,
    build_relevance_context,
    check_sequence_pdfs,
    open_sequence_source,
    prune_unused_evidence,
    resolve_search_parameters,
    run_snowball_for_sequence,
    save_verified_evidence,
)
from essay_writer.mcp import tool_research
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import downloads, search_state
from essay_writer.research.download_state import empty_download_state, save_download_state
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _sample_contract(
    *,
    question: str = "Does urban congestion pricing improve bus reliability?",
    target_words: int = 2000,
    gather_floor: int | None = 16,
) -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question=question,
        word_band=WordBand(
            min_words=max(500, target_words - 500),
            max_words=target_words + 500,
            target_words=target_words,
        ),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction", "Analysis", "Conclusion"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=100.0,
                top_band_description="Assesses bus headway reliability and commuter equity.",
            ),
        ),
        gather_floor=gather_floor,
    )


def _write_text_source(ws: Path, module: str, filename: str, text: str) -> str:
    folder = ws / "uploads" / module
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / filename
    target.write_text(text, encoding="utf-8")
    return f"uploads/{module}/{filename}"


def _make_fake_providers(
    *,
    calls: dict[str, list[dict[str, Any]]] | None = None,
    registry_response: Mapping[str, Any] | Exception | None = None,
    snowball_response: Mapping[str, Any] | None = None,
) -> ResearchProviders:
    log = calls if calls is not None else {}

    def _record(name: str, payload: dict[str, Any]) -> None:
        log.setdefault(name, []).append(payload)

    def _dig(**kwargs: Any) -> dict[str, Any]:
        _record("essay_dig", dict(kwargs))
        if kwargs.get("step") == "preview":
            return {"ok": True, "wrote": False, "previewFingerprint": "fp-fake-dig"}
        return {"ok": True, "wrote": True, "stored": True, "next": "Fake search saved."}

    def _download_leftovers(**kwargs: Any) -> dict[str, Any]:
        _record("essay_download_leftovers", dict(kwargs))
        return {"ok": True, "wrote": True, "stored": True, "next": "Fake downloads done."}

    def _summary(**kwargs: Any) -> dict[str, Any]:
        _record("essay_research_summary", dict(kwargs))
        if kwargs.get("step") == "preview":
            return {"ok": True, "wrote": False, "previewFingerprint": "fp-fake-sum"}
        return {"ok": True, "wrote": True, "stored": True, "next": "Fake summary saved."}

    def _full(**kwargs: Any) -> dict[str, Any]:
        _record("essay_research_full", dict(kwargs))
        if kwargs.get("step") == "preview":
            return {"ok": True, "wrote": False, "previewFingerprint": "fp-fake-full"}
        return {"ok": True, "wrote": True, "stored": True, "next": "Fake review saved."}

    def _snowball(
        seed_dois: Sequence[str],
        *,
        max_prior: int = 8,
        max_later: int = 8,
        seed_titles: Sequence[Mapping[str, Any]] | None = None,
        relevance_context: RelevanceContext | None = None,
        exclude_dois: Collection[str] = (),
        exclude_titles: Collection[str] = (),
        provenance_out: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        _record(
            "openalex_snowball",
            {
                "seed_dois": list(seed_dois),
                "max_prior": max_prior,
                "max_later": max_later,
                "seed_titles": list(seed_titles or []),
                "relevance_context": relevance_context,
                "exclude_dois": set(exclude_dois),
                "exclude_titles": set(exclude_titles),
            },
        )
        if snowball_response is not None:
            return dict(snowball_response)
        return {
            "mode": "live",
            "seed_dois": list(seed_dois),
            "seeds": [{"doi": d} for d in seed_dois],
            "prior_classics": [{"title": "Classic Transit Economics", "year": 1969}],
            "later_responses": [{"title": "Modern Congestion Pricing", "year": 2025}],
            "requests_made": 2,
            "errors": [],
        }

    def _registry_check(
        *,
        doi: str | None = None,
        title: str | None = None,
        year: str | int | None = None,
    ) -> Mapping[str, Any]:
        _record("check_two_registry_existence", {"doi": doi, "title": title, "year": year})
        if isinstance(registry_response, Exception):
            raise registry_response
        if registry_response is not None:
            return dict(registry_response)
        return {
            "checked_registries": ["crossref", "openalex"],
            "confirmed_registries": ["crossref", "openalex"],
            "two_of_three_confirmed": True,
            "retracted_by_registry": False,
            "offline_skipped": False,
        }

    return ResearchProviders(
        essay_dig=_dig,
        essay_download_leftovers=_download_leftovers,
        essay_research_summary=_summary,
        essay_research_full=_full,
        openalex_snowball=_snowball,
        check_two_registry_existence=_registry_check,
    )


# ---------------------------------------------------------------------------
# 1. search_state.py: canonical 9-bucket indexing & candidate enrichment
# ---------------------------------------------------------------------------


def test_search_state_indexes_all_nine_buckets_from_card_and_persisted_essay_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "SRCH9001-1"
    sequence_dir("SRCH9001", 1).mkdir(parents=True, exist_ok=True)

    card: dict[str, Any] = {
        "openalex": {
            "hits": [
                {
                    "doi": "https://doi.org/10.1000/Bucket-OpenAlex",
                    "title": "OpenAlex Urban Bus Speeds",
                    "cited_by_count": 120,
                    "abstract": "OpenAlex abstract on congestion pricing.",
                    "primary_topic": {"display_name": "Urban Transport"},
                }
            ]
        },
        "crossref": {
            "items": [
                {
                    "doi": "10.1000/bucket-crossref",
                    "title": "Crossref Bus Headway Study",
                    "cited_by_count": 45,
                    "abstract": "Crossref abstract on headway reliability.",
                    "primary_topic": "Transit Operations",
                }
            ]
        },
        "consensus": {
            "results": [
                {
                    "doi": "10.1000/bucket-consensus",
                    "title": "Consensus Commuter Equity Analysis",
                    "cited_by_count": 33,
                    "abstract_snippet": "Consensus snippet on commuter equity.",
                }
            ]
        },
        "papers": [
            {
                "doi": "10.1000/bucket-papers",
                "title": "Papers Bucket Metro Study",
                "cited_by_count": 19,
                "abstract": "Papers bucket abstract.",
            }
        ],
        "results": [
            {
                "doi": "10.1000/bucket-results",
                "title": "Results Bucket Toll Analysis",
                "cited_by_count": 11,
                "abstract": "Results bucket abstract.",
            }
        ],
        "unpaywall": [
            {
                "doi": "10.1000/bucket-unpaywall",
                "title": "Unpaywall Open Access Paper",
                "cited_by_count": 28,
                "abstract": "Unpaywall open access abstract.",
                "primary_topic": "Open Science",
                "oa_url": "https://example.org/unpaywall-oa.pdf",
            }
        ],
        "pdf_files": [
            {
                "doi": "10.1000/bucket-pdf-files",
                "title": "PDF Files Bucket Report",
                "cited_by_count": 64,
                "abstract": "PDF files bucket abstract.",
                "primary_topic": "Municipal Policy",
            }
        ],
        "abstract_files": [
            {
                "doi": "10.1000/bucket-abstract-files",
                "title": "Abstract Files Bucket Study",
                "cited_by_count": 7,
                "abstract_snippet": "Abstract files snippet text.",
                "primary_topic": "Traffic Engineering",
            }
        ],
        "candidate_summary": [
            {
                "doi": "10.1000/bucket-candidate-summary",
                "title": "Candidate Summary Transit Review",
                "cited_by_count": 88,
                "abstract_snippet": "Candidate summary transit review snippet.",
                "primary_topic": "Public Transit",
            },
            # Boolean/negative cited_by_count must be ignored cleanly.
            {
                "doi": "10.1000/bucket-bad-count",
                "title": "Bad Count Paper",
                "cited_by_count": True,
                "abstract": "Valid abstract despite bool cited_by_count.",
            },
        ],
    }

    assert search_state.SEARCH_CARD_BUCKETS == (
        "openalex",
        "crossref",
        "consensus",
        "papers",
        "results",
        "unpaywall",
        "pdf_files",
        "abstract_files",
        "candidate_summary",
    )

    idx = search_state.index_search_card_metadata(card)
    by_doi, by_title = idx
    assert len(by_doi) == 10
    assert by_doi["10.1000/bucket-openalex"]["primary_topic"] == "Urban Transport"
    assert by_doi["10.1000/bucket-crossref"]["cited_by_count"] == 45
    assert by_doi["10.1000/bucket-consensus"]["abstract"] == "Consensus snippet on commuter equity."
    assert by_doi["10.1000/bucket-papers"]["cited_by_count"] == 19
    assert by_doi["10.1000/bucket-results"]["cited_by_count"] == 11
    assert by_doi["10.1000/bucket-unpaywall"]["cited_by_count"] == 28
    assert by_doi["10.1000/bucket-pdf-files"]["primary_topic"] == "Municipal Policy"
    assert by_doi["10.1000/bucket-abstract-files"]["abstract"] == "Abstract files snippet text."
    assert by_doi["10.1000/bucket-candidate-summary"]["cited_by_count"] == 88
    assert "cited_by_count" not in by_doi["10.1000/bucket-bad-count"]
    assert by_doi["10.1000/bucket-bad-count"]["abstract"].startswith("Valid abstract")

    # Title fallback works when DOI is omitted.
    found_by_title = idx.lookup(title="Candidate Summary Transit Review")
    assert found_by_title["cited_by_count"] == 88
    assert search_state.normalized_title_lookup_key("Candidate Summary Transit Review") in by_title

    # Persisted essay_id lookup matches direct card lookup.
    search_state.save_search_card(seq_id, card)
    persisted_idx = search_state.index_search_card_metadata(seq_id)
    assert persisted_idx.by_doi == idx.by_doi
    assert persisted_idx.by_title == idx.by_title


def test_search_state_enrich_candidate_rows_covers_all_nine_buckets_and_skips_retracted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "SRCH9002-1"
    sequence_dir("SRCH9002", 1).mkdir(parents=True, exist_ok=True)

    card: dict[str, Any] = {
        "openalex": {
            "hits": [
                {
                    "doi": "10.1000/retracted-paper",
                    "title": "Retracted Paper",
                    "is_retracted": True,
                    "abstract": "Must not enrich from retracted records.",
                    "pdf_url": "https://example.org/retracted.pdf",
                }
            ]
        },
        "unpaywall": [
            {
                "doi": "10.1000/unpaywall-only",
                "title": "Unpaywall Bus Reliability Paper",
                "oa_url": "https://example.org/unpaywall-bus.pdf",
                "abstract": "Urban congestion pricing improves bus reliability.",
                "cited_by_count": 50,
            }
        ],
        "pdf_files": [
            {
                "doi": "10.1000/pdf-files-only",
                "title": "PDF Files Bus Speed Paper",
                "pdf_url": "https://example.org/pdf-files-bus.pdf",
                "abstract": "Congestion tolls reduce peak bus delays.",
                "primary_topic": "Urban Mobility",
            }
        ],
        "abstract_files": [
            {
                "doi": "10.1000/abstract-files-only",
                "title": "Abstract Files Transit Equity",
                "abstract_snippet": "Commuter equity improves under congestion pricing.",
                "url": "https://example.org/abstract-equity",
            }
        ],
        "candidate_summary": [
            {
                "doi": "10.1000/summary-only",
                "title": "Candidate Summary Bus Corridor",
                "abstract_snippet": "Bus corridor headways stabilize after road pricing.",
                "primary_topic": "Public Transport",
                "cited_by_count": 77,
                "pdf_url": "https://example.org/summary-corridor.pdf",
            }
        ],
    }

    rows = [
        {"url": "https://example.org/unpaywall-bus.pdf", "doi": "10.1000/unpaywall-only"},
        {"url": "https://example.org/pdf-files-bus.pdf", "doi": "10.1000/pdf-files-only"},
        {"url": "https://example.org/abstract-equity", "doi": "10.1000/abstract-files-only"},
        {"url": "https://example.org/summary-corridor.pdf", "doi": "10.1000/summary-only"},
        {"url": "https://example.org/retracted.pdf", "doi": "10.1000/retracted-paper"},
    ]

    enriched = search_state.enrich_candidate_rows(card, rows)
    by_doi = {row["doi"]: row for row in enriched}

    assert by_doi["10.1000/unpaywall-only"]["oa_url"] == "https://example.org/unpaywall-bus.pdf"
    assert "bus reliability" in by_doi["10.1000/unpaywall-only"]["abstract"]
    assert by_doi["10.1000/unpaywall-only"]["cited_by_count"] == 50

    assert by_doi["10.1000/pdf-files-only"]["pdf_url"] == "https://example.org/pdf-files-bus.pdf"
    assert by_doi["10.1000/pdf-files-only"]["primary_topic"] == "Urban Mobility"

    assert "Commuter equity" in by_doi["10.1000/abstract-files-only"]["abstract"]

    assert by_doi["10.1000/summary-only"]["pdf_url"] == "https://example.org/summary-corridor.pdf"
    assert by_doi["10.1000/summary-only"]["cited_by_count"] == 77
    assert "headways stabilize" in by_doi["10.1000/summary-only"]["abstract"]

    # Retracted entry must NOT contribute abstract or pdf_url.
    assert "abstract" not in by_doi["10.1000/retracted-paper"]
    assert "pdf_url" not in by_doi["10.1000/retracted-paper"]

    # End-to-end check through downloads.leftover_addresses: unpaywall row enriched from
    # candidate_summary/unpaywall survives relevance filtering!
    search_state.save_search_card(seq_id, card)
    rel_ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    leftovers = downloads.leftover_addresses(seq_id, relevance_context=rel_ctx)
    leftover_urls = [row["url"] for row in leftovers]
    assert "https://example.org/unpaywall-bus.pdf" in leftover_urls
    assert "https://example.org/retracted.pdf" not in leftover_urls


def test_leftover_addresses_skips_retracted_dois_across_all_nine_search_card_buckets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "SRCH9003-1"
    sequence_dir("SRCH9003", 1).mkdir(parents=True, exist_ok=True)

    # Retractions flagged ONLY in the extra buckets (pdf_files, abstract_files, candidate_summary)
    # must suppress matching DOIs across unpaywall, openalex, failures, and extra_candidates.
    card: dict[str, Any] = {
        "openalex": {
            "hits": [
                {
                    "doi": "10.1000/retracted-in-pdf-files",
                    "title": "Retracted Via PDF Files",
                    "pdf_url": "https://example.org/retracted-from-pdf-files.pdf",
                },
                {
                    "doi": "10.1000/clean-openalex",
                    "title": "Clean OpenAlex Bus Paper",
                    "pdf_url": "https://example.org/clean-openalex.pdf",
                },
            ]
        },
        "unpaywall": [
            {
                "doi": "10.1000/retracted-in-abstract-files",
                "oa_url": "https://example.org/retracted-from-abstract-files.pdf",
            },
            {
                "doi": "10.1000/clean-unpaywall",
                "oa_url": "https://example.org/clean-unpaywall.pdf",
            },
        ],
        "pdf_files": [
            {
                "doi": "10.1000/retracted-in-pdf-files",
                "title": "Retracted Via PDF Files",
                "is_retracted": True,
            }
        ],
        "abstract_files": [
            {
                "doi": "10.1000/retracted-in-abstract-files",
                "title": "Retracted Via Abstract Files",
                "retracted": True,
            }
        ],
        "candidate_summary": [
            {
                "doi": "10.1000/retracted-in-summary",
                "title": "Retracted Via Candidate Summary",
                "is_retracted": True,
            },
            {
                "doi": "10.1000/clean-summary",
                "title": "Clean Candidate Summary Paper",
                "oa_url": "https://example.org/clean-summary.pdf",
            },
        ],
    }
    search_state.save_search_card(seq_id, card)

    dl_state = empty_download_state()
    dl_state["failures"].append(
        {
            "url": "https://example.org/retracted-from-summary-failure.pdf",
            "bucket": "paywall",
            "attempts": 1,
            "doi": "10.1000/retracted-in-summary",
            "title": "Retracted Failure Row",
        }
    )
    save_download_state(seq_id, dl_state)

    assert search_state.retracted_dois_in_search_card(card) == {
        "10.1000/retracted-in-pdf-files",
        "10.1000/retracted-in-abstract-files",
        "10.1000/retracted-in-summary",
    }

    rows = downloads.leftover_addresses(
        seq_id,
        extra_candidates=[
            {
                "doi": "10.1000/retracted-in-summary",
                "pdf_url": "https://example.org/retracted-extra.pdf",
                "title": "Retracted Extra Candidate",
            }
        ],
    )
    urls = [row["url"] for row in rows]
    assert "https://example.org/retracted-from-pdf-files.pdf" not in urls
    assert "https://example.org/retracted-from-abstract-files.pdf" not in urls
    assert "https://example.org/retracted-from-summary-failure.pdf" not in urls
    assert "https://example.org/retracted-extra.pdf" not in urls
    assert "https://example.org/clean-openalex.pdf" in urls
    assert "https://example.org/clean-unpaywall.pdf" in urls
    assert "https://example.org/clean-summary.pdf" in urls


# ---------------------------------------------------------------------------
# 2. engine/research_ops.py: build_relevance_context & resolve_search_parameters
# ---------------------------------------------------------------------------


def test_build_relevance_context_unifies_all_four_phase2_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "REL9001-1"
    sequence_dir("REL9001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)

    # Without contract or claim graph: save_evidence / snowball / download_remaining return None.
    assert build_relevance_context(store) is None
    assert build_relevance_context(store, include_section_claims=True, skip_off_topic=False) is None
    assert (
        build_relevance_context(
            store,
            include_section_claims=True,
            fallback_to_claim_graph=True,
            include_max_downloads=True,
        )
        is None
    )

    # Search mode without contract falls back to query.
    search_no_contract = resolve_search_parameters(store, query="urban bus speeds")
    assert search_no_contract.question == "urban bus speeds"
    assert search_no_contract.relevance_context.question == "urban bus speeds"
    assert search_no_contract.relevance_context.max_downloads is None

    # ClaimGraph-only fallback for download_remaining.
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Congestion tolls cut bus delays.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Peak bus speeds increase by 15 percent.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1"),),
                ),
            ),
        ),
        actor="assistant",
    )
    dl_graph_only = build_relevance_context(
        store,
        include_section_claims=True,
        fallback_to_claim_graph=True,
        include_max_downloads=True,
    )
    assert dl_graph_only is not None
    assert dl_graph_only.question == "Congestion tolls cut bus delays."
    assert dl_graph_only.section_claims == ("Peak bus speeds increase by 15 percent.",)

    # Save contract and test all 4 modes.
    store.save_contract(_sample_contract(target_words=2000, gather_floor=16), actor="student")

    # (a) search mode
    search_params = resolve_search_parameters(
        store,
        query="congestion pricing",
        sub_questions=["How do bus headways respond?"],
    )
    assert search_params.question == "Does urban congestion pricing improve bus reliability?"
    assert search_params.relevance_context.sub_questions == ("How do bus headways respond?",)
    assert search_params.relevance_context.max_downloads == 24
    assert any(
        "commuter equity" in c.lower() for c in search_params.relevance_context.rubric_criteria
    )

    # Small target_words override clears contract gather_floor and clamps to 12.
    search_small = resolve_search_parameters(store, query="congestion pricing", target_words=500)
    assert search_small.gather_floor is None
    assert search_small.relevance_context.max_downloads == 12

    # (b) download_remaining mode
    dl_ctx = build_relevance_context(
        store,
        include_section_claims=True,
        fallback_to_claim_graph=True,
        include_max_downloads=True,
    )
    assert dl_ctx is not None
    assert dl_ctx.max_downloads == 24
    assert "Congestion tolls cut bus delays." in dl_ctx.section_claims
    assert "Peak bus speeds increase by 15 percent." in dl_ctx.section_claims

    # (c) snowball mode
    sb_ctx = build_relevance_context(store, include_section_claims=True, skip_off_topic=False)
    assert sb_ctx is not None
    assert sb_ctx.skip_off_topic is False
    assert "Peak bus speeds increase by 15 percent." in sb_ctx.section_claims

    # (d) save_evidence mode
    ev_ctx = build_relevance_context(store)
    assert ev_ctx is not None
    assert ev_ctx.section_claims == ()
    assert ev_ctx.max_downloads is None


# ---------------------------------------------------------------------------
# 3. engine/research_ops.py: save_verified_evidence (enrichment, retraction, fault tolerance)
# ---------------------------------------------------------------------------


def test_save_verified_evidence_enriches_from_search_card_mutates_retracted_and_survives_registry_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    seq_id = "EV9001-1"
    sequence_dir("EV9001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(), actor="student")

    locator = _write_text_source(
        ws,
        "EV9001",
        "smith-2023.txt",
        (
            "Urban Congestion Pricing and Bus Reliability\n"
            "In a randomised controlled trial of 420 bus corridors, "
            "congestion pricing reduced peak headway variance by 18 percent.\n"
        ),
    )

    # Put enrichment metadata in the candidate_summary bucket (previously missed by 5-bucket walks).
    search_state.save_search_card(
        seq_id,
        {
            "candidate_summary": [
                {
                    "doi": "10.1000/smith.2023",
                    "title": "Urban Congestion Pricing and Bus Reliability",
                    "cited_by_count": 210,
                    "abstract_snippet": "Urban congestion pricing improves bus reliability.",
                    "primary_topic": "Urban Transport Policy",
                }
            ]
        },
    )

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing and Bus Reliability",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/smith.2023",
                locator=locator,
                file_sha256="",
                key_findings=("Peak headway variance fell by 18 percent.",),
            ),
        )
    )

    # (a) Happy path with fake provider confirming existence in 2 registries.
    calls: dict[str, list[dict[str, Any]]] = {}
    res = save_verified_evidence(store, catalog, providers=_make_fake_providers(calls=calls))
    assert len(res.catalog.records) == 1
    assert res.catalog.records[0].retracted is False
    assert res.registry_retracted_ids == ()
    assert res.provenance_badges_by_id["S1"]["two_of_three_confirmed"] is True
    assert res.study_quality_by_id["S1"]["cited_by_count"] == 210
    assert res.source_relevance_by_id is not None
    assert res.source_relevance_by_id["S1"]["band"] == "strong"
    assert len(calls["check_two_registry_existence"]) == 1

    # (b) Registry flags retraction -> persisted record mutated to retracted=True!
    retracted_providers = _make_fake_providers(
        registry_response={
            "checked_registries": ["crossref", "openalex"],
            "confirmed_registries": ["crossref"],
            "two_of_three_confirmed": False,
            "retracted_by_registry": True,
            "offline_skipped": False,
        }
    )
    res_ret = save_verified_evidence(store, catalog, providers=retracted_providers)
    assert res_ret.registry_retracted_ids == ("S1",)
    assert res_ret.catalog.records[0].retracted is True
    persisted = store.load_evidence()
    assert persisted is not None and persisted.records[0].retracted is True

    # (c) Registry raises unexpected error -> never blocks valid opened evidence!
    err_providers = _make_fake_providers(registry_response=RuntimeError("registry timeout"))
    res_err = save_verified_evidence(store, catalog, providers=err_providers)
    assert res_err.registry_retracted_ids == ()
    assert res_err.catalog.records[0].retracted is False
    assert res_err.provenance_badges_by_id["S1"]["offline_skipped"] is True


# ---------------------------------------------------------------------------
# 4. engine/research_ops.py: prune_unused_evidence
# ---------------------------------------------------------------------------


def test_prune_unused_evidence_handles_invalid_missing_in_use_and_clean_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "PRN9001-1"
    sequence_dir("PRN9001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)

    # (a) Invalid / empty drop_source_ids -> invalid-input without creating DB.
    bad_empty = prune_unused_evidence(store, [])
    assert bad_empty.ok is False
    assert bad_empty.error_code == "invalid-input"
    assert not store.exists()

    bad_elem = prune_unused_evidence(store, ["S1", ""])
    assert bad_elem.ok is False
    assert bad_elem.error_code == "invalid-input"

    # (b) No saved evidence -> not-found.
    missing_ev = prune_unused_evidence(store, ["S1"])
    assert missing_ev.ok is False
    assert missing_ev.error_code == "not-found"

    # Seed contract + 3 evidence records.
    store.save_contract(_sample_contract(), actor="student")
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Paper One",
                authors=("Smith, A.",),
                year="2023",
                locator="uploads/PRN9001/s1.txt",
                file_sha256="1" * 64,
            ),
            EvidenceRecord(
                source_id="S2",
                title="Paper Two",
                authors=("Jones, B.",),
                year="2024",
                locator="uploads/PRN9001/s2.txt",
                file_sha256="2" * 64,
            ),
            EvidenceRecord(
                source_id="S3",
                title="Paper Three",
                authors=("Lee, C.",),
                year="2022",
                locator="uploads/PRN9001/s3.txt",
                file_sha256="3" * 64,
            ),
        )
    )
    initial_sha = store.save_evidence(catalog, actor="assistant")

    # Cite S1 in ClaimGraph.
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Congestion pricing cuts bus delays.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Tolls reduce peak bus congestion.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1"),),
                ),
            ),
        ),
        actor="assistant",
    )

    # (c) Refuses S1 because it is cited in ClaimGraph (leading @ normalized).
    in_graph = prune_unused_evidence(store, ["@S1", "S3"])
    assert in_graph.ok is False
    assert in_graph.error_code == "evidence-source-in-use"
    assert in_graph.in_use_source_ids == ("S1",)
    assert store.load_evidence().catalog_sha256 == initial_sha  # type: ignore[union-attr]

    # (d) All-unknown no-op leaves catalog_sha256 unchanged.
    noop = prune_unused_evidence(store, ["S99"])
    assert noop.ok is True
    assert noop.dropped_source_ids == ()
    assert noop.unknown_source_ids == ("S99",)
    assert noop.catalog_sha256 == initial_sha
    assert noop.re_review_required is False

    # (e) Clean pre-draft prune drops S3, reports S99 unknown, re_review_required=False.
    pruned_pre = prune_unused_evidence(store, ["S3", "S99"])
    assert pruned_pre.ok is True
    assert pruned_pre.dropped_source_ids == ("S3",)
    assert pruned_pre.unknown_source_ids == ("S99",)
    assert pruned_pre.remaining_source_ids == ("S1", "S2")
    assert pruned_pre.remaining_source_count == 2
    assert pruned_pre.re_review_required is False
    assert pruned_pre.catalog_sha256 != initial_sha

    # (f) Save manuscript citing S2 -> refuses S2, then saving manuscript citing only S1 allows pruning S2 with re_review_required=True.
    contract_sha = store.load_contract().content_sha256()  # type: ignore[union-attr]
    ev_sha = store.load_evidence().catalog_sha256  # type: ignore[union-attr]
    ms_citing_s2 = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=contract_sha,
        evidence_sha256=ev_sha,
        title="Bus Reliability Essay",
        sections=(parse_section_markdown("sec-1", "Introduction", "Evidence shows gains [@S2]."),),
    )
    store.save_manuscript(ms_citing_s2)

    in_ms = prune_unused_evidence(store, ["S2"])
    assert in_ms.ok is False
    assert in_ms.error_code == "evidence-source-in-use"
    assert in_ms.in_use_source_ids == ("S2",)

    ms_citing_s1 = ManuscriptIR(
        sequence_id=seq_id,
        revision=2,
        contract_sha256=contract_sha,
        evidence_sha256=ev_sha,
        title="Bus Reliability Essay",
        sections=(parse_section_markdown("sec-1", "Introduction", "Evidence shows gains [@S1]."),),
    )
    store.save_manuscript(ms_citing_s1)

    pruned_post = prune_unused_evidence(store, ["S2"])
    assert pruned_post.ok is True
    assert pruned_post.dropped_source_ids == ("S2",)
    assert pruned_post.remaining_source_ids == ("S1",)
    assert pruned_post.re_review_required is True


# ---------------------------------------------------------------------------
# 5. engine/research_ops.py: audit_claim_graph
# ---------------------------------------------------------------------------


def test_audit_claim_graph_checks_stored_or_supplied_graph_with_source_texts_and_disagreements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    seq_id = "AUD9001-1"
    sequence_dir("AUD9001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(), actor="student")

    # Missing graph raises ValueError.
    with pytest.raises(ValueError, match="No argument plan is saved yet"):
        audit_claim_graph(store)

    loc1 = _write_text_source(
        ws,
        "AUD9001",
        "s1.txt",
        "Congestion pricing increased peak bus speeds by 20 percent in Stockholm.\n",
    )
    loc2 = _write_text_source(
        ws,
        "AUD9001",
        "s2.txt",
        "Congestion pricing showed no statistically significant gain in outer bus corridors.\n",
    )

    save_verified_evidence(
        store,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Stockholm Pricing Gains",
                    authors=("Smith, A.",),
                    year="2023",
                    locator=loc1,
                    file_sha256="",
                    key_findings=("Congestion pricing increased peak bus speeds by 20 percent.",),
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Outer Corridor Limits",
                    authors=("Jones, B.",),
                    year="2024",
                    locator=loc2,
                    file_sha256="",
                    key_findings=("No statistically significant gain in outer bus corridors.",),
                ),
            )
        ),
        providers=_make_fake_providers(),
    )

    graph = ClaimGraph(
        thesis_or_purpose="Congestion pricing improves central bus speeds with mixed outer effects.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Central corridors improved while outer corridors saw limited gains.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        quote_or_fact='"totally fabricated quote that never appears in s1"',
                    ),
                    EvidenceSpanRef(source_id="S2"),
                ),
            ),
        ),
    )

    # Audit explicit graph before saving.
    explicit_audit = audit_claim_graph(store, graph)
    assert explicit_audit.graph == graph
    assert any(
        "quote" in w.code.lower() or "quote" in w.message.lower()
        for w in explicit_audit.evidence_warnings
    )
    assert len(explicit_audit.all_warnings) == (
        len(explicit_audit.lint_warnings) + len(explicit_audit.evidence_warnings)
    )

    # Save graph and audit with graph=None.
    store.save_claim_graph(graph, actor="assistant")
    stored_audit = audit_claim_graph(store)
    assert stored_audit.graph == graph
    assert stored_audit.evidence_warnings == explicit_audit.evidence_warnings
    assert stored_audit.source_disagreements == explicit_audit.source_disagreements


# ---------------------------------------------------------------------------
# 6. engine/research_ops.py: run_snowball_for_sequence & handle_research single port
# ---------------------------------------------------------------------------


def test_run_snowball_for_sequence_resolves_doi_and_title_seeds_exclusions_and_idle_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    seq_id = "SNW9001-1"
    sequence_dir("SNW9001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(), actor="student")

    # (a) Empty evidence + no direct seeds -> idle with zero provider calls.
    calls: dict[str, list[dict[str, Any]]] = {}
    providers = _make_fake_providers(calls=calls)
    idle_empty = run_snowball_for_sequence(store, providers=providers)
    assert idle_empty.idle is True
    assert idle_empty.data["mode"] == "idle"
    assert idle_empty.data["untrusted"] is True
    assert idle_empty.data["untrusted_notice"] == UNTRUSTED_FENCE
    assert "openalex_snowball" not in calls

    # Seed evidence (one with DOI, one DOI-less title) + claim graph + download_state.
    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="DOI Transit Paper",
                    authors=("Smith, A.",),
                    year="2023",
                    doi="10.1000/doi-seed",
                    locator="uploads/SNW9001/s1.txt",
                    file_sha256="1" * 64,
                ),
                EvidenceRecord(
                    source_id="S2",
                    title="Classic Transit Book Without DOI",
                    authors=("Vickrey, W.",),
                    year="1969",
                    doi="",
                    locator="uploads/SNW9001/s2.txt",
                    file_sha256="2" * 64,
                ),
            )
        ),
        actor="assistant",
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Fare and road pricing stabilize bus headways.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Peak congestion pricing improves bus reliability.",
                    rhetorical_move="argument",
                    evidence_refs=(EvidenceSpanRef(source_id="S1"),),
                ),
            ),
        ),
        actor="assistant",
    )
    dl_state = empty_download_state()
    dl_state["papers"].append(
        {
            "url": "https://example.org/already.pdf",
            "path": "uploads/SNW9001/already.pdf",
            "bucket": "paper",
            "doi": "10.1000/already-dl",
            "title": "Already Downloaded Paper",
        }
    )
    save_download_state(seq_id, dl_state)

    # (b) Explicit invalid seed_dois -> idle, NEVER falls back to saved evidence!
    idle_invalid = run_snowball_for_sequence(
        store,
        seed_dois=["not-a-valid-doi"],
        providers=providers,
    )
    assert idle_invalid.idle is True
    assert "openalex_snowball" not in calls

    # (c) Auto-resolved DOI + title seeds with exclusions and RelevanceContext.
    res = run_snowball_for_sequence(store, max_prior=5, max_later=6, providers=providers)
    assert res.idle is False
    assert res.seed_dois == ("10.1000/doi-seed",)
    assert res.seed_titles == ({"title": "Classic Transit Book Without DOI", "year": "1969"},)
    assert res.data["untrusted"] is True
    assert res.data["untrusted_notice"] == UNTRUSTED_FENCE

    assert len(calls["openalex_snowball"]) == 1
    sb_call = calls["openalex_snowball"][0]
    assert sb_call["max_prior"] == 5
    assert sb_call["max_later"] == 6
    assert sb_call["seed_dois"] == ["10.1000/doi-seed"]
    assert sb_call["seed_titles"] == [{"title": "Classic Transit Book Without DOI", "year": "1969"}]
    assert "10.1000/doi-seed" in sb_call["exclude_dois"]
    assert "10.1000/already-dl" in sb_call["exclude_dois"]
    assert "Already Downloaded Paper" in sb_call["exclude_titles"]
    assert "Classic Transit Book Without DOI" in sb_call["exclude_titles"]
    rel_ctx = sb_call["relevance_context"]
    assert isinstance(rel_ctx, RelevanceContext)
    assert rel_ctx.skip_off_topic is False


def test_handle_research_uses_single_providers_port_without_signature_probing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    seq_id = "PRT9001-1"
    sequence_dir("PRT9001", 1).mkdir(parents=True, exist_ok=True)
    SequenceStore(seq_id).save_contract(_sample_contract(), actor="student")
    locator = _write_text_source(
        ws,
        "PRT9001",
        "smith-2023.txt",
        "Urban congestion pricing improves peak bus reliability across central corridors.\n",
    )

    # Observable public interface: handle_research accepts only the single typed `providers`
    # port and rejects legacy raw per-callable DI keyword arguments.
    sig_params = set(inspect.signature(tool_research.handle_research).parameters)
    assert sig_params == {"args", "client_capabilities", "providers"}
    with pytest.raises(TypeError):
        tool_research.handle_research(  # type: ignore[call-arg]
            {"action": "search", "essay_id": seq_id, "query": "congestion pricing"},
            essay_dig_fn=lambda **_kw: {"ok": True},
        )

    calls: dict[str, list[dict[str, Any]]] = {}
    fake_providers = _make_fake_providers(calls=calls)

    for action, extra in (
        ("search", {"query": "congestion pricing"}),
        ("download_remaining", {}),
        ("summarize", {}),
        ("critical_review", {}),
        ("snowball", {"seed_dois": ["10.1000/seed-1"]}),
        (
            "save_evidence",
            {
                "records": [
                    {
                        "source_id": "S1",
                        "title": "Urban Congestion Pricing",
                        "authors": ["Smith, J."],
                        "year": "2023",
                        "doi": "10.1000/smith.2023",
                        "locator": locator,
                    }
                ]
            },
        ),
    ):
        res = tool_research.handle_research(
            {"action": action, "essay_id": seq_id, **extra},
            providers=fake_providers,
        )
        assert res.is_error is False, (action, res)

    assert "essay_dig" in calls
    assert "essay_download_leftovers" in calls
    assert "essay_research_summary" in calls
    assert "essay_research_full" in calls
    assert "openalex_snowball" in calls
    assert "check_two_registry_existence" in calls
    # Observable behavior: backfill_abstracts is forwarded directly without signature probing.
    assert calls["essay_dig"][0]["backfill_abstracts"] is True


def test_check_sequence_pdfs_and_open_sequence_source_route_through_research_ops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    seq_id = "OPN9001-1"
    sequence_dir("OPN9001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(), actor="student")

    locator = _write_text_source(
        ws,
        "OPN9001",
        "trial-2024.txt",
        "Randomised controlled trial of bus headway reliability across 300 urban routes.\n",
    )
    save_verified_evidence(
        store,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Bus Headway Reliability Trial",
                    authors=("Smith, A.",),
                    year="2024",
                    locator=locator,
                    file_sha256="",
                ),
            )
        ),
        providers=_make_fake_providers(),
    )

    checked = check_sequence_pdfs(store)
    assert checked.phase is not None
    assert isinstance(checked.status.get("summary"), str)

    opened = open_sequence_source(store, locator, offset=0, max_chars=2000)
    assert opened.phase is not None
    assert "bus headway reliability" in str(opened.data["text"]).lower()
    assert isinstance(opened.data["study_quality"], dict)

    # Missing file and path traversal must still raise cleanly through research_ops.
    with pytest.raises(ValueError):
        open_sequence_source(store, "uploads/OPN9001/missing.txt")
    with pytest.raises(ValueError):
        open_sequence_source(store, "../outside.txt")


def test_open_sequence_source_resolves_source_id_and_doi_with_path_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = setup_workspace(tmp_path, monkeypatch)
    seq_id = "OPN9002-1"
    sequence_dir("OPN9002", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(_sample_contract(), actor="student")

    pdf_rel = "uploads/OPN9002/bus-study-2024.pdf"
    write_standard_pdf(
        ws,
        pdf_rel,
        [
            [
                "Bus Headway Reliability Trial",
                "Randomised controlled trial across 300 urban bus corridors.",
            ]
        ],
    )
    doi_dl = "10.1007/bus-dl-only-2024"
    dl_state = empty_download_state()
    dl_state["papers"].append(
        {
            "url": "https://example.org/bus-study-2024.pdf",
            "path": pdf_rel,
            "bucket": "paper",
            "doi": doi_dl,
            "title": "Bus Headway Reliability Trial",
        }
    )
    save_download_state(seq_id, dl_state)

    # (a) Resolves raw DOI and https://doi.org/... URL from download-run.json BEFORE save_evidence.
    for doi_query in (doi_dl, f"https://doi.org/{doi_dl.upper()}"):
        opened_dl = open_sequence_source(store, doi_query, offset=0, max_chars=2000)
        assert opened_dl.data["locator"] == pdf_rel
        assert "randomised controlled trial" in str(opened_dl.data["text"]).lower()
        assert isinstance(opened_dl.data["study_quality"], dict)

    # (b) After save_evidence, resolves saved source_id (exact & lowercase) and saved-evidence DOI.
    doi_saved = "10.1007/bus-saved-2024"
    save_verified_evidence(
        store,
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Bus Headway Reliability Trial",
                    authors=("Smith, A.",),
                    year="2024",
                    doi=doi_saved,
                    locator=pdf_rel,
                    file_sha256="",
                ),
            )
        ),
        providers=_make_fake_providers(),
    )
    for query in ("S1", "s1", doi_saved, f"https://doi.org/{doi_saved.upper()}"):
        opened = open_sequence_source(store, query, offset=0, max_chars=2000)
        assert opened.data["locator"] == pdf_rel
        assert "randomised controlled trial" in str(opened.data["text"]).lower()
        assert isinstance(opened.data["study_quality"], dict)

    # (c) MCP open_source accepts S1 cleanly and mentions source ID / DOI when locator is missing.
    mcp_ok = tool_research.handle_research(
        {"action": "open_source", "essay_id": seq_id, "locator": "S1"},
        providers=_make_fake_providers(),
    )
    assert mcp_ok.is_error is False
    for alias_payload in (
        {"source_path": pdf_rel},
        {"locator": "   ", "source_path": pdf_rel},
        {"doi": doi_saved},
        {"source_id": "S1"},
        {"locator": None, "source_id": "S1"},
    ):
        alias_res = tool_research.handle_research(
            {"action": "open_source", "essay_id": seq_id, **alias_payload},
            providers=_make_fake_providers(),
        )
        assert alias_res.is_error is False, alias_payload
        assert alias_res.structured_content is not None
        assert alias_res.structured_content["data"]["locator"] == pdf_rel
    for bad_locator in (123, True, ["S1"]):
        with pytest.raises(ValueError, match=r"saved source ID.*DOI"):
            tool_research.handle_research(
                {
                    "action": "open_source",
                    "essay_id": seq_id,
                    "locator": bad_locator,
                    "source_path": pdf_rel,
                },
                providers=_make_fake_providers(),
            )
    with pytest.raises(ValueError, match=r"saved source ID.*DOI"):
        tool_research.handle_research(
            {"action": "open_source", "essay_id": seq_id},
            providers=_make_fake_providers(),
        )
    with pytest.raises(ValueError, match=r"saved source ID.*DOI"):
        tool_research.handle_research(
            {"action": "open_source", "essay_id": seq_id, "locator": "  ", "doi": ""},
            providers=_make_fake_providers(),
        )

    # (d) Security boundaries: traversal, symlink, and tampered download-run.json path are refused.
    with pytest.raises(ValueError):
        open_sequence_source(store, "../outside.pdf")

    outside = tmp_path / "outside-secret.txt"
    outside.write_text("secret", encoding="utf-8")
    link_path = ws / "uploads" / "OPN9002" / "escape-link.txt"
    link_path.symlink_to(outside)
    with pytest.raises(ValueError):
        open_sequence_source(store, "uploads/OPN9002/escape-link.txt")

    tampered = empty_download_state()
    tampered["papers"].append(
        {
            "url": "https://example.org/tampered.pdf",
            "path": "../outside-secret.txt",
            "bucket": "paper",
            "doi": "10.1007/tampered-2024",
        }
    )
    save_download_state(seq_id, tampered)
    with pytest.raises(ValueError):
        open_sequence_source(store, "10.1007/tampered-2024")
