"""Regression and end-to-end tests for title casing, proper nouns, and casing advisories."""

from __future__ import annotations

import pytest

from camp_cite import (
    Contributor,
    PartialDate,
    SourceCard,
    SourceType,
    format_title,
    generate,
    to_sentence_case,
    to_title_case,
)

ALL_STYLES = ("harvard_ctr", "apa7", "harvard_au")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Eichmann in Jerusalem", "Eichmann in Jerusalem"),
        ("Study of Eichmann in Jerusalem", "Study of Eichmann in Jerusalem"),
        ("Brexit and the Eurozone", "Brexit and the Eurozone"),
        ("Study of Brexit and the Eurozone", "Study of Brexit and the Eurozone"),
        ("Alzheimer's Disease", "Alzheimer's disease"),
        ("Study of Alzheimer's Disease", "Study of Alzheimer's disease"),
        ("Hepatitis B and Vitamin C", "Hepatitis B and vitamin C"),
        ("Effects of Hepatitis B and Vitamin C", "Effects of hepatitis B and vitamin C"),
    ],
)
def test_to_sentence_case_reviewer_titles_initial_and_mid_position(raw: str, expected: str) -> None:
    assert to_sentence_case(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "Effects of Vitamin A, Vitamin D, and Vitamin K on Bone Density",
            "Effects of vitamin A, vitamin D, and vitamin K on bone density",
        ),
        (
            "Screening for Hepatitis A, B, and C in Primary Care",
            "Screening for hepatitis A, B, and C in primary care",
        ),
        (
            "Influenza A and Influenza B Surveillance",
            "Influenza A and influenza B surveillance",
        ),
        (
            "Management of Hemophilia A and Haemophilia B",
            "Management of hemophilia A and haemophilia B",
        ),
        (
            "Apolipoprotein E Genotypes and Factor VIII Deficiency",
            "Apolipoprotein E genotypes and factor VIII deficiency",
        ),
        (
            "Compliance Under Section A, Part B, and Schedule A of Annex B",
            "Compliance under section A, part B, and schedule A of annex B",
        ),
        (
            "Review of Appendix A, Grade A, and Class B Outcomes",
            "Review of appendix A, grade A, and class B outcomes",
        ),
        (
            "Type A and Type B Personalities in Group A Trials",
            "Type A and type B personalities in group A trials",
        ),
        (
            "Role of T-Cell and B-Cell Activation in Immunity",
            "Role of T-cell and B-cell activation in immunity",
        ),
        (
            "X-Ray Imaging and A-Level Results with O-Ring Testing",
            "X-ray imaging and A-level results with O-ring testing",
        ),
        (
            "How to Schedule A Meeting and Plan A Course",
            "How to schedule a meeting and plan a course",
        ),
        (
            "Schedule A Meeting",
            "Schedule a meeting",
        ),
        (
            "Schedule A of the Companies Act",
            "Schedule A of the companies act",
        ),
        (
            "Schedule A: Transitional Provisions",
            "Schedule A: Transitional provisions",
        ),
        (
            "Study of E-Commerce Platforms",
            "Study of e-commerce platforms",
        ),
    ],
)
def test_to_sentence_case_scientific_medical_legal_letter_designators(
    raw: str, expected: str
) -> None:
    assert to_sentence_case(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "Study of Parkinson's Disease and Crohn's Disease",
            "Study of Parkinson's disease and Crohn's disease",
        ),
        (
            "Applications of Bayes' Theorem and Newton's Laws",
            "Applications of Bayes' theorem and Newton's laws",
        ),
        (
            "History of Euler's Formula, Hodgkin's Lymphoma, and Down's Syndrome",
            "History of Euler's formula, Hodgkin's lymphoma, and Down's syndrome",
        ),
        (
            "Review of Huntington's Disease, Sjogren's Syndrome, and Asperger's Syndrome",
            "Review of Huntington's disease, Sjogren's syndrome, and Asperger's syndrome",
        ),
        (
            "Overview of Bell's Palsy, Graves' Disease, Cushing's Syndrome, and Addison's Disease",
            "Overview of Bell's palsy, Graves' disease, Cushing's syndrome, and Addison's disease",
        ),
        (
            "Essays on Darwin's Theory, Freud's Legacy, Keynes' Model, and Marx's Capital",
            "Essays on Darwin's theory, Freud's legacy, Keynes' model, and Marx's capital",
        ),
        (
            "Anatomy of Adam's Apple and Non-Hodgkin Lymphoma",
            "Anatomy of Adam's apple and non-Hodgkin lymphoma",
        ),
        (
            "Study of Alzheimer\u2019s Disease and Parkinson\u2019s Disease",
            "Study of Alzheimer\u2019s disease and Parkinson\u2019s disease",
        ),
        (
            "Clinical Review of Tourette's Syndrome and Hashimoto's Thyroiditis",
            "Clinical review of Tourette's syndrome and Hashimoto's thyroiditis",
        ),
        (
            "Study of Children's Rights and Women's Health",
            "Study of children's rights and women's health",
        ),
        (
            "A Teacher's Guide to the Author's Voice",
            "A teacher's guide to the author's voice",
        ),
        (
            "The Nation's Economy and the World's Climate",
            "The nation's economy and the world's climate",
        ),
        (
            "In Today's Market After a Year's Delay",
            "In today's market after a year's delay",
        ),
    ],
)
def test_to_sentence_case_possessive_eponyms_and_common_noun_guards(
    raw: str, expected: str
) -> None:
    assert to_sentence_case(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "Urban Governance in Kyiv, Warsaw, Prague, Vienna, and Zurich",
            "Urban governance in Kyiv, Warsaw, Prague, Vienna, and Zurich",
        ),
        (
            "Trade Between Mumbai, Bengaluru, Bangkok, Seoul, and Osaka",
            "Trade between Mumbai, Bengaluru, Bangkok, Seoul, and Osaka",
        ),
        (
            "Politics in Cairo, Nairobi, Lagos, Johannesburg, and Istanbul",
            "Politics in Cairo, Nairobi, Lagos, Johannesburg, and Istanbul",
        ),
        (
            "Transit in Vancouver, Montreal, Chicago, Seattle, and Santiago",
            "Transit in Vancouver, Montreal, Chicago, Seattle, and Santiago",
        ),
        (
            "Legacy of the Holocaust, Apartheid, the Renaissance, and the Enlightenment",
            "Legacy of the Holocaust, Apartheid, the Renaissance, and the Enlightenment",
        ),
        (
            "Debates Over Eurosceptic Policy, Keynesian Theory, and Thatcherism",
            "Debates over Eurosceptic policy, Keynesian theory, and Thatcherism",
        ),
        (
            "From Westphalia and Versailles to Nuremberg, Maastricht, and Schengen",
            "From Westphalia and Versailles to Nuremberg, Maastricht, and Schengen",
        ),
        (
            "Trade Policy After the Cold War and Great Depression",
            "Trade policy after the Cold War and Great Depression",
        ),
        (
            "Judicial Review After the Magna Carta and Bretton Woods",
            "Judicial review after the Magna Carta and Bretton Woods",
        ),
        (
            "Urban Transport in Silicon Valley and Mexico City",
            "Urban transport in Silicon Valley and Mexico City",
        ),
    ],
)
def test_to_sentence_case_cities_and_geopolitical_historical_terms(raw: str, expected: str) -> None:
    assert to_sentence_case(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("A study of FooBarism in modern life", "A study of FooBarism in modern life"),
        (
            "A study of Solzhenitsyn in modern literature",
            "A study of Solzhenitsyn in modern literature",
        ),
        (
            "An evaluation of Quux and Baz in rural hospitals",
            "An evaluation of Quux and Baz in rural hospitals",
        ),
        ("Evidence-based medicine in Valyria", "Evidence-based medicine in Valyria"),
    ],
)
def test_to_sentence_case_preserves_selective_capitals_in_sentence_case_titles(
    raw: str, expected: str
) -> None:
    assert to_sentence_case(raw) == expected


def _make_card(title: str, *, source_type: SourceType) -> SourceCard:
    if source_type == SourceType.JOURNAL_ARTICLE:
        return SourceCard(
            source_id="S1",
            source_type=SourceType.JOURNAL_ARTICLE,
            authors=(Contributor(family="Smith", given="Ada"),),
            published_date=PartialDate(year=2024),
            title=title,
            container_title="Journal of Academic Studies",
            volume="12",
            issue="3",
            pages="10-25",
        )
    return SourceCard(
        source_id="S1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2024),
        title=title,
        publisher="Academic Press",
        publisher_place="London",
    )


@pytest.mark.parametrize("style_id", ALL_STYLES)
@pytest.mark.parametrize("source_type", (SourceType.BOOK, SourceType.JOURNAL_ARTICLE))
@pytest.mark.parametrize(
    ("raw_title", "expected_title"),
    [
        ("Eichmann in Jerusalem", "Eichmann in Jerusalem"),
        ("Brexit and the Eurozone", "Brexit and the Eurozone"),
        ("Study of Brexit and the Eurozone", "Study of Brexit and the Eurozone"),
        ("Alzheimer's Disease", "Alzheimer's disease"),
        ("Study of Alzheimer's Disease", "Study of Alzheimer's disease"),
        ("Hepatitis B and Vitamin C", "Hepatitis B and vitamin C"),
        ("Effects of Hepatitis B and Vitamin C", "Effects of hepatitis B and vitamin C"),
        (
            "A study of Solzhenitsyn in modern literature",
            "A study of Solzhenitsyn in modern literature",
        ),
    ],
)
def test_all_three_styles_preserve_proper_nouns_eponyms_and_letter_designators(
    style_id: str,
    source_type: SourceType,
    raw_title: str,
    expected_title: str,
) -> None:
    card = _make_card(raw_title, source_type=source_type)
    result = generate((card,), style_id=style_id)
    assert len(result.entries) == 1
    assert expected_title in result.entries[0].text
    assert result.before_you_submit == ()


@pytest.mark.parametrize("style_id", ALL_STYLES)
def test_uncertain_lowercased_mid_title_words_emit_student_advisory(style_id: str) -> None:
    uncertain_card = _make_card(
        "Study of Zargoth and Peloria in Modern Policy",
        source_type=SourceType.BOOK,
    )
    res = generate((uncertain_card,), style_id=style_id)
    assert res.before_you_submit, f"Expected casing advisory for {style_id}"
    joined = "\n".join(res.before_you_submit)
    assert "Zargoth" in joined
    assert "Peloria" in joined
    assert "proper noun" in joined.casefold()

    ordinary_card = _make_card(
        "Foundations of Modern Public Policy",
        source_type=SourceType.BOOK,
    )
    ordinary_res = generate((ordinary_card,), style_id=style_id)
    assert ordinary_res.before_you_submit == ()

    sentence_card = _make_card(
        "A study of Zargoth and Peloria in modern policy",
        source_type=SourceType.BOOK,
    )
    sentence_res = generate((sentence_card,), style_id=style_id)
    assert "Zargoth" in sentence_res.entries[0].text
    assert "Peloria" in sentence_res.entries[0].text
    assert sentence_res.before_you_submit == ()

    legal_card = SourceCard(
        source_id="L1",
        source_type=SourceType.LEGISLATION,
        published_date=PartialDate(year=2024),
        title="Schedule A of the Companies Act",
        legal_citation="c. 12",
    )
    legal_res = generate((legal_card,), style_id=style_id)
    assert "Schedule A of the Companies Act" in legal_res.entries[0].text
    assert not any("Lowercased" in note for note in legal_res.before_you_submit)

    case_card = SourceCard(
        source_id="C1",
        source_type=SourceType.CASE_LAW,
        published_date=PartialDate(year=2024),
        title="Zargoth v Peloria Authority",
        legal_citation="[2024] UKSC 5",
    )
    case_res = generate((case_card,), style_id=style_id)
    assert not any("Lowercased" in note for note in case_res.before_you_submit)

    software_card = SourceCard(
        source_id="SW1",
        source_type=SourceType.SOFTWARE,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2024),
        title="Zargoth Peloria Studio",
        version="2.0",
        url="https://example.org/studio",
        accessed_date=PartialDate(year=2024, month=6, day=1),
    )
    software_res = generate((software_card,), style_id=style_id)
    assert not any("Lowercased" in note for note in software_res.before_you_submit)

    social_card = SourceCard(
        source_id="SM1",
        source_type=SourceType.SOCIAL_MEDIA,
        authors=(Contributor(family="Smith", given="Ada"),),
        handle="@smith",
        published_date=PartialDate(year=2024, month=5, day=1),
        title="Update on Zargoth and Peloria today",
        url="https://example.org/post/1",
        accessed_date=PartialDate(year=2024, month=6, day=1),
    )
    social_res = generate((social_card,), style_id=style_id)
    assert not any("Lowercased" in note for note in social_res.before_you_submit)


def test_title_casing_advisories_guards_subtitles_all_caps_parsed_and_sentence_mode() -> None:
    from camp_cite._title_casing_advisory import (
        title_casing_advisories,
        uncertain_lowercased_title_words,
    )
    from camp_cite.model import FieldProvenance

    sub_card = SourceCard(
        source_id="SUB1",
        source_type=SourceType.BOOK,
        title="Modern Policy",
        subtitle="Lessons from Zargoth and Peloria",
    )
    sub_adv = title_casing_advisories(sub_card, "Modern policy: lessons from zargoth and peloria.")
    assert len(sub_adv) == 1
    assert "'Zargoth', 'Peloria'" in sub_adv[0]

    q_card = SourceCard(
        source_id="Q1",
        source_type=SourceType.BOOK,
        title="Why Reform?",
        subtitle="Evidence from Zargoth",
    )
    q_adv = title_casing_advisories(q_card, "Why reform? Evidence from zargoth.")
    assert len(q_adv) == 1
    assert "'Zargoth'" in q_adv[0]

    all_caps_card = SourceCard(
        source_id="AC1",
        source_type=SourceType.BOOK,
        title="STUDY OF ZARGOTH AND PELORIA",
    )
    assert title_casing_advisories(all_caps_card, "Study of zargoth and peloria.") == ()

    parsed_card = SourceCard(
        source_id="PR1",
        source_type=SourceType.BOOK,
        title="Study of Zargoth",
        field_provenance={"title": FieldProvenance.PARSED_REFERENCE},
    )
    assert title_casing_advisories(parsed_card, "Study of zargoth.") == ()
    assert (
        uncertain_lowercased_title_words(
            "Study of Zargoth",
            rendered_title="Study of zargoth.",
            provenance="parsed_reference",
        )
        == ()
    )

    sentence_card = SourceCard(
        source_id="SC1",
        source_type=SourceType.BOOK,
        title="Study of Zargoth",
        title_casing="sentence",
    )
    assert title_casing_advisories(sentence_card, "Study of zargoth.") == ()

    academic_card = SourceCard(
        source_id="AK1",
        source_type=SourceType.BOOK,
        title=(
            "Study of Failure, Hegemony, Hermeneutics, Pathway, Dashboard, "
            "Boson, Dystopia, and Guinea"
        ),
    )
    assert (
        title_casing_advisories(
            academic_card,
            "Study of failure, hegemony, hermeneutics, pathway, dashboard, boson, dystopia, and guinea.",
        )
        == ()
    )


@pytest.mark.parametrize("style_id", ALL_STYLES)
@pytest.mark.parametrize(
    "title",
    (
        "Eichmann in Jerusalem",
        "Study of Zargoth",
        "Study of Zargoth: Peloria and Quux",
    ),
)
def test_explicit_sentence_title_casing_escape_hatch_works_across_all_styles(
    style_id: str, title: str
) -> None:
    card = SourceCard(
        source_id="S1",
        source_type=SourceType.BOOK,
        authors=(Contributor(family="Smith", given="Ada"),),
        published_date=PartialDate(year=2024),
        title=title,
        title_casing="sentence",
        publisher="Academic Press",
        publisher_place="London",
    )
    res_card = generate((card,), style_id=style_id)
    assert title in res_card.entries[0].text
    assert res_card.before_you_submit == ()

    res_dict = generate(
        (
            {
                "source_id": "S1",
                "source_type": "book",
                "author": "Ada Smith",
                "year": "2024",
                "title": title,
                "title_casing": "sentence",
                "publisher": "Academic Press",
                "place": "London",
            },
        ),
        style_id=style_id,
    )
    assert title in res_dict.entries[0].text
    assert res_dict.before_you_submit == ()


def test_title_lexicon_has_zero_overlap_with_geographic_proper_nouns() -> None:
    from camp_cite._title_lexicon import (
        EPONYM_PROPER_NOUNS,
        EXTRA_PROPER_NOUN_PHRASES,
        GEOPOLITICAL_AND_HISTORICAL_PROPER_NOUNS,
        WORLD_CITY_AND_REGION_PROPER_NOUNS,
    )
    from camp_cite.proper_nouns import GEOGRAPHIC_PROPER_NOUN_PHRASES, GEOGRAPHIC_PROPER_NOUNS

    geo = {w.casefold() for w in GEOGRAPHIC_PROPER_NOUNS}
    cities = {w.casefold() for w in WORLD_CITY_AND_REGION_PROPER_NOUNS}
    geop = {w.casefold() for w in GEOPOLITICAL_AND_HISTORICAL_PROPER_NOUNS}
    epon = {w.casefold() for w in EPONYM_PROPER_NOUNS}
    assert not (geo & cities)
    assert not (geo & geop)
    assert not (geo & epon)
    assert not (cities & geop)
    assert not (cities & epon)
    assert not (geop & epon)
    assert not (
        {p.casefold() for p in GEOGRAPHIC_PROPER_NOUN_PHRASES}
        & {p.casefold() for p in EXTRA_PROPER_NOUN_PHRASES}
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "Letters to Dr. Robert Baker on Urban Reform",
            "Letters to Dr. Robert Baker on urban reform",
        ),
        (
            "Legacy of Rev. Arthur Miller Jr. in Modern Drama",
            "Legacy of Rev. Arthur Miller Jr. in modern drama",
        ),
        (
            "Lectures by Sir Francis White on Metallurgy",
            "Lectures by Sir Francis White on metallurgy",
        ),
        (
            "Essays on Dame Joan Cook and Lady Jane Grey in History",
            "Essays on Dame Joan Cook and Lady Jane Grey in history",
        ),
        (
            "A Dame School in Rural England and the Dame Nature of the Forest",
            "A dame school in rural England and the dame nature of the forest",
        ),
        (
            "Speeches of John Adams Sr. on Constitutional Law",
            "Speeches of John Adams Sr. on constitutional law",
        ),
        (
            "The First Lady Speaks on Education and Our Lady of Mercy",
            "The first lady speaks on education and our lady of mercy",
        ),
        (
            "Dr. Vance Discusses Climate Policy in Rural Towns",
            "Dr. Vance discusses climate policy in rural towns",
        ),
    ],
)
def test_honorifics_common_surnames_generational_suffixes_and_guards(
    raw: str, expected: str
) -> None:
    assert to_sentence_case(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "SURVIVAL OF C. ELEGANS AND H. PYLORI UNDER STRESS",
            "Survival of C. elegans and H. pylori under stress",
        ),
        (
            "U.S. TRADE AND U.N. CHARTERS IN THE TWENTY-FIRST CENTURY",
            "U.S. trade and U.N. charters in the twenty-first century",
        ),
        (
            "RESPONSES TO COVID-19 AND IL-6 BLOCKADE IN STAGE-2 TRIALS",
            "Responses to COVID-19 and IL-6 blockade in stage-2 trials",
        ),
        (
            "ÜBER ÖKO-STEUERN FÜR MÜNSTER",
            "Über öko-steuern für münster",
        ),
        (
            "A Study of Frederick II and Benedict XVI in Diplomacy",
            "A study of Frederick II and Benedict XVI in diplomacy",
        ),
        (
            "Activity of Polymerase II in Stage III Trials",
            "Activity of polymerase II in stage III trials",
        ),
        (
            "Synthesis of L-Arginine, O-Glycosylation, and D-Mannose",
            "Synthesis of L-arginine, O-glycosylation, and D-mannose",
        ),
        (
            "Study of E-Learning and N-Dimensional Spaces",
            "Study of e-learning and n-dimensional spaces",
        ),
        (
            "The Engineer's Method and the Author's Model",
            "The engineer's method and the author's model",
        ),
        (
            "The Teacher's Role and the Sister's Law",
            "The teacher's role and the sister's law",
        ),
        (
            "The Villain's Disease and the Hero's Journey",
            "The villain's disease and the hero's journey",
        ),
        (
            "The Soldier's Dilemma and the Sailor's Paradox",
            "The soldier's dilemma and the sailor's paradox",
        ),
        (
            "The Preacher's Truth and the Prisoner's Dilemma",
            "The preacher's truth and the prisoner's dilemma",
        ),
        (
            "The Phoenician's Route and the Galician's Coast",
            "The Phoenician's route and the Galician's coast",
        ),
        (
            "The Brain's Function, a Patient's Disease, and the State's Law",
            "The brain's function, a patient's disease, and the state's law",
        ),
        (
            'Modern Policy and "the jungle" in Chicago',
            'Modern policy and "the jungle" in Chicago',
        ),
    ],
)
def test_all_caps_codes_unicode_vowels_rulers_chemicals_and_possessive_eponyms(
    raw: str, expected: str
) -> None:
    assert to_sentence_case(raw) == expected


def test_post_colon_ctr_and_au_lowercase_apa_sentence_case_titles() -> None:
    raw = "Urban transit pricing in Germany: Distributional effects across commuter towns"
    assert (
        to_sentence_case(raw, capitalize_after_colon=False)
        == "Urban transit pricing in Germany: distributional effects across commuter towns"
    )
    assert (
        to_sentence_case(raw, capitalize_after_colon=True)
        == "Urban transit pricing in Germany: Distributional effects across commuter towns"
    )
    for style_id in ("harvard_ctr", "harvard_au"):
        card = _make_card(raw, source_type=SourceType.BOOK)
        res = generate((card,), style_id=style_id)
        assert (
            "Urban transit pricing in Germany: distributional effects across commuter towns"
            in res.entries[0].text
        )
    apa_res = generate((_make_card(raw, source_type=SourceType.BOOK),), style_id="apa7")
    assert (
        "Urban transit pricing in Germany: Distributional effects across commuter towns"
        in apa_res.entries[0].text
    )


@pytest.mark.parametrize("style_id", ALL_STYLES)
def test_lean_pipeline_unicode_all_caps_and_hyphenated_proper_phrases(style_id: str) -> None:
    fr_card = _make_card(
        "RÉFORME DE L'ÉDUCATION EUROPÉENNE EN BELGIQUE", source_type=SourceType.BOOK
    )
    fr_res = generate((fr_card,), style_id=style_id)
    assert "Réforme de l'éducation européenne en belgique" in fr_res.entries[0].text

    geo_card = _make_card(
        "Trade Across Sub-Saharan Africa and Guinea-Bissau", source_type=SourceType.BOOK
    )
    geo_res = generate((geo_card,), style_id=style_id)
    assert "Trade across Sub-Saharan Africa and Guinea-Bissau" in geo_res.entries[0].text


def test_institutional_advisory_without_the_leading_trim_and_linear_time() -> None:
    import time

    from camp_cite._title_casing_advisory import (
        uncertain_lowercased_title_spans,
        uncertain_lowercased_title_words,
    )

    no_the_card = _make_card(
        "Federal Reserve Board and Inflation Policy", source_type=SourceType.BOOK
    )
    no_the_res = generate((no_the_card,), style_id="apa7")
    assert any("'Federal Reserve Board'" in note for note in no_the_res.before_you_submit)

    study_card = _make_card("Analysis of Federal Reserve Board", source_type=SourceType.BOOK)
    study_res = generate((study_card,), style_id="apa7")
    assert any("'Federal Reserve Board'" in note for note in study_res.before_you_submit)
    assert not any(
        "Analysis of Federal Reserve Board" in note for note in study_res.before_you_submit
    )

    generic_card = _make_card(
        "Values in Modern Society and a Local Court", source_type=SourceType.BOOK
    )
    generic_res = generate((generic_card,), style_id="apa7")
    assert generic_res.before_you_submit == ()
    assert uncertain_lowercased_title_words(
        "Studies of Galician Art", rendered_title="Studies of galician art"
    ) == ("Galician",)

    long_title = "Foo " * 3000 + "Court"
    t0 = time.process_time()
    _ = uncertain_lowercased_title_spans(long_title, rendered_title=long_title.lower())
    _ = uncertain_lowercased_title_words(long_title, rendered_title=long_title.lower())
    assert time.process_time() - t0 < 2.0

    multi_span_title = "Reviewing notes. " + " ".join(f"Alpha Beta{i} Court." for i in range(3000))
    t1 = time.process_time()
    assert uncertain_lowercased_title_spans(multi_span_title, rendered_title=multi_span_title) == ()
    assert time.process_time() - t1 < 2.0

    multi_span_with_lower_head = "Reviewing court notes. " + " ".join(
        f"Alpha Beta{i} Court." for i in range(3000)
    )
    t2 = time.process_time()
    assert (
        uncertain_lowercased_title_spans(
            multi_span_with_lower_head, rendered_title=multi_span_with_lower_head
        )
        == ()
    )
    assert time.process_time() - t2 < 2.0


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a study of the", "A Study of The"),
        ("policy: a guide to the future", "Policy: A Guide to the Future"),
        ("why? an answer! the plan", "Why? An Answer! The Plan"),
        ("guide\u2014 a start in the field", "Guide\u2014 A Start in the Field"),
        ("the a to z of post-industrial trade-offs", "The a to Z of Post-Industrial Trade-Offs"),
        ("the A to Z of A-Z and A\u2013Z guides", "The A to Z of A-Z and A\u2013Z Guides"),
        (
            "effects of iPhone and mRNA in stage II and part V",
            "Effects of iPhone and mRNA in Stage II and Part V",
        ),
        ("U.S. policy on COVID-19 and NHS trials", "U.S. Policy on COVID-19 and NHS Trials"),
        ("NHS AND BBC REPORTS ON URBAN POLICY", "NHS and BBC Reports on Urban Policy"),
        ("what I know about policy", "What I Know About Policy"),
    ],
)
def test_to_title_case_characterization_rules_and_protection(raw: str, expected: str) -> None:
    assert to_title_case(raw) == expected


def test_format_title_and_to_title_case_skip_guards() -> None:
    from camp_cite.model import FieldProvenance

    raw = "a study of urban policy: a guide"
    assert to_title_case(raw, provenance=FieldProvenance.PARSED_REFERENCE) == raw
    assert to_title_case(raw, provenance="parsed_reference") == raw
    assert to_title_case(raw, title_casing="title") == raw
    assert format_title(raw, target_casing="raw") == raw
    assert format_title(raw, target_casing="title", current_casing="title") == raw
    assert format_title(raw, target_casing="sentence", current_casing="sentence") == raw
    assert (
        format_title(raw, target_casing="sentence", provenance=FieldProvenance.PARSED_REFERENCE)
        == raw
    )
    assert format_title(raw, target_casing="title", provenance="parsed_reference") == raw
    assert (
        format_title(
            "Urban Policy: A Guide",
            target_casing="sentence",
            current_casing="raw",
            capitalize_after_colon=True,
        )
        == "Urban policy: A guide"
    )
    assert (
        format_title(
            "Urban Policy: A Guide",
            target_casing="sentence",
            current_casing="raw",
            capitalize_after_colon=False,
        )
        == "Urban policy: a guide"
    )
    assert (
        format_title("a study of policy", target_casing="title", current_casing="raw")
        == "A Study of Policy"
    )


@pytest.mark.parametrize(
    ("raw", "capitalize_after_colon", "expected"),
    [
        (
            "MRNA VACCINES AND IPHONE SENSORS IN PHD RESEARCH",
            True,
            "mRNA vaccines and iphone sensors in PHD research",
        ),
        ("Policy\u2014Reform in Modern Law", True, "Policy\u2014Reform in modern law"),
        ("End\u2014 Next Clause Here", True, "End\u2014 Next clause here"),
        (
            'Modern Policy and "Bright Futures" Today',
            True,
            'Modern policy and "Bright futures" today',
        ),
        (
            "Urban transit pricing in Germany: Post-industrial effects across towns",
            False,
            "Urban transit pricing in Germany: post-industrial effects across towns",
        ),
        (
            "Urban transit pricing in Germany: Zargoth effects across towns",
            False,
            "Urban transit pricing in Germany: Zargoth effects across towns",
        ),
        ("Section 1. Next Sentence Here", True, "Section 1. Next sentence here"),
        ("Note... Trailing Ellipsis Continues", True, "Note... trailing ellipsis continues"),
        ("Guide from A to Z on A-Z Policy", True, "Guide from A to Z on A-Z policy"),
    ],
)
def test_to_sentence_case_edge_cases_characterization(
    raw: str, capitalize_after_colon: bool, expected: str
) -> None:
    assert to_sentence_case(raw, capitalize_after_colon=capitalize_after_colon) == expected


def test_tokenize_title_for_lean_subtitle_post_colon_hyphen_and_all_caps_characterization() -> None:
    from camp_cite.styles.harvard_ctr._lean_title import tokenize_title_for_lean

    assert tokenize_title_for_lean("", "") == []
    assert tokenize_title_for_lean("Why Reform?", "Evidence from London") == [
        {"kind": "plainWord", "text": "Why"},
        {"kind": "plainWord", "text": "Reform"},
        {"kind": "punct", "text": "?"},
        {"kind": "properNoun", "text": "Evidence"},
        {"kind": "plainWord", "text": "from"},
        {"kind": "properNoun", "text": "London"},
    ]
    assert tokenize_title_for_lean("Stop Now!", "Action Today") == [
        {"kind": "plainWord", "text": "Stop"},
        {"kind": "plainWord", "text": "Now"},
        {"kind": "punct", "text": "!"},
        {"kind": "properNoun", "text": "Action"},
        {"kind": "plainWord", "text": "Today"},
    ]
    assert tokenize_title_for_lean("", "Only Subtitle") == [
        {"kind": "plainWord", "text": "Only"},
        {"kind": "plainWord", "text": "Subtitle"},
    ]

    raw_post_colon = tokenize_title_for_lean(
        "Urban transit pricing in Germany",
        subtitle="Post-industrial effects",
        title_casing="raw",
    )
    assert {"kind": "plainWord", "text": "post-industrial"} in raw_post_colon

    explicit_post_colon = tokenize_title_for_lean(
        "Urban transit pricing in Germany",
        subtitle="Post-industrial effects",
        title_casing="sentence",
    )
    assert {"kind": "properNoun", "text": "Post-industrial"} in explicit_post_colon

    em_dash_tokens = tokenize_title_for_lean("Policy\u2014Reform in Modern Law")
    assert em_dash_tokens[0] == {"kind": "properNoun", "text": "Policy\u2014Reform"}

    all_caps_stage = tokenize_title_for_lean("RESPONSES TO COVID-19 IN STAGE-2 TRIALS")
    stage_by_text = {tok["text"]: tok["kind"] for tok in all_caps_stage}
    assert stage_by_text["COVID-19"] == "properNoun"
    assert stage_by_text["stage-2"] == "properNoun"

    all_caps_legal = tokenize_title_for_lean(
        "CLIMATE ACTION ACT 2008 IN THE UK", preserve_legal_casing=True
    )
    assert all_caps_legal[0] == {"kind": "plainWord", "text": "CLIMATE"}
    assert all_caps_legal[-1] == {"kind": "acronym", "text": "UK"}


def test_title_casing_seam_has_no_private_casing_reach_ins_or_cross_style_imports() -> None:
    import ast
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[2]
    camp_cite_root = repo_root / "src" / "camp_cite"
    private_casing_imports: list[tuple[str, str]] = []
    for path in sorted(camp_cite_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(repo_root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "camp_cite.casing":
                for alias in node.names:
                    if alias.name.startswith("_"):
                        private_casing_imports.append((rel, alias.name))
    assert private_casing_imports == []

    lean_title_path = camp_cite_root / "styles" / "harvard_ctr" / "_lean_title.py"
    lean_tree = ast.parse(
        lean_title_path.read_text(encoding="utf-8"), filename=str(lean_title_path)
    )
    lean_modules = {
        node.module or ""
        for node in ast.walk(lean_tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "camp_cite._title_analysis" in lean_modules
    forbidden_prefixes = (
        "camp_cite.casing",
        "camp_cite._title_casing_",
        "camp_cite.styles.apa7",
        "camp_cite.styles.harvard_au",
    )
    assert not [mod for mod in lean_modules if mod.startswith(forbidden_prefixes)]
