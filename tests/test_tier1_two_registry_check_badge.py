"""Offline tests for Tier 1 PR 4b: two-registry existence check and provenance badges."""

from __future__ import annotations

import json
import threading
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from helpers import json_url_response, make_standard_pdf

from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    ManuscriptIR,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine import evidence_verify
from essay_writer.engine.gates import run_unified_gates
from essay_writer.engine.research_ops import ResearchProviders, save_verified_evidence
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.research import openalex_parse, resolvers, safe_url
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _make_contract() -> AssignmentContract:
    return AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Evaluate congestion pricing fairness.",
        word_band=WordBand(target_words=100, min_words=10, max_words=500),
        cover_spec=CoverSpec(required_fields=(), anonymous_marking=True),
        required_headings=("Introduction",),
        rubric_criteria=(),
        gather_floor=1,
    )


def _seed_sequence_with_pdf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "REG4010",
) -> tuple[str, SequenceStore, str]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_id = f"{module}-1"
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(_make_contract(), actor="student")

    pdf_path = sequence_dir(module, 1) / "sources" / "smith-2023.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(
        make_standard_pdf(
            [
                [
                    "1",
                    "Urban Congestion Pricing in Practice",
                    "Peak cordon tolls lowered central car volume by eighteen percent.",
                ],
                [
                    "2",
                    "Dedicated revenue transfers expanded early-morning regional bus frequencies.",
                ],
            ]
        )
    )
    return seq_id, store, "sources/smith-2023.pdf"


# ---------------------------------------------------------------------------
# 1. check_two_registry_existence (research/resolvers.py)
# ---------------------------------------------------------------------------


def test_two_registry_confirms_crossref_and_openalex_and_stops_early(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    seen_calls: list[dict[str, Any]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        seen_calls.append(
            {
                "url": url,
                "allowed_hosts": kwargs.get("allowed_hosts"),
                "timeout": kwargs.get("timeout"),
                "max_attempts": kwargs.get("max_attempts"),
            }
        )
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url,
                {
                    "status": "ok",
                    "message": {
                        "DOI": "10.1000/smith.2023",
                        "title": ["Urban Congestion Pricing in Practice"],
                    },
                },
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W12345",
                    "doi": "https://doi.org/10.1000/smith.2023",
                    "title": "Urban Congestion Pricing in Practice",
                    "publication_year": 2023,
                    "is_retracted": False,
                },
            )
        raise AssertionError(f"Semantic Scholar must not be called after 2 hits: {url}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    res = resolvers.check_two_registry_existence(
        doi="https://doi.org/10.1000/smith.2023",
        title="Urban Congestion Pricing in Practice",
        year=2023,
        timeout_seconds=4.0,
    )

    assert res["checked_registries"] == ["Crossref", "OpenAlex"]
    assert res["confirmed_registries"] == ["Crossref", "OpenAlex"]
    assert res["two_of_three_confirmed"] is True
    assert res["retracted_by_registry"] is False
    assert res["offline_skipped"] is False
    assert res["badge"] == "Confirmed in Crossref + OpenAlex"
    assert len(seen_calls) == 2
    assert {
        (urllib.parse.urlsplit(call["url"]).hostname, call["allowed_hosts"]) for call in seen_calls
    } == {
        ("api.crossref.org", frozenset({"api.crossref.org"})),
        ("api.openalex.org", frozenset({"api.openalex.org"})),
    }
    assert all(call["timeout"] == 4.0 for call in seen_calls)
    assert all(call["max_attempts"] == 1 for call in seen_calls)


def test_two_registry_falls_through_to_semantic_scholar_for_second_hit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    hosts_called: list[tuple[str | None, frozenset[str] | None]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        hosts_called.append((host, kwargs.get("allowed_hosts")))
        if host == "api.crossref.org":
            return json_url_response(url, {"status": "not-found"}, status=404)
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W999",
                    "doi": "https://doi.org/10.1000/oa-s2",
                    "title": "Regional Rail Electrification",
                    "is_retracted": False,
                },
            )
        if host == "api.semanticscholar.org":
            return json_url_response(
                url,
                {
                    "paperId": "abc123",
                    "title": "Regional Rail Electrification",
                    "year": 2024,
                    "externalIds": {"DOI": "10.1000/oa-s2"},
                },
            )
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    res = resolvers.check_two_registry_existence(doi="10.1000/oa-s2")
    assert res["checked_registries"] == ["Crossref", "OpenAlex", "Semantic Scholar"]
    assert res["confirmed_registries"] == ["OpenAlex", "Semantic Scholar"]
    assert res["two_of_three_confirmed"] is True
    assert res["badge"] == "Confirmed in OpenAlex + Semantic Scholar"
    assert len(hosts_called) == 3
    assert set(hosts_called[:2]) == {
        ("api.crossref.org", frozenset({"api.crossref.org"})),
        ("api.openalex.org", frozenset({"api.openalex.org"})),
    }
    assert hosts_called[2] == (
        "api.semanticscholar.org",
        frozenset({"api.semanticscholar.org"}),
    )


def test_two_registry_single_hit_zero_hits_and_429_timeout_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    # 1-of-3: OpenAlex confirms, Crossref 503, Semantic Scholar 429 rate-limit
    def _one_hit(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(url, {"message": "service unavailable"}, status=503)
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W42",
                    "doi": "https://doi.org/10.1000/single-hit",
                    "title": "Single Registry Paper",
                    "is_retracted": False,
                },
            )
        if host == "api.semanticscholar.org":
            return json_url_response(url, {"message": "Too Many Requests"}, status=429)
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _one_hit)
    res_one = resolvers.check_two_registry_existence(doi="10.1000/single-hit")
    assert res_one["confirmed_registries"] == ["OpenAlex"]
    assert res_one["two_of_three_confirmed"] is False
    assert res_one["offline_skipped"] is False
    assert res_one["badge"] == "Only found in OpenAlex — double-check this source"

    # 0-of-3: Crossref timeout, OpenAlex GaveUp, Semantic Scholar 429 GaveUp
    def _zero_hits(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            raise TimeoutError("timed out")
        if host == "api.openalex.org":
            raise safe_url.GaveUp("The look-up service failed.")
        if host == "api.semanticscholar.org":
            raise safe_url.GaveUp("The look-up is busy.")
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _zero_hits)
    res_zero = resolvers.check_two_registry_existence(doi="10.1000/ghost-paper")
    assert res_zero["checked_registries"] == ["Crossref", "OpenAlex", "Semantic Scholar"]
    assert res_zero["confirmed_registries"] == []
    assert res_zero["two_of_three_confirmed"] is False
    assert res_zero["offline_skipped"] is False
    assert res_zero["badge"] == "Not confirmed in public registries — verify this source manually"


@pytest.mark.parametrize("mode", ["fixture", "off", "weird"])
def test_two_registry_fixture_and_off_modes_make_zero_http_calls(
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network must not be called in non-live resolver modes")

    monkeypatch.setattr(safe_url, "open_url", _forbid)

    res = resolvers.check_two_registry_existence(
        doi="10.1000/smith.2023",
        title="Urban Congestion Pricing in Practice",
        year="2023",
    )
    assert res["offline_skipped"] is True
    assert res["checked_registries"] == []
    assert res["confirmed_registries"] == []
    assert res["two_of_three_confirmed"] is False
    assert res["retracted_by_registry"] is False
    assert res["badge"] == "Registry check skipped offline"


def test_two_registry_rejects_doi_traversal_and_falls_back_to_title_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    requested_urls: list[str] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        requested_urls.append(url)
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url,
                {
                    "message": {
                        "items": [
                            {
                                "DOI": "10.1000/real-title",
                                "title": ["Transit Equity in Metropolitan Regions"],
                                "issued": {"date-parts": [[2022]]},
                            }
                        ]
                    }
                },
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W55",
                            "doi": "https://doi.org/10.1000/real-title",
                            "title": "Transit Equity in Metropolitan Regions",
                            "publication_year": 2022,
                            "is_retracted": False,
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    # Malformed / traversal DOIs with no title -> zero network calls
    for bad_doi in (
        "../../10.1000/evil",
        "10.1000/foo/../bar",
        "10.1000/abc?injected=1",
        "https://evil.example.invalid/10.1000/abc",
        "not-a-doi",
    ):
        res_bad = resolvers.check_two_registry_existence(doi=bad_doi)
        assert res_bad["confirmed_registries"] == []
        assert res_bad["checked_registries"] == []
    assert requested_urls == []

    # Malformed DOI WITH valid title falls back to title query and never embeds traversal in URL
    res_title = resolvers.check_two_registry_existence(
        doi="../../10.1000/evil",
        title="Transit Equity in Metropolitan Regions",
        year=2022,
    )
    assert res_title["confirmed_registries"] == ["Crossref", "OpenAlex"]
    assert res_title["two_of_three_confirmed"] is True
    assert len(requested_urls) == 2
    assert all(".." not in u and "evil" not in u for u in requested_urls)


def test_two_registry_scrubs_secrets_and_snowball_oa_pdf_rejects_embedded_email(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-token-9999")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "student@example.org")
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    fake_bearer = "sk-" + "testtokenvalue12345678"

    def _fail_with_secrets(url: str, **kwargs: Any) -> safe_url.Response:
        raise safe_url.GaveUp(
            "failed fetching api_key=oa-secret-token-9999 mailto=student@example.org "
            f"Bearer {fake_bearer}"
        )

    monkeypatch.setattr(safe_url, "open_url", _fail_with_secrets)

    res = resolvers.check_two_registry_existence(doi="10.1000/secret-test")
    joined = "\n".join(res.get("errors") or [])
    assert "oa-secret-token-9999" not in joined
    assert "student@example.org" not in joined
    assert fake_bearer not in joined
    assert "[redacted]" in joined

    # openalex_oa_pdf_url rejects URLs carrying embedded emails or secret query params
    clean_work = {"best_oa_location": {"pdf_url": "https://example.org/clean-paper.pdf"}}
    assert openalex_parse.openalex_oa_pdf_url(clean_work) == "https://example.org/clean-paper.pdf"

    email_work = {
        "best_oa_location": {"pdf_url": "https://example.org/paper.pdf?contact=alice@example.org"}
    }
    assert openalex_parse.openalex_oa_pdf_url(email_work) is None

    token_work = {
        "best_oa_location": {
            "pdf_url": "https://example.org/paper.pdf?api_key=oa-secret-token-9999"
        }
    }
    assert (
        openalex_parse.openalex_oa_pdf_url(token_work, extra_secrets=("oa-secret-token-9999",))
        is None
    )


# ---------------------------------------------------------------------------
# 2. build_source_provenance_badge (engine/evidence_verify.py)
# ---------------------------------------------------------------------------


def test_build_source_provenance_badge_combines_registry_and_opened_pdf() -> None:
    pdf_with_quote = EvidenceRecord(
        source_id="S1",
        title="Urban Congestion Pricing in Practice",
        authors=("Smith, J.",),
        year="2023",
        doi="10.1000/smith.2023",
        locator="sources/smith-2023.pdf",
        printed_pages=("1", "2"),
        quotes=("Peak cordon tolls lowered central car volume by eighteen percent.",),
        file_sha256="a" * 64,
    )
    pdf_no_quote = EvidenceRecord(
        source_id="S2",
        title="Regional Bus Frequencies",
        authors=("Jones, K.",),
        year="2022",
        locator="sources/jones-2022.pdf",
        file_sha256="b" * 64,
    )

    two_reg = evidence_verify.build_source_provenance_badge(
        pdf_with_quote,
        {
            "checked_registries": ["Crossref", "OpenAlex"],
            "confirmed_registries": ["Crossref", "OpenAlex"],
            "two_of_three_confirmed": True,
            "retracted_by_registry": False,
            "offline_skipped": False,
            "badge": "Confirmed in Crossref + OpenAlex",
        },
    )
    assert two_reg["status"] == "verified_two_registries"
    assert two_reg["two_of_three_confirmed"] is True
    assert two_reg["quote_verified"] is True
    assert two_reg["badge"] == (
        "Confirmed in Crossref + OpenAlex; PDF opened & quote verified (pp. 1, 2)"
    )

    one_reg = evidence_verify.build_source_provenance_badge(
        pdf_no_quote,
        {
            "checked_registries": ["Crossref", "OpenAlex", "Semantic Scholar"],
            "confirmed_registries": ["OpenAlex"],
            "two_of_three_confirmed": False,
            "retracted_by_registry": False,
            "offline_skipped": False,
            "badge": "Only found in OpenAlex — double-check this source",
        },
    )
    assert one_reg["status"] == "single_registry_warning"
    assert one_reg["badge"] == "Only found in OpenAlex — double-check this source; PDF opened"

    offline_badge = evidence_verify.build_source_provenance_badge(pdf_with_quote, None)
    assert offline_badge["offline_skipped"] is True
    assert (
        offline_badge["badge"]
        == "PDF opened & quote verified (pp. 1, 2) (offline registry check skipped)"
    )


# ---------------------------------------------------------------------------
# 3. MCP save_evidence surfacing, non-blocking fallback, and retraction guard
# ---------------------------------------------------------------------------


def test_save_evidence_surfaces_provenance_badges_and_never_blocks_on_registry_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seq_id, _store, locator = _seed_sequence_with_pdf(tmp_path, monkeypatch, module="REG4020")

    record_payload = {
        "source_id": "S1",
        "title": "Urban Congestion Pricing in Practice",
        "authors": ["Smith, J."],
        "year": "2023",
        "doi": "10.1000/smith.2023",
        "locator": locator,
        "printed_pages": ["1", "2"],
        "quotes": ["Peak cordon tolls lowered central car volume by eighteen percent."],
    }

    # A. Live 2-of-3 confirmed
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    def _confirm_two(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url,
                {"message": {"DOI": "10.1000/smith.2023", "title": ["Urban Congestion Pricing"]}},
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W10",
                    "doi": "https://doi.org/10.1000/smith.2023",
                    "is_retracted": False,
                },
            )
        raise AssertionError("Should stop after 2 registries confirm")

    monkeypatch.setattr(safe_url, "open_url", _confirm_two)
    res_ok = dispatch_writer_tool(
        "essay_research",
        {"action": "save_evidence", "essay_id": seq_id, "records": [record_payload]},
    )
    payload_ok = res_ok.structured_content
    assert payload_ok is not None and payload_ok["ok"] is True
    badges = payload_ok["data"]["provenance_badges_by_id"]
    assert badges["S1"]["two_of_three_confirmed"] is True
    assert badges["S1"]["badge"] == (
        "Confirmed in Crossref + OpenAlex; PDF opened & quote verified (pp. 1, 2)"
    )

    # B. Live all-fail (429 / timeout) -> STILL non-blocking ok=True
    def _all_fail(url: str, **kwargs: Any) -> safe_url.Response:
        raise TimeoutError("registry timed out")

    monkeypatch.setattr(safe_url, "open_url", _all_fail)
    res_timeout = dispatch_writer_tool(
        "essay_research",
        {"action": "save_evidence", "essay_id": seq_id, "records": [record_payload]},
    )
    payload_timeout = res_timeout.structured_content
    assert payload_timeout is not None and payload_timeout["ok"] is True
    timeout_badge = payload_timeout["data"]["provenance_badges_by_id"]["S1"]
    assert timeout_badge["two_of_three_confirmed"] is False
    assert "verify this source manually" in timeout_badge["badge"]
    assert "PDF opened & quote verified (pp. 1, 2)" in timeout_badge["badge"]

    # C. Offline mode -> zero network calls, offline badge surfaced
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("must not call network offline")),
    )
    res_off = dispatch_writer_tool(
        "essay_research",
        {"action": "save_evidence", "essay_id": seq_id, "records": [record_payload]},
    )
    payload_off = res_off.structured_content
    assert payload_off is not None and payload_off["ok"] is True
    off_badge = payload_off["data"]["provenance_badges_by_id"]["S1"]
    assert off_badge["offline_skipped"] is True
    assert "offline registry check skipped" in off_badge["badge"]


def test_save_evidence_propagates_registry_retraction_to_existing_gates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seq_id, store, locator = _seed_sequence_with_pdf(tmp_path, monkeypatch, module="REG4030")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    def _retracted_crossref(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url,
                {
                    "message": {
                        "DOI": "10.1000/retracted.2023",
                        "title": ["Urban Congestion Pricing in Practice"],
                        "updated-by": [
                            {
                                "type": "retraction",
                                "label": "Retraction",
                                "DOI": "10.1000/retraction-notice",
                            }
                        ],
                    }
                },
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W77",
                    "doi": "https://doi.org/10.1000/retracted.2023",
                    "is_retracted": True,
                },
            )
        raise AssertionError("Should stop after 2 hits")

    monkeypatch.setattr(safe_url, "open_url", _retracted_crossref)

    res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing in Practice",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "doi": "10.1000/retracted.2023",
                    "locator": locator,
                    "printed_pages": ["1", "2"],
                    "quotes": ["Peak cordon tolls lowered central car volume by eighteen percent."],
                }
            ],
        },
    )
    payload = res.structured_content
    assert payload is not None and payload["ok"] is True
    badge = payload["data"]["provenance_badges_by_id"]["S1"]
    assert badge["retracted"] is True
    assert badge["retracted_by_registry"] is True
    assert "retracted" in badge["badge"].casefold()

    saved_ev = store.load_evidence()
    assert saved_ev is not None
    assert saved_ev.records[0].retracted is True

    # Existing unified gate enforcement catches the retracted source when cited
    sec = parse_section_markdown(
        "sec-1",
        "Introduction",
        "Tolls reduce car volume [@S1, p. 1].",
    )
    manuscript = ManuscriptIR(
        sequence_id=seq_id,
        revision=1,
        contract_sha256=store.load_contract().content_sha256(),  # type: ignore[union-attr]
        evidence_sha256=saved_ev.content_sha256(),
        title="Congestion Pricing",
        sections=(sec,),
    )
    gate_report = run_unified_gates(
        manuscript,
        contract=store.load_contract(),
        evidence=saved_ev,
    )
    assert gate_report.passed is False
    assert any(f.code == "citation-retracted-source" for f in gate_report.blockers)


def test_two_registry_title_year_guard_and_invalid_timeout_clamping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    seen_timeouts: list[float] = []

    def _fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        seen_timeouts.append(float(kwargs["timeout"]))
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url,
                {
                    "message": {
                        "items": [
                            {
                                "DOI": "10.1000/wrong-year",
                                "title": ["Metropolitan Bus Reliability"],
                                "issued": {"date-parts": [[2018]]},
                            }
                        ]
                    }
                },
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W22",
                            "doi": "https://doi.org/10.1000/wrong-year",
                            "title": "Metropolitan Bus Reliability",
                            "publication_year": 2018,
                            "is_retracted": False,
                        }
                    ]
                },
            )
        if host == "api.semanticscholar.org":
            return json_url_response(
                url,
                {
                    "data": [
                        {
                            "paperId": "p2024",
                            "title": "Metropolitan Bus Reliability",
                            "year": 2024,
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    res = resolvers.check_two_registry_existence(
        title="Metropolitan Bus Reliability",
        year=2024,
        timeout_seconds=-5.0,
    )
    assert res["confirmed_registries"] == ["Semantic Scholar"]
    assert res["two_of_three_confirmed"] is False
    assert res["badge"] == "Only found in Semantic Scholar — double-check this source"
    assert seen_timeouts == [5.0, 5.0, 5.0]


def test_provenance_badge_edge_cases_and_save_evidence_refusal_skips_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Text file, >4 pages, unopened record, and offline retracted record
    txt_rec = EvidenceRecord(
        source_id="S1",
        title="Notes",
        authors=("Lee, C.",),
        year="2023",
        locator="uploads/REG4040/notes.txt",
        printed_pages=("1", "2", "3", "4", "5"),
        quotes=("Key empirical observation.",),
        file_sha256="c" * 64,
    )
    txt_badge = evidence_verify.build_source_provenance_badge(
        txt_rec,
        {
            "confirmed_registries": ["Semantic Scholar", "Crossref"],
            "offline_skipped": False,
        },
    )
    assert txt_badge["confirmed_registries"] == ["Crossref", "Semantic Scholar"]
    assert txt_badge["is_pdf"] is False
    assert (
        txt_badge["badge"]
        == "Confirmed in Crossref + Semantic Scholar; Source file opened & quote verified (pp. 1, 2, 3, ...)"
    )

    retracted_offline = EvidenceRecord(
        source_id="S2",
        title="Retracted Paper",
        authors=("Doe, A.",),
        year="2021",
        locator="sources/retracted.pdf",
        file_sha256="d" * 64,
        retracted=True,
    )
    ret_badge = evidence_verify.build_source_provenance_badge(retracted_offline, None)
    assert ret_badge["status"] == "retracted"
    assert ret_badge["retracted"] is True
    assert ret_badge["retracted_by_registry"] is False
    assert "Retracted source — do not cite" in ret_badge["badge"]

    # Missing file on save_evidence must refuse BEFORE making any registry HTTP call
    seq_id, _store, locator = _seed_sequence_with_pdf(tmp_path, monkeypatch, module="REG4040")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("network must not be called when disk verification fails")
        ),
    )
    refused = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Ghost Paper",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "doi": "10.1000/ghost",
                    "locator": "sources/does-not-exist.pdf",
                }
            ],
        },
    )
    assert refused.structured_content is not None
    assert refused.structured_content["ok"] is False

    # Unexpected exception from check_two_registry_existence must NEVER block valid save_evidence
    monkeypatch.setattr(
        "essay_writer.mcp.server_vnext.check_two_registry_existence",
        lambda **_kw: (_ for _ in ()).throw(RuntimeError("unexpected boom")),
    )
    ok_res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": seq_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Congestion Pricing in Practice",
                    "authors": ["Smith, J."],
                    "year": "2023",
                    "doi": "10.1000/smith.2023",
                    "locator": locator,
                    "printed_pages": ["1"],
                }
            ],
        },
    )
    assert ok_res.structured_content is not None
    assert ok_res.structured_content["ok"] is True
    fallback_badge = ok_res.structured_content["data"]["provenance_badges_by_id"]["S1"]
    assert fallback_badge["offline_skipped"] is True
    assert "PDF opened (p. 1)" in fallback_badge["badge"]


def test_two_registry_runs_crossref_and_openalex_concurrently_with_deterministic_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    # A 2-party barrier proves Crossref and OpenAlex execute concurrently; sequential code deadlocks/breaks.
    confirm_barrier = threading.Barrier(2, timeout=1.5)
    openalex_finished_first = threading.Event()
    hosts_seen: list[str | None] = []

    def _concurrent_confirm(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        hosts_seen.append(host)
        if host == "api.crossref.org":
            confirm_barrier.wait()
            openalex_finished_first.wait(timeout=1.5)
            return json_url_response(
                url,
                {
                    "status": "ok",
                    "message": {
                        "DOI": "10.1000/parallel.2024",
                        "title": ["Parallel Registry Verification"],
                    },
                },
            )
        if host == "api.openalex.org":
            confirm_barrier.wait()
            openalex_finished_first.set()
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W4242",
                    "doi": "https://doi.org/10.1000/parallel.2024",
                    "title": "Parallel Registry Verification",
                    "publication_year": 2024,
                    "is_retracted": False,
                },
            )
        raise AssertionError(f"Semantic Scholar must not be called after 2 hits: {url}")

    monkeypatch.setattr(safe_url, "open_url", _concurrent_confirm)
    res = resolvers.check_two_registry_existence(
        doi="10.1000/parallel.2024",
        title="Parallel Registry Verification",
        year=2024,
    )
    assert res["checked_registries"] == ["Crossref", "OpenAlex"]
    assert res["confirmed_registries"] == ["Crossref", "OpenAlex"]
    assert res["two_of_three_confirmed"] is True
    assert res["requests_made"] == 2
    assert set(hosts_seen) == {"api.crossref.org", "api.openalex.org"}

    # Even when OpenAlex errors before Crossref finishes, errors stay Crossref -> OpenAlex -> S2.
    err_barrier = threading.Barrier(2, timeout=1.5)
    oa_errored = threading.Event()

    def _concurrent_errors(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            err_barrier.wait()
            oa_errored.wait(timeout=1.5)
            return json_url_response(url, {"message": "down"}, status=503)
        if host == "api.openalex.org":
            err_barrier.wait()
            oa_errored.set()
            return json_url_response(url, {"message": "bad gateway"}, status=502)
        if host == "api.semanticscholar.org":
            return json_url_response(url, {"message": "rate limited"}, status=429)
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _concurrent_errors)
    res_err = resolvers.check_two_registry_existence(doi="10.1000/err-order.2024")
    assert res_err["checked_registries"] == ["Crossref", "OpenAlex", "Semantic Scholar"]
    assert res_err["confirmed_registries"] == []
    assert res_err["requests_made"] == 3
    assert res_err["errors"] == [
        "Crossref: HTTP 503.",
        "OpenAlex: HTTP 502.",
        "Semantic Scholar: HTTP 429.",
    ]


def test_save_verified_evidence_parallelizes_and_deduplicates_registry_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    seq_id = "REG4090-1"
    store = SequenceStore(seq_id)
    store.initialize()
    store.save_contract(_make_contract(), actor="student")

    upload_dir = ws / "uploads" / "REG4090"
    upload_dir.mkdir(parents=True, exist_ok=True)
    locators: dict[str, str] = {}
    for sid, fname, text in (
        ("S1", "s1.txt", "Congestion pricing lowered central traffic volume."),
        ("S2", "s2.txt", "Bus priority lanes improved commuter reliability."),
        ("S3", "s3.txt", "Retracted study on urban toll elasticities."),
        ("S4", "s4.txt", "Duplicate citation record for congestion pricing."),
    ):
        (upload_dir / fname).write_text(text, encoding="utf-8")
        locators[sid] = f"uploads/REG4090/{fname}"

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Congestion Pricing Study",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/dup.2023",
                locator=locators["S1"],
            ),
            EvidenceRecord(
                source_id="S2",
                title="Bus Priority Study",
                authors=("Jones, K.",),
                year="2022",
                doi="10.1000/err.2022",
                locator=locators["S2"],
            ),
            EvidenceRecord(
                source_id="S3",
                title="Retracted Toll Study",
                authors=("Lee, M.",),
                year="2021",
                doi="10.1000/ret.2021",
                locator=locators["S3"],
            ),
            # Exact same (doi, title, year) as S1 -> must reuse single lookup!
            EvidenceRecord(
                source_id="S4",
                title="Congestion Pricing Study",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/dup.2023",
                locator=locators["S4"],
            ),
        )
    )

    barrier = threading.Barrier(3, timeout=1.5)
    recorded_keys: list[tuple[str | None, str | None, str | int | None]] = []

    def _parallel_registry_check(
        *,
        doi: str | None = None,
        title: str | None = None,
        year: str | int | None = None,
    ) -> dict[str, Any]:
        recorded_keys.append((doi, title, year))
        barrier.wait()
        if doi == "10.1000/err.2022":
            raise RuntimeError("transient registry failure")
        if doi == "10.1000/ret.2021":
            return {
                "checked_registries": ["Crossref", "OpenAlex"],
                "confirmed_registries": ["Crossref", "OpenAlex"],
                "two_of_three_confirmed": True,
                "retracted_by_registry": True,
                "offline_skipped": False,
            }
        return {
            "checked_registries": ["Crossref", "OpenAlex"],
            "confirmed_registries": ["Crossref", "OpenAlex"],
            "two_of_three_confirmed": True,
            "retracted_by_registry": False,
            "offline_skipped": False,
        }

    res = save_verified_evidence(
        store,
        catalog,
        providers=ResearchProviders(check_two_registry_existence=_parallel_registry_check),
    )

    assert len(recorded_keys) == 3
    assert [rec.source_id for rec in res.catalog.records] == ["S1", "S2", "S3", "S4"]
    assert list(res.provenance_badges_by_id.keys()) == ["S1", "S2", "S3", "S4"]
    assert list(res.study_quality_by_id.keys()) == ["S1", "S2", "S3", "S4"]
    assert res.source_relevance_by_id is not None
    assert list(res.source_relevance_by_id.keys()) == ["S1", "S2", "S3", "S4"]
    assert res.provenance_badges_by_id["S1"]["two_of_three_confirmed"] is True
    assert res.provenance_badges_by_id["S4"]["two_of_three_confirmed"] is True
    assert res.provenance_badges_by_id["S2"]["offline_skipped"] is True
    assert res.registry_retracted_ids == ("S3",)
    assert res.catalog.records[2].retracted is True
    assert res.catalog.records[0].retracted is False
    assert res.catalog.records[1].retracted is False
    assert res.catalog.records[3].retracted is False

    # Single unique key (even across duplicate records) executes inline with zero threadpool overhead.
    caller_thread = threading.current_thread()
    inline_threads: list[threading.Thread] = []

    def _inline_check(
        *,
        doi: str | None = None,
        title: str | None = None,
        year: str | int | None = None,
    ) -> dict[str, Any]:
        inline_threads.append(threading.current_thread())
        return {
            "checked_registries": ["Crossref", "OpenAlex"],
            "confirmed_registries": ["Crossref", "OpenAlex"],
            "two_of_three_confirmed": True,
            "retracted_by_registry": False,
            "offline_skipped": False,
        }

    single_key_catalog = EvidenceCatalog(records=(catalog.records[0], catalog.records[3]))
    inline_res = save_verified_evidence(
        store,
        single_key_catalog,
        providers=ResearchProviders(check_two_registry_existence=_inline_check),
    )
    assert inline_threads == [caller_thread]
    assert [rec.source_id for rec in inline_res.catalog.records] == ["S1", "S4"]
    assert inline_res.provenance_badges_by_id["S1"]["two_of_three_confirmed"] is True
    assert inline_res.provenance_badges_by_id["S4"]["two_of_three_confirmed"] is True


def test_two_registry_openalex_only_vs_corroborated_retraction_wording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")

    def _run_case(
        *,
        crossref_body: dict[str, Any] | None,
        crossref_status: int = 200,
        openalex_retracted: bool,
        crossref_retracted: bool = False,
        s2_found: bool = False,
    ) -> dict[str, Any]:
        def _fake_open(url: str, **kwargs: Any) -> safe_url.Response:
            host = urllib.parse.urlsplit(url).hostname
            if host == "api.crossref.org":
                if crossref_body is None:
                    return json_url_response(url, {"message": "not found"}, status=crossref_status)
                msg = dict(crossref_body)
                if crossref_retracted:
                    msg["updated-by"] = [{"type": "retraction"}]
                return json_url_response(url, {"message": msg})
            if host == "api.openalex.org":
                return json_url_response(
                    url,
                    {
                        "id": "https://openalex.org/W999",
                        "title": "Sample Study",
                        "publication_year": 2023,
                        "is_retracted": openalex_retracted,
                    },
                )
            if host == "api.semanticscholar.org":
                if s2_found:
                    return json_url_response(
                        url,
                        {
                            "paperId": "s2-1",
                            "title": "Sample Study",
                            "year": 2023,
                            "isRetracted": False,
                        },
                    )
                return json_url_response(url, {"error": "not found"}, status=404)
            raise AssertionError(f"Unexpected host: {host}")

        monkeypatch.setattr(safe_url, "open_url", _fake_open)
        return resolvers.check_two_registry_existence(
            doi="10.1000/retraction-case",
            title="Sample Study",
            year=2023,
        )

    oa_only_cr_confirmed = _run_case(
        crossref_body={"title": ["Sample Study"], "issued": {"date-parts": [[2023]]}},
        openalex_retracted=True,
        crossref_retracted=False,
    )
    assert oa_only_cr_confirmed["retracted_by_registry"] is True
    assert oa_only_cr_confirmed["retracted_registries"] == ["OpenAlex"]
    assert oa_only_cr_confirmed["badge"] == (
        "Flagged as retracted in OpenAlex (Crossref confirmed the work with no retraction "
        "notice) — do not cite; Essay Writer blocks this source automatically and cannot "
        "override the block (OpenAlex occasionally flags corrections or expressions of "
        "concern as retractions)"
    )
    assert "unless you verify" not in oa_only_cr_confirmed["badge"].casefold()

    oa_only_no_cr = _run_case(
        crossref_body=None,
        crossref_status=404,
        openalex_retracted=True,
        s2_found=True,
    )
    assert oa_only_no_cr["retracted_by_registry"] is True
    assert oa_only_no_cr["retracted_registries"] == ["OpenAlex"]
    assert oa_only_no_cr["badge"] == (
        "Flagged as retracted in OpenAlex — do not cite; Essay Writer blocks this source "
        "automatically and cannot override the block"
    )
    assert "unless you verify" not in oa_only_no_cr["badge"].casefold()

    corroborated = _run_case(
        crossref_body={"title": ["Sample Study"], "issued": {"date-parts": [[2023]]}},
        openalex_retracted=True,
        crossref_retracted=True,
    )
    assert corroborated["retracted_by_registry"] is True
    assert corroborated["retracted_registries"] == ["Crossref", "OpenAlex"]
    assert corroborated["badge"] == "Flagged as retracted in Crossref + OpenAlex — do not cite"

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    offline = resolvers.check_two_registry_existence(doi="10.1000/retraction-case")
    assert offline["retracted_registries"] == []


def test_registry_check_reexport_identity() -> None:
    from essay_writer.research import registry_check

    assert registry_check.check_two_registry_existence is resolvers.check_two_registry_existence


@pytest.mark.parametrize(
    ("url", "allowed_hosts", "path_prefix", "expected"),
    [
        (
            "https://api.crossref.org/works/10.1000%2Fsmith.2023",
            frozenset({"api.crossref.org"}),
            "/works/",
            True,
        ),
        (
            "https://api.openalex.org/works?search=congestion",
            frozenset({"api.openalex.org"}),
            "/works",
            True,
        ),
        (
            "https://api.semanticscholar.org/graph/v1/paper/DOI:10.1000/abc",
            frozenset({"api.semanticscholar.org"}),
            "/graph/v1/paper/",
            True,
        ),
        (
            "https://api.crossref.org:443/works/10.1000%2Fok",
            frozenset({"api.crossref.org"}),
            "/works/",
            True,
        ),
        (
            "https://evil.example.invalid/works/10.1000%2Fabc",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.crossref.org/journals/1234",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "http://api.crossref.org/works/10.1000%2Fabc",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://user:pass@" + "api.crossref.org/works/10.1000%2Fabc",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.crossref.org:8443/works/10.1000%2Fabc",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.crossref.org/works/10.1000%2Fabc#frag",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.crossref.org/works/../admin",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.crossref.org/works/%2e%2e/admin",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.crossref.org/works/a\\b",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.openalex.org/works",
            frozenset({"api.openalex.org"}),
            "/works",
            True,
        ),
        (
            "https://api.openalex.org/works/W1",
            frozenset({"api.openalex.org"}),
            "/works",
            True,
        ),
        (
            "https://api.openalex.org/works_other?filter=cites:W1",
            frozenset({"api.openalex.org"}),
            "/works",
            False,
        ),
        (
            "https://api.semanticscholar.org/graph/v1/paper/search_evil?query=x",
            frozenset({"api.semanticscholar.org"}),
            "/graph/v1/paper/search",
            False,
        ),
        (
            "https://api.crossref.org/works/%252e%252e/admin",
            frozenset({"api.crossref.org"}),
            "/works/",
            False,
        ),
        (
            "https://api.openalex.org/works\n",
            frozenset({"api.openalex.org"}),
            "/works",
            False,
        ),
        (
            "https://api.openalex.org/works\x00?filter=cites:W1",
            frozenset({"api.openalex.org"}),
            "/works",
            False,
        ),
        (
            "https://api.openalex.org/works?q=bad space",
            frozenset({"api.openalex.org"}),
            "/works",
            False,
        ),
    ],
)
def test_is_pinned_registry_url_guards(
    url: str,
    allowed_hosts: frozenset[str],
    path_prefix: str,
    expected: bool,
) -> None:
    from essay_writer.research import registry_check

    assert (
        registry_check.is_pinned_registry_url(
            url,
            allowed_hosts=allowed_hosts,
            path_prefix=path_prefix,
        )
        is expected
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 5.0),
        (-1.0, 5.0),
        (0.0, 5.0),
        (0.01, 0.1),
        (12.5, 12.5),
        (999.0, 30.0),
        (float("nan"), 5.0),
        (float("inf"), 5.0),
        (float("-inf"), 5.0),
        (10**400, 5.0),
        (-(10**400), 5.0),
        (True, 5.0),
    ],
)
def test_clamp_registry_timeout_bounds(raw: Any, expected: float) -> None:
    from essay_writer.research import registry_check

    assert registry_check.clamp_registry_timeout(raw) == expected


def test_registry_fetch_json_handles_extreme_timeout_and_recursion_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from essay_writer.research import registry_check, search

    seen_timeouts: list[float] = []
    seen_deadlines: list[float | None] = []

    def _capture_open(url: str, **kwargs: Any) -> safe_url.Response:
        seen_timeouts.append(kwargs["timeout"])
        seen_deadlines.append(kwargs.get("deadline_seconds"))
        return json_url_response(url, {"message": {"title": ["Ok"]}})

    monkeypatch.setattr(safe_url, "open_url", _capture_open)
    payload, err = registry_check.registry_fetch_json(
        "https://api.crossref.org/works/10.1000/ok",
        allowed_hosts=registry_check.CROSSREF_ALLOWED_HOSTS,
        path_prefix="/works/",
        timeout_seconds=10**400,
        registry_name="Crossref",
    )
    assert err is None and payload == {"message": {"title": ["Ok"]}}
    assert seen_timeouts == [5.0]
    assert seen_deadlines == [5.0]

    deep = ("[" * 2000 + "]" * 2000).encode("utf-8")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: safe_url.Response(200, {}, deep),
    )
    deep_payload, _deep_err = registry_check.registry_fetch_json(
        "https://api.crossref.org/works/10.1000/deep",
        allowed_hosts=registry_check.CROSSREF_ALLOWED_HOSTS,
        path_prefix="/works/",
        timeout_seconds=5.0,
        registry_name="Crossref",
    )
    assert deep_payload is None

    def _boom(_s: Any, **_kw: Any) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(json, "loads", _boom)
    rec_payload, rec_err = registry_check.registry_fetch_json(
        "https://api.crossref.org/works/10.1000/rec",
        allowed_hosts=registry_check.CROSSREF_ALLOWED_HOSTS,
        path_prefix="/works/",
        timeout_seconds=5.0,
        registry_name="Crossref",
    )
    assert rec_payload is None and rec_err is not None and "Crossref:" in rec_err
    assert search._refusal_detail(400, b"{}") == "HTTP 400"
    assert safe_url.is_quota_cap_body(b'{"error": "quota"}') is False
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    with pytest.raises(search.LookupRefused, match="did not return JSON"):
        search._get_json("https://api.openalex.org/works")


def test_two_registry_doi_mismatch_and_title_search_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import registry_check

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _k: None)

    def _mismatched_dois(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url, {"message": {"DOI": "10.1000/other-cr", "title": ["Different Paper"]}}
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "id": "https://openalex.org/W100",
                    "doi": "https://doi.org/10.1000/other-oa",
                    "title": "Different Paper",
                    "is_retracted": False,
                },
            )
        if host == "api.semanticscholar.org":
            return json_url_response(
                url,
                {
                    "paperId": "s2-other",
                    "title": "Different Paper",
                    "externalIds": {"DOI": "10.1000/other-s2"},
                },
            )
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _mismatched_dois)
    mismatch_res = registry_check.check_two_registry_existence(doi="10.1000/expected")
    assert mismatch_res["checked_registries"] == ["Crossref", "OpenAlex", "Semantic Scholar"]
    assert mismatch_res["confirmed_registries"] == []
    assert mismatch_res["two_of_three_confirmed"] is False

    def _title_search_with_markup_and_noise(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "api.crossref.org":
            return json_url_response(
                url,
                {
                    "message": {
                        "items": [
                            {
                                "DOI": "10.1000/noise",
                                "title": ["Unrelated Study"],
                                "issued": {"date-parts": [[2023]]},
                            },
                            {
                                "DOI": "10.1000/target",
                                "title": ["<i>Carbon</i> Pricing Equity"],
                                "published-print": {"date-parts": [[2023]]},
                                "updated-by": [{"type": "retraction"}],
                            },
                        ]
                    }
                },
            )
        if host == "api.openalex.org":
            return json_url_response(
                url,
                {
                    "results": [
                        {
                            "id": "https://openalex.org/W1",
                            "title": "Carbon Pricing Equity",
                            "publication_year": 2021,
                            "is_retracted": False,
                        }
                    ]
                },
            )
        if host == "api.semanticscholar.org":
            return json_url_response(
                url,
                {
                    "data": [
                        {
                            "paperId": "s2-match",
                            "title": "Carbon Pricing Equity",
                            "year": 2023,
                            "isRetracted": False,
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _title_search_with_markup_and_noise)
    title_res = registry_check.check_two_registry_existence(
        title="Carbon Pricing Equity",
        year=2023,
    )
    assert title_res["confirmed_registries"] == ["Crossref", "Semantic Scholar"]
    assert title_res["two_of_three_confirmed"] is True
    assert title_res["retracted_registries"] == ["Crossref"]
    assert title_res["retracted_by_registry"] is True


def test_registry_and_resolver_parsers_handle_huge_json_integers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import registry_check

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    huge_json = b'{"n": ' + (b"9" * 5000) + b"}"
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda _url, **_kw: safe_url.Response(200, {}, huge_json),
    )

    payload, err = registry_check.registry_fetch_json(
        "https://api.crossref.org/works/10.1000/huge",
        allowed_hosts=registry_check.CROSSREF_ALLOWED_HOSTS,
        path_prefix="/works/",
        timeout_seconds=2.0,
        registry_name="Crossref",
    )
    assert payload is None
    assert err is not None and err.startswith("Crossref:")

    assert resolvers._lookup_json("https://api.crossref.org/works/10.1000/huge") is None


def test_openalex_lookup_scrubs_configured_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-key-999999")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "student@example.org")
    monkeypatch.setattr(
        resolvers,
        "_lookup_json",
        lambda _url: {
            "results": [
                {
                    "title": "Urban Transit Pricing",
                    "publication_year": 2024,
                    "doi": "https://doi.org/10.1000/oa-secret-key-999999",
                    "type_crossref": "journal-article student@example.org",
                    "primary_location": {
                        "source": {
                            "display_name": "Transit Journal",
                            "abbreviated_title": "TJ oa-secret-key-999999",
                            "issn": ["oa-secret-key-999999", "1234-5678"],
                            "host_organization_name": "Press student@example.org",
                        }
                    },
                }
            ]
        },
    )
    rec = resolvers.openalex_lookup("Urban Transit Pricing", year=2024)
    assert rec is not None
    serialized = json.dumps(rec)
    assert "oa-secret-key-999999" not in serialized
    assert "student@example.org" not in serialized
