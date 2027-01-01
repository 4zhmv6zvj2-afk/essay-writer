"""Offline tests for Tier 1 PR 4a: pure study-quality classifier and free OpenAlex snowballing."""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from helpers import json_url_response

from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    WordBand,
)
from essay_writer.domain.study_quality import assess_study_quality
from essay_writer.mcp.schemas import WRITER_TOOL_SPECS
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.research import openalex_parse, safe_url, snowball
from essay_writer.store.sequence_db import SequenceStore


def _make_contract() -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate urban transit fare policy.",
        word_band=WordBand(target_words=1500, min_words=1350, max_words=1650),
        cover_spec=CoverSpec(required_fields=(), anonymous_marking=True),
        required_headings=("Introduction", "Discussion", "Conclusion"),
        rubric_criteria=(),
        gather_floor=1,
    )


def _seed_sequence(workspace: Path, module: str = "TRN4010") -> tuple[str, SequenceStore]:
    seq_id = f"{module}-1"
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(_make_contract(), actor="student")
    return seq_id, store


# ---------------------------------------------------------------------------
# 1. Pure Zero-I/O Study-Quality Classifier (domain/study_quality.py)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "text", "expected_type", "expected_tier"),
    [
        (
            "A Systematic Review and Meta-Analysis of Fare-Free Public Transit",
            "Following PRISMA guidelines we pooled 38 studies across Europe.",
            "systematic_review",
            "high",
        ),
        (
            "Fare Subsidies and Commuting Behaviour",
            "Participants (n = 412) were randomly assigned to treatment or control in a randomised controlled trial.",
            "rct",
            "high",
        ),
        (
            "Long-Term Ridership Shifts After Bus Rapid Transit",
            "Using a staggered rollout difference-in-differences cohort study of 5,172 commuters over five years.",
            "longitudinal_or_cohort",
            "moderate",
        ),
        (
            "Public Attitudes Toward Congestion Pricing",
            "A cross-sectional survey with logistic regression analysis examined N = 240 participants.",
            "survey_or_empirical",
            "moderate",
        ),
        (
            "Depot Voices in Regional Rail",
            "We conducted 24 semi-structured interviews and thematic analysis in a single-city case study.",
            "qualitative_or_case",
            "exploratory",
        ),
        (
            "Rethinking Urban Mobility: A Research Roadmap",
            "This position paper outlines key conceptual debates in metropolitan transport.",
            "commentary_or_review",
            "commentary",
        ),
        (
            "Notes on Regional Bus Corridors",
            "Municipal authorities balance operating budgets against peak capacity constraints.",
            "unspecified",
            "exploratory",
        ),
    ],
)
def test_study_quality_classifies_all_seven_designs(
    title: str,
    text: str,
    expected_type: str,
    expected_tier: str,
) -> None:
    res = assess_study_quality(title=title, text=text, year="2023", cited_by_count=85)
    assert res["study_type"] == expected_type
    assert res["evidence_tier"] == expected_tier
    assert res["year"] == 2023
    assert res["cited_by_count"] == 85
    assert res["study_type_label"]
    assert res["plain_english"].startswith(res["study_type_label"])


def test_study_quality_sample_size_extraction_and_negative_guards() -> None:
    # Explicit n = with comma formatting
    r1 = assess_study_quality(
        title="Transit Study",
        text="Our longitudinal panel (n = 5,172) tracked commuter mode share.",
    )
    assert r1["sample_size"] == 5172
    assert r1["sample_size_label"] == "n = 5,172"
    assert "(n = 5,172)" in r1["plain_english"]

    # Explicit N = with unit noun
    r2 = assess_study_quality(
        title="Transit Survey",
        text="An online survey recruited N = 240 participants across three regions.",
    )
    assert r2["sample_size"] == 240
    assert r2["sample_size_label"] == "n = 240 participants"

    # Unit-based count with adjective modifiers
    r3 = assess_study_quality(
        title="Campus Commuting",
        text="Questionnaire responses from 120 undergraduate students informed the regression model.",
    )
    assert r3["sample_size"] == 120
    assert r3["sample_size_label"] == "120 students"

    # Negative guards: years, tiny numbers, page references, and mastheads must NOT falsely match
    neg = assess_study_quality(
        title="Bus Corridors in 2024",
        text=(
            "Editorial Board: Jane Doe. Published in 2024. "
            "In 2024 students faced timetable changes. "
            "2023 studies show varied outcomes. "
            "See page 120 participants table for n = 1 and n = 2 formulas. "
            "Two pilots involved 2 students across 2 cities."
        ),
    )
    assert neg["study_type"] == "unspecified"
    assert neg["sample_size"] is None
    assert neg["sample_size_label"] is None

    # Commentary title discussing an RCT in body text stays commentary_or_review
    commentary = assess_study_quality(
        title="Commentary on the 2024 Randomised Controlled Trial of Fare-Free Buses",
        text="The earlier randomised controlled trial (n = 500) raised questions for municipal finance.",
    )
    assert commentary["study_type"] == "commentary_or_review"
    assert commentary["evidence_tier"] == "commentary"

    # Boolean year / cited_by_count ignored cleanly
    weird = assess_study_quality(
        title="Transit Notes",
        year=True,  # type: ignore[arg-type]
        cited_by_count=False,  # type: ignore[arg-type]
    )
    assert weird["year"] is None
    assert weird["cited_by_count"] is None


def test_study_quality_rejects_author_affiliation_and_singular_unit_false_positives() -> None:
    for affiliation in (
        "7 School of Built Environment, UNSW Sydney",
        "3 Vocational School of Technical Sciences, Ankara University",
        "7 Schools of Built Environment, UNSW Sydney",
        "5 hospital administrative division",
        "n = 7 school of engineering",
    ):
        res = assess_study_quality(title="Concrete Durability Study", text=affiliation)
        assert res["sample_size"] is None, affiliation
        assert res["sample_size_label"] is None, affiliation

    valid_cases = (
        ("We reviewed 61 peer-reviewed articles on recycled concrete.", 61, "61 articles"),
        ("Fieldwork covered 12 schools across the metropolitan region.", 12, "12 schools"),
        ("The final sample included n = 7 schools in the district.", 7, "n = 7 schools"),
        ("An online survey recruited 240 participants.", 240, "240 participants"),
        ("We interviewed 12 school children about cycling routes.", 12, "12 children"),
    )
    for text, expected_size, expected_label in valid_cases:
        res = assess_study_quality(title="Empirical Study", text=text)
        assert res["sample_size"] == expected_size, text
        assert res["sample_size_label"] == expected_label, text


def test_study_quality_redos_linear_on_50k_chars() -> None:
    adversarial_inputs = [
        ("n = " * 12_500) + "!",
        ("1 " * 25_000) + "students",
        ("a-" * 25_000) + "participants",
        ("2024 " * 10_000) + "editorial board " * 500,
        ("x" * 50_000),
    ]
    for payload in adversarial_inputs:
        t0 = time.process_time()
        res = assess_study_quality(title="Adversarial Paper", text=payload)
        elapsed = time.process_time() - t0
        assert elapsed < 0.5, f"assess_study_quality took {elapsed:.3f}s on 50k input"
        assert "study_type" in res


# ---------------------------------------------------------------------------
# 2. Free OpenAlex Citation Snowballing (research/resolvers.py)
# ---------------------------------------------------------------------------


def test_openalex_snowball_fixture_mode_and_invalid_dois_make_zero_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def _forbid_network(*args: Any, **kwargs: Any) -> Any:
        calls.append(str(args))
        raise AssertionError("network must not be called")

    monkeypatch.setattr(safe_url, "open_url", _forbid_network)

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    res_fixture = snowball.openalex_snowball(["10.1000/seed-1"])
    assert res_fixture["mode"] == "fixture"
    assert res_fixture["prior_classics"] == []
    assert res_fixture["later_responses"] == []
    assert res_fixture["requests_made"] == 0
    assert calls == []

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "weird")
    res_weird = snowball.openalex_snowball(["10.1000/seed-1"])
    assert res_weird["mode"] == "weird"
    assert res_weird["prior_classics"] == []
    assert res_weird["later_responses"] == []
    assert res_weird["requests_made"] == 0
    assert calls == []

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    res_bad = snowball.openalex_snowball(
        [
            "../../10.1000/evil",
            "10.1000/abc?foo=1",
            "not-a-doi",
            "https://evil.example.invalid/10.1000/abc",
        ]
    )
    assert res_bad["seed_dois"] == []
    assert res_bad["requests_made"] == 0
    assert calls == []


def test_openalex_snowball_happy_path_filters_retracted_seeds_and_dedupes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    recorded_urls: list[tuple[str, frozenset[str] | None]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        recorded_urls.append((url, kwargs.get("allowed_hosts")))
        parsed = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path.endswith("/10.1000/seed-a"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W100",
                    "doi": "https://doi.org/10.1000/seed-a",
                    "title": "Seed Paper A",
                    "publication_year": 2021,
                    "cited_by_count": 120,
                    "referenced_works": [
                        "https://openalex.org/W10",
                        "https://openalex.org/W11",
                        "https://openalex.org/W12",
                        "https://openalex.org/W100",  # self-ref must be excluded
                        "not-a-valid-work-id",
                    ],
                    "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W100",
                    "is_retracted": False,
                },
            )
        if parsed.path.endswith("/10.1000/seed-b"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W200",
                    "doi": "https://doi.org/10.1000/seed-b",
                    "title": "Seed Paper B",
                    "publication_year": 2022,
                    "cited_by_count": 60,
                    "referenced_works": [
                        "https://openalex.org/W10",  # overlapping classic
                        "https://openalex.org/W13",
                    ],
                    "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W200",
                    "is_retracted": False,
                },
            )
        filt = (qs.get("filter") or [""])[0]
        if filt.startswith("openalex:"):
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W10",
                            "doi": "https://doi.org/10.1000/classic-rct",
                            "title": "Foundational Randomised Controlled Trial of Transit Subsidies",
                            "publication_year": 2015,
                            "cited_by_count": 480,
                            "authorships": [
                                {"author": {"display_name": "Alice Smith"}},
                                {"author": {"display_name": "Bob Jones"}},
                            ],
                            "primary_location": {
                                "source": {"display_name": "Journal of Urban Economics"}
                            },
                            "best_oa_location": {"pdf_url": "https://example.org/classic-rct.pdf"},
                            "open_access": {"is_oa": True, "oa_url": "https://example.org/oa"},
                            "is_retracted": False,
                            "abstract_inverted_index": {
                                "A": [0],
                                "randomised": [1],
                                "controlled": [2],
                                "trial": [3],
                                "with": [4],
                                "n": [5],
                                "=": [6],
                                "650": [7],
                                "commuters.": [8],
                            },
                        },
                        {
                            "id": "https://openalex.org/W11",
                            "doi": "https://doi.org/10.1000/retracted-classic",
                            "title": "Retracted Classic Paper",
                            "publication_year": 2014,
                            "cited_by_count": 900,
                            "is_retracted": True,
                        },
                        {
                            # Seed paper returned inside batch must be excluded
                            "id": "https://openalex.org/W200",
                            "doi": "https://doi.org/10.1000/seed-b",
                            "title": "Seed Paper B",
                            "publication_year": 2022,
                            "cited_by_count": 60,
                            "is_retracted": False,
                        },
                        {
                            "id": "https://openalex.org/W12",
                            "doi": "https://doi.org/10.1000/classic-meta",
                            "title": "Systematic Review of Fare Elasticity",
                            "publication_year": 2018,
                            "cited_by_count": 310,
                            "authorships": [{"author": {"display_name": "Carol Lee"}}],
                            "primary_location": {"source": {"display_name": "Transport Policy"}},
                            "best_oa_location": {"pdf_url": "javascript:alert(1)"},
                            "open_access": {"is_oa": False, "oa_url": None},
                            "is_retracted": False,
                        },
                    ]
                },
            )
        if filt == "cites:W100":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W301",
                            "doi": "https://doi.org/10.1000/critique-2024",
                            "title": "Longitudinal Critique of Fare-Free Transit",
                            "publication_year": 2024,
                            "cited_by_count": 45,
                            "authorships": [{"author": {"display_name": "Dana Patel"}}],
                            "primary_location": {
                                "source": {"display_name": "Transportation Research Part A"}
                            },
                            "open_access": {
                                "is_oa": True,
                                "oa_url": "https://example.org/critique-2024.pdf",
                            },
                            "is_retracted": False,
                            "abstract_inverted_index": {
                                "Longitudinal": [0],
                                "cohort": [1],
                                "study": [2],
                                "of": [3],
                                "3,400": [4],
                                "households.": [5],
                            },
                        },
                        {
                            "id": "https://openalex.org/W302",
                            "doi": "https://doi.org/10.1000/retracted-later",
                            "title": "Retracted Response",
                            "publication_year": 2024,
                            "cited_by_count": 99,
                            "is_retracted": True,
                        },
                    ]
                },
            )
        if filt == "cites:W200":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            # Duplicate of W301 across seeds must be deduplicated
                            "id": "https://openalex.org/W301",
                            "doi": "https://doi.org/10.1000/critique-2024",
                            "title": "Longitudinal Critique of Fare-Free Transit",
                            "publication_year": 2024,
                            "cited_by_count": 45,
                            "is_retracted": False,
                        },
                        {
                            "id": "https://openalex.org/W303",
                            "doi": "https://doi.org/10.1000/position-2025",
                            "title": "Position Paper on Equitable Transit Finance",
                            "publication_year": 2025,
                            "cited_by_count": 12,
                            "authorships": [{"author": {"display_name": "Evan Brooks"}}],
                            "primary_location": {"source": {"display_name": "Cities"}},
                            "is_retracted": False,
                        },
                    ]
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    res = snowball.openalex_snowball(
        ["https://doi.org/10.1000/seed-a", "10.1000/seed-b", "10.1000/seed-a"],
        max_prior=5,
        max_later=5,
    )

    # 2 seed calls + 1 backward batch + 2 forward calls = 5 requests (<= 6)
    assert res["requests_made"] == 5
    assert res["errors"] == []
    assert all(hosts == frozenset({"api.openalex.org"}) for _u, hosts in recorded_urls)

    # Backward classics: retracted W11 and seed W200 excluded, sorted by citations desc
    prior = res["prior_classics"]
    assert [p["doi"] for p in prior] == ["10.1000/classic-rct", "10.1000/classic-meta"]
    assert prior[0]["authors"] == ["Alice Smith", "Bob Jones"]
    assert prior[0]["journal"] == "Journal of Urban Economics"
    assert prior[0]["oa_pdf_url"] == "https://example.org/classic-rct.pdf"
    assert prior[0]["study_quality"]["study_type"] == "rct"
    assert prior[0]["study_quality"]["sample_size"] == 650
    assert prior[1]["oa_pdf_url"] is None  # javascript: URL rejected
    assert prior[1]["study_quality"]["study_type"] == "systematic_review"

    # Forward responses: retracted W302 excluded, duplicate W301 deduplicated
    later = res["later_responses"]
    assert [p["doi"] for p in later] == ["10.1000/critique-2024", "10.1000/position-2025"]
    assert later[0]["oa_pdf_url"] == "https://example.org/critique-2024.pdf"
    assert later[0]["study_quality"]["study_type"] == "longitudinal_or_cohort"
    assert later[0]["study_quality"]["sample_size"] == 3400
    assert later[1]["study_quality"]["study_type"] == "commentary_or_review"


def test_openalex_snowball_ssrf_host_pinning_request_cap_and_secret_scrubbing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-super-secret-token-7777")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "student-secret@example.org")
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    hostile_cited_by_urls = [
        "https://evil.example.invalid/works?filter=cites:W1",
        "http://api.openalex.org/works?filter=cites:W1",
        "https://api.openalex.org.evil.example.invalid/works?filter=cites:W1",
        "https://api.openalex.org@example.invalid/works?filter=cites:W1",
        "http://127.0.0.1:8080/works?filter=cites:W1",
        "https://api.openalex.org/../../secret?filter=cites:W1",
        "https://api.openalex.org/works",  # missing filter
    ]
    for hostile in hostile_cited_by_urls:
        assert (
            openalex_parse.validated_openalex_cited_by_url(
                hostile,
                per_page=10,
                api_key="oa-super-secret-token-7777",
            )
            is None
        ), hostile

    # Verify hostile cited_by_api_url returned by seed JSON is NEVER fetched and errors scrub secrets
    requested_urls: list[str] = []
    seen_fetch_opts: list[tuple[float | None, int | None]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        requested_urls.append(url)
        seen_fetch_opts.append((kwargs.get("deadline_seconds"), kwargs.get("max_attempts")))
        parsed = urllib.parse.urlsplit(url)
        if parsed.path.endswith("/10.1000/s1"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W1",
                    "doi": "https://doi.org/10.1000/s1",
                    "title": "<jats:b>Seed\u202e\x00 1</jats:b> " + ("T" * 2500),
                    "publication_year": 2020,
                    "cited_by_count": 50,
                    "referenced_works": ["https://openalex.org/W9"],
                    "cited_by_api_url": "https://evil.example.invalid/steal?filter=cites:W1",
                    "is_retracted": False,
                },
            )
        if parsed.path.endswith("/10.1000/s2"):
            raise safe_url.GaveUp(
                "failed for api_key=oa-super-secret-token-7777 and student-secret@example.org"
            )
        if parsed.path.endswith("/10.1000/s3"):
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W3",
                    "doi": "https://doi.org/10.1000/s3",
                    "title": "Seed 3",
                    "publication_year": 2021,
                    "cited_by_count": 40,
                    "referenced_works": ["https://openalex.org/W8"],
                    "cited_by_api_url": "https://api.openalex.org/works?filter=cites:W3&api_key=injected",
                    "is_retracted": False,
                },
            )
        return json_url_response(url, {"results": []})

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    # Pass 5 DOIs -> capped to 3 seeds, total requests strictly <= 6
    res = snowball.openalex_snowball(
        ["10.1000/s1", "10.1000/s2", "10.1000/s3", "10.1000/s4", "10.1000/s5"]
    )
    assert len(res["seed_dois"]) == 3
    assert res["requests_made"] <= 6
    assert all(urllib.parse.urlsplit(u).hostname == "api.openalex.org" for u in requested_urls)
    assert all("evil.example.invalid" not in u for u in requested_urls)
    assert all("injected" not in u for u in requested_urls)
    assert seen_fetch_opts
    assert all(opts == (snowball._SNOWBALL_LOOKUP_TIMEOUT, 1) for opts in seen_fetch_opts)
    seed_title = res["seeds"][0]["title"]
    assert "<jats:" not in seed_title and "\u202e" not in seed_title and "\x00" not in seed_title
    assert len(seed_title) <= 2000

    # Error messages must scrub secrets and note the skipped untrusted cited_by_api_url
    joined_errors = "\n".join(res["errors"])
    assert "oa-super-secret-token-7777" not in joined_errors
    assert "student-secret@example.org" not in joined_errors
    assert "outside api.openalex.org" in joined_errors


# ---------------------------------------------------------------------------
# 3. MCP Tool & Schema Wiring (mcp/schemas.py + mcp/tool_research.py)
# ---------------------------------------------------------------------------


def test_essay_research_schema_includes_snowball_action_and_parameters() -> None:
    spec = next(tool for tool in WRITER_TOOL_SPECS if tool.name == "essay_research")
    props = spec.input_schema["properties"]
    assert "snowball" in props["action"]["enum"]
    for param in ("seed_dois", "source_ids", "max_prior", "max_later"):
        assert param in props


def test_mcp_open_source_save_evidence_and_snowball_wiring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    seq_id, store = _seed_sequence(ws, module="TRN4020")

    # Stage a readable downloaded source file under uploads/TRN4020/
    upload_dir = ws / "uploads" / "TRN4020"
    upload_dir.mkdir(parents=True)
    paper_file = upload_dir / "smith-2023.txt"
    paper_file.write_text(
        "Bus Subsidy Trial in Northern Cities\n\n"
        "We conducted a randomised controlled trial (n = 412) measuring commuter bus uptake.\n"
        "Subsidies raised off-peak ridership by 18 percent over six months.\n",
        encoding="utf-8",
    )

    # 1. open_source returns study_quality in data without mutating disk
    opened_res = dispatch_writer_tool(
        "essay_research",
        {"action": "open_source", "essay_id": seq_id, "locator": "uploads/TRN4020/smith-2023.txt"},
    )
    opened_payload = opened_res.structured_content
    assert opened_payload is not None and opened_payload["ok"] is True
    sq = opened_payload["data"]["study_quality"]
    assert sq["study_type"] == "rct"
    assert sq["evidence_tier"] == "high"
    assert sq["sample_size"] == 412

    # 2. snowball with no saved evidence and no seed_dois returns calm plain-English guidance
    empty_sb = dispatch_writer_tool(
        "essay_research",
        {"action": "snowball", "essay_id": seq_id},
    )
    empty_payload = empty_sb.structured_content
    assert empty_payload is not None and empty_payload["ok"] is True
    assert empty_payload["data"]["seed_dois"] == []
    assert "DOI" in empty_payload["summary"]

    # 3. save_evidence returns study_quality_by_id without altering EvidenceRecord schema
    save_res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Bus Subsidy Trial in Northern Cities",
                    "authors": ["Smith, A."],
                    "year": "2023",
                    "doi": "10.1000/smith.2023",
                    "locator": "uploads/TRN4020/smith-2023.txt",
                    "quotes": [
                        "Subsidies raised off-peak ridership by 18 percent over six months."
                    ],
                    "key_findings": ["Randomised controlled trial (n = 412) increased ridership."],
                }
            ],
        },
    )
    save_payload = save_res.structured_content
    assert save_payload is not None and save_payload["ok"] is True
    sq_map = save_payload["data"]["study_quality_by_id"]
    assert "S1" in sq_map
    assert sq_map["S1"]["study_type"] == "rct"
    assert sq_map["S1"]["sample_size"] == 412

    # 4. snowball auto-resolves DOIs from saved evidence when seed_dois is omitted
    seen_seed_calls: list[list[str]] = []

    def _stub_snowball(
        seed_dois: Any,
        *,
        max_prior: int = 8,
        max_later: int = 8,
        **_extra: Any,
    ) -> dict[str, Any]:
        seen_seed_calls.append(list(seed_dois))
        return {
            "mode": "live",
            "seed_dois": list(seed_dois),
            "seeds": [{"doi": seed_dois[0], "title": "Bus Subsidy Trial in Northern Cities"}],
            "prior_classics": [
                {
                    "title": "Classic Transit Economics",
                    "authors": ["Vickrey, W."],
                    "year": 1969,
                    "doi": "10.1000/vickrey.1969",
                    "journal": "AER",
                    "cited_by_count": 2000,
                    "oa_pdf_url": None,
                    "study_quality": assess_study_quality(title="Classic Transit Economics"),
                }
            ],
            "later_responses": [],
            "requests_made": 3,
            "errors": [],
        }

    monkeypatch.setattr("essay_writer.mcp.server_vnext.openalex_snowball", _stub_snowball)

    auto_sb = dispatch_writer_tool(
        "essay_research",
        {"action": "snowball", "essay_id": seq_id, "max_prior": 4, "max_later": 4},
    )
    auto_payload = auto_sb.structured_content
    assert auto_payload is not None and auto_payload["ok"] is True
    assert seen_seed_calls[-1] == ["10.1000/smith.2023"]
    assert len(auto_payload["data"]["prior_classics"]) == 1

    # 5. snowball respects source_ids filtering (including leading @)
    store.save_evidence(
        EvidenceCatalog(
            records=(
                *store.load_evidence().records,  # type: ignore[union-attr]
                EvidenceRecord(
                    source_id="S2",
                    title="Second Paper",
                    authors=("Jones, B.",),
                    year="2024",
                    doi="10.1000/jones.2024",
                    locator="uploads/TRN4020/smith-2023.txt",
                    file_sha256=store.load_evidence().records[0].file_sha256,  # type: ignore[union-attr]
                ),
            )
        ),
        actor="assistant",
    )
    filtered_sb = dispatch_writer_tool(
        "essay_research",
        {"action": "snowball", "essay_id": seq_id, "source_ids": ["@S2"]},
    )
    filtered_payload = filtered_sb.structured_content
    assert filtered_payload is not None and filtered_payload["ok"] is True
    assert seen_seed_calls[-1] == ["10.1000/jones.2024"]


def test_snowball_fetch_json_handles_huge_json_integer(monkeypatch: pytest.MonkeyPatch) -> None:
    huge_json = b'{"n": ' + (b"9" * 5000) + b"}"
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda _url, **_kw: safe_url.Response(200, {}, huge_json),
    )
    payload, err = snowball._snowball_fetch_json("https://api.openalex.org/works/W12345")
    assert payload is None
    assert err is not None


def test_openalex_oa_url_rejects_bidi_and_unsafe_chars() -> None:
    for bidi_char in ("\u202e", "\u200e", "\u2066", "\x0b"):
        bad_url = f"https://example.org/paper{bidi_char}.pdf"
        work = {
            "open_access": {"oa_url": bad_url},
            "best_oa_location": {"pdf_url": bad_url, "is_oa": True},
            "primary_location": {"landing_page_url": bad_url},
        }
        assert openalex_parse._is_safe_oa_url(bad_url) is False
        assert openalex_parse.openalex_oa_pdf_url(work) is None
        assert openalex_parse.openalex_oa_url(work) is None
        assert openalex_parse.openalex_oa_urls(work) == {}


def test_record_from_openalex_work_scrubs_secrets_before_truncation() -> None:
    secret = "OA_SECRET_TOKEN_XYZ_123456"
    # Place the secret straddling MAX_REGISTRY_FIELD_CHARS (500) and MAX_REGISTRY_TITLE_CHARS (2000).
    field_prefix = "A" * 490
    title_prefix = "T" * 1990
    work = {
        "doi": f"10.1000/{'x' * 485}{secret}",
        "title": f"{title_prefix}{secret}tail",
        "display_name": f"{title_prefix}{secret}disp",
        "type_crossref": f"{'b' * 190}{secret}type",
        "publication_date": f"2024-01-01 {secret}",
        "primary_location": {
            "source": {
                "abbreviated_title": f"{'s' * 190}{secret}abbr",
                "issn_l": f"{secret}",
                "issn": [f"1234-{secret}", "1234-5678"],
                "host_organization_name": f"{'h' * 190}{secret}org",
            }
        },
    }
    rec = openalex_parse.record_from_openalex_work(work, extra_secrets=(secret,))
    assert rec
    partial = secret[:10]
    checked_fields = 0
    for field, value in rec.items():
        if isinstance(value, str):
            checked_fields += 1
            assert secret not in value, f"{field} leaked full secret"
            assert partial not in value, f"{field} leaked truncated secret prefix"
    assert checked_fields > 0

    # Also cover display_name and type fallbacks plus issn element scrubbing before selection.
    fallback_work = {
        "display_name": f"{title_prefix}{secret}disp",
        "type": f"{'t' * 190}{secret}fallback",
        "primary_location": {
            "source": {
                "issn": [f"{'1' * 190}{secret}", "9876-5432"],
                "host_organization_name": f"{field_prefix}{secret}",
            }
        },
    }
    rec2 = openalex_parse.record_from_openalex_work(fallback_work, extra_secrets=(secret,))
    assert rec2
    checked_fallback = 0
    for field, value in rec2.items():
        if isinstance(value, str):
            checked_fallback += 1
            assert secret not in value, f"fallback {field} leaked full secret"
            assert partial not in value, f"fallback {field} leaked truncated secret prefix"
    assert checked_fallback > 0
