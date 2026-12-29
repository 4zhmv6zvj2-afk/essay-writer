"""Tests for lazy MCP camp-cite-cli auto-fetch, concurrency, and structured refusals."""

from __future__ import annotations

import concurrent.futures
import hashlib
import os
import threading
import time
import urllib.error
from pathlib import Path
from typing import Any

import pytest
from helpers import setup_workspace

from camp_cite.styles.harvard_ctr import _lean_locator as locator
from essay_writer.install import camp_cite_bin
from essay_writer.mcp import camp_cite_errors
from essay_writer.mcp.camp_cite_autofetch import reset_autofetch_state
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.mcp.tool_camp_cite import handle_camp_cite
from essay_writer.mcp.tool_compile import handle_compile
from essay_writer.mcp.tool_draft import handle_draft
from essay_writer.mcp.tool_intake import handle_intake
from essay_writer.mcp.tool_project import handle_project
from essay_writer.mcp.tool_research import handle_research
from essay_writer.mcp.tool_review import handle_review
from essay_writer.mcp.tool_ui_draft import handle_ui_draft_save_section
from essay_writer.mcp.tool_ui_sources import handle_ui_sources_state
from essay_writer.store.sequence_db import SequenceStore
from essay_writer.workspace.paths import work_dir

_SAMPLE_BOOK: dict[str, Any] = {
    "source_type": "book",
    "authors": ["Smith, Jane"],
    "year": "2024",
    "title": "Urban Mobility",
    "publisher": "Oxford University Press",
}

_SAMPLE_ARTICLE: dict[str, Any] = {
    "source_type": "journal_article",
    "authors": ["Smith, Jane"],
    "year": "2024",
    "title": "Urban corridors",
    "container_title": "Transport Studies",
    "volume": "12",
    "issue": "3",
    "pages": "10-20",
}


class _FakeBytesResponse:
    status = 200

    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self._offset = 0

    def __enter__(self) -> _FakeBytesResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunk = self._payload[self._offset :]
            self._offset = len(self._payload)
            return chunk
        chunk = self._payload[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


def _real_binary_bytes() -> bytes:
    raw = os.environ.get("CAMP_CITE_CLI_PATH", "").strip()
    if raw and Path(raw).is_file():
        return Path(raw).read_bytes()
    located = locator.locate_camp_cite_cli()
    return located.read_bytes()


def _prepare_clean_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    allow_auto_download: bool = True,
) -> Path:
    setup_workspace(tmp_path, monkeypatch)
    cache_dir = tmp_path / "clean-camp-cite-cache"
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(cache_dir))
    if allow_auto_download:
        monkeypatch.delenv("CAMP_CITE_NO_AUTO_DOWNLOAD", raising=False)
        monkeypatch.delenv("ESSAY_WRITER_RESOLVERS", raising=False)
    else:
        monkeypatch.setenv("CAMP_CITE_NO_AUTO_DOWNLOAD", "1")
    locator.clear_verified_hash_cache()
    reset_autofetch_state()
    return cache_dir


def _seed_reviewed_essay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    referencing_style: str = "harvard_ctr",
) -> str:
    setup_workspace(tmp_path, monkeypatch)
    created = handle_project({"action": "create", "module": "MOD2020"})
    assert not created.is_error and created.structured_content is not None
    essay_id = str(created.structured_content["essay_id"])

    quote = "Rail investment cuts commuter delays by twelve percent."
    sources_dir = work_dir(essay_id) / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2024.txt").write_text(
        f"Smith, J. (2024) Urban Corridors.\n{quote}\n"
        "Higher frequency transit expands daily access across outer districts.\n",
        encoding="utf-8",
    )

    assert not handle_intake(
        {
            "action": "save_contract",
            "essay_id": essay_id,
            "question": "How does transit investment shape urban mobility?",
            "genre": "essay",
            "min_words": 15,
            "max_words": 400,
            "target_words": 80,
            "gather_floor": 1,
            "referencing_style": referencing_style,
            "required_headings": ["Introduction"],
            "rubric_criteria": [
                {
                    "criterion": "Analysis",
                    "weight_percent": 100.0,
                    "top_band_description": "Clear, evidence-backed analysis.",
                }
            ],
        }
    ).is_error
    assert not handle_research(
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Corridors",
                    "authors": ["Smith, J."],
                    "year": "2024",
                    "locator": "sources/smith-2024.txt",
                    "quotes": [quote],
                }
            ],
        }
    ).is_error
    assert not handle_research(
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": "Transit investment improves urban mobility and access.",
            "nodes": [
                {
                    "claim_id": "c1",
                    "section_id": "sec-1",
                    "claim_text": "Rail investment reduces peak commuter delays.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [{"source_id": "S1"}],
                }
            ],
        }
    ).is_error
    assert not handle_research({"action": "approve_plan", "essay_id": essay_id}).is_error
    assert not handle_draft({"action": "writing_sheet_skip", "essay_id": essay_id}).is_error
    assert not handle_draft(
        {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": "Urban Mobility",
            "body_markdown": (
                f'As Smith reports, "{quote}" [@S1]. '
                "Rail investment cuts commuter delays and widens urban job access across outer districts [@S1]."
            ),
        }
    ).is_error
    inspected = handle_review({"action": "inspect", "essay_id": essay_id})
    assert not inspected.is_error and inspected.structured_content is not None
    assert not handle_review(
        {
            "action": "record_verdict",
            "essay_id": essay_id,
            "ir_sha256": str(inspected.structured_content["data"]["ir_sha256"]),
            "passed": True,
            "examiner_summary": "Draft uses verified sources clearly against the rubric.",
            "rubric_rows": [
                {
                    "criterion": "Analysis",
                    "feedback": "Clear, evidence-backed analysis.",
                }
            ],
        }
    ).is_error
    assert not handle_compile({"action": "approve_draft", "essay_id": essay_id}).is_error
    return essay_id


def test_conftest_disables_auto_download_by_default() -> None:
    assert os.environ.get("CAMP_CITE_NO_AUTO_DOWNLOAD") == "1"


def test_camp_cite_generate_autofetches_verified_binary_in_clean_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary_bytes = _real_binary_bytes()
    cache_dir = _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    fetch_urls: list[str] = []

    def _fake_opener(url: str, max_bytes: int, timeout: float) -> _FakeBytesResponse:
        del max_bytes, timeout
        fetch_urls.append(url)
        return _FakeBytesResponse(binary_bytes)

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _fake_opener)

    first = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert first.is_error is False, first
    assert first.structured_content is not None
    assert first.structured_content["ok"] is True
    assert "Smith, J. (2024)" in first.structured_content["data"]["entries"][0]["text"]
    assert len(fetch_urls) == 1
    assert any(cache_dir.rglob("camp-cite-cli-*"))

    second = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "apa7", "sources": [_SAMPLE_ARTICLE]},
    )
    assert second.is_error is False, second
    assert second.structured_content is not None
    assert second.structured_content["ok"] is True
    assert len(fetch_urls) == 1

    third = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_au", "sources": [_SAMPLE_BOOK]},
    )
    assert third.is_error is False, third
    assert third.structured_content is not None
    assert third.structured_content["ok"] is True
    assert len(fetch_urls) == 1


def test_camp_cite_generate_offline_returns_structured_refusal_not_unexpected_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)

    def _offline_opener(url: str, max_bytes: int, timeout: float) -> Any:
        del url, max_bytes, timeout
        raise urllib.error.URLError("offline: network unreachable")

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _offline_opener)

    res = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert res.is_error is True
    assert res.structured_content is not None
    sc = res.structured_content
    assert sc["ok"] is False
    assert sc["error_code"] == "camp-cite-cli-unavailable"
    assert "something unexpected happened" not in sc["summary"].lower()
    assert "download" in sc["summary"].lower() or "offline" in sc["summary"].lower()
    assert "CAMP_CITE_CLI_PATH" in (sc["next_step"] or "")
    assert sc["data"]["reason"] == "download_failed"
    assert sc["data"]["auto_download_attempted"] is True


@pytest.mark.parametrize(
    ("sys_platform", "machine", "expected_fragment"),
    [
        ("darwin", "x86_64", "Intel Mac"),
        ("linux", "aarch64", "linux/aarch64"),
    ],
)
def test_camp_cite_unsupported_platform_refuses_without_download(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sys_platform: str,
    machine: str,
    expected_fragment: str,
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    monkeypatch.setattr(locator.sys, "platform", sys_platform)
    monkeypatch.setattr("platform.machine", lambda: machine)

    downloads: list[int] = []

    def _forbid_download(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        downloads.append(1)
        raise AssertionError("auto-download must not run on unsupported platforms")

    monkeypatch.setattr(camp_cite_bin, "ensure_camp_cite_cli", _forbid_download)

    res = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert downloads == []
    assert res.is_error is True
    assert res.structured_content is not None
    sc = res.structured_content
    assert sc["error_code"] == "camp-cite-cli-unavailable"
    assert "something unexpected happened" not in sc["summary"].lower()
    assert expected_fragment in sc["summary"]
    assert "CAMP_CITE_CLI_PATH" in (sc["next_step"] or "")
    assert sc["data"]["reason"] == "unsupported_platform"
    assert sc["data"]["auto_download_attempted"] is False


def test_explicit_camp_cite_cli_path_missing_tampered_or_symlink_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    downloads: list[int] = []

    def _forbid_download(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        downloads.append(1)
        raise AssertionError("explicit CAMP_CITE_CLI_PATH must fail closed without auto-download")

    monkeypatch.setattr(camp_cite_bin, "ensure_camp_cite_cli", _forbid_download)

    missing_path = tmp_path / "does-not-exist" / "camp-cite-cli"
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(missing_path))
    res_missing = handle_camp_cite(
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]}
    )
    assert downloads == []
    assert res_missing.is_error is True and res_missing.structured_content is not None
    assert res_missing.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert "CAMP_CITE_CLI_PATH" in res_missing.structured_content["summary"]
    assert "CAMP_CITE_CLI_PATH" in (res_missing.structured_content["next_step"] or "")
    assert res_missing.structured_content["data"]["auto_download_attempted"] is False

    tampered = tmp_path / "tampered-camp-cite-cli"
    tampered.write_bytes(b"tampered-binary-bytes")
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(tampered))
    locator.clear_verified_hash_cache()
    res_tampered = handle_camp_cite(
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]}
    )
    assert downloads == []
    assert res_tampered.is_error is True and res_tampered.structured_content is not None
    assert res_tampered.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert "SHA-256" in res_tampered.structured_content["summary"]
    assert res_tampered.structured_content["data"]["reason"] == "hash_mismatch"

    target_real = tmp_path / "real-target"
    target_real.write_bytes(b"placeholder")
    link_bin = tmp_path / "link-camp-cite-cli"
    link_bin.symlink_to(target_real)
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(link_bin))
    locator.clear_verified_hash_cache()
    res_symlink = handle_camp_cite(
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]}
    )
    assert downloads == []
    assert res_symlink.is_error is True and res_symlink.structured_content is not None
    assert res_symlink.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert res_symlink.structured_content["data"]["reason"] == "symlink_refused"


@pytest.mark.parametrize("flag_value", ["1", "true", "yes", "on", "ON", "True"])
def test_camp_cite_no_auto_download_env_skips_download_and_refuses_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag_value: str
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    monkeypatch.setenv("CAMP_CITE_NO_AUTO_DOWNLOAD", flag_value)
    downloads: list[int] = []

    def _forbid_download(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        downloads.append(1)
        raise AssertionError("CAMP_CITE_NO_AUTO_DOWNLOAD must skip auto-download")

    monkeypatch.setattr(camp_cite_bin, "ensure_camp_cite_cli", _forbid_download)

    res = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert downloads == []
    assert res.is_error is True and res.structured_content is not None
    sc = res.structured_content
    assert sc["error_code"] == "camp-cite-cli-unavailable"
    assert "CAMP_CITE_NO_AUTO_DOWNLOAD" in sc["summary"]
    assert "CAMP_CITE_NO_AUTO_DOWNLOAD" in (sc["next_step"] or "")
    assert sc["data"]["reason"] == "auto_download_disabled"
    assert sc["data"]["auto_download_attempted"] is False


def test_autofetch_hash_mismatch_and_symlink_cache_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    monkeypatch.setattr(
        camp_cite_bin,
        "_default_opener",
        lambda _u, _m, _t: _FakeBytesResponse(b"corrupted-not-matching-pinned-sha256"),
    )

    res_hash = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert res_hash.is_error is True and res_hash.structured_content is not None
    assert res_hash.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert res_hash.structured_content["data"]["reason"] == "hash_mismatch"
    assert "SHA-256" in res_hash.structured_content["summary"]
    assert not any(cache_dir.rglob("camp-cite-cli-*"))

    real_cache = tmp_path / "real-cache"
    real_cache.mkdir()
    symlink_cache = tmp_path / "symlink-cache"
    symlink_cache.symlink_to(real_cache, target_is_directory=True)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(symlink_cache))
    locator.clear_verified_hash_cache()

    res_sym = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert res_sym.is_error is True and res_sym.structured_content is not None
    assert res_sym.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert res_sym.structured_content["data"]["reason"] == "symlink_refused"


def test_concurrent_mcp_calls_coordinate_single_autofetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary_bytes = _real_binary_bytes()
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)

    fetch_count = 0
    fetch_lock = threading.Lock()
    start_barrier = threading.Barrier(4)

    def _slow_opener(url: str, max_bytes: int, timeout: float) -> _FakeBytesResponse:
        del url, max_bytes, timeout
        nonlocal fetch_count
        with fetch_lock:
            fetch_count += 1
        time.sleep(0.05)
        return _FakeBytesResponse(binary_bytes)

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _slow_opener)

    def _worker() -> Any:
        start_barrier.wait(timeout=5.0)
        return dispatch_writer_tool(
            "camp_cite",
            {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = [fut.result(timeout=30.0) for fut in [pool.submit(_worker) for _ in range(4)]]

    assert all(not r.is_error for r in results)
    assert fetch_count == 1
    expected_sha = hashlib.sha256(binary_bytes).hexdigest()
    assert locator.describe_lean_kernel_status()["expected_sha256"] == expected_sha


def test_sibling_mcp_tools_autofetch_and_refuse_consistently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary_bytes = _real_binary_bytes()
    essay_id = _seed_reviewed_essay(tmp_path, monkeypatch)

    cache_dir = tmp_path / "sibling-cache"
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(cache_dir))
    monkeypatch.delenv("CAMP_CITE_NO_AUTO_DOWNLOAD", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_RESOLVERS", raising=False)
    locator.clear_verified_hash_cache()
    reset_autofetch_state()

    def _offline_opener(url: str, max_bytes: int, timeout: float) -> Any:
        del url, max_bytes, timeout
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _offline_opener)

    offline_calls = [
        (
            "camp_cite:convert",
            dispatch_writer_tool(
                "camp_cite",
                {
                    "action": "convert",
                    "source_style": "harvard_ctr",
                    "target_style": "apa7",
                    "body": "Transit matters (Smith, 2024).",
                    "references": "Smith, J. (2024) Urban Mobility. Oxford University Press.",
                },
            ),
        ),
        (
            "essay_compile:preview",
            dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": essay_id}),
        ),
        (
            "essay_compile:compile",
            dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": essay_id}),
        ),
        (
            "essay_draft:gates",
            dispatch_writer_tool("essay_draft", {"action": "gates", "essay_id": essay_id}),
        ),
        (
            "essay_review:inspect",
            dispatch_reviewer_tool("essay_review", {"action": "inspect", "essay_id": essay_id}),
        ),
        (
            "essay_ui_sources_state",
            handle_ui_sources_state({"essay_id": essay_id}),
        ),
    ]
    for label, res in offline_calls:
        assert res.is_error is True, f"{label} should refuse when offline"
        assert res.structured_content is not None, label
        assert res.structured_content["error_code"] == "camp-cite-cli-unavailable", (
            label,
            res.structured_content,
        )
        assert "something unexpected happened" not in res.structured_content["summary"].lower()

    manuscript = SequenceStore(essay_id, read_only=True).load_latest_manuscript()
    assert manuscript is not None
    ui_save_offline = handle_ui_draft_save_section(
        {
            "essay_id": essay_id,
            "section_id": "sec-1",
            "expected_ir_sha256": manuscript.ir_sha256,
            "markdown": (
                'As Smith reports, "Rail investment cuts commuter delays by twelve percent." [@S1].'
            ),
        }
    )
    assert ui_save_offline.is_error is True and ui_save_offline.structured_content is not None
    assert ui_save_offline.structured_content["error_code"] == "camp-cite-cli-unavailable"

    fetches: list[str] = []

    def _online_opener(url: str, max_bytes: int, timeout: float) -> _FakeBytesResponse:
        del max_bytes, timeout
        fetches.append(url)
        return _FakeBytesResponse(binary_bytes)

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _online_opener)
    reset_autofetch_state()

    compiled = dispatch_writer_tool("essay_compile", {"action": "compile", "essay_id": essay_id})
    assert compiled.is_error is False, compiled
    assert compiled.structured_content is not None
    assert compiled.structured_content["ok"] is True
    assert len(fetches) == 1


def test_compile_unwraps_chained_lean_unavailable_from_word_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.compiler import CompileError

    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=False)

    def _failing_compile(*_args: Any, **_kwargs: Any) -> Any:
        try:
            raise locator.LeanKernelUnavailableError(
                "camp-cite-cli missing during word render",
                code="missing_binary",
            )
        except locator.LeanKernelUnavailableError as exc:
            raise CompileError("word-render-failed", f"Failed to compile: {exc}") from exc

    res = handle_compile(
        {"action": "compile", "essay_id": "MOD2020-1"},
        compile_deliverables_fn=_failing_compile,
    )
    assert res.is_error is True and res.structured_content is not None
    assert res.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert res.structured_content["data"]["reason"] == "auto_download_disabled"


def test_staged_commit_section_autofetches_without_losing_pending_tx_or_duplicating_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary_bytes = _real_binary_bytes()
    setup_workspace(tmp_path, monkeypatch)
    created = handle_project({"action": "create", "module": "MOD2021"})
    assert not created.is_error and created.structured_content is not None
    essay_id = str(created.structured_content["essay_id"])

    quote = "Rail investment cuts commuter delays by twelve percent."
    sources_dir = work_dir(essay_id) / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    (sources_dir / "smith-2024.txt").write_text(
        f"Smith, J. (2024) Urban Corridors.\n{quote}\n",
        encoding="utf-8",
    )
    assert not handle_intake(
        {
            "action": "save_contract",
            "essay_id": essay_id,
            "question": "How does transit investment shape urban mobility?",
            "genre": "essay",
            "min_words": 10,
            "max_words": 400,
            "target_words": 60,
            "gather_floor": 1,
            "required_headings": ["Introduction"],
        }
    ).is_error
    assert not handle_research(
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [
                {
                    "source_id": "S1",
                    "title": "Urban Corridors",
                    "authors": ["Smith, J."],
                    "year": "2024",
                    "locator": "sources/smith-2024.txt",
                    "quotes": [quote],
                }
            ],
        }
    ).is_error
    assert not handle_research(
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": "Transit investment improves urban mobility.",
            "nodes": [
                {
                    "claim_id": "c1",
                    "section_id": "sec-1",
                    "claim_text": "Rail investment reduces delays.",
                    "rhetorical_move": "argument",
                    "evidence_refs": [{"source_id": "S1"}],
                }
            ],
        }
    ).is_error
    assert not handle_research({"action": "approve_plan", "essay_id": essay_id}).is_error
    assert not handle_draft({"action": "writing_sheet_skip", "essay_id": essay_id}).is_error

    staged = handle_draft(
        {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": "Urban Mobility",
            "body_markdown": f'As Smith reports, "{quote}" [@S1].',
            "stage_preview": True,
        }
    )
    assert not staged.is_error and staged.structured_content is not None
    tx_id = str(staged.structured_content["data"]["tx_id"])

    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(tmp_path / "staged-cache"))
    monkeypatch.delenv("CAMP_CITE_NO_AUTO_DOWNLOAD", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_RESOLVERS", raising=False)
    locator.clear_verified_hash_cache()
    reset_autofetch_state()

    def _offline_opener(url: str, max_bytes: int, timeout: float) -> Any:
        del url, max_bytes, timeout
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _offline_opener)
    refused = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": essay_id, "tx_id": tx_id},
    )
    assert refused.is_error is True and refused.structured_content is not None
    assert refused.structured_content["error_code"] == "camp-cite-cli-unavailable"

    fetches: list[str] = []
    monkeypatch.setattr(
        camp_cite_bin,
        "_default_opener",
        lambda u, _m, _t: fetches.append(u) or _FakeBytesResponse(binary_bytes),
    )
    reset_autofetch_state()

    confirmed = dispatch_writer_tool(
        "essay_draft",
        {"action": "confirm_action", "essay_id": essay_id, "tx_id": tx_id},
    )
    assert confirmed.is_error is False, confirmed
    assert confirmed.structured_content is not None
    assert confirmed.structured_content["ok"] is True
    latest_ms = SequenceStore(essay_id, read_only=True).load_latest_manuscript()
    assert latest_ms is not None and latest_ms.revision == 1
    assert len(fetches) == 1


def test_styles_succeed_offline_and_harvard_au_follows_lean_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    downloads: list[int] = []

    def _forbid_download(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        downloads.append(1)
        raise AssertionError("auto-download must not run for styles or when disabled")

    with monkeypatch.context() as mp:
        mp.setattr(camp_cite_bin, "ensure_camp_cite_cli", _forbid_download)
        styles_res = dispatch_writer_tool("camp_cite", {"action": "styles"})
        assert styles_res.is_error is False
        assert downloads == []

        mp.setenv("CAMP_CITE_NO_AUTO_DOWNLOAD", "1")
        au_disabled = dispatch_writer_tool(
            "camp_cite",
            {"action": "generate", "style_id": "harvard_au", "sources": [_SAMPLE_BOOK]},
        )
        assert downloads == []
        assert au_disabled.is_error is True and au_disabled.structured_content is not None
        sc_disabled = au_disabled.structured_content
        assert sc_disabled["error_code"] == "camp-cite-cli-unavailable"
        assert "something unexpected happened" not in sc_disabled["summary"].lower()
        assert sc_disabled["data"]["reason"] == "auto_download_disabled"
        assert sc_disabled["data"]["auto_download_attempted"] is False

    reset_autofetch_state()

    def _offline_opener(url: str, max_bytes: int, timeout: float) -> Any:
        del url, max_bytes, timeout
        raise urllib.error.URLError("offline: network unreachable")

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _offline_opener)
    au_offline = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_au", "sources": [_SAMPLE_BOOK]},
    )
    assert au_offline.is_error is True and au_offline.structured_content is not None
    sc_offline = au_offline.structured_content
    assert sc_offline["error_code"] == "camp-cite-cli-unavailable"
    assert "something unexpected happened" not in sc_offline["summary"].lower()
    assert sc_offline["data"]["reason"] == "download_failed"
    assert sc_offline["data"]["auto_download_attempted"] is True


def test_resolvers_off_blocks_auto_download_and_refuses_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    downloads: list[int] = []

    def _forbid_download(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        downloads.append(1)
        raise AssertionError("ESSAY_WRITER_RESOLVERS=off must block camp-cite-cli auto-download")

    monkeypatch.setattr(camp_cite_bin, "ensure_camp_cite_cli", _forbid_download)

    res = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert downloads == []
    assert res.is_error is True and res.structured_content is not None
    sc = res.structured_content
    assert sc["error_code"] == "camp-cite-cli-unavailable"
    assert "ESSAY_WRITER_RESOLVERS=off" in sc["summary"]
    assert sc["data"]["reason"] == "auto_download_disabled"
    assert sc["data"]["auto_download_attempted"] is False


def test_failed_autofetch_is_memoized_per_process_until_reset_or_binary_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary_bytes = _real_binary_bytes()
    cache_dir = _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    attempts = 0

    def _offline_opener(url: str, max_bytes: int, timeout: float) -> Any:
        del url, max_bytes, timeout
        nonlocal attempts
        attempts += 1
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _offline_opener)

    for _ in range(3):
        res = dispatch_writer_tool(
            "camp_cite",
            {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
        )
        assert res.is_error is True and res.structured_content is not None
        assert res.structured_content["error_code"] == "camp-cite-cli-unavailable"
        assert res.structured_content["data"]["reason"] == "download_failed"

    assert attempts == 1

    reset_autofetch_state()
    res_after_reset = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert res_after_reset.is_error is True
    assert attempts == 2

    manifest = locator.load_lean_manifest()
    platform_key = locator.detect_platform()
    assert platform_key is not None
    target = locator.expected_binary_path(
        manifest, platform_key=platform_key, env={"CAMP_CITE_CACHE_DIR": str(cache_dir)}
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(binary_bytes)
    target.chmod(0o755)
    locator.clear_verified_hash_cache()

    recovered = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert recovered.is_error is False, recovered
    assert attempts == 2


def _patch_warning_platform(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sys_platform: str,
    machine: str,
) -> None:
    """Override platform detection only for MCP warning checks, keeping sys.platform intact."""
    monkeypatch.setattr(
        camp_cite_errors,
        "detect_platform",
        lambda: locator.detect_platform(sys_platform=sys_platform, machine=machine),
    )
    monkeypatch.setattr(
        camp_cite_errors,
        "unsupported_platform_message",
        lambda: locator.unsupported_platform_message(sys_platform=sys_platform, machine=machine),
    )


def test_unsupported_platform_surfaces_early_warning_in_styles_and_intake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    _patch_warning_platform(monkeypatch, sys_platform="darwin", machine="x86_64")

    styles_res = dispatch_writer_tool("camp_cite", {"action": "styles"})
    assert styles_res.is_error is False and styles_res.structured_content is not None
    assert "Intel Mac" in styles_res.structured_content["summary"]
    assert "Intel Mac" in styles_res.structured_content["data"]["platform_warning"]

    created = handle_project({"action": "create", "module": "MOD2025"})
    assert not created.is_error and created.structured_content is not None
    essay_id = str(created.structured_content["essay_id"])

    for style_id in ("harvard_ctr", "harvard_au", "apa7"):
        saved = handle_intake(
            {
                "action": "save_contract",
                "essay_id": essay_id,
                "question": "How does transit shape urban mobility?",
                "genre": "essay",
                "min_words": 500,
                "max_words": 1500,
                "target_words": 1000,
                "referencing_style": style_id,
            }
        )
        assert saved.is_error is False and saved.structured_content is not None, style_id
        assert "Intel Mac" in saved.structured_content["summary"], style_id
        assert "Intel Mac" in saved.structured_content["data"]["platform_warning"], style_id


def test_supported_platform_omits_early_warning_in_styles_and_intake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    _patch_warning_platform(monkeypatch, sys_platform="darwin", machine="arm64")

    styles_res = dispatch_writer_tool("camp_cite", {"action": "styles"})
    assert styles_res.is_error is False and styles_res.structured_content is not None
    assert "platform_warning" not in styles_res.structured_content["data"]
    assert "Note:" not in styles_res.structured_content["summary"]

    created = handle_project({"action": "create", "module": "MOD2026"})
    assert not created.is_error and created.structured_content is not None
    essay_id = str(created.structured_content["essay_id"])

    for style_id in ("harvard_ctr", "harvard_au", "apa7"):
        saved = handle_intake(
            {
                "action": "save_contract",
                "essay_id": essay_id,
                "question": "How does transit shape urban mobility?",
                "genre": "essay",
                "min_words": 500,
                "max_words": 1500,
                "target_words": 1000,
                "referencing_style": style_id,
            }
        )
        assert saved.is_error is False and saved.structured_content is not None, style_id
        assert "platform_warning" not in saved.structured_content["data"], style_id
        assert "Note:" not in saved.structured_content["summary"], style_id


@pytest.mark.parametrize(
    ("sys_platform", "machine"),
    [
        ("darwin", "x86_64"),
        ("linux", "aarch64"),
    ],
)
def test_unsupported_platform_local_override_requires_allow_unpinned_and_enforces_security(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sys_platform: str,
    machine: str,
) -> None:
    binary_bytes = _real_binary_bytes()
    _prepare_clean_home(tmp_path, monkeypatch, allow_auto_download=True)
    monkeypatch.setattr(locator.sys, "platform", sys_platform)
    monkeypatch.setattr("platform.machine", lambda: machine)

    local_bin = tmp_path / "local-camp-cite-cli"
    local_bin.write_bytes(binary_bytes)
    local_bin.chmod(0o755)
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(local_bin))
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)
    locator.clear_verified_hash_cache()

    styles_without_flag = dispatch_writer_tool("camp_cite", {"action": "styles"})
    assert styles_without_flag.is_error is False and styles_without_flag.structured_content
    assert "platform_warning" in styles_without_flag.structured_content["data"]

    refused_without_flag = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert refused_without_flag.is_error is True and refused_without_flag.structured_content
    assert refused_without_flag.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert refused_without_flag.structured_content["data"]["reason"] == "unsupported_platform"

    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")
    locator.clear_verified_hash_cache()

    styles_with_flag = dispatch_writer_tool("camp_cite", {"action": "styles"})
    assert styles_with_flag.is_error is False and styles_with_flag.structured_content
    assert "platform_warning" not in styles_with_flag.structured_content["data"]

    status_with_flag = locator.describe_lean_kernel_status()
    assert status_with_flag["reason"] == "unpinned_override"
    assert status_with_flag["source"] == "env"
    assert status_with_flag["resolved_path"] == str(local_bin.resolve())

    ok_with_flag = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert ok_with_flag.is_error is False and ok_with_flag.structured_content
    assert "Smith, J. (2024)" in ok_with_flag.structured_content["data"]["entries"][0]["text"]

    link_bin = tmp_path / "symlink-local-cli"
    link_bin.symlink_to(local_bin)
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(link_bin))
    locator.clear_verified_hash_cache()
    refused_link = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "harvard_ctr", "sources": [_SAMPLE_BOOK]},
    )
    assert refused_link.is_error is True and refused_link.structured_content
    assert refused_link.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert refused_link.structured_content["data"]["reason"] == "symlink_refused"


@pytest.mark.parametrize("referencing_style", ["harvard_ctr", "harvard_au", "apa7"])
def test_acknowledge_word_count_preflights_without_mutating_when_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    referencing_style: str,
) -> None:
    essay_id = _seed_reviewed_essay(tmp_path, monkeypatch, referencing_style=referencing_style)
    store = SequenceStore(essay_id, read_only=True)
    manuscript = store.load_latest_manuscript()
    assert manuscript is not None
    assert store.is_word_count_acknowledged(manuscript.ir_sha256) is False

    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(tmp_path / "wc-offline-cache"))
    monkeypatch.delenv("CAMP_CITE_NO_AUTO_DOWNLOAD", raising=False)
    monkeypatch.delenv("ESSAY_WRITER_RESOLVERS", raising=False)
    locator.clear_verified_hash_cache()
    reset_autofetch_state()

    def _offline_opener(url: str, max_bytes: int, timeout: float) -> Any:
        del url, max_bytes, timeout
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(camp_cite_bin, "_default_opener", _offline_opener)

    res = dispatch_writer_tool(
        "essay_draft",
        {"action": "acknowledge_word_count", "essay_id": essay_id},
    )
    assert res.is_error is True and res.structured_content is not None
    assert res.structured_content["error_code"] == "camp-cite-cli-unavailable"
    assert store.is_word_count_acknowledged(manuscript.ir_sha256) is False
