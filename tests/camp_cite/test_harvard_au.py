"""Comprehensive tests for Australian Harvard (harvard_au / UNSW) plugin and 3-way Camp Cite core."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
    TextDraftInput,
    check,
    convert,
    generate,
    get_style,
    resolve_style_alias,
)
from camp_cite.styles._parse_common import (
    iter_balanced_paren_spans,
    strip_doi_and_urls_common,
)
from camp_cite.styles.harvard_au import HarvardAuPlugin
from camp_cite.styles.harvard_au._parse import (
    expand_stacked_initials,
    parse_citations,
    parse_references,
    split_unsw_author_year,
)

# ---------------------------------------------------------------------------
# 1. Registry identity, aliases, and plugin contract
# ---------------------------------------------------------------------------


def test_harvard_au_registry_identity_and_alias_boundaries() -> None:
    plugin = get_style("harvard_au")
    assert isinstance(plugin, HarvardAuPlugin)
    meta = plugin.metadata
    assert meta.style_id == "harvard_au"
    assert meta.display_name == "Harvard (Australian / UNSW)"
    assert meta.default_heading == "References"
    assert meta.capabilities.supports_parse is True
    assert meta.capabilities.supports_check is True
    assert meta.capabilities.supports_secondary_citations is True
    assert meta.capabilities.supports_disambiguation_letters is True
    assert meta.capabilities.supports_group_abbreviations is True

    for alias in (
        "australian_harvard",
        "au_harvard",
        "harvard_australian",
        "unsw_harvard",
        "harvard_unsw",
        "agps_harvard",
        "harvard_agps",
    ):
        assert resolve_style_alias(alias) == "harvard_au", alias

    # Bare "harvard" MUST remain owned by harvard_ctr
    assert resolve_style_alias("harvard") == "harvard_ctr"
    # Never alias retired/divergent variants
    for forbidden in ("uts_harvard", "usyd_harvard", "agps"):
        assert resolve_style_alias(forbidden) is None, forbidden

    # Direct plugin.check() works honestly
    direct_ok = plugin.check(
        cards=(
            SourceCard(
                source_id="k1",
                source_type=SourceType.BOOK,
                authors=(Contributor(family="Karskens", given="Grace"),),
                published_date=PartialDate(year=1997),
                title="The Rocks: life in early Sydney",
            ),
        ),
        clusters=(CitationCluster("c1", "parenthetical", (CitationItem("k1"),)),),
        references=("Karskens, G 1997, The Rocks: life in early Sydney, MUP, Carlton.",),
    )
    assert direct_ok.verdict == "ready"

    direct_err = plugin.check(
        cards=(),
        clusters=(),
        references=("Smith, A (2020) Bad ref.", "Jones, B no date, Old ref."),
    )
    assert direct_err.verdict == "needs_input"
    codes = {i.code for i in direct_err.issues}
    assert "ref-parenthesized-year-harvard-au" in codes
    assert "ref-nodate-format-harvard-au" in codes


# ---------------------------------------------------------------------------
# 2. Core UNSW in-text rules
# ---------------------------------------------------------------------------


def test_harvard_au_in_text_authors_et_al_disambiguation_groups_and_secondary() -> None:
    plugin = get_style("harvard_au")

    # 1, 2, 3, and 4+ authors + 6 authors listed in full in bibliography
    c_1 = SourceCard(
        source_id="k1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Karskens", given="Grace"),),
        published_date=PartialDate(year=1997),
        title="The Rocks: life in early Sydney",
        publisher="Melbourne University Press",
        publisher_place="Carlton",
    )
    c_2 = SourceCard(
        source_id="g2",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Gerster", given="Robin"),
            Contributor(family="Basset", given="Jan"),
        ),
        published_date=PartialDate(year=1987),
        title="Seizures of youth",
        publisher="Hyland House",
        publisher_place="Melbourne",
    )
    c_3 = SourceCard(
        source_id="l3",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Larsen", given="A"),
            Contributor(family="Green", given="M"),
            Contributor(family="Withers", given="S"),
        ),
        published_date=PartialDate(year=1987),
        title="Three author study",
        publisher="Oxford University Press",
        publisher_place="Melbourne",
    )
    c_4 = SourceCard(
        source_id="l4",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(
            Contributor(family="Leeder", given="Stephen R"),
            Contributor(family="Dobson", given="Annette J"),
            Contributor(family="Gibbers", given="Robert W"),
            Contributor(family="Patel", given="Nisha K"),
            Contributor(family="Chen", given="Wei"),
        ),
        published_date=PartialDate(year=1996),
        title="Public health in Australia",
        container_title="Australian Health Review",
        volume="19",
        issue="2",
        pages="70-85",
        doi="10.1071/AH960070",
    )
    # Same-surname disambiguation
    s_ak = SourceCard(
        source_id="sak",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Alan Keith"),),
        published_date=PartialDate(year=1979),
        title="Economic history",
        publisher="Allen & Unwin",
        publisher_place="Sydney",
    )
    s_ja = SourceCard(
        source_id="sja",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="John Andrew"),),
        published_date=PartialDate(year=1979),
        title="Social policy",
        publisher="Allen & Unwin",
        publisher_place="Sydney",
    )
    # Group author with verified abbreviation
    abs_card = SourceCard(
        source_id="abs",
        source_type=SourceType.REPORT,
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
    )
    # Same-author multiple works + colliding same-year works + n.d. collisions
    d_81 = SourceCard(
        source_id="d81",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Dawkins", given="Richard"),),
        published_date=PartialDate(year=1972),
        title="Alpha behaviour",
        publisher="Oxford University Press",
        publisher_place="Oxford",
    )
    d_82 = SourceCard(
        source_id="d82",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Dawkins", given="Richard"),),
        published_date=PartialDate(year=1972),
        title="Beta behaviour",
        publisher="Oxford University Press",
        publisher_place="Oxford",
    )
    d_85 = SourceCard(
        source_id="d85",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Dawkins", given="Richard"),),
        published_date=PartialDate(year=1985),
        title="Gamma behaviour",
        publisher="Oxford University Press",
        publisher_place="Oxford",
    )
    nd_1 = SourceCard(
        source_id="nd1",
        source_type=SourceType.WEBPAGE,
        authors=(Contributor(literal="ArtsNSW", is_organisation=True),),
        published_date=PartialDate(status="no_date"),
        title="Annual grants",
        url="https://example.org/grants",
        accessed_date=PartialDate(year=2024, month=5, day=10),
    )
    nd_2 = SourceCard(
        source_id="nd2",
        source_type=SourceType.WEBPAGE,
        authors=(Contributor(literal="ArtsNSW", is_organisation=True),),
        published_date=PartialDate(status="no_date"),
        title="Regional policy",
        url="https://example.org/policy",
        accessed_date=PartialDate(year=2024, month=5, day=10),
    )
    bowden = SourceCard(
        source_id="bm",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Bowden", given="John"),
            Contributor(family="Marton", given="Ference"),
        ),
        published_date=PartialDate(year=1998),
        title="The university of learning",
        publisher="Kogan Page",
        publisher_place="London",
    )

    all_cards = (c_1, c_2, c_3, c_4, s_ak, s_ja, abs_card, d_81, d_82, d_85, nd_1, nd_2, bowden)
    clusters = (
        CitationCluster("o1", "parenthetical", (CitationItem("k1", Locator("page", "23")),), 0),
        CitationCluster("o2", "parenthetical", (CitationItem("g2"),), 1),
        CitationCluster("o3", "narrative", (CitationItem("g2"),), 2),
        CitationCluster("o4", "parenthetical", (CitationItem("l3"),), 3),
        CitationCluster("o5", "narrative", (CitationItem("l3"),), 4),
        CitationCluster("o6", "parenthetical", (CitationItem("l4", Locator("page", "78")),), 5),
        CitationCluster("o7", "narrative", (CitationItem("l4"),), 6),
        CitationCluster("o8", "parenthetical", (CitationItem("sak"),), 7),
        CitationCluster("o9", "parenthetical", (CitationItem("sja"),), 8),
        CitationCluster("o10", "narrative", (CitationItem("sak"),), 9),
        CitationCluster("o11", "parenthetical", (CitationItem("abs"),), 10),
        CitationCluster("o12", "parenthetical", (CitationItem("abs"),), 11),
        CitationCluster(
            "o13",
            "parenthetical",
            (CitationItem("d85"), CitationItem("d81"), CitationItem("d82")),
            12,
        ),
        CitationCluster(
            "o14",
            "parenthetical",
            (CitationItem("k1"), CitationItem("g2"), CitationItem("bm")),
            13,
        ),
        CitationCluster(
            "o15",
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
            14,
        ),
        CitationCluster(
            "o16",
            "narrative",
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
            15,
        ),
        CitationCluster("o17", "parenthetical", (CitationItem("nd1"), CitationItem("nd2")), 16),
    )

    plan = plugin.plan_document(all_cards, clusters)
    rendered = {c.occurrence_id: plugin.render_cluster(c, plan) for c in clusters}

    assert rendered["o1"].inline_text == "(Karskens 1997, p. 23)"
    assert rendered["o2"].inline_text == "(Gerster & Basset 1987)"
    assert rendered["o3"].inline_text == "Gerster and Basset (1987)"
    assert rendered["o4"].inline_text == "(Larsen, Green & Withers 1987)"
    assert rendered["o5"].inline_text == "Larsen, Green and Withers (1987)"
    # Roman et al. (NEVER italic!) from 4+ authors
    assert rendered["o6"].inline_text == "(Leeder et al. 1996, p. 78)"
    assert all(not r.italic for r in rendered["o6"].inline_runs)
    assert rendered["o7"].inline_text == "Leeder et al. (1996)"
    assert all(not r.italic for r in rendered["o7"].inline_runs)
    # Inverted spaced undotted initials in parenthetical, natural in narrative
    assert rendered["o8"].inline_text == "(Smith, A K 1979)"
    assert rendered["o9"].inline_text == "(Smith, J A 1979)"
    assert rendered["o10"].inline_text == "A K Smith (1979)"
    # Group abbreviation first full -> subsequent abbr
    assert rendered["o11"].inline_text == "(Australian Bureau of Statistics 2005)"
    assert rendered["o12"].inline_text == "(ABS 2005)"
    # Same-author multiple works collapsed chronologically with a/b
    assert rendered["o13"].inline_text == "(Dawkins 1972a, 1972b, 1985)"
    # Multi-source alphabetical semicolon-separated
    assert (
        rendered["o14"].inline_text
        == "(Bowden & Marton 1998; Gerster & Basset 1987; Karskens 1997)"
    )
    # Secondary citations (both parenthetical & narrative with primary + secondary locators)
    assert (
        rendered["o15"].inline_text == "(Gibbs 1981, p. 39, cited in Bowden & Marton 1998, p. 35)"
    )
    assert (
        rendered["o16"].inline_text == "Gibbs (1981, p. 39, cited in Bowden & Marton 1998, p. 35)"
    )
    # Colliding n.d. -> n.d.a, n.d.b (never "no date")
    assert rendered["o17"].inline_text == "(ArtsNSW n.d.a, n.d.b)"

    # Bibliography ALWAYS lists ALL 5 authors of Leeder et al. in full (never et al.)
    bib_map = {e.source_id: e for e in plugin.render_bibliography(plan)}
    assert bib_map["l4"].text == (
        "Leeder, SR, Dobson, AJ, Gibbers, RW, Patel, NK & Chen, W 1996, "
        "'Public health in Australia', Australian Health Review, vol. 19, no. 2, "
        "pp. 70-85, DOI:10.1071/AH960070."
    )
    assert "et al." not in bib_map["l4"].text


# ---------------------------------------------------------------------------
# 3. All 17/17 SourceType templates + runs + edge cases + ValueError guards
# ---------------------------------------------------------------------------


def test_harvard_au_all_17_source_types_templates_and_runs() -> None:
    plugin = get_style("harvard_au")

    # 1. journal_article (DOI omits accessed; dynamic web keeps accessed; URL keeps accessed)
    j_doi = SourceCard(
        source_id="t1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Karskens", given="Grace"),),
        published_date=PartialDate(year=2020),
        title="Early Sydney harbours",
        container_title="Journal of Australian History",
        volume="14",
        issue="2",
        pages="253-265",
        doi="10.1207/s15326985ep2803_5",
        accessed_date=PartialDate(year=2024, month=6, day=1),
    )
    # 2. book (2nd edn + edited collection plural/singular)
    bk_ed = SourceCard(
        source_id="t2",
        source_type=SourceType.BOOK,
        editors=(
            Contributor(family="Hudson", given="Wayne"),
            Contributor(family="Bolton", given="Geoffrey"),
        ),
        published_date=PartialDate(year=1997),
        title="Creating Australia: changing Australian history",
        edition="2nd",
        publisher="Allen & Unwin",
        publisher_place="St Leonards",
    )
    # 3. book_chapter (natural editors with stacked initials, plural (eds))
    ch = SourceCard(
        source_id="t3",
        source_type=SourceType.BOOK_CHAPTER,
        authors=(Contributor(family="Karskens", given="Grace"),),
        editors=(
            Contributor(family="Hudson", given="Wayne"),
            Contributor(family="Bolton", given="Geoffrey"),
        ),
        published_date=PartialDate(year=1997),
        title="The Rocks and early Sydney",
        container_title="Creating modern Australia",
        publisher="Allen & Unwin",
        publisher_place="Sydney",
        pages="23-38",
    )
    # 4. report (preserves Cat. no. verbatim!)
    rep = SourceCard(
        source_id="t4",
        source_type=SourceType.REPORT,
        authors=(Contributor(literal="Australian Bureau of Statistics", is_organisation=True),),
        published_date=PartialDate(year=2005),
        title="Year book Australia 2005",
        report_number="Cat. no. 1301.0",
        publisher="ABS",
        publisher_place="Canberra",
    )
    # 5. thesis (roman only, no mandatory Place, database access)
    th = SourceCard(
        source_id="t5",
        source_type=SourceType.THESIS,
        authors=(Contributor(family="Nguyen", given="Minh Anh"),),
        published_date=PartialDate(year=2021),
        title="Urban water resilience in coastal cities",
        genre="PhD thesis",
        institution="UNSW Sydney",
        archive="ProQuest Dissertations",
        accessed_date=PartialDate(year=2024, month=3, day=12),
    )
    # 6. webpage (authorless title-led + accessed + <URL>)
    web = SourceCard(
        source_id="t6",
        source_type=SourceType.WEBPAGE,
        published_date=PartialDate(year=2024),
        title="Harvard referencing guide",
        container_title="UNSW Sydney",
        accessed_date=PartialDate(year=2024, month=11, day=18),
        url="https://www.student.unsw.edu.au/harvard-referencing",
    )
    # 7. news_article
    news = SourceCard(
        source_id="t7",
        source_type=SourceType.NEWS_ARTICLE,
        authors=(Contributor(family="O'Malley", given="Nick"),),
        published_date=PartialDate(year=2024, month=5, day=14),
        title="Coastal rail upgrades approved",
        container_title="Sydney Morning Herald",
        pages="21",
    )
    # 8. preprint
    prep = SourceCard(
        source_id="t8",
        source_type=SourceType.PREPRINT,
        authors=(Contributor(family="Patel", given="Riya"),),
        published_date=PartialDate(year=2024),
        title="Fast climate downscaling",
        archive="arXiv",
        doi="10.48550/arXiv.2401.00001",
    )
    # 9. other
    oth = SourceCard(
        source_id="t9",
        source_type=SourceType.OTHER,
        authors=(Contributor(family="Adams", given="Claire"),),
        published_date=PartialDate(year=2022),
        title="Archival briefing notes",
        publisher="State Library of NSW",
        publisher_place="Sydney",
    )
    # 10. software (UNSW Feb 2025 AI template + generic software)
    sw_ai = SourceCard(
        source_id="t10a",
        source_type=SourceType.SOFTWARE,
        raw_source_type="llm",
        authors=(Contributor(literal="OpenAI", is_organisation=True),),
        published_date=PartialDate(year=2025),
        title="ChatGPT",
        genre="Large language model",
        accessed_date=PartialDate(year=2025, month=2, day=27),
        url="https://chatgpt.com/",
    )
    sw_gen = SourceCard(
        source_id="t10b",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="R Core Team", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="R",
        version="4.3.1",
        publisher="R Foundation for Statistical Computing",
        publisher_place="Vienna",
    )
    # 11. social_media (roman <Platform> post, real name preferred; handle fallback)
    soc_real = SourceCard(
        source_id="t11a",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(family="Gillard", given="Julia"),),
        handle="@JuliaGillard",
        published_date=PartialDate(year=2016, month=3, day=7),
        title="Education transforms futures",
        container_title="Twitter",
        accessed_date=PartialDate(year=2016, month=4, day=15),
        url="https://twitter.com/example/status/1",
    )
    soc_handle = SourceCard(
        source_id="t11b",
        source_type=SourceType.SOCIAL_MEDIA,
        handle="@AussieWeather",
        published_date=PartialDate(year=2024, month=1, day=5),
        title="Storm warning issued",
        container_title="X",
        accessed_date=PartialDate(year=2024, month=1, day=6),
        url="https://x.com/example/status/2",
    )
    # 12. audiovisual (title-led Film with comma, TV, online video, Podcast)
    av_film = SourceCard(
        source_id="t12a",
        source_type=SourceType.AUDIOVISUAL,
        raw_source_type="film",
        published_date=PartialDate(year=1979),
        title="My Brilliant Career",
        genre="motion picture",
        publisher="New South Wales Film Corporation",
        publisher_place="Sydney",
    )
    av_pod = SourceCard(
        source_id="t12b",
        source_type=SourceType.AUDIOVISUAL,
        raw_source_type="podcast",
        published_date=PartialDate(year=2007, month=6, day=16),
        title="Lingua Franca",
        genre="podcast radio programme",
        publisher="ABC Radio National",
        accessed_date=PartialDate(year=2007, month=6, day=20),
        url="https://example.org/lingua",
    )
    # 13. legislation (AU coerced -> (Cth), AU state preserved verbatim, UK/HK)
    leg_cth = SourceCard(
        source_id="t13a",
        source_type=SourceType.LEGISLATION,
        title="Privacy Act 1988",
        jurisdiction="AU",
    )
    leg_nsw = SourceCard(
        source_id="t13b",
        source_type=SourceType.LEGISLATION,
        title="Crimes Act 1900",
        jurisdiction="NSW",
    )
    leg_cn = SourceCard(
        source_id="t13c",
        source_type=SourceType.LEGISLATION,
        title="Personal Information Protection Law",
        translated_title="PIPL",
        jurisdiction="CN",
        legal_citation="Order No. 91",
        published_date=PartialDate(year=2021),
    )
    # 14. case_law (AU CLR & HCA)
    case_mabo = SourceCard(
        source_id="t14a",
        source_type=SourceType.CASE_LAW,
        title="Mabo v Queensland (No 2)",
        legal_citation="(1992) 175 CLR 1",
        published_date=PartialDate(year=1992),
    )
    case_hca = SourceCard(
        source_id="t14b",
        source_type=SourceType.CASE_LAW,
        title="Love v Commonwealth",
        legal_citation="[2020] HCA 3",
        published_date=PartialDate(year=2020),
    )
    # 15. conference_paper (unpublished UNSW roman-only + published AGPS)
    conf_unpub = SourceCard(
        source_id="t15a",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Taylor", given="Sam"),),
        published_date=PartialDate(year=2023),
        conference_date=PartialDate(year=2023, month=11, day=12, end_day=14),
        title="Grid storage models",
        conference_name="Australian Energy Symposium",
        institution="UNSW Sydney",
        conference_location="Sydney",
    )
    conf_pub = SourceCard(
        source_id="t15b",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Taylor", given="Sam"),),
        editors=(Contributor(family="Brown", given="Ian"),),
        published_date=PartialDate(year=2024),
        title="Battery dispatch optimisation",
        container_title="Proceedings of the Power Engineering Conference",
        publisher="Engineers Australia",
        publisher_place="Canberra",
        pages="12-20",
    )
    # 16. dataset
    ds = SourceCard(
        source_id="t16",
        source_type=SourceType.DATASET,
        authors=(Contributor(literal="Australian Bureau of Statistics", is_organisation=True),),
        published_date=PartialDate(year=2023),
        title="Labour force survey microdata",
        version="2.0",
        archive_id="Cat. no. 6202.0",
        archive="ABS DataLab",
        doi="10.26193/ABS2023",
    )
    # 17. standard
    std = SourceCard(
        source_id="t17",
        source_type=SourceType.STANDARD,
        authors=(Contributor(literal="Standards Australia", is_organisation=True),),
        published_date=PartialDate(year=2020),
        title="Quality management systems",
        part_label="AS/NZS ISO 9001:2016",
        publisher="Standards Australia",
        publisher_place="Sydney",
    )

    cards = (
        j_doi,
        bk_ed,
        ch,
        rep,
        th,
        web,
        news,
        prep,
        oth,
        sw_ai,
        sw_gen,
        soc_real,
        soc_handle,
        av_film,
        av_pod,
        leg_cth,
        leg_nsw,
        leg_cn,
        case_mabo,
        case_hca,
        conf_unpub,
        conf_pub,
        ds,
        std,
    )
    # Verify all 17 SourceTypes are exercised
    assert {c.source_type for c in cards} == set(SourceType)

    plan = plugin.plan_document(cards)
    bib = {e.source_id: e for e in plugin.render_bibliography(plan)}

    # 1. journal_article: DOI present omits accessed date
    assert bib["t1"].text == (
        "Karskens, G 2020, 'Early Sydney harbours', Journal of Australian History, "
        "vol. 14, no. 2, pp. 253-265, DOI:10.1207/s15326985ep2803_5."
    )
    assert "accessed" not in bib["t1"].text
    assert [r.text for r in bib["t1"].runs if r.italic] == ["Journal of Australian History"]

    # 2. edited book with 2nd edn
    assert bib["t2"].text == (
        "Hudson, W & Bolton, G (eds) 1997, Creating Australia: changing Australian history, "
        "2nd edn, Allen & Unwin, St Leonards."
    )
    assert [r.text for r in bib["t2"].runs if r.italic] == [
        "Creating Australia: changing Australian history"
    ]

    # 3. book chapter
    assert bib["t3"].text == (
        "Karskens, G 1997, 'The Rocks and early Sydney', in W Hudson & G Bolton (eds), "
        "Creating modern Australia, Allen & Unwin, Sydney, pp. 23-38."
    )

    # 4. report preserves Cat. no. verbatim
    assert bib["t4"].text == (
        "Australian Bureau of Statistics 2005, Year book Australia 2005, Cat. no. 1301.0, "
        "ABS, Canberra."
    )
    assert "Report No." not in bib["t4"].text

    # 5. thesis: roman only, no mandatory place, database accessed
    assert bib["t5"].text == (
        "Nguyen, MA 2021, 'Urban water resilience in coastal cities', PhD thesis, "
        "UNSW Sydney, accessed 12 March 2024 from ProQuest Dissertations."
    )
    assert [r.text for r in bib["t5"].runs if r.italic] == []

    # 6. webpage title-led
    assert bib["t6"].text == (
        "Harvard referencing guide 2024, UNSW Sydney, accessed 18 November 2024, "
        "<https://www.student.unsw.edu.au/harvard-referencing>."
    )

    # 7. news_article
    assert bib["t7"].text == (
        "O'Malley, N 2024, 'Coastal rail upgrades approved', Sydney Morning Herald, 14 May, p. 21."
    )

    # 8. preprint
    assert bib["t8"].text == (
        "Patel, R 2024, 'Fast climate downscaling', arXiv, preprint, DOI:10.48550/arXiv.2401.00001."
    )

    # 9. other
    assert bib["t9"].text == "Adams, C 2022, Archival briefing notes, State Library of NSW, Sydney."

    # 10. software (UNSW Feb 2025 AI + generic)
    assert bib["t10a"].text == (
        "OpenAI. 2025, ChatGPT [Large language model], Retrieved February 27, 2025, from https://chatgpt.com/"
    )
    assert [r.text for r in bib["t10a"].runs if r.italic] == ["ChatGPT"]
    assert bib["t10b"].text == (
        "R Core Team 2024, R, version 4.3.1 [Computer software], "
        "R Foundation for Statistical Computing, Vienna."
    )

    # 11. social_media: roman <Platform> post, real name preferred, handle fallback
    assert bib["t11a"].text == (
        "Gillard, J 2016, 'Education transforms futures', Twitter post, 7 March, "
        "accessed 15 April 2016, <https://twitter.com/example/status/1>."
    )
    assert [r.text for r in bib["t11a"].runs if r.italic] == []
    assert "@JuliaGillard" not in bib["t11a"].text
    assert (
        plugin.render_cluster(
            CitationCluster("soc1", "parenthetical", (CitationItem("t11a"),)), plan
        ).inline_text
        == "(Gillard 2016)"
    )
    assert bib["t11b"].text.startswith("@AussieWeather 2024, 'Storm warning issued', X post,")
    assert (
        plugin.render_cluster(
            CitationCluster("soc2", "parenthetical", (CitationItem("t11b"),)), plan
        ).inline_text
        == "(@AussieWeather 2024)"
    )

    # 12. audiovisual: Film has comma before year, Podcast has no comma
    assert bib["t12a"].text == (
        "My Brilliant Career, 1979, motion picture, New South Wales Film Corporation, Sydney."
    )
    film_cit = plugin.render_cluster(
        CitationCluster("av1", "parenthetical", (CitationItem("t12a"),)), plan
    )
    assert film_cit.inline_text == "(My Brilliant Career, 1979)"
    assert [r.text for r in film_cit.inline_runs if r.italic] == ["My Brilliant Career"]

    assert bib["t12b"].text == (
        "Lingua Franca 2007, podcast radio programme, ABC Radio National, 16 June, "
        "accessed 20 June 2007, <https://example.org/lingua>."
    )
    pod_cit = plugin.render_cluster(
        CitationCluster("av2", "parenthetical", (CitationItem("t12b"),)), plan
    )
    assert pod_cit.inline_text == "(Lingua Franca 2007)"

    # 13. legislation: AU -> (Cth), NSW verbatim, CN translated_title
    assert bib["t13a"].text == "Privacy Act 1988 (Cth)."
    assert [r.text for r in bib["t13a"].runs if r.italic] == ["Privacy Act 1988"]
    leg_cit = plugin.render_cluster(
        CitationCluster(
            "leg1",
            "parenthetical",
            (CitationItem("t13a", Locator("statute_section", "13")),),
        ),
        plan,
    )
    assert leg_cit.inline_text == "(Privacy Act 1988 (Cth), s. 13)"
    assert [r.text for r in leg_cit.inline_runs if r.italic] == ["Privacy Act 1988"]
    assert bib["t13b"].text == "Crimes Act 1900 (NSW)."
    assert "[PIPL]" in bib["t13c"].text and "Order No. 91" in bib["t13c"].text

    # 14. case_law: AU italic case name + CLR / HCA
    assert bib["t14a"].text == "Mabo v Queensland (No 2) (1992) 175 CLR 1."
    assert [r.text for r in bib["t14a"].runs if r.italic] == ["Mabo v Queensland (No 2)"]
    case_cit = plugin.render_cluster(
        CitationCluster("c14", "parenthetical", (CitationItem("t14a"),)), plan
    )
    assert case_cit.inline_text == "(Mabo v Queensland (No 2) 1992)"
    assert [r.text for r in case_cit.inline_runs if r.italic] == ["Mabo v Queensland (No 2)"]
    assert bib["t14b"].text == "Love v Commonwealth [2020] HCA 3."

    # 15. conference_paper: unpublished (roman only) + published
    assert bib["t15a"].text == (
        "Taylor, S 2023, 'Grid storage models', paper presented at Australian Energy Symposium, "
        "UNSW Sydney, Sydney, 12-14 November."
    )
    assert [r.text for r in bib["t15a"].runs if r.italic] == []
    assert bib["t15b"].text == (
        "Taylor, S 2024, 'Battery dispatch optimisation', in I Brown (ed.), "
        "Proceedings of the Power Engineering Conference, Engineers Australia, Canberra, pp. 12-20."
    )

    # 16. dataset
    assert bib["t16"].text == (
        "Australian Bureau of Statistics 2023, Labour force survey microdata, version 2.0, "
        "Cat. no. 6202.0, dataset, ABS DataLab, DOI:10.26193/ABS2023."
    )

    # 17. standard
    assert bib["t17"].text == (
        "Standards Australia 2020, Quality management systems, AS/NZS ISO 9001:2016, "
        "Standards Australia, Sydney."
    )


def test_harvard_au_legal_empty_raises_value_error_and_control_bidi_sanitized() -> None:
    plugin = get_style("harvard_au")
    for bad_type in (SourceType.LEGISLATION, SourceType.CASE_LAW):
        bad = SourceCard(source_id="bad", source_type=bad_type)
        plan = plugin.plan_document((bad,))
        with pytest.raises(ValueError):
            plugin.render_bibliography(plan)

    dirty = SourceCard(
        source_id="d1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Karskens\u202e", given="Grace\x00"),),
        published_date=PartialDate(year=1997),
        title="The Rocks\u200f: early Sydney\x07",
        publisher="MUP\u202a",
        publisher_place="Carlton\u2066",
    )
    res = generate((dirty,), style_id="harvard_au")
    ref_text = res.entries[0].text
    for ch in ("\u202e", "\x00", "\u200f", "\x07", "\u202a", "\u2066"):
        assert ch not in ref_text


def test_harvard_au_generate_missing_fields_rules() -> None:
    # Book missing publisher_place -> flagged; non-DOI URL missing accessed_date -> flagged;
    # title-led UNSW film -> NOT flagged for missing authors; DOI journal -> NOT flagged for accessed_date.
    bk_no_place = SourceCard(
        source_id="B1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2020),
        title="Book without place",
        publisher="Routledge",
    )
    web_no_acc = SourceCard(
        source_id="W1",
        source_type=SourceType.WEBPAGE,
        authors=(Contributor(literal="UNSW Sydney", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="Page without accessed",
        url="https://example.org/page",
    )
    film = SourceCard(
        source_id="F1",
        source_type=SourceType.AUDIOVISUAL,
        raw_source_type="film",
        published_date=PartialDate(year=1979),
        title="My Brilliant Career",
        genre="motion picture",
        publisher="NSWFC",
        publisher_place="Sydney",
    )
    j_doi = SourceCard(
        source_id="J1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Lee", given="Sam"),),
        published_date=PartialDate(year=2023),
        title="Article with DOI",
        container_title="Policy Studies",
        volume="5",
        doi="10.1000/test",
        url="https://example.org/article",
    )
    res = generate((bk_no_place, web_no_acc, film, j_doi), style_id="harvard_au")
    by_id = {c.source_id: c.missing_fields for c in res.citations}
    assert "publisher_place" in by_id["B1"]
    assert "accessed_date" in by_id["W1"]
    assert "authors" not in by_id["F1"]
    assert "accessed_date" not in by_id["J1"]


# ---------------------------------------------------------------------------
# 4. Middle-initial preservation & _parse_common 3-way upgrades
# ---------------------------------------------------------------------------


def test_harvard_au_middle_initial_expansion_and_conversion_preservation() -> None:
    assert expand_stacked_initials("JA") == "J A"
    assert expand_stacked_initials("SR") == "S R"
    assert expand_stacked_initials("AJK") == "A J K"
    assert expand_stacked_initials("J-P") == "J-P"
    assert expand_stacked_initials("Grace") == "Grace"

    parsed = parse_references(
        "Smith, JA & Leeder, SR 2020, 'Urban rail policy', Transport Policy, vol. 12, no. 3, pp. 14-28, DOI:10.1000/rail.\n"
        "Karskens, G 1997, 'The Rocks', in SR Leeder & JA Smith (eds), Creating Australia, Allen & Unwin, Sydney, pp. 23-38."
    )
    assert len(parsed) == 2
    assert parsed[0].card is not None
    assert parsed[0].card.authors[0].given == "J A"
    assert parsed[0].card.authors[1].given == "S R"
    assert parsed[1].card is not None
    assert parsed[1].card.editors[0].given == "S R"
    assert parsed[1].card.editors[1].given == "J A"

    au_draft = TextDraftInput(
        body="Evidence shows gains (Smith & Leeder 2020, pp. 14-18).",
        references=(
            "Smith, JA & Leeder, SR 2020, 'Urban rail policy', "
            "Transport Policy, vol. 12, no. 3, pp. 14-28, DOI:10.1000/rail."
        ),
    )
    to_apa = convert(au_draft, target_style="apa7")
    assert to_apa.verdict == "ready", to_apa.summary
    assert to_apa.source_style_id == "harvard_au"
    assert "Smith, J. A., & Leeder, S. R. (2020)." in to_apa.converted_text

    to_ctr = convert(au_draft, target_style="harvard_ctr")
    assert to_ctr.verdict == "ready", to_ctr.summary
    assert to_ctr.source_style_id == "harvard_au"
    assert "Smith, J.A. and Leeder, S.R. (2020)" in to_ctr.converted_text


def test_parse_common_nested_parens_initials_comma_tracking_and_angle_url_stripping() -> None:
    # 1. Nested legal parens
    cits = parse_citations(
        "Statutes (Privacy Act 1988 (Cth), s. 13) and cases (Mabo v Queensland (No 2) 1992) apply."
    )
    assert len(cits) == 2
    assert cits[0].raw_text == "(Privacy Act 1988 (Cth), s. 13)"
    assert cits[0].cluster is not None
    assert cits[0].cluster.items[0].locator is not None
    assert cits[0].cluster.items[0].locator.value == "13"
    assert cits[1].raw_text == "(Mabo v Queensland (No 2) 1992)"

    # 2. Both inverted (Smith, A K 1979) and leading undotted (J Smith 2020) initials + comma tracking
    init_cits = parse_citations("Compare (Smith, A K 1979), (J Smith 2020), and (Smith, 2021).")
    assert len(init_cits) == 3
    m0 = init_cits[0].extra["parsed_items"][0]
    m1 = init_cits[1].extra["parsed_items"][0]
    m2 = init_cits[2].extra["parsed_items"][0]
    assert m0["lead_key"] == "smith" and m0["has_author_year_comma"] is False
    assert m1["lead_key"] == "smith" and m1["has_author_year_comma"] is False
    assert m2["lead_key"] == "smith" and m2["has_author_year_comma"] is True

    # 3. Angle-bracketed <URL> stripping leaves ZERO stray < or >
    rem, doi, url, _ax, _notes = strip_doi_and_urls_common(
        "UNSW Sydney, accessed 18 November 2024, <https://example.org/guide>."
    )
    assert url == "https://example.org/guide"
    assert doi == ""
    assert "<" not in rem and ">" not in rem


# ---------------------------------------------------------------------------
# 5. 3-way check() (UNSW tolerances, errors, italic exemptions, & negative guards)
# ---------------------------------------------------------------------------


def _save_unsw_docx_with_italics(path: Path) -> Path:
    doc = Document()
    doc.add_heading("Essay Title", level=1)
    doc.add_paragraph(
        "Early studies (Karskens 1997, p. 23; Leeder et al. 1996, pp. 70\u201375) and "
        "recent reports (Nguyen 2021; Taylor 2023; Gillard 2016) agree. "
        "Also see (My Brilliant Career, 1979), (Privacy Act 1988 (Cth), s. 13), "
        "(Mabo v Queensland (No 2) 1992), (Smith, A K 1979), and (J Smith 2020). "
        "Note that the survey accessed in 2020, viewed by staff, is not a citation."
    )
    doc.add_heading("References", level=1)

    # Roman-only UNSW thesis, unpublished conference paper, social media post (exempt from ref-missing-italics)
    doc.add_paragraph(
        "Gillard, J 2016, 'Education transforms futures', Twitter post, 7 March, "
        "viewed 15 April 2016, https://twitter.com/example/status/1."
    )

    p_k = doc.add_paragraph()
    p_k.add_run("Karskens, G 1997, ")
    p_k.add_run("The Rocks: life in early Sydney").italic = True
    p_k.add_run(", Melbourne University Press, Carlton.")

    p_l = doc.add_paragraph()
    p_l.add_run("Leeder, SR, Dobson, AJ, Gibbers, RW & Patel, NK 1996, 'Public health', ")
    p_l.add_run("Australian Health Review").italic = True
    p_l.add_run(", vol. 19, no. 2, pp. 70-85, https://doi.org/10.1071/AH960070.")

    p_mabo = doc.add_paragraph()
    p_mabo.add_run("Mabo v Queensland (No 2)").italic = True
    p_mabo.add_run(" (1992) 175 CLR 1.")

    p_film = doc.add_paragraph()
    p_film.add_run("My Brilliant Career").italic = True
    p_film.add_run(", 1979, motion picture, NSWFC, Sydney.")

    doc.add_paragraph("Nguyen, MA 2021, 'Urban water resilience', PhD thesis, UNSW Sydney.")

    p_priv = doc.add_paragraph()
    p_priv.add_run("Privacy Act 1988").italic = True
    p_priv.add_run(" (Cth).")

    p_sak = doc.add_paragraph()
    p_sak.add_run("Smith, AK 1979, ")
    p_sak.add_run("Economic history").italic = True
    p_sak.add_run(", Allen & Unwin, Sydney.")

    p_sj = doc.add_paragraph()
    p_sj.add_run("Smith, J 2020, ")
    p_sj.add_run("Modern policy").italic = True
    p_sj.add_run(", Allen & Unwin, Sydney.")

    doc.add_paragraph(
        "Taylor, S 2023, 'Grid storage models', paper presented at Energy Symposium, UNSW Sydney, Sydney, 12-14 November."
    )

    doc.save(str(path))
    return path


def test_check_harvard_au_clean_docx_exemptions_and_error_detection(tmp_path: Path) -> None:
    clean_docx = _save_unsw_docx_with_italics(tmp_path / "clean_unsw.docx")
    rep = check(clean_docx, style_id="harvard_au")
    assert rep.verdict == "ready", [(i.code, i.message) for i in rep.issues]

    # Missing italics on a book MUST still be flagged in .docx
    no_ital_doc = Document()
    no_ital_doc.add_paragraph("Evidence (Karskens 1997).")
    no_ital_doc.add_heading("References", level=1)
    no_ital_doc.add_paragraph("Karskens, G 1997, The Rocks: life in early Sydney, MUP, Carlton.")
    no_ital_path = tmp_path / "no_ital.docx"
    no_ital_doc.save(str(no_ital_path))
    rep_no_ital = check(no_ital_path, style_id="harvard_au")
    assert any(i.code == "ref-missing-italics" for i in rep_no_ital.issues)

    # Catch every UNSW violation in plain-text check()
    bad_draft = TextDraftInput(
        body=(
            "Comma error (Karskens, 1997). "
            "And in paren (Gerster and Basset 1987). "
            "Amp in narrative Gerster & Basset (1987). "
            "Four authors (Leeder, Dobson, Gibbers & Patel 1996). "
            "Wrong secondary (Gibbs 1981, as cited in Karskens 1997). "
            "Wrong no date (ArtsNSW no date)."
        ),
        references=(
            "ArtsNSW (no date) Annual grants. Available at: https://example.org (Accessed: 1 May 2024).\n"
            "Gerster, R and Basset, J (1987) Seizures of youth, Melbourne\n"
            "Karskens, G 1997, The Rocks, MUP, Carlton.\n"
            "Leeder, SR, Dobson, AJ, Gibbers, RW & Patel, NK 1996, 'Health', Journal, vol. 1, pp. 1-5."
        ),
    )
    rep_bad = check(bad_draft, style_id="harvard_au")
    assert rep_bad.verdict == "needs_input"
    codes = {i.code for i in rep_bad.issues}
    assert "intext-comma-in-harvard-au" in codes
    assert "intext-and-in-harvard-au-parenthetical" in codes
    assert "intext-ampersand-in-harvard-au-narrative" in codes
    assert "intext-et-al-cutoff-harvard-au" in codes
    assert "intext-secondary-connector-harvard-au" in codes
    assert "intext-nodate-format-harvard-au" in codes
    assert "ref-parenthesized-year-harvard-au" in codes
    assert "ref-nodate-format-harvard-au" in codes
    assert "ref-and-in-harvard-au" in codes
    assert "ref-available-at-in-harvard-au" in codes
    assert "ref-paren-accessed-in-harvard-au" in codes
    assert "ref-missing-terminal-period-harvard-au" in codes


# ---------------------------------------------------------------------------
# 6. All 6 conversion pairs (plain text + .docx + Shift+Enter + 3-way auto-detect)
# ---------------------------------------------------------------------------


def _sample_draft_for_style(style_id: str) -> TextDraftInput:
    if style_id == "harvard_ctr":
        return TextDraftInput(
            body=(
                "Evidence shows progress (Smith and Jones, 2023, pp. 14-18). "
                "Further work by Brown (2021) confirms this."
            ),
            references=(
                "Brown, K. (2021) Urban growth. London: Routledge.\n"
                "Smith, J.A. and Jones, B. (2023) 'Rail policy', Transport Policy, 12(3), pp. 14-28. Available at: doi:10.1000/rail."
            ),
        )
    if style_id == "apa7":
        return TextDraftInput(
            body=(
                "Evidence shows progress (Smith & Jones, 2023, pp. 14\u201318). "
                "Further work by Brown (2021) confirms this."
            ),
            references=(
                "Brown, K. (2021). Urban growth. Routledge.\n"
                "Smith, J. A., & Jones, B. (2023). Rail policy. Transport Policy, 12(3), 14\u201328. https://doi.org/10.1000/rail"
            ),
        )
    return TextDraftInput(
        body=(
            "Evidence shows progress (Smith & Jones 2023, pp. 14-18). "
            "Further work by Brown (2021) confirms this."
        ),
        references=(
            "Brown, K 2021, Urban growth, Routledge, London.\n"
            "Smith, JA & Jones, B 2023, 'Rail policy', Transport Policy, vol. 12, no. 3, pp. 14-28, DOI:10.1000/rail."
        ),
    )


@pytest.mark.parametrize(
    ("src_style", "tgt_style"),
    [
        ("harvard_ctr", "apa7"),
        ("apa7", "harvard_ctr"),
        ("harvard_ctr", "harvard_au"),
        ("harvard_au", "harvard_ctr"),
        ("apa7", "harvard_au"),
        ("harvard_au", "apa7"),
    ],
)
def test_convert_all_6_ordered_pairs_plain_text_and_docx(
    tmp_path: Path, src_style: str, tgt_style: str
) -> None:
    draft = _sample_draft_for_style(src_style)

    # 1. Plain-text conversion with source_style="auto"
    rep = convert(draft, target_style=tgt_style, source_style="auto")
    assert rep.source_style_id == src_style
    assert rep.target_style_id == tgt_style
    assert rep.verdict in {"ready", "needs_input"}, rep.summary
    assert rep.citations_converted == 2
    assert rep.references_converted == 2
    assert rep.prose_words_changed == 0

    if tgt_style == "harvard_au":
        assert "(Smith & Jones 2023, pp. 14-18)" in rep.converted_text
        assert "Smith, JA & Jones, B 2023," in rep.converted_text
        assert "DOI:10.1000/rail." in rep.converted_text
    elif tgt_style == "apa7":
        assert "(Smith & Jones, 2023, pp. 14\u201318)" in rep.converted_text
        assert "Smith, J. A., & Jones, B. (2023)." in rep.converted_text
        assert "https://doi.org/10.1000/rail" in rep.converted_text
    else:
        assert (
            "(Smith and Jones, 2023, pp. 14-18)" in rep.converted_text
            or "(Smith and Jones, 2023, pp. 14\u201318)" in rep.converted_text
        )
        assert "Smith, J.A. and Jones, B. (2023)" in rep.converted_text
        assert "Available at: https://doi.org/10.1000/rail" in rep.converted_text

    # 2. .docx conversion with auto-detection
    src_docx = tmp_path / f"{src_style}_to_{tgt_style}_in.docx"
    out_docx = tmp_path / f"{src_style}_to_{tgt_style}_out.docx"
    doc = Document()
    doc.add_paragraph(draft.body)
    doc.add_heading("References", level=1)
    for line in draft.references.splitlines():
        doc.add_paragraph(line)
    doc.save(str(src_docx))

    rep_docx = convert(src_docx, target_style=tgt_style, source_style="auto", output_docx=out_docx)
    assert rep_docx.source_style_id == src_style
    assert rep_docx.citations_converted == 2
    assert rep_docx.references_converted == 2
    assert out_docx.is_file()


def test_convert_unsw_docx_shift_enter_br_splitting_and_appendix_preserved(tmp_path: Path) -> None:
    src_docx = tmp_path / "unsw_br.docx"
    out_docx = tmp_path / "unsw_br_apa.docx"

    doc = Document()
    doc.add_paragraph("Studies confirm this (Karskens 1997; Smith & Jones 2023).")
    doc.add_heading("References", level=1)
    p = doc.add_paragraph()
    r1 = p.add_run("Karskens, G 1997, The Rocks, Melbourne University Press, Carlton.")
    r1._r.append(OxmlElement("w:br"))
    r2 = p.add_run(
        "Smith, JA & Jones, B 2023, 'Rail policy', Transport Policy, vol. 12, no. 3, pp. 14-28, DOI:10.1000/rail."
    )
    r2._r.append(OxmlElement("w:br"))
    p.add_run("Appendix A")
    doc.save(str(src_docx))

    rep = convert(src_docx, target_style="apa7", source_style="auto", output_docx=out_docx)
    assert rep.verdict == "ready", rep.summary
    assert rep.source_style_id == "harvard_au"
    assert rep.references_converted == 2
    assert rep.citations_converted == 1
    out_doc = Document(str(out_docx))
    all_text = "\n".join(par.text for par in out_doc.paragraphs)
    assert "(Karskens, 1997; Smith & Jones, 2023)" in all_text
    assert "Smith, J. A., & Jones, B. (2023)." in all_text
    assert "Appendix A" in all_text


def test_convert_clean_harvard_au_auto_detect_not_mixed_and_ambiguous_et_al_elided() -> None:
    # Clean harvard_au combining '&' + 'n.d.' + 'cited in' MUST auto-detect as harvard_au (NEVER mixed-source-style!)
    clean_au = TextDraftInput(
        body=(
            "Policy shifts (Gerster & Basset 1987) and undated notes (ArtsNSW n.d.) "
            "align with secondary claims (Gibbs 1981, cited in Gerster & Basset 1987)."
        ),
        references=(
            "ArtsNSW n.d., Annual grants, ArtsNSW, accessed 10 May 2024, <https://example.org/grants>.\n"
            "Gerster, R & Basset, J 1987, Seizures of youth, Hyland House, Melbourne."
        ),
    )
    rep = convert(clean_au, target_style="apa7", source_style="auto")
    assert rep.verdict == "ready", rep.summary
    assert rep.source_style_id == "harvard_au"
    assert rep.citations_converted == 3
    assert "(Gibbs, 1981, as cited in Gerster & Basset, 1987)" in rep.converted_text

    # Truly mixed UNSW + APA body -> refused as mixed-source-style
    mixed_au_apa = TextDraftInput(
        body="First (Karskens 1997) and second (Smith, 2020).",
        references=(
            "Karskens, G 1997, The Rocks, MUP, Carlton.\nSmith, A. (2020). Policy. Routledge."
        ),
    )
    rep_mix = convert(mixed_au_apa, target_style="harvard_ctr", source_style="auto")
    assert rep_mix.verdict == "refused"
    assert rep_mix.issues[0].code == "mixed-source-style"

    # Style-neutral ambiguous input -> refused as ambiguous-source-style (never guesses "the other style")
    neutral = TextDraftInput(body="Smith (2020) argued this.", references="")
    rep_amb = convert(neutral, target_style="harvard_au", source_style="auto")
    assert rep_amb.verdict == "refused"
    assert rep_amb.issues[0].code == "ambiguous-source-style"

    # APA -> harvard_au: ambiguous-et-al, elided-author-list, and original-date-omitted warnings
    apa_edge = TextDraftInput(
        body="See (Adams et al., 2021) and (Freud, 1900/2020).",
        references=(
            "Adams, A., Baker, B., ... Zeller, Z. (2021). Big consortium study. Nature, 500(1), 1\u201310.\n"
            "Freud, S. (2020). Interpretation of dreams. Classic Press. (Original work published 1900)"
        ),
    )
    rep_edge = convert(apa_edge, target_style="harvard_au", source_style="apa7")
    assert rep_edge.verdict == "needs_input"
    edge_codes = {i.code for i in rep_edge.issues}
    assert "elided-author-list" in edge_codes
    assert "original-date-omitted" in edge_codes

    # APA 3-vs-4 ambiguous et al. with unknown author count (has_et_al and <4 authors in ref)
    apa_et_al_amb = TextDraftInput(
        body="See (Adams et al., 2021).",
        references="Adams, A., et al. (2021). Short list study. Nature, 500(1), 1\u201310.",
    )
    rep_et = convert(apa_et_al_amb, target_style="harvard_au", source_style="apa7")
    assert rep_et.verdict == "needs_input"
    assert any(i.code == "ambiguous-et-al-expansion" for i in rep_et.issues)
    assert "(Adams et al., 2021)" in rep_et.converted_text


# ---------------------------------------------------------------------------
# 7. Adversarial ReDoS / O(n) linear-time guarantees
# ---------------------------------------------------------------------------


def test_harvard_au_and_parse_common_adversarial_redos_linear_time() -> None:
    payloads = (
        " " * 20_000 + "2020, end",
        "<https://example.org/" + "a" * 5_000,
        "(" * 5_000 + "Smith 2020" + ")" * 5_000,
        "Smith, " + "A, " * 2_000 + "2020, 'Title'",
        "Author, A " + "1999 " * 500 + "accessed 10 May 2024, <https://example.org>",
        "Karskens, G 1997, '" + "a" * 10_000 + "', Journal, vol. 1.",
    )
    t0 = time.perf_counter()
    for p in payloads:
        split_unsw_author_year(p)
        strip_doi_and_urls_common(p)
        iter_balanced_paren_spans(p)
        parse_citations(p)
        parse_references(p)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5, f"Adversarial parsing took {elapsed:.3f}s (expected <0.5s)"


# ---------------------------------------------------------------------------
# 8. Film/AV Alignment, AU Legal Auto-Detect, Italic Exemptions & Security Hardening
# ---------------------------------------------------------------------------


def test_unsw_film_descriptor_check_convert_and_av_parsing() -> None:
    # 1. Valid film card with genre="film" (emits "film", not "motion picture")
    film_card = SourceCard(
        source_id="f1",
        source_type=SourceType.AUDIOVISUAL,
        raw_source_type="film",
        published_date=PartialDate(year=1979),
        title="My Brilliant Career",
        genre="film",
        publisher="NSWFC",
        publisher_place="Sydney",
    )
    gen = generate((film_card,), style_id="harvard_au")
    assert gen.citations[0].parenthetical == "(My Brilliant Career, 1979)"
    assert gen.entries[0].text == "My Brilliant Career, 1979, film, NSWFC, Sydney."

    draft = TextDraftInput(
        body=f"Australian cinema evolved {gen.citations[0].parenthetical}.",
        references=gen.entries[0].text,
    )
    chk = check(draft, style_id="harvard_au")
    assert chk.verdict == "ready", [(i.code, i.message) for i in chk.issues]

    conv = convert(draft, target_style="apa7", source_style="auto")
    assert conv.verdict in {"ready", "needs_input"}, conv.summary
    assert conv.source_style_id == "harvard_au"
    assert conv.references_converted == 1
    assert conv.citations_converted == 1

    # 2. Canonical UNSW audiovisual lines parse back as SourceType.AUDIOVISUAL (not BOOK)
    av_lines = [
        "My Brilliant Career, 1979, motion picture, NSWFC, Sydney.",
        "My Brilliant Career, 1979, film, NSWFC, Sydney.",
        "Four Corners 2024, television program, ABC, Sydney, 14 May.",
        "Climate briefing 2024, online video, 10 June, YouTube, accessed 12 June 2024, <https://example.org/v>.",
        "Lingua Franca 2007, podcast radio programme, ABC Radio National, 16 June, accessed 20 June 2007, <https://example.org/p>.",
    ]
    parsed = parse_references(av_lines)
    for cand, raw_l in zip(parsed, av_lines, strict=True):
        assert cand.card is not None, raw_l
        assert cand.card.source_type == SourceType.AUDIOVISUAL, (raw_l, cand.card.source_type)


def test_au_legal_case_law_and_legislation_auto_detect_and_convert() -> None:
    case_draft = TextDraftInput(
        body="See (Mabo v Queensland (No 2) 1992).",
        references="Mabo v Queensland (No 2) (1992) 175 CLR 1.",
    )
    for tgt in ("apa7", "harvard_ctr"):
        rep = convert(case_draft, target_style=tgt, source_style="auto")
        assert rep.verdict != "refused", (tgt, rep.summary, rep.issues)
        assert rep.source_style_id == "harvard_au", (tgt, rep.source_style_id)
        assert rep.citations_converted == 1, (tgt, rep.summary)
        assert rep.references_converted == 1, (tgt, rep.summary)

    leg_draft = TextDraftInput(
        body="Protection applies (Privacy Act 1988 (Cth), s. 13).",
        references="Privacy Act 1988 (Cth).",
    )
    for tgt in ("apa7", "harvard_ctr"):
        rep = convert(leg_draft, target_style=tgt, source_style="auto")
        assert rep.verdict != "refused", (tgt, rep.summary, rep.issues)
        assert rep.source_style_id == "harvard_au", (tgt, rep.source_style_id)
        assert rep.citations_converted == 1, (tgt, rep.summary)
        assert rep.references_converted == 1, (tgt, rep.summary)

    # Negative guards: UK CTR and US APA legal drafts must NOT falsely trigger harvard_au or mixed-source-style
    uk_ctr_draft = TextDraftInput(
        body="See (R (Miller) v Prime Minister, 2019) and (Smith and Jones, 2020).",
        references=(
            "R (Miller) v Prime Minister [2019] UKSC 41.\n"
            "Smith, A. and Jones, B. (2020) Public law. London: Oxford University Press."
        ),
    )
    uk_conv = convert(uk_ctr_draft, target_style="apa7", source_style="auto")
    assert uk_conv.verdict != "refused", (uk_conv.summary, uk_conv.issues)
    assert uk_conv.source_style_id == "harvard_ctr"

    us_apa_draft = TextDraftInput(
        body="See (Brown v. Board of Education, 1954) and (Smith & Jones, 2020).",
        references=(
            "Brown v. Board of Education, 347 U.S. 483 (1954).\n"
            "Smith, A., & Jones, B. (2020). Constitutional history. Oxford University Press."
        ),
    )
    us_conv = convert(us_apa_draft, target_style="harvard_au", source_style="auto")
    assert us_conv.verdict != "refused", (us_conv.summary, us_conv.issues)
    assert us_conv.source_style_id == "apa7"


def test_unsw_roman_only_conference_paper_and_dateless_social_media_exempt(
    tmp_path: Path,
) -> None:
    doc = Document()
    doc.add_paragraph("Findings align (Gillard 2016; Taylor 2023).")
    doc.add_heading("References", level=1)
    doc.add_paragraph("Gillard, J 2016, 'Education transforms futures', social media post.")
    doc.add_paragraph("Taylor, S 2023, 'Grid storage', conference paper.")
    path = tmp_path / "roman_exempt.docx"
    doc.save(str(path))

    rep = check(path, style_id="harvard_au")
    assert rep.verdict == "ready", [(i.code, i.message) for i in rep.issues]
    assert not any(i.code == "ref-missing-italics" for i in rep.issues)


def test_unsw_security_bounds_control_bidi_and_url_angle_encoding() -> None:
    from camp_cite.coerce import MAX_CONTRIBUTOR_COUNT
    from camp_cite.styles._parse_common import parse_natural_editors
    from camp_cite.styles.harvard_au._common import RunBuilder, append_unsw_online_tail

    # 1. Translator clause bounded & parse_natural_editors capped at MAX_CONTRIBUTOR_COUNT
    many_eds = ", ".join(f"A Person{i}" for i in range(MAX_CONTRIBUTOR_COUNT + 50))
    parsed_eds = parse_natural_editors(many_eds)
    assert len(parsed_eds) <= MAX_CONTRIBUTOR_COUNT

    long_trans_ref = f"Smith, A 2020, Book title, trans. {'A ' * 130}Translator, MUP, Sydney."
    parsed_tr = parse_references(long_trans_ref)
    assert parsed_tr[0].card is not None
    assert len(parsed_tr[0].card.translators) == 0  # >240-char translator clause safely rejected

    # 2. Control/bidi stripped on plain-text parse and check() issue messages
    dirty_ref = "Smith, JA\u202e 2020, 'Clean\x07 title', Journal\u200f, vol. 1, pp. 1-5."
    cand = parse_references(dirty_ref)[0]
    assert cand.card is not None
    assert "\u202e" not in cand.card.authors[0].family
    assert "\x07" not in cand.card.title
    assert "\u200f" not in cand.card.container_title

    dirty_check = check(
        TextDraftInput(
            body="Bad citation (Smith\u202e, 2020\x07) and (Jones\u200f and Lee 2021).",
            references="Smith, A 2020, Title, Pub, Sydney.",
        ),
        style_id="harvard_au",
    )
    assert dirty_check.issues
    for issue in dirty_check.issues:
        for ch in ("\u202e", "\x07", "\u200f"):
            assert ch not in issue.message, issue.message

    # 3. Literal < / > in URL percent-encoded before wrapping in <URL>
    b = RunBuilder()
    card_angle_url = SourceCard(
        source_id="u1",
        source_type=SourceType.WEBPAGE,
        url="https://example.org/q?a=1<2>3",
        accessed_date=PartialDate(year=2024, month=5, day=1),
    )
    append_unsw_online_tail(b, card_angle_url)
    assert "<https://example.org/q?a=1%3C2%3E3>" in b.text
    assert b.text.count("<") == 1 and b.text.count(">") == 1


# ---------------------------------------------------------------------------
# 9. Audit Regressions (Parsing, Legal/AV/AI Templates, Negative Guards, Convert)
# ---------------------------------------------------------------------------


def test_parse_common_nd_suffix_legal_titles_doi_parens_particles_and_narrative_a() -> None:
    from camp_cite.styles._parse_common import (
        extract_doi_or_url,
        extract_narrative_author_span,
        is_plausible_author_phrase,
        normalize_year_token,
        parse_reference_author_slot,
    )

    assert normalize_year_token("n.d.a") == ("nda", "no_date", None, "a")
    assert normalize_year_token("n.d.b") == ("ndb", "no_date", None, "b")
    assert normalize_year_token("n.d.") == ("nd", "no_date", None, "")
    assert normalize_year_token("n.d") == ("nd", "no_date", None, "")
    assert normalize_year_token("no date") == ("nd", "no_date", None, "")
    assert normalize_year_token("in press a") == ("inpressa", "in_press", None, "a")
    assert normalize_year_token("forthcoming b") == ("forthcomingb", "forthcoming", None, "b")

    assert is_plausible_author_phrase("Data Security Law of the People's Republic of China") is True
    assert is_plausible_author_phrase("Data Protection Act") is True
    assert is_plausible_author_phrase("Data analysis of urban trends") is False
    assert is_plausible_author_phrase("data protection act") is False

    doi_val, _u, _ax = extract_doi_or_url("DOI:10.1016/S0140-6736(20)30183-5)")
    assert doi_val == "10.1016/S0140-6736(20)30183-5"
    parsed_doi_ref = parse_references(
        "Smith, JA 2020, 'Clinical trial', The Lancet, vol. 395, pp. 1-5, DOI:10.1016/S0140-6736(20)30183-5."
    )[0]
    assert parsed_doi_ref.card is not None
    assert parsed_doi_ref.card.doi == "10.1016/S0140-6736(20)30183-5"

    gaulle, _ed, _et, _w = parse_reference_author_slot("Gaulle, C de")
    assert len(gaulle) == 1
    assert (gaulle[0].family, gaulle[0].given, gaulle[0].dropping_particle) == ("Gaulle", "C", "de")

    who_reg, _ed2, _et2, _w2 = parse_reference_author_slot(
        "World Health Organization, Regional Office"
    )
    assert len(who_reg) == 1
    assert who_reg[0].is_organisation is True
    assert who_reg[0].literal == "World Health Organization, Regional Office"

    txt1 = "As A Smith (1979) and A K Smith (1980) noted, A (1979) is not an author."
    sp1 = extract_narrative_author_span(txt1, txt1.index("(1979)"))
    sp2 = extract_narrative_author_span(txt1, txt1.index("(1980)"))
    sp3 = extract_narrative_author_span(txt1, txt1.rindex("(1979)"))
    assert sp1 is not None and sp1[1] == "A Smith"
    assert sp2 is not None and sp2[1] == "A K Smith"
    assert sp3 is None


def test_docx_shift_enter_legal_long_authors_and_unsw_parser_hardening(tmp_path: Path) -> None:
    from camp_cite.docx_io import _has_reference_entry_date

    assert _has_reference_entry_date("Privacy Act 1988 (Cth).") is True
    assert _has_reference_entry_date("O'Brien v Commonwealth [2021] FedCFamC1F 42.") is True
    assert _has_reference_entry_date("Smith, A in press a, 'Title', Journal, vol. 1.") is True
    assert _has_reference_entry_date("Smith, A forthcoming b, 'Title', Journal, vol. 1.") is True
    long_authors = ", ".join(f"Author{i}, A" for i in range(1, 36)) + " & Last, Z"
    long_ref = f"{long_authors} 2024, 'Mega consortium', Nature, vol. 600, pp. 1-10."
    assert len(long_authors) > 400
    assert _has_reference_entry_date(long_ref) is True
    long_parsed = parse_references(long_ref)[0]
    assert long_parsed.card is not None and len(long_parsed.card.authors) == 36

    # Shift+Enter splitting with AU statute + neutral case
    src_docx = tmp_path / "legal_br.docx"
    doc = Document()
    doc.add_paragraph("See (Privacy Act 1988 (Cth)) and (O'Brien v Commonwealth 2021).")
    doc.add_heading("References", level=1)
    p = doc.add_paragraph()
    r1 = p.add_run("O'Brien v Commonwealth [2021] FedCFamC1F 42.")
    r1._r.append(OxmlElement("w:br"))
    p.add_run("Privacy Act 1988 (Cth).")
    doc.save(str(src_docx))
    chk_br = check(src_docx, style_id="harvard_au")
    assert chk_br.coverage.references_scanned == 2

    # Concatenated 2-entry string never greedily matches _UNSW_AU_LEG_RE
    concat = (
        "Smith, A 2020, 'Title', Journal, vol. 1, pp. 1-5, DOI:10.1000/a. Privacy Act 1988 (Cth)."
    )
    c_concat = parse_references(concat)[0]
    assert c_concat.card is None or c_concat.card.source_type != SourceType.LEGISLATION

    # Online tail stripped before legal parsing
    leg_online = parse_references(
        "Privacy Act 1988 (Cth), accessed 14 May 2024, <https://example.org/act>."
    )[0]
    assert leg_online.card is not None
    assert leg_online.card.source_type == SourceType.LEGISLATION
    assert leg_online.card.url == "https://example.org/act"
    assert leg_online.card.accessed_date is not None and leg_online.card.accessed_date.year == 2024

    # Apostrophe case name + mixed-case/digit neutral court codes
    for case_line in (
        "O'Brien v Commonwealth [2021] FedCFamC1F 42.",
        "Smith v Jones [2018] FamCA 101.",
        "R v Smith [2019] 1 WLR 123.",
    ):
        c_case = parse_references(case_line)[0]
        assert c_case.card is not None and c_case.card.source_type == SourceType.CASE_LAW, case_line

    # Authorless UNSW entries (single-quoted + edition Branch B)
    anon_q = parse_references(
        "'Urban policy brief' 2020, Journal of Urban Policy, vol. 10, pp. 1-5."
    )[0]
    assert anon_q.card is not None
    assert anon_q.card.authors == ()
    assert anon_q.card.title == "Urban policy brief"
    assert anon_q.card.source_type == SourceType.JOURNAL_ARTICLE

    anon_ed = parse_references(
        "Style manual for authors, editors and printers 2002, 6th edn, Wiley, Milton."
    )[0]
    assert anon_ed.card is not None
    assert anon_ed.card.authors == ()
    assert anon_ed.card.title == "Style manual for authors, editors and printers"
    assert anon_ed.card.edition == "6th"

    # Conference day range, Working Paper No. 4, software bracket genre, Washington Post != social
    conf_c = parse_references(
        "Taylor, S 2024, 'Grid storage', paper presented at Energy Summit, UNSW, Sydney, 12-14 May."
    )[0]
    assert conf_c.card is not None and conf_c.card.source_type == SourceType.CONFERENCE_PAPER
    assert conf_c.card.published_date is not None
    assert (conf_c.card.published_date.day, conf_c.card.published_date.end_day) == (12, 14)

    rep_c = parse_references("Jones, B 2023, Housing supply, Working Paper No. 4, AHURI, Sydney.")[
        0
    ]
    assert rep_c.card is not None and rep_c.card.source_type == SourceType.REPORT
    assert rep_c.card.report_number == "Working Paper No. 4"

    sw_c = parse_references(
        "OpenAI. 2025, ChatGPT [Large language model], Retrieved February 27, 2025, from https://example.org/ai"
    )[0]
    assert sw_c.card is not None and sw_c.card.source_type == SourceType.SOFTWARE
    assert sw_c.card.title == "ChatGPT" and sw_c.card.genre == "Large language model"

    for paper in ("The Washington Post", "New York Post", "South China Morning Post"):
        news_c = parse_references(f"Lee, C 2024, 'Market report', {paper}, 14 May, p. 3.")[0]
        assert news_c.card is not None and news_c.card.source_type == SourceType.NEWS_ARTICLE
        assert news_c.card.container_title == paper


def test_engine_audit_fixes_and_negative_context_guards(tmp_path: Path) -> None:
    # 1. Statute with "and" + narrative secondary with 2+ secondary authors convert cleanly
    draft = TextDraftInput(
        body=(
            "Under consumer law (Competition and Consumer Act 2010 (Cth), s. 18), "
            "Gibbs (1981, p. 39, cited in Bowden & Marton 1998, p. 35) supports this."
        ),
        references=(
            "Bowden, J & Marton, F 1998, The university of learning, Kogan Page, London.\n"
            "Competition and Consumer Act 2010 (Cth)."
        ),
    )
    chk = check(draft, style_id="harvard_au")
    assert chk.verdict == "ready", [(i.code, i.message) for i in chk.issues]
    conv = convert(draft, target_style="apa7", source_style="auto")
    assert conv.verdict != "refused", (conv.summary, conv.issues)
    assert conv.source_style_id == "harvard_au"
    assert conv.citations_converted == 2

    # 2. Lead-author initial narrowing in convert() for UNSW inverted and APA leading initials
    same_sur_au = TextDraftInput(
        body="See (Smith, A K 2020) and A K Smith (2020) versus (Smith, J R 2020).",
        references=(
            "Smith, AK 2020, First study, MUP, Melbourne.\n"
            "Smith, JR 2020, Second study, MUP, Melbourne."
        ),
    )
    conv_init = convert(same_sur_au, target_style="apa7", source_style="auto")
    assert conv_init.verdict in {"ready", "needs_input"}, conv_init.summary
    assert conv_init.citations_converted == 3
    assert "(A. K. Smith, 2020)" in conv_init.converted_text
    assert "(J. R. Smith, 2020)" in conv_init.converted_text

    # 3. Negative-context guards in docx check()
    neg_doc = Document()
    neg_doc.add_paragraph("See (Lee 2024), (Smith, 2020), and (Taylor 2023).")
    neg_doc.add_heading("References", level=1)
    neg_doc.add_paragraph("Lee, C 2024, 'Policy update', The Washington Post, 14 May, p. 3.")
    neg_doc.add_paragraph("Smith, A 2020, Culture, film and society, Film Studies Press, Sydney.")
    neg_doc.add_paragraph(
        "Taylor, S 2023, 'A study of a paper presented at parliament', Journal of Law, vol. 2, pp. 1-5."
    )
    neg_path = tmp_path / "neg_guards.docx"
    neg_doc.save(str(neg_path))
    neg_chk = check(neg_path, style_id="harvard_au")
    italic_locs = {i.location for i in neg_chk.issues if i.code == "ref-missing-italics"}
    assert "References entry #1" in italic_locs  # The Washington Post is NOT social media exempt
    assert "References entry #3" in italic_locs  # 'paper presented at' inside title is NOT exempt
    assert any(i.code == "intext-comma-in-harvard-au" for i in neg_chk.issues)  # book != film

    # 4. Multi-volume CTR book (, vol. 2) must NOT trigger mixed-source-style
    vol_ctr = TextDraftInput(
        body="See (Smith and Jones, 2020).",
        references="Smith, A. and Jones, B. (2020) History of art, vol. 2. London: Thames.",
    )
    conv_vol = convert(vol_ctr, target_style="apa7", source_style="auto")
    assert conv_vol.verdict != "refused", (conv_vol.summary, conv_vol.issues)
    assert conv_vol.source_style_id == "harvard_ctr"

    # 5. PRC case with docket year (2013) + trailing (Supreme People's Court 2014) -> ready
    prc_draft = TextDraftInput(
        body="Competition doctrine evolved (Beijing Qihu v Tencent 2014).",
        references=(
            "Beijing Qihu v Tencent (2013) Min San Zhong Zi No. 4 (Supreme People's Court 2014)."
        ),
    )
    prc_chk = check(prc_draft, style_id="harvard_au")
    assert prc_chk.verdict == "ready", [(i.code, i.message) for i in prc_chk.issues]

    # 6. Sort order: n.d. before in press matches HarvardAuPlugin
    sort_draft = TextDraftInput(
        body="Works (Smith n.d.; Smith in press) align.",
        references=(
            "Smith, A n.d., Earlier undated work, Press, Sydney.\n"
            "Smith, A in press, Forthcoming work, Press, Sydney."
        ),
    )
    sort_chk = check(sort_draft, style_id="harvard_au")
    assert not any(i.code == "ref-alphabetical-order" for i in sort_chk.issues)

    # 7. AU statute has no false missing_fields=("legal_citation",)
    au_stat = SourceCard(
        source_id="L1",
        source_type=SourceType.LEGISLATION,
        title="Privacy Act",
        jurisdiction="AU",
        published_date=PartialDate(year=1988),
    )
    gen_stat = generate((au_stat,), style_id="harvard_au")
    assert "legal_citation" not in gen_stat.citations[0].missing_fields
    assert gen_stat.citations[0].parenthetical == "(Privacy Act 1988 (Cth))"
    assert gen_stat.entries[0].text == "Privacy Act 1988 (Cth)."

    # 8. Convert parsed SOFTWARE / DATASET / CONFERENCE_PAPER cards + bare AI URL exempt + film 'and'
    sw_draft = TextDraftInput(
        body="AI tools (OpenAI 2025) and film (Pride and Prejudice, 1995) matter.",
        references=(
            "OpenAI. 2025, ChatGPT [Large language model], https://example.org/ai\n"
            "Pride and Prejudice, 1995, film, BBC, London."
        ),
    )
    sw_chk = check(sw_draft, style_id="harvard_au")
    assert sw_chk.verdict == "ready", [(i.code, i.message) for i in sw_chk.issues]
    sw_conv = convert(sw_draft, target_style="apa7", source_style="harvard_au")
    assert sw_conv.references_converted == 2


def test_registry_and_harvard_au_template_and_plugin_fixes() -> None:
    from camp_cite.registry import resolve_style_alias
    from camp_cite.styles.harvard_au._authors import is_unsw_title_led_av
    from camp_cite.styles.harvard_au._common import RunBuilder, format_container_title
    from camp_cite.styles.harvard_au._extended import is_unsw_film

    assert resolve_style_alias("Harvard (Australian/UNSW)") == "harvard_au"

    # TV episode translated_title before year and single-quoted roman in-text
    ep = SourceCard(
        source_id="ep1",
        source_type=SourceType.AUDIOVISUAL,
        raw_source_type="tv_episode",
        title="Episode one",
        translated_title="First episode",
        container_title="The series: life in Sydney",
        published_date=PartialDate(year=2022),
        publisher="ABC",
        publisher_place="Sydney",
    )
    gen_ep = generate((ep,), style_id="harvard_au")
    assert "'Episode one' [First episode] 2022," in gen_ep.entries[0].text
    assert gen_ep.citations[0].parenthetical == "('Episode one' 2022)"
    assert not any(r.italic for r in gen_ep.citations[0].parenthetical_runs)
    assert format_container_title(ep, target_casing="sentence") == "The series: life in Sydney"

    # Authorless AI + bracket stripping on genre
    ai_anon = SourceCard(
        source_id="ai1",
        source_type=SourceType.SOFTWARE,
        title="ChatGPT",
        genre="[Large language model]",
        published_date=PartialDate(year=2025),
    )
    gen_ai = generate((ai_anon,), style_id="harvard_au")
    assert gen_ai.entries[0].text == "ChatGPT 2025 [Large language model]."

    # Film vs documentary vs microfilm alignment
    doc_card = SourceCard(
        source_id="d1",
        source_type=SourceType.AUDIOVISUAL,
        title="Our Planet",
        genre="documentary",
        published_date=PartialDate(year=2019),
    )
    micro_card = SourceCard(
        source_id="m1",
        source_type=SourceType.AUDIOVISUAL,
        authors=(Contributor(family="Smith", given="A"),),
        title="Archival roll",
        genre="microfilm",
        published_date=PartialDate(year=1990),
    )
    assert is_unsw_film(doc_card) is True and is_unsw_title_led_av(doc_card) is True
    assert is_unsw_film(micro_card) is False and is_unsw_title_led_av(micro_card) is False

    # Authored BOOK editors + volume; BOOK_CHAPTER translators + volume + blank editor guard
    bk = SourceCard(
        source_id="b1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="A"),),
        editors=(Contributor(family="Jones", given="B"),),
        volume="2",
        title="Collected works",
        published_date=PartialDate(year=2020),
        publisher="MUP",
        publisher_place="Melbourne",
    )
    ch = SourceCard(
        source_id="c1",
        source_type=SourceType.BOOK_CHAPTER,
        authors=(Contributor(family="Lee", given="C"),),
        editors=(Contributor(),),
        translators=(Contributor(family="Brown", given="D"),),
        volume="3",
        title="Chapter one",
        container_title="Anthology: early writings",
        published_date=PartialDate(year=2021),
        publisher="MUP",
        publisher_place="Melbourne",
        pages="10-20",
    )
    gen_bk = generate((bk, ch), style_id="harvard_au")
    by_id = {e.source_id: e.text for e in gen_bk.entries}
    assert "vol. 2, ed. B Jones," in by_id["b1"]
    assert "in Anthology: early writings, vol. 3, trans. D Brown," in by_id["c1"]
    assert "in  (ed.)" not in by_id["c1"]

    # RunBuilder.ensure_period strips trailing comma + yearless conference_date keeps published year
    rb = RunBuilder()
    rb.append("Smith, A 2020,")
    rb.ensure_period()
    assert rb.text == "Smith, A 2020."

    conf_yearless = SourceCard(
        source_id="cf1",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Taylor", given="S"),),
        title="Storage",
        conference_name="Energy Summit",
        published_date=PartialDate(year=2024),
        conference_date=PartialDate(month=5, day=12),
    )
    gen_cf = generate((conf_yearless,), style_id="harvard_au")
    assert "Taylor, S 2024," in gen_cf.entries[0].text
    assert "n.d." not in gen_cf.entries[0].text

    # Sole-org disambiguation unified with/without organisation_abbreviation
    org1 = SourceCard(
        source_id="o1",
        source_type=SourceType.REPORT,
        authors=(
            Contributor(
                literal="World Health Organization",
                is_organisation=True,
                organisation_abbreviation="WHO",
            ),
        ),
        title="Alpha report",
        published_date=PartialDate(year=2023),
    )
    org2 = SourceCard(
        source_id="o2",
        source_type=SourceType.REPORT,
        authors=(Contributor(literal="World Health Organization", is_organisation=True),),
        title="Beta report",
        published_date=PartialDate(year=2023),
    )
    gen_orgs = generate((org1, org2), style_id="harvard_au")
    assert gen_orgs.entries[0].year_display == "2023a"
    assert gen_orgs.entries[1].year_display == "2023b"

    # Standalone HarvardAuPlugin.check() ignores (1788) and "no date" inside titles & v. cases
    plugin = HarvardAuPlugin()
    rep = plugin.check(
        (),
        references=(
            "Karskens, G 1997, 'The Rocks (1788): no date noted', Journal, vol. 1, pp. 1-5.",
            "Brown v. Board of Education (1954) 347 U.S. 483.",
        ),
    )
    assert rep.verdict == "ready", rep.issues


def test_parse_common_contributor_cap_and_unsw_tail_regex_linear_time() -> None:
    from camp_cite.coerce import MAX_CONTRIBUTOR_COUNT
    from camp_cite.styles._parse_common import parse_reference_author_slot
    from camp_cite.styles.harvard_au._parse import (
        _PAREN_VERSION_TAIL_RE,
        _TRAILING_BRACKET_GENRE_RE,
    )

    huge_slot = ", ".join(f"Author{i}, A" for i in range(MAX_CONTRIBUTOR_COUNT + 60))
    contribs, _ed, _et, _w = parse_reference_author_slot(huge_slot)
    assert len(contribs) == MAX_CONTRIBUTOR_COUNT

    # Raw space runs against trailing bracket/version regexes stay strictly O(1)/O(N)
    timings: list[float] = []
    for n in (4_000, 8_000, 16_000):
        payload = "Title" + " " * n + "X"
        t0 = time.process_time()
        assert _TRAILING_BRACKET_GENRE_RE.search(payload) is None
        assert _PAREN_VERSION_TAIL_RE.search(payload) is None
        parse_references(f"OpenAI. 2025, {payload}, Press, Sydney.")
        timings.append(time.process_time() - t0)
    assert max(timings) < 0.5, timings
