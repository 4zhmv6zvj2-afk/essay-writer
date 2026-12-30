"""Tests for CTR 13th SourceCard extensions, Lean wire encoder/decoder, and HarvardCtrPlugin routing."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from camp_cite.coerce import mapping_to_source_card, source_card_to_mapping
from camp_cite.model import (
    CitationCluster,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
    TextRun,
)
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError

ROOT = Path(__file__).resolve().parents[3]


def _find_live_cli() -> Path | None:
    env_path = os.environ.get("CAMP_CITE_CLI_PATH", "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p
    sibling = ROOT.parent / "camp-cite-lean" / ".lake" / "build" / "bin" / "camp-cite-cli"
    if sibling.is_file():
        return sibling
    return None


def _book_card(source_id: str = "B1", **overrides: Any) -> SourceCard:
    base: dict[str, Any] = {
        "source_id": source_id,
        "source_type": SourceType.BOOK,
        "authors": (Contributor(family="Patel", given="Riya"),),
        "published_date": PartialDate(year=2024),
        "title": "Coastal Engineering",
        "subtitle": "Methods in Scotland",
        "edition": "2",
        "publisher": "Northbridge Press",
        "publisher_place": "London",
    }
    base.update(overrides)
    return SourceCard(**base)


def test_source_card_new_optional_fields_defaults_and_coerce_round_trip() -> None:
    schema = json.loads((ROOT / "contracts" / "camp-cite-schema.json").read_text(encoding="utf-8"))
    assert schema["schemaVersion"] == 2

    plain = SourceCard(source_id="MIN1", title="Minimal")
    assert plain.ctr_section == ""
    assert plain.original_language == ""
    assert plain.reprint_note == ""
    assert plain.medium == ""
    assert plain.recipient == ""
    assert plain.description == ""
    assert plain.in_text_only is False

    camel = mapping_to_source_card(
        {
            "source_id": "CTR1",
            "source_type": "book",
            "title": "Les Miserables",
            "ctrSection": "G1.9",
            "originalLanguage": "French",
            "reprintNote": "Reprint. Originally published 1862",
            "medium": "Audiobook",
            "recipient": "A. Smith",
            "description": "Annotated edition",
            "inTextOnly": "true",
        }
    )
    assert camel.ctr_section == "G1.9"
    assert camel.original_language == "French"
    assert camel.reprint_note == "Reprint. Originally published 1862"
    assert camel.medium == "Audiobook"
    assert camel.recipient == "A. Smith"
    assert camel.description == "Annotated edition"
    assert camel.in_text_only is True

    mapped = source_card_to_mapping(camel)
    assert mapped["ctr_section"] == "G1.9"
    assert mapped["original_language"] == "French"
    assert mapped["reprint_note"] == "Reprint. Originally published 1862"
    assert mapped["medium"] == "Audiobook"
    assert mapped["recipient"] == "A. Smith"
    assert mapped["description"] == "Annotated edition"
    assert mapped["in_text_only"] is True

    round_tripped = mapping_to_source_card(mapped)
    assert round_tripped.ctr_section == camel.ctr_section
    assert round_tripped.original_language == camel.original_language
    assert round_tripped.reprint_note == camel.reprint_note
    assert round_tripped.medium == camel.medium
    assert round_tripped.recipient == camel.recipient
    assert round_tripped.description == camel.description
    assert round_tripped.in_text_only is True


def test_sanitize_clean_text_nfc_and_forbidden_control_stripping() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import sanitize_clean_text

    decomposed = "Cafe\u0301"
    dirty = (
        f"\x00\x09\x0a\x0d\x1f{decomposed}\x7f\x80\x9f\u061c\u200e\u200f\u202a\u202e\u2066\u2069-OK"
    )
    cleaned = sanitize_clean_text(dirty)
    assert cleaned == "Caf\u00e9-OK"
    assert "\u0301" not in cleaned


@pytest.mark.parametrize(
    ("raw", "is_doi", "expected"),
    [
        ("10.1000/abc.123.", True, "https://doi.org/10.1000/abc.123"),
        ("doi: 10.1000/xyz.", True, "https://doi.org/10.1000/xyz"),
        ("http://dx.doi.org/10.1000/old.", True, "https://doi.org/10.1000/old"),
        ("10.5555/bare.in.url", False, "https://doi.org/10.5555/bare.in.url"),
        ("doi:10.5555/prefixed.in.url.", False, "https://doi.org/10.5555/prefixed.in.url"),
        ("  HTTPS://Example.org/path/page.  ", False, "https://Example.org/path/page"),
        ("http://example.org/a", False, "http://example.org/a"),
        ("https://[::1]:8080/a", False, "https://[::1]:8080/a"),
        ("https://127.0.0.1:8080/a", False, "https://127.0.0.1:8080/a"),
        ("https://example.org/a@b", False, "https://example.org/a@b"),
        ("https://doi.org/10.1000.123/abc", True, "https://doi.org/10.1000.123/abc"),
        ("https://example.org/q?a=1<2>3", False, None),
        ('https://example.org/a"b', False, None),
        ("https://example.org/a{b}", False, None),
        ("https://example.org/a^b", False, None),
        ("https://example.org/a`b", False, None),
        ("https://example.org/a|b", False, None),
        ("https://example.org/a\\b", False, None),
        ("https://example.org/a\nb", False, None),
        ("https://example.org/a\u202eb", False, None),
        ("https://example.org/a\x1b", False, None),
        ("https://example.org/a\x9b", False, None),
        ("https://example.org/a\u200cb", False, None),
        ("https://example.org/a\u034fb", False, None),
        ("https://example.org/a\U000e0080b", False, None),
        ("https://example.org/a\u2800b", False, None),
        ("https://example.org/a\u3164b", False, None),
        ("https://-bad.example.org/a", False, None),
        ("https://bad-.example.org/a", False, None),
        ("https://user:pass@example.org/a", False, None),
        ("https://example.org:99999/a", False, None),
        ("https://example.org:0/a", False, None),
        ("https://example.org:080/a", False, None),
        ("https://example.org:/a", False, None),
        ("https://example.org./a", False, None),
        ("https://[fe80::1%eth0]/a", False, None),
        ("https://example.org/..", False, None),
        ("https://example.org/a/..", False, None),
        ("https://example.org/a..", False, None),
        ("https://example.org/.", False, None),
        ("https://doi.org/10.1000/a<b>c", True, None),
        ("10.1000/a<b>c", True, None),
        ('10.1000/a"b', True, None),
        ("10.1000/a{b}", True, None),
        ("10.1000/a\\b", True, None),
        ("https://doi.org/not-a-doi", True, None),
        ("https://doi.org/10.1000/", True, None),
        ("https://doi.org/10.12/bad", True, None),
        ("doi:10.1000/foo?bar=1", True, None),
        ("https://doi.org/10.1000/foo#bar", True, None),
        ("doi:10.1000/foo?bar=1", False, None),
        ("10.1000/a<b>c", False, None),
        ("https://doi.org/10.1000/foo..", True, None),
        ("https://doi.org/10.1000/../foo", True, None),
        ("https://doi.org/10.1000./foo", True, None),
        ("https://doi.org/10.1000//foo", True, None),
        ("10.1000/foo\nb", True, None),
        ("10.1000/foo\u202eb", True, None),
        ("doi:\n10.1000/foo", True, None),
        ("https://doi.org/10.1000/foo\x1b", True, None),
        ("https://doi.org/10.1000/foo\x9b", True, None),
        ("javascript:alert(1)", False, None),
        ("ftp://files.example.org/doc.pdf", False, None),
        ("https://example.org/has space", False, None),
        ("   ", False, None),
        ("not-a-doi", True, None),
    ],
)
def test_normalize_url_for_lean(raw: str, is_doi: bool, expected: str | None) -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import normalize_url_for_lean

    assert normalize_url_for_lean(raw, is_doi=is_doi) == expected


def test_tokenize_title_for_lean_acronyms_proper_nouns_roman_quotes_and_casing() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import tokenize_title_for_lean

    tokens = tokenize_title_for_lean(
        'NHS Policy after World War II and "Bright Futures"',
        subtitle="Lessons from Scotland and the United Kingdom",
        title_casing="raw",
    )
    by_text = {(tok["text"], tok["kind"]) for tok in tokens}
    assert ("NHS", "acronym") in by_text
    assert ("Policy", "plainWord") in by_text
    assert ("World", "properNoun") in by_text
    assert ("War", "properNoun") in by_text
    assert ("II", "properNoun") in by_text
    assert ('"Bright Futures"', "quotedSpan") in by_text
    assert (":", "punct") in by_text
    assert ("Lessons", "plainWord") in by_text
    assert ("Scotland", "properNoun") in by_text
    assert ("United", "properNoun") in by_text
    assert ("Kingdom", "properNoun") in by_text

    sent_tokens = tokenize_title_for_lean(
        "The influence of Darwin and Python on modern biology",
        title_casing="sentence",
    )
    sent_map = {tok["text"]: tok["kind"] for tok in sent_tokens}
    assert sent_map["The"] == "plainWord"
    assert sent_map["influence"] == "plainWord"
    assert sent_map["Darwin"] == "properNoun"
    assert sent_map["Python"] == "properNoun"
    assert sent_map["biology"] == "plainWord"


def test_contributor_encoding_initials_particles_mononym_org_and_other_roles() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

    card = SourceCard(
        source_id="C1",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Smith", given="John Michael"),
            Contributor(family="Beethoven", given="Ludwig", dropping_particle="van"),
            Contributor(family="Vries", given="Jean-Luc", non_dropping_particle="de"),
            Contributor(family="Aristotle", literal="Aristotle", is_mononym=True),
            Contributor(
                literal="World Health Organization",
                is_organisation=True,
                organisation_abbreviation="WHO",
            ),
        ),
        other_contributors=(
            Contributor(family="Fry", given="Stephen", role="narrator"),
            Contributor(family="Blake", given="Quentin", role="illustrator"),
        ),
        published_date=PartialDate(year=2024),
        title="Collected works",
        publisher="Press",
    )
    encoded = encode_document_for_lean((card,), ())
    rec = encoded.document["records"][0]
    creators = rec["creators"]
    assert creators[0] == {
        "kind": "person",
        "surname": "Smith",
        "initials": "J.M.",
        "role": "author",
    }
    assert creators[1] == {
        "kind": "person",
        "surname": "Beethoven",
        "initials": "L.",
        "particle": "van",
        "role": "author",
    }
    assert creators[2] == {
        "kind": "person",
        "surname": "de Vries",
        "initials": "J.-L.",
        "role": "author",
    }
    assert creators[3] == {
        "kind": "person",
        "surname": "Aristotle",
        "initials": "",
        "role": "author",
        "isMononym": True,
    }
    assert creators[4] == {
        "kind": "organisation",
        "name": "World Health Organization",
        "shortName": "WHO",
    }
    assert rec["narrator"] == "S. Fry"
    assert rec["illustrator"] == "Q. Blake"


def test_partial_author_et_al_flags_needs_input_without_fabricating_placeholders() -> None:
    from camp_cite.styles.harvard_ctr._lean_decode import decode_lean_plan
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

    partial_card = _book_card(
        "ET1",
        authors=(
            Contributor(family="Smith", given="Ada"),
            Contributor(family="Jones", given="Ben"),
        ),
        has_et_al=True,
    )
    encoded = encode_document_for_lean((partial_card,), ())
    creators = encoded.document["records"][0]["creators"]
    assert len(creators) == 2
    assert [c["surname"] for c in creators] == ["Smith", "Jones"]
    assert any(
        d.code == "PARTIAL_AUTHOR_LIST_ET_AL" and d.severity == "error" and d.source_id == "ET1"
        for d in encoded.diagnostics
    )

    fake_reply = {
        "verdict": "ready",
        "renderedClusters": [],
        "bibliography": [
            {
                "recordId": "ET1",
                "runs": [{"style": "plain", "text": "Smith, A. and Jones, B. (2024) Book."}],
                "plain": "Smith, A. and Jones, B. (2024) Book.",
            }
        ],
        "diagnostics": [],
    }
    plan = decode_lean_plan(fake_reply, encoded, {"ET1": partial_card})
    assert plan.extra["lean_verdict"] == "needs_input"
    assert any(d.code == "PARTIAL_AUTHOR_LIST_ET_AL" for d in plan.extra["lean_diagnostics"])

    four_authors = _book_card(
        "ET4",
        authors=tuple(Contributor(family=f"Auth{i}", given="A.") for i in range(4)),
        has_et_al=True,
    )
    encoded_ok = encode_document_for_lean((four_authors,), ())
    assert not any(d.code == "PARTIAL_AUTHOR_LIST_ET_AL" for d in encoded_ok.diagnostics)


def test_all_17_source_types_route_to_valid_lean_sections_and_override_works() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import (
        encode_document_for_lean,
        resolve_ctr_section,
    )

    expected_by_type = {
        SourceType.BOOK: "G1.1",
        SourceType.BOOK_CHAPTER: "G1.6",
        SourceType.JOURNAL_ARTICLE: "G2.1",
        SourceType.PREPRINT: "G2.2",
        SourceType.NEWS_ARTICLE: "G2.7",
        SourceType.CONFERENCE_PAPER: "G3.2",
        SourceType.THESIS: "G4",
        SourceType.REPORT: "G9.3",
        SourceType.LEGISLATION: "G10.5",
        SourceType.CASE_LAW: "G10.13b",
        SourceType.STANDARD: "G17.1",
        SourceType.DATASET: "G17.3",
        SourceType.AUDIOVISUAL: "G22.3a",
        SourceType.SOFTWARE: "G23.2",
        SourceType.WEBPAGE: "G24.1",
        SourceType.SOCIAL_MEDIA: "G26.2",
        SourceType.OTHER: "G1.1",
    }
    assert set(expected_by_type) == set(SourceType)
    for stype, expected_code in expected_by_type.items():
        card = SourceCard(
            source_id=f"T_{stype.value}",
            source_type=stype,
            authors=(Contributor(family="Lee", given="Sam"),),
            published_date=PartialDate(year=2024),
            title="Sample work",
        )
        assert resolve_ctr_section(card) == expected_code

    override_field = _book_card("OV1", ctr_section="G19.18")
    assert resolve_ctr_section(override_field) == "G19.18"

    override_extra = _book_card("OV2", extra={"ctr_section": "G33.3a"})
    assert resolve_ctr_section(override_extra) == "G33.3a"

    encoded = encode_document_for_lean((override_field,), ())
    assert encoded.document["records"][0]["section"] == "G19.18"


def test_secondary_ref_inversion_locators_suppress_author_and_affix_spacing() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import (
        encode_document_for_lean,
        encode_locator_for_lean,
    )

    card = _book_card("SEC1")
    cluster = CitationCluster(
        occurrence_id="cl-sec",
        form="parenthetical",
        suppress_author=True,
        items=(
            CitationItem(
                source_id="SEC1",
                locator=Locator("page", "42"),
                prefix="see",
                suffix="emphasis added",
                secondary_of=SecondaryRef(author="Darwin", year="1859"),
            ),
        ),
    )
    encoded = encode_document_for_lean((card,), (cluster,))
    records = {r["id"]: r for r in encoded.document["records"]}
    assert "SEC1" in records
    sec_records = [r for rid, r in records.items() if rid.startswith("__sec_")]
    assert len(sec_records) == 1
    prim = sec_records[0]
    assert prim["inTextOnly"] is True
    assert prim["creators"] == [
        {
            "kind": "person",
            "surname": "Darwin",
            "initials": "",
            "role": "author",
            "isMononym": True,
        }
    ]
    assert prim["date"] == {"status": "published", "date": {"year": 1859}}

    wire_cluster = next(c for c in encoded.document["clusters"] if c["id"] == "cl-sec")
    wire_item = wire_cluster["items"][0]
    assert wire_item["recordId"] == prim["id"]
    assert wire_item["secondaryOf"] == "SEC1"
    assert wire_item["suppressAuthor"] is True
    assert wire_item["prefixText"] == "see "
    assert wire_item["suffixText"] == ", emphasis added"
    assert wire_item["locator"] == {"kind": "single", "page": 42}

    assert encode_locator_for_lean(Locator("page_range", "10", "15")) == {
        "kind": "numericRange",
        "start": 10,
        "finish": 15,
    }
    assert encode_locator_for_lean(Locator("paragraph", "3", "5")) == {
        "kind": "para",
        "start": 3,
        "finish": 5,
    }
    assert encode_locator_for_lean(Locator("timestamp", "01:23")) == {
        "kind": "timestamp",
        "value": "01:23",
    }
    assert encode_locator_for_lean(Locator("chapter", "4")) == {
        "kind": "statute",
        "pinpoint": "ch. 4",
    }
    assert encode_locator_for_lean(Locator("section", "2.1")) == {
        "kind": "statute",
        "pinpoint": "s. 2.1",
    }
    assert encode_locator_for_lean(Locator("figure", "3")) == {
        "kind": "statute",
        "pinpoint": "fig. 3",
    }
    assert encode_locator_for_lean(Locator("table", "2")) == {
        "kind": "statute",
        "pinpoint": "table 2",
    }
    assert encode_locator_for_lean(Locator("line", "14")) == {
        "kind": "statute",
        "pinpoint": "line 14",
    }
    assert encode_locator_for_lean(Locator("statute_section", "12")) == {
        "kind": "statute",
        "pinpoint": "s. 12",
    }
    assert encode_locator_for_lean(Locator("other", "slide 5")) == {
        "kind": "statute",
        "pinpoint": "slide 5",
    }


def test_wire_bounds_enforced_before_cli_invocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge
    from camp_cite.styles.harvard_ctr._lean_wire import LeanWireBoundsError, validate_wire_bounds

    with pytest.raises(LeanWireBoundsError) as str_exc:
        validate_wire_bounds({"records": [{"title": "x" * 20_000}]})
    assert str_exc.value.code == "STRING_TOO_LONG"

    with pytest.raises(LeanWireBoundsError) as elem_exc:
        validate_wire_bounds({"records": list(range(1025))})
    assert elem_exc.value.code == "COLLECTION_TOO_LARGE"

    nested: Any = 0
    for _ in range(35):
        nested = [nested]
    with pytest.raises(LeanWireBoundsError) as depth_exc:
        validate_wire_bounds({"x": nested})
    assert depth_exc.value.code == "DEPTH_EXCEEDED"

    oversized_doc = {"records": [{"blob": "a" * 16_000} for _ in range(70)]}
    with pytest.raises(LeanWireBoundsError) as bytes_exc:
        validate_wire_bounds(oversized_doc)
    assert bytes_exc.value.code == "INPUT_TOO_LARGE"

    cli_calls = 0

    def fail_if_called(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        nonlocal cli_calls
        cli_calls += 1
        raise AssertionError("camp-cite-cli must not be invoked when wire bounds fail")

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fail_if_called)
    huge_cards = [
        _book_card(f"H{i}", description="d" * 12_000, title="Title", subtitle="") for i in range(95)
    ]
    plugin = HarvardCtrPlugin()
    with pytest.raises(LeanWireBoundsError) as plan_exc:
        plugin.plan_document(huge_cards, ())
    assert plan_exc.value.code == "INPUT_TOO_LARGE"
    assert cli_calls == 0

    with pytest.raises(LeanWireBoundsError) as title_single_exc:
        validate_wire_bounds({"records": [{"title": [{"kind": "plainWord", "text": "x" * 4097}]}]})
    assert title_single_exc.value.code == "STRING_TOO_LONG"

    with pytest.raises(LeanWireBoundsError) as title_sum_exc:
        validate_wire_bounds(
            {"records": [{"title": [{"kind": "plainWord", "text": "a" * 1000} for _ in range(5)]}]}
        )
    assert title_sum_exc.value.code == "STRING_TOO_LONG"

    for key in ("originalTitle", "shortTitle"):
        with pytest.raises(LeanWireBoundsError) as opt_title_exc:
            validate_wire_bounds({"records": [{key: [{"kind": "plainWord", "text": "x" * 4097}]}]})
        assert opt_title_exc.value.code == "STRING_TOO_LONG"

    validate_wire_bounds({"records": [{"title": [{"kind": "plainWord", "text": "x" * 4096}]}]})

    with pytest.raises(LeanWireBoundsError) as items_exc:
        validate_wire_bounds(
            {
                "records": [],
                "clusters": [{"id": f"c{i}", "items": [{"recordId": "r"}] * 900} for i in range(5)],
            }
        )
    assert items_exc.value.code == "COLLECTION_TOO_LARGE"

    validate_wire_bounds(
        {
            "records": [],
            "clusters": [{"id": f"c{i}", "items": [{"recordId": "r"}] * 1024} for i in range(4)],
        }
    )


@pytest.mark.parametrize("style_id", ["harvard_ctr", "apa7", "harvard_au"])
def test_malformed_urls_and_dois_emit_diagnostics_without_crashing(style_id: str) -> None:
    from camp_cite import generate
    from camp_cite.coerce import mapping_to_source_card
    from camp_cite.registry import get_style

    plugin = get_style(style_id)
    bad_urls = (
        "https://example.org/q?a=1<2>3",
        "https://example.org/a\nb",
        "https://example.org/a\u202eb",
        "https://example.org/a\x1b",
        "https://example.org/a\x9b",
        "https://-bad.example.org/a",
        "https://user:pass@example.org/a",
        "https://example.org:99999/a",
        "https://example.org/..",
    )
    bad_dois = (
        "https://doi.org/10.1000/a<b>c",
        "10.1000/a<b>c",
        '10.1000/a"b',
        "10.1000/a{b}",
        "10.1000/a\\b",
        "https://doi.org/not-a-doi",
        "https://doi.org/10.1000/",
        "https://doi.org/10.12/bad",
        "doi:10.1000/foo?bar=1",
        "10.1000/foo\nb",
        "https://doi.org/10.1000/foo\u202eb",
    )
    for idx, bad_url in enumerate(bad_urls):
        card = SourceCard(
            source_id=f"u{idx}",
            source_type=SourceType.WEBPAGE,
            title="Synthetic page",
            authors=(Contributor(family="Smith", given="Alice"),),
            published_date=PartialDate(year=2024),
            url=bad_url,
        )
        plan = plugin.plan_document((card,), ())
        assert any(d.code == "INVALID_URL" for d in plan.extra["lean_diagnostics"]), (
            style_id,
            bad_url,
        )
        res = generate((card,), style_id=style_id)
        bib_text = " ".join(e.text for e in res.entries)
        assert "example.org" not in bib_text, (style_id, bad_url, bib_text)
        for ch in ("<", ">", "\u202e", "\x1b", "\x9b", "\n"):
            assert ch not in bib_text

        raw_dict = {
            "source_id": f"ud{idx}",
            "source_type": "webpage",
            "title": "Synthetic page",
            "authors": [{"family": "Smith", "given": "Alice"}],
            "year": 2024,
            "url": bad_url,
        }
        coerced = mapping_to_source_card(raw_dict)
        dict_plan = plugin.plan_document((coerced,), ())
        assert any(d.code == "INVALID_URL" for d in dict_plan.extra["lean_diagnostics"]), (
            style_id,
            bad_url,
        )
        dict_res = generate((raw_dict,), style_id=style_id)
        dict_bib = " ".join(e.text for e in dict_res.entries)
        assert "example.org" not in dict_bib, (style_id, bad_url, dict_bib)

    for idx, bad_doi in enumerate(bad_dois):
        card = SourceCard(
            source_id=f"d{idx}",
            source_type=SourceType.JOURNAL_ARTICLE,
            title="Synthetic article",
            container_title="Example Journal",
            authors=(Contributor(family="Smith", given="Alice"),),
            published_date=PartialDate(year=2024),
            doi=bad_doi,
        )
        plan = plugin.plan_document((card,), ())
        assert any(d.code == "INVALID_DOI" for d in plan.extra["lean_diagnostics"]), (
            style_id,
            bad_doi,
        )
        res = generate((card,), style_id=style_id)
        bib_text = " ".join(e.text for e in res.entries)
        assert "10.1000" not in bib_text and "doi.org" not in bib_text, (
            style_id,
            bad_doi,
            bib_text,
        )
        for ch in ("<", ">", "\u202e", "\x1b", "\x9b", "\n"):
            assert ch not in bib_text

        raw_dict = {
            "source_id": f"dd{idx}",
            "source_type": "journal_article",
            "title": "Synthetic article",
            "container_title": "Example Journal",
            "authors": [{"family": "Smith", "given": "Alice"}],
            "year": 2024,
            "doi": bad_doi,
        }
        coerced = mapping_to_source_card(raw_dict)
        dict_plan = plugin.plan_document((coerced,), ())
        assert any(d.code == "INVALID_DOI" for d in dict_plan.extra["lean_diagnostics"]), (
            style_id,
            bad_doi,
        )
        dict_res = generate((raw_dict,), style_id=style_id)
        dict_bib = " ".join(e.text for e in dict_res.entries)
        assert "10.1000" not in dict_bib and "doi.org" not in dict_bib, (
            style_id,
            bad_doi,
            dict_bib,
        )


@pytest.mark.parametrize("style_id", ["harvard_ctr", "apa7", "harvard_au"])
def test_static_ordering_with_given_name_preserves_order(style_id: str) -> None:
    from camp_cite import generate
    from camp_cite.styles.harvard_ctr._lean_fields import (
        encode_contributor_for_lean,
        join_initials_first_names,
    )

    static_author = Contributor(family="Zhang", given="Wei", static_ordering=True)
    assert encode_contributor_for_lean(static_author) == {
        "kind": "person",
        "surname": "Zhang Wei",
        "initials": "",
        "role": "author",
        "isStaticOrder": True,
    }
    assert join_initials_first_names((static_author,)) == "Zhang Wei"

    card = SourceCard(
        source_id="z1",
        source_type=SourceType.BOOK,
        authors=(static_author,),
        published_date=PartialDate(year=2024),
        title="Urban freight planning",
        publisher="Example Press",
    )
    res = generate((card,), style_id=style_id)
    bib_text = " ".join(e.text for e in res.entries)
    assert "Zhang Wei" in bib_text, (style_id, bib_text)
    assert "Zhang, W" not in bib_text, (style_id, bib_text)


def test_single_subprocess_plan_render_and_zero_subprocess_subset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge

    calls = 0

    def fake_cli(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        rendered_clusters = []
        for cl in request["clusters"]:
            if cl["mode"] == "narrative":
                runs = [{"style": "plain", "text": "Patel (2024)"}]
                plain = "Patel (2024)"
            else:
                runs = [{"style": "plain", "text": "(Patel, 2024)"}]
                plain = "(Patel, 2024)"
            rendered_clusters.append({"id": cl["id"], "runs": runs, "plain": plain})
        return {
            "verdict": "ready",
            "renderedClusters": rendered_clusters,
            "bibliography": [
                {
                    "recordId": "B1",
                    "runs": [
                        {"style": "plain", "text": "Patel, R. (2024) "},
                        {"style": "italic", "text": "Coastal engineering: methods in Scotland"},
                        {"style": "plain", "text": ". 2nd edn. Northbridge Press."},
                    ],
                    "plain": "Patel, R. (2024) Coastal engineering: methods in Scotland. 2nd edn. Northbridge Press.",
                }
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fake_cli)
    plugin = HarvardCtrPlugin()
    card = _book_card("B1")

    plan = plugin.plan_document((card,), ())
    assert calls == 1

    p_cit = plugin.render_cluster(
        CitationCluster("any-p", "parenthetical", (CitationItem("B1"),)),
        plan,
    )
    n_cit = plugin.render_cluster(
        CitationCluster("any-n", "narrative", (CitationItem("B1"),)),
        plan,
    )
    bib = plugin.render_bibliography(plan)
    sub = plugin.plan_subset(plan, ("B1",))
    sub_bib = plugin.render_bibliography(sub)

    assert calls == 1
    assert p_cit.inline_text == "(Patel, 2024)"
    assert n_cit.inline_text == "Patel (2024)"
    assert bib[0].runs[1] == TextRun("Coastal engineering: methods in Scotland", italic=True)
    assert sub_bib == bib


def test_plugin_fails_closed_without_cli_and_rejects_backend_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(tmp_path / "empty-cache"))
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)

    card = _book_card("B1")
    plugin = HarvardCtrPlugin()

    with pytest.raises(TypeError):
        HarvardCtrPlugin(backend="python")  # type: ignore[call-arg]

    with pytest.raises(LeanKernelUnavailableError):
        plugin.plan_document((card,), ())


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_end_to_end_books_chapters_journals_disambiguation_secondary_and_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_path = _find_live_cli()
    assert cli_path is not None
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")

    plugin = HarvardCtrPlugin()

    book = _book_card("B1")
    chapter = SourceCard(
        source_id="CH1",
        source_type=SourceType.BOOK_CHAPTER,
        authors=(Contributor(family="Brown", given="Clara"),),
        editors=(Contributor(family="Evans", given="Gareth"),),
        published_date=PartialDate(year=2023),
        title="Wave modelling",
        container_title="Marine Methods",
        pages="45-62",
        publisher="Harbour Press",
    )
    j_a = SourceCard(
        source_id="JA",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="Jane"),),
        published_date=PartialDate(year=2024),
        title="Alpha signals",
        container_title="Journal of Marine Telemetry",
        volume="12",
        issue="3",
        pages="100-115",
        doi="10.5555/example.jmt.2024.100",
    )
    j_b = SourceCard(
        source_id="JB",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="Jane"),),
        published_date=PartialDate(year=2024),
        title="Beta signals",
        container_title="Journal of Marine Telemetry",
        volume="12",
        issue="4",
        article_number="204",
        url="https://example.org/jmt/204.",
        accessed_date=PartialDate(year=2025, month=5, day=12),
    )
    j_other = SourceCard(
        source_id="JO",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="Alan"),),
        published_date=PartialDate(year=2024),
        title="Coastal acoustics",
        container_title="Marine Review",
        volume="5",
        pages="10-20",
    )

    cl_dis = CitationCluster(
        occurrence_id="cl-dis",
        form="parenthetical",
        position_index=0,
        items=(CitationItem("JB"), CitationItem("JO"), CitationItem("JA")),
    )
    cl_sec = CitationCluster(
        occurrence_id="cl-sec",
        form="parenthetical",
        position_index=1,
        items=(
            CitationItem(
                "B1",
                locator=Locator("page", "14"),
                secondary_of=SecondaryRef(author="Darwin", year="1859"),
            ),
        ),
    )
    cl_ch = CitationCluster(
        occurrence_id="cl-ch",
        form="narrative",
        position_index=2,
        items=(CitationItem("CH1", locator=Locator("page", "50")),),
    )

    plan = plugin.plan_document((book, chapter, j_a, j_b, j_other), (cl_dis, cl_sec, cl_ch))
    assert plan.extra["lean_verdict"] == "ready"
    assert plan.year_suffixes == {"JB": "a", "JA": "b"}
    assert {"JA", "JB", "JO"} <= set(plan.author_initial_disambiguation)

    assert plugin.render_cluster(cl_dis, plan).inline_text == (
        "(A. Smith, 2024; J. Smith, 2024a; J. Smith, 2024b)"
    )
    assert plugin.render_cluster(cl_sec, plan).inline_text == (
        "(Darwin, 1859, cited in Patel, 2024, p. 14)"
    )
    assert plugin.render_cluster(cl_ch, plan).inline_text == "Brown (2023, p. 50)"

    bib_by_id = {entry.source_id: entry for entry in plugin.render_bibliography(plan)}
    assert set(bib_by_id) == {"B1", "CH1", "JA", "JB", "JO"}
    assert bib_by_id["B1"].text == (
        "Patel, R. (2024) Coastal engineering: methods in Scotland. 2nd edn. Northbridge Press."
    )
    assert "London" not in bib_by_id["B1"].text
    assert bib_by_id["JA"].text == (
        "Smith, J. (2024b) 'Alpha signals', Journal of Marine Telemetry, 12(3), "
        "pp. 100\u2013115. Available at: https://doi.org/10.5555/example.jmt.2024.100"
    )
    assert bib_by_id["JB"].text == (
        "Smith, J. (2024a) 'Beta signals', Journal of Marine Telemetry, 12(4), "
        "article 204. Available at: https://example.org/jmt/204 (Accessed: 12 May 2025)."
    )
    assert "in G. Evans (ed.), Marine Methods." in bib_by_id["CH1"].text

    g19_18_card = _book_card("R1", ctr_section="G19.18")
    g19_18_plan = plugin.plan_document((g19_18_card,), ())
    assert g19_18_plan.extra["lean_verdict"] == "ready"

    unsup = _book_card("U1", ctr_section="G99.99")
    refused_plan = plugin.plan_document((unsup,), ())
    assert refused_plan.extra["lean_verdict"] == "refused"
    assert any(d.code == "UNSUPPORTED_SECTION" for d in refused_plan.extra["lean_diagnostics"])
    assert plugin.render_bibliography(refused_plan) == ()


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_all_17_source_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_path = _find_live_cli()
    assert cli_path is not None
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")

    cards = [
        SourceCard(
            source_id=f"T{idx}",
            source_type=stype,
            authors=(Contributor(family="Lee", given="Sam"),),
            editors=(Contributor(family="Kim", given="Pat"),)
            if stype == SourceType.BOOK_CHAPTER
            else (),
            published_date=PartialDate(year=2024, month=5, day=14),
            accessed_date=PartialDate(year=2025, month=5, day=14),
            title=f"Sample {stype.value} work",
            container_title="Host Publication"
            if stype
            in {
                SourceType.BOOK_CHAPTER,
                SourceType.JOURNAL_ARTICLE,
                SourceType.PREPRINT,
                SourceType.NEWS_ARTICLE,
                SourceType.CONFERENCE_PAPER,
                SourceType.CASE_LAW,
                SourceType.SOCIAL_MEDIA,
            }
            else "",
            publisher="Example Press",
            legal_citation="c. 15"
            if stype == SourceType.LEGISLATION
            else ("[2024] UKSC 1" if stype == SourceType.CASE_LAW else ""),
            report_number="ISO 9001" if stype == SourceType.STANDARD else "",
            url="https://example.org/item",
        )
        for idx, stype in enumerate(SourceType, 1)
    ]

    lean_plugin = HarvardCtrPlugin()
    lean_plan = lean_plugin.plan_document(cards, ())
    assert lean_plan.extra["lean_verdict"] == "ready"
    lean_bib = lean_plugin.render_bibliography(lean_plan)
    assert len(lean_bib) == 17


def test_decode_all_text_run_styles_and_invalid_url_prewire_diagnostics() -> None:
    from camp_cite.styles.harvard_ctr._lean_decode import decode_text_runs
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

    runs = decode_text_runs(
        [
            {"style": "plain", "text": "A"},
            {"style": "italic", "text": "B"},
            {"style": "bold", "text": "C"},
            {"style": "superscript", "text": "D"},
            {"style": "small_caps", "text": "E"},
        ]
    )
    assert runs == (
        TextRun("A"),
        TextRun("B", italic=True),
        TextRun("C", bold=True),
        TextRun("D", superscript=True),
        TextRun("E", small_caps=True),
    )

    bad_urls_card = _book_card("BAD1", doi="not-a-doi", url="javascript:alert(1)")
    encoded = encode_document_for_lean((bad_urls_card,), ())
    rec = encoded.document["records"][0]
    assert "doi" not in rec
    assert "url" not in rec
    codes = {d.code for d in encoded.diagnostics}
    assert codes == {"INVALID_DOI", "INVALID_URL"}


def test_ondemand_custom_cluster_memoized_omits_probes_and_enforces_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge
    from camp_cite.styles.harvard_ctr._lean_wire import LeanWireBoundsError

    requests_seen: list[dict[str, Any]] = []

    def fake_cli(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        requests_seen.append(request)
        rendered = [
            {
                "id": cl["id"],
                "runs": [{"style": "plain", "text": f"(Patel, 2024, call {len(requests_seen)})"}],
                "plain": f"(Patel, 2024, call {len(requests_seen)})",
            }
            for cl in request["clusters"]
        ]
        return {
            "verdict": "ready",
            "renderedClusters": rendered,
            "bibliography": [
                {
                    "recordId": "B1",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024) Book."}],
                    "plain": "Patel, R. (2024) Book.",
                }
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fake_cli)
    monkeypatch.setattr(bridge, "MAX_ONDEMAND_CLI_CALLS", 2)
    plugin = HarvardCtrPlugin()
    plan = plugin.plan_document((_book_card("B1"), _book_card("B2")), ())
    assert len(requests_seen) == 1
    assert len(requests_seen[0]["clusters"]) == 4

    custom_first = CitationCluster(
        "c-loc-1",
        "parenthetical",
        (CitationItem("B1", locator=Locator("page", "99")),),
    )
    rendered_first = plugin.render_cluster(custom_first, plan)
    assert rendered_first.inline_text == "(Patel, 2024, call 2)"
    assert len(requests_seen) == 2
    assert len(requests_seen[1]["clusters"]) == 1
    assert not any(c["id"].startswith("__probe_") for c in requests_seen[1]["clusters"])

    custom_repeat = CitationCluster(
        "c-loc-repeat",
        "parenthetical",
        (CitationItem("B1", locator=Locator("page", "99")),),
    )
    rendered_repeat = plugin.render_cluster(custom_repeat, plan)
    assert rendered_repeat == rendered_first
    assert len(requests_seen) == 2

    custom_second = CitationCluster(
        "c-loc-2",
        "parenthetical",
        (CitationItem("B1", locator=Locator("page", "100")),),
    )
    assert plugin.render_cluster(custom_second, plan).inline_text == "(Patel, 2024, call 3)"
    assert len(requests_seen) == 3

    custom_third = CitationCluster(
        "c-loc-3",
        "parenthetical",
        (CitationItem("B1", locator=Locator("page", "101")),),
    )
    with pytest.raises(LeanWireBoundsError) as cap_exc:
        plugin.render_cluster(custom_third, plan)
    assert cap_exc.value.code == "ONDEMAND_LIMIT_EXCEEDED"
    assert len(requests_seen) == 3

    with pytest.raises(ValueError, match="NOPE"):
        plugin.render_cluster(
            CitationCluster("bad", "parenthetical", (CitationItem("NOPE"),)),
            plan,
        )
    assert len(requests_seen) == 3


def test_ondemand_custom_cluster_preserves_non_probe_base_clusters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge

    requests_seen: list[dict[str, Any]] = []

    def fake_cli(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        requests_seen.append(request)
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": f"(rendered:{cl['id']})"}],
                    "plain": f"(rendered:{cl['id']})",
                }
                for cl in request["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "B1",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024) Book."}],
                    "plain": "Patel, R. (2024) Book.",
                }
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fake_cli)
    plugin = HarvardCtrPlugin()
    initial_cluster = CitationCluster(
        "c1",
        "parenthetical",
        (CitationItem("B1", locator=Locator("page", "12")),),
    )
    plan = plugin.plan_document((_book_card("B1"),), (initial_cluster,))
    assert len(requests_seen) == 1
    assert any(c["id"].startswith("__probe_") for c in requests_seen[0]["clusters"])

    custom = CitationCluster(
        "c_custom",
        "parenthetical",
        (CitationItem("B1", locator=Locator("page", "77")),),
    )
    rendered = plugin.render_cluster(custom, plan)
    assert rendered.inline_text == "(rendered:__ondemand_cluster)"
    assert len(requests_seen) == 2
    ondemand_clusters = requests_seen[1]["clusters"]
    ondemand_ids = [cl["id"] for cl in ondemand_clusters]
    assert ondemand_ids == ["c1", "__ondemand_cluster"]
    assert ondemand_clusters[1]["items"][0]["locator"] == {"kind": "single", "page": 77}
    assert not any(cid.startswith("__probe_") for cid in ondemand_ids)


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_ctr13_options_special_books_in_press_and_check_missing_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_path = _find_live_cli()
    assert cli_path is not None
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")

    four_author_book = _book_card(
        "FOUR",
        authors=(
            Contributor(family="Alpha", given="Ann"),
            Contributor(family="Beta", given="Ben"),
            Contributor(family="Gamma", given="Gail"),
            Contributor(family="Delta", given="Dan"),
        ),
        title="Team methods",
        subtitle="",
        edition="",
    )
    plugin_all = HarvardCtrPlugin(list_all_authors_in_refs=True)
    plan_all = plugin_all.plan_document((four_author_book,), ())
    bib_all = plugin_all.render_bibliography(plan_all)[0].text
    assert "Alpha, A., Beta, B., Gamma, G. and Delta, D." in bib_all
    assert "et al." not in bib_all

    plugin_etal = HarvardCtrPlugin(list_all_authors_in_refs=False)
    plan_etal = plugin_etal.plan_document((four_author_book,), ())
    bib_etal = plugin_etal.render_bibliography(plan_etal)[0].text
    assert "Alpha, A. et al." in bib_etal

    translated = _book_card(
        "TR1",
        translators=(Contributor(family="Novak", given="Anna"),),
        original_language="French",
        title="Sea routes",
        subtitle="",
        edition="",
    )
    reprint = _book_card(
        "REP1",
        reprint_note="Reprint. Originally published 1890",
        title="Old harbour",
        subtitle="",
        edition="",
    )
    audiobook = _book_card(
        "AUD1",
        other_contributors=(Contributor(family="Fry", given="Stephen", role="narrator"),),
        title="Spoken tides",
        subtitle="",
        edition="",
    )
    in_text_card = _book_card("INTEXT1", in_text_only=True, title="Omitted work", subtitle="")
    in_press = SourceCard(
        source_id="IP1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Chen", given="Lin"),),
        published_date=PartialDate(status="in_press"),
        title="Autonomous routing",
        container_title="Ocean Robotics Review",
        doi="10.5555/example.orr.2025",
    )

    plan_special = plugin_all.plan_document(
        (translated, reprint, audiobook, in_text_card, in_press), ()
    )
    special_bib = {e.source_id: e.text for e in plugin_all.render_bibliography(plan_special)}
    assert "Translated from the French by A. Novak." in special_bib["TR1"]
    assert "Reprint. Originally published 1890." in special_bib["REP1"]
    assert "Narrated by S. Fry [Audiobook]." in special_bib["AUD1"]
    assert "INTEXT1" not in special_bib
    assert "(in press)" in special_bib["IP1"]
    assert any(
        d.code == "MISSING_ACCESSED_DATE" and d.source_id == "IP1"
        for d in plan_special.extra["lean_diagnostics"]
    )

    strict_plugin = HarvardCtrPlugin(strict_accessed_date=True)
    strict_plan = strict_plugin.plan_document((in_press,), ())
    assert strict_plan.extra["lean_verdict"] == "needs_input"

    partial = _book_card(
        "P_ET",
        authors=(Contributor(family="Smith", given="Ada"),),
        has_et_al=True,
        url="https://example.org/partial",
    )
    missing, notes = plugin_all.check_missing_fields(partial)
    assert "authors" in missing
    assert "accessed_date" in missing
    assert any("has_et_al=True" in n for n in notes)


def test_tokenize_hyphenated_compounds_and_legal_proper_noun_casing() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import tokenize_title_for_lean

    hyphen_tokens = tokenize_title_for_lean(
        "Battery-Electric Ferries and Mixed-Traffic Trade-Offs in Post-Industrial Cities"
    )
    by_text = {tok["text"]: tok["kind"] for tok in hyphen_tokens}
    assert by_text.get("Battery-electric") == "plainWord"
    assert by_text.get("mixed-traffic") == "plainWord"
    assert by_text.get("trade-offs") == "plainWord"
    assert by_text.get("post-industrial") == "plainWord"

    protected_tokens = tokenize_title_for_lean(
        "COVID-19 Response and UK-Wide Policies in Non-Scotland Regions A-Z"
    )
    prot_map = {tok["text"]: tok["kind"] for tok in protected_tokens}
    assert prot_map.get("COVID-19") in {"acronym", "properNoun"}
    assert prot_map.get("UK-wide") == "properNoun"
    assert prot_map.get("non-Scotland") == "properNoun"
    assert prot_map.get("A-Z") in {"acronym", "properNoun"}

    act_tokens = tokenize_title_for_lean("Climate Action Act 2008", preserve_legal_casing=True)
    assert [(t["kind"], t["text"]) for t in act_tokens] == [
        ("properNoun", "Climate"),
        ("properNoun", "Action"),
        ("properNoun", "Act"),
        ("properNoun", "2008"),
    ]

    case_tokens = tokenize_title_for_lean(
        "R (Northbridge Council) v Secretary of State for Transport",
        preserve_legal_casing=True,
    )
    assert [(t["kind"], t["text"]) for t in case_tokens] == [
        ("properNoun", "R"),
        ("punct", "("),
        ("properNoun", "Northbridge"),
        ("properNoun", "Council"),
        ("punct", ")"),
        ("plainWord", "v"),
        ("properNoun", "Secretary"),
        ("plainWord", "of"),
        ("properNoun", "State"),
        ("plainWord", "for"),
        ("properNoun", "Transport"),
    ]

    non_legal_tokens = tokenize_title_for_lean(
        "Climate Action Act 2008", preserve_legal_casing=False
    )
    assert non_legal_tokens[1] == {"kind": "plainWord", "text": "Action"}
    assert non_legal_tokens[2] == {"kind": "plainWord", "text": "Act"}

    cap_connectors = tokenize_title_for_lean(
        "R V Secretary Of State For Transport",
        preserve_legal_casing=True,
    )
    assert [(t["kind"], t["text"]) for t in cap_connectors] == [
        ("properNoun", "R"),
        ("plainWord", "v"),
        ("properNoun", "Secretary"),
        ("plainWord", "of"),
        ("properNoun", "State"),
        ("plainWord", "for"),
        ("properNoun", "Transport"),
    ]


def test_podcast_creator_title_tv_part_label_wiki_g24_7_social_handle_and_bce_warning() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import (
        encode_document_for_lean,
        resolve_ctr_section,
    )

    podcast = SourceCard(
        source_id="POD1",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Farah", given="Leila", role="host"),),
        published_date=PartialDate(year=2024, month=9, day=18),
        title="Fare Integration Lessons",
        container_title="Policy Pulse",
        genre="Audio podcast episode",
        url="https://example.org/podcasts/policy-pulse/42",
        accessed_date=PartialDate(year=2025, month=1, day=22),
    )
    tv_ep = SourceCard(
        source_id="TV1",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Benson", given="Gareth", role="director"),),
        published_date=PartialDate(year=2024, month=4, day=9),
        title="Rebuilding the Night Sleeper",
        container_title="Civic Futures",
        part_label="Series 2, Episode 4",
        genre="TV series episode",
        publisher="Channel Four",
    )
    wiki = SourceCard(
        source_id="WIKI1",
        source_type=SourceType.WEBPAGE,
        raw_source_type="wiki",
        published_date=PartialDate(year=2025),
        title="Electrification of UK railways",
        container_title="ExampleWiki",
        url="https://example.org/wiki/uk-rail-electrification",
        accessed_date=PartialDate(year=2025, month=2, day=14),
    )
    non_wiki_prose = SourceCard(
        source_id="WEB_PROSE",
        source_type=SourceType.WEBPAGE,
        authors=(Contributor(family="Lee", given="Sam"),),
        published_date=PartialDate(year=2025),
        title="History of wiki communities in modern education",
        container_title="Education Portal",
        url="https://example.org/articles/history-of-wikis",
        accessed_date=PartialDate(year=2025, month=2, day=14),
    )
    social_named = SourceCard(
        source_id="SM_NAMED",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(literal="Civic Transit Lab", is_organisation=True),),
        handle="@CivicTransitLab",
        published_date=PartialDate(year=2024, month=11, day=21),
        title="Metrics update",
        container_title="X",
        url="https://example.com/CivicTransitLab/status/9001",
        accessed_date=PartialDate(year=2025, month=2, day=15),
    )
    social_handle_only = SourceCard(
        source_id="SM_HANDLE",
        source_type=SourceType.SOCIAL_MEDIA,
        handle="@RailObserver",
        published_date=PartialDate(year=2024, month=11, day=21),
        title="Timetable update",
        container_title="X",
        url="https://example.com/RailObserver/status/9002",
        accessed_date=PartialDate(year=2025, month=2, day=15),
    )
    plato = SourceCard(
        source_id="PLATO1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Plato", is_mononym=True),),
        published_date=PartialDate(status="no_date"),
        title="The Republic",
        publisher="Classic Press",
    )
    bce_cluster = CitationCluster(
        occurrence_id="cl_bce",
        form="parenthetical",
        items=(
            CitationItem(
                "PLATO1",
                secondary_of=SecondaryRef(author="Socrates", year="380 BCE"),
            ),
        ),
    )

    assert resolve_ctr_section(wiki) == "G24.7"
    assert resolve_ctr_section(non_wiki_prose) == "G24.1"

    encoded = encode_document_for_lean(
        (podcast, tv_ep, wiki, non_wiki_prose, social_named, social_handle_only, plato),
        (),
    )
    recs = {r["id"]: r for r in encoded.document["records"]}
    assert recs["POD1"]["section"] == "G21.2"
    assert recs["POD1"]["creators"] == [
        {"kind": "person", "surname": "Farah", "initials": "L.", "role": "author"}
    ]
    pod_title_words = [t["text"] for t in recs["POD1"]["title"]]
    assert pod_title_words[:2] == ["Policy", "Pulse"]
    assert "Fare" in pod_title_words

    assert recs["TV1"]["series"] == "Series 2, Episode 4"
    assert "creators" not in recs["TV1"]
    assert recs["WIKI1"]["section"] == "G24.7"
    assert recs["SM_NAMED"]["creators"] == [{"kind": "organisation", "name": "Civic Transit Lab"}]
    assert recs["SM_HANDLE"]["creators"] == [
        {"kind": "person", "surname": "@RailObserver", "initials": "", "role": "author"}
    ]

    streamed_tv = SourceCard(
        source_id="TV_STREAM",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Benson", given="Gareth", role="director"),),
        published_date=PartialDate(year=2024, month=4, day=9),
        title="Rebuilding the Night Sleeper",
        container_title="Civic Futures",
        part_label="Series 2, Episode 4",
        genre="TV series episode",
        url="https://example.org/watch/civic-futures/s2e4",
        accessed_date=PartialDate(year=2025, month=2, day=1),
    )
    primary_bce_raw = SourceCard(
        source_id="BCE_RAW",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Plato", is_mononym=True),),
        published_date=PartialDate(raw="380 BCE"),
        title="The Republic",
        publisher="Classic Press",
    )
    primary_bce_neg = SourceCard(
        source_id="BCE_NEG",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Aristotle", is_mononym=True),),
        published_date=PartialDate(year=-350),
        title="Politics",
        publisher="Classic Press",
    )
    encoded_extra = encode_document_for_lean((streamed_tv, primary_bce_raw, primary_bce_neg), ())
    extra_recs = {r["id"]: r for r in encoded_extra.document["records"]}
    assert extra_recs["TV_STREAM"]["section"] == "G22.2b"
    assert extra_recs["TV_STREAM"]["series"] == "Series 2, Episode 4"
    bce_diag_ids = {
        d.source_id
        for d in encoded_extra.diagnostics
        if d.code == "UNSUPPORTED_BCE_DATE" and d.severity == "warning"
    }
    assert bce_diag_ids == {"BCE_RAW", "BCE_NEG"}

    encoded_bce = encode_document_for_lean((plato,), (bce_cluster,))
    assert any(
        d.code == "UNSUPPORTED_BCE_DATE" and d.severity == "warning" and d.source_id == "PLATO1"
        for d in encoded_bce.diagnostics
    )


def test_camp_cite_check_accepts_ctr13_org_abbr_quoted_eu_year_and_literal_particle_order() -> None:
    from camp_cite import TextDraftInput, check

    valid_draft = TextDraftInput(
        body=(
            "Policy reviews cite the commission (National Transport Commission (NTC), 2024) "
            "and EU rules ('Regulation (EU) 2023/999', 2023) alongside European transit studies "
            "(van der Meer et al., 2023; Zhou, 2023)."
        ),
        references="\n".join(
            [
                "National Transport Commission (2024) Annual rail assessment. NTC.",
                "'Regulation (EU) 2023/999' (2023). Available at: https://example.org/eu/reg-2023-999 (Accessed: 4 February 2025).",
                "van der Meer, H., de Vries, S., Nowak, T. and Okafor, G. (2023) Multimodal networks. Meridian Press.",
                "Zhou, M.-L. (2023) 'Commuter equity', Urban Mobility Review, 44(2), pp. 70\u201389.",
            ]
        ),
    )
    rep_ok = check(valid_draft, style_id="harvard_ctr")
    codes_ok = {iss.code for iss in rep_ok.issues if iss.severity in {"error", "warning"}}
    assert codes_ok == set()
    assert rep_ok.verdict == "ready"

    misordered_draft = TextDraftInput(
        body="Studies agree (van der Meer et al., 2023; Zhou, 2023).",
        references="\n".join(
            [
                "Zhou, M.-L. (2023) 'Commuter equity', Urban Mobility Review, 44(2), pp. 70\u201389.",
                "van der Meer, H., de Vries, S., Nowak, T. and Okafor, G. (2023) Multimodal networks. Meridian Press.",
            ]
        ),
    )
    rep_bad = check(misordered_draft, style_id="harvard_ctr")
    assert "ref-alphabetical-order" in {iss.code for iss in rep_bad.issues}

    bogus_abbr_draft = TextDraftInput(
        body="Policy reviews cite the commission (National Transport Commission (BOGUS), 2024).",
        references="National Transport Commission (2024) Annual rail assessment. NTC.",
    )
    rep_bogus = check(bogus_abbr_draft, style_id="harvard_ctr")
    bogus_codes = {iss.code for iss in rep_bogus.issues}
    assert "orphan-citation" in bogus_codes
    assert "uncited-reference" in bogus_codes


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_pr2c_adapter_fixes_and_particle_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_path = _find_live_cli()
    assert cli_path is not None
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")

    cards = (
        SourceCard(
            source_id="HYP1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Boateng", given="Samuel"),),
            published_date=PartialDate(year=2024),
            title="Battery-Electric Ferries in Post-Industrial Scotland",
            container_title="Maritime Letters",
            volume="9",
            issue="1",
            article_number="e2048",
            doi="10.5555/example.ferry.2048",
        ),
        SourceCard(
            source_id="LEG1",
            source_type=SourceType.LEGISLATION,
            published_date=PartialDate(year=2022),
            title="Clean Transport Act 2022",
            legal_citation="c. 18",
            jurisdiction="UK",
        ),
        SourceCard(
            source_id="CASE1",
            source_type=SourceType.CASE_LAW,
            published_date=PartialDate(year=2023),
            title="R (Northbridge Council) v Secretary of State for Transport",
            legal_citation="[2023] UKSC 99",
            court="Supreme Court",
            container_title="BAILII",
            jurisdiction="UK",
        ),
        SourceCard(
            source_id="POD1",
            source_type=SourceType.AUDIOVISUAL,
            other_contributors=(Contributor(family="Farah", given="Leila", role="host"),),
            published_date=PartialDate(year=2024, month=9, day=18),
            title="Fare Integration Lessons",
            container_title="Policy Pulse",
            genre="Audio podcast episode",
            url="https://example.org/podcasts/policy-pulse/42",
            accessed_date=PartialDate(year=2025, month=1, day=22),
        ),
        SourceCard(
            source_id="WIKI1",
            source_type=SourceType.WEBPAGE,
            raw_source_type="wiki",
            published_date=PartialDate(year=2025),
            title="Electrification of UK railways",
            container_title="ExampleWiki",
            url="https://example.org/wiki/uk-rail-electrification",
            accessed_date=PartialDate(year=2025, month=2, day=14),
        ),
        SourceCard(
            source_id="NDP1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Meer", given="Hendrik", non_dropping_particle="van der"),),
            published_date=PartialDate(year=2023),
            title="Mobility networks",
            publisher="Meridian Press",
        ),
        SourceCard(
            source_id="DP1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Gaulle", given="Charles", dropping_particle="de"),),
            published_date=PartialDate(year=1954),
            title="War memoirs",
            publisher="Civic Press",
        ),
    )
    clusters = (
        CitationCluster("c_pod", "parenthetical", (CitationItem("POD1"),), 0),
        CitationCluster("c_leg", "parenthetical", (CitationItem("LEG1"),), 1),
        CitationCluster("c_case", "parenthetical", (CitationItem("CASE1"),), 2),
        CitationCluster("c_ndp", "parenthetical", (CitationItem("NDP1"),), 3),
        CitationCluster("c_dp", "parenthetical", (CitationItem("DP1"),), 4),
        CitationCluster("c_hyp", "parenthetical", (CitationItem("HYP1"),), 5),
        CitationCluster("c_wiki", "parenthetical", (CitationItem("WIKI1"),), 6),
    )
    plugin = HarvardCtrPlugin()
    plan = plugin.plan_document(cards, clusters)
    assert plan.extra["lean_verdict"] == "ready"
    bib = {e.source_id: e.text for e in plugin.render_bibliography(plan)}

    assert "'Battery-electric ferries in post-industrial Scotland'" in bib["HYP1"]
    assert bib["LEG1"] == "Clean Transport Act 2022, c. 18."
    assert bib["CASE1"].startswith(
        "'R (Northbridge Council) v Secretary of State for Transport' (2023) [2023] UKSC 99. BAILII."
    )
    assert bib["POD1"].startswith(
        "Farah, L. (2024) Policy pulse: fare integration lessons [Podcast]."
    )
    assert bib["WIKI1"].startswith(
        "'Electrification of UK railways' (2025) ExampleWiki. Available at:"
    )
    assert bib["NDP1"].startswith("van der Meer, H. (2023)")
    assert bib["DP1"].startswith("Gaulle, C. de (1954)")
    assert plugin.render_cluster(clusters[0], plan).inline_text == "(Farah, 2024)"
    assert plugin.render_cluster(clusters[1], plan).inline_text == "(Clean Transport Act 2022)"
    assert plugin.render_cluster(clusters[2], plan).inline_text == (
        "('R (Northbridge Council) v Secretary of State for Transport', 2023)"
    )
    assert plugin.render_cluster(clusters[3], plan).inline_text == "(van der Meer, 2023)"
    assert plugin.render_cluster(clusters[4], plan).inline_text == "(Gaulle, 1954)"
    assert plan.bibliography_order.index("DP1") < plan.bibliography_order.index("NDP1")


def test_comma_author_coercion_preserves_surnames_initials_and_generational_suffixes() -> None:
    from camp_cite.coerce import contributors_from_raw

    c_three, _ = contributors_from_raw(None, "Smith, Jones and Brown", is_org=False, role="author")
    assert [c.family for c in c_three] == ["Smith", "Jones", "Brown"]

    c_init_then_sur, _ = contributors_from_raw(
        None, "Smith, J., Jones", is_org=False, role="author"
    )
    assert [(c.family, c.given) for c in c_init_then_sur] == [("Smith", "J."), ("Jones", "")]

    c_gen, _ = contributors_from_raw(None, "Smith, J., Jr., Brown, A.", is_org=False, role="author")
    assert [(c.family, c.given, c.suffix) for c in c_gen] == [
        ("Smith", "J.", "Jr."),
        ("Brown", "A.", ""),
    ]

    c_inv_init, _ = contributors_from_raw(
        None, "Smith, J. and Brown, A.", is_org=False, role="author"
    )
    assert [(c.family, c.given) for c in c_inv_init] == [("Smith", "J."), ("Brown", "A.")]

    c_inv_full, _ = contributors_from_raw(
        None, "Smith, John and Brown, Ada", is_org=False, role="author"
    )
    assert [(c.family, c.given) for c in c_inv_full] == [("Smith", "John"), ("Brown", "Ada")]


def test_uncited_plan_order_independence_and_handle_sort_check_parity() -> None:
    from camp_cite import TextDraftInput, check, generate

    plugin = HarvardCtrPlugin()
    apples = _book_card("A", authors=(Contributor(family="Smith", given="Ada"),), title="Apples")
    bananas = _book_card("B", authors=(Contributor(family="Smith", given="Ada"),), title="Bananas")

    plan_ab = plugin.plan_document((apples, bananas))
    plan_ba = plugin.plan_document((bananas, apples))
    assert dict(plan_ab.year_suffixes) == {"A": "a", "B": "b"}
    assert dict(plan_ba.year_suffixes) == {"A": "a", "B": "b"}
    assert [e.text for e in plugin.render_bibliography(plan_ab)] == [
        e.text for e in plugin.render_bibliography(plan_ba)
    ]

    handle_cards = (
        SourceCard(
            source_id="u_h",
            source_type=SourceType.SOCIAL_MEDIA,
            handle="u/alpha_user",
            published_date=PartialDate(year=2024, month=5, day=1),
            title="Reddit note",
            container_title="Reddit",
            url="https://example.org/u1",
            accessed_date=PartialDate(year=2024, month=5, day=2),
        ),
        SourceCard(
            source_id="r_h",
            source_type=SourceType.SOCIAL_MEDIA,
            handle="r/alpha_sub",
            published_date=PartialDate(year=2024, month=5, day=1),
            title="Subreddit note",
            container_title="Reddit",
            url="https://example.org/r1",
            accessed_date=PartialDate(year=2024, month=5, day=2),
        ),
        SourceCard(
            source_id="at_z",
            source_type=SourceType.SOCIAL_MEDIA,
            handle="@zulu_user",
            published_date=PartialDate(year=2024, month=5, day=1),
            title="X post",
            container_title="X",
            url="https://example.org/x1",
            accessed_date=PartialDate(year=2024, month=5, day=2),
        ),
        _book_card("mid", authors=(Contributor(family="Mid", given="Ada"),), title="Mid book"),
    )
    gen = generate(handle_cards, style_id="harvard_ctr")
    assert [e.source_id for e in gen.entries] == ["at_z", "mid", "r_h", "u_h"]
    body = " ".join(c.parenthetical for c in gen.citations)
    refs = "\n".join(e.text for e in gen.entries)
    checked = check(TextDraftInput(body=body, references=refs), style_id="harvard_ctr")
    assert "ref-alphabetical-order" not in {issue.code for issue in checked.issues}


def test_style_reference_line_avoids_fanout_and_falls_back_without_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from camp_cite.styles.harvard_ctr import (
        StyledLine,
        _lean_locator,
        format_reference,
        style_reference_line,
    )
    from essay_writer.citations.camp_cite_adapter import style_saved_reference_line

    sources = [
        {
            "source_id": f"S{idx}",
            "author": f"Author{idx}, A.",
            "year": "2024",
            "title": f"Handbook topic {idx}",
            "publisher": "Northbridge Press",
        }
        for idx in range(1, 5)
    ]
    hand_edited = "Custom, Z. (2023) 'Hand edited article', Journal of Policy, 2(1), pp. 1\u20135."
    calls = 0
    real_run = _lean_locator.run_camp_cite_cli

    def _counting_run(*args: Any, **kwargs: Any) -> bytes:
        nonlocal calls
        calls += 1
        return real_run(*args, **kwargs)

    monkeypatch.setattr(_lean_locator, "run_camp_cite_cli", _counting_run)
    styled_miss = style_reference_line(
        hand_edited,
        sources,
        exact_lookup={"Other (2024) Title.": StyledLine("Other (2024) Title.", ())},
    )
    assert calls == 0
    assert styled_miss.text == hand_edited
    assert any(r.italic and r.text == "Journal of Policy" for r in styled_miss.runs)

    adapter_runs = style_saved_reference_line(
        hand_edited,
        sources,
        referencing_style="harvard_ctr",
        exact_lookup={"Other (2024) Title.": (TextRun("Other (2024) Title."),)},
    )
    assert calls == 0
    assert any(r.italic and r.text == "Journal of Policy" for r in adapter_runs)

    calls = 0
    styled_none = style_reference_line(hand_edited, sources, exact_lookup=None)
    assert calls == 1
    assert styled_none.text == hand_edited

    monkeypatch.setattr(_lean_locator, "run_camp_cite_cli", real_run)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(tmp_path / "empty-cache"))
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)

    fallback = style_reference_line(hand_edited, sources, exact_lookup=None)
    assert fallback.text == hand_edited
    assert any(r.italic and r.text == "Journal of Policy" for r in fallback.runs)

    with pytest.raises(LeanKernelUnavailableError):
        format_reference(sources[0])
    with pytest.raises(LeanKernelUnavailableError):
        HarvardCtrPlugin().plan_document((_book_card("B1"),), ())


def test_style_reference_line_bounds_and_huge_int_source_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_locator, style_reference_line
    from camp_cite.styles.harvard_ctr._lean_wire import WIRE_MAX_ELEMENTS

    calls = 0

    def _fail_if_called(*args: Any, **kwargs: Any) -> bytes:
        nonlocal calls
        calls += 1
        raise AssertionError("camp-cite-cli must not be invoked when pre-validation fails")

    monkeypatch.setattr(_lean_locator, "run_camp_cite_cli", _fail_if_called)
    hand_edited = "Custom, Z. (2023) 'Hand edited article', Journal of Policy, 2(1), pp. 1\u20135."

    many_sources = [
        {"source_id": f"M{idx}", "author": "Lee, A.", "year": "2024", "title": f"Work {idx}"}
        for idx in range(WIRE_MAX_ELEMENTS + 1)
    ]
    bounded = style_reference_line(hand_edited, many_sources, exact_lookup=None)
    assert calls == 0
    assert bounded.text == hand_edited
    assert any(r.italic and r.text == "Journal of Policy" for r in bounded.runs)

    huge_id_sources = [
        {"source_id": 10**4400, "author": "Lee, A.", "year": "2024", "title": "Huge ID"}
    ]
    huge_fallback = style_reference_line(hand_edited, huge_id_sources, exact_lookup=None)
    assert calls == 0
    assert huge_fallback.text == hand_edited
    assert any(r.italic and r.text == "Journal of Policy" for r in huge_fallback.runs)


def test_encode_partial_date_rejects_conflicting_raw_year() -> None:
    from camp_cite.styles.harvard_ctr._lean_fields import encode_partial_date_for_lean

    assert encode_partial_date_for_lean(PartialDate(year=2024, raw="14 March")) == {
        "year": 2024,
        "month": 3,
        "day": 14,
    }
    assert encode_partial_date_for_lean(PartialDate(year=2024, raw="5 February 2024")) == {
        "year": 2024,
        "month": 2,
        "day": 5,
    }
    assert encode_partial_date_for_lean(PartialDate(year=2024, raw="14 March 2020")) == {
        "year": 2024
    }


def test_contributor_suffix_wire_encoding_and_initials_first_formatting() -> None:
    from camp_cite.styles.harvard_ctr._lean_fields import (
        encode_contributor_for_lean,
        join_initials_first_names,
    )

    with_jr = encode_contributor_for_lean(Contributor(family="Smith", given="John", suffix="Jr."))
    assert with_jr == {
        "kind": "person",
        "surname": "Smith",
        "initials": "J.",
        "role": "author",
        "suffix": "Jr.",
    }

    with_blank = encode_contributor_for_lean(
        Contributor(family="Smith", given="John", suffix="   ")
    )
    assert with_blank == {
        "kind": "person",
        "surname": "Smith",
        "initials": "J.",
        "role": "author",
    }

    mononym_plain = encode_contributor_for_lean(
        Contributor(family="Plato", literal="Plato", is_mononym=True, suffix=" ")
    )
    assert mononym_plain == {
        "kind": "person",
        "surname": "Plato",
        "initials": "",
        "role": "author",
        "isMononym": True,
    }

    mononym_suffixed = encode_contributor_for_lean(
        Contributor(family="Pliny", literal="Pliny", is_mononym=True, suffix="II")
    )
    assert mononym_suffixed == {
        "kind": "person",
        "surname": "Pliny",
        "initials": "",
        "role": "author",
        "isMononym": True,
        "suffix": "II",
    }

    assert (
        join_initials_first_names(
            (
                Contributor(family="King", given="Martin Luther", suffix="Jr."),
                Contributor(family="Brown", given="Alice", suffix="III"),
            )
        )
        == "M.L. King, Jr. and A. Brown, III"
    )


def test_force_accessed_with_doi_wire_encoding_and_ondemand_propagation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

    doi_card = SourceCard(
        source_id="DOI1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Signal clarity",
        container_title="Marine Review",
        volume="10",
        issue="2",
        pages="12-24",
        doi="10.5555/example.mr.2024.12",
        accessed_date=PartialDate(year=2025, month=5, day=12),
    )

    default_encoded = encode_document_for_lean((doi_card,), ())
    assert default_encoded.document["forceAccessedWithDoi"] is False
    assert "accessedDate" not in default_encoded.document["records"][0]

    forced_encoded = encode_document_for_lean((doi_card,), (), force_accessed_with_doi=True)
    assert forced_encoded.document["forceAccessedWithDoi"] is True
    assert forced_encoded.document["records"][0]["accessedDate"] == {
        "year": 2025,
        "month": 5,
        "day": 12,
    }

    seen_requests: list[dict[str, Any]] = []

    def fake_cli(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        seen_requests.append(request)
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": "(Patel, 2024)"}],
                    "plain": "(Patel, 2024)",
                }
                for cl in request["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "DOI1",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024) 'Signal clarity'."}],
                    "plain": "Patel, R. (2024) 'Signal clarity'.",
                }
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fake_cli)
    plugin = HarvardCtrPlugin(force_accessed_with_doi=True)
    plan = plugin.plan_document((doi_card,), ())
    plugin.render_cluster(
        CitationCluster("c-page", "parenthetical", (CitationItem("DOI1", Locator("page", "14")),)),
        plan,
    )
    assert len(seen_requests) == 2
    assert seen_requests[0]["forceAccessedWithDoi"] is True
    assert seen_requests[1]["forceAccessedWithDoi"] is True


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_v020_suffixes_and_all_three_ctr_toggles_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import camp_cite

    cli_path = _find_live_cli()
    assert cli_path is not None
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")

    suffixed_book = _book_card(
        "SUF1",
        authors=(Contributor(family="Smith", given="John", suffix="Jr."),),
        translators=(Contributor(family="Brown", given="Alice", suffix="III"),),
        original_language="French",
        title="Civic methods",
        subtitle="",
        edition="",
    )
    doi_with_acc = SourceCard(
        source_id="DOI_ACC",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Telemetry accuracy",
        container_title="Marine Review",
        volume="12",
        issue="3",
        pages="10-20",
        doi="10.5555/example.mr.2024.10",
        accessed_date=PartialDate(year=2025, month=5, day=12),
    )
    doi_no_acc = SourceCard(
        source_id="DOI_NO_ACC",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Chen", given="Lin"),),
        published_date=PartialDate(year=2024),
        title="Sensor drift",
        container_title="Marine Review",
        volume="12",
        issue="4",
        pages="21-30",
        doi="10.5555/example.mr.2024.21",
    )
    four_authors = _book_card(
        "FOUR1",
        authors=(
            Contributor(family="Alpha", given="Ann"),
            Contributor(family="Beta", given="Ben"),
            Contributor(family="Gamma", given="Gail"),
            Contributor(family="Delta", given="Dan"),
        ),
        title="Team methods",
        subtitle="",
        edition="",
    )

    plugin_default = HarvardCtrPlugin()
    plan_default = plugin_default.plan_document((suffixed_book, doi_with_acc), ())
    bib_default = {e.source_id: e.text for e in plugin_default.render_bibliography(plan_default)}
    assert bib_default["SUF1"].startswith("Smith, J., Jr. (2024)")
    assert "Translated from the French by A. Brown, III." in bib_default["SUF1"]
    assert "(Accessed:" not in bib_default["DOI_ACC"]
    assert (
        plugin_default.render_cluster(
            CitationCluster("c-suf", "parenthetical", (CitationItem("SUF1"),)),
            plan_default,
        ).inline_text
        == "(Smith, 2024)"
    )

    plugin_force = HarvardCtrPlugin(force_accessed_with_doi=True)
    plan_force_acc = plugin_force.plan_document((doi_with_acc,), ())
    assert plan_force_acc.extra["lean_verdict"] == "ready"
    assert "(Accessed: 12 May 2025)." in plugin_force.render_bibliography(plan_force_acc)[0].text

    plan_force_warn = plugin_force.plan_document((doi_no_acc,), ())
    assert plan_force_warn.extra["lean_verdict"] == "ready"
    assert any(
        d.code == "MISSING_ACCESSED_DATE" and d.severity == "warning"
        for d in plan_force_warn.extra["lean_diagnostics"]
    )

    plugin_force_strict = HarvardCtrPlugin(strict_accessed_date=True, force_accessed_with_doi=True)
    plan_force_strict = plugin_force_strict.plan_document((doi_no_acc,), ())
    assert plan_force_strict.extra["lean_verdict"] == "needs_input"
    assert any(
        d.code == "MISSING_ACCESSED_DATE" and d.severity == "error"
        for d in plan_force_strict.extra["lean_diagnostics"]
    )
    missing_strict, _notes_strict = plugin_force_strict.check_missing_fields(doi_no_acc)
    assert "accessed_date" in missing_strict

    gen_toggles = camp_cite.generate(
        (four_authors, doi_with_acc, doi_no_acc),
        style_id="harvard_ctr",
        list_all_authors_in_refs=False,
        strict_accessed_date=True,
        force_accessed_with_doi=True,
    )
    gen_by_id = {e.source_id: e.text for e in gen_toggles.entries}
    gen_cits = {c.source_id: c for c in gen_toggles.citations}
    assert "Alpha, A. et al." in gen_by_id["FOUR1"]
    assert "(Accessed: 12 May 2025)." in gen_by_id["DOI_ACC"]
    assert "accessed_date" in gen_cits["DOI_NO_ACC"].missing_fields

    gen_after = camp_cite.generate((four_authors, doi_with_acc), style_id="harvard_ctr")
    after_by_id = {e.source_id: e.text for e in gen_after.entries}
    assert "Alpha, A., Beta, B., Gamma, G. and Delta, D." in after_by_id["FOUR1"]
    assert "(Accessed:" not in after_by_id["DOI_ACC"]

    gen_apa = camp_cite.generate(
        (four_authors,),
        style_id="apa7",
        list_all_authors_in_refs=False,
        strict_accessed_date=True,
        force_accessed_with_doi=True,
    )
    assert gen_apa.style_id == "apa7"
    assert len(gen_apa.entries) == 1


def test_ctr_probe_ids_sanitized_and_collisions_suffixed() -> None:
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

    dirty_sid = "s\u202e1\x00\n"
    card = _book_card(dirty_sid)
    colliding = (
        CitationCluster("__probe_p_s1", "parenthetical", (CitationItem(dirty_sid),), 0),
        CitationCluster("__probe_n_s1__1", "narrative", (CitationItem(dirty_sid),), 1),
    )
    encoded = encode_document_for_lean((card,), colliding)
    probe_clusters = [
        cl for cl in encoded.document["clusters"] if cl["id"] in encoded.probe_cluster_map
    ]
    assert [cl["id"] for cl in probe_clusters] == ["__probe_p_s1__2", "__probe_n_s1__2"]
    for cl in probe_clusters:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in cl["id"]
        assert cl["items"] == [{"recordId": "s1"}]
    assert encoded.probe_cluster_map == {
        "__probe_p_s1__2": (dirty_sid, "parenthetical"),
        "__probe_n_s1__2": (dirty_sid, "narrative"),
    }

    plain_encoded = encode_document_for_lean((card,), ())
    assert list(plain_encoded.probe_cluster_map) == ["__probe_p_s1", "__probe_n_s1"]
    for pid in plain_encoded.probe_cluster_map:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in pid
    with pytest.raises(ValueError, match="collide after sanitization"):
        encode_document_for_lean((card, _book_card("s1")))


def test_live_ctr_dirty_source_id_preserves_bibliography_and_subset() -> None:
    from camp_cite.styles.harvard_ctr._lean_locator import locate_camp_cite_cli

    try:
        locate_camp_cite_cli()
    except LeanKernelUnavailableError:
        pytest.skip("Verified camp-cite-cli is not configured")

    plugin = HarvardCtrPlugin()
    dirty_sid = "s\u202e1\x00\n"
    card = _book_card(dirty_sid)
    cluster = CitationCluster("c1", "parenthetical", (CitationItem(dirty_sid),), 0)
    plan = plugin.plan_document((card,), (cluster,))
    bib = plugin.render_bibliography(plan)
    assert [entry.source_id for entry in bib] == [dirty_sid]
    assert bib[0].text == (
        "Patel, R. (2024) Coastal engineering: methods in Scotland. 2nd edn. Northbridge Press."
    )
    assert plan.bibliography_order == (dirty_sid,)
    assert plugin.render_cluster(cluster, plan).inline_text == "(Patel, 2024)"
    subset = plugin.plan_subset(plan, (dirty_sid,))
    assert [entry.source_id for entry in plugin.render_bibliography(subset)] == [dirty_sid]


def test_ctr_dirty_source_id_sanitized_in_diagnostics_notes_warnings_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import camp_cite
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge
    from camp_cite.styles.harvard_ctr._lean_decode import lean_diagnostics_to_missing_fields
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean

    dirty_sid = "s\u202e1\x00\n"
    card = _book_card(
        dirty_sid,
        published_date=PartialDate(year=-500, raw="500 BCE"),
        doi="not-a-doi",
        url="ftp://example.org/file",
        has_et_al=True,
        retracted=True,
    )
    sec_cl = CitationCluster(
        "sec",
        "parenthetical",
        (CitationItem(dirty_sid, secondary_of=SecondaryRef("Darwin", "500 BCE")),),
    )
    encoded = encode_document_for_lean((card,), (sec_cl,))
    assert encoded.diagnostics
    for diag in encoded.diagnostics:
        assert diag.source_id == "s1"
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in diag.source_id
            assert ch not in diag.message

    _missing, notes = lean_diagnostics_to_missing_fields(
        card, encoded.diagnostics, was_bare_offline=True
    )
    assert notes
    for note in notes:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in note

    def fake_cli(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": "(Patel, 2024)"}],
                    "plain": "(Patel, 2024)",
                }
                for cl in request["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "s1",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024) Book."}],
                    "plain": "Patel, R. (2024) Book.",
                }
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fake_cli)
    gen = camp_cite.generate((card,), style_id="harvard_ctr")
    assert gen.warnings == ("s1: Retracted work flagged.",)
    plugin = HarvardCtrPlugin()
    plan = plugin.plan_document((card,), ())
    with pytest.raises(ValueError, match=r"^missing1 is not in the list\.$"):
        plugin.render_cluster(
            CitationCluster("u", "parenthetical", (CitationItem("missing\u202e1\x00\n"),)), plan
        )
    with pytest.raises(ValueError, match=r"^missing1 is not in the list\.$"):
        plugin.plan_subset(plan, ("missing\u202e1\x00\n",))


def test_ctr_ondemand_anchor_deduplicates_dirty_source_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from camp_cite.styles.harvard_ctr import _lean_bridge as bridge

    dirty_sid = "s\u202e1\x00\n"
    card_a = _book_card(dirty_sid, title="Alpha work")
    card_b = _book_card("s2", title="Beta work")
    requests_seen: list[dict[str, Any]] = []

    def fake_cli(request: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        requests_seen.append(request)
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": "(Patel, 2024a)"}],
                    "plain": "(Patel, 2024a)",
                }
                for cl in request["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "s1",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024a) Alpha work."}],
                    "plain": "Patel, R. (2024a) Alpha work.",
                },
                {
                    "recordId": "s2",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024b) Beta work."}],
                    "plain": "Patel, R. (2024b) Beta work.",
                },
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr(bridge, "run_camp_cite_cli_json", fake_cli)
    plugin = HarvardCtrPlugin()
    clusters = (
        CitationCluster("c1", "parenthetical", (CitationItem(dirty_sid),), 0),
        CitationCluster("c2", "parenthetical", (CitationItem("s2"),), 1),
    )
    plan = plugin.plan_document((card_a, card_b), clusters)
    plugin.render_cluster(
        CitationCluster("od", "parenthetical", (CitationItem(dirty_sid, Locator("page", "7")),)),
        plan,
    )
    assert len(requests_seen) == 2
    anchor_ids = [
        cl["id"] for cl in requests_seen[1]["clusters"] if str(cl["id"]).startswith("__anchor_")
    ]
    assert anchor_ids == []


def test_ctr_forbidden_control_parity_and_diagnostic_sanitization() -> None:
    import camp_cite
    from camp_cite.styles.harvard_ctr._lean_decode import (
        decode_lean_plan,
        lean_diagnostics_to_missing_fields,
    )
    from camp_cite.styles.harvard_ctr._lean_sections import clean_field_text, sanitize_clean_text
    from camp_cite.styles.harvard_ctr._lean_wire import EncodedWireDocument

    forbidden = (
        "\x00\x09\x0a\x0d\x1f\x7f\x85\x9b\u00ad\u034f\u061c\u180e"
        "\u200b\u200e\u200f\u2028\u2029\u202a\u202e\u2060\u2066\u2069"
        "\ud800\ufeff\ufff9\ufffb\ufffe\uffff\U000e0000\U000e0100\U000e0fff"
    )
    assert sanitize_clean_text(f"A{forbidden}\u200c\u200dB") == "A\u200c\u200dB"
    assert clean_field_text("A\x85B\u2028C\u2029D\u034fE\U000e0100F\nG") == "ABCDEF G"

    dirty_card = SourceCard(
        "s\x9b1\u034f",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith\u034f", given="A."),),
        published_date=PartialDate(year=2024),
        title="Model\u034f Study\U000e0100",
        container_title="Policy\x9b Review",
        volume="1",
        pages="1-5",
        retracted=True,
        retraction_doi="10.5555/retract\x9b\u034f\U000e0100\u200b",
    )
    _, notes = lean_diagnostics_to_missing_fields(dirty_card, ())
    assert any("10.5555/retract" in n for n in notes)
    for note in notes:
        for bad in ("\x9b", "\u034f", "\U000e0100", "\u200b"):
            assert bad not in note

    enc = EncodedWireDocument(
        document={"clusters": []},
        diagnostics=(),
        cited_ids=(),
        cluster_ids=(),
        probe_cluster_map={},
        secondary_counter=0,
        record_id_map={"s1": "s1"},
    )
    plan = decode_lean_plan(
        {
            "verdict": "needs_input",
            "renderedClusters": [],
            "bibliography": [],
            "diagnostics": [
                {
                    "code": "BAD\x9b_CODE\u200b",
                    "severity": "warning",
                    "message": "Bad\u034f message\U000e0100",
                    "recordId": "s\x9b1",
                }
            ],
        },
        enc,
        {"s1": dirty_card},
    )
    diag = plan.extra["lean_diagnostics"][0]
    assert diag.code == "BAD_CODE"
    assert diag.message == "Bad message"
    assert diag.source_id == "s1"

    for style_id in ("harvard_ctr", "apa7", "harvard_au"):
        gen = camp_cite.generate([dirty_card], style_id=style_id)
        assert gen.entries
        for bad in ("\x9b", "\u034f", "\U000e0100", "\u200b"):
            assert bad not in gen.entries[0].text
            assert all(bad not in note for note in gen.before_you_submit)


def test_ctr_suppress_date_adapter_and_generic_fallback_nonblocking(tmp_path: Any) -> None:
    from camp_cite.docx_io import write_references_docx
    from camp_cite.styles.harvard_ctr import HarvardCtrPlugin
    from camp_cite.styles.harvard_ctr._lean_bridge import check_missing_fields_lean
    from camp_cite.styles.harvard_ctr._lean_decode import cluster_signature
    from camp_cite.styles.harvard_ctr._lean_wire import encode_document_for_lean
    from essay_writer.citations.camp_cite_adapter import marker_span_to_cluster
    from essay_writer.citations.writer_markers import MarkerItem, MarkerSpan

    span = MarkerSpan(
        start=0,
        end=10,
        raw="[@o1, p. 8]",
        form="parenthetical",
        items=(MarkerItem(source_id="o1", page="p. 8"),),
    )
    adapted = marker_span_to_cluster(
        span,
        occurrence_id="c_page",
        position_index=1,
        suppress_author=True,
        suppress_date=True,
    )
    assert adapted.suppress_author is True
    assert adapted.suppress_date is True

    other_card = SourceCard(
        "o1",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Archival field notes",
        publisher="Example Press",
    )
    cl_dated = CitationCluster(
        "c_dated",
        "parenthetical",
        (CitationItem("o1", locator=Locator("page", "8")),),
        0,
        suppress_author=True,
    )
    cl_author_page = CitationCluster(
        "c_auth_page",
        "parenthetical",
        (CitationItem("o1", locator=Locator("page", "8")),),
        2,
        suppress_date=True,
    )
    assert cluster_signature(cl_dated) != cluster_signature(adapted)

    encoded = encode_document_for_lean((other_card,), (cl_dated, adapted, cl_author_page))
    by_cid = {cl["id"]: cl["items"][0] for cl in encoded.document["clusters"]}
    assert "suppressDate" not in by_cid["c_dated"]
    assert by_cid["c_page"]["suppressDate"] is True
    assert by_cid["c_auth_page"]["suppressDate"] is True

    plugin = HarvardCtrPlugin()
    plan = plugin.plan_document((other_card,), (cl_dated, adapted, cl_author_page))
    assert plan.extra["lean_verdict"] == "ready"
    assert plugin.render_cluster(cl_dated, plan).inline_text == "(2022, p. 8)"
    assert plugin.render_cluster(adapted, plan).inline_text == "(p. 8)"
    assert plugin.render_cluster(cl_author_page, plan).inline_text == "(Smith, p. 8)"

    fallback_diags = [
        d for d in plan.extra["lean_diagnostics"] if d.code == "GENERIC_FALLBACK_USED"
    ]
    assert len(fallback_diags) == 1
    assert fallback_diags[0].severity == "warning"
    assert fallback_diags[0].source_id == "o1"

    missing, notes = check_missing_fields_lean(other_card)
    assert missing == ()
    assert any("closest-match CTR 13th fallback" in n for n in notes)

    out_docx = tmp_path / "ctr_other.docx"
    write_references_docx(
        plugin.render_bibliography(plan),
        out_docx,
        layout=plugin.metadata.bibliography_layout,
        style_display_name=plugin.metadata.display_name,
    )
    assert out_docx.is_file() and out_docx.stat().st_size > 0

    explicit_field = SourceCard(
        "e1",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Explicit field book",
        publisher="Example Press",
        ctr_section="G1.1",
    )
    explicit_extra = SourceCard(
        "e2",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Explicit extra book",
        publisher="Example Press",
        extra={"ctr_section": "G1.1"},
    )
    webpage_card = SourceCard(
        "w1",
        SourceType.WEBPAGE,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Open data guide",
        url="https://example.org/guide",
        accessed_date=PartialDate(year=2024, month=5, day=1),
    )
    clean_plan = plugin.plan_document((explicit_field, explicit_extra, webpage_card), ())
    assert clean_plan.extra["lean_verdict"] == "ready"
    assert not any(d.code == "GENERIC_FALLBACK_USED" for d in clean_plan.extra["lean_diagnostics"])
