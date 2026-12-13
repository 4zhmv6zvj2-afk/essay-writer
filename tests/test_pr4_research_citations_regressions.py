"""Regression tests for PR 4 (research/ & citations/ P0 fixes)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from helpers import open_sequence, store_confirmed_question, write_upload

from essay_writer.citations import annotation_prose, cite_open, not_in_sources
from essay_writer.citations.citation_limits import (
    apply_body_cites,
    load_record,
    withhold_body_cites,
)
from essay_writer.research import (
    download_state,
    downloads,
    min_sources,
    resolvers,
    safe_url,
    saved_sources,
    search,
    search_state,
    sources,
)
from essay_writer.workspace.paths import uploads_dir, work_dir
from essay_writer.workspace.state import load_state, save_state


def _escape_pdf(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _make_pdf(pages: list[str]) -> bytes:
    """Minimal multi-page PDF with one content stream per page."""
    chunks = [b"%PDF-1.4\n", b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"]
    page_ids: list[int] = []
    next_id = 3
    body_objs: list[bytes] = []
    for page_text in pages:
        content_id = next_id
        page_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        lines = [line for line in page_text.splitlines() if line]
        ops = " ".join(f"({_escape_pdf(line)}) Tj" for line in lines)
        stream = f"BT /F1 12 Tf 72 720 Td {ops} ET".encode("latin-1", errors="ignore")
        content = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        body_objs.append(f"{content_id} 0 obj\n".encode() + content + b"\nendobj\n")
        body_objs.append(
            f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R /Contents {content_id} 0 R >>\nendobj\n".encode()
        )
    kids = " ".join(f"{pid} 0 R" for pid in page_ids).encode()
    chunks.append(
        b"2 0 obj\n<< /Type /Pages /Kids ["
        + kids
        + b"] /Count "
        + str(len(page_ids)).encode()
        + b" >>\nendobj\n"
    )
    chunks.extend(body_objs)
    chunks.append(b"%%EOF\n")
    return b"".join(chunks)


def _write_note(seq: str, filename: str, body: str = "Fit: supports the argument.\n") -> str:
    path = saved_sources.review_dir(seq) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return (
        f"Essay-writer/{seq.split('-')[0]}/versions/{seq.split('-')[1]}/output/reviews/{filename}"
    )


# ----------------------------------------------------------------
# 1. Joint-state sync on _enrich_frozen degraded-field repair
# ----------------------------------------------------------------


def test_enrich_frozen_degraded_repair_syncs_sibling_records_and_unblocks_stage5(workspace):
    module = "SYN4001AA"
    seq = open_sequence(module)
    write_upload(workspace, essay_id=module, name="smith.md", text="Smith et al. (2022) study.\n")
    note_rel = _write_note(seq, "smith-2022.md")
    initial = {
        "id": "doi:10.1000/repair-sync",
        "locator": f"uploads/{module}/smith.md",
        "author": "Smith et al.",
        "year": "2022",
        "title": "Maritime\nChokepoints",
        "doi": "10.1000/repair-sync",
    }
    first = saved_sources.receive_sources(seq, [initial], {initial["id"]: note_rel})
    assert first["entries"][0]["usable"] is True
    assert first["entries"][0]["conflict"] == ""

    # Confirm sibling records on disk carry the degraded values.
    src_rec = work_dir(seq) / "output" / "source-records" / "doi:10.1000_repair-sync.record.json"
    note_rec = saved_sources.review_dir(seq) / "smith-2022.record.json"
    assert json.loads(src_rec.read_text(encoding="utf-8"))["author"] == "Smith et al."
    assert json.loads(note_rec.read_text(encoding="utf-8"))["title"] == "Maritime\nChokepoints"

    # Second supply repairs both degraded author (et al.) and degraded newline title.
    repaired = {
        "id": "doi:10.1000/repair-sync",
        "locator": f"uploads/{module}/smith.md",
        "author": "Smith, A., Jones, B. and Lee, C.",
        "year": "2022",
        "title": "Maritime Chokepoints and Energy Security",
        "doi": "10.1000/repair-sync",
        "field_sources": {"author": "lookup", "title": "lookup"},
    }
    saved_sources.receive_sources(seq, [repaired], {repaired["id"]: note_rel})

    loaded = saved_sources.load_citation_list(seq)
    entry = loaded["entries"][0]
    assert entry["author"] == "Smith, A., Jones, B. and Lee, C."
    assert entry["title"] == "Maritime Chokepoints and Energy Security"
    assert entry["usable"] is True
    assert entry["conflict"] == ""
    assert saved_sources.first_write_block(seq) is None

    # Both sibling records were updated in sync.
    assert (
        json.loads(src_rec.read_text(encoding="utf-8"))["author"]
        == "Smith, A., Jones, B. and Lee, C."
    )
    assert (
        json.loads(note_rec.read_text(encoding="utf-8"))["title"]
        == "Maritime Chokepoints and Energy Security"
    )


def test_enrich_frozen_repair_preserves_external_tampering_conflict_detection(workspace):
    module = "SYN4002AA"
    seq = open_sequence(module)
    write_upload(workspace, essay_id=module, name="smith.md", text="Smith et al. (2022) study.\n")
    note_rel = _write_note(seq, "smith-2022.md")
    initial = {
        "id": "doi:10.1000/tamper-check",
        "locator": f"uploads/{module}/smith.md",
        "author": "Smith et al.",
        "year": "2022",
        "title": "Maritime Chokepoints",
        "doi": "10.1000/tamper-check",
    }
    saved_sources.receive_sources(seq, [initial], {initial["id"]: note_rel})

    # Externally tamper with the note's sibling record to a completely different author.
    note_rec = saved_sources.review_dir(seq) / "smith-2022.record.json"
    tampered = json.loads(note_rec.read_text(encoding="utf-8"))
    tampered["author"] = "Tampered, X."
    note_rec.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

    # Degraded repair must NOT overwrite the externally tampered value; conflict remains surfaced.
    repaired = {
        "id": "doi:10.1000/tamper-check",
        "locator": f"uploads/{module}/smith.md",
        "author": "Smith, A., Jones, B. and Lee, C.",
        "year": "2022",
        "title": "Maritime Chokepoints",
        "doi": "10.1000/tamper-check",
        "field_sources": {"author": "lookup"},
    }
    saved_sources.receive_sources(seq, [repaired], {repaired["id"]: note_rel})

    loaded = saved_sources.load_citation_list(seq)
    entry = loaded["entries"][0]
    assert entry["usable"] is False
    assert entry["conflict"] != ""
    assert json.loads(note_rec.read_text(encoding="utf-8"))["author"] == "Tampered, X."
    blocked = saved_sources.first_write_block(seq)
    assert blocked is not None and blocked["ok"] is False


# ----------------------------------------------------------------
# 2. safe_url redirect SSRF, timeout, UTF-8 & retry fixes
# ----------------------------------------------------------------


class _FakeClock:
    def __init__(self) -> None:
        self.sleeps: list[float] = []
        self._now = 1000.0

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self._now += seconds


def _public_addrinfo(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
    return [(2, 1, 6, "", ("93.184.216.34", port))]


@pytest.mark.parametrize("target_location", ["file:///etc/passwd", "ftp://example.org/pub.pdf"])
def test_safe_url_disallowed_redirect_scheme_raises_blocked_url(monkeypatch, target_location):
    monkeypatch.setattr(safe_url.socket, "getaddrinfo", _public_addrinfo)
    handler = safe_url._GuardedRedirectHandler()
    headers = Message()
    headers["Location"] = target_location
    req = urllib.request.Request("https://example.org/start")

    closed = False

    class _FP:
        def close(self) -> None:
            nonlocal closed
            closed = True

    with pytest.raises(safe_url.BlockedURL):
        handler.http_error_302(req, _FP(), 302, "Found", headers)
    assert closed is True

    # End-to-end through open_url + OpenerDirector: never returns Response(302).
    class _RedirectingHTTPSHandler(urllib.request.BaseHandler):
        def https_open(self, request: urllib.request.Request) -> Any:
            resp = urllib.response.addinfourl(io.BytesIO(b"redirect"), headers, request.full_url)
            resp.code = 302  # type: ignore[attr-defined]
            resp.msg = "Found"  # type: ignore[attr-defined]
            return resp

    opener = urllib.request.OpenerDirector()
    for item in (
        safe_url._GuardedRedirectHandler(),
        _RedirectingHTTPSHandler(),
        urllib.request.HTTPDefaultErrorHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(item)

    with pytest.raises(safe_url.BlockedURL):
        safe_url.open_url(
            "https://example.org/start",
            max_bytes=1024,
            transport=lambda r, t: opener.open(r, timeout=t),
            clock=_FakeClock(),
        )


def test_safe_url_redirect_loop_raises_blocked_url_not_http_error(monkeypatch):
    monkeypatch.setattr(safe_url.socket, "getaddrinfo", _public_addrinfo)
    handler = safe_url._GuardedRedirectHandler()
    headers = Message()
    headers["Location"] = "https://example.org/loop"
    req = urllib.request.Request("https://example.org/loop")
    req.redirect_dict = {"https://example.org/loop": handler.max_repeats}  # type: ignore[attr-defined]

    with pytest.raises(safe_url.BlockedURL, match="redirected too many times"):
        handler.http_error_302(req, io.BytesIO(b""), 302, "Found", headers)


def test_safe_url_redirect_preserves_timeouts_clock_and_utf8_location(monkeypatch):
    monkeypatch.setattr(safe_url.socket, "getaddrinfo", _public_addrinfo)
    seen_clocks: list[Any] = []
    real_checked = safe_url._checked_url

    def spy_checked(url: object, clock: Any = None) -> tuple[str, tuple[str, ...]]:
        seen_clocks.append(clock)
        return real_checked(url, clock)

    monkeypatch.setattr(safe_url, "_checked_url", spy_checked)

    clock = _FakeClock()
    captured: list[urllib.request.Request] = []

    class _DummyParent:
        def open(self, new_req: urllib.request.Request, timeout: float | None = None) -> str:
            captured.append(new_req)
            return "ok"

    handler = safe_url._GuardedRedirectHandler()
    handler.add_parent(_DummyParent())  # type: ignore[arg-type]

    req = urllib.request.Request("https://example.org/start")
    req._connect_timeout = 3.0  # type: ignore[attr-defined]
    req._read_timeout = 45.0  # type: ignore[attr-defined]
    req._safe_url_clock = clock  # type: ignore[attr-defined]
    req.timeout = 3.0  # type: ignore[attr-defined]

    headers = Message()
    headers["Location"] = "https://example.org/paper\u20132024.pdf"

    result = handler.http_error_302(req, io.BytesIO(b""), 302, "Found", headers)
    assert result == "ok"
    assert len(captured) == 1
    redirected = captured[0]
    assert "%E2%80%93" in redirected.full_url
    assert getattr(redirected, "_connect_timeout", None) == 3.0
    assert getattr(redirected, "_read_timeout", None) == 45.0
    assert getattr(redirected, "_safe_url_clock", None) is clock
    assert seen_clocks == [clock]

    conn = safe_url._PinnedHTTPSConnection("example.org", timeout=3.0)
    safe_url._bind_pin(conn, redirected)
    assert conn._connect_timeout == 3.0
    assert conn._read_timeout == 45.0


def test_safe_url_retries_use_fresh_request_without_shared_redirect_dict(monkeypatch):
    monkeypatch.setattr(safe_url.socket, "getaddrinfo", _public_addrinfo)
    clock = _FakeClock()
    seen_requests: list[urllib.request.Request] = []

    class _FakeRaw(io.BytesIO):
        status = 200
        headers: dict[str, str] = {}

    def fake_transport(req: urllib.request.Request, timeout: float) -> Any:
        seen_requests.append(req)
        assert not hasattr(req, "redirect_dict")
        req.redirect_dict = {"https://example.org/hop": 1}  # type: ignore[attr-defined]
        if len(seen_requests) == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "Busy", Message(), io.BytesIO(b"busy"))
        return _FakeRaw(b"ok")

    resp = safe_url.open_url(
        "https://example.org/paper.pdf",
        max_bytes=1024,
        transport=fake_transport,
        clock=clock,
    )
    assert resp.status == 200
    assert resp.read() == b"ok"
    assert len(seen_requests) == 2
    assert seen_requests[0] is not seen_requests[1]


# ----------------------------------------------------------------
# 3. citation_limits negative-context prose fix
# ----------------------------------------------------------------


def test_citation_limits_ignores_draft_prose_and_lowercase_words(workspace):
    module = "CIT4001AA"
    seq = open_sequence(module)
    write_upload(
        workspace,
        essay_id=module,
        name="brown.md",
        text="Brown, A. (2021) Grid transitions.\n",
    )
    note_rel = _write_note(seq, "brown-2021.md")
    saved_sources.receive_sources(
        seq,
        [
            {
                "id": "doi:10.1000/brown-2021",
                "locator": f"uploads/{module}/brown.md",
                "author": "Brown, A.",
                "year": "2021",
                "title": "Grid transitions",
                "doi": "10.1000/brown-2021",
            }
        ],
        {"doi:10.1000/brown-2021": note_rel},
    )

    body = (
        "Critics reject Brown's framework and drop Keynes while aiming to "
        "replace coal with solar [@S1]."
    )
    res = apply_body_cites(
        seq,
        "5",
        body,
        edited="Scholars remove Brown from early models and replace gas with wind [@S1].",
        answers="Please replace coal with solar and reject assumptions.",
    )
    assert res["held"] == []
    record = load_record(seq)
    assert record["rejected"] == []
    assert record["withheld"] == []

    kept_sources, _sections = withhold_body_cites(
        seq,
        [{"short_id": "S1", "author": "Brown, A."}],
        [{"heading": "Body", "body": body}],
    )
    assert len(kept_sources) == 1

    # Explicit capitalized student directive in answers still works as intended.
    dropped = apply_body_cites(seq, "6", body, answers="Drop Brown.")
    assert "brown" in load_record(seq)["rejected"]
    assert any(item["reason"] == "rejected" for item in dropped["held"])


# ----------------------------------------------------------------
# 4. 5-way DOI normalization drift
# ----------------------------------------------------------------


@pytest.mark.parametrize(
    "raw_doi",
    [
        "10.1000/Abc-123",
        "doi:10.1000/Abc-123",
        "DOI: 10.1000/Abc-123.",
        "http://dx.doi.org/10.1000/Abc-123",
        "https://doi.org/10.1000/Abc-123",
    ],
)
def test_doi_normalization_unified_across_resolvers_sources_search_and_saved_sources(
    workspace, monkeypatch, raw_doi
):
    canonical = "10.1000/abc-123"

    # resolvers._doi_in_text handles all DOI forms and line-wrapped text.
    assert resolvers._doi_in_text(raw_doi, "Published at 10.1000/abc-123 in journal.") is True
    assert resolvers._doi_in_text(raw_doi, "Wrapped DOI: 10.1000/\nabc-123") is True

    # resolvers.unpaywall_doi_url never double-encodes https://doi.org/
    url = resolvers.unpaywall_doi_url(raw_doi, "student@example.org")
    parsed_url = urllib.parse.urlsplit(url)
    assert parsed_url.hostname == "api.unpaywall.org"
    assert parsed_url.path == "/v2/10.1000%2Fabc-123"

    # resolvers.crossref_doi_lookup and doi_org_lookup normalize before URL construction.
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)
    seen_urls: list[str] = []

    def fake_lookup(target: str) -> dict[str, Any]:
        seen_urls.append(target)
        if urllib.parse.urlsplit(target).hostname == "api.crossref.org":
            return {"message": {"DOI": canonical}}
        return {"values": [{"type": "URL", "data": {"value": "https://example.org/paper"}}]}

    monkeypatch.setattr(resolvers, "_lookup_json", fake_lookup)
    assert resolvers.crossref_doi_lookup(raw_doi) is not None
    assert resolvers.doi_org_lookup(raw_doi) == {
        "doi": canonical,
        "url": "https://example.org/paper",
    }
    assert seen_urls[0] == "https://api.crossref.org/works/10.1000%2Fabc-123"
    assert seen_urls[1] == "https://doi.org/api/handles/10.1000/abc-123"

    # resolvers._record_from_openalex_work accepts bare/http/dx/https forms.
    oa_rec = resolvers._record_from_openalex_work({"doi": raw_doi})
    assert oa_rec["doi"] == canonical

    # sources.identifier_keys emits canonical bare + doi: forms for URL DOIs too.
    keys = sources.identifier_keys({"source_id": f"doi:{canonical}", "doi": raw_doi})
    assert canonical in keys
    assert f"doi:{canonical}" in keys

    # saved_sources._norm_official treats all DOI forms as equal (no false FIELD_CONFLICT).
    assert saved_sources._norm_official(raw_doi, "doi") == canonical

    # search._hit, _collect_unpaywall_dois, _open_candidates normalize DOIs consistently.
    hit = search._hit("Energy Policy", 2023, raw_doi, ["Smith, A."], "openalex")
    assert hit is not None and hit["doi"] == canonical
    seen_set: set[str] = set()
    slot = {
        "openalex": {"hits": [{"doi": raw_doi}, {"doi": canonical}]},
        "consensus": {"hits": []},
    }
    monkeypatch.setattr(search, "unpaywall_email", lambda: "student@example.org")
    collected = search._collect_unpaywall_dois(slot, seen_set)
    assert collected == [canonical]

    candidates = search._open_candidates(
        {
            "openalex": {"hits": [{"doi": raw_doi, "title": "Energy Policy"}]},
            "consensus": {"hits": []},
            "unpaywall": [{"doi": canonical, "oa_url": "https://example.org/paper.pdf"}],
        }
    )
    assert len(candidates) == 1
    assert candidates[0]["doi"] == canonical
    assert candidates[0]["title"] == "Energy Policy"


# ----------------------------------------------------------------
# 5. search.py confirm idempotency & abstract_files preservation
# ----------------------------------------------------------------


def test_search_confirm_is_idempotent_and_preserves_prior_abstract_files(workspace, monkeypatch):
    module = "DIG4001AA"
    seq = open_sequence(module)
    store_confirmed_question(seq, "How do grid interconnections affect resilience?")

    monkeypatch.setattr(
        search,
        "_build_floor_card",
        lambda question, essay_id, reply: {
            "essay_id": essay_id,
            "query": question,
            "question": question,
            "searches": [question],
            "questions": [],
            "gather": {"met": True, "found": 1, "floor": 1, "note": ""},
            "openalex": {
                "called": True,
                "hits": [
                    {
                        "title": "First Grid Study",
                        "year": "2022",
                        "doi": "10.1000/first-grid",
                        "authors": ["Smith, A."],
                        "abstract": "First study abstract text for resilience.",
                        "pdf_url": "https://example.org/first-grid.pdf",
                    },
                    {
                        "title": "Abstract Only Grid Study",
                        "year": "2023",
                        "doi": "10.1000/abstract-first",
                        "authors": ["Jones, B."],
                        "abstract": "Abstract-only study kept as markdown provenance.",
                    },
                ],
            },
            "consensus": {
                "called": False,
                "tier": None,
                "hits": [],
                "switch": "off",
                "enabled": False,
                "key_present": False,
                "remind": "",
            },
            "unpaywall": [],
            "invent_forbid": True,
        },
    )

    download_calls = 0

    def fake_run_downloads(essay_id: str, candidates: list[dict[str, Any]]) -> dict[str, Any]:
        nonlocal download_calls
        download_calls += 1
        pdf_path = uploads_dir(essay_id) / "first-grid.pdf"
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf_path.write_bytes(_make_pdf(["First Grid Study\n1"]))
        return {
            "ok": True,
            "papers": [
                {
                    "url": "https://example.org/first-grid.pdf",
                    "path": f"uploads/{module}/first-grid.pdf",
                    "doi": "10.1000/first-grid",
                    "bucket": "paper",
                }
            ],
            "failures": [],
            "stopped": False,
            "stop_reason": None,
        }

    monkeypatch.setattr(search, "run_downloads", fake_run_downloads)
    monkeypatch.setattr("essay_writer.research.papers_to_download.download_hold", lambda e, c: None)
    monkeypatch.setattr(
        "essay_writer.research.papers_to_download.rows_for_download", lambda e, c, w: c
    )

    preview = search.essay_dig(seq, "grid resilience", step="preview")
    assert preview["ok"] is True
    fp = preview["previewFingerprint"]

    first_save = search.essay_dig(seq, "grid resilience", step="save", previewFingerprint=fp)
    assert first_save["ok"] is True
    assert first_save["wrote"] is True
    assert download_calls == 1
    assert len(first_save.get("abstract_files") or []) == 1
    assert len(first_save.get("pdf_files") or []) == 1

    # Repeat confirm with same previewFingerprint must be a noop and NOT re-run downloads.
    repeat_save = search.essay_dig(seq, "grid resilience", step="save", previewFingerprint=fp)
    assert repeat_save["ok"] is True
    assert repeat_save.get("noop") is True
    assert repeat_save["wrote"] is False
    assert download_calls == 1

    # Second distinct search returning a new abstract must preserve prior abstract_files provenance.
    monkeypatch.setattr(
        search,
        "_build_floor_card",
        lambda question, essay_id, reply: {
            "essay_id": essay_id,
            "query": question,
            "question": question,
            "searches": [question],
            "questions": [],
            "gather": {"met": True, "found": 1, "floor": 1, "note": ""},
            "openalex": {
                "called": True,
                "hits": [
                    {
                        "title": "Second Abstract Study",
                        "year": "2024",
                        "doi": "10.1000/abstract-second",
                        "authors": ["Lee, C."],
                        "abstract": "Second search abstract text.",
                    }
                ],
            },
            "consensus": {
                "called": False,
                "tier": None,
                "hits": [],
                "switch": "off",
                "enabled": False,
                "key_present": False,
                "remind": "",
            },
            "unpaywall": [],
            "invent_forbid": True,
        },
    )
    preview2 = search.essay_dig(seq, "grid storage", step="preview")
    save2 = search.essay_dig(
        seq, "grid storage", step="save", previewFingerprint=preview2["previewFingerprint"]
    )
    assert save2["ok"] is True
    saved_abstracts = search_state.load_prior_abstract_files(seq)
    dois = {row.get("doi") for row in saved_abstracts}
    assert {"10.1000/abstract-first", "10.1000/abstract-second"} <= dois


# ----------------------------------------------------------------
# 6. min_sources span-based word/percent check & multi-match limit parsing
# ----------------------------------------------------------------


def test_min_sources_span_word_percent_and_multi_match_limits():
    # Positive: percentage "10%" does not mask "at least 10 academic sources" in the same sentence.
    res_pct = min_sources._stated_counts(
        "Referencing accounts for 10% of the mark; use at least 10 academic sources."
    )
    assert res_pct["counts"] == [10]

    # Positive: earlier word maximum does not mask source maximum or up-to limit.
    res_max = min_sources._stated_counts(
        "Write a maximum of 2,000 words and use no more than 12 sources."
    )
    assert res_max["writing_limit"] == 12
    assert res_max["counts"] == []

    res_up_to = min_sources._stated_counts(
        "Write a maximum of 2,000 words and cite up to 15 peer-reviewed sources."
    )
    assert res_up_to["writing_limit"] == 15

    res_bare = min_sources._stated_counts("Write a maximum of 2,000 words and cite 10 sources.")
    assert res_bare["counts"] == [10]
    assert res_bare["writing_limit"] is None

    # Negative-context prose: percentages and word counts must NEVER become source floors/limits.
    neg_one = min_sources._stated_counts(
        "Referencing accounts for 10% of the mark; write a maximum of 2,000 words."
    )
    assert neg_one["counts"] == []
    assert neg_one["writing_limit"] is None

    neg_two = min_sources._stated_counts("At least 20% of references should be recent.")
    assert neg_two["counts"] == []
    assert neg_two["writing_limit"] is None


# ----------------------------------------------------------------
# 7. Hot-path PDF cache, O(N) bounds, same-stem collisions & downloads merge
# ----------------------------------------------------------------


def test_hot_path_pdf_cache_reuse_and_single_open_bounds(workspace, monkeypatch):
    module = "PDF4001AA"
    seq = open_sequence(module)
    pdf_path = uploads_dir(seq) / "chokepoint.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(
        _make_pdf(
            [
                "Smith, J. (2022) Chokepoints\nCorridors carry global crude.\n14",
                "Rerouting increases insurance costs.\n15",
            ]
        )
    )

    extract_calls = 0
    real_extract = cite_open.extract_pdf_pages

    def spy_extract(data: bytes) -> list[str]:
        nonlocal extract_calls
        extract_calls += 1
        return real_extract(data)

    open_calls = 0
    real_open = not_in_sources.open_for_citation

    def spy_open(path: Path, essay_id: str | None = None) -> cite_open.OpenedPaper:
        nonlocal open_calls
        open_calls += 1
        return real_open(path, essay_id)

    monkeypatch.setattr(cite_open, "extract_pdf_pages", spy_extract)
    monkeypatch.setattr(not_in_sources, "open_for_citation", spy_open)

    raw_src = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{module}/chokepoint.pdf",
        "author": "Smith, J.",
        "year": "2022",
        "title": "Chokepoints",
    }
    kept, issues = not_in_sources.gather_source(seq, raw_src, 0)
    assert kept is not None and issues == []
    # gather_source must call open_for_citation ONCE (not read_gathered_text + open_for_citation).
    assert open_calls == 1
    assert extract_calls == 1

    # load_text_for with essay_id hits sidecar cache (zero additional PDF extractions).
    text = not_in_sources.load_text_for(kept, seq)
    assert "Corridors carry global crude." in text
    assert extract_calls == 1

    # check_claims with multiple claims on the same PDF reuses opened paper & printed pages.
    open_calls = 0
    claim_issues = not_in_sources.check_claims(
        [kept],
        [
            {"source_id": kept["id"], "quote": "Corridors carry global crude.", "page": "14"},
            {
                "source_id": kept["id"],
                "quote": "Rerouting increases insurance costs.",
                "page": "15",
            },
        ],
        {kept["locator"]: text},
        essay_id=seq,
    )
    assert claim_issues == []
    assert open_calls == 1
    assert extract_calls == 1

    # prose_issues with essay_id hits cache.
    p_issues = annotation_prose.prose_issues(
        "src-1",
        kept,
        text,
        "Smith (2022, p. 14) shows that corridors carry crude oil.",
        essay_id=seq,
    )
    assert p_issues == []
    assert extract_calls == 1

    # in_text_page_issues memoizes printed_pages_for per source across repeated page citations.
    printed_calls = 0
    real_printed = cite_open.printed_pages_for

    def spy_printed(source: dict[str, Any], essay_id: str | None = None) -> tuple[str, ...] | None:
        nonlocal printed_calls
        printed_calls += 1
        return real_printed(source, essay_id)

    monkeypatch.setattr(cite_open, "printed_pages_for", spy_printed)
    sections = [
        {"body": "First point (Smith, 2022, p. 14) and second (Smith, 2022, p. 15)."},
        {"body": "Smith (2022, p. 14) reiterates the flow rate."},
    ]
    assert cite_open.in_text_page_issues(sections, [kept], essay_id=seq) == []
    assert printed_calls == 1
    assert extract_calls == 1


def test_saved_sources_hoists_all_gathered_and_stored_reference_lines_is_linear(
    workspace, monkeypatch
):
    module = "LIN4001AA"
    seq = open_sequence(module)
    rows: list[dict[str, Any]] = []
    notes: dict[str, str] = {}
    for idx in range(1, 6):
        fname = f"paper-{idx}.md"
        write_upload(
            workspace,
            essay_id=module,
            name=fname,
            text=f"Author{idx}, A. (202{idx}) Study {idx}.\n",
        )
        sid = f"doi:10.1000/linear-{idx}"
        notes[sid] = _write_note(seq, f"paper-{idx}.md")
        rows.append(
            {
                "id": sid,
                "locator": f"uploads/{module}/{fname}",
                "author": f"Author{idx}, A.",
                "year": f"202{idx}",
                "title": f"Study {idx}",
                "doi": f"10.1000/linear-{idx}",
            }
        )
    state = load_state(seq)
    state.setdefault("research", {})["full"] = {"sources": rows}
    save_state(seq, state)
    saved_sources.receive_sources(seq, rows, notes)

    gathered_calls = 0
    real_gathered = saved_sources.all_gathered

    def spy_gathered(essay_id: str) -> list[dict[str, Any]]:
        nonlocal gathered_calls
        gathered_calls += 1
        return real_gathered(essay_id)

    monkeypatch.setattr(saved_sources, "all_gathered", spy_gathered)

    # load_citation_list with 5 entries must call all_gathered ONCE, not 5 times.
    listed = saved_sources.load_citation_list(seq)
    assert len(listed["entries"]) == 5
    assert gathered_calls == 1

    # stored_reference_lines with 10 markers (including duplicates) must load list ONCE.
    gathered_calls = 0
    pack = {
        "sections": [
            {"body": "Points [@S1; @S2; @S1; @S3; @S2; @S4; @S5; @S1; @S3; @S5]."},
        ]
    }
    refs = saved_sources.stored_reference_lines(seq, rows, pack)
    assert refs is not None and len(refs) == 5
    assert gathered_calls == 1


def test_same_stem_pdfs_in_different_subdirectories_do_not_collide_in_cache(workspace, monkeypatch):
    module = "KEY4001AA"
    seq = open_sequence(module)
    top_pdf = uploads_dir(seq) / "paper.pdf"
    sub_a = uploads_dir(seq) / "sub_a" / "paper.pdf"
    sub_b = uploads_dir(seq) / "sub_b" / "paper.pdf"
    for target, text in (
        (top_pdf, "Top directory paper body.\n1"),
        (sub_a, "Subdir A distinct paper body.\n2"),
        (sub_b, "Subdir B distinct paper body.\n3"),
    ):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_make_pdf([text]))

    extract_calls = 0
    real_extract = cite_open.extract_pdf_pages

    def spy_extract(data: bytes) -> list[str]:
        nonlocal extract_calls
        extract_calls += 1
        return real_extract(data)

    monkeypatch.setattr(cite_open, "extract_pdf_pages", spy_extract)

    p_top = cite_open.cached_pdf_text_path(seq, top_pdf)
    p_a = cite_open.cached_pdf_text_path(seq, sub_a)
    p_b = cite_open.cached_pdf_text_path(seq, sub_b)
    assert p_top is not None and p_a is not None and p_b is not None
    assert len({p_top, p_a, p_b}) == 3
    assert p_top.name == "paper.txt"
    assert extract_calls == 3

    # Re-opening all three must hit their respective caches with zero re-extractions and distinct text.
    assert "Top directory paper body." in cite_open.open_for_citation(top_pdf, seq).text
    assert "Subdir A distinct paper body." in cite_open.open_for_citation(sub_a, seq).text
    assert "Subdir B distinct paper body." in cite_open.open_for_citation(sub_b, seq).text
    assert extract_calls == 3


def test_downloads_merges_concurrent_disk_state_before_saving(workspace):
    module = "DWN4001AA"
    seq = open_sequence(module)
    pdf_a = _make_pdf(["Paper A body.\n1"])
    pdf_b = _make_pdf(["Paper B body.\n2"])

    sibling_pdf = uploads_dir(seq) / "sibling.pdf"
    sibling_pdf.parent.mkdir(parents=True, exist_ok=True)

    def fetch_with_concurrent_sibling(url: str) -> tuple[int, str | None, bytes]:
        # Simulate a sibling download run finishing and persisting to download-run.json mid-flight.
        sibling_pdf.write_bytes(pdf_b)
        sibling_state = download_state.empty_download_state()
        sibling_state["papers"] = [
            {
                "url": "https://example.org/paper-b.pdf",
                "path": f"uploads/{module}/sibling.pdf",
                "bucket": "paper",
                "doi": "10.1000/paper-b",
            }
        ]
        sibling_state["failures"] = [
            {
                "url": "https://example.org/sibling-404.pdf",
                "bucket": "404",
                "attempts": 1,
            }
        ]
        sibling_state["attempts"] = {"https://example.org/sibling-404.pdf": 1}
        sibling_state["seen_urls"] = [
            "https://example.org/paper-b.pdf",
            "https://example.org/sibling-404.pdf",
        ]
        download_state.save_download_state(seq, sibling_state)
        if url.endswith("paper-a.pdf"):
            return 200, "application/pdf", pdf_a
        return 404, "text/html", b"<html>not found</html>"

    summary = downloads.run_downloads(
        seq,
        [
            {"url": "https://example.org/paper-a.pdf", "doi": "10.1000/paper-a"},
            {"url": "https://example.org/local-404.pdf", "doi": "10.1000/local-404"},
        ],
        fetch=fetch_with_concurrent_sibling,
    )
    assert summary["ok"] is True

    persisted = download_state.load_download_state(seq)
    paper_urls = {row["url"] for row in persisted["papers"]}
    failure_urls = {row["url"] for row in persisted["failures"]}
    assert paper_urls == {
        "https://example.org/paper-a.pdf",
        "https://example.org/paper-b.pdf",
    }
    assert failure_urls == {
        "https://example.org/local-404.pdf",
        "https://example.org/sibling-404.pdf",
    }
    assert persisted["attempts"]["https://example.org/sibling-404.pdf"] == 1
    assert persisted["attempts"]["https://example.org/local-404.pdf"] == 1
    assert {
        "https://example.org/paper-a.pdf",
        "https://example.org/paper-b.pdf",
        "https://example.org/local-404.pdf",
        "https://example.org/sibling-404.pdf",
    } <= set(persisted["seen_urls"])
