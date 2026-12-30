"""Tests for the APA 7th Edition Lean 4 wire bridge."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from typing import Any

import pytest

from camp_cite.model import (
    CitationCluster,
    CitationItem,
    Contributor,
    FieldProvenance,
    Locator,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
)
from camp_cite.styles.apa7 import Apa7Plugin
from camp_cite.styles.apa7._lean_bridge import (
    check_missing_fields_apa_lean,
    render_cluster_apa_lean,
)
from camp_cite.styles.apa7._lean_decode import (
    apa_lean_diagnostics_to_missing_fields,
    decode_apa_lean_plan,
    extract_apa_year_and_suffix,
)
from camp_cite.styles.apa7._lean_fields import (
    encode_apa_contributor,
    encode_apa_date_status,
    encode_apa_locator,
    encode_apa_partial_date,
    normalize_apa_doi_for_lean,
    normalize_apa_url_for_lean,
)
from camp_cite.styles.apa7._lean_records import encode_apa_record_for_lean
from camp_cite.styles.apa7._lean_sections import resolve_apa_section
from camp_cite.styles.apa7._lean_wire import encode_apa_document_for_lean
from camp_cite.styles.harvard_ctr._lean_locator import LeanKernelUnavailableError


def _cli_supports_apa7() -> bool:
    cli_path = os.environ.get("CAMP_CITE_CLI_PATH", "").strip()
    if not cli_path:
        return False
    try:
        completed = subprocess.run(
            [cli_path],
            input=(
                b'{"schemaVersion":1,"style":"apa7","records":['
                b'{"id":"p","section":"10.2","secondaryOnly":true}'
                b'],"clusters":[]}'
            ),
            capture_output=True,
            shell=False,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if completed.returncode != 0:
        return False
    try:
        reply = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(reply, dict) and "verdict" in reply and "error" not in reply


_HAS_CLI = _cli_supports_apa7()


def _requires_cli() -> pytest.MarkDecorator:
    return pytest.mark.skipif(not _HAS_CLI, reason="APA 7th-capable camp-cite-cli is not set")


def test_apa7_plugin_rejects_backend_switch() -> None:
    plugin = Apa7Plugin()
    assert plugin.metadata.style_id == "apa7"
    with pytest.raises(TypeError):
        Apa7Plugin(backend="python")  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("card", "expected"),
    [
        (SourceCard("j", SourceType.JOURNAL_ARTICLE), "10.1"),
        (SourceCard("m", SourceType.NEWS_ARTICLE, raw_source_type="magazine"), "10.1_magazine"),
        (SourceCard("n", SourceType.NEWS_ARTICLE), "10.1_newspaper"),
        (SourceCard("bl", SourceType.WEBPAGE, raw_source_type="post-weblog"), "10.1_blog"),
        (SourceCard("bk", SourceType.BOOK), "10.2"),
        (SourceCard("rw", SourceType.BOOK, raw_source_type="encyclopedia"), "10.2_reference_work"),
        (
            SourceCard("re", SourceType.BOOK_CHAPTER, genre="dictionary entry"),
            "10.2_reference_work",
        ),
        (SourceCard("ch", SourceType.BOOK_CHAPTER), "10.3"),
        (SourceCard("rp", SourceType.REPORT), "10.4"),
        (SourceCard("st", SourceType.STANDARD), "10.4_standard"),
        (SourceCard("pr", SourceType.REPORT, genre="Press release"), "10.4_press_release"),
        (
            SourceCard("cp", SourceType.CONFERENCE_PAPER, container_title="Proc. ACM"),
            "10.5_proceedings",
        ),
        (SourceCard("ps", SourceType.CONFERENCE_PAPER), "10.5_presentation"),
        (SourceCard("tp", SourceType.THESIS, archive="ProQuest"), "10.6_published"),
        (
            SourceCard("tu", SourceType.THESIS, institution="State University"),
            "10.6_unpublished",
        ),
        (
            SourceCard("rv", SourceType.JOURNAL_ARTICLE, extra={"reviewed_title": "Old Book"}),
            "10.7",
        ),
        (SourceCard("pp", SourceType.PREPRINT), "10.8_preprint"),
        (SourceCard("ms", SourceType.PREPRINT, raw_source_type="manuscript"), "10.8_manuscript"),
        (SourceCard("ds", SourceType.DATASET), "10.9"),
        (SourceCard("sw", SourceType.SOFTWARE), "10.10_software"),
        (SourceCard("ap", SourceType.SOFTWARE, raw_source_type="mobile_app"), "10.10_app"),
        (SourceCard("ac", SourceType.SOFTWARE, genre="Generative AI chat"), "10.10_ai_chat"),
        (SourceCard("at", SourceType.SOFTWARE, genre="Large language model"), "10.10_ai_tool"),
        (SourceCard("fl", SourceType.AUDIOVISUAL, raw_source_type="film"), "10.12_film"),
        (
            SourceCard(
                "tv",
                SourceType.AUDIOVISUAL,
                container_title="Ocean Show",
                part_label="Season 1, Episode 2",
            ),
            "10.12_tv_episode",
        ),
        (SourceCard("pd", SourceType.AUDIOVISUAL, raw_source_type="podcast"), "10.13_podcast"),
        (
            SourceCard(
                "pe",
                SourceType.AUDIOVISUAL,
                raw_source_type="podcast",
                container_title="Daily Tide",
                part_label="Episode 4",
            ),
            "10.13_podcast_episode",
        ),
        (SourceCard("vd", SourceType.AUDIOVISUAL, raw_source_type="video"), "10.14_video"),
        (SourceCard("sm", SourceType.SOCIAL_MEDIA), "10.15"),
        (SourceCard("wp", SourceType.WEBPAGE), "10.16"),
        (SourceCard("ot", SourceType.OTHER), "other"),
        (SourceCard("cs", SourceType.CASE_LAW), "11.4"),
        (SourceCard("lg", SourceType.LEGISLATION), "11.5"),
        (SourceCard("u1", SourceType.OTHER, extra={"apa_section": "10.11_test"}), "10.11_test"),
        (SourceCard("u2", SourceType.LEGISLATION, extra={"apa_section": "11.6"}), "11.6"),
        (SourceCard("u3", SourceType.LEGISLATION, extra={"apa_section": "11.7"}), "11.7"),
        (SourceCard("u4", SourceType.LEGISLATION, extra={"apa_section": "11.8"}), "11.8"),
    ],
)
def test_resolve_apa_section_all_types_and_explicit_override(
    card: SourceCard, expected: str
) -> None:
    assert resolve_apa_section(card) == expected


def test_doi_and_url_canonicalization_and_malformed_warnings() -> None:
    assert (
        normalize_apa_doi_for_lean("doi: 10.5555/Example.A1.")
        == "https://doi.org/10.5555/Example.A1"
    )
    assert normalize_apa_doi_for_lean("10.5555/bare.2024.") == "https://doi.org/10.5555/bare.2024"
    assert (
        normalize_apa_doi_for_lean("http://dx.doi.org/10.5555/dx.2024.")
        == "https://doi.org/10.5555/dx.2024"
    )
    assert (
        normalize_apa_doi_for_lean("https://doi.org:443/10.5555/port.2024.")
        == "https://doi.org/10.5555/port.2024"
    )
    assert (
        normalize_apa_doi_for_lean("https://www.doi.org/10.1038/x") == "https://doi.org/10.1038/x"
    )
    assert normalize_apa_doi_for_lean("http://doi.org:80/10.1038/x") == "https://doi.org/10.1038/x"
    assert normalize_apa_doi_for_lean("not-a-doi") is None
    assert normalize_apa_doi_for_lean("https://example.org/not-a-doi") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/a<b>c") is None
    assert normalize_apa_doi_for_lean("10.1000/a<b>c") is None
    assert normalize_apa_doi_for_lean('10.1000/a"b') is None
    assert normalize_apa_doi_for_lean("10.1000/a{b}") is None
    assert normalize_apa_doi_for_lean("10.1000/a\\b") is None
    assert normalize_apa_doi_for_lean("https://doi.org/not-a-doi") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.12/bad") is None
    assert normalize_apa_doi_for_lean("doi:10.1000/foo?bar=1") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/foo\nb") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/foo\u202eb") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/foo\x1b") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/foo\x9b") is None
    assert normalize_apa_doi_for_lean("https://doi.org/10.1000/foo..") is None
    assert normalize_apa_url_for_lean("https://example.org/path.") == "https://example.org/path"
    assert normalize_apa_url_for_lean("https://user:pass@example.org") is None
    assert normalize_apa_url_for_lean("https://-bad.example.org/path") is None
    assert normalize_apa_url_for_lean("https://example.org:99999/path") is None
    assert normalize_apa_url_for_lean("https://example.org/q?a=1<2>3") is None
    assert normalize_apa_url_for_lean("https://example.org/a\nb") is None
    assert normalize_apa_url_for_lean("https://example.org/a\u202eb") is None
    assert normalize_apa_url_for_lean("https://example.org/a\x1b") is None
    assert normalize_apa_url_for_lean("https://example.org/a\x9b") is None
    assert normalize_apa_url_for_lean("https://example.org/..") is None
    assert normalize_apa_url_for_lean("https://example.org/.") is None
    assert normalize_apa_url_for_lean("not-a-url") is None

    diags = []
    rec = encode_apa_record_for_lean(
        SourceCard(
            "bad_links",
            SourceType.JOURNAL_ARTICLE,
            title="Test",
            container_title="Journal",
            doi="https://example.org/not-doi",
            url="ftp://example.org/file",
        ),
        diags,
    )
    assert "doi" not in rec
    assert "url" not in rec
    assert {d.code for d in diags} == {"INVALID_DOI", "INVALID_URL"}


def test_contributor_encoding_particles_parent_org_static_mononym_and_av_roles() -> None:
    lit_org = encode_apa_contributor(Contributor(literal="Pearson"))
    assert lit_org == {"kind": "organisation", "name": "Pearson"}

    ndp = encode_apa_contributor(
        Contributor(family="Berg", given="Ann", non_dropping_particle="van der")
    )
    assert ndp == {
        "kind": "person",
        "surname": "van der Berg",
        "initials": "A.",
        "role": "author",
    }

    dp = encode_apa_contributor(
        Contributor(family="Gaulle", given="Charles", dropping_particle="de")
    )
    assert dp == {
        "kind": "person",
        "surname": "Gaulle",
        "initials": "C.",
        "particle": "de",
        "role": "author",
    }

    org = encode_apa_contributor(
        Contributor(
            literal="Centers for Disease Control and Prevention",
            is_organisation=True,
            organisation_abbreviation="CDC",
            parent_organisation="U.S. Department of Health and Human Services",
        )
    )
    assert org == {
        "kind": "organisation",
        "name": "Centers for Disease Control and Prevention",
        "shortName": "CDC",
        "parentName": "U.S. Department of Health and Human Services",
    }

    static = encode_apa_contributor(
        Contributor(family="Zhang Wei", literal="Zhang Wei", static_ordering=True)
    )
    assert static == {
        "kind": "person",
        "surname": "Zhang Wei",
        "initials": "",
        "role": "author",
        "isStaticOrder": True,
    }

    mono = encode_apa_contributor(Contributor(family="Plato", is_mononym=True))
    assert mono == {
        "kind": "person",
        "surname": "Plato",
        "initials": "",
        "role": "author",
        "isMononym": True,
    }

    director = encode_apa_contributor(
        Contributor(family="Nolan", given="C.", role="executive_producer")
    )
    assert director is not None
    assert director["role"] == {"custom": "executive_producer"}


def test_date_encoding_ranges_seasons_conference_fallback_and_bce_warning() -> None:
    assert encode_apa_partial_date(PartialDate(raw="731")) == {"year": 731}
    assert encode_apa_partial_date(PartialDate(raw="May 14, 2024")) == {
        "year": 2024,
        "month": 5,
        "day": 14,
    }
    assert encode_apa_partial_date(PartialDate(raw="14 May 2024")) == {
        "year": 2024,
        "month": 5,
        "day": 14,
    }
    assert encode_apa_partial_date(PartialDate(raw="June 2023")) == {
        "year": 2023,
        "month": 6,
    }
    assert encode_apa_partial_date(PartialDate(raw="Spring 2022")) == {
        "year": 2022,
        "season": "Spring",
    }
    assert encode_apa_partial_date(PartialDate(raw="2020-2023", circa=True)) == {
        "year": 2020,
        "endYear": 2023,
        "circa": True,
    }
    assert encode_apa_partial_date(
        PartialDate(year=2024, month=6, day=30, end_year=2024, end_month=7, end_day=2)
    ) == {
        "year": 2024,
        "month": 6,
        "day": 30,
        "endYear": 2024,
        "endMonth": 7,
        "endDay": 2,
    }
    conf = SourceCard(
        "conf",
        SourceType.CONFERENCE_PAPER,
        conference_date=PartialDate(year=2024, month=7, day=14, end_day=18),
    )
    assert encode_apa_date_status(conf) == {
        "status": "published",
        "date": {"year": 2024, "month": 7, "day": 14, "endDay": 18},
    }
    diags = []
    encode_apa_record_for_lean(
        SourceCard(
            "bce",
            SourceType.BOOK,
            title="Ancient text",
            published_date=PartialDate(year=None, raw="350 BCE"),
        ),
        diags,
    )
    assert any(d.code == "UNSUPPORTED_BCE_DATE" for d in diags)


def test_record_encoding_emits_is_ongoing_only_for_open_ranges() -> None:
    from camp_cite.coerce import parse_partial_date

    ongoing_rec = encode_apa_record_for_lean(
        SourceCard(
            "pod_ongoing",
            SourceType.AUDIOVISUAL,
            title="Weekly science",
            published_date=parse_partial_date("2015-present", ""),
        ),
        [],
    )
    assert ongoing_rec["isOngoing"] is True

    closed_rec = encode_apa_record_for_lean(
        SourceCard(
            "pod_closed",
            SourceType.AUDIOVISUAL,
            title="Finished series",
            published_date=parse_partial_date("2020-2024", ""),
        ),
        [],
    )
    assert "isOngoing" not in closed_rec

    single_rec = encode_apa_record_for_lean(
        SourceCard(
            "pod_single",
            SourceType.AUDIOVISUAL,
            title="Single film",
            published_date=PartialDate(year=2020),
        ),
        [],
    )
    assert "isOngoing" not in single_rec


def test_locator_encoding_expands_pages_and_maps_apa_custom_labels() -> None:
    assert encode_apa_locator(Locator("page_range", "123", "45")) == {
        "kind": "numericRange",
        "start": 123,
        "finish": 145,
    }
    assert encode_apa_locator(Locator("page_range", "123-45")) == {
        "kind": "numericRange",
        "start": 123,
        "finish": 145,
    }
    assert encode_apa_locator(Locator("chapter", "2")) == {"kind": "custom", "text": "Chapter 2"}
    assert encode_apa_locator(Locator("chapter", "2", "3")) == {
        "kind": "custom",
        "text": "Chapters 2\u20133",
    }
    assert encode_apa_locator(Locator("section", "4")) == {"kind": "custom", "text": "Section 4"}
    assert encode_apa_locator(Locator("table", "1")) == {"kind": "custom", "text": "Table 1"}
    assert encode_apa_locator(Locator("figure", "2", "4")) == {
        "kind": "custom",
        "text": "Figures 2\u20134",
    }
    assert encode_apa_locator(Locator("line", "10")) == {"kind": "custom", "text": "line 10"}
    assert encode_apa_locator(Locator("line", "10", "12")) == {
        "kind": "custom",
        "text": "lines 10\u201312",
    }
    assert encode_apa_locator(Locator("statute_section", "42")) == {
        "kind": "statute",
        "pinpoint": "\u00a7 42",
    }
    assert encode_apa_locator(Locator("statute_section", "42", "44")) == {
        "kind": "statute",
        "pinpoint": "\u00a7\u00a7 42\u201344",
    }
    assert encode_apa_locator(Locator("statute_section", "s. 12(1)", raw="s. 12(1)")) == {
        "kind": "statute",
        "pinpoint": "s. 12(1)",
    }
    assert encode_apa_locator(Locator("statute_section", "s. 12", "15", raw="")) == {
        "kind": "statute",
        "pinpoint": "s. 12\u201315",
    }
    assert encode_apa_locator(Locator("statute_section", "ss. 13", "15", raw="")) == {
        "kind": "statute",
        "pinpoint": "ss. 13\u201315",
    }
    assert encode_apa_locator(Locator("statute_section", "s. 12-15", "15", raw="")) == {
        "kind": "statute",
        "pinpoint": "s. 12\u201315",
    }
    assert encode_apa_locator(Locator("statute_section", "s. 12", "15", raw="s. 12")) == {
        "kind": "statute",
        "pinpoint": "s. 12\u201315",
    }
    assert encode_apa_locator(Locator("timestamp", "1:23", "1:45")) == {
        "kind": "timestamp",
        "value": "1:23\u20131:45",
    }
    assert encode_apa_locator(Locator("paragraph", "4")) == {"kind": "para", "start": 4}
    assert encode_apa_locator(Locator("page", "iv")) == {"kind": "roman", "value": "iv"}
    huge = encode_apa_locator(Locator("page", "9" * 4500))
    assert huge == {"kind": "custom", "text": f"p. {'9' * 4500}"}


def test_record_encoding_metadata_casing_et_al_and_no_silent_drops() -> None:
    diags = []
    rec = encode_apa_record_for_lean(
        SourceCard(
            "bk1",
            SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            has_et_al=True,
            published_date=PartialDate(year=2024),
            title="Coastal Models",
            subtitle="A Review",
            collection_title="Marine Series",
            medium="Print",
            descriptors=("Revised",),
            retracted=True,
            retraction_doi="10.5555/retract.1",
            reprint_note="Reprinted 2025",
            field_provenance={"title": FieldProvenance.PARSED_REFERENCE},
            extra={"collection_number": "12", "original_publisher": "Old Press"},
        ),
        diags,
    )
    assert rec["titlePreserveCase"] is True
    assert {"kind": "punct", "text": ":"} in rec["title"]
    assert rec["collectionTitle"] == "Marine Series 12"
    assert rec["descriptors"] == ["Revised", "Print"]
    assert rec["hasEtAl"] is True
    webinar_rec = encode_apa_record_for_lean(
        SourceCard("web1", SourceType.AUDIOVISUAL, raw_source_type="webinar", title="Briefing"),
        [],
    )
    assert webinar_rec["genre"] == "Webinar"
    assert "descriptors" not in webinar_rec
    poster_rec = encode_apa_record_for_lean(
        SourceCard("pos1", SourceType.CONFERENCE_PAPER, raw_source_type="poster", title="Map"),
        [],
    )
    assert poster_rec["genre"] == "Poster presentation"
    orig_rec = encode_apa_record_for_lean(
        SourceCard("orig1", SourceType.BOOK, title="Dreams", original_title="Die Traumdeutung"),
        [],
    )
    assert orig_rec["originalTitle"] == [
        {"kind": "properNoun", "text": "Die"},
        {"kind": "properNoun", "text": "Traumdeutung"},
    ]
    codes = {d.code for d in diags}
    assert "PARTIAL_AUTHOR_LIST_ET_AL" not in codes
    assert "RETRACTED_WORK" in codes
    assert "UNSUPPORTED_REPRINT_NOTE" in codes
    assert "UNSUPPORTED_ORIGINAL_PUBLISHER" in codes


def test_document_encoding_secondary_suppress_author_suffix_and_huge_year() -> None:
    host = SourceCard(
        "host",
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Host Book",
        publisher="Press",
    )
    cl = CitationCluster(
        "c1",
        "parenthetical",
        (
            CitationItem(
                "host",
                suffix="emphasis added",
                locator=Locator("page", "12"),
                secondary_of=SecondaryRef(author="Rabbitt", year="9" * 4500),
            ),
        ),
        0,
        suppress_author=True,
    )
    encoded = encode_apa_document_for_lean((host,), (cl,))
    assert encoded.document["schemaVersion"] == 1
    assert encoded.document["style"] == "apa7"
    sec_rec = next(r for r in encoded.document["records"] if r["id"].startswith("__sec_"))
    assert "inTextOnly" not in sec_rec
    assert sec_rec["secondaryOnly"] is True
    assert sec_rec["date"] == {"status": "no_date"}
    wire_item = encoded.document["clusters"][0]["items"][0]
    assert wire_item["suppressAuthor"] is True
    assert wire_item["suffixText"] == ", emphasis added"
    assert wire_item["secondaryOf"] == "host"
    assert not any(r.get("inTextOnly") for r in encoded.document["records"] if r["id"] == "host")

    pcomm_card = SourceCard(
        "pcomm",
        SourceType.OTHER,
        authors=(Contributor(family="Robbins", given="E."),),
        published_date=PartialDate(year=2024, month=1, day=4),
        in_text_only=True,
    )
    pcomm_enc = encode_apa_document_for_lean((pcomm_card,), ())
    pcomm_rec = pcomm_enc.document["records"][0]
    assert pcomm_rec["inTextOnly"] is True
    assert "secondaryOnly" not in pcomm_rec
    assert pcomm_enc.document["clusters"] == []

    cf_card = SourceCard(
        "cf1",
        SourceType.BOOK,
        authors=(
            Contributor(family="Smith\u00ad\u180e\u2028\u2029\ufff9\ufffa\ufffb", given="A."),
        ),
        title="Clean\u180eTitle",
    )
    cf_enc = encode_apa_document_for_lean((cf_card,), ())
    assert cf_enc.document["records"][0]["creators"][0]["surname"] == "Smith"
    assert cf_enc.document["records"][0]["title"] == [{"kind": "properNoun", "text": "CleanTitle"}]


def test_decode_year_suffix_diagnostics_refused_and_wire_error() -> None:
    assert extract_apa_year_and_suffix("Smith, A. (n.d.-a). Title.") == ("n.d.-a", "a")
    assert extract_apa_year_and_suffix("Smith, A. (in press-b). Title.") == ("in press-b", "b")
    assert extract_apa_year_and_suffix("Smith, A. (forthcoming-a). Title.") == (
        "forthcoming-a",
        "a",
    )
    assert extract_apa_year_and_suffix("Smith, A. (2024a). Title.") == ("2024a", "a")
    assert extract_apa_year_and_suffix("Smith, A. (2024, May 14). Title.") == (
        "2024, May 14",
        "",
    )
    assert extract_apa_year_and_suffix(
        "Avery, M. (2023). Book. (Original work published 1920)"
    ) == (
        "2023",
        "",
    )

    card = SourceCard("u1", SourceType.OTHER, title="Synthetic", extra={"apa_section": "11.6"})
    encoded = encode_apa_document_for_lean((card,), ())
    plan = decode_apa_lean_plan(
        {
            "verdict": "refused",
            "renderedClusters": [],
            "bibliography": [],
            "diagnostics": [
                {
                    "code": "UNSUPPORTED_SECTION",
                    "severity": "error",
                    "recordId": "u1",
                    "message": "Unsupported section 11.6",
                }
            ],
        },
        encoded,
        {"u1": card},
    )
    assert plan.extra["lean_verdict"] == "refused"
    missing, notes = apa_lean_diagnostics_to_missing_fields(card, plan.extra["lean_diagnostics"])
    assert "apa_section" in missing
    assert any("11.6" in n for n in notes)

    with pytest.raises(LeanKernelUnavailableError) as exc_info:
        decode_apa_lean_plan(
            {"error": "INVALID_URL", "message": "Trailing dot"},
            encoded,
            {"u1": card},
        )
    assert exc_info.value.code == "wire_error"


def test_ondemand_render_sends_apa7_style_and_uses_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def _fake_cli(req: Mapping[str, Any], **_kw: Any) -> dict[str, Any]:
        calls.append(json.loads(json.dumps(req)))
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": "__ondemand_cluster",
                    "runs": [{"style": "plain", "text": "(Patel, 2024, p. 5)"}],
                    "plain": "(Patel, 2024, p. 5)",
                }
            ],
            "bibliography": [],
            "diagnostics": [],
        }

    monkeypatch.setattr(
        "camp_cite.styles.apa7._lean_bridge.run_camp_cite_cli_json",
        _fake_cli,
    )
    card = SourceCard(
        "p1",
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Guide",
        publisher="Press",
    )
    encoded = encode_apa_document_for_lean((card,), ())
    plan = decode_apa_lean_plan(
        {"verdict": "ready", "renderedClusters": [], "bibliography": [], "diagnostics": []},
        encoded,
        {"p1": card},
    )
    cl = CitationCluster("new", "parenthetical", (CitationItem("p1", Locator("page", "5")),))
    first = render_cluster_apa_lean(cl, plan)
    second = render_cluster_apa_lean(cl, plan)
    assert first.inline_text == "(Patel, 2024, p. 5)"
    assert second.inline_text == "(Patel, 2024, p. 5)"
    assert len(calls) == 1
    assert calls[0]["style"] == "apa7"


def test_missing_binary_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAMP_CITE_CLI_PATH", "/nonexistent/camp-cite-cli")
    monkeypatch.delenv("CAMP_CITE_ALLOW_UNPINNED_CLI", raising=False)
    plugin = Apa7Plugin()
    card = SourceCard(
        "j1",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Test",
        container_title="Marine Review",
    )
    with pytest.raises(LeanKernelUnavailableError):
        plugin.plan_document((card,), ())


@_requires_cli()
def test_real_cli_parity_core_vectors_refusal_subset_and_missing_fields() -> None:
    lean_plugin = Apa7Plugin()
    cards = (
        SourceCard(
            "j1",
            SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Patel", given="R. K."), Contributor("Chen", "L.")),
            published_date=PartialDate(year=2024),
            title="Coastal Models",
            subtitle="A Review",
            container_title="Journal of Marine Science",
            volume="14",
            issue="2",
            pages="45-62",
            doi="doi:10.5555/example.jms.2024.45.",
        ),
        SourceCard(
            "b1",
            SourceType.BOOK,
            authors=(Contributor(family="Avery", given="M."),),
            editors=(Contributor(family="Nolan", given="E."),),
            translators=(Contributor(family="Silva", given="T."),),
            published_date=PartialDate(year=2023),
            original_date=PartialDate(year=1920),
            title="Foundations of Acoustics",
            edition="2",
            volume="2",
            publisher="Northbridge Press",
            publisher_place="London",
            url="https://example.org/books/acoustics.",
            accessed_date=PartialDate(year=2025, month=5, day=14),
            is_dynamic_web=False,
        ),
        SourceCard(
            "org1",
            SourceType.REPORT,
            authors=(
                Contributor(
                    literal="World Health Organization",
                    is_organisation=True,
                    organisation_abbreviation="WHO",
                ),
            ),
            published_date=PartialDate(year=2024),
            title="Global guidance",
            publisher="World Health Organization",
        ),
        SourceCard(
            "pcomm",
            SourceType.OTHER,
            authors=(Contributor(family="Robbins", given="E."),),
            published_date=PartialDate(year=2024, month=1, day=4),
            in_text_only=True,
        ),
    )
    clusters = (
        CitationCluster("c1", "parenthetical", (CitationItem("j1", Locator("page", "48")),), 0),
        CitationCluster("c2", "narrative", (CitationItem("j1"),), 1),
        CitationCluster("c3", "parenthetical", (CitationItem("b1"),), 2),
        CitationCluster("c4", "parenthetical", (CitationItem("org1"),), 3),
        CitationCluster("c5", "parenthetical", (CitationItem("org1"),), 4),
        CitationCluster(
            "c6",
            "parenthetical",
            (
                CitationItem(
                    "j1", Locator("page", "51"), secondary_of=SecondaryRef("Miller", "1995")
                ),
            ),
            5,
        ),
    )
    lean_plan = lean_plugin.plan_document(cards, clusters)
    assert lean_plan.extra["lean_verdict"] == "ready"
    expected_inlines = {
        "c1": "(Patel & Chen, 2024, p. 48)",
        "c2": "Patel and Chen (2024)",
        "c3": "(Avery, 1920/2023)",
        "c4": "(World Health Organization [WHO], 2024)",
        "c5": "(WHO, 2024)",
    }
    for cl in clusters[:5]:
        assert (
            lean_plugin.render_cluster(cl, lean_plan).inline_text
            == expected_inlines[cl.occurrence_id]
        )
    assert (
        lean_plugin.render_cluster(clusters[5], lean_plan).inline_text
        == "(Miller, 1995, as cited in Patel & Chen, 2024, p. 51)"
    )
    expected_bib = {
        "b1": (
            "Avery, M. (2023). Foundations of acoustics "
            "(E. Nolan, Ed.; T. Silva, Trans.; 2nd ed., Vol. 2). "
            "Northbridge Press. https://example.org/books/acoustics "
            "(Original work published 1920)"
        ),
        "j1": (
            "Patel, R. K., & Chen, L. (2024). Coastal models: A review. "
            "Journal of Marine Science, 14(2), 45\u201362. "
            "https://doi.org/10.5555/example.jms.2024.45"
        ),
        "org1": "World Health Organization. (2024). Global guidance.",
    }
    lean_bib = {e.source_id: e.text for e in lean_plugin.render_bibliography(lean_plan)}
    assert lean_bib == expected_bib

    subset = lean_plugin.plan_subset(lean_plan, ("j1",))
    assert [e.source_id for e in lean_plugin.render_bibliography(subset)] == ["j1"]

    od = lean_plugin.render_cluster(
        CitationCluster("od", "parenthetical", (CitationItem("b1", Locator("chapter", "2")),), 6),
        lean_plan,
    )
    assert od.inline_text == "(Avery, 1920/2023, Chapter 2)"

    pcomm_plan = lean_plugin.plan_document(
        (cards[3],), (CitationCluster("pc", "parenthetical", (CitationItem("pcomm"),)),)
    )
    assert (
        lean_plugin.render_cluster(
            CitationCluster("pc", "parenthetical", (CitationItem("pcomm"),)), pcomm_plan
        ).inline_text
        == "(E. Robbins, personal communication, January 4, 2024)"
    )

    section_11_6_plan = lean_plugin.plan_document(
        (SourceCard("u1", SourceType.OTHER, title="Synthetic", extra={"apa_section": "11.6"}),),
        (),
    )
    assert section_11_6_plan.extra["lean_verdict"] == "ready"

    with pytest.raises(LeanKernelUnavailableError, match="INVALID_VALUE"):
        lean_plugin.plan_document(
            (
                SourceCard(
                    "u2", SourceType.OTHER, title="Synthetic", extra={"apa_section": "99.99"}
                ),
            ),
            (),
        )

    with pytest.raises(ValueError, match="Case law requires"):
        check_missing_fields_apa_lean(SourceCard("bad_case", SourceType.CASE_LAW))
    missing, notes = check_missing_fields_apa_lean(
        SourceCard("bad_journal", SourceType.JOURNAL_ARTICLE)
    )
    assert "title" in missing
    assert "journal" in missing
    assert "volume" in missing
    assert any("Missing volume/pages or DOI" in n for n in notes)
    assert notes

    retracted_missing, retracted_notes = check_missing_fields_apa_lean(
        SourceCard(
            "ret_j",
            SourceType.JOURNAL_ARTICLE,
            title="Withdrawn study",
            container_title="Journal of Tests",
            volume="1",
            published_date=PartialDate(year=2024),
            retracted=True,
            retraction_doi="10.5555/retract.2024",
        )
    )
    assert "volume" not in retracted_missing
    assert any(
        "flagged as retracted (notice DOI: 10.5555/retract.2024)" in n for n in retracted_notes
    )

    in_press_missing, _ = check_missing_fields_apa_lean(
        SourceCard(
            "ip_j",
            SourceType.JOURNAL_ARTICLE,
            title="Forthcoming study",
            container_title="Journal of Tests",
            published_date=PartialDate(status="in_press"),
        )
    )
    assert "volume" not in in_press_missing

    who20 = SourceCard(
        "who20",
        SourceType.REPORT,
        authors=(Contributor(literal="World Health Organization", is_organisation=True),),
        published_date=PartialDate(year=2020),
        title="Global report",
    )
    jones22 = SourceCard(
        "jones22",
        SourceType.BOOK,
        authors=(Contributor(family="Jones", given="Bob"),),
        published_date=PartialDate(year=2022),
        title="Review book",
    )
    sec_mix = CitationCluster(
        "sec_mix",
        "parenthetical",
        (
            CitationItem(
                "jones22",
                secondary_of=SecondaryRef(author="World Health Organization", year="2020"),
            ),
            CitationItem("who20"),
        ),
    )
    mix_plan = lean_plugin.plan_document((who20, jones22), (sec_mix,))
    assert (
        lean_plugin.render_cluster(sec_mix, mix_plan).inline_text
        == "(World Health Organization, 2020, as cited in Jones, 2022; World Health Organization, 2020)"
    )
    mix_bib = {e.source_id: e.text for e in lean_plugin.render_bibliography(mix_plan)}
    assert mix_bib["who20"] == "World Health Organization. (2020). Global report."
    assert set(mix_bib) == {"who20", "jones22"}


def test_apa_probe_ids_sanitized_and_collisions_suffixed() -> None:
    dirty_sid = "s\u202e1\x00\n"
    card = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Guide",
        publisher="Press",
    )
    colliding = (
        CitationCluster("__probe_p_s1", "parenthetical", (CitationItem(dirty_sid),), 0),
        CitationCluster("__probe_p_s1__1", "narrative", (CitationItem(dirty_sid),), 1),
    )
    encoded = encode_apa_document_for_lean((card,), colliding)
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

    plain_encoded = encode_apa_document_for_lean((card,), ())
    assert list(plain_encoded.probe_cluster_map) == ["__probe_p_s1", "__probe_n_s1"]
    for pid in plain_encoded.probe_cluster_map:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in pid
    with pytest.raises(ValueError, match="collide after sanitization"):
        encode_apa_document_for_lean((card, SourceCard("s1", SourceType.BOOK, title="Dup")))


def test_live_apa_dirty_source_id_preserves_bibliography_and_subset() -> None:
    from camp_cite.styles.harvard_ctr._lean_locator import locate_camp_cite_cli

    try:
        locate_camp_cite_cli()
    except LeanKernelUnavailableError:
        pytest.skip("Verified camp-cite-cli is not configured")

    plugin = Apa7Plugin()
    dirty_sid = "s\u202e1\x00\n"
    card = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Guide",
        publisher="Press",
    )
    cluster = CitationCluster("c1", "parenthetical", (CitationItem(dirty_sid),), 0)
    plan = plugin.plan_document((card,), (cluster,))
    bib = plugin.render_bibliography(plan)
    assert [entry.source_id for entry in bib] == [dirty_sid]
    assert bib[0].text == "Patel, R. (2024). Guide. Press."
    assert plan.bibliography_order == (dirty_sid,)
    assert plugin.render_cluster(cluster, plan).inline_text == "(Patel, 2024)"
    subset = plugin.plan_subset(plan, (dirty_sid,))
    assert [entry.source_id for entry in plugin.render_bibliography(subset)] == [dirty_sid]


def test_apa_dirty_source_id_sanitized_in_diagnostics_notes_warnings_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import camp_cite

    dirty_sid = "s\u202e1\x00\n"
    card = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=-500, raw="500 BCE"),
        title="Guide",
        doi="not-a-doi",
        url="ftp://example.org/file",
        retracted=True,
        reprint_note="Reprinted 2025",
        recipient="Reader",
        extra={"original_publisher": "Old Press"},
    )
    sec_cl = CitationCluster(
        "sec",
        "parenthetical",
        (CitationItem(dirty_sid, secondary_of=SecondaryRef("Miller", "500 BCE")),),
    )
    encoded = encode_apa_document_for_lean((card,), (sec_cl,))
    assert encoded.diagnostics
    for diag in encoded.diagnostics:
        assert diag.source_id == "s1"
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in diag.source_id
            assert ch not in diag.message

    _missing, notes = apa_lean_diagnostics_to_missing_fields(
        card, encoded.diagnostics, was_bare_offline=True
    )
    assert notes
    for note in notes:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in note

    def fake_cli(req: Mapping[str, Any], **_kw: Any) -> dict[str, Any]:
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": "(Patel, n.d.)"}],
                    "plain": "(Patel, n.d.)",
                }
                for cl in req["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "s1",
                    "runs": [{"style": "plain", "text": "Patel, R. (n.d.). Guide."}],
                    "plain": "Patel, R. (n.d.). Guide.",
                }
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr("camp_cite.styles.apa7._lean_bridge.run_camp_cite_cli_json", fake_cli)
    gen = camp_cite.generate((card,), style_id="apa7")
    assert gen.warnings == ("s1: Retracted work flagged.",)
    plugin = Apa7Plugin()
    plan = plugin.plan_document((card,), ())
    with pytest.raises(ValueError, match=r"^missing1 is not in the list\.$"):
        plugin.render_cluster(
            CitationCluster("u", "parenthetical", (CitationItem("missing\u202e1\x00\n"),)), plan
        )
    with pytest.raises(ValueError, match=r"^missing1 is not in the list\.$"):
        plugin.plan_subset(plan, ("missing\u202e1\x00\n",))


def test_apa_ondemand_anchor_deduplicates_dirty_source_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dirty_sid = "s\u202e1\x00\n"
    card_a = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Alpha",
    )
    card_b = SourceCard(
        "s2",
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="R."),),
        published_date=PartialDate(year=2024),
        title="Beta",
    )
    requests_seen: list[dict[str, Any]] = []

    def fake_cli(req: Mapping[str, Any], **_kw: Any) -> dict[str, Any]:
        requests_seen.append(json.loads(json.dumps(req)))
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": "(Patel, 2024a)"}],
                    "plain": "(Patel, 2024a)",
                }
                for cl in req["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "s1",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024a). Alpha."}],
                    "plain": "Patel, R. (2024a). Alpha.",
                },
                {
                    "recordId": "s2",
                    "runs": [{"style": "plain", "text": "Patel, R. (2024b). Beta."}],
                    "plain": "Patel, R. (2024b). Beta.",
                },
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr("camp_cite.styles.apa7._lean_bridge.run_camp_cite_cli_json", fake_cli)
    plugin = Apa7Plugin()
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


def test_apa_retraction_doi_and_lean_diagnostics_sanitized() -> None:
    from camp_cite.model import CheckIssue
    from camp_cite.styles.apa7._lean_decode import (
        apa_lean_diagnostics_to_missing_fields,
        decode_apa_lean_plan,
    )
    from camp_cite.styles.harvard_ctr._lean_wire import EncodedWireDocument

    dirty = SourceCard(
        "s\x9b1\u034f",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Smith", given="A."),),
        published_date=PartialDate(year=2024),
        title="Study",
        container_title="Review",
        volume="1",
        pages="1-5",
        retracted=True,
        retraction_doi="10.5555/ret\x9b\u034f\U000e0100\u200b",
    )
    diags: list[CheckIssue] = []
    encode_apa_record_for_lean(dirty, diags)
    retracted_diag = next(d for d in diags if d.code == "RETRACTED_WORK")
    _, notes = apa_lean_diagnostics_to_missing_fields(dirty, ())
    for text in (retracted_diag.message, *notes):
        assert "10.5555/ret" in text
        for bad in ("\x9b", "\u034f", "\U000e0100", "\u200b"):
            assert bad not in text

    enc = EncodedWireDocument(
        document={"clusters": []},
        diagnostics=(),
        cited_ids=(),
        cluster_ids=(),
        probe_cluster_map={},
        secondary_counter=0,
        record_id_map={"s1": "s1"},
    )
    plan = decode_apa_lean_plan(
        {
            "verdict": "needs_input",
            "renderedClusters": [],
            "bibliography": [],
            "diagnostics": [
                {
                    "code": "APA\x9b_CODE\u200b",
                    "severity": "warning",
                    "message": "Apa\u034f msg\U000e0100",
                    "recordId": "s\x9b1",
                }
            ],
        },
        enc,
        {"s1": dirty},
    )
    diag = plan.extra["lean_diagnostics"][0]
    assert diag.code == "APA_CODE"
    assert diag.message == "Apa msg"
    assert diag.source_id == "s1"


@_requires_cli()
def test_real_cli_apa7_preserves_lowercase_after_abbreviations() -> None:
    plugin = Apa7Plugin()
    cases = (
        (
            "ecoli",
            "Antibiotic resistance in E. coli strains",
            "Antibiotic resistance in E. coli strains.",
        ),
        (
            "cf",
            "Models cf. earlier findings",
            "Models cf. earlier findings.",
        ),
        (
            "vs",
            "Acute vs. chronic pain outcomes",
            "Acute vs. chronic pain outcomes.",
        ),
        (
            "etal",
            "Replication of Smith et al. findings",
            "Replication of Smith et al. findings.",
        ),
    )
    cards = tuple(
        SourceCard(
            cid,
            SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="A."),),
            published_date=PartialDate(year=2024),
            title=title,
            container_title="Microbiology Today",
            volume="12",
            issue="1",
            pages="10-20",
        )
        for cid, title, _expected in cases
    )
    plan = plugin.plan_document(cards, ())
    bib = {entry.source_id: entry.text for entry in plugin.render_bibliography(plan)}
    for cid, _title, expected in cases:
        assert expected in bib[cid], f"{cid}: {bib[cid]}"


@_requires_cli()
def test_apa7_suppress_date_encoding_cache_isolation_and_live_rendering() -> None:
    from camp_cite.styles.harvard_ctr._lean_decode import cluster_signature

    card = SourceCard(
        "s1",
        SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Field methods",
        publisher="Example Press",
    )
    cl_dated = CitationCluster(
        "c_dated",
        "parenthetical",
        (CitationItem("s1", locator=Locator("page", "8")),),
        0,
        suppress_author=True,
    )
    cl_page_only = CitationCluster(
        "c_page",
        "parenthetical",
        (CitationItem("s1", locator=Locator("page", "8")),),
        1,
        suppress_author=True,
        suppress_date=True,
    )
    cl_author_page = CitationCluster(
        "c_auth_page",
        "parenthetical",
        (CitationItem("s1", locator=Locator("page", "8")),),
        2,
        suppress_date=True,
    )
    assert cluster_signature(cl_dated) != cluster_signature(cl_page_only)

    encoded = encode_apa_document_for_lean((card,), (cl_dated, cl_page_only, cl_author_page))
    by_cid = {cl["id"]: cl["items"][0] for cl in encoded.document["clusters"]}
    assert "suppressDate" not in by_cid["c_dated"]
    assert by_cid["c_page"]["suppressDate"] is True
    assert by_cid["c_page"]["suppressAuthor"] is True
    assert by_cid["c_auth_page"]["suppressDate"] is True
    assert "suppressAuthor" not in by_cid["c_auth_page"]

    plugin = Apa7Plugin()
    plan = plugin.plan_document((card,), (cl_dated, cl_page_only, cl_author_page))
    assert plugin.render_cluster(cl_dated, plan).inline_text == "(2022, p. 8)"
    assert plugin.render_cluster(cl_page_only, plan).inline_text == "(p. 8)"
    assert plugin.render_cluster(cl_author_page, plan).inline_text == "(Smith, p. 8)"


@_requires_cli()
def test_apa7_music_10_13_routing_and_live_rendering() -> None:
    routing_cases = (
        (SourceCard("r1", SourceType.AUDIOVISUAL, raw_source_type="album"), "10.13_music"),
        (SourceCard("r2", SourceType.AUDIOVISUAL, raw_source_type="song"), "10.13_music"),
        (
            SourceCard(
                "r3",
                SourceType.AUDIOVISUAL,
                raw_source_type="track",
                container_title="Nocturnes for Strings",
            ),
            "10.13_music",
        ),
        (
            SourceCard("r4", SourceType.AUDIOVISUAL, raw_source_type="sound_recording"),
            "10.13_music",
        ),
        (SourceCard("r5", SourceType.AUDIOVISUAL, genre="Music recording"), "10.13_music"),
        (SourceCard("r6", SourceType.OTHER, raw_source_type="music"), "10.13_music"),
        (SourceCard("r7", SourceType.OTHER, genre="Song"), "10.13_music"),
        (SourceCard("r8", SourceType.OTHER, genre="Album"), "10.13_music"),
        (
            SourceCard(
                "neg1", SourceType.AUDIOVISUAL, raw_source_type="podcast", genre="Music podcast"
            ),
            "10.13_podcast",
        ),
        (
            SourceCard("neg2", SourceType.AUDIOVISUAL, genre="Audio podcast about songs"),
            "10.13_podcast",
        ),
        (
            SourceCard(
                "neg3",
                SourceType.AUDIOVISUAL,
                raw_source_type="podcast",
                genre="Song breakdown podcast",
                container_title="Daily Notes",
                part_label="Episode 2",
            ),
            "10.13_podcast_episode",
        ),
        (SourceCard("neg4", SourceType.AUDIOVISUAL, genre="Music video"), "10.14_video"),
        (SourceCard("neg5", SourceType.AUDIOVISUAL, genre="Musical film"), "10.12_film"),
    )
    for card, expected in routing_cases:
        assert resolve_apa_section(card) == expected, card.source_id

    album = SourceCard(
        "m_album",
        SourceType.AUDIOVISUAL,
        raw_source_type="album",
        authors=(Contributor(family="Vance", given="Elena"),),
        published_date=PartialDate(year=2021),
        title="Nocturnes for Strings",
        descriptors=("Album",),
        publisher="Northstar Records",
        url="https://example.org/albums/nocturnes",
    )
    track = SourceCard(
        "m_track",
        SourceType.AUDIOVISUAL,
        raw_source_type="song",
        authors=(Contributor(family="Vance", given="Elena"),),
        published_date=PartialDate(year=2021),
        title="Harbor Light",
        container_title="Nocturnes for Strings",
        descriptors=("Song",),
        publisher="Northstar Records",
    )
    rerec = SourceCard(
        "m_rerec",
        SourceType.OTHER,
        genre="Song",
        authors=(Contributor(family="Vance", given="Elena"),),
        published_date=PartialDate(year=2023),
        original_date=PartialDate(year=1998),
        title="Winter Prelude",
        container_title="Archive Sessions",
        descriptors=("Song",),
        publisher="Northstar Records",
    )
    plugin = Apa7Plugin()
    plan = plugin.plan_document((album, track, rerec), ())
    assert plan.extra["lean_verdict"] == "ready"
    assert not any(d.code == "GENERIC_FALLBACK_USED" for d in plan.extra["lean_diagnostics"])
    bib = {e.source_id: e for e in plugin.render_bibliography(plan)}

    assert (
        bib["m_album"].text
        == "Vance, E. (2021b). Nocturnes for strings [Album]. Northstar Records. https://example.org/albums/nocturnes"
    )
    assert [r.text for r in bib["m_album"].runs if r.italic] == ["Nocturnes for strings"]

    assert (
        bib["m_track"].text
        == "Vance, E. (2021a). Harbor light [Song]. On Nocturnes for strings. Northstar Records."
    )
    assert [r.text for r in bib["m_track"].runs if r.italic] == ["Nocturnes for strings"]

    assert (
        bib["m_rerec"].text
        == "Vance, E. (2023). Winter prelude [Song]. On Archive sessions. Northstar Records. (Original work recorded 1998)"
    )


@_requires_cli()
def test_apa7_generic_fallback_warning_nonblocking_and_docx_export(tmp_path: Any) -> None:
    from camp_cite.docx_io import write_references_docx

    other_card = SourceCard(
        "o1",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Archival field notes",
        publisher="Example Archive",
    )
    plugin = Apa7Plugin()
    plan = plugin.plan_document((other_card,), ())
    assert plan.extra["lean_verdict"] == "ready"
    fallback_diags = [
        d for d in plan.extra["lean_diagnostics"] if d.code == "GENERIC_FALLBACK_USED"
    ]
    assert len(fallback_diags) == 1
    assert fallback_diags[0].severity == "warning"
    assert fallback_diags[0].source_id == "o1"

    missing, notes = check_missing_fields_apa_lean(other_card)
    assert missing == ()
    assert any("generic APA 7th fallback" in n for n in notes)

    out_docx = tmp_path / "apa_other.docx"
    entries = plugin.render_bibliography(plan)
    write_references_docx(
        entries,
        out_docx,
        layout=plugin.metadata.bibliography_layout,
        style_display_name=plugin.metadata.display_name,
    )
    assert out_docx.is_file() and out_docx.stat().st_size > 0

    webpage_card = SourceCard(
        "w1",
        SourceType.WEBPAGE,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Open data guide",
        url="https://example.org/guide",
    )
    explicit_card = SourceCard(
        "e1",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Custom book",
        publisher="Example Press",
        extra={"apa_section": "10.2"},
    )
    clean_plan = plugin.plan_document((webpage_card, explicit_card), ())
    assert clean_plan.extra["lean_verdict"] == "ready"
    assert not any(d.code == "GENERIC_FALLBACK_USED" for d in clean_plan.extra["lean_diagnostics"])
