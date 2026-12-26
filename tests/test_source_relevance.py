"""Unit and integration tests for source relevance filtering, candidate summaries, and passage extraction."""

from __future__ import annotations

import json
import time
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from helpers import open_sequence, store_confirmed_question

import essay_writer.mcp.server_vnext as server_vnext
import essay_writer.research.search as search_mod
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import missing_printed_pages
from essay_writer.domain.source_relevance import (
    PassageExtract,
    RelevanceContext,
    RelevanceVerdict,
    extract_best_passage,
    find_uncovered_terms,
    normalize_term,
    rank_and_filter_candidates,
    score_candidate_relevance,
    summarize_candidates_for_host,
    tokenize_academic_terms,
)
from essay_writer.engine import gates
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.prompt_loader import UNTRUSTED_FENCE
from essay_writer.research.downloads import (
    essay_download_leftovers,
    leftover_addresses,
)
from essay_writer.research.search import (
    _build_floor_card,
    _open_candidates,
    essay_dig,
    openalex_search,
)
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir, work_dir

# ---------------------------------------------------------------------------
# 1. Shared missing_printed_pages & gates._pages_in_printed delegation
# ---------------------------------------------------------------------------


def test_missing_printed_pages_arabic_roman_and_oversized_guards() -> None:
    printed = frozenset({"i", "ii", "iii", "10", "11", "12", "13"})
    assert missing_printed_pages("", printed) == []
    assert missing_printed_pages("10", printed) == []
    assert missing_printed_pages("10-12", printed) == []
    assert missing_printed_pages("10–14", printed) == ["14"]
    assert missing_printed_pages("i-iii", printed) == []
    assert missing_printed_pages("i-iv", printed) == ["iv"]
    # Oversized range guards: end - start > 50 and len > 9 fall back to checking endpoints only.
    assert missing_printed_pages("10-999", printed) == ["999"]
    assert missing_printed_pages("10-1234567890", printed) == ["1234567890"]
    # gates._pages_in_printed delegates identically.
    assert gates._pages_in_printed("10-14", printed) == ["14"]
    assert gates._pages_in_printed("i-iv", printed) == ["iv"]
    assert gates._pages_in_printed("10-999", printed) == ["999"]


# ---------------------------------------------------------------------------
# 2. Orthographic normalization, plural stripping, and non-conflation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("uk_form", "us_form"),
    [
        ("behaviour", "behavior"),
        ("behaviours", "behaviors"),
        ("colour", "color"),
        ("randomised", "randomized"),
        ("organisation", "organization"),
        ("organisations", "organizations"),
        ("analyse", "analyze"),
        ("analysed", "analyzed"),
        ("modelling", "modeling"),
        ("labelled", "labeled"),
        ("paediatric", "pediatric"),
        ("defence", "defense"),
        ("centre", "center"),
        ("programme", "program"),
        ("programmes", "programs"),
    ],
)
def test_normalize_term_uk_us_pairs(uk_form: str, us_form: str) -> None:
    assert normalize_term(uk_form) == normalize_term(us_form)


def test_normalize_term_plurals_without_policy_police_conflation() -> None:
    assert normalize_term("policies") == "policy"
    assert normalize_term("policy") == "policy"
    assert normalize_term("police") == "police"
    assert normalize_term("policy") != normalize_term("police")
    assert normalize_term("studies") == "study"
    assert normalize_term("analysis") == "analysis"
    assert normalize_term("status") == "status"
    assert normalize_term("class") == "class"
    assert normalize_term("emissions") == "emission"


def test_tokenize_academic_terms_linear_and_clean() -> None:
    tokens = tokenize_academic_terms(
        "Randomised paediatric programmes and UK urban policies in low-emission zones"
    )
    assert "randomized" in tokens
    assert "pediatric" in tokens
    assert "program" in tokens
    assert "uk" in tokens
    assert "policy" in tokens
    assert "emission" in tokens
    assert "and" not in tokens
    assert "in" not in tokens

    # Linear time check on large text
    large = ("urban congestion pricing improves bus reliability " * 4000).strip()
    start = time.process_time()
    out = tokenize_academic_terms(large)
    elapsed = time.process_time() - start
    assert len(out) > 10_000
    assert elapsed < 2.0


# ---------------------------------------------------------------------------
# 3. Boilerplate downweight & automatic disabling
# ---------------------------------------------------------------------------


def test_boilerplate_downweight_and_question_rubric_disabling() -> None:
    # Boilerplate terms only in sub_questions are downweighted so an unrelated
    # paper containing only generic academic words stays off_topic.
    ctx_sub = RelevanceContext(
        question="Does urban congestion pricing reduce vehicle emissions?",
        sub_questions=("What research study evidence and framework models exist?",),
    )
    generic_unrelated = {
        "title": "A Study and Research Framework for Quantum Optics",
        "abstract": (
            "This research paper presents a systematic study, model, framework, and evidence "
            "review of quantum optical lattice cavities across twenty laboratory trials "
            "measuring photon entanglement and superconducting readout stability."
        ),
    }
    verdict_generic = score_candidate_relevance(generic_unrelated, ctx_sub)
    assert verdict_generic.band == "off_topic"

    # When boilerplate terms explicitly appear in question or rubric_criteria,
    # their downweight is automatically disabled (1.0 weight).
    ctx_methods_q = RelevanceContext(
        question="Compare qualitative method and framework approaches in clinical research",
    )
    methods_paper = {
        "title": "Qualitative Method and Framework Approaches in Clinical Research",
        "abstract": (
            "This study compares qualitative method designs and framework approaches across "
            "clinical research settings, detailing coding reliability, interview sampling, "
            "reflexive synthesis, and thematic saturation in hospital teams."
        ),
    }
    verdict_q = score_candidate_relevance(methods_paper, ctx_methods_q)
    assert verdict_q.band == "strong"

    # Rubric-disabled boilerplate boosts a topical paper that matches the rubric term.
    ctx_rubric = RelevanceContext(
        question="How does congestion pricing affect urban commuting?",
        rubric_criteria=("Evaluate empirical method and data rigour",),
    )
    with_rubric_hit = {
        "title": "Congestion Pricing and Urban Commuting Method",
        "abstract": (
            "Using panel data and a rigorous econometric method, we evaluate urban commuting "
            "responses to congestion pricing across metropolitan bus and rail corridors "
            "over five years of daily ridership records."
        ),
    }
    verdict_rubric = score_candidate_relevance(with_rubric_hit, ctx_rubric)
    assert verdict_rubric.band == "strong"
    assert "method" in verdict_rubric.matched_terms


# ---------------------------------------------------------------------------
# 4. Title-only fairness, bigram boost, bounded citation tie-breaker, ranking
# ---------------------------------------------------------------------------


def test_title_only_fairness_abstractless_classic_not_penalized() -> None:
    ctx = RelevanceContext(question="Does urban congestion pricing reduce vehicle emissions?")
    classic_no_abstract = {
        "title": "Urban Congestion Pricing and Vehicle Emissions",
        "primary_topic": "Urban Transport Economics",
        "cited_by_count": 420,
    }
    verdict = score_candidate_relevance(classic_no_abstract, ctx)
    assert isinstance(verdict, RelevanceVerdict)
    assert verdict.title_only is True
    assert verdict.band == "strong"

    short_abstract_partial = {
        "title": "Feeder Bus Electrification",
        "abstract": "Short note.",
    }
    ctx_bus = RelevanceContext(question="How does urban congestion pricing affect bus speeds?")
    verdict_bus = score_candidate_relevance(short_abstract_partial, ctx_bus)
    assert verdict_bus.title_only is True
    assert verdict_bus.band != "off_topic"


def test_bigram_phrase_bonus_outranks_unlinked_terms() -> None:
    ctx = RelevanceContext(question="How does congestion pricing affect bus reliability?")
    phrase_hit = {
        "title": "Congestion Pricing and Bus Reliability in London",
        "abstract": (
            "We examine congestion pricing impacts on bus reliability across inner London "
            "corridors, showing steadier headways and faster peak speeds for commuters "
            "riding express services during weekday mornings."
        ),
    }
    unlinked_hit = {
        "title": "Reliability of Pricing under Severe Network Congestion",
        "abstract": (
            "Dynamic electricity pricing faces reliability issues during grid congestion "
            "episodes; separately, a single bus terminal backup generator is analysed "
            "for battery storage dispatch and voltage regulation."
        ),
    }
    ranked = rank_and_filter_candidates([unlinked_hit, phrase_hit], ctx)
    assert ranked[0]["title"] == phrase_hit["title"]


def test_bounded_citation_tiebreaker_cannot_rescue_off_topic_and_preserves_ties() -> None:
    ctx = RelevanceContext(
        question="Does congestion pricing improve urban bus speeds?",
        skip_off_topic=False,
    )
    off_topic_famous = {
        "title": "Deep Residual Learning for Image Recognition",
        "abstract": (
            "Deeper neural networks are more difficult to train. We present a residual "
            "learning framework to ease training of image recognition convolutional "
            "architectures across large visual classification benchmarks."
        ),
        "cited_by_count": 90_000,
    }
    matched_low_cite = {
        "title": "Congestion Pricing and Urban Bus Speeds: Early Findings",
        "cited_by_count": 5,
    }
    matched_mid_cite = {
        "title": "Congestion Pricing and Urban Bus Speeds: Early Findings",
        "cited_by_count": 200,
    }
    # Citation counts above 500 tie at the cap (500) and preserve insertion order.
    matched_cap_a = {
        "id": "first-above-cap",
        "title": "Congestion Pricing and Urban Bus Speeds: Early Findings",
        "cited_by_count": 600,
    }
    matched_cap_b = {
        "id": "second-above-cap",
        "title": "Congestion Pricing and Urban Bus Speeds: Early Findings",
        "cited_by_count": 5000,
    }

    assert score_candidate_relevance(off_topic_famous, ctx).band == "off_topic"
    ranked = rank_and_filter_candidates(
        [off_topic_famous, matched_low_cite, matched_cap_a, matched_cap_b, matched_mid_cite],
        ctx,
    )
    # Off-topic famous paper stays last despite 90k citations.
    assert ranked[-1]["title"] == off_topic_famous["title"]
    # Above-cap pair preserve insertion order (first-above-cap before second-above-cap).
    assert ranked[0]["id"] == "first-above-cap"
    assert ranked[1]["id"] == "second-above-cap"
    # Mid-cited beats low-cited among tied topical matches.
    assert ranked[2]["cited_by_count"] == 200
    assert ranked[3]["cited_by_count"] == 5


def test_rank_and_filter_dedupe_by_doi_prefers_pdf_url_and_caps_downloads() -> None:
    ctx = RelevanceContext(
        question="urban congestion pricing bus reliability",
        skip_off_topic=True,
        max_downloads=2,
    )
    candidates = [
        {
            "title": "Urban Congestion Pricing and Bus Reliability",
            "doi": "https://doi.org/10.1000/BUS-1",
            "url": "https://publisher.example.org/landing",
            "oa_url": "https://publisher.example.org/landing",
        },
        {
            "title": "Urban Congestion Pricing and Bus Reliability",
            "doi": "doi:10.1000/bus-1",
            "url": "https://repo.example.org/fulltext.pdf",
            "pdf_url": "https://repo.example.org/fulltext.pdf",
        },
        {
            "title": "Quantum Cryptography Protocols",
            "doi": "10.1000/quantum-off",
            "url": "https://repo.example.org/quantum.pdf",
            "pdf_url": "https://repo.example.org/quantum.pdf",
        },
        {
            "title": "Bus Reliability Under Road Pricing",
            "doi": "10.1000/bus-2",
            "url": "https://repo.example.org/bus-2.pdf",
            "pdf_url": "https://repo.example.org/bus-2.pdf",
        },
        {
            "title": "Urban Bus Headway Analysis",
            "doi": "10.1000/bus-3",
            "url": "https://repo.example.org/bus-3.pdf",
            "pdf_url": "https://repo.example.org/bus-3.pdf",
        },
    ]
    ranked = rank_and_filter_candidates(candidates, ctx, dedupe_by_doi=True)
    # Off-topic dropped, DOI deduped preferring pdf_url, capped at max_downloads=2.
    assert len(ranked) == 2
    assert ranked[0]["url"] == "https://repo.example.org/fulltext.pdf"
    assert all("quantum" not in row["url"] for row in ranked)

    # Identical normalized title dedup without DOI also prefers pdf_url.
    no_doi = [
        {
            "title": "Urban Congestion Pricing!",
            "url": "https://example.org/landing",
            "oa_url": "https://example.org/landing",
        },
        {
            "title": "urban congestion pricing",
            "url": "https://example.org/paper.pdf",
            "pdf_url": "https://example.org/paper.pdf",
        },
    ]
    deduped = rank_and_filter_candidates(no_doi, ctx, dedupe_by_doi=True)
    assert len(deduped) == 1
    assert deduped[0]["url"] == "https://example.org/paper.pdf"


# ---------------------------------------------------------------------------
# 5. Uncovered terms & compact host candidate summary
# ---------------------------------------------------------------------------


def test_find_uncovered_terms_filters_task_verbs_and_ignores_off_topic_hits() -> None:
    ctx = RelevanceContext(
        question=(
            "Critically discuss and evaluate the role and extent of urban congestion pricing "
            "on rural commuter equity"
        ),
        sub_questions=("Analyse and compare bus reliability impacts",),
    )
    hits = [
        {
            "title": "Urban Congestion Pricing and Bus Reliability",
            "abstract": "Urban congestion pricing improved bus reliability across corridors.",
        },
        {
            # Off-topic paper mentions "rural" and "equity" only in an unrelated domain;
            # because it fails question relevance or wait — let's make it clearly off-topic
            # with zero question matches, plus check task verbs are excluded.
            "title": "Quantum Lattice Photonic Spectroscopy",
            "abstract": "Spectroscopy of photonic lattices in cryogenic optical cavities.",
        },
    ]
    uncovered = find_uncovered_terms(hits, ctx)
    for verb in ("critically", "discuss", "evaluate", "role", "extent", "analyze", "compare"):
        assert verb not in uncovered
    assert "rural" in uncovered
    assert "commuter" in uncovered
    assert "equity" in uncovered
    assert "congestion" not in uncovered
    assert "pricing" not in uncovered
    assert "bus" not in uncovered


def test_summarize_candidates_for_host_bounds_sanitization_and_no_numeric_scores() -> None:
    ctx = RelevanceContext(
        question="urban congestion pricing bus reliability",
        max_downloads=2,  # Summary should still allow up to max_items=25!
    )
    raw_hits = [
        {
            "title": "Urban Congestion Pricing\u202e and Bus Reliability",
            "year": "2024",
            "journal": "Transport Policy",
            "doi": "https://doi.org/10.1000/TCP-1",
            "cited_by_count": 145,
            "primary_topic": "Urban Transport Economics",
            "pdf_url": "https://example.org/tcp-1.pdf",
            "abstract": (
                "<jats:sec><jats:title>Abstract</jats:title><jats:p>"
                "Urban congestion pricing\x00 improved bus reliability\u2066 significantly "
                + ("across metropolitan corridors " * 20)
                + "</jats:p></jats:sec>"
            ),
        },
        {
            # Duplicate DOI should be collapsed
            "title": "Urban Congestion Pricing and Bus Reliability",
            "year": "2024",
            "doi": "10.1000/tcp-1",
            "oa_url": "https://example.org/tcp-1-landing",
        },
        {
            "title": "Quantum Computing in Cryptography",
            "year": "2023",
            "doi": "10.1000/off-topic",
            "abstract": "Post-quantum lattice cryptography for encrypted messaging.",
        },
    ]
    summary = summarize_candidates_for_host(raw_hits, ctx, max_items=25, max_abstract_chars=250)
    assert len(summary) == 1
    item = summary[0]
    assert set(item.keys()) == {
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
    assert item["doi"] == "10.1000/tcp-1"
    assert item["venue"] == "Transport Policy"
    assert item["cited_by_count"] == 145
    assert item["has_open_pdf"] is True
    assert item["relevance_band"] in {"strong", "partial", "weak"}
    assert "<jats:" not in item["abstract_snippet"]
    assert "\x00" not in item["abstract_snippet"]
    assert "\u202e" not in item["title"]
    assert "\u2066" not in item["abstract_snippet"]
    assert len(item["abstract_snippet"]) <= 250
    # Zero numeric relevance scores anywhere in the summary item.
    for key in item:
        assert "score" not in key.lower()


# ---------------------------------------------------------------------------
# 6. extract_best_passage: full-page bottom match, hyphen wraps, O(N) safety
# ---------------------------------------------------------------------------


def test_extract_best_passage_bottom_of_page_hyphen_wraps_and_linear_time() -> None:
    filler = "Introductory background sentence about regional governance history.\n" * 45
    assert len(filler) > 2500  # Well beyond the old 1,200-char page cutoff!
    source_text = (
        "[p. 11]\nEarlier chapter content about unrelated railway history.\n\n"
        "[p. 12]\n"
        + filler
        + "Peak urban conges-\ntion pricing lowered bus headway vari-\nance by 24 percent.\n"
        + "Commuters experienced shorter waiting times during peak hours.\n\n"
        "[p. 13]\nSubsequent chapter discussing freight logistics.\n"
    )
    res = extract_best_passage(
        source_text,
        "Congestion pricing reduced bus headway variance during peak hours.",
        page="12",
        max_chars=600,
        max_page_chars=12_000,
    )
    assert isinstance(res, PassageExtract)
    assert res.page_matched is True
    assert res.page == "12"
    assert len(res.text) <= 600
    assert "congestion pricing" in res.text.lower()
    assert "variance by 24 percent" in res.text.lower()
    assert "conges-\ntion" not in res.text
    assert "earlier chapter" not in res.text.lower()
    assert "freight logistics" not in res.text.lower()

    # Full-text search when page is None also finds the passage cleanly.
    res_full = extract_best_passage(
        source_text,
        "Freight logistics discussion",
        page=None,
        max_chars=300,
    )
    assert res_full.page_matched is False
    assert "freight logistics" in res_full.text.lower()
    assert len(res_full.text) <= 300

    # Linear-time safety check on large (~120KB) source text.
    huge_text = "[p. 1]\n" + ("Neutral background prose line for timing verification.\n" * 2200)
    huge_text += "Targeted bus rebates lowered regressive commuter fares by 18 percent.\n"
    t0 = time.process_time()
    res_huge = extract_best_passage(
        huge_text,
        "Targeted bus rebates lowered commuter fares",
        page=None,
        max_chars=600,
    )
    elapsed = time.process_time() - t0
    assert "targeted bus rebates" in res_huge.text.lower()
    assert elapsed < 2.0

    # Roman folio marker and missing-page fallback.
    roman_text = (
        "[p. iv]\nForeword on urban transit governance and bus lanes.\n"
        "[p. v]\nAcknowledgements section.\n"
    )
    res_roman = extract_best_passage(roman_text, "urban transit governance", page="iv")
    assert res_roman.page_matched is True
    assert res_roman.page == "iv"
    assert "urban transit governance" in res_roman.text.lower()

    res_missing_page = extract_best_passage(roman_text, "urban transit governance", page="99")
    assert res_missing_page.page_matched is False
    assert res_missing_page.page is None
    assert "urban transit governance" in res_missing_page.text.lower()

    # Standalone numeric footer page markers (as emitted by PDF extractors).
    footer_pdf_text = (
        "Chapter one discusses early coastal shipping lanes.\n11\n"
        "Peak bus speeds improved after urban congestion tolling began.\n12\n"
        "Chapter three reviews freight corridors.\n13\n"
    )
    res_footer = extract_best_passage(footer_pdf_text, "bus speeds congestion tolling", page="12")
    assert res_footer.page_matched is True
    assert res_footer.page == "12"
    assert "bus speeds improved" in res_footer.text.lower()
    assert "freight corridors" not in res_footer.text.lower()


# ---------------------------------------------------------------------------
# 7. research/search.py: openalex_search fields, floor paging, essay_dig opt-in
# ---------------------------------------------------------------------------


def test_openalex_search_keeps_per_page_5_and_captures_citations_and_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_urls: list[str] = []

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        seen_urls.append(url)
        return {
            "results": [
                {
                    "title": "Urban Congestion Pricing",
                    "publication_year": 2024,
                    "doi": "https://doi.org/10.1000/oa-meta",
                    "cited_by_count": 312,
                    "primary_topic": {"display_name": "Urban Transport & Mobility " + ("X" * 150)},
                    "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                },
                {
                    "title": "Invalid Citation Count Paper",
                    "publication_year": 2023,
                    "cited_by_count": -5,
                    "primary_topic": {"display_name": "   "},
                    "authorships": [{"author": {"display_name": "Grace Hopper"}}],
                },
            ],
            "meta": {},
        }

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(search_mod, "_get_json", fake_get_json)

    res = openalex_search("urban congestion pricing")
    assert len(seen_urls) == 1
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(seen_urls[0]).query)
    assert qs["per_page"] == ["5"]
    assert len(res["hits"]) == 2
    first = res["hits"][0]
    assert first["cited_by_count"] == 312
    assert first["primary_topic"].startswith("Urban Transport & Mobility")
    assert len(first["primary_topic"]) <= 120
    second = res["hits"][1]
    assert "cited_by_count" not in second
    assert "primary_topic" not in second


def test_build_floor_card_relevance_paging_vs_legacy_stop(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence("REL5001AA")
    store_confirmed_question(seq, "Does urban congestion pricing improve bus reliability?")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        search_mod.setup_store,
        "consensus_status",
        lambda: {
            "switch": "off",
            "enabled": False,
            "key_present": False,
            "remind": "",
        },
    )

    page_calls: list[str | None] = []

    def fake_openalex(query: str, cursor: str | None = None) -> dict[str, Any]:
        page_calls.append(cursor)
        if cursor is None:
            return {
                "called": True,
                "row_count": 5,
                "next_cursor": "cursor-page-2",
                "hits": [
                    {
                        "title": f"Quantum Photonics Paper {i}",
                        "year": "2023",
                        "doi": f"10.1000/off-{i}",
                        "authors": [f"Author Off {i}"],
                        "source": "openalex",
                    }
                    for i in range(1, 5)
                ]
                + [
                    {
                        "title": "Urban Congestion Pricing and Bus Reliability",
                        "year": "2024",
                        "doi": "10.1000/rel-1",
                        "authors": ["Smith, A."],
                        "source": "openalex",
                    }
                ],
            }
        return {
            "called": True,
            "row_count": 2,
            "hits": [
                {
                    "title": "Bus Reliability After Urban Congestion Pricing",
                    "year": "2024",
                    "doi": "10.1000/rel-2",
                    "authors": ["Jones, B."],
                    "source": "openalex",
                },
                {
                    "title": "Congestion Pricing Effects on Urban Bus Speeds",
                    "year": "2024",
                    "doi": "10.1000/rel-3",
                    "authors": ["Lee, C."],
                    "source": "openalex",
                },
            ],
        }

    monkeypatch.setattr(search_mod, "openalex_search", fake_openalex)

    # Legacy (relevance_context=None): stops on page 1 because 5 raw works >= floor 2.
    legacy_card = _build_floor_card(
        "Does urban congestion pricing improve bus reliability?",
        seq,
        gather_floor=2,
    )
    assert page_calls == [None]
    assert legacy_card["gather"]["met"] is True
    assert "raw_count" not in legacy_card["gather"]
    assert "relevant_count" not in legacy_card["gather"]

    # Relevance-aware: page 1 has only 1 relevant work (< 2), so pages to cursor-page-2.
    page_calls.clear()
    ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    rel_card = _build_floor_card(
        "Does urban congestion pricing improve bus reliability?",
        seq,
        gather_floor=2,
        relevance_context=ctx,
    )
    assert page_calls == [None, "cursor-page-2"]
    assert rel_card["gather"]["raw_count"] == 7
    assert rel_card["gather"]["relevant_count"] == 3
    assert rel_card["gather"]["met"] is True


def test_essay_dig_opt_in_relevance_filtering_doi_dedup_and_2arg_run_downloads(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence("REL5002AA")
    store_confirmed_question(seq, "Does urban congestion pricing improve bus reliability?")

    sample_card = {
        "essay_id": seq,
        "query": "congestion pricing",
        "question": "Does urban congestion pricing improve bus reliability?",
        "searches": ["Does urban congestion pricing improve bus reliability?"],
        "questions": [],
        "gather": {"met": True, "found": 2, "floor": 2, "note": ""},
        "openalex": {
            "called": True,
            "hits": [
                {
                    "title": "Urban Congestion Pricing and Bus Reliability",
                    "year": "2024",
                    "doi": "10.1000/bus-rel-1",
                    "authors": ["Smith, A."],
                    "cited_by_count": 120,
                    "primary_topic": "Urban Transport",
                    "abstract": "Urban congestion pricing significantly improved bus reliability.",
                    "pdf_url": "https://example.org/bus-rel-1.pdf",
                    "oa_url": "https://example.org/bus-rel-1-landing",
                },
                {
                    "title": "Quantum Lattice Optics",
                    "year": "2023",
                    "doi": "10.1000/quantum-1",
                    "authors": ["Planck, M."],
                    "cited_by_count": 800,
                    "abstract": "Cryogenic optical lattices for superconducting quantum bits.",
                    "pdf_url": "https://example.org/quantum-1.pdf",
                },
                {
                    "title": "Bus Speeds Under Congestion Pricing",
                    "year": "2023",
                    "doi": "10.1000/bus-rel-2",
                    "authors": ["Jones, B."],
                    "cited_by_count": 40,
                    "abstract": "Congestion pricing raised urban bus speeds in central corridors.",
                    "pdf_url": "https://example.org/bus-rel-2.pdf",
                },
            ],
        },
        "consensus": {
            "called": False,
            "tier": None,
            "hits": [],
            "switch": "off",
            "enabled": False,
            "key_present": False,
            "remind": "",
        },
        "unpaywall": [
            {
                "called": True,
                "doi": "10.1000/bus-rel-1",
                "oa_url": "https://example.org/unpaywall-bus-rel-1-landing",
            }
        ],
        "invent_forbid": True,
    }

    # Verify _open_candidates stays lossless by default.
    raw_open = _open_candidates(sample_card)
    assert len(raw_open) == 5

    monkeypatch.setattr(
        search_mod,
        "_build_floor_card",
        lambda question, essay_id, reply, **kwargs: dict(sample_card),
    )

    download_args: list[tuple[str, list[dict[str, Any]]]] = []

    def strict_two_arg_run_downloads(
        essay_id: str, candidates: list[dict[str, Any]]
    ) -> dict[str, Any]:
        download_args.append((essay_id, list(candidates)))
        return {
            "ok": True,
            "papers": [],
            "failures": [],
            "stopped": False,
            "stop_reason": None,
        }

    monkeypatch.setattr(search_mod, "run_downloads", strict_two_arg_run_downloads)

    ctx = RelevanceContext(
        question="Does urban congestion pricing improve bus reliability?",
        max_downloads=1,
    )
    prev = essay_dig(seq, "congestion pricing", step="preview", relevance_context=ctx)
    assert prev["ok"] is True
    assert "candidate_summary" in prev
    assert "uncovered_terms" in prev
    assert len(prev["candidate_summary"]) == 2  # off-topic quantum excluded

    saved = essay_dig(
        seq,
        "congestion pricing",
        step="save",
        previewFingerprint=prev["previewFingerprint"],
        relevance_context=ctx,
    )
    assert saved["ok"] is True
    assert "candidate_summary" in saved
    assert "uncovered_terms" in saved
    assert len(download_args) == 1
    passed_candidates = download_args[0][1]
    # Off-topic dropped, DOI deduped preferring pdf_url over oa_url/Unpaywall, capped at 1.
    assert len(passed_candidates) == 1
    assert passed_candidates[0]["url"] == "https://example.org/bus-rel-1.pdf"


# ---------------------------------------------------------------------------
# 8. research/downloads.py: opt-in filtering & candidate_papers override
# ---------------------------------------------------------------------------


def test_leftover_addresses_opt_in_filtering_and_candidate_papers_override(
    workspace: Path,
) -> None:
    seq = open_sequence("REL5003AA")
    card_path = work_dir(seq) / "search-results.json"
    card_path.parent.mkdir(parents=True, exist_ok=True)
    card_path.write_text(
        json.dumps(
            {
                "openalex": {
                    "hits": [
                        {
                            "title": "Urban Congestion Pricing and Bus Reliability",
                            "doi": "10.1000/leftover-rel",
                            "abstract": "Congestion pricing improved urban bus reliability.",
                            "oa_url": "https://example.org/rel-landing",
                            "pdf_url": "https://example.org/rel-paper.pdf",
                        },
                        {
                            "title": "Quantum Lattice Spectroscopy",
                            "doi": "10.1000/leftover-off",
                            "abstract": "Cryogenic quantum lattice optical measurements.",
                            "pdf_url": "https://example.org/quantum.pdf",
                        },
                    ]
                },
                "unpaywall": [],
            }
        ),
        encoding="utf-8",
    )

    # Legacy (relevance_context=None): lossless, keeps all 3 URLs.
    legacy_rows = leftover_addresses(seq)
    assert len(legacy_rows) == 3

    # Relevance-aware: drops off-topic auto-harvested row and DOI-dedupes preferring pdf_url,
    # while ALWAYS preserving explicit extra_candidates even when off-topic!
    ctx = RelevanceContext(
        question="Does urban congestion pricing improve bus reliability?",
        max_downloads=1,
    )
    explicit_off_topic = [
        {
            "title": "Manual Student Background Paper on Ancient Pottery",
            "doi": "10.1000/manual-override",
            "pdf_url": "https://example.org/manual-override.pdf",
        }
    ]
    filtered_rows = leftover_addresses(
        seq,
        extra_candidates=explicit_off_topic,
        relevance_context=ctx,
    )
    urls = [row["url"] for row in filtered_rows]
    assert "https://example.org/manual-override.pdf" in urls
    assert "https://example.org/rel-paper.pdf" in urls
    assert "https://example.org/rel-landing" not in urls
    assert "https://example.org/quantum.pdf" not in urls

    # Preview via download_leftovers / essay_download_leftovers propagates relevance_context cleanly.
    prev = essay_download_leftovers(
        seq,
        "preview",
        extra_candidates=explicit_off_topic,
        relevance_context=ctx,
    )
    assert prev["ok"] is True
    leftover_urls = [row["url"] for row in prev["leftovers"]]  # type: ignore[index]
    assert "https://example.org/manual-override.pdf" in leftover_urls
    assert "https://example.org/quantum.pdf" not in leftover_urls


# ---------------------------------------------------------------------------
# 9. mcp/tool_research.py: _action_search & _action_download_remaining wiring
# ---------------------------------------------------------------------------


def test_mcp_tool_research_search_and_download_remaining_wire_relevance_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))

    seq_id = "REL7001-1"
    sequence_dir("REL7001", 1).mkdir(parents=True, exist_ok=True)
    store = SequenceStore(seq_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256="b" * 64,
            genre="essay",
            question="Does urban congestion pricing improve bus reliability?",
            word_band=WordBand(min_words=1500, max_words=2500, target_words=2000),
            cover_spec=CoverSpec(required_fields=()),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(
                    criterion="Critical evaluation",
                    weight_percent=100.0,
                    top_band_description="Assesses commuter equity and method rigour.",
                ),
            ),
            gather_floor=16,
        ),
        actor="student",
    )

    captured_dig: list[dict[str, Any]] = []

    def spy_dig(**kwargs: Any) -> dict[str, Any]:
        captured_dig.append(dict(kwargs))
        if kwargs.get("step") == "preview":
            return {
                "ok": True,
                "wrote": False,
                "previewFingerprint": "fp-rel-1",
                "candidate_summary": [{"title": "Urban Congestion Pricing"}],
                "uncovered_terms": ["commuter"],
            }
        return {
            "ok": True,
            "wrote": True,
            "stored": True,
            "candidate_summary": [{"title": "Urban Congestion Pricing"}],
            "uncovered_terms": ["commuter"],
            "next": "Saved search results.",
        }

    monkeypatch.setattr(server_vnext, "essay_dig", spy_dig)
    res_search = dispatch_writer_tool(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "congestion pricing",
            "smallerQuestions": ["How do bus headways respond?"],
        },
    )
    assert res_search.is_error is False, res_search
    assert len(captured_dig) == 2
    rel_ctx = captured_dig[0]["relevance_context"]
    assert isinstance(rel_ctx, RelevanceContext)
    assert rel_ctx.question == "Does urban congestion pricing improve bus reliability?"
    assert rel_ctx.sub_questions == ("How do bus headways respond?",)
    assert any("commuter equity" in item.lower() for item in rel_ctx.rubric_criteria)
    # cap_for_words(2000) == 24, gather_floor == 16 -> max(24, 16) == 24.
    assert rel_ctx.max_downloads == 24
    assert res_search.structured_content is not None
    assert res_search.structured_content["data"]["candidate_summary"] == [
        {"title": "Urban Congestion Pricing"}
    ]
    assert res_search.structured_content["data"]["uncovered_terms"] == ["commuter"]

    # Now verify download_remaining builds RelevanceContext from saved contract
    # and passes it through while preserving explicit candidate_papers override.
    captured_dl: list[dict[str, Any]] = []

    def spy_dl(**kwargs: Any) -> dict[str, Any]:
        captured_dl.append(dict(kwargs))
        return {
            "ok": True,
            "wrote": True,
            "stored": True,
            "next": "Checked remaining papers.",
        }

    monkeypatch.setattr(server_vnext, "essay_download_leftovers", spy_dl)
    res_dl = dispatch_writer_tool(
        "essay_research",
        {
            "action": "download_remaining",
            "essay_id": seq_id,
            "candidate_papers": [
                {
                    "title": "Explicit Override Paper",
                    "pdf_url": "https://example.org/override.pdf",
                }
            ],
        },
    )
    assert res_dl.is_error is False, res_dl
    assert len(captured_dl) >= 1
    dl_ctx = captured_dl[0]["relevance_context"]
    assert isinstance(dl_ctx, RelevanceContext)
    assert dl_ctx.question == "Does urban congestion pricing improve bus reliability?"
    assert dl_ctx.max_downloads == 24
    assert captured_dl[0]["extra_candidates"] == [
        {
            "title": "Explicit Override Paper",
            "pdf_url": "https://example.org/override.pdf",
        }
    ]

    # Verify max_downloads clamping floor (target_words=500 -> cap=6 -> clamped to 12 when gather_floor omitted).
    captured_dig.clear()
    res_small = dispatch_writer_tool(
        "essay_research",
        {
            "action": "search",
            "essay_id": seq_id,
            "query": "congestion pricing",
            "target_words": 500,
        },
    )
    assert res_small.is_error is False, res_small
    assert captured_dig[0]["relevance_context"].max_downloads == 12

    # Verify search and download_remaining behave cleanly when no contract exists yet.
    no_contract_id = "REL7002-1"
    sequence_dir("REL7002", 1).mkdir(parents=True, exist_ok=True)
    captured_dig.clear()
    captured_dl.clear()
    res_nc_search = dispatch_writer_tool(
        "essay_research",
        {"action": "search", "essay_id": no_contract_id, "query": "urban bus speeds"},
    )
    assert res_nc_search.is_error is False, res_nc_search
    assert captured_dig[0]["relevance_context"].question == "urban bus speeds"
    assert captured_dig[0]["relevance_context"].max_downloads is None

    res_nc_dl = dispatch_writer_tool(
        "essay_research",
        {"action": "download_remaining", "essay_id": no_contract_id},
    )
    assert res_nc_dl.is_error is False, res_nc_dl
    assert captured_dl[0]["relevance_context"] is None


def test_essay_dig_all_off_topic_candidates_skips_downloads_cleanly(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence("REL5004AA")
    store_confirmed_question(seq, "Does urban congestion pricing improve bus reliability?")
    off_topic_card = {
        "essay_id": seq,
        "query": "congestion pricing",
        "question": "Does urban congestion pricing improve bus reliability?",
        "searches": ["Does urban congestion pricing improve bus reliability?"],
        "questions": [],
        "gather": {"met": False, "found": 0, "floor": 1, "note": ""},
        "openalex": {
            "called": True,
            "hits": [
                {
                    "title": "Quantum Lattice Spectroscopy",
                    "year": "2023",
                    "doi": "10.1000/all-off-1",
                    "authors": ["Planck, M."],
                    "abstract": "Cryogenic optical lattices for superconducting quantum bits.",
                    "pdf_url": "https://example.org/all-off-1.pdf",
                }
            ],
        },
        "consensus": {
            "called": False,
            "tier": None,
            "hits": [],
            "switch": "off",
            "enabled": False,
            "key_present": False,
            "remind": "",
        },
        "unpaywall": [],
        "invent_forbid": True,
    }
    monkeypatch.setattr(
        search_mod,
        "_build_floor_card",
        lambda question, essay_id, reply, **kwargs: dict(off_topic_card),
    )
    called_downloads = False

    def fail_if_called(essay_id: str, candidates: list[dict[str, Any]]) -> dict[str, Any]:
        nonlocal called_downloads
        called_downloads = True
        return {"ok": True, "papers": [], "failures": []}

    monkeypatch.setattr(search_mod, "run_downloads", fail_if_called)
    ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    prev = essay_dig(seq, "congestion pricing", step="preview", relevance_context=ctx)
    saved = essay_dig(
        seq,
        "congestion pricing",
        step="save",
        previewFingerprint=prev["previewFingerprint"],
        relevance_context=ctx,
    )
    assert saved["ok"] is True
    assert saved["wrote"] is True
    assert called_downloads is False
    assert saved["candidate_summary"] == []
    assert "congestion" in saved["uncovered_terms"]


# ---------------------------------------------------------------------------
# 10. Regression tests: URL priority, summary hard caps/sanitization, ReDoS/quadratic
#     guards, UNTRUSTED_FENCE on search summary, and O(total_hits) floor-card caching
# ---------------------------------------------------------------------------


def test_rank_and_filter_pdf_url_with_distinct_landing_url_beats_oa_url_both_orders() -> None:
    ctx = RelevanceContext(question="urban congestion pricing bus reliability")
    pdf_with_landing = {
        "title": "Urban Congestion Pricing and Bus Reliability",
        "doi": "10.1000/distinct-url",
        "url": "https://publisher.example.org/landing",
        "pdf_url": "https://repo.example.org/paper.pdf",
    }
    oa_only = {
        "title": "Urban Congestion Pricing and Bus Reliability",
        "doi": "10.1000/distinct-url",
        "url": "https://other.example.org/landing",
        "oa_url": "https://other.example.org/landing",
    }
    res_first = rank_and_filter_candidates([pdf_with_landing, oa_only], ctx, dedupe_by_doi=True)
    res_second = rank_and_filter_candidates([oa_only, pdf_with_landing], ctx, dedupe_by_doi=True)
    assert len(res_first) == 1
    assert len(res_second) == 1
    assert res_first[0]["pdf_url"] == "https://repo.example.org/paper.pdf"
    assert res_second[0]["pdf_url"] == "https://repo.example.org/paper.pdf"


def test_summarize_candidates_for_host_enforces_hard_caps_and_sanitizes_doi_and_controls() -> None:
    ctx = RelevanceContext(question="urban congestion pricing bus reliability")
    hits = [
        {
            "title": f"Urban Congestion Pricing Study {idx}",
            "year": "2024",
            "doi": f"10.1000/\u202e\x85\U000e0041paper-{idx}-" + ("a" * 300),
            "abstract": (
                "Urban congestion pricing\x85 improved\u202e bus reliability\U000e0020 "
                + ("across central corridors " * 40)
            ),
            "pdf_url": f"https://example.org/paper-{idx}.pdf",
        }
        for idx in range(35)
    ]
    summary = summarize_candidates_for_host(hits, ctx, max_items=30, max_abstract_chars=1000)
    assert len(summary) == 25
    for item in summary:
        assert len(item["abstract_snippet"]) <= 250
        assert len(item["doi"]) <= 256
        for forbidden in ("\u202e", "\x85", "\U000e0041", "\U000e0020"):
            assert forbidden not in item["doi"]
            assert forbidden not in item["abstract_snippet"]


def test_page_header_and_range_regexes_avoid_backtracking_and_quadratic_splits() -> None:
    adversarial_header = "---" + (" " * 50_000) + "x\n[p. 1]\nTarget finding on urban pricing."
    t0 = time.process_time()
    res = extract_best_passage(adversarial_header, "Target finding on urban pricing", page="1")
    elapsed_header = time.process_time() - t0
    assert res.page_matched is True
    assert "target finding" in res.text.lower()
    assert elapsed_header < 2.0

    adversarial_range = "1" + (" " * 50_000) + "2"
    t1 = time.process_time()
    missing = missing_printed_pages(adversarial_range, frozenset({"1"}))
    elapsed_missing = time.process_time() - t1
    assert missing == [adversarial_range]
    assert elapsed_missing < 2.0

    t2 = time.process_time()
    res_range = extract_best_passage(
        "[p. 1]\nTarget finding on urban pricing.",
        "Target finding on urban pricing",
        page=adversarial_range,
    )
    elapsed_extract_range = time.process_time() - t2
    assert "target finding" in res_range.text.lower()
    assert elapsed_extract_range < 2.0


def test_mcp_tool_research_search_marks_candidate_summary_with_untrusted_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ws"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(root))

    seq_id = "REL7009-1"
    sequence_dir("REL7009", 1).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        server_vnext,
        "essay_dig",
        lambda **kwargs: {
            "ok": True,
            "wrote": kwargs.get("step") == "save",
            "stored": kwargs.get("step") == "save",
            "previewFingerprint": "fp-fence-1",
            "candidate_summary": [{"title": "Urban Bus Pricing"}],
            "uncovered_terms": [],
            "next": "Saved search results.",
        },
    )
    res = dispatch_writer_tool(
        "essay_research",
        {"action": "search", "essay_id": seq_id, "query": "urban bus pricing"},
    )
    assert res.is_error is False, res
    assert res.structured_content is not None
    data = res.structured_content["data"]
    assert data["untrusted"] is True
    assert data["untrusted_notice"] == UNTRUSTED_FENCE


def test_build_floor_card_scores_each_unique_hit_at_most_once_across_pages(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence("REL5009AA")
    store_confirmed_question(seq, "Does urban congestion pricing improve bus reliability?")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        search_mod.setup_store,
        "consensus_status",
        lambda: {"switch": "off", "enabled": False, "key_present": False, "remind": ""},
    )

    pages_by_cursor: dict[str | None, dict[str, Any]] = {
        None: {
            "called": True,
            "row_count": 5,
            "next_cursor": "c2",
            "hits": [
                {
                    "title": f"Quantum Paper P1-{i}",
                    "year": "2023",
                    "doi": f"10.1000/p1-{i}",
                    "authors": [f"Author P1-{i}"],
                    "source": "openalex",
                }
                for i in range(1, 5)
            ]
            + [
                {
                    "title": "Urban Congestion Pricing One",
                    "year": "2024",
                    "doi": "10.1000/rel-p1",
                    "authors": ["Smith, A."],
                    "source": "openalex",
                }
            ],
        },
        "c2": {
            "called": True,
            "row_count": 5,
            "next_cursor": "c3",
            "hits": [
                {
                    "title": f"Quantum Paper P2-{i}",
                    "year": "2023",
                    "doi": f"10.1000/p2-{i}",
                    "authors": [f"Author P2-{i}"],
                    "source": "openalex",
                }
                for i in range(1, 5)
            ]
            + [
                {
                    "title": "Urban Congestion Pricing Two",
                    "year": "2024",
                    "doi": "10.1000/rel-p2",
                    "authors": ["Jones, B."],
                    "source": "openalex",
                }
            ],
        },
        "c3": {
            "called": True,
            "row_count": 2,
            "hits": [
                {
                    "title": "Urban Congestion Pricing Three",
                    "year": "2024",
                    "doi": "10.1000/rel-p3",
                    "authors": ["Lee, C."],
                    "source": "openalex",
                }
            ],
        },
    }
    monkeypatch.setattr(
        search_mod,
        "openalex_search",
        lambda query, cursor=None: pages_by_cursor[cursor],
    )

    score_calls = 0
    real_score = search_mod.score_candidate_relevance

    def spy_score(candidate: Any, context: RelevanceContext) -> RelevanceVerdict:
        nonlocal score_calls
        score_calls += 1
        return real_score(candidate, context)

    monkeypatch.setattr(search_mod, "score_candidate_relevance", spy_score)

    ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    card = _build_floor_card(
        "Does urban congestion pricing improve bus reliability?",
        seq,
        gather_floor=3,
        relevance_context=ctx,
    )
    assert card["gather"]["met"] is True
    assert card["gather"]["raw_count"] == 11
    assert card["gather"]["relevant_count"] == 3
    # 5 + 5 + 1 = 11 unique hits across 3 pages; each scored at most once (not 5 + 10 + 11 = 26).
    assert score_calls == 11


def test_jats_math_preservation_placeholders_canonical_doi_and_distinct_doi_dedup() -> None:
    import time

    from essay_writer.domain import source_relevance
    from essay_writer.research import sources

    # 1. Long JATS tags stripped in O(N) while mathematical inequalities are preserved
    long_tag = (
        '<jats:italic xmlns:jats="http://www.ncbi.nlm.nih.gov/JATS1">Arabidopsis</jats:italic>'
    )
    assert source_relevance.strip_jats_html(f"{long_tag} CO<sub>2</sub>") == "Arabidopsis CO2"
    math_prose = "Effect size p < 0.05 and delta > 0.2 across all trials."
    assert source_relevance.sanitize_evidence_text(math_prose) == math_prose

    t0 = time.process_time()
    _ = sources._norm_title_for_match("<a " * 6000)
    assert time.process_time() - t0 < 2.0

    # 2. Placeholder abstracts rejected; real prose containing "none" / "not available" is kept
    for ph in ("No abstract available", "Abstract not available.", "N/A", "None", "Not available."):
        assert source_relevance.is_placeholder_abstract(ph) is True
    assert (
        source_relevance.is_placeholder_abstract(
            "None of the participants dropped out during the twelve-month randomised trial."
        )
        is False
    )
    assert (
        source_relevance.is_placeholder_abstract(
            "Pre-1990 panel data are not available, so we estimate post-1990 inflation dynamics."
        )
        is False
    )

    # 3. Single-owner canonical_doi across sources & source_relevance
    assert sources.canonical_doi is source_relevance.canonical_doi
    assert sources.canonical_doi("DOI: https://www.doi.org/10.1038%2Fnature12373?utm=1);") == (
        "10.1038/nature12373"
    )
    assert sources.canonical_doi("10.1000/foo(bar)") == "10.1000/foo(bar)"
    assert sources.canonical_doi("10.1000/../escape") == ""

    # 4. Distinct non-preprint DOIs sharing a generic title stay distinct; preprint+published merges
    ctx = RelevanceContext(question="climate policy carbon pricing")
    two_distinct = [
        {
            "title": "Climate Policy",
            "doi": "10.1000/paper-a",
            "url": "https://example.org/a.pdf",
            "abstract": "Climate policy carbon pricing analysis A.",
        },
        {
            "title": "Climate Policy",
            "doi": "10.1000/paper-b",
            "url": "https://example.org/b.pdf",
            "abstract": "Climate policy carbon pricing analysis B.",
        },
    ]
    ranked_distinct = rank_and_filter_candidates(two_distinct, ctx, dedupe_by_doi=True)
    assert {row["doi"] for row in ranked_distinct} == {"10.1000/paper-a", "10.1000/paper-b"}

    preprint_and_published = [
        {
            "title": "Climate Policy",
            "doi": "10.48550/arXiv.2401.00099",
            "pdf_url": "https://arxiv.org/pdf/2401.00099.pdf",
            "url": "https://arxiv.org/pdf/2401.00099.pdf",
            "abstract": "",
            "cited_by_count": 0,
        },
        {
            "title": "Climate Policy",
            "doi": "10.1038/s41586-024-00099-0",
            "oa_url": "https://example.org/published",
            "url": "https://example.org/published",
            "abstract": "Climate policy carbon pricing empirical synthesis.",
            "cited_by_count": 95,
        },
    ]
    merged_pp = rank_and_filter_candidates(preprint_and_published, ctx, dedupe_by_doi=True)
    assert len(merged_pp) == 1
    assert merged_pp[0]["cited_by_count"] == 95
    assert "empirical synthesis" in merged_pp[0]["abstract"]
    assert merged_pp[0]["doi"] == "10.1038/s41586-024-00099-0"

    preprint_and_retracted = [
        dict(preprint_and_published[0]),
        {**preprint_and_published[1], "retracted": True},
    ]
    assert rank_and_filter_candidates(preprint_and_retracted, ctx, dedupe_by_doi=True) == []


def test_placeholder_abstract_and_canonical_doi_are_linear_time_and_reject_post_truncation_dotdot() -> (
    None
):
    import time

    from camp_cite import identifiers as camp_cite_identifiers
    from essay_writer.domain import source_identity, source_relevance
    from essay_writer.research import sources

    t0 = time.process_time()
    assert source_relevance.is_placeholder_abstract("." * 20_000 + "x") is False
    assert (time.process_time() - t0) < 2.0

    t1 = time.process_time()
    assert source_relevance.canonical_doi("doi:" * 250_000) == ""
    assert (time.process_time() - t1) < 2.0

    # Truncating at 256 chars must never leave a trailing ``..`` path segment.
    assert source_relevance.canonical_doi("10.1000/" + "a" * 245 + "/..x") == ""

    # Single-owner consolidation: canonical_doi lives in camp_cite.identifiers and is_retracted_source in source_identity.
    assert sources.canonical_doi is camp_cite_identifiers.canonical_doi
    assert source_relevance.canonical_doi is camp_cite_identifiers.canonical_doi
    assert source_identity.canonical_doi is camp_cite_identifiers.canonical_doi
    assert sources.is_retracted_source is source_relevance.is_retracted_source


def test_decision_batch_and_verdicts_preserve_distinct_dois_and_suppress_retracted_preprint_twins() -> (
    None
):
    from essay_writer.domain.source_relevance import (
        DecisionVerdict,
        apply_decision_verdicts,
        select_decision_batch_indices,
    )

    ctx = RelevanceContext(
        question="How does climate policy affect carbon pricing?",
    )
    distinct_same_title = [
        {
            "title": "Climate Policy",
            "doi": "10.1000/a",
            "abstract": "Climate policy carbon pricing analysis A.",
        },
        {
            "title": "Climate Policy",
            "doi": "10.1000/b",
            "abstract": "Climate policy carbon pricing analysis B.",
        },
    ]
    assert select_decision_batch_indices(distinct_same_title, ctx) == [0, 1]
    strong_dv = DecisionVerdict(
        discipline_fit=0.9,
        supports_argument=0.9,
        study_type="empirical_study",
    )
    verdict_rows = apply_decision_verdicts(
        distinct_same_title, {0: strong_dv, 1: strong_dv}, ctx, dedupe_by_doi=True
    )
    assert {cand["doi"] for cand, _out in verdict_rows} == {"10.1000/a", "10.1000/b"}

    retracted_and_preprint = [
        {
            "title": "Climate Policy",
            "doi": "10.1038/s41586-024-00099-0",
            "abstract": "Climate policy carbon pricing empirical synthesis.",
            "retracted": True,
        },
        {
            "title": "Climate Policy",
            "doi": "10.48550/arxiv.2401.2",
            "abstract": "Climate policy carbon pricing preprint synthesis.",
        },
    ]
    assert select_decision_batch_indices(retracted_and_preprint, ctx) == []
    assert (
        apply_decision_verdicts(
            retracted_and_preprint, {1: strong_dv}, ctx, dedupe_by_doi=True, skip_off_topic=True
        )
        == []
    )
    kept_merged = apply_decision_verdicts(
        retracted_and_preprint, {1: strong_dv}, ctx, dedupe_by_doi=True, skip_off_topic=False
    )
    assert len(kept_merged) == 1
    assert kept_merged[0][0].get("retracted") is True
    assert kept_merged[0][1].verdict.band == "off_topic"
    kept_unmerged = apply_decision_verdicts(
        retracted_and_preprint, {1: strong_dv}, ctx, dedupe_by_doi=False, skip_off_topic=False
    )
    assert len(kept_unmerged) == 2
    assert all(cand.get("retracted") is True for cand, _out in kept_unmerged)
    assert all(out.verdict.band == "off_topic" for _cand, out in kept_unmerged)


def test_relevance_lexicon_exports_and_normalization_invariants() -> None:
    import essay_writer.domain.relevance_lexicon as lexicon
    import essay_writer.domain.source_relevance as sr

    assert sr._STOPWORDS is lexicon.STOPWORDS
    assert sr._ACADEMIC_BOILERPLATE_TERMS is lexicon.ACADEMIC_BOILERPLATE_TERMS
    assert sr._SHORT_ACADEMIC_TOKENS is lexicon.SHORT_ACADEMIC_TOKENS
    assert sr._ESSAY_TASK_VERBS is lexicon.ESSAY_TASK_VERBS
    assert sr._UK_US_EXACT_MAP is lexicon.UK_US_EXACT_MAP
    assert sr._OUR_EXCEPTIONS is lexicon.OUR_EXCEPTIONS
    assert sr._ISE_EXCEPTIONS is lexicon.ISE_EXCEPTIONS
    assert sr._DOUBLE_L_EXCEPTIONS is lexicon.DOUBLE_L_EXCEPTIONS

    assert lexicon.UK_US_EXACT_MAP["behaviour"] == "behavior"
    assert lexicon.UK_US_EXACT_MAP["programme"] == "program"
    assert normalize_term("contour") == "contour"
    assert "contour" in lexicon.OUR_EXCEPTIONS
    assert normalize_term("exercise") == "exercise"
    assert "exercise" in lexicon.ISE_EXCEPTIONS
    assert normalize_term("controlled") == "controlled"
    assert "controlled" in lexicon.DOUBLE_L_EXCEPTIONS
    assert "study" in lexicon.ACADEMIC_BOILERPLATE_TERMS
    assert "the" in lexicon.STOPWORDS
    assert "ai" in lexicon.SHORT_ACADEMIC_TOKENS
    assert "critically" in lexicon.ESSAY_TASK_VERBS
    tokens = tokenize_academic_terms("The study of AI critically analyses behaviour")
    assert "the" not in tokens
    assert "ai" in tokens
    assert "behavior" in tokens
    assert "study" in tokens
    ctx = RelevanceContext(question="Critically evaluate AI behaviour")
    assert "critically" not in find_uncovered_terms([], ctx)
    assert "evaluate" not in find_uncovered_terms([], ctx)
    assert "behavior" in find_uncovered_terms([], ctx)
    boilerplate_ctx = RelevanceContext(
        question="Urban transit decarbonisation",
        sub_questions=("Empirical study analysis framework",),
    )
    generic_cand = {
        "title": "Study analysis review paper",
        "abstract": "Evidence model system data.",
    }
    topic_cand = {"title": "Urban transit decarbonisation", "abstract": "Transit emissions study."}
    assert score_candidate_relevance(topic_cand, boilerplate_ctx).band == "strong"
    assert score_candidate_relevance(generic_cand, boilerplate_ctx).band == "off_topic"


def test_normalize_term_non_str_guard_and_bounded_cache() -> None:
    import essay_writer.domain.source_relevance as sr

    info = sr._normalize_term_str.cache_info()
    assert info.maxsize == 4096
    for bad in (None, 123, ["policy"], {"term": "policy"}):
        assert normalize_term(bad) == ""  # type: ignore[arg-type]
    sr._normalize_term_str.cache_clear()
    first = [normalize_term(w) for w in ("Policies", "behaviour", "ANALYSIS", "modelling")]
    second = [normalize_term(w) for w in ("Policies", "behaviour", "ANALYSIS", "modelling")]
    assert first == second == ["policy", "behavior", "analysis", "modeling"]
    after = sr._normalize_term_str.cache_info()
    assert after.hits >= 4
    assert after.currsize <= 4096


def test_candidate_dedupe_is_linear_on_large_batches() -> None:
    """DOI/title candidate deduplication stays linear-time and preserves twin metadata merging."""
    ctx = RelevanceContext(question="urban congestion pricing")
    candidates = [
        {
            "title": f"Paper {i} congestion pricing",
            "abstract": "Urban congestion pricing study across municipal bus corridors.",
            "doi": f"10.1000/paper-{i}",
            "cited_by_count": i % 10,
        }
        for i in range(4_000)
    ]
    candidates.append(
        {
            "title": "Paper 5 congestion pricing",
            "abstract": "",
            "doi": "10.1000/paper-5",
            "pdf_url": "https://publisher.example.org/paper-5.pdf",
            "cited_by_count": 42,
        }
    )
    t0 = time.process_time()
    ranked = rank_and_filter_candidates(candidates, ctx, dedupe_by_doi=True)
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Candidate dedupe took {elapsed:.3f}s"
    assert len(ranked) == 4_000
    paper5 = next(c for c in ranked if c.get("doi") == "10.1000/paper-5")
    assert paper5["pdf_url"] == "https://publisher.example.org/paper-5.pdf"
    assert paper5["cited_by_count"] == 42
    assert "municipal bus corridors" in paper5["abstract"]

    shared_title_cands = [
        {
            "title": "Urban Congestion Pricing Evaluation",
            "abstract": "Urban congestion pricing study across municipal bus corridors.",
            "doi": f"10.1000/shared-{i}",
            "authors": [f"Author{i}, A."],
            "cited_by_count": i % 7,
        }
        for i in range(1_200)
    ]
    shared_title_cands.append(
        {
            "title": "Urban Congestion Pricing Evaluation",
            "abstract": "",
            "doi": "10.48550/arxiv.2401.00010",
            "authors": ["Author10, A."],
            "cited_by_count": 99,
        }
    )
    t1 = time.process_time()
    ranked_shared = rank_and_filter_candidates(shared_title_cands, ctx, dedupe_by_doi=True)
    elapsed_shared = time.process_time() - t1
    assert elapsed_shared < 2.0, f"Shared-title distinct-DOI dedupe took {elapsed_shared:.3f}s"
    assert len(ranked_shared) == 1_200
    merged_10 = next(c for c in ranked_shared if c.get("doi") == "10.1000/shared-10")
    assert merged_10["cited_by_count"] == 99


def test_dedupe_first_association_tie_breaking_randomized_equivalence_and_bounded_memory() -> None:
    """Cross-title DOI merges match reference first-association order and stay O(N) in memory."""
    import random

    from essay_writer.domain.source_identity import (
        _TitleDedupIndex,
        canonical_doi,
        dedupe_candidate_entries,
        find_matching_dedup_slot,
        merge_duplicate_candidate_metadata,
    )
    from essay_writer.domain.source_relevance import normalized_title_key

    def _ref_dedupe(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        deduped: list[dict[str, Any]] = []
        doi_to_slot: dict[str, int] = {}
        title_to_slots: dict[str, list[int]] = {}
        for cand in entries:
            doi_key = canonical_doi(cand.get("doi"))
            title_key = normalized_title_key(cand.get("title"))
            slot = find_matching_dedup_slot(
                cand, doi_key, title_key, doi_to_slot, title_to_slots, deduped
            )
            if slot is None:
                slot = len(deduped)
                deduped.append(cand)
                if doi_key:
                    doi_to_slot[doi_key] = slot
                if title_key:
                    title_to_slots.setdefault(title_key, []).append(slot)
                continue
            merged = merge_duplicate_candidate_metadata(deduped[slot], cand)
            deduped[slot] = merged
            for kd in (doi_key, canonical_doi(merged.get("doi"))):
                if kd and kd not in doi_to_slot:
                    doi_to_slot[kd] = slot
            if title_key and slot not in title_to_slots.get(title_key, ()):
                title_to_slots.setdefault(title_key, []).append(slot)
        return deduped

    def _run_prod(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return dedupe_candidate_entries(
            entries,
            get_candidate=lambda item: item,
            title_key_fn=normalized_title_key,
            merge_entries=lambda a, b, merge_meta: merge_meta(a, b),
        )

    # 1. Exact 4-entry cross-title DOI merge: Beta associates with slot 1 before slot 0.
    cross_title = [
        {"title": "Alpha", "doi": "10.1000/pub-1", "authors": ["Smith, A."], "cited_by_count": 1},
        {"title": "Beta", "doi": "10.1000/pub-2", "authors": ["Smith, A."], "cited_by_count": 2},
        {"title": "Beta", "doi": "10.1000/pub-1", "authors": ["Smith, A."], "cited_by_count": 3},
        {"title": "Beta", "doi": "", "authors": ["Smith, A."], "cited_by_count": 99},
    ]
    prod_cross = _run_prod(cross_title)
    ref_cross = _ref_dedupe(cross_title)
    assert prod_cross == ref_cross
    assert prod_cross[1]["cited_by_count"] == 99
    assert prod_cross[0]["cited_by_count"] == 3

    # 2. Same cross-title order when promoted above threshold (> 8 slots sharing "Beta").
    promoted_cross = [
        {"title": "Alpha", "doi": "10.1000/pub-1", "authors": ["Smith, A."], "cited_by_count": 1},
        {"title": "Beta", "doi": "10.1000/pub-2", "authors": ["Smith, A."], "cited_by_count": 2},
        *[
            {
                "title": "Beta",
                "doi": f"10.1000/other-{i}",
                "authors": [f"Other{i}, B."],
                "cited_by_count": 1,
            }
            for i in range(10)
        ],
        {"title": "Beta", "doi": "10.1000/pub-1", "authors": ["Smith, A."], "cited_by_count": 3},
        {"title": "Beta", "doi": "", "authors": ["Smith, A."], "cited_by_count": 88},
    ]
    assert _run_prod(promoted_cross) == _ref_dedupe(promoted_cross)

    # 3. Randomized equivalence over 300 sequences (including >16-author overflow slots).
    rng = random.Random(20260401)  # noqa: S311
    title_pool = ["Alpha", "Beta", "Gamma", "Delta"]
    doi_pool = [
        "",
        "10.1000/p1",
        "10.1000/p2",
        "10.1000/p3",
        "10.1000/p4",
        "10.48550/arxiv.2401.00001",
        "10.48550/arxiv.2401.00002",
    ]
    author_pool = [f"Author{i}, A." for i in range(24)]
    for _ in range(300):
        seq_len = rng.randint(5, 22)
        seq: list[dict[str, Any]] = []
        for idx in range(seq_len):
            n_auth = rng.choice([0, 1, 2, 18])
            seq.append(
                {
                    "title": rng.choice(title_pool),
                    "doi": rng.choice(doi_pool),
                    "authors": rng.sample(author_pool, k=n_auth),
                    "cited_by_count": idx,
                }
            )
        assert _run_prod(seq) == _ref_dedupe(seq)

    # 4. Bounded memory & linear time on 300 same-DOI hits with distinct titles and 50 authors.
    ctx = RelevanceContext(question="urban congestion pricing")
    same_doi_burst = [
        {
            "title": f"Distinct Urban Congestion Pricing Title {i}",
            "abstract": "Urban congestion pricing study across municipal bus corridors.",
            "doi": "10.1000/single-shared-doi",
            "authors": [f"Writer{i}_{j}, A." for j in range(50)],
            "cited_by_count": i + 1,
        }
        for i in range(300)
    ]
    t0 = time.process_time()
    ranked_burst = rank_and_filter_candidates(same_doi_burst, ctx, dedupe_by_doi=True)
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Same-DOI multi-title burst took {elapsed:.3f}s"
    assert len(ranked_burst) == 1
    assert ranked_burst[0]["cited_by_count"] == 300

    idx = _TitleDedupIndex()
    idx.add(0, "t0", 2, frozenset(f"w0_{j}" for j in range(50)))
    for i in range(1, 300):
        idx.update(0, f"t{i}", 2, frozenset(f"w{i}_{j}" for j in range(50)))
    assert idx._heaps == {}
    assert idx._overflow == {}


def test_ligatures_soft_hyphens_diacritics_and_cjk_tokenization_and_grounding() -> None:
    """Ligatures, soft hyphens, Latin diacritics, and CJK scripts tokenize and ground cleanly."""
    from essay_writer.domain.source_relevance import (
        assess_claim_grounding,
        extract_best_passage,
        extract_key_numeric_facts,
    )

    src_lig = "The \ufb01ndings re\ufb02ect e\ufb03cient o\ufb03ce \ufb02ow."
    passage = extract_best_passage(src_lig, "findings reflect efficient office flow")
    assert set(passage.matched_terms) >= {"finding", "reflect", "efficient", "office", "flow"}
    assert (
        assess_claim_grounding("Findings reflect efficient office flow.", src_lig).support_signal
        == "grounded"
    )
    assert extract_key_numeric_facts("Read latency dropped by 24 per\u00ad\ncent.") == ("24%",)
    assert (
        assess_claim_grounding(
            "Read latency dropped by 24%.",
            "Read latency dropped by 24 per\u00ad\ncent.",
        ).support_signal
        == "grounded"
    )

    toks_lat = tokenize_academic_terms(
        "M\u00fcller's na\u00efve r\u00e9sum\u00e9 on S\u00e3o Paulo"
    )
    assert {"muller", "naive", "resume", "sao", "paulo"}.issubset(set(toks_lat))

    toks_cjk = tokenize_academic_terms("人工智能教育评估研究")
    assert "人工" in toks_cjk and "智能" in toks_cjk and "评估" in toks_cjk
    assert (
        assess_claim_grounding(
            "人工智能显著提高了学习效率。",
            "研究表明人工智能显著提高了学习效率。",
        ).support_signal
        == "grounded"
    )
    assert (
        assess_claim_grounding(
            "人工智能显著提高了学习效率。",
            "海洋气候变化影响了渔业产量。",
        ).support_signal
        == "no_overlap"
    )


def test_numeric_ranges_preserve_positive_upper_bounds_and_keep_unary_negatives() -> None:
    """Range hyphens never invert upper bounds while true unary minus signs remain negative."""
    from essay_writer.domain.source_relevance import (
        assess_claim_grounding,
        extract_key_numeric_facts,
    )

    assert extract_key_numeric_facts("Rates ranged from 10%-20%.") == ("10%", "20%")
    assert extract_key_numeric_facts("Rates ranged from 10% - 20%.") == ("10%", "20%")
    assert extract_key_numeric_facts("Funding ranged from $1.5M - $3.0M.") == ("$2m", "$3m")
    assert extract_key_numeric_facts("Funding ranged from $1.5M-$3.0M.") == ("$2m", "$3m")
    assert extract_key_numeric_facts("Savings ranged from 50 USD - 100 USD.") == ("$50", "$100")
    assert extract_key_numeric_facts("Output dropped -3.2% and -$100.") == ("-3%", "-$100")
    assert extract_key_numeric_facts("In 2024 -3.4% was recorded.") == ("-3%",)
    assert extract_key_numeric_facts("Losses ranged from -10% - -5%.") == ("-10%", "-5%")

    assert (
        assess_claim_grounding(
            "Rates ranged from 10% to 20%.", "Rates ranged from 10%-20%."
        ).support_signal
        == "grounded"
    )
    assert (
        assess_claim_grounding(
            "Funding ranged from $1.5M to $3.0M.",
            "Funding ranged from $1.5M - $3.0M.",
        ).support_signal
        == "grounded"
    )

    t0 = time.process_time()
    assert extract_key_numeric_facts(")-1% " * 20_000) == ("-1%",)
    elapsed = time.process_time() - t0
    assert elapsed < 2.0, f"Repeated signed percentage extraction took {elapsed:.3f}s"
