"""Targeted tests for search pdf_files merge, HTML entity decoding, PDF dedup,
leftover filtering, and Consensus quota-cap 429 handling.
"""

from __future__ import annotations

import io
import json
import urllib.error
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import (
    ESSAY,
    confirm_download_words,
    open_sequence,
    plant_gathered_source,
)

from essay_writer.research import downloads, openalex_parse, safe_url, search
from essay_writer.research.downloads import leftover_addresses, run_downloads
from essay_writer.research.search import essay_dig
from essay_writer.workspace.confirm import card_digest
from essay_writer.workspace.paths import uploads_dir, work_dir
from essay_writer.workspace.state import load_state, save_state

T0 = datetime(2026, 10, 13, 4, 0, tzinfo=UTC)


def _minimal_pdf(page_text: str) -> bytes:
    escaped = page_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
        4: b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    }
    chunks = [b"%PDF-1.4\n"]
    for number in sorted(objects):
        chunks.append(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


class _FakeClock(safe_url.Clock):
    def __init__(self) -> None:
        self.t = 0.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += seconds


def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        safe_url, "_resolve_addresses", lambda host, port, clock=None: ["93.184.216.34"]
    )


# ---------------------------------------------------------------------------
# 1. Preserve prior pdf_files across repeated essay_search saves
# ---------------------------------------------------------------------------


def test_repeated_essay_search_saves_preserve_and_merge_prior_pdf_files(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del workspace
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "0")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr(search, "unpaywall_email", lambda: None)

    seq = open_sequence()
    confirm_download_words(seq, "maritime chokepoints freight security")

    pdf_a = _minimal_pdf("Maritime chokepoints freight analysis one.")
    pdf_b = _minimal_pdf("Maritime chokepoints security analysis two.")

    round_state = {"round": 1}

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        del url, headers
        if round_state["round"] == 1:
            return {
                "results": [
                    {
                        "title": "Maritime chokepoints freight study",
                        "publication_year": 2021,
                        "doi": "https://doi.org/10.1000/first",
                        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                        "best_oa_location": {"pdf_url": "https://repo.example.org/first.pdf"},
                        "primary_location": {"source": {"display_name": "Old Journal"}},
                    }
                ]
            }
        if round_state["round"] == 2:
            return {
                "results": [
                    {
                        "title": "Maritime chokepoints freight study (revised)",
                        "publication_year": 2022,
                        "doi": "https://doi.org/10.1000/first",
                        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                        "best_oa_location": {"pdf_url": "https://repo.example.org/first.pdf"},
                        "primary_location": {"source": {"display_name": "Updated Journal"}},
                    },
                    {
                        "title": "Maritime chokepoints security study",
                        "publication_year": 2023,
                        "doi": "https://doi.org/10.1000/second",
                        "authorships": [{"author": {"display_name": "Grace Hopper"}}],
                        "best_oa_location": {"pdf_url": "https://repo.example.org/second.pdf"},
                        "primary_location": {"source": {"display_name": "Marine Policy"}},
                    },
                ]
            }
        # Round 3: no open URLs at all — must still preserve prior pdf_files!
        return {
            "results": [
                {
                    "title": "Maritime chokepoints abstract only",
                    "publication_year": 2024,
                    "doi": "https://doi.org/10.1000/third",
                    "authorships": [{"author": {"display_name": "Alan Turing"}}],
                }
            ]
        }

    def fake_fetch(url: str) -> tuple[int, str | None, bytes]:
        if url.endswith("first.pdf"):
            return 200, "application/pdf", pdf_a
        return 200, "application/pdf", pdf_b

    monkeypatch.setattr(search, "_get_json", fake_get_json)
    monkeypatch.setattr(downloads, "fetch_url", fake_fetch)

    # Round 1
    p1 = essay_dig(seq, "maritime chokepoints freight", "preview")
    assert p1["ok"] is True
    assert p1["previewFingerprint"] == card_digest(
        {"essay_id": seq, "query": "maritime chokepoints freight"}, p1["card"]
    )
    s1 = essay_dig(
        seq, "maritime chokepoints freight", "save", previewFingerprint=p1["previewFingerprint"]
    )
    assert s1["ok"] is True and s1["stored"] is True
    assert "pdf_files" not in s1["card"]
    disk1 = json.loads((work_dir(seq) / "search-results.json").read_text(encoding="utf-8"))
    assert len(disk1["pdf_files"]) == 1
    assert disk1["pdf_files"][0]["doi"] == "10.1000/first"
    assert disk1["pdf_files"][0]["journal"] == "Old Journal"

    # Inject a prior pdf_files entry with Windows backslashes to verify locator normalization
    extra_prior = {
        "locator": f"uploads\\{ESSAY}\\10.1000_earlier.pdf",
        "doi": "10.1000/earlier",
        "author": "Earlier Author",
        "year": "2019",
        "title": "Earlier Downloaded Paper",
        "field_sources": {"author": "lookup", "year": "lookup", "title": "lookup", "doi": "lookup"},
    }
    disk1["pdf_files"].append(extra_prior)
    (work_dir(seq) / "search-results.json").write_text(
        json.dumps(disk1, indent=2), encoding="utf-8"
    )

    # Round 2: updates 10.1000/first metadata, adds 10.1000/second, preserves 10.1000/earlier
    round_state["round"] = 2
    p2 = essay_dig(seq, "maritime chokepoints security", "preview")
    assert p2["ok"] is True
    s2 = essay_dig(
        seq, "maritime chokepoints security", "save", previewFingerprint=p2["previewFingerprint"]
    )
    assert s2["ok"] is True and s2["stored"] is True
    assert "pdf_files" not in s2["card"]

    disk2 = json.loads((work_dir(seq) / "search-results.json").read_text(encoding="utf-8"))
    by_loc = {row["locator"]: row for row in disk2["pdf_files"]}
    assert f"uploads/{ESSAY}/10.1000_earlier.pdf" in by_loc
    assert by_loc[f"uploads/{ESSAY}/10.1000_earlier.pdf"]["author"] == "Earlier Author"
    assert f"uploads/{ESSAY}/10.1000_first.pdf" in by_loc
    assert by_loc[f"uploads/{ESSAY}/10.1000_first.pdf"]["journal"] == "Updated Journal"
    assert by_loc[f"uploads/{ESSAY}/10.1000_first.pdf"]["year"] == "2022"
    assert f"uploads/{ESSAY}/10.1000_second.pdf" in by_loc
    assert by_loc[f"uploads/{ESSAY}/10.1000_second.pdf"]["author"] == "Grace Hopper"
    assert len(disk2["pdf_files"]) == 3
    assert s2["pdf_files"] == disk2["pdf_files"]

    # Round 3: search with zero downloadable PDFs still preserves all 3 prior pdf_files
    round_state["round"] = 3
    p3 = essay_dig(seq, "maritime chokepoints abstract", "preview")
    assert p3["ok"] is True
    s3 = essay_dig(
        seq, "maritime chokepoints abstract", "save", previewFingerprint=p3["previewFingerprint"]
    )
    assert s3["ok"] is True and s3["stored"] is True
    assert "pdf_files" not in s3["card"]
    disk3 = json.loads((work_dir(seq) / "search-results.json").read_text(encoding="utf-8"))
    assert len(disk3["pdf_files"]) == 3
    assert {row["doi"] for row in disk3["pdf_files"]} == {
        "10.1000/first",
        "10.1000/second",
        "10.1000/earlier",
    }


# ---------------------------------------------------------------------------
# 2. HTML entity decoding in search.py
# ---------------------------------------------------------------------------


def test_html_entities_are_decoded_in_openalex_consensus_and_unpaywall_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", "test-consensus-key")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "reader@example.com")

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        del headers
        host = (urlparse(url).hostname or "").casefold()
        if host == "api.openalex.org":
            return {
                "results": [
                    {
                        "title": "Water &amp; Climate: A &#39;New&#39; View",
                        "publication_year": 2024,
                        "doi": "https://doi.org/10.1000/oa-html",
                        "authorships": [
                            {"author": {"display_name": "O&#39;Connor, J."}},
                            {"author": {"display_name": "M&uuml;ller &amp; Co."}},
                        ],
                        "abstract_inverted_index": {
                            "Earth": [0],
                            "&amp;": [1],
                            "Climate": [2],
                            "change&mdash;fast": [3],
                        },
                        "primary_location": {
                            "source": {"display_name": "Communications Earth &amp; Environment"}
                        },
                        "biblio": {
                            "volume": "5",
                            "issue": "1",
                            "first_page": "10",
                            "last_page": "20",
                        },
                    }
                ]
            }
        if host == "api.consensus.app":
            return {
                "plan": "free",
                "results": [
                    {
                        "title": "Energy &amp; &quot;Clean&quot; Fuels",
                        "publish_year": 2023,
                        "doi": "10.1000/cs-html",
                        "authors": ["Smith &amp; Jones", "D&#39;Angelo, M."],
                        "abstract": "Efficiency &gt; 90% &amp; lower cost.",
                        "journal_name": "Renewable &amp; Sustainable Energy Reviews",
                        "volume": "12",
                        "issue": "3",
                        "pages": "1&ndash;14",
                    }
                ],
            }
        if host == "api.unpaywall.org":
            return {
                "title": "Marine &amp; Coastal Policy",
                "year": 2024,
                "best_oa_location": {"url_for_pdf": "https://oa.example.org/marine.pdf"},
            }
        return {"results": []}

    monkeypatch.setattr(search, "_get_json", fake_get_json)

    oa = search.openalex_search("climate")
    oa_hit = oa["hits"][0]
    assert oa_hit["journal"] == "Communications Earth & Environment"
    assert oa_hit["title"] == "Water & Climate: A 'New' View"
    assert oa_hit["authors"] == ["O'Connor, J.", "Müller & Co."]
    assert oa_hit["abstract"] == "Earth & Climate change—fast"

    cs = search.consensus_search("energy")
    cs_hit = cs["hits"][0]
    assert cs_hit["journal"] == "Renewable & Sustainable Energy Reviews"
    assert cs_hit["title"] == 'Energy & "Clean" Fuels'
    assert cs_hit["authors"] == ["Smith & Jones", "D'Angelo, M."]
    assert cs_hit["abstract"] == "Efficiency > 90% & lower cost."
    assert cs_hit["pages"] == "1–14"

    up = search.unpaywall_lookup("10.1000/oa-html")
    assert up["title"] == "Marine & Coastal Policy"


# ---------------------------------------------------------------------------
# 3. Byte-identical PDF deduplication in downloads.py
# ---------------------------------------------------------------------------


def test_downloads_deduplicate_byte_identical_pdfs_and_keep_suffix_for_distinct_bytes(
    workspace: Path,
) -> None:
    del workspace
    seq = open_sequence()
    pdf_v1 = _minimal_pdf("Version one of the study.")
    pdf_v2 = _minimal_pdf("Version two with different bytes.")

    # First download writes 10.1_dup.pdf
    r1 = run_downloads(
        seq,
        [{"url": "https://a.example.org/paper.pdf", "doi": "10.1/dup", "title": "Paper V1"}],
        fetch=lambda _url: (200, "application/pdf", pdf_v1),
        now=T0,
    )
    assert r1["ok"] is True
    assert [p["path"] for p in r1["papers"]] == [f"uploads/{ESSAY}/10.1_dup.pdf"]

    # Second URL with identical bytes reuses 10.1_dup.pdf (no -2.pdf created)
    r2 = run_downloads(
        seq,
        [
            {
                "url": "https://b.example.org/mirror.pdf",
                "doi": "10.1/dup",
                "title": "Paper V1 mirror",
            }
        ],
        fetch=lambda _url: (200, "application/pdf", pdf_v1),
        now=T0,
    )
    assert r2["ok"] is True
    assert [p["path"] for p in r2["papers"]] == [
        f"uploads/{ESSAY}/10.1_dup.pdf",
        f"uploads/{ESSAY}/10.1_dup.pdf",
    ]
    assert sorted(p.name for p in uploads_dir(seq).glob("*.pdf")) == ["10.1_dup.pdf"]

    # Third URL with DIFFERENT bytes creates 10.1_dup-2.pdf
    r3 = run_downloads(
        seq,
        [{"url": "https://c.example.org/revised.pdf", "doi": "10.1/dup", "title": "Paper V2"}],
        fetch=lambda _url: (200, "application/pdf", pdf_v2),
        now=T0,
    )
    assert r3["ok"] is True
    assert r3["papers"][-1]["path"] == f"uploads/{ESSAY}/10.1_dup-2.pdf"
    assert sorted(p.name for p in uploads_dir(seq).glob("*.pdf")) == [
        "10.1_dup-2.pdf",
        "10.1_dup.pdf",
    ]

    # Fourth URL matching bytes of sibling 10.1_dup-2.pdf reuses 10.1_dup-2.pdf (no -3.pdf)
    r4 = run_downloads(
        seq,
        [
            {
                "url": "https://d.example.org/revised-mirror.pdf",
                "doi": "10.1/dup",
                "title": "Paper V2 mirror",
            }
        ],
        fetch=lambda _url: (200, "application/pdf", pdf_v2),
        now=T0,
    )
    assert r4["ok"] is True
    assert r4["papers"][-1]["path"] == f"uploads/{ESSAY}/10.1_dup-2.pdf"
    assert sorted(p.name for p in uploads_dir(seq).glob("*.pdf")) == [
        "10.1_dup-2.pdf",
        "10.1_dup.pdf",
    ]


# ---------------------------------------------------------------------------
# 4. Already-downloaded filtering in downloads.py / download_state.py
# ---------------------------------------------------------------------------


def test_leftover_addresses_skips_already_downloaded_by_doi_pdf_files_and_uploads(
    workspace: Path,
) -> None:
    seq = open_sequence()
    plant_gathered_source(seq)
    confirm_download_words(seq, "Chokepoints crude freight maritime")

    # Plant an uploaded PDF on disk whose filename matches 10.1000/on-disk
    up = uploads_dir(seq)
    up.mkdir(parents=True, exist_ok=True)
    (up / "10.1000_on-disk.pdf").write_bytes(_minimal_pdf("Already on disk."))
    (up / "direct-name.pdf").write_bytes(_minimal_pdf("Already on disk by filename."))

    # Write search-results.json with pdf_files, downloads.papers, and unpaywall candidates
    card = {
        "pdf_files": [
            {
                "locator": f"uploads/{ESSAY}/10.1000_in-pdf-files.pdf",
                "doi": "10.1000/in-pdf-files",
                "title": "Chokepoints crude in pdf files",
            }
        ],
        "downloads": {
            "papers": [
                {
                    "url": "https://oa.example.org/already.pdf",
                    "path": f"uploads/{ESSAY}/10.1000_in-downloads.pdf",
                    "doi": "10.1000/in-downloads",
                    "title": "Chokepoints crude in downloads",
                    "bucket": "paper",
                }
            ]
        },
        "unpaywall": [
            # Same DOI as pdf_files (different URL and uppercase/prefix DOI) -> skip
            {
                "doi": "https://doi.org/10.1000/IN-PDF-FILES",
                "oa_url": "https://alt.example.org/a.pdf",
            },
            # Same DOI as downloads.papers (different URL) -> skip
            {"doi": "10.1000/in-downloads", "oa_url": "https://alt.example.org/b.pdf"},
            # Filename matches existing uploads/<module>/10.1000_on-disk.pdf -> skip
            {"doi": "10.1000/on-disk", "oa_url": "https://alt.example.org/c.pdf"},
            # URL basename matches existing uploads/<module>/direct-name.pdf -> skip
            {"doi": "10.1000/other-doi", "oa_url": "https://alt.example.org/direct-name.pdf"},
            # Truly missing leftover -> KEEP
            {"doi": "10.1000/still-missing", "oa_url": "https://alt.example.org/still-missing.pdf"},
        ],
    }
    (work_dir(seq) / "search-results.json").write_text(json.dumps(card, indent=2), encoding="utf-8")

    # Ensure bibliography/research sources match the shortlist words for all rows
    state = load_state(seq)
    state["research"]["summary"]["sources"] = [
        {
            "id": f"s-{i}",
            "doi": doi,
            "url": url,
            "title": f"Chokepoints crude maritime paper {i}",
        }
        for i, (doi, url) in enumerate(
            [
                ("10.1000/in-pdf-files", "https://alt.example.org/a.pdf"),
                ("10.1000/in-downloads", "https://alt.example.org/b.pdf"),
                ("10.1000/on-disk", "https://alt.example.org/c.pdf"),
                ("10.1000/other-doi", "https://alt.example.org/direct-name.pdf"),
                ("10.1000/still-missing", "https://alt.example.org/still-missing.pdf"),
            ],
            start=1,
        )
    ]
    save_state(seq, state)

    rows = leftover_addresses(seq)
    assert [row["url"] for row in rows] == ["https://alt.example.org/still-missing.pdf"]
    assert rows[0]["doi"] == "10.1000/still-missing"


# ---------------------------------------------------------------------------
# 5. Consensus quota-cap 429 handling in safe_url.py and search.py
# ---------------------------------------------------------------------------


def test_safe_url_429_quota_cap_does_not_retry_and_preserves_ordinary_429_retries(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del workspace
    _public_dns(monkeypatch)

    # Case A: HTTPError 429 with hard_cap_reached returns immediately with zero retries/sleeps
    clock = _FakeClock()
    calls = {"n": 0}
    quota_payload = (
        b'{"error": "hard_cap_reached", '
        b'"message": "Billing-period usage cap reached for this API plan."}'
    )

    def quota_http_error(request: Any, timeout: float) -> Any:
        del timeout
        calls["n"] += 1
        raise urllib.error.HTTPError(
            request.full_url,
            429,
            "Too Many Requests",
            {"Content-Type": "application/json"},
            io.BytesIO(quota_payload),
        )

    resp = safe_url.open_url(
        "https://api.consensus.app/v1/search?query=test",
        max_bytes=4096,
        transport=quota_http_error,
        clock=clock,
    )
    assert resp.status == 429
    assert resp.read() == quota_payload
    assert calls["n"] == 1
    assert clock.slept == []

    # Case B: Raw response 429 with billing usage cap also returns immediately with zero retries
    clock2 = _FakeClock()
    calls2 = {"n": 0}

    class _Raw429:
        status = 429
        headers: ClassVar[dict[str, str]] = {"Content-Type": "application/json"}

        def __init__(self, body: bytes) -> None:
            self._buf = io.BytesIO(body)
            self.closed = False

        def read(self, size: int = -1) -> bytes:
            return self._buf.read(size)

        def close(self) -> None:
            self.closed = True

    raw_obj = _Raw429(b'{"detail": "hard_cap_reached"}')

    def quota_raw(request: Any, timeout: float) -> Any:
        del request, timeout
        calls2["n"] += 1
        return raw_obj

    resp2 = safe_url.open_url(
        "https://api.consensus.app/v1/search?query=test",
        max_bytes=4096,
        transport=quota_raw,
        clock=clock2,
    )
    assert resp2.status == 429
    assert calls2["n"] == 1
    assert clock2.slept == []
    assert raw_obj.closed is True

    # Case C: Ordinary 429 rate limit STILL retries 3 times and raises GaveUp(RATE_COPY)
    clock3 = _FakeClock()
    calls3 = {"n": 0}

    def ordinary_429(request: Any, timeout: float) -> Any:
        del timeout
        calls3["n"] += 1
        raise urllib.error.HTTPError(
            request.full_url,
            429,
            "Too Many Requests",
            {"Content-Type": "text/plain"},
            io.BytesIO(b"Too many requests, slow down"),
        )

    with pytest.raises(safe_url.GaveUp) as caught:
        safe_url.open_url(
            "https://api.consensus.app/v1/search?query=test",
            max_bytes=4096,
            transport=ordinary_429,
            clock=clock3,
        )
    assert str(caught.value) == safe_url.RATE_COPY
    assert calls3["n"] == safe_url.READ_ATTEMPTS
    assert len(clock3.slept) == safe_url.READ_ATTEMPTS - 1


def test_consensus_quota_cap_429_redacts_secrets_and_short_circuits_remaining_slots(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del workspace
    _public_dns(monkeypatch)
    secret_key = "cs-secret-token-xyz987654"
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", secret_key)
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr(search, "unpaywall_email", lambda: None)

    question = "How do maritime chokepoints shape global energy security?"
    smaller = [
        "How do strait closures affect freight rates?",
        "What strategic reserves buffer oil shocks?",
        "How does LNG rerouting affect Europe?",
    ]
    seq = open_sequence()
    confirm_download_words(seq, question)

    cs_calls: list[str] = []
    oa_calls: list[str] = []

    def fake_open(request: Any, timeout: float) -> Any:
        del timeout
        parsed = urlparse(request.full_url)
        host = (parsed.hostname or "").casefold()
        if host == "api.consensus.app":
            cs_calls.append(request.full_url)
            body = json.dumps(
                {
                    "error": "hard_cap_reached",
                    "message": f"Billing-period usage cap reached for key {secret_key}.",
                }
            ).encode("utf-8")
            raise urllib.error.HTTPError(
                request.full_url,
                429,
                "Too Many Requests",
                {"Content-Type": "application/json"},
                io.BytesIO(body),
            )
        if host == "api.openalex.org":
            query = parse_qs(parsed.query).get("search", [""])[0]
            oa_calls.append(query)
            payload = json.dumps(
                {
                    "results": [
                        {
                            "title": f"OA Hit for {query}",
                            "publication_year": 2023,
                            "doi": f"https://doi.org/10.1000/oa-{len(oa_calls)}",
                            "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                        }
                    ]
                }
            ).encode("utf-8")

            class _OkRaw:
                status = 200
                headers: ClassVar[dict[str, str]] = {"Content-Type": "application/json"}

                def __init__(self, data: bytes) -> None:
                    self._buf = io.BytesIO(data)

                def read(self, size: int = -1) -> bytes:
                    return self._buf.read(size)

                def close(self) -> None:
                    pass

            return _OkRaw(payload)
        raise AssertionError(f"Unexpected URL: {request.full_url}")

    monkeypatch.setattr(safe_url, "_open", fake_open)

    preview = essay_dig(seq, question, "preview", smallerQuestions=smaller)
    assert preview["ok"] is True

    # Consensus hit ONCE total (no 429 retries, and skipped on remaining 3 slots)
    assert len(cs_calls) == 1
    # OpenAlex ran normally across all 4 slots
    assert len(oa_calls) == 4
    assert len(preview["card"]["openalex"]["hits"]) == 4

    # Consensus refusal surfaces HTTP 429 and plain-English quota detail with secret redacted
    refused = preview["card"]["consensus"]["refused"]
    assert refused["status"] == 429
    assert "cap" in refused["detail"].casefold() or "quota" in refused["detail"].casefold()
    assert secret_key not in json.dumps(preview)

    # Every slot records the same quota refusal
    slots = preview["card"]["questions"]
    assert len(slots) == 4
    for slot in slots:
        assert slot["consensus"]["refused"] == refused


# ---------------------------------------------------------------------------
# 7. Duplicate-DOI metadata merge in PREVIEW -> SAVE relevance filtering
# ---------------------------------------------------------------------------


def test_filter_candidates_merges_duplicate_doi_metadata_and_preserves_pdf_across_preview_save(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import copy

    from essay_writer.domain.source_relevance import RelevanceContext

    del workspace
    ctx = RelevanceContext(
        question="How do maritime chokepoints affect global crude freight security?",
        skip_off_topic=True,
        max_downloads=5,
    )

    # 1. Direct unit test: OpenAlex supplies pdf_url with generic title & no abstract;
    # Consensus supplies abstract, primary_topic, cited_by_count, decision with no pdf_url.
    card: dict[str, Any] = {
        "openalex": {
            "called": True,
            "hits": [
                {
                    "title": "Evidence from recent datasets",
                    "year": 2024,
                    "doi": "10.1000/split-meta",
                    "pdf_url": "https://repo.example.org/split-meta.pdf",
                },
                {
                    "title": "Longitudinal findings in international shipping",
                    "year": 2023,
                    "doi": "10.1000/snippet-only",
                    "pdf_url": "https://repo.example.org/snippet-only.pdf",
                },
                {
                    "title": "Comparative logistics overview",
                    "year": 2022,
                    "doi": "10.1000/oa-then-pdf",
                    "oa_url": "https://repo.example.org/oa-landing",
                },
                {
                    "title": "Comparative logistics overview",
                    "year": 2022,
                    "doi": "https://doi.org/10.1000/OA-THEN-PDF",
                    "pdf_url": "https://repo.example.org/oa-then-pdf.pdf",
                },
            ],
        },
        "consensus": {
            "called": True,
            "hits": [
                {
                    "title": "Evidence from recent datasets",
                    "year": 2024,
                    "doi": "https://doi.org/10.1000/SPLIT-META",
                    "abstract": (
                        "Empirical study of maritime chokepoints, crude tanker rerouting, "
                        "and global freight security shocks."
                    ),
                    "primary_topic": "Maritime Economics",
                    "cited_by_count": 84,
                    "decision": {
                        "band": "strong",
                        "study_type": "empirical_study",
                        "demoted": False,
                        "check_needed": False,
                        "reason": "Direct maritime chokepoint freight security study.",
                    },
                },
                {
                    "title": "Longitudinal findings in international shipping",
                    "year": 2023,
                    "doi": "10.1000/snippet-only",
                    "abstract_snippet": (
                        "Evaluates maritime chokepoints and crude freight security disruptions."
                    ),
                },
                {
                    "title": "Comparative logistics overview",
                    "year": 2022,
                    "doi": "10.1000/oa-then-pdf",
                    "abstract": "Maritime chokepoints disrupt global crude freight security.",
                },
            ],
        },
        "unpaywall": [],
    }
    candidates = [
        {
            "url": "https://repo.example.org/split-meta.pdf",
            "doi": "10.1000/split-meta",
            "title": "Evidence from recent datasets",
        },
        {
            "url": "https://repo.example.org/snippet-only.pdf",
            "doi": "10.1000/snippet-only",
            "title": "Longitudinal findings in international shipping",
        },
        {
            "url": "https://repo.example.org/oa-landing",
            "doi": "10.1000/oa-then-pdf",
            "title": "Comparative logistics overview",
        },
        {
            "url": "https://repo.example.org/oa-then-pdf.pdf",
            "doi": "10.1000/oa-then-pdf",
            "title": "Comparative logistics overview",
        },
    ]

    card_before = copy.deepcopy(card)
    candidates_before = copy.deepcopy(candidates)

    filtered = search._filter_candidates_for_relevance(card, candidates, ctx)

    # Caller dicts must never be mutated.
    assert card == card_before
    assert candidates == candidates_before

    by_doi_urls = {row["doi"]: row["url"] for row in filtered}
    assert by_doi_urls["10.1000/split-meta"] == "https://repo.example.org/split-meta.pdf"
    assert by_doi_urls["10.1000/snippet-only"] == "https://repo.example.org/snippet-only.pdf"
    # Higher-priority pdf_url is preserved over oa_url for the same DOI.
    assert by_doi_urls["10.1000/oa-then-pdf"] == "https://repo.example.org/oa-then-pdf.pdf"

    # 2. End-to-end PREVIEW -> SAVE test: PDF approved in PREVIEW via Consensus abstract
    # must actually be downloaded in SAVE instead of being dropped.
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", "test-consensus-merge-key")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr(search, "unpaywall_email", lambda: None)

    seq = open_sequence()
    confirm_download_words(seq, ctx.question)
    pdf_bytes = _minimal_pdf("Maritime chokepoints crude freight security findings.")

    def fake_get_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
        del headers
        host = (urlparse(url).hostname or "").casefold()
        if host == "api.openalex.org":
            return {
                "results": [
                    {
                        "title": "Evidence from recent datasets",
                        "publication_year": 2024,
                        "doi": "https://doi.org/10.1000/e2e-split",
                        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
                        "best_oa_location": {"pdf_url": "https://repo.example.org/e2e-split.pdf"},
                    }
                ]
            }
        if host == "api.consensus.app":
            return {
                "plan": "free",
                "results": [
                    {
                        "title": "Evidence from recent datasets",
                        "publish_year": 2024,
                        "doi": "10.1000/e2e-split",
                        "authors": ["Ada Lovelace"],
                        "abstract": (
                            "Maritime chokepoints directly threaten global crude freight security "
                            "and tanker insurance markets."
                        ),
                    }
                ],
            }
        return {"results": []}

    fetched_urls: list[str] = []

    def fake_fetch(url: str) -> tuple[int, str | None, bytes]:
        fetched_urls.append(url)
        return 200, "application/pdf", pdf_bytes

    monkeypatch.setattr(search, "_get_json", fake_get_json)
    monkeypatch.setattr(downloads, "fetch_url", fake_fetch)

    preview = essay_dig(seq, "maritime chokepoints", "preview", relevance_context=ctx)
    assert preview["ok"] is True
    summary_dois = {item["doi"] for item in preview.get("candidate_summary", [])}
    assert "10.1000/e2e-split" in summary_dois

    saved = essay_dig(
        seq,
        "maritime chokepoints",
        "save",
        previewFingerprint=preview["previewFingerprint"],
        relevance_context=ctx,
    )
    assert saved["ok"] is True and saved["stored"] is True
    assert fetched_urls == ["https://repo.example.org/e2e-split.pdf"]
    assert any(row.get("doi") == "10.1000/e2e-split" for row in saved.get("pdf_files", []))


def test_dirty_registry_payloads_unicode_cjk_dedup_and_record_path_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import unicodedata

    from essay_writer.research import resolvers, saved_sources, sources

    # 1. Dirty JSON types never crash resolvers or search markdown
    assert resolvers._exact_crossref_title({"title": 123}, "Study") is False
    assert resolvers._exact_crossref_title({"title": {"bad": 1}}, "Study") is False
    assert resolvers._exact_crossref_title({"title": [None, "Clean Study"]}, "Clean Study") is True
    assert resolvers.crossref_lookup("Study", fetch=lambda _q: {"message": {"items": 42}}) is None
    from helpers import json_url_response

    from essay_writer.research import safe_url

    monkeypatch.setattr(
        resolvers, "_lookup_json", lambda _url: {"results": {"bad": 1}, "values": 42}
    )
    monkeypatch.setattr(
        safe_url,
        "open_url",
        lambda url, **_kw: json_url_response(url, {"results": {"bad": 1}, "values": 42}),
    )
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    assert resolvers.openalex_lookup("Study") is None
    assert resolvers.doi_org_lookup("10.1000/valid") is None

    md = search._card_markdown(
        "q",
        "MOD1004AA-1",
        {
            "openalex": {"hits": []},
            "consensus": {"called": False, "hits": [], "remind": None},
            "unpaywall": [],
        },
    )
    assert "# Dig card" in md

    # 2. Dirty year / authors / negative abstract spots / double-prefixed Crossref DOI
    hit_dirty = search._hit(
        "Effect of <jats:italic>in vivo</jats:italic> CO<sub>2</sub>",
        "2023-05-01",
        "10.1000/dirty",
        [{"given": None, "family": "Müller"}],
        "openalex",
    )
    assert hit_dirty is not None
    assert hit_dirty["title"] == "Effect of in vivo CO2"
    assert hit_dirty["year"] == "2023"
    assert hit_dirty["authors"] == ["Müller"]
    bad_yr = search._hit("Bad Year", "²⁰²³", None, "Alice Smith", "consensus")
    assert bad_yr is not None and "year" not in bad_yr and bad_yr["authors"] == ["Alice Smith"]
    assert "year" not in (search._hit("Zero Year", 0, None, "Alice Smith", "consensus") or {})
    assert (
        openalex_parse.openalex_abstract_from_index({"bad": [-1], "Alpha": [0], "beta": [1]})
        == "Alpha beta"
    )

    cr_prefixed = resolvers._record_from_crossref_message(
        {"DOI": "https://doi.org/10.1038/ABC.", "title": [None, "JATS <scp>RNA</scp> &amp; Study"]}
    )
    assert cr_prefixed["doi"] == "10.1038/abc"
    assert cr_prefixed["url"] == "https://doi.org/10.1038/abc"
    assert cr_prefixed["title"] == "JATS RNA & Study"

    # 3. Unicode NFC/NFD, Nordic Østergaard, CJK work_key preservation, and cross-registry dedup
    r_nfc = {
        "title": unicodedata.normalize("NFC", "Análisis de Energía"),
        "year": 2023,
        "authors": [unicodedata.normalize("NFC", "García-López, María")],
    }
    r_nfd = {
        "title": unicodedata.normalize("NFD", "Análisis de Energía"),
        "year": 2023,
        "authors": [unicodedata.normalize("NFD", "García-López, María")],
    }
    assert len(sources.distinct_works([r_nfc, r_nfd])) == 1
    assert sources.stable_source_id(r_nfc) == sources.stable_source_id(r_nfd)
    assert "ostergaard" in sources.fold_piece("Søren Østergaard")

    cjk_work = {"title": "人工智能政策研究", "year": 2024, "authors": ["张伟"]}
    assert sources.work_key(cjk_work) is not None
    assert sources.stable_source_id(cjk_work).startswith("work:")

    # 4. Consecutive no-DOI abstract saves never overwrite, and source-record paths stay collision-free
    app_root = tmp_path / "app"
    seq_id = "MOD1004AA-1"
    (app_root / "Essay-writer" / "MOD1004AA" / "versions" / "1").mkdir(parents=True)
    (app_root / "uploads" / "MOD1004AA").mkdir(parents=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(app_root))
    from essay_writer.workspace.paths import bind_workspace_root

    bind_workspace_root(app_root)
    try:
        c1 = {
            "openalex": {
                "called": True,
                "hits": [{"title": "Alpha Paper", "abstract": "Alpha study."}],
            },
            "consensus": {"called": False, "hits": []},
            "unpaywall": [],
        }
        c2 = {
            "openalex": {
                "called": True,
                "hits": [{"title": "Beta Paper", "abstract": "Beta study."}],
            },
            "consensus": {"called": False, "hits": []},
            "unpaywall": [],
        }
        s1 = search._save_lookup_abstracts(seq_id, c1, set())
        s2 = search._save_lookup_abstracts(seq_id, c2, set())
        assert s1[0]["locator"] != s2[0]["locator"]

        p_underscore = saved_sources._source_record_path(seq_id, "doi:10.1234/a_b")
        p_slash = saved_sources._source_record_path(seq_id, "doi:10.1234/a/b")
        assert p_underscore is not None and p_slash is not None and p_underscore != p_slash
        assert saved_sources._source_record_path(seq_id, "doi:10.1234/bad\x00id") is None

        cjk_a = "研" * 70
        cjk_b = "研" * 71
        stem_a = sources.safe_source_record_stem(cjk_a)
        stem_b = sources.safe_source_record_stem(cjk_b)
        assert stem_a is not None and stem_b is not None
        assert stem_a != stem_b
        assert len(stem_a.encode("utf-8")) <= 180
        assert len(stem_b.encode("utf-8")) <= 180
    finally:
        bind_workspace_root(None)


def test_search_cards_reexports_and_card_formatting_invariants(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import search_cards

    del workspace
    assert search._card_markdown is search_cards.card_markdown
    assert search._build_floor_card is search_cards.build_floor_card
    assert search._dig_reply is search_cards.dig_reply
    assert search._card_hits_for_summary is search_cards.card_hits_for_summary

    slot = {
        "question": "How do ports shape trade?",
        "role": "confirmed",
        "openalex": {
            "called": True,
            "next_cursor": "next-1",
            "hits": [
                {
                    "title": "Port Governance",
                    "year": "2024",
                    "doi": "10.1000/port",
                    "authors": ["Ada Lovelace"],
                    "abstract": "Drop from compact slot",
                    "oa_url": "https://oa.example.org/port.pdf",
                }
            ],
        },
        "consensus": {
            "called": False,
            "tier": None,
            "hits": [],
            "pagination": "Single page",
        },
        "unpaywall": [
            {
                "doi": "10.1000/port",
                "oa_url": "https://up.example.org/port.pdf",
                "title": "Port Governance",
            }
        ],
        "crossref": {"called": False, "note": "none"},
        "gaps": [],
        "unpaywall_skipped": "no-email",
    }
    compact = search_cards.compact_question_slot(slot)
    assert compact["openalex"]["next_cursor"] == "next-1"
    assert "abstract" not in compact["openalex"]["hits"][0]
    assert "oa_url" not in compact["openalex"]["hits"][0]
    assert compact["unpaywall"] == [{"doi": "10.1000/port"}]
    assert compact["unpaywall_skipped"] == "no-email"

    card: dict[str, Any] = {
        "openalex": {
            "called": True,
            "hits": [
                {
                    "title": "Port Governance",
                    "year": "2024",
                    "doi": "10.1000/port",
                    "abstract": "Full abstract text",
                },
                {
                    "title": "Retracted Port Paper",
                    "year": "2020",
                    "doi": "10.1000/retracted",
                    "retracted": True,
                },
            ],
        },
        "consensus": {
            "called": True,
            "switch": "on",
            "enabled": True,
            "key_present": True,
            "tier": "free",
            "remind": "",
            "refused": {"status": 429, "detail": "Quota reached"},
            "hits": [],
        },
        "unpaywall": [
            {
                "doi": "https://doi.org/10.1000/PORT",
                "oa_url": "https://up.example.org/port.pdf",
                "oa_urls": ["https://mirror.example.org/port.pdf"],
            },
            {
                "doi": "10.1000/retracted",
                "oa_url": "https://up.example.org/retracted.pdf",
            },
            {"doi": "10.1000/skip", "skipped": "no-email"},
            {"doi": "10.1000/ref", "refused": {"status": 500, "detail": "Down"}},
        ],
        "questions": [compact],
        "gather": {"note": "Found 1 official source."},
    }
    md = search_cards.card_markdown("ports trade", "MOD1004AA-1", card)
    assert "# Dig card" in md
    assert "Port Governance (2024). https://doi.org/10.1000/port" in md
    assert "[RETRACTED — excluded; do not cite]" in md
    assert "Consensus refused the look-up. HTTP 429: Quota reached" in md
    assert "- 10.1000/skip: skipped, no email." in md
    assert "- 10.1000/ref: the look-up was refused. Down" in md
    assert "Found 1 official source." in md

    preview_reply = search_cards.dig_reply("MOD1004AA-1", "ports trade", "preview", card)
    assert preview_reply["card"]["openalex"]["hits"][0]["abstract"] == "Full abstract text"
    assert "HTTP 429: Quota reached" in preview_reply["lookup_note"]
    assert preview_reply["gather_note"] == "Found 1 official source."

    save_reply = search_cards.dig_reply("MOD1004AA-1", "ports trade", "save", card)
    assert "abstract" not in save_reply["card"]["openalex"]["hits"][0]

    summary_hits = search_cards.card_hits_for_summary(card)
    assert [hit["doi"] for hit in summary_hits] == ["10.1000/port"]
    assert summary_hits[0]["oa_url"] == "https://up.example.org/port.pdf"
    assert summary_hits[0]["oa_urls"] == [
        "https://up.example.org/port.pdf",
        "https://mirror.example.org/port.pdf",
    ]

    seq = open_sequence()
    confirm_download_words(seq, "How do ports shape trade?")
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(search, "unpaywall_email", lambda: None)
    monkeypatch.setattr(
        search.setup_store,
        "consensus_status",
        lambda: {"switch": "off", "enabled": False, "key_present": False, "remind": ""},
    )
    monkeypatch.setattr(
        search,
        "openalex_search",
        lambda query, cursor=None: {
            "called": True,
            "hits": [
                {
                    "title": "Port Trade Evidence",
                    "year": "2024",
                    "doi": "10.1000/port-trade",
                    "authors": ["Ada Lovelace"],
                    "source": "openalex",
                }
            ],
        },
    )
    built = search_cards.build_floor_card("How do ports shape trade?", seq, gather_floor=1)
    assert built["gather"]["met"] is True
    assert built["openalex"]["hits"][0]["doi"] == "10.1000/port-trade"
    assert "abstract" not in built["questions"][0]["openalex"]["hits"][0]


@pytest.mark.parametrize("mode", ["off", "fixture", "weird"])
def test_search_fails_closed_on_all_non_live_modes(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", "cs-secret-12345")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "reader@example.com")

    def _forbid(*_a: Any, **_k: Any) -> Any:
        raise AssertionError(f"open_url must not run in mode={mode!r}")

    monkeypatch.setattr(search.safe_url, "open_url", _forbid)
    assert search.openalex_search("ports")["skipped"] == "resolvers-off"
    assert search.consensus_search("ports")["skipped"] == "resolvers-off"
    assert search.unpaywall_lookup("10.1000/a")["skipped"] == "resolvers-off"
    with pytest.raises(search.LookupRefused):
        search._get_json("https://api.openalex.org/works?search=ports")
    slot = search._new_question_slot("ports", "confirmed")
    slot["openalex"]["hits"] = [{"title": "Port", "doi": "10.1000/a"}]
    search._remember_unpaywall_slots([slot], set())
    assert slot["unpaywall"] == [{"called": False, "skipped": "resolvers-off", "doi": "10.1000/a"}]


def test_search_url_hardening_boundary_redaction_title_cap_and_unpaywall_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from essay_writer.research import safe_url
    from essay_writer.research.registry_parse import MAX_REGISTRY_TITLE_CHARS
    from essay_writer.research.search_helpers import MAX_ABSTRACT_CHARS

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("ESSAY_WRITER_CONSENSUS", "1")
    monkeypatch.setenv("CONSENSUS_API_KEY", "cs+key/998877")
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "reader@example.com")

    # _clean_remote_url matches openalex_parse._is_safe_oa_url (+ BiDi).
    for bad in (
        "javascript:alert(1)",
        "ftp://example.org/file.pdf",
        "https://user:pass@example.org/file.pdf",
        "https://example.org/\nfile.pdf",
        "https://example.org/\u202efile.pdf",
        "https://example.org/" + ("a" * safe_url.MAX_URL_LENGTH),
        "https://example.org/p?k=cs%2Bkey%2F998877",
        "https://example.org/p?k=cs+key/998877",
        "https://example.org/p?contact=alice@example.org",
    ):
        assert search._clean_remote_url(bad) is None, bad
    assert search._clean_remote_url("https://example.org/paper.pdf") == (
        "https://example.org/paper.pdf"
    )

    # _refusal_detail passes the full untruncated error string to _redact_remote_detail.
    secret = "cs+key/998877"
    error_text = ("x" * 4092) + secret + " tail"
    seen_redact: list[str] = []
    real_redact = search._redact_remote_detail

    def _spy_redact(text: str) -> str:
        seen_redact.append(text)
        return real_redact(text)

    monkeypatch.setattr(search, "_redact_remote_detail", _spy_redact)
    detail = search._refusal_detail(400, json.dumps({"detail": error_text}).encode("utf-8"))
    assert seen_redact == [error_text]
    assert "cs+key" not in detail and len(detail) <= 200

    # consensus_search redacts secrets straddling MAX_ABSTRACT_CHARS BEFORE slicing.
    boundary_abs = ("a" * (MAX_ABSTRACT_CHARS - 5)) + secret + " tail"
    monkeypatch.setattr(
        search,
        "_get_json",
        lambda _url, _hdrs=None: {
            "plan": "free",
            "results": [
                {
                    "title": "Boundary Paper",
                    "publish_year": 2024,
                    "doi": "10.1000/bound",
                    "authors": ["Ada"],
                    "abstract": boundary_abs,
                }
            ],
        },
    )
    cs_res = search.consensus_search("boundary")
    got_abs = cs_res["hits"][0]["abstract"]
    assert "cs+" not in got_abs
    assert len(got_abs) == MAX_ABSTRACT_CHARS

    # unpaywall_lookup caps title to MAX_REGISTRY_TITLE_CHARS after redaction.
    long_title = ("T" * (MAX_REGISTRY_TITLE_CHARS - 4)) + secret + " end"
    monkeypatch.setattr(
        search,
        "_get_json",
        lambda _url, _hdrs=None: {"title": long_title, "year": 2024},
    )
    up_res = search.unpaywall_lookup("10.1000/bound")
    assert len(up_res["title"]) == MAX_REGISTRY_TITLE_CHARS
    assert "cs+" not in up_res["title"]

    # _slots_over_budget includes item_slot["unpaywall"] string/list sizes.
    slot = search._new_question_slot("budget", "confirmed")
    slot["unpaywall"] = [{"oa_urls": ["x" * (search.MAX_FLOOR_CARD_BYTES + 1)]}]
    assert search._slots_over_budget([slot]) is True
