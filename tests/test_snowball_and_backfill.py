"""Tests for smarter 1-hop OpenAlex snowballing and bounded abstract backfill."""

from __future__ import annotations

import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from helpers import json_url_response, store_confirmed_question

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.domain.source_relevance import (
    RelevanceContext,
    canonical_doi,
    normalized_title_key,
    rank_snowball_candidates,
    summarize_candidates_for_host,
)
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research import abstract_backfill, resolvers, safe_url, snowball
from essay_writer.research import downloads as downloads_mod
from essay_writer.research import search as search_mod
from essay_writer.research.download_state import empty_download_state, save_download_state
from essay_writer.research.search import essay_dig
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _make_contract(question: str = "Evaluate urban transit fare policy.") -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question=question,
        word_band=WordBand(target_words=1500, min_words=1350, max_words=1650),
        cover_spec=CoverSpec(required_fields=(), anonymous_marking=True),
        required_headings=("Introduction", "Discussion", "Conclusion"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical evaluation",
                weight_percent=100.0,
                top_band_description="Assesses commuter equity and subsidy elasticity.",
            ),
        ),
        gather_floor=1,
    )


def _seed_sequence(
    ws: Path,
    module: str = "SNW5010",
    *,
    question: str = "Evaluate urban transit fare policy.",
) -> tuple[str, SequenceStore]:
    seq_id = f"{module}-1"
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(_make_contract(question), actor="student")
    return seq_id, store


def _inverted_index_from_text(text: str) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for pos, word in enumerate(text.split()):
        index.setdefault(word, []).append(pos)
    return index


# ---------------------------------------------------------------------------
# 1. Pure domain/source_relevance.py public helpers
# ---------------------------------------------------------------------------


def test_rank_snowball_candidates_orders_by_band_cocite_score_citations_and_keeps_off_topic() -> (
    None
):
    ctx = RelevanceContext(
        question="Does urban congestion pricing improve bus reliability?",
        rubric_criteria=("Assesses commuter equity and headway variance.",),
        skip_off_topic=True,
    )
    candidates = [
        {
            "title": "Off-Topic Seminal Classic",
            "abstract": "Foundational macroeconomic equilibrium in agricultural trade.",
            "cited_by_count": 4000,
            "co_citation_count": 3,
        },
        {
            "title": "Urban Congestion Pricing and Bus Reliability: Single-Seed Study",
            "abstract": "Urban congestion pricing improves bus reliability and commuter equity.",
            "cited_by_count": 450,
            "co_citation_count": 1,
        },
        {
            "title": "Urban Congestion Pricing and Bus Reliability: Co-Cited Classic",
            "abstract": "Urban congestion pricing improves bus reliability and commuter equity.",
            "cited_by_count": 120,
            "co_citation_count": 3,
        },
        {
            "title": "Off-Topic Minor Paper",
            "abstract": "Unrelated astronomical spectroscopy observations.",
            "cited_by_count": 5,
            "co_citation_count": 1,
        },
    ]

    ranked = rank_snowball_candidates(candidates, ctx)
    assert len(ranked) == 4  # off_topic classics remain visible even if ctx.skip_off_topic=True
    titles = [cand["title"] for cand, _verdict in ranked]
    assert titles[0] == "Urban Congestion Pricing and Bus Reliability: Co-Cited Classic"
    assert titles[1] == "Urban Congestion Pricing and Bus Reliability: Single-Seed Study"
    assert titles[2] == "Off-Topic Seminal Classic"
    assert titles[3] == "Off-Topic Minor Paper"
    assert ranked[0][1].band == "strong"
    assert ranked[2][1].band == "off_topic"

    # Public canonicalization helpers match normalized forms cleanly.
    assert canonical_doi("https://dx.doi.org/10.1000/Example.1") == "10.1000/example.1"
    assert normalized_title_key("Behavioural <jats:italic>Organisations</jats:italic>!") == (
        normalized_title_key("Behavioral Organization")
    )

    # summarize_candidates_for_host key set remains strictly locked.
    summary = summarize_candidates_for_host(candidates[:2], ctx)
    assert len(summary) == 1
    assert set(summary[0].keys()) == {
        "title",
        "year",
        "venue",
        "doi",
        "cited_by_count",
        "primary_topic",
        "relevance_band",
        "matched_terms",
        "has_open_pdf",
        "abstract_snippet",
    }


# ---------------------------------------------------------------------------
# 2. Smarter 1-Hop OpenAlex Snowballing (research/resolvers.py)
# ---------------------------------------------------------------------------


def test_openalex_snowball_3seed_cocitation_fairness_per_page_and_7_request_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    # Seeds 1 & 2 share 26 co-cited works (including W999 at ref index 35, beyond old 20-ref cap!).
    # Seed 3 has unique works W3001..W3010 (zero overlap with seeds 1 & 2).
    # Slot reservation must still give Seed 3 its earliest unique work (W3001) inside the 25-ID batch!
    shared_25 = [f"https://openalex.org/W{1000 + i}" for i in range(25)]
    seed1_refs = [
        *shared_25,
        *[f"https://openalex.org/W{2000 + i}" for i in range(10)],
        "https://openalex.org/W999",  # index 35 -> co-cited by all 3 seeds!
    ]
    seed2_refs = [
        *shared_25,
        *[f"https://openalex.org/W{2100 + i}" for i in range(10)],
        "https://openalex.org/W999",  # index 35 -> co-cited by all 3 seeds!
    ]
    seed3_refs = [
        "https://openalex.org/W3001",  # earliest ref unique to seed 3
        *[f"https://openalex.org/W{3002 + i}" for i in range(34)],
        "https://openalex.org/W999",  # index 35 -> co-cited by all 3 seeds!
    ]

    recorded_queries: list[tuple[str, dict[str, list[str]], frozenset[str] | None]] = []
    forward_filters_seen: list[str] = []
    batch_ids_seen: list[str] = []
    batch_per_page_seen: int | None = None
    batch_select_seen: str = ""

    long_abstract = (
        "Introduction to <jats:p>urban transit</jats:p>\u202e\x00 policy. "
        + ("General background commentary on municipal governance. " * 6)
        + "A randomised controlled trial (n = 840) proved fare subsidies improve bus reliability."
    )
    assert len(long_abstract) > 350

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        parsed = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed.query)
        recorded_queries.append((parsed.path, qs, kwargs.get("allowed_hosts")))

        if parsed.path.endswith("/10.1000/s1"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W1",
                    "doi": "https://doi.org/10.1000/s1",
                    "title": "Seed One",
                    "publication_year": 2021,
                    "cited_by_count": 300,
                    "referenced_works": seed1_refs,
                    "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W1",
                    "is_retracted": False,
                },
            )
        if parsed.path.endswith("/10.1000/s2"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W2",
                    "doi": "https://doi.org/10.1000/s2",
                    "title": "Seed Two",
                    "publication_year": 2022,
                    "cited_by_count": 200,
                    "referenced_works": seed2_refs,
                    "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W2",
                    "is_retracted": False,
                },
            )
        if parsed.path.endswith("/10.1000/s3"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W3",
                    "doi": "https://doi.org/10.1000/s3",
                    "title": "Seed Three",
                    "publication_year": 2023,
                    "cited_by_count": 100,
                    "referenced_works": seed3_refs,
                    "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W3",
                    "is_retracted": False,
                },
            )

        filt = (qs.get("filter") or [""])[0]
        if filt.startswith("openalex:"):
            nonlocal batch_ids_seen, batch_per_page_seen, batch_select_seen
            batch_ids_seen = filt.removeprefix("openalex:").split("|")
            batch_per_page_seen = int((qs.get("per-page") or ["0"])[0])
            batch_select_seen = (qs.get("select") or [""])[0]
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W999",
                            "doi": "https://doi.org/10.1000/cocited-classic",
                            "title": "Foundational Fare Policy Analysis",
                            "publication_year": 1998,
                            "cited_by_count": 220,
                            "primary_topic": {
                                "display_name": "<jats:i>Urban Transit Economics</jats:i>\x00"
                            },
                            "abstract_inverted_index": _inverted_index_from_text(long_abstract),
                            "is_retracted": False,
                        },
                        {
                            "id": "https://openalex.org/W3001",
                            "doi": "https://doi.org/10.1000/seed3-unique",
                            "title": "Seed Three Unique Transit Classic",
                            "publication_year": 2005,
                            "cited_by_count": 500,
                            "primary_topic": {"display_name": "Public Transport Policy"},
                            "abstract_inverted_index": _inverted_index_from_text(
                                "Urban transit fare subsidies raise off-peak commuter bus ridership."
                            ),
                            "is_retracted": False,
                        },
                        {
                            "id": "https://openalex.org/W1000",
                            "doi": "https://doi.org/10.1000/excluded-saved",
                            "title": "Already Saved Paper",
                            "publication_year": 2010,
                            "cited_by_count": 900,
                            "primary_topic": {"display_name": "Urban Transit"},
                            "is_retracted": False,
                        },
                        {
                            "id": "https://openalex.org/W1001",
                            "doi": "https://doi.org/10.1000/unrelated-classic",
                            "title": "Deep Sea Thermal Vents",
                            "publication_year": 1995,
                            "cited_by_count": 1500,
                            "primary_topic": {"display_name": "Marine Biology"},
                            "is_retracted": False,
                        },
                    ]
                },
            )
        if filt.startswith("cites:"):
            forward_filters_seen.append(filt)
            if filt == "cites:W3":
                return json_url_response(
                    url,
                    {
                        "results": [
                            {
                                "id": "https://openalex.org/W9003",
                                "doi": "https://doi.org/10.1000/seed3-forward",
                                "title": "2025 Transit Fare Subsidy Response",
                                "publication_year": 2025,
                                "cited_by_count": 18,
                                "primary_topic": {"display_name": "Urban Transit"},
                                "abstract_inverted_index": _inverted_index_from_text(
                                    "Recent evaluation of urban transit fare policy."
                                ),
                                "is_retracted": False,
                            },
                            {
                                "id": "https://openalex.org/W9004",
                                "doi": None,
                                "title": "Already Downloaded Forward Title",
                                "publication_year": 2025,
                                "cited_by_count": 99,
                                "is_retracted": False,
                            },
                        ]
                    },
                )
            return json_url_response(url, {"results": []})
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    ctx = RelevanceContext(
        question="Evaluate urban transit fare policy and bus reliability.",
        skip_off_topic=True,
    )
    res = snowball.openalex_snowball(
        ["10.1000/s1", "10.1000/s2", "10.1000/s3"],
        max_prior=8,
        max_later=8,
        relevance_context=ctx,
        exclude_dois=["https://doi.org/10.1000/EXCLUDED-SAVED"],
        exclude_titles=["Already Downloaded Forward Title!"],
    )

    # 3 seeds + 1 backward batch + 3 forwards = 7 requests!
    assert res["requests_made"] == 7
    assert forward_filters_seen == ["cites:W1", "cites:W2", "cites:W3"]
    assert all(hosts == frozenset({"api.openalex.org"}) for _p, _q, hosts in recorded_queries)

    # Batch size == 25, per-page == len(batch_ids), primary_topic selected, W999 & W3001 included!
    assert len(batch_ids_seen) == 25
    assert batch_per_page_seen == len(batch_ids_seen) == 25
    assert "primary_topic" in batch_select_seen.split(",")
    assert "W999" in batch_ids_seen
    assert "W3001" in batch_ids_seen

    prior = res["prior_classics"]
    # Excluded DOI (10.1000/excluded-saved) must be filtered out; off-topic classic stays visible.
    assert [p["doi"] for p in prior] == [
        "10.1000/cocited-classic",
        "10.1000/seed3-unique",
        "10.1000/unrelated-classic",
    ]
    top = prior[0]
    assert top["co_citation_count"] == 3
    assert top["primary_topic"] == "Urban Transit Economics"
    assert len(top["abstract_snippet"]) <= 250
    assert "<jats:" not in top["abstract_snippet"]
    assert "\u202e" not in top["abstract_snippet"]
    assert "\x00" not in top["abstract_snippet"]
    # Full abstract (past char 250) was still used for study_quality & relevance!
    assert top["study_quality"]["study_type"] == "rct"
    assert top["study_quality"]["sample_size"] == 840
    assert top["relevance_band"] == "strong"
    assert isinstance(top["matched_terms"], list)
    assert "reliability" in top["matched_terms"]
    for item in (*prior, *res["later_responses"]):
        for key in item:
            assert "score" not in key.lower()

    assert prior[1]["co_citation_count"] == 1
    assert prior[2]["relevance_band"] == "off_topic"

    # Forward responses reached Seed 3, excluded title was dropped, co_citation_count == 0!
    later = res["later_responses"]
    assert [p["doi"] for p in later] == ["10.1000/seed3-forward"]
    assert later[0]["co_citation_count"] == 0
    assert later[0]["relevance_band"] in {"strong", "partial"}


def test_openalex_snowball_pinned_title_seed_fallback_and_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    # Unpinned openalex_lookup must NEVER be called!
    monkeypatch.setattr(
        resolvers,
        "openalex_lookup",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("unpinned openalex_lookup called")),
    )

    seen_calls: list[tuple[str, frozenset[str] | None]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        seen_calls.append((url, kwargs.get("allowed_hosts")))
        parsed = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed.query)
        if "search" in qs:
            assert qs.get("per-page") == ["3"]
            assert "referenced_works" in (qs.get("select") or [""])[0]
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W555",
                            "doi": None,
                            "title": "The Economics of Urban Bus Subsidies",
                            "publication_year": 1992,
                            "cited_by_count": 400,
                            "referenced_works": ["https://openalex.org/W501"],
                            "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W555",
                            "is_retracted": False,
                        },
                        {
                            "id": "https://openalex.org/W556",
                            "doi": None,
                            "title": "The Economics of Urban Bus Subsidies",
                            "publication_year": 2019,
                            "cited_by_count": 900,
                            "referenced_works": ["https://openalex.org/W502"],
                            "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W556",
                            "is_retracted": False,
                        },
                    ]
                },
            )
        filt = (qs.get("filter") or [""])[0]
        if filt == "openalex:W501":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W501",
                            "doi": "https://doi.org/10.1000/vickrey-1969",
                            "title": "Congestion Theory and Transport Investment",
                            "publication_year": 1969,
                            "cited_by_count": 3200,
                            "is_retracted": False,
                        }
                    ]
                },
            )
        if filt == "cites:W555":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W777",
                            "doi": "https://doi.org/10.1000/modern-followup",
                            "title": "Modern Bus Subsidy Follow-Up",
                            "publication_year": 2024,
                            "cited_by_count": 40,
                            "is_retracted": False,
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    res = snowball.openalex_snowball(
        [],
        seed_titles=[{"title": "The Economics of Urban Bus Subsidies", "year": "1992"}],
    )
    # 1 title seed lookup + 1 backward batch + 1 forward lookup = 3 requests, all pinned to OpenAlex!
    assert res["requests_made"] == 3
    assert all(hosts == frozenset({"api.openalex.org"}) for _u, hosts in seen_calls)
    assert len(res["seeds"]) == 1
    assert res["seeds"][0]["openalex_id"] == "W555"
    assert res["seeds"][0]["year"] == 1992
    assert [p["doi"] for p in res["prior_classics"]] == ["10.1000/vickrey-1969"]
    assert [p["doi"] for p in res["later_responses"]] == ["10.1000/modern-followup"]


# ---------------------------------------------------------------------------
# 3. Bounded Abstract Backfill (research/resolvers.py)
# ---------------------------------------------------------------------------


def test_backfill_missing_abstracts_skips_off_and_fixture_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        calls.append(str(args))
        raise AssertionError("network must not be called")

    monkeypatch.setattr(safe_url, "open_url", _forbid)

    hits = [{"title": "Classic Paper", "doi": "10.1000/classic-1", "cited_by_count": 500}]
    for mode in ("off", "fixture"):
        monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)
        assert abstract_backfill.backfill_missing_abstracts(hits) == 0
        assert "abstract" not in hits[0]
        assert calls == []


def test_backfill_missing_abstracts_crossref_s2_tldr_cap_and_429_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-token-9999")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "private-user@example.org")
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    # 1. Crossref Stage 1 cleans JATS/bidi/secrets + S2 Stage 2 abstract & tldr fallback + skips non-empty
    hits: list[dict[str, Any]] = [
        {
            "title": "Already Has Abstract",
            "doi": "10.1000/already-present",
            "cited_by_count": 9000,
            "abstract": "Existing abstract text.",
        },
        {
            "title": "No DOI Paper",
            "cited_by_count": 8000,
        },
        {
            "title": "Crossref Classic",
            "doi": "10.1000/crossref-classic",
            "cited_by_count": 1000,
        },
        {
            "title": "S2 Abstract Classic",
            "doi": "10.1000/s2-abstract",
            "cited_by_count": 800,
        },
        {
            "title": "S2 TLDR Classic",
            "doi": "10.1000/s2-tldr",
            "cited_by_count": 600,
        },
        {
            "title": "Lower Priority Paper Over Cap",
            "doi": "10.1000/over-cap",
            "cited_by_count": 100,
        },
    ]

    seen_hosts: list[tuple[str, frozenset[str] | None]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        seen_hosts.append((url, kwargs.get("allowed_hosts")))
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            if "crossref-classic" in url:
                return json_url_response(
                    url,
                    {
                        "message": {
                            "abstract": (
                                "<jats:p>Fare subsidies\u202e\x00 raised ridership. "
                                "Leak oa-secret-token-9999 private-user@example.org.</jats:p>"
                            )
                        }
                    },
                )
            # No Crossref abstract for S2 classics
            return json_url_response(url, {"message": {"DOI": "10.1000/no-abs"}})
        if host == "api.semanticscholar.org":
            if "s2-abstract" in url:
                return json_url_response(
                    url, {"abstract": "Semantic Scholar full abstract for classic."}
                )
            if "s2-tldr" in url:
                return json_url_response(
                    url,
                    {"abstract": None, "tldr": {"text": "Concise TLDR summary of the classic."}},
                )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    # Budget = 5: Crossref(1) + Crossref(2)+S2(3) + Crossref(4)+S2(5) = 5 total! Over-cap untouched!
    filled = abstract_backfill.backfill_missing_abstracts(hits, max_lookups=5)
    assert filled == 3
    assert len(seen_hosts) == 5
    for url, hosts in seen_hosts:
        if urllib.parse.urlsplit(url).hostname == "api.crossref.org":
            assert hosts == frozenset({"api.crossref.org"})
        else:
            assert hosts == frozenset({"api.semanticscholar.org"})

    assert hits[0]["abstract"] == "Existing abstract text."
    assert "abstract" not in hits[1]
    assert "Fare subsidies raised ridership." in hits[2]["abstract"]
    assert "<jats:" not in hits[2]["abstract"]
    assert "\u202e" not in hits[2]["abstract"]
    assert "\x00" not in hits[2]["abstract"]
    assert "oa-secret-token-9999" not in hits[2]["abstract"]
    assert "private-user@example.org" not in hits[2]["abstract"]
    assert hits[3]["abstract"] == "Semantic Scholar full abstract for classic."
    assert "abstract_source" not in hits[3]
    assert hits[4]["abstract"] == "Concise TLDR summary of the classic."
    assert hits[4]["abstract_source"] == "semantic_scholar_tldr"
    assert "abstract" not in hits[5]

    # 2. HTTP 429 immediately stops S2 for the rest of the batch (still runs Crossref within cap!)
    s2_hits: list[dict[str, Any]] = [
        {"title": "Paper 1", "doi": "10.1000/p1", "cited_by_count": 300},
        {"title": "Paper 2", "doi": "10.1000/p2", "cited_by_count": 200},
        {"title": "Paper 3", "doi": "10.1000/p3", "cited_by_count": 100},
    ]
    calls_429: list[str] = []

    def _fetch_429(url: str, allowed_hosts: frozenset[str]) -> Any:
        calls_429.append(url)
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            assert allowed_hosts == frozenset({"api.crossref.org"})
            if "p2" in url:
                return {"message": {"abstract": "<jats:p>Recovered from Crossref.</jats:p>"}}
            return {"message": {}}
        if host == "api.semanticscholar.org":
            assert allowed_hosts == frozenset({"api.semanticscholar.org"})
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)  # type: ignore[arg-type]
        raise AssertionError(url)

    filled_429 = abstract_backfill.backfill_missing_abstracts(
        s2_hits, max_lookups=5, fetch_json=_fetch_429
    )
    assert filled_429 == 1
    assert s2_hits[1]["abstract"] == "Recovered from Crossref."
    # S2 was called ONCE (for p1 -> 429) and NEVER called again for p3!
    s2_calls = [
        u for u in calls_429 if urllib.parse.urlsplit(u).hostname == "api.semanticscholar.org"
    ]
    assert len(s2_calls) == 1
    assert len(calls_429) == 4  # CR(p1), S2(p1->429), CR(p2->hit), CR(p3->miss; S2 skipped)


# ---------------------------------------------------------------------------
# 4. essay_dig PREVIEW-only backfill, digest match, SAVE idempotency
# ---------------------------------------------------------------------------


def test_essay_dig_backfill_runs_once_on_preview_and_preserves_confirm_digest(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seq = "SNW5020-1"
    sequence_dir("SNW5020", 1).mkdir(parents=True, exist_ok=True)
    store_confirmed_question(seq, "Does congestion pricing improve urban bus reliability?")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)
    monkeypatch.setattr(
        search_mod.setup_store,
        "consensus_status",
        lambda: {"switch": "off", "enabled": False, "key_present": False, "remind": ""},
    )

    monkeypatch.setattr(
        search_mod,
        "_get_json",
        lambda url, headers=None: {
            "results": [
                {
                    "title": "Road Pricing Evidence",  # intentionally vague without abstract
                    "publication_year": 1995,
                    "doi": "https://doi.org/10.1000/road-classic",
                    "cited_by_count": 700,
                    "is_retracted": False,
                    "authorships": [{"author": {"display_name": "Helen Adams"}}],
                    "open_access": {"oa_url": "https://example.org/road-classic.pdf"},
                    "best_oa_location": {"pdf_url": "https://example.org/road-classic.pdf"},
                }
            ],
            "meta": {},
        },
    )

    backfill_calls: list[str] = []

    def _fake_backfill_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        backfill_calls.append(url)
        assert kwargs.get("allowed_hosts") == frozenset({"api.crossref.org"})
        return json_url_response(
            url,
            {
                "message": {
                    "abstract": (
                        "<jats:p>Congestion pricing markedly improves urban bus reliability "
                        "by reducing peak corridor delays.</jats:p>"
                    )
                }
            },
        )

    monkeypatch.setattr(safe_url, "open_url", _fake_backfill_open_url)
    monkeypatch.setattr(
        downloads_mod,
        "run_downloads",
        lambda essay_id, candidates: {
            "ok": True,
            "papers": [
                {
                    "doi": candidates[0]["doi"],
                    "title": candidates[0]["title"],
                    "url": candidates[0]["url"],
                    "path": "uploads/SNW5020/road-classic.pdf",
                }
            ],
            "failures": [],
            "stopped": False,
            "next": "Saved PDF.",
        },
    )
    monkeypatch.setattr(search_mod, "run_downloads", downloads_mod.run_downloads)

    ctx = RelevanceContext(question="Does congestion pricing improve urban bus reliability?")

    # 1. Default backfill_abstracts=False makes ZERO Crossref/S2 calls!
    preview_default = essay_dig(
        seq,
        "congestion pricing",
        step="preview",
        relevance_context=ctx,
    )
    assert preview_default["ok"] is True
    assert backfill_calls == []

    # 2. backfill_abstracts=True runs ONCE on PREVIEW, populates candidate_summary, and SAVE matches digest!
    preview_bf = essay_dig(
        seq,
        "congestion pricing",
        step="preview",
        relevance_context=ctx,
        backfill_abstracts=True,
    )
    assert preview_bf["ok"] is True
    assert len(backfill_calls) == 1
    summary = preview_bf["candidate_summary"]
    assert len(summary) == 1
    assert "bus reliability" in summary[0]["abstract_snippet"]
    assert summary[0]["relevance_band"] == "strong"

    # SAVE must NOT re-fetch backfill and must match previewFingerprint cleanly!
    saved = essay_dig(
        seq,
        "congestion pricing",
        step="save",
        previewFingerprint=preview_bf["previewFingerprint"],
        relevance_context=ctx,
        backfill_abstracts=True,
    )
    assert saved["ok"] is True
    assert saved["wrote"] is True
    assert len(backfill_calls) == 1  # ZERO re-fetch on SAVE!
    assert len(saved["downloads"]["papers"]) == 1

    # Repeat SAVE is idempotent noop with ZERO extra calls!
    repeat = essay_dig(
        seq,
        "congestion pricing",
        step="save",
        previewFingerprint=preview_bf["previewFingerprint"],
        relevance_context=ctx,
        backfill_abstracts=True,
    )
    assert repeat["ok"] is True
    assert repeat.get("noop") is True
    assert len(backfill_calls) == 1


# ---------------------------------------------------------------------------
# 5. MCP tool_research.py wiring (_action_snowball & _action_search)
# ---------------------------------------------------------------------------


def test_mcp_snowball_passes_context_exclusions_title_seeds_and_untrusted_fence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    seq_id, store = _seed_sequence(ws, module="SNW5030")

    # Save a claim graph, one DOI-less evidence source, and one downloaded PDF in download_state.
    upload_dir = ws / "uploads" / "SNW5030"
    upload_dir.mkdir(parents=True)
    paper_file = upload_dir / "classic-book.txt"
    paper_file.write_text("Urban transit fare elasticity study.\n", encoding="utf-8")

    store.save_evidence(
        EvidenceCatalog(
            records=(
                EvidenceRecord(
                    source_id="S1",
                    title="Classic Transit Book Without DOI",
                    authors=("Vickrey, W.",),
                    year="1969",
                    doi="",
                    locator="uploads/SNW5030/classic-book.txt",
                    file_sha256="c" * 64,
                ),
            )
        ),
        actor="assistant",
    )
    store.save_claim_graph(
        ClaimGraph(
            thesis_or_purpose="Fare subsidies improve commuter bus reliability.",
            nodes=(
                ClaimNode(
                    claim_id="C1",
                    section_id="sec-1",
                    claim_text="Off-peak bus subsidies shift car commuters onto transit.",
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
            "url": "https://example.org/already-dl.pdf",
            "path": "uploads/SNW5030/already-dl.pdf",
            "bucket": "pdf",
            "doi": "10.1000/already-downloaded",
            "title": "Already Downloaded Paper",
        }
    )
    save_download_state(seq_id, dl_state)

    captured: list[dict[str, Any]] = []

    def _spy_snowball(
        seed_dois: Any,
        *,
        max_prior: int = 8,
        max_later: int = 8,
        seed_titles: Any = None,
        relevance_context: Any = None,
        exclude_dois: Any = (),
        exclude_titles: Any = (),
        provenance_out: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        captured.append(
            {
                "seed_dois": list(seed_dois),
                "seed_titles": list(seed_titles or []),
                "relevance_context": relevance_context,
                "exclude_dois": set(exclude_dois),
                "exclude_titles": set(exclude_titles),
            }
        )
        return {
            "mode": "live",
            "seed_dois": [],
            "seeds": [{"title": "Classic Transit Book Without DOI"}],
            "prior_classics": [],
            "later_responses": [],
            "requests_made": 2,
            "errors": [],
        }

    monkeypatch.setattr("essay_writer.mcp.server_vnext.openalex_snowball", _spy_snowball)

    res = dispatch_writer_tool(
        "essay_research",
        {"action": "snowball", "essay_id": seq_id, "source_ids": ["S1"]},
    )
    assert res.is_error is False, res
    assert res.structured_content is not None
    data = res.structured_content["data"]
    assert data["untrusted"] is True
    assert data["untrusted_notice"] == UNTRUSTED_FENCE

    assert len(captured) == 1
    call = captured[0]
    assert call["seed_dois"] == []
    assert call["seed_titles"] == [{"title": "Classic Transit Book Without DOI", "year": "1969"}]
    rel_ctx = call["relevance_context"]
    assert isinstance(rel_ctx, RelevanceContext)
    assert rel_ctx.skip_off_topic is False
    assert "Evaluate urban transit fare policy." in rel_ctx.question
    assert any("bus reliability" in c for c in rel_ctx.section_claims)
    assert "10.1000/already-downloaded" in call["exclude_dois"]
    assert any(
        "Already Downloaded Paper" in t or "already downloaded paper" in t
        for t in call["exclude_titles"]
    )
    assert any(
        "Classic Transit Book Without DOI" in t or "classic transit book without doi" in t
        for t in call["exclude_titles"]
    )

    # Minimal snowball provider stub must still pass and attach UNTRUSTED_FENCE!
    def _minimal_stub(
        seed_dois: Any,
        *,
        max_prior: int = 8,
        max_later: int = 8,
        **_extra: Any,
    ) -> dict[str, Any]:
        return {
            "mode": "live",
            "seed_dois": list(seed_dois),
            "seeds": [],
            "prior_classics": [],
            "later_responses": [],
            "requests_made": 0,
            "errors": [],
        }

    monkeypatch.setattr("essay_writer.mcp.server_vnext.openalex_snowball", _minimal_stub)
    res_stub = dispatch_writer_tool(
        "essay_research",
        {"action": "snowball", "essay_id": seq_id, "seed_dois": ["10.1000/seed-1"]},
    )
    assert res_stub.is_error is False, res_stub
    assert res_stub.structured_content is not None
    assert res_stub.structured_content["data"]["untrusted"] is True
    assert res_stub.structured_content["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    # Invalid direct seed_dois must still return idle/empty even with saved evidence.
    res_invalid = dispatch_writer_tool(
        "essay_research",
        {"action": "snowball", "essay_id": seq_id, "seed_dois": ["not-a-doi"]},
    )
    assert res_invalid.is_error is False
    assert res_invalid.structured_content is not None
    assert res_invalid.structured_content["data"]["mode"] == "idle"
    assert res_invalid.structured_content["data"]["requests_made"] == 0


def test_backfill_handles_errors_duplicate_dois_and_long_abstract_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    very_long = "word " * 6000  # 30,000 chars > MAX_ABSTRACT_CHARS (20,000)
    hits: list[dict[str, Any]] = [
        {"title": "Timeout Hit", "doi": "10.1000/timeout-hit", "cited_by_count": 400},
        {"title": "Shared Classic Copy 1", "doi": "10.1000/shared-classic", "cited_by_count": 300},
        {"title": "Shared Classic Copy 2", "doi": "10.1000/shared-classic", "cited_by_count": 200},
        {"title": "Bad JSON Hit", "doi": "10.1000/bad-json", "cited_by_count": 100},
    ]

    calls: list[str] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        calls.append(url)
        if "timeout-hit" in url:
            if urllib.parse.urlsplit(url).hostname == "api.crossref.org":
                raise TimeoutError("timed out")
            # S2 returns GaveUp(RATE_COPY) -> stops S2 for rest of batch!
            raise safe_url.GaveUp(safe_url.RATE_COPY)
        if "shared-classic" in url:
            return json_url_response(url, {"message": {"abstract": very_long}})
        if "bad-json" in url:
            return safe_url.Response(200, {}, b"not-valid-json{{{")
        raise AssertionError(url)

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    filled = abstract_backfill.backfill_missing_abstracts(hits, max_lookups=5)
    assert filled == 2  # Both duplicate-DOI copies populated from ONE Crossref fetch!
    assert "abstract" not in hits[0]
    assert len(hits[1]["abstract"]) <= abstract_backfill.MAX_ABSTRACT_CHARS
    assert hits[1]["abstract"] == hits[2]["abstract"]
    assert "abstract" not in hits[3]
    # Calls: CR(timeout), S2(timeout -> RATE_COPY stops S2), CR(shared-classic), CR(bad-json; S2 skipped)
    assert len(calls) == 4
    assert (
        sum(1 for u in calls if urllib.parse.urlsplit(u).hostname == "api.semanticscholar.org") == 1
    )


def test_mcp_search_wires_backfill_abstracts_default_true_and_override_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_id, _store = _seed_sequence(ws, module="SNW5040")

    captured: list[dict[str, Any]] = []

    def _spy_dig(**kwargs: Any) -> dict[str, Any]:
        captured.append(dict(kwargs))
        if kwargs.get("step") == "preview":
            return {"ok": True, "wrote": False, "previewFingerprint": "fp-bf-1"}
        return {"ok": True, "wrote": True, "stored": True, "next": "Saved search results."}

    monkeypatch.setattr("essay_writer.mcp.server_vnext.essay_dig", _spy_dig)

    res_default = dispatch_writer_tool(
        "essay_research",
        {"action": "search", "essay_id": seq_id, "query": "urban transit"},
    )
    assert res_default.is_error is False, res_default
    assert captured[0]["backfill_abstracts"] is True

    captured.clear()
    res_disabled = dispatch_writer_tool(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "urban transit",
            "backfill_abstracts": False,
        },
    )
    assert res_disabled.is_error is False, res_disabled
    assert captured[0]["backfill_abstracts"] is False


def test_backfill_missing_abstracts_wave_parallel_speedup_deadline_and_priority_safety(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    # 1. Wave 1 executes multiple Crossref lookups concurrently (barrier fails if sequential).
    hits: list[dict[str, Any]] = [
        {"title": f"Paper {i}", "doi": f"10.1000/wave-{i}", "cited_by_count": 500 - i * 50}
        for i in range(1, 6)
    ]
    wave1_barrier = threading.Barrier(2, timeout=1.5)
    calls: list[str] = []

    def _parallel_cr(url: str, allowed_hosts: frozenset[str]) -> dict[str, Any]:
        calls.append(url)
        host = urllib.parse.urlsplit(url).hostname
        assert host == "api.crossref.org"
        assert allowed_hosts == frozenset({"api.crossref.org"})
        if "wave-1" in url or "wave-2" in url:
            wave1_barrier.wait()
        for idx in range(1, 6):
            if f"wave-{idx}" in url:
                return {"message": {"abstract": f"Abstract for paper {idx}."}}
        raise AssertionError(url)

    filled = abstract_backfill.backfill_missing_abstracts(
        hits, max_lookups=5, fetch_json=_parallel_cr
    )
    assert filled == 5
    assert len(calls) == 5
    for idx in range(5):
        assert hits[idx]["abstract"] == f"Abstract for paper {idx + 1}."

    # 2. Priority non-starvation: max_lookups=4 with 2 CR-misses must spend lookups 3 & 4 on S2(d1), S2(d2), never touching d3!
    prio_hits: list[dict[str, Any]] = [
        {"title": "Top 1", "doi": "10.1000/prio-1", "cited_by_count": 900},
        {"title": "Top 2", "doi": "10.1000/prio-2", "cited_by_count": 700},
        {"title": "Lower 3", "doi": "10.1000/prio-3", "cited_by_count": 100},
    ]
    prio_calls: list[str] = []

    def _prio_fetch(url: str, allowed_hosts: frozenset[str]) -> dict[str, Any]:
        prio_calls.append(url)
        host = urllib.parse.urlsplit(url).hostname
        if "prio-3" in url:
            raise AssertionError("Lower-priority DOI must never starve higher-priority S2 fallback")
        if host == "api.crossref.org":
            return {"message": {}}
        if host == "api.semanticscholar.org":
            if "prio-1" in url:
                return {"abstract": "S2 abstract 1."}
            if "prio-2" in url:
                return {"abstract": "S2 abstract 2."}
        raise AssertionError(url)

    prio_filled = abstract_backfill.backfill_missing_abstracts(
        prio_hits, max_lookups=4, fetch_json=_prio_fetch
    )
    assert prio_filled == 2
    assert len(prio_calls) == 4
    assert prio_hits[0]["abstract"] == "S2 abstract 1."
    assert prio_hits[1]["abstract"] == "S2 abstract 2."
    assert "abstract" not in prio_hits[2]

    # 3. Wall-clock deadline_seconds caps slow waves cleanly and preserves already-fetched results.
    zero_hits = [{"title": "Skipped", "doi": "10.1000/zero-deadline", "cited_by_count": 100}]
    assert (
        abstract_backfill.backfill_missing_abstracts(
            zero_hits,
            max_lookups=5,
            deadline_seconds=0.0,
            fetch_json=lambda *_a: (_ for _ in ()).throw(AssertionError("must skip at 0 deadline")),
        )
        == 0
    )

    slow_hits: list[dict[str, Any]] = [
        {"title": f"Slow {i}", "doi": f"10.1000/slow-{i}", "cited_by_count": 500 - i * 50}
        for i in range(1, 6)
    ]
    slow_calls: list[str] = []

    def _slow_fetch(url: str, allowed_hosts: frozenset[str]) -> dict[str, Any]:
        slow_calls.append(url)
        time.sleep(0.12)
        for idx in range(1, 6):
            if f"slow-{idx}" in url:
                return {"message": {"abstract": f"Slow abstract {idx}."}}
        raise AssertionError(url)

    slow_filled = abstract_backfill.backfill_missing_abstracts(
        slow_hits,
        max_lookups=5,
        deadline_seconds=0.08,
        fetch_json=_slow_fetch,
    )
    # Wave 1 completes in parallel (>= 2 hits filled), then deadline stops Wave 2 before all 5 run.
    assert 2 <= slow_filled < 5
    assert len(slow_calls) == slow_filled
    for idx in range(slow_filled):
        assert slow_hits[idx]["abstract"] == f"Slow abstract {idx + 1}."
    assert "abstract" not in slow_hits[4]


def test_abstract_backfill_fetch_one_refuses_unpinned_urls() -> None:
    def _must_not_call(_url: str, _hosts: frozenset[str]) -> Any:
        raise AssertionError("unpinned URL must not invoke fetch_json")

    for bad_url in (
        "https://evil.example.invalid/works/10.1000/x",
        "https://api.crossref.org/other/10.1000/x",
        "https://api.crossref.org/works/..%2fsecret",
    ):
        payload, rate_limited = abstract_backfill._backfill_fetch_one(
            bad_url,
            allowed_hosts=frozenset({"api.crossref.org"}),
            path_prefix="/works/",
            registry_name="Crossref",
            extra_secrets=(),
            fetch_json=_must_not_call,
        )
        assert payload is None
        assert rate_limited is False


def test_abstract_backfill_scrub_before_truncate_and_doi_mismatch_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "bfSECRETtoken9999"
    tail_straddle = "x" * (abstract_backfill.MAX_ABSTRACT_CHARS + 250) + secret
    cleaned = abstract_backfill._clean_backfilled_abstract(
        tail_straddle,
        extra_secrets=(secret,),
    )
    assert "bfSECR" not in cleaned and secret not in cleaned
    assert len(cleaned) <= abstract_backfill.MAX_ABSTRACT_CHARS

    # Placeholder that only becomes apparent after scrubbing returns empty.
    assert (
        abstract_backfill._clean_backfilled_abstract(
            f"No abstract available. {secret}",
            extra_secrets=(secret,),
        )
        == ""
    )

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    hits: list[dict[str, Any]] = [
        {"title": "Mismatch Paper", "doi": "10.1000/Expected-One", "cited_by_count": 300},
        {"title": "Casefold Match", "doi": "10.1000/Match-Two", "cited_by_count": 200},
    ]
    s2_urls_seen: list[str] = []

    def _fake_fetch(url: str, _hosts: frozenset[str]) -> dict[str, Any]:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            if "expected-one" in url.casefold():
                return {
                    "message": {
                        "DOI": "https://doi.org/10.1000/WRONG-OTHER",
                        "abstract": "Wrong paper abstract from Crossref.",
                    }
                }
            return {
                "message": {
                    "DOI": "https://doi.org/10.1000/match-two",
                    "abstract": "Verified Crossref abstract.",
                }
            }
        s2_urls_seen.append(url)
        return {
            "externalIds": {"DOI": "10.1000/WRONG-S2"},
            "abstract": "Wrong paper abstract from S2.",
        }

    filled = abstract_backfill.backfill_missing_abstracts(
        hits, max_lookups=4, fetch_json=_fake_fetch
    )
    assert filled == 1
    assert "abstract" not in hits[0]
    assert hits[1]["abstract"] == "Verified Crossref abstract."
    assert len(s2_urls_seen) == 1
    assert "externalIds" in s2_urls_seen[0]
