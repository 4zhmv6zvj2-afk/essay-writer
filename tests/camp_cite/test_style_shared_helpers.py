from __future__ import annotations

import pytest

from camp_cite.model import PartialDate, SourceCard
from camp_cite.styles import _shared_helpers
from camp_cite.styles.apa7 import _extended as apa_ext
from camp_cite.styles.apa7._common import RunBuilder as ApaRunBuilder
from camp_cite.styles.apa7._common import attach_year_suffix as apa_attach_suffix
from camp_cite.styles.apa7._common import base_year_label as apa_base_year
from camp_cite.styles.harvard_au import _extended as au_ext
from camp_cite.styles.harvard_au._common import RunBuilder as AuRunBuilder
from camp_cite.styles.harvard_au._common import attach_year_suffix as au_attach_suffix
from camp_cite.styles.harvard_au._common import base_year_label as au_base_year
from camp_cite.styles.harvard_ctr._audit import ctr_reference_sort_author_key
from camp_cite.styles.harvard_ctr._authors import _demote_surname_particles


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
def test_ctr_audit_sort_key_matches_authors_particle_demotion(
    family: str, author_slot: str
) -> None:
    expected_main, expected_particle = _demote_surname_particles(family)
    lead, count, rest = ctr_reference_sort_author_key(author_slot)
    assert (lead[0], lead[1]) == (expected_main, expected_particle)
    assert count == 1
    assert rest == ()
