"""Bounded concurrency, per-host serialization, and deterministic outputs for search and downloads."""

from __future__ import annotations

import contextvars
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
from helpers import ESSAY, card_digest_for, open_sequence, store_confirmed_question

from essay_writer.diagnostics import incident
from essay_writer.research import downloads, safe_url, search
from essay_writer.research.downloads import run_downloads
from essay_writer.research.search import LookupRefused, essay_dig
from essay_writer.workspace.paths import bind_workspace_root, bound_workspace_root, work_dir

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
HTML = b"<!DOCTYPE html><html><body><p>Abstract only</p></body></html>"
T0 = datetime(2026, 10, 13, 4, 0, tzinfo=UTC)


def _work(title: str, year: int, author: str, doi: str) -> dict[str, Any]:
    return {
        "title": title,
        "publication_year": year,
        "doi": f"https://doi.org/{doi}",
        "authorships": [{"author": {"display_name": author}}],
    }


def _paper(title: str, year: int, author: str, doi: str) -> dict[str, Any]:
    return {
        "title": title,
        "publish_year": year,
        "doi": doi,
        "authors": [author],
    }


class _ActivityTracker:
    """Thread-safe active-request tracker for global and per-host concurrency."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.host_active: dict[str, int] = {}
        self.host_max_active: dict[str, int] = {}
        self.host_calls: dict[str, list[str]] = {}

    def enter(self, host: str, label: str) -> None:
        with self._lock:
            self.active += 1
            if self.active > self.max_active:
                self.max_active = self.active
            cur = self.host_active.get(host, 0) + 1
            self.host_active[host] = cur
            if cur > self.host_max_active.get(host, 0):
                self.host_max_active[host] = cur
            self.host_calls.setdefault(host, []).append(label)

    def leave(self, host: str) -> None:
        with self._lock:
            self.active -= 1
            self.host_active[host] = self.host_active.get(host, 1) - 1


def test_search_slots_and_providers_run_concurrently_while_consensus_stays_serialized(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = "How do ports shape coastal trade?"
    smaller = [
        "How do tides affect coastal berths?",
        "What limits container crane throughput?",
        "How do feeder routes connect regional hubs?",
    ]
    all_questions = [*smaller, question]

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", "test-consensus-key")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.research.search.unpaywall_email", lambda: None)

    def _make_fake(tracker: _ActivityTracker, *, enforce_overlap: bool):
        # Barrier proves OpenAlex slots and Consensus execute simultaneously.
        oa_overlap = threading.Barrier(2, timeout=2.0) if enforce_overlap else None
        slot2_done = threading.Event()

        def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
            parsed = urlparse(url)
            host = (parsed.hostname or "").casefold()
            params = parse_qs(parsed.query)
            query = params.get("search", params.get("query", [""]))[0]
            slot_idx = all_questions.index(query)
            tracker.enter(host, query)
            try:
                if enforce_overlap and host == "api.openalex.org":
                    if oa_overlap is not None and slot_idx in {0, 1}:
                        oa_overlap.wait()
                    # Force reverse completion order: slot 0 waits until slot 2 finishes.
                    if slot_idx == 0:
                        assert slot2_done.wait(timeout=2.0)
                    elif slot_idx == 2:
                        slot2_done.set()
                if host == "api.openalex.org":
                    return {
                        "results": [
                            _work(
                                f"OA Paper {slot_idx}",
                                2020 + slot_idx,
                                f"Author OA{slot_idx}",
                                f"10.1000/oa-{slot_idx}",
                            )
                        ]
                    }
                if host == "api.consensus.app":
                    return {
                        "plan": "pro",
                        "results": [
                            _paper(
                                f"CS Paper {slot_idx}",
                                2020 + slot_idx,
                                f"Author CS{slot_idx}",
                                f"10.1000/cs-{slot_idx}",
                            )
                        ],
                    }
                return {"results": []}
            finally:
                tracker.leave(host)

        return fake_get_json

    # Concurrent run
    seq_concurrent = open_sequence()
    store_confirmed_question(seq_concurrent, question)
    tracker = _ActivityTracker()
    monkeypatch.setattr(
        "essay_writer.research.search._get_json", _make_fake(tracker, enforce_overlap=True)
    )
    concurrent_preview = essay_dig(seq_concurrent, question, "preview", smallerQuestions=smaller)
    assert concurrent_preview["ok"] is True
    concurrent_save = essay_dig(
        seq_concurrent,
        question,
        "save",
        previewFingerprint=card_digest_for(seq_concurrent, "essay_search"),
    )
    assert concurrent_save["wrote"] is True

    # Bounded concurrency across OpenAlex slots + Consensus, with Consensus serialized.
    assert tracker.max_active >= 2
    assert tracker.max_active <= search.MAX_SEARCH_WORKERS
    assert tracker.host_max_active["api.openalex.org"] >= 2
    assert tracker.host_max_active["api.consensus.app"] == 1
    assert tracker.host_calls["api.consensus.app"] == all_questions

    # Serial reference run (max_workers=1) for byte-for-byte determinism proof.
    seq_serial = open_sequence()
    store_confirmed_question(seq_serial, question)
    serial_tracker = _ActivityTracker()
    monkeypatch.setattr(search, "MAX_SEARCH_WORKERS", 1)
    monkeypatch.setattr(
        "essay_writer.research.search._get_json", _make_fake(serial_tracker, enforce_overlap=False)
    )
    serial_preview = essay_dig(seq_serial, question, "preview", smallerQuestions=smaller)
    assert serial_preview["ok"] is True
    serial_save = essay_dig(
        seq_serial,
        question,
        "save",
        previewFingerprint=card_digest_for(seq_serial, "essay_search"),
    )
    assert serial_save["wrote"] is True

    concurrent_card = json.loads(
        (work_dir(seq_concurrent) / "search-results.json").read_text(encoding="utf-8")
    )
    serial_card = json.loads(
        (work_dir(seq_serial) / "search-results.json").read_text(encoding="utf-8")
    )
    for key in ("searches", "questions", "openalex", "consensus", "unpaywall", "gather"):
        assert concurrent_card[key] == serial_card[key]
    assert [hit["title"] for hit in concurrent_card["openalex"]["hits"]] == [
        "OA Paper 0",
        "OA Paper 1",
        "OA Paper 2",
        "OA Paper 3",
    ]
    assert [hit["title"] for hit in concurrent_card["consensus"]["hits"]] == [
        "CS Paper 0",
        "CS Paper 1",
        "CS Paper 2",
        "CS Paper 3",
    ]
    concurrent_md = (work_dir(seq_concurrent) / "search-results.md").read_text(encoding="utf-8")
    serial_md = (work_dir(seq_serial) / "search-results.md").read_text(encoding="utf-8")
    assert concurrent_md.replace(seq_concurrent, "SEQ") == serial_md.replace(seq_serial, "SEQ")


def test_unpaywall_batch_runs_concurrently_with_deterministic_order_and_dedup(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = "How do ports shape coastal trade?"
    smaller = ["How do tides affect coastal berths?"]
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "student@example.org")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")

    def _make_fake(tracker: _ActivityTracker, *, enforce_overlap: bool):
        overlap = threading.Barrier(2, timeout=2.0) if enforce_overlap else None
        later_done = threading.Event()

        def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
            parsed = urlparse(url)
            host = (parsed.hostname or "").casefold()
            if host == "api.openalex.org":
                query = parse_qs(parsed.query).get("search", [""])[0]
                if "tides" in query.casefold():
                    return {
                        "results": [
                            _work("U1", 2020, "Ada", "10.1000/u-1"),
                            _work("U2", 2021, "Bea", "10.1000/u-2"),
                            _work("U3", 2022, "Cara", "10.1000/u-3"),
                        ]
                    }
                return {
                    "results": [
                        _work("U2 dup", 2021, "Bea", "10.1000/u-2"),
                        _work("U4", 2023, "Dan", "10.1000/u-4"),
                        _work("U5", 2024, "Eli", "10.1000/u-5"),
                    ]
                }
            if host == "api.unpaywall.org":
                doi = unquote(parsed.path.removeprefix("/v2/"))
                tracker.enter(host, doi)
                try:
                    if enforce_overlap:
                        if overlap is not None and doi in {"10.1000/u-1", "10.1000/u-2"}:
                            overlap.wait()
                        # Force u-1 to finish after u-3 completes.
                        if doi == "10.1000/u-1":
                            assert later_done.wait(timeout=2.0)
                        elif doi == "10.1000/u-3":
                            later_done.set()
                    slug = doi.rsplit("/", 1)[-1]
                    return {
                        "title": f"Title {slug}",
                        "year": 2022,
                        "best_oa_location": {
                            "url_for_pdf": f"https://repo-{slug}.example.org/{slug}.pdf"
                        },
                    }
                finally:
                    tracker.leave(host)
            return {"results": []}

        return fake_get_json

    seq = open_sequence()
    store_confirmed_question(seq, question)
    tracker = _ActivityTracker()
    monkeypatch.setattr(
        "essay_writer.research.search._get_json", _make_fake(tracker, enforce_overlap=True)
    )
    preview = essay_dig(seq, question, "preview", smallerQuestions=smaller)
    assert preview["ok"] is True

    # Unpaywall lookups executed concurrently, bounded by MAX_UNPAYWALL_WORKERS.
    assert tracker.host_max_active["api.unpaywall.org"] >= 2
    assert tracker.host_max_active["api.unpaywall.org"] <= search.MAX_UNPAYWALL_WORKERS
    # Duplicate DOI 10.1000/u-2 was looked up only once.
    assert len(tracker.host_calls["api.unpaywall.org"]) == 5

    expected_dois = [f"10.1000/u-{i}" for i in range(1, 6)]
    assert [row["doi"] for row in preview["card"]["unpaywall"]] == expected_dois
    assert [row["doi"] for row in preview["card"]["questions"][0]["unpaywall"]] == expected_dois[:3]
    assert [row["doi"] for row in preview["card"]["questions"][1]["unpaywall"]] == expected_dois[3:]

    # Compare previewFingerprint and card against serial execution on the same sequence.
    monkeypatch.setattr(search, "MAX_UNPAYWALL_WORKERS", 1)
    monkeypatch.setattr(search, "MAX_SEARCH_WORKERS", 1)
    serial_tracker = _ActivityTracker()
    monkeypatch.setattr(
        "essay_writer.research.search._get_json",
        _make_fake(serial_tracker, enforce_overlap=False),
    )
    serial_preview = essay_dig(seq, question, "preview", smallerQuestions=smaller)
    assert preview["previewFingerprint"] == serial_preview["previewFingerprint"]
    assert preview["card"] == serial_preview["card"]


def test_search_worker_errors_do_not_abort_other_sources(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    question = "How do ports shape coastal trade?"
    smaller = ["First failing slot?", "Second timeout slot?"]
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "student@example.org")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        parsed = urlparse(url)
        host = (parsed.hostname or "").casefold()
        if host == "api.openalex.org":
            query = parse_qs(parsed.query).get("search", [""])[0]
            if "First failing" in query:
                raise LookupRefused(429, "rate limited")
            if "Second timeout" in query:
                raise TimeoutError("openalex timed out")
            return {
                "results": [
                    _work("Bad Unpaywall DOI", 2021, "Ada", "10.1000/bad-up"),
                    _work("Good Unpaywall DOI", 2022, "Bea", "10.1000/good-up"),
                ]
            }
        if host == "api.unpaywall.org":
            doi = unquote(parsed.path.removeprefix("/v2/"))
            if doi == "10.1000/bad-up":
                raise TimeoutError("unpaywall timed out")
            return {"best_oa_location": {"url_for_pdf": "https://repo.example.org/good.pdf"}}
        return {"results": []}

    seq = open_sequence()
    store_confirmed_question(seq, question)
    monkeypatch.setattr("essay_writer.research.search._get_json", fake_get_json)
    preview = essay_dig(seq, question, "preview", smallerQuestions=smaller)
    assert preview["ok"] is True
    slots = preview["card"]["questions"]
    assert slots[0]["openalex"]["refused"]["status"] == 429
    assert slots[1]["openalex"]["refused"]["detail"] == "openalex timed out"
    assert [hit["title"] for hit in slots[2]["openalex"]["hits"]] == [
        "Bad Unpaywall DOI",
        "Good Unpaywall DOI",
    ]
    unpaywall = preview["card"]["unpaywall"]
    assert [row["doi"] for row in unpaywall] == ["10.1000/bad-up", "10.1000/good-up"]
    assert unpaywall[0]["refused"]["detail"] == "unpaywall timed out"
    assert unpaywall[1]["oa_url"] == "https://repo.example.org/good.pdf"


def test_multi_host_downloads_run_concurrently_and_serialize_same_host(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidates = [
        {"url": "https://alpha.example.org/p1.pdf", "doi": "10.1/same", "title": "Alpha 1"},
        {"url": "https://beta.example.org/p1.pdf", "doi": "10.1/same", "title": "Beta 1"},
        {"url": "https://gamma.example.org/p1.pdf", "doi": "10.1/g1", "title": "Gamma 1"},
        {"url": "https://alpha.example.org/p2.pdf", "doi": "10.1/a2", "title": "Alpha 2"},
        {"url": "https://beta.example.org/p2.pdf", "doi": "10.1/b2", "title": "Beta 2"},
        {"url": "https://gamma.example.org/p2.pdf", "doi": "10.1/g2", "title": "Gamma 2"},
    ]

    def _make_fetch(tracker: _ActivityTracker, *, enforce_overlap: bool):
        first_wave = threading.Barrier(3, timeout=2.0) if enforce_overlap else None
        gamma1_done = threading.Event()
        beta1_done = threading.Event()

        def fetch(url: str) -> tuple[int, str | None, bytes]:
            host = (urlparse(url).hostname or "").casefold()
            tracker.enter(host, url)
            try:
                if enforce_overlap:
                    if first_wave is not None and url.endswith("/p1.pdf"):
                        first_wave.wait()
                    # Force reverse completion order across hosts: gamma1 -> beta1 -> alpha1.
                    if url == "https://gamma.example.org/p1.pdf":
                        gamma1_done.set()
                    elif url == "https://beta.example.org/p1.pdf":
                        assert gamma1_done.wait(timeout=2.0)
                        beta1_done.set()
                    elif url == "https://alpha.example.org/p1.pdf":
                        assert beta1_done.wait(timeout=2.0)
                if url == "https://alpha.example.org/p1.pdf":
                    return 200, "application/pdf", PDF + b"% alpha-p1\n"
                if url == "https://beta.example.org/p1.pdf":
                    return 200, "application/pdf", PDF + b"% beta-p1\n"
                return 200, "application/pdf", PDF
            finally:
                tracker.leave(host)

        return fetch

    seq_concurrent = open_sequence()
    tracker = _ActivityTracker()
    concurrent = run_downloads(
        seq_concurrent,
        candidates,
        fetch=_make_fetch(tracker, enforce_overlap=True),
        now=T0,
    )
    assert concurrent["ok"] is True
    assert concurrent["stopped"] is False

    # Multi-host concurrency occurred, bounded by MAX_DOWNLOAD_WORKERS, while each host stayed <= 1.
    assert tracker.max_active == 3
    assert tracker.max_active <= downloads.MAX_DOWNLOAD_WORKERS
    assert tracker.host_max_active == {
        "alpha.example.org": 1,
        "beta.example.org": 1,
        "gamma.example.org": 1,
    }
    assert tracker.host_calls["alpha.example.org"] == [
        "https://alpha.example.org/p1.pdf",
        "https://alpha.example.org/p2.pdf",
    ]
    assert tracker.host_calls["beta.example.org"] == [
        "https://beta.example.org/p1.pdf",
        "https://beta.example.org/p2.pdf",
    ]
    assert tracker.host_calls["gamma.example.org"] == [
        "https://gamma.example.org/p1.pdf",
        "https://gamma.example.org/p2.pdf",
    ]

    expected_urls = [item["url"] for item in candidates]
    assert [item["url"] for item in concurrent["papers"]] == expected_urls
    assert concurrent["fetched"] == expected_urls
    assert concurrent["papers"][0]["path"].endswith("/10.1_same.pdf")
    assert concurrent["papers"][1]["path"].endswith("/10.1_same-2.pdf")

    concurrent_state = json.loads(
        (work_dir(seq_concurrent) / "download-run.json").read_text(encoding="utf-8")
    )
    seq_serial = open_sequence()
    for path in (workspace / "uploads" / ESSAY).glob("*.pdf"):
        path.unlink()
    monkeypatch.setattr(downloads, "MAX_DOWNLOAD_WORKERS", 1)
    serial_tracker = _ActivityTracker()
    serial = run_downloads(
        seq_serial,
        candidates,
        fetch=_make_fetch(serial_tracker, enforce_overlap=False),
        now=T0,
    )
    assert serial["ok"] is True
    serial_state = json.loads(
        (work_dir(seq_serial) / "download-run.json").read_text(encoding="utf-8")
    )
    assert concurrent_state == serial_state


def test_download_worker_errors_and_safe_url_refusals_do_not_abort_valid_pdfs(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    candidates = [
        {"url": "https://blocked.example.org/a.pdf", "doi": "10.1/blocked", "title": "Blocked"},
        {"url": "https://toolarge.example.org/b.pdf", "doi": "10.1/large", "title": "Too large"},
        {"url": "https://timeout.example.org/c.pdf", "doi": "10.1/timeout", "title": "Timed out"},
        {"url": "https://valid.example.org/d.pdf", "doi": "10.1/valid", "title": "Valid PDF"},
    ]

    def fake_open_url(url: str, **_kwargs: Any) -> safe_url.Response:
        host = urlparse(url).hostname
        if host == "blocked.example.org":
            raise safe_url.BlockedURL("the host resolves to a non-public address")
        if host == "toolarge.example.org":
            raise safe_url.TooLarge(safe_url.TOO_LARGE_COPY)
        if host == "timeout.example.org":
            raise TimeoutError("socket timed out")
        return safe_url.Response(200, {"Content-Type": "application/pdf"}, PDF)

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(downloads.safe_url, "open_url", fake_open_url)
    result = run_downloads(seq, candidates, now=T0)
    assert result["ok"] is True
    assert result["stopped"] is False
    assert [item["doi"] for item in result["papers"]] == ["10.1/valid"]
    assert [(item["doi"], item["bucket"]) for item in result["failures"]] == [
        ("10.1/blocked", "empty"),
        ("10.1/large", "empty"),
        ("10.1/timeout", "empty"),
    ]
    assert result["fetched"] == [item["url"] for item in candidates]


def test_download_budget_stop_preserved_under_concurrency(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq_budget = open_sequence()
    monkeypatch.setattr(downloads, "MAX_RUN_BYTES", 200)
    budget_candidates = [
        {"url": "https://a.example.org/1.pdf", "doi": "10.1/a"},
        {"url": "https://b.example.org/2.pdf", "doi": "10.1/b"},
        {"url": "https://c.example.org/3.pdf", "doi": "10.1/c"},
    ]
    b_done = threading.Event()

    def fetch_big(url: str) -> tuple[int, str | None, bytes]:
        host = urlparse(url).hostname
        if host == "b.example.org":
            b_done.set()
            return 404, "text/html", b"x" * 300
        if host == "a.example.org":
            assert b_done.wait(timeout=2.0)
            return 200, "application/pdf", PDF
        return 200, "application/pdf", PDF

    budget_result = run_downloads(seq_budget, budget_candidates, fetch=fetch_big, now=T0)
    assert budget_result["stopped"] is True
    assert budget_result["stop_reason"] == "budget"
    assert [item["doi"] for item in budget_result["papers"]] == ["10.1/a"]
    assert budget_result["fetched"] == [
        "https://a.example.org/1.pdf",
        "https://b.example.org/2.pdf",
    ]


def test_download_exhausted_url_does_not_abort_healthy_concurrent_candidates(
    workspace: Path,
) -> None:
    seq_retry = open_sequence()
    retry_candidates = [
        {"url": "https://retry-a.example.org/bad.pdf", "doi": "10.1/bad"},
        {"url": "https://retry-b.example.org/later.pdf", "doi": "10.1/later"},
    ]
    calls: list[str] = []

    def fetch_retry(url: str) -> tuple[int, str | None, bytes]:
        calls.append(url)
        if urlparse(url).path == "/bad.pdf":
            return 404, "text/html", HTML
        return 200, "application/pdf", PDF

    for _ in range(2):
        step = run_downloads(seq_retry, [retry_candidates[0]], fetch=fetch_retry, now=T0)
        assert step["stopped"] is False
    calls.clear()
    final = run_downloads(seq_retry, retry_candidates, fetch=fetch_retry, now=T0, retry_known=True)
    assert final["stopped"] is False
    assert final["stop_reason"] is None
    assert [item["doi"] for item in final["papers"]] == ["10.1/later"]
    assert [item["doi"] for item in final["failures"]] == ["10.1/bad"]
    assert set(calls) == {
        "https://retry-a.example.org/bad.pdf",
        "https://retry-b.example.org/later.pdf",
    }


def test_worker_threads_propagate_bound_workspace_root_and_incident_frame(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bound_root = workspace
    other_root = tmp_path / "other-root"
    other_root.mkdir()
    seq = open_sequence()
    store_confirmed_question(seq, "How do ports shape coastal trade?")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "student@example.org")

    main_tid = threading.get_ident()
    observed_roots: list[Path | None] = []
    observed_tids: list[int] = []
    lock = threading.Lock()

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        with lock:
            observed_roots.append(bound_workspace_root())
            observed_tids.append(threading.get_ident())
        incident.note("read-retry", severity="info", disposition="retry", tool="read", step="fetch")
        parsed = urlparse(url)
        if (parsed.hostname or "").casefold() == "api.openalex.org":
            query = parse_qs(parsed.query).get("search", [""])[0]
            slug = "a" if "tides" in query.casefold() else "b"
            return {"results": [_work(f"Paper {slug}", 2021, "Ada", f"10.1000/{slug}")]}
        return {"best_oa_location": {"url_for_pdf": "https://repo.example.org/a.pdf"}}

    monkeypatch.setattr("essay_writer.research.search._get_json", fake_get_json)

    # Bind workspace root to bound_root, then move ESSAY_WRITER_ROOT away to other_root.
    bind_workspace_root(bound_root)
    try:
        monkeypatch.setenv("ESSAY_WRITER_ROOT", str(other_root))
        with incident.call_frame("essay_search", {"essay_id": seq}):
            preview = essay_dig(
                seq,
                "How do ports shape coastal trade?",
                "preview",
                smallerQuestions=["How do tides affect coastal berths?"],
            )
            assert preview["ok"] is True

            download_roots: list[Path | None] = []
            download_tids: list[int] = []

            def fake_fetch(url: str) -> tuple[int, str | None, bytes]:
                with lock:
                    download_roots.append(bound_workspace_root())
                    download_tids.append(threading.get_ident())
                return 200, "application/pdf", PDF

            dl = run_downloads(
                seq,
                [
                    {"url": "https://h1.example.org/1.pdf", "doi": "10.1/1"},
                    {"url": "https://h2.example.org/2.pdf", "doi": "10.1/2"},
                ],
                fetch=fake_fetch,
                now=T0,
            )
            assert dl["ok"] is True
    finally:
        bind_workspace_root(None)

    assert observed_roots and all(root == bound_root.resolve() for root in observed_roots)
    assert any(tid != main_tid for tid in observed_tids)
    assert download_roots and all(root == bound_root.resolve() for root in download_roots)
    assert any(tid != main_tid for tid in download_tids)
    assert (bound_root / "incident.jsonl").is_file()
    assert not (other_root / "incident.jsonl").exists()
    rows = [
        json.loads(line)
        for line in (bound_root / "incident.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(row["code"] == "read-retry" and row["sequence"] == seq for row in rows)


def test_call_in_context_restores_bound_workspace_root_on_exception(tmp_path: Path) -> None:
    """downloads.call_in_context binds the requested root and restores the prior root on error."""
    prior_root = tmp_path / "prior"
    target_root = tmp_path / "target"
    prior_root.mkdir()
    target_root.mkdir()
    observed: list[Path | None] = []

    def _boom() -> None:
        observed.append(bound_workspace_root())
        raise RuntimeError("worker failed")

    bind_workspace_root(prior_root)
    try:
        with pytest.raises(RuntimeError, match="worker failed"):
            downloads.call_in_context(target_root, contextvars.copy_context(), _boom)
        assert observed == [target_root.resolve()]
        assert bound_workspace_root() == prior_root.resolve()
    finally:
        bind_workspace_root(None)
