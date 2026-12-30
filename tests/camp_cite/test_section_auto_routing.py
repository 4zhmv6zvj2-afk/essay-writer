"""End-to-end auto-routing and MCP/UI provenance tests for Lean v0.6.1 sections."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

import camp_cite
from camp_cite.model import Contributor, PartialDate, SourceCard, SourceType
from camp_cite.styles.apa7._lean_sections import resolve_apa_section
from camp_cite.styles.harvard_au._lean_sections import resolve_harvard_au_section
from camp_cite.styles.harvard_ctr._lean_locator import locate_camp_cite_cli
from camp_cite.styles.harvard_ctr._lean_sections import resolve_ctr_section
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    RubricRow,
    WordBand,
)
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore
from tests.helpers import setup_workspace


def _has_live_cli() -> bool:
    if os.environ.get("CAMP_CITE_CLI_PATH"):
        return Path(os.environ["CAMP_CITE_CLI_PATH"]).is_file()
    return locate_camp_cite_cli() is not None


def _save_ui_project(
    essay_id: str,
    style_id: str,
    records: tuple[EvidenceRecord, ...],
) -> dict[str, dict[str, Any]]:
    store = SequenceStore(essay_id)
    store.save_contract(
        AssignmentContract(
            brief_sha256="a" * 64,
            rubric_sha256=None,
            genre="essay",
            question="How do citation standards preserve provenance across source genres?",
            word_band=WordBand(min_words=800, max_words=1200, target_words=1000),
            cover_spec=CoverSpec(required_fields=("Student Name",)),
            required_headings=("Introduction",),
            rubric_criteria=(
                RubricRow(
                    criterion="Analysis",
                    weight_percent=100.0,
                    top_band_description="Clear analysis.",
                ),
            ),
            gather_floor=1,
            referencing_style=style_id,
        )
    )
    store.save_evidence(EvidenceCatalog(records=records))
    res = dispatch_writer_tool("essay_ui_sources_state", {"essay_id": essay_id})
    assert res.is_error is False, res
    assert isinstance(res.structured_content, dict)
    return {s["source_id"]: s for s in res.structured_content["data"]["sources"]}


@pytest.mark.parametrize(
    ("card", "expected_section"),
    [
        (
            SourceCard(
                "t1",
                SourceType.OTHER,
                authors=(Contributor(family="Keller", given="M. R."),),
                published_date=PartialDate(year=2022),
                title="Coastal Stress Inventory",
                genre="Measurement instrument",
                archive_id="CSI-40",
                version="2.0",
                publisher="Northbridge Assessment Press",
            ),
            "10.11_test",
        ),
        (
            SourceCard(
                "t2",
                SourceType.OTHER,
                raw_source_type="psychological_test",
                authors=(Contributor(family="Diaz", given="R."),),
                published_date=PartialDate(year=2021),
                title="Harbour Attention Scale",
                genre="Database record",
                archive="Synthetic Test Archive",
            ),
            "10.11_test",
        ),
        (
            SourceCard(
                "t3",
                SourceType.DATASET,
                authors=(Contributor(family="Ng", given="P."),),
                published_date=PartialDate(year=2023),
                title="Urban Anxiety Scale",
                descriptors=("Psychometric scale",),
                publisher="Assessment Archive",
            ),
            "10.11_test",
        ),
        (
            SourceCard(
                "c1",
                SourceType.LEGISLATION,
                title="U.S. Const.",
                legal_citation="art. I, § 3",
            ),
            "11.6",
        ),
        (
            SourceCard(
                "c2",
                SourceType.LEGISLATION,
                title="U.S. Const.",
                legal_citation="amend. XVIII",
                genre="repealed 1933",
                raw_source_type="constitution",
            ),
            "11.6",
        ),
        (
            SourceCard(
                "r1",
                SourceType.LEGISLATION,
                title="Harbour Safety Standards",
                legal_citation="45 C.F.R. § 82",
                published_date=PartialDate(year=2009),
            ),
            "11.7",
        ),
        (
            SourceCard(
                "r2",
                SourceType.LEGISLATION,
                title="Exec. Order No. 14,012",
                legal_citation="3 C.F.R. 412",
                published_date=PartialDate(year=2014),
            ),
            "11.7",
        ),
        (
            SourceCard(
                "r3",
                SourceType.LEGISLATION,
                title="Coastal Sensor Rule",
                legal_citation="80 Fed. Reg. 1234",
                published_date=PartialDate(year=2015, month=3, day=4),
                genre="to be codified at 29 C.F.R. pt. 620",
            ),
            "11.7",
        ),
        (
            SourceCard(
                "h1",
                SourceType.LEGISLATION,
                title="Harbour Telemetry Improvement Act",
                legal_citation="H.R. 2400, 118th Cong.",
                published_date=PartialDate(year=2023),
                genre="Unenacted bill",
            ),
            "11.8",
        ),
        (
            SourceCard(
                "h2",
                SourceType.LEGISLATION,
                title="Harbour Safety Reform: Modernizing Coastal Inspections",
                container_title="Committee on Maritime Affairs",
                legal_citation="114th Cong.",
                published_date=PartialDate(year=2016),
                authors=(Contributor(family="Ellis", given="Jordan"),),
                genre="Congressional hearing",
            ),
            "11.8",
        ),
    ],
)
def test_apa7_new_sections_auto_route_without_explicit_override(
    card: SourceCard,
    expected_section: str,
) -> None:
    assert resolve_apa_section(card) == expected_section


@pytest.mark.parametrize(
    ("card", "expected_section"),
    [
        (
            SourceCard(
                "n1",
                SourceType.JOURNAL_ARTICLE,
                title="Blood test and clinical trial validation for lab test panels",
                container_title="Clinical Pathology",
                genre="clinical trial",
            ),
            "10.1",
        ),
        (
            SourceCard(
                "n2",
                SourceType.SOFTWARE,
                title="PyUnit Runner",
                genre="software testing",
            ),
            "10.10_software",
        ),
        (
            SourceCard(
                "n3",
                SourceType.REPORT,
                title="National Greenhouse Gas Emissions Inventory",
                genre="emissions inventory",
            ),
            "10.4",
        ),
        (
            SourceCard(
                "n4",
                SourceType.REPORT,
                title="Hospital Blood Test Capacity Review",
                genre="lab test",
            ),
            "10.4",
        ),
        (
            SourceCard(
                "n5",
                SourceType.BOOK,
                title="A Guide to Psychological Testing and Scale Construction",
                publisher="Academic Press",
            ),
            "10.2",
        ),
        (
            SourceCard(
                "n6",
                SourceType.LEGISLATION,
                title="Equality Act 2010",
                legal_citation="c. 15",
                jurisdiction="UK",
            ),
            "11.5",
        ),
        (
            SourceCard(
                "n7",
                SourceType.LEGISLATION,
                title="Constitution Act 1982",
                legal_citation="c. 11",
                jurisdiction="Canada",
            ),
            "11.5",
        ),
    ],
)
def test_apa7_negative_guards_never_misroute_ordinary_sources(
    card: SourceCard,
    expected_section: str,
) -> None:
    assert resolve_apa_section(card) == expected_section


def test_harvard_au_government_publication_auto_routes_to_unsw_report() -> None:
    card = SourceCard(
        "gov1",
        SourceType.OTHER,
        authors=(Contributor(literal="Department of Health and Aged Care", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="National preventive health strategy",
        genre="Government publication",
        publisher="Commonwealth of Australia",
    )
    assert resolve_harvard_au_section(card) == "unsw_report"


@pytest.mark.parametrize(
    ("card", "expected_section"),
    [
        (
            SourceCard(
                "s1",
                SourceType.LEGISLATION,
                title="Climate Change (Scotland) Act 2009",
                legal_citation="asp 12",
                jurisdiction="Scotland",
            ),
            "G10.7a",
        ),
        (
            SourceCard(
                "s2",
                SourceType.LEGISLATION,
                title="Clean Air Regulations (Scotland) 2022",
                legal_citation="SSI 2022/45",
                jurisdiction="Scotland",
            ),
            "G10.7b",
        ),
        (
            SourceCard(
                "s3",
                SourceType.LEGISLATION,
                title="Climate Change Act (Northern Ireland) 2022",
                jurisdiction="Northern Ireland",
            ),
            "G10.8",
        ),
        (
            SourceCard(
                "s4",
                SourceType.LEGISLATION,
                title="Environment (Air Quality and Soundscapes) (Wales) Act 2024",
                legal_citation="asc 2",
                jurisdiction="Wales",
            ),
            "G10.9c",
        ),
        (
            SourceCard(
                "s5",
                SourceType.REPORT,
                authors=(Contributor(literal="Department for Transport", is_organisation=True),),
                published_date=PartialDate(year=2023),
                title="Decarbonising transport",
                genre="Command paper",
                report_number="CP 812",
            ),
            "G10.12",
        ),
        (
            SourceCard(
                "s6",
                SourceType.CASE_LAW,
                title="Google Spain SL v AEPD",
                legal_citation="Case C-131/12, ECLI:EU:C:2014:317",
                court="Court of Justice of the European Union",
                container_title="European Court Reports",
                published_date=PartialDate(year=2014),
            ),
            "G11.3",
        ),
        (
            SourceCard(
                "s7",
                SourceType.LEGISLATION,
                authors=(
                    Contributor(literal="United Nations General Assembly", is_organisation=True),
                ),
                published_date=PartialDate(year=2015),
                title="Transforming our world: the 2030 Agenda for Sustainable Development",
                legal_citation="A/RES/70/1",
                genre="United Nations resolution",
            ),
            "G12",
        ),
        (
            SourceCard(
                "s8",
                SourceType.LEGISLATION,
                title="Clean Air Act",
                legal_citation="42 U.S.C. § 7401",
                jurisdiction="US",
                published_date=PartialDate(year=1990),
            ),
            "G15",
        ),
        (
            SourceCard(
                "s9",
                SourceType.OTHER,
                authors=(Contributor(family="Patel", given="Asha"),),
                published_date=PartialDate(year=2023),
                title="Solar desalination membrane",
                genre="Patent",
                archive_id="GB2601234",
            ),
            "G17.2",
        ),
        (
            SourceCard(
                "s10",
                SourceType.OTHER,
                authors=(Contributor(literal="Ordnance Survey", is_organisation=True),),
                published_date=PartialDate(year=2024),
                title="Peak District South",
                genre="Online map",
                url="https://example.org/maps/peak-district",
                accessed_date=PartialDate(year=2025, month=2, day=1),
            ),
            "G18.2",
        ),
        (
            SourceCard(
                "s11",
                SourceType.OTHER,
                authors=(Contributor(family="Turner", given="J. M. W."),),
                published_date=PartialDate(year=1839),
                title="The Fighting Temeraire",
                genre="Painting",
                medium="Oil on canvas",
                publisher_place="National Gallery, London",
            ),
            "G19.2",
        ),
        (
            SourceCard(
                "s12",
                SourceType.OTHER,
                authors=(Contributor(family="Kaur", given="Simran"),),
                published_date=PartialDate(year=2023),
                title="Botanical sleeve design",
                genre="Body art",
                descriptors=("Tattoo",),
                url="https://example.org/art/tattoo-1",
                accessed_date=PartialDate(year=2025, month=1, day=10),
            ),
            "G19.18",
        ),
        (
            SourceCard(
                "s13",
                SourceType.OTHER,
                authors=(Contributor(literal="London Symphony Orchestra", is_organisation=True),),
                published_date=PartialDate(year=2024),
                title="Autumn Gala Concert",
                genre="Concert",
                publisher_place="Barbican Hall, London",
            ),
            "G20.1",
        ),
        (
            SourceCard(
                "s14",
                SourceType.AUDIOVISUAL,
                authors=(Contributor(family="Coltrane", given="Alice"),),
                published_date=PartialDate(year=1971),
                title="Journey in Satchidananda",
                genre="Music streaming",
                archive="Spotify",
                url="https://example.org/spotify/track-1",
                accessed_date=PartialDate(year=2025, month=2, day=3),
            ),
            "G21.3",
        ),
        (
            SourceCard(
                "s15",
                SourceType.OTHER,
                authors=(Contributor(literal="Metro Rail", is_organisation=True),),
                published_date=PartialDate(year=2024),
                title="Off-peak commuter pass",
                genre="Advertisement",
                descriptors=("Advertisement",),
            ),
            "G25.4",
        ),
        (
            SourceCard(
                "s16",
                SourceType.OTHER,
                published_date=PartialDate(year=1911),
                title="Margaret Davies",
                container_title="Census return for Cardiff, Glamorgan",
                genre="Census",
                archive_id="RG14/32104",
                publisher_place="The National Archives, Kew",
            ),
            "G27.3",
        ),
        (
            SourceCard(
                "s17",
                SourceType.OTHER,
                authors=(Contributor(family="Lovelace", given="Ada"),),
                published_date=PartialDate(year=1843),
                title="Letter to Charles Babbage",
                genre="Individual manuscript",
                archive="Add MS 37192",
                publisher_place="British Library, London",
            ),
            "G28.1",
        ),
        (
            SourceCard(
                "s18",
                SourceType.SOFTWARE,
                authors=(Contributor(literal="OpenAI", is_organisation=True),),
                published_date=PartialDate(year=2024, month=6, day=12),
                title="Write a Python binary search helper",
                genre="AI-generated code",
                url="https://example.org/share/code-1",
                accessed_date=PartialDate(year=2025, month=2, day=4),
            ),
            "G33.3b",
        ),
    ],
)
def test_ctr13_specialist_leaves_auto_route_without_ctr_section(
    card: SourceCard,
    expected_section: str,
) -> None:
    assert resolve_ctr_section(card) == expected_section


@pytest.mark.parametrize(
    ("card", "expected_section"),
    [
        (
            SourceCard(
                "ok_book",
                SourceType.BOOK,
                title="Patent Law and Innovation Systems",
                publisher="Oxford University Press",
            ),
            "G1.1",
        ),
        (
            SourceCard(
                "ok_art",
                SourceType.JOURNAL_ARTICLE,
                title="Clinical trials and blood test screening in primary care",
                container_title="BMJ",
            ),
            "G2.1",
        ),
        (
            SourceCard(
                "ok_rep",
                SourceType.REPORT,
                title="Annual Mobility Review",
                publisher="Transport Institute",
            ),
            "G9.3",
        ),
        (
            SourceCard(
                "ok_act",
                SourceType.LEGISLATION,
                title="Climate Change Act 2008",
                legal_citation="c. 27",
                jurisdiction="UK",
            ),
            "G10.5",
        ),
        (
            SourceCard(
                "ok_film",
                SourceType.AUDIOVISUAL,
                title="Moving Cities",
                genre="Film",
                publisher="Metro Films",
            ),
            "G22.3a",
        ),
        (
            SourceCard(
                "ok_sw",
                SourceType.SOFTWARE,
                title="Photo of pond with lotus flower",
                genre="Digital art",
                url="https://example.org/ai-art",
            ),
            "G23.2",
        ),
    ],
)
def test_ctr13_negative_guards_never_hijack_ordinary_sources(
    card: SourceCard,
    expected_section: str,
) -> None:
    assert resolve_ctr_section(card) == expected_section


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
def test_live_cli_mcp_and_ui_reflect_auto_routed_apa7_harvard_au_and_ctr13(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup_workspace(tmp_path / "routing_e2e_ws", monkeypatch, isolate_home=True)

    # 1. APA 7th: 10.11_test, 11.6, 11.7, 11.8 via MCP camp_cite(generate) + essay_ui_sources_state
    apa_sources: list[dict[str, Any]] = [
        {
            "source_id": "S1",
            "source_type": "other",
            "authors": ["Keller, M. R."],
            "year": "2022",
            "title": "Coastal Stress Inventory",
            "genre": "Measurement instrument",
            "archive_id": "CSI-40",
            "version": "2.0",
            "publisher": "Northbridge Assessment Press",
            "source_origin": "user_entered",
        },
        {
            "source_id": "S2",
            "source_type": "legislation",
            "title": "U.S. Const.",
            "legal_citation": "art. I, § 3",
            "genre": "Constitution",
            "source_origin": "user_entered",
        },
        {
            "source_id": "S3",
            "source_type": "legislation",
            "title": "Harbour Safety Standards",
            "legal_citation": "45 C.F.R. § 82",
            "year": "2009",
            "genre": "Administrative regulation",
            "source_origin": "user_entered",
        },
        {
            "source_id": "S4",
            "source_type": "legislation",
            "title": "Harbour Telemetry Improvement Act",
            "legal_citation": "H.R. 2400, 118th Cong.",
            "year": "2023",
            "genre": "Unenacted bill",
            "source_origin": "user_entered",
        },
    ]
    apa_mcp = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "apa7", "sources": apa_sources},
    )
    assert apa_mcp.is_error is False, apa_mcp
    assert isinstance(apa_mcp.structured_content, dict)
    apa_data = apa_mcp.structured_content["data"]
    assert apa_data["verdict"] == "ready"
    apa_cits = {c["source_id"]: c for c in apa_data["citations"]}
    apa_entries = {e["source_id"]: e["text"] for e in apa_data["entries"]}
    assert apa_cits["S1"]["section_rule_id"] == "10.11_test"
    assert apa_cits["S2"]["section_rule_id"] == "11.6"
    assert apa_cits["S3"]["section_rule_id"] == "11.7"
    assert apa_cits["S4"]["section_rule_id"] == "11.8"
    assert "(Constitution)" not in apa_entries["S2"]
    assert "(Administrative regulation)" not in apa_entries["S3"]
    assert "(Unenacted bill)" not in apa_entries["S4"]

    apa_ui = _save_ui_project(
        "APA6001-1",
        "apa7",
        (
            EvidenceRecord(
                source_id="S1",
                title="Coastal Stress Inventory",
                authors=("Keller, M. R.",),
                year="2022",
                source_type="other",
                genre="Measurement instrument",
                archive_id="CSI-40",
                version="2.0",
                publisher="Northbridge Assessment Press",
                source_origin="user_entered",
            ),
            EvidenceRecord(
                source_id="S2",
                title="U.S. Const.",
                authors=(),
                year="",
                source_type="legislation",
                legal_citation="art. I, § 3",
                genre="Constitution",
                source_origin="user_entered",
            ),
            EvidenceRecord(
                source_id="S3",
                title="Harbour Safety Standards",
                authors=(),
                year="2009",
                source_type="legislation",
                legal_citation="45 C.F.R. § 82",
                genre="Administrative regulation",
                source_origin="user_entered",
            ),
            EvidenceRecord(
                source_id="S4",
                title="Harbour Telemetry Improvement Act",
                authors=(),
                year="2023",
                source_type="legislation",
                legal_citation="H.R. 2400, 118th Cong.",
                genre="Unenacted bill",
                source_origin="user_entered",
            ),
        ),
    )
    assert apa_ui["S1"]["citation_section_rule_id"] == "10.11_test"
    assert apa_ui["S2"]["citation_section_rule_id"] == "11.6"
    assert apa_ui["S3"]["citation_section_rule_id"] == "11.7"
    assert apa_ui["S4"]["citation_section_rule_id"] == "11.8"
    assert all(apa_ui[sid]["citation_verdict"] == "ready" for sid in ("S1", "S2", "S3", "S4"))

    # 2. Harvard AU: official government publication auto-routes to unsw_report (not agps6_other)
    au_mcp = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "harvard_au",
            "sources": [
                {
                    "source_id": "S1",
                    "source_type": "other",
                    "authors": ["Department of Health and Aged Care"],
                    "year": "2024",
                    "title": "National preventive health strategy",
                    "genre": "Government publication",
                    "publisher": "Commonwealth of Australia",
                    "source_origin": "user_entered",
                }
            ],
        },
    )
    assert au_mcp.is_error is False, au_mcp
    assert isinstance(au_mcp.structured_content, dict)
    au_data = au_mcp.structured_content["data"]
    assert au_data["verdict"] == "ready"
    assert au_data["citations"][0]["section_rule_id"] == "unsw_report"

    au_ui = _save_ui_project(
        "HAU6001-1",
        "harvard_au",
        (
            EvidenceRecord(
                source_id="S1",
                title="National preventive health strategy",
                authors=("Department of Health and Aged Care",),
                year="2024",
                source_type="other",
                genre="Government publication",
                publisher="Commonwealth of Australia",
                source_origin="user_entered",
            ),
        ),
    )
    assert au_ui["S1"]["citation_section_rule_id"] == "unsw_report"
    assert au_ui["S1"]["citation_verdict"] == "ready"

    # 3. CTR13: representative v0.6.1 specialist leaves end-to-end via MCP + essay_ui_sources_state
    ctr_cases: list[tuple[str, str, dict[str, Any], EvidenceRecord]] = [
        (
            "S1",
            "G10.7a",
            {
                "source_id": "S1",
                "source_type": "legislation",
                "title": "Climate Change (Scotland) Act 2009",
                "legal_citation": "asp 12",
                "jurisdiction": "Scotland",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S1",
                title="Climate Change (Scotland) Act 2009",
                authors=(),
                year="",
                source_type="legislation",
                legal_citation="asp 12",
                jurisdiction="Scotland",
                source_origin="user_entered",
            ),
        ),
        (
            "S2",
            "G12",
            {
                "source_id": "S2",
                "source_type": "legislation",
                "authors": ["United Nations General Assembly"],
                "year": "2015",
                "title": "Transforming our world",
                "legal_citation": "A/RES/70/1",
                "genre": "United Nations resolution",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S2",
                title="Transforming our world",
                authors=("United Nations General Assembly",),
                year="2015",
                source_type="legislation",
                legal_citation="A/RES/70/1",
                genre="United Nations resolution",
                source_origin="user_entered",
            ),
        ),
        (
            "S3",
            "G15",
            {
                "source_id": "S3",
                "source_type": "legislation",
                "title": "Clean Air Act",
                "legal_citation": "42 U.S.C. § 7401",
                "jurisdiction": "US",
                "year": "1990",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S3",
                title="Clean Air Act",
                authors=(),
                year="1990",
                source_type="legislation",
                legal_citation="42 U.S.C. § 7401",
                jurisdiction="US",
                source_origin="user_entered",
            ),
        ),
        (
            "S4",
            "G17.2",
            {
                "source_id": "S4",
                "source_type": "other",
                "authors": ["Patel, Asha"],
                "year": "2023",
                "title": "Solar desalination membrane",
                "genre": "Patent",
                "archive_id": "GB2601234",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S4",
                title="Solar desalination membrane",
                authors=("Patel, Asha",),
                year="2023",
                source_type="other",
                genre="Patent",
                archive_id="GB2601234",
                source_origin="user_entered",
            ),
        ),
        (
            "S5",
            "G18.2",
            {
                "source_id": "S5",
                "source_type": "other",
                "authors": ["Ordnance Survey"],
                "year": "2024",
                "title": "Peak District South",
                "genre": "Online map",
                "url": "https://example.org/maps/peak-district",
                "accessed": "1 February 2025",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S5",
                title="Peak District South",
                authors=("Ordnance Survey",),
                year="2024",
                source_type="other",
                genre="Online map",
                url="https://example.org/maps/peak-district",
                accessed="1 February 2025",
                source_origin="user_entered",
            ),
        ),
        (
            "S6",
            "G19.2",
            {
                "source_id": "S6",
                "source_type": "other",
                "authors": ["Turner, J. M. W."],
                "year": "1839",
                "title": "The Fighting Temeraire",
                "genre": "Painting",
                "place": "National Gallery, London",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S6",
                title="The Fighting Temeraire",
                authors=("Turner, J. M. W.",),
                year="1839",
                source_type="other",
                genre="Painting",
                place="National Gallery, London",
                source_origin="user_entered",
            ),
        ),
        (
            "S7",
            "G19.18",
            {
                "source_id": "S7",
                "source_type": "other",
                "authors": ["Kaur, Simran"],
                "year": "2023",
                "title": "Botanical sleeve design",
                "genre": "Body art",
                "descriptors": ["Tattoo"],
                "url": "https://example.org/art/tattoo-1",
                "accessed": "10 January 2025",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S7",
                title="Botanical sleeve design",
                authors=("Kaur, Simran",),
                year="2023",
                source_type="other",
                genre="Body art",
                descriptors=("Tattoo",),
                url="https://example.org/art/tattoo-1",
                accessed="10 January 2025",
                source_origin="user_entered",
            ),
        ),
        (
            "S8",
            "G20.1",
            {
                "source_id": "S8",
                "source_type": "other",
                "authors": ["London Symphony Orchestra"],
                "year": "2024",
                "title": "Autumn Gala Concert",
                "genre": "Concert",
                "place": "Barbican Hall, London",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S8",
                title="Autumn Gala Concert",
                authors=("London Symphony Orchestra",),
                year="2024",
                source_type="other",
                genre="Concert",
                place="Barbican Hall, London",
                source_origin="user_entered",
            ),
        ),
        (
            "S9",
            "G21.3",
            {
                "source_id": "S9",
                "source_type": "audiovisual",
                "authors": ["Coltrane, Alice"],
                "year": "1971",
                "title": "Journey in Satchidananda",
                "genre": "Music streaming",
                "archive": "Spotify",
                "url": "https://example.org/spotify/track-1",
                "accessed": "3 February 2025",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S9",
                title="Journey in Satchidananda",
                authors=("Coltrane, Alice",),
                year="1971",
                source_type="audiovisual",
                genre="Music streaming",
                archive="Spotify",
                url="https://example.org/spotify/track-1",
                accessed="3 February 2025",
                source_origin="user_entered",
            ),
        ),
        (
            "S10",
            "G25.4",
            {
                "source_id": "S10",
                "source_type": "other",
                "authors": ["Metro Rail"],
                "year": "2024",
                "title": "Off-peak commuter pass",
                "genre": "Advertisement",
                "descriptors": ["Advertisement"],
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S10",
                title="Off-peak commuter pass",
                authors=("Metro Rail",),
                year="2024",
                source_type="other",
                genre="Advertisement",
                descriptors=("Advertisement",),
                source_origin="user_entered",
            ),
        ),
        (
            "S11",
            "G27.3",
            {
                "source_id": "S11",
                "source_type": "other",
                "year": "1911",
                "title": "Margaret Davies",
                "journal": "Census return for Cardiff, Glamorgan",
                "genre": "Census",
                "archive_id": "RG14/32104",
                "place": "The National Archives, Kew",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S11",
                title="Margaret Davies",
                authors=(),
                year="1911",
                journal="Census return for Cardiff, Glamorgan",
                source_type="other",
                genre="Census",
                archive_id="RG14/32104",
                place="The National Archives, Kew",
                source_origin="user_entered",
            ),
        ),
        (
            "S12",
            "G28.1",
            {
                "source_id": "S12",
                "source_type": "other",
                "authors": ["Lovelace, Ada"],
                "year": "1843",
                "title": "Letter to Charles Babbage",
                "genre": "Individual manuscript",
                "archive": "Add MS 37192",
                "place": "British Library, London",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S12",
                title="Letter to Charles Babbage",
                authors=("Lovelace, Ada",),
                year="1843",
                source_type="other",
                genre="Individual manuscript",
                archive="Add MS 37192",
                place="British Library, London",
                source_origin="user_entered",
            ),
        ),
        (
            "S13",
            "G33.3b",
            {
                "source_id": "S13",
                "source_type": "software",
                "authors": ["OpenAI"],
                "published_date": "2024-06-12",
                "title": "Write a Python binary search helper",
                "genre": "AI-generated code",
                "url": "https://example.org/share/code-1",
                "accessed": "4 February 2025",
                "source_origin": "user_entered",
            },
            EvidenceRecord(
                source_id="S13",
                title="Write a Python binary search helper",
                authors=("OpenAI",),
                year="2024",
                published_date="2024-06-12",
                source_type="software",
                genre="AI-generated code",
                url="https://example.org/share/code-1",
                accessed="4 February 2025",
                source_origin="user_entered",
            ),
        ),
    ]

    ctr_mcp = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "harvard_ctr",
            "sources": [src for _, _, src, _ in ctr_cases],
        },
    )
    assert ctr_mcp.is_error is False, ctr_mcp
    assert isinstance(ctr_mcp.structured_content, dict)
    ctr_data = ctr_mcp.structured_content["data"]
    assert ctr_data["verdict"] == "ready", ctr_data
    ctr_cits = {c["source_id"]: c for c in ctr_data["citations"]}
    for sid, expected_rule, _, _ in ctr_cases:
        assert ctr_cits[sid]["section_rule_id"] == expected_rule
        assert ctr_cits[sid]["verdict"] == "ready"
        assert not any(
            d["code"] in {"UNSUPPORTED_SECTION", "INVALID_VALUE", "GENERIC_FALLBACK_USED"}
            for d in ctr_cits[sid]["diagnostics"]
        ), (sid, ctr_cits[sid]["diagnostics"])

    ctr_ui = _save_ui_project(
        "CTR6001-1",
        "harvard_ctr",
        tuple(rec for _, _, _, rec in ctr_cases),
    )
    for sid, expected_rule, _, _ in ctr_cases:
        assert ctr_ui[sid]["citation_section_rule_id"] == expected_rule
        assert ctr_ui[sid]["citation_verdict"] == "ready"


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
def test_camp_cite_generate_direct_apa_and_ctr_no_fake_fallback() -> None:
    res = camp_cite.generate(
        [
            SourceCard(
                "p1",
                SourceType.OTHER,
                authors=(Contributor(family="Patel", given="Asha"),),
                published_date=PartialDate(year=2023),
                title="Solar desalination membrane",
                raw_source_type="patent",
                archive_id="GB2601234",
            )
        ],
        style_id="harvard_ctr",
    )
    assert res.verdict == "ready"
    assert res.citations[0].section_rule_id == "G17.2"
    assert not any(d.code == "GENERIC_FALLBACK_USED" for d in res.diagnostics)


@pytest.mark.skipif(not _has_live_cli(), reason="camp-cite-cli binary unavailable")
def test_all_133_ctr13_specialist_leaves_auto_route_and_validate_ready_with_live_cli() -> None:
    from camp_cite.styles.harvard_ctr._lean_specialist_raw_types import EXACT_RAW_TYPE_SECTIONS

    seen: dict[str, str] = {}
    for raw_tok, sec in EXACT_RAW_TYPE_SECTIONS.items():
        if sec not in seen:
            seen[sec] = raw_tok
    assert len(seen) == 133

    cards: list[tuple[str, SourceCard]] = []
    for idx, (sec, raw_tok) in enumerate(sorted(seen.items()), 1):
        authors = (
            ()
            if sec in {"G19.6c", "G19.13a", "G27.1", "G27.3"}
            else (Contributor(family=f"Author{idx}", given="Alex"),)
        )
        url = "" if sec in {"G19.6a", "G28.1", "G28.2", "G1.11"} else "https://example.org/item"
        card = SourceCard(
            source_id=f"R{idx}",
            source_type=SourceType.OTHER,
            raw_source_type=raw_tok,
            authors=authors,
            published_date=PartialDate(year=2024, month=5, day=10),
            title="Sample Specialist Source",
            container_title="Sample Host Publication",
            publisher="Sample Publisher",
            publisher_place="London",
            conference_location="Manchester",
            archive="Sample Archive",
            archive_id="REF-123",
            report_number="DOC-456",
            legal_citation="123 U.S.C. 456",
            medium="Print",
            recipient="J. Doe",
            description="Sample Reviewed Work",
            descriptors=("Sample Tag",),
            url=url,
            accessed_date=PartialDate(year=2025, month=2, day=1),
        )
        assert resolve_ctr_section(card) == sec
        cards.append((sec, card))

    res = camp_cite.generate([c for _, c in cards], style_id="harvard_ctr")
    assert res.verdict == "ready", res.diagnostics
    by_id = {c.source_id: c for c in res.citations}
    for sec, card in cards:
        cit = by_id[card.source_id]
        assert cit.section_rule_id == sec
        assert cit.verdict == "ready", (sec, cit.diagnostics)
        assert not any(
            d.code in {"UNSUPPORTED_SECTION", "INVALID_VALUE", "GENERIC_FALLBACK_USED"}
            for d in cit.diagnostics
        ), (sec, cit.diagnostics)
