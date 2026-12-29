from __future__ import annotations

from typing import cast

import pytest

from camp_cite.model import (
    Contributor,
    PartialDate,
    SourceCard,
    TextRun,
)
from camp_cite.styles import (
    _audit_common,
    _author_common,
    _field_common,
    _parse_ref_common,
    _shared_helpers,
    _style_common,
    apa7,
    harvard_au,
    harvard_ctr,
)
from camp_cite.styles.apa7 import _author_text as apa_author_text
from camp_cite.styles.apa7 import _classify as apa_classify
from camp_cite.styles.apa7 import _parse as apa_parse
from camp_cite.styles.harvard_au import _parse as au_parse
from camp_cite.styles.harvard_ctr import _author_text as ctr_author_text
from camp_cite.styles.harvard_ctr import _common as ctr_common
from camp_cite.styles.harvard_ctr import _parse as ctr_parse
from camp_cite.styles.harvard_ctr._raw_check import ctr_reference_sort_author_key


@pytest.mark.parametrize(
    ("family", "author_slot"),
    [
        ("van der Berg", "van der Berg, J."),
        ("de la Cruz", "de la Cruz, M."),
        ("De Vries", "De Vries, A."),
        ("von Neumann", "von Neumann, J."),
        ("Smith", "Smith, P."),
    ],
)
def test_ctr_audit_sort_key_matches_lean_surname_order(family: str, author_slot: str) -> None:
    from camp_cite.names import fold_sort_text

    lead, is_multi, rest = ctr_reference_sort_author_key(author_slot)
    assert lead[0] == fold_sort_text(family)
    assert is_multi == 0
    assert rest == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ""),
        ("Undated memo", ""),
        ("1499 chronicle", ""),
        ("2100 forecast", ""),
        ("12020 edition", ""),
        ("[2021] UKSC 9", "2021"),
        ("(1992) 175 CLR 1", "1992"),
        ("Case from 1899 updated 2020", "1899"),
        ("2024b", "2024"),
    ],
)
def test_extract_embedded_year(text: str, expected: str) -> None:
    assert _shared_helpers.extract_embedded_year(text) == expected


@pytest.mark.parametrize(
    ("contributor", "expected"),
    [
        (
            Contributor(literal="  World Health Organization  ", is_organisation=True),
            "World Health Organization",
        ),
        (
            Contributor(family="  Australian Bureau of Statistics ", is_organisation=True),
            "Australian Bureau of Statistics",
        ),
        (Contributor(literal="WHO\u202e", family="Fallback", is_organisation=True), "WHO"),
        (Contributor(is_organisation=True), ""),
    ],
)
def test_group_in_text_name(contributor: Contributor, expected: str) -> None:
    assert _shared_helpers.group_in_text_name(contributor) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("  [Generative AI]  ", "generative ai"),
        ("<b>Large Language Model</b>\u202e", "large language model"),
        ("&amp;lt;script&amp;gt;", "&lt;script&gt;"),
        ("&amp;#65;", "a"),
    ],
)
def test_clean_genre_key(raw: str, expected: str) -> None:
    assert _shared_helpers.clean_genre_key(raw) == expected


def test_clean_genre_key_non_string_returns_empty() -> None:
    assert _shared_helpers.clean_genre_key(cast(str, None)) == ""


def test_clean_genre_key_bounds_length() -> None:
    assert len(_shared_helpers.clean_genre_key("A" * 200)) == 120


@pytest.mark.parametrize(
    ("card", "expected"),
    [
        (SourceCard(source_id="1", source_type="webpage", genre="AI chat"), False),
        (SourceCard(source_id="2", source_type="software", genre="AI chat"), True),
        (
            SourceCard(source_id="3", source_type="software", descriptors=("LLM chat transcript",)),
            True,
        ),
        (
            SourceCard(source_id="4", source_type="software", raw_source_type="generative-chat"),
            True,
        ),
        (SourceCard(source_id="5", source_type="software", genre="Chat app"), False),
        (SourceCard(source_id="6", source_type="software", genre="Large language model"), False),
    ],
)
def test_is_ai_chat_software(card: SourceCard, expected: bool) -> None:
    assert _shared_helpers.is_ai_chat_software(card) is expected


@pytest.mark.parametrize(
    ("card", "expected"),
    [
        (SourceCard(source_id="1", source_type="journal_article", genre="LLM"), False),
        (SourceCard(source_id="2", source_type="software", genre="AI chat"), False),
        (SourceCard(source_id="3", source_type="software", genre="Generative AI"), True),
        (SourceCard(source_id="4", source_type="software", genre="Large language model"), True),
        (SourceCard(source_id="5", source_type="software", genre="LLM"), True),
        (SourceCard(source_id="6", source_type="software", genre="AI model"), True),
        (SourceCard(source_id="7", source_type="software", genre="Chatbot"), True),
        (
            SourceCard(
                source_id="8",
                source_type="software",
                genre="Computer software",
                descriptors=("LLM",),
                raw_source_type="llm",
            ),
            False,
        ),
        (SourceCard(source_id="9", source_type="software", genre="Mobile app"), False),
        (SourceCard(source_id="10", source_type="software", descriptors=("Generative AI",)), True),
        (
            SourceCard(
                source_id="11",
                source_type="software",
                descriptors=("Desktop utility",),
                raw_source_type="llm",
            ),
            False,
        ),
        (SourceCard(source_id="12", source_type="software", raw_source_type="llm"), True),
        (SourceCard(source_id="13", source_type="software", raw_source_type="generative-ai"), True),
        (SourceCard(source_id="14", source_type="software", raw_source_type="ai"), True),
        (SourceCard(source_id="15", source_type="software", raw_source_type="software"), False),
    ],
)
def test_is_general_ai_tool(card: SourceCard, expected: bool) -> None:
    assert _shared_helpers.is_general_ai_tool(card) is expected


def test_style_modules_reexport_shared_helpers() -> None:
    assert apa_classify.is_ai_chat_software is _shared_helpers.is_ai_chat_software
    assert apa_classify.is_general_ai_tool is _shared_helpers.is_general_ai_tool
    assert ctr_common.extract_embedded_year is _shared_helpers.extract_embedded_year


def test_style_common_reexports_and_run_builder() -> None:
    assert ctr_common.merge_runs is _style_common.merge_runs
    assert ctr_common.expand_numeric_page_range is _style_common.expand_numeric_page_range
    assert apa7.validate_citation_form is _style_common.validate_citation_form
    assert harvard_au.validate_citation_form is _style_common.validate_citation_form
    assert harvard_ctr.validate_citation_form is _style_common.validate_citation_form


def test_merge_runs_coalesces_and_strips_controls() -> None:
    runs = (
        TextRun("Hel\u202e"),
        TextRun("lo "),
        TextRun(""),
        TextRun("world", italic=True),
        TextRun("!", italic=True),
    )
    assert _style_common.merge_runs(runs) == (
        TextRun("Hello "),
        TextRun("world!", italic=True),
    )
    many = [TextRun("a") for _ in range(5000)]
    assert _style_common.merge_runs(many) == (TextRun("a" * 5000),)


def test_clean_str_policy_preserved_in_default_vs_stripped() -> None:
    tagged_doi = "10.1000/<b>xyz</b>"
    assert _style_common.display_doi(tagged_doi, clean_fn=apa_author_text.clean_str) == tagged_doi
    assert _style_common.display_doi(tagged_doi, clean_fn=_shared_helpers.clean_str) == (
        "10.1000/xyz"
    )
    tag_only_conf = SourceCard(
        source_id="C1",
        source_type="conference_paper",
        title="Paper",
        container_title="<b></b>",
    )
    assert not _style_common.is_unpublished_conference(
        tag_only_conf, clean_fn=apa_author_text.clean_str
    )
    assert _style_common.is_unpublished_conference(
        tag_only_conf, clean_fn=_shared_helpers.clean_str
    )


def test_validate_citation_form() -> None:
    assert _style_common.validate_citation_form(None) == "parenthetical"
    assert _style_common.validate_citation_form("narrative") == "narrative"
    with pytest.raises(
        ValueError, match=r"^The citation form is not parenthetical or narrative\.$"
    ):
        _style_common.validate_citation_form("footnote")


def test_field_common_helpers_and_reexports() -> None:
    assert ctr_common.EN_DASH == _field_common.EN_DASH
    assert _field_common.format_edition_value("2", suffix="ed.") == "2nd ed."
    assert _field_common.format_edition_value("1st", suffix="edn", omit_first=True) == ""
    assert _field_common.format_edition_value("3rd", suffix="edn") == "3rd edn"
    assert _field_common.format_version_value("2.1", prefix_word="Version") == "Version 2.1"
    assert _field_common.format_version_value("v3.0", prefix_word="version") == "version 3.0"
    assert (
        _field_common.normalize_page_ranges("12-15", dash=_field_common.EN_DASH, expand=False)
        == "12\u201315"
    )
    assert _field_common.normalize_page_ranges("123-7", dash="-", expand=True) == "123-127"
    assert _field_common.format_day_month_span(5, 12, None, None, dash="\u2013") == "12 May"
    assert _field_common.format_day_month_span(5, 12, 5, 14, dash="\u2013") == "12\u201314 May"


def test_author_common_helpers() -> None:
    assert _author_common.extract_initial_tokens(
        "Alice Jane", dotted=False, expand_stacked=False
    ) == ["A", "J"]
    assert _author_common.extract_initial_tokens(
        "Jean-Paul", dotted=True, expand_stacked=False
    ) == ["J.-P."]


def test_audit_and_parse_ref_common_helpers() -> None:
    cleaned, contribs, has_et_al = _audit_common.parse_sort_author_slot("Smith, J. and Jones, B.")
    assert cleaned == "Smith, J. and Jones, B."
    assert len(contribs) == 2
    assert not has_et_al
    assert _parse_ref_common.extract_single_quoted_title("'Sample article', Journal, 1(2)") == (
        "Sample article",
        "Journal, 1(2)",
    )
    pub = PartialDate(year=2024)
    assert _parse_ref_common.parse_uk_day_month_exact("12 May", pub) == PartialDate(
        year=2024, month=5, day=12
    )
    assert _parse_ref_common.parse_uk_day_month_exact("not a date", pub) is None


def test_parse_regex_style_specific_boundaries() -> None:
    apa_cand = apa_parse.parse_references(
        "Smith, J. (2020). Sample book (2nd edition.). Publisher."
    )[0]
    assert apa_cand.card.edition == ""
    au_cand = au_parse.parse_references(
        "Smith, J 2020, Sample book, 2nd edition., Publisher, Sydney."
    )[0]
    assert au_cand.card.edition == ""
    ctr_cand = ctr_parse.parse_references(
        "Smith, J. (2020) Sample book. 2nd edition. London: Publisher."
    )[0]
    assert ctr_cand.card.edition == "2nd"
    assert ctr_parse._THESIS_GENRE_RE.fullmatch("Honours thesis") is None
    assert au_parse._THESIS_UNSW_RE.fullmatch("Honours thesis") is not None


def test_ctr_single_pass_sanitization_for_genre() -> None:
    assert ctr_author_text.clean_genre_key("&amp;#65;") == "&#65;"


def test_edition_digit_cap() -> None:
    assert _field_common.format_edition_value("12345th", suffix="ed.") == "12345th"
    assert _field_common.format_edition_value("12345th", suffix="edn") == "12345th"
    assert ctr_common.edition_label("12345th") == "12345th edn."


def test_edition_non_ascii_numeric_parity() -> None:
    assert ctr_common.edition_label("\u0662") == "2nd edn."
    assert ctr_common.edition_label("\u0662 edn") == "2nd edn."
    assert _field_common.format_edition_value("\u0662", suffix="ed.") == "\u0662"
    assert _field_common.format_edition_value("\u0662", suffix="edn") == "\u0662"


def test_sort_name_many_conjunctions_no_recursion_error() -> None:
    import time

    from camp_cite.styles.harvard_ctr import sort_name

    many_authors = " and ".join(f"Author{idx}" for idx in range(550))
    t0 = time.process_time()
    result = sort_name({"author": many_authors})
    elapsed = time.process_time() - t0
    assert result == "Author0"
    assert elapsed < 2.0


def test_lead_surname_repeated_parens_linear_time() -> None:
    import time

    from camp_cite.styles.harvard_ctr import lead_surname

    hostile = "Smith, J. " + "(ABC) " * 4000 + ")"
    t0 = time.process_time()
    result = lead_surname(hostile)
    elapsed = time.process_time() - t0
    assert result == "Smith"
    assert elapsed < 2.0
    valid_many = "Smith, J. " + "(ABC) " * 10_000
    t1 = time.process_time()
    valid_result = lead_surname(valid_many)
    valid_elapsed = time.process_time() - t1
    assert valid_result == "Smith"
    assert valid_elapsed < 2.0
    assert lead_surname("Smith, J. (WHO) (ed.)") == "Smith"
