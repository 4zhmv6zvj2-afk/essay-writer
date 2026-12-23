"""Contract tests for Core-owned shared cross-platform specifications under ``contracts/``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from decision_model.openrouter_catalog import (
    is_free_openrouter_model,
    parse_openrouter_credits_has_balance,
    parse_openrouter_decision_models,
    parse_openrouter_key_has_credits,
)
from decision_model.types import (
    OPENROUTER_CREDITS_URL,
    OPENROUTER_KEY_URL,
    OPENROUTER_MODELS_URL,
    OPENROUTER_URL,
)

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
OPENROUTER_POLICY_PATH = REPO / "contracts" / "openrouter-policy.json"


def _load_openrouter_policy() -> dict[str, Any]:
    assert OPENROUTER_POLICY_PATH.is_file(), f"missing {OPENROUTER_POLICY_PATH}"
    data = json.loads(OPENROUTER_POLICY_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _resolve_balance_tier(vector: dict[str, Any]) -> str:
    key_has_credits: bool | None = None
    if 200 <= int(vector["keyStatus"]) < 300:
        key_has_credits = parse_openrouter_key_has_credits(
            json.dumps(vector["keyBody"]).encode("utf-8")
        )
    if key_has_credits is False:
        return "free"
    result = key_has_credits
    if 200 <= int(vector["creditsStatus"]) < 300:
        credits_has_balance = parse_openrouter_credits_has_balance(
            json.dumps(vector["creditsBody"]).encode("utf-8")
        )
        if credits_has_balance is False:
            return "free"
        if credits_has_balance is True:
            result = True
    return "funded" if result is True else "unknown"


def test_openrouter_policy_contract_matches_decision_model_urls_and_defaults() -> None:
    policy = _load_openrouter_policy()
    assert policy["schemaVersion"] == 1
    assert policy["forceZdr"] is False
    assert policy["zeroPaidCallsOnZeroBalance"] is True
    assert policy["defaultZeroBalanceModel"] == "openrouter/free"
    assert policy["defaultFundedModel"] == "openrouter/auto"

    endpoints = policy["endpoints"]
    assert endpoints["catalogUrl"] == "https://openrouter.ai/api/v1/models"
    assert (
        endpoints["chatCatalogQuery"]
        == "?supported_parameters=tools&endpoints=/api/v1/chat/completions"
    )
    assert endpoints["decisionsCatalogUrl"] == OPENROUTER_MODELS_URL
    assert endpoints["decisionsUrl"] == OPENROUTER_URL
    assert endpoints["keyCheckUrl"] == OPENROUTER_KEY_URL
    assert endpoints["creditsCheckUrl"] == OPENROUTER_CREDITS_URL

    rules = policy["pricingRules"]
    assert rules == {
        "maxDecimalChars": 64,
        "requireAscii": True,
        "rejectNullPrimary": True,
        "rejectNonZeroExtraFees": True,
        "paidSortOrder": "cheapest-token-first-unknown-last",
    }


def test_openrouter_policy_free_pricing_vectors() -> None:
    policy = _load_openrouter_policy()
    vectors = policy["freePricingVectors"]
    assert len(vectors) >= 14

    huge_exp_checked = False
    for vec in vectors:
        name = vec["name"]
        model_id = vec["modelId"]
        pricing = vec["pricing"]
        expected = vec["expectedFree"]
        assert is_free_openrouter_model(model_id, pricing) is expected, name
        if name == "huge_exponent":
            raw = json.dumps({"data": [{"id": model_id, "pricing": pricing}]}).encode("utf-8")
            free, paid = parse_openrouter_decision_models(raw)
            assert free == ()
            assert paid == (model_id,)
            huge_exp_checked = True
    assert huge_exp_checked


def test_openrouter_policy_balance_vectors() -> None:
    policy = _load_openrouter_policy()
    vectors = policy["balanceVectors"]
    assert len(vectors) >= 5

    for vec in vectors:
        assert _resolve_balance_tier(vec) == vec["expectedTier"], vec["name"]


def test_manifest_in_ships_contracts_directory() -> None:
    manifest_lines = (REPO / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
    assert "graft contracts" in manifest_lines
    assert "graft ui" in manifest_lines
    assert manifest_lines.index("graft contracts") == manifest_lines.index("graft ui") + 1
