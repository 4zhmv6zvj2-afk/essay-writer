"""Tests for pinned free registry resolvers (DataCite, OpenLibrary, arXiv, PubMed)."""

from __future__ import annotations

import io
import json
import socket
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from helpers import json_url_response, setup_workspace

import camp_cite
import essay_writer.research.resolvers as resolvers_mod
import essay_writer.research.safe_url as safe_url_mod
from camp_cite._coerce_provenance import (
    VALID_SOURCE_ORIGINS,
    derive_source_origin,
    has_unverified_inferred_core_fields,
)
from camp_cite.model import FieldProvenance, SourceCard, SourceType
from essay_writer.mcp.camp_cite_resolver import EssayWriterMetadataResolver
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.research import id_resolvers
from essay_writer.research.doi_lookup import DOI_LOOKUP_TIMEOUT
from essay_writer.research.registry_check import (
    MAX_LOOKUP_BYTES,
    USER_AGENT,
    is_pinned_registry_url,
)

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "camp_cite" / "registry_resolver_cases.json"
_FIXTURES: dict[str, Any] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
_VALID_CASES: list[dict[str, Any]] = _FIXTURES["valid_cases"]
_ADVERSARIAL: dict[str, Any] = _FIXTURES["adversarial_cases"]
_STYLE_IDS: list[str] = [meta.style_id for meta in camp_cite.list_styles()]


def _xml_response(url: str, xml_text: str, *, status: int = 200) -> safe_url_mod.Response:
    return safe_url_mod.Response(
        status,
        {"Content-Type": "application/atom+xml; charset=utf-8"},
        xml_text.encode("utf-8"),
        url=url,
    )


def _mock_open_url_for_fixture_bank(
    url: str,
    **_kwargs: Any,
) -> safe_url_mod.Response:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").casefold()
    if host in {"api.crossref.org", "doi.org"}:
        return json_url_response(url, {}, status=404)
    for case in _VALID_CASES:
        if url == case["expected_url"]:
            if "xml_payload" in case:
                return _xml_response(url, case["xml_payload"])
            return json_url_response(url, case["payload"])
    return json_url_response(url, {}, status=404)


@pytest.mark.parametrize("mode", ["off", "fixture", "weird"])
def test_id_resolvers_refuse_network_when_not_live(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)

    def _forbid(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(f"open_url must not be called in mode={mode!r}")

    monkeypatch.setattr(safe_url_mod, "open_url", _forbid)
    assert id_resolvers.datacite_doi_lookup("10.5281/zenodo.1234567") is None
    assert id_resolvers.openlibrary_isbn_lookup("9780140328721") is None
    assert id_resolvers.arxiv_lookup("2301.12345") is None
    assert id_resolvers.pubmed_lookup("31452104") is None
    assert resolvers_mod.datacite_doi_lookup("10.5281/zenodo.1234567") is None
    assert resolvers_mod.openlibrary_isbn_lookup("9780140328721") is None
    assert resolvers_mod.arxiv_lookup("2301.12345") is None
    assert resolvers_mod.pubmed_lookup("31452104") is None


def test_id_resolvers_enforce_pinning_5s_timeout_single_attempt_and_max_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    calls: list[tuple[str, dict[str, Any]]] = []

    def _spy_open_url(url: str, **kwargs: Any) -> safe_url_mod.Response:
        calls.append((url, kwargs))
        return _mock_open_url_for_fixture_bank(url, **kwargs)

    monkeypatch.setattr(safe_url_mod, "open_url", _spy_open_url)

    dc = id_resolvers.datacite_doi_lookup("10.5281/zenodo.1234567")
    ol = id_resolvers.openlibrary_isbn_lookup("ISBN 978-0-14-032872-1")
    ax = id_resolvers.arxiv_lookup("arXiv:2301.12345")
    pm = id_resolvers.pubmed_lookup("PMID: 31452104")

    assert dc is not None and dc["doi"] == "10.5281/zenodo.1234567"
    assert ol is not None and ol["isbn"] == "9780140328721"
    assert ax is not None and ax["arxiv_id"] == "2301.12345v2"
    assert pm is not None and pm["pmid"] == "31452104"

    expected = [
        (
            "https://api.datacite.org/dois/10.5281%2Fzenodo.1234567",
            frozenset({"api.datacite.org"}),
        ),
        (
            "https://openlibrary.org/api/books?bibkeys=ISBN:9780140328721&format=json&jscmd=data",
            frozenset({"openlibrary.org"}),
        ),
        (
            "https://export.arxiv.org/api/query?id_list=2301.12345",
            frozenset({"export.arxiv.org"}),
        ),
        (
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=31452104&retmode=json",
            frozenset({"eutils.ncbi.nlm.nih.gov"}),
        ),
    ]
    assert len(calls) == len(expected)
    for (url, kw), (exp_url, exp_hosts) in zip(calls, expected, strict=True):
        assert url == exp_url
        assert kw["timeout"] == DOI_LOOKUP_TIMEOUT == 5.0
        assert kw["deadline_seconds"] == DOI_LOOKUP_TIMEOUT == 5.0
        assert kw["max_attempts"] == 1
        assert kw["max_bytes"] == MAX_LOOKUP_BYTES
        assert kw["allowed_hosts"] == exp_hosts
        assert kw["headers"] == {"User-Agent": USER_AGENT}


@pytest.mark.parametrize(
    ("case_key", "fn_name"),
    [
        ("datacite_wrong_doi", "datacite_doi_lookup"),
        ("datacite_mismatched_id_vs_attr", "datacite_doi_lookup"),
        ("openlibrary_wrong_key", "openlibrary_isbn_lookup"),
        ("openlibrary_empty_title", "openlibrary_isbn_lookup"),
        ("pubmed_wrong_uid", "pubmed_lookup"),
        ("pubmed_missing_key", "pubmed_lookup"),
        ("pubmed_error_entry", "pubmed_lookup"),
        ("pubmed_empty_title", "pubmed_lookup"),
    ],
)
def test_json_resolvers_reject_mismatched_or_empty_records(
    monkeypatch: pytest.MonkeyPatch,
    case_key: str,
    fn_name: str,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    case = _ADVERSARIAL[case_key]
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: json_url_response(url, case["payload"]),
    )
    fn = getattr(id_resolvers, fn_name)
    assert fn(case["query"]) is None


@pytest.mark.parametrize(
    "case_key",
    ["arxiv_doctype_xxe", "arxiv_entity_billion_laughs"],
)
def test_arxiv_refuses_doctype_and_entity_before_xml_parse(
    monkeypatch: pytest.MonkeyPatch,
    case_key: str,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    case = _ADVERSARIAL[case_key]
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: _xml_response(url, case["xml_payload"]),
    )

    def _forbid_xml_parse(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("ET.fromstring must not be invoked on DOCTYPE/ENTITY XML")

    monkeypatch.setattr(ET, "fromstring", _forbid_xml_parse)
    assert id_resolvers.arxiv_lookup(case["query"]) is None


@pytest.mark.parametrize(
    "case_key",
    ["arxiv_malformed_xml", "arxiv_wrong_id", "arxiv_wrong_version", "arxiv_multiple_entries"],
)
def test_arxiv_rejects_malformed_mismatched_version_and_multi_entry_feeds(
    monkeypatch: pytest.MonkeyPatch,
    case_key: str,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    case = _ADVERSARIAL[case_key]
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: _xml_response(url, case["xml_payload"]),
    )
    assert id_resolvers.arxiv_lookup(case["query"]) is None


def test_arxiv_rejects_oversized_response_and_parses_exact_version_and_legacy_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    huge_body = b"<feed>" + (b"a" * (MAX_LOOKUP_BYTES + 16)) + b"</feed>"
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: safe_url_mod.Response(200, {}, huge_body, url=url),
    )
    assert id_resolvers.arxiv_lookup("2301.12345") is None

    legacy_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry>"
        "<id>http://arxiv.org/abs/hep-th/9901001v1</id>"
        "<published>1999-01-04T00:00:00Z</published>"
        "<title>Exact Legacy Preprint</title>"
        "<author><name>Jane Researcher</name></author>"
        "</entry></feed>"
    )
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: _xml_response(url, legacy_xml),
    )
    rec = id_resolvers.arxiv_lookup("hep-th/9901001v1")
    assert rec is not None
    assert rec["arxiv_id"] == "hep-th/9901001v1"
    assert rec["published_date"] == "1999-01-04"
    assert rec["archive"] == "arXiv"
    assert rec["source_type"] == "preprint"


def test_sanitization_url_validation_and_contributor_capping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "secret-token-999")

    ol_payload = {
        "ISBN:9780140328721": {
            "title": "<b>Clean</b>\u202e Book\x07",
            "url": "https://openlibrary.org/books/OL1M?k=secret-token-999",
            "authors": [{"name": f"Author {idx}"} for idx in range(120)],
            "publishers": [{"name": "<i>Puffin</i>"}],
            "publish_places": [{"name": "London"}],
            "publish_date": "1988",
        }
    }
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: json_url_response(url, ol_payload),
    )
    rec = id_resolvers.openlibrary_isbn_lookup("9780140328721")
    assert rec is not None
    assert rec["title"] == "Clean Book"
    assert rec["publisher"] == "Puffin"
    assert "url" not in rec
    assert len(rec["authors"]) == 100
    assert rec["authors"][0] == "Author 0"
    assert rec["authors"][-1] == "Author 119"

    start = time.process_time()
    big_xml = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        + ("<!-- " + "x" * 2000 + " -->") * 50
        + "<entry><id>http://arxiv.org/abs/2301.12345v1</id>"
        "<title>Linear Time Title</title><published>2023-01-01T00:00:00Z</published>"
        "<author><name>Ada Lovelace</name></author></entry></feed>"
    )
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: _xml_response(url, big_xml),
    )
    parsed = id_resolvers.arxiv_lookup("2301.12345")
    elapsed = time.process_time() - start
    assert parsed is not None
    assert elapsed < 2.0


def test_lookup_chain_falls_back_to_datacite_only_when_crossref_misses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _name: None)
    monkeypatch.setattr(safe_url_mod, "open_url", _mock_open_url_for_fixture_bank)

    record, calls = resolvers_mod._lookup_chain(None, "10.5281/zenodo.1234567")
    assert record is not None
    assert record["doi"] == "10.5281/zenodo.1234567"
    assert record["publisher"] == "Zenodo"
    assert record["source_type"] == "dataset"
    names = [(c["name"], c["result"]) for c in calls]
    assert ("crossref", "missed") in names
    assert ("datacite", "matched") in names

    dc_called = False

    def _forbid_datacite(_doi: str) -> dict[str, Any] | None:
        nonlocal dc_called
        dc_called = True
        return None

    monkeypatch.setattr(
        resolvers_mod,
        "crossref_doi_lookup",
        lambda d: {"doi": d, "publisher": "Elsevier", "container": "Transport"},
    )
    monkeypatch.setattr(resolvers_mod, "datacite_doi_lookup", _forbid_datacite)
    monkeypatch.setattr(resolvers_mod, "doi_org_lookup", lambda _d: None)
    hit_rec, hit_calls = resolvers_mod._lookup_chain(None, "10.1000/in-crossref")
    assert hit_rec is not None and hit_rec["publisher"] == "Elsevier"
    assert dc_called is False
    assert all(c["name"] != "datacite" for c in hit_calls)


def test_legacy_metadata_resolver_without_resolve_identifier_remains_compatible() -> None:
    class _LegacyResolver:
        def __init__(self) -> None:
            self.doi_calls: list[str] = []
            self.query_calls: list[str] = []

        def resolve_doi(self, doi: str) -> SourceCard | None:
            self.doi_calls.append(doi)
            return None

        def resolve_query(
            self,
            *,
            title: str = "",
            author: str = "",
            year: int | None = None,
        ) -> tuple[SourceCard, ...]:
            del author, year
            self.query_calls.append(title)
            return ()

    legacy = _LegacyResolver()
    res = camp_cite.generate(["ISBN 978-0-14-032872-1"], style_id="apa7", resolver=legacy)
    assert res.used_online_lookup is True
    assert legacy.doi_calls == []
    assert legacy.query_calls == []


def test_bare_numeric_titles_are_not_misclassified_as_pmid_isbn_or_arxiv(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")

    class _SpyResolver:
        def __init__(self) -> None:
            self.ident_calls: list[tuple[str, str]] = []
            self.query_titles: list[str] = []

        def resolve_doi(self, doi: str) -> SourceCard | None:
            raise AssertionError(f"Unexpected DOI lookup: {doi}")

        def resolve_identifier(self, kind: str, value: str) -> SourceCard | None:
            self.ident_calls.append((kind, value))
            return None

        def resolve_query(
            self,
            *,
            title: str = "",
            author: str = "",
            year: int | None = None,
        ) -> tuple[SourceCard, ...]:
            del author, year
            self.query_titles.append(title)
            return ()

    spy = _SpyResolver()
    camp_cite.generate(["1984", "2001: A Space Odyssey"], style_id="apa7", resolver=spy)
    assert spy.ident_calls == []
    assert spy.query_titles == ["1984", "2001: A Space Odyssey"]


@pytest.mark.parametrize("style_id", _STYLE_IDS)
@pytest.mark.parametrize("case", _VALID_CASES, ids=[c["id"] for c in _VALID_CASES])
def test_camp_cite_generate_resolves_fixture_bank_across_all_styles(
    monkeypatch: pytest.MonkeyPatch,
    style_id: str,
    case: dict[str, Any],
) -> None:
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _name: None)
    monkeypatch.setattr(safe_url_mod, "open_url", _mock_open_url_for_fixture_bank)

    offline_res = camp_cite.generate([case["input"]], style_id=style_id, resolver=None)
    assert offline_res.used_online_lookup is False
    assert offline_res.citations[0].verdict == "needs_input"

    for raw_input in (case["input"], case["dict_input"]):
        res = camp_cite.generate(
            [raw_input],
            style_id=style_id,
            resolver=EssayWriterMetadataResolver(),
        )
        assert res.used_online_lookup is True
        assert res.verdict != "refused"
        assert len(res.citations) == 1
        cit = res.citations[0]
        ref_text = cit.reference.text
        assert ref_text
        assert "[missing" not in ref_text.casefold()
        assert case["expected_year"] in ref_text
        assert case["expected_title_substr"] in ref_text.casefold()
        for author_token in case["expected_authors_substr"]:
            assert author_token in ref_text
        assert cit.parenthetical
        assert cit.narrative
        assert cit.source_origin in VALID_SOURCE_ORIGINS
        assert all(d.code != "UNVERIFIED_METADATA" for d in cit.diagnostics)
        assert cit.field_provenance.get("title") == case["expected_provenance"]
        assert cit.field_provenance.get("authors") == case["expected_provenance"]
        assert "accessed_date" not in cit.field_provenance


def test_mcp_camp_cite_generate_resolves_all_free_registries_and_stays_offline_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path, monkeypatch)
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(safe_url_mod, "open_url", _mock_open_url_for_fixture_bank)

    def _forbid(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("No network call allowed when allow_online_lookup=False")

    monkeypatch.setattr(safe_url_mod, "open_url", _forbid)
    off_res = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [case["input"] for case in _VALID_CASES],
        },
    )
    assert off_res.structured_content is not None
    assert off_res.structured_content["ok"] is True
    assert off_res.structured_content["data"]["used_online_lookup"] is False

    monkeypatch.setattr(safe_url_mod, "open_url", _mock_open_url_for_fixture_bank)
    on_res = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "allow_online_lookup": True,
            "sources": [case["input"] for case in _VALID_CASES],
        },
    )
    assert on_res.structured_content is not None
    assert on_res.structured_content["ok"] is True
    data = on_res.structured_content["data"]
    assert data["used_online_lookup"] is True
    assert len(data["citations"]) == len(_VALID_CASES)
    seen_provs = {cit["field_provenance"].get("title") for cit in data["citations"]}
    assert seen_provs == {"datacite", "openlibrary", "arxiv", "pubmed"}
    for cit in data["citations"]:
        assert cit["source_origin"] in VALID_SOURCE_ORIGINS
        assert all(d["code"] != "UNVERIFIED_METADATA" for d in cit["diagnostics"])


@pytest.mark.parametrize(
    "prov_token",
    ["datacite", "openlibrary", "arxiv", "pubmed", "doi_org"],
)
def test_verified_registry_provenance_tokens_do_not_trigger_unverified_origin(
    prov_token: str,
) -> None:
    card = SourceCard(
        source_id="S1",
        source_type=SourceType.DATASET,
        title="Verified Record",
        field_provenance={"title": prov_token, "publisher": FieldProvenance.INFERRED},
    )
    assert has_unverified_inferred_core_fields(card) is False
    origin = derive_source_origin(card)
    assert origin in VALID_SOURCE_ORIGINS
    assert origin != "unverified"


def test_pinned_url_guard_and_resolver_budget_and_pubmed_datacite_edge_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not is_pinned_registry_url(
        "http://api.datacite.org/dois/10.5281/zenodo.1",
        allowed_hosts=id_resolvers.DATACITE_ALLOWED_HOSTS,
        path_prefix="/dois/",
    )
    assert not is_pinned_registry_url(
        "https://evil.example/dois/10.5281/zenodo.1",
        allowed_hosts=id_resolvers.DATACITE_ALLOWED_HOSTS,
        path_prefix="/dois/",
    )
    assert not is_pinned_registry_url(
        "https://openlibrary.org/api/books/../secret",
        allowed_hosts=id_resolvers.OPENLIBRARY_ALLOWED_HOSTS,
        path_prefix="/api/books",
    )
    assert not is_pinned_registry_url(
        "https://export.arxiv.org:8443/api/query?id_list=2301.12345",
        allowed_hosts=id_resolvers.ARXIV_ALLOWED_HOSTS,
        path_prefix="/api/query",
    )
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    dns_hosts: list[str] = []
    connect_targets: list[tuple[str, int]] = []

    def _fake_getaddrinfo(host: str, port: int, *_args: Any, **_kwargs: Any) -> list[Any]:
        dns_hosts.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port)))]

    class _RedirectSocket:
        def __init__(self, payload: bytes) -> None:
            self._payload = io.BytesIO(payload)

        def setsockopt(self, *_args: object, **_kwargs: object) -> None:
            return None

        def settimeout(self, _value: float) -> None:
            return None

        def sendall(self, _data: bytes, *_args: object, **_kwargs: object) -> None:
            return None

        def makefile(self, *_args: object, **_kwargs: object) -> io.BytesIO:
            return self._payload

        def close(self) -> None:
            return None

    redirect_payload = (
        b"HTTP/1.1 302 Found\r\n"
        b"Location: https://evil.example/dois/10.5281/zenodo.1234567\r\n"
        b"Content-Length: 0\r\n"
        b"Connection: close\r\n\r\n"
    )

    def _redirect_tcp_connect(
        address: tuple[str, int],
        _timeout: Any,
        _source_address: Any = None,
    ) -> Any:
        connect_targets.append(address)
        return _RedirectSocket(redirect_payload)

    monkeypatch.setattr(safe_url_mod.socket, "getaddrinfo", _fake_getaddrinfo)
    monkeypatch.setattr(safe_url_mod, "_tcp_connect", _redirect_tcp_connect)
    monkeypatch.setattr(safe_url_mod, "_wrap_tls", lambda _ctx, sock, _host: sock)

    assert id_resolvers.datacite_doi_lookup("10.5281/zenodo.1234567") is None
    assert connect_targets == [("93.184.216.34", 443)]
    assert dns_hosts == ["api.datacite.org"]
    with pytest.raises(safe_url_mod.BlockedURL):
        safe_url_mod.open_url(
            "https://api.datacite.org/dois/10.5281%2Fzenodo.1234567",
            max_bytes=MAX_LOOKUP_BYTES,
            max_attempts=1,
            allowed_hosts=id_resolvers.DATACITE_ALLOWED_HOSTS,
        )
    assert "evil.example" not in dns_hosts
    pm_payload = {
        "result": {
            "987654": {
                "uid": "987654",
                "title": "Electronic locator study.",
                "authors": [{"name": "Genomics Consortium", "authtype": "CollectiveName"}],
                "source": "PLoS One",
                "pubdate": "2022",
                "volume": "17",
                "pages": "e0261234",
                "essn": "1932-6203",
            }
        }
    }
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: json_url_response(url, pm_payload),
    )
    pm_rec = id_resolvers.pubmed_lookup("987654")
    assert pm_rec is not None
    assert pm_rec["authors"] == ["Genomics Consortium"]
    assert pm_rec["article_number"] == "e0261234"
    assert "pages" not in pm_rec
    assert pm_rec["issn"] == "1932-6203"
    assert pm_rec["url"] == "https://pubmed.ncbi.nlm.nih.gov/987654/"

    dc_payload = {
        "data": {
            "id": "10.5281/zenodo.4444",
            "attributes": {
                "titles": [
                    {"title": "Main Work"},
                    {"title": "Detailed Study", "titleType": "Subtitle"},
                ],
                "creators": [{"name": "Alpha, Ann"}],
                "contributors": [
                    {
                        "contributorType": "Editor",
                        "familyName": "Beta",
                        "givenName": "Ben",
                    },
                    {
                        "contributorType": "Translator",
                        "familyName": "Gamma",
                        "givenName": "Gail",
                    },
                ],
                "container": {
                    "title": "Data Journal",
                    "volume": "4",
                    "issue": "2",
                    "firstPage": "11",
                    "lastPage": "22",
                },
                "publicationYear": 2021,
            },
        }
    }
    monkeypatch.setattr(
        safe_url_mod,
        "open_url",
        lambda url, **_kw: json_url_response(url, dc_payload),
    )
    dc_rec = id_resolvers.datacite_doi_lookup("10.5281/zenodo.4444")
    assert dc_rec is not None
    assert dc_rec["subtitle"] == "Detailed Study"
    assert dc_rec["editors"] == ["Beta, Ben"]
    assert dc_rec["translators"] == ["Gamma, Gail"]
    assert dc_rec["container"] == "Data Journal"
    assert dc_rec["pages"] == "11-22"

    resolver = EssayWriterMetadataResolver(max_lookups=1)
    assert resolver.resolve_identifier("unknown_kind", "12345") is None
    assert resolver.lookups_used == 0
    monkeypatch.setattr(resolvers_mod, "openlibrary_isbn_lookup", lambda _i: None)
    assert resolver.resolve_identifier("isbn", "9780140328721") is None
    assert resolver.lookups_used == 1
    assert resolver.resolve_identifier("isbn", "9780140328721") is None
    assert resolver.budget_exhausted is True
