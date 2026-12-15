"""Offline tests for Tier 1 PR 4b: two-registry existence check and provenance badges."""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from helpers import make_standard_pdf

from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceRecord,
    ManuscriptIR,
    WordBand,
)
from essay_writer.domain.manuscript_codec import parse_section_markdown
from essay_writer.engine import evidence_verify
from essay_writer.engine.gates import run_unified_gates
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.research import resolvers, safe_url
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import sequence_dir


def _fake_response(payload: dict[str, Any], status: int = 200) -> safe_url.Response:
    return safe_url.Response(status, {}, json.dumps(payload).encode("utf-8"))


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
            return _fake_response(
                {
                    "status": "ok",
                    "message": {
                        "DOI": "10.1000/smith.2023",
                        "title": ["Urban Congestion Pricing in Practice"],
                    },
                }
            )
        if host == "api.openalex.org":
            return _fake_response(
                {
                    "id": "https://openalex.org/W12345",
                    "doi": "https://doi.org/10.1000/smith.2023",
                    "title": "Urban Congestion Pricing in Practice",
                    "publication_year": 2023,
                    "is_retracted": False,
                }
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
    assert seen_calls[0]["allowed_hosts"] == frozenset({"api.crossref.org"})
    assert seen_calls[1]["allowed_hosts"] == frozenset({"api.openalex.org"})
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
            return _fake_response({"status": "not-found"}, status=404)
        if host == "api.openalex.org":
            return _fake_response(
                {
                    "id": "https://openalex.org/W999",
                    "doi": "https://doi.org/10.1000/oa-s2",
                    "title": "Regional Rail Electrification",
                    "is_retracted": False,
                }
            )
        if host == "api.semanticscholar.org":
            return _fake_response(
                {
                    "paperId": "abc123",
                    "title": "Regional Rail Electrification",
                    "year": 2024,
                    "externalIds": {"DOI": "10.1000/oa-s2"},
                }
            )
        raise AssertionError(f"Unexpected host: {host}")

    monkeypatch.setattr(safe_url, "open_url", _fake_open_url)

    res = resolvers.check_two_registry_existence(doi="10.1000/oa-s2")
    assert res["checked_registries"] == ["Crossref", "OpenAlex", "Semantic Scholar"]
    assert res["confirmed_registries"] == ["OpenAlex", "Semantic Scholar"]
    assert res["two_of_three_confirmed"] is True
    assert res["badge"] == "Confirmed in OpenAlex + Semantic Scholar"
    assert hosts_called == [
        ("api.crossref.org", frozenset({"api.crossref.org"})),
        ("api.openalex.org", frozenset({"api.openalex.org"})),
        ("api.semanticscholar.org", frozenset({"api.semanticscholar.org"})),
    ]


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
            return _fake_response({"message": "service unavailable"}, status=503)
        if host == "api.openalex.org":
            return _fake_response(
                {
                    "id": "https://openalex.org/W42",
                    "doi": "https://doi.org/10.1000/single-hit",
                    "title": "Single Registry Paper",
                    "is_retracted": False,
                }
            )
        if host == "api.semanticscholar.org":
            return _fake_response({"message": "Too Many Requests"}, status=429)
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


@pytest.mark.parametrize("mode", ["fixture", "off"])
def test_two_registry_fixture_and_off_modes_make_zero_http_calls(
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)

    def _forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network must not be called in fixture/off mode")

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
            return _fake_response(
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
                }
            )
        if host == "api.openalex.org":
            return _fake_response(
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
                }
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

    # _snowball_oa_pdf_url rejects URLs carrying embedded emails or secret query params
    clean_work = {"best_oa_location": {"pdf_url": "https://example.org/clean-paper.pdf"}}
    assert resolvers._snowball_oa_pdf_url(clean_work) == "https://example.org/clean-paper.pdf"

    email_work = {
        "best_oa_location": {"pdf_url": "https://example.org/paper.pdf?contact=alice@example.org"}
    }
    assert resolvers._snowball_oa_pdf_url(email_work) is None

    token_work = {
        "best_oa_location": {
            "pdf_url": "https://example.org/paper.pdf?api_key=oa-secret-token-9999"
        }
    }
    assert (
        resolvers._snowball_oa_pdf_url(token_work, extra_secrets=("oa-secret-token-9999",)) is None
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
            return _fake_response(
                {"message": {"DOI": "10.1000/smith.2023", "title": ["Urban Congestion Pricing"]}}
            )
        if host == "api.openalex.org":
            return _fake_response(
                {
                    "id": "https://openalex.org/W10",
                    "doi": "https://doi.org/10.1000/smith.2023",
                    "is_retracted": False,
                }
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
            return _fake_response(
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
                }
            )
        if host == "api.openalex.org":
            return _fake_response(
                {
                    "id": "https://openalex.org/W77",
                    "doi": "https://doi.org/10.1000/retracted.2023",
                    "is_retracted": True,
                }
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
            return _fake_response(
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
                }
            )
        if host == "api.openalex.org":
            return _fake_response(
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
                }
            )
        if host == "api.semanticscholar.org":
            return _fake_response(
                {
                    "data": [
                        {
                            "paperId": "p2024",
                            "title": "Metropolitan Bus Reliability",
                            "year": 2024,
                        }
                    ]
                }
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
        "essay_writer.mcp.tool_research.check_two_registry_existence",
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
