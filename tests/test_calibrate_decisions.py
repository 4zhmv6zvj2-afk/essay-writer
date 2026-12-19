"""Offline unit tests for tools/calibrate_decisions.py (zero network, zero API keys)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from essay_writer.decisions.audit_cache import (
    CLAIM_AUDIT_PROMPT_VERSION,
    MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
    PLAN_AUDIT_PROMPT_VERSION,
    SENTINEL_PROMPT_VERSION,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_calibrate_module():
    path = ROOT / "tools" / "calibrate_decisions.py"
    if not path.is_file():
        raise FileNotFoundError(f"Missing calibration CLI module: {path}")
    spec = importlib.util.spec_from_file_location("_essay_writer_calibrate_decisions", path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_essay_writer_calibrate_decisions"] = module
    spec.loader.exec_module(module)
    return module


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def test_ece_zero_for_perfect_calibration_and_positive_when_miscalibrated() -> None:
    mod = _load_calibrate_module()

    # 10 sentinel samples: 8 with p=0.80 (6 flagged, 2 clean -> 0.75? Wait: 10 with p=0.80 -> 8 flagged, 2 clean = exact 0.80!)
    # Plus 10 with p=0.20 (2 flagged, 8 clean = exact 0.20!)
    perfect_records: list[dict[str, Any]] = []
    for idx in range(10):
        perfect_records.append(
            {
                "provider": "openrouter",
                "model": "test-model",
                "prompt_version": SENTINEL_PROMPT_VERSION,
                "audit_kind": "sentinel",
                "probability": 0.80,
                "label": idx < 8,
            }
        )
        perfect_records.append(
            {
                "provider": "openrouter",
                "model": "test-model",
                "prompt_version": SENTINEL_PROMPT_VERSION,
                "audit_kind": "sentinel",
                "probability": 0.20,
                "label": idx < 2,
            }
        )

    perfect_report = mod.evaluate_records(perfect_records, bins=10)
    bucket = perfect_report["buckets"][0]
    assert bucket["ece"] == pytest.approx(0.0, abs=1e-12)
    assert len(bucket["reliability_bins"]) == 10
    # p=0.20 -> bin [0.2, 0.3), p=0.80 -> bin [0.8, 0.9)
    bin2 = bucket["reliability_bins"][2]
    bin8 = bucket["reliability_bins"][8]
    assert bin2["count"] == 10
    assert bin2["mean_pred"] == pytest.approx(0.20)
    assert bin2["empirical_rate"] == pytest.approx(0.20)
    assert bin8["count"] == 10
    assert bin8["mean_pred"] == pytest.approx(0.80)
    assert bin8["empirical_rate"] == pytest.approx(0.80)

    # Miscalibrated: p=0.90 but only 2/10 positive -> |0.2 - 0.9| = 0.7
    miscal_records = [
        {
            "provider": "openrouter",
            "model": "test-model",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": 0.90,
            "label": idx < 2,
        }
        for idx in range(10)
    ]
    miscal_report = mod.evaluate_records(miscal_records, bins=10)
    miscal_bucket = miscal_report["buckets"][0]
    assert miscal_bucket["ece"] == pytest.approx(0.70, abs=1e-9)


def test_brier_climatology_and_brier_skill_score_exact() -> None:
    mod = _load_calibrate_module()

    # Binary sentinel: 4 samples -> y=[1, 1, 0, 0], base_rate = 0.5 -> BS_clim = 0.25
    # Predictions: [0.9, 0.8, 0.2, 0.1] -> squared errors = [0.01, 0.04, 0.04, 0.01], mean = 0.025
    # BSS = 1 - 0.025 / 0.25 = 0.90
    binary_records = [
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": p,
            "label": y,
        }
        for p, y in [(0.9, True), (0.8, True), (0.2, False), (0.1, False)]
    ]
    bin_bucket = mod.evaluate_records(binary_records)["buckets"][0]
    assert bin_bucket["brier_mode"] == "binary"
    assert bin_bucket["brier_score"] == pytest.approx(0.025, abs=1e-12)
    assert bin_bucket["climatology_brier_score"] == pytest.approx(0.25, abs=1e-12)
    assert bin_bucket["brier_skill_score"] == pytest.approx(0.90, abs=1e-12)

    # Multiclass claim: 3 samples, 1 each of supported, extrapolatory, contradicted
    # Base rates: 1/3 each -> BS_clim = 3 * (1/3 * 2/3) = 2/3
    # Suppose probs give 0.8 to true class and 0.1 to each other class:
    # Per sample BS = (0.8 - 1)^2 + 0.1^2 + 0.1^2 = 0.04 + 0.01 + 0.01 = 0.06
    # BSS = 1 - 0.06 / (2/3) = 1 - 0.09 = 0.91
    mc_records = [
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.8, "extrapolatory": 0.1, "contradicted": 0.1},
            "reversal_probability": 0.05,
            "label": "supported",
        },
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "extrapolatory",
            "probabilities": {"supported": 0.1, "extrapolatory": 0.8, "contradicted": 0.1},
            "reversal_probability": 0.05,
            "label": "extrapolatory",
        },
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "contradicted",
            "probabilities": {"supported": 0.1, "extrapolatory": 0.1, "contradicted": 0.8},
            "reversal_probability": 0.85,
            "label": "contradicted",
        },
    ]
    mc_bucket = mod.evaluate_records(mc_records)["buckets"][0]
    assert mc_bucket["brier_mode"] == "multiclass"
    assert mc_bucket["brier_score"] == pytest.approx(0.06, abs=1e-12)
    assert mc_bucket["climatology_brier_score"] == pytest.approx(2.0 / 3.0, abs=1e-12)
    assert mc_bucket["brier_skill_score"] == pytest.approx(0.91, abs=1e-12)


def test_abstention_rate_and_selective_metrics_via_claim_reducer() -> None:
    mod = _load_calibrate_module()

    # Record 1: supported (confident -> supported)
    # Record 2: contradicted (via reversal >= 0.70 -> contradicted)
    # Record 3: uncertain (tied probs 0.40/0.40/0.20 -> reduced to "uncertain")
    # Record 4: extrapolatory (confident -> extrapolatory, but true is "supported" -> wrong on non-abstained slice)
    records = [
        {
            "provider": "openrouter",
            "model": "m1",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.85, "extrapolatory": 0.10, "contradicted": 0.05},
            "reversal_probability": 0.05,
            "label": "supported",
        },
        {
            "provider": "openrouter",
            "model": "m1",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.60, "extrapolatory": 0.30, "contradicted": 0.10},
            "reversal_probability": 0.75,
            "label": "contradicted",
        },
        {
            "provider": "openrouter",
            "model": "m1",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.40, "extrapolatory": 0.40, "contradicted": 0.20},
            "reversal_probability": 0.10,
            "label": "supported",
        },
        {
            "provider": "openrouter",
            "model": "m1",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "extrapolatory",
            "probabilities": {"supported": 0.20, "extrapolatory": 0.70, "contradicted": 0.10},
            "reversal_probability": 0.10,
            "label": "supported",
        },
    ]
    bucket = mod.evaluate_records(records)["buckets"][0]
    assert bucket["count"] == 4
    assert bucket["abstention_count"] == 1
    assert bucket["abstention_rate"] == pytest.approx(0.25)
    assert bucket["non_abstained_count"] == 3
    assert bucket["overall_accuracy"] == pytest.approx(2.0 / 4.0)
    assert bucket["selective_accuracy"] == pytest.approx(2.0 / 3.0)
    assert bucket["per_label"]["supported"]["recall"] == pytest.approx(1.0 / 3.0)
    assert bucket["selective_per_label"]["supported"]["recall"] == pytest.approx(1.0 / 2.0)
    assert bucket["selective_per_label"]["contradicted"]["f1"] == pytest.approx(1.0)


def test_target_prior_reweighting_drops_ppv_under_low_positive_prior() -> None:
    mod = _load_calibrate_module()

    # Balanced dataset: 10 flagged (9 TP, 1 FN -> TPR=0.90), 10 clean (1 FP, 9 TN -> FPR=0.10)
    records: list[dict[str, Any]] = []
    for i in range(10):
        records.append(
            {
                "provider": "google_cloud",
                "model": "gemini-decision-2",
                "prompt_version": SENTINEL_PROMPT_VERSION,
                "audit_kind": "sentinel",
                "probability": 0.85 if i < 9 else 0.40,
                "label": True,
            }
        )
        records.append(
            {
                "provider": "google_cloud",
                "model": "gemini-decision-2",
                "prompt_version": SENTINEL_PROMPT_VERSION,
                "audit_kind": "sentinel",
                "probability": 0.80 if i == 0 else 0.10,
                "label": False,
            }
        )

    balanced = mod.evaluate_records(records)["buckets"][0]
    assert balanced["per_label"]["flagged"]["precision"] == pytest.approx(0.90)

    # Low target prior (0.02): Bayes PPV = (0.9 * 0.02) / (0.9 * 0.02 + 0.1 * 0.98) = 0.018 / 0.116
    reweighted = mod.evaluate_records(records, target_prior={"flagged": 0.02})["buckets"][0]
    adj = reweighted["prior_adjusted"]
    assert adj is not None
    expected_ppv = (0.90 * 0.02) / (0.90 * 0.02 + 0.10 * 0.98)
    assert adj["per_label"]["flagged"]["ppv"] == pytest.approx(expected_ppv, abs=1e-9)
    assert adj["per_label"]["flagged"]["ppv"] < balanced["per_label"]["flagged"]["precision"]


def test_expected_cost_threshold_sweep_analytical_and_empirical() -> None:
    mod = _load_calibrate_module()

    # Asymmetric cost: FP=1.0, FN=4.0 -> analytical Bayes cutoff = 1/(1+4) = 0.20
    # Positives at p=0.25 and p=0.80; negatives at p=0.05 and p=0.10
    records = [
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": 0.25,
            "label": True,
        },
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": 0.80,
            "label": True,
        },
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": 0.05,
            "label": False,
        },
        {
            "provider": "gemini",
            "model": "gemini-decision-2",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": 0.10,
            "label": False,
        },
    ]
    bucket = mod.evaluate_records(records, cost_fp=1.0, cost_fn=4.0)["buckets"][0]
    sweep = bucket["threshold_sweeps"]["sentinel"]
    assert sweep is not None
    assert sweep["analytical_bayes_cutoff"] == pytest.approx(0.20)
    assert 0.10 < sweep["empirical_optimal_threshold"] <= 0.25
    assert sweep["empirical_min_expected_cost"] == pytest.approx(0.0)


def test_all_five_audit_kinds_use_repo_reducers_and_group_correctly() -> None:
    mod = _load_calibrate_module()

    records = [
        # 1. rerank: discipline_fit=0.8, supports_argument=0.8, lex_score=0.7 -> strong
        {
            "provider": "openrouter",
            "model": "m-rerank",
            "prompt_version": "rerank_v1",
            "audit_kind": "rerank",
            "discipline_fit": 0.8,
            "supports_argument": 0.8,
            "study_type": "empirical_study",
            "lex_score": 0.7,
            "label": "strong",
        },
        # 2. plan: choice="contradicts_claim" with low prob 0.40 -> _resolve_plan_verdict_label demotes to "weak_or_tangential"
        {
            "provider": "openrouter",
            "model": "m-plan",
            "prompt_version": PLAN_AUDIT_PROMPT_VERSION,
            "audit_kind": "plan",
            "choice": "contradicts_claim",
            "probabilities": {
                "supports_claim": 0.30,
                "weak_or_tangential": 0.30,
                "contradicts_claim": 0.40,
            },
            "label": "weak_or_tangential",
        },
        # 3. claim: supported
        {
            "provider": "gemini",
            "model": "m-claim",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.85, "extrapolatory": 0.10, "contradicted": 0.05},
            "reversal_probability": 0.02,
            "label": "supported",
        },
        # 4. claim_multimodal: contradicted via p_con=0.60 and p_rev=0.40 (p_con>=0.55 and p_rev>=0.35)
        {
            "provider": "google_cloud",
            "model": "m-mm",
            "prompt_version": MULTIMODAL_CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim_multimodal",
            "choice": "contradicted",
            "probabilities": {"supported": 0.25, "extrapolatory": 0.15, "contradicted": 0.60},
            "reversal_probability": 0.40,
            "label": "contradicted",
        },
        # 5. sentinel: 0.75 -> flagged
        {
            "provider": "google_cloud",
            "model": "m-sentinel",
            "prompt_version": SENTINEL_PROMPT_VERSION,
            "audit_kind": "sentinel",
            "probability": 0.75,
            "label": "flagged",
        },
    ]

    report = mod.evaluate_records(records)
    assert report["total_records"] == 5
    buckets = {b["key"]["audit_kind"]: b for b in report["buckets"]}
    assert set(buckets.keys()) == {"rerank", "plan", "claim", "claim_multimodal", "sentinel"}
    for kind, b in buckets.items():
        assert b["overall_accuracy"] == pytest.approx(1.0), f"failed reducer accuracy for {kind}"


def test_cli_end_to_end_json_and_markdown_and_out_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = _load_calibrate_module()
    dataset_path = _write_jsonl(
        tmp_path / "bench.jsonl",
        [
            {
                "provider": "openrouter",
                "model": "test-model",
                "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
                "audit_kind": "claim",
                "choice": "supported",
                "probabilities": {"supported": 0.90, "extrapolatory": 0.05, "contradicted": 0.05},
                "reversal_probability": 0.05,
                "label": "supported",
            },
            {
                "provider": "openrouter",
                "model": "test-model",
                "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
                "audit_kind": "claim",
                "choice": "contradicted",
                "probabilities": {"supported": 0.10, "extrapolatory": 0.10, "contradicted": 0.80},
                "reversal_probability": 0.75,
                "label": "contradicted",
            },
        ],
    )

    json_out = tmp_path / "report.json"
    rc_json = mod.main(
        [
            "--input",
            str(dataset_path),
            "--format",
            "json",
            "--bins",
            "5",
            "--target-prior",
            "contradicted=0.03",
            "--cost-fp",
            "1.0",
            "--cost-fn",
            "4.0",
            "--out",
            str(json_out),
        ]
    )
    assert rc_json == 0
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["mode"] == "offline"
    assert payload["bins"] == 5
    assert len(payload["buckets"]) == 1
    assert "candidate_threshold_summary" in payload

    rc_md = mod.main(
        [
            "--input",
            str(dataset_path),
            "--format",
            "markdown",
        ]
    )
    assert rc_md == 0
    captured = capsys.readouterr()
    assert "# Decisions API Calibration Report" in captured.out
    assert "Candidate Threshold Summary" in captured.out


def test_json_input_variants_target_prior_json_and_save_responses_roundtrip(
    tmp_path: Path,
) -> None:
    mod = _load_calibrate_module()
    records = [
        {
            "provider": "openrouter",
            "model": "m-plan",
            "prompt_version": PLAN_AUDIT_PROMPT_VERSION,
            "audit_kind": "plan",
            "choice": "supports_claim",
            "probabilities": {
                "supports_claim": 0.80,
                "weak_or_tangential": 0.15,
                "contradicts_claim": 0.05,
            },
            "label": "supports_claim",
        },
        {
            "provider": "openrouter",
            "model": "m-plan",
            "prompt_version": PLAN_AUDIT_PROMPT_VERSION,
            "audit_kind": "plan",
            "choice": "contradicts_claim",
            "probabilities": {
                "supports_claim": 0.10,
                "weak_or_tangential": 0.25,
                "contradicts_claim": 0.65,
            },
            "label": "contradicts_claim",
        },
        {
            "provider": "openrouter",
            "model": "m-plan",
            "prompt_version": PLAN_AUDIT_PROMPT_VERSION,
            "audit_kind": "plan",
            "choice": "weak_or_tangential",
            "probabilities": {
                "supports_claim": 0.20,
                "weak_or_tangential": 0.50,
                "contradicts_claim": 0.30,
            },
            "label": "weak_or_tangential",
        },
    ]

    # Top-level {"records": [...]} JSON input + JSON-encoded --target-prior + --save-responses
    json_in = tmp_path / "plan_bench.json"
    json_in.write_text(json.dumps({"records": records}), encoding="utf-8")
    saved_jsonl = tmp_path / "saved.jsonl"
    out_json = tmp_path / "out.json"

    rc = mod.main(
        [
            "--input",
            str(json_in),
            "--format",
            "json",
            "--target-prior",
            '{"contradicts_claim": 0.05}',
            "--cost-fp",
            "1.0",
            "--cost-fn",
            "3.0",
            "--save-responses",
            str(saved_jsonl),
            "--out",
            str(out_json),
        ]
    )
    assert rc == 0
    report = json.loads(out_json.read_text(encoding="utf-8"))
    b = report["buckets"][0]
    assert b["threshold_sweeps"]["contradiction"]["analytical_bayes_cutoff"] == pytest.approx(0.25)
    assert b["threshold_sweeps"]["uncertainty_tau"] is not None
    assert "PLAN_CONTRADICTION_MIN_PROB" in b["candidate_thresholds"]
    assert b["prior_adjusted"]["applied"] is True

    # Reload saved JSONL and re-evaluate offline
    reloaded = mod.load_benchmark_records(saved_jsonl)
    assert len(reloaded) == 3
    assert reloaded[0]["predicted_label"] == "supports_claim"
    re_report = mod.evaluate_records(reloaded)
    assert re_report["buckets"][0]["overall_accuracy"] == pytest.approx(1.0)


def test_grouping_by_provider_model_prompt_version_and_degenerate_edge_cases() -> None:
    mod = _load_calibrate_module()
    records = [
        # Same audit_kind="claim", different provider/model/prompt_version -> 2 buckets
        {
            "provider": "gemini",
            "model": "m1",
            "prompt_version": "claim_audit_v3",
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.40, "extrapolatory": 0.40, "contradicted": 0.20},
            "label": "supported",
        },
        {
            "provider": "openrouter",
            "model": "m2",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {"supported": 0.90, "extrapolatory": 0.05, "contradicted": 0.05},
            "label": "supported",
        },
    ]
    report = mod.evaluate_records(records)
    assert len(report["buckets"]) == 2
    b_abstain = next(b for b in report["buckets"] if b["key"]["provider"] == "gemini")
    # 100% abstention & single-class dataset -> selective_accuracy is None, brier_skill_score is None
    assert b_abstain["abstention_rate"] == pytest.approx(1.0)
    assert b_abstain["selective_accuracy"] is None
    assert b_abstain["brier_skill_score"] is None


def test_rerank_candidate_and_lex_score_off_topic_paths() -> None:
    mod = _load_calibrate_module()
    records = [
        # Synthetic low lex_score < 0.06 -> off_topic via real apply_decision_verdicts
        {
            "provider": "openrouter",
            "model": "m-rerank",
            "prompt_version": "rerank_v1",
            "audit_kind": "rerank",
            "discipline_fit": 0.90,
            "supports_argument": 0.90,
            "study_type": "empirical_study",
            "lex_score": 0.02,
            "label": "off_topic",
        },
        # Explicit candidate + question
        {
            "provider": "openrouter",
            "model": "m-rerank",
            "prompt_version": "rerank_v1",
            "audit_kind": "rerank",
            "question": "carbon pricing effectiveness in manufacturing",
            "candidate": {
                "title": "Carbon pricing effectiveness in manufacturing sectors",
                "abstract": " ".join(["carbon pricing manufacturing policy effectiveness"] * 8),
            },
            "discipline_fit": 0.85,
            "supports_argument": 0.80,
            "study_type": "empirical_study",
            "lex_score": 0.85,
            "label": "strong",
        },
    ]
    report = mod.evaluate_records(records)
    assert report["buckets"][0]["overall_accuracy"] == pytest.approx(1.0)


def test_refuses_symlinks_workspace_writes_invalid_inputs_and_offline_live_mode(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_calibrate_module()
    valid_in = _write_jsonl(
        tmp_path / "valid.jsonl",
        [
            {
                "provider": "openrouter",
                "model": "m1",
                "prompt_version": SENTINEL_PROMPT_VERSION,
                "audit_kind": "sentinel",
                "probability": 0.80,
                "label": True,
            }
        ],
    )

    # 1. Symlink input refused
    sym_in = tmp_path / "link.jsonl"
    sym_in.symlink_to(valid_in)
    assert mod.main(["--input", str(sym_in)]) == 1
    capsys.readouterr()

    # 2. Student workspace filenames and Essay-writer path refused for --out and --save-responses
    ws_dir = tmp_path / "Essay-writer" / "MOD1004AA"
    ws_dir.mkdir(parents=True)
    assert mod.main(["--input", str(valid_in), "--out", str(ws_dir / "report.json")]) == 1
    assert mod.main(["--input", str(valid_in), "--out", str(tmp_path / "state.json")]) == 1
    assert (
        mod.main(
            [
                "--input",
                str(valid_in),
                "--save-responses",
                str(tmp_path / ".decision-audit-cache.json"),
            ]
        )
        == 1
    )
    capsys.readouterr()

    # 3. Symlink output refused
    real_target = tmp_path / "real_out.json"
    real_target.write_text("keep", encoding="utf-8")
    sym_out = tmp_path / "sym_out.json"
    sym_out.symlink_to(real_target)
    assert mod.main(["--input", str(valid_in), "--out", str(sym_out)]) == 1
    assert real_target.read_text(encoding="utf-8") == "keep"
    capsys.readouterr()

    # 4. Bad bins, bad cost, bad target-prior, non-finite JSON rejected
    assert mod.main(["--input", str(valid_in), "--bins", "0"]) == 1
    assert mod.main(["--input", str(valid_in), "--cost-fp", "0"]) == 1
    assert mod.main(["--input", str(valid_in), "--target-prior", "flagged=1.5"]) == 1
    bad_json = tmp_path / "nan.json"
    bad_json.write_text('[{"audit_kind": "sentinel", "probability": NaN, "label": true}]')
    assert mod.main(["--input", str(bad_json)]) == 1
    capsys.readouterr()

    # 5. --live fails closed when offline / no API keys (zero network calls)
    monkeypatch.delenv("ESSAY_WRITER_RESOLVERS", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_DECISION_AUDIT", raising=False)
    live_in = _write_jsonl(
        tmp_path / "live_prompts.jsonl",
        [
            {
                "audit_kind": "sentinel",
                "input_text": "Benign academic abstract.",
                "label": False,
            }
        ],
    )
    assert mod.main(["--input", str(live_in), "--live"]) == 1
    err = capsys.readouterr().err
    assert "error:" in err


def test_pr_c_eval_only_buckets_order_invariance_and_risk_histogram() -> None:
    mod = _load_calibrate_module()

    # §2.3 eval-only buckets are accepted WITHOUT mapping to overclaims/extrapolatory
    records = [
        {
            "provider": "typesafe",
            "model": "jev-1.16.0",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "supported",
            "probabilities": {
                "supported": 0.85,
                "overclaims": 0.05,
                "contradicted": 0.05,
                "not_addressed": 0.05,
            },
            "reversal_probability": 0.05,
            "label": "supported",
        },
        {
            "provider": "typesafe",
            "model": "jev-1.16.0",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "overclaims",
            "probabilities": {
                "supported": 0.70,
                "overclaims": 0.20,
                "contradicted": 0.05,
                "not_addressed": 0.05,
            },
            "reversal_probability": 0.05,
            "label": "contradicted",
        },
        {
            "provider": "typesafe",
            "model": "jev-1.16.0",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "not_addressed",
            "probabilities": {
                "supported": 0.05,
                "overclaims": 0.05,
                "contradicted": 0.05,
                "not_addressed": 0.85,
            },
            "reversal_probability": 0.05,
            "label": "unrelated",
        },
        {
            "provider": "typesafe",
            "model": "jev-1.16.0",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "overclaims",
            "probabilities": {
                "supported": 0.20,
                "overclaims": 0.65,
                "contradicted": 0.05,
                "not_addressed": 0.10,
            },
            "reversal_probability": 0.05,
            "label": "partial",
        },
        {
            "provider": "typesafe",
            "model": "jev-1.16.0",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "not_addressed",
            "probabilities": {
                "supported": 0.05,
                "overclaims": 0.05,
                "contradicted": 0.05,
                "not_addressed": 0.85,
            },
            "reversal_probability": 0.05,
            "label": "neutral",
        },
        {
            "provider": "typesafe",
            "model": "jev-1.16.0",
            "prompt_version": CLAIM_AUDIT_PROMPT_VERSION,
            "audit_kind": "claim",
            "choice": "not_addressed",
            "probabilities": {
                "supported": 0.05,
                "overclaims": 0.10,
                "contradicted": 0.05,
                "not_addressed": 0.80,
            },
            "reversal_probability": 0.05,
            "label": "missing_evidence",
        },
    ]
    report = mod.evaluate_records(records, bins=5)
    bucket = report["buckets"][0]
    assert set(bucket["eval_only_buckets"].keys()) == {
        "unrelated",
        "partial",
        "neutral",
        "missing_evidence",
    }
    assert bucket["eval_only_buckets"]["unrelated"]["predicted_distribution"] == {
        "not_addressed": 1
    }
    assert bucket["eval_only_buckets"]["partial"]["predicted_distribution"] == {"overclaims": 1}
    assert bucket["canonical_count"] == 2
    assert bucket["overall_accuracy"] == pytest.approx(0.5)

    # Risk histogram (right vs wrong across confidence bins)
    risk_hist = bucket["risk_histogram"]
    assert len(risk_hist) == 5
    assert sum(b["correct"] for b in risk_hist) == 1
    assert sum(b["wrong"] for b in risk_hist) == 1

    # Option-order invariance check (supported first vs contradicted first)
    sup_first, con_first = mod.order_swapped_claim_criteria()
    assert list(sup_first.keys())[0] == "supported"
    assert list(con_first.keys())[0] == "contradicted"
    assert (
        set(sup_first.keys())
        == set(con_first.keys())
        == {
            "supported",
            "overclaims",
            "contradicted",
            "not_addressed",
        }
    )
    inv = mod.compute_order_invariance(
        [
            {
                "id": "p1",
                "forward_choice": "supported",
                "reverse_choice": "supported",
                "forward_probs": {
                    "supported": 0.80,
                    "overclaims": 0.10,
                    "contradicted": 0.05,
                    "not_addressed": 0.05,
                },
                "reverse_probs": {
                    "supported": 0.75,
                    "overclaims": 0.15,
                    "contradicted": 0.05,
                    "not_addressed": 0.05,
                },
            },
            {
                "id": "p2",
                "forward_choice": "overclaims",
                "reverse_choice": "supported",
                "forward_probs": {
                    "supported": 0.45,
                    "overclaims": 0.50,
                    "contradicted": 0.03,
                    "not_addressed": 0.02,
                },
                "reverse_probs": {
                    "supported": 0.55,
                    "overclaims": 0.40,
                    "contradicted": 0.03,
                    "not_addressed": 0.02,
                },
            },
        ]
    )
    assert inv["pair_count"] == 2
    assert inv["flip_count"] == 1
    assert inv["flip_rate"] == pytest.approx(0.5)
    assert inv["mean_max_delta_p"] == pytest.approx(0.075)
    md = mod.render_markdown(report)
    assert "Risk Histogram" in md
    assert "Eval-Only Buckets" in md
