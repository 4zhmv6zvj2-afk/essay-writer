"""Comprehensive characterization tests for ``camp_cite.coerce``."""

from __future__ import annotations

from dataclasses import fields as dataclass_fields
from typing import Any

import pytest

from camp_cite.coerce import (
    CARD_TYPE_TO_CSL,
    FORBIDDEN_CONTROL_RANGE,
    JURISDICTION_ALIASES,
    MAX_CONTRIBUTOR_COUNT,
    MAX_DATE_FIELD_LEN,
    MAX_DESCRIPTOR_COUNT,
    MAX_DESCRIPTOR_LEN,
    MAX_EXTRA_KEYS,
    MAX_FREE_TEXT_LEN,
    MAX_HANDLE_LEN,
    MAX_PROVENANCE_KEYS,
    SOURCE_TYPE_ALIASES,
    clean_scalar,
    coerce_partial_date,
    contributor_from_mapping,
    contributor_from_string,
    contributor_to_dict,
    contributors_from_raw,
    dedupe_contributors,
    mapping_to_source_card,
    normalize_container_title,
    normalize_descriptors,
    normalize_handle,
    normalize_jurisdiction,
    normalize_source_type,
    parse_partial_date,
    partial_date_to_dict,
    sanitize_text_field,
    source_card_to_mapping,
    strip_control_and_bidi,
)
from camp_cite.model import Contributor, FieldProvenance, PartialDate, SourceCard, SourceType


@pytest.mark.parametrize(
    ("raw_type", "expected"),
    [
        (SourceType.BOOK, SourceType.BOOK),
        ("journal_article", SourceType.JOURNAL_ARTICLE),
        ("article-journal", SourceType.JOURNAL_ARTICLE),
        ("edited-book", SourceType.BOOK),
        ("incollection", SourceType.BOOK_CHAPTER),
        ("working-paper", SourceType.REPORT),
        ("dissertation", SourceType.THESIS),
        ("post", SourceType.WEBPAGE),
        ("post-weblog", SourceType.WEBPAGE),
        ("blog post", SourceType.WEBPAGE),
        ("article-newspaper", SourceType.NEWS_ARTICLE),
        ("magazine", SourceType.NEWS_ARTICLE),
        ("posted-content", SourceType.PREPRINT),
        ("proceedings-article", SourceType.CONFERENCE_PAPER),
        ("data-set", SourceType.DATASET),
        ("llm", SourceType.SOFTWARE),
        ("generative-ai", SourceType.SOFTWARE),
        ("x-post", SourceType.SOCIAL_MEDIA),
        ("tweet", SourceType.SOCIAL_MEDIA),
        ("statute", SourceType.LEGISLATION),
        ("court-case", SourceType.CASE_LAW),
        ("iso-standard", SourceType.STANDARD),
        ("podcast", SourceType.AUDIOVISUAL),
        ("totally-unknown-type", SourceType.OTHER),
        ("", SourceType.OTHER),
    ],
)
def test_normalize_source_type_aliases(raw_type: SourceType | str, expected: SourceType) -> None:
    assert normalize_source_type(raw_type) is expected


def test_source_type_tables_cover_all_enum_members() -> None:
    members = tuple(SourceType)
    assert len(members) == 17
    for member in members:
        assert member in CARD_TYPE_TO_CSL
        assert SOURCE_TYPE_ALIASES[member.value] is member


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("uk", "UK"),
        ("England and Wales", "UK"),
        ("hksar", "HK"),
        ("Hong Kong SAR", "HK"),
        ("P.R.C.", "CN"),
        ("Commonwealth of Australia", "AU"),
        ("U.S.A.", "US"),
        ("European Union", "EU"),
        ("NSW", "NSW"),
        ("   ", ""),
    ],
)
def test_normalize_jurisdiction_aliases_and_custom_verbatim(raw: str, expected: str) -> None:
    assert normalize_jurisdiction(raw) == expected
    assert "uk" in JURISDICTION_ALIASES


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("@researcher", "@researcher"),
        ("@@researcher", "@researcher"),
        ("researcher", "@researcher"),
        ("[@researcher]", "@researcher"),
        ("u/academic_user", "u/academic_user"),
        ("@u/academic_user", "u/academic_user"),
        ("r/science", "r/science"),
        ("World Health Org", "World Health Org"),
        ("@spaced handle", "@spaced handle"),
        ("[@]", ""),
        ("[]", ""),
        ("", ""),
    ],
)
def test_normalize_handle_variants(raw: str, expected: str) -> None:
    assert normalize_handle(raw) == expected


def test_normalize_descriptors_dedupes_strips_brackets_and_caps() -> None:
    assert normalize_descriptors(None) == ()
    assert normalize_descriptors(b"Video") == ()
    assert normalize_descriptors("[Video]") == ("Video",)
    assert normalize_descriptors("[]") == ()
    raw = [
        "[Podcast]",
        "podcast",
        "Video",
        "Transcript",
        "Slide deck",
        "Audio",
        "Image",
        "Infographic",
        "Webinar",
        "Overflow1",
        "Overflow2",
    ]
    result = normalize_descriptors(raw)
    assert len(result) == MAX_DESCRIPTOR_COUNT
    assert result[0] == "Podcast"
    assert "Overflow1" not in result

    long_desc = "x" * (MAX_DESCRIPTOR_LEN + 25)
    assert len(normalize_descriptors(long_desc)[0]) == MAX_DESCRIPTOR_LEN


def test_clean_scalar_handles_primitives_and_rejects_bool() -> None:
    assert clean_scalar("  hello  ") == "hello"
    assert clean_scalar(2024) == "2024"
    assert clean_scalar(True) == ""
    assert clean_scalar(False) == ""
    assert clean_scalar(None) == ""
    assert clean_scalar(3.14) == ""
    assert clean_scalar(["a"]) == ""


@pytest.mark.parametrize(
    ("raw_year", "raw_pub", "expected"),
    [
        ("", "", None),
        ("N/A", "unknown", None),
        (
            "2024",
            "2024-03-15",
            PartialDate(year=2024, month=3, day=15, status="published", raw="2024-03-15"),
        ),
        (
            "",
            "2024-03",
            PartialDate(year=2024, month=3, status="published", raw="2024-03"),
        ),
        (
            "",
            "2024-03-01/2024-03-15",
            PartialDate(
                year=2024,
                month=3,
                day=1,
                end_year=2024,
                end_month=3,
                end_day=15,
                status="published",
                raw="2024-03-01/2024-03-15",
            ),
        ),
        (
            "",
            "2024-03-01\u201305",
            PartialDate(
                year=2024,
                month=3,
                day=1,
                end_year=2024,
                end_month=3,
                end_day=5,
                status="published",
                raw="2024-03-01\u201305",
            ),
        ),
        (
            "",
            "2024-03/2024-05",
            PartialDate(
                year=2024,
                month=3,
                end_year=2024,
                end_month=5,
                status="published",
                raw="2024-03/2024-05",
            ),
        ),
        (
            "",
            "2024-03\u201306",
            PartialDate(
                year=2024,
                month=3,
                end_year=2024,
                end_month=6,
                status="published",
                raw="2024-03\u201306",
            ),
        ),
        (
            "2020-2024",
            "",
            PartialDate(year=2020, end_year=2024, status="published", raw="2020-2024"),
        ),
        (
            "ca. 1990\u20131995",
            "",
            PartialDate(
                year=1990, end_year=1995, circa=True, status="published", raw="ca. 1990\u20131995"
            ),
        ),
        (
            "2020-present",
            "",
            PartialDate(year=2020, circa=False, status="published", raw="2020\u2013present"),
        ),
        (
            "ca. 2015-ongoing",
            "",
            PartialDate(year=2015, circa=True, status="published", raw="ca. 2015\u2013ongoing"),
        ),
        (
            "ca. 1850",
            "",
            PartialDate(year=1850, circa=True, status="published", raw="ca. 1850"),
        ),
        ("n.d.", "", PartialDate(status="no_date", raw="n.d.")),
        ("no date", "", PartialDate(status="no_date", raw="no date")),
        ("in press", "", PartialDate(status="in_press", raw="in press")),
        ("forthcoming", "", PartialDate(status="forthcoming", raw="forthcoming")),
        ("advance online", "", PartialDate(status="advance_online", raw="advance online")),
        ("2024 Spring", "", PartialDate(year=2024, status="published", raw="2024 Spring")),
        ("Spring 2024", "", PartialDate(status="published", raw="Spring 2024")),
        ("2024-13-45", "", PartialDate(year=2024, status="published", raw="2024-13-45")),
        ("2024-2020", "", PartialDate(year=2024, status="published", raw="2024-2020")),
        ("2020-24", "", PartialDate(year=2020, status="published", raw="2020-24")),
    ],
)
def test_parse_partial_date_variants(
    raw_year: str, raw_pub: str, expected: PartialDate | None
) -> None:
    assert parse_partial_date(raw_year, raw_pub) == expected


def test_coerce_partial_date_and_round_trip() -> None:
    assert coerce_partial_date(None) is None
    existing = PartialDate(
        year=2021, month=6, day=9, season="Summer", circa=True, raw="Summer 2021"
    )
    assert coerce_partial_date(existing) is existing

    as_dict = partial_date_to_dict(existing)
    assert as_dict == {
        "year": 2021,
        "month": 6,
        "day": 9,
        "season": "Summer",
        "circa": True,
        "raw": "Summer 2021",
    }
    assert coerce_partial_date(as_dict) == existing

    ranged = PartialDate(
        year=2020,
        month=1,
        day=2,
        end_year=2021,
        end_month=3,
        end_day=4,
        status="forthcoming",
        raw="2020-2021",
    )
    ranged_dict = partial_date_to_dict(ranged)
    assert ranged_dict["status"] == "forthcoming"
    assert coerce_partial_date(ranged_dict) == ranged

    coerced_dirty = coerce_partial_date(
        {
            "year": True,
            "month": 5,
            "status": "bogus_status",
            "season": "<i>Autumn</i>",
            "circa": "true",
            "raw": "x" * (MAX_DATE_FIELD_LEN + 20),
        }
    )
    assert coerced_dirty is not None
    assert coerced_dirty.year is None
    assert coerced_dirty.month == 5
    assert coerced_dirty.status == "published"
    assert coerced_dirty.season == "Autumn"
    assert coerced_dirty.circa is False
    assert len(coerced_dirty.raw) == MAX_DATE_FIELD_LEN

    assert coerce_partial_date("2023-11-04") == PartialDate(
        year=2023, month=11, day=4, status="published", raw="2023-11-04"
    )
    assert coerce_partial_date(True) is None


def test_contributor_particles_cjk_mononyms_orgs_and_round_trips() -> None:
    dutch = Contributor(
        family="Berg",
        given="Jan",
        non_dropping_particle="van der",
        dropping_particle="de",
        suffix="Jr.",
    )
    dutch_dict = contributor_to_dict(dutch)
    assert dutch_dict["family"] == "van der Berg"
    assert dutch_dict["raw_family"] == "Berg"
    assert dutch_dict["non_dropping_particle"] == "van der"
    assert dutch_dict["given"] == "Jan de"
    assert dutch_dict["raw_given"] == "Jan"
    assert dutch_dict["dropping_particle"] == "de"
    assert dutch_dict["suffix"] == "Jr."
    rebuilt_dutch, et_al = contributor_from_mapping(dutch_dict, role="author")
    assert et_al is False
    assert rebuilt_dutch == dutch

    attached = Contributor(family="Mansoor", given="Tariq", non_dropping_particle="al-")
    attached_dict = contributor_to_dict(attached)
    assert attached_dict["family"] == "al-Mansoor"
    rebuilt_attached, _ = contributor_from_mapping(
        {"family": "al-Mansoor", "given": "Tariq", "non_dropping_particle": "al-"},
        role="author",
    )
    assert rebuilt_attached == attached

    apostrophe = Contributor(family="Connor", given="Sean", non_dropping_particle="O'")
    apostrophe_dict = contributor_to_dict(apostrophe)
    assert apostrophe_dict["family"] == "O'Connor"
    rebuilt_apostrophe, _ = contributor_from_mapping(apostrophe_dict, role="author")
    assert rebuilt_apostrophe == apostrophe

    cjk_static = Contributor(family="Zhang Wei", literal="Zhang Wei", static_ordering=True)
    cjk_dict = contributor_to_dict(cjk_static)
    assert cjk_dict == {"family": "Zhang Wei", "literal": "Zhang Wei", "static_ordering": True}
    rebuilt_cjk, _ = contributor_from_mapping(cjk_dict, role="author")
    assert rebuilt_cjk == cjk_static

    mononym = Contributor(family="Aristotle", literal="Aristotle", is_mononym=True)
    mononym_dict = contributor_to_dict(mononym)
    assert mononym_dict == {"family": "Aristotle", "literal": "Aristotle", "is_mononym": True}
    rebuilt_mononym, _ = contributor_from_mapping(mononym_dict, role="author")
    assert rebuilt_mononym == mononym

    org = Contributor(
        family="World Health Organization",
        literal="World Health Organization",
        is_organisation=True,
        organisation_abbreviation="WHO",
        parent_organisation="United Nations",
    )
    org_dict = contributor_to_dict(org)
    assert org_dict == {
        "organisation": "World Health Organization",
        "is_organisation": True,
        "family": "World Health Organization",
        "literal": "World Health Organization",
        "organisation_abbreviation": "WHO",
        "parent_organisation": "United Nations",
    }
    rebuilt_org, _ = contributor_from_mapping(org_dict, role="author")
    assert rebuilt_org == org

    legacy_org, _ = contributor_from_mapping(
        {
            "organization": "European Central Bank",
            "organization_abbreviation": "ECB",
            "parent_organization": "EU",
        },
        role="author",
    )
    assert legacy_org == Contributor(
        family="European Central Bank",
        literal="European Central Bank",
        is_organisation=True,
        organisation_abbreviation="ECB",
        parent_organisation="EU",
    )

    shorthand, sh_et_al = contributor_from_mapping(
        {"name": "Ada Lovelace", "role": "translator", "et_al": True},
        role="author",
    )
    assert sh_et_al is True
    assert shorthand == Contributor(family="Lovelace", given="Ada", role="translator")

    literal_only = Contributor(literal="Anonymous Collective", role="director")
    lit_dict = contributor_to_dict(literal_only, include_role=True)
    assert lit_dict == {
        "family": "Anonymous Collective",
        "literal": "Anonymous Collective",
        "role": "director",
    }
    assert contributor_to_dict(Contributor(is_organisation=True)) == {}
    assert contributor_to_dict(Contributor(is_mononym=True)) == {}


def test_contributors_from_raw_splitting_dedupe_and_bounds() -> None:
    parsed_semi, et1 = contributors_from_raw(
        None,
        "Smith, J.; van der Berg, A., Jr.; O'Connor, S. et al.",
        is_org=False,
        role="author",
    )
    assert et1 is True
    assert [(c.family, c.given, c.suffix) for c in parsed_semi] == [
        ("Smith", "J.", ""),
        ("van der Berg", "A.", "Jr."),
        ("O'Connor", "S.", ""),
    ]

    editors_from_author, _ = contributors_from_raw(
        None,
        "Brown, K. (ed.)",
        is_org=False,
        role="author",
    )
    assert len(editors_from_author) == 1
    assert editors_from_author[0].role == "editor"
    assert editors_from_author[0].family == "Brown"

    org_from_string, _ = contributors_from_raw(
        None,
        "Department of Health",
        is_org=False,
        role="author",
    )
    assert len(org_from_string) == 1
    assert org_from_string[0].is_organisation is True

    static_malay = contributor_from_string("Siti binti Hassan", is_org=False, role="author")
    assert static_malay.static_ordering is True
    assert static_malay.family == "Siti binti Hassan"

    deduped = dedupe_contributors(
        (
            Contributor(family="Lee", given="N. A."),
            Contributor(family="lee", given="N.A."),
            Contributor(family="Lee", given="N A"),
            Contributor(family="Lee", given="Nora"),
            Contributor(family="Lee", given="N. A.", role="editor"),
        )
    )
    assert [(c.family, c.given, c.role) for c in deduped] == [
        ("Lee", "N. A.", "author"),
        ("Lee", "Nora", "author"),
        ("Lee", "N. A.", "editor"),
    ]

    overflow_list = [f"Author{idx}, A." for idx in range(MAX_CONTRIBUTOR_COUNT + 25)]
    bounded, _ = contributors_from_raw(overflow_list, None, is_org=False, role="author")
    assert len(bounded) == MAX_CONTRIBUTOR_COUNT

    overflow_str = "; ".join(f"Author{idx}, B." for idx in range(MAX_CONTRIBUTOR_COUNT + 15))
    bounded_str, _ = contributors_from_raw(None, overflow_str, is_org=False, role="author")
    assert len(bounded_str) == MAX_CONTRIBUTOR_COUNT


def test_mapping_source_card_bidirectional_round_trip_all_fields() -> None:
    raw: dict[str, Any] = {
        "id": "IGNORED_BY_SOURCE_ID",
        "source_id": "CARD-42",
        "source_type": "conference_paper",
        "raw_source_type": "paper-conference",
        "language": "en-GB",
        "authors": [
            {"family": "van der Waals", "given": "Johannes D.", "non_dropping_particle": "van der"},
            {"family": "Curie", "given": "Marie", "et_al": True},
        ],
        "editors": [{"family": "Maxwell", "given": "James C."}],
        "translators": [{"family": "Bassi", "given": "Laura"}],
        "other_contributors": [{"family": "Nolan", "given": "Christopher", "role": "director"}],
        "published_date_struct": {"year": 2024, "month": 5, "day": 12, "raw": "2024-05-12"},
        "accessed_date_struct": {"year": 2025, "month": 1, "day": 9},
        "original_date": {"year": 1910, "circa": True, "raw": "ca. 1910"},
        "conference_date": {
            "year": 2024,
            "month": 5,
            "day": 10,
            "end_day": 12,
            "raw": "2024-05-10/12",
        },
        "is_dynamic_web": True,
        "title": "Should we rethink thermodynamics? A survey",
        "raw_title": "Should we rethink thermodynamics?",
        "subtitle": "A survey",
        "original_title": "Over de continuiteit",
        "short_title": "Thermodynamics survey",
        "journal": "Proceedings of Physics.. ",
        "container_title_short": "Proc. Phys.",
        "container_title_short_scheme": "iso4",
        "collection_title": "Lecture Notes in Physics",
        "volume_title": "Foundations",
        "title_casing": "sentence",
        "volume": "12",
        "issue": "3",
        "supplement": "S1",
        "pages": "101-125",
        "article_number": "e44",
        "edition": "2nd",
        "publisher": "Academic Press",
        "place": "London",
        "institution": "Royal Society",
        "genre": "Keynote",
        "number": "TR-99",
        "version": "1.2",
        "archive": "Zenodo",
        "archive_id": "123456",
        "conference_name": "EuroPhys 2024",
        "conference_location": "Vienna",
        "handle": "europhys",
        "descriptors": ["[Video]", "Slides"],
        "translated_title": "On continuity",
        "part_label": "Part II",
        "jurisdiction": "Hong Kong SAR",
        "legal_citation": "[2024] HKCFA 1",
        "court": "Court of Final Appeal",
        "ctrSection": "G2.4",
        "originalLanguage": "Dutch",
        "reprintNote": "Reprint 2024",
        "medium": "Online video",
        "recipient": "A. Committee",
        "description": "Recorded plenary",
        "inTextOnly": "true",
        "doi": "10.1000/phys.2024",
        "url": "https://example.org/phys",
        "isbn": "978-0-123456-47-2",
        "issn": "1234-5678",
        "pmid": "38123456",
        "pmcid": "PMC1098765",
        "arxiv_id": "2405.01234",
        "retracted": "TRUE",
        "retraction_doi": "10.1000/retract.2025",
        "source_origin": "crossref",
        "field_provenance": {"title": FieldProvenance.CROSSREF, "pages": "pdf"},
        "extra": {"note": "verified", "legacy_author": "MUST_BE_DROPPED"},
    }

    card = mapping_to_source_card(raw)
    assert card.source_id == "CARD-42"
    assert card.source_type is SourceType.CONFERENCE_PAPER
    assert card.raw_source_type == "paper-conference"
    assert card.has_et_al is True
    assert card.container_title == "Proceedings of Physics"
    assert card.publisher_place == "London"
    assert card.report_number == "TR-99"
    assert card.title == "Should we rethink thermodynamics?"
    assert card.subtitle == "A survey"
    assert card.handle == "@europhys"
    assert card.jurisdiction == "HK"
    assert card.descriptors == ("Video", "Slides")
    assert card.in_text_only is True
    assert card.retracted is True
    assert card.extra == {"note": "verified"}

    projected = source_card_to_mapping(card)
    assert projected["title"] == "Should we rethink thermodynamics? A survey"
    assert projected["raw_title"] == "Should we rethink thermodynamics?"
    assert projected["subtitle"] == "A survey"
    assert projected["container"] == "Proceedings of Physics"
    assert projected["place"] == "London"
    assert projected["number"] == "TR-99"
    assert projected["accessed"] == "9 January 2025"
    assert projected["authors"][-1]["et_al"] is True
    assert projected["other_contributors"][0]["role"] == "director"
    assert projected["extra"] == {"note": "verified"}

    second = mapping_to_source_card(projected)
    assert second == card

    baseline = SourceCard(source_id="")
    unchanged = [
        f.name
        for f in dataclass_fields(SourceCard)
        if getattr(card, f.name) == getattr(baseline, f.name)
    ]
    assert unchanged == []


def test_mapping_alias_precedence_legacy_fields_and_org_abbreviation() -> None:
    card = mapping_to_source_card(
        {
            "short_id": "SHORT-1",
            "type": "article-journal",
            "author": "World Health Organization",
            "organisation": True,
            "organisation_abbreviation": "WHO",
            "editor": "Smith, A.",
            "translator": "Jones, B.",
            "year": "2020-present",
            "published_date": "2020-04-01",
            "accessed": "2025-02-14",
            "locator": "pp. 10-12",
            "title": "Global report",
            "subtitle": "Annual edition",
            "container": "Primary Journal",
            "container_title": "Secondary Journal",
            "publisher_place": "Geneva",
            "place": "Zurich",
            "report_number": "WHO-01",
            "number": "OLD-01",
            "is_dynamic_web": "true",
            "title_casing": "invalid_mode",
        }
    )
    assert card.source_id == "SHORT-1"
    assert card.source_type is SourceType.JOURNAL_ARTICLE
    assert card.raw_source_type == "article-journal"
    assert len(card.authors) == 1
    assert card.authors[0].organisation_abbreviation == "WHO"
    assert card.container_title == "Primary Journal"
    assert card.publisher_place == "Geneva"
    assert card.report_number == "WHO-01"
    assert card.is_dynamic_web is False
    assert card.title_casing == "raw"
    assert card.accessed_date == PartialDate(year=2025, month=2, day=14, raw="2025-02-14")
    assert card.extra["legacy_author"] == "World Health Organization"
    assert card.extra["legacy_organisation"] == "true"
    assert card.extra["legacy_editor"] == "Smith, A."
    assert card.extra["legacy_translator"] == "Jones, B."
    assert card.extra["legacy_year"] == "2020-present"
    assert card.extra["legacy_published_date"] == "2020-04-01"
    assert card.extra["legacy_locator"] == "pp. 10-12"

    projected = source_card_to_mapping(card)
    assert projected["author"] == "World Health Organization"
    assert projected["organisation"] is True
    assert projected["editor"] == "Smith, A."
    assert projected["translator"] == "Jones, B."
    assert projected["year"] == "2020-present"
    assert projected["published_date"] == "2020-04-01"
    assert projected["locator"] == "pp. 10-12"
    assert projected["title"] == "Global report: Annual edition"
    assert "extra" not in projected

    override = mapping_to_source_card({"source_id": "INNER"}, source_id="EXPLICIT")
    assert override.source_id == "EXPLICIT"


def test_security_url_doi_raw_preservation_and_bounds() -> None:
    dirty_doi = "10.1000/bad\x1b\u202e\x9b"
    dirty_url = "https://example.org/a\x1b\u202e\u034f?x=1"
    card = mapping_to_source_card(
        {
            "source_id": "SEC-1",
            "title": "Clean\x00\u202e\u034f <b>Title</b> &amp; note",
            "doi": dirty_doi,
            "url": dirty_url,
            "field_provenance": {f"k{i}": f"v\u202e{i}" for i in range(MAX_PROVENANCE_KEYS + 12)},
            "extra": {f"e{i}": f"val\x00{i}" for i in range(MAX_EXTRA_KEYS + 10)},
        }
    )
    assert card.title == "Clean Title & note"
    assert card.doi == dirty_doi
    assert card.url == dirty_url
    assert len(card.field_provenance) == MAX_PROVENANCE_KEYS
    assert card.field_provenance["k0"] == "v0"
    assert len(card.extra) == MAX_EXTRA_KEYS
    assert card.extra["e0"] == "val0"

    projected = source_card_to_mapping(card)
    assert projected["doi"] == "10.1000/bad"
    assert projected["url"] == "https://example.org/a?x=1"

    ctrl_only = mapping_to_source_card(
        {
            "source_id": "SEC-2",
            "doi": "\x1b\u202e",
            "url": "\x9b\u034f",
        }
    )
    assert ctrl_only.doi == "\x1b\u202e"
    assert ctrl_only.url == "\x9b\u034f"
    ctrl_projected = source_card_to_mapping(ctrl_only)
    assert "doi" not in ctrl_projected
    assert "url" not in ctrl_projected

    long_text = "a" * (MAX_FREE_TEXT_LEN + 50)
    assert len(sanitize_text_field(long_text)) == MAX_FREE_TEXT_LEN
    assert len(strip_control_and_bidi("ok\x1b\u202e")) == 2
    assert r"\u2028-\u202e" in FORBIDDEN_CONTROL_RANGE
    assert len(normalize_container_title("Journal Name.. ")) == len("Journal Name")
    assert len(mapping_to_source_card({"handle": "@" + "a" * (MAX_HANDLE_LEN + 20)}).handle) == (
        MAX_HANDLE_LEN
    )


def test_date_projection_statuses_ranges_and_accessed_formats() -> None:
    no_date_map = source_card_to_mapping(
        SourceCard(source_id="D1", published_date=PartialDate(status="no_date", raw="n.d."))
    )
    assert "year" not in no_date_map
    assert "published_date" not in no_date_map
    assert no_date_map["published_date_struct"] == {"status": "no_date", "raw": "n.d."}

    in_press_map = source_card_to_mapping(
        SourceCard(source_id="D2", published_date=PartialDate(status="in_press"))
    )
    assert in_press_map["year"] == "in press"
    assert "published_date" not in in_press_map

    forthcoming_map = source_card_to_mapping(
        SourceCard(source_id="D3", published_date=PartialDate(status="forthcoming"))
    )
    assert forthcoming_map["year"] == "forthcoming"

    ongoing_map = source_card_to_mapping(
        SourceCard(
            source_id="D4",
            published_date=PartialDate(year=2018, circa=True, raw="ca. 2018-present"),
        )
    )
    assert ongoing_map["year"] == "ca. 2018\u2013present"
    assert "published_date" not in ongoing_map

    ym_accessed = source_card_to_mapping(
        SourceCard(source_id="D5", accessed_date=PartialDate(year=2024, month=11))
    )
    assert ym_accessed["accessed"] == "November 2024"

    y_accessed = source_card_to_mapping(
        SourceCard(source_id="D6", accessed_date=PartialDate(year=2024))
    )
    assert y_accessed["accessed"] == "2024"

    malformed_acc = mapping_to_source_card({"source_id": "D7", "accessed": "2024-13-40"})
    assert malformed_acc.accessed_date == PartialDate(raw="2024-13-40")

    human_acc = mapping_to_source_card({"source_id": "D8", "accessed": "15 March 2024"})
    assert human_acc.accessed_date == PartialDate(raw="15 March 2024")
    assert source_card_to_mapping(human_acc)["accessed"] == "15 March 2024"


def test_source_card_projection_type_and_sole_org_defaults() -> None:
    sole_org = SourceCard(
        source_id="ORG1",
        source_type=SourceType.REPORT,
        authors=(Contributor(family="UNESCO", literal="UNESCO", is_organisation=True),),
        title="Global Education Report",
    )
    projected = source_card_to_mapping(sole_org)
    assert projected["organisation"] is True
    assert projected["source_type"] == "report"
    assert projected["type"] == "report"
    assert "raw_source_type" not in projected

    other_card = SourceCard(source_id="OTH1", source_type=SourceType.OTHER, title="Misc")
    other_proj = source_card_to_mapping(other_card)
    assert "source_type" not in other_proj
    assert "type" not in other_proj

    org_with_flag, _ = contributor_from_mapping(
        {"organisation": "OECD", "is_organisation": True}, role="author"
    )
    assert org_with_flag == Contributor(family="", literal="", is_organisation=True)
    org_without_flag, _ = contributor_from_mapping({"organisation": "OECD"}, role="author")
    assert org_without_flag == Contributor(family="OECD", literal="OECD", is_organisation=True)


def test_alias_precedence_with_dirty_leading_values() -> None:
    dirty_raw_first = mapping_to_source_card(
        {
            "source_id": "AL1",
            "publisher_place": "<b></b>",
            "place": "London",
            "report_number": "N/A",
            "number": "42",
        }
    )
    assert dirty_raw_first.publisher_place == ""
    assert dirty_raw_first.report_number == ""

    blank_raw_first = mapping_to_source_card(
        {
            "source_id": "AL2",
            "publisher_place": "   ",
            "place": "London",
            "report_number": "",
            "number": "42",
        }
    )
    assert blank_raw_first.publisher_place == "London"
    assert blank_raw_first.report_number == "42"

    ctr_and_container_fallback = mapping_to_source_card(
        {
            "source_id": "AL3",
            "container": "<b></b>",
            "journal": "Nature",
            "ctr_section": "<b></b>",
            "ctrSection": "G1.9",
            "original_language": "N/A",
            "originalLanguage": "French",
            "reprint_note": "<i></i>",
            "reprintNote": "Reprint 1999",
        }
    )
    assert ctr_and_container_fallback.container_title == "Nature"
    assert ctr_and_container_fallback.ctr_section == "G1.9"
    assert ctr_and_container_fallback.original_language == "French"
    assert ctr_and_container_fallback.reprint_note == "Reprint 1999"


def test_extra_cap_counts_accepted_raw_entries_on_key_collapse() -> None:
    collapsing_extra: dict[str, str] = {
        f"a{chr(0x7F + idx)}": str(idx) for idx in range(MAX_EXTRA_KEYS)
    }
    collapsing_extra["late"] = "kept"
    extra_card = mapping_to_source_card({"source_id": "EX1", "extra": collapsing_extra})
    assert dict(extra_card.extra) == {"a": str(MAX_EXTRA_KEYS - 1)}
    assert "late" not in extra_card.extra
