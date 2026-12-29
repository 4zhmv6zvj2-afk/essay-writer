"""Regression suite for Cite Them Right (13th ed., 2025) compliance in harvard_ctr."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from docx import Document

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    TextDraftInput,
    check,
    generate,
    get_style,
    parse_locator,
)
from camp_cite.styles.harvard_ctr import runs_for_saved_line


def _italic_spans(runs: tuple[Any, ...]) -> list[str]:
    return [r.text for r in runs if r.italic]


# ---------------------------------------------------------------------------
# 1. Section F & G1.1 Books
# ---------------------------------------------------------------------------


def test_ctr13_books_authors_editors_anon_edition_and_no_city() -> None:
    one = SourceCard(
        source_id="b1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="McCormick", given="John Michael"),),
        published_date=PartialDate(year=2024),
        title="Applied Environmental Law: Policy in Practice",
        edition="7th",
        publisher_place="London",
        publisher="Bloomsbury",
    )
    two = SourceCard(
        source_id="b2",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Pears", given="Richard"),
            Contributor(family="Shields", given="Graham"),
        ),
        published_date=PartialDate(year=2025),
        title="Cite Them Right: The Essential Referencing Guide",
        edition="13th",
        publisher_place="London",
        publisher="Bloomsbury",
    )
    three = SourceCard(
        source_id="b3",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Adams", given="Ada"),
            Contributor(family="Baker", given="Ben"),
            Contributor(family="Clark", given="Claire"),
        ),
        published_date=PartialDate(year=2023),
        title="Drivers of Sustainable Supply Chain Management: Identification and Classification",
        publisher_place="Oxford",
        publisher="Oxford University Press",
    )
    four = SourceCard(
        source_id="b4",
        source_type=SourceType.BOOK,
        authors=(
            Contributor(family="Alpha", given="Alice"),
            Contributor(family="Beta", given="Bob"),
            Contributor(family="Gamma", given="Carol"),
            Contributor(family="Delta", given="Dan"),
        ),
        published_date=PartialDate(year=2022),
        title="Collaborative Urban Design",
        publisher_place="Cambridge",
        publisher="MIT Press",
    )
    ed_single = SourceCard(
        source_id="b5",
        source_type=SourceType.BOOK,
        editors=(Contributor(family="Patel", given="Raj"),),
        published_date=PartialDate(year=2021),
        title="Public Finance Debates",
        publisher_place="London",
        publisher="Routledge",
    )
    ed_multi = SourceCard(
        source_id="b6",
        source_type=SourceType.BOOK,
        editors=(
            Contributor(family="King", given="Laura"),
            Contributor(family="Scott", given="Mark"),
        ),
        published_date=PartialDate(year=2020),
        title="Climate Governance",
        publisher_place="Edinburgh",
        publisher="Edinburgh University Press",
    )
    anon = SourceCard(
        source_id="b7",
        source_type=SourceType.BOOK,
        published_date=PartialDate(year=1990),
        title="Treasures of Britain and treasures of Ireland",
        publisher_place="London",
        publisher="Reader's Digest Association Ltd",
    )

    res = generate((one, two, three, four, ed_single, ed_multi, anon), style_id="harvard_ctr")
    by_entry = {e.source_id: e for e in res.entries}
    by_cite = {c.source_id: c for c in res.citations}

    # Closed-up initials, no publisher city, lowercase after colon, 7th edn.
    assert (
        by_entry["b1"].text
        == "McCormick, J.M. (2024) Applied environmental law: policy in practice. 7th edn. Bloomsbury."
    )
    assert "London:" not in by_entry["b1"].text

    assert (
        by_entry["b2"].text
        == "Pears, R. and Shields, G. (2025) Cite them right: the essential referencing guide. 13th edn. Bloomsbury."
    )
    assert (
        by_entry["b3"].text
        == "Adams, A., Baker, B. and Clark, C. (2023) Drivers of sustainable supply chain management: identification and classification. Oxford University Press."
    )
    # 3 authors remain named in text (et al. starts at 4)
    assert by_cite["b3"].parenthetical == "(Adams, Baker and Clark, 2023)"

    # 4+ authors: italic et al. in text, ALL named authors in reference list
    assert by_cite["b4"].parenthetical == "(Alpha et al., 2022)"
    assert any(r.italic and "et al." in r.text for r in by_cite["b4"].parenthetical_runs)
    assert by_entry["b4"].text.startswith(
        "Alpha, A., Beta, B., Gamma, C. and Delta, D. (2022) Collaborative urban design. MIT Press."
    )

    assert by_entry["b5"].text == "Patel, R. (ed.) (2021) Public finance debates. Routledge."
    assert (
        by_entry["b6"].text
        == "King, L. and Scott, M. (eds) (2020) Climate governance. Edinburgh University Press."
    )

    # G1.1 anonymous book: NO full stop after (Year)
    assert (
        by_entry["b7"].text
        == "Treasures of Britain and treasures of Ireland (1990) Reader's Digest Association Ltd."
    )
    assert "(1990)." not in by_entry["b7"].text
    assert _italic_spans(by_entry["b7"].runs) == ["Treasures of Britain and treasures of Ireland"]


# ---------------------------------------------------------------------------
# 2. G1.6 Chapters, G2.1 Journals, G2.2 Advance Online
# ---------------------------------------------------------------------------


def test_ctr13_chapters_journals_and_advance_online() -> None:
    chapter_print = SourceCard(
        source_id="ch1",
        source_type=SourceType.BOOK_CHAPTER,
        authors=(Contributor(family="Black", given="Julia"),),
        editors=(
            Contributor(family="Baldwin", given="Robert"),
            Contributor(family="Cave", given="Martin"),
        ),
        published_date=PartialDate(year=2023),
        title="The Role of Risk in Regulation",
        container_title="The Oxford Handbook of Regulation",
        publisher_place="Oxford",
        publisher="Oxford University Press",
        pages="29-42",
    )
    chapter_elided_doi = SourceCard(
        source_id="ch2",
        source_type=SourceType.BOOK_CHAPTER,
        authors=(Contributor(family="Green", given="Hannah"),),
        editors=(Contributor(family="Jones", given="Alex"),),
        published_date=PartialDate(year=2024),
        title="Fiscal Policy Tools",
        container_title="Handbook of Public Finance",
        publisher_place="London",
        publisher="Routledge",
        pages="90-9",
        doi="10.1000/chap-90-99",
        accessed_date=PartialDate(year=2025, month=1, day=10),
    )
    journal_doi = SourceCard(
        source_id="j1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Lee", given="Min"),),
        published_date=PartialDate(year=2024),
        title="Grid Decarbonisation Pathways",
        container_title="Energy Policy",
        volume="180",
        issue="4",
        pages="565-578",
        doi="https://doi.org/10.1000/ep.565",
        accessed_date=PartialDate(year=2025, month=2, day=1),
    )
    journal_article_num = SourceCard(
        source_id="j2",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Patel", given="Rohan"),),
        published_date=PartialDate(year=2024),
        title="Urban Heat Resilience",
        container_title="Environmental Research Letters",
        volume="19",
        issue="2",
        article_number="1157",
        doi="10.1000/erl.1157",
    )
    journal_url_only = SourceCard(
        source_id="j3",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Khan", given="Ayesha"),),
        published_date=PartialDate(year=2023),
        title="Transit Equity in Practice",
        container_title="Urban Studies",
        volume="60",
        issue="3",
        pages="400-418",
        url="https://example.org/urban-studies/60-3",
        accessed_date=PartialDate(year=2024, month=5, day=12),
    )
    journal_in_press = SourceCard(
        source_id="j4",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Chen", given="Mei"),),
        published_date=PartialDate(status="in_press"),
        title="Forthcoming Clinical Outcomes",
        container_title="The Lancet",
        doi="10.1000/lancet.inpress",
        accessed_date=PartialDate(year=2024, month=5, day=6),
    )

    res = generate(
        (
            chapter_print,
            chapter_elided_doi,
            journal_doi,
            journal_article_num,
            journal_url_only,
            journal_in_press,
        ),
        style_id="harvard_ctr",
    )
    by_id = {e.source_id: e for e in res.entries}

    # Chapters: no city, en-dash, unelided 90-9 -> 90–99, DOI has no trailing period & no Accessed
    assert (
        by_id["ch1"].text
        == "Black, J. (2023) 'The role of risk in regulation', in R. Baldwin and M. Cave (eds), The Oxford Handbook of Regulation. Oxford University Press, pp. 29\u201342."
    )
    assert "Oxford:" not in by_id["ch1"].text

    assert (
        by_id["ch2"].text
        == "Green, H. (2024) 'Fiscal policy tools', in A. Jones (ed.), Handbook of Public Finance. Routledge, pp. 90\u201399. Available at: https://doi.org/10.1000/chap-90-99"
    )
    assert "Accessed:" not in by_id["ch2"].text

    # Journals: Title Case journal name, en-dash pp., ', article N', DOI no trailing period
    assert (
        by_id["j1"].text
        == "Lee, M. (2024) 'Grid decarbonisation pathways', Energy Policy, 180(4), pp. 565\u2013578. Available at: https://doi.org/10.1000/ep.565"
    )
    assert "Accessed:" not in by_id["j1"].text
    assert by_id["j2"].text == (
        "Patel, R. (2024) 'Urban heat resilience', Environmental Research Letters, 19(2), "
        "article 1157. Available at: https://doi.org/10.1000/erl.1157"
    )
    assert "article number" not in by_id["j2"].text

    # G2.1 URL-only journal includes (Accessed: Date).
    assert (
        by_id["j3"].text
        == "Khan, A. (2023) 'Transit equity in practice', Urban Studies, 60(3), pp. 400\u2013418. Available at: https://example.org/urban-studies/60-3 (Accessed: 12 May 2024)."
    )

    # G2.2 Advance online / in press includes (in press). + (Accessed: Date). even with DOI
    assert (
        by_id["j4"].text
        == "Chen, M. (in press) 'Forthcoming clinical outcomes', The Lancet (in press). Available at: https://doi.org/10.1000/lancet.inpress (Accessed: 6 May 2024)."
    )
    assert _italic_spans(by_id["j4"].runs) == ["The Lancet"]


# ---------------------------------------------------------------------------
# 3. G3.2 Conference, G17.3 Dataset, G23 Software/Apps, G24 Locators, G33 AI
# ---------------------------------------------------------------------------


def test_ctr13_conference_dataset_software_locators_and_generative_ai() -> None:
    conf = SourceCard(
        source_id="c1",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Garcia", given="Elena"),),
        published_date=PartialDate(year=2024),
        title="Adaptive Smart Grids",
        container_title="Proceedings of the European Energy Conference",
        conference_location="Universitat Politècnica de València (Spain)",
        conference_date=PartialDate(year=2024, month=6, day=19, end_day=22),
        publisher_place="New York",
        publisher="IEEE",
        pages="683-690",
    )
    dataset = SourceCard(
        source_id="d1",
        source_type=SourceType.DATASET,
        authors=(Contributor(literal="National Cancer Institute", is_organisation=True),),
        published_date=PartialDate(year=2021),
        title="Surveillance Epidemiology and End Results (SEER) Data 1973-2024",
        archive="National Cancer Institute",
        url="https://example.org/seer-data",
        accessed_date=PartialDate(year=2024, month=5, day=14),
    )
    app = SourceCard(
        source_id="sw1",
        source_type=SourceType.SOFTWARE,
        raw_source_type="mobile_app",
        authors=(Contributor(literal="TransitLab", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="CityRail Planner",
        version="4.2",
        publisher_place="London",
        publisher="TransitLab Ltd",
    )
    ai_private = SourceCard(
        source_id="ai1",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="OpenAI", is_organisation=True),),
        published_date=PartialDate(year=2024, month=4, day=2),
        title="ChatGPT response to Alex Student",
        genre="Generative AI response",
    )
    ai_art = SourceCard(
        source_id="ai2",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="Shutterstock AI", is_organisation=True),),
        published_date=PartialDate(year=2023),
        title="Photo of pond with lotus flower",
        genre="Digital art",
        url="https://example.org/ai-art",
        accessed_date=PartialDate(year=2024, month=5, day=10),
    )
    ai_prompt = SourceCard(
        source_id="ai3",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="Google", is_organisation=True),),
        published_date=PartialDate(year=2024, month=5, day=23),
        title="AI-generated text by Gemini with prompt 'Explain transit equity'",
        genre="Generative AI response",
        url="https://example.org/share/1",
        accessed_date=PartialDate(year=2024, month=5, day=24),
    )
    web_quoted_sub = SourceCard(
        source_id="web1",
        source_type=SourceType.WEBPAGE,
        authors=(Contributor(family="Amos", given="Jonathan"),),
        published_date=PartialDate(year=2024),
        title="Climate change: 'ice bumps' reveal history of Antarctic melting",
        url="https://example.org/antarctic-ice",
        accessed_date=PartialDate(year=2024, month=6, day=1),
    )

    res = generate(
        (conf, dataset, app, ai_private, ai_art, ai_prompt, web_quoted_sub),
        style_id="harvard_ctr",
    )
    by_id = {e.source_id: e for e in res.entries}

    # G3.2: venue kept with en-dash date, publisher city dropped, pp. en-dash, sentence case proceedings
    assert (
        by_id["c1"].text
        == "Garcia, E. (2024) 'Adaptive smart grids' (from Universitat Politècnica de València (Spain), 19\u201322 June), Proceedings of the European Energy Conference, pp. 683\u2013690."
    )
    assert "New York:" not in by_id["c1"].text
    assert _italic_spans(by_id["c1"].runs) == ["Proceedings of the European Energy Conference"]

    # G17.3: single-quoted roman title, no [Dataset], skip duplicate archive == author
    assert (
        by_id["d1"].text
        == "National Cancer Institute (2021) 'Surveillance epidemiology and end results (SEER) data 1973-2024'. Available at: https://example.org/seer-data (Accessed: 14 May 2024)."
    )
    assert "[Dataset]" not in by_id["d1"].text
    assert by_id["d1"].text.count("National Cancer Institute") == 1
    assert _italic_spans(by_id["d1"].runs) == []
    assert _italic_spans(runs_for_saved_line(by_id["d1"].text).runs) == []

    # G23.3: Mobile app keeps Title Case, no city
    assert (
        by_id["sw1"].text
        == "TransitLab (2024) CityRail Planner (Version 4.2) [Mobile app]. TransitLab Ltd."
    )
    assert "London:" not in by_id["sw1"].text
    assert _italic_spans(by_id["sw1"].runs) == ["CityRail Planner"]

    # G33.1, G33.2, G33.3 Generative AI
    assert by_id["ai1"].text == "OpenAI (2024) ChatGPT response to Alex Student, 2 April."
    assert _italic_spans(by_id["ai1"].runs) == []
    assert _italic_spans(runs_for_saved_line(by_id["ai1"].text).runs) == []

    assert (
        by_id["ai2"].text
        == "Shutterstock AI (2023) Photo of Pond with Lotus Flower [Digital art]. Available at: https://example.org/ai-art (Accessed: 10 May 2024)."
    )
    assert _italic_spans(by_id["ai2"].runs) == ["Photo of Pond with Lotus Flower"]

    assert (
        by_id["ai3"].text
        == "Google (2024) AI-generated text with prompt 'Explain transit equity', 23 May. Available at: https://example.org/share/1 (Accessed: 24 May 2024)."
    )
    assert _italic_spans(by_id["ai3"].runs) == []
    assert _italic_spans(runs_for_saved_line(by_id["ai3"].text).runs) == []

    assert (
        by_id["web1"].text
        == "Amos, J. (2024) Climate change: 'ice bumps' reveal history of Antarctic melting. Available at: https://example.org/antarctic-ice (Accessed: 1 June 2024)."
    )

    # G24 in-text paragraph & en-dash page locators (CTR 13th p. 54: para. / paras.)
    plugin = get_style("harvard_ctr")
    plan = plugin.plan_document((conf,))
    assert (
        plugin.render_cluster(
            CitationCluster(
                "p1", "parenthetical", (CitationItem("c1", parse_locator("para. 5")),), 0
            ),
            plan,
        ).inline_text
        == "(Garcia, 2024, para. 5)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster(
                "p2", "parenthetical", (CitationItem("c1", parse_locator("paras. 4-6")),), 1
            ),
            plan,
        ).inline_text
        == "(Garcia, 2024, paras. 4\u20136)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster(
                "p3", "parenthetical", (CitationItem("c1", parse_locator("pp. 12-15")),), 2
            ),
            plan,
        ).inline_text
        == "(Garcia, 2024, pp. 12\u201315)"
    )


# ---------------------------------------------------------------------------
# 4. Strict 13th-only check() lints & positive controls
# ---------------------------------------------------------------------------


def test_ctr13_strict_check_lints_catch_12th_legacy_and_allow_valid_13th() -> None:
    # Bare doi: -> ref-bare-doi-in-harvard
    rep_doi = check(
        TextDraftInput(
            body="Research shows gains (Smith, 2023).",
            references="Smith, A. (2023) 'Urban rail', Transport Policy, 12(1), pp. 10\u201320. Available at: doi:10.1000/legacy.",
        ),
        style_id="harvard_ctr",
    )
    assert rep_doi.verdict == "needs_input"
    assert "ref-bare-doi-in-harvard" in {i.code for i in rep_doi.issues}

    # Place of publication -> ref-publisher-city-in-harvard
    rep_city = check(
        TextDraftInput(
            body="Research shows gains (Smith, 2023).",
            references="Smith, A. (2023) Urban policy. London: Bloomsbury.",
        ),
        style_id="harvard_ctr",
    )
    assert rep_city.verdict == "needs_input"
    assert "ref-publisher-city-in-harvard" in {i.code for i in rep_city.issues}

    # Trailing period on https://doi.org/... and bare URL -> ref-url-trailing-period-harvard
    for ref_line in (
        "Smith, A. (2023) 'Urban rail', Transport Policy, 12(1), pp. 10\u201320. Available at: https://doi.org/10.1000/x.",
        "Smith, A. (2023) 'Urban rail', Transport Policy, 12(1), pp. 10\u201320. Available at: https://example.org/x.",
    ):
        rep_dot = check(
            TextDraftInput(body="Research shows gains (Smith, 2023).", references=ref_line),
            style_id="harvard_ctr",
        )
        assert rep_dot.verdict == "needs_input"
        assert "ref-url-trailing-period-harvard" in {i.code for i in rep_dot.issues}

    # ', article number 1157' -> ref-article-number-phrase-harvard
    rep_art = check(
        TextDraftInput(
            body="Research shows gains (Smith, 2023).",
            references="Smith, A. (2023) 'Urban rail', Environmental Research Letters, 19(2), article number 1157.",
        ),
        style_id="harvard_ctr",
    )
    assert rep_art.verdict == "needs_input"
    assert "ref-article-number-phrase-harvard" in {i.code for i in rep_art.issues}

    # ASCII hyphen page ranges in references and in-text
    rep_hyph = check(
        TextDraftInput(
            body="Research shows gains (Smith, 2023, pp. 10-12).",
            references="Smith, A. (2023) 'Urban rail', Transport Policy, 12(1), pp. 10-20.",
        ),
        style_id="harvard_ctr",
    )
    assert rep_hyph.verdict == "needs_input"
    codes_hyph = {i.code for i in rep_hyph.issues}
    assert "ref-hyphen-page-range-harvard" in codes_hyph
    assert "intext-hyphen-page-range-harvard" in codes_hyph

    # Positive controls: colons in subtitles/URLs/Accessed + both all-named & et al. references
    valid_draft = TextDraftInput(
        body=(
            "Books with subtitles agree (Brown, 2023). "
            "Webpages with accessed date period agree (Office for Rail, 2024). "
            "Four-author works match (Alpha et al., 2022; Beta et al., 2021)."
        ),
        references=(
            "Alpha, A., Beta, B., Gamma, C. and Delta, D. (2022) Collaborative urban design. MIT Press.\n"
            "Beta, B. et al. (2021) Joint study. Routledge.\n"
            "Brown, C. (2023) Urban transit: lessons from Europe. Policy Press.\n"
            "Office for Rail (2024) Annual report. Available at: https://example.org/rail (Accessed: 12 May 2024)."
        ),
    )
    rep_valid = check(valid_draft, style_id="harvard_ctr")
    assert rep_valid.verdict == "ready", rep_valid.issues
    assert rep_valid.issues == ()


# ---------------------------------------------------------------------------
# 5. Full 17-SourceType generate() -> check() round-trip (text & .docx)
# ---------------------------------------------------------------------------


def _all_17_ctr_cards() -> tuple[SourceCard, ...]:
    return (
        SourceCard(
            source_id="t01",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Adams", given="Alice"),),
            published_date=PartialDate(year=2024),
            title="Urban canopy study",
            container_title="Urban Studies",
            volume="61",
            issue="2",
            pages="100-115",
            doi="10.1000/t01",
        ),
        SourceCard(
            source_id="t02",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Baker", given="Ben"),),
            published_date=PartialDate(year=2023),
            title="Transport economics",
            publisher="Bloomsbury",
        ),
        SourceCard(
            source_id="t03",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Clark", given="Claire"),),
            editors=(Contributor(family="Davis", given="Dan"),),
            published_date=PartialDate(year=2022),
            title="Rail finance",
            container_title="Handbook of Transport",
            publisher="Routledge",
            pages="12-28",
        ),
        SourceCard(
            source_id="t04",
            source_type=SourceType.REPORT,
            authors=(Contributor(literal="Environment Agency", is_organisation=True),),
            published_date=PartialDate(year=2024),
            title="Flood resilience review",
            report_number="EA-2024",
            publisher="Environment Agency",
        ),
        SourceCard(
            source_id="t05",
            source_type=SourceType.THESIS,
            authors=(Contributor(family="Evans", given="Emma"),),
            published_date=PartialDate(year=2023),
            title="Bus rapid transit adoption",
            genre="PhD thesis",
            publisher="University of Leeds",
        ),
        SourceCard(
            source_id="t06",
            source_type=SourceType.WEBPAGE,
            authors=(Contributor(literal="City Council", is_organisation=True),),
            published_date=PartialDate(year=2024),
            title="Clean air zone guidance",
            url="https://example.org/caz",
            accessed_date=PartialDate(year=2024, month=6, day=1),
        ),
        SourceCard(
            source_id="t07",
            source_type=SourceType.NEWS_ARTICLE,
            authors=(Contributor(family="Foster", given="Fiona"),),
            published_date=PartialDate(year=2024, month=3, day=14),
            title="Rail fares frozen",
            container_title="The Guardian",
            url="https://example.org/news/rail",
            accessed_date=PartialDate(year=2024, month=3, day=15),
        ),
        SourceCard(
            source_id="t08",
            source_type=SourceType.PREPRINT,
            authors=(Contributor(family="Green", given="George"),),
            published_date=PartialDate(year=2025),
            title="Spatial transit routing",
            container_title="arXiv",
            url="https://example.org/preprint/1",
            accessed_date=PartialDate(year=2025, month=1, day=5),
        ),
        SourceCard(
            source_id="t09",
            source_type=SourceType.OTHER,
            authors=(Contributor(family="Harris", given="Helen"),),
            published_date=PartialDate(year=2021),
            title="Archive field notes",
            publisher="National Archive",
        ),
        SourceCard(
            source_id="t10",
            source_type=SourceType.CONFERENCE_PAPER,
            authors=(Contributor(family="Irwin", given="Ian"),),
            published_date=PartialDate(year=2024),
            title="Signal timing optimisation",
            container_title="Proceedings of the rail symposium",
            conference_location="Manchester",
            conference_date=PartialDate(year=2024, month=7, day=10, end_day=12),
            publisher="IEEE",
            pages="40-48",
        ),
        SourceCard(
            source_id="t11",
            source_type=SourceType.DATASET,
            authors=(Contributor(literal="UK Data Archive", is_organisation=True),),
            published_date=PartialDate(year=2023),
            title="National commuter survey",
            url="https://example.org/dataset/1",
            accessed_date=PartialDate(year=2024, month=4, day=1),
        ),
        SourceCard(
            source_id="t12",
            source_type=SourceType.SOFTWARE,
            authors=(Contributor(literal="TransitTools", is_organisation=True),),
            published_date=PartialDate(year=2024),
            title="RouteSim",
            version="2.0",
            url="https://example.org/routesim",
            accessed_date=PartialDate(year=2024, month=5, day=2),
        ),
        SourceCard(
            source_id="t13",
            source_type=SourceType.SOCIAL_MEDIA,
            authors=(Contributor(literal="Metro Authority", is_organisation=True),),
            handle="@MetroAuth",
            published_date=PartialDate(year=2024, month=5, day=14),
            title="Line 2 service update",
            container_title="X",
            url="https://example.org/metro/status/1",
            accessed_date=PartialDate(year=2024, month=5, day=15),
        ),
        SourceCard(
            source_id="t14",
            source_type=SourceType.LEGISLATION,
            published_date=PartialDate(year=2008),
            title="Climate Change Act 2008",
            legal_citation="c. 27",
        ),
        SourceCard(
            source_id="t15",
            source_type=SourceType.CASE_LAW,
            published_date=PartialDate(year=2021),
            title="R v Secretary of State for Transport",
            legal_citation="[2021] UKSC 10",
        ),
        SourceCard(
            source_id="t16",
            source_type=SourceType.STANDARD,
            authors=(Contributor(literal="British Standards Institution", is_organisation=True),),
            published_date=PartialDate(year=2020),
            title="Basis of structural design",
            report_number="BS EN 1990:2020",
            publisher="BSI",
        ),
        SourceCard(
            source_id="t17",
            source_type=SourceType.AUDIOVISUAL,
            other_contributors=(Contributor(family="Khan", given="Zara", role="director"),),
            published_date=PartialDate(year=2022),
            title="Moving Cities",
            genre="Film",
            publisher="Metro Films",
        ),
    )


def test_ctr13_all_17_source_types_generate_to_check_ready_text_and_docx(tmp_path: Path) -> None:
    cards = _all_17_ctr_cards()
    assert {c.source_type for c in cards} == set(SourceType)

    res = generate(cards, style_id="harvard_ctr")
    assert len(res.entries) == 17
    assert res.before_you_submit == (
        "t09: Formatted using a closest-match CTR 13th fallback because source_type "
        "is 'other' with no explicit ctr_section; verify against Cite Them Right (13th ed.).",
    )
    assert all(c.missing_fields == () for c in res.citations)
    plan = get_style("harvard_ctr").plan_document(cards)
    assert plan.extra["lean_verdict"] == "ready"
    assert [(d.code, d.severity, d.source_id) for d in plan.extra["lean_diagnostics"]] == [
        ("GENERIC_FALLBACK_USED", "warning", "t09")
    ]

    cite_by_id = {c.source_id: c for c in res.citations}
    # Preserve res.entries alphabetical sort order when building check() input
    ordered_cites = " ".join(cite_by_id[e.source_id].parenthetical for e in res.entries)
    body = f"All seventeen evidence sources support the review {ordered_cites}."
    refs_text = "\n".join(e.text for e in res.entries)

    rep_text = check(TextDraftInput(body=body, references=refs_text), style_id="harvard_ctr")
    assert rep_text.verdict == "ready", rep_text.issues
    assert rep_text.issues == ()

    doc = Document()
    doc.add_paragraph(body)
    doc.add_heading("References", level=1)
    for entry in res.entries:
        p = doc.add_paragraph()
        for run in entry.runs:
            r = p.add_run(run.text)
            r.italic = run.italic
    docx_path = tmp_path / "ctr13-all-17.docx"
    doc.save(str(docx_path))

    rep_docx = check(docx_path, style_id="harvard_ctr")
    assert rep_docx.verdict == "ready", rep_docx.issues
    assert rep_docx.issues == ()
