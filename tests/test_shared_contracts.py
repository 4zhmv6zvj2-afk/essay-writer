"""Contract tests for Core-owned shared cross-platform specifications under ``contracts/``."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.parse
from pathlib import Path
from typing import Any

import pytest

from decision_model.openrouter_catalog import (
    is_free_openrouter_model,
    parse_openrouter_credits_has_balance,
    parse_openrouter_decision_models,
    parse_openrouter_key_has_credits,
)
from decision_model.scrubber import ChainedTextScrubber, DefaultTextScrubber
from decision_model.transport import SafeStdlibTransport, _is_public_ip
from decision_model.types import (
    OPENROUTER_CREDITS_URL,
    OPENROUTER_KEY_URL,
    OPENROUTER_MODELS_URL,
    OPENROUTER_URL,
    TransportError,
    TransportRequest,
)
from essay_writer.diagnostics import redaction
from essay_writer.research import safe_url

pytestmark = pytest.mark.contract

REPO = Path(__file__).resolve().parents[1]
OPENROUTER_POLICY_PATH = REPO / "contracts" / "openrouter-policy.json"
I18N_SHARED_PATH = REPO / "contracts" / "i18n-shared.json"
SECURITY_VECTORS_PATH = REPO / "contracts" / "security-vectors.json"
UI_I18N_PATH = REPO / "ui" / "sources" / "src" / "i18n.ts"


def _load_json_contract(path: Path) -> tuple[str, dict[str, Any]]:
    assert path.is_file(), f"missing {path}"
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert isinstance(data, dict)
    return raw, data


def _load_openrouter_policy() -> dict[str, Any]:
    _raw, data = _load_json_contract(OPENROUTER_POLICY_PATH)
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


def _codepoint_ranges_to_patterns(codepoints: list[str]) -> tuple[str, re.Pattern[str]]:
    js_parts: list[str] = []
    py_parts: list[str] = []
    for spec in codepoints:
        if ".." in spec:
            start_s, end_s = spec.split("..", 1)
            start = int(start_s.removeprefix("U+"), 16)
            end = int(end_s.removeprefix("U+"), 16)
            js_parts.append(f"\\u{start:04x}-\\u{end:04x}")
            py_parts.append(f"{chr(start)}-{chr(end)}")
        else:
            cp = int(spec.removeprefix("U+"), 16)
            js_parts.append(f"\\u{cp:04x}")
            py_parts.append(chr(cp))
    return f"[{''.join(js_parts)}]", re.compile(f"[{''.join(py_parts)}]")


def _normalize_ui_lang_from_rules(raw: object, rules: dict[str, Any], default_lang: str) -> str:
    if not isinstance(raw, str):
        return default_lang
    _js_pat, strip_re = _codepoint_ranges_to_patterns(rules["stripControlAndBidiCodePoints"])
    cleaned = strip_re.sub("", raw).strip().lower().replace("_", "-")
    if not cleaned:
        return default_lang
    for target in ("zh-HK", "zh-CN"):
        rule = rules[target]
        if cleaned in rule["exact"] or any(
            cleaned.startswith(prefix) for prefix in rule["prefixes"]
        ):
            return target
    return default_lang


def _extract_ui_i18n_tuples(ui_source: str) -> set[tuple[str, str, str]]:
    return {
        (m.group(1), m.group(2), m.group(3))
        for m in re.finditer(
            r':\s*\[\s*"([^"]+)",\s*"([^"]+)",\s*"([^"]+)",?\s*\]',
            ui_source,
        )
    }


def _offline_resolve_host(host: str) -> list[str]:
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    folded = host.casefold().rstrip(".")
    if folded == "localhost" or folded.endswith(".localhost"):
        return ["127.0.0.1"]
    if folded == "intranet":
        return ["10.0.0.1"]
    if folded in {"openrouter.ai", "example.com"}:
        return ["93.184.216.34"]
    raise OSError(f"unexpected host in offline contract test: {host}")


class _RedactionScrubberAdapter:
    def scrub(self, text: str) -> str:
        return redaction.scrub(text)


def test_i18n_shared_contract_schema_and_no_middle_dots() -> None:
    raw, contract = _load_json_contract(I18N_SHARED_PATH)
    assert "\u00b7" not in raw
    assert contract["schemaVersion"] == 1
    assert contract["supportedLangs"] == ["en", "zh-HK", "zh-CN"]
    assert contract["defaultLang"] == "en"

    rules = contract["normalizationRules"]
    assert rules["stripControlAndBidiCodePoints"] == [
        "U+0000..U+001F",
        "U+007F..U+009F",
        "U+061C",
        "U+200E",
        "U+200F",
        "U+202A..U+202E",
        "U+2066..U+2069",
    ]
    assert rules["steps"] == [
        "stripControlAndBidi",
        "trim",
        "lowercase",
        "replaceUnderscoreWithHyphen",
    ]
    assert set(rules["zh-HK"]["exact"]) == {
        "zh-hk",
        "yue",
        "zh-hant",
        "zh-hant-hk",
        "zh-hant-tw",
        "zh-hant-mo",
        "zh-tw",
        "zh-mo",
    }
    assert rules["zh-HK"]["prefixes"] == ["yue-"]
    assert set(rules["zh-CN"]["exact"]) == {
        "zh-cn",
        "zh-hans",
        "zh-hans-cn",
        "zh-sg",
        "zh-hans-sg",
    }
    assert rules["zh-CN"]["prefixes"] == []

    glossary = contract["sharedGlossary"]
    assert isinstance(glossary, dict) and len(glossary) >= 10
    expected_shared_terms = {
        "versionCurrent": {"en": "Current", "zh-HK": "目前版本", "zh-CN": "当前版本"},
        "versionSubmitted": {"en": "Submitted", "zh-HK": "已提交", "zh-CN": "已提交"},
        "versionSaved": {"en": "Saved version", "zh-HK": "已儲存版本", "zh-CN": "已保存版本"},
        "continueFrom": {"en": "Continue from {v}", "zh-HK": "從 {v} 繼續", "zh-CN": "从 {v} 继续"},
        "startFresh": {"en": "Start fresh", "zh-HK": "重新開始", "zh-CN": "重新开始"},
        "compareVersions": {"en": "Compare versions", "zh-HK": "比較版本", "zh-CN": "比较版本"},
        "archiveInstead": {"en": "Archive instead", "zh-HK": "改為封存", "zh-CN": "改为归档"},
        "deletePermanently": {"en": "Delete permanently", "zh-HK": "永久刪除", "zh-CN": "永久删除"},
        "restore": {"en": "Restore…", "zh-HK": "還原…", "zh-CN": "恢复…"},
        "backupFirst": {
            "en": "Back up the current state first",
            "zh-HK": "先備份目前狀態",
            "zh-CN": "先备份当前状态",
        },
        "sentToChat": {"en": "Sent to chat", "zh-HK": "已傳送到對話", "zh-CN": "已发送到对话"},
        "flagged": {"en": "Flagged", "zh-HK": "已標記", "zh-CN": "已标记"},
        "factCheck": {"en": "Fact check", "zh-HK": "資料查核", "zh-CN": "资料核查"},
    }
    for key, expected_val in expected_shared_terms.items():
        assert glossary.get(key) == expected_val, f"sharedGlossary[{key!r}] mismatch"
    for term_key, entry in glossary.items():
        assert set(entry.keys()) == {"en", "zh-HK", "zh-CN"}, term_key
        for lang, value in entry.items():
            assert isinstance(value, str) and value.strip(), f"{term_key}.{lang}"
            assert "\u00b7" not in value, f"{term_key}.{lang}"


def test_ui_sources_have_no_middle_dots() -> None:
    ui_src_dir = REPO / "ui" / "sources" / "src"
    files = sorted(p for p in ui_src_dir.rglob("*") if p.suffix in {".ts", ".tsx"})
    assert files, f"no TypeScript files found under {ui_src_dir}"
    pattern = re.compile(r"\u00b7|\\u00[bB]7|\\x[bB]7")
    hits: list[str] = []
    for path in files:
        rel = path.relative_to(REPO).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if pattern.search(line):
                hits.append(f"{rel}:{lineno}: {line.strip()}")
    assert not hits, (
        "Legacy U+00B7 middle-dot separator found in ui/sources/src/. "
        "Use CSS gap, comma, em dash, or natural phrasing per docs/ui-style.md:\n" + "\n".join(hits)
    )


def test_i18n_shared_normalization_vectors_and_ui_parity() -> None:
    _raw, contract = _load_json_contract(I18N_SHARED_PATH)
    rules = contract["normalizationRules"]
    default_lang = contract["defaultLang"]
    vectors = contract["normalizationVectors"]
    assert len(vectors) >= 15

    for vec in vectors:
        actual = _normalize_ui_lang_from_rules(vec["input"], rules, default_lang)
        assert actual == vec["expected"], vec["name"]

    ui_source = UI_I18N_PATH.read_text(encoding="utf-8")
    js_strip_pattern, _py_re = _codepoint_ranges_to_patterns(rules["stripControlAndBidiCodePoints"])
    assert js_strip_pattern in ui_source
    for lang_key in ("zh-HK", "zh-CN"):
        for exact_token in rules[lang_key]["exact"]:
            assert f'cleaned === "{exact_token}"' in ui_source, exact_token
        for prefix_token in rules[lang_key]["prefixes"]:
            assert f'cleaned.startsWith("{prefix_token}")' in ui_source, prefix_token

    ui_tuples = _extract_ui_i18n_tuples(ui_source)
    for term_key, entry in contract["sharedGlossary"].items():
        expected_tuple = (entry["en"], entry["zh-HK"], entry["zh-CN"])
        assert expected_tuple in ui_tuples, (
            f"sharedGlossary[{term_key!r}]={expected_tuple!r} not found verbatim in ui/sources/src/i18n.ts"
        )


def test_security_vectors_schema_and_ip_guards() -> None:
    raw, contract = _load_json_contract(SECURITY_VECTORS_PATH)
    assert "\u00b7" not in raw
    assert contract["schemaVersion"] == 1

    url_vectors = contract["urlGuardVectors"]
    blocked_ips = url_vectors["blockedIps"]
    public_ips = url_vectors["publicIps"]
    assert len(blocked_ips) >= 14
    assert len(public_ips) >= 4

    for ip in blocked_ips:
        assert _is_public_ip(ip) is False, f"decision_model._is_public_ip allowed {ip}"
        assert safe_url._public_address(ip) is False, f"safe_url._public_address allowed {ip}"
    for ip in public_ips:
        assert _is_public_ip(ip) is True, f"decision_model._is_public_ip blocked {ip}"
        assert safe_url._public_address(ip) is True, f"safe_url._public_address blocked {ip}"


def test_security_vectors_url_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    _raw, contract = _load_json_contract(SECURITY_VECTORS_PATH)
    url_vectors = contract["urlGuardVectors"]
    blocked_urls = url_vectors["httpsStrictBlockedUrls"]
    allowed_urls = url_vectors["allowedHttpsUrls"]
    assert len(blocked_urls) >= 18
    assert len(allowed_urls) >= 3

    def fake_getaddrinfo(host: str, port: int, *_args: object, **_kwargs: object) -> list[Any]:
        ips = _offline_resolve_host(host)
        out: list[Any] = []
        for ip in ips:
            addr = ipaddress.ip_address(ip)
            family = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if addr.version == 6 else (ip, port)
            out.append((family, socket.SOCK_STREAM, 0, "", sockaddr))
        return out

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(
        safe_url,
        "_resolve_addresses",
        lambda host, _port, _clock=None: _offline_resolve_host(host),
    )

    transport = SafeStdlibTransport()
    public_allowlist = frozenset(
        (urllib.parse.urlsplit(u).hostname or "").strip().casefold() for u in allowed_urls
    )

    for url in allowed_urls:
        req = TransportRequest(
            method="GET",
            url=url,
            headers={},
            body=b"",
            allowed_hosts=public_allowlist,
            deadline_seconds=5.0,
        )
        hostname, port, _target = transport._validate_url(req)
        resolved = transport._resolve_public_ip(hostname, port)
        assert _is_public_ip(resolved) is True, url
        assert safe_url._checked_url(url)[0] == url

    for url in blocked_urls:
        strict_req = TransportRequest(
            method="GET",
            url=url,
            headers={},
            body=b"",
            allowed_hosts=public_allowlist,
            deadline_seconds=5.0,
        )
        with pytest.raises(TransportError) as strict_exc:
            transport._validate_url(strict_req)
        assert strict_exc.value.kind == "refused", url

        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").strip().casefold()
        bypass_req = TransportRequest(
            method="GET",
            url=url,
            headers={},
            body=b"",
            allowed_hosts=frozenset({host}) if host else public_allowlist,
            deadline_seconds=5.0,
        )
        with pytest.raises(TransportError) as bypass_exc:
            h, p, _t = transport._validate_url(bypass_req)
            transport._resolve_public_ip(h, p)
        assert bypass_exc.value.kind == "refused", url

        if parsed.scheme.casefold() != "http":
            with pytest.raises(safe_url.BlockedURL):
                safe_url._checked_url(url)


def test_security_vectors_redaction() -> None:
    _raw, contract = _load_json_contract(SECURITY_VECTORS_PATH)
    redaction_vectors = contract["redactionVectors"]
    secret_samples = redaction_vectors["secretSamples"]
    host_path_samples = redaction_vectors["hostPathSamples"]
    assert len(secret_samples) >= 4
    assert len(host_path_samples) >= 5

    default_scrubber = DefaultTextScrubber()
    chained_scrubber = ChainedTextScrubber(extra=_RedactionScrubberAdapter())

    for entry in secret_samples:
        name = entry["name"]
        sample = "".join(entry["parts"])
        forbidden = entry["forbiddenSubstring"]
        assert forbidden in sample, name

        scrubbed_diag = redaction.scrub(sample)
        scrubbed_default = default_scrubber.scrub(sample)
        assert forbidden not in scrubbed_diag, f"redaction.scrub leaked {name}"
        assert "[redacted]" in scrubbed_diag, f"redaction.scrub missing marker for {name}"
        assert forbidden not in scrubbed_default, f"DefaultTextScrubber leaked {name}"
        assert "[redacted]" in scrubbed_default, f"DefaultTextScrubber missing marker for {name}"
        if entry.get("containsControlOrBidi"):
            assert "\u202e" not in scrubbed_default, name
            assert "\u0000" not in scrubbed_default, name

    for entry in host_path_samples:
        name = entry["name"]
        sample = entry["sample"]
        forbidden = entry["forbiddenSubstring"]
        assert forbidden in sample, name

        scrubbed_diag = redaction.scrub(sample)
        assert forbidden not in scrubbed_diag, f"redaction.scrub leaked {name}: {scrubbed_diag!r}"

        scrubbed_chained = chained_scrubber.scrub(sample)
        assert forbidden not in scrubbed_chained, f"ChainedTextScrubber leaked {name}"
        assert "[path]" in scrubbed_chained, f"ChainedTextScrubber missing [path] for {name}"

        if not entry.get("isUnc"):
            scrubbed_default = default_scrubber.scrub(sample)
            assert forbidden not in scrubbed_default, f"DefaultTextScrubber leaked {name}"
            assert "[path]" in scrubbed_default, f"DefaultTextScrubber missing [path] for {name}"


def test_core_docs_list_all_shared_contracts() -> None:
    expected_files = (
        "openrouter-policy.json",
        "i18n-shared.json",
        "security-vectors.json",
        "camp-cite-schema.json",
        "client-responses.json",
        "refusals.json",
    )
    for rel in ("AGENTS.md", "CODING_STANDARDS.md"):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "\u00b7" not in text, rel
        for contract_name in expected_files:
            assert contract_name in text, f"{rel} missing {contract_name}"
