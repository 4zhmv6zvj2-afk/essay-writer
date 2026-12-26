"""Focused tests for credential, header, and token redaction + repo hygiene checks."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from essay_writer.diagnostics import redaction

REPO = Path(__file__).resolve().parents[1]


def _load_hygiene() -> Any:
    path = REPO / "tools" / "check_repo_hygiene.py"
    spec = importlib.util.spec_from_file_location("_test_check_repo_hygiene", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["_test_check_repo_hygiene"] = module
    spec.loader.exec_module(module)
    return module


def test_redacts_decision_provider_keys_adc_fields_and_tokens() -> None:
    gemini_val = "AI" + "za" + "SyTestDecisionKey123456"
    openrouter_val = "sk" + "-or-v1-" + "0123456789abcdef01234567"
    oauth_val = "ya" + "29." + "a0AfB_byTestBearerToken1234567890"
    client_secret_val = "GOCSPX-testSecretValue9876"
    private_key_val = "-----BEGIN " + "PRIVATE KEY-----abc123"

    sample = "\n".join(
        [
            f"GEMINI_API_KEY={gemini_val}",
            f"OPENROUTER_API_KEY={openrouter_val}",
            f"gemini_api_key: {gemini_val}",
            f"openrouter_api_key: {openrouter_val}",
            f"x-goog-api-key: {gemini_val}",
            f"Authorization: Bearer {oauth_val}",
            f"raw oauth {oauth_val} and openrouter {openrouter_val}",
            json.dumps(
                {
                    "client_secret": client_secret_val,
                    "private_key": private_key_val,
                    "gemini_api_key": gemini_val,
                    "openrouter_api_key": openrouter_val,
                    "x-goog-api-key": gemini_val,
                }
            ),
        ]
    )

    scrubbed = redaction.redact_text(sample)
    for secret in (
        gemini_val,
        openrouter_val,
        oauth_val,
        client_secret_val,
        "abc123",
    ):
        assert secret not in scrubbed
    assert redaction.REDACTED in scrubbed
    assert redaction.redact_text(scrubbed) == scrubbed


def test_redacts_env_secrets_and_linear_runtime_on_ya29_tokens(monkeypatch: Any) -> None:
    gemini_val = "custom-gemini-env-secret-999"
    openrouter_val = "custom-openrouter-env-secret-888"
    monkeypatch.setenv("GEMINI_API_KEY", gemini_val)
    monkeypatch.setenv("OPENROUTER_API_KEY", openrouter_val)

    line = f"failed calling provider with {gemini_val} and {openrouter_val}"
    scrubbed = redaction.scrub(line)
    assert gemini_val not in scrubbed
    assert openrouter_val not in scrubbed
    assert redaction.REDACTED in scrubbed

    # Negative-context prose without secrets stays intact.
    benign = "Google ya29 tokens are short-lived and OpenRouter models run over HTTPS."
    assert redaction.redact_text(benign) == benign

    # Strictly linear O(N) runtime even with repeated ya29. prefixes.
    payload = ("ya" + "29.abc.def_" * 2 + " ") * 2000
    t0 = time.process_time()
    _ = redaction.redact_text(payload)
    assert time.process_time() - t0 < 2.0


def test_repo_hygiene_flags_openrouter_sk_or_v1_keys(tmp_path: Path) -> None:
    hygiene = _load_hygiene()
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q", "."],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.invalid"],
    ):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / ".gitignore").write_text("", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    or_token = "sk" + "-or-v1-" + "abcdef1234567890abcdef1234567890"
    (repo / "leak.py").write_text(f"KEY = {or_token!r}\n", encoding="utf-8")
    violations = hygiene.scan_repo(repo, include_untracked=True)
    assert any("secret material" in v for v in violations)


def test_redacts_double_quoted_headers_inline_kv_google_oauth_and_query_key() -> None:
    refresh_val = "1//" + "0gAbCdEfGhIjKlMnOpQrStUvWxYz01"
    client_sec_val = "GOCSPX" + "-BareClientSecret987654"
    basic_val = "dXNlcjpzZWNyZXRwYXNz"
    apikey_val = "ApiKeyDoubleQuoted999"
    cookie_val = "DoubleQuotedCookie777"
    set_cookie_val = "DoubleQuotedSetCookie666"
    inline_refresh_val = "InlineRefreshVal555"
    inline_csec_val = "InlineClientSec444"
    qkey_1 = "QueryParamKeySecret111"
    qkey_2 = "QueryParamKeySecret222"

    sample = "\n".join(
        [
            f'curl -H "Authorization: Basic {basic_val}" https://api.example.org/v1',
            f'curl -H "Authorization: ApiKey {apikey_val}" https://api.example.org/v1',
            f'curl -H "Proxy-Authorization: Basic {basic_val}" https://api.example.org/v1',
            f'curl -H "Cookie: session={cookie_val}; theme=dark" https://api.example.org/v1',
            f'resp -H "Set-Cookie: sid={set_cookie_val}; Path=/; HttpOnly"',
            f'curl -d "refresh_token={inline_refresh_val}&client_secret={inline_csec_val}"',
            f"bare oauth refresh {refresh_val} and bare client secret {client_sec_val}",
            f"https://generativelanguage.googleapis.com/v1beta/decisions?key={qkey_1}",
            f"https://example.org/endpoint?foo=bar&key={qkey_2}#top",
            f'multi "Authorization: Basic {basic_val}" {refresh_val} {client_sec_val} ?key={qkey_1}',
        ]
    )

    scrubbed = redaction.redact_text(sample)
    for secret in (
        refresh_val,
        client_sec_val,
        basic_val,
        apikey_val,
        cookie_val,
        set_cookie_val,
        inline_refresh_val,
        inline_csec_val,
        qkey_1,
        qkey_2,
    ):
        assert secret not in scrubbed, f"leaked {secret!r} in {scrubbed!r}"
    assert redaction.redact_text(scrubbed) == scrubbed

    # Preserves valid JSON structure when redacting JSON keys and query params.
    raw_json = json.dumps(
        {
            "authorization": f"Basic {basic_val}",
            "cookie": f"sid={cookie_val}",
            "refresh_token": refresh_val,
            "client_secret": client_sec_val,
            "url": f"https://example.org/v1?key={qkey_1}",
            "ok": True,
        }
    )
    parsed = json.loads(redaction.redact_text(raw_json))
    assert parsed["authorization"] == redaction.REDACTED
    assert parsed["cookie"] == redaction.REDACTED
    assert parsed["refresh_token"] == redaction.REDACTED
    assert parsed["client_secret"] == redaction.REDACTED
    assert parsed["url"] == f"https://example.org/v1?key={redaction.REDACTED}"
    assert parsed["ok"] is True

    # Benign prose without secrets stays intact.
    benign = "Key findings for section 1//0 show key=primary behavior in GOCSPX notes."
    assert redaction.redact_text(benign) == benign

    # Strictly linear O(N) runtime on adversarial repeated prefixes.
    adv = ("1//" + "0abc " + "GOCSPX" + "-short " + "?key= ") * 2000
    t0 = time.process_time()
    _ = redaction.redact_text(adv)
    assert time.process_time() - t0 < 2.0


def test_redacts_quoted_multitoken_and_line_start_auth_headers_idempotently() -> None:
    s1 = "secret_val_123"
    s2_id = "id_part_456"
    s2_sec = "secret_part_123"
    s3 = "dXNlcjpwYXNz"
    s4 = "tok_quoted_123"
    s5 = "tok_single_789"
    s6_a = "multi_part_a"
    s6_b = "multi_part_b"

    sample = "\n".join(
        [
            f'Authorization: ApiKey "{s1}"',
            f"Authorization: ApiKey {s2_id} {s2_sec}",
            f'Proxy-Authorization: Basic "{s3}"',
            f'Authorization: Bearer "{s4}"',
            f"req Authorization: ApiKey '{s1}'",
            f"req Authorization: ApiKey {s2_id} {s2_sec}",
            f'req Proxy-Authorization: Basic "{s3}"',
            f'req Authorization: Bearer "{s4}"',
            f"req Authorization: Token '{s5}'",
            f"Authorization: Bearer {s6_a} {s6_b}",
            f"Proxy-Authorization: Basic {s6_a} {s6_b}",
            f'curl -H "Authorization: Bearer {s6_a} {s6_b}" https://api.example.org/v1',
            f"curl -H 'Proxy-Authorization: Basic {s6_a} {s6_b}' https://api.example.org/v1",
        ]
    )

    scrubbed = redaction.redact_text(sample)
    for secret in (s1, s2_id, s2_sec, s3, s4, s5, s6_a, s6_b):
        assert secret not in scrubbed, f"leaked {secret!r} in {scrubbed!r}"
    assert "[redacted]]" not in scrubbed
    assert "Authorization: Bearer [redacted]" in scrubbed
    assert "https://api.example.org/v1" in scrubbed
    assert redaction.redact_text(scrubbed) == scrubbed

    # Mid-line unquoted multi-token Bearer / Basic / Token headers must redact all tokens cleanly.
    mid_multi = "\n".join(
        [
            f"req Authorization: Bearer {s6_a} {s6_b}",
            f"req Proxy-Authorization: Basic {s6_a} {s6_b}",
            f"req Authorization: Token {s2_id} {s2_sec}",
        ]
    )
    red_mid = redaction.redact_text(mid_multi)
    for secret in (s6_a, s6_b, s2_id, s2_sec):
        assert secret not in red_mid, f"leaked {secret!r} in {red_mid!r}"
    assert "[redacted]]" not in red_mid
    assert red_mid.splitlines() == [
        "req Authorization: Bearer [redacted]",
        "req Proxy-Authorization: Basic [redacted]",
        "req Authorization: Token [redacted]",
    ]
    assert redaction.redact_text(red_mid) == red_mid

    # JSON-escaped & truncated Bearer headers/tokens and truncated x-api-key / x-goog-api-key headers.
    opaque_tok = "opaque_token_98765"
    opaque_key = "opaque_key_98765"
    json_escaped_bearer = f'{{"error": "rejected Bearer \\"{opaque_tok}\\""}}'
    red_json_bearer = redaction.redact_text(json_escaped_bearer)
    assert opaque_tok not in red_json_bearer
    assert "[redacted]]" not in red_json_bearer
    parsed_err = json.loads(red_json_bearer)
    assert parsed_err == {"error": "rejected Bearer [redacted]"}
    assert redaction.redact_text(red_json_bearer) == red_json_bearer

    truncated_cases = [
        f'Bearer "{opaque_tok}',
        f'req Authorization: Bearer \\"{opaque_tok}',
        f'req x-api-key: "{opaque_key}',
        f'req x-goog-api-key: \\"{opaque_key}',
    ]
    for case in truncated_cases:
        red_case = redaction.redact_text(case)
        assert opaque_tok not in red_case, f"leaked {opaque_tok!r} in {red_case!r}"
        assert opaque_key not in red_case, f"leaked {opaque_key!r} in {red_case!r}"
        assert "[redacted]]" not in red_case
        assert redaction.redact_text(red_case) == red_case

    # Benign prose mentioning authorization, bearer, and apikey without colons/secrets stays intact.
    benign_prose = (
        "The authorization, bearer, and apikey sections explain header naming conventions."
    )
    assert redaction.redact_text(benign_prose) == benign_prose

    # Quoted Bearer values with trailing prose, inside JSON, or inside brackets stay idempotent.
    quoted_tail = 'req Authorization: Bearer "tok123" tail'
    red_quoted_tail = redaction.redact_text(quoted_tail)
    assert red_quoted_tail == "req Authorization: Bearer [redacted] tail"
    assert redaction.redact_text(red_quoted_tail) == red_quoted_tail

    json_quoted_tail = json.dumps({"log": quoted_tail})
    red_json_quoted_tail = redaction.redact_text(json_quoted_tail)
    assert json.loads(red_json_quoted_tail) == {"log": "req Authorization: Bearer [redacted] tail"}
    assert redaction.redact_text(red_json_quoted_tail) == red_json_quoted_tail

    bracketed_bearer = '[Authorization: Bearer "tok123"]'
    red_bracketed = redaction.redact_text(bracketed_bearer)
    assert red_bracketed == "[Authorization: Bearer [redacted]]"
    assert redaction.redact_text(red_bracketed) == red_bracketed

    # Valid JSON structure is preserved for both top-level keys and embedded header values.
    raw_json = json.dumps(
        {
            "authorization": f'Bearer "{s4}"',
            "proxy-authorization": f'Basic "{s3}"',
            "header_note": f"Authorization: Bearer {s6_a} {s6_b}",
            "ok": True,
        }
    )
    red_raw_json = redaction.redact_text(raw_json)
    assert "[redacted]]" not in red_raw_json
    parsed = json.loads(red_raw_json)
    assert parsed["authorization"] == redaction.REDACTED
    assert parsed["proxy-authorization"] == redaction.REDACTED
    assert parsed["header_note"] == "Authorization: Bearer [redacted]"
    assert parsed["ok"] is True
    assert redaction.redact_text(red_raw_json) == red_raw_json

    # Strictly linear O(N) runtime on adversarial backslash/quote tails after Bearer/Basic.
    adv = 'Authorization: Basic "' + "\\" * 4000 + "!\n"
    t0 = time.process_time()
    _ = redaction.redact_text(adv)
    assert time.process_time() - t0 < 2.0

    # TYPESAFE_API_KEY redaction in env, JSON, and query shapes
    ts_secret = "ts_unit_secret_99887766"
    for sample in (
        f"TYPESAFE_API_KEY={ts_secret}",
        f'{{"typesafe_api_key": "{ts_secret}"}}',
        f"https://api.typesafe.ai/v1/systemone?typesafe_api_key={ts_secret}&ok=1",
    ):
        red = redaction.redact_text(sample)
        assert ts_secret not in red
        assert redaction.REDACTED in red


def test_scrub_with_pattern_matches_scrub_and_scrub_preserving_paths(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import urllib.parse

    case_dir = tmp_path / "parity"
    case_dir.mkdir()
    env_secret = "env-secret+with/chars=42"
    file_secret = "file-secret with spaces+99"
    secrets_file = case_dir / "setup.secrets.json"
    secrets_file.write_text(json.dumps({"openai_api_key": file_secret, "api_key": file_secret}))
    monkeypatch.setenv("OPENROUTER_API_KEY", env_secret)
    monkeypatch.setattr(redaction, "candidate_secret_files", lambda: [secrets_file])

    samples = [
        "",
        "plain academic prose with no sensitive data",
        (
            f"raw={env_secret} q={urllib.parse.quote(env_secret, safe='')} "
            f"qp={urllib.parse.quote_plus(file_secret)} file={file_secret} "
            "email=student@example.org token=sk-test_12345678 "
            "path=/Users/alice/Documents/essay.docx"
        ),
        "Bearer tok_value_123456 and C:\\Users\\bob\\notes.txt",
        f"backref check {env_secret} \\1 \\g<0>",
    ]
    pattern = redaction.compile_stored_secret_pattern()
    assert pattern is not None
    for sample in samples:
        assert redaction.scrub_with_pattern(sample, pattern, preserve_paths=False) == (
            redaction.scrub(sample)
        )
        assert redaction.scrub_with_pattern(sample, pattern, preserve_paths=True) == (
            redaction.scrub_preserving_paths(sample)
        )

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    secrets_file.write_text("{}", encoding="utf-8")
    assert redaction.compile_stored_secret_pattern() is None
    for sample in samples:
        assert redaction.scrub_with_pattern(sample, None, preserve_paths=False) == (
            redaction.scrub(sample)
        )
        assert redaction.scrub_with_pattern(sample, None, preserve_paths=True) == (
            redaction.scrub_preserving_paths(sample)
        )


def test_make_result_batches_stored_secret_scans_and_sees_new_secrets_immediately(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from essay_writer.mcp import common

    case_dir = tmp_path / "make_result_batch"
    case_dir.mkdir()
    secrets_file = case_dir / "setup.secrets.json"
    first_secret = "initial-stored-secret-alpha1"
    secrets_file.write_text(json.dumps({"api_key": first_secret}), encoding="utf-8")
    monkeypatch.setattr(redaction, "candidate_secret_files", lambda: [secrets_file])

    calls = 0
    real_stored = redaction.stored_secret_values

    def counting_stored() -> list[str]:
        nonlocal calls
        calls += 1
        return real_stored()

    monkeypatch.setattr(redaction, "stored_secret_values", counting_stored)

    nested_data = {
        f"field_{i}": {"nested": f"value-{i} {first_secret}", "items": [f"item-{i}", first_secret]}
        for i in range(25)
    }
    res1 = common.make_result(
        tool="essay_project",
        action="status",
        ok=True,
        summary=f"Checked {first_secret}",
        data=nested_data,
    )
    assert calls <= 3
    rendered1 = json.dumps(res1.structured_content)
    assert first_secret not in rendered1
    assert redaction.REDACTED in rendered1

    # Write a brand-new secret to setup.secrets.json and a new env var; next call must redact both.
    second_file_secret = "fresh-file-secret-beta2"
    second_env_secret = "fresh-env-secret-gamma3"
    secrets_file.write_text(json.dumps({"api_key": second_file_secret}), encoding="utf-8")
    monkeypatch.setenv("XAI_API_KEY", second_env_secret)
    calls = 0

    res2 = common.make_result(
        tool="essay_project",
        action="status",
        ok=True,
        summary=f"Updated {second_file_secret}",
        data={"note": f"env={second_env_secret} file={second_file_secret}"},
    )
    assert calls <= 3
    rendered2 = json.dumps(res2.structured_content)
    assert second_file_secret not in rendered2
    assert second_env_secret not in rendered2
    assert redaction.REDACTED in rendered2


def test_scrub_json_value_scans_stored_secrets_once_per_call(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from essay_writer.mcp import system_snapshot

    case_dir = tmp_path / "snapshot_batch"
    case_dir.mkdir()
    secrets_file = case_dir / "setup.secrets.json"
    stored_secret = "snapshot-stored-secret-delta4"
    secrets_file.write_text(json.dumps({"api_key": stored_secret}), encoding="utf-8")
    monkeypatch.setattr(redaction, "candidate_secret_files", lambda: [secrets_file])

    calls = 0
    real_stored = redaction.stored_secret_values

    def counting_stored() -> list[str]:
        nonlocal calls
        calls += 1
        return real_stored()

    monkeypatch.setattr(redaction, "stored_secret_values", counting_stored)

    snapshot: dict[str, Any] = {
        f"entry_{i}": {
            "text": f"row {i} {stored_secret} /Users/alice/essay.docx",
            "api_key": "never-emit-this",
            "items": (f"tuple-{i}-{stored_secret}", f"list-{i}"),
        }
        for i in range(25)
    }
    scrubbed = system_snapshot.scrub_json_value(snapshot)
    assert calls == 1
    rendered = json.dumps(scrubbed)
    assert stored_secret not in rendered
    assert "never-emit-this" not in rendered
    assert "/Users/alice" not in rendered
    assert scrubbed["entry_0"]["api_key"] == redaction.REDACTED
    assert "<home>" in scrubbed["entry_0"]["text"]


def test_scrub_mcp_data_value_requires_stored_pattern() -> None:
    from essay_writer.mcp import common as mcp_common

    scrub_fn: Any = mcp_common._scrub_mcp_data_value
    with pytest.raises(TypeError, match="stored_pattern"):
        scrub_fn({"k": "v"})
