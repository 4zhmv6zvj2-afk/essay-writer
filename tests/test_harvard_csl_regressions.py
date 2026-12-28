"""Behavioral regression tests for UK Cite Them Right Harvard sorting, parsing,
formatting, italic run styling, and reference verification.
"""

from __future__ import annotations

from typing import Any

import pytest
from helpers import harvard_cite, harvard_reference_entries

from camp_cite.pages import page_prefix
from camp_cite.styles.harvard_ctr import (
    edition_label,
    format_harvard_author,
    format_reference,
    format_reference_styled,
    load_style,
    sort_name,
    style_reference_line,
)
from essay_writer.research.sources import is_organisation_name, short_form

_STYLE = load_style()


def _italic_chunks(runs: tuple[Any, ...]) -> list[str]:
    return [run.text for run in runs if run.italic]


def _verify_rendered(sources: list[dict[str, Any]]) -> None:
    entries = harvard_reference_entries(sources)
    assert len(entries) == len(sources)
    for src in sources:
        sid = str(src.get("source_id") or src.get("id"))
        cited = harvard_cite(sources, {"source_id": sid})
        assert cited.startswith("(") and cited.endswith(")")
    for entry in entries:
        assert entry.text
        assert "".join(run.text for run in entry.runs) == entry.text
        restyled = style_reference_line(entry.text, sources)
        assert restyled.text == entry.text
        assert "".join(run.text for run in restyled.runs) == entry.text


# ---------------------------------------------------------------------------
# 1. Reference-list A-Z sorting: diacritics, particles, and author groups
# ---------------------------------------------------------------------------


def test_reference_sorting_folds_diacritics_orders_particles_and_author_groups() -> None:
    diacritic_sources = [
        {"source_id": "ziegler", "author": "Ziegler, T.", "year": "2020", "title": "Zeta"},
        {"source_id": "ozturk", "author": "Öztürk, S.", "year": "2021", "title": "Omicron"},
        {"source_id": "alvarez", "author": "Álvarez, M.", "year": "2022", "title": "Alpha"},
        {"source_id": "ostergaard", "author": "Østergaard, S.", "year": "2019", "title": "Omega"},
        {"source_id": "anderson", "author": "Anderson, J.", "year": "2020", "title": "Beta"},
        {"source_id": "patel", "author": "Patel, R.", "year": "2021", "title": "Pi"},
    ]
    ids = [entry.source_id for entry in harvard_reference_entries(diacritic_sources)]
    assert ids == ["alvarez", "anderson", "ostergaard", "ozturk", "patel", "ziegler"]

    # Multi-cite tie-breaking within the same year also folds diacritics.
    same_year = [
        {"source_id": "z", "author": "Ziegler, T.", "year": "2020", "title": "Z"},
        {"source_id": "o", "author": "Öztürk, S.", "year": "2020", "title": "O"},
        {"source_id": "a", "author": "Álvarez, M.", "year": "2020", "title": "A"},
        {"source_id": "b", "author": "Brown, K.", "year": "2020", "title": "B"},
    ]
    assert (
        harvard_cite(
            same_year,
            [{"source_id": "z"}, {"source_id": "o"}, {"source_id": "a"}, {"source_id": "b"}],
        )
        == "(Álvarez, 2020; Brown, 2020; Öztürk, 2020; Ziegler, 2020)"
    )

    particle_sources = [
        {"source_id": "brown", "author": "Brown, A.", "year": "2020", "title": "Brown work"},
        {"source_id": "vdb", "author": "van der Berg, A.", "year": "2021", "title": "Berg work"},
        {"source_id": "baker", "author": "Baker, A.", "year": "2020", "title": "Baker work"},
        {"source_id": "dlc", "author": "de la Cruz, M.", "year": "2020", "title": "Cruz work"},
        {"source_id": "clark", "author": "Clark, C.", "year": "2020", "title": "Clark work"},
        {"source_id": "davis", "author": "Davis, D.", "year": "2020", "title": "Davis work"},
        {"source_id": "vance", "author": "Vance, E.", "year": "2020", "title": "Vance work"},
    ]
    assert [e.source_id for e in harvard_reference_entries(particle_sources)] == [
        "baker",
        "brown",
        "clark",
        "davis",
        "dlc",
        "vdb",
        "vance",
    ]
    dropping_sources = [
        {"source_id": "clark", "author": "Clark, C.", "year": "2020", "title": "Clark work"},
        {
            "source_id": "berg_drop",
            "authors": [{"family": "Berg", "given": "Pieter", "dropping_particle": "van der"}],
            "year": "2021",
            "title": "Berg dropping particle",
        },
        {"source_id": "baker", "author": "Baker, A.", "year": "2020", "title": "Baker work"},
    ]
    assert [e.source_id for e in harvard_reference_entries(dropping_sources)] == [
        "baker",
        "berg_drop",
        "clark",
    ]
    assert sort_name({"author": "van der Berg, A."}) == "van der Berg"

    # Author-group order: solo Smith, A. -> Smith, A. and Jones, B. -> 3+ authors -> Smith, B.
    group_sources = [
        {"source_id": "smith_b", "author": "Smith, B.", "year": "2010", "title": "Earliest"},
        {
            "source_id": "smith_3",
            "author": "Smith, A., Jones, B. and Clark, C.",
            "year": "2015",
            "title": "Three authors",
        },
        {
            "source_id": "smith_2",
            "author": "Smith, A. and Jones, B.",
            "year": "2018",
            "title": "Two authors",
        },
        {"source_id": "smith_a_2022", "author": "Smith, A.", "year": "2022", "title": "Later solo"},
        {"source_id": "smith_a_2020", "author": "Smith, A.", "year": "2020", "title": "Early solo"},
    ]
    assert [e.source_id for e in harvard_reference_entries(group_sources)] == [
        "smith_a_2020",
        "smith_a_2022",
        "smith_2",
        "smith_3",
        "smith_b",
    ]


# ---------------------------------------------------------------------------
# 2. Capitalized surname particles, inverted full given names, and editors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_author", "expected_ref_author", "expected_cite", "expected_sort"),
    [
        ("Marius Van Staden", "Van Staden, M.", "(Van Staden, 2022)", "Van Staden"),
        ("Pieter De Vries", "De Vries, P.", "(De Vries, 2022)", "De Vries"),
        ("Jan Van Der Berg", "Van Der Berg, J.", "(Van Der Berg, 2022)", "Van Der Berg"),
        ("Juan De La Cruz", "De La Cruz, J.", "(De La Cruz, 2022)", "De La Cruz"),
        ("Jean Le Roux", "Le Roux, J.", "(Le Roux, 2022)", "Le Roux"),
        ("John Von Neumann", "Von Neumann, J.", "(Von Neumann, 2022)", "Von Neumann"),
        ("W. E. B. Du Bois", "Du Bois, W.E.B.", "(Du Bois, 2022)", "Du Bois"),
        # Two-word "Van Morrison" keeps Van as given name.
        ("Van Morrison", "Morrison, V.", "(Morrison, 2022)", "Morrison"),
    ],
)
def test_capitalized_surname_particles_in_natural_names(
    raw_author: str,
    expected_ref_author: str,
    expected_cite: str,
    expected_sort: str,
) -> None:
    source = {
        "source_id": "s1",
        "author": raw_author,
        "year": "2022",
        "title": "Public law analysis",
        "place": "London",
        "publisher": "Hart Publishing",
    }
    assert harvard_cite([source], {"source_id": "s1"}) == expected_cite
    assert short_form(source) == expected_cite
    assert sort_name(source) == expected_sort
    assert format_harvard_author(raw_author) == expected_ref_author
    styled = format_reference_styled(source)
    assert styled.text.startswith(f"{expected_ref_author} (2022) ")
    _verify_rendered([source])


@pytest.mark.parametrize(
    ("raw_author", "expected_ref_author", "expected_cite"),
    [
        ("Smith, Alice", "Smith, A.", "(Smith, 2021)"),
        ("Smith, Alice and Jones, Bob", "Smith, A. and Jones, B.", "(Smith and Jones, 2021)"),
        ("Smith, Alice; Jones, Bob", "Smith, A. and Jones, B.", "(Smith and Jones, 2021)"),
        ("Østergaard, Søren", "Østergaard, S.", "(Østergaard, 2021)"),
        ("Smith, A. B.", "Smith, A.B.", "(Smith, 2021)"),
        ("Van Staden, Marius", "Van Staden, M.", "(Van Staden, 2021)"),
        ("John Smith (ed.)", "Smith, J. (ed.)", "(Smith, 2021)"),
        (
            "John Smith and Jane Jones (eds)",
            "Smith, J. and Jones, J. (eds)",
            "(Smith and Jones, 2021)",
        ),
        ("Smith, John (ed.)", "Smith, J. (ed.)", "(Smith, 2021)"),
    ],
)
def test_inverted_full_given_names_semicolons_spaced_initials_and_natural_editors(
    raw_author: str,
    expected_ref_author: str,
    expected_cite: str,
) -> None:
    source = {
        "source_id": "s1",
        "author": raw_author,
        "year": "2021",
        "title": "Comparative governance",
        "place": "Oxford",
        "publisher": "Oxford University Press",
    }
    assert format_harvard_author(raw_author) == expected_ref_author
    # Formatting must stay idempotent.
    assert format_harvard_author(expected_ref_author) == expected_ref_author
    cited = harvard_cite([source], {"source_id": "s1"})
    assert cited == expected_cite
    assert short_form(source) == expected_cite
    assert "(ed" not in cited.casefold()
    styled = format_reference_styled(source)
    assert styled.text.startswith(f"{expected_ref_author} (2021) ")
    _verify_rendered([source])


# ---------------------------------------------------------------------------
# 3. 5 common UK essay institutions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "org_name",
    [
        "Chatham House",
        "Save the Children",
        "Amnesty International",
        "King's Fund",
        "The King's Fund",
        "King\u2019s Fund",
        "Nuffield Trust",
    ],
)
def test_uk_essay_organisations_recognized_and_unmangled(org_name: str) -> None:
    assert is_organisation_name(org_name) is True
    source = {
        "source_id": "org-1",
        "author": org_name,
        "year": "2024",
        "title": "UK policy briefing",
        "url": "https://example.org/briefing",
        "accessed": "10 May 2024",
    }
    assert harvard_cite([source], {"source_id": "org-1"}) == f"({org_name}, 2024)"
    assert short_form(source) == f"({org_name}, 2024)"
    assert sort_name(source) == org_name
    styled = format_reference_styled(source)
    assert styled.text == (
        f"{org_name} (2024) UK policy briefing. "
        "Available at: https://example.org/briefing (Accessed: 10 May 2024)."
    )
    _verify_rendered([source])


# ---------------------------------------------------------------------------
# 4. Formatting, italic runs, and self-verification fixes
# ---------------------------------------------------------------------------


def test_no_double_terminal_punctuation_for_books_web_and_chapters() -> None:
    q_book = {
        "source_id": "b1",
        "author": "Smith, A.",
        "year": "2022",
        "title": "Why do markets fail?",
        "place": "London",
        "publisher": "Penguin",
    }
    assert format_reference_styled(q_book).text == "Smith, A. (2022) Why do markets fail? Penguin."

    excl_book = {
        "source_id": "b2",
        "author": "Smith, A.",
        "year": "2022",
        "title": "Act now!",
        "place": "London",
        "publisher": "Penguin",
    }
    assert format_reference_styled(excl_book).text == "Smith, A. (2022) Act now! Penguin."

    q_web = {
        "source_id": "w1",
        "author": "Chatham House",
        "year": "2024",
        "title": "What is left in NDC ambition?",
        "url": "https://example.org/ndc",
        "accessed": "5 May 2024",
    }
    assert format_reference_styled(q_web).text == (
        "Chatham House (2024) What is left in NDC ambition? "
        "Available at: https://example.org/ndc (Accessed: 5 May 2024)."
    )

    dot_book = {
        "source_id": "b3",
        "author": "Smith, A.",
        "year": "2022",
        "title": "Report on UK.",
        "place": "London",
        "publisher": "Penguin",
    }
    assert format_reference_styled(dot_book).text == "Smith, A. (2022) Report on UK. Penguin."

    chapter_ed = {
        "source_id": "c1",
        "author": "Jones, B.",
        "year": "2021",
        "title": "Market failure",
        "editor": "A. Smith",
        "container": "Handbook of public economics",
        "edition": "2nd",
        "place": "London",
        "publisher": "Routledge",
        "pages": "15-30",
    }
    chap_text = format_reference_styled(chapter_ed).text
    assert ".." not in chap_text
    assert "2nd edn. Routledge, pp. 15\u201330." in chap_text
    _verify_rendered([q_book, excl_book, q_web, dot_book, chapter_ed])


def test_elocator_fallback_emits_article_number_and_passes_verification() -> None:
    source = {
        "source_id": "plos-1",
        "author": "Patel, R.",
        "year": "2023",
        "title": "Urban heat mortality",
        "container": "PLOS ONE",
        "volume": "18",
        "issue": "4",
        "pages": "e0266123",
        "doi": "10.1371/journal.pone.0266123",
    }
    styled = format_reference_styled(source)
    assert ", article e0266123." in styled.text
    assert "p. e0266123" not in styled.text
    assert "pp. e0266123" not in styled.text
    _verify_rendered([source])

    # Explicit article_number is not overwritten when pages also holds an article ID.
    both = {**source, "source_id": "plos-2", "article_number": "104567"}
    styled_both = format_reference_styled(both)
    assert ", article 104567." in styled_both.text
    assert "e0266123" not in styled_both.text
    _verify_rendered([both])


def test_roman_page_ranges_format_with_pp_and_verify_cleanly() -> None:
    assert page_prefix("xi-xv") == "pp."
    assert page_prefix("i-iv") == "pp."
    assert page_prefix("XI-XV") == "pp."
    assert page_prefix("xi") == "p."
    assert page_prefix("iv, vi") == "pp."

    preface = {
        "source_id": "rom-1",
        "author": "Brown, C.",
        "year": "2020",
        "title": "Preface",
        "editor": "A. Smith",
        "container": "Constitutional law",
        "place": "Oxford",
        "publisher": "Oxford University Press",
        "pages": "xi-xv",
    }
    single = {
        "source_id": "rom-2",
        "author": "Brown, C.",
        "year": "2021",
        "title": "Foreword",
        "editor": "A. Smith",
        "container": "Administrative law",
        "place": "Oxford",
        "publisher": "Oxford University Press",
        "pages": "iv",
    }
    assert ", pp. xi\u2013xv." in format_reference_styled(preface).text
    assert ", p. iv." in format_reference_styled(single).text
    _verify_rendered([preface, single])

    # Time abbreviation "p.m." in title must not be misread as an invented Roman page.
    pm_article = {
        "source_id": "pm-1",
        "author": "Lee, D.",
        "year": "2022",
        "title": "Traffic peaks between 5 p.m. and 7 p.m.",
        "container": "Transport Policy",
        "volume": "120",
        "pages": "10-20",
    }
    _verify_rendered([pm_article])


def test_edited_book_chapters_italicize_only_book_title_and_keep_multivolume_publisher() -> None:
    # Separate editor field
    chap_field = {
        "source_id": "ch-1",
        "type": "chapter",
        "author": "Black, J.",
        "year": "2010",
        "title": "The role of risk in regulatory processes",
        "editor": "R. Baldwin and M. Cave",
        "container": "The Oxford handbook of regulation",
        "place": "Oxford",
        "publisher": "Oxford University Press",
        "pages": "302-348",
    }
    styled1 = format_reference_styled(chap_field)
    assert styled1.text == (
        "Black, J. (2010) 'The role of risk in regulatory processes', "
        "in R. Baldwin and M. Cave (eds) The Oxford handbook of regulation. "
        "Oxford University Press, pp. 302\u2013348."
    )
    assert _italic_chunks(styled1.runs) == ["The Oxford handbook of regulation"]

    # Inline "in ... (eds)" inside container
    chap_inline = {
        "source_id": "ch-2",
        "author": "Black, J.",
        "year": "2010",
        "title": "Regulatory conversations",
        "container": "in R. Baldwin and M. Cave (eds) The Oxford handbook of regulation",
        "place": "Oxford",
        "publisher": "Oxford University Press",
        "pages": "100-120",
    }
    styled2 = format_reference_styled(chap_inline)
    assert _italic_chunks(styled2.runs) == ["The Oxford handbook of regulation"]

    # Multi-volume chapter preserves publisher (CTR 13th omits place of publication)
    chap_multivol = {
        "source_id": "ch-3",
        "type": "chapter",
        "author": "Green, H.",
        "year": "2019",
        "title": "Fiscal devolution",
        "editor": "A. Jones",
        "container": "Handbook of public finance",
        "volume": "2",
        "place": "Cambridge",
        "publisher": "Cambridge University Press",
        "pages": "45-70",
    }
    styled3 = format_reference_styled(chap_multivol)
    assert "Cambridge University Press, pp. 45\u201370." in styled3.text
    assert "in A. Jones (ed.)" in styled3.text
    assert _italic_chunks(styled3.runs) == ["Handbook of public finance"]
    _verify_rendered([chap_field, chap_inline, chap_multivol])


def test_online_news_accessed_and_published_date_vs_online_first_journals() -> None:
    news = {
        "source_id": "news-1",
        "type": "article-newspaper",
        "author": "Harvey, F.",
        "year": "2024",
        "title": "UK climate targets face legal test",
        "container": "The Guardian",
        "published_date": "14 March",
        "url": "https://www.theguardian.com/environment/2024/mar/14/uk-climate",
        "accessed": "20 March 2024",
    }
    news_text = format_reference_styled(news).text
    assert news_text == (
        "Harvey, F. (2024) 'UK climate targets face legal test', The Guardian, 14 March. "
        "Available at: https://www.theguardian.com/environment/2024/mar/14/uk-climate "
        "(Accessed: 20 March 2024)."
    )

    # Non-journal container without explicit type, no volume/issue/doi, with url + accessed
    web_article = {
        "source_id": "web-art-1",
        "author": "Jones, L.",
        "year": "2024",
        "title": "NHS waiting lists explained",
        "container": "BBC News",
        "date": "5 February 2024",
        "url": "https://www.bbc.co.uk/news/health-12345",
        "accessed": "10 February 2024",
    }
    web_art_text = format_reference_styled(web_article).text
    assert ", BBC News, 5 February." in web_art_text
    assert "(Accessed: 10 February 2024)." in web_art_text

    # Online journal article without DOI includes (Accessed: ...) per CTR 13th G2.1
    journal_no_doi = {
        "source_id": "j-nodoi",
        "type": "article-journal",
        "author": "Khan, A.",
        "year": "2023",
        "title": "Transit equity",
        "container": "Urban Studies",
        "volume": "60",
        "issue": "3",
        "pages": "400-418",
        "url": "https://example.org/urban-studies/60-3",
        "accessed": "12 May 2024",
    }
    j_no_doi_text = format_reference_styled(journal_no_doi).text
    assert (
        "Available at: https://example.org/urban-studies/60-3 (Accessed: 12 May 2024)."
        in j_no_doi_text
    )

    # Online-first journal article suppresses leaked publisher when volume/issue/pages absent
    online_first = {
        "source_id": "j-first",
        "type": "article-journal",
        "author": "Chen, M.",
        "year": "2025",
        "title": "Early ocean warming signals",
        "container": "Nature Climate Change",
        "publisher": "Springer Science and Business Media LLC",
        "doi": "10.1038/s41558-025-00001-x",
    }
    first_text = format_reference_styled(online_first).text
    assert "Springer" not in first_text
    assert first_text == (
        "Chen, M. (2025) 'Early ocean warming signals', Nature Climate Change. "
        "Available at: https://doi.org/10.1038/s41558-025-00001-x"
    )
    _verify_rendered([news, web_article, journal_no_doi, online_first])


def test_numeric_editions_genre_number_translator_preprint_anon_periodical_and_locators() -> None:
    # Numeric editions to ordinals
    assert edition_label("1") == "1st edn."
    assert edition_label(2) == "2nd edn."
    assert edition_label("3") == "3rd edn."
    assert edition_label("4") == "4th edn."
    assert edition_label("5") == "5th edn."
    assert edition_label(11) == "11th edn."
    assert edition_label(12) == "12th edn."
    assert edition_label(13) == "13th edn."
    assert edition_label(21) == "21st edn."

    book_num_ed = {
        "source_id": "ed-5",
        "author": "Pears, R. and Shields, G.",
        "year": "2022",
        "title": "Cite them right",
        "edition": 12,
        "place": "London",
        "publisher": "Bloomsbury",
    }
    assert (
        format_reference_styled(book_num_ed).text
        == "Pears, R. and Shields, G. (2022) Cite them right. 12th edn. Bloomsbury."
    )

    thesis = {
        "source_id": "th-1",
        "type": "thesis",
        "author": "Patel, R.",
        "year": "2023",
        "title": "Urban flood resilience in Wales",
        "genre": "PhD thesis",
        "publisher": "Cardiff University",
    }
    assert (
        format_reference_styled(thesis).text
        == "Patel, R. (2023) Urban flood resilience in Wales. PhD thesis. Cardiff University."
    )

    report = {
        "source_id": "rep-1",
        "type": "report",
        "author": "HM Treasury",
        "year": "2024",
        "title": "Autumn Budget 2024",
        "number": "HC 295",
        "place": "London",
        "publisher": "HM Treasury",
    }
    assert (
        format_reference_styled(report).text
        == "HM Treasury (2024) Autumn budget 2024. HC 295. HM Treasury."
    )

    translated = {
        "source_id": "tr-1",
        "author": "Bourdieu, P.",
        "year": "1984",
        "title": "Distinction",
        "translator": "R. Nice",
        "place": "London",
        "publisher": "Routledge",
    }
    assert (
        format_reference_styled(translated).text
        == "Bourdieu, P. (1984) Distinction. Translated by R. Nice. Routledge."
    )

    preprint = {
        "source_id": "pre-1",
        "type": "preprint",
        "author": "Chen, L.",
        "year": "2025",
        "title": "Fast climate downscaling",
        "publisher": "SSRN",
        "doi": "10.2139/ssrn.12345",
    }
    pre_styled = format_reference_styled(preprint)
    assert "[Preprint]" in pre_styled.text
    assert _italic_chunks(pre_styled.runs) == ["Fast climate downscaling"]

    anon_periodical = {
        "source_id": "nat-ed",
        "type": "article-journal",
        "year": "2024",
        "title": "Editorial: AI and peer review",
        "container": "Nature",
        "volume": "628",
        "pages": "7",
        "doi": "10.1038/d41586-024-00001-0",
    }
    anon_styled = format_reference_styled(anon_periodical)
    assert anon_styled.text == (
        "Nature (2024) 'Editorial: AI and peer review', 628, p. 7. "
        "Available at: https://doi.org/10.1038/d41586-024-00001-0"
    )
    assert _italic_chunks(anon_styled.runs) == ["Nature"]

    pair = [anon_periodical, book_num_ed]
    assert harvard_cite(pair, {"source_id": "nat-ed"}) == "('Editorial: AI and peer review', 2024)"
    assert sort_name(anon_periodical) == "Nature"
    assert [e.source_id for e in harvard_reference_entries(pair)] == ["nat-ed", "ed-5"]

    for loc, expected_loc in (
        ("ch. 3", "ch. 3"),
        ("para. 4", "para. 4"),
        ("fig. 2", "fig. 2"),
        ("sec. 2", "s. 2"),
        ("tab. 1", "table 1"),
        ("s. 4", "s. 4"),
    ):
        assert harvard_cite(pair, {"source_id": "ed-5", "page": loc}) == (
            f"(Pears and Shields, 2022, {expected_loc})"
        )

    _verify_rendered([book_num_ed, thesis, report, translated, preprint, anon_periodical])


def test_style_reference_line_curly_apostrophe_no_date_anonymous_book_and_et_al() -> None:
    # 1. Curly apostrophe inside single-quoted article title
    curly = (
        "Smith, J. (2024) 'The UK\u2019s climate policy', Nature Climate Change, 14(2), pp. 10-20."
    )
    styled_curly = style_reference_line(curly)
    assert styled_curly.text == curly
    assert _italic_chunks(styled_curly.runs) == ["Nature Climate Change"]

    # 2. (no date) and (no date a) book/webpage titles
    nd_book = "World Bank (no date) Global climate outlook. Available at: https://example.org."
    styled_nd = style_reference_line(nd_book)
    assert _italic_chunks(styled_nd.runs) == ["Global climate outlook"]

    nda_book = "Smith, A. (no date a) Apples in trade. London: Press."
    styled_nda = style_reference_line(nda_book)
    assert _italic_chunks(styled_nda.runs) == ["Apples in trade"]

    # 3. Anonymous book
    anon_book = "The Oxford dictionary of English (2020). Oxford: OUP."
    styled_anon = style_reference_line(anon_book)
    assert _italic_chunks(styled_anon.runs) == ["The Oxford dictionary of English"]

    # 4. Italicize et al. in StyledLine runs (both style_reference_line and format_reference)
    et_al_line = "Smith, J. et al. (2021) 'Urban heat islands', Cities, 110, pp. 1-12."
    styled_et_al = style_reference_line(et_al_line)
    assert _italic_chunks(styled_et_al.runs) == ["et al.", "Cities"]

    et_al_source = {
        "author": "Smith, J. et al.",
        "year": "2021",
        "title": "Urban heat islands",
        "container": "Cities",
        "volume": "110",
        "pages": "1-12",
    }
    fmt_et_al = format_reference(et_al_source)
    assert _italic_chunks(fmt_et_al.runs) == ["et al.", "Cities"]
    assert style_reference_line(fmt_et_al.text, [et_al_source]).runs == fmt_et_al.runs

    # 5. Anonymous periodical, question-mark title, and [Preprint] in saved lines
    anon_per = "Nature (2024) 'Editorial: AI and peer review', 628, p. 7."
    assert _italic_chunks(style_reference_line(anon_per).runs) == ["Nature"]

    q_line = "Smith, A. (2022) Why do markets fail? London: Penguin."
    assert _italic_chunks(style_reference_line(q_line).runs) == ["Why do markets fail?"]

    pre_line = "Chen, L. (2025) Fast climate downscaling [Preprint]. SSRN."
    assert _italic_chunks(style_reference_line(pre_line).runs) == ["Fast climate downscaling"]


def test_multi_author_editors_preprints_and_redos_safety() -> None:
    """Multi-author inverted/semicolon/structured-editor/preprint formatting and linear-time ReDoS safety."""
    import time

    # 1. Multi-author inverted/semicolon/structured-editor/preprint-container checks
    assert (
        format_harvard_author("Smith, Alice, Brown, Cal and Jones, Bob")
        == "Smith, A., Brown, C. and Jones, B."
    )
    assert (
        format_harvard_author("Smith, A.; Jones, B.; Clark, C.")
        == "Smith, A., Jones, B. and Clark, C."
    )
    assert (
        format_harvard_author("Marius Van Staden and Pieter De Vries")
        == "Van Staden, M. and De Vries, P."
    )
    struct_ed_chap = {
        "source_id": "ch-struct",
        "author": "Black, J.",
        "year": "2010",
        "title": "Risk rules",
        "editor": [
            {"family": "Baldwin", "given": "Robert"},
            {"family": "Cave", "given": "Martin"},
        ],
        "container": "The Oxford handbook of regulation",
        "edition": 2,
        "place": "Oxford",
        "publisher": "OUP",
        "pages": "10-20",
    }
    struct_styled = format_reference_styled(struct_ed_chap)
    assert (
        "in R. Baldwin and M. Cave (eds) The Oxford handbook of regulation. 2nd edn. OUP, pp. 10\u201320."
        in struct_styled.text
    )
    assert _italic_chunks(struct_styled.runs) == ["The Oxford handbook of regulation"]
    _verify_rendered([struct_ed_chap])

    arxiv_pre = {
        "source_id": "arxiv-1",
        "type": "preprint",
        "author": "Chen, L.",
        "year": "2025",
        "title": "Climate downscaling",
        "container": "arXiv",
        "url": "https://arxiv.org/abs/2501.00001",
    }
    arxiv_styled = format_reference_styled(arxiv_pre)
    assert "arXiv [Preprint]." in arxiv_styled.text
    assert _italic_chunks(arxiv_styled.runs) == ["arXiv"]
    _verify_rendered([arxiv_pre])

    # 2. Linear-time ReDoS safety checks on hostile inputs
    t0 = time.process_time()
    for hostile in (
        "Smith, J. (2024) '" + "a\u2019" * 4000,
        "in " + "a " * 4000 + "Book",
        "Smith, J. (2020) Title, p. " + "i" * 4000,
    ):
        styled = style_reference_line(hostile)
        assert styled.text == hostile
    assert time.process_time() - t0 < 2.0


def test_security_hardening_huge_edition_roman_edge_cases_redos_and_idempotency() -> None:
    """Huge numeric editions never raise ValueError; Roman page edges, ReDoS bounds,
    and messy author idempotency all hold cleanly.
    """
    import time

    from camp_cite.styles.harvard_ctr import (
        normalize_author,
        parse_authors,
        split_chapter_container,
    )
    from essay_writer.research.sources import structured_authors

    # 1. >4,300-digit numeric edition must never trigger Python int conversion ValueError
    huge_edition = "1" * 4301
    huge_src = {
        "source_id": "huge-ed",
        "author": "Smith, A.",
        "year": "2022",
        "title": "Public economics",
        "edition": huge_edition,
        "place": "London",
        "publisher": "Penguin",
    }
    huge_styled = format_reference_styled(huge_src)
    assert huge_edition in huge_styled.text
    _verify_rendered([huge_src])

    # 2. Benign titles containing p./pp.-like prose tokens format cleanly without mangling
    for benign_title in (
        "Notes on n. p. London archives",
        "Editorial p. introduction overview",
        "Discussion of pp. iv-invalid tokens",
    ):
        benign_src = {
            "source_id": "benign-rom",
            "author": "Brown, C.",
            "year": "2020",
            "title": benign_title,
            "container": "Constitutional Law",
        }
        benign_styled = format_reference_styled(benign_src)
        assert benign_title in benign_styled.text
        _verify_rendered([benign_src])

    # Article-ID in pages with URL-only (no DOI) includes (Accessed: ...) in CTR 13th G2.1
    eloc_web_src = {
        "source_id": "eloc-web",
        "author": "Patel, R.",
        "year": "2023",
        "title": "Urban heat mortality",
        "container": "PLOS ONE",
        "pages": "e0266123",
        "url": "https://example.org/plos/e0266123",
        "accessed": "10 May 2024",
    }
    eloc_web_styled = format_reference_styled(eloc_web_src)
    assert (
        "Available at: https://example.org/plos/e0266123 (Accessed: 10 May 2024)."
        in eloc_web_styled.text
    )
    assert ", article e0266123." in eloc_web_styled.text
    _verify_rendered([eloc_web_src])

    # 3. ReDoS timing checks (< 0.5s CPU time each) on 10,000-space inputs
    long_in = "in" + " " * 10000 + "x"
    long_spaces = "a" + " " * 10000 + "b"

    t0 = time.process_time()
    assert split_chapter_container(long_in) == ("", long_in)
    assert time.process_time() - t0 < 0.5

    t1 = time.process_time()
    normalize_author(long_spaces)
    format_harvard_author(long_spaces)
    parse_authors(long_spaces)
    structured_authors(long_spaces)
    assert time.process_time() - t1 < 0.5

    t2 = time.process_time()
    styled_long = style_reference_line(f"Smith, J. (2020) {long_spaces}.")
    assert styled_long.text == f"Smith, J. (2020) {long_spaces}."
    assert time.process_time() - t2 < 0.5

    # 4. Idempotency on messy multi-conjunction author strings
    for messy in (
        "et al. and SMITH and J. and Smith",
        "Ada Smith and SMITH and J. and Smith",
        "Smith; Smith; World Bank",
    ):
        first = format_harvard_author(messy)
        assert format_harvard_author(first) == first, (messy, first)
