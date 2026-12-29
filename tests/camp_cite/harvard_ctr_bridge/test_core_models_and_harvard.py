"""Unit and parity tests for camp_cite models, helpers, registry, and HarvardCtrPlugin."""

from __future__ import annotations

import time
from dataclasses import FrozenInstanceError

import pytest

import camp_cite
from camp_cite.casing import format_title, to_sentence_case, to_title_case
from camp_cite.identifiers import (
    canonical_doi,
    canonical_url,
    is_doi_url,
    normalize_arxiv_id,
    normalize_isbn,
    normalize_issn,
    normalize_pmid,
)
from camp_cite.model import (
    CheckCoverage,
    CheckIssue,
    CheckReport,
    CitationCluster,
    CitationItem,
    Contributor,
    ConvertReport,
    FieldProvenance,
    Locator,
    MetadataResolver,
    ParseCandidate,
    PartialDate,
    SecondaryRef,
    SourceCard,
    SourceType,
    SourceVerifier,
    StyledText,
    TextRun,
)
from camp_cite.names import (
    AUTHOR_PARTICLES,
    author_year_present,
    family_name,
    fold_name,
    fold_sort_text,
    is_generational_suffix,
    is_organisation_name,
    is_surname_particle,
    normalize_surname_case,
    split_natural_person_parts,
    surname,
)
from camp_cite.pages import (
    format_locator,
    page_value_kind,
    parse_locator,
    validate_locator,
)
from camp_cite.proper_nouns import geographic_phrase_word_indices
from camp_cite.registry import get_style, list_styles, register_style, resolve_style_alias
from camp_cite.styles.harvard_ctr import HarvardCtrPlugin, mapping_to_source_card
from essay_writer.citations import textutil
from essay_writer.citations.camp_cite_adapter import format_reference_for_style
from essay_writer.research import sources as sources_mod


def test_models_are_frozen_and_protocols_runtime_checkable() -> None:
    run = TextRun("Nature", italic=True)
    assert run == TextRun("Nature", italic=True, bold=False, superscript=False, small_caps=False)
    styled = StyledText((TextRun("See "), run))
    assert styled.text == "See Nature"

    card = SourceCard(
        source_id="S1",
        source_type=SourceType.JOURNAL_ARTICLE,
        authors=(Contributor(family="Plato", is_mononym=True),),
        published_date=PartialDate(status="no_date"),
        title="Republic",
        has_et_al=False,
        is_dynamic_web=False,
        title_casing="raw",
        field_provenance={"title": FieldProvenance.PARSED_REFERENCE},
        retracted=False,
        retraction_doi=None,
        extra={"court": "UKSC"},
    )
    with pytest.raises(FrozenInstanceError):
        card.title = "Other"  # type: ignore[misc]
    with pytest.raises(TypeError):
        card.extra["court"] = "EWCA"  # type: ignore[index]
    with pytest.raises(TypeError):
        card.field_provenance["title"] = FieldProvenance.PDF  # type: ignore[index]

    class _DummyResolver:
        def resolve_doi(self, doi: str) -> SourceCard | None:
            return None

        def resolve_query(
            self, *, title: str = "", author: str = "", year: int | None = None
        ) -> tuple[SourceCard, ...]:
            return ()

    class _DummyVerifier:
        def verify_citation(
            self, card: SourceCard, locator: Locator | None = None, quote: str = ""
        ) -> tuple[CheckIssue, ...]:
            return ()

    assert isinstance(_DummyResolver(), MetadataResolver)
    assert isinstance(_DummyVerifier(), SourceVerifier)

    report = CheckReport(
        style_id="harvard_ctr",
        verdict="ready",
        coverage=CheckCoverage(body_paragraphs_scanned=5, references_scanned=3),
    )
    assert report.verdict == "ready"
    convert = ConvertReport(
        source_style_id="harvard_ctr",
        target_style_id="apa7",
        verdict="needs_input",
        items_left_unchanged=1,
    )
    assert convert.prose_words_changed == 0
    candidate = ParseCandidate(raw_text="(Smith, 2020)", kind="citation", confidence=0.95)
    assert candidate.confidence == 0.95


def test_single_source_of_truth_reexports() -> None:
    assert sources_mod.AUTHOR_PARTICLES is AUTHOR_PARTICLES
    assert sources_mod.canonical_doi is canonical_doi
    assert sources_mod.family_name is family_name
    assert sources_mod.fold_sort_text is fold_sort_text
    assert sources_mod.is_organisation_name is is_organisation_name
    assert sources_mod.is_surname_particle is is_surname_particle
    assert sources_mod.is_generational_suffix is is_generational_suffix
    assert sources_mod.normalize_surname_case is normalize_surname_case
    assert sources_mod.split_natural_person_parts is split_natural_person_parts
    assert sources_mod.surname is surname
    assert textutil.fold_name is fold_name
    assert textutil.family_name is family_name


def test_identifiers_normalization_and_validation() -> None:
    assert (
        canonical_doi("https://doi.org/10.1038/S41586-020-2649-2.") == "10.1038/s41586-020-2649-2"
    )
    assert canonical_doi("http://dx.doi.org/10.1000/XYZ") == "10.1000/xyz"
    assert canonical_doi("doi.org/10.1000/xyz") == "10.1000/xyz"
    assert canonical_doi("doi: 10.1000/abc?foo=1") == ""
    assert canonical_doi("10.1000/../evil") == ""
    assert canonical_doi("https://evil.example/doi.org/10.1000/xyz") == ""
    assert canonical_doi("https://doi.org.evil.example/10.1000/xyz") == ""
    assert is_doi_url("https://doi.org/10.1000/xyz") is True
    assert is_doi_url("http://dx.doi.org/10.1000/xyz") is True
    assert is_doi_url("doi.org/10.1000/xyz") is True
    assert is_doi_url("https://evil.example/doi.org/10.1000/xyz") is False
    assert is_doi_url("https://doi.org.evil.example/10.1000/xyz") is False
    assert is_doi_url("https://doi.org@example.invalid/10.1000/xyz") is False
    assert is_doi_url("evil.example/doi.org/10.1000/xyz") is False
    assert is_doi_url("https://doi.org/") is False

    assert canonical_url("https://Example.COM:443/path/page.") == "https://example.com/path/page"
    assert canonical_url("http://example.org:80/a") == "http://example.org/a"
    assert (
        canonical_url("https://en.wikipedia.org/wiki/Mercury_(planet)")
        == "https://en.wikipedia.org/wiki/Mercury_(planet)"
    )
    assert (
        canonical_url("https://en.wikipedia.org/wiki/Mercury_(planet)).")
        == "https://en.wikipedia.org/wiki/Mercury_(planet)"
    )
    assert canonical_url("https://example.com/path).") == "https://example.com/path"
    assert canonical_url("javascript:alert(1)") == ""
    assert canonical_url("https://example.com/has space") == ""

    assert normalize_isbn("ISBN 978-0-306-40615-7") == "9780306406157"
    assert normalize_isbn("0-8044-2957-X") == "080442957X"
    assert normalize_isbn("978-0-306-40615-8") == ""  # bad checksum

    assert normalize_issn("ISSN 0317-8471") == "0317-8471"
    assert normalize_issn("2434561X") == "2434-561X"
    assert normalize_issn("0317-8472") == ""  # bad checksum

    assert normalize_pmid("PMID: 32015508") == "32015508"
    assert normalize_pmid("https://pubmed.ncbi.nlm.nih.gov/32015508/") == "32015508"
    assert normalize_pmid("not-a-pmid") == ""

    assert normalize_arxiv_id("arXiv:2301.07041v2") == "2301.07041v2"
    assert normalize_arxiv_id("https://arxiv.org/pdf/2301.07041.pdf") == "2301.07041"
    assert normalize_arxiv_id("hep-th/9901001v1") == "hep-th/9901001v1"
    assert normalize_arxiv_id("invalid") == ""


def test_pages_and_locators() -> None:
    assert page_value_kind("12-25") == "range"
    assert page_value_kind("iv-xii") == "range"
    assert page_value_kind("e12345") == "article"
    assert page_value_kind("104512") == "article"
    assert page_value_kind("42") == "page"

    p_single = parse_locator("p. 14")
    assert p_single == Locator(kind="page", value="14", raw="p. 14")
    assert format_locator(p_single) == "p. 14"

    p_roman = parse_locator("iv-xii")
    assert p_roman == Locator(kind="page_range", value="iv", end_value="xii", raw="iv-xii")
    assert format_locator(p_roman) == "pp. iv-xii"
    assert validate_locator(p_roman) == ()

    p_para = parse_locator("para. 4")
    assert p_para is not None and p_para.kind == "paragraph" and p_para.value == "4"
    assert format_locator(p_para) == "para. 4"

    p_ch = parse_locator("ch. 3")
    assert p_ch is not None and p_ch.kind == "chapter" and p_ch.value == "3"
    assert format_locator(p_ch) == "ch. 3"

    p_fig = parse_locator("fig. 2")
    assert p_fig is not None and p_fig.kind == "figure" and p_fig.value == "2"

    p_tab = parse_locator("table 1")
    assert p_tab is not None and p_tab.kind == "table" and p_tab.value == "1"

    p_ts = parse_locator("01:23:45")
    assert p_ts is not None and p_ts.kind == "timestamp" and p_ts.value == "01:23:45"
    assert validate_locator(p_ts) == ()

    p_stat = parse_locator("s. 14")
    assert p_stat is not None and p_stat.kind == "statute_section" and p_stat.value == "14"
    assert format_locator(p_stat) == "s. 14"

    assert validate_locator(Locator("page_range", "25", "12")) != ()
    assert validate_locator(Locator("page_range", "xii", "iv")) != ()
    assert validate_locator(Locator("timestamp", "99:99")) != ()


def test_casing_protects_acronyms_mixed_case_roman_and_parsed_reference() -> None:
    assert (
        to_sentence_case("Effects of NHS Policy on MRI Access in the UK: A WHO Review")
        == "Effects of NHS policy on MRI access in the UK: A WHO review"
    )
    assert (
        to_sentence_case("Post-COVID-19 Analysis of pH and iPhone Adoption by McDonald")
        == "Post-COVID-19 analysis of pH and iPhone adoption by McDonald"
    )
    assert (
        to_sentence_case("Economic Legacy of World War II and Henry VIII")
        == "Economic legacy of World War II and Henry VIII"
    )
    # Medical nouns before Roman numerals stay lowercase; numbered legal/document labels (Part IV) stay capitalized
    assert (
        to_sentence_case("Analysis of Type II Diabetes in Part IV Trials")
        == "Analysis of type II diabetes in Part IV trials"
    )
    assert (
        to_sentence_case("CLIMATE CHANGE AND NHS RESPONSE IN THE UK")
        == "Climate change and NHS response in the UK"
    )
    assert (
        to_title_case("effects of nhs policy on covid-19 outcomes: a review of the evidence")
        == "Effects of Nhs Policy on Covid-19 Outcomes: A Review of the Evidence"
    )
    assert (
        to_title_case("effects of NHS policy on COVID-19 outcomes: a review of the evidence")
        == "Effects of NHS Policy on COVID-19 Outcomes: A Review of the Evidence"
    )
    # parsed_reference provenance guard: never blindly re-case
    raw_parsed = "The Unchanged Parsed Title With Custom Casing"
    assert (
        format_title(
            raw_parsed,
            target_casing="sentence",
            provenance=FieldProvenance.PARSED_REFERENCE,
        )
        == raw_parsed
    )
    assert to_sentence_case(raw_parsed, provenance=FieldProvenance.PARSED_REFERENCE) == raw_parsed
    assert (
        format_title(
            "Already sentence cased Title",
            target_casing="sentence",
            current_casing="sentence",
        )
        == "Already sentence cased Title"
    )


def test_casing_preserves_sentence_case_proper_nouns_opening_quotes_and_letter_ranges() -> None:
    from camp_cite.registry import get_style

    # Already-sentence-cased titles preserve proper nouns without word lists
    assert (
        to_sentence_case("Estuary storm surge preparedness in southern Europe")
        == "Estuary storm surge preparedness in southern Europe"
    )
    assert to_sentence_case("The impact of Amazon on Brazil") == "The impact of Amazon on Brazil"
    assert (
        to_sentence_case("Coastal wetlands in the Amazon basin: a review of Freud")
        == "Coastal wetlands in the Amazon basin: A review of Freud"
    )
    assert (
        to_sentence_case("climate change in northern Europe") == "Climate change in northern Europe"
    )
    # Title Case inputs still convert cleanly to sentence case
    assert (
        to_sentence_case("The Impact of Carbon Pricing on UK Industry")
        == "The impact of carbon pricing on UK industry"
    )
    assert to_sentence_case("Climate in Transition") == "Climate in transition"
    assert (
        to_sentence_case("The A to Z of Modern Architecture") == "The A to Z of modern architecture"
    )

    # Opening straight/curly double and single quotes act as clause openers in sentence case
    assert to_sentence_case('Why ask "Who owns the coast?"') == 'Why ask "Who owns the coast?"'
    assert to_sentence_case('Why Ask "Who Owns the Coast?"') == 'Why ask "Who owns the coast?"'
    assert (
        to_sentence_case("Why ask \u201cWho owns the coast?\u201d")
        == "Why ask \u201cWho owns the coast?\u201d"
    )
    assert to_sentence_case('WHY ASK "WHAT OWNS THE COAST?"') == 'Why ask "What owns the coast?"'
    assert to_sentence_case("Why Ask 'Who Owns The Coast?'") == "Why ask 'Who owns the coast?'"
    assert (
        to_sentence_case("Why Ask \u2018Who Owns The Coast?\u2019")
        == "Why ask \u2018Who owns the coast?\u2019"
    )
    # Mid-word apostrophes are never treated as clause openers
    assert to_sentence_case("What Don't Models Predict?") == "What don't models predict?"
    # Quoted words after a colon with capitalize_after_colon=False and mid-sentence quoted lowercase
    assert (
        to_sentence_case(
            "Climate change: 'ice bumps' reveal history of Antarctic melting",
            capitalize_after_colon=False,
        )
        == "Climate change: 'ice bumps' reveal history of Antarctic melting"
    )
    assert (
        to_sentence_case(
            "Climate Change: 'Ice Bumps' Reveal History",
            capitalize_after_colon=False,
        )
        == "Climate change: 'ice bumps' reveal history"
    )
    assert (
        to_sentence_case("The so-called 'ice bumps' in Antarctica")
        == "The so-called 'ice bumps' in Antarctica"
    )
    assert (
        to_sentence_case(
            "Climate change: 'ice bumps' reveal history of Antarctic melting",
            capitalize_after_colon=True,
        )
        == "Climate change: 'Ice bumps' reveal history of Antarctic melting"
    )

    # Single-letter ranges (A to Z, A–Z, A-Z) stay uppercase in both sentence and title case
    assert to_sentence_case("The A to Z of coastal ecology") == "The A to Z of coastal ecology"
    assert to_sentence_case("The A to Z of Coastal Ecology") == "The A to Z of coastal ecology"
    assert to_sentence_case("THE A TO Z OF COASTAL ECOLOGY") == "The A to Z of coastal ecology"
    assert to_sentence_case("The A\u2013Z of Coastal Ecology") == "The A\u2013Z of coastal ecology"
    assert to_sentence_case("The A-Z of Coastal Ecology") == "The A-Z of coastal ecology"
    assert to_title_case("The A to Z of coastal ecology") == "The A to Z of Coastal Ecology"
    assert to_title_case("The A to Z") == "The A to Z"
    assert to_title_case("The A\u2013Z of coastal ecology") == "The A\u2013Z of Coastal Ecology"
    assert to_title_case("The A-Z of coastal ecology") == "The A-Z of Coastal Ecology"

    # End-to-end APA 7th anonymous book: "The A to Z of coastal ecology"
    apa = get_style("apa7")
    card = SourceCard(
        source_id="S1",
        source_type=SourceType.BOOK,
        published_date=PartialDate(year=2022),
        title="The A to Z of coastal ecology",
        publisher="Marine Press",
    )
    plan = apa.plan_document((card,))
    bib = apa.render_bibliography(plan)
    assert bib[0].text.startswith("The A to Z of coastal ecology.")
    cited = apa.render_cluster(CitationCluster("c1", "parenthetical", (CitationItem("S1"),)), plan)
    assert cited.inline_text == "(The A to Z, 2022)"


def test_sentence_case_preserves_geographic_proper_nouns_and_phrases() -> None:
    assert (
        to_sentence_case("Urban Housing Affordability in Canada and Malaysia")
        == "Urban housing affordability in Canada and Malaysia"
    )
    assert (
        to_sentence_case("Solar Adoption Across Australia and the Mediterranean Basin")
        == "Solar adoption across Australia and the Mediterranean basin"
    )
    assert (
        to_sentence_case("Transit Reform in Hong Kong, New Zealand, and the United Kingdom")
        == "Transit reform in Hong Kong, New Zealand, and the United Kingdom"
    )
    assert (
        to_sentence_case("A New Framework for South Facing Green Mitigation in Türkiye")
        == "A new framework for south facing green mitigation in Türkiye"
    )
    assert (
        to_sentence_case("Climate Policy in New Zealand's Cities and South Africa")
        == "Climate policy in New Zealand's cities and South Africa"
    )
    assert (
        to_sentence_case("Australian and Canadian Policy Responses to Flooding")
        == "Australian and Canadian policy responses to flooding"
    )
    assert (
        to_sentence_case("CLIMATE CHANGE IN CANADA AND NEW ZEALAND")
        == "Climate change in canada and new zealand"
    )
    assert to_sentence_case("Trade With Belarus And Czechia") == "Trade with Belarus and Czechia"
    assert to_sentence_case("Reform in Georgia and Armenia") == "Reform in Georgia and Armenia"
    assert (
        to_sentence_case("Policy in Bosnia and Herzegovina and North Macedonia")
        == "Policy in Bosnia and Herzegovina and North Macedonia"
    )
    assert (
        to_sentence_case("Fisheries Governance in Cabo Verde and Trinidad and Tobago")
        == "Fisheries governance in Cabo Verde and Trinidad and Tobago"
    )
    assert (
        to_sentence_case("Digital Public Services in Estonia, Latvia, and Lithuania")
        == "Digital public services in Estonia, Latvia, and Lithuania"
    )
    assert (
        to_sentence_case("Coastal Resilience in Guinea-Bissau and Timor-Leste")
        == "Coastal resilience in Guinea-Bissau and Timor-Leste"
    )
    assert (
        to_sentence_case("The Family Reunion Was Held In June")
        == "The family reunion was held in june"
    )
    assert to_sentence_case("Care of Guinea Pigs") == "Care of guinea pigs"
    assert (
        to_sentence_case("Policies in Réunion and Papua New Guinea")
        == "Policies in Réunion and Papua New Guinea"
    )
    assert (
        to_sentence_case("Economic Reform in Guinea-Bissau and Equatorial Guinea")
        == "Economic reform in Guinea-Bissau and Equatorial Guinea"
    )
    assert (
        to_sentence_case("Health Policy in Democratic Republic of the Congo")
        == "Health policy in Democratic Republic of the Congo"
    )
    assert (
        to_sentence_case("Health Policy In Democratic Republic Of The Congo")
        == "Health policy in Democratic Republic of the Congo"
    )
    assert (
        to_sentence_case("Health Policy in Democratic Republic of the Congo's Capital")
        == "Health policy in Democratic Republic of the Congo's capital"
    )
    assert to_sentence_case("Policy in Saint Kitts and Nevis") == "Policy in Saint Kitts and Nevis"
    assert to_sentence_case("Policy in Saint Kitts And Nevis") == "Policy in Saint Kitts and Nevis"
    assert to_sentence_case("Policy in Republic of Ireland") == "Policy in Republic of Ireland"
    assert to_sentence_case("Policy in Republic Of Ireland") == "Policy in Republic of Ireland"
    assert to_sentence_case("Policy in São Tomé and Príncipe") == "Policy in São Tomé and Príncipe"
    assert to_sentence_case("Policy in São Tomé And Príncipe") == "Policy in São Tomé and Príncipe"
    assert to_sentence_case("Trade in Côte d'Ivoire") == "Trade in Côte d'Ivoire"
    assert to_sentence_case("Trade in Côte d\u2019Ivoire") == "Trade in Côte d\u2019Ivoire"
    assert (
        to_sentence_case("Policy in Democratic People\u2019s Republic of Korea")
        == "Policy in Democratic People\u2019s Republic of Korea"
    )

    def _no_affixes(token: str) -> tuple[str, str, str]:
        return ("", token, "")

    assert geographic_phrase_word_indices("Trade in Côte d'ivoire".split(), _no_affixes) == set()
    assert geographic_phrase_word_indices("Trade in Côte d'Ivoire".split(), _no_affixes) == {2, 3}
    assert geographic_phrase_word_indices("Trade in Côte d\u2019Ivoire".split(), _no_affixes) == {
        2,
        3,
    }
    assert to_sentence_case("The Republic of Letters") == "The republic of letters"
    assert (
        to_sentence_case("a democratic republic of the congo")
        == "A democratic republic of the congo"
    )
    parsed = "Urban Housing Affordability In Canada"
    assert to_sentence_case(parsed, provenance=FieldProvenance.PARSED_REFERENCE) == parsed


def test_registry_default_and_aliases() -> None:
    assert resolve_style_alias("harvard") == "harvard_ctr"
    assert resolve_style_alias("HARVARD_CTR") == "harvard_ctr"
    assert resolve_style_alias("Cite Them Right") == "harvard_ctr"
    assert resolve_style_alias("unknown-style") is None

    plugin = get_style("harvard")
    assert isinstance(plugin, HarvardCtrPlugin)
    assert (
        camp_cite.get_style("harvard_ctr").metadata.display_name == "Harvard (Cite Them Right, UK)"
    )
    assert any(meta.style_id == "harvard_ctr" for meta in list_styles())

    with pytest.raises(KeyError):
        get_style("nonexistent_style_xyz")

    with pytest.raises(ValueError):
        register_style(HarvardCtrPlugin())

    # Atomic registration: alias conflict must leave registry completely unchanged
    before_styles = list_styles()

    class _ConflictingStyle(HarvardCtrPlugin):
        @property
        def metadata(self):
            from camp_cite.model import StyleMetadata

            return StyleMetadata(
                style_id="conflicting_temp_style",
                display_name="Conflicting Temp Style",
                family="author_date",
                aliases=("temp_unique_alias", "harvard"),
            )

    with pytest.raises(ValueError, match="already registered"):
        register_style(_ConflictingStyle())

    assert list_styles() == before_styles
    assert resolve_style_alias("conflicting_temp_style") is None
    assert resolve_style_alias("temp_unique_alias") is None
    with pytest.raises(KeyError):
        get_style("conflicting_temp_style")


def test_author_year_present_is_linear_on_adversarial_qualifiers() -> None:
    payload_no_year = "(" + "(ed.)" * 8000 + ")"
    started = time.process_time()
    assert author_year_present(payload_no_year, "Smith", "2020") is False
    assert time.process_time() - started < 0.5

    payload_with_year = "Smith " + "(ed.) " * 8000 + "(2020)"
    started = time.process_time()
    assert author_year_present(payload_with_year, "Smith", "2020") is True
    assert time.process_time() - started < 0.5


def test_harvard_ctr_contributors_dates_and_catalog_parity() -> None:
    plugin = HarvardCtrPlugin()

    # Mononym, static_ordering, has_et_al, PartialDate statuses
    cards = (
        SourceCard(
            source_id="plato",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Plato", is_mononym=True),),
            published_date=PartialDate(status="no_date"),
            title="The Republic",
            publisher_place="London",
            publisher="Penguin",
        ),
        SourceCard(
            source_id="zhang",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Zhang Wei", literal="Zhang Wei", static_ordering=True),),
            published_date=PartialDate(status="in_press"),
            title="Urban logistics",
            publisher_place="Beijing",
            publisher="Academic Press",
        ),
        SourceCard(
            source_id="trunc",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Jones", given="M."),),
            has_et_al=True,
            published_date=PartialDate(status="forthcoming"),
            title="Truncated study",
            container_title="Policy Studies",
            volume="10",
            pages="1-10",
        ),
        SourceCard(
            source_id="multi4",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="van der Berg", given="Ann"),
                Contributor(family="King", given="Martin Luther", suffix="Jr."),
                Contributor(family="Patel", given="R."),
                Contributor(family="Chen", given="L."),
            ),
            published_date=PartialDate(year=2021),
            title="Four authors paper",
            container_title="Nature",
            volume="590",
            pages="iv-xii",
            doi="10.1038/four",
        ),
        SourceCard(
            source_id="chapter",
            source_type=SourceType.BOOK_CHAPTER,
            authors=(Contributor(family="Brown", given="Claire"),),
            editors=(Contributor(family="Green", given="David"),),
            published_date=PartialDate(year=2020),
            title="Constitutional foundations",
            container_title="Handbook of Public Law",
            publisher_place="Oxford",
            publisher="OUP",
            pages="15-32",
        ),
        SourceCard(
            source_id="news",
            source_type=SourceType.NEWS_ARTICLE,
            authors=(Contributor(family="Harvey", given="Fiona"),),
            published_date=PartialDate(year=2024, month=5, day=14),
            accessed_date=PartialDate(year=2024, month=6, day=1),
            title="UK climate targets",
            container_title="The Guardian",
            url="https://www.theguardian.com/env",
        ),
    )

    c_plato = CitationCluster("c1", "parenthetical", (CitationItem("plato"),), 0)
    c_zhang = CitationCluster("c2", "parenthetical", (CitationItem("zhang"),), 1)
    c_trunc = CitationCluster("c3", "parenthetical", (CitationItem("trunc"),), 2)
    c_multi4 = CitationCluster(
        "c4", "parenthetical", (CitationItem("multi4", Locator("page_range", "iv", "vi")),), 3
    )
    c_sec = CitationCluster(
        "c5",
        "parenthetical",
        (
            CitationItem(
                "chapter",
                locator=Locator("page", "22"),
                secondary_of=SecondaryRef(author="Dicey", year="1885"),
            ),
        ),
        4,
    )
    c_news = CitationCluster("c6", "narrative", (CitationItem("news"),), 5)

    plan = plugin.plan_document(cards, (c_plato, c_zhang, c_trunc, c_multi4, c_sec, c_news))
    assert plugin.render_cluster(c_plato, plan).inline_text == "(Plato, no date)"
    assert plugin.render_cluster(c_zhang, plan).inline_text == "(Zhang Wei, in press)"
    assert plugin.render_cluster(c_trunc, plan).inline_text == "(Jones, forthcoming)"
    assert any(
        d.code == "PARTIAL_AUTHOR_LIST_ET_AL" and d.source_id == "trunc"
        for d in plan.extra.get("lean_diagnostics", ())
    )
    assert (
        plugin.render_cluster(c_multi4, plan).inline_text
        == "(van der Berg et al., 2021, pp. iv\u2013vi)"
    )
    assert (
        plugin.render_cluster(c_sec, plan).inline_text
        == "(Dicey, 1885, cited in Brown, 2020, p. 22)"
    )
    assert plugin.render_cluster(c_news, plan).inline_text == "Harvey (2024)"

    bib = plugin.render_bibliography(plan)
    by_id = {entry.source_id: entry for entry in bib}
    assert by_id["plato"].text == "Plato (no date) The republic. Penguin."
    assert by_id["zhang"].text == "Zhang Wei (in press) Urban logistics. Academic Press."
    assert "Jones, M. (forthcoming)" in by_id["trunc"].text
    assert "in D. Green (ed.), Handbook of Public Law." in by_id["chapter"].text
    assert "14 May" in by_id["news"].text
    assert "(Accessed: 1 June 2024)" in by_id["news"].text
    assert "pp. iv\u2013xii" in by_id["multi4"].text

    # End-to-end check for dict-sourced records and parity with camp_cite_adapter
    raw_sources = [
        {
            "source_id": "a1",
            "author": "Ada Smith",
            "year": "2020",
            "title": "Apples in policy",
            "container": "Policy Review",
            "volume": "4",
            "issue": "2",
            "pages": "10-20",
            "doi": "10.1000/a1",
        },
        {
            "source_id": "a2",
            "author": "Ada Smith",
            "year": "2020",
            "title": "Bananas in policy",
            "publisher": "OUP",
            "place": "Oxford",
        },
        {
            "source_id": "org1",
            "author": "World Health Organization",
            "organisation": True,
            "year": "2023",
            "title": "Global health report",
            "url": "https://who.int/report",
            "accessed": "5 May 2024",
        },
    ]
    mapped_cards = tuple(mapping_to_source_card(src) for src in raw_sources)
    mapped_clusters = (
        CitationCluster("p1", "parenthetical", (CitationItem("a1", Locator("page", "12")),), 0),
        CitationCluster("p2", "narrative", (CitationItem("a2"),), 1),
        CitationCluster(
            "p3",
            "parenthetical",
            (CitationItem("org1"), CitationItem("a1")),
            2,
        ),
    )
    mapped_plan = plugin.plan_document(mapped_cards, mapped_clusters)
    assert plugin.render_cluster(mapped_clusters[0], mapped_plan).inline_text == (
        "(Smith, 2020a, p. 12)"
    )
    assert plugin.render_cluster(mapped_clusters[1], mapped_plan).inline_text == "Smith (2020b)"
    assert plugin.render_cluster(mapped_clusters[2], mapped_plan).inline_text == (
        "(Smith, 2020a; World Health Organization, 2023)"
    )
    bib_entries = plugin.render_bibliography(mapped_plan)
    assert [e.source_id for e in bib_entries] == ["a1", "a2", "org1"]
    assert bib_entries[0].text == (
        "Smith, A. (2020a) 'Apples in policy', Policy Review, 4(2), pp. 10\u201320. "
        "Available at: https://doi.org/10.1000/a1"
    )
    assert bib_entries[1].text == "Smith, A. (2020b) Bananas in policy. OUP."
    org_text, org_runs = format_reference_for_style(raw_sources[2], referencing_style="harvard_ctr")
    assert bib_entries[2].text == org_text
    assert tuple((r.text, r.italic) for r in bib_entries[2].runs if r.text) == org_runs

    # Failure / refusal path: citing an unknown source_id raises ValueError in both Pass 1 and Pass 2
    bad_cluster = CitationCluster("bad", "parenthetical", (CitationItem("missing_id"),), 0)
    with pytest.raises(ValueError, match="missing_id is not in the list"):
        plugin.plan_document(mapped_cards, (bad_cluster,))
    with pytest.raises(ValueError, match="missing_id is not in the list"):
        plugin.render_cluster(bad_cluster, mapped_plan)

    # suppress_author=True renders year (+ locator) without author name
    suppressed = CitationCluster(
        "sup",
        "parenthetical",
        (CitationItem("a1", Locator("page", "19")),),
        0,
        suppress_author=True,
    )
    assert plugin.render_cluster(suppressed, mapped_plan).inline_text == "(2020a, p. 19)"


def test_harvard_ctr_disambiguates_colliding_same_year_authors_without_collisions() -> None:
    from camp_cite import generate

    plugin = HarvardCtrPlugin()

    # 1. Different first authors sharing surname + year -> initials in text, no year letters
    z_cards = (
        SourceCard(
            source_id="z1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Zalewski", given="Tomasz"),),
            published_date=PartialDate(year=2024),
            title="Estuary dynamics",
            container_title="Coastal Science",
        ),
        SourceCard(
            source_id="z2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Zalewski", given="Ursula"),),
            published_date=PartialDate(year=2024),
            title="Marine policy",
            container_title="Coastal Science",
        ),
        # Different year same surname -> no initials needed
        SourceCard(
            source_id="z3",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Zalewski", given="Victor"),),
            published_date=PartialDate(year=2020),
            title="Earlier work",
            publisher="Press",
            publisher_place="London",
        ),
    )
    z_plan = plugin.plan_document(z_cards)
    assert z_plan.year_suffixes == {}
    assert {"z1", "z2"} <= z_plan.author_initial_disambiguation
    assert "z3" not in z_plan.author_initial_disambiguation
    assert (
        plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("z1"),)), z_plan
        ).inline_text
        == "(T. Zalewski, 2024)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c2", "parenthetical", (CitationItem("z2"),)), z_plan
        ).inline_text
        == "(U. Zalewski, 2024)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c3", "narrative", (CitationItem("z1"),)), z_plan
        ).inline_text
        == "T. Zalewski (2024)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c4", "parenthetical", (CitationItem("z3"),)), z_plan
        ).inline_text
        == "(Zalewski, 2020)"
    )

    # 2. Second co-author shares surname with different initials in same year
    np_cards = (
        SourceCard(
            source_id="np1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Novak", given="Clara"),
                Contributor(family="Park", given="David"),
            ),
            published_date=PartialDate(year=2023),
            title="Alpha tidal model",
            container_title="Marine Review",
        ),
        SourceCard(
            source_id="np2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Novak", given="Clara"),
                Contributor(family="Park", given="Elena"),
            ),
            published_date=PartialDate(year=2023),
            title="Beta tidal model",
            container_title="Marine Review",
        ),
    )
    np_plan = plugin.plan_document(np_cards)
    np_c1 = plugin.render_cluster(
        CitationCluster("c1", "parenthetical", (CitationItem("np1"),)), np_plan
    ).inline_text
    np_c2 = plugin.render_cluster(
        CitationCluster("c2", "parenthetical", (CitationItem("np2"),)), np_plan
    ).inline_text
    assert np_c1 != np_c2
    assert np_c1 == "(Novak and Park, 2023a)"
    assert np_c2 == "(Novak and Park, 2023b)"

    # 3. Same surname + same initial in same year -> year suffixes in both text and bibliography
    same_init_cards = (
        SourceCard(
            source_id="s1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2023),
            title="Alpha study",
            publisher="Press",
            publisher_place="London",
        ),
        SourceCard(
            source_id="s2",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Alan"),),
            published_date=PartialDate(year=2023),
            title="Beta study",
            publisher="Press",
            publisher_place="London",
        ),
    )
    si_plan = plugin.plan_document(same_init_cards)
    assert dict(si_plan.year_suffixes) == {"s1": "a", "s2": "b"}
    assert (
        plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("s1"),)), si_plan
        ).inline_text
        == "(Smith, 2023a)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c2", "parenthetical", (CitationItem("s2"),)), si_plan
        ).inline_text
        == "(Smith, 2023b)"
    )
    si_bib = {e.source_id: e.text for e in plugin.render_bibliography(si_plan)}
    assert "(2023a)" in si_bib["s1"]
    assert "(2023b)" in si_bib["s2"]

    # 4. Mixed group: Ada Smith x2 + Bea Smith x1 in same year
    mix_cards = (
        SourceCard(
            source_id="a1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2023),
            title="Alpha work",
            publisher="Press",
            publisher_place="London",
        ),
        SourceCard(
            source_id="a2",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2023),
            title="Beta work",
            publisher="Press",
            publisher_place="London",
        ),
        SourceCard(
            source_id="b1",
            source_type=SourceType.BOOK,
            authors=(Contributor(family="Smith", given="Bea"),),
            published_date=PartialDate(year=2023),
            title="Gamma work",
            publisher="Press",
            publisher_place="London",
        ),
    )
    mix_plan = plugin.plan_document(mix_cards)
    assert dict(mix_plan.year_suffixes) == {"a1": "a", "a2": "b"}
    assert (
        plugin.render_cluster(
            CitationCluster("c1", "parenthetical", (CitationItem("a1"),)), mix_plan
        ).inline_text
        == "(A. Smith, 2023a)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c2", "parenthetical", (CitationItem("a2"),)), mix_plan
        ).inline_text
        == "(A. Smith, 2023b)"
    )
    assert (
        plugin.render_cluster(
            CitationCluster("c3", "parenthetical", (CitationItem("b1"),)), mix_plan
        ).inline_text
        == "(B. Smith, 2023)"
    )

    # 5. Four-author et al. collision in same year -> distinct rendered citations
    et_al_cards = (
        SourceCard(
            source_id="e1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Jones", given="Bob"),
                Contributor(family="Brown", given="Cat"),
                Contributor(family="Green", given="Dan"),
            ),
            published_date=PartialDate(year=2023),
            title="Alpha multi",
            container_title="Nature",
        ),
        SourceCard(
            source_id="e2",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(
                Contributor(family="Smith", given="Ada"),
                Contributor(family="Clark", given="Eve"),
                Contributor(family="Lee", given="Fay"),
                Contributor(family="Patel", given="Gil"),
            ),
            published_date=PartialDate(year=2023),
            title="Beta multi",
            container_title="Nature",
        ),
    )
    et_plan = plugin.plan_document(et_al_cards)
    et_c1 = plugin.render_cluster(
        CitationCluster("c1", "parenthetical", (CitationItem("e1"),)), et_plan
    ).inline_text
    et_c2 = plugin.render_cluster(
        CitationCluster("c2", "parenthetical", (CitationItem("e2"),)), et_plan
    ).inline_text
    assert et_c2 == "(Smith et al., 2023a)"
    assert et_c1 == "(Smith et al., 2023b)"

    # 6. End-to-end generate() with Harvard CTR produces unique in-text citations
    gen = generate(
        [
            {
                "authors": ["Clara Novak", "David Park"],
                "year": "2023",
                "title": "Alpha tidal model",
            },
            {"authors": ["Clara Novak", "Elena Park"], "year": "2023", "title": "Beta tidal model"},
            {"authors": ["T. Zalewski"], "year": "2024", "title": "Estuary dynamics"},
            {"authors": ["U. Zalewski"], "year": "2024", "title": "Marine policy"},
        ],
        style_id="harvard_ctr",
    )
    in_texts = [c.parenthetical for c in gen.citations]
    assert len(set(in_texts)) == 4
    assert "(T. Zalewski, 2024)" in in_texts
    assert "(U. Zalewski, 2024)" in in_texts
    assert "(Novak and Park, 2023a)" in in_texts
    assert "(Novak and Park, 2023b)" in in_texts


def test_collective_group_nouns_stay_organisations_without_personal_false_positives() -> None:
    from camp_cite import generate
    from camp_cite.names import is_organisation_name, split_natural_person_parts

    for org in (
        "Coastal Engineering Collective",
        "European Climate Consortium",
        "Baltic Marine Coalition",
        "Atlantic Resilience Alliance",
        "Nordic Ocean Observatory",
        "Urban Mobility Collaborative",
        "Global Flood Network",
        "Thames Estuary Partnership",
        "Maritime Policy Federation",
        "Hydrographic Research Syndicate",
    ):
        assert is_organisation_name(org) is True, org
        assert split_natural_person_parts(org) is None, org

    # Personal names remain personal (zero false positives)
    for person in ("Alice Smith", "David Park", "Clara Novak", "John Van Der Berg", "T. Zalewski"):
        assert is_organisation_name(person) is False, person

    res = generate(
        [
            {
                "authors": ["Coastal Engineering Collective"],
                "year": "2023",
                "title": "Estuary storm surge preparedness",
                "publisher": "Coastal Engineering Collective",
            }
        ],
        style_id="apa7",
    )
    assert res.entries[0].text.startswith("Coastal Engineering Collective. (2023).")
    assert "Collective, C. E." not in res.entries[0].text


def test_format_harvard_author_linear_time_trailing_conjunctions() -> None:
    from camp_cite.styles.harvard_ctr import format_harvard_author

    long_and_x = "Smith" + " and" * 4000 + " X et al."
    long_comma_and_x = "A" + ", and" * 4000 + " X et al."
    for text in (long_and_x, long_comma_and_x):
        formatted = format_harvard_author(text)
        assert formatted.endswith("et al.")
        assert format_harvard_author(formatted) == formatted

    # Repeated trailing conjunctions actually stripped in strictly O(N) time
    assert format_harvard_author("Smith" + " and" * 8000 + " et al.") == "Smith et al."
    assert format_harvard_author("A" + ", and" * 8000 + " et al.") == "A et al."

    assert format_harvard_author("Smith and Smith and Smith and et al.") == (
        "Smith and Smith and Smith et al."
    )
    assert format_harvard_author("Ada Smith and et al.") == "Smith, A. et al."
    assert format_harvard_author("Ada Smith & et al.") == "Smith, A. et al."
    assert format_harvard_author("Smith, J., and et al.") == "Smith, J. et al."
    assert format_harvard_author("Band et al.") == "Band et al."
    assert format_harvard_author("A&B et al.") == "A&B et al."


def test_harvard_preserves_balanced_parenthesis_url_end_to_end() -> None:
    from camp_cite.engine import generate

    wiki = SourceCard(
        source_id="wiki_mercury",
        source_type=SourceType.WEBPAGE,
        published_date=PartialDate(year=2020, month=5, day=14),
        title="Mercury (planet)",
        container_title="Wikipedia",
        url="https://en.wikipedia.org/wiki/Mercury_(planet)",
    )
    plugin = get_style("harvard_ctr")
    plan = plugin.plan_document((wiki,))
    bib = plugin.render_bibliography(plan)
    assert len(bib) == 1
    assert "Available at: https://en.wikipedia.org/wiki/Mercury_(planet)" in bib[0].text
    assert not bib[0].text.endswith(".")

    generated = generate((wiki,), style_id="harvard_ctr")
    assert "https://en.wikipedia.org/wiki/Mercury_(planet)" in generated.entries[0].text

    parsed = plugin.parse_references(bib[0].text)
    assert parsed and parsed[0].card is not None
    assert parsed[0].card.url == "https://en.wikipedia.org/wiki/Mercury_(planet)"
