"""Exhaustive APA 7th Edition CSL regression suite for camp_cite.styles.apa7."""

from __future__ import annotations

import time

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
from camp_cite.registry import get_style, list_styles, resolve_style_alias
from camp_cite.styles.base import StylePlugin


def _apa():
    return get_style("apa7")


def test_apa7_registration_aliases_and_metadata() -> None:
    plugin = _apa()
    assert isinstance(plugin, StylePlugin)

    for alias in ("apa", "apa7", "apa_7", "apa 7", "apa 7th", "apa 7th edition", "APA 7th Edition"):
        assert resolve_style_alias(alias) == "apa7"
        assert get_style(alias).metadata.style_id == "apa7"

    meta = plugin.metadata
    assert meta.style_id == "apa7"
    assert meta.display_name == "APA 7th Edition"
    assert meta.family == "author_date"
    assert meta.default_heading == "References"
    assert meta.bibliography_layout.heading_alignment == "center"
    assert meta.bibliography_layout.heading_bold is True
    assert meta.bibliography_layout.page_break_before is True
    assert meta.bibliography_layout.line_spacing == 2.0
    assert meta.bibliography_layout.hanging_indent_inches == 0.5
    assert meta.capabilities.supports_secondary_citations is True
    assert meta.capabilities.supports_disambiguation_letters is True
    assert meta.capabilities.supports_group_abbreviations is True
    assert any(m.style_id == "apa7" for m in list_styles())


def test_in_text_one_two_three_plus_authors_parenthetical_and_narrative() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="s1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="One author study",
            container_title="Journal of Testing",
        ),
        SourceCard(
            source_id="s2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Ben"),
            ),
            published_date=PartialDate(year=2020),
            title="Two author study",
            container_title="Journal of Testing",
        ),
        SourceCard(
            source_id="s3",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Taylor", given="Clara"),
                Contributor(family="Patel", given="Raj"),
                Contributor(family="Chen", given="Lin"),
            ),
            published_date=PartialDate(year=2021),
            title="Three author study",
            container_title="Journal of Testing",
        ),
    )
    c1p = CitationCluster("c1p", "parenthetical", (CitationItem("s1"),), 0)
    c1n = CitationCluster("c1n", "narrative", (CitationItem("s1"),), 1)
    c2p = CitationCluster("c2p", "parenthetical", (CitationItem("s2"),), 2)
    c2n = CitationCluster("c2n", "narrative", (CitationItem("s2"),), 3)
    c3p = CitationCluster("c3p", "parenthetical", (CitationItem("s3"),), 4)
    c3n = CitationCluster("c3n", "narrative", (CitationItem("s3"),), 5)

    plan = plugin.plan_document(cards, (c1p, c1n, c2p, c2n, c3p, c3n))
    assert plugin.render_cluster(c1p, plan).inline_text == "(Smith, 2020)"
    assert plugin.render_cluster(c1n, plan).inline_text == "Smith (2020)"
    # & inside parentheses, "and" in narrative prose
    assert plugin.render_cluster(c2p, plan).inline_text == "(Smith & Jones, 2020)"
    assert plugin.render_cluster(c2n, plan).inline_text == "Smith and Jones (2020)"
    # 3+ authors use "et al." from the very first citation, upright (NOT italicized) in APA 7th
    r3p = plugin.render_cluster(c3p, plan)
    r3n = plugin.render_cluster(c3n, plan)
    assert r3p.inline_text == "(Taylor et al., 2021)"
    assert r3n.inline_text == "Taylor et al. (2021)"
    assert not any(run.italic for run in r3p.inline_runs)
    assert not any(run.italic for run in r3n.inline_runs)


def test_in_text_et_al_collision_expansion_and_single_remaining_rule() -> None:
    plugin = _apa()
    cards = (
        # Four-author pair colliding in 2020 -> expand to 2 names + ", et al."
        SourceCard(
            source_id="four_a",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Ben"),
                Contributor(family="Brown", given="Carl"),
                Contributor(family="Clark", given="Dana"),
            ),
            published_date=PartialDate(year=2020),
            title="Four author alpha",
            container_title="Nature",
        ),
        SourceCard(
            source_id="four_b",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Patel", given="Raj"),
                Contributor(family="Lee", given="Min"),
                Contributor(family="Davis", given="Eva"),
            ),
            published_date=PartialDate(year=2020),
            title="Four author beta",
            container_title="Nature",
        ),
        # Three-author pair colliding in 2019 -> APA 8.18: never use et al. for 1 remaining author!
        SourceCard(
            source_id="three_a",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Adams", given="Owen"),
                Contributor(family="Baker", given="Nora"),
                Contributor(family="Carter", given="Leo"),
            ),
            published_date=PartialDate(year=2019),
            title="Three author alpha",
            container_title="Science",
        ),
        SourceCard(
            source_id="three_b",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Adams", given="Owen"),
                Contributor(family="Dixon", given="Maya"),
                Contributor(family="Evans", given="Noah"),
            ),
            published_date=PartialDate(year=2019),
            title="Three author beta",
            container_title="Science",
        ),
        # Same lead author in a different year does NOT trigger expansion
        SourceCard(
            source_id="other_year",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Young", given="Zoe"),
                Contributor(family="White", given="Ian"),
                Contributor(family="Green", given="Mia"),
            ),
            published_date=PartialDate(year=2022),
            title="Different year study",
            container_title="Nature",
        ),
    )
    clusters = (
        CitationCluster("c1", "parenthetical", (CitationItem("four_a"),), 0),
        CitationCluster("c2", "parenthetical", (CitationItem("four_b"),), 1),
        CitationCluster("c3", "narrative", (CitationItem("four_a"),), 2),
        CitationCluster("c4", "parenthetical", (CitationItem("three_a"),), 3),
        CitationCluster("c5", "parenthetical", (CitationItem("three_b"),), 4),
        CitationCluster("c6", "narrative", (CitationItem("three_a"),), 5),
        CitationCluster("c7", "parenthetical", (CitationItem("other_year"),), 6),
    )
    plan = plugin.plan_document(cards, clusters)
    assert plugin.render_cluster(clusters[0], plan).inline_text == "(Smith, Jones, et al., 2020)"
    assert plugin.render_cluster(clusters[1], plan).inline_text == "(Smith, Patel, et al., 2020)"
    assert plugin.render_cluster(clusters[2], plan).inline_text == "Smith, Jones, et al. (2020)"
    assert plugin.render_cluster(clusters[3], plan).inline_text == "(Adams, Baker, & Carter, 2019)"
    assert plugin.render_cluster(clusters[4], plan).inline_text == "(Adams, Dixon, & Evans, 2019)"
    assert plugin.render_cluster(clusters[5], plan).inline_text == "Adams, Baker, and Carter (2019)"
    assert plugin.render_cluster(clusters[6], plan).inline_text == "(Smith et al., 2022)"


def test_lead_author_initials_disambiguation_and_joint_et_al_and_suffix() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="a1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Ben"),
                Contributor(family="Brown", given="Carl"),
                Contributor(family="Clark", given="Dana"),
            ),
            published_date=PartialDate(year=2020),
            title="Alpha study",
            container_title="Journal A",
        ),
        SourceCard(
            source_id="a2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Ben"),
                Contributor(family="Brown", given="Carl"),
                Contributor(family="Clark", given="Dana"),
            ),
            published_date=PartialDate(year=2020),
            title="Beta study",
            container_title="Journal A",
        ),
        SourceCard(
            source_id="a3",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Patel", given="Raj"),
                Contributor(family="Lee", given="Min"),
                Contributor(family="Davis", given="Eva"),
            ),
            published_date=PartialDate(year=2020),
            title="Gamma study",
            container_title="Journal A",
        ),
        # Different lead author with same surname, even in a DIFFERENT year (APA 8.20)
        SourceCard(
            source_id="b1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ben"),),
            published_date=PartialDate(year=2018),
            title="Different first author",
            publisher="Academic Press",
        ),
        # Unrelated surname should NOT receive initials
        SourceCard(
            source_id="c1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Taylor", given="Clara"),),
            published_date=PartialDate(year=2019),
            title="No collision here",
            publisher="Academic Press",
        ),
    )
    clusters = (
        CitationCluster("o1", "parenthetical", (CitationItem("a1"),), 0),
        CitationCluster("o2", "parenthetical", (CitationItem("a2"),), 1),
        CitationCluster("o3", "parenthetical", (CitationItem("a3"),), 2),
        CitationCluster("o4", "parenthetical", (CitationItem("b1"),), 3),
        CitationCluster("o5", "narrative", (CitationItem("b1"),), 4),
        CitationCluster("o6", "parenthetical", (CitationItem("c1"),), 5),
    )
    plan = plugin.plan_document(cards, clusters)
    assert {"a1", "a2", "a3", "b1"} <= plan.author_initial_disambiguation
    assert "c1" not in plan.author_initial_disambiguation
    assert (
        plugin.render_cluster(clusters[0], plan).inline_text == "(A. Smith, Jones, et al., 2020a)"
    )
    assert (
        plugin.render_cluster(clusters[1], plan).inline_text == "(A. Smith, Jones, et al., 2020b)"
    )
    assert plugin.render_cluster(clusters[2], plan).inline_text == "(A. Smith, Patel, et al., 2020)"
    assert plugin.render_cluster(clusters[3], plan).inline_text == "(B. Smith, 2018)"
    assert plugin.render_cluster(clusters[4], plan).inline_text == "B. Smith (2018)"
    assert plugin.render_cluster(clusters[5], plan).inline_text == "(Taylor, 2019)"


def test_group_author_first_mention_vs_subsequent_and_no_invented_abbreviations() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="who1",
            source_type=SourceType.REPORT,
            authors=(
                Contributor(
                    literal="World Health Organization",
                    is_organisation=True,
                    organisation_abbreviation="WHO",
                ),
            ),
            published_date=PartialDate(year=2020),
            title="Global health report",
            publisher="World Health Organization",
            url="https://who.int/report-2020",
        ),
        SourceCard(
            source_id="who2",
            source_type=SourceType.REPORT,
            authors=(
                Contributor(
                    literal="World Health Organization",
                    is_organisation=True,
                    organisation_abbreviation="WHO",
                ),
            ),
            published_date=PartialDate(year=2022),
            title="Updated guidance",
            url="https://who.int/report-2022",
        ),
        # Organisation WITHOUT verified organisation_abbreviation -> must NEVER invent one
        SourceCard(
            source_id="un_no_abbr",
            source_type=SourceType.REPORT,
            authors=(
                Contributor(
                    literal="United Nations",
                    is_organisation=True,
                    organisation_abbreviation=None,
                ),
            ),
            published_date=PartialDate(year=2021),
            title="Climate outlook",
            url="https://un.org/climate",
        ),
    )
    # Parenthetical first mention -> [WHO], then subsequent parenthetical + narrative -> WHO
    c1 = CitationCluster("occ-1", "parenthetical", (CitationItem("who1"),), 0)
    c2 = CitationCluster("occ-2", "parenthetical", (CitationItem("who1"),), 1)
    c3 = CitationCluster("occ-3", "narrative", (CitationItem("who2"),), 2)
    c4 = CitationCluster("occ-4", "parenthetical", (CitationItem("un_no_abbr"),), 3)
    c5 = CitationCluster("occ-5", "parenthetical", (CitationItem("un_no_abbr"),), 4)

    plan = plugin.plan_document(cards, (c1, c2, c3, c4, c5))
    assert plugin.render_cluster(c1, plan).inline_text == "(World Health Organization [WHO], 2020)"
    assert plugin.render_cluster(c2, plan).inline_text == "(WHO, 2020)"
    assert plugin.render_cluster(c3, plan).inline_text == "WHO (2022)"
    # No invented abbreviation for United Nations
    assert plugin.render_cluster(c4, plan).inline_text == "(United Nations, 2021)"
    assert plugin.render_cluster(c5, plan).inline_text == "(United Nations, 2021)"

    # Narrative first mention introduces abbreviation inside parentheses: Org (ABBR, 2020)
    n1 = CitationCluster("narr-1", "narrative", (CitationItem("who1"),), 0)
    n2 = CitationCluster("narr-2", "parenthetical", (CitationItem("who1"),), 1)
    plan_narr = plugin.plan_document(cards, (n1, n2))
    assert (
        plugin.render_cluster(n1, plan_narr).inline_text == "World Health Organization (WHO, 2020)"
    )
    assert plugin.render_cluster(n2, plan_narr).inline_text == "(WHO, 2020)"

    # Reference list NEVER includes the abbreviation [WHO]
    bib = plugin.render_bibliography(plan)
    who_entries = [e for e in bib if e.source_id.startswith("who")]
    assert len(who_entries) == 2
    assert all(e.text.startswith("World Health Organization. ") for e in who_entries)
    assert all("[WHO]" not in e.text for e in who_entries)


def test_multi_source_cluster_alphabetical_sort_collapse_and_date_status_order() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="brown",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Brown", given="Claire"),),
            published_date=PartialDate(year=2019),
            title="Foundations",
            publisher="Press",
        ),
        SourceCard(
            source_id="s_nd_b",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(status="no_date"),
            title="Zebra notes",
            publisher="Press",
        ),
        SourceCard(
            source_id="s_nd_a",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(status="no_date"),
            title="Alpha notes",
            publisher="Press",
        ),
        SourceCard(
            source_id="s_2018a",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2018),
            title="First 2018 work",
            publisher="Press",
        ),
        SourceCard(
            source_id="s_2018b",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2018),
            title="Second 2018 work",
            publisher="Press",
        ),
        SourceCard(
            source_id="s_2020",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="Later work",
            publisher="Press",
        ),
        SourceCard(
            source_id="s_inpress",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(status="in_press"),
            title="Upcoming work",
            publisher="Press",
        ),
    )
    c_multi = CitationCluster(
        "m1",
        "parenthetical",
        (CitationItem("s_2020"), CitationItem("brown")),
        0,
    )
    c_collapse = CitationCluster(
        "m2",
        "parenthetical",
        (
            CitationItem("s_inpress"),
            CitationItem("s_2020"),
            CitationItem("s_2018b"),
            CitationItem("s_2018a"),
            CitationItem("s_nd_b"),
            CitationItem("s_nd_a"),
        ),
        1,
    )
    plan = plugin.plan_document(cards, (c_multi, c_collapse))
    assert plugin.render_cluster(c_multi, plan).inline_text == "(Brown, 2019; Smith, 2020)"
    assert (
        plugin.render_cluster(c_collapse, plan).inline_text
        == "(Smith, n.d.-a, n.d.-b, 2018a, 2018b, 2020, in press)"
    )

    # Bibliography order: Brown first, then Smith n.d.-a, n.d.-b, 2018a, 2018b, 2020, in press
    bib = plugin.render_bibliography(plan)
    assert [e.source_id for e in bib] == [
        "brown",
        "s_nd_a",
        "s_nd_b",
        "s_2018a",
        "s_2018b",
        "s_2020",
        "s_inpress",
    ]
    assert "(n.d.-a)." in bib[1].text
    assert "(n.d.-b)." in bib[2].text
    assert "(in press)." in bib[6].text


def test_locators_secondary_citations_anonymous_and_suppress_author() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="smith",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="Methods handbook",
            publisher="Press",
        ),
        SourceCard(
            source_id="anon_book",
            source_type=SourceType.BOOK,
            authors=(),
            published_date=PartialDate(year=2021),
            title="Interpersonal skills for teams",
            publisher="Press",
        ),
        SourceCard(
            source_id="anon_article",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(),
            published_date=PartialDate(year=2022),
            title="Study finds sleep improves recall",
            container_title="Journal of Memory",
            volume="10",
            pages="1-8",
        ),
        SourceCard(
            source_id="anon_web",
            source_type=SourceType.WEBPAGE,
            authors=(),
            published_date=PartialDate(year=2023, month=4, day=10),
            title="Global climate dashboard",
            container_title="Climate Portal",
            url="https://example.org/climate",
        ),
    )
    clusters = (
        CitationCluster("l1", "parenthetical", (CitationItem("smith", Locator("page", "12")),), 0),
        CitationCluster(
            "l2", "parenthetical", (CitationItem("smith", Locator("page_range", "12", "14")),), 1
        ),
        CitationCluster(
            "l3", "parenthetical", (CitationItem("smith", Locator("paragraph", "4")),), 2
        ),
        CitationCluster(
            "l4", "parenthetical", (CitationItem("smith", Locator("chapter", "2")),), 3
        ),
        CitationCluster("l5", "parenthetical", (CitationItem("smith", Locator("table", "1")),), 4),
        CitationCluster(
            "l6", "parenthetical", (CitationItem("smith", Locator("timestamp", "1:23:45")),), 5
        ),
        CitationCluster(
            "sec",
            "parenthetical",
            (
                CitationItem(
                    "smith",
                    locator=Locator("page", "12"),
                    secondary_of=SecondaryRef(author="Rabbitt", year="1982"),
                ),
            ),
            6,
        ),
        CitationCluster("ab", "parenthetical", (CitationItem("anon_book"),), 7),
        CitationCluster("aa", "parenthetical", (CitationItem("anon_article"),), 8),
        CitationCluster("aw", "parenthetical", (CitationItem("anon_web"),), 9),
        CitationCluster(
            "sup",
            "parenthetical",
            (CitationItem("smith", Locator("page", "12")),),
            10,
            suppress_author=True,
        ),
    )
    plan = plugin.plan_document(cards, clusters)
    assert plugin.render_cluster(clusters[0], plan).inline_text == "(Smith, 2020, p. 12)"
    assert plugin.render_cluster(clusters[1], plan).inline_text == "(Smith, 2020, pp. 12\u201314)"
    assert plugin.render_cluster(clusters[2], plan).inline_text == "(Smith, 2020, para. 4)"
    assert plugin.render_cluster(clusters[3], plan).inline_text == "(Smith, 2020, Chapter 2)"
    assert plugin.render_cluster(clusters[4], plan).inline_text == "(Smith, 2020, Table 1)"
    assert plugin.render_cluster(clusters[5], plan).inline_text == "(Smith, 2020, 1:23:45)"
    # Secondary citation uses "as cited in" (NOT UK Harvard's "cited in")
    sec_text = plugin.render_cluster(clusters[6], plan).inline_text
    assert sec_text == "(Rabbitt, 1982, as cited in Smith, 2020, p. 12)"
    assert "as cited in" in sec_text

    # Anonymous standalone works -> italicized TextRun; anonymous article -> "Double Quotes"
    r_ab = plugin.render_cluster(clusters[7], plan)
    assert r_ab.inline_text == "(Interpersonal Skills for Teams, 2021)"
    assert [r.text for r in r_ab.inline_runs if r.italic] == ["Interpersonal Skills for Teams"]

    r_aa = plugin.render_cluster(clusters[8], plan)
    assert r_aa.inline_text == '("Study Finds Sleep Improves Recall," 2022)'
    assert not any(r.italic for r in r_aa.inline_runs)

    r_aw = plugin.render_cluster(clusters[9], plan)
    assert r_aw.inline_text == "(Global Climate Dashboard, 2023)"
    assert [r.text for r in r_aw.inline_runs if r.italic] == ["Global Climate Dashboard"]

    # suppress_author
    assert plugin.render_cluster(clusters[10], plan).inline_text == "(2020, p. 12)"


def test_bibliography_author_rules_20_vs_21_particles_mononym_static_suffix() -> None:
    plugin = _apa()
    twenty_authors = tuple(Contributor(family=f"Author{i:02d}", given="Alex") for i in range(1, 21))
    twenty_one_authors = tuple(
        Contributor(family=f"Author{i:02d}", given="Alex") for i in range(1, 22)
    )
    cards = (
        SourceCard(
            source_id="a20",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=twenty_authors,
            published_date=PartialDate(year=2020),
            title="Twenty author paper",
            container_title="Science",
            volume="1",
            pages="1-10",
        ),
        SourceCard(
            source_id="a21",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=twenty_one_authors,
            published_date=PartialDate(year=2021),
            title="Twenty one author paper",
            container_title="Science",
            volume="2",
            pages="11-20",
        ),
        SourceCard(
            source_id="particle",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Berg", given="Ann", non_dropping_particle="van der"),),
            published_date=PartialDate(year=2020),
            title="Particle sorting test",
            publisher="Press",
        ),
        SourceCard(
            source_id="suffix",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="John", suffix="Jr."),),
            published_date=PartialDate(year=2020),
            title="Generational suffix test",
            publisher="Press",
        ),
        SourceCard(
            source_id="mononym",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Plato", is_mononym=True),),
            published_date=PartialDate(status="no_date"),
            title="The republic",
            publisher="Penguin",
        ),
        SourceCard(
            source_id="static",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Zhang Wei", literal="Zhang Wei", static_ordering=True),),
            published_date=PartialDate(year=2021),
            title="Static ordering name",
            publisher="Academic Press",
        ),
        SourceCard(
            source_id="single_smith",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada Beatrice"),),
            published_date=PartialDate(year=2022),
            title="Single author before multi author",
            publisher="Press",
        ),
        SourceCard(
            source_id="two_inits",
            source_type=SourceType.BOOK,
            authors=(
                Contributor(family="Smith", given="Ada Beatrice"),
                Contributor(family="Jones", given="Charles David"),
            ),
            published_date=PartialDate(year=2020),
            title="Space between initials",
            publisher="Press",
        ),
        SourceCard(
            source_id="hyphen_given",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Sartre", given="Jean-Pierre"),),
            published_date=PartialDate(year=1956),
            title="Being and nothingness",
            publisher="Press",
        ),
        SourceCard(
            source_id="dropping_particle",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Gaulle", given="Charles", dropping_particle="de"),),
            published_date=PartialDate(year=1954),
            title="War memoirs",
            publisher="Press",
        ),
    )
    plan = plugin.plan_document(cards)
    bib = plugin.render_bibliography(plan)
    by_id = {e.source_id: e for e in bib}

    # 20 authors: all 20 listed with ", & " before the 20th
    assert "Author19, A., & Author20, A. (2020)." in by_id["a20"].text
    assert "..." not in by_id["a20"].text
    # 21+ authors: first 19 + ellipsis + 21st author (NO "&" after ellipsis, Author20 omitted)
    assert "Author19, A., ... Author21, A. (2021)." in by_id["a21"].text
    assert "Author20" not in by_id["a21"].text
    assert "& Author21" not in by_id["a21"].text

    # Space between initials and ", & " before second author
    assert by_id["two_inits"].text.startswith("Smith, A. B., & Jones, C. D. (2020).")
    # Mononym, static_ordering, generational suffix, non-dropping particle
    assert by_id["mononym"].text.startswith("Plato. (n.d.). ")
    assert by_id["static"].text.startswith("Zhang Wei. (2021). ")
    assert by_id["suffix"].text.startswith("Smith, J., Jr. (2020). ")
    assert ".." not in by_id["suffix"].text
    assert by_id["particle"].text.startswith("van der Berg, A. (2020). ")

    # APA 7th demote-non-dropping-particle="never": "van der Berg" sorts under V (after Smith, before Zhang Wei)
    ids = [e.source_id for e in bib]
    assert ids.index("dropping_particle") < ids.index("mononym")
    assert ids.index("suffix") < ids.index("particle") < ids.index("static")
    # Single-author Smith, A. B. sorts before multi-author Smith, A. B., & Jones, C. D. (APA 9.45),
    # which in turn sorts before different first-initial Smith, J., Jr. (APA 9.46)
    assert ids.index("single_smith") < ids.index("two_inits") < ids.index("suffix")
    assert by_id["hyphen_given"].text.startswith("Sartre, J.-P. (1956).")
    assert by_id["dropping_particle"].text.startswith("Gaulle, C. de. (1954).")


def test_all_eight_csl_source_templates_and_run_level_italics() -> None:
    plugin = _apa()
    cards = (
        # 1. journal_article (standard pages + DOI)
        SourceCard(
            source_id="j1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Ada Alice"),),
            published_date=PartialDate(year=2020),
            title="Effects of NHS Policy on MRI Access in the UK: A WHO Review",
            container_title="Journal of Applied Psychology",
            volume="12",
            issue="3",
            pages="45-60",
            doi="https://doi.org/10.1037/apl0000123",
        ),
        # 1b. journal_article with e-locator (article_number)
        SourceCard(
            source_id="j2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Lee", given="Min"),),
            published_date=PartialDate(year=2021),
            title="Post-COVID-19 Analysis of pH and McDonald Models",
            container_title="PLOS ONE",
            volume="16",
            issue="4",
            article_number="e0193972",
            doi="10.1371/journal.pone.0193972",
        ),
        # 2. book (publisher_place MUST be omitted in APA 7th!)
        SourceCard(
            source_id="b1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Adams", given="Clara"),),
            published_date=PartialDate(year=2020),
            title="Research Design in Psychology",
            edition="2",
            publisher_place="New York, NY",
            publisher="Academic Press",
            doi="10.1000/book1",
        ),
        # 3. book_chapter (initials before surname for editors, pp. with en-dash, no city)
        SourceCard(
            source_id="ch1",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Brown", given="David"),),
            editors=(
                Contributor(family="Editor", given="Elena"),
                Contributor(family="Foster", given="Frank"),
            ),
            published_date=PartialDate(year=2020),
            title="Chapter Title in Sentence Case",
            container_title="Handbook of Cognitive Science",
            edition="2nd edn.",
            pages="12-34",
            publisher_place="London",
            publisher="Routledge",
        ),
        # 4. report (group author == publisher -> omit publisher!)
        SourceCard(
            source_id="r1",
            source_type=SourceType.REPORT,
            authors=(Contributor(literal="World Health Organization", is_organisation=True),),
            published_date=PartialDate(year=2020),
            title="Global Tuberculosis Report",
            report_number="123",
            publisher="World Health Organization",
            url="https://who.int/tb-2020",
        ),
        # 5. thesis (published with archive + URL -> institution inside brackets)
        SourceCard(
            source_id="t1",
            source_type=SourceType.THESIS,
            authors=(Contributor(family="Patel", given="Priya"),),
            published_date=PartialDate(year=2020),
            title="Neural Correlates of Attention",
            genre="Doctoral dissertation",
            institution="University of Oxford",
            archive="Oxford Research Archive",
            url="https://ora.ox.ac.uk/objects/uuid:1234",
        ),
        # 6a. webpage static (is_dynamic_web=False -> NO retrieval date even if accessed_date set!)
        SourceCard(
            source_id="w_static",
            source_type=SourceType.WEBPAGE,
            authors=(Contributor(family="Clark", given="Nora"),),
            published_date=PartialDate(year=2020, month=5, day=14),
            accessed_date=PartialDate(year=2024, month=6, day=1),
            is_dynamic_web=False,
            title="Understanding Climate Metrics",
            container_title="Climate Portal",
            url="https://example.org/metrics",
        ),
        # 6b. webpage dynamic (is_dynamic_web=True -> prints Retrieved May 14, 2020, from ...)
        SourceCard(
            source_id="w_dynamic",
            source_type=SourceType.WEBPAGE,
            authors=(Contributor(literal="National Weather Service", is_organisation=True),),
            published_date=PartialDate(status="no_date"),
            accessed_date=PartialDate(year=2020, month=5, day=14),
            is_dynamic_web=True,
            title="Live Radar Map",
            container_title="National Weather Service",
            url="https://example.org/radar",
        ),
        # 7. news_article
        SourceCard(
            source_id="n1",
            source_type=SourceType.NEWS_ARTICLE,
            authors=(Contributor(family="Harvey", given="Fiona"),),
            published_date=PartialDate(year=2020, month=5, day=14),
            accessed_date=PartialDate(year=2024, month=6, day=1),
            is_dynamic_web=False,
            title="UK Climate Targets Explained",
            container_title="The Guardian",
            url="https://www.theguardian.com/env/targets",
        ),
        # 8. preprint
        SourceCard(
            source_id="p1",
            source_type=SourceType.PREPRINT,
            authors=(Contributor(family="Chen", given="Lin"),),
            published_date=PartialDate(year=2023),
            title="Scaling Laws for Citation Parsers",
            archive="arXiv",
            doi="10.48550/arXiv.2301.07041",
        ),
    )

    plan = plugin.plan_document(cards)
    by_id = {e.source_id: e for e in plugin.render_bibliography(plan)}

    # 1. journal_article
    assert (
        by_id["j1"].text
        == "Smith, A. A. (2020). Effects of NHS policy on MRI access in the UK: A WHO review. "
        "Journal of Applied Psychology, 12(3), 45\u201360. https://doi.org/10.1037/apl0000123"
    )
    assert [r.text for r in by_id["j1"].runs if r.italic] == ["Journal of Applied Psychology", "12"]
    assert "pp." not in by_id["j1"].text
    assert "Available at:" not in by_id["j1"].text
    assert not by_id["j1"].text.endswith(".")

    # 1b. journal_article with e-locator
    assert (
        by_id["j2"].text == "Lee, M. (2021). Post-COVID-19 analysis of pH and McDonald models. "
        "PLOS ONE, 16(4), Article e0193972. https://doi.org/10.1371/journal.pone.0193972"
    )
    assert [r.text for r in by_id["j2"].runs if r.italic] == ["PLOS ONE", "16"]

    # 2. book: no publisher city, italic title, (2nd ed.), no trailing period after DOI
    assert (
        by_id["b1"].text
        == "Adams, C. (2020). Research design in psychology (2nd ed.). Academic Press. https://doi.org/10.1000/book1"
    )
    assert "New York" not in by_id["b1"].text
    assert [r.text for r in by_id["b1"].runs if r.italic] == ["Research design in psychology"]

    # 3. book_chapter: initials before surname for editors, NO comma before & for 2 editors, pp. en-dash, no city
    assert (
        by_id["ch1"].text
        == "Brown, D. (2020). Chapter title in sentence case. In E. Editor & F. Foster (Eds.), "
        "Handbook of cognitive science (2nd ed., pp. 12\u201334). Routledge."
    )
    assert "London" not in by_id["ch1"].text
    assert [r.text for r in by_id["ch1"].runs if r.italic] == ["Handbook of cognitive science"]

    # 4. report: group author == publisher omitted, (Report No. 123), no trailing period after URL
    assert (
        by_id["r1"].text
        == "World Health Organization. (2020). Global tuberculosis report (Report No. 123). https://who.int/tb-2020"
    )
    assert by_id["r1"].text.count("World Health Organization") == 1
    assert [r.text for r in by_id["r1"].runs if r.italic] == ["Global tuberculosis report"]

    # 5. thesis
    assert (
        by_id["t1"].text
        == "Patel, P. (2020). Neural correlates of attention [Doctoral dissertation, University of Oxford]. "
        "Oxford Research Archive. https://ora.ox.ac.uk/objects/uuid:1234"
    )
    assert [r.text for r in by_id["t1"].runs if r.italic] == ["Neural correlates of attention"]

    # 6a. webpage static -> NO retrieval date
    assert (
        by_id["w_static"].text
        == "Clark, N. (2020, May 14). Understanding climate metrics. Climate Portal. https://example.org/metrics"
    )
    assert "Retrieved" not in by_id["w_static"].text
    assert "Accessed" not in by_id["w_static"].text
    assert [r.text for r in by_id["w_static"].runs if r.italic] == ["Understanding climate metrics"]

    # 6b. webpage dynamic -> Retrieved May 14, 2020, from ... AND identical site name omitted
    assert (
        by_id["w_dynamic"].text
        == "National Weather Service. (n.d.). Live radar map. Retrieved May 14, 2020, from https://example.org/radar"
    )
    assert by_id["w_dynamic"].text.count("National Weather Service") == 1
    assert [r.text for r in by_id["w_dynamic"].runs if r.italic] == ["Live radar map"]

    # 7. news_article -> full date, italic newspaper, no retrieval date
    assert (
        by_id["n1"].text
        == "Harvey, F. (2020, May 14). UK climate targets explained. The Guardian. https://www.theguardian.com/env/targets"
    )
    assert "Retrieved" not in by_id["n1"].text
    assert [r.text for r in by_id["n1"].runs if r.italic] == ["The Guardian"]

    # 8. preprint
    assert (
        by_id["p1"].text
        == "Chen, L. (2023). Scaling laws for citation parsers. arXiv. https://doi.org/10.48550/arXiv.2301.07041"
    )
    assert [r.text for r in by_id["p1"].runs if r.italic] == ["Scaling laws for citation parsers"]


def test_parsed_reference_casing_protection_and_zero_double_punctuation() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="parsed",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="Preserved Custom Title Casing From Parsed Reference?",
            container_title="Custom Journal Name",
            volume="5",
            pages="1-5",
            field_provenance={"title": FieldProvenance.PARSED_REFERENCE},
        ),
        SourceCard(
            source_id="bang",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Jones", given="Ben"),),
            published_date=PartialDate(year=2021),
            title="Why Nations Fail!",
            publisher="Crown",
        ),
        SourceCard(
            source_id="dot",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Clark", given="Dana"),),
            published_date=PartialDate(year=2022),
            title="Title already ending with dot.",
            publisher="Press.",
        ),
    )
    plan = plugin.plan_document(cards)
    by_id = {e.source_id: e for e in plugin.render_bibliography(plan)}

    assert "Preserved Custom Title Casing From Parsed Reference?" in by_id["parsed"].text
    assert "?." not in by_id["parsed"].text
    assert "!." not in by_id["bang"].text
    assert "Why nations fail! Crown." in by_id["bang"].text
    assert ".." not in by_id["dot"].text


def test_reserved_niche_types_and_failure_paths() -> None:
    plugin = _apa()
    statute = SourceCard(
        source_id="law1",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
        url="https://www.legislation.gov.uk/ukpga/2010/15",
    )
    plan = plugin.plan_document((statute,))
    assert plan.extra.get("unsupported_source_types", {}) == {}
    bib = plugin.render_bibliography(plan)
    assert len(bib) == 1
    assert bib[0].text == "Equality Act 2010, c. 15. https://www.legislation.gov.uk/ukpga/2010/15"
    assert not any(r.italic for r in bib[0].runs)
    assert not bib[0].text.endswith(".")

    # Unknown source_id must fail cleanly in both Pass 1 and Pass 2
    bad = CitationCluster("bad", "parenthetical", (CitationItem("nonexistent"),), 0)
    with pytest.raises(ValueError, match="nonexistent is not in the list"):
        plugin.plan_document((statute,), (bad,))
    with pytest.raises(ValueError, match="nonexistent is not in the list"):
        plugin.render_cluster(bad, plan)

    # Unsupported citation form ("note") must fail cleanly
    note_cluster = CitationCluster("n1", "note", (CitationItem("law1"),), 0)
    with pytest.raises(ValueError, match="parenthetical or narrative"):
        plugin.render_cluster(note_cluster, plan)


def test_title_sort_ignores_leading_articles_and_linear_time_safety() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="t1",
            source_type=SourceType.BOOK,
            authors=(),
            published_date=PartialDate(year=2020),
            title="The Zebra Handbook",
            publisher="Press",
        ),
        SourceCard(
            source_id="t2",
            source_type=SourceType.BOOK,
            authors=(),
            published_date=PartialDate(year=2020),
            title="An Apple Guide",
            publisher="Press",
        ),
        SourceCard(
            source_id="t3",
            source_type=SourceType.BOOK,
            authors=(),
            published_date=PartialDate(year=2020),
            title="A Mango Primer",
            publisher="Press",
        ),
    )
    plan = plugin.plan_document(cards)
    assert plan.bibliography_order == ("t2", "t3", "t1")

    # Adversarial long inputs complete quickly in linear time
    long_authors = tuple(Contributor(family=f"Surname{i}", given="A. " * 20) for i in range(100))
    heavy = SourceCard(
        source_id="heavy",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=long_authors,
        published_date=PartialDate(year=2024),
        title="A " + "very " * 400 + "long title",
        container_title="Journal of " + "Long " * 100 + "Studies",
        volume="1",
        pages="1-1000",
    )
    started = time.process_time()
    heavy_plan = plugin.plan_document((heavy,))
    bib = plugin.render_bibliography(heavy_plan)
    assert len(bib) == 1
    assert time.process_time() - started < 2.0


def test_edited_books_unpublished_thesis_original_date_full_date_suffixes_and_capabilities() -> (
    None
):
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="ed_book",
            source_type=SourceType.BOOK,
            editors=(
                Contributor(family="Editor", given="Elena"),
                Contributor(family="Foster", given="Frank"),
            ),
            published_date=PartialDate(year=2020),
            title="Handbook of Methods",
            publisher="Academic Press",
        ),
        SourceCard(
            source_id="ch_three_eds",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Alpha", given="Ann"),),
            editors=(
                Contributor(family="One", given="A."),
                Contributor(family="Two", given="B."),
                Contributor(family="Three", given="C."),
            ),
            published_date=PartialDate(year=2021),
            title="Chapter with three editors",
            container_title="Big Handbook",
            pages="100-120",
            publisher="Press",
        ),
        SourceCard(
            source_id="unpub_thesis",
            source_type=SourceType.THESIS,
            authors=(Contributor(family="Kim", given="Sora"),),
            published_date=PartialDate(year=2022),
            title="Acoustic Patterns in Speech",
            genre="Unpublished doctoral dissertation",
            institution="University of Leeds",
        ),
        SourceCard(
            source_id="reprint",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Darwin", given="Charles"),),
            published_date=PartialDate(year=2003),
            original_date=PartialDate(year=1859),
            title="On the Origin of Species",
            publisher="Signet",
        ),
        SourceCard(
            source_id="web_jan",
            source_type=SourceType.WEBPAGE,
            authors=(Contributor(family="Miller", given="Kate"),),
            published_date=PartialDate(year=2020, month=1, day=5),
            title="Zebra winter update",
            container_title="Field Notes",
            url="https://example.com/jan",
        ),
        SourceCard(
            source_id="web_may",
            source_type=SourceType.WEBPAGE,
            authors=(Contributor(family="Miller", given="Kate"),),
            published_date=PartialDate(year=2020, month=5, day=14),
            title="Alpha spring update",
            container_title="Field Notes",
            url="https://example.com/may",
        ),
        SourceCard(
            source_id="trunc",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Jones", given="Mary"),),
            has_et_al=True,
            published_date=PartialDate(status="forthcoming"),
            title="Truncated authors paper",
            container_title="Policy Review",
        ),
        SourceCard(
            source_id="same_person",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Miller", given="K."),),
            published_date=PartialDate(year=2021),
            title="Same initial does not trigger disambiguation",
            publisher="Press",
        ),
    )
    clusters = (
        CitationCluster("c_ed", "parenthetical", (CitationItem("ed_book"),), 0),
        CitationCluster("c_rep", "parenthetical", (CitationItem("reprint"),), 1),
        CitationCluster("c_w1", "parenthetical", (CitationItem("web_jan"),), 2),
        CitationCluster("c_w2", "parenthetical", (CitationItem("web_may"),), 3),
        CitationCluster("c_tr", "parenthetical", (CitationItem("trunc"),), 4),
        CitationCluster("c_sp", "parenthetical", (CitationItem("same_person"),), 5),
        CitationCluster(
            "c_narr_sec",
            "narrative",
            (
                CitationItem(
                    "reprint",
                    locator=Locator("page", "42"),
                    secondary_of=SecondaryRef(author="Malthus", year="1798"),
                ),
            ),
            6,
        ),
    )
    plan = plugin.plan_document(cards, clusters)
    # Same initial (Kate Miller vs K. Miller) must NOT trigger lead-author initials
    assert "web_jan" not in plan.author_initial_disambiguation
    assert "same_person" not in plan.author_initial_disambiguation

    assert plugin.render_cluster(clusters[0], plan).inline_text == "(Editor & Foster, 2020)"
    assert plugin.render_cluster(clusters[1], plan).inline_text == "(Darwin, 1859/2003)"
    assert plugin.render_cluster(clusters[2], plan).inline_text == "(Miller, 2020a)"
    assert plugin.render_cluster(clusters[3], plan).inline_text == "(Miller, 2020b)"
    assert plugin.render_cluster(clusters[4], plan).inline_text == "(Jones et al., forthcoming)"
    assert (
        plugin.render_cluster(clusters[6], plan).inline_text
        == "Malthus (1798, as cited in Darwin, 1859/2003, p. 42)"
    )

    full_plan = plugin.plan_document(cards)
    by_id = {e.source_id: e for e in plugin.render_bibliography(full_plan)}
    assert (
        by_id["ed_book"].text
        == "Editor, E., & Foster, F. (Eds.). (2020). Handbook of methods. Academic Press."
    )
    assert (
        "In A. One, B. Two, & C. Three (Eds.), Big handbook (pp. 100\u2013120)."
        in by_id["ch_three_eds"].text
    )
    assert (
        by_id["unpub_thesis"].text
        == "Kim, S. (2022). Acoustic patterns in speech [Unpublished doctoral dissertation]. University of Leeds."
    )
    assert (
        by_id["reprint"].text
        == "Darwin, C. (2003). On the origin of species. Signet. (Original work published 1859)"
    )
    # Full-date webpages in same year sort by month/day (Jan -> 2020a, May -> 2020b) despite title Z vs A
    assert "(2020a, January 5)." in by_id["web_jan"].text
    assert "(2020b, May 14)." in by_id["web_may"].text

    # Capability-gated check() raises NotImplementedError cleanly; parse_* is enabled
    with pytest.raises(NotImplementedError):
        plugin.check(cards)
    assert plugin.metadata.capabilities.supports_parse is True
    assert plugin.parse_citations("(Smith, 2020)")
    assert plugin.parse_references("Smith, A. (2020). Title.")


def test_rematch_page_range_regex_linear_on_adversarial_inputs() -> None:
    from camp_cite.styles.harvard_ctr._lean_fields import LeanWireBoundsError

    plugin = _apa()
    bounded_cards = (
        SourceCard(
            source_id="digits",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="Long digit pages",
            container_title="Journal of Safety",
            volume="1",
            pages="1" * 16000,
        ),
        SourceCard(
            source_id="romans",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Jones", given="Ben"),),
            published_date=PartialDate(year=2021),
            title="Long roman pages",
            container_title="Journal of Safety",
            volume="2",
            pages="i" * 16000,
        ),
    )
    started = time.process_time()
    plan = plugin.plan_document(bounded_cards)
    bib = plugin.render_bibliography(plan)
    elapsed = time.process_time() - started
    assert len(bib) == 2
    assert elapsed < 0.5, f"Quadratic page-range regex took {elapsed:.3f}s"

    oversized_cards = (
        SourceCard(
            source_id="digits_over",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="Long digit pages",
            container_title="Journal of Safety",
            volume="1",
            pages="1" * 32000,
        ),
        SourceCard(
            source_id="romans_over",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Jones", given="Ben"),),
            published_date=PartialDate(year=2021),
            title="Long roman pages",
            container_title="Journal of Safety",
            volume="2",
            pages="i" * 32000,
        ),
    )
    for card in oversized_cards:
        with pytest.raises(LeanWireBoundsError) as exc_info:
            plugin.plan_document((card,))
        assert exc_info.value.code == "STRING_TOO_LONG"


def test_rematch_secondary_ref_non_ascii_and_huge_year_do_not_crash() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="s1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Jones", given="Ben"),),
            published_date=PartialDate(year=2020),
            title="Secondary source one",
            publisher="Press",
        ),
        SourceCard(
            source_id="s2",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Clark", given="Dana"),),
            published_date=PartialDate(year=2021),
            title="Secondary source two",
            publisher="Press",
        ),
    )
    cluster = CitationCluster(
        "sec_bad_years",
        "parenthetical",
        (
            CitationItem("s1", secondary_of=SecondaryRef(author="Smith", year="\u00b2")),
            CitationItem("s2", secondary_of=SecondaryRef(author="Smith", year="9" * 4500)),
        ),
        0,
    )
    plan = plugin.plan_document(cards, (cluster,))
    rendered = plugin.render_cluster(cluster, plan)
    assert "as cited in Jones, 2020" in rendered.inline_text
    assert "as cited in Clark, 2021" in rendered.inline_text


def test_rematch_et_al_collision_expansion_linear_for_500_shared_authors() -> None:
    plugin = _apa()
    shared = tuple(Contributor(family=f"Coauthor{i:03d}", given="Alex") for i in range(500))
    cards = (
        SourceCard(
            source_id="big_a",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(*shared, Contributor(family="AlphaTail", given="Sam")),
            published_date=PartialDate(year=2020),
            title="Large consortium paper A",
            container_title="Nature",
        ),
        SourceCard(
            source_id="big_b",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(*shared, Contributor(family="BetaTail", given="Pat")),
            published_date=PartialDate(year=2020),
            title="Large consortium paper B",
            container_title="Nature",
        ),
    )
    c1 = CitationCluster("b1", "parenthetical", (CitationItem("big_a"),), 0)
    c2 = CitationCluster("b2", "parenthetical", (CitationItem("big_b"),), 1)

    started = time.process_time()
    plan = plugin.plan_document(cards, (c1, c2))
    r1 = plugin.render_cluster(c1, plan)
    r2 = plugin.render_cluster(c2, plan)
    elapsed = time.process_time() - started

    assert elapsed < 2.0, f"et al. expansion took {elapsed:.3f}s"
    assert "& AlphaTail, 2020)" in r1.inline_text
    assert "& BetaTail, 2020)" in r2.inline_text


def test_rematch_distinct_et_al_teams_do_not_collapse_while_same_team_collapses() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="team_a_2020",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Ben"),
                Contributor(family="Brown", given="Carl"),
            ),
            published_date=PartialDate(year=2020),
            title="Team A first paper",
            container_title="Journal A",
        ),
        SourceCard(
            source_id="team_a_2021",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Ben"),
                Contributor(family="Brown", given="Carl"),
            ),
            published_date=PartialDate(year=2021),
            title="Team A second paper",
            container_title="Journal A",
        ),
        SourceCard(
            source_id="team_b_2021",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Patel", given="Raj"),
                Contributor(family="Lee", given="Min"),
            ),
            published_date=PartialDate(year=2021),
            title="Team B paper",
            container_title="Journal B",
        ),
    )
    c_distinct = CitationCluster(
        "distinct",
        "parenthetical",
        (CitationItem("team_b_2021"), CitationItem("team_a_2020")),
        0,
    )
    c_same_team = CitationCluster(
        "same",
        "parenthetical",
        (CitationItem("team_a_2021"), CitationItem("team_a_2020")),
        1,
    )
    # Plan separately so team_a_2021 vs team_b_2021 don't collide on 2021 in the distinct-team test
    plan_distinct = plugin.plan_document((cards[0], cards[2]), (c_distinct,))
    assert (
        plugin.render_cluster(c_distinct, plan_distinct).inline_text
        == "(Smith et al., 2020; Smith et al., 2021)"
    )

    plan_same = plugin.plan_document((cards[0], cards[1]), (c_same_team,))
    assert plugin.render_cluster(c_same_team, plan_same).inline_text == "(Smith et al., 2020, 2021)"


def test_rematch_other_source_type_fallback_rendering() -> None:
    plugin = _apa()
    cards = (
        SourceCard(
            source_id="other_standalone",
            source_type=SourceType.OTHER,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2020),
            title="Unclassified White Paper?",
            publisher="Policy Institute",
            url="https://example.org/whitepaper",
        ),
        SourceCard(
            source_id="other_anon",
            source_type=SourceType.OTHER,
            authors=(),
            published_date=PartialDate(year=2021),
            title="Anonymous Manual!",
            publisher="Open Press",
        ),
        SourceCard(
            source_id="other_container",
            source_type=SourceType.OTHER,
            authors=(Contributor(family="Lee", given="Min"),),
            published_date=PartialDate(year=2022),
            title="Contained Misc Entry",
            container_title="Proceedings Archive",
            volume="7",
            issue="2",
            pages="10-20",
        ),
    )
    c_anon = CitationCluster("oa", "parenthetical", (CitationItem("other_anon"),), 0)
    plan = plugin.plan_document(cards, (c_anon,))
    assert plan.extra.get("unsupported_source_types", {}) == {}
    r_anon = plugin.render_cluster(c_anon, plan)
    assert r_anon.inline_text == "(Anonymous Manual!, 2021)"
    assert [r.text for r in r_anon.inline_runs if r.italic] == ["Anonymous Manual!"]

    full_plan = plugin.plan_document(cards)
    by_id = {e.source_id: e for e in plugin.render_bibliography(full_plan)}

    assert (
        by_id["other_standalone"].text
        == "Smith, A. (2020). Unclassified white paper? Policy Institute. https://example.org/whitepaper"
    )
    assert [r.text for r in by_id["other_standalone"].runs if r.italic] == [
        "Unclassified white paper?"
    ]
    assert "?." not in by_id["other_standalone"].text
    assert not by_id["other_standalone"].text.endswith(".")

    assert by_id["other_anon"].text == "Anonymous manual! (2021). Open Press."
    assert [r.text for r in by_id["other_anon"].runs if r.italic] == ["Anonymous manual!"]
    assert "!." not in by_id["other_anon"].text

    assert (
        by_id["other_container"].text
        == "Lee, M. (2022). Contained misc entry. Proceedings Archive, 7(2), 10\u201320."
    )
    assert [r.text for r in by_id["other_container"].runs if r.italic] == [
        "Proceedings Archive",
        "7",
    ]


def test_apa7_tier1_url_self_publisher_report_thesis_and_multivolume() -> None:
    plugin = _apa()
    cards = (
        # T1.1: Balanced parenthesis URL preserved
        SourceCard(
            source_id="wiki_paren",
            source_type=SourceType.WEBPAGE,
            published_date=PartialDate(year=2020, month=5, day=14),
            title="Mercury (planet)",
            container_title="Wikipedia",
            url="https://en.wikipedia.org/wiki/Mercury_(planet)",
        ),
        # T1.2: Personal author surname matching publisher must NOT suppress publisher
        SourceCard(
            source_id="pearson",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Pearson", given="Karl"),),
            published_date=PartialDate(year=2020),
            title="Introduction to statistics",
            publisher="Pearson",
        ),
        SourceCard(
            source_id="wiley",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Wiley", given="John"),),
            published_date=PartialDate(year=2021),
            title="Research design",
            publisher="Wiley",
        ),
        # Corporate literal-only author still suppresses duplicate publisher
        SourceCard(
            source_id="corp_lit",
            source_type=SourceType.REPORT,
            authors=(Contributor(literal="Pearson"),),
            published_date=PartialDate(year=2022),
            title="Annual learning report",
            publisher="Pearson",
        ),
        # T1.3: Report & thesis prefix deduplication
        SourceCard(
            source_id="rep_no",
            source_type=SourceType.REPORT,
            authors=(Contributor(family="Jones", given="R."),),
            published_date=PartialDate(year=2021),
            title="Energy outlook",
            genre="Technical Report",
            report_number="No. 45",
            publisher="IEA",
        ),
        SourceCard(
            source_id="rep_no_bare",
            source_type=SourceType.REPORT,
            authors=(Contributor(family="Jones", given="R."),),
            published_date=PartialDate(year=2022),
            title="Grid brief",
            report_number="No. 12",
            publisher="IEA",
        ),
        SourceCard(
            source_id="th_pub_no",
            source_type=SourceType.THESIS,
            authors=(Contributor(family="Kabir", given="J. M."),),
            published_date=PartialDate(year=2016),
            title="Customer satisfaction study",
            report_number="Publication No. 10169573",
            genre="Doctoral dissertation",
            institution="Wilmington University",
            archive="ProQuest Dissertations & Theses Global",
        ),
        # T1.4: Multivolume books & chapters (Vols. 1–2 vs Vol. 2, stripping Vols.)
        SourceCard(
            source_id="mv_range",
            source_type=SourceType.BOOK,
            editors=(
                Contributor(family="Travis", given="C. B."),
                Contributor(family="White", given="J. W."),
            ),
            published_date=PartialDate(year=2018),
            title="APA handbook of the psychology of women",
            volume="1-2",
            publisher="American Psychological Association",
        ),
        SourceCard(
            source_id="mv_prefix",
            source_type=SourceType.BOOK,
            editors=(Contributor(family="Travis", given="C. B."),),
            published_date=PartialDate(year=2018),
            title="APA handbook of the psychology of women",
            volume="Vols. 1-2",
            publisher="American Psychological Association",
        ),
        SourceCard(
            source_id="mv_chapter",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Smith", given="A."),),
            editors=(Contributor(family="Editor", given="E."),),
            published_date=PartialDate(year=2020),
            title="Overview chapter",
            container_title="Big handbook",
            volume="Vols. 1-3",
            pages="10-20",
            publisher="Press",
        ),
    )
    plan = plugin.plan_document(cards)
    by_id = {e.source_id: e for e in plugin.render_bibliography(plan)}

    assert by_id["wiki_paren"].text.endswith("https://en.wikipedia.org/wiki/Mercury_(planet)")
    assert by_id["pearson"].text == "Pearson, K. (2020). Introduction to statistics. Pearson."
    assert by_id["wiley"].text == "Wiley, J. (2021). Research design. Wiley."
    assert by_id["corp_lit"].text == "Pearson. (2022). Annual learning report."
    assert (
        by_id["rep_no"].text == "Jones, R. (2021). Energy outlook (Technical Report No. 45). IEA."
    )
    assert by_id["rep_no_bare"].text == "Jones, R. (2022). Grid brief (Report No. 12). IEA."
    assert "No. No." not in by_id["rep_no"].text
    assert (
        by_id["th_pub_no"].text
        == "Kabir, J. M. (2016). Customer satisfaction study (Publication No. 10169573) "
        "[Doctoral dissertation, Wilmington University]. ProQuest Dissertations & Theses Global."
    )
    assert "Publication No. Publication No." not in by_id["th_pub_no"].text
    assert "(Vols. 1\u20132)." in by_id["mv_range"].text
    assert "(Vols. 1\u20132)." in by_id["mv_prefix"].text
    assert "Vol. s." not in by_id["mv_prefix"].text
    assert "(Vols. 1\u20133, pp. 10\u201320)." in by_id["mv_chapter"].text


def test_apa7_tier1_punctuation_magazine_blog_genre_expanded_pages_and_translators() -> None:
    plugin = _apa()
    cards = (
        # T1.5: Terminal punctuation inside closing quotes + stray trailing period on input titles
        SourceCard(
            source_id="ex6",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Jerrentrup", given="A."),
                Contributor(family="Mueller", given="T."),
            ),
            published_date=PartialDate(year=2018),
            title="Teaching medicine with the help of \u201cDr. House.\u201d",
            title_casing="sentence",
            container_title="PLOS ONE",
            volume="13",
            issue="3",
            article_number="e0196979",
            doi="10.1371/journal.pone.0196979",
        ),
        SourceCard(
            source_id="ex6b",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="J."),),
            published_date=PartialDate(year=2020),
            title='Students ask, "Why does this matter?"',
            title_casing="sentence",
            container_title="Educational Psychology",
            volume="40",
            issue="2",
            pages="123-45",
        ),
        SourceCard(
            source_id="strunk_ed",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Strunk", given="W."),),
            published_date=PartialDate(year=2000),
            title="The elements of style.",
            edition="4",
            publisher="Longman",
        ),
        SourceCard(
            source_id="strunk_plain",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Strunk", given="W."),),
            published_date=PartialDate(year=2001),
            title="The elements of style.",
            publisher="Longman",
        ),
        SourceCard(
            source_id="sub_dot",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="J."),),
            published_date=PartialDate(year=2021),
            title="Main title.",
            subtitle="A subtitle.",
            container_title="Journal",
            volume="10",
            pages="1024-38",
        ),
        SourceCard(
            source_id="us_abbrev",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="J."),),
            published_date=PartialDate(year=2022),
            title="Policy in the U.S.",
            publisher="Press",
        ),
        # T1.6: Magazine article with volume/issue/pages
        SourceCard(
            source_id="mag",
            source_type="article-magazine",
            authors=(Contributor(family="Weir", given="K."),),
            published_date=PartialDate(year=2017, month=1),
            title="Forgiveness can improve mental and physical health",
            container_title="Monitor on Psychology",
            volume="48",
            issue="1",
            pages="30",
        ),
        # T1.7: Blog post (authored & anonymous)
        SourceCard(
            source_id="blog_auth",
            source_type="post-weblog",
            authors=(Contributor(family="Ouellette", given="J."),),
            published_date=PartialDate(year=2019, month=11, day=15),
            title="Physicists capture first footage of quantum knots",
            container_title="Ars Technica",
            url="https://example.org/blog/knots",
        ),
        SourceCard(
            source_id="blog_anon",
            source_type="post-weblog",
            published_date=PartialDate(year=2020, month=5, day=1),
            title="Quantum knots in superfluid",
            container_title="Ars Technica",
            url="https://example.org/blog/anon",
        ),
        # T1.8: Bracketed [Genre] on report (without report_number), journal, book, webpage, preprint
        SourceCard(
            source_id="rep_genre",
            source_type=SourceType.REPORT,
            authors=(Contributor(literal="OECD", is_organisation=True),),
            published_date=PartialDate(year=2021),
            title="Climate transition pathways",
            genre="Policy brief",
            publisher="OECD",
        ),
        SourceCard(
            source_id="j_genre",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="J."),),
            published_date=PartialDate(year=2023),
            title="A call for open science",
            genre="Editorial",
            container_title="Psychological Science",
            volume="31",
            issue="1",
            pages="S1-S10",
        ),
        SourceCard(
            source_id="bk_genre",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Doe", given="J."),),
            published_date=PartialDate(year=2020),
            title="Audio guide",
            genre="Audiobook",
            publisher="Press",
        ),
        # T1.10: Translators on book_chapter and journal_article
        SourceCard(
            source_id="tr_art",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Piaget", given="J."),),
            translators=(Contributor(family="Trans", given="Tom"),),
            published_date=PartialDate(year=2020),
            title="Translated article",
            container_title="Journal of Mind",
            volume="5",
            pages="1-10",
        ),
        SourceCard(
            source_id="tr_ch",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Piaget", given="J."),),
            editors=(Contributor(family="Gruber", given="H. E."),),
            translators=(Contributor(family="Weaver", given="H."),),
            published_date=PartialDate(year=1977),
            title="The stages of intellectual development",
            container_title="Handbook of developmental psychology",
            volume="2",
            volume_title="Cognitive growth",
            pages="10-25",
            publisher="Basic Books",
        ),
    )
    plan = plugin.plan_document(cards)
    by_id = {e.source_id: e for e in plugin.render_bibliography(plan)}

    assert (
        by_id["ex6"].text
        == "Jerrentrup, A., & Mueller, T. (2018). Teaching medicine with the help of "
        "\u201cDr. House.\u201d PLOS ONE, 13(3), Article e0196979. "
        "https://doi.org/10.1371/journal.pone.0196979"
    )
    assert '?" ' in by_id["ex6b"].text
    assert "123\u2013145." in by_id["ex6b"].text
    assert by_id["strunk_ed"].text == "Strunk, W. (2000). The elements of style (4th ed.). Longman."
    assert [r.text for r in by_id["strunk_plain"].runs if r.italic] == ["The elements of style"]
    assert by_id["strunk_plain"].text == "Strunk, W. (2001). The elements of style. Longman."
    assert "Main title: A subtitle." in by_id["sub_dot"].text
    assert "1024\u20131038." in by_id["sub_dot"].text
    assert "Policy in the U.S. Press." in by_id["us_abbrev"].text
    assert (
        by_id["mag"].text
        == "Weir, K. (2017, January). Forgiveness can improve mental and physical health. "
        "Monitor on Psychology, 48(1), 30."
    )
    assert [r.text for r in by_id["mag"].runs if r.italic] == ["Monitor on Psychology", "48"]
    assert (
        by_id["blog_auth"].text
        == "Ouellette, J. (2019, November 15). Physicists capture first footage of quantum knots. "
        "Ars Technica. https://example.org/blog/knots"
    )
    assert [r.text for r in by_id["blog_auth"].runs if r.italic] == ["Ars Technica"]
    assert [r.text for r in by_id["blog_anon"].runs if r.italic] == ["Ars Technica"]
    r_blog_anon = plugin.render_cluster(
        CitationCluster("ba", "parenthetical", (CitationItem("blog_anon"),)),
        plan,
    )
    assert r_blog_anon.inline_text == '("Quantum Knots in Superfluid," 2020)'
    assert not any(r.italic for r in r_blog_anon.inline_runs)

    assert by_id["rep_genre"].text == "OECD. (2021). Climate transition pathways [Policy brief]."
    assert (
        by_id["j_genre"].text
        == "Smith, J. (2023). A call for open science [Editorial]. Psychological Science, 31(1), S1\u2013S10."
    )
    assert by_id["bk_genre"].text == "Doe, J. (2020). Audio guide [Audiobook]. Press."
    assert (
        by_id["tr_art"].text
        == "Piaget, J. (2020). Translated article (T. Trans, Trans.). Journal of Mind, 5, 1\u201310."
    )
    assert (
        by_id["tr_ch"].text
        == "Piaget, J. (1977). The stages of intellectual development (H. Weaver, Trans.). "
        "In H. E. Gruber (Ed.), Handbook of developmental psychology: Vol. 2. Cognitive growth "
        "(pp. 10\u201325). Basic Books."
    )
    assert [r.text for r in by_id["tr_ch"].runs if r.italic] == [
        "Handbook of developmental psychology: Vol. 2. Cognitive growth"
    ]


def test_apa7_tier1_locators_narrative_multi_crash_disambiguation_and_parent_org() -> None:
    plugin = _apa()
    s19 = SourceCard(
        source_id="s19",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Smith", given="Alice"),
            Contributor(family="Jones", given="Bob"),
        ),
        published_date=PartialDate(year=2019),
        title="First",
    )
    s20 = SourceCard(
        source_id="s20",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Smith", given="Alice"),
            Contributor(family="Jones", given="Bob"),
        ),
        published_date=PartialDate(year=2020),
        title="Second",
    )
    plan_loc = plugin.plan_document((s19, s20))

    # T1.9 & T1.12: Expanded locator page ranges, Chapter/Section long forms, plural range detection
    for loc, expected in (
        (Locator("chapter", "2"), "(Smith & Jones, 2019, Chapter 2)"),
        (Locator("chapter", "2", "3"), "(Smith & Jones, 2019, Chapters 2\u20133)"),
        (Locator("chapter", "2-3"), "(Smith & Jones, 2019, Chapters 2\u20133)"),
        (Locator("section", "3"), "(Smith & Jones, 2019, Section 3)"),
        (Locator("section", "3", "4"), "(Smith & Jones, 2019, Sections 3\u20134)"),
        (Locator("paragraph", "4-6"), "(Smith & Jones, 2019, paras. 4\u20136)"),
        (Locator("table", "1-2"), "(Smith & Jones, 2019, Tables 1\u20132)"),
        (Locator("line", "10"), "(Smith & Jones, 2019, line 10)"),
        (Locator("line", "10", "15"), "(Smith & Jones, 2019, lines 10\u201315)"),
        (Locator("page", "12", "14"), "(Smith & Jones, 2019, pp. 12\u201314)"),
        (Locator("page_range", "123", "45"), "(Smith & Jones, 2019, pp. 123\u2013145)"),
    ):
        cl = CitationCluster("lc", "parenthetical", (CitationItem("s19", locator=loc),))
        assert plugin.render_cluster(cl, plan_loc).inline_text == expected

    # Round-trip parsing of APA long-form Chapter/Section locators
    for text, kind, val, end in (
        ("(Smith, 2020, Chapter 2)", "chapter", "2", None),
        ("(Smith, 2020, Chapters 2\u20133)", "chapter", "2", "3"),
        ("(Smith, 2020, Section 3)", "section", "3", None),
        ("(Smith, 2020, Sections 3\u20134)", "section", "3", "4"),
    ):
        parsed = plugin.parse_citations(text)
        assert parsed and parsed[0].cluster is not None
        got_loc = parsed[0].cluster.items[0].locator
        assert got_loc is not None
        assert (got_loc.kind, got_loc.value, got_loc.end_value) == (kind, val, end)

    # T1.13: Multi-item same-author narrative citation uses narrative "and"
    cl_narr = CitationCluster("mn", "narrative", (CitationItem("s19"), CitationItem("s20")))
    assert plugin.render_cluster(cl_narr, plan_loc).inline_text == "Smith and Jones (2019, 2020)"

    # T1.11: Mixed secondary_of + identical org card must NOT crash with TypeError
    who20 = SourceCard(
        source_id="who20",
        source_type=SourceType.REPORT,
        authors=(Contributor(literal="World Health Organization", is_organisation=True),),
        published_date=PartialDate(year=2020),
        title="Global report",
    )
    jones22 = SourceCard(
        source_id="jones22",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Jones", given="Bob"),),
        published_date=PartialDate(year=2022),
        title="Review book",
    )
    cl_sec = CitationCluster(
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
    plan_sec = plugin.plan_document((who20, jones22), (cl_sec,))
    assert (
        plugin.render_cluster(cl_sec, plan_sec).inline_text
        == "(World Health Organization, 2020, as cited in Jones, 2022; World Health Organization, 2020)"
    )

    # T1.14: Second-author surname collision gets a/b; same person author vs editor gets a/b & collapses
    sj1 = SourceCard(
        source_id="sj1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "Alice"), Contributor("Jones", "Bob")),
        published_date=PartialDate(year=2020),
        title="Alpha study",
        container_title="Journal",
    )
    sj2 = SourceCard(
        source_id="sj2",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "Alice"), Contributor("Jones", "Carol")),
        published_date=PartialDate(year=2020),
        title="Beta study",
        container_title="Journal",
    )
    plan_sj = plugin.plan_document((sj1, sj2))
    assert dict(plan_sj.year_suffixes) == {"sj1": "a", "sj2": "b"}
    assert (
        plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("sj1"),)), plan_sj
        ).inline_text
        == "(Smith & Jones, 2020a)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c2", "parenthetical", (CitationItem("sj2"),)), plan_sj
        ).inline_text
        == "(Smith & Jones, 2020b)"
    )

    sa = SourceCard(
        "sa",
        SourceType.BOOK,
        authors=(Contributor("Smith", "Alice"),),
        published_date=PartialDate(2020),
        title="Authored",
    )
    se = SourceCard(
        "se",
        SourceType.BOOK,
        editors=(Contributor("Smith", "Alice"),),
        published_date=PartialDate(2020),
        title="Edited",
    )
    se19 = SourceCard(
        "se19",
        SourceType.BOOK,
        editors=(Contributor("Smith", "Alice"),),
        published_date=PartialDate(2019),
        title="Earlier edited",
    )
    plan_ae = plugin.plan_document((sa, se))
    assert dict(plan_ae.year_suffixes) == {"sa": "a", "se": "b"}
    plan_ae_col = plugin.plan_document((sa, se19))
    assert (
        plugin.render_cluster(
            CitationCluster("cc", "parenthetical", (CitationItem("sa"), CitationItem("se19"))),
            plan_ae_col,
        ).inline_text
        == "(Smith, 2019, 2020)"
    )

    # T1.15: Group author parent_organisation goes to publisher slot; specific agency in author & sort key
    nimh = SourceCard(
        source_id="nimh",
        source_type=SourceType.REPORT,
        authors=(
            Contributor(
                literal="National Institute of Mental Health",
                parent_organisation="U.S. Department of Health and Human Services",
                is_organisation=True,
            ),
        ),
        published_date=PartialDate(year=2020),
        title="Mental health statistics",
    )
    smith_m = SourceCard(
        source_id="smith_m",
        source_type=SourceType.BOOK,
        authors=(Contributor("Smith", "Mary"),),
        published_date=PartialDate(year=2020),
        title="Book",
    )
    plan_org = plugin.plan_document((nimh, smith_m))
    assert plan_org.bibliography_order == ("nimh", "smith_m")
    bib_org = plugin.render_bibliography(plan_org)
    assert (
        bib_org[0].text == "National Institute of Mental Health. (2020). Mental health statistics. "
        "U.S. Department of Health and Human Services."
    )
    assert (
        plugin.render_cluster(
            CitationCluster("co", "parenthetical", (CitationItem("nimh"),)), plan_org
        ).inline_text
        == "(National Institute of Mental Health, 2020)"
    )


def test_apa7_tier2_sorting_group_collapse_dates_names_and_fallbacks() -> None:
    from camp_cite.casing import to_sentence_case, to_title_case

    plugin = _apa()

    # T2.1: Apostrophe sorting (Oakley before O'Connor)
    plan_ap = plugin.plan_document(
        (
            SourceCard(
                "oc",
                SourceType.BOOK,
                authors=(Contributor("O'Connor", "Pat"),),
                published_date=PartialDate(2020),
                title="One",
            ),
            SourceCard(
                "ok",
                SourceType.BOOK,
                authors=(Contributor("Oakley", "Sam"),),
                published_date=PartialDate(2020),
                title="Two",
            ),
        )
    )
    assert plan_ap.bibliography_order == ("ok", "oc")

    # T2.2: No double strip_leading_article ("The A to Z of psychology" sorts under A before Miller)
    plan_art = plugin.plan_document(
        (
            SourceCard(
                "atoz",
                SourceType.BOOK,
                published_date=PartialDate(2020),
                title="The A to Z of psychology",
            ),
            SourceCard(
                "mid",
                SourceType.BOOK,
                authors=(Contributor("Miller", "Dan"),),
                published_date=PartialDate(2020),
                title="Middle",
            ),
        )
    )
    assert plan_art.bibliography_order == ("atoz", "mid")

    # T2.3: Group author suppress_author, dedupe [ABBR] in same cluster, 2nd-item locator collapse
    who19 = SourceCard(
        "who19",
        SourceType.REPORT,
        authors=(
            Contributor(
                literal="World Health Organization",
                is_organisation=True,
                organisation_abbreviation="WHO",
            ),
        ),
        published_date=PartialDate(2019),
        title="Earlier",
    )
    who20 = SourceCard(
        "who20",
        SourceType.REPORT,
        authors=(
            Contributor(
                literal="World Health Organization",
                is_organisation=True,
                organisation_abbreviation="WHO",
            ),
        ),
        published_date=PartialDate(2020),
        title="Later",
    )
    cl_sup_first = CitationCluster(
        "g1", "parenthetical", (CitationItem("who20"),), 0, suppress_author=True
    )
    cl_full_second = CitationCluster(
        "g2", "parenthetical", (CitationItem("who20"),), 1, suppress_author=False
    )
    plan_g = plugin.plan_document((who20,), (cl_sup_first, cl_full_second))
    assert plugin.render_cluster(cl_sup_first, plan_g).inline_text == "(2020)"
    assert (
        plugin.render_cluster(cl_full_second, plan_g).inline_text
        == "(World Health Organization [WHO], 2020)"
    )

    cl_sup_multi = CitationCluster(
        "sm",
        "parenthetical",
        (CitationItem("who19"), CitationItem("who20")),
        0,
        suppress_author=True,
    )
    assert (
        plugin.render_cluster(cl_sup_multi, plugin.plan_document((who19, who20))).inline_text
        == "(2019, 2020)"
    )

    cl_dup = CitationCluster(
        "gd",
        "parenthetical",
        (CitationItem("who19", locator=Locator("page", "5")), CitationItem("who20")),
        0,
    )
    plan_gd = plugin.plan_document((who19, who20), (cl_dup,))
    assert (
        plugin.render_cluster(cl_dup, plan_gd).inline_text
        == "(World Health Organization [WHO], 2019, p. 5; WHO, 2020)"
    )

    cl_2nd_loc = CitationCluster(
        "l2",
        "parenthetical",
        (CitationItem("who19"), CitationItem("who20", locator=Locator("page", "5"))),
        0,
    )
    plan_l2 = plugin.plan_document((who19, who20), (cl_2nd_loc,))
    assert (
        plugin.render_cluster(cl_2nd_loc, plan_l2).inline_text
        == "(World Health Organization [WHO], 2019, 2020, p. 5)"
    )

    # T2.4: Date ranges, seasons, 3-digit years, raw-only date sort
    mag_rng = SourceCard(
        "mag1",
        "article-magazine",
        authors=(Contributor("Smith", "Alice"),),
        published_date=PartialDate(year=2020, month=5, end_year=2020, end_month=6),
        title="Summer feature",
        container_title="The Atlantic",
    )
    day_rng = SourceCard(
        "day1",
        SourceType.NEWS_ARTICLE,
        authors=(Contributor("Smith", "Alice"),),
        published_date=PartialDate(
            year=2020, month=5, day=14, end_year=2020, end_month=5, end_day=16
        ),
        title="Weekend story",
        container_title="The Guardian",
    )
    plan_dr = plugin.plan_document((mag_rng, day_rng))
    bib_dr = {e.source_id: e.text for e in plugin.render_bibliography(plan_dr)}
    assert "(2020a, May\u2013June)." in bib_dr["mag1"]
    assert "(2020b, May 14\u201316)." in bib_dr["day1"]

    c_fall = SourceCard(
        "fall",
        "article-magazine",
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(year=2020, season="fall"),
        title="Alpha",
        container_title="Q",
    )
    c_spring = SourceCard(
        "spring",
        "article-magazine",
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(year=2020, season="Spring"),
        title="Zebra",
        container_title="Q",
    )
    plan_sea = plugin.plan_document((c_fall, c_spring))
    assert plan_sea.bibliography_order == ("spring", "fall")
    bib_sea = {e.source_id: e.text for e in plugin.render_bibliography(plan_sea)}
    assert "(2020a, Spring)." in bib_sea["spring"]
    assert "(2020b, Fall)." in bib_sea["fall"]

    plan_731 = plugin.plan_document(
        (
            SourceCard(
                "b1",
                SourceType.BOOK,
                authors=(Contributor("Bede", is_mononym=True),),
                published_date=PartialDate(731),
                title="History A",
            ),
            SourceCard(
                "b2",
                SourceType.BOOK,
                authors=(Contributor("Bede", is_mononym=True),),
                published_date=PartialDate(731),
                title="History B",
            ),
        )
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c", "parenthetical", (CitationItem("b1"),)), plan_731
        ).inline_text
        == "(Bede, 731a)"
    )

    plan_raw = plugin.plan_document(
        (
            SourceCard(
                "raw2020",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(raw="2020"),
                title="Raw",
            ),
            SourceCard(
                "y1999",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(1999),
                title="Structured",
            ),
        )
    )
    assert plan_raw.bibliography_order == ("y1999", "raw2020")

    # T2.5: dropping_particle with lead initials, 22 natural editors cap, editor+translator dedupe, has_et_al collision
    plan_dg = plugin.plan_document(
        (
            SourceCard(
                "dg1",
                SourceType.BOOK,
                authors=(Contributor("Gaulle", "Charles", dropping_particle="de"),),
                published_date=PartialDate(1954),
                title="Memoirs",
            ),
            SourceCard(
                "dg2",
                SourceType.BOOK,
                authors=(Contributor("Gaulle", "Henri", dropping_particle="de"),),
                published_date=PartialDate(1960),
                title="Notes",
            ),
        )
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c", "parenthetical", (CitationItem("dg1"),)), plan_dg
        ).inline_text
        == "(C. de Gaulle, 1954)"
    )

    eds22 = tuple(Contributor(family=f"Ed{i:02d}", given="A.") for i in range(1, 23))
    ch22 = SourceCard(
        "ch22",
        SourceType.BOOK_CHAPTER,
        authors=(Contributor("Smith", "A."),),
        editors=eds22,
        published_date=PartialDate(2020),
        title="Ch",
        container_title="Big handbook",
        pages="1-10",
        publisher="Press",
    )
    bib_ch22 = plugin.render_bibliography(plugin.plan_document((ch22,)))[0].text
    assert "A. Ed19, ... A. Ed22 (Eds.)" in bib_ch22
    assert "Ed20" not in bib_ch22

    edtr = SourceCard(
        "edtr",
        SourceType.BOOK,
        authors=(Contributor("Freud", "S."),),
        editors=(Contributor("Strachey", "J."),),
        translators=(Contributor("Strachey", "J."),),
        published_date=PartialDate(1953),
        title="Standard edition",
        publisher="Hogarth",
    )
    assert (
        "(J. Strachey, Ed. & Trans.)."
        in plugin.render_bibliography(plugin.plan_document((edtr,)))[0].text
    )

    het1 = SourceCard(
        "het1",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "Alice"),),
        has_et_al=True,
        published_date=PartialDate(2020),
        title="Partial",
    )
    het2 = SourceCard(
        "het2",
        SourceType.JOURNAL_ARTICLE,
        authors=(
            Contributor("Smith", "Alice"),
            Contributor("Jones", "Bob"),
            Contributor("Brown", "Carol"),
        ),
        published_date=PartialDate(2020),
        title="Full",
    )
    plan_het = plugin.plan_document((het1, het2))
    assert (
        plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("het1"),)), plan_het
        ).inline_text
        == "(Smith et al., 2020)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c2", "parenthetical", (CitationItem("het2"),)), plan_het
        ).inline_text
        == "(Smith, Jones, & Brown, 2020)"
    )

    # T2.6: original_title & end_year without spurious a/b, anon book/thesis & short-title a/b, DOI display, casing, report order, manuscript, book_chapter empty CT, other+editors, numeric vol sort, narrative secondary prefix
    orig1 = SourceCard(
        "orig1",
        SourceType.BOOK,
        authors=(Contributor("Freud", "S."),),
        published_date=PartialDate(2020),
        original_date=PartialDate(year=1900, end_year=1901),
        original_title="Die Traumdeutung",
        title="The interpretation of dreams",
        publisher="Press",
    )
    orig2 = SourceCard(
        "orig2",
        SourceType.BOOK,
        authors=(Contributor("Freud", "S."),),
        published_date=PartialDate(2020),
        title="Later essays",
        publisher="Press",
    )
    plan_orig = plugin.plan_document((orig1, orig2))
    assert dict(plan_orig.year_suffixes) == {}
    assert (
        plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("orig1"),)), plan_orig
        ).inline_text
        == "(Freud, 1900\u20131901/2020)"
    )
    bib_orig = {e.source_id: e for e in plugin.render_bibliography(plan_orig)}
    assert bib_orig["orig1"].text.endswith(
        "(Original work published as Die Traumdeutung, 1900\u20131901)"
    )
    assert "Die Traumdeutung" in [r.text for r in bib_orig["orig1"].runs if r.italic]

    anon_bk = SourceCard(
        "abk",
        SourceType.BOOK,
        published_date=PartialDate(2020),
        title="Encyclopedia of science",
        volume="2",
        volume_title="Chemistry and Physics",
        edition="3",
        publisher="Academic Press",
    )
    anon_th = SourceCard(
        "ath",
        SourceType.THESIS,
        published_date=PartialDate(2020),
        title="Anonymous dissertation",
        report_number="12345",
        genre="Doctoral dissertation",
        institution="State University",
        archive="ProQuest",
    )
    an1 = SourceCard(
        "an1",
        SourceType.BOOK,
        published_date=PartialDate(2020),
        title="Global health report: Part one",
    )
    an2 = SourceCard(
        "an2",
        SourceType.BOOK,
        published_date=PartialDate(2020),
        title="Global health report: Part two",
    )
    plan_an = plugin.plan_document((anon_bk, anon_th, an1, an2))
    bib_an = {e.source_id: e.text for e in plugin.render_bibliography(plan_an)}
    assert (
        bib_an["abk"]
        == "Encyclopedia of science: Vol. 2. Chemistry and physics (3rd ed.). (2020). Academic Press."
    )
    assert (
        bib_an["ath"]
        == "Anonymous dissertation (Publication No. 12345) [Doctoral dissertation, State University]. (2020). ProQuest."
    )
    assert dict(plan_an.year_suffixes) == {"an1": "a", "an2": "b"}

    doi_dx = SourceCard(
        "dx",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "J."),),
        published_date=PartialDate(2020),
        title="T",
        container_title="J",
        doi="dx.doi.org/10.1037/rev0000126",
    )
    doi_443 = SourceCard(
        "d443",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "J."),),
        published_date=PartialDate(2021),
        title="T2",
        container_title="J",
        doi="https://doi.org:443/10.1037/rev0000126",
    )
    bib_doi = {
        e.source_id: e.text
        for e in plugin.render_bibliography(plugin.plan_document((doi_dx, doi_443)))
    }
    assert bib_doi["dx"].endswith("https://doi.org/10.1037/rev0000126")
    assert bib_doi["d443"].endswith("https://doi.org/10.1037/rev0000126")

    assert to_title_case("PLOS COMPUTATIONAL BIOLOGY") == "PLOS Computational Biology"
    assert (
        to_title_case("day-to-day studies if needed: a step-by-step review")
        == "Day-to-Day Studies if Needed: A Step-by-Step Review"
    )
    assert (
        to_sentence_case("First Sentence. Second Sentence About U.S. Policy")
        == "First sentence. Second sentence about U.S. policy"
    )

    rep_combo = SourceCard(
        "rc",
        SourceType.REPORT,
        authors=(Contributor("Jones", "R."),),
        published_date=PartialDate(2021),
        title="Energy outlook",
        genre="technical report",
        report_number="45",
        collection_title="Energy Series",
        edition="2",
        publisher="IEA",
    )
    ms = SourceCard(
        "ms",
        "manuscript",
        authors=(Contributor("Yoo", "J."),),
        published_date=PartialDate(2016),
        title="Linking positive affect to blood lipids",
        institution="Department of Psychology, University of Wisconsin\u2013Madison",
    )
    ch_no_ct = SourceCard(
        "ch0",
        SourceType.BOOK_CHAPTER,
        authors=(Contributor("Smith", "A."),),
        editors=(Contributor("Jones", "A."),),
        published_date=PartialDate(2020),
        title="Orphan chapter",
        pages="10-20",
        publisher="Press",
    )
    other_ed = SourceCard(
        "oed",
        SourceType.OTHER,
        authors=(Contributor("Smith", "A."),),
        editors=(Contributor("Jones", "B."),),
        published_date=PartialDate(2020),
        title="Misc chapter",
        container_title="Anthology",
        pages="5-15",
        publisher="Press",
    )
    vol_q = SourceCard(
        "vq",
        SourceType.BOOK,
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(2020),
        title="Why do we think?",
        volume="2",
        volume_title="Cognitive Models",
        publisher="Press",
    )
    bib_misc = {
        e.source_id: e.text
        for e in plugin.render_bibliography(
            plugin.plan_document((rep_combo, ms, ch_no_ct, other_ed, vol_q))
        )
    }
    assert (
        bib_misc["rc"]
        == "Jones, R. (2021). Energy outlook (Technical Report No. 45; 2nd ed., Energy Series). IEA."
    )
    assert (
        bib_misc["ms"]
        == "Yoo, J. (2016). Linking positive affect to blood lipids [Unpublished manuscript]. Department of Psychology, University of Wisconsin\u2013Madison."
    )
    assert ", ." not in bib_misc["ch0"]
    assert "In A. Jones (Ed.) (pp. 10\u201320)." in bib_misc["ch0"]
    assert "In B. Jones (Ed.), Anthology (pp. 5\u201315). Press." in bib_misc["oed"]
    assert "Why do we think? Vol. 2. Cognitive models. Press." in bib_misc["vq"]

    # Numeric volume sort (2 before 10) & narrative secondary_of prefix
    plan_vs = plugin.plan_document(
        (
            SourceCard(
                "v10",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(2020),
                title="Series",
                volume="10",
            ),
            SourceCard(
                "v2",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(2020),
                title="Series",
                volume="2",
            ),
        )
    )
    assert plan_vs.bibliography_order == ("v2", "v10")

    j22 = SourceCard(
        "j22",
        SourceType.BOOK,
        authors=(Contributor("Jones", "B."),),
        published_date=PartialDate(2022),
        title="Book",
    )
    cl_sp = CitationCluster(
        "sp",
        "narrative",
        (
            CitationItem(
                "j22", prefix="see", secondary_of=SecondaryRef(author="Freud", year="1900")
            ),
        ),
    )
    assert (
        plugin.render_cluster(cl_sp, plugin.plan_document((j22,), (cl_sp,))).inline_text
        == "Freud (see 1900, as cited in Jones, 2022)"
    )


def test_apa7_security_hardening_and_review_followup_regressions() -> None:
    from camp_cite.identifiers import canonical_url

    plugin = _apa()

    # 1. Linear-time canonical_url with 20k trailing ')' and season with 20k internal spaces
    started = time.process_time()
    assert canonical_url("https://example.com/" + ")" * 20_000) == "https://example.com/"
    season_card = SourceCard(
        "long_season",
        "article-magazine",
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(year=2024, season="a" + " " * 20_000 + "b"),
        title="Season test",
        container_title="Quarterly",
    )
    bib_season = plugin.render_bibliography(plugin.plan_document((season_card,)))
    assert len(bib_season) == 1
    assert time.process_time() - started < 2.0

    # 2. >4,300-digit volume and pages do not raise Python int-str-digits ValueError
    huge_vol = SourceCard(
        "huge_vol",
        SourceType.BOOK,
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(2020),
        title="Series",
        volume="9" * 4301,
    )
    huge_pages = SourceCard(
        "huge_pages",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(2020),
        title="Long pages",
        container_title="Journal",
        volume="1",
        pages="1" + "0" * 4300 + "-2",
    )
    plan_huge = plugin.plan_document((huge_vol, huge_pages))
    bib_huge = {e.source_id: e.text for e in plugin.render_bibliography(plan_huge)}
    assert "1" + "0" * 4300 + "\u2013" + "1" + "0" * 4299 + "2" in bib_huge["huge_pages"]
    assert "Vol. " + "9" * 4301 in bib_huge["huge_vol"]

    # 3. Stray trailing periods stripped on container_title and collection_title
    dot_journal = SourceCard(
        "dot_j",
        SourceType.JOURNAL_ARTICLE,
        authors=(Contributor("Smith", "A."),),
        published_date=PartialDate(2020),
        title="Article",
        container_title="Journal Name.",
        volume="12",
        issue="3",
        pages="1-10",
    )
    dot_series = SourceCard(
        "dot_s",
        SourceType.REPORT,
        authors=(Contributor("Jones", "R."),),
        published_date=PartialDate(2021),
        title="Energy outlook",
        report_number="45",
        edition="2",
        collection_title="Series Name.",
        publisher="IEA",
    )
    bib_dots = {
        e.source_id: e
        for e in plugin.render_bibliography(plugin.plan_document((dot_journal, dot_series)))
    }
    assert "Journal Name, 12(3), 1\u201310." in bib_dots["dot_j"].text
    assert [r.text for r in bib_dots["dot_j"].runs if r.italic] == ["Journal Name", "12"]
    assert "(Report No. 45; 2nd ed., Series Name)." in bib_dots["dot_s"].text

    # 4. Raw-only date "14 May 2020" sorts as 2020 (after 1999), while "731" still sorts as 731
    plan_raw_dates = plugin.plan_document(
        (
            SourceCard(
                "raw_dmy",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(raw="14 May 2020"),
                title="DMY",
            ),
            SourceCard(
                "y1999",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(1999),
                title="Structured",
            ),
            SourceCard(
                "raw_731",
                SourceType.BOOK,
                authors=(Contributor("Smith", "A."),),
                published_date=PartialDate(raw="731"),
                title="Early",
            ),
        )
    )
    assert plan_raw_dates.bibliography_order == ("raw_731", "y1999", "raw_dmy")

    # 5. Blog entry with parent_organisation emits parent_organisation after italic blog name
    blog_parent = SourceCard(
        "blog_p",
        "post-weblog",
        authors=(
            Contributor(
                literal="National Institute of Mental Health",
                parent_organisation="U.S. Department of Health and Human Services",
                is_organisation=True,
            ),
        ),
        published_date=PartialDate(year=2020, month=5, day=1),
        title="Director message on mental health",
        container_title="NIMH Blog",
        url="https://example.org/nimh/blog",
    )
    bib_bp = plugin.render_bibliography(plugin.plan_document((blog_parent,)))[0]
    assert (
        bib_bp.text
        == "National Institute of Mental Health. (2020, May 1). Director message on mental health. "
        "NIMH Blog. U.S. Department of Health and Human Services. https://example.org/nimh/blog"
    )
    assert [r.text for r in bib_bp.runs if r.italic] == ["NIMH Blog"]

    # 6. Negative prose tests: chapters/sections/paragraphs/lines in prose are not parsed as locators
    for prose in (
        "These chapters outline the methodology in detail.",
        "Several sections were revised after peer review.",
        "Earlier paragraphs introduced the main hypotheses.",
        "Multiple lines of evidence support the model.",
        "(Smith, 2020, chapters discussed in detail)",
        "(Smith, 2020, sections of the report)",
        "(Smith, 2020, paragraphs on methodology)",
        "(Smith, 2020, lines of reasoning)",
    ):
        for cand in plugin.parse_citations(prose):
            if cand.cluster is not None:
                for item in cand.cluster.items:
                    assert item.locator is None, (
                        f"False locator parsed from {prose!r}: {item.locator!r}"
                    )

    # 7. Season formatting collapses excessive internal whitespace cleanly via public bibliography API
    season_ws_cards = (
        SourceCard(
            "sea_space",
            "article-magazine",
            authors=(Contributor("Lee", "S."),),
            published_date=PartialDate(year=2024, season="Spring" + " " * 25_000 + "Fall"),
            title="Seasonal storm report",
            container_title="Coastal Monthly",
        ),
        SourceCard(
            "sea_dash",
            "article-magazine",
            authors=(Contributor("Kim", "M."),),
            published_date=PartialDate(
                year=2024, season="spring" + " " * 25_000 + "-" + " " * 25_000 + "fall"
            ),
            title="Seasonal wave report",
            container_title="Coastal Monthly",
        ),
    )
    bib_sea_ws = {
        e.source_id: e.text
        for e in plugin.render_bibliography(plugin.plan_document(season_ws_cards))
    }
    assert "(2024, Spring Fall)." in bib_sea_ws["sea_space"]
    assert "(2024, Spring\u2013Fall)." in bib_sea_ws["sea_dash"]


def test_apa7_terminal_period_moves_inside_closing_double_quotes_only() -> None:
    from camp_cite import generate

    cards = (
        SourceCard(
            source_id="jerrentrup_curly",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Jerrentrup", given="A."),
                Contributor(family="Mueller", given="T."),
            ),
            published_date=PartialDate(year=2018),
            title="Teaching medicine with the help of \u201cDr. House\u201d",
            title_casing="sentence",
            container_title="PLOS ONE",
            volume="13",
            issue="3",
            article_number="e0196979",
            doi="10.1371/journal.pone.0196979",
        ),
        SourceCard(
            source_id="jerrentrup_straight",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Doe", given="J."),),
            published_date=PartialDate(year=2019),
            title='Teaching medicine with the help of "Dr. House"',
            title_casing="sentence",
            container_title="PLOS ONE",
            volume="14",
            issue="1",
            article_number="e0200001",
        ),
        SourceCard(
            source_id="possessive_single",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Brown", given="A."),),
            published_date=PartialDate(year=2021),
            title="The Students\u2019",
            title_casing="sentence",
            publisher="Academic Press",
        ),
    )

    apa_entries = {e.source_id: e for e in generate(cards, style_id="apa7").entries}
    assert (
        apa_entries["jerrentrup_curly"].text
        == "Jerrentrup, A., & Mueller, T. (2018). Teaching medicine with the help of "
        "\u201cDr. House.\u201d PLOS ONE, 13(3), Article e0196979. "
        "https://doi.org/10.1371/journal.pone.0196979"
    )
    assert 'of "Dr. House." PLOS ONE,' in apa_entries["jerrentrup_straight"].text
    assert "\u201cDr. House\u201d." not in apa_entries["jerrentrup_curly"].text
    assert '"Dr. House".' not in apa_entries["jerrentrup_straight"].text
    # Plural possessive single quote keeps the period outside and preserves italics.
    assert "The Students\u2019. Academic Press." in apa_entries["possessive_single"].text
    assert [r.text for r in apa_entries["possessive_single"].runs if r.italic] == [
        "The Students\u2019"
    ]

    # UK and Australian Harvard keep logical punctuation outside double quotes.
    ctr_entries = {e.source_id: e.text for e in generate(cards[:1], style_id="harvard_ctr").entries}
    au_entries = {e.source_id: e.text for e in generate(cards[:1], style_id="harvard_au").entries}
    assert "\u201cDr. House\u201d'," in ctr_entries["jerrentrup_curly"]
    assert "\u201cDr. House\u201d'," in au_entries["jerrentrup_curly"]
