from __future__ import annotations

from typing import cast

import pytest

from camp_cite.model import (
    Contributor,
    DocumentCitationPlan,
    Locator,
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
from camp_cite.styles.apa7 import _authors as apa_authors
from camp_cite.styles.apa7 import _common as apa_common
from camp_cite.styles.apa7 import _extended as apa_ext
from camp_cite.styles.apa7 import _format as apa_fmt
from camp_cite.styles.apa7 import _parse as apa_parse
from camp_cite.styles.apa7._common import RunBuilder as ApaRunBuilder
from camp_cite.styles.apa7._common import attach_year_suffix as apa_attach_suffix
from camp_cite.styles.apa7._common import base_year_label as apa_base_year
from camp_cite.styles.harvard_au import _authors as au_authors
from camp_cite.styles.harvard_au import _common as au_common
from camp_cite.styles.harvard_au import _extended as au_ext
from camp_cite.styles.harvard_au import _parse as au_parse
from camp_cite.styles.harvard_au._common import RunBuilder as AuRunBuilder
from camp_cite.styles.harvard_au._common import attach_year_suffix as au_attach_suffix
from camp_cite.styles.harvard_au._common import base_year_label as au_base_year
from camp_cite.styles.harvard_ctr import _author_text as ctr_author_text
from camp_cite.styles.harvard_ctr import _common as ctr_common
from camp_cite.styles.harvard_ctr import _parse as ctr_parse
from camp_cite.styles.harvard_ctr._raw_check import ctr_reference_sort_author_key


@pytest.mark.parametrize(
    ("jurisdiction", "combined_text", "expected"),
    [
        ("", "Any Statute 2020", True),
        ("CA", "Privacy Act (CA) 2020", True),
        ("UK", "Equality Act 2010, c. 15", True),
        ("UK", "Town and Country Planning Order UKSI 2021/10", True),
        ("UK", "Data Protection Act 2018 (UK)", True),
        ("UK", "Generic Act 2020", False),
        ("HK", "Personal Data (Privacy) Ordinance (Cap. 486)", True),
        ("HK", "Electronic Transactions Ordinance", True),
        ("HK", "Generic Law 2021", False),
        ("CN", "中华人民共和国个人信息保护法", True),
        ("CN", "Civil Code of the People's Republic of China", True),
        ("CN", "Administrative Measures Order No. 12", True),
        ("CN", "Generic Law 2021", False),
        ("AU", "Privacy Act 1988 (Cth)", True),
        ("AU", "Civil Liability Act 2002 (NSW)", True),
        ("AU", "Generic Act 2020", False),
        ("US", "42 U.S.C. § 1983", True),
        ("US", "Pub. L. 111-148", True),
        ("US", "Generic Act 2020", False),
        ("EU", "Regulation (EU) 2016/679", True),
        ("EU", "Directive 95/46/EC OJ L 281", True),
        ("EU", "Generic Act 2020", False),
        ("NZ", "Resource Management Act 1991", False),
    ],
)
def test_jurisdiction_is_obvious(jurisdiction: str, combined_text: str, expected: bool) -> None:
    assert _shared_helpers.jurisdiction_is_obvious(jurisdiction, combined_text) is expected


@pytest.mark.parametrize(
    ("legal_cit", "year_str", "expected"),
    [
        ("[2020] UKSC 1", "2020", True),
        ("(1992) 175 CLR 1", "1992", True),
        ("（2021）最高法民终10号", "2021", True),
        ("\u30102022\u3011SC 5", "2022", True),
        ("ECLI:EU:C:2020:123", "2020", True),
        ("2021 HCA 12", "2021", True),
        ("347 U.S. 483", "1954", False),
        ("100 F.3d 1999", "1999", False),
        ("", "2020", False),
        ("[2020] UKSC 1", "", False),
        ("[2020] UKSC 1", "n.d.", False),
    ],
)
def test_legal_citation_contains_year(legal_cit: str, year_str: str, expected: bool) -> None:
    assert _shared_helpers.legal_citation_contains_year(legal_cit, year_str) is expected


def test_court_is_encoded_in_citation_respects_style_tokens() -> None:
    assert _shared_helpers.court_is_encoded_in_citation(
        "", "[2020] UKSC 1", encoded_tokens=apa_ext._COURT_ENCODED_TOKENS
    )
    assert not _shared_helpers.court_is_encoded_in_citation(
        "High Court", "", encoded_tokens=apa_ext._COURT_ENCODED_TOKENS
    )
    assert _shared_helpers.court_is_encoded_in_citation(
        "Supreme Court", "347 U.S. 483", encoded_tokens=apa_ext._COURT_ENCODED_TOKENS
    )
    assert _shared_helpers.court_is_encoded_in_citation(
        "Supreme Court", "347 U.S. 483", encoded_tokens=au_ext._COURT_ENCODED_TOKENS
    )
    assert _shared_helpers.court_is_encoded_in_citation(
        "Court of Appeal", "Court of Appeal 12/2020", encoded_tokens=apa_ext._COURT_ENCODED_TOKENS
    )
    assert not _shared_helpers.court_is_encoded_in_citation(
        "High Court of Australia",
        "(1992) 175 CLR 1",
        encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
    )
    assert _shared_helpers.court_is_encoded_in_citation(
        "High Court of Australia",
        "(1992) 175 CLR 1",
        encoded_tokens=au_ext._COURT_ENCODED_TOKENS,
    )


def test_append_case_law_court_year_paren_cases() -> None:
    builder = ApaRunBuilder()
    card_dated = SourceCard(
        source_id="S1",
        source_type="case_law",
        title="Alpha v Beta",
        legal_citation="347 U.S. 483",
        court="U.S. Supreme Court",
        published_date=PartialDate(year=1954),
    )
    _shared_helpers.append_case_law_court_year_paren(
        builder,
        card_dated,
        case_name="Alpha v Beta",
        legal_cit="347 U.S. 483",
        year_suffix="",
        court_encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
        base_year_label_fn=apa_base_year,
        attach_year_suffix_fn=apa_attach_suffix,
    )
    assert builder.build().text == " (1954)"

    builder_suffix = ApaRunBuilder()
    _shared_helpers.append_case_law_court_year_paren(
        builder_suffix,
        card_dated,
        case_name="Alpha v Beta",
        legal_cit="123 F.3d 456",
        year_suffix="a",
        court_encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
        base_year_label_fn=apa_base_year,
        attach_year_suffix_fn=apa_attach_suffix,
    )
    assert builder_suffix.build().text == " (U.S. Supreme Court 1954a)"

    builder_embedded = ApaRunBuilder()
    card_no_date_embedded = SourceCard(
        source_id="S2",
        source_type="case_law",
        title="Gamma v Delta",
        legal_citation="[2021] UKSC 9",
        court="Supreme Court",
    )
    _shared_helpers.append_case_law_court_year_paren(
        builder_embedded,
        card_no_date_embedded,
        case_name="Gamma v Delta",
        legal_cit="[2021] UKSC 9",
        year_suffix="",
        court_encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
        base_year_label_fn=apa_base_year,
        attach_year_suffix_fn=apa_attach_suffix,
    )
    assert builder_embedded.build().text == ""

    builder_embedded_suffix = ApaRunBuilder()
    _shared_helpers.append_case_law_court_year_paren(
        builder_embedded_suffix,
        card_no_date_embedded,
        case_name="Gamma v Delta",
        legal_cit="[2021] UKSC 9",
        year_suffix="b",
        court_encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
        base_year_label_fn=apa_base_year,
        attach_year_suffix_fn=apa_attach_suffix,
    )
    assert builder_embedded_suffix.build().text == " (2021b)"

    builder_nd_apa = ApaRunBuilder()
    card_nd = SourceCard(
        source_id="S3",
        source_type="case_law",
        title="Unreported Case",
        court="District Court",
    )
    _shared_helpers.append_case_law_court_year_paren(
        builder_nd_apa,
        card_nd,
        case_name="Unreported Case",
        legal_cit="",
        year_suffix="a",
        court_encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
        base_year_label_fn=apa_base_year,
        attach_year_suffix_fn=apa_attach_suffix,
    )
    assert builder_nd_apa.build().text == " (District Court n.d.-a)"

    builder_nd_au = AuRunBuilder()
    _shared_helpers.append_case_law_court_year_paren(
        builder_nd_au,
        card_nd,
        case_name="Unreported Case",
        legal_cit="",
        year_suffix="a",
        court_encoded_tokens=au_ext._COURT_ENCODED_TOKENS,
        base_year_label_fn=au_base_year,
        attach_year_suffix_fn=au_attach_suffix,
    )
    assert builder_nd_au.build().text == " (District Court n.d.a)"

    builder_default = ApaRunBuilder()
    _shared_helpers.append_case_law_court_year_paren(
        builder_default,
        card_nd,
        case_name="Unreported Case",
        legal_cit="",
        year_suffix="",
        court_encoded_tokens=apa_ext._COURT_ENCODED_TOKENS,
    )
    assert builder_default.build().text == " (District Court n.d.)"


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
    ("contributor", "expected"),
    [
        (
            Contributor(literal="World Health Organization", is_organisation=True),
            "World Health Organization",
        ),
        (Contributor(literal="Plato", is_mononym=True), "Plato"),
        (Contributor(family="Aristotle", is_mononym=True), "Aristotle"),
        (Contributor(literal="Zhang Wei", static_ordering=True), "Zhang Wei"),
        (Contributor(family="Zhang", given="Wei", static_ordering=True), "Zhang Wei"),
        (Contributor(family="SMITH", given="Ada"), "Smith"),
        (Contributor(family="Berg", non_dropping_particle="van der"), "van der Berg"),
        (Contributor(family="van der Berg", non_dropping_particle="van der"), "van der Berg"),
        (Contributor(family="VAN DER BERG", non_dropping_particle="van der"), "Van Der Berg"),
        (Contributor(non_dropping_particle="de la"), "de la"),
        (Contributor(literal="Anonymous Group"), "Anonymous Group"),
        (Contributor(), ""),
    ],
)
def test_surname_block(contributor: Contributor, expected: str) -> None:
    assert _shared_helpers.surname_block(contributor) == expected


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
    assert apa_authors.group_in_text_name is _shared_helpers.group_in_text_name
    assert au_authors.group_in_text_name is _shared_helpers.group_in_text_name
    assert apa_authors.surname_block is _shared_helpers.surname_block
    assert au_authors.surname_block is _shared_helpers.surname_block
    assert apa_common.clean_genre_key is _shared_helpers.clean_genre_key
    assert au_common.clean_genre_key is _shared_helpers.clean_genre_key
    assert apa_common.is_ai_chat_software is _shared_helpers.is_ai_chat_software
    assert au_common.is_ai_chat_software is _shared_helpers.is_ai_chat_software
    assert apa_common.is_general_ai_tool is _shared_helpers.is_general_ai_tool
    assert au_common.is_general_ai_tool is _shared_helpers.is_general_ai_tool
    assert apa_common.extract_embedded_year is _shared_helpers.extract_embedded_year
    assert au_common.extract_embedded_year is _shared_helpers.extract_embedded_year
    assert apa_common.EMBEDDED_YEAR_RE is _shared_helpers.EMBEDDED_YEAR_RE


def test_style_common_reexports_and_run_builder() -> None:
    assert apa_common.merge_runs is _style_common.merge_runs
    assert au_common.merge_runs is _style_common.merge_runs
    assert ctr_common.merge_runs is _style_common.merge_runs
    assert issubclass(ApaRunBuilder, _style_common.BaseRunBuilder)
    assert issubclass(AuRunBuilder, _style_common.BaseRunBuilder)
    assert apa_common.ordinal_suffix is _style_common.ordinal_suffix
    assert au_common.ordinal_suffix is _style_common.ordinal_suffix
    assert apa_common.expand_numeric_page_range is _style_common.expand_numeric_page_range
    assert ctr_common.expand_numeric_page_range is _style_common.expand_numeric_page_range
    assert apa_common.strip_stray_trailing_period is _style_common.strip_stray_trailing_period
    assert au_common.strip_stray_trailing_period is _style_common.strip_stray_trailing_period
    assert apa_common.title_provenance is _style_common.title_provenance
    assert au_common.title_provenance is _style_common.title_provenance
    assert apa_common.container_provenance is _style_common.container_provenance
    assert au_common.container_provenance is _style_common.container_provenance
    assert au_common.combined_title is _style_common.combined_title
    assert au_common.is_unpublished_conference is _style_common.is_unpublished_conference
    assert au_common.display_doi is _style_common.display_doi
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


def test_run_builder_style_specific_ensure_period() -> None:
    apa_b = ApaRunBuilder()
    apa_b.append('"Title"')
    apa_b.ensure_period()
    assert apa_b.build().text == '"Title."'

    au_b = AuRunBuilder()
    au_b.append("Title, ")
    au_b.ensure_period()
    assert au_b.build().text == "Title."


def test_clean_str_policy_preserved_in_apa_vs_au() -> None:
    tagged_doi = "10.1000/<b>xyz</b>"
    assert apa_common.display_doi(tagged_doi) == tagged_doi
    assert au_common.display_doi(tagged_doi) == "10.1000/xyz"
    tag_only_conf = SourceCard(
        source_id="C1",
        source_type="conference_paper",
        title="Paper",
        container_title="<b></b>",
    )
    assert not apa_common.is_unpublished_conference(tag_only_conf)
    assert au_common.is_unpublished_conference(tag_only_conf)


def test_validate_citation_form_and_year_suffix_letter() -> None:
    assert _style_common.validate_citation_form(None) == "parenthetical"
    assert _style_common.validate_citation_form("narrative") == "narrative"
    with pytest.raises(
        ValueError, match=r"^The citation form is not parenthetical or narrative\.$"
    ):
        _style_common.validate_citation_form("footnote")
    assert _style_common.year_suffix_letter(0) == "a"
    assert _style_common.year_suffix_letter(25) == "z"
    with pytest.raises(ValueError, match="Too many works share this author and year"):
        _style_common.year_suffix_letter(26)


def test_render_bibliography_entries_preserves_order_and_skips_missing() -> None:
    card_a = SourceCard(source_id="A", source_type="book", title="Alpha")
    plan = DocumentCitationPlan(
        style_id="apa7",
        cards={"A": card_a},
        bibliography_order=("MISSING", "A"),
        year_suffixes={"A": "b"},
    )
    entries = _style_common.render_bibliography_entries(
        plan,
        style={"missing_year": "n.d."},
        format_reference_styled_fn=lambda c, *, year_suffix, style: (
            ApaRunBuilder().build()
            if not c.title
            else _style_common.StyledText((TextRun(f"{c.title} ({year_suffix})"),))
        ),
        format_in_text_date_fn=lambda _c, *, year_suffix, missing_year: (
            f"{missing_year}-{year_suffix}"
        ),
    )
    assert len(entries) == 1
    assert entries[0].source_id == "A"
    assert entries[0].text == "Alpha (b)"
    assert entries[0].year_display == "n.d.-b"


def test_field_common_helpers_and_reexports() -> None:
    assert apa_common.EN_DASH == _field_common.EN_DASH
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
    assert _field_common.same_entity("World Bank.", "world bank")
    assert _field_common.text_contains_year("Equality Act 2010", "2010")


def test_author_common_helpers_and_reexports() -> None:
    assert au_authors.strip_leading_article is _author_common.strip_leading_article
    assert au_authors.group_display_name is _author_common.group_display_name
    assert au_authors.normalize_role is _author_common.normalize_role
    alice = Contributor(family="Smith", given="Alice Jane")
    bob = Contributor(family="Jones", given="Bob")
    assert _author_common.extract_initial_tokens(
        "Alice Jane", dotted=False, expand_stacked=False
    ) == ["A", "J"]
    assert _author_common.extract_initial_tokens(
        "Jean-Paul", dotted=True, expand_stacked=False
    ) == ["J.-P."]
    assert (
        _author_common.format_reference_contributor_common(
            alice, initials_fn=apa_authors.format_initials
        )
        == "Smith, A. J."
    )
    assert (
        _author_common.format_reference_contributor_common(
            alice, initials_fn=au_authors.format_initials_stacked
        )
        == "Smith, AJ"
    )
    assert _author_common.join_contributors(["Smith, AJ", "Jones, B"], conj="&") == (
        "Smith, AJ & Jones, B"
    )
    assert (
        _author_common.format_in_text_authors_common(
            [alice, bob],
            name_at_fn=lambda i: [alice, bob][i].family,
            shown_count=2,
            parenthetical=False,
            oxford_comma=False,
        )
        == "Smith and Jones"
    )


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


def test_edition_digit_cap_and_au_page_range_prefix_parity() -> None:
    assert apa_common.format_edition_apa("12345th") == "12345th"
    assert au_common.format_edition_unsw("12345th") == "12345th"
    assert ctr_common.edition_label("12345th") == "12345th edn."
    assert (
        au_common.format_locator_unsw(Locator(kind="page_range", value="pp. 12-15"))
        == "pp. pp. 12-15"
    )
    assert (
        apa_fmt.format_locator_apa(Locator(kind="page_range", value="pp. 12-15"))
        == "pp. 12\u201315"
    )


def test_edition_non_ascii_numeric_parity() -> None:
    assert ctr_common.edition_label("\u0662") == "2nd edn."
    assert ctr_common.edition_label("\u0662 edn") == "2nd edn."
    assert apa_common.format_edition_apa("\u0662") == "\u0662"
    assert au_common.format_edition_unsw("\u0662") == "\u0662"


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
