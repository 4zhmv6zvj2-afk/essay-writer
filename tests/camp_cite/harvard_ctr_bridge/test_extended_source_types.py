"""Comprehensive tests for all 8 extended source types across APA 7th, Harvard CTR, and Essay Writer."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    TextDraftInput,
    check,
    convert,
    generate,
    get_style,
    mapping_to_source_card,
    normalize_handle,
    normalize_jurisdiction,
    normalize_source_type,
    parse_locator,
    source_card_to_mapping,
)
from camp_cite.styles.apa7 import CORE_SUPPORTED_SOURCE_TYPES, RESERVED_SOURCE_TYPES, Apa7Plugin
from camp_cite.styles.harvard_ctr import runs_for_saved_line, style_reference_line
from essay_writer.citations.camp_cite_adapter import evidence_record_to_source_card
from essay_writer.domain.ir import (
    AssignmentContract,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    RubricRow,
    WordBand,
)
from essay_writer.domain.manuscript_codec import is_non_page_locator
from essay_writer.engine.gates import evidence_to_word_sources
from essay_writer.engine.word_import import import_edited_word_manuscript
from essay_writer.mcp.tool_camp_cite import handle_camp_cite
from essay_writer.word.render import render_word


def _italic_spans(runs: tuple[Any, ...]) -> list[str]:
    return [r.text for r in runs if r.italic]


# ---------------------------------------------------------------------------
# 1. Model, Coercion, & Lossless Round-Trip across all 17 SourceTypes
# ---------------------------------------------------------------------------


def test_all_17_source_types_registered_and_no_reserved_left() -> None:
    assert len(SourceType) == 17
    assert SourceType.SOCIAL_MEDIA == "social_media"
    assert RESERVED_SOURCE_TYPES == frozenset()
    assert CORE_SUPPORTED_SOURCE_TYPES == frozenset(SourceType)


def test_csl_post_never_aliases_to_social_media() -> None:
    assert normalize_source_type("post") == SourceType.WEBPAGE
    assert normalize_source_type("post-weblog") == SourceType.WEBPAGE
    assert normalize_source_type("blog") == SourceType.WEBPAGE
    assert normalize_source_type("social_media") == SourceType.SOCIAL_MEDIA
    assert normalize_source_type("social-media") == SourceType.SOCIAL_MEDIA
    assert normalize_source_type("tweet") == SourceType.SOCIAL_MEDIA


def test_handle_and_jurisdiction_normalization() -> None:
    assert normalize_handle("@WHO") == "@WHO"
    assert normalize_handle("@@WHO") == "@WHO"
    assert normalize_handle("WHO") == "@WHO"
    assert normalize_handle("[@WHO]") == "@WHO"
    assert normalize_handle("u/researcher") == "u/researcher"
    assert normalize_handle("r/science") == "r/science"
    assert normalize_jurisdiction("GB") == "UK"
    assert normalize_jurisdiction("United Kingdom") == "UK"
    assert normalize_jurisdiction("PRC") == "CN"
    assert normalize_jurisdiction("Hong Kong SAR") == "HK"
    assert normalize_jurisdiction("Australia") == "AU"
    assert normalize_jurisdiction("United States") == "US"
    assert normalize_jurisdiction("European Union") == "EU"
    assert normalize_jurisdiction("Singapore") == "Singapore"


@pytest.mark.parametrize("stype", list(SourceType))
def test_source_card_mapping_lossless_roundtrip_all_17_types(stype: SourceType) -> None:
    card = SourceCard(
        source_id=f"S_{stype.value}",
        source_type=stype,
        language="en-GB",
        authors=(
            Contributor(
                family="Berg",
                given="Anna",
                non_dropping_particle="van der",
                suffix="Jr.",
            ),
            Contributor(
                literal="World Health Organization",
                is_organisation=True,
                organisation_abbreviation="WHO",
                parent_organisation="United Nations",
            ),
        ),
        editors=(Contributor(family="Editor", given="Jane", role="editor"),),
        translators=(Contributor(family="Trans", given="John", role="translator"),),
        other_contributors=(
            Contributor(family="Nolan", given="Christopher", role="director"),
            Contributor(family="Thomas", given="Emma", role="executive_producer"),
        ),
        has_et_al=False,
        published_date=PartialDate(year=2024, month=5, day=14, end_day=16, status="published"),
        accessed_date=PartialDate(year=2025, month=3, day=20, raw="20 March 2025"),
        original_date=PartialDate(year=1999),
        is_dynamic_web=True,
        title="Primary Title",
        subtitle="Secondary Subtitle",
        original_title="Original Work Title",
        short_title="Short Title",
        container_title="Container Name",
        container_title_short="Cont. Name",
        collection_title="Series Name",
        volume_title="Vol Title",
        title_casing="raw",
        volume="12",
        issue="3",
        supplement="1",
        pages="10-25",
        article_number="e100",
        edition="2nd",
        publisher="Academic Press",
        publisher_place="London",
        institution="University of Oxford",
        genre="Custom genre",
        report_number="ISO 45001:2018",
        version="2.1",
        archive="ICPSR",
        archive_id="ICPSR 36966",
        conference_name="Annual Summit",
        conference_location="London, UK",
        conference_date=PartialDate(year=2024, month=7, day=14, end_day=18),
        handle="@WHO",
        descriptors=("Image attached", "Post"),
        translated_title="English Gloss",
        part_label="Season 1, Episode 1",
        jurisdiction="UK",
        legal_citation="c. 15",
        court="Supreme Court",
        doi="10.1000/xyz",
        url="https://example.org/resource",
        isbn="978-0-00-000000-0",
        issn="1234-5678",
        pmid="12345",
        pmcid="PMC12345",
        arxiv_id="2405.00001",
    )
    mapping = source_card_to_mapping(card)
    rebuilt = mapping_to_source_card(mapping)
    assert rebuilt == card


def test_evidence_record_extended_fields_roundtrip_and_empty_title_for_legal() -> None:
    rec = EvidenceRecord(
        source_id="S1",
        title="",
        authors=(),
        year="2019",
        source_type="case_law",
        short_title="Miller",
        handle="@uksupremecourt",
        descriptors=("Judgment",),
        translated_title="Miller II",
        part_label="Para 41",
        jurisdiction="UK",
        legal_citation="[2019] UKSC 41",
        court="Supreme Court",
        archive_id="BAILII-41",
        conference_name="Public Law Symposium",
        conference_location="London",
        conference_date="2020-07-14/2020-07-16",
        other_contributors=(("Hale, Brenda", "judge"),),
    )
    d = rec.to_dict()
    assert d["other_contributors"] == [{"name": "Hale, Brenda", "role": "judge"}]
    assert d["conference_date"] == "2020-07-14/2020-07-16"
    reloaded = EvidenceRecord.from_dict(d)
    assert reloaded == rec

    card = evidence_record_to_source_card(reloaded)
    assert card.source_type == SourceType.CASE_LAW
    assert card.legal_citation == "[2019] UKSC 41"
    assert card.other_contributors[0].role == "judge"
    assert card.conference_date == PartialDate(
        year=2020,
        month=7,
        day=14,
        end_year=2020,
        end_month=7,
        end_day=16,
        raw="2020-07-14/2020-07-16",
    )

    with pytest.raises(ValueError, match="title"):
        EvidenceRecord(source_id="S2", title="", authors=("Smith, J.",), year="2020")


# ---------------------------------------------------------------------------
# 2. Software & Generative AI (APA Sept 2025 + §10.10 & CTR 12th ed.)
# ---------------------------------------------------------------------------


def test_software_ai_chat_general_tool_and_spss_both_styles() -> None:
    ai_chat = SourceCard(
        source_id="ai1",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="Anthropic", is_organisation=True),),
        published_date=PartialDate(year=2025, month=3, day=14),
        title="Summary of qualitative coding themes",
        container_title="Claude Sonnet 4",
        genre="Generative AI chat",
        url="https://example.org/share/chat1",
        accessed_date=PartialDate(year=2025, month=3, day=15, raw="15 March 2025"),
    )
    ai_tool = SourceCard(
        source_id="ai2",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="OpenAI", is_organisation=True),),
        published_date=PartialDate(year=2025),
        title="ChatGPT",
        genre="Large language model",
        publisher="OpenAI",
        url="https://example.org/chatgpt",
        accessed_date=PartialDate(year=2025, month=3, day=15, raw="15 March 2025"),
    )
    spss = SourceCard(
        source_id="sw1",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="IBM Corp.", is_organisation=True),),
        published_date=PartialDate(year=2023),
        title="IBM SPSS Statistics",
        version="29",
        genre="Computer software",
        publisher="IBM Corp.",
        doi="10.1000/spss29",
        url="https://example.org/spss",
        accessed_date=PartialDate(year=2025, month=3, day=15, raw="15 March 2025"),
    )

    res_apa = generate((ai_chat, ai_tool, spss), style_id="apa7")
    by_apa = {e.source_id: e for e in res_apa.entries}
    assert (
        by_apa["ai1"].text
        == "Anthropic. (2025, March 14). Summary of qualitative coding themes [Generative AI chat]. Claude Sonnet 4. https://example.org/share/chat1"
    )
    assert _italic_spans(by_apa["ai1"].runs) == ["Summary of qualitative coding themes"]
    assert (
        by_apa["ai2"].text
        == "OpenAI. (2025). ChatGPT [Large language model]. https://example.org/chatgpt"
    )
    assert "Version" not in by_apa["ai2"].text
    assert (
        by_apa["sw1"].text
        == "IBM Corp. (2023). IBM SPSS Statistics (Version 29) [Computer software]. https://doi.org/10.1000/spss29"
    )

    res_ctr = generate((ai_chat, ai_tool, spss), style_id="harvard_ctr")
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    assert (
        by_ctr["ai1"].text
        == "Anthropic (2025) AI-generated text with prompt 'Summary of qualitative coding themes', 14 March. Available at: https://example.org/share/chat1 (Accessed: 15 March 2025)."
    )
    assert (
        by_ctr["ai2"].text
        == "OpenAI (2025) ChatGPT [Large language model]. OpenAI. Available at: https://example.org/chatgpt (Accessed: 15 March 2025)."
    )
    assert _italic_spans(by_ctr["ai2"].runs) == ["ChatGPT"]
    assert (
        by_ctr["sw1"].text
        == "IBM Corp. (2023) IBM SPSS Statistics (Version 29) [Computer program]. IBM Corp. Available at: https://doi.org/10.1000/spss29"
    )
    assert "Accessed:" not in by_ctr["sw1"].text


# ---------------------------------------------------------------------------
# 3. Social Media (APA §10.15 & CTR G26.2)
# ---------------------------------------------------------------------------


def test_social_media_apa_and_ctr_rules() -> None:
    who_post = SourceCard(
        source_id="sm1",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(literal="World Health Organization", is_organisation=True),),
        handle="@WHO",
        published_date=PartialDate(year=2024, month=5, day=14),
        title="Global immunization update #VaccinesWork \U0001f489",
        descriptors=("Image attached", "Post"),
        genre="Post",  # duplicate must be deduplicated!
        container_title="X",
        url="https://example.org/WHO/status/1",
        accessed_date=PartialDate(year=2024, month=6, day=1, raw="1 June 2024"),
    )
    reddit_only = SourceCard(
        source_id="sm2",
        source_type=SourceType.SOCIAL_MEDIA,
        handle="u/policy_analyst",
        published_date=PartialDate(year=2024, month=8, day=2),
        title="Summary of UK Housing Data #Housing",
        container_title="Reddit",
        url="https://example.org/r/ukpolitics/1",
        accessed_date=PartialDate(year=2024, month=8, day=10, raw="10 August 2024"),
    )
    handle_only = SourceCard(
        source_id="sm3",
        source_type=SourceType.SOCIAL_MEDIA,
        handle="@climatelab",
        published_date=PartialDate(year=2024, month=4, day=1),
        title="New satellite CO2 dataset is live",
        container_title="Instagram",
        is_dynamic_web=True,
        url="https://example.org/climatelab",
        accessed_date=PartialDate(year=2024, month=5, day=14),
    )

    res_apa = generate((who_post, reddit_only, handle_only), style_id="apa7")
    by_apa = {e.source_id: e for e in res_apa.entries}
    cites_apa = {c.source_id: c for c in res_apa.citations}

    # Period AFTER [@WHO].; exact post casing & hashtag preserved; emoji NOT italicized; [Post] deduplicated!
    assert (
        by_apa["sm1"].text
        == "World Health Organization [@WHO]. (2024, May 14). Global immunization update #VaccinesWork \U0001f489 [Image attached] [Post]. X. https://example.org/WHO/status/1"
    )
    assert "\U0001f489" not in "".join(_italic_spans(by_apa["sm1"].runs))
    assert "#VaccinesWork" in "".join(_italic_spans(by_apa["sm1"].runs))
    assert "[Post] [Post]" not in by_apa["sm1"].text
    assert cites_apa["sm1"].parenthetical == "(World Health Organization, 2024)"

    # Reddit u/ preserved without @; handle-only has NO brackets
    assert by_apa["sm2"].text.startswith("u/policy_analyst. (2024, August 2).")
    assert cites_apa["sm2"].parenthetical == "(u/policy_analyst, 2024)"
    assert by_apa["sm3"].text.startswith("@climatelab. (2024, April 1).")
    assert "Retrieved May 14, 2024, from https://example.org/climatelab" in by_apa["sm3"].text
    assert cites_apa["sm3"].parenthetical == "(@climatelab, 2024)"

    # CTR G26.2: single-quoted post + roman [Platform] + Day Month
    res_ctr = generate((who_post, reddit_only), style_id="harvard_ctr")
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    assert (
        by_ctr["sm1"].text
        == "World Health Organization (2024) 'Global immunization update #VaccinesWork \U0001f489' [X] 14 May. Available at: https://example.org/WHO/status/1 (Accessed: 1 June 2024)."
    )
    assert _italic_spans(by_ctr["sm1"].runs) == []
    assert by_ctr["sm2"].text.startswith(
        "u/policy_analyst (2024) 'Summary of UK housing data #Housing' [Reddit] 2 August."
    )

    # Saved-line re-styler keeps social media lines roman
    saved = runs_for_saved_line(by_ctr["sm1"].text)
    assert _italic_spans(saved.runs) == []


# ---------------------------------------------------------------------------
# 4. Audiovisual (Films, TV Episodes, Podcasts, YouTube Videos)
# ---------------------------------------------------------------------------


def test_audiovisual_apa_and_ctr_rules() -> None:
    film = SourceCard(
        source_id="av1",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Bong", given="Joon-Ho", role="director"),),
        published_date=PartialDate(year=2019),
        title="Gisaengchung",
        translated_title="Parasite",
        genre="Film",
        publisher_place="Seoul",
        publisher="Barunson E&A",
    )
    co_directors = SourceCard(
        source_id="av2",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(
            Contributor(family="Coen", given="Joel", role="director"),
            Contributor(family="Coen", given="Ethan", role="director"),
        ),
        published_date=PartialDate(year=1996),
        title="Fargo",
        genre="Film",
        publisher="PolyGram Filmed Entertainment",
    )
    tv_ep = SourceCard(
        source_id="av3",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(
            Contributor(family="Favreau", given="Jon", role="writer"),
            Contributor(family="Filoni", given="Dave", role="director"),
            Contributor(family="Favreau", given="Jon", role="executive_producer"),
        ),
        published_date=PartialDate(year=2019, month=11, day=12),
        title="Chapter 1: The Mandalorian",
        title_casing="sentence",
        part_label="Season 1, Episode 1",
        genre="TV series episode",
        container_title="The Mandalorian",
        field_provenance={"container_title": "parsed_reference"},
        publisher="Lucasfilm",
    )
    podcast_ep = SourceCard(
        source_id="av4",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Vedantam", given="Shankar", role="host"),),
        published_date=PartialDate(year=2024, month=5, day=14),
        title="The hidden brain",
        part_label="No. 443",
        genre="Audio podcast episode",
        container_title="Hidden Brain",
        publisher="NPR",
        url="https://example.org/hidden-brain/443",
        accessed_date=PartialDate(year=2024, month=6, day=1, raw="1 June 2024"),
    )

    res_apa = generate((film, co_directors, tv_ep, podcast_ep), style_id="apa7")
    by_apa = {e.source_id: e for e in res_apa.entries}
    assert (
        by_apa["av1"].text
        == "Bong, J.-H. (Director). (2019). Gisaengchung [Parasite] [Film]. Barunson E&A."
    )
    assert _italic_spans(by_apa["av1"].runs) == ["Gisaengchung"]
    assert by_apa["av2"].text.startswith("Coen, J., & Coen, E. (Directors). (1996).")
    assert (
        by_apa["av3"].text
        == "Favreau, J. (Writer), & Filoni, D. (Director). (2019, November 12). Chapter 1: The Mandalorian (Season 1, Episode 1) [TV series episode]. In J. Favreau (Executive Producer), The Mandalorian. Lucasfilm."
    )
    assert _italic_spans(by_apa["av3"].runs) == ["The Mandalorian"]
    assert (
        by_apa["av4"].text
        == "Vedantam, S. (Host). (2024, May 14). The hidden brain (No. 443) [Audio podcast episode]. In Hidden brain. NPR. https://example.org/hidden-brain/443"
    )
    assert _italic_spans(by_apa["av4"].runs) == ["Hidden brain"]

    # Timestamp locator in APA
    apa_plugin = get_style("apa7")
    plan = apa_plugin.plan_document((film,))
    c_ts = CitationCluster(
        "o1", "parenthetical", (CitationItem("av1", parse_locator("01:12:05")),), 0
    )
    assert apa_plugin.render_cluster(c_ts, plan).inline_text == "(Bong, 2019, 01:12:05)"

    # CTR: Film is title-led, sorted by title, italicized in text; Podcast combines Series: Episode
    res_ctr = generate((film, podcast_ep), style_id="harvard_ctr")
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    cites_ctr = {c.source_id: c for c in res_ctr.citations}
    assert (
        by_ctr["av1"].text
        == "Gisaengchung (2019) Directed by J.-H. Bong. [Feature film]. Barunson E&A."
    )
    assert _italic_spans(by_ctr["av1"].runs) == ["Gisaengchung"]
    assert cites_ctr["av1"].parenthetical == "(Gisaengchung, 2019)"
    assert _italic_spans(cites_ctr["av1"].parenthetical_runs) == ["Gisaengchung"]
    assert (
        by_ctr["av4"].text
        == "Vedantam, S. (2024) The hidden brain [Podcast]. 14 May. Available at: https://example.org/hidden-brain/443 (Accessed: 1 June 2024)."
    )
    assert _italic_spans(by_ctr["av4"].runs) == ["The hidden brain"]


# ---------------------------------------------------------------------------
# 5. Legislation & Case Law across UK, HK, CN, AU, US, EU
# ---------------------------------------------------------------------------


def test_legislation_all_6_jurisdictions_apa_and_ctr() -> None:
    uk = SourceCard(
        source_id="uk_act",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        jurisdiction="UK",
        published_date=PartialDate(year=2010),
        url="https://example.org/ukpga/2010/15",
        accessed_date=PartialDate(year=2025, month=3, day=1, raw="1 March 2025"),
    )
    hk = SourceCard(
        source_id="hk_ord",
        source_type=SourceType.LEGISLATION,
        title="Personal Data (Privacy) Ordinance",
        legal_citation="Cap. 486",
        jurisdiction="HK",
        url="https://example.org/hk/cap486",
        accessed_date=PartialDate(year=2025, month=3, day=1, raw="1 March 2025"),
    )
    cn = SourceCard(
        source_id="cn_law",
        source_type=SourceType.LEGISLATION,
        title="Personal Information Protection Law of the People's Republic of China",
        translated_title="中华人民共和国个人信息保护法",
        legal_citation="Order No. 91",
        jurisdiction="CN",
        published_date=PartialDate(year=2021),
        url="https://example.org/cn/pipl",
    )
    au = SourceCard(
        source_id="au_act",
        source_type=SourceType.LEGISLATION,
        title="Privacy Act 1988",
        legal_citation="(Cth)",
        jurisdiction="AU",
        published_date=PartialDate(year=1988),
        url="https://example.org/au/privacy1988",
    )
    us = SourceCard(
        source_id="us_act",
        source_type=SourceType.LEGISLATION,
        title="Americans With Disabilities Act of 1990",
        short_title="Americans With Disabilities Act",
        legal_citation="42 U.S.C. § 12101 et seq.",
        jurisdiction="US",
        published_date=PartialDate(year=1990),
    )
    eu = SourceCard(
        source_id="eu_reg",
        source_type=SourceType.LEGISLATION,
        title="Regulation (EU) 2016/679",
        jurisdiction="EU",
        published_date=PartialDate(year=2016),
        url="https://example.org/eu/gdpr",
    )

    res_apa = generate((uk, hk, cn, au, us, eu), style_id="apa7")
    by_apa = {e.source_id: e for e in res_apa.entries}
    cites_apa = {c.source_id: c for c in res_apa.citations}

    # Roman references, no duplicated years, no n.d. on consolidated HK Cap. 486, no unsolicited (UK)/(HK)
    assert by_apa["uk_act"].text == "Equality Act 2010, c. 15. https://example.org/ukpga/2010/15"
    assert _italic_spans(by_apa["uk_act"].runs) == []
    assert (
        by_apa["hk_ord"].text
        == "Personal Data (Privacy) Ordinance, Cap. 486. https://example.org/hk/cap486"
    )
    assert "n.d." not in by_apa["hk_ord"].text
    assert (
        by_apa["cn_law"].text
        == "Personal Information Protection Law of the People's Republic of China [中华人民共和国个人信息保护法], Order No. 91 (2021). https://example.org/cn/pipl"
    )
    assert by_apa["au_act"].text == "Privacy Act 1988 (Cth). https://example.org/au/privacy1988"
    assert "((Cth))" not in by_apa["au_act"].text
    assert (
        by_apa["us_act"].text
        == "Americans With Disabilities Act of 1990, 42 U.S.C. § 12101 et seq. (1990)."
    )
    assert by_apa["eu_reg"].text == "Regulation (EU) 2016/679. https://example.org/eu/gdpr"
    assert cites_apa["uk_act"].parenthetical == "(Equality Act 2010)"
    assert cites_apa["hk_ord"].parenthetical == "(Personal Data (Privacy) Ordinance)"
    assert cites_apa["us_act"].parenthetical == "(Americans With Disabilities Act, 1990)"
    assert _italic_spans(cites_apa["uk_act"].parenthetical_runs) == []

    # CTR 12th ed. legislation: italicized Acts & in-text without duplicate year
    res_ctr = generate((uk, hk, cn, au, eu), style_id="harvard_ctr")
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    cites_ctr = {c.source_id: c for c in res_ctr.citations}
    assert (
        by_ctr["uk_act"].text
        == "Equality Act 2010, c. 15. Available at: https://example.org/ukpga/2010/15 (Accessed: 1 March 2025)."
    )
    assert _italic_spans(by_ctr["uk_act"].runs) == ["Equality Act 2010, c. 15"]
    assert (
        by_ctr["hk_ord"].text
        == "Personal Data (Privacy) Ordinance, Cap. 486 (HK). Available at: https://example.org/hk/cap486 (Accessed: 1 March 2025)."
    )
    assert "((Cap." not in by_ctr["hk_ord"].text
    assert "no date" not in by_ctr["hk_ord"].text
    assert cites_ctr["uk_act"].parenthetical == "(Equality Act 2010)"
    assert _italic_spans(cites_ctr["uk_act"].parenthetical_runs) == ["Equality Act 2010"]

    # Refusal when both title and legal_citation are empty
    empty_law = SourceCard(source_id="bad_law", source_type=SourceType.LEGISLATION)
    with pytest.raises(ValueError, match="Legislation requires"):
        generate((empty_law,), style_id="apa7")
    with pytest.raises(ValueError, match="Legislation requires"):
        generate((empty_law,), style_id="harvard_ctr")


def test_case_law_all_6_jurisdictions_apa_and_ctr() -> None:
    us_case = SourceCard(
        source_id="us_c",
        source_type=SourceType.CASE_LAW,
        title="Brown v. Board of Education",
        legal_citation="347 U.S. 483",
        court="Supreme Court of the United States",
        jurisdiction="US",
        published_date=PartialDate(year=1954),
    )
    uk_case = SourceCard(
        source_id="uk_c",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2019] UKSC 41",
        court="Supreme Court",
        container_title="BAILII",
        jurisdiction="UK",
        published_date=PartialDate(year=2019),
        url="https://example.org/uksc/2019/41",
        accessed_date=PartialDate(year=2025, month=3, day=1, raw="1 March 2025"),
    )
    cn_case = SourceCard(
        source_id="cn_c",
        source_type=SourceType.CASE_LAW,
        title="Zhang v. Li",
        translated_title="张某诉李某",
        legal_citation="（2021）最高法民终123号",
        court="Supreme People's Court",
        jurisdiction="CN",
        published_date=PartialDate(year=2021),
        url="https://example.org/cn/case123",
    )
    hk_case = SourceCard(
        source_id="hk_c",
        source_type=SourceType.CASE_LAW,
        title="HKSAR v. Ng Kung Siu",
        legal_citation="(1999) 2 HKCFAR 442",
        court="Court of Final Appeal",
        jurisdiction="HK",
        published_date=PartialDate(year=1999),
    )
    au_case = SourceCard(
        source_id="au_c",
        source_type=SourceType.CASE_LAW,
        title="Mabo v Queensland (No 2)",
        legal_citation="[1992] HCA 23",
        court="High Court of Australia",
        jurisdiction="AU",
        published_date=PartialDate(year=1992),
    )
    eu_case = SourceCard(
        source_id="eu_c",
        source_type=SourceType.CASE_LAW,
        title="Google Spain SL v Agencia Española de Protección de Datos",
        legal_citation="Case C-131/12, ECLI:EU:C:2014:317",
        court="Court of Justice of the European Union",
        jurisdiction="EU",
        published_date=PartialDate(year=2014),
    )

    res_apa = generate((us_case, uk_case, cn_case, hk_case, au_case, eu_case), style_id="apa7")
    by_apa = {e.source_id: e for e in res_apa.entries}
    cites_apa = {c.source_id: c for c in res_apa.citations}

    # APA §11.4: roman reference + ITALICIZED in-text; smart court & year dedup
    assert by_apa["us_c"].text == "Brown v. Board of Education, 347 U.S. 483 (1954)."
    assert _italic_spans(by_apa["us_c"].runs) == []
    assert cites_apa["us_c"].parenthetical == "(Brown v. Board of Education, 1954)"
    assert _italic_spans(cites_apa["us_c"].parenthetical_runs) == ["Brown v. Board of Education"]
    assert cites_apa["us_c"].narrative == "Brown v. Board of Education (1954)"
    assert _italic_spans(cites_apa["us_c"].narrative_runs) == ["Brown v. Board of Education"]

    assert (
        by_apa["uk_c"].text
        == "R (Miller) v Prime Minister, [2019] UKSC 41. https://example.org/uksc/2019/41"
    )
    assert "(2019)" not in by_apa["uk_c"].text
    assert (
        by_apa["cn_c"].text
        == "Zhang v. Li [张某诉李某], （2021）最高法民终123号 (Supreme People's Court). https://example.org/cn/case123"
    )
    assert "(2021)" not in by_apa["cn_c"].text
    assert by_apa["hk_c"].text == "HKSAR v. Ng Kung Siu, (1999) 2 HKCFAR 442."
    assert by_apa["au_c"].text == "Mabo v Queensland (No 2), [1992] HCA 23."
    assert (
        by_apa["eu_c"].text
        == "Google Spain SL v Agencia Española de Protección de Datos, Case C-131/12, ECLI:EU:C:2014:317."
    )

    # CTR 12th ed.: single-quoted case name + italic database + single-quoted in-text
    res_ctr = generate((uk_case, us_case), style_id="harvard_ctr")
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    cites_ctr = {c.source_id: c for c in res_ctr.citations}
    assert (
        by_ctr["uk_c"].text
        == "'R (Miller) v Prime Minister' (2019) [2019] UKSC 41. BAILII. Available at: https://example.org/uksc/2019/41 (Accessed: 1 March 2025)."
    )
    assert _italic_spans(by_ctr["uk_c"].runs) == ["BAILII"]
    assert cites_ctr["uk_c"].parenthetical == "('R (Miller) v Prime Minister', 2019)"
    assert cites_ctr["us_c"].narrative == "'Brown v. Board of Education' (1954)"

    # Refusal when both title and legal_citation are empty
    empty_case = SourceCard(source_id="bad_case", source_type=SourceType.CASE_LAW)
    with pytest.raises(ValueError, match="Case law requires"):
        generate((empty_case,), style_id="apa7")
    with pytest.raises(ValueError, match="Case law requires"):
        generate((empty_case,), style_id="harvard_ctr")


# ---------------------------------------------------------------------------
# 6. Conference Paper, Dataset, Standard
# ---------------------------------------------------------------------------


def test_conference_dataset_standard_both_styles() -> None:
    pub_conf = SourceCard(
        source_id="cp1",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Chen", given="Mei"),),
        editors=(Contributor(family="Patel", given="Raj", role="editor"),),
        published_date=PartialDate(year=2023),
        title="Adaptive Grid Scheduling",
        container_title="Proceedings of the International Energy Conference",
        conference_name="IEC 2023",
        conference_location="Manchester",
        conference_date=PartialDate(year=2023, month=7, day=10, end_day=12),
        publisher_place="London",
        publisher="IEEE Press",
        pages="12-20",
        doi="10.1000/iec.2023",
    )
    unpub_conf = SourceCard(
        source_id="cp2",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Chen", given="Mei"),),
        title="Poster on Smart Microgrids",
        genre="Poster session",
        conference_name="Annual Energy Symposium",
        conference_location="Edinburgh, UK",
        conference_date=PartialDate(year=2024, month=7, day=14, end_day=18),
    )
    dataset = SourceCard(
        source_id="ds1",
        source_type=SourceType.DATASET,
        authors=(Contributor(literal="UK Data Service", is_organisation=True),),
        published_date=PartialDate(year=2023),
        title="National Travel Survey",
        archive_id="ICPSR 36966",
        version="V1",
        publisher="UK Data Service",
        doi="10.1000/ds.36966",
        url="https://example.org/ds",
        accessed_date=PartialDate(year=2025, month=1, day=5, raw="5 January 2025"),
    )
    standard = SourceCard(
        source_id="st1",
        source_type=SourceType.STANDARD,
        authors=(
            Contributor(
                literal="International Organization for Standardization", is_organisation=True
            ),
        ),
        published_date=PartialDate(year=2018),
        title="Occupational health and safety management systems",
        part_label="ISO Standard No. 45001:2018",
        publisher="International Organization for Standardization",
        url="https://example.org/iso/45001",
    )
    standard_prefixed = SourceCard(
        source_id="st2",
        source_type=SourceType.STANDARD,
        authors=(Contributor(literal="British Standards Institution", is_organisation=True),),
        published_date=PartialDate(year=2020),
        title="BS EN 1990:2020: Basis of structural design",
        report_number="BS EN 1990:2020",
    )

    res_apa = generate((pub_conf, unpub_conf, dataset, standard), style_id="apa7")
    by_apa = {e.source_id: e for e in res_apa.entries}
    assert (
        by_apa["cp1"].text
        == "Chen, M. (2023). Adaptive grid scheduling. In R. Patel (Ed.), Proceedings of the international energy conference (pp. 12\u201320). IEEE Press. https://doi.org/10.1000/iec.2023"
    )
    assert (
        by_apa["cp2"].text
        == "Chen, M. (2024, July 14\u201318). Poster on smart microgrids [Poster session]. Annual Energy Symposium, Edinburgh, UK."
    )
    assert (
        by_apa["ds1"].text
        == "UK Data Service. (2023). National travel survey (ICPSR 36966; Version V1) [Data set]. https://doi.org/10.1000/ds.36966"
    )
    # Standard: verbatim code, NO "Report No.", NO publisher duplication, NO [Standard]
    assert (
        by_apa["st1"].text
        == "International Organization for Standardization. (2018). Occupational health and safety management systems (ISO Standard No. 45001:2018). https://example.org/iso/45001"
    )
    assert "Report No." not in by_apa["st1"].text
    assert "[Standard]" not in by_apa["st1"].text

    res_ctr = generate(
        (pub_conf, unpub_conf, dataset, standard, standard_prefixed), style_id="harvard_ctr"
    )
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    assert "pp. 12\u201320" in by_ctr["cp1"].text
    assert "10\u201312 July" in by_ctr["cp1"].text
    assert (
        by_ctr["cp2"].text
        == "Chen, M. (2024) 'Poster on smart microgrids' [Poster presentation]. Annual Energy Symposium, Edinburgh, UK, 14\u201318 July."
    )
    assert _italic_spans(by_ctr["cp2"].runs) == ["Annual Energy Symposium"]
    assert "'National travel survey'" in by_ctr["ds1"].text
    assert "[Dataset]" not in by_ctr["ds1"].text and "Accessed:" not in by_ctr["ds1"].text
    assert "https://doi.org/10.1000/ds.36966" in by_ctr["ds1"].text
    assert (
        by_ctr["st1"].text
        == "International Organization for Standardization (2018) ISO Standard No. 45001:2018: Occupational health and safety management systems. International Organization for Standardization. Available at: https://example.org/iso/45001"
    )
    assert (
        by_ctr["st2"].text
        == "British Standards Institution (2020) BS EN 1990:2020: Basis of structural design."
    )


# ---------------------------------------------------------------------------
# 7. Unified Statute Section Locators (s., ss., art., cl., sch., §)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected_apa"),
    [
        ("s. 13", "s. 13"),
        ("ss. 13-15", "ss. 13\u201315"),
        ("art. 5", "art. 5"),
        ("arts. 5-7", "arts. 5\u20137"),
        ("cl. 2", "cl. 2"),
        ("sch. 1", "sch. 1"),
        ("§ 12101", "§ 12101"),
    ],
)
def test_unified_statute_locators(raw: str, expected_apa: str) -> None:
    assert is_non_page_locator(raw) is True
    loc = parse_locator(raw)
    assert loc is not None and loc.kind == "statute_section"
    apa = Apa7Plugin()
    card = SourceCard(
        source_id="stat1",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
    )
    cluster = CitationCluster(
        occurrence_id="c1",
        form="parenthetical",
        items=(CitationItem("stat1", locator=loc),),
    )
    plan = apa.plan_document((card,), (cluster,))
    assert apa.render_cluster(cluster, plan).inline_text == f"(Equality Act 2010, {expected_apa})"


# ---------------------------------------------------------------------------
# 8. Engine Guards: Resolver Whitelist, check() Exemptions, MCP Invalid-Input, Convert
# ---------------------------------------------------------------------------


class _SpyResolver:
    def __init__(self) -> None:
        self.doi_calls: list[str] = []
        self.query_calls: list[str] = []

    def resolve_doi(self, doi: str) -> SourceCard | None:
        self.doi_calls.append(doi)
        return None

    def resolve_query(
        self, *, title: str = "", author: str = "", year: int | None = None
    ) -> tuple[SourceCard, ...]:
        del author, year
        self.query_calls.append(title)
        return ()


def test_resolver_never_queries_titles_for_non_registry_types() -> None:
    spy = _SpyResolver()
    cards = (
        SourceCard(source_id="L1", source_type=SourceType.LEGISLATION, title="Equality Act 2010"),
        SourceCard(source_id="C1", source_type=SourceType.CASE_LAW, title="R v Smith"),
        SourceCard(source_id="SM1", source_type=SourceType.SOCIAL_MEDIA, title="Post text"),
        SourceCard(source_id="SW1", source_type=SourceType.SOFTWARE, title="ChatGPT"),
        SourceCard(source_id="AV1", source_type=SourceType.AUDIOVISUAL, title="Parasite"),
        SourceCard(source_id="ST1", source_type=SourceType.STANDARD, title="ISO 45001"),
        # Software with explicit DOI SHOULD still allow resolve_doi
        SourceCard(
            source_id="SW2",
            source_type=SourceType.SOFTWARE,
            title="R Package",
            doi="10.1000/rpkg",
        ),
    )
    generate(cards, style_id="apa7", resolver=spy)
    assert spy.query_calls == []
    assert spy.doi_calls == ["10.1000/rpkg"]


def test_check_exempts_apa_legal_from_missing_italics_and_warns_ephemeral_social(
    tmp_path: Path,
) -> None:
    # Build a valid APA .docx containing a roman legal reference (no italics!)
    out_docx = tmp_path / "apa_legal.docx"
    law = SourceCard(
        source_id="L1",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        url="https://example.org/ukpga/2010/15",
    )
    generate((law,), style_id="apa7", output_docx=out_docx)
    report = check(out_docx, style_id="apa7")
    codes = {i.code for i in report.issues}
    assert "ref-missing-italics" not in codes

    # Ephemeral social media post with no URL triggers a check() warning
    ephemeral = SourceCard(
        source_id="SM1",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(literal="Example Lab", is_organisation=True),),
        published_date=PartialDate(year=2024, month=5, day=14),
        title="Instagram Story livestream",
        container_title="Instagram",
    )
    rep_social = check(
        TextDraftInput(body="Example Lab (2024) posted live.", references=""),
        style_id="apa7",
        sources=(ephemeral,),
    )
    assert any(i.code == "social-media-ephemeral-no-url" for i in rep_social.issues)

    # Missing fields are type-aware: no false missing authors for legislation/handle-only social
    gen_res = generate((law,), style_id="apa7")
    assert "authors" not in gen_res.citations[0].missing_fields

    # MCP tool maps ValueError on empty legal card to invalid-input
    mcp_res = handle_camp_cite(
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [{"source_type": "legislation"}],
        }
    )
    assert mcp_res.structured_content is not None
    assert mcp_res.structured_content["ok"] is False
    assert mcp_res.structured_content["error_code"] == "invalid-input"


def test_convert_conservatively_leaves_ambiguous_freetext_legal_social_untouched() -> None:
    draft = TextDraftInput(
        body="See the study (Smith, 2020).",
        references=(
            "Smith, A. (2020) 'Policy review', Policy Journal, 10(2), pp. 1-10.\n"
            "R (Miller) v Prime Minister, [2019] UKSC 41. https://example.org/uksc/2019/41\n"
            "World Health Organization [@WHO]. (2024, May 14). Update [Post]. X. https://example.org/who\n"
            "@climatelab. (2024, April 1). New CO2 dataset live [Post]. Instagram. https://example.org/climatelab"
        ),
    )
    rep = convert(draft, source_style="harvard_ctr", target_style="apa7")
    assert rep.references_unchanged_for_review >= 3
    assert rep.references_converted == 1
    assert "[2019] UKSC 41" in rep.converted_text
    assert "[@WHO]" in rep.converted_text
    assert "@climatelab" in rep.converted_text
    assert (
        "Smith, A. (2020). Policy review. Policy Journal, 10(2), 1\u201310." in rep.converted_text
    )


# ---------------------------------------------------------------------------
# 9. Essay Writer Save -> Compile -> Word -> Re-Import Round-Trip
# ---------------------------------------------------------------------------


def test_essay_writer_extended_sources_compile_word_and_reimport_roundtrip(tmp_path: Path) -> None:
    records = (
        EvidenceRecord(
            source_id="S1",
            title="Equality Act 2010",
            authors=(),
            year="2010",
            source_type="legislation",
            jurisdiction="UK",
            legal_citation="c. 15",
            url="https://example.org/ukpga/2010/15",
            accessed="1 March 2025",
        ),
        EvidenceRecord(
            source_id="S2",
            title="Global immunization update #VaccinesWork",
            authors=(),
            year="2024",
            published_date="2024-05-14",
            source_type="social_media",
            handle="@who_updates",
            journal="X",
            url="https://example.org/who/1",
            accessed="1 June 2024",
        ),
        EvidenceRecord(
            source_id="S3",
            title="Gisaengchung",
            authors=(),
            year="2019",
            source_type="audiovisual",
            genre="Film",
            translated_title="Parasite",
            publisher="Barunson E&A",
            place="Seoul",
            other_contributors=(("Bong, Joon-Ho", "director"),),
        ),
    )
    catalog = EvidenceCatalog(records=records)
    word_sources = evidence_to_word_sources(catalog)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Analyse statutory and digital media impacts.",
        word_band=WordBand(min_words=100, max_words=2000, target_words=500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(RubricRow("Analysis", 100.0, "Strong"),),
        gather_floor=1,
        referencing_style="harvard_ctr",
    )
    body_para = (
        "Protection against discrimination is codified [@S1, s. 13], "
        "while public updates spread rapidly [@S2] and cultural framing shifts [@S3]."
    )
    out_docx = tmp_path / "extended_roundtrip.docx"
    docx_bytes = render_word(
        {
            "title": "Statutory and Media Analysis",
            "sections": [{"heading": "Introduction", "paragraphs": [body_para]}],
        },
        word_sources,
        {"referencing_style": "harvard_ctr"},
    )
    out_docx.write_bytes(docx_bytes)
    assert out_docx.is_file()

    imported = import_edited_word_manuscript(
        out_docx,
        sequence_id="MOD9001",
        parent_manuscript=None,
        contract=contract,
        evidence=catalog,
    )
    relinked_text = " ".join(
        sent.text
        for sec in imported.manuscript.sections
        for para in sec.paragraphs
        for sent in para
    )
    assert "@S1" in relinked_text
    assert "s. 13" in relinked_text
    assert "@S2" in relinked_text
    assert "@S3" in relinked_text
    assert imported.unrecognized_citations == ()


# ---------------------------------------------------------------------------
# 10. Security Hardening: Control/Bidi Stripping & Adversarial ReDoS Timing
# ---------------------------------------------------------------------------


def test_control_bidi_stripping_and_redos_linear_time() -> None:
    dirty = SourceCard(
        source_id="sec1",
        source_type=SourceType.SOCIAL_MEDIA,
        handle="@user\x00\u202ename\x1f",
        published_date=PartialDate(year=2024, month=5, day=14),
        title="Clean\u2066Post\x07Text\u200f #Safe",
        descriptors=("Image\x00attached",),
        container_title="X\u202e",
        url="https://example.org/post/1",
    )
    res = generate((dirty,), style_id="apa7")
    text = res.entries[0].text
    for bad in ("\x00", "\x07", "\x1f", "\u202e", "\u2066", "\u200f"):
        assert bad not in text

    # Adversarial ReDoS inputs (10,000+ repeated characters) must stay strictly linear (< 0.5s)
    evil_locator = "s. " + "1" * 10_000 + "!"
    evil_saved = "'Case " + ("a " * 4_000) + "' (2020) " + ("Law " * 2_000)
    evil_cite_text = "(" + ("s. " * 2_000) + "2020) " + ("(Act " * 2_000)

    t0 = time.process_time()
    assert is_non_page_locator(evil_locator) is False
    _ = runs_for_saved_line(evil_saved)
    _ = check(TextDraftInput(body=evil_cite_text, references=evil_saved), style_id="apa7")
    elapsed = time.process_time() - t0
    assert elapsed < 0.5, f"Adversarial ReDoS check took {elapsed:.3f}s (expected < 0.5s)"

    # Long space-padded saved line must stay strictly linear (< 0.5s CPU time)
    space_padded = f"Smith, J. (2020) {'a' + ' ' * 20_000 + 'b'}."
    t1 = time.process_time()
    styled_spaced = style_reference_line(space_padded)
    spaced_elapsed = time.process_time() - t1
    assert styled_spaced.text == space_padded
    assert spaced_elapsed < 0.5, f"Space-padded style_reference_line took {spaced_elapsed:.4f}s"


# ---------------------------------------------------------------------------
# 11. Review & Security Hardening Regressions (Items 1-10)
# ---------------------------------------------------------------------------


def test_security_contributor_cap_extra_legacy_guard_and_date_sanitization() -> None:
    # 1. Cap contributors_from_raw at 200
    many_authors = [{"family": f"Author{i}", "given": "A."} for i in range(250)]
    card_many = mapping_to_source_card(
        {"source_id": "S_many", "authors": many_authors, "title": "Big"}
    )
    assert len(card_many.authors) == 200

    # 2. Untrusted extra ignores legacy_* keys, caps at 32 keys, sanitizes values & legacy fields
    big_extra = {f"k{i}": f"v{i}\x00\u202e" for i in range(45)}
    big_extra["legacy_author"] = "Spoofed, Evil"
    card_ex = mapping_to_source_card(
        {
            "source_id": "S_ex",
            "author": "Real\x00, A.\u202e",
            "year": "2024\u202e",
            "accessed": "14 May 2024\x07\u202e",
            "published_date": {
                "year": 2024,
                "season": "Spring\x00\u202e",
                "raw": "Spring 2024\x1f",
            },
            "extra": big_extra,
        }
    )
    assert card_ex.extra.get("legacy_author") == "Real, A."
    assert len([k for k in card_ex.extra if not k.startswith("legacy_")]) <= 32
    for val in card_ex.extra.values():
        for bad in ("\x00", "\u202e", "\x07", "\x1f"):
            assert bad not in val
    assert card_ex.published_date is not None
    assert card_ex.published_date.season == "Spring"
    assert "\x1f" not in card_ex.published_date.raw
    assert card_ex.accessed_date is not None
    assert "\x07" not in card_ex.accessed_date.raw and "\u202e" not in card_ex.accessed_date.raw

    # 3. EvidenceRecord.from_dict rejects bare string for descriptors / other_contributors
    with pytest.raises(TypeError, match="descriptors"):
        EvidenceRecord.from_dict(
            {
                "source_id": "S1",
                "title": "Test",
                "authors": ["Smith, A."],
                "year": "2024",
                "descriptors": "Film",
            }
        )
    with pytest.raises(TypeError, match="other_contributors"):
        EvidenceRecord.from_dict(
            {
                "source_id": "S1",
                "title": "Test",
                "authors": ["Smith, A."],
                "year": "2024",
                "other_contributors": "Nolan",
            }
        )


def test_harvard_runs_for_saved_line_hk_eu_and_tv_episode() -> None:
    hk_line = "Personal Data (Privacy) Ordinance (Cap. 486). Available at: https://example.org/hk/cap486 (Accessed: 1 March 2025)."
    eu_line = "Regulation (EU) 2016/679. Available at: https://example.org/eu/gdpr (Accessed: 1 March 2025)."
    tv_line = "'Chapter 1: The Mandalorian' (2019) The Mandalorian, Season 1, Episode 1. Lucasfilm."
    case_line = "'R (Miller) v Prime Minister' Supreme Court, [2019] UKSC 41. BAILII. Available at: https://example.org/uksc/2019/41 (Accessed: 1 March 2025)."

    assert _italic_spans(runs_for_saved_line(hk_line).runs) == ["Personal Data (Privacy) Ordinance"]
    assert _italic_spans(runs_for_saved_line(eu_line).runs) == ["Regulation (EU) 2016/679"]
    assert _italic_spans(runs_for_saved_line(tv_line).runs) == ["The Mandalorian"]
    assert _italic_spans(runs_for_saved_line(case_line).runs) == ["BAILII"]


def test_direct_source_card_control_bidi_stripped_at_render_boundary() -> None:
    av_dirty = SourceCard(
        source_id="av_dirty",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(
            Contributor(family="Bong\x00\u202e", given="Joon-Ho\x07", role="director"),
        ),
        published_date=PartialDate(year=2019),
        title="Gisaeng\x07chung\u202e",
        genre="Film",
        publisher="Barunson\x00 E&A",
    )
    sm_dirty = SourceCard(
        source_id="sm_dirty",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(literal="World Health\x00 Organization\u202e", is_organisation=True),),
        handle="@WHO\x07\u202e",
        published_date=PartialDate(year=2024, month=5, day=14),
        title="Update\x00\u202e #Health",
        container_title="X",
        url="https://example.org/who/1",
    )
    for style_id in ("apa7", "harvard_ctr"):
        res = generate((av_dirty, sm_dirty), style_id=style_id)
        assert len(res.entries) == 2
        assert len(res.citations) == 2
        for entry in res.entries:
            for bad in ("\x00", "\x07", "\u202e", "\u2066"):
                assert bad not in entry.text
        for cite in res.citations:
            for bad in ("\x00", "\x07", "\u202e", "\u2066"):
                assert bad not in cite.parenthetical
                assert bad not in cite.narrative


def test_ctr_av_dedup_apa_online_video_platform_and_negative_prose_locator() -> None:
    # CTR AV title/container dedup (podcast & TV)
    dup_pod = SourceCard(
        source_id="pod1",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Vedantam", given="Shankar", role="host"),),
        published_date=PartialDate(year=2024, month=5, day=14),
        title="Hidden Brain",
        container_title="Hidden Brain",
        genre="Audio podcast",
        url="https://example.org/hb",
        accessed_date=PartialDate(year=2024, month=6, day=1, raw="1 June 2024"),
    )
    dup_tv = SourceCard(
        source_id="tv1",
        source_type=SourceType.AUDIOVISUAL,
        published_date=PartialDate(year=2006),
        title="Planet Earth",
        container_title="Planet Earth",
        genre="TV programme",
        publisher="BBC",
    )
    res_ctr = generate((dup_pod, dup_tv), style_id="harvard_ctr")
    by_ctr = {e.source_id: e for e in res_ctr.entries}
    assert "Hidden Brain: Hidden Brain" not in by_ctr["pod1"].text
    assert "'Planet earth' (2006) Planet Earth" not in by_ctr["tv1"].text
    assert by_ctr["tv1"].text == "Planet earth (2006) BBC."

    # APA online video with both publisher ("TED") and container_title ("YouTube")
    ted_yt = SourceCard(
        source_id="yt1",
        source_type=SourceType.AUDIOVISUAL,
        authors=(Contributor(family="Robinson", given="Ken"),),
        published_date=PartialDate(year=2006, month=6, day=27),
        title="Do schools kill creativity?",
        genre="Video",
        publisher="TED",
        container_title="YouTube",
        url="https://example.org/watch?v=1",
    )
    res_apa = generate((ted_yt,), style_id="apa7")
    assert "TED. YouTube." in res_apa.entries[0].text

    # Negative prose guard: "articles online" / "clauses below" must NOT match as citation locators
    from camp_cite.styles._parse_common import _LOCATOR_TAIL_RE

    assert _LOCATOR_TAIL_RE.match("articles online") is None
    assert _LOCATOR_TAIL_RE.match("clauses below") is None
    assert _LOCATOR_TAIL_RE.match("schedules soon") is None
    assert _LOCATOR_TAIL_RE.match("s. 13") is not None
    assert _LOCATOR_TAIL_RE.match("art. 5") is not None
    assert _LOCATOR_TAIL_RE.match("cl. 2") is not None
    assert _LOCATOR_TAIL_RE.match("sch. 1") is not None
    assert _LOCATOR_TAIL_RE.match("§ 12101") is not None
