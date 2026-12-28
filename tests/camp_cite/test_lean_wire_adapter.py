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

ROOT = Path(__file__).resolve().parents[2]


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
    assert schema["schemaVersion"] == 1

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
        {"kind": "person", "surname": "Darwin", "initials": "", "role": "author"}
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
    plugin = HarvardCtrPlugin(backend="lean")
    with pytest.raises(LeanWireBoundsError) as plan_exc:
        plugin.plan_document(huge_cards, ())
    assert plan_exc.value.code == "INPUT_TOO_LARGE"
    assert cli_calls == 0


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
    plugin = HarvardCtrPlugin(backend="lean")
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


def test_backend_routing_defaults_fail_closed_and_shadow_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CAMP_CITE_CTR_BACKEND", raising=False)
    monkeypatch.setenv("CAMP_CITE_CACHE_DIR", str(tmp_path / "empty-cache"))
    monkeypatch.delenv("CAMP_CITE_CLI_PATH", raising=False)
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)

    card = _book_card("B1")

    default_plugin = HarvardCtrPlugin()
    py_plan = default_plugin.plan_document((card,), ())
    assert "lean_backend" not in py_plan.extra
    assert "lean_shadow" not in py_plan.extra

    with pytest.raises(ValueError, match="CAMP_CITE_CTR_BACKEND"):
        HarvardCtrPlugin(backend="invalid_backend")

    monkeypatch.setenv("CAMP_CITE_CTR_BACKEND", "invalid_env_backend")
    with pytest.raises(ValueError, match="CAMP_CITE_CTR_BACKEND"):
        default_plugin.plan_document((card,), ())

    monkeypatch.setenv("CAMP_CITE_CTR_BACKEND", "lean")
    with pytest.raises(LeanKernelUnavailableError):
        default_plugin.plan_document((card,), ())

    monkeypatch.setenv("CAMP_CITE_CTR_BACKEND", "shadow")
    shadow_plan = default_plugin.plan_document((card,), ())
    assert shadow_plan.bibliography_order == py_plan.bibliography_order
    assert shadow_plan.extra["lean_shadow"]["ok"] is False
    assert shadow_plan.extra["lean_shadow"]["error_code"] in {
        "missing_binary",
        "unsupported_platform",
    }


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_end_to_end_books_chapters_journals_disambiguation_secondary_and_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli_path = _find_live_cli()
    assert cli_path is not None
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", str(cli_path))
    monkeypatch.setenv("CAMP_CITE_ALLOW_UNPINNED_CLI", "1")

    plugin = HarvardCtrPlugin(backend="lean")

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

    unsup = _book_card("U1", ctr_section="G19.18")
    refused_plan = plugin.plan_document((unsup,), ())
    assert refused_plan.extra["lean_verdict"] == "refused"
    assert any(d.code == "UNSUPPORTED_SECTION" for d in refused_plan.extra["lean_diagnostics"])
    assert plugin.render_bibliography(refused_plan) == ()


@pytest.mark.skipif(_find_live_cli() is None, reason="Local camp-cite-cli binary not built")
def test_live_cli_all_17_source_types_and_shadow_mode(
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

    lean_plugin = HarvardCtrPlugin(backend="lean")
    lean_plan = lean_plugin.plan_document(cards, ())
    assert lean_plan.extra["lean_verdict"] == "ready"
    lean_bib = lean_plugin.render_bibliography(lean_plan)
    assert len(lean_bib) == 17

    shadow_plugin = HarvardCtrPlugin(backend="shadow")
    shadow_plan = shadow_plugin.plan_document(cards[:3], ())
    assert shadow_plan.extra["lean_shadow"]["ok"] is True
    assert shadow_plan.extra["lean_shadow"]["verdict"] == "ready"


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
    plugin = HarvardCtrPlugin(backend="lean")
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
    plugin = HarvardCtrPlugin(backend="lean")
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
    plugin_all = HarvardCtrPlugin(backend="lean", list_all_authors_in_refs=True)
    plan_all = plugin_all.plan_document((four_author_book,), ())
    bib_all = plugin_all.render_bibliography(plan_all)[0].text
    assert "Alpha, A., Beta, B., Gamma, G. and Delta, D." in bib_all
    assert "et al." not in bib_all

    plugin_etal = HarvardCtrPlugin(backend="lean", list_all_authors_in_refs=False)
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

    strict_plugin = HarvardCtrPlugin(backend="lean", strict_accessed_date=True)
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
