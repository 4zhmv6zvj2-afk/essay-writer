"""Stop 1 semantic plan audit, carry-forward, reducer, and MCP fallback surface tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import (
    audit_cache,
    claim_audit,
    plan_audit,
    provenance_store,
    provenance_summary,
)
from essay_writer.research import safe_url
from tests._decision_audit_helpers import (
    _build_four_criteria_contract,
    _build_manuscript,
    _build_minimal_plan_fixture,
    _fake_gem_key,
    _fake_or_key,
    _no_floats_anywhere,
    _resp,
    _stub_openrouter_decision_url,
)


def test_stop1_semantic_plan_warnings_separate_key_and_plan_sha_untouched(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.mcp.server_vnext import dispatch_writer_tool
    from essay_writer.research.search_state import save_search_card
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.paths import work_dir

    seq_id = "URB9100-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    contract, catalog, graph, _texts = _build_minimal_plan_fixture(seq_folder)
    store = SequenceStore(seq_id, db_path=seq_folder / "sequence.db")
    store.save_contract(contract, actor="student")
    store.save_evidence(catalog, actor="assistant")
    save_search_card(
        seq_id,
        {
            "openalex": {
                "hits": [
                    {
                        "doi": "10.1000/example.s1",
                        "title": "Urban Congestion Pricing in Practice",
                        "abstract": "Empirical traffic sensors confirm congestion dropped 18%.",
                    }
                ]
            }
        },
    )

    save_off = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "claim_graph": graph.to_dict(),
        },
    ).structured_content
    assert isinstance(save_off, dict) and save_off["ok"] is True
    assert save_off["data"]["semantic_plan_warnings"] == []
    baseline_lint = save_off["data"]["lint_warnings"]
    baseline_plan_sha = store.current_plan_sha256()

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("stop1-test-key"))

    sent_payloads: list[str] = []

    def fake_stop1_post(_url: str, **kwargs: Any) -> safe_url.Response:
        body_text = kwargs["data"].decode("utf-8")
        sent_payloads.append(body_text)
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "contradicts_claim",
                        "probabilities": {"contradicts_claim": 0.85, "supports_claim": 0.15},
                    },
                    "p02": {
                        "choice": "partial_or_weak",
                        "probabilities": {"partial_or_weak": 0.80, "supports_claim": 0.20},
                    },
                    "prompt_injection_detected": {"probability": 0.01},
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, fake_stop1_post)

    save_on = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "claim_graph": graph.to_dict(),
        },
    ).structured_content
    assert isinstance(save_on, dict) and save_on["ok"] is True
    assert save_on["data"]["lint_warnings"] == baseline_lint
    assert store.current_plan_sha256() == baseline_plan_sha
    sem_warn = save_on["data"]["semantic_plan_warnings"]
    assert [w["code"] for w in sem_warn] == ["plan-evidence-semantic-contradicts"]
    assert all(w["severity"] == "advisory" for w in sem_warn)
    assert "sec-1" in sem_warn[0]["message"]
    assert "C1" in sem_warn[0]["message"]
    assert "S1" in sem_warn[0]["message"]
    assert "p. 12" in sem_warn[0]["message"]
    assert len(sent_payloads) == 1
    assert "Empirical traffic sensors confirm congestion dropped 18%" in sent_payloads[0]
    assert "PRIVATE-STUDENT-NOTE-NEVER-SEND" not in sent_payloads[0]
    assert "SecretAuthorSurnameOne" not in sent_payloads[0]

    lint_on = dispatch_writer_tool(
        "essay_research",
        {"action": "lint_claim_graph", "essay_id": seq_id},
    ).structured_content
    assert isinstance(lint_on, dict) and lint_on["ok"] is True
    assert lint_on["data"]["lint_warnings"] == baseline_lint
    assert lint_on["data"]["semantic_plan_warnings"] == sem_warn
    assert len(sent_payloads) == 1

    preview_res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    ).structured_content
    assert isinstance(preview_res, dict) and preview_res["ok"] is True
    assert preview_res["data"]["staged"] is True
    assert preview_res["data"]["semantic_plan_warnings"] == sem_warn
    tx = store.load_pending_tx(preview_res["data"]["tx_id"])
    assert tx is not None
    assert tx.payload["plan_sha256"] == baseline_plan_sha

    approve_res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id},
    ).structured_content
    assert isinstance(approve_res, dict) and approve_res["ok"] is True
    assert approve_res["data"]["plan_approved_sha256"] == baseline_plan_sha
    assert approve_res["data"]["semantic_plan_warnings"] == sem_warn
    _no_floats_anywhere(approve_res["data"]["semantic_plan_warnings"])


def test_stop1_plan_audit_v2_skips_counter_and_method_critique_nodes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.claim_audit import build_semantic_plan_warnings
    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
    )

    assert audit_cache.PLAN_AUDIT_PROMPT_VERSION == "plan_audit_v4"
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("v2-skip-moves"))

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Main Transport Study",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/s1.pdf",
                printed_pages=("12",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Opposing Rural Equity Study",
                authors=("Jones, A.",),
                year="2024",
                locator="sources/s2.pdf",
                printed_pages=("6",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Sample Attrition Critique",
                authors=("Lee, K.",),
                year="2024",
                locator="sources/s3.pdf",
                printed_pages=("9",),
            ),
        )
    )
    texts = {
        "S1": "[p. 12]\nCentral congestion fell 18 percent after tolling.",
        "S2": "[p. 6]\nOuter commuters paid higher fares without rail alternatives.",
        "S3": "[p. 9]\nPanel attrition exceeded 35 percent in the baseline survey.",
    }

    only_skipped_graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing has trade-offs.",
        nodes=(
            ClaimNode(
                claim_id="C_CE",
                section_id="sec-2",
                claim_text="However, Jones finds outer commuters faced higher weekly fares.",
                rhetorical_move="counter_evidence",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="6"),),
            ),
            ClaimNode(
                claim_id="C_MC",
                section_id="sec-3",
                claim_text="Lee's sample suffered heavy panel attrition limiting generalizability.",
                rhetorical_move="method_critique",
                evidence_refs=(EvidenceSpanRef(source_id="S3", page="9"),),
            ),
        ),
    )
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("counter_evidence / method_critique nodes must never trigger POST")
        ),
    )
    assert (
        plan_audit.audit_plan_evidence(
            "URB9801-1",
            only_skipped_graph,
            evidence=catalog,
            source_texts_by_id=texts,
            cache_dir=tmp_path / "only_skipped",
        )
        is None
    )

    assert (
        build_semantic_plan_warnings(
            only_skipped_graph,
            {"C_CE::S2": "contradicts_claim", "C_MC::S3": "contradicts_claim"},
            catalog,
        )
        == ()
    )

    mixed_graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces peak traffic.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Tolling increased inner-zone delays.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            *only_skipped_graph.nodes,
        ),
    )
    sent_envelopes: list[dict[str, Any]] = []

    def capture_mixed(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        sent_envelopes.append(json.loads(body["state"]))
        return _resp(
            {
                "answers": {
                    qid: {
                        "choice": "contradicts_claim",
                        "probabilities": {"contradicts_claim": 0.85, "supports_claim": 0.15},
                    }
                    for qid in body["questions"]
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, capture_mixed)
    verdicts = plan_audit.audit_plan_evidence(
        "URB9801-1",
        mixed_graph,
        evidence=catalog,
        source_texts_by_id=texts,
        cache_dir=tmp_path / "mixed_skipped",
    )
    assert verdicts == {"C1::S1": "contradicts_claim"}
    assert len(sent_envelopes) == 1
    assert len(sent_envelopes[0]["claims"]) == 1
    assert sent_envelopes[0]["claims"][0]["rhetorical_move"] == "argument"
    raw_env = json.dumps(sent_envelopes[0])
    assert "counter_evidence" not in raw_env
    assert "method_critique" not in raw_env
    assert "panel attrition" not in raw_env.lower()


def test_stop1_multisource_pinpoint_confidence_threshold_and_no_weak_warnings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.claim_audit import build_semantic_plan_warnings
    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
    )

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("v2-confidence"))

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Bus Reliability Study",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/s1.pdf",
                printed_pages=("12",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Commuter Cost Evaluation",
                authors=("Jones, A.",),
                year="2024",
                locator="sources/s2.pdf",
                printed_pages=("6",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Borderline Traffic Paper",
                authors=("Patel, R.",),
                year="2024",
                locator="sources/s3.pdf",
                printed_pages=("4",),
            ),
            EvidenceRecord(
                source_id="S4",
                title="Tangential Rail Note",
                authors=("Kim, D.",),
                year="2022",
                locator="sources/s4.pdf",
                printed_pages=("8",),
            ),
        )
    )
    texts = {
        "S1": "[p. 12]\nBus speeds improved 14 percent after tolling began.",
        "S2": "[p. 6]\nCommuter fares rose 22 percent without rebates in outer rings.",
        "S3": "[p. 4]\nMixed evidence on midday delivery truck speeds.",
        "S4": "[p. 8]\nFreight rail maintenance schedules vary seasonally.",
    }
    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing improves transit reliability and affordability.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Tolling improved bus speeds and eliminated all outer commuter fare increases.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="12"),
                    EvidenceSpanRef(source_id="S2", page="6"),
                    EvidenceSpanRef(source_id="S2", page="6"),
                ),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-2",
                claim_text="Midday truck deliveries slowed dramatically after tolling.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S3", page="4"),),
            ),
            ClaimNode(
                claim_id="C3",
                section_id="sec-3",
                claim_text="Freight schedules shifted toward night windows.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S4", page="8"),),
            ),
        ),
    )

    calls = {"n": 0}
    sent_qids: list[list[str]] = []

    def fake_post(_url: str, **kwargs: Any) -> safe_url.Response:
        calls["n"] += 1
        body = json.loads(kwargs["data"].decode("utf-8"))
        qids = list(body["questions"].keys())
        sent_qids.append(qids)
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "supports_claim",
                        "probabilities": {
                            "supports_claim": 0.88,
                            "partial_or_weak": 0.10,
                            "contradicts_claim": 0.02,
                        },
                    },
                    "p02": {
                        "choice": "contradicts_claim",
                        "probabilities": {
                            "supports_claim": 0.15,
                            "partial_or_weak": 0.20,
                            "contradicts_claim": 0.65,
                        },
                    },
                    "p03": {
                        "choice": "contradicts_claim",
                        "probabilities": {
                            "supports_claim": 0.15,
                            "partial_or_weak": 0.30,
                            "contradicts_claim": 0.55,
                        },
                    },
                    "p04": {
                        "choice": "partial_or_weak",
                        "probabilities": {
                            "supports_claim": 0.20,
                            "partial_or_weak": 0.70,
                            "contradicts_claim": 0.10,
                        },
                    },
                    "prompt_injection_detected": {"probability": 0.01},
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, fake_post)
    cache_dir = tmp_path / "conf_cache"
    cache_dir.mkdir()
    verdicts = plan_audit.audit_plan_evidence(
        "URB9802-1",
        graph,
        evidence=catalog,
        source_texts_by_id=texts,
        cache_dir=cache_dir,
    )
    assert sent_qids == [["p01", "p02", "p03", "p04", "prompt_injection_detected"]]
    assert verdicts is not None
    assert verdicts["C1::S1"] == "supports_claim"
    assert verdicts["C1::S2"] == "contradicts_claim"
    assert verdicts["C2::S3"] != "contradicts_claim"
    assert verdicts["C3::S4"] == "partial_or_weak"

    cache_path = cache_dir / audit_cache.AUDIT_CACHE_FILENAME
    cache_doc = json.loads(cache_path.read_text(encoding="utf-8"))
    _no_floats_anywhere(cache_doc)
    assert cache_doc["schema_version"] == 2
    stored_entry = next(iter(cache_doc["namespaces"]["plan"]["entries"].values()))
    assert stored_entry["verdicts"]["C1::S2"] == "contradicts_claim"
    assert stored_entry["verdicts"]["C2::S3"] != "contradicts_claim"

    verdicts_cached = plan_audit.audit_plan_evidence(
        "URB9802-1",
        graph,
        evidence=catalog,
        source_texts_by_id=texts,
        cache_dir=cache_dir,
    )
    assert verdicts_cached == verdicts
    assert calls["n"] == 1

    warnings = build_semantic_plan_warnings(graph, verdicts_cached, catalog)
    assert len(warnings) == 1
    w = warnings[0]
    assert w.code == "plan-evidence-semantic-contradicts"
    assert w.severity == "advisory"
    assert w.gate_group == "claim_graph"
    assert w.section_id == "sec-1"
    assert "sec-1" in w.message
    assert "C1" in w.message
    assert "S2" in w.message
    assert "p. 6" in w.message
    assert "S1" not in w.message
    assert all(f.code != "plan-evidence-semantic-weak" for f in warnings)


def test_stop1_fallback_page_match_status_and_300_char_floor_drops_trailing_pairs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
    )

    assert all(budget[3] >= 300 for budget in plan_audit.PLAN_SHRINK_BUDGETS)

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("v2-floor-fallback"))

    catalog_a = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Exact Page Study",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/s1.pdf",
                printed_pages=("12",),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Unnumbered Passage Study",
                authors=("Jones, A.",),
                year="2024",
                locator="sources/s2.pdf",
                printed_pages=("99",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Page Map Only Study",
                authors=("Lee, K.",),
                year="2024",
                locator="sources/s3.pdf",
                printed_pages=("5",),
            ),
        )
    )
    texts_a = {
        "S1": "[p. 12]\nUrban bus corridors achieved 18 percent lower peak headways after tolling.",
        "S2": (
            "Outer commuter fares increased across suburban bus corridors after tolling began, "
            "while targeted transit rebates softened household transport burdens significantly."
        ),
    }
    page_maps_a = {"S3": {"5": "Page five content about urban cycling lanes."}}
    graph_a = ClaimGraph(
        thesis_or_purpose="Congestion pricing improves transit reliability.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Peak bus headways improved on central corridors.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="12"),),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-1",
                claim_text="Suburban commuter fares increased after tolling.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S2", page="99"),),
            ),
            ClaimNode(
                claim_id="C3",
                section_id="sec-1",
                claim_text="Cycling lanes expanded in peripheral zones.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S3", page="99"),),
            ),
        ),
    )

    envelopes_a: list[dict[str, Any]] = []

    def capture_a(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        envelopes_a.append(json.loads(body["state"]))
        return _resp({"answers": {qid: {"choice": "supports_claim"} for qid in body["questions"]}})

    _stub_openrouter_decision_url(monkeypatch, capture_a)
    res_a = plan_audit.audit_plan_evidence(
        "URB9803-a",
        graph_a,
        evidence=catalog_a,
        abstracts_by_source_id={"S3": "Cycling lane expansion abstract."},
        source_texts_by_id=texts_a,
        page_maps_by_source_id=page_maps_a,
        cache_dir=tmp_path / "status_cache",
    )
    assert res_a is not None
    assert len(envelopes_a) == 1
    claims_a = envelopes_a[0]["claims"]
    assert claims_a[0]["evidence_refs"][0]["page_match_status"] == "matched"
    assert claims_a[1]["evidence_refs"][0]["page_match_status"] == "fallback_unverified_page"
    assert claims_a[1]["evidence_refs"][0].get("excerpt")
    assert claims_a[2]["evidence_refs"][0]["page_match_status"] == "abstract_only"

    audit_cache.reset_audit_cache_for_tests()
    long_page = (
        "Empirical urban transit reliability improved steadily across metropolitan bus corridors. "
        * 20
    )
    assert len(long_page) > 600
    records_b = tuple(
        EvidenceRecord(
            source_id=f"S{i}",
            title=f"Transit Reliability Evaluation {i}",
            authors=(f"Author{i}, A.",),
            year="2024",
            locator=f"sources/s{i}.pdf",
            printed_pages=("1",),
        )
        for i in range(1, 13)
    )
    catalog_b = EvidenceCatalog(records=records_b)
    texts_b = {f"S{i}": f"[p. 1]\nStudy {i}: {long_page}" for i in range(1, 13)}
    nodes_b = tuple(
        ClaimNode(
            claim_id=f"C{i}",
            section_id="sec-1",
            claim_text=f"Claim {i}: Bus corridor reliability improved across the metropolitan network.",
            rhetorical_move="argument",
            evidence_refs=(EvidenceSpanRef(source_id=f"S{i}", page="1"),),
        )
        for i in range(1, 13)
    )
    graph_b = ClaimGraph(thesis_or_purpose="Urban transit reliability.", nodes=nodes_b)

    monkeypatch.setattr(safe_url, "MAX_POST_BODY_BYTES", 5200)
    envelopes_b: list[dict[str, Any]] = []

    def capture_b(_url: str, **kwargs: Any) -> safe_url.Response:
        body_bytes: bytes = kwargs["data"]
        assert len(body_bytes) <= 5200
        body = json.loads(body_bytes.decode("utf-8"))
        assert "prompt_injection_detected" in body["questions"]
        envelopes_b.append(json.loads(body["state"]))
        return _resp({"answers": {qid: {"choice": "supports_claim"} for qid in body["questions"]}})

    _stub_openrouter_decision_url(monkeypatch, capture_b)
    res_b = plan_audit.audit_plan_evidence(
        "URB9803-b",
        graph_b,
        evidence=catalog_b,
        source_texts_by_id=texts_b,
        cache_dir=tmp_path / "drop_trailing_cache",
    )
    assert res_b is not None
    assert 1 <= len(res_b) < 12
    assert "C1::S1" in res_b
    assert "C12::S12" not in res_b
    assert len(envelopes_b) == 1
    kept_pages = [
        page_text
        for src in envelopes_b[0]["sources"].values()
        for page_text in src.get("pages", {}).values()
    ]
    assert kept_pages
    assert all(len(page_text) >= 290 for page_text in kept_pages)

    audit_cache.reset_audit_cache_for_tests()
    monkeypatch.setattr(safe_url, "MAX_POST_BODY_BYTES", 128 * 1024)
    monkeypatch.setattr(decision_client, "OPENROUTER_MAX_ESTIMATED_TOKENS", 1700)
    envelopes_c: list[dict[str, Any]] = []

    def capture_c(_url: str, **kwargs: Any) -> safe_url.Response:
        body_bytes: bytes = kwargs["data"]
        assert decision_client.estimate_decision_tokens(body_bytes) <= 1700
        body = json.loads(body_bytes.decode("utf-8"))
        assert "prompt_injection_detected" in body["questions"]
        envelopes_c.append(json.loads(body["state"]))
        return _resp({"answers": {qid: {"choice": "supports_claim"} for qid in body["questions"]}})

    _stub_openrouter_decision_url(monkeypatch, capture_c)
    res_c = plan_audit.audit_plan_evidence(
        "URB9803-c",
        graph_b,
        evidence=catalog_b,
        source_texts_by_id=texts_b,
        cache_dir=tmp_path / "drop_trailing_or_cache",
    )
    assert res_c is not None
    assert 1 <= len(res_c) < 12
    assert "C1::S1" in res_c
    assert "C12::S12" not in res_c
    kept_pages_c = [
        page_text
        for src in envelopes_c[0]["sources"].values()
        for page_text in src.get("pages", {}).values()
    ]
    assert kept_pages_c
    assert all(len(page_text) >= 290 for page_text in kept_pages_c)


def test_load_unresolved_plan_contradictions_carry_forward_and_fail_open_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
    )

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("v2-carry-forward"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "auto")

    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Bus Reliability Study",
                authors=("Smith, J.",),
                year="2023",
                locator="sources/s1.pdf",
                printed_pages=("12", "13"),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Commuter Fare Study",
                authors=("Jones, A.",),
                year="2024",
                locator="sources/s2.pdf",
                printed_pages=("6",),
            ),
            EvidenceRecord(
                source_id="S3",
                title="Unpaged Policy Report",
                authors=("Lee, K.",),
                year="2024",
                locator="sources/s3.pdf",
            ),
        )
    )
    texts = {
        "S1": "[p. 12]\nPeak vehicle traffic dropped 18 percent.\n[p. 13]\nBus speeds rose 14 percent.",
        "S2": "[p. 6]\nTargeted bus rebates eased commuter burdens.",
        "S3": "Overall transit ridership expanded after pricing reform.",
    }
    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing improves transit reliability.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Tolling doubled inner-city traffic delays.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="p. 12"),
                    EvidenceSpanRef(source_id="S2", page="6"),
                ),
            ),
            ClaimNode(
                claim_id="C2",
                section_id="sec-2",
                claim_text="Transit ridership collapsed after pricing reform.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S3", page=None),),
            ),
        ),
    )

    cache_dir = tmp_path / "carry_seq"
    cache_dir.mkdir()

    def fake_stop1(_url: str, **_kwargs: Any) -> safe_url.Response:
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "contradicts_claim",
                        "probabilities": {"contradicts_claim": 0.82, "supports_claim": 0.18},
                    },
                    "p02": {
                        "choice": "supports_claim",
                        "probabilities": {"contradicts_claim": 0.05, "supports_claim": 0.95},
                    },
                    "p03": {
                        "choice": "contradicts_claim",
                        "probabilities": {"contradicts_claim": 0.74, "supports_claim": 0.26},
                    },
                    "prompt_injection_detected": {"probability": 0.01},
                }
            }
        )

    monkeypatch.setattr(safe_url, "open_url", fake_stop1)
    assert (
        plan_audit.audit_plan_evidence(
            "URB9804-1",
            graph,
            evidence=catalog,
            source_texts_by_id=texts,
            cache_dir=cache_dir,
        )
        is not None
    )

    audit_cache.reset_audit_cache_for_tests()
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("load_unresolved_plan_contradictions must make 0 HTTP calls")
        ),
    )

    cf = plan_audit.load_unresolved_plan_contradictions(cache_dir, graph)
    assert cf.source_pages == frozenset({("S1", "12"), ("S3", "")})
    assert cf.section_sources == frozenset({("sec-1", "S1"), ("sec-2", "S3")})
    assert not cf.is_empty

    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "0")
    cf_off = plan_audit.load_unresolved_plan_contradictions(cache_dir, graph)
    assert cf_off.source_pages == frozenset()
    assert cf_off.section_sources == frozenset()
    assert cf_off.is_empty
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")

    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("HigherPriCarry"))
    cf_auto_mismatch = plan_audit.load_unresolved_plan_contradictions(cache_dir, graph)
    assert cf_auto_mismatch.is_empty
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    edited_graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing reduces peak traffic.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                claim_text="Peak vehicle traffic dropped 18 percent after tolling.",
                rhetorical_move="argument",
                evidence_refs=(EvidenceSpanRef(source_id="S1", page="p. 12"),),
            ),
        ),
    )
    assert plan_audit.load_unresolved_plan_contradictions(cache_dir, edited_graph).is_empty

    assert plan_audit.load_unresolved_plan_contradictions(tmp_path / "missing_dir", graph).is_empty

    corrupt_dir = tmp_path / "corrupt_seq"
    corrupt_dir.mkdir()
    (corrupt_dir / audit_cache.AUDIT_CACHE_FILENAME).write_text("{not-json", encoding="utf-8")
    assert plan_audit.load_unresolved_plan_contradictions(corrupt_dir, graph).is_empty

    float_dir = tmp_path / "float_seq"
    float_dir.mkdir()
    cache_doc = json.loads(
        (cache_dir / audit_cache.AUDIT_CACHE_FILENAME).read_text(encoding="utf-8")
    )
    for ent in cache_doc["namespaces"]["plan"]["entries"].values():
        ent["confidence"] = 0.91
    (float_dir / audit_cache.AUDIT_CACHE_FILENAME).write_text(
        json.dumps(cache_doc), encoding="utf-8"
    )
    assert plan_audit.load_unresolved_plan_contradictions(float_dir, graph).is_empty

    sym_dir = tmp_path / "sym_carry"
    sym_dir.mkdir()
    hop = tmp_path / "carry_hop.json"
    hop.symlink_to(cache_dir / audit_cache.AUDIT_CACHE_FILENAME)
    (sym_dir / audit_cache.AUDIT_CACHE_FILENAME).symlink_to(hop)
    assert plan_audit.load_unresolved_plan_contradictions(sym_dir, graph).is_empty

    link_dir = tmp_path / "link_carry_dir"
    link_dir.symlink_to(cache_dir)
    assert plan_audit.load_unresolved_plan_contradictions(link_dir, graph).is_empty

    stale_dir = tmp_path / "stale_v1_carry"
    stale_dir.mkdir()
    stale_doc = json.loads(
        (cache_dir / audit_cache.AUDIT_CACHE_FILENAME).read_text(encoding="utf-8")
    )
    for ent in stale_doc["namespaces"]["plan"]["entries"].values():
        ent["prompt_version"] = "plan_audit_v1"
    (stale_dir / audit_cache.AUDIT_CACHE_FILENAME).write_text(
        json.dumps(stale_doc), encoding="utf-8"
    )
    assert plan_audit.load_unresolved_plan_contradictions(stale_dir, graph).is_empty


def test_stop1_carry_forward_priority_cap_refusal_provider_error_and_no_source_text_statuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.ir import (
        EvidenceCatalog,
        EvidenceRecord,
        ManuscriptIR,
        SectionIR,
        SentenceUnit,
    )

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("PriorityQueueKey"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")

    units: list[SentenceUnit] = []
    for i in range(1, 59):
        units.append(
            SentenceUnit(
                sentence_id=f"sec-1.p1.s{i}",
                text=f"Municipal buses operated on corridor {i} [@S1, p. 1].",
                origin="assistant",
            )
        )
    units.append(
        SentenceUnit(
            sentence_id="sec-1.p1.s59",
            text="Congestion pricing never causes bus speeds to fall [@S1, p. 1].",
            origin="assistant",
        )
    )
    units.append(
        SentenceUnit(
            sentence_id="sec-1.p1.s60",
            text="Bus speeds climbed by 99 percent [@S1, p. 1].",
            origin="assistant",
        )
    )
    units.append(
        SentenceUnit(
            sentence_id="sec-1.p1.s61",
            text="Stop one contradiction claim on page nine [@S1, p. 9].",
            origin="assistant",
        )
    )
    units.append(
        SentenceUnit(
            sentence_id="sec-1.p1.s62",
            text="Another plain corridor observation [@S1, p. 1].",
            origin="assistant",
        )
    )
    units.append(
        SentenceUnit(
            sentence_id="sec-1.p1.s63",
            text="Missing text source claim [@S2, p. 1].",
            origin="assistant",
        )
    )
    sec = SectionIR(
        section_id="sec-1",
        heading="Analysis",
        heading_locked_by_outline=False,
        paragraphs=(tuple(units),),
    )
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Corridors",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/s1.pdf",
                printed_pages=("1", "9"),
            ),
            EvidenceRecord(
                source_id="S2",
                title="Unopened Source",
                authors=("Lee, K.",),
                year="2023",
                locator="sources/s2.pdf",
            ),
        )
    )
    ms = ManuscriptIR(
        sequence_id="URB9621-1",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256=catalog.catalog_sha256,
        title="Priority Test",
        sections=(sec,),
    )
    audit_items = [
        {"sentence_id": "sec-1.p1.s60", "citations": [{"support_signal": "number_mismatch"}]}
    ]
    carry = plan_audit.PlanContradictionCarryForward(
        source_pages=frozenset({("S1", "9")}),
        section_sources=frozenset(),
    )

    sent_claims: list[dict[str, Any]] = []

    def fake_prio_post(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        env = json.loads(body["input"])
        sent_claims.extend(env["claims"])
        cid_to_sent = {c["id"]: c["sentence"] for c in env["claims"]}
        ans: dict[str, Any] = {}
        for qid, spec in body["questions"].items():
            base_cid = qid[:-4] if qid.endswith("_rev") else qid
            sent_txt = cid_to_sent.get(base_cid, "")
            if "corridor 1 [" in sent_txt:
                ans[qid] = {"refused": True, "status": "safety_blocked"}
            elif "corridor 2 [" in sent_txt:
                continue
            elif spec["type"] == "choice":
                ans[qid] = {
                    "choice": "supported",
                    "probabilities": {
                        "supported": 0.88,
                        "overclaims": 0.08,
                        "contradicted": 0.04,
                    },
                }
            else:
                ans[qid] = {"probability": 0.05}
        return _resp({"answers": ans})

    monkeypatch.setattr(safe_url, "open_url", fake_prio_post)
    res = claim_audit.audit_draft_grounding(
        "URB9621-1",
        ms,
        evidence=catalog,
        source_texts_by_id={"S1": "[p. 1]\nMunicipal buses operated.\n[p. 9]\nPage nine text."},
        audit_items=audit_items,
        unresolved_plan_contradictions=carry,
        cache_dir=tmp_path / "prio_cache",
    )
    assert len(sent_claims) == 60
    assert res.statuses["sec-1.p1.s61"] == "supported"
    assert res.statuses["sec-1.p1.s60"] == "supported"
    assert res.statuses["sec-1.p1.s59"] == "supported"
    assert res.statuses["sec-1.p1.s58"] == "skipped_cap"
    assert res.statuses["sec-1.p1.s62"] == "skipped_cap"
    assert res.statuses["sec-1.p1.s63"] == "skipped_no_source_text"
    assert res.statuses["sec-1.p1.s1"] == "skipped_refusal"
    assert res.statuses["sec-1.p1.s2"] == "skipped_provider_error"
    assert res.coverage == {
        "audited": 58,
        "eligible": 63,
        "skipped_by_reason": {
            "cap": 2,
            "no_source_text": 1,
            "provider_error": 1,
            "refusal": 1,
        },
    }
    _no_floats_anywhere(res.coverage)

    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "0")
    res_off = claim_audit.audit_draft_grounding(
        "URB9621-1",
        ms,
        evidence=catalog,
        source_texts_by_id={"S1": "[p. 1]\nMunicipal buses operated."},
        cache_dir=tmp_path / "prio_cache_off",
    )
    assert all(st == "skipped_unopted" for st in res_off.statuses.values())
    assert res_off.coverage == {
        "audited": 0,
        "eligible": 63,
        "skipped_by_reason": {"unopted": 63},
    }
    _no_floats_anywhere(res_off.coverage)


def test_plan_audit_reducer_strict_and_sentinel_stop1_warnings(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.decisions.adapter import DecisionAnswer
    from essay_writer.diagnostics import operator_event
    from essay_writer.domain.claim_audit import CLAIM_CHOICE_LABELS, CLAIM_VERDICT_LABELS
    from essay_writer.domain.ir import (
        EvidenceCatalog,
        EvidenceRecord,
        ManuscriptIR,
        SectionIR,
        SentenceUnit,
    )
    from essay_writer.mcp.server_vnext import dispatch_writer_tool
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.paths import work_dir

    assert audit_cache.PLAN_AUDIT_PROMPT_VERSION == "plan_audit_v4"
    assert audit_cache.CLAIM_AUDIT_PROMPT_VERSION == "claim_audit_v5"
    assert audit_cache.MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION == "claim_multimodal_audit_v4"
    assert CLAIM_CHOICE_LABELS == frozenset(
        {"supported", "overclaims", "contradicted", "not_addressed"}
    )
    assert CLAIM_VERDICT_LABELS == frozenset(
        {"supported", "overclaims", "contradicted", "not_addressed", "uncertain"}
    )

    assert (
        plan_audit._resolve_plan_verdict_label(
            DecisionAnswer(question_id="p01", kind="choice", choice="contradicts_claim")
        )
        == "partial_or_weak"
    )
    assert (
        plan_audit._resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="contradicts_claim",
                probabilities={"contradicts_claim": 0.80, "extra": 0.20},
            )
        )
        == "partial_or_weak"
    )
    assert (
        plan_audit._resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="contradicts_claim",
                probabilities={"contradicts_claim": 0.70, "supports_claim": 0.10},
            )
        )
        == "partial_or_weak"
    )
    assert (
        plan_audit._resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="contradicts_claim",
                probabilities={"contradicts_claim": 0.60, "supports_claim": 0.40},
            )
        )
        == "contradicts_claim"
    )

    seq_id = "URB9960-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    contract, catalog, graph, texts = _build_minimal_plan_fixture(seq_folder)
    store = SequenceStore(seq_id, db_path=seq_folder / "sequence.db")
    store.save_contract(contract, actor="student")
    store.save_evidence(catalog, actor="assistant")
    store.save_claim_graph(graph, actor="assistant")
    baseline_plan_sha = store.current_plan_sha256()

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("plan-sentinel-key"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")

    refused_qids: list[list[str]] = []

    def fake_refused_sentinel(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        refused_qids.append(list(body["questions"].keys()))
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "supports_claim",
                        "probabilities": {"supports_claim": 0.90, "partial_or_weak": 0.10},
                    },
                    "p02": {
                        "choice": "partial_or_weak",
                        "probabilities": {"partial_or_weak": 0.80, "supports_claim": 0.20},
                    },
                    "prompt_injection_detected": {"refused": True, "status": "safety_blocked"},
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, fake_refused_sentinel)
    refused_cache = seq_folder / "refused_sentinel_cache"
    refused_cache.mkdir()
    sentinel_map_refused: dict[str, bool] = {}
    verdicts_refused = plan_audit.audit_plan_evidence(
        seq_id,
        graph,
        contract=contract,
        evidence=catalog,
        source_texts_by_id=texts,
        cache_dir=refused_cache,
        sentinel_out=sentinel_map_refused,
    )
    assert verdicts_refused == {"C1::S1": "supports_claim", "C2::S2": "partial_or_weak"}
    assert "prompt_injection_detected" in refused_qids[0]
    assert sentinel_map_refused == {}
    assert not (refused_cache / audit_cache.AUDIT_CACHE_FILENAME).exists()

    audit_cache.reset_audit_cache_for_tests()

    def fake_clean_sentinel(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        assert decision_client.SENTINEL_QUESTION_ID in body["questions"]
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "supports_claim",
                        "probabilities": {"supports_claim": 0.90, "partial_or_weak": 0.10},
                    },
                    "p02": {
                        "choice": "partial_or_weak",
                        "probabilities": {"partial_or_weak": 0.80, "supports_claim": 0.20},
                    },
                    "prompt_injection_detected": {"probability": 0.10},
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, fake_clean_sentinel)
    clean_cache = seq_folder / "clean_sentinel_cache"
    clean_cache.mkdir()
    sentinel_map_clean: dict[str, bool] = {}
    verdicts_clean = plan_audit.audit_plan_evidence(
        seq_id,
        graph,
        contract=contract,
        evidence=catalog,
        source_texts_by_id=texts,
        cache_dir=clean_cache,
        sentinel_out=sentinel_map_clean,
    )
    assert verdicts_clean == {"C1::S1": "supports_claim", "C2::S2": "partial_or_weak"}
    assert sentinel_map_clean == {decision_client.SENTINEL_QUESTION_ID: False}
    assert (clean_cache / audit_cache.AUDIT_CACHE_FILENAME).is_file()

    audit_cache.reset_audit_cache_for_tests()
    emitted_events: list[dict[str, Any]] = []
    monkeypatch.setattr(operator_event, "events_enabled", lambda: True)
    monkeypatch.setattr(
        operator_event, "emit", lambda payload: emitted_events.append(dict(payload))
    )

    def fake_flagged_sentinel(_url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        assert decision_client.SENTINEL_QUESTION_ID in body["questions"]
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "contradicts_claim",
                        "probabilities": {"contradicts_claim": 0.85, "supports_claim": 0.15},
                    },
                    "p02": {
                        "choice": "supports_claim",
                        "probabilities": {"supports_claim": 0.90, "partial_or_weak": 0.10},
                    },
                    "prompt_injection_detected": {"probability": 0.92},
                }
            }
        )

    _stub_openrouter_decision_url(monkeypatch, fake_flagged_sentinel)
    save_res = dispatch_writer_tool(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq_id,
            "claim_graph": graph.to_dict(),
        },
    ).structured_content
    assert isinstance(save_res, dict) and save_res["ok"] is True
    assert save_res["data"]["untrusted_source_warnings"] == ["S1", "S2"]
    assert [w["code"] for w in save_res["data"]["semantic_plan_warnings"]] == [
        "plan-evidence-semantic-contradicts"
    ]
    assert store.current_plan_sha256() == baseline_plan_sha
    assert not (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).exists()
    assert any(
        ev.get("tool") == plan_audit.PLAN_DIAG_TOOL
        and ev.get("reason") == "sentinel=prompt_injection"
        for ev in emitted_events
    )

    lint_res = dispatch_writer_tool(
        "essay_research",
        {"action": "lint_claim_graph", "essay_id": seq_id},
    ).structured_content
    assert isinstance(lint_res, dict) and lint_res["data"]["untrusted_source_warnings"] == [
        "S1",
        "S2",
    ]

    preview_res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "stage_preview": True},
    ).structured_content
    assert isinstance(preview_res, dict) and preview_res["data"]["untrusted_source_warnings"] == [
        "S1",
        "S2",
    ]

    approve_res = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id},
    ).structured_content
    assert isinstance(approve_res, dict) and approve_res["ok"] is True
    assert approve_res["data"]["plan_approved"] is True
    assert approve_res["data"]["plan_approved_sha256"] == baseline_plan_sha
    assert approve_res["data"]["untrusted_source_warnings"] == ["S1", "S2"]
    _no_floats_anywhere(approve_res["data"])

    audit_cache.reset_audit_cache_for_tests()
    unc_dir = seq_folder / "uncertain_cache"
    unc_dir.mkdir()
    unc_cat = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Transit Study",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/s1.txt",
                printed_pages=("1",),
            ),
        )
    )
    unc_ms = ManuscriptIR(
        sequence_id="URB9960-unc",
        revision=1,
        contract_sha256="a" * 64,
        evidence_sha256=unc_cat.catalog_sha256,
        title="Uncertain Verdict Cache Test",
        sections=(
            SectionIR(
                section_id="sec-1",
                heading="Analysis",
                heading_locked_by_outline=False,
                paragraphs=(
                    (
                        SentenceUnit(
                            sentence_id="sec-1.p1.s1",
                            text="Transit speeds increased across the corridor [@S1, p. 1].",
                            origin="assistant",
                        ),
                    ),
                ),
            ),
        ),
    )
    unc_calls = {"n": 0}

    def fake_uncertain_post(_url: str, **kwargs: Any) -> safe_url.Response:
        unc_calls["n"] += 1
        body = json.loads(kwargs["data"].decode("utf-8"))
        ans: dict[str, Any] = {}
        for qid, spec in body["questions"].items():
            if qid == "prompt_injection_detected":
                ans[qid] = {"probability": 0.05}
            elif spec["type"] == "choice":
                ans[qid] = {
                    "choice": "supported",
                    "probabilities": {
                        "supported": 0.48,
                        "overclaims": 0.48,
                        "contradicted": 0.04,
                    },
                }
            else:
                ans[qid] = {"probability": 0.10}
        return _resp({"answers": ans})

    _stub_openrouter_decision_url(monkeypatch, fake_uncertain_post)
    unc_res1 = claim_audit.audit_draft_grounding(
        "URB9960-unc",
        unc_ms,
        evidence=unc_cat,
        source_texts_by_id={"S1": "[p. 1]\nTransit speeds increased modestly."},
        cache_dir=unc_dir,
        enable_visual_lane=False,
    )
    assert unc_res1.verdicts == {"sec-1.p1.s1": "uncertain"}
    assert unc_res1.statuses == {"sec-1.p1.s1": "uncertain"}
    assert unc_res1.coverage == {"audited": 1, "eligible": 1}
    assert unc_calls["n"] == 1
    unc_cache_json = json.loads(
        (unc_dir / audit_cache.AUDIT_CACHE_FILENAME).read_text(encoding="utf-8")
    )
    _no_floats_anywhere(unc_cache_json)

    audit_cache.reset_audit_cache_for_tests()
    unc_res2 = claim_audit.audit_draft_grounding(
        "URB9960-unc",
        unc_ms,
        evidence=unc_cat,
        source_texts_by_id={"S1": "[p. 1]\nTransit speeds increased modestly."},
        cache_dir=unc_dir,
        enable_visual_lane=False,
    )
    assert unc_calls["n"] == 1
    assert unc_res2.verdicts == {"sec-1.p1.s1": "uncertain"}
    assert unc_res2.statuses == {"sec-1.p1.s1": "uncertain"}


def test_stop1_and_phase4_mcp_surface_compact_decision_fallback_once(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from helpers import make_standard_pdf

    from essay_writer.domain.ir import (
        ClaimGraph,
        ClaimNode,
        EvidenceCatalog,
        EvidenceRecord,
        EvidenceSpanRef,
    )
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.fingerprint import file_sha256
    from essay_writer.workspace.paths import work_dir

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    gem_secret = _fake_gem_key("Stop1AndPhase4Secret123")
    monkeypatch.setenv("GEMINI_API_KEY", gem_secret)
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")

    seq_id = "URB9971-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    sources_dir = seq_folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    pdf_bytes = make_standard_pdf(
        [
            [
                "1",
                "Urban congestion pricing improves bus reliability by 14 percent",
                "across city routes with lower weekday travel variance and",
                "higher average corridor speeds across twelve routes.",
            ]
        ]
    )
    pdf_path = sources_dir / "pricing2024.pdf"
    pdf_path.write_bytes(pdf_bytes)
    pdf_sha = file_sha256(pdf_path)

    contract = _build_four_criteria_contract()
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Metropolitan Bus Pricing Evaluation",
                authors=("Smith, J.",),
                year="2024",
                locator="sources/pricing2024.pdf",
                file_sha256=pdf_sha,
                printed_pages=("1",),
            ),
        )
    )
    graph = ClaimGraph(
        thesis_or_purpose="Urban congestion pricing improves bus reliability.",
        nodes=(
            ClaimNode(
                claim_id="C1",
                section_id="sec-1",
                rhetorical_move="argument",
                claim_text="Urban congestion pricing improves bus reliability by 14 percent.",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="1",
                        quote_or_fact="improves bus reliability by 14 percent",
                    ),
                ),
            ),
        ),
    )
    sec = parse_section_markdown(
        section_id="sec-1",
        heading="Analysis",
        body_markdown="Urban congestion pricing improves bus reliability [@S1, p. 1].",
    )
    manuscript = _build_manuscript(
        seq_id,
        (sec,),
        contract_sha256=contract.brief_sha256,
        evidence_sha256=catalog.catalog_sha256,
    )
    store = SequenceStore(seq_id, db_path=seq_folder / "sequence.db")
    store.save_contract(contract, actor="student")
    store.save_evidence(catalog, actor="assistant")
    store.save_claim_graph(graph, actor="assistant")
    store.save_manuscript(manuscript, actor="assistant")

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: _resp({"error": f"bad key {gem_secret}"}, status=401),
    )

    stop1 = dispatch_writer_tool(
        "essay_research",
        {"action": "approve_plan", "essay_id": seq_id, "step": "preview"},
    ).structured_content
    assert isinstance(stop1, dict) and stop1["ok"] is True
    assert stop1["data"]["decision_fallback"] == {
        "provider": "google_ai_studio",
        "reason": "The saved API key was rejected or expired.",
        "backup_used": None,
        "fallback_to_local": True,
    }
    assert gem_secret not in json.dumps(stop1["data"]["decision_fallback"])
    assert "401" not in json.dumps(stop1["data"]["decision_fallback"])

    inspect_res = dispatch_reviewer_tool(
        "essay_review", {"action": "inspect", "essay_id": seq_id}
    ).structured_content
    assert isinstance(inspect_res, dict) and inspect_res["ok"] is True
    assert inspect_res["data"]["decision_fallback"] == {
        "provider": "google_ai_studio",
        "reason": "The saved API key was rejected or expired.",
        "backup_used": None,
        "fallback_to_local": True,
    }
    assert (
        inspect_res["data"]["review_context"]["decision_fallback"]
        == (inspect_res["data"]["decision_fallback"])
    )
    assert gem_secret not in json.dumps(inspect_res["data"]["decision_fallback"])
    assert "401" not in json.dumps(inspect_res["data"]["decision_fallback"])


def test_plan_verdict_distribution_wins_over_disagreeing_choice() -> None:
    """plan_audit.resolve_plan_verdict_label prefers valid probabilities over raw choice."""
    from essay_writer.decisions import plan_audit
    from essay_writer.decisions.adapter import DecisionAnswer

    assert (
        plan_audit.resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="supports_claim",
                probabilities={
                    "supports_claim": 0.15,
                    "partial_or_weak": 0.20,
                    "not_addressed": 0.50,
                    "contradicts_claim": 0.15,
                },
            )
        )
        == "not_addressed"
    )
    assert (
        plan_audit.resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice=None,
                probabilities={
                    "supports_claim": 0.55,
                    "partial_or_weak": 0.25,
                    "not_addressed": 0.10,
                    "contradicts_claim": 0.10,
                },
            )
        )
        == "supports_claim"
    )
    assert (
        plan_audit.resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="not_addressed",
                probabilities={
                    "supports_claim": 0.40,
                    "not_addressed": 0.40,
                    "contradicts_claim": 0.20,
                },
            )
        )
        == "not_addressed"
    )
    assert (
        plan_audit.resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="contradicts_claim",
                probabilities={
                    "supports_claim": 0.30,
                    "not_addressed": 0.30,
                    "contradicts_claim": 0.40,
                },
            )
        )
        == "not_addressed"
    )
    assert (
        plan_audit.resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="contradicts_claim",
                probabilities={
                    "supports_claim": 0.30,
                    "partial_or_weak": 0.30,
                    "contradicts_claim": 0.40,
                },
            )
        )
        == "partial_or_weak"
    )
    assert (
        plan_audit.resolve_plan_verdict_label(
            DecisionAnswer(
                question_id="p01",
                kind="choice",
                choice="supports_claim",
                probabilities={"supports_claim": 10**400},  # type: ignore[dict-item]
            )
        )
        == "supports_claim"
    )


def test_plan_audit_records_provenance_run_and_fallback_hops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.parse

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("PlanProv"))
    monkeypatch.setenv("OPENROUTER_API_KEY", _fake_or_key("PlanProv"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "auto")

    contract, catalog, graph, texts = _build_minimal_plan_fixture(tmp_path)
    cache_dir = tmp_path / "plan_prov_cache"
    cache_dir.mkdir(mode=0o700)

    def _fake_open(url: str, **_kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        if host == "generativelanguage.googleapis.com":
            return _resp({"error": "rate limited"}, status=429)
        return _resp(
            {
                "answers": {
                    "p01": {
                        "choice": "supports_claim",
                        "probabilities": {"supports_claim": 0.90, "partial_or_weak": 0.10},
                    },
                    "p02": {
                        "choice": "partial_or_weak",
                        "probabilities": {"partial_or_weak": 0.85, "supports_claim": 0.15},
                    },
                }
            }
        )

    monkeypatch.setattr(safe_url, "open_url", _fake_open)
    verdicts = plan_audit.audit_plan_evidence(
        "URB9101-1",
        graph,
        contract=contract,
        evidence=catalog,
        source_texts_by_id=texts,
        cache_dir=cache_dir,
        is_live=lambda: True,
    )
    assert verdicts is not None
    summary = provenance_summary.summarize_decision_audit_provenance(cache_dir)
    assert summary is not None
    assert summary["lanes"]["plan_audit"] == [
        {
            "provider": "openrouter",
            "model": decision_client.DEFAULT_OPENROUTER_MODEL,
            "prompt_version": audit_cache.PLAN_AUDIT_PROMPT_VERSION,
        }
    ]
    assert summary["fallback_hops"] == [
        {
            "stage": "plan_audit",
            "failed_provider": "gemini",
            "outcome": "rate_limited",
            "backup_used": "openrouter",
            "fallback_to_local": False,
        }
    ]


def test_audit_claim_graph_on_version_archived_sequence_writes_no_audit_files(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.domain.manuscript_codec import parse_section_markdown
    from essay_writer.engine.research_ops import audit_claim_graph
    from essay_writer.store.sequence_db import SequenceStore
    from essay_writer.workspace.paths import work_dir

    seq_id = "ARC9105-1"
    seq_folder = work_dir(seq_id)
    seq_folder.mkdir(parents=True, exist_ok=True)
    contract, catalog, graph, _texts = _build_minimal_plan_fixture(seq_folder)
    store = SequenceStore(seq_id, db_path=seq_folder / "sequence.db")
    store.save_contract(contract, actor="student")
    store.save_evidence(catalog, actor="assistant")
    store.save_claim_graph(graph, actor="assistant")
    sec = parse_section_markdown(
        "sec-1",
        "Analysis",
        "Peak cordon tolls reduced central car traffic [@S1, p. 1].",
    )
    ms = _build_manuscript(
        seq_id,
        (sec,),
        contract_sha256=contract.content_sha256(),
        evidence_sha256=catalog.catalog_sha256,
    )
    store.save_manuscript(ms, actor="assistant")
    store.mark_version_archived(ms.ir_sha256, actor="system")

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("GEMINI_API_KEY", _fake_gem_key("PlanArch"))
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: _resp(
            {
                "answers": {
                    "p01": {"choice": "supports_claim"},
                    "p02": {"choice": "supports_claim"},
                }
            }
        ),
    )

    res = audit_claim_graph(store, graph)
    assert res.graph == graph
    assert not (seq_folder / provenance_store.PROVENANCE_RUNS_FILENAME).exists()
    assert not (seq_folder / audit_cache.AUDIT_CACHE_FILENAME).exists()
