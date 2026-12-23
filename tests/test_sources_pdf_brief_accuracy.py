"""Permanent regression tests for source identity, PDF metadata extraction, and brief parsing."""

from __future__ import annotations

import pytest

from essay_writer.brief.assignment_gate import referencing_style_notice
from essay_writer.brief.cover_spec import module_id_from_brief, module_title_from_brief
from essay_writer.citations.pdf_metadata import article_number_in, publication_year
from essay_writer.research.sources import is_organisation_name, same_source


class TestSourcesIdentityAccuracy:
    @pytest.mark.parametrize(
        "name",
        [
            "HM Treasury",
            "NHS England",
            "Public Health Scotland",
            "Ofsted",
            "Ofcom",
            "Ofgem",
            "Bank of England",
            "Cabinet Office",
            "Home Office",
            "UK Supreme Court",
            "HM Revenue & Customs",
            "ONS",
            "NICE",
            "UNICEF",
            "World Bank",
        ],
    )
    def test_recognises_uk_and_international_organisations(self, name: str) -> None:
        assert is_organisation_name(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "Amina Okafor",
            "Maria de la Cruz",
            "Jean-Luc Picard",
            "J. R. Smith",
            "Sean O'Connor",
            "Pieter van der Berg",
            "Tariq Al-Mansoor",
            "Sofia Garc\u00eda-L\u00f3pez",
        ],
    )
    def test_keeps_personal_names_as_people(self, name: str) -> None:
        assert is_organisation_name(name) is False

    def test_same_source_matches_cross_database_variants_and_separates_distinct_works(self) -> None:
        assert same_source(
            {
                "title": "Municipal Flood Infrastructure: A Review",
                "author": "Garc\u00eda-L\u00f3pez, S.",
                "year": "2023",
            },
            {
                "title": "Municipal Flood Infrastructure \u2014 A Review",
                "author": "Sofia Garcia-Lopez",
                "year": "2023",
            },
        )
        assert same_source(
            {
                "title": "<i>Public</i> Triage &amp; Equity: Evidence from Clinics",
                "author": "Gallagher, L.; Nair, P.",
                "year": "2021",
            },
            {
                "title": "Public Triage and Equity: Evidence from Clinics",
                "author": "Liam Gallagher and Priya Nair",
                "year": "2021",
            },
        )
        assert same_source(
            {
                "title": "Consortium Apprenticeship Retention in Small Firms",
                "author": "Lindqvist, H. et al.",
                "year": "2020",
            },
            {
                "title": "Consortium Apprenticeship Retention in Small Firms",
                "author": "Hannah Lindqvist; Tomasz Kowalski; Mei-Ling Chen",
                "year": "2020",
            },
        )
        assert not same_source(
            {
                "doi": "10.1000/aaa",
                "title": "Annual Review",
                "author": "Okafor, A.",
                "year": "2022",
            },
            {
                "doi": "10.1000/bbb",
                "title": "Annual Review",
                "author": "Okafor, A.",
                "year": "2022",
            },
        )
        assert not same_source(
            {"title": "Regional Bus Decarbonisation", "author": "Okafor, A.", "year": "2020"},
            {"title": "Regional Bus Decarbonisation", "author": "Amina Okafor", "year": "2022"},
        )


class TestPdfMetadataExtractionAccuracy:
    @pytest.mark.parametrize(
        ("page_text", "expected_year"),
        [
            (
                "Journal of Public Policy Studies\n"
                "Received 12 March 2021; Accepted 18 November 2021; Published online: 4 January 2022.\n"
                "Downloaded from University Library on 15 December 2026.",
                "2022",
            ),
            (
                "British Educational Research Journal Vol. 46, No. 3, June 2020, pp. 512\u2013530\n"
                "Abstract\nBuilding on Jones (2014) and Lee (2018).",
                "2020",
            ),
            (
                "International Journal of Applied Ethics (2021) 38: 201\u2013225\n"
                "Abstract\nEarlier audits by Khan (2017).",
                "2021",
            ),
            (
                "Sustainability Governance\n"
                "Received: 2 February 2023 | Accepted: 18 August 2023 | Published: 14 September 2023\n"
                "Downloaded 1 December 2026.",
                "2023",
            ),
            (
                "Working Paper Draft\n"
                "Downloaded from University Library on 14 October 2025.\n"
                "Between 1945 and 1979 local councils expanded depots.",
                None,
            ),
            (
                "Preprint Manuscript\nSubmitted 12 May 2022 for peer review.",
                None,
            ),
        ],
    )
    def test_publication_year_handles_publisher_headers_and_ignores_traps(
        self, page_text: str, expected_year: str | None
    ) -> None:
        assert publication_year(page_text) == expected_year

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("PLOS ONE 16(4): e0245812", "e0245812"),
            ("Transport Policy 124 (2022), Article 105421", "105421"),
            ("BMJ Open 2021;11:e048391.", "e048391"),
            ("Health Services Research, Art. no. e13942 (2023)", "e13942"),
            ("Journal of Policy 14(2), pp. 112-128, ISSN 1469-3518", None),
            ("Funded by UKRI Grant 849201 in 2022.", None),
            ("Oxford University Press, 2021, ISBN 9780198842101, pp. 45-62.", None),
        ],
    )
    def test_article_number_extracts_elocators_and_ignores_traps(
        self, text: str, expected: str | None
    ) -> None:
        assert article_number_in(text) == expected


class TestBriefParsingAccuracy:
    @pytest.mark.parametrize(
        ("brief_text", "should_warn"),
        [
            ("Format all citations using MHRA footnote style.", True),
            ("References must follow Turabian 9th edition style.", True),
            ("Clinical reports must use AMA referencing style.", True),
            ("Cite statutory authorities using Bluebook style.", True),
            ("Chemistry reports must follow ACS citation style.", True),
            ("Use Cite Them Right Harvard referencing throughout.", False),
            ("Write a 3,000-word essay evaluating regional transit policy.", False),
        ],
    )
    def test_referencing_style_notice_covers_non_harvard_styles(
        self, brief_text: str, should_warn: bool
    ) -> None:
        assert (referencing_style_notice(brief_text) is not None) is should_warn

    @pytest.mark.parametrize(
        ("brief_text", "expected_code", "expected_title_part"),
        [
            (
                "GOV-402: Urban Governance & Infrastructure\nWord Count: 3,000 words",
                "GOV-402",
                "Urban Governance",
            ),
            (
                "Course: ECON2041 Public Economics\nAnonymous marking applies.",
                "ECON2041",
                "Public Economics",
            ),
            (
                "NUR 102B \u2014 Clinical Ethics and Practice\nLength: 2,500 words",
                "NUR 102B",
                "Clinical Ethics",
            ),
            (
                "Module: BUSM101 - Strategic Management\nSubmit 2,000 words.",
                "BUSM101",
                "Strategic Management",
            ),
        ],
    )
    def test_module_id_and_title_extract_real_uk_headers(
        self, brief_text: str, expected_code: str, expected_title_part: str
    ) -> None:
        got_id = module_id_from_brief(brief_text)
        got_title = module_title_from_brief(brief_text)
        assert got_id is not None
        assert "".join(c for c in got_id.upper() if c.isalnum()) == "".join(
            c for c in expected_code.upper() if c.isalnum()
        )
        assert expected_title_part.casefold() in got_title.casefold()

    @pytest.mark.parametrize(
        "brief_text",
        [
            "Write a 2,500-word essay evaluating COVID-19 triage (ISBN 9780198842101) in 2026.",
            "Submit your 3,000-word coursework on urban flooding in Room B204 before 15 May 2026.",
        ],
    )
    def test_module_id_ignores_non_module_traps(self, brief_text: str) -> None:
        assert module_id_from_brief(brief_text) is None
