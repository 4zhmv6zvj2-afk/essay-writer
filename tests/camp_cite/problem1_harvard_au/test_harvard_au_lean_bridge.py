"""Tests for the UNSW Australian Harvard Lean 4 wire bridge."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

from camp_cite.model import (
    CitationCluster,
    CitationItem,
    Contributor,
    DocumentCitationPlan,
    FieldProvenance,
    Locator,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
)
from camp_cite.styles.harvard_au import HarvardAuPlugin
from camp_cite.styles.harvard_au._lean_bridge import (
    check_missing_fields_harvard_au_lean,
    render_cluster_harvard_au_lean,
)
from camp_cite.styles.harvard_au._lean_decode import (
    decode_harvard_au_lean_plan,
    extract_harvard_au_year_and_suffix,
    harvard_au_lean_diagnostics_to_missing_fields,
)
from camp_cite.styles.harvard_au._lean_fields import (
    encode_harvard_au_date_status,
    encode_harvard_au_locator,
    encode_harvard_au_page_string,
)
from camp_cite.styles.harvard_au._lean_records import encode_harvard_au_record_for_lean
from camp_cite.styles.harvard_au._lean_sections import resolve_harvard_au_section
from camp_cite.styles.harvard_au._lean_wire import encode_harvard_au_document_for_lean
from camp_cite.styles.harvard_ctr._lean_locator import (
    LeanKernelUnavailableError,
    locate_camp_cite_cli,
)


def _cli_supports_harvard_au() -> bool:
    try:
        cli_path = locate_camp_cite_cli()
    except LeanKernelUnavailableError:
        return False
    try:
        completed = subprocess.run(
            [str(cli_path)],
            input=(
                b'{"schemaVersion":1,"style":"harvard_au","records":['
                b'{"id":"p","section":"unsw_book","secondaryOnly":true}'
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


_HAS_CLI = _cli_supports_harvard_au()


def _requires_cli() -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        not _HAS_CLI,
        reason="Verified harvard_au-capable camp-cite-cli is not configured",
    )


def test_harvard_au_plugin_rejects_backend_switch() -> None:
    plugin = HarvardAuPlugin()
    assert plugin.metadata.style_id == "harvard_au"
    with pytest.raises(TypeError):
        HarvardAuPlugin(backend="python")  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("card", "expected"),
    [
        (SourceCard("j", SourceType.JOURNAL_ARTICLE), "unsw_journal"),
        (SourceCard("bk", SourceType.BOOK), "unsw_book"),
        (SourceCard("ch", SourceType.BOOK_CHAPTER), "unsw_book_chapter"),
        (SourceCard("rp", SourceType.REPORT), "unsw_report"),
        (SourceCard("th", SourceType.THESIS), "unsw_thesis"),
        (SourceCard("nw", SourceType.NEWS_ARTICLE), "unsw_newspaper"),
        (SourceCard("wp", SourceType.WEBPAGE), "unsw_webpage"),
        (SourceCard("sm", SourceType.SOCIAL_MEDIA), "unsw_social_media"),
        (SourceCard("fl", SourceType.AUDIOVISUAL, raw_source_type="film"), "unsw_film"),
        (SourceCard("dc", SourceType.AUDIOVISUAL, genre="documentary"), "unsw_film"),
        (
            SourceCard("tvp", SourceType.AUDIOVISUAL, raw_source_type="tv_programme"),
            "unsw_tv_program",
        ),
        (
            SourceCard(
                "tve",
                SourceType.AUDIOVISUAL,
                raw_source_type="tv_episode",
                container_title="Four Corners",
                part_label="Episode 1",
            ),
            "unsw_tv_episode",
        ),
        (SourceCard("vid", SourceType.AUDIOVISUAL, raw_source_type="video"), "unsw_online_video"),
        (SourceCard("pod", SourceType.AUDIOVISUAL, raw_source_type="podcast"), "unsw_podcast"),
        (SourceCard("cu", SourceType.CONFERENCE_PAPER), "unsw_conference_unpublished"),
        (
            SourceCard("cp", SourceType.CONFERENCE_PAPER, container_title="Proc. EA"),
            "agps6_conference_published",
        ),
        (SourceCard("at", SourceType.SOFTWARE, genre="Large language model"), "unsw_ai_tool"),
        (SourceCard("ac", SourceType.SOFTWARE, genre="Generative AI chat"), "unsw_ai_chat"),
        (SourceCard("sw", SourceType.SOFTWARE), "apa_software"),
        (SourceCard("ap", SourceType.SOFTWARE, raw_source_type="mobile_app"), "apa_mobile_app"),
        (SourceCard("ds", SourceType.DATASET), "agps6_dataset"),
        (SourceCard("st", SourceType.STANDARD), "agps6_standard"),
        (SourceCard("ot", SourceType.OTHER), "agps6_other"),
        (SourceCard("pp", SourceType.PREPRINT), "apa_preprint"),
        (SourceCard("cs", SourceType.CASE_LAW), "aglc_case"),
        (SourceCard("lg", SourceType.LEGISLATION), "aglc_legislation"),
        (
            SourceCard("ov", SourceType.OTHER, extra={"harvard_au_section": "unsw_unknown_custom"}),
            "unsw_unknown_custom",
        ),
    ],
)
def test_resolve_harvard_au_section_all_25_codes_and_override(
    card: SourceCard, expected: str
) -> None:
    assert resolve_harvard_au_section(card) == expected


def test_harvard_au_locator_and_page_encoding_use_unsw_conventions() -> None:
    assert encode_harvard_au_page_string("253-265") == {
        "kind": "numericRange",
        "start": 253,
        "finish": 265,
    }
    assert encode_harvard_au_page_string("253-65") == {
        "kind": "alphaRange",
        "start": "253",
        "finish": "65",
    }
    assert encode_harvard_au_page_string("iv\u2013vi") == {"kind": "roman", "value": "iv-vi"}
    assert encode_harvard_au_page_string("1, 3\u20135") == {"kind": "list", "pages": ["1", "3-5"]}
    assert encode_harvard_au_locator(Locator("statute_section", "13")) == {
        "kind": "statute",
        "pinpoint": "s. 13",
    }
    assert encode_harvard_au_locator(Locator("statute_section", "13", end_value="15")) == {
        "kind": "statute",
        "pinpoint": "ss. 13-15",
    }
    assert encode_harvard_au_locator(Locator("chapter", "2")) == {
        "kind": "custom",
        "text": "ch. 2",
    }
    assert encode_harvard_au_locator(Locator("section", "3", end_value="4")) == {
        "kind": "custom",
        "text": "secs. 3-4",
    }
    assert encode_harvard_au_locator(Locator("line", "10", end_value="15")) == {
        "kind": "custom",
        "text": "ll. 10-15",
    }
    assert encode_harvard_au_locator(Locator("figure", "2")) == {
        "kind": "custom",
        "text": "fig. 2",
    }
    assert encode_harvard_au_locator(Locator("table", "1")) == {
        "kind": "custom",
        "text": "table 1",
    }
    assert encode_harvard_au_locator(Locator("timestamp", "1:20\u20132:05")) == {
        "kind": "timestamp",
        "value": "1:20-2:05",
    }
    assert encode_harvard_au_locator(Locator("paragraph", "4", end_value="6")) == {
        "kind": "para",
        "start": 4,
        "finish": 6,
    }


def test_harvard_au_record_encoding_omits_unsupported_fields_and_keeps_unsw_fields() -> None:
    diags = []
    card = SourceCard(
        "c1",
        SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Taylor", given="Sam"),),
        published_date=PartialDate(year=2024),
        conference_date=PartialDate(month=5, day=12, end_day=14),
        title="Grid storage",
        conference_name="Energy Summit",
        volume_title="Ignored vol title",
        collection_title="Ignored series",
        original_date=PartialDate(year=1999),
        original_title="Old title",
        accessed_date=PartialDate(year=2024, month=6, day=1),
        url="https://example.org/conf",
        doi="https://example.org/not-a-doi",
        is_dynamic_web=True,
        retracted=True,
        retraction_doi="10.5555/retract",
    )
    assert encode_harvard_au_date_status(card) == {"status": "published", "date": {"year": 2024}}
    rec = encode_harvard_au_record_for_lean(card, diags)
    for forbidden in (
        "volumeTitle",
        "volumeTitlePreserveCase",
        "collectionTitle",
        "originalDate",
        "originalTitle",
        "isOngoing",
    ):
        assert forbidden not in rec
    assert rec["isDynamicWeb"] is True
    assert rec["accessedDate"] == {"year": 2024, "month": 6, "day": 1}
    assert "conferenceDate" not in rec
    assert {"INVALID_DOI", "RETRACTED_WORK"} <= {d.code for d in diags}

    with pytest.raises(ValueError, match="Legislation"):
        encode_harvard_au_record_for_lean(SourceCard("l0", SourceType.LEGISLATION), [])
    with pytest.raises(ValueError, match="Case law"):
        encode_harvard_au_record_for_lean(SourceCard("c0", SourceType.CASE_LAW), [])


def test_harvard_au_wire_secondary_primary_locator_and_container_casing() -> None:
    sec_card = SourceCard(
        "bm",
        SourceType.BOOK,
        authors=(Contributor(family="Bowden", given="J"), Contributor(family="Marton", given="F")),
        published_date=PartialDate(year=1998),
        title="The university of learning",
        publisher="Harbour Press",
        publisher_place="Sydney",
    )
    ep_card = SourceCard(
        "ep1",
        SourceType.AUDIOVISUAL,
        raw_source_type="tv_episode",
        title="Episode one",
        container_title="The series: life in Sydney",
        published_date=PartialDate(year=2022),
        publisher="ABC",
        publisher_place="Sydney",
    )
    encoded = encode_harvard_au_document_for_lean(
        (sec_card, ep_card),
        (
            CitationCluster(
                "sec1",
                "parenthetical",
                (
                    CitationItem(
                        "bm",
                        locator=Locator("page", "35"),
                        secondary_of=SecondaryRef(
                            author="Gibbs",
                            year="1981",
                            locator=Locator("page", "39"),
                        ),
                    ),
                ),
            ),
            CitationCluster("ep_cl", "parenthetical", (CitationItem("ep1"),)),
        ),
    )
    doc = encoded.document
    assert doc["style"] == "harvard_au"
    assert doc["schemaVersion"] == 1
    sec_rec = next(r for r in doc["records"] if r["id"].startswith("__sec_"))
    assert sec_rec["secondaryOnly"] is True
    assert sec_rec["section"] == "unsw_book"
    sec_item = doc["clusters"][0]["items"][0]
    assert sec_item["secondaryOf"] == "bm"
    assert sec_item["primaryLocator"] == {"kind": "single", "page": 39}
    assert sec_item["locator"] == {"kind": "single", "page": 35}

    ep_rec = next(r for r in doc["records"] if r["id"] == "ep1")
    assert ep_rec["containerTitle"] == "The series: life in Sydney"
    assert ep_rec["containerPreserveCase"] is True


def test_extract_harvard_au_year_and_suffix_all_formats() -> None:
    assert extract_harvard_au_year_and_suffix("Karskens, G 1997, The Rocks.") == ("1997", "")
    assert extract_harvard_au_year_and_suffix("Dawkins, R 2018a, Alpha.") == ("2018a", "a")
    assert extract_harvard_au_year_and_suffix("Dawkins, R n.d.b, Beta.") == ("n.d.b", "b")
    assert extract_harvard_au_year_and_suffix("Dawkins, R in press a, Gamma.") == (
        "in press a",
        "a",
    )
    assert extract_harvard_au_year_and_suffix("Dawkins, R forthcoming, Delta.") == (
        "forthcoming",
        "",
    )
    assert extract_harvard_au_year_and_suffix("R (Miller) v Prime Minister [2019] UKSC 41.") == (
        "2019",
        "",
    )
    assert extract_harvard_au_year_and_suffix("HKSAR v Ng Kung Siu [1999] 3 HKLRD 907.") == (
        "1999",
        "",
    )
    assert extract_harvard_au_year_and_suffix(
        "Digital Rights Ireland Case C-293/12, ECLI:EU:C:2014:238."
    ) == ("2014", "")
    assert extract_harvard_au_year_and_suffix(
        "General Data Protection Regulation, Regulation (EU) 2016/679 (EU)."
    ) == ("2016", "")
    assert extract_harvard_au_year_and_suffix(
        "Beijing Qihu v Tencent (2013) Min San Zhong Zi No. 4 (Supreme People's Court 2014)."
    ) == ("2014", "")


def test_decode_and_diagnostics_mapping_and_refused_verdict() -> None:
    card = SourceCard(
        "u1",
        SourceType.OTHER,
        extra={"harvard_au_section": "unsw_unknown_custom"},
        published_date=PartialDate(year=2024),
        title="Custom",
    )
    encoded = encode_harvard_au_document_for_lean((card,), ())
    reply: dict[str, Any] = {
        "verdict": "refused",
        "renderedClusters": [],
        "bibliography": [],
        "diagnostics": [
            {
                "code": "UNSUPPORTED_SECTION",
                "severity": "error",
                "recordId": "u1",
                "message": "Unsupported section",
            }
        ],
    }
    plan = decode_harvard_au_lean_plan(reply, encoded, {"u1": card})
    assert plan.extra["lean_verdict"] == "refused"
    assert plan.extra["lean_backend"] == "lean"

    missing_bk, notes_bk = harvard_au_lean_diagnostics_to_missing_fields(
        SourceCard("b1", SourceType.BOOK, published_date=PartialDate(year=2024), title="T"),
        (),
        was_bare_offline=True,
    )
    assert {"authors", "publisher_place", "publisher"} <= set(missing_bk)
    assert any("offline" in n for n in notes_bk)

    missing_film, _ = harvard_au_lean_diagnostics_to_missing_fields(
        SourceCard(
            "f1",
            SourceType.AUDIOVISUAL,
            raw_source_type="film",
            published_date=PartialDate(year=1979),
            title="Film",
        ),
        (),
    )
    assert "authors" not in missing_film

    missing_au, _ = harvard_au_lean_diagnostics_to_missing_fields(
        SourceCard(
            "l1",
            SourceType.LEGISLATION,
            title="Privacy Act",
            jurisdiction="AU",
            published_date=PartialDate(year=1988),
        ),
        (),
    )
    assert "legal_citation" not in missing_au

    missing_uk, _ = harvard_au_lean_diagnostics_to_missing_fields(
        SourceCard(
            "l2",
            SourceType.LEGISLATION,
            title="Equality Act",
            jurisdiction="UK",
            published_date=PartialDate(year=2010),
        ),
        (),
    )
    assert "legal_citation" in missing_uk

    missing_ch, _ = harvard_au_lean_diagnostics_to_missing_fields(
        SourceCard("c1", SourceType.BOOK_CHAPTER, published_date=PartialDate(year=2020), title="C"),
        (),
    )
    assert {"authors", "editors", "pages", "publisher_place", "publisher"} <= set(missing_ch)

    missing_j, _ = harvard_au_lean_diagnostics_to_missing_fields(
        SourceCard(
            "j1",
            SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="A", given="B"),),
            published_date=PartialDate(year=2020),
            title="Art",
        ),
        (),
    )
    assert "volume" in missing_j

    with pytest.raises(LeanKernelUnavailableError, match="non-Lean"):
        non_lean_card = SourceCard(
            "k1", SourceType.BOOK, title="T", published_date=PartialDate(year=2020)
        )
        non_lean_plan = DocumentCitationPlan(style_id="harvard_au", cards={"k1": non_lean_card})
        render_cluster_harvard_au_lean(
            CitationCluster("c", "parenthetical", (CitationItem("k1"),)),
            non_lean_plan,
        )


def test_harvard_au_parsed_reference_provenance_preserved() -> None:
    card = SourceCard(
        "pr1",
        SourceType.BOOK,
        authors=(Contributor(family="Cox", given="D"),),
        published_date=PartialDate(year=2021),
        title="CSIRO Review of NSW Water",
        publisher="Press",
        publisher_place="Sydney",
        field_provenance={"title": FieldProvenance.PARSED_REFERENCE},
    )
    rec = encode_harvard_au_record_for_lean(card, [])
    assert rec["titlePreserveCase"] is True


@_requires_cli()
def test_live_harvard_au_lean_core_and_extended() -> None:
    ln = HarvardAuPlugin()

    cards = (
        SourceCard(
            "k1",
            SourceType.BOOK,
            authors=(Contributor(family="Karskens", given="Grace"),),
            published_date=PartialDate(year=1997),
            title="The Rocks: life in early Sydney",
            publisher="Melbourne University Press",
            publisher_place="Carlton",
        ),
        SourceCard(
            "l4",
            SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Leeder", given="Stephen R"),
                Contributor(family="Dobson", given="Annette J"),
                Contributor(family="Gibbers", given="Robert W"),
                Contributor(family="Patel", given="Nisha K"),
            ),
            published_date=PartialDate(year=1996),
            title="Public health in Australia",
            container_title="Australian Health Review",
            volume="19",
            issue="2",
            pages="70-85",
            doi="10.1071/AH960070",
        ),
        SourceCard(
            "sak",
            SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Alan Keith"),),
            published_date=PartialDate(year=1979),
            title="Economic history",
            publisher="Allen & Unwin",
            publisher_place="Sydney",
        ),
        SourceCard(
            "sja",
            SourceType.BOOK,
            authors=(Contributor(family="Smith", given="John Andrew"),),
            published_date=PartialDate(year=1979),
            title="Social policy",
            publisher="Allen & Unwin",
            publisher_place="Sydney",
        ),
        SourceCard(
            "abs",
            SourceType.REPORT,
            authors=(
                Contributor(
                    literal="Australian Bureau of Statistics",
                    is_organisation=True,
                    organisation_abbreviation="ABS",
                ),
            ),
            published_date=PartialDate(year=2005),
            title="Year book Australia 2005",
            report_number="Cat. no. 1301.0",
            publisher="ABS",
            publisher_place="Canberra",
        ),
        SourceCard(
            "bm",
            SourceType.BOOK,
            authors=(
                Contributor(family="Bowden", given="John"),
                Contributor(family="Marton", given="Ference"),
            ),
            published_date=PartialDate(year=1998),
            title="The university of learning",
            publisher="Kogan Page",
            publisher_place="London",
        ),
        SourceCard(
            "ai",
            SourceType.SOFTWARE,
            raw_source_type="llm",
            authors=(Contributor(literal="OpenAI", is_organisation=True),),
            published_date=PartialDate(year=2025),
            title="ChatGPT",
            genre="Large language model",
            accessed_date=PartialDate(year=2025, month=2, day=27),
            url="https://chatgpt.com/",
        ),
        SourceCard(
            "film",
            SourceType.AUDIOVISUAL,
            raw_source_type="film",
            published_date=PartialDate(year=1979),
            title="My Brilliant Career",
            genre="motion picture",
            publisher="New South Wales Film Corporation",
            publisher_place="Sydney",
        ),
        SourceCard(
            "ep",
            SourceType.AUDIOVISUAL,
            raw_source_type="tv_episode",
            title="Episode one",
            translated_title="First episode",
            container_title="The series: life in Sydney",
            published_date=PartialDate(year=2022),
            publisher="ABC",
            publisher_place="Sydney",
        ),
        SourceCard(
            "leg",
            SourceType.LEGISLATION,
            title="Privacy Act 1988",
            jurisdiction="AU",
        ),
        SourceCard(
            "case",
            SourceType.CASE_LAW,
            title="Mabo v Queensland (No 2)",
            legal_citation="(1992) 175 CLR 1",
            published_date=PartialDate(year=1992),
        ),
        SourceCard(
            "conf",
            SourceType.CONFERENCE_PAPER,
            authors=(Contributor(family="Taylor", given="Sam"),),
            published_date=PartialDate(year=2023),
            conference_date=PartialDate(year=2023, month=11, day=12, end_day=14),
            title="Grid storage models",
            conference_name="Australian Energy Symposium",
            institution="UNSW Sydney",
            conference_location="Sydney",
        ),
    )
    clusters = (
        CitationCluster("c1", "parenthetical", (CitationItem("k1", Locator("page", "23")),), 0),
        CitationCluster("c2", "parenthetical", (CitationItem("l4", Locator("page", "78")),), 1),
        CitationCluster("c3", "parenthetical", (CitationItem("sak"),), 2),
        CitationCluster("c4", "narrative", (CitationItem("sak"),), 3),
        CitationCluster("c5", "parenthetical", (CitationItem("sja"),), 4),
        CitationCluster("c6", "parenthetical", (CitationItem("abs"),), 5),
        CitationCluster("c7", "parenthetical", (CitationItem("abs"),), 6),
        CitationCluster(
            "c8",
            "parenthetical",
            (
                CitationItem(
                    "bm",
                    locator=Locator("page", "35"),
                    secondary_of=SecondaryRef(
                        author="Gibbs",
                        year="1981",
                        locator=Locator("page", "39"),
                    ),
                ),
            ),
            7,
        ),
        CitationCluster("c9", "parenthetical", (CitationItem("film"),), 8),
        CitationCluster(
            "c10", "parenthetical", (CitationItem("leg", Locator("statute_section", "13")),), 9
        ),
        CitationCluster("c11", "parenthetical", (CitationItem("case"),), 10),
        CitationCluster("c12", "parenthetical", (CitationItem("ep"),), 11),
    )

    l_plan = ln.plan_document(cards, clusters)
    assert l_plan.extra["lean_verdict"] == "ready"
    assert l_plan.bibliography_order == (
        "abs",
        "bm",
        "ep",
        "k1",
        "l4",
        "case",
        "film",
        "leg",
        "sak",
        "sja",
    )
    assert l_plan.year_suffixes == {}
    assert l_plan.author_initial_disambiguation == frozenset({"sak", "sja"})

    expected_bib: dict[str, tuple[str, list[tuple[str, bool]]]] = {
        "abs": (
            "Australian Bureau of Statistics 2005, Year book Australia 2005, Cat. no. 1301.0, ABS, Canberra.",
            [
                ("Australian Bureau of Statistics 2005, ", False),
                ("Year book Australia 2005", True),
                (", Cat. no. 1301.0, ABS, Canberra.", False),
            ],
        ),
        "bm": (
            "Bowden, J & Marton, F 1998, The university of learning, Kogan Page, London.",
            [
                ("Bowden, J & Marton, F 1998, ", False),
                ("The university of learning", True),
                (", Kogan Page, London.", False),
            ],
        ),
        "ep": (
            "Episode one [First episode]: The series: life in Sydney 2022, television program, ABC, Sydney.",
            [
                ("Episode one", True),
                (
                    " [First episode]: The series: life in Sydney 2022, television program, ABC, Sydney.",
                    False,
                ),
            ],
        ),
        "k1": (
            "Karskens, G 1997, The Rocks: life in early Sydney, Melbourne University Press, Carlton.",
            [
                ("Karskens, G 1997, ", False),
                ("The Rocks: life in early Sydney", True),
                (", Melbourne University Press, Carlton.", False),
            ],
        ),
        "l4": (
            "Leeder, SR, Dobson, AJ, Gibbers, RW & Patel, NK 1996, 'Public health in Australia', Australian Health Review, vol. 19, no. 2, pp. 70-85, DOI:10.1071/AH960070.",
            [
                (
                    "Leeder, SR, Dobson, AJ, Gibbers, RW & Patel, NK 1996, 'Public health in Australia', ",
                    False,
                ),
                ("Australian Health Review", True),
                (", vol. 19, no. 2, pp. 70-85, DOI:10.1071/AH960070.", False),
            ],
        ),
        "case": (
            "Mabo v Queensland (No 2) (1992) 175 CLR 1.",
            [("Mabo v Queensland (No 2)", True), (" (1992) 175 CLR 1.", False)],
        ),
        "film": (
            "My Brilliant Career, 1979, motion picture, New South Wales Film Corporation, Sydney.",
            [
                ("My Brilliant Career", True),
                (", 1979, motion picture, New South Wales Film Corporation, Sydney.", False),
            ],
        ),
        "leg": (
            "Privacy Act 1988 (Cth).",
            [("Privacy Act 1988", True), (" (Cth).", False)],
        ),
        "sak": (
            "Smith, AK 1979, Economic history, Allen & Unwin, Sydney.",
            [
                ("Smith, AK 1979, ", False),
                ("Economic history", True),
                (", Allen & Unwin, Sydney.", False),
            ],
        ),
        "sja": (
            "Smith, JA 1979, Social policy, Allen & Unwin, Sydney.",
            [
                ("Smith, JA 1979, ", False),
                ("Social policy", True),
                (", Allen & Unwin, Sydney.", False),
            ],
        ),
    }
    l_bib = {e.source_id: e for e in ln.render_bibliography(l_plan)}
    assert set(l_bib) == set(expected_bib)
    for sid, (exp_text, exp_runs) in expected_bib.items():
        assert l_bib[sid].text == exp_text, sid
        assert [(r.text, r.italic) for r in l_bib[sid].runs] == exp_runs, sid

    expected_inlines: dict[str, tuple[str, list[tuple[str, bool]]]] = {
        "c1": ("(Karskens 1997, p. 23)", [("(Karskens 1997, p. 23)", False)]),
        "c2": ("(Leeder et al. 1996, p. 78)", [("(Leeder et al. 1996, p. 78)", False)]),
        "c3": ("(Smith, A K 1979)", [("(Smith, A K 1979)", False)]),
        "c4": ("A K Smith (1979)", [("A K Smith (1979)", False)]),
        "c5": ("(Smith, J A 1979)", [("(Smith, J A 1979)", False)]),
        "c6": (
            "(Australian Bureau of Statistics 2005)",
            [("(Australian Bureau of Statistics 2005)", False)],
        ),
        "c7": ("(ABS 2005)", [("(ABS 2005)", False)]),
        "c8": (
            "(Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35)",
            [("(Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35)", False)],
        ),
        "c9": (
            "(My Brilliant Career, 1979)",
            [("(", False), ("My Brilliant Career", True), (", 1979)", False)],
        ),
        "c10": (
            "(Privacy Act 1988 (Cth), s. 13)",
            [("(", False), ("Privacy Act 1988", True), (" (Cth), s. 13)", False)],
        ),
        "c11": (
            "(Mabo v Queensland (No 2) 1992)",
            [("(", False), ("Mabo v Queensland (No 2)", True), (" 1992)", False)],
        ),
        "c12": ("('Episode one' 2022)", [("('Episode one' 2022)", False)]),
    }
    for cl in clusters:
        lr = ln.render_cluster(cl, l_plan)
        exp_text, exp_runs = expected_inlines[cl.occurrence_id]
        assert lr.inline_text == exp_text, cl.occurrence_id
        assert [(r.text, r.italic) for r in lr.inline_runs] == exp_runs, cl.occurrence_id

    unseen = CitationCluster("on_demand", "narrative", (CitationItem("l4"),))
    assert ln.render_cluster(unseen, l_plan).inline_text == "Leeder et al. (1996)"

    subset = ln.plan_subset(l_plan, ("k1", "bm"))
    assert [e.source_id for e in ln.render_bibliography(subset)] == ["bm", "k1"]
    assert subset.group_first_mention == l_plan.group_first_mention


@_requires_cli()
def test_live_harvard_au_missing_fields_and_unsupported_refusal() -> None:
    ln = HarvardAuPlugin()
    bk_no_place = SourceCard(
        "b1",
        SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2020),
        title="No place",
        publisher="Press",
    )
    missing_b, _ = check_missing_fields_harvard_au_lean(bk_no_place)
    assert "publisher_place" in missing_b

    unsupported = SourceCard(
        "u1",
        SourceType.OTHER,
        published_date=PartialDate(year=2024),
        title="Unsupported",
        extra={"harvard_au_section": "unsw_unknown_custom"},
    )
    u_plan = ln.plan_document((unsupported,))
    assert u_plan.extra["lean_verdict"] == "refused"
    assert isinstance(u_plan.extra["lean_diagnostics"], tuple)
    assert any(d.code == "UNSUPPORTED_SECTION" for d in u_plan.extra["lean_diagnostics"])


def test_source_id_control_bidi_sanitized_in_probes_and_diagnostics() -> None:
    dirty_sid = "s\u202e1\x00\n"
    card = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        published_date=PartialDate(year=-500, raw="500 BCE"),
        title="Ancient note",
        doi="https://example.org/not-a-doi",
        url="ftp://example.org/file",
        retracted=True,
    )
    encoded = encode_harvard_au_document_for_lean((card,), ())
    probe_ids = [
        cl["id"]
        for cl in encoded.document["clusters"]
        if str(cl.get("id", "")).startswith("__probe_")
    ]
    assert probe_ids == ["__probe_p_s1", "__probe_n_s1"]
    colliding = encode_harvard_au_document_for_lean(
        (card,),
        (
            CitationCluster("__probe_p_s1", "parenthetical", (CitationItem(dirty_sid),), 0),
            CitationCluster("__probe_n_s1__1", "narrative", (CitationItem(dirty_sid),), 1),
        ),
    )
    assert list(colliding.probe_cluster_map) == ["__probe_p_s1__2", "__probe_n_s1__2"]
    assert colliding.probe_cluster_map == {
        "__probe_p_s1__2": (dirty_sid, "parenthetical"),
        "__probe_n_s1__2": (dirty_sid, "narrative"),
    }
    with pytest.raises(ValueError, match="collide after sanitization"):
        encode_harvard_au_document_for_lean((card, SourceCard("s1", SourceType.BOOK, title="Dup")))
    for diag in encoded.diagnostics:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in diag.source_id
            assert ch not in diag.message

    _missing, notes = harvard_au_lean_diagnostics_to_missing_fields(
        card,
        encoded.diagnostics,
        was_bare_offline=True,
    )
    assert notes
    for note in notes:
        for ch in ("\u202e", "\x00", "\n"):
            assert ch not in note


@_requires_cli()
def test_live_editor_uppercase_initial_disambiguation_and_group_first_mention() -> None:
    ln = HarvardAuPlugin()

    cards = (
        SourceCard(
            "ed_ak",
            SourceType.BOOK,
            editors=(Contributor(family="Smith", given="Alan Keith"),),
            published_date=PartialDate(year=2020),
            title="Edited alpha",
            publisher="Harbour Press",
            publisher_place="Sydney",
        ),
        SourceCard(
            "ed_ja",
            SourceType.BOOK,
            editors=(Contributor(family="SMITH", given="John Andrew"),),
            published_date=PartialDate(year=2021),
            title="Edited beta",
            publisher="Harbour Press",
            publisher_place="Sydney",
        ),
        SourceCard(
            "abs",
            SourceType.REPORT,
            authors=(
                Contributor(
                    literal="Australian Bureau of Statistics",
                    is_organisation=True,
                    organisation_abbreviation="ABS",
                ),
            ),
            published_date=PartialDate(year=2023),
            title="Population report",
            report_number="Cat. no. 3218.0",
            publisher="ABS",
            publisher_place="Canberra",
        ),
    )
    clusters = (
        CitationCluster("c1", "parenthetical", (CitationItem("abs"),), 0),
        CitationCluster("c2", "parenthetical", (CitationItem("abs"),), 1),
        CitationCluster("c3", "parenthetical", (CitationItem("ed_ak"),), 2),
        CitationCluster("c4", "parenthetical", (CitationItem("ed_ja"),), 3),
    )

    l_plan = ln.plan_document(cards, clusters)
    assert l_plan.author_initial_disambiguation == frozenset({"ed_ak", "ed_ja"})
    assert l_plan.group_first_mention == {"australian bureau of statistics": "c1"}


@_requires_cli()
def test_live_harvard_au_dirty_source_id_preserves_bibliography_and_subset() -> None:
    plugin = HarvardAuPlugin()
    dirty_sid = "s\u202e1\x00\n"
    card = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Coastal guide",
        publisher="Harbour Press",
        publisher_place="Sydney",
    )
    cluster = CitationCluster("c1", "parenthetical", (CitationItem(dirty_sid),), 0)
    plan = plugin.plan_document((card,), (cluster,))
    bib = plugin.render_bibliography(plan)
    assert [entry.source_id for entry in bib] == [dirty_sid]
    assert bib[0].text == "Patel, R 2024, Coastal guide, Harbour Press, Sydney."
    assert plan.bibliography_order == (dirty_sid,)
    assert plugin.render_cluster(cluster, plan).inline_text == "(Patel 2024)"
    subset = plugin.plan_subset(plan, (dirty_sid,))
    assert [entry.source_id for entry in plugin.render_bibliography(subset)] == [dirty_sid]


def test_harvard_au_dirty_source_id_sanitized_in_warnings_errors_and_anchors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import camp_cite

    dirty_sid = "s\u202e1\x00\n"
    card_a = SourceCard(
        dirty_sid,
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Alpha guide",
        publisher="Harbour Press",
        publisher_place="Sydney",
        retracted=True,
    )
    card_b = SourceCard(
        "s2",
        SourceType.BOOK,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Beta guide",
        publisher="Harbour Press",
        publisher_place="Sydney",
    )
    sec_encoded = encode_harvard_au_document_for_lean(
        (card_a,),
        (
            CitationCluster(
                "sec",
                "parenthetical",
                (CitationItem(dirty_sid, secondary_of=SecondaryRef("Gibbs", "500 BCE")),),
            ),
        ),
    )
    assert any(d.code == "UNSUPPORTED_BCE_DATE" for d in sec_encoded.diagnostics)
    for diag in sec_encoded.diagnostics:
        assert diag.source_id == "s1"

    requests_seen: list[dict[str, Any]] = []

    def fake_cli(req: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        requests_seen.append(json.loads(json.dumps(req)))
        return {
            "verdict": "ready",
            "renderedClusters": [
                {
                    "id": cl["id"],
                    "runs": [{"style": "plain", "text": "(Patel 2024a)"}],
                    "plain": "(Patel 2024a)",
                }
                for cl in req["clusters"]
            ],
            "bibliography": [
                {
                    "recordId": "s1",
                    "runs": [
                        {
                            "style": "plain",
                            "text": "Patel, R 2024a, Alpha guide, Harbour Press, Sydney.",
                        }
                    ],
                    "plain": "Patel, R 2024a, Alpha guide, Harbour Press, Sydney.",
                },
                {
                    "recordId": "s2",
                    "runs": [
                        {
                            "style": "plain",
                            "text": "Patel, R 2024b, Beta guide, Harbour Press, Sydney.",
                        }
                    ],
                    "plain": "Patel, R 2024b, Beta guide, Harbour Press, Sydney.",
                },
            ],
            "diagnostics": [],
        }

    monkeypatch.setattr("camp_cite.styles.harvard_au._lean_bridge.run_camp_cite_cli_json", fake_cli)
    gen = camp_cite.generate((card_a,), style_id="harvard_au")
    assert gen.warnings == ("s1: Retracted work flagged.",)
    requests_seen.clear()

    plugin = HarvardAuPlugin()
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
    with pytest.raises(ValueError, match=r"^missing1 is not in the list\.$"):
        plugin.render_cluster(
            CitationCluster("u", "parenthetical", (CitationItem("missing\u202e1\x00\n"),)), plan
        )
    with pytest.raises(ValueError, match=r"^missing1 is not in the list\.$"):
        plugin.plan_subset(plan, ("missing\u202e1\x00\n",))


def test_harvard_au_retraction_doi_orphan_id_and_diagnostics_sanitized() -> None:
    from camp_cite.model import CheckIssue
    from camp_cite.styles.harvard_au._lean_decode import (
        decode_harvard_au_lean_plan,
        harvard_au_lean_diagnostics_to_missing_fields,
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
    encode_harvard_au_record_for_lean(dirty, diags)
    retracted_diag = next(d for d in diags if d.code == "RETRACTED_WORK")
    _, notes = harvard_au_lean_diagnostics_to_missing_fields(dirty, ())
    for text in (retracted_diag.message, *notes):
        assert "10.5555/ret" in text
        for bad in ("\x9b", "\u034f", "\U000e0100", "\u200b"):
            assert bad not in text

    plugin = HarvardAuPlugin()
    report = plugin.check(
        (dirty,),
        (CitationCluster("occ\x9b1", "parenthetical", (CitationItem("ghost\x9b\u034f\u200b1"),)),),
    )
    orphan = next(i for i in report.issues if i.code == "orphan-citation")
    assert orphan.source_id == "ghost1"
    assert "ghost1" in orphan.message
    for bad in ("\x9b", "\u034f", "\u200b"):
        assert bad not in orphan.source_id
        assert bad not in orphan.message
        assert bad not in orphan.location

    enc = EncodedWireDocument(
        document={"clusters": []},
        diagnostics=(),
        cited_ids=(),
        cluster_ids=(),
        probe_cluster_map={},
        secondary_counter=0,
        record_id_map={"s1": "s1"},
    )
    plan = decode_harvard_au_lean_plan(
        {
            "verdict": "needs_input",
            "renderedClusters": [],
            "bibliography": [],
            "diagnostics": [
                {
                    "code": "AU\x9b_CODE\u200b",
                    "severity": "warning",
                    "message": "Au\u034f msg\U000e0100",
                    "recordId": "s\x9b1",
                }
            ],
        },
        enc,
        {"s1": dirty},
    )
    diag = plan.extra["lean_diagnostics"][0]
    assert diag.code == "AU_CODE"
    assert diag.message == "Au msg"
    assert diag.source_id == "s1"


@_requires_cli()
def test_harvard_au_suppress_date_and_generic_fallback_nonblocking(tmp_path: Any) -> None:
    from camp_cite.docx_io import write_references_docx
    from camp_cite.styles.harvard_ctr._lean_decode import cluster_signature

    other_card = SourceCard(
        "o1",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Archival field notes",
        publisher="Example Press",
        publisher_place="Sydney",
    )
    cl_dated = CitationCluster(
        "c_dated",
        "parenthetical",
        (CitationItem("o1", locator=Locator("page", "8")),),
        0,
        suppress_author=True,
    )
    cl_page_only = CitationCluster(
        "c_page",
        "parenthetical",
        (CitationItem("o1", locator=Locator("page", "8")),),
        1,
        suppress_author=True,
        suppress_date=True,
    )
    cl_author_page = CitationCluster(
        "c_auth_page",
        "parenthetical",
        (CitationItem("o1", locator=Locator("page", "8")),),
        2,
        suppress_date=True,
    )
    assert cluster_signature(cl_dated) != cluster_signature(cl_page_only)

    encoded = encode_harvard_au_document_for_lean(
        (other_card,), (cl_dated, cl_page_only, cl_author_page)
    )
    by_cid = {cl["id"]: cl["items"][0] for cl in encoded.document["clusters"]}
    assert "suppressDate" not in by_cid["c_dated"]
    assert by_cid["c_page"]["suppressDate"] is True
    assert by_cid["c_auth_page"]["suppressDate"] is True

    plugin = HarvardAuPlugin()
    plan = plugin.plan_document((other_card,), (cl_dated, cl_page_only, cl_author_page))
    assert plan.extra["lean_verdict"] == "ready"
    assert plugin.render_cluster(cl_dated, plan).inline_text == "(2022, p. 8)"
    assert plugin.render_cluster(cl_page_only, plan).inline_text == "(p. 8)"
    assert plugin.render_cluster(cl_author_page, plan).inline_text == "(Smith, p. 8)"

    fallback_diags = [
        d for d in plan.extra["lean_diagnostics"] if d.code == "GENERIC_FALLBACK_USED"
    ]
    assert len(fallback_diags) == 1
    assert fallback_diags[0].severity == "warning"
    assert fallback_diags[0].source_id == "o1"

    missing, notes = check_missing_fields_harvard_au_lean(other_card)
    assert missing == ()
    assert any("fallback" in n.lower() for n in notes)

    out_docx = tmp_path / "harvard_au_other.docx"
    write_references_docx(
        plugin.render_bibliography(plan),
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
        accessed_date=PartialDate(year=2024, month=5, day=1),
    )
    explicit_card = SourceCard(
        "e1",
        SourceType.OTHER,
        authors=(Contributor(family="Smith", given="Alex"),),
        published_date=PartialDate(year=2022),
        title="Explicit book",
        publisher="Example Press",
        publisher_place="Sydney",
        extra={"harvard_au_section": "unsw_book"},
    )
    clean_plan = plugin.plan_document((webpage_card, explicit_card), ())
    assert clean_plan.extra["lean_verdict"] == "ready"
    assert not any(d.code == "GENERIC_FALLBACK_USED" for d in clean_plan.extra["lean_diagnostics"])
