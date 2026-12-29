"""Focused regression tests for PR 2 extended source-type audit hardening."""

from __future__ import annotations

from typing import Any

from camp_cite import (
    CitationCluster,
    CitationItem,
    Contributor,
    Locator,
    PartialDate,
    SourceCard,
    SourceType,
    generate,
    get_style,
    mapping_to_source_card,
    normalize_handle,
    parse_locator,
)
from camp_cite.coerce import MAX_PROVENANCE_KEYS, parse_partial_date
from camp_cite.pages import format_locator


def _italic_spans(runs: tuple[Any, ...]) -> list[str]:
    return [r.text for r in runs if r.italic]


# ---------------------------------------------------------------------------
# A. APA 7th Extended Types (Items 1-13) + coerce.py / pages.py
# ---------------------------------------------------------------------------


def test_apa_software_ai_chat_classifier_does_not_misclassify_regular_or_general_ai() -> None:
    r_pkg = SourceCard(
        source_id="rpkg",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(family="Wickham", given="Hadley"),),
        published_date=PartialDate(year=2024, month=6, day=1),
        title="ggplot2",
        version="3.5.1",
        container_title="CRAN",
        url="https://example.org/cran/ggplot2",
    )
    hf_llm = SourceCard(
        source_id="hf1",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(literal="Meta AI", is_organisation=True),),
        published_date=PartialDate(year=2024, month=7, day=23),
        title="Llama 3.1",
        version="8B-Instruct",
        genre="Large language model",
        container_title="Hugging Face",
        url="https://example.org/meta/llama",
    )
    ai_chat_raw = SourceCard(
        source_id="chat1",
        source_type=SourceType.SOFTWARE,
        raw_source_type="ai_chat",
        authors=(Contributor(literal="OpenAI", is_organisation=True),),
        published_date=PartialDate(year=2025, month=2, day=10),
        title="Drafting survey items",
        container_title="GPT-4o",
        url="https://example.org/share/123",
    )
    res = generate((r_pkg, hf_llm, ai_chat_raw), style_id="apa7")
    by_id = {e.source_id: e for e in res.entries}
    assert "[Computer software]" in by_id["rpkg"].text
    assert "(2024)." in by_id["rpkg"].text
    assert "CRAN." in by_id["rpkg"].text
    assert "[Generative AI chat]" not in by_id["rpkg"].text

    assert "[Large language model]" in by_id["hf1"].text
    assert "(2024)." in by_id["hf1"].text
    assert "(8B-Instruct)" in by_id["hf1"].text
    assert "Version 8B-Instruct" not in by_id["hf1"].text
    assert "[Generative AI chat]" not in by_id["hf1"].text

    assert "[Generative AI chat]" in by_id["chat1"].text
    assert "(2025, February 10)." in by_id["chat1"].text
    assert "GPT-4o." in by_id["chat1"].text


def test_apa_audiovisual_series_sentence_case_mixed_roles_dedup_and_editors_fallback() -> None:
    simpsons_ep = SourceCard(
        source_id="av_mix",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(
            Contributor(family="Oakley", given="Bill", role="writer"),
            Contributor(family="Weinstein", given="Josh", role="writer"),
            Contributor(family="Lynch", given="Jeffrey", role="director"),
            Contributor(family="Mirkin", given="David", role="executive-producer"),
        ),
        published_date=PartialDate(year=1995, month=5, day=21),
        title="Who shot Mr. Burns? (Part One)",
        part_label="Season 6, Episode 25",
        genre="TV series episode",
        container_title="The Wire",
        publisher="Fox",
    )
    same_person_roles = SourceCard(
        source_id="av_same",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(
            Contributor(family="Barris", given="Kenya", role="writer"),
            Contributor(family="Barris", given="Kenya", role="director"),
            Contributor(family="Barris", given="Kenya", role="executive_producer"),
            Contributor(family="Groff", given="Jonathan", role="executive producer"),
        ),
        published_date=PartialDate(year=2017, month=1, day=11),
        title="Lemons",
        part_label="Season 3, Episode 12",
        genre="TV series episode",
        container_title="Black-ish",
        publisher="ABC Studios",
    )
    ep_mixed_spacing = SourceCard(
        source_id="av_ep_only",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(
            Contributor(family="Simon", given="David", role="executive-producer"),
            Contributor(family="Colesberry", given="Robert F.", role="executive producer"),
        ),
        published_date=PartialDate(year=2002, end_year=2008),
        title="The wire",
        genre="TV series",
        container_title="HBO",
    )
    editors_only = SourceCard(
        source_id="av_ed",
        source_type=SourceType.AUDIOVISUAL,
        editors=(Contributor(family="Curator", given="Elena", role="editor"),),
        published_date=PartialDate(year=2021),
        title="Archival cinema anthology",
        genre="Film",
        publisher="British Film Institute",
    )

    res = generate(
        (simpsons_ep, same_person_roles, ep_mixed_spacing, editors_only), style_id="apa7"
    )
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}

    # Mixed roles: single '&' before final contributor, hyphenated executive-producer in 'In ...'
    assert by_id["av_mix"].text.startswith(
        "Oakley, B. (Writer), Weinstein, J. (Writer), & Lynch, J. (Director). (1995, May 21)."
    )
    assert by_id["av_mix"].text.count("&") == 1
    assert "In D. Mirkin (Executive Producer), The wire." in by_id["av_mix"].text
    assert _italic_spans(by_id["av_mix"].runs) == ["The wire"]

    # Same person across writer + director: deduplicated in-text & merged in bib
    assert cites["av_same"].parenthetical == "(Barris, 2017)"
    assert by_id["av_same"].text.startswith("Barris, K. (Writer & Director). (2017, January 11).")
    assert "In K. Barris & J. Groff (Executive Producers), Black-ish." in by_id["av_same"].text

    # Mixed executive-producer + executive producer pluralize cleanly; HBO is platform not series
    assert by_id["av_ep_only"].text.startswith(
        "Simon, D., & Colesberry, R. F. (Executive Producers). (2002\u20132008)."
    )
    assert "In HBO" not in by_id["av_ep_only"].text
    assert _italic_spans(by_id["av_ep_only"].runs) == ["The wire"]

    # Editors-only audiovisual matches between in-text and bibliography
    assert cites["av_ed"].parenthetical == "(Curator, 2021)"
    assert by_id["av_ed"].text.startswith("Curator, E. (Ed.). (2021).")

    # Mixed-role AV truncation respects style max_reference_authors (21+ -> 19 + ', ... ' + last)
    many_mixed = tuple(
        Contributor(family=f"Creator{i:02d}", given="Alex", role="writer" if i < 15 else "director")
        for i in range(1, 23)
    )
    av_22 = SourceCard(
        source_id="av_22",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=many_mixed,
        published_date=PartialDate(year=2024, month=1, day=1),
        title="Collaborative episode",
        part_label="Season 1, Episode 1",
        genre="TV series episode",
        container_title="Anthology series",
    )
    res_22 = generate((av_22,), style_id="apa7")
    txt_22 = res_22.entries[0].text
    assert ", ... Creator22, A. (Director)." in txt_22
    assert "Creator20" not in txt_22
    assert "&" not in txt_22.split("(2024")[0]


def test_apa_audiovisual_handles_screen_names_anonymous_video_and_platforms() -> None:
    assert normalize_handle("Grammar Girl") == "Grammar Girl"
    assert normalize_handle("[Grammar Girl]") == "Grammar Girl"
    assert normalize_handle("@veritasium") == "@veritasium"

    screen_name_av = SourceCard(
        source_id="av_sn",
        source_type=SourceType.AUDIOVISUAL,
        authors=(Contributor(family="Fogarty", given="Mignon"),),
        handle="Grammar Girl",
        published_date=PartialDate(year=2023, month=4, day=12),
        title="Semicolon rules explained",
        genre="Video",
        container_title="YouTube",
        url="https://example.org/watch?v=semi",
    )
    handle_only_av = SourceCard(
        source_id="av_ho",
        source_type=SourceType.AUDIOVISUAL,
        handle="@veritasium",
        published_date=PartialDate(year=2023, month=5, day=1),
        title="Why no one has measured the speed of light",
        genre="Video",
        container_title="YouTube",
        url="https://example.org/watch?v=light",
    )
    anon_video = SourceCard(
        source_id="av_anon",
        source_type=SourceType.AUDIOVISUAL,
        published_date=PartialDate(year=2019, month=8, day=20),
        title="How solar panels work",
        genre="Video",
        container_title="YouTube",
        url="https://example.org/watch?v=solar",
    )
    spotify_podcast = SourceCard(
        source_id="av_pod",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Glass", given="Ira", role="host"),),
        published_date=parse_partial_date("2015-present", ""),
        title="This American life",
        genre="Audio podcast",
        container_title="Spotify",
        url="https://example.org/spotify/tal",
    )
    ted_talk = SourceCard(
        source_id="av_ted",
        source_type=SourceType.AUDIOVISUAL,
        authors=(Contributor(family="Adichie", given="Chimamanda Ngozi"),),
        published_date=PartialDate(year=2009, month=7, day=1),
        title="The danger of a single story",
        genre="TED Talk",
        container_title="TED Conferences",
        url="https://example.org/ted/single-story",
    )

    res = generate(
        (screen_name_av, handle_only_av, anon_video, spotify_podcast, ted_talk), style_id="apa7"
    )
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}

    assert by_id["av_sn"].text.startswith("Fogarty, M. [Grammar Girl]. (2023, April 12).")
    assert cites["av_sn"].parenthetical == "(Fogarty, 2023)"
    assert by_id["av_ho"].text.startswith("@veritasium. (2023, May 1).")
    assert cites["av_ho"].parenthetical == "(@veritasium, 2023)"

    # Anonymous online video italicizes in-text title matching bibliography
    assert _italic_spans(by_id["av_anon"].runs) == ["How solar panels work"]
    assert _italic_spans(cites["av_anon"].parenthetical_runs) == ["How Solar Panels Work"]
    assert '"' not in cites["av_anon"].parenthetical

    # Standalone podcast on Spotify & TED Talk on TED Conferences are NOT episodes ("In Spotify.")
    assert "In Spotify" not in by_id["av_pod"].text
    assert "(2015\u2013present)." in by_id["av_pod"].text
    assert cites["av_pod"].parenthetical == "(Glass, 2015\u2013present)"
    assert "In TED Conferences" not in by_id["av_ted"].text
    assert _italic_spans(by_id["av_ted"].runs) == ["The danger of a single story"]


def test_apa_legal_year_suffix_sort_court_and_short_title_fixes() -> None:
    case_a = SourceCard(
        source_id="c1",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2019] UKSC 41",
    )
    case_b = SourceCard(
        source_id="c2",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2019] UKSC 42",
    )
    case_2021 = SourceCard(
        source_id="c3",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2021] UKSC 5",
    )
    us_dist_case = SourceCard(
        source_id="c4",
        source_type=SourceType.CASE_LAW,
        title="Acme Corp. v. Widget Inc.",
        legal_citation="2020 U.S. Dist. LEXIS 12345",
        court="S.D.N.Y.",
        published_date=PartialDate(year=2020),
    )
    us_page_2007_case = SourceCard(
        source_id="c5",
        source_type=SourceType.CASE_LAW,
        title="Doe v. Roe",
        legal_citation="500 F.3d 2007",
        court="9th Cir.",
        published_date=PartialDate(year=2007),
    )
    pub_law = SourceCard(
        source_id="l1",
        source_type=SourceType.LEGISLATION,
        title="Affordable Care Act of 2010",
        short_title="Affordable Care Act",
        legal_citation="Pub. L. 111-148",
    )
    law_dup_a = SourceCard(
        source_id="l2a",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
    )
    law_dup_b = SourceCard(
        source_id="l2b",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 16",
        published_date=PartialDate(year=2010),
    )

    res = generate(
        (case_2021, case_b, case_a, us_dist_case, us_page_2007_case, pub_law, law_dup_a, law_dup_b),
        style_id="apa7",
    )
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}
    order = [e.source_id for e in res.entries]

    # [2021] UKSC 5 sorts AFTER 2019 (not as n.d. before 2019)
    assert order.index("c1") < order.index("c3")
    assert order.index("c2") < order.index("c3")

    # Year suffixes preserved in BOTH in-text and bibliography even when year is embedded
    assert "2019a" in cites["c1"].parenthetical and "(2019a)" in by_id["c1"].text
    assert "2019b" in cites["c2"].parenthetical and "(2019b)" in by_id["c2"].text
    assert "2010a" in cites["l2a"].parenthetical and "(2010a)" in by_id["l2a"].text
    assert "2010b" in cites["l2b"].parenthetical and "(2010b)" in by_id["l2b"].text

    # U.S. Dist. does NOT suppress court S.D.N.Y.; reporter page 2007 does NOT suppress (9th Cir. 2007)
    assert "(S.D.N.Y.)" in by_id["c4"].text
    assert "(9th Cir. 2007)" in by_id["c5"].text

    # US Public Law extracts year from full title when short_title has no year and keeps trailing (2010)
    assert cites["l1"].parenthetical == "(Affordable Care Act, 2010)"
    assert by_id["l1"].text.endswith("(2010).")


def test_apa_conference_cross_year_alignment_and_article_number() -> None:
    pub_conf_no_pubdate = SourceCard(
        source_id="cp_pub",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Lee", given="Jae"),),
        editors=(Contributor(family="Kim", given="Min", role="editor"),),
        title="Fast neural indexing",
        container_title="Proceedings of the ACM SIGMOD Conference",
        conference_date=PartialDate(year=2024, month=6, day=10),
        article_number="42",
        publisher="ACM",
    )
    unpub_cross_year = SourceCard(
        source_id="cp_cross",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Patel", given="Asha"),),
        published_date=PartialDate(year=2024),
        conference_date=PartialDate(
            year=2024, month=12, day=30, end_year=2025, end_month=1, end_day=2
        ),
        title="Winter solstice astronomy",
        conference_name="Global Physics Forum",
        conference_location="Zurich, Switzerland",
    )
    res = generate((pub_conf_no_pubdate, unpub_cross_year), style_id="apa7")
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}

    # Published conference uses conference_date consistently in both in-text and bib + renders Article 42
    assert cites["cp_pub"].parenthetical == "(Lee, 2024)"
    assert "(2024)." in by_id["cp_pub"].text
    assert "(Article 42)" in by_id["cp_pub"].text

    # Cross-year multi-day conference keeps end year/month/day & agrees with in-text
    assert "(2024, December 30\u20132025, January 2)." in by_id["cp_cross"].text
    assert cites["cp_cross"].parenthetical == "(Patel, 2024\u20132025)"


def test_apa_social_media_expanded_emojis_and_20_word_truncation() -> None:
    words_25 = " ".join(f"Word{i}" for i in range(1, 26))
    post = SourceCard(
        source_id="sm_long",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(literal="Science Lab", is_organisation=True),),
        handle="@scilab",
        published_date=PartialDate(year=2025, month=1, day=15),
        title=f"Flag \U0001f1ec\U0001f1e7 star \u2b50 keycap 1\ufe0f\u20e3 {words_25}",
        container_title="X",
        url="https://example.org/scilab/1",
    )
    res = generate((post,), style_id="apa7")
    entry = res.entries[0]
    italic_joined = "".join(_italic_spans(entry.runs))
    # Regional indicator flag, star U+2B50, and keycap 1️⃣ stay upright (not italic)
    assert "\U0001f1ec\U0001f1e7" not in italic_joined
    assert "\u2b50" not in italic_joined
    assert "1\ufe0f\u20e3" not in italic_joined
    assert "\U0001f1ec\U0001f1e7" in entry.text
    assert "\u2b50" in entry.text
    assert "1\ufe0f\u20e3" in entry.text
    # Truncated to first 20 whitespace-delimited words (6 tokens before Word1 + Word1..Word14 = 20)
    assert "Word14" in entry.text
    assert "Word15" not in entry.text
    assert "..." not in entry.text


def test_apa_t2_polish_fixes_and_locators() -> None:
    # 1. No-space statute locators, double-prefix guard, timestamp en-dash
    apa = get_style("apa7")
    loc_card = SourceCard(
        source_id="loc_src",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
    )
    loc_sec = parse_locator("§12101")
    assert loc_sec is not None and loc_sec.kind == "statute_section"

    loc_s12 = parse_locator("s.12")
    assert loc_s12 is not None and loc_s12.kind == "statute_section"

    loc_manual = Locator("statute_section", "s. 5", raw="")
    assert format_locator(loc_manual) == "s. 5"

    loc_ts = Locator("timestamp", "2:15-3:40", raw="2:15-3:40")
    loc_clusters = (
        CitationCluster("ls1", "parenthetical", (CitationItem("loc_src", loc_sec),)),
        CitationCluster("ls2", "parenthetical", (CitationItem("loc_src", loc_s12),)),
        CitationCluster("ls3", "parenthetical", (CitationItem("loc_src", loc_manual),)),
        CitationCluster("ls4", "parenthetical", (CitationItem("loc_src", loc_ts),)),
    )
    loc_plan = apa.plan_document((loc_card,), loc_clusters)
    assert (
        apa.render_cluster(loc_clusters[0], loc_plan).inline_text == "(Equality Act 2010, § 12101)"
    )
    assert apa.render_cluster(loc_clusters[1], loc_plan).inline_text == "(Equality Act 2010, s. 12)"
    assert apa.render_cluster(loc_clusters[2], loc_plan).inline_text == "(Equality Act 2010, s. 5)"
    assert (
        apa.render_cluster(loc_clusters[3], loc_plan).inline_text
        == "(Equality Act 2010, 2:15\u20133:40)"
    )

    # 2. append_stacked_brackets no leading space on untitled anonymous work
    untitled_anon = SourceCard(
        source_id="u1",
        source_type=SourceType.AUDIOVISUAL,
        published_date=PartialDate(year=2022),
        genre="Video",
        url="https://example.org/v",
    )
    # 3. parent_organisation not duplicated when both publisher & container_title are set
    parent_av = SourceCard(
        source_id="p1",
        source_type=SourceType.AUDIOVISUAL,
        authors=(
            Contributor(
                literal="Centers for Disease Control and Prevention",
                is_organisation=True,
                parent_organisation="U.S. Department of Health and Human Services",
            ),
        ),
        published_date=PartialDate(year=2023, month=3, day=1),
        title="Flu prevention guide",
        genre="Video",
        publisher="CDC Media",
        container_title="YouTube",
        url="https://example.org/cdc",
    )
    # 4. format_version_apa lowercase v stripped, uppercase V1 preserved
    sw_semver = SourceCard(
        source_id="swv",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(family="Dev", given="Sam"),),
        published_date=PartialDate(year=2024),
        title="CiteTool",
        version="v2.1.0",
    )
    # 5. original_date on restored film (not on legal)
    restored_film = SourceCard(
        source_id="rf1",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Lang", given="Fritz", role="director"),),
        published_date=PartialDate(year=2020),
        original_date=PartialDate(year=1927),
        title="Metropolis",
        genre="Film",
        publisher="Kino Lorber",
    )
    legal_with_orig = SourceCard(
        source_id="lo1",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
        original_date=PartialDate(year=1975),
    )
    # 6. standard with edition & version
    std_ed = SourceCard(
        source_id="std1",
        source_type=SourceType.STANDARD,
        authors=(Contributor(literal="ISO", is_organisation=True),),
        published_date=PartialDate(year=2015),
        title="Quality management systems",
        part_label="ISO 9001:2015",
        edition="5th",
    )
    # 7. raw_source_type default brackets when genre/descriptors empty
    raw_mobile = SourceCard(
        source_id="rm1",
        source_type=SourceType.SOFTWARE,
        raw_source_type="mobile_app",
        authors=(Contributor(literal="Epocrates", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="Epocrates",
    )
    raw_llm = SourceCard(
        source_id="rm2",
        source_type=SourceType.SOFTWARE,
        raw_source_type="llm",
        authors=(Contributor(literal="Anthropic", is_organisation=True),),
        published_date=PartialDate(year=2025),
        title="Claude",
    )
    raw_webinar = SourceCard(
        source_id="rm3",
        source_type=SourceType.AUDIOVISUAL,
        raw_source_type="webinar",
        authors=(Contributor(family="Ng", given="Andrew"),),
        published_date=PartialDate(year=2024),
        title="Agentic workflows",
    )
    raw_poster = SourceCard(
        source_id="rm4",
        source_type=SourceType.CONFERENCE_PAPER,
        raw_source_type="poster",
        authors=(Contributor(family="Ng", given="Andrew"),),
        conference_date=PartialDate(year=2024, month=5, day=10),
        title="Visualizing transformers",
        conference_name="ICML",
    )

    res = generate(
        (
            untitled_anon,
            parent_av,
            sw_semver,
            restored_film,
            legal_with_orig,
            std_ed,
            raw_mobile,
            raw_llm,
            raw_webinar,
            raw_poster,
        ),
        style_id="apa7",
    )
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}

    assert not by_id["u1"].text.startswith(" ")
    assert by_id["u1"].text.startswith("[Video].")
    assert by_id["p1"].text.count("U.S. Department of Health and Human Services") == 1
    assert "(Version 2.1.0)" in by_id["swv"].text
    assert "(Original work published 1927)" in by_id["rf1"].text
    assert cites["rf1"].parenthetical == "(Lang, 1927/2020)"
    assert "Original work published" not in by_id["lo1"].text
    assert "(ISO 9001:2015, 5th ed.)" in by_id["std1"].text
    assert "[Mobile app]" in by_id["rm1"].text
    assert "[Large language model]" in by_id["rm2"].text
    assert "[Webinar]" in by_id["rm3"].text
    assert "[Poster presentation]" in by_id["rm4"].text


def test_coerce_field_provenance_bounded_and_sanitized() -> None:
    huge_prov = {f"field_{i}\x00\u202e": f"user_supplied\x07_{i}" for i in range(80)}
    card = mapping_to_source_card(
        {
            "source_id": "S_prov",
            "title": "Test",
            "field_provenance": huge_prov,
        }
    )
    assert len(card.field_provenance) <= MAX_PROVENANCE_KEYS
    for k, v in card.field_provenance.items():
        for bad in ("\x00", "\u202e", "\x07"):
            assert bad not in k
            assert bad not in str(v)


# ---------------------------------------------------------------------------
# B. Harvard CTR Extended Types & _runs.py (Items 12-CTR, 13-CTR, 14-17, 21, 22b-d)
# ---------------------------------------------------------------------------


def test_ctr_cluster_chronological_sort_and_yearless_case_disambiguation() -> None:
    uk_act = SourceCard(
        source_id="act2010",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
    )
    book_2019 = SourceCard(
        source_id="b2019",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Jane"),),
        published_date=PartialDate(year=2019),
        title="Legal theory",
        publisher_place="London",
        publisher="OUP",
    )
    case_a = SourceCard(
        source_id="case_a",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2019] UKSC 41",
    )
    case_b = SourceCard(
        source_id="case_b",
        source_type=SourceType.CASE_LAW,
        title="R (Miller) v Prime Minister",
        legal_citation="[2019] UKSC 42",
    )
    ctr = get_style("harvard_ctr")
    plan = ctr.plan_document((book_2019, uk_act, case_a, case_b))
    cluster = CitationCluster(
        occurrence_id="c1",
        form="parenthetical",
        items=(CitationItem("b2019"), CitationItem("act2010")),
        position_index=0,
    )
    rendered = ctr.render_cluster(cluster, plan)
    # Equality Act 2010 must sort chronologically BEFORE Smith, 2019!
    assert rendered.inline_text == "(Equality Act 2010; Smith, 2019)"

    # Yearless case_law neutral citations disambiguate with 2019a / 2019b (never "no date a")
    res = generate((case_a, case_b), style_id="harvard_ctr")
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}
    assert cites["case_a"].parenthetical == "('R (Miller) v Prime Minister', 2019a)"
    assert cites["case_b"].parenthetical == "('R (Miller) v Prime Minister', 2019b)"
    assert "(2019a)" in by_id["case_a"].text
    assert "(2019b)" in by_id["case_b"].text


def test_ctr_dirty_genre_broadcast_tv_episode_and_films_proceedings_dedup() -> None:
    dirty_film = SourceCard(
        source_id="f1",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Kore-eda", given="Hirokazu", role="director"),),
        published_date=PartialDate(year=2018),
        title="Manbiki Kazoku",
        translated_title="Shoplifters",
        genre="  [Film]\u202e ",
        publisher="Gaga",
    )
    tv_broadcast = SourceCard(
        source_id="tv_b",
        source_type=SourceType.AUDIOVISUAL,
        published_date=PartialDate(year=2023),
        title="Horizon",
        genre="[Broadcast]",
        publisher="BBC",
    )
    tv_ep_part_only = SourceCard(
        source_id="tv_ep",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Walley-Beckett", given="Moira", role="writer"),),
        published_date=PartialDate(year=2013),
        title="Ozymandias",
        container_title="Breaking Bad",
        part_label="Season 5, Episode 14",
        publisher="AMC",
    )
    conf_dup = SourceCard(
        source_id="cp_dup",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Chen", given="Mei"),),
        published_date=PartialDate(year=2024),
        title="Grid balancing",
        container_title="Proceedings of the Annual Energy Symposium",
        conference_name="Annual Energy Symposium",
        conference_location="Leeds",
        conference_date=PartialDate(raw="12\u201314 June 2024"),
        publisher="IEEE",
    )
    res = generate((dirty_film, tv_broadcast, tv_ep_part_only, conf_dup), style_id="harvard_ctr")
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}

    assert (
        by_id["f1"].text == "Manbiki kazoku (2018) Directed by H. Kore-eda. [Feature film]. Gaga."
    )
    assert _italic_spans(by_id["f1"].runs) == ["Manbiki kazoku"]
    assert cites["f1"].parenthetical == "(Manbiki kazoku, 2018)"

    assert by_id["tv_b"].text == "Horizon (2023) BBC."
    assert cites["tv_b"].parenthetical == "(Horizon, 2023)"

    # TV episode with part_label aligns in-text and bib, quoting episode title in-text
    assert by_id["tv_ep"].text.startswith("'Ozymandias' (2013) Breaking Bad, Season 5, Episode 14.")
    assert cites["tv_ep"].parenthetical == "('Ozymandias', 2013)"
    assert _italic_spans(cites["tv_ep"].parenthetical_runs) == []

    # Published proceedings omits redundant conference_name, uses sentence case and en-dash in day_month
    assert by_id["cp_dup"].text.casefold().count("annual energy symposium") == 1
    assert "12\u201314 June" in by_id["cp_dup"].text
    assert "\u2013" in by_id["cp_dup"].text


def test_ctr_hygiene_versions_ep_promotion_empty_case_title_quotes_and_ai_aliases() -> None:
    sw_v = SourceCard(
        source_id="swv",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(family="Dev", given="Sam"),),
        published_date=PartialDate(year=2024),
        title="CiteTool",
        version="v2.1",
    )
    ep_only_pod = SourceCard(
        source_id="ep_pod",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Glass", given="Ira", role="executive-producer"),),
        published_date=parse_partial_date("2015-present", ""),
        title="This American Life",
        genre="Podcast",
        url="https://example.org/tal",
        accessed_date=PartialDate(raw="1 March 2025"),
    )
    empty_title_case = SourceCard(
        source_id="c_empty",
        source_type=SourceType.CASE_LAW,
        title="",
        legal_citation="[2020] UKSC 1",
    )
    quoted_sm = SourceCard(
        source_id="sm_q",
        source_type=SourceType.SOCIAL_MEDIA,
        handle="@lab",
        published_date=PartialDate(year=2024, month=5, day=14),
        title="'New results are live'",
        container_title="X",
        url="https://example.org/lab/1",
        accessed_date=PartialDate(raw="15 May 2024"),
    )
    raw_mobile_ctr = SourceCard(
        source_id="rm_ctr",
        source_type=SourceType.SOFTWARE,
        raw_source_type="mobile_app",
        authors=(Contributor(literal="Epocrates", is_organisation=True),),
        published_date=PartialDate(year=2024),
        title="Epocrates",
    )
    raw_llm_ctr = SourceCard(
        source_id="rllm_ctr",
        source_type=SourceType.SOFTWARE,
        raw_source_type="llm",
        authors=(Contributor(literal="Anthropic", is_organisation=True),),
        published_date=PartialDate(year=2025),
        title="Claude",
    )
    raw_poster_ctr = SourceCard(
        source_id="rpost_ctr",
        source_type=SourceType.CONFERENCE_PAPER,
        raw_source_type="poster",
        authors=(Contributor(family="Ng", given="Andrew"),),
        conference_date=PartialDate(year=2024, month=5, day=10),
        title="Visualizing transformers",
        conference_name="ICML",
    )

    res = generate(
        (
            sw_v,
            ep_only_pod,
            empty_title_case,
            quoted_sm,
            raw_mobile_ctr,
            raw_llm_ctr,
            raw_poster_ctr,
        ),
        style_id="harvard_ctr",
    )
    by_id = {e.source_id: e for e in res.entries}
    cites = {c.source_id: c for c in res.citations}

    assert "(Version 2.1)" in by_id["swv"].text
    assert cites["ep_pod"].parenthetical == "(Glass, 2015)"
    assert by_id["ep_pod"].text.startswith("Glass, I. (2015)")
    assert not by_id["c_empty"].runs[0].text.startswith(" ")
    assert "''New results" not in by_id["sm_q"].text
    assert "'New results are live'" in by_id["sm_q"].text
    assert "[Mobile app]" in by_id["rm_ctr"].text
    assert by_id["rllm_ctr"].text == "Anthropic (2025) Claude."
    assert "[Poster presentation]" in by_id["rpost_ctr"].text

    for idx, alias in enumerate(
        ("generative ai chat", "generative ai", "ai chat", "llm", "large language model")
    ):
        ai_card = SourceCard(
            source_id=f"ai_alias_{idx}",
            source_type=SourceType.SOFTWARE,
            authors=(Contributor(literal="OpenAI", is_organisation=True),),
            published_date=PartialDate(year=2025),
            title="ChatGPT",
            genre=alias,
        )
        ai_res = generate((ai_card,), style_id="harvard_ctr")
        assert ai_res.entries[0].text.startswith("OpenAI (2025) ChatGPT")


def test_ctr_runs_for_saved_line_all_six_extended_shapes() -> None:
    from camp_cite.styles.harvard_ctr import runs_for_saved_line

    # 1. Published & unpublished conferences without editor
    pub_conf = (
        "Chen, M. (2023) 'Adaptive Grid Scheduling', in Proceedings of the International Energy Conference. "
        "Manchester, 10-12 July. London: IEEE Press, pp. 12-20."
    )
    unpub_conf = (
        "Chen, M. (2024) 'Poster on Smart Microgrids', Annual Energy Symposium. "
        "Edinburgh, UK, 14-18 July."
    )
    assert _italic_spans(runs_for_saved_line(pub_conf).runs) == [
        "Proceedings of the International Energy Conference"
    ]
    assert _italic_spans(runs_for_saved_line(unpub_conf).runs) == ["Annual Energy Symposium"]

    # 2. US / CN / AU / EU legislation
    us_law = "Americans With Disabilities Act of 1990, 42 U.S.C. § 12101 et seq."
    cn_law = (
        "Personal Information Protection Law of the People's Republic of China "
        "[中华人民共和国个人信息保护法] (2021), Order No. 91. Available at: https://example.org/cn."
    )
    au_law = "Privacy Act 1988 (Cth). Available at: https://example.org/au."
    eu_dir = "Directive (EU) 2019/790. Available at: https://example.org/eu."
    assert _italic_spans(runs_for_saved_line(us_law).runs) == [
        "Americans With Disabilities Act of 1990"
    ]
    assert _italic_spans(runs_for_saved_line(cn_law).runs) == [
        "Personal Information Protection Law of the People's Republic of China"
    ]
    assert _italic_spans(runs_for_saved_line(au_law).runs) == ["Privacy Act 1988"]
    assert _italic_spans(runs_for_saved_line(eu_dir).runs) == ["Directive (EU) 2019/790"]

    # 3. Roman CTR case without database + apostrophe case name with database
    roman_case = (
        "'Brown v. Board of Education' (1954) Supreme Court of the United States, 347 U.S. 483."
    )
    apos_case = (
        "'Attorney-General's Reference (No 3 of 1994)' House of Lords, [1998] AC 245. "
        "BAILII. Available at: https://example.org/case."
    )
    assert _italic_spans(runs_for_saved_line(roman_case).runs) == []
    assert _italic_spans(runs_for_saved_line(apos_case).runs) == ["BAILII"]

    # 4. Standalone TV, director-less film, film with [Translated], podcast, LLM (Mar 14 version)
    standalone_tv = "Planet Earth (2006). BBC."
    directorless_film = "Citizen Kane (1941) [Film]. RKO Radio Pictures."
    translated_film = "Manbiki Kazoku [Shoplifters] (2018) Directed by H. Kore-eda [Film]. Gaga."
    title_podcast = "Hidden Brain (2024) [Podcast]. 14 May. Available at: https://example.org/hb."
    llm_mar14 = (
        "OpenAI (2023) ChatGPT (Mar 14 version) [Large language model]. "
        "Available at: https://example.org/chatgpt (Accessed: 1 April 2023)."
    )
    assert _italic_spans(runs_for_saved_line(standalone_tv).runs) == ["Planet Earth"]
    assert _italic_spans(runs_for_saved_line(directorless_film).runs) == ["Citizen Kane"]
    assert _italic_spans(runs_for_saved_line(translated_film).runs) == ["Manbiki Kazoku"]
    assert _italic_spans(runs_for_saved_line(title_podcast).runs) == ["Hidden Brain"]
    assert _italic_spans(runs_for_saved_line(llm_mar14).runs) == ["ChatGPT"]

    # 5. Social media post with apostrophes and commas stays completely roman
    sm_apos = (
        "Science Lab [@scilab] (2024) 'We're live, folks, don't miss it!' [X] 14 May. "
        "Available at: https://example.org/x (Accessed: 1 June 2024)."
    )
    assert _italic_spans(runs_for_saved_line(sm_apos).runs) == []


# ---------------------------------------------------------------------------
# C. check(), convert(), word_import.py, _parse_common.py, & engine hygiene
#    (Items 18, 19, 20, 22e, 22f)
# ---------------------------------------------------------------------------


def test_check_zero_false_positives_on_generated_ctr_and_apa_extended_outputs(
    tmp_path: Any,
) -> None:
    from docx import Document

    from camp_cite import TextDraftInput, check

    cards = (
        SourceCard(
            source_id="s_act",
            source_type=SourceType.LEGISLATION,
            title="Equality Act 2010",
            legal_citation="c. 15",
            jurisdiction="UK",
            published_date=PartialDate(year=2010),
            url="https://example.org/ukpga/2010/15",
            accessed_date=PartialDate(year=2025, month=3, day=1, raw="1 March 2025"),
        ),
        SourceCard(
            source_id="s_hk",
            source_type=SourceType.LEGISLATION,
            title="Personal Data (Privacy) Ordinance",
            legal_citation="Cap. 486",
            jurisdiction="HK",
            url="https://example.org/hk/cap486",
            accessed_date=PartialDate(year=2025, month=3, day=1, raw="1 March 2025"),
        ),
        SourceCard(
            source_id="s_miller",
            source_type=SourceType.CASE_LAW,
            title="R (Miller) v Prime Minister",
            legal_citation="[2019] UKSC 41",
            court="Supreme Court",
            jurisdiction="UK",
            published_date=PartialDate(year=2019),
            url="https://example.org/uksc/2019/41",
            accessed_date=PartialDate(year=2025, month=3, day=1, raw="1 March 2025"),
        ),
        SourceCard(
            source_id="s_brown",
            source_type=SourceType.CASE_LAW,
            title="Brown v. Board of Education",
            legal_citation="347 U.S. 483",
            court="Supreme Court of the United States",
            jurisdiction="US",
            published_date=PartialDate(year=1954),
        ),
        SourceCard(
            source_id="s_nasa",
            source_type=SourceType.SOCIAL_MEDIA,
            authors=(Contributor(literal="NASA", is_organisation=True),),
            handle="@NASA",
            published_date=PartialDate(year=2024, month=5, day=1),
            title="Launching lunar mission today",
            container_title="Substack",
            url="https://example.org/nasa/1",
            accessed_date=PartialDate(year=2024, month=5, day=2, raw="2 May 2024"),
        ),
        SourceCard(
            source_id="s_handle",
            source_type=SourceType.SOCIAL_MEDIA,
            handle="@astronomy_bot",
            published_date=PartialDate(year=2024, month=6, day=1),
            title="Solar eclipse visibility map",
            container_title="Telegram",
            url="https://example.org/astro/1",
            accessed_date=PartialDate(year=2024, month=6, day=2, raw="2 June 2024"),
        ),
        SourceCard(
            source_id="s_reddit",
            source_type=SourceType.SOCIAL_MEDIA,
            handle="u/climate_data",
            published_date=PartialDate(year=2024, month=7, day=1),
            title="Monthly sea-ice anomaly chart",
            container_title="Reddit",
            url="https://example.org/r/climate/1",
            accessed_date=PartialDate(year=2024, month=7, day=2, raw="2 July 2024"),
        ),
    )

    for style_id in ("harvard_ctr", "apa7"):
        gen = generate(cards, style_id=style_id)
        cite_map = {c.source_id: c for c in gen.citations}
        body = (
            f"Statutory rules apply {cite_map['s_act'].parenthetical} and "
            f"{cite_map['s_hk'].parenthetical}. Judicial precedent includes "
            f"{cite_map['s_miller'].parenthetical} and {cite_map['s_brown'].narrative}. "
            f"Public updates came from {cite_map['s_nasa'].parenthetical}, "
            f"{cite_map['s_handle'].parenthetical}, and {cite_map['s_reddit'].parenthetical}."
        )
        refs = "\n".join(e.text for e in gen.entries)
        rep_txt = check(TextDraftInput(body=body, references=refs), style_id=style_id)
        errors = [i for i in rep_txt.issues if i.severity == "error"]
        assert errors == [], f"Unexpected check() errors in {style_id}: {errors}"

        # Also check a generated .docx so ref-missing-italics exemptions are exercised!
        docx_path = tmp_path / f"check_{style_id}.docx"
        doc = Document()
        doc.add_paragraph(body)
        doc.add_heading("References", level=1)
        for entry in gen.entries:
            p = doc.add_paragraph()
            for r in entry.runs:
                run = p.add_run(r.text)
                run.italic = r.italic
        doc.save(str(docx_path))
        rep_docx = check(docx_path, style_id=style_id)
        docx_errors = [i for i in rep_docx.issues if i.severity == "error"]
        assert docx_errors == [], f"Unexpected docx check() errors in {style_id}: {docx_errors}"


def test_convert_safely_preserves_all_unparsed_extended_types_and_converts_core_types() -> None:
    from camp_cite import TextDraftInput, convert

    draft = TextDraftInput(
        body="See the study (Smith, 2020).",
        references="\n".join(
            [
                "Smith, A. (2020) 'Policy review', Policy Journal, 10(2), pp. 1-10.",
                "Gisaengchung [Parasite] (2019) Directed by J.-H. Bong [Film]. Seoul: Barunson E&A.",
                "Bong, J.-H. (Director). (2019). Gisaengchung [Film]. Barunson E&A.",
                "Science Lab (2024) 'Launch announcement' [Substack] 14 May. Available at: https://example.org/sub.",
                "Brown v. Board of Education, 347 U.S. 483 (1954).",
                "Personal Information Protection Law of the People's Republic of China, Order No. 91 (2021).",
                "R v Jones, [2020] UKUT 12.",
                "R v Patel, [2021] UKPC 4.",
                "HKSAR v Chan, [2022] HKCA 55.",
                "Lee v Wong, [2022] HKCFI 99.",
                "ACCC v Meta, [2023] FCA 10.",
                "IBM Corp. (2023) IBM SPSS Statistics (Version 29) [Computer program].",
                "OpenAI (2025) ChatGPT [Large language model]. Available at: https://example.org/gpt.",
                "UK Data Service (2023) National travel survey [Dataset].",
                "Vedantam, S. (2024) Hidden Brain [Podcast]. Available at: https://example.org/hb.",
            ]
        ),
    )
    rep = convert(draft, source_style="harvard_ctr", target_style="apa7")
    assert rep.references_converted == 1
    assert rep.references_unchanged_for_review == 14
    assert rep.verdict != "ready"
    assert (
        "Smith, A. (2020). Policy review. Policy Journal, 10(2), 1\u201310." in rep.converted_text
    )
    assert "Directed by J.-H. Bong [Film]" in rep.converted_text
    assert "347 U.S. 483" in rep.converted_text
    assert "Order No. 91" in rep.converted_text


def test_narrative_v_case_and_handle_parsing_word_import_and_negative_locators(
    tmp_path: Any,
) -> None:
    from docx import Document

    from camp_cite.styles._parse_common import extract_narrative_author_span
    from essay_writer.domain.ir import (
        AssignmentContract,
        CoverSpec,
        EvidenceCatalog,
        EvidenceRecord,
        RubricRow,
        WordBand,
    )
    from essay_writer.engine.word_import import import_edited_word_manuscript

    # _parse_common narrative author extraction for v. case, quoted case, and @handle
    s1 = "As established in Brown v. Board of Education (1954), segregation was unconstitutional."
    span1 = extract_narrative_author_span(s1, s1.index("(1954)"))
    assert span1 is not None and span1[1] == "Brown v. Board of Education"

    s2 = "In 'Brown v. Board of Education' (1954), the court ruled."
    span2 = extract_narrative_author_span(s2, s2.index("(1954)"))
    assert span2 is not None and span2[1] == "'Brown v. Board of Education'"

    s3 = "As @veritasium (2023) demonstrated, one-way light speed cannot be measured."
    span3 = extract_narrative_author_span(s3, s3.index("(2023)"))
    assert span3 is not None and span3[1] == "@veritasium"

    # Observable parse_citations() negative locator tests ("articles online", "clauses below")
    for style_id in ("apa7", "harvard_ctr"):
        plugin = get_style(style_id)
        cands = plugin.parse_citations(
            "See (Smith, 2020, articles online) and (Jones, 2021, clauses below)."
        )
        assert len(cands) == 2
        for cand in cands:
            assert cand.cluster is not None
            assert cand.cluster.items[0].locator is None

    # word_import.py: narrative v. case, @handle, secondary citation with @handle, and regulation by_title_only
    catalog = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Brown v. Board of Education",
                authors=(),
                year="1954",
                source_type="case_law",
                legal_citation="347 U.S. 483",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Speed of light explainer",
                authors=(),
                year="2023",
                source_type="social_media",
                handle="@veritasium",
                journal="X",
            ),
            EvidenceRecord(
                source_id="S3",
                title="General Data Protection Regulation",
                authors=(),
                year="",
                source_type="regulation",
                legal_citation="(EU) 2016/679",
            ),
        )
    )
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256=None,
        genre="essay",
        question="Analyse precedent and digital communication.",
        word_band=WordBand(min_words=100, max_words=2000, target_words=500),
        cover_spec=CoverSpec(required_fields=()),
        required_headings=("Introduction",),
        rubric_criteria=(RubricRow("Analysis", 100.0, "Strong"),),
        gather_floor=1,
        referencing_style="harvard_ctr",
    )
    docx_path = tmp_path / "narrative_import.docx"
    doc = Document()
    doc.add_heading("Introduction", level=1)
    doc.add_paragraph(
        "In Brown v. Board of Education (1954), precedent shifted. "
        "As @veritasium (2023) explained, measurements are bounded, echoing "
        "(Einstein, 1905, cited in @veritasium, 2023). "
        "Privacy rules also apply (General Data Protection Regulation, art. 6)."
    )
    doc.save(str(docx_path))

    imported = import_edited_word_manuscript(
        docx_path,
        sequence_id="MOD9002",
        parent_manuscript=None,
        contract=contract,
        evidence=catalog,
    )
    relinked = " ".join(
        sent.text
        for sec in imported.manuscript.sections
        for para in sec.paragraphs
        for sent in para
    )
    assert "@S1" in relinked
    assert "@S2" in relinked
    assert "@S3" in relinked
    assert imported.unrecognized_citations == ()


def test_engine_hygiene_ctr_legal_accessed_conf_year_ephemeral_neutral_and_provenance() -> None:
    from camp_cite import TextDraftInput, check

    ctr_online_law = SourceCard(
        source_id="L_ctr",
        source_type=SourceType.LEGISLATION,
        title="Equality Act 2010",
        legal_citation="c. 15",
        url="https://example.org/ukpga/2010/15",
    )
    conf_no_year = SourceCard(
        source_id="C_noyr",
        source_type=SourceType.CONFERENCE_PAPER,
        authors=(Contributor(family="Chen", given="Mei"),),
        title="Grid study",
        conference_date=PartialDate(raw="July"),
        conference_name="Energy Forum",
    )
    ephemeral_ctr = SourceCard(
        source_id="SM_eph",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(literal="Lab", is_organisation=True),),
        published_date=PartialDate(year=2024, month=5, day=1),
        title="Live stream",
        container_title="Instagram",
    )
    rich_card = SourceCard(
        source_id="RICH",
        source_type=SourceType.AUDIOVISUAL,
        other_contributors=(Contributor(family="Bong", given="Joon-Ho", role="director"),),
        published_date=PartialDate(year=2019),
        title="Gisaengchung",
        translated_title="Parasite",
        genre="Film",
        handle="@bong",
        part_label="Part 1",
    )

    res_ctr = generate(
        (ctr_online_law, conf_no_year, ephemeral_ctr, rich_card), style_id="harvard_ctr"
    )
    by_cite = {c.source_id: c for c in res_ctr.citations}

    assert "accessed_date" in by_cite["L_ctr"].missing_fields
    assert "year" in by_cite["C_noyr"].missing_fields
    assert not any("in APA" in msg for msg in res_ctr.before_you_submit)
    # Extended fields tagged in field_provenance
    prov = by_cite["RICH"].field_provenance
    for field_name in ("other_contributors", "translated_title", "genre", "handle", "part_label"):
        assert prov.get(field_name) == "user_supplied"

    rep_ctr = check(
        TextDraftInput(body="Lab (2024) streamed live.", references=""),
        style_id="harvard_ctr",
        sources=(ephemeral_ctr,),
    )
    eph_issues = [i for i in rep_ctr.issues if i.code == "social-media-ephemeral-no-url"]
    assert len(eph_issues) == 1
    assert "in APA" not in eph_issues[0].message


def test_review_hardening_linear_time_and_ctr_empty_law_and_dirty_preprint() -> None:
    import time

    from camp_cite.styles.harvard_ctr import style_reference_line

    # 1. O(N) linear-time scaling in _runs.py (_try_style_saved_ctr_case & _title_break_end)
    t0 = time.process_time()
    _ = style_reference_line("'A' [2020] " + "." * 30_000)
    elapsed_dots = time.process_time() - t0
    assert elapsed_dots < 0.5, f"Dots case took {elapsed_dots:.4f}s"

    t1 = time.process_time()
    _ = style_reference_line("'A' (1954) " + "347 U.S. 483; " * 2_000)
    elapsed_us = time.process_time() - t1
    assert elapsed_us < 0.5, f"Repeated U.S. case took {elapsed_us:.4f}s"

    t2 = time.process_time()
    _ = style_reference_line("Smith, J. (2020) " + "A. " * 5_000)
    elapsed_initials = time.process_time() - t2
    assert elapsed_initials < 0.5, f"Repeated A. title took {elapsed_initials:.4f}s"

    # 2. O(N) linear-time scaling in pages.py (bounded §{1,2})
    evil_sec = "§" * 20_000 + "a\nb"
    t3 = time.process_time()
    _ = parse_locator(evil_sec)
    _ = format_locator(Locator("statute_section", evil_sec))
    elapsed_sec = time.process_time() - t3
    assert elapsed_sec < 0.5, f"Repeated § locator took {elapsed_sec:.4f}s"

    # 3. Empty-title CTR legislation has no leading space in runs[0].text
    empty_title_law = SourceCard(
        source_id="L_empty",
        source_type=SourceType.LEGISLATION,
        title="",
        legal_citation="c. 15",
        published_date=PartialDate(year=2010),
    )
    res_law = generate((empty_title_law,), style_id="harvard_ctr")
    entry_law = res_law.entries[0]
    assert not entry_law.runs[0].text.startswith(" ")
    assert "".join(r.text for r in entry_law.runs) == entry_law.text

    # 4. Dirty genre="  [Preprint]\u202e " on core work normalizes cleanly in CTR
    dirty_preprint = SourceCard(
        source_id="P_dirty",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Jane"),),
        published_date=PartialDate(year=2024),
        title="Working paper draft",
        genre="  [Preprint]\u202e ",
    )
    res_pre = generate((dirty_preprint,), style_id="harvard_ctr")
    pre_text = res_pre.entries[0].text
    assert "(preprint)" in pre_text
    assert "\u202e" not in pre_text
    assert pre_text.casefold().count("preprint") == 1
