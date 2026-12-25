"""Offline unit, security, schema, and isolation tests for decision client transport."""

from __future__ import annotations

import json
import os
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from _decision_client_helpers import _enable_live_rerank, _resp

from decision_model.types import OPENROUTER_MODELS_URL
from essay_writer.decisions import adapter as decision_client
from essay_writer.decisions import rerank as decision_rerank
from essay_writer.domain.source_relevance import (
    RelevanceContext,
)
from essay_writer.research import safe_url
from tests._decision_audit_helpers import (
    _openrouter_catalog_resp,
    _stub_openrouter_decision_url,
)


def _write_adc(gcloud_dir: Path, payload: dict[str, Any] | bytes) -> Path:
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    adc = gcloud_dir / "application_default_credentials.json"
    if isinstance(payload, bytes):
        adc.write_bytes(payload)
    else:
        adc.write_text(json.dumps(payload), encoding="utf-8")
    return adc


def _write_setup_secrets(workspace_root: Path, secrets: dict[str, str]) -> Path:
    setup_dir = workspace_root / "Essay-writer"
    setup_dir.mkdir(parents=True, exist_ok=True)
    secret_file = setup_dir / "setup.secrets.json"
    secret_file.write_text(json.dumps(secrets, indent=2) + "\n", encoding="utf-8")
    secret_file.chmod(0o600)
    return secret_file


def _minimal_valid_png_bytes(pad: int = 0) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (b"A" * max(16, pad))


def test_decision_client_requires_opt_in_and_live_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_DECISION_RERANK", raising=False)
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("network must not run")),
    )
    ctx = RelevanceContext(question="Does congestion pricing help buses?")
    assert (
        decision_rerank.rerank_search_candidates([{"title": "Congestion pricing bus"}], ctx) is None
    )

    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "1")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    assert (
        decision_rerank.rerank_search_candidates([{"title": "Congestion pricing bus"}], ctx) is None
    )


def test_google_cloud_adc_hardening_token_cache_and_401_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_live_rerank(monkeypatch)
    gcloud_dir = tmp_path / "gcloud"
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-student-proj-1")
    bad_sa = tmp_path / "service-account.json"
    bad_sa.write_text(json.dumps({"type": "service_account", "private_key": "k"}), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(bad_sa))

    real_adc = tmp_path / "real_adc.json"
    real_adc.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid",
                "client_secret": "csec",
                "refresh_token": "rtok",
                "token_uri": "https://evil.invalid/steal",
            }
        ),
        encoding="utf-8",
    )
    probe_questions = [decision_client.DecisionQuestion("q1", "noul", "Relevant?")]
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    adc_link = gcloud_dir / "application_default_credentials.json"
    adc_link.symlink_to(real_adc)
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("ADC validation failure must make 0 HTTP calls")
        ),
    )
    assert (
        decision_client.evaluate_decisions(
            input_text="hi",
            questions=probe_questions,
        )
        is None
    )
    adc_link.unlink()

    _write_adc(gcloud_dir, b"{" + b" " * (65 * 1024) + b"}")
    assert decision_client.evaluate_decisions(input_text="hi", questions=probe_questions) is None

    _write_adc(
        gcloud_dir,
        {"type": "service_account", "client_id": "a", "client_secret": "b", "refresh_token": "c"},
    )
    assert decision_client.evaluate_decisions(input_text="hi", questions=probe_questions) is None

    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid",
            "client_secret": "csec",
            "refresh_token": "rtok",
            "token_uri": "https://evil.invalid/token",
        },
    )
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "../evil/project?x=1")
    assert decision_client.evaluate_decisions(input_text="hi", questions=probe_questions) is None

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-student-proj-1")
    calls: list[tuple[str, dict[str, Any]]] = []
    token_calls = {"n": 0}
    decision_calls = {"n": 0}

    def fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        calls.append((url, kwargs))
        assert kwargs["method"] == "POST"
        assert kwargs["allow_redirects"] is False
        assert 0.0 < kwargs["deadline_seconds"] <= 10.0
        assert kwargs["max_attempts"] == 1
        if url == "https://oauth2.googleapis.com/token":
            assert kwargs["allowed_hosts"] == frozenset({"oauth2.googleapis.com"})
            token_calls["n"] += 1
            return _resp({"access_token": f"tok-{token_calls['n']}", "expires_in": 3600})
        assert (
            url
            == "https://aiplatform.googleapis.com/v1beta1/projects/my-student-proj-1/locations/global/decisions"
        )
        assert kwargs["allowed_hosts"] == frozenset({"aiplatform.googleapis.com"})
        assert kwargs["headers"]["x-goog-user-project"] == "my-student-proj-1"
        body = json.loads(kwargs["data"].decode("utf-8"))
        assert "input" in body and "state" not in body
        assert body["questions"]["q3"]["type"] == "score"
        assert body["questions"]["q3"]["criteria"] == ["low", "mid", "high"]
        assert "levels" not in body["questions"]["q3"]
        decision_calls["n"] += 1
        if decision_calls["n"] == 2:
            return _resp({"error": "expired"}, status=401)
        return _resp(
            {
                "answers": {
                    "q1": {"probability": 0.91},
                    "q2": {"winner": "yes", "probabilities": {"yes": 0.9, "no": 0.1}},
                    "q3": {
                        "type": "score",
                        "score": 1.75,
                        "legend": {"0": "low", "1": "mid", "2": "high"},
                        "probabilities": {"0": 0.05, "1": 0.15, "2": 0.8},
                        "confidence": 0.94,
                    },
                }
            }
        )

    monkeypatch.setattr(safe_url, "open_url", fake_open_url)
    qs = [
        decision_client.DecisionQuestion("q1", "noul", "Is it empirical?"),
        decision_client.DecisionQuestion(
            "q2", "choice", "Keep?", criteria={"yes": "keep", "no": "drop"}
        ),
        decision_client.DecisionQuestion(
            "q3", "score", "Quality?", criteria={"0": "low", "1": "mid", "2": "high"}
        ),
    ]
    res1 = decision_client.evaluate_decisions(input_text="paper", questions=qs)
    assert res1 is not None
    assert res1["q1"].probability == pytest.approx(0.91)
    assert res1["q2"].choice == "yes"
    assert res1["q3"].score == pytest.approx(1.75)
    assert token_calls["n"] == 1

    res2 = decision_client.evaluate_decisions(input_text="paper", questions=qs)
    assert res2 is not None
    assert token_calls["n"] == 2
    assert decision_calls["n"] == 3

    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "does-not-exist.json"))
    res3 = decision_client.evaluate_decisions(input_text="paper", questions=qs)
    assert res3 is not None
    assert token_calls["n"] == 2
    assert decision_calls["n"] == 4


def test_provider_priority_ai_studio_openrouter_fallback_and_schema_bijection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_live_rerank(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "ai-studio-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-key")

    seen_urls: list[str] = []

    def fallback_transport(url: str, **kwargs: Any) -> safe_url.Response:
        seen_urls.append(url)
        if urllib.parse.urlsplit(url).hostname == "generativelanguage.googleapis.com":
            ai_body = json.loads(kwargs["data"].decode("utf-8"))
            assert "input" in ai_body and "state" not in ai_body
            raise safe_url.GaveUp(safe_url.RATE_COPY, status=429)
        if url == OPENROUTER_MODELS_URL:
            assert kwargs["allowed_hosts"] == frozenset({"openrouter.ai"})
            return _openrouter_catalog_resp()
        assert url == "https://openrouter.ai/api/v1/decisions"
        assert kwargs["allowed_hosts"] == frozenset({"openrouter.ai"})
        body = json.loads(kwargs["data"].decode("utf-8"))
        assert "state" in body and "input" not in body
        assert body["model"] == decision_client.DEFAULT_OPENROUTER_MODEL
        assert len(body["questions"]) <= 20 * 4 + 1
        assert "prompt_injection_detected" in body["questions"]
        answers: dict[str, Any] = {}
        for qid, spec in body["questions"].items():
            if qid == "prompt_injection_detected":
                answers[qid] = 0.05
            elif spec["type"] == "noul":
                answers[qid] = 0.82
            else:
                answers[qid] = {
                    "choice": "empirical_study",
                    "probabilities": {"empirical_study": 0.9, "other_or_unclear_type": 0.1},
                }
        return _resp({"answers": answers})

    monkeypatch.setattr(safe_url, "open_url", fallback_transport)
    ctx = RelevanceContext(
        question="Does urban congestion pricing improve bus reliability?",
        sub_questions=("How do bus headways change?",),
        rubric_criteria=("SECRET_RUBRIC_PROSE_MUST_NOT_LEAK",),
        section_claims=("SECRET_CLAIM_TEXT_MUST_NOT_LEAK",),
    )
    papers = [
        {
            "title": f"Urban Congestion Pricing Bus Study {i}",
            "year": 2020 + (i % 5),
            "primary_topic": "Transport",
            "abstract": (
                f"Urban congestion pricing improves bus reliability and headway stability {i}. "
                + ("Transit speed empirical study measurements across inner corridors. " * 4)
            ),
            "locator": f"uploads/MOD/secret-file-{i}.pdf",
            "doi": f"10.1000/paper-{i}",
        }
        for i in range(25)
    ]

    reranked = decision_rerank.rerank_search_candidates(papers, ctx)
    assert reranked is not None
    assert len(reranked) == 25
    assert seen_urls == [
        "https://generativelanguage.googleapis.com/v1beta/decisions",
        OPENROUTER_MODELS_URL,
        "https://openrouter.ai/api/v1/decisions",
    ]
    scored_count = sum(1 for _c, out in reranked if out.decision_applied)
    assert scored_count == 20

    monkeypatch.setenv("ESSAY_WRITER_DECISION_MODEL", "https://evil.invalid/model?x=1")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("invalid model must not call network")
        ),
    )
    assert decision_rerank.rerank_search_candidates(papers[:2], ctx) is None

    monkeypatch.delenv("ESSAY_WRITER_DECISION_MODEL", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    def bad_schema_transport(url: str, **kwargs: Any) -> safe_url.Response:
        body = json.loads(kwargs["data"].decode("utf-8"))
        payload_text = json.dumps(body)
        assert "SECRET_CLAIM_TEXT_MUST_NOT_LEAK" not in payload_text
        assert "SECRET_RUBRIC_PROSE_MUST_NOT_LEAK" not in payload_text
        assert "secret-file-" not in payload_text
        assert "10.1000/paper-" not in payload_text
        first_qid = next(iter(body["questions"]))
        return _resp({"answers": {first_qid: {"probability": True}}})

    monkeypatch.setattr(safe_url, "open_url", bad_schema_transport)
    assert decision_rerank.rerank_search_candidates(papers[:2], ctx) is None


def test_offline_env_isolation_strips_decision_vars(tmp_path: Path) -> None:
    for var in (
        "GOOGLE_CLOUD_PROJECT",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "ESSAY_WRITER_DECISION_MODEL",
        "ESSAY_WRITER_DECISION_RERANK",
        "ESSAY_WRITER_DECISION_PROVIDER",
        "GOOGLE_APPLICATION_CREDENTIALS",
    ):
        assert var not in os.environ
    cloudsdk = os.environ.get("CLOUDSDK_CONFIG", "")
    assert cloudsdk and cloudsdk.startswith(str(Path.home()))


def test_decision_client_reads_saved_setup_secrets_and_honors_env_override(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    saved_gemini = "saved-gemini-secret-xyz"
    saved_model = "gemini-decision-2"
    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "GEMINI_API_KEY": saved_gemini,
            "ESSAY_WRITER_DECISION_MODEL": saved_model,
        },
    )

    seen: list[dict[str, Any]] = []

    def fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        seen.append({"url": url, **kwargs})
        body = json.loads(kwargs["data"].decode("utf-8"))
        return _resp({"answers": {qid: {"probability": 0.9} for qid in body["questions"]}})

    monkeypatch.setattr(safe_url, "open_url", fake_open_url)
    q = decision_client.DecisionQuestion("fit", "noul", "Is it relevant?")

    res = decision_client.evaluate_decisions("paper text", [q])
    assert res is not None and res["fit"].probability == 0.9
    assert len(seen) == 1
    assert seen[0]["headers"]["x-goog-api-key"] == saved_gemini
    assert json.loads(seen[0]["data"].decode("utf-8"))["model"] == saved_model

    for off_val in ("0", "false", "off", "no", "FALSE", "Off"):
        seen.clear()
        monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", off_val)
        assert decision_client.evaluate_decisions("paper text", [q]) is None
        assert seen == []

    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "yes")
    monkeypatch.setenv("GEMINI_API_KEY", "env-gemini-override")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_MODEL", "custom-model-2")
    res_override = decision_client.evaluate_decisions("paper text", [q])
    assert res_override is not None
    assert seen[0]["headers"]["x-goog-api-key"] == "env-gemini-override"
    assert json.loads(seen[0]["data"].decode("utf-8"))["model"] == "custom-model-2"


def test_saved_keys_without_opt_in_never_trigger_network(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _write_setup_secrets(
        workspace,
        {
            "GOOGLE_CLOUD_PROJECT": "student-essay-1234",
            "GEMINI_API_KEY": "saved-gemini-key",
            "OPENROUTER_API_KEY": "saved-openrouter-key",
        },
    )
    gcloud_dir = workspace / ".config" / "gcloud"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid",
            "client_secret": "csec",
            "refresh_token": "rtok",
        },
    )
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("network must not run")),
    )
    q = decision_client.DecisionQuestion("fit", "noul", "Is it relevant?")
    assert decision_client.evaluate_decisions("paper text", [q]) is None


def test_decision_reranker_health_modes_adc_hardening_and_vnext_health(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from essay_writer.diagnostics.vnext_health import vnext_essay_health

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("health must not call network")),
    )
    real_run = subprocess.run

    def _no_gcloud_subprocess(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("decision_reranker_health must not invoke subprocess")

    monkeypatch.setattr(subprocess, "run", _no_gcloud_subprocess)

    base = decision_client.decision_reranker_health()
    assert base == {
        "enabled": False,
        "mode": "local_only",
        "provider_preference": "auto",
        "google_cloud_project_present": False,
        "adc_present": False,
        "adc_authorized_user": False,
        "gemini_key_present": False,
        "typesafe_key_present": False,
        "openrouter_key_present": False,
        "last_outcomes": {},
    }
    monkeypatch.setattr(subprocess, "run", real_run)
    assert vnext_essay_health()["decision_reranker"] == base
    monkeypatch.setattr(subprocess, "run", _no_gcloud_subprocess)

    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret-never-in-health")
    ambient = decision_client.decision_reranker_health()
    assert ambient["enabled"] is False
    assert ambient["mode"] == "local_only"
    assert ambient["openrouter_key_present"] is True
    assert "or-secret-never-in-health" not in json.dumps(ambient)

    _write_setup_secrets(workspace, {"ESSAY_WRITER_DECISION_RERANK": "1"})
    or_health = decision_client.decision_reranker_health()
    assert or_health["enabled"] is True
    assert or_health["mode"] == "openrouter"

    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "GEMINI_API_KEY": "gem-secret-never-in-health",
        },
    )
    gem_health = decision_client.decision_reranker_health()
    assert gem_health["enabled"] is True
    assert gem_health["mode"] == "gemini_api_key"
    assert gem_health["gemini_key_present"] is True
    assert "gem-secret-never-in-health" not in json.dumps(gem_health)

    gcloud_dir = workspace / ".config" / "gcloud"
    gcloud_dir.mkdir(parents=True, exist_ok=True)
    real_adc = workspace / "real-adc.json"
    real_adc.write_text(
        json.dumps(
            {
                "type": "authorized_user",
                "client_id": "cid",
                "client_secret": "csec-secret",
                "refresh_token": "rtok-secret",
            }
        ),
        encoding="utf-8",
    )
    adc_path = gcloud_dir / "application_default_credentials.json"
    adc_path.symlink_to(real_adc)
    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "GOOGLE_CLOUD_PROJECT": "essay-proj-1234",
        },
    )
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    sym_health = decision_client.decision_reranker_health()
    assert sym_health == {
        "enabled": False,
        "mode": "local_only",
        "provider_preference": "auto",
        "google_cloud_project_present": True,
        "adc_present": False,
        "adc_authorized_user": False,
        "gemini_key_present": False,
        "typesafe_key_present": False,
        "openrouter_key_present": False,
        "last_outcomes": {},
    }

    adc_path.unlink()
    _write_adc(gcloud_dir, {"type": "service_account", "client_email": "x@example.invalid"})
    sa_health = decision_client.decision_reranker_health()
    assert sa_health["adc_present"] is True
    assert sa_health["adc_authorized_user"] is False
    assert sa_health["enabled"] is False
    assert sa_health["mode"] == "local_only"

    _write_adc(gcloud_dir, b"x" * (decision_client.MAX_ADC_FILE_BYTES + 1))
    big_health = decision_client.decision_reranker_health()
    assert big_health["adc_present"] is True
    assert big_health["adc_authorized_user"] is False
    assert big_health["enabled"] is False

    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid-secret-123",
            "client_secret": "csec-secret-456",
            "refresh_token": "rtok-secret-789",
        },
    )
    gcp_health = decision_client.decision_reranker_health()
    assert gcp_health == {
        "enabled": True,
        "mode": "google_cloud",
        "provider_preference": "auto",
        "google_cloud_project_present": True,
        "adc_present": True,
        "adc_authorized_user": True,
        "gemini_key_present": False,
        "typesafe_key_present": False,
        "openrouter_key_present": False,
        "last_outcomes": {},
    }
    monkeypatch.setattr(subprocess, "run", real_run)
    serialized = json.dumps(vnext_essay_health()["decision_reranker"])
    monkeypatch.setattr(subprocess, "run", _no_gcloud_subprocess)
    for forbidden in (
        str(workspace),
        "application_default_credentials.json",
        "essay-proj-1234",
        "cid-secret-123",
        "csec-secret-456",
        "rtok-secret-789",
    ):
        assert forbidden not in serialized

    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "0")
    disabled_health = decision_client.decision_reranker_health()
    assert disabled_health["enabled"] is False
    assert disabled_health["mode"] == "local_only"
    assert disabled_health["google_cloud_project_present"] is True
    assert disabled_health["adc_authorized_user"] is True


def test_setup_excludes_decision_keys_from_skipped_searches_and_mcp_schemas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.install.setup import essay_setup
    from essay_writer.mcp.server_vnext import REVIEWER_TOOL_SPECS, WRITER_TOOL_SPECS

    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(tmp_path / "ledger"))
    monkeypatch.setattr("essay_writer.workspace.paths.CLOUD_WORKSPACE", tmp_path / "missing-cloud")
    app = tmp_path / "app"
    kb1 = tmp_path / "KB1"

    preview = essay_setup(app_path=str(app), kb1_path=str(kb1), step="preview")
    assert preview["ok"] is True
    assert set(preview["skipped_searches"]) == {"consensus", "unpaywall", "openalex"}

    secret_path = tmp_path / "setup.secrets.json"
    secret_path.write_text(
        json.dumps(
            {
                "GOOGLE_CLOUD_PROJECT": "essay-keep-proj",
                "GEMINI_API_KEY": "gem-keep-secret",
                "OPENROUTER_API_KEY": "or-keep-secret",
                "ESSAY_WRITER_DECISION_RERANK": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_path.chmod(0o600)

    preview2 = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="preview",
        acknowledge_skipped_searches=True,
    )
    assert preview2["ok"] is True
    saved = essay_setup(
        app_path=str(app),
        kb1_path=str(kb1),
        step="save",
        acknowledge_skipped_searches=True,
    )
    assert saved["ok"] is True
    setup_json_text = (tmp_path / "setup.json").read_text(encoding="utf-8")
    for secret in ("essay-keep-proj", "gem-keep-secret", "or-keep-secret"):
        assert secret not in setup_json_text
    stored_after = json.loads(secret_path.read_text(encoding="utf-8"))
    assert stored_after["GOOGLE_CLOUD_PROJECT"] == "essay-keep-proj"
    assert stored_after["GEMINI_API_KEY"] == "gem-keep-secret"
    assert stored_after["OPENROUTER_API_KEY"] == "or-keep-secret"
    assert stored_after["ESSAY_WRITER_DECISION_RERANK"] == "1"

    schema_text = json.dumps(
        [spec.input_schema for spec in (*WRITER_TOOL_SPECS, *REVIEWER_TOOL_SPECS)]
    ).casefold()
    for forbidden in (
        "gemini_api_key",
        "openrouter_api_key",
        "google_cloud_project",
        "decision_rerank",
    ):
        assert forbidden not in schema_text


def test_decision_client_reads_home_dot_secrets_without_setup_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.workspace import paths as essay_paths

    home = tmp_path / "home"
    dot_dir = home / ".essay-writer"
    dot_dir.mkdir(parents=True)
    secret_file = dot_dir / "setup.secrets.json"
    secret_file.write_text(
        json.dumps(
            {
                "OPENROUTER_API_KEY": "or-home-only-secret",
                "ESSAY_WRITER_DECISION_RERANK": "1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    secret_file.chmod(0o600)
    monkeypatch.delenv("ESSAY_WRITER_ROOT", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(essay_paths, "CLOUD_WORKSPACE", tmp_path / "no-cloud")

    health = decision_client.decision_reranker_health()
    assert health["enabled"] is True
    assert health["mode"] == "openrouter"
    assert health["openrouter_key_present"] is True


def test_decision_client_diagnostic_logging_outcomes_and_secret_safety(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import urllib.error

    from essay_writer.diagnostics.redaction import debug_log_path, ml_events_path

    _enable_live_rerank(monkeypatch)
    gemini_secret = "AIza" + "SyTestSecretKey1234567890abcdef"
    openrouter_secret = "sk-or-v1-" + "secretopenrouterkey9876543210"
    project_secret = "secret-proj-999111"
    oauth_token_secret = "ya29." + "secret-oauth-token-1234567890"
    refresh_secret = "rtok-secret-value-5555"
    secret_title = "CONFIDENTIAL_PAPER_TITLE_MUST_NOT_APPEAR"
    secret_question = "CONFIDENTIAL_QUESTION_MUST_NOT_APPEAR"

    monkeypatch.setenv("GEMINI_API_KEY", gemini_secret)
    monkeypatch.setenv("OPENROUTER_API_KEY", openrouter_secret)

    ctx = RelevanceContext(question=f"Does urban congestion pricing help {secret_question}?")
    papers = [
        {
            "title": f"Urban Congestion Pricing Bus Study {secret_title}",
            "year": 2023,
            "primary_topic": "Transport",
            "abstract": (
                "Urban congestion pricing improves bus reliability across metropolitan corridors. "
                * 4
            ),
        }
    ]

    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: _resp({"error": "RAW_OFF_BODY"}, status=400),
    )
    assert decision_rerank.rerank_search_candidates(papers, ctx) is None
    assert not debug_log_path().exists()
    assert not ml_events_path().exists()

    monkeypatch.setenv("ESSAY_WRITER_DEBUG", "1")

    def rate_limit_then_ok(url: str, **kwargs: Any) -> safe_url.Response:
        if urllib.parse.urlsplit(url).hostname == "generativelanguage.googleapis.com":
            raise safe_url.GaveUp(safe_url.RATE_COPY, status=429)
        body = json.loads(kwargs["data"].decode("utf-8"))
        assert "state" in body and "input" not in body
        answers = {
            qid: (
                0.05
                if qid == "prompt_injection_detected"
                else (0.88 if spec["type"] == "noul" else {"choice": "empirical_study"})
            )
            for qid, spec in body["questions"].items()
        }
        return _resp({"answers": answers})

    _stub_openrouter_decision_url(monkeypatch, rate_limit_then_ok)
    ok_res = decision_rerank.rerank_search_candidates(papers, ctx)
    assert ok_res is not None

    rows = [
        json.loads(line)
        for line in ml_events_path().read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(rows) == 2
    assert rows[0]["tool"] == "decision_rerank"
    assert rows[0]["ok"] is False
    assert rows[0]["error"] == "rate_limited"
    assert "provider=google_ai_studio" in rows[0]["reason"]
    assert "outcome=rate_limited" in rows[0]["reason"]
    assert "status=429" in rows[0]["reason"]
    assert "questions=5" in rows[0]["reason"]
    assert "papers=1" in rows[0]["reason"]
    assert "elapsed_ms=" in rows[0]["reason"]

    assert rows[1]["tool"] == "decision_rerank"
    assert rows[1]["ok"] is True
    assert "error" not in rows[1]
    assert "provider=openrouter" in rows[1]["reason"]
    assert "outcome=ok" in rows[1]["reason"]
    assert "status=200" in rows[1]["reason"]
    assert "elapsed_ms=" in rows[1]["reason"]

    gcloud_dir = tmp_path / "secret-gcloud-dir"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid-secret-0001",
            "client_secret": "csec-secret-0002",
            "refresh_token": refresh_secret,
        },
    )
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", project_secret)

    def all_fail_transport(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname
        if host == "oauth2.googleapis.com":
            return _resp({"error": f"bad oauth {oauth_token_secret}"}, status=401)
        if host == "generativelanguage.googleapis.com":
            return _resp({"error": f"RAW_AI_STUDIO_BODY {gemini_secret}"}, status=400)
        return _resp({"error": f"RAW_OPENROUTER_BODY {openrouter_secret}"}, status=400)

    _stub_openrouter_decision_url(monkeypatch, all_fail_transport)
    assert decision_rerank.rerank_search_candidates(papers, ctx) is None

    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    q = [decision_client.DecisionQuestion("q1", "noul", f"Check {secret_question}")]

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(safe_url.GaveUp(safe_url.TIMEOUT_COPY)),
    )
    assert decision_client.evaluate_decisions(f"text {secret_title}", q) is None

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(urllib.error.URLError("RAW_NET_ERR_DETAIL")),
    )
    assert decision_client.evaluate_decisions(f"text {secret_title}", q) is None

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: _resp({"answers": {"wrong_key": 0.5}}, status=200),
    )
    assert decision_client.evaluate_decisions(f"text {secret_title}", q) is None

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(safe_url.GaveUp(safe_url.SERVER_COPY, status=500)),
    )
    assert decision_client.evaluate_decisions(f"text {secret_title}", q) is None

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: _resp({"error": "RAW_429_QUOTA_BODY"}, status=429),
    )
    assert decision_client.evaluate_decisions(f"text {secret_title}", q) is None

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: _resp({"error": "RAW_401_BODY"}, status=401),
    )
    assert decision_client.evaluate_decisions(f"text {secret_title}", q) is None

    ml_text = ml_events_path().read_text(encoding="utf-8")
    debug_text = debug_log_path().read_text(encoding="utf-8")
    all_rows = [json.loads(line) for line in ml_text.splitlines() if line.strip()]
    reasons = [row.get("reason", "") for row in all_rows]
    errors = {row.get("error") for row in all_rows if "error" in row}

    assert {
        "auth_failed",
        "rate_limited",
        "oauth_failed",
        "http_error",
        "fallback_local",
        "timeout",
        "network_error",
        "invalid_response",
    } <= errors
    assert any("provider=google_cloud" in r and "outcome=oauth_failed" in r for r in reasons)
    assert any(
        "provider=google_ai_studio" in r and "outcome=http_error" in r and "status=400" in r
        for r in reasons
    )
    assert any(
        "provider=openrouter" in r and "outcome=http_error" in r and "status=400" in r
        for r in reasons
    )
    assert any(
        "provider=google_ai_studio" in r and "outcome=http_error" in r and "status=500" in r
        for r in reasons
    )
    assert any(
        "provider=google_ai_studio" in r and "outcome=auth_failed" in r and "status=401" in r
        for r in reasons
    )
    assert (
        sum(
            1
            for r in reasons
            if "provider=google_ai_studio" in r
            and "outcome=rate_limited" in r
            and "status=429" in r
        )
        == 2
    )
    assert any("provider=google_ai_studio" in r and "outcome=timeout" in r for r in reasons)
    assert any("provider=google_ai_studio" in r and "outcome=network_error" in r for r in reasons)
    assert any(
        "provider=google_ai_studio" in r and "outcome=invalid_response" in r and "status=200" in r
        for r in reasons
    )
    assert any("outcome=fallback_local" in r for r in reasons)

    assert "decision_rerank" in debug_text
    assert "outcome=fallback_local" in debug_text
    combined_logs = ml_text + "\n" + debug_text
    for forbidden in (
        gemini_secret,
        openrouter_secret,
        project_secret,
        oauth_token_secret,
        refresh_secret,
        "cid-secret-0001",
        "csec-secret-0002",
        "secret-gcloud-dir",
        "application_default_credentials.json",
        "RAW_AI_STUDIO_BODY",
        "RAW_OPENROUTER_BODY",
        "RAW_NET_ERR_DETAIL",
        "RAW_401_BODY",
        "RAW_429_QUOTA_BODY",
        secret_title,
        secret_question,
    ):
        assert forbidden not in combined_logs


def test_decision_provider_preference_pinning_local_pause_and_strict_fallback(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert decision_client.PROVIDER_ENV == "ESSAY_WRITER_DECISION_PROVIDER"
    assert decision_client.VALID_PROVIDER_PREFERENCES == (
        "auto",
        "google_cloud",
        "gemini",
        "typesafe",
        "openrouter",
        "local",
    )

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    gcloud_dir = workspace / ".config" / "gcloud"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid-pref",
            "client_secret": "csec-pref",
            "refresh_token": "rtok-pref",
        },
    )
    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "GOOGLE_CLOUD_PROJECT": "essay-pref-1234",
            "GEMINI_API_KEY": "gem-pref-secret",
            "OPENROUTER_API_KEY": "or-pref-secret",
        },
    )

    ctx = RelevanceContext(question="Does transit investment reduce car commutes?")
    papers = [
        {
            "title": "Municipal Transit Expansion Study",
            "year": 2024,
            "primary_topic": "Transport",
            "abstract": "Rail and bus expansion reduces commuter car trips across cities. " * 3,
        }
    ]
    q = [decision_client.DecisionQuestion("fit", "noul", "Is it relevant?")]

    called_hosts: list[str] = []

    def _ok_transport(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        called_hosts.append(host)
        if host == "oauth2.googleapis.com":
            return _resp({"access_token": "tok-pref-1", "expires_in": 3600})
        body = json.loads(kwargs["data"].decode("utf-8"))
        answers = {
            qid: (
                0.01
                if qid == "prompt_injection_detected"
                else (0.85 if spec["type"] == "noul" else {"choice": "empirical_study"})
            )
            for qid, spec in body["questions"].items()
        }
        return _resp({"answers": answers})

    _stub_openrouter_decision_url(monkeypatch, _ok_transport)

    assert decision_client._provider_preference() == "auto"
    assert decision_client._configured_providers() == (
        "google_ai_studio",
        "openrouter",
        "google_cloud",
    )
    h_auto = decision_client.decision_reranker_health()
    assert h_auto["enabled"] is True
    assert h_auto["mode"] == "gemini_api_key"
    assert h_auto["provider_preference"] == "auto"
    res_auto = decision_client.evaluate_decisions("paper text", q)
    assert res_auto is not None
    assert called_hosts == ["generativelanguage.googleapis.com"]

    called_hosts.clear()
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    assert decision_client._configured_providers() == ("openrouter",)
    h_or = decision_client.decision_reranker_health()
    assert h_or["enabled"] is True
    assert h_or["mode"] == "openrouter"
    assert h_or["provider_preference"] == "openrouter"
    assert decision_client.evaluate_decisions("paper text", q) is not None
    assert called_hosts == ["openrouter.ai"]
    called_hosts.clear()
    assert decision_rerank.rerank_search_candidates(papers, ctx) is not None
    assert called_hosts == ["openrouter.ai"]

    called_hosts.clear()

    def _fail_openrouter(url: str, **_kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        called_hosts.append(host)
        return _resp({"error": "upstream down"}, status=500)

    _stub_openrouter_decision_url(monkeypatch, _fail_openrouter)
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert called_hosts == ["openrouter.ai"]
    called_hosts.clear()
    assert decision_rerank.rerank_search_candidates(papers, ctx) is None
    assert called_hosts == ["openrouter.ai"]

    _stub_openrouter_decision_url(monkeypatch, _ok_transport)
    called_hosts.clear()
    decision_client.clear_decision_token_cache()
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "google_cloud")
    assert decision_client._configured_providers() == ("google_cloud",)
    h_gcp = decision_client.decision_reranker_health()
    assert h_gcp["enabled"] is True
    assert h_gcp["mode"] == "google_cloud"
    assert h_gcp["provider_preference"] == "google_cloud"
    assert decision_rerank.rerank_search_candidates(papers, ctx) is not None
    assert called_hosts == ["oauth2.googleapis.com", "aiplatform.googleapis.com"]

    called_hosts.clear()

    def _fail_aiplatform(url: str, **_kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        called_hosts.append(host)
        if host == "oauth2.googleapis.com":
            return _resp({"access_token": "tok-pref-2", "expires_in": 3600})
        return _resp({"error": "gcp down"}, status=503)

    monkeypatch.setattr(safe_url, "open_url", _fail_aiplatform)
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert called_hosts == ["aiplatform.googleapis.com"]

    _stub_openrouter_decision_url(monkeypatch, _ok_transport)
    for raw_gem in ("gemini", "  Google_AI_Studio  "):
        called_hosts.clear()
        monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", raw_gem)
        assert decision_client._provider_preference() == "gemini"
        assert decision_client._configured_providers() == ("google_ai_studio",)
        h_gem = decision_client.decision_reranker_health()
        assert h_gem["enabled"] is True
        assert h_gem["mode"] == "gemini_api_key"
        assert h_gem["provider_preference"] == "gemini"
        assert decision_rerank.rerank_search_candidates(papers, ctx) is not None
        assert called_hosts == ["generativelanguage.googleapis.com"]

    called_hosts.clear()
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda url, **_kw: (
            called_hosts.append(urllib.parse.urlsplit(url).hostname or "") or _resp({}, status=500)
        ),
    )
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert called_hosts == ["generativelanguage.googleapis.com"]

    for raw_local in ("local", "free", "free_only", "  Free-Only  "):
        assert decision_client.normalize_provider_preference(raw_local) == "local"
        monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", raw_local)
        assert decision_client._provider_preference() == "local"
        monkeypatch.setattr(
            safe_url,
            "open_url",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                AssertionError("local mode must make zero network calls")
            ),
        )
        assert decision_client._configured_providers() == ()
        assert decision_client._rerank_opted_in() is False
        assert decision_client.evaluate_decisions("paper text", q) is None
        assert decision_rerank.rerank_search_candidates(papers, ctx) is None
    h_local = decision_client.decision_reranker_health()
    assert h_local == {
        "enabled": False,
        "mode": "local_only",
        "provider_preference": "local",
        "google_cloud_project_present": True,
        "adc_present": True,
        "adc_authorized_user": True,
        "gemini_key_present": True,
        "typesafe_key_present": False,
        "openrouter_key_present": True,
        "last_outcomes": {
            "google_cloud": "http_error",
            "google_ai_studio": "http_error",
        },
    }


def test_decision_provider_env_override_unrecognized_fallback_and_off_wins(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "ESSAY_WRITER_DECISION_PROVIDER": "openrouter",
            "GEMINI_API_KEY": "gem-secret-override",
            "OPENROUTER_API_KEY": "or-secret-override",
        },
    )

    assert decision_client._provider_preference() == "openrouter"
    h_saved = decision_client.decision_reranker_health()
    assert h_saved["mode"] == "openrouter"
    assert h_saved["provider_preference"] == "openrouter"

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")
    assert decision_client._provider_preference() == "gemini"
    h_env = decision_client.decision_reranker_health()
    assert h_env["mode"] == "gemini_api_key"
    assert h_env["provider_preference"] == "gemini"

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("invalid provider must make zero network calls")
        ),
    )
    for bad_pref in ("nonexistent_provider", "locla", "vertex", "gcp", "bogus"):
        monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", bad_pref)
        assert decision_client._provider_preference() == "invalid"
        assert decision_client._rerank_opted_in() is False
        assert decision_client._configured_providers() == ()
        h_unknown = decision_client.decision_reranker_health()
        assert h_unknown["enabled"] is False
        assert h_unknown["provider_preference"] == "invalid"
        assert h_unknown["mode"] == "local_only"
        assert bad_pref not in json.dumps(h_unknown)
        assert (
            decision_client.evaluate_decisions(
                "paper text", [decision_client.DecisionQuestion("fit", "noul", "Relevant?")]
            )
            is None
        )
        assert (
            decision_rerank.rerank_search_candidates(
                [{"title": "Municipal Transit Study"}],
                RelevanceContext(question="Does transit investment reduce car commutes?"),
            )
            is None
        )

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "0")
    h_off = decision_client.decision_reranker_health()
    assert h_off["enabled"] is False
    assert h_off["mode"] == "local_only"
    assert h_off["provider_preference"] == "openrouter"

    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "1")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "google_cloud")
    h_unconf = decision_client.decision_reranker_health()
    assert h_unconf["enabled"] is False
    assert h_unconf["mode"] == "local_only"
    assert h_unconf["provider_preference"] == "google_cloud"
    assert decision_client._configured_providers() == ()

    _write_setup_secrets(workspace, {"OPENROUTER_API_KEY": "or-secret-override"})
    monkeypatch.delenv("ESSAY_WRITER_DECISION_RERANK", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    h_no_optin = decision_client.decision_reranker_health()
    assert h_no_optin["enabled"] is False
    assert h_no_optin["mode"] == "local_only"
    assert h_no_optin["provider_preference"] == "openrouter"


def test_decision_provider_aliases_saved_invalid_and_invalid_model_health(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for raw, expected in (
        ("google-cloud", "google_cloud"),
        ("  Google-Cloud ", "google_cloud"),
        ("google-ai-studio", "gemini"),
        ("GOOGLE-AI-STUDIO", "gemini"),
        ("off", "local"),
        ("disabled", "local"),
        ("none", "local"),
        ("  NONE  ", "local"),
    ):
        assert decision_client.normalize_provider_preference(raw) == expected

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "ESSAY_WRITER_DECISION_PROVIDER": "vertex",
            "GEMINI_API_KEY": "gem-saved-key",
        },
    )
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("invalid saved provider must not call network")
        ),
    )
    assert decision_client._provider_preference() == "invalid"
    assert decision_client._configured_providers() == ()
    h_saved_bad = decision_client.decision_reranker_health()
    assert h_saved_bad["enabled"] is False
    assert h_saved_bad["mode"] == "local_only"
    assert h_saved_bad["provider_preference"] == "invalid"
    assert (
        decision_client.evaluate_decisions(
            "paper", [decision_client.DecisionQuestion("fit", "noul", "Relevant?")]
        )
        is None
    )

    _write_setup_secrets(
        workspace,
        {
            "ESSAY_WRITER_DECISION_RERANK": "1",
            "GEMINI_API_KEY": "gem-saved-key",
            "ESSAY_WRITER_DECISION_MODEL": "https://evil.invalid/model?x=1",
        },
    )
    h_bad_model = decision_client.decision_reranker_health()
    assert h_bad_model["enabled"] is False
    assert h_bad_model["mode"] == "local_only"
    assert h_bad_model["gemini_key_present"] is True

    monkeypatch.setenv("ESSAY_WRITER_DECISION_MODEL", "bad model with spaces")
    h_bad_env_model = decision_client.decision_reranker_health()
    assert h_bad_env_model["enabled"] is False
    assert h_bad_env_model["mode"] == "local_only"


def test_decision_wire_schema_tolerance_camel_case_nulls_and_nested_noul() -> None:
    qs = [
        decision_client.DecisionQuestion("q_noul_null", "noul", "Fit?"),
        decision_client.DecisionQuestion("q_noul_yes", "noul", "Yes prob?"),
        decision_client.DecisionQuestion("q_noul_nested", "noul", "Nested?"),
        decision_client.DecisionQuestion(
            "q_choice_win",
            "choice",
            "Type?",
            criteria={
                "empirical_study": "emp",
                "review_or_meta_analysis": "rev",
                "policy_or_theoretical": "pol",
                "other_or_unclear_type": "oth",
            },
        ),
        decision_client.DecisionQuestion(
            "q_choice_sel",
            "choice",
            "Type 2?",
            criteria=["empirical_study", "review_or_meta_analysis"],
        ),
        decision_client.DecisionQuestion(
            "q_choice_lbl",
            "choice",
            "Type 3?",
            criteria=["policy_or_theoretical", "empirical_study"],
        ),
        decision_client.DecisionQuestion("q_score", "score", "Quality?"),
    ]
    payload = {
        "answers": [
            {"questionId": "q_noul_null", "noul": None, "probability": 0.85, "confidence": None},
            {"question_id": None, "questionId": "q_noul_yes", "yes_probability": 0.72},
            {"questionId": "q_noul_nested", "noul": {"probability": 0.88}, "confidence": None},
            {
                "questionId": "q_choice_win",
                "choice": None,
                "winner": "empirical_study",
                "probabilities": None,
                "confidence": None,
            },
            {"questionId": "q_choice_sel", "choice": None, "selected": "review_or_meta_analysis"},
            {"questionId": "q_choice_lbl", "label": "policy_or_theoretical", "probabilities": None},
            {"questionId": "q_score", "score": 2.5, "probabilities": None, "confidence": None},
        ]
    }
    parsed = decision_client._parse_decision_response(payload, qs)
    assert parsed is not None
    assert parsed["q_noul_null"].probability == pytest.approx(0.85)
    assert parsed["q_noul_null"].confidence is None
    assert parsed["q_noul_yes"].probability == pytest.approx(0.72)
    assert parsed["q_noul_nested"].probability == pytest.approx(0.88)
    assert parsed["q_choice_win"].choice == "empirical_study"
    assert parsed["q_choice_win"].probabilities is None
    assert parsed["q_choice_win"].confidence is None
    assert parsed["q_choice_sel"].choice == "review_or_meta_analysis"
    assert parsed["q_choice_lbl"].choice == "policy_or_theoretical"
    assert parsed["q_score"].score == pytest.approx(2.5)
    assert parsed["q_score"].probabilities is None

    single_noul = [decision_client.DecisionQuestion("q1", "noul", "Fit?")]
    assert (
        decision_client._parse_decision_response(
            {"answers": {"q1": {"probability": 0.8, "confidence": "bad"}}}, single_noul
        )
        is None
    )
    assert (
        decision_client._parse_decision_response(
            {"answers": {"q1": {"noul": {"probability": True}}}}, single_noul
        )
        is None
    )
    single_choice = [
        decision_client.DecisionQuestion("q2", "choice", "Type?", criteria=["empirical_study"])
    ]
    assert (
        decision_client._parse_decision_response(
            {
                "answers": {
                    "q2": {"choice": "empirical_study", "probabilities": {"empirical_study": 1.5}}
                }
            },
            single_choice,
        )
        is None
    )


def test_score_wire_schema_criteria_array_live_response_and_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_live_rerank(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk" + "-or-v1-score-wire-test")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")

    four_levels = (
        "missing: Criterion absent from draft.",
        "surface_only: Mentioned briefly without sustained analysis.",
        "developed: Clear analysis with relevant evidence.",
        "thorough: Sustained depth across the essay.",
    )
    q_seq = decision_client.DecisionQuestion(
        "r01", "score", "Rate rubric coverage.", criteria=four_levels
    )
    q_map = decision_client.DecisionQuestion(
        "r02",
        "score",
        "Rate rubric coverage.",
        criteria={"0": "low", "1": "mid", "2": "high"},
    )

    raw_body = decision_client.build_decision_request_body(
        "microsoft/microsoft-decision-1.1", "draft", [q_seq, q_map], input_field="state"
    )
    assert raw_body is not None
    parsed_body = json.loads(raw_body.decode("utf-8"))
    assert parsed_body["questions"]["r01"]["type"] == "score"
    assert parsed_body["questions"]["r01"]["criteria"] == list(four_levels)
    assert "levels" not in parsed_body["questions"]["r01"]
    assert parsed_body["questions"]["r02"]["criteria"] == ["low", "mid", "high"]
    assert "levels" not in parsed_body["questions"]["r02"]

    for bad_criteria in (
        None,
        [],
        ["only_one"],
        ["valid", "   "],
        "not_a_list_of_levels",
        [f"level_{i}" for i in range(256)],
    ):
        bad_q = decision_client.DecisionQuestion(
            "bad",
            "score",
            "Rate.",
            criteria=bad_criteria,  # type: ignore[arg-type]
        )
        assert (
            decision_client.build_decision_request_body(
                "microsoft/microsoft-decision-1.1", "draft", [bad_q]
            )
            is None
        )
    q_255 = decision_client.DecisionQuestion(
        "ok255", "score", "Rate.", criteria=[f"l{i}" for i in range(255)]
    )
    assert (
        decision_client.build_decision_request_body(
            "microsoft/microsoft-decision-1.1", "draft", [q_255]
        )
        is not None
    )

    live_answer = {
        "type": "score",
        "score": 2.0024338,
        "legend": {
            "0": four_levels[0],
            "1": four_levels[1],
            "2": four_levels[2],
            "3": four_levels[3],
        },
        "probabilities": {"0": 0.0009, "1": 0.0016, "2": 0.9915, "3": 0.0060},
        "confidence": 0.9886,
    }
    captured_hosts: list[str | None] = []

    def fake_live_score(url: str, **kwargs: Any) -> safe_url.Response:
        captured_hosts.append(urllib.parse.urlparse(url).hostname)
        req = json.loads(kwargs["data"].decode("utf-8"))
        assert req["questions"]["r01"]["criteria"] == list(four_levels)
        assert "levels" not in req["questions"]["r01"]
        return _resp({"answers": {"r01": live_answer}})

    _stub_openrouter_decision_url(monkeypatch, fake_live_score)
    res = decision_client.evaluate_decisions("draft text", [q_seq])
    assert res is not None
    assert captured_hosts == ["openrouter.ai"]
    assert res["r01"].score == pytest.approx(2.0024338)
    assert res["r01"].confidence == pytest.approx(0.9886)
    assert res["r01"].probabilities == {
        "0": pytest.approx(0.0009),
        "1": pytest.approx(0.0016),
        "2": pytest.approx(0.9915),
        "3": pytest.approx(0.0060),
    }

    bad_payloads: list[Any] = [
        True,
        False,
        float("nan"),
        float("inf"),
        float("-inf"),
        -0.1,
        -0.51,
        3.1,
        3.51,
        99.0,
        {"score": True},
        {"score": False},
        {"score": float("nan")},
        {"score": float("inf")},
        {"score": -0.05},
        {"score": 3.05},
        {"score": -1.0},
        {"score": 4.0},
        {"score": "2.0"},
        {"score": 2.0, "probabilities": {"0": True}},
        {"score": 2.0, "probabilities": {"0": 1.2}},
        {"score": 2.0, "probabilities": {"0": float("nan")}},
        {"score": 2.0, "confidence": True},
        {"score": 2.0, "confidence": 1.5},
    ]
    for bad_val in bad_payloads:
        assert (
            decision_client._parse_decision_response({"answers": {"r01": bad_val}}, [q_seq]) is None
        ), f"Expected rejection for {bad_val!r}"


def test_decision_end_to_end_monotonic_deadline_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_live_rerank(monkeypatch)
    gcloud_dir = tmp_path / "gcloud"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid",
            "client_secret": "csec",
            "refresh_token": "rtok",
        },
    )
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "deadline-proj-123")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-deadline-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-deadline-key")

    now = {"t": 100.0}
    monkeypatch.setattr(decision_client.time, "monotonic", lambda: now["t"])

    seen_calls: list[tuple[str, float]] = []

    def slow_primary_falls_back_under_auto(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        dl = float(kwargs["deadline_seconds"])
        seen_calls.append((host, dl))
        if host == "generativelanguage.googleapis.com":
            now["t"] += 5.5
            return _resp({"error": "slow"}, status=503)
        if url == OPENROUTER_MODELS_URL:
            return _openrouter_catalog_resp()
        if host == "openrouter.ai":
            return _resp({"answers": {"q1": 0.77}})
        raise AssertionError(f"unexpected host {host}")

    monkeypatch.setattr(safe_url, "open_url", slow_primary_falls_back_under_auto)
    q = [decision_client.DecisionQuestion("q1", "noul", "Relevant?")]
    auto_res = decision_client.evaluate_decisions("paper text", q, deadline_seconds=10.0)
    assert auto_res is not None
    assert auto_res["q1"].probability == pytest.approx(0.77)
    assert seen_calls == [
        ("generativelanguage.googleapis.com", pytest.approx(10.0 / 3.0)),
        ("openrouter.ai", pytest.approx(2.25 * 0.35, rel=1e-6)),
        ("openrouter.ai", pytest.approx(2.25)),
    ]

    seen_calls.clear()
    now["t"] = 150.0
    decision_client.clear_decision_token_cache()
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "google_cloud")

    def slow_oauth_then_401_then_exhaust(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        dl = float(kwargs["deadline_seconds"])
        seen_calls.append((host, dl))
        if host == "oauth2.googleapis.com":
            now["t"] += 6.0
            return _resp({"access_token": "tok-dl-2", "expires_in": 3600})
        if host == "aiplatform.googleapis.com":
            now["t"] += 4.5
            return _resp({"error": "slow"}, status=503)
        raise AssertionError(f"must not fall through to {host} after deadline exhausted")

    monkeypatch.setattr(safe_url, "open_url", slow_oauth_then_401_then_exhaust)
    assert decision_client.evaluate_decisions("paper text", q, deadline_seconds=10.0) is None
    assert len(seen_calls) == 2
    assert seen_calls[0] == ("oauth2.googleapis.com", pytest.approx(10.0))
    assert seen_calls[1] == ("aiplatform.googleapis.com", pytest.approx(4.0))

    seen_calls.clear()
    now["t"] = 200.0
    decision_client.clear_decision_token_cache()

    def seed_token(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        if host == "oauth2.googleapis.com":
            return _resp({"access_token": "cached-tok", "expires_in": 3600})
        return _resp({"answers": {"q1": 0.9}})

    monkeypatch.setattr(safe_url, "open_url", seed_token)
    assert decision_client.evaluate_decisions("paper text", q, deadline_seconds=10.0) is not None

    now["t"] = 210.0
    ai_calls = {"n": 0}

    def retry_401_exhausts(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        dl = float(kwargs["deadline_seconds"])
        seen_calls.append((host, dl))
        if host == "aiplatform.googleapis.com":
            ai_calls["n"] += 1
            now["t"] += 7.0
            return _resp({"error": "expired"}, status=401)
        if host == "oauth2.googleapis.com":
            now["t"] += 3.5
            return _resp({"access_token": "refreshed-tok", "expires_in": 3600})
        raise AssertionError(f"must not call {host} after deadline exhausted")

    monkeypatch.setattr(safe_url, "open_url", retry_401_exhausts)
    assert decision_client.evaluate_decisions("paper text", q, deadline_seconds=10.0) is None
    assert ai_calls["n"] == 1
    assert seen_calls == [
        ("aiplatform.googleapis.com", pytest.approx(10.0)),
        ("oauth2.googleapis.com", pytest.approx(3.0)),
    ]

    seen_calls.clear()
    monkeypatch.delenv("ESSAY_WRITER_DECISION_PROVIDER", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    now["t"] = 300.0

    def rerank_hop_exhausts(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        dl = float(kwargs["deadline_seconds"])
        seen_calls.append((host, dl))
        if host == "generativelanguage.googleapis.com":
            now["t"] += 10.5
            return _resp({"error": "slow"}, status=503)
        raise AssertionError("OpenRouter must not be called after deadline exhausted")

    monkeypatch.setattr(safe_url, "open_url", rerank_hop_exhausts)
    ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    papers = [{"title": "Urban Congestion Pricing and Bus Reliability"}]
    assert decision_rerank.rerank_search_candidates(papers, ctx) is None
    assert seen_calls == [("generativelanguage.googleapis.com", pytest.approx(5.0))]


def test_decision_utf8_cjk_batch_trims_abstracts_under_post_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_live_rerank(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-cjk-key")

    cjk_abs = "城市拥堵收费显著提升公交准点率与通勤效率" * 60
    cjk_title_pad = "城市交通政策研究论文标题样本" * 20
    cjk_topic = "城市交通经济学与公共交通管理研究" * 7
    assert len(cjk_abs) == 1200
    assert len(cjk_abs.encode("utf-8")) == 3600
    ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    papers = [
        {
            "title": f"Urban Congestion Pricing and Bus Reliability Study {i} {cjk_title_pad}",
            "year": 2024,
            "primary_topic": cjk_topic,
            "abstract": cjk_abs,
            "doi": f"10.1000/cjk-{i}",
        }
        for i in range(25)
    ]

    indices = list(range(25))
    input_text, questions, _prefix = decision_rerank._build_rerank_payload(papers, indices, ctx)
    encoded = decision_client._build_request_body(
        decision_client.DEFAULT_GOOGLE_MODEL, input_text, questions, input_field="input"
    )
    assert encoded is not None
    assert len(encoded) <= safe_url.MAX_POST_BODY_BYTES

    seen_bytes: list[int] = []

    def ok_cjk(url: str, **kwargs: Any) -> safe_url.Response:
        seen_bytes.append(len(kwargs["data"]))
        body = json.loads(kwargs["data"].decode("utf-8"))
        answers = {
            qid: (
                0.01
                if qid == "prompt_injection_detected"
                else (0.85 if spec["type"] == "noul" else {"choice": "empirical_study"})
            )
            for qid, spec in body["questions"].items()
        }
        return _resp({"answers": answers})

    monkeypatch.setattr(safe_url, "open_url", ok_cjk)
    reranked = decision_rerank.rerank_search_candidates(papers, ctx)
    assert reranked is not None
    assert len(reranked) == 25
    assert seen_bytes and seen_bytes[0] <= safe_url.MAX_POST_BODY_BYTES


def test_decision_oauth_short_ttl_not_cached_and_preflight_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_live_rerank(monkeypatch)
    gcloud_dir = tmp_path / "gcloud"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid",
            "client_secret": "csec",
            "refresh_token": "rtok",
        },
    )
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "ttl-proj-1234")
    decision_client.clear_decision_token_cache()

    oauth_calls = {"n": 0}
    ttl_sequence = [5, 60, 120]

    def ttl_open(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        if host == "oauth2.googleapis.com":
            exp = ttl_sequence[oauth_calls["n"]]
            oauth_calls["n"] += 1
            return _resp({"access_token": f"tok-short-{oauth_calls['n']}", "expires_in": exp})
        return _resp({"answers": {"q1": 0.9}})

    monkeypatch.setattr(safe_url, "open_url", ttl_open)
    q = [decision_client.DecisionQuestion("q1", "noul", "Relevant?")]
    assert decision_client.evaluate_decisions("paper", q) is not None
    assert oauth_calls["n"] == 1
    assert decision_client.evaluate_decisions("paper", q) is not None
    assert oauth_calls["n"] == 2
    assert decision_client.evaluate_decisions("paper", q) is not None
    assert oauth_calls["n"] == 3
    assert decision_client.evaluate_decisions("paper", q) is not None
    assert oauth_calls["n"] == 3

    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            AssertionError("preflight failure must not call network")
        ),
    )
    dup_qs = [
        decision_client.DecisionQuestion("dup", "noul", "First?"),
        decision_client.DecisionQuestion("dup", "noul", "Second?"),
    ]
    assert decision_client.evaluate_decisions("paper", dup_qs) is None

    blank_ctx = RelevanceContext(
        question="   ",
        sub_questions=("  ",),
        rubric_criteria=("Must cite empirical data",),
    )
    assert (
        decision_rerank.rerank_search_candidates([{"title": "Empirical Data Study"}], blank_ctx)
        is None
    )

    ctx = RelevanceContext(question="Does urban congestion pricing improve bus reliability?")
    cands = [
        {
            "title": "Whitespace Abstract Paper",
            "abstract": "   \n\t  ",
            "abstract_snippet": "Fallback snippet for whitespace abstract.",
        },
        {
            "title": "Non-String Abstract Paper",
            "abstract": 12345,
            "abstract_snippet": "Fallback snippet for non-string abstract.",
        },
    ]
    payload_str, _qs, _pmap = decision_rerank._build_rerank_payload(cands, [0, 1], ctx)
    payload_obj = json.loads(payload_str)
    assert payload_obj["papers"][0]["abstract"] == "Fallback snippet for whitespace abstract."
    assert payload_obj["papers"][1]["abstract"] == "Fallback snippet for non-string abstract."


def test_multimodal_request_builder_wire_schema_and_validation() -> None:
    import base64

    assert decision_client.MAX_MULTIMODAL_RAW_BYTES == 4 * 1024 * 1024
    assert decision_client.MAX_MULTIMODAL_PAGES == 3

    q = decision_client.DecisionQuestion(
        question_id="c01",
        kind="choice",
        instructions="Classify support from page image.",
        criteria={
            "supported": "Supported by image",
            "extrapolatory": "Over-claimed",
            "contradicted": "Contradicted by image",
        },
    )
    png1 = _minimal_valid_png_bytes(32)
    png2 = _minimal_valid_png_bytes(48)

    body = decision_client.build_multimodal_decision_request_body(
        "gemini-decision-2",
        '{"claims":[{"id":"c01"}]}',
        [("image/png", png1), ("image/png", png2)],
        [q],
    )
    assert body is not None
    parsed = json.loads(body.decode("utf-8"))
    assert parsed["model"] == "gemini-decision-2"
    assert isinstance(parsed["input"], list) and len(parsed["input"]) == 3
    assert parsed["input"][0] == {"type": "text", "text": '{"claims":[{"id":"c01"}]}'}
    assert parsed["input"][1] == {
        "type": "image",
        "mime_type": "image/png",
        "data": base64.b64encode(png1).decode("ascii"),
    }
    assert parsed["input"][2] == {
        "type": "image",
        "mime_type": "image/png",
        "data": base64.b64encode(png2).decode("ascii"),
    }
    assert "c01" in parsed["questions"]

    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [], [q]
        )
        is None
    )
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("image/png", png1)] * 4, [q]
        )
        is None
    )

    pdf1 = b"%PDF-1.7\n1 0 obj << >> endobj\n%%EOF\n"
    mixed_body = decision_client.build_multimodal_decision_request_body(
        "gemini-decision-2",
        '{"claims":[{"id":"c01"}]}',
        [("application/pdf", pdf1), ("image/png", png1)],
        [q],
    )
    assert mixed_body is not None
    mixed_parsed = json.loads(mixed_body.decode("utf-8"))
    assert mixed_parsed["input"][0] == {"type": "text", "text": '{"claims":[{"id":"c01"}]}'}
    assert mixed_parsed["input"][1] == {
        "type": "document",
        "mime_type": "application/pdf",
        "data": base64.b64encode(pdf1).decode("ascii"),
        "resolution": "high",
    }
    assert mixed_parsed["input"][2] == {
        "type": "image",
        "mime_type": "image/png",
        "data": base64.b64encode(png1).decode("ascii"),
    }

    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("image/jpeg", png1)], [q]
        )
        is None
    )
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("application/pdf", png1)], [q]
        )
        is None
    )
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("application/pdf", b"%PDF-")], [q]
        )
        is None
    )
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("image/png", b"%PDF-1.6 disguised")], [q]
        )
        is None
    )

    oversized_png = b"\x89PNG\r\n\x1a\n" + (b"x" * decision_client.MAX_MULTIMODAL_PART_BYTES)
    oversized_pdf = b"%PDF-1.7\n" + (b"x" * decision_client.MAX_MULTIMODAL_PART_BYTES)
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("image/png", oversized_png)], [q]
        )
        is None
    )
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2", "hello", [("application/pdf", oversized_pdf)], [q]
        )
        is None
    )

    big_chunk = b"\x89PNG\r\n\x1a\n" + (b"x" * (2 * 1024 * 1024))
    assert (
        decision_client.build_multimodal_decision_request_body(
            "gemini-decision-2",
            "hello",
            [("image/png", big_chunk), ("image/png", big_chunk), ("image/png", png1)],
            [q],
        )
        is None
    )


def test_multimodal_decisions_gemini_only_never_calls_openrouter_and_supports_gcp_and_aistudio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision_client.clear_decision_token_cache()
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk" + "-or-v1-multimodal-test-1234567890")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")

    q = decision_client.DecisionQuestion(
        question_id="c01",
        kind="choice",
        instructions="Classify support.",
        criteria={"supported": "Yes", "extrapolatory": "Over", "contradicted": "No"},
    )
    png1 = _minimal_valid_png_bytes(64)

    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        calls.append((url, dict(kwargs)))
        host = urllib.parse.urlparse(url).hostname
        if host == "oauth2.googleapis.com":
            return _resp({"access_token": "tok-mm-gcp-123456", "expires_in": 3600})
        return _resp({"answers": {"c01": {"choice": "contradicted"}}})

    monkeypatch.setattr(safe_url, "open_url", fake_open_url)

    assert decision_client.has_gemini_audit_provider() is False
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check claim", [("image/png", png1)], [q]
        )
        is None
    )
    assert calls == []

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "auto")
    assert decision_client.has_gemini_audit_provider() is False
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check claim", [("image/png", png1)], [q]
        )
        is None
    )
    assert calls == []

    monkeypatch.setenv("GEMINI_API_KEY", "AI" + "za" + "SyMultimodalTestKey123456789")
    assert decision_client.has_gemini_audit_provider() is True

    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    assert decision_client.has_gemini_audit_provider() is False
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check claim", [("image/png", png1)], [q]
        )
        is None
    )
    assert calls == []

    for env_key, env_val in (
        ("ESSAY_WRITER_DECISION_PROVIDER", "local"),
        ("ESSAY_WRITER_DECISION_PROVIDER", "not_a_provider"),
    ):
        monkeypatch.setenv(env_key, env_val)
        assert decision_client.has_gemini_audit_provider() is False
        assert (
            decision_client.evaluate_multimodal_decisions_with_meta(
                "check claim", [("image/png", png1)], [q]
            )
            is None
        )
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "gemini")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "0")
    assert decision_client.has_gemini_audit_provider() is False
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check claim", [("image/png", png1)], [q]
        )
        is None
    )
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check claim", [("image/png", png1)], [q]
        )
        is None
    )
    assert calls == []

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    res_ai = decision_client.evaluate_multimodal_decisions_with_meta(
        "check claim", [("image/png", png1)], [q]
    )
    assert res_ai is not None
    ans_ai, prov_ai, model_ai = res_ai
    assert ans_ai["c01"].choice == "contradicted"
    assert prov_ai == "google_ai_studio"
    assert model_ai == decision_client.DEFAULT_GOOGLE_MODEL
    assert len(calls) == 1
    ai_url, ai_kw = calls[0]
    assert urllib.parse.urlparse(ai_url).hostname == "generativelanguage.googleapis.com"
    assert ai_kw["allow_redirects"] is False
    assert ai_kw["allowed_hosts"] == frozenset({"generativelanguage.googleapis.com"})
    assert ai_kw["max_attempts"] == 1
    assert ai_kw["max_post_bytes"] == safe_url.MAX_MULTIMODAL_POST_BODY_BYTES

    calls.clear()
    gcloud_dir = tmp_path / "gcloud_mm"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid.apps.googleusercontent.com",
            "client_secret": "csecret-mm",
            "refresh_token": "1//refresh-mm",
        },
    )
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(gcloud_dir))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "essay-mm-proj-2026")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "google_cloud")
    assert decision_client.has_gemini_audit_provider() is True

    res_gcp = decision_client.evaluate_multimodal_decisions_with_meta(
        "check claim", [("image/png", png1)], [q]
    )
    assert res_gcp is not None
    ans_gcp, prov_gcp, model_gcp = res_gcp
    assert ans_gcp["c01"].choice == "contradicted"
    assert prov_gcp == "google_cloud"
    assert model_gcp == decision_client.DEFAULT_GOOGLE_MODEL
    assert len(calls) == 2
    assert urllib.parse.urlparse(calls[0][0]).hostname == "oauth2.googleapis.com"
    gcp_url, gcp_kw = calls[1]
    assert urllib.parse.urlparse(gcp_url).hostname == "aiplatform.googleapis.com"
    assert gcp_kw["allow_redirects"] is False
    assert gcp_kw["allowed_hosts"] == frozenset({"aiplatform.googleapis.com"})
    assert gcp_kw["max_attempts"] == 1
    assert gcp_kw["max_post_bytes"] == safe_url.MAX_MULTIMODAL_POST_BODY_BYTES

    calls.clear()
    pdf1 = b"%PDF-1.7\n1 0 obj << >> endobj\n%%EOF\n"
    res_gcp_pdf = decision_client.evaluate_multimodal_decisions_with_meta(
        "check pdf claim", [("application/pdf", pdf1)], [q]
    )
    assert res_gcp_pdf is not None
    assert len(calls) == 1
    pdf_url, pdf_kw = calls[0]
    assert urllib.parse.urlparse(pdf_url).hostname == "aiplatform.googleapis.com"
    pdf_sent = json.loads(pdf_kw["data"].decode("utf-8"))
    assert pdf_sent["input"][1]["type"] == "document"
    assert pdf_sent["input"][1]["mime_type"] == "application/pdf"
    assert pdf_sent["input"][1]["resolution"] == "high"

    calls.clear()
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "openrouter")
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check pdf claim", [("application/pdf", pdf1)], [q]
        )
        is None
    )
    assert calls == []

    calls.clear()
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "auto")
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)

    def fake_gemini_500(url: str, **kwargs: Any) -> safe_url.Response:
        calls.append((url, dict(kwargs)))
        assert urllib.parse.urlparse(url).hostname != "openrouter.ai"
        return _resp({"error": "upstream_error"}, status=500)

    monkeypatch.setattr(safe_url, "open_url", fake_gemini_500)
    assert (
        decision_client.evaluate_multimodal_decisions_with_meta(
            "check claim", [("image/png", png1)], [q]
        )
        is None
    )
    assert len(calls) == 1
    assert urllib.parse.urlparse(calls[0][0]).hostname == "generativelanguage.googleapis.com"


def test_parse_decision_response_strict_rejects_refusal_objects_with_zeroed_values() -> None:
    q_choice = decision_client.DecisionQuestion(
        question_id="q_choice",
        kind="choice",
        instructions="Classify support.",
        criteria={"supported": "Yes", "contradicted": "No"},
    )
    q_noul = decision_client.DecisionQuestion(
        question_id="q_noul",
        kind="noul",
        instructions="Relevant?",
    )

    refusal_choice_payloads = [
        {"answers": {"q_choice": {"refused": True, "choice": "supported"}}},
        {"answers": {"q_choice": {"refusal": "safety_policy", "choice": "supported"}}},
        {"answers": {"q_choice": {"blocked": True, "choice": "supported"}}},
        {"answers": {"q_choice": {"status": "safety_blocked", "choice": "supported"}}},
        {"answers": {"q_choice": {"error": {"code": 500}, "choice": "supported"}}},
    ]
    for payload in refusal_choice_payloads:
        assert (
            decision_client._parse_decision_response(payload, [q_choice], allow_partial=False)
            is None
        )

    refusal_noul_payloads = [
        {"answers": {"q_noul": {"refused": True, "probability": 0.0}}},
        {"answers": {"q_noul": {"status": "refused", "probability": 0.0}}},
        {"answers": {"q_noul": {"error": "blocked", "probability": 0.0}}},
    ]
    for payload in refusal_noul_payloads:
        assert (
            decision_client._parse_decision_response(payload, [q_noul], allow_partial=False) is None
        )


def test_essay_writer_credential_fingerprint_is_salted_and_tenant_scoped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """EssayWriterCredentialBroker uses per-process salted HMAC-SHA256 scoped by tenant."""
    import hashlib

    monkeypatch.setenv("TYPESAFE_API_KEY", "ts-fake-fp-key-123456")
    broker_a = decision_client.EssayWriterCredentialBroker()
    broker_b = decision_client.EssayWriterCredentialBroker()

    fp_a_default = broker_a.credential_fingerprint("typesafe", tenant="default")
    fp_a_other = broker_a.credential_fingerprint("typesafe", tenant="tenant-2")
    fp_b_default = broker_b.credential_fingerprint("typesafe", tenant="default")

    unsalted = hashlib.sha256(
        json.dumps(
            ["typesafe", "ts-fake-fp-key-123456"], ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()

    assert len(fp_a_default) == 64
    assert fp_a_default != unsalted
    assert fp_a_default != fp_a_other
    assert fp_a_default != fp_b_default
    assert fp_a_default == broker_a.credential_fingerprint("typesafe", tenant="default")


def test_parse_single_answer_probabilities_validation_and_canonicalization() -> None:
    q_noul = decision_client.DecisionQuestion("q_noul", "noul", "Fit?")
    noul_ans = decision_client._parse_single_answer(q_noul, {"probability": 0.73})
    assert noul_ans is not None and noul_ans.probability == pytest.approx(0.73)

    q_choice = decision_client.DecisionQuestion(
        "q_choice",
        "choice",
        "Stance?",
        criteria=["supports", "neutral", "contradicts"],
    )
    assert (
        decision_client._parse_single_answer(
            q_choice,
            {"choice": "supports", "probabilities": {"supports": 0.8, "invented": 0.2}},
        )
        is None
    )
    for bad_probs in (
        {},
        {"supports": 0.90},
        {"supports": 0.97},
        {"supports": 0.80, "neutral": 0.23},
        {"supports": 0.80, "neutral": 0.35},
    ):
        assert (
            decision_client._parse_single_answer(
                q_choice, {"choice": "supports", "probabilities": bad_probs}
            )
            is None
        )
    tol_low = decision_client._parse_single_answer(
        q_choice, {"choice": "supports", "probabilities": {"supports": 0.99}}
    )
    assert tol_low is not None and tol_low.probabilities == {
        "supports": pytest.approx(0.99),
        "neutral": 0.0,
        "contradicts": 0.0,
    }
    tol_high = decision_client._parse_single_answer(
        q_choice, {"choice": "supports", "probabilities": {"supports": 0.80, "neutral": 0.21}}
    )
    assert tol_high is not None and tol_high.probabilities == {
        "supports": pytest.approx(0.80),
        "neutral": pytest.approx(0.21),
        "contradicts": 0.0,
    }
    partial_choice = decision_client._parse_single_answer(
        q_choice,
        {"choice": "supports", "probabilities": {"supports": 0.85, "neutral": 0.15}},
    )
    assert partial_choice is not None
    assert partial_choice.probabilities == {
        "supports": pytest.approx(0.85),
        "neutral": pytest.approx(0.15),
        "contradicts": 0.0,
    }
    none_choice = decision_client._parse_single_answer(
        q_choice, {"choice": "supports", "probabilities": None}
    )
    assert none_choice is not None and none_choice.probabilities is None

    q_score = decision_client.DecisionQuestion(
        "q_score",
        "score",
        "Rubric depth?",
        criteria=["missing", "surface", "developed", "thorough"],
    )
    for bad_score_probs in (
        {},
        {"0": 0.90},
        {"0": 0.80, "1": 0.35},
        {"1": 0.80, "4": 0.20},
        {"extra": 1.0},
    ):
        assert (
            decision_client._parse_single_answer(
                q_score, {"score": 2.0, "probabilities": bad_score_probs}
            )
            is None
        )
    partial_score = decision_client._parse_single_answer(
        q_score, {"score": 2.0, "probabilities": {"1": 0.25, "2": 0.75}}
    )
    assert partial_score is not None
    assert partial_score.probabilities == {
        "0": 0.0,
        "1": pytest.approx(0.25),
        "2": pytest.approx(0.75),
        "3": 0.0,
    }
    none_score = decision_client._parse_single_answer(
        q_score, {"score": 2.0, "probabilities": None}
    )
    assert none_score is not None and none_score.probabilities is None


def test_auth_failed_classification_session_exclusion_and_health_last_outcomes_debug_off(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.diagnostics.redaction import debug_log_path, ml_events_path
    from essay_writer.diagnostics.vnext_health import vnext_essay_health

    assert "auth_failed" in decision_client._BURST_FAILURE_OUTCOMES
    monkeypatch.delenv("ESSAY_WRITER_DEBUG", raising=False)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_RERANK", "1")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_AUDIT", "1")

    bad_gem_key = "AIza" + "SyBadKey1234567890"
    good_gem_key = "AIza" + "SyGoodKey0987654321"
    or_key = "sk-or-v1-" + "backupkey999999999"
    monkeypatch.setenv("GEMINI_API_KEY", bad_gem_key)
    monkeypatch.setenv("OPENROUTER_API_KEY", or_key)

    q = [decision_client.DecisionQuestion("q1", "noul", "Relevant?")]
    seen_hosts: list[str] = []

    def fail_gem_generic_403_ok_or(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        seen_hosts.append(host)
        if host == "generativelanguage.googleapis.com":
            return _resp({"error": f"forbidden {bad_gem_key}"}, status=403)
        return _resp({"answers": {"q1": 0.91}})

    _stub_openrouter_decision_url(monkeypatch, fail_gem_generic_403_ok_or)
    res_waf = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res_waf is not None and res_waf[1] == "openrouter"
    assert seen_hosts == ["generativelanguage.googleapis.com", "openrouter.ai"]
    assert "google_ai_studio" not in decision_client.session_excluded_providers()
    assert decision_client.last_decision_outcomes() == {
        "google_ai_studio": "http_error",
        "openrouter": "ok",
    }

    seen_hosts.clear()

    def fail_gem_auth_403_ok_or(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        seen_hosts.append(host)
        if host == "generativelanguage.googleapis.com":
            return _resp({"detail": {"error_type": "authentication_error"}}, status=403)
        return _resp({"answers": {"q1": 0.91}})

    _stub_openrouter_decision_url(monkeypatch, fail_gem_auth_403_ok_or)
    res1 = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res1 is not None and res1[1] == "openrouter"
    assert seen_hosts == ["generativelanguage.googleapis.com", "openrouter.ai"]
    assert "google_ai_studio" in decision_client.session_excluded_providers()

    seen_hosts.clear()
    res2 = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res2 is not None and res2[1] == "openrouter"
    assert seen_hosts == ["openrouter.ai"]

    assert not debug_log_path().exists()
    assert not ml_events_path().exists()
    health = vnext_essay_health()
    expected_outcomes = {"google_ai_studio": "auth_failed", "openrouter": "ok"}
    assert health["decision_reranker"]["last_outcomes"] == expected_outcomes
    assert health["decision_audit"]["last_outcomes"] == expected_outcomes
    serialized_health = json.dumps(health)
    for secret in (bad_gem_key, or_key):
        assert secret not in serialized_health

    monkeypatch.setenv("GEMINI_API_KEY", good_gem_key)
    assert "google_ai_studio" not in decision_client.session_excluded_providers()
    health_after_rotate = vnext_essay_health()
    assert health_after_rotate["decision_reranker"]["last_outcomes"] == {"openrouter": "ok"}

    def fail_gem_401_ok_or(url: str, **kwargs: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        seen_hosts.append(host)
        if host == "generativelanguage.googleapis.com":
            return _resp({"error": "unauthorized"}, status=401)
        return _resp({"answers": {"q1": 0.91}})

    seen_hosts.clear()
    _stub_openrouter_decision_url(monkeypatch, fail_gem_401_ok_or)
    res_401 = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res_401 is not None and res_401[1] == "openrouter"
    assert "google_ai_studio" in decision_client.session_excluded_providers()

    monkeypatch.setenv("GEMINI_API_KEY", good_gem_key + "v2")
    assert "google_ai_studio" not in decision_client.session_excluded_providers()

    seen_hosts.clear()
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda url, **_kw: _resp({"answers": {"q1": 0.85}}),
    )
    res3 = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res3 is not None and res3[1] == "google_ai_studio"
    assert vnext_essay_health()["decision_reranker"]["last_outcomes"] == {
        "google_ai_studio": "ok",
        "openrouter": "ok",
    }

    decision_client.clear_decision_token_cache()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    gcloud_dir = workspace / ".config" / "gcloud"
    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid-auth",
            "client_secret": "csec-auth",
            "refresh_token": "rtok-bad-1",
        },
    )
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "auth-proj-1234")
    gc_hosts: list[str] = []

    def gc_401_transport(url: str, **_kw: Any) -> safe_url.Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        gc_hosts.append(host)
        if host == "oauth2.googleapis.com":
            return _resp({"access_token": "tok-fresh-bad", "expires_in": 3600})
        return _resp({"error": "unauthorized"}, status=401)

    monkeypatch.setattr(safe_url, "open_url", gc_401_transport)
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert gc_hosts == ["oauth2.googleapis.com", "aiplatform.googleapis.com"]
    assert "google_cloud" in decision_client.session_excluded_providers()
    assert decision_client.last_decision_outcomes() == {"google_cloud": "auth_failed"}

    gc_hosts.clear()
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert gc_hosts == []

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "auth-proj-5678")
    assert "google_cloud" not in decision_client.session_excluded_providers()
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda url, **_kw: (
            _resp({"access_token": "tok-good", "expires_in": 3600})
            if urllib.parse.urlsplit(url).hostname == "oauth2.googleapis.com"
            else _resp({"answers": {"q1": 0.92}})
        ),
    )
    res_gc_ok = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res_gc_ok is not None and res_gc_ok[1] == "google_cloud"
    assert vnext_essay_health()["decision_reranker"]["last_outcomes"] == {"google_cloud": "ok"}

    decision_client.clear_decision_token_cache()
    oauth_hosts: list[str] = []

    def oauth_401_transport(url: str, **_kw: Any) -> safe_url.Response:
        oauth_hosts.append(urllib.parse.urlsplit(url).hostname or "")
        return _resp({"error": "invalid_client"}, status=401)

    monkeypatch.setattr(safe_url, "open_url", oauth_401_transport)
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert oauth_hosts == ["oauth2.googleapis.com"]
    assert decision_client.last_decision_outcomes() == {"google_cloud": "oauth_failed"}
    assert "google_cloud" in decision_client.session_excluded_providers()

    oauth_hosts.clear()
    assert decision_client.evaluate_decisions("paper text", q) is None
    assert oauth_hosts == []

    _write_adc(
        gcloud_dir,
        {
            "type": "authorized_user",
            "client_id": "cid-auth",
            "client_secret": "csec-auth",
            "refresh_token": "rtok-good-2",
        },
    )
    assert "google_cloud" not in decision_client.session_excluded_providers()
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda url, **_kw: (
            _resp({"access_token": "tok-good-2", "expires_in": 3600})
            if urllib.parse.urlsplit(url).hostname == "oauth2.googleapis.com"
            else _resp({"answers": {"q1": 0.94}})
        ),
    )
    res_oauth_recovered = decision_client.evaluate_decisions_with_meta("paper text", q)
    assert res_oauth_recovered is not None and res_oauth_recovered[1] == "google_cloud"
    assert vnext_essay_health()["decision_reranker"]["last_outcomes"] == {"google_cloud": "ok"}


def test_safe_url_gave_up_propagates_529_retry_after_to_decision_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.decisions.adapter import EssayWriterTransport

    def fake_529_open(_url: str, **_kwargs: Any) -> safe_url.Response:
        raise safe_url.GaveUp(
            safe_url.SERVER_COPY,
            status=529,
            headers={"Retry-After": "1.5"},
        )

    monkeypatch.setattr(safe_url, "open_url", fake_529_open)
    tr = EssayWriterTransport()
    with pytest.raises(decision_client.TransportError) as exc_info:
        tr.send(
            decision_client.TransportRequest(
                url="https://api.typesafe.ai/v1/systemone",
                body=b"{}",
                allowed_hosts=frozenset({"api.typesafe.ai"}),
            )
        )
    assert exc_info.value.status == 529
    assert exc_info.value.headers.get("Retry-After") == "1.5"

    _enable_live_rerank(monkeypatch)
    monkeypatch.setenv("TYPESAFE_API_KEY", "ts-overload-key-123456")
    monkeypatch.setenv("ESSAY_WRITER_DECISION_PROVIDER", "typesafe")
    outcomes: list[str] = []
    res = decision_client.evaluate_decisions_with_meta(
        "paper text",
        [decision_client.DecisionQuestion("q1", "noul", "Relevant?")],
        outcomes_out=outcomes,
    )
    assert res is None
    assert outcomes == ["overloaded"]
    assert decision_client.last_decision_outcomes() == {"typesafe": "overloaded"}
    assert "typesafe" not in decision_client.session_excluded_providers()


def test_essay_writer_transport_sends_bodyless_get(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.decisions.adapter import EssayWriterTransport

    seen: list[dict[str, Any]] = []

    def fake_open_url(url: str, **kwargs: Any) -> safe_url.Response:
        seen.append({"url": url, **kwargs})
        return _resp({"data": []})

    monkeypatch.setattr(safe_url, "open_url", fake_open_url)
    tr = EssayWriterTransport()
    tr.send(
        decision_client.TransportRequest(
            url="https://openrouter.ai/api/v1/models?endpoints=/api/v1/decisions",
            method="GET",
            headers={"Accept": "application/json"},
            body=b"",
            allowed_hosts=frozenset({"openrouter.ai"}),
        )
    )
    assert len(seen) == 1
    assert seen[0]["method"] == "GET"
    assert seen[0]["data"] is None
    assert seen[0]["allow_redirects"] is False
    assert seen[0]["allowed_hosts"] == frozenset({"openrouter.ai"})
