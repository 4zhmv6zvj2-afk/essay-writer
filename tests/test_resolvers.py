from __future__ import annotations

import http.client
import json
from typing import Any
from urllib.parse import urlsplit

import pytest
from helpers import ESSAY, TOPIC, card_digest_for, open_sequence, source, write_upload

from essay_writer.brief.programme import FREE_RESOLVERS, PAID_RESOLVERS
from essay_writer.research.research import essay_research_summary
from essay_writer.research.resolvers import (
    FIXTURE_TITLE,
    crossref_lookup,
    fixture_crossref_fetch,
)


def test_free_and_paid_allow_lists():
    assert "crossref" in FREE_RESOLVERS
    assert "scopus" in PAID_RESOLVERS


def test_openalex_lookup_sends_the_key_when_one_is_stored(monkeypatch):
    from essay_writer.research import resolvers

    seen: dict[str, str] = {}
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-key-not-echoed")

    def fake(url):
        seen["url"] = url
        return None

    monkeypatch.setattr(resolvers, "_lookup_json", fake)
    resolvers.openalex_lookup("chokepoints")
    assert "api_key=oa-key-not-echoed" in seen["url"]


def test_openalex_lookup_sends_no_key_when_none_is_stored(monkeypatch):
    from essay_writer.research import resolvers

    seen: dict[str, str] = {}
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)

    def fake(url):
        seen["url"] = url
        return None

    monkeypatch.setattr(resolvers, "_lookup_json", fake)
    resolvers.openalex_lookup("chokepoints")
    assert "api_key" not in seen["url"]


def test_saved_crossref_sample_matches_title():
    record = crossref_lookup(FIXTURE_TITLE, fetch=fixture_crossref_fetch)
    assert record is not None
    assert record["doi"] == "10.5555/fixture-chokepoint"
    assert record["container"] == "Journal of Transport Geography"


def test_crossref_uses_year_and_author_to_pick_the_real_work():
    payload = {
        "message": {
            "items": [
                {
                    "title": ["Highly accurate protein structure prediction with AlphaFold"],
                    "DOI": "10.1/wrong-year",
                    "issued": {"date-parts": [[2019]]},
                    "author": [{"family": "Jumper"}],
                },
                {
                    "title": ["Highly accurate protein structure prediction with AlphaFold"],
                    "DOI": "10.1038/s41586-021-03819-2",
                    "issued": {"date-parts": [[2021]]},
                    "author": [{"family": "Jumper"}],
                    "container-title": ["Nature"],
                },
            ]
        }
    }
    record = crossref_lookup(
        "Highly accurate protein structure prediction with AlphaFold",
        fetch=lambda query: payload,
        year="2021",
        author="Jumper, J.",
    )
    assert record is not None
    assert record["doi"] == "10.1038/s41586-021-03819-2"


def test_crossref_refuses_a_same_title_work_from_another_year():
    payload = {
        "message": {
            "items": [
                {
                    "title": ["Deep learning"],
                    "DOI": "10.1/wrong",
                    "issued": {"date-parts": [[2019]]},
                    "author": [{"family": "LeCun"}],
                }
            ]
        }
    }
    assert crossref_lookup("Deep learning", fetch=lambda query: payload, year="2015") is None


def test_crossref_refuses_a_same_title_work_by_another_author():
    payload = {
        "message": {
            "items": [
                {
                    "title": ["Deep learning"],
                    "DOI": "10.1/wrong",
                    "issued": {"date-parts": [[2015]]},
                    "author": [{"family": "Someone"}],
                }
            ]
        }
    }
    assert crossref_lookup("Deep learning", fetch=lambda query: payload, author="LeCun, Y.") is None


def test_live_lookup_sends_the_gathered_year_and_author(monkeypatch):
    from essay_writer.research import resolvers

    seen: list[str] = []
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)

    def fake(url: str):
        seen.append(url)
        return {"message": {"items": []}, "results": []}

    monkeypatch.setattr(resolvers, "_lookup_json", fake)
    record, calls = resolvers._lookup_chain(
        "Deep learning",
        None,
        year="2015",
        author="LeCun, Y.",
    )
    assert record is None
    crossref = next(url for url in seen if urlsplit(url).hostname == "api.crossref.org")
    assert "LeCun" in crossref
    assert "2015" in crossref
    assert "type%3Ajournal-article" in crossref or "type:journal-article" in crossref
    assert any(item["name"] == "crossref" and item["result"] == "missed" for item in calls)


def test_openalex_skips_a_same_title_work_from_another_year(monkeypatch):
    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(
        resolvers,
        "_lookup_json",
        lambda url: {
            "results": [
                {
                    "title": "Deep learning",
                    "publication_year": 2019,
                    "doi": "https://doi.org/10.1/wrong",
                    "authorships": [{"author": {"display_name": "Yann LeCun"}}],
                },
                {
                    "title": "Deep learning",
                    "publication_year": 2015,
                    "doi": "https://doi.org/10.1/right",
                    "authorships": [{"author": {"display_name": "Yann LeCun"}}],
                },
            ]
        },
    )
    record = resolvers.openalex_lookup("Deep learning", year="2015", author="LeCun, Y.")
    assert record is not None
    assert record["doi"] == "10.1/right"
    assert resolvers.openalex_lookup("Deep learning", year="2014", author="LeCun, Y.") is None


def test_lookup_chain_does_not_keep_an_openalex_doi_crossref_rejected(monkeypatch):
    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda name: None)

    def fake(url: str):
        if urlsplit(url).hostname == "api.crossref.org":
            return {
                "message": {
                    "items": [
                        {
                            "title": ["Deep learning"],
                            "DOI": "10.1/wrong-year",
                            "issued": {"date-parts": [[2019]]},
                            "author": [{"family": "LeCun"}],
                        }
                    ]
                }
            }
        if urlsplit(url).hostname == "api.openalex.org":
            return {
                "results": [
                    {
                        "title": "Deep learning",
                        "publication_year": 2019,
                        "doi": "https://doi.org/10.1/also-wrong",
                        "authorships": [{"author": {"display_name": "Yann LeCun"}}],
                    }
                ]
            }
        return None

    monkeypatch.setattr(resolvers, "_lookup_json", fake)
    record, calls = resolvers._lookup_chain(
        "Deep learning",
        None,
        year="2015",
        author="LeCun, Y.",
    )
    assert record is None
    assert [item["result"] for item in calls] == ["missed", "missed"]


def test_crossref_http_error_is_a_miss_not_an_exception(monkeypatch):
    from essay_writer.research import resolvers, safe_url

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")

    def refused(url, **kwargs):
        return safe_url.Response(429, {}, b'{"message": "Too many requests"}')

    monkeypatch.setattr(resolvers.safe_url, "open_url", refused)
    assert resolvers.crossref_lookup("Deep learning", year="2015", author="LeCun, Y.") is None
    assert resolvers.openalex_lookup("Deep learning", year="2015", author="LeCun, Y.") is None

    def strange(url, **kwargs):
        return safe_url.Response(200, {}, b'{"message": "not-an-object"}')

    monkeypatch.setattr(resolvers.safe_url, "open_url", strange)
    assert resolvers.crossref_lookup("Deep learning", year="2015") is None


def test_crossref_without_a_citation_accepts_only_one_exact_title():
    two = {
        "message": {
            "items": [
                {"title": ["Deep learning"], "DOI": "10.1/first"},
                {"title": ["Deep learning"], "DOI": "10.1/second"},
            ]
        }
    }
    assert crossref_lookup("Deep learning", fetch=lambda query: two) is None
    one = {
        "message": {
            "items": [
                {"title": ["A different paper"], "DOI": "10.1/other"},
                {"title": ["  Deep   Learning "], "DOI": "10.1/only"},
            ]
        }
    }
    record = crossref_lookup("Deep learning", fetch=lambda query: one)
    assert record is not None
    assert record["doi"] == "10.1/only"
    none = {"message": {"items": [{"title": ["Something else"], "DOI": "10.1/no"}]}}
    assert crossref_lookup("Deep learning", fetch=lambda query: none) is None


def test_crossref_sends_the_contact_email_and_openalex_does_not(monkeypatch):
    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    seen: list[str] = []
    monkeypatch.setenv("ESSAY_WRITER_UNPAYWALL_EMAIL", "reader@example.com")
    monkeypatch.setattr(resolvers, "_lookup_json", lambda url: seen.append(url) or {})
    assert resolvers.crossref_lookup("Deep learning") is None
    assert resolvers.openalex_lookup("Deep learning") is None
    assert len(seen) == 2
    assert "mailto=reader%40example.com" in seen[0]
    assert "article-number" in seen[0]
    assert "mailto" not in seen[1]
    assert "per_page=" in seen[1]
    assert "per-page" not in seen[1]


def test_crossref_sample_does_not_match_other_titles():
    record = crossref_lookup("Chokepoints and crude", fetch=fixture_crossref_fetch)
    assert record is None


def test_matched_lookup_stores_doi_and_lists_crossref(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    text = f"Smith, J. (2020) {FIXTURE_TITLE}.\nThe Strait handles a large share of flows.\n"
    write_upload(workspace, text=text)
    seq = open_sequence()
    payload = source()
    payload["title"] = FIXTURE_TITLE
    payload["quote"] = "The Strait handles a large share of flows."
    draft = essay_research_summary(seq, TOPIC, "preview", [payload])
    assert draft["ok"] is True
    assert draft["sources"][0]["doi"] == "10.5555/fixture-chokepoint"
    assert any(
        item["name"] == "crossref" and item["result"] == "matched"
        for item in draft["resolvers_called"]
    )
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [payload],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["stored"] is True
    state = json.loads(
        (workspace / "Essay-writer" / ESSAY / "versions" / "1" / "state.json").read_text(
            encoding="utf-8"
        )
    )
    pack = state["research"]["summary"]["research_pack"]
    assert pack["topic"] == TOPIC
    assert pack["sources"][0]["doi"] == "10.5555/fixture-chokepoint"
    assert pack["field_provenance"]["src-1"]["doi"] == "lookup"
    assert pack["opposing_point"]["found"] is False


def test_non_matching_title_leaves_doi_blank(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    write_upload(workspace)
    seq = open_sequence()
    draft = essay_research_summary(seq, TOPIC, "preview", [source()])
    assert draft["ok"] is True
    assert "doi" not in draft["sources"][0]
    assert any(item["name"] == "crossref" for item in draft["resolvers_called"])


def test_typed_doi_without_gathered_locator_still_refused(workspace):
    seq = open_sequence()
    fake = {"doi": "10.5555/fixture-chokepoint", "title": "Anything"}
    result = essay_research_summary(seq, TOPIC, "preview", [fake])
    assert result["refused"] == "not-in-sources"


def test_typed_doi_not_in_file_still_refused(workspace, monkeypatch):
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    write_upload(workspace)
    seq = open_sequence()
    bad = source()
    bad["doi"] = "10.5555/not-in-upload"
    result = essay_research_summary(seq, TOPIC, "preview", [bad])
    assert result["refused"] == "not-in-sources"


def test_scopus_name_still_refused(workspace):
    write_upload(workspace)
    seq = open_sequence()
    bad = source()
    bad["resolver"] = "Scopus"
    result = essay_research_summary(seq, TOPIC, "preview", [bad])
    assert result["refused"] == "not-in-sources"


def test_resolver_flip_keeps_the_draft_fields(workspace, monkeypatch):
    """A second enrich that misses is not a confirm failure. The draft fields stay."""
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    text = f"Smith, J. (2020) {FIXTURE_TITLE}.\nThe Strait handles a large share of flows.\n"
    write_upload(workspace, text=text)
    seq = open_sequence()
    payload = source()
    payload["title"] = FIXTURE_TITLE
    payload["quote"] = "The Strait handles a large share of flows."
    draft = essay_research_summary(seq, TOPIC, "preview", [payload])
    assert draft["sources"][0]["doi"] == "10.5555/fixture-chokepoint"
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [payload],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["stored"] is True
    assert confirmed.get("refused") is None
    assert "saved files changed" not in confirmed.get("reason", "")
    assert confirmed["sources"][0]["doi"] == "10.5555/fixture-chokepoint"
    state = json.loads(
        (workspace / "Essay-writer" / ESSAY / "versions" / "1" / "state.json").read_text(
            encoding="utf-8"
        )
    )
    assert state["research"]["summary"]["sources"][0]["doi"] == "10.5555/fixture-chokepoint"


def test_lookup_json_handles_non_utf8_and_http_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")

    class _BadBytesResp:
        status = 200

        def __enter__(self) -> _BadBytesResp:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def read(self) -> bytes:
            return b"\xff\xfe\xfd"

    monkeypatch.setattr(resolvers.safe_url, "open_url", lambda *_a, **_k: _BadBytesResp())
    assert resolvers._lookup_json("https://example.org/bad") is None

    def _raise_http(*_a: Any, **_k: Any) -> Any:
        raise http.client.BadStatusLine("bad")

    monkeypatch.setattr(resolvers.safe_url, "open_url", _raise_http)
    assert resolvers._lookup_json("https://example.org/bad2") is None


def test_lookup_json_and_snowball_fetch_handle_recursion_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import resolvers, snowball

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")

    class _DeepJsonResp:
        status = 200

        def __enter__(self) -> _DeepJsonResp:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def read(self) -> bytes:
            return b"[" * 4000 + b"]" * 4000

    monkeypatch.setattr(resolvers.safe_url, "open_url", lambda *_a, **_k: _DeepJsonResp())
    assert resolvers._lookup_json("https://api.openalex.org/works/W1") is None
    payload, err = snowball._snowball_fetch_json("https://api.openalex.org/works/W1")
    assert payload is None
    assert isinstance(err, str) and err

    # Guarantee RecursionError path regardless of interpreter JSON decoder limits.
    def _raise_recursion(_raw: str) -> Any:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(resolvers.json, "loads", _raise_recursion)
    assert resolvers._lookup_json("https://api.openalex.org/works/W1") is None
    payload2, err2 = snowball._snowball_fetch_json("https://api.openalex.org/works/W1")
    assert payload2 is None
    assert isinstance(err2, str) and "recursion" in err2.casefold()

    # Non-dict JSON payloads still return None from _lookup_json.
    monkeypatch.setattr(resolvers.json, "loads", lambda _raw: ["not", "a", "dict"])
    assert resolvers._lookup_json("https://api.openalex.org/works/W1") is None


def test_crossref_and_openalex_records_include_title_and_authors_without_overwriting_gathered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import resolvers

    cr_msg = {
        "DOI": "10.1000/cr-1",
        "type": "book",
        "title": ["Urban Economics"],
        "author": [{"family": "Clark", "given": "Elena"}, {"name": "World Bank"}],
        "publisher": "Academic Press",
        "publisher-location": "London",
        "edition-number": "3",
        "issued": {"date-parts": [[2020]]},
    }
    cr_rec = resolvers._record_from_crossref_message(cr_msg)
    assert cr_rec["title"] == "Urban Economics"
    assert cr_rec["authors"] == ["Clark, Elena", "World Bank"]
    assert cr_rec["edition"] == "3"
    assert cr_rec["publisher"] == "Academic Press"
    assert cr_rec["place"] == "London"
    assert cr_rec["source_type"] == "book"

    oa_work = {
        "title": "Deep Learning in Practice",
        "publication_year": 2022,
        "doi": "https://doi.org/10.1000/oa-1",
        "authorships": [
            {"author": {"display_name": "Ada Lovelace"}},
            {"raw_author_name": "Grace Hopper"},
        ],
    }
    from essay_writer.research import openalex_parse

    oa_rec = openalex_parse.record_from_openalex_work(oa_work)
    assert oa_rec["title"] == "Deep Learning in Practice"
    assert oa_rec["authors"] == ["Ada Lovelace", "Grace Hopper"]
    assert oa_rec["year"] == "2022"
    assert oa_rec["doi"] == "10.1000/oa-1"

    # Sparse records never invent missing title/authors/year/edition
    assert "title" not in resolvers._record_from_crossref_message({"DOI": "10.1000/empty"})
    assert "authors" not in resolvers._record_from_crossref_message({"DOI": "10.1000/empty"})
    assert "edition" not in resolvers._record_from_crossref_message({"DOI": "10.1000/empty"})
    assert "title" not in openalex_parse.record_from_openalex_work({"doi": "10.1000/empty"})
    assert "authors" not in openalex_parse.record_from_openalex_work({"doi": "10.1000/empty"})
    assert "year" not in openalex_parse.record_from_openalex_work({"doi": "10.1000/empty"})

    # apply_lookup_fields still never injects title/authors/year onto Essay Writer gathered sources
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _name: None)
    monkeypatch.setattr(
        resolvers.safe_url,
        "open_url",
        lambda url, **_kw: (
            resolvers.safe_url.Response(200, {}, json.dumps({"message": cr_msg}).encode("utf-8"))
            if "api.crossref.org/works/10.1000" in url
            else resolvers.safe_url.Response(404, {}, b"{}")
        ),
    )
    gathered = {
        "id": "src-1",
        "locator": "uploads/MOD1/paper.pdf",
        "doi": "10.1000/cr-1",
    }
    updated, _calls, _prov = resolvers.apply_lookup_fields(
        gathered, "Paper text with 10.1000/cr-1."
    )
    assert updated["publisher"] == "Academic Press"
    assert "title" not in updated
    assert "authors" not in updated
    assert "year" not in updated


def test_year_int_and_records_reject_huge_and_non_ascii_digit_strings() -> None:
    from essay_writer.research import openalex_parse, resolvers

    for bad_year in ("9" * 10000, "\u00b2", "\u0662\u0660\u0662\u0660", "12345", True, False):
        assert resolvers._year_int(bad_year) is None, repr(bad_year)

    assert resolvers._year_int("2024") == 2024
    assert resolvers._year_int(" 6 ") == 6
    assert resolvers._year_int(2020) == 2020

    oa_huge = openalex_parse.record_from_openalex_work({"publication_year": "9" * 10000})
    assert "year" not in oa_huge
    oa_unicode = openalex_parse.record_from_openalex_work({"publication_year": "\u00b2"})
    assert "year" not in oa_unicode
    cr_huge = resolvers._record_from_crossref_message({"issued": {"date-parts": [["9" * 10000]]}})
    assert "published_date" not in cr_huge
    cr_unicode = resolvers._record_from_crossref_message({"issued": {"date-parts": [["\u00b2"]]}})
    assert "published_date" not in cr_unicode


def test_crossref_and_openalex_strip_control_bidi_guard_types_and_cap_lists_and_lengths() -> None:
    from essay_writer.research import openalex_parse, resolvers

    cr_dirty = {
        "DOI": "10.1000/clean\x00doi\u202e",
        "title": ["Safe\x00Title\x0b\x1f\u202e\u2066" + ("T" * 2500)],
        "subtitle": ["Sub\x07title\u200f"],
        "container-title": ["Jour\x00nal\u202a"],
        "publisher": "Pub\x0clisher\u200e" + ("P" * 250),
        "publisher-location": "Lon\x08don\u2069",
        "edition-number": "2\x00nd\u202c" + ("E" * 250),
        "institution": [{"name": "Uni\x00versity\u202d"}],
        "author": [
            {"family": {"a": 1}, "given": True},
            {"family": ["bad"], "given": 123},
            {"name": 42, "literal": {"x": "y"}},
            {"family": "Sm\x00ith\u202e", "given": "A\x07da\u200e"},
            *[{"family": f"Author{i:03d}", "given": "Test"} for i in range(1, 130)],
            {"family": "ZetaFinal", "given": "Last"},
        ],
        "editor": [{"family": "Ed\x00itor\u202e", "given": "One"}, {"family": 999}],
        "translator": [{"family": "Trans\x07lator\u2066", "given": "Two"}, {"given": ["no"]}],
        "updated-by": [
            {
                "DOI": "10.1000/ret\x00\u202e",
                "type": "retraction",
                "label": "Retraction",
            }
        ],
    }
    cr_rec = resolvers._record_from_crossref_message(cr_dirty)
    assert "\x00" not in cr_rec["title"] and "\x0b" not in cr_rec["title"]
    assert "\u202e" not in cr_rec["title"] and "\u2066" not in cr_rec["title"]
    assert len(cr_rec["title"]) == 2000
    assert cr_rec["subtitle"] == "Subtitle"
    assert cr_rec["container"] == "Journal"
    assert len(cr_rec["publisher"]) == 200
    assert cr_rec["publisher"].startswith("Publisher")
    assert cr_rec["place"] == "London"
    assert len(cr_rec["edition"]) == 200
    assert cr_rec["edition"].startswith("2nd")
    assert cr_rec["institution"] == "University"
    assert cr_rec["retraction_doi"] == "10.1000/ret"
    assert len(cr_rec["authors"]) == 100
    assert cr_rec["authors"][0] == "Smith, Ada"
    assert cr_rec["authors"][-1] == "ZetaFinal, Last"
    assert all("{" not in a and "True" not in a for a in cr_rec["authors"])
    assert cr_rec["editors"] == ["Editor, One"]
    assert cr_rec["translators"] == ["Translator, Two"]

    oa_dirty = {
        "title": "OA\x00Title\u202e" + ("X" * 2500),
        "publication_year": 2023,
        "doi": "https://doi.org/10.1000/oa\x00clean",
        "authorships": [
            {"author": {"display_name": {"not": "str"}}, "raw_author_name": 123},
            {"author": {"display_name": "Ada\x00 Lovelace\u202e"}},
            *[{"author": {"display_name": f"Person {i:03d}"}} for i in range(1, 120)],
            {"author": {"display_name": "Final Author"}},
        ],
        "primary_location": {
            "source": {
                "display_name": "Open\x07 Journal\u200f",
                "host_organization_name": "Host\x0c Org\u2066",
            }
        },
    }
    oa_rec = openalex_parse.record_from_openalex_work(oa_dirty)
    assert len(oa_rec["title"]) == 2000
    assert oa_rec["title"].startswith("OATitle")
    assert "\x00" not in oa_rec["title"] and "\u202e" not in oa_rec["title"]
    assert len(oa_rec["authors"]) == 100
    assert oa_rec["authors"][0] == "Ada Lovelace"
    assert oa_rec["authors"][-1] == "Final Author"
    assert oa_rec["container"] == "Open Journal"
    assert oa_rec["publisher"] == "Host Org"


def test_openalex_and_unpaywall_oa_mirror_priority_and_preservation(monkeypatch):
    from essay_writer.research import openalex_parse, resolvers, search, snowball
    from essay_writer.research.oa_links import (
        extract_openalex_oa_urls,
        extract_unpaywall_oa_urls,
    )

    assert "locations" in snowball._SNOWBALL_SEED_SELECT.split(",")
    assert "locations" in snowball._SNOWBALL_WORK_SELECT.split(",")

    work = {
        "best_oa_location": {
            "pdf_url": "https://publisher.example/article.pdf",
            "landing_page_url": "https://publisher.example/article",
            "is_oa": True,
        },
        "locations": [
            {
                "pdf_url": None,
                "landing_page_url": "https://closed.example/paywall",
                "is_oa": False,
            },
            {
                "pdf_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/pdf/main.pdf",
                "landing_page_url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/",
                "is_oa": True,
            },
            {
                "pdf_url": "javascript:alert(1)",
                "landing_page_url": "https://arxiv.org/abs/2401.00001",
                "is_oa": True,
            },
            {
                "pdf_url": "https://bad.example/ctrl\n.pdf",
                "landing_page_url": "https://zenodo.org/records/123",
                "is_oa": True,
            },
        ],
        "open_access": {"is_oa": True, "oa_url": "https://publisher.example/oa-entry"},
    }
    mirrors = extract_openalex_oa_urls(work, limit=5)
    assert mirrors == [
        "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/pdf/main.pdf",
        "https://publisher.example/article.pdf",
        "https://arxiv.org/abs/2401.00001",
        "https://zenodo.org/records/123",
        "https://publisher.example/oa-entry",
    ]

    unpaywall_payload = {
        "best_oa_location": {
            "url_for_pdf": "https://publisher.example/up.pdf",
            "url_for_landing_page": "https://publisher.example/up",
        },
        "oa_locations": [
            {
                "url_for_pdf": "https://europepmc.org/articles/PMC99/pdf/x.pdf",
                "url_for_landing_page": "https://europepmc.org/article/PMC/99",
            },
            {
                "url_for_pdf": "https://repository.uni.ac.uk/id/1/paper.pdf",
                "url_for_landing_page": "https://repository.uni.ac.uk/id/1",
            },
        ],
    }
    up_mirrors = extract_unpaywall_oa_urls(unpaywall_payload, limit=5)
    assert up_mirrors[:3] == [
        "https://europepmc.org/articles/PMC99/pdf/x.pdf",
        "https://repository.uni.ac.uk/id/1/paper.pdf",
        "https://publisher.example/up.pdf",
    ]

    hit: dict[str, Any] = {}
    hit.update(openalex_parse.openalex_oa_urls(work, limit=5))
    assert hit["oa_url"] == "https://publisher.example/oa-entry"
    assert hit["pdf_url"] == "https://publisher.example/article.pdf"
    assert hit["oa_urls"][0] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/pdf/main.pdf"

    # Unpaywall mirrors merge into _card_hits_for_summary even when OpenAlex already has oa_url.
    card = {
        "openalex": {
            "hits": [
                {
                    "title": "Mirror Test",
                    "doi": "10.1000/mirror",
                    "oa_url": "https://publisher.example/oa-entry",
                    "oa_urls": ["https://publisher.example/oa-entry"],
                }
            ]
        },
        "consensus": {"hits": []},
        "unpaywall": [
            {
                "doi": "10.1000/mirror",
                "oa_url": "https://publisher.example/up.pdf",
                "oa_urls": up_mirrors,
            }
        ],
    }
    merged_hits = search._card_hits_for_summary(card)
    assert len(merged_hits) == 1
    assert merged_hits[0]["oa_url"] == "https://publisher.example/oa-entry"
    assert "https://europepmc.org/articles/PMC99/pdf/x.pdf" in merged_hits[0]["oa_urls"]
    assert "https://repository.uni.ac.uk/id/1/paper.pdf" in merged_hits[0]["oa_urls"]

    # resolvers.unpaywall_lookup keeps primary url and adds oa_urls.
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setattr(resolvers, "_lookup_json", lambda _url: unpaywall_payload)
    rec = resolvers.unpaywall_lookup("10.1000/mirror", "student@example.org")
    assert rec is not None
    assert rec["url"] == "https://publisher.example/up"
    assert rec["oa_urls"][0] == "https://europepmc.org/articles/PMC99/pdf/x.pdf"


def test_openalex_parse_canonical_helpers_and_security_guards() -> None:
    from essay_writer.research import openalex_parse

    index = {
        "bad": [-1, True],
        "Hello": [0],
        "<jats:italic>world</jats:italic>": [1],
        "oa-tok-12345": [2],
        "&amp;": [3],
        "friends": [4],
    }
    rebuilt = openalex_parse.openalex_abstract_from_index(
        index,
        extra_secrets=("oa-tok-12345",),
    )
    assert "<jats:" not in rebuilt
    assert "oa-tok-12345" not in rebuilt
    assert "Hello world" in rebuilt and "& friends" in rebuilt

    entity_secret = {"&#111;a-tok-99999": [0], "summary": [1]}
    assert "oa-tok-99999" not in openalex_parse.openalex_abstract_from_index(
        entity_secret,
        extra_secrets=("oa-tok-99999",),
    )

    placeholder_idx = {"No": [0], "abstract": [1], "available.": [2]}
    assert openalex_parse.openalex_abstract_from_index(placeholder_idx, drop_placeholder=True) == ""

    assert (
        len(
            openalex_parse.openalex_abstract_from_index(
                {"word": list(range(10))},
                max_words=3,
                max_chars=12,
            )
        )
        <= 12
    )

    secret = "oa+key/secret=99"
    encoded_secret = "oa%2Bkey%2Fsecret%3D99"
    oa_work: dict[str, Any] = {
        "best_oa_location": {
            "pdf_url": f"https://publisher.example/p.pdf?api_key={encoded_secret}",
            "is_oa": True,
        },
        "locations": [
            {
                "pdf_url": "https://arxiv.org/pdf/2501.00001.pdf",
                "is_oa": True,
            },
            {
                "pdf_url": "https://evil.example/u.pdf?contact=alice@example.org",
                "is_oa": True,
            },
        ],
        "open_access": {
            "is_oa": True,
            "oa_url": "https://example.org/clean-oa",
        },
    }
    assert (
        openalex_parse.openalex_oa_pdf_url(oa_work, extra_secrets=(secret,))
        == "https://arxiv.org/pdf/2501.00001.pdf"
    )
    oa_links = openalex_parse.openalex_oa_urls(oa_work, extra_secrets=(secret,))
    assert "pdf_url" not in oa_links
    assert oa_links["oa_url"] == "https://example.org/clean-oa"
    assert oa_links["oa_urls"] == [
        "https://arxiv.org/pdf/2501.00001.pdf",
        "https://example.org/clean-oa",
    ]

    assert openalex_parse.is_pinned_openalex_url("https://api.openalex.org/works?filter=cites:W1")
    for hostile in (
        "http://api.openalex.org/works?filter=cites:W1",
        "https://api.openalex.org:8443/works?filter=cites:W1",
        "https://api.openalex.org.evil.example/works?filter=cites:W1",
        "https://:@api.openalex.org/works?filter=cites:W1",
        "https://api.openalex.org@example.invalid/works?filter=cites:W1",
        "https://api.openalex.org/works/..%2fsecret?filter=cites:W1",
        "https://api.openalex.org/works\\bad?filter=cites:W1",
        "https://api.openalex.org/works?filter=cites:W1#frag",
        "https://api.openalex.org/authors?filter=cites:W1",
    ):
        assert not openalex_parse.is_pinned_openalex_url(hostile), hostile
        assert (
            openalex_parse.validated_openalex_cited_by_url(hostile, per_page=5, api_key=None)
            is None
        ), hostile
    rebuilt_url = openalex_parse.validated_openalex_cited_by_url(
        "https://api.openalex.org/works?filter=cites:W42&api_key=attacker",
        per_page=10,
        api_key="real-key",
    )
    assert rebuilt_url is not None
    assert "attacker" not in rebuilt_url
    assert "api_key=real-key" in rebuilt_url
    assert "per-page=10" in rebuilt_url

    meta_work: dict[str, Any] = {
        "cited_by_count": 42,
        "primary_topic": {"display_name": "<jats:b>Transit Equity</jats:b>\x00"},
        "primary_location": {"source": {"display_name": "<i>Journal of Policy</i>"}},
        "biblio": {"volume": 12, "issue": "3", "first_page": "10", "last_page": "25"},
        "authorships": [
            {"author": {"display_name": "Ada Lovelace"}},
            {"author": {"display_name": "Grace Hopper"}},
            {"author": {"display_name": "Alan Turing"}},
        ],
    }
    assert openalex_parse.openalex_cited_by_count(meta_work) == 42
    assert openalex_parse.openalex_cited_by_count({"cited_by_count": True}) is None
    assert openalex_parse.openalex_cited_by_count({"cited_by_count": -1}) is None
    assert openalex_parse.openalex_primary_topic(meta_work) == "Transit Equity"
    assert (
        openalex_parse.openalex_primary_topic({"primary_topic": "Policy <jats:i>Design</jats:i>"})
        == "Policy Design"
    )
    assert openalex_parse.openalex_journal(meta_work) == "Journal of Policy"
    assert openalex_parse.openalex_biblio_fields(meta_work) == {
        "journal": "Journal of Policy",
        "volume": "12",
        "issue": "3",
        "pages": "10-25",
    }
    assert openalex_parse.openalex_biblio_fields({"biblio": {"last_page": "7"}}) == {"pages": "7"}
    assert openalex_parse.openalex_authors(meta_work, limit=2, preserve_last=False) == [
        "Ada Lovelace",
        "Grace Hopper",
    ]
    assert openalex_parse.openalex_authors(meta_work, limit=2, preserve_last=True) == [
        "Ada Lovelace",
        "Alan Turing",
    ]


def test_openalex_parse_carryover_security_hardening_and_bounds() -> None:
    from essay_writer.research import openalex_parse

    # 1. openalex_oa_url & record_from_openalex_work validate landing_page_url and extra_secrets.
    secret = "oa-landing-secret-8888"
    for bad_landing in (
        "javascript:alert(1)",
        "https://user:pass@example.org/landing",
        "https://example.org/landing\nheader",
        f"https://example.org/landing?api_key={secret}",
        "https://example.org/landing?contact=alice@example.org",
    ):
        work = {"primary_location": {"landing_page_url": bad_landing}}
        assert openalex_parse.openalex_oa_url(work, extra_secrets=(secret,)) is None, bad_landing
        rec = openalex_parse.record_from_openalex_work(work, extra_secrets=(secret,))
        assert "url" not in rec, bad_landing

    # Safe fallback landing page still returned, and unsafe primary OA candidate falls through.
    fallback_work = {
        "best_oa_location": {
            "pdf_url": f"https://example.org/leak.pdf?k={secret}",
            "is_oa": True,
        },
        "primary_location": {"landing_page_url": "https://example.org/clean-landing"},
    }
    assert (
        openalex_parse.openalex_oa_url(fallback_work, extra_secrets=(secret,))
        == "https://example.org/clean-landing"
    )
    assert (
        openalex_parse.record_from_openalex_work(fallback_work, extra_secrets=(secret,))["url"]
        == "https://example.org/clean-landing"
    )

    # 2. openalex_abstract_from_index early returns for non-positive limits.
    sample_idx = {"Hello": [0], "world": [1]}
    assert openalex_parse.openalex_abstract_from_index(sample_idx, max_words=0) == ""
    assert openalex_parse.openalex_abstract_from_index(sample_idx, max_words=-1) == ""
    assert openalex_parse.openalex_abstract_from_index(sample_idx, max_word_len=0) == ""
    assert openalex_parse.openalex_abstract_from_index(sample_idx, max_chars=0) == ""

    # 3. openalex_abstract_from_index strips C1 controls, bidi, zero-width, and Unicode Tag chars.
    dirty_idx = {"Alpha\x85\u200b\u202e\U000e0001beta": [0], "gamma\x7f": [1]}
    cleaned = openalex_parse.openalex_abstract_from_index(dirty_idx)
    assert cleaned == "Alpha beta gamma"
    assert all(ch not in cleaned for ch in ("\x85", "\u200b", "\u202e", "\U000e0001", "\x7f"))

    # 4. Scrub-before-truncate across max_chars, max_word_len, author, journal, and biblio.
    straddle_secret = "tokSECRETvalue999"
    idx_straddle = {"a": [0], "b": [1], "c": [2], f"zz{straddle_secret}": [3]}
    res_abs = openalex_parse.openalex_abstract_from_index(
        idx_straddle, max_chars=14, extra_secrets=(straddle_secret,)
    )
    assert "tokSEC" not in res_abs and straddle_secret not in res_abs

    res_word = openalex_parse.openalex_abstract_from_index(
        {f"xx{straddle_secret}": [0]}, max_word_len=8, extra_secrets=(straddle_secret,)
    )
    assert "tokSEC" not in res_word and straddle_secret not in res_word

    long_author = "A" * 195 + straddle_secret
    res_author = openalex_parse.openalex_author_entry(
        {"author": {"display_name": long_author}},
        extra_secrets=(straddle_secret,),
    )
    assert "tokSEC" not in res_author and straddle_secret not in res_author
    assert len(res_author) <= 200

    res_given_family = openalex_parse.openalex_author_entry(
        {"author": {"given": "G" * 195, "family": straddle_secret}},
        extra_secrets=(straddle_secret,),
    )
    assert "tokSEC" not in res_given_family and straddle_secret not in res_given_family

    long_journal = "J" * 495 + straddle_secret
    res_journal = openalex_parse.openalex_journal(
        {"primary_location": {"source": {"display_name": long_journal}}},
        extra_secrets=(straddle_secret,),
    )
    assert res_journal is not None
    assert "tokSEC" not in res_journal and straddle_secret not in res_journal
    assert len(res_journal) <= 500

    long_biblio = "V" * 195 + straddle_secret
    res_biblio = openalex_parse.openalex_biblio_fields(
        {"biblio": {"volume": long_biblio}},
        extra_secrets=(straddle_secret,),
    )
    assert "tokSEC" not in res_biblio["volume"] and straddle_secret not in res_biblio["volume"]
    assert len(res_biblio["volume"]) <= 200

    # 5. validated_openalex_cited_by_url enforces OpenAlex cites:W... syntax.
    multi_valid = openalex_parse.validated_openalex_cited_by_url(
        "https://api.openalex.org/works?filter=cites:W1|W23",
        per_page=10,
        api_key=None,
    )
    assert multi_valid is not None and "cites%3AW1%7CW23" in multi_valid
    for bad_filter_url in (
        "https://api.openalex.org/works?filter=cites:W1,is_retracted:false",
        "https://api.openalex.org/works?filter=doi:10.1000/abc",
        "https://api.openalex.org/works?filter=cites:w1",
        "https://api.openalex.org/works?filter=cites:W1234567890123456",
        "https://api.openalex.org/works?filter=cites:W1|bad",
    ):
        assert (
            openalex_parse.validated_openalex_cited_by_url(
                bad_filter_url, per_page=10, api_key=None
            )
            is None
        ), bad_filter_url

    # 6. openalex_primary_topic and oversized openalex_abstract_from_index words sanitize before scrubbing.
    split_tag_secret = "oa-<jats:i>SPLIT</jats:i>\u200b-9999"
    topic_res = openalex_parse.openalex_primary_topic(
        {"primary_topic": {"display_name": f"Transit {split_tag_secret}"}},
        extra_secrets=("oa-SPLIT-9999",),
    )
    assert "oa-SPLIT-9999" not in topic_res and "SPLIT" not in topic_res

    oversized_word = "pp" + split_tag_secret
    abs_split = openalex_parse.openalex_abstract_from_index(
        {oversized_word: [0]},
        max_word_len=24,
        extra_secrets=("oa-SPLIT-9999",),
    )
    assert "oa-SPLIT-9999" not in abs_split and "SPLIT" not in abs_split
    assert "oa-" not in abs_split and "<jats:" not in abs_split


def test_no_inspect_signature_reflection_in_research_or_research_ops() -> None:
    import ast
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    targets = [
        *sorted((repo / "src" / "essay_writer" / "research").glob("*.py")),
        repo / "src" / "essay_writer" / "engine" / "research_ops.py",
    ]
    offenders: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(repo).as_posix()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "signature"
                and isinstance(node.value, ast.Name)
                and node.value.id == "inspect"
            ):
                offenders.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom) and node.module == "inspect":
                if any(alias.name == "signature" for alias in node.names):
                    offenders.append(f"{rel}:{node.lineno}")
    assert offenders == [], f"Found forbidden inspect.signature reflection: {offenders}"


@pytest.mark.parametrize("mode", ["off", "fixture", "weird"])
def test_resolvers_fail_closed_on_non_live_modes(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", mode)

    def _forbid(*_a: Any, **_k: Any) -> Any:
        raise AssertionError(f"open_url must not be called in mode={mode!r}")

    monkeypatch.setattr(resolvers.safe_url, "open_url", _forbid)
    assert resolvers._lookup_json("https://api.crossref.org/works/10.1000/a") is None
    assert resolvers.crossref_doi_lookup("10.1000/a") is None
    assert resolvers.crossref_lookup("Deep learning") is None
    assert resolvers.openalex_lookup("Deep learning") is None
    # Injected fetch= callable continues to work in non-live modes.
    assert resolvers.crossref_lookup(FIXTURE_TITLE, fetch=fixture_crossref_fetch) is not None
    if mode == "fixture":
        assert resolvers.doi_org_lookup(resolvers.FIXTURE_SAMPLE["doi"]) == dict(
            resolvers.FIXTURE_SAMPLE
        )
        assert resolvers.unpaywall_lookup(resolvers.FIXTURE_SAMPLE["doi"], "student@example.org")
    else:
        assert resolvers.doi_org_lookup(resolvers.FIXTURE_SAMPLE["doi"]) is None
        assert (
            resolvers.unpaywall_lookup(resolvers.FIXTURE_SAMPLE["doi"], "student@example.org")
            is None
        )
        assert resolvers._lookup_chain(FIXTURE_TITLE, resolvers.FIXTURE_SAMPLE["doi"]) == (None, [])


def test_lookup_json_bounds_deadline_and_attempts_and_validates_lookup_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-token-42")
    captured: dict[str, Any] = {}

    class _OkResp:
        status = 200

        def __enter__(self) -> _OkResp:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def read(self) -> bytes:
            return b'{"ok": true}'

    def _spy_open_url(url: str, **kwargs: Any) -> _OkResp:
        captured["url"] = url
        captured.update(kwargs)
        return _OkResp()

    monkeypatch.setattr(resolvers.safe_url, "open_url", _spy_open_url)
    assert resolvers._lookup_json("https://api.crossref.org/works/10.1000/x") == {"ok": True}
    assert captured["deadline_seconds"] == resolvers.LOOKUP_TIMEOUT
    assert captured["max_attempts"] == 1

    # doi_org_lookup skips invalid, userinfo, BiDi, control-char, and secret-bearing URLs.
    monkeypatch.setattr(
        resolvers.safe_url,
        "open_url",
        lambda _url, **_kw: resolvers.safe_url.Response(
            200,
            {},
            json.dumps(
                {
                    "values": [
                        {"type": "URL", "data": {"value": "javascript:alert(1)"}},
                        {"type": "URL", "data": {"value": "https://user:pass@example.org/x"}},
                        {"type": "URL", "data": {"value": "https://example.org/\u202eevil"}},
                        {
                            "type": "URL",
                            "data": {"value": "https://example.org/a?k=oa-secret-token-42"},
                        },
                        {
                            "type": "URL",
                            "data": {"value": "https://example.org/a?e=reader@example.com"},
                        },
                        {"type": "URL", "data": {"value": "https://example.org/clean"}},
                    ]
                }
            ).encode("utf-8"),
        ),
    )
    assert resolvers.doi_org_lookup("10.1000/test") == {
        "doi": "10.1000/test",
        "url": "https://example.org/clean",
    }

    # unpaywall_lookup rejects bad landing URL and falls back to validated mirror.
    monkeypatch.setattr(
        resolvers,
        "_lookup_json",
        lambda _url: {
            "best_oa_location": {
                "url_for_landing_page": "https://example.org/\u202ebad?email=student@example.org"
            },
            "oa_locations": [
                {"url_for_pdf": "https://example.org/leak?email=student%40example.org"},
                {"url_for_pdf": "https://europepmc.org/articles/PMC1/pdf/clean.pdf"},
            ],
        },
    )
    rec = resolvers.unpaywall_lookup("10.1000/test", "student@example.org")
    assert rec == {
        "url": "https://europepmc.org/articles/PMC1/pdf/clean.pdf",
        "oa_urls": ["https://europepmc.org/articles/PMC1/pdf/clean.pdf"],
    }


def test_crossref_and_doi_org_lookup_enforce_5s_pinning_and_strict_doi_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json as json_mod

    from essay_writer.research import resolvers

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "live")
    monkeypatch.delenv("ESSAY_WRITER_UNPAYWALL_EMAIL", raising=False)
    monkeypatch.setattr("essay_writer.workspace.setup_store.read_setup_secret", lambda _name: None)

    calls: list[tuple[str, dict[str, Any]]] = []
    responses: list[dict[str, Any]] = [
        {"message": {"DOI": "10.1000/target", "title": ["Exact Match"]}},
        {"message": {"title": ["Missing DOI"]}},
        {"message": {"DOI": "not-a-doi", "title": ["Malformed DOI"]}},
        {"message": {"DOI": "10.1000/other", "title": ["Wrong DOI"]}},
        {"values": [{"type": "URL", "data": {"value": "https://example.org/landing"}}]},
    ]

    def _spy_open(url: str, **kwargs: Any) -> Any:
        calls.append((url, kwargs))
        body = json_mod.dumps(responses.pop(0)).encode("utf-8")
        return resolvers.safe_url.Response(200, {}, body)

    monkeypatch.setattr(resolvers.safe_url, "open_url", _spy_open)

    hit = resolvers.crossref_doi_lookup("10.1000/Target")
    assert hit is not None and hit["doi"] == "10.1000/target"
    assert resolvers.crossref_doi_lookup("10.1000/target") is None
    assert resolvers.crossref_doi_lookup("10.1000/target") is None
    assert resolvers.crossref_doi_lookup("10.1000/target") is None
    assert resolvers.doi_org_lookup("10.1000/target") == {
        "doi": "10.1000/target",
        "url": "https://example.org/landing",
    }

    assert len(calls) == 5
    for url, kw in calls[:4]:
        assert url == "https://api.crossref.org/works/10.1000%2Ftarget"
        assert kw["timeout"] == 5.0
        assert kw["deadline_seconds"] == 5.0
        assert kw["max_attempts"] == 1
        assert kw["allowed_hosts"] == frozenset({"api.crossref.org"})

    doi_url, doi_kw = calls[4]
    assert doi_url == "https://doi.org/api/handles/10.1000/target"
    assert doi_kw["timeout"] == 5.0
    assert doi_kw["deadline_seconds"] == 5.0
    assert doi_kw["max_attempts"] == 1
    assert doi_kw["allowed_hosts"] == frozenset({"doi.org"})
