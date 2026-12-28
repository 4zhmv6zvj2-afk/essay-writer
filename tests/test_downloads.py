"""PDF sniff, bad-download classification, and stuck download stops."""

import http.client
import inspect
import json
import re
import urllib.error
import urllib.parse
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, is_typeddict
from urllib.parse import urlsplit

import pytest
from docx import Document
from helpers import ESSAY, card_digest_for, confirm_download_words, open_sequence

from essay_writer.citations.not_in_sources import gather_sources
from essay_writer.research import downloads, safe_url
from essay_writer.research.downloads import classify_download, run_downloads
from essay_writer.research.search import essay_dig

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
HTML = (
    b"<!DOCTYPE html><html><head><title>Abstract</title></head>"
    b"<body><h1>Abstract</h1><p>Publisher abstract page.</p></body></html>"
)
HTML_URL = "https://publisher.example/html"
PDF_URL = "https://publisher.example/good.pdf"
BAD_URL = "https://publisher.example/missing"
T0 = datetime(2026, 10, 13, 4, 0, tzinfo=UTC)


def _docx_text(path: Path) -> str:
    return "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)


def _output(workspace: Path) -> Path:
    return workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"


def test_sniff_rejects_html_and_accepts_pdf_magic():
    assert classify_download(200, "text/html; charset=utf-8", HTML) == "html-abstract"
    assert classify_download(200, "application/pdf", HTML) == "html-abstract"
    assert classify_download(200, "text/html", b"\n%PDF-1.4\n" + HTML) == "html-abstract"
    assert classify_download(200, "Application/PDF", PDF) == "paper"
    assert classify_download(200, "application/pdf; charset=binary", b"\n" + PDF) == "paper"
    assert classify_download(200, None, b"\xef\xbb\xbf" + PDF) == "paper"
    assert classify_download(200, "application/pdf", b"%PDF-1.7\n\n") != "paper"
    assert classify_download(500, "application/pdf", b"%PDF-1.7\nserver error") != "paper"
    assert classify_download(404, "text/html", b"<html>subscribe to read</html>") == "404"
    assert classify_download(402, "text/html", b"") == "paywall"
    assert (
        classify_download(403, "text/html", b"<html>Please subscribe to read this article</html>")
        == "paywall"
    )
    assert (
        classify_download(200, "text/html", b"<html>subscription required for this article</html>")
        == "paywall"
    )
    assert classify_download(200, "application/pdf", b"") == "empty"
    assert classify_download(200, "application/pdf", b" \n\t") == "empty"
    assert classify_download(0, None, b"") == "empty"


def test_bad_downloads_are_classified_and_valid_pdfs_continue(workspace):
    seq = open_sequence()
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        if url == PDF_URL:
            return 200, "application/pdf", PDF
        if url == HTML_URL:
            return 200, "application/pdf", HTML
        if url == "https://publisher.example/missing-page":
            return 404, "text/html", b"<html>not found</html>"
        if url == "https://publisher.example/pay":
            return 200, "text/html", b"<html>buy this article to continue</html>"
        if url == "https://publisher.example/blank":
            return 200, "application/pdf", b""
        raise AssertionError(url)

    result = run_downloads(
        seq,
        [
            {"url": HTML_URL, "doi": "10.1/html", "title": "Abstract only"},
            {"url": PDF_URL, "doi": "10.1/good", "title": "Real PDF"},
            {"url": "https://publisher.example/missing-page", "doi": "10.1/missing"},
            {"url": "https://publisher.example/pay", "doi": "10.1/pay"},
            {"url": "https://publisher.example/blank", "doi": "10.1/blank"},
        ],
        now=T0,
        fetch=fetch,
    )
    assert result["stopped"] is False
    assert [item["doi"] for item in result["papers"]] == ["10.1/good"]
    buckets = {item["doi"]: item["bucket"] for item in result["failures"]}
    assert buckets == {
        "10.1/html": "html-abstract",
        "10.1/missing": "404",
        "10.1/pay": "paywall",
        "10.1/blank": "empty",
    }
    assert len(calls) == 5
    saved = list((workspace / "uploads" / ESSAY).iterdir())
    assert [path.name for path in saved] == ["10.1_good.pdf"]
    assert saved[0].read_bytes().startswith(b"%PDF-")
    assert b"<html" not in saved[0].read_bytes().lower()
    listed = _docx_text(_output(workspace) / "download-list.docx")
    assert "HTML abstract page" in listed
    assert "Not found (404)" in listed
    assert "Paywall" in listed
    assert "Empty download" in listed
    assert "not a paper" in listed.casefold()
    assert "10.1/html" in listed
    assert not (_output(workspace) / "annotation.docx").exists()
    refused, issues = gather_sources(
        seq,
        [
            {
                "id": "src-html",
                "origin": "upload",
                "locator": "uploads/MOD1004AA/abstract.html",
                "title": "Abstract only",
            }
        ],
    )
    assert refused == []
    assert issues[0]["code"] == "not-in-sources"


def test_third_failure_stops_and_the_same_address_is_not_fetched_again(workspace):
    seq = open_sequence()
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        if url == PDF_URL:
            return 200, "application/pdf", PDF
        return 200, "text/html", HTML

    kept = run_downloads(seq, [{"url": PDF_URL, "doi": "10.1000/good"}], fetch=fetch, now=T0)
    assert kept["papers"] and kept["stopped"] is False
    for _ in range(2):
        step = run_downloads(seq, [{"url": BAD_URL, "doi": "10.1000/bad"}], fetch=fetch, now=T0)
        assert step["stopped"] is False
    stopped = run_downloads(seq, [{"url": BAD_URL, "doi": "10.1000/bad"}], fetch=fetch, now=T0)
    assert stopped["stopped"] is True
    assert stopped["stop_reason"] == "retries"
    assert stopped["attempts"][BAD_URL] == 3
    assert [item["doi"] for item in stopped["papers"]] == ["10.1000/good"]
    assert all(item.get("doi") != "10.1000/bad" for item in stopped["papers"])
    assert "failed 3 times" in stopped["next"]
    assert "10.1000/bad" in stopped["next"]
    assert re.search(r"\btip\b", stopped["next"], re.IGNORECASE) is None
    annotation = _docx_text(_output(workspace) / "annotation.docx")
    assert "Annotated bibliography" in annotation
    assert "10.1000/good" in annotation
    assert "10.1000/bad" not in annotation
    assert re.search(r"\bdig\b", annotation, re.IGNORECASE) is None
    assert stopped["annotation_chat"]["deliver"] == "chat"
    assert stopped["annotation_chat"]["name"] == "annotation.docx"
    with zipfile.ZipFile(_output(workspace) / "papers.zip") as papers:
        assert papers.namelist()
        assert all(name.lower().endswith(".pdf") for name in papers.namelist())
    listed = _docx_text(_output(workspace) / "download-list.docx")
    assert "HTML abstract page" in listed
    assert "10.1000/bad" in listed
    assert "not a paper" in listed.casefold()
    before = len(calls)
    again = run_downloads(
        seq,
        [{"url": BAD_URL, "doi": "10.1000/bad"}, {"url": PDF_URL, "doi": "10.1000/good"}],
        fetch=fetch,
        now=T0,
    )
    assert calls[before:] == []
    assert again["stopped"] is True
    assert again["fetched"] == []
    fresh_calls: list[str] = []

    def fetch_new(url: str):
        fresh_calls.append(url)
        return 200, "application/pdf", PDF

    followed = run_downloads(
        seq,
        [
            {"url": BAD_URL, "doi": "10.1000/bad"},
            {"url": "https://publisher.example/other.pdf", "doi": "10.1000/other"},
        ],
        fetch=fetch_new,
        now=T0,
    )
    assert fresh_calls == ["https://publisher.example/other.pdf"]
    assert {item["doi"] for item in followed["papers"]} == {"10.1000/good", "10.1000/other"}
    assert all(item.get("doi") != "10.1000/bad" for item in followed["papers"])


def test_idle_over_ten_minutes_stops_without_another_fetch(workspace):
    seq = open_sequence()
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        return 404, "text/html", b"<html>gone</html>"

    first = run_downloads(seq, [{"url": BAD_URL, "doi": "10.1/bad"}], fetch=fetch, now=T0)
    assert first["stopped"] is False
    assert len(calls) == 1
    still = run_downloads(
        seq,
        [{"url": BAD_URL, "doi": "10.1/bad"}],
        fetch=fetch,
        now=T0 + timedelta(minutes=10),
    )
    assert still["stopped"] is False
    assert len(calls) == 2
    idle = run_downloads(
        seq,
        [{"url": BAD_URL, "doi": "10.1/bad"}],
        fetch=fetch,
        now=T0 + timedelta(minutes=10, seconds=1),
    )
    assert len(calls) == 2
    assert idle["fetched"] == []
    assert idle["stopped"] is True
    assert idle["stop_reason"] == "idle"
    assert idle["papers"] == []
    assert "more than 10 minutes" in idle["next"]
    assert "10.1/bad" in idle["next"]
    assert (_output(workspace) / "annotation.docx").is_file()
    assert (_output(workspace) / "download-list.docx").is_file()
    idle_note = _docx_text(_output(workspace) / "annotation.docx")
    assert "Annotated bibliography" in idle_note
    assert "No PDF was saved." in idle_note
    assert re.search(r"\bdig\b", idle_note, re.IGNORECASE) is None
    assert idle["annotation_chat"]["deliver"] == "chat"
    assert not (_output(workspace) / "papers.zip").exists()
    repeat = run_downloads(
        seq,
        [{"url": BAD_URL, "doi": "10.1/bad"}],
        fetch=fetch,
        now=T0 + timedelta(minutes=11),
    )
    assert repeat["fetched"] == []
    assert len(calls) == 2


def test_dig_confirm_saves_only_real_pdfs_and_lists_the_html_page(workspace, monkeypatch):
    seq = open_sequence()
    confirm_download_words(seq, "HTML only Real PDF")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "reader@example.com")
    fetches: list[str] = []

    def fake_json(url, headers=None):
        if urlsplit(url).hostname == "api.openalex.org":
            return {
                "results": [
                    {
                        "title": "HTML only",
                        "publication_year": 2020,
                        "doi": "https://doi.org/10.1/html",
                        "authorships": [],
                    },
                    {
                        "title": "Real PDF",
                        "publication_year": 2021,
                        "doi": "https://doi.org/10.1/good",
                        "authorships": [],
                    },
                ]
            }
        if urlsplit(url).hostname == "api.unpaywall.org":
            if "html" in url:
                return {"best_oa_location": {"url_for_pdf": HTML_URL, "url": HTML_URL}}
            if "good" in url:
                return {"best_oa_location": {"url_for_pdf": PDF_URL}}
            return {}
        return {"results": []}

    def fake_fetch(url):
        fetches.append(url)
        if url == PDF_URL:
            return 200, "application/pdf", PDF
        return 200, "text/html", HTML

    monkeypatch.setattr("essay_writer.research.search._get_json", fake_json)
    monkeypatch.setattr("essay_writer.research.downloads.fetch_url", fake_fetch)
    draft = essay_dig(seq, "zara supply chain", "preview")
    assert draft["wrote"] is False
    assert "downloads" not in draft
    assert not (workspace / "uploads" / ESSAY).exists() or not list(
        (workspace / "uploads" / ESSAY).glob("*")
    )
    assert not (_output(workspace) / "download-list.docx").exists()
    confirmed = essay_dig(
        seq, "zara supply chain", "save", previewFingerprint=card_digest_for(seq, "essay_search")
    )
    assert confirmed["wrote"] is True
    assert confirmed["downloads"]["stopped"] is False
    assert [item["doi"] for item in confirmed["downloads"]["papers"]] == ["10.1/good"]
    assert confirmed["downloads"]["failures"][0]["bucket"] == "html-abstract"
    assert fetches == [HTML_URL, PDF_URL]
    saved = workspace / "uploads" / ESSAY / "10.1_good.pdf"
    assert saved.read_bytes().startswith(b"%PDF-")
    assert [path.name for path in (workspace / "uploads" / ESSAY).iterdir()] == ["10.1_good.pdf"]
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1"
    card = json.loads((folder / "search-results.json").read_text(encoding="utf-8"))
    text = (folder / "search-results.md").read_text(encoding="utf-8")
    assert card["downloads"]["failures"][0]["bucket"] == "html-abstract"
    assert "10.1/good: saved PDF." in text
    assert "HTML abstract page. Not a paper." in text
    assert "HTML only" in text
    listed = _docx_text(_output(workspace) / "download-list.docx")
    assert "HTML abstract page" in listed
    assert "not a paper" in listed.casefold()
    download_list = _output(workspace) / "download-list.docx"
    assert download_list.suffix == ".docx"
    assert download_list.read_bytes()[:2] == b"PK"
    assert not (_output(workspace) / "download-list.md").exists()
    assert not (_output(workspace) / "annotation.docx").exists()
    saved_zip = zipfile.ZipFile(download_list.parent / "papers.zip")
    assert saved_zip.namelist() == ["10.1_good.pdf"]
    assert saved_zip.read("10.1_good.pdf").startswith(b"%PDF-")


def _assert_matches_typeddict(value: dict, schema: type) -> None:
    assert is_typeddict(schema)
    required = schema.__required_keys__
    allowed = required | schema.__optional_keys__
    keys = set(value)
    assert required <= keys, f"Missing required keys for {schema.__name__}: {required - keys}"
    assert keys <= allowed, f"Unexpected keys for {schema.__name__}: {keys - allowed}"


def test_download_typeddict_schemas_match_runtime_outputs(workspace, monkeypatch):
    from essay_writer.research import downloads
    from essay_writer.research.download_state import (
        DownloadCandidate,
        DownloadFailureRow,
        DownloadRunSummary,
        DownloadStateRecord,
        SavedPaperRow,
        empty_download_state,
        load_download_state,
    )

    for schema in (
        DownloadCandidate,
        SavedPaperRow,
        DownloadFailureRow,
        DownloadStateRecord,
        DownloadRunSummary,
    ):
        assert is_typeddict(schema)

    empty = empty_download_state()
    _assert_matches_typeddict(empty, DownloadStateRecord)
    assert set(empty) == DownloadStateRecord.__required_keys__

    seq = open_sequence()
    monkeypatch.setattr(downloads, "MAX_CANDIDATES_PER_RUN", 2)

    def fetch(url: str):
        if url == PDF_URL:
            return 200, "application/pdf", PDF
        return 200, "text/html", HTML

    result = run_downloads(
        seq,
        [
            {"url": PDF_URL, "doi": "10.1/good", "title": "Real PDF"},
            {"url": HTML_URL, "doi": "10.1/html", "title": "Abstract only"},
            {"url": BAD_URL, "doi": "10.1/skipped", "title": "Deferred candidate"},
        ],
        fetch=fetch,
        now=T0,
    )

    _assert_matches_typeddict(result, DownloadRunSummary)
    assert set(result) == DownloadRunSummary.__required_keys__
    assert len(result["papers"]) == 1
    assert len(result["failures"]) == 1
    assert len(result["skipped"]) == 1
    _assert_matches_typeddict(result["papers"][0], SavedPaperRow)
    _assert_matches_typeddict(result["failures"][0], DownloadFailureRow)
    _assert_matches_typeddict(result["skipped"][0], DownloadCandidate)

    loaded = load_download_state(seq)
    _assert_matches_typeddict(loaded, DownloadStateRecord)
    assert set(loaded) == DownloadStateRecord.__required_keys__
    assert len(loaded["papers"]) == 1
    assert len(loaded["failures"]) == 1
    _assert_matches_typeddict(loaded["papers"][0], SavedPaperRow)
    _assert_matches_typeddict(loaded["failures"][0], DownloadFailureRow)


def test_downloads_fetch_url_catches_http_exception(monkeypatch) -> None:
    def raise_bad_status(*_args: Any, **_kwargs: Any) -> Any:
        raise http.client.BadStatusLine("HTTP/1.1 999 BAD")

    monkeypatch.setattr(safe_url, "open_url", raise_bad_status)
    assert downloads.fetch_url("https://api.example.org/paper.pdf") == (0, None, b"")


def test_downloads_fetch_uses_retries_headers_cookies_and_caps_candidates_and_bytes(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    recorded_calls: list[dict[str, Any]] = []

    def _fake_open_url(url: str, **kwargs: Any) -> Any:
        recorded_calls.append(dict(kwargs))
        raise urllib.error.URLError("down")

    monkeypatch.setattr(downloads.safe_url, "open_url", _fake_open_url)
    assert downloads.fetch_url("https://example.org/a.pdf") == (0, None, b"")
    assert len(recorded_calls) == 1
    call = recorded_calls[0]
    assert call.get("max_attempts") == 3
    assert call.get("deadline_seconds") == downloads.PAPER_TIMEOUT * 2
    assert call.get("use_ephemeral_cookies") is True
    assert call["headers"]["User-Agent"] == downloads.USER_AGENT
    assert "application/pdf" in call["headers"]["Accept"]

    seq = open_sequence()
    monkeypatch.setattr(downloads, "MAX_CANDIDATES_PER_RUN", 2)
    monkeypatch.setattr(downloads, "MAX_RUN_BYTES", 500)
    fetched: list[str] = []

    def _fetch(url: str) -> tuple[int, str | None, bytes]:
        fetched.append(url)
        return 404, "text/html", b"x" * 600

    rows = [
        {"url": "https://example.org/1.pdf"},
        {"url": "https://example.org/2.pdf"},
        {"url": "https://example.org/3.pdf"},
    ]
    result = downloads.run_downloads(seq, rows, fetch=_fetch, now=datetime(2026, 1, 1, tzinfo=UTC))
    assert result["stopped"] is True
    assert result["stop_reason"] == "budget"
    assert fetched == ["https://example.org/1.pdf"]


def test_end_to_end_downloads_and_leftovers_through_fetch_port(workspace: Path) -> None:
    from essay_writer.research.download_state import SavedPdfIndex, load_download_state, pdf_stem
    from essay_writer.research.downloads import (
        download_leftovers,
        essay_download_leftovers,
        leftover_addresses,
    )
    from essay_writer.word.essay_draft import write_download_list
    from essay_writer.workspace.paths import uploads_dir, work_dir
    from essay_writer.workspace.state import load_state, save_state

    seq = open_sequence()
    confirm_download_words(seq, "Real PDF Leftover paper Collision paper Direct paper")

    leftover_url = "https://publisher.example/leftover.pdf"
    collision_url = "https://publisher.example/collision.pdf"
    direct_url = "https://publisher.example/direct-saved.pdf"
    first_calls: list[str] = []

    def first_fetch(url: str) -> tuple[int, str | None, bytes]:
        first_calls.append(url)
        if url == PDF_URL:
            return 200, "application/pdf", PDF
        return 404, "text/html", b"<html>temporarily missing</html>"

    initial = run_downloads(
        seq,
        [
            {"url": PDF_URL, "doi": "10.1/good", "title": "Real PDF"},
            {"url": leftover_url, "doi": "10.1/leftover", "title": "Leftover paper"},
        ],
        fetch=first_fetch,
    )
    assert initial["ok"] is True
    assert first_calls == [PDF_URL, leftover_url]
    assert [item["doi"] for item in initial["papers"]] == ["10.1/good"]
    assert [item["url"] for item in initial["failures"]] == [leftover_url]

    # Plant collision-suffix and direct-filename PDFs on disk to verify unified matching.
    up = uploads_dir(seq)
    (up / f"{pdf_stem('10.1/collision', collision_url)}-2.pdf").write_bytes(PDF)
    (up / "direct-saved.pdf").write_bytes(PDF)

    folder = work_dir(seq)
    output = folder / "output"
    output.mkdir(parents=True, exist_ok=True)
    (output / "annotation.docx").write_bytes(b"PK annotated bibliography")
    (folder / "search-results.json").write_text(
        json.dumps(
            {
                "unpaywall": [
                    {"doi": "https://doi.org/10.1/GOOD", "oa_url": "https://alt.example/good.pdf"},
                    {"doi": "10.1/collision", "oa_url": collision_url},
                    {"doi": "10.1/direct", "oa_url": direct_url},
                    {"doi": "10.1/leftover", "oa_url": leftover_url},
                ]
            }
        ),
        encoding="utf-8",
    )
    state = load_state(seq)
    state["research"] = {
        "summary": {
            "sources": [
                {"id": "s1", "doi": "10.1/good", "url": PDF_URL, "title": "Real PDF"},
                {
                    "id": "s2",
                    "doi": "10.1/collision",
                    "url": collision_url,
                    "title": "Collision paper",
                },
                {"id": "s3", "doi": "10.1/direct", "url": direct_url, "title": "Direct paper"},
                {
                    "id": "s4",
                    "doi": "10.1/leftover",
                    "url": leftover_url,
                    "title": "Leftover paper",
                },
            ]
        },
        "full": None,
    }
    save_state(seq, state)

    index = SavedPdfIndex.for_sequence(seq)
    assert index.matches(
        {"doi": "https://doi.org/10.1/GOOD", "url": "https://alt.example/good.pdf"}
    )
    assert index.matches({"doi": "10.1/collision", "url": collision_url})
    assert index.matches({"doi": "10.1/direct", "url": direct_url})
    assert not index.matches({"doi": "10.1/leftover", "url": leftover_url})

    rows = leftover_addresses(seq)
    assert [row["url"] for row in rows] == [leftover_url]

    preview = essay_download_leftovers(seq, "preview")
    assert preview["ok"] is True
    assert preview["wrote"] is False
    assert [item["url"] for item in preview["leftovers"]] == [leftover_url]

    retry_calls: list[str] = []

    def retry_fetch(url: str) -> tuple[int, str | None, bytes]:
        retry_calls.append(url)
        assert url == leftover_url
        return 200, "application/pdf", PDF

    saved = download_leftovers(seq, "save", fetch=retry_fetch)
    assert saved["ok"] is True
    assert saved["wrote"] is True
    assert retry_calls == [leftover_url]
    persisted = load_download_state(seq)
    assert {item["doi"] for item in persisted["papers"]} == {"10.1/good", "10.1/leftover"}
    assert persisted["failures"] == []

    # Direct write_download_list from word.essay_draft sees both papers as opened.
    rel_list = write_download_list(
        seq,
        persisted["failures"],
        [],
        opened=persisted["papers"],
    )
    assert rel_list.endswith("download-list.docx")
    assert "Nothing is waiting on this list." in _docx_text(workspace / rel_list)


def test_downloads_early_stop_appends_remaining_to_skipped_and_budget_does_not_poison_seen(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.research.download_state import (
        download_state_path,
        load_download_state,
        save_download_state,
    )

    seq = open_sequence()

    # 1. Exhausting one URL in a multi-host batch must not abort healthy remaining candidates.
    url_bad = "https://host-a.example/bad.pdf"
    url_later = "https://host-b.example/later.pdf"
    url_third = "https://host-c.example/third.pdf"

    # Seed 2 prior attempts on url_bad so the next failure exhausts url_bad only.
    seed = load_download_state(seq)
    seed["attempts"][url_bad] = 2
    save_download_state(seq, seed)
    assert (download_state_path(seq).with_name("download-run.json.lock")).is_file()

    def fetch_retries(url: str) -> tuple[int, str | None, bytes]:
        if url == url_bad:
            return 404, "text/html", b"<html>missing</html>"
        return 200, "application/pdf", PDF

    res_retries = run_downloads(
        seq,
        [
            {"url": url_bad, "doi": "10.1/bad", "title": "Bad paper"},
            {"url": url_later, "doi": "10.1/later", "title": "Later paper"},
            {"url": url_third, "doi": "10.1/third", "title": "Third paper"},
        ],
        fetch=fetch_retries,
        now=T0,
    )
    assert res_retries["stopped"] is False
    assert res_retries["stop_reason"] is None
    assert {item["url"] for item in res_retries["papers"]} == {url_later, url_third}
    assert res_retries["attempts"][url_bad] == 3
    assert [item["url"] for item in res_retries["failures"]] == [url_bad]
    assert res_retries["skipped"] == []

    # 2. Budget early stop persists stop_reason="budget", sets clear next text,
    #    does not poison the budget-crossing URL in seen_urls, and puts it in skipped.
    seq2 = open_sequence("MOD1005AA")
    big_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n% " + (b"x" * 200) + b"\ntrailer\n<<>>\n%%EOF\n"
    monkeypatch.setattr(downloads, "MAX_RUN_BYTES", len(PDF) + 50)
    url_one = "https://host-1.example/small.pdf"
    url_two = "https://host-2.example/big.pdf"
    url_three = "https://host-3.example/after.pdf"

    def fetch_budget(url: str) -> tuple[int, str | None, bytes]:
        if url == url_one:
            return 200, "application/pdf", PDF
        return 200, "application/pdf", big_pdf

    res_budget = run_downloads(
        seq2,
        [
            {"url": url_one, "doi": "10.2/one", "title": "Small paper"},
            {"url": url_two, "doi": "10.2/two", "title": "Big paper"},
            {"url": url_three, "doi": "10.2/three", "title": "After paper"},
        ],
        fetch=fetch_budget,
        now=T0,
    )
    assert res_budget["stopped"] is True
    assert res_budget["stop_reason"] == "budget"
    assert res_budget["next"] and "limit" in res_budget["next"].casefold()
    assert [p["url"] for p in res_budget["papers"]] == [url_one]
    assert [s["url"] for s in res_budget["skipped"]] == [url_two, url_three]

    persisted = load_download_state(seq2)
    assert persisted["stop_reason"] == "budget"
    assert url_one in persisted["seen_urls"]
    assert url_two not in persisted["seen_urls"]
    assert url_three not in persisted["seen_urls"]

    # Follow-up run with restored budget fetches and saves the previously held-back PDFs.
    monkeypatch.setattr(downloads, "MAX_RUN_BYTES", 10_000_000)
    res_follow = run_downloads(
        seq2,
        [
            {"url": url_one, "doi": "10.2/one", "title": "Small paper"},
            {"url": url_two, "doi": "10.2/two", "title": "Big paper"},
            {"url": url_three, "doi": "10.2/three", "title": "After paper"},
        ],
        fetch=fetch_budget,
        now=T0,
    )
    assert res_follow["stopped"] is False
    assert {p["url"] for p in res_follow["papers"]} == {url_one, url_two, url_three}

    # 3. Single-worker idle stop mid-loop appends remaining unfetched candidates to skipped.
    seq3 = open_sequence("MOD1006AA")
    stale_state = load_download_state(seq3)
    stale_state["started_at"] = (datetime.now(UTC) - timedelta(minutes=20)).isoformat()
    save_download_state(seq3, stale_state)
    idle_work = [
        {"url": "https://same-host.example/a.pdf", "doi": "10.3/a"},
        {"url": "https://same-host.example/b.pdf", "doi": "10.3/b"},
    ]
    res_idle = run_downloads(
        seq3,
        idle_work,
        fetch=lambda _u: (404, "text/html", b"<html>gone</html>"),
        now=None,
    )
    assert res_idle["stopped"] is True
    assert res_idle["stop_reason"] == "idle"
    assert [item["url"] for item in res_idle["skipped"]] == [
        "https://same-host.example/a.pdf",
        "https://same-host.example/b.pdf",
    ]


def test_research_download_entrypoints_default_directly_to_open_vnext_behavior(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.research.downloads import (
        download_leftovers,
        essay_download_leftovers,
        leftover_addresses,
    )
    from essay_writer.workspace.paths import work_dir

    for fn in (essay_dig, leftover_addresses, download_leftovers, essay_download_leftovers):
        assert "vnext_sequence" not in inspect.signature(fn).parameters

    seq = open_sequence("MOD1007AA")
    assert not (work_dir(seq) / "tracking" / "3.md").exists()
    assert not (work_dir(seq) / "output" / "annotation.docx").exists()

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")
    oa_url = "https://publisher.example/vnext-direct.pdf"
    extra_url = "https://publisher.example/vnext-extra.pdf"
    dig_fetches: list[str] = []

    def fake_json(url: str, headers=None):
        del headers
        if urllib.parse.urlsplit(url).hostname == "api.openalex.org":
            return {
                "results": [
                    {
                        "title": "Urban Bus Reliability Under Pricing",
                        "publication_year": 2024,
                        "doi": "https://doi.org/10.1000/vnext-direct",
                        "authorships": [{"author": {"display_name": "Elena Garcia"}}],
                        "best_oa_location": {"pdf_url": oa_url},
                    }
                ]
            }
        return {"results": []}

    def dig_fetch(url: str):
        dig_fetches.append(url)
        return 404, "text/html", b"<html>temporarily missing</html>"

    monkeypatch.setattr("essay_writer.research.search._get_json", fake_json)
    monkeypatch.setattr("essay_writer.research.downloads.fetch_url", dig_fetch)

    preview = essay_dig(
        seq,
        "urban bus reliability",
        "preview",
        question="How does congestion pricing affect urban bus reliability?",
    )
    assert preview["ok"] is True
    saved = essay_dig(
        seq,
        "urban bus reliability",
        "save",
        previewFingerprint=card_digest_for(seq, "essay_search"),
        question="How does congestion pricing affect urban bus reliability?",
    )
    assert saved["ok"] is True
    assert saved.get("download_ready") is not False
    assert dig_fetches == [oa_url]

    # Without any legacy annotation.docx, leftover_addresses harvests OpenAlex + extra_candidates
    # and download_leftovers previews and saves cleanly.
    assert not (work_dir(seq) / "output" / "annotation.docx").exists()
    extra = [{"doi": "10.1000/vnext-extra", "title": "Extra OA Study", "pdf_url": extra_url}]
    rows = leftover_addresses(seq, extra_candidates=extra)
    assert {row["url"] for row in rows} == {oa_url, extra_url}

    leftover_preview = download_leftovers(seq, "preview", extra_candidates=extra)
    assert leftover_preview["ok"] is True
    assert leftover_preview["wrote"] is False
    assert {item["url"] for item in leftover_preview["leftovers"]} == {oa_url, extra_url}

    retry_calls: list[str] = []

    def retry_fetch(url: str) -> tuple[int, str | None, bytes]:
        retry_calls.append(url)
        return 200, "application/pdf", PDF

    leftover_saved = download_leftovers(seq, "save", fetch=retry_fetch, extra_candidates=extra)
    assert leftover_saved["ok"] is True
    assert leftover_saved["wrote"] is True
    assert set(retry_calls) == {oa_url, extra_url}
    assert workspace is not None


def test_download_hardening_html_preamble_corrupt_state_symlinks_doi_bounds_and_intake(
    workspace: Path,
) -> None:
    from essay_writer.mcp import tool_intake
    from essay_writer.research import download_state, sources

    # 1. >1 KiB HTML comment preamble on 200 application/pdf -> html-abstract; institutional paywall -> paywall
    preamble = b"<!-- " + (b"banner " * 180) + b" -->\n"
    html_body = preamble + b"<!DOCTYPE html><html><body><p>Abstract only</p></body></html>"
    assert classify_download(200, "application/pdf", html_body) == "html-abstract"
    assert (
        classify_download(
            200,
            "text/html",
            b"<html><body>Access through your institution to view PDF</body></html>",
        )
        == "paywall"
    )
    assert classify_download(429, "application/json", b'{"detail":"hard_cap_reached"}') == "paywall"

    # 2. Substring DOI prefix collision (10.1000/123 vs 10.1000/1234) does not falsely match
    idx = download_state.SavedPdfIndex([Path("10.1000_123.pdf")])
    assert idx.matches({"doi": "10.1000/123", "url": "https://example.org/a.pdf"}) is True
    assert idx.matches({"doi": "10.1000/1234", "url": "https://example.org/b.pdf"}) is False
    assert (
        sources.token_overlap(
            {"doi": "10.1000/123"},
            {"url": "https://example.org/10.1000/1234.pdf"},
        )
        is False
    )
    assert (
        sources.token_overlap(
            {"doi": "10.1000/123"},
            {"url": "https://example.org/10.1000/123.pdf"},
        )
        is True
    )
    assert not download_state.pdf_stem(None, "https://-rf.example/file").startswith("-")

    # 3. Corrupt download-run.json, dangling symlink, and exhausted URL alongside fresh PDF
    seq = open_sequence()
    state_path = download_state.download_state_path(seq)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "attempts": {"https://example.org/old503.pdf": 3},
                "seen_urls": ["https://example.org/old503.pdf"],
                "papers": [{"url": ["unhashable"], "path": "uploads/MOD1004AA/bad.pdf"}],
                "failures": [
                    {
                        "url": "https://example.org/old503.pdf",
                        "bucket": "empty",
                        "attempts": "bad",
                    }
                ],
                "stopped": True,
                "stop_reason": "retries",
            }
        ),
        encoding="utf-8",
    )
    dangling = workspace / "uploads" / ESSAY / "10.1000_fresh.pdf"
    dangling.parent.mkdir(parents=True, exist_ok=True)
    dangling.symlink_to(workspace / "uploads" / ESSAY / "does-not-exist.pdf")

    def fake_fetch(url: str) -> tuple[int, str | None, bytes]:
        if "fresh" in url:
            return 200, "application/pdf", PDF
        return 503, "text/html", b"Unavailable"

    res = run_downloads(
        seq,
        [
            {"url": "https://example.org/old503.pdf", "doi": "10.1000/old503"},
            {"url": "https://example.org/fresh.pdf", "doi": "10.1000/fresh"},
        ],
        fetch=fake_fetch,
        now=T0,
    )
    assert res["ok"] is True
    assert res["stopped"] is False
    assert len(res["papers"]) == 1
    assert res["papers"][0]["path"].endswith("10.1000_fresh-2.pdf")

    # 4. Upload filename safety: reject Windows reserved device names & >200-char names cleanly
    loose = workspace / "loose" / "ok.pdf"
    loose.parent.mkdir(parents=True, exist_ok=True)
    loose.write_bytes(PDF)
    for bad_name in ("CON.pdf", "NUL", "COM1.txt", ("a" * 205) + ".pdf"):
        with pytest.raises(ValueError):
            tool_intake._upload_file_to_vnext_folder(
                seq, {"source_path": "loose/ok.pdf", "name": bad_name}
            )
    good = tool_intake._upload_file_to_vnext_folder(
        seq, {"source_path": "loose/ok.pdf", "name": "consultation-2024.pdf"}
    )
    assert good["filename"] == "consultation-2024.pdf"


def test_bot_blocked_vs_paywall_classification_and_negative_context_guard() -> None:
    assert (
        classify_download(
            403, "text/html", b"<html><title>Just a moment...</title><div>cf-chl</div></html>"
        )
        == "bot-blocked"
    )
    assert (
        classify_download(
            403,
            "text/html",
            b"<html><body>Please verify you are human to continue.</body></html>",
        )
        == "bot-blocked"
    )
    assert (
        classify_download(403, "text/html", b"<html><body>Access denied</body></html>")
        == "bot-blocked"
    )
    # Paywall markers win over generic bot markers on 403, and plain 403 remains paywall.
    assert (
        classify_download(
            403,
            "text/html",
            b"<html><body>Access denied. Purchase this article to read.</body></html>",
        )
        == "paywall"
    )
    assert classify_download(403, "text/html", b"<html>Forbidden</html>") == "paywall"
    assert classify_download(403, "text/html", b"") == "paywall"
    # Negative-context guard: 200 HTML discussing captcha/bot detection stays html-abstract.
    assert (
        classify_download(
            200,
            "text/html",
            b"<html><body><h1>Abstract</h1><p>We study captcha and bot detection.</p></body></html>",
        )
        == "html-abstract"
    )


def test_citation_pdf_meta_and_alternate_link_single_hop_and_guards(workspace: Path) -> None:
    from essay_writer.research.oa_links import extract_html_pdf_url

    seq = open_sequence()
    meta_page = (
        b'<html><head><META NAME="Citation_PDF_URL" CONTENT="/files/paper.pdf">'
        b'<link rel="alternate" type="application/pdf" href="/files/other.pdf"></head></html>'
    )
    assert (
        extract_html_pdf_url(meta_page, "https://pub.example.org/article/1")
        == "https://pub.example.org/files/paper.pdf"
    )
    link_page = (
        b'<html><head><link rel="stylesheet alternate" type="application/pdf; charset=binary" '
        b'href="https://repo.example.edu/paper.pdf"></head></html>'
    )
    assert (
        extract_html_pdf_url(link_page, "https://pub.example.org/article/2")
        == "https://repo.example.edu/paper.pdf"
    )
    # Self-loop, control chars, non-http(s), and >64 KiB tags are refused.
    assert (
        extract_html_pdf_url(
            b'<html><head><meta name="citation_pdf_url" content="https://pub.example.org/self#top"></head></html>',
            "https://pub.example.org/self",
        )
        is None
    )
    assert (
        extract_html_pdf_url(
            b'<html><head><meta name="citation_pdf_url" content="file:///etc/passwd"></head></html>',
            "https://pub.example.org/self",
        )
        is None
    )
    assert (
        extract_html_pdf_url(
            b'<html><head><meta name="citation_pdf_url" content="https://pub.example.org/\x07bad.pdf"></head></html>',
            "https://pub.example.org/self",
        )
        is None
    )
    # <base href> is ignored; HTML-entity-encoded userinfo, control chars, and javascript: are refused.
    assert (
        extract_html_pdf_url(
            b'<html><head><base href="https://evil.example/">'
            b'<meta name="citation_pdf_url" content="/files/paper.pdf"></head></html>',
            "https://pub.example.org/article/base",
        )
        == "https://pub.example.org/files/paper.pdf"
    )
    for bad_entity_html in (
        b'<meta name="citation_pdf_url" content="https://user&#64;pub.example.org/p.pdf">',
        b'<meta name="citation_pdf_url" content="https://pub.example.org/a&#x0a;b.pdf">',
        b'<meta name="citation_pdf_url" content="&#x6a;avascript:alert(1)">',
    ):
        assert extract_html_pdf_url(bad_entity_html, "https://pub.example.org/self") is None
    padded = (
        b" " * 70_000
    ) + b'<meta name="citation_pdf_url" content="https://pub.example.org/late.pdf">'
    assert extract_html_pdf_url(padded, "https://pub.example.org/self") is None

    # HTML -> HTML -> PDF stops strictly after 1 hop.
    hop_calls: list[str] = []

    def hop_fetch(url: str) -> tuple[int, str | None, bytes]:
        hop_calls.append(url)
        if url == "https://pub.example.org/page1":
            return (
                200,
                "text/html",
                b'<html><head><meta name="citation_pdf_url" content="https://pub.example.org/page2"></head></html>',
            )
        if url == "https://pub.example.org/page2":
            return (
                200,
                "text/html",
                b'<html><head><meta name="citation_pdf_url" content="https://pub.example.org/final.pdf"></head></html>',
            )
        raise AssertionError(f"must not follow second hop: {url}")

    seq_hop = open_sequence("MOD1009AA")
    hop_res = run_downloads(
        seq_hop,
        [{"url": "https://pub.example.org/page1", "doi": "10.1/twohop"}],
        fetch=hop_fetch,
        now=T0,
    )
    assert hop_res["papers"] == []
    assert hop_calls == ["https://pub.example.org/page1", "https://pub.example.org/page2"]

    # remaining_bytes <= 0 skips fetch and caps max_bytes to min(MAX_PAPER_BYTES, remaining_bytes).
    seen_caps: list[int | None] = []

    def _cap_open_url(url: str, **kwargs: Any) -> Any:
        seen_caps.append(kwargs.get("max_bytes"))
        raise urllib.error.URLError("stop")

    seq_cap = open_sequence("MOD1010AA")
    assert (
        downloads._invoke_fetch(
            "https://pub.example.org/skip.pdf",
            lambda _u: (200, "application/pdf", PDF),
            use_rich=True,
            remaining_bytes=0,
        )[3]
        == "budget"
    )
    assert seq_cap
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("ESSAY_WRITER_RESOLVERS", "live")
        mp.setattr(downloads.safe_url, "open_url", _cap_open_url)
        downloads._fetch_url_rich("https://pub.example.org/capped.pdf", max_bytes=1234)
        downloads._fetch_url_rich(
            "https://pub.example.org/huge.pdf", max_bytes=downloads.MAX_PAPER_BYTES + 500
        )
    assert seen_caps == [1234, downloads.MAX_PAPER_BYTES]

    calls: list[str] = []

    def fetch(url: str) -> tuple[int, str | None, bytes]:
        calls.append(url)
        if url == "https://pub.example.org/article/1":
            return 200, "text/html", meta_page
        if url == "https://pub.example.org/files/paper.pdf":
            return 200, "application/pdf", PDF
        if url == "https://pub.example.org/article/2":
            return 200, "text/html", link_page
        if url == "https://repo.example.edu/paper.pdf":
            return 200, "application/pdf", PDF
        if url == "https://pub.example.org/paywalled":
            return (
                200,
                "text/html",
                b'<html><head><meta name="citation_pdf_url" content="https://pub.example.org/nope.pdf"></head>'
                b"<body>Purchase this article to continue.</body></html>",
            )
        if url == "https://pub.example.org/ssrf-meta":
            return (
                200,
                "text/html",
                b'<html><head><meta name="citation_pdf_url" content="http://127.0.0.1/secret.pdf"></head></html>',
            )
        if url == "http://127.0.0.1/secret.pdf":
            raise safe_url.BlockedURL("the host resolves to a non-public address (127.0.0.1)")
        raise AssertionError(url)

    res = run_downloads(
        seq,
        [
            {"url": "https://pub.example.org/article/1", "doi": "10.1/meta"},
            {"url": "https://pub.example.org/article/2", "doi": "10.1/link"},
            {"url": "https://pub.example.org/paywalled", "doi": "10.1/pay"},
            {"url": "https://pub.example.org/ssrf-meta", "doi": "10.1/ssrf"},
        ],
        fetch=fetch,
        now=T0,
    )
    assert {p["doi"] for p in res["papers"]} == {"10.1/meta", "10.1/link"}
    assert "https://pub.example.org/nope.pdf" not in calls
    failures_by_doi = {f["doi"]: f for f in res["failures"]}
    assert failures_by_doi["10.1/pay"]["bucket"] == "paywall"
    assert failures_by_doi["10.1/ssrf"]["reason"] == "blocked-url"
    assert "127.0.0.1" not in json.dumps(res["failures"])


def test_oa_fallback_mirrors_and_scrubbed_failure_reasons(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq = open_sequence()
    calls: list[str] = []

    def fetch_fallback(url: str) -> tuple[int, str | None, bytes]:
        calls.append(url)
        if url == "https://publisher.example/bot":
            return 403, "text/html", b"<html>Checking your browser... Just a moment</html>"
        if url == "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/pdf/":
            return 200, "application/pdf", PDF
        raise AssertionError(url)

    res = run_downloads(
        seq,
        [
            {
                "url": "https://publisher.example/bot",
                "doi": "10.1/fb",
                "fallback_urls": [
                    "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/pdf/",
                    "https://unused.example/third.pdf",
                ],
            }
        ],
        fetch=fetch_fallback,
        now=T0,
    )
    assert [p["doi"] for p in res["papers"]] == ["10.1/fb"]
    assert res["failures"] == []
    assert calls == [
        "https://publisher.example/bot",
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/pdf/",
    ]

    # Single exhausted URL on the same host does not abort a later healthy URL.
    seq2 = open_sequence("MOD1008AA")
    from essay_writer.research.download_state import load_download_state, save_download_state

    seed = load_download_state(seq2)
    seed["attempts"]["https://same.example/dead.pdf"] = 2
    save_download_state(seq2, seed)

    def fetch_same_host(url: str) -> tuple[int, str | None, bytes]:
        if url.endswith("dead.pdf"):
            return 403, "text/html", b"<html>Just a moment... cf-chl</html>"
        return 200, "application/pdf", PDF

    res2 = run_downloads(
        seq2,
        [
            {"url": "https://same.example/dead.pdf", "doi": "10.1/dead"},
            {"url": "https://same.example/live.pdf", "doi": "10.1/live"},
        ],
        fetch=fetch_same_host,
        now=T0,
    )
    assert res2["stopped"] is False
    assert [p["doi"] for p in res2["papers"]] == ["10.1/live"]
    assert res2["failures"][0]["bucket"] == "bot-blocked"
    assert res2["failures"][0]["http_status"] == 403

    # Structured scrubbed reasons for safe_url exceptions (never leak internal IPs).
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(
            safe_url.BlockedURL("the host resolves to a non-public address (10.0.0.9)")
        ),
    )
    assert downloads._fetch_url_rich("https://example.org/priv")[4] == "blocked-url"
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(safe_url.BlockedURL(safe_url.REDIRECT_COPY)),
    )
    assert downloads._fetch_url_rich("https://example.org/loop")[4] == "redirect-limit"
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(safe_url.TooLarge(safe_url.TOO_LARGE_COPY)),
    )
    assert downloads._fetch_url_rich("https://example.org/big")[4] == "too-large"
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(safe_url.GaveUp(safe_url.RATE_COPY, status=429)),
    )
    assert downloads._fetch_url_rich("https://example.org/rate")[:5:4] == (429, "http-429")
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda *a, **kw: (_ for _ in ()).throw(safe_url.GaveUp(safe_url.SERVER_COPY, status=503)),
    )
    assert downloads._fetch_url_rich("https://example.org/5xx")[:5:4] == (503, "http-5xx")


@pytest.mark.parametrize("mode", ["off", "fixture", "weird"])
def test_downloads_fail_closed_in_non_live_modes_without_blocking_custom_fetch(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    del workspace
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)

    def _forbid(*_a: Any, **_k: Any) -> Any:
        raise AssertionError(f"open_url must not run in mode={mode!r}")

    monkeypatch.setattr(safe_url, "open_url", _forbid)
    assert downloads._fetch_url_rich("https://example.org/p.pdf") == (
        0,
        None,
        b"",
        "https://example.org/p.pdf",
        "resolvers-off",
    )
    seq = open_sequence()
    cand = [{"url": "https://example.org/p.pdf", "doi": "10.1/off"}]
    skipped = run_downloads(seq, cand, now=T0)
    assert skipped["ok"] is True
    assert skipped["fetched"] == []
    assert skipped["attempts"] == {}
    assert [row["url"] for row in skipped["skipped"]] == ["https://example.org/p.pdf"]

    # Injected custom fetch= callable continues to work in non-live modes.
    kept = run_downloads(seq, cand, fetch=lambda _u: (200, "application/pdf", PDF), now=T0)
    assert [p["doi"] for p in kept["papers"]] == ["10.1/off"]


def test_matching_sibling_pdf_checks_size_and_hashes_in_chunks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path as _Path

    stem = "10.1_chunk"
    wrong_size = tmp_path / f"{stem}.pdf"
    wrong_size.write_bytes(b"%PDF-1.4 short %%EOF")
    body = b"%PDF-1.4\n" + (b"A" * 150_000) + b"\n%%EOF\n"
    same_file = tmp_path / f"{stem}-2.pdf"
    same_file.write_bytes(body)

    opened: list[str] = []
    real_open = _Path.open

    def _spy_open(self: _Path, *args: Any, **kwargs: Any) -> Any:
        opened.append(self.name)
        return real_open(self, *args, **kwargs)

    def _forbid_read_bytes(self: _Path) -> bytes:
        raise AssertionError(f"read_bytes must not be used on {self}")

    monkeypatch.setattr(_Path, "open", _spy_open)
    monkeypatch.setattr(_Path, "read_bytes", _forbid_read_bytes)
    assert downloads._matching_sibling_pdf(tmp_path, stem, body) == same_file
    assert wrong_size.name not in opened
    assert same_file.name in opened


def test_host_lock_refcounts_and_cleans_up_entries() -> None:
    import threading

    host = "refcount.example.org"
    downloads._HOST_LOCKS.pop(host, None)
    entered = threading.Event()
    release = threading.Event()

    def _holder() -> None:
        with downloads._host_lock(host):
            entered.set()
            release.wait(timeout=5)

    t1 = threading.Thread(target=_holder)
    t1.start()
    assert entered.wait(timeout=5)
    assert host in downloads._HOST_LOCKS

    second_entered = threading.Event()

    def _waiter() -> None:
        with downloads._host_lock(host):
            second_entered.set()

    t2 = threading.Thread(target=_waiter)
    t2.start()
    for _ in range(50):
        with downloads._HOST_LOCKS_GUARD:
            entry = downloads._HOST_LOCKS.get(host)
            if entry is not None and entry[1] == 2:
                break
        threading.Event().wait(0.01)
    assert downloads._HOST_LOCKS[host][1] == 2
    release.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert second_entered.is_set()
    assert host not in downloads._HOST_LOCKS

    with pytest.raises(RuntimeError, match="boom"):
        with downloads._host_lock(host):
            assert host in downloads._HOST_LOCKS
            raise RuntimeError("boom")
    assert host not in downloads._HOST_LOCKS
